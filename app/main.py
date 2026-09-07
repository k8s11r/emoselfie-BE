"""FastAPI 앱과 라이프사이클.

Socket.IO는 /socket.io에 마운트하고, 마감 감시 루프를 백그라운드로 띄운다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, health, result, room, session, submission
from app.api.errors import GameError, game_error_handler
from app.config import get_settings
from app.deps import create_redis, create_redis_bytes
from app.game import scheduler
from app.inference.engine import EmotionEngine
from app.realtime.server import asgi_app as socketio_asgi
from app.realtime.server import bind_app_state, rebind_manager


def _load_engine(settings) -> EmotionEngine | None:
    """모델을 로드한다. 실패하면 readyz가 503으로 남아 트래픽을 받지 않는다.

    SKIP_MODEL_LOAD=true면 건너뛴다 — 게임 규칙 테스트는 FakeEngine으로 돌고
    매번 94MB 모델을 올릴 이유가 없다.
    """
    if settings.skip_model_load:
        return None

    # torch·mediapipe 임포트를 여기로 미룬다. 모델을 안 쓰는 경로에서 수 초를
    # 낭비하지 않기 위해서다.
    from app.inference.torch_engine import TorchEmotionEngine

    engine = TorchEmotionEngine(
        model_path=settings.emotion_model_path,
        detector_path=settings.face_detector_path,
        cache_dir=settings.model_cache_dir,
    )
    engine.load()
    return engine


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

    # 모델은 프로세스당 1회 startup에서 로드한다 (BE 가이드 18장).
    app.state.engine = _load_engine(settings)
    app.state.model_ready = app.state.engine is not None

    # 각 Pod가 1초 주기로 마감을 감시한다. 실제 전이는 분산 락으로 1회만.
    watcher = scheduler.start(app.state)

    try:
        yield
    finally:
        await scheduler.stop(watcher)
        # EmotionEngine 프로토콜은 close()를 요구하지 않는다 — FakeEngine 같은
        # 테스트 더블은 네이티브 자원이 없어 가질 필요가 없다. 실제 엔진만 닫는다.
        close = getattr(app.state.engine, "close", None)
        if close is not None:
            close()
        await app.state.redis.aclose()
        await app.state.redis_bytes.aclose()


app = FastAPI(title="emoselfie-BE", lifespan=lifespan)
app.add_middleware(session.UuidCookieMiddleware)
app.include_router(health.router)
app.include_router(session.router)
app.include_router(room.router)
app.include_router(submission.router)
app.include_router(result.router)
app.include_router(admin.router)
app.add_exception_handler(GameError, game_error_handler)
app.mount("/socket.io", socketio_asgi)
