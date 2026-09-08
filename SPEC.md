# Spec: emoselfie-BE

**모듈 id** `backend`
**의존** 없음 (FE가 이 모듈에 의존한다)
**기준 문서** `emoselfie-DOCS/DECISIONS-MVP.md` — 결정의 근거는 그 문서에 있고, 이 문서는 그 결정을 구현 계약으로 옮긴 것이다. 충돌 시 `DECISIONS-MVP.md`가 상위다.
**계약 소유** HTTP 엔드포인트·Socket.IO 이벤트·에러 코드·라벨 매핑의 **원본은 이 문서**다. FE는 이를 소비만 한다.

---

## 1. Objective

URL로 들어온 사람 중 카메라 권한을 허용한 **선착순 4명**이 하나의 감정 주제로 20초 안에 셀카를 제출하면, 7종 감정 확률을 계산해 순위와 함께 돌려주는 **1라운드 게임 서버**.

DB 없이 **Redis만으로** 방·라운드·제출·이미지를 관리하며, 여러 Pod에 떠 있어도 하나의 게임처럼 동작해야 한다.

### 성공의 정의

- 서로 다른 Pod에 붙은 참가자들이 같은 방·같은 라운드·같은 마감 시각을 본다
- 동시에 5명이 입장을 시도하면 정확히 4명만 성공한다
- 라운드 마감 처리가 Pod 수와 무관하게 정확히 1회만 실행된다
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

멀티 인스턴스(8001·8002)를 동시에 띄우는 것이 기본 개발 형태다. Redis pub/sub·분산 락·슬롯 원자성은 인스턴스 1개로는 검증되지 않는다.

---

## 4. Project Structure

```
app/
  main.py            → FastAPI 앱, Socket.IO 마운트, 라이프사이클
  config.py          → 환경변수 (Pydantic Settings)
  deps.py            → 공통 의존성 (쿠키 UUID 추출 등)
  api/
    session.py       → 쿠키 발급, 상태 조회
    room.py          → 입장, 즉시 시작
    submission.py    → 이미지 업로드
    result.py        → 결과 조회, 결과 사진 서빙
    admin.py         → 리셋
    health.py        → healthz / readyz
  game/
    state.py         → 상태 머신 전이 규칙
    scheduler.py     → 마감 감시 루프 (분산 락)
    scoring.py       → 순위·정렬 규칙
    emotions.py      → 라벨 매핑 상수 (7장)
  store/
    keys.py          → Redis 키 네임스페이스
    room.py          → 방·참가자·슬롯
    round.py         → 라운드·제출·이미지
    lock.py          → 분산 락
    scripts/         → Lua 스크립트
  realtime/
    server.py        → Socket.IO 서버, 연결/해제 핸들러
    events.py        → 이벤트 페이로드 모델과 발행 함수
  inference/
    engine.py        → EmotionEngine 인터페이스 (게임 로직이 보는 유일한 면)
    torch_engine.py  → 실제 구현 (모델 로드, 전처리, 추론)
    face.py          → MediaPipe FaceDetector crop
tests/
  unit/              → 채점·정렬·라벨매핑·마감판정
  integration/       → Redis 필요 (슬롯 원자성, 분산 락, 상태 전이)
```

**금지**: `femo_web.py`의 Gradio·matplotlib·URL 입력·monkeypatch를 옮겨오지 않는다. PoC에서 가져오는 것은 모델 종류·라벨 순서·전처리 방식·얼굴 crop 필요성이라는 **사실**뿐이다.

---

## 5. 게임 상태 머신

방은 하나뿐이며 전역 상태를 갖는다.

| phase | 의미 | 진입 조건 |
|---|---|---|
| `idle` | 참가자 0명, 접수 전 | 초기 상태, 리셋 완료 |
| `collecting` | 접수 창 열림 | 첫 참가자 입장 |
| `playing` | 주제 공개 + 촬영·제출 | 정원 충족 / 즉시 시작 / 접수 마감 |
| `scoring` | 채점 진행 | 전원 제출 또는 제출 마감 |
| `result` | 결과 공개 | 채점 완료 |

```
idle ──첫 입장──→ collecting ──┬─ 정원 4명 충족 ─────┐
                    │          ├─ POST /api/start ──┼──→ playing
                    │          └─ collect_deadline ─┘
                    └──참가자 0명(grace 후)──→ idle

playing ──전원 제출 | submit_deadline──→ scoring ──채점 완료──→ result
result ──result_deadline(20초) | 관리자 리셋──→ idle
```

