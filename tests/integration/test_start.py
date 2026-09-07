"""POST /api/start — 접수 창 즉시 종료 (SPEC 9장, DECISIONS C-3)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


def test_first_joiner_can_end_the_collect_window(client: TestClient) -> None:
    client.post("/api/join", headers=_cookie("u-first"))

    r = client.post("/api/start", headers=_cookie("u-first"))

    assert r.status_code == 204


async def test_start_pulls_the_deadline_to_now(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u-first"))
    before = int(await redis.hget(keys.room_state(), "collect_deadline"))

    client.post("/api/start", headers=_cookie("u-first"))
    after = int(await redis.hget(keys.room_state(), "collect_deadline"))

    assert after < before  # 전이 자체는 마감 감시 루프가 처리한다 (T8)


def test_non_first_joiner_is_refused(client: TestClient) -> None:
    # C-3: "지금 시작"은 사실상 유일한 방장 기능이다.
    client.post("/api/join", headers=_cookie("u-first"))
    client.post("/api/join", headers=_cookie("u-second"))

    r = client.post("/api/start", headers=_cookie("u-second"))

    assert r.status_code == 403
    assert r.json()["code"] == "NOT_FIRST_JOINER"


def test_non_participant_is_refused(client: TestClient) -> None:
    client.post("/api/join", headers=_cookie("u-first"))

    r = client.post("/api/start", headers=_cookie("u-stranger"))

    assert r.status_code == 403
    assert r.json()["code"] == "NOT_FIRST_JOINER"


def test_start_in_idle_is_refused_with_wrong_phase(client: TestClient) -> None:
    r = client.post("/api/start", headers=_cookie("u-nobody"))

    assert r.status_code == 409
    assert r.json()["code"] == "WRONG_PHASE"


async def test_start_while_playing_is_refused(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u-first"))
    await redis.hset(keys.room_state(), "phase", "playing")

    r = client.post("/api/start", headers=_cookie("u-first"))

    assert r.status_code == 409
    assert r.json()["code"] == "WRONG_PHASE"


# --- 연장이 실제 입장 경로에서 일어나는지 ---


async def test_each_new_joiner_extends_the_window(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u1"))
    after_first = int(await redis.hget(keys.room_state(), "collect_deadline"))

    client.post("/api/join", headers=_cookie("u2"))
    after_second = int(await redis.hget(keys.room_state(), "collect_deadline"))

    assert after_second == after_first + 5_000


async def test_rejoin_does_not_extend_the_window(client: TestClient, redis: Redis) -> None:
    # B-3: 재입장은 새로 들어온 사람이 아니다.
    client.post("/api/join", headers=_cookie("u1"))
    before = int(await redis.hget(keys.room_state(), "collect_deadline"))

    client.post("/api/join", headers=_cookie("u1"))
    after = int(await redis.hget(keys.room_state(), "collect_deadline"))

    assert after == before


async def test_extension_respects_the_cap(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u1"))
    first_join_at = int(await redis.hget(keys.room_state(), "first_join_at"))
    # 마감을 상한 근처로 끌어올린 뒤 한 명 더 넣는다
    await redis.hset(keys.room_state(), "collect_deadline", first_join_at + 39_000)

    client.post("/api/join", headers=_cookie("u2"))

    assert int(await redis.hget(keys.room_state(), "collect_deadline")) == first_join_at + 40_000
