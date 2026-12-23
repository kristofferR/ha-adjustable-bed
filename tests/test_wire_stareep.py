"""A124 audit-corrected FI/MI and A125 P1/P2 with the Dec 5 follow-ups."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.stareep import Stareep, _mi_items, _mi_report, build
from tests import stareep_102_vectors as s3_vectors
from tests import stareep_vectors as vectors

_WRITE = "00000000-0000-0000-0000-000000000126"
_NOTIFY = "00000000-0000-0000-0000-000000000127"
_GATT = {
    "services": {"synthetic": [_WRITE, _NOTIFY]},
    "properties": {_WRITE: ["write-without-response"], _NOTIFY: ["notify"]},
}
_ENTRY = {"stareep_receiver": "AA:BB:CC:DD:EE:FF"}
_ALARM_STATUS = "ffffffff010004130f061e00fe010101014905"
_FI_STOP = vectors.FI_OTHER["FI_STOP"]
type Writes = dict[str, list[tuple[int, str]]]


def test_older_mi_carrier_and_motor_slot_gate() -> None:
    for contents, frame in vectors.MI_106_VECTORS:
        assert _mi_items(bytes.fromhex(frame)) == tuple(bytes.fromhex(item) for item in contents)
    for content, frame in vectors.MI_SHORT_FORMAT:
        assert _mi_items(bytes.fromhex(frame)) == (bytes.fromhex(content),)
    older = {**_ENTRY, "stareep_app_profile": "v106"}
    assert build(Route("stareep", "mi70", "other", _GATT, older)) is None
    recipe = build(Route("stareep", "mi30", "other", _GATT, older))
    assert recipe and isinstance(recipe.bed, Stareep)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, at: int = 1400) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="characteristic"):
        bed.respond("subscribe", _WRITE, b"", 0, notify)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="settled"):
        write(vectors.MI_QUERY, 207)
    with pytest.raises(ValueError, match="base poll"):
        write(vectors.MI_MOTION[0][1])
    with pytest.raises(ValueError, match="CRC"):
        write(vectors.MI_QUERY[:-2] + "00")
    with pytest.raises(ValueError, match="cipher block"):
        write(vectors.MI_SHORT_FORMAT[1][1])
    write(vectors.MI_QUERY, 1207)
    assert (
        b"".join(call.args[1] for call in notify.call_args_list[:2]).hex()
        == vectors.MI_BASE_REPORT_53
    )
    # A124 encodes this right-side sample, but no ordinary gesture targets it.
    with pytest.raises(ValueError, match="base slot"):
        write("aa1015630a2363faeaf94660abe601b2a29b9c7b81")
    write(vectors.MI_MOTION[0][1])
    with pytest.raises(ValueError, match="release slot"):
        write(vectors.MI_MOTION[1][0])
    with pytest.raises(ValueError, match="matching STOP"):
        bed.respond("before", "-", b"", 1700, notify)
    write(vectors.MI_MOTION[0][0], 1700)
    # Signed correction, Flexible wake-up is code 0D. The ordinal 0E is invalid.
    write("aa1015eba9c8e80de661fe1c3fce9f1688963256ad")
    with pytest.raises(ValueError, match="unsupported mi30 command"):
        write(_mi_report(bytes.fromhex("530eff")).hex())
    assert bed.intended("fault:link_loss", "BedNotConnectedError", "", declared=True) is None


def test_fi_rejects_invalid_controls_and_an_old_rate_gate() -> None:
    recipe = build(Route("stareep", "fi11", "unused", _GATT, _ENTRY, {"firmware": [4, 0, 11]}))
    assert recipe and isinstance(recipe.bed, Stareep)
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)

    def write(frame: str) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), 300, notify)

    write(vectors.FI_FIRMWARE_QUERY)
    notify.assert_called_once_with(_NOTIFY, bytes.fromhex("ffffffff01010000000000000004000b"))
    with pytest.raises(ValueError, match="unsupported FI setting"):
        write(vectors.FI_RATE_WRITES[0])
    with pytest.raises(ValueError, match="unknown FI control"):
        write(vectors.FI_MOTION["head_up"])
    with pytest.raises(ValueError, match="FI scene target"):
        write("ffffffff01001614000208000000000000003104")  # Wrong speed but valid sum.
    with pytest.raises(ValueError, match="checksum"):
        write(vectors.FI_OTHER["FI_ZERO_G"][:-2] + "00")
    error = "The bed no longer offers this option. Reload the bed, then try again."
    for name, detail in (
        ("select:stareep_sleep_aid_rate=fast", "changed"),
        ("select:other=fast", error),
    ):
        assert bed.intended(name, "ServiceValidationError", detail, declared=True) is None


def _check_massage(rows: dict, writes: Writes, stream: wire_contract.Timeline) -> None:
    for index, (zone, key) in enumerate((("back", "head"), ("leg", "foot"))):
        prefix = f"stareep_{zone}_massage"
        forces = vectors.FI_MASSAGE_FORCE[index]
        for label, freq, timer in (
            ("timer=10", 4, 0),
            ("timer=20", 4, 1),
            ("timer=30", 4, 2),
            ("frequency=1", 1, 2),
            ("frequency=4", 4, 2),
        ):
            inactive, active = (f"{phase}:{prefix}_{label}" for phase in ("inactive", "active"))
            assert rows[inactive]["call"] == rows[active]["call"]
            assert rows[inactive]["status"] == "no_writes" and not writes[inactive]
            assert writes[active] == [
                (0, forces[3]),
                (207, vectors.FI_MASSAGE_FREQUENCY[freq - 1]),
                (414, vectors.FI_MASSAGE_TIMERS[timer]),
                (1421, vectors.FI_MASSAGE_QUERY),
            ]
        for level in (1, 2):
            assert writes[f"active:{prefix}_intensity={level}"] == [
                (0, forces[level]),
                (1007, vectors.FI_MASSAGE_QUERY),
            ]
        assert writes[f"massage:{zone}:stop"] == [(0, forces[0]), (1007, vectors.FI_MASSAGE_QUERY)]
        # The readback distinguishes the active part and carries timer index 1.
        at = rows[f"active:{prefix}_timer=20"]["at_ms"] + 1428
        n, event = next((n, e) for n, e in enumerate(stream.device, 1) if e[0] == at)
        assert event[4][18:26] == ("03000301" if zone == "back" else "00030301")
        assert [at, n, "state", f"massage_{key}_intensity", 3] in stream.published
        assert [at, n, "state", prefix + "_timer", "20"] in stream.published


def _check_fi(
    model: str, rows: dict, writes: Writes, stream: wire_contract.Timeline, spec: dict
) -> None:
    q = vectors.FI_OTHER
    startup = [q["FI_LIGHT_QUERY"], q["FI_CHILD_LOCK_QUERY"]]
    if model != "fi10":
        startup.extend(
            (
                q["FI_SNORE_QUERY"],
                vectors.FI_SENSOR_QUERY,
                vectors.FI_MASSAGE_QUERY,
                "ffffffff01001a140a0000000000000000003504",
            )
        )
        _check_massage(rows, writes, stream)
        assert writes["select:stareep_snore_mode=off"] == [
            (0, q["FI_SNORE_QUERY"]),
            (7, "ffffffff01002c11000200110000004d04"),
            (214, q["FI_SNORE_QUERY"]),
        ]
        assert ("select:stareep_snore_sensitivity=high" in rows) == (model != "fi11")
        if model != "fi11":
            assert writes["select:stareep_snore_sensitivity=high"] == [
                (0, q["FI_SNORE_QUERY"]),
                (7, "ffffffff01002c11000200130000004f04"),
                (214, q["FI_SNORE_QUERY"]),
            ]
        assert writes["switch:stareep_sensor_light=on"] == [
            (0, vectors.FI_SENSOR_ON),
            (507, vectors.FI_SENSOR_QUERY),
        ]
        assert writes["switch:stareep_sensor_light=off"] == [
            (0, vectors.FI_SENSOR_OFF),
            (767, vectors.FI_LIGHT[0]),
            (1114, q["FI_LIGHT_OFF"]),
            (1621, vectors.FI_SENSOR_QUERY),
        ]
        assert writes["switch:stareep_sleep_massage=on"] == [
            (0, "ffffffff01001a146f0001000000000000009b04"),
            (507, startup[-1]),
        ]
    else:
        assert rows["massage_off"]["intended"]
        assert rows["async_refresh_diagnostics"]["status"] == "no_writes"
    startup.append(vectors.FI_FIRMWARE_QUERY)
    schedule = [(200 + i * 27, frame) for i, frame in enumerate(startup)]
    if model != "fi11":
        schedule.append((schedule[-1][0] + 7, vectors.FI_RATE_QUERY))
    assert writes["connect"] == schedule
    for speed, frame in zip(("fast", "moderate", "slow"), vectors.FI_RATE_WRITES, strict=True):
        action = f"select:stareep_sleep_aid_rate={speed}"
        if model == "fi11":
            assert rows[action]["intended"] and not writes[action]
        else:
            assert writes[action] == [(0, frame)]
    for level, frame in enumerate(vectors.FI_LIGHT):
        assert writes[f"light_level_{level}"] == [(0, frame)]
    for state, level in (("on", 5), ("off", 0)):
        assert writes["lights_" + state] == [
            (0, q["FI_LIGHT_" + state.upper()]),
            (107, vectors.FI_LIGHT[level]),
            (214, q["FI_LIGHT_QUERY"]),
        ]
    for state, frame in (("on", "ffffffff0500050c0cc204"), ("off", "ffffffff0500050a0cc1a4")):
        assert writes[f"switch:stareep_child_lock={state}"] == [
            (0, frame),
            (207, q["FI_CHILD_LOCK_QUERY"]),
        ]
    for key, frame in vectors.FI_106_BUTTONS.items():
        if key == "stareep_fi_waist_care" and model != "fi21":
            assert "button:" + key not in rows
        else:
            assert writes["button:" + key] == [(0, frame)]
    assert writes["preset_flat"] == [(0, q["FI_FLAT"])]
    assert writes["preset_zero_g"] == [(0, q["FI_ZERO_G"])]
    assert writes["preset_anti_snore"] == [(0, vectors.FI_106_ANTI_SNORE)]
    assert writes["preset_tv"] == [(0, vectors.FI_106_TV)]
    for command, frame in vectors.FI_MOTION.items():
        if model == "fi21" or command.startswith(("back", "legs")):
            assert writes[f"hold_{command}"] == [(0, frame), (1200, _FI_STOP)]
    assert writes["button:stareep_fi_flexible_help_stand"] == list(
        zip((0, 207, 414, 821, 60828, 120835), vectors.FI_FLEXIBLE_STAND, strict=True)
    )
    angles = writes["button:stareep_fi_remove_class_smell"]
    assert angles[:2] == [
        (0, vectors.FI_106_LEG_ELEVATION[0]),
        (207, vectors.FI_106_LEG_ELEVATION[1]),
    ]
    # FI12 includes these targets despite having no manual head or waist control.
    assert angles[2:] == (
        [(414, vectors.FI_FLEXIBLE_STAND[1]), (621, vectors.FI_FLEXIBLE_STAND[2])]
        if model in {"fi12", "fi21"}
        else []
    )
    assert writes["button:stareep_fi_post_standing_relax"][:3] == [
        (0, "ffffffff0500000055173f"),
        (207, "ffffffff050000001656ce"),
        (614, angles[0][1]),
    ]
    assert writes["button:stareep_fi_blind_box"] == [
        (0, vectors.FI_FLEXIBLE_STAND[3]),
        (107, "ffffffff01001614550319000000000000009804"),
    ]
    stretch = writes["button:stareep_stretch"]
    assert stretch[:-5] == (
        list(zip((0, 207), vectors.FI_STRETCH_EXTRA_START, strict=True)) if model == "fi21" else []
    )
    assert stretch[-1] == (50000, _FI_STOP)
    assert stretch[-5:-1] == list(
        zip(
            (414, 621, 35628, 35835) if model == "fi21" else (0, 207, 35214, 35421),
            vectors.FI_STRETCH_RAISE + vectors.FI_STRETCH_FLAT,
            strict=True,
        )
    )
    for key, frame in zip(
        ("True:alarm", "True:none", "False:alarm"), vectors.FI_WAKE_ALARM, strict=True
    ):
        assert writes[f"set_alarm:{key}"] == [(0, frame)]
    assert writes["alarm:weekly"] == [(0, "ffffffff0100021301061e00fe010101013905")]
    start = datetime.fromisoformat(spec["utc"]).replace(tzinfo=UTC)
    for cmd in ("sync_clock", "alarm:readback"):
        local = (start + timedelta(milliseconds=rows[cmd]["at_ms"])).astimezone(
            ZoneInfo(spec["zone"])
        )
        body = bytes.fromhex("ffffffff01000111") + bytes(
            (
                local.hour,
                local.minute,
                local.second,
                local.isoweekday(),
                local.year % 100,
                local.month,
                local.day,
            )
        )
        assert writes[cmd] == [(0, (body + sum(body).to_bytes(2, "little")).hex())]
    n, event = next((n, e) for n, e in enumerate(stream.device, 1) if e[4] == _ALARM_STATUS)
    assert stream.operations[event[1] - 1].command == "alarm:readback"
    for key in ("stareep_alarm_enabled", "stareep_alarm_buzzer"):
        assert [event[0], n, "state", key, True] in stream.published


def _check_mi(
    model: str, older: bool, rows: dict, writes: Writes, stream: wire_contract.Timeline
) -> None:
    assert writes["connect"] == [(1200 if older else 200, vectors.MI_QUERY)]
    head, leg = vectors.MI_MOTION
    for axis, (stop, up, down) in (("back", head), ("legs", leg)):
        assert writes[axis + "_up"] == [(0, up), (300, stop)]
        assert writes[axis + "_down"] == [(0, down), (300, stop)]
    assert writes["stop_all"] == [(0, head[0]), (7, leg[0])]
    assert writes["button:stareep_stretch"] == [
        (0, vectors.MI_STRETCH_RAISE),
        (40007, vectors.MI_STRETCH_FLAT),
        (50000, vectors.MI_STRETCH_STOP),
    ]
    status = vectors.MI_BASE_REPORT_53 if older else vectors.MI_BASE_PRESENT
    assert [
        at - rows["button:stareep_stretch"]["at_ms"]
        for at, _, _, _, payload, _ in stream.device
        if payload == status
    ] == [10007, 20007, 30007, 40007]
    for name, code in (
        ("preset_tv", 1),
        ("preset_zero_g", 3),
        ("preset_flat", 6),
        ("button:stareep_cradle_sleep", 5),
        ("button:stareep_106_mi_reading", 9),
        ("button:stareep_106_mi_flexible_wake_up", 13),
    ):
        assert writes[name] == [(0, vectors.MI_PRESETS[code])]
    # The S3 in this fixture reports firmware 00.00.67, from before the comfort modes.
    relax, edema = (17, 28) if model == "mi10" else (35, 36)
    assert writes["button:stareep_106_mi_relax_after_standing"] == [(0, _s3(relax))]
    assert writes["button:stareep_106_mi_edema_relief"] == [(0, _s3(edema))]
    _check_mattress(model, rows, writes, stream)
    if model != "mi30":
        assert rows["lights_on"]["intended"] and rows["lights_off"]["intended"]
        return
    for command, fixture in (
        ("button:stareep_lullaby_standard", "standard"),
        ("switch:stareep_lullaby_sync=on", "on"),
        ("switch:stareep_lullaby_sync=off", "off"),
        ("lullaby:start_frequency", "start_12"),
        ("lullaby:end_frequency", "end_10"),
        ("lullaby:minimum_brightness", "min_25"),
        ("lullaby:maximum_brightness", "max_80_min_25"),
    ):
        assert writes[command] == [(0, vectors.MI_LULLABY[fixture])]
    # HA starts at its lowest positive setting. The app's empty cache sends 0%.
    assert writes["lights_on"] == [(0, vectors.MI30_NIGHT_MIN_ON)]
    assert writes["lights_off"] == [(0, vectors.MI30_NIGHT_OFF)]
    assert writes["night:level"] == [(0, "aa10151a2d7df1093e1db6191d650547a5351d1d6e")]
    for name, level, minutes in (("lights_off", 0, 0), ("night:level", 50, 30)):
        at = rows[name]["at_ms"] + 7
        n = next(n for n, e in enumerate(stream.device, 1) if e[0] == at) + 1
        assert [at, n, "state", "light_level", level] in stream.published
        assert [at, n, "state", "stareep_night_light_remaining", minutes] in stream.published
        if not level:
            assert (
                stream.device[n - 2][4] + stream.device[n - 1][4] == vectors.MI30_NIGHT_OFF_REPORT
            )
    if not older:
        assert [207, 2, "state", "stareep_lullaby_minimum_brightness", 25] in stream.published
        assert (
            writes["number:stareep_lullaby_maximum_brightness=80"]
            == writes["lullaby:maximum_brightness"]
        )
    # The edits survive a new link and arrive in one reassembled base/A9 reply,
    # which the mattress report follows.
    at = rows["reconnect:fault:link_loss"]["at_ms"] + (1214 if older else 214)
    assert [
        at,
        len(stream.device) - 1,
        "state",
        "stareep_lullaby_maximum_brightness",
        80,
    ] in stream.published
    assert [at, len(stream.device) - 1, "state", "stareep_lullaby_sync", False] in stream.published


def _s3(row: int) -> str:
    return s3_vectors.S3[row][2]


def _check_mattress(
    model: str, rows: dict, writes: Writes, stream: wire_contract.Timeline, *, base: bool = True
) -> None:
    """Stareep 1.0.2 on the S3 models: its commands and what the bed reports back."""
    published = {(key, value) for _, _, _, key, value in stream.published}
    twice = lambda row: [(0, _s3(row)), (507, _s3(row))]  # noqa: E731
    assert writes["switch:stareep_left_automatic_adjustment=on"] == [(0, _s3(37))]
    assert writes["select:stareep_right_sleep_aid=massage"] == [(0, _s3(48))]
    assert writes["switch:stareep_key_tone=on"] == twice(138)
    # The first change of an alarm asks for all three, then writes them all twice.
    for index, side in enumerate(("left", "right")):
        (asked, query), first, second = writes[f"switch:stareep_{side}_alarm_1_enabled=on"]
        assert (asked, query) == (0, _s3(129 + index))
        assert second == (first[0] + 507, first[1])
    # The next ones build on it, because the bed can still answer with what was before.
    changed, repeated = writes["alarm:left_2"]
    assert repeated == (507, changed[1])
    (alarms,) = _mi_items(bytes.fromhex(changed[1]), full_crc=True)
    # The generic set_alarm rows ran before and left alarm 1 at 07:30 without days.
    assert alarms == bytes((0x6A, 0, 7, 30, 0, 1, 6, 45, 0x15, 0, 0, 0, 0))
    assert ("stareep_left_alarm_1", "07:30 Mon Tue Wed Thu Fri") in published
    assert ("stareep_left_sleep_schedule", "22:00 – 07:15") in published
    assert {("stareep_left_automatic_adjustment", True), ("stareep_right_sleep_aid", "floating")} <= published
    queries = [frame for _, frame in writes["button:stareep_refresh"]]
    asked = {129, 130, 133} | ({131, 132} if base else set())
    if model in ("mi20", "mi30"):
        asked |= {134} if base else set()
        assert ("stareep_left_heating_remaining", 25) in published
        assert ("stareep_left_heating_timer", "22:00 – 06:30 Mon Tue Wed Thu Fri 35 °C") in published
        assert {
            ("stareep_left_heart_rate", 58), ("stareep_left_bed_presence", True),
            ("stareep_right_heart_rate", None), ("stareep_right_bed_presence", False),
        } <= published
    assert set(queries) == {_s3(row) for row in asked}
    assert ("button:stareep_mi_focus_study" in rows) is base
    if base:
        assert writes["button:stareep_mi_focus_study"] == [(0, _s3(30))]
        assert writes["preset_anti_snore"] == [(0, _s3(15))]
        assert writes["select:stareep_alarm_lift=20"] == twice(122)
    assert ("button:stareep_calibrate_travel" in rows) is (base and model != "mi01")
    if model != "mi01":
        assert writes["button:stareep_lock"] == twice(137)
        assert ("stareep_child_lock", False) in published
    if model == "mi30":
        assert writes["select:stareep_music_timer=15_minutes"] == [(0, _s3(173))]
        assert ("stareep_music_volume", 40) in published
        assert ("stareep_breathing_interval", 3) in published


@pytest.mark.parametrize("instant", (0, 1))
def test_s3_mattress_without_a_motor_base(instant: int) -> None:
    fixture = wire_store.load(family="stareep")
    case = fixture["scenarios"]["stareep:mi30:no_base"]
    wire_store.require_full(case)
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    stream = wire_contract.timeline(case, fixture["chars"], instant)
    writes: Writes = defaultdict(list)
    for op in stream.operations:
        if op.kind is False:
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert writes["connect"] == [(200, vectors.MI_QUERY)]
    assert not [name for name in rows if name.startswith(("cover:", "button:stareep_mi_"))]
    for name in ("back_up", "legs_down", "preset_flat", "preset_anti_snore"):
        assert rows[name]["intended"] and name not in writes
    _check_mattress("mi30", rows, writes, stream, base=False)


def _check_thermal(rows: dict, writes: Writes, stream: wire_contract.Timeline) -> None:
    assert writes["connect"] == [(200, vectors.MI70_QUERY)]
    assert rows["stop_all"]["status"] == "no_writes"
    poll = (7, vectors.MI70_QUERY)
    assert writes["climate:stareep_left_temperature=on"] == [(0, vectors.MI70_LEFT_ON), poll]
    assert writes["climate:stareep_right_temperature=off"] == [(0, vectors.MI70_RIGHT_OFF), poll]
    assert writes["thermal:left_30"] == [(0, "aa1015cb43823026f05ec526451cf193b38ad28525"), poll]
    assert writes["thermal:right_30"] == [(0, "aa1015d10e521a744385ad468d459cad6fd0b6f6b3"), poll]
    assert [207, 2, "state", "stareep_left_temperature", 26.6] in stream.published
    assert [207, 2, "state", "stareep_right_target_temperature", None] in stream.published
    at = rows["thermal:right_30"]["at_ms"] + 14
    for side in ("left", "right"):
        assert [
            at,
            len(stream.device),
            "state",
            f"stareep_{side}_target_temperature",
            30,
        ] in stream.published
        assert [
            at,
            len(stream.device),
            "state",
            f"stareep_{side}_temperature_adjustment",
            "silent",
        ] in stream.published
    # A settled one-shot write can finish after the cancellation deadline.
    for key, end in (("lease:expire", 5), ("lease:stop", 3)):
        assert rows[key]["call"]["mode"] == "finite_probe"
        assert rows[key]["ended_ms"] == end and rows[key]["before_release"] == 1
        assert writes[key] == writes["thermal:left_30"][:1]
    assert rows["lease:stop"]["call"]["cancel_only"]
    assert writes["thermal:readback"] == [(0, vectors.MI70_QUERY)]
    at = rows["thermal:readback"]["at_ms"] + 7
    targets = {key: value for t, _, _, key, value in stream.published if t == at}
    assert targets["stareep_left_target_temperature"] == 30
    assert targets["stareep_right_target_temperature"] == 40


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    "suffix",
    (
        "",
        ":fi10",
        ":fi11",
        ":fi21",
        ":mi01",
        ":mi10",
        ":mi30",
        ":mi70",
        ":v106:fi10",
        ":v106:fi12",
        ":v106:fi21",
        ":v106:mi30",
    ),
)
def test_stareep_wire(suffix: str, instant: int) -> None:
    fixture = wire_store.load(family="stareep")
    case = fixture["scenarios"]["stareep" + suffix]
    wire_store.require_full(case)
    info = case["info"]
    model = info["setup"]["protocol_variant"]
    fi = model.startswith("fi")
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    stream = wire_contract.timeline(case, fixture["chars"], instant)
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in stream.operations:
        if op.kind == "notify":
            assert op.characteristic == _NOTIFY
            subscriptions.append((op.command, op.at_ms))
        else:
            assert op.characteristic == _WRITE and op.kind is False
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert not any(e[2] == "position" for e in stream.published)
    assert info["time_controls"] == (["clock", "alarm"] if fi else [] if model == "mi70" else ["alarm"])
    assert rows["memory_recall_1"]["intended"] and rows["memory_program_1"]["intended"]
    for at, trigger, kind, uuid, _, sub in stream.device:
        if kind == "notify":
            op = stream.operations[trigger - 1]
            assert uuid == _NOTIFY and sub == int(op.command.startswith("reconnect:"))
            if op.command != "button:stareep_stretch":
                assert at == op.at_ms + 7
    if model in {"fi21", "mi30"}:
        lost = rows["fault:link_loss"]
        reconnect = rows["reconnect:fault:link_loss"]
        assert lost["intended"] and lost["elapsed_ms"] == (1200 if fi else 1000)
        assert writes["fault:link_loss"] == writes["back_up"][:1]
        assert [
            lost["at_ms"] + 300,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in stream.device
        assert reconnect["handles"] == [[258, _WRITE], [259, _NOTIFY]]
        assert subscriptions == [("connect", 0), ("reconnect:fault:link_loss", reconnect["at_ms"])]
        # The new link first stops the motor that the lost one left running.
        startup = writes["reconnect:fault:link_loss"]
        assert startup[0] == (200, writes["back_up"][-1][1])
        assert [frame for _, frame in startup[1:]] == [frame for _, frame in writes["connect"]]
        assert writes["after_reconnect:legs_down"] == writes["legs_down"]
    else:
        assert subscriptions == [("connect", 0)]
    if not fi:
        first, second = stream.device[:2]
        assert first[:4] == second[:4] and first[1] == 2 and first[4].startswith("aa10")
        assert len(bytes.fromhex(first[4] + second[4])) == int(first[4][4:], 16)
    if model == "mi70":
        assert info["no_lease"]
        _check_thermal(rows, writes, stream)
        return
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert row["call"]["mode"] == "latched" and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == end and row["before_release"] == 1
        if fi:
            assert writes[name] == [(0, vectors.FI_MOTION["back_up"]), (end + 200, _FI_STOP)]
        else:
            head, leg = vectors.MI_MOTION
            assert writes[name] == [(0, head[1]), (end, head[0])] + (
                [(end + 7, leg[0])] if name == "lease:stop" else []
            )
    if fi:
        assert info["entropy"] == [["index", 108, "31"]]
        _check_fi(model, rows, writes, stream, fixture["capture"]["instants"][instant])
    else:
        _check_mi(model, ":v106:" in suffix, rows, writes, stream)


@pytest.mark.parametrize("sid", ("stareep:fi21", "stareep:v106:mi30"))
async def test_replay_rejects_stale_notification(sid: str) -> None:
    fixture = wire_store.load(family="stareep")
    assert await wire_snapshot.replay(fixture, [sid], require_full=True) == {}
    events = fixture["scenarios"][sid]["info"]["device"]
    if sid == "stareep:fi21":
        event = next(e for e in events if e[4] == _ALARM_STATUS)
        # A valid weekly readback with the buzzer switched off.
        event[4] = "ffffffff010004130f061e00fe010101004805"
        key = "stareep_alarm_buzzer"
    else:
        # Reconnect still sees the base, but A9 reports 75% instead of 80%.
        # The mattress report comes after it.
        events[-2][4] = "7bb94e564244b8ba284a23e58803d8b7887599fd170de1c71ebcf644113d42621a29"
        key = "stareep_lullaby_maximum_brightness"
    failures = await wire_snapshot.replay(fixture, [sid], require_full=True)
    assert failures[sid].startswith("published at ") and key in failures[sid]
