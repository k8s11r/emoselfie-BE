# emoselfie-BE 태스크 목록

**계획 문서** [tasks/plan.md](./plan.md) — 배경·결정 사항·의존 그래프·위험은 그 문서에 있다.
**계약 원본** [SPEC.md](../SPEC.md) · **상위 결정** `emoselfie-DOCS/DECISIONS-MVP.md`

각 태스크는 수직 슬라이스다. 완료 조건은 "코드를 썼다"가 아니라 **검증 명령이 통과했다**이다.

---

## Phase 1 — 기반

- [x] **T1. 프로젝트 뼈대 + 설정 + 헬스체크** (M · 의존 없음)
  - 파일: `requirements.txt`, `ruff.toml`, `pytest.ini`, `.env.example`, `.gitignore`, `app/main.py`, `app/config.py`, `app/api/health.py`
  - 수용 기준
    - [x] `~/.pyenv/versions/3.12.7/bin/python -m venv .venv` — `python --version`이 3.12.7
    - [x] `requirements.txt`가 DECISIONS L-7 고정 버전과 정확히 일치 (mediapipe는 `platform_machine` 마커로 arm64 → 0.10.18 분기)
    - [x] `uvicorn app.main:app --port 8001` 기동
    - [x] `GET /healthz` → 200
    - [x] `GET /readyz` → 503 (모델 미로드 상태)
    - [x] `app/config.py`가 SPEC §5 타이밍 기본값 전부를 환경변수로 노출
  - 검증
    - [x] `pytest tests/unit/test_typing_compat.py -q` — `list[float] | None`이 Pydantic 모델에서 동작 (3.9 회귀 방지용 가드)
    - [x] `ruff check app tests` 클린
    - [x] `curl :8001/healthz`

- [x] **T2. 감정 라벨 상수 + 채점 규칙** (S · 의존 없음 — T1과 병렬 가능)
  - 파일: `app/game/emotions.py`, `app/game/scoring.py`, `tests/unit/test_emotions.py`, `tests/unit/test_scoring.py`
  - 수용 기준
    - [x] 7종 idx·엔진 라벨·표시명·이모지·색이 SPEC §7 표와 정확히 일치 (다른 곳에서 재정의 없음)
    - [x] `target_score` = `probs[emotion_idx] × 100`, 소수 첫째 자리
    - [x] 동점이면 먼저 제출한 쪽이 상위
    - [x] `no_face`·`failed`·`missed`는 순위에서 빠지고 `excluded`로 분리
  - 검증
    - [x] `pytest tests/unit/test_scoring.py tests/unit/test_emotions.py -q` (Redis 불필요)

- [x] **T3. Redis 연결 + 키 네임스페이스 + 분산 락** (S · 의존 T1)
  - 파일: `app/store/keys.py`, `app/store/lock.py`, `app/deps.py`, `tests/integration/test_lock.py`
  - 수용 기준
    - [x] 모든 키에 `emoselfie:` 접두사와 TTL
    - [x] `SET NX PX 5000` 기반 락, 두 클라이언트가 동시에 잡지 못함
    - [x] 소유 토큰이 다르면 해제되지 않음
  - 검증
    - [x] `docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine`
    - [x] `pytest tests/integration/test_lock.py -q`

### ✅ 체크포인트 A — 기반
- [x] 서버 기동, `/healthz` 200
- [x] `ruff check` · `pytest` 클린
- [x] 채점 단위 테스트 통과 (Redis 없이)
- [x] 분산 락 상호배제 통합 테스트 통과

---

## Phase 2 — 입장 경로 (최고 위험 구간)

- [x] **T4. 쿠키 UUID 미들웨어 + `GET /api/state`** (S · 의존 T1·T3)
  - 파일: `app/api/session.py`, `app/deps.py`, 응답 모델, `tests/integration/test_session.py`
  - 수용 기준
    - [x] 쿠키 없으면 UUID v4 발급 — `HttpOnly`, `SameSite=Lax`, `Max-Age=1년`, `Secure`는 `COOKIE_SECURE`로 분기
    - [x] 모든 응답에 `server_now` (epoch ms)
    - [x] **SPEC §9 "방 상태 응답 형태"를 그대로 반환** — `me.{uuid, participant_id, joined, is_first_joiner, submitted}` 포함
    - [x] `emotion`은 `playing` 진입 전까지 `null` (주제가 미리 새어나가지 않음)
    - [x] `round_id`·각 `*_deadline`은 해당 단계가 아니면 `null`
    - [x] `idle` 상태를 정상 반환 (`me.joined=false`, `me.participant_id=null`)
  - 검증
    - [x] `pytest tests/integration/test_session.py -q`
    - [x] `curl -i :8001/api/state` → Set-Cookie 속성 육안 확인

