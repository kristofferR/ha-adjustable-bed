"""SmartBed 2.4.2 wire vectors, synthetic notifications and connection boundaries."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.smartbed import SmartBed
from tests.smartbed_vectors import CATALOG_LITERALS

UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
FFE_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
FFE_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
STANDARD_TX = "00001001-0000-1000-8000-00805f9b34fb"
STANDARD_RX = "00001002-0000-1000-8000-00805f9b34fb"
P5_QUERY_MASSAGE = "2a0000028101ff"
P5_QUERY_LIGHT = "2a0000048100"
P5_QUERY_CONFIG = "2a000005810901ffff00002225124b"
P5_QUERY_MODULES = "2a000005810902ffff00002225124b"
P5_MOVE = "2a000001010401000000"
P5_STOP = "aa0000010200"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="smartbed")


def _writes(trace: wire_contract.Timeline, command: str) -> list[tuple[int, str]]:
    ops = [op for op in trace.operations if op.command == command]
    return [(op.at_ms - ops[0].at_ms, op.payload.hex()) for op in ops if isinstance(op.kind, bool)]


def _reports(trace: wire_contract.Timeline, command: str) -> list[tuple[str, dict[str, object]]]:
    """Only state published by the reply itself, excluding local command updates."""
    reports = []
    for ordinal, (at, trigger, kind, _, payload, *_) in enumerate(trace.device, 1):
        if kind != "notify" or not isinstance(trigger, int):
            continue
        request = trace.operations[trigger - 1]
        if request.command == command:
            states = {
                key: value
                for when, event, _, key, value in trace.published
                if event == ordinal and when == at
            }
            reports.append((payload, states))
    return reports


def _check_notifications(trace: wire_contract.Timeline, route: str, rx: str) -> None:
    """Require a reply to each query, including both fragments of a CB status."""
    queries = {
        "a55a8f00002050": ("a55a0000002050",),
        "e6fe16030000000002": ("f4fe16", "00") if route == "cb" else ("000b0001",),
        "e28003009a": ("ed8003",) if route == "cb" else ("000c0001",),
        "00b0": () if route == "headboard126" else ("000b00",),
        "00c0": ("000c00",),
        P5_QUERY_CONFIG: ("2a00000581",),
        P5_QUERY_MODULES: ("2a00000581",),
        P5_QUERY_LIGHT: ("2a00000481",),
        P5_QUERY_MASSAGE: ("2a00000281",),
        "2a000003810101": ("2a00000381",),
        "2a0000068100": ("2a00000681",),
    }
    expected = []
    for index, op in enumerate(trace.operations, 1):
        query = op.payload.hex()
        if query == P5_QUERY_LIGHT and op.command in (
            "reconnect:fault:link_loss",
            "fault:light_unknown",
        ):
            continue  # Deliberately unanswered.
        for prefix in queries.get(query, ()):
            expected.append((index, op.at_ms + 7, prefix))
    events = (event for event in trace.device if event[2] == "notify")
    for (trigger, when, prefix), event in zip(expected, events, strict=True):
        assert event[:4] == [when, trigger, "notify", rx]
        assert event[4].startswith(prefix)


def test_report_frames_apply_only_to_the_addressed_side() -> None:
    bed, notify = SmartBed("cb24_ab", 2), Mock()

    def write(frame: str, char: str = UART_TX) -> None:
        bed.respond("write", char, bytes.fromhex(frame), 0, notify)

    bed.respond("subscribe", UART_RX, b"", 0, notify)
    write("050200000001aa")  # E-P3: head up, A
    write("050200000004bb")  # E-P3: foot up, B
    write("050200000000aa")  # E-P3: STOP still uses A's selector
    assert bed.motion == {0xBB: 4}

    with pytest.raises(ValueError, match="selector"):
        write("050200000000ab")
    with pytest.raises(ValueError, match="characteristic"):
        write("050200000000bb", UART_RX)
    assert bed.motion == {0xBB: 4}
    write("050200000000bb")
    assert not bed.motion
    notify.assert_not_called()

    write("03030202aa")
    write("03030303bb")
    write("00b0")
    # E-V-CB24ABBleDeviceProfile: A head level 2 is 03, B foot level 3 is 06.
    notify.assert_called_once_with(UART_RX, bytes.fromhex("000b00aa0000010300000000000100060000"))


def test_sino_alarm_requires_valid_checksum_and_rtc() -> None:
    bed, notify = SmartBed("cb", 2), Mock()
    bed.respond("subscribe", FFE_RX, b"", 0, notify)

    def write(frame: str, ms: int) -> None:
        bed.respond("write", FFE_TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="checksum"):
        write("e780017e00020304050a", 0)
    assert bed.clock is None
    write("e780017e00020304050b", 0)
    # E-P2 complement sum, Mon/Wed/Fri, zero gravity, 06:37 local.
    alarm = "ed80030625aa0d0000000000000000ad"
    with pytest.raises(ValueError, match="at least 300 ms"):
        write(alarm, 299)
    assert not bed.alarms[0].enabled
    write(alarm, 300)
    notify.assert_not_called()
    write("e28003009a", 307)
    notify.assert_called_once_with(FFE_RX, bytes.fromhex("ed80030625aa0d000000000000000000"))


def test_only_five_motor_cb24_uses_the_p4_hip_mask_and_bcd_clock() -> None:
    cb24, cb27 = SmartBed("cb24", 5), SmartBed("cb27", 5)
    notify = Mock()
    cb24.respond("write", UART_TX, bytes.fromhex("05024000000000"), 0, notify)
    cb27.respond("write", UART_TX, bytes.fromhex("05020000010000"), 0, notify)
    assert cb24.motion == {0: 0x40000000}
    assert cb27.motion == {0: 0x100}
    with pytest.raises(ValueError, match="without STOP"):
        cb24.respond("before", "-", b"", 10, notify)
    with pytest.raises(ValueError, match="unknown SmartBed P3 mask"):
        cb27.respond("write", UART_TX, bytes.fromhex("05024000000000"), 10, notify)
    for bed in (cb24, cb27):
        bed.respond("write", UART_TX, bytes.fromhex("05020000000000"), 100, notify)
        assert not bed.motion
    with pytest.raises(ValueError, match="BCD"):
        cb24.respond("write", UART_TX, bytes.fromhex("07042607160402195f"), 200, notify)
    notify.assert_not_called()


def test_p5_rejects_unadvertised_modules_and_legacy_arrow_masks() -> None:
    bed, notify = SmartBed("cb27new", 2), Mock()
    bed.respond("subscribe", UART_RX, b"", 0, notify)
    for frame in (P5_QUERY_MODULES, "2a0000068100", "aa0000060402000c", "05020000080000"):
        with pytest.raises(ValueError, match="unknown SmartBed P5"):
            bed.respond("write", UART_TX, bytes.fromhex(frame), 0, notify)
    notify.assert_not_called()
    assert bed.sonic_volume == 0
    assert bed.massage[0].head == 0


def _protocol(route: str) -> int:
    return {"standard": 1, "cb": 2, "dacheng": 2, "five_motors": 4, "sonic": 5, "cb27new": 5}.get(
        route, 3
    )


def _clock(protocol: int, instant: int, elapsed: int) -> str:
    # Frozen local dates. The second instant rolls over to Thursday in Kathmandu.
    start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    now = start + timedelta(milliseconds=elapsed)
    if protocol == 2:
        fields = bytes(
            (0xE7, 0x80, 1, 126, now.month - 1, now.day, now.hour, now.minute, now.second)
        )
        return (fields + bytes((255 - sum(fields) % 256,))).hex()
    if protocol == 4:
        return "0704" + now.strftime("%y%m%d0%w%H%M%S")
    prefix = "aa0000030107" if protocol == 5 else "0704"
    return (
        prefix
        + bytes((26, now.month, now.day, (5, 4)[instant], now.hour, now.minute, now.second)).hex()
    )


def test_all_routes_match_their_frozen_frames_and_lease_endings(
    snapshot: wire_store.Snapshot,
) -> None:
    builders = json.loads((Path(__file__).parent / "fixtures/smartbed/builders.json").read_text())
    literals = {(row["inputs"]["p"], row["expected_bytes"]) for row in builders}
    literals.update((5, payload) for *_, payload in CATALOG_LITERALS)
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        route = sid.removeprefix("smartbed:")
        protocol = _protocol(route)
        tx, rx = {"standard": (STANDARD_TX, STANDARD_RX), "cb": (FFE_TX, FFE_RX)}.get(
            route, (UART_TX, UART_RX)
        )
        right = route == "cb24_ab_right"
        side = "bb" if right else "00"
        move, stop = {
            1: ("a55ade00002001", "a55adf00002000"),
            2: ("e6fe16010000000004", "e6fe16000000000005"),
            5: (P5_MOVE, P5_STOP),
        }.get(protocol, ("050200000001" + side, "050200000000" + side))
        for instant in (0, 1):
            trace = wire_contract.timeline(case, snapshot["chars"], instant)
            assert trace.operations[0] == (0, "connect", rx, "notify", b"")
            _check_notifications(trace, route, rx)
            assert all(event[2] != "position" for event in trace.published)
            for op in trace.operations:
                if op.kind == "notify":
                    assert op.characteristic == rx
                    continue
                assert op.characteristic == tx and op.kind is right
                if route in {"cb24_ab", "cb24_ab_right"} and op.payload[:2] in {
                    b"\x05\x02",
                    b"\x03\x03",
                    b"\x07\x05",
                }:
                    assert op.payload[-1:] == bytes.fromhex(side)
                if op.command == "sync_clock":
                    assert op.payload.hex() == _clock(protocol, instant, op.at_ms)
                elif op.command in {
                    "alarm:once",
                    "alarm:weekdays",
                    "alarm:lounge",
                    "alarm:disable",
                }:
                    continue  # Local time and alarm arguments are checked separately.
                elif op.command == "massage_off" and protocol in (3, 4):
                    assert op.payload.hex() == "050202000000" + side  # SmartBed guide, #185.
                else:
                    assert (protocol, op.payload.hex()) in literals, (sid, op)
            for ending, held_ms, count in (("expire", 2000, 7), ("stop", 1375, 5)):
                label = f"lease:{ending}"
                row = case["commands"][label]
                assert (row["ended_ms"], row["before_release"]) == (held_ms, count)
                assert row["call"]["renew_after_ms"] == 700
                frames = [(i * 300, move) for i in range(count)]
                frames.append((held_ms + 100, stop))
                if ending == "stop":
                    # The current SmartBed stop_all sends another frame after cleanup.
                    frames.append((held_ms + 107, stop))
                assert _writes(trace, label) == frames


def test_alarms_at_both_instants_use_their_own_builder_and_receive_parser(
    snapshot: wire_store.Snapshot,
) -> None:
    for sid, case in snapshot["scenarios"].items():
        route = sid.removeprefix("smartbed:")
        p = _protocol(route)
        if route.startswith("headboard") or p == 1:
            assert case["info"]["time_controls"] == ([] if p == 1 else ["clock"])
            assert case["commands"]["alarm:query"]["intended"]
            continue
        assert case["info"]["time_controls"] == ["clock", "alarm"]
        side = "bb" if route == "cb24_ab_right" else "00"
        once, weekdays, disable, query = {
            2: (
                "ed800300008009000000000000000006",
                "ed80030625aa0d0000000000000000ad",
                "ed80030000000000000000000000008f",
                "e28003009a",
            ),
            3: (
                "0705000800000001" + side,
                "0705aa0106250001" + side,
                "0705000000000000" + side,
                "00c0",
            ),
            4: ("070580010000000100", "0705aa020637000100", "070500000000000000", "00c0"),
            5: (
                "aa000003020701000801000000",
                "aa000003020701aa0101062500",
                "aa000003020701000000000000",
                "2a000003810101",
            ),
        }[p]
        for instant in (0, 1):
            trace = wire_contract.timeline(case, snapshot["chars"], instant)
            rtc = _clock(p, instant, 0)
            for label, frame in (("once", once), ("weekdays", weekdays)):
                assert _writes(trace, f"alarm:{label}") == [(0, rtc), (300, frame), (307, query)]
            assert _writes(trace, "alarm:disable") == [(0, disable), (7, query)]
            ((_, first),) = _reports(trace, "alarm:once")
            ((payload, weekly),) = _reports(trace, "alarm:weekdays")
            ((_, off),) = _reports(trace, "alarm:disable")
            assert first["smartbed_alarm_time"] == "00:00"
            assert first["smartbed_alarm_on"] is True
            assert first["smartbed_alarm_repeat"] == (-128 if p in (2, 4) else 0)
            assert weekly["smartbed_alarm_time"] == "06:37"
            assert weekly["smartbed_alarm_on"] is True
            assert weekly["smartbed_alarm_repeat"] == -86  # Mon/Wed/Fri, signed AA.
            assert off["smartbed_alarm_on"] is False
            assert off["smartbed_alarm_time"] == "00:00"
            assert off["smartbed_alarm_repeat"] == 0
            if p == 4:
                # P4 builds zero gravity as kind 2, minute 0x37. Synthetic
                # CB24 input keeps kind 2 and uses raw 37 (0x25). This only
                # demonstrates the parser's mapping, not what hardware returns.
                assert payload == "000c0001aa020625000100"
                assert weekly["smartbed_alarm_action"] == "lounge"
                assert first["smartbed_alarm_action"] == "zero_g"
                assert off["smartbed_alarm_action"] == "lounge"  # Kind zero retains the cache.
            else:
                assert weekly["smartbed_alarm_action"] == "zero_g"
                assert first["smartbed_alarm_action"] == "massage"
            if route == "dacheng":
                assert payload == "000c0001aa020637000100aa020637000100"
            elif route == "cb":
                assert payload == "ed80030625aa0d000000000000000000"
            elif route == "cb24_ab_right":
                assert payload == "000c00aa00000000000000aa010625000100"
                assert weekly["smartbed_alarm_on_left"] is False
                assert weekly["smartbed_alarm_on_right"] is True
            elif route == "cb24_ab":
                assert weekly["smartbed_alarm_on_left"] is weekly["smartbed_alarm_on_right"] is True
            elif route in ("smartbed", "cb24"):
                assert _writes(trace, "alarm:lounge") == [
                    (0, rtc),
                    (300, "07050002070f000100"),
                    (307, query),
                ]


def test_legacy_taps_save_holds_and_status_queries(snapshot: wire_store.Snapshot) -> None:
    def trace(route: str) -> wire_contract.Timeline:
        return wire_contract.timeline(
            snapshot["scenarios"]["smartbed:" + route], snapshot["chars"], 0
        )

    standard = trace("standard")
    # E-P1-CORRECTION: the smali assigns 2081 even for massage off.
    name = "switch:smartbed_massage=off"
    assert _writes(standard, name) == [
        (0, "a55a5d0001208100"),
        (101, "a55adf00002000"),
        (501, "a55a8f00002050"),
    ]
    ((_, state),) = _reports(standard, name)
    assert state["smartbed_massage"] is False
    assert state["massage_timer"] == 30

    cb = trace("cb")
    assert _writes(cb, "massage_all_2") == [
        (0, "e6fe160000100000f5"),
        (101, "e6fe16000000000005"),
        (501, "e6fe16030000000002"),
    ]
    # E-V-CBBleDeviceProfile buffers the first fragment. Only the tail publishes.
    (prefix, initial), (tail, complete) = _reports(cb, "massage_all_2")
    assert prefix == "f4fe160000000000000000030300000000000000" and not initial
    assert tail == "000100" and complete["massage_all_intensity"] == 2

    right = trace("cb24_ab_right")
    assert _writes(right, "cover:lumbar_open") == [
        *((t, "050200000040bb") for t in (0, 300, 600, 900)),
        (1100, "050200000000bb"),
    ]
    assert _writes(right, "massage_head_2") == [(0, "03030202bb"), (500, "00b0")]
    ((_, state),) = _reports(right, "massage_head_2")
    assert state["massage_head_intensity_left"] == 0
    assert state["massage_head_intensity_right"] == state["massage_head_intensity"] == 2
    assert _writes(right, "memory_recall_1") == [(0, "050200010000bb")]
    assert _writes(right, "button:smartbed_save_memory_1") == [
        *((i * 300, "050200010000bb") for i in range(18)),
        (5300, "050200000000bb"),
    ]
    assert _writes(trace("five_motors"), "cover:hip_open") == [
        *((t, "05024000000000") for t in (0, 300, 600, 900)),
        (1100, "05020000000000"),
    ]
    assert not trace("headboard126").device
    ((_, state),) = _reports(trace("headboard265"), "number:smartbed_right_massage=3")
    assert state["massage_foot_intensity"] == 3


def test_capability_gates_have_positive_counterparts_and_exact_rejections(
    snapshot: wire_store.Snapshot,
) -> None:
    for refused, allowed, command, first in (
        ("five_motors", "cb24", "preset_tv", "05020000400000"),
        ("five_motors", "cb24", "alarm:lounge", "07041a010205030405"),
        ("headboard126", "headboard265", "massage_head_up", "05020000080000"),
        ("headboard265", "cb24", "lights_toggle", "05020002000000"),
        ("cb24", "cb27new", "massage_head_0", "2a000002010153"),
        ("cb", "standard", "massage_off", "a55a5d0001208100"),
        ("standard", "cb27new", "memory_program_1", "aa000001050125"),
        ("cb27new", "sonic", "sonic:volume", "aa0000060402000c"),
    ):
        refusal = snapshot["scenarios"]["smartbed:" + refused]["commands"][command]
        assert refusal["intended"] and refusal["error"] == "ServiceValidationError"
        assert refusal["writes"] == []
        positive = snapshot["scenarios"]["smartbed:" + allowed]["commands"][command]
        assert positive["status"] == "ok" and positive["writes"][0][3] == first

    error = snapshot["scenarios"]["smartbed:cb24"]["commands"]["massage_head_0"]
    bed = SmartBed("cb24", 2)
    assert bed.intended("massage_head_0", error["error"], error["detail"], declared=True)
    for name, kind, detail in (
        ("massage_head_1", error["error"], error["detail"]),
        ("massage_head_0", error["error"], "Another error"),
        ("massage_head_0", "ValueError", error["detail"]),
    ):
        assert bed.intended(name, kind, detail, declared=True) is None


@pytest.mark.parametrize("route", ["cb27new", "sonic"])
def test_p5_reads_live_configuration_and_uses_the_reported_levels(
    snapshot: wire_store.Snapshot,
    route: str,
) -> None:
    case = snapshot["scenarios"]["smartbed:" + route]
    sonic = route == "sonic"
    cached = case["info"]["setup"]["entry_data"].get("capabilities", {}).get("smartbed")
    if sonic:
        assert cached["profile"] == "cb27new" and cached["sonic"] is True
    else:
        assert cached is None
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        config = [(200, P5_QUERY_CONFIG), (207, P5_QUERY_LIGHT)]
        if sonic:
            config.append((214, P5_QUERY_MODULES))
        assert _writes(trace, "connect") == config
        reports = _reports(trace, "connect")
        assert reports[0][0] == (
            "2a000005810003011f0000020200000000000000"
            if sonic
            else "2a00000581000101030000020100000000000000"
        )
        assert reports[1][1]["under_bed_lights_on"] is False
        on = "aa00000401050201000000ff" if sonic else "aa0000040105000100000000"
        assert _writes(trace, "lights_toggle") == [(0, on), (100, P5_QUERY_LIGHT)]
        assert _reports(trace, "lights_toggle")[0][1]["under_bed_lights_on"] is True
        assert _writes(trace, "memory_recall_1") == [(0, "2a000001030105")]
        assert _writes(trace, "memory_program_1") == [(0, "aa000001050125")]

        # AUDIT1-M01: each live arrow reads the previous report and issues
        # an absolute setter. The legacy 05 02 compatibility masks are different.
        for label, seed, final, key, old, new in (
            ("head_1_up", "50", "51", "massage_head_intensity", 1, 2),
            ("head_1_down", "50", "53", "massage_head_intensity", 1, 0),
            ("foot_0_up", "57", "54", "massage_foot_intensity", 0, 1),
            ("foot_3_down", "56", "55", "massage_foot_intensity", 3, 2),
            ("wave_3_up", "44", "45", "smartbed_wave", 3, 4),
            ("wave_4_down", "45", "44", "smartbed_wave", 4, 3),
        ):
            command = "massage:" + label
            assert _writes(trace, command) == [
                (0, "2a0000020101" + seed),
                (200, P5_QUERY_MASSAGE),
                (207, "2a0000020101" + final),
                (407, P5_QUERY_MASSAGE),
            ]
            assert [state[key] for _, state in _reports(trace, command)] == [old, new]
        if sonic:
            assert reports[2][0] == "2a00000581000000010700000000000000000000"
            # A one-zone adjustment preserves the other zone's reported level.
            for zone, levels, other in (("head", "0008", "foot"), ("foot", "0800", "head")):
                name = f"number:smartbed_sonic_{zone}=0"
                assert _writes(trace, name) == [
                    (0, "aa00000602040003" + levels),
                    (200, "2a0000068100"),
                ]
                ((_, state),) = _reports(trace, name)
                assert state[f"smartbed_sonic_{zone}"] == 0
                assert state[f"smartbed_sonic_{other}"] == 3
            assert _writes(trace, "sonic:volume") == [(0, "aa0000060402000c")]
            assert not _reports(trace, "sonic:volume")
            # Only the following mode query returns volume in byte 7.
            assert _writes(trace, "sonic:tracks_and_status") == [
                (0, "aa0000060a020005"),
                (7, "aa0000060a020006"),
                (14, "aa00000605020001"),
                (214, "2a0000068100"),
            ]
            ((payload, state),) = _reports(trace, "sonic:tracks_and_status")
            assert bytes.fromhex(payload)[7] == 0xC8
            assert state["smartbed_sonic_volume"] == 12
            assert state["smartbed_sonic_mode"] == "acoustic"


@pytest.mark.parametrize("route", ["cb27new", "sonic"])
def test_loss_clears_feedback_and_rebinds_before_retry(
    snapshot: wire_store.Snapshot, route: str
) -> None:
    case = snapshot["scenarios"]["smartbed:" + route]
    commands = case["commands"]
    loss = commands["fault:link_loss"]
    assert loss["intended"] and loss["elapsed_ms"] == 400
    assert commands["fault:light_unknown"]["intended"]
    assert (
        commands["after_reconnect:light"]["at_ms"] - commands["fault:light_unknown"]["at_ms"]
        == 1007
    )
    reconnect = "reconnect:fault:link_loss"
    assert commands[reconnect]["handles"] == [[258, UART_TX], [259, UART_RX]]
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        assert _writes(trace, "fault:link_loss") == [(0, "2a000001010402000000")]
        dropped = [
            loss["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        ordinal = trace.device.index(dropped) + 1
        cleared = {key: value for _, event, _, key, value in trace.published if event == ordinal}
        assert cleared["under_bed_lights_on"] is cleared["smartbed_alarm_on"] is None
        assert "smartbed_sonic_volume" not in cleared  # Retained until the next sonic status.
        assert _writes(trace, reconnect) == _writes(trace, "connect")
        assert all(event[-1] == 1 for event in trace.device[ordinal:])
        assert _writes(trace, "fault:light_unknown") == [(0, P5_QUERY_LIGHT)]
        assert not _reports(trace, "fault:light_unknown")
        on = "aa00000401050201000000ff" if route == "sonic" else "aa0000040105000100000000"
        assert _writes(trace, "after_reconnect:light") == [
            (0, P5_QUERY_LIGHT),
            (7, on),
            (107, P5_QUERY_LIGHT),
        ]
        assert [s["under_bed_lights_on"] for _, s in _reports(trace, "after_reconnect:light")] == [
            False,
            True,
        ]
        assert _writes(trace, "after_reconnect:move") == [
            *((t, P5_MOVE) for t in (0, 300, 600, 900)),
            (1100, P5_STOP),
        ]


async def test_replay_detects_a_stale_massage_level_in_the_next_write() -> None:
    data = wire_store.load(family="smartbed")
    sid = "smartbed:cb27new"
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    case = data["scenarios"][sid]
    trace = wire_contract.timeline(case, data["chars"], 0)
    trigger = next(
        i
        for i, op in enumerate(trace.operations, 1)
        if op.command == "massage:head_1_up" and op.payload.hex() == P5_QUERY_MASSAGE
    )
    event = next(e for e in case["info"]["device"] if e[1] == trigger)
    # A legal level 3 instead of 1. The arrow should clamp at 3, changing
    # the subsequent write from 51 to 52 even with the same command plan.
    payload = bytearray.fromhex(event[4])
    assert payload[7] == 0x41
    payload[7] = 0x46
    event[4] = payload.hex()
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert "massage:head_1_up write 2" in failures[sid]
    assert "2a000002010152" in failures[sid]
