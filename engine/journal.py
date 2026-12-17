# -*- coding: utf-8 -*-
"""
차수 원장 (매수 세부내역 / 완료 내역)
===================================
체결을 state/positions.json 에 반영하는 **유일한** 경로. 주문창·러너 양쪽이 여기를 부른다.
이게 없으면 화면 수량만 늘고 차수는 그대로여서 다음 매수 트리거·익절 계산이 어긋난다.

  · 매수 — 없던 종목이면 1차로 신규 생성, 있던 종목이면 마지막 차수 +1.
           기존 차수를 지정하면 그 차수에 체결을 추가한다 (원본의 '보유 차수에 수량 추가').
  · 매도 — 해당 차수를 completed 로 옮기고 세후 확정손익을 남긴다. 부분매도는 FIFO 차감.
  · 동기화 — 증권사 잔고와 대조해 qty_lock 을 세운다.

⚠ 미체결 주문을 여기에 넣으면 안 된다. 지정가는 체결 확인(잔고/체결내역) 후에 부른다.
"""
from __future__ import annotations

import datetime
import logging
import os

from engine import schema as S
from engine.ledger import FeeModel

log = logging.getLogger(__name__)

STATE_PATH = S.STATE_PATH


class JournalError(ValueError):
    """차수 규칙 위반 (주문차수 초과, 없는 차수 매도 등)."""


def _today() -> str:
    return datetime.date.today().isoformat()


def _now_key(code: str, step: int) -> str:
    return f"{code}-{step}-{datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')}"


def _find_step(pos: dict, step_num: int) -> dict | None:
    for s in pos.get("steps", []):
        if S._i(s.get("step_num")) == step_num:
            return s
    return None


def _fee_of(data: dict) -> FeeModel:
    return FeeModel(**{k: float(v) for k, v in (S.rule_of(data).get("fee") or {}).items()
                       if k in ("buy_fee", "sell_fee", "tax")})


# ------------------------------------------------------------------ 매수
def apply_buy(data: dict, code: str, qty: int, price: float, *,
              step_num: int | None = None, name: str = "",
              date: str = "", order_no: str = "") -> dict:
    """매수 체결을 data(v2 dict)에 반영하고 결과 요약을 반환. 파일 저장은 호출자 몫."""
    qty, price = S._i(qty), S._f(price)
    if qty <= 0 or price <= 0:
        raise JournalError(f"수량/단가가 0 이하입니다 (qty={qty}, price={price})")

    rule = S.rule_of(data)
    positions = data.setdefault("positions", {})
    created = code not in positions
    if created:
        # 원본과 동일하게 '1차 매수가 발생할 때' 종목이 만들어진다 (기본 프리셋 적용)
        positions[code] = S.new_position(code, name, rule, buy_money=qty * price)
    pos = positions[code]
    if name and not pos.get("name"):
        pos["name"] = name

    nxt = S.order_step(pos)                 # = last_step + 1
    step_num = nxt if step_num is None else S._i(step_num)
    if step_num < 1 or step_num > nxt:
        raise JournalError(
            f"[{code}] 주문차수는 {nxt}차 이하만 가능합니다 (요청 {step_num}차). "
            f"보유 차수에 수량을 더하려면 그 차수를 지정하세요.")
    max_bc = S._i(pos.get("max_buycount"), 50)
    if step_num > max_bc:
        raise JournalError(f"[{code}] 관리차수({max_bc})를 넘는 {step_num}차 매수입니다")

    step = _find_step(pos, step_num)
    if step is None:
        step = {"step_num": step_num, "fills": []}
        pos["steps"].append(step)
        pos["steps"].sort(key=lambda s: S._i(s.get("step_num")))
    step["fills"].append({
        "buykey": _now_key(code, step_num),
        "date": date or _today(),
        "qty": qty,
        "price": price,
        "order_no": order_no,
    })
    pos["cur_price"] = price
    return {"code": code, "step_num": step_num, "created": created,
            "step_qty": S.step_qty(step), "step_avg": round(S.step_avg(step), 2),
            "ms_qty": S.position_qty(pos)}


