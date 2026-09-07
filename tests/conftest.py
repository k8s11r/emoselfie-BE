"""통합 테스트 공용 픽스처.

테스트는 **전용 DB 15**를 쓴다. 애플리케이션 기본값이 DB 0이므로 개발 중인
방 상태를 테스트가 날려버리지 않는다.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from redis.asyncio import Redis

from app.store import keys

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


@pytest_asyncio.fixture
async def redis() -> AsyncIterator[Redis]:
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip(
            "Redis가 없다: docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine"
        )
    await client.flushdb()
    try:
        yield client
    finally:
        await client.flushdb()
        await client.aclose()


async def assert_all_keys_have_ttl(client: Redis) -> None:
    """SPEC 6장: 모든 키에 TTL을 둔다.

    서버가 죽어도 방이 영구히 잠기지 않아야 하므로, TTL 없는 키가 하나라도
    남으면 실패로 본다. 이후 태스크들이 재사용한다.
    """
    forever: list[str] = []
    async for key in client.scan_iter(match=f"{keys.PREFIX}*"):
        if await client.ttl(key) < 0:
            forever.append(key)
    assert not forever, f"TTL 없는 키: {forever}"
