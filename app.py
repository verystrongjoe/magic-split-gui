# -*- coding: utf-8 -*-
"""
MAGIC SPLIT (키움증권) 실시간 잔고 화면 — Streamlit 재현
=====================================================
UI 는 12개의 named 컴포넌트로 분리되어 있습니다. (아래 COMPONENTS 참고)
상단 "🔧 디자인 모드" 체크 시 각 컴포넌트에 outline + 이름 뱃지가 표시되어
수정 지시할 때 "C3 툴바 의 시계를…" 처럼 이름으로 가리킬 수 있습니다.

실행:  streamlit run app.py

컴포넌트 목록
  C1  타이틀바        titlebar    상단 진한 파랑 제목줄
  C2  메뉴바          menubar     설정·자동감시·매매설정 …
  C3  툴바            toolbar     메뉴 코드/아이콘/버튼/시계
  C4  탭바            tabrow      미체결목록·잔고조회집계
  C5  윈도우헤더      winhead     [3001] 실시간 잔고 제목
  C6  서브탭          subtabs     실시간 잔고·체결·미체결·과거
  C7  검색바          searchrow   계좌·정렬·검색·조회·일괄매도
  C8  요약패널        summary     예수금~추정자산 + 차수보기설정
  C9  잔고테이블      grid        종목 그리드 (1~10차 포함)
  C10 윈도우상태바    winstatus   종목수/수동·자동·매도전용
  C11 로그박스        logbox      대기중 로그 영역
  C12 하단상태바      statusbar   KOSPI·자동매매 동작중
"""
import os
import json
import time
import streamlit as st

# 자동갱신 컴포넌트는 선택 의존성 — 없어도 앱은 동작(수동 조회)
try:
    from streamlit_autorefresh import st_autorefresh
    _HAS_AUTOREFRESH = True
except ImportError:
    _HAS_AUTOREFRESH = False

st.set_page_config(page_title="MAGIC SPLIT", layout="wide",
                   initial_sidebar_state="collapsed")

STATE_PATH = os.path.join(os.path.dirname(__file__), "state", "positions.json")

# ----------------------------------------------------------------------------
# 데이터 — state/positions.json (엔진과 동일한 그라운드 트루스)에서 로드
#   · UI 와 매매엔진이 같은 파일을 본다 → 화면 = 실제 매수/매도 관리 상태
# ----------------------------------------------------------------------------
def _f(x):
    return float(str(x).replace(",", ""))


def comma(x, dec=0):
    return f"{x:,.{dec}f}"


from engine.seed import build_positions, STATE_PATH as SEED_PATH
from engine.core import Side


@st.cache_resource
def _load_seed(mtime: float):
    """{code: SeededPosition} — 종목 구조(lots/이름/엔진). mtime 이 캐시 키."""
    return build_positions()


def get_seed():
    """시드 로드. positions.json 이 바뀌면 자동으로 다시 읽는다(재시작 불필요)."""
    try:
        mtime = os.path.getmtime(SEED_PATH)
    except OSError:
        mtime = 0.0
    return _load_seed(mtime)


@st.cache_resource
def get_broker():
    """접속 대상은 broker.factory 가 정한다 (기본 paper — 주문이 나가지 않음).
    실전에 붙이려면 MAGICSPLIT_MODE=real."""
    from dotenv import load_dotenv
    load_dotenv()
    from broker import factory
    return factory.make_broker(state_path=SEED_PATH)


def fetch_live():
    """키움에서 보유종목/현재가/예수금 갱신. (holdings, prices, deposit) 반환.
    holdings 가 화면 종목 목록의 소스 → 신규 매수 종목도 바로 뜨고,
    전량 매도한 종목은 사라진다. (시드 json 은 차수 정보만 제공)"""
    b = get_broker()
    holdings = b.fetch_holdings()                   # {code: {name,qty,avg,cur}}
    prices = {c: h["cur"] for c, h in holdings.items() if h["cur"]}
    try:
        deposit = b.fetch_deposit_amount()
    except Exception:
        deposit = 0                                 # 예수금 실패는 시세까지 막지 않는다
    return holdings, prices, deposit


@st.cache_resource
def get_poller():
    """백그라운드 폴러 — 프로세스당 1개(캐시). 리런/탭 수와 무관하게 호출 주기 고정."""
    from broker.poller import LivePoller
    return LivePoller(get_broker)


