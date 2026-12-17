# -*- coding: utf-8 -*-
"""
투자자예탁금 · 정기예금 금리 시계열 페이지
=====================================
한국은행 ECOS Open API 로 정기예금(전체 평균) 금리 시계열을 조회·시각화한다.
실행: streamlit run app.py → 사이드바에서 '예탁금 예금금리' 선택
"""
import os
import altair as alt
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from macro.ecos import series, SERIES  # noqa: E402
from macro.investor_deposit import update_history, load_history  # noqa: E402
from macro.kosis import investor_deposit_history  # noqa: E402


@st.cache_data(ttl=6 * 3600)
def _kosis_hist():
    """KOSIS 고객예탁금 역사(1997~2016) — 세션 캐시."""
    return investor_deposit_history()

st.set_page_config(page_title="예탁금·예금금리", layout="wide")

st.markdown("## 🏦 투자자예탁금 · 정기예금 금리 시계열")
st.caption("출처: 한국은행 ECOS Open API · 정기예금 금리 = 예금은행 신규취급액 기준 가중평균(월)")

# ── 컨트롤 ──
c1, c2 = st.columns([1, 2])
start_year = c1.slider("시작 연도", 2000, 2025, 2015)
picks = c2.multiselect("표시할 금리 시계열", list(SERIES.keys()),
                       default=["정기예금(전체)", "정기예금(1년)"])

# ── 정기예금 금리 ──
st.markdown("### 정기예금 금리 (예금은행 전체 평균)")
if not picks:
    st.warning("시계열을 1개 이상 선택하세요.")
else:
    try:
        frames = []
        for name in picks:
            data = series(name, start_year=start_year)
            if data:
                frames.append(pd.DataFrame(data, columns=["월", "금리(%)"]).assign(구분=name))
        if not frames:
            st.info("해당 기간 데이터가 없습니다.")
        else:
            df = pd.concat(frames, ignore_index=True)
            df["월"] = pd.to_datetime(df["월"], format="%Y-%m")

            # 최신값 지표 (첫 선택 시계열 기준)
            main = df[df["구분"] == picks[0]].sort_values("월")
            latest, prev = main.iloc[-1], main.iloc[-2] if len(main) > 1 else main.iloc[-1]
            m1, m2, m3, m4 = st.columns(4)
            m1.metric(f"{picks[0]} 최신", f"{latest['금리(%)']:.2f}%",
                      f"{latest['금리(%)'] - prev['금리(%)']:+.2f}%p")
            m2.metric("기준월", latest["월"].strftime("%Y-%m"))
            m3.metric("기간 최고", f"{main['금리(%)'].max():.2f}%")
            m4.metric("기간 최저", f"{main['금리(%)'].min():.2f}%")

            chart = (
                alt.Chart(df)
                .mark_line(strokeWidth=2, point=False)
                .encode(
                    x=alt.X("월:T", title=None,
                            axis=alt.Axis(format="%Y", tickCount="year")),
                    y=alt.Y("금리(%):Q", title="연리 %",
                            scale=alt.Scale(zero=False)),
                    color=alt.Color("구분:N", title=None,
                                    scale=alt.Scale(scheme="tableau10")),
                    tooltip=[alt.Tooltip("월:T", format="%Y-%m"),
                             "구분:N", alt.Tooltip("금리(%):Q", format=".2f")],
                )
                .properties(height=380)
                .interactive(bind_y=False)
            )
            st.altair_chart(chart, use_container_width=True)
            with st.expander("데이터 테이블 / CSV"):
                pivot = df.pivot(index="월", columns="구분", values="금리(%)").sort_index(ascending=False)
                st.dataframe(pivot, use_container_width=True)
                st.download_button("CSV 다운로드", pivot.to_csv().encode("utf-8-sig"),
                                   "deposit_rate.csv", "text/csv")
    except Exception as e:
        st.error(f"ECOS 조회 실패: {e}")

