"""FastAPI 앱과 라이프사이클.

Socket.IO 마운트와 마감 감시 루프는 이후 태스크에서 이 lifespan에 붙는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health, room, session
from app.api.errors import GameError, game_error_handler
from app.config import get_settings
from app.deps import create_redis


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 모델은 프로세스당 1회 startup에서 로드한다 (BE 가이드 18장).
    # 로드가 붙기 전까지 readyz는 503을 유지한다.
    settings = get_settings()
    app.state.settings = settings
    app.state.model_ready = False

    # 지연 연결이라 여기서 Redis에 접속하지 않는다.
    app.state.redis = create_redis(settings.redis_url)
    try:
        yield
    finally:
        await app.state.redis.aclose()


app = FastAPI(title="emoselfie-BE", lifespan=lifespan)
app.add_middleware(session.UuidCookieMiddleware)
app.include_router(health.router)
app.include_router(session.router)
app.include_router(room.router)
app.add_exception_handler(GameError, game_error_handler)
