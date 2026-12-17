# -*- coding: utf-8 -*-
"""
매매내역 · 순손익 리포트 (명세 4.8)
=================================
종료된 차수(SELL 체결)의 수수료·세금 반영 순손익을 집계한다.
데이터: state/trades.jsonl (러너가 청산 시 기록).
"""
import os

import pandas as pd
import streamlit as st

from engine.ledger import TradeLedger, summarize_by_symbol
from engine.journal import completed_rows, completed_report
from engine import schema as S

st.set_page_config(page_title="매매내역 · 순손익", layout="wide")
st.markdown("## 📒 매매내역 · 순손익 리포트")
st.caption("종료된 차수 기준 · 수수료·세금 반영 순손익 (명세 4.8)")

# 완료 내역은 차수 원장(positions.json completed[])이 단일 소스.
# 러너 자동매도와 주문창 수동매도가 모두 여기로 들어온다.
# state/trades.jsonl 은 append-only 감사 로그 — 원장이 비었을 때만 폴백으로 쓴다.
ledger = TradeLedger()
rows = completed_rows()
src = "차수 원장"
if not rows:
    rows = ledger.closed()
    src = "trades.jsonl (레거시)"

if not rows:
    st.info("아직 종료된(청산된) 차수가 없습니다.\n\n"
            "매도가 체결되면 차수가 완료 내역으로 이동하며 여기에 표시됩니다. "
            "실거래는 `python main.py --live --loop --arm`, 검증은 `python test_auto.py`.")
    st.stop()

df = pd.DataFrame(rows)
rep = completed_report(rows)
st.caption(f"소스: {src} · {len(rows)}건")

# ── 요약 ──
c1, c2, c3, c4 = st.columns(4)
c1.metric("종료 차수", f"{rep['n']}건")
c2.metric("누적 순손익", f"{rep['net_pl']:+,}원")
c3.metric("승률", f"{rep['win_rate']}%")
c4.metric("승 / 패", f"{rep['wins']} / {rep['losses']}")

def _c_signed(v):
    return "color:#d6322c" if v > 0 else ("color:#1f63c4" if v < 0 else "")


# ── 과거 거래 종목 (명세 4.9) ──
st.markdown("### 과거 거래 종목")
from engine.ledger import filter_by_holding  # noqa: E402

try:
    # '보유'는 차수가 남아 있는 종목 (전량 매도해 졸업한 종목과 구분)
    _pos = S.load()["positions"]
    holding = {c for c, p in _pos.items() if S.position_qty(p) > 0}
except Exception:
    holding = set()

MODE = {"현재 보유 종목": "held", "과거 거래(보유 포함)": "all",
        "과거 거래(보유 미포함)": "closed"}
target = st.radio("조회 대상", list(MODE.keys()), horizontal=True, index=1)
sym_rows = filter_by_holding(summarize_by_symbol(rows), holding, MODE[target])

if not sym_rows:
    st.info("해당 조건의 과거 거래 종목이 없습니다.")
else:
    sdf = pd.DataFrame(sym_rows)
    sdf["보유"] = sdf["code"].map(lambda c: "보유" if c in holding else "졸업")
    sdf = sdf[["code", "name", "보유", "건수", "순손익", "최근매도"]]
    sdf.columns = ["코드", "종목", "상태", "건수", "순손익", "최근매도일"]
    st.dataframe(
        sdf.style.applymap(_c_signed, subset=["순손익"]).format({"순손익": "{:+,.0f}"}),
        use_container_width=True, hide_index=True)

    # 종목 선택 → [3003] 상세 (명세 4.9)
    pick = st.selectbox("상세 볼 종목", [f"{r['code']} · {r['name']}" for r in sym_rows])
    pcode = pick.split(" · ")[0]
    det = df[df["code"] == pcode][["ts", "level", "qty", "buy_price", "sell_price",
                                   "net_pl", "rate_pct", "reason"]].copy()
    det.columns = ["시각", "차수", "수량", "매입가", "매도가", "순손익", "수익률%", "사유"]
    det = det.iloc[::-1].reset_index(drop=True)
    st.dataframe(
        det.style.applymap(_c_signed, subset=["순손익", "수익률%"])
          .format({"매입가": "{:,.0f}", "매도가": "{:,.0f}",
                   "순손익": "{:+,.0f}", "수익률%": "{:+.2f}"}),
        use_container_width=True, hide_index=True)
    st.download_button(f"{pcode} 상세 CSV", det.to_csv(index=False).encode("utf-8-sig"),
                       f"{pcode}_trades.csv", "text/csv")

# ── 전체 내역 ──
st.divider()
st.markdown("### 전체 청산 내역")
show = df[["ts", "code", "name", "level", "qty", "buy_price", "sell_price",
           "net_pl", "rate_pct", "reason"]].copy()
show.columns = ["시각", "코드", "종목", "차수", "수량", "매입가", "매도가",
                "순손익", "수익률%", "사유"]
show = show.iloc[::-1].reset_index(drop=True)   # 최신 먼저
st.dataframe(
    show.style.applymap(_c_signed, subset=["순손익", "수익률%"])
      .format({"매입가": "{:,.0f}", "매도가": "{:,.0f}",
               "순손익": "{:+,.0f}", "수익률%": "{:+.2f}"}),
    use_container_width=True, hide_index=True, height=420)

st.download_button("CSV 다운로드", show.to_csv(index=False).encode("utf-8-sig"),
                   "trades.csv", "text/csv")