# ── 투자자예탁금 ──
st.markdown("### 투자자예탁금 (고객예탁금 · 주식 대기자금)")
st.caption("출처: 네이버 금융 증시자금동향(일별) · 로컬 CSV 누적 적재 → 실행할수록 시계열이 길어집니다")

col_a, col_b = st.columns([1, 4])
if col_a.button("🔄 최신 적재", help="네이버에서 최근값을 받아 이력 CSV에 병합"):
    try:
        dep = update_history()
        st.success(f"적재 완료 · 누적 {len(dep)}일")
    except Exception as e:
        st.error(f"적재 실패: {e}")
        dep = load_history()
else:
    try:
        dep = update_history()   # 페이지 열 때도 최신 병합
    except Exception:
        dep = load_history()

if dep is None or len(dep) == 0:
    st.info("아직 적재된 예탁금 데이터가 없습니다. '최신 적재'를 눌러주세요.")
else:
    dep = dep.copy()
    dep["date"] = pd.to_datetime(dep["date"])
    dep["고객예탁금(조원)"] = dep["고객예탁금"] / 10000.0
    if "신용잔고" in dep:
        dep["신용잔고(조원)"] = pd.to_numeric(dep["신용잔고"], errors="coerce") / 10000.0
    last = dep.iloc[-1]
    prv = dep.iloc[-2] if len(dep) > 1 else last
    d1, d2, d3 = st.columns(3)
    d1.metric("고객예탁금 최신", f"{last['고객예탁금(조원)']:.1f}조원",
              f"{last['고객예탁금(조원)'] - prv['고객예탁금(조원)']:+.1f}조")
    d2.metric("기준일", last["date"].strftime("%Y-%m-%d"))
    d3.metric("누적 일수", f"{len(dep)}일")

    cc1, cc2 = st.columns(2)
    show_credit = cc1.checkbox("신용잔고 함께 보기", value=False)
    show_hist = cc2.checkbox("KOSIS 역사 구간(1997~2016) 함께 보기", value=True,
                             help="증권사 주요경영지표 고객예탁금(월별). 단종 통계라 2016.6까지.")

    parts = []
    # 네이버 최근(일별)
    for col, name in [("고객예탁금(조원)", "네이버 고객예탁금(일)"),
                      ("신용잔고(조원)", "네이버 신용잔고(일)")]:
        if col == "신용잔고(조원)" and not show_credit:
            continue
        if col in dep:
            parts.append(dep[["date", col]].rename(columns={col: "조원"}).assign(구분=name))

    # KOSIS 역사(월별) — 캐시
    if show_hist:
        try:
            hist = _kosis_hist()
            if hist:
                hdf = pd.DataFrame(hist, columns=["ym", "조원"])
                hdf["date"] = pd.to_datetime(hdf["ym"], format="%Y-%m")
                parts.append(hdf[["date", "조원"]].assign(구분="KOSIS 고객예탁금(월, 1997~2016)"))
                st.caption("※ KOSIS 역사(1997~2016)와 네이버 최근(2026~) 사이 2016~2025 구간은 "
                           "무료 API에 연속 소스가 없어 공백입니다.")
        except Exception as e:
            st.warning(f"KOSIS 역사 조회 실패: {e}")

    long = pd.concat(parts, ignore_index=True).dropna(subset=["조원"])
    dep_chart = (
        alt.Chart(long)
        .mark_line(strokeWidth=2)
        .encode(
            x=alt.X("date:T", title=None),
            y=alt.Y("조원:Q", title="조원", scale=alt.Scale(zero=False)),
            color=alt.Color("구분:N", title=None, scale=alt.Scale(scheme="set2")),
            tooltip=[alt.Tooltip("date:T", format="%Y-%m"), "구분:N",
                     alt.Tooltip("조원:Q", format=".1f")],
        )
        .properties(height=340)
        .interactive(bind_y=False)
    )
    st.altair_chart(dep_chart, use_container_width=True)
