"""공통 의존성.

Redis 클라이언트는 프로세스당 하나를 만들어 app.state에 둔다. 요청마다
연결을 만들지 않는다.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from redis.asyncio import Redis


def create_redis(url: str) -> Redis:
    """지연 연결 클라이언트를 만든다.

    `from_url`은 첫 명령 전까지 접속하지 않는다. startup에서 접속을 강제하면
    Redis 없이는 단위 테스트도 못 돌리게 되므로 여기서 ping하지 않는다.

    응답은 str로 디코드한다 — 이미지 바이트는 별도 클라이언트로 다룬다.
    """
    return Redis.from_url(url, decode_responses=True)


def create_redis_bytes(url: str) -> Redis:
    """이미지 바이트 전용 클라이언트.

    기본 클라이언트는 decode_responses=True라 JPEG를 넣고 빼면 깨진다.
    """
    return Redis.from_url(url, decode_responses=False)


def get_redis_bytes(request: Request) -> Redis:
    return request.app.state.redis_bytes


def get_redis(request: Request) -> Redis:
    """FastAPI 의존성. lifespan이 올려둔 클라이언트를 그대로 넘긴다."""
    return request.app.state.redis


def get_uuid(request: Request) -> str:
    """미들웨어가 확인·발급한 쿠키 UUID."""
    return request.state.uuid


# 라우터에서 쓰는 의존성 별칭. `x: RedisDep`처럼 애노테이션으로 받는다.
RedisDep = Annotated[Redis, Depends(get_redis)]
UuidDep = Annotated[str, Depends(get_uuid)]
RedisBytesDep = Annotated[Redis, Depends(get_redis_bytes)]
