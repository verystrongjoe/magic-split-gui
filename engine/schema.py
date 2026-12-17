# -*- coding: utf-8 -*-
"""
state/positions.json 스키마 v2
=============================
매직스플릿 원본 데이터 모델(docs/magicsplit-data-model.md)에 맞춘 구조.

  {
    "schema": 2,
    "rule":    { ... 기본값 — 종목/차수에 값이 없을 때 폴백 ... },
    "protect": { ... 계정 전체 보호설정 ... },
    "positions": {
      "233740": {
        "name", "cur_price", "broker_avg", "broker_qty",
        # A. 종목 전략
        "auto_yn", "auto_buy_yn", "auto_sell_yn", "mode", "max_buycount",
        "buy_ordertype", "sell_ordertype", "booster": {...},
        "qty_lock", "right_lock",
        # B. 차수별 전략
        "steps_info": [{"step_num", "buy_per", "sell_per", "buy_money", "buy_qty"}],
        # C. 차수 원장
        "steps":      [{"step_num", "fills": [{"buykey","date","qty","price","order_no"}]}],
        "completed":  [{"step_num","buy_date","buy_price","sell_date","sell_price",
                        "qty","realized_profit","profit_per"}]
      }
    }
  }

핵심 차이 (v1 대비)
  · 차수별로 매수간격/매도기준/매수금액을 따로 갖는다 (steps_info)
  · 한 차수에 체결이 여러 건 들어갈 수 있다 (steps[].fills)
  · 매도한 차수는 사라지지 않고 completed 로 이동 (확정손익 누적)
  · 매도 기준은 기본이 '세후 순수익률'
  · 증권사 수량과 어긋나면 qty_lock — 자동매매를 막는다

v1(lots[]) 파일은 load() 가 자동으로 v2 로 올린다. 원본 파일은 건드리지 않으며,
save() 를 호출할 때 비로소 v2 로 기록된다.
"""
from __future__ import annotations

import json
import os
import tempfile

SCHEMA_VERSION = 2

# MAGICSPLIT_STATE 로 다른 원장 파일을 가리킬 수 있다 (테스트·샌드박스용).
# 원장은 체결이 기록되는 실데이터이므로, 실험은 반드시 사본에서 한다.
STATE_PATH = (os.environ.get("MAGICSPLIT_STATE")
              or os.path.join(os.path.dirname(__file__), "..", "state", "positions.json"))

# 차수 상한 — 매직스플릿 Pro 기준
MAX_STEP_CAP = 50

DEFAULT_FEE = {"buy_fee": 0.00015, "sell_fee": 0.00015, "tax": 0.0018}

DEFAULT_RULE = {
    "buy_per": 3.0,            # 매수 간격(%) — 직전 차수 체결가 대비 하락폭
    "sell_per": 3.0,           # 매도 기준(%) — 기본은 세후 순수익률
    "sell_basis": "net",       # net(수수료·세금 차감 후) | gross(세전)
    "qty_type": "amount",      # amount(금액식) | qty(수량식)
    "buy_money": 0.0,          # 차수당 매수 금액 (qty_type=amount)
    "buy_qty": 0,              # 차수당 매수 수량 (qty_type=qty)
    "max_buycount": 50,        # 관리차수
    "mode": "auto",
    "auto_yn": True,           # 최상위 자동매매 스위치
    "auto_buy_yn": False,      # 신규 1차는 수동이 원본 기본값
    "auto_sell_yn": True,
    "buy_ordertype": "limit",
    "sell_ordertype": "limit",
    "booster": {"yn": False, "per": 3.0, "money": 0.0, "ordertype": "limit"},
    "fee": dict(DEFAULT_FEE),
    "unfilled_cancel": {"enabled": True, "cancel_after_min": 5, "max_cancel": 3},
}

