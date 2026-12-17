# 매직스플릿 데이터 모델 (전수 조사)

원본 제품이 종목별로 무엇을 들고 있는지 조사한 결과. 이 레포의 `state/positions.json`
스키마 v2 는 이 문서를 기준으로 설계되었다.

## 출처와 신뢰도

| 출처 | 접근 | 신뢰도 |
|---|---|---|
| 유진투자증권 매직스플릿 웹앱 `main.dart.js` (5.8MB Flutter 번들) | 직접 추출 — UI 문자열 1,168개 + API 필드 453개 | **높음** (실제 제품 코드) |
| [magicsplit.com/docs](https://magicsplit.com/docs/) (`docs_*.js` 번들) | 직접 추출 | 높음 (공식, 개념 설명 위주) |
| [sevensplit.com/magicsplit](https://www.sevensplit.com/magicsplit) | 직접 추출 | 높음 (등급별 한도) |
| [WikiDocs 공식 매뉴얼](https://wikidocs.net/book/8428) · [REST API 판](https://wikidocs.net/338509) | Cloudflare 차단 — 검색 스니펫만 | 중간 (목차·일부 문장) |

WikiDocs 본문은 봇 차단으로 읽지 못했다. 아래 필드명은 대부분 웹앱 번들에서 그대로 뽑은
것이므로 원문 그대로이고, "매뉴얼에만 나오는 개념"은 별도 표기했다.

---

## A. 종목 전략 (종목당 1개)

| API 필드 | UI 라벨 | 의미 |
|---|---|---|
| `code` / `stock_code` / `stock_name` | 종목명·코드 | |
| `auto_yn` | 자동매매 | **최상위 스위치.** OFF면 예약매수·NXT 가 ON 이어도 동작 안 함 |
| `auto_buy_yn` / `auto_sell_yn` | 자동매수 / 자동매도 | 따로 토글 → 매수전용 / **매도전용** 상태가 여기서 나온다 |
| `mode` | — | 자동 / 수동 |
| `max_buycount` | **관리차수** | 최대 매수 차수. 보유 5차인데 4로 낮추면 *추가 매수만* 중단 |
| `last_step_num` | — | 현재 보유 마지막 차수 |
| `order_step` | **주문차수** | 다음 주문이 나갈 차수. 4차 보유면 5차 고정, 더 큰 값 불가.<br>보유 차수에 수량을 더하려면 그 차수를 직접 선택 |
| `buy_ordertype` / `sell_ordertype` | 지정가·시장가 | 매수/매도 **따로** |
| `booster_yn`, `pb_yn`, `pb_per`, `pb_money`, `pb_ordertype` | 수익부스터 | 1차 익절 후 −N% 하락 시 1차 재매수. 금액·주문유형 별도.<br>**하락값 0% = 즉시 재매수** |
| `reservation_buy_yn` | 예약매수 | 감시가 도달 시 1차 진입 |
| `nxt_auto_trade_yn` | NXT 자동매매 | 프리마켓 08:00–08:50 / 애프터 15:30–20:00 |
| `right_yn`, `right_lock`, `event_lock` | 권리락 관리 | 액면분할·무상증자 시 자동매매 **Lock** |
| `qty_lock`, `qty_diff_yn`, `broker_qty` ↔ `ms_qty` | 수량락 | **증권사 수량 ≠ 매직스플릿 차수 수량이면 자동매매 설정 자체가 차단** |
| `total_qty`, `total_buy_money`, `avg_price` | 보유수량·매입금액·평단 | |

## B. 차수별 전략 `steps_info[]`

차수마다 **따로** 갖는다. 전 차수 공통 값이 아니다.

| 필드 | UI 라벨 | 비고 |
|---|---|---|
| `step_num` | 차수 | 1~50 (등급별) |
| `buy_per` | **매수 간격(%)** | 그 차수로 진입하는 하락폭 (직전 차수 체결가 대비) |
| `sell_per` | **매도 기준(%)** | 원문: *"수수료와 제세금 차감 후 목표 순수익률"* → **세후 기준** |
| `buy_money` | 차수별 매수 금액 | |
| `is_quantity_type` / `order_qty_amount` | "한 번 살 때 마다 얼만큼씩 살까요?" | **수량식 / 금액식 선택** |

- 기본 7차수까지는 화면에 고정 노출.
- "2차 설정값을 하위 차수에 일괄 적용" 버튼 존재.
- 감지 % 가 1% 미만이면 경고 — *수수료를 반영해 계산하므로 너무 작으면 연속 매수/매도 발생*.
  최소 2~3% 권장.

## C. 차수 원장 (물량 관리의 실체)

```
종목 → 차수(step_num) → 매수 세부내역[]   (한 차수에 체결이 여러 건 들어갈 수 있다)
                      → 매도 시 '완료 내역'으로 이동 (매수 건과 짝을 맞춰 보관)
```

| 필드 | UI |
|---|---|
| `buykey`, `idx`, `uid` | 차수 내 개별 체결 식별자 |
| `date`, `time`, `buy_date` | 거래날짜/시간 |
| `qty`, `avg_buy_price`, `total_buy_amount` | 매수 수량·단가·금액 |
| `sell_date`, `sell_price`, 매도수량 | 매도 내역 |
| `realized_profit`, `profit_per`, `profit_money` | **확정** 손익 / 수익률 |
| `order_no`, 체결번호 | 선택 입력 |
| `fee_buy`, `fee_sell`, `fee_tax` | 수수료·세금 |

수동 편집이 정식 기능이다:

- 매수 내역 추가 / 수정
- **완료 매매 내역 추가** — 추가하면 그 차수는 완료 내역으로 이동
- 차수 삭제 — 마지막 차수를 지우면 자동매매·예약매수 설정도 함께 삭제되고 수량락 해제
- 차수 조정 중에는 해당 종목 자동매매가 전부 OFF 되고, 미체결이 없어야 한다

## D. 계정 전체 보호설정

| 필드 | UI | 비고 |
|---|---|---|
| `protect_max_account_amount(_yn)` | 최대 매입 금액 제한 | |
| `protect_max_consecutive_buy(_yn)` | 연속 매수 제한 | **매수 직후 40초 이내 추가 매수 = 1회**로 인정.<br>매도 없이 매수만 연속인 경우만 카운트. 최대 20회 |
| `protect_today_max_buy_count_item(_yn)` | 당일 종목별 최대 매수 횟수 | |
| `protect_today_max_buy_count_total(_yn)` | 당일 전체 최대 매수 횟수 | |
| `protect_today_max_buy_amount_total(_yn)` | 당일 최대 매수 금액 | |
| `unfilled_order_yn`, `open_order_cancel_yn` | 미체결 자동취소 | |

보호가 발동하면 → **해당 종목을 매도전용 또는 수동으로 전환**한다.

## E. 부가 기능

- **프리셋** (`name`, `default_yn` + 전략 전체): 기본 프리셋을 지정하면
  **신규로 1차 매수가 발생한 종목에 자동 적용**된다.
- **그룹** (`gr_idx`, `gr_name`, `gr_codes`): 그룹 단위 일괄 설정.
- **리스플릿** (`enable_resplit_q`, `resplitSellTargetPercent`): 총 매입금액을 유지한 채
  차수별 단가·간격을 재분배 (오차 0.1% 이내). 실행하면 기존 차수는 사라지고 리셋.
- **1차수로 합치기** (`merge_to_first_step_yn`): 증권사 평단 기준으로 변경.
- **한도**: `max_split_count`(차수), `max_split_item_count`(종목),
  `max_auto_trade_amount`(총 투자금 = **차수별 설정금액의 합**, 실제 매수액이 아님).
  무료 7종목/10차수 · Pro 최대 300종목/50~100차수.

---

## 이 레포 스키마 v2 매핑

| 매직스플릿 | `state/positions.json` v2 |
|---|---|
| A. 종목 전략 | `positions[code]` 상단 필드 |
| B. 차수별 전략 | `positions[code].steps_info[]` |
| C. 차수 원장 | `positions[code].steps[].fills[]` / `.completed[]` |
| D. 보호설정 | 최상위 `protect` |
| 기본값 | 최상위 `rule` (종목·차수에 값이 없을 때 폴백) |

v1(`lots[]`, `rule.buy_drop_pct`, `take_profit_pct` …)은
[engine/schema.py](../engine/schema.py) 가 로드 시 자동으로 v2 로 올린다.

### 의도적으로 다르게 둔 것

- **NXT / 그룹 / 리스플릿 / 멤버십 한도**는 스키마에 자리만 두지 않았다. 필요해지면 추가.
- `order_step`(주문차수)은 저장하지 않고 `last_step + 1` 로 파생한다 — 원본도 그렇게 강제한다.
- `anchor_price` 는 1차 체결가에서 파생한다. v1 호환을 위해 필드는 남겨 두되 권위값이 아니다.
