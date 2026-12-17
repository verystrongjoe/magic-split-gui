# -*- coding: utf-8 -*-
"""
자동매매 설정 · 프리셋 (명세 4.4 / 4.5)
=====================================
· 프리셋 관리: 저장·추가·삭제·수정.
· 종목별 설정: 프리셋 불러오기 또는 직접 세팅 → positions.json 저장(앱 자동 반영).
"""
import os
import json

import streamlit as st

from engine.presets import (PresetStore, PresetError, get_symbol_config,
                            set_symbol_config, apply_preset_to_symbol, POSITIONS_PATH)
from engine.journal import qty_report
from engine import schema as S

st.set_page_config(page_title="자동매매 설정", layout="wide")
st.markdown("## ⚙️ 자동매매 설정 · 프리셋")
st.caption("종목 특성별 감시 폭을 프리셋으로 관리하고, 종목에 불러와 적용합니다 (명세 4.4/4.5)")

store = PresetStore()


def _idx(options, value, default=0):
    try:
        return options.index(value)
    except ValueError:
        return default


def config_form(key: str, d: dict) -> dict:
    """전략 입력 폼 (스키마 v2). 매직스플릿 자동매매 설정 화면과 항목을 맞춘다."""
    d = d or {}
    b = d.get("booster") or {}
    c1, c2, c3 = st.columns(3)
    mode = c1.selectbox("모드", ["auto", "manual"],
                        index=_idx(["auto", "manual"], d.get("mode", "auto")),
                        key=key + "mode")
    bot = c2.selectbox("매수 주문방식", ["limit", "market"],
                       index=_idx(["limit", "market"], d.get("buy_ordertype", "limit")),
                       key=key + "bot")
    sot = c3.selectbox("매도 주문방식", ["limit", "market"],
                       index=_idx(["limit", "market"], d.get("sell_ordertype", "limit")),
                       key=key + "sot")
    c4, c5, c6 = st.columns(3)
    max_bc = c4.number_input("관리차수", 1, 50, int(d.get("max_buycount", 10) or 10),
                             key=key + "mb", help="최대 매수 차수. 이미 보유한 차수는 유지되고 추가 매수만 멈춘다")
    buy_per = c5.number_input("매수 간격 %", 0.1, 50.0,
                              float(d.get("buy_per", 3.0) or 3.0), step=0.5, key=key + "bp",
                              help="직전 차수 체결가 대비 하락폭")
    sell_per = c6.number_input("매도 기준 %", 0.1, 50.0,
                               float(d.get("sell_per", 3.0) or 3.0), step=0.5, key=key + "sp",
                               help="차수 매입가 대비 목표 수익률")
    c7, c8, c9 = st.columns(3)
    qty_type = c7.selectbox("수량 결정", ["amount", "qty"],
                            index=_idx(["amount", "qty"], d.get("qty_type", "amount")),
                            key=key + "qt", format_func=lambda v: "금액식" if v == "amount" else "수량식")
    buy_money = c8.number_input("차수당 금액(원)", 0, 1_000_000_000,
                                int(d.get("buy_money", 3_000_000) or 0),
                                step=100_000, key=key + "bm",
                                disabled=(qty_type != "amount"))
    buy_qty = c9.number_input("차수당 수량(주)", 0, 1_000_000, int(d.get("buy_qty", 0) or 0),
                              key=key + "bq", disabled=(qty_type != "qty"))
    sell_basis = st.radio("매도 기준 해석", ["net", "gross"], horizontal=True,
                          index=_idx(["net", "gross"], d.get("sell_basis", "net")),
                          key=key + "sb",
                          format_func=lambda v: ("세후 순수익률 (수수료·세금 차감 후 — 원본 기본값)"
                                                 if v == "net" else "세전 단순 수익률"))
    c10, c11, c12 = st.columns(3)
    auto_yn = c10.checkbox("자동매매(최상위)", bool(d.get("auto_yn", True)), key=key + "ay",
                           help="OFF 면 아래 자동매수/매도가 켜져 있어도 동작하지 않는다")
    ab = c11.checkbox("자동매수", bool(d.get("auto_buy_yn", False)), key=key + "ab")
    asl = c12.checkbox("자동매도", bool(d.get("auto_sell_yn", True)), key=key + "as")
    st.markdown("**수익부스터** — 1차 익절 후 재매수")
    c13, c14, c15 = st.columns(3)
    bo = c13.checkbox("사용", bool(b.get("yn", False)), key=key + "bo")
    bper = c14.number_input("재매수 하락 %", 0.0, 99.9, float(b.get("per", 3.0) or 0.0),
                            step=0.5, key=key + "bper", disabled=not bo,
                            help="0% 면 익절 즉시 재매수")
    bmoney = c15.number_input("재매수 금액(원)", 0, 1_000_000_000,
                              int(b.get("money", 0) or 0), step=100_000,
                              key=key + "bmoney", disabled=not bo)
    return {
        "mode": mode, "auto_yn": auto_yn, "auto_buy_yn": ab, "auto_sell_yn": asl,
        "buy_ordertype": bot, "sell_ordertype": sot,
        "max_buycount": int(max_bc), "qty_type": qty_type, "sell_basis": sell_basis,
        "buy_per": float(buy_per), "sell_per": float(sell_per),
        "buy_money": int(buy_money), "buy_qty": int(buy_qty),
        "booster": {"yn": bo, "per": float(bper), "money": int(bmoney),
                    "ordertype": bot},
    }