**타이밍 규칙**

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
- 접수 창은 **사람이 들어올 때마다 연장**되며 상한을 넘지 않는다: `min(collect_deadline + EXTEND, first_join + MAX)` (DECISIONS C-1).
  기준은 `now`가 아니라 **현재 마감 시각**이다. `now + EXTEND`로 잡으면 입장할수록 창이 짧아져 연장이 아니라 단축이 된다.
- **재입장은 연장하지 않는다.** 새로 들어온 사람이 아니다 (B-3).
- `playing` 이후 입장 시도는 거부한다(`GAME_IN_PROGRESS`).

---

## 6. Redis 키 스키마

접두사 `emoselfie:`. **모든 키에 TTL을 둔다** — 서버가 죽어도 방이 영구히 잠기지 않아야 한다.

| 키 | 타입 | 내용 | TTL |
|---|---|---|---|
| `room:state` | hash | `phase`, `round_id`, `emotion_idx`, `first_join_at`, `collect_deadline`, `submit_deadline`, `result_deadline` | 30분 |
| `room:participants` | hash | `uuid` → JSON `{participant_id, joined_at, disconnected_at}` | 30분 |
| `room:slots` | string | 점유 수 카운터 (Lua로 원자 증가) | 30분 |
| `round:{round_id}:submissions` | hash | `uuid` → JSON `{submitted_at, status, probs[7], target_score, rank}` | 10분 |
| `round:{round_id}:image:{uuid}` | string | JPEG 바이트 | **120초** |
| `lock:{name}` | string | 분산 락 (`SET NX PX`) | 5초 |

**원자성 규칙**

- 슬롯 획득은 **Lua 스크립트 1회 호출**로 처리한다: 정원 확인 → 기존 참가자면 재입장 → 아니면 증가 + 참가자 등록. 애플리케이션 코드에서 read-then-write 하지 않는다.
- 상태 전이(`collecting→playing`, `playing→scoring`, `scoring→result`, `result→idle`)는 **`lock:transition`을 잡은 Pod만** 수행한다. 락 획득 실패는 정상 흐름이며 조용히 넘어간다.
- 마감 감시는 각 Pod가 1초 주기로 돌되, 실제 전이는 위 락으로 1회만 일어난다.

**리셋** — `result_deadline` 도달 또는 관리자 호출 시 `round:{id}:*`를 명시적으로 삭제하고 `room:*`을 초기화한다. TTL 만료에 의존하지 않는다.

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

| 메서드 | 경로 | 설명 | 성공 | 실패 |
|---|---|---|---|---|
| `GET` | `/api/state` | 현재 방 상태 + 내 참가 여부. 새로고침 복원용 | 200 (방 상태 응답) | — |
| `POST` | `/api/join` | 카메라 권한 허용 후 호출. 슬롯 획득 | 200 (방 상태 응답) | 409 `ROOM_FULL` / 409 `GAME_IN_PROGRESS` |
| `POST` | `/api/start` | 접수 창 즉시 종료 | 204 | 403 `NOT_FIRST_JOINER` / 409 `WRONG_PHASE` |
| `POST` | `/api/rounds/{round_id}/submissions` | multipart 이미지 업로드, 필드명 `image` | 202 | 409 `ALREADY_SUBMITTED` / 410 `DEADLINE_PASSED` / 413 `IMAGE_TOO_LARGE` / 400 `INVALID_IMAGE` |
| `GET` | `/api/rounds/{round_id}/results` | 결과 목록 | 200 | 409 `NOT_READY` |
| `GET` | `/api/rounds/{round_id}/images/{participant_id}` | 결과 사진 바이트 | 200 `image/jpeg` | 404 `IMAGE_GONE` |
| `POST` | `/api/admin/reset` | 강제 리셋. 헤더 `X-Admin-Token` | 204 | 401 |
| `GET` | `/healthz` | liveness | 200 | — |
| `GET` | `/readyz` | 모델 로드 완료 후 200 | 200 | 503 |

**공통 규칙**

- 모든 요청에 대해 미들웨어가 쿠키를 확인하고, 없으면 UUID v4를 발급한다. 속성: `HttpOnly`, `SameSite=Lax`, `Max-Age=1년`, `Secure`는 `COOKIE_SECURE` 환경변수로 분기.
- 쿠키가 `HttpOnly`라 클라이언트가 읽을 수 없으므로, **`/api/state`와 `/api/join` 응답에 본인 uuid를 포함**한다(닉네임 대용 표시).
- 모든 응답에 `server_now`(epoch ms)를 포함해 클라이언트가 시계 오차를 보정하게 한다.
- 이미지 응답에는 `Cache-Control: no-store`.
- 업로드 상한 10MB. 초과 시 본문을 끝까지 읽지 않고 거부한다.
- 업로드 multipart 필드명은 **`image`** 고정이다. 다른 이름으로 보내면 FastAPI가 422로 거부한다.
- **제출 판정 기준은 서버 수신 시각**이다. 클라이언트가 보낸 시각은 어떤 판단에도 쓰지 않는다.

