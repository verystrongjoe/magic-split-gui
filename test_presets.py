# -*- coding: utf-8 -*-
"""프리셋 관리(4.4) + 종목별 설정/적용(4.5) 검증 — 임시 파일 사용."""
import os
import sys
import json
import shutil
import tempfile

from engine.presets import (PresetStore, set_symbol_config, get_symbol_config,
                            apply_preset_to_symbol, POSITIONS_PATH)
from engine.seed import build_positions


def main() -> int:
    tmp = tempfile.mkdtemp()
    presets_path = os.path.join(tmp, "presets.json")
    pos_path = os.path.join(tmp, "positions.json")
    shutil.copy(POSITIONS_PATH, pos_path)
    ok = True

    # 1) 기본 프리셋 로드 + CRUD
    store = PresetStore(presets_path)
    c = set(store.all().keys()) >= {"대형주(보수 3%/10차)", "코스닥(공격 5%/20차)", "매도전용"}
    print("기본 프리셋 로드:", "OK" if c else "FAIL"); ok &= c

    store.save("내전략", {"mode": "auto", "auto_buy": True, "auto_sell": True,
                        "order_type": "limit", "max_levels": 7, "take_profit_pct": 4,
                        "buy_drop_pct": 4, "base_amount": 1500000,
                        "booster": True, "booster_drop_pct": 2, "몰래": "무시"})
    saved = store.get("내전략")
    c = saved and saved["max_levels"] == 7 and "몰래" not in saved   # 허용 키만 저장
    print("프리셋 추가(필드 필터):", "OK" if c else "FAIL"); ok &= c

    c = store.delete("내전략") and store.get("내전략") is None
    print("프리셋 삭제:", "OK" if c else "FAIL"); ok &= c

    # 2) 종목별 직접 설정 (4.5)
    set_symbol_config("035720", {"max_levels": 8, "take_profit_pct": 5,
                                 "buy_drop_pct": 5, "auto_buy": True}, pos_path)
    cur = get_symbol_config("035720", pos_path)
    c = cur["max_levels"] == 8 and cur["take_profit_pct"] == 5
    print("종목별 설정 저장:", "OK" if c else "FAIL"); ok &= c

    # 3) 프리셋 불러오기 적용 (4.5) + 엔진 반영 확인
    apply_preset_to_symbol("035720", "코스닥(공격 5%/20차)", pos_path, store)
    seed = build_positions(pos_path)
    cfg = seed["035720"].engine.cfg
    c = (cfg.max_levels == 20 and cfg.take_profit_pct == 5 and cfg.step_pct == 5
         and cfg.booster is True)
    print(f"프리셋 적용→엔진: max={cfg.max_level} tp={cfg.take_profit_pct} "
          f"step={cfg.step_pct} booster={cfg.booster}", "OK" if c else "FAIL"); ok &= c

    # 4) 실제 state/positions.json 은 건드리지 않았는지
    real = json.load(open(POSITIONS_PATH, encoding="utf-8"))
    c = real["positions"]["035720"].get("max_levels") != 20   # 실파일 불변
    print("실 state 보호:", "OK" if c else "FAIL"); ok &= c

    print("\n전체:", "PASS ✓" if ok else "FAIL ✗")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
