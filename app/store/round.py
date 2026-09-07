"""라운드·제출·이미지 (SPEC 6장).

이미지는 **결과 표시용으로만** Redis에 TTL 120초로 둔다(F-1). 영구 저장소에는
어떤 경우에도 쓰지 않고, 라운드 종료·리셋 시 명시적으로 삭제한다.
"""

from __future__ import annotations

import json

from pydantic import BaseModel
from redis.asyncio import Redis

from app.game.scoring import ExcludedEntry, RankedEntry, SubmissionStatus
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


async def submitted_uuids(redis: Redis, round_id: str) -> set[str]:
    """제출을 시도한 참가자 uuid 집합 (성공이든 늦어서 missed로 기록됐든).

    `playing → scoring` 판정("전원 제출")에 쓴다. 값을 읽지 않고 필드
    이름만 필요하므로 HKEYS로 충분하다.
    """
    return set(await redis.hkeys(keys.round_submissions(round_id)))


def entries_from_records(
    participants: list, records: dict[str, SubmissionRecord]
) -> tuple[list[RankedEntry], list[ExcludedEntry]]:
    """저장된 rank·target_score로 순위/제외 목록을 재구성한다.

    채점 완료(finalize) 시점에 `rank_submissions`가 계산한 값을 제출 기록에
    되먹인 것을 그대로 읽는다. `GET .../results`가 호출될 때마다 다시
    정렬하지 않는다 — 정렬 로직은 `app/game/scoring.py`에 단 한 곳뿐이다.
    """
    ranked: list[RankedEntry] = []
    excluded: list[ExcludedEntry] = []

    for p in participants:
        record = records.get(p.uuid)
        if record is None:
            continue
        if record.rank is not None and record.target_score is not None and record.probs:
            ranked.append(
                RankedEntry(
                    participant_id=p.participant_id,
                    uuid=p.uuid,
                    rank=record.rank,
                    target_score=record.target_score,
                    probs=record.probs,
                )
            )
        else:
            excluded.append(
                ExcludedEntry(participant_id=p.participant_id, uuid=p.uuid, status=record.status)
            )

    ranked.sort(key=lambda e: e.rank)
    return ranked, excluded
