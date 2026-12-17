# -*- coding: utf-8 -*-
"""
미체결 지정가 주문 자동취소 관리 (명세 4.15)
=========================================
지정가 자동매매의 미체결이 매매 흐름을 끊는 문제를 개선한다.
  · 지정가 주문 후 N분 경과 시 자동 취소하고, (설정 시) 현재가로 재주문.
  · 취소 횟수는 (종목코드+매수/매도+차수) 조합으로 카운트하며, 상한 도달 시 재주문 중단.
  · 카운트는 매니저 재생성(프로그램 재시작) 시 초기화된다.
  · management_list() 로 경과시간·취소횟수를 모니터링한다.

순수 로직 — 실제 취소/재주문/체결감지는 콜백·주문번호 집합으로 주입받는다.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable


@dataclass
class PendingOrder:
    order_no: str
    code: str
    side: str          # "BUY" / "SELL"
    level: int
    qty: int
    price: float
    ts: float          # 주문 시각 (epoch seconds)
    reason: str = ""


class PendingManager:
    def __init__(self, cancel_after_min: float = 5.0, max_cancel: int = 3,
                 reorder: bool = True):
        self.cancel_after_sec = cancel_after_min * 60.0
        self.max_cancel = int(max_cancel)     # 0 = 무제한
        self.reorder = reorder
        self._pending: dict[str, PendingOrder] = {}
        self.cancel_count: dict[tuple, int] = {}   # (code,side,level) → n

    def __len__(self) -> int:
        return len(self._pending)

    def add(self, po: PendingOrder):
        self._pending[po.order_no] = po

    def management_list(self, now: float) -> list[dict]:
        """미체결 관리 목록 (명세 4.15: 경과시간·취소횟수)."""
        out = []
        for po in self._pending.values():
            key = (po.code, po.side, po.level)
            out.append({
                "order_no": po.order_no, "code": po.code, "side": po.side,
                "level": po.level, "qty": po.qty, "price": po.price,
                "elapsed_sec": round(now - po.ts),
                "cancel_count": self.cancel_count.get(key, 0),
            })
        return out

    def sweep(self, now: float, live_order_nos: set,
              prices: dict[str, float],
              cancel_fn: Callable[[PendingOrder], None],
              reorder_fn: Callable[[PendingOrder, float], str | None]) -> list[dict]:
        """1 사이클 처리.
        live_order_nos: 아직 미체결로 남아있는 주문번호 집합.
                        여기에 없으면 체결(또는 외부취소)된 것으로 간주.
        반환: 발생한 액션 리스트({type: filled/cancel/reorder/give_up, po, ...}).
        """
        actions: list[dict] = []
        for oid, po in list(self._pending.items()):
            if oid not in live_order_nos:            # 미체결 목록에서 사라짐 → 체결
                del self._pending[oid]
                actions.append({"type": "filled", "po": po})
                continue
            if now - po.ts < self.cancel_after_sec:  # 아직 대기 시간 안 됨
                continue

            key = (po.code, po.side, po.level)
            cnt = self.cancel_count.get(key, 0)
            cancel_fn(po)                            # 취소 전송
            del self._pending[oid]
            self.cancel_count[key] = cnt + 1
            actions.append({"type": "cancel", "po": po, "count": cnt + 1})

            allow_reorder = self.reorder and (self.max_cancel == 0 or (cnt + 1) <= self.max_cancel)
            if allow_reorder:                        # 현재가로 재주문
                price = prices.get(po.code, po.price)
                new_oid = reorder_fn(po, price)
                if new_oid:
                    npo = PendingOrder(new_oid, po.code, po.side, po.level,
                                       po.qty, price, now, po.reason)
                    self._pending[new_oid] = npo
                    actions.append({"type": "reorder", "po": npo})
            else:
                actions.append({"type": "give_up", "po": po, "count": cnt + 1})
        return actions
