# 구현 계획: emoselfie-BE (MVP 1라운드 게임 서버)

## Context

`emoselfie-BE` 저장소는 지금 `README.md`와 `SPEC.md`만 있는 빈 상태다. 상위 결정 문서(`emoselfie-DOCS/DECISIONS-MVP.md`)와 구현 계약(`SPEC.md`)은 확정되어 있고, FE(`emoselfie-FE/SPEC.md`)는 이 저장소가 소유한 HTTP·Socket.IO 계약을 소비하는 쪽으로 이미 작성되어 있다. 즉 **계약은 정해졌고 구현만 없다.**

만들 것은 DB 없이 Redis만으로 방·라운드·제출·이미지를 관리하는 1라운드 셀카 감정 게임 서버다. 성공의 기준은 기능 목록이 아니라 **분산 정확성**이다 — 서로 다른 Pod에 붙은 참가자가 같은 상태를 보고, 동시 5요청 중 정확히 4명만 입장하고, 라운드 마감이 Pod 수와 무관하게 1회만 실행되고, 이미지가 어디에도 영구 저장되지 않는 것.

따라서 이 계획은 위험도가 가장 높은 항목(슬롯 원자성, 분산 락, 멀티 인스턴스 전파)을 **앞쪽에 배치**하고, 상대적으로 검증이 끝난 항목(PyTorch 추론 — `p1/femo.py`가 이미 동작을 입증)을 뒤로 미룬다.

---

## 사전 조사에서 확정된 사실

| 항목 | 확인 결과 |
|---|---|
| Python 3.12 | `~/.pyenv/versions/3.12.7/bin/python` — pyenv 전역이 3.12.7이라 이미 설치되어 있다 |
| 검증된 조합 | **3.12.7에서 실측 완료** — torch 2.8.0 / torchvision 0.23.0 / mediapipe 0.10.35 / numpy 2.0.2 / pillow 10.4.0 / huggingface_hub 0.36.2가 버전 변경 없이 설치됨 |
| 추론 재현 | 같은 샘플에서 확률 7개가 SPEC §9 예시와 소수 셋째 자리까지 일치 (`Happiness 0.488`, 합 1.000000, 로드 0.37s / 추론 44.8ms) |
| 모델 가중치 | HF 캐시에 `models--ElenaRyumina--face_emotion_recognition` 존재 (재다운로드 불필요) |
| 얼굴 검출기 | `p1/blaze_face_short_range.tflite` (230KB) 존재 |
| 참조 구현 | `p1/femo.py` — 라벨 순서, `BGR_MEAN`, 224 NEAREST 리사이즈, 최대 얼굴 crop, softmax 전 과정이 이 파일에 있다 |
| Redis | Docker 실행 중이나 **redis 컨테이너는 아직 없음** — 새로 띄워야 한다 |
| 아키텍처 코드 | upstream `app/model_architectures.py` (149줄, **MIT**, torch 전용 의존) — vendoring 가능 |

### Python 3.9 → 3.12 상향 (실측 후 확정)

최초 계획은 3.9를 전제했으나, 3.9 + Pydantic v2에서 SPEC §8·§12의 예제 코드가 **런타임에 깨진다.** 3.9.6 venv에서 재현했다:

```
TypeError: Unable to evaluate type annotation 'list[float] | None'.
```

`from __future__ import annotations`는 애노테이션을 문자열로 미루지만 Pydantic v2는 이를 **런타임에 평가**하고, PEP 604(`X | Y`)는 3.10부터다.

우회책(`eval_type_backport` 추가) 대신 **Python을 3.12로 올리는 쪽을 택했고, 실측으로 검증했다**:

- L-7의 고정 패키지 버전을 **하나도 바꾸지 않고** 3.12.7에 그대로 설치
- 샘플 사진 추론이 SPEC §9 예시와 소수 셋째 자리까지 동일하게 재현
- PEP 604가 네이티브로 동작 → **백포트 의존성 자체가 사라짐**

**3.13 이상은 가지 않는다.** `numpy 2.0.2`와 `mediapipe 0.10.18`(K-6의 arm64 분기) 모두 cp312가 마지막 휠이다. 3.13은 numpy 2.5.x + mediapipe 1.0.1(메이저 점프)을 요구하므로 검증된 조합을 통째로 교체하게 된다. → **3.12가 조합을 온전히 유지하는 상한.**

상위 문서 `DECISIONS-MVP.md` L-7·L-8·12장 표와 BE `SPEC.md` §2·§12에 반영 완료.

---

## 결정 사항

