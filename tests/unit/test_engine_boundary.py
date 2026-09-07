"""추론 경계 (SPEC 8장, BE 가이드 5장).

게임 로직은 PyTorch를 알지 않는다. `inference/engine.py`가 유일한 접점이다.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from app.inference.engine import EmotionEngine, FakeEngine, Prediction

GAME_DIRS = ["app/game", "app/api", "app/store", "app/realtime"]
FORBIDDEN = {"torch", "torchvision", "mediapipe", "numpy", "PIL"}


def _imported_top_modules(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_game_layers_never_import_ml_libraries() -> None:
    offenders = {}
    for d in GAME_DIRS:
        for path in pathlib.Path(d).rglob("*.py"):
            bad = _imported_top_modules(path) & FORBIDDEN
            if bad:
                offenders[str(path)] = sorted(bad)

    assert not offenders, f"게임 로직이 ML 라이브러리를 직접 임포트한다: {offenders}"


def test_prediction_accepts_only_the_three_statuses() -> None:
    for status in ("ok", "no_face", "failed"):
        assert Prediction(status=status, probs=None).status == status

    with pytest.raises(ValueError):
        Prediction(status="maybe", probs=None)


def test_ok_prediction_carries_seven_probabilities() -> None:
    p = Prediction(status="ok", probs=[1 / 7] * 7)

    assert p.probs is not None
    assert len(p.probs) == 7
    assert abs(sum(p.probs) - 1.0) < 0.01


def test_prediction_rejects_a_wrong_length_distribution() -> None:
    with pytest.raises(ValueError):
        Prediction(status="ok", probs=[0.5, 0.5])


def test_fake_engine_satisfies_the_protocol() -> None:
    assert isinstance(FakeEngine(), EmotionEngine)


async def test_fake_engine_returns_the_configured_distribution() -> None:
    engine = FakeEngine(probs=[0.0, 0.9, 0.0, 0.1, 0.0, 0.0, 0.0])

    result = await engine.predict(b"whatever")

    assert result.status == "ok"
    assert result.probs[1] == 0.9


async def test_fake_engine_can_report_no_face() -> None:
    result = await FakeEngine(status="no_face").predict(b"whatever")

    assert result.status == "no_face"
    assert result.probs is None


async def test_fake_engine_can_report_failure() -> None:
    result = await FakeEngine(status="failed").predict(b"whatever")

    assert result.status == "failed"
    assert result.probs is None


async def test_fake_engine_can_cycle_through_scripted_results() -> None:
    # 4명 채점처럼 참가자마다 다른 결과가 필요한 경우
    engine = FakeEngine(
        script=[
            Prediction(status="ok", probs=[0.0, 0.5, 0.0, 0.5, 0.0, 0.0, 0.0]),
            Prediction(status="no_face", probs=None),
        ]
    )

    assert (await engine.predict(b"a")).status == "ok"
    assert (await engine.predict(b"b")).status == "no_face"
    assert (await engine.predict(b"c")).status == "ok"  # 순환
