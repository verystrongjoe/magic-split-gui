# -*- coding: utf-8 -*-
"""
매직스플릿 러너 부트스트랩
========================
state/positions.json 시드로 엔진 상태를 복원하고 1 tick(또는 루프)을 돌린다.

안전 등급 (기본이 가장 안전)
  python main.py                     오프라인 시드 시세 + DRY (주문 없음, 원장 안 씀)
  python main.py --paper             📝 페이퍼: 실시세 + 모의체결. **주문이 나가지 않는다.**
                                        원장은 state/positions.paper.json 사본에만 기록
  python main.py --paper --loop      페이퍼 폴링 루프
  python main.py --mock --arm        🧪 키움 모의투자 서버로 진짜 주문 (KIWOOM_TEST_* 키)
  python main.py --live              실전 시세만 조회 + DRY
  python main.py --live --loop --arm 🔴 실전 주문. 진짜 돈이 나간다.

--arm 없이는 주문이 전송되지 않는다(DRY). --paper 는 --arm 을 켜도 네트워크로
주문을 보내지 않으므로, 매수/매도 전 경로를 안전하게 끝까지 검증할 수 있다.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys

from dotenv import load_dotenv

from broker import factory
from engine import schema as S
from engine.seed import build_positions
from runner import TradeRunner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
load_dotenv()

PAPER_STATE = os.path.join(os.path.dirname(__file__), "state", "positions.paper.json")


def paper_state(reset: bool = False) -> str:
    """페이퍼용 원장 사본. 실 원장은 절대 건드리지 않는다."""
    if reset or not os.path.exists(PAPER_STATE):
        shutil.copyfile(S.STATE_PATH, PAPER_STATE)
        print(f"페이퍼 원장 생성: {PAPER_STATE} (실 원장 사본)")
    return PAPER_STATE


def main(argv: list[str]) -> int:
    paper = "--paper" in argv
    mock = "--mock" in argv
    live = "--live" in argv
    loop = "--loop" in argv
    arm = "--arm" in argv
    reset = "--reset" in argv

    mode = "paper" if paper else ("mock" if mock else ("real" if live else None))
    if mode:
        os.environ["MAGICSPLIT_MODE"] = mode
        mode = factory.current_mode()
        label = factory.banner(mode)
    else:
        mode = None                                  # 브로커 연결 없음
        label = "💤 오프라인(시드 시세, 주문 없음)"

    # 페이퍼는 사본 원장을 쓴다 → engine.schema.STATE_PATH 를 통째로 갈아끼움
    state_path = S.STATE_PATH
    if paper:
        state_path = paper_state(reset)
        os.environ["MAGICSPLIT_STATE"] = state_path
        S.STATE_PATH = state_path

    seeded = build_positions(state_path)
    if paper:
        send = "모의체결(네트워크 전송 없음)"
    else:
        send = "ARM(실제 전송)" if arm else "DRY(미전송)"
    print(f"모드: {label}  |  주문: {send}")
    print(f"원장: {os.path.abspath(state_path)}")
    print(f"시드 복원: {len(seeded)}종목 "
          f"({', '.join(sp.name for sp in seeded.values())})")
    locked = [sp.name for sp in seeded.values() if sp.locked]
    if locked:
        print(f"🔒 수량락 {len(locked)}종목: {', '.join(locked)} — 자동매매 차단됨")

    broker = None
    price_provider = None
    if mode:
        try:
            broker = factory.make_broker(mode, state_path=state_path)
            price_provider = broker.fetch_prices
        except Exception as e:
            print(f"브로커 연결 실패: {e}")
            return 1
    else:
        snap = {code: sp.cur_price for code, sp in seeded.items()}
        price_provider = lambda: snap                       # noqa: E731

    # 페이퍼는 주문이 나가지 않으므로 DRY 를 풀어도 안전하다 → 전 경로 검증
    dry_run = not (arm or paper)
    runner = TradeRunner.from_state(broker, dry_run=dry_run, state_path=state_path,
                                    price_provider=price_provider)
    if runner.pending is not None:
        print(f"미체결 자동취소: ON (>{runner.pending.cancel_after_sec/60:.0f}분 취소, "
              f"최대 {runner.pending.max_cancel or '무제한'}회)")

    if loop:
        print("폴링 루프 시작 (Ctrl+C 중지)")
        try:
            runner.run(interval=2.0)
        except KeyboardInterrupt:
            print("\n중지")
    else:
        runner.tick()
        if paper:                       # 지정가 체결·미체결 스윕까지 한 번 더
            runner.sweep_pending()

    print("\n차수 상태:")
    for code, sp in build_positions(state_path).items():
        pos = sp.engine.pos
        print(f"  [{code}] {sp.name}: {pos.level}차 / {pos.total_qty:,}주 "
              f"/ 평단 {pos.avg_price:,.0f}"
              f"{' 🔒' if sp.locked else ''}"
              f"{f' / 확정 {sp.realized_profit:+,.0f}' if sp.realized_profit else ''}")
    if paper and broker is not None:
        print(f"\n페이퍼 계좌: {broker.summary()}")
        if broker.rejects:
            print(f"거부된 주문 {len(broker.rejects)}건: "
                  f"{[r['msg'] for r in broker.rejects][:3]}")
    if runner.pending is not None and len(runner.pending):
        import time as _t
        print(f"\n미체결 대기 {len(runner.pending)}건:")
        for o in runner.pending.management_list(_t.time()):
            print(f"  {o['code']} {o['side']} {o['level']}차 {o['qty']}주 "
                  f"@{o['price']:,.0f} 경과 {o['elapsed_sec']}s 취소 {o['cancel_count']}회")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
