"""E6000 checks against the frozen com.richmat.eshinesleep 1.0.1 vectors."""

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.eshine import EshineBed, build
from scripts.wire_inputs import case

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FRAMED = "eshine:framed_endpoint"
_FRAMED_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_FIRST_NOTIFY = "00001235-0000-1000-8000-00805f9b34fb"
_WWR = "eshine:props_wwr"
_WRITE_ERROR = "Eshine write endpoint is not resolved"
_FAULT = "fault:link_loss"
_RECONNECT = f"reconnect:{_FAULT}"
_RECOVERED = "after_reconnect:head_down"

# All 23 live TX vectors in each format from vectors.json (E-COMMAND/E-BUILDER).
_COMPACT_FRAMES = {
    bytes([code])
    for code in bytes.fromhex(
        "00 24 25 26 27 3f 40 41 42 31 3c 4c 4e 48 5e 5f 63 61 46 45 69 66 6e"
    )
}
_FRAMED_FRAMES = {
    bytes.fromhex(frame)
    for frame in [
        "6e02010071",
        "6e01002493",
        "6e01002594",
        "6e01002695",
        "6e01002796",
        "6e01003fae",
        "6e010040af",
        "6e010041b0",
        "6e010042b1",
        "6e010031a0",
        "6e01003cab",
        "6e01004cbb",
        "6e01004ebd",
        "6e010048b7",
        "6e01005ecd",
        "6e01005fce",
        "6e010063d2",
        "6e010061d0",
        "6e010046b5",
        "6e010045b4",
        "6e010069d8",
        "6e010066d5",
        "6e01006edd",
    ]
}


def test_receiver_requires_subscription_exit_limit_and_stop() -> None:
    bed, notify = EshineBed(_WRITE, _NOTIFY, compact=True), Mock()

    def write(frame: str, now_ms: int) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(frame), now_ms, notify) == b""

    with pytest.raises(ValueError, match="GATT operation"):
        write("00", 0)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="ExitLimit before controls"):
        write("24", 0)
    write("00", 0)
    write("24", 100)
    with pytest.raises(ValueError, match="100 ms refreshes"):
        write("24", 199)
    write("24", 200)
    with pytest.raises(ValueError, match="STOP before another control"):
        write("31", 300)  # Flat is a valid preset, but cannot release the motor.
    with pytest.raises(ValueError, match="boundary without STOP"):
        bed.respond("before", "-", b"", 300, notify)
    write("6e", 300)
    bed.respond("before", "-", b"", 307, notify)

    with pytest.raises(ValueError, match="sent ExitLimit twice"):
        write("00", 400)
    notify.assert_not_called()


def test_framed_receiver_rejects_wrong_writer_and_checksum() -> None:
    bed, notify = EshineBed(_FRAMED_WRITE, _FIRST_NOTIFY, compact=False), Mock()
    with pytest.raises(ValueError, match="GATT operation"):
        bed.respond("subscribe", "d44bc439-abfd-45a2-b575-925416129601", b"", 0, notify)
    bed.respond("subscribe", _FIRST_NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="GATT operation"):
        bed.respond(
            "write", "00001234-0000-1000-8000-00805f9b34fb", bytes.fromhex("6e02010071"), 0, notify
        )
    bed.respond("write", _FRAMED_WRITE, bytes.fromhex("6e02010071"), 0, notify)
    with pytest.raises(ValueError, match="unknown Eshine frame"):
        bed.respond("write", _FRAMED_WRITE, bytes.fromhex("6e01002494"), 100, notify)
    bed.respond("write", _FRAMED_WRITE, bytes.fromhex("6e01002493"), 100, notify)
    bed.respond("write", _FRAMED_WRITE, bytes.fromhex("6e01006edd"), 200, notify)
    notify.assert_not_called()


