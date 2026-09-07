"""FastAPI 앱과 라이프사이클.

Socket.IO 마운트와 마감 감시 루프는 이후 태스크에서 이 lifespan에 붙는다.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health
from app.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 모델은 프로세스당 1회 startup에서 로드한다 (BE 가이드 18장).
    # 로드가 붙기 전까지 readyz는 503을 유지한다.
    app.state.model_ready = False
    app.state.settings = get_settings()
    yield


app = FastAPI(title="emoselfie-BE", lifespan=lifespan)
app.include_router(health.router)
