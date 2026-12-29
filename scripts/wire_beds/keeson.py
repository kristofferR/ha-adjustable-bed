"""Reference receivers for the Keeson capture shard.

App evidence comes from these frozen reports and their corrections:

- Aging in Place 1.1.0, Askona 5.4.3, Axis 1.0.0, BetterLiving2 1.3.0,
  ComfortBaseForBluetooth 1.1.2, Dunlopillo 1.7, Dynasty Base A 1.0.
- Enso Remote 2.3, Ergo Wellness 1.0.0, ErgoGuest 2.1.1, ErgoSportive 2.5.5,
  Gardaflex 1.0.7, Hugel 1.4.0, Okin Comfortbed II N 2.0.2.
- JD Jingzao 3.0.6, JunaSleep 1.0.3, Adjustable Lite 1.0.2,
  Member's Mark Base Remote 1.0.9 (MMKDT remote), ComfortFurniture 2.3,
  Heal Every Night 1.0, OKIN-Seating 1.0.1, Restonic BT 1.2.0, SIALIY 1.0,
  Simon Li 1.0.1.
- King Koil Bed 1.0, KONFURT 1.0, LUFFABENZPRO3 1.0, Movita AI-1000 1.1.0,
  Ormatek TechnoSmart 1.2.0, PowersBedding 1.1.0, Sherwood Bedding 1.0,
  Sleep Assist Pro 1.2.0, Smartrest 1.1.3, Soflier 1.2.3, SomosBeds 1.0.0,
  Symphony Sleep 1.1.0, Tempur China 2.0.3, Titan by Enso 2.0, Yamada 1.0.1.
- 芝华仕 (CHEERS Bluetooth Bed Remote) 1.0 has its own ``_cheers_remote``.

The generic Base, Ergomotion, JSON/A00A, KSBT, OKIN FFE, Sino, Purple and
Sleep Harmony routes use their sections of docs/beds/keeson.md. The Hugel
guide supplies bed packets alongside the partial report's Android transport.

Starting positions, position step size, identities, initial settings and
the mid-press link loss are synthetic. A parser vector describes an input
format. It does not establish a hardware acknowledgment or a new
request/reply exchange.
"""

from __future__ import annotations

import json

from scripts.wire_calls import cover, method, press, set_value, steps, stop

from . import (
    FiniteProbe,
    Notify,
    Recipe,
    Route,
    _cheers_remote,
    _keeson_purple_smart_base,
    _members_mark,
    _sleep_assist_pro,
)
from ._keeson_coway import CowayBed
from ._keeson_frames import (
    KEESON_VARIANTS,
    MANUFACTURER,
    SOFTWARE,
    channel,
    checked,
    extra_frame,
    json_command,
    key_word,
)
from ._keeson_rejections import KONFURT_ABSENT, rejection
from ._keeson_status import (
    AlarmStatus,
    AskonaStatus,
    ComfortStatus,
    PurpleMotionLight,
    manufacturer,
)

BED_TYPES = (
    "agingplace",
    "askona",
    "axis",
    "betterliving2",
    "comfortbase",
    "dunlopillo",
    "dynasty_base_a",
    "enso",
    "ergo_wellness",
    "ergoguest",
    "ergosportive",
    "gardaflex",
    "hugel",
    "jalon",
    "jd_jingzao",
    "junasleep",
    "keeson",
    "members_mark",
    "kingkoil",
    "konfurt",
    "luffabenzpro3",
    "okin_coway",
    "movita",
    "ormatek",
    "powersbedding",
    "sherwood",
    "sleep_assist_pro",
    "smartrest",
    "soflier",
    "somos",
    "symphony_sleep",
    "tempur_china",
    "titan_enso",
    "yamada",
)

_ALARM_WAKE = {
    "betterliving2": "memory_1",
    "comfortbase": "memory_1",
    "dynasty_base_a": "memory_1",
    "jalon": "memory_1",
    "luffabenzpro3": "none",
    "ormatek": "memory_1",
    "sleep_assist_pro": "zero_g",
    "tempur_china": "zero_g",
    "yamada": "zero_g",
}
_WEEKDAYS = {
    "betterliving2",
    "dynasty_base_a",
    "jalon",
    "luffabenzpro3",
    "sleep_assist_pro",
    "tempur_china",
    "yamada",
}


