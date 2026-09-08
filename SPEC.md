# Spec: emoselfie-BE

**모듈 id** `backend`
**의존** 없음 (FE가 이 모듈에 의존한다)
**기준 문서** `emoselfie-DOCS/DECISIONS-MVP.md` — 결정의 근거는 그 문서에 있고, 이 문서는 그 결정을 구현 계약으로 옮긴 것이다. 충돌 시 `DECISIONS-MVP.md`가 상위다.
**계약 소유** HTTP 엔드포인트·Socket.IO 이벤트·에러 코드·라벨 매핑의 **원본은 이 문서**다. FE는 이를 소비만 한다.

---

## 1. Objective

URL로 들어온 사람 중 카메라 권한을 허용한 **선착순 4명**이 하나의 감정 주제로 20초 안에 셀카를 제출하면, 7종 감정 확률을 계산해 순위와 함께 돌려주는 **1라운드 게임 서버**.

DB 없이 **Redis만으로** 방·제출·이미지를 관리하며, 여러 Pod에 떠 있어도 하나의 게임처럼 동작해야 한다.
방은 **수명을 갖고 여러 개가 공존**할 수 있으며, 한 사람의 조작이 다른 방·다른 사람의 진행을 건드리지 않아야 한다.

### 성공의 정의

- 같은 방의 참가자들은 서로 다른 Pod에 붙어 있어도 같은 phase·같은 마감 시각을 본다
- 동시에 정원+1명이 입장을 시도하면 정확히 정원만큼만 성공한다
- 동시에 두 명이 새 방을 열려 하면 **방은 하나만 생긴다**
- 마감 처리가 Pod 수와 무관하게 방마다 정확히 1회만 실행된다
- 제출 이미지는 어떤 경로로도 영구 저장되지 않는다

---

## 2. Tech Stack

| 항목 | 값 | 비고 |
|---|---|---|
| Python | 3.12 | 검증된 패키지 조합을 그대로 유지한 채 상향 (DECISIONS L-7). cp312가 `numpy 2.0.2`·`mediapipe 0.10.18`의 마지막 휠이라 3.13 이상은 조합 교체를 요구한다 |
| Web | FastAPI + Uvicorn | |
| Realtime | python-socketio (AsyncServer) + `AsyncRedisManager` | Pod 간 pub/sub |
| Validation | Pydantic v2 | |
| Store | Redis | 유일한 상태 저장소. PostgreSQL 없음 |
| ML | torch 2.8.0 / torchvision 0.23.0 / mediapipe 0.10.35 / numpy 2.0.2 / pillow 10.4.0 / huggingface_hub 0.36.2 | linux arm64에서는 mediapipe만 0.10.18 |
| Lint | ruff | |
| Test | pytest, pytest-asyncio | |

- 컨테이너에서 torch는 CPU 전용 인덱스(`https://download.pytorch.org/whl/cpu`)로 설치한다.
- `requirements.txt`에 mediapipe는 `platform_machine` 마커로 분기한다.
- 리눅스 빌드에서 조합이 깨지면 패치 버전 상향을 먼저 시도한다. Python을 더 올리는 것은 최후 수단이며, 위 고정 버전을 통째로 교체해야 하므로 재검증이 전제다.

---

## 3. Commands

```
개발 서버 (인스턴스 1):  uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload
개발 서버 (인스턴스 2):  uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload
Redis:                  docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine
테스트:                  pytest -q
테스트(커버리지):        pytest --cov=app --cov-report=term-missing
린트:                    ruff check app tests
포맷:                    ruff format app tests
```

멀티 인스턴스(8001·8002)를 동시에 띄우는 것이 기본 개발 형태다. Redis pub/sub·분산 락·방 생성과 자리 획득의 원자성은 인스턴스 1개로는 검증되지 않는다.

---

## 4. Project Structure

```
app/
  main.py            → FastAPI 앱, Socket.IO 마운트, 라이프사이클
  config.py          → 환경변수 (Pydantic Settings)
  deps.py            → 공통 의존성 (쿠키 UUID 추출 등)
  api/
    session.py       → 쿠키 발급, 상태 조회
    room.py          → 입장, 퇴장, 즉시 시작
    submission.py    → 이미지 업로드
    result.py        → 결과 조회, 결과 사진 서빙
    admin.py         → 리셋
    health.py        → healthz / readyz
  game/
    state.py         → 상태 머신 전이 규칙
    entry.py         → 입장 판단표 (생성·합류·거부)
    scheduler.py     → 마감 감시 루프 (방별 분산 락)
    scoring.py       → 순위·정렬 규칙
    emotions.py      → 라벨 매핑 상수 (7장)
  store/
    keys.py          → Redis 키 네임스페이스
    room.py          → 방·참가자·정원
    submission.py    → 제출·이미지
    lock.py          → 분산 락
    scripts/         → Lua 스크립트 (입장·퇴장)
  realtime/
    server.py        → Socket.IO 서버, 연결/해제 핸들러
    events.py        → 이벤트 페이로드 모델과 발행 함수
  inference/
    engine.py        → EmotionEngine 인터페이스 (게임 로직이 보는 유일한 면)
    torch_engine.py  → 실제 구현 (모델 로드, 전처리, 추론)
    face.py          → MediaPipe FaceDetector crop
tests/
  unit/              → 채점·정렬·라벨매핑·마감판정
  integration/       → Redis 필요 (입장 원자성, 분산 락, 상태 전이)
```

