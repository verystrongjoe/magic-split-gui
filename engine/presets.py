# -*- coding: utf-8 -*-
"""
자동매매 설정 프리셋 + 종목별 설정 (명세 4.4 / 4.5)
================================================
· 프리셋: 종목 특성(대형주 vs 경량 코스닥)별 감시 폭을 저장·추가·삭제·수정.
· 종목별 설정: 프리셋 불러오기 또는 직접 세팅 → state/positions.json 에 종목 override 저장.
  (앱은 positions.json mtime 이 바뀌면 자동 재로드)
"""
from __future__ import annotations
import os
import json

from engine import schema as S

_DIR = os.path.dirname(__file__)
PRESETS_PATH = os.path.join(_DIR, "..", "state", "presets.json")
POSITIONS_PATH = S.STATE_PATH


class PresetError(RuntimeError):
    """설정 저장이 거부된 경우 (수량락/권리락 등)."""

# 종목에 적용되는 전략 필드 (스키마 v2 — docs/magicsplit-data-model.md A)
#   프리셋을 적용하면 steps_info(차수별 전략)까지 다시 생성된다.
STRATEGY_KEYS = ["mode", "auto_yn", "auto_buy_yn", "auto_sell_yn",
                 "buy_ordertype", "sell_ordertype", "max_buycount",
                 "qty_type", "sell_basis", "buy_per", "sell_per",
                 "buy_money", "buy_qty", "booster"]

DEFAULT_PRESETS = {
    "대형주(보수 3%/10차)": {
        "mode": "auto", "auto_yn": True, "auto_buy_yn": True, "auto_sell_yn": True,
        "buy_ordertype": "limit", "sell_ordertype": "limit",
        "max_buycount": 10, "qty_type": "amount", "sell_basis": "net",
        "buy_per": 3, "sell_per": 3, "buy_money": 3000000, "buy_qty": 0,
        "booster": {"yn": False, "per": 3, "money": 0, "ordertype": "limit"}},
    "코스닥(공격 5%/20차)": {
        "mode": "auto", "auto_yn": True, "auto_buy_yn": True, "auto_sell_yn": True,
        "buy_ordertype": "limit", "sell_ordertype": "limit",
        "max_buycount": 20, "qty_type": "amount", "sell_basis": "net",
        "buy_per": 5, "sell_per": 5, "buy_money": 2000000, "buy_qty": 0,
        "booster": {"yn": True, "per": 5, "money": 2000000, "ordertype": "limit"}},
    "매도전용": {
        "mode": "auto", "auto_yn": True, "auto_buy_yn": False, "auto_sell_yn": True,
        "buy_ordertype": "limit", "sell_ordertype": "limit",
        "max_buycount": 50, "qty_type": "amount", "sell_basis": "net",
        "buy_per": 3, "sell_per": 3, "buy_money": 3000000, "buy_qty": 0,
        "booster": {"yn": False, "per": 3, "money": 0, "ordertype": "limit"}},
}


class PresetStore:
    def __init__(self, path: str = PRESETS_PATH):
        self.path = path
        if not os.path.exists(path):
            self._write({"presets": DEFAULT_PRESETS})

    def _read(self) -> dict:
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def _write(self, d: dict):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)

    def all(self) -> dict:
        return self._read().get("presets", {})

    def get(self, name: str) -> dict | None:
        return self.all().get(name)

    def save(self, name: str, cfg: dict):
        """프리셋 추가/수정 (STRATEGY_KEYS 만 저장)."""
        d = self._read()
        d.setdefault("presets", {})[name] = {k: cfg[k] for k in STRATEGY_KEYS if k in cfg}
        self._write(d)

    def delete(self, name: str) -> bool:
        d = self._read()
        ok = d.get("presets", {}).pop(name, None) is not None
        self._write(d)
        return ok


def get_symbol_config(code: str, positions_path: str = POSITIONS_PATH) -> dict:
    """종목의 현재 전략 값 (스키마 v2, 종목 → rule 순으로 해석)."""
    d = S.load(positions_path)
    p = d.get("positions", {}).get(code, {})
    rule = S.rule_of(d)
    return {k: p.get(k, rule.get(k)) for k in STRATEGY_KEYS}


def set_symbol_config(code: str, cfg: dict, positions_path: str = POSITIONS_PATH) -> bool:
    """종목별 자동매매 설정 저장 + 차수별 전략(steps_info) 재생성 — 명세 4.5.

    ⚠ 원본은 자동매매 설정 변경 시 수량락이면 저장 자체를 막는다. 여기서도 동일.
    """
    d = S.load(positions_path)
    pos = d.get("positions", {}).get(code)
    if pos is None:
        return False
    if pos.get("qty_lock") or pos.get("right_lock"):
        raise PresetError(
            f"[{code}] 수량락/권리락 상태에서는 자동매매 설정을 바꿀 수 없습니다. "
            f"먼저 차수 조정으로 증권사 수량과 맞추세요.")
    for k in STRATEGY_KEYS:
        if k in cfg:
            pos[k] = cfg[k]
    # 차수별 전략 표를 새 설정으로 다시 깐다 (관리차수/간격/금액 변경 반영).
    # 새 설정에 buy_money 가 없으면(0) 기존 차수 금액을 유지한다 — 0으로 덮으면
    # 매수 수량이 0이 되어 자동매수가 조용히 죽는다 (mock 실기에서 발견).
    merged = {**S.rule_of(d), **{k: pos[k] for k in STRATEGY_KEYS if k in pos}}
    old_money = next((S._f(si.get("buy_money"))
                      for si in pos.get("steps_info", [])
                      if S._f(si.get("buy_money")) > 0), 0.0)
    money = S._f(merged.get("buy_money")) or old_money
    pos["steps_info"] = S.make_steps_info(
        merged, S._i(pos.get("max_buycount"), 50), money)
    S.save(d, positions_path)
    return True


def apply_preset_to_symbol(code: str, preset_name: str,
                           positions_path: str = POSITIONS_PATH,
                           store: PresetStore | None = None) -> bool:
    """프리셋 불러오기 → 종목에 적용 (명세 4.5)."""
    store = store or PresetStore()
    cfg = store.get(preset_name)
    if not cfg:
        return False
    return set_symbol_config(code, cfg, positions_path)
