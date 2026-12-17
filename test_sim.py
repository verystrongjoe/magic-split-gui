"""엔진 동작 검증: 하락하면 차수 진입, 반등하면 차수 익절."""
import sys
sys.path.insert(0, "/home/claude/magicsplit")
from engine.core import SplitEngine, SplitConfig, Position, Side

# 화면 KODEX 코스닥 레버리지 유사 시나리오:
# 1차 진입 ~15,800 부근에서 시작, 차수별 하락 트리거 설정
cfg = SplitConfig(
    buy_drop_pct=[0, 3, 5, 8, 11, 14],   # 1~6차 누적 하락률
    take_profit_pct=3.0,
    qty_mode="fixed_amount",
    base_amount=2_700_000,                # 차수당 약 270만 투입
    martingale_ratio=1.0,
)
eng = SplitEngine(cfg, Position(code="229200"))

# 하락장 시뮬레이션 (16,000 -> 12,800)
prices_down = [16000, 15500, 15100, 14700, 14200, 13700, 12810]
print("=== 하락: 차수 진입 ===")
for p in prices_down:
    intents = eng.on_quote("229200", p)
    for it in intents:
        # 즉시 체결됐다고 가정
        eng.apply_fill(it.side, it.level, it.qty, p)
        print(f"가격 {p:>6,} | {it.reason:>12} | {it.side.value} {it.qty:>4}주 "
              f"@ {p:,} | 보유차수={eng.pos.level} 평단={eng.pos.avg_price:,.0f}")

print(f"\n현재 보유: {eng.pos.total_qty}주, 평단 {eng.pos.avg_price:,.0f}, "
      f"차수 {eng.pos.level}")

# 반등 시뮬레이션 -> 최근 차수부터 익절
print("\n=== 반등: 차수 익절 ===")
prices_up = [13200, 13700, 14200, 14800, 15400]
for p in prices_up:
    intents = eng.on_quote("229200", p)
    for it in intents:
        eng.apply_fill(it.side, it.level, it.qty, p)
        print(f"가격 {p:>6,} | {it.reason:>12} | {it.side.value} {it.qty:>4}주 "
              f"@ {it.price:,} | 보유차수={eng.pos.level}")
