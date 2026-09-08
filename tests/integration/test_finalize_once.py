"""`playing → scoring → result` 전이와 결과 조회 (SPEC 9장·11장·13장).

단일 인스턴스 파트는 `FakeEngine`을 `app.state.engine`에 주입해 실제
모델 없이 전체 파이프라인을 검증한다. `round:finalized`가 인스턴스 수와
무관하게 1회만 발행되는지는 진짜 프로세스 두 개로 검증한다 — 인스턴스
1개로는 락 경합이 드러나지 않는다.
"""

from __future__ import annotations

import asyncio
import io
import os
import subprocess
import sys
import time
from collections.abc import Iterator

import httpx
import pytest
import socketio
from fastapi.testclient import TestClient
from PIL import Image
from redis.asyncio import Redis

from app.clock import now_ms
from app.inference.engine import Prediction
from app.main import app
from app.store import keys

pytestmark = pytest.mark.integration


def _cookie(uuid: str) -> dict[str, str]:
    return {"Cookie": f"emoselfie_uid={uuid}"}


def _jpeg(fill: tuple[int, int, int]) -> bytes:
    """참가자마다 다른 픽셀 값으로 서로 구분되는 바이트를 만든다."""
    buf = io.BytesIO()
    Image.new("RGB", (48, 48), fill).save(buf, format="JPEG")
    return buf.getvalue()


class _ScriptedEngine:
    """이미지 바이트로 결과를 고른다.

    `_score_pending`이 채점 순서를 보장하지 않으므로(Redis 해시 순회 순서에
    의존하지 않는다), 호출 순서가 아니라 **업로드한 바이트 자체**로 결과를
    매핑해야 참가자별 시나리오(동점·no_face·failed)를 결정적으로 재현할 수
    있다.
    """

    def __init__(self, table: dict[bytes, Prediction]) -> None:
        self._table = table

    async def predict(self, image_bytes: bytes) -> Prediction:
        return self._table[image_bytes]


@pytest.fixture
def client(redis: Redis) -> TestClient:
    assert redis is not None
    with TestClient(app) as c:
        yield c


async def _run_round(
    client: TestClient,
    redis: Redis,
    *,
    uploads: dict[str, bytes],
    engine_table: dict[bytes, Prediction],
    max_wait_sec: float = 6.0,
) -> tuple[str, dict]:
    """참가자를 입장·시작시키고 이미지를 업로드한 뒤 result까지 기다린다."""
    client.app.state.engine = _ScriptedEngine(engine_table)

    first_uuid = next(iter(uploads))
    client.post("/api/join", headers=_cookie(first_uuid))
    for uuid in list(uploads)[1:]:
        client.post("/api/join", headers=_cookie(uuid))
    client.post("/api/start", headers=_cookie(first_uuid))

    state = client.get("/api/state", headers=_cookie(first_uuid)).json()
    round_id = state["round_id"]

    for uuid, data in uploads.items():
        r = client.post(
            f"/api/rounds/{round_id}/submissions",
            headers=_cookie(uuid),
            files={"image": ("s.jpg", data, "image/jpeg")},
        )
        assert r.status_code == 202, r.text

    deadline = time.monotonic() + max_wait_sec
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie(first_uuid)).json()
        if state["phase"] == "result":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"result 단계에 도달하지 못했다: {state}")

    return round_id, state


# --- 단일 인스턴스: 전이·채점·응답 형태 ---


