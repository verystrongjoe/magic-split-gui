# -*- coding: utf-8 -*-
"""과거 거래 종목 요약·보유필터 검증 (명세 4.9)."""
import sys
from engine.ledger import summarize_by_symbol, filter_by_holding

ROWS = [
    {"ts": "2026-07-01 10:00:00", "code": "068270", "name": "셀트리온",
     "net_pl": 100000, "rate_pct": 4.0},
    {"ts": "2026-07-10 11:00:00", "code": "068270", "name": "셀트리온",
     "net_pl": -20000, "rate_pct": -1.0},
    {"ts": "2026-07-20 09:30:00", "code": "005930", "name": "삼성전자",
     "net_pl": 50000, "rate_pct": 2.0},
]


def main() -> int:
    ok = True
    summ = summarize_by_symbol(ROWS)

    # 2종목, 셀트리온 합산 80,000/2건, 최근매도 내림차순(삼성 먼저: 07-20)
    c = len(summ) == 2 and summ[0]["code"] == "005930"
    print("최근매도 정렬:", "OK" if c else "FAIL", [s["code"] for s in summ]); ok &= c
    cell = next(s for s in summ if s["code"] == "068270")
    c = cell["건수"] == 2 and cell["순손익"] == 80000 and cell["최근매도"] == "2026-07-10 11:00:00"
    print("종목 집계:", "OK" if c else "FAIL", cell); ok &= c

    holding = {"068270"}   # 셀트리온만 보유, 삼성은 졸업
    held = filter_by_holding(summ, holding, "held")
    closed = filter_by_holding(summ, holding, "closed")
    allsym = filter_by_holding(summ, holding, "all")
    c = ([s["code"] for s in held] == ["068270"]
         and [s["code"] for s in closed] == ["005930"]
         and len(allsym) == 2)
    print("보유 필터(현재/졸업/전체):", "OK" if c else "FAIL"); ok &= c

    print("\n전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
