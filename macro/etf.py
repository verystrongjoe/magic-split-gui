# -*- coding: utf-8 -*-
"""
미국 3배 레버리지 ETF 시세 + RSI
==============================
데이터: 야후 파이낸스 차트 API (무키·무패키지, requests 만 사용).
RSI: Wilder 방식 (ewm alpha=1/period).
"""
from __future__ import annotations
import requests
import pandas as pd

YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"

# 티커: 한글 설명 (미국 상장 3배 레버리지 ETF)
ETFS: dict[str, str] = {
    "TQQQ": "나스닥100 3x",
    "SOXL": "반도체 3x",
    "UPRO": "S&P500 3x",
    "SPXL": "S&P500 3x",
    "TNA": "러셀2000 소형주 3x",
    "FAS": "금융 3x",
    "TECL": "기술 3x",
    "LABU": "바이오테크 3x",
    "UDOW": "다우30 3x",
    "WEBL": "인터넷 3x",
    "DPST": "지역은행 3x",
    "NAIL": "주택건설 3x",
    "CURE": "헬스케어 3x",
    "DFEN": "항공·방산 3x",
    "RETL": "소매 3x",
    "DRN": "부동산 3x",
    "YINN": "중국 3x",
    "GUSH": "원유·가스생산 3x",
    "UTSL": "유틸리티 3x",
    "TMF": "미국채 20년+ 3x",
}


TRADING_DAYS = 252


def fetch_daily(sym: str, rng: str = "1y") -> pd.DataFrame:
    """야후 일봉 → DataFrame[date, open, high, low, close]. rng: 3mo/6mo/1y/2y/5y."""
    r = requests.get(YAHOO.format(sym=sym),
                     params={"range": rng, "interval": "1d"},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({
        "date": pd.to_datetime(res["timestamp"], unit="s").normalize(),
        "open": q.get("open"), "high": q.get("high"),
        "low": q.get("low"), "close": q.get("close"),
    }).dropna(subset=["close"]).reset_index(drop=True)
    return df


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder RSI."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def realized_vol(close: pd.Series, window: int = 20) -> pd.Series:
    """연율화 실현변동성(%) = 일간수익률 표준편차 × √252 × 100."""
    ret = close.pct_change()
    return ret.rolling(window).std() * (TRADING_DAYS ** 0.5) * 100


def true_range(df: pd.DataFrame) -> pd.Series:
    pc = df["close"].shift(1)
    return pd.concat([df["high"] - df["low"],
                      (df["high"] - pc).abs(),
                      (df["low"] - pc).abs()], axis=1).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range (Wilder)."""
    return true_range(df).ewm(alpha=1 / period, adjust=False).mean()


def max_drawdown(close: pd.Series) -> float:
    """기간 내 최대낙폭(%) — 음수."""
    if close.empty:
        return 0.0
    dd = close / close.cummax() - 1
    return float(dd.min() * 100)


def pct_return(close: pd.Series, lookback: int) -> float:
    """lookback 거래일 전 대비 수익률(%). MoM≈21, YoY≈252."""
    if len(close) <= lookback:
        return float("nan")
    base = close.iloc[-1 - lookback]
    if not base:
        return float("nan")
    return float((close.iloc[-1] / base - 1) * 100)


def load(sym: str, rng: str = "1y", period: int = 14) -> pd.DataFrame:
    """date, OHLC, rsi, vol20/60(연율%), atr, atr_pct 를 담은 DataFrame."""
    df = fetch_daily(sym, rng)
    df["rsi"] = rsi(df["close"], period)
    df["vol20"] = realized_vol(df["close"], 20)
    df["vol60"] = realized_vol(df["close"], 60)
    if {"high", "low"}.issubset(df.columns) and df["high"].notna().any():
        df["atr"] = atr(df, 14)
        df["atr_pct"] = df["atr"] / df["close"] * 100
    else:
        df["atr"] = pd.NA
        df["atr_pct"] = pd.NA
    return df


def rsi_state(v: float) -> str:
    if pd.isna(v):
        return "-"
    if v >= 70:
        return "과매수"
    if v <= 30:
        return "과매도"
    return "중립"
