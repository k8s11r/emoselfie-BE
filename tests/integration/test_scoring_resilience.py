"""채점 단계의 방어적 분기 (SPEC 6장·8장).

여러 Pod가 같은 제출을 동시에 채점하려 하거나, TTL이 채점 도중 만료되는
등의 상황에서 라운드가 멈추지 않는지 확인한다.
"""

from __future__ import annotations

import asyncio
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from redis.asyncio import Redis

from app.clock import now_ms
from app.inference.engine import Prediction
from app.main import app
from app.store import keys
from app.store.round import get_image

pytestmark = pytest.mark.integration

ROUND_ID = "r_resilience"


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


def _jpeg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), (6, 6, 6)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


async def _seed_playing_with_pending_submission(redis: Redis, redis_bytes: Redis) -> bytes:
    """`playing` 단계에서 pending 제출 1건이 이미 올라간 상태를 심는다."""
    now = now_ms()
    data = _jpeg()
    await redis.hset(
        keys.room_participants(),
        "u1",
        json.dumps({"participant_id": "p_1", "joined_at": now, "disconnected_at": None}),
    )
    await redis.set(keys.room_slots(), "1")
    await redis_bytes.set(keys.round_image(ROUND_ID, "u1"), data, ex=120)
    await redis.hset(
        keys.round_submissions(ROUND_ID),
        "u1",
        json.dumps({"submitted_at": now, "status": "pending", "probs": None}),
    )
    # 트리거(playing + 이미 지난 마감)를 마지막에 쓴다. 스케줄러가 별도
    # 스레드에서 진짜로 동시에 도므로, 먼저 쓰면 나머지가 쓰이기 전에
    # scoring으로 전이해버릴 수 있다 (T14에서 겪은 것과 같은 종류의 경합).
    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "playing",
            "round_id": ROUND_ID,
            "emotion_idx": "1",
            "submit_deadline": str(now - 1),
        },
    )
    return data


class _CountingEngine:
    """호출 횟수를 센다. "이미 채점됨"을 건너뛰었는지 검증하는 데 쓴다."""

    def __init__(self) -> None:
        self.calls = 0

    async def predict(self, image_bytes: bytes) -> Prediction:
        self.calls += 1
        return Prediction(status="ok", probs=[1 / 7] * 7)


async def test_scoring_waits_when_no_engine_is_available(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    """SKIP_MODEL_LOAD 등으로 엔진이 없으면 채점을 멈추지 않고 다음 tick으로
    미룬다 — 즉시 crash하거나 라운드가 failed로 오염되지 않는다.

    playing→scoring 전이와 실제 채점(_score_pending)은 서로 다른 tick에서
    일어난다(한 tick에 하나의 전이만 처리한다). 그래서 "scoring에 이미
    도달했다"를 먼저 확인한 뒤에야 "그 이후로도 pending을 유지한다"를
    검사해야 한다 — 그러지 않으면 아직 scoring에 도달하지 않은 것과
    engine=None이라 대기 중인 것을 구분할 수 없다.
    """
    client.app.state.engine = None  # conftest 기본값과 같지만 명시한다
    await _seed_playing_with_pending_submission(redis, redis_bytes)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (await redis.hget(keys.room_state(), "phase")) == "scoring":
            break
        await asyncio.sleep(0.2)
    else:
        raise AssertionError("scoring 단계에 도달하지 못했다")

    # scoring에 도달한 뒤로도 여러 tick(2초 이상, TICK_INTERVAL_SEC=1.0의
    # 두 배 이상) 동안 engine=None이면 계속 pending이어야 한다.
    for _ in range(8):
        record = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
        assert record["status"] == "pending", record
        await asyncio.sleep(0.3)

    # 엔진을 나중에 붙이면 다음 tick이 그대로 채점을 이어간다.
    client.app.state.engine = _CountingEngine()
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        record = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
        if record["status"] != "pending":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"엔진 주입 후에도 채점되지 않았다: {record}")

    assert record["status"] == "ok"


async def test_scoring_skips_a_submission_locked_by_another_pod(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    """다른 Pod가 채점 중이라고 락으로 표시된 제출은 건너뛴다.

    락을 놓아주면(다른 Pod가 끝낸 것처럼) 다음 tick이 이어받는다.
    """
    engine = _CountingEngine()
    client.app.state.engine = engine
    await _seed_playing_with_pending_submission(redis, redis_bytes)

    # 다른 Pod가 이미 이 제출을 채점 중인 것처럼 락을 선점한다. scoring
    # 전이 전에 미리 잡아 둔다 — _score_pending이 처음 이 uuid를 볼 때부터
    # 락이 이미 잡혀 있어야 한다.
    lock_key = keys.lock(f"score:{ROUND_ID}:u1")
    await redis.set(lock_key, "other-pod-token", nx=True, px=8000)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (await redis.hget(keys.room_state(), "phase")) == "scoring":
            break
        await asyncio.sleep(0.2)
    else:
        raise AssertionError("scoring 단계에 도달하지 못했다")

    # scoring에 도달한 뒤로도 여러 tick 동안 락이 살아 있으면 손대지 않는다.
    for _ in range(6):
        assert engine.calls == 0, "락을 무시하고 채점을 시도했다"
        record = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
        assert record["status"] == "pending", record
        await asyncio.sleep(0.3)

    # 다른 Pod가 끝낸 것처럼 락을 놓아준다.
    await redis.delete(lock_key)

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        record = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
        if record["status"] != "pending":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"락 해제 후에도 채점되지 않았다: {record}")

    assert record["status"] == "ok"
    assert engine.calls == 1


async def test_image_missing_during_scoring_becomes_failed_not_stuck(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    """TTL이 채점 직전 만료되는 등 이미지가 사라졌으면 failed로 처리하고
    넘어간다 — pending에 영원히 머물러 라운드가 멈추면 안 된다."""
    client.app.state.engine = _CountingEngine()
    await _seed_playing_with_pending_submission(redis, redis_bytes)

    # 이미지를 직접 지워 TTL 만료를 흉내낸다.
    await redis_bytes.delete(keys.round_image(ROUND_ID, "u1"))
    assert await get_image(redis_bytes, ROUND_ID, "u1") is None

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        record = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
        if record["status"] != "pending":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"failed로 넘어가지 못하고 멈췄다: {record}")

    assert record["status"] == "failed"

    # 라운드 자체는 계속 진행되어 result까지 도달한다 — 멈추지 않는다.
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        phase = await redis.hget(keys.room_state(), "phase")
        if phase == "result":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError("result에 도달하지 못했다")
