# -*- coding: utf-8 -*-
"""
미국 3배 레버리지 ETF · RSI · 변동성 · 수익률 페이지
================================================
야후 파이낸스 일봉으로 3배 레버리지 ETF의
  · RSI(14)  · 실현변동성(연율, 20/60일)  · ATR%  · 최대낙폭(MDD)
  · MoM(1개월)·YoY(1년) 수익률
을 함께 본다. 데이터는 5년치를 받아 계산하고, 기간 셀렉터는 차트 표시 범위만 조절한다.
"""
import altair as alt
import pandas as pd
import streamlit as st

from macro.etf import load, rsi_state, max_drawdown, pct_return, ETFS

st.set_page_config(page_title="미국 3배 ETF · RSI · 변동성", layout="wide")

st.markdown("## 🇺🇸 미국 3배 레버리지 ETF · RSI · 변동성 · 수익률")
st.caption("데이터: 야후 파이낸스 일봉 · RSI(Wilder) · 실현변동성=일수익률std×√252 · "
           "과매수 ≥70 / 과매도 ≤30")

DATA_RANGE = "5y"
DISPLAY_DAYS = {"3개월": 90, "6개월": 180, "1년": 365, "2년": 730, "5년": 1825}

c1, c2 = st.columns([1, 1])
disp = c1.selectbox("차트 표시 기간", list(DISPLAY_DAYS.keys()), index=2)
period = c2.number_input("RSI 기간", 5, 30, 14)


@st.cache_data(ttl=600, show_spinner="ETF 시세 로딩 중…")
def fetch_all(period: int):
    """{sym: 5년 df(지표 포함)} — 네트워크 캐시."""
    out = {}
    for sym in ETFS:
        try:
            df = load(sym, rng=DATA_RANGE, period=period)
            if len(df) >= 2:
                out[sym] = df
        except Exception:
            continue
    return out


series = fetch_all(int(period))
if not series:
    st.error("ETF 시세를 불러오지 못했습니다. 잠시 후 다시 시도하세요.")
    st.stop()

# 표시 기간으로 자른 뷰 + 행 지표 조립
cutoff_days = DISPLAY_DAYS[disp]
rows = {}
disp_series = {}
for sym, df in series.items():
    cut = df[df["date"] >= (df["date"].max() - pd.Timedelta(days=cutoff_days))]
    if len(cut) < 2:
        cut = df
    disp_series[sym] = cut
    last, prev = df.iloc[-1], df.iloc[-2]
    rows[sym] = {
        "티커": sym, "종목": ETFS[sym],
        "종가": round(float(last["close"]), 2),
        "전일%": round(float((last["close"] / prev["close"] - 1) * 100), 2) if prev["close"] else 0.0,
        "MoM%": round(pct_return(df["close"], 21), 1),
        "YoY%": round(pct_return(df["close"], 252), 1),
        "RSI": round(float(last["rsi"]), 1),
        "상태": rsi_state(last["rsi"]),
        "변동성%(20d)": round(float(last["vol20"]), 1) if pd.notna(last["vol20"]) else None,
        "ATR%": round(float(last["atr_pct"]), 1) if pd.notna(last["atr_pct"]) else None,
        f"MDD%({disp})": round(max_drawdown(cut["close"]), 1),
    }

tbl = pd.DataFrame(list(rows.values()))

# ── 요약 지표 ──
over = int((tbl["RSI"] >= 70).sum())
under = int((tbl["RSI"] <= 30).sum())
k1, k2, k3, k4 = st.columns(4)
k1.metric("종목 수", f"{len(tbl)}개")
k2.metric("과매수 ≥70", f"{over}개")
k3.metric("과매도 ≤30", f"{under}개")
k4.metric("평균 변동성(20d)", f"{tbl['변동성%(20d)'].mean():.0f}%")

# ── 요약표 ──
st.markdown("### 요약표")
sort_key = st.radio("정렬", ["RSI↑", "변동성↓", "YoY↓", "MoM↓", "MDD↓"],
                    horizontal=True, index=0)
sort_map = {"RSI↑": ("RSI", True), "변동성↓": ("변동성%(20d)", False),
            "YoY↓": ("YoY%", False), "MoM↓": ("MoM%", False),
            "MDD↓": (f"MDD%({disp})", True)}
col, asc = sort_map[sort_key]
tbl_sorted = tbl.sort_values(col, ascending=asc, na_position="last").reset_index(drop=True)

mdd_col = f"MDD%({disp})"


def _c_state(v):
    return {"과매수": "color:#d6322c;font-weight:700",
            "과매도": "color:#1f63c4;font-weight:700"}.get(v, "color:#888")


def _c_signed(v):
    return "color:#d6322c" if v > 0 else ("color:#1f63c4" if v < 0 else "")


