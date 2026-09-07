"""순위·정렬 규칙 (SPEC 11장).

이 모듈은 순수 함수만 둔다. Redis도 추론 엔진도 알지 않는다.

`image_url`과 `is_me`는 여기서 만들지 않는다. 각각 `round_id`와 요청자의
uuid를 알아야 하는 값이라 결과 응답을 조립하는 쪽(9장 API)의 몫이다.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel


class SubmissionStatus(str, Enum):
    # 업로드는 됐지만 아직 채점 전. 결과 응답에는 나타나지 않는다.
    PENDING = "pending"
    OK = "ok"
    NO_FACE = "no_face"
    FAILED = "failed"
    MISSED = "missed"  # 마감까지 제출하지 않음


class Submission(BaseModel):
    participant_id: str
    uuid: str
    submitted_at: int  # epoch ms, 서버 수신 시각
    status: SubmissionStatus
    probs: list[float] | None


class RankedEntry(BaseModel):
    participant_id: str
    uuid: str
    rank: int
    target_score: float
    probs: list[float]


class ExcludedEntry(BaseModel):
    participant_id: str
    uuid: str
    status: SubmissionStatus


class RankedResult(BaseModel):
    ranked: list[RankedEntry]
    excluded: list[ExcludedEntry]


def target_score(probability: float) -> float:
    """주제 감정 확률을 표시 점수로 바꾼다: ×100, 소수 첫째 자리."""
    return round(probability * 100, 1)


def rank_submissions(subs: list[Submission], emotion_idx: int) -> RankedResult:
    """표시 점수 내림차순, 동점은 선제출 우선 (SPEC 11장).

    정렬 키는 원시 확률이 아니라 반올림된 `target_score`다. 화면에 48.8로
    똑같이 보이는 두 사람의 순서를 "먼저 낸 쪽이 위"로 설명할 수 있어야 한다.
    원시 확률로 정렬하면 눈에 보이지 않는 0.0003 차이가 순위를 뒤집는다.

    `ok`가 아니거나 확률이 없는 제출은 순위에서 빼고 `excluded`로 분리한다.
    순위 포인트(100/70/50/30)는 부여하지 않는다 — 1라운드라 누적이 없다.
    """
    scored: list[tuple[Submission, float]] = []
    excluded: list[ExcludedEntry] = []

    for s in subs:
        if s.status == SubmissionStatus.OK and s.probs:
            scored.append((s, target_score(s.probs[emotion_idx])))
        else:
            # status가 ok인데 probs가 없으면 순위에 넣을 수 없다. failed로 본다.
            status = s.status if s.status != SubmissionStatus.OK else SubmissionStatus.FAILED
            excluded.append(
                ExcludedEntry(participant_id=s.participant_id, uuid=s.uuid, status=status)
            )

    scored.sort(key=lambda pair: (-pair[1], pair[0].submitted_at))

    ranked = [
        RankedEntry(
            participant_id=s.participant_id,
            uuid=s.uuid,
            rank=position,
            target_score=score,
            probs=s.probs or [],
        )
        for position, (s, score) in enumerate(scored, start=1)
    ]

    # 제외 목록에는 정렬 근거가 없다. 출력이 흔들리지 않게 participant_id로 고정한다.
    excluded.sort(key=lambda e: e.participant_id)

    return RankedResult(ranked=ranked, excluded=excluded)
