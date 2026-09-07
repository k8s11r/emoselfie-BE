"""입장·즉시 시작 (SPEC 9장)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.api.errors import GameError
from app.api.schemas import RoomStateResponse
from app.api.session import build_room_state
from app.deps import RedisDep, UuidDep
from app.realtime.server import broadcast_room_state
from app.store.room import acquire_slot

router = APIRouter(prefix="/api")

_REFUSALS = {
    "ROOM_FULL": (409, "room is full"),
    "GAME_IN_PROGRESS": (409, "round already started"),
}


@router.post("/join", response_model=RoomStateResponse)
async def join(request: Request, uuid: UuidDep, redis: RedisDep) -> RoomStateResponse:
    """카메라 권한 허용 후 호출한다. 슬롯을 원자적으로 점유한다 (B-1).

    성공하면 `/api/state`와 같은 본문을 돌려준다. 클라이언트가 입장 직후
    곧바로 화면을 정하려면 phase와 내 참가 여부가 함께 필요하기 때문이다.
    """
    settings = request.app.state.settings

    result = await acquire_slot(
        redis,
        uuid=uuid,
        capacity=settings.room_capacity,
        collect_window_ms=settings.collect_window_sec * 1000,
    )

    if not result.ok:
        status, message = _REFUSALS[result.code]
        raise GameError(status, result.code, message)

    # 참가자 수와 접수 마감이 바뀌었으니 전원에게 알린다.
    await broadcast_room_state()

    return await build_room_state(redis, uuid, settings.room_capacity)
