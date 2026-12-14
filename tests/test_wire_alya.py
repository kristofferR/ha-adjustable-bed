"""Alya's frozen command vectors, product gates and report-driven replay."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.alya import Alya

_FIXTURES = Path(__file__).parent / "fixtures"
_ORE_TX = "00001001-0000-1000-8000-00805f9b34fb"
_ORE_RX = "00001002-0000-1000-8000-00805f9b34fb"
_SINO_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_SINO_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_UART_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_ENDPOINTS = {
    "P1": (_ORE_TX, _ORE_RX, "a55ade00002001", "a55adf00002000"),
    "P2": (_SINO_TX, _SINO_RX, "e6fe16010000000004", "e6fe16000000000005"),
    "P3": (_UART_TX, _UART_RX, "05020000000100", "05020000000000"),
    "P4": (_UART_TX, _UART_RX, "05020000000100", "05020000000000"),
}
_FAULT = "fault:link_loss"
_RIGHT = "alya:dacheng_5_right"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="alya")


def _writes(trace: wire_contract.Timeline) -> dict[str, list[wire_contract.Operation]]:
    writes: dict[str, list[wire_contract.Operation]] = defaultdict(list)
    for operation in trace.operations:
        if type(operation.kind) is bool:
            writes[operation.command].append(operation)
    return writes


def _report(trace: wire_contract.Timeline, command: str) -> dict:
    triggers = {i for i, op in enumerate(trace.operations, 1) if op.command == command}
    (reply_ms,) = {
        event[0] for event in trace.device if event[1] in triggers and event[2] == "notify"
    }
    return [
        state
        for at, _, kind, key, state in trace.published
        if at == reply_ms and kind == "diagnostic" and key == "received"
    ][-1]


def test_sino_toggle_changes_state_once_per_press() -> None:
    bed = Alya("cb_2")
    notify = Mock()

    def write(packet: str) -> None:
        bed.respond("write", _SINO_TX, bytes.fromhex(packet), 0, notify)

    bed.respond("subscribe", _SINO_RX, b"", 0, notify)
    for _ in range(4):
        write("e6fe16000100000004")
    write("e6fe16000000000005")
    write("e6fe16030000000002")
    assert [call.args for call in notify.call_args_list] == [
        (_SINO_RX, bytes.fromhex("f4fe160000000000000000000000000000000000")),
        (_SINO_RX, bytes.fromhex("000200")),
    ]
    notify.reset_mock()
    write("e6fe16000100000004")
    write("e6fe16000000000005")
    write("e6fe16030000000002")
    assert [call.args for call in notify.call_args_list] == [
        (_SINO_RX, bytes.fromhex("f4fe160000000000000000020200000000000001")),
        (_SINO_RX, bytes.fromhex("000200")),
    ]
    with pytest.raises(ValueError, match="bad Sino envelope"):
        write("e6fe16000100000005")


def test_p4_receiver_refuses_a_different_bed_side() -> None:
    notify = Mock()
    bed = Alya("dacheng_5", side=2)
    packet = bytes.fromhex("05020000000102")
    bed.respond("write", _UART_TX, packet, 0, notify)
    assert bed.motor == 1
    with pytest.raises(ValueError, match="wrong Alya bed side"):
        bed.respond("write", _UART_TX, bytes.fromhex("05020000000001"), 300, notify)
    assert bed.motor == 1
    bed.respond("write", _UART_TX, bytes.fromhex("05020000000002"), 600, notify)
    assert bed.motor == 0


@pytest.mark.parametrize("instant", (0, 1))
def test_reachable_frozen_vectors_and_both_lease_endings(snapshot: dict, instant: int) -> None:
    vectors = json.loads((_FIXTURES / "alya_vectors.json").read_text())
    routes = json.loads((_FIXTURES / "alya_reachability.json").read_text())
    for sid, case in snapshot["scenarios"].items():
        layout = case["info"]["setup"]["protocol_variant"]
        (protocol,) = {row["protocol"] for row in routes if layout in row["layouts"]}
        side = {"alya:dacheng_5": 1, _RIGHT: 2}.get(sid, 0)
        tx, rx, move, stop = _ENDPOINTS[protocol]
        if protocol == "P4":
            move, stop = move[:-2] + f"{side:02x}", stop[:-2] + f"{side:02x}"
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = _writes(trace)
        assert trace.operations[0] == (0, "connect", rx, "notify", b""), sid
        assert all(
            op.characteristic == tx and op.kind is True for ops in writes.values() for op in ops
        ), sid
        assert {event[3] for event in trace.device if event[2] == "notify"} == {rx}, sid
        actions = {row["action"] for row in routes if layout in row["layouts"]}
        selected = [
            row
            for row in vectors
            if row["protocol"] == protocol
            and row["inputs"]["side"] == side
            and row["action"] in actions - {"set-clock", "alarm-on"}
        ]
        (timer,) = (row["expected"] for row in selected if row["action"] == "time20")
        assert writes["massage:timer_while_on"][0].payload.hex() == timer, sid
        if protocol in {"P3", "P4"}:
            assert _report(trace, "massage:timer_while_on")["minutes"] == 20, sid
        # Wall-clock fields and enabled schedules have separate literal checks.
        constant_traffic = {
            op.payload.hex()
            for key, ops in writes.items()
            for op in ops
            if key not in {"sync_clock", "clock_alarm:once", "clock_alarm:weekly"}
        }
        assert constant_traffic == {row["expected"] for row in selected}, sid
        assert wire_contract.missing_time_controls(case) == set(), sid
        for name, end_ms, count in (("lease:expire", 2000, 7), ("lease:stop", 1375, 5)):
            lease = case["commands"][name]
            assert lease["call"]["renew_after_ms"] == 800
            assert lease["ended_ms"] == end_ms
            frames = writes[name]
            assert [op.payload.hex() for op in frames] == [move] * count + [stop, stop], (sid, name)
            assert [op.at_ms - frames[0].at_ms for op in frames] == [
                *(i * 307 for i in range(count)),
                end_ms + 300,
                end_ms + 607,
            ], (sid, name)


@pytest.mark.parametrize("instant", (0, 1))
def test_gated_commands_have_positive_counterparts(snapshot: dict, instant: int) -> None:
    runs = {
        sid: wire_contract.timeline(case, snapshot["chars"], instant)
        for sid, case in snapshot["scenarios"].items()
    }
    traffic = {sid: _writes(trace) for sid, trace in runs.items()}
    for sid, case in snapshot["scenarios"].items():
        trace = runs[sid]
        commands = dict(
            wire_contract.ordered(
                case["commands"],
                case["info"]["second"]["commands"] if instant else {},
            )
        )
        writes = traffic[sid]
        layout = case["info"]["setup"]["protocol_variant"]
        model, count = layout.rsplit("_", 1)
        generic = model in {"bluetooth", "cb"}
        # The variant inventory has two-motor head/foot, head tilt from three
        # motors, lumbar from four, and the specialized memory menus.
        counterparts = {
            "memory_program_1": (sid, "memory_recall_1"),
            "massage:timer_while_off": (sid, "massage:timer_while_on"),
        }
        if count == "2":
            counterparts.update(
                {name: ("alya:bluetooth_3", name) for name in ("head_up", "head_down")}
            )
        if int(count) < 4:
            counterparts.update(
                {name: ("alya:bluetooth_4", name) for name in ("lumbar_up", "lumbar_down")}
            )
        if not generic and count != "4":
            counterparts.update(
                {
                    "memory_program_2": (sid, "memory_recall_2"),
                    "preset_lounge": ("alya:cb24_4", "preset_lounge"),
                    "preset_tv": ("alya:cb24_4", "preset_tv"),
                }
            )
        if model == "cb1221":
            counterparts["lights_toggle"] = ("alya:cb24_2", "lights_toggle")
        if model != "bluetooth":
            counterparts.update(
                {
                    "lights_on": ("alya:bluetooth_2", "light:on_from_off"),
                    "lights_off": ("alya:bluetooth_2", "light:off_from_on"),
                }
            )
        if model == "bluetooth" or layout == "dacheng_2":
            counterparts["sync_clock"] = ("alya:cb_2", "sync_clock")
        zones = ["all"] if generic else ["head"] if model == "cb1221" else ["head", "foot"]
        for zone in zones:
            counterparts[f"massage_{zone}_0"] = (sid, f"massage_{zone}_1")
        assert {name for name, row in commands.items() if row["status"] == "error"} == (
            counterparts.keys() | ({_FAULT} if sid == _RIGHT else set())
        )
        for refused, (other, positive) in counterparts.items():
            assert commands[refused]["intended"] and not writes[refused], (sid, refused)
            assert traffic[other][positive], (sid, refused, other, positive)

        off = _report(trace, "massage:report_off")
        on = _report(trace, "massage:report_on")
        assert (off["head"], off["foot"], off["minutes"]) == (0, 0, 0), sid
        assert (on["head"], on["foot"], on["minutes"]) == (1, int(model != "cb1221"), 10), sid
        if model == "bluetooth":
            # P1 invalidates each toggle and then publishes the next report.
            before_on = _report(trace, "button:alya_query-massage")
            before_off = _report(trace, "light:off_from_on")
            assert (
                before_on["light"] is False
                and before_off["light"] is True
                and off["light"] is False
            )
            first = writes["light:on_from_off"][0].at_ms
            last = writes["massage:report_off"][0].at_ms
            light = [
                state
                for at, _, kind, key, state in trace.published
                if first <= at <= last and kind == "state" and key == "under_bed_lights_on"
            ]
            assert light == [None, True, None], sid
        assert not any(kind == "position" for _, _, kind, _, _ in trace.published), sid


@pytest.mark.parametrize(
    ("sid", "clocks", "once", "weekly", "alarm_query", "once_repeat"),
    [
        (
            "alya:cb_2",
            ("e780017e00020305040b", "e780017e0610021437b6"),
            "ed8003062d800d0000000000000000cf",
            "ed8003062da30d0000000000000000ac",
            "e28003009a",
            -128,
        ),
        (
            "alya:cb24_4",
            ("07041a010205030522", "07041a071004021519"),
            "07050001062d000100",
            "0705a301062d000100",
            "00c0",
            0,
        ),
        (
            "alya:cb24_5",
            ("070426010205030543", "070426071604022134"),
            "070580020645000100",
            "0705a3020645000100",
            "00c0",
            -128,
        ),
        (
            _RIGHT,
            ("070426010205030543", "070426071604022134"),
            "070500020645000102",
            "0705a3020645000102",
            "00c0",
            0,
        ),
    ],
)
def test_clock_alarm_and_readback_at_both_local_instants(
    snapshot: dict,
    sid: str,
    clocks: tuple[str, str],
    once: str,
    weekly: str,
    alarm_query: str,
    once_repeat: int,
) -> None:
    case = snapshot["scenarios"][sid]
    for instant, clock in enumerate(clocks):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = _writes(trace)
        (sync,) = writes["sync_clock"]
        assert sync.payload.hex() == clock
        for key, alarm, repeat in (("once", once, once_repeat), ("weekly", weekly, -93)):
            command = f"clock_alarm:{key}"
            rtc, program, query = writes[command]
            assert rtc.payload[:3] == sync.payload[:3] and (program.at_ms - rtc.at_ms) == 307
            assert (program.payload.hex(), query.payload.hex(), query.at_ms - program.at_ms) == (
                alarm,
                alarm_query,
                307,
            )
            report = _report(trace, command)
            assert {key: value for key, value in report.items() if key.startswith("alarm_")} == {
                "alarm_kind": 13,
                "alarm_hour": 6,
                "alarm_minute": 45,
                "alarm_enabled": True,
                "alarm_repeat": repeat,
            }
        assert _report(trace, "clock_alarm:read_disabled")["alarm_enabled"] is False


@pytest.mark.parametrize("instant", (0, 1))
def test_right_side_link_loss_rebinds_without_sending_stale_cleanup(
    snapshot: dict, instant: int
) -> None:
    case = snapshot["scenarios"][_RIGHT]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = _writes(trace)
    (interrupted,) = writes[_FAULT]
    assert interrupted.payload.hex() == "05020000000102"
    assert case["commands"][_FAULT]["intended"]
    assert [event for event in trace.device if event[2] == "disconnect"] == [
        [interrupted.at_ms + 177, f"before:{_FAULT}", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = f"reconnect:{_FAULT}"
    assert case["commands"][reconnect]["handles"] == [[258, _UART_TX], [259, _UART_RX]]
    (subscribe,) = [op for op in trace.operations if op.command == reconnect]
    assert (subscribe.kind, subscribe.characteristic) == ("notify", _UART_RX)
    assert subscribe.at_ms == interrupted.at_ms + 607
    restored = writes["after_reconnect:head_up"]
    assert restored[0].payload == interrupted.payload
    assert [op.payload.hex() for op in restored[-2:]] == ["05020000000002"] * 2
    assert _report(trace, "after_reconnect:massage")["minutes"] == 20


def test_replay_detects_altered_alarm_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = wire_store.load(family="alya")
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    sid = "alya:cb24_5"
    case = snapshot["scenarios"][sid]
    (event,) = [row for row in case["info"]["device"] if row[4] == "000c0000800206450001"]
    with asyncio.Runner() as runner:
        assert runner.run(wire.replay(snapshot, [sid], require_full=True)) == {}
        # Substitute a valid 22:18 reply. Only the decoded publication changes.
        event[4] = "000c0000800222180001"
        failure = runner.run(wire.replay(snapshot, [sid], require_full=True))[sid]
        assert "published" in failure and "diagnostic" in failure
    forbidden.assert_not_called()
