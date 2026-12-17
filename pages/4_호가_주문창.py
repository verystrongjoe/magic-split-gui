# -*- coding: utf-8 -*-
"""
호가 · 주문창 (명세 3)
====================
선택 종목의 호가를 표시하고, 차수를 지정해 매수·매도·정정/취소 주문을 전송한다.
실주문은 ARM 토글 + 확인 체크 2단계를 통과해야만 전송된다(기본 OFF = 미리보기).
"""
import os
import json

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from engine.core import (OrderIntent, Side, round_to_tick,  # noqa: E402
                         correct_price, mid_price)
from engine.ledger import FeeModel  # noqa: E402
from engine import schema as S      # noqa: E402
from engine import journal as J     # noqa: E402

st.set_page_config(page_title="호가·주문창", layout="wide")
st.markdown("## 🧾 호가 · 주문창")
st.caption("차수 지정 수동주문 · 시장가/지정가 · 미체결 일괄취소 · 실주문은 ARM+확인 필요")

from broker import factory  # noqa: E402
MODE = factory.current_mode()
if MODE == "real":
    st.error(f"**{factory.banner(MODE)}** — ARM+확인을 켜면 진짜 주문이 나갑니다. "
             f"연습은 `MAGICSPLIT_MODE=paper` 로 실행하세요.")
elif MODE == "mock":
    st.warning(f"**{factory.banner(MODE)}** — 모의투자 서버로 실제 주문 API 를 호출합니다 "
               f"(실제 돈은 나가지 않음).")
else:
    st.success(f"**{factory.banner(MODE)}** — 주문이 네트워크로 나가지 않습니다. "
               f"체결은 프로그램 안에서 시뮬레이션됩니다.")

STATE = os.path.join(os.path.dirname(__file__), "..", "state", "positions.json")


@st.cache_resource
def get_broker():
    """접속 대상은 broker.factory 가 정한다 (기본 paper — 주문이 나가지 않음)."""
    from broker import factory
    return factory.make_broker(state_path=STATE)


def positions():
    """스키마 v2 원장. mtime 을 캐시 키로 써서 파일이 바뀌면 바로 반영된다."""
    try:
        mtime = os.path.getmtime(STATE)
    except OSError:
        mtime = 0.0
    return _load_positions(mtime)


@st.cache_data
def _load_positions(mtime: float):
    return S.load(STATE)["positions"]


def _post_fill(o: dict) -> bool:
    """체결 1건을 차수 원장에 반영. 실패해도 주문은 이미 나갔으므로 크게 알린다."""
    try:
        r = J.record_fill(o["code"], o["side"], o["qty"], o["price"],
                          step_num=o["level"], name=o.get("name", ""),
                          order_no=o.get("ono", ""), reason="manual", path=STATE)
        _load_positions.clear()          # 캐시 무효화 → 화면 즉시 반영
        st.session_state.pop("last_order", None)
        if o["side"] == "BUY":
            st.success(f"원장 반영: {r['step_num']}차 {r['step_qty']:,}주 "
                       f"평단 {r['step_avg']:,.0f} "
                       f"{'· 신규 종목 등록' if r.get('created') else ''}")
        else:
            st.success(f"원장 반영: {r['step_num']}차 청산 · 확정손익 "
                       f"{r['realized_profit']:+,}원 ({r['profit_per']}%)")
        return True
    except Exception as e:
        st.error(f"⚠ 주문은 나갔지만 차수 원장 반영에 실패했습니다: {e}\n"
                 f"→ 차수 조정에서 수동으로 맞추세요 (안 맞추면 수량락).")
        return False


pos = positions()
fee = FeeModel()

# ── 종목 선택 ──
opts = {f"{c} · {p['name']}": c for c, p in pos.items()}
opts["+ 직접입력"] = None
c1, c2, c3 = st.columns([2, 1, 1])
sel = c1.selectbox("종목", list(opts))
code = opts[sel] or c2.text_input("종목코드", "005930")
name = pos.get(code, {}).get("name", code)
cur_pos = pos.get(code, {})
NEXT_STEP = S.order_step(cur_pos) if cur_pos else 1
LOCKED = bool(cur_pos.get("qty_lock")) or bool(cur_pos.get("right_lock"))
if c3.button("🔍 호가 조회", use_container_width=True):
    try:
        st.session_state.ob = get_broker().fetch_orderbook(code)
        st.session_state.ob_code = code
        st.session_state.ob_err = None
    except Exception as e:
        st.session_state.ob = None
        st.session_state.ob_err = str(e)

