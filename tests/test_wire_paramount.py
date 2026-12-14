"""Independent Bed Operation 3.0.4 P1 examples and session assertions."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.paramount import Paramount, build
from tests.paramount_vectors import CONTROLS, MEMORY1, QUERIES

_WRITE = "34670381-0ca7-47bc-abe3-e1e0dbf25240"
_INDICATE = "34670381-0ca7-47bc-abe3-e1e0dbf25241"
_SERIAL = "4e87d8b0-a810-44da-bd51-e4f983ed88a0"
_OBSERVE = "408100c1"
_DEVICE = "408200c2"
_SETTINGS = "408300c3"
_NEUTRAL = "4084050000000000c1"
_HEAD_UP = "4084050200000000c3"
_HEAD_DOWN = "4084050300000000c2"
_AUTH = "408608415554485f524551df"


def test_receiver_gates_discovery_and_evolves_position_until_neutral() -> None:
    _, layout = wire_inputs.case("paramount")
    recipe = build(Route("paramount", None, "independent-label", layout, {}))
    assert recipe is not None and isinstance(recipe.bed, Paramount)
    wrong_properties = {**layout["properties"], _INDICATE: ["notify"]}
    assert (
        build(Route("paramount", None, "paramount", {**layout, "properties": wrong_properties}, {}))
        is None
    )
    bed = recipe.bed
    replies: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _INDICATE
        replies.append(frame.hex())

    def write(raw: str, at_ms: int = 0) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(raw), at_ms, notify) == b""

    with pytest.raises(ValueError, match="indication channels"):
        write(_OBSERVE)
    bed.respond("subscribe", _INDICATE, b"", 0, notify)
    write(_OBSERVE)
    with pytest.raises(ValueError, match="observe ready"):
        write(_DEVICE)
    for query in (_OBSERVE, _DEVICE, _SETTINGS):
        write(query)
    assert replies == [
        "40010105",
        "40010106",
        "40020e000102030405144608091f0b0c0d",
        "40030c000102031e0a28004b1eff05",
    ]
    assert bed.respond("read", _SERIAL, b"", 0, notify).hex() == "0123456789ab"

    # A single changed checksum byte must leave the actuator untouched.
    with pytest.raises(ValueError, match="XOR"):
        write("4084050200000000c2")
    assert bed.motion == 0
    write(_HEAD_UP)
    write(_HEAD_UP, 500)
    with pytest.raises(ValueError, match="without neutral release"):
        bed.respond("before", "-", b"", 750, notify)
    write(_NEUTRAL, 1000)
    write(_NEUTRAL, 1500)
    assert replies[-4:] == [
        "400407021e0a2805a8ff",
        "400407021f0a2805a8ff",
        "40040700200a2805a8ff",
        "40040700200a2805a8ff",
    ]
    bed.respond("before", "-", b"", 1500, notify)
    write("408405174b1eff0579", 1500)  # Report M2, including absent height.
    write(_NEUTRAL, 2500)
    assert bed.posture == bytes((34, 12, 40, 5))

    write("40850c200102031e0a28004b1eff057a", 2500)  # Report CALL vector.
    write(_SETTINGS, 2500)
    assert replies[-2:] == ["400500", "40030c200102031e0a28004b1eff05"]
    write(_AUTH, 2500)
    assert replies[-1] == "40030c200102031e0a28004b1eff05"


@pytest.mark.parametrize("instant", [0, 1])
def test_snapshot_records_session_motion_settings_and_lease_cleanup(instant: int) -> None:
    snapshot = wire_store.load(family="paramount")
    case = snapshot["scenarios"]["paramount"]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model"
    assert info["time_controls"] == []
    assert not info.get("gaps")
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    operations: dict[str, list[tuple[int, wire_contract.Operation]]] = defaultdict(list)
    for index, op in enumerate(timeline.operations, 1):
        operations[op.command].append((index, op))
        if not isinstance(op.kind, str):
            assert op.characteristic == _WRITE and op.kind is True

    captured = {op.payload.hex() for op in timeline.operations if op.kind is True}
    assert captured.issuperset((*QUERIES.values(), _AUTH, *CONTROLS, MEMORY1))
    reports = {row[1]: row[2:] for row in timeline.device}

    def frames(name: str) -> list[str]:
        return [op.payload.hex() for _, op in operations[name]]

    assert [(op.at_ms, op.kind, op.payload.hex()) for _, op in operations["connect"]] == [
        (0, "notify", ""),
        (500, True, _OBSERVE),
        (587, True, _OBSERVE),
        (674, True, _DEVICE),
        (761, True, _SETTINGS),
        (848, True, _NEUTRAL),
        (1355, "read", ""),
    ]
    assert operations["connect"][0][1].characteristic == _INDICATE
    assert operations["connect"][-1][1].characteristic == _SERIAL
    assert reports[2][:3] == ["notify", _INDICATE, "40010105"]
    assert reports[3][:3] == ["notify", _INDICATE, "40010106"]
    assert reports[7] == ["value", _SERIAL, "0123456789ab"]
    state = {
        (kind, key, value)
        for _, _, kind, key, value in timeline.published
        if isinstance(value, int | str)
    }
    assert {
        ("position", "head", 30),
        ("position", "legs", 10),
        ("state", "paramount_height", 40),
        ("state", "paramount_tilt", 5),
        ("state", "paramount_rssi", -60),
        ("state", "paramount_serial", "0123456789ab"),
    } <= state

    motion = operations["head_up"]
    assert frames("head_up") == [_HEAD_UP] * (len(motion) - 1) + [_NEUTRAL]
    assert [op.at_ms - motion[0][1].at_ms for _, op in motion[:-1]] == list(range(0, 920, 87))
    assert reports[motion[0][0]][2] == "400407021e0a2805a8ff"
    assert reports[motion[-1][0]][2] == "400407001f0a2805a8ff"
    assert frames("memory_recall_1")[1] == "408405161e0a2800eb"
    assert frames("button:paramount_registration") == [_AUTH]
    assert operations["button:paramount_registration"][0][0] not in reports

    for name, update in (
        ("memory_program_1", "40850c000102031e0a28034b1eff0559"),
        ("memory_program_2", "40850c000102031e0a28031e0a2803c9"),
        ("select:paramount_speed=slow", "40850c000102021e0a28031e0a2803c8"),
        ("switch:paramount_call_prohibition=off", "40850c200102031e0a28031e0a2803e9"),
    ):
        writes = frames(name)
        assert writes[-3:] == [update, _SETTINGS, _NEUTRAL]
        settings_write, readback, _ = operations[name][-3:]
        assert reports[settings_write[0]][2] == "400500"
        assert reports[readback[0]][2] == "40030c" + update[6:-2]

    assert commands["number:head_max_inside_range"]["status"] == "no_writes"
    range_change = commands["number:head_max_inside_range"]["at_ms"]
    assert [
        value
        for at, _, kind, key, value in timeline.published
        if at == range_change and kind == "state" and key == "paramount_head_max"
    ] == [60]
    intended = {name for name, row in commands.items() if row.get("intended")}
    assert "fault:link_loss" in intended
    intended.remove("fault:link_loss")
    assert intended == {
        f"number:paramount_{axis}_{end}={endpoint}"
        for axis, lo, hi in (
            ("head", 0, 75),
            ("legs", 0, 30),
            ("height", 20, 70),
            ("gearing", 0, 75),
        )
        for end, endpoint in (("min", hi), ("max", lo))
    }
    assert all(
        commands[name]["detail"] == "Minimum must be lower than maximum" for name in intended
    )

    for end, at_ms, neutral_count in (("expire", 2000, 1), ("stop", 1360, 2)):
        name = f"lease:{end}"
        row = commands[name]
        ops = operations[name]
        assert row["call"]["mode"] == "stream" and row["call"]["renew_after_ms"] == 750
        assert row["ended_ms"] == at_ms
        assert frames(name) == [_HEAD_UP] * row["before_release"] + [_NEUTRAL] * neutral_count
        before, release = ops[: row["before_release"]], ops[row["before_release"] :]
        assert row["at_ms"] + 1250 < before[-1][1].at_ms
        assert all(op.at_ms >= row["at_ms"] + at_ms and index in reports for index, op in release)
        positions = [bytes.fromhex(reports[index][2])[4] for index, _ in ops]
        assert positions == sorted(positions) and positions[0] < positions[-1]
    # A STOP between refreshes allows five further polls and a settings read.
    assert all(index in reports for index, _ in operations["lease:stop"])
    assert frames("refresh:idle_settings") == [_NEUTRAL] * 3 + [_SETTINGS] + [_NEUTRAL] * 2
    query = operations["refresh:idle_settings"][3][0]
    assert reports[query][2] == "40030c200102071e0a28031e0a2803"

    # STOP settles the in-flight refresh before either of the two neutral writes.
    fault = "fault:stop_during_refresh"
    start = commands[fault]["at_ms"]
    assert commands[fault]["ended_ms"] == 1378
    assert not info.get("interrupted_writes")
    assert frames(fault) == [_HEAD_DOWN] * 16 + [_NEUTRAL] * 2
    assert [op.at_ms - start for _, op in operations[fault][-3:]] == [1375, 1382, 1389]
    assert [reports[index][2][:8] for index, _ in operations[fault][-3:]] == [
        "40040703",
        "40040700",
        "40040700",
    ]
    assert [
        row[0] - start
        for row in timeline.device
        if row[1] in {index for index, _ in operations[fault][-3:]}
    ] == [1382, 1389, 1396]
    poll_index, poll = operations["fault:poll_after_stop"][0]
    assert poll.payload.hex() == _NEUTRAL
    assert reports[poll_index][2].startswith("40040700")
    assert poll.at_ms > start + 1396

    # Physical link loss is a separate fault. The next session discovers GATT
    # again and can poll immediately using its own response.
    loss = commands["fault:link_loss"]
    assert loss["elapsed_ms"] == 167
    assert frames("fault:link_loss") == [_HEAD_DOWN]
    assert [row for row in timeline.device if row[2] == "disconnect"] == [
        [loss["at_ms"] + 160, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = "reconnect:fault:link_loss"
    reconnect_commands = operations[reconnect]
    assert [op.kind for _, op in reconnect_commands] == ["notify", *([True] * 5), "read"]
    assert frames(reconnect) == ["", _OBSERVE, _OBSERVE, _DEVICE, _SETTINGS, _NEUTRAL, ""]
    assert [reports[index][2] for index, _ in reconnect_commands[1:3]] == ["40010105", "40010106"]
    assert frames("fault:poll_after_reconnect") == [_NEUTRAL]


async def test_replay_requires_the_last_stop_indication_before_polling() -> None:
    data = wire_store.load(family="paramount")
    capture = data["scenarios"]["paramount"]
    timeline = wire_contract.timeline(capture, data["chars"], 0)
    last_stop = max(
        index
        for index, op in enumerate(timeline.operations, 1)
        if op.command == "fault:stop_during_refresh" and op.payload.hex() == _NEUTRAL
    )
    (reply,) = (row for row in capture["info"]["device"] if row[1] == last_stop)
    assert reply[4].startswith("40040700")
    reply[4] = "400500"  # Valid settings acknowledgement, which cannot settle a neutral request.
    failures = await wire_snapshot.replay(data, ["paramount"], require_full=True)
    assert "fault:poll_after_stop" in failures["paramount"]
