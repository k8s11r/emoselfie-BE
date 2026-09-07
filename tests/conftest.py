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

# 앱도 같은 테스트 DB를 보게 한다. 픽스처의 클라이언트를 app.state에 끼워넣으면
# TestClient가 자기 이벤트 루프에서 그 클라이언트를 쓰다가 "attached to a
# different loop"로 깨진다. 앱은 자기 루프에서 자기 클라이언트를 만들게 두고,
# 가리키는 DB만 맞춘다. (환경변수가 .env보다 우선한다)
os.environ["REDIS_URL"] = TEST_REDIS_URL

# 게임 규칙 테스트는 FakeEngine으로 돈다. 매번 94MB 모델을 올릴 이유가 없다.
os.environ.setdefault("SKIP_MODEL_LOAD", "true")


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


@pytest_asyncio.fixture
async def redis_bytes(redis: Redis) -> AsyncIterator[Redis]:
    """이미지 바이트 조회용. `redis`와 같은 DB를 가리키되 디코드하지 않는다.

    `redis`에 의존해 DB flush 순서를 보장한다 — 이중으로 비우지 않는다. 앱의
    `app.state.redis_bytes`를 테스트 코루틴에서 직접 쓰면 안 된다 — 그건
    TestClient의 포털 스레드 루프에 묶여 있어 "attached to a different loop"로
    깨진다(T4에서 겪은 것과 같은 문제).
    """
    client = Redis.from_url(TEST_REDIS_URL, decode_responses=False)
    try:
        yield client
    finally:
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
