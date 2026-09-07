"""분산 락 (SPEC 6장 원자성 규칙).

상태 전이는 `lock:transition`을 잡은 Pod만 수행한다. 여러 Pod가 동시에
마감을 감지해도 전이가 1회만 일어나게 하는 장치라, 상호배제와 소유권이
둘 다 성립해야 한다.
"""

from __future__ import annotations

import asyncio

import pytest
from redis.asyncio import Redis

from app.store import keys
from app.store.lock import acquire, release, try_lock
from tests.conftest import assert_all_keys_have_ttl

pytestmark = pytest.mark.integration


async def test_second_acquire_fails_while_held(redis: Redis) -> None:
    first = await acquire(redis, "transition")
    second = await acquire(redis, "transition")

    assert first is not None
    assert second is None


async def test_lock_is_reacquirable_after_release(redis: Redis) -> None:
    token = await acquire(redis, "transition")
    assert token is not None
    assert await release(redis, "transition", token) is True

    assert await acquire(redis, "transition") is not None


async def test_release_with_wrong_token_does_not_free_the_lock(redis: Redis) -> None:
    # 만료 후 다른 Pod가 잡은 락을, 먼저 잡았던 Pod가 지워버리면 안 된다.
    owner_token = await acquire(redis, "transition")
    assert owner_token is not None

    assert await release(redis, "transition", "someone-elses-token") is False
    assert await acquire(redis, "transition") is None  # 여전히 잠겨 있다


async def test_lock_key_has_a_ttl(redis: Redis) -> None:
    # TTL이 없으면 락을 쥔 Pod가 죽었을 때 방이 영구히 잠긴다.
    await acquire(redis, "transition")

    assert await redis.pttl(keys.lock("transition")) > 0
    await assert_all_keys_have_ttl(redis)


async def test_lock_expires_on_its_own(redis: Redis) -> None:
    await acquire(redis, "transition", ttl_ms=100)
    await asyncio.sleep(0.25)

    assert await acquire(redis, "transition") is not None


async def test_only_one_of_many_concurrent_acquires_wins(redis: Redis) -> None:
    results = await asyncio.gather(*(acquire(redis, "transition") for _ in range(20)))

    assert sum(1 for r in results if r is not None) == 1


async def test_try_lock_yields_true_to_the_winner_and_false_to_others(redis: Redis) -> None:
    async with try_lock(redis, "transition") as got:
        assert got is True
        async with try_lock(redis, "transition") as also_got:
            assert also_got is False

    # 블록을 벗어나면 풀린다
    async with try_lock(redis, "transition") as got_again:
        assert got_again is True


async def test_try_lock_releases_even_when_the_body_raises(redis: Redis) -> None:
    with pytest.raises(RuntimeError):
        async with try_lock(redis, "transition") as got:
            assert got is True
            raise RuntimeError("전이 중 실패")

    async with try_lock(redis, "transition") as got_again:
        assert got_again is True