**금지**: `femo_web.py`의 Gradio·matplotlib·URL 입력·monkeypatch를 옮겨오지 않는다. PoC에서 가져오는 것은 모델 종류·라벨 순서·전처리 방식·얼굴 crop 필요성이라는 **사실**뿐이다.

---

## 5. 방 생명주기와 상태 머신

**여러 방이 동시에 존재할 수 있다.** 각 방은 자기 상태를 가지며 단방향으로만 흐른다. 역전이가 없다는 것이 이 설계의 핵심이다.

| phase | 의미 |
|---|---|
| `collecting` | 모집 중. 방은 **첫 참가자와 함께 생성**되므로 이 상태로 시작한다 |
| `playing` | 주제 공개 + 촬영·제출 |
| `scoring` | 채점 진행 |
| `result` | 결과 공개 |
| `closed` | 종료. 새 참가자를 받지 않고 곧 회수된다 |

```
POST /api/join ──생성──→ collecting ──┬─ 정원 충족 ───────────────┐
                                      ├─ POST .../start (방장) ───┼──→ playing
                                      └─ collect_deadline ────────┘

playing ──전원 제출 | submit_deadline──→ scoring ──채점 완료──→ result

result      ──result_deadline(20초) | 전원 퇴장 | 관리자 리셋──→ closed
collecting  ──참가자 0명(grace 후)────────────────────────────→ closed
```

`idle`은 두지 않는다. 빈 방이 존재할 이유가 없기 때문이다.

### 입장 판단표

`POST /api/join` **하나**가 아래 표대로 생성·합류·거부를 판단한다. 방 생성 엔드포인트를 따로 두지 않으며, 새 접속자와 재참여자를 구분하지 않는다.

| 살아 있는 방의 상태 | 처리 |
|---|---|
| 없음 / **모두 `result`** | 새 방을 만들고 요청자가 **방장**이 된다 |
| `collecting` + 자리 있음 | 그 방에 합류 |
| `collecting` + 정원 참 | 거부 `ROOM_FULL` |
| 하나라도 `playing`·`scoring` | 거부 `GAME_IN_PROGRESS` |

- **`result`인 방만 새 방 생성을 막지 않는다.** 게임이 이미 끝난 방이기 때문이며, 이 예외가 "결과를 보는 중에 다음 판이 열리는" 흐름을 성립시킨다.
- 거부는 오류가 아니라 정상 흐름이다. 클라이언트는 안내 화면에 머물다가 사용자가 다시 누를 때 재시도한다. **서버가 자동으로 입장시키지 않는다.**
- 이미 어떤 방에 속해 있으면 그 방의 상태를 그대로 돌려준다(재입장·새로고침).

### 타이밍 규칙

| 값 | 기본 | 환경변수 |
|---|---|---|
| 접수 창 초기 | 20초 | `COLLECT_WINDOW_SEC` |
| 입장당 연장 | 5초 | `COLLECT_EXTEND_SEC` |
| 접수 창 상한 | 40초 | `COLLECT_MAX_SEC` |
| 제출 제한시간 | 20초 | `SUBMIT_WINDOW_SEC` |
| 결과 표시 | 20초 | `RESULT_WINDOW_SEC` |
| 정원 | 4명 | `ROOM_CAPACITY` |
| 최소 인원 | 1명 | — |
| 이탈 grace | 15초 | `DISCONNECT_GRACE_SEC` |

- 모든 마감은 **서버가 계산한 절대 시각(epoch ms)** 이며, 클라이언트 시각은 어떤 판단에도 쓰지 않는다.
- 접수 창은 **방 생성 시각**부터 시작하고, 사람이 들어올 때마다 연장되며 상한을 넘지 않는다: `min(collect_deadline + EXTEND, created_at + MAX)`.
  기준은 `now`가 아니라 **현재 마감 시각**이다. `now + EXTEND`로 잡으면 입장할수록 창이 짧아져 연장이 아니라 단축이 된다.
