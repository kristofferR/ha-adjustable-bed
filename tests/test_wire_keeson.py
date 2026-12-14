"""Independent literals and parser checks for the calibrated Keeson receiver."""

from __future__ import annotations

import asyncio
from copy import deepcopy

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.keeson import build

_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_BASE_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_UART_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="keeson")


def _run(snapshot: dict, sid: str, instant: int) -> wire_contract.Timeline:
    return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)


@pytest.mark.parametrize(
    "sid, command, characteristic, response, literal",
    [
        # The literal rows are from each named app's own sealed report. The WWR
        # branch and FFE/UART distinction are separate assertions from the bytes.
        ("axis", "head_up", _UART_TX, True, "040200000001"),
        ("betterliving2:p1:2", "head_up", _FFE9, True, "e5fe160000000105"),
        (
            "betterliving2:p2:2",
            "probe:enabled_alarm",
            _FFE9,
            True,
            "ed8003071ebe1100000000000000009b",
        ),
        ("betterliving2:p3:2", "probe:enabled_alarm", _UART_TX, True, "0705be05071e000100"),
        ("comfortbase:accord", "head_up", _FFE9, True, "e6fe16010000000004"),
        ("dunlopillo:d1", "head_up", _FFE9, False, "e5fe160100000005"),
        (
            "dynasty_base_a:p2:20",
            "head_up",
            "62741525-52f9-8864-b1ab-3b3a8d65950b",
            False,
            "040200000001",
        ),
        ("enso:3", "head_up", _FFE9, True, "e5fe160100000005"),
        ("ergoguest", "head_up", _UART_TX, False, "aa03000a00040101000000f9f355"),
        ("ergosportive:hardware221", "head_up", _UART_TX, True, "aa03000a00040101000000f9f355"),
        ("gardaflex", "head_up", _FFE9, True, "e5fe160100000005"),
        ("jalon", "head_up", _UART_TX, False, "05020000000100"),
        ("jalon:p2", "head_up", _FFE9, False, "e6fe16010000000004"),
        ("jd_jingzao:plus", "head_up", _UART_TX, True, "04020000000100"),
        ("junasleep:b", "head_up", _FFE9, True, "e5fe160100000005"),
        ("keeson:adjustable_lite:props_wwr", "head_up", _UART_TX, False, "040200000001"),
        ("keeson:comfortfurniture", "back_up", _FFE9, False, "e5fe160000000105"),
        ("keeson:restonic_a:props_wwr", "head_up", _FFE9, False, "e5fe160100000005"),
        ("keeson:sialiy", "back_up", _FFE9, True, "e5fe160000000105"),
        ("keeson:simon_li:props_write", "head_up", _FFE9, True, "e5fe160000000402"),
        ("kingkoil", "head_up", _UART_TX, True, "040200000001"),
        ("konfurt:2:no_response", "head_up", _FFE9, False, "e6fe16010000000004"),
        ("luffabenzpro3", "head_up", _FFE9, False, "e5fe160000000105"),
        ("movita", "set_alarm:weekdays", _FFE9, False, "ed8003061ebe0d0000000000000000a0"),
        ("ormatek:okin24:lite:nordic", "head_up", _UART_TX, False, "05020000000100"),
        ("powersbedding:p2_uart", "head_up", _UART_TX, False, "e6fe16010000000004"),
        ("sherwood", "head_up", _FFE9, True, "e5fe160100000005"),
        ("sleep_assist_pro", "head_up", _UART_TX, True, "aa03000a00040101000000f9f355"),
        ("smartrest", "head_up", _FFE9, True, "e5fe160000000105"),
        ("soflier", "head_up", _FFE9, True, "e5fe160100000005"),
        ("somos:e", "lease:expire", _UART_TX, True, "05020000000100"),
        ("symphony_sleep:400E:box2", "probe:enabled_alarm", _UART_TX, True, "0705ff020645000100"),
        ("tempur_china", "head_up", _FFE9, False, "e5fe160100000005"),
        ("titan_enso", "head_up", _FFE9, True, "e5fe160100000005"),
        ("yamada:p2", "head_up", _FFE9, True, "05020000000100"),
    ],
)
def test_app_local_literal_on_selected_gatt_role(
    snapshot: dict,
    sid: str,
    command: str,
    characteristic: str,
    response: bool,
    literal: str,
) -> None:
    expected = bytes.fromhex(literal)
    for instant in (0, 1):
        writes = [op for op in _run(snapshot, sid, instant).operations if op.command == command]
        assert any(
            op.payload == expected and op.characteristic == characteristic and op.kind is response
            for op in writes
        )


