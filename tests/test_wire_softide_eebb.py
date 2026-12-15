"""Direct BLE examples from Luxury 2.0 Remote, Softide BLE H and Softide BLE M."""

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.softide_eebb import SoftideReceiver, build
from scripts.wire_inputs import case
from scripts.wire_snapshot import replay

_VECTORS = Path(__file__).parent / "fixtures/softide_eebb"
_APPS = {"luxury_20_remote": "A115", "softide_ble_h": "A137", "softide_ble_m": "A138"}
_STATUS = "0000fff2-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff6-0000-1000-8000-00805f9b34fb"
_NAME = bytes.fromhex("ef0242656400000000000000000000000003")
_LUXURY = bytes.fromhex("eebb01070000001a0c02152238ffffffffff0000000000000043fff4")
_H_TILT = bytes.fromhex("eebb02710000001a0c020a141effffffffff000000000000007bffb6")
_M_BOTH = bytes.fromhex("eebb03070000001a0c02070809ffffffffff00000000000000eeff52")


def _receiver(app: str, side: str) -> SoftideReceiver:
    _, layout = case(app)
    recipe = build(Route(app, None, "label", layout, {"softide_bed_side": side}))
    assert recipe is not None and isinstance(recipe.bed, SoftideReceiver)
    return recipe.bed


@pytest.mark.parametrize(
    ("app", "side", "literal"),
    [
        ("luxury_20_remote", "both", _LUXURY),
        ("softide_ble_h", "right", _H_TILT),
        ("softide_ble_m", "both", _M_BOTH),
    ],
)
def test_motion_ends_without_a_stop_packet(app: str, side: str, literal: bytes) -> None:
    bed, notify = _receiver(app, side), Mock()
    with pytest.raises(ValueError, match="missing Softide subscription"):
        bed.respond("write", _WRITE, literal, 0, notify)
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    for at in (0, 190, 380):
        bed.respond("write", _WRITE, literal, at, notify)
    bed.respond("before", "-", b"", 759, notify)
    assert bed.moving == literal[3]
    bed.respond("before", "-", b"", 760, notify)
    assert bed.moving is None
    notify.assert_called_once_with(_STATUS, bytes.fromhex("0000000000000000000000000000ff00"))


def test_app_and_frame_admission() -> None:
    scenario, layout = case("softide_ble_m")
    service = next(iter(layout["services"]))
    missing_info = {**layout, "services": {service: [_STATUS, _WRITE]}}
    assert build(Route(scenario.bed_type, None, "label", missing_info, {})) is None
    blocked = {**layout, "properties": {"*": ["notify", "write"], _WRITE: []}}
    assert build(Route(scenario.bed_type, None, "label", blocked, {})) is None
    bed, notify = _receiver("softide_ble_m", "right"), Mock()
    bed.respond("subscribe", _STATUS, b"", 0, notify)
    with pytest.raises(ValueError, match="checksum"):
        bed.respond("write", _WRITE, _M_BOTH[:-1] + b"\x53", 0, notify)
    with pytest.raises(ValueError, match="selector 3 for route 2"):
        bed.respond("write", _WRITE, _M_BOTH, 0, notify)
    with pytest.raises(ValueError, match="control key 71"):
        bed.respond("write", _WRITE, _H_TILT, 0, notify)
    with pytest.raises(ValueError, match="name checksum"):
        bed.respond("write", _WRITE, _NAME[:-1] + b"\x04", 0, notify)
    assert bed.moving is None
    luxury = _receiver("luxury_20_remote", "right")
    luxury.respond("subscribe", _STATUS, b"", 0, notify)
    with pytest.raises(ValueError, match="selector 2 for route 1"):
        luxury.respond("write", _WRITE, _H_TILT, 0, notify)
    with pytest.raises(ValueError, match="rename"):
        luxury.respond("write", _WRITE, _NAME, 0, notify)


def _retime(literal: bytes, side: int, now: datetime) -> bytes:
    frame = bytearray(literal[:25])
    frame[2] = side
    frame[7:13] = bytes((now.year - 2000, now.month, now.day, now.hour, now.minute, now.second))
    frame.append(sum(frame) % 256)
    bits = parity = 0
    for value in frame:
        bits |= value
        parity ^= value
    return bytes(frame) + bytes((bits, parity))


