"""FastAPI 앱과 라이프사이클.

Socket.IO는 /socket.io에 마운트하고, 마감 감시 루프를 백그라운드로 띄운다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health, room, session, submission
from app.api.errors import GameError, game_error_handler
from app.config import get_settings
from app.deps import create_redis, create_redis_bytes
from app.game import scheduler
from app.realtime.server import asgi_app as socketio_asgi
from app.realtime.server import bind_app_state, rebind_manager


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 모델은 프로세스당 1회 startup에서 로드한다 (BE 가이드 18장).
    # 로드가 붙기 전까지 readyz는 503을 유지한다.
    settings = get_settings()
    app.state.settings = settings
    app.state.model_ready = False

    # 지연 연결이라 여기서 Redis에 접속하지 않는다.
    app.state.redis = create_redis(settings.redis_url)
    app.state.redis_bytes = create_redis_bytes(settings.redis_url)

    # 소켓 핸들러는 요청 객체가 없어 의존성 주입을 못 쓴다.
    bind_app_state(app.state)
    rebind_manager(settings.redis_url)

    # 각 Pod가 1초 주기로 마감을 감시한다. 실제 전이는 분산 락으로 1회만.
    watcher = scheduler.start(app.state.redis, settings)

    try:
        yield
    finally:
        await scheduler.stop(watcher)
        await app.state.redis.aclose()
        await app.state.redis_bytes.aclose()


app = FastAPI(title="emoselfie-BE", lifespan=lifespan)
app.add_middleware(session.UuidCookieMiddleware)
app.include_router(health.router)
app.include_router(session.router)
app.include_router(room.router)
app.include_router(submission.router)
app.add_exception_handler(GameError, game_error_handler)
app.mount("/socket.io", socketio_asgi)
