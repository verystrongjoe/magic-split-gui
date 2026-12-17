# -*- coding: utf-8 -*-
"""페이퍼(모의체결) 매매 검증 — 실제 종목을 사지 않고 매수/매도 전 경로를 태운다.

  A) 브로커 자체: 시장가 즉시체결 / 지정가 대기·체결 / 취소 / 예수금·보유 반영
  B) 거부: 예수금 부족, 보유 부족  → 실계좌였다면 났을 오류를 미리 잡는다
  C) 러너 통합: 신호 → 주문 → 미체결 → 체결감지 → 차수 원장 → 차수 증가
  D) 익절 한 바퀴: 매도 체결 → 완료 내역 + 세후 확정손익
  E) 안전: 실 원장/실계좌를 건드리지 않는다
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

from broker.paper import PaperBroker
from engine import journal as J
from engine import schema as S
from engine.core import OrderIntent, Side
from engine.ledger import FeeModel
from runner import TradeRunner
from test_support import temp_state


def main() -> int:
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {label}: {'OK' if cond else 'FAIL'} {extra}")

    # ── A) 브로커 단독 ──
    print("== A) 페이퍼 브로커 체결 ==")
    b = PaperBroker(holdings={"005930": {"name": "삼성전자", "qty": 10,
                                         "avg": 70000, "cur": 70000}},
                    deposit=10_000_000)
    r = b.send_order(OrderIntent("005930", Side.BUY, 10, 0, 2, "market"))  # 시장가
    check("시장가 즉시 체결", r["return_code"] == 0 and len(b.fills) == 1
          and b.fetch_holdings()["005930"]["qty"] == 20,
          f"→ 보유 {b.fetch_holdings()['005930']['qty']}주")
    check("예수금 차감(수수료 포함)",
          abs(b.deposit - (10_000_000 - 700_000 * (1 + b.fee.buy_fee))) < 1,
          f"→ {b.deposit:,.0f}")
    r = b.send_order(OrderIntent("005930", Side.BUY, 5, 68000, 3, "limit"))
    check("지정가 → 미체결 대기", len(b.fetch_open_orders()) == 1 and len(b.fills) == 1)
    b.set_prices({"005930": 69000})
    check("미도달이면 그대로", len(b.fetch_open_orders()) == 1)
    b.set_prices({"005930": 68000})
    check("도달 → 체결", len(b.fetch_open_orders()) == 0 and len(b.fills) == 2
          and b.fetch_holdings()["005930"]["qty"] == 25)
    r = b.send_order(OrderIntent("005930", Side.BUY, 1, 10000, 4, "limit"))
    check("취소", b.cancel_order(r["ord_no"], "005930", 1)["return_code"] == 0
          and len(b.fetch_open_orders()) == 0)

    # ── B) 거부 (실계좌였다면 났을 오류) ──
    print("\n== B) 주문 거부 ==")
    r = b.send_order(OrderIntent("005930", Side.BUY, 1_000_000, 0, 5, "market"))
    check("예수금 부족 거부", r["return_code"] != 0, f"→ {r['return_msg'][:40]}")
    r = b.send_order(OrderIntent("005930", Side.SELL, 9999, 0, 1, "market"))
    check("보유 부족 거부", r["return_code"] != 0, f"→ {r['return_msg'][:40]}")
    r = b.send_order(OrderIntent("005930", Side.SELL, 25, 90000, 1, "limit"))
    r2 = b.send_order(OrderIntent("005930", Side.SELL, 25, 90000, 2, "limit"))
    check("미체결 매도분 이중매도 거부", r["return_code"] == 0 and r2["return_code"] != 0)
    b.cancel_order(r["ord_no"], "005930", 25)

    # ── C) 러너 통합: 신호 → 주문 → 체결 → 차수 원장 ──
    print("\n== C) 러너 통합 (전 경로) ==")
    STATE = temp_state()
    data = S.load(STATE)
    code = "015760"                                   # 한국전력 (자동매수 ON)
    pos = data["positions"][code]
    before_step = S.last_step_num(pos)
    holdings = {c: {"name": p["name"], "qty": S.position_qty(p),
                    "avg": S._f(p.get("broker_avg")), "cur": S._f(p.get("cur_price"))}
                for c, p in data["positions"].items() if S.position_qty(p) > 0}
    pb = PaperBroker(holdings=holdings, deposit=50_000_000,
                     fee=FeeModel(**data["rule"]["fee"]))
    trigger = pb.holdings[code]["cur"]
    r = TradeRunner.from_state(pb, dry_run=False, state_path=STATE,
                               price_provider=pb.fetch_prices)
    r.tick()
    r.sweep_pending()                                  # 지정가 체결 감지
    after = S.load(STATE)["positions"][code]
    check("차수 +1", S.last_step_num(after) == before_step + 1,
          f"→ {before_step}차 → {S.last_step_num(after)}차")
    check("체결이 원장 fills 에 기록",
          any(f.get("order_no", "").startswith("P")
              for s in after["steps"] for f in s["fills"]))
    check("계좌 수량 = 차수 수량 (수량락 없음)",
          pb.fetch_holdings()[code]["qty"] == S.position_qty(after),
          f"→ {pb.fetch_holdings()[code]['qty']} vs {S.position_qty(after)}")
    sync = J.sync_broker(pb.fetch_holdings(), path=STATE)
    check("sync_broker 도 일치 확인", code not in sync["locked"])

    # ── D) 익절 한 바퀴 ──
    print("\n== D) 매도(익절) → 완료 내역 ==")
    eng = r.engines[code]
    top = eng.pos.lots[-1]
    tp = eng.take_profit_price(top.level, top.price)
    pb.set_prices({code: tp * 1.001})                  # 익절가 돌파 → 매도 주문
    r.tick()
    # 지정가 매도는 호가 정렬로 현재가보다 살짝 위에 걸릴 수 있다 → 한 틱 더 올려 체결
    pb.set_prices({code: tp * 1.02})
    r.sweep_pending()
    after = S.load(STATE)["positions"][code]
    comp = after["completed"]
    check("완료 내역 생성", len(comp) >= 1,
          f"→ {len(comp)}건 확정 {comp[0]['realized_profit']:+,}원 ({comp[0]['profit_per']}%)"
          if comp else "")
    check("세후 확정손익 > 0", bool(comp) and comp[0]["realized_profit"] > 0)
    check("차수 감소", S.last_step_num(after) == before_step,
          f"→ {S.last_step_num(after)}차")
    check("매도 후에도 수량 일치",
          pb.fetch_holdings().get(code, {}).get("qty", 0) == S.position_qty(after))

    # ── E) 안전 ──
    print("\n== E) 안전 확인 ==")
    check("네트워크 주문 0건 (PaperBroker 는 send 경로가 없음)",
          not hasattr(pb, "_post") and not hasattr(pb, "host"))
    check("체결은 전부 페이퍼 내부", all(f["ord_no"].startswith("P") for f in pb.fills),
          f"→ {len(pb.fills)}건")
    print(f"  페이퍼 계좌: {pb.summary()}")

    shutil.rmtree(os.path.dirname(STATE), ignore_errors=True)
    os.environ.pop("MAGICSPLIT_STATE", None)
    print("\n" + "=" * 50)
    print("전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
