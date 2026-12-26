"""Ortho P1, com.ore.* Dec 1 reports, including the A51/A52/A196 rechecks.

The four layouts below use each app's own control table and 16-byte sample.
The level changes, timer progression, reply triggers and latency, retained
alarm across link loss and GATT properties are synthetic. Only a query
returns the alarm. No position, key ACK or Android UI callback is assumed.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_TX_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_RX_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_STOP = bytes.fromhex("e6fe16000000000005")
_CLEAR = bytes.fromhex("ed80030000000000000000000000008f")
_QUERY = bytes.fromhex("e180039b")
_TAPS = {0x8000000, 0x20000}
_PRESETS = {0x1000, 0x2000, 0x8000}
_MASSAGE = {0x100, 0x200, 0x400, 0x1000000, 0x800, 0x800000, 0x10000000}


@dataclass(frozen=True)
class Layout:
    falcon: bool
    memories: tuple[int, int]
    first_status: bytes
    reports: Literal["split", "complete_or_split", "repeat_prefix"]


_LAYOUTS = {
    # com.ore.jalon.otromattress 1.0, notify16 / notify23
    "ortho_falcon": Layout(
        True, (0x10000, 0x40000), bytes.fromhex("00000000000000a5b200000000803200"), "split"
    ),
    # com.ore.otromattress.falcon 1.0.2, notify-16 / notify-23
    "ortho_falcon_102": Layout(
        True,
        (0x4000, 0x10000),
        bytes.fromhex("0102030405060703060a0b0c0d80220f"),
        "complete_or_split",
    ),
    # com.ore.titan.otromattresss 1.0.2, status-16 / status-23
    "ortho_titan": Layout(
        False,
        (0x4000, 0x10000),
        bytes.fromhex("00000000000000f3e600000000403300"),
        "complete_or_split",
    ),
    # com.ore.jalon.otromattresss2motor 1.0, V29 / V31 / V32
    "ortho_titan_10": Layout(
        False,
        (0x10000, 0x40000),
        bytes.fromhex("00000000000000a5c300000000804300"),
        "repeat_prefix",
    ),
}
BED_TYPES = tuple(_LAYOUTS)


class Ortho:
    loss_deadline_ms = 200
    loss_write_count = 2

    def __init__(self, layout: Layout, status: str) -> None:
        self.layout = layout
        self.status = status
        self.subscribed = False
        self.motion = 0
        self.last_refresh = 0
        self.lost_feet_up = False
        self.pending: list[bytes] = []
        self.clock: datetime | None = None
        self.alarm = _CLEAR
        self.levels = bytearray(16)
        self.prefix = b""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if (service, uuid) not in ((_TX_SERVICE, FFE_WRITE), (_RX_SERVICE, FFE_STATUS)):
            raise ValueError("wrong Ortho service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_feet_up = self.motion == 4 and 0 < now_ms - self.last_refresh < 100
            self.subscribed = False
            self.motion = 0
            self.pending.clear()
            self.clock = None
            self.prefix = b""
        elif action == "subscribe" and uuid == FFE_STATUS and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.motion or self.pending:
                raise ValueError("incomplete Ortho release or alarm sequence")
            self.clock = None
        elif action == "write" and uuid == FFE_WRITE and self.subscribed:
            self._write(data, notify)
            if self.motion:
                self.last_refresh = now_ms
        else:
            raise ValueError("Ortho requires an FFE4 subscription before writing FFE9")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.pending:
            if data != self.pending[0]:
                raise ValueError("missing Ortho duplicate or raw STOP")
            self.pending.pop(0)
            return
        if not checked(data):
            raise ValueError("invalid Ortho checksum")
        key = key_word("e6side", data)
        if self.motion and key not in (0, self.motion):
            raise ValueError("expected motor release before another Ortho key")
        if key is not None:
            if data[7]:
                raise ValueError("Ortho transmits model zero")
            if key == 0:
                self.motion = 0
                self.pending = [_STOP]
            elif key in (1, 2, 4, 8) or (self.layout.falcon and key in (0x40, 0x80)):
                self.motion = key
            elif key in _MASSAGE:
                self._massage(key, notify)
            elif key not in _TAPS and key not in _PRESETS and key not in self.layout.memories:
                raise ValueError("unknown Ortho layout key")
        elif data == _QUERY:
            notify(self.status, self.alarm)
        elif len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:-1]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif data == _CLEAR:
            self.alarm = data
            self.pending = [_CLEAR, _STOP]
        elif len(data) == 16 and data.startswith(b"\xed\x80\x03"):
            self._enable(data)
        else:
            raise ValueError("unknown Ortho command")

    def _enable(self, data: bytes) -> None:
        if self.clock is None:
            raise ValueError("Ortho enable needs a clock write")
        hour, minute, mask, mode = data[3:7]
        tomorrow = (hour, minute) <= (self.clock.hour, self.clock.minute)
        sunday_zero = (self.clock.isoweekday() + int(tomorrow)) % 7
        if hour >= 24 or minute >= 60 or mask != 1 << sunday_zero or mode != 9 or any(data[7:-1]):
            raise ValueError("invalid Ortho one-shot massage alarm")
        self.clock = None
        self.alarm = data
        self.pending = [_STOP]

    def _massage(self, key: int, notify: Notify) -> None:
        levels = self.levels
        if key == 0x100:
            if levels[7] & 15 or levels[8] & 15:
                levels[7] = levels[8] = 0
                levels[14] = 0xF0  # Signed high nibble, no active wave.
            else:
                levels[:] = self.layout.first_status
        elif key in (0x400, 0x1000000, 0x800, 0x800000):
            index = 7 if key in (0x800, 0x800000) else 8
            step = 2 if key in (0x400, 0x800) else -2
            levels[index] = (levels[index] & 0xF0) | min(6, max(0, (levels[index] & 15) + step))
        else:
            wave, timer = divmod(levels[14], 16)
            if key == 0x200:
                timer = timer % 3 + 1
            else:
                wave = (wave - 2) % 4 + 1
            levels[14] = wave << 4 | timer
            packet = bytearray(23)
            packet[:3] = b"\xf4\xfe\x16"
            packet[11:13] = levels[7:9]
            packet[18], packet[19], packet[21] = levels[13], timer, wave
            if key != 0x200 and self.layout.reports == "complete_or_split":
                notify(self.status, bytes(packet))
            elif self.layout.reports == "repeat_prefix":
                # V32 retains a 21-byte prefix through an intervening 10-byte status.
                prefix = bytes(packet[:21])
                if prefix == self.prefix:
                    notify(self.status, bytes(7) + bytes((levels[13], timer, 0)))
                else:
                    self.prefix = prefix
                    notify(self.status, prefix)
                notify(self.status, bytes(packet[21:]))
            else:
                notify(self.status, bytes(packet[:20]))
                notify(self.status, bytes(packet[20:]))
            return
        notify(self.status, bytes(levels))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_feet_up
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link drops between feet-up refreshes. The next write requires the original live connection."
        return None


def _alarm(enabled: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 3,
                "minute": 4,
                "weekdays": [],
                "wake_action": "massage",
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    layout = _LAYOUTS.get(route.bed_type)
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        layout is None
        or route.variant not in (None, "auto")
        or services.get(_TX_SERVICE, []).count(FFE_WRITE) != 1
        or services.get(_RX_SERVICE, []).count(FFE_STATUS) != 1
        or not {"write", "write-without-response"}.intersection(
            props.get(FFE_WRITE, props.get("*", ["write"]))
        )
        or not {"notify", "indicate"}.intersection(
            props.get(FFE_STATUS, props.get("*", ["notify"]))
        )
    ):
        return None
    status = FFE_STATUS
    if route.layout.get("service_scoped") and sum(FFE_STATUS in c for c in services.values()) > 1:
        status = f"{_RX_SERVICE}/{FFE_STATUS}"
    return Recipe(
        Ortho(layout, status),
        pulse_lease=True,
        renew=(1200, 800),
        observe_after_notify=("massage_wave_raw",),
        loss_after_ms=155,
        extra={
            "alarm:enable": _alarm(True),
            "fault:link_loss": method("move_feet_up"),
            "after_reconnect:alarm": press("falcon_refresh_alarm"),
            "alarm:clear": _alarm(False),
            "alarm:read_clear": press("falcon_refresh_alarm"),
            "after_reconnect:massage": method("massage_toggle"),
            "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
        },
    )
