"""감정 라벨 매핑 (SPEC 7장).

모델 출력 인덱스가 곧 의미다. 이 표는 검증 완료된 것이며 **여기서만** 정의하고
다른 모듈에서 재정의하지 않는다.

- 모델: `ElenaRyumina/face_emotion_recognition` / `FER_static_ResNet50_AffectNet.pt`
- 인덱스 순서는 업스트림 저자의 `app/config.py` `DICT_EMO`와 대조 확인됨
- PRD 5.4의 소문자 라벨 표기(`happy`·`sad` 등)는 실제 모델과 다르다. 따르지 않는다.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

EMOTION_COUNT = 7


class Emotion(BaseModel):
    """라벨 한 줄. 결과 응답에 그대로 실린다 (SPEC 9장)."""

    model_config = ConfigDict(frozen=True)

    idx: int
    label: str  # 엔진 라벨. 모델이 내는 이름 그대로다.
    display: str  # 화면 표시명
    emoji: str
    color: str


EMOTIONS: tuple[Emotion, ...] = (
    Emotion(idx=0, label="Neutral", display="시크", emoji="😐", color="#80EFD6"),
    Emotion(idx=1, label="Happiness", display="기쁨", emoji="😆", color="#FFD72F"),
    Emotion(idx=2, label="Sadness", display="슬픔", emoji="😢", color="#5AC8FF"),
    Emotion(idx=3, label="Surprise", display="놀람", emoji="😲", color="#8F66FF"),
    Emotion(idx=4, label="Fear", display="무서움", emoji="😨", color="#FF3D86"),
    Emotion(idx=5, label="Disgust", display="우웩", emoji="🤢", color="#B8F16A"),
    Emotion(idx=6, label="Anger", display="분노", emoji="😠", color="#FF5A47"),
)


def emotion_at(idx: int) -> Emotion:
    """인덱스로 라벨을 찾는다. 범위를 벗어나면 ValueError."""
    if not 0 <= idx < EMOTION_COUNT:
        raise ValueError(f"emotion index out of range: {idx}")
    return EMOTIONS[idx]
