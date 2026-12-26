"""App-local choices of GATT roles and frame envelopes for the Keeson shard."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from . import Route

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
FFE_WRITE = "0000ffe9" + _BT
FFE_STATUS = "0000ffe4" + _BT
UART_WRITE = "6e400002" + _UART
UART_STATUS = "6e400003" + _UART
DOCK_WRITE = "6e400021" + _UART
DOCK_STATUS = "6e400022" + _UART
JSON_WRITE = "0000b002" + _BT
JSON_STATUS = "0000b004" + _BT
DYNASTY_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
DYNASTY_STATUS = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MANUFACTURER = "00002a29" + _BT
SOFTWARE = "00002a28" + _BT

type Carrier = Literal[
    "e5le", "e5be", "e6le", "e6side", "p2", "p2zero", "p2sum", "p3", "aa", "json"
]
KEESON_VARIANTS = frozenset(
    {
        "auto",
        "json",
        "adjustable_lite",
        "mmkdt",
        "ksbt",
        "ksbt04c",
        "ergomotion_sync_mancini",
        "ergomotion_sync_rio_6",
        "ksbt_cr",
        "sleep_harmony",
        "purple",
        "comfortfurniture",
        "heal_every_night",
        "okin_seating",
        "sialiy",
        "simon_li",
        "sino",
        "okin",
        "base",
        "ergomotion",
        "restonic_a",
        "restonic_b",
    }
)


@dataclass(frozen=True)
class Channel:
    tx: str
    rx: str
    carrier: Carrier
    product: str = ""


def channel(route: Route) -> Channel:
    """Select from the configured app, product and visible GATT roles."""
    kind, variant = route.bed_type, route.variant or "auto"
    chars = {char for _, chars in route.layout["services"].items() for char in chars}
    if kind in {"agingplace", "ergo_wellness"} or kind == "keeson" and variant in {"auto", "json"}:
        return Channel(JSON_WRITE, JSON_STATUS, "json")
    if kind in {"ergoguest", "ergosportive", "sleep_assist_pro"}:
        return Channel(UART_WRITE, UART_STATUS, "aa")
    if kind == "axis":
        product = str(route.entry_data.get("product_type", "mancini"))
        return (
            Channel(DOCK_WRITE, DOCK_STATUS, "p2", product)
            if DOCK_WRITE in chars
            else Channel(UART_WRITE, UART_STATUS, "p2", product)
        )
    if kind == "dynasty_base_a" and DYNASTY_WRITE in chars:
        return Channel(DYNASTY_WRITE, DYNASTY_STATUS, "p2", "p2")
    if kind == "betterliving2":
        return {
            "p1": Channel(FFE_WRITE, FFE_STATUS, "e5be", "p1"),
            "p2": Channel(FFE_WRITE, FFE_STATUS, "e6side", "p2"),
            "p3": Channel(UART_WRITE, UART_STATUS, "p3", "p3"),
        }[variant]
    if kind == "jalon":
        if route.entry_data.get("ble_device_name", "").startswith("smartbed"):
            return Channel(UART_WRITE, UART_STATUS, "p3", "24")
        version = "15" if "0000ff20" + _BT in route.layout["services"] else "13"
        return Channel(FFE_WRITE, FFE_STATUS, "e6side", version)
    if kind == "powersbedding":
        tx, rx = (UART_WRITE, UART_STATUS) if UART_WRITE in chars else (FFE_WRITE, FFE_STATUS)
        manufacturer = route.receiver_options.get("manufacturer")
        if manufacturer == "BLE-4.0 Module":
            return Channel(tx, rx, "e6side", "p2")
        if MANUFACTURER in chars:
            return Channel(tx, rx, "e5be", "p1")
        return Channel(tx, rx, "p3", "p3")
    if kind == "ormatek":
        tx, rx = (UART_WRITE, UART_STATUS) if UART_WRITE in chars else (FFE_WRITE, FFE_STATUS)
        return Channel(tx, rx, "p3" if variant == "okin24" else "e6side", variant)
    if kind == "yamada":
        return Channel(FFE_WRITE, FFE_STATUS, "p3" if variant == "p2" else "e6side", variant)
    if kind == "symphony_sleep":
        return (
            Channel(UART_WRITE, UART_STATUS, "p3", "box2")
            if variant == "box2"
            else Channel(FFE_WRITE, FFE_STATUS, "e6side", variant)
        )
    if kind == "somos":
        if variant in {"a", "c"}:
            return Channel(FFE_WRITE, FFE_STATUS, "e6side", variant)
        return Channel(UART_WRITE, UART_STATUS, "p2" if variant == "b" else "p3", variant)
    if kind == "jd_jingzao":
        return Channel(UART_WRITE, UART_STATUS, "p2zero")
    if kind == "kingkoil" or kind == "junasleep" and variant != "b":
        return Channel(UART_WRITE, UART_STATUS, "p2")
    if kind == "keeson":
        if variant in {"adjustable_lite", "ergomotion_sync_mancini", "ergomotion_sync_rio_6", "ksbt", "mmkdt"}:
            return Channel(UART_WRITE, UART_STATUS, "p2")
        if variant in {"ksbt04c", "sleep_harmony"}:
            return Channel(UART_WRITE, UART_STATUS, "p2sum")
        if variant == "ksbt_cr":
            return Channel(UART_WRITE, UART_STATUS, "p3")
        if variant == "purple":
            return Channel(UART_WRITE, UART_STATUS, "p2zero")
        if variant in {
            "comfortfurniture",
            "heal_every_night",
            "okin_seating",
            "sialiy",
            "simon_li",
            "sino",
        }:
            return Channel(FFE_WRITE, FFE_STATUS, "e5be")
        if variant == "okin":
            return Channel(FFE_WRITE, FFE_STATUS, "e6le")
        if variant not in {"base", "ergomotion", "restonic_a", "restonic_b"}:
            raise ValueError(f"unmapped Keeson profile {variant}")
    if kind in {"comfortbase", "dynasty_base_a", "hugel", "konfurt", "movita"}:
        return Channel(FFE_WRITE, FFE_STATUS, "e6side")
    return Channel(
        FFE_WRITE, FFE_STATUS, "e5be" if kind in {"luffabenzpro3", "smartrest"} else "e5le"
    )


def checked(frame: bytes) -> bool:
    return sum(frame) & 0xFF == 0xFF


def key_word(carrier: Carrier, packet: bytes) -> int | None:
    """Return the key from this route's format, or leave a non-key to its app."""
    if carrier in {"e5le", "e5be", "e6le", "e6side"}:
        header = bytes.fromhex("e5fe16" if carrier.startswith("e5") else "e6fe16")
        if not packet.startswith(header):
            return None
        size = 9 if carrier == "e6side" else 8
        if len(packet) != size or not checked(packet):
            raise ValueError(f"invalid {carrier} key {packet.hex()}")
        return int.from_bytes(packet[3:7], "big" if carrier == "e5be" else "little")
    if carrier in {"p2", "p2zero", "p2sum", "p3"}:
        header = b"\x05\x02" if carrier == "p3" else b"\x04\x02"
        if not packet.startswith(header):
            return None
        valid = len(packet) == (6 if carrier == "p2" else 7)
        if carrier in {"p2zero", "p3"} and packet[-1] != 0:
            valid = False
        if carrier == "p2sum" and not checked(packet):
            valid = False
        if not valid:
            raise ValueError(f"invalid {carrier} key {packet.hex()}")
        return int.from_bytes(packet[2:6], "big")
    if carrier == "aa" and packet.startswith(b"\xaa\x03"):
        if (
            len(packet) != 14
            or packet[:7] != bytes.fromhex("aa03000a000401")
            or packet[-2:] != b"\xf3\x55"
            or not checked(packet[5:12])
        ):
            raise ValueError(f"invalid AA key {packet.hex()}")
        return int.from_bytes(packet[7:11], "little")
    return None


