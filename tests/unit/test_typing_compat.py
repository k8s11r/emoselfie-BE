"""SPEC 12장의 코드 스타일이 이 인터프리터에서 실제로 동작하는지 고정한다.

Python 3.9에서는 Pydantic v2가 애노테이션을 런타임에 평가하면서
PEP 604(`list[float] | None`)가 TypeError로 깨진다. 3.12 상향의 근거가
이것이므로, 인터프리터가 되돌아가면 이 테스트가 먼저 실패해야 한다.
"""

from __future__ import annotations

import sys

from pydantic import BaseModel


class _Sample(BaseModel):
    probs: list[float] | None = None


def test_interpreter_is_at_least_312() -> None:
    assert sys.version_info >= (3, 12), "DECISIONS L-7은 Python 3.12를 고정한다"


def test_pep604_union_works_in_pydantic_model() -> None:
    assert _Sample(probs=[0.1, 0.2]).probs == [0.1, 0.2]
    assert _Sample().probs is None
