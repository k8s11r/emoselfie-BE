"""HTTP 응답 모델 (SPEC 9장).

경계를 넘는 데이터는 전부 여기 모델을 거친다. dict를 그대로 흘리지 않는다.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.game.emotions import Emotion
from app.game.state import Phase


class MeState(BaseModel):
    """쿠키 주인의 개인 상태.

    소켓 `room:state`는 방 전체 브로드캐스트라 1인용 값을 실을 수 없다.
    그래서 개인 상태는 이 응답으로만 내려간다 (SPEC 10장).
    """

    uuid: str
    participant_id: str | None
    joined: bool
    is_first_joiner: bool  # "지금 시작" 버튼 노출 조건 (C-3)
    submitted: bool


class RoomStateResponse(BaseModel):
    """`GET /api/state`와 `POST /api/join`(200)의 공통 응답."""

    phase: Phase
    participant_count: int
    capacity: int
    round_id: str | None
    collect_deadline: int | None
    submit_deadline: int | None
    result_deadline: int | None
    emotion: Emotion | None  # playing 진입 이후에만 채운다
    server_now: int
    me: MeState


class ErrorResponse(BaseModel):
    code: str
    message: str