# ── A) 프리셋 관리 ──
st.markdown("### 프리셋 관리")
names = list(store.all().keys())
sel = st.selectbox("프리셋 선택", ["+ 새 프리셋"] + names)
defaults = store.get(sel) if sel in names else {}
cfg = config_form(f"p_{sel}_", defaults)
name = st.text_input("프리셋 이름", value="" if sel == "+ 새 프리셋" else sel)
b1, b2, _ = st.columns([1, 1, 3])
if b1.button("💾 저장", use_container_width=True):
    if name.strip():
        store.save(name.strip(), cfg)
        st.success(f"프리셋 '{name.strip()}' 저장")
        st.rerun()
    else:
        st.warning("프리셋 이름을 입력하세요.")
if sel in names and b2.button("🗑 삭제", use_container_width=True):
    store.delete(sel)
    st.success(f"'{sel}' 삭제")
    st.rerun()

# ── B) 종목별 자동매매 설정 ──
st.divider()
st.markdown("### 종목별 자동매매 설정")
pos = S.load(POSITIONS_PATH)["positions"]
labels = {f"{'🔒 ' if p.get('qty_lock') or p.get('right_lock') else ''}{c} · {p['name']}": c
          for c, p in pos.items()}
scode = st.selectbox("종목", list(labels.keys()))
code = labels[scode]
if pos[code].get("qty_lock") or pos[code].get("right_lock"):
    st.error("🔒 수량락/권리락 — 차수 원장이 계좌와 어긋나 설정을 저장할 수 없습니다. "
             "차수 조정으로 수량을 맞춘 뒤 다시 시도하세요.")

l1, l2 = st.columns([2, 1])
preset_pick = l1.selectbox("프리셋 불러오기", ["(선택)"] + names, key="load_preset")
if l2.button("📥 불러오기 적용", use_container_width=True, disabled=(preset_pick == "(선택)")):
    try:
        apply_preset_to_symbol(code, preset_pick)
        st.cache_data.clear()
        st.success(f"{code} ← 프리셋 '{preset_pick}' 적용 (실시간 잔고에 자동 반영)")
        st.rerun()
    except PresetError as e:
        st.error(str(e))

st.markdown("**직접 설정**")
cur_cfg = get_symbol_config(code)
scfg = config_form(f"s_{code}_", cur_cfg)
if st.button("✅ 종목 설정 저장", type="primary"):
    try:
        set_symbol_config(code, scfg)
        st.cache_data.clear()
        st.success(f"{code} 자동매매 설정 저장 — 차수별 전략({scfg['max_buycount']}차)이 "
                   f"다시 생성되고 실시간 잔고 화면에 자동 반영됩니다.")
        st.rerun()
    except PresetError as e:
        st.error(str(e))

# ── C) 차수 대조표 (수량락 진단) ──
st.divider()
st.markdown("### 차수 대조 (증권사 ↔ 매직스플릿)")
st.caption("두 수량이 다르면 자동매매가 차단됩니다. 차수 조정으로 맞추세요.")
rep = qty_report(POSITIONS_PATH)
st.dataframe(
    [{"종목": f"{r['name']}({r['code']})", "증권사 수량": r["broker_qty"],
      "차수 수량": r["ms_qty"], "차이": r["diff"], "보유차수": r["last_step"],
      "주문차수": r["order_step"],
      "상태": "🔒 수량락" if r["qty_lock"] else ("🔒 권리락" if r["right_lock"] else "정상")}
     for r in rep],
    use_container_width=True, hide_index=True)
