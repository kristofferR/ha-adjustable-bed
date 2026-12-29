"""RMControl 21.3.7 (com.richmat.rmcontrol2), opt-in Richmat products.

Use the 20260906 comparison's GATT table, queue and repaired product rows
with the 20260908 packet amendment, specialized review and scalar review.
The Richmat guide's RMControl notifications and test_rmcontrol_protocol's
independently transcribed vectors supply the reply fields. GATT properties,
reply timing, initial values, device storage, link loss and travel are synthetic.
A numbered motor following a held key here does not identify a physical axis.
"""

from __future__ import annotations

from datetime import UTC, datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route, _richmat_brand_apps, _richmat_remote_apps
from ._richmat_layouts import ALL_OFF

BED_TYPES = ("richmat", "sleepmor", "longlife", *_richmat_brand_apps.BED_TYPES)
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_CHANNELS = {
    _W1: ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),
    _N1: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
}
_SIDES = {"left": 0, "right": 1, "both": 2}

# detailsPageDisplayList, including the long operands only where offered.
_HELD = {
    "ADRM": bytes.fromhex("24 25 26 27 3f 40"),
    "MXRN": bytes.fromhex("24 25 26 27 3f 40"),
    "HNRN": bytes.fromhex("24 25 26 27 31"),
}
_TAPS = {
    "ADRM": bytes.fromhex("2b 2c 2d 2e 2f 30 31 3c 45 46 48 4c 4d 4e 4f 58 59 62 64 65 66 69"),
    "MXRN": bytes.fromhex("2b 2c 2e 2f 31 3d 45 58 59 6b cb cc cd ce cf f2"),
    "HNRN": bytes.fromhex("3c 45 46 66 69 bc bd"),
}
_ALARMS = {
    "ADRM": bytes.fromhex("58 45 46 59 4c 4e"),
    "MXRN": bytes.fromhex("f2 45 58 3d 59 31 6b 2e 2f"),
}
_NO_MASSAGE = {
    "massage_head_up",
    "massage_head_down",
    "massage_foot_up",
    "massage_foot_down",
    "massage_mode_step",
}
_SYNC = {"set_synchro_on", "set_synchro_off"}
_ABSENT = {
    "ADRM": {"lumbar_up", "lumbar_down", *_SYNC},
    "MXRN": {
        "pillow_up",
        "pillow_down",
        "preset_anti_snore",
        "lights_toggle",
        "lights_off",
        *_SYNC,
        *_NO_MASSAGE,
    },
    "HNRN": {
        "lumbar_up",
        "lumbar_down",
        "pillow_up",
        "pillow_down",
        "preset_tv",
        "preset_lounge",
        *_NO_MASSAGE,
    },
}
_UNIX = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_SLEEP = bytes.fromhex("6e2008060300009f")
_CLOCK = bytes.fromhex("6e08010178")
_LIGHT = bytes.fromhex("6e0a000179")