def signal_of(sp, cur):
    """엔진 on_quote(현재가) → 신호 dict. on_quote 은 시드 상태에서 읽기전용."""
    intents = sp.engine.on_quote(sp.code, cur)
    if intents:
        it = intents[0]
        side = "매도" if it.side == Side.SELL else "매수"
        kind = "sell" if it.side == Side.SELL else "buy"
        return {"kind": kind, "text": f"{side} {it.level}차 {it.qty:,}주",
                "reason": it.reason}
    # 대기: 다음 차수 매수 트리거 안내
    pos, cfg = sp.engine.pos, sp.engine.cfg
    nxt = pos.level + 1
    if nxt <= cfg.max_level:
        trig = sp.engine.level_buy_price(nxt)
        return {"kind": "wait", "text": f"대기 ({nxt}차 매수 {trig:,.0f})",
                "reason": "below_trigger"}
    return {"kind": "wait", "text": "대기 (최대차수)", "reason": "max_level"}


def build_view(seed, prices, deposit, holdings=None,
               search="", sort_by="종목명순", show_signal=False):
    """요약/행/신호 계산. 검색·정렬 반영.

    holdings 가 주어지면(키움 조회 성공) 그것이 종목 목록의 기준이고,
    시드 json 은 해당 종목의 차수(lots)·엔진만 붙여준다. 시드에 없는 종목은
    '차수 미등록'으로 표시되고 자동매매 신호 대상에서 빠진다.
    holdings 가 None 이면(아직 미조회/조회 실패) 시드 목록으로 폴백한다.
    """
    live = holdings is not None
    codes = list(holdings.keys()) if live else list(seed.keys())
    rows = []
    tot_buy = tot_val = 0.0
    for code in codes:
        sp = seed.get(code)
        h = holdings.get(code) if live else None
        name = (sp.name if sp else None) or (h["name"] if h else code)
        qty = h["qty"] if h else (sp.broker_qty if sp else 0)
        avg = (h["avg"] if h and h["avg"] else (sp.broker_avg if sp else 0.0))
        cur = float(prices.get(code)
                    or (h["cur"] if h else 0)
                    or (sp.cur_price if sp else 0))
        buy_amt, val_amt = avg * qty, cur * qty
        pl = val_amt - buy_amt
        rate = (pl / buy_amt * 100) if buy_amt else 0.0
        tot_buy += buy_amt
        tot_val += val_amt
        lots = sp.lots_meta if sp else []
        cha = [(cur - _f(l["price"])) / _f(l["price"]) * 100 for l in lots]
        # 수량락: 증권사 수량 ≠ 차수 수량 → 원본은 이 상태에서 자동매매를 막는다
        ms_qty = sp.ms_qty if sp else 0
        locked = bool(sp and sp.locked) or (sp is not None and h is not None
                                            and h["qty"] != ms_qty)
        if show_signal and sp and locked:
            sig = {"kind": "lock", "text": f"수량락 (계좌 {qty:,} ≠ 차수 {ms_qty:,})",
                   "reason": "qty_lock"}
        elif show_signal:
            sig = (signal_of(sp, cur) if sp else
                   {"kind": "wait", "text": "차수 미등록(시드 없음)", "reason": "not_seeded"})
        else:
            sig = None
        rows.append({
            "code": code, "name": name, "qty": qty, "avg": avg, "cur": cur,
            "pl": pl, "rate": rate, "buy_amt": buy_amt, "val_amt": val_amt,
            "auto": "magenta" if code == "015760" else "blue",
            "cha": cha, "lots": lots, "seeded": sp is not None,
            "ms_qty": ms_qty, "locked": locked,
            "realized": sp.realized_profit if sp else 0.0,
            "signal": sig,
        })
    # 검색 필터
    if search:
        rows = [r for r in rows if search.replace(" ", "") in r["name"].replace(" ", "")]
    # 정렬
    keymap = {"종목명순": lambda r: r["name"],
              "수익률순": lambda r: r["rate"],
              "평가손익순": lambda r: r["pl"],
              "평가금액순": lambda r: -r["val_amt"]}
    rows.sort(key=keymap.get(sort_by, keymap["종목명순"]))
    summary = {
        "예수금": comma(deposit),
        "예수금 D+2": comma(deposit),
        "총매입금액": comma(tot_buy),
        "총평가금액": comma(tot_val),
        "총평가손익": comma(tot_val - tot_buy),
        "수익률(%)": comma((tot_val - tot_buy) / tot_buy * 100, 2) if tot_buy else "0",
        "추정자산": comma(tot_val + deposit),
    }
    return summary, rows


def sign_class(v):
    """양수=빨강, 음수=파랑 (한국 증권 표기)"""
    try:
        f = float(str(v).replace(",", ""))
    except ValueError:
        return "neu"
    return "pos" if f > 0 else ("neg" if f < 0 else "neu")


# ----------------------------------------------------------------------------
# 컴포넌트 래퍼 — outline/이름 뱃지를 위한 공통 div
# ----------------------------------------------------------------------------
def comp(cid, label, inner):
    """cid=C3, label=툴바 → data-name="C3 · 툴바" 로 감싼다."""
    return f'<div class="comp" data-name="{cid} · {label}">{inner}</div>'


