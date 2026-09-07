"""전이 판정 (SPEC 5장).

`collecting → playing`은 세 경로로 들어간다: 정원 충족 / 즉시 시작 / 접수 마감.
"""

from __future__ import annotations

from app.game.scheduler import should_start_round
from app.game.state import Phase


def _snap(phase=Phase.COLLECTING, count=1, deadline=10_000):
    class S:
        pass

    s = S()
    s.phase = phase
    s.participant_count = count
    s.collect_deadline = deadline
    return s


def test_starts_when_capacity_is_reached() -> None:
    assert should_start_round(_snap(count=4, deadline=99_000), now=1_000, capacity=4)


def test_starts_when_the_collect_deadline_passed() -> None:
    assert should_start_round(_snap(count=1, deadline=1_000), now=1_000, capacity=4)


def test_waits_while_the_window_is_open_and_room_is_not_full() -> None:
    assert not should_start_round(_snap(count=2, deadline=99_000), now=1_000, capacity=4)


def test_does_not_start_from_a_phase_other_than_collecting() -> None:
    for phase in (Phase.IDLE, Phase.PLAYING, Phase.SCORING, Phase.RESULT):
        assert not should_start_round(
            _snap(phase=phase, count=4, deadline=0), now=9_000, capacity=4
        )


def test_a_single_participant_can_start_alone() -> None:
    # C-2: 최소 인원 1명. 혼자서도 게임이 성립한다.
    assert should_start_round(_snap(count=1, deadline=1_000), now=2_000, capacity=4)


def test_empty_room_never_starts() -> None:
    assert not should_start_round(_snap(count=0, deadline=1_000), now=9_000, capacity=4)


def test_missing_deadline_does_not_start() -> None:
    assert not should_start_round(_snap(count=1, deadline=None), now=9_000, capacity=4)
