"""공개 결과 응답 조립 (SPEC 9장·10장).

`GET /api/rounds/{id}/results`와 `round:finalized` 브로드캐스트가 이 모듈을
공유한다. Redis도 모르고 요청도 모른다 — 이미 계산된 순위·제외 목록을
받아 `image_url`(경로 문자열 조립)과 `is_me`(uuid 비교)만 덧붙인다.
"""

from __future__ import annotations

from pydantic import BaseModel

from app.game.emotions import Emotion, emotion_at
from app.game.scoring import ExcludedEntry, RankedEntry


class ResultRankedEntry(BaseModel):
    participant_id: str
    uuid: str
    rank: int
    target_score: float
    probs: list[float]
    image_url: str
    is_me: bool


class RoundResult(BaseModel):
    """SPEC 9장 "결과 응답 형태"."""

    round_id: str
    emotion: Emotion
    result_deadline: int
    server_now: int
    ranked: list[ResultRankedEntry]
    excluded: list[ExcludedEntry]


def _image_url(round_id: str, participant_id: str) -> str:
    return f"/api/rounds/{round_id}/images/{participant_id}"


def build_round_result(
    *,
    round_id: str,
    emotion_idx: int,
    result_deadline: int,
    server_now: int,
    ranked: list[RankedEntry],
    excluded: list[ExcludedEntry],
    viewer_uuid: str | None,
) -> RoundResult:
    """SPEC 9장 결과 응답 형태로 조립한다.

    `viewer_uuid`가 주어지면 그 참가자의 카드에만 `is_me=True`를 붙인다.
    `round:finalized` 브로드캐스트는 수신자마다 다른 값을 실을 수 없으므로
    `viewer_uuid=None`으로 호출해 전원 `is_me=False`로 내려간다 — `room:state`가
    1인용 값을 뺀 것과 같은 제약이다(SPEC 10장). FE는 자신의
    `participant_id`(`GET /api/state`의 `me`에서 얻는다)와 비교해 스스로
    판단한다.
    """
    return RoundResult(
        round_id=round_id,
        emotion=emotion_at(emotion_idx),
        result_deadline=result_deadline,
        server_now=server_now,
        ranked=[
            ResultRankedEntry(
                participant_id=e.participant_id,
                uuid=e.uuid,
                rank=e.rank,
                target_score=e.target_score,
                probs=e.probs,
                image_url=_image_url(round_id, e.participant_id),
                is_me=(e.uuid == viewer_uuid),
            )
            for e in ranked
        ],
        excluded=excluded,
    )
