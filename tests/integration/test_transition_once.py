"""라운드 마감 전이는 Pod 수와 무관하게 1회만 (SPEC 6장·13장·15장).

두 Pod가 동시에 마감을 감지해도 `lock:transition`을 잡은 쪽만 전이한다.
인스턴스 1개로는 검증되지 않으므로 8103·8104를 실제로 띄운다.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx
import pytest
import socketio
from redis.asyncio import Redis

from app.store import keys

pytestmark = [pytest.mark.integration, pytest.mark.multiinstance]

PORTS = (8103, 8104)
TEST_REDIS_URL = "redis://localhost:6379/15"


def _wait_healthy(port: int, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=1).status_code == 200:
                return
        except Exception:  # noqa: BLE001, S110
            pass
        time.sleep(0.2)
    raise RuntimeError(f"{port} 인스턴스가 뜨지 않았다")


@pytest.fixture(scope="module")
def two_instances() -> Iterator[None]:
    env = {**os.environ, "REDIS_URL": TEST_REDIS_URL}
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--port",
                str(p),
                "--log-level",
                "warning",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for p in PORTS
    ]
    try:
        for p in PORTS:
            _wait_healthy(p)
        yield
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            proc.wait(timeout=10)


async def _watch(port: int, event: str) -> tuple[socketio.AsyncClient, list[dict]]:
    received: list[dict] = []
    client = socketio.AsyncClient()

    @client.on(event)
    def _(payload: dict) -> None:
        received.append(payload)

    await client.connect(f"http://127.0.0.1:{port}", transports=["websocket"])
    return client, received


async def test_round_revealed_is_published_exactly_once(two_instances: None, redis: Redis) -> None:
    """두 Pod가 같은 마감을 동시에 보더라도 한 번만 발행된다."""
    on_a, seen_a = await _watch(PORTS[0], "round:revealed")
    on_b, seen_b = await _watch(PORTS[1], "round:revealed")
    try:
        httpx.post(
            f"http://127.0.0.1:{PORTS[0]}/api/join",
            headers={"Cookie": "emoselfie_uid=solo"},
            timeout=5,
        )
        # 접수 마감을 지금으로 당겨 두 Pod의 감시 루프가 동시에 보게 한다
        await redis.hset(keys.room_state(), "collect_deadline", int(time.time() * 1000))

        await asyncio.sleep(4.0)  # 1초 주기 루프가 여러 번 돌 시간

        # 각 클라이언트는 자기 소켓으로 1회씩 받는다 = 발행 1회
        assert len(seen_a) == 1, seen_a
        assert len(seen_b) == 1, seen_b
        assert seen_a[0]["round_id"] == seen_b[0]["round_id"]
    finally:
        await on_a.disconnect()
        await on_b.disconnect()


async def test_revealed_payload_carries_the_topic_and_deadline(
    two_instances: None, redis: Redis
) -> None:
    on_a, seen = await _watch(PORTS[0], "round:revealed")
    try:
        httpx.post(
            f"http://127.0.0.1:{PORTS[0]}/api/join",
            headers={"Cookie": "emoselfie_uid=solo2"},
            timeout=5,
        )
        await redis.hset(keys.room_state(), "collect_deadline", int(time.time() * 1000))
        await asyncio.sleep(3.0)

        assert len(seen) == 1
        payload = seen[0]
        assert set(payload) == {"round_id", "emotion", "submit_deadline", "server_now"}
        assert set(payload["emotion"]) == {"idx", "label", "display", "emoji", "color"}
        assert 0 <= payload["emotion"]["idx"] <= 6
        assert payload["submit_deadline"] > payload["server_now"]
    finally:
        await on_a.disconnect()


async def test_both_instances_agree_on_round_id_and_deadline(
    two_instances: None, redis: Redis
) -> None:
    httpx.post(
        f"http://127.0.0.1:{PORTS[1]}/api/join",
        headers={"Cookie": "emoselfie_uid=solo3"},
        timeout=5,
    )
    await redis.hset(keys.room_state(), "collect_deadline", int(time.time() * 1000))
    await asyncio.sleep(3.0)

    a = httpx.get(f"http://127.0.0.1:{PORTS[0]}/api/state", timeout=5).json()
    b = httpx.get(f"http://127.0.0.1:{PORTS[1]}/api/state", timeout=5).json()

    assert a["phase"] == b["phase"] == "playing"
    assert a["round_id"] == b["round_id"] is not None
    assert a["submit_deadline"] == b["submit_deadline"]
    assert a["emotion"] == b["emotion"] is not None
