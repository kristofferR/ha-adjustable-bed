"""AMADA batches, isolated gestures and marker-specific state on the wire."""

import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.amada import build

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_VECTORS = json.loads((Path(__file__).parent / "fixtures/amada/vectors.json").read_bytes())
_SELECTORS = (("amada", "00"), ("amada:a", "aa"), ("amada:b", "bb"))


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(("sid", "side"), _SELECTORS)
def test_selector_batches_and_releases(sid: str, side: str, instant: int) -> None:
    snapshot = wire_store.load(family="amada")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == ["clock", "alarm"] and not info.get("interrupted_writes")
    assert info["setup"]["gatt"] == {
        "services": [[_SERVICE, [_TX, _RX]]],
        "properties": {_TX: ["write-without-response"], _RX: ["notify"]},
    }
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in ops:
        if op.kind == "notify":
            assert op.characteristic == _RX and op.command in (
                "connect",
                "reconnect:fault:link_loss",
            )
        else:
            assert op.kind is False and op.characteristic == _TX
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert {op.payload for op in ops if op.payload.startswith(b"\x05\x02")} == {
        bytes.fromhex(v["expected_bytes"])
        for v in _VECTORS
        if v["kind"] == "command" and v["inputs"]["selector"] == int(side, 16)
    }
    for name, clock in (
        ("connect", ("07041a010205030405", "07041a071004021338")[instant]),
        ("sync_clock", ("07041a010205030421", "07041a071004021418")[instant]),
        ("reconnect:fault:link_loss", ("07041a010205030520", "07041a071004021517")[instant]),
    ):
        if name.startswith("reconnect") and side != "00":
            continue
        frames = [clock] * 4 + ["00b0", "00b0", "00c0", "00c0"]
        prefix = [] if name == "sync_clock" else [(0, "")]
        assert writes[name] == [*prefix, *((i * 100, frame) for i, frame in enumerate(frames))]
    stop = "050200000000" + side
    up = "050200000001" + side
    memory = "050200010000" + side
    assert writes["memory_recall_1"] == [*((t, memory) for t in range(0, 400, 100)), (400, stop)]
    assert writes["memory_program_1"] == [(t, memory) for t in range(0, 6000, 100)]
    assert writes["stop_after_flat"] == [
        *((t, "050208000000" + side) for t in range(0, 400, 100)),
        (400, stop),
        (407, up),
        (507, up),
        (514, stop),
    ]
    assert writes["button:amada_reset"] == [
        *((t, "050208001000" + side) for t in range(0, 6000, 100)),
        (6000, stop),
    ]
    for name, key, queries in (
        ("lights_toggle", "050200020000", 4),
        ("button:amada_foot_strength_down", "050201000000", 2),
    ):
        assert writes[name] == [
            (100 * i, frame) for i, frame in enumerate([key + side] * 4 + ["00b0"] * queries)
        ]
    for key in ("lumbar_up", "lumbar_down", "lights_on", "lights_off"):
        assert rows[key]["error"] == "KeyError" and rows[key]["intended"] and not writes[key]
    # The pulse starting at expiry settles before cleanup. Explicit STOP also
    # runs in a fresh command after releasing the interrupted stream.
    for name, end, stops in (("lease:expire", 2000, [2007]), ("lease:stop", 1375, [1375, 1382])):
        row = rows[name]
        assert row["call"]["mode"] == "stream"
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert row["ended_ms"] == end
        pulses = [(t, up) for t in range(0, end + 1, 100)]
        assert row["before_release"] == len(pulses)
        assert writes[name] == [*pulses, *((t, stop) for t in stops)]

    if side == "bb":
        assert writes["alarm:disable_initial"] == [
            *((t, "00c0") for t in range(0, 400, 100)),
            (307, "0705010917050000bb"),
        ]
    # 02:45 is tomorrow (Saturday) in UTC and today (Thursday) in Kathmandu.
    once = ("07054009022d00", "07051009022d00")[instant]
    assert writes["alarm:weekdays"] == [(0, "0705be01071e0001" + side)]
    assert writes["alarm:once"] == [(0, once + "01" + side)]
    assert writes["alarm:disable"] == [
        *((t, "00c0") for t in range(0, 400, 100)),
        (307, once + "00" + side),
    ]
    assert [
        (at, value)
        for at, _, _, key, value in published
        if key == "amada_alarm_submitted" and value is not None
    ] == [(op.at_ms + 7, op.payload.hex()) for op in ops if op.payload.startswith(b"\x07\x05")]
    if side == "00":
        fault = rows["fault:link_loss"]
        assert (
            fault["intended"] and fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 200
        )
        assert writes["fault:link_loss"] == [(0, up), (100, up)]
        assert [
            fault["at_ms"] + 155,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in device
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
        assert writes["after_reconnect:back_down"] == [
            *((t, "05020000000200") for t in range(0, 1000, 100)),
            (1000, stop),
        ]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(("sid", "side"), _SELECTORS)
def test_reports_follow_selected_side_and_fresh_alarm(sid: str, side: str, instant: int) -> None:
    snapshot = wire_store.load(family="amada")
    ops, device, published = wire_contract.timeline(
        snapshot["scenarios"][sid], snapshot["chars"], instant
    )
    events: dict[str, list[int]] = defaultdict(list)
    for index, (t, trigger, kind, uuid, packet, sub) in enumerate(device, 1):
        if kind == "disconnect":
            continue
        op = ops[trigger - 1]
        assert (kind, uuid, t, sub) == (
            "notify",
            _RX,
            op.at_ms + 7,
            int(op.command.startswith("reconnect")),
        )
        assert packet.startswith({"00b0": "a50b0e", "00c0": "a50c0e"}[op.payload.hex()])
        events[op.command].append(index)

    def state(index: int) -> dict:
        return {
            key.removeprefix("amada_"): value
            for at, count, kind, key, value in published
            if count == index
            and at == device[index - 1][0]
            and kind == "state"
            and value is not None
        }

    first, _, alarm, duplicate = events["connect"]
    assert device[first - 1][4] == "a50b0eaa000001020400bb025903030601"
    assert device[alarm - 1][4] == "a50c0eaabe01071e0000bb010917050001"
    assert not state(duplicate)  # Identical alarm report inside 500 ms.
    assert state(first) == {
        "massage_time_bucket": 0 if side == "aa" else 2,
        "massage_head": 0 if side == "aa" else 2,
        "massage_foot": 0 if side == "aa" else 3,
        "massage_mode": 0 if side == "aa" else 3,
        "massage_on": side != "aa",
        "light": side != "aa",
    }
    assert state(alarm)["alarm_time"] == ("07:30" if side == "aa" else "23:05")
    # In AB the lit marker changes to A while massage is still running on B.
    toggle = events["lights_toggle"][0]
    assert state(toggle)["light"] is (side != "bb")
    if side == "00":
        assert device[toggle - 1][4] == "a50b0eaa000001020401bb025903030600"
        assert state(toggle)["massage_head"] == 2
    assert state(events["massage_toggle"][0])["massage_on"] is (side != "bb")
    assert state(events["button:amada_timer_step"][0])["massage_time_bucket"] == (
        1 if side == "bb" else 2
    )
    assert state(events["alarm:read_weekdays"][0]) == {
        "alarm_time": "07:30",
        "alarm_enabled": True,
        "alarm_repeat": 190,
        "alarm_kind": 1,
    }
    for key, enabled in (
        ("alarm:read_once", True),
        ("alarm:disable", True),
        ("alarm:read_disabled", False),
    ):
        assert state(events[key][0]) == {
            "alarm_time": "02:45",
            "alarm_enabled": enabled,
            "alarm_repeat": (64, 16)[instant],
            "alarm_kind": 9,
        }
    if side == "00":
        again = events["reconnect:fault:link_loss"]
        assert state(again[2]) == state(events["alarm:read_disabled"][0])


def test_amada_checks_clock_selector_and_release() -> None:
    _, layout = wire_inputs.case("amada:a")
    route = Route("amada", None, "renamed", layout, {"product_type": "a"})
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="clock batch"):
        write("050200000001aa")
    with pytest.raises(ValueError, match="weekday"):
        write("07041b010307173b3a")  # Sunday is zero.
    for clock in ("07041a0b1b0508090a", "07041b010300173b3a"):
        write(clock)
        with pytest.raises(ValueError, match="out of order"):
            write("00b0")
        for frame in [clock] * 3 + ["00b0"] * 2 + ["00c0"] * 2:
            write(frame)
    with pytest.raises(ValueError, match="selector"):
        write("050200000001bb")
    write("050200000001aa")
    with pytest.raises(ValueError, match="before STOP"):
        write("00b0")
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 0, notify)
    write("050200000000aa")
    bed.respond("before", "-", b"", 0, notify)
    assert bed.intended("lights_on", "KeyError", "'light_off'", declared=False) is None
    assert bed.intended("lights_on", "KeyError", "'light_on'", declared=True) is None
    layout["properties"] = {"*": ["notify", "write-without-response"], _TX: []}
    assert build(route) is None


async def test_replay_rejects_an_older_valid_alarm_before_disable() -> None:
    snapshot = wire_store.load(family="amada")
    case = snapshot["scenarios"]["amada:b"]
    ops, _, _ = wire_contract.timeline(case, snapshot["chars"], 0)
    events = case["info"]["device"]
    earlier = next(
        event[4] for event in events if ops[event[1] - 1].command == "alarm:read_weekdays"
    )
    for event in events:
        if ops[event[1] - 1].command == "alarm:disable":
            assert event[4] != earlier
            event[4] = earlier
    failures = await wire_snapshot.replay(snapshot, ["amada:b"], require_full=True)
    assert "command alarm:disable write" in failures["amada:b"]