DEFAULT_PROTECT = {
    # 최대 매입 금액 제한
    "max_account_amount": {"enabled": False, "value": 0.0},
    # 연속 매수 제한 — 매수 직후 window_sec 이내 추가 매수를 1회로 카운트
    "max_consecutive_buy": {"enabled": False, "value": 0, "window_sec": 40},
    "today_max_buy_count_item": {"enabled": False, "value": 0},
    "today_max_buy_count_total": {"enabled": False, "value": 0},
    "today_max_buy_amount_total": {"enabled": False, "value": 0.0},
}

# 종목 레벨 전략 키 (프리셋으로 통째 적용되는 것들)
SYMBOL_STRATEGY_KEYS = ("mode", "auto_yn", "auto_buy_yn", "auto_sell_yn",
                        "max_buycount", "buy_ordertype", "sell_ordertype",
                        "qty_type", "sell_basis", "booster")
STEP_KEYS = ("step_num", "buy_per", "sell_per", "buy_money", "buy_qty")


# ---------------------------------------------------------------- 값 헬퍼
def _f(x, default=0.0) -> float:
    try:
        return float(str(x).replace(",", ""))
    except (TypeError, ValueError):
        return float(default)


def _i(x, default=0) -> int:
    try:
        return int(round(_f(x, default)))
    except (TypeError, ValueError):
        return int(default)


def step_qty(step: dict) -> int:
    """차수 보유 수량 = 그 차수에 쌓인 체결들의 합."""
    return sum(_i(f.get("qty")) for f in step.get("fills", []))


def step_avg(step: dict) -> float:
    """차수 평단 = 체결 가중평균. 매직스플릿의 '차수 매입단가'."""
    q = step_qty(step)
    if q <= 0:
        return 0.0
    return sum(_i(f.get("qty")) * _f(f.get("price")) for f in step.get("fills", [])) / q


def position_qty(pos: dict) -> int:
    """종목의 매직스플릿 기준 보유 수량 (ms_qty)."""
    return sum(step_qty(s) for s in pos.get("steps", []))


def last_step_num(pos: dict) -> int:
    steps = pos.get("steps", [])
    return max((_i(s.get("step_num")) for s in steps), default=0)


def order_step(pos: dict) -> int:
    """주문차수 — 다음 신규 매수가 나갈 차수. 원본과 동일하게 last+1 로 파생."""
    return last_step_num(pos) + 1


def anchor_price(pos: dict) -> float:
    """1차 체결가. steps 가 비면 legacy anchor_price 로 폴백."""
    for s in pos.get("steps", []):
        if _i(s.get("step_num")) == 1:
            return step_avg(s)
    return _f(pos.get("anchor_price"))


# ---------------------------------------------------------------- 조회
def rule_of(data: dict) -> dict:
    """파일의 rule 을 기본값 위에 덮어 완전한 dict 로."""
    r = dict(DEFAULT_RULE)
    r["booster"] = dict(DEFAULT_RULE["booster"])
    r["fee"] = dict(DEFAULT_RULE["fee"])
    for k, v in (data.get("rule") or {}).items():
        if k in ("booster", "fee", "unfilled_cancel") and isinstance(v, dict):
            r[k] = {**r.get(k, {}), **v}
        else:
            r[k] = v
    return r


def symbol_setting(data: dict, code: str, key: str):
    """종목 → rule 순으로 값 해석."""
    pos = data.get("positions", {}).get(code, {})
    if key in pos:
        return pos[key]
    return rule_of(data).get(key)


def step_setting(data: dict, code: str, step_num: int, key: str):
    """차수 → 종목 → rule 순으로 값 해석. 매직스플릿의 우선순위와 동일."""
    pos = data.get("positions", {}).get(code, {})
    for si in pos.get("steps_info", []):
        if _i(si.get("step_num")) == step_num and si.get(key) not in (None, ""):
            return si[key]
    if key in pos and pos[key] not in (None, ""):
        return pos[key]
    return rule_of(data).get(key)


def make_steps_info(rule: dict, count: int, buy_money: float = 0.0) -> list[dict]:
    """차수별 전략 표 생성. 1차의 buy_per 은 진입가 기준이라 0."""
    out = []
    for n in range(1, max(1, min(int(count), MAX_STEP_CAP)) + 1):
        out.append({
            "step_num": n,
            "buy_per": 0.0 if n == 1 else _f(rule.get("buy_per"), 3.0),
            "sell_per": _f(rule.get("sell_per"), 3.0),
            "buy_money": _f(buy_money or rule.get("buy_money")),
            "buy_qty": _i(rule.get("buy_qty")),
        })
    return out


