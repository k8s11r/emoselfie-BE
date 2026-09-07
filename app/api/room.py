"""입장·즉시 시작 (SPEC 9장)."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from app.api.errors import GameError
from app.api.schemas import RoomStateResponse
from app.api.session import build_room_state
from app.clock import now_ms
from app.deps import RedisDep, UuidDep
from app.game import scheduler
from app.game.state import Phase
from app.realtime.server import broadcast_room_state
from app.store import keys
from app.store.room import acquire_slot, read_snapshot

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
        collect_extend_ms=settings.collect_extend_sec * 1000,
        collect_max_ms=settings.collect_max_sec * 1000,
    )

    if not result.ok:
        status, message = _REFUSALS[result.code]
        raise GameError(status, result.code, message)

    # 참가자 수와 접수 마감이 바뀌었으니 전원에게 알린다.
    await broadcast_room_state()

    # 정원이 찼다면 1초 주기를 기다리지 않고 즉시 판정한다. 스케줄러와 같은
    # 락·재확인을 거치므로 전이는 여전히 1회다.
    await scheduler.tick(redis, settings)

    return await build_room_state(redis, uuid, settings.room_capacity)


@router.post("/start", status_code=204)
async def start(request: Request, uuid: UuidDep, redis: RedisDep) -> Response:
    """접수 창을 즉시 끝낸다. 첫 입장자만 호출할 수 있다 (C-3).

    여기서 phase를 직접 바꾸지 않고 마감 시각만 당긴다. 전이는 `lock:transition`을
    잡은 Pod가 마감 감시 루프에서 1회만 수행해야 하므로(SPEC 6장), 전이 경로를
    하나로 유지한다.
    """
    snapshot = await read_snapshot(redis)

    if snapshot.phase != Phase.COLLECTING:
        raise GameError(409, "WRONG_PHASE", "collect window is not open")

    first = snapshot.first_joiner()
    if first is None or first.uuid != uuid:
        raise GameError(403, "NOT_FIRST_JOINER", "only the first joiner can start")

    await redis.hset(keys.room_state(), "collect_deadline", now_ms())
    await broadcast_room_state()
    await scheduler.tick(redis, request.app.state.settings)

    return Response(status_code=204)