async def test_deadline_fields_are_null_outside_their_own_phase(
    client: TestClient, redis: Redis
) -> None:
    """SPEC 9장: "round_id와 각 *_deadline은 해당 단계가 아니면 null이다".

    collecting에서 쓰인 collect_deadline이 playing 전이 후에도 Redis 해시에
    남아 있으면(HSET은 언급 안 된 필드를 지우지 않는다) 이 계약이 깨진다.
    실제로 FE 통합 검증에서 phase=playing인데 collect_deadline이 null이
    아닌 채로 나온 것이 발견됐다.
    """
    img = _jpeg((40, 41, 42))
    client.app.state.engine = _ScriptedEngine({img: Prediction(status="ok", probs=[1 / 7] * 7)})

    client.post("/api/join", headers=_cookie("u1"))
    collecting_state = client.get("/api/state", headers=_cookie("u1")).json()
    assert collecting_state["phase"] == "collecting"
    assert collecting_state["collect_deadline"] is not None  # 여기서는 있어야 정상

    client.post("/api/start", headers=_cookie("u1"))
    playing_state = client.get("/api/state", headers=_cookie("u1")).json()
    assert playing_state["phase"] == "playing"
    assert playing_state["collect_deadline"] is None, playing_state
    assert playing_state["submit_deadline"] is not None

    round_id = playing_state["round_id"]
    r = client.post(
        f"/api/rounds/{round_id}/submissions",
        headers=_cookie("u1"),
        files={"image": ("s.jpg", img, "image/jpeg")},
    )
    assert r.status_code == 202

    deadline = time.monotonic() + 6.0
    scoring_state = None
    while time.monotonic() < deadline:
        scoring_state = client.get("/api/state", headers=_cookie("u1")).json()
        if scoring_state["phase"] in ("scoring", "result"):
            break
        await asyncio.sleep(0.2)
    assert scoring_state is not None and scoring_state["phase"] in ("scoring", "result")
    assert scoring_state["collect_deadline"] is None, scoring_state
    if scoring_state["phase"] == "scoring":
        assert scoring_state["submit_deadline"] is None, scoring_state

    deadline = time.monotonic() + 6.0
    result_state = None
    while time.monotonic() < deadline:
        result_state = client.get("/api/state", headers=_cookie("u1")).json()
        if result_state["phase"] == "result":
            break
        await asyncio.sleep(0.2)
    assert result_state is not None and result_state["phase"] == "result"
    assert result_state["collect_deadline"] is None, result_state
    assert result_state["submit_deadline"] is None, result_state
    assert result_state["result_deadline"] is not None


async def test_all_submitted_reaches_result(client: TestClient, redis: Redis) -> None:
    img = _jpeg((10, 20, 30))
    round_id, state = await _run_round(
        client,
        redis,
        uploads={"u1": img},
        engine_table={img: Prediction(status="ok", probs=[0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.4])},
    )

    assert state["phase"] == "result"
    assert state["result_deadline"] is not None
    assert state["result_deadline"] > state["server_now"]


async def test_result_deadline_is_now_plus_result_window(client: TestClient, redis: Redis) -> None:
    img = _jpeg((11, 21, 31))
    before = now_ms()
    _, state = await _run_round(
        client,
        redis,
        uploads={"u1": img},
        engine_table={img: Prediction(status="ok", probs=[1 / 7] * 7)},
    )

    # RESULT_WINDOW_SEC 기본값 20초. 채점에 걸린 시간만큼의 오차를 허용한다.
    assert 15_000 <= state["result_deadline"] - before <= 25_000


async def test_results_endpoint_matches_broadcast_shape_fields(
    client: TestClient, redis: Redis
) -> None:
    img = _jpeg((12, 22, 32))
    round_id, _ = await _run_round(
        client,
        redis,
        uploads={"u1": img},
        engine_table={img: Prediction(status="ok", probs=[0.0] * 6 + [1.0])},
    )

    res = client.get(f"/api/rounds/{round_id}/results", headers=_cookie("u1")).json()

    assert set(res) == {
        "round_id",
        "emotion",
        "result_deadline",
        "server_now",
        "ranked",
        "excluded",
    }
    assert res["round_id"] == round_id
    assert set(res["ranked"][0]) == {
        "participant_id",
        "uuid",
        "rank",
        "target_score",
        "probs",
        "image_url",
        "is_me",
    }
    assert res["ranked"][0]["is_me"] is True
    assert res["ranked"][0]["image_url"] == f"/api/rounds/{round_id}/images/p_1"


