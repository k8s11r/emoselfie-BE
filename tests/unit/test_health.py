"""SPEC 9장의 healthz / readyz 계약."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture()
def client() -> TestClient:
    with TestClient(app) as c:
        yield c


def test_healthz_returns_200_regardless_of_model_state(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200


def test_readyz_returns_503_until_model_is_loaded(client: TestClient) -> None:
    # 모델이 로드되기 전 Pod는 트래픽을 받으면 안 된다 (BE 가이드 24장).
    app.state.model_ready = False
    assert client.get("/readyz").status_code == 503


def test_readyz_returns_200_once_model_is_loaded(client: TestClient) -> None:
    app.state.model_ready = True
    try:
        assert client.get("/readyz").status_code == 200
    finally:
        app.state.model_ready = False
