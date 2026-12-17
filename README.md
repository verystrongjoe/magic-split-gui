# MAGIC SPLIT GUI

키움증권 **분할매매(매직스플릿)** 를 관리·시각화하는 Streamlit 대시보드입니다.
실시간 잔고 화면을 그대로 재현하고, 차수(lot) 단위 매수/매도 상태를 엔진이 관리하며,
투자 참고용 거시지표(투자자예탁금·정기예금 금리)와 미국 3배 레버리지 ETF 지표(RSI·변동성·수익률)를 함께 봅니다.

---

## 핵심 기능

- **실시간 잔고 화면** — 키움 MAGIC SPLIT UI를 Streamlit으로 재현 (14개 컴포넌트 C1~C14)
- **분할매매 엔진** — 차수별 lot 상태를 복원하고 규칙에 따라 매수/매도 신호 생성
  - 규칙: **직전 매수가 −3%마다 추가매수 / 각 차수 +3% 도달 시 해당 차수 매도**
- **키움 REST 연동** — 토큰 발급, 예수금·평가잔고·보유종목·현재가 조회, 주문 전송
- **거시지표 페이지** — 정기예금 금리(ECOS) + 투자자예탁금(KOSIS 역사 + 네이버 최근)
- **미국 3배 ETF 페이지** — 20종목의 RSI(14)·실현변동성·ATR·MDD·MoM/YoY 수익률
- **안전장치** — 기본 DRY-RUN(주문 미전송), 실주문은 `--arm` 명시 필요

---

## 프로젝트 구조

```
magic-split-gui/
├── app.py                     # Streamlit 메인 — 실시간 잔고 화면(C1~C14) + 컨트롤
├── pages/
│   ├── 1_예탁금_예금금리.py       # 투자자예탁금·정기예금 금리 시계열
│   ├── 2_미국_3배레버리지_ETF_RSI.py  # 미국 3배 ETF · RSI · 변동성 · 수익률
│   ├── 3_매매내역.py             # 종료 차수 순손익 리포트 (수수료·세금 반영)
│   └── 4_호가_주문창.py          # 호가 + 차수지정 수동주문 + 미체결 일괄취소 (명세 3)
│
├── engine/
│   ├── core.py                # 분할매매 엔진 (SplitEngine/SplitConfig/Position/Lot)
│   ├── seed.py                # state/positions.json → 엔진 상태 복원 + 규칙 역산
│   ├── ledger.py              # 매매내역 원장(순손익) + 자동매매 이벤트 로그
│   ├── pending.py             # 미체결 지정가 자동취소·재주문 관리 (명세 4.15)
│   ├── watch.py               # 예약매수·수익부스터 자동감시 (명세 4.12/4.13)
│   └── presets.py             # 자동매매 프리셋 + 종목별 설정 (명세 4.4/4.5)
├── broker/
│   └── kiwoom.py              # 키움 REST 어댑터 (토큰/잔고/현재가/주문)
├── runner.py                  # 시세→엔진→주문 폴링 루프 (TradeRunner)
├── main.py                    # 러너 부트스트랩 (오프라인/라이브, DRY/ARM)
│
├── macro/
│   ├── ecos.py                # 한국은행 ECOS (정기예금 금리)
│   ├── kosis.py               # KOSIS (투자자예탁금 역사 1997~2016)
│   ├── investor_deposit.py    # 네이버 증시자금동향 (고객예탁금 일별, 누적 적재)
│   └── etf.py                 # 야후 파이낸스 (미국 ETF OHLC + RSI/변동성/수익률)
│
├── state/
│   ├── positions.json         # 종목별 차수(lot) 그라운드 트루스 + 매매 규칙
│   └── investor_deposit.csv   # 네이버 예탁금 누적 이력 (실행할수록 성장)
│
├── test_kiwoom_api.py         # 키움 연결 테스트 (조회 전용)
├── test_seed.py               # 시드 복원 + 계좌 교차검증
├── test_sim.py                # 엔진 하락 진입 / 반등 익절 시뮬레이션
├── test_runner.py             # 러너+엔진 통합 (가짜 시세)
├── test_auto.py               # 자동매매 정책·2단계 판정·안전장치·순손익 원장
├── test_pending.py            # 미체결 자동취소 로직 (취소·재주문·횟수상한·체결감지)
├── test_watch.py              # 예약매수·수익부스터 (트리거·만료·졸업 재등록)
├── test_correct.py            # 중간가·호가단위 보정 (명세 4.16)
├── test_presets.py            # 프리셋 CRUD·종목 적용 (명세 4.4/4.5)
├── test_history.py            # 과거 거래 종목 요약·보유필터 (명세 4.9)
└── requirements.txt
```

---