- **타입 문법**: Python 3.12이므로 SPEC §12 스타일(`from __future__ import annotations` + `list[float] | None`)이 우회책 없이 그대로 성립한다. 추가 의존성 없음.
- **모델 아키텍처**: upstream `model_architectures.py`의 `Bottleneck`/`Conv2dSame`/`ResNet`/`ResNet50`을 `app/inference/arch.py`로 vendoring(MIT 고지 + 출처 주석 보존, 미사용 `LSTMPyTorch` 제외). 런타임 원격 코드 `exec` 없음 → BE 가이드 §18·§19 충족.
- **개발 환경**: `~/.pyenv/versions/3.12.7/bin/python -m venv .venv`로 BE 저장소 자립. `requirements.txt`가 실제로 검증된다.
- **가중치 경로**: `EMOTION_MODEL_PATH` / `FACE_DETECTOR_PATH` 환경변수 우선, 없으면 `hf_hub_download` / URL 폴백(DECISIONS L-10). 가중치는 커밋하지 않는다.
- **엔진 교체**: 게임 로직은 `EmotionEngine` 프로토콜만 본다. 테스트는 전부 `FakeEngine`(고정 확률)로 돌아 Redis만 있으면 통과한다.
- **추가 의존성** (SPEC 스택 표에 암시되어 있으나 명시가 없어 여기서 확정): `redis[hiredis]`(asyncio 클라이언트 + Socket.IO manager), `python-multipart`(multipart 업로드), `pydantic-settings`(SPEC §4 명시). 3.12 상향으로 `eval_type_backport`는 불필요해졌다.

---

## 의존 그래프

```
T1 프로젝트 뼈대·설정·healthz ─┬─→ T3 Redis 연결·키·분산 락 ──→ T5 슬롯 Lua + /api/join
                              │                                        │
                              ├─→ T4 쿠키 미들웨어 + /api/state ───────┤
                              │                                        ↓
                              │                            T6 Socket.IO + room:state
                              │                                        ↓
                              │                            T7 접수 창 타이밍 + /api/start
                              │                                        ↓
                              │                            T8 마감 감시 루프 + collecting→playing
                              │                                        ↓
                              └─→ T9 EmotionEngine + Fake ──→ T10 제출 업로드 ──→ T12 채점·결과
                                          ↓                                          ↓
                                  T11 torch_engine 실제 구현              T13 이미지 서빙 → T14 리셋
                                                                                     ↓
                                                                          T15 멀티 인스턴스 E2E
T2 라벨 상수 + 채점 규칙 (순수 함수, 의존 없음 — T1과 병렬 가능) ────────→ T12
```

---

## 태스크

각 태스크는 수직 슬라이스다 — 계층별로 쌓지 않고, 하나의 동작하는 경로를 끝까지 낸다.

### Phase 1 — 기반

**T1. 프로젝트 뼈대 + 설정 + 헬스체크** (M)
- `.venv`(3.12.7), `requirements.txt`, `ruff.toml`, `pytest.ini`, `.env.example`, `.gitignore`
- `app/main.py`(FastAPI + lifespan), `app/config.py`(Pydantic Settings — SPEC §5 타이밍 기본값 전부), `app/api/health.py`
- **AC**: `uvicorn app.main:app --port 8001` 기동 / `/healthz` 200 / `/readyz` 503(모델 미로드) / `ruff check` 클린
- **검증**: `pytest -q`, `curl :8001/healthz`
- **의존**: 없음 · **파일**: 7개 내외

**T2. 감정 라벨 상수 + 채점 규칙** (S)
- `app/game/emotions.py`(SPEC §7 표 단일 상수), `app/game/scoring.py`
- **AC**: 7종 idx·라벨·표시명·이모지·색이 표와 일치 / `target_score` = 확률×100 소수 1자리 / 동점은 선제출 우선 / `no_face`·`failed`·`missed`는 `excluded`로 분리
- **검증**: `pytest tests/unit/test_scoring.py tests/unit/test_emotions.py -q` (Redis 불필요)
- **의존**: 없음 (T1과 병렬 가능) · **파일**: 4개

**T3. Redis 연결 + 키 네임스페이스 + 분산 락** (S)
- `app/store/keys.py`, `app/store/lock.py`(`SET NX PX 5000`, 토큰 기반 안전 해제), `app/deps.py`
- **AC**: 모든 키에 `emoselfie:` 접두사 + TTL / 두 클라이언트가 같은 락을 동시에 잡지 못함 / 소유자가 아닌 쪽은 해제하지 못함
- **검증**: `docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine` 후 `pytest tests/integration/test_lock.py -q`
- **의존**: T1 · **파일**: 4개