- **재입장은 연장하지 않는다.** 새로 들어온 사람이 아니다.
- **정원은 방 생성 시점의 `ROOM_CAPACITY`를 방 레코드에 스냅샷한다.** 값을 바꾸고 서버를 재시작해도 진행 중인 방은 흔들리지 않고, 그 뒤 만들어지는 방부터 새 값을 쓴다. 정원 검사는 언제나 **환경변수가 아니라 방의 스냅샷 값**으로 한다.

### 퇴장 규칙

- **결과 건너뛰기는 그 방에서의 퇴장이다**(`POST /api/leave`). 참가자 목록에서 빠지며, 서버가 기록하므로 새로고침해도 되돌아가지 않는다.
- 이미 확정된 제출·점수·사진은 그대로 남는다. 남은 사람의 결과 화면에는 나간 사람의 카드가 계속 보인다.
- **전원이 퇴장하면 `result_deadline` 전이라도 즉시 `closed`한다.**
- 한 번 나간 방의 결과로 되돌아갈 수 없다.
- **한 사람은 동시에 하나의 방에만 속한다.** 새 방 입장은 이전 방에서 퇴장한 뒤에만 가능하다.

### 입장 방식 (자동 / 수동)

**재참여는 본인의 명시적 의사표시여야 한다.** 새로고침은 의사표시가 아니다. 반대로 한 번도 방에 속한 적 없는 사람은 권한만 허용돼 있으면 버튼 없이 바로 들어가야 한다.

이 구분을 **서버가 판단해 내려준다.** 클라이언트의 인메모리 값으로 판단하면 새로고침에 근거가 사라져 둘을 구분할 수 없다(BUG-03).

| `me.entry_mode` | 조건 | 클라이언트 동작 |
|---|---|---|
| `auto` | 최근 방에 속한 이력이 없다 | 권한이 허용돼 있으면 **버튼 없이 바로 입장**한다 |
| `manual` | 최근에 방을 나갔거나 속한 방이 종료됐다 | 재참여 화면에서 **버튼을 눌러야** 입장한다 |

이력 플래그는 `user:{uuid}:recent_exit`이다.

- **설정**: `POST /api/leave` 성공 시, 그리고 방이 `closed`될 때 그 방에 남아 있던 모든 참가자에게
- **해제**: 입장에 성공하면 삭제한다
- **TTL**: 30분 (방과 동일). 만료되면 다시 `auto`가 되며, 그만큼 시간이 지났다면 새로 온 사람과 다를 바 없다

**방이 끝났다고 전원을 자동으로 다음 방에 넣지 않는다.** 그러면 아무도 원하지 않는데 게임이 계속 재시작된다.

### 방장 규칙

- 방장은 **그 방을 만든 사람**이다. `room:{id}:state.host_uuid`에 보관한다.
- 연결이 끊긴 뒤 `DISCONNECT_GRACE_SEC`가 지나면 그 방에서 **`joined_at`이 가장 빠른 남은 참가자**에게 위임한다. UUID 문자열 정렬이 아니다.
- **원래 방장이 재접속해도 권한을 되돌려주지 않는다.**
- **위임은 자리 회수와 분리한다.** 라운드 시작 후에는 자리를 회수하지 않지만, 방장 권한은 자리 유지 여부와 무관하게 넘긴다.
- 위임할 참가자가 없으면 `host_uuid`를 비운다. 방이 `closed`되면 함께 사라진다.
- 위임이 일어나면 그 방의 `room:state` 이벤트를 즉시 재발행한다 — 새 방장 화면에 "지금 시작"이 나타나야 한다.

---

## 6. Redis 키 스키마

접두사 `emoselfie:`. **모든 키에 TTL을 둔다** — 서버가 죽어도 방이 영구히 남지 않아야 한다. 유일한 예외는 방 ID 카운터다.

| 키 | 타입 | 내용 | TTL |
|---|---|---|---|
| `rooms:seq` | string | 방 ID 채번용 `INCR` 카운터 | **없음** (아래 참조) |
| `rooms:live` | set | 살아 있는(=`closed`가 아닌) 방 ID 집합 | 30분 |
| `room:{id}:state` | hash | `phase`, `capacity`, `host_uuid`, `created_at`, `collect_deadline`, `submit_deadline`, `result_deadline`, `emotion_idx` | 30분 |
| `room:{id}:participants` | hash | `uuid` → JSON `{participant_id, joined_at, disconnected_at}` | 30분 |
| `room:{id}:count` | string | 현재 인원 (Lua로 원자 증감) | 30분 |
| `room:{id}:submissions` | hash | `uuid` → JSON `{submitted_at, status, probs[7], target_score, rank}` | 10분 |
| `room:{id}:image:{uuid}` | string | JPEG 바이트 | **120초** |
| `user:{uuid}:room` | string | 그 사용자가 속한 방 ID | 30분 |
| `user:{uuid}:recent_exit` | string | 최근 퇴장·방 종료 이력. 있으면 `entry_mode`가 `manual` | 30분 |
| `lock:{name}` | string | 분산 락 (`SET NX PX`) | 5초 |

