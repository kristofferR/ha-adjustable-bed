"""Sealy Posturematic 1.1.1 on the CB35, including its raw-only notifications."""

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_cb35 import CB35, build
from tests.okin_5a_vectors import FROZEN_FRAMES

SID = "okin_cb35"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
WAKE = "5a0b00a5"
HEAD = "5a0103103000a5"
HIPS_DOWN = "5a0103103009a5"
STOP = "5a010310300fa5"
FLAT = "5a0103103010a5"
SAMPLE = "a50b000000000000"  # Only the header and minimum length are known.
DETAIL = "The bed is not connected. Check that it is powered on and in range, then try again."


def test_cb35_needs_both_nordic_roles_on_one_service() -> None:
    layout = {"services": {SERVICE: [WRITE, NOTIFY]}, "properties": {"*": ["write", "notify"]}}
    route = Route(SID, None, "other-label", layout, {})
    assert build(route) is None
    layout["properties"][WRITE] = ["write-without-response"]
    assert build(route) is not None
    assert build(Route("okin_nordic", None, SID, layout, {})) is None
    layout["properties"][NOTIFY] = []
    assert build(route) is None
    layout["properties"].clear()
    assert build(route) is not None
    layout["services"] = {SERVICE: [WRITE], "other": [NOTIFY]}
    assert build(route) is None


def test_an_incomplete_release_cannot_be_hidden_by_the_next_command() -> None:
    bed = CB35()
    notify = Mock()

    def write(frame: str, at: int) -> None:
        bed.respond("write", WRITE, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="wake"):
        write(HEAD, 0)
    write(WAKE, 7)
    with pytest.raises(ValueError, match="delay"):
        write(FLAT, 106)
    with pytest.raises(ValueError, match="invalid CB35"):
        write("5a0103104060a5", 114)
    write(FLAT, 121)
    write(FLAT, 428)
    write(STOP, 435)
    write(STOP, 742)
    with pytest.raises(ValueError, match="without three STOPs"):
        bed.respond("before", "-", b"", 750, notify)
    with pytest.raises(ValueError, match="before three STOPs"):
        write("5a0103103073a5", 750)
    write(STOP, 1049)
    bed.respond("before", "-", b"", 1050, notify)
    # Reconnecting resets the wake sequence but retains the 45 s interrupt window.
    bed.respond("disconnect", "-", b"", 1100, notify)
    write(WAKE, 1500)
    with pytest.raises(ValueError, match="motor tap"):
        write(STOP, 45_427)
    for at in (45_428, 45_735, 46_042):
        write(STOP, at)
    bed.respond("before", "-", b"", 46_043, notify)
    write(HIPS_DOWN, 46_050)
    write(HIPS_DOWN, 46_357)
    loss = ("fault:link_loss", "BedNotConnectedError", DETAIL)
    assert bed.intended(*loss, declared=True) is None
    bed.respond("disconnect", "-", b"", 46_500, notify)
    assert bed.intended(*loss, declared=True)
    assert bed.intended(*loss, declared=False) is None
    assert bed.intended("tilt_down", *loss[1:], declared=True) is None
    with pytest.raises(ValueError, match="wake"):
        write(HIPS_DOWN, 46_700)
    notify.assert_not_called()


async def test_synthetic_massage_sample_reaches_only_the_raw_callback() -> None:
    scenario, layout = wire_inputs.case(SID)
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    scenario, client = wire_snapshot.capture_client(scenario, recorder, layout, family=SID)
    controller = await wire_snapshot._build(scenario, client)
    raw, position = Mock(), Mock()
    controller.set_raw_notify_callback(raw)
    with wire_snapshot.virtual_time(clock):
        await controller.start_notify(position)
        await controller.massage_on()
    raw.assert_called_once_with(NOTIFY, bytes.fromhex(SAMPLE))
    position.assert_not_called()
    assert not recorder.published


def _release(at: int) -> list[tuple[int, str]]:
    return [(at + offset, STOP) for offset in (0, 307, 614)]