# ----------------------------------------------------------------------------
# CSS
# ----------------------------------------------------------------------------
CSS = """
<style>
#MainMenu, footer {visibility:hidden;}
.block-container {padding:.4rem 1rem 1rem !important; max-width:100% !important;}
.stApp {background:#d9d9d9;}
* {box-sizing:border-box; font-family:'Malgun Gothic','맑은 고딕',sans-serif;}

.ms {width:100%; background:#e9eef3; border:1px solid #6f7d8c; font-size:12px; color:#1a1a1a;}
.comp {position:relative;}

/* 메뉴/툴바 링크 — 실제 페이지 이동 */
.menubar a, .toolbar a, .subtabs a {color:inherit; text-decoration:none;}
.menubar a:hover, .toolbar a:hover, .subtabs a:hover {text-decoration:underline; cursor:pointer;}
a.tbtn {display:inline-flex; align-items:center;}
a.tbtn:hover {text-decoration:none; background:#dce8f5; border-color:#7fa8d6;}

/* 디자인 모드: 컴포넌트 윤곽 + 이름 뱃지 */
.ms.design .comp {outline:1px dashed #d9534f; outline-offset:-1px;}
.ms.design .comp:hover {outline:2px solid #d9534f; background:rgba(217,83,79,.05);}
.ms.design .comp::before {
  content:attr(data-name); position:absolute; top:0; left:0; z-index:60;
  background:#d9534f; color:#fff; font-size:10px; line-height:1.3;
  padding:1px 5px; border-radius:0 0 4px 0; font-weight:700; pointer-events:none;
  font-family:Consolas,monospace; opacity:.92;}

/* ----- C1 타이틀바 ----- */
.titlebar {display:flex; align-items:center; height:30px;
  background:linear-gradient(#5b6b7d,#46566a); color:#fff; padding:0 8px;}
.titlebar .logo {font-weight:800; font-size:15px; letter-spacing:.5px;}
.titlebar .ver {font-size:11px; opacity:.85; margin-left:8px;}
.titlebar .right {margin-left:auto; font-size:12px; opacity:.9; margin-right:10px;}
.titlebar .wbtn {width:24px;height:20px;display:inline-flex;align-items:center;
  justify-content:center;border:1px solid #6f7d8c;margin-left:2px;background:#5b6b7d;font-size:11px;}

/* ----- C2 메뉴바 ----- */
.menubar {display:flex; gap:18px; background:#3f4d5e; color:#dfe6ee;
  padding:5px 12px; font-size:12.5px;}
.menubar .hot {color:#ff6b6b;}

/* ----- C3 툴바 ----- */
.toolbar {display:flex; align-items:center; gap:6px; background:#cdd6df;
  border-top:1px solid #b3bdc7; border-bottom:1px solid #9aa6b2; padding:6px 8px;}
.toolbar .menu-pill {background:#3f4d5e;color:#fff;border-radius:11px;padding:2px 14px;font-weight:700;}
.toolbar .code {background:#fff;border:1px solid #9aa6b2;padding:2px 10px;min-width:60px;text-align:center;}
.toolbar .ico {width:26px;height:24px;display:inline-flex;align-items:center;justify-content:center;
  background:#e7edf2;border:1px solid #9aa6b2;border-radius:3px;}
.toolbar .tbtn {background:#eef3f7;border:1px solid #9aa6b2;border-radius:4px;padding:4px 12px;font-weight:600;}
.toolbar .tbtn.on {background:#dce8f5;border-color:#7fa8d6;}
.toolbar .clock {margin-left:auto;font-size:13px;font-weight:700;color:#c0392b;display:flex;gap:8px;align-items:center;}
.toolbar .clock .date {color:#2b66b3;}

/* ----- C4 탭바 ----- */
.tabrow {display:flex; gap:2px; background:#b9c4cf; padding:4px 6px 0;}
.tabrow .tab {background:#e7edf2;border:1px solid #9aa6b2;border-bottom:none;
  padding:4px 14px;border-radius:4px 4px 0 0;display:flex;gap:8px;align-items:center;}
.tabrow .tab .x {color:#888;font-size:11px;}
.tabrow .tools {margin-left:auto;color:#5a6675;display:flex;gap:8px;padding-right:6px;}

/* ----- 윈도우 컨테이너 ----- */
.win {margin:8px; border:1px solid #7c8a99; background:#eef2f6;}
.win-tb {display:flex;align-items:center;background:linear-gradient(#5b6b7d,#48586b);
  color:#fff;padding:4px 8px;font-weight:700;font-size:12px;}
.win-tb .min {margin-left:auto;}

/* ----- C6 서브탭 ----- */
.subtabs {display:flex;gap:0;background:#dde4ec;border-bottom:1px solid #b3bdc7;}
.subtabs .st {padding:7px 16px;font-weight:700;border-right:1px solid #c6cfd8;}
.subtabs .st.active {background:#fff;border-bottom:2px solid #2b66b3;color:#13315c;}

/* ----- C7 검색바 ----- */
.searchrow {display:flex;align-items:center;gap:6px;padding:7px 8px;background:#eef2f6;}
.searchrow select,.searchrow input{border:1px solid #9aa6b2;padding:3px 6px;background:#fff;}
.searchrow .sbtn{background:#eef3f7;border:1px solid #9aa6b2;padding:3px 12px;border-radius:3px;}
.searchrow .right{margin-left:auto;display:flex;align-items:center;gap:8px;}
.searchrow .note{color:#555;font-size:11.5px;}
.searchrow .bblue{background:#2b66b3;color:#fff;border:none;padding:4px 16px;border-radius:3px;font-weight:700;}
.searchrow .bgray{background:#e7edf2;border:1px solid #9aa6b2;padding:4px 14px;border-radius:3px;font-weight:700;}

/* ----- C8 요약패널 ----- */
.summary{display:grid;grid-template-columns:repeat(7,1fr) 1.6fr;background:#fff;
  border-top:1px solid #c6cfd8;border-bottom:1px solid #c6cfd8;}
.summary .cell{padding:6px 8px;border-right:1px solid #e2e7ec;}
.summary .lab{color:#445; font-size:11px;}
.summary .val{font-weight:700;font-size:13px;text-align:right;}
.summary .opt{display:flex;align-items:center;gap:10px;font-size:11.5px;color:#445;flex-wrap:wrap;}

/* ----- C9 잔고테이블 ----- */
.gridwrap{overflow-x:auto;background:#fff;}
table.grid{border-collapse:collapse;width:100%;font-size:11.5px;white-space:nowrap;}
table.grid th{background:#e3e9f0;border:1px solid #cfd8e2;padding:5px 8px;font-weight:700;
  position:sticky;top:0;color:#2a3a4d;}
table.grid td{border:1px solid #e6ebf1;padding:4px 8px;text-align:right;}
table.grid td.name{text-align:left;font-weight:700;color:#1a1a1a;}
table.grid td.c{text-align:center;}
table.grid tr:nth-child(even) td{background:#f6f9fc;}
table.grid tr.sel td{background:#fff7d6 !important; outline:2px solid #d9534f;}
.pos{color:#d6322c;}
.neg{color:#1f63c4;}
.neu{color:#333;}
.cha{background:#fdeceb !important;}
.autoA{display:inline-flex;width:18px;height:18px;border-radius:50%;
  background:#3a7bd5;color:#fff;align-items:center;justify-content:center;font-size:11px;font-weight:700;}
.autoA.mg{background:#c0398f;}
.autoA.wrap{background:#e9f3ea;border:1px solid #bcd9bf;}

/* ----- C13 차수상세 ----- */
.detailwrap{background:#fff;border-top:1px solid #c6cfd8;padding:4px 6px;}
.lotblk{border:1px solid #dbe3ec;margin:3px 0;background:#fbfdff;}
.lotblk>summary{cursor:pointer;padding:5px 10px;font-size:12px;list-style:none;
  background:#eef3f8;border-bottom:1px solid #e2e8ef;user-select:none;}
.lotblk>summary::-webkit-details-marker{display:none;}
.lotblk>summary::before{content:'▸ ';color:#5a6675;}
.lotblk[open]>summary::before{content:'▾ ';}
.lotblk[open]>summary{background:#fff7d6;}
table.grid.lot{font-size:11px;}
table.grid.lot th{background:#eef1f6;}
table.grid.lot tr:nth-child(even) td{background:#fafcff;}

/* ----- C14 자동매매 신호 ----- */
.sigwrap{background:#f3f7fb;border-top:1px solid #c6cfd8;border-bottom:1px solid #c6cfd8;
  padding:6px 8px;display:flex;gap:8px;flex-wrap:wrap;align-items:center;}
.sigwrap .lab{font-weight:700;color:#2a3a4d;font-size:11.5px;margin-right:4px;}
.sigchip{display:inline-flex;gap:6px;align-items:center;border-radius:13px;
  padding:2px 11px;font-size:11.5px;font-weight:600;border:1px solid;}
.sig-buy{background:#e8f0fc;border-color:#9bbdf0;color:#1f63c4;}
.sig-sell{background:#fdecea;border-color:#f0a9a4;color:#d6322c;}
.sig-wait{background:#eef1f5;border-color:#cdd6df;color:#5a6675;}
.sig-lock{background:#fff4d6;border-color:#e6c565;color:#8a6100;}
.sigchip b{font-weight:800;}

/* ----- C10 윈도우상태바 ----- */
.win-status{display:flex;gap:14px;align-items:center;background:#eef2f6;
  border-top:1px solid #c6cfd8;padding:5px 10px;font-size:11.5px;color:#334;}
.win-status .pill{background:#dde4ec;border:1px solid #c6cfd8;border-radius:10px;padding:1px 10px;}

/* ----- C11 로그박스 ----- */
.logbox{margin:0 8px 8px;height:120px;background:#fff;border:1px solid #b3bdc7;}
.logbox .hd{background:#eef2f6;border-bottom:1px solid #d4dbe2;padding:3px 8px;color:#556;}

/* ----- C12 하단상태바 ----- */
.statusbar{display:flex;align-items:center;gap:14px;background:#2f3a47;color:#dfe6ee;
  padding:6px 10px;font-size:12px;}
.statusbar .user{background:#1f2730;padding:2px 10px;border-radius:3px;color:#9fd0ff;}
.statusbar .kospi b{color:#ff6b6b;}
.statusbar .right{margin-left:auto;display:flex;gap:16px;align-items:center;}
.statusbar .run{background:#2e9e4f;color:#fff;border-radius:10px;padding:1px 10px;font-weight:700;}
</style>
"""