def json_command(route: Route, data: bytes) -> tuple[int, int | None]:
    kind = route.bed_type
    message = json.loads(data)
    dvid = (
        route.receiver_options.get("device_id")
        or route.entry_data.get("ergo_wellness_bed_id")
        or route.entry_data.get("ble_device_name")
    )
    if set(message) != {"code", "cmd", "dvid"} or message["dvid"] != dvid:
        raise ValueError("invalid JSON bed identity or envelope")
    code, body = message["code"], message["cmd"]
    if type(code) is not int or not isinstance(body, dict):
        raise ValueError("invalid JSON command")
    key = body.get("key")
    word = None
    if key is not None:
        if not isinstance(key, str) or re.fullmatch("[0-9a-fA-F]{8}", key) is None:
            raise ValueError("invalid JSON key")
        word = int(key, 16)
    if code == 2:
        if kind in {"agingplace", "ergo_wellness"} and set(body) == {"key", "km"}:
            if word not in (0x08020000, 0x10000000, 0x20000000) or body["km"] != 2:
                raise ValueError("invalid JSON fixed-mode key")
            return code, word
        if set(body) != {"key", "ctrm", "km", "keykt"} or word is None:
            raise ValueError("invalid JSON key command")
        modes = body["ctrm"], body["km"], body["keykt"]
        app_modes = {(0, 1, 0), (1, 1, 0), (0, 5, 1), (1, 5, 1)}
        if kind == "agingplace":
            app_modes.add((1, 6, 0))
        generic_modes = {(0, 1, 0), (1, 1, 0), (0, 3, 1), (1, 3, 1)}
        if modes not in (generic_modes if kind == "keeson" else app_modes):
            raise ValueError(f"invalid JSON press mode {modes}")
        if word == 0 and modes != (0, 1, 0):
            raise ValueError("invalid JSON release")
    elif kind == "keeson" or code not in {4, 8, 9, 10}:
        raise ValueError(f"unknown JSON operation {code}")
    elif code in {8, 9}:
        limit = 3600 if code == 8 else 1800
        if (
            body.keys() != {"bright", "cmd", "dummy", "key", "massagT"}
            or word != 0
            or body["cmd"] != code + 8
            or body["bright"] != 0
            or body["dummy"] != 0
            or type(body["massagT"]) is not int
            or not 60 <= body["massagT"] <= limit
            or body["massagT"] % 60
        ):
            raise ValueError("invalid JSON timer")
    elif code == 10 and not (
        set(body) == {"B", "G", "R", "bright", "cmd", "dummy", "key"}
        and word == 0
        and body["cmd"] == 187
        and body["dummy"] == 0
    ):
        raise ValueError("invalid JSON lamp command")
    return code, word