## 설치

```bash
conda activate start_fire        # (또는 원하는 파이썬 3.8+ 환경)
pip install -r requirements.txt
```

의존성: `streamlit`, `requests`, `python-dotenv`, `streamlit-autorefresh`, `pandas`
(`streamlit-autorefresh`는 선택 — 없으면 자동갱신만 꺼지고 나머지는 정상 동작)

### 환경변수 (`.env`)

프로젝트 루트에 `.env`를 두고 아래 키를 채웁니다. **값은 커밋하지 마세요.**

| 변수 | 용도 | 발급처 |
|------|------|--------|
| `KIWOOM_APP_KEY` / `KIWOOM_SECRET_KEY` | 키움 실전 API | 키움증권 OpenAPI |
| `KIWOOM_TEST_APP_KEY` / `KIWOOM_TEST_SECRET_KEY` | 키움 모의투자 API | 키움증권 OpenAPI |
| `KIWOOM_IS_MOCK` | `0`=실전(기본) / `1`=모의 | — |
| `ECOS_API_KEY` | 한국은행 통계 (정기예금 금리) | ecos.bok.or.kr |
| `KOSIS_API_KEY` | 통계청 (투자자예탁금 역사) | kosis.kr |
| `FINLIFE_API_KEY` | 금감원 금융상품 (예비) | finlife.fss.or.kr |
| `DATA__API_KEY` | 공공데이터포털 (예비) | data.go.kr |

> ⚠ 키움 실전 API는 **지정단말기 인증**이 켜져 있으면 등록되지 않은 IP에서 거부됩니다.
> `8050:지정단말기 인증 실패` 오류 시 키움 OpenAPI 관리에서 지정단말기를 해제하거나 IP를 등록하세요.

---

## 실행

### 1) 대시보드

```bash
streamlit run app.py --server.port 8502
```

- 파일 워처가 inotify 한도(`inotify instance limit reached`)에 걸리면:
  ```bash
  streamlit run app.py --server.port 8502 --server.fileWatcherType poll
  ```
- 접속: `http://localhost:8502`
  - 메인: 실시간 잔고 화면 (🔄 조회 / 검색 / 정렬 / ⏱ 자동갱신 / ⚙ 자동매매 신호(DRY))
  - 사이드바: **예탁금 예금금리**, **미국 3배레버리지 ETF RSI**

### 2) 매매 러너 (CLI)

```bash
python main.py                       # 오프라인 시드 시세로 1 tick (DRY, 안전)
python main.py --live                # 키움 실시간 시세로 1 tick (DRY)
python main.py --live --loop         # 폴링 루프 (DRY)
python main.py --live --loop --arm   # ⚠ 실주문 전송 (dry_run 해제)
```

기본은 **DRY-RUN**(주문 미전송)입니다. 실거래는 `--arm`을 반드시 명시해야 합니다.

### 3) 테스트

```bash
python test_kiwoom_api.py            # 키움 연결·잔고 조회 (조회 전용)
python test_seed.py                  # 차수 수량 == 계좌 보유수량 교차검증
python test_sim.py                   # 엔진 하락 진입 / 반등 익절
python test_runner.py                # 러너+엔진 통합 (가짜 시세)
```

---

## 분할매매 엔진

`engine/core.py` 는 시세/브로커와 분리된 순수 로직입니다.
`on_quote(현재가)` → `OrderIntent[]` 를 반환하고, 체결은 `apply_fill()` 로 상태에 반영합니다.

- **Position / Lot** — 종목의 차수별 보유분 (`level`, `qty`, `price`) — 최대 **50차**
- **SplitConfig** — 매매 규칙 + 자동매매 정책
  - `drop_basis="last_fill"` : 직전 체결가 × (1 − `step_pct`%) 도달 시 추가매수
  - `take_profit_pct` : 각 차수 매수가 대비 +% 도달 시 그 차수 매도
  - `qty_mode="fixed_amount"` : 차수당 고정 금액 투입
  - `mode` (manual/auto), `auto_buy`/`auto_sell` (개별 on/off — 매수만 끄면 '매도전용')
  - `order_type` (market/limit — 지정가는 도달가로 주문)
- **2단계 자동매매 판정** (러너): 전역 스위치 `auto_enabled` → 종목별 `mode`/`auto_buy`/`auto_sell`
- **안전장치**: 주문 오류(증거금 부족 등) 발생 시 **전체 자동매매 자동 중지** + 알림 콜백
- **원장/로그**: 청산 차수는 수수료·세금 반영 순손익으로 `state/trades.jsonl`, 이벤트는 `trade_log.jsonl`

### 상태 시드 (`state/positions.json`)

