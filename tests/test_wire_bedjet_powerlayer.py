"""PowerLayer frame keys, motion and confirmations from the frame guide and captures."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock, patch

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bedjet_powerlayer import build
from tests.bedjet_powerlayer_vectors import FROZEN_FRAMES

_FAMILY = "bedjet_powerlayer"
_SERVICE = "00001001-bed0-0080-aa55-4265644a6574"
_NAME = "00002001-bed0-0080-aa55-4265644a6574"
_STATUS = "00002006-bed0-0080-aa55-4265644a6574"
_TX = "00002007-bed0-0080-aa55-4265644a6574"
_FLAT = "014716010010012a00000008004e00000001ffff"
_NO_SAVE = (
    "This bed cannot save memory positions from Home Assistant. "
    "Hold M1, M2 or M3 on the remote instead"
)
# Synthetic preset destinations at raw calibration points (head, foot).
_PRESETS = {
    "preset_flat": ("0110", "004e0000", (0.5, 0)),
    "preset_anti_snore": ("0111", "01a30000", (6, 0)),
    "preset_zero_g": ("0112", "04b4027f", (20, 20)),
    "preset_tv": ("0113", "0783010d", (40, 10)),
    "memory_recall_1": ("0120", "00770022", (1, 1)),
    "memory_recall_2": ("0121", "009a0000", (2, 0)),
    "memory_recall_3": ("0122", "060601d4", (30, 16)),
}


def test_frame_selection_and_isolated_press_watchdogs() -> None:
    _, layout = wire_inputs.case(_FAMILY)
    route = Route(_FAMILY, None, "other-label", layout, {})
    advert = "00001000-bed0-0080-aa55-4265644a6574"
    assert build(replace(route, layout={"services": {advert: [_NAME, _STATUS, _TX]}})) is None
    for char in (_NAME, _STATUS, _TX):
        props = {"*": ["read", "notify", "write-without-response"], char: []}
        assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()

    def status(ms: int) -> str:
        return bed.respond("read", _STATUS, b"", ms, notify).hex()

    def press(key: str, ms: int) -> None:
        bed.respond("write", _TX, bytes.fromhex(key), ms, notify)

    assert status(0) == _FLAT
    with pytest.raises(ValueError, match="button"):
        press("0100", 0)  # No STOP key.
    press("0102", 0)
    assert status(670)[24:32] == "005a0000"
    assert status(1340)[24:32] == status(2900)[24:32] == "00660000"
    bed.respond("before", "-", b"", 3000, notify)
    press("0104", 3000)
    assert status(3640)[24:32] == "00660009"
    assert status(4280)[24:32] == status(5900)[24:32] == "00660012"
    bed.respond("before", "-", b"", 6000, notify)
    press("0121", 6000)
    with pytest.raises(ValueError, match="repeat"):
        press("0121", 6107)
    assert status(6800)[24:32] == "009a0000"
    notify.assert_not_called()
    assert bed.intended("memory_program_2", "ValueError", _NO_SAVE, declared=False)
    assert not bed.intended("memory_program_2", "ValueError", _NO_SAVE, declared=True)
    assert not bed.intended("memory_recall_2", "ValueError", _NO_SAVE, declared=False)
    assert not bed.intended("memory_program_2", "ValueError", "unknown", declared=False)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "GATT link lost during write", declared=True
    )


def _run(instant: int) -> tuple[dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family=_FAMILY)
    case = snapshot["scenarios"][_FAMILY]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert info["receiver"] == "model" and info["no_lease"] and not info["time_controls"]
    setup = info["setup"]
    assert setup["gatt"]["services"] == [[_SERVICE, [_NAME, _STATUS, _TX]]]
    assert setup["cache_feedback"] and setup["environment"]["queue_empty"]
    assert not setup["environment"]["disable_angle_sensing"]
    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "GATT link lost during write",
        221,
    )
    start = fault["at_ms"]
    assert [row for row in trace.device if row[2] == "disconnect"] == [
        [start + 217, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    third = next(i for i, op in enumerate(trace.operations, 1) if op.at_ms == start + 214)
    assert delta.get("interrupted_writes", info["interrupted_writes"]) == [[third, start + 221]]
    return rows, trace


@pytest.mark.parametrize("instant", [0, 1])
def test_powerlayer_keys_stop_by_silence_and_confirm_each_latched_move_once(instant: int) -> None:
    rows, trace = _run(instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    reads: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    for op in trace.operations:
        offset = op.at_ms - rows[op.command]["at_ms"]
        if isinstance(op.kind, str):
            reads[op.command].append((offset, op.kind, op.characteristic))
        else:
            assert op.kind is False and op.characteristic == _TX
            writes[op.command].append((offset, op.payload.hex()))
    assert {frame for burst in writes.values() for _, frame in burst} == FROZEN_FRAMES["powerlayer"]
    for name in ("connect", "reconnect:fault:link_loss"):
        assert reads.pop(name) == [(0, "read", _NAME), (0, "notify", _STATUS)]
    assert rows["reconnect:fault:link_loss"]["handles"] == [
        [258, _NAME],
        [259, _STATUS],
        [260, _TX],
    ]
    for name in ("read_positions", "after_reconnect:status"):
        assert reads.pop(name) == [(0, "read", _STATUS)]
    for name, (key, _, _) in _PRESETS.items():
        assert writes.pop(name) == [(0, key)]
        assert reads.pop(name) == [(3007, "read", _STATUS)]
        following = list(rows.values())[rows[name]["step"] + 1]
        assert following["at_ms"] - rows[name]["at_ms"] == 4007
    assert reads.pop("stop_after_flat") == [(3007, "read", _STATUS)]
    assert not reads
    saves = {f"memory_program_{i}" for i in (1, 2, 3)}
    assert {name for name, row in rows.items() if row.get("intended")} == saves | {
        "fault:link_loss"
    }
    for name in saves:
        assert (rows[name]["error"], rows[name]["detail"]) == ("ValueError", _NO_SAVE)
        assert "expect" not in rows[name]["call"]

    def pulses(key: str, count: int) -> list[tuple[int, str]]:
        return [(107 * i, key) for i in range(count)]

    for axis, alias, up, down in (
        ("back", "head", "0102", "0103"),
        ("legs", "feet", "0104", "0105"),
    ):
        for key, direction, action in ((up, "up", "open"), (down, "down", "close")):
            for name in (f"{axis}_{direction}", f"{alias}_{direction}", f"cover:{axis}_{action}"):
                assert writes.pop(name) == pulses(key, 10)
            assert writes.pop(f"stop:{axis}_{action}") == pulses(key, 3)
        assert rows[f"{axis}_stop"]["status"] == rows[f"{alias}_stop"]["status"] == "no_writes"
    assert rows["stop_all"]["status"] == "no_writes"
    for end, count, ms in (("expire", 6, 550), ("stop", 3, 250)):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        assert writes.pop(name) == pulses("0102", count)
    assert writes.pop("fault:link_loss") == pulses("0102", 3)
    assert writes.pop("after_reconnect:back_close") == pulses("0103", 10)
    assert writes.pop("stop_after_flat") == [(0, "0110"), (4007, "0102")]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
def test_frame_status_reports_track_both_axes_and_finish_after_the_last_refresh(
    instant: int,
) -> None:
    rows, trace = _run(instant)
    updates: dict[int, list] = defaultdict(list)
    for at, index, kind, key, value in trace.published:
        assert at == trace.device[index - 1][0]
        updates[index].append((kind, key, value))
    reports: dict[str, list[tuple[int, str, tuple[float, float]]]] = defaultdict(list)
    subscription = 0
    for n, (at, trigger, kind, uuid, payload, *args) in enumerate(trace.device, 1):
        if kind == "disconnect":
            subscription += 1
            continue
        op = trace.operations[trigger - 1]
        name = op.command
        if uuid == _NAME:
            assert (kind, payload) == ("value", "42454446524d")
            continue
        assert uuid == _STATUS and payload[:24] + payload[32:] == _FLAT[:24] + _FLAT[32:]
        assert (kind, args) == (("value", []) if op.kind == "read" else ("notify", [subscription]))
        positions = updates.pop(n)
        if name in ("read_positions", "after_reconnect:status"):
            assert positions.pop() == ("diagnostic", "frame_name", "BEDFRM")
        back, legs = positions
        assert back[:2] == ("position", "back") and legs[:2] == ("position", "legs")
        reports[name].append((at - rows[name]["at_ms"], payload[24:32], (back[2], legs[2])))
    assert not updates
    assert reports["connect"] == [(0, "004e0000", (0.5, 0))]
    assert reports["head_up"][0] == (114, "00500000", (0.6, 0))
    assert reports["legs_up"][0] == (114, "005b0002", (0.7, 0.1))
    for name, (_, counts, angles) in _PRESETS.items():
        halfway, arrived, confirmation = reports[name]
        assert halfway[0] == 407 and halfway[1] != counts
        assert arrived == (807, counts, angles)
        assert confirmation == (3007, counts, angles)
    assert reports["lease:expire"][1] == (221, "060a01d4", (30.1, 16))
    assert reports["lease:expire"][-1] == (542 + 1340, "062801d4", (30.6, 16))
    assert reports["lease:stop"][0] == (114, "062a01d4", (30.7, 16))
    assert reports["lease:stop"][-1] == (221 + 1340, "064401d4", (31.2, 16))
    assert reports["fault:link_loss"] == [(114, "064601d4", (31.3, 16))]
    assert reports["reconnect:fault:link_loss"] == [(0, "064801d4", (31.3, 16))]
    assert reports["after_reconnect:status"] == [(0, "063601d4", (30.9, 16))]
    assert reports["after_reconnect:back_close"][-1] == (970 + 1340, "061e01d4", (30.4, 16))


async def test_follow_callbacks_removed_and_stale_confirmation_changes_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # conftest suppresses follow-up reads on stationary mocks. Replay has a virtual clock.
    monkeypatch.setattr("custom_components.adjustable_bed.beds.base._FOLLOW_BOUND_SECONDS", 90.0)
    snapshot = wire_store.load(family=_FAMILY)
    register = wire_snapshot.Coordinator.register_position_callback
    with patch.object(
        wire_snapshot.Coordinator, "register_position_callback", autospec=True, side_effect=register
    ) as registrations:
        assert await wire_snapshot.replay(snapshot, require_full=True) == {}
    assert registrations.call_count == 2 * (len(_PRESETS) + 1)
    assert all(not call.args[0]._position_callbacks for call in registrations.call_args_list)

    case = snapshot["scenarios"][_FAMILY]
    at = case["commands"]["preset_zero_g"]["at_ms"] + 3007
    reply = next(row for row in case["info"]["device"] if row[0] == at and row[2] == "value")
    assert reply[4][24:32] == "04b4027f"
    reply[4] = _FLAT
    # A different position during confirmation restarts the quiet period. The next
    # operation must be another status read, before any new preset key is sent.
    respond = wire_snapshot.ReplayClient.respond
    with patch.object(
        wire_snapshot.ReplayClient, "respond", autospec=True, side_effect=respond
    ) as operations:
        assert _FAMILY in await wire_snapshot.replay(snapshot, require_full=True)
    following = [
        call.args[2:4] for call in operations.call_args_list if call.args[1] == reply[1] + 1
    ]
    assert following == [("read", _STATUS)] * 2
