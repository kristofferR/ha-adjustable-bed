"""Sleep Assist and Softide receivers from the frozen Android app reports.

* com.keeson.sleepassistant 2.5.5, including A01–A04 and A03-R1
* com.keeson.smartbase 1.0.0, audited Smart Life Base controls only
* com.keeson.wellness 1.0.5
* com.sfd.i18n.smartbed 1.2.4 and 1.2.6, full contract
* com.sfd.smartbedpro 3.3.5, corrected A92 and both December 5 follow-ups

These are already selected local beds. The Smart Life audit does not establish
general product admission. Series options are fixture inputs. The two Softide
apps use different release rules even on the same GATT service. No app history,
separate sensors, network setup or account exchanges are simulated.

Identities, firmware, ATT properties, initial settings, timer transitions,
whole-minute heat countdowns, reports at write completion and loss are
synthetic. International Softide's optional preparation models a saved false
frequency flag. No app writer of that value was found. There is no travel
or position estimate and no generic acknowledgement.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Literal

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import Description, climate, method, press, set_value, steps

BED_TYPES = ("sleep_assistant", "smart_life_base", "wellness_retreat", "softide", "softide_335")

_UART = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_A00A = (
    "0000a00a-0000-1000-8000-00805f9b34fb",
    "0000b002-0000-1000-8000-00805f9b34fb",
    "0000b003-0000-1000-8000-00805f9b34fb",
)
_D973 = (
    "d973f2e0-b19e-11e2-9e96-0800200c9a66",
    "d973f2e2-b19e-11e2-9e96-0800200c9a66",
    "d973f2e1-b19e-11e2-9e96-0800200c9a66",
)
_FLAT = 0x08000000
_ZERO_G = 0x1000
_LIGHT = 0x20000
_TIMER = 0x200
_OFF = 0x02000000
_MASSAGE = {0x800, 0x400, _TIMER, _OFF}
_ONE_KEY = 0x40000000
_MEMORY = {"memory_recall_1", "memory_program_1"}


def _require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def _key(data: bytes, *, sided: bool = False) -> tuple[int, int]:
    header = b"\xaa\x03\x00\x0b" if sided else b"\xaa\x03\x00\x0a"
    _require(
        len(data) == 14 + sided
        and data.startswith(header + b"\x00\x04\x01")
        and data.endswith(b"\xf3\x55")
        and sum(data[5:-2]) & 255 == 255,
        f"invalid remote frame {data.hex()}",
    )
    side = data[11] if sided else 0
    _require(side <= 2, "unknown remote side")
    return int.from_bytes(data[7:11], "little"), side


class _Receiver:
    """Track cleanup until the next command boundary, even across idle STOPs."""

    loss_error = (
        "BedNotConnectedError",
        "The bed is not connected. Check that it is powered on and in range, then try again.",
    )

    def __init__(self, endpoints: tuple[str, str, str], *, reports: bool = True) -> None:
        self.service, self.tx, self.rx = endpoints
        self.reports = reports
        self.subscribed = False
        self.pending = 0
        self.pressed: int | bytes = 0
        self.side = 0
        self.loss_deadline_ms: int | None = None
        self.lost_moving = False

    def _press(self, key: int | bytes, releases: int, side: int = 0) -> None:
        if self.pending:
            _require(self.pressed == key and self.side == side, "new key before release")
        self.pending, self.pressed, self.side = releases, key, side

    def _zero(self, side: int = 0) -> None:
        if self.pending:
            _require(self.side == side, "release on wrong side")
            self.pending -= 1
            self.pressed = 0

    def _boundary(self) -> None:
        _require(not self.pending, "missing remote release")

    def _disconnect(self) -> None:
        self.lost_moving = self.pressed == 1
        self.subscribed = False
        self.pending = self.pressed = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary()
        elif action == "disconnect":
            self._disconnect()
        elif action == "subscribe":
            _require(
                self.reports and uuid == self.rx and not self.subscribed, "unexpected subscription"
            )
            self.subscribed = True
        else:
            _require(action == "write" and uuid == self.tx, "unexpected GATT operation")
            _require(self.subscribed or not self.reports, "write before subscription")
            self._write(data, now_ms, notify)
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        raise NotImplementedError

    def _rejection(self, name: str) -> tuple[str, str] | None:
        raise NotImplementedError

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.loss_deadline_ms
            and self.lost_moving
            and name == "fault:link_loss"
            and (error, detail) == self.loss_error
        ):
            return "The link dropped during upward movement before the next refresh."
        if declared or error != "ServiceValidationError":
            return None
        rejection = self._rejection(name)
        if rejection and rejection[0] == detail:
            return rejection[1]
        return None


class _Uart(_Receiver):
    """The serial, clock and alarm lines are uppercase ASCII, even on a binary remote."""

    def __init__(self, serial: str | None, *, wellness: bool = False) -> None:
        super().__init__(_UART)
        self.wellness = wellness
        self.identity = None
        if serial:
            _require(
                len(serial) == 8 and serial.isascii() and serial.isdecimal(),
                "expected eight serial digits",
            )
            pairs = [int(serial[i : i + 2]) for i in range(0, 8, 2)]
            code = serial if wellness else bytes(reversed(pairs)).hex().upper()
            self.identity = f"7D0E00{code}AB54{(117 - sum(pairs)) & 255:02X}".encode()
        self.initialized = not self.identity

    def _disconnect(self) -> None:
        super()._disconnect()
        self.initialized = not self.identity

    def _boundary(self) -> None:
        super()._boundary()
        _require(self.initialized, "missing selected serial")

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if not self.initialized:
            _require(data == self.identity, "expected selected serial")
            self.initialized = True
            self._identify(notify)
        elif data.startswith(b"\xaa"):
            self._binary(data, now_ms, notify)
        else:
            frame = bytes.fromhex(data.decode("ascii"))
            _require(data == frame.hex().upper().encode(), "noncanonical ASCII")
            if frame.startswith(b"\x73\x08"):
                _require(len(frame) == 11 and sum(frame) & 255 == 255, "bad clock")
                local = dt.datetime(
                    100 * frame[2] + frame[3], frame[4], frame[5], frame[7], frame[8], frame[9]
                )
                _require(local.isoweekday() % 7 == frame[6], "wrong local weekday")
            elif frame.startswith(b"\x7b\x07"):
                self._alarm(frame)
            else:
                self._line(frame, notify)

    def _alarm(self, frame: bytes) -> None:
        _require(len(frame) == 10 and sum(frame) & 255 == 255, "bad alarm")
        slot, hour, minute, second, position, days, enabled = frame[2:9]
        _require(1 <= slot <= 6 and hour < 24 and minute < 60 and not second, "bad alarm fields")
        if frame[3:9] != bytes(6):
            flat = isinstance(self, _Assist) and not self.smart and slot == 6
            positions = {0x80} if self.wellness or flat else {0x10, 0x03}
            _require(not flat or not days, "flat countdown cannot repeat")
            _require(position in positions and days < 128 and enabled <= 1, "bad wake action")
        if isinstance(self, _Assist):
            self.alarms[slot - 1] = frame[3:9]

    def _identify(self, notify: Notify) -> None:
        raise NotImplementedError

    def _binary(self, data: bytes, now_ms: int, notify: Notify) -> None:
        raise NotImplementedError

    def _line(self, frame: bytes, notify: Notify) -> None:
        raise ValueError(f"unexpected serial command {frame.hex()}")


class _Assist(_Uart):
    loss_error = (
        "ServiceValidationError",
        "The bed connection or selected side changed. Try again.",
    )

    def __init__(self, route: Route) -> None:
        data, options = route.entry_data, route.receiver_options
        self.smart = route.bed_type == "smart_life_base"
        serial = (
            data["ble_device_name"][-8:] if self.smart else data.get("sleep_assistant_identity")
        )
        super().__init__(serial)
        self.lighting = data.get("sleep_assistant_lighting")
        self.has_light = options.get("light", data.get("has_light", False))
        self.hw218 = options.get("hw218", False)
        self.alarms = [bytes(6)] * 6
        self.light_on = self.has_light
        self.light_at = 0
        self.report_initial = self.smart and self.has_light
        self.timer = 1
        self.storage = False
        self.anti = bytes(15)
        settings = json.loads(data.get("sleep_assistant_parameters") or "{}")
        self.calibration = options.get("calibration", settings.get("calibration"))
        self.calibrated = False
        controls = set(options.get("controls", data.get("sleep_assistant_controls", ())))
        presets = options.get("presets", data.get("sleep_assistant_presets", ()))
        self.motion = {1, 2, 4, 8}
        self.keys = {_FLAT, _ZERO_G}
        if not self.smart:
            if "m7" in controls:
                self.motion.update((16, 32))
            if "m8" in controls:
                self.motion.update((64, 128))
            # A03-R1 fills slots in order. Only first_h is affected by o5.
            named = {"o1", "o2", "o3", "o4"}.intersection(presets)
            if len(named) == 4:
                presets = presets[:4]
            else:
                presets = presets[:3] if named else ()
                if "o5" in presets and not self.hw218:
                    presets = presets[1:]
            if "o5" in presets:
                self.keys.add(_ONE_KEY)
        if self.has_light:
            self.keys.add(_LIGHT)
        if "m1" in controls:
            self.keys.add(_TIMER)
        if {"m1", "m2"} <= controls:
            self.keys.add(0x100)
        if {"m3", "m4"} <= controls:
            self.keys.update((0x800, 0x400, 0x800000, 0x1000000))
        if "m5" in controls and (not self.smart or "m6" in controls):
            self.keys.add(0x800)
        if "m6" in controls and (not self.smart or "m5" in controls):
            self.keys.add(0x400)
        words = {
            "o1": 0x8000,
            "o2": 0x10000,
            "o3": 0x08002000 if self.smart else 0x2000,
            "o4": 0x08004000 if self.smart else 0x4000,
        }
        self.named = {value for name, value in words.items() if name in presets}

    def _disconnect(self) -> None:
        super()._disconnect()
        self.report_initial = self.smart and self.has_light
        self.calibrated = False

    def _boundary(self) -> None:
        super()._boundary()
        _require(self.calibration is None or self.calibrated, "missing selected calibration")

    def _identify(self, notify: Notify) -> None:
        if self.hw218 or self.smart:
            notify(self.rx, bytes.fromhex("8b00000218000001050205"))
        notify(self.rx, b"\x8e")

    def _line(self, frame: bytes, notify: Notify) -> None:
        if frame == bytes.fromhex("7102060680"):
            # Six sequential rows. There is no slot byte in this report.
            for alarm in self.alarms:
                notify(self.rx, b"\x83\x00\x00" + alarm + b"\x00")
        elif frame == bytes.fromhex("79031602016a") or frame.startswith(b"\x78\x15"):
            if frame[0] == 0x78:
                _require(len(frame) == 18 and sum(frame) & 255 == 255, "bad anti-snore checksum")
                level = frame[2]
                _require(
                    level <= 3
                    and not any(frame[12:15])
                    and not frame[16]
                    and all(not v or i % 3 + 1 == level for i, v in enumerate(frame[3:12]))
                    and (level != 0 or not frame[15]),
                    "anti-snore values outside selected level",
                )
                self.anti = frame[2:17]
            notify(self.rx, b"\x84\x00" + self.anti + b"\x00")
        elif frame in (bytes.fromhex("600473653d0086"), bytes.fromhex("600473653d0185")) or (
            not self.smart and frame == bytes.fromhex("610473653d3f46")
        ):
            if self.smart:
                # Preserve the audited legacy write probes without simulating sleep storage.
                return
            if frame[0] == 0x60:
                self.storage = frame[5] == 1
            notify(self.rx, b"\x90\x00\x00\x00\x00" + bytes((255 if self.storage else 0, 0)))
        elif not self.smart and frame == bytes.fromhex("7a0606000015000064"):
            return
        else:
            super()._line(frame, notify)

    def _remote(self, notify: Notify) -> None:
        if not self.has_light:
            # Smart Life RX-timer-with-other-header-19 has no light update.
            notify(self.rx, b"\x02" + bytes(14) + bytes((self.timer, 0, 0, 0)))
            return
        # Basic DD reports have no EE or firmware gate. The light byte is signed.
        report = bytearray(22 if self.smart else 19)
        offset = 15 if self.smart else 14
        report[0], report[offset], report[offset + 1] = (
            0xDD,
            0x40 if self.light_on else 0x80,
            self.timer,
        )
        notify(self.rx, bytes(report))

    def _binary(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == bytes.fromhex("aa01000901210000020000d155"):
            _require(not self.smart, "Smart Life queries with a neutral key")
            if self.has_light:
                self._remote(notify)
            return
        if data.startswith(b"\xaa\x01"):
            self._color(data, notify)
            return
        if data.startswith(b"\xaa\x05"):
            _require(
                self.calibration is not None
                and not self.calibrated
                and len(data) == 13
                and data.startswith(bytes.fromhex("aa05010900"))
                and data[-1] == 0x55
                and sum(data[1:-1]) & 255 == 255
                and [
                    int.from_bytes(data[5:7], "little"),
                    data[7],
                    int.from_bytes(data[8:10], "little"),
                    data[10],
                ]
                == self.calibration,
                "unexpected bed calibration",
            )
            self.calibrated = True
            return
        key, _ = _key(data)
        if not key:
            if self.smart and self.pressed == _LIGHT and now_ms - self.light_at >= 400:
                self.pending = 4  # Toolbar release starts 100 ms later than the remote.
            if self.report_initial or self.pressed in {_LIGHT, _TIMER}:
                self._remote(notify)
                self.report_initial = False
            self._zero()
            return
        _require(key in self.keys | self.motion | self.named, f"unavailable remote key {key:#x}")
        releases = 3
        if key in self.motion:
            releases = 1
        elif not self.smart and key in self.named and key == self.pressed:
            releases = 2
        elif key == _LIGHT:
            self.light_at = now_ms
            self.light_on = not self.light_on
            # Smart Life also uses the shorter remote press for the same word.
            releases = 3 if self.smart else 4
        elif key == _TIMER:
            self.timer = self.timer % 3 + 1
        elif key == _ONE_KEY:
            notify(self.rx, bytes.fromhex("0000109c00000000000000000000000000600000000000"))
        self._press(key, releases)

    def _color(self, data: bytes, notify: Notify) -> None:
        _require(
            not self.smart
            and self.has_light
            and len(data) == 20
            and data.startswith(bytes.fromhex("aa010010000a0100000000"))
            and data[13] == 0xBB
            and data[-1] == 0x55
            and sum(data[5:18]) & 255 == 255
            and sum(data[1:19]) & 255 == 255,
            "bad color frame",
        )
        mode, value = data[11:13]
        if self.lighting == "sleep8":
            _require(not mode and value <= 6 and not any(data[14:17]), "invalid palette")
            self.light_on = value != 0
            notify(self.rx, b"\xdd\xee\x09\xa1\x00\x00" + bytes((value, 0, 0)))
        else:
            _require(
                self.lighting == "4193" and self.light_on and (mode, value) == (1, 1), "no free RGB"
            )

    def _rejection(self, name: str) -> tuple[str, str] | None:
        if (
            name == "memory_program_1"
            or (name == "memory_recall_1" and not self.smart)
            or (name in {"tilt_up", "tilt_down"} and 16 not in self.motion)
            or (name in {"lumbar_up", "lumbar_down"} and 64 not in self.motion)
            or (name == "lights_toggle" and not self.has_light)
        ):
            return (
                "This control is unavailable for the selected bed settings.",
                "This selection has no such remote control or programmable slot.",
            )
        if (name in {"lights_on", "lights_off"} and not self.has_light) or (
            name == "light_color" and self.lighting != "4193"
        ):
            return (
                "Wait for the bed to report the light state. Choose a color before changing brightness after reconnect.",
                "This selection has no light feedback or lacks free RGB.",
            )
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and self.smart
            and 0x10000 not in self.named
            and name == "memory_recall_1"
            and (error, detail) == ("ValueError", "This memory slot is unavailable")
        ):
            return "The selected Smart Life metadata omits the memory key."
        return super().intended(name, error, detail, declared=declared)


class _Wellness(_Uart):
    def __init__(self, route: Route) -> None:
        super().__init__(route.entry_data["ble_device_name"][-8:], wellness=True)
        self.renew = route.entry_data["product_type"] == "renew"
        self.keys = {1, 2, 4, 8, _FLAT, _ZERO_G, 0x08002000, 0x8000, _ONE_KEY, 0x800, 0x400, _LIGHT}
        self.keys.update({0x50, 0xA0, 0x08004000, 0x04000000, 0x10000} if self.renew else {_TIMER})
        self.timers = [0, 0, 1]

    def _identify(self, notify: Notify) -> None:
        notify(self.rx, bytes.fromhex("8e00000000020500"))

    def _binary(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.startswith(b"\xaa\x0a"):
            _require(
                len(data) == 14
                and data[:7] == bytes.fromhex("aa0a0100000000")
                and data[7] <= 210
                and data[8:] == bytes.fromhex("00bb0000008f"),
                "bad Wellness colour",
            )
            return
        key, side = _key(data, sided=True)
        if not key:
            self._zero(side)
            return
        _require(key in self.keys, "key absent on this Wellness layout")
        if not self.pending and key in {0x800, 0x400, _TIMER}:
            if key == _TIMER:
                self.timers[side] = (self.timers[side] + 1) % 3
            report = bytearray(22)
            report[0], report[14] = 1, side
            report[9:12] = bytes((1, 1, self.timers[side]))
            notify(self.rx, bytes(report))
        self._press(key, 1, side)

    def _rejection(self, name: str) -> tuple[str, str] | None:
        if not self.renew and name in {"tilt_up", "tilt_down", "preset_tv"}:
            return (
                "This control or value is unavailable on the selected Wellness Retreat layout.",
                "The Relax layout has no tilt pair or TV.",
            )
        if name in _MEMORY:
            return (
                "Contract Test Bed does not support memory preset.",
                "Neither Wellness remote has memory slots.",
            )
        return None


# The L06/L08/L10/L23 and V077–082/V007–008 literals occur in both apps.
_FREQUENCIES = (
    bytes.fromhex("aa0b001000100a040404040000ee0a0000dde555"),
    bytes.fromhex("aa0b001000100a020202020000ee090000e6e555"),
    bytes.fromhex("aa0b001000100a030303030000ee0e0000dde555"),
)
_RESTORE = bytes.fromhex("aa0b001000100a000000000000ee040000f3e555")
_QUERY = bytes.fromhex("aa100009000303020708e8e755")
_DISABLE = bytes.fromhex("aa100009000303000000f9e755")
_PREPARE = bytes.fromhex("aa07000c00040501b00400000045e955")


def _timer_report(minutes: int, *, code: bool) -> bytes:
    fields = {"Ftype": 0, "FuncF": int(minutes > 0), "Tim": max(0, minutes - 1) * 6000}
    message = {"code": 3, "data": fields} if code else {"data": fields}
    return json.dumps(message, separators=(",", ":")).encode()


class _Softide(_Receiver):
    """International 1.2.4. A care stream stops when refreshes cease."""

    def __init__(self, route: Route) -> None:
        super().__init__(_A00A)
        self.care = route.entry_data["product_type"] == "care"
        self.manual = self.care or route.variant != "-1"
        self.split = route.variant in {"4", "9"}
        self.modes = self.split or route.variant in {"3", "8", "10", "11"}
        self.keys = {1, 2, 4, 8, _FLAT, _ZERO_G, 0x2000, 0x4000} | _MASSAGE
        if self.split:
            self.keys.update((5, 10, 16, 32))
        self.targets = {_ONE_KEY, 0x80000000, _FLAT}
        if route.variant in {"-1", "3", "4", "8", "9", "other"}:
            self.targets.update((0x8000, 0x40002000, _ZERO_G))
        self.needs_restore = route.entry_data.get("softide_prepare_massage", False)
        self.timer = 0
        self.query_due = False
        self.program_step = 0
        self.disabled = False

    def _boundary(self) -> None:
        super()._boundary()
        _require(not self.query_due, "missing function query")
        _require(not self.program_step, "incomplete primary program")
        self.disabled = False
        self.pressed = 0

    def _disconnect(self) -> None:
        super()._disconnect()
        self.query_due = False
        self.program_step = 0

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _QUERY:
            _require(not self.pending and not self.program_step, "query before release")
            self.query_due = False
            notify(self.rx, _timer_report(self.timer, code=True))
            return
        if data == _DISABLE:
            _require(not self.care and not self.pending, "unexpected disable")
            self.disabled = True
            return
        if data == _PREPARE:
            _require(
                not self.care and not self.pending and not self.program_step,
                "unexpected preparation",
            )
            self.program_step = 1
            return
        if data == _RESTORE:
            _require(self.manual and self.needs_restore, "unexpected massage restore")
            self.needs_restore = False
            return
        if data in _FREQUENCIES:
            _require(self.modes, "S100 has no frequency buttons")
            self.timer = _FREQUENCIES.index(data) + 1
            if not self.care:
                self._press(data, 1)
                self.query_due = True
            return
        key, _ = _key(data)
        if not key:
            _require(not self.care, "care has no release write")
            if not self.pending:
                self.program_step = 0  # Explicit STOP during a program delay.
            self._zero()
            return
        if self.program_step:
            _require(not self.pending, "program step before release")
            if self.program_step < 3:
                _require(key == _OFF, "expected two massage stops")
                self.timer = 0
                self.program_step += 1
            else:
                _require(
                    key in self.targets and (key != _ONE_KEY or self.disabled), "bad program target"
                )
                self.program_step = 0
        else:
            _require(self.manual and key in self.keys, "no such manual control")
            if key in _MASSAGE:
                _require(key == _TIMER or not self.needs_restore, "missing massage restore")
                self.timer = 0 if key == _OFF else self.timer % 3 + 1
                self.query_due = key != _OFF
        self._press(key, int(not self.care))

    def _rejection(self, name: str) -> tuple[str, str] | None:
        if name in _MEMORY:
            return (
                "Softide has no verified memory recall or save command. Use Reading mode for its named preset.",
                "Softide has no verified memory command.",
            )
        if not self.manual and name in {
            "head_up",
            "head_down",
            "back_up",
            "back_down",
            "legs_up",
            "legs_down",
            "feet_up",
            "feet_down",
            "preset_flat",
            "preset_zero_g",
            "preset_tv",
            "preset_reading",
        }:
            return (
                "This control is unavailable for the selected Softide model or route.",
                "Primary model -1 has programs but no manual remote.",
            )
        return None


_PROGRAM = bytes.fromhex("aa07000c00040501680100000090e955")
_HEAT = bytes.fromhex("aa0700170008100100000000")


class _Softide335(_Receiver):
    """Current self-selected SFD1 products only. No P2 heat parser."""

    def __init__(self, model: str, *, p2: bool) -> None:
        self.p2 = p2
        self.heat = model == "64"
        self.memory = model == "38"
        self.massage = model in {"59", "64"}
        super().__init__(_A00A if p2 else _D973, reports=self.massage)
        self.keys = {1, 2, 4, 8, _FLAT, _ZERO_G}
        if self.memory or self.massage:
            self.keys.update((0x2000, 0x4000))
        if self.massage:
            self.keys.update(_MASSAGE)
        if self.heat:
            self.keys.update((16, 32, 64, 128, _LIGHT))
        self.grade = [1, 2]
        self.temperature = [36, 37]
        self.minutes = [1, 2]
        self.heat_changed_ms = [0, 0]
        self.zone = 0
        self.waist: Literal["lift", "prepare", "moving", "flat", "end_flat", "end_off"] | None = (
            None
        )
        self.ticks = 0
        self.frequency = False
        self.last_massage: tuple[bytes, int] | None = None

    def _boundary(self) -> None:
        super()._boundary()
        _require(not self.zone, "missing foot query")
        # A standalone power toggle at 36 °C and 15 minutes has the same
        # bytes as the first step of care. Only the next movement confirms it.
        if self.waist in ("lift", "end_flat"):
            self.waist = None
        _require(not self.ticks and not self.waist, "unfinished program")

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.startswith(_HEAT):
            self._heating(data, now_ms, notify)
            return
        if data == _PROGRAM:
            _require(
                not self.pending and not self.ticks and self.waist in (None, "prepare"),
                "unexpected program start",
            )
            if self.waist == "prepare":
                self.ticks, self.waist = 99, "moving"
            else:
                self.ticks = 666 if self.p2 else 133
            return
        if data == _RESTORE:
            _require(self.frequency, "no frequency to restore")
            self.frequency = False
            return
        key = data if data in _FREQUENCIES else _key(data)[0]
        if self.ticks:
            _require(key == (64 if self.waist else 9), "wrong program movement")
            self.ticks -= 1
            return
        if self.waist == "lift" and key == 64:
            self.waist = "prepare"
            self.minutes[0] = 15
            return
        if self.waist in ("flat", "end_flat") and key == _FLAT:
            self.waist = "end_off" if self.waist == "end_flat" else None
            return
        _require(not self.waist, "unexpected key during waist care")
        if not key:
            _require(self.pending > 0, "unexpected neutral key")
            self._zero()
            return
        if isinstance(key, bytes) or key in _MASSAGE:
            _require(self.massage, "unavailable massage key")
            if isinstance(key, bytes):
                self.frequency = True
            elif key != _TIMER:
                _require(not self.frequency, "missing frequency restore")
            if self.last_massage:
                previous, at = self.last_massage
                _require(data != previous or now_ms - at >= 510, "duplicate massage within 510 ms")
            self.last_massage = (data, now_ms)
            if self.p2:
                report = _timer_report(0 if key == _OFF else 2, code=False)
            elif key == _OFF:
                report = bytes.fromhex("0c9c00000000701700000000ff")
            else:
                report = bytes.fromhex("109c000000007117000000000000000001")
            notify(self.rx, report)
        else:
            _require(key in self.keys, "key absent on this SFD1 product")
        self._press(key, 2)

    def _heating(self, data: bytes, now_ms: int, notify: Notify) -> None:
        _require(
            self.heat
            and not self.pending
            and not self.ticks
            and not self.p2
            and len(data) == 27
            and data[13] in (0, 1)
            and sum(data[6:25]) & 255 == 255
            and data[-2:] == b"\xda\x55",
            "invalid heat frame",
        )
        zone = data[13]
        if data[12] == 0xCE:
            _require(not any(data[14:24]) and zone == self.zone, "expected waist then foot")
            self.zone = 1 - zone
            remaining = [
                max(0, duration - (now_ms - started) // 60_000)
                for duration, started in zip(self.minutes, self.heat_changed_ms, strict=True)
            ]
            grades = [self.grade[i] if value else 0 for i, value in enumerate(remaining)]
            report = bytes.fromhex("129d000000000000cd") + bytes((zone, *grades, *self.temperature))
            notify(self.rx, report + b"".join((n * 60).to_bytes(2, "big") for n in remaining))
            return
        mode, temp = data[14 + zone], data[16 + zone]
        hours, minutes = data[18 + 2 * zone : 20 + 2 * zone]
        unused = (14, 16, 18, 19) if zone else (15, 17, 20, 21)
        _require(
            data[12] == 0xCC
            and mode in (4, 255)
            and 25 <= temp <= 45
            and data[22] <= 2
            and hours < 24
            and minutes < 60
            and not any(data[i] for i in (*unused, 23)),
            "bad heat setting",
        )
        self.grade[zone] = 4 if mode == 4 else 0
        self.heat_changed_ms[zone] = now_ms
        self.temperature[zone] = temp
        self.minutes[zone] = hours * 60 + minutes if mode == 4 else 0
        # Waist care uses the local hour and a fixed 15, then cuts heat before Flat.
        if not zone and not data[22] and temp == 36 and minutes == 15:
            if mode == 4:
                _require(not self.waist, "waist care already started")
                self.waist = "lift"
            elif self.waist == "moving":
                self.waist = "flat"
            elif self.waist == "end_off":
                self.waist = None
            else:
                _require(not self.waist, "unexpected heat stop")
                self.waist = "end_flat"  # Manual End sends off, Flat, off.

    def _rejection(self, name: str) -> tuple[str, str] | None:
        if name == "preset_anti_snore":
            feature = "anti-snore position"
        elif name == "memory_program_1" or (self.memory and name == "memory_program_2"):
            feature = "memory programming"
        elif not self.memory and name == "memory_recall_1":
            feature = "this memory position"
        elif not self.massage and name in {
            "massage_off",
            "massage_foot_toggle",
            "massage_head_toggle",
            "massage_mode_step",
        }:
            feature = "this massage control"
        elif not self.massage and name == "preset_reading":
            feature = "reading position"
        else:
            return None
        return (
            f"Contract Test Bed does not support {feature}.",
            f"The selected SFD1 remote does not offer {feature}.",
        )


def _alarms(bed: _Assist | _Wellness) -> dict[str, Description]:
    if isinstance(bed, _Wellness):
        days = [0, 1, 2, 3, 4]
    else:
        days = [0, 4, 6] if bed.smart else []
    fields = {
        "hour": 6 if days else 7,
        "minute": 30,
        "slot": 1,
        "weekdays": days,
        "wake_action": "none" if bed.wellness else "zero_g",
        "reference_time": "local_start",
        "record_identity": None,
    }
    calls = {
        name: method("configure_alarm", {"alarm": {**fields, "enabled": enabled}})
        for name, enabled in (("alarm:enabled", True), ("alarm:clear", False))
    }
    if isinstance(bed, _Assist) and bed.smart:
        # Smart Life uses slot six for waking, while Sleep Assist reserves it for Flat.
        sixth = {
            **fields,
            "slot": 6,
            "hour": 20,
            "minute": 45,
            "weekdays": [],
            "wake_action": "massage",
        }
        for name, enabled in (("alarm:sixth", True), ("alarm:clear_sixth", False)):
            calls[name] = method("configure_alarm", {"alarm": {**sixth, "enabled": enabled}})
    return calls


def _wellness_sides(bed: _Wellness) -> dict[str, Description]:
    """Visit the A/B vector columns. The ordinary plan runs on Both."""
    calls = {}
    for side in ("side_a", "side_b"):
        select = set_value("select", "wellness_retreat_side", side)
        calls[f"{side}:head_up"] = steps(select, method("move_head_up"))
        calls[f"{side}:massage"] = press("wellness_retreat_head_massage")
        if bed.renew:
            for name in (
                "move_head_down",
                "move_feet_up",
                "move_feet_down",
                "move_tilt_up",
                "move_tilt_down",
                "preset_flat",
                "preset_zero_g",
                "preset_reading",
                "preset_tv",
                "preset_anti_snore",
                "lights_toggle",
            ):
                calls[f"{side}:{name}"] = method(name)
            for key in ("demo", "foot_massage", "massage_mode", "music"):
                calls[f"{side}:{key}"] = press(f"wellness_retreat_{key}")
        else:
            calls[f"{side}:timer"] = press("wellness_retreat_massage_timer")
    return calls


def build(route: Route) -> Recipe | None:
    """Select one of the five reports by the app, route and actual service."""
    if route.bed_type not in BED_TYPES:
        return None
    product = route.entry_data.get("product_type")
    if route.bed_type == "softide_335":
        if (product, route.variant) not in {
            ("44", "sfd1_p1"),
            ("38", "sfd1_p1"),
            ("64", "sfd1_p1"),
            ("59", "sfd1_p2"),
        }:
            return None
        bed = _Softide335(str(product), p2=route.variant == "sfd1_p2")
    elif route.bed_type == "softide":
        if product not in ("primary", "care") or route.variant not in {
            "-1",
            "1",
            "2",
            "3",
            "4",
            "5",
            "6",
            "7",
            "8",
            "9",
            "10",
            "11",
            "other",
        }:
            return None
        bed = _Softide(route)
    elif route.variant is not None:
        return None
    elif route.bed_type == "wellness_retreat":
        if product not in ("renew", "relax"):
            return None
        bed = _Wellness(route)
    else:
        bed = _Assist(route)

    chars = route.layout.get("services", {}).get(bed.service, ())
    props = route.layout.get("properties", {})
    if (
        bed.tx not in chars
        or not {"write", "write-without-response"}.intersection(props.get(bed.tx, ()))
        or (bed.reports and (bed.rx not in chars or "notify" not in props.get(bed.rx, ())))
    ):
        return None

    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    startup: tuple[str, ...] = ()
    control = "back_up"
    if isinstance(bed, (_Assist, _Wellness)):
        control = "head_up"
        extra.update(_alarms(bed))
    if isinstance(bed, _Assist):
        if bed.identity and bed.has_light:
            bed.loss_deadline_ms = 200 if bed.smart else 1000
        if bed.identity:
            observe["sync_clock"] = ("versions",)
            if not bed.smart:
                startup = ("async_refresh_diagnostics",)
        if bed.lighting == "4193":
            extra["light:rgb"] = method("set_light_color", {"tuple": [239, 223, 207]})
            extra["light:white"] = method("set_light_color", {"tuple": [255, 255, 255]})
    elif isinstance(bed, _Wellness):
        if bed.renew:
            bed.loss_deadline_ms = 400
        observe["sync_clock"] = ("hardware_version",)
        extra.update(_wellness_sides(bed))
    elif isinstance(bed, _Softide):
        if not bed.manual:
            return Recipe(
                bed,
                finite=FiniteProbe(press("softide_rest"), 450, 125),
                extra={"session:unsubscribe": method("stop_notify")},
            )
        if route.variant == "3" and not bed.care and "write" in props[bed.tx]:
            bed.loss_deadline_ms = 300
        if bed.split:
            control = "combined_up"
        if route.variant == "3" and not bed.care:
            extra["stop_after_pose"] = steps(method("perform", "reverse_arrow"), method("stop_all"))
        if route.variant == "10" and not bed.care:
            extra["relax:begin"] = press("softide_smart_relaxation")
            extra["relax:expired"] = {**press("softide_query"), "before": {"wait_ms": 600_001}}
    else:
        if bed.p2:
            bed.loss_deadline_ms = 500
        if bed.massage:
            extra["massage:restore"] = method("massage_head_toggle")
        if bed.heat:
            waist = "softide_335_waist_heat"
            foot = "softide_335_foot_heat"
            extra["heat:waist"] = steps(
                climate(waist, temperature=36),
                climate(waist, power=True),
                set_value("number", f"{waist}_duration", 90),
            )
            extra["heat:foot"] = steps(
                climate(foot, temperature=32),
                set_value("number", f"{foot}_duration", 120),
            )
            extra["heat:readback"] = press("softide_335_refresh_heat")
            extra["stop_after_waist_care"] = steps(method("end_waist_care"), method("stop_all"))
    if bed.loss_deadline_ms:
        extra["fault:link_loss"] = method("hold_control", control, 1000)
        extra["after_loss:head_up"] = method("move_head_up")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if bed.reports:
        extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        startup=startup,
        observe_after=observe,
        extra=extra,
        lease_control=control,
        renew=(1200, 800),
        loss_after_ms=75 if bed.loss_deadline_ms else None,
    )
