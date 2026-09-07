"""쿠키 발급과 상태 조회 (SPEC 9장).

로그인을 두지 않고 서버가 UUID v4를 발급해 쿠키로 식별한다 (DECISIONS G-1).
쿠키가 HttpOnly라 클라이언트가 읽을 수 없으므로 응답 본문에 uuid를 함께 내린다.
"""

from __future__ import annotations

import uuid as uuid_mod

from fastapi import APIRouter, Request, Response
from redis.asyncio import Redis
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from app.api.schemas import MeState, RoomStateResponse
from app.clock import now_ms
from app.config import Settings
from app.deps import RedisDep, UuidDep
from app.game.emotions import emotion_at
from app.game.state import EMOTION_REVEALED_PHASES
from app.store import room

COOKIE_NAME = "emoselfie_uid"
COOKIE_MAX_AGE_SEC = 365 * 24 * 60 * 60  # 1년

router = APIRouter(prefix="/api")


class UuidCookieMiddleware(BaseHTTPMiddleware):
    """모든 요청에서 쿠키를 확인하고, 없으면 UUID v4를 발급한다.

    발급한 값은 `request.state.uuid`로 넘겨 이번 요청에서 곧바로 쓸 수 있게 한다.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        existing = request.cookies.get(COOKIE_NAME)
        issued = existing or str(uuid_mod.uuid4())
        request.state.uuid = issued

        response = await call_next(request)

        if existing != issued:
            settings: Settings = request.app.state.settings
            response.set_cookie(
                COOKIE_NAME,
                issued,
                max_age=COOKIE_MAX_AGE_SEC,
                httponly=True,
                samesite="lax",
                # 로컬 http에서 Secure를 붙이면 식별이 통째로 깨진다 (G-2).
                secure=settings.cookie_secure,
            )
        return response


async def build_room_state(redis: Redis, uuid: str, capacity: int) -> RoomStateResponse:
    """SPEC 9장 "방 상태 응답 형태"를 조립한다.

    `/api/join`도 같은 본문을 돌려주므로 여기 한 곳에서만 만든다.
    """
    snapshot = await room.read_snapshot(redis)
    mine = snapshot.find(uuid)
    first = snapshot.first_joiner()

    # 주제는 playing 진입 이후에만 공개한다.
    emotion = (
        emotion_at(snapshot.emotion_idx)
        if snapshot.phase in EMOTION_REVEALED_PHASES and snapshot.emotion_idx is not None
        else None
    )

    return RoomStateResponse(
        phase=snapshot.phase,
        participant_count=snapshot.participant_count,
        capacity=capacity,
        round_id=snapshot.round_id,
        collect_deadline=snapshot.collect_deadline,
        submit_deadline=snapshot.submit_deadline,
        result_deadline=snapshot.result_deadline,
        emotion=emotion,
        server_now=now_ms(),
        me=MeState(
            uuid=uuid,
            participant_id=mine.participant_id if mine else None,
            joined=mine is not None,
            is_first_joiner=mine is not None and first is not None and first.uuid == uuid,
            submitted=await room.has_submitted(redis, snapshot.round_id, uuid),
        ),
    )


@router.get("/state", response_model=RoomStateResponse)
async def get_state(
    request: Request,
    uuid: UuidDep,
    redis: RedisDep,
) -> RoomStateResponse:
    """현재 방 상태 + 내 참가 여부. 새로고침 복원용이다."""
    return await build_room_state(redis, uuid, request.app.state.settings.room_capacity)
