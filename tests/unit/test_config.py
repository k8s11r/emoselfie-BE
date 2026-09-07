"""SPEC 5장의 타이밍 기본값이 설정으로 노출되는지 검증한다."""

from __future__ import annotations

from app.config import Settings


def test_timing_defaults_match_spec() -> None:
    # _env_file=None: 개발자 로컬 .env가 기본값 검증을 흔들지 않게 격리한다.
    s = Settings(_env_file=None)

    assert s.collect_window_sec == 20
    assert s.collect_extend_sec == 5
    assert s.collect_max_sec == 40
    assert s.submit_window_sec == 20
    assert s.result_window_sec == 20
    assert s.room_capacity == 4
    assert s.disconnect_grace_sec == 15


def test_cookie_secure_defaults_to_false_for_local_http() -> None:
    # DECISIONS G-2: 로컬 http에서 Secure가 붙으면 UUID 식별이 통째로 깨진다.
    assert Settings(_env_file=None).cookie_secure is False


def test_settings_read_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("COLLECT_WINDOW_SEC", "7")
    monkeypatch.setenv("COOKIE_SECURE", "true")

    s = Settings(_env_file=None)

    assert s.collect_window_sec == 7
    assert s.cookie_secure is True