# ----------------------------------------------------------------------------
# 컴포넌트별 HTML 빌더
# ----------------------------------------------------------------------------
def c1_titlebar():
    return comp("C1", "타이틀바", """
    <div class="titlebar">
      <span class="logo">◆ MAGIC SPLIT</span>
      <span class="ver">키움증권 v1.1.61</span>
      <span class="right">매직스플릿 사용자모임</span>
      <span class="wbtn">—</span><span class="wbtn">▢</span><span class="wbtn">✕</span>
    </div>""")


def c2_menubar():
    return comp("C2", "메뉴바", """
    <div class="menubar">
      <a href="/매매설정" target="_self">설정</a>
      <span class="hot">● 자동감시</span>
      <a class="hot" href="/매매설정" target="_self">● 매매설정</a>
      <a href="/" target="_self">잔고보기</a>
      <a href="/호가_주문창" target="_self">주문</a>
      <a href="/매매내역" target="_self">계좌정보</a>
      <a class="hot" href="/매매내역" target="_self">● 수익그래프</a>
      <span>보기</span><span>고객지원</span>
    </div>""")


def c3_toolbar():
    return comp("C3", "툴바", """
    <div class="toolbar">
      <span class="menu-pill">메뉴</span>
      <span class="code">7001 ▾</span>
      <span class="ico">🔍</span>
      <span class="ico">💾</span><span class="ico">🔒</span><span class="ico">🖥</span>
      <span class="ico">🕘</span><span class="ico">⚙</span>
      <a class="tbtn" href="/" target="_self">잔고보기</a>
      <a class="tbtn" href="/매매내역" target="_self">매매내역</a>
      <a class="tbtn" href="/호가_주문창" target="_self">∗ 주식주문</a>
      <span class="tbtn">종합차트</span>
      <a class="tbtn on" href="/매매설정" target="_self">매매설정</a>
      <a class="tbtn" href="/호가_주문창" target="_self">미체결</a>
      <a class="tbtn" href="/매매설정" target="_self">환경설정</a>
      <span class="tbtn" style="border-radius:14px;">창 자동정렬</span>
      <span class="clock">am <b>09:50</b> <span class="date">06/16 (화)</span></span>
    </div>""")


