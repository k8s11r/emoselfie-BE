"""접수 창 연장 계산 (DECISIONS C-1, SPEC 5장).

기준은 `now`가 아니라 **현재 마감 시각**이다. `now + EXTEND`로 잡으면 사람이
들어올수록 창이 짧아져 연장이 아니라 단축이 된다.
"""

from __future__ import annotations

from app.game.state import extend_collect_deadline, initial_collect_deadline

WINDOW = 20_000
EXTEND = 5_000
MAX = 40_000


def _extend(deadline: int, first_join_at: int) -> int:
    return extend_collect_deadline(
        collect_deadline=deadline,
        first_join_at=first_join_at,
        extend_ms=EXTEND,
        max_ms=MAX,
    )


def test_first_join_opens_a_twenty_second_window() -> None:
    assert initial_collect_deadline(now=1_000, window_ms=WINDOW) == 21_000


def test_each_join_adds_five_seconds_to_the_current_deadline() -> None:
    assert _extend(21_000, first_join_at=1_000) == 26_000
    assert _extend(26_000, first_join_at=1_000) == 31_000


def test_extension_never_shrinks_the_window() -> None:
    """`now + EXTEND` 해석이었다면 여기서 줄어든다.

    t=1000에 열린 20초 창(마감 21000)에 곧바로 사람이 들어와도 마감은
    21000보다 앞당겨지지 않아야 한다.
    """
    assert _extend(21_000, first_join_at=1_000) > 21_000


def test_extension_stops_at_the_forty_second_cap() -> None:
    # first_join=1000이므로 상한은 41000이다.
    assert _extend(39_000, first_join_at=1_000) == 41_000
    assert _extend(41_000, first_join_at=1_000) == 41_000


def test_cap_is_measured_from_first_join_not_from_now() -> None:
    assert _extend(40_500, first_join_at=1_000) == 41_000


def test_four_rapid_joins_stay_within_the_cap() -> None:
    deadline = initial_collect_deadline(now=0, window_ms=WINDOW)
    for _ in range(3):  # 첫 입장자 외 3명
        deadline = _extend(deadline, first_join_at=0)

    assert deadline == 35_000
    assert deadline <= MAX
