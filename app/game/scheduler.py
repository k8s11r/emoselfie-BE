"""마감 감시 루프와 상태 전이 (SPEC 5장·6장).

각 Pod가 1초 주기로 돌지만 **실제 전이는 `lock:transition`을 잡은 Pod만**
수행한다. 락 획득 실패는 정상 흐름이며 조용히 넘어간다 — 다른 Pod가 이미
처리했다는 뜻이다.

락만으로는 부족하다. 락을 잡은 뒤 상태를 **다시 읽어** 조건이 여전히 참인지
확인한다. 그러지 않으면 A가 전이하고 락을 푼 직후 B가 잡아 두 번 전이한다.

`app.state`를 통째로 받는다. `redis`·`redis_bytes`·`settings`·`engine`을
각각 인자로 받으면 테스트가 실행 중인 백그라운드 루프의 `engine`을 나중에
갈아끼울 방법이 없다 — 매 tick마다 `state.engine`을 다시 읽어야 startup 이후
주입도 반영된다(realtime/server.py의 `bind_app_state`와 같은 이유).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from typing import Any

from redis.asyncio import Redis

from app.clock import now_ms
from app.config import Settings
from app.game.emotions import EMOTION_COUNT, emotion_at
from app.game.result import build_round_result
from app.game.scoring import Submission, SubmissionStatus, rank_submissions
from app.game.state import Phase
from app.inference.engine import EmotionEngine
from app.realtime import events
from app.store import keys
from app.store import round as round_store
from app.store.lock import try_lock
from app.store.room import RoomSnapshot, read_snapshot

logger = logging.getLogger(__name__)

TRANSITION_LOCK = "transition"
TICK_INTERVAL_SEC = 1.0

# 개별 제출 채점 락 TTL. 추론 타임아웃(엔진 쪽 상수, 기본 5초)보다 여유 있게
# 잡는다 — 이 락은 lock:transition과 달리 채점이 끝날 때까지 쥐고 있어야 한다.
SCORE_LOCK_TTL_MS = 8000


def should_start_round(snapshot: RoomSnapshot, *, now: int, capacity: int) -> bool:
    """`collecting → playing` 판정.

    정원 충족 / 접수 마감 두 경로다. "즉시 시작"은 `/api/start`가 마감 시각을
    당겨서 이 판정에 합류시킨다 — 전이 경로를 하나로 유지하기 위해서다.
    """
    if snapshot.phase != Phase.COLLECTING or snapshot.participant_count == 0:
        return False
    if snapshot.participant_count >= capacity:
        return True
    return snapshot.collect_deadline is not None and now >= snapshot.collect_deadline


async def should_start_scoring(redis: Redis, snapshot: RoomSnapshot, now: int) -> bool:
    """`playing → scoring` 판정. 전원 제출 또는 제출 마감 두 경로다.

    "전원 제출"은 참가자 전원이 `round:{id}:submissions`에 항목을 갖는 것을
    뜻한다. 값(성공·실패)은 상관없다 — 시도했는지만 본다.
    """
    if snapshot.phase != Phase.PLAYING or not snapshot.round_id:
        return False
    if snapshot.submit_deadline is not None and now >= snapshot.submit_deadline:
        return True
    if not snapshot.participants:
        return False
    submitted = await round_store.submitted_uuids(redis, snapshot.round_id)
    return all(p.uuid in submitted for p in snapshot.participants)


def should_reset(snapshot: RoomSnapshot, *, now: int) -> bool:
    """`result → idle` 판정. 결과 표시 시간이 끝나면 자동으로 되돌아간다."""
    return (
        snapshot.phase == Phase.RESULT
        and snapshot.result_deadline is not None
        and now >= snapshot.result_deadline
    )


async def should_start_result(redis: Redis, snapshot: RoomSnapshot) -> bool:
    """`scoring → result` 판정. 대기(`pending`) 중인 제출이 하나도 없어야 한다.

    SPEC 16장 미결 항목 — 현재는 상한 없이 "전원 채점 완료"로만 전이한다.
    """
    if snapshot.phase != Phase.SCORING or not snapshot.round_id:
        return False
    records = await round_store.read_records(redis, snapshot.round_id)
    if not records:
        return False
    return not any(r.status == SubmissionStatus.PENDING for r in records.values())


async def reset_room(redis: Redis, round_id: str | None) -> None:
    """`round:{id}:*`를 명시적으로 지우고 `room:*`을 초기화한다.

    TTL 만료에 의존하지 않는다(SPEC 6장) — 결과 화면을 보던 클라이언트가
    떠난 뒤에도 이미지가 남아 있으면 안 된다(F-4). 관리자 리셋(강제, 락 없음)과
    자동 리셋(스케줄러, 락 보호) 양쪽이 이 함수를 공유한다.
    """
    if round_id:
        pattern = keys.round_scan_pattern(round_id)
        # SCAN은 값이 아니라 키 이름만 본다. 제출 기록(해시)과 이미지(bytes
        # 문자열)가 서로 다른 클라이언트로 쓰였어도 같은 물리 DB에 있어 이
        # 클라이언트 하나로 전부 찾아 지울 수 있다.
        async for key in redis.scan_iter(match=pattern):
            await redis.delete(key)

    await redis.delete(keys.room_state(), keys.room_participants(), keys.room_slots())


def new_round_id(now: int) -> str:
    """시간 순으로 정렬되는 라운드 id. 로그에서 순서를 읽을 수 있게 한다."""
    return f"r_{now:013d}{secrets.token_hex(4)}"


async def _start_round(redis: Redis, settings: Settings, snapshot: RoomSnapshot) -> None:
    now = now_ms()
    round_id = new_round_id(now)
    emotion_idx = secrets.randbelow(EMOTION_COUNT)
    submit_deadline = now + settings.submit_window_sec * 1000

    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": Phase.PLAYING.value,
            "round_id": round_id,
            "emotion_idx": emotion_idx,
            "submit_deadline": submit_deadline,
            # collecting에서 쓰인 값이 남아 있으면 안 된다 — HSET은 언급하지
            # 않은 필드를 지우지 않으므로 명시적으로 비운다 (SPEC 9장:
            # "각 *_deadline은 해당 단계가 아니면 null이다").
            "collect_deadline": "",
        },
    )
    await redis.expire(keys.room_state(), keys.ROOM_TTL_SEC)

    await events.publish_round_revealed(
        _sio(),
        round_id=round_id,
        emotion=emotion_at(emotion_idx),
        submit_deadline=submit_deadline,
    )
    await events.publish_room_state(_sio(), redis, settings.room_capacity)


async def _start_scoring(redis: Redis, settings: Settings, snapshot: RoomSnapshot) -> None:
    """제출을 시도조차 하지 않은 참가자를 `missed`로 기록하고 `scoring`으로 전이한다."""
    assert snapshot.round_id is not None
    submitted = await round_store.submitted_uuids(redis, snapshot.round_id)
    now = now_ms()
    for p in snapshot.participants:
        if p.uuid not in submitted:
            await round_store.put_record(
                redis,
                snapshot.round_id,
                p.uuid,
                round_store.SubmissionRecord(submitted_at=now, status=SubmissionStatus.MISSED),
            )

    await redis.hset(
        keys.room_state(),
        mapping={
            "phase": Phase.SCORING.value,
            # playing에서 쓰인 값이다. scoring에서는 더 이상 유효하지 않다.
            "submit_deadline": "",
        },
    )
    await redis.expire(keys.room_state(), keys.ROOM_TTL_SEC)
    await events.publish_room_state(_sio(), redis, settings.room_capacity)


async def _score_pending(
    redis: Redis, redis_bytes: Redis, engine: EmotionEngine | None, round_id: str
) -> None:
    """대기 중인 제출을 채점한다.

    `lock:transition`을 쓰지 않는다 — 세마포어 2·타임아웃 5초면 4명 기준
    최악 10초까지 걸릴 수 있는데(SPEC 16장), 그 락의 TTL은 5초라 쥐고
    기다리면 다른 Pod가 만료된 락을 새로 잡고 같은 작업을 또 시작한다.

    대신 제출 하나마다 짧은 락으로 중복을 줄인다. 완전히 막지는 못해도,
    같은 이미지를 같은 엔진에 두 번 넣는 것은 낭비일 뿐 결과가 갈리지
    않으므로 안전하다.
    """
    if engine is None:
        return  # SKIP_MODEL_LOAD 등으로 엔진이 없다. 다음 tick에서 다시 본다.

    records = await round_store.read_records(redis, round_id)
    pending = [uuid for uuid, r in records.items() if r.status == SubmissionStatus.PENDING]

    for uuid in pending:
        async with try_lock(redis, f"score:{round_id}:{uuid}", ttl_ms=SCORE_LOCK_TTL_MS) as got:
            if not got:
                continue  # 다른 Pod가 채점 중이다.

            current = (await round_store.read_records(redis, round_id)).get(uuid)
            if current is None or current.status != SubmissionStatus.PENDING:
                continue  # 그사이 다른 Pod가 이미 끝냈다.

            image = await round_store.get_image(redis_bytes, round_id, uuid)
            if image is None:
                # TTL이 지났거나 어떤 이유로든 이미지가 없다. failed로 본다.
                await round_store.put_record(
                    redis,
                    round_id,
                    uuid,
                    current.model_copy(update={"status": SubmissionStatus.FAILED}),
                )
                continue

            prediction = await engine.predict(image)
            await round_store.put_record(
                redis,
                round_id,
                uuid,
                current.model_copy(
                    update={
                        "status": SubmissionStatus(prediction.status),
                        "probs": prediction.probs,
                    }
                ),
            )


async def _finalize_round(redis: Redis, settings: Settings, snapshot: RoomSnapshot) -> None:
    assert snapshot.round_id is not None and snapshot.emotion_idx is not None
    records = await round_store.read_records(redis, snapshot.round_id)
    now = now_ms()

    submissions = [
        Submission(
            participant_id=p.participant_id,
            uuid=p.uuid,
            submitted_at=(records[p.uuid].submitted_at if p.uuid in records else now),
            status=(records[p.uuid].status if p.uuid in records else SubmissionStatus.MISSED),
            probs=(records[p.uuid].probs if p.uuid in records else None),
        )
        for p in snapshot.participants
    ]
    ranking = rank_submissions(submissions, snapshot.emotion_idx)

    # 순위·표시 점수를 제출 기록에 되먹인다. GET .../results가 호출될 때마다
    # 다시 정렬하지 않고 이 값을 그대로 읽는다.
    for entry in ranking.ranked:
        record = records[entry.uuid]
        await round_store.put_record(
            redis,
            snapshot.round_id,
            entry.uuid,
            record.model_copy(update={"target_score": entry.target_score, "rank": entry.rank}),
        )

    result_deadline = now + settings.result_window_sec * 1000
    await redis.hset(
        keys.room_state(),
        mapping={"phase": Phase.RESULT.value, "result_deadline": result_deadline},
    )
    await redis.expire(keys.room_state(), keys.ROOM_TTL_SEC)

    payload = build_round_result(
        round_id=snapshot.round_id,
        emotion_idx=snapshot.emotion_idx,
        result_deadline=result_deadline,
        server_now=now,
        ranked=ranking.ranked,
        excluded=ranking.excluded,
        viewer_uuid=None,  # 브로드캐스트라 개인화하지 않는다 (SPEC 10장)
    )
    await events.publish_round_finalized(_sio(), payload)
    await events.publish_room_state(_sio(), redis, settings.room_capacity)


def _sio():
    # 순환 임포트를 피하려고 호출 시점에 가져온다.
    from app.realtime.server import sio

    return sio


async def tick(state: Any) -> None:
    """한 번의 감시. 조건이 맞으면 락을 잡고 전이한다.

    세 판정(라운드 시작·채점 시작·결과 확정) 중 하나만 그 tick에서 처리하고
    돌아간다. 다음 tick(1초 뒤, 또는 join·start 직후 즉시 호출)이 이어간다.
    채점 작업(`_score_pending`)만 예외로, 락 없이 매 tick 수행한다.
    """
    redis: Redis = state.redis
    redis_bytes: Redis = state.redis_bytes
    settings: Settings = state.settings
    engine: EmotionEngine | None = state.engine

    snapshot = await read_snapshot(redis)
    now = now_ms()

    if should_start_round(snapshot, now=now, capacity=settings.room_capacity):
        async with try_lock(redis, TRANSITION_LOCK) as got:
            if got:
                fresh = await read_snapshot(redis)
                if should_start_round(fresh, now=now_ms(), capacity=settings.room_capacity):
                    await _start_round(redis, settings, fresh)
        return

    if await should_start_scoring(redis, snapshot, now):
        async with try_lock(redis, TRANSITION_LOCK) as got:
            if got:
                fresh = await read_snapshot(redis)
                if await should_start_scoring(redis, fresh, now_ms()):
                    await _start_scoring(redis, settings, fresh)
        return

    if snapshot.phase == Phase.SCORING and snapshot.round_id:
        await _score_pending(redis, redis_bytes, engine, snapshot.round_id)

    if await should_start_result(redis, snapshot):
        async with try_lock(redis, TRANSITION_LOCK) as got:
            if got:
                fresh = await read_snapshot(redis)
                if await should_start_result(redis, fresh):
                    await _finalize_round(redis, settings, fresh)
        return

    if should_reset(snapshot, now=now):
        async with try_lock(redis, TRANSITION_LOCK) as got:
            if got:
                fresh = await read_snapshot(redis)
                if should_reset(fresh, now=now_ms()):
                    await reset_room(redis, fresh.round_id)
                    await events.publish_room_reset(_sio(), reason="auto")
                    await events.publish_room_state(_sio(), redis, settings.room_capacity)


async def run_loop(state: Any) -> None:
    """각 Pod가 1초 주기로 돈다. 전이는 락으로 1회만 일어난다."""
    while True:
        try:
            await tick(state)
        except asyncio.CancelledError:
            raise
        except Exception:
            # 한 번의 실패로 루프가 멎으면 방이 영영 전이하지 않는다.
            logger.exception("마감 감시 tick 실패")
        await asyncio.sleep(TICK_INTERVAL_SEC)


def start(state: Any) -> asyncio.Task:
    return asyncio.create_task(run_loop(state))


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
