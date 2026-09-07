"""게임 상태 머신 (SPEC 5장).

전이 규칙 자체는 T7·T8에서 붙는다. 여기서는 단계 이름과, 각 단계에서 어떤
값이 의미를 갖는지만 정의한다.
"""

from __future__ import annotations

from enum import Enum


class Phase(str, Enum):
    IDLE = "idle"  # 참가자 0명, 접수 전
    COLLECTING = "collecting"  # 접수 창 열림
    PLAYING = "playing"  # 주제 공개 + 촬영·제출
    SCORING = "scoring"  # 채점 진행
    RESULT = "result"  # 결과 공개


# 주제 감정이 공개된 이후의 단계. 그 전에는 emotion을 내려주지 않는다 —
# collecting에서 노출하면 주제가 미리 새어나간다.
EMOTION_REVEALED_PHASES = frozenset({Phase.PLAYING, Phase.SCORING, Phase.RESULT})


def initial_collect_deadline(*, now: int, window_ms: int) -> int:
    """첫 입장이 접수 창을 연다 (C-1)."""
    return now + window_ms


def extend_collect_deadline(
    *, collect_deadline: int, first_join_at: int, extend_ms: int, max_ms: int
) -> int:
    """사람이 들어올 때마다 접수 창을 연장한다 (C-1).

    기준은 `now`가 아니라 **현재 마감 시각**이다. `now + extend`로 잡으면
    입장할수록 창이 짧아져 연장이 아니라 단축이 된다 — 빠르게 3명이 들어오면
    4번째 사람이 들어올 틈이 사라진다.

    상한은 첫 입장 시각 기준이라, 늦게 들어온 사람이 창을 무한히 늘리지 못한다.
    """
    return min(collect_deadline + extend_ms, first_join_at + max_ms)