# ------------------------------------------------------------------ 매도
def apply_sell(data: dict, code: str, qty: int, price: float, *,
               step_num: int, date: str = "", order_no: str = "",
               reason: str = "") -> dict:
    """매도 체결 반영. 해당 차수를 완료 내역으로 옮기고 세후 확정손익을 남긴다."""
    qty, price = S._i(qty), S._f(price)
    pos = (data.get("positions") or {}).get(code)
    if pos is None:
        raise JournalError(f"[{code}] 등록되지 않은 종목입니다")
    step = _find_step(pos, S._i(step_num))
    if step is None:
        raise JournalError(f"[{code}] {step_num}차 보유 내역이 없습니다")
    held = S.step_qty(step)
    if qty <= 0 or qty > held:
        raise JournalError(f"[{code}] {step_num}차 매도 수량 오류 (보유 {held}, 요청 {qty})")

    fee = _fee_of(data)
    buy_avg = S.step_avg(step)
    # FIFO 로 차감 — 부분매도 시 남는 물량의 평단이 실제 체결 이력을 따라가도록
    remain, first_date = qty, ""
    for f in list(step["fills"]):
        if remain <= 0:
            break
        fq = S._i(f.get("qty"))
        take = min(fq, remain)
        if not first_date:
            first_date = f.get("date", "")
        f["qty"] = fq - take
        remain -= take
    step["fills"] = [f for f in step["fills"] if S._i(f.get("qty")) > 0]

    net = fee.net_pl(buy_avg, price, qty)
    cost = buy_avg * qty
    row = {
        "step_num": S._i(step_num),
        "buy_date": first_date,
        "buy_price": round(buy_avg, 2),
        "sell_date": date or _today(),
        "sell_price": price,
        "qty": qty,
        "realized_profit": round(net),
        "profit_per": round(net / cost * 100, 2) if cost else 0.0,
        "order_no": order_no,
        "reason": reason,
    }
    pos.setdefault("completed", []).append(row)

    if S.step_qty(step) == 0:               # 전량 매도 → 차수 소멸
        pos["steps"] = [s for s in pos["steps"] if s is not step]
    pos["cur_price"] = price
    return {**row, "code": code, "ms_qty": S.position_qty(pos),
            "last_step": S.last_step_num(pos)}


# ------------------------------------------------------------------ 파일 진입점
def record_fill(code: str, side: str, qty: int, price: float, *,
                step_num: int | None = None, name: str = "", date: str = "",
                order_no: str = "", reason: str = "",
                path: str = STATE_PATH) -> dict:
    """체결 1건을 파일에 반영 (load → 변경 → 원자적 save).

    side: "BUY" | "SELL" (engine.core.Side 값과 동일)
    """
    data = S.load(path)
    side = str(getattr(side, "value", side)).upper()
    if side == "BUY":
        out = apply_buy(data, code, qty, price, step_num=step_num,
                        name=name, date=date, order_no=order_no)
    elif side == "SELL":
        if step_num is None:
            raise JournalError("매도는 차수(step_num)를 지정해야 합니다")
        out = apply_sell(data, code, qty, price, step_num=step_num,
                         date=date, order_no=order_no, reason=reason)
    else:
        raise JournalError(f"알 수 없는 side: {side}")
    S.save(data, path)
    log.info("원장 반영 %s %s %s차 %d주 @%.0f", code, side, out["step_num"], qty, price)
    return out


