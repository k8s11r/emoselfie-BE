"""실제 추론 구현 (SPEC 7장·8장).

파이프라인은 PoC `femo.py`가 입증한 것을 그대로 따른다:

    JPEG → 디코드 → 최대 얼굴 crop → 224×224 NEAREST → RGB→BGR 뒤집기
         → 채널 평균 감산 → ResNet50 → softmax → 확률 7개

`/255` 정규화와 ImageNet mean/std를 **추가하지 않는다.** 전처리는 모델 버전의
일부다 (BE 가이드 6장).

로그·예외 메시지에 이미지 바이트·crop·경로를 남기지 않는다 (F-5).
"""

from __future__ import annotations

import asyncio
import io
import logging
import os

import torch
from huggingface_hub import hf_hub_download
from PIL import Image
from torchvision import transforms

from app.game.emotions import EMOTION_COUNT
from app.inference.arch import ResNet50
from app.inference.engine import Prediction
from app.inference.face import FaceCropper, resolve_detector_path

logger = logging.getLogger(__name__)

MODEL_REPO = "ElenaRyumina/face_emotion_recognition"
MODEL_FILE = "FER_static_ResNet50_AffectNet.pt"

# 저자 Space와 동일한 전처리 상수. 변경 금지 (SPEC 7장).
BGR_MEAN = (91.4953, 103.8827, 131.0912)
INPUT_SIZE = (224, 224)

INFERENCE_TIMEOUT_SEC = 5.0
MAX_CONCURRENT_INFERENCE = 2


class _PreprocessInput(torch.nn.Module):
    """RGB→BGR 뒤집기 + 채널별 평균 감산."""

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x.to(torch.float32)
        x = torch.flip(x, dims=(0,))
        for channel, mean in enumerate(BGR_MEAN):
            x[channel, :, :] -= mean
        return x


class TorchEmotionEngine:
    """프로세스당 1회 로드한다. 요청마다 로드하지 않는다 (BE 가이드 18장)."""

    def __init__(
        self, *, model_path: str = "", detector_path: str = "", cache_dir: str = ""
    ) -> None:
        self._model_path = model_path
        self._detector_path = detector_path
        self._cache_dir = cache_dir or os.path.join(os.getcwd(), ".models")
        self._model: torch.nn.Module | None = None
        self._cropper: FaceCropper | None = None
        self._transform = transforms.Compose([transforms.PILToTensor(), _PreprocessInput()])
        self._semaphore: asyncio.Semaphore | None = None
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None

    def load(self) -> None:
        """startup에서 1회. 이후 readyz가 200이 된다."""
        torch.set_num_threads(1)

        weights = self._model_path or hf_hub_download(repo_id=MODEL_REPO, filename=MODEL_FILE)
        model = ResNet50(EMOTION_COUNT, channels=3)
        model.load_state_dict(torch.load(weights, map_location="cpu"))
        model.eval()
        self._model = model

        self._cropper = FaceCropper(resolve_detector_path(self._detector_path, self._cache_dir))
        logger.info("감정 모델 로드 완료")

    def close(self) -> None:
        """shutdown에서 부른다. 얼굴 검출기를 닫지 않으면 프로세스가 안 죽는다."""
        if self._cropper is not None:
            self._cropper.close()
            self._cropper = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        """실행 중인 루프에 묶인 세마포어를 돌려준다.

        `__init__`에서 만들면 그때의 루프(혹은 루프 없음)에 묶여, 루프가 갈리면
        대기 시점에 멎는다. 운영은 프로세스당 루프가 하나라 드러나지 않지만
        reload·임베디드 실행·테스트에서 터진다. Socket.IO 매니저와 같은 종류의
        문제라 같은 방식으로 처리한다.
        """
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_INFERENCE)
            self._semaphore_loop = loop
        return self._semaphore

    @property
    def ready(self) -> bool:
        return self._model is not None and self._cropper is not None

    async def predict(self, image_bytes: bytes) -> Prediction:
        """CPU 작업을 executor로 넘기고 동시 실행을 2로 제한한다.

        추론이 이벤트 루프를 붙잡으면 다른 요청과 소켓 이벤트가 전부 멎는다.
        """
        async with self._get_semaphore():
            loop = asyncio.get_running_loop()
            try:
                probs = await asyncio.wait_for(
                    loop.run_in_executor(None, self._infer_sync, image_bytes),
                    timeout=INFERENCE_TIMEOUT_SEC,
                )
            except TimeoutError:
                logger.warning("추론 타임아웃")
                return Prediction(status="failed")
            except Exception:
                # 메시지에 바이트가 섞이지 않도록 예외 내용을 싣지 않는다.
                logger.exception("추론 실패")
                return Prediction(status="failed")

        if probs is None:
            return Prediction(status="no_face")
        return Prediction(status="ok", probs=probs)

    def _infer_sync(self, image_bytes: bytes) -> list[float] | None:
        """executor 스레드에서 돈다. None은 얼굴 미검출을 뜻한다."""
        assert self._model is not None and self._cropper is not None

        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        face = self._cropper.crop_largest(image)
        if face is None:
            return None  # 원본 전체로 재분석하지 않는다 (E-6)

        tensor = torch.unsqueeze(
            self._transform(face.resize(INPUT_SIZE, Image.Resampling.NEAREST)), 0
        )
        with torch.no_grad():
            logits = self._model(tensor)
        return torch.softmax(logits, dim=1)[0].tolist()
