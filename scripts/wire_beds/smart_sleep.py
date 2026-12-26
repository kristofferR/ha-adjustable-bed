"""OKIN Smart Sleep 2.4.9 (263), com.bedding.monitor.sleep_monitor.release.

The frozen P1/P2 command and parser tables, V001–V126 and A1–A4 repairs
define the bed channel. Identity, firmware, initial values, massage steps,
reply timing, persistence and the interrupted hold are synthetic. No position
reports, side selection or interpretation of the opaque P2 initializer.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, cover, method, set_value, steps, stop

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_GAP = "00001800-0000-1000-8000-00805f9b34fb"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_PROTOCOL = "00002a27-0000-1000-8000-00805f9b34fb"
_P1_MODELS = {"0", "2", "3", "4", "5", "6", "7", "8", "11", "67", "80"}
_P1_MOTORS = {1 << i for i in range(8)} | {0x40000000, 0x80000000}
_P1_PRESETS = {0x1000, 0x2000, 0x4000, 0x8000}
_P1_COMMON = {0x010000, 0x040000, 0x08000000}  # Memories 1/2 and flat.
_P1_MASSAGE = {0x0100, 0x02000000, 0x10000000, 0x0200, 0x0800, 0x0400}
_P1_STOP = bytes.fromhex("05020000000000")
_P2_INIT = bytes.fromhex("2a000005810900ffff00002225124b")
_P2_STOP = bytes.fromhex("aa0000010200")
_P2_MOTOR = bytes.fromhex("aa0000010104")
_P2_RELEASE = _P2_MOTOR + bytes(4)
_P2_MOTORS = {_P2_MOTOR + (1 << bit).to_bytes(4, "little") for bit in range(10)}
_P2_SAVES = {bytes.fromhex("aa0000010501") + bytes([i]) for i in range(0x21, 0x27)}
_P2_RECALLS = {bytes.fromhex("aa0000010301") + bytes([i]) for i in (1, 2, 3, 4, 5, 6, 9)}
_P2_MASSAGE = bytes.fromhex("aa0000020101")
_P2_ALARM = bytes.fromhex("aa000003020701")


class Receiver:
    loss_write_count = 2

    def __init__(
        self, model: int, p2: bool, readable: set[str], *, voice_firmware: bool = False
    ) -> None:
        self.model = model
        self.p2 = p2
        self.loss_deadline_ms = 200 if p2 else 300
        self.readable = readable
        self.identity = {
            _NAME: b"SLEEP",
            _FIRMWARE: b"1.1" if voice_firmware else b"1.0",
            _PROTOCOL: b"SLEEPVOICE",
        }
        self.subscribed = self.initialized = self.lost_hold = False
        self.stop = _P2_STOP if p2 else _P1_STOP
        self.previous_stop = False
        self.held: bytes | None = None
        self.light = True
        self.settings = bytearray.fromhex("a50b000058020203040000000000010103000100")
        # The firmware and protocol strings select the privacy bit independently of P2.
        self.new_privacy = voice_firmware
        if self.new_privacy:
            self.settings[18:20] = b"\x00\x02"
        self.wave = 2 if p2 else 1
        self.head, self.foot, self.timer = 2, 3, 2
        self.alarm = bytes.fromhex("2a0000038107017f0901061e00" if p2 else "a50c00008005061e000100")

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        expected = (_GAP if uuid == _NAME else _INFO) if action == "read" else _SERVICE
        if service != expected:
            raise ValueError("Wrong Smart Sleep service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_hold = self.held == (
                _P2_MOTOR + b"\x01\x00\x00\x00" if self.p2 else bytes.fromhex("05020000000100")
            )
            self.subscribed = self.initialized = self.previous_stop = False
            self.held = None
        elif action == "read" and uuid in self.readable and not self.subscribed:
            return self.identity[uuid]
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
            if self.p2:
                notify(_NOTIFY, self._light_report())  # Unsolicited. No light query is known.
        elif not self.subscribed:
            raise ValueError("Smart Sleep requires a subscription")
        elif self.p2 and not self.initialized:
            if action != "write" or uuid != _WRITE or data != _P2_INIT:
                raise ValueError("Expected Smart Sleep P2 initializer")
            self.initialized = True
        elif action == "before":
            if self.held is not None:
                raise ValueError("Missing Smart Sleep release before next command")
            self.previous_stop = False
        elif action == "write" and uuid == _WRITE:
            self._write(data, notify)
            self.previous_stop = data == self.stop
        else:
            raise ValueError(f"Unexpected Smart Sleep {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.held is not None:
            release = _P2_RELEASE if self.held.startswith(_P2_MOTOR) else self.stop
            if data == release:
                self.held = None
            elif data != self.held:
                raise ValueError("Smart Sleep key changed or wrong release while held")
            return
        if data == self.stop:
            return
        if data == b"\x00\xb0":
            strength = (0, 1, 3, 4, 5)
            self.settings[4:6] = self._ticks()
            self.settings[6:9] = bytes([self.wave + 1, strength[self.head], strength[self.foot]])
            notify(_NOTIFY, bytes(self.settings))
        elif data in (b"\x01\xb2\x00", b"\x01\xb2\x01"):
            if self.new_privacy:
                self.settings[19] = 2 * data[2]
            else:
                self.settings[18] = data[2]
        elif data in (b"\x01\x0a\x01", b"\x01\x0a\x02", b"\x01\x0a\x03"):
            self.settings[14] = data[2]
        elif data == b"\x02\x0b\x02\x06\x01":
            return  # Demo does not replace the selected setting.
        elif (
            len(data) == 5
            and data[:2] == b"\x02\x0b"
            and data[4] == 1
            and tuple(data[2:4]) in ((0, 0), (1, 1), (1, 3), (1, 6))
        ):
            self.settings[15:17] = data[2:4]
        elif data == (bytes.fromhex("2a000003810101") if self.p2 else b"\x00\xc0"):
            notify(_NOTIFY, self.alarm)
        elif data.startswith(_P2_ALARM if self.p2 else b"\x07\x05"):
            self._set_alarm(data)
        elif data.startswith(bytes.fromhex("aa0000030107") if self.p2 else b"\x07\x04"):
            year, month, day, weekday, h, m, s = data[6:] if self.p2 else data[2:]
            if self.p2:
                expected = datetime(2000 + year, month, day, h, m, s).isoweekday()
            else:
                expected = datetime(1900 + year, month + 1, day, h, m, s).weekday()
            if expected != weekday:
                raise ValueError("Invalid Smart Sleep weekday")
        elif self.p2:
            self._p2(data, notify)
        else:
            self._p1(data, notify)

    def _p1(self, data: bytes, notify: Notify) -> None:
        if data == b"\x02\x0b\x02\x06\x01":
            return
        if data == b"\x01\xb6\x01" and self.model == 8:
            self.held = data
            notify(_NOTIFY, bytes.fromhex("a70102002a"))
            return
        if len(data) != 7 or data[:2] != b"\x05\x02" or data[-1]:
            raise ValueError("Invalid Smart Sleep P1 frame")
        key = int.from_bytes(data[2:6], "big")
        if key == 0x020000 and self.previous_stop:
            return  # No light report on P1.
        if key in _P1_MASSAGE:
            if key in (0x0100, 0x02000000):
                self.timer = 2 if key == 0x0100 else 0
            elif key == 0x0200:
                self.timer = self.timer % 3 + 1
            elif key == 0x10000000:
                self.wave = self.wave % 4 + 1
            elif key == 0x0800:
                self.head = self.head % 4 + 1
            else:
                self.foot = self.foot % 4 + 1
        elif key not in _P1_MOTORS | _P1_COMMON and (self.model == 8 or key not in _P1_PRESETS):
            raise ValueError("Unknown Smart Sleep P1 key or missing STOP")
        self.held = data

    def _ticks(self) -> bytes:
        return (0, 1, 600, 1200)[self.timer].to_bytes(2, "little")

    def _light_report(self) -> bytes:
        return bytes.fromhex("2a000004810602") + bytes(
            [self.light, 0, 0, 0, 100 if self.light else 0]
        )

    def _p2(self, data: bytes, notify: Notify) -> None:
        if data in _P2_MOTORS:
            self.held = data
        elif data == bytes.fromhex("2a000002810103"):
            strength = (0, 1, 3, 6, 9)
            head = 0x10 | strength[self.head]
            foot = self.wave << 4 | strength[self.foot]
            notify(_NOTIFY, bytes.fromhex("2a000002810703") + bytes([head, *self._ticks(), foot]))
        elif data.startswith(_P2_MASSAGE) and len(data) == 7:
            op = data[6]
            if op in (0x40, 0x41):
                self.timer = 2 if op == 0x40 else 0
            elif 0x42 <= op <= 0x45:
                self.wave = op - 0x41
            elif 0x49 <= op <= 0x4B:
                self.timer = op - 0x48
            elif 0x50 <= op <= 0x53:
                self.head = op - 0x4F
            elif 0x54 <= op <= 0x57:
                self.foot = op - 0x53
            else:
                raise ValueError("Unknown Smart Sleep P2 massage key")
            self.held = data
        elif data in _P2_SAVES or (self.previous_stop and data in _P2_RECALLS):
            return
        elif self.previous_stop and data in (
            bytes.fromhex("aa00000401050000"),
            bytes.fromhex("aa00000401050001"),
        ):
            self.light = bool(data[-1])
            notify(_NOTIFY, self._light_report())
        else:
            raise ValueError("Unknown Smart Sleep P2 frame or missing STOP")

    def _set_alarm(self, data: bytes) -> None:
        if self.p2:
            body = data[7:]
            if body != bytes(6) and (
                len(body) != 6
                or body[1] not in range(1, 10)
                or body[2] != 1
                or body[3] > 23
                or body[4] > 59
                or body[5]
            ):
                raise ValueError("Invalid Smart Sleep P2 alarm")
            self.alarm = bytes.fromhex("2a000003810701") + body
        else:
            if (
                len(data) != 10
                or data[9] > int(self.model == 67)
                or (
                    data[2:9] != bytes(7)
                    and (
                        data[3] not in (1, 5, 6, 8, 9)
                        or data[4] > 23
                        or data[5] > 59
                        or data[6:9] != b"\x00\x01\x01"
                    )
                )
            ):
                raise ValueError("Invalid Smart Sleep P1 alarm")
            self.alarm = bytes.fromhex("a50c0000") + data[2:8] + data[9:]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and not self.p2 and error == "ValueError":
            if (
                name in ("memory_program_1", "memory_program_2")
                and detail == "This bed model cannot save that preset"
            ):
                return "P1 only recalls memories. The long-press message has no save frame."
            if (
                self.model == 8
                and name in ("preset_zero_g", "preset_tv", "preset_anti_snore", "preset_lounge")
                and detail == "This model does not offer that preset"
            ):
                return "Model 8 replaces these four legacy presets with AI zero."
        if (
            declared
            and (self.p2 or self.model == 0)
            and name == "child:move"
            and error == "ValueError"
            and detail == "Smart Sleep child mode is enabled in Home Assistant"
        ):
            return "The local child switch blocks movement. The safety STOP remains available."
        if (
            declared
            and self.lost_hold
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The injected disconnect interrupted the held head key before its next refresh."
        return None


def _alarm(
    preset: str,
    *,
    enabled: bool = True,
    hour: int = 6,
    minute: int = 30,
    week: int | None = 127,
    flexible: bool = False,
) -> Description:
    return method(
        "configure_clock_alarm",
        enabled=enabled,
        weekdays=[],
        hour=hour,
        minute=minute,
        preset=preset,
        flexible=flexible,
        week_mask=week,
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    chars = services.get(_SERVICE, ())
    properties = route.layout.get("properties", {})
    default = properties.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    p2 = route.variant == "p2"
    product = str(route.entry_data.get("product_type", "0"))
    if (
        route.bed_type != "smart_sleep"
        or route.variant not in ("p1", "p2")
        or product not in ({"80"} if p2 else _P1_MODELS)
        or _WRITE not in chars
        or _NOTIFY not in chars
        or "write" not in properties.get(_WRITE, default)
        or not {"notify", "indicate"}.intersection(properties.get(_NOTIFY, default))
    ):
        return None
    readable = {
        uuid
        for uuid in (_NAME, _FIRMWARE, _PROTOCOL)
        if uuid in services.get(_GAP if uuid == _NAME else _INFO, ())
        and "read" in properties.get(uuid, default)
    }
    bed = Receiver(int(product), p2, readable, **route.receiver_options)
    extra: dict[str, Description] = {}
    if p2:
        extra["light:toggle_again"] = method("lights_toggle")
        extra["hold:save_memory_1"] = method("hold_control", "preset_memory_1", 5600)
        for label in ("app_zero_g", "app_flat", "app_memory_1", "app_memory_2", "app_vibration"):
            extra[f"alarm:{label}"] = _alarm(label)
        extra["alarm:tv"] = _alarm("tv", week=21)
        extra["alarm:flat"] = _alarm("flat", hour=23, minute=59)
        extra["alarm:once"] = _alarm("memory_2", hour=2, minute=45, week=None)
    elif bed.model == 67:
        extra["alarm:flexible"] = _alarm("memory_1", flexible=True)
    else:
        extra["alarm:once"] = _alarm("massage", hour=23, minute=59, week=None)
    fault = p2 or bed.model == 0
    if fault:
        extra["child:enable"] = set_value("switch", "smart_sleep_child_mode", True)
        extra["child:move"] = cover("back", "open")
        extra["child:stop"] = method("stop_all")
        extra["child:disable"] = set_value("switch", "smart_sleep_child_mode", False)
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:back"] = cover("back", "close")
    extra["alarm:off"] = _alarm("flat", enabled=False, flexible=bed.model == 67)
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "smart_sleep":
        extra["stop_during_save"] = stop(
            method("hold_control", "preset_memory_1", 5500), scheduled=True, after_s=1,
        )
        extra["stop_after_save_threshold"] = stop(
            method("hold_control", "preset_memory_1", 12000), scheduled=True, after_s=6.5,
        )
        extra["stop_after_demo"] = steps(
            method("select_option", "antisnore", "demo"), method("stop_all"),
        )
    if not p2 and bed.model == 8:
        extra["stop_after_ai_zero"] = steps(method("recall", "ai_zero"), method("stop_all"))
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=150 if fault else None)