- [x] **T5. 슬롯 Lua + `POST /api/join`** (M · 의존 T3·T4) ← **가장 위험**
  - 파일: `app/store/scripts/acquire_slot.lua`, `app/store/room.py`, `app/api/room.py`, `app/game/state.py`, `tests/integration/test_join_concurrency.py`
  - 수용 기준
    - [x] 슬롯 획득이 **Lua 1회 호출**로 완결 — 앱 코드에 read-then-write 없음
    - [x] 정원 초과 → 409 `ROOM_FULL`
    - [x] `playing` 이후 입장 시도 → 409 `GAME_IN_PROGRESS`
    - [x] 같은 uuid 재입장은 슬롯을 추가 소모하지 않음
    - [x] 첫 입장 시 `idle → collecting` 전이
    - [x] 200 응답이 `/api/state`와 **동일한 본문**(SPEC §9 방 상태 응답) — 첫 입장자는 `me.is_first_joiner=true`
  - 검증
    - [x] `pytest tests/integration/test_join_concurrency.py -q`
    - [x] **동시 5요청 → 정확히 4개만 200**, 나머지 `ROOM_FULL`
    - [x] 같은 uuid 20회 재입장 → 점유 수 1

### ✅ 체크포인트 B — 입장 원자성
- [x] 동시 5요청 → 정확히 4개 성공 (자동 테스트)
- [x] 재입장이 슬롯을 소모하지 않음 (자동 테스트)
- [x] `GET /api/state`가 새로고침 복원에 필요한 필드를 모두 담고 있음

---

## Phase 3 — 실시간 + 상태 머신

- [x] **T6. Socket.IO 서버 + `room:state` 발행** (M · 의존 T5)
  - 파일: `app/realtime/server.py`, `app/realtime/events.py`, `tests/integration/test_socket_broadcast.py`
  - 수용 기준
    - [x] `AsyncServer` + `AsyncRedisManager`, `/socket.io`에 마운트
    - [x] 연결 직후 `room:state` 1회 수신
    - [x] 서버→클라 단방향 — 클라이언트 이벤트 핸들러를 두지 않음
    - [x] 핸드셰이크 쿠키로 uuid 식별
    - [x] **8001에서 join하면 8002에 붙은 소켓도 같은 payload 수신**
  - 검증
    - [x] 8001·8002 동시 기동 후 `pytest tests/integration/test_socket_broadcast.py -q`

- [x] **T7. 접수 창 타이밍 + `POST /api/start`** (S · 의존 T5·T6)
  - 파일: `app/game/state.py`, `app/api/room.py`, `tests/unit/test_collect_window.py`, `tests/integration/test_start.py`
  - 수용 기준
    - [x] 첫 입장 시 `now + COLLECT_WINDOW_SEC(20s)`
    - [x] 입장당 `min(now + EXTEND(5s), first_join + MAX(40s))` — 상한 준수
    - [x] 첫 입장자만 `/api/start` 가능, 아니면 403 `NOT_FIRST_JOINER`
    - [x] `collecting`이 아니면 409 `WRONG_PHASE`
    - [x] 연장은 별도 이벤트 없이 `room:state`의 `collect_deadline` 갱신으로만 표현
  - 검증
    - [x] `pytest tests/unit/test_collect_window.py tests/integration/test_start.py -q`

- [ ] **T8. 마감 감시 루프 + `collecting → playing`** (M · 의존 T6·T7)
  - 파일: `app/game/scheduler.py`, `app/realtime/events.py`, `tests/integration/test_transition_once.py`
  - 수용 기준
    - [ ] 1초 주기 루프, 실제 전이는 `lock:transition`을 잡은 Pod만 수행
    - [ ] 정원 충족 / 즉시 시작 / 접수 마감 셋 다 `playing` 진입
    - [ ] `round_id` 생성 + `submit_deadline = now + SUBMIT_WINDOW_SEC(20s)`
    - [ ] 주제 감정을 7종 중 무작위 1개로 선정해 전원에게 동일 적용
    - [ ] 락 획득 실패는 정상 흐름 — 에러 로그를 남기지 않고 조용히 넘어감
  - 검증
    - [ ] `pytest tests/integration/test_transition_once.py -q`
    - [ ] **두 인스턴스 동시 실행에도 `round:revealed` 정확히 1회**