def c4_tabrow():
    return comp("C4", "탭바", """
    <div class="tabrow">
      <div class="tab">▣ 미체결목록 <span class="x">✕</span></div>
      <div class="tab">▣ 잔고조회집계 <span class="x">✕</span></div>
      <div class="tools"><span>⤢</span><span>🗑</span><span>✕</span></div>
    </div>""")


def c5_winhead():
    return comp("C5", "윈도우헤더",
                '<div class="win-tb">▣ [3001] 실시간 잔고 <span class="min">—</span></div>')


def c6_subtabs():
    return comp("C6", "서브탭", """
    <div class="subtabs">
      <div class="st active">실시간 잔고</div>
      <div class="st">실시간 체결</div>
      <a class="st" href="/호가_주문창" target="_self">실시간 미체결</a>
      <a class="st" href="/매매내역" target="_self">과거 거래 종목</a>
    </div>""")


def c7_searchrow():
    return comp("C7", "검색바", """
    <div class="searchrow">
      <select><option>3495065211</option></select>
      <select><option>↓ 종목명순</option></select>
      <input placeholder="종목명 입력" style="width:130px;">
      <span class="sbtn">검색</span>
      <span class="right">
        <span class="note">수수료 반영 손익입니다.</span>
        <span class="bblue">조회</span>
        <span class="bgray">일괄매도</span>
        <span class="ico">⚙</span>
      </span>
    </div>""")


