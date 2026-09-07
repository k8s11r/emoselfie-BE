"""SPEC 6장의 키 네임스페이스."""

from __future__ import annotations

import inspect

from app.store import keys


def _builders() -> list:
    return [
        fn
        for name, fn in inspect.getmembers(keys, inspect.isfunction)
        if not name.startswith("_") and fn.__module__ == keys.__name__
    ]


def test_prefix_is_emoselfie() -> None:
    assert keys.PREFIX == "emoselfie:"


def test_every_key_carries_the_prefix() -> None:
    built = [
        keys.room_state(),
        keys.room_participants(),
        keys.room_slots(),
        keys.round_submissions("r_1"),
        keys.round_image("r_1", "uuid-1"),
        keys.lock("transition"),
    ]

    assert built, "키 빌더가 하나도 없다"
    for key in built:
        assert key.startswith(keys.PREFIX), key


def test_no_builder_is_left_untested() -> None:
    # 새 빌더를 추가하고 위 테스트에 안 넣는 실수를 막는다.
    assert {fn.__name__ for fn in _builders()} == {
        "room_state",
        "room_participants",
        "room_slots",
        "round_submissions",
        "round_image",
        "lock",
        "round_scan_pattern",
    }


def test_round_keys_are_scoped_by_round_id() -> None:
    assert "r_abc" in keys.round_submissions("r_abc")
    assert "r_abc" in keys.round_image("r_abc", "u1")
    assert "u1" in keys.round_image("r_abc", "u1")


def test_round_scan_pattern_matches_that_rounds_keys_only() -> None:
    # 리셋 시 round:{id}:*를 명시적으로 지우기 위한 패턴 (SPEC 6장).
    pattern = keys.round_scan_pattern("r_abc")

    assert pattern.startswith(keys.PREFIX)
    assert pattern.endswith("*")
    assert keys.round_submissions("r_abc").startswith(pattern[:-1])
    assert keys.round_image("r_abc", "u1").startswith(pattern[:-1])
    assert not keys.round_submissions("r_other").startswith(pattern[:-1])


def test_ttl_constants_match_spec() -> None:
    assert keys.ROOM_TTL_SEC == 30 * 60
    assert keys.ROUND_TTL_SEC == 10 * 60
    assert keys.IMAGE_TTL_SEC == 120
    assert keys.LOCK_TTL_MS == 5000
