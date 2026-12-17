# -*- coding: utf-8 -*-
"""예약매수(4.12) · 수익부스터(4.13) 검증 — 매니저 로직 + 러너 통합."""
import os
import sys
import tempfile

from test_support import temp_state

import engine.ledger as L
from engine.core import Side
from engine.watch import WatchManager, WatchOrder
from engine.seed import build_positions
from engine.ledger import TradeLedger
from runner import TradeRunner


class FakeBroker:
    def __init__(self):
        self.sent = []
        self.n = 0
        self.open_orders = {}

    def fetch_prices(self):
        return {}

    def fetch_open_orders(self):
        return dict(self.open_orders)

    def cancel_order(self, order_no, code, qty):
        self.open_orders.pop(str(order_no), None)
        return {"return_code": 0}

    def send_order(self, intent):
        self.sent.append(intent)
        self.n += 1
        ono = f"W{self.n}"
        if intent.price > 0:
            self.open_orders[ono] = {"code": intent.code}
        return {"return_code": 0, "ord_no": ono}


def main() -> int:
    tmp = tempfile.mkdtemp()
    STATE = temp_state()       # 실 원장 보호: 체결은 사본에만 기록
    L.LOG_PATH = os.path.join(tmp, "log.jsonl")
    ok = True

    # ── A) WatchManager 순수 로직 ──
    print("== A) 예약매수 매니저 ==")
    m = WatchManager()
    holding = {"005930"}
    r1 = m.add(WatchOrder("005930", "삼성전자", 70000, 1_000_000), holding)
    c = (r1[0] is False)                     # 보유중 → 거부
    print("  보유종목 거부:", "OK" if c else "FAIL", r1[1]); ok &= c
    r2 = m.add(WatchOrder("000660", "SK하이닉스", 120000, 1_000_000), holding)
    c = r2[0] and len(m) == 1
    print("  신규 등록:", "OK" if c else "FAIL"); ok &= c
    # 미도달
    a = m.on_quote("000660", 121000, "2026-07-22", auto_on=True)
    c = a is None
    print("  미도달 무동작:", "OK" if c else "FAIL"); ok &= c
    # 자동 꺼짐이면 도달해도 미동작
    a = m.on_quote("000660", 119000, "2026-07-22", auto_on=False)
    c = a is None
    print("  자동OFF 미동작:", "OK" if c else "FAIL"); ok &= c
    # 도달 → 트리거(1차 수량 계산)
    a = m.on_quote("000660", 119000, "2026-07-22", auto_on=True)
    c = a and a["type"] == "trigger" and a["qty"] == 1_000_000 // 119000
    print("  도달→트리거:", "OK" if c else "FAIL", a and a["qty"]); ok &= c
    # 만료
    m.add(WatchOrder("035420", "네이버", 150000, 500000, valid_until="2026-07-01"), set())
    a = m.on_quote("035420", 140000, "2026-07-22", auto_on=True)
    c = a and a["type"] == "expired"
    print("  유효일 만료:", "OK" if c else "FAIL"); ok &= c
    # 부스터: 즉시 재매수(-0.01%)
    wo = m.register_booster("068270", "셀트리온", 180000, 0.01, 2_800_000, "2026-07-22")
    c = wo and wo.source == "booster" and wo.target_price < 180000
    print("  부스터 등록:", "OK" if c else "FAIL"); ok &= c
    print("  탭: 실행", len(m.tab_executed()), "만료", len([x for x in m.tab_history() if x.status == 'expired']))

    # ── B) 러너 통합: 예약매수 트리거 → 신규 엔진 + 1차 매수 ──
    print("\n== B) 러너 예약매수 트리거 ==")
    br = FakeBroker()
    r = TradeRunner.from_state(br, dry_run=False, state_path=STATE)
    r.ledger = TradeLedger(fee=r.ledger.fee, path=os.path.join(tmp, "t.jsonl"))
    r.add_watch("005930", "삼성전자", target_price=70000, amount=1_000_000)
    r.price_provider = lambda: {"005930": 69000}     # 도달
    r.tick()
    bought = [i for i in br.sent if i.code == "005930" and i.side == Side.BUY and i.level == 1]
    c = len(bought) == 1 and "005930" in r.engines and len(r.watch) == 0
    print(f"  트리거 매수 {len(bought)}건, 엔진등록={'005930' in r.engines}  →", "OK" if c else "FAIL")
    ok &= c

    # ── C) 수익부스터: 졸업 시 재진입 감시 등록 ──
    print("\n== C) 수익부스터 졸업 재등록 ==")
    br2 = FakeBroker()
    r2 = TradeRunner.from_state(br2, dry_run=False, state_path=STATE)
    r2.ledger = TradeLedger(fee=r2.ledger.fee, path=os.path.join(tmp, "t2.jsonl"))
    eng = r2.engines["068270"]                       # 셀트리온 3차
    eng.cfg.booster = True                            # 부스터 켬
    eng.cfg.booster_drop_pct = 3.0
    # v2: 주문유형은 매수/매도 분리 — 즉시 체결로 단순화하려면 양쪽 다 시장가
    eng.cfg.order_type = eng.cfg.buy_ordertype = eng.cfg.sell_ordertype = "market"
    high = 999999                                     # 전 차수 익절되게
    r2.price_provider = lambda: {"068270": high}
    for _ in range(5):                                # 3개 차수 순차 매도 → 졸업
        r2.tick()
    graduated = eng.pos.level == 0
    boosted = "068270" in r2.watch.watching and r2.watch.watching["068270"].source == "booster"
    print(f"  졸업={graduated}, 부스터감시등록={boosted}  →", "OK" if (graduated and boosted) else "FAIL")
    ok &= (graduated and boosted)

    print("\n" + "=" * 50)
    print("전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
