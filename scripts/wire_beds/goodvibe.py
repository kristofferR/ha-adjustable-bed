"""Direct bed exchanges for the four apps using the GoodVibe controller.

Sources: Good Vibe Sleep 2.0.1 bulk101-188-001 repair003 (product-builder and
motor notification vectors), Power Bob Base 1.1.0,
Galaxy Bed Control 3.3.0 queue001 and reconciliation001 (COMMON parser and
ACTION-JOIN), MLILY Control 5.0.2 maxqueue001, COMMON001 and reconciliation002
(CF001/CF003 and runtime-menu matrix). App-specific serialization is retained.

Motion rate, initial position, capability presence, companion name, alarm
slot contents and link loss timing are synthetic. Angles are test telemetry
in the documented motor report layout. Separate sleep routes cover existing
writes and GATT roles.
"""

from __future__ import annotations

from collections.abc import Callable

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import Description, method, press, set_value, steps

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_DEFAULT_PROPERTIES = frozenset({"write", "notify", "write-without-response"})
_SLEEP_ROLES = "MLILY Control requires its selected write and notify characteristics"
_APP_NAMES = {
    "goodvibe": "Good Vibe Sleep",
    "bobpowerbase": "Power Bob Base",
    "galaxy": "Galaxy Bed Control",
    "mlily": "MLILY Control",
}
BED_TYPES = tuple(_APP_NAMES)
_LIGHT_MISSING = "This bed model has no light settings"
_LIGHT_PROBES = {
    "light_timer_Always On",
    "button:goodvibe_light_off",
    "gate:light_off",
    "gate:light_timer",
    "gate:light_color",
} | {f"light_timer_{minute} min" for minute in range(1, 16)}
_CLOCK_REPLY = bytes.fromhex("6e09010078")
_LIGHT_REPLY = bytes.fromhex("6e0e00037f")
_MUSIC_REPLY = bytes.fromhex("6e16010186")
_ALARM_ACK = bytes.fromhex("6e07010177")
_ALARM_CANCELLED = bytes.fromhex("6e07010278")
_FAULT_MOVE = "fault:link_loss"
_LOSS_AFTER_MS = 150  # After one full write, between the movement refreshes.

# Action IDs and alarm selectors are the public controller inputs. Operands
# and alarm types are from each app's own frozen product/menu tables.
_ALARMS = {
    ("galaxy", "HNRN"): ("repeat", "3a66ceaa8b98", 0x45),
    ("galaxy", "Y6RM"): ("single", "3a66ceaa8b98", 0x45),
    ("mlily", "brrm"): ("single", "61a7fe7954d9", 0x45),
    ("mlily", "l3rm"): ("single", "54c13a02b356", 0x58),
    ("mlily", "mdrn"): ("repeat", "c47e1167bb98", 0x56),
}


def _seal(frame: bytes) -> bytes:
    return frame + bytes((sum(frame) & 255,))


def _report(group: int, sub: int, operation: int, fields: bytes) -> bytes:
    return _seal(bytes((0x6E, 0x20, len(fields) + 7, group, sub, operation)) + fields)


def _request(operation: str, **data: object) -> Description:
    return {"service": "goodvibe.request", "data": {"operation": operation, **data}}