def new_position(code: str, name: str, rule: dict, *,
                 buy_money: float = 0.0, **overrides) -> dict:
    """신규 종목 골격. 1차 매수가 발생할 때 만들어진다 (원본과 동일한 타이밍)."""
    pos = {
        "name": name or code,
        "cur_price": 0.0,
        "broker_avg": 0.0,
        "broker_qty": 0,
        "mode": rule.get("mode", "auto"),
        "auto_yn": bool(rule.get("auto_yn", True)),
        "auto_buy_yn": bool(rule.get("auto_buy_yn", False)),
        "auto_sell_yn": bool(rule.get("auto_sell_yn", True)),
        "max_buycount": _i(rule.get("max_buycount"), 50),
        "buy_ordertype": rule.get("buy_ordertype", "limit"),
        "sell_ordertype": rule.get("sell_ordertype", "limit"),
        "qty_type": rule.get("qty_type", "amount"),
        "sell_basis": rule.get("sell_basis", "net"),
        "booster": dict(rule.get("booster") or DEFAULT_RULE["booster"]),
        "qty_lock": False,
        "right_lock": False,
        "steps_info": make_steps_info(rule, _i(rule.get("max_buycount"), 50), buy_money),
        "steps": [],
        "completed": [],
    }
    pos.update(overrides)
    return pos


# ---------------------------------------------------------------- 마이그레이션
def _migrate_v1(data: dict) -> dict:
    """v1(lots[] + rule.buy_drop_pct/take_profit_pct) → v2.

    · rule:      buy_drop_pct→buy_per, take_profit_pct→sell_per,
                 max_levels→max_buycount, auto_buy/auto_sell→*_yn,
                 order_type→buy/sell_ordertype
    · positions: lots[] → steps[].fills[] (차수당 체결 1건),
                 관측 평균 투입금 → steps_info[].buy_money
    · v1 에는 매도 이력이 없으므로 completed 는 빈 배열로 시작한다.
    """
    old_rule = data.get("rule") or {}
    rule = dict(DEFAULT_RULE)
    rule["booster"] = dict(DEFAULT_RULE["booster"])
    rule["fee"] = dict(old_rule.get("fee") or DEFAULT_FEE)
    rule["unfilled_cancel"] = {**DEFAULT_RULE["unfilled_cancel"],
                               **(old_rule.get("unfilled_cancel") or {})}
    rule["buy_per"] = _f(old_rule.get("buy_drop_pct"), 3.0)
    rule["sell_per"] = _f(old_rule.get("take_profit_pct"), 3.0)
    rule["max_buycount"] = _i(old_rule.get("max_levels"), 50)
    rule["mode"] = old_rule.get("mode", "auto")
    rule["auto_buy_yn"] = bool(old_rule.get("auto_buy", False))
    rule["auto_sell_yn"] = bool(old_rule.get("auto_sell", True))
    ot = old_rule.get("order_type", "limit")
    rule["buy_ordertype"] = rule["sell_ordertype"] = ot
    # v1 은 '세전 N%'로 익절을 계산했다 — 마이그레이션 시 동작을 바꾸지 않도록 gross 유지.
    rule["sell_basis"] = old_rule.get("sell_basis", "gross")
    if "drop_basis" in old_rule:
        rule["drop_basis"] = old_rule["drop_basis"]

    positions = {}
    for code, p in (data.get("positions") or {}).items():
        lots = sorted(p.get("lots") or [], key=lambda x: _i(x.get("level")))
        costs = [_i(l.get("qty")) * _f(l.get("price")) for l in lots]
        buy_money = round(sum(costs) / len(costs)) if costs else 0.0
        max_bc = _i(p.get("max_levels", rule["max_buycount"]), 50)

        sym_rule = dict(rule)
        if "take_profit_pct" in p:
            sym_rule["sell_per"] = _f(p["take_profit_pct"], rule["sell_per"])
        if "buy_drop_pct" in p and not isinstance(p["buy_drop_pct"], list):
            sym_rule["buy_per"] = _f(p["buy_drop_pct"], rule["buy_per"])
        sym_rule["max_buycount"] = max_bc

        pos = new_position(code, p.get("name", code), sym_rule, buy_money=buy_money)
        pos["cur_price"] = _f(p.get("cur_price"))
        pos["broker_avg"] = _f(p.get("broker_avg"))
        pos["broker_qty"] = _i(p.get("broker_qty"))
        if "anchor_price" in p:
            pos["anchor_price"] = _f(p["anchor_price"])
        for k in ("mode", "booster"):
            if k in p:
                pos[k] = p[k]
        if "auto_buy" in p:
            pos["auto_buy_yn"] = bool(p["auto_buy"])
        if "auto_sell" in p:
            pos["auto_sell_yn"] = bool(p["auto_sell"])
        if "order_type" in p:
            pos["buy_ordertype"] = pos["sell_ordertype"] = p["order_type"]
        if "booster_drop_pct" in p:
            pos["booster"] = {**pos["booster"], "per": _f(p["booster_drop_pct"], 3.0)}
        if "base_amount" in p:
            amt = _f(p["base_amount"])
            for si in pos["steps_info"]:
                si["buy_money"] = amt

        pos["steps"] = [{
            "step_num": _i(l.get("level")),
            "fills": [{
                "buykey": f"v1-{code}-{_i(l.get('level'))}",
                "date": l.get("date", ""),
                "qty": _i(l.get("qty")),
                "price": _f(l.get("price")),
                "order_no": "",
            }],
        } for l in lots]
        positions[code] = pos

    return {
        "schema": SCHEMA_VERSION,
        "_comment": data.get("_comment", ""),
        "as_of": data.get("as_of", ""),
        "rule": rule,
        "protect": {k: dict(v) for k, v in DEFAULT_PROTECT.items()},
        "positions": positions,
    }


