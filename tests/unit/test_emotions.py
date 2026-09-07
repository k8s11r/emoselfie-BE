"""SPEC 7장의 라벨 매핑은 검증 완료된 표다. 회귀하면 게임의 의미가 바뀐다."""

from __future__ import annotations

from app.game.emotions import EMOTIONS, Emotion, emotion_at

# SPEC 7장 표를 그대로 옮긴 것. 구현을 참조하지 않고 문서에서 직접 베낀다.
SPEC_TABLE = [
    (0, "Neutral", "시크", "😐", "#80EFD6"),
    (1, "Happiness", "기쁨", "😆", "#FFD72F"),
    (2, "Sadness", "슬픔", "😢", "#5AC8FF"),
    (3, "Surprise", "놀람", "😲", "#8F66FF"),
    (4, "Fear", "무서움", "😨", "#FF3D86"),
    (5, "Disgust", "우웩", "🤢", "#B8F16A"),
    (6, "Anger", "분노", "😠", "#FF5A47"),
]


def test_seven_emotions_in_model_output_order() -> None:
    assert len(EMOTIONS) == 7
    assert [e.idx for e in EMOTIONS] == [0, 1, 2, 3, 4, 5, 6]


def test_every_row_matches_the_spec_table() -> None:
    for idx, label, display, emoji, color in SPEC_TABLE:
        e = emotion_at(idx)
        assert (e.idx, e.label, e.display, e.emoji, e.color) == (
            idx,
            label,
            display,
            emoji,
            color,
        )


def test_labels_are_engine_casing_not_prd_lowercase() -> None:
    # PRD 5.4의 소문자 표기(happy·sad)는 실제 모델과 다르다. 따르지 않는다.
    labels = [e.label for e in EMOTIONS]
    assert "Happiness" in labels
    assert "happy" not in labels


def test_emotion_at_rejects_out_of_range_index() -> None:
    for bad in (-1, 7):
        try:
            emotion_at(bad)
        except (IndexError, ValueError):
            continue
        raise AssertionError(f"idx={bad}는 거부되어야 한다")


def test_emotion_is_immutable() -> None:
    # 다른 모듈이 라벨을 덮어쓰지 못하게 한다.
    e: Emotion = emotion_at(1)
    try:
        e.display = "다른이름"
    except Exception:
        return
    raise AssertionError("Emotion은 변경 불가여야 한다")
