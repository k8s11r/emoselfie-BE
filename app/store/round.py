"""라운드·제출·이미지 (SPEC 6장).

이미지는 **결과 표시용으로만** Redis에 TTL 120초로 둔다(F-1). 영구 저장소에는
어떤 경우에도 쓰지 않고, 라운드 종료·리셋 시 명시적으로 삭제한다.
"""

from __future__ import annotations

import json

from pydantic import BaseModel
from redis.asyncio import Redis

from app.game.scoring import SubmissionStatus
from app.store import keys


class SubmissionRecord(BaseModel):
    submitted_at: int  # epoch ms, 서버 수신 시각
    status: SubmissionStatus
    probs: list[float] | None = None
    target_score: float | None = None
    rank: int | None = None


async def has_entry(redis: Redis, round_id: str, uuid: str) -> bool:
    return bool(await redis.hexists(keys.round_submissions(round_id), uuid))


async def put_record(redis: Redis, round_id: str, uuid: str, record: SubmissionRecord) -> None:
    key = keys.round_submissions(round_id)
    await redis.hset(key, uuid, record.model_dump_json())
    await redis.expire(key, keys.ROUND_TTL_SEC)


async def read_records(redis: Redis, round_id: str) -> dict[str, SubmissionRecord]:
    raw = await redis.hgetall(keys.round_submissions(round_id))
    return {uuid: SubmissionRecord(**json.loads(blob)) for uuid, blob in (raw or {}).items()}


async def put_image(redis_bytes: Redis, round_id: str, uuid: str, data: bytes) -> None:
    """TTL 120초. 만료에만 의존하지 않고 리셋 시 명시적으로도 지운다."""
    await redis_bytes.set(keys.round_image(round_id, uuid), data, ex=keys.IMAGE_TTL_SEC)


async def get_image(redis_bytes: Redis, round_id: str, uuid: str) -> bytes | None:
    return await redis_bytes.get(keys.round_image(round_id, uuid))
