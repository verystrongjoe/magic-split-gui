# -*- coding: utf-8 -*-
"""
브로커 선택 (안전 등급)
=====================
접속 대상을 한 곳에서 정한다. 흩어져 있으면 어느 화면이 실전에 붙었는지 알 수 없다.

  MAGICSPLIT_MODE=paper   (기본)  주문이 나가지 않는다. 시세만 조회, 체결은 시뮬.
  MAGICSPLIT_MODE=mock            키움 모의투자 (mockapi.kiwoom.com) — 실제 주문 API 경로
  MAGICSPLIT_MODE=real            실전 계좌. 진짜 돈이 나간다.

키는 모드에 따라 다르다 (모의투자에 실전 키를 보내면 인증이 깨진다):
  mock → KIWOOM_TEST_APP_KEY / KIWOOM_TEST_SECRET_KEY
  real → KIWOOM_APP_KEY      / KIWOOM_SECRET_KEY

paper 모드의 시세는 read-only 로 실계좌를 조회해 가져온다(주문 TR 은 호출하지 않는다).
조회조차 원치 않으면 MAGICSPLIT_PAPER_OFFLINE=1 → 원장의 cur_price 를 고정 시세로 쓴다.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

MODES = ("paper", "mock", "real")
LABEL = {"paper": "📝 페이퍼(주문 안 나감)",
         "mock": "🧪 키움 모의투자",
         "real": "🔴 실전 계좌"}


def current_mode() -> str:
    """환경변수 → 모드. 알 수 없는 값이면 가장 안전한 paper."""
    m = (os.getenv("MAGICSPLIT_MODE") or "").strip().lower()
    if m in MODES:
        return m
    if m:
        log.warning("알 수 없는 MAGICSPLIT_MODE=%r → paper 로 강등", m)
    # 레거시 호환: KIWOOM_IS_MOCK 만 있던 시절
    legacy = os.getenv("KIWOOM_IS_MOCK")
    if legacy is not None:
        return "mock" if legacy not in ("0", "false", "False", "") else "real"
    return "paper"


def keys_for(mode: str) -> tuple[str, str]:
    if mode == "mock":
        return (os.getenv("KIWOOM_TEST_APP_KEY") or "",
                os.getenv("KIWOOM_TEST_SECRET_KEY") or "")
    return os.getenv("KIWOOM_APP_KEY") or "", os.getenv("KIWOOM_SECRET_KEY") or ""


def make_kiwoom(mode: str | None = None):
    """키움 REST 브로커 (mock/real). paper 모드에서도 '시세 조회용'으로 쓰인다."""
    from broker.kiwoom import KiwoomBroker
    mode = mode or current_mode()
    ak, sk = keys_for("mock" if mode == "mock" else "real")
    if not ak or not sk:
        raise RuntimeError(
            f"{mode} 모드 API 키가 없습니다 — .env 의 "
            f"{'KIWOOM_TEST_APP_KEY/KIWOOM_TEST_SECRET_KEY' if mode == 'mock' else 'KIWOOM_APP_KEY/KIWOOM_SECRET_KEY'} 확인")
    return KiwoomBroker(ak, sk, is_mock=(mode == "mock"))


def make_broker(mode: str | None = None, state_path: str | None = None):
    """모드에 맞는 브로커. paper 면 PaperBroker, 아니면 KiwoomBroker."""
    mode = mode or current_mode()
    if mode != "paper":
        return make_kiwoom(mode)

    from broker.paper import PaperBroker
    from engine import schema as S
    from engine.ledger import FeeModel

    path = state_path or S.STATE_PATH
    data = S.load(path)
    rule_fee = (S.rule_of(data).get("fee") or {})
    fee = FeeModel(**{k: float(v) for k, v in rule_fee.items()
                      if k in ("buy_fee", "sell_fee", "tax")})
    # 초기 보유를 원장과 똑같이 맞춘다 → 수량락 없이 바로 매매 흐름을 볼 수 있다
    holdings = {
        code: {"name": p.get("name", code), "qty": S.position_qty(p),
               "avg": S.step_avg(p["steps"][0]) if p.get("steps") else 0.0,
               "cur": S._f(p.get("cur_price"))}
        for code, p in (data.get("positions") or {}).items()
        if S.position_qty(p) > 0
    }
    for code, p in (data.get("positions") or {}).items():
        if code in holdings:                      # 평단은 차수 가중평균으로
            q = S.position_qty(p)
            holdings[code]["avg"] = (
                sum(S.step_qty(s) * S.step_avg(s) for s in p["steps"]) / q if q else 0.0)

    provider = None
    if os.getenv("MAGICSPLIT_PAPER_OFFLINE", "") in ("", "0", "false", "False"):
        try:
            kw = make_kiwoom("real" if current_mode() != "mock" else "mock")
            provider = kw.fetch_prices          # 조회 전용 — 주문 TR 은 호출 안 함
        except Exception as e:
            log.warning("페이퍼 시세 소스 연결 실패 (%s) → 원장 cur_price 고정 시세 사용", e)

    deposit = float(os.getenv("MAGICSPLIT_PAPER_DEPOSIT", "50000000"))
    return PaperBroker(holdings=holdings, deposit=deposit,
                       price_provider=provider, fee=fee)


def banner(mode: str | None = None) -> str:
    """화면 상단에 띄울 한 줄. 어느 계좌에 붙었는지 항상 보이게."""
    mode = mode or current_mode()
    return LABEL.get(mode, mode)
