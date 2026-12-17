"""
키움 REST 브로커 어댑터
=====================
엔진(core.py)과 키움 API 사이의 유일한 종속 레이어.
이 파일만 교체하면 다른 증권사로 갈아탈 수 있다.

키움 REST 스펙:
  · 토큰:   POST https://api.kiwoom.com/oauth2/token
  · 주문:   POST https://api.kiwoom.com/api/dostk/ordr   (api-id 헤더로 TR 구분)
  · 잔고:   POST https://api.kiwoom.com/api/dostk/acnt   (kt00018 등)
  실전:  https://api.kiwoom.com
  모의:  https://mockapi.kiwoom.com   (반드시 여기서 먼저 검증)

⚠ 실주문 코드는 반드시 모의투자(is_mock=True)에서 충분히 검증 후 사용.
"""
from __future__ import annotations
import time
import requests
from dataclasses import dataclass

from engine.core import OrderIntent, Side


REAL_HOST = "https://api.kiwoom.com"
MOCK_HOST = "https://mockapi.kiwoom.com"


@dataclass
class Token:
    value: str
    expires_at: float  # epoch seconds

    @property
    def valid(self) -> bool:
        return bool(self.value) and time.time() < self.expires_at - 60


class KiwoomBroker:
    def __init__(self, app_key: str, secret_key: str, is_mock: bool = True,
                 timeout: float = 5.0):
        self.app_key = app_key
        self.secret_key = secret_key
        self.host = MOCK_HOST if is_mock else REAL_HOST
        self.timeout = timeout
        self._token: Token | None = None
        self._session = requests.Session()

    # ---------- 인증 ----------
    def _ensure_token(self) -> str:
        if self._token and self._token.valid:
            return self._token.value
        url = f"{self.host}/oauth2/token"
        r = self._session.post(
            url,
            json={
                "grant_type": "client_credentials",
                "appkey": self.app_key,
                "secretkey": self.secret_key,
            },
            headers={"Content-Type": "application/json;charset=UTF-8"},
            timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        # HTTP 200 이어도 키움은 return_code 로 실패를 알림 → 명시적으로 검사
        rc = data.get("return_code")
        token = data.get("token") or data.get("access_token", "")
        if (rc not in (0, None)) or not token:
            raise RuntimeError(
                f"토큰 발급 실패 (return_code={rc}): {data.get('return_msg', data)}"
            )
        # 만료는 보수적으로 1시간 잡음 (실제 응답값 있으면 그걸로 대체)
        self._token = Token(token, time.time() + 3600)
        return token

    def _headers(self, api_id: str) -> dict:
        return {
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": f"Bearer {self._ensure_token()}",
            "api-id": api_id,   # 키움 TR 코드 (예: kt10000 매수, kt10001 매도)
        }

    def _post(self, path: str, api_id: str, body: dict, _retries: int = 3) -> dict:
        url = f"{self.host}{path}"
        for i in range(_retries + 1):
            r = self._session.post(url, json=body,
                                   headers=self._headers(api_id),
                                   timeout=self.timeout)
            # 429(호출 한도) — 키움은 초당 호출 제한이 있다. 연속 차수 주문/폴링에서
            # 흔하므로 backoff 후 재시도한다 (실기 mock 에서 확인된 동작).
            if r.status_code == 429 and i < _retries:
                time.sleep(0.5 * (i + 1))
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError("도달 불가")  # for 문이 항상 return/raise

    # ---------- 잔고 조회 ----------
    def fetch_balance(self) -> dict:
        """계좌 평가잔고 (kt00018: 계좌평가잔고내역요청).
        총매입/총평가/총손익/수익률 + 보유종목 리스트를 돌려준다."""
        return self._post("/api/dostk/acnt", "kt00018",
                          {"qry_tp": "1", "dmst_stex_tp": "KRX"})

    def fetch_deposit(self) -> dict:
        """예수금 상세 (kt00001: 예수금상세현황요청). 예수금 / D+2 추정."""
        return self._post("/api/dostk/acnt", "kt00001", {"qry_tp": "2"})

    _DEPOSIT_KEYS = ("entr", "dnca_tot_amt", "prsm_dpst_aset_amt")

    def fetch_deposit_amount(self) -> float:
        """예수금 금액만 float 으로. 계좌별로 필드명이 달라 후보를 순서대로 시도."""
        dep = self.fetch_deposit()
        for k in self._DEPOSIT_KEYS:
            if dep.get(k) not in (None, ""):
                return self._num(dep[k])
        return 0.0

    # 잔고 응답의 수량/평단 필드명은 계좌·버전에 따라 다름 → 후보를 순서대로 시도
    _QTY_KEYS = ("rmnd_qty", "hldg_qty", "bal_qty", "trde_able_qty")
    _AVG_KEYS = ("pur_pric", "pchs_avg_pric", "avg_prc")

    @staticmethod
    def _num(v) -> float:
        try:
            return abs(float(str(v).replace(",", "").lstrip("+")))
        except (ValueError, TypeError):
            return 0.0

    def fetch_holdings(self) -> dict[str, dict]:
        """계좌 실보유 종목 {종목코드: {name, qty, avg, cur}} (kt00018).
        수량 0(전량 매도)인 종목은 제외 → 화면/엔진이 '지금 들고 있는 것'만 본다."""
        bal = self.fetch_balance()
        out: dict[str, dict] = {}
        for v in bal.values():
            if not isinstance(v, list):
                continue
            for h in v:
                if not isinstance(h, dict) or not h.get("stk_cd"):
                    continue
                code = str(h["stk_cd"]).lstrip("A")
                raw_qty = next((h[k] for k in self._QTY_KEYS
                                if h.get(k) not in (None, "")), None)
                qty = int(self._num(raw_qty))
                if raw_qty is not None and qty <= 0:
                    continue        # 수량 필드가 있는데 0 → 미보유
                avg = next((self._num(h[k]) for k in self._AVG_KEYS
                            if h.get(k) not in (None, "")), 0.0)
                out[code] = {
                    "name": str(h.get("stk_nm", "")).strip() or code,
                    "qty": qty,
                    "avg": avg,
                    "cur": self._num(h.get("cur_prc")),
                }
        return out

    def fetch_prices(self) -> dict[str, float]:
        """평가잔고(kt00018)의 보유종목 현재가를 {종목코드: 현재가}로 반환.
        runner 의 price_provider 로 그대로 사용 가능 (1콜로 전 종목 시세)."""
        return {c: h["cur"] for c, h in self.fetch_holdings().items() if h["cur"]}

    # ---------- 주문 ----------
    def send_order(self, intent: OrderIntent) -> dict:
        """OrderIntent → 키움 주문 API 호출.
        매수 api-id=kt10000, 매도 api-id=kt10001.
        trde_tp: 시장가=03(price=0일 때), 지정가=00.
        """
        is_buy = intent.side == Side.BUY
        api_id = "kt10000" if is_buy else "kt10001"
        trde_tp = "03" if intent.price == 0 else "00"
        body = {
            "dmst_stex_tp": "KRX",
            "stk_cd": intent.code,
            "ord_qty": str(intent.qty),
            "ord_uv": "" if intent.price == 0 else str(int(intent.price)),
            "trde_tp": trde_tp,
            "cond_uv": "",
        }
        resp = self._post("/api/dostk/ordr", api_id, body)
        return resp

    # ---------- 호가 조회 (명세 3: 호가/주문창) ----------
    def fetch_orderbook(self, code: str) -> dict:
        """주식호가 (ka10004). {cur, asks:[(가,잔량)…], bids:[…]} 정규화.
        TR 필드명은 계좌/버전에 따라 다를 수 있어 방어적으로 파싱한다."""
        raw = self._post("/api/dostk/mrkcond", "ka10004", {"stk_cd": code})

        def num(v):
            try:
                return abs(float(str(v).replace(",", "").lstrip("+")))
            except (ValueError, TypeError):
                return 0.0

        asks, bids = [], []
        # 1호가는 최우선(fpr = first-priority) 필드, 2~10호가는 _{n}th_pre_ 필드 (실기 대조)
        fa, fb = raw.get("sel_fpr_bid"), raw.get("buy_fpr_bid")
        if fa:
            asks.append((num(fa), num(raw.get("sel_fpr_req"))))
        if fb:
            bids.append((num(fb), num(raw.get("buy_fpr_req"))))
        for n in range(2, 11):
            ap = raw.get(f"sel_{n}th_pre_bid") or raw.get(f"sel_{n}th_pre")
            aq = raw.get(f"sel_{n}th_pre_req")
            bp = raw.get(f"buy_{n}th_pre_bid") or raw.get(f"buy_{n}th_pre")
            bq = raw.get(f"buy_{n}th_pre_req")
            if ap:
                asks.append((num(ap), num(aq)))
            if bp:
                bids.append((num(bp), num(bq)))
        # ka10004 응답에는 현재가 필드가 없다 → 최우선 매수/매도호가 중간값을 참고가로
        cur = num(raw.get("cur_prc") or raw.get("prpr") or 0)
        if not cur and asks and bids:
            cur = (asks[0][0] + bids[0][0]) / 2.0
        return {"cur": cur, "asks": asks, "bids": bids, "raw": raw}

    def fetch_quote(self, code: str) -> float:
        """종목 현재가 1건 (ka10001 주식기본정보요청). 미보유 종목 시세용."""
        raw = self._post("/api/dostk/stkinfo", "ka10001", {"stk_cd": code})
        for k in ("cur_prc", "prpr", "stck_prpr", "close_pric"):
            v = raw.get(k)
            if v not in (None, ""):
                return self._num(v)
        return 0.0

    # ---------- 미체결 조회 (명세 4.15) ----------
    def fetch_open_orders(self) -> dict[str, dict]:
        """미체결 주문 {주문번호: {...}} (kt00007 계좌별주문체결내역상세).
        미체결수량 > 0 인 주문만. 오류 시 예외 → 호출자가 스윕을 건너뛴다."""
        resp = self._post("/api/dostk/acnt", "kt00007",
                          {"qry_tp": "1", "stk_bond_tp": "0", "sell_tp": "0",
                           "dmst_stex_tp": "KRX"})
        out: dict[str, dict] = {}
        for v in resp.values():
            if not isinstance(v, list):
                continue
            for o in v:
                if not isinstance(o, dict):
                    continue
                ono = str(o.get("ord_no") or o.get("odno") or "").strip()
                raw = o.get("oso_qty") or o.get("rmn_qty") or o.get("unex_qty") or 0
                try:
                    remain = float(str(raw).replace(",", "").lstrip("+"))
                except (ValueError, TypeError):
                    remain = 0.0
                if ono and remain > 0:
                    out[ono] = {"remain": remain, **o}
        return out

    # ---------- 정정/취소 (kt10002 정정, kt10003 취소) ----------
    def cancel_order(self, orig_order_no: str, code: str, qty: int) -> dict:
        body = {
            "dmst_stex_tp": "KRX",
            "orig_ord_no": orig_order_no,
            "stk_cd": code,
            "cncl_qty": str(qty),
        }
        return self._post("/api/dostk/ordr", "kt10003", body)