### ✅ 체크포인트 C — 분산 상태 일관성 (**사람 리뷰 지점**)
- [ ] 8001·8002에 나눠 붙은 클라이언트가 같은 `phase`·`round_id`·마감 시각을 봄
- [ ] `round:revealed`가 인스턴스 수와 무관하게 1회만 발행
- [ ] 접수 창 연장이 상한 40초를 넘지 않음
- [ ] **진행 전 사람 리뷰** — 여기까지가 SPEC §15 성공 기준의 절반

---

## Phase 4 — 제출 + 추론

- [ ] **T9. `EmotionEngine` 인터페이스 + `FakeEngine`** (S · 의존 T1)
  - 파일: `app/inference/engine.py`, `tests/conftest.py`, `tests/unit/test_engine_boundary.py`
  - 수용 기준
    - [ ] `Prediction(status, probs)` + `EmotionEngine` Protocol만 게임 로직에 노출
    - [ ] 게임 로직 어디에도 `torch`·`mediapipe` 임포트가 없음 (테스트로 강제)
    - [ ] `FakeEngine`이 고정 확률 / `no_face` / `failed`를 모두 낼 수 있음
  - 검증
    - [ ] `pytest tests/unit/test_engine_boundary.py -q`

- [ ] **T10. `POST /api/rounds/{round_id}/submissions`** (M · 의존 T5·T8·T9)
  - 파일: `app/api/submission.py`, `app/store/round.py`, `tests/integration/test_submission.py`
  - 수용 기준
    - [ ] **서버 수신 시각**으로 마감 판정 — 클라이언트가 보낸 시각은 로그용으로도 쓰지 않음
    - [ ] 마감 후 → 410 `DEADLINE_PASSED` + `missed` 기록
    - [ ] 중복 제출 → 409 `ALREADY_SUBMITTED`
    - [ ] 10MB 초과 → 본문을 끝까지 읽지 않고 413 `IMAGE_TOO_LARGE`
    - [ ] 디코드 실패 → 400 `INVALID_IMAGE`
    - [ ] 이미지를 Redis에 **TTL 120초**로 저장, 성공 시 202
  - 검증
    - [ ] `pytest tests/integration/test_submission.py -q`
    - [ ] **마감 1ms 후 도착 → 410**

- [ ] **T11. `torch_engine` 실제 구현** (M · 의존 T9 — T10과 병렬 가능)
  - 파일: `app/inference/arch.py`(vendored), `app/inference/torch_engine.py`, `app/inference/face.py`, `tests/unit/test_torch_engine.py`
  - 수용 기준
    - [ ] upstream `model_architectures.py`의 `Bottleneck`/`Conv2dSame`/`ResNet`/`ResNet50` vendoring — MIT 고지 + 출처 주석 보존, `LSTMPyTorch` 제외
    - [ ] 런타임 원격 코드 `exec` 없음, startup 1회 로드 후 `/readyz` 200
    - [ ] 파이프라인이 `p1/femo.py`와 동일: **최대 면적** 얼굴 crop → 224 NEAREST → RGB→BGR → `BGR_MEAN(91.4953, 103.8827, 131.0912)` 감산 → softmax
    - [ ] `/255` 정규화·ImageNet mean/std를 추가하지 않음
    - [ ] **얼굴 미검출 시 원본 폴백 없이 `no_face`**
    - [ ] `run_in_executor` + 세마포어 2, 타임아웃 5초 → `failed`
    - [ ] 가중치 경로는 `EMOTION_MODEL_PATH`·`FACE_DETECTOR_PATH` 우선, 없으면 폴백 다운로드. 가중치를 커밋하지 않음
    - [ ] 예외 메시지·로그에 이미지 바이트·crop·경로 없음
  - 검증
    - [ ] `design/assets/sample-selfie.png` → `Happiness ≈ 0.488` (±0.01)
    - [ ] 확률 7개 합 = 1.0 ± 0.01
    - [ ] 얼굴 없는 이미지 → `no_face`

### ✅ 체크포인트 D — 제출·추론
- [ ] 마감 이후 업로드가 410으로 거부되고 `missed`로 기록됨
- [ ] 실제 엔진이 샘플 사진에서 검증된 확률을 재현
- [ ] 게임 코드에 torch/mediapipe 임포트 없음

---

## Phase 5 — 채점 → 결과 → 리셋