async def test_get_results_is_409_before_result_phase(client: TestClient, redis: Redis) -> None:
    client.post("/api/join", headers=_cookie("u1"))

    r = client.get("/api/rounds/r_nonexistent/results", headers=_cookie("u1"))

    assert r.status_code == 409
    assert r.json()["code"] == "NOT_READY"


async def test_deadline_reached_without_submission_moves_to_scoring_then_result(
    client: TestClient, redis: Redis
) -> None:
    """제출하지 않은 참가자는 마감 시각에 missed로 채점 없이 넘어간다."""
    client.app.state.engine = _ScriptedEngine({})
    client.post("/api/join", headers=_cookie("u1"))
    client.post("/api/start", headers=_cookie("u1"))

    state = client.get("/api/state", headers=_cookie("u1")).json()
    round_id = state["round_id"]
    await redis.hset(keys.room_state(), "submit_deadline", str(now_ms() - 1))

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie("u1")).json()
        if state["phase"] == "result":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError(f"result에 도달하지 못했다: {state}")

    res = client.get(f"/api/rounds/{round_id}/results", headers=_cookie("u1")).json()
    assert res["ranked"] == []
    assert res["excluded"] == [{"participant_id": "p_1", "uuid": "u1", "status": "missed"}]


async def test_tied_displayed_score_ranks_earlier_submitter_first(
    client: TestClient, redis: Redis
) -> None:
    """0.4881과 0.4884는 둘 다 48.8로 표시된다 — SPEC 11장, T2와 같은 규칙을
    전체 라운드 파이프라인으로 재현한다."""
    early_img = _jpeg((1, 1, 1))
    late_img = _jpeg((2, 2, 2))

    client.app.state.engine = _ScriptedEngine(
        {
            early_img: Prediction(status="ok", probs=[0.0] * 6 + [0.4881]),
            late_img: Prediction(status="ok", probs=[0.0] * 6 + [0.4884]),
        }
    )
    client.post("/api/join", headers=_cookie("early"))
    client.post("/api/join", headers=_cookie("late"))
    client.post("/api/start", headers=_cookie("early"))
    round_id = client.get("/api/state", headers=_cookie("early")).json()["round_id"]

    # 주제 감정은 시작 시 무작위로 뽑힌다(SPEC 5장 C-6). probs가 idx=6(Anger)을
    # 가리키게 짜 뒀으니 실제로도 6이 되도록 고정한다 — 그러지 않으면 이
    # 테스트가 1/7 확률로만 통과하는 flaky 테스트가 된다.
    await redis.hset(keys.room_state(), "emotion_idx", "6")

    # 먼저 제출한 쪽이 early가 되도록 순서를 명시적으로 지킨다.
    r1 = client.post(
        f"/api/rounds/{round_id}/submissions",
        headers=_cookie("early"),
        files={"image": ("e.jpg", early_img, "image/jpeg")},
    )
    assert r1.status_code == 202
    r2 = client.post(
        f"/api/rounds/{round_id}/submissions",
        headers=_cookie("late"),
        files={"image": ("l.jpg", late_img, "image/jpeg")},
    )
    assert r2.status_code == 202

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        state = client.get("/api/state", headers=_cookie("early")).json()
        if state["phase"] == "result":
            break
        await asyncio.sleep(0.3)
    else:
        raise AssertionError("result에 도달하지 못했다")

    res = client.get(f"/api/rounds/{round_id}/results", headers=_cookie("early")).json()
    scores = [(e["participant_id"], e["target_score"], e["rank"]) for e in res["ranked"]]

    assert scores[0][1] == scores[1][1] == 48.8  # 화면 표시는 동점
    assert scores[0][2] == 1  # rank 1
    assert res["ranked"][0]["uuid"] == "early"


