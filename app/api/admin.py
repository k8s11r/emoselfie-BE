"""관리자 강제 리셋 (SPEC 9장).

결과 확정 20초 후 자동 리셋과 별개로, 언제든 방을 강제로 되돌리는 안전
밸브다. 정상 흐름의 predicate(`should_reset`)를 거치지 않고 무조건 실행한다.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Request, Response

from app.api.errors import GameError
from app.deps import RedisDep
from app.game.scheduler import reset_room
from app.realtime import events
from app.realtime.server import sio
from app.store.room import read_snapshot

router = APIRouter(prefix="/api")


@router.post("/admin/reset", status_code=204)
async def admin_reset(
    request: Request,
    redis: RedisDep,
    x_admin_token: Annotated[str, Header(alias="X-Admin-Token")] = "",
) -> Response:
    settings = request.app.state.settings
    if x_admin_token != settings.admin_token:
        raise GameError(401, "UNAUTHORIZED", "invalid admin token")

    snapshot = await read_snapshot(redis)
    await reset_room(redis, snapshot.round_id)
    await events.publish_room_reset(sio, reason="admin")
    await events.publish_room_state(sio, redis, settings.room_capacity)

    return Response(status_code=204)
