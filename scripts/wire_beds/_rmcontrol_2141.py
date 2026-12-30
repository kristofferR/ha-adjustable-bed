"""Simulated receiver for the RMControl 21.4.1 command and callback sequences."""

from datetime import UTC, datetime

from scripts.wire_calls import method, set_value, timed_move

from . import Notify, Recipe, Route, gatt_properties
from .rmcontrol import _alarm, _checked

_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_TX = {
    _W1: "d44bc439-abfd-45a2-b575-925416129600",
    _N1: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
}
_SIDES = {"left": 0, "right": 1, "both": 2}
_CLOCK = bytes.fromhex("6e0801")
_LIGHT = bytes.fromhex("6e0a00")
_UNIX = bytes.fromhex("6e0c20080201")
_CALENDAR = bytes.fromhex("6e0d20080301")

_HELD = {
    "A0RM": bytes.fromhex("24 25 26 27 3f 40"),
    "ADRM": bytes.fromhex("24 25 26 27 3f 40"),
    "MXRN": bytes.fromhex("24 25 26 27 3f 40"),
    "RNRN": bytes.fromhex("24 25 26 27"),
    "RNRN:split_head": bytes.fromhex("24 25 26 27"),
    "V9RM": bytes.fromhex("24 25 26 27 3f 40"),
    "V9RM:split_head": bytes.fromhex("24 25 26 27 41 42"),
    "HNRN": bytes.fromhex("24 25 26 27 31"),
    "D1RM": bytes.fromhex("24 25 26 27"),
    "D9RM": bytes.fromhex("24 25 26 27"),
    "QGRN": bytes.fromhex("24 25 26 27"),
    "H6RM": bytes.fromhex("24 25 26 27 2e 2f 31"),
    "N6RN": bytes.fromhex("24 25 26 27 29 2a 3f 40"),
    "T5RN": bytes.fromhex("24 25 26 27"),
}
_TAPS = {
    "A0RM": bytes.fromhex("2b 2c 2d 2e 2f 30 31 45 46 48 4c 4e 58 5e 64 66 69"),
    "ADRM": bytes.fromhex("2b 2c 2d 2e 2f 30 31 3c 45 46 48 4c 4d 4e 4f 58 59 62 64 65 66 69"),
    "MXRN": bytes.fromhex("2b 2c 2e 2f 31 3d 45 58 59 6b cb cc cd ce cf f2"),
    "RNRN": bytes.fromhex(
        "2b 2e 31 3c 45 46 48 5e 5f 61 63 66 69 84 98 99 9a 9b 9c 9d 9e 9f c4 d2 d3 d4 d5 d7 d8 dc dd de df"
    ),
    "RNRN:split_head": bytes.fromhex(
        "2b 2e 31 3c 45 46 48 5e 5f 61 63 66 69 84 98 99 9a 9b 9c 9d 9e 9f bc c4 d2 d3 d4 d5 d7 d8 dc dd de df"
    ),
    "V9RM": bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5d 64 66 69"),
    "V9RM:split_head": bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5d 64 66 69 bc"),
    "HNRN": bytes.fromhex("3c 45 46 66 69 bc bd"),
    "D1RM": bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 4c 4e 5e 66 69"),
    "D9RM": bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 4c 4e 5e 66 69"),
    "QGRN": bytes.fromhex("2b 2e 31 3c 45 46 66 69"),
    "H6RM": bytes.fromhex("2b 2c"),
    "N6RN": bytes.fromhex("2b 2e 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69"),
    "T5RN": bytes.fromhex("22 2b 2c 2d 2e 2f 30 31 45 4c 4d 5e 66"),
}
_ALARM_ACTIONS = {
    "ADRM": bytes.fromhex("58 45 46 59 4c 4e"),
    "MXRN": bytes.fromhex("f2 45 58 3d 59 31 6b 2e 2f"),
    "HNRN": bytes.fromhex("45 46"),
    "N6RN": bytes.fromhex("46 45 58 2e"),
    "QGRN": bytes.fromhex("45 46 2e"),
}
_REPEAT = {"MXRN", "HNRN", "N6RN"}
_COUNTDOWN = {"ADRM", "QGRN"}
_DESKS = {"FWRM", "WFRM"}
_EIGHT_COLOR = {"RNRN", "RNRN:split_head", "V9RM:split_head"}