def _c_rsi(v):
    """RSI 신호를 글자색으로 (배경 없음 → 숫자 항상 보임)."""
    if pd.isna(v):
        return ""
    if v >= 70:
        return "color:#d6322c;font-weight:700"
    if v <= 30:
        return "color:#1f63c4;font-weight:700"
    return ""


def _c_vol(v):
    """변동성 크기를 글자색으로."""
    if pd.isna(v):
        return ""
    if v >= 80:
        return "color:#c0392b;font-weight:700"
    if v >= 60:
        return "color:#e07b39;font-weight:700"
    return ""


styler = (tbl_sorted.style
          .applymap(_c_state, subset=["상태"])
          .applymap(_c_signed, subset=["전일%", "MoM%", "YoY%"])
          .applymap(_c_rsi, subset=["RSI"])
          .applymap(_c_vol, subset=["변동성%(20d)"])
          .format({"종가": "{:,.2f}", "전일%": "{:+.2f}", "MoM%": "{:+.1f}",
                   "YoY%": "{:+.1f}", "RSI": "{:.1f}", "변동성%(20d)": "{:.1f}",
                   "ATR%": "{:.1f}", mdd_col: "{:.1f}"}))
st.dataframe(styler, use_container_width=True, hide_index=True, height=420)

# ── 종목별 상세 ──
st.markdown("### 종목별 상세")
labels = {f"{s} · {ETFS[s]}": s for s in series}
sym = labels[st.selectbox("종목 선택", list(labels.keys()))]
full = series[sym]
df = disp_series[sym].copy()
last = full.iloc[-1]

m = st.columns(6)
m[0].metric(f"{sym} 종가", f"{last['close']:,.2f}")
m[1].metric("RSI", f"{last['rsi']:.1f}", rsi_state(last["rsi"]))
m[2].metric("변동성 20d", f"{last['vol20']:.0f}%" if pd.notna(last['vol20']) else "-")
m[3].metric("변동성 60d", f"{last['vol60']:.0f}%" if pd.notna(last['vol60']) else "-")
m[4].metric("MoM / YoY", f"{pct_return(full['close'],21):+.1f}% / {pct_return(full['close'],252):+.1f}%")
m[5].metric(f"MDD({disp})", f"{max_drawdown(df['close']):.1f}%")

# 가격
price_chart = (
    alt.Chart(df).mark_line(color="#2b66b3", strokeWidth=2)
    .encode(x=alt.X("date:T", title=None),
            y=alt.Y("close:Q", title="종가($)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("date:T", format="%Y-%m-%d"),
                     alt.Tooltip("close:Q", format=".2f")])
    .properties(height=240)
)
# RSI + 70/30 밴드
band = alt.Chart(pd.DataFrame({"y0": [30], "y1": [70]})).mark_rect(
    color="#f0f0f0", opacity=0.5).encode(y="y0:Q", y2="y1:Q")
r70 = alt.Chart(pd.DataFrame({"y": [70]})).mark_rule(color="#d6322c", strokeDash=[4, 3]).encode(y="y:Q")
r30 = alt.Chart(pd.DataFrame({"y": [30]})).mark_rule(color="#1f63c4", strokeDash=[4, 3]).encode(y="y:Q")
rsi_line = alt.Chart(df).mark_line(color="#7a3fb0", strokeWidth=2).encode(
    x="date:T", y=alt.Y("rsi:Q", title="RSI", scale=alt.Scale(domain=[0, 100])),
    tooltip=[alt.Tooltip("date:T", format="%Y-%m-%d"), alt.Tooltip("rsi:Q", format=".1f")])
rsi_chart = (band + r70 + r30 + rsi_line).properties(height=170)
# 변동성 (20/60일 연율)
vol_long = df.melt(id_vars="date", value_vars=["vol20", "vol60"],
                   var_name="구분", value_name="변동성%").dropna()
vol_long["구분"] = vol_long["구분"].map({"vol20": "20일", "vol60": "60일"})
vol_chart = (
    alt.Chart(vol_long).mark_line(strokeWidth=2)
    .encode(x=alt.X("date:T", title=None),
            y=alt.Y("변동성%:Q", title="연율 변동성 %", scale=alt.Scale(zero=False)),
            color=alt.Color("구분:N", title=None, scale=alt.Scale(range=["#e07b39", "#8a929c"])),
            tooltip=[alt.Tooltip("date:T", format="%Y-%m-%d"), "구분:N",
                     alt.Tooltip("변동성%:Q", format=".1f")])
    .properties(height=170)
)

st.altair_chart(price_chart, use_container_width=True)
st.altair_chart(rsi_chart, use_container_width=True)
st.markdown("**연율 실현변동성 추이**")
st.altair_chart(vol_chart, use_container_width=True)