_CLOCK_ROUTES = {
    "betterliving2",
    "comfortbase",
    "dynasty_base_a",
    "gardaflex",
    "jalon",
    "konfurt",
    "movita",
    "ormatek",
    "powersbedding",
    "soflier",
    "symphony_sleep",
    "tempur_china",
    "yamada",
}
_ALARM_ROUTES = _CLOCK_ROUTES - {"gardaflex", "soflier"}
_STATUS_QUERY = b"\x00\xb0"
_LITERALS = {
    "axis": {bytes.fromhex("030610b700"), bytes.fromhex("030610b701"), _STATUS_QUERY},
    "hugel": {bytes.fromhex("e1800599")},
    "purple": {_STATUS_QUERY, b"\x01\xc0\x00", b"\x01\x05\x00", b"\x01\x05\x01"},
    "tempur_china": {bytes.fromhex("04020000000000")},
    **dict.fromkeys(
        ("junasleep", "kingkoil", "jd_jingzao", "somos", "adjustable_lite", "ksbt", "mmkdt"),
        frozenset({_STATUS_QUERY}),
    ),
}


def extra_frame(kind: str, wire: Channel, packet: bytes) -> None:
    """Validate non-key requests in their recorded app's own envelope."""
    if packet in _LITERALS.get(kind, ()):
        return
    if kind == "askona" and packet[:3] == bytes.fromhex("e5fe17"):
        if len(packet) == 8 and checked(packet):
            return
    elif kind in {"dunlopillo", "enso", "sherwood", "titan_enso"} and packet[:2] == b"\xef\x02":
        if len(packet) == 18 and checked(packet):
            return
    elif kind == "smartrest" and packet[:3] == bytes.fromhex("eafe16"):
        if len(packet) == 13 and checked(packet):
            return
    elif (
        kind == "jalon"
        and packet == bytes(4)
        and wire.product in {"13", "15"}
        or kind == "purple"
        and len(packet) == 4
        and packet[:2] == b"\x02\x06"
        and (packet[2] == 0 and 1 <= packet[3] <= 4 or packet[2] == 1 and 1 <= packet[3] <= 15)
    ):
        return
    elif wire.carrier == "aa":
        if _assistant_frame(kind, packet):
            return
    elif kind in _CLOCK_ROUTES or kind == "luffabenzpro3":
        # Yamada E11: a P1 round uses a checked table. P2 queries the two
        # slots separately and uses the raw 07 family for the local clock.
        if kind == "yamada":
            if wire.product == "p2":
                allowed = packet in (b"\x00\xc0", b"\x00\xd0") or packet.startswith(
                    (b"\x07\x04", b"\x07\x05", b"\x07\x06")
                )
            else:
                allowed = packet == b"\xe1\x80\x03\x9b" or packet.startswith(
                    (b"\xe7\x80\x01", b"\xed\x80\x03")
                )
            if not allowed:
                raise ValueError(f"unexpected Yamada {wire.product} request {packet.hex()}")
        if _time_frame(kind, packet):
            return
    raise ValueError(f"unrecognized {kind} frame {packet.hex()}")


