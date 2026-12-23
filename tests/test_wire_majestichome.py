"""Majestic Home 1.0.4 product, clock, release and notification vectors."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.majestichome import build

_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_CLOCK = (
    ("6e200c080201695735a5003f", "6e200d080301380102030405ee"),
    ("6e200c0802016a57eef00549", "6e200d08030138071002133843"),
)
_SYNC = (
    ("6e200c080201695735c0005a", "6e200d08030138010203042009"),
    ("6e200c0802016a57ef0b0565", "6e200d08030138071002141723"),
)
_LIST = "6e2008050100009c"
_ENABLED = "6e200d0501020100071e2ef9f0"


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family="majestichome")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    overlay = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay))
    return rows, wire_contract.timeline(case, snapshot["chars"], instant)


def _writes(stream: wire_contract.Timeline, name: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == name and op.kind is False]


def test_receiver_rejects_wrong_order_side_frame_and_missing_release() -> None:
    scenario, layout = wire_inputs.case("majestichome")
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "example", layout, {}))
    assert recipe
    bed = recipe.bed
    replies: list[tuple[str, str]] = []

    def send(value: str, at: int, action: str = "write", uuid: str = _TX) -> None:
        bed.respond(
            action,
            uuid,
            bytes.fromhex(value),
            at,
            lambda target, data: replies.append((target, data.hex())),
        )

    with pytest.raises(ValueError, match="GATT"):
        send("", 0, "subscribe")
    send("", 0, "subscribe", _RX)
    with pytest.raises(ValueError, match="ExitLimit"):
        send("6e08010178", 100)
    send("6e02010071", 100)
    send("6e200c0802016553f100014f", 200)
    with pytest.raises(ValueError, match="calendar"):
        send("6e08010178", 300)
    send("6e200d080301360102030405ec", 300)
    send("6e08010178", 600)
    assert replies == [(_RX, "6e09010078")]
    with pytest.raises(ValueError, match="checksum"):
        send("6e01002494", 700)
    with pytest.raises(ValueError, match="side"):
        send("6e01012494", 700)
    send("6e01002493", 700)
    with pytest.raises(ValueError, match="STOP"):
        send("", 800, "before", "-")
    with pytest.raises(ValueError, match="STOP"):
        send("6e010031a0", 800)
    send("6e01006edd", 800)
    send("", 900, "before", "-")
    assert (
        bed.intended(
            "alarm:new",
            "timeout",
            "The requested Majestic Home settings were not received",
            declared=True,
        )
        is None
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_layout_controls_match_frozen_keys_and_release(instant: int) -> None:
    snapshot = wire_store.load(family="majestichome")
    evidence = Path(__file__).parent / "fixtures/majestichome"
    vectors = json.loads((evidence / "protocol.json").read_bytes())
    routes = {
        row["service"].lower(): (row["write"].lower(), row["declared_notify"].lower(), row["wire"])
        for row in json.loads((evidence / "gatt.json").read_bytes())
    }
    captured: set[str] = set()
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        info = case["info"]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        if sid == "majestichome:props_wwr":
            assert rows["connect"]["error"] == "ValueError" and rows["connect"]["intended"]
            assert not stream.operations and not stream.device
            continue
        ((service, chars),) = info["setup"]["gatt"]["services"]
        tx, rx, wire = routes[service]
        assert chars == [tx, rx]
        assert stream.operations[0] == (0, "connect", rx, "notify", b"")
        assert all(
            (op.characteristic == rx and op.kind == "notify")
            or (op.characteristic == tx and op.kind is False)
            for op in stream.operations
        )
        assert all(event[3] == rx for event in stream.device if event[2] == "notify")
        raw = wire == "P1"
        product = info["setup"]["protocol_variant"]
        stop = "6e" if raw else "6e01006edd"
        startup = ["00" if raw else "6e02010071"]
        if product in ("FARM", "JLRM"):
            startup.extend(_CLOCK[instant])
        assert _writes(stream, "connect") == [*startup, "01" if raw else "6e08010178"]
        captured.update(op.payload.hex() for op in stream.operations if op.kind is False)
        if product == "none":
            assert info["no_lease"] and not stream.device
            assert rows["head_up"]["intended"] and rows["feet_up"]["intended"]
            continue
        if product == "JHRN":
            up = "29" if raw else "6e01002998"
            assert rows["head_up"]["intended"] and not _writes(stream, "head_up")
            assert _writes(stream, "legs_up") == [up] * 9 + [stop]
        else:
            up = "24" if raw else "6e01002493"
        for name, end, count, release in (
            ("lease:expire", 2000, 18, [2019]),
            ("lease:stop", 1275, 11, [1275, 1375]),
        ):
            row = rows[name]
            assert (row["call"]["renew_after_ms"], row["ended_ms"], row["before_release"]) == (
                800,
                end,
                count,
            )
            assert [
                (op.at_ms - row["at_ms"], op.payload.hex())
                for op in stream.operations
                if op.command == name
            ] == [
                *((100 + i * 107, up) for i in range(count)),
                *((at, stop) for at in release),
            ]
            samples = []
            for n, (t, trigger, kind, _, payload, _) in enumerate(stream.device, 1):
                if kind != "notify" or not row["at_ms"] <= t < row["at_ms"] + end:
                    continue
                op = stream.operations[trigger - 1]
                assert (op.command, op.payload.hex(), t - op.at_ms) == (name, up, 7)
                state = next(
                    value
                    for at, seen, _, key, value in stream.published
                    if (at, seen, key) == (t, n, "majestichome_observations")
                )
                assert state["motor_no"] == (2 if product == "JHRN" else 1)
                assert state["status"] == 1 and state["angle"] == bytes.fromhex(payload)[3]
                samples.append(state["angle"])
            assert samples == ([20, 24, 28, 32, 37] if name == "lease:expire" else [39, 43, 47])
    assert all(v["expected_bytes"] in captured for v in vectors if v["protocol"] in ("P1", "P2"))


@pytest.mark.parametrize("instant", [0, 1])
def test_alarms_require_the_live_menu_and_preserve_readback_fields(instant: int) -> None:
    rows, stream = _run("majestichome", instant)
    assert _writes(stream, "sync_clock") == list(_SYNC[instant])
    assert stream.device[0] == [614, 5, "notify", _RX, "6e09010078", 0]
    assert [
        614,
        1,
        "state",
        "majestichome_observations",
        {"clock_available": True},
    ] in stream.published
    assert _writes(stream, "alarm:new") == ["6e200d0501010100071e2ef9ef"]
    assert _writes(stream, "alarm:disable") == [_LIST, "6e200d0501010100071e2ef8ee"]
    assert _writes(stream, "alarm:read") == _writes(stream, "alarm:empty") == [_LIST]
    assert _writes(stream, "alarm:delete") == ["6e2008050201019f"]
    replies = [
        (i, event) for i, event in enumerate(stream.device, 1) if event[4].startswith("6e200d05")
    ]
    assert [event[4] for _, event in replies] == [_ENABLED, "6e200d0501020100071e2ef8ef"]
    for (i, event), cmd, mask in zip(
        replies, ("alarm:disable", "alarm:read"), (249, 248), strict=True
    ):
        op = stream.operations[event[1] - 1]
        assert (op.command, op.payload.hex()) == (cmd, _LIST)
        record = {"number": 1, "reserved": 0, "hour": 7, "minute": 30, "preset": 46, "repeat": mask}
        assert [event[0], i, "state", "majestichome_alarms", [record]] in stream.published
    assert [
        row[4]
        for row in stream.published
        if row[3] == "majestichome_alarms"
        and rows["alarm:empty"]["at_ms"] <= row[0] < rows["fault:link_loss"]["at_ms"]
    ] == [[]]
    blocked, silent = _run("majestichome:FARM:w1", instant)
    assert blocked["alarm:new"]["status"] == "timeout" and blocked["alarm:new"]["intended"]
    assert _writes(silent, "alarm:new") == ["6e08010178"]
    assert not any(event[4] == "6e09010078" for event in silent.device)


@pytest.mark.parametrize("instant", [0, 1])
def test_zone_off_is_specific_to_farm(instant: int) -> None:
    rows, lumbar = _run("majestichome:JLRM:w2", instant)
    _, farm = _run("majestichome:FARM:n1", instant)
    for zone, off, first in (("head", "98", "6e01009908"), ("foot", "9c", "6e01009d0c")):
        name = f"massage_{zone}_0"
        assert rows[name]["intended"] and not _writes(lumbar, name)
        assert _writes(lumbar, f"massage_{zone}_1") == [first]
        assert _writes(farm, name) == [off]
    assert _writes(lumbar, "button:majestichome_massage_off") == ["6e01005ecd"]
    assert _writes(lumbar, "cover:lumbar_open") == ["6e01003fae"] * 9 + ["6e01006edd"]
    assert _writes(farm, "button:majestichome_memory_2_save") == ["2c"]
    assert _writes(farm, "alarm:new") == ["6e200d0501010100071e2ef9ef"]


@pytest.mark.parametrize("instant", [0, 1])
def test_link_loss_clears_motion_before_rebinding(instant: int) -> None:
    rows, stream = _run("majestichome", instant)
    fault = rows["fault:link_loss"]
    assert _writes(stream, "fault:link_loss") == ["6e01002594"]
    assert fault["elapsed_ms"] == 207 and fault["intended"]
    (loss,) = [i for i, event in enumerate(stream.device) if event[2] == "disconnect"]
    assert stream.device[loss] == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    moving = stream.device[loss - 1]
    assert moving[0] == fault["at_ms"] + 107 and moving[4] == "6e90353265"
    assert stream.operations[moving[1] - 1].command == "fault:link_loss"
    assert [
        fault["at_ms"] + 150,
        loss + 1,
        "state",
        "majestichome_observations",
        {},
    ] in stream.published
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
    assert stream.device[loss + 1][3:] == [_RX, "6e09010078", 1]
    assert _writes(stream, "fault:recovered") == ["6e01002594"] * 5 + ["6e01006edd"]
    assert stream.device[-2][3:] == [_RX, "6e90352d60", 1]


def test_only_enabled_local_alarms_count_at_both_instants() -> None:
    case = wire_store.load(family="majestichome")["scenarios"]["majestichome"]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    row = case["commands"]["alarm:new"]
    data = row["call"]["data"]
    assert not wire_contract.missing_time_controls(case)
    second = case["info"]["second"]["commands"]
    second["alarm:new"] = {**row, "call": {**row["call"], "data": {**data, "operation": "set"}}}
    assert not wire_contract.missing_time_controls(case)
    invalid_values = (
        {"enabled": False},
        {"operation": "list"},
        {"operation": "toggle"},
        {"hour": None},
        {"minute": True},
        {"hour": 24},
        {"minute": 60},
        {"hour": -1},
        {"minute": -1},
    )
    invalid = [{**data, **change} for change in invalid_values]
    invalid.extend({k: v for k, v in data.items() if k != field} for field in ("hour", "minute"))
    for request in invalid:
        second["alarm:new"] = {**row, "call": {**row["call"], "data": request}}
        assert wire_contract.missing_time_controls(case) == {"alarm"}


def test_replay_rejects_a_different_valid_alarm_before_toggle() -> None:
    snapshot = wire_store.load(family="majestichome")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, ["majestichome"], require_full=True)) == {}
        reply = next(
            event
            for event in snapshot["scenarios"]["majestichome"]["info"]["device"]
            if event[4] == _ENABLED
        )
        reply[4] = "6e200d0501020100071f2ef9f1"
        diff = runner.run(wire_snapshot.replay(snapshot, ["majestichome"], require_full=True))
    assert "alarm:disable" in diff["majestichome"]
