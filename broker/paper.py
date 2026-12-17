# -*- coding: utf-8 -*-
"""
페이퍼 브로커 (모의체결)
=====================
**주문을 어디로도 보내지 않는다.** 네트워크로 나가는 건 시세 조회뿐이고,
매수/매도는 프로그램 안에서 체결을 흉내 낸다.

KiwoomBroker 와 같은 인터페이스라 러너·주문창이 코드 변경 없이 그대로 돌아가고,
  엔진 신호 → 주문 → 미체결 관리 → 체결 감지 → 차수 원장 → 수량락
전 경로를 실제와 동일하게 태울 수 있다. DRY-RUN 과 다른 점이 이것이다.
DRY 는 주문 단계에서 끊기지만, 페이퍼는 끝까지 간다.

체결 규칙
  · 시장가 → 즉시 현재가로 체결
  · 지정가 → 미체결로 남았다가 시세가 닿으면 체결
             (매수: 현재가 ≤ 주문가 / 매도: 현재가 ≥ 주문가)
  · 수수료·세금은 예수금에 반영

시세 소스
  · price_provider 를 주면 그걸 쓴다 (실계좌 '조회'만 하는 브로커도 가능 — 주문은 안 나감)
  · 없으면 set_prices() 로 직접 넣는다 (시나리오 테스트)
"""
from __future__ import annotations

import itertools
import logging
import threading
from typing import Callable

from engine.core import OrderIntent, Side
from engine.ledger import FeeModel

log = logging.getLogger(__name__)


