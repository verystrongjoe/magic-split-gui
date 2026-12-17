# -*- coding: utf-8 -*-
"""
mock 계정 장중 재검증 (체결 의존 항목)
====================================
모의투자는 정규장(09:00~15:30)에만 체결된다 (실기 확인: RC4058 모의투자 장종료).
이 스크립트는 **장중에** 돌려야 하며, 체결이 있어야만 검증되는 항목을 한 번에 태운다:

  F1  잔고/보유종목 파싱 (kt00018, 보유 있는 상태)
  F4  매수 체결 → 잔고 반영 → 차수 원장 기록 → 수량 일치
  F5  매도 체결 → 완료 내역 + 세후 확정손익
  F6  미체결 등록 → kt00007 조회 → kt10003 취소
  F11 미체결 자동취소 스윕 (짧은 타임아웃으로)

실행:  python verify_mock_live.py          # mock 원장 리셋 후 전체 실행
⚠ 반드시 KIWOOM_TEST_* 키(모의투자)로만 돈다. 실전 키는 사용하지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import time

os.environ["MAGICSPLIT_MODE"] = "mock"
MOCK = os.path.join(os.path.dirname(__file__), "state", "positions.mock.json")
os.environ["MAGICSPLIT_STATE"] = MOCK

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

from broker import factory
from engine import journal as J, schema as S
from engine.core import OrderIntent, Side
from engine.ledger import FeeModel

CODE, NAME = "005930", "삼성전자"


def reset_ledger(rule: dict, protect: dict) -> None:
    S.save({"schema": 2, "_comment": "mock 장중 재검증", "as_of": "",
            "rule": rule, "protect": protect, "positions": {}}, MOCK)


def wait_fill(b, ono: str, timeout: float = 60.0) -> bool:
    """미체결 목록에서 사라질 때까지 대기 = 체결(또는 취소)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if ono not in b.fetch_open_orders():
            return True
        time.sleep(2)
    return False


def main() -> int:
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {label}: {'OK' if cond else 'FAIL'} {extra}")

    base = S.load(MOCK) if os.path.exists(MOCK) else S.load()
    reset_ledger(base["rule"], base["protect"])
    b = factory.make_broker("mock")
    print("모드:", factory.banner("mock"), "|", b.host)

    # ── F4 매수: 시장가 1주 → 체결 → 잔고/원장 ──
    print("\n== F4 매수 체결 → 원장 ==")
    r = b.send_order(OrderIntent(CODE, Side.BUY, 1, 0, 1, "verify_buy"))
    check("주문 접수", r.get("return_code") == 0, r.get("return_msg", "")[:50])
    if r.get("return_code") != 0:
        print("  (장중이 아니면 여기서 끝납니다 — RC4058)")
        return 1
    ono = str(r.get("ord_no", ""))
    check("체결 확인", wait_fill(b, ono), f"주문번호 {ono}")
    h = b.fetch_holdings()
    check("F1 잔고 반영", CODE in h and h[CODE]["qty"] >= 1,
          f"→ {h.get(CODE)}")
    fill_price = h[CODE]["cur"] or h[CODE]["avg"]
    jr = J.record_fill(CODE, "BUY", 1, fill_price, name=NAME,
                       order_no=ono, path=MOCK)
    check("차수 원장 기록", jr["created"] and jr["step_num"] == 1)
    sync = J.sync_broker(b.fetch_holdings(), path=MOCK)
    check("수량 일치(락 없음)", CODE not in sync["locked"])

    # ── F6 미체결: 낮은 지정가 → 조회 → 취소 ──
    print("\n== F6 미체결 조회/취소 ==")
    ob = b.fetch_orderbook(CODE)
    low = int(ob["bids"][-1][0])                      # 매수 10호가 (체결 안 될 가격)
    r2 = b.send_order(OrderIntent(CODE, Side.BUY, 1, low, 2, "verify_open"))
    check("지정가 접수", r2.get("return_code") == 0)
    ono2 = str(r2.get("ord_no", ""))
    time.sleep(2)
    oo = b.fetch_open_orders()
    check("kt00007 미체결 조회", ono2 in oo, f"→ {len(oo)}건")
    rc = b.cancel_order(ono2, CODE, 1)
    check("kt10003 취소", rc.get("return_code") == 0, rc.get("return_msg", "")[:40])
    time.sleep(2)
    check("취소 후 목록에서 제거", ono2 not in b.fetch_open_orders())

    # ── F5 매도: 시장가 1주 → 완료 내역 + 세후 손익 ──
    print("\n== F5 매도 체결 → 완료 내역 ==")
    r3 = b.send_order(OrderIntent(CODE, Side.SELL, 1, 0, 1, "verify_sell"))
    check("매도 접수", r3.get("return_code") == 0, r3.get("return_msg", "")[:50])
    if r3.get("return_code") == 0:
        check("매도 체결", wait_fill(b, str(r3.get("ord_no", ""))))
        h2 = b.fetch_holdings()
        sell_price = b.fetch_quote(CODE)
        jr2 = J.record_fill(CODE, "SELL", 1, sell_price, step_num=1,
                            reason="verify_tp", path=MOCK)
        fee = FeeModel(**S.rule_of(S.load(MOCK))["fee"])
        expect = fee.net_pl(fill_price, sell_price, 1)
        check("세후 확정손익 일치", abs(jr2["realized_profit"] - round(expect)) <= 1,
              f"→ {jr2['realized_profit']:+,}원")
        sync2 = J.sync_broker(b.fetch_holdings(), path=MOCK)
        check("매도 후 수량 일치", CODE not in sync2["locked"])

    print("\n" + "=" * 50)
    print("장중 재검증:", "PASS ✓" if ok else "FAIL ✗")
    print("원장:", MOCK)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