ob = st.session_state.get("ob") if st.session_state.get("ob_code") == code else None
cur = ob["cur"] if ob and ob.get("cur") else float(pos.get(code, {}).get("cur_price", 0) or 0)

# ── 호가 사다리 ──
left, right = st.columns([1, 1])
with left:
    st.markdown(f"#### 호가 — {name} ({code})")
    if st.session_state.get("ob_err"):
        st.warning(f"호가 조회 실패: {st.session_state['ob_err'][:80]} — 현재가만 사용")
    if ob and (ob["asks"] or ob["bids"]):
        rows = ([{"구분": "매도", "호가": p, "잔량": q} for p, q in reversed(ob["asks"])]
                + [{"구분": "매수", "호가": p, "잔량": q} for p, q in ob["bids"]])
        lad = pd.DataFrame(rows)

        def _c(row):
            color = "#1f63c4" if row["구분"] == "매도" else "#d6322c"
            return [f"color:{color}"] * len(row)

        st.dataframe(lad.style.apply(_c, axis=1)
                     .format({"호가": "{:,.0f}", "잔량": "{:,.0f}"}),
                     use_container_width=True, hide_index=True, height=430)
    else:
        st.info("‘호가 조회’를 누르면 10단계 호가가 표시됩니다.")
    st.metric("현재가(참고)", f"{cur:,.0f}")

# ── 주문 폼 ──
with right:
    st.markdown("#### 주문")
    if LOCKED:
        st.error(f"🔒 [{name}] 수량락/권리락 — 차수 원장이 계좌와 어긋납니다. "
                 f"차수 조정 후 주문하세요.")
    side = st.radio("구분", ["매수", "매도"], horizontal=True)
    o1, o2 = st.columns(2)
    # 주문차수: 원본과 동일하게 보유 마지막 차수 +1 이 상한.
    # 그 이하를 고르면 '보유 차수에 수량 추가'가 된다.
    max_step = NEXT_STEP if side == "매수" else max(1, NEXT_STEP - 1)
    level = o1.number_input("차수", 1, max(1, max_step), max(1, max_step),
                            help=f"주문차수 상한 {max_step}차 "
                                 f"(보유 마지막 {NEXT_STEP - 1}차)")
    otype = o2.radio("주문방식", ["지정가", "시장가", "중간가"], horizontal=True)

    mid_dir = "ask"
    if otype == "중간가":       # 명세 4.16: 중간가 + 보정방향
        dlabel = st.radio("호가 보정 방향", ["매도호가쪽(빠른 체결)", "매수호가쪽(유리한 가격)"],
                          horizontal=True)
        mid_dir = "ask" if "매도" in dlabel else "bid"
    price = st.number_input("주문가(지정가)", min_value=0.0,
                            value=float(round_to_tick(cur)) if cur else 0.0, step=1.0,
                            disabled=(otype != "지정가"))
    qty = st.number_input("수량", 1, 1_000_000, 1)

    # 유효 주문가 계산
    if otype == "시장가":
        eff_price, ref_price = 0, cur
    elif otype == "중간가":
        if ob and ob["asks"] and ob["bids"]:
            mp = mid_price(ob["bids"][0][0], ob["asks"][0][0])
            eff_price = correct_price(mp, mid_dir)
            ref_price = eff_price
            st.caption(f"중간가 {mp:,.1f} → **{eff_price:,.0f}** 로 보정 "
                       f"({'매도호가↑' if mid_dir=='ask' else '매수호가↓'})")
        else:
            eff_price, ref_price = round_to_tick(cur), cur
            st.warning("중간가는 호가가 필요합니다 — ‘호가 조회’ 후 사용하세요.")
    else:  # 지정가
        eff_price, ref_price = round_to_tick(price), (price or cur)
    amount = ref_price * qty
    fees = (amount * fee.buy_fee if side == "매수"
            else amount * (fee.sell_fee + fee.tax))
    ptxt = "시장가" if otype == "시장가" else f"{otype} {eff_price:,.0f}"
    st.caption(f"주문금액 ≈ **{amount:,.0f}원** · 예상 수수료·세금 ≈ {fees:,.0f}원 · {ptxt}")

    st.divider()
    arm = st.toggle("🔴 실주문 ARM", value=False,
                    help="켜야 실제 주문 전송 가능. 기본은 미리보기만.")
    confirm = st.checkbox("전송 확인 (되돌릴 수 없음)", value=False, disabled=not arm)
    if st.button(f"{side} 주문 전송", type="primary", use_container_width=True,
                 disabled=LOCKED):
        if not (arm and confirm):
            st.warning("미리보기 상태입니다. 실제 전송은 ARM + 전송 확인을 모두 켜세요.")
        else:
            intent = OrderIntent(code, Side.BUY if side == "매수" else Side.SELL,
                                 int(qty), eff_price, int(level), "manual")
            try:
                resp = get_broker().send_order(intent)
                if resp.get("return_code") == 0:
                    ono = str(resp.get("ord_no", "")).strip()
                    st.success(f"주문 전송됨 · 주문번호 {ono}")
                    # 차수 원장은 '전송'이 아니라 '체결' 시점에 쓴다.
                    #   시장가 → 즉시 체결로 보고 반영
                    #   지정가 → 미체결로 남을 수 있으므로 아래 [체결 확인 → 원장 반영]에서
                    st.session_state.last_order = {
                        "code": code, "name": name, "side": intent.side.value,
                        "qty": int(qty), "price": float(eff_price or ref_price),
                        "level": int(level), "ono": ono,
                        "market": otype == "시장가",
                    }
                    if otype == "시장가":
                        _post_fill(st.session_state.last_order)
                else:
                    st.error(f"주문 거부: {resp.get('return_code')} {resp.get('return_msg')}")
            except Exception as e:
                st.error(f"전송 예외: {e}")

