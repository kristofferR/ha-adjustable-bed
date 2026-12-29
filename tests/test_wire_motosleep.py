"""HHC panel examples from the bed guide and Power Bob's December 2026 seal."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.motosleep import build
from tests.motomotion_vectors import MOTOSLEEP_FRAMES

_LEGACY = "motosleep"
_WRAPPED = "motosleep:hhc_wr1140"
_RAW = "motosleep:hhc_g"
_FOUR = "motosleep:power_bob_four"
_MOTO = "motosleep:moto_wrs20ms_swing"
_MOOD = "motosleep:power_bob_wr1140"
_NIGHT = "motosleep:power_bob_a15"
_CHANNEL = "0000ffe1-0000-1000-8000-00805f9b34fb"
_REPORTS = "0000ffe2-0000-1000-8000-00805f9b34fb"
_MOTO_WRITE = "0000fff1-0000-1000-8000-00805f9b34fb"
_MOTO_REPORT = "0000fff2-0000-1000-8000-00805f9b34fb"
_TIMER = "power_bob_motion_sensor_timer"
_RECONNECT = "reconnect:fault:link_loss"


class _Trace:
    def __init__(self, sid: str, instant: int) -> None:
        data = wire_store.load(family="motosleep")
        case = data["scenarios"][sid]
        self.info = case["info"]
        self.rows = {**case["commands"], **(self.info["second"]["commands"] if instant else {})}
        self.stream = wire_contract.timeline(case, data["chars"], instant)

    def writes(self, name: str) -> list[tuple[int, bytes]]:
        start = self.rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.payload)
            for op in self.stream.operations
            if op.command == name and isinstance(op.kind, bool)
        ]

    def report(self, name: str, subscription: int = 0) -> tuple[list[str], dict[str, object]]:
        """Decode the two fragments triggered by one $z, before the following write."""
        (trigger,) = (
            i
            for i, op in enumerate(self.stream.operations, 1)
            if op.command == name and op.payload == b"$z"
        )
        at = self.stream.operations[trigger - 1].at_ms + 7
        (marker, body) = [i for i, event in enumerate(self.stream.device, 1) if event[1] == trigger]
        assert self.stream.device[marker - 1] == [
            at,
            trigger,
            "notify",
            _CHANNEL,
            "24",
            subscription,
        ]
        packet = self.stream.device[body - 1]
        assert packet == [at, trigger, "notify", _CHANNEL, packet[4], subscription]
        raw = bytes.fromhex(packet[4])
        assert raw.endswith(b"\r")
        values = {
            key: value
            for t, consumed, kind, key, value in self.stream.published
            if (t, consumed, kind) == (at, body, "state")
        }
        return raw[:-1].decode().split(" "), values


@pytest.mark.parametrize(
    ("sid", "first", "move", "release", "lumbar"),
    [
        (_LEGACY, 0, b"$#$KR\r", b"$#$bR\r", None),
        (_MOOD, 100, b"$K", b"$b", b"$p"),
        (_NIGHT, 100, b"$K", b"$b", b"$P"),
    ],
)
def test_pulses_and_both_finite_endings(
    sid: str, first: int, move: bytes, release: bytes, lumbar: bytes | None
) -> None:
    for instant in (0, 1):
        trace = _Trace(sid, instant)
        power_bob = sid in (_MOOD, _NIGHT)
        assert trace.info["receiver"] == "model"
        assert trace.info["no_lease"] == "Controller declares no renewable hold"
        assert trace.info["time_controls"] == (["clock", "alarm"] if sid == _MOOD else [])
        assert {(op.kind == "notify", op.characteristic) for op in trace.stream.operations} == {
            (False, _CHANNEL),
            *([] if sid == _LEGACY else [(True, _CHANNEL if power_bob else _REPORTS)]),
        }
        assert all(
            op.kind is (not power_bob) or op.kind == "notify" for op in trace.stream.operations
        )
        subscriptions = [] if sid == _LEGACY else [("connect", 0)]
        if sid == _MOOD:
            subscriptions.append((_RECONNECT, trace.rows[_RECONNECT]["at_ms"]))
        assert [
            (op.command, op.at_ms) for op in trace.stream.operations if op.kind == "notify"
        ] == subscriptions
        assert not any(row[2] == "position" for row in trace.stream.published)
        if not power_bob:
            assert trace.stream.device == []
        if sid != _LEGACY:
            setup = trace.info["setup"]
            assert setup["entry_data"]["ble_device_name"] == setup["factory_kwargs"]["device_name"]

        # A write takes 7 ms. The app intervals are 100 ms for a pulse and 30 ms for release.
        assert trace.writes("cover:back_open") == [
            *((first + i * 107, move) for i in range(10)),
            *((first + 970 + i * 37, release) for i in range(5)),
        ]
        if lumbar:
            assert trace.writes("cover:lumbar_open")[0] == (first, lumbar)
        if sid != _LEGACY:
            for command, key in (
                ("preset_flat", b"O"),
                ("preset_anti_snore", b"R"),
                ("preset_tv", b"S"),
                ("preset_zero_g", b"T"),
                ("memory_recall_1", b"U"),
                ("memory_recall_2", b"V"),
                ("memory_program_1", b"Z"),
                ("memory_program_2", b"a"),
            ):
                frame = b"$#$" + key + b"R\r" if sid == _WRAPPED else b"$" + key
                assert trace.writes(command) == [(0, frame)]

        for end, deadline in (("expire", 550), ("stop", 350)):
            name = f"lease:{end}"
            row = trace.rows[name]
            pulses = [(t, move) for t in range(first, deadline, 107)]
            assert row["call"]["mode"] == "finite_probe"
            assert (row["ended_ms"], row["before_release"]) == (deadline, len(pulses))
            # STOP follows the motor's cleanup with an explicit stop_all on these controllers.
            batches = [deadline] if end == "expire" else [deadline, deadline + 155]
            stops = [(t + i * 37, release) for t in batches for i in range(5)]
            assert trace.writes(name) == pulses + stops


@pytest.mark.parametrize("sid", [_WRAPPED, _RAW])
def test_motosleep_color_and_sync(sid: str) -> None:
    for instant in (0, 1):
        trace = _Trace(sid, instant)
        channels = [b"$#003150012000004R\r", b"$#003160006000002R\r", b"$#003170000000005R\r"]
        if sid == _RAW:
            channels = [frame for channel in channels for frame in (b"$z", channel)]
        # MotoSleep waits 100 ms between the writes of a colour; each takes 7 ms here.
        assert trace.writes("light_color") == [(i * 107, f) for i, f in enumerate(channels)]
        assert trace.writes("set_synchro_on") == [(0, b"$#000120000000003R\r")]
        assert trace.writes("set_synchro_off") == [(0, b"$#000150000000004R\r")]
        light = trace.rows["light_color"]["at_ms"]
        assert {k: v for t, _, _, k, v in trace.stream.published if t == light + len(channels) * 107 - 100} == {
            "under_bed_lights_on": True,
            "under_bed_lights_rgb": [255, 128, 0],
            "light_level": 255,
        }
        # The frozen inventory covers white and off; the others are a colour or a level.
        frames = {op.payload for op in trace.stream.operations if op.kind != "notify"}
        other = {
            f for f in frames if f.hex() not in MOTOSLEEP_FRAMES["motosleep"]
            and f[2:3] not in (b"M", b"T", b"B", b"V")
            and f.hex() not in {"242382e2000060410d", "242381290000a8410d"}
        }
        assert b"$#003160006000002R\r" in other
        assert {f[2:7] for f in other} <= {b"00315", b"00316", b"00317"}


@pytest.mark.parametrize("instant", [0, 1])
def test_power_bob_light_vectors_and_night_settings(instant: int) -> None:
    mood, night = _Trace(_MOOD, instant), _Trace(_NIGHT, instant)
    for trace in (mood, night):
        assert trace.writes("lights_toggle") == [(0, b"$A")]
        for seconds, frame in (
            (0, b"$#003190000000011R\r"),
            (30, b"$#003190003000008R\r"),
            (540, b"$#003190054000010R\r"),
        ):
            key = f"number:{_TIMER}={seconds}"
            assert trace.writes(key) == [(0, b"$z"), (57, frame)]
            assert [
                v
                for t, _, _, k, v in trace.stream.published
                if k == _TIMER and t == trace.rows[key]["at_ms"] + 64
            ] == [seconds]

    # All six channel literals from preview orange and final blue. HA uses the
    # prefixed preview schedule for both colors, never the app's debounce path.
    assert mood.writes("light_color") == [
        (0, b"$z"),
        (27, b"$#003150012000004R\r"),
        (54, b"$z"),
        (81, b"$#003160006000002R\r"),
        (108, b"$z"),
        (135, b"$#003170000000005R\r"),
    ]
    assert mood.writes("light:blue") == [
        (0, b"$z"),
        (27, b"$#003150000000007R\r"),
        (54, b"$z"),
        (81, b"$#003160000000004R\r"),
        (108, b"$z"),
        (135, b"$#003170012000006R\r"),
    ]
    assert not {"light_color", "sync_clock"} & night.rows.keys()
    assert night.writes("stop_all") == [(i * 37, b"$b") for i in range(5)]
    assert {row[3] for row in night.stream.published} == {_TIMER}
    fields, published = night.report(f"number:{_TIMER}=0")
    assert len(fields) == 39 and fields[18:21] == ["120", "60", "0"]
    assert fields[30] == "540" and published == {_TIMER: 540}
    fields, published = night.report(f"number:{_TIMER}=540")
    assert fields[30] == "0" and published == {}


@pytest.mark.parametrize("instant", [0, 1])
def test_upper_motors_and_a_moto_page(instant: int) -> None:
    # Released keys: the apps call P/Q Neck on models 43 and 97 and Tilt on 95.
    for sid, motor, first, key in (
        (_FOUR, "auxiliary_2", 100, b"$P"),
        (_FOUR, "auxiliary_1", 100, b"$p"),
        (_WRAPPED, "auxiliary", 100, b"$#$PR\r"),
        (_MOOD, "auxiliary", 100, b"$P"),
    ):
        assert _Trace(sid, instant).writes(f"cover:{motor}_open")[0] == (first, key)
    moto = _Trace(_MOTO, instant)
    assert moto.writes("cover:lumbar_open") == [
        *((i * 100, bytes.fromhex("24230080000080410d")) for i in range(1, 11)),
        *((1007 + i * 100, bytes.fromhex("24230000000000410d")) for i in range(6)),
    ]


@pytest.mark.parametrize(
    ("case", "motors"),
    [
        ("hhc_wr1140_5", {"tilt": "auxiliary"}),
        ("hhc_wr1140_6", {}),
        ("hhc_wr1140", {"neck": "auxiliary", "lumbar": "lumbar"}),
        ("hhc_wr1140_8", {"lumbar": "lumbar"}),
    ],
)
def test_wr1140_gestures(case, motors) -> None:
    trace = _Trace(f"motosleep:{case}", 0)
    assert trace.writes("cover:back_open") == [
        *((i * 100, b"$#$KR\r") for i in range(1, 11)),
        *((1007 + i * 30, b"$#$bR\r") for i in range(5)),
    ]
    for axis, wire in motors.items():
        low, high = (b"p", b"q") if axis == "lumbar" else (b"P", b"Q")
        assert trace.writes(f"cover:{wire}_open")[0] == (100, b"$#$" + low + b"R\r")
        assert trace.writes(f"cover:{wire}_close")[0] == (100, b"$#$" + high + b"R\r")
    for command, letter in (
        ("preset_flat", b"O"), ("preset_anti_snore", b"R"), ("preset_tv", b"S"),
        ("preset_zero_g", b"T"), ("memory_recall_1", b"U"), ("memory_recall_2", b"V"),
        ("memory_program_1", b"Z"), ("memory_program_2", b"a"),
    ):
        first = 0 if command.startswith("memory_program") else 100
        assert trace.writes(command) == [(first, b"$#$" + letter + b"R\r")]
    assert trace.rows["lease:expire"]["call"]["mode"] == "stream"
    assert trace.writes("lease:stop") == [
        *((i * 100, b"$#$KR\r") for i in range(1, 4)),
        *((350 + i * 30, b"$#$bR\r") for i in range(5)),
    ]


def test_wr219_and_lift_table_full_direction_and_release() -> None:
    zero = bytes.fromhex("24230000000000410d")
    alternate = bytes.fromhex("24239088000119410d")
    wr219 = _Trace("motosleep:moto_wr219", 0)
    table = _Trace("motosleep:moto_lift_table", 0)
    for trace, motor, directions, stop in (
        (wr219, "head_tilt", ("242390310000a1410d", "242390320000a2410d"), alternate),
        (wr219, "lift", ("242390330000a3410d", "242390340000a4410d"), alternate),
        (wr219, "foot_tilt", ("242390350000a5410d", "242390360000a6410d"), alternate),
        (wr219, "back", ("2423000a00000a410d", "24230005000005410d"), zero),
        (wr219, "lumbar", ("24230200000002410d", "24230100000001410d"), zero),
        (wr219, "legs", ("242300a00000a0410d", "24230050000050410d"), zero),
        (table, "lift", ("24230008000008410d", "24230004000004410d"), zero),
    ):
        for verb, direction in zip(("open", "close"), directions, strict=True):
            frames = trace.writes(f"cover:{motor}_{verb}")
            assert frames == [
                *((i * 100, bytes.fromhex(direction)) for i in range(1, 11)),
                *((1007 + i * 100, stop) for i in range(6)),
            ]
            assert [frame for _, frame in trace.writes(f"stop:{motor}_{verb}")][2:] == [zero] * 6
    assert table.writes("lease:stop")[-6:] == [(350 + i * 100, zero) for i in range(6)]
    for instant in (0, 1):
        assert _Trace("motosleep:moto_lift_table", instant).writes("hold_lift_up") == [
            *((i * 100, bytes.fromhex("24230008000008410d")) for i in range(1, 10)),
            *((1000 + i * 100, zero) for i in range(6)),
        ]


def test_motosleep_binary_and_text_speaker_paths() -> None:
    wrapped = _Trace(_WRAPPED, 0)
    assert wrapped.writes("select:motosleep_sound_mode=vocal") == [
        (0, b"$#M00\r$#T15\r$#B19\r$#V17\rR\r"),
    ]
    clear = bytes.fromhex("242381290000a8410d")
    vertical = _Trace("motosleep:moto_headboard_a", 0)
    horizontal = _Trace("motosleep:moto_headboard_b", 0)
    for trace in (vertical, horizontal):
        for key, frame in (
            ("volume_up", "242388bc000034410d"),
            ("volume_down", "242388bd000035410d"),
            ("bass_up", "242388ba000032410d"),
            ("treble_down", "242388b9000031410d"),
            ("vibration_down", "242388bf000037410d"),
        ):
            assert trace.writes(f"button:motosleep_speaker_{key}") == [
                (100, clear), (200, bytes.fromhex(frame))
            ]
    assert "button:motosleep_speaker_light" not in vertical.rows
    assert horizontal.writes("button:motosleep_speaker_light") == [
        (0, clear), (100, bytes.fromhex("242388c200004a410d"))
    ]
    wrs = _Trace("motosleep:moto_wrs23ms", 0)
    assert wrs.writes("button:motosleep_volume_up") == [(0, bytes.fromhex("242383a6000025410d"))]
    assert wrs.writes("button:motosleep_vibration_0") == [(0, bytes.fromhex("24238217000095410d"))]
    assert wrs.writes("button:motosleep_vibration_1") == [(0, bytes.fromhex("24238214000096410d"))]


@pytest.mark.parametrize("page", "ab")
def test_headboard_power_actions_follow_device_reports(page) -> None:
    toggle = bytes.fromhex("242388c400004c410d")
    for instant in (0, 1):
        trace = _Trace(f"motosleep:moto_headboard_{page}", instant)
        for action in ("lights_toggle", "lights_on", "lights_off"):
            assert trace.writes(action) == [(0, toggle)]
        assert [
            value for _, reports, _, key, value in trace.stream.published
            if key == "under_bed_lights_on" and reports
        ] == [True, False, True, False]


@pytest.mark.parametrize(
    ("instant", "alarm"), [(0, "24238444010acb410d"), (1, "242384440137f6410d")],
)
def test_moto_alarm_uses_local_reference_time(instant, alarm) -> None:
    trace = _Trace("motosleep:moto_headboard_a", instant)
    assert trace.writes("alarm:next_wake") == [(0, bytes.fromhex(alarm))]


def test_lift_table_fallback_service_keeps_write_and_notify_separate() -> None:
    trace = _Trace("motosleep:moto_lift_table_fff0", 0)
    assert trace.stream.operations[0].characteristic == "0000fff2-0000-1000-8000-00805f9b34fb"
    assert all(
        event.characteristic == "0000fff1-0000-1000-8000-00805f9b34fb"
        for event in trace.stream.operations if isinstance(event.kind, bool)
    )


def test_single_dual_role_characteristic_receives_both_gatt_operations() -> None:
    trace = _Trace("motosleep:moto_lift_table_dual_characteristic", 0)
    uuid = "fff1fff2-0000-1000-8000-00805f9b34fb"
    assert trace.stream.operations[0].kind == "notify"
    assert {operation.characteristic for operation in trace.stream.operations} == {uuid}


@pytest.mark.parametrize("instant", [0, 1])
def test_wr219_massage_and_hhc_panel_writes(instant) -> None:
    wr219 = _Trace("motosleep:moto_wr219", instant)
    assert wr219.writes("button:motosleep_vibration_0") == [
        (100, bytes.fromhex("2423840a00008e410d"))
    ]
    assert wr219.writes("button:motosleep_vibration_1") == [
        (100, bytes.fromhex("24238415000091410d")),
        *((107 + i * 100, bytes.fromhex("24230000000000410d")) for i in range(6)),
    ]
    for minutes, frame in (
        (10, "242381340258ef410d"),
        (20, "2423813404b001410d"),
        (30, "242381340708ba410d"),
    ):
        assert wr219.writes(f"massage_timer_{minutes}") == [(100, bytes.fromhex(frame))]

    seven = _Trace("motosleep:hhc_seven_head_only_zero_gravity", instant)
    assert seven.writes("preset_zero_g") == [(i * 100, b"$#$TR\r") for i in range(3)]
    assert seven.writes("massage_head_toggle") == [(0, b"$#$CR\r")]
    assert seven.writes("massage_off") == [(0, b"$#$DR\r")]
    assert not {"massage_foot_toggle", "memory_recall_2", "memory_program_2"} & seven.rows.keys()

    raw = _Trace(_RAW, instant)
    assert raw.writes("lease:stop") == [
        *((i * 100, b"$K") for i in range(1, 4)),
        *((350 + i * 30, b"$b") for i in range(5)),
    ]
    assert raw.writes("button:motosleep_massage_mode") == [
        (0, bytes.fromhex("242382e2000060410d")),
        (100, bytes.fromhex("242381290000a8410d")),
    ]


@pytest.mark.parametrize(
    ("instant", "startup", "sync", "reconnect"),
    [
        (0, b"$#345110000002A\r", b"$#3429110000012A\r", b"$#3442110000001A\r"),
        (1, b"$#21956110000009A\r", b"$#22020110000002A\r", b"$#22033110000000A\r"),
    ],
)
def test_power_bob_clock_alarm_and_reconnect(
    instant: int, startup: bytes, sync: bytes, reconnect: bytes
) -> None:
    trace = _Trace(_MOOD, instant)
    assert trace.writes("connect") == [(500, b"$z"), (507, startup)]
    assert trace.writes("sync_clock") == [(0, b"$z"), (7, sync)]
    fields, published = trace.report("connect")
    assert len(fields) == 75 and fields[28:31] == ["120", "60", "0"]
    assert (fields[8], fields[9], fields[11], fields[54]) == ("06", "45", "2", "540")
    assert published == {
        _TIMER: 540,
        "under_bed_lights_on": True,
        "under_bed_lights_rgb": [255, 127, 0],
        "light_level": 255,
        "power_bob_alarm": "06:45",
        "power_bob_alarm_strength": 2,
    }
    for name, strength, literal in (
        ("alarm:strength_1", 1, b"$#063000011800013R\r"),
        ("alarm:strength_2", 2, b"$#063000021900015R\r"),
        ("alarm:off", 0, b"$#063000001700003R\r"),
    ):
        assert trace.writes(name) == [(0, b"$z"), (57, literal)]
        assert literal.hex() in MOTOSLEEP_FRAMES["power_bob"]
        assert {
            k: v for t, _, _, k, v in trace.stream.published if t == trace.rows[name]["at_ms"] + 64
        } == {
            "power_bob_alarm": "06:30",
            "power_bob_alarm_strength": strength,
        }
    fields, published = trace.report("alarm:strength_2")
    assert (fields[8], fields[9], fields[11]) == ("06", "30", "1")
    assert published == {}  # A report before the new write cannot replace commanded state.

    fault = "fault:link_loss"
    lost = trace.rows[fault]
    assert lost["intended"] and lost["error"] == "ConnectionError"
    assert trace.writes(fault) == trace.writes("light:after_reconnect") == [(0, b"$A")]
    (ordinal,) = (i for i, op in enumerate(trace.stream.operations, 1) if op.command == fault)
    assert trace.info["interrupted_writes"] == [[ordinal, lost["at_ms"] + 7]]
    assert [
        lost["at_ms"] + 3,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.stream.device
    assert trace.rows[_RECONNECT]["handles"] == [[258, _CHANNEL]]
    assert trace.writes(_RECONNECT) == [(500, b"$z"), (507, reconnect)]
    fields, published = trace.report(_RECONNECT, subscription=1)
    assert fields[28:31] == ["0", "0", "120"]
    assert (fields[8], fields[9], fields[11], fields[54]) == ("06", "30", "2", "30")
    assert published["under_bed_lights_rgb"] == [0, 0, 255]
    assert published[_TIMER] == 30
    assert published["power_bob_alarm"] == "06:30"
    assert published["power_bob_alarm_strength"] == 2
    assert trace.rows["alarm:off"]["call"]["args"][0]["alarm"]["time_provided"] is False


def _receiver(sid: str) -> Bed:
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, None, "renamed", layout, scenario.entry_data))
    assert recipe is not None
    return recipe.bed


def test_legacy_refusals_require_the_exact_slot_probe() -> None:
    bed = _receiver(_LEGACY)
    named = _receiver(_WRAPPED)
    detail = "Unsupported memory slot: 1"
    for name in ("memory_recall_1", "memory_program_1"):
        assert bed.intended(name, "ValueError", detail, declared=False)
        assert bed.intended(name, "ValueError", detail, declared=True) is None
        assert (
            bed.intended(name, "ValueError", "Unsupported memory slot: 2", declared=False) is None
        )
        assert named.intended(name, "ValueError", detail, declared=False) is None
    for instant in (0, 1):
        legacy = _Trace(_LEGACY, instant)
        assert {op.payload.hex() for op in legacy.stream.operations} == MOTOSLEEP_FRAMES["legacy"]
        for name in ("memory_recall_1", "memory_program_1"):
            assert legacy.rows[name]["intended"] and legacy.writes(name) == []


def test_power_bob_light_and_alarm_flags_are_independent_of_the_panel() -> None:
    _, layout = wire_inputs.case(_MOOD)
    # Keep the WR1140 panel and change only the two independent settings flags.
    for name, color, alarm in (("HHC0000095DE00", False, True), ("HHC00000950000", True, False)):
        recipe = build(Route("motosleep", None, "renamed", layout, {"ble_device_name": name}))
        assert recipe is not None
        assert ("light:blue" in recipe.extra) is color
        assert ("alarm:strength_2" in recipe.extra) is alarm


def test_remote_rejects_mixed_transport_incomplete_stop_and_bad_settings() -> None:
    notify = Mock()
    hhc, mood, night = _receiver(_WRAPPED), _receiver(_MOOD), _receiver(_NIGHT)
    with pytest.raises(ValueError, match="Unexpected MotoSleep write"):
        hhc.respond("write", _CHANNEL, b"$#$KR\r", 0, notify)
    hhc.respond("subscribe", _MOTO_REPORT, b"", 0, Mock())
    with pytest.raises(ValueError, match="Unexpected MotoSleep frame"):
        hhc.respond("write", _MOTO_WRITE, b"$K", 0, notify)
    hhc.respond("write", _MOTO_WRITE, b"$#$KR\r", 0, notify)
    for i in range(4):
        hhc.respond("write", _MOTO_WRITE, b"$#$bR\r", 7 + 37 * i, notify)
    with pytest.raises(ValueError, match="Incomplete motor release"):
        hhc.respond("before", "-", b"", 150, notify)
    hhc.respond("write", _MOTO_WRITE, b"$#$bR\r", 155, notify)
    hhc.respond("before", "-", b"", 162, notify)
    with pytest.raises(ValueError, match="subscribed"):
        mood.respond("write", _CHANNEL, b"$z", 0, notify)
    for bed in (mood, night):
        bed.respond("subscribe", _CHANNEL, b"", 0, notify)
    with pytest.raises(ValueError, match="subscribed"):
        mood.respond("write", "0000ffe2-0000-1000-8000-00805f9b34fb", b"$z", 7, notify)
    with pytest.raises(ValueError, match="digit XOR"):
        mood.respond("write", _CHANNEL, b"$#003190054000011R\r", 7, notify)
    with pytest.raises(ValueError, match="Unavailable"):
        mood.respond("write", _CHANNEL, b"$#001200031500004R\r", 7, notify)
    with pytest.raises(ValueError, match="RGB registers in order"):
        mood.respond("write", _CHANNEL, b"$#003160006000002R\r", 7, notify)
    for invalid in (b"$p", b"$#003150012000004R\r", b"$#063000021900015R\r"):
        with pytest.raises(ValueError, match="Unavailable"):
            night.respond("write", _CHANNEL, invalid, 7, notify)
    notify.assert_not_called()


async def test_replay_accepts_the_alternate_71_token_timer_layout() -> None:
    data = wire_store.load(family="motosleep")
    device = data["scenarios"][_NIGHT]["info"]["device"]
    # The seal's 71-token variant keeps the same field offsets as the 39-token report.
    first = bytes.fromhex(device[1][4])
    assert len(first.split()) == 39
    device[1][4] = (first[:-1] + b" 0" * 32 + b"\r").hex()
    assert await wire_snapshot.replay(data, [_NIGHT], require_full=True) == {}


async def test_replay_rejects_stale_alarm_used_to_turn_it_off() -> None:
    data = wire_store.load(family="motosleep")
    case = data["scenarios"][_MOOD]
    stream = wire_contract.timeline(case, data["chars"], 0)
    reports = {
        stream.operations[row[1] - 1].command: row
        for row in case["info"]["device"]
        if row[2] == "notify" and row[4] != "24"
    }
    # Still a valid 75-token report. The omitted time must now encode 06:45 instead of 06:30.
    reports[_RECONNECT][4] = reports["connect"][4]
    failures = await wire_snapshot.replay(data, [_MOOD], require_full=True)
    assert failures[_MOOD].startswith("command alarm:off write 1")
