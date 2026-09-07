"""결과 조회와 결과 사진 서빙 (SPEC 9장)."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.api.errors import GameError
from app.clock import now_ms
from app.deps import RedisBytesDep, RedisDep, UuidDep
from app.game.result import RoundResult, build_round_result
from app.game.state import Phase
from app.store import round as round_store
from app.store.room import read_snapshot

router = APIRouter(prefix="/api")


@router.get("/rounds/{round_id}/results", response_model=RoundResult)
async def get_results(round_id: str, uuid: UuidDep, redis: RedisDep) -> RoundResult:
    """결과 목록. `result` 단계이고 요청한 라운드가 현재 라운드일 때만 응답한다.

    미제출자를 결과에서 걸러내는 것은 클라이언트가 아니라 여기서 한다
    (BE 가이드 13장) — `entries_from_records`가 `rank`가 없는 참가자를 전부
    `excluded`로 돌려준다.
    """
    snapshot = await read_snapshot(redis)

    if snapshot.phase != Phase.RESULT or snapshot.round_id != round_id:
        raise GameError(409, "NOT_READY", "results are not ready")

    assert snapshot.emotion_idx is not None and snapshot.result_deadline is not None

    records = await round_store.read_records(redis, round_id)
    ranked, excluded = round_store.entries_from_records(snapshot.participants, records)

    return build_round_result(
        round_id=round_id,
        emotion_idx=snapshot.emotion_idx,
        result_deadline=snapshot.result_deadline,
        server_now=now_ms(),
        ranked=ranked,
        excluded=excluded,
        viewer_uuid=uuid,
    )


@router.get("/rounds/{round_id}/images/{participant_id}")
async def get_image(
    round_id: str, participant_id: str, redis: RedisDep, redis_bytes: RedisBytesDep
) -> Response:
    """결과 사진 바이트. 전원의 사진을 공개한다 (DECISIONS F-2) — 본인 것만이
    아니다.

    이미지는 결과 표시용으로만 TTL 120초로 둔다(F-1). 만료했든, 리셋(T14)으로
    명시 삭제됐든, 요청한 round_id가 더 이상 현재 라운드가 아니든 결과는
    같다 — 404 `IMAGE_GONE`. 어느 경로로 사라졌는지 클라이언트가 구분할 필요는
    없다.
    """
    snapshot = await read_snapshot(redis)
    if snapshot.round_id != round_id:
        raise GameError(404, "IMAGE_GONE", "image is no longer available")

    participant = next(
        (p for p in snapshot.participants if p.participant_id == participant_id), None
    )
    if participant is None:
        raise GameError(404, "IMAGE_GONE", "image is no longer available")

    data = await round_store.get_image(redis_bytes, round_id, participant.uuid)
    if data is None:
        raise GameError(404, "IMAGE_GONE", "image is no longer available")

    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
