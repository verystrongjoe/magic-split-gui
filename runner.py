"""
실거래 러너
==========
브로커(시세) → 엔진(판단) → 브로커(주문) 루프를 연결한다.

명세 반영:
  · 4.2/4.3 2단계 자동매매 판정 — 전역 auto_enabled + 종목별 mode/auto_buy/auto_sell
  · 4.6 안전장치 — 주문 오류 시 전체 자동매매 자동 중지 + 사용자 알림 콜백
  · 4.7 자동매매 로그 / 4.8 매매내역(순손익) 원장
"""
from __future__ import annotations
import time
import datetime
import logging
from typing import Callable

from engine.core import (SplitEngine, SplitConfig, StepStrategy, FeeRates,
                         Position, OrderIntent, Side, round_to_tick)
from engine.ledger import TradeLedger, FeeModel, log_event
from engine.pending import PendingManager, PendingOrder
from engine.watch import WatchManager, WatchOrder
from engine import journal
from broker.kiwoom import KiwoomBroker

log = logging.getLogger("runner")


class TradeRunner:
    def __init__(self, broker: KiwoomBroker, engines: dict[str, SplitEngine],
                 dry_run: bool = True,
                 price_provider: Callable[[], dict[str, float]] | None = None,
                 names: dict[str, str] | None = None,
                 fee: FeeModel | None = None,
                 on_halt: Callable[[str], None] | None = None,
                 unfilled_cancel: bool = False,
                 cancel_after_min: float = 5.0,
                 max_cancel: int = 3,
                 default_rule: dict | None = None,
                 persist: bool = True,
                 state_path: str | None = None):
        """
        engines: {종목코드: SplitEngine}  — engine.seed.build_engines() 로 시드 복원 가능
        dry_run: True면 주문 전송 안 하고 로그만 (검증용 기본값)
        price_provider: () -> {종목코드: 현재가}. 미지정 시 broker.fetch_prices 사용.
        names: {종목코드: 종목명} (원장 기록용)
        on_halt: 자동매매 전체 중지 시 호출되는 사용자 알림 콜백(메시지) (명세 4.6)
        """
        self.broker = broker
        self.engines = engines
        self.dry_run = dry_run
        self.price_provider = price_provider or (broker.fetch_prices if broker else None)
        self.names = names or {}
        self.ledger = TradeLedger(fee)
        self.on_halt = on_halt
        self.auto_enabled = True          # 전역 자동매매 스위치 (명세 4.6 1순위)
        self._prices: dict[str, float] = {}
        # 미체결 자동취소 (명세 4.15) — 지정가 주문 추적
        self.pending = (PendingManager(cancel_after_min, max_cancel)
                        if unfilled_cancel else None)
        # 예약매수·수익부스터 (명세 4.12/4.13)
        self.watch = WatchManager()
        self.rule = default_rule or {}   # 신규 종목 엔진 생성용 기본 규칙
        # 체결 → 차수 원장(state/positions.json) 반영. DRY 에서는 항상 꺼진다.
        self.persist = persist
        self.state_path = state_path or journal.STATE_PATH

    @classmethod
    def from_state(cls, broker: KiwoomBroker, dry_run: bool = True,
                   state_path: str | None = None,
                   price_provider: Callable[[], dict[str, float]] | None = None,
                   **kw) -> "TradeRunner":
        """state/positions.json 시드로 엔진을 복원해 러너 생성."""
        from engine.seed import build_engines, build_positions, load_state, STATE_PATH
        path = state_path or STATE_PATH
        engines = build_engines(path)
        names = {c: sp.name for c, sp in build_positions(path).items()}
        rule = load_state(path).get("rule", {})
        fee_d = rule.get("fee")
        if fee_d and "fee" not in kw:
            kw["fee"] = FeeModel(**fee_d)   # rule 의 수수료율 반영 (명세 4.18)
        uc = rule.get("unfilled_cancel", {})   # 미체결 자동취소 (명세 4.15)
        if uc and "unfilled_cancel" not in kw:
            kw["unfilled_cancel"] = bool(uc.get("enabled", False))
            kw["cancel_after_min"] = float(uc.get("cancel_after_min", 5))
            kw["max_cancel"] = int(uc.get("max_cancel", 3))
        kw.setdefault("default_rule", rule)    # 신규 종목 엔진 생성용
        kw.setdefault("state_path", path)      # 체결 원장을 같은 파일에 기록
        return cls(broker, engines, dry_run=dry_run,
                   price_provider=price_provider, names=names, **kw)

    # ---------- 증권사 잔고 대조 (수량락) ----------
    def sync_broker(self, holdings: dict | None = None) -> dict:
        """계좌 잔고와 차수 원장을 대조해 qty_lock 을 갱신하고 엔진에 반영한다.
        불일치 종목은 이 시점부터 자동매매가 막힌다 (원본과 동일한 하드 게이트)."""
        if holdings is None:
            if self.broker is None:
                return {}
            holdings = self.broker.fetch_holdings()
        res = journal.sync_broker(holdings, path=self.state_path,
                                  save=not self.dry_run)
        for code in res.get("locked", []):
            if code in self.engines:
                self.engines[code].locked = True
            log_event("qty_lock", code=code)
        for code in res.get("unlocked", []):
            if code in self.engines:
                self.engines[code].locked = False
        if res.get("locked"):
            log.error("수량락 %s — 차수 조정 전까지 자동매매 중지", res["locked"])
        if res.get("unregistered"):
            log.warning("차수 미등록 종목 %s — positions.json 에 차수를 넣어야 관리됩니다",
                        res["unregistered"])
        return res

    # ---------- 자동매매 판정 (명세 4.2/4.3/4.6) ----------
    def _should_auto(self, intent: OrderIntent) -> bool:
        """3단계 판정: 전역 스위치 → 종목 락/최상위 auto_yn → 매수·매도 개별."""
        if not self.auto_enabled:            # 1순위: 전역 (해제 시 전 종목 정지)
            return False
        eng = self.engines[intent.code]
        if eng.locked:                       # 2순위: 수량락/권리락 (원장이 증권사와 불일치)
            return False
        cfg = eng.cfg
        if not cfg.auto_yn:                  # 최상위 종목 스위치
            return False
        if cfg.mode != "auto":               # 3순위: 종목별 매수/매도
            return False
        if intent.side == Side.BUY:
            # 원본 명세: 1차 신규 진입은 수동 전용 — 자동매수는 2차+ 부터.
            # 자동 1차는 예약매수/수익부스터 트리거(reason 명시)만 허용한다.
            if intent.level == 1 and intent.reason not in ("watch_buy_1",
                                                           "booster_buy_1"):
                return False
            return cfg.auto_buy
        return cfg.auto_sell

    def _halt_all(self, reason: str):
        """주문 오류 등으로 전체 자동매매 중지 (명세 4.6)."""
        if self.auto_enabled:
            self.auto_enabled = False
            log.error("자동매매 전체 중지: %s", reason)
            log_event("halt", reason=reason)
            if self.on_halt:
                try:
                    self.on_halt(reason)
                except Exception:
                    pass

    # ---------- 시세 ----------
    def _refresh_prices(self):
        if self.price_provider is None:
            return
        try:
            self._prices = self.price_provider() or {}
        except Exception as e:
            log.warning("시세 갱신 실패: %s", e)

    def _fetch_price(self, code: str) -> float:
        if code not in self._prices:
            raise NotImplementedError(f"[{code}] 시세 없음 — price_provider 확인")
        return self._prices[code]

    # ---------- 체결 반영 + 원장 ----------
    def _persist_fill(self, intent: OrderIntent, fill_price: float,
                      order_no: str = ""):
        """체결을 state/positions.json 차수 원장에 반영 (명세: 차수 = 그라운드 트루스).
        여기서 실패해도 매매는 계속되지만 원장이 어긋나므로 크게 로그를 남긴다."""
        if self.dry_run or not self.persist:
            return
        try:
            journal.record_fill(
                intent.code, intent.side.value, intent.qty, fill_price,
                step_num=intent.level, name=self.names.get(intent.code, ""),
                order_no=order_no, reason=intent.reason, path=self.state_path)
        except Exception as e:
            log.error("원장 반영 실패 %s %s %d차: %s — 차수 조정 필요",
                      intent.code, intent.side.value, intent.level, e)
            log_event("journal_error", code=intent.code, side=intent.side.value,
                      level=intent.level, error=str(e))

    def _apply_and_record(self, intent: OrderIntent, fill_price: float, executed: bool,
                          order_no: str = ""):
        eng = self.engines[intent.code]
        affected = eng.apply_fill(intent.side, intent.level, intent.qty, fill_price,
                                  order_no=order_no)
        if self.dry_run:
            return   # 시뮬레이션(DRY)은 실제 원장/로그 파일에 남기지 않음
        self._persist_fill(intent, fill_price, order_no)
        if intent.side == Side.SELL:
            for lot in affected:          # 청산된 차수 → 순손익 원장 (명세 4.8)
                row = self.ledger.record_close(
                    intent.code, self.names.get(intent.code, ""), lot.level, lot.qty,
                    lot.price, fill_price, intent.reason)
                log.info("청산 %s %d차 순손익 %+,d (%.2f%%)",
                         intent.code, lot.level, row["net_pl"], row["rate_pct"])
            # 졸업(잔고 0) + 수익부스터 → 재진입 감시 등록 (명세 4.13)
            cfg = eng.cfg
            if eng.pos.level == 0 and cfg.booster:
                wo = self.watch.register_booster(
                    intent.code, self.names.get(intent.code, ""), fill_price,
                    cfg.booster_drop_pct, cfg.base_amount, self._today())
                if wo:
                    log.info("수익부스터 재진입 감시 %s @%.0f", intent.code, wo.target_price)
                    log_event("booster_register", code=intent.code, target=wo.target_price)
        log_event("fill", code=intent.code, side=intent.side.value, level=intent.level,
                  qty=intent.qty, price=round(fill_price, 2), reason=intent.reason,
                  executed=executed, dry=self.dry_run)

    def _dispatch(self, intent: OrderIntent, price: float):
        tag = f"[{intent.code}] {intent.reason} {intent.side.value} {intent.qty}주"
        fill_price = intent.price or price

        # DRY-RUN: 전송 없이 상태만 진행(흐름 검증)
        if self.dry_run:
            log.info("DRY %s @ %s", tag, fill_price)
            self._apply_and_record(intent, fill_price, executed=False)
            return

        # 실거래: 2단계 자동매매 판정 통과 못 하면 신호만 남기고 전송 안 함
        if not self._should_auto(intent):
            log.info("SKIP(수동/차단) %s", tag)
            log_event("signal", code=intent.code, side=intent.side.value,
                      level=intent.level, qty=intent.qty, reason=intent.reason)
            return

        try:
            resp = self.broker.send_order(intent)
            ret = resp.get("return_code")
            if ret == 0:
                ono = str(resp.get("ord_no") or "").strip()
                # 지정가 + 미체결관리 켜짐 → 체결 확인 전까지 추적(즉시 반영 안 함)
                if self.pending is not None and intent.price > 0 and ono:
                    self.pending.add(PendingOrder(
                        ono, intent.code, intent.side.value, intent.level,
                        intent.qty, fill_price, time.time(), intent.reason))
                    log.info("PENDING %s | %s", tag, ono)
                else:                                  # 시장가 등 → 즉시 체결 반영
                    log.info("OK  %s | %s", tag, ono)
                    self._apply_and_record(intent, fill_price, executed=True,
                                           order_no=ono)
            else:
                msg = resp.get("return_msg", "")
                log.error("FAIL %s | %s", tag, msg)
                log_event("order_error", code=intent.code, reason=intent.reason,
                          return_code=ret, return_msg=msg)
                self._halt_all(f"주문 오류 {ret}: {msg}")   # 명세 4.6
        except Exception as e:
            log.exception("주문 예외 %s: %s", tag, e)
            log_event("exception", code=intent.code, error=str(e))
            self._halt_all(f"주문 예외: {e}")

    # ---------- 미체결 자동취소 스윕 (명세 4.15) ----------
    def sweep_pending(self, now: float | None = None) -> list[dict]:
        """미체결 지정가 주문: 체결감지 / N분 경과 취소 + 현재가 재주문."""
        if self.pending is None or self.broker is None:
            return []
        now = now if now is not None else time.time()
        try:
            live = set(self.broker.fetch_open_orders().keys())
        except Exception as e:      # 조회 실패 → 오탐 방지 위해 이번 스윕 건너뜀
            log.warning("미체결 조회 실패, 스윕 스킵: %s", e)
            return []

        def cancel_fn(po: PendingOrder):
            try:
                self.broker.cancel_order(po.order_no, po.code, po.qty)
            except Exception as e:
                log.error("취소 실패 %s: %s", po.order_no, e)
            log_event("unfilled_cancel", code=po.code, side=po.side,
                      level=po.level, order_no=po.order_no)

        def reorder_fn(po: PendingOrder, price: float) -> str | None:
            it = OrderIntent(po.code, Side(po.side), po.qty,
                             round_to_tick(price), po.level, po.reason)
            resp = self.broker.send_order(it)
            if resp.get("return_code") == 0:
                log_event("unfilled_reorder", code=po.code, level=po.level,
                          price=round_to_tick(price))
                return str(resp.get("ord_no") or "").strip() or None
            self._halt_all(f"재주문 오류: {resp.get('return_msg')}")
            return None

        actions = self.pending.sweep(now, live, self._prices, cancel_fn, reorder_fn)
        for a in actions:                    # 체결 확인된 주문 → 엔진/원장 반영
            if a["type"] == "filled":
                po = a["po"]
                it = OrderIntent(po.code, Side(po.side), po.qty, po.price,
                                 po.level, po.reason)
                self._apply_and_record(it, po.price, executed=True,
                                       order_no=po.order_no)
                log.info("체결확인 %s %d차 %s", po.code, po.level, po.side)
        return actions

    # ---------- 예약매수·수익부스터 (명세 4.12/4.13) ----------
    @staticmethod
    def _today() -> str:
        return datetime.date.today().isoformat()

    def add_watch(self, code: str, name: str, target_price: float, amount: float,
                  valid_until: str = "") -> tuple[bool, str]:
        """예약 매수 등록 (신규 전용, 최대 100종목).
        '보유 중' = 실제 수량이 있는 종목. 졸업(전량 매도, 0주) 종목은 신규 취급."""
        wo = WatchOrder(code, name, float(target_price), float(amount),
                        valid_until, "manual", "watching", self._today())
        holding = {c for c, e in self.engines.items() if e.pos.total_qty > 0}
        return self.watch.add(wo, holding)

    def _make_engine(self, code: str, base_amount: float) -> SplitEngine:
        """감시 트리거로 신규 진입할 종목의 엔진(rule 기본값, 완전자동)."""
        r = self.rule
        b = r.get("booster") or {}
        fee = r.get("fee") or {}
        max_bc = int(r.get("max_buycount", r.get("max_levels", 50)))
        buy_per = float(r.get("buy_per", r.get("buy_drop_pct", 3.0)))
        sell_per = float(r.get("sell_per", r.get("take_profit_pct", 3.0)))
        ot = r.get("buy_ordertype", r.get("order_type", "market"))
        cfg = SplitConfig(
            buy_drop_pct=[], take_profit_pct=sell_per,
            drop_basis="last_fill", step_pct=buy_per,
            max_levels=max_bc, qty_mode="fixed_amount",
            base_amount=base_amount,
            steps=[StepStrategy(n, 0.0 if n == 1 else buy_per, sell_per, base_amount)
                   for n in range(1, max_bc + 1)],
            sell_basis=r.get("sell_basis", "net"),
            fees=FeeRates(**{k: float(v) for k, v in fee.items()
                             if k in ("buy_fee", "sell_fee", "tax")}),
            mode="auto", auto_yn=True, auto_buy=True, auto_sell=True,
            order_type=ot, buy_ordertype=ot,
            sell_ordertype=r.get("sell_ordertype", ot),
            booster=bool(b.get("yn", r.get("booster", False))),
            booster_drop_pct=float(b.get("per", r.get("booster_drop_pct", 3.0))),
            booster_money=float(b.get("money", 0)))
        return SplitEngine(cfg, Position(code=code))

    def _evaluate_watches(self):
        if len(self.watch) == 0:
            return
        today = self._today()
        for code in list(self.watch.watching):
            price = self._prices.get(code)
            if price is None:
                continue
            action = self.watch.on_quote(code, price, today, auto_on=self.auto_enabled)
            if not action:
                continue
            if action["type"] == "expired":
                log.info("예약매수 만료 %s", code)
                log_event("watch_expired", code=code)
                continue
            wo, qty = action["wo"], action["qty"]     # 도달 → 1차 신규매수
            self.names.setdefault(code, wo.name)
            eng = self._make_engine(code, wo.amount)
            self.engines[code] = eng
            reason = "booster_buy_1" if wo.source == "booster" else "watch_buy_1"
            it = OrderIntent(code, Side.BUY, qty, eng._order_price(price), 1, reason)
            log_event("watch_trigger", code=code, source=wo.source, qty=qty, price=price)
            log.info("예약매수 트리거 %s(%s) 1차 %d주 @%.0f", code, wo.source, qty, price)
            self._dispatch(it, price)

    def tick(self):
        """1 사이클: 시세 갱신 → 미체결 스윕 → 종목 평가 → 예약매수 감시."""
        self._refresh_prices()
        if self.pending is not None and not self.dry_run:
            self.sweep_pending()
        for code, eng in self.engines.items():
            try:
                price = self._fetch_price(code)
            except NotImplementedError:
                log.warning("[%s] 시세 소스 미연결 — 스킵", code)
                continue
            for it in eng.on_quote(code, price):
                self._dispatch(it, price)
        self._evaluate_watches()

    def run(self, interval: float = 1.0, max_ticks: int | None = None):
        n = 0
        while max_ticks is None or n < max_ticks:
            self.tick()
            n += 1
            time.sleep(interval)
