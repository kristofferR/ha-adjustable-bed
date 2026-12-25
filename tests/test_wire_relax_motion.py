"""Relax Motion 1.5.0 (521) motion, sleep feedback and compatibility probes."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.relax_motion import build
from tests.relax_motion_vectors import EXTRA, P1, P2

_APP = "relax_motion"
_TX = "00001001-0000-1000-8000-00805f9b34fb"
_RX = "00001002-0000-1000-8000-00805f9b34fb"
_INDICATE = "00001004-0000-1000-8000-00805f9b34fb"
_DUAL = ":relax:32:dual_notify"
_AGAIN = "reconnect:fault:link_loss"
_QUERY = "0102011200000000"
_REPLY = "de82011203000000"
_STOP = "01010000000000"
_ZEROS = "0000000000"
_NEW_BOX_STOP = "ee01050000000000c0"
_BACK = "01030110270000"
_COMBINED = "01100100000000"
_CONTROL = (
    "This control is unavailable for the selected Relax Motion model, app page or current state."
)
_SESSION = (
    "The Relax Motion Bluetooth session or selected model changed. Reconnect the bed and try again."
)
_MEMORY = "Choose a memory slot supported by the selected Relax Motion model."
# First serial on the fault probe, including frames built ahead of the STOP.
_FAULT = {
    "": 0x95,
    ":cheers_en:32": 0x77,
    ":cheers_zh:32": 0xA2,
    ":legacy:500": 0x69,
    ":relax:14": 0x2B,
    ":relax:31": 0x97,
}
_SETTINGS = {
    "switch:relax_motion_snore=on": ("03031101000000", "snore", True, "snore_on"),
    "switch:relax_motion_snore=off": ("03031100000000", "snore", False, "snore_off"),
    "number:relax_motion_snore_interval=0": ("03051100000000", "snore_interval", 0, "interval_min"),
    "number:relax_motion_snore_interval=120": (
        "030511201c0000",
        "snore_interval",
        120,
        "interval_max",
    ),
}
type Writes = dict[str, list[tuple[int, str]]]


def _run(suffix: str, instant: int) -> tuple[dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_APP + suffix]
    info = case["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("no_lease")
    assert not info.get("interrupted_writes")
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert not any(r[2] == "position" for r in run.published)
    writes: Writes = defaultdict(list)
    for op in run.operations:
        if op.kind == "notify":
            assert op.command in {"connect", _AGAIN}
            assert op.characteristic in ({_RX, _INDICATE} if suffix == _DUAL else {_RX})
        else:
            assert op.kind is (suffix != _DUAL) and op.characteristic == _TX
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    for key, row in rows.items():
        if row["status"] == "error" and key != "fault:link_loss":
            assert row["error"] == "ServiceValidationError" and row["intended"] and not writes[key]
            assert row["detail"] == (_MEMORY if key.startswith("memory_") else _CONTROL)
    return rows, run, writes


def _bodies(writes: Writes, key: str) -> list[tuple[int, str]]:
    """Strip only the P1 builder counter. It can advance without a write."""
    return [(at, frame[2:]) for at, frame in writes[key]]


@pytest.mark.parametrize("instant", [0, 1])
def test_requests_cover_the_reachable_literal_vectors(instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    frames = {
        op.payload.hex()
        for case in snapshot["scenarios"].values()
        for op in wire_contract.timeline(case, snapshot["chars"], instant).operations
        if type(op.kind) is bool
    }
    assert {v[-1][2:] for v in P1} <= {f[2:] for f in frames if len(f) == 16}
    assert {v[-1] for v in P2} <= frames
    # Only the first row has a shipped editor slot. The others need persisted input.
    assert {v[-1] for v in EXTRA} & frames == {"ee02050605000000c0"}


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", [*_FAULT, _DUAL])
def test_sleep_query_enables_settings_and_publication(suffix: str, instant: int) -> None:
    rows, run, writes = _run(suffix, instant)
    at = 1500 if suffix.startswith(":cheers_") else 200
    dual = suffix == _DUAL
    assert writes["connect"] == (
        [(0, ""), (0, ""), (200, _QUERY), (207, "0202011200000000")]
        if dual
        else [(0, ""), (at, _QUERY)]
    )
    assert run.operations[0].characteristic == _RX
    assert run.device[0] == [at + 7, 3 if dual else 2, "notify", _RX, _REPLY, 0]
    assert [r for r in run.published if r[:2] == [at + 7, 1]] == [
        [at + 7, 1, "state", "relax_motion_sleep", True],
        [at + 7, 1, "state", "relax_motion_snore_ready", True],
    ]
    for key, (body, state, value, _) in _SETTINGS.items():
        assert rows[key]["status"] == "ok" and "intended" not in rows[key]
        assert _bodies(writes, key) == [(200, body)]
        assert [
            rows[key]["at_ms"] + 207,
            2 if dual else 1,
            "state",
            _APP + "_" + state,
            value,
        ] in run.published
    if dual:
        assert run.operations[1].characteristic == _INDICATE
        assert run.device[1:] == [[214, 4, "notify", _INDICATE, "0082011200000000", 1]]
        assert [r for r in run.published if r[:2] == [214, 2]] == [
            [214, 2, "state", "relax_motion_sleep", False],
            [214, 2, "state", "relax_motion_snore_ready", True],
        ]
        assert _bodies(writes, "snore:two_minutes") == [(200, "03051178000000")]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("suffix", "serial"), _FAULT.items())
def test_delivered_hold_loss_and_unanswered_reconnect(
    suffix: str, serial: int, instant: int
) -> None:
    rows, run, writes = _run(suffix, instant)
    lost = rows["fault:link_loss"]
    assert lost["error"] == "HomeAssistantError" and lost["detail"] == _SESSION
    assert lost["intended"] and lost["elapsed_ms"] == 300
    storage = suffix == ":relax:14"
    assert writes["fault:link_loss"] == [
        (0, f"{serial:02x}" + _STOP),
        (207, f"{serial + 1:02x}" + (_COMBINED if storage else _BACK)),
    ]
    at = lost["at_ms"] + 250
    assert run.device[1:] == [[at, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]]
    assert [at, 2, "state", "relax_motion_snore_ready", None] in run.published
    assert rows[_AGAIN]["at_ms"] == at + 50
    assert [261, _TX] in rows[_AGAIN]["handles"] and [262, _RX] in rows[_AGAIN]["handles"]
    assert writes[_AGAIN] == [(0, ""), (1500 if suffix.startswith(":cheers_") else 200, _QUERY)]
    for key, (_, _, _, probe) in _SETTINGS.items():
        denied = rows[f"unanswered:{probe}"]
        assert denied["step"] > rows[_AGAIN]["step"] and denied["call"] == rows[key]["call"]
        assert denied["status"] == "error" and denied["intended"] and denied["writes"] == []
    down = "0301110100000000" if storage else "0301030100000000"
    assert writes["after_reconnect:close"] == [(0, "02" + _STOP), (207, down), (1000, "04" + _STOP)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", [*_FAULT, _DUAL])
def test_p1_pad_leases_and_conditional_controls(suffix: str, instant: int) -> None:
    rows, _, writes = _run(suffix, instant)
    moves = {"back": _BACK, "legs": "01070110270000"}
    if suffix == ":relax:14":
        moves = {"all_motors": _COMBINED}
        common = [(0, _STOP), (207, "01110100000000")]
        assert _bodies(writes, "preset_flat") == common
        for key in ("cover:all_motors_close", "hold_all_motors_down", "after_reconnect:close"):
            assert _bodies(writes, key) == [*common, (1000, _STOP)]
        assert _bodies(writes, "stop:all_motors_close") == [*common, (300, _STOP), (307, _STOP)]
    elif suffix == ":relax:31":
        moves["lumbar"] = "010b0110270000"
    assert {key for key in rows if key.startswith("cover:") and key.endswith("_open")} == {
        f"cover:{axis}_open" for axis in moves
    }
    for axis, frame in moves.items():
        assert _bodies(writes, f"cover:{axis}_open") == [(0, _STOP), (207, frame), (1000, _STOP)]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        key = "lease:" + end
        row = rows[key]
        assert row["call"]["mode"] == "latched" and row["before_release"] == 2
        assert row["call"]["duration_ms"] == 1250 and row["call"]["renew_after_ms"] == 750
        assert row["ended_ms"] == deadline
        expected = [(0, _STOP), (207, next(iter(moves.values()))), (deadline, _STOP)]
        if end == "stop":
            expected.append((deadline + 7, _STOP))
        assert _bodies(writes, key) == expected
    if suffix == ":cheers_en:32":
        assert rows["memory_recall_1"]["intended"] and rows["memory_program_1"]["intended"]
        assert "massage:head_middle" not in rows
    if suffix == ":cheers_zh:32":
        assert _bodies(writes, "button:relax_motion_rhythm_2") == [
            (0, _STOP),
            (207, "01310200000000"),
        ]
        assert _bodies(writes, "massage:head_middle") == [(0, _STOP), (207, "01210200000000")]
        assert _bodies(writes, "massage:foot_middle") == [(0, _STOP), (207, "01290200000000")]
        assert _bodies(writes, "massage:ordinary") == [(0, _STOP), (207, "01000200000000")]
        assert _bodies(writes, "massage:ordinary_head") == [(0, _STOP), (207, "01020200000000")]
    if suffix in ("", _DUAL):
        assert _bodies(writes, "massage:head_middle") == [(0, _STOP), (207, "01020200000000")]
        assert _bodies(writes, "light_level_128") == [(0, _STOP), (207, "01010580ffffff")]
        assert _bodies(writes, "memory_program_1") == [(0, "01100300000000")]
        assert _bodies(writes, "memory_recall_1") == [(0, _STOP), (207, "01110300000000")]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("model", ["500", "725"])
def test_new_box_held_refresh_bursts_and_paired_release(model: str, instant: int) -> None:
    rows, run, writes = _run(f":relax:{model}", instant)
    assert not run.device and writes["connect"] == [(0, "")]
    prep = [(100, _ZEROS), (200, _ZEROS)]
    moves = {"back": ("01", "02"), "legs": ("04", "08")}
    if model == "725":
        moves["lumbar"] = ("10", "20")
    for axis, codes in moves.items():
        for action, code in zip(("open", "close"), codes, strict=True):
            frame = "ee0105000000" + code + "00c0"
            assert writes[f"cover:{axis}_{action}"] == [
                *prep,
                *((307 + 107 * n, frame) for n in range(7)),
                (1100, _NEW_BOX_STOP),
                (1200, _NEW_BOX_STOP),
            ]
    for end, deadline, ticks in (("expire", 2000, 16), ("stop", 1375, 10)):
        key = "lease:" + end
        row = rows[key]
        assert row["call"]["mode"] == "stream" and row["before_release"] == 2 + ticks
        assert row["call"]["duration_ms"] == 1250 and row["call"]["renew_after_ms"] == 750
        assert row["ended_ms"] == deadline
        ends = (100, 200, 307, 407) if end == "stop" else (100, 200)
        release = [(deadline + at, _NEW_BOX_STOP) for at in ends]
        assert writes[key] == [
            *prep,
            *((307 + n * 107, "ee01050000000100c0") for n in range(ticks)),
            *release,
        ]
    assert writes["preset_flat"] == [
        *prep,
        *((at, "ee01050800000000c0") for at in (307, 414, 521)),
        (728, _ZEROS),
        (828, _ZEROS),
    ]
    if model == "500":
        assert writes["memory_recall_1"] == [
            *prep,
            *((at, "ee01050001000000c0") for at in (307, 414, 521)),
            (728, _ZEROS),
            (828, _ZEROS),
        ]
        assert writes["memory_program_1"] == [
            *((at, "ee02050605000000c0") for at in (0, 107, 214)),
            (421, _ZEROS),
            (521, _ZEROS),
        ]
    else:
        assert rows["memory_recall_1"]["intended"] and rows["memory_program_1"]["intended"]


def _route(suffix: str = "") -> Route:
    scenario, layout = wire_inputs.case(_APP + suffix)
    return Route(
        _APP,
        scenario.protocol_variant,
        "unrelated",
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )


def test_receiver_requires_subscription_capability_and_an_actual_lost_hold() -> None:
    route = _route()
    assert build(replace(route, bed_type="other")) is None
    assert build(replace(route, variant="legacy")) is None
    assert build(replace(route, layout={})) is None
    assert (
        build(replace(route, entry_data={"product_type": "14", "protocol_variant": "cheers_en"}))
        is None
    )
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("write", _TX, bytes.fromhex(_QUERY), 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="query"):
        bed.respond("before", "-", b"", 1, notify)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _RX, bytes.fromhex(_QUERY), 1, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 207, notify)
    notify.assert_called_once_with(_RX, bytes.fromhex(_REPLY))
    assert not bed.intended(
        "unanswered:snore_on", "ServiceValidationError", _CONTROL, declared=True
    )
    assert not bed.intended("fault:link_loss", "HomeAssistantError", _SESSION, declared=True)
    for bad in ("0103051179000000", "0103031102000000", "0101030111270000", "0101300200000000"):
        with pytest.raises(ValueError, match="P1"):
            bed.respond("write", _TX, bytes.fromhex(bad), 208, notify)
    bed.respond("write", _TX, bytes.fromhex("0101030110270000"), 214, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 230, notify)
    bed.respond("disconnect", "-", b"", 250, notify)
    assert bed.intended("fault:link_loss", "HomeAssistantError", _SESSION, declared=True)
    assert not bed.intended("fault:link_loss", "HomeAssistantError", "changed", declared=True)
    bed.respond("subscribe", _RX, b"", 300, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 507, notify)
    notify.assert_called_once()
    with pytest.raises(ValueError, match="P1"):
        bed.respond("write", _TX, bytes.fromhex("0303031101000000"), 520, notify)
    assert bed.intended("unanswered:snore_on", "ServiceValidationError", _CONTROL, declared=True)
    assert not bed.intended(
        "switch:relax_motion_snore=on", "ServiceValidationError", _CONTROL, declared=True
    )
    assert not bed.intended("unanswered:snore_on", "ValueError", _CONTROL, declared=True)
    assert not bed.intended(
        "unanswered:snore_on", "ServiceValidationError", "changed", declared=True
    )
    assert not bed.intended(
        "unanswered:snore_on", "ServiceValidationError", _CONTROL, declared=False
    )


def test_receiver_rejects_an_incomplete_release_before_the_next_command() -> None:
    recipe = build(_route(":relax:500"))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    for frame in ("ee01050000001000c0", "ee02050606000000c0"):
        with pytest.raises(ValueError, match="P2"):
            bed.respond("write", _TX, bytes.fromhex(frame), 100, notify)
    bed.respond("write", _TX, bytes.fromhex("ee01050000000100c0"), 307, notify)
    with pytest.raises(ValueError, match="identical"):
        bed.respond("write", _TX, bytes.fromhex("ee01050000000800c0"), 414, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 450, notify)
    with pytest.raises(ValueError, match="end in Stop"):
        bed.respond("write", _TX, bytes(5), 500, notify)
    stop = bytes.fromhex(_NEW_BOX_STOP)
    bed.respond("write", _TX, stop, 500, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 501, notify)
    bed.respond("write", _TX, stop, 600, notify)
    bed.respond("before", "-", b"", 601, notify)
    notify.assert_not_called()
    assert bed.intended("lights_on", "ServiceValidationError", _CONTROL, declared=False)
    assert not bed.intended("lights_on", "ServiceValidationError", _CONTROL, declared=True)
    assert not bed.intended("lights_on", "ServiceValidationError", "changed", declared=False)
    assert not bed.intended("preset_flat", "ServiceValidationError", _CONTROL, declared=False)


async def test_replay_rejects_sleep_reply_that_does_not_unlock_settings() -> None:
    snapshot = wire_store.load(family=_APP)
    sid = _APP + _DUAL
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    events = snapshot["scenarios"][sid]["info"]["device"]
    events[0][4] = "de82011204000000"
    mismatches = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert all(key in mismatches[sid] for key in _SETTINGS)
    # A second true reply leaves all controls available but changes the reported state.
    events[0][4] = _REPLY
    events[1][4] = "0082011201000000"
    mismatches = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published" in mismatches[sid] and "relax_motion_sleep" in mismatches[sid]
