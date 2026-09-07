"""마감 감시 루프와 상태 전이 (SPEC 5장·6장).

각 Pod가 1초 주기로 돌지만 **실제 전이는 `lock:transition`을 잡은 Pod만**
수행한다. 락 획득 실패는 정상 흐름이며 조용히 넘어간다 — 다른 Pod가 이미
처리했다는 뜻이다.

락만으로는 부족하다. 락을 잡은 뒤 상태를 **다시 읽어** 조건이 여전히 참인지
확인한다. 그러지 않으면 A가 전이하고 락을 푼 직후 B가 잡아 두 번 전이한다.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets

from redis.asyncio import Redis

from app.clock import now_ms
from app.config import Settings
from app.game.emotions import EMOTION_COUNT, emotion_at
from app.game.state import Phase
from app.realtime import events
from app.store import keys
from app.store.lock import try_lock
from app.store.room import RoomSnapshot, read_snapshot

logger = logging.getLogger(__name__)

TRANSITION_LOCK = "transition"
TICK_INTERVAL_SEC = 1.0


def should_start_round(snapshot, *, now: int, capacity: int) -> bool:
    """`collecting → playing` 판정.

    정원 충족 / 접수 마감 두 경로다. "즉시 시작"은 `/api/start`가 마감 시각을
    당겨서 이 판정에 합류시킨다 — 전이 경로를 하나로 유지하기 위해서다.
    """
    if snapshot.phase != Phase.COLLECTING or snapshot.participant_count == 0:
        return False
    if snapshot.participant_count >= capacity:
        return True
    return snapshot.collect_deadline is not None and now >= snapshot.collect_deadline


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


def _sio():
    # 순환 임포트를 피하려고 호출 시점에 가져온다.
    from app.realtime.server import sio

    return sio


async def tick(redis: Redis, settings: Settings) -> None:
    """한 번의 감시. 조건이 맞으면 락을 잡고 전이한다."""
    snapshot = await read_snapshot(redis)
    if not should_start_round(snapshot, now=now_ms(), capacity=settings.room_capacity):
        return

    async with try_lock(redis, TRANSITION_LOCK) as got:
        if not got:
            return  # 다른 Pod가 처리 중이다. 정상 흐름이다.

        # 락을 잡는 사이에 상태가 바뀌었을 수 있다. 다시 읽어 확인한다.
        fresh = await read_snapshot(redis)
        if not should_start_round(fresh, now=now_ms(), capacity=settings.room_capacity):
            return

        await _start_round(redis, settings, fresh)


async def run_loop(redis: Redis, settings: Settings) -> None:
    """각 Pod가 1초 주기로 돈다. 전이는 락으로 1회만 일어난다."""
    while True:
        try:
            await tick(redis, settings)
        except asyncio.CancelledError:
            raise
        except Exception:
            # 한 번의 실패로 루프가 멎으면 방이 영영 전이하지 않는다.
            logger.exception("마감 감시 tick 실패")
        await asyncio.sleep(TICK_INTERVAL_SEC)


def start(redis: Redis, settings: Settings) -> asyncio.Task:
    return asyncio.create_task(run_loop(redis, settings))


async def stop(task: asyncio.Task) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
