"""MediaPipe FaceDetector crop (BE 가이드 7장).

다중 얼굴이면 첫 번째가 아니라 **bounding box 면적이 가장 큰** 얼굴을 쓴다.
셀카에서 뒤에 지나가는 사람이 주인공이 되면 안 된다.
"""

from __future__ import annotations

import os
import urllib.request

import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision as mp_vision
from PIL import Image

FACE_DETECTOR_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_detector/"
    "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite"
)


def resolve_detector_path(configured: str, cache_dir: str) -> str:
    """`FACE_DETECTOR_PATH` 우선, 없으면 캐시에 내려받는다 (DECISIONS L-10).

    가중치는 커밋하지 않는다. 배포에서는 hostPath/볼륨으로 붙인다.
    """
    if configured:
        return configured

    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, "blaze_face_short_range.tflite")
    if not os.path.exists(path):
        with urllib.request.urlopen(FACE_DETECTOR_URL, timeout=30) as res:  # noqa: S310
            data = res.read()
        with open(path, "wb") as f:
            f.write(data)
    return path


class FaceCropper:
    def __init__(self, model_path: str) -> None:
        self._detector = mp_vision.FaceDetector.create_from_options(
            mp_vision.FaceDetectorOptions(
                base_options=mp_python.BaseOptions(model_asset_path=model_path)
            )
        )

    def close(self) -> None:
        """네이티브 자원을 푼다.

        닫지 않으면 FaceDetector가 잡은 스레드 때문에 **프로세스가 종료되지
        않는다.** 로컬에서는 테스트가 멎고, 쿠버네티스에서는 Pod가
        terminationGracePeriod를 다 쓰고 SIGKILL을 맞는다.
        """
        self._detector.close()

    def crop_largest(self, image: Image.Image) -> Image.Image | None:
        """가장 큰 얼굴을 잘라낸다. 얼굴이 없으면 None.

        **원본 전체로 폴백하지 않는다** (E-6). 미검출은 미검출로 보고한다.
        """
        arr = np.array(image)
        height, width = arr.shape[:2]

        result = self._detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=arr))
        if not result.detections:
            return None

        box = max(
            (d.bounding_box for d in result.detections),
            key=lambda b: b.width * b.height,
        )
        x0, y0 = max(0, box.origin_x), max(0, box.origin_y)
        x1 = min(width, box.origin_x + box.width)
        y1 = min(height, box.origin_y + box.height)

        face = arr[y0:y1, x0:x1]
        if face.size == 0:
            return None
        return Image.fromarray(face)