# ------------------------------------------------------------------ 증권사 대조
def sync_broker(holdings: dict, *, path: str = STATE_PATH,
                save: bool = True) -> dict:
    """증권사 잔고와 대조 — 수량/평단 갱신 + qty_lock 판정.

    holdings: {code: {"name","qty","avg","cur"}}  (KiwoomBroker.fetch_holdings)
    반환: {"locked": [코드…], "unlocked": [코드…], "unregistered": [코드…],
           "missing": [코드…]}
      · locked       : 증권사 수량 ≠ 차수 수량 → 자동매매 차단
      · unregistered : 계좌엔 있는데 원장에 없는 종목 (차수 미등록)
      · missing      : 원장엔 있는데 계좌에 없는 종목 (전량 매도됨)
    """
    data = S.load(path)
    positions = data.setdefault("positions", {})
    locked, unlocked, missing = [], [], []

    for code, pos in positions.items():
        h = holdings.get(code)
        ms = S.position_qty(pos)
        if h is None:
            pos["broker_qty"] = 0
            if ms > 0:
                missing.append(code)
                if not pos.get("qty_lock"):
                    pos["qty_lock"] = True
                    locked.append(code)
            continue
        pos["broker_qty"] = S._i(h.get("qty"))
        if S._f(h.get("avg")):
            pos["broker_avg"] = S._f(h.get("avg"))
        if S._f(h.get("cur")):
            pos["cur_price"] = S._f(h.get("cur"))
        diff = pos["broker_qty"] != ms
        if diff and not pos.get("qty_lock"):
            locked.append(code)
        elif not diff and pos.get("qty_lock"):
            unlocked.append(code)
        pos["qty_lock"] = diff

    unregistered = [c for c in holdings if c not in positions]
    if save and (locked or unlocked or missing or holdings):
        S.save(data, path)
    if locked:
        log.warning("수량락 발생: %s (증권사 수량 ≠ 차수 수량 → 자동매매 차단)", locked)
    return {"locked": locked, "unlocked": unlocked,
            "unregistered": unregistered, "missing": missing}


def completed_rows(path: str = STATE_PATH) -> list[dict]:
    """전 종목의 완료(매도) 내역을 평평하게. 매매내역 화면의 단일 소스.

    러너 자동매도와 주문창 수동매도가 모두 여기로 들어온다
    (state/trades.jsonl 은 append-only 감사 로그로 남는다).
    """
    data = S.load(path)
    out = []
    for code, pos in (data.get("positions") or {}).items():
        for c in pos.get("completed") or []:
            out.append({
                "ts": c.get("sell_date", ""),
                "code": code,
                "name": pos.get("name", code),
                "level": S._i(c.get("step_num")),
                "qty": S._i(c.get("qty")),
                "buy_price": S._f(c.get("buy_price")),
                "sell_price": S._f(c.get("sell_price")),
                "net_pl": S._f(c.get("realized_profit")),
                "rate_pct": S._f(c.get("profit_per")),
                "reason": c.get("reason", ""),
                "buy_date": c.get("buy_date", ""),
            })
    return sorted(out, key=lambda r: (r["ts"], r["code"], r["level"]))


def completed_report(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "net_pl": 0, "win_rate": 0.0, "wins": 0, "losses": 0}
    net = sum(r["net_pl"] for r in rows)
    wins = sum(1 for r in rows if r["net_pl"] > 0)
    return {"n": len(rows), "net_pl": round(net), "wins": wins,
            "losses": len(rows) - wins, "win_rate": round(wins / len(rows) * 100, 1)}


def qty_report(path: str = STATE_PATH) -> list[dict]:
    """종목별 증권사 수량 vs 차수 수량 대조표 (화면 표시용)."""
    data = S.load(path)
    out = []
    for code, pos in (data.get("positions") or {}).items():
        ms = S.position_qty(pos)
        bq = S._i(pos.get("broker_qty"))
        out.append({
            "code": code, "name": pos.get("name", code),
            "broker_qty": bq, "ms_qty": ms, "diff": bq - ms,
            "qty_lock": bool(pos.get("qty_lock")),
            "right_lock": bool(pos.get("right_lock")),
            "last_step": S.last_step_num(pos),
            "order_step": S.order_step(pos),
        })
    return sorted(out, key=lambda r: (not r["qty_lock"], r["name"]))


__all__ = ["record_fill", "apply_buy", "apply_sell", "sync_broker",
           "qty_report", "JournalError", "STATE_PATH"]


if __name__ == "__main__":     # 수동 점검용: python -m engine.journal
    import json as _json
    print(_json.dumps(qty_report(), ensure_ascii=False, indent=2))
    print("state:", os.path.abspath(STATE_PATH))
