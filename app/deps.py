"""공통 의존성.

Redis 클라이언트는 프로세스당 하나를 만들어 app.state에 둔다. 요청마다
연결을 만들지 않는다.
"""

from __future__ import annotations

from fastapi import Request
from redis.asyncio import Redis


def create_redis(url: str) -> Redis:
    """지연 연결 클라이언트를 만든다.

    `from_url`은 첫 명령 전까지 접속하지 않는다. startup에서 접속을 강제하면
    Redis 없이는 단위 테스트도 못 돌리게 되므로 여기서 ping하지 않는다.

    응답은 str로 디코드한다 — 이미지 바이트는 별도 클라이언트로 다룬다.
    """
    return Redis.from_url(url, decode_responses=True)


def get_redis(request: Request) -> Redis:
    """FastAPI 의존성. lifespan이 올려둔 클라이언트를 그대로 넘긴다."""
    return request.app.state.redis