### 방 상태 응답 형태

`GET /api/state`와 `POST /api/join`(200)은 **같은 본문**을 돌려준다. 입장 직후 상태를 한 번의 왕복으로 받게 하고, 클라이언트가 파싱 코드를 하나만 두게 하기 위한 것이다.

```json
{
  "phase": "playing",
  "participant_count": 3,
  "capacity": 4,
  "round_id": "r_01H...",
  "collect_deadline": null,
  "submit_deadline": 1788772650000,
  "result_deadline": null,
  "emotion": {"idx": 3, "label": "Surprise", "display": "놀람", "emoji": "😲", "color": "#8F66FF"},
  "server_now": 1788772631000,
  "me": {
    "uuid": "3f2a...",
    "participant_id": "p_1",
    "joined": true,
    "is_first_joiner": true,
    "submitted": false
  }
}
```

- 최상위 필드는 10장 `room:state` 이벤트의 **상위집합**이다. 소켓 `room:state`는 방 전체 브로드캐스트라 1인용 값을 실을 수 없으므로, **공유 상태는 소켓·개인 상태는 이 응답**으로 갈랐다. `me`가 그 경계다.
- `emotion`은 **`playing` 진입 이후에만** 채운다. 그전에는 `null`이다 — `collecting` 단계에서 내려주면 주제가 미리 새어나간다. 객체 형태는 아래 결과 응답의 것과 동일하다.
- `round_id`와 각 `*_deadline`은 해당 단계가 아니면 `null`이다.
- `me.joined`가 `false`면 쿠키 주인이 아직 참가자가 아니라는 뜻이고, 이때 `participant_id`도 `null`이다.
- `me.is_first_joiner`는 "지금 시작" 버튼 노출 조건이다(DECISIONS C-3). 쿠키가 `HttpOnly`라 클라이언트가 스스로 판단할 수 없으므로 서버가 내린다.
- `me.submitted`는 이 라운드에 제출을 확정했는지만 나타내는 boolean이다. 새로고침 시 촬영 화면과 대기 화면을 가르는 유일한 근거다.

### 결과 응답 형태

```json
{
  "round_id": "r_01H...",
  "emotion": {"idx": 3, "label": "Surprise", "display": "놀람", "emoji": "😲", "color": "#8F66FF"},
  "result_deadline": 1788772650000,
  "server_now": 1788772631000,
  "ranked": [
    {"participant_id": "p_1", "uuid": "3f2a...", "rank": 1, "target_score": 48.8,
     "probs": [0.086,0.488,0.101,0.016,0.022,0.205,0.081],
     "image_url": "/api/rounds/r_01H.../images/p_1", "is_me": true}
  ],
  "excluded": [
    {"participant_id": "p_4", "uuid": "9c1b...", "status": "missed"},
    {"participant_id": "p_3", "uuid": "77de...", "status": "no_face"}
  ]
}
```

---

## 10. Socket.IO 이벤트

**서버 → 클라이언트 단방향.** 클라이언트는 소켓으로 아무것도 보내지 않는다(제출·시작은 HTTP). 인증은 핸드셰이크의 쿠키로 한다.

| 이벤트 | 시점 | 페이로드 |
|---|---|---|
| `room:state` | 연결 직후, 그리고 상태·참가자·마감이 바뀔 때마다 | `{phase, participant_count, capacity, collect_deadline, submit_deadline, result_deadline, round_id, server_now}` |
| `round:revealed` | `playing` 진입 | `{round_id, emotion{idx,label,display,emoji,color}, submit_deadline, server_now}` |
| `round:finalized` | `result` 진입 | 9장의 결과 응답과 같은 형태. 단 `ranked[].is_me`는 **전원 `false`** (아래 참조) |
| `room:reset` | `idle` 복귀 | `{reason: "auto" \| "admin"}` |

