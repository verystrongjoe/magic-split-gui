# -*- coding: utf-8 -*-
"""
자동 감시 주문 — 예약 매수 & 수익부스터 (명세 4.12 / 4.13)
=====================================================
· 예약매수(4.12): 지정가 도달 시 자동으로 '1차 신규 매수'. 신규 전용(보유 종목 등록 불가),
  최대 100종목, 유효일 만료 시 자동 삭제. 자동매매가 켜져 있어야 동작.
· 수익부스터(4.13): 1차까지 매도되어 종목이 '졸업'하면 자동으로 재진입 감시 등록.
  재매수 조건 -N%(하락). -0.01% 등 극소값이면 사실상 즉시 재매수.
· 관리 탭(4.12): 자동감시현황 / 자동실행내역 / 자동실행실패내역 / 히스토리.

순수 로직 — 실제 주문은 호출자(러너)가 트리거 결과를 받아 처리한다.
"""
from __future__ import annotations
from dataclasses import dataclass

MAX_WATCH = 100   # 명세 4.12: 최대 100종목


@dataclass
class WatchOrder:
    code: str
    name: str
    target_price: float       # 이 가격 이하 도달 시 매수
    amount: float             # 1차 진입 금액
    valid_until: str = ""     # "YYYY-MM-DD" 유효일. "" = 무기한
    source: str = "manual"    # manual / booster
    status: str = "watching"  # watching / executed / failed / expired
    created: str = ""
    keep_strategy: bool = True  # booster 재매수 시 기존 자동매매 설정 유지


class WatchManager:
    def __init__(self):
        self.watching: dict[str, WatchOrder] = {}   # code → 감시중 (종목당 1건)
        self.history: list[WatchOrder] = []          # 실행/실패/만료 이력

    def __len__(self) -> int:
        return len(self.watching)

    # ---------- 등록 ----------
    def add(self, wo: WatchOrder, holding_codes: set) -> tuple[bool, str]:
        if wo.code in holding_codes:
            return False, "이미 보유 중(예약매수는 신규 전용)"
        if wo.code in self.watching:
            return False, "이미 감시 중"
        if len(self.watching) >= MAX_WATCH:
            return False, f"최대 {MAX_WATCH}종목 초과"
        self.watching[wo.code] = wo
        return True, "등록됨"

    def remove(self, code: str) -> bool:
        return self.watching.pop(code, None) is not None

    def register_booster(self, code: str, name: str, cur_price: float,
                         drop_pct: float, amount: float, today: str,
                         keep_strategy: bool = True) -> WatchOrder | None:
        """졸업 종목 재진입 감시 등록 (명세 4.13). target = 현재가×(1-drop%)."""
        target = cur_price * (1 - drop_pct / 100.0)
        wo = WatchOrder(code, name, target, amount, "", "booster",
                        "watching", today, keep_strategy)
        ok, _ = self.add(wo, set())        # 졸업 후라 보유 아님
        return wo if ok else None

    # ---------- 평가 ----------
    def _archive(self, code: str):
        wo = self.watching.pop(code, None)
        if wo:
            self.history.append(wo)

    def mark_failed(self, code: str, reason: str = ""):
        wo = self.watching.get(code)
        if wo:
            wo.status = "failed"
            self._archive(code)

    def on_quote(self, code: str, price: float, today: str,
                 auto_on: bool = True) -> dict | None:
        """감시 종목 1건 평가 → 만료/트리거 액션 반환."""
        wo = self.watching.get(code)
        if not wo:
            return None
        if wo.valid_until and today > wo.valid_until:      # 유효일 만료 → 자동 삭제
            wo.status = "expired"
            self._archive(code)
            return {"type": "expired", "wo": wo}
        if not auto_on:                                    # 자동매매 꺼짐 → 미동작(4.12)
            return None
        if price <= wo.target_price:                       # 도달 → 1차 신규매수
            qty = max(1, int(wo.amount // price))
            wo.status = "executed"
            self._archive(code)
            return {"type": "trigger", "wo": wo, "qty": qty, "price": price}
        return None

    # ---------- 관리 탭 (명세 4.12) ----------
    def tab_watching(self) -> list[WatchOrder]:
        return list(self.watching.values())

    def tab_executed(self) -> list[WatchOrder]:
        return [w for w in self.history if w.status == "executed"]

    def tab_failed(self) -> list[WatchOrder]:
        return [w for w in self.history if w.status == "failed"]

    def tab_history(self) -> list[WatchOrder]:
        return list(self.history)