def _alarm(wake: str, repeating: bool) -> dict:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": 7,
                "minute": 30,
                "weekdays": [0, 1, 2, 3, 4] if repeating else [],
                "wake_action": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


class Keeson:
    # Simon Li P1. Lose the link after two presses, before the next tick
    # and the 10 ms release delay. The harness adds 7 ms per delivered write.
    loss_write_count = 2
    loss_deadline_ms = 224

    def __init__(self, route: Route) -> None:
        self.route = route
        self.wire = channel(route)
        self.kind = (route.variant or "json") if route.bed_type == "keeson" else route.bed_type
        self.askona = AskonaStatus(route.variant or "633") if self.kind == "askona" else None
        self.comfort = ComfortStatus()
        self.alarm = AlarmStatus()
        if self.kind == "yamada" and self.wire.product == "p1":
            self.alarm.table = bytes.fromhex("00000000082dff0f")
        self.purple = PurpleMotionLight()
        self.position = [36, 24]
        self.clock_prefix: bytes | None = None
        self.legacy_alarms: dict[int, bytes] = {}
        self.sleep_settings = (
            _sleep_assist_pro.P3SleepSettings(
                bool(route.receiver_options.get("sleep_configuration")),
                preset_firmware_transition=bool(route.receiver_options.get("preset_firmware_transition")),
            )
            if self.kind == "sleep_assist_pro" else None
        )
        self.lost_moving = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "read":
            if self.kind == "powersbedding" and uuid == MANUFACTURER:
                return manufacturer(self.route)
            if self.askona is not None and uuid == SOFTWARE:
                return b""  # Optional software identity is absent on this receiver.
            if self.kind == "dynasty_base_a" and uuid == self.wire.rx and self.wire.product == "p2":
                return bytes(10) + bytes((self.comfort.timer if self.comfort.massage else 0xFF,))
            raise ValueError(f"unexpected {self.kind} read on {uuid}")
        if action == "subscribe":
            if uuid != self.wire.rx:
                raise ValueError(f"unexpected {self.kind} subscription to {uuid}")
            self._initial(notify)
        elif action == "before":
            self.comfort.last_key = None
            if self.sleep_settings is not None:
                self.sleep_settings.before(self.wire.rx, notify)
                if self.route.receiver_options.get("catalog_dimmer"):
                    self.sleep_settings.lamp = True
                    notify(self.wire.rx, self.sleep_settings.lamp_report())
        elif action == "disconnect" and self.kind == "simon_li":
            self.lost_moving = self.comfort.last_key == 4
        elif action == "write":
            if uuid != self.wire.tx:
                raise ValueError(f"unexpected {self.kind} write to {uuid}")
            self._write(data, now_ms, notify)
        return b""

    def _initial(self, notify: Notify) -> None:
        if self.sleep_settings is not None:
            self.sleep_settings.subscribe(self.wire.rx, notify)
            if self.route.receiver_options.get("catalog_dimmer"):
                self.sleep_settings.lamp = True
                notify(self.wire.rx, self.sleep_settings.lamp_report())
        elif self.askona is not None:
            notify(self.wire.rx, self.askona.frame())
        elif self.kind == "ergomotion":
            self._position_status(None, notify)
        elif self.kind == "ormatek":
            # An unsolicited timer report seeds the current session. The
            # Ormatek 1.2.0 report gives separate 15 and 24 parser formats.
            if self.wire.product == "okin15":
                notify(self.wire.rx, bytes.fromhex("edfe") + bytes(14))
            else:
                notify(self.wire.rx, bytes.fromhex("a50b") + bytes(7))
        elif self.kind in {
            "comfortbase",
            "dunlopillo",
            "dynasty_base_a",
            "enso",
            "ergoguest",
            "jalon",
            "junasleep",
            "kingkoil",
            "konfurt",
            "titan_enso",
        }:
            if self.kind == "jalon":
                self.comfort.timer = 1
                self.comfort.massage = True
            if frame := self.comfort.frame(self.kind, self.wire):
                notify(self.wire.rx, frame)

    def _position_status(self, key: int | None, notify: Notify) -> None:
        if key in (1, 2, 4, 8):
            axis = 0 if key in (1, 2) else 1
            step = 3 if key in (1, 4) else -3
            self.position[axis] = max(0, min(self.position[axis] + step, 100))
        if key in (None, 0, 1, 2, 4, 8):
            data = bytearray(16)
            data[0] = 0xED
            data[1:3], data[3:5] = (n.to_bytes(2, "little") for n in self.position)
            data[13] = 0x0F if not key else 1 if key in (1, 2) else 2
            data[14] = 1
            notify(self.wire.rx, bytes(data))

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.wire.carrier == "json":
            code, word = json_command(self.route, data)
            self._json_report(code, word, notify)
            return
        key = key_word(self.wire.carrier, data)
        if (
            key is not None
            and self.wire.carrier == "e6side"
            and data[7] != 0
            and not (self.kind == "movita" and data[7] in {0x20, 0x40, 0x80, 0xC0})
        ):
            raise ValueError(f"invalid {self.kind} selector {data[7]:02x}")
        if key is None:
            if self.sleep_settings is not None and self.sleep_settings.write(data, self.wire.rx, notify):
                return
            extra_frame(self.kind, self.wire, data)
            self._non_key(data, notify)
        elif self.sleep_settings is not None:
            self.sleep_settings.motion(key, self.wire.rx, notify)
            if self.route.receiver_options.get("catalog_dimmer"):
                if key == 0x20000:
                    self.sleep_settings.lamp = not self.sleep_settings.lamp
                if key in (0, 0x20000):
                    notify(self.wire.rx, self.sleep_settings.lamp_report())
        if self.askona is not None:
            self.askona.apply(data, key)
            notify(self.wire.rx, self.askona.frame())
        elif self.kind == "ergomotion":
            self._position_status(key, notify)
        elif key is not None and self.comfort.edge(key, now_ms):
            self._comfort_key(key, notify)

    def _comfort_key(self, key: int, notify: Notify) -> None:
        if self.kind == "dynasty_base_a" and self.wire.product == "p2":
            if key == 0x200000:
                self.comfort.massage = True
                self.comfort.timer = 1
            else:
                self.comfort.change(key)
        elif self.kind in {
            "axis",
            "adjustable_lite",
            "comfortbase",
            "dunlopillo",
            "dynasty_base_a",
            "enso",
            "ergoguest",
            "jalon",
            "junasleep",
            "kingkoil",
            "konfurt",
            "mmkdt",
            "symphony_sleep",
            "titan_enso",
        }:
            self.comfort.change(key)
            if self.kind == "jalon" and key == 0x100:
                self.comfort.timer = int(self.comfort.massage)
            if key in (0x100, 0x200, 0x20000, 0x02000000):
                if frame := self.comfort.frame(self.kind, self.wire):
                    notify(self.wire.rx, frame)

    def _non_key(self, data: bytes, notify: Notify) -> None:
        if self.kind == "sleep_assist_pro" and data.startswith(b"7308") and len(data) == 20:
            self.clock_prefix = data
        elif self.kind == "sleep_assist_pro" and len(data) == 2:
            prefix, self.clock_prefix = self.clock_prefix, None
            if prefix is None or not checked(bytes.fromhex((prefix + data).decode("ascii"))):
                raise ValueError("invalid Sleep Assist Pro clock continuation")
        elif self.kind == "purple":
            self.purple.write(data, notify, self.wire.rx)
        elif self.kind == "ergosportive" and data == b"79031602016A":
            # Guide's firmware fields. The initial versions are test identities
            # for the two hardware branches, as in the original capture.
            hardware221 = (
                self.route.variant == "hardware221" or self.route.receiver_options.get("hardware221")
            )
            version = bytes.fromhex(
                "8b00000221000001050209" if hardware221 else "8b00000216000001050200"
            )
            notify(self.wire.rx, version)
        elif self.kind == "sleep_assist_pro" and data.startswith(b"7B07"):
            decoded = bytes.fromhex(data.decode("ascii"))
            if len(decoded) != 10 or not 1 <= decoded[2] <= 6:
                raise ValueError("invalid legacy alarm slot")
            slot, hour, minute, _, wake, week, enabled = decoded[2:-1]
            if hour > 23 or minute > 59 or enabled not in (0, 1):
                raise ValueError("invalid legacy alarm time or enable flag")
            # Reports include the record in arrival order, with an undocumented
            # slot byte. Store the order internally without putting a slot ID on air.
            self.legacy_alarms[slot] = bytes((0x83, 0, 0, hour, minute, 0, wake, week, enabled, 0))
        elif self.kind == "sleep_assist_pro" and data == b"7102060680":
            # Six empty records in the legacy alarm-list response, including
            # the timed-flat record. No checked ACK for a write is implied.
            for slot in range(1, 7):
                notify(self.wire.rx, self.legacy_alarms.get(slot, b"\x83" + bytes(9)))
        elif self.kind in {"ergoguest", "sleep_assist_pro"} and data == b"79031602016A":
            notify(self.wire.rx, b"\x84\x00\x01" + bytes(15))
        elif data == b"\x00\xb0" or self.kind == "jalon" and data == bytes(4):
            if frame := self.comfort.frame(self.kind, self.wire):
                notify(self.wire.rx, frame)
        else:
            self.alarm.write(data)
            self.alarm.report(self.kind, self.wire, data, notify)

    def _json_report(self, code: int, word: int | None, notify: Notify) -> None:
        if self.kind not in {"agingplace", "ergo_wellness"}:
            return
        if code == 2 and word in {0x08020000, 0x10000000, 0x20000000}:
            # The app consumes countdown telemetry with its prefixed key.
            # This single sample is synthetic and does not represent an ACK.
            notify(
                self.wire.rx, json.dumps({"data": {"key": f"0x{word:08X}", "timer": 120}}).encode()
            )
        elif self.kind == "agingplace" and code == 4:
            if word is None:
                info = {"MAC": "AA:BB:CC:DD:EE:FF", "ver": 113, "bedmd": 0, "dspsen": 1}
                notify(self.wire.rx, json.dumps({"data": info}).encode())
            elif word == 0x00400000:
                notify(self.wire.rx, b'{"chkStatu":1,"headPlus":2,"footPlus":3}')
                notify(self.wire.rx, b'{"chkStatu":49152,"headPlus":4,"footPlus":3}')

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_moving
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "Simon Li lost the link while refreshing back up"
        if self.route.receiver_options.get("catalog_dimmer") and (
            reason := _sleep_assist_pro.lighting_probe_refusal(name, error, declared=declared)
        ):
            return reason
        if (
            self.route.receiver_options.get("preset_firmware_transition")
            and name == "hold_anti_snore"
            and error == "ServiceValidationError"
            and detail == "This control is unavailable for the selected Sleep Assist Pro bed."
        ):
            return "The P3 firmware report disables the preset after the initial key"
        properties = self.route.layout.get("properties", {})
        writer = properties.get(self.wire.tx, properties.get("*", ()))
        wwr_only = "write-without-response" in writer and "write" not in writer
        return rejection(
            self.kind,
            self.wire.product,
            name,
            error,
            detail,
            declared=declared,
            acknowledged_write_missing=wwr_only,
        )


