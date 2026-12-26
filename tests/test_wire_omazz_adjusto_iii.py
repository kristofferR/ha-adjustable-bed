"""Omazz RemoteB gestures, repaired P1 table bounds and signed timer reports."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.omazz_adjusto_iii import Omazz, build

_APP = "omazz_adjusto_iii"
_SPLIT = f"{_APP}:split_wwr"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FIRST = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITER = "0000fff1-0000-1000-8000-00805f9b34fb"
_READER = "0000fff2-0000-1000-8000-00805f9b34fb"
_RECONNECT = "reconnect:fault:link_loss"
_LIMIT = "Each alarm table supports at most 3 enabled records"
_PATH = Path(__file__).parent / "fixtures/keeson_layout_app/vectors.json"
_VECTORS = {v["id"]: v for v in json.loads(_PATH.read_text())["com-sfd-omazz"]["vectors"]}
_ZERO = bytes.fromhex(_VECTORS["P1-V17"]["expected_bytes"]).hex()
_KEYS = {
    v["action"].split()[0].removeprefix("btn_"): bytes.fromhex(v["expected_bytes"]).hex()
    for key, v in _VECTORS.items()
    if key.startswith("P1-CTRL-")
}


@pytest.mark.parametrize("role", [_TX, _RX])
async def test_missing_remote_role_refuses_setup(role: str) -> None:
    scenario, _ = wire_inputs.case(_APP)
    layout = {"services": {_FIRST: [role]}}
    assert build(Route(_APP, None, "any", layout, scenario.entry_data)) is None
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    connect = case["commands"]["connect"]
    assert (connect["error"], connect["detail"], connect["writes"]) == (
        "ConnectionError",
        "The selected app requires both write and notification characteristics",
        [],
    )
    assert not case["commands"]["head_up"]["writes"]


def test_last_matches_release_order_and_table_bounds() -> None:
    scenario, layout = wire_inputs.case(_SPLIT)
    route = Route(_APP, None, "any", layout, scenario.entry_data)
    assert build(replace(route, entry_data={"product_type": "RemoteA"})) is None
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={**layout, "properties": {_TX: []}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Omazz)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond_gatt("write", _WRITER, _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_KEYS["head_up"])
    with pytest.raises(ValueError, match="last match"):
        bed.respond_gatt("subscribe", _FIRST, _RX, b"", 0, notify)
    bed.respond_gatt("subscribe", _READER, _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="last match"):
        bed.respond_gatt("write", _FIRST, _TX, bytes.fromhex(_ZERO), 0, notify)
    notify.reset_mock()
    with pytest.raises(ValueError, match="checksum"):
        write("e5fe160100000004")
    with pytest.raises(ValueError, match="unknown"):
        write("e5fe1640000000c6")
    write(_KEYS["TV"])
    with pytest.raises(ValueError, match="zero release"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="release"):
        write(_VECTORS["P1-V18"]["expected_bytes"])
    write(_ZERO)
    write(_KEYS["massage_foot"])
    with pytest.raises(ValueError, match="release"):
        write(_KEYS["massage_foot"])
    write(_ZERO)
    for vector in ("P1-V18", "P1-V19", "P1-V20", "P1-V21", "P1-V34"):
        write(_VECTORS[vector]["expected_bytes"])
    with pytest.raises(ValueError, match="alarm record"):
        write("ed8003061e83030000000000000000e5")  # No high weekday marker.
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    write("ed8003061e0303071e0300081e030311")
    assert bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=False)
    assert not bed.intended("alarm:overflow", "ValueError", "changed", declared=True)
    assert not bed.intended("alarm:once", "ValueError", _LIMIT, declared=True)
    assert not bed.intended(
        "rename_device", "ValueError", "This bed cannot be renamed", declared=True
    )
    notify.assert_not_called()


@pytest.mark.parametrize("sid", [_APP, _SPLIT])
@pytest.mark.parametrize("instant", [0, 1])
def test_remote_b_controls_and_schedule(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    info = {**case["info"], **(case["info"]["second"] if instant else {})}
    rows = dict(wire_contract.ordered(case["commands"], info.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.characteristic == _TX and op.kind is (sid == _APP)
        if sid == _SPLIT:
            assert info["gatt_services"][str(ordinal)] == (
                _READER if op.kind == "notify" else _WRITER
            )
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert writes.pop("connect") == writes.pop(_RECONNECT) == [(0, "")]
    assert min(handle for handle, _ in rows[_RECONNECT]["handles"]) == 258
    assert writes.pop("fault:link_loss") == [(i * 107, _KEYS["head_down"]) for i in range(2)]
    assert rows["fault:link_loss"]["elapsed_ms"] == 214

    def held(name: str, key: str) -> None:
        sequence = writes.pop(name)
        assert sequence[:-1] == [(107 * i, _KEYS[key]) for i in range(10)]
        assert sequence[-1] in ((1000, _ZERO), (1001, _ZERO))

    for axis, alias, cover in (("head", "head", "back"), ("foot", "feet", "legs")):
        for direction, action in (("up", "open"), ("down", "close")):
            key = f"{axis}_{direction}"
            held(f"hold_{key}", key)
            held(f"{alias}_{direction}", key)
            held(f"{cover}_{direction}", key)
            held(f"cover:{cover}_{action}", key)
            assert writes.pop(f"stop:{cover}_{action}") == [
                (0, _KEYS[key]),
                (107, _KEYS[key]),
                (214, _KEYS[key]),
                (300, _ZERO),
                (307, _ZERO),
            ]
    for axis in ("head", "back", "feet", "legs", "cover:back", "cover:legs"):
        assert writes.pop(f"{axis}_stop") == [(0, _ZERO)]
    assert writes.pop("stop_all") == [(0, _ZERO)]
    for key in ("lounge", "demonstration", "TV", "music"):
        held(f"hold_{key}", key)
        held(f"button:{key}", key)
    for key in ("flat", "zg", "ubb"):
        assert writes.pop("preset_flat" if key == "flat" else f"button:{key}") == [(0, _KEYS[key])]
    for key in ("massage_head", "massage_foot", "massage_timer", "massage_all"):
        assert writes.pop(f"button:{key}") == [(0, _KEYS[key]), (307, _ZERO)]
    for command in ("timer:next", "after_reconnect:timer"):
        assert writes.pop(command) == [(0, _KEYS["massage_timer"]), (307, _ZERO)]
    for ending, n, tail in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{ending}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (n, tail[0][0])
        assert writes.pop(name) == [(i * 107, _KEYS["head_up"]) for i in range(n)] + tail

    assert writes.pop("sync_clock") == [
        (0, ("e780017e0002030411ff", "e780017e0610021408e5")[instant])
    ]
    empty_week, empty_once = (
        bytes.fromhex(f).hex() for f in _VECTORS["P1-V22"]["expected_bytes"].split("|")
    )
    assert writes.pop("alarm:clear") == [(0, empty_week), (507, empty_once)]
    assert writes.pop("alarm:once") == [
        (0, ("ed80020319370300000000000000003a", "ed8002040a040300000000000000007b")[instant])
    ]
    assert writes.pop("alarm:weekly") == [
        (0, bytes.fromhex(_VECTORS["P1-V19"]["expected_bytes"]).hex()),
        (507, empty_once),
    ]
    assert writes.pop("alarm:second") == [(0, "ed8003061e0303071e0300000000003d")]
    assert writes.pop("alarm:third") == [(0, "ed8003061e0303071e0300081e030311")]
    assert writes.pop("stop:after_recall") == [
        (0, _KEYS["flat"]),
        (7, _KEYS["head_up"]),
        (107, _KEYS["head_up"]),
        (114, _ZERO),
    ]
    assert not writes
    assert {name: row["detail"] for name, row in rows.items() if row.get("intended")} == {
        "alarm:overflow": _LIMIT,
        "rename_device": "This bed cannot be renamed",
        "stop_wake_routine": "This bed's alarm cannot be dismissed from Home Assistant",
    }


@pytest.mark.parametrize("sid", [_APP, _SPLIT])
@pytest.mark.parametrize("instant", [0, 1])
def test_timer_reports_and_ignored_bit(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    reports = []
    for at, trigger, kind, uuid, payload, subscription in trace.device:
        if kind == "disconnect":
            assert at == case["commands"]["fault:link_loss"]["at_ms"] + 155
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX
        assert op.kind == "notify" or op.payload.hex() == _KEYS["massage_timer"]
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        assert subscription == int(op.command in (_RECONNECT, "after_reconnect:timer"))
        reports.append((op.command, payload))
    expected = []
    for name, vector in (
        ("connect", 29),
        ("button:massage_timer", 26),
        ("button:massage_timer", 25),
        ("timer:next", 27),
        (_RECONNECT, 27),
        ("after_reconnect:timer", 28),
    ):
        fields = _VECTORS[f"P1-V{vector}"]["inputs"]
        data = bytearray(fields["length"])
        data[13] = int(fields["byte13"], 16)
        data[fields["status_index"]] = int(fields["status_byte"], 16)
        expected.append((name, data.hex()))
    assert reports == expected
    assert trace.published == [
        [trace.device[i - 1][0], i, "state", "app_timer_status", minutes]
        for i, minutes in ((1, 0), (3, 10), (4, 20), (6, 20), (7, 30))
    ]


async def test_stale_valid_timer_after_reconnect_fails_replay() -> None:
    snapshot = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(snapshot, [_SPLIT], require_full=True) == {}
    events = snapshot["scenarios"][_SPLIT]["info"]["device"]
    assert events[-1][4] != events[-2][4]
    events[-1][4] = events[-2][4]
    failures = await wire_snapshot.replay(snapshot, [_SPLIT], require_full=True)
    assert "published" in failures[_SPLIT]