@pytest.mark.parametrize("instant", [0, 1])
def test_cb35_preset_interrupt_feedback_and_hips_recovery(instant: int) -> None:
    snapshot = wire_store.load(family=SID)
    case = snapshot["scenarios"][SID]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == [] and not trace.published
    assert info["setup"]["gatt"] == {
        "services": [[SERVICE, [WRITE, NOTIFY]]],
        "properties": {WRITE: ["write-without-response"], NOTIFY: ["notify"]},
    }
    reconnect = commands["reconnect:fault:link_loss"]
    assert reconnect["handles"] == [[258, WRITE], [259, NOTIFY]]
    subscriptions = []
    writes = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            subscriptions.append(op)
        else:
            assert op.kind is False and op.characteristic == WRITE
            writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert subscriptions == [
        wire_contract.Operation(0, "connect", NOTIFY, "notify", b""),
        wire_contract.Operation(
            reconnect["at_ms"], "reconnect:fault:link_loss", NOTIFY, "notify", b""
        ),
    ]
    assert {op.payload.hex() for op in trace.operations if op.kind is False} == FROZEN_FRAMES[SID]
    for name, frame in (("head_up", HEAD), ("after_reconnect:hips_down", HIPS_DOWN)):
        assert writes[name] == [(0, WAKE), (107, frame), (414, frame), (721, frame), *_release(728)]
    for name, frame in (
        ("head_down", "5a0103103001a5"),
        ("feet_up", "5a0103103002a5"),
        ("feet_down", "5a0103103003a5"),
        ("lumbar_up", "5a0103103006a5"),
        ("lumbar_down", "5a0103103007a5"),
        ("tilt_up", "5a0103103008a5"),
        ("tilt_down", HIPS_DOWN),
        ("neck_up", "5a010310300aa5"),
        ("neck_down", "5a010310300ba5"),
    ):
        assert writes[name] == [(0, frame), (307, frame), (614, frame), *_release(621)]
    for name, frame in (
        ("probe:flat", FLAT),
        ("preset_tv", "5a0103103011a5"),
        ("preset_zero_g", "5a0103103013a5"),
        ("preset_anti_snore", "5a0103103016a5"),
        ("preset_lounge", "5a0103103017a5"),
        ("preset_incline", "5a0103103018a5"),
        ("memory_recall_1", "5a010310301aa5"),
        ("memory_recall_2", "5a010310301ba5"),
    ):
        assert writes[name] == [(0, frame), (307, frame), *_release(314)]
    assert writes["probe:interrupt_preset"] == [(0, HEAD), *_release(7)]
    # The bed confirms nothing, so the next Stop taps again. An idle one does not.
    assert writes["probe:second_stop"] == [(0, HEAD), *_release(7)]
    assert writes["stop_all"] == _release(0)
    for name, frame in (
        ("massage_head_up", "5a0103103060a5"),
        ("massage_head_down", "5a0103103061a5"),
        ("massage_foot_up", "5a0103103062a5"),
        ("massage_foot_down", "5a0103103063a5"),
        ("massage_mode_step", "5a0103103059a5"),
        ("probe:light_color", "5a0103103070a5"),
        ("lights_toggle", "5a0103103071a5"),
        ("lights_on", "5a0103103073a5"),
        ("probe:brighter", "5a0103103080a5"),
        ("probe:dimmer", "5a0103103081a5"),
    ):
        assert writes[name] == [(0, frame)]
    assert writes["lights_off"] == [(at, "5a0103103074a5") for at in (0, 107, 214)]
    for name, deadline, count in (("lease:expire", 500, 2), ("lease:stop", 150, 1)):
        row = commands[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
    assert writes["lease:expire"] == [(0, HEAD), (307, HEAD), *_release(500)]
    assert writes["lease:stop"] == [(0, HEAD), *_release(150), *_release(771)]

    fault = commands["fault:link_loss"]
    assert (fault["error"], fault["detail"]) == ("BedNotConnectedError", DETAIL)
    assert fault["intended"] and fault["elapsed_ms"] == 614
    assert writes["fault:link_loss"] == [(0, HIPS_DOWN), (307, HIPS_DOWN)]
    assert not delta.get("interrupted_writes", info.get("interrupted_writes"))
    *first, drop, last = trace.device
    assert drop == [
        fault["at_ms"] + 450,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert len(first) == 4
    for event, (name, frame, subscription) in zip(
        [*first, last],
        (
            ("massage_toggle", "5a010310305aa5", 0),
            ("massage_off", "5a010310306fa5", 0),
            ("massage_foot_toggle", "5a010310305aa5", 0),
            ("massage_head_toggle", "5a010310305aa5", 0),
            ("probe:massage_on", "5a0103103052a5", 1),
        ),
        strict=True,
    ):
        assert writes[name] == [(0, frame)]
        trigger = trace.operations[event[1] - 1]
        assert trigger.command == name
        assert event == [trigger.at_ms + 7, event[1], "notify", NOTIFY, SAMPLE, subscription]


def test_replay_detects_stop_in_place_of_the_preset_interrupt() -> None:
    snapshot = wire_store.load(family=SID)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        row = snapshot["scenarios"][SID]["commands"]["probe:interrupt_preset"]
        row["writes"][0][3] = STOP
        failure = runner.run(wire_snapshot.replay(snapshot, require_full=True))[SID]
        assert "command probe:interrupt_preset write 0" in failure
