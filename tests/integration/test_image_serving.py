"""결과 사진 서빙 (SPEC 9장).

이미지는 결과 표시용으로만 TTL 120초로 보관한다(F-1). 만료·리셋 후에는
어떤 경로로도 다시 받을 수 없다.
"""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from redis.asyncio import Redis

from app.clock import now_ms
from app.inference.engine import Prediction
from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration

ROUND_ID = "r_img_test"


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


def _jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), (7, 8, 9)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


async def _seed_result_phase(
    redis: Redis, *, participant_id: str = "p_1", uuid: str = "u1"
) -> bytes:
    """`result` 단계에서 이미지 1장이 저장된 상태를 직접 심는다."""
    now = now_ms()
    data = _jpeg_bytes()

    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "result",
            "round_id": ROUND_ID,
            "emotion_idx": "1",
            "result_deadline": str(now + 20_000),
        },
    )
    await redis.hset(
        keys.room_participants(),
        uuid,
        json.dumps({"participant_id": participant_id, "joined_at": now, "disconnected_at": None}),
    )
    await redis.hset(
        keys.round_submissions(ROUND_ID),
        uuid,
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
    return data


async def test_image_is_served_as_jpeg_with_no_store(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    data = await _seed_result_phase(redis)
    from app.store.round import put_image

    await put_image(redis_bytes, ROUND_ID, "u1", data)

    r = client.get(f"/api/rounds/{ROUND_ID}/images/p_1", headers=_cookie("viewer"))

    assert r.status_code == 200
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["cache-control"] == "no-store"
    assert r.content == data


async def test_image_bytes_are_byte_identical_to_upload(client: TestClient, redis: Redis) -> None:
    """업로드 → 조회 전체 경로 (T10의 업로드 엔드포인트까지 함께 검증)."""
    client.app.state.engine = _NoopEngine()
    client.post("/api/join", headers=_cookie("u1"))
    client.post("/api/start", headers=_cookie("u1"))
    round_id = client.get("/api/state", headers=_cookie("u1")).json()["round_id"]

    data = _jpeg_bytes()
    up = client.post(
        f"/api/rounds/{round_id}/submissions",
        headers=_cookie("u1"),
        files={"image": ("s.jpg", data, "image/jpeg")},
    )
    assert up.status_code == 202

    # 아직 playing이라 결과 단계는 아니지만, 이미지 자체는 이미 저장돼 있다.
    r = client.get(f"/api/rounds/{round_id}/images/p_1", headers=_cookie("u1"))
    assert r.status_code == 200
    assert r.content == data


class _NoopEngine:
    async def predict(self, image_bytes: bytes) -> Prediction:
        return Prediction(status="ok", probs=[1 / 7] * 7)


async def test_results_image_url_actually_resolves(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    data = await _seed_result_phase(redis)
    from app.store.round import put_image

    await put_image(redis_bytes, ROUND_ID, "u1", data)

    res = client.get(f"/api/rounds/{ROUND_ID}/results", headers=_cookie("viewer")).json()
    image_url = res["ranked"][0]["image_url"]

    r = client.get(image_url, headers=_cookie("viewer"))
    assert r.status_code == 200
    assert r.content == data


async def test_missing_image_is_404_image_gone(client: TestClient, redis: Redis) -> None:
    # 결과 단계이고 참가자도 있지만 이미지 자체가 없다 (TTL 만료를 흉내낸다).
    await _seed_result_phase(redis)

    r = client.get(f"/api/rounds/{ROUND_ID}/images/p_1", headers=_cookie("viewer"))

    assert r.status_code == 404
    assert r.json()["code"] == "IMAGE_GONE"


async def test_ttl_expiry_is_indistinguishable_from_deletion(
    client: TestClient, redis: Redis, redis_bytes: Redis
) -> None:
    data = await _seed_result_phase(redis)
    from app.store.round import put_image

    await put_image(redis_bytes, ROUND_ID, "u1", data)
    assert client.get(f"/api/rounds/{ROUND_ID}/images/p_1", headers=_cookie("v")).status_code == 200

    # TTL이 지난 것과 같은 상태를 직접 만든다 (120초를 실제로 기다리지 않는다).
    await redis_bytes.delete(keys.round_image(ROUND_ID, "u1"))

    r = client.get(f"/api/rounds/{ROUND_ID}/images/p_1", headers=_cookie("v"))
    assert r.status_code == 404
    assert r.json()["code"] == "IMAGE_GONE"


async def test_unknown_participant_id_is_404(client: TestClient, redis: Redis) -> None:
    await _seed_result_phase(redis)

    r = client.get(f"/api/rounds/{ROUND_ID}/images/p_99", headers=_cookie("v"))

    assert r.status_code == 404
    assert r.json()["code"] == "IMAGE_GONE"


async def test_stale_round_id_is_404(client: TestClient, redis: Redis, redis_bytes: Redis) -> None:
    """리셋(T14) 이후 방은 다른 round_id를 갖거나 idle로 돌아간다.

    지금은 리셋이 없으니 '다른 라운드가 진행 중'인 상황을 직접 흉내낸다.
    """
    await _seed_result_phase(redis)
    from app.store.round import put_image

    await put_image(redis_bytes, ROUND_ID, "u1", _jpeg_bytes())

    r = client.get("/api/rounds/r_totally_different/images/p_1", headers=_cookie("v"))

    assert r.status_code == 404
    assert r.json()["code"] == "IMAGE_GONE"