def _time_frame(kind: str, packet: bytes) -> bool:
    head = packet[:3]
    if kind in _CLOCK_ROUTES and head == bytes.fromhex("e78001"):
        if len(packet) != 10 or not checked(packet):
            return False
        year, month, day, hour, minute, second = packet[3:-1]
        datetime(1900 + year, month + 1, day, hour, minute, second)
        return True
    if kind in {"betterliving2", "powersbedding"} and head == bytes.fromhex("e2fe16"):
        return (
            len(packet) == 8
            and checked(packet)
            and packet[3] < 60
            and packet[4] < 60
            and packet[5] < 24
        )
    if kind in {"betterliving2", "jalon", "ormatek", "powersbedding", "symphony_sleep", "yamada"}:
        if packet.startswith(b"\x07\x04"):
            return len(packet) == 9
        if packet in {b"\x00\xb0", b"\x00\xc0", b"\x00\xd0"}:
            return True
        if packet.startswith((b"\x07\x05", b"\x07\x06")):
            return len(packet) == 9 and packet[8] == 0 and packet[7] in (0, 1)
    if kind in _ALARM_ROUTES:
        if packet in {bytes.fromhex("e180039b"), bytes.fromhex("e28003009a")}:
            return True
        if head == bytes.fromhex("ed8003"):
            return len(packet) == 16 and checked(packet) and packet[3] < 24 and packet[4] < 60
    if kind in {"betterliving2", "luffabenzpro3", "powersbedding"} and head == bytes.fromhex(
        "ebfe16"
    ):
        return len(packet) == 14 and checked(packet)
    return False


def _assistant_frame(kind: str, packet: bytes) -> bool:
    if packet.startswith(b"\xaa"):
        return (
            kind == "ergosportive"
            and packet[1:2] in (b"\x01", b"\x07")
            and len(packet) >= 6
            and packet[3] == len(packet) - 4
            and packet[-1] == 0x55
            and checked(packet[1:-1])
        )
    try:
        decoded = bytes.fromhex(packet.decode("ascii"))
    except ValueError:
        return False
    if not decoded or packet != decoded.hex().upper().encode():
        return False
    if kind == "sleep_assist_pro" and len(decoded) == 1:
        return True  # Validate the continuation together with the prefix.
    if kind == "sleep_assist_pro" and decoded[0] == 0x73 and len(decoded) == 10:
        return decoded[1] == 8
    if decoded[0] == 0xAA:
        return kind == "ergosportive" and decoded[-1] == 0x55 and checked(decoded[1:-1])
    return decoded[0] in {0x61, 0x64, 0x65, 0x71, 0x73, 0x79, 0x7B, 0x7D} and checked(decoded)
