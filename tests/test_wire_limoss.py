"""Independent DD literals, Limoss Remote exchanges and the legacy compatibility route."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.limoss import build, dd_frame, decode_dd
from tests.limoss_vectors import WIRE_FRAMES

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
_CHAIR = "limoss_remote:chair_alpha"
_EXTRAS = "limoss_remote:massage_light"
_SILENT = "limoss:props_wwr"
_FOUR = "limoss:props_write"
_RECONNECT = "reconnect:fault:link_loss"
# Limoss Remote V01–V04, in app order.
_START = (
    "dd8fd94cb634c825cd35",
    "dd85170abaee6afe41d4",
    "dd337b02400a76458416",
    "dd55fc40cbf10f911de7",
)
type Writes = dict[str, list[tuple[int, str]]]


@pytest.mark.parametrize("profile", ["legacy", "limoss_remote"])
def test_dd_vectors(profile: str) -> None:
    for body, counter, frame in WIRE_FRAMES[profile]:
        raw, expected = bytes.fromhex(body), bytes.fromhex(frame)
        assert dd_frame(raw, counter) == expected
        assert decode_dd(expected) == (raw, counter & 255)


def test_remote_requires_fresh_queries_and_the_complete_release_burst() -> None:
    scenario, layout = wire_inputs.case("limoss_remote")
    route = Route("limoss_remote", None, "renamed", layout, scenario.entry_data)
    assert build(replace(route, layout={"services": {_CHAR: [_CHAR]}})) is None
    assert build(replace(route, bed_type="fsm_relax")) is None
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    reports: list[bytes] = []

    def notify(uuid: str, packet: bytes) -> None:
        assert uuid == _CHAR
        reports.append(decode_dd(packet)[0])

    def send(at: int, frame: str) -> None:
        bed.respond("write", _CHAR, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT"):
        send(0, _START[0])
    bed.respond("subscribe", _CHAR, b"", 0, notify)
    with pytest.raises(ValueError, match="expected Limoss query 02"):
        send(0, _START[3])
    send(0, _START[0])
    with pytest.raises(ValueError, match="expected Limoss query 00"):
        send(1, _START[2])
    send(80, _START[1])
    send(160, _START[2])
    with pytest.raises(ValueError, match="DD envelope"):
        send(170, "dd55fc40cbf10f911de6")
    with pytest.raises(ValueError, match="DD plaintext"):
        send(180, "dd55fc40cbf10f911ee8")  # Corrupt cipher with a repaired outer sum.
    with pytest.raises(ValueError, match="unexpected Limoss command"):
        send(200, "dd5e3ba28600eea0729e")  # V05 requires reversal 1.
    send(240, _START[3])
    with pytest.raises(ValueError, match="missing Limoss release"):
        bed.respond("before", "-", b"", 300, notify)
    with pytest.raises(ValueError, match="without release"):
        send(300, "dd51f23fd918019711f9")  # V10 only releases calibration.
    for i in range(4):
        send(320 + 80 * i, dd_frame(bytes.fromhex("ff00000000"), 4 + i).hex())
    with pytest.raises(ValueError, match="missing Limoss release"):
        bed.respond("before", "-", b"", 600, notify)
    send(640, dd_frame(bytes.fromhex("ff00000000"), 8).hex())
    bed.respond("before", "-", b"", 700, notify)
    send(720, "dde4a0f1701884679459")  # V07
    assert [r.hex() for r in reports] == ["0208140102", "00ff0405ff", "0101020304", "1000003ed0"]
    detail = "Use this remote's own channel controls instead"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", detail, declared=True)
    assert not bed.intended("hold_motor_1_up", "ValueError", detail, declared=False)
    assert not bed.intended("memory_recall_1", "ValueError", detail, declared=True)
    assert not bed.intended("fault:link_loss", "ConnectionError", "Not connected", declared=True)


def _traffic(sid: str, instant: int) -> tuple[dict, Writes, wire_contract.Timeline]:
    snapshot = wire_store.load(family="limoss")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == []
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_CHAR]]]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    # Only the legacy route waits for replies where the receiver offers both kinds.
    response = sid in {"limoss", _FOUR}
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in wire.operations:
        assert op.characteristic == _CHAR
        if op.kind == "notify":
            subscriptions.append(op.command)
        else:
            assert op.kind is response
            writes[op.command].append(
                (op.at_ms - rows[op.command]["at_ms"], decode_dd(op.payload)[0].hex())
            )
    assert subscriptions == (["connect", _RECONNECT] if sid in {_SILENT, _CHAIR} else ["connect"])
    if sid in {_SILENT, _CHAIR}:
        fault = rows["fault:link_loss"]
        drop, deadline = (45, 87) if sid == _SILENT else (120, 160)
        assert fault["intended"] and fault["elapsed_ms"] == deadline
        assert [
            fault["at_ms"] + drop,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in wire.device
        assert rows[_RECONNECT]["handles"] == [[258, _CHAR]]
        assert writes["fault:link_loss"] == (
            [(0, "1200000000")] if sid == _SILENT else [(80, "1201000100")]
        )
    for at, trigger, kind, char, payload, sub in wire.device:
        if kind == "disconnect":
            continue
        origin = wire.operations[trigger - 1]
        assert (at, kind, char) == (origin.at_ms + 7, "notify", _CHAR)
        assert sub == int(_RECONNECT in rows and at >= rows[_RECONNECT]["at_ms"])
        assert decode_dd(bytes.fromhex(payload))[0][0] == decode_dd(origin.payload)[0][0]
    return rows, writes, wire


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["limoss", _FOUR, _SILENT])
def test_legacy_pulses_and_autonomous_unsigned_recall(sid: str, instant: int) -> None:
    rows, writes, wire = _traffic(sid, instant)
    original = [16000, 32000]
    if sid == _FOUR:
        original.extend([48000, 0xFFFFFFFF])
    queries = [(37 * i, f"{i + 1}000000000") for i in range(len(original))]
    first = 2007 if sid == _SILENT else 7
    assert writes["connect"] == [(0, "0200000003"), *((first + ms, body) for ms, body in queries)]
    assert writes["read_positions"] == writes["positions:readback"] == queries
    assert rows["memory_recall_1"]["intended"] and not writes["memory_recall_1"]
    assert not writes["memory_program_1"]
    if sid == _SILENT:
        assert rows["memory_program_1"]["intended"]
        assert wire.device[0][2] == "disconnect"
        assert writes[_RECONNECT] == [(0, "0200000003"), (7, "1000000000"), (44, "2000000000")]
        assert rows["memory:save_after_reconnect"]["status"] == "no_writes"
        original[0] += 520 + 230 + 38
    else:
        assert rows["memory_program_1"]["status"] == "no_writes"
    if sid == "limoss":
        assert writes["massage:zones"] == [(i * 7, f"6{i}00000000") for i in range(6)]
        assert rows["massage:outside_range"]["status"] == "no_writes"

    for name, opcode in (
        ("head_up", "32" if sid == _FOUR else "12"),
        ("feet_down", "43" if sid == _FOUR else "23"),
        ("preset_flat", "51"),
    ):
        assert writes[name] == [(i * 87, opcode + "00000000") for i in range(12)] + [
            (964, "ff00000000")
        ]
        assert len({op.payload for op in wire.operations if op.command == name}) == 2
    for end, ms, count, stops in (("expire", 520, 6, [520]), ("stop", 230, 3, [230, 237])):
        name = f"lease:{end}"
        assert rows[name]["call"]["mode"] == "finite_probe"
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (ms, count)
        assert writes[name] == [(i * 87, "1200000000") for i in range(count)] + [
            (t, "ff00000000") for t in stops
        ]
    assert writes["memory:restore"] == [
        (i * 307, f"{i + 1}1{raw:08x}") for i, raw in enumerate(original)
    ]
    positions: dict[str, list[int]] = defaultdict(list)
    for i, (at, trigger, kind, _, payload, _) in enumerate(wire.device, 1):
        if kind == "disconnect":
            continue
        body, _ = decode_dd(bytes.fromhex(payload))
        if body[0] == 2:
            continue
        request = wire.operations[trigger - 1].command
        positions[request].append(int.from_bytes(body[1:], "big"))
        axis = ("back", "legs", "head", "feet")[body[0] // 16 - 1]
        assert [p[3] for p in wire.published if p[:3] == [at, i, "position"]] == [axis]
    assert (
        positions[_RECONNECT if sid == _SILENT else "connect"]
        == positions["positions:readback"]
        == original
    )
    if sid != _SILENT:
        assert positions["positions:after_taps"][0] == 16750
        assert wire.published[-len(original)][4] == pytest.approx(68 * 16000 / 16750)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["limoss_remote", _EXTRAS, _CHAIR])
def test_remote_setup_controls_and_local_memory(sid: str, instant: int) -> None:
    rows, writes, wire = _traffic(sid, instant)
    chair = sid == _CHAIR
    flags = "01000100" if chair else "00000000"
    info = ["0200000003", "0000000003", "0100000003"]
    setup = list(zip((0, 80, 160), info, strict=True))
    if sid == _EXTRAS:
        assert writes["connect"] == [(0, info[0]), *((1007 + t, q) for t, q in setup)]
        assert wire.device[0][1] == 3
        for key, op in (("light_off", "71"), ("massage_off", "66")):
            assert writes[f"button:limoss_remote_{key}"] == [
                (73 + i * 80, op + "00000000") for i in range(10)
            ]
    else:
        assert writes["connect"] == setup
        assert [op.payload.hex() for op in wire.operations[1:4]] == list(_START[:3])
    if chair:
        assert wire.device[0][4] == "ddace95a77ba5375a267"  # V13
        assert writes[_RECONNECT] == setup
        assert writes["cover:motor_4_close"][0] == (80, "4301000100")
        assert writes["hold_motor_3_up"][0] == (80, "3201000100")
    elif sid == "limoss_remote":
        assert wire.operations[4].payload.hex() == _START[3]
    diagnostics = {key: val for _, _, kind, key, val in wire.published if kind == "diagnostic"}
    layout, keys = {
        "limoss_remote": ("gKey8", "12 13 22 23 50 51 52 53"),
        _EXTRAS: ("gKey8BothUnderBedLightVibrate", "12 13 64 22 23 65 50 51 70 52 53"),
        _CHAIR: ("cKey8_customAlpha", "13 12 22 23 32 33 43 42"),
    }[sid]
    assert diagnostics == {"layout": layout, "visible_opcodes": list(bytes.fromhex(keys))}
    assert writes["button:limoss_remote_refresh_info"] == [
        (73 + i * 80, body) for i, body in enumerate(info)
    ]
    assert rows["read_positions"]["status"] == "no_writes"
    generic = [
        f"{axis}_{direction}"
        for axis in ("head", "back", "legs", "feet")
        for direction in ("up", "down")
    ]
    for key in (*generic, "preset_flat", "memory_recall_1", "calibration:unconfirmed"):
        assert rows[key]["intended"] and not writes[key]
    assert writes["hold_motor_1_up"] == [(t * 80, "12" + flags) for t in range(1, 13)] + [
        (t * 80, "ff" + flags) for t in range(13, 18)
    ]
    for end, ms, count, releases in (("expire", 2000, 25, 5), ("stop", 1375, 17, 10)):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["ended_ms"], row["before_release"]) == (ms, count)
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1250, 750)
        active = ("13" if chair else "12") + flags
        assert writes[name] == [(i * 80, active) for i in range(1, count + 1)] + [
            ((count + i + 1) * 80, "ff" + flags) for i in range(releases)
        ]
        counters = [decode_dd(op.payload)[1] for op in wire.operations if op.command == name]
        assert counters == [(counters[0] + i) % 256 for i in range(len(counters))]
    assert writes["calibration:confirmed"] == [(i * 100, "05" + flags) for i in range(4)] + [
        (380 + i * 80, "0300000000") for i in range(5)
    ]
    positions: dict[str, list[int]] = defaultdict(list)
    for i, (at, trigger, kind, _, payload, _) in enumerate(wire.device, 1):
        if kind == "disconnect":
            continue
        body, _ = decode_dd(bytes.fromhex(payload))
        key = wire.operations[trigger - 1].command
        values = {
            name: value
            for t, index, group, name, value in wire.published
            if (t, index, group) == (at, i, "state")
        }
        if body[0] == 2:
            assert values["limoss_remote_memory_slots"] == (4 if chair else 2)
            assert values["limoss_remote_reported_entry"] == ("chair" if chair else "bed")
        elif body[0] == 0:
            assert values == {"limoss_remote_hardware_version": "4.5"}
        elif body[0] == 1:
            assert values == {"limoss_remote_software_version": "12.34"}
        elif body[0] == 5:
            assert key == "calibration:confirmed"
            assert values == {"limoss_remote_calibration_result": "reply_received"}
        else:
            raw = int.from_bytes(body[1:], "big", signed=True)
            assert values == {f"limoss_remote_motor_{body[0] // 16}_position_raw": raw}
            positions[key].append(raw)
    assert sum(p[3] == "limoss_remote_calibration_result" for p in wire.published) == 1
    original = [-(2**31), 0x12345678, 144, 2**31 - 1] if chair else [16960, -32000, 48000, 64000]
    assert positions["memory_program_1"] == positions["memory:readback"] == original
    assert positions["memory:sample_after_hold"][0] == original[0] + (4320 if chair else 2400)
    queries = [f"{i}000000000" for i in range(1, 5)]
    assert writes["memory_program_1"] == [(73 + i * 80, q) for i, q in enumerate(queries)]
    targets = [f"{i}1{value & 0xFFFFFFFF:08x}" for i, value in enumerate(original, 1)]
    for key, cycles in (("recall_memory_1", 3), ("memory:restore", 14)):
        assert writes[key] == [
            (73 + 80 * i, b) for i, b in enumerate(targets * cycles + ["ff" + flags] * 5)
        ]


async def test_replay_rejects_another_valid_position_for_the_saved_motor() -> None:
    sid = "limoss_remote"
    snapshot = wire_store.load(family="limoss")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    wire = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    replies = {
        wire.operations[event[1] - 1].command: event
        for event in wire.device
        if decode_dd(bytes.fromhex(event[4]))[0][0] == 0x10
    }
    replies["memory_program_1"][4] = replies["memory:sample_after_hold"][4]
    failure = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command recall_memory_1 write 0" in failure[sid]