class PaperBroker:
    def __init__(self, holdings: dict | None = None, deposit: float = 50_000_000,
                 price_provider: Callable[[], dict[str, float]] | None = None,
                 fee: FeeModel | None = None, names: dict | None = None):
        """
        holdings: {code: {"name","qty","avg","cur"}} 초기 보유 (원장 사본과 맞춰 두면
                  수량락이 걸리지 않는다). engine.journal 의 형식과 동일.
        """
        self._lock = threading.Lock()
        self.deposit = float(deposit)
        self.fee = fee or FeeModel()
        self.names = dict(names or {})
        self.price_provider = price_provider
        self._prices: dict[str, float] = {}
        self._orders: dict[str, dict] = {}      # 미체결 {주문번호: {...}}
        self._seq = itertools.count(1)
        self.fills: list[dict] = []             # 체결 로그 (검증용)
        self.rejects: list[dict] = []
        self.holdings: dict[str, dict] = {}
        for code, h in (holdings or {}).items():
            self.holdings[code] = {
                "name": h.get("name", code),
                "qty": int(h.get("qty", 0)),
                "avg": float(h.get("avg", 0.0)),
                "cur": float(h.get("cur", 0.0)),
            }
            self.names.setdefault(code, self.holdings[code]["name"])
            self._prices[code] = self.holdings[code]["cur"]

    # ---------- 시세 ----------
    def set_prices(self, prices: dict) -> None:
        """시나리오 주입. 넣을 때마다 미체결 체결 조건을 재평가한다."""
        with self._lock:
            for c, p in prices.items():
                self._prices[c] = float(p)
                if c in self.holdings:
                    self.holdings[c]["cur"] = float(p)
        self._match()

    def _refresh(self) -> None:
        if self.price_provider is None:
            return
        try:
            self.set_prices(self.price_provider() or {})
        except Exception as e:
            log.warning("페이퍼 시세 갱신 실패: %s", e)

    def fetch_prices(self) -> dict[str, float]:
        self._refresh()
        with self._lock:
            return {c: p for c, p in self._prices.items() if p > 0}

    def fetch_holdings(self) -> dict[str, dict]:
        self._refresh()
        with self._lock:
            return {c: dict(h) for c, h in self.holdings.items() if h["qty"] > 0}

    def fetch_balance(self) -> dict:
        h = self.fetch_holdings()
        tot_pur = sum(v["avg"] * v["qty"] for v in h.values())
        tot_evl = sum(v["cur"] * v["qty"] for v in h.values())
        return {
            "tot_pur_amt": str(int(tot_pur)), "tot_evlt_amt": str(int(tot_evl)),
            "tot_evlt_pl": str(int(tot_evl - tot_pur)),
            "prsm_dpst_aset_amt": str(int(self.deposit + tot_evl)),
            "acnt_evlt_remn_indv_tot": [
                {"stk_cd": c, "stk_nm": v["name"], "rmnd_qty": str(v["qty"]),
                 "pur_pric": str(int(v["avg"])), "cur_prc": str(int(v["cur"]))}
                for c, v in h.items()],
            "return_code": 0, "return_msg": "페이퍼",
        }

    def fetch_deposit(self) -> dict:
        return {"entr": str(int(self.deposit)), "return_code": 0}

    def fetch_deposit_amount(self) -> float:
        return float(self.deposit)

    def fetch_orderbook(self, code: str) -> dict:
        """호가는 현재가 기준 ±틱으로 가짜 사다리를 만든다 (주문창 미리보기용)."""
        from engine.core import krx_tick
        cur = self._prices.get(code, 0.0)
        t = krx_tick(cur) if cur else 1
        asks = [(cur + t * n, 100 * n) for n in range(1, 11)]
        bids = [(cur - t * n, 100 * n) for n in range(1, 11)]
        return {"cur": cur, "asks": asks, "bids": bids, "raw": {"paper": True}}

    # ---------- 주문 ----------
    def send_order(self, intent: OrderIntent) -> dict:
        """주문 접수. 어디로도 전송하지 않는다."""
        code, qty = intent.code, int(intent.qty)
        if qty <= 0:
            return self._reject(intent, "수량이 0입니다")
        price = float(intent.price or 0)
        cur = self._prices.get(code, 0.0)
        if intent.side == Side.SELL:
            held = self.holdings.get(code, {}).get("qty", 0)
            reserved = sum(o["qty"] for o in self._orders.values()
                           if o["code"] == code and o["side"] == "SELL")
            if qty > held - reserved:
                return self._reject(intent, f"보유 부족 (보유 {held}, 미체결매도 {reserved})")
        else:
            need = (price or cur) * qty * (1 + self.fee.buy_fee)
            if need > self.deposit:
                return self._reject(intent, f"예수금 부족 (필요 {need:,.0f}, 보유 {self.deposit:,.0f})")

        ono = f"P{next(self._seq):06d}"
        with self._lock:
            self._orders[ono] = {
                "ord_no": ono, "code": code, "side": intent.side.value,
                "qty": qty, "price": price, "level": intent.level,
                "reason": intent.reason, "remain": qty,
            }
        if price == 0:                        # 시장가 → 즉시 체결
            self._fill(ono, cur)
        else:
            self._match()                     # 이미 조건 충족이면 바로 체결
        return {"return_code": 0, "ord_no": ono, "return_msg": "페이퍼 접수"}

    def _reject(self, intent: OrderIntent, msg: str) -> dict:
        self.rejects.append({"code": intent.code, "side": intent.side.value,
                             "level": intent.level, "msg": msg})
        log.warning("페이퍼 주문 거부 [%s] %s: %s", intent.code, intent.side.value, msg)
        return {"return_code": 40, "return_msg": msg}

    def cancel_order(self, orig_order_no: str, code: str, qty: int) -> dict:
        with self._lock:
            o = self._orders.pop(str(orig_order_no), None)
        if o is None:
            return {"return_code": 41, "return_msg": "없는 주문번호"}
        return {"return_code": 0, "return_msg": "페이퍼 취소"}

    def fetch_open_orders(self) -> dict[str, dict]:
        # 실제 거래소는 계속 체결시킨다 → 조회 시점에도 조건을 재평가한다.
        self._refresh()
        self._match()
        with self._lock:
            return {k: dict(v) for k, v in self._orders.items() if v["remain"] > 0}

    # ---------- 체결 ----------
    def _match(self) -> None:
        """시세가 닿은 지정가 주문을 체결시킨다."""
        for ono, o in list(self._orders.items()):
            cur = self._prices.get(o["code"], 0.0)
            if cur <= 0 or o["price"] <= 0:
                continue
            hit = (cur <= o["price"]) if o["side"] == "BUY" else (cur >= o["price"])
            if hit:
                self._fill(ono, o["price"])     # 지정가는 주문가로 체결

    def _fill(self, ono: str, price: float) -> None:
        with self._lock:
            o = self._orders.pop(ono, None)
        if o is None:
            return
        code, qty = o["code"], o["qty"]
        price = float(price or self._prices.get(code, 0.0))
        h = self.holdings.setdefault(code, {"name": self.names.get(code, code),
                                            "qty": 0, "avg": 0.0, "cur": price})
        if o["side"] == "BUY":
            cost = price * qty
            self.deposit -= cost + cost * self.fee.buy_fee
            total = h["qty"] + qty
            h["avg"] = (h["avg"] * h["qty"] + cost) / total if total else price
            h["qty"] = total
        else:
            proceeds = price * qty
            self.deposit += proceeds - proceeds * (self.fee.sell_fee + self.fee.tax)
            h["qty"] = max(0, h["qty"] - qty)
            if h["qty"] == 0:
                h["avg"] = 0.0
        h["cur"] = price
        self.fills.append({"ord_no": ono, "code": code, "side": o["side"],
                           "level": o["level"], "qty": qty, "price": price,
                           "reason": o["reason"]})
        log.info("페이퍼 체결 %s %s %d차 %d주 @%.0f (예수금 %s)",
                 code, o["side"], o["level"], qty, price, f"{self.deposit:,.0f}")

    # ---------- 요약 ----------
    def summary(self) -> dict:
        h = self.fetch_holdings()
        val = sum(v["cur"] * v["qty"] for v in h.values())
        return {"예수금": round(self.deposit), "평가금액": round(val),
                "추정자산": round(self.deposit + val), "종목수": len(h),
                "체결": len(self.fills), "미체결": len(self._orders),
                "거부": len(self.rejects)}
