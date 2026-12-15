"""BERUN H001–H128 reachable controls and the two alarm/status parsers."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route, berun

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_CASES = {"berun": 6, "berun:v6": 6, "berun:v7": 7, "berun:v8": 8, "berun:v9": 9}
_VECTORS = wire_contract.read_json(Path(__file__).parent / "fixtures/berun/vectors.json")["vectors"]
_HELD = {
    "head_up": "HeadUp",
    "head_down": "HeadDown",
    "foot_up": "FootUp",
    "foot_down": "FootDown",
    "flat": "Flat",
    "zero_g": "MemoryZero",
    "memory": "MemoryPosition",
    "tv": "MemoryTv",
    "read": "MemoryLounge",
    "anti_snore": "MemoryAntiSnore",
}
_CLICKS = {
    "light": "Light",
    "massage_toggle": "MassageAll",
    "massage_timer": "MassageTime",
    "massage_head": "MassageHeadPlus",
    "massage_foot": "MassageFootPlus",
    "massage_mode": "MassageWavePlus",
}
# The extended and short legacy statuses use different offsets. v7 only logs A55A.
_MASSAGE_KEYS = (
    "berun_head_massage",
    "berun_foot_massage",
    "berun_massage_timer_index",
    "berun_massage_mode",
    "berun_massage_on",
)
_MASSAGE = {
    "berun": ("edfe16000000000306000000000012", [2, 3, 1, 1, True]),
    "berun:v6": ("f4fe1600000000000000000609000000000000020001", [3, 4, 1, 1, True]),
    "berun:v7": ("a55a000000000000000000000000", []),
    "berun:v8": ("a50b0e0002580204060000000000", [2, 3, 0, 2, True]),
    "berun:v9": ("a50b0e0004b00102040000000000", [1, 2, 1, 1, True]),
}


@pytest.mark.parametrize(("sid", "version"), _CASES.items())
@pytest.mark.parametrize("instant", [0, 1])
def test_app_routes(sid: str, version: int, instant: int) -> None:
    data = wire_store.load(family="berun")
    case = data["scenarios"][sid]
    wire_store.require_full(case)
    assert case["info"]["setup"]["protocol_variant"] == f"v{version}"
    rows = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    trace = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    legacy = version < 8
    if version == 6:
        tx, rx = "0000ffe9" + _BT, "0000ffe4" + _BT
    elif version == 7:
        tx, rx = "00001001" + _BT, "00001002" + _BT
    else:
        tx, rx = "6e400002" + _UART, "6e400003" + _UART
    traffic: dict[str, list[tuple[int, str]]] = {}
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == rx
        else:
            assert op.characteristic == tx and op.kind is True
        traffic.setdefault(op.command, []).append(
            (op.at_ms - rows[op.command]["at_ms"], op.payload.hex())
        )
    clocks = (
        (
            ("e780017e00020304050b", "e780017e000203041ff1", "e780017e00020305020d"),
            ("e780017e0610021338b6", "e780017e0610021416d7", "e780017e0610021435b8"),
        )
        if legacy
        else (
            ("07041a010205030405", "07041a01020503041f", "07041a010205030503"),
            ("07041a071004021338", "07041a071004021416", "07041a071004021436"),
        )
    )[instant]
    assert traffic["connect"] == [(0, ""), (0, clocks[0])]
    assert traffic["sync_clock"] == [(0, clocks[1])]
    assert traffic["reconnect:fault:link_loss"] == [(0, ""), (0, clocks[2])]

    literals = {
        (v["action"], tuple(v["inputs"]["arguments"])): v["expected_bytes"]
        for v in _VECTORS
        if v["inputs"].get("ui_reachable") and v["inputs"]["version"] == version
    }
    stop = literals["Stop", ()]
    up = literals["HeadUp", ()]
    for control, action in _HELD.items():
        key = literals[action, ()]
        assert traffic[f"hold_{control}"] == [(t, key) for t in range(0, 1000, 200)] + [
            (1000, stop)
        ]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        assert rows[name]["call"]["renew_after_ms"] == 800
        assert traffic[name] == [(t, up) for t in range(0, end, 200)] + [(end, stop)]
    assert traffic["stop:back_open"] == [(0, up), (200, up), (300, stop), (307, stop)]
    massage = literals["MassageCheck", ()]
    for control, action in _CLICKS.items():
        name = f"button:{control}"
        if (action, ()) not in literals:  # v7's timer and v8's light fail before writing.
            assert name not in rows
            continue
        follow = [(100, massage)] if not legacy and control != "light" else []
        assert traffic[name] == [(0, literals[action, ()]), *follow]
    assert traffic["button:berun_refresh_massage"] == [(0, massage)]
    query = literals["AlarmCheck", ()]
    assert (
        traffic["button:berun_refresh_alarm"]
        == traffic["after_reconnect:read_alarm"]
        == [(0, query), (300, query)]
    )
    for wake, code in (
        ("massage", 9 if legacy else 8),
        ("memory", 17 if legacy else 5),
        ("disable", 0),
    ):
        args = (7, 30, 255, code) if code else (0, 0, 0, 0)
        frame = literals["AlarmClick", args]
        assert traffic[f"alarm:{wake}"] == [
            (0, frame),
            (7, query),
            (300, frame),
            (307, query),
            (600, frame),
        ]

    fault = rows["fault:link_loss"]
    assert traffic["fault:link_loss"] == [(0, up)]
    assert fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 200
    assert rows["reconnect:fault:link_loss"]["at_ms"] == fault["at_ms"] + 200
    for key in ("rename_device", "stop_wake_routine"):
        assert rows[key]["error"] == "ValueError" and key not in traffic
    _check_reports(trace, rx, sid, query, massage, fault["at_ms"], legacy)


def _check_reports(
    trace: wire_contract.Timeline,
    rx: str,
    sid: str,
    query: str,
    massage: str,
    lost: int,
    legacy: bool,
) -> None:
    expected = {
        "button:berun_refresh_alarm": "ed8003071e8109" if legacy else "a50c0e008108071e0001",
        "alarm:massage": "ed8003071eff09" if legacy else "a50c0e00ff08071e0001",
        "alarm:memory": "ed8003071eff11" if legacy else "a50c0e00ff05071e0001",
        "alarm:disable": "ed800300000000" if legacy else "a50c0e00000000000000",
    }
    expected["after_reconnect:read_alarm"] = expected["alarm:memory"]
    subscriber = 0
    replies = []
    for number, (at, trigger, kind, target, frame, index) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert (at, trigger, index) == (lost + 135, "before:fault:link_loss", "link_loss")
            subscriber += 1
            continue
        op = trace.operations[trigger - 1]
        assert (at, kind, target, index) == (op.at_ms + 7, "notify", rx, subscriber)
        replies.append(trigger)
        state = {
            k: v
            for t, n, category, k, v in trace.published
            if (t, n, category) == (at, number, "state")
        }
        if op.payload.hex() == query:
            assert frame == expected[op.command]
            assert state["berun_alarm"] == "07:30"
            assert state["berun_alarm_on"] is (op.command != "alarm:disable")
            detail = state["berun_alarm_detail"]
            if op.command == "button:berun_refresh_alarm":
                assert detail["day_mask"] == 129 and detail["weekdays"] == ["sunday"]
            else:
                assert detail["day_mask"] == 255
            assert detail["wake_action"] == (
                "massage"
                if op.command in ("button:berun_refresh_alarm", "alarm:massage")
                else "memory"
            )
        elif frame == _MASSAGE[sid][0]:
            expected_state = (
                {} if sid == "berun:v7" else dict(zip(_MASSAGE_KEYS, _MASSAGE[sid][1], strict=True))
            )
            assert state == expected_state
        elif op.command == "massage:off":
            assert state["berun_massage_on"] is False
    assert subscriber == 1
    assert _MASSAGE[sid][0] in [event[4] for event in trace.device]
    assert replies == [
        i for i, op in enumerate(trace.operations, 1) if op.payload.hex() in (query, massage)
    ]
    assert not any(row[2] == "position" for row in trace.published)


def test_split_service_and_missing_release() -> None:
    _, layout = wire_inputs.case("berun")
    tx, rx = "0000ffe9" + _BT, "0000ffe4" + _BT
    writer, updates = "0000ffe5" + _BT, "0000ffe0" + _BT
    layout["services"][writer].append(rx)
    layout["service_scoped"] = True
    route = Route("berun", "v6", "berun", layout, {})
    layout["properties"] = {"*": ["write-without-response", "indicate"], rx: []}
    assert berun.build(route) is None
    del layout["properties"][rx]
    recipe = berun.build(route)
    assert recipe and isinstance(recipe.bed, berun.Berun)
    bed = recipe.bed
    notify = Mock()
    with pytest.raises(ValueError, match="wrong service"):
        bed.respond_gatt("subscribe", writer, rx, b"", 0, notify)
    bed.respond_gatt("subscribe", updates, rx, b"", 0, notify)
    bed.respond_gatt("write", writer, tx, bytes.fromhex("e780017e00020304050b"), 7, notify)
    bed.respond_gatt("write", writer, tx, bytes.fromhex("e28003009a"), 14, notify)
    notify.assert_called_once_with(f"{updates}/{rx}", bytes.fromhex("ed8003071e8109"))
    with pytest.raises(ValueError, match="invalid"):
        bed.respond("write", tx, bytes.fromhex("e6fe16010000000005"), 21, notify)
    bed.respond("write", tx, bytes.fromhex("e6fe16010000000004"), 28, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 228, notify)
    with pytest.raises(ValueError, match="before STOP"):
        bed.respond("write", tx, bytes.fromhex("e6fe16020000000003"), 228, notify)
    assert (
        bed.intended("rename_device", "ValueError", "This bed cannot be renamed", declared=True)
        is None
    )


async def test_replay_rejects_old_wake_action() -> None:
    data = wire_store.load(family="berun")
    sid = "berun:v8"
    assert not await wire_snapshot.replay(data, [sid], require_full=True)
    reports = data["scenarios"][sid]["info"]["device"]
    earlier = next(row for row in reports if row[4] == "a50c0e00ff08071e0001")
    memory = next(row for row in reports if row[4] == "a50c0e00ff05071e0001")
    memory[4] = earlier[4]
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("published")
