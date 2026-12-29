"""Exercise the FFE1 captures by command, including the second clock and device overlay."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.solace import build
from tests.ff_frame_vectors import FROZEN_FRAMES

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FIRST = "12340000-0000-1000-8000-00805f9b34fb"
_LAST = "56780000-0000-1000-8000-00805f9b34fb"
_FF = "ffffffff"
_STOP = "0500000000d700"
_UP = "05000000039701"
_DOWN = "0500000004d6c3"
_Q1 = ("2800091f0e", "310009cec9", "1600097ec2", "1f0009aec0", "3a0009bf0b")
_Q2 = ("2800039f09", "3000031f0e", "1800039f06", "2000031ecb", "3800039ecc")
_LIGHT = "050005ff23c728"
_SYNC = "01000a0b0f2104"
_VOLUME = "0100150b001d04"
_RECONNECT = "reconnect:fault:link_loss"
_SOPHIE = ("sophie", "sophie:fallback", "sophie:named", "sophie:qms2", "sophie:side_alarm")
_FLEX = ("flexirest:standard", "flexirest:fault", "flexirest:qms2")
_MOTION = "auto:motion_flex"
_SLEEP = {
    "A": (*_Q1[2:4], *_Q1[:2], _Q1[4]),
    "B": ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", _Q1[4]),
    "C": (*_Q2[2:4], *_Q2[:2], _Q2[4]),
    "D": (*_Q2[2:4], *_Q2[:2], _Q1[4]),
    "E": ("7600097edc", "7f0009aede", "640009ded9", "6d00090edb", _Q1[4]),
    "F": ("640009ded9", "6d00090edb", "640009ded9", "7f0009aede", _Q1[4]),
    "G": ("640009ded9", "6d00090edb", "7600097edc", "7f0009aede", _Q1[4]),
}


class Trace:
    def __init__(self, snapshot: dict, case: dict, instant: int) -> None:
        wire_store.require_full(case)
        info = case["info"]
        overlay = info["second"] if instant else {}
        self.rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
        self.run = wire_contract.timeline(case, snapshot["chars"], instant)
        self.services = overlay.get("gatt_services", info.get("gatt_services", {}))
        when = snapshot["capture"]["instants"][instant]
        self.utc = datetime.fromisoformat(when["utc"]).replace(tzinfo=UTC)
        self.zone = ZoneInfo(when["zone"])

    def clock(self, at_ms: int) -> str:
        local = (self.utc + timedelta(milliseconds=at_ms)).astimezone(self.zone)
        body = bytes.fromhex(
            f"ffffffff01000111{local:%H%M%S}{local.isoweekday():02d}{local:%y%m%d}"
        )
        return (body + sum(body).to_bytes(2, "little"))[4:].hex()

    def writes(self, name: str) -> list[tuple[int, str]]:
        """Return offsets and tails after the common four FFs, expanding repeats and aliases."""
        start = 0 if name == "background" else self.rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.payload[4:].hex())
            for op in self.run.operations
            if op.command == name and isinstance(op.kind, bool)
        ]

    def rejected(self, name: str, error: str = "ValueError") -> None:
        row = self.rows[name]
        assert row["status"] == "error" and row["error"] == error and row["intended"]
        assert self.writes(name) == []

    def publications(
        self, name: str, trigger: str, reply: str, *, since: int = 0
    ) -> list[tuple[str, object]]:
        """Bind a publication to the specific operation, its callback and its subscription."""
        number, op = next(
            (n, op)
            for n, op in enumerate(self.run.operations, 1)
            if op.at_ms >= since
            and op.command == name
            and (op.kind == trigger or op.payload.hex() == _FF + trigger)
        )
        at = op.at_ms + (7 if isinstance(op.kind, bool) else 0)
        if trigger == "read":
            event = [at, number, "value", _FFE1, reply]
        else:
            subscription = sum(o.kind == "notify" for o in self.run.operations[:number]) - 1
            event = [at, number, "notify", _FFE1, reply, subscription]
        index = self.run.device.index(event) + 1
        return [
            (key, value)
            for time, ordinal, kind, key, value in self.run.published
            if (time, ordinal, kind) == (at, index, "state")
        ]

    def reported(
        self, name: str, trigger: str, reply: str, *, since: int = 0, **expected: object
    ) -> None:
        values = dict(self.publications(name, trigger, reply, since=since))
        assert wire_contract.same_json({key: values[key] for key in expected}, expected)


@pytest.fixture(scope="module", params=(0, 1))
def traces(request: pytest.FixtureRequest) -> dict[str, Trace]:
    snapshot = wire_store.load(family="solace")
    return {
        sid.removeprefix("solace:"): Trace(snapshot, case, request.param)
        for sid, case in snapshot["scenarios"].items()
    }


def test_transport_and_motion_cleanup(traces: dict[str, Trace]) -> None:
    for sid, trace in traces.items():
        sleep = sid.startswith("sleep_sophie:")
        dual = sid in {"sophie", "sleep_sophie:C", "flexirest:qms2", "motion_flex:qms4"}
        panel = sleep or sid.startswith(("sophie", "flexirest:"))
        response = not sleep and sid != "sophie:unreported"
        start_ops = []
        for n, op in enumerate(trace.run.operations, 1):
            assert op.characteristic == _FFE1
            service = trace.services.get(str(n))
            if op.kind in ("read", "notify"):
                start_ops.append(
                    (op.command, op.at_ms - trace.rows[op.command]["at_ms"], op.kind, service)
                )
            else:
                assert op.kind is response and op.payload.startswith(b"\xff" * 4)
                assert service == (_LAST if dual else None)
        subscribe_all = sleep or sid == "motion_flex:qms4"
        services = [_FIRST, _LAST] if dual and subscribe_all else [_LAST if dual else None]
        assert start_ops == [
            (name, offset, kind, service)
            for name in ("connect", _RECONNECT)
            if name in trace.rows
            for offset, kind in ((0, "notify"), (200, "read"))
            if sleep or kind == "notify"
            for service in services
        ]
        assert trace.writes("cover:back_open") == [(0, _UP), (5000 if panel else 5007, _STOP)]
        assert trace.writes("stop:back_open") == [(0, _UP), (300, _STOP), (307, _STOP)]
        assert trace.writes("stop_all") == [(0, _STOP)]
        if panel:
            assert trace.writes("hold_legs_down") == [(0, "050000000796c2"), (1000, _STOP)]
        finite = sid == "solace"
        for end, delay in (("expire", 90 if finite else 2000), ("stop", 40 if finite else 1375)):
            name = f"lease:{end}"
            row = trace.rows[name]
            assert row["call"]["mode"] == ("finite_probe" if finite else "latched")
            assert row["call"]["duration_ms"] == (90 if finite else 1200)
            assert row["call"].get("renew_after_ms") == (None if finite else 800)
            assert row["before_release"] == 1 and row["ended_ms"] == delay
            expected = [(0, _UP if panel or finite else _DOWN), (delay, _STOP)]
            if end == "stop":
                expected.append((delay + 7, _STOP))
            assert trace.writes(name) == expected


def test_name_routes_and_selected_presets(traces: dict[str, Trace]) -> None:
    assert not traces["solace"].run.device
    for sid in (
        "auto:common",
        "homekobo",
        "auto:home_k1",
        "auto:home_k2_q1",
        "auto:home_k2_q2",
        _MOTION,
    ):
        trace = traces[sid]
        name = "background" if sid == "homekobo" else "connect"
        q1 = sid in {"auto:home_k1", "auto:home_k2_q1"}
        queries = _Q1 if q1 else _Q2
        start = 307 if sid == _MOTION else 300
        expected = [(start + n * 507, "0300" + key) for n, key in enumerate(queries)]
        if sid == _MOTION:
            expected = [(300, trace.clock(300)), *expected, (2842, _LIGHT), (3349, _VOLUME)]
        assert trace.writes(name) == expected
        trace.reported(
            name,
            "0300" + queries[0],
            _FF + ("031200aa" if q1 else "0306000a"),
            solace_memory_1_selected=True,
        )
        assert trace.writes("memory_program_1") == [(0, "050000af0a2af7")]
        assert trace.writes("save_and_recall") == [(0, "050000a00a2f07"), (7, "050000a10a2e97")]
        selected_tv = sid in {"auto:home_k1", "auto:common", _MOTION}
        others = sid in {"auto:home_k2_q1", "auto:common", _MOTION}
        assert trace.writes("preset_tv") == [
            (0, "05000051052a93" if selected_tv else "05000000051703")
        ]
        assert trace.writes("preset_zero_g") == [
            (0, "05000091097a96" if others else "05000000091706")
        ]
        assert trace.writes("preset_anti_snore") == [
            (0, "050000f10fd294" if others else "050000000f9704")
        ]
        assert trace.writes("toggle_memory_2") == [
            (0, "050000b00be307" if sid.startswith("auto:home_k2") else "050000bf0be6f7")
        ]
        if sid.startswith("auto:home_k"):
            fourth = "hip" if sid == "auto:home_k1" else "lumbar"
            assert trace.writes(f"cover:{fourth}_open") == [(0, "050000000d16c5"), (5007, _STOP)]
            assert trace.writes(f"massage_circulation_{fourth}") == [(0, "05000500e6468b")]
    traces["auto:home_k1"].reported(
        "connect", "03001600097ec2", _FF + "031200a5", solace_tv_selected=True
    )
    traces["auto:home_k2_q1"].reported(
        "connect", "0300310009cec9", _FF + "031200ab", solace_memory_2_selected=True
    )
    assert traces["auto:home_k2_q1"].writes("memory_program_2") == [(0, "050000bf0be6f7")]
    assert traces["auto:common"].writes("memory_recall_2") == [(0, "050000b10be297")]


def test_sleep_sophie_schedules_and_local_write_echoes(traces: dict[str, Trace]) -> None:
    frames = set()
    for group, queries in _SLEEP.items():
        trace = traces[f"sleep_sophie:{group}"]
        frames.update(op.payload.hex() for op in trace.run.operations if op.kind is False)
        assert trace.writes("connect") == [
            (2000 + 207 * n, "0300" + q) for n, q in enumerate(queries)
        ]
        assert trace.writes("button:sleep_sophie_refresh") == [(0, "0500000000d814")]
        assert "sync_clock" not in trace.rows and "lights_on" not in trace.rows
        reads = [[200, 2, "value", _FFE1, "00aa"]]
        if group == "C":
            reads = [[200, 3, "value", _FFE1, "011f"], [200, 4, "value", _FFE1, "00aa"]]
        assert trace.run.device[: len(reads)] == reads
        assert [200, len(reads), "state", "solace_memory_1_selected", True] in trace.run.published
        if group in "ABCD":
            trace.reported("connect", "0300" + queries[2], "000a", solace_memory_1_selected=True)
        else:
            assert not any(event[2] == "notify" and event[0] < 3000 for event in trace.run.device)
        for name, slot, selected in (
            ("memory_program_1", 1, False),
            ("memory_program_2", 2, True),
            ("save_and_recall", 1, True),
        ):
            at = trace.rows[name]["at_ms"] + 7
            assert not any(event[0] == at for event in trace.run.device)
            count = sum(event[0] < at for event in trace.run.device)
            assert [
                at,
                count,
                "state",
                f"solace_memory_{slot}_selected",
                selected,
            ] in trace.run.published
    assert frames == FROZEN_FRAMES["sleep_sophie"]


def test_saved_and_cleared_positions_and_massage(traces: dict[str, Trace]) -> None:
    for sid in (*_SOPHIE, *_FLEX, *(f"sleep_sophie:{g}" for g in _SLEEP)):
        trace = traces[sid]
        assert trace.writes("memory_recall_1") == [(0, "050000a10a2e97")]
        assert trace.writes("memory_program_1") == [(0, "050000af0a2af7")]
        assert trace.writes("memory_program_2") == [(0, "050000b00be307")]
        assert trace.writes("memory_recall_2") == [(0, "050000b10be297")]
        trace.rejected("recall_after_clear")
        assert trace.writes("save_and_recall") == [(0, "050000a00a2f07"), (7, "050000a10a2e97")]
        sleep = sid.startswith("sleep_sophie:")
        if not sleep:
            trace.reported(
                "memory_program_1",
                "050000af0a2af7",
                _FF + "050000af0a2af7",
                solace_memory_1_selected=False,
            )
            trace.reported(
                "memory_program_2",
                "050000b00be307",
                _FF + "050000b00be307",
                solace_memory_2_selected=True,
            )
            trace.reported(
                "save_and_recall",
                "050000a00a2f07",
                _FF + "050000a00a2f07",
                solace_memory_1_selected=True,
            )
        for name, command, level, key, value in (
            ("massage_head_up", "0500000010d6cc", "011e5698", "sophie_head_level", 1),
            ("massage_foot_up", "0500000012570d", "02211678", "sophie_foot_level", 1),
            ("massage_wave_frequency_up", "0500000014d70f", "0325162b", "sophie_wave", 2),
        ):
            trace.reported(
                name, command, level[:4] if sleep else _FF + "050000" + level, **{key: value}
            )


def test_sophie_support_depends_on_the_report(traces: dict[str, Trace]) -> None:
    silent = traces["sophie:unreported"]
    assert not silent.run.device
    for name in (
        "memory_recall_1",
        "memory_recall_2",
        "lights_on",
        "lights_off",
        *(f"light_level_{n}" for n in range(11)),
        "set_synchro_on",
        "set_synchro_off",
        "program_local_alarm",
    ):
        silent.rejected(name)
        for sid in _SOPHIE:
            assert traces[sid].rows[name]["status"] == "ok"
    flex_vectors = json.loads(
        (Path(__file__).parent / "fixtures/flexirest/vectors.json").read_text()
    )
    flex_frames = {row["expected_bytes"].lower() for row in flex_vectors}
    for sid in (*_SOPHIE, *_FLEX, _MOTION):
        trace = traces[sid]
        frames = (
            flex_frames
            if sid in _FLEX
            else FROZEN_FRAMES["motion_flex" if sid == _MOTION else "sophie"]
        )
        levels = sorted(
            f[8:] for f in frames if f.startswith("ffffffff050000") and f[16:18] == "23"
        )
        assert len(levels) == 11
        trace.reported("connect", _LIGHT, _FF + "05000105", light_level=5)
        assert trace.writes("lights_on") == [(0, levels[10])]
        assert trace.writes("lights_off") == [(0, "050000004b9737" if sid in _FLEX else levels[0])]
        for n, level in enumerate(levels):
            assert trace.writes(f"light_level_{n}") == [(0, level)]
        if sid != _MOTION:
            trace.reported(
                "connect", _SYNC, _FF + "01000a0b01", sophie_sync_supported=True, synchro_mode=True
            )
            trace.reported(
                "set_synchro_on", "0100090b011204", _FF + "0100090b01", synchro_mode=True
            )
            trace.reported(
                "set_synchro_off", "0100090b001104", _FF + "0100090b00", synchro_mode=False
            )
        if sid in _SOPHIE:
            trace.reported(
                "connect",
                "notify",
                _FF + "0100030b00",
                sophie_alarm_supported=True,
                sophie_alarm_enabled=False,
            )
            assert trace.writes("button:sophie_refresh") == [(0, "0500000000d814")]


def test_variant_startup_and_clocks(traces: dict[str, Trace]) -> None:
    for sid in (*_SOPHIE, "sophie:unreported", *_FLEX):
        trace = traces[sid]
        flex = sid in _FLEX
        named = flex or sid in {"sophie:named", "sophie:qms2"}
        schedule = _Q2 if named else _Q1
        for name in ("connect", _RECONNECT):
            if name not in trace.rows:
                continue
            start = trace.rows[name]["at_ms"]
            if flex:
                expected = [(1000, trace.clock(start + 1000)), (1007, _LIGHT), (1500, _SYNC)]
                base = 2300
            else:
                expected = [(500, trace.clock(start + 500)), (1000, _SYNC), (1007, _LIGHT)]
                base = 300
            expected.extend((base + 500 * i, "0300" + q) for i, q in enumerate(schedule))
            assert trace.writes(name) == sorted(expected)
            if sid != "sophie:unreported":
                trace.reported(
                    name,
                    "0300" + schedule[0],
                    _FF + ("0306000a" if named else "031200aa"),
                    solace_memory_1_selected=True,
                )
        assert trace.writes("sync_clock") == [(0, trace.clock(trace.rows["sync_clock"]["at_ms"]))]


def test_motion_flex_alarm_reports_and_reprogramming(traces: dict[str, Trace]) -> None:
    for sid, retained in (
        (_MOTION, "0645008a010401150305"),
        ("motion_flex:qms", "0645008a010601150505"),
        ("motion_flex:qms2", "0730008a01020100d804"),
        ("motion_flex:qms4", "0645008a010501150405"),
    ):
        trace = traces[sid]
        assert trace.writes("button:solace_reapply_alarm") == [(0, "0100021301" + retained)]
        audio = sid != "motion_flex:qms2"
        disabled = "01000213a1000000000003" + ("0000b604" if audio else "0100b704")
        assert trace.writes("disable_alarm") == [(0, disabled)]
        reply = _FF + "01000413" + ("a10000000000030000" if audio else "af0000000000030100")
        updates = trace.publications("disable_alarm", disabled, reply)
        # The next write starts on the same clock tick and clears the just-reported schedule.
        assert [value for key, value in updates if key == "solace_alarm_enabled"] == [False, None]
        assert ("solace_audio_available", audio) in updates
        write = "01000213010645008a010201" + ("150105" if audio else "01ed04")
        assert trace.writes("program_local_alarm") == [(0, write)]
        trace.reported(
            "program_local_alarm", write, _FF + "01000413" + ("1f" if audio else "0f") + write[10:-4],
            solace_alarm_enabled=True,
            solace_alarm_time="06:45",
            solace_alarm_weekdays="1,3,7",
            solace_alarm_mode="memory_1",
            solace_alarm_massage=True,
            solace_alarm_sound="music_5" if audio else "alarm",
        )


def test_alarm_choices_and_readback(traces: dict[str, Trace]) -> None:
    for sid in (*_SOPHIE, *_FLEX):
        trace = traces[sid]
        disabled = "01000213a10000000000030000b604"
        assert trace.writes("disable_alarm") == [(0, disabled)]
        if sid in _FLEX:
            audio = sid == "flexirest:qms2"
            assert trace.rows["program_local_alarm"]["step"] < trace.rows["disable_alarm"]["step"]
            trace.reported(
                "disable_alarm",
                disabled,
                _FF + ("0100030b01" if audio else "0100030b00"),
                sophie_alarm_enabled=False,
                flexirest_alarm_audio=audio,
            )
        else:
            trace.reported(
                "disable_alarm", disabled, _FF + "0100030b00", sophie_alarm_enabled=False
            )
        enabled = {
            "sophie:qms2": "0730008a01020000d704",
            "sophie:side_alarm": "0730008a01040101db04",
            "flexirest:qms2": "07300022010200138204",
            "flexirest:standard": "07300022010201017104",
            "flexirest:fault": "07300022010201017104",
        }.get(sid, "0730008a01020100d804")
        write = "0100021301" + enabled
        reply = _FF + "01000413" + ("1f" if sid == "flexirest:qms2" else "0f") + enabled[:-4]
        assert trace.writes("program_local_alarm") == [(0, write)]
        trace.reported(
            "program_local_alarm",
            write,
            reply,
            sophie_alarm_enabled=True,
            sophie_alarm_time="07:30",
            sophie_alarm_weekdays="1,5" if sid in _FLEX else "1,3,7",
            sophie_alarm_mode="zero_g_left" if sid == "sophie:side_alarm" else "memory_1",
            sophie_alarm_massage=not sid.endswith(":qms2"),
            sophie_alarm_ring=sid
            in {"sophie:side_alarm", "flexirest:standard", "flexirest:fault"},
        )
        if sid.endswith(":qms2"):
            trace.rejected("qms2_alarm_massage")
    traces["sophie:side_alarm"].rejected("memory_alarm")


def test_flexirest_audio_gate_and_motor_fault(traces: dict[str, Trace]) -> None:
    for sid in _FLEX:
        trace = traces[sid]
        audio = sid == "flexirest:qms2"
        status = "1f" if audio else "0f"
        trace.reported(
            "connect",
            trace.clock(1000),
            _FF + "01000413" + status + "0730008a01020100",
            flexirest_alarm_audio=audio,
            sophie_alarm_enabled=True,
        )
        assert trace.writes("button:flexirest_reapply_alarm") == [
            (0, "01000213010730008a01020100d804")
        ]
        trace.reported(
            "button:flexirest_query_fault",
            "03005a0002fed2",
            _FF + "030460090014",
            flexirest_fault="Back: Motor overload",
        )
        if not audio:
            for name in (
                "solace_music_off",
                "solace_music_toggle",
                "solace_music_1",
                "solace_volume_5",
            ):
                trace.rejected(name, "ServiceValidationError")
            assert not any(op.payload.hex() == _FF + _VOLUME for op in trace.run.operations)
    for sid in ("flexirest:qms2", _MOTION):
        trace = traces[sid]
        initial = "connect" if sid == _MOTION else "background"
        trace.reported(initial, _VOLUME, _FF + "0100150b02", solace_audio_volume=2)
        assert trace.writes("solace_music_toggle") == [(0, "0100130bff1a05")]
        assert trace.writes("solace_music_off") == [(0, "0100130b001b04")]
        for n in range(1, 6):
            assert trace.writes(f"select:solace_music_track={n}") == [
                (0, f"0100130b0{n}{27 + n:02x}04")
            ]
        for level in range(1, 6):
            frame = f"0100140b0{level}{28 + level:02x}04"
            command = f"solace_volume_{level}"
            assert trace.writes(command) == [(0, frame), (7, _VOLUME)]
            trace.reported(command, _VOLUME, _FF + f"0100150b0{level}", solace_audio_volume=level)


def test_link_loss_during_latched_move(traces: dict[str, Trace]) -> None:
    for sid in ("sophie:fallback", "sleep_sophie:C", "flexirest:qms2"):
        trace = traces[sid]
        lost = trace.rows["fault:link_loss"]
        again = trace.rows[_RECONNECT]
        assert trace.writes("fault:link_loss") == [(0, _UP)]
        assert [
            lost["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.run.device
        assert again["at_ms"] == lost["at_ms"] + lost["elapsed_ms"] == lost["at_ms"] + 1000
        assert again["call"]["first_handle"] == 257
        handles = [258] if sid == "sophie:fallback" else [258, 260]
        assert again["handles"] == [[handle, _FFE1] for handle in handles]
        # FlexiRest's detached volume query owns the first seven milliseconds of this move.
        delay = 7 if sid == "flexirest:qms2" else 0
        assert trace.writes("after_reconnect:move") == [(delay, "050000000796c2"), (1000, _STOP)]
        for preset, recall, clear in (
            ("tv", "05000051052a93", "0500005f052ef3"),
            ("zero_g", "05000091097a96", "0500009f097ef6"),
            ("anti_snore", "050000f10fd294", "050000ff0fd6f4"),
        ):
            assert trace.writes("recall_and_clear:" + preset) == [(0, recall), (7, clear)]
        assert trace.writes("clear_memory_2") == [(0, "050000bf0be6f7")]
        if sid != "sleep_sophie:C":
            trace.reported(_RECONNECT, _SYNC, _FF + "01000a0b00", synchro_mode=False)
            trace.reported(_RECONNECT, _LIGHT, _FF + "0500010a", light_level=10)
    sophie = traces["sophie:fallback"]
    sophie.reported(
        _RECONNECT,
        "0300310009cec9",
        _FF + "031200ab",
        solace_memory_2_selected=True,
        solace_tv_selected=True,
    )
    sleep = traces["sleep_sophie:C"]
    sleep.reported(_RECONNECT, "read", "011e", sophie_head_level=1)
    sleep.reported(_RECONNECT, "03001800039f06", "0005", solace_tv_selected=True)
    assert sleep.writes("repeat_massage_timer") == [(0, "050000001656ce"), (7, "050000001cd6c9")]
    start = sleep.rows["repeat_massage_timer"]["at_ms"]
    assert [
        (at - start, value)
        for at, _, _, key, value in sleep.run.published
        if at >= start and key == "massage_timer"
    ] == [(7, 10), (14, 0)]
    flex = traces["flexirest:qms2"]
    flex.reported(
        "background",
        _VOLUME,
        _FF + "0100150b05",
        since=flex.rows[_RECONNECT]["at_ms"],
        solace_audio_volume=5,
    )
    assert flex.writes("background") == [
        (4800, _VOLUME),
        (flex.rows[_RECONNECT]["at_ms"] + 4800, _VOLUME),
    ]
    flex.reported(
        _RECONNECT,
        flex.clock(flex.rows[_RECONNECT]["at_ms"] + 1000),
        _FF + "010004131f0730002201020013",
        flexirest_alarm_audio=True,
        sophie_alarm_weekdays="1,5",
    )
    assert flex.writes("after_reconnect:reapply_alarm") == flex.writes("program_local_alarm")


def test_receiver_rejects_unreleased_motion_and_wrong_query_family() -> None:
    route = Route("solace", "sophie", "arbitrary", {}, {"ble_device_name": "QMS-MQ-1520"})
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed
    replies = []

    def notify(uuid: str, payload: bytes) -> None:
        replies.append((uuid, payload.hex()))

    def write(frame: str) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(_FF + frame), 0, notify)

    with pytest.raises(ValueError, match="characteristic"):
        bed.respond("write", _FIRST, bytes.fromhex(_FF + _UP), 0, notify)
    with pytest.raises(ValueError, match="unexpected Solace query"):
        write("03002800091f0e")
    write("03002800039f09")
    write(_UP)
    with pytest.raises(ValueError, match="D700"):
        bed.respond("before", "", b"", 0, notify)
    with pytest.raises(ValueError, match="D700"):
        write("0500000000d814")
    write(_STOP)
    write("0500000000d814")
    assert replies == [(_FFE1, _FF + "0306000a")]
    with pytest.raises(ValueError, match="time frame"):
        write("01000213010730008a01020100d805")


@pytest.mark.parametrize(
    ("variant", "name", "query", "reply"),
    [
        ("sleep_sophie", "kq-MQ", "03001800039f06", "0005"),
        ("sophie", "qms-MQ-1520", "03002800091f0e", "ffffffff031200aa"),
    ],
)
def test_query_group_keeps_name_case(variant: str, name: str, query: str, reply: str) -> None:
    recipe = build(
        Route(
            "solace", variant, "same label", {}, {"ble_device_name": name}, {"saved_slots": [5, 10]}
        )
    )
    assert recipe is not None
    messages = []
    recipe.bed.respond(
        "write",
        _FFE1,
        bytes.fromhex(_FF + query),
        0,
        lambda uuid, data: messages.append((uuid, data.hex())),
    )
    assert messages == [(_FFE1, reply)]


def test_missing_report_is_only_an_expected_rejection_on_the_silent_bed() -> None:
    row = wire_store.load(family="solace")["scenarios"]["solace:sophie:unreported"]["commands"][
        "lights_on"
    ]
    for silent in (True, False):
        recipe = build(Route("solace", "sophie", "same label", {}, {}, {"reports": not silent}))
        assert recipe is not None
        intended = recipe.bed.intended
        reason = intended("lights_on", "ValueError", row["detail"], declared=True)
        assert reason == (row["intended"] if silent else None)
        assert intended("lights_on", "ValueError", "different error", declared=True) is None
        assert intended("lights_on", "ValueError", row["detail"], declared=False) is None


async def test_replay_uses_the_reported_selection() -> None:
    snapshot = wire_store.load(family="solace")
    sid = "solace:auto:home_k1"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    events = snapshot["scenarios"][sid]["info"]["device"]
    tv = next(event for event in events if event[4] == _FF + "031200a5")
    tv[4] = _FF + "031200a9"  # Valid Zero G selection in place of TV.
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command preset_zero_g write" in failures[sid]
