"""Comfort Plus3 1.4.0 (5), com.okin.apex, row083 P1 and P2.

The frozen profile inventory, bed and schedule vectors and REPAIR_AUDIT001
cover one selected link. Check serialized gestures, including a single
Favorites ZG press. The app's overlapping callbacks have no ownership guard.
The cached notification, identity, link loss and optional read failure are
synthetic. The harness serializes each write in 7 ms. Notifications only log.
There is no position, application ACK or clock read.
"""

import json
from functools import cache
from pathlib import Path
from typing import TypedDict

from scripts.wire_calls import cover, method, steps

from . import Notify, ReadDenied, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_GATT = "00001801-0000-1000-8000-00805f9b34fb"
_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_WRITE_MS = 7
_LOSS_MS = 103

_GROUPS = {
    "head": ("head_up", 1, 2),
    "foot": ("feet_up", 4, 8),
    "head+foot:M1+M2": ("head_foot_up", 5, 10),
    "M3+M4": ("m3_m4_up", 0x50, 0xA0),
    "lumbar:M3": ("lumbar_up", 0x10, 0x20),
    "midbody:M3+M4": ("midbody_up", 0x50, 0xA0),
    "midbody:M3": ("midbody_up", 0x10, 0x20),
    "TFlat:M4": ("tflat_up", 0x40, 0x80),
    "headTilt:M3+M4": ("head_tilt_up", 0x50, 0xA0),
    "headTilt:M4": ("head_tilt_up", 0x40, 0x80),
}
_PRESETS = {"M1": 0x1000, "M2": 0x2000, "TV": 0x3000, "Zero Gravity": 0x4000, "QS": 0x8000}
_STORE, _LIGHT = 0x10000, 0x20000
_DURATION, _HEAD, _FEET, _WAVE = 0x02000000, 0x800, 0x400000, 0x80000000
_MASSAGE_STOP = [bytes.fromhex("040200000400"), bytes.fromhex("0b0d0000000000000000040005")]
# The initial massage sequence is also the optional prefix of a wake program.
_MASSAGES = {
    (_DURATION,) * cycles + axes
    for cycles in range(1, 4)
    for level in range(1, 4)
    for axes in ((_HEAD,) * level, (_FEET,) * level, (_HEAD,) * level + (_FEET,) * level, (_WAVE,))
}


class _Remote(TypedDict):
    selector: int
    codes: list[str]
    top_control_groups: list[str]
    flat_preset: bool
    tilt_preset: bool
    under_bed_light: bool
    Zzz_alias_QS: bool
    massage: bool
    wake_up_massage: bool
    wake_up_memory_options: list[str]


@cache
def _remotes() -> list[_Remote]:
    path = Path(__file__).resolve().parents[2] / "tests/fixtures/comfort_enhancement3/profiles.json"
    return json.loads(path.read_text())


