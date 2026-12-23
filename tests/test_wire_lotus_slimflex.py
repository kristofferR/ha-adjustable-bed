"""Lotus Slimflex III: held keys release with a zero frame, taps never send one."""

from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.profiles.keeson import app_profile
from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.lotus_slimflex import LotusSlimflex, build
from tests.keeson_vectors import FROZEN_FRAMES
from tests.test_keeson_layout_app import coordinator, packets, ready

_APP = "lotus_slimflex"
_SPLIT = f"{_APP}:split_wwr"
_ZERO = "e5fe160000000006"
_HELD = {
    "head_up": "e5fe160100000005",
    "head_down": "e5fe160200000004",
    "foot_up": "e5fe160400000002",
    "foot_down": "e5fe1608000000fe",
    "position_i": "e5fe160080000086",
    "position_ii": "e5fe1600200000e6",
    "position_iii": "e5fe1600400000c6",
    "memory": "e5fe160000010005",
}
_TAPS = {
    "flat": "e5fe1600000008fe",
    "zero_g": "e5fe1600100000f6",
    "ubb": "e5fe160000020004",
    "massage_head": "e5fe1600080000fe",
    "massage_foot": "e5fe160004000002",
    "massage_all": "e5fe160001000005",
    "massage_timer": "e5fe160002000004",
}


@pytest.mark.parametrize("sid", [_APP, _SPLIT])
def test_every_button_sends_its_gesture(sid: str) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    writes: dict[str, list[str]] = {}
    for op in trace.operations:
        if op.kind != "notify":
            assert op.kind is (sid == _APP)  # The receiver's own write type.
            writes.setdefault(op.command, []).append(op.payload.hex())
    for key, frame in _HELD.items():
        assert writes[f"hold_{key}"] == [frame] * 10 + [_ZERO]
        if key in ("head_up", "head_down", "foot_up", "foot_down"):
            axis, direction = key.split("_")
            cover = "back" if axis == "head" else "legs"
            command = f"cover:{cover}_{'open' if direction == 'up' else 'close'}"
        else:
            command = f"button:{key}"
        assert writes[command] == [frame] * 10 + [_ZERO]
    for key, frame in _TAPS.items():
        assert writes["preset_flat" if key == "flat" else f"button:{key}"] == [frame]
    assert writes["rename:limit"] == ["ef024142434445464748494a4b4c4d4e0025"]
    # The lost link gets no release, and the next connection starts without a write.
    assert set(writes["fault:link_loss"]) == {_HELD["head_down"]}
    assert "connect" not in writes and "reconnect:fault:link_loss" not in writes
    assert {frame for sent in writes.values() for frame in sent} <= FROZEN_FRAMES[_APP]


def test_fake_bed_refuses_the_wrong_gesture() -> None:
    scenario, layout = wire_inputs.case(_SPLIT)
    recipe = build(Route(_APP, None, "any", layout, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, LotusSlimflex)
    bed, notify = recipe.bed, Mock()
    tx = "0000ffe9-0000-1000-8000-00805f9b34fb"

    def write(frame: str) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), 0, notify)

    write(_TAPS["zero_g"])
    with pytest.raises(ValueError, match="tap has no zero"):
        write(_ZERO)
    bed.respond("before", "-", b"", 0, notify)
    write(_HELD["memory"])
    with pytest.raises(ValueError, match="without its zero release"):
        bed.respond("before", "-", b"", 0, notify)
    write(_ZERO)
    with pytest.raises(ValueError, match="Unknown"):
        write("e5fe1600100008ee")  # A sister app's Reset key.


async def test_buttons_carry_the_names_on_the_remote_and_offer_no_save() -> None:
    ctrl, _ = await ready(_APP)
    names = {
        spec.key: (spec.translation_placeholders or {}).get("action", spec.translation_key)
        for spec in ctrl.controller_button_specs
    }
    assert names == {
        "zero_g": "preset_zero_g",
        "position_i": "Position I",
        "position_ii": "Position II",
        "position_iii": "Position III",
        "memory": "Memory",
        "ubb": "Under-bed light",
        "massage_head": "massage_head_up",
        "massage_foot": "massage_foot_up",
        "massage_all": "Massage all",
        "massage_timer": "massage_timer_step",
    }
    assert all(spec.entity_registry_enabled_default for spec in ctrl.controller_button_specs)
    assert not ctrl.supports_memory_programming
    with pytest.raises(NotImplementedError):
        await ctrl.program_memory(1)


@pytest.mark.parametrize("error", [BleakError("no CCCD"), TimeoutError()])
async def test_keys_work_when_the_receiver_refuses_notifications(error: Exception) -> None:
    from custom_components.adjustable_bed.beds.keeson.layout_app import AppController

    coord = coordinator()
    coord.client.start_notify = AsyncMock(side_effect=error)
    ctrl = AppController(coord, app_profile(_APP))
    ctrl._wait = AsyncMock(return_value=False)
    await ctrl.start_notify()
    await ctrl.hold_control("head_up", 100)
    assert [frame.hex() for frame in packets(coord)] == [_HELD["head_up"], _ZERO]
    await ctrl.stop_notify()
    coord.client.stop_notify.assert_not_awaited()

    # A link that dropped meanwhile is a failed connection, as is a sister app's refusal.
    coord.client.is_connected = False
    with pytest.raises(ConnectionError):
        await ctrl.start_notify()
    coord.client.is_connected = True
    with pytest.raises(type(error)):
        await AppController(coord, app_profile("ergo_slim")).start_notify()


@pytest.mark.parametrize(
    ("length", "flags", "status", "minutes"),
    [
        (16, 0, 0xFF, 0), (16, 0, 1, 10), (16, 0, 2, 20), (16, 0, 3, 30),
        (16, 0, 0, None), (16, 0x20, 1, None), (15, 0, 1, None),
        *((n, 0, 1, None) for n in (17, 19, 20, 23)),
    ],
)
async def test_massage_timer_reads_only_the_apps_report(length, flags, status, minutes) -> None:
    ctrl, coord = await ready(_APP)
    data = bytearray(length)
    data[13], data[14] = flags, status
    if length > 15:
        data[15] = status
    ctrl._parse_notification(bytes(data))
    assert coord.controller_state.get("app_timer_status") == minutes