# ── 미체결 목록 + 일괄취소 ──
st.divider()
st.markdown("#### 미체결")
mc1, mc2 = st.columns([1, 3])
if mc1.button("미체결 조회"):
    try:
        st.session_state.open_orders = get_broker().fetch_open_orders()
    except Exception as e:
        st.session_state.open_orders = {}
        st.error(f"미체결 조회 실패: {e}")

oo = st.session_state.get("open_orders", {})

# ── 체결 확인 → 차수 원장 반영 (지정가 경로) ──
lo = st.session_state.get("last_order")
if lo and not lo.get("market"):
    still_open = lo["ono"] in oo
    with st.container(border=True):
        st.markdown(f"**원장 미반영 주문** — {lo['name']} {lo['side']} "
                    f"{lo['level']}차 {lo['qty']:,}주 @{lo['price']:,.0f} "
                    f"(주문번호 {lo['ono']})")
        if still_open:
            st.info("아직 미체결입니다. 체결되면 이 자리에서 원장에 반영하세요.")
        else:
            st.warning("미체결 목록에 없습니다 → 체결(또는 취소)된 상태입니다. "
                       "**체결된 경우에만** 반영하세요.")
        b1, b2 = st.columns(2)
        if b1.button("체결 확인 → 원장 반영", disabled=still_open,
                     use_container_width=True, type="primary"):
            _post_fill(lo)
            st.rerun()
        if b2.button("취소됨 (반영 안 함)", use_container_width=True):
            st.session_state.pop("last_order", None)
            st.rerun()

if not oo:
    st.info("‘미체결 조회’로 현재 미체결 주문을 불러옵니다.")
else:
    df = pd.DataFrame([{"주문번호": k, **v} for k, v in oo.items()])
    st.dataframe(df, use_container_width=True, hide_index=True)
    picks = st.multiselect("취소할 주문번호", list(oo.keys()))
    if st.button("선택 일괄취소", disabled=not picks):
        b = get_broker()
        done = 0
        for ono in picks:
            info = oo.get(ono, {})
            try:
                b.cancel_order(ono, info.get("code", code),
                               int(float(info.get("remain", 0)) or qty))
                done += 1
            except Exception as e:
                st.error(f"{ono} 취소 실패: {e}")
        st.success(f"{done}건 취소 요청 완료")
