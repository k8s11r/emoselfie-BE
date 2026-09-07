"""서버 시각. 모든 시각 판단의 유일한 출처다 (SPEC 14장).

클라이언트가 보낸 시각은 로그용으로도 쓰지 않는다.
"""

from __future__ import annotations

import time


def now_ms() -> int:
    """epoch ms. 페이로드에는 항상 이 정수만 싣는다."""
    return int(time.time() * 1000)
