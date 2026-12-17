# -*- coding: utf-8 -*-
"""
투자자예탁금(고객예탁금) 시계열
==============================
공식 소스인 금융투자협회 FreeSIS 는 비브라우저 요청에 오류 페이지를 반환해
직접 연동이 불가하다. 대신 네이버 금융 '증시자금동향'의 일별 표를 파싱한다.

  · 네이버는 최근 ~20영업일만 제공 → state/investor_deposit.csv 에 누적 적재.
  · 매번 fetch 하면 기존 이력과 병합되어 시계열이 점점 길어진다.
  · 단위: 억원 (고객예탁금, 신용잔고)
"""
from __future__ import annotations
import os
from io import StringIO

import requests
import pandas as pd

NAVER_URL = "https://finance.naver.com/sise/sise_deposit.naver"
CSV_PATH = os.path.join(os.path.dirname(__file__), "..", "state", "investor_deposit.csv")
COLS = ["date", "고객예탁금", "신용잔고"]


def _norm_date(x: str) -> str | None:
    """'26.07.08' → '2026-07-08'."""
    try:
        yy, mm, dd = str(x).strip().split(".")
        return f"20{yy}-{mm}-{dd}"
    except (ValueError, AttributeError):
        return None


def fetch_naver() -> pd.DataFrame:
    """네이버 증시자금동향 → DataFrame[date, 고객예탁금, 신용잔고] (억원)."""
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://finance.naver.com/sise/",
    })
    r = s.get(NAVER_URL, timeout=15)
    r.encoding = "euc-kr"
    t = pd.read_html(StringIO(r.text))[0].dropna(how="all")
    # 멀티인덱스 컬럼: [날짜, 고객예탁금(잔액), 고객예탁금(대비), 신용잔고(잔액), ...]
    date_c, dep_c, credit_c = t.columns[0], t.columns[1], t.columns[3]
    df = t[[date_c, dep_c, credit_c]].copy()
    df.columns = COLS
    df["date"] = df["date"].map(_norm_date)
    df["고객예탁금"] = pd.to_numeric(df["고객예탁금"], errors="coerce")
    df["신용잔고"] = pd.to_numeric(df["신용잔고"], errors="coerce")
    return df.dropna(subset=["date", "고객예탁금"]).reset_index(drop=True)


def load_history() -> pd.DataFrame:
    if os.path.exists(CSV_PATH):
        return pd.read_csv(CSV_PATH)
    return pd.DataFrame(columns=COLS)


def update_history() -> pd.DataFrame:
    """네이버 최신값 + 로컬 이력 병합 저장 → 전체 시계열(오름차순) 반환."""
    hist = load_history()
    try:
        new = fetch_naver()
    except Exception:
        # 네트워크 실패 시 기존 이력만이라도 반환
        if len(hist):
            return hist.sort_values("date").reset_index(drop=True)
        raise
    merged = (pd.concat([hist, new], ignore_index=True)
              .drop_duplicates(subset="date", keep="last")
              .sort_values("date")
              .reset_index(drop=True))
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    merged.to_csv(CSV_PATH, index=False)
    return merged
