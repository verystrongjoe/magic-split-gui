"""러너+엔진 통합 검증 (키움 호출 없음, dry_run)."""
import sys, logging
sys.path.insert(0, "/home/claude/magicsplit")
logging.basicConfig(level=logging.INFO, format="%(message)s")

from engine.core import SplitEngine, SplitConfig, Position
from runner import TradeRunner

# 가짜 시세 시퀀스를 주입한 러너
class FakeFeedRunner(TradeRunner):
    def __init__(self, broker, engines, feed):
        super().__init__(broker, engines, dry_run=True)
        self.feed = feed  # {code: [price...]}
        self.i = 0
    def _fetch_price(self, code):
        seq = self.feed[code]
        return seq[min(self.i, len(seq) - 1)]
    def tick(self):
        super().tick()
        self.i += 1

cfg = SplitConfig(
    buy_drop_pct=[0, 3, 6, 9],
    take_profit_pct=4.0,
    qty_mode="fixed_amount", base_amount=1_000_000,
)
engines = {"229200": SplitEngine(cfg, Position(code="229200"))}
feed = {"229200": [16000, 15400, 15000, 14500, 15100, 15700, 16300]}

runner = FakeFeedRunner(broker=None, engines=engines, feed=feed)
print("=== 통합 루프 (dry_run) ===")
runner.run(interval=0, max_ticks=7)

pos = engines["229200"].pos
print(f"\n최종: 차수={pos.level} 보유={pos.total_qty}주 "
      f"평단={pos.avg_price:,.0f} anchor={pos.anchor_price:,.0f}")