`rooms:seq`에 TTL을 두지 않는 이유는 **방 ID 재사용을 막기 위해서다.** 카운터가 만료되어 1부터 다시 채번되면, 아직 살아 있는 방과 ID가 겹쳐 참가자가 엉뚱한 방에 붙을 수 있다. 값은 정수 하나이므로 비용이 없다.

방 ID는 `room-1`, `room-2` 형태의 순번이다. 화면에 작게 표시되며(DECISIONS A-10), 실기기 테스트에서 누가 어느 방에 있는지를 눈으로 가리는 근거가 된다.

**원자성 규칙**

- **입장은 Lua 스크립트 1회 호출**로 처리한다: `user:{uuid}:room` 확인(재입장) → `rooms:live`를 훑어 판단표 적용 → 생성 또는 합류 또는 거부. 애플리케이션 코드에서 read-then-write 하지 않는다.
  방 생성이 이 스크립트 안에 있어야 한다. **두 사람이 동시에 재참여를 눌러도 방은 하나만 생겨야 한다.**
- 상태 전이는 **`lock:room:{id}:transition`을 잡은 Pod만** 수행한다. 락 획득 실패는 정상 흐름이며 조용히 넘어간다.
- 방장 위임도 같은 락으로 보호한다. 두 Pod가 동시에 위임하면 방장이 갈린다.
- 마감 감시는 각 Pod가 1초 주기로 `rooms:live`를 훑되, 실제 전이는 위 락으로 방마다 1회만 일어난다.

**종료 처리** — 방이 `closed`될 때 `rooms:live`에서 제거(`SREM`)하고, 그 방의 이미지 키와 속한 사용자들의 `user:{uuid}:room`을 명시적으로 삭제한다. 나머지 키는 TTL로 회수한다. **`rooms:live`에서 지우는 것이 가장 중요하다** — 남아 있으면 죽은 방이 새 방 생성을 영원히 막는다.

---

## 7. 감정 라벨 매핑 (검증 완료 — 변경 금지)

모델 출력 인덱스가 곧 의미다. 이 표는 `app/game/emotions.py`에 단일 상수로 두고 다른 곳에서 재정의하지 않는다.

| idx | 엔진 라벨 | 표시명 | 이모지 | 색 |
|---|---|---|---|---|
| 0 | `Neutral` | 시크 | 😐 | `#80EFD6` |
| 1 | `Happiness` | 기쁨 | 😆 | `#FFD72F` |
| 2 | `Sadness` | 슬픔 | 😢 | `#5AC8FF` |
| 3 | `Surprise` | 놀람 | 😲 | `#8F66FF` |
| 4 | `Fear` | 무서움 | 😨 | `#FF3D86` |
| 5 | `Disgust` | 우웩 | 🤢 | `#B8F16A` |
| 6 | `Anger` | 분노 | 😠 | `#FF5A47` |

- 모델: `ElenaRyumina/face_emotion_recognition` / `FER_static_ResNet50_AffectNet.pt`
- 전처리: RGB→BGR 뒤집기 + 채널 평균 감산 `(91.4953, 103.8827, 131.0912)`
- 얼굴 검출: MediaPipe Tasks `FaceDetector` + `blaze_face_short_range.tflite`
- **PRD 5.4의 소문자 라벨 표기(`happy`·`sad` 등)는 실제 모델과 다르다. 그 표기를 따르지 않는다.**

---

## 8. 추론 경계

게임 로직은 PyTorch를 알지 않는다. `inference/engine.py`가 유일한 접점이다.

```python
class Prediction(BaseModel):
    status: Literal["ok", "no_face", "failed"]
    probs: list[float] | None  # 길이 7, 인덱스는 7장의 표

class EmotionEngine(Protocol):
    async def predict(self, image_bytes: bytes) -> Prediction: ...
```

- 모델은 프로세스당 1회 로드한다(startup). 요청마다 로드하지 않는다.
- 추론은 `run_in_executor`로 오프로딩하고 **세마포어 2**로 동시 실행을 제한한다.
- 타임아웃 5초 → `status="failed"`.
- 얼굴 미검출 시 **원본 전체로 재분석하는 폴백을 쓰지 않는다** → `status="no_face"` (PoC 동작과 의도적으로 다름).

---

## 9. HTTP API

모든 응답은 JSON. 오류는 `{"code": "...", "message": "..."}`.
**경로는 방 기준(room-scoped)이다.** 한 방이 곧 한 라운드이므로 별도의 라운드 식별자를 두지 않는다.

