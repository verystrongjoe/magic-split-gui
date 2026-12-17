"""
분할매매(Split-Trading) 엔진 코어
================================
브로커/시세 소스와 완전히 분리된 순수 로직.
시세(quote)를 입력하면 '주문 의도(OrderIntent)' 리스트를 반환한다.
→ 동일 엔진으로 백테스트와 실거래를 모두 돌릴 수 있다.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal
import math


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


# ---------- 설정(Config) ----------

MAX_LEVEL_CAP = 50   # 명세 4.1: 최대 50차


@dataclass
class StepStrategy:
    """차수별 전략 — 매직스플릿 steps_info[] 한 줄.

    원본은 차수마다 매수 간격/매도 기준/투입 금액을 따로 갖는다.
    (docs/magicsplit-data-model.md B 참고)
    """
    step_num: int
    buy_per: float = 3.0     # 매수 간격(%) — 직전 차수 체결가 대비 하락폭. 1차는 0
    sell_per: float = 3.0    # 매도 기준(%) — sell_basis 에 따라 세전/세후
    buy_money: float = 0.0   # 차수 매수 금액 (qty_type="amount")
    buy_qty: int = 0         # 차수 매수 수량 (qty_type="qty")


@dataclass
class FeeRates:
    """매도 기준가 계산용 수수료율. engine.ledger.FeeModel 과 같은 값."""
    buy_fee: float = 0.00015
    sell_fee: float = 0.00015
    tax: float = 0.0018


@dataclass
class SplitConfig:
    """종목별 분할매매 규칙 + 자동매매 정책(명세 4.2/4.3)."""
    # 차수별 '1차 평단 대비 누적 하락률' (양수 %, 예: [0, 5, 10, 15, ...])
    # index 0 = 1차(진입), 이후가 추가매수 트리거.  drop_basis="anchor"에서만 사용.
    buy_drop_pct: list[float]
    # 차수별 목표 수익률 (해당 차수 매수가 대비 +%, 예: 3.0)
    take_profit_pct: float = 3.0
    # 추가매수 트리거 기준
    #   "anchor"    = 1차가 × (1 - buy_drop_pct[level]/100)  (고정 표 방식)
    #   "last_fill" = 직전 차수 체결가 × (1 - step_pct/100)  (매직스플릿: 3%씩 하락마다)
    drop_basis: Literal["anchor", "last_fill"] = "anchor"
    step_pct: float = 3.0          # last_fill 모드의 차수 간 하락 간격(%)
    max_levels: int = 0            # 최대 매수차수(0이면 buy_drop_pct 길이). 상한 50.
    # 수량 정책
    qty_mode: Literal["fixed_qty", "fixed_amount", "martingale"] = "fixed_amount"
    base_qty: int = 0              # fixed_qty 모드
    base_amount: float = 0.0       # fixed_amount/martingale 모드 (1차 투입금)
    martingale_ratio: float = 1.5  # martingale: 차수마다 금액 ×ratio
    # 호가 단위(틱) — 주문가 정렬용
    tick_size: float = 0.0         # 0이면 KRX 규칙 자동 적용
    # ---- 자동매매 정책 (명세 4.2/4.3) ----
    mode: Literal["manual", "auto"] = "manual"   # 신규 1차는 기본 수동
    auto_buy: bool = True          # 자동매수 개별 on/off
    auto_sell: bool = True         # 자동매도 개별 on/off (auto_buy만 끄면 '매도전용')
    order_type: Literal["market", "limit"] = "market"  # 시장가/지정가
    booster: bool = False          # 수익부스터 (명세 4.13): 졸업 시 재진입 감시
    booster_drop_pct: float = 3.0  # 재매수 조건(-N% 하락)
    booster_money: float = 0.0     # 재매수 금액 (0이면 base_amount)
    # ---- 스키마 v2: 차수별 전략 (매직스플릿 steps_info) ----
    steps: list[StepStrategy] = field(default_factory=list)
    # 매도 기준 해석: "gross"=세전 N%, "net"=수수료·세금 차감 후 순수익률 N%
    #   원본 UI 문구: "수수료와 제세금 차감 후 목표 순수익률"
    sell_basis: Literal["gross", "net"] = "gross"
    fees: FeeRates = field(default_factory=FeeRates)
    # 매수/매도 주문유형 분리 (None 이면 order_type 사용)
    buy_ordertype: str | None = None
    sell_ordertype: str | None = None
    auto_yn: bool = True           # 최상위 자동매매 스위치 (종목 단위)

    @property
    def max_level(self) -> int:
        base = self.max_levels if self.max_levels > 0 else (
            len(self.steps) or len(self.buy_drop_pct))
        return min(base, MAX_LEVEL_CAP)

    @property
    def max_buycount(self) -> int:
        """매직스플릿 용어 별칭 — 관리차수."""
        return self.max_level

    def step(self, level: int) -> StepStrategy | None:
        """해당 차수의 전략. 표에 없으면 마지막 행을 이어 쓴다."""
        if not self.steps:
            return None
        for s in self.steps:
            if s.step_num == level:
                return s
        return self.steps[-1]

    def ordertype(self, side: "Side") -> str:
        ot = self.buy_ordertype if side == Side.BUY else self.sell_ordertype
        return ot or self.order_type

    @property
    def is_sell_only(self) -> bool:
        """자동 상태 판정: 매도전용 = 자동인데 매수만 꺼짐."""
        return self.mode == "auto" and self.auto_sell and not self.auto_buy


# ---------- 보유 상태(Position) ----------

@dataclass
class Fill:
    """차수 안의 개별 체결. 매직스플릿 '매수 세부내역' 한 줄."""
    qty: int
    price: float
    date: str = ""
    order_no: str = ""


@dataclass
class Lot:
    """한 차수 보유분. 원본과 동일하게 한 차수에 체결이 여러 건 쌓일 수 있고,
    price 는 그 차수의 평단(전체 평단이 아니라 '차수 매입단가')이다."""
    level: int          # 1-indexed 차수
    qty: int
    price: float
    fills: list[Fill] = field(default_factory=list)

    def add(self, qty: int, price: float, date: str = "", order_no: str = "") -> None:
        """같은 차수에 체결 추가 → 수량 합산 + 평단 재계산."""
        total = self.qty + qty
        self.price = (self.price * self.qty + price * qty) / total if total else price
        self.qty = total
        self.fills.append(Fill(qty, price, date, order_no))


@dataclass
class Position:
    code: str
    anchor_price: float = 0.0      # 1차 진입가 = 차수 계산 기준
    lots: list[Lot] = field(default_factory=list)

    @property
    def level(self) -> int:
        return len(self.lots)

    @property
    def total_qty(self) -> int:
        return sum(l.qty for l in self.lots)

    @property
    def avg_price(self) -> float:
        q = self.total_qty
        if q == 0:
            return 0.0
        return sum(l.qty * l.price for l in self.lots) / q


# ---------- 주문 의도(Intent) ----------

@dataclass
class OrderIntent:
    code: str
    side: Side
    qty: int
    price: float           # 0이면 시장가
    level: int             # 대상 차수
    reason: str            # "buy_level_3", "tp_level_2" 등


# ---------- 호가 단위(KRX) ----------

def krx_tick(price: float) -> float:
    """코스피/코스닥 가격대별 호가단위 (2023.1.25 개편 기준)."""
    if price < 2_000:      return 1
    if price < 5_000:      return 5
    if price < 20_000:     return 10
    if price < 50_000:     return 50
    if price < 200_000:    return 100
    if price < 500_000:    return 500
    return 1_000


def round_to_tick(price: float, tick: float = 0.0) -> int:
    t = tick if tick > 0 else krx_tick(price)
    return int(round(price / t) * t)


def correct_price(price: float, direction: str = "nearest", tick_size: float = 0.0) -> int:
    """호가단위 불일치 가격(예: NXT 중간가)을 정상 호가로 보정 (명세 4.16).
    direction:
      "ask"/"up"   = 매도호가 쪽으로 올림 (빠른 체결)
      "bid"/"down" = 매수호가 쪽으로 내림 (유리한 가격)
      그 외        = 가장 가까운 호가(nearest)
    """
    t = tick_size if tick_size > 0 else krx_tick(price)
    if direction in ("ask", "up"):
        return int(math.ceil(price / t) * t)
    if direction in ("bid", "down"):
        return int(math.floor(price / t) * t)
    return int(round(price / t) * t)


def mid_price(best_bid: float, best_ask: float) -> float:
    """중간가 = 최우선 매수·매도 호가 산술평균 (명세 4.16)."""
    return (best_bid + best_ask) / 2.0


# ---------- 엔진 ----------

class SplitEngine:
    """
    한 종목 = 한 엔진 인스턴스.
    on_quote(현재가) → [OrderIntent...] 반환 (실제 주문은 호출자가 브로커로 전송).
    체결 확정은 apply_fill()로 엔진 상태에 반영한다.
    """

    def __init__(self, cfg: SplitConfig, pos: Position | None = None,
                 locked: bool = False):
        self.cfg = cfg
        self.pos = pos or Position(code="")
        # 수량락/권리락 — 증권사 수량과 어긋나거나 권리 이벤트 미처리 시 True.
        # 원본은 이 상태에서 자동매매 설정 자체를 막는다.
        self.locked = locked

    # --- 차수 기준가 계산 ---
    def level_buy_price(self, level: int) -> float:
        """level(1-indexed) 추가매수 기준가.
        steps     : 직전 체결가 × (1 - 그 차수 buy_per%)   ← 스키마 v2 (차수별)
        last_fill : 직전 체결가 × (1 - step_pct%)
        anchor    : 1차가 × (1 - 누적 drop%)
        """
        st = self.cfg.step(level)
        if st is not None:
            if not self.pos.lots:
                return self.pos.anchor_price
            return self.pos.lots[-1].price * (1 - st.buy_per / 100.0)
        if self.cfg.drop_basis == "last_fill":
            if self.pos.lots:
                return self.pos.lots[-1].price * (1 - self.cfg.step_pct / 100.0)
            return self.pos.anchor_price  # 1차(진입)는 앵커가
        drop = self.cfg.buy_drop_pct[level - 1] / 100.0
        return self.pos.anchor_price * (1 - drop)

    def take_profit_price(self, level: int, buy_price: float) -> float:
        """차수 매도 기준가.

        gross : B × (1 + r)
        net   : 수수료·세금을 떼고도 순수익률이 r 이 되는 가격
                  net = (S-B)q - (B·q·buy_fee + S·q·(sell_fee+tax))  이고
                  net/(B·q) = r  이므로
                  S = B(1 + r + buy_fee) / (1 - sell_fee - tax)
        """
        st = self.cfg.step(level)
        r = (st.sell_per if st is not None else self.cfg.take_profit_pct) / 100.0
        if self.cfg.sell_basis != "net":
            return buy_price * (1 + r)
        f = self.cfg.fees
        denom = 1 - f.sell_fee - f.tax
        if denom <= 0:                      # 비정상 수수료율 → 세전으로 폴백
            return buy_price * (1 + r)
        return buy_price * (1 + r + f.buy_fee) / denom

    def _next_buy_qty(self, level: int, price: float) -> int:
        c = self.cfg
        if price <= 0:                      # 시세 미확보 — 수량 산정 불가
            return 0
        st = c.step(level)
        if st is not None:                  # 스키마 v2: 차수별 금액/수량
            if c.qty_mode == "fixed_qty" or (st.buy_qty and not st.buy_money):
                return int(st.buy_qty or c.base_qty)
            amount = st.buy_money or c.base_amount
            return max(1, math.floor(amount / price)) if amount > 0 else 0
        if c.qty_mode == "fixed_qty":
            return c.base_qty
        if c.qty_mode == "fixed_amount":
            return max(1, math.floor(c.base_amount / price))
        if c.qty_mode == "martingale":
            amount = c.base_amount * (c.martingale_ratio ** (level - 1))
            return max(1, math.floor(amount / price))
        return 0

    def _order_price(self, last_price: float, side: "Side" = None) -> float:
        """시장가=0, 지정가=도달가(현재가)를 호가단위로 정렬 (명세 4.3/4.16).
        매수/매도 주문유형이 다를 수 있어 side 를 받는다."""
        ot = self.cfg.ordertype(side) if side is not None else self.cfg.order_type
        if ot == "limit":
            return round_to_tick(last_price, self.cfg.tick_size)
        return 0.0

    def on_quote(self, code: str, last_price: float) -> list[OrderIntent]:
        """규칙상 실행돼야 할 주문 의도를 계산(신호). auto_buy/auto_sell/mode 로
        실제 자동실행 여부를 걸러내는 것은 러너(2단계 판정) 몫이다."""
        intents: list[OrderIntent] = []
        pos = self.pos
        cfg = self.cfg

        # 수량락/권리락 — 원장이 증권사와 어긋난 상태에서는 어떤 신호도 내지 않는다.
        if self.locked:
            return intents
        # 시세 없음(0) — 조회 실패/신규 종목. 0 을 시세로 믿고 주문하면 안 된다.
        if last_price <= 0:
            return intents

        # 최초 진입(1차): anchor 미설정 상태
        if pos.level == 0:
            if pos.anchor_price == 0.0:
                pos.anchor_price = last_price  # 첫 호가를 앵커로 (실전: 진입가 외부지정 권장)
            qty = self._next_buy_qty(1, last_price)
            if qty > 0:
                intents.append(OrderIntent(
                    code, Side.BUY, qty, self._order_price(last_price, Side.BUY),
                    1, "buy_level_1"))
            return intents

        # --- 매도 검사: 가장 마지막(최근/최저가) 차수부터 익절 ---
        if pos.lots:
            top = pos.lots[-1]
            if last_price >= self.take_profit_price(top.level, top.price):
                intents.append(OrderIntent(
                    code, Side.SELL, top.qty, self._order_price(last_price, Side.SELL),
                    top.level, f"tp_level_{top.level}"))
                return intents  # 한 틱에 매수/매도 동시 발생 방지

        # --- 매수 검사: 다음 차수 기준선 도달 (관리차수 제한) ---
        next_level = pos.level + 1
        if next_level <= cfg.max_level:
            trigger = self.level_buy_price(next_level)
            if last_price <= trigger:
                qty = self._next_buy_qty(next_level, last_price)
                if qty > 0:
                    intents.append(OrderIntent(
                        code, Side.BUY, qty,
                        self._order_price(last_price, Side.BUY),
                        next_level, f"buy_level_{next_level}"))
        return intents

    # --- 체결 반영 ---
    def apply_fill(self, side: Side, level: int, qty: int, price: float,
                   date: str = "", order_no: str = "") -> list[Lot]:
        """체결을 상태에 반영하고, 영향받은 lot 을 반환한다.
        BUY  → 신규 차수 lot 1개. 이미 있는 차수면 그 차수에 합산(원본의 '차수에 수량 추가').
        SELL → 청산된 lot 리스트(순손익 기록용). 부분매도면 수량만 차감."""
        pos = self.pos
        if side == Side.BUY:
            if pos.anchor_price == 0.0 or level == 1:
                pos.anchor_price = price  # 1차 체결가로 앵커 확정
            for lot in pos.lots:
                if lot.level == level:
                    lot.add(qty, price, date, order_no)
                    return [lot]
            lot = Lot(level, qty, price, [Fill(qty, price, date, order_no)])
            pos.lots.append(lot)
            return [lot]
        # SELL → 해당 차수 청산. qty 가 보유보다 적으면 부분매도.
        target = [l for l in pos.lots if l.level == level]
        if not target:
            return []
        lot = target[0]
        if 0 < qty < lot.qty:
            closed = Lot(level, qty, lot.price)
            lot.qty -= qty
            return [closed]
        pos.lots = [l for l in pos.lots if l.level != level]
        return target
