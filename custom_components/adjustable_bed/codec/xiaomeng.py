"""ASCII key frames and peer identity responses used by Xiaomeng."""

import re
from typing import Final

IDENTITY_QUERY: Final = b"get_mac=?\r\n"
_IDENTITY: Final = re.compile(rb"MAC[=:]\s*([0-9A-Fa-f:]{17})", re.ASCII)


def key_frame(key: int, *, pressed: bool | None = None) -> bytes:
    key_text = f"setkey={key:04X}"
    if pressed is not None:
        key_text += ",01" if pressed else ",00"
    return (key_text + "\r\n").encode("ascii")


def identity(data: bytes) -> str | None:
    if match := _IDENTITY.search(data):
        return match[1].decode("ascii").upper()
    return None
