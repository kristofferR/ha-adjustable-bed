"""Ergomotion 4.0 transport and wire vectors from sealed HUMP 3.7 report 006."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.ergomotion4 import Ergomotion4

TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
OTHER_TX = "6e400021-b5a3-f393-e0a9-e50e24dcca9e"
SILENT_RX = "6e400003-b5a3-f393-e0a9-38534c454550"
P1_ZERO = "e5fe160000000006"
QUERY = "00b0"
P1_HEAD_UP = "e5fe160100000005"
P2_HEAD_UP = "040200000001"
# One-time delay is from 03:04:05 UTC or 02:19:56 Kathmandu to local 07:30.
ONCE = ("ed800204193703000000000000000039", "ed8002050a040300000000000000007a")
WEEKLY = "ed8003071e83030000000000000000e4"  # C379, Monday/Sunday, wake vibration.
CLEAR_ONCE = "ed800200000000000000000000000090"


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="ergomotion4")


def _writes(timeline: wire_contract.Timeline, command: str) -> list[tuple[int, str]]:
    rows = [op for op in timeline.operations if op.command == command and isinstance(op.kind, bool)]
    assert all((op.characteristic, op.kind) == (TX, True) for op in rows)
    return [(op.at_ms - rows[0].at_ms, op.payload.hex()) for op in rows]


@pytest.mark.parametrize(
    ("suffix", "held_frame", "clock_frames"),
    [
        ("", "e5fe160080000086", ("e780017e00020304050b", "e780017e0610021338b6")),
        (":4194RGB", "0402000000a0", ("e780017e000203040d03", "e780017e0610021404e9")),
        (":M10", "040200008000", ("e780017e000203040b05", "e780017e0610021402eb")),
        (":M14", "040200000004", ("e780017e000203040b05", "e780017e0610021402eb")),
        (":M19", "040200008000", ("e780017e000203040d03", "e780017e0610021404e9")),
        (":M22", "040200002000", ("e780017e000203040b05", "e780017e0610021402eb")),
        (":M30", "040200000002", ("e780017e000203040a06", "e780017e0610021401ec")),
        (":custom", "040200000008", ("e780017e000203040d03", "e780017e0610021404e9")),
    ],
)
def test_startup_renewal_and_alarm_writes_at_both_instants(
    snapshot: wire_store.Snapshot, suffix: str, held_frame: str, clock_frames: tuple[str, str]
) -> None:
    case = snapshot["scenarios"]["ergomotion_4" + suffix]
    for instant, clock in enumerate(clock_frames):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        # C376/C382 use different initialization paths for M30's P2 controls and H.
        startup = [(0, P1_ZERO)] if suffix in {"", ":M30"} else [(i * 307, QUERY) for i in range(3)]
        assert _writes(timeline, "connect") == startup
        assert _writes(timeline, "sync_clock") == [(0, clock)]
        assert _writes(timeline, "alarm:weekly") == [(0, WEEKLY)]
        assert _writes(timeline, "alarm:once") == [(0, ONCE[instant])]
        assert _writes(timeline, "alarm:clear_once") == [(0, CLEAR_ONCE)]
        if suffix == ":custom":
            assert _writes(timeline, "lights_on") == []
            assert _writes(timeline, "light:on_after_off") == [
                (0, "040200020000"),
                (607, QUERY),
                (914, QUERY),
                (1221, QUERY),
            ]
            power = [v for _, _, _, key, v in timeline.published if key == "under_bed_lights_on"]
            assert power[-2:] == [False, True]

        # C381 dispatches four writes with 200 ms waits. Capture models 7 ms per write.
        for command in ("stop_wake_routine", "button:dismiss_alarm"):
            assert _writes(timeline, command) == [(i * 207, "e180049a") for i in range(4)]
        assert all(op.kind not in ("read", "pair") for op in timeline.operations)
        assert all(row[2] != "position" for row in timeline.published)

        for end, ended, count in (("expire", 2000, 19), ("stop", 1375, 13)):
            label = f"lease:{end}"
            row = case["commands"][label]
            assert (row["ended_ms"], row["before_release"], row["call"]["renew_after_ms"]) == (
                ended,
                count,
                750,
            )
            if suffix:
                release = [(ended + 300 + i * 307, QUERY) for i in range(3)]
                if end == "stop":
                    if suffix in (":M10", ":M19"):
                        release += [(2296, P2_HEAD_UP), (2396, P2_HEAD_UP)]
                        release += [(2703 + i * 307, QUERY) for i in range(3)]
                    else:
                        release += [(2596 + i * 307, QUERY) for i in range(3)]
            else:
                release = [(ended, P1_ZERO)]
                if end == "stop":
                    release += [(1382, P1_HEAD_UP), (1482, P1_HEAD_UP), (1489, P1_ZERO)]
            assert (
                _writes(timeline, label) == [(i * 107, held_frame) for i in range(count)] + release
            )

        if suffix == "":
            recall_stop = [
                (0, "e5fe1600000008fe"),
                (7, P1_HEAD_UP),
                (107, P1_HEAD_UP),
                (114, P1_ZERO),
            ]
        elif suffix == ":M19":
            recall_stop = [
                (0, "040208000000"),
                *((807 + i * 307, QUERY) for i in range(3)),
                (1428, P2_HEAD_UP),
                (1528, P2_HEAD_UP),
                *((1835 + i * 307, QUERY) for i in range(3)),
            ]
        else:
            recall_stop = []
        assert _writes(timeline, "stop:after_recall") == recall_stop


@pytest.mark.parametrize(
    ("product", "color", "dim"),
    [
        ("4194RGB", "0a02000000000101bb007fff00", "0a02000000000101bbcce6ff00"),
        ("M19", "090a0002000001ff800000", "090a000200000133190000"),
    ],
)
def test_reported_power_gates_inverted_and_fixed_rgb(
    snapshot: wire_store.Snapshot, product: str, color: str, dim: str
) -> None:
    case = snapshot["scenarios"][f"ergomotion_4:{product}"]
    for instant in (0, 1):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        assert [v for _, _, _, key, v in timeline.published if key == "ergomotion4_light"][:5] == [
            None,
            False,
            True,
            False,
            True,
        ]
        assert _writes(timeline, "light_color") == []
        assert case["commands"]["light_color"]["detail"] == (
            "RGB requires a selected RGB product and reported light-on state"
        )
        assert _writes(timeline, "rgb:set_color") == [(0, color)]
        assert _writes(timeline, "rgb:c028" if product == "4194RGB" else "rgb:c185") == [(0, dim)]
        if product == "M19":
            assert _writes(timeline, "fault:link_loss") == [
                (0, "040200000001"),
                (107, "040200000001"),
            ]
            assert [event[-1] for event in timeline.device if event[2] == "disconnect"] == [
                "link_loss"
            ]
            assert _writes(timeline, "reconnect:fault:link_loss") == [
                (i * 307, QUERY) for i in range(3)
            ]
            assert _writes(timeline, "after_reconnect:light_color") == [
                (0, "090a00020000017fc8ff00")
            ]


def test_receiver_rejects_corrupt_and_wrong_layout_writes() -> None:
    notify = Mock()
    bed = Ergomotion4("H", TX, (RX,))
    with pytest.raises(ValueError, match="unexpected write"):
        bed.respond("write", TX, bytes.fromhex(P1_ZERO), 0, notify)
    bed.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup expected"):
        bed.respond("write", TX, bytes.fromhex(QUERY), 0, notify)
    bed.respond("write", TX, bytes.fromhex(P1_ZERO), 0, notify)
    bed.respond("write", TX, bytes.fromhex("e6fe16010000000202"), 7, notify)  # E-P1, left head.
    assert bed.held_key == 1
    with pytest.raises(ValueError, match="ended without release"):
        bed.respond("before", "-", b"", 15, notify)
    with pytest.raises(ValueError, match="Invalid P1 frame"):
        bed.respond("write", TX, bytes.fromhex("e6fe16010000000203"), 20, notify)
    bed.respond("write", TX, bytes.fromhex("e6fe16000000000203"), 21, notify)
    bed.respond("before", "-", b"", 30, notify)
    bed.respond(
        "write", TX, bytes.fromhex("e780017e0a03150728c8"), 31, notify
    )  # E-ALARM clock vector.
    assert bed.clock == datetime(2026, 11, 3, 21, 7, 40)
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", TX, bytes.fromhex(WEEKLY[:-2] + "e5"), 38, notify)
    bed.respond("write", TX, bytes.fromhex(WEEKLY), 40, notify)
    assert bed.alarms == {3: bytes.fromhex("071e83030000000000000000")}
    notify.assert_not_called()


def test_m10_reports_its_massage_wave() -> None:
    notify = Mock()
    bed = Ergomotion4("M10", TX, (RX,))
    bed.respond("subscribe", RX, b"", 0, notify)
    query = bytes.fromhex(QUERY)
    for now in (307, 614, 921):
        bed.respond("write", TX, query, now, notify)
    notify.assert_called_once_with(RX, bytes.fromhex("a50b0d00000000000000000000000000"))

    bed.respond("write", TX, bytes.fromhex("040204000000"), 1000, notify)  # C082.
    for now in (1607, 601_000):
        bed.respond("write", TX, query, now, notify)
    notify.assert_called_with(RX, bytes.fromhex("a50b0d00000100000000000000000000"))
    assert notify.call_count == 2


async def test_replay_rejects_a_changed_light_notification(snapshot: wire_store.Snapshot) -> None:
    sid = "ergomotion_4:M19"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    event = next(row for row in snapshot["scenarios"][sid]["info"]["device"] if row[2] == "notify")
    status = bytearray.fromhex(event[4])
    assert status[12] == 0
    status[12] = 1
    event[4] = status.hex()
    assert sid in await wire_snapshot.replay(snapshot, [sid], require_full=True)


async def test_gatt_last_writer_wins_and_missing_notify_refuses_connection() -> None:
    scenario, _ = wire_inputs.case("ergomotion_4:M19")
    first_service, last_service = (
        "0000ffe5-0000-1000-8000-00805f9b34fb",
        "6e400020-b5a3-f393-e0a9-e50e24dcca9e",
    )
    mixed = {
        "services": {first_service: [TX, SILENT_RX], last_service: [RX, OTHER_TX]},
        "properties": {
            TX: ["write"],
            OTHER_TX: ["write-without-response"],
            RX: ["notify"],
            SILENT_RX: ["notify"],
        },
    }
    case = await wire_snapshot.capture_scenario(scenario, mixed)
    assert case["commands"]["connect"]["writes"] == [
        [0, SILENT_RX, "notify", "", 1, 0],
        [0, RX, "notify", "", 1, 0],
        [300, OTHER_TX, False, QUERY, 3, 307],
    ]
    assert {event[3] for event in case["device"] if event[2] == "notify"} == {RX}

    missing = {**mixed, "services": {first_service: [TX], last_service: [OTHER_TX]}}
    case = await wire_snapshot.capture_scenario(scenario, missing)
    connect = case["commands"]["connect"]
    assert (connect["error"], connect["detail"], connect["writes"]) == (
        "ConnectionError",
        "Ergomotion 4.0 requires write and notification characteristics",
        [],
    )


async def test_m14_meditation_is_name_gated_and_hidden_massage_stays_absent() -> None:
    scenario, layout = wire_inputs.case("ergomotion_4:M14")
    blocked = replace(
        scenario, entry_data={**scenario.entry_data, "ble_device_name": "KSBT03CW123"}
    )
    for selection in (scenario, blocked):
        case = await wire_snapshot.capture_scenario(selection, layout)
        commands = case["commands"]
        assert "button:c109" not in commands
        if selection is blocked:
            for name in ("button:meditation_start", "button:meditation_stop"):
                row = commands[name]
                assert (row["error"], row["detail"], row["writes"]) == (
                    "ValueError",
                    "This bed model has no meditation mode",
                    [],
                )
        else:
            assert commands["button:meditation_start"]["writes"] == [
                [0, TX, True, "040248000000", 1, 0],
                [507, TX, True, QUERY, 3, 307],
            ]
            assert commands["button:meditation_stop"]["writes"][0] == [
                0,
                TX,
                True,
                "040208000000",
                1,
                0,
            ]
