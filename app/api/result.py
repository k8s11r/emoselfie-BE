"""결과 조회 (SPEC 9장).

결과 사진 서빙(`GET .../images/{participant_id}`)은 T13에서 이 파일에 더한다.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.errors import GameError
from app.clock import now_ms
from app.deps import RedisDep, UuidDep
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
