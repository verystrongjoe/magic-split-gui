# -*- coding: utf-8 -*-
"""
시드 상태 검증
=============
state/positions.json 으로 엔진을 복원하고:
  1) 차수 수량 합 == 키움 계좌 보유수량  교차검증
  2) 차수 가중평균 vs 키움 평균단가  대조(차이 표시)
  3) 복원된 SplitConfig(역산 하락률/차수당 금액/익절%) 출력
  4) 현재가에서 엔진이 내릴 다음 의도(on_quote) 미리보기
실행:  python test_seed.py
"""
from __future__ import annotations
import sys
from engine.seed import build_positions
from engine.core import Side


def main() -> int:
    positions = build_positions()
    print(f"복원된 종목 {len(positions)}개\n")

    all_ok = True
    for code, sp in positions.items():
        eng = sp.engine
        pos = eng.pos
        lot_qty = pos.total_qty
        lot_avg = pos.avg_price
        qty_ok = lot_qty == sp.broker_qty
        all_ok &= qty_ok

        print(f"■ [{code}] {sp.name}")
        print(f"  현재가     : {sp.cur_price:,.0f}")
        print(f"  차수(lots) : {pos.level}차  (anchor 1차가 {pos.anchor_price:,.0f})")
        print(f"  수량 검증  : 차수합 {lot_qty:,} vs 계좌 {sp.broker_qty:,}  "
              f"{'✓ 일치' if qty_ok else '✗ 불일치'}")
        print(f"  평단 대조  : 차수가중 {lot_avg:,.0f} vs 계좌평단 {sp.broker_avg:,.0f}  "
              f"(차이 {lot_avg - sp.broker_avg:+,.0f})")

        cfg = eng.cfg
        nxt = cfg.step(eng.pos.level + 1)      # v2: 차수별 전략
        if nxt is not None:
            print(f"  규칙       : 매수 -{nxt.buy_per}% / 매도 +{nxt.sell_per}%"
                  f"({cfg.sell_basis}) | {eng.pos.level + 1}차 ≈{nxt.buy_money:,.0f}원 "
                  f"| 관리차수 {cfg.max_buycount} | 락={eng.locked}")
        else:
            print(f"  규칙       : {cfg.drop_basis} | 매수 -{cfg.step_pct}%마다 / 익절 +{cfg.take_profit_pct}% "
                  f"| 차수당 ≈{cfg.base_amount:,.0f}원 | 최대 {cfg.max_level}차")

        # 현재가에서 엔진 판단 미리보기 (상태 변경 없음 — 의도만 조회)
        intents = eng.on_quote(code, sp.cur_price)
        if intents:
            for it in intents:
                arrow = "매도" if it.side == Side.SELL else "매수"
                print(f"  ▶ 다음의도 : {arrow} {it.level}차 {it.qty}주 "
                      f"@ {it.price or '시장가'}  ({it.reason})")
        else:
            nxt = pos.level + 1
            if nxt <= cfg.max_level:
                trig = eng.level_buy_price(nxt)
                print(f"  ▶ 다음의도 : 대기 — {nxt}차 매수 트리거 {trig:,.0f} "
                      f"(현재가 {sp.cur_price:,.0f})")
            else:
                print(f"  ▶ 다음의도 : 대기 — 최대차수 도달, 익절 대기")
        print()

    print("=" * 60)
    print("수량 교차검증:", "전부 일치 ✓" if all_ok else "불일치 종목 있음 ✗")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
