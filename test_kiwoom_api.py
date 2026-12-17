# -*- coding: utf-8 -*-
"""
키움 REST API 연결 테스트
========================
.env 의 KIWOOM_APP_KEY / KIWOOM_SECRET_KEY 로 토큰을 발급받아
  1) 예수금 조회 (kt00001)
  2) 계좌 평가잔고 + 보유종목/수량 조회 (kt00018)
를 호출하고 결과를 보기 좋게 출력한다.

실행:
  python test_kiwoom_api.py            # 모의투자(mockapi) 기본
  KIWOOM_IS_MOCK=0 python test_kiwoom_api.py   # 실전(api)

⚠ 조회 전용. 주문은 전송하지 않는다.
"""
from __future__ import annotations
import os
import sys
import json

from dotenv import load_dotenv
from broker.kiwoom import KiwoomBroker

load_dotenv()


def _num(v) -> float:
    """키움 숫자 문자열(부호/공백 포함) → float."""
    try:
        return float(str(v).strip().replace(",", "").lstrip("+"))
    except (ValueError, AttributeError):
        return 0.0


def _fmt(v) -> str:
    return f"{_num(v):,.0f}"


def pick(d: dict, *keys, default=""):
    """여러 후보 키 중 처음 존재하는 값."""
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def find_holdings(balance: dict) -> list[dict]:
    """응답 dict 안에서 보유종목 리스트(list[dict])를 찾아 반환."""
    for v in balance.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            keys = set(v[0].keys())
            if keys & {"stk_cd", "stk_nm", "rmnd_qty", "pur_pric"}:
                return v
    return []


def main() -> int:
    is_mock = os.getenv("KIWOOM_IS_MOCK", "1") not in ("0", "false", "False")

    # 모의/실전 앱키는 별개로 발급된다. 모의는 KIWOOM_TEST_* 를 사용.
    if is_mock:
        app_key = os.getenv("KIWOOM_TEST_APP_KEY")
        secret_key = os.getenv("KIWOOM_TEST_SECRET_KEY")
        key_names = "KIWOOM_TEST_APP_KEY / KIWOOM_TEST_SECRET_KEY"
    else:
        app_key = os.getenv("KIWOOM_APP_KEY")
        secret_key = os.getenv("KIWOOM_SECRET_KEY")
        key_names = "KIWOOM_APP_KEY / KIWOOM_SECRET_KEY"

    if not app_key or not secret_key:
        print(f"✗ .env 에 {key_names} 가 없습니다.")
        return 1

    print(f"환경      : {'모의투자(mockapi)' if is_mock else '실전(api)'}")
    print(f"APP_KEY   : {app_key[:6]}…{app_key[-4:]}")
    broker = KiwoomBroker(app_key, secret_key, is_mock=is_mock)

    # 1) 토큰
    try:
        token = broker._ensure_token()
        print(f"✓ 토큰 발급 성공: {token[:12]}…\n")
    except Exception as e:
        print(f"✗ 토큰 발급 실패: {e}")
        if hasattr(e, "response") and e.response is not None:
            print("  응답:", e.response.text[:500])
        return 1

    # 2) 예수금
    print("── 예수금 (kt00001) " + "─" * 30)
    try:
        dep = broker.fetch_deposit()
        if dep.get("return_code") not in (0, None):
            print("  return:", dep.get("return_code"), dep.get("return_msg"))
        예수금 = pick(dep, "entr", "dnca_tot_amt", "prsm_dpst_aset_amt")
        d2 = pick(dep, "d2_entra", "prsm_dpst")
        print(f"  예수금     : {_fmt(예수금)}")
        if d2:
            print(f"  예수금 D+2 : {_fmt(d2)}")
    except Exception as e:
        print(f"  ✗ 예수금 조회 실패: {e}")
        if hasattr(e, "response") and e.response is not None:
            print("  응답:", e.response.text[:500])

    # 3) 평가잔고 + 보유종목
    print("\n── 계좌 평가잔고 (kt00018) " + "─" * 24)
    try:
        bal = broker.fetch_balance()
    except Exception as e:
        print(f"  ✗ 잔고 조회 실패: {e}")
        if hasattr(e, "response") and e.response is not None:
            print("  응답:", e.response.text[:500])
        return 1

    if bal.get("return_code") not in (0, None):
        print("  return:", bal.get("return_code"), bal.get("return_msg"))

    print(f"  총매입금액 : {_fmt(pick(bal, 'tot_pur_amt'))}")
    print(f"  총평가금액 : {_fmt(pick(bal, 'tot_evlt_amt'))}")
    print(f"  총평가손익 : {_fmt(pick(bal, 'tot_evlt_pl'))}")
    print(f"  총수익률   : {pick(bal, 'tot_prft_rt')} %")
    print(f"  추정자산   : {_fmt(pick(bal, 'prsm_dpst_aset_amt'))}")

    holdings = find_holdings(bal)
    print(f"\n  보유종목 {len(holdings)}개")
    if holdings:
        print(f"  {'종목코드':<10}{'종목명':<16}{'수량':>10}{'매입가':>12}{'현재가':>12}{'평가손익':>14}")
        print("  " + "─" * 74)
        for h in holdings:
            code = pick(h, "stk_cd").lstrip("A")
            name = pick(h, "stk_nm")
            qty = _fmt(pick(h, "rmnd_qty", "hldg_qty"))
            buy = _fmt(pick(h, "pur_pric"))
            cur = _fmt(pick(h, "cur_prc"))
            pl = _fmt(pick(h, "evltv_prft", "evlt_pl"))
            print(f"  {code:<10}{name:<16}{qty:>10}{buy:>12}{cur:>12}{pl:>14}")

    # 원본 응답 저장(디버그용)
    with open("kiwoom_balance_raw.json", "w", encoding="utf-8") as f:
        json.dump(bal, f, ensure_ascii=False, indent=2)
    print("\n✓ 원본 응답 저장: kiwoom_balance_raw.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
