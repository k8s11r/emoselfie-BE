-- 슬롯 획득 (SPEC 6장 원자성 규칙)
--
-- 정원 확인 → 기존 참가자면 재입장 → 아니면 증가 + 참가자 등록까지를
-- 한 번의 호출로 끝낸다. 애플리케이션 코드에서 read-then-write 하면 여러
-- Pod가 동시에 정원을 확인하고 동시에 증가시켜 정원을 넘긴다.
--
-- KEYS[1] room:state   KEYS[2] room:participants   KEYS[3] room:slots
-- ARGV[1] uuid  ARGV[2] now_ms  ARGV[3] capacity
-- ARGV[4] collect_window_ms     ARGV[5] room_ttl_sec
--
-- 반환: {code, participant_id}  code = OK | ROOM_FULL | GAME_IN_PROGRESS

local state_key, participants_key, slots_key = KEYS[1], KEYS[2], KEYS[3]
local uuid = ARGV[1]
local now = tonumber(ARGV[2])
local capacity = tonumber(ARGV[3])
local collect_window_ms = tonumber(ARGV[4])
local room_ttl_sec = tonumber(ARGV[5])

local phase = redis.call('HGET', state_key, 'phase')
if phase == false then
  phase = 'idle'
end

if phase ~= 'idle' and phase ~= 'collecting' then
  return { 'GAME_IN_PROGRESS', '' }
end

-- 재입장: 슬롯을 추가로 쓰지 않고 원래 자리로 돌아간다 (B-3).
-- 접수 창도 연장하지 않는다 — 새로 들어온 사람이 아니다.
local existing = redis.call('HGET', participants_key, uuid)
if existing ~= false then
  local decoded = cjson.decode(existing)
  return { 'OK', decoded.participant_id }
end

local taken = tonumber(redis.call('GET', slots_key)) or 0
if taken >= capacity then
  return { 'ROOM_FULL', '' }
end

local slot = redis.call('INCR', slots_key)
local participant_id = 'p_' .. slot

redis.call('HSET', participants_key, uuid, cjson.encode({
  participant_id = participant_id,
  joined_at = now,
  disconnected_at = cjson.null,
}))

if phase == 'idle' then
  redis.call('HSET', state_key,
    'phase', 'collecting',
    'first_join_at', now,
    'collect_deadline', now + collect_window_ms)
end

-- 모든 키에 TTL을 둔다. 서버가 죽어도 방이 영구히 잠기지 않아야 한다.
redis.call('EXPIRE', state_key, room_ttl_sec)
redis.call('EXPIRE', participants_key, room_ttl_sec)
redis.call('EXPIRE', slots_key, room_ttl_sec)

return { 'OK', participant_id }