| 메서드 | 경로 | 설명 | 성공 | 실패 |
|---|---|---|---|---|
| `GET` | `/api/state` | 내가 속한 방의 상태. 새로고침 복원용 | 200 (방 상태 응답) | — |
| `POST` | `/api/join` | 카메라 권한 허용 후 호출. 5장 판단표대로 생성·합류 | 200 (방 상태 응답) | 409 `ROOM_FULL` / 409 `GAME_IN_PROGRESS` |
| `POST` | `/api/leave` | 결과 건너뛰기 = 퇴장 | 204 | 409 `NOT_IN_ROOM` |
| `POST` | `/api/rooms/{room_id}/start` | 접수 창 즉시 종료. **방장 전용** | 204 | 403 `NOT_HOST` / 409 `WRONG_PHASE` |
| `POST` | `/api/rooms/{room_id}/submissions` | multipart 이미지 업로드, 필드명 `image` | 202 | 403 `NOT_IN_ROOM` / 409 `ALREADY_SUBMITTED` / 410 `DEADLINE_PASSED` / 413 `IMAGE_TOO_LARGE` / 400 `INVALID_IMAGE` |
| `GET` | `/api/rooms/{room_id}/results` | 결과 목록 | 200 | 403 `NOT_IN_ROOM` / 409 `NOT_READY` |
| `GET` | `/api/rooms/{room_id}/images/{participant_id}` | 결과 사진 바이트 | 200 `image/jpeg` | 403 `NOT_IN_ROOM` / 404 `IMAGE_GONE` |
| `POST` | `/api/admin/reset` | 모든 방 강제 종료. 헤더 `X-Admin-Token` | 204 | 401 |
| `GET` | `/healthz` | liveness | 200 | — |
| `GET` | `/readyz` | 모델 로드 완료 후 200 | 200 | 503 |

**공통 규칙**

- 모든 요청에 대해 미들웨어가 쿠키를 확인하고, 없으면 UUID v4를 발급한다. 속성: `HttpOnly`, `SameSite=Lax`, `Max-Age=1년`, `Secure`는 `COOKIE_SECURE` 환경변수로 분기.
- 쿠키가 `HttpOnly`라 클라이언트가 읽을 수 없으므로, **`/api/state`와 `/api/join` 응답에 본인 uuid를 포함**한다(닉네임 대용 표시).
- 모든 응답에 `server_now`(epoch ms)를 포함해 클라이언트가 시계 오차를 보정하게 한다.
- **자기가 속하지 않은 방의 자원에 접근하면 `NOT_IN_ROOM`으로 거부한다.** 방 ID를 알아도 남의 방 결과·사진을 볼 수 없다.
- 이미지 응답에는 `Cache-Control: no-store`.
- 업로드 상한 10MB. 초과 시 본문을 끝까지 읽지 않고 거부한다.
- 업로드 multipart 필드명은 **`image`** 고정이다.
- **제출 판정 기준은 서버 수신 시각**이다. 클라이언트가 보낸 시각은 어떤 판단에도 쓰지 않는다.

### 방 상태 응답 형태

`GET /api/state`와 `POST /api/join`(200)은 **같은 본문**을 돌려준다.

```json
{
  "room_id": "room-2",
  "phase": "playing",
  "participant_count": 3,
  "capacity": 4,
  "collect_deadline": null,
  "submit_deadline": 1788772650000,
  "result_deadline": null,
  "host_participant_id": "p_1",
  "emotion": {"idx": 3, "label": "Surprise", "display": "놀람", "emoji": "😲", "color": "#8F66FF"},
  "server_now": 1788772631000,
  "me": {
    "uuid": "3f2a...",
    "participant_id": "p_1",
    "joined": true,
    "is_host": true,
    "submitted": false,
    "entry_mode": "manual"
  },
  "blocked_reason": null
}
```

- 최상위 필드는 10장 `room:state` 이벤트의 **상위집합**이다. 소켓은 방 전체 브로드캐스트라 1인용 값을 실을 수 없으므로, **공유 상태는 소켓·개인 상태는 이 응답**으로 갈랐다. `me`가 그 경계다.
- **어느 방에도 속하지 않았으면** `room_id`와 `phase`가 `null`, `me.joined`가 `false`다. 이 상태가 재참여 안내 화면의 조건이다.
- `blocked_reason`은 직전 입장 시도가 거부된 이유(`ROOM_FULL` · `GAME_IN_PROGRESS`)이며, 그 외에는 `null`이다. 안내 화면의 문구를 가른다.
- `me.entry_mode`는 **방에 속하지 않았을 때 클라이언트가 자동으로 입장해도 되는지**를 알려준다(5장). 방에 속해 있으면 의미가 없다. `blocked_reason`이 있으면 `entry_mode`와 무관하게 **자동 입장하지 않는다** — 거부된 직후 자동 재시도는 사용자 모르게 입장시키는 것과 같다.
- `capacity`는 **그 방의 스냅샷 값**이다. 환경변수 현재값이 아니다.
- `emotion`은 **`playing` 진입 이후에만** 채운다. 그전에는 `null`이다 — `collecting`에서 내려주면 주제가 미리 새어나간다.
- `host_participant_id`는 **공개 사실**이라 최상위에 둔다. 소켓 `room:state`에도 같은 필드가 실리므로, 클라이언트는 재조회 없이 자신의 `me.participant_id`와 대조해 방장 여부를 실시간으로 판단할 수 있다. 방장이 없으면 `null`이다.
- `me.is_host`는 조회 시점의 편의값이다. **실시간 판단은 `host_participant_id` 대조로** 한다.
- `me.submitted`는 이 방에 제출을 확정했는지만 나타낸다. 새로고침 시 촬영 화면과 대기 화면을 가르는 유일한 근거다.