def c8_summary():
    cells = ""
    for lab, val in SUMMARY.items():
        cls = sign_class(val) if lab in ("총평가손익", "수익률(%)") else "neu"
        cells += f'<div class="cell"><div class="lab">{lab}</div><div class="val {cls}">{val}</div></div>'
    cells += ('<div class="cell opt">차수보기설정 '
              '<span>○ 차수</span><span>○ 날짜</span><span>○ 수량</span><span>◉ 수익률</span></div>')
    return comp("C8", "요약패널", f'<div class="summary">{cells}</div>')


def c9_grid():
    head_cols = ["확장", "종목명", "등락", "수량", "매입가", "현재가", "평가손익",
                 "수익률", "매입금액", "평가금액", "자동"] + [f"{i}차" for i in range(1, 11)]
    thead = "".join(f"<th>{c}</th>" for c in head_cols)
    body = ""
    for idx, r in enumerate(ROWS):
        sel = "sel" if idx == 0 else ""
        mg = "mg" if r["auto"] == "magenta" else ""
        amark = f'<span class="autoA wrap {mg}"><span class="autoA {mg}">A</span></span>'
        cha_cells = ""
        for i in range(10):
            if i < len(r["cha"]):
                v = r["cha"][i]
                cha_cells += f'<td class="cha {sign_class(v)}">{v:,.2f}</td>'
            else:
                cha_cells += '<td class="cha"></td>'
        if not r["seeded"]:
            badge = ' <span class="neu">·미등록</span>'
        elif r["locked"]:
            badge = f' <span class="neg">🔒{r["ms_qty"]:,}</span>'   # 수량락
        else:
            badge = ""
        body += (
            f'<tr class="{sel}">'
            f'<td class="c">+</td><td class="name">{r["name"]}{badge}</td>'
            f'<td class="neu">–</td>'
            f'<td>{comma(r["qty"])}</td><td>{comma(r["avg"])}</td>'
            f'<td class="{sign_class(r["rate"])}">{comma(r["cur"])}</td>'
            f'<td class="{sign_class(r["pl"])}">{comma(r["pl"])}</td>'
            f'<td class="{sign_class(r["rate"])}">{r["rate"]:,.2f}</td>'
            f'<td>{comma(r["buy_amt"])}</td><td>{comma(r["val_amt"])}</td>'
            f'<td class="c">{amark}</td>{cha_cells}</tr>')
    table = (f'<div class="gridwrap"><table class="grid"><thead><tr>{thead}</tr>'
             f'</thead><tbody>{body}</tbody></table></div>')
    return comp("C9", "잔고테이블", table)


def c13_detail():
    """종목별 차수(lot) 상세 — 펼치기. 스크린샷의 확장 뷰와 동일 구성."""
    blocks = ""
    cols = ["차수", "날짜", "수량", "매입가", "현재가", "매입금액", "평가금액", "평가손익", "수익률"]
    head = "".join(f"<th>{c}</th>" for c in cols)
    for r in ROWS:
        cur = r["cur"]
        rows_html = ""
        for l in r["lots"]:
            q, price = int(l["qty"]), _f(l["price"])
            buy_amt, val_amt = price * q, cur * q
            pl = val_amt - buy_amt
            rate = (pl / buy_amt * 100) if buy_amt else 0.0
            rows_html += (
                f'<tr><td class="c">{l["level"]}차</td><td class="c">{l.get("date","")}</td>'
                f'<td>{comma(q)}</td><td>{comma(price)}</td><td>{comma(cur)}</td>'
                f'<td>{comma(buy_amt)}</td><td>{comma(val_amt)}</td>'
                f'<td class="{sign_class(pl)}">{comma(pl)}</td>'
                f'<td class="{sign_class(rate)}">{rate:,.2f}</td></tr>')
        sumcls = sign_class(r["rate"])
        if r["lots"]:
            nf = sum(int(l.get("fills", 1) or 1) for l in r["lots"])
            prog = (f'{r["lots"][-1]["level"]}차 진행 (주문차수 {r["lots"][-1]["level"] + 1}차)'
                    + (f' · 체결 {nf}건' if nf > len(r["lots"]) else ''))
        else:
            prog = '차수 미등록 (positions.json 에 없음)'
        if r["locked"]:
            prog += f' · 🔒수량락 계좌 {r["qty"]:,} ≠ 차수 {r["ms_qty"]:,}'
        if r["realized"]:
            prog += f' · 확정손익 {r["realized"]:+,.0f}'
        # 실시간 리런마다 HTML 이 통째로 교체되므로 <details> 의 열림 상태는 브라우저에
        # 남지 않는다 → 세션(EXPANDED)에 담긴 종목만 open 으로 렌더한다.
        op = " open" if r["name"] in EXPANDED else ""
        blocks += (
            f'<details class="lotblk"{op}><summary>'
            f'<b>{r["name"]}</b> · {prog} · {comma(r["qty"])}주 · '
            f'평단 {comma(r["avg"])} → 현재 {comma(r["cur"])} '
            f'<span class="{sumcls}">({r["rate"]:,.2f}%)</span></summary>'
            f'<table class="grid lot"><thead><tr>{head}</tr></thead>'
            f'<tbody>{rows_html}</tbody></table></details>')
    return comp("C13", "차수상세", f'<div class="detailwrap">{blocks}</div>')


