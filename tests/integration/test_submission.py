"""이미지 업로드 (SPEC 9장·10장, BE 가이드 10장).

제출 판정 기준은 **서버 수신 시각**이다. 클라이언트가 보낸 시각은 어떤 판단에도
쓰지 않는다. 마감 비교는 본문을 읽기 전에 끝난다.
"""

from __future__ import annotations

import io
import json

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.clock import now_ms
from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration

ROUND_ID = "r_test"


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


def _jpeg(size: tuple[int, int] = (64, 64)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (128, 64, 32)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


async def _seed_playing(
    redis: Redis, uuids: list[str], *, deadline_offset_ms: int = 60_000
) -> None:
    now = now_ms()
    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": "playing",
            "round_id": ROUND_ID,
            "emotion_idx": "1",
            "first_join_at": str(now),
            "submit_deadline": str(now + deadline_offset_ms),
        },
    )
    for i, u in enumerate(uuids, start=1):
        await redis.hset(
            keys.room_participants(),
            u,
            json.dumps({"participant_id": f"p_{i}", "joined_at": now, "disconnected_at": None}),
        )


def _upload(client: TestClient, uuid: str, data: bytes | None = None):
    return client.post(
        f"/api/rounds/{ROUND_ID}/submissions",
        headers=_cookie(uuid),
        files={"image": ("selfie.jpg", data if data is not None else _jpeg(), "image/jpeg")},
    )


# --- 성공 경로 ---


async def test_accepted_submission_returns_202(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])

    assert _upload(client, "u1").status_code == 202


async def test_submission_is_recorded_with_server_receive_time(
    client: TestClient, redis: Redis
) -> None:
    await _seed_playing(redis, ["u1"])
    before = now_ms()

    _upload(client, "u1")

    entry = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
    assert before <= entry["submitted_at"] <= now_ms()


async def test_image_is_stored_with_a_120_second_ttl(client: TestClient, redis: Redis) -> None:
    # F-1: 결과 화면에서 타인 사진을 보여주기 위한 한정 보관이다.
    await _seed_playing(redis, ["u1"])

    _upload(client, "u1")

    ttl = await redis.ttl(keys.round_image(ROUND_ID, "u1"))
    assert 0 < ttl <= 120


async def test_state_reports_me_as_submitted_afterwards(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])

    _upload(client, "u1")

    assert client.get("/api/state", headers=_cookie("u1")).json()["me"]["submitted"] is True


# --- 거부 경로 ---


async def test_upload_one_millisecond_after_the_deadline_is_rejected(
    client: TestClient, redis: Redis
) -> None:
    """SPEC 13장이 "회귀하면 게임이 깨진다"고 지정한 항목."""
    await _seed_playing(redis, ["u1"], deadline_offset_ms=-1)

    r = _upload(client, "u1")

    assert r.status_code == 410
    assert r.json()["code"] == "DEADLINE_PASSED"


async def test_late_upload_is_recorded_as_missed(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"], deadline_offset_ms=-1)

    _upload(client, "u1")

    entry = json.loads(await redis.hget(keys.round_submissions(ROUND_ID), "u1"))
    assert entry["status"] == "missed"


async def test_late_upload_does_not_store_the_image(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"], deadline_offset_ms=-1)

    _upload(client, "u1")

    assert await redis.exists(keys.round_image(ROUND_ID, "u1")) == 0


async def test_duplicate_submission_is_rejected(client: TestClient, redis: Redis) -> None:
    # D-2: 확정된 제출은 교체할 수 없다.
    await _seed_playing(redis, ["u1"])
    _upload(client, "u1")

    r = _upload(client, "u1")

    assert r.status_code == 409
    assert r.json()["code"] == "ALREADY_SUBMITTED"


async def test_oversized_upload_is_rejected_without_reading_the_body(
    client: TestClient, redis: Redis
) -> None:
    await _seed_playing(redis, ["u1"])

    r = _upload(client, "u1", data=b"\xff\xd8" + b"\x00" * (10 * 1024 * 1024))

    assert r.status_code == 413
    assert r.json()["code"] == "IMAGE_TOO_LARGE"


async def test_undecodable_bytes_are_rejected(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])

    r = _upload(client, "u1", data=b"not an image at all")

    assert r.status_code == 400
    assert r.json()["code"] == "INVALID_IMAGE"


async def test_non_participant_cannot_submit(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])

    r = _upload(client, "stranger")

    assert r.status_code == 403
    assert r.json()["code"] == "NOT_A_PARTICIPANT"


async def test_submission_to_a_stale_round_is_rejected(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])

    r = client.post(
        "/api/rounds/r_other/submissions",
        headers=_cookie("u1"),
        files={"image": ("s.jpg", _jpeg(), "image/jpeg")},
    )

    assert r.status_code == 410
    assert r.json()["code"] == "DEADLINE_PASSED"


async def test_submission_outside_playing_is_rejected(client: TestClient, redis: Redis) -> None:
    await _seed_playing(redis, ["u1"])
    await redis.hset(keys.room_state(), "phase", "result")

    assert _upload(client, "u1").status_code == 410


async def test_error_messages_never_leak_image_bytes(client: TestClient, redis: Redis) -> None:
    # SPEC 12장: 예외 메시지에 이미지·바이트·경로를 넣지 않는다.
    await _seed_playing(redis, ["u1"])

    body = _upload(client, "u1", data=b"\x89PNG-not-really-decodable-\xde\xad\xbe\xef").text

    assert "PNG" not in body
    assert "\\x" not in body