### 결과 응답 형태

```json
{
  "room_id": "room-1",
  "emotion": {"idx": 3, "label": "Surprise", "display": "놀람", "emoji": "😲", "color": "#8F66FF"},
  "result_deadline": 1788772650000,
  "server_now": 1788772631000,
  "ranked": [
    {"participant_id": "p_1", "uuid": "3f2a...", "rank": 1, "target_score": 48.8,
     "probs": [0.086,0.488,0.101,0.016,0.022,0.205,0.081],
     "image_url": "/api/rooms/room-1/images/p_1", "is_me": true}
  ],
  "excluded": [
    {"participant_id": "p_4", "uuid": "9c1b...", "status": "missed"},
    {"participant_id": "p_3", "uuid": "77de...", "status": "no_face"}
  ]
}
```

**퇴장한 참가자의 카드는 결과에서 사라지지 않는다.** 제출은 이미 확정된 사실이므로, 남아 있는 사람의 화면에는 그대로 보인다. 퇴장은 참가자 목록에서 빠지는 것이지 기록을 지우는 것이 아니다.

---

## 10. Socket.IO 이벤트

**서버 → 클라이언트 단방향.** 클라이언트는 소켓으로 아무것도 보내지 않는다(입장·퇴장·제출·시작은 모두 HTTP). 인증은 핸드셰이크의 쿠키로 한다.

**이벤트는 방별 룸으로 발행한다.** 입장하면 그 방의 룸에 join하고, 퇴장하거나 방이 닫히면 leave한다. 어느 방에도 속하지 않은 소켓은 어떤 방의 이벤트도 받지 않는다.

| 이벤트 | 시점 | 페이로드 |
|---|---|---|
| `room:state` | 룸 참여 직후, 그리고 상태·참가자·마감·방장이 바뀔 때마다 | `{room_id, phase, participant_count, capacity, collect_deadline, submit_deadline, result_deadline, host_participant_id, server_now}` |
| `round:revealed` | `playing` 진입 | `{room_id, emotion{idx,label,display,emoji,color}, submit_deadline, server_now}` |
| `round:finalized` | `result` 진입 | 9장의 결과 응답과 같은 형태. 단 `ranked[].is_me`는 **전원 `false`** (아래 참조) |
| `room:closed` | 방 종료 | `{room_id, reason: "timeout" \| "empty" \| "admin"}` |

- 상태 변화는 전부 `room:state` 하나로 전달한다. 접수 창 연장도 이 이벤트의 `collect_deadline` 갱신으로 표현하며 별도 이벤트를 두지 않는다.
- **`room:state`에는 1인용 값을 싣지 않는다.** 방 전체 브로드캐스트라 수신자마다 다른 값을 담을 수 없기 때문이다. `submitted`·`is_host`·`emotion` 같은 개인 상태는 9장의 **방 상태 응답**으로만 내려간다.
- **`host_participant_id`는 공개 사실이므로 소켓에 싣는다.** 개인화가 아니라 "방장은 저 사람"이라는 방 전체의 사실이며, 수신자는 자신의 `participant_id`와 대조해 버튼 노출을 판단한다. 위임이 일어나면 즉시 재발행한다.
- **`round:finalized`의 `is_me`도 같은 이유로 개인화하지 않는다.** 본인 판별이 필요하면 `me.participant_id`를 `ranked[].participant_id`와 대조하거나, `GET /api/rooms/{room_id}/results`를 호출한다 — 이 엔드포인트는 요청자별로 `is_me`를 채워 응답한다.
- **한 사람이 두 방의 이벤트를 동시에 받는 일은 없다.** 한 사람은 하나의 방에만 속하고, 퇴장이 룸 leave를 동반하기 때문이다. 결과를 보다가 다음 방에 들어가면 그 순간 이전 방의 이벤트는 끊긴다.
- 중간 제출 현황(`submission:status`)은 **발행하지 않는다** — MVP는 실시간 결과를 제외한다.
- 배포 시 클라이언트는 `transports: ['websocket']`로 고정한다(롱폴링 폴백은 스티키 세션을 요구한다).

