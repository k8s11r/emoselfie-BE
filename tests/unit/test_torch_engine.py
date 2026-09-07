"""실제 추론 엔진 (SPEC 7장·8장).

`p1/femo.py`가 입증한 파이프라인을 그대로 재현하는지 본다. 검증 기준값은
DECISIONS 8장의 샘플 추론 결과다.
"""

from __future__ import annotations

import asyncio
import io
import pathlib

import pytest

SAMPLE = pathlib.Path(
    "/Users/asecdycom/project/p1/workspace/emoselfie-DOCS/design/assets/sample-selfie.png"
)

# 엔진은 asyncio.Semaphore를 들고 있고 모델 로드가 비싸서 모듈당 1개만 만든다.
# 테스트마다 이벤트 루프가 갈리면 그 세마포어가 이전 루프에 묶여 멎는다.
# 운영은 프로세스당 루프 하나·엔진 하나이므로 테스트도 그 형태로 맞춘다.
pytestmark = [pytest.mark.slow, pytest.mark.asyncio(loop_scope="module")]


@pytest.fixture(scope="module")
def engine():
    from app.inference.torch_engine import TorchEmotionEngine

    e = TorchEmotionEngine()
    e.load()
    yield e
    e.close()  # 닫지 않으면 pytest 프로세스가 종료되지 않는다


def _blank_jpeg(size=(256, 256)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (200, 200, 200)).save(buf, format="JPEG")
    return buf.getvalue()


@pytest.mark.skipif(not SAMPLE.exists(), reason="샘플 사진 없음")
async def test_reproduces_the_verified_sample_result(engine) -> None:
    result = await engine.predict(SAMPLE.read_bytes())

    assert result.status == "ok"
    assert abs(result.probs[1] - 0.488) <= 0.01, f"Happiness={result.probs[1]}"


@pytest.mark.skipif(not SAMPLE.exists(), reason="샘플 사진 없음")
async def test_probabilities_sum_to_one(engine) -> None:
    result = await engine.predict(SAMPLE.read_bytes())

    assert len(result.probs) == 7
    assert abs(sum(result.probs) - 1.0) <= 0.01


async def test_image_without_a_face_reports_no_face(engine) -> None:
    # E-6: 원본 전체로 재분석하는 폴백을 쓰지 않는다.
    result = await engine.predict(_blank_jpeg())

    assert result.status == "no_face"
    assert result.probs is None


async def test_undecodable_bytes_report_failed_not_a_crash(engine) -> None:
    result = await engine.predict(b"definitely not an image")

    assert result.status == "failed"
    assert result.probs is None


async def test_concurrency_is_capped_at_two(engine) -> None:
    # SPEC 8장: 세마포어 2. 추론이 이벤트 루프와 다른 요청을 막지 않아야 한다.
    import app.inference.torch_engine as te

    assert te.MAX_CONCURRENT_INFERENCE == 2
    assert engine._get_semaphore()._value == 2


@pytest.mark.skipif(not SAMPLE.exists(), reason="샘플 사진 없음")
async def test_parallel_predictions_all_succeed(engine) -> None:
    data = SAMPLE.read_bytes()

    results = await asyncio.gather(*(engine.predict(data) for _ in range(4)))

    assert all(r.status == "ok" for r in results)
    assert len({tuple(r.probs) for r in results}) == 1  # 결정적이어야 한다


async def test_timeout_yields_failed(engine, monkeypatch) -> None:
    import app.inference.torch_engine as te

    monkeypatch.setattr(te, "INFERENCE_TIMEOUT_SEC", 0.001)

    def _slow(_: bytes):
        import time

        time.sleep(0.5)
        return [1 / 7] * 7

    monkeypatch.setattr(engine, "_infer_sync", _slow)

    result = await engine.predict(_blank_jpeg())

    assert result.status == "failed"
