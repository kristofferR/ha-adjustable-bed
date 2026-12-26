"""Posh+ Lavish setup, GATT session, and delayed release."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakDBusError, BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_mh import protocol
from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    WAIST_ALARM_KEYS,
    WAIST_MODE_KEY,
    _waist_setting_key,
    resolve_model,
)
from custom_components.adjustable_bed.beds.richmat_mh.posh_lavish import PoshLavishController
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.const import (
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_RICHMAT,
    CONF_PROTOCOL_VARIANT,
)
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles.richmat_mh_apps import variants
from tests.test_posh_lavish_vectors import FROZEN
from tests.test_richmat_mh import _char, _service, frames
from tests.test_richmat_mh import sleeps as sleeps

APP = "posh_lavish"
N1, W1, *_ = protocol.GATT_MAPS


def make(model="a7rm", *, services=None):
    coordinator = MagicMock(position_started_at=None)
    coordinator.entry = SimpleNamespace(data={CONF_PROTOCOL_VARIANT: f"model_{model}"})
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 2
    coordinator.motor_pulse_delay_ms = 100
    coordinator.client = MagicMock(is_connected=True)
    coordinator.client.services = services or [
        _service(N1[0], _char(N1[1], "write", "write-without-response"), _char(N1[2], "notify")),
    ]
    coordinator.client.write_gatt_char = AsyncMock()
    coordinator.client.start_notify = AsyncMock()
    return PoshLavishController(coordinator, app=APP, protocol_variant=f"model_{model}")


def test_only_the_signed_wizard_models_and_proven_split_profile_are_offered():
    options = variants(APP)
    frozen_models = FROZEN["catalog"]
    assert set(options) == {f"model_{key}" for key in (*frozen_models, "a7rm_split")}
    assert options["model_ufrm"] == "BT3000"
    assert options["model_ufrm_fh"] == "BT3000FH"
    assert resolve_model(APP, "auto", "A7RM1234") == (None, "choose_model")
    assert resolve_model(APP, "model_t3rm", "A7RM1234") == ("t3rm", None)
    assert resolve_model(APP, "model_3i", "A7RM1234") == (None, "unknown_model")
    for model, expected in frozen_models.items():
        assert [protocol.control_frame(c.code).hex(" ") for c in catalog(APP)[model].controls] == [
            literal for _, literal in expected
        ]


def test_shared_receiver_name_is_an_app_hint():
    info = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        device=SimpleNamespace(name=None),
        service_uuids=[N1[0]], manufacturer_data={}, service_data={},
    )
    info.name = "A7rM1234"
    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_RICHMAT
    assert BED_TYPE_POSH_LAVISH in (result.ambiguous_types or ())
    info.name = "HJ_Bed"
    assert BED_TYPE_POSH_LAVISH not in (detect_bed_type_detailed(info).ambiguous_types or ())


@pytest.mark.parametrize("version", ("0000", "0001"))
async def test_posh_uses_the_corrected_ordered_startup(sleeps, version):
    bed = make()
    await bed.async_discover_capabilities()

    async def reply(_char, data, **kwargs):
        assert kwargs["response"] is False
        if data == protocol.TX_VERSION and version == "0001":
            sender, receive = bed.client.start_notify.call_args.args
            receive(sender, bytearray.fromhex("6e900001ff"))

    bed.client.write_gatt_char.side_effect = reply
    await bed.start_notify()
    common = ["6e9a000008", "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
              "5e1a000179", "5e1b00017a", "6e2100008f"]
    tail = (
        ["6e9a100018", "6e9a300139", "6e9a30023a", "6e9a30033b", "6e9a30043c",
         "6e9aa000a8", "6e9ab000b8"]
        if version == "0001" else ["6e9ac000c8"]
    )
    assert frames(bed) == common + tail
    assert sleeps.count(0.3) >= len(common + tail)
    assert bed.version == version


async def test_known_services_precede_fallback_and_characteristic_sets_write_mode():
    fallback = _service("12345678-0000-1000-8000-00805f9b34fb", _char("f", "write"))
    earlier = _service(W1[0], _char(W1[1], "write-without-response"), _char(W1[2], "notify"))
    selected = _service(N1[0], _char(N1[1], "write"), _char(N1[2], "indicate"))
    bed = make(services=[fallback, earlier, selected])
    await bed.async_discover_capabilities()
    await bed.write_command(protocol.TX_VERSION)
    call = bed.client.write_gatt_char.call_args
    assert call.args[0] is selected.characteristics[0]
    assert call.kwargs["response"] is True


async def test_fallback_uses_last_write_and_subscribes_every_notify_match(sleeps):
    fallback = _service(
        "12345678-0000-1000-8000-00805f9b34fb",
        _char("notify-first", "notify"), _char("write-first", "write"),
        _char("write-last", "write-without-response", "notify"), _char("notify-last", "indicate"),
    )
    bed = make(services=[_service("00001800-0000-1000-8000-00805f9b34fb"), fallback])
    await bed.async_discover_capabilities()
    await bed.start_notify()
    assert [call.args[0].uuid for call in bed.client.start_notify.call_args_list] == [
        "notify-first", "notify-last",
    ]
    assert all(
        call.args[0].uuid == "write-last" and call.kwargs["response"] is False
        for call in bed.client.write_gatt_char.call_args_list
    )


@pytest.mark.parametrize("later_match_succeeds", (True, False))
async def test_fallback_attempts_later_matches_after_subscription_failure(sleeps, later_match_succeeds):
    fallback = _service(
        "12345678-0000-1000-8000-00805f9b34fb",
        _char("write", "write"), _char("first", "notify"), _char("second", "indicate"),
    )
    bed = make(services=[fallback])
    await bed.async_discover_capabilities()
    bed.client.start_notify.side_effect = [
        BleakError("could not subscribe"), None if later_match_succeeds else BleakError("no subscription"),
    ]
    if later_match_succeeds:
        await bed.start_notify()
        assert frames(bed)[0] == "6e9a000008"
        bed.client.stop_notify = AsyncMock()
        await bed.stop_notify()
        bed.client.stop_notify.assert_awaited_once_with(fallback.characteristics[2])
    else:
        with pytest.raises(BleakError, match="no subscription"):
            await bed.start_notify()
        bed.client.write_gatt_char.assert_not_awaited()
        bed.client.stop_notify = AsyncMock()
        await bed.stop_notify()
        bed.client.stop_notify.assert_not_awaited()
    assert bed.client.start_notify.await_count == 2


async def test_retained_link_retries_all_discovered_subscriptions(sleeps):
    fallback = _service(
        "12345678-0000-1000-8000-00805f9b34fb",
        _char("write", "write"), _char("first", "notify"), _char("second", "indicate"),
    )
    bed = make(services=[fallback])
    await bed.async_discover_capabilities()
    bed.client.start_notify.side_effect = [
        None, BleakError("second unavailable"), BleakError("first unavailable"), None,
    ]
    bed.client.stop_notify = AsyncMock()
    await bed.start_notify()
    await bed.stop_notify()
    await bed.start_notify()
    await bed.stop_notify()
    first, second = fallback.characteristics[1:]
    assert [call.args[0] for call in bed.client.start_notify.await_args_list] == [
        first, second, first, second,
    ]
    assert [call.args[0] for call in bed.client.stop_notify.await_args_list] == [first, second]


@pytest.mark.parametrize("backend_stopped", (False, True))
async def test_retained_link_finishes_interrupted_unsubscribe_before_restart(sleeps, backend_stopped):
    fallback = _service(
        "12345678-0000-1000-8000-00805f9b34fb",
        _char("write", "write"), _char("first", "notify"), _char("second", "indicate"),
    )
    bed = make(services=[fallback])
    await bed.async_discover_capabilities()
    subscribed = {}
    interrupt = True

    async def subscribe(char, receive):
        if char.uuid in subscribed:
            raise BleakError("already subscribed")
        subscribed[char.uuid] = receive

    async def unsubscribe(char):
        nonlocal interrupt
        if interrupt:
            interrupt = False
            if backend_stopped:
                del subscribed[char.uuid]
            raise asyncio.CancelledError
        if char.uuid not in subscribed:
            raise BleakDBusError("org.bluez.Error.Failed", ["No notify session started"])
        del subscribed[char.uuid]

    bed.client.start_notify.side_effect = subscribe
    bed.client.stop_notify = AsyncMock(side_effect=unsubscribe)
    await bed.start_notify()
    original = dict(subscribed)
    with pytest.raises(asyncio.CancelledError):
        await bed.stop_notify()
    assert bed.client.stop_notify.await_count == 1

    received = MagicMock()
    bed.set_raw_notify_callback(received)
    await bed.start_notify()
    assert set(subscribed) == {"first", "second"}
    for characteristic in fallback.characteristics[1:]:
        data = bytearray.fromhex(protocol.RX_ALARM)
        original[characteristic.uuid](characteristic, data)
        subscribed[characteristic.uuid](characteristic, data)
    assert [call.args[0] for call in received.call_args_list] == ["first", "second"]
    await bed.stop_notify()
    assert not subscribed


async def test_fallback_cannot_send_through_a_retained_writer_from_a_different_service():
    fallback = _service("12345678-0000-1000-8000-00805f9b34fb", _char("notify", "notify"))
    named = _service(N1[0], _char(N1[1], "write"), _char(N1[2], "read"))
    bed = make(services=[fallback, named])
    with pytest.raises(ValueError, match="no matching write characteristic"):
        await bed.async_discover_capabilities()
    bed.client.write_gatt_char.assert_not_awaited()


async def test_bt2000_hold_captures_mode_through_end(sleeps):
    bed = make("a7rm_split")
    await bed.async_discover_capabilities()
    bed.set_transmit_mode("1")

    async def move(_char, data, **_kwargs):
        if data[3] == 0x24:
            bed.set_transmit_mode("2")
            bed._coordinator.cancel_command.set()

    bed.client.write_gatt_char.side_effect = move
    await bed.hold_control("mh_24", 500)
    assert frames(bed) == ["6e01012494", "6e01016ede"]
    assert sleeps == [0.12]


async def test_bt2000_has_no_mode_changes_and_save_needs_confirmation(sleeps):
    bed = make()
    await bed.async_discover_capabilities()
    with pytest.raises(ServiceValidationError):
        bed.set_transmit_mode("1")
    with pytest.raises(ServiceValidationError):
        bed.validate_control(0x2B)
    with pytest.raises(ServiceValidationError):
        await bed.program_memory(1)
    assert frames(bed) == []
    await bed.preset_memory(1)
    await bed.program_memory_confirmed(1)
    assert frames(bed) == ["6e01002e9d", "6e01006edd", "6e01002b9a", "6e01006edd"]
    assert sleeps == [0.12, 0.12]


@pytest.mark.parametrize("fresh_session", (False, True))
async def test_waist_controls_use_commanded_state_and_require_receiver_init(sleeps, fresh_session):
    bed = make("ufrm")
    await bed.async_discover_capabilities()
    assert bed.alarm_capability is None

    async def reply(_char, data, **_kwargs):
        if data == protocol.TX_WAIST_MATTRESS:
            sender, receive = bed.client.start_notify.call_args.args
            receive(sender, bytearray(richmat.frame(0x5E, 0x1B, 0, 1, *bytes(26))))
        if data == protocol.TX_ALARM:
            sender, receive = bed.client.start_notify.call_args.args
            receive(sender, bytearray.fromhex("6e09010078"))

    bed.client.write_gatt_char.side_effect = reply
    await bed.start_notify()
    capability = bed.alarm_capability
    assert capability is not None and not capability.mattress_sides
    assert {"memory_1", "lounge", "zero_g"} <= set(capability.wake_actions)
    assert any(s.key == "posh_lavish_cancel_waist_alarm_left" for s in bed.controller_button_specs)
    assert not {s.key for s in bed.controller_state_sensor_specs}.intersection(WAIST_ALARM_KEYS.values())
    selects = bed.controller_select_specs
    assert len(selects) == 10
    assert all(s.available_fn is not None and s.available_fn(bed) for s in selects)
    updates = bed._coordinator.handle_controller_state_updates
    assert all(update.value is None for update in updates.call_args.args)
    await bed.set_waist_mode("left_relax")
    updates.assert_called_with(WAIST_MODE_KEY("left_relax"))
    pressure = _waist_setting_key("left", "pressure")
    await bed.set_waist_setting("left", "pressure", "level_2")
    assert frames(bed)[-1] == "5e03050268"
    updates.assert_called_with(pressure("level_2"))

    sender, receive = bed.client.start_notify.call_args.args
    state_updates = updates.call_count
    receive(sender, bytearray.fromhex("5e03050369"))
    assert updates.call_count == state_updates
    await bed.cancel_waist_alarm("left")
    assert frames(bed)[-1] == "5e030b107c"

    if fresh_session:
        bed.client.stop_notify = AsyncMock()
        await bed.stop_notify()
        bed.client.write_gatt_char.side_effect = None
        await bed.start_notify()
    else:
        receive(sender, bytearray(richmat.frame(0x5E, 0x1B, 0, 0, *bytes(26))))
    assert not bed.controller_select_specs
    assert all(s.available_fn is not None and not s.available_fn(bed) for s in selects)
    assert not any(s.key.startswith("posh_lavish_cancel_waist_alarm") for s in bed.controller_button_specs)
    assert not bed.controller_button_available("posh_lavish_cancel_waist_alarm_left")
    assert {update.key: update.value for update in updates.call_args.args} == {
        spec.state_key: None for spec in selects
    }
    write_count = bed.client.write_gatt_char.await_count
    with pytest.raises(ValueError, match="Unsupported waist mattress mode"):
        await bed.set_waist_mode("left_relax")
    with pytest.raises(ServiceValidationError):
        await bed.cancel_waist_alarm("left")
    assert bed.client.write_gatt_char.await_count == write_count


@pytest.mark.parametrize("model", ("ufrm", "ufrm_fh"))
async def test_late_legacy_alarm_reply_enables_countdown_alarm(sleeps, model):
    bed = make(model)
    await bed.async_discover_capabilities()
    await bed.start_notify()
    assert bed.alarm_capability is None

    sender, receive = bed.client.start_notify.call_args.args
    receive(sender, bytearray.fromhex(protocol.RX_ALARM))
    assert bed.alarm_capability is not None
    assert bed.capability_snapshot()["dev"]["alarm"]