### ✅ 체크포인트 A — 기반
- [ ] 서버 기동, `/healthz` 200, ruff·pytest 클린
- [ ] 채점 단위 테스트 통과 (Redis 없이)
- [ ] 분산 락 상호배제 통합 테스트 통과

### Phase 2 — 입장 경로 (최고 위험 구간, 조기 배치)

**T4. 쿠키 UUID 미들웨어 + `GET /api/state`** (S)
- `app/api/session.py`, `app/deps.py`(쿠키 추출), 응답 모델
- **AC**: 쿠키 없으면 UUID v4 발급(`HttpOnly`/`SameSite=Lax`/`Max-Age=1년`/`Secure`는 `COOKIE_SECURE`) / 모든 응답에 `server_now`(epoch ms) / 응답에 본인 uuid 포함 / `idle` 상태 정상 반환
- **검증**: `pytest tests/integration/test_session.py -q`, `curl -i :8001/api/state`로 Set-Cookie 확인
- **의존**: T1, T3 · **파일**: 4개

**T5. 슬롯 Lua + `POST /api/join`** (M) ← **가장 위험**
- `app/store/scripts/acquire_slot.lua`, `app/store/room.py`, `app/api/room.py`, `app/game/state.py`(전이 규칙 초안)
- **AC**: 슬롯 획득이 Lua **1회 호출**로 끝남(앱 코드에서 read-then-write 없음) / 정원 4명 초과 시 409 `ROOM_FULL` / `playing` 이후 409 `GAME_IN_PROGRESS` / 같은 uuid 재입장은 슬롯을 추가 소모하지 않음 / 첫 입장 시 `idle→collecting`
- **검증**: `pytest tests/integration/test_join_concurrency.py -q` — **동시 5요청 → 정확히 4개만 200**, 같은 uuid 20회 재입장 → 점유 수 1
- **의존**: T3, T4 · **파일**: 5개

### ✅ 체크포인트 B — 입장 원자성
- [ ] 동시 5요청 → 정확히 4개 성공 (자동 테스트)
- [ ] 재입장이 슬롯을 소모하지 않음 (자동 테스트)
- [ ] `GET /api/state`가 새로고침 복원에 필요한 필드를 모두 담고 있음

### Phase 3 — 실시간 + 상태 머신

**T6. Socket.IO 서버 + `room:state` 발행** (M)
- `app/realtime/server.py`(AsyncServer + `AsyncRedisManager`, `/socket.io` 마운트), `app/realtime/events.py`(페이로드 Pydantic 모델 + 발행 함수)
- **AC**: 연결 직후 `room:state` 1회 수신 / 서버→클라 단방향(클라 이벤트 핸들러 없음) / 핸드셰이크 쿠키로 uuid 식별 / **8001에서 join하면 8002에 붙은 소켓도 같은 payload 수신**
- **검증**: 8001·8002 동시 기동 후 `pytest tests/integration/test_socket_broadcast.py -q`
- **의존**: T5 · **파일**: 3개

**T7. 접수 창 타이밍 + `POST /api/start`** (S)
- `app/game/state.py`, `app/api/room.py`
- **AC**: 첫 입장 시 `now+20s` / 입장당 +5초 / `min(now+EXTEND, first_join+MAX)` 상한 40초 준수 / 첫 입장자만 `/api/start` 가능(아니면 403 `NOT_FIRST_JOINER`) / `collecting` 아니면 409 `WRONG_PHASE` / 연장은 별도 이벤트 없이 `room:state`의 `collect_deadline` 갱신으로만 표현
- **검증**: `pytest tests/unit/test_collect_window.py tests/integration/test_start.py -q`
- **의존**: T5, T6 · **파일**: 3개

**T8. 마감 감시 루프 + `collecting→playing`** (M)
- `app/game/scheduler.py`(1초 주기, `lock:transition`), 주제 무작위 선정, `round:revealed` 발행
- **AC**: 정원 충족·즉시 시작·접수 마감 셋 다 `playing` 진입 / `round_id` 생성 + `submit_deadline = now+20s` / 락 획득 실패는 조용히 넘어감(에러 아님) / **두 인스턴스 동시 실행에도 `round:revealed` 정확히 1회**
- **검증**: `pytest tests/integration/test_transition_once.py -q` (인스턴스 2개 시뮬레이션)
- **의존**: T6, T7 · **파일**: 3개