@pytest.mark.parametrize(
    ("instant", "wall"),
    [(0, datetime(2026, 1, 2, 3, 4, 5)), (1, datetime(2026, 7, 16, 2, 19, 56))],
)
def test_wire_streams_and_timer_samples(instant: int, wall: datetime) -> None:
    snapshot = wire_store.load(family="softide_eebb")
    for sid, scenario in snapshot["scenarios"].items():
        info = scenario["info"]
        app = info["bed_type"]
        split = sid == "softide_ble_h:split_roles"
        side = {"right": 2, "both": 3}.get(sid.partition(":")[2], 1)
        signed = wire_contract.read_json(_VECTORS / f"{_APPS[app]}.json")
        templates = {
            key: bytes.fromhex(frame)
            for _, selector, key, _, frame in signed["control"]
            if app != "luxury_20_remote" or selector == 1
        }
        rows = dict(
            wire_contract.ordered(
                scenario["commands"], info["second"]["commands"] if instant else {}
            )
        )
        stream = wire_contract.timeline(scenario, snapshot["chars"], instant)
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == []
        assert not any(row[2] == "position" for row in stream.published)
        services = [s for s, _ in info["setup"]["gatt"]["services"]]
        ops: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for index, op in enumerate(stream.operations, 1):
            service = info["gatt_services"][str(index)] if split else services[0]
            if op.kind in ("notify", "unnotify"):
                assert op.characteristic == _STATUS
                assert service == services[len(ops[op.command])]
                ops[op.command].append((op.at_ms - rows[op.command]["at_ms"], -1))
                continue
            assert op.characteristic == _WRITE and op.kind is (not split)
            assert service == services[-1]
            if op.command == "rename_device":
                assert op.payload == _NAME
                ops[op.command].append((0, -1))
                continue
            now = wall + timedelta(milliseconds=op.at_ms)
            key = op.payload[3]
            assert op.payload == _retime(templates[key], side, now)
            ops[op.command].append((op.at_ms - rows[op.command]["at_ms"], key))

        assert ops["connect"] == ops["session:unsubscribe"] == [(0, -1)] * len(services)
        assert ops.get("rename_device", []) == ([] if app == "luxury_20_remote" else [(0, -1)])
        assert {key for values in ops.values() for _, key in values if key >= 0} == set(templates)
        assert ops["massage:saturated_head_up"] == [(0, 0)]
        assert ops["massage_head_down"] == ops["massage_foot_down"] == [(0, 0)]
        for command, key in {
            "preset_tv": 0x04,
            "preset_lounge": 0x06,
            "preset_flat": 0x08,
            "preset_zero_g": 0x11,
            "lights_on": 0x75,
            "lights_off": 0x76,
            "massage_off": 0x18,
            "massage_timer_10": 0x13,
            "massage_timer_20": 0x14,
            "massage_timer_30": 0x15,
        }.items():
            assert ops[command] == [(0, key)]
        for zone, levels in (
            ("head", "29 19 1a 1b 1c 1d 1e 1f"),
            ("foot", "28 20 21 5f 60 24 25 63"),
        ):
            for level, key in enumerate(bytes.fromhex(levels)):
                assert ops[f"massage_{zone}_{level}"] == [(0, key)]
        axes = {"back": (7, 16), "legs": (9, 18)}
        if app != "softide_ble_m":
            axes.update({"tilt": (0x71, 0x72), "lumbar": (0x73, 0x74)})
        for axis, (up, down) in axes.items():
            for direction, cover, key in (("up", "open", up), ("down", "close", down)):
                assert (
                    ops[f"{axis}_{direction}"]
                    == ops[f"cover:{axis}_{cover}"]
                    == [(0, key), (190, key), (380, key)]
                )
                assert ops[f"hold_{axis}_{direction}"] == [(t, key) for t in range(0, 1000, 190)]
                assert ops[f"stop:{axis}_{cover}"] == [(0, key), (190, key)]
            assert not ops[f"{axis}_stop"] and not ops[f"cover:{axis}_stop"]
        assert not ops["stop_all"]
        for end, deadline in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            row = rows[name]
            assert row["call"]["mode"] == "stream"
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1100, 900)
            assert row["ended_ms"] == deadline
            assert ops[name] == [(at, 7) for at in range(0, deadline, 190)]
            assert row["before_release"] == len(ops[name])

        samples = {
            minutes: frame for _, frame, minutes in signed["feedback"] if minutes is not None
        }
        expected = [
            ("connect", 0),
            ("massage_off", 0),
            ("massage_timer_10", 10),
            ("massage_timer_20", 20),
            ("massage_timer_30", 30),
        ]
        if split:
            start = rows["fault:link_loss"]["at_ms"]
            assert rows["fault:link_loss"]["error"] == "BedNotConnectedError"
            assert rows["fault:link_loss"]["intended"]
            assert ops["fault:link_loss"] == [(0, 7)]
            assert stream.device[5] == [
                start + 100,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ]
            reconnect = "reconnect:fault:link_loss"
            assert rows[reconnect]["at_ms"] == start + 190
            assert rows[reconnect]["handles"][-1] == [263, _WRITE]
            assert ops[reconnect] == ops["connect"]
            assert ops["recovered:back_down"] == [(0, 16), (190, 16), (380, 16)]
            expected.append((reconnect, 30))
        notifications = [(i, r) for i, r in enumerate(stream.device, 1) if r[2] == "notify"]
        for (ordinal, event), (cmd, minutes) in zip(notifications, expected, strict=True):
            at, trigger, _, uuid, payload, index = event
            operation = stream.operations[trigger - 1]
            assert (operation.command, uuid, payload) == (cmd, _STATUS, samples[minutes])
            assert at == operation.at_ms + (0 if operation.kind == "notify" else 7)
            assert index == (2 if cmd.startswith("reconnect:") else 0)
            assert [at, ordinal, "state", "massage_timer", minutes] in stream.published


def test_replay_rejects_stale_timer() -> None:
    snapshot = wire_store.load(family="softide_eebb")
    sid = "softide_ble_h"
    events = snapshot["scenarios"][sid]["info"]["device"]
    assert events[2][4].endswith("000100") and events[3][4].endswith("800200")
    events[3][4] = events[2][4]
    with asyncio.Runner(debug=False) as runner:
        changes = runner.run(replay(snapshot, [sid], require_full=True))
    assert changes[sid].startswith("published")
