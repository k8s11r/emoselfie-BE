"""Redis 키 네임스페이스와 TTL (SPEC 6장).

키 문자열을 만드는 곳은 여기뿐이다. 다른 모듈이 문자열을 직접 조립하면
접두사와 TTL 규약이 조용히 갈라진다.

**모든 키에 TTL을 둔다.** 서버가 죽어도 방이 영구히 잠기지 않아야 한다.
"""

from __future__ import annotations

PREFIX = "emoselfie:"

# TTL (SPEC 6장 표)
ROOM_TTL_SEC = 30 * 60
ROUND_TTL_SEC = 10 * 60
IMAGE_TTL_SEC = 120
LOCK_TTL_MS = 5000


def room_state() -> str:
    """hash — phase, round_id, emotion_idx, 각 마감 시각."""
    return f"{PREFIX}room:state"


def room_participants() -> str:
    """hash — uuid → {participant_id, joined_at, disconnected_at}."""
    return f"{PREFIX}room:participants"


def room_slots() -> str:
    """string — 점유 수 카운터. Lua로만 증가시킨다."""
    return f"{PREFIX}room:slots"


def round_submissions(round_id: str) -> str:
    """hash — uuid → {submitted_at, status, probs, target_score, rank}."""
    return f"{PREFIX}round:{round_id}:submissions"


def round_image(round_id: str, uuid: str) -> str:
    """string — JPEG 바이트. TTL 120초 + 리셋 시 명시적 삭제."""
    return f"{PREFIX}round:{round_id}:image:{uuid}"


def round_scan_pattern(round_id: str) -> str:
    """리셋 시 `round:{id}:*`를 명시적으로 지우기 위한 SCAN 패턴."""
    return f"{PREFIX}round:{round_id}:*"


def lock(name: str) -> str:
    """string — 분산 락 (SET NX PX)."""
    return f"{PREFIX}lock:{name}"
