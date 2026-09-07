"""Socket.IO 이벤트 페이로드와 발행 함수 (SPEC 10장).

**서버 → 클라이언트 단방향이다.** 클라이언트는 소켓으로 아무것도 보내지 않는다
(제출·시작은 HTTP).

`room:state`는 방 전체 브로드캐스트라 **1인용 값을 실을 수 없다.** 수신자마다
달라지는 `submitted`·`is_first_joiner`·`emotion`은 9장의 방 상태 응답으로만
내려간다.
"""

from __future__ import annotations

from typing import Literal

import socketio
from pydantic import BaseModel
from redis.asyncio import Redis

from app.clock import now_ms
from app.game.emotions import Emotion
from app.game.result import RoundResult
from app.game.state import Phase
from app.store import room

ROOM_STATE = "room:state"
ROUND_REVEALED = "round:revealed"
ROUND_FINALIZED = "round:finalized"
ROOM_RESET = "room:reset"


class RoomStatePayload(BaseModel):
    phase: Phase
    participant_count: int
    capacity: int
    collect_deadline: int | None
    submit_deadline: int | None
    result_deadline: int | None
    round_id: str | None
    server_now: int


async def build_room_state_payload(redis: Redis, capacity: int) -> RoomStatePayload:
    snapshot = await room.read_snapshot(redis)
    return RoomStatePayload(
        phase=snapshot.phase,
        participant_count=snapshot.participant_count,
        capacity=capacity,
        collect_deadline=snapshot.collect_deadline,
        submit_deadline=snapshot.submit_deadline,
        result_deadline=snapshot.result_deadline,
        round_id=snapshot.round_id,
        server_now=now_ms(),
    )


async def publish_room_state(
    sio: socketio.AsyncServer, redis: Redis, capacity: int, *, to: str | None = None
) -> None:
    """상태·참가자·마감이 바뀔 때마다 발행한다.

    접수 창 연장도 이 이벤트의 `collect_deadline` 갱신으로 표현하며 별도
    이벤트를 두지 않는다. `to`를 주면 그 소켓에만 보낸다(연결 직후 1회).
    """
    payload = await build_room_state_payload(redis, capacity)
    await sio.emit(ROOM_STATE, payload.model_dump(mode="json"), to=to)


class RoundRevealedPayload(BaseModel):
    """`playing` 진입 시 1회 발행 (SPEC 10장).

    새로고침한 클라이언트는 이 이벤트를 다시 받지 못하므로, 주제는
    `GET /api/state`로도 조회할 수 있어야 한다.
    """

    round_id: str
    emotion: Emotion
    submit_deadline: int
    server_now: int


async def publish_round_revealed(
    sio: socketio.AsyncServer, *, round_id: str, emotion: Emotion, submit_deadline: int
) -> None:
    payload = RoundRevealedPayload(
        round_id=round_id,
        emotion=emotion,
        submit_deadline=submit_deadline,
        server_now=now_ms(),
    )
    await sio.emit(ROUND_REVEALED, payload.model_dump(mode="json"))


async def publish_round_finalized(sio: socketio.AsyncServer, result: RoundResult) -> None:
    """`result` 진입 시 1회 발행. 페이로드는 9장 결과 응답과 같은 형태다.

    브로드캐스트라 `is_me`는 전원 False로 내려간다 (`build_round_result`의
    `viewer_uuid=None` 호출 — `room:state`가 1인용 값을 뺀 것과 같은 제약).
    """
    await sio.emit(ROUND_FINALIZED, result.model_dump(mode="json"))


class RoomResetPayload(BaseModel):
    """`idle` 복귀 시 발행 (SPEC 10장).

    FE는 이 이벤트를 받으면 CameraIntro로 돌아가되, 이미 허용된 카메라
    권한은 다시 묻지 않는다 (FE SPEC 5장).
    """

    reason: Literal["auto", "admin"]


async def publish_room_reset(
    sio: socketio.AsyncServer, *, reason: Literal["auto", "admin"]
) -> None:
    await sio.emit(ROOM_RESET, RoomResetPayload(reason=reason).model_dump(mode="json"))