@pytest.mark.parametrize(
    ("sid", "move", "release"),
    [
        ("axis", "040200000001", None),
        ("jd_jingzao", "04020000000100", "04020000000000"),
        ("keeson:restonic_a", "e5fe160100000005", "e5fe160000000006"),
        ("symphony_sleep:400E:box2", "05020000000100", "05020000000000"),
    ],
)
def test_renewed_stream_stops_and_releases_as_its_app_requires(
    snapshot: dict,
    sid: str,
    move: str,
    release: str | None,
) -> None:
    for instant in (0, 1):
        timeline = _run(snapshot, sid, instant)
        for end, deadline in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            ops = [op for op in timeline.operations if op.command == name]
            row = snapshot["scenarios"][sid]["commands"][name]
            assert row["ended_ms"] == deadline
            assert row["call"]["renew_after_ms"] == 800
            motion = [op for op in ops if op.payload.hex() == move]
            assert motion and motion[-1].at_ms - row["at_ms"] >= 1200
            assert ops[0] == motion[0]
            if release is None:
                assert ops == motion
                assert motion[-1].at_ms - row["at_ms"] < deadline
            else:
                assert ops[-1].payload.hex() == release
                assert ops[-1].at_ms - row["at_ms"] >= deadline


@pytest.mark.parametrize("sid", ["askona", "askona:element"])
def test_askona_one_shot_cancels_the_pending_write_without_stop(
    snapshot: dict,
    sid: str,
) -> None:
    case = snapshot["scenarios"][sid]
    for instant in (0, 1):
        timeline = _run(snapshot, sid, instant)
        overlay = case["info"]["second"] if instant else {}
        row = overlay.get("commands", {}).get("lease:stop", case["commands"]["lease:stop"])
        assert row["call"]["cancel_only"] is True
        assert row["ended_ms"] == 2
        writes = [
            (index, op)
            for index, op in enumerate(timeline.operations, 1)
            if op.command == "lease:stop"
        ]
        ((index, command),) = writes
        assert command.payload == bytes.fromhex("e5fe170000000005")
        interrupted = overlay.get("interrupted_writes", case["info"]["interrupted_writes"])
        assert [index, command.at_ms + 2] in interrupted
        assert case["commands"]["stop_all"]["intended"]
        assert not any(event[1] == index for event in timeline.device)


def test_askona_feedback_drives_the_steps_and_stops_within_the_finite_probe(snapshot: dict) -> None:
    sid = "askona:180x200"
    for instant in (0, 1):
        run = _run(snapshot, sid, instant)
        for command, axis, key, target in (
            ("position_back_32", "back", "e5fe160200000004", 32),
            ("position_legs_11", "legs", "e5fe1608000000fe", 11),
        ):
            times = [op.at_ms for op in run.operations if op.command == command]
            assert times
            assert all(op.payload.hex() == key for op in run.operations if op.command == command)
            positions = [
                event[4]
                for event in run.published
                if times[0] <= event[0] <= times[-1] + 7 and event[2:4] == ["position", axis]
            ]
            assert positions and positions[-1] <= target + 1
        assert all(
            op.payload.hex() == "e5fe160200000004"
            for op in run.operations
            if op.command in {"lease:expire", "lease:stop"}
        )


@pytest.mark.parametrize(
    "instant, clock", [(0, "e780017e00020304050b"), (1, "e780017e0610021338b6")]
)
def test_yamada_keeps_the_other_slot_across_clock_and_alarm_readback(
    snapshot: dict,
    instant: int,
    clock: str,
) -> None:
    run = _run(snapshot, "yamada", instant)
    assert [
        op.payload.hex() for op in run.operations if op.command == "connect" and op.kind is True
    ] == [clock]
    assert [op.payload.hex() for op in run.operations if op.command == "probe:enabled_alarm"] == [
        "ed8003071ebe0d082dff0f000000005c",
        "e180039b",
    ]
    assert any(row[4] == "ed8003071ebe0d082dff0f" for row in run.device)
    state = {row[3]: row[4] for row in run.published if row[2] == "state"}
    assert state["yamada_alarm_1"] == state["yamada_alarm_2"] == "on"
    assert (state["yamada_hour_1"], state["yamada_minute_1"], state["yamada_week_1"]) == (
        7,
        30,
        190,
    )
    assert (state["yamada_hour_2"], state["yamada_minute_2"], state["yamada_week_2"]) == (
        8,
        45,
        255,
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_readback_is_published_after_the_query(snapshot: dict, instant: int) -> None:
    run = _run(snapshot, "symphony_sleep:400E:box2", instant)
    (set_alarm,) = [
        op for op in run.operations if op.payload == bytes.fromhex("0705ff020645000100")
    ]
    assert any(
        time > set_alarm.at_ms and key == "symphony_alarm_time" and value == "06:45"
        for time, _, kind, key, value in run.published
        if kind == "state"
    )
    assert any(row[4] == "000c0000ff0206450001" for row in run.device)


@pytest.mark.parametrize(
    "instant,expected",
    [(0, "2026-01-02T03:06:32.850000+00:00"), (1, "2026-07-15T20:37:23.850000+00:00")],
)
def test_json_timer_publication_uses_the_frozen_utc_clock(
    snapshot: dict,
    instant: int,
    expected: str,
) -> None:
    run = _run(snapshot, "ergo_wellness", instant)
    deadline = next(
        row[4] for row in run.published if row[3] == "ergo_wellness_circulation_ends" and row[4]
    )
    assert deadline == {"iso": expected}


@pytest.mark.parametrize("instant", [0, 1])
def test_sleep_assist_pro_reads_back_an_enabled_wake_in_the_first_record(
    snapshot: dict,
    instant: int,
) -> None:
    run = _run(snapshot, "sleep_assist_pro", instant)
    records = [row[4] for row in run.published if row[3] == "legacy_alarm_records"]
    assert records == [
        [
            {"action_code": 16, "enabled": True, "hour": 7, "minute": 30, "week_mask": 62},
            None,
            None,
            None,
            None,
            None,
        ]
    ]


def test_model_refuses_wrong_att_role_and_single_byte_checksum_mutation() -> None:
    layout = {"services": {_BASE_SERVICE: [_FFE9], "0000ffe0-0000-1000-8000-00805f9b34fb": [_FFE4]}}
    recipe = build(Route("keeson", "restonic_a", "renamed case", layout, {}))
    assert recipe is not None
    bed = recipe.bed
    valid = bytes.fromhex("e5fe160100000005")

    def silent(_uuid: str, _frame: bytes) -> None:
        raise AssertionError("Restonic BT has no write acknowledgment")

    assert bed.respond("write", _FFE9, valid, 0, silent) == b""
    with pytest.raises(ValueError, match="unexpected restonic_a write"):
        bed.respond("write", _FFE4, valid, 0, silent)
    with pytest.raises(ValueError, match="invalid e5le key"):
        bed.respond("write", _FFE9, valid[:-1] + b"\x04", 0, silent)


def test_replay_detects_an_older_valid_alarm_report(snapshot: dict) -> None:
    sid = "yamada"
    case = deepcopy(snapshot["scenarios"][sid])
    sample = {**snapshot, "scenarios": {sid: case}}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(sample)) == {}
        updated = next(row for row in case["info"]["device"] if row[4] == "ed8003071ebe0d082dff0f")
        updated[4] = "ed800300000000082dff0f"
        assert sid in runner.run(wire_snapshot.replay(sample))