---

## 11. 채점 규칙

1. `probs[emotion_idx] × 100`, 소수 첫째 자리 → `target_score`
2. `target_score` 내림차순으로 `rank` 부여
3. 동점이면 **먼저 제출한 쪽이 상위**
4. `status`가 `no_face`·`failed`·`missed`인 참가자는 **순위에 넣지 않고** `excluded`로 분리
5. 순위 포인트(100/70/50/30)는 **부여하지 않는다** — 1라운드이므로 누적 개념이 없다

---

## 12. Code Style

```python
# app/game/scoring.py
from __future__ import annotations

from pydantic import BaseModel


class Submission(BaseModel):
    participant_id: str
    submitted_at: int          # epoch ms, 서버 수신 시각
    status: SubmissionStatus
    probs: list[float] | None


def rank_submissions(subs: list[Submission], emotion_idx: int) -> RankedResult:
    """표시 점수 내림차순, 동점은 선제출 우선 (11장).

    정렬 키는 원시 확률이 아니라 반올림된 `target_score`다. 화면에 48.8로
    똑같이 보이는 두 사람의 순서를 "먼저 낸 쪽이 위"로 설명할 수 있어야 한다.
    """
    scored = [s for s in subs if s.status == SubmissionStatus.OK and s.probs]
    scored.sort(key=lambda s: (-target_score(s.probs[emotion_idx]), s.submitted_at))
    ...
```

- 타입 힌트 필수. `from __future__ import annotations`는 전방 참조를 위해 계속 쓰되, 3.12이므로 `list[float] | None` 같은 신문법이 Pydantic 모델에서도 그대로 동작한다(백포트 불필요).
- 경계를 넘는 데이터는 전부 Pydantic 모델. dict를 그대로 흘리지 않는다.
- I/O는 async, CPU 작업은 executor.
- 시각은 항상 **epoch ms 정수**. `datetime`을 페이로드에 싣지 않는다.
- 예외 메시지에 이미지·바이트·경로를 넣지 않는다.

---

## 13. Testing Strategy

| 계층 | 도구 | 대상 |
|---|---|---|
| 단위 | pytest | 채점·정렬·동점 처리, 라벨 매핑, 마감 판정, 접수 창 연장 계산 |
| 통합 | pytest + 실제 Redis | 입장 판단표와 원자성, 방 생성 경합, 분산 락, 상태 전이, 마감 후 업로드 거부 |
| 수동 | 브라우저 | 카메라 권한 플로우, 4인 동시 진행 |

**반드시 자동화할 것 (회귀하면 게임이 깨지는 것들)**

- 동시 `정원+1` 요청 → 정확히 정원만큼만 200, 나머지는 `ROOM_FULL` (정원은 하드코딩하지 말고 파라미터화한다)
- 같은 uuid로 재입장 → 자리가 추가 소모되지 않음
- **동시에 두 명이 새 방을 열려 함 → 방이 하나만 생기고 둘 다 그 방에 들어간다**
- `playing`인 방이 있는 동안의 입장 → 새 방이 생기지 않고 `GAME_IN_PROGRESS`
- 살아 있는 방이 모두 `result`일 때의 입장 → 새 방이 생기고 요청자가 방장이며 인원이 1이다
- 두 인스턴스가 동시에 마감을 감지 → `round:finalized`가 방마다 **1회만** 발행
- 마감 1ms 후 도착한 업로드 → 410
- 확률 동점 2건 → 먼저 제출한 쪽이 rank 1
- 방장 이탈 후 grace 경과 → `joined_at`이 가장 빠른 남은 참가자가 방장이 된다
- 원래 방장이 재접속해도 방장으로 돌아오지 않는다
- 비방장의 `POST /api/rooms/{id}/start` → 403 `NOT_HOST`
- **한 명이 퇴장해도 다른 참가자의 방 상태는 변하지 않는다**
- **전원 퇴장 → `result_deadline` 전이라도 방이 `closed`되고 `rooms:live`에서 빠진다**
- 남의 방 결과·사진 조회 → 403 `NOT_IN_ROOM`
- 퇴장 직후 `GET /api/state` → `entry_mode`가 `manual`이다
- 이력이 없는 UUID → `entry_mode`가 `auto`다
- 입장 성공 → `user:{uuid}:recent_exit`이 지워지고 다음 조회에서 `auto`로 돌아온다
- 방이 `closed`될 때 **남아 있던 참가자 전원**에게 이력 플래그가 설정된다
- `ROOM_CAPACITY`를 바꿔도 **이미 만들어진 방의 정원은 그대로**다 (스냅샷 회귀)
- 라운드 중 방장이 이탈해도 자리는 회수되지 않는다 (B-2 회귀)

