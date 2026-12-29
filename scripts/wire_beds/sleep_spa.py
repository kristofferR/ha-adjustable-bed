"""Synthetic receiver for Sleep Spa Technology's three saved STAR254 receivers.

The framing, role requirements, startup order and report layouts follow the
app. Positions, speed, initial accessory state and notification triggers are
synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_WAKE = bytes.fromhex("5a0b00a5")
_STAR_STOP = bytes.fromhex("5a010310300fa5")
_BITMAP_STOP = bytes.fromhex("05020000000000")
_STAR_MOTORS = (0, 1, 2, 3, 4, 5, 8, 9)
_BITMAP_MOTORS = (1, 2, 4, 8, 16, 32, 64, 128)
_REPORT_OFFSETS = (4, 6, 8, 10)


class SleepSpa:
    """Accept complete session traffic and answer with independent notifications."""

    def __init__(self, *, j47: bool, star: bool, model: int, neck: bool) -> None:
        self.j47, self.star, self.model, self.neck = j47, star, model, neck
        self._subscribed = self._version_read = self._maker_read = self._awake = False
        self._motion: tuple[int, int] | None = None
        self._last_travel = 0
        self._positions = [26, 73, 55, 42]

    def _report(self, notify: Notify) -> None:
        data = bytearray.fromhex("a50d00001ac8492037002a00000000000000")
        for offset, position in zip(_REPORT_OFFSETS, self._positions, strict=True):
            data[offset] = position
        data[17] = int(self._motion is not None)
        notify(_RX, bytes(data))

    def _travel(self, now_ms: int) -> None:
        if self._motion is None:
            return
        axis, direction = self._motion
        steps = max(0, now_ms - self._last_travel) // 100
        self._positions[axis] = min(100, max(0, self._positions[axis] + direction * steps))
        self._last_travel += steps * 100

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self._motion is not None:
                raise ValueError("Sleep Spa movement still active")
        elif action == "disconnect":
            self._travel(now_ms)
            self._motion = None
            self._subscribed = self._version_read = self._maker_read = self._awake = False
        elif action == "read" and uuid == _REVISION:
            self._version_read = True
            return b"1.07"
        elif action == "subscribe" and uuid == _RX:
            if not self._version_read or self._subscribed:
                raise ValueError("Unexpected Sleep Spa subscription")
            self._subscribed = True
        elif action == "read" and uuid == _MAKER:
            if not self._subscribed:
                raise ValueError("Sleep Spa manufacturer read precedes notifications")
            self._maker_read = True
            return b"StAr" if self.star else b"Star "
        elif action == "write" and uuid == _TX and self._maker_read:
            if self.star and not self._awake:
                if data != _WAKE:
                    raise ValueError("STAR wake must precede writes")
                self._awake = True
            else:
                self._write(data, now_ms, notify)
        else:
            raise ValueError("Unexpected Sleep Spa GATT operation")
        return b""

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        if len(data) == 11 and data.startswith(b"\x5a\x14\x07") and data[-1] == 0xA5:
            if not self.j47 or not 1 <= data[6] <= 7:
                raise ValueError("Unexpected Sleep Spa clock")
            notify(_RX, bytes((0x5A, 0xBC, 0x10, self.model, 0, 0)))
            self._report(notify)
            return
        if data in (b"\x5a\xd0\x00\xa5", b"\x00\xd0"):
            self._report(notify)
            return
        if data in (b"\x5a\xb0\x00\xa5", b"\x00\xb0"):
            notify(_RX, bytes.fromhex("a50b000004b0a3520102583409002f1012345600"))
            return
        if data == b"\x5a\xe0\x00\xa5":
            notify(_RX, bytes.fromhex("a50e00020800002143658702005500000000808364070d"))
            return
        if data == b"\x5a\xc0\x00\xa5":
            notify(_RX, bytes.fromhex("a50c00ff010304020102062d00017f070000000101071e0000"))
            return
        if data in (_STAR_STOP, _BITMAP_STOP):
            self._travel(now)
            self._motion = None
            self._report(notify)
            return
        if (
            data.startswith(b"\x5a\xf0\x03")
            and len(data) == 7
            and data[-2:] == b"\x00\xa5"
            or data.startswith(b"\x03\xf0")
            and len(data) == 5
            and data[-1] == 0
        ):
            axis, target = data[-4:-2] if len(data) == 7 else data[2:4]
            if axis < len(self._positions) and target <= 100:
                self._positions[axis] = target
            elif axis != 7 or target != 0:
                raise ValueError("Unexpected Sleep Spa position target")
            self._report(notify)
            return
        if (
            len(data) == 8
            and data.startswith(b"\x5a\xe0\x04")
            and data[-1] == 0xA5
            or len(data) == 6
            and data.startswith(b"\x04\xe0")
            and data[-2:] == bytes(2)
        ):
            return

        if self.star and len(data) == 7 and data.startswith(b"\x5a\x01\x03\x10\x30"):
            key = data[5]
            motors = _STAR_MOTORS
        elif not self.star and len(data) == 7 and data.startswith(b"\x05\x02"):
            key = int.from_bytes(data[2:6], "big")
            motors = _BITMAP_MOTORS
        else:
            key, motors = -1, ()

        if key in motors and data[-1] == (0xA5 if self.star else 0):
            index = motors.index(key)
            motion = (index // 2, -1 if index % 2 else 1)
            if self._motion not in (None, motion):
                raise ValueError("Sleep Spa direction changed before release")
            if self._motion is None:
                self._motion, self._last_travel = motion, now
            self._travel(now)
            self._report(notify)
        elif data in {
            bytes.fromhex(frame)
            for frame in (
                "5a0103103010a5",
                "5a0103103011a5",
                "5a0103103013a5",
                "5a0103103016a5",
                "5a0103103017a5",
                "5a010310301aa5",
                "5a010310301ba5",
                "5a0103103090a5",
                "5a0103103091a5",
                "5a0103103092a5",
                "5a0103103094a5",
                "5a0103103095a5",
                "5a0103103096a5",
                "05020800000000",
                "05020000100000",
                "05020000800000",
                "05020000200000",
                "05020000400000",
                "05020001000000",
                "05020004000000",
                "05020800100000",
                "05020800200000",
                "05020800400000",
                "05020801000000",
                "05020804000000",
                "05028800000000",
                "5a0103103058a5",
                "5a010310306fa5",
                "05020008000000",
                "05020200000000",
                "5a0103103070a5",
                "5a0103103073a5",
                "5a0103103074a5",
                "5a0103103089a5",
                "5a010310308aa5",
                "5a0103104012a5",
                "5a0103104013a5",
                "5a0103104016a5",
                "5a0103104017a5",
                "5a0103104018a5",
                "5a0103104019a5",
                "5a010310401aa5",
                "5a0103104020a5",
                "5a0103104021a5",
                "5a0103104022a5",
                "5a0103104023a5",
                "5a0103104031a5",
                "5a0103104032a5",
                "5a0103104033a5",
                "5a0103104034a5",
                "5a0103104035a5",
                "5a010310403aa5",
                "5a010310403ba5",
                "5a010310403ca5",
                "5a0103105003a5",
            )
        }:
            if self._motion:
                raise ValueError("Sleep Spa accessory or recall replaced a held movement")
        else:
            raise ValueError(f"Unknown Sleep Spa command {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if not self.neck and name in {"neck_up", "neck_down", "pillow_up", "pillow_down"}:
            if detail.endswith("does not support pillow."):
                return "The S5000 position page has three axes."
        if not self.j47:
            if name == "memory_recall_1" and detail.endswith("does not support memory 1."):
                return "The reclassified route has no verified memory dispatch in this profile."
            if name == "memory_program_1" and detail == "Confirm this action before sending it.":
                return "The reclassified route offers no memory programming entity."
            if name == "sync_clock" and detail.endswith("does not support clock synchronization."):
                return "The fixed F23 clock is only established for J47 in this profile."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "sleep_spa":
        return None
    name = str(route.entry_data.get("ble_device_name"))
    j47 = name.startswith("STAR254257")
    if not j47 and not name.startswith(("STAR254255", "STAR254256")):
        return None
    return Recipe(
        SleepSpa(
            j47=j47,
            star=bool(route.receiver_options.get("star")),
            model=int(route.receiver_options.get("model", 1)),
            neck=route.entry_data.get("product_type") == "s9000",
        ),
        lease_control="back_up",
        renew=(1200, 800),
        extra={
            "status:position": method("read_positions"),
            "status:light": method("read_light_state"),
        },
    )