async def test_no_face_and_failed_are_excluded_not_ranked(client: TestClient, redis: Redis) -> None:
    ok_img = _jpeg((3, 3, 3))
    no_face_img = _jpeg((4, 4, 4))
    failed_img = _jpeg((5, 5, 5))

    round_id, _ = await _run_round(
        client,
        redis,
        uploads={"ok": ok_img, "nf": no_face_img, "fail": failed_img},
        engine_table={
            ok_img: Prediction(status="ok", probs=[0.0] * 6 + [1.0]),
            no_face_img: Prediction(status="no_face", probs=None),
            failed_img: Prediction(status="failed", probs=None),
        },
    )

    res = client.get(f"/api/rounds/{round_id}/results", headers=_cookie("ok")).json()

    assert [e["participant_id"] for e in res["ranked"]] == ["p_1"]
    excluded_by_status = {e["status"]: e["participant_id"] for e in res["excluded"]}
    assert excluded_by_status == {"no_face": "p_2", "failed": "p_3"}


# --- 멀티 인스턴스: round:finalized 정확히 1회 (SPEC 13장·15장) ---

PORTS = (8107, 8108)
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
def two_instances_real_engine() -> Iterator[None]:
    """실제 엔진으로 띄운다.

    scoring은 SKIP_MODEL_LOAD면 채점을 미루기만 하고 끝나지 않으므로, finalize
    "정확히 1회"를 검증하려면 실제로 finalize까지 가야 한다. 모델·검출기
    가중치는 T11에서 이미 로컬에 캐시되어 있어 기동이 빠르다(~0.5초).
    """
    env = {**os.environ, "REDIS_URL": TEST_REDIS_URL, "SKIP_MODEL_LOAD": "false"}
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
            _wait_healthy(p, timeout=60.0)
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


async def test_round_finalized_is_published_exactly_once(
    two_instances_real_engine: None, redis: Redis
) -> None:
    """`round:finalized` 1회 발행과 "두 인스턴스가 같은 결과를 본다"를 한
    테스트에 묶는다. `redis` 픽스처는 매 테스트 setup에서 DB를 flush하므로
    (`tests/conftest.py`), 별도 테스트로 쪼개면 뒤 테스트가 시작될 때 앞
    테스트가 만든 라운드 상태가 사라진다.
    """
    on_a, seen_a = await _watch(PORTS[0], "round:finalized")
    on_b, seen_b = await _watch(PORTS[1], "round:finalized")
    try:
        httpx.post(
            f"http://127.0.0.1:{PORTS[0]}/api/join",
            headers={"Cookie": "emoselfie_uid=fin-solo"},
            timeout=5,
        )
        # 접수·제출 마감을 모두 지금으로 당겨 곧바로 scoring→result로 가게 한다.
        # 얼굴 없는 이미지라 실제 엔진도 즉시 no_face로 끝난다(추론 지연 없음).
        now = int(time.time() * 1000)
        await redis.hset(keys.room_state(), "collect_deadline", now)
        await asyncio.sleep(1.5)  # collecting → playing
        await redis.hset(keys.room_state(), "submit_deadline", now)

        deadline = time.time() + 15.0
        while time.time() < deadline and len(seen_a) == 0:
            await asyncio.sleep(0.3)

        assert len(seen_a) == 1, seen_a
        assert len(seen_b) == 1, seen_b
        assert seen_a[0]["round_id"] == seen_b[0]["round_id"]
        # 브로드캐스트라 개인화하지 않는다 (SPEC 10장) — 전원 is_me=False.
        assert all(e["is_me"] is False for e in seen_a[0].get("excluded", []) if "is_me" in e)

        a = httpx.get(f"http://127.0.0.1:{PORTS[0]}/api/state", timeout=5).json()
        b = httpx.get(f"http://127.0.0.1:{PORTS[1]}/api/state", timeout=5).json()
        assert a["phase"] == b["phase"] == "result"
        assert a["round_id"] == b["round_id"]

        round_id = a["round_id"]
        ra = httpx.get(
            f"http://127.0.0.1:{PORTS[0]}/api/rounds/{round_id}/results", timeout=5
        ).json()
        rb = httpx.get(
            f"http://127.0.0.1:{PORTS[1]}/api/rounds/{round_id}/results", timeout=5
        ).json()
        assert ra["excluded"] == rb["excluded"]
    finally:
        await on_a.disconnect()
        await on_b.disconnect()