- 상태 변화는 전부 `room:state` 하나로 전달한다. 접수 창 연장도 이 이벤트의 `collect_deadline` 갱신으로 표현하며 별도 이벤트를 두지 않는다.
- **`room:state`에는 1인용 값을 싣지 않는다.** 방 전체 브로드캐스트라 수신자마다 다른 값을 담을 수 없기 때문이다. `submitted`·`is_first_joiner`·`emotion` 같은 개인 상태는 9장의 **방 상태 응답**으로만 내려간다. 새로고침 복원이 `GET /api/state`를 거치는 이유가 이것이다.
- **`round:finalized`의 `is_me`도 같은 이유로 개인화하지 않는다.** 한 번 발행되는 브로드캐스트라 수신자마다 다른 값을 실을 수 없으므로 `ranked[]`의 모든 항목이 `is_me: false`로 내려간다. 본인 판별이 필요하면 `GET /api/state`(또는 `/api/join`) 응답의 `me.participant_id`를 `ranked[].participant_id`와 대조한다. 개인화된 `is_me`가 필요하면 `GET /api/rounds/{round_id}/results`를 호출한다 — 이 엔드포인트는 요청자별로 `is_me`를 정확히 채워 응답한다.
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
| 통합 | pytest + 실제 Redis | 슬롯 원자성, 분산 락, 상태 전이, 마감 후 업로드 거부 |
| 수동 | 브라우저 | 카메라 권한 플로우, 4인 동시 진행 |

**반드시 자동화할 것 (회귀하면 게임이 깨지는 것들)**

- 동시 5요청 → 정확히 4개만 200, 나머지는 `ROOM_FULL`
- 같은 uuid로 재입장 → 슬롯이 추가 소모되지 않음
- 두 인스턴스가 동시에 마감을 감지 → `round:finalized`가 **1회만** 발행
- 마감 1ms 후 도착한 업로드 → 410
- 확률 동점 2건 → 먼저 제출한 쪽이 rank 1

카메라·브라우저가 필요한 흐름은 자동화하지 않는다(비용 대비 효용 없음). `EmotionEngine`은 테스트에서 고정 확률을 반환하는 fake로 대체한다.

---

## 14. Boundaries

**Always**
- 모든 시각 판단은 서버 기준. 클라이언트가 보낸 시각은 로그용으로도 신뢰하지 않는다
- 상태를 바꾸는 모든 Redis 연산은 Lua 또는 분산 락으로 원자성을 보장한다
- 모든 Redis 키에 TTL을 설정한다
- 이미지는 메모리에서 처리하고, 결과 표시용으로만 Redis에 TTL 120초로 둔다
- 라운드 종료·리셋 시 이미지 키를 **명시적으로 삭제**한다

**Ask first**
- HTTP·Socket 계약 변경 (FE SPEC이 이 문서를 참조한다)
- 의존성 추가
- 타이밍 기본값 변경
- Redis 키 스키마 변경

**Never**
- 이미지 원본·base64·crop·식별 가능한 파생물을 로그에 남기기
- 이미지를 PostgreSQL·오브젝트 스토리지·PV·임시 파일에 쓰기
- 클라이언트가 보낸 점수·순위·제출 시각을 신뢰하기
- 파일 선택 업로드 등 카메라 외 제출 경로를 열기
- `femo_web.py`의 Gradio·matplotlib 코드를 서비스 코드로 옮기기
- 얼굴 미검출 시 원본 전체로 재분석하기

---

## 15. Success Criteria

- [ ] 8001·8002 두 인스턴스에 나눠 붙은 참가자가 같은 `phase`·`round_id`·마감 시각을 본다
- [ ] 동시 5요청 중 정확히 4개만 입장에 성공한다
- [ ] `round:finalized`가 인스턴스 수와 무관하게 정확히 1회 발행된다
- [ ] 마감 이후 도착한 업로드가 410으로 거부되고 `missed`로 기록된다
- [ ] 결과 응답의 확률 7개 합이 1.0 ± 0.01이고, 인덱스가 7장의 표와 일치한다
- [ ] 결과 종료 20초 후 방이 `idle`로 돌아가고, 이미지 키가 사라진다
- [ ] 서버를 재시작해도 Redis의 TTL로 모든 키가 결국 정리된다
- [ ] 로그 전체를 `grep`해도 이미지 관련 바이트가 나오지 않는다

---

## 16. Open Questions

- 접수 창 만료 시 참가자가 1명이면 그대로 시작한다(최소 인원 1명). 혼자 하는 판이 결과 화면에서 어색하지 않은지는 실제로 돌려봐야 한다
- `scoring` 단계의 상한 시간을 둘지 — 추론이 5초 타임아웃이고 세마포어 2이면 4명 기준 최악 10초. 현재는 상한 없이 "전원 채점 완료"로 전이한다
