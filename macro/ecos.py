# -*- coding: utf-8 -*-
"""
한국은행 ECOS Open API 클라이언트 (거시지표 시계열)
=================================================
.env 의 ECOS_API_KEY 사용.

확정 통계코드:
  · 정기예금 금리(전체 평균) : 121Y002 (예금은행 수신금리, 신규취급액 기준) / BEABAA211(정기예금), 월
  · 정기예금 금리(1년)       : 121Y002 / BEABAA2118, 월(2012~)
  · 기준금리                 : 722Y001 / 0101000, 일

투자자예탁금은 ECOS 미수록 → 금융투자협회(FreeSIS)가 유일 소스(별도 연동 필요).
"""
from __future__ import annotations
import os
import datetime
import requests

BASE = "https://ecos.bok.or.kr/api"

# (stat_code, item_code, cycle, 라벨)
SERIES = {
    "정기예금(전체)": ("121Y002", "BEABAA211", "M"),
    "정기예금(1년)": ("121Y002", "BEABAA2118", "M"),
    "정기예금(6개월~1년)": ("121Y002", "BEABAA2112", "M"),
}


def _key(key: str | None = None) -> str:
    k = key or os.getenv("ECOS_API_KEY")
    if not k:
        raise RuntimeError("ECOS_API_KEY 가 설정되지 않았습니다 (.env 확인)")
    return k


def _ym(d: datetime.date) -> str:
    return d.strftime("%Y%m")


def stat_search(stat_code: str, cycle: str, start: str, end: str,
                *items: str, key: str | None = None, n: int = 1500) -> list[dict]:
    """ECOS StatisticSearch 원본 row 리스트."""
    url = f"{BASE}/StatisticSearch/{_key(key)}/json/kr/1/{n}/{stat_code}/{cycle}/{start}/{end}"
    if items:
        url += "/" + "/".join(items)
    r = requests.get(url, timeout=20)
    r.raise_for_status()
    d = r.json()
    if "StatisticSearch" not in d:
        # 오류 응답: {"RESULT":{"CODE":..,"MESSAGE":..}}
        raise RuntimeError(str(d.get("RESULT", d))[:200])
    return d["StatisticSearch"].get("row", [])


def series(name: str, start_year: int = 2010, end: str | None = None) -> list[tuple[str, float]]:
    """SERIES[name] 월별 시계열 → [(YYYY-MM, value), ...]."""
    if name not in SERIES:
        raise KeyError(f"알 수 없는 시계열: {name} (가능: {list(SERIES)})")
    stat, item, cycle = SERIES[name]
    end = end or _ym(datetime.date.today())
    rows = stat_search(stat, cycle, f"{start_year}01", end, item)
    out: list[tuple[str, float]] = []
    for r in rows:
        t = r.get("TIME", "")
        try:
            v = float(r["DATA_VALUE"])
        except (ValueError, TypeError, KeyError):
            continue
        label = f"{t[:4]}-{t[4:6]}" if len(t) >= 6 else t
        out.append((label, v))
    return out


def deposit_rate(start_year: int = 2010, end: str | None = None) -> list[tuple[str, float]]:
    """정기예금(전체 평균) 월별 금리 % 시계열."""
    return series("정기예금(전체)", start_year, end)