class GoodVibeBed:
    loss_deadline_ms = 207  # Second refresh, after the first 7 ms GATT write.

    def __init__(
        self,
        route: Route,
        service: str,
        writer: str,
        notifier: str | None,
        motor: tuple[int, int],
        alarm: tuple[str, str, int] | None,
    ) -> None:
        self.app = route.bed_type
        self.product = route.variant
        self.writer = writer
        self.notifier = notifier
        self.single = service == _NORDIC
        self.sleep = self.product in {"sleep_hj", "sleep_rm"}
        self.refusal = (
            {"error": "ValueError", "detail": _SLEEP_ROLES}
            if self.app == "mlily" and self.product == "sleep_rm" and notifier is None
            else None
        )
        self.light = self.app != "goodvibe" and route.receiver_options.get("light", True)
        self.light_page = self.light and (
            self.app != "bobpowerbase" or self.product in ("ultra", "ultra_sh")
        )
        self.alarm = alarm
        self.motor = motor
        self.angle = 20_000  # millidegrees, synthetic
        self.last_ms = 0
        self.report_ms = 0
        self.motion = 0
        self.side = 0
        self.subscribed = False
        self.link_loss = route.receiver_options.get("link_loss") is True
        self.alarm_low: int | None = None
        self.alarms: dict[int, bytes] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if self.refusal:
            raise ValueError("traffic on an RM layout without a distinct notifier")
        notifier = self.notifier
        if notifier is None:
            raise ValueError("missing notifier")
        if action == "disconnect":
            self.subscribed = False
            self.motion = 0
        elif action == "subscribe" and uuid == notifier:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed and data:
            if not self.sleep:
                self._write(data, now_ms, lambda frame: notify(notifier, frame))
        else:
            raise ValueError(f"unexpected GATT {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, emit: NotifyFrame) -> None:
        if self.app == "bobpowerbase" and data[:3] == b"\x6e\x0c\xff":
            if (
                not self.light_page or len(data) != 10 or data[5:7] != b"\x6e\x0d"
                or _seal(data[:4]) != data[:5] or _seal(data[5:9]) != data[5:]
            ):
                raise ValueError(f"invalid Bob light color {data.hex()}")
            return
        raw = self.single and len(data) == 1
        if not raw and (len(data) < 5 or data[0] != 0x6E or _seal(data[:-1]) != data):
            raise ValueError(f"invalid bed frame {data.hex()}")
        combined_query = raw and data == b"\x01"
        if combined_query or data == bytes.fromhex("6e08010178"):
            if self.alarm:
                emit(_CLOCK_REPLY)
        if combined_query or data == bytes.fromhex("6e0a000179"):
            if self.light:
                emit(_LIGHT_REPLY)
        if self.app == "bobpowerbase":
            if combined_query or data == bytes.fromhex("6e15010185"):
                emit(_MUSIC_REPLY)
            if data == b"\x75" or data[:2] == b"\x6e\x01" and data[3] == 0x75:
                if not self.light_page or not raw and data[2] != 0:
                    raise ValueError(f"invalid Bob light off {data.hex()}")
            if data[:2] == b"\x6e\x0b" and not self.light_page:
                raise ValueError("Bob light timer requires the light page")

        if raw or data[:2] == b"\x6e\x01":
            if not raw and (self.single or len(data) != 5 or data[2] > 2):
                raise ValueError(f"invalid side or framing {data.hex()}")
            self._motor(data[0] if raw else data[3], 0 if raw else data[2], now_ms, emit)
        elif data[1] == 5 and self.alarm and self.alarm[0] == "single":
            self.alarm_low = data[2]
        elif data[1] == 6 and self.alarm and self.alarm[0] == "single":
            if self.alarm_low is None or data[3] not in (0, self.alarm[2]):
                raise ValueError("single alarm needs its low byte and supported action")
            minutes = self.alarm_low + (data[2] << 8)
            self.alarm_low = None
            if not 0 <= minutes <= 1440 or bool(minutes) != bool(data[3]):
                raise ValueError("invalid alarm countdown")
            emit(_ALARM_ACK if minutes else _ALARM_CANCELLED)
        elif data[1] == 0x20 or data[2] == 0x20:
            if data[1:3] != bytes((0x20, len(data))):
                raise ValueError(f"wrong {self.app} extended header {data.hex()}")
            self._extended(data, emit)

    def _motor(self, code: int, side: int, now_ms: int, emit: NotifyFrame) -> None:
        if code not in (*self.motor, 0x6E):
            return
        if code == 0x6E and (not self.motion or side not in (self.side, 2)):
            return
        elapsed = now_ms - self.last_ms
        # Only accumulate powered time. The synthetic watchdog stops a lost refresh.
        self.angle = min(65_000, max(0, self.angle + 8 * min(elapsed, 250) * self.motion))
        direction = 0 if code == 0x6E else 1 if code == self.motor[0] else -1
        if direction != self.motion or now_ms - self.report_ms >= 300:
            # COMMON group 1/sub 2, a synthetic sample of the moving actuator.
            emit(_report(1, 2, 3, bytes((0, 0x01, 0x2C, 2, self.angle // 1000, 0x02, 0x58))))
            self.report_ms = now_ms
        self.motion, self.side, self.last_ms = direction, side, now_ms

    def _extended(self, data: bytes, emit: NotifyFrame) -> None:
        group, sub, op = data[3:6]
        fields = data[6:-1]
        if self.app == "galaxy" and self.product == "HNRN" and (group, sub, op) == (6, 3, 0):
            emit(_report(6, 3, 2, b"\x00HJ-TEST"))
        if self.alarm is None or self.alarm[0] != "repeat" or group != 5:
            return
        if (sub, op) == (1, 1):
            if (
                len(fields) != 6
                or not 1 <= fields[0] <= 7
                or fields[1] != 0
                or fields[2] >= 24
                or fields[3] >= 60
                or fields[4] != self.alarm[2]
            ):
                raise ValueError(f"invalid repeat alarm {fields.hex()}")
            self.alarms[fields[0]] = fields
        elif (sub, op) == (1, 0):
            for record in self.alarms.values():
                emit(_report(5, 1, 2, record))
        elif (sub, op) == (2, 1) and len(fields) == 1:
            self.alarms.pop(fields[0], None)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.link_loss
            and name == _FAULT_MOVE
            and error == "ConnectionError"
            and detail == f"{_APP_NAMES[self.app]} session changed"
        ):
            return "The test disconnects the current link after its first delivered movement write"
        if (
            self.refusal
            and name == "connect"
            and {"error": error, "detail": detail} == self.refusal
        ):
            return "MLILY COMMON001 MM requires a distinct NOTIFY characteristic after WRITE_NO_RESPONSE selection"
        if (
            self.refusal
            and declared
            and name in {"button:goodvibe_monitor", "sync_clock"}
            and error == "ConnectionError"
            and detail == "MLILY Control session changed"
        ):
            return "The MM role rejection leaves no active session for this command"
        if (
            declared
            and not self.light_page
            and self.app in {"mlily", "bobpowerbase"}
            and name in _LIGHT_PROBES
            and error == "ValueError"
            and detail == _LIGHT_MISSING
        ):
            if self.light:
                return "The connected product offers a motor light key without a light page"
            return "This product's light menu requires the connected bed's light capability reply"
        return None


type NotifyFrame = Callable[[bytes], None]


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is None:
        return None
    service, chars = next(iter(route.layout["services"].items()))
    writer, nominal_rx = chars
    properties = route.layout.get("properties", {})
    default = properties.get("*", _DEFAULT_PROPERTIES)
    writer_flags = properties.get(writer, default)
    if route.bed_type == "mlily" and route.variant == "sleep_rm":
        # COMMON001's MM loop uses WRITE_NO_RESPONSE before its NOTIFY else-if.
        notifier = (
            nominal_rx
            if "write-without-response" not in properties.get(nominal_rx, default)
            else None
        )
    elif route.variant == "sleep_hj":
        notifier = nominal_rx
    else:
        notifier = writer if "notify" in writer_flags else nominal_rx

    # 6BRM to 6FRM share the head keys whose single-byte codes are their own.
    six_brm = route.variant.lower() == "6brm" or (route.bed_type, route.variant) == (
        "goodvibe", "selector-0004",
    )
    lumbar = route.bed_type == "galaxy" and route.variant == "Y6RM"
    motor = (
        (0x34, 0x37) if six_brm and service == _NORDIC else (0x3F, 0x40) if lumbar else (0x24, 0x25)
    )
    alarm = _ALARMS.get((route.bed_type, route.variant))
    if route.bed_type == "bobpowerbase":
        alarm = ("repeat", "zero_gravity", 0x45)
    bed = GoodVibeBed(route, service, writer, notifier, motor, alarm)
    if bed.sleep:
        return Recipe(bed, blocked_hold=True)

    extra = {}
    if alarm:
        mode, action, _ = alarm
        data: dict[str, object] = {"action": action, "local_time": [6, 45], "enabled": True}
        if mode == "repeat":
            data.update(alarm_id=2, weekdays={"tuple": [0, 2, 4]})
        extra["alarm:enabled_0645"] = _request(mode, **data)
        if mode == "repeat":
            extra["alarm:read"] = _request("alarms")
            extra["alarm:delete"] = _request("delete", alarm_id=2)
            extra["alarm:read_after_delete"] = _request("alarms")
        else:
            extra["alarm:cancel"] = _request("cancel_single")
    if not bed.light_page and route.bed_type in {"mlily", "bobpowerbase"}:
        extra["gate:light_off"] = _request("light_off")
        if route.bed_type == "bobpowerbase":
            extra["gate:light_timer"] = _request("light_duration", seconds=300)
            extra["gate:light_color"] = _request("light_color", rgb={"tuple": [16, 32, 48]})
    elif route.bed_type == "bobpowerbase":
        extra["light:rgb"] = _request("light_color", rgb={"tuple": [16, 32, 48]})
    if route.bed_type == "bobpowerbase" and not bed.single and route.variant.endswith("_sh"):
        if route.variant == "elite_sh" or bed.light_page:
            key = "goodvibe_light" if route.variant == "elite_sh" else "goodvibe_light_off"
            extra["light:right_selected"] = steps(
                set_value("select", "goodvibe_side", "1"), press(key),
            )

    control = {
        "bobpowerbase": "head_up",
        "goodvibe": "5d183b029875397d",
        "galaxy": "c5b0f8225ba7" if lumbar else "558c0081b122" if six_brm else "f2b8b295e814",
        "mlily": "9f4f2493dee8" if six_brm else "c9c6dc2a9231",
    }[route.bed_type]
    split_nordic = (
        bed.single
        and route.bed_type == "bobpowerbase"
        and route.variant in {"elite_sh", "ultra_sh"}
    )
    lease_setup = set_value("select", "goodvibe_side", "0") if split_nordic else None
    if bed.link_loss:
        extra[_FAULT_MOVE] = method("hold_control", f"goodvibe_{control}", 500)
        extra["after_reconnect:head_up"] = method("hold_control", f"goodvibe_{control}", 350)
    return Recipe(
        bed,
        extra=extra,
        lease_control=f"goodvibe_{control}",
        lease_setup=lease_setup,
        renew=(1200, 800),
        stop_ms=1275,
        loss_after_ms=_LOSS_AFTER_MS if bed.link_loss else None,
    )