def c14_signals():
    """자동매매 신호 패널 (DRY) — 엔진 on_quote 결과를 종목별 칩으로."""
    chips = ""
    for r in ROWS:
        sig = r.get("signal")
        if not sig:
            continue
        chips += (f'<span class="sigchip sig-{sig["kind"]}">'
                  f'<b>{r["name"]}</b> {sig["text"]}</span>')
    if not chips:
        chips = '<span class="sigchip sig-wait">신호 없음</span>'
    inner = (f'<div class="sigwrap"><span class="lab">⚙ 자동매매 신호 (DRY)</span>{chips}</div>')
    return comp("C14", "자동매매신호", inner)


def c10_winstatus():
    n = len(ROWS)
    buys = sum(1 for r in ROWS if (r.get("signal") or {}).get("kind") == "buy")
    sells = sum(1 for r in ROWS if (r.get("signal") or {}).get("kind") == "sell")
    return comp("C10", "윈도우상태바", f"""
    <div class="win-status">
      <span>ℹ 종목수 <b>{n}개</b></span>
      <span class="pill">매수신호 {buys}</span>
      <span class="pill">매도신호 {sells}</span>
      <span class="pill">대기 {n - buys - sells}</span>
    </div>""")


def c11_logbox():
    return comp("C11", "로그박스",
                '<div class="logbox"><div class="hd">ℹ 대기중</div></div>')


def c12_statusbar(auto_trade=False, status=""):
    run = ('<span class="run">동작중(DRY)</span>' if auto_trade
           else '<span class="run" style="background:#8a929c;">정지</span>')
    chk = "☑" if auto_trade else "☐"
    return comp("C12", "하단상태바", f"""
    <div class="statusbar">
      <span class="user">[ukjoe] 님</span>
      <span class="kospi">시세: <b>{status}</b></span>
      <span class="right">
        <span>☐ 자동감시(1) ▸ 설정</span>
        <span>{chk} 자동매매 {run}</span>
        <span>🔊 자동매매 로그 보기</span>
        <span>⚙ 체결</span>
      </span>
    </div>""")


# ----------------------------------------------------------------------------
# 렌더
# ----------------------------------------------------------------------------
SEED = get_seed()

# 세션 상태 초기화 — 기본은 시드(오프라인) 시세, holdings=None → 시드 목록 폴백
if "prices" not in st.session_state:
    st.session_state.prices = {c: sp.cur_price for c, sp in SEED.items()}
    st.session_state.deposit = 402983.0
    st.session_state.holdings = None
    st.session_state.status = "시드(오프라인)"

# ---- 컨트롤 바 (실제 작동 위젯) ----
cc = st.columns([0.85, 1.15, 0.9, 1.25, 0.95, 1.5, 1.2])
design = cc[0].checkbox("🔧 디자인", value=False,
                        help="C1~C14 컴포넌트 outline·이름 표시")
auto_trade = cc[1].toggle("⚙ 자동매매(DRY)", value=False,
                          help="엔진 매수/매도 신호 표시. 실주문은 전송하지 않음.")
do_fetch = cc[2].button("🔄 조회", use_container_width=True,
                        help="키움에서 현재가·예수금 새로고침")
auto_refresh = cc[3].toggle("⏱ 실시간", value=True,
                            help="백그라운드 폴러가 주기마다 잔고를 조회 → "
                                 "현재가·평가금액·수익률 자동 갱신")
interval = cc[4].number_input("주기(s)", 1, 60, 2, label_visibility="collapsed")
search = cc[5].text_input("검색", placeholder="종목명 검색",
                          label_visibility="collapsed")
sort_by = cc[6].selectbox("정렬", ["종목명순", "수익률순", "평가손익순", "평가금액순"],
                          label_visibility="collapsed")

# ---- 실시간: 폴러(백그라운드 조회) + 프론트엔드 타이머(N초마다 rerun) ----
#   렌더 경로에서는 네트워크를 타지 않는다 → 리런이 즉시 끝나고 UI 가 안 멈춤.
tick = 0
first_load = not st.session_state.get("fetch_tried")
snap = None
if auto_refresh:
    poller = get_poller()
    poller.set_interval(interval)
    poller.start()                              # 죽어 있으면 재기동 (리런마다 안전)
    if first_load:
        st.session_state.fetch_tried = True
        poller.wait_first(6.0)                  # 첫 화면부터 실보유가 뜨도록
    if do_fetch:
        poller.refresh_now()
    snap = poller.snapshot()
    if _HAS_AUTOREFRESH:
        tick = st_autorefresh(interval=int(interval) * 1000, key="auto_refresh_timer")
    else:
        st.warning("자동갱신 컴포넌트가 없어 화면이 자동으로 새로고침되지 않습니다. "
                   "설치: `pip install streamlit-autorefresh` (그동안 🔄 조회로 수동 갱신)")

