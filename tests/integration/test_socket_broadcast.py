"""Socket.IO 멀티 인스턴스 전파 (SPEC 10장·15장).

서로 다른 Pod에 붙은 참가자가 같은 방 상태를 보는지가 이 프로젝트의 성공
기준이다. 인스턴스 1개로는 검증되지 않으므로 8001·8002를 실제로 띄운다.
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

pytestmark = [pytest.mark.integration, pytest.mark.multiinstance]

PORTS = (8101, 8102)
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


async def _collect(port: int, uuid: str) -> tuple[socketio.AsyncClient, list[dict]]:
    received: list[dict] = []
    client = socketio.AsyncClient()

    @client.on("room:state")
    def _(payload: dict) -> None:
        received.append(payload)

    await client.connect(
        f"http://127.0.0.1:{port}",
        transports=["websocket"],
        headers={"Cookie": f"emoselfie_uid={uuid}"},
    )
    return client, received


async def _wait_until(predicate, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("기대한 이벤트가 오지 않았다")


async def test_room_state_arrives_immediately_on_connect(two_instances: None, redis: Redis) -> None:
    client, received = await _collect(PORTS[0], "sock-a")
    try:
        await _wait_until(lambda: len(received) >= 1)
        assert received[0]["phase"] == "idle"
        assert received[0]["capacity"] == 4
    finally:
        await client.disconnect()


async def test_join_on_one_instance_reaches_a_socket_on_the_other(
    two_instances: None, redis: Redis
) -> None:
    """8001에서 입장하면 8002에 붙은 소켓도 같은 payload를 받는다."""
    on_8102, received = await _collect(PORTS[1], "sock-watcher")
    try:
        await _wait_until(lambda: len(received) >= 1)
        before = len(received)

        httpx.post(
            f"http://127.0.0.1:{PORTS[0]}/api/join",
            headers={"Cookie": "emoselfie_uid=sock-joiner"},
            timeout=5,
        )

        await _wait_until(lambda: len(received) > before)
        latest = received[-1]
        assert latest["phase"] == "collecting"
        assert latest["participant_count"] == 1
        assert latest["collect_deadline"] is not None
    finally:
        await on_8102.disconnect()


async def test_both_instances_report_the_same_state(two_instances: None, redis: Redis) -> None:
    a = httpx.get(f"http://127.0.0.1:{PORTS[0]}/api/state", timeout=5).json()
    b = httpx.get(f"http://127.0.0.1:{PORTS[1]}/api/state", timeout=5).json()

    for field in ("phase", "round_id", "collect_deadline", "submit_deadline", "result_deadline"):
        assert a[field] == b[field], field


async def test_payload_carries_no_per_user_fields(two_instances: None, redis: Redis) -> None:
    # 방 전체 브로드캐스트라 수신자마다 다른 값을 실을 수 없다 (SPEC 10장).
    client, received = await _collect(PORTS[0], "sock-b")
    try:
        await _wait_until(lambda: len(received) >= 1)
        assert set(received[0]) == {
            "phase",
            "participant_count",
            "capacity",
            "collect_deadline",
            "submit_deadline",
            "result_deadline",
            "round_id",
            "server_now",
        }
        assert "me" not in received[0]
        assert "emotion" not in received[0]
    finally:
        await client.disconnect()
