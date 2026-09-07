"""오류 응답 (SPEC 9장).

모든 오류는 `{"code": "...", "message": "..."}` 형태다. FastAPI 기본
HTTPException은 `{"detail": ...}`을 내므로 전용 예외와 핸들러를 둔다.

예외 메시지에 이미지·바이트·경로를 넣지 않는다 (SPEC 12장).
"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse


class GameError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


async def game_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, GameError)
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.code, "message": exc.message},
    )


ROOM_FULL = GameError(409, "ROOM_FULL", "room is full")
GAME_IN_PROGRESS = GameError(409, "GAME_IN_PROGRESS", "round already started")
