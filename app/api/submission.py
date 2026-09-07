"""이미지 업로드 (SPEC 9장, BE 가이드 10장).

**마감 판정은 본문을 읽기 전에 끝난다.** 서버가 요청을 받기 시작한 시각을
기준으로 하고, 업로드가 완료된 시각을 제출 시각으로 쓰지 않는다. 클라이언트가
보낸 시각은 어떤 판단에도 쓰지 않는다.
"""

from __future__ import annotations

from fastapi import APIRouter, Request, Response, UploadFile

from app.api.errors import GameError
from app.clock import now_ms
from app.deps import RedisBytesDep, RedisDep, UuidDep
from app.game.scoring import SubmissionStatus
from app.game.state import Phase
from app.inference.image import is_decodable
from app.store import round as round_store
from app.store.room import read_snapshot

router = APIRouter(prefix="/api")


@router.post("/rounds/{round_id}/submissions", status_code=202)
async def submit(
    round_id: str,
    request: Request,
    image: UploadFile,
    uuid: UuidDep,
    redis: RedisDep,
    redis_bytes: RedisBytesDep,
) -> Response:
    received_at = now_ms()
    settings = request.app.state.settings
    snapshot = await read_snapshot(redis)

    if snapshot.find(uuid) is None:
        raise GameError(403, "NOT_A_PARTICIPANT", "not a participant of this round")

    # 마감·라운드 검증을 본문 처리보다 먼저 한다.
    late = (
        snapshot.phase != Phase.PLAYING
        or snapshot.round_id != round_id
        or snapshot.submit_deadline is None
        or received_at > snapshot.submit_deadline
    )
    if late:
        # 마감을 넘긴 참가자는 미제출로 기록한다. 이미지는 저장하지 않는다.
        if snapshot.round_id == round_id and not await round_store.has_entry(redis, round_id, uuid):
            await round_store.put_record(
                redis,
                round_id,
                uuid,
                round_store.SubmissionRecord(
                    submitted_at=received_at, status=SubmissionStatus.MISSED
                ),
            )
        raise GameError(410, "DEADLINE_PASSED", "submission window is closed")

    if await round_store.has_entry(redis, round_id, uuid):
        # D-2: 확정된 제출은 교체할 수 없다.
        raise GameError(409, "ALREADY_SUBMITTED", "already submitted this round")

    data = await _read_capped(image, settings.max_upload_bytes)

    if not is_decodable(data):
        raise GameError(400, "INVALID_IMAGE", "image could not be decoded")

    await round_store.put_image(redis_bytes, round_id, uuid, data)
    await round_store.put_record(
        redis,
        round_id,
        uuid,
        round_store.SubmissionRecord(submitted_at=received_at, status=SubmissionStatus.PENDING),
    )

    return Response(status_code=202)


async def _read_capped(image: UploadFile, limit: int) -> bytes:
    """상한을 넘으면 남은 본문을 읽지 않고 즉시 거부한다.

    Content-Length는 신뢰하지 않고 실제로 읽은 양으로 판단한다. 헤더는
    클라이언트가 보내는 값이다.
    """
    chunks: list[bytes] = []
    total = 0
    while chunk := await image.read(64 * 1024):
        total += len(chunk)
        if total > limit:
            raise GameError(413, "IMAGE_TOO_LARGE", "image exceeds the size limit")
        chunks.append(chunk)
    return b"".join(chunks)
