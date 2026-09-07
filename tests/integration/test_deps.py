"""Redis 클라이언트 수명주기."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.deps import create_redis
from app.main import app

pytestmark = pytest.mark.integration


async def test_create_redis_returns_a_working_client() -> None:
    client = create_redis("redis://localhost:6379/15")
    try:
        assert await client.ping() is True
    finally:
        await client.aclose()


async def test_client_decodes_responses_to_str() -> None:
    # 키·값을 bytes로 받으면 호출부마다 decode가 흩어진다.
    client = create_redis("redis://localhost:6379/15")
    try:
        await client.set("emoselfie:probe", "값", ex=5)
        assert await client.get("emoselfie:probe") == "값"
    finally:
        await client.delete("emoselfie:probe")
        await client.aclose()


def test_lifespan_puts_a_redis_client_on_app_state() -> None:
    with TestClient(app):
        assert app.state.redis is not None


def test_app_starts_without_touching_redis() -> None:
    # 클라이언트는 지연 연결이어야 한다. startup에서 접속하면 Redis 없이는
    # 단위 테스트조차 못 돌린다.
    with TestClient(app) as c:
        assert c.get("/healthz").status_code == 200
