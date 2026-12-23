"""A72 TBA5 wire examples and the UART session checks shared by A150-A154."""

from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.moteck_tba5 import Adapter, build

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
REQUEST = "b0020101b4"
ADDRESS = "b10700021122334455b9"
LOSS = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"
RECOVERY = "after_reconnect:back"
LOST_DETAIL = "The bed is not connected. Check that it is powered on and in range, then try again."
NO_MOTOR = "Contract Test Bed does not support this motor."
STOPS = ("head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all")
type Writes = dict[str, list[tuple[int, str]]]


def uart_session(
    family: str, sid: str, instant: int, *, response: bool, loss_ms: int, elapsed_ms: int
) -> tuple[dict, dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family=family)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    overlay = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    gatt = info["setup"]["gatt"]
    assert gatt["services"] == [[SERVICE, [RX, TX]]]
    props = gatt["properties"]
    assert props[TX] == ["notify"]
    assert props.get(RX, props.get("*")) == (
        ["write"] if response else ["write", "write-without-response"]
    )
    fault, reconnect = commands[LOSS], commands[RECONNECT]
    assert fault["elapsed_ms"] == elapsed_ms
    assert reconnect["at_ms"] == fault["at_ms"] + elapsed_ms
    assert reconnect["call"]["first_handle"] == 257
    assert reconnect["handles"] == [[258, RX], [259, TX]]
    assert [row for row in trace.device if row[2] != "notify"] == [
        [fault["at_ms"] + loss_ms, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    subscriptions = []
    writes: Writes = {name: [] for name in commands}
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == TX and not op.payload
            subscriptions.append((op.at_ms, op.command))
            request = [op.at_ms, ordinal, "notify", TX, REQUEST, len(subscriptions) - 1]
            assert request in trace.device
        else:
            assert op.characteristic == RX and op.kind is response
            writes[op.command].append(
                (op.at_ms - commands[op.command].get("at_ms", 0), op.payload.hex())
            )
    assert subscriptions == [(0, "connect"), (reconnect["at_ms"], RECONNECT)]
    if scanner := commands["connect"]["call"].get("scanner"):
        assert (scanner["backend"], scanner["write"], scanner["notify"]) == ("bluez", RX, TX)
        assert scanner["cccd"] == "00002902-0000-1000-8000-00805f9b34fb"
        assert scanner["source"] == bytes.fromhex(writes["connect"][0][1])[3:9].hex(":").upper()
    return info | overlay, commands, trace, writes


def leases(commands: dict, key: str, frame: str, gap: int, release: str | None = None) -> Writes:
    """Pin every refresh through renewal and both quiet periods after cleanup."""
    expected: Writes = {}
    for ending, deadline, following in (("expire", 2000, "lease:stop"), ("stop", 1375, LOSS)):
        name = f"lease:{ending}"
        row = commands[name]
        call = row["call"]
        assert (call["lease"], call["mode"], call["duration_ms"], call["renew_after_ms"]) == (
            ending,
            "stream",
            1200,
            800,
        )
        assert call["move"] == {"method": "hold_control", "args": [key, 30000], "kwargs": {}}
        assert call["end_after_ms"] == row["ended_ms"] == deadline
        held = [(at, frame) for at in range(0, deadline, gap)]
        assert row["before_release"] == len(held)
        assert commands[following]["at_ms"] >= row["at_ms"] + deadline + 2000
        if release:
            held.append((deadline, release))
            if ending == "stop":
                held.append((deadline + 7, release))
        expected[name] = held
    return expected


def check_adapter(
    family: str,
    sid: str,
    instant: int,
    frames: dict[str, str],
    gap: int,
    absent: set[str],
    *,
    taps: int,
    response: bool,
    address: str = ADDRESS,
) -> None:
    info, commands, trace, writes = uart_session(
        family, sid, instant, response=response, loss_ms=gap + 35, elapsed_ms=2 * gap
    )
    assert {name for name, row in commands.items() if row.get("intended")} == absent | {LOSS}
    for name in absent:
        row = commands[name]
        assert (row["status"], row["error"], row["detail"]) == (
            "error",
            "ServiceValidationError",
            NO_MOTOR,
        )
    fault = commands[LOSS]
    assert (fault["status"], fault["error"], fault["detail"]) == (
        "error",
        "BedNotConnectedError",
        LOST_DETAIL,
    )
    assert fault["call"]["args"] == ["back_down", 1000]
    reconnected = commands[RECONNECT]["at_ms"]
    assert commands[RECOVERY]["at_ms"] == reconnected + 7
    assert info["plan_end_ms"] == commands[RECOVERY]["at_ms"] + 480 + 7
    assert len(trace.device) == 3
    assert wire_contract.same_json(
        trace.published,
        [
            [t, event, "diagnostic", "adapter_reply_submitted", value]
            for t, event, value in (
                (0, 1, False),
                (commands["back_down"]["at_ms"], 1, True),
                (reconnected, 2, False),
                (reconnected, 3, False),
                (info["plan_end_ms"], 3, True),
            )
        ],
    )
    expected: Writes = {name: [] for name in (*STOPS, *absent)}
    expected["connect"] = expected[RECONNECT] = [(0, address)]
    expected[LOSS] = [(0, frames["back_down"]), (gap, frames["back_down"])]
    expected[RECOVERY] = [(t, frames["back_up"]) for t in range(0, 500, gap)]
    expected.update(leases(commands, "back_up", frames["back_up"], gap))
    for key, frame in frames.items():
        if key == "store":
            expected["button:moteck_store"] = [(0, frame)]
            continue
        held = [(t, frame) for t in range(0, 1000, gap)]
        expected[f"hold_{key}"] = held
        if key.startswith("all_"):
            expected[f"button:{key}"] = [(0, frame)]
            expected["button:moteck_release"] = []
        elif key.startswith("memory_"):
            expected[f"memory_recall_{key[-1]}"] = [(0, frame)]
            expected[f"recall_{key}"] = held
        else:
            axis, direction = key.split("_")
            action = axis + ("_open" if direction == "up" else "_close")
            tap = [(n * gap, frame) for n in range(taps)]
            expected[key] = expected[f"cover:{action}"] = tap
            expected[f"cover:{axis}_stop"] = []
            expected[f"stop:{action}"] = [(t, value) for t, value in tap if t < 300]
    assert writes == expected


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("single", [False, True])
def test_tba5_arrows_and_end_of_refresh(instant: int, single: bool) -> None:
    # A72 recheck, M01-M06. Both layouts use the first two words.
    frames = {"back_up": "b0051000c0010086", "back_down": "b0051000c0020087"}
    if not single:
        frames.update(legs_up="b0051000c0040089", legs_down="b0051000c008008d")
    check_adapter(
        "moteck_tba5",
        "moteck_tba5:single_motor" if single else "moteck_tba5",
        instant,
        frames,
        80,
        {"legs_up", "legs_down"} if single else set(),
        taps=10,
        response=single,
    )


def test_uart_requires_both_roles_on_one_service_and_honors_empty_properties() -> None:
    layout = {"services": {SERVICE: [RX, TX]}}
    route = Route("moteck_tba5", None, "arbitrary", layout, {})
    assert build(route)
    assert not build(replace(route, layout={"services": {SERVICE: [RX], "other": [TX]}}))
    assert not build(replace(route, entry_data={"motor_count": 3}))
    for properties in ({"*": []}, {TX: []}, {"*": ["write", "notify"], RX: []}, {RX: ["notify"]}):
        assert not build(replace(route, layout={**layout, "properties": properties}))
    explicit = {"*": [], RX: ["write-without-response"], TX: ["notify"]}
    assert build(replace(route, layout={**layout, "properties": explicit}))


def test_tba5_rejects_wrong_address_key_cadence_and_disconnected_writes() -> None:
    recipe = build(
        Route("moteck_tba5", None, "other", wire_inputs.case("moteck_tba5")[1], {"motor_count": 1})
    )
    assert recipe and isinstance(recipe.bed, Adapter)
    bed, notify = recipe.bed, Mock()
    up = bytes.fromhex("b0051000c0010086")
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("subscribe", "other", TX, b"", 0, notify)
    bed.respond_gatt("subscribe", SERVICE, TX, b"", 0, notify)
    notify.assert_called_once_with(TX, bytes.fromhex(REQUEST))
    with pytest.raises(ValueError, match="before address"):
        bed.respond("write", RX, up, 1, notify)
    with pytest.raises(ValueError, match="identity"):
        bed.respond("write", RX, bytes.fromhex("b107000280ff00a57f5d"), 2, notify)  # H01b
    bed.respond("write", RX, bytes.fromhex(ADDRESS), 3, notify)
    with pytest.raises(ValueError, match="identity"):
        bed.respond("write", RX, bytes.fromhex(ADDRESS), 4, notify)
    for data, error in (
        ("b0051000c0040089", "layout"),
        ("b0051000c0010087", "invalid"),
        ("b0051000c0000085", "layout"),
    ):
        with pytest.raises(ValueError, match=error):
            bed.respond("write", RX, bytes.fromhex(data), 5, notify)
    bed.respond("write", RX, up, 10, notify)
    with pytest.raises(ValueError, match="cadence"):
        bed.respond("write", RX, up, 89, notify)
    with pytest.raises(ValueError, match="same key"):
        bed.respond("write", RX, bytes.fromhex("b0051000c0020087"), 90, notify)
    bed.respond("write", RX, up, 90, notify)
    bed.respond("disconnect", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("write", RX, up, 110, notify)
    assert not bed.intended(LOSS, "BedNotConnectedError", LOST_DETAIL, declared=True)
    assert bed.intended("legs_up", "ServiceValidationError", NO_MOTOR, declared=False)
    assert not bed.intended("legs_up", "ServiceValidationError", NO_MOTOR, declared=True)
    assert not bed.intended("legs_up", "ServiceValidationError", "changed", declared=False)


async def test_tba5_without_an_adapter_cannot_start_an_exchange() -> None:
    scenario, layout = wire_inputs.case("moteck_tba5")
    capture = await wire_snapshot.capture_scenario(
        replace(scenario, scanner=None), layout, family="moteck_tba5"
    )
    for name in ("connect", "back_up"):
        row = capture["commands"][name]
        assert (
            row["error"] == "BedNotConnectedError" and not row["writes"] and "intended" not in row
        )
    assert "Choose a BlueZ adapter" in capture["commands"]["connect"]["detail"]


async def test_tba5_bad_request_after_reconnect_prevents_recovery() -> None:
    sid = "moteck_tba5"
    snapshot = wire_store.load(family=sid)
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    snapshot["scenarios"][sid]["info"]["device"][-1][4] = "b0020101b5"  # N01b
    assert RECOVERY in (await wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
