"""INNOVA 2.0, C01-C34 and both notification lengths on the live app route."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.innova import Innova, build

_BASE = "keeson:innova"
_FOUR = "keeson:innova:4M"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_LAST_RX = "0000fff3-0000-1000-8000-00805f9b34fb"
_LAST = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_ZERO = "e5fe160000000006"
_LIGHT = "e5fe160000020004"
_TIMER = "e5fe160002000004"
_HEAD = ("e5fe160100000005", "e5fe160200000004")
_FEET = ("e5fe160400000002", "e5fe1608000000fe")
_LUMBAR = ("e5fe1640000000c6", "e5fe168000000086")
_WAIST = ("e5fe1610000000f6", "e5fe1620000000e6")
_UNION = ("e5fe160500000001", "e5fe160a000000fc")
_UNKNOWN = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


def test_receiver_selects_only_innova_and_enforces_one_key_stream() -> None:
    scenario, layout = wire_inputs.case(_FOUR)
    route = Route("keeson", "innova", "arbitrary", layout, scenario.entry_data)
    assert build(replace(route, variant="auto")) is None
    assert build(replace(route, bed_type="innova")) is None
    assert build(replace(route, entry_data={"motor_count": 5})) is None
    for role in (_TX, _RX):
        assert build(replace(route, layout={"services": {"s": [role]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Innova)
    bed = recipe.bed
    notify = Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 100, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_HEAD[0])
    bed.respond("subscribe", _RX, b"", 0, notify)
    notify.assert_called_once_with(f"{_LAST_RX}/{_RX}", bytes.fromhex("00" * 13 + "400100"))
    with pytest.raises(ValueError, match="last matching"):
        bed.respond_gatt(
            "write", next(iter(layout["services"])), _TX, bytes.fromhex(_HEAD[0]), 1, notify
        )
    with pytest.raises(ValueError, match="invalid e5le"):
        write("e5fe160100000004")
    with pytest.raises(ValueError, match="layout"):
        write(_UNION[0])
    write(_WAIST[0])
    with pytest.raises(ValueError, match="before release"):
        write(_WAIST[1])
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 150, notify)
    write(_ZERO)
    assert not bed.intended("lights_on", "ServiceValidationError", _UNKNOWN, declared=False)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "Not connected to bed", declared=True
    )
    bed.respond("disconnect", "-", b"", 200, notify)
    with pytest.raises(ValueError, match="subscription"):
        write(_LIGHT)


def test_only_the_suppressed_lamp_report_explains_the_two_old_refusals() -> None:
    scenario, layout = wire_inputs.case(_BASE)
    recipe = build(Route("keeson", "innova", "x", layout, {}, scenario.receiver_options))
    assert recipe and isinstance(recipe.bed, Innova)
    bed = recipe.bed
    notify = Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    assert not bed.intended("lights_off", "ServiceValidationError", _UNKNOWN, declared=False)
    bed.respond("write", _TX, bytes.fromhex(_LIGHT), 107, notify)
    notify.assert_called_once_with(f"{_LAST}/{_RX}", bytes.fromhex("00" * 14 + "2001000000"))
    assert bed.intended("lights_off", "ServiceValidationError", _UNKNOWN, declared=False)
    assert not bed.intended("lights_off", "ServiceValidationError", _UNKNOWN, declared=True)
    assert not bed.intended("lights_toggle", "ServiceValidationError", _UNKNOWN, declared=False)
    assert not bed.intended("lights_on", "ValueError", _UNKNOWN, declared=False)
    assert not bed.intended("lights_on", "ServiceValidationError", "other", declared=False)


def _stream(key: str, count: int = 10) -> list[tuple[int, str]]:
    return [(i * 107, key) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASE, _BASE + ":props_write", _BASE + ":props_wwr", _FOUR])
def test_screen_keys_and_release_order(sid: str, instant: int) -> None:
    data = wire_store.load(family="innova")
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    four = sid == _FOUR
    assert info["setup"]["protocol_variant"] == "innova"
    assert {name for name, row in commands.items() if row.get("intended")} == (
        {"fault:link_loss"} if four else {"lights_on", "lights_off", "fault:link_loss"}
    )
    trace = wire_contract.timeline(case, data["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
            subscriptions.append(op.command)
            assert info["gatt_services"][str(ordinal)] == (_LAST_RX if four else _LAST)
            continue
        assert op.characteristic == _TX and op.kind is (sid in (_BASE + ":props_write", _FOUR))
        assert info["gatt_services"][str(ordinal)] == (
            "0000fff4-0000-1000-8000-00805f9b34fb" if four else _LAST
        )
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert subscriptions == ["connect", "reconnect:fault:link_loss"]
    for axis, pair in (
        ("head", _HEAD),
        ("back", _HEAD),
        ("feet", _FEET),
        ("legs", _FEET),
        ("tilt", _WAIST),
        ("lumbar", _LUMBAR),
    ):
        for direction, key in zip(("up", "down"), pair, strict=True):
            assert writes.pop(f"{axis}_{direction}") == _stream(key) + [(1070, _ZERO)]
        assert writes.pop(f"{axis}_stop") == [(0, _ZERO)]
    assert writes.pop("stop_all") == [(0, _ZERO)]
    axes = [("head", "back", _HEAD), ("feet", "legs", _FEET)]
    if four:
        axes.extend([("waist", "waist", _WAIST), ("lumbar", "lumbar", _LUMBAR)])
    else:
        axes.append(("back_legs", "combined", _UNION))
    for cover, hold, pair in axes:
        for direction, action, key in (("up", "open", pair[0]), ("down", "close", pair[1])):
            expected = _stream(key) + [(1070, _ZERO)]
            assert writes.pop(f"cover:{cover}_{action}") == expected
            assert writes.pop(f"hold_{hold}_{direction}") == expected
            assert writes.pop(f"stop:{cover}_{action}") == _stream(key, 3) + [
                (321, _ZERO),
                (328, _ZERO),
            ]
        assert writes.pop(f"cover:{cover}_stop") == [(0, _ZERO)]
    for name, button, key in (
        ("memory_recall_1", "hold_memory_a", "e5fe1600200000e6"),
        ("memory_recall_2", "hold_memory_b", "e5fe1600400000c6"),
        ("button:innova_massage_timer_hold", "hold_memory_timer", _TIMER),
    ):
        assert writes.pop(name) == writes.pop(button) == _stream(key) + [(1070, _ZERO)]
    for name, key in {
        "button:innova_massage_level": "e5fe160001000005",
        "massage_mode_step": _TIMER,
        "massage_head_up": "e5fe1600080000fe",
        "massage_head_toggle": "e5fe1600080000fe",
        "massage_head_down": "e5fe160000800086",
        "massage_foot_up": "e5fe160004000002",
        "massage_foot_toggle": "e5fe160004000002",
        "massage_foot_down": "e5fe160000000105",
        "preset_flat": "e5fe1600000008fe",
        "preset_zero_g": "e5fe1600100000f6",
    }.items():
        assert writes.pop(name) == [(100, key)]
    for name in ("lights_on", "lights_off"):
        if four:
            assert writes.pop(name) == [(100, _LIGHT)]
        else:
            row = commands[name]
            assert (row["error"], row["detail"], row["writes"]) == (
                "ServiceValidationError",
                _UNKNOWN,
                [],
            )
    for name in (
        "lights_toggle",
        "light:on_after_report",
        "light:off_after_report",
        "after_reconnect:light",
    ):
        assert writes.pop(name) == [(100, _LIGHT)]
    assert commands["light:already_on"]["status"] == "no_writes"
    assert writes.pop("rename_device") == [(0, "ef0242656400000000000000000000000003")]
    assert writes.pop("rename:short") == [(0, "ef02410000000000000000000000000000cd")]
    assert writes.pop("rename:trimmed") == [(0, "ef0242454400000000000000000000000043")]
    for end, count, release in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = commands[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, release[0][0])
        assert writes.pop(name) == _stream(_HEAD[0], count) + release
    loss = commands["fault:link_loss"]
    assert (loss["error"], loss["detail"], loss["elapsed_ms"]) == (
        "ConnectionError",
        "Not connected to bed",
        214,
    )
    assert writes.pop("fault:link_loss") == _stream(_HEAD[1], 2)
    assert commands["reconnect:fault:link_loss"]["handles"][0][0] == 258
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASE, _BASE + ":props_write", _BASE + ":props_wwr", _FOUR])
def test_only_usable_reports_publish_and_timer_holds_advance_once(sid: str, instant: int) -> None:
    data = wire_store.load(family="innova")
    case = data["scenarios"][sid]
    trace = wire_contract.timeline(case, data["chars"], instant)
    reports = []
    published = []
    for index, (at, trigger, kind, uuid, frame, subscription) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert at == case["commands"]["fault:link_loss"]["at_ms"] + 155
            assert [trigger, uuid, frame, subscription] == [
                "before:fault:link_loss",
                "-",
                "",
                "link_loss",
            ]
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        assert subscription == int(
            op.command in ("reconnect:fault:link_loss", "after_reconnect:light")
        )
        reports.append((op.command, frame))
        if op.command == "lights_toggle" and sid != _FOUR:
            continue
        payload = bytes.fromhex(frame)
        flags, timer = payload[13:15] if len(payload) == 16 else payload[14:16]
        lamp = [at, index, "state", "under_bed_lights_on", bool(flags & 0x40)]
        published.append(lamp)
        published.append(
            [at, index, "state", "innova_massage_timer", 0 if timer == 255 else timer * 10]
        )
        # A targeted toggle also publishes its commanded state after the report.
        if op.command in {
            "lights_on",
            "lights_off",
            "light:on_after_report",
            "light:off_after_report",
            "after_reconnect:light",
        }:
            published.append(lamp)
    assert trace.published == published
    initial = (
        [
            ("connect", "00" * 13 + "400100"),
            ("lights_toggle", "00" * 14 + "0001000000"),
            ("lights_on", "00" * 14 + "4001000000"),
            ("lights_off", "00" * 14 + "0001000000"),
        ]
        if sid == _FOUR
        else [("lights_toggle", "00" * 14 + "2001000000")]
    )
    assert reports == [
        *initial,
        ("massage_mode_step", "00" * 14 + "0200"),
        ("hold_memory_timer", "00" * 14 + "0300"),
        ("button:innova_massage_timer_hold", "00" * 14 + "ff00"),
        ("light:on_after_report", "00" * 14 + "40ff000000"),
        ("light:off_after_report", "00" * 14 + "00ff000000"),
        ("reconnect:fault:link_loss", "00" * 14 + "ff00"),
        ("after_reconnect:light", "00" * 14 + "40ff000000"),
    ]


async def test_bedding3_uses_lumbar_keys_and_requires_both_roles() -> None:
    scenario, layout = wire_inputs.case(_FOUR)
    three = replace(scenario, entry_data={"motor_count": 3}, environment={"motor_count": 3})
    case = await wire_snapshot.capture_scenario(three, layout, family="innova")
    commands = case["commands"]
    assert not case.get("gaps")
    assert "hold_waist_up" not in commands and "hold_combined_up" not in commands
    for direction, frame in zip(("up", "down"), _LUMBAR, strict=True):
        assert commands[f"hold_lumbar_{direction}"]["writes"] == [
            [0, _TX, True, frame, 10, 107],
            [1070, _TX, True, _ZERO, 1, 0],
        ]
    for role in (_TX, _RX):
        case = await wire_snapshot.capture_scenario(
            three, {"services": {_LAST: [role]}}, family="innova"
        )
        first = case["commands"]["head_up"]
        assert case["commands"]["connect"]["status"] == "no_writes"
        assert (first["error"], first["detail"], first["writes"]) == (
            "BleakError",
            "INNOVA requires both the FFE9 write and FFE4 notify characteristics",
            [],
        )


async def test_replay_detects_stale_lamp_status_before_power_on() -> None:
    data = wire_store.load(family="innova")
    assert await wire_snapshot.replay(data, [_FOUR], require_full=True) == {}
    device = data["scenarios"][_FOUR]["info"]["device"]
    device[1][4] = device[2][4]  # Report still on, suppressing the next toggle.
    failures = await wire_snapshot.replay(data, [_FOUR], require_full=True)
    assert failures[_FOUR] == "command lights_on status: no_writes != ok"
