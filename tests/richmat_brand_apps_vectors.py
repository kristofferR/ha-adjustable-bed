"""Nisco Base, Velocity Sleep, 普托米亚 and Position Beds as their accepted reports list them.

``fixtures/richmat_brand_apps.json.gz`` holds every offered product: its keys as
gesture, key and save key, its alarm keys, motors, sides and page flags, and
every fixed frame of the four reports.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

FROZEN = json.loads(
    gzip.decompress((Path(__file__).parent / "fixtures/richmat_brand_apps.json.gz").read_bytes())
)
PRODUCTS = FROZEN["products"]
SPEAKER = frozenset({0xC4, *range(0xD2, 0xD9)})


def keys(app: str, code: str) -> set[tuple[str, int, int]]:
    """Each (gesture, key, save key) this product's buttons send, zero when it has no save."""
    listed = {(row[0], row[1], row[2]) for row in PRODUCTS[app][code]["keys"]}
    # The report lists the therapy, volume and voice keys by product; each is one frame.
    extra = FROZEN["pages"]["extra_keys"].get(code, ()) if app == "nisco_base" else ()
    return listed | {("once", key, 0) for key in extra}


def _long(*body: int) -> bytes:
    frame = bytes((0x6E, 0x20, len(body) + 4, *body))
    return frame + bytes([sum(frame) & 255])


def _light_timer(seconds: int) -> bytes:
    frame = b"\x6e\x0b" + (seconds or 0xFFFF).to_bytes(2, "big")
    return frame + bytes([sum(frame) & 255])


STRIP = {
    "on": bytes.fromhex("6e20090404010001a1"),
    "off": bytes.fromhex("6e20090404010000a0"),
    **{
        f"effect {number}": bytes.fromhex(frame)
        for number, frame in enumerate((
            "6e200a040501000103a6", "6e200a040501000105a8", "6e200a040501000102a5", "6e200804060100a1",
            "6e200a040501000202a6", "6e200a040501000203a7", "6e200a040501000201a5", "6e200a040501000204a8",
        ))
    },
    **{
        f"{minutes} min": _long(4, 2, 1, 0, minutes >> 8, minutes & 255)
        for minutes in (5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390, 480)
    },
}
SHADES = {
    shade: bytes.fromhex(frame)
    for shade, frame in {
        "off": "6e20090404010000a0", "warm": "6e200b04010100ff8c143e",
        "neutral": "6e200b04010100ffdc78f2", "cool": "6e200b04010100ffffff9c",
    }.items()
}
SOUNDS = {
    sound: bytes.fromhex(frame)
    for sound, frame in {
        "off": "6e20090904010000a5", "white": "6e200a090401000201a9",
        "pink": "6e200a090401000202aa", "brown": "6e200a090401000203ab",
    }.items()
}
STEPS = {
    f"{seconds} s": _light_timer(seconds)
    for seconds in (300, 450, 600, 750, 900, 1080, 1260, 1440, 1620, 1800, 7200, 12600, 18000, 23400, 28800)
}
SLIDER = {f"{seconds} s": _light_timer(seconds) for seconds in range(0, 901, 60)}


def page_frames(app: str, code: str) -> dict[str, bytes]:
    """The long frames of the pages this product shows, by what they do."""
    product, pages = PRODUCTS[app][code], FROZEN["pages"]
    frames: dict[str, bytes] = {}
    if app != "nisco_base":
        return {f"light {name}": frame for name, frame in SLIDER.items()} if product["light"] else {}
    if product["strip"]:
        frames |= {f"strip {name}": frame for name, frame in STRIP.items()}
    elif product["light"]:
        frames |= {f"light {name}": frame for name, frame in STEPS.items()}
    if code in pages["sounds"]:
        frames |= {f"sound {name}": frame for name, frame in SOUNDS.items()}
    if code in pages["shades"]:
        frames |= {f"shade {name}": frame for name, frame in SHADES.items()}
    return frames


def page_keys(app: str, code: str) -> set[int]:
    """The keys of the speaker page and the plain light page's off key."""
    product, pages = PRODUCTS[app][code], FROZEN["pages"]
    found = {0x75} if product["light"] and not product.get("strip") else set()
    if product.get("music"):
        found |= SPEAKER if product["usb"] else SPEAKER - {0xC4}
    if code in pages["motor_shake"] and app == "nisco_base":
        found.add(0x85)
    return found