def _normalize(data: dict) -> dict:
    """v2 파일의 빠진 필드를 기본값으로 채운다 (부분 편집된 파일 방어)."""
    data.setdefault("schema", SCHEMA_VERSION)
    data["rule"] = rule_of(data)
    protect = {k: dict(v) for k, v in DEFAULT_PROTECT.items()}
    for k, v in (data.get("protect") or {}).items():
        if k in protect and isinstance(v, dict):
            protect[k].update(v)
    data["protect"] = protect
    for code, p in (data.get("positions") or {}).items():
        base = new_position(code, p.get("name", code), data["rule"])
        for k, v in base.items():
            p.setdefault(k, v)
        p["steps"] = sorted(p.get("steps") or [], key=lambda s: _i(s.get("step_num")))
        for s in p["steps"]:
            s.setdefault("fills", [])
        if not p.get("steps_info"):
            p["steps_info"] = make_steps_info(data["rule"], _i(p.get("max_buycount"), 50))
    return data


# ---------------------------------------------------------------- I/O
def load(path: str = STATE_PATH) -> dict:
    """v1/v2 어느 쪽이든 읽어서 항상 v2 dict 로 돌려준다 (파일은 안 건드림)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if _i(data.get("schema")) >= 2:
        return _normalize(data)
    return _normalize(_migrate_v1(data))


def save(data: dict, path: str = STATE_PATH) -> None:
    """원자적 저장 — 쓰다 죽어도 원장이 반쯤 잘리지 않도록 tmp→replace."""
    data["schema"] = SCHEMA_VERSION
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".positions-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def migrate_file(path: str = STATE_PATH, backup: bool = True) -> bool:
    """파일을 v2 로 올려서 기록. 이미 v2면 False."""
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    if _i(raw.get("schema")) >= SCHEMA_VERSION:
        return False
    if backup:
        with open(path + ".v1.bak", "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)
    save(_normalize(_migrate_v1(raw)), path)
    return True
