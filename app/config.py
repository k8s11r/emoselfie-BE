"""환경변수 기반 설정.

기본값의 출처는 SPEC 5장(타이밍)과 DECISIONS-MVP.md다. 여기서만 정의하고
다른 모듈은 `get_settings()`를 통해 읽는다.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Store ---
    redis_url: str = "redis://localhost:6379/0"

    # --- 쿠키 (DECISIONS G-1 / G-2) ---
    # 로컬 http에서 Secure를 붙이면 UUID 식별이 통째로 깨진다.
    cookie_secure: bool = False

    # --- 관리자 ---
    admin_token: str = "dev-admin-token"

    # --- 타이밍 (SPEC 5장) ---
    collect_window_sec: int = 20
    collect_extend_sec: int = 5
    collect_max_sec: int = 40
    submit_window_sec: int = 20
    result_window_sec: int = 20
    room_capacity: int = 4
    disconnect_grace_sec: int = 15

    # --- 업로드 (SPEC 9장) ---
    max_upload_bytes: int = 10 * 1024 * 1024

    # --- 모델 가중치 경로 (DECISIONS L-10) ---
    # 비우면 huggingface_hub / URL로 내려받는다.
    emotion_model_path: str = ""
    face_detector_path: str = ""
    model_cache_dir: str = ""

    # 테스트·개발에서 모델 로드를 건너뛴다. readyz는 503으로 남는다.
    skip_model_load: bool = False


@lru_cache
def get_settings() -> Settings:
    """프로세스당 1회만 읽는다."""
    return Settings()