종목별 차수(날짜·수량·매입가)와 매매 규칙(`rule`)을 담은 **단일 그라운드 트루스**입니다.
`engine/seed.py` 가 이걸 읽어 엔진을 복원하고, `base_amount`(차수당 금액)와 하락률은
실제 체결 이력에서 역산합니다. `test_seed.py` 로 차수 수량 합이 키움 계좌와 일치하는지 검증합니다.

```jsonc
"rule": {
  "drop_basis": "last_fill",   // 직전 매수가 기준
  "buy_drop_pct": 3.0,          // 3% 하락마다 매수
  "take_profit_pct": 3.0,       // 각 차수 3% 상승 시 매도
  "max_levels": 20
}
```

---

## 데이터 소스

| 지표 | 소스 | 범위 | 비고 |
|------|------|------|------|
| 실시간 잔고·현재가·예수금 | 키움 REST (kt00018/kt00001) | 실시간 | API 키 필요 |
| 정기예금 금리(전체 평균) | ECOS `121Y002/BEABAA211` | 1996~현재, 월 | ✅ 연속 |
| 투자자예탁금 (역사) | KOSIS `376/DT_376_20_SDMF011V_1` | 1997~2016, 월 | 단종 통계 |
| 투자자예탁금 (최근) | 네이버 증시자금동향 | 최근 ~20일 → CSV 누적 | 실행할수록 성장 |
| 미국 3배 ETF 시세 | 야후 파이낸스 차트 API | 최대 5년, 일 | 무키·무패키지 |

> 투자자예탁금은 **2016~2025 구간이 공백**입니다(무료 API에 연속 소스 없음, 금투협 FreeSIS는 봇 차단).
> 차트에 해당 공백을 명시 표기합니다. 전체 연속 이력이 필요하면 FreeSIS 엑셀을 받아 CSV로 백필할 수 있습니다.

---

## 명세 구현 현황 (로드맵)

| # | 기능 | 상태 |
|---|------|------|
| 4.1 | 차수 관리 엔진 (최대 50차, 독립 손익) | ✅ 완료 |
| 4.2 | 수동/자동 매매 모드 (종목별) | ✅ 완료 |
| 4.3 | 자동매매 설정 (최대차수·자동매수/매도 개별·시장가/지정가·하락%/수익%/차수당 금액) | ✅ 완료 |
| 4.6 | 안전장치 (오류 시 전체 중지) + 2단계 판정 | ✅ 완료 |
| 4.7 | 자동매매 로그 (이벤트/오류) | ✅ 완료 |
| 4.8 | 매매내역·순손익 리포트 (수수료·세금 반영) | ✅ 완료 |
| 3 | 실시간 잔고 UI (평단·차수·자동/수동) | ✅ 완료 |
| 4.4/4.5 | 프리셋 저장·추가·삭제·수정 + 종목별 설정·불러오기 UI | ✅ 완료 |
| 4.9 | 과거 거래 종목 조회 (보유/졸업/전체 필터·종목별 요약·상세 드릴다운·CSV) | ✅ 완료 |
| 4.10/4.11 | 거래내역 추가/삭제, 리스플릿 (Pro) | ⏳ 예정 |
| 4.12 | 예약 매수 감시 (지정가 도달 시 1차 신규매수·신규전용·100종목·유효일·4탭) | ✅ 완료 |
| 4.13 | 수익부스터 (졸업 시 재진입 감시 자동등록·-N% 재매수) | ✅ 완료 |
| 4.15 | 미체결 자동 취소 (N분 경과 취소·현재가 재주문·횟수상한·관리목록) | ✅ 완료 |
| 4.14 | 대체거래소(NXT) 프리/애프터마켓 | ⏳ 예정 |
| 4.16 | 중간가 지정가 자동 보정 (호가단위 스냅·매도/매수쪽 방향) | ✅ 완료 |
| 4.17 | 그룹 관리 (Pro) | ⏳ 예정 |
| 3 | 호가·주문창 (차수 지정 수동주문·시장가/지정가·ARM 가드·미체결 일괄취소) | ✅ 완료 |
| 3 | 차트(차수 매수라인 시각화) | ⏳ 예정 |

> ✅ = 반영됨. ⏳ = 아키텍처는 준비됨(엔진/브로커/상태), UI·부가 로직 추가 개발 필요.

## 안전 수칙

- 러너·대시보드 모두 **기본 DRY-RUN** — 주문을 전송하지 않습니다.
- 실주문은 `main.py --arm` 에서만 나갑니다. 실전 전 **반드시 모의투자(`KIWOOM_IS_MOCK=1`)로 충분히 검증**하세요.
- `.env` / 원본 응답(`kiwoom_balance_raw.json`) 등 비밀·계좌 정보는 커밋하지 마세요.
