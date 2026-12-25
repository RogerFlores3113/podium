"""Whether something is quick, on a machine that can be busy with something else at any moment."""

import time
from collections.abc import Callable


def is_quick(work: Callable[[], object], seconds: float) -> bool:
    """One good try of three is enough, because what is slow by itself is slow each time."""
    return any(_took(work) < seconds for _ in range(3))


def _took(work: Callable[[], object]) -> float:
    began = time.perf_counter()
    work()
    return time.perf_counter() - began
