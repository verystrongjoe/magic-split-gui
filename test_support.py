# -*- coding: utf-8 -*-
"""
테스트 공용 헬퍼
==============
차수 원장(state/positions.json)은 체결이 실제로 기록되는 파일이다.
dry_run=False 로 러너를 돌리는 테스트가 실데이터를 덮어쓰지 않도록
**반드시** 사본을 쓰게 한다.

  from test_support import temp_state
  STATE = temp_state()                       # 사본 경로
  r = TradeRunner.from_state(br, dry_run=False, state_path=STATE)
"""
from __future__ import annotations

import os
import shutil
import tempfile

_REAL = os.path.join(os.path.dirname(__file__), "state", "positions.json")


def temp_state(src: str = _REAL) -> str:
    """실 원장을 임시 디렉토리에 복사하고 그 경로를 돌려준다."""
    d = tempfile.mkdtemp(prefix="magicsplit-state-")
    dst = os.path.join(d, "positions.json")
    shutil.copyfile(src, dst)
    # engine.schema 를 직접 부르는 코드까지 사본을 보게 한다
    os.environ["MAGICSPLIT_STATE"] = dst
    return dst