@pytest.mark.parametrize(
    "mode,expected", [(b"\x04\x02\x00\x00\x00\x01", True), (b"\x04\x02\x00\x00\x00\x01\x00", False)]
)
def test_axis_and_jingzao_have_distinct_key_lengths(mode: bytes, expected: bool) -> None:
    layout = {"services": {_UART_SERVICE: [_UART_TX, _UART_RX]}}
    axis = build(Route("axis", None, "renamed case", layout, {"product_type": "mancini"}))
    jingzao = build(Route("jd_jingzao", None, "renamed case", layout, {"product_type": "104"}))
    assert axis is not None and jingzao is not None
    accepts, rejects = (axis.bed, jingzao.bed) if expected else (jingzao.bed, axis.bed)
    assert accepts.respond("write", _UART_TX, mode, 0, lambda *_: None) == b""
    with pytest.raises(ValueError, match="invalid .* key"):
        rejects.respond("write", _UART_TX, mode, 0, lambda *_: None)


@pytest.mark.parametrize(
    ("variant", "foreign"),
    [
        ("p1", ("07047e000205030405", "0705be01071e000100", "0706be01071e000100", "00c0", "00d0")),
        ("p2", ("e780017e00020304050b", "ed8003071ebe0d082dff0f000000005c", "e180039b")),
    ],
)
def test_yamada_rejects_other_dialects_clock_alarms_and_queries(
    variant: str,
    foreign: tuple[str, ...],
) -> None:
    layout = {"services": {_BASE_SERVICE: [_FFE9, _FFE4]}}
    recipe = build(Route("yamada", variant, "cross-dialect", layout, {}))
    assert recipe is not None

    def silent(_uuid: str, _payload: bytes) -> None:
        pytest.fail("wrong-route alarm reply")

    for frame in foreign:
        with pytest.raises(ValueError, match=f"unexpected Yamada {variant} request"):
            recipe.bed.respond("write", _FFE9, bytes.fromhex(frame), 0, silent)


@pytest.mark.parametrize(
    ("sid", "release", "offsets"),
    [
        ("smartrest", "e5fe160000000006", [0]),
        ("yamada", "e6fe16000000000005", [100, 400]),
        ("yamada:p2", "05020000000000", [100, 400]),
    ],
)
def test_stop_uses_completed_gesture_cleanup(
    snapshot: dict,
    sid: str,
    release: str,
    offsets: list[int],
) -> None:
    for instant in (0, 1):
        trace = _run(snapshot, sid, instant)
        row = snapshot["scenarios"][sid]["commands"]["lease:stop"]
        writes = [op for op in trace.operations if op.command == "lease:stop" and op.payload]
        end = row["at_ms"] + row["ended_ms"]
        assert [(op.at_ms - end, op.payload.hex()) for op in writes if op.at_ms >= end] == [
            (offset, release) for offset in offsets
        ]
