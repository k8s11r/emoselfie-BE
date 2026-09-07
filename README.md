# emoselfie-BE

URL로 들어온 사람 중 카메라 권한을 허용한 **선착순 4명**이 하나의 감정
주제로 20초 안에 셀카를 제출하면, 7종 감정 확률을 계산해 순위와 함께
돌려주는 **1라운드 게임 서버**.

계약(HTTP·Socket.IO·에러 코드·라벨 매핑)의 원본은 [SPEC.md](SPEC.md)다.
구현 계획과 진행 상황은 [tasks/plan.md](tasks/plan.md)·[tasks/todo.md](tasks/todo.md)에 있다.

## 준비

```bash
# Python 3.12 (검증된 조합. DECISIONS-MVP.md L-7 참조)
~/.pyenv/versions/3.12.7/bin/python -m venv .venv
./.venv/bin/pip install -r requirements-dev.txt

# Redis
docker run -d --name emoselfie-redis -p 6379:6379 redis:7-alpine

cp .env.example .env
```

모델 가중치(`FER_static_ResNet50_AffectNet.pt`, `blaze_face_short_range.tflite`)는
커밋되어 있지 않다. `EMOTION_MODEL_PATH`·`FACE_DETECTOR_PATH`를 비워 두면
첫 startup에서 HuggingFace/URL로 자동으로 받는다(캐시됨). 개발 중 모델
로드를 건너뛰려면(게임 규칙만 테스트) `.env`에 `SKIP_MODEL_LOAD=true`를 둔다
— 이 경우 `/readyz`는 계속 503이다.

## 실행

멀티 인스턴스(8001·8002)를 동시에 띄우는 것이 **기본 개발 형태**다. Redis
pub/sub·분산 락·슬롯 원자성은 인스턴스 1개로는 검증되지 않는다.

```bash
./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8001 --reload   # 터미널 1
./.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8002 --reload   # 터미널 2
```

```bash
curl :8001/healthz          # 200 (프로세스 생존)
curl :8001/readyz           # 모델 로드 완료 후 200, 그전까지 503
curl :8001/api/state        # 방 상태 + 쿠키 발급
```

## 테스트

```bash
./.venv/bin/pytest -q                                    # 전체 (Redis 필요)
./.venv/bin/pytest tests/unit -q                          # 단위만 (Redis 불필요)
./.venv/bin/pytest --cov=app --cov-report=term-missing    # 커버리지
./.venv/bin/ruff check app tests
./.venv/bin/ruff format app tests
```

일부 통합 테스트(`-k multiinstance`)는 uvicorn 서브프로세스를 실제로 두 개
띄워 분산 정확성(슬롯 원자성, `round:revealed`/`round:finalized` 1회 발행)을
검증한다. Redis가 없으면 전체가 스킵된다.

## 프로젝트 구조

```
app/
  main.py            → FastAPI 앱, Socket.IO 마운트, 라이프사이클
  config.py           → 환경변수 (Pydantic Settings)
  deps.py             → 공통 의존성 (쿠키 UUID·Redis 클라이언트 추출)
  clock.py            → 서버 시각 단일 출처
  api/
    session.py        → 쿠키 발급, GET /api/state
    room.py            → POST /api/join, /api/start
    submission.py       → POST .../submissions (이미지 업로드)
    result.py           → GET .../results, .../images/{participant_id}
    admin.py            → POST /api/admin/reset
    health.py            → healthz / readyz
    errors.py            → {code, message} 오류 응답
    schemas.py            → 방 상태 응답 모델
  game/
    state.py            → Phase enum, 접수 창 연장 계산
    scheduler.py         → 마감 감시 루프 (분산 락) — 전이 전부 여기
    scoring.py            → 순위·정렬 규칙 (순수 함수)
    result.py              → 결과 응답 조립 (image_url·is_me)
    emotions.py             → 라벨 매핑 상수 (SPEC 7장, 변경 금지)
  store/
    keys.py                → Redis 키 네임스페이스·TTL
    room.py                 → 방·참가자·슬롯 (Lua 슬롯 획득)
    round.py                 → 라운드·제출·이미지
    lock.py                   → 분산 락
    scripts/                  → Lua 스크립트
  realtime/
    server.py                 → Socket.IO 서버
    events.py                  → 이벤트 페이로드·발행 함수
  inference/
    engine.py                  → EmotionEngine 인터페이스 + FakeEngine
    torch_engine.py             → 실제 구현
    face.py                      → MediaPipe FaceDetector crop
    arch.py                       → vendored 모델 아키텍처 (upstream, 수정 금지)
tests/
  unit/                → 채점·정렬·라벨매핑·마감판정 (Redis 불필요)
  integration/           → Redis 필요. 일부는 실제 uvicorn 서브프로세스 2개
```

## 상태 머신

```
idle ──첫 입장──→ collecting ──정원/즉시시작/마감──→ playing
playing ──전원 제출 | 마감──→ scoring ──채점 완료──→ result
result ──20초 | 관리자 리셋──→ idle
```

전이는 전부 `app/game/scheduler.py`의 마감 감시 루프(1초 주기)를 거치며,
실제 쓰기는 `lock:transition`을 잡은 Pod만 수행한다(SPEC 6장).