- [ ] **T12. `playing → scoring → result` + `GET /api/rounds/{id}/results`** (M · 의존 T2·T8·T10)
  - 파일: `app/game/scheduler.py`, `app/api/result.py`, `tests/integration/test_finalize_once.py`
  - 수용 기준
    - [ ] 전원 제출 또는 `submit_deadline` 도달 시 `scoring` 진입
    - [ ] 전원 채점 완료 시 `result` + `result_deadline = now + RESULT_WINDOW_SEC(20s)`
    - [ ] `round:finalized` 페이로드가 SPEC §9 결과 응답과 동일 형태
    - [ ] `result`가 아니면 409 `NOT_READY`
    - [ ] 순위 포인트(100/70/50/30)를 부여하지 않음
  - 검증
    - [ ] `pytest tests/integration/test_finalize_once.py -q`
    - [ ] **`round:finalized` 정확히 1회**
    - [ ] 확률 동점 2건 → 먼저 제출한 쪽이 rank 1

- [ ] **T13. `GET /api/rounds/{id}/images/{participant_id}`** (S · 의존 T12)
  - 파일: `app/api/result.py`, `tests/integration/test_image_serving.py`
  - 수용 기준
    - [ ] `image/jpeg` + `Cache-Control: no-store`
    - [ ] TTL 만료·리셋 후 → 404 `IMAGE_GONE`
    - [ ] 결과 응답의 `image_url`과 경로가 일치
  - 검증
    - [ ] `pytest tests/integration/test_image_serving.py -q`

- [ ] **T14. 자동 리셋 + `POST /api/admin/reset`** (S · 의존 T12·T13)
  - 파일: `app/api/admin.py`, `app/game/scheduler.py`, `tests/integration/test_reset.py`
  - 수용 기준
    - [ ] `result_deadline` 도달 시 `idle` 복귀 + `room:reset {reason:"auto"}`
    - [ ] 관리자 호출 시 `{reason:"admin"}`, `X-Admin-Token` 불일치 → 401
    - [ ] `round:{id}:*`를 **명시적 DELETE** — TTL 만료에 의존하지 않음
    - [ ] 리셋 후 이미지 키 조회 시 0건
  - 검증
    - [ ] `pytest tests/integration/test_reset.py -q`
    - [ ] `redis-cli KEYS 'emoselfie:round:*'` → 빈 결과

### ✅ 체크포인트 E — 전 구간
- [ ] `idle → collecting → playing → scoring → result → idle` 한 바퀴 자동 테스트 통과
- [ ] 리셋 후 이미지 키가 사라짐

---

## Phase 6 — 검증·마감

- [ ] **T15. 멀티 인스턴스 수동 E2E + 문서 마감** (M · 의존 T1~T14)
  - 파일: `README.md`, `.env.example`
  - 수용 기준 — SPEC §15 성공 기준 8개를 실제로 체크
    - [ ] 8001·8002 두 인스턴스에 나눠 붙은 참가자가 같은 `phase`·`round_id`·마감 시각을 봄
    - [ ] 동시 5요청 중 정확히 4개만 입장 성공
    - [ ] `round:finalized`가 인스턴스 수와 무관하게 정확히 1회 발행
    - [ ] 마감 이후 업로드가 410으로 거부되고 `missed`로 기록
    - [ ] 결과 응답의 확률 7개 합이 1.0 ± 0.01이고 인덱스가 SPEC §7 표와 일치
    - [ ] 결과 종료 20초 후 `idle` 복귀, 이미지 키 소멸
    - [ ] 서버 재시작 후에도 TTL로 모든 키가 결국 정리됨
    - [ ] **로그 전체를 `grep`해도 이미지 관련 바이트가 나오지 않음**
  - 검증
    - [ ] `pytest --cov=app --cov-report=term-missing`
    - [ ] `ruff check app tests`
    - [ ] 8001·8002 + Redis로 4인 흐름 1회 완주 (수동)

---

## 최종 게이트

SPEC §13이 "회귀하면 게임이 깨진다"고 지정한 5건이 **전부 자동 테스트로 존재할 것**:

- [ ] 동시 5요청 → 정확히 4개만 200, 나머지 `ROOM_FULL` (T5)
- [ ] 같은 uuid 재입장 → 슬롯 추가 소모 없음 (T5)
- [ ] 두 인스턴스 동시 마감 감지 → `round:finalized` 1회만 발행 (T12)
- [ ] 마감 1ms 후 도착한 업로드 → 410 (T10)
- [ ] 확률 동점 2건 → 먼저 제출한 쪽이 rank 1 (T2·T12)

---

## 보고 대상 미결 (임의로 결정하지 않는다)

- SPEC §16 `scoring` 단계 상한 — T12에서 실측 후 필요하면 제안
- 혼자 플레이(최소 인원 1명) 시 결과 화면 자연스러움 — T15 수동 확인
- 컨테이너 빌드(K-6 arm64)에서 3.12 + `mediapipe 0.10.18` 실동작 — 휠 존재는 확인, 동작은 minikube 단계에서 검증
