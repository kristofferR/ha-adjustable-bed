"""Emmas Remote: held keys end with two zero keys, Flat goes out twice without one."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.keeson.layout_app import FFE4, FFE9, AppController
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.profiles.keeson import app_profile
from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.emmas_remote import NAME_STATUS, EmmasRemote, build
from tests.keeson_vectors import FROZEN_FRAMES
from tests.test_keeson_layout_app import coordinator, packets, ready

_APP = "emmas_remote"
_WRITE_ONLY = f"{_APP}:write_only"
_ZERO = "e5fe160000000006"
_FLAT = "e5fe1600000008fe"
_HELD = {
    "back_open": "e5fe160100000005",
    "back_close": "e5fe160200000004",
    "legs_open": "e5fe160400000002",
    "legs_close": "e5fe1608000000fe",
}


@pytest.mark.parametrize("sid", [_APP, _WRITE_ONLY])
def test_every_control_sends_its_gesture(sid: str) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    writes: dict[str, list[tuple[int, str]]] = {}
    subscribed = []
    for op in trace.operations:
        if op.kind == "notify":
            subscribed.append(op.characteristic.split("/")[-1])
            continue
        assert op.kind is True and op.characteristic.split("/")[-1] == FFE9
        at = op.at_ms - case["commands"][op.command]["at_ms"]
        writes.setdefault(op.command, []).append((at, op.payload.hex()))
    # The first connection and the one after the lost link.
    assert subscribed == ([FFE4, NAME_STATUS] * 2 if sid == _APP else [])
    for control, frame in _HELD.items():
        sent = writes[f"cover:{control}"]
        assert [value for _at, value in sent] == [frame] * 10 + [_ZERO] * 2
        assert all(later - at >= 100 for (at, _), (later, _) in zip(sent, sent[1:], strict=False))
    assert [value for _at, value in writes["preset_flat"]] == [_FLAT] * 2
    assert writes["preset_flat"][1][0] >= 100
    # Stop presses a key to end a running Flat, then releases it.
    assert [value for _at, value in writes["stop:after_recall"]] == (
        [_FLAT] * 2 + [_HELD["back_open"]] * 2 + [_ZERO] * 2
    )
    # A lost link ends the hold for good: no release, and nothing on the next connection.
    assert {value for _at, value in writes["fault:link_loss"]} == {_HELD["back_close"]}
    assert "connect" not in writes and "reconnect:fault:link_loss" not in writes
    assert {value for sent in writes.values() for _at, value in sent} == FROZEN_FRAMES[_APP]


def test_fake_bed_refuses_the_wrong_gesture() -> None:
    scenario, layout = wire_inputs.case(_APP)
    recipe = build(Route(_APP, None, "any", layout, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, EmmasRemote)
    bed, notify, now = recipe.bed, MagicMock(), 0

    def write(frame: str, after_ms: int = 100) -> None:
        nonlocal now
        now += after_ms
        bed.respond("write", FFE9, bytes.fromhex(frame), now, notify)

    write(_HELD["back_open"])
    write(_ZERO)
    with pytest.raises(ValueError, match="both zero releases"):
        bed.respond("before", "-", b"", now, notify)
    write(_ZERO)
    bed.respond("before", "-", b"", now, notify)
    write(_FLAT)
    with pytest.raises(ValueError, match="no sooner"):
        write(_FLAT, 50)
    write(_FLAT)
    with pytest.raises(ValueError, match="no zero key after Flat"):
        write(_ZERO)
    with pytest.raises(ValueError, match="Unknown"):
        write("e5fe1600100000f6")  # Zero G, which this remote does not show.
    with pytest.raises(ValueError, match="one service"):
        bed.respond_gatt("write", "0000fff0-0000-1000-8000-00805f9b34fb", FFE9, b"", now, notify)


@pytest.mark.parametrize("wait_cut_short", [False, True])
async def test_a_cancelled_hold_still_sends_both_zero_keys(wait_cut_short: bool) -> None:
    ctrl, coord = await ready(_APP)
    del ctrl._wait
    if wait_cut_short:
        coord.cancel_command.set()
    await ctrl._release()
    assert [frame.hex() for frame in packets(coord)] == [_ZERO] * 2


@pytest.mark.parametrize("error", [BleakError("no CCCD"), TimeoutError()])
async def test_keys_work_without_any_reply_channel(error: Exception) -> None:
    coord = coordinator()
    coord.client.start_notify = AsyncMock(side_effect=error)
    ctrl = AppController(coord, app_profile(_APP))
    ctrl._wait = AsyncMock(return_value=False)
    await ctrl.start_notify()
    await ctrl.hold_control("foot_down", 100)
    assert [frame.hex() for frame in packets(coord)] == [_HELD["legs_close"], _ZERO, _ZERO]
    await ctrl.stop_notify()
    coord.client.stop_notify.assert_not_awaited()

    # FFE9 outside FFE5 is not this app's bed.
    coord.client.services[1].uuid = "0000fff0-0000-1000-8000-00805f9b34fb"
    with pytest.raises(ConnectionError):
        await ctrl.start_notify()


# Report vectors N1 to N9, plus the end of the dots' range. The app's own picture of
# the dots names them 10min, 20min and 30min.
@pytest.mark.parametrize(
    ("length", "status", "flag", "busy", "minutes"),
    [
        (16, 1, 0, 0, 10), (16, 3, 0, 0, 30), (16, 255, 0, 0, 0), (16, 2, 0x20, 0, None),
        (16, 2, 0, 1, None), (16, 0, 0, 0, None), (19, 2, 0, 0, 20), (19, 2, 0x20, 0, None),
        (8, 0, 0, 0, None), (20, 2, 0, 0, None), (16, 4, 0, 0, None),
    ],
)
async def test_massage_timer_reads_the_dots(length, status, flag, busy, minutes) -> None:
    ctrl, coord = await ready(_APP)
    data = bytearray(length)
    data[7] = busy
    if length > 15:
        at = 14 if length == 16 else 15
        data[at - 1], data[at] = flag, status
    _channel, notify = coord.client.start_notify.await_args.args
    notify(None, data)
    assert coord.controller_state.get("app_timer_status") == minutes


async def test_only_the_five_buttons_are_offered() -> None:
    ctrl, _coord = await ready(_APP)
    assert [spec.key for spec in ctrl.motor_control_specs] == ["back", "legs"]
    assert not ctrl.controller_button_specs
    assert not ctrl.supports_memory_programming and ctrl.alarm_capability is None
    assert not ctrl.supports_clock_sync and ctrl.supports_device_rename


def test_setup_keeps_it_apart_from_the_emma_mattress_app() -> None:
    names = {option["value"]: option["label"] for option in get_bed_type_options()}
    assert names[_APP].startswith("Emmas Remote app")
    assert names["emma_motion"].startswith("Emma Remote Control app")
