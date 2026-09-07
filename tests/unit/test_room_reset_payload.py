"""`room:reset` 페이로드 형태 (SPEC 10장).

실제 소켓 연결 없이 데이터 계약만 확인한다. 실제 전이(자동·관리자)는
`tests/integration/test_reset.py`가 HTTP 폴링으로 검증한다 — TestClient는
가짜 호스트라 실 소켓 클라이언트가 붙을 수 없다.
"""

from __future__ import annotations

from app.realtime.events import RoomResetPayload


def test_auto_reason_shape() -> None:
    assert RoomResetPayload(reason="auto").model_dump(mode="json") == {"reason": "auto"}


def test_admin_reason_shape() -> None:
    assert RoomResetPayload(reason="admin").model_dump(mode="json") == {"reason": "admin"}