### ✅ 체크포인트 C — 분산 상태 일관성 (**사람 리뷰 지점**)
- [ ] 8001·8002에 나눠 붙은 클라이언트가 같은 `phase`·`round_id`·마감 시각을 봄
- [ ] `round:revealed`가 인스턴스 수와 무관하게 1회만 발행
- [ ] 접수 창 연장이 상한 40초를 넘지 않음
- [ ] 여기까지가 SPEC §15 성공 기준의 절반 — 진행 전 리뷰 권장

### Phase 4 — 제출 + 추론

**T9. `EmotionEngine` 인터페이스 + `FakeEngine`** (S)
- `app/inference/engine.py`(`Prediction`, `EmotionEngine` Protocol), `tests/conftest.py` fixture
- **AC**: 게임 로직 어디에도 `torch`·`mediapipe` 임포트가 없음(테스트로 강제) / `FakeEngine`이 고정 확률·`no_face`·`failed`를 모두 낼 수 있음
- **검증**: `pytest tests/unit/test_engine_boundary.py -q`
- **의존**: T1 · **파일**: 3개

**T10. `POST /api/rounds/{id}/submissions`** (M)
- `app/api/submission.py`, `app/store/round.py`
- **AC**: **서버 수신 시각**으로 마감 판정(클라 시각 무시) / 마감 후 410 `DEADLINE_PASSED` + `missed` 기록 / 중복 409 `ALREADY_SUBMITTED` / 10MB 초과는 본문을 끝까지 읽지 않고 413 / 디코드 실패 400 `INVALID_IMAGE` / 이미지를 Redis에 **TTL 120초**로 저장 / 202 반환
- **검증**: `pytest tests/integration/test_submission.py -q` — **마감 1ms 후 도착 → 410**
- **의존**: T5, T8, T9 · **파일**: 3개

**T11. `torch_engine` 실제 구현** (M)
- `app/inference/arch.py`(vendored, MIT 고지), `app/inference/torch_engine.py`, `app/inference/face.py`
- **AC**: startup 1회 로드 후 `/readyz` 200 / 파이프라인이 `femo.py`와 동일(최대 면적 얼굴 crop → 224 NEAREST → RGB→BGR → `BGR_MEAN` 감산 → softmax) / **얼굴 미검출 시 원본 폴백 없이 `no_face`** / `run_in_executor` + 세마포어 2 / 타임아웃 5초 → `failed` / 예외 메시지·로그에 바이트·경로 없음
- **검증**: `design/assets/sample-selfie.png` → `Happiness ≈ 0.488`(±0.01), 확률 합 1.0±0.01, 얼굴 없는 이미지 → `no_face`
- **의존**: T9 · **파일**: 4개

### ✅ 체크포인트 D — 제출·추론
- [ ] 마감 이후 업로드가 410으로 거부되고 `missed`로 기록됨
- [ ] 실제 엔진이 샘플 사진에서 검증된 확률을 재현
- [ ] 게임 코드에 torch/mediapipe 임포트 없음

### Phase 5 — 채점 → 결과 → 리셋

**T12. `playing→scoring→result` + `GET .../results`** (M)
- `app/game/scheduler.py` 확장, `app/api/result.py`
- **AC**: 전원 제출 또는 마감 시 `scoring` 진입 / 전원 채점 완료 시 `result` + `result_deadline = now+20s` / `round:finalized` 페이로드가 SPEC §9 결과 응답과 동일 형태 / `result` 아니면 409 `NOT_READY` / **`round:finalized` 정확히 1회**
- **검증**: `pytest tests/integration/test_finalize_once.py -q` (동점 2건 → 선제출이 rank 1 포함)
- **의존**: T2, T8, T10 · **파일**: 3개

**T13. `GET .../images/{participant_id}`** (S)
- `app/api/result.py`
- **AC**: `image/jpeg` + `Cache-Control: no-store` / TTL 만료·리셋 후 404 `IMAGE_GONE` / 결과 응답의 `image_url`과 경로 일치
- **검증**: `pytest tests/integration/test_image_serving.py -q`
- **의존**: T12 · **파일**: 2개

**T14. 자동 리셋 + `POST /api/admin/reset`** (S)
- `app/api/admin.py`, `app/game/scheduler.py`
- **AC**: `result_deadline` 도달 시 `idle` 복귀 + `room:reset {reason:"auto"}` / 관리자 호출 시 `{reason:"admin"}`, 토큰 불일치 401 / `round:{id}:*`를 **명시적 DELETE**(TTL 만료에 의존하지 않음) / 리셋 후 이미지 키 조회 시 0건
- **검증**: `pytest tests/integration/test_reset.py -q` + `redis-cli KEYS 'emoselfie:round:*'` 빈 결과
- **의존**: T12, T13 · **파일**: 3개

