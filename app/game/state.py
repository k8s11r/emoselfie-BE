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
