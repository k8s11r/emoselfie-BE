"""Socket.IO 서버 (SPEC 10장).

`AsyncRedisManager`로 Pod 간 pub/sub을 붙인다. 이게 없으면 8001에서 일어난
상태 변화가 8002에 붙은 클라이언트에게 가지 않는다.

인증은 핸드셰이크의 쿠키로 한다. **클라이언트 이벤트 핸들러를 두지 않는다** —
서버에서 클라이언트로만 흐른다. 제출·시작은 HTTP다.
"""

from __future__ import annotations

from http.cookies import SimpleCookie
from typing import Any

import socketio

from app.api.session import COOKIE_NAME
from app.config import get_settings
from app.realtime.events import publish_room_state

# 단일 오리진이라 CORS를 열지 않는다 (DECISIONS L-2).
sio = socketio.AsyncServer(
    async_mode="asgi",
    client_manager=socketio.AsyncRedisManager(get_settings().redis_url),
    cors_allowed_origins=[],
)

# FastAPI가 /socket.io로 마운트하므로 하위 경로는 비워 둔다.
asgi_app = socketio.ASGIApp(sio, socketio_path="")

# lifespan이 넘겨주는 앱 상태(redis·settings). 소켓 핸들러는 요청 객체가 없어
# 의존성 주입을 쓸 수 없으므로 모듈에 붙여 둔다.
_state: Any = None


def bind_app_state(state: Any) -> None:
    global _state
    _state = state


def rebind_manager(redis_url: str) -> None:
    """Redis 매니저를 지금 도는 이벤트 루프에 다시 묶는다.

    AsyncRedisManager는 생성 시점에 Redis 연결을 만들고 첫 I/O에서 그때의
    이벤트 루프에 묶인다. 프로세스 하나에 루프가 하나면 문제가 없지만,
    루프가 갈리면(reload, 임베디드 실행, 테스트) 이전 루프에 묶인 연결로
    publish하다 "Event loop is closed"로 깨진다. _publish의 자체 재시도는
    RedisError만 잡아 이 경우를 구제하지 못한다.

    lifespan에서 한 번 호출해 현재 루프 기준으로 새로 만든다.
    """
    manager = socketio.AsyncRedisManager(redis_url)
    manager.set_server(sio)
    sio.manager = manager
    # 다음 연결에서 리스너 태스크를 이 루프에 새로 띄우게 한다.
    sio.manager_initialized = False


def uuid_from_environ(environ: dict) -> str | None:
    """핸드셰이크 쿠키에서 uuid를 꺼낸다."""
    raw = environ.get("HTTP_COOKIE")
    if not raw:
        return None
    cookie = SimpleCookie()
    cookie.load(raw)
    morsel = cookie.get(COOKIE_NAME)
    return morsel.value if morsel else None


@sio.event
async def connect(sid: str, environ: dict) -> None:
    """연결 직후 현재 상태를 이 소켓에만 1회 보낸다.

    새로고침 직후 클라이언트가 곧바로 화면을 정할 수 있어야 한다.
    """
    await sio.save_session(sid, {"uuid": uuid_from_environ(environ)})
    if _state is not None:
        await publish_room_state(sio, _state.redis, _state.settings.room_capacity, to=sid)


async def broadcast_room_state() -> None:
    """방 상태가 바뀐 뒤 전원에게 알린다."""
    if _state is not None:
        await publish_room_state(sio, _state.redis, _state.settings.room_capacity)
