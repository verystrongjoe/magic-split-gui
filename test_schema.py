# -*- coding: utf-8 -*-
"""스키마 v2 · 차수 원장 · 수량락 검증.

  A) v1 → v2 마이그레이션 (동작 불변 확인 포함)
  B) 차수 원장: 신규 종목 1차 / 마지막 차수 +1 / 같은 차수 수량 추가 / 주문차수 초과 거부
  C) 매도: 완료 내역 이동 + 세후 확정손익 / 부분매도
  D) 수량락: 증권사 수량 불일치 → 자동매매 차단
  E) 차수별 전략 + 세후 매도 기준가
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

from engine import schema as S
from engine import journal as J
from engine.core import SplitEngine, SplitConfig, StepStrategy, FeeRates, Position, Side
from engine.seed import build_positions

V1 = {
    "as_of": "2026-06-16",
    "rule": {
        "drop_basis": "last_fill", "buy_drop_pct": 3.0, "take_profit_pct": 3.0,
        "max_levels": 20, "mode": "auto", "auto_buy": False, "auto_sell": True,
        "order_type": "limit",
        "fee": {"buy_fee": 0.00015, "sell_fee": 0.00015, "tax": 0.0018},
        "unfilled_cancel": {"enabled": True, "cancel_after_min": 5, "max_cancel": 3},
    },
    "positions": {
        "005930": {
            "name": "삼성전자", "cur_price": 70000,
            "broker_avg": 75000, "broker_qty": 30, "anchor_price": 80000,
            "take_profit_pct": 4.0,
            "lots": [
                {"level": 1, "date": "2026-01-02", "qty": 10, "price": 80000},
                {"level": 2, "date": "2026-02-02", "qty": 10, "price": 77600},
                {"level": 3, "date": "2026-03-02", "qty": 10, "price": 75272},
            ],
        }
    },
}


def _tmp_v1() -> str:
    d = tempfile.mkdtemp(prefix="ms-schema-")
    p = os.path.join(d, "positions.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(V1, f, ensure_ascii=False)
    return p


def main() -> int:
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        ok &= bool(cond)
        print(f"  {label}: {'OK' if cond else 'FAIL'} {extra}")

    # ── A) 마이그레이션 ──
    print("== A) v1 → v2 마이그레이션 ==")
    path = _tmp_v1()
    d = S.load(path)
    pos = d["positions"]["005930"]
    check("schema=2", d["schema"] == 2)
    check("rule 키 변환", d["rule"]["buy_per"] == 3.0 and d["rule"]["sell_per"] == 3.0
          and d["rule"]["max_buycount"] == 20 and d["rule"]["auto_buy_yn"] is False
          and d["rule"]["buy_ordertype"] == "limit")
    check("v1 은 세전 유지", d["rule"]["sell_basis"] == "gross",
          "(마이그레이션이 익절 시점을 바꾸면 안 됨)")
    check("lots → steps", len(pos["steps"]) == 3 and S.position_qty(pos) == 30)
    check("종목 override → 차수별", all(si["sell_per"] == 4.0 for si in pos["steps_info"]),
          "(take_profit_pct 4% 가 전 차수에)")
    check("주문차수 = last+1", S.order_step(pos) == 4)
    check("anchor = 1차 체결가", S.anchor_price(pos) == 80000)

    # 파일에 기록해도 재로드 결과가 같은가 (v2 왕복)
    S.save(d, path)
    check("v2 왕복 동일", S.load(path)["positions"]["005930"]["steps"] == pos["steps"])

    # ── B) 차수 원장 — 매수 ──
    print("\n== B) 차수 원장: 매수 ==")
    r = J.record_fill("005930", "BUY", 10, 73000, path=path)
    check("마지막 차수 +1", r["step_num"] == 4 and r["created"] is False, f"→ {r['step_num']}차")
    r = J.record_fill("005930", "BUY", 5, 72000, step_num=4, path=path)
    check("같은 차수에 수량 추가", r["step_qty"] == 15
          and abs(r["step_avg"] - (10 * 73000 + 5 * 72000) / 15) < 0.01,
          f"→ {r['step_qty']}주 평단 {r['step_avg']:,.0f}")
    r = J.record_fill("000660", "BUY", 3, 200000, name="SK하이닉스", path=path)
    check("신규 종목 → 1차 생성", r["created"] and r["step_num"] == 1)
    d = S.load(path)
    check("신규 종목 기본전략 적용",
          d["positions"]["000660"]["max_buycount"] == 20
          and len(d["positions"]["000660"]["steps_info"]) == 20)
    try:
        J.record_fill("005930", "BUY", 1, 70000, step_num=9, path=path)
        check("주문차수 초과 거부", False)
    except J.JournalError as e:
        check("주문차수 초과 거부", "주문차수" in str(e))

    # ── C) 매도 → 완료 내역 ──
    print("\n== C) 차수 원장: 매도 ==")
    before = S.position_qty(S.load(path)["positions"]["005930"])
    r = J.record_fill("005930", "SELL", 15, 76000, step_num=4, reason="tp_level_4", path=path)
    d = S.load(path)
    p = d["positions"]["005930"]
    fee = J._fee_of(d)
    expect = fee.net_pl((10 * 73000 + 5 * 72000) / 15, 76000, 15)
    check("차수 소멸", S.last_step_num(p) == 3 and S.position_qty(p) == before - 15)
    check("완료 내역 기록", len(p["completed"]) == 1 and p["completed"][0]["step_num"] == 4)
    check("세후 확정손익", abs(r["realized_profit"] - round(expect)) <= 1,
          f"→ {r['realized_profit']:,}원 ({r['profit_per']}%)")
    J.record_fill("005930", "SELL", 4, 78000, step_num=3, path=path)
    p = S.load(path)["positions"]["005930"]
    step3 = [s for s in p["steps"] if s["step_num"] == 3][0]
    check("부분매도 → 차수 유지", S.step_qty(step3) == 6 and len(p["completed"]) == 2,
          f"→ 3차 잔량 {S.step_qty(step3)}주")
    try:
        J.record_fill("005930", "SELL", 999, 78000, step_num=3, path=path)
        check("보유 초과 매도 거부", False)
    except J.JournalError:
        check("보유 초과 매도 거부", True)

    # ── D) 수량락 ──
    print("\n== D) 수량락 (증권사 대조) ==")
    ms = S.position_qty(S.load(path)["positions"]["005930"])
    res = J.sync_broker({"005930": {"name": "삼성전자", "qty": ms + 7, "avg": 75000, "cur": 70000}},
                        path=path)
    # 000660 은 잔고에 아예 없다 → missing 으로도 잠긴다 (원장만 있고 계좌엔 없음)
    check("불일치 → locked", set(res["locked"]) == {"005930", "000660"},
          f"(계좌 {ms + 7} vs 차수 {ms})")
    check("원장에 없는 계좌 종목 감지", res["unregistered"] == [] and "000660" in res["missing"])
    sp = build_positions(path)
    check("엔진 잠김", sp["005930"].engine.locked and sp["005930"].qty_lock)
    check("잠기면 신호 없음", sp["005930"].engine.on_quote("005930", 1) == [])
    res = J.sync_broker({"005930": {"name": "삼성전자", "qty": ms, "avg": 75000, "cur": 70000}},
                        path=path)
    check("일치 → unlocked", res["unlocked"] == ["005930"]
          and not build_positions(path)["005930"].engine.locked)

    # ── E) 차수별 전략 + 세후 매도 기준 ──
    print("\n== E) 차수별 전략 / 세후 매도 기준 ==")
    fees = FeeRates()
    cfg = SplitConfig(
        buy_drop_pct=[],
        steps=[StepStrategy(1, 0, 3.0, 1_000_000),
               StepStrategy(2, 5.0, 7.0, 2_000_000),
               StepStrategy(3, 10.0, 10.0, 3_000_000)],
        max_levels=3, qty_mode="fixed_amount", sell_basis="net", fees=fees)
    eng = SplitEngine(cfg, Position(code="T", anchor_price=10000,
                                    lots=[]))
    eng.apply_fill(Side.BUY, 1, 100, 10000)
    check("2차 트리거 = 직전 -5%", abs(eng.level_buy_price(2) - 9500) < 1e-6,
          f"→ {eng.level_buy_price(2):,.0f}")
    eng.apply_fill(Side.BUY, 2, 100, 9500)
    check("3차 트리거 = 직전 -10%", abs(eng.level_buy_price(3) - 8550) < 1e-6,
          f"→ {eng.level_buy_price(3):,.0f}")
    # 세후: 그 가격에 팔면 순수익률이 정확히 sell_per 여야 한다
    tp = eng.take_profit_price(2, 9500)
    from engine.ledger import FeeModel
    net = FeeModel(fees.buy_fee, fees.sell_fee, fees.tax).net_pl(9500, tp, 100)
    check("세후 매도가 → 순수익률 일치", abs(net / (9500 * 100) * 100 - 7.0) < 0.01,
          f"→ {tp:,.1f} (순 {net / (9500 * 100) * 100:.2f}%)")
    check("세후가 > 세전가", tp > 9500 * 1.07, f"({tp:,.1f} > {9500 * 1.07:,.1f})")
    # 차수별 금액 → 수량
    check("차수별 금액으로 수량 산정", eng._next_buy_qty(3, 8550) == 3_000_000 // 8550,
          f"→ {eng._next_buy_qty(3, 8550)}주")
    check("관리차수 초과 매수 없음",
          eng.apply_fill(Side.BUY, 3, 10, 8550) is not None
          and eng.on_quote("T", 1) == [])

    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    print("\n" + "=" * 50)
    print("전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
