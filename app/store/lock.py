"""Redis 분산 락 (SPEC 6장).

상태 전이는 `lock:transition`을 잡은 Pod만 수행한다. **락 획득 실패는 정상
흐름이며 조용히 넘어간다** — 다른 Pod가 이미 전이를 처리했다는 뜻이다.

해제는 소유 토큰을 비교한 뒤에만 이루어진다. 단순 DEL을 쓰면, 락이 만료된
뒤 다른 Pod가 새로 잡은 락을 먼저 잡았던 Pod가 지워버릴 수 있다.
"""

from __future__ import annotations

import uuid as uuid_mod
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from redis.asyncio import Redis

from app.store.keys import LOCK_TTL_MS
from app.store.keys import lock as lock_key

# 토큰이 일치할 때만 지운다. 비교와 삭제 사이에 만료가 끼어들 수 없도록 Lua로 묶는다.
_RELEASE_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def acquire(redis: Redis, name: str, ttl_ms: int = LOCK_TTL_MS) -> str | None:
    """락을 잡으면 소유 토큰을, 이미 잡혀 있으면 None을 돌려준다."""
    token = uuid_mod.uuid4().hex
    got = await redis.set(lock_key(name), token, nx=True, px=ttl_ms)
    return token if got else None


async def release(redis: Redis, name: str, token: str) -> bool:
    """자기가 잡은 락만 푼다. 토큰이 다르면 아무것도 하지 않고 False."""
    freed = await redis.eval(_RELEASE_LUA, 1, lock_key(name), token)
    return bool(freed)


@asynccontextmanager
async def try_lock(redis: Redis, name: str, ttl_ms: int = LOCK_TTL_MS) -> AsyncIterator[bool]:
    """락을 시도하고 성공 여부를 넘긴다. 블록을 벗어나면 자기 락만 푼다.

    실패(False)는 에러가 아니다. 호출부는 조용히 넘어가면 된다.
    """
    token = await acquire(redis, name, ttl_ms=ttl_ms)
    try:
        yield token is not None
    finally:
        if token is not None:
            await release(redis, name, token)