@pytest.mark.parametrize(
    ("sid", "response", "writer", "notifier"),
    [
        ("eshine", False, _WRITE, _NOTIFY),
        ("eshine:props_write", True, _WRITE, _NOTIFY),
        (_FRAMED, True, _FRAMED_WRITE, _FIRST_NOTIFY),
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_capture_uses_artifact_endpoints_opcodes_and_both_lease_endings(
    sid: str, response: bool, writer: str, notifier: str, instant: int
) -> None:
    data = wire_store.load(family="eshine")
    scenario = data["scenarios"][sid]
    info, commands = scenario["info"], scenario["commands"]
    timeline = wire_contract.timeline(scenario, data["chars"], instant)

    framed = sid == _FRAMED
    setup, move, stop = ("6e02010071", "6e01002493", "6e01006edd") if framed else ("00", "24", "6e")
    assert timeline.operations[0] == (0, "connect", notifier, "notify", b"")
    traffic = [op for op in timeline.operations[1:] if op.command != _RECONNECT]
    assert all(op.characteristic == writer and op.kind is response for op in traffic)
    assert traffic[0] == (0, "connect", writer, response, bytes.fromhex(setup))
    assert {op.payload for op in traffic} == (_FRAMED_FRAMES if framed else _COMPACT_FRAMES)
    if sid != "eshine":
        assert timeline.device == []
    assert info["time_controls"] == []
    assert all(kind == "state" for _, _, kind, _, _ in timeline.published)
    assert [value for _, _, _, key, value in timeline.published if key == "massage_timer"] == [
        0,
        10,
        20,
        30,
    ]

    for end, deadline, stops in (("expire", 2000, (2000,)), ("stop", 1375, (1375, 1382))):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["renew_after_ms"] == 800
        assert row["call"]["duration_ms"] == 1200
        assert row["ended_ms"] == deadline
        moves = [(at, bytes.fromhex(move)) for at in range(0, deadline, 100)]
        assert row["before_release"] == len(moves)
        assert [(op.at_ms - row["at_ms"], op.payload) for op in traffic if op.command == name] == (
            moves + [(at, bytes.fromhex(stop)) for at in stops]
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_compact_head_refresh_disconnect_and_fresh_exit_limit(instant: int) -> None:
    data = wire_store.load(family="eshine")
    scenario = data["scenarios"]["eshine"]
    info = scenario["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(scenario["commands"], delta.get("commands", {})))
    operations, device, published = wire_contract.timeline(scenario, data["chars"], instant)
    fault = rows[_FAULT]
    assert rows["lease:stop"]["step"] < fault["step"]
    assert (fault["status"], fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "error",
        "BedNotConnectedError",
        "The bed is not connected. Check that it is powered on and in range, then try again.",
        107,
    )
    assert fault["intended"]
    start = fault["at_ms"]
    assert device == [[start + 103, f"before:{_FAULT}", "disconnect", "-", "", "link_loss"]]

    [(interrupted, completed_at)] = delta.get("interrupted_writes", info["interrupted_writes"])
    assert operations[interrupted - 2] == (start, _FAULT, _WRITE, False, b"\x24")
    assert operations[interrupted - 1] == (start + 100, _FAULT, _WRITE, False, b"\x24")
    assert completed_at == start + 107

    reconnect = rows[_RECONNECT]
    assert (reconnect["status"], reconnect["at_ms"], reconnect["call"]["first_handle"]) == (
        "ok",
        start + 107,
        257,
    )
    assert reconnect["handles"] == [[258, _WRITE], [259, _NOTIFY]]
    assert rows[_RECOVERED]["status"] == "ok"
    assert operations[interrupted:] == [
        (start + 107, _RECONNECT, _NOTIFY, "notify", b""),
        (start + 107, _RECONNECT, _WRITE, False, b"\x00"),
        *((start + t, _RECOVERED, _WRITE, False, b"\x25") for t in (114, 214, 314)),
        (start + 364, _RECOVERED, _WRITE, False, b"\x6e"),
    ]
    resets = [(at, value) for at, _, _, _, value in published if at >= start]
    assert resets and set(resets) == {(start + 107, None)}


@pytest.mark.parametrize("instant", [0, 1])
def test_wwr_only_refuses_without_traffic_and_keeps_cover_failures(instant: int) -> None:
    data = wire_store.load(family="eshine")
    scenario = data["scenarios"][_WWR]
    info, commands = scenario["info"], scenario["commands"]
    delta = info["second"]["commands"] if instant else {}
    timeline = wire_contract.timeline(scenario, data["chars"], instant)
    assert timeline == ([], [], [])
    connect = delta.get("connect", commands["connect"])
    assert connect["status"] == "error"
    assert (connect["error"], connect["detail"]) == (
        "ValueError",
        "Eshine requires exactly one complete supported write/notify endpoint",
    )
    assert len(commands) == 61
    for key, row in wire_contract.ordered(commands, delta):
        if key == "connect":
            continue
        assert (row["status"], row["error"], row["detail"]) == (
            "error",
            "ConnectionError",
            _WRITE_ERROR,
        )
        assert row["intended"] and row["writes"] == []


def test_wwr_only_requires_the_exact_cover_failure_detail() -> None:
    scenario, layout = case(_WWR)
    recipe = build(
        Route(scenario.bed_type, scenario.protocol_variant, "independent-label", layout, {})
    )
    assert recipe is not None
    name = "cover:head_open"
    altered = "Eshine write endpoint lost"
    assert recipe.bed.intended(name, "ConnectionError", _WRITE_ERROR, declared=True)
    assert recipe.bed.intended(name, "ConnectionError", altered, declared=True) is None


async def test_replay_rejects_mutated_framed_stop() -> None:
    data = wire_store.load(family="eshine")
    assert await wire_snapshot.replay(data, [_FRAMED], require_full=True) == {}
    release = data["scenarios"][_FRAMED]["commands"]["lease:expire"]["writes"][-1]
    assert release[3] == "6e01006edd"
    release[3] = "6e010031a0"  # Valid Flat frame, invalid release.
    failures = await wire_snapshot.replay(data, [_FRAMED], require_full=True)
    assert "command lease:expire write" in failures[_FRAMED]


async def test_replay_rejects_wwr_refusal_after_write_property_is_restored() -> None:
    data = wire_store.load(family="eshine")
    assert await wire_snapshot.replay(data, [_WWR], require_full=True) == {}
    properties = data["scenarios"][_WWR]["info"]["setup"]["gatt"]["properties"]
    assert properties[_WRITE] == ["write-without-response"]
    properties[_WRITE].append("write")
    failures = await wire_snapshot.replay(data, [_WWR], require_full=True)
    assert "connect" in failures[_WWR]