def _checked(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


class RMControl:
    # One accepted frame, then the next refresh and cleanup see the lost link.
    loss_deadline_ms = 100
    loss_write_count = 1

    def __init__(self, product: str, transport: str, side: int) -> None:
        self.product = product
        self.writer, self.notifier = _CHANNELS[transport]
        self.nordic = transport == _N1
        self.side = side
        self.subscribed = False
        self.probes: list[bytes] = []
        self.last_ms: int | None = None
        self.motion: int | None = None
        self.angle = 45
        self.epoch: tuple[int, int] | None = None
        self.low: int | None = None
        self.alarms: dict[int, bytes] = {}
        self.snore_enabled = 1
        self.snore_config = (2, 20)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.last_ms = self.motion = self.low = self.epoch = None
        elif action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
            self.probes = [b"\x00" if self.nordic else bytes.fromhex("6e02010071")]
            if self.product in _ALARMS:
                self.probes.extend((_UNIX, _CALENDAR))
            if self.product == "HNRN":
                self.probes.append(_SLEEP)
            self.probes.extend((_CLOCK, _LIGHT))
        elif action == "before":
            if self.motion is not None or self.low is not None or self.epoch or self.probes:
                raise ValueError("Unfinished RMControl movement, frame pair or setup")
        elif action == "write" and uuid == self.writer and self.subscribed:
            if self.last_ms is not None and now_ms - self.last_ms < 100:
                raise ValueError("RMControl queue spacing is at least 100 ms")
            self._write(data, now_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("RMControl requires the selected write and notification roles")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.probes:
            probe = self.probes[0]
            # Both checks reduce to the same byte on Nordic. Only their order distinguishes them.
            expected = b"\x01" if self.nordic and probe in (_CLOCK, _LIGHT) else probe
            if data != expected and not (probe in (_UNIX, _CALENDAR) and data.startswith(probe)):
                raise ValueError("Wrong RMControl startup order or query")
            self.probes.pop(0)
            if probe == _SLEEP:
                notify(self.notifier, _checked(bytes.fromhex("6e200a0603030041ff")))
            elif probe == _CLOCK:
                # Even this reply cannot give HNRN an alarmList.
                notify(self.notifier, bytes.fromhex("6e09010078"))
            elif probe == _LIGHT:
                notify(self.notifier, bytes.fromhex("6e0e00037f"))
            if probe not in (_UNIX, _CALENDAR):
                return

        if self.epoch is not None and not data.startswith(_CALENDAR):
            raise ValueError("Expected local calendar after Unix time")
        if self.low is not None and not data.startswith(b"\x6e\x06"):
            raise ValueError("Expected alarm high byte immediately after low")
        if self.nordic and len(data) == 1:
            self._action(data[0], now_ms, notify)
            return
        if data.startswith(b"\x6e\x0c\xff") and len(data) == 10:
            if (
                self.motion
                or data[5:7] != b"\x6e\x0d"
                or data != _checked(data[:4]) + _checked(data[5:9])
            ):
                raise ValueError("Invalid RMControl RGB pair")
            notify(self.notifier, _checked(bytes.fromhex("6e200b04010300") + data[3:4] + data[7:9]))
            return
        if len(data) < 5 or data[0] != 0x6E or _checked(data[:-1]) != data:
            raise ValueError("Invalid RMControl frame or checksum")
        if not self.nordic and len(data) == 5 and data[1] == 1 and data[2] == self.side:
            self._action(data[3], now_ms, notify)
        elif self.motion:
            raise ValueError("Missing RMControl STOP")
        elif data[1] == 0x0B and len(data) == 5:
            seconds = int.from_bytes(data[2:4])
            if seconds != 65535 and seconds not in range(60, 901, 60):
                raise ValueError("Invalid light timer")
            notify(self.notifier, _checked(bytes.fromhex("6e200a04020200") + data[2:4]))
        elif data.startswith((_UNIX, _CALENDAR)) and self.product in _ALARMS:
            self._sync(data)
        elif self.product == "ADRM" and len(data) == 5 and data[1] in (5, 6):
            self._countdown(data, notify)
        elif self.product == "MXRN" and data[1:2] == b"\x20" and data[3] == 5:
            self._repeat(data, notify)
        elif self.product == "HNRN" and data[1:2] == b"\x20" and data[3] == 6:
            self._snore(data, notify)
        else:
            raise ValueError(f"Unexpected RMControl {self.product} frame {data.hex()}")

    def _action(self, code: int, now_ms: int, notify: Notify) -> None:
        if self.motion is not None:
            if code not in (self.motion, 0x6E) or self.last_ms is None:
                raise ValueError("Changed RMControl key without STOP")
            elapsed = now_ms - self.last_ms
            if code != 0x6E and elapsed != 100:
                raise ValueError("Expected 100 ms RMControl refresh")
            if self.motion in (0x24, 0x25):
                delta = (1 if self.motion == 0x24 else -1) * (elapsed // 100)
                self.angle = max(0, min(255, self.angle + delta))
        if code in (0x6E, ALL_OFF) or code in _HELD[self.product]:
            if code in (0x24, 0x25) or self.motion in (0x24, 0x25):
                notify(
                    self.notifier, _checked(bytes.fromhex("6e200a0103030124") + bytes([self.angle]))
                )
            self.motion = None if code == 0x6E else code
        # The harness also probes two undeclared inherited massage methods.
        # Record their bytes without attributing a receiver effect to them.
        elif code not in _TAPS[self.product] and code not in (0x4C, 0x4E):
            raise ValueError(f"Unknown {self.product} action {code:02x}")

    def _sync(self, data: bytes) -> None:
        if data.startswith(_UNIX) and len(data) == 12:
            self.epoch = (int.from_bytes(data[6:10]), int.from_bytes(data[10:11], signed=True))
        elif data.startswith(_CALENDAR) and len(data) == 13 and self.epoch is not None:
            unix, zone = self.epoch
            local = datetime(1970 + data[6], *data[7:12], tzinfo=UTC)
            offset = local.timestamp() - unix
            if offset % 60 or int(offset / 3600) != zone:
                raise ValueError("RMControl calendar disagrees with Unix time and whole-hour zone")
            self.epoch = None
        else:
            raise ValueError("Invalid RMControl time sync pair")

    def _countdown(self, data: bytes, notify: Notify) -> None:
        if data[1] == 5 and data[3] == 0:
            self.low = data[2]
            return
        if data[1] != 6 or self.low is None:
            raise ValueError("Missing countdown low frame")
        minutes = self.low + (data[2] << 8)
        if data[3] not in (_ALARMS["ADRM"] if minutes else b"\x00"):
            raise ValueError("Invalid countdown action")
        self.low = None
        notify(self.notifier, bytes.fromhex("6e07010177" if minutes else "6e07010278"))

    def _repeat(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("6e2008050100009c"):
            for record in self.alarms.values():
                notify(self.notifier, _checked(bytes.fromhex("6e200d050102") + record))
        elif (
            data.startswith(bytes.fromhex("6e2008050201")) and len(data) == 8 and 1 <= data[6] <= 7
        ):
            self.alarms.pop(data[6], None)
        elif data.startswith(bytes.fromhex("6e200d050101")) and len(data) == 13:
            slot, flag, hour, minute, command, days = data[6:-1]
            if (
                not 1 <= slot <= 7
                or flag
                or hour >= 24
                or minute >= 60
                or not days
                # The app appends its on/off switch as the last bit (getRepeatCode).
                or not days & 1
                or command not in _ALARMS["MXRN"]
            ):
                raise ValueError("Bad repeat alarm fields")
            self.alarms[slot] = data[6:-1]
        else:
            raise ValueError("Invalid repeat alarm request")

    def _snore(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("6e2008060100009d"):
            notify(
                self.notifier,
                _checked(bytes.fromhex("6e200906010300") + bytes([self.snore_enabled])),
            )
        elif data == bytes.fromhex("6e20090605000000a2"):
            mode, value = self.snore_config
            notify(self.notifier, _checked(bytes.fromhex("6e200a06050200") + bytes([mode, value])))
        elif (
            data.startswith(bytes.fromhex("6e200906010100"))
            and len(data) == 9
            and data[7] in (0, 1)
        ):
            self.snore_enabled = data[7]
        elif (
            data.startswith(bytes.fromhex("6e200a060501"))
            and len(data) == 10
            and data[6] in (1, 2)
            and data[7] == 0
        ):
            self.snore_config = data[6], data[8]
        else:
            raise ValueError("Invalid RMControl snore request")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ValueError":
            if (
                name in _ABSENT[self.product] | {"lights_on", "massage_toggle", "massage_off"}
                and detail == "Action is absent or ambiguous for this RMControl product"
            ):
                return f"{self.product} has no matching handset action"
            if self.product == "HNRN":
                if name in _SYNC and detail == "This product action requires a long press":
                    return "HNRN provides SyncOn and SyncOff only as long presses"
                if (name, detail) in {
                    ("memory_recall_1", "This bed has no such memory position"),
                    ("memory_program_1", "This memory position cannot be saved"),
                }:
                    return "HNRN has no memory positions"
        if declared:
            if self.product in _ALARMS and (name, error, detail) == (
                "rmcontrol_sync_alarm_time",
                "ValueError",
                "Alarm time synchronization requires an aware datetime",
            ):
                return "The wall-time probe lacks the UTC offset required by the Unix/zone frame"
            if self.product == "ADRM":
                if name in {"rmcontrol_query_alarms", "rmcontrol_delete_alarm_1"} and (
                    error,
                    detail,
                ) == ("unsupported", ""):
                    return "ADRM uses a countdown and has no repeating slots"
                if (name, error, detail) == (
                    "rmcontrol_alarm_30",
                    "ValueError",
                    "An active alarm requires an action",
                ):
                    return "A nonzero countdown requires an alarmList action"
                if (name, error, detail) == (
                    "alarm:unlisted",
                    "ValueError",
                    "Alarm action is absent or ambiguous in the product's alarm catalog",
                ):
                    return "Reading is absent from ADRM's alarmList"
            if self.product == "HNRN" and (name, error, detail) == (
                "alarm:no_catalog",
                "unsupported",
                "",
            ):
                return "ClockEvent does not supply HNRN with an alarmList"
            if self.product == "MXRN" and (name, error, detail) == ("alarm:30", "unsupported", ""):
                return "MXRN uses repeating slots and has no countdown"
            if self.product == "MXRN" and (name, error, detail) == (
                "fault:link_loss",
                "BedNotConnectedError",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            ):
                return "The link dropped during the held key before the next refresh"
        return None


def _alarm(enabled: bool, **fields: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **fields,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type in _richmat_brand_apps.BED_TYPES:
        return _richmat_brand_apps.build(route)
    if route.bed_type != "richmat":
        return _richmat_remote_apps.build(route)
    product = route.entry_data.get("rmcontrol_product")
    if isinstance(product, str) and product.startswith("21.4.1:"):
        from . import _rmcontrol_2141

        return _rmcontrol_2141.build(route, product.removeprefix("21.4.1:"))
    side = route.entry_data.get("rmcontrol_side", "left")
    if product not in _HELD or side not in _SIDES:
        return None
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    if len(services) != 1:
        return None
    service, chars = next(iter(services.items()))
    if service not in _CHANNELS or route.variant not in (
        None,
        "auto",
        "nordic" if service == _N1 else "wilinke",
    ):
        return None
    writer, notifier = _CHANNELS[service]
    if (
        not {writer, notifier} <= set(chars)
        or {"write", "write-without-response"}.isdisjoint(properties.get(writer, ()))
        or "notify" not in properties.get(notifier, ())
    ):
        return None

    bed = RMControl(product, service, _SIDES[side])
    extra: dict[str, Description]
    observe: dict[str, tuple[str, ...]] = {}
    if product == "ADRM":
        extra = {
            "light:rgb": method("set_light_color", (1, 2, 3)),
            "alarm:unlisted": _alarm(True, hour=7, minute=35, wake_action="reading"),
            "alarm:30": method("rmcontrol_single_alarm", 30, "TVPosition"),
            "alarm:once": _alarm(True, hour=11, minute=37, wake_action="lounge"),
            "alarm:cancel": _alarm(False),
        }
    elif product == "MXRN":
        extra = {
            "alarm:30": method("rmcontrol_single_alarm", 30, "TVPosition"),
            "alarm:repeat": _alarm(
                True, slot=3, hour=7, minute=35, weekdays=[0, 6], wake_action="lounge"
            ),
            "alarm:reading": _alarm(
                True, slot=1, hour=7, minute=35, weekdays=[1, 3], wake_action="reading"
            ),
            "alarm:readback": method("rmcontrol_query_alarms"),
            "fault:link_loss": {**method("move_head_up"), "before": {"wait_ms": 100}},
            "alarm:delete": _alarm(False, slot=3),
            "alarm:remaining": method("rmcontrol_query_alarms"),
        }
        observe = dict.fromkeys(
            ("alarm:readback", "alarm:remaining"), ("last_received_alarm_records",)
        )
    else:
        extra = {
            "alarm:no_catalog": method("rmcontrol_query_alarms"),
            "snore:count": method("rmcontrol_anti_snore_config", "count", 9),
            "snore:count_readback": method("rmcontrol_query_anti_snore"),
            "snore:time": method("rmcontrol_anti_snore_config", "time", 9),
            "snore:time_readback": method("rmcontrol_query_anti_snore"),
        }
    return Recipe(
        bed,
        renew=(1200, 800),
        extra=extra,
        observe_after=observe,
        loss_after_ms=60 if product == "MXRN" else None,
    )
