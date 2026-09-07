"""이미지 유효성 검사.

PIL은 추론 계층에만 둔다. 게임·API 계층은 이 함수만 부른다 (SPEC 8장).
"""

from __future__ import annotations

import io

from PIL import Image


def is_decodable(data: bytes) -> bool:
    """실제로 디코드 가능한 이미지인지 본다.

    `verify()`는 헤더만 읽으므로 값싸다. 예외는 삼키고 불리언만 돌려준다 —
    예외 메시지에 바이트가 섞여 로그로 새어나가지 않게 하기 위해서다.
    """
    try:
        Image.open(io.BytesIO(data)).verify()
    except Exception:  # noqa: BLE001
        return False
    return True