if snap and snap["ts"]:
    st.session_state.holdings = snap["holdings"]  # 종목 목록의 소스
    st.session_state.prices = snap["prices"]
    if snap["deposit"]:
        st.session_state.deposit = snap["deposit"]
    st.session_state.last_ts = snap["ts"]
    st.session_state.status = ("실시간 🟢" if snap["holdings"]
                               else "실시간 🟢 (보유종목 없음)")
elif do_fetch or first_load:
    # 실시간 OFF — 이 리런에서 1회만 동기 조회
    st.session_state.fetch_tried = True
    try:
        holdings, prices, deposit = fetch_live()
        st.session_state.holdings = holdings
        st.session_state.prices = prices
        if deposit:
            st.session_state.deposit = deposit
        st.session_state.last_ts = time.time()
        st.session_state.status = ("키움 LIVE 🟢" if holdings
                                   else "키움 LIVE 🟢 (보유종목 없음)")
    except Exception as e:
        st.session_state.status = f"조회 실패 🔴 ({str(e)[:60]})"

if snap and snap["error"]:
    st.session_state.status = f"실시간 ⚠ 재시도중 ({snap['error'][:50]})"

# ---- 현재 시세로 뷰 계산 ----
SUMMARY, ROWS = build_view(
    SEED, st.session_state.prices, st.session_state.deposit,
    holdings=st.session_state.holdings,
    search=search, sort_by=sort_by, show_signal=auto_trade,
)

if auto_refresh:
    polls = snap["count"] if snap else 0
    refresh_note = f"  ·  ⏱ {int(interval)}s 주기 (조회 {polls}회 / 화면 {tick}회)"
else:
    refresh_note = ""
last_ts = st.session_state.get("last_ts")
ts_note = f"  ·  갱신 {time.strftime('%H:%M:%S', time.localtime(last_ts))}" if last_ts else ""
from broker import factory as _factory        # noqa: E402
MODE = _factory.current_mode()
if MODE != "real":
    st.info(f"**{_factory.banner(MODE)}** — 주문이 실계좌로 나가지 않습니다. "
            f"실전 전환: `MAGICSPLIT_MODE=real streamlit run app.py`")

src_note = "계좌 실보유" if st.session_state.holdings is not None else "시드 json(미조회)"
unseeded = [r["name"] for r in ROWS if not r["seeded"]]
locked_rows = [r for r in ROWS if r["locked"]]
st.caption(f"시세: {st.session_state.status}{ts_note}  ·  종목 {len(ROWS)} ({src_note})  ·  "
           f"{'자동매매 신호 ON(DRY)' if auto_trade else '자동매매 OFF'}{refresh_note}")
if locked_rows:
    detail = ", ".join(f'{r["name"]} 계좌 {r["qty"]:,} ≠ 차수 {r["ms_qty"]:,}'
                       for r in locked_rows)
    st.error(f"🔒 수량락 {len(locked_rows)}종목 — {detail}  ·  "
             f"차수 원장이 계좌와 어긋나 자동매매가 차단됩니다. "
             f"차수 조정(매매내역 추가/수정)으로 수량을 맞추세요.")
if unseeded:
    st.warning(f"차수 미등록 {len(unseeded)}종목: {', '.join(unseeded)} — "
               f"state/positions.json 에 lots 를 추가해야 매직스플릿 매매 대상이 됩니다.")

# 차수상세 펼침 종목 — 실시간 갱신에도 유지되도록 세션 위젯으로 보관
EXPANDED = set(st.multiselect(
    "차수상세 펼치기", [r["name"] for r in ROWS], key="expanded",
    placeholder="차수상세를 펼쳐둘 종목 (실시간 갱신에도 유지)",
    label_visibility="collapsed"))

window_parts = [c5_winhead(), c6_subtabs(), c7_searchrow(), c8_summary(), c9_grid()]
if auto_trade:
    window_parts.append(c14_signals())
window_parts += [c13_detail(), c10_winstatus(), c11_logbox()]
window_inner = "".join(window_parts)

HTML = f"""{CSS}
<div class="ms {'design' if design else ''}">
  {c1_titlebar()}
  {c2_menubar()}
  {c3_toolbar()}
  {c4_tabrow()}
  <div class="win">{window_inner}</div>
  {c12_statusbar(auto_trade, st.session_state.status)}
</div>"""

st.markdown(HTML, unsafe_allow_html=True)
