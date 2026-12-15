"""CHEERS Smart Butler 2.0.3 (804) motor and mattress exchanges."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.cheers_smart_butler import build

_APP = "cheers_smart_butler"
_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
_FFF3 = "0000fff3-0000-1000-8000-00805f9b34fb"
_LOW = ("", ":15", ":33", ":45", ":9")
_HIGH = (":500", ":725")
_AGAIN = "reconnect:fault:link_loss"
_VECTORS = wire_contract.read_json(
    Path(__file__).with_name("fixtures") / "cheers_smart_butler_vectors.json"
)
_P1 = {key: value[2:] for key, value in _VECTORS["audited_p1"].items()}
_P2 = _VECTORS["p2"]
_P3 = _VECTORS["p3"]
_QUERY = "0102011200000000"
_SLEEP = "0782011202000000"
_NO_SLEEP = "0782011204000000"
_STOP = _P1["all stop"]
_ZERO = _P2["Global STOP"]
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)

type Writes = dict[str, list[tuple[int, str]]]


def _run(suffix: str, instant: int) -> tuple[dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_APP + suffix]
    info = case["info"]
    assert info["receiver"] == "model" and not info["time_controls"]
    assert not info.get("gaps") and not info.get("no_lease") and not info.get("interrupted_writes")
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    gatt = info["setup"]["gatt"]
    mattress = suffix == ":mattress"
    response = suffix not in (":9", ":mattress")
    if mattress:
        assert gatt["services"] == [[_FFF0, [_FFF3]]]
        assert gatt["properties"] == {_FFF3: ["write-without-response"]}
    else:
        assert gatt["services"] == [[_SERVICE, [_TX, _RX]]]
        assert gatt["properties"] == {
            _TX: ["write" if response else "write-without-response"],
            _RX: ["notify" if response else "indicate"],
        }
        assert gatt["descriptors"] == {_RX: [_CCCD]}
    writes: Writes = defaultdict(list)
    counter = 0
    for op in run.operations:
        if op.kind == "notify":
            assert not mattress and op.characteristic == _RX and op.command in ("connect", _AGAIN)
            counter = 0
        else:
            assert op.kind is response and op.characteristic == (_FFF3 if mattress else _TX)
            if not mattress and len(op.payload) == 8:
                counter += 1
                assert op.payload[0] == counter
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert not any(r[2] == "position" for r in run.published)
    return rows, run, writes


def _bodies(writes: Writes, key: str) -> list[tuple[int, str]]:
    """Compare literal P1 bodies after checking the sequence in _run."""
    return [(at, frame[2:]) for at, frame in writes[key]]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", [*_LOW, *_HIGH, ":mattress"])
def test_startup_and_only_the_known_incompatible_probes(suffix: str, instant: int) -> None:
    rows, run, writes = _run(suffix, instant)
    if suffix == ":mattress":
        assert writes["connect"] == [(1000, _P3["initializer"])]
        assert not run.published
    else:
        assert writes["connect"] == [(0, ""), (0, _QUERY)]
        assert run.device[0] == [7, 2, "notify", _RX, _NO_SLEEP if suffix == ":9" else _SLEEP, 0]
        assert run.published[0] == [7, 1, "diagnostic", "sleep_capability_reported", suffix != ":9"]
        assert not any("snore_interval" in key for key in rows)

    rejected = set()
    if suffix in (":15", ":mattress"):
        rejected |= {
            f"{axis}_{direction}"
            for axis in ("head", "back", "legs", "feet")
            for direction in ("up", "down")
        }
    if suffix in (":15", ":500", ":725", ":mattress"):
        rejected.update(("lights_on", "lights_off", "preset_tv"))
    if suffix in (":500", ":mattress"):
        rejected.update(("preset_zero_g", "preset_anti_snore"))
    if suffix == ":mattress":
        rejected.update(("preset_flat", "memory_recall_1", "memory_program_1"))
    assert {
        k for k, r in rows.items() if r["status"] == "error" and k != "fault:link_loss"
    } == rejected
    for key in rejected:
        assert rows[key]["intended"] and rows[key]["error"] == "ServiceValidationError"
        assert "expect" not in rows[key]["call"] and not writes[key]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", _LOW)
def test_p1_axes_flat_and_stop_during_dispatch(suffix: str, instant: int) -> None:
    rows, _, writes = _run(suffix, instant)
    axes = {"back": (_P1["back up"], _P1["back down"]), "legs": (_P1["legs up"], _P1["legs down"])}
    if suffix == ":15":
        axes = {"all_motors": ("01100100000000", "01110100000000")}
        assert _bodies(writes, "hold_all_motors_down") == [
            (0, _STOP),
            (1007, _P1["recover / flat"]),
            (2007, _STOP),
        ]
    if suffix == ":9":
        axes["lumbar"] = (_P1["lumbar up"], _P1["lumbar down"])
    assert {k for k in rows if k.startswith("cover:") and k.endswith("_open")} == {
        f"cover:{axis}_open" for axis in axes
    }
    for axis, pair in axes.items():
        for action, frame in zip(("open", "close"), pair, strict=True):
            assert _bodies(writes, f"cover:{axis}_{action}") == [
                (0, _STOP),
                (1007, frame),
                (1207, _STOP),
            ]
            assert _bodies(writes, f"stop:{axis}_{action}") == [(0, _STOP), (300, _STOP)]
    assert _bodies(writes, "preset_flat") == [(0, _STOP), (1007, _P1["recover / flat"])]
    assert _bodies(writes, "preset_zero_g") == [(0, _STOP), (1007, _P1["zero gravity"])]
    assert _bodies(writes, "preset_anti_snore") == [(0, _STOP), (1007, _P1["anti-snore preset"])]
    assert _bodies(writes, "memory_program_1") == [(0, _P1["save M1 / M2"])]
    assert _bodies(writes, "memory_recall_2") == [(0, _STOP), (1007, _P1["recall M2"])]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", ["", ":9", ":33", ":45"])
def test_p1_light_and_massage_publish_at_delivery(suffix: str, instant: int) -> None:
    rows, run, writes = _run(suffix, instant)
    level = "light_level_128"
    assert _bodies(writes, level) == [(1000, _VECTORS["sealed_p1"]["P1-light"][-1][2:])]
    assert [rows[level]["at_ms"] + 1007, 1, "state", "light_level", 128] in run.published
    for option, frame in (("10 s", "0301110a000000"), ("6000 s", "03011170170000")):
        key = f"light_timer_{option}"
        assert _bodies(writes, key) == [(0, frame)]
        assert [rows[key]["at_ms"] + 7, 1, "state", "light_timer_option", option] in run.published

    both = ["cheers_smart_butler_head_massage_mode", "cheers_smart_butler_foot_massage_mode"]
    for i, (zone, off) in enumerate((("head", "01230100000000"), ("foot", "01240100000000"))):
        key = f"select:cheers_smart_butler_{zone}_massage=off"
        assert _bodies(writes, key) == [
            (0, _STOP),
            (1007, "01000200000000" if suffix == ":9" else off),
        ]
        at = rows[key]["at_ms"] + 1014
        states = both if suffix == ":9" else [both[i]]
        assert [p for p in run.published if p[0] == at] == [
            [at, 1, "state", state, "off"] for state in states
        ]

    stop = "button:cheers_smart_butler_massage_off"
    if suffix == ":9":
        assert stop not in rows
    else:
        assert _bodies(writes, stop) == [(0, _STOP), (1007, "01000200000000")]
    if suffix == "":
        for name, frame in (
            ("cozy_sleep", "01010600000000"),
            ("rhythm_1", "01300200000000"),
            ("rhythm_2", "01310200000000"),
            ("rhythm_3", "01000000000000"),
        ):
            assert _bodies(writes, f"button:cheers_smart_butler_{name}") == [
                (0, _STOP),
                (1007, frame),
            ]
    else:
        assert not any("rhythm_" in key or "cozy_sleep" in key for key in rows)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", _HIGH)
def test_high_box_normal_packets_and_confirmed_saves(suffix: str, instant: int) -> None:
    rows, _, writes = _run(suffix, instant)
    axes = {"back": "Back", "legs": "Legs"}
    if suffix == ":725":
        axes["lumbar"] = "Waist (third UI axis)"
        assert writes["preset_anti_snore"] == [(0, _ZERO), (1007, _P2["Anti-snore preset"])]
        assert writes["preset_zero_g"] == [(0, _ZERO), (1007, _P2["Zero-gravity preset"])]
    else:
        assert "cover:lumbar_open" not in rows
    for axis, label in axes.items():
        for action, direction in (("open", "up"), ("close", "down")):
            frame = _P2[f"{label} {direction}"]
            assert writes[f"cover:{axis}_{action}"] == [(0, _ZERO), (207, frame), (407, _ZERO)]
            assert writes[f"stop:{axis}_{action}"] == [
                (0, _ZERO),
                (207, frame),
                (300, _ZERO),
                (307, _ZERO),
            ]
    assert writes["preset_flat"] == [(0, _ZERO), (1007, _P2["Restore / flat"])]
    for slot in range(1, 6):
        key = f"memory_program_{slot}"
        assert rows[key]["call"]["method"] == "program_memory_confirmed"
        assert (
            writes[key]
            == writes[f"button:program_memory_{slot}"]
            == [(0, _P2[f"Save memory {slot}"])]
        )
        assert writes[f"memory_recall_{slot}"] == [(0, _ZERO), (1007, _P2[f"Recall memory {slot}"])]


@pytest.mark.parametrize("instant", [0, 1])
def test_mattress_only_releases_a_pressed_direction(instant: int) -> None:
    rows, _, writes = _run(":mattress", instant)
    assert {k for k, r in rows.items() if r.get("ok", r["status"]) == "no_writes"} == {
        "head_stop",
        "back_stop",
        "legs_stop",
        "feet_stop",
        "stop_all",
        "cover:all_motors_stop",
    }
    for action, direction, pin in (("open", "up", 2), ("close", "down", 3)):
        press, release = _P3[f"AT+IO{pin}=0"], _P3[f"AT+IO{pin}=1"]
        assert (
            writes[f"cover:all_motors_{action}"]
            == writes[f"stop:all_motors_{action}"]
            == [(0, press), (200, release)]
        )
        assert writes[f"hold_all_motors_{direction}"] == [(0, press), (1000, release)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", [*_LOW, *_HIGH, ":mattress"])
def test_renewal_expiry_and_stop(suffix: str, instant: int) -> None:
    rows, _, writes = _run(suffix, instant)
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        key = f"lease:{end}"
        row = rows[key]
        assert row["ended_ms"] == row["call"]["end_after_ms"] == deadline
        assert row["call"]["duration_ms"] == 1250 and row["call"]["renew_after_ms"] == 750
        assert row["call"]["mode"] == ("stream" if suffix in _HIGH else "latched")
        if suffix == ":mattress":
            assert row["before_release"] == 1
            assert writes[key] == [(0, _P3["AT+IO2=0"]), (deadline, _P3["AT+IO2=1"])]
            continue
        if suffix in _HIGH:
            held = [(0, _ZERO), *((t, _P2["Back up"]) for t in range(207, deadline, 200))]
            release, actual = _ZERO, writes[key]
        else:
            held = [(0, _STOP), (1007, "01100100000000" if suffix == ":15" else _P1["back up"])]
            release, actual = _STOP, _bodies(writes, key)
        assert row["before_release"] == len(held)
        expected = [*held, (deadline, release)]
        if end == "stop":
            expected.append((deadline + 7, release))
        assert actual == expected


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("suffix", ["", ":725", ":mattress"])
def test_loss_after_press_and_new_link_only_lower(suffix: str, instant: int) -> None:
    rows, run, writes = _run(suffix, instant)
    lost = rows["fault:link_loss"]
    assert lost["intended"] and lost["error"] == "BedNotConnectedError"
    assert lost["detail"] == _DISCONNECTED
    if suffix == ":mattress":
        deadline = 200
        before = [(0, _P3["AT+IO2=0"])]
        lower = [(0, _P3["AT+IO3=0"]), (200, _P3["AT+IO3=1"])]
    elif suffix == ":725":
        deadline = 407
        before = [(0, _ZERO), (207, _P2["Back up"])]
        lower = [(0, _ZERO), (207, _P2["Back down"]), (407, _ZERO)]
    else:
        deadline = 1207
        before = [(0, "8701010000000000"), (1007, "8801010100000000")]
        lower = [(0, "0201010000000000"), (1007, "0301020100000000"), (1207, "0401010000000000")]
    assert lost["elapsed_ms"] == deadline
    assert writes["fault:link_loss"] == before
    reconnect = rows[_AGAIN]
    assert reconnect["at_ms"] == lost["at_ms"] + deadline
    assert reconnect["call"]["first_handle"] == 257
    drop = [reconnect["at_ms"] - 100, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    assert writes[_AGAIN] == writes["connect"]
    assert writes["after_reconnect:lower"] == lower
    assert rows["after_reconnect:lower"]["at_ms"] == reconnect["at_ms"] + writes[_AGAIN][-1][0] + 7
    if suffix == ":mattress":
        assert run.device == [drop] and reconnect["handles"] == [[258, _FFF3]]
    else:
        assert reconnect["handles"] == [[258, _TX], [259, _RX]]
        reply_at = reconnect["at_ms"] + 7
        trigger = next(
            n for n, op in enumerate(run.operations, 1) if op.command == _AGAIN and op.payload
        )
        assert run.device[1:] == [drop, [reply_at, trigger, "notify", _RX, _NO_SLEEP, 1]]
        assert run.published[-1] == [reply_at, 3, "diagnostic", "sleep_capability_reported", False]


def _route(suffix: str) -> Route:
    scenario, layout = wire_inputs.case(_APP + suffix)
    return Route(
        _APP,
        scenario.protocol_variant,
        "unrelated",
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )


def test_motor_selection_subscription_and_unreleased_pad() -> None:
    route = _route(":15")
    assert not build(replace(route, variant="other"))
    assert not build(replace(route, entry_data={**route.entry_data, "product_type": "5000"}))
    assert not build(replace(route, layout={**route.layout, "descriptors": {}}))
    assert not build(replace(route, layout={**route.layout, "services": {_FFF0: [_TX, _RX]}}))
    assert not build(replace(route, receiver_options={"sleep_reply": 3}))
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("write", _TX, bytes.fromhex(_QUERY), 7, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        bed.respond("before", "-", b"", 1, notify)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _RX, bytes.fromhex(_QUERY), 7, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 7, notify)
    notify.assert_called_once_with(_RX, bytes.fromhex(_SLEEP))
    with pytest.raises(ValueError, match="P1"):
        bed.respond("write", _TX, bytes.fromhex("020301110a000000"), 14, notify)
    up = bytes.fromhex("0301100100000000")
    with pytest.raises(ValueError, match="preparatory STOP"):
        bed.respond("write", _TX, up, 14, notify)
    bed.respond("write", _TX, bytes.fromhex("0201010000000000"), 14, notify)
    bed.respond("write", _TX, up, 1021, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 1221, notify)
    detail = "Contract Test Bed does not support light."
    assert bed.intended("lights_on", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("lights_on", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("lights_on", "ServiceValidationError", "changed", declared=False)
    assert not bed.intended("preset_tv", "ServiceValidationError", detail, declared=False)


def test_high_box_rejects_wrong_box_or_changed_refresh() -> None:
    recipe = build(_route(":500"))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 7, notify)
    for frame in (
        "0000000000",
        "ee02050605000000c0",
        "ee01050000000101c0",
        _P2["Waist (third UI axis) up"],
    ):
        with pytest.raises(ValueError, match="P2"):
            bed.respond("write", _TX, bytes.fromhex(frame), 10, notify)
    bed.respond("write", _TX, bytes.fromhex(_ZERO), 14, notify)
    bed.respond("write", _TX, bytes.fromhex(_P2["Back up"]), 221, notify)
    for frame, at in ((_P2["Back down"], 421), (_P2["Back up"], 422)):
        with pytest.raises(ValueError, match="refresh"):
            bed.respond("write", _TX, bytes.fromhex(frame), at, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 425, notify)
    bed.respond("write", _TX, bytes.fromhex(_ZERO), 432, notify)
    bed.respond("before", "-", b"", 432, notify)
    notify.assert_called_once()


def test_mattress_requires_fresh_initializer_and_direction_specific_cleanup() -> None:
    recipe = build(_route(":mattress"))
    assert recipe
    bed, notify = recipe.bed, Mock()
    auth = bytes.fromhex(_P3["initializer"])
    with pytest.raises(ValueError, match="initializer"):
        bed.respond("write", _FFF3, auth + b"\r\n", 1007, notify)
    bed.respond("write", _FFF3, auth, 1007, notify)
    bed.respond("write", _FFF3, b"AT+IO2=0", 1014, notify)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=True)
    for frame in (b"AT+IO3=1", b"AT+IO2=0", bytes.fromhex(_ZERO)):
        with pytest.raises(ValueError, match="release"):
            bed.respond("write", _FFF3, frame, 1030, notify)
    bed.respond("disconnect", "-", b"", 1107, notify)
    assert bed.intended("fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=True)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", "changed", declared=True)
    assert not bed.intended("fault:link_loss", "ValueError", _DISCONNECTED, declared=True)
    assert not bed.intended(
        "fault:link_loss", "BedNotConnectedError", _DISCONNECTED, declared=False
    )
    with pytest.raises(ValueError, match="initializer"):
        bed.respond("write", _FFF3, b"AT+IO3=0", 1214, notify)
    notify.assert_not_called()


async def test_replay_catches_sleep_diagnostic_and_direction_mutations() -> None:
    snapshot = wire_store.load(family=_APP)
    motor, mattress = _APP + ":9", _APP + ":mattress"
    assert await wire_snapshot.replay(snapshot, [motor, mattress], require_full=True) == {}
    snapshot["scenarios"][motor]["info"]["device"][0][4] = _SLEEP
    snapshot["scenarios"][mattress]["commands"]["cover:all_motors_close"]["writes"][1][3] = _P3[
        "AT+IO2=1"
    ]
    mismatches = await wire_snapshot.replay(snapshot, [motor, mattress], require_full=True)
    assert "published" in mismatches[motor] and "sleep_capability_reported" in mismatches[motor]
    assert "cover:all_motors_close" in mismatches[mattress]
