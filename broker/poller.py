# -*- coding: utf-8 -*-
"""백그라운드 시세 폴러
=====================
스트림릿은 리런마다 스크립트를 처음부터 다시 돈다. 조회를 렌더 경로에서 하면
  · 화면이 HTTP 왕복시간만큼 멈추고
  · 브라우저 탭 수 × 리런 횟수만큼 키움 API 호출이 늘어난다.
그래서 폴러 스레드 1개가 고정 주기로 잔고(kt00018)를 조회해 스냅샷만 갱신하고,
UI 는 그 스냅샷을 읽기만 한다 → **화면 갱신 주기와 API 호출 주기가 분리**된다.

  poller = LivePoller(get_broker).start()
  poller.wait_first(6.0)          # 첫 진입: 첫 스냅샷까지만 대기
  snap = poller.snapshot()        # {holdings, prices, deposit, ts, count, error}

예수금은 자주 변하지 않으므로 deposit_every(기본 30s)마다만 따로 조회한다.
연속 실패 시 지수 백오프로 API 를 때리지 않는다.
"""
from __future__ import annotations
import logging
import threading
import time

log = logging.getLogger(__name__)

MAX_BACKOFF = 16          # 실패 시 대기 배수 상한 (interval × 16)


class LivePoller:
    def __init__(self, broker_factory, interval: float = 2.0,
                 deposit_every: float = 30.0, idle_after: float = 180.0):
        self._factory = broker_factory
        self._broker = None
        self.interval = max(1.0, float(interval))
        self.deposit_every = float(deposit_every)
        self.idle_after = float(idle_after)
        self._last_read = time.time()        # 마지막으로 UI 가 스냅샷을 읽은 시각
        self._lock = threading.Lock()
        self._first = threading.Event()      # 첫 성공 조회 완료
        self._stop = threading.Event()
        self._wake = threading.Event()       # 주기 변경/즉시조회 신호
        self._thread: threading.Thread | None = None
        self._snap: dict = {
            "holdings": None, "prices": {}, "deposit": 0.0,
            "ts": 0.0, "count": 0, "error": None, "idle": False,
        }

    # ---------- 상태 ----------
    def snapshot(self) -> dict:
        """마지막 스냅샷 (얕은 복사 — 호출자가 들고 있어도 폴러가 덮어쓰지 않음).
        읽는 행위가 곧 '화면이 살아있다'는 신호 → 유휴 중단 타이머를 리셋한다."""
        self._last_read = time.time()
        with self._lock:
            return dict(self._snap)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def wait_first(self, timeout: float = 6.0) -> bool:
        """첫 스냅샷이 찰 때까지 대기. 첫 화면이 시드로 뜨는 걸 막는 용도."""
        return self._first.wait(timeout)

    def set_interval(self, sec: float) -> None:
        sec = max(1.0, float(sec))
        if sec != self.interval:
            self.interval = sec
            self._wake.set()                 # 다음 주기를 기다리지 말고 즉시 반영

    def refresh_now(self) -> None:
        self._wake.set()

    # ---------- 수명주기 ----------
    def start(self) -> "LivePoller":
        """미기동/사망 시에만 스레드를 띄운다 (리런마다 호출해도 안전)."""
        if self.alive:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="live-poller",
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # ---------- 루프 ----------
    def _loop(self) -> None:
        last_dep = 0.0
        fail = 0
        while not self._stop.is_set():
            # 브라우저를 닫아도 스레드는 살아있다 → 아무도 안 보는 동안엔 조회 중단
            # (다시 화면이 열려 snapshot() 을 읽으면 다음 주기에 자동 재개)
            if time.time() - self._last_read > self.idle_after:
                with self._lock:
                    self._snap["idle"] = True
                self._wake.wait(self.interval)
                self._wake.clear()
                continue
            try:
                if self._broker is None:
                    self._broker = self._factory()
                holdings = self._broker.fetch_holdings()
                prices = {c: h["cur"] for c, h in holdings.items() if h["cur"]}
                now = time.time()
                deposit = None
                if now - last_dep >= self.deposit_every:
                    try:
                        deposit = self._broker.fetch_deposit_amount()
                    except Exception:        # 예수금 실패는 시세까지 막지 않는다
                        log.debug("예수금 조회 실패", exc_info=True)
                    last_dep = now
                with self._lock:
                    self._snap.update(holdings=holdings, prices=prices, ts=now,
                                      count=self._snap["count"] + 1,
                                      error=None, idle=False)
                    if deposit:
                        self._snap["deposit"] = deposit
                self._first.set()
                fail = 0
            except Exception as e:
                fail += 1
                self._broker = None          # 토큰/세션 깨졌을 수 있으니 재생성
                with self._lock:
                    self._snap["error"] = f"{type(e).__name__}: {e}"[:120]
                log.warning("폴러 조회 실패(%d회): %s", fail, e)
                self._first.set()            # 실패도 '결과' — 첫 진입을 무한 대기시키지 않음

            wait = self.interval * min(2 ** fail, MAX_BACKOFF) if fail else self.interval
            self._wake.wait(wait)
            self._wake.clear()