카메라·브라우저가 필요한 흐름은 자동화하지 않는다(비용 대비 효용 없음). `EmotionEngine`은 테스트에서 고정 확률을 반환하는 fake로 대체한다.

---

## 14. Boundaries

**Always**
- 모든 시각 판단은 서버 기준. 클라이언트가 보낸 시각은 로그용으로도 신뢰하지 않는다
- 상태를 바꾸는 모든 Redis 연산은 Lua 또는 분산 락으로 원자성을 보장한다
- 모든 Redis 키에 TTL을 설정한다
- 이미지는 메모리에서 처리하고, 결과 표시용으로만 Redis에 TTL 120초로 둔다
- 방이 `closed`될 때 이미지 키와 `rooms:live` 항목을 **명시적으로 삭제**한다
- 정원 검사는 **방의 스냅샷 값**으로 한다. 환경변수를 직접 읽지 않는다
- 방장 판정은 서버가 한다. 클라이언트가 보낸 "내가 방장" 주장을 신뢰하지 않는다
- 자원 접근은 **요청자가 그 방에 속해 있는지**를 먼저 확인한다
- 자동 입장 가능 여부는 **서버가 판단해 내려준다**. 클라이언트가 스스로 추론하게 두지 않는다

**Ask first**
- HTTP·Socket 계약 변경 (FE SPEC이 이 문서를 참조한다)
- 의존성 추가
- 타이밍 기본값 변경
- Redis 키 스키마 변경

**Never**
- 이미지 원본·base64·crop·식별 가능한 파생물을 로그에 남기기
- 이미지를 PostgreSQL·오브젝트 스토리지·PV·임시 파일에 쓰기
- 클라이언트가 보낸 점수·순위·제출 시각·방장 여부·방 ID 소속을 신뢰하기
- 방을 되돌리는 전이를 만들기 (생명주기는 단방향이다)
- `rooms:live`에서 지우지 않은 채 방을 종료하기 (죽은 방이 새 방 생성을 영원히 막는다)
- 퇴장한 참가자의 확정된 제출·점수를 지우기 (남은 사람의 결과 화면이 깨진다)
- 파일 선택 업로드 등 카메라 외 제출 경로를 열기
- `femo_web.py`의 Gradio·matplotlib 코드를 서비스 코드로 옮기기
- 얼굴 미검출 시 원본 전체로 재분석하기

---

## 15. Success Criteria

- [ ] 8001·8002 두 인스턴스에 나눠 붙은 같은 방의 참가자가 같은 `phase`·`room_id`·마감 시각을 본다
- [ ] 동시 `정원+1` 요청 중 정확히 정원만큼만 입장에 성공한다
- [ ] 동시에 두 명이 새 방을 열려 해도 방은 하나만 생긴다
- [ ] `round:finalized`가 인스턴스 수와 무관하게 정확히 1회 발행된다
- [ ] 마감 이후 도착한 업로드가 410으로 거부되고 `missed`로 기록된다
- [ ] 결과 응답의 확률 7개 합이 1.0 ± 0.01이고, 인덱스가 7장의 표와 일치한다
- [ ] 결과 종료 20초 후 방이 `closed`되고, 이미지 키와 `rooms:live` 항목이 사라진다
- [ ] 방장이 이탈하면 다음 순서 참가자에게 위임되고, 그 사람에게 `room:state`가 즉시 재발행된다
- [ ] 한 사람이 결과를 건너뛰어도 **같은 방의 다른 사람 화면은 결과 그대로**다
- [ ] 방을 나온 사람이 새로고침해도 `entry_mode`가 `manual`이라 자동으로 입장하지 않는다
- [ ] 방이 종료되면 남아 있던 참가자 전원이 `manual`이 되어, 아무도 자동으로 다음 방에 들어가지 않는다
- [ ] 결과를 보는 중에 다른 사람이 만든 새 방이 열려도, 아직 나가지 않은 사람에게는 그 방의 이벤트가 오지 않는다
- [ ] 서버를 재시작해도 Redis의 TTL로 모든 키가 결국 정리된다
- [ ] 로그 전체를 `grep`해도 이미지 관련 바이트가 나오지 않는다

---

## 16. Open Questions

- 접수 창 만료 시 참가자가 1명이면 그대로 시작한다(최소 인원 1명). 혼자 하는 판이 결과 화면에서 어색하지 않은지는 실제로 돌려봐야 한다
- 결과를 끝까지 본 사람은 다음 방의 접수 창(20초)을 놓칠 수 있다. 방이 여러 개가 되면서 치명적이지는 않게 됐지만(다음 방을 다시 열면 된다), 실제로 얼마나 자주 어긋나는지는 관찰이 필요하다
- `scoring` 단계의 상한 시간을 둘지 — 추론이 5초 타임아웃이고 세마포어 2이면 4명 기준 최악 10초. 현재는 상한 없이 "전원 채점 완료"로 전이한다
