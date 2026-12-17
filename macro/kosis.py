# -*- coding: utf-8 -*-
"""
KOSIS 투자자예탁금(고객예탁금) 역사 시계열
========================================
출처: KOSIS 376 '투자매매중개업자 주요경영지표(국내)' DT_376_20_SDMF011V_1
      항목 '고객예탁금' (English: Customers' Deposits), 월별.
      ※ 단종 통계 → 수록기간 1997.03 ~ 2016.06.

이 표는 분류1/2/3 3개 차원이 평행 인덱스(index 04 = 일반현황/고객예탁금/단위10억원)라
세 objL 을 모두 index 04 로 지정해야 값이 나온다.
단위: 원자료 10억원 → 조원 = DT / 1000.
"""
from __future__ import annotations
import os
import requests

URL = "https://kosis.kr/openapi/Param/statisticsParameterData.do"
_FIXED = dict(
    orgId="376", tblId="DT_376_20_SDMF011V_1", itmId="13103115407T1",
    objL1="13102115407C.04",   # 분류1: 일반현황
    objL2="13102115407B.04",   # 분류2: 고객예탁금
    objL3="13102115407A.04_D",  # 분류3: 단위(10억원)
)


def investor_deposit_history(start: str = "199701", end: str = "201612") -> list[tuple[str, float]]:
    """[(YYYY-MM, 조원)] 오름차순. 0/결측 제외."""
    key = os.getenv("KOSIS_API_KEY")
    if not key:
        raise RuntimeError("KOSIS_API_KEY 가 설정되지 않았습니다 (.env 확인)")
    p = {"method": "getList", "apiKey": key, "prdSe": "M",
         "startPrdDe": start, "endPrdDe": end, "format": "json", "jsonVD": "Y", **_FIXED}
    r = requests.get(URL, params=p, timeout=30)
    r.raise_for_status()
    d = r.json()
    if isinstance(d, dict):   # 오류 응답 {'err':..,'errMsg':..}
        raise RuntimeError(str(d)[:200])
    out: list[tuple[str, float]] = []
    for x in d:
        try:
            v = float(x["DT"]) / 1000.0   # 10억원 → 조원
        except (KeyError, ValueError, TypeError):
            continue
        if v <= 0:
            continue
        t = x.get("PRD_DE", "")
        if len(t) >= 6:
            out.append((f"{t[:4]}-{t[4:6]}", v))
    out.sort()
    return out
