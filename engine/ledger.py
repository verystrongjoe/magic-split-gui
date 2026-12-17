# -*- coding: utf-8 -*-
"""
매매내역 원장 · 자동매매 로그 (명세 4.7 / 4.8)
============================================
· 순손익은 수수료·세금 반영(명세 4.8/4.18).
· 종료된 차수(SELL 체결)를 state/trades.jsonl 에 append.
· 자동매매/오류 이벤트를 state/trade_log.jsonl 에 append.
"""
from __future__ import annotations
import os
import json
import datetime
from dataclasses import dataclass, asdict

STATE_DIR = os.path.join(os.path.dirname(__file__), "..", "state")
TRADES_PATH = os.path.join(STATE_DIR, "trades.jsonl")
LOG_PATH = os.path.join(STATE_DIR, "trade_log.jsonl")


def _now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class FeeModel:
    """수수료·세금율 (명세 4.18: 순손익 계산 필수)."""
    buy_fee: float = 0.00015    # 매수 수수료율 (예: 0.015%)
    sell_fee: float = 0.00015   # 매도 수수료율
    tax: float = 0.0018         # 매도 시 거래세+농특세 (예: 0.18%)

    def net_pl(self, buy_price: float, sell_price: float, qty: int) -> float:
        gross = (sell_price - buy_price) * qty
        fees = (buy_price * qty * self.buy_fee
                + sell_price * qty * (self.sell_fee + self.tax))
        return gross - fees


def _append(path: str, row: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def log_event(kind: str, **fields):
    """자동매매/오류 이벤트 기록 (명세 4.7)."""
    _append(LOG_PATH, {"ts": _now(), "kind": kind, **fields})


class TradeLedger:
    """종료된 차수(순손익) 원장."""

    def __init__(self, fee: FeeModel | None = None, path: str = TRADES_PATH):
        self.fee = fee or FeeModel()
        self.path = path

    def record_close(self, code: str, name: str, level: int, qty: int,
                     buy_price: float, sell_price: float, reason: str = "") -> dict:
        net = self.fee.net_pl(buy_price, sell_price, qty)
        cost = buy_price * qty
        row = {
            "ts": _now(), "code": code, "name": name, "level": level, "qty": qty,
            "buy_price": round(buy_price, 2), "sell_price": round(sell_price, 2),
            "net_pl": round(net), "rate_pct": round(net / cost * 100, 2) if cost else 0.0,
            "reason": reason,
        }
        _append(self.path, row)
        return row

    def closed(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def report(self) -> dict:
        """전체 합산 순손익·승률 (명세 4.8)."""
        rows = self.closed()
        if not rows:
            return {"n": 0, "net_pl": 0, "win_rate": 0.0, "wins": 0, "losses": 0}
        net = sum(r["net_pl"] for r in rows)
        wins = sum(1 for r in rows if r["net_pl"] > 0)
        return {
            "n": len(rows), "net_pl": net,
            "wins": wins, "losses": len(rows) - wins,
            "win_rate": round(wins / len(rows) * 100, 1),
        }

    def by_symbol(self) -> list[dict]:
        """과거 거래 종목 요약 {code,name,건수,순손익,최근매도} (명세 4.9)."""
        return summarize_by_symbol(self.closed())


def summarize_by_symbol(rows: list[dict]) -> list[dict]:
    agg: dict[str, dict] = {}
    for r in rows:
        a = agg.setdefault(r["code"], {"code": r["code"], "name": r.get("name", ""),
                                       "건수": 0, "순손익": 0, "최근매도": ""})
        a["건수"] += 1
        a["순손익"] += r["net_pl"]
        a["최근매도"] = max(a["최근매도"], r["ts"])
        if not a["name"]:
            a["name"] = r.get("name", "")
    return sorted(agg.values(), key=lambda x: x["최근매도"], reverse=True)


def filter_by_holding(sym_rows: list[dict], holding_codes: set, mode: str) -> list[dict]:
    """과거 거래 종목 목록을 보유 여부로 필터 (명세 4.9).
    mode: "held"=현재 보유만 / "all"=과거 거래(보유 포함) / "closed"=과거 거래(보유 미포함)."""
    if mode == "held":
        return [r for r in sym_rows if r["code"] in holding_codes]
    if mode == "closed":
        return [r for r in sym_rows if r["code"] not in holding_codes]
    return list(sym_rows)
