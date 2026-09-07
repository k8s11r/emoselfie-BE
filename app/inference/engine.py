"""추론 경계 (SPEC 8장).

게임 로직이 보는 유일한 면이다. 여기 아래로 PyTorch·MediaPipe가 있지만,
게임 코드는 그것을 알지 않는다. 덕분에 테스트는 고정 확률을 내는 fake로
전부 돌아간다.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, field_validator

from app.game.emotions import EMOTION_COUNT

PredictionStatus = Literal["ok", "no_face", "failed"]


class Prediction(BaseModel):
    """한 장의 추론 결과.

    `no_face`는 얼굴을 못 찾은 것이고 `failed`는 추론이 실패·타임아웃한 것이다.
    둘을 구분해야 사용자에게 다르게 안내할 수 있다 (BE 가이드 30장).
    """

    status: PredictionStatus
    probs: list[float] | None = None

    @field_validator("probs")
    @classmethod
    def _seven_or_none(cls, value: list[float] | None) -> list[float] | None:
        if value is not None and len(value) != EMOTION_COUNT:
            raise ValueError(f"probs는 길이 {EMOTION_COUNT}이어야 한다")
        return value


@runtime_checkable
class EmotionEngine(Protocol):
    async def predict(self, image_bytes: bytes) -> Prediction: ...


class FakeEngine:
    """테스트용. 고정 확률·no_face·failed를 낸다.

    실제 엔진은 모델 로드에 수백 ms가 걸리고 결과가 사진에 의존한다. 게임
    규칙 테스트는 그것과 무관해야 하므로 여기서 결과를 고정한다.
    """

    def __init__(
        self,
        *,
        probs: list[float] | None = None,
        status: PredictionStatus = "ok",
        script: list[Prediction] | None = None,
    ) -> None:
        self._script = script
        self._calls = 0
        if script is None:
            fallback = [1 / EMOTION_COUNT] * EMOTION_COUNT
            self._fixed = Prediction(
                status=status,
                probs=(probs if probs is not None else fallback) if status == "ok" else None,
            )

    def close(self) -> None:
        """네이티브 자원이 없다. 실제 엔진과 같은 lifespan 호출을 받되 아무 일도 하지 않는다."""

    async def predict(self, image_bytes: bytes) -> Prediction:
        if self._script:
            result = self._script[self._calls % len(self._script)]
            self._calls += 1
            return result
        return self._fixed
