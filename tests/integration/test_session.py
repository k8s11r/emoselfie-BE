"""쿠키 UUID 발급과 GET /api/state (SPEC 9장)."""

from __future__ import annotations

import json
import re
import time
import uuid as uuid_mod

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration

COOKIE = "emoselfie_uid"


@pytest.fixture
def client(redis: Redis) -> TestClient:
    # redis 픽스처에 의존해 flush 순서를 맞춘다. 앱은 conftest가 맞춰둔
    # REDIS_URL로 자기 클라이언트를 만든다 (같은 DB 15).
    assert redis is not None
    with TestClient(app) as c:
        yield c


# --- 쿠키 발급 ---


def test_issues_a_uuid_cookie_when_absent(client: TestClient) -> None:
    r = client.get("/api/state")

    assert r.status_code == 200
    raw = r.headers["set-cookie"]
    value = re.search(rf"{COOKIE}=([^;]+)", raw).group(1)
    assert uuid_mod.UUID(value).version == 4


def test_cookie_has_httponly_lax_and_one_year_max_age(client: TestClient) -> None:
    raw = client.get("/api/state").headers["set-cookie"].lower()

    assert "httponly" in raw
    assert "samesite=lax" in raw
    assert "max-age=31536000" in raw


def test_secure_flag_is_off_for_local_http(client: TestClient) -> None:
    # DECISIONS G-2: 로컬 http에서 Secure가 붙으면 식별이 통째로 깨진다.
    assert "secure" not in client.get("/api/state").headers["set-cookie"].lower()


def test_secure_flag_follows_cookie_secure_setting(client: TestClient) -> None:
    client.app.state.settings.cookie_secure = True
    try:
        assert "secure" in client.get("/api/state").headers["set-cookie"].lower()
    finally:
        client.app.state.settings.cookie_secure = False


def test_existing_cookie_is_reused_not_reissued(client: TestClient) -> None:
    first = client.get("/api/state").json()["me"]["uuid"]
    second = client.get("/api/state").json()["me"]["uuid"]

    assert first == second


def test_response_carries_my_uuid_because_cookie_is_httponly(client: TestClient) -> None:
    r = client.get("/api/state")
    raw = re.search(rf"{COOKIE}=([^;]+)", r.headers["set-cookie"]).group(1)

    assert r.json()["me"]["uuid"] == raw


# --- 방 상태 응답 형태 ---


def test_idle_room_shape(client: TestClient) -> None:
    body = client.get("/api/state").json()

    assert body["phase"] == "idle"
    assert body["participant_count"] == 0
    assert body["capacity"] == 4
    assert body["round_id"] is None
    assert body["collect_deadline"] is None
    assert body["submit_deadline"] is None
    assert body["result_deadline"] is None
    assert body["emotion"] is None


def test_idle_room_reports_me_as_not_joined(client: TestClient) -> None:
    me = client.get("/api/state").json()["me"]

    assert me["joined"] is False
    assert me["participant_id"] is None
    assert me["is_first_joiner"] is False
    assert me["submitted"] is False


def test_server_now_is_epoch_ms(client: TestClient) -> None:
    now = client.get("/api/state").json()["server_now"]

    assert isinstance(now, int)
    assert now > 1_700_000_000_000  # 초 단위였다면 이 값을 넘지 못한다


# --- 참가 중 상태 (T5 전이라 Redis를 직접 심는다) ---


async def _seed_collecting(redis: Redis, uuids: list[str], *, deadline: int | None = None) -> None:
    """접수 창이 열려 있는 상태를 심는다.

    마감 감시 루프가 1초마다 도므로 마감 시각은 반드시 미래여야 한다.
    과거로 두면 심자마자 playing으로 전이해 버린다.
    """
    now = int(time.time() * 1000)
    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "collecting",
            "first_join_at": str(now),
            "collect_deadline": str(deadline if deadline is not None else now + 600_000),
        },
    )
    for i, u in enumerate(uuids, start=1):
        await redis.hset(
            keys.room_participants(),
            u,
            json.dumps(
                {"participant_id": f"p_{i}", "joined_at": 1000 + i, "disconnected_at": None}
            ),
        )


async def test_reports_participant_count_and_my_membership(
    client: TestClient, redis: Redis
) -> None:
    me_uuid = client.get("/api/state").json()["me"]["uuid"]
    future = int(time.time() * 1000) + 600_000
    await _seed_collecting(redis, [me_uuid, "other-uuid"], deadline=future)

    body = client.get("/api/state").json()

    assert body["phase"] == "collecting"
    assert body["participant_count"] == 2
    assert body["collect_deadline"] == future
    assert body["me"]["joined"] is True
    assert body["me"]["participant_id"] == "p_1"


async def test_first_joiner_flag_is_true_only_for_the_earliest(
    client: TestClient, redis: Redis
) -> None:
    # C-3: 첫 입장자에게만 "지금 시작" 버튼이 보인다.
    me_uuid = client.get("/api/state").json()["me"]["uuid"]
    await _seed_collecting(redis, ["earlier-uuid", me_uuid])

    assert client.get("/api/state").json()["me"]["is_first_joiner"] is False


async def test_emotion_stays_null_while_collecting(client: TestClient, redis: Redis) -> None:
    # collecting에서 주제를 내려주면 미리 새어나간다.
    await _seed_collecting(redis, ["someone"])
    await redis.hset(keys.room_state(), "emotion_idx", "3")

    assert client.get("/api/state").json()["emotion"] is None


async def test_emotion_is_revealed_once_playing(client: TestClient, redis: Redis) -> None:
    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "playing",
            "round_id": "r_1",
            "emotion_idx": "3",
            "submit_deadline": "40000",
        },
    )

    body = client.get("/api/state").json()

    assert body["round_id"] == "r_1"
    assert body["submit_deadline"] == 40000
    assert body["emotion"] == {
        "idx": 3,
        "label": "Surprise",
        "display": "놀람",
        "emoji": "😲",
        "color": "#8F66FF",
    }


async def test_submitted_flag_reflects_this_rounds_submission(
    client: TestClient, redis: Redis
) -> None:
    # 새로고침 시 촬영 화면과 대기 화면을 가르는 유일한 근거다.
    me_uuid = client.get("/api/state").json()["me"]["uuid"]
    await redis.hset(
        keys.room_state(),
        mapping={"phase": "playing", "round_id": "r_1", "emotion_idx": "0"},
    )
    await _seed_collecting(redis, [me_uuid])
    await redis.hset(keys.room_state(), "phase", "playing")

    assert client.get("/api/state").json()["me"]["submitted"] is False

    await redis.hset(
        keys.round_submissions("r_1"), me_uuid, json.dumps({"status": "ok", "submitted_at": 1})
    )

    assert client.get("/api/state").json()["me"]["submitted"] is True
