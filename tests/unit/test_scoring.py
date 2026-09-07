"""SPEC 11장의 채점 규칙."""

from __future__ import annotations

from app.game.scoring import (
    Submission,
    SubmissionStatus,
    rank_submissions,
    target_score,
)

SURPRISE = 3


def _probs(value: float, idx: int = SURPRISE) -> list[float]:
    """idx에 value를 두고 나머지를 균등 배분해 합이 1이 되게 만든다."""
    rest = (1.0 - value) / 6
    return [value if i == idx else rest for i in range(7)]


def _sub(
    pid: str,
    at: int,
    value: float | None = None,
    status: SubmissionStatus = SubmissionStatus.OK,
) -> Submission:
    return Submission(
        participant_id=pid,
        uuid=f"uuid-{pid}",
        submitted_at=at,
        status=status,
        probs=None if value is None else _probs(value),
    )


# --- target_score ---


def test_target_score_is_probability_times_100_to_one_decimal() -> None:
    assert target_score(0.488) == 48.8
    assert target_score(0.0) == 0.0
    assert target_score(1.0) == 100.0


def test_target_score_rounds_to_one_decimal() -> None:
    assert target_score(0.48849) == 48.8
    assert target_score(0.48851) == 48.9


# --- 순위 ---


def test_ranks_by_descending_target_score() -> None:
    result = rank_submissions(
        [_sub("p_1", 100, 0.10), _sub("p_2", 200, 0.90), _sub("p_3", 300, 0.50)],
        SURPRISE,
    )

    assert [r.participant_id for r in result.ranked] == ["p_2", "p_3", "p_1"]
    assert [r.rank for r in result.ranked] == [1, 2, 3]


def test_exact_tie_puts_earlier_submitter_first() -> None:
    # SPEC 13장이 "회귀하면 게임이 깨진다"고 지정한 5건 중 하나.
    result = rank_submissions(
        [_sub("p_late", 900, 0.42), _sub("p_early", 100, 0.42)],
        SURPRISE,
    )

    assert [r.participant_id for r in result.ranked] == ["p_early", "p_late"]
    assert result.ranked[0].rank == 1


def test_same_displayed_score_counts_as_a_tie() -> None:
    """0.4881과 0.4884는 둘 다 48.8로 표시된다. 표시 점수 기준이므로 동점이다.

    원시 확률로 정렬하면 나중에 낸 p_late가 1등이 되어, 화면에 같은 점수로
    보이는 두 사람의 순서를 설명할 수 없게 된다 (SPEC 11장).
    """
    result = rank_submissions(
        [_sub("p_late", 900, 0.4884), _sub("p_early", 100, 0.4881)],
        SURPRISE,
    )

    assert [r.target_score for r in result.ranked] == [48.8, 48.8]
    assert [r.participant_id for r in result.ranked] == ["p_early", "p_late"]


def test_scores_the_topic_emotion_not_the_highest_one() -> None:
    # 주제가 Surprise인데 Happiness가 더 높은 참가자도 Surprise로 채점된다.
    probs = [0.0, 0.90, 0.0, 0.10, 0.0, 0.0, 0.0]
    s = Submission(
        participant_id="p_1",
        uuid="uuid-p_1",
        submitted_at=100,
        status=SubmissionStatus.OK,
        probs=probs,
    )

    assert rank_submissions([s], SURPRISE).ranked[0].target_score == 10.0


# --- 제외 ---


def test_non_ok_statuses_are_excluded_from_ranking() -> None:
    result = rank_submissions(
        [
            _sub("p_1", 100, 0.50),
            _sub("p_2", 200, None, SubmissionStatus.NO_FACE),
            _sub("p_3", 300, None, SubmissionStatus.FAILED),
            _sub("p_4", 400, None, SubmissionStatus.MISSED),
        ],
        SURPRISE,
    )

    assert [r.participant_id for r in result.ranked] == ["p_1"]
    assert {e.participant_id for e in result.excluded} == {"p_2", "p_3", "p_4"}
    assert {e.status for e in result.excluded} == {
        SubmissionStatus.NO_FACE,
        SubmissionStatus.FAILED,
        SubmissionStatus.MISSED,
    }


def test_ok_status_without_probs_is_excluded_as_failed() -> None:
    # 방어적: status는 ok인데 probs가 없으면 순위에 넣을 수 없다.
    result = rank_submissions([_sub("p_1", 100, None, SubmissionStatus.OK)], SURPRISE)

    assert result.ranked == []
    assert [e.participant_id for e in result.excluded] == ["p_1"]


def test_excluded_order_is_deterministic() -> None:
    result = rank_submissions(
        [
            _sub("p_3", 300, None, SubmissionStatus.MISSED),
            _sub("p_1", 100, None, SubmissionStatus.NO_FACE),
            _sub("p_2", 200, None, SubmissionStatus.FAILED),
        ],
        SURPRISE,
    )

    assert [e.participant_id for e in result.excluded] == ["p_1", "p_2", "p_3"]


def test_all_excluded_yields_empty_ranking() -> None:
    result = rank_submissions([_sub("p_1", 100, None, SubmissionStatus.MISSED)], SURPRISE)

    assert result.ranked == []
    assert len(result.excluded) == 1


def test_empty_input_is_handled() -> None:
    result = rank_submissions([], SURPRISE)

    assert result.ranked == []
    assert result.excluded == []


# --- 순위 포인트 없음 (SPEC 11장 5번) ---


def test_no_rank_points_are_awarded() -> None:
    entry = rank_submissions([_sub("p_1", 100, 0.5)], SURPRISE).ranked[0]

    assert not hasattr(entry, "points")
