# -*- coding: utf-8 -*-
"""중간가·호가단위 자동보정 검증 (명세 4.16)."""
import sys
from engine.core import correct_price, mid_price, krx_tick


def main() -> int:
    ok = True

    # 중간가 = 최우선 매수/매도 평균
    m = mid_price(30000, 30050)           # tick 50 구간 → 30,025 (호가단위 불일치)
    c = m == 30025.0
    print("중간가 계산:", "OK" if c else "FAIL", m); ok &= c

    # 30,025 (tick=50): ask↑=30,050 / bid↓=30,000
    tick = krx_tick(30025)                 # 50
    up = correct_price(30025, "ask")
    dn = correct_price(30025, "bid")
    c = tick == 50 and up == 30050 and dn == 30000
    print(f"보정(30,025 tick{tick}): 매도쪽↑={up} 매수쪽↓={dn}",
          "OK" if c else "FAIL"); ok &= c

    # 175,150 (100~200k → tick=100): ask↑=175,200 / bid↓=175,100
    up2 = correct_price(175150, "ask")
    dn2 = correct_price(175150, "bid")
    c = krx_tick(175150) == 100 and up2 == 175200 and dn2 == 175100
    print(f"보정(175,150 tick100): ↑={up2} ↓={dn2}", "OK" if c else "FAIL"); ok &= c

    # 이미 정상 호가면 방향 무관 동일
    c = correct_price(30000, "ask") == correct_price(30000, "bid") == 30000
    print("정상호가 불변:", "OK" if c else "FAIL"); ok &= c

    # nearest(기본)
    near = correct_price(30040, "nearest")  # 30040/50=600.8 → 601*50=30050
    c = near == 30050
    print("nearest 보정:", "OK" if c else "FAIL", near); ok &= c

    print("\n전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
