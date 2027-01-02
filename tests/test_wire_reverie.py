"""Frozen command examples and replay checks for the Reverie routes."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import _pairlink as pairlink
from scripts.wire_beds.reverie import Service108

PLC_CHAR = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
PAIRLINK_CHAR = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
PAIRLINK_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
PAIRLINK_LOGIN = bytes.fromhex("021968fccf83d25e0e70c9f4e3ac2fb729b4")
PAIRLINK_HEAD_UP = bytes.fromhex("06ffffffff20b8abb7ebe90ad638109bf63bb25df787")


@pytest.mark.parametrize(
    ("sid", "with_response"),
    [
        ("mattress1st", True),
        ("mattress1st:without-response", False),
        ("reverie_remote", False),
    ],
)
def test_legacy_remote_writes(sid: str, with_response: bool) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    # Mattress1st Remote E08–E12 and Reverie Remote E06–E08.
    for command, frame in {
        "preset_anti_snore": "551643",
        "memory_recall_1": "551144",
        "memory_program_1": "552174",
        "lights_toggle": "5555",
        "light_level_0": "555a00f4",
    }.items():
        assert [op for op in trace.operations if op.command == command] == [
            wire_contract.Operation(
                case["commands"][command]["at_ms"],
                command,
                PLC_CHAR,
                with_response,
                bytes.fromhex(frame),
            )
        ]
    assert not trace.device
    if sid == "mattress1st":
        probe = case["commands"]["probe:blocked_hold"]
        assert probe["error"] == "BedNotConnectedError"
        assert probe["intended"]
        assert not probe.get("writes")
        assert "lease:expire" not in case["commands"]
        assert "lease:stop" not in case["commands"]


@pytest.mark.parametrize("sid", ["serta_motion_signature", "serta_motion_signature:write"])
def test_serta_two_way_and_wake_timing(sid: str) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        assert trace.device
        writes = [op for op in trace.operations if op.command == "probe:wake_up"]
        assert all(op.characteristic == PLC_CHAR and op.kind == sid.endswith(":write") for op in writes)
        # Each simulated write settles in 7 ms. The two lifts and auto-off follow
        # the preceding completed stage by 2 s, 30 s and the selected 3 s.
        assert [(op.at_ms - writes[0].at_ms, op.payload.hex()) for op in writes] == [
            (0, "55530503"), (7, "55540504"), (2014, "5551191d"), (32021, "55520a0d"),
            (35028, "550550"), (35035, "553560"),
        ]


def test_skye_turning_off_without_light_feedback() -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["skye_nightstand:two"]
    light = "db8010a0-f324-29c3-38d1-85c0c2e86885"
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for command in ("lights_toggle", "lights_off"):
            write, read = [
                op for op in trace.operations
                if op.command == command and op.characteristic == light
            ]
            assert write.kind is True and write.payload == b"\0"
            assert read.kind == "read"
            assert [
                kind for _, trigger, kind, uuid, *_ in trace.device
                if uuid == light and trace.operations[trigger - 1].command == command
            ] == ["read_error"]
            states = {
                key: value for at_ms, _, _, key, value in trace.published
                if at_ms == read.at_ms
            }
            assert states["light_level"] == 0
            assert states["under_bed_lights_on"] is False


@pytest.mark.parametrize(
    ("instant", "first", "last"),
    [(0, "023b2f", "032c23"), (1, "032b38", "041c2c")],
)
def test_skye_reload_uses_local_time_and_keeps_routine_in_one_slot(
    instant: int, first: str, last: str
) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["skye_nightstand:firmware_1_0"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = [op for op in trace.operations if op.command == "reload_alarms"]
    # At 684.926 s into each capture, count down to 06:15:17 and 07:00:05.
    # Slot 13 has no motion. Firmware 1.0 waits four seconds for slot 14.
    assert all(op.kind is True for op in writes)
    assert [
        (op.at_ms - writes[0].at_ms, op.characteristic[4:8], op.payload.hex()) for op in writes
    ] == [
        (0, "10c0", "02"),
        (7, "10d0", f"8c190a040503{first}00"),
        (14, "10c0", f"01030c00{first}00"),
        (4000, "10d0", f"8e190a040503{last}00"),
        (4007, "10c0", f"01030e00{last}00"),
        (4014, "10d0", f"8e0000000000{last}00"),
        (4021, "10c0", f"01030e00{last}00"),
    ]


@pytest.mark.parametrize(
    ("sid", "characteristic", "start", "stop", "renewable"),
    [
        ("mattress1st:without-response", PLC_CHAR, "550154", "55ffaa", True),
        ("reverie_remote", PLC_CHAR, "550154", "55ffaa", True),
        ("serta_motion_signature", PLC_CHAR, "550154", "55ffaa", True),
        ("serta_motion_signature:write", PLC_CHAR, "550154", "55ffaa", True),
        ("reverie", PLC_CHAR, "550154", "55ffaa", True),
        *(("skye_nightstand:108" + suffix, PLC_CHAR, "550154", "55ffaa", True)
          for suffix in ("", ":old", ":115")),
        *(("skye_nightstand" + suffix, "db801021-f324-29c3-38d1-85c0c2e86885", "01", "00", True)
          for suffix in ("", ":two", ":pillow", ":dual", ":firmware_1_0")),
        ("reverie_nightstand", "db801021-f324-29c3-38d1-85c0c2e86885", "01", "00", False),
        (
            "reverie_pairlink",
            PAIRLINK_CHAR,
            PAIRLINK_HEAD_UP.hex(),
            "06ffffffff20dd15ba13ab3662ba68c407ac10526672",
            False,
        ),
    ],
)
def test_expiry_and_stop_cleanup(
    sid: str,
    characteristic: str,
    start: str,
    stop: str,
    renewable: bool,
) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        for end, release_ms in (
            ("expire", 2000 if renewable else 150),
            ("stop", 1375 if renewable else 100),
        ):
            name = f"lease:{end}"
            row = case["commands"][name]
            assert row["call"]["mode"] == ("latched" if renewable else "finite_probe")
            assert row["call"].get("renew_after_ms") == (800 if renewable else None)
            assert row["before_release"] == 1
            if not renewable:
                # Expiry and STOP both end the 200 ms hold early.
                assert row["ended_ms"] == release_ms
            writes = [
                op
                for op in trace.operations
                if op.command == name and op.characteristic == characteristic
            ]
            frames = [op.payload.hex() for op in writes]
            assert frames[:2] == [start, stop]
            assert frames.count(start) == 1
            # Mattress1st recognizes its own cleanup in the scheduler STOP.
            repeated = end == "stop" and sid != "mattress1st:without-response"
            assert frames.count(stop) == (2 if repeated else 1)
            assert writes[1].at_ms - writes[0].at_ms == release_ms
            if sid == "reverie_pairlink" and end == "stop":
                assert [
                    pairlink._unwrap(op.payload, bytes.fromhex("10203040"))[10:].hex()
                    for op in writes[3:]
                ] == [
                    "01060000",
                    "01090000",
                ]


@pytest.mark.parametrize(
    ("sid", "characteristic", "payload", "position"),
    [
        ("reverie", PLC_CHAR, "55512a2e", 25.2),
        ("reverie_nightstand", "db801041-f324-29c3-38d1-85c0c2e86885", "2a", 42.0),
        ("reverie_pairlink", PAIRLINK_CHAR, "01012a00", 42.0),
    ],
)
def test_nightstand_position_vector_and_publication(
    sid: str,
    characteristic: str,
    payload: str,
    position: float,
) -> None:
    snapshot = wire_store.load(family="reverie")
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    # Nightstand 002 P1, P2 and P4 head position vectors.
    [(ordinal, write)] = [
        (i, op)
        for i, op in enumerate(trace.operations, 1)
        if op.command == "probe:head_position_42"
    ]
    assert write.characteristic == characteristic
    assert write.kind is (sid != "reverie_pairlink")
    data = (
        pairlink._unwrap(write.payload, bytes.fromhex("10203040"))[10:]
        if sid == "reverie_pairlink"
        else write.payload
    )
    assert data == bytes.fromhex(payload)
    [sample] = [i for i, event in enumerate(trace.device, 1) if event[1] == ordinal]
    assert [
        value
        for _, consumed, kind, key, value in trace.published
        if consumed == sample and kind == "position" and key == "back"
    ] == [pytest.approx(position)]


async def test_service108_reports_motion_and_stops() -> None:
    from tests.hold_lease_wire import virtual_clock

    bed = Service108(feedback=True)
    notify = Mock()
    with virtual_clock():
        bed.respond("write", PLC_CHAR, bytes.fromhex("550154"), 0, notify)
        await asyncio.sleep(0.45)
        readings = [call.args[1][2:6] for call in notify.call_args_list]
        bed.respond("write", PLC_CHAR, bytes.fromhex("55ffaa"), 450, notify)
        assert readings == [bytes((head, 19, 3, 2)) for head in (28, 32, 36)]
        notify.assert_called_with(PLC_CHAR, bytes.fromhex("000025130302000000"))
        count = notify.call_count
        await asyncio.sleep(0.4)
        assert notify.call_count == count
        with pytest.raises(ValueError, match="XOR"):
            bed.respond("write", PLC_CHAR, bytes.fromhex("55512a2f"), 850, notify)


async def test_pairlink_login_rejects_wrong_and_stale_proofs() -> None:
    # Frozen Nightstand union-repair-005 vectors RVA010 and RVA012.
    bed = pairlink.Pairlink()
    notify = Mock()
    bed.respond("subscribe", PAIRLINK_NOTIFY, b"", 0, notify)
    notify.assert_called_once_with(
        PAIRLINK_NOTIFY, bytes.fromhex("011911fc0c91bf2b3592f6c8d40c905c2023")
    )
    bed.respond("write", PAIRLINK_CHAR, PAIRLINK_LOGIN[:-1] + b"\x00", 7, notify)
    assert notify.call_count == 1
    with pytest.raises(ValueError, match="before login"):
        bed.respond("write", PAIRLINK_CHAR, PAIRLINK_HEAD_UP, 14, notify)
    bed.respond("write", PAIRLINK_CHAR, PAIRLINK_LOGIN, 21, notify)
    notify.assert_called_with(PAIRLINK_NOTIFY, bytes.fromhex("023108"))
    with pytest.raises(ValueError, match="joined"):
        bed.respond("write", PAIRLINK_CHAR, PAIRLINK_HEAD_UP, 28, notify)
    bed.respond("write", PAIRLINK_CHAR, bytes.fromhex("0120"), 35, notify)
    bed.respond("write", PAIRLINK_CHAR, PAIRLINK_HEAD_UP, 42, notify)
    assert bed.speed == [1, 0, 0]
    bed.respond("disconnect", "-", b"", 49, notify)
    bed.respond("subscribe", PAIRLINK_NOTIFY, b"", 56, notify)
    count = notify.call_count
    bed.respond("write", PAIRLINK_CHAR, PAIRLINK_LOGIN, 63, notify)
    assert notify.call_count == count
    assert not bed.logged_in


@pytest.mark.parametrize("instant", [0, 1])
def test_nightstand_brightness_and_rgb_agree_after_power_changes(instant: int) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["reverie_nightstand"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert [op.payload for op in trace.operations if op.command == "probe:on"] == [b"\x31"]
    for name, level, color in (
        ("read_light_state", 0, "15254a"),
        ("probe:read_off", 0, "ff8000"),
        ("probe:read_on", 49, "ff8000"),
    ):
        reads = [
            (i, at, frame)
            for i, (at, trigger, kind, _, frame, *_) in enumerate(trace.device, 1)
            if kind == "value"
            and isinstance(trigger, int)
            and trace.operations[trigger - 1].command == name
        ]
        assert [frame for _, _, frame in reads[:2]] == [f"{level:02x}", f"01{level:02x}{color}"]
        index, time, _ = reads[-1]
        states = [
            (key, value) for at, i, _, key, value in trace.published if i == index and at == time
        ]
        assert [v for k, v in states if k == "under_bed_lights_on"] == [bool(level)] * 2
        assert [v for k, v in states if k == "light_level"] == [level]


def test_service108_light_probe_only_sends_the_led_diagnostic() -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["reverie"]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        [(i, packet)] = [
            (i, op.payload)
            for i, op in enumerate(trace.operations, 1)
            if op.command == "lights_toggle"
        ]
        assert packet.hex() == "555b000e"
        [(index, frame)] = [
            (j, payload)
            for j, (_, trigger, _, _, payload, *_) in enumerate(trace.device, 1)
            if trigger == i
        ]
        assert len(bytes.fromhex(frame)) == 9
        assert not any(
            "light" in key for _, consumed, _, key, _ in trace.published if consumed == index
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_pairlink_dirty_bits_trigger_all_queries_on_each_connection(instant: int) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["reverie_pairlink"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    for name, session in (("connect", "10203040"), ("reconnect:fault:link_loss", "10203041")):
        frames = [
            pairlink._unwrap(op.payload, bytes.fromhex(session))[10:]
            for op in trace.operations
            if op.command == name and op.payload.startswith(b"\x06")
        ]
        assert frames[:2] == [bytes.fromhex("01a80000"), bytes.fromhex("01a90000")]
        assert frames[2:] == [bytes((1, 0xA7, 0x20, x)) for x in (1, 2, 3, *range(5, 15), 17)]


@pytest.mark.parametrize("instant", [0, 1])
def test_pairlink_attributes_same_tick_positions_to_each_axis(instant: int) -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["reverie_pairlink"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    reports = [
        (index, pairlink._unwrap(bytes.fromhex(data), bytes.fromhex("10203040"))[10:])
        for index, (_, trigger, kind, _, data, *_) in enumerate(trace.device, 1)
        if kind == "notify" and trace.operations[trigger - 1].command == "preset_zero_g"
    ]
    assert [frame for _, frame in reports] == [
        bytes((2, 0xA7, axis, level)) for axis, level in ((1, 38), (2, 29), (3, 36))
    ]
    for (source, frame), key in zip(
        reports, ("back_position", "legs_position", "lumbar_position"), strict=True
    ):
        # The bed counts lumbar down from 100.
        shown = 100 - frame[-1] if key == "lumbar_position" else frame[-1]
        assert [trace.device[source - 1][0], source, "state", key, shown] in trace.published
    for probe in ("neck_up", "preset_tv", "massage_toggle"):
        row = case["commands"][probe]
        assert row["status"] == "unsupported" and row["intended"] and not row.get("inputs")


def test_pairlink_reconnect_and_response_driven_clock_query() -> None:
    snapshot = wire_store.load(family="reverie")
    case = snapshot["scenarios"]["reverie_pairlink"]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    fault = "fault:link_loss"
    reconnect = f"reconnect:{fault}"
    assert case["commands"][fault]["intended"]
    assert case["commands"][reconnect]["status"] == "ok"
    assert case["commands"][reconnect]["handles"] == [[258, PAIRLINK_NOTIFY], [259, PAIRLINK_CHAR]]
    [(interrupted, ended)] = case["info"]["interrupted_writes"]
    assert trace.operations[interrupted - 1].command == fault
    assert [event for event in trace.device if event[2] == "disconnect"] == [
        [ended - 4, f"before:{fault}", "disconnect", "-", "", "link_loss"]
    ]
    login, relogin = [op.payload for op in trace.operations if op.payload.startswith(b"\x02\x19")]
    assert login == PAIRLINK_LOGIN
    assert relogin != login
    assert [op.payload for op in trace.operations if op.command == "probe:after_reconnect"] == [
        bytes.fromhex("06ffffffff20dd15ba12ab3662bb68c407ad10526673")
    ]
    # The SDK asks for a time baseline. A response schedules the next query 5 s later.
    first, second = [op.at_ms for op in trace.operations if op.payload == b"\x01\x1a"]
    assert second - first == 5007
    responses = [
        (at, payload) for at, _, _, _, payload, *_ in trace.device if payload.startswith("021a")
    ]
    assert responses == [(first + 7, "021a05000000"), (second + 7, "021a0a000000")]
    assert not case["info"]["time_controls"]


def test_replay_detects_a_different_position_and_wrong_home(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = wire_store.load(family="reverie")
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, require_full=True)) == {}
        cases = snapshot["scenarios"]
        cases["reverie"]["info"]["device"][0][4] = "00001d130302000000"
        # Still a valid AES block, but its Home ID differs from the configured one.
        wrong_home = pairlink._block(b"LOGINKEY", bytes.fromhex("bf15000010203040aaaaaaaaaaaaaaaa"))
        cases["reverie_pairlink"]["info"]["device"][0][4] = "0119" + wrong_home.hex()
        mismatches = runner.run(
            wire.replay(snapshot, ["reverie", "reverie_pairlink"], require_full=True)
        )
        assert set(mismatches) == {"reverie", "reverie_pairlink"}
    forbidden.assert_not_called()
