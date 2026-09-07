"""슬롯 원자성 (SPEC 6장·13장).

정원 4명 선착순이 이 게임의 핵심 규칙이다. 슬롯 획득이 Lua 한 번으로 끝나지
않으면 여러 Pod가 동시에 정원을 확인하고 동시에 증가시켜 5명이 들어온다.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.main import app
from app.store import keys
from app.store.room import SlotResult, acquire_slot
from tests.conftest import assert_all_keys_have_ttl

pytestmark = pytest.mark.integration

CAPACITY = 4


def _cookie(uuid: str) -> dict[str, str]:
    """per-request cookies= 는 deprecated이고 클라이언트에 눌러붙는다.

    요청마다 다른 사용자를 흉내 내야 하므로 헤더로 직접 보낸다.
    """
    return {"Cookie": f"emoselfie_uid={uuid}"}


async def _acquire(redis: Redis, uuid: str) -> SlotResult:
    return await acquire_slot(
        redis,
        uuid=uuid,
        capacity=CAPACITY,
        collect_window_ms=20_000,
        collect_extend_ms=5_000,
        collect_max_ms=40_000,
    )


# --- 저장소 수준: Lua 원자성 ---


async def test_exactly_capacity_wins_among_many_concurrent_acquires(redis: Redis) -> None:
    results = await asyncio.gather(*(_acquire(redis, f"u{i}") for i in range(20)))

    assert sum(1 for r in results if r.ok) == CAPACITY
    assert sum(1 for r in results if r.code == "ROOM_FULL") == 20 - CAPACITY
    assert int(await redis.get(keys.room_slots())) == CAPACITY


async def test_participant_ids_are_unique_and_sequential(redis: Redis) -> None:
    results = await asyncio.gather(*(_acquire(redis, f"u{i}") for i in range(CAPACITY)))
    ids = sorted(r.participant_id for r in results if r.ok)

    assert ids == ["p_1", "p_2", "p_3", "p_4"]


async def test_rejoin_with_same_uuid_never_consumes_another_slot(redis: Redis) -> None:
    # B-3: 새로고침·재접속은 같은 슬롯으로 복귀한다. 없으면 정원이 금방 고갈된다.
    results = await asyncio.gather(*(_acquire(redis, "same-uuid") for _ in range(20)))

    assert all(r.ok for r in results)
    assert {r.participant_id for r in results} == {"p_1"}
    assert int(await redis.get(keys.room_slots())) == 1


async def test_rejoin_after_others_joined_keeps_original_participant_id(redis: Redis) -> None:
    first = await _acquire(redis, "u1")
    await _acquire(redis, "u2")
    again = await _acquire(redis, "u1")

    assert again.participant_id == first.participant_id
    assert int(await redis.get(keys.room_slots())) == 2


async def test_first_join_moves_idle_to_collecting(redis: Redis) -> None:
    assert await redis.hget(keys.room_state(), "phase") is None

    await _acquire(redis, "u1")

    assert await redis.hget(keys.room_state(), "phase") == "collecting"
    assert int(await redis.hget(keys.room_state(), "first_join_at")) > 0
    assert int(await redis.hget(keys.room_state(), "collect_deadline")) > 0


async def test_join_is_refused_once_the_game_is_in_progress(redis: Redis) -> None:
    await redis.hset(keys.room_state(), "phase", "playing")

    result = await _acquire(redis, "late-comer")

    assert result.code == "GAME_IN_PROGRESS"
    assert await redis.get(keys.room_slots()) is None


async def test_every_key_written_by_join_has_a_ttl(redis: Redis) -> None:
    await _acquire(redis, "u1")

    await assert_all_keys_have_ttl(redis)


# --- HTTP 수준 ---


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


def test_five_simultaneous_requests_admit_exactly_four(client: TestClient) -> None:
    """SPEC 13장이 "회귀하면 게임이 깨진다"고 지정한 항목."""

    def join(n: int):
        return client.post("/api/join", headers=_cookie(f"uuid-{n}"))

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(join, range(5)))

    assert sorted(r.status_code for r in responses) == [200, 200, 200, 200, 409]
    full = [r for r in responses if r.status_code == 409]
    assert full[0].json()["code"] == "ROOM_FULL"


def test_join_returns_the_same_body_as_state(client: TestClient) -> None:
    joined = client.post("/api/join", headers=_cookie("uuid-a")).json()
    state = client.get("/api/state", headers=_cookie("uuid-a")).json()

    assert joined.keys() == state.keys()
    assert joined["me"].keys() == state["me"].keys()
    assert joined["phase"] == state["phase"] == "collecting"
    assert joined["me"]["participant_id"] == state["me"]["participant_id"]


def test_first_joiner_is_flagged_for_the_start_button(client: TestClient) -> None:
    first = client.post("/api/join", headers=_cookie("uuid-first")).json()
    second = client.post("/api/join", headers=_cookie("uuid-second")).json()

    assert first["me"]["is_first_joiner"] is True
    assert second["me"]["is_first_joiner"] is False


async def test_join_during_playing_is_refused_with_game_in_progress(
    client: TestClient, redis: Redis
) -> None:
    # 라운드가 시작된 뒤의 입장은 거부한다 (SPEC 5장).
    await redis.hset(keys.room_state(), "phase", "playing")

    r = client.post("/api/join", headers=_cookie("uuid-late"))

    assert r.status_code == 409
    assert r.json()["code"] == "GAME_IN_PROGRESS"


def test_sequential_overflow_is_refused_after_the_round_starts(client: TestClient) -> None:
    """정원이 차면 즉시 시작하므로, 뒤늦게 온 사람은 GAME_IN_PROGRESS를 받는다.

    ROOM_FULL은 4번째와 5번째가 동시에 도착한 경우에만 나온다 — 그건 위의
    동시 요청 테스트가 지킨다.
    """
    for n in range(CAPACITY):
        client.post("/api/join", headers=_cookie(f"uuid-{n}"))

    r = client.post("/api/join", headers=_cookie("uuid-overflow"))

    assert r.status_code == 409
    assert set(r.json()) == {"code", "message"}
    assert r.json()["code"] == "GAME_IN_PROGRESS"
