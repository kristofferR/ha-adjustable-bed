"""BANVILLE SMART CONTROL 0.0.1 (12), com.okin.banvilleco.

P1/P2 candidate E04–E12, E19–E22, recheck and December 5 addendum Q1–Q5.
Stored settings, massage transitions, MFP replies, latency and loss are
synthetic. Status bytes are observers only. There is no position report.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MFP = bytes.fromhex("2a000005810901ffff00002225124b")
_P1_PRESETS = {0x08000000, 0x1000, 0x4000, 0x8000, 0x10000, 0x40000}
_MOTION = {
    "2": {1, 2, 4, 8},
    "3": {1, 2, 4, 8, 16, 32},
    "4": {1, 2, 4, 8, 16, 32, 64, 128},
    "5": {1, 2, 4, 8, 5, 10, 16, 32, 64, 128, 80, 160},
}


class Banville:
    loss_deadline_ms = 200

    def __init__(self, p2: bool, product: str, normal_light: bool) -> None:
        self.p2 = p2
        self.motion = _MOTION["4" if product == "unknown" else product].copy()
        if product == "5":
            self.motion |= {0x100, 0x200} if p2 else {0x40000000, 0x80000000}
        if not p2:
            self.motion |= _P1_PRESETS
        self.held = self.last_ms = 0
        self.second_stop: int | None = None
        self.subscribed = self.ready = self.lost_head = False
        self.features = 0
        self.has_light = product in {"3", "4", "unknown"}
        self.has_massage = product in {"3", "4"}
        self.wakes = {5, 6} if product in {"2", "5"} else {5, 6, 8}
        self.mode = 0 if normal_light else 2
        self.channels = bytes((1, 2, 3, 4) if normal_light else (4, 3, 2, 1))
        self.light_on = True
        self.alarm = bytes.fromhex("2a000003810101800601161101" if p2 else "a50c00007f05062a000100")
        self.status = bytes.fromhex(
            "a50b0000341200000000000000004050060000"
            if product == "unknown"
            else "a50b0000112200000000000000000e0f030000"
        )
        self.timer, self.pattern, self.head, self.foot = (1, 4, 4, 2) if p2 else (2, 3, 4, 1)

    def respond_gatt(
        self,
        action: str,
        service: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("BANVILLE requires the UART service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.lost_head = self.held == 1 and 0 < now_ms - self.last_ms < 200
            self.subscribed = self.ready = False
            self.features = self.held = 0
            self.second_stop = None
        elif action == "before":
            if self.held or self.second_stop is not None:
                raise ValueError("BANVILLE movement ended without both STOPs")
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected BANVILLE {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.p2 and self.ready and data == bytes.fromhex("aa0000010200"):
            self.held = 0
            self.second_stop = None
            return
        motion = bytes.fromhex("aa0000010104") if self.p2 else b"\x05\x02"
        if (
            self.ready
            and data.startswith(motion)
            and len(data) == (10 if self.p2 else 7)
            and not data[-1]
        ):
            key = int.from_bytes(data[len(motion) : -1], "little" if self.p2 else "big")
            self._key(key, now_ms)
            return
        if self.held or self.second_stop is not None:
            raise ValueError("BANVILLE write before release")
        if self.p2 and self.features < 2:
            if data != _MFP:
                raise ValueError("expected BANVILLE MFP index 1")
            # The incomplete mask requests the same index again. Byte 12 on
            # the completed response chooses normal (1) or RGB (2).
            self.features += 1
            notify(
                _RX,
                bytes.fromhex("2a000005810e")
                + bytes((self.features - 1, 1, 0, 0, 0, 0, self.mode or 1)),
            )
            return
        clock = bytes.fromhex("aa0000030108") if self.p2 else b"\x07\x04"
        alarm = bytes.fromhex("aa000003020801") if self.p2 else b"\x07\x05"
        if data.startswith(clock) and len(data) == (14 if self.p2 else 9):
            y, m, d, weekday, hour, minute, second, *_ = data[len(clock) :]
            local = datetime(
                y + (2000 if self.p2 else 1900), m + (not self.p2), d, hour, minute, second
            )
            if local.weekday() + self.p2 != weekday:
                raise ValueError("BANVILLE clock weekday mismatch")
            self.ready = True
        elif not self.ready:
            raise ValueError("expected BANVILLE clock")
        elif data.startswith(alarm) and len(data) == (14 if self.p2 else 10):
            self._set_alarm(data[len(alarm) :])
        elif data == (bytes.fromhex("2a000003810101") if self.p2 else b"\x00\xc0"):
            notify(_RX, self.alarm)
        elif not self.p2 and data == b"\x00\xb0":
            notify(_RX, self._massage_report() if self.has_massage else self.status)
        elif self.p2:
            self._p2(data, notify)
        else:
            raise ValueError(f"unexpected BANVILLE frame {data.hex()}")

    def _key(self, key: int, now_ms: int) -> None:
        if self.second_stop is not None:
            if key or now_ms != self.second_stop:
                raise ValueError("BANVILLE second STOP due after 100 ms")
            self.second_stop = None
        elif not self.p2 and key == 3:
            self.held = 0
        elif not key:
            self.held = 0
            self.second_stop = now_ms + 100
        elif self.held and (self.held != key or now_ms - self.last_ms != 200):
            raise ValueError("BANVILLE hold changed before STOP or missed a refresh")
        elif key in self.motion:
            self.held, self.last_ms = key, now_ms
        elif not self.p2 and self.has_light and key == 0x20000:
            return  # P1 light toggle has no readback.
        elif not self.p2 and self.has_massage and key in {0x200, 0x10000000, 0x800, 0x400}:
            if key == 0x200:
                self.timer = (self.timer + 1) % 4
            elif key == 0x10000000:
                self.pattern = self.pattern % 4 + 1
            elif key == 0x800:
                self.head = (self.head + 1) % 10
            else:
                self.foot = (self.foot + 1) % 10
        else:
            raise ValueError("unknown BANVILLE key for this layout")

    def _set_alarm(self, data: bytes) -> None:
        if self.p2:
            week, wake, marker, hour, minute, reserved, soft = data
            enabled = marker
        else:
            week, wake, hour, minute, reserved, marker, enabled, soft = data
        if any(data) and (
            (week, marker, enabled, reserved) != (255, 1, 1, 0)
            or wake not in self.wakes
            or hour >= 24
            or minute >= 60
            or soft > 1
        ):
            raise ValueError("invalid BANVILLE alarm")
        if self.p2:
            # The parser checks byte 6, but leaves byte 5 unconstrained.
            self.alarm = bytes.fromhex("2a000003810001") + bytes(
                (week, wake, enabled, hour, minute, soft)
            )
        else:
            self.alarm = bytes.fromhex("a50c0000") + bytes(
                (week, wake, hour, minute, 0, enabled, soft)
            )

    def _p2(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("2a0000078100"):
            notify(_RX, bytes.fromhex("2a000007810906000800000b000000"))
        elif self.has_light and data == bytes.fromhex("2a0000048100"):
            # Unknown mode keeps the MFP-derived value. The four channels survive power changes.
            notify(_RX, bytes.fromhex("2a0000048106ff") + bytes((self.light_on,)) + self.channels)
        elif (
            self.has_light
            and data
            == bytes.fromhex("aa0000040106") + bytes((self.mode, not self.light_on)) + self.channels
        ):
            self.light_on = not self.light_on
        elif self.has_massage and data == bytes.fromhex("2a000002810103"):
            notify(_RX, self._massage_report())
        elif self.has_massage and len(data) == 7 and data.startswith(bytes.fromhex("aa0000020101")):
            self._step(data[6])
        elif (
            len(data) == 7
            and data.startswith(bytes.fromhex("aa0000010301"))
            and data[6] in {1, 3, 4, 5, 6, 9}
        ):
            return  # Recall and save are one-shot commands with no reported slot.
        elif (
            len(data) == 7
            and data.startswith(bytes.fromhex("aa0000010501"))
            and data[6] in {0x21, 0x23, 0x24, 0x25, 0x26}
        ):
            return
        else:
            raise ValueError(f"unexpected BANVILLE P2 frame {data.hex()}")

    def _step(self, value: int) -> None:
        # Every control has its own levels. Foot off and head 4 share a code, so
        # synthetic readback takes the one that is a step from the reported state.
        if not self.timer:  # Off, the bed reports no levels, so steps start again.
            self.foot = self.head = self.pattern = 0
        if value == 0x53 + (self.foot + 1) % 5:
            self.foot = value - 0x53
        elif value == 0x4F + (self.head + 1) % 5:
            self.head = value - 0x4F
        elif value == 0x42 + self.pattern % 4:
            self.pattern = value - 0x41
        elif value == (0x41 if self.timer == 3 else 0x49 + self.timer):
            self.timer = 0 if value == 0x41 else value - 0x48
        else:
            raise ValueError("BANVILLE index is not a step from the reported state")

    def _massage_report(self) -> bytes:
        if not self.p2:
            duration = (0, 1, 600, 1200)[self.timer].to_bytes(2, "little")
            return (
                self.status[:4]
                + duration
                + bytes((self.pattern, 0xF0 | self.head, self.foot))
                + self.status[9:]
            )
        head = (self.pattern << 4) | (0, 1, 3, 6, 9)[self.head]
        foot = (min(2, self.pattern) << 4) | (0, 1, 3, 6, 9)[self.foot]
        return (
            bytes.fromhex("2a00000281ff03")
            + bytes((head,))
            + (600 if self.timer else 0).to_bytes(2, "little")
            + bytes((foot,))
            + (600 * self.timer).to_bytes(2, "little")
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_head
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The BLE link dropped while refreshing head up."
        return None


def _alarm(wake: str, hour: int, minute: int, *, gentle: bool = False) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": wake != "none",
                "hour": hour,
                "minute": minute,
                "weekdays": [],
                "wake_action": wake,
                "gentle_wake": gentle,
                "confirm_custom_position": True,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    driver, _, product = (route.variant or "").partition("_")
    if driver not in {"p1", "p2"} or product not in {*_MOTION, "unknown"}:
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    if (
        _TX not in chars
        or _RX not in chars
        or "write-without-response" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None
    bed = Banville(driver == "p2", product, route.receiver_options.get("normal_light", False))
    control = "left_head_up" if product == "5" else "head_up"
    extra = {}
    if bed.p2 and bed.has_massage:
        extra["massage:timer30"] = press("banville_massage_timer")
        extra["massage:timer_off"] = press("banville_massage_timer")
    extra["alarm:enable"] = (
        _alarm("memory_2", 22, 17, gentle=True) if bed.p2 else _alarm("memory_1", 6, 42)
    )
    if 8 in bed.wakes:  # Includes the unknown layout, even without the Massage tab.
        extra["alarm:massage"] = _alarm("massage", 5, 35)
    extra["fault:link_loss"] = method("hold_control", control, 1000)
    extra["after_reconnect:refresh"] = press("banville_refresh")
    extra["alarm:disable"] = _alarm("none", 0, 0)
    if not bed.p2:
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        bed,
        extra=extra,
        lease_control=control,
        renew=(1200, 800),
        loss_after_ms=135,
        observe_after={
            "button:banville_refresh": ("status", "alarm"),
            "after_reconnect:refresh": ("status", "alarm"),
            **{key: ("alarm",) for key in extra if key.startswith("alarm:")},
        },
    )
