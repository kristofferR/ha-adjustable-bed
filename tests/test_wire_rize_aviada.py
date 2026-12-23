"""A175 RIZE_LEG literals, write qualification and release timing."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from custom_components.adjustable_bed.errors import BedNotConnectedError
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.rize_aviada import Aviada

UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
LIFT_STOP = "5a010310300fa5"
MASSAGE_RELEASE = "5a010310306ca5"
MASSAGE_UP = "5a0103104060a5"


def test_wire_scopes_and_session_state() -> None:
    receiver, notify = Aviada(), Mock()

    def send(plain_hex: str, ms: int = 0) -> None:
        receiver.respond_gatt("write", UART, RX, bytes.fromhex(plain_hex), ms, notify)

    with pytest.raises(ValueError, match="requires SessionOpen"):
        send("5a0103104004a5")
    send("5a0b00a5")
    send("5a0103104004a5")  # E07/E08 live Leg direction, not the orphan 30 04.
    send(MASSAGE_UP)
    with pytest.raises(ValueError, match="200 ms refresh cadence"):
        send(MASSAGE_UP, 199)
    send(MASSAGE_UP, 200)
    send(MASSAGE_RELEASE, 205)
    assert receiver.lift == "leg up" and not receiver.repeating
    with pytest.raises(ValueError, match="lift still active"):
        receiver.respond("before", "-", b"", 206, notify)
    send(LIFT_STOP, 207)
    assert receiver.lift is None
    send(MASSAGE_UP, 210)
    send(MASSAGE_UP, 410)
    send(LIFT_STOP, 420)
    with pytest.raises(ValueError, match="massage adjustment still active"):
        receiver.respond("before", "-", b"", 421, notify)
    send(MASSAGE_RELEASE, 422)

    with pytest.raises(ValueError, match="unknown Aviada alternate command 06"):
        send("5a0103104006a5")  # Signed dispatcher literal without a live RIZE_LEG caller.
    with pytest.raises(ValueError, match="unexpected Aviada GATT operation"):
        receiver.respond("subscribe", TX, b"", 423, notify)
    send("5a0d00a5")
    with pytest.raises(ValueError, match="requires SessionOpen"):
        send(LIFT_STOP)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_lift_and_massage_timing(instant: int) -> None:
    snapshot = wire_store.load(family="rize_aviada")
    case = snapshot["scenarios"]["rize_aviada"]
    wire_store.require_full(case)
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    rows = dict(
        wire_contract.ordered(
            case["commands"],
            case["info"]["second"]["commands"] if instant else {},
        )
    )

    def relative(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload.hex())
            for op in timeline.operations
            if op.command == name
        ]

    assert case["info"]["time_controls"] == []
    assert not timeline.published
    assert all(op.characteristic == RX and op.kind is True for op in timeline.operations)
    assert relative("connect") == [(0, "5a0b00a5")]
    assert relative("cover:legs_open") == [(0, "5a0103104004a5"), (200, LIFT_STOP)]
    assert relative("timed:leg_ceiling") == [(0, "5a0103104004a5"), (10_000, LIFT_STOP)]
    assert relative("stop_all") == [(0, LIFT_STOP)]

    for end, ended in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "latched" and row["call"]["ceiling_ms"] == 10_000
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (ended, 1)
        frames = [(0, "5a0103104001a5"), (ended, LIFT_STOP)]
        if end == "stop":
            frames.append((ended + 7, LIFT_STOP))
        assert relative(name) == frames

    assert relative("button:rize_aviada_massage_up_held") == [(0, MASSAGE_RELEASE), (7, MASSAGE_UP)]
    assert relative("hold_massage_up_held") == [
        *((ms, MASSAGE_UP) for ms in range(0, 1001, 200)),
        (1007, MASSAGE_RELEASE),
    ]
    assert relative("stop:massage_hold") == [
        (0, MASSAGE_UP),
        (200, MASSAGE_UP),
        (400, MASSAGE_UP),
        (450, MASSAGE_RELEASE),
        (457, LIFT_STOP),
    ]
    assert relative("button:rize_aviada_massage_start") == [
        (0, "5a0103103060a5"),
        (7, "5a0103103062a5"),
        (14, "5a0103103052a5"),
    ]
    assert relative("button:rize_aviada_save_incline") == [(0, "5a0103103028a5")]
    assert relative("preset_incline") == [(0, "5a0103103018a5")]
    assert relative("disconnect") == [(0, "5a0d00a5")]

    fault = "fault:link_loss"
    reconnect = f"reconnect:{fault}"
    assert rows[fault]["intended"] and relative(fault) == [(0, "5a0103104005a5")]
    assert timeline.device == [
        [rows[fault]["at_ms"] + 175, f"before:{fault}", "disconnect", "-", "", "link_loss"]
    ]
    assert rows[reconnect]["handles"] == [[258, RX]]
    assert relative(reconnect) == [(0, "5a0b00a5")]
    assert relative("after_reconnect:stop") == [(0, LIFT_STOP)]
    for name in ("lumbar_up", "lumbar_down", "refuse:hold_past_ceiling"):
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
        expected = (
            "Choose a hold duration from 1 to 10000 milliseconds."
            if name == "refuse:hold_past_ceiling"
            else "Choose a head, foot or massage intensity hold."
        )
        assert rows[name]["detail"] == expected
        assert not relative(name)
    assert (
        Aviada().intended(
            "lumbar_down",
            "ServiceValidationError",
            "Different refusal.",
            declared=False,
        )
        is None
    )


async def test_accepts_write_without_response_on_the_selected_writer() -> None:
    scenario, layout = wire_inputs.case("rize_aviada")
    layout["properties"][RX] = ["write-without-response"]
    case = await wire_snapshot.capture_scenario(scenario, layout)
    assert case["commands"]["connect"]["writes"] == [[0, RX, False, "5a0b00a5", 1, 0]]
    assert case["commands"]["stop_all"]["writes"] == [[0, RX, False, LIFT_STOP, 1, 0]]
    assert case["commands"]["disconnect"]["writes"] == [[0, RX, False, "5a0d00a5", 1, 0]]


@pytest.mark.parametrize("gate", ["advertisement", "characteristic", "backend", "confirmation"])
async def test_refuses_unqualified_route_without_writing(gate: str) -> None:
    scenario, layout = wire_inputs.case("rize_aviada")
    if gate == "advertisement":
        # Advertise the same UART UUID bytes as service data (AD type 21).
        scenario = replace(scenario, advertisement_hex="11219ecadc240ee5a9e093f3a3b50100406e")
    elif gate == "characteristic":
        layout["properties"][RX] = ["read"]
    elif gate == "backend":
        assert scenario.scanner is not None
        scenario = replace(scenario, scanner={**scenario.scanner, "backend": "adapter"})
    else:
        scenario = replace(scenario, entry_data={})

    receiver_detail = (
        "Home Assistant could not verify the selected address, recent Nordic UART advertisement "
        "and Bluetooth control channel for the Rize Aviada receiver."
    )
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
    with wire_snapshot.virtual_time(clock):
        if gate == "confirmation":
            with pytest.raises(BedNotConnectedError) as error:
                await wire_snapshot._build(scenario, client)
            assert str(error.value) == receiver_detail
        else:
            controller = await wire_snapshot._build(scenario, client)
            connect = await wire_snapshot._connect(controller, recorder, clock)
            detail = (
                "This Bluetooth connection cannot safely submit Rize Aviada controls. "
                "Select a compatible adapter or ESPHome Bluetooth proxy."
                if gate == "backend"
                else receiver_detail
            )
            assert (connect["error"], connect["detail"]) == ("BedNotConnectedError", detail)
    assert not recorder.operations and not recorder.device and not recorder.published


async def test_replay_distinguishes_lift_and_massage_release() -> None:
    snapshot = wire_store.load(family="rize_aviada")
    rows = snapshot["scenarios"]["rize_aviada"]["commands"]
    rows["lease:expire"]["writes"][-1][3] = MASSAGE_RELEASE
    failures = await wire_snapshot.replay(snapshot, ["rize_aviada"], require_full=True)
    assert "lease:expire" in failures["rize_aviada"]
