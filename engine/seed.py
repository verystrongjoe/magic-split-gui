# -*- coding: utf-8 -*-
"""
상태 시드 로더 (스키마 v2)
========================
state/positions.json → {종목코드: SplitEngine}

v2 는 매직스플릿 원본 구조를 그대로 따른다 (docs/magicsplit-data-model.md):
  · steps[].fills[]  = 차수 원장 (한 차수에 체결 여러 건)   → Position.lots
  · steps_info[]     = 차수별 전략 (매수간격/매도기준/금액) → SplitConfig.steps
  · qty_lock/right_lock → SplitEngine.locked (신호 자체를 내지 않음)

v1(lots[]) 파일은 engine.schema.load() 가 메모리에서 자동으로 v2 로 올려주므로
이 모듈은 v2 만 신경 쓰면 된다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from engine import schema as S
from engine.core import (SplitEngine, SplitConfig, StepStrategy, FeeRates,
                         Position, Lot, Fill)

STATE_PATH = S.STATE_PATH


@dataclass
class SeededPosition:
    """엔진 + 원본 메타(이름/현재가/차수 원장)를 함께 보관."""
    code: str
    name: str
    cur_price: float
    broker_avg: float
    broker_qty: int
    engine: SplitEngine
    lots_meta: list[dict]                       # [{level,date,qty,price,fills}] 화면용
    completed: list[dict] = field(default_factory=list)   # 완료(매도) 내역
    qty_lock: bool = False
    right_lock: bool = False

    @property
    def ms_qty(self) -> int:
        """매직스플릿 기준 보유 수량 (차수 합)."""
        return self.engine.pos.total_qty

    @property
    def locked(self) -> bool:
        return self.qty_lock or self.right_lock

    @property
    def realized_profit(self) -> float:
        return sum(S._f(c.get("realized_profit")) for c in self.completed)


def _build_config(data: dict, code: str, pos: dict) -> SplitConfig:
    rule = S.rule_of(data)

    def pick(key, default=None):
        v = pos.get(key, rule.get(key, default))
        return default if v in (None, "") else v

    max_bc = S._i(pick("max_buycount", 50), 50)
    steps = [
        StepStrategy(
            step_num=S._i(si.get("step_num")),
            buy_per=S._f(si.get("buy_per"), rule.get("buy_per", 3.0)),
            sell_per=S._f(si.get("sell_per"), rule.get("sell_per", 3.0)),
            buy_money=S._f(si.get("buy_money")),
            buy_qty=S._i(si.get("buy_qty")),
        )
        for si in sorted(pos.get("steps_info") or [],
                         key=lambda x: S._i(x.get("step_num")))
    ]
    fee = rule.get("fee") or {}
    booster = pos.get("booster") or rule.get("booster") or {}
    qty_type = pick("qty_type", "amount")

    return SplitConfig(
        buy_drop_pct=[],                       # v2 는 steps 가 대체
        take_profit_pct=S._f(pick("sell_per", 3.0), 3.0),
        drop_basis="last_fill",
        step_pct=S._f(pick("buy_per", 3.0), 3.0),
        max_levels=max_bc,
        qty_mode="fixed_qty" if qty_type == "qty" else "fixed_amount",
        base_qty=S._i(pick("buy_qty", 0)),
        base_amount=S._f(pick("buy_money", 0)),
        steps=steps,
        sell_basis=pick("sell_basis", "net"),
        fees=FeeRates(
            buy_fee=S._f(fee.get("buy_fee"), 0.00015),
            sell_fee=S._f(fee.get("sell_fee"), 0.00015),
            tax=S._f(fee.get("tax"), 0.0018),
        ),
        mode=pick("mode", "auto"),
        auto_yn=bool(pick("auto_yn", True)),
        auto_buy=bool(pick("auto_buy_yn", False)),
        auto_sell=bool(pick("auto_sell_yn", True)),
        order_type=pick("buy_ordertype", "limit"),
        buy_ordertype=pick("buy_ordertype", "limit"),
        sell_ordertype=pick("sell_ordertype", "limit"),
        booster=bool(booster.get("yn", False)),
        booster_drop_pct=S._f(booster.get("per"), 3.0),
        booster_money=S._f(booster.get("money")),
    )


def _build_position(code: str, pos: dict) -> tuple[Position, list[dict]]:
    lots, meta = [], []
    for st in sorted(pos.get("steps") or [], key=lambda s: S._i(s.get("step_num"))):
        qty, avg = S.step_qty(st), S.step_avg(st)
        if qty <= 0:
            continue
        n = S._i(st.get("step_num"))
        fills = [Fill(S._i(f.get("qty")), S._f(f.get("price")),
                      f.get("date", ""), f.get("order_no", ""))
                 for f in st.get("fills") or []]
        lots.append(Lot(n, qty, avg, fills))
        meta.append({"level": n, "date": fills[0].date if fills else "",
                     "qty": qty, "price": avg, "fills": len(fills)})
    return Position(code=code, anchor_price=S.anchor_price(pos), lots=lots), meta


def load_state(path: str = STATE_PATH) -> dict:
    """항상 v2 dict (v1 파일은 메모리에서 승격)."""
    return S.load(path)


def build_positions(path: str = STATE_PATH) -> dict[str, SeededPosition]:
    """json → {code: SeededPosition}."""
    data = S.load(path)
    out: dict[str, SeededPosition] = {}
    for code, p in (data.get("positions") or {}).items():
        position, meta = _build_position(code, p)
        cfg = _build_config(data, code, p)
        locked = bool(p.get("qty_lock")) or bool(p.get("right_lock"))
        out[code] = SeededPosition(
            code=code,
            name=p.get("name", code),
            cur_price=S._f(p.get("cur_price")),
            broker_avg=S._f(p.get("broker_avg")),
            broker_qty=S._i(p.get("broker_qty")),
            engine=SplitEngine(cfg, position, locked=locked),
            lots_meta=meta,
            completed=list(p.get("completed") or []),
            qty_lock=bool(p.get("qty_lock")),
            right_lock=bool(p.get("right_lock")),
        )
    return out


def build_engines(path: str = STATE_PATH) -> dict[str, SplitEngine]:
    """runner 에 바로 넣을 {code: SplitEngine}."""
    return {code: sp.engine for code, sp in build_positions(path).items()}
