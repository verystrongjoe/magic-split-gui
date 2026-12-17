# -*- coding: utf-8 -*-
"""미체결 자동취소 관리 검증 (명세 4.15) — 순수 로직."""
import sys
from engine.pending import PendingManager, PendingOrder


def main() -> int:
    ok = True
    reorders, cancels = [], []
    seq = iter([f"R{i}" for i in range(1, 10)])

    def cancel_fn(po):
        cancels.append(po.order_no)

    def reorder_fn(po, price):
        oid = next(seq)
        reorders.append((oid, price))
        return oid

    m = PendingManager(cancel_after_min=5, max_cancel=2)   # 5분, 최대 2회
    m.add(PendingOrder("O1", "005930", "BUY", 2, 10, 70000, ts=0.0, reason="buy_level_2"))

    # 1) 대기시간 전(100s) → 아무 일 없음
    a = m.sweep(100, {"O1"}, {"005930": 69000}, cancel_fn, reorder_fn)
    c1 = a == [] and len(m) == 1
    print("대기중 무동작:", "OK" if c1 else "FAIL"); ok &= c1

    # 2) 5분 경과(400s) → 취소 + 현재가 재주문 (count=1)
    a = m.sweep(400, {"O1"}, {"005930": 69000}, cancel_fn, reorder_fn)
    types = [x["type"] for x in a]
    c2 = types == ["cancel", "reorder"] and reorders[-1] == ("R1", 69000) and m.cancel_count[("005930", "BUY", 2)] == 1
    print("경과→취소+재주문:", "OK" if c2 else "FAIL", types); ok &= c2

    # 3) 재주문분(R1)도 경과 → 취소+재주문 (count=2, 상한 도달)
    a = m.sweep(800, {"R1"}, {"005930": 68000}, cancel_fn, reorder_fn)
    c3 = [x["type"] for x in a] == ["cancel", "reorder"] and m.cancel_count[("005930", "BUY", 2)] == 2
    print("2회차 재주문:", "OK" if c3 else "FAIL"); ok &= c3

    # 4) 또 경과 → 상한 초과 → 취소만(재주문 없음, give_up)
    a = m.sweep(1200, {"R2"}, {"005930": 67000}, cancel_fn, reorder_fn)
    types = [x["type"] for x in a]
    c4 = types == ["cancel", "give_up"] and len(m) == 0
    print("상한 초과→포기:", "OK" if c4 else "FAIL", types); ok &= c4

    # 5) 체결 감지: 미체결 목록에서 사라지면 filled
    m.add(PendingOrder("O9", "000660", "SELL", 1, 5, 120000, ts=1000, reason="tp_level_1"))
    a = m.sweep(1100, set(), {}, cancel_fn, reorder_fn)   # live 비어있음 → 체결
    c5 = [x["type"] for x in a] == ["filled"] and len(m) == 0
    print("체결 감지:", "OK" if c5 else "FAIL"); ok &= c5

    # 6) 관리목록(경과시간·취소횟수)
    m.add(PendingOrder("O10", "005930", "BUY", 3, 10, 66000, ts=2000, reason="x"))
    ml = m.management_list(2050)
    c6 = ml and ml[0]["elapsed_sec"] == 50 and "cancel_count" in ml[0]
    print("관리목록:", "OK" if c6 else "FAIL", ml); ok &= c6

    print("\n전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