### ✅ 체크포인트 E — 전 구간
- [ ] `idle → collecting → playing → scoring → result → idle` 한 바퀴 자동 테스트 통과
- [ ] 리셋 후 이미지 키가 사라짐

### Phase 6 — 검증·마감

**T15. 멀티 인스턴스 수동 E2E + 문서 마감** (M)
- `README.md`(실행 순서), `.env.example` 확정
- **AC**: SPEC §15 성공 기준 8개를 실제로 체크 / 8001·8002 + Redis로 4인 흐름 1회 완주 / **`grep`으로 로그 전체를 훑어 이미지 관련 바이트가 나오지 않음**
- **검증**: 수동 체크리스트 + `pytest --cov=app --cov-report=term-missing`
- **의존**: T1~T14 전부 · **파일**: 2개

---

## 병렬화 가능 구간

- **T1 ∥ T2** — T2는 순수 함수라 저장소 뼈대 없이도 작성 가능
- **T9 ∥ T4~T8** — 엔진 인터페이스는 게임 로직과 독립
- **T11 ∥ T10** — 실제 엔진은 Fake 뒤에 숨어 있어 언제 붙여도 무방
- **순차 필수** — T3→T5→T6→T7→T8 (공유 상태·전이 규칙이 서로를 전제)

---

## 위험과 대응

| 위험 | 영향 | 대응 |
|---|---|---|
| ~~Python 3.9 + Pydantic 신문법~~ | ~~높음~~ | **해소됨** — 3.12 상향으로 원인 제거. T1에서 `.venv`가 3.12.7인지만 확인 |
| 슬롯 경합이 Lua 밖으로 새어나감 | 높음 — 5명 입장 등 게임 규칙 붕괴 | T5를 조기 배치, 동시 요청 테스트를 게이트로 |
| 마감 전이 중복 실행 | 높음 — `finalized` 2회 발행 | `lock:transition` + 2인스턴스 통합 테스트 (T8·T12) |
| 로컬 인스턴스 1개로는 분산 버그가 안 보임 | 높음 | 체크포인트 C부터 8001·8002 동시 기동을 기본 개발 형태로 |
| torch 2.8.0 재설치 시간·용량 | 중간 | T1에서 먼저 설치를 걸어두고 T2를 병렬 진행 |
| `scoring` 단계 상한 부재 (SPEC §16 미결) | 중간 — 엔진이 멎으면 방이 잠김 | 모든 키에 TTL이 있어 영구 잠김은 아님. T12에서 관측만 하고, 실제로 걸리면 상한 도입을 별도 논의 |
| 로컬에서 얼굴 있는 가짜 카메라 영상 부재 (DOCS O-2) | 중간 — 채점 경로 수동 확인 불가 | 자동 테스트는 `FakeEngine`으로 커버. T11은 정지 이미지로 검증 |

---

## 미결 (구현 중 결정하지 않고 보고할 것)

- SPEC §16의 `scoring` 상한 — T12에서 실측 후 필요하면 제안
- 혼자 플레이(최소 인원 1명) 시 결과 화면 자연스러움 — T15 수동 확인 항목
- 컨테이너 빌드(K-6 arm64)에서 3.12 + `mediapipe 0.10.18` 조합을 실제로 확인 — 휠 존재는 확인했으나 동작은 minikube 단계에서 검증

---

## 전체 검증 방법

```bash
# 1. Redis
docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine

# 2. 단위 (Redis 불필요)
pytest tests/unit -q

# 3. 통합 (Redis 필요)
pytest tests/integration -q

# 4. 멀티 인스턴스 — 이 형태가 기본 개발 환경이다
uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload   # 터미널 1
uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload   # 터미널 2

# 5. 전체 + 커버리지 + 린트
pytest --cov=app --cov-report=term-missing
ruff check app tests
```

**최종 게이트** — SPEC §13이 "회귀하면 게임이 깨진다"고 지정한 5건이 전부 자동 테스트로 존재할 것:
동시 5요청 → 4개만 성공 / 재입장 슬롯 무소모 / `round:finalized` 1회 / 마감 1ms 후 업로드 410 / 동점 시 선제출 rank 1

---

## 산출물

승인 후 첫 작업으로 이 계획을 저장소에 기록한다.

- `tasks/plan.md` — 이 문서
- `tasks/todo.md` — T1~T15 + 체크포인트 A~E 체크리스트 (`/build`가 소비하는 형식)
