"""liveness / readiness (SPEC 9장, DECISIONS W-9).

`readyz`는 모델이 로드되기 전까지 503을 낸다. 모델이 준비되지 않은 Pod가
트래픽을 받지 않게 하기 위한 것이다 (BE 가이드 24장).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """프로세스가 살아 있는지만 본다. 모델 상태와 무관하다."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    if not getattr(request.app.state, "model_ready", False):
        return JSONResponse(
            status_code=503,
            content={"code": "MODEL_NOT_LOADED", "message": "model is not loaded yet"},
        )
    return JSONResponse(status_code=200, content={"status": "ready"})