def build(route: Route) -> Recipe | None:
    if route.bed_type == "keeson" and route.variant in _keeson_purple_smart_base.VARIANTS:
        return _keeson_purple_smart_base.recipe(route)
    if route.bed_type == "members_mark":
        return _members_mark.build(route)
    if route.bed_type == "keeson" and route.variant == "cheers_remote":
        return _cheers_remote.recipe(route)
    if route.bed_type == "sleep_assist_pro" and (carrier := route.receiver_options.get("carrier")):
        return _sleep_assist_pro.recipe(route, carrier)
    if route.bed_type not in BED_TYPES or (
        route.bed_type == "keeson" and (route.variant or "auto") not in KEESON_VARIANTS
    ):
        return None
    if route.bed_type == "okin_coway":
        return Recipe(
            CowayBed(), renew=(1200, 800), lease_control="back_up",
            extra={
                "alarm:weekly": _alarm("tv", True),
                "alarm:read_back": press("okin_coway_refresh_alarm"),
                "alarm:clear_days": press("okin_coway_clear_alarm_days"),
                "alarm:disable": method("configure_alarm", {"alarm": {
                    "enabled": False, "weekdays": [], "reference_time": "local_start", "record_identity": None,
                }}),
                **{f"alarm:{wake}": _alarm(wake, False) for wake in (
                    "none", "head_up", "foot_up", "zero_g", "memory_1", "memory_2",
                )},
                "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
            },
        )
    bed = Keeson(route)
    kind = route.bed_type
    extra = {}
    if kind in {"junasleep", "somos", "tempur_china", "titan_enso", "yamada"} or (
        kind == "keeson" and route.variant in {"base", "mmkdt"}
    ):
        extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    if wake := _ALARM_WAKE.get(kind):
        if kind == "ormatek" and route.entry_data.get("product_type") == "lite":
            wake = "zero_g"
        if kind != "jalon" or bed.wire.product != "13":
            extra["probe:enabled_alarm"] = _alarm(wake, kind in _WEEKDAYS)
        if kind == "sleep_assist_pro":
            extra["probe:read_enabled_alarm"] = press("sleep_assist_pro_refresh_info")
    elif kind == "symphony_sleep":
        extra["probe:enabled_alarm"] = method(
            "configure_clock_alarm",
            enabled=True,
            weekdays={"tuple": []},
            hour=6,
            minute=45,
            preset="memory_1",
        )
        if route.variant == "box1":
            extra["probe:read_enabled_alarm"] = press("symphony_query_alarm")
    elif bed.kind == "heal_every_night":
        extra["probe:massage_after_timer"] = steps(
            method("set_massage_timer", 10),
            *(
                method(name)
                for name in (
                    "massage_foot_down",
                    "massage_foot_up",
                    "massage_head_down",
                    "massage_head_up",
                    "massage_wave_next",
                    "massage_wave_previous",
                )
            ),
        )
    if bed.kind in {"askona", "axis", "adjustable_lite", "ergoguest", "junasleep", "konfurt"}:
        if bed.kind != "axis" or route.entry_data.get("product_type") in {"mancini", "rio_5"}:
            extra["probe:light_on_after_off"] = steps(method("lights_off"), method("lights_on"))
    if bed.kind == "konfurt":
        extra["probe:massage_on_after_off"] = steps(
            set_value("switch", "konfurt_massage", False),
            set_value("switch", "konfurt_massage", True),
        )
    finite, control = None, None
    if kind == "askona":
        if route.variant == "180x200":
            finite = FiniteProbe(method("set_motor_position", "back", 8), 15, 9)
        else:
            finite = FiniteProbe(method("preset_flat"), 5, 2, cancel_only=True)
    elif kind == "smartrest":
        control = "back_up"
    elif kind == "keeson" and bed.kind in {
        "json",
        "base",
        "ksbt04c",
        "ksbt_cr",
        "okin",
        "purple",
        "sino",
        "sleep_harmony",
    }:
        finite = FiniteProbe(cover("head", "open"), 90, 40)
    elif kind in {"jd_jingzao", "sleep_assist_pro", "titan_enso"} or bed.kind == "heal_every_night":
        control = "head_up"
    elif kind == "somos" and route.variant in {"b", "e"}:
        control = "head_up" if route.variant == "b" else "axis_1_up"
    # Keep the original negative rows visible. Their previous fixed input
    # published a report at these boundaries even when no action was offered.
    observe_after: dict[str, tuple[str, ...]] = {}
    if kind == "sleep_assist_pro":
        observe_after["probe:read_enabled_alarm"] = ("legacy_alarm_records",)
    elif kind == "axis" and bed.wire.product == "rio_6":
        observe_after = dict.fromkeys(("lights_on", "lights_off"), ("model",))
    elif kind == "konfurt":
        observe_after = dict.fromkeys(sorted(KONFURT_ABSENT), ("layout",))
    lose_link = bed.kind == "simon_li" and route.receiver_options.get("link_loss")
    if lose_link:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["fault:recovered"] = method("hold_control", "back_down", 300)
    if kind in {
        "axis", "ergo_wellness", "ergoguest", "ergosportive", "gardaflex", "hugel", "kingkoil",
        "sherwood", "sleep_assist_pro", "smartrest", "soflier",
        "comfortbase", "dunlopillo", "dynasty_base_a", "enso", "jalon", "jd_jingzao", "konfurt",
        "movita", "ormatek",
    }:
        extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    if kind == "sleep_assist_pro":
        extra["stop_after_zero_gravity"] = steps(method("preset_zero_g"), method("stop_all"))
        refresh = press("sleep_assist_pro_refresh_recording")
        if route.receiver_options.get("catalog_dimmer"):
            extra.update({
                "catalog:set_dimmer": method("set_light_level", 13),
                "catalog:p3_model_motion": method("apply_motion_setup", None, enable_recording=True),
            })
        if route.receiver_options.get("sleep_configuration"):
            extra.update({
                "sleep:stop_before_recording_write": stop(
                    method("set_sleep_recording", True), scheduled=True, after_s=0.15,
                ),
                "sleep:enable_recording": steps(method("set_sleep_recording", True), refresh),
                "sleep:disable_recording": steps(
                    method("set_sleep_recording", False, confirmed=True), refresh,
                ),
                "sleep:apply_gain": method("apply_sleep_gain", "1b", confirmed=True),
                "sleep:apply_bed_leave": method(
                    "apply_bed_leave", "1122334455667788", "8899aabbccddeeff", confirmed=True,
                ),
            })
        elif bed.sleep_settings is not None and not route.receiver_options.get("catalog_dimmer"):
            extra.update({
                "sleep:off_with_first_configuration": method("set_sleep_recording", False, confirmed=True),
                "sleep:refresh_after_followup": {**refresh, "before": {"wait_ms": 10500}},
                "sleep:keep_matching_zero_gain": method("apply_sleep_gain", "00", confirmed=True),
            })
    if kind == "ergosportive":
        extra["stop_after_little_swallow"] = steps(method("run_sequence", "little_swallow"), method("stop_all"))
    if kind == "ergoguest":
        extra["stop:during_flat"] = {
            **stop(method("preset_flat"), scheduled=True, after_s=0.1), "expect": "write",
        }
    if kind == "symphony_sleep" or kind == "keeson" and route.variant in {
        "adjustable_lite", "ergomotion_sync_mancini", "ergomotion_sync_rio_6",
        "purple", "restonic_a", "restonic_b", "sleep_harmony",
    }:
        extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    if kind == "jd_jingzao":
        extra["stop:running_stretch"] = steps(method("preset_stretch"), method("stop_all"))
    if kind == "titan_enso":
        extra["stop:after_memory"] = steps(method("preset_memory", 1), method("stop_all"))
    if route.sid == "keeson:simon_li":
        extra["stop:after_memory"] = steps(method("preset_memory", 1), method("stop_all"))
        extra["stop:during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
        extra["stop_after_save_threshold"] = stop(
            method("hold_control", "memory_1", 12000), scheduled=True, after_s=6.5,
        )
    if route.sid in {
        "comfortbase", "hugel", "jalon", "keeson:purple", "symphony_sleep:400E:box2", "yamada:p2",
    }:
        save = "program_memory_confirmed" if kind == "hugel" else "program_memory"
        extra["stop:during_save"] = stop(method(save, 1), scheduled=True, after_s=1)
    return Recipe(
        bed,
        extra=extra,
        loss_after_ms=155 if lose_link else None,
        finite=finite,
        lease_control=control,
        renew=(1200, 800) if finite is None else None,
        observe_after=observe_after,
        omit_undeclared_prefixes=(
            ("massage_",) if bed.kind in {"ergomotion_sync_mancini", "ergomotion_sync_rio_6"} else ()
        ),
    )
