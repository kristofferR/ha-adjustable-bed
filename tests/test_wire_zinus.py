"""Zinus智能 1.0.5 ARM64 direct BLE. P2 release counts include both audited callbacks."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.zinus import Zinus, build

_M666 = "zinus"
_B800 = "zinus:b800_b900"
_M_RX = "68880010-04bd-4e92-b291-ace42cae55fd"
_M_TX = "68880011-04bd-4e92-b291-ace42cae55fd"
_B_TX = "68880020-04bd-4e92-b291-ace42cae55fd"
_B_RX = "68880021-04bd-4e92-b291-ace42cae55fd"
_STOP = b"AT+CTRL=BOTH STOP\r\n"
_RELEASE = bytes.fromhex("0100000000")
_TIMER = bytes.fromhex("0400020000")
_FAULT = "fault:link_loss"
_RECONNECT = "reconnect:fault:link_loss"
type Writes = dict[str, list[tuple[int, bytes]]]


@pytest.mark.parametrize("sid", [_M666, _B800])
async def test_confirmed_receiver_and_positional_roles(sid: str) -> None:
    scenario, layout = wire_inputs.case(sid)
    wrong = replace(
        scenario, entry_data={**scenario.entry_data, "zinus_receiver": "AA:BB:CC:DD:EE:01"}
    )
    denied = await wire_snapshot.capture_scenario(wrong, layout, family="zinus")
    assert denied["build_error"] == (
        "BedNotConnectedError: Confirm the Bluetooth receiver controlled by Zinus智能 in Reconfigure."
    )
    assert not denied["commands"] and not denied["device"] and not denied["published"]
    route = Route("zinus", scenario.protocol_variant, "other", layout, scenario.entry_data)
    assert build(route)
    assert build(replace(route, bed_type="suta")) is None
    assert build(replace(route, variant=None)) is None
    assert build(replace(route, variant="m666" if sid == _B800 else "b800_b900")) is None
    chars = next(iter(layout["services"].values()))
    chars.reverse()
    assert build(route) is None
    chars.reverse()
    tx = _M_TX if sid == _M666 else _B_TX
    layout["properties"][tx] = ["write" if sid == _M666 else "write-without-response"]
    assert build(route) is None


@pytest.mark.parametrize(
    ("sid", "tx", "rx", "move", "release", "count"),
    [
        (_M666, _M_TX, _M_RX, b"AT+CTRL=BOTH FOOT UP\r\n", _STOP, 5),
        (_B800, _B_TX, _B_RX, bytes.fromhex("0100000008"), _RELEASE, 1),
        (_B800, _B_TX, _B_RX, bytes.fromhex("0100000010"), _RELEASE, 3),
    ],
)
def test_wire_acceptance_and_incomplete_release(
    sid: str, tx: str, rx: str, move: bytes, release: bytes, count: int
) -> None:
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route("zinus", scenario.protocol_variant, sid, layout, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, Zinus)
    bed, notify = recipe.bed, Mock()

    def write(frame: bytes) -> None:
        bed.respond("write", tx, frame, 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(move)
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("subscribe", tx, b"", 0, notify)
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="writer"):
        bed.respond("write", rx, move, 0, notify)
    if sid == _M666:
        for frame in (
            b"AT+MASS=BOTH FOOT LV00\r\n",
            b"AT+MASS=BOTH HEAD DT30\r\n",
            b"AT+CTRL=LEFT BACK UP\r\n",
            b"AT+MODE=BOTH M2\r\n",
            b"AT+ENABLE=BEEP\n",
            _RELEASE,
        ):
            with pytest.raises(ValueError):
                write(frame)
        write(b"AT+MASS=BOTH HEAD DT20\r\n")
        write(b"AT+MASS=BOTH HEAD LV10\r\n")
        assert not bed.intended(
            "probe:inactive_level",
            "ServiceValidationError",
            "Start a head or foot massage timer before cycling intensity.",
            declared=True,
        )
    else:
        for frame in (_STOP, move + b"\0", _TIMER[:-1], bytes.fromhex("0100000044")):
            with pytest.raises(ValueError):
                write(frame)
        error, detail = "ServiceValidationError", "Contract Test Bed does not support tv."
        assert bed.intended("preset_tv", error, detail, declared=False)
        assert not bed.intended("preset_tv", error, detail, declared=True)
        assert not bed.intended("preset_reading", error, detail, declared=False)
        assert not bed.intended("preset_flat", error, detail, declared=False)
    write(move)
    if sid == _B800:
        with pytest.raises(ValueError, match="before release"):
            write(move)
    for _ in range(count - 1):
        write(release)
    with pytest.raises(ValueError, match="before release"):
        write(_TIMER if sid == _B800 else b"AT+MODE=BOTH FLAT\r\n")
    with pytest.raises(ValueError, match="complete release"):
        bed.respond("before", "-", b"", 0, notify)
    write(release)
    bed.respond("before", "-", b"", 0, notify)


def _trace(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family="zinus")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    p2 = sid == _B800
    assert info["receiver"] == "model" and not info["time_controls"]
    assert not overlay.get("gaps", info.get("gaps"))
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    assert info["setup"]["entry_data"]["ble_device_name"] == (
        "SUTA 900i" if p2 else "SUTA-B212D sample"
    )
    tx, rx = (_B_TX, _B_RX) if p2 else (_M_TX, _M_RX)
    handles = [tx, rx] if p2 else [rx, tx]
    service = "0000ff00" if p2 else "0000fff0"
    assert info["setup"]["gatt"]["services"] == [
        [service + "-0000-1000-8000-00805f9b34fb", handles]
    ]
    assert rows[_RECONNECT]["handles"] == [[258, handles[0]], [259, handles[1]]]
    writes: Writes = defaultdict(list)
    subscriptions = []
    for op in trace.operations:
        delay = op.at_ms - rows[op.command]["at_ms"]
        if op.kind == "notify":
            assert op.characteristic == rx
            subscriptions.append((op.command, delay))
        else:
            assert op.characteristic == tx and op.kind is p2
            writes[op.command].append((delay, op.payload))
    assert subscriptions == [(key, 0 if p2 else 1000) for key in ("connect", _RECONNECT)]
    missing = (
        {"preset_anti_snore", "preset_tv", "preset_reading", "lights_on", "lights_off"}
        if p2
        else {
            "head_up",
            "head_down",
            "head_stop",
            "feet_up",
            "feet_down",
            "feet_stop",
            "lights_toggle",
            "probe:inactive_level",
        }
    )
    assert {k for k, v in rows.items() if v.get("intended")} == missing | {_FAULT}
    for probe in missing:
        assert rows[probe]["error"] == "ServiceValidationError" and not rows[probe]["writes"]
    assert rows[_FAULT]["call"]["args"] == ["back_down", 1000]
    assert rows[_FAULT]["error"] == "BedNotConnectedError"
    assert rows[_FAULT]["elapsed_ms"] == (1007 if p2 else 550)
    assert rows[_RECONNECT]["at_ms"] == rows[_FAULT]["at_ms"] + rows[_FAULT]["elapsed_ms"]
    for key, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[key]
        assert row["call"]["mode"] == ("latched" if p2 else "stream")
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (end, 1 if p2 else end // 150)
    vectors = json.loads((Path(__file__).parent / "fixtures/zinus_vectors.json").read_bytes())
    prefix = "P2-TX-" if p2 else "P1-TX-"
    assert {o.payload for o in trace.operations if o.kind is p2} == {
        bytes.fromhex(frame) for vector, _, frame in vectors if vector.startswith(prefix)
    }
    return rows, trace, writes


def _disconnect(rows: dict) -> list:
    return [
        rows[_FAULT]["at_ms"] + 375,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]


def _burst(data: bytes, start: int, count: int = 5, tick: int = 100) -> list[tuple[int, bytes]]:
    return [(start + i * tick, data) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
def test_m666_refresh_timer_cycle_and_text(instant: int) -> None:
    rows, trace, writes = _trace(_M666, instant)
    assert writes["stop_all"] == _burst(_STOP, 100)
    for axis, motor in (("back", "BACK"), ("legs", "FOOT"), ("combined", "TWO")):
        assert writes[f"cover:{axis}_stop"] == _burst(_STOP, 100)
        for direction, action in (("up", "open"), ("down", "close")):
            frame = f"AT+CTRL=BOTH {motor} {direction.upper()}\r\n".encode()
            tap = [(0, frame), *_burst(_STOP, 107)]
            assert writes[f"cover:{axis}_{action}"] == writes[f"stop:{axis}_{action}"] == tap
            assert writes[f"hold_{axis}_{direction}"] == [
                *_burst(frame, 150, 6, 150),
                *_burst(_STOP, 1100),
            ]
    for key, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        assert writes[key] == [
            *_burst(b"AT+CTRL=BOTH BACK UP\r\n", 150, end // 150, 150),
            *_burst(_STOP, end + 100),
        ]
    assert writes[_FAULT] == _burst(b"AT+CTRL=BOTH BACK DOWN\r\n", 150, 2, 150)
    for key, preset in (
        ("preset_flat", "FLAT"),
        ("preset_zero_g", "ZEROG"),
        ("preset_anti_snore", "SNORE"),
        ("preset_tv", "TV"),
        ("preset_reading", "READ"),
        ("button:zinus_pilates", "PILATES"),
        ("memory_recall_1", "M1"),
    ):
        assert writes[key] == [(0, f"AT+MODE=BOTH {preset}\r\n".encode())]
    assert (
        writes["button:program_memory_1"]
        == writes["memory_program_1"]
        == [(0, b"AT+SETMODE=BOTH M1\r\n")]
    )
    assert writes["lights_on"] == _burst(b"AT+ENABLE=LIGHT\r\n", 100, 2)
    assert writes["lights_off"] == _burst(b"AT+DISABLE=LIGHT\r\n", 100, 2)
    head, foot = b"AT+MASS=BOTH HEAD ", b"AT+MASS=BOTH FOOT "
    for zone, prefix in (("head", head), ("foot", foot)):
        assert writes["button:zinus_" + zone + "_timer"] == _burst(prefix + b"DT20\r\n", 100, 3)
        tail = [
            item
            for i, code in enumerate((b"DT33", b"DT50", b"DT00"))
            for item in _burst(prefix + code + b"\r\n", 100 + i * 307, 3)
        ]
        if zone == "head":
            assert writes["massage:foot_only"] == [*tail, (1071, foot + b"LV10\r\n")]
        else:
            assert writes["massage:timers_off"] == tail
    assert writes["button:zinus_massage_levels"] == [
        (0, head + b"LV10\r\n"),
        (157, foot + b"LV10\r\n"),
    ]
    assert writes["after_reconnect:levels"] == [
        (164 * i + offset, prefix + code + b"\r\n")
        for i, code in enumerate((b"LV20", b"LV30", b"LV00"))
        for offset, prefix in ((0, head), (157, foot))
    ]
    assert writes["button:zinus_beep"] == [(0, b"AT+ENABLE=BEEP\r\n")]
    expected = []
    published = []
    for i, op in enumerate(trace.operations, 1):
        if op.command == _RECONNECT:
            expected.append(_disconnect(rows))
            published.append(
                [rows[_RECONNECT]["at_ms"], len(expected), "diagnostic", "text_reply_length", None]
            )
        if op.kind == "notify":
            expected.append(
                [op.at_ms, i, "notify", _M_RX, "4f4b0d0a", int(op.command == _RECONNECT)]
            )
            published.append([op.at_ms, len(expected), "diagnostic", "text_reply_length", 4])
        elif (
            op.command in ("lights_on", "lights_off")
            and op.at_ms == rows[op.command]["at_ms"] + 200
        ):
            published.append(
                [op.at_ms + 7, 1, "state", "under_bed_lights_on", op.command == "lights_on"]
            )
        elif op.command == "button:zinus_beep":
            for fragment, length in ((b"one\r\ntwo\r", 4), (b"\n", 10)):
                expected.append([op.at_ms + 7, i, "notify", _M_RX, fragment.hex(), 0])
                published.append(
                    [op.at_ms + 7, len(expected), "diagnostic", "text_reply_length", length]
                )
    assert trace.device == expected
    assert trace.published == published


@pytest.mark.parametrize("instant", [0, 1])
def test_b800_gesture_callbacks_and_exact_timer_indicators(instant: int) -> None:
    rows, trace, writes = _trace(_B800, instant)
    assert writes["stop_all"] == [(0, _RELEASE)]
    for axis, up, down in (
        ("back", 0x40, 0x80),
        ("legs", 0x04, 0x08),
        ("head", 0x01, 0x02),
        ("feet", 0x10, 0x20),
    ):
        incline = axis in ("head", "feet")
        normal, cancelled = (3, 3) if incline else (2, 1)
        assert writes[f"cover:{axis}_stop"] == _burst(_RELEASE, 0, cancelled, 7)
        for direction, action, code in (("up", "open", up), ("down", "close", down)):
            start = (0, bytes([1, 0, 0, 0, code]))
            assert writes[f"cover:{axis}_{action}"] == [start, *_burst(_RELEASE, 157, normal, 7)]
            assert writes[f"hold_{axis}_{direction}"] == [start, *_burst(_RELEASE, 1007, normal, 7)]
            assert writes[f"stop:{axis}_{action}"] == [start, *_burst(_RELEASE, 50, cancelled, 7)]
    for key, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        assert writes[key] == [(0, bytes.fromhex("0100000040")), (end, _RELEASE)]
    assert writes[_FAULT] == [(0, bytes.fromhex("0100000080"))]
    for name, value in (
        ("preset_flat", "0100001000"),
        ("preset_zero_g", "0100000800"),
        ("memory_recall_1", "0100002000"),
        ("memory_recall_2", "0100004000"),
        ("memory_program_1", "0100008000"),
        ("memory_program_2", "0100010000"),
        ("lights_toggle", "0100040000"),
        ("button:zinus_massage_mode", "0100000400"),
        ("button:zinus_head_massage", "0100000100"),
        ("button:zinus_foot_massage", "0100000200"),
        ("button:program_memory_1", "0100008000"),
        ("button:program_memory_2", "0100010000"),
        ("button:zinus_save_zero_g", "0100200000"),
    ):
        assert writes[name] == [(0, bytes.fromhex(value))]
    assert writes["button:zinus_massage_timer"] == [(0, _TIMER)]
    assert writes["timer:next_two"] == _burst(_TIMER, 0, 2, 7)
    assert writes["after_reconnect:timer"] == _burst(_TIMER, 0, 3, 7)
    expected = []
    published = []
    replies = iter(("0501", "0502", "0500", "1001", "1002", "1000"))
    for i, op in enumerate(trace.operations, 1):
        if op.command == _RECONNECT:
            expected.append(_disconnect(rows))
            published.append([expected[-1][0], len(expected), "state", "zinus_massage_timer", None])
        elif op.payload == _TIMER:
            indicator = next(replies)
            sub = int(op.command == "after_reconnect:timer")
            expected.append([op.at_ms + 7, i, "notify", _B_RX, indicator, sub])
            label = {"00": "10", "01": "20", "02": "30"}[indicator[2:]]
            published.append([op.at_ms + 7, len(expected), "state", "zinus_massage_timer", label])
    assert trace.device == expected
    assert trace.published == published


@pytest.mark.parametrize(
    ("sid", "event", "altered", "field"),
    [
        (_M666, 2, "0d", "text_reply_length"),
        (_B800, 0, "050100", "zinus_massage_timer"),
    ],
)
async def test_replay_requires_complete_feedback(
    sid: str, event: int, altered: str, field: str
) -> None:
    data = wire_store.load(family="zinus")
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    data["scenarios"][sid]["info"]["device"][event][4] = altered
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("published at ") and field in failures[sid]


async def test_replay_rejects_a_stale_b800_timer() -> None:
    snapshot = wire_store.load(family="zinus")
    first, second = snapshot["scenarios"][_B800]["info"]["device"][:2]
    assert first[3:] == [_B_RX, "0501", 0]
    assert second[3:] == [_B_RX, "0502", 0]
    second[4] = first[4]
    failures = await wire_snapshot.replay(snapshot, [_B800], require_full=True)
    assert failures[_B800].startswith("published at ") and "zinus_massage_timer" in failures[_B800]
