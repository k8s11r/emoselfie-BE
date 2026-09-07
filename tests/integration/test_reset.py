"""자동 리셋과 관리자 리셋 (SPEC 6장·9장·10장).

`round:{id}:*`는 TTL 만료를 기다리지 않고 명시적으로 지운다 — 결과 화면을
보던 클라이언트가 떠난 뒤에도 이미지가 남아 있으면 안 된다(F-4).
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.clock import now_ms
from app.config import get_settings
from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration

ROUND_ID = "r_reset_test"
ADMIN_TOKEN = get_settings().admin_token


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


async def _seed_result_phase(redis: Redis, redis_bytes: Redis, *, result_deadline: int) -> None:
    """`result` 단계 상태를 만든다.

    `room:state`(phase=result + 마감)를 **맨 마지막에** 쓴다. 백그라운드
    스케줄러는 `TestClient`가 별도 스레드에서 돌리는 진짜 동시 실행이라,
    마감을 과거로 심는 이 헬퍼가 phase를 먼저 써 버리면 나머지 필드를 채우기
    전에 스케줄러가 끼어들어 리셋해버릴 수 있다. 실제 코드에서는
    `_finalize_round`가 항상 미래 마감으로 phase=result를 설정하므로 이런
    경합이 생기지 않는다 — 마감을 과거로 미리 심는 테스트 헬퍼만의 경합이다.
    """
    now = now_ms()
    await redis.hset(
        keys.room_participants(),
        "u1",
        json.dumps({"participant_id": "p_1", "joined_at": now, "disconnected_at": None}),
    )
    await redis.set(keys.room_slots(), "1")
    await redis.hset(
        keys.round_submissions(ROUND_ID),
        "u1",
        json.dumps(
            {
                "submitted_at": now,
                "status": "ok",
                "probs": [0.1] * 7,
                "target_score": 10.0,
                "rank": 1,
            }
        ),
    )
    await redis_bytes.set(keys.round_image(ROUND_ID, "u1"), b"\xff\xd8fake-jpeg", ex=120)
    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "result",
            "round_id": ROUND_ID,
            "emotion_idx": "2",
            "result_deadline": str(result_deadline),
        },
    )


# --- 자동 리셋 ---


async def test_result_deadline_reached_resets_to_idle(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    await _seed_result_phase(redis, redis_bytes, result_deadline=now_ms() - 1)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie("u1")).json()
        if state["phase"] == "idle":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"idle로 돌아오지 않았다: {state}")

    assert state["round_id"] is None
    assert state["me"]["joined"] is False


async def test_auto_reset_deletes_round_keys_explicitly(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    await _seed_result_phase(redis, redis_bytes, result_deadline=now_ms() - 1)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (await redis.hget(keys.room_state(), "phase")) in (None, "idle"):
            break
        await asyncio.sleep(0.3)

    assert await redis.exists(keys.round_submissions(ROUND_ID)) == 0
    assert await redis_bytes.exists(keys.round_image(ROUND_ID, "u1")) == 0
    assert [k async for k in redis.scan_iter(match=keys.round_scan_pattern(ROUND_ID))] == []


async def test_auto_reset_does_not_fire_before_the_deadline(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    await _seed_result_phase(redis, redis_bytes, result_deadline=now_ms() + 10_000)

    await asyncio.sleep(2.0)

    state = client.get("/api/state", headers=_cookie("u1")).json()
    assert state["phase"] == "result"


# --- 관리자 리셋 ---


async def test_admin_reset_without_token_is_401(client: TestClient, redis: Redis) -> None:
    r = client.post("/api/admin/reset")
    assert r.status_code == 401


async def test_admin_reset_with_wrong_token_is_401(client: TestClient, redis: Redis) -> None:
    r = client.post("/api/admin/reset", headers={"X-Admin-Token": "wrong-token"})
    assert r.status_code == 401


async def test_admin_reset_with_correct_token_succeeds(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u1"))

    r = client.post("/api/admin/reset", headers={"X-Admin-Token": ADMIN_TOKEN})

    assert r.status_code == 204
    state = client.get("/api/state", headers=_cookie("u1")).json()
    assert state["phase"] == "idle"
    assert state["me"]["joined"] is False


async def test_admin_reset_deletes_round_keys(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    await _seed_result_phase(redis, redis_bytes, result_deadline=now_ms() + 60_000)

    r = client.post("/api/admin/reset", headers={"X-Admin-Token": ADMIN_TOKEN})

    assert r.status_code == 204
    assert await redis.exists(keys.round_submissions(ROUND_ID)) == 0
    assert await redis_bytes.exists(keys.round_image(ROUND_ID, "u1")) == 0


async def test_admin_reset_when_already_idle_is_a_harmless_noop(
    client: TestClient, redis: Redis
) -> None:
    r = client.post("/api/admin/reset", headers={"X-Admin-Token": ADMIN_TOKEN})

    assert r.status_code == 204
    assert client.get("/api/state").json()["phase"] == "idle"


# --- 전 구간: idle → ... → result → idle (체크포인트 E) ---


async def test_full_round_trip_returns_to_idle(client: TestClient, redis: Redis) -> None:
    """`idle → collecting → playing → scoring → result → idle` 한 바퀴.

    실제 HTTP 왕복(입장·시작·제출)만으로 몰고 가고, 결과 단계에서만 마감을
    당겨 20초를 실제로 기다리지 않는다.
    """
    import io

    from PIL import Image

    from app.inference.engine import Prediction

    class _Engine:
        async def predict(self, image_bytes: bytes) -> Prediction:
            return Prediction(status="ok", probs=[1 / 7] * 7)

    client.app.state.engine = _Engine()

    state = client.get("/api/state", headers=_cookie("loop-u1")).json()
    assert state["phase"] == "idle"

    client.post("/api/join", headers=_cookie("loop-u1"))
    assert client.get("/api/state", headers=_cookie("loop-u1")).json()["phase"] == "collecting"

    client.post("/api/start", headers=_cookie("loop-u1"))
    round_id = client.get("/api/state", headers=_cookie("loop-u1")).json()["round_id"]
    assert round_id is not None

    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (9, 9, 9)).save(buf, format="JPEG")
    up = client.post(
        f"/api/rounds/{round_id}/submissions",
        headers=_cookie("loop-u1"),
        files={"image": ("s.jpg", buf.getvalue(), "image/jpeg")},
    )
    assert up.status_code == 202

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie("loop-u1")).json()
        if state["phase"] == "result":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"result에 도달하지 못했다: {state}")

    # 결과 표시 20초를 실제로 기다리지 않고 마감을 당긴다.
    await redis.hset(keys.room_state(), "result_deadline", str(now_ms() - 1))

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie("loop-u1")).json()
        if state["phase"] == "idle":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"idle로 돌아오지 못했다: {state}")

    assert state["round_id"] is None
    assert state["me"]["joined"] is False
    assert await redis.exists(keys.round_submissions(round_id)) == 0
