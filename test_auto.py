# -*- coding: utf-8 -*-
"""
자동매매 정책 · 2단계 판정 · 안전장치 · 순손익 원장 검증 (명세 4.2/4.3/4.6/4.8)
"""
import os
import sys
import tempfile

from test_support import temp_state

import engine.ledger as L
from engine.core import Side, MAX_LEVEL_CAP
from engine.seed import build_positions
from engine.ledger import TradeLedger
from runner import TradeRunner


class FakeBroker:
    def __init__(self, ok=True):
        self.ok = ok
        self.sent = []
        self.n = 0
        self.open_orders: dict[str, dict] = {}   # 미체결 시뮬레이션

    def fetch_prices(self):
        return {}

    def fetch_open_orders(self):
        return dict(self.open_orders)

    def cancel_order(self, order_no, code, qty):
        self.open_orders.pop(str(order_no), None)
        return {"return_code": 0}

    def send_order(self, intent):
        self.sent.append(intent)
        if not self.ok:
            return {"return_code": 40, "return_msg": "증거금 부족"}
        self.n += 1
        ono = f"T{self.n}"
        if intent.price > 0:                     # 지정가 → 미체결로 등록
            self.open_orders[ono] = {"code": intent.code, "qty": intent.qty}
        return {"return_code": 0, "ord_no": ono}


def main() -> int:
    tmp = tempfile.mkdtemp()
    STATE = temp_state()       # 실 원장 보호: 체결은 사본에만 기록
    L.LOG_PATH = os.path.join(tmp, "log.jsonl")   # 이벤트 로그 격리
    ok = True

    # 1) 정책 파싱: 한국전력=완전자동, 나머지=매도전용, 50차/지정가
    seed = build_positions()
    kepco = seed["015760"].engine.cfg
    celltrion = seed["068270"].engine.cfg
    print("== 정책 파싱 ==")
    print(f"  한국전력  mode={kepco.mode} auto_buy={kepco.auto_buy} auto_sell={kepco.auto_sell} "
          f"order={kepco.order_type} max={kepco.max_level}")
    print(f"  셀트리온  mode={celltrion.mode} auto_buy={celltrion.auto_buy} 매도전용={celltrion.is_sell_only}")
    c1 = (kepco.auto_buy and kepco.auto_sell and kepco.mode == "auto"
          and celltrion.is_sell_only and kepco.max_level == 50
          and kepco.order_type == "limit")
    ok &= c1
    print("  →", "OK" if c1 else "FAIL")

    # 2) 순손익 원장: 셀트리온(매도전용) 3차 익절 → 지정가 미체결 → 체결확인 시 기록
    print("\n== 매도 → 미체결 추적 → 체결확인 → 순손익 원장 (명세 4.8/4.15) ==")
    br = FakeBroker(ok=True)
    r = TradeRunner.from_state(br, dry_run=False, state_path=STATE)
    r.ledger = TradeLedger(fee=r.ledger.fee, path=os.path.join(tmp, "trades.jsonl"))
    top = seed["068270"].engine.pos.lots[-1]            # 3차 184,634
    high = top.price * 1.05                              # +5% → 익절 트리거
    r.price_provider = lambda: {"068270": high}
    r.tick()                                             # 지정가 매도 전송 → 미체결
    print(f"  미체결 {len(r.pending)}건 등록")
    br.open_orders.clear()                              # 체결됐다고 시뮬(미체결 목록에서 사라짐)
    r.sweep_pending()                                   # 체결확인 → 원장 기록
    closed = r.ledger.closed()
    print(f"  셀트리온 현재가 {high:,.0f} → 원장 {len(closed)}건")
    if closed:
        row = closed[-1]
        print(f"    {row['level']}차 {row['qty']}주 매입{row['buy_price']:,.0f}→매도{row['sell_price']:,.0f} "
              f"순손익 {row['net_pl']:+,} ({row['rate_pct']}%)")
    c2 = len(closed) >= 1 and closed[-1]["net_pl"] > 0
    ok &= c2
    print("  →", "OK" if c2 else "FAIL")

    # 3) 2단계 판정: 셀트리온 auto_buy=False → 매수 신호는 전송 안 됨
    print("\n== 2단계 판정: 매도전용 종목 매수 차단 ==")
    br2 = FakeBroker(ok=True)
    r2 = TradeRunner.from_state(br2, dry_run=False, state_path=STATE)
    r2.ledger = TradeLedger(fee=r2.ledger.fee, path=os.path.join(tmp, "t2.jsonl"))
    low = seed["068270"].engine.pos.lots[-1].price * 0.90   # 매수 트리거
    r2.price_provider = lambda: {"068270": low}
    r2.tick()
    buys = [i for i in br2.sent if i.side == Side.BUY]
    c3 = len(buys) == 0
    print(f"  셀트리온 하락 → 전송된 매수 {len(buys)}건 (기대 0)  →", "OK" if c3 else "FAIL")
    ok &= c3

    # 4) 안전장치: 주문 오류 시 전체 자동매매 중지 (명세 4.6)
    print("\n== 안전장치: 오류 시 전체 중지 ==")
    br3 = FakeBroker(ok=False)                          # 항상 증거금 부족
    halted = {"msg": None}
    r3 = TradeRunner.from_state(br3, dry_run=False, state_path=STATE,
                                on_halt=lambda m: halted.update(msg=m))
    r3.ledger = TradeLedger(fee=r3.ledger.fee, path=os.path.join(tmp, "t3.jsonl"))
    buy_trig = seed["015760"].engine.pos.lots[-1].price * 0.90  # 한국전력 11차 매수(완전자동)
    r3.price_provider = lambda: {"015760": buy_trig}
    r3.tick()
    c4 = (r3.auto_enabled is False) and (halted["msg"] is not None)
    print(f"  주문 오류 후 auto_enabled={r3.auto_enabled} | 알림='{halted['msg']}'  →",
          "OK" if c4 else "FAIL")
    ok &= c4

    print("\n" + "=" * 50)
    print("전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