class _Receiver:
    loss_deadline_ms = 407  # Second write completes at 107 ms, cleanup runs through +300 ms.

    def __init__(self, remote: _Remote, startup: list[tuple[str, str]], *, loss: bool) -> None:
        self.remote = remote
        self.startup = startup
        self.pending = startup.copy()
        self.loss = loss
        self.lost_motion = False
        self.frames: list[tuple[int, bytes]] = []
        self.motors = {
            word for group in remote["top_control_groups"] for word in _GROUPS[group][1:]
        }
        self.presets = {_PRESETS[k] for k in remote["wake_up_memory_options"] if k != "None"}
        self.taps = self.presets.copy()
        if remote["Zzz_alias_QS"]:
            self.taps.add(0x8000)
        if remote["flat_preset"]:
            self.taps.add(0x10000000)
        if remote["tilt_preset"]:
            self.motors.add(0x90)
        if remote["under_bed_light"]:
            self.taps.add(_LIGHT)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_motion = self.loss and self.frames == [
                (now_ms - _LOSS_MS + _WRITE_MS, bytes.fromhex("040200000001"))
            ]
            self.frames.clear()
            self.pending = self.startup.copy()
        elif self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError("Unexpected Comfort Plus3 GATT startup order")
            self.pending.pop(0)
            if uuid == _RX:
                notify(_RX, bytes.fromhex("a50b0eff"))
            if uuid == _MODEL:
                if self.lost_motion:
                    raise ReadDenied("Model unavailable after reconnect")
                return b"HE150"
            if uuid == _FIRMWARE:
                return b"1.4"
        elif action == "before":
            # Finish each gesture before another press or a standalone STOP can mask a loss.
            if self.frames:
                self._finish()
                self.frames.clear()
        elif (
            action == "write"
            and uuid == _TX
            and (len(data), data[:2]) in ((6, b"\x04\x02"), (13, b"\x0b\x0d"))
        ):
            self.frames.append((now_ms, data))
        else:
            raise ValueError("Unexpected Comfort Plus3 GATT operation or frame")
        return b""

    def _finish(self) -> None:
        times = [at - self.frames[0][0] for at, _ in self.frames]
        packets = [data for _, data in self.frames]
        if packets[0] == _MASSAGE_STOP[0]:
            if (
                not self.remote["massage"]
                or packets != _MASSAGE_STOP * 2
                or times != [0, 7, 100, 107]
            ):
                raise ValueError("Expected both P1/P2 massage-stop pairs")
            return
        if len(packets[0]) == 13:
            self._program(packets)
            return
        if any(len(frame) != 6 for frame in packets):
            raise ValueError("Unexpected P2 frame inside a P1 gesture")
        words = [int.from_bytes(frame[2:], "big") for frame in packets]
        if words[0] == _STORE:
            slot = words[-1]
            if (
                slot not in self.presets & {0x1000, 0x2000}
                or words != [_STORE] * 40 + [slot] * 3
                or times != list(range(0, 4300, 100))
            ):
                raise ValueError("Expected 40 stores and three matching memory writes")
        elif words[0] == _HEAD or words[0] == 0 and any(words):
            self._massage(words, times)
        else:
            self._press(words, times)

    def _press(self, words: list[int], times: list[int]) -> None:
        if words[0] in self.presets and words[1:] == [0, 0, 1, 1, 0, 0]:
            self._press(words[:3], times[:3])
            self._press(words[3:], [at - times[3] for at in times[3:]])
            return
        n = words.index(0) if 0 in words else len(words)
        if n and not (
            words[0] in self.motors
            and words[:n] == [words[0]] * n
            and times[:n] == list(range(0, n * 100, 100))
            or n == 1
            and words[0] in self.taps
        ):
            raise ValueError("Unknown control or invalid Comfort Plus3 refresh")
        # A separately admitted STOP may follow the movement's own release.
        if words[n:] not in ([0, 0], [0, 0, 0, 0]) or (n and times[n] - times[n - 1] < 200):
            raise ValueError("Comfort Plus3 press ended without its delayed STOP pair")
        if [at - times[n] for at in times[n:]] not in ([0, 100], [0, 100, 307, 407]):
            raise ValueError("Unexpected interval between STOP writes")

    def _massage(self, words: list[int], times: list[int]) -> None:
        if self.remote["massage"]:
            if words == [_HEAD, 0, _FEET] and times == [0, 107, 114]:
                return
            if len(words) % 2 == 0 and not any(words[::2]):
                actions = tuple(words[1::2])
                if actions in ((_HEAD,), (_FEET,), (_WAVE,)) and times == [0, 7]:
                    return
                if actions == (_DURATION,) or actions in _MASSAGES:
                    expected = []
                    for i, key in enumerate(actions):
                        expected.extend((214 * i, 214 * i + (7 if key == _WAVE else 107)))
                    if times == expected:
                        return
        raise ValueError("Invalid main massage sequence for this remote")

    def _program(self, packets: list[bytes]) -> None:
        slot = packets[0][2]
        if slot > 0x99 or (slot & 0xF) > 9 or packets[0][3:] != bytes(10):
            raise ValueError("Expected a decimal-slot wake deletion before programming")
        if len(packets) == 1:
            return
        effects = []
        for step, packet in enumerate(packets[1:]):
            if len(packet) != 13 or packet[2] != slot or packet[3] != int(f"{step:02}", 16):
                raise ValueError("Wake slot changed or step is not consecutive decimal text")
            ticks = int.from_bytes(packet[4:8], "big")
            key = int.from_bytes(packet[8:12], "big")
            if ticks % 10 or step and ticks:
                raise ValueError("Only the first wake step carries the whole-second delay")
            if step == 0 or step % 2:
                if key or packet[12] != 5:
                    raise ValueError("Expected a wake separator")
            else:
                if packet[12] != (5 if key in self.presets else 0):
                    raise ValueError("Invalid wake duration")
                effects.append(key)
        if len(packets) % 2:
            raise ValueError("Missing wake effect after separator")
        if effects and effects[-1] in self.presets:
            effects.pop()
        if effects and effects[-1] == _LIGHT and self.remote["under_bed_light"]:
            effects.pop()
        if effects and not (self.remote["wake_up_massage"] and tuple(effects) in _MASSAGES):
            raise ValueError("Invalid wake effects for this remote")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_motion
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Comfort Enhancement 3 BLE session changed"
        ):
            return "The link dropped during refresh. Both delayed releases use the retired link."
        if declared or error != "ValueError":
            return None
        if detail == "Unsupported preset":
            if name == "preset_anti_snore":
                return "There is no dedicated anti-snore preset. QS and Zzz have a separate button."
            if name == "preset_tv" and 0x3000 not in self.taps:
                return "This remote has no TV preset."
            if (name == "preset_flat" and not self.remote["flat_preset"]) or (
                name == "preset_zero_g" and 0x4000 not in self.taps
            ):
                return "PMT-5019 and PMT-5020 omit both Flat and Zero Gravity."
        if not self.remote["massage"]:
            if (
                name == "massage_off"
                and detail == "Main massage is unavailable"
                or (
                    name in ("massage_head_toggle", "massage_foot_toggle", "massage_toggle")
                    and detail == "Unsupported relative massage action"
                )
            ):
                return "This remote has no main massage buttons. Wake-up massage is independent."
        if (
            not self.remote["under_bed_light"]
            and name in ("lights_on", "lights_off", "lights_toggle")
            and detail == "This remote has no UBL"
        ):
            return "Remote 1 has no under-bed light."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def allows(char: str, *roles: str) -> bool:
        # FakeServices grants all roles only when neither property entry exists.
        offered = props.get(char, props.get("*", roles))
        return any(role in offered for role in roles)

    if (
        route.bed_type != "comfort_enhancement3"
        or not {_TX, _RX}.issubset(services.get(_SERVICE, ()))
        or not allows(_TX, "write")
        or not allows(_RX, "notify", "indicate")
    ):
        return None
    variant = route.variant
    if variant in (None, "auto"):
        variant = route.entry_data.get("protocol_variant")
    if variant in (None, "auto"):
        variant = "apex_0"  # The factory's unconfigured preview.
    if variant == "15":
        code = route.entry_data.get("comfort_enhancement3_remote_code")
        remote = next((r for r in _remotes() if code in r["codes"]), None)
    else:
        remote = next((r for r in _remotes() if variant == f"apex_{r['selector']}"), None)
    if remote is None:
        return None

    startup = [("subscribe", _RX)]
    if _CHANGED in services.get(_GATT, ()) and allows(_CHANGED, "notify", "indicate"):
        startup.insert(0, ("subscribe", _CHANGED))
    for char in (_MODEL, _FIRMWARE):
        if char in services.get(_INFO, ()) and allows(char, "read"):
            startup.append(("read", char))

    index = remote["selector"]
    slot = {3: 3, 8: 1, 10: 10, 14: 9}.get(index, 2)
    action = "memory_1"
    if index in (4, 5):
        action = "anti_snore"  # QS in the wake menu. Zzz aliases only the live QS button.
    elif index in (3, 7, 9, 10, 13):
        action = "tv"
    elif index in (12, 14):
        action = "memory_2"
    elif index in (1, 6):
        action = "zero_g"
    alarm = {"reference_time": "local_start", "record_identity": None, "weekdays": [], "slot": slot}
    effects = {}
    if remote["wake_up_massage"]:
        effects = {
            "massage": True,
            "massage_duration": 30 if index in (3, 14) else 10,
            "massage_zone": {3: "wave", 8: "head"}.get(index, "both"),
            "massage_intensity": 3 if index == 14 else 1,
        }
    extra = {}
    if index == 8:
        # Lower both ends before the slot 1 example. The first instant now
        # has 60 whole seconds left to 03:06, as in the full P2 reproducer.
        extra["lower:head_foot"] = method("hold_control", "head_foot_down", 3000)
    enabled = {
        **alarm,
        "enabled": True,
        "hour": 3,
        "minute": 6 if index == 8 else 0,
        "wake_action": action,
        "light": remote["under_bed_light"],
        **effects,
    }
    extra["alarm:enable"] = method("configure_alarm", {"alarm": enabled})
    extra["alarm:delete"] = method(
        "configure_alarm", {"alarm": {**alarm, "enabled": False, "time_provided": False}}
    )
    if remote["massage"]:
        kind = {3: "head", 4: "wave", 5: "feet"}.get(index, "both")
        extra["massage:start"] = method("start_massage", 30 if index == 14 else 20, 3, kind)
        extra["massage:end"] = method("preset_flat" if index == 14 else "massage_off")
    loss = route.receiver_options.get("link_loss", False)
    if loss:
        extra["fault:link_loss"] = cover("back", "open")
        extra["after_reconnect:move"] = cover("back", "open")
    extra["stop_after_memory"] = steps(method("preset_memory", 1), method("stop_all"))
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        _Receiver(remote, startup, loss=loss),
        lease_control=_GROUPS[remote["top_control_groups"][-1]][0],
        renew=(1200, 800),
        loss_after_ms=_LOSS_MS if loss else None,
        extra=extra,
    )