class RMControl2141:
    loss_deadline_ms = 200
    loss_write_count = 1

    def __init__(self, product: str, writer: str, notifier: str, nordic: bool, side: int) -> None:
        self.product = product
        self.writer = writer
        self.notifier = notifier
        self.nordic = nordic
        self.side = side
        self.subscribed = False
        self.probes: list[tuple[bytes, bytes]] = []
        self.last_ms: int | None = None
        self.motion: int | None = None
        self.angle = 300
        self.epoch: tuple[int, int] | None = None
        self.low: int | None = None
        self.alarms: dict[int, bytes] = (
            {5: bytes.fromhex("0501061e7ffea0b1")} if product == "MXRN" else {}
        )
        self.silent_alarm_query = False
        self.menu_step = 0
        self.desk_height = 830
        self.desk_inch = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.last_ms = self.motion = self.low = None
            self.epoch = None
            self.menu_step = 0
        elif action == "subscribe" and not self.subscribed and uuid == self.notifier:
            self.subscribed = True
            self.probes = [(b"\x00" if self.nordic else bytes.fromhex("6e02010071"), b"")]
            if self.product in _DESKS:
                self.probes.append(
                    (bytes.fromhex("6e94000002"), bytes.fromhex("6e94000000000006320c460300073ed4"))
                )
        elif action == "before":
            if self.motion is not None or self.low is not None or self.epoch or self.probes:
                raise ValueError("RMControl gesture, record pair or setup left unfinished")
        elif action == "write" and uuid == self.writer and self.subscribed:
            if self.last_ms is not None and now_ms - self.last_ms < 100:
                raise ValueError("RMControl writes must start at least 100 ms apart")
            self._write(data, now_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("RMControl used the wrong GATT role")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.probes:
            expected, reply = self.probes.pop(0)
            if data != expected:
                raise ValueError("Wrong RMControl startup frame")
            if reply:
                notify(self.notifier, reply)
        elif self.product in _DESKS:
            self._desk(data, notify)
        elif self.menu_step < 2 and data == (
            b"\x01"
            if self.nordic
            else _checked((_CLOCK, _LIGHT)[self.menu_step] + bytes((self.side,)))
        ):
            if self.menu_step == 1 or self.product in _ALARM_ACTIONS:
                notify(self.notifier, bytes.fromhex(("6e09010078", "6e0e00037f")[self.menu_step]))
            if self.menu_step == 1 and self.product.startswith("RNRN"):
                notify(self.notifier, bytes.fromhex("6e09200901020201a6"))
            self.menu_step += 1
        elif (
            data == (b"\x75" if self.nordic else bytes.fromhex("6e017500e4"))
            and self.product not in _EIGHT_COLOR
        ):
            return
        elif self.nordic and len(data) == 1:
            self._key(data[0], now_ms, notify)
        elif (
            len(data) == 5 and data[1] == 1 and data[3] == self.side and _checked(data[:-1]) == data
        ):
            self._key(data[2], now_ms, notify)
        elif self.motion is not None:
            raise ValueError("Expected RMControl STOP")
        elif data.startswith(bytes.fromhex("6e0cff")) and len(data) == 10:
            if data[5:7] != b"\x6e\x0d":
                raise ValueError("Unexpected RMControl RGB pair")
            if data != _checked(data[:4]) + _checked(data[5:9]):
                raise ValueError("Bad RMControl RGB checksum")
            notify(self.notifier, _checked(bytes.fromhex("6e0b2004010300") + data[3:4] + data[7:9]))
        elif len(data) >= 5 and data[0] == 0x6E and _checked(data[:-1]) == data:
            self._record(data, notify)
        else:
            raise ValueError("Invalid RMControl checksum or command")

    def _key(self, key: int, now_ms: int, notify: Notify) -> None:
        old = self.motion
        if old is not None and key not in (0x6E, old):
            raise ValueError("Changed movement without STOP")
        timer = self.product in {"D1RM", "D9RM"} and key in (
            0x5F,
            0x63,
            0x61,
            0x8B if self.product == "D9RM" else 0x5E,
        )
        if not timer and key not in _HELD[self.product] + _TAPS[self.product] + b"\x6e":
            raise ValueError(f"Unknown {self.product} key {key:02x}")
        if old in (0x24, 0x25) or key in (0x24, 0x25):
            if old is not None:
                assert self.last_ms is not None
                self.angle += (1 if old == 0x24 else -1) * ((now_ms - self.last_ms) // 100)
            packet = bytes.fromhex("6e0d2001030301") + self.angle.to_bytes(2) + b"\x02\x01\xf4"
            notify(self.notifier, _checked(packet))
        if key == 0x84:
            notify(self.notifier, bytes.fromhex("6e23018416"))
        self.motion = key if key in _HELD[self.product] else None

    def _desk(self, data: bytes, notify: Notify) -> None:
        stop = b"\x6e" if self.nordic else bytes.fromhex("6e016e00dd")
        if data == stop:
            self.motion = None
            return
        if len(data) != 5 or _checked(data[:-1]) != data:
            raise ValueError("Invalid desk envelope")
        header, first, second = data[1:-1]
        if header == 1 and first == 0 and second in (1, 2):
            self.motion = second
            self.desk_height += 1 if second == 1 else -1
        elif (header, first, second) == (0x95, 0, 0):
            self.motion = 0x95
            self.desk_height = 650
        elif header == 1 and first == 0 and second in (4, 8, 16):
            self.desk_height = {4: 830, 8: 950, 16: 1100}[second]
        elif header == 0x88:
            self.desk_height = 100 * first + second
        elif header == 0x91 and first == 0 and second in (0, 1):
            self.desk_inch = bool(second)
        elif (header, first, second) != (0x94, 0, 0):
            raise ValueError("Unknown desk command")
        height = round(self.desk_height / 2.54) if self.desk_inch else self.desk_height
        notify(
            self.notifier, _checked(bytes((0x6E, 0x90, 0, self.desk_inch, *divmod(height, 100))))
        )

    def _record(self, data: bytes, notify: Notify) -> None:
        if self.epoch is not None:
            if not data.startswith(_CALENDAR) or len(data) != 13:
                raise ValueError("Expected local calendar")
            unix, zone = self.epoch
            offset = datetime(1970 + data[6], *data[7:12], tzinfo=UTC).timestamp() - unix
            expected = int(offset / 3600) & 0xFF
            if offset % 60 or zone != expected:
                raise ValueError("Local calendar and zone disagree")
            self.epoch = None
        elif self.low is not None:
            if len(data) != 5 or data[1] != 6:
                raise ValueError("Expected countdown high byte")
            minutes = self.low + (data[2] << 8)
            self.low = None
            if data[3] not in (_ALARM_ACTIONS[self.product] if minutes else b"\x00"):
                raise ValueError("Unknown countdown action")
            notify(self.notifier, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif self.product in _ALARM_ACTIONS and len(data) == 12 and data.startswith(_UNIX):
            self.epoch = int.from_bytes(data[6:10]), data[10]
        elif self.product in _COUNTDOWN and len(data) == 5 and data[1] == 5 and data[3] == 0:
            self.low = data[2]
        elif self.product in _REPEAT and data[1:3] == bytes((len(data), 0x20)) and data[3] == 5:
            self._repeat(data, notify)
        elif self.product == "HNRN" and data[2:4] == b"\x20\x06":
            self._snore(data, notify)
        elif data[1] == 0x0B and len(data) == 5:
            times = (
                {1800, 3600, 14400, 28800} if self.product.startswith("RNRN") else {300, 600, 900}
            )
            if int.from_bytes(data[2:4]) not in times | {65535}:
                raise ValueError("Unknown light timeout")
            notify(self.notifier, _checked(bytes.fromhex("6e0a2004020200") + data[2:4]))
        else:
            raise ValueError(f"Unexpected {self.product} frame {data.hex()}")

    def _repeat(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("6e0820050100009c"):
            if not self.alarms:
                self.silent_alarm_query = True
            for fields in self.alarms.values():
                prefix = bytes((0x6E, len(fields) + 7, 0x20, 5, 1, 2))
                notify(self.notifier, _checked(prefix + fields))
        elif data[4:6] == b"\x02\x01" and len(data) == 8 and 1 <= data[6] <= 7:
            self.alarms.pop(data[6], None)
        elif data[4:6] == b"\x01\x01" and len(data) == 13:
            slot, flag, hour, minute, command, mask = data[6:-1]
            if not (
                1 <= slot <= 7
                and flag in (0, 1)
                and hour < 24
                and minute < 60
                and (command in _ALARM_ACTIONS[self.product] if flag == 0 else command == 0)
            ):
                raise ValueError("Bad repeat alarm fields")
            self.alarms[slot] = data[6:-1]
        else:
            raise ValueError("Unknown repeat alarm command")

    def _snore(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("6e0820060300009f"):
            payload = bytes.fromhex("6e09200603020000")
        elif data[4:6] == b"\x01\x00":
            payload = bytes.fromhex("6e09200601020001")
        elif data[4:6] == b"\x05\x00":
            payload = bytes.fromhex("6e0a20060502000103")
        elif data[4:6] == b"\x01\x01":
            payload = bytes.fromhex("6e092006010200") + data[7:8]
        elif data[4:6] == b"\x05\x01":
            payload = bytes.fromhex("6e0a2006050200") + data[6:7] + data[8:9]
        else:
            raise ValueError("Unknown anti-snore command")
        notify(self.notifier, _checked(payload))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.product in _REPEAT
            and self.silent_alarm_query
            and name == "rmcontrol_query_alarms"
            and error == "ServiceValidationError"
            and detail == "The bed did not return a readable repeat alarm list. Read it again before changing an alarm."
        ):
            return "The simulated receiver sent no rows, leaving the list unknown"
        if not declared and (error, detail) == (
            "ValueError",
            "Action is absent or ambiguous for this RMControl product",
        ):
            return f"The {self.product} controls do not contain this probe"
        if (
            not declared
            and name.startswith("memory_")
            and (error, detail)
            in {
                ("ValueError", "This bed has no such memory position"),
                ("ValueError", "This memory position cannot be saved"),
            }
        ):
            return f"The {self.product} controls do not contain this memory position"
        if self.product == "MXRN" and name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The link was removed after one movement write, before the next refresh"
        if (
            name == "rmcontrol_sync_alarm_time"
            and error == "ValueError"
            and (detail == "Alarm time synchronization requires an aware datetime")
        ):
            return "Use the local clock with its timezone offset"
        if error == "unsupported":
            if self.product in _COUNTDOWN and name in {
                "rmcontrol_query_alarms",
                "rmcontrol_delete_alarm_1",
            }:
                return "ADRM uses countdown alarms"
            if self.product in _REPEAT and name == "rmcontrol_alarm_30":
                return "This product uses repeat alarms"
        if name == "rmcontrol_alarm_30" and detail == "An active alarm requires an action":
            return "A nonzero countdown requires a wake action"
        return None


def build(route: Route, product: str) -> Recipe | None:
    if product not in _HELD and product not in _DESKS:
        return None
    writer = notifier = None
    nordic = False
    for service, chars in route.layout.get("services", {}).items():
        if service not in _TX:
            continue
        nordic = service == _N1
        for char in chars:
            roles = gatt_properties(route.layout, char)
            if writer is None and char == _TX[service] and "write" in roles:
                writer = char
            if notifier is None and "notify" in roles:
                notifier = route.notification_target(service, char)
    if writer is None or notifier is None:
        return None
    bed = RMControl2141(
        product, writer, notifier, nordic, _SIDES[route.entry_data.get("rmcontrol_side", "left")]
    )
    extra = {}
    if product in _DESKS:
        extra["desk:unit"] = set_value("select", "desk_height_unit", "inch")
        extra["desk:height"] = set_value("number", "desk_target_height", 95.5)
    if product in _EIGHT_COLOR:
        extra["light:azure"] = set_value("select", "rmcontrol_light_color", "azure")
    if product.startswith("RNRN"):
        extra["speaker:pause"] = {
            "entity": "media_player",
            "key": "rmcontrol_speaker",
            "action": "pause",
        }
    if product in {"D1RM", "D9RM"}:
        extra["massage:timer_off"] = method("set_massage_timer", 0)
    if product == "HNRN":
        extra["anti_snore:query"] = method("rmcontrol_query_anti_snore")
        extra["anti_snore:duration"] = set_value("select", "rmcontrol_anti_snore_time", "5")
        extra["alarm:repeat"] = _alarm(
            True,
            slot=2,
            hour=6,
            minute=30,
            weekdays=[0, 2, 4],
            wake_action="anti_snore",
        )
    if product == "N6RN":
        extra["alarm:once_repeat"] = _alarm(
            True, slot=1, hour=6, minute=30, wake_action="anti_snore"
        )
        extra["alarm:allocate"] = _alarm(
            True,
            hour=7,
            minute=45,
            wake_action="anti_snore",
            slot_provided=False,
            confirm_slot_overwrite=True,
        )
    if product == "T5RN":
        extra.update(
            {
                f"timed:head:{duration}": timed_move("head", True, duration)
                for duration in (100, 200)
            }
        )
    if product == "ADRM":
        extra["alarm:once"] = _alarm(True, hour=11, minute=37, wake_action="lounge")
        extra["alarm:cancel"] = _alarm(False)
    if product == "QGRN":
        extra["alarm:once"] = _alarm(True, hour=11, minute=37, wake_action="memory_1")
        extra["alarm:cancel"] = _alarm(False)
    if product == "MXRN":
        extra["alarm:repeat"] = _alarm(
            True, slot=3, hour=7, minute=35, weekdays=[0, 6], wake_action="lounge"
        )
        extra["alarm:readback"] = method("rmcontrol_query_alarms")
        extra["alarm:toggle_extended"] = method("change_alarm_list_record", 5, None, True)
        extra["alarm:delete_row"] = method("change_alarm_list_record", 5, None, None)
        extra["fault:link_loss"] = {**method("move_head_up"), "before": {"wait_ms": 100}}
        extra["alarm:delete"] = _alarm(False, slot=3)
    return Recipe(
        bed,
        renew=(1200, 800),
        lease_control="desk_up" if product in _DESKS else None,
        extra=extra,
        loss_after_ms=160 if product == "MXRN" else None,
        observe_after={"alarm:readback": ("last_received_alarm_records",)}
        if product == "MXRN"
        else {},
    )
