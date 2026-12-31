"""Synthetic YZM targets and reply timing. ECBed and OKIN give no simulated readings."""

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("mindcloud", "cisleep", "yunzhimian", "ldfy")
WRITE = "00003001-0606-0505-0404-030302020101"
NOTIFY = "00003002-0606-0505-0404-030302020101"


class Receiver:
    def __init__(self, profile: str) -> None:
        self.profile = profile
        self.cisleep = profile == "cisleep"
        self.subscribed = False
        self.levels = (3, 6, 9, 12)
        self.target = self.levels
        self.firmness = (10, 20, 30, 40)
        self.mode = 0
        self.heat = 0
        self.snore_level = 3 if profile in ("ldfy", "yunzhimian") else 0
        self.wake_level = self.snore_level
        self.wake = (6, 42, 65)
        self.air = (6, 5, 10)

    def lift_status(self) -> bytes:
        lh, lf, rh, rf = self.levels
        return bytes((
            0xBB, 0x14, 0x31, 5, lh, rh, lf, rf, self.mode,
            *self.air, 0, 0, *self.wake, 0, 0,
        ))

    def firmness_status(self, notify: Notify) -> None:
        left, right, waist_left, waist_right = self.firmness
        notify(NOTIFY, bytes((
            0xBB, 0x12, 0x31, 1, self.heat, left, right, 0, 0, left, right, 0, 0, 0, 0, 0, 0,
        )))
        notify(NOTIFY, bytes((
            0xBB, 0x0D, 0x31, 6, waist_left, waist_right, 0, 0, waist_left, waist_right, self.snore_level, self.wake_level,
        )))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == NOTIFY:
            self.subscribed = True
            notify(NOTIFY, self.lift_status())
            self.firmness_status(notify)
        elif action == "before":
            if self.subscribed:
                self.levels = self.target
                notify(NOTIFY, self.lift_status())
        elif action == "write" and uuid == WRITE and self.subscribed:
            self.write(data, notify)
        elif action in ("unsubscribe", "disconnect"):
            self.subscribed = False
        else:
            raise ValueError(f"unexpected P1 operation: {action} {uuid}")
        return b""

    def write(self, data: bytes, notify: Notify) -> None:
        if self.profile == "mindcloud":
            if data[-2:] != bytes.fromhex("1412"):
                raise ValueError("unexpected MindCloud limit suffix")
            data = data[:-2]
        match data[:3].hex():
            case "aa0ac7":
                tail = data[7:]
                allowed = {
                    "mindcloud": ("", "1414"), "cisleep": ("1412",),
                    "ldfy": ("1414",), "yunzhimian": ("1412", "1414"),
                }
                if len(data) < 7 or max(data[3:7]) > 20 or tail.hex() not in allowed[self.profile]:
                    raise ValueError("invalid P1 lift target")
                self.target = tuple(data[3:7])
                # A synthetic step toward the target makes a mid-hold report distinct.
                self.levels = tuple(
                    current + (wanted > current) - (wanted < current)
                    for current, wanted in zip(self.levels, self.target, strict=True)
                )
                notify(NOTIFY, self.lift_status())
            case "aa08c5" if len(data) == 7:
                self.firmness = tuple(data[3:])
                self.firmness_status(notify)
            case "aa05c4" if len(data) == 4 and data[3] <= 5:
                self.heat = data[3]
                self.firmness_status(notify)
            case "aa0ad8" if len(data) == 10 and data[3] in (0, 1, 4, 8, 9):
                self.mode = data[3]
                notify(NOTIFY, self.lift_status())
            case "aa08d1" if len(data) == 8:
                if self.profile == "ldfy" and data[6] in (3, 5, 7) and not data[7]:
                    self.wake_level = data[6]
                    self.firmness_status(notify)
                elif data[6:] != bytes((20 if self.cisleep else 3, 0)):
                    raise ValueError("unexpected wake schedule trailer")
                self.wake = tuple(data[3:6])
                notify(NOTIFY, self.lift_status())
            case "aa07c8" if not self.cisleep and len(data) == 8:
                self.air = tuple(data[3:6])
                notify(NOTIFY, self.lift_status())
            case "07064f" if self.profile == "ldfy" and data[3:] == bytes.fromhex("01010101"):
                self.target = self.levels
            case "aa08d3" if self.profile == "ldfy" and data[3] in (3, 5, 7) and data[4:] == bytes(6):
                self.snore_level = data[3]
                self.firmness_status(notify)
            case "0b0a58" | "0b0a1e" if self.profile == "yunzhimian" and len(data) == 11:
                return
            case "070617" if data[3:].hex() in ("00001400", "00000014", "00000a00", "0000000a"):
                return
            case _:
                raise ValueError(f"unexpected P1 frame: {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name.startswith("set_alarm") and "at least one weekday" in detail:
            return "A zero mask disables the schedule. These receivers do not provide a one-shot alarm."
        if name.startswith(("button:yzm_memory", "controller_button:yzm_memory")) and "before recalling" in detail:
            return "Recall needs an explicitly saved position for this layout and side."
        if name.startswith(("button:yzm_save_memory", "controller_button:yzm_save_memory")) and "confirm" in detail.lower():
            return "Saving local memory requires explicit confirmation."
        if (
            error == "ServiceValidationError" and "current bed mode" in detail
            and name.startswith(("switch:yzm_", "controller_switch:yzm_"))
        ):
            return "The settings table has no frame for this combination of modes."
        if error == "ServiceValidationError" and "Child mode" in detail:
            return "Reported Child mode blocks lift actions."
        return None


def build(route: Route) -> Recipe:
    if route.bed_type in ("yunzhimian", "ldfy"):
        return direct(route)
    cisleep = route.bed_type == "cisleep"
    alarm = {
        "enabled": True, "hour": 6, "minute": 42, "weekdays": [0, 2, 4, 6],
        "reference_time": "local_start", "record_identity": None,
    }
    calls = {
        "schedule:wake": method("configure_alarm", {"alarm": alarm}),
        "schedule:disable": method("configure_alarm", {"alarm": {**alarm, "enabled": False}}),
        "scoped:flat": method("scoped_lift", "flat", "left"),
        "scoped:raise": method("scoped_lift", "raise", "right_head", 3),
        "scoped:tv": method("scoped_lift", "tv", "left"),
        "scoped:read": method("scoped_lift", "reading", "right"),
        "scoped:firmness": method("scoped_firmness", "set", "right_waist", 63.9),
        "fitting:left": method("fitting", False, 55, 1),
    }
    if not cisleep:
        calls |= {
            "schedule:air_fill": method("schedule", 6, 5, (1, 3), air_fill=True),
            "schedule:air_fill_off": method("schedule", 23, 45, (), air_fill=True),
            "memory:save_recall": steps(
                method("graphical_preset", "save_memory", right=False), press("yzm_memory")
            ),
        }
    else:
        calls |= {
            "scoped:set_lift": method("scoped_lift", "set", "right_foot", 17.5),
            "scoped:lower": method("scoped_lift", "lower", "foot", 3),
            "scoped:sleep": method("scoped_lift", "sleep", "all"),
            "scoped:get_up": method("scoped_lift", "get_up", "all"),
            "scoped:relax": method("scoped_lift", "relax", "all"),
            "scoped:increase_firmness": method("scoped_firmness", "increase", "head_foot", 3),
            "scoped:decrease_firmness": method("scoped_firmness", "decrease", "right_waist", 10),
        }
    if not cisleep and route.variant == "split":
        calls["split:shared_foot_and_scoped_right_foot"] = steps(
            set_value("number", "yzm_lift_1", 17),
            method("scoped_lift", "set", "right_foot", 12),
        )
    return Recipe(
        Receiver(route.bed_type), connect=("async_on_connect",), extra=calls,
        blocked_hold=cisleep,
        omit_undeclared_prefixes=(
            "lumbar_", "neck_", "pillow_", "tilt_", "hip_", "bed_height_",
            "preset_zero_g", "preset_anti_snore", "preset_tv", "memory_", "lights_", "massage_",
            *(("head_", "back_", "legs_", "feet_") if cisleep else ()),
        ),
        lease_control=None if cisleep else "head_up",
        lease_setup=None if cisleep else method("preset_flat"),
        renew=None if cisleep else (300, 200), stop_ms=None if cisleep else 250,
    )


ECBED_WRITE = "6e403602-b5a3-f393-e0a9-e50e24dcca9e"
ECBED_NOTIFY = "6e403603-b5a3-f393-e0a9-e50e24dcca9e"
OKIN_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
OKIN_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"


class Alternate:
    """Validate the receiver-specific write, prefix sequence and stop interval."""

    def __init__(self, indexed: bool) -> None:
        self.indexed = indexed
        self.tx, self.rx = (ECBED_WRITE, ECBED_NOTIFY) if indexed else (OKIN_WRITE, OKIN_NOTIFY)
        self.subscribed = False
        self.index = 1
        self.stopped: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx:
            self.subscribed = True
        elif action == "before":
            pass
        elif action in ("unsubscribe", "disconnect"):
            self.subscribed = False
            self.index = 1
            self.stopped = None
        elif action == "write" and self.subscribed and uuid == self.tx:
            self.write(data, now_ms)
        else:
            raise ValueError(f"unexpected alternate operation: {action} {uuid}")
        return b""

    def write(self, data: bytes, now_ms: int) -> None:
        if self.indexed:
            prefix = self.index.to_bytes(2 if self.index == 256 else 1, "big")
            if not data.startswith(prefix):
                raise ValueError("unexpected ECBed index")
            self.index = self.index + 1 if self.index < 256 else 1
            data = data[len(prefix):]
            if data.hex() == "01010000000000":
                self.stopped = now_ms
                return
            if self.stopped is None or now_ms - self.stopped < 100:
                raise ValueError("missing ECBed stop interval")
            self.stopped = None
            if len(data) == 7:
                if data[:3].hex() == "070617" and max(data[3:]) <= 100:
                    return
                if data[:3].hex() in ("010301", "010701", "010b01") and not any(data[5:]):
                    if int.from_bytes(data[3:5], "little") in range(0, 1101, 55):
                        return
                if data.hex() == "01110100000000":
                    return
                if data[0] == 1 and data[2:] == bytes.fromhex("0300000000") and (
                    data[1] in (1, 2) or 32 <= data[1] <= 53 and data[1] % 8 < 6
                ):
                    return
        elif data.hex() == "07064f01010101" or (
            len(data) == 11 and data[:3].hex() == "0b0a1e" and data[3:7] == data[7:]
        ):
            return
        if len(data) == 9 and data[:3].hex() == "090818" and data[7:].hex() == "1414" and max(data[3:7]) <= 20:
            return
        raise ValueError(f"unexpected alternate order: {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def direct(route: Route) -> Recipe:
    properties = route.layout["properties"]
    indexed = ECBED_WRITE in properties
    okin = OKIN_WRITE in properties
    yun = route.bed_type == "yunzhimian"
    calls = {}
    if not okin:
        reference = (3, 6, 9, 12) if indexed else None
        firmness = (25, 35, 45, 55) if indexed else None
        calls.update({
            "scoped:raise": method("scoped_lift", "raise", "right_head", 1, reference),
            "scoped:firmness": method("scoped_firmness", "increase", "right_waist", 5, firmness),
            "scoped:relax": method("scoped_lift", "relax", "left"),
            "scoped:tv": method("scoped_lift", "tv", "all"),
        })
    if yun:
        calls.update({
            "schedule:air_fill": method("schedule", 22, 30, (0, 2, 6), air_fill=True),
            "schedule:air_fill_off": method("schedule", 22, 30, (), air_fill=True),
            "schedule:left": method("mode_time", False, 22, 5, 6, 15),
            "schedule:right": method("mode_time", True, 22, 5, 6, 15),
            "snore:split": method("snore_settings", (3, 8, 180), (7, 8, 3600)),
        })
    if okin or yun:
        calls["snore:both"] = method("snore_settings", (3, 8, 180), None)
    if okin:
        # A full target restores the layout after the interrupted movement.
        calls["memory:after_stop"] = method("preset_memory", 1)
    if not yun and not indexed:
        calls["memory:save_recall"] = steps(method("program_memory", 2), method("preset_memory", 2))
        if not okin:
            alarm = {
                "enabled": True, "hour": 6, "minute": 30, "weekdays": [0, 6],
                "reference_time": "local_start", "record_identity": None, "wake_action": "wake_high",
            }
            calls["schedule:wake"] = method("configure_alarm", {"alarm": alarm})
            calls["schedule:disable"] = method("configure_alarm", {"alarm": {**alarm, "enabled": False}})
    return Recipe(
        Alternate(indexed) if indexed or okin else Receiver(route.bed_type),
        connect=("async_on_connect",), extra=calls,
        first_command="memory_program_1" if not yun and not indexed else None,
        finite=FiniteProbe(set_value("number", "yzm_lift_0", 10), 75 if indexed else 5, 50 if indexed else 3, cancel_only=yun),
        omit_undeclared_prefixes=(
            "head_", "back_", "legs_", "feet_", "lumbar_", "neck_", "pillow_", "tilt_",
            "hip_", "bed_height_", "preset_zero_g", "preset_anti_snore", "preset_tv",
            "memory_", "lights_", "massage_",
        ),
    )
