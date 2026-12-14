"""External randomness is a wire input. A seed is useful only to the authoring harness."""

from __future__ import annotations

import random
import secrets
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import patch


@contextmanager
def draw_inputs(
    seed: int, *, saved: list[list[Any]] | None, recorded: list[list[Any]],
) -> Generator[None]:
    """Replay actual values, including integers that would lose bits as JSON numbers."""
    rng = random.Random(seed)
    real_random = random.random
    # choice can already be imported by value. Instrument its bound
    # generator so both forms of import consume the same stored index.
    generator: Any = random.choice.__self__
    pick = generator._randbelow

    def valid(kind: str, size: int, data: str) -> bool:
        if kind in {"hex", "bytes"}:
            return len(data) == size * 2 and bytes.fromhex(data).hex() == data
        if kind == "fraction":
            return 0 <= float.fromhex(data) < 1
        number = int(data, 16)
        return number >= 0 and (number.bit_length() <= size if kind == "bits" else number < size)

    def value(kind: str, size: int, make: Callable[[], str]) -> str:
        if saved is None:
            data = make()
        else:
            index = len(recorded)
            if index >= len(saved) or saved[index][:2] != [kind, size]:
                raise ValueError(f"unexpected random input {index}: {kind}({size})")
            data = saved[index][2]
            if not isinstance(data, str) or not valid(kind, size, data):
                raise ValueError(f"invalid random input {index}: {kind}({size})")
        recorded.append([kind, size, data])
        return data

    def randbits(bits: int) -> int:
        return int(value("bits", bits, lambda: format(rng.getrandbits(bits), "x")), 16)

    def randbelow(limit: int) -> int:
        return int(value("below", limit, lambda: format(rng.randrange(limit), "x")), 16)

    def index(limit: int) -> int:
        return int(value("index", limit, lambda: format(pick(limit), "x")), 16)

    def token_bytes(nbytes: int | None = None) -> bytes:
        count = 32 if nbytes is None else nbytes
        return bytes.fromhex(value("bytes", count, lambda: rng.randbytes(count).hex()))

    def token_hex(nbytes: int | None = None) -> str:
        count = 32 if nbytes is None else nbytes
        return value("hex", count, lambda: rng.randbytes(count).hex())

    def fraction() -> float:
        return float.fromhex(value("fraction", 53, lambda: float(real_random()).hex()))

    with ExitStack() as stack:
        stack.callback(random.setstate, random.getstate())
        random.seed(seed)
        stack.enter_context(patch.object(secrets, "randbits", randbits))
        stack.enter_context(patch.object(secrets, "randbelow", randbelow))
        stack.enter_context(patch.object(secrets, "token_bytes", token_bytes))
        stack.enter_context(patch.object(secrets, "token_hex", token_hex))
        stack.enter_context(patch.object(random, "random", fraction))
        stack.enter_context(patch.object(generator, "_randbelow", index))
        yield
        if saved is not None and recorded != saved:
            raise ValueError(f"consumed {len(recorded)} of {len(saved)} random inputs")
