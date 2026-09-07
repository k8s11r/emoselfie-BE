"""방·참가자 상태 읽기 (SPEC 6장).

쓰기(슬롯 획득·전이)는 Lua와 분산 락으로 T5 이후에 붙는다. 여기서는
Redis 해시를 도메인 값으로 옮기는 읽기만 둔다.
"""

from __future__ import annotations

import json

from pydantic import BaseModel
from redis.asyncio import Redis

from app.game.state import Phase
from app.store import keys


class Participant(BaseModel):
    uuid: str
    participant_id: str
    joined_at: int
    disconnected_at: int | None = None


class RoomSnapshot(BaseModel):
    """한 시점의 방 상태. 읽기 전용 뷰다."""

    phase: Phase
    round_id: str | None = None
    emotion_idx: int | None = None
    first_join_at: int | None = None
    collect_deadline: int | None = None
    submit_deadline: int | None = None
    result_deadline: int | None = None
    participants: list[Participant] = []

    @property
    def participant_count(self) -> int:
        return len(self.participants)

    def find(self, uuid: str) -> Participant | None:
        return next((p for p in self.participants if p.uuid == uuid), None)

    def first_joiner(self) -> Participant | None:
        """가장 먼저 들어온 참가자. "지금 시작" 버튼의 주인이다 (C-3).

        joined_at이 같은 동시 입장이 있을 수 있어 participant_id로 순서를
        고정한다. 그러지 않으면 호출마다 답이 달라질 수 있다.
        """
        if not self.participants:
            return None
        return min(self.participants, key=lambda p: (p.joined_at, p.participant_id))


def _as_int(value: str | None) -> int | None:
    return int(value) if value not in (None, "") else None


async def read_snapshot(redis: Redis) -> RoomSnapshot:
    """방 상태와 참가자 목록을 함께 읽는다."""
    pipe = redis.pipeline()
    pipe.hgetall(keys.room_state())
    pipe.hgetall(keys.room_participants())
    state, raw_participants = await pipe.execute()

    participants = [
        Participant(uuid=uuid, **json.loads(blob))
        for uuid, blob in (raw_participants or {}).items()
    ]

    return RoomSnapshot(
        phase=Phase(state.get("phase", Phase.IDLE.value)),
        round_id=state.get("round_id") or None,
        emotion_idx=_as_int(state.get("emotion_idx")),
        first_join_at=_as_int(state.get("first_join_at")),
        collect_deadline=_as_int(state.get("collect_deadline")),
        submit_deadline=_as_int(state.get("submit_deadline")),
        result_deadline=_as_int(state.get("result_deadline")),
        participants=participants,
    )


async def has_submitted(redis: Redis, round_id: str | None, uuid: str) -> bool:
    """이 라운드에 제출을 확정했는지.

    새로고침 시 촬영 화면과 대기 화면을 가르는 유일한 근거다 (SPEC 9장).
    """
    if not round_id:
        return False
    return bool(await redis.hexists(keys.round_submissions(round_id), uuid))
