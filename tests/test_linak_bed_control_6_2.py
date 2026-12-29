"""Bed Control 6.2 setup, negotiated controls, and original-link release."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from bleak import BleakClient
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_ensure_paired_device_registry, const, services
from custom_components.adjustable_bed.beds.linak.bed_control import BedControlController
from custom_components.adjustable_bed.beds.linak.controller import _AxisKeys
from custom_components.adjustable_bed.beds.linak.protocol import (
    build_automatic_drive,
    build_timer_recurrence,
    decode_reference,
)
from custom_components.adjustable_bed.codec import linak
from custom_components.adjustable_bed.codec.linak import (
    BedControlProduct,
    bed_control_manufacturer_product,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import ChildEntryView
from custom_components.adjustable_bed.detection import bed_type_choice
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.pairing import (
    PAIR_LAYOUT_CAPABILITY_KEY,
    effective_child_data,
)
from custom_components.adjustable_bed.pairing_candidates import (
    CONF_PAIR_SELECTION,
    active_pairing_candidates,
    encode_pair_selection,
    ordered_pair_options,
)
from custom_components.adjustable_bed.previous_setup import async_remember_previous_setup
from custom_components.adjustable_bed.profiles.linak import BED_CONTROL_DETECT_MASK_UUID
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_carpe_diem import REFERENCE_UUIDS, frames, shutdown
from tests.test_carpe_diem import runtime as carpe_runtime
from tests.test_linak_older_apps import Bed

VARIANT = const.LINAK_VARIANT_BED_CONTROL_6_2
LA10 = bytes.fromhex("00 00 05 00 90 20 04 01 03 10 90 08")
VECTORS = json.loads((Path(__file__).parent / "fixtures/linak-bed-control-6-2-vectors.json").read_text())


@pytest.mark.parametrize("vector", VECTORS, ids=lambda row: row["id"])
def test_frozen_codec_vectors(vector) -> None:
    args = vector["inputs"]
    match vector["operation"]:
        case "lin":
            result = linak.control_frame(*args)
        case "impulse_drive":
            result = build_automatic_drive(*args)
        case "timer_event":
            result = linak.timer_event_frame(args[0], tuple(map(tuple, args[1])))
        case "recurrence":
            result = build_timer_recurrence(args[1], args[0])
        case "timer_access":
            assert args[1] == 1
            result = linak.timer_channel_frame(clear=args[0])
        case "reference":
            reference = decode_reference(bytes.fromhex(args[0]), carpe_diem=True)
            assert [reference.extension, reference.status_flags, reference.speed] == vector["expected"]
            return
        case _:
            pytest.fail(vector["id"])
    assert result == bytes.fromhex(vector["expected"])


def gatt(client, mask, detect, *, alarm=False):
    services = {
        uuid: SimpleNamespace(uuid=uuid, characteristics=[])
        for uuid, present in (
            (const.LINAK_POSITION_SERVICE_UUID, mask is not None),
            (const.LINAK_TIMER_SERVICE_UUID, alarm),
        )
        if present
    }
    client.services.get_service = MagicMock(side_effect=services.get)
    client.services.__iter__ = lambda _: iter(services.values())
    client.read_gatt_char = AsyncMock(side_effect={
        const.LINAK_POSITION_MASK_UUID: mask,
        BED_CONTROL_DETECT_MASK_UUID: detect,
        const.LINAK_DEVICE_NAME_UUID: b"Bed"
    }.get)


@pytest.mark.parametrize(
    ("payload", "product"),
    [
        ("", BedControlProduct.GENERIC),
        ("ff ff", BedControlProduct.GENERIC),
        ("00 00 05 00 90 28 04 00", BedControlProduct.LA10),
        (LA10.hex(), BedControlProduct.LA10),
        ("00 00 05 00 90 20 04 02", BedControlProduct.FILTERED),
        ("00 00 05 00 90 28 02 00", BedControlProduct.GENERIC),
        ("00 00 05 00 90 28 02 06", BedControlProduct.FILTERED),
    ],
)
def test_advertisement_classes(payload, product) -> None:
    assert bed_control_manufacturer_product(bytes.fromhex(payload)) is product


@pytest.mark.parametrize(
    ("mask", "detect", "alarm", "model", "axes", "cleanup"),
    [
        (None, None, False, "standard", ("back", "legs"), "ff00"),
        (b"\x00", b"\x00", True, "td3", ("back", "legs"), "fe00"),
        (b"\x80", b"\x40", False, "advanced", ("back", "legs"), "ff00"),
        (b"\x00", b"\x38", True, "advanced_with_alarm", ("head", "feet", "base"), "fe00"),
        (b"\x01", b"\x02", False, "advanced", (), "ff00"),
    ],
)
async def test_setup_exposes_only_negotiated_controls(
    hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    mask, detect, alarm, model, axes, cleanup,
):
    hass.config_entries.async_update_entry(
        mock_config_entry, data={
            **mock_config_entry.data, "protocol_variant": VARIANT,
            "motor_count": 2, "motor_pulse_count": 1, "has_massage": True,
        },
    )
    gatt(mock_bleak_client, mask, detect, alarm=alarm)
    with patch("homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
               new_callable=PropertyMock, return_value=True):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    bed = Bed(hass, mock_config_entry, mock_bleak_client)
    controller = bed.runtime.controller
    assert isinstance(controller, BedControlController)
    assert controller._capabilities.model_variant == model
    observed = controller._capabilities.position_axes
    assert (controller.alarm_capability is not None) == (model == "advanced_with_alarm")
    mask_reads = [call.args[0] for call in mock_bleak_client.read_gatt_char.await_args_list]
    if mask is not None:
        assert mask_reads.index(BED_CONTROL_DETECT_MASK_UUID) == mask_reads.index(const.LINAK_POSITION_MASK_UUID) + 1
    else:
        assert const.LINAK_POSITION_MASK_UUID not in mask_reads
    notifications = [call.args[0] for call in mock_bleak_client.start_notify.await_args_list]
    expected = [const.LINAK_CONFIG_CHAR_UUID]
    if model == "advanced_with_alarm":
        expected.insert(0, const.LINAK_TIMER_CHAR_UUID)
    if model.startswith("advanced"):
        expected.extend(REFERENCE_UUIDS)
    assert notifications == expected
    for axis in ("back", "legs", "head", "feet", "base"):
        key = "bed_height" if axis == "base" else axis
        assert bool(bed.entity("cover", key)) == (axis in axes)
        assert bool(bed.entity("sensor", f"linak_{axis}_reported_speed")) == (axis in observed)
    assert bool(bed.entity("button", "preset_memory_1")) == (model != "standard")
    assert bed.entity("button", "light_toggle") or controller.supports_lights
    assert not controller.supports_discrete_light_control
    assert not controller.supports_factory_reset
    with virtual_clock():
        assert await bed.press("linak_home") == ["0000", cleanup]
        assert await bed.press("preset_both_up") == ["3700" if model == "td3" else "0100", cleanup]
    if observed:
        axis = observed[0]
        uuid = REFERENCE_UUIDS[("back", "legs", "head", "feet", "base").index(axis)]
        bed.notify(uuid, "ff ff f3 ff")
        assert bed.runtime.controller_state.get(_AxisKeys.of(axis).extension) == 655.35
        assert bed.runtime.controller_state.get(_AxisKeys.of(axis).reported_speed) == 0.09765625


async def receiver(
    hass, *, suffix="40", mask=b"\xc0", detect=b"\x00", alarm=False, la10=False, support=None, variant=VARIANT,
):
    c = carpe_runtime(hass, address=f"AA:BB:CC:DD:EE:{suffix}")
    hass.config_entries.async_update_entry(c.entry, data={
        **c.entry.data, "protocol_variant": variant, "linak_support_entry": support or "none",
        "motor_pulse_count": 2,
    })
    gatt(c.client, mask, detect, alarm=alarm)
    c._controller = await create_controller(
        coordinator=c, bed_type="linak", protocol_variant=variant, client=c.client,
        manufacturer_data={164: LA10} if la10 else None,
    )
    await c.controller.async_discover_capabilities()
    await c.controller.start_notify()
    c.cache_capability_controller()
    c.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[c.entry.entry_id] = c
    return c


@pytest.mark.parametrize(("mask", "detect"), [(b"", b"\x00"), (b"\x00", b""), (b"\x00", None)])
async def test_failed_first_byte_never_resolves_td3(hass, mask, detect) -> None:
    c = await receiver(hass)
    gatt(c.client, mask, detect)
    c.client.read_gatt_char.reset_mock()
    with raises_key("linak_capability_read_failed"):
        await c.controller.async_discover_capabilities()
    reads = [call.args[0] for call in c.client.read_gatt_char.await_args_list]
    assert reads == [const.LINAK_POSITION_MASK_UUID, *([BED_CONTROL_DETECT_MASK_UUID] if mask else [])]
    assert not c.controller.controller_entity_discovery_complete
    await shutdown(c)


@pytest.mark.parametrize(("up", "stages"), [(True, ("3700", "2900")), (False, ("2000", "3400"))])
async def test_la10_stages_wait_for_feedback_and_finish_with_stop(hass, up, stages) -> None:
    c = await receiver(hass, mask=b"\xf8", alarm=True, la10=True)
    ctrl = c.controller
    timing = []

    async def write(_uuid, packet, **_kwargs):
        stage = packet.hex()
        timing.append(stage)
        if stage not in stages:
            return
        axes = ("back", "legs") if stage in {"3700", "3400"} else ("head", "feet")
        for axis in axes:
            ctrl._receive_reference(axis, bytes.fromhex("00 00 10 00") if timing.count(stage) == 1 else bytes(4))

    c.client.write_gatt_char.side_effect = write
    with virtual_clock():
        await ctrl.hold_control("all_up" if up else "flat", 4000)
    assert timing == [stages[0]] * 2 + [stages[1]] * 2 + ["ff00"]
    await shutdown(c)


async def test_td3_support_has_its_own_bytes_and_home_and_favorites_use_both(hass) -> None:
    support = await receiver(hass, suffix="41", mask=b"\x40")
    main = await receiver(hass, mask=b"\x00", support=support.entry.entry_id)
    for control, first, second in (("all_up", "3700", "0900"), ("flat", "3400", "0800"), ("home", "0000", "0000")):
        with virtual_clock():
            await main.async_execute_controller_command(lambda ctrl, key=control: ctrl.hold_control(key, 170))
        assert [key for key, _ in groupby(frames(main.client))] == [first, "fe00"]
        assert [key for key, _ in groupby(frames(support.client))] == [second, "fe00"]
        main.client.write_gatt_char.reset_mock()
        support.client.write_gatt_char.reset_mock()
    with virtual_clock():
        await main.async_execute_controller_command(lambda ctrl: ctrl.recall_memory(4, hold_ms=160))
    assert set(frames(main.client)) == set(frames(support.client)) == {"4400"}
    main.client.write_gatt_char.reset_mock()
    support.client.write_gatt_char.reset_mock()
    await main.async_execute_controller_command(lambda ctrl: ctrl.program_memory(4))
    assert frames(main.client) == frames(support.client) == ["4500"]
    await shutdown(main)
    await shutdown(support)


@pytest.mark.timeout(15)
async def test_td3_primary_routes_high_on_secondary_main_and_support_and_releases_all(hass) -> None:
    p_support = await receiver(hass, suffix="43", mask=b"\xc0")
    primary = await receiver(hass, mask=b"\x00", support=p_support.entry.entry_id)
    support = await receiver(hass, suffix="41", mask=b"\x40")
    secondary = await receiver(hass, suffix="42", mask=b"\x80", la10=True, support=support.entry.entry_id)
    entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "bed-control-6-2"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    for child in (primary, secondary):
        child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
    pair = PairedBedCoordinator(hass, entry, {"left": primary, "right": secondary}, connection_mode="concurrent")
    hass.data[const.DOMAIN][entry.entry_id] = pair
    sent = []
    for role, child in (
        ("primary", primary), ("primary support", p_support),
        ("secondary", secondary), ("support", support),
    ):
        async def record(_uuid, packet, who=role, **_kwargs):
            sent.append((who, packet.hex()))
        child.client.write_gatt_char.side_effect = record
    with virtual_clock():
        await pair.async_execute_controller_command(
            lambda controller: controller.hold_control("all_up", 175), side="right", cancel_running=True,
        )
    assert sent == [
        ("secondary", "0b00"), ("support", "0900"),
        ("secondary", "0b00"), ("support", "0900"),
        ("primary", "fe00"), ("primary support", "fe00"),
        ("secondary", "fe00"), ("support", "fe00"),
    ]
    sent.clear()
    _async_ensure_paired_device_registry(hass, entry, pair)
    device = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, "bed-control-6-2"), entry.entry_id)
    assert device is not None
    await services.async_register_services(hass)
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "linak_move_sections", {
            "device_id": [device.id], "sections": ["back", "legs"], "direction": "down", "duration_ms": 175,
        }, blocking=True)
    assert sent == [
        ("primary", "3400"), ("primary support", "3400"), ("secondary", "0a00"), ("support", "0800"),
    ] * 2 + [
        ("primary", "fe00"), ("primary support", "fe00"), ("secondary", "fe00"), ("support", "fe00"),
    ]
    sent.clear()
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "timed_move", {
            "device_id": [device.id], "side": "right", "motor": "back",
            "direction": "up", "duration_ms": 175,
        }, blocking=True)
    assert sent == [
        ("secondary", "0b00"), ("secondary", "0b00"),
        ("primary", "fe00"), ("primary support", "fe00"),
        ("secondary", "fe00"), ("support", "fe00"),
    ]
    primary.client.is_connected = secondary.client.is_connected = False
    await pair.async_shutdown()
    await shutdown(p_support)
    await shutdown(support)


@pytest.mark.timeout(15)
async def test_secondary_la10_completion_sends_stop_on_an_alarm_primary(hass) -> None:
    primary = await receiver(hass, alarm=True)
    secondary = await receiver(hass, suffix="42", mask=b"\x80", la10=True)
    entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "linak-completion"})
    entry.add_to_hass(hass)
    for child in (primary, secondary):
        child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
    pair = PairedBedCoordinator(
        hass, entry, {"left": primary, "right": secondary}, connection_mode="concurrent",
    )
    hass.data[const.DOMAIN][entry.entry_id] = pair
    sent = []

    async def observe(_uuid, packet, **_kwargs):
        sent.append(("secondary", packet.hex()))
        if packet == b"\x0b\x00":
            moving = sent.count(("secondary", "0b00")) == 1
            secondary.controller._receive_reference("back", bytes.fromhex("00 00 10 00") if moving else bytes(4))

    async def record(_uuid, packet, **_kwargs):
        sent.append(("primary", packet.hex()))

    primary.client.write_gatt_char.side_effect = record
    secondary.client.write_gatt_char.side_effect = observe
    with virtual_clock():
        await pair.async_execute_controller_command(
            lambda controller: controller.hold_control("all_up", 2000), side="right",
        )
    assert sent == [("secondary", "0b00")] * 2 + [("primary", "ff00"), ("secondary", "ff00")]
    primary.client.is_connected = secondary.client.is_connected = False
    await pair.async_shutdown()


@pytest.mark.parametrize("replace_link", [False, True])
async def test_cancelled_command_releases_only_the_admitted_client(hass, replace_link) -> None:
    c = await receiver(hass, alarm=True)
    original = c.client
    entered, finish = asyncio.Event(), asyncio.Event()

    async def write(_uuid, packet, **_kwargs):
        if packet == b"\x0b\x00":
            entered.set()
            await finish.wait()

    original.write_gatt_char.side_effect = write
    task = asyncio.create_task(c.controller.move_back_up())
    await entered.wait()
    task.cancel()
    if replace_link:
        c._client = MagicMock(is_connected=True, write_gatt_char=AsyncMock(), disconnect=AsyncMock())
        original.is_connected = False
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert frames(original) == (["0b00"] if replace_link else ["0b00", "fe00"])
    if replace_link:
        assert frames(c.client) == []
    await shutdown(c)


async def test_reconnect_ignores_old_samples_and_uses_the_new_mask(hass) -> None:
    c = await receiver(hass, mask=b"\x80")
    client = c.client
    first = next(call.args[1] for call in client.start_notify.await_args_list if call.args[0] == const.LINAK_POSITION_BACK_UUID)
    c._controller = await create_controller(
        coordinator=c, bed_type="linak", protocol_variant=VARIANT, client=client,
    )
    gatt(client, b"\x00", b"\x40")
    await c.controller.async_discover_capabilities()
    await c.controller.start_notify()
    first(0, bytearray.fromhex("ff ff 00 00"))
    assert c.controller_state.get(_AxisKeys.of("back").extension) == 0
    assert c.controller.simultaneous_movement_axes == ("legs",)
    with virtual_clock():
        await c.controller.move_legs_down()
    assert set(frames(client)) == {"0800", "ff00"}
    await shutdown(c)


@pytest.mark.parametrize(("weekdays", "recurrence"), [([], "100000"), (list(services.ALARM_WEEKDAYS), "10a0fd")])
@pytest.mark.parametrize("massage", [False, True])
async def test_shared_alarm_once_or_daily(hass, weekdays, recurrence, massage) -> None:
    c = await receiver(hass, alarm=True)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=c.entry.entry_id, identifiers={(const.DOMAIN, c.address)},
    )
    assert loaded_runtime(hass, c.entry.entry_id) is c
    await services.async_register_services(hass)
    await hass.services.async_call(const.DOMAIN, "set_alarm", {
        "device_id": [device.id], "enabled": True, "time": "06:00:00",
        "wake_action": "memory_4", "massage": massage, "confirm_custom_position": True,
        "weekdays": weekdays,
    }, blocking=True)
    writes = frames(c.client)
    assert writes[:-3] == ([] if massage else ["893b800001"])
    assert writes[-3][8:] == ("4400050091000500" if massage else "44000500")
    assert writes[-2:] == [recurrence, "20"]
    c.client.write_gatt_char.reset_mock()
    await hass.services.async_call(const.DOMAIN, "set_alarm", {
        "device_id": [device.id], "enabled": False,
    }, blocking=True)
    assert frames(c.client) == ["40"]
    await shutdown(c)


async def test_zone_2_selection_and_signed_timer_feedback(hass) -> None:
    c = await receiver(hass, alarm=True)
    with virtual_clock():
        await c.async_execute_controller_command(lambda controller: controller.massage_foot_toggle())
    assert frames(c.client) == ["8a00", "8b00"]
    timer = next(call.args[1] for call in c.client.start_notify.await_args_list if call.args[0] == const.LINAK_TIMER_CHAR_UUID)
    from custom_components.adjustable_bed.beds.linak.controller import (
        ALARM_FIRST_ACTION,
        ALARM_SECONDS,
    )

    timer(0, bytearray.fromhex("20 00 80 01 44 00 05 00"))
    assert c.controller_state.get(ALARM_SECONDS) == -32768
    assert c.controller_state.get(ALARM_FIRST_ACTION) is None
    timer(0, bytearray.fromhex("21 00 80 01 44 00 05 00"))
    assert c.controller_state.get(ALARM_SECONDS) == 32768
    assert c.controller_state.get(ALARM_FIRST_ACTION) == "memory_4"
    await shutdown(c)

async def test_section_selection_disallows_mixed_base_and_sdk_only_pairs(hass) -> None:
    c = await receiver(hass, mask=b"\xf8")
    with pytest.raises(ServiceValidationError):
        await c.controller.move_selected_sections(frozenset({"back", "base"}), True)
    assert not frames(c.client)
    await shutdown(c)


@pytest.mark.parametrize("mask", [None, b"\x00"], ids=["standard", "td3"])
@pytest.mark.parametrize(("control", "direction"), [("all_up", "0b00"), ("flat", "0a00")])
async def test_la10_with_support_without_references_drives_only_main(
    hass, mask, control, direction
) -> None:
    support = await receiver(hass, suffix="41", mask=mask)
    main = await receiver(hass, la10=True, mask=b"\x80", support=support.entry.entry_id)
    try:
        with virtual_clock():
            await main.async_execute_controller_command(lambda ctrl: ctrl.hold_control(control, 250))
        assert frames(main.client) == [direction] * 3 + ["ff00"]
        assert frames(support.client) == ["ff00"]
    finally:
        await shutdown(main)
        await shutdown(support)


async def test_support_motion_state_wins_for_a_shared_la10_axis(hass) -> None:
    support = await receiver(hass, suffix="41", mask=b"\x80")
    main = await receiver(hass, la10=True, mask=b"\x80", support=support.entry.entry_id)
    main.controller._receive_reference("back", bytes.fromhex("00 00 10 00"))

    async def write(_uuid, packet, **_kwargs):
        if packet == b"\x0b\x00":
            main.controller._receive_reference("back", bytes(4))

    main.client.write_gatt_char.side_effect = write
    with virtual_clock():
        await main.async_execute_controller_command(lambda ctrl: ctrl.hold_control("all_up", 250))
    assert frames(main.client) == frames(support.client) == ["0b00"] * 3 + ["ff00"]
    await shutdown(main)
    await shutdown(support)


@pytest.mark.timeout(15)
@pytest.mark.parametrize("lost_side", ["left", "right"])
async def test_link_loss_between_ordered_rounds_releases_the_surviving_side(hass, lost_side) -> None:
    children = {"left": await receiver(hass, alarm=True), "right": await receiver(hass, suffix="42")}
    entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "linak-round-loss"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    for child in children.values():
        child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
    pair = PairedBedCoordinator(hass, entry, children, connection_mode="concurrent")
    hass.data[const.DOMAIN][entry.entry_id] = pair
    lost = children[lost_side].client
    survivor = children["left" if lost_side == "right" else "right"].client

    async def disconnect_between_rounds(_uuid, packet, **_kwargs):
        if packet == b"\x01\x00":
            asyncio.get_running_loop().call_later(.05, setattr, lost, "is_connected", False)

    lost.write_gatt_char.side_effect = disconnect_between_rounds
    with virtual_clock(), pytest.raises(PairedSideError) as error:
        await pair.async_execute_controller_command(lambda ctrl: ctrl.hold_control("all_up", 1000))
    assert lost_side in error.value.side_errors
    assert frames(lost) == ["0100"]
    assert frames(survivor)[-1] == "fe00"
    assert frames(survivor).count("fe00") == 1
    survivor.is_connected = False
    await pair.async_shutdown()


@pytest.mark.timeout(15)
async def test_cancel_during_paired_write_settles_and_releases_in_order(hass) -> None:
    left, right = await receiver(hass), await receiver(hass, suffix="42")
    entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "linak-round-cancel"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    for child in (left, right):
        child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
    pair = PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode="concurrent")
    hass.data[const.DOMAIN][entry.entry_id] = pair
    entered, finish = asyncio.Event(), asyncio.Event()
    writes = []

    async def write_left(_uuid, packet, **_kwargs):
        writes.append(("left", packet.hex()))

    async def write_right(_uuid, packet, **_kwargs):
        if packet == b"\x01\x00":
            entered.set()
            await finish.wait()
        writes.append(("right", packet.hex()))

    left.client.write_gatt_char.side_effect = write_left
    right.client.write_gatt_char.side_effect = write_right
    task = asyncio.create_task(pair.async_execute_controller_command(lambda ctrl: ctrl.hold_control("all_up", 2000)))
    try:
        await entered.wait()
        task.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert writes == [("left", "0100"), ("right", "0100"), ("left", "ff00"), ("right", "ff00")]
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)
        left.client.is_connected = right.client.is_connected = False
        await pair.async_shutdown()


@pytest.mark.timeout(15)
async def test_peer_replaced_at_commit_does_not_strand_the_first_round(hass) -> None:
    left, right = await receiver(hass), await receiver(hass, suffix="42")
    entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "linak-round-replaced"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    for child in (left, right):
        child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
    pair = PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode="concurrent")
    hass.data[const.DOMAIN][entry.entry_id] = pair
    commit = right.commit_prepared_command

    def replace_before_entering(handle):
        right.request_command_cancel()
        commit(handle)

    try:
        with (
            patch.object(right, "commit_prepared_command", side_effect=replace_before_entering),
            pytest.raises(PairedSideError),
        ):
            await pair.async_execute_controller_command(lambda ctrl: ctrl.hold_control("all_up", 250))
        assert frames(left.client) == frames(right.client) == []
    finally:
        left.client.is_connected = right.client.is_connected = False
        await pair.async_shutdown()


@pytest.mark.parametrize("mixed", [False, True])
async def test_combine_flow_preserves_different_masks_and_refuses_mixed_profiles(
    hass, enable_custom_integrations, mixed,
) -> None:
    left = await receiver(hass, mask=b"\xc0")
    right = await receiver(hass, suffix="42", mask=b"\x80", la10=True)
    hass.config_entries.async_update_entry(right.entry, data={
        **right.entry.data, "motor_count": 3, "linak_la10": True,
        "protocol_variant": const.LINAK_VARIANT_BED_CONTROL if mixed else VARIANT,
    })
    # The flow owns configuration. Suppress loading the resulting pair in the
    # simulated config manager, where neither mock BLE link owns its real GATT.
    with patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)):
        form = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        form = await hass.config_entries.flow.async_configure(form["flow_id"], {"address": "pair_beds"})
        assert form["step_id"] == "pair_beds"
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {
            CONF_PAIR_SELECTION: encode_pair_selection(left.entry.entry_id, right.entry.entry_id),
        })
    if mixed:
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "linak_bed_control_pair"}
    else:
        assert result["type"] == FlowResultType.CREATE_ENTRY
        staged_left = effective_child_data(result["data"], "left")
        staged_right = effective_child_data(result["data"], "right")
        assert staged_left["capabilities"][PAIR_LAYOUT_CAPABILITY_KEY]["motor_keys"] == ["back", "legs"]
        assert staged_right["capabilities"][PAIR_LAYOUT_CAPABILITY_KEY]["motor_keys"] == ["back"]
        assert staged_right["linak_la10"] is True
    await shutdown(left)
    await shutdown(right)


async def test_reconfigure_rejects_filtered_product(hass, enable_custom_integrations) -> None:
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Legacy Linak",
        data={"address": "AA:BB:CC:DD:EE:40", "bed_type": "linak", "protocol_variant": "bed_control"},
        version=5,
    )
    entry.add_to_hass(hass)
    source = SimpleNamespace(manufacturer_data={164: bytes.fromhex("00 00 05 00 90 28 02 06")})
    form = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert form["step_id"] == "reconfigure_bed_type"
    with patch("custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info", return_value=source):
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {
            "bed_type": bed_type_choice("linak", VARIANT),
        })
    assert result["type"] == FlowResultType.FORM
    assert "linak_bed_control_product_not_in_app" in result["errors"].values()
    assert entry.data["protocol_variant"] == "bed_control"


@pytest.mark.parametrize("filtered_at", ["preview", "apply", None])
async def test_switch_back_rechecks_product(hass, enable_custom_integrations, filtered_at) -> None:
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Legacy Linak",
        data={"address": "AA:BB:CC:DD:EE:40", "bed_type": "linak", "protocol_variant": "bed_control"},
        version=5,
    )
    entry.add_to_hass(hass)
    await async_remember_previous_setup(hass, entry.entry_id, {
        **entry.data, "protocol_variant": VARIANT, "linak_la10": True,
    }, {})
    form = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    assert "reconfigure_switch_back" in form["menu_options"]
    filtered = SimpleNamespace(manufacturer_data={164: bytes.fromhex("00 00 05 00 90 28 02 06")})
    la10 = SimpleNamespace(manufacturer_data={164: bytes.fromhex("00 00 05 00 90 20 04 00")})
    with patch("custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info") as advertisement:
        advertisement.return_value = filtered if filtered_at == "preview" else la10
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {
            "next_step_id": "reconfigure_switch_back",
        })
        if filtered_at != "preview":
            assert result["step_id"] == "migration_confirm"
            if filtered_at == "apply":
                advertisement.return_value = filtered
            result = await hass.config_entries.flow.async_configure(form["flow_id"], {"action": "apply"})
    assert result["type"] == FlowResultType.ABORT
    if filtered_at is None:
        assert result["reason"] == "migration_applied"
        assert entry.data["protocol_variant"] == VARIANT
        assert entry.data["linak_la10"] is True
    else:
        assert result["reason"] == "linak_bed_control_product_not_in_app"
        assert entry.data["protocol_variant"] == "bed_control"


@pytest.mark.parametrize("reverse", [False, True])
async def test_combine_rejects_new_support_claim(hass, enable_custom_integrations, reverse) -> None:
    main = await receiver(hass)
    support = await receiver(hass, suffix="41")
    peer = await receiver(hass, suffix="42")
    ordered = (support, main) if reverse else (main, support)
    selected = encode_pair_selection(*(bed.entry.entry_id for bed in ordered))
    form = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    form = await hass.config_entries.flow.async_configure(form["flow_id"], {"address": "pair_beds"})
    assert form["step_id"] == "pair_beds"

    original = AdjustableBedConfigFlow._pair_layout_snapshot

    async def claim_during_snapshot(flow, entry):
        hass.config_entries.async_update_entry(main.entry, options={const.CONF_LINAK_SUPPORT_ENTRY: support.entry.entry_id})
        return await original(flow, entry)

    try:
        with (
            patch.object(AdjustableBedConfigFlow, "_pair_layout_snapshot", claim_during_snapshot),
            patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)),
        ):
            result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_PAIR_SELECTION: selected})
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "linak_support_in_use"
        assert {option["value"] for option in ordered_pair_options(active_pairing_candidates(hass))} == {
            encode_pair_selection(main.entry.entry_id, peer.entry.entry_id),
            encode_pair_selection(peer.entry.entry_id, main.entry.entry_id),
        }
        form = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        form = await hass.config_entries.flow.async_configure(form["flow_id"], {"address": "pair_beds"})
        ordered = (peer, main) if reverse else (main, peer)
        selected = encode_pair_selection(*(bed.entry.entry_id for bed in ordered))
        with patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)):
            result = await hass.config_entries.flow.async_configure(form["flow_id"], {CONF_PAIR_SELECTION: selected})
        assert result["type"] == FlowResultType.CREATE_ENTRY
        main_side = effective_child_data(result["data"], "right" if reverse else "left")
        assert main_side[const.CONF_LINAK_SUPPORT_ENTRY] == support.entry.entry_id
        assert hass.config_entries.async_get_entry(support.entry.entry_id) is support.entry
    finally:
        for bed in (main, support, peer):
            await shutdown(bed)


async def _combine_pending_pair(hass, left, right):
    form = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    form = await hass.config_entries.flow.async_configure(form["flow_id"], {"address": "pair_beds"})
    with patch.object(hass.config_entries, "async_setup", new=AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {
            CONF_PAIR_SELECTION: encode_pair_selection(left.entry.entry_id, right.entry.entry_id),
        })
    assert result["type"] == FlowResultType.CREATE_ENTRY
    return result["result"]


@pytest.mark.parametrize("side", ["left", "right"])
async def test_pending_pair_configure_excludes_both_member_receivers(hass, enable_custom_integrations, side) -> None:
    left = await receiver(hass)
    right = await receiver(hass, suffix="41")
    support = await receiver(hass, suffix="42")
    key = const.CONF_LINAK_SUPPORT_ENTRY
    try:
        pair = await _combine_pending_pair(hass, left, right)
        menu = await hass.config_entries.options.async_init(pair.entry_id)
        form = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": f"{side}_settings"})
        selector = next(field for marker, field in form["data_schema"].schema.items() if marker == key)
        assert set(selector.container) == {"none", support.entry.entry_id}
        sibling = right if side == "left" else left
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(form["flow_id"], {key: sibling.entry.entry_id})
        other = "right" if side == "left" else "left"
        other_menu = await hass.config_entries.options.async_init(pair.entry_id)
        other_form = await hass.config_entries.options.async_configure(other_menu["flow_id"], {
            "next_step_id": f"{other}_settings",
        })
        result = await hass.config_entries.options.async_configure(form["flow_id"], {key: support.entry.entry_id})
        assert result["type"] == FlowResultType.CREATE_ENTRY
        result = await hass.config_entries.options.async_configure(other_form["flow_id"], {key: support.entry.entry_id})
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {key: "linak_support_unavailable"}
        assert effective_child_data(pair.data, side, pair.options)[key] == support.entry.entry_id
        assert effective_child_data(pair.data, other, pair.options)[key] == "none"
    finally:
        for bed in (left, right, support):
            await shutdown(bed)


@pytest.mark.parametrize("saved_via", ["configure_pending", "configure_absorbed", "switch_back"])
async def test_save_rechecks_support_after_combine(hass, enable_custom_integrations, saved_via) -> None:
    main = await receiver(hass)
    support = await receiver(hass, suffix="41")
    peer = await receiver(hass, suffix="42")
    key = const.CONF_LINAK_SUPPORT_ENTRY
    try:
        if saved_via == "switch_back":
            await async_remember_previous_setup(hass, main.entry.entry_id, {
                **main.entry.data, key: support.entry.entry_id,
            }, {})
            hass.config_entries.async_update_entry(main.entry, data={
                **main.entry.data, "protocol_variant": const.LINAK_VARIANT_BED_CONTROL,
            })
            form = await hass.config_entries.flow.async_init(const.DOMAIN, context={
                "source": SOURCE_RECONFIGURE, "entry_id": main.entry.entry_id,
            })
            form = await hass.config_entries.flow.async_configure(form["flow_id"], {
                "next_step_id": "reconfigure_switch_back",
            })
            assert form["step_id"] == "migration_confirm"
        else:
            menu = await hass.config_entries.options.async_init(main.entry.entry_id)
            form = await hass.config_entries.options.async_configure(menu["flow_id"], {"next_step_id": "settings"})
            form["data_schema"]({key: support.entry.entry_id})
        await _combine_pending_pair(hass, support, peer)
        if saved_via == "configure_absorbed":
            await hass.config_entries.async_remove(support.entry.entry_id)
        if saved_via == "switch_back":
            result = await hass.config_entries.flow.async_configure(form["flow_id"], {"action": "apply"})
            assert result["type"] == FlowResultType.ABORT
            assert result["reason"] == "linak_support_unavailable"
            assert main.entry.data["protocol_variant"] == const.LINAK_VARIANT_BED_CONTROL
        else:
            result = await hass.config_entries.options.async_configure(form["flow_id"], {
                key: support.entry.entry_id,
            })
            assert result["type"] == FlowResultType.FORM
            assert result["errors"] == {key: "linak_support_unavailable"}
        assert main.entry.data[key] == "none"
    finally:
        for bed in (main, support, peer):
            await shutdown(bed)


async def test_reconfigure_legacy_releases_support_for_combine(hass, enable_custom_integrations) -> None:
    support = await receiver(hass, suffix="41")
    main = await receiver(hass, support=support.entry.entry_id)
    peer = await receiver(hass, suffix="42")
    try:
        assert support.entry not in active_pairing_candidates(hass)
        flow = await hass.config_entries.flow.async_init(const.DOMAIN, context={
            "source": SOURCE_RECONFIGURE, "entry_id": main.entry.entry_id,
        })
        route = await hass.config_entries.flow.async_configure(flow["flow_id"], {"bed_type": "linak"})
        assert route["step_id"] == "reconfigure_route"
        preview = await hass.config_entries.flow.async_configure(route["flow_id"], {
            "protocol_variant": const.LINAK_VARIANT_BED_CONTROL,
        })
        assert preview["step_id"] == "migration_confirm"
        result = await hass.config_entries.flow.async_configure(preview["flow_id"], {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert main.entry.data["protocol_variant"] == const.LINAK_VARIANT_BED_CONTROL
        assert main.entry.data[const.CONF_LINAK_SUPPORT_ENTRY] == support.entry.entry_id
        assert support.entry in active_pairing_candidates(hass)
        pair = await _combine_pending_pair(hass, support, peer)
        assert effective_child_data(pair.data, "left")["address"] == support.address
    finally:
        for bed in (main, support, peer):
            await shutdown(bed)


async def test_controller_rejects_filtered_products_and_recognizes_la10_on_reconnect(hass) -> None:
    c = await receiver(hass, la10=True)
    hass.config_entries.async_update_entry(c.entry, data={**c.entry.data, "linak_la10": True})

    async def build(payload: str):
        return await create_controller(
            coordinator=c, bed_type="linak", protocol_variant=VARIANT, client=c.client,
            manufacturer_data={164: bytes.fromhex(payload)},
        )

    controller = await build("00 00 05 00 90 20 04 00")
    assert isinstance(controller, BedControlController) and controller._la10
    with raises_key("feature_not_supported"):
        await build("00 00 05 00 90 28 02 06")
    await shutdown(c)


async def test_stop_after_automatic_drive_write_rolls_back_only_timer(hass) -> None:
    c = await receiver(hass, alarm=True)
    ctrl = c.controller
    await ctrl._remember(alarm_enabled=True, alarm_hour=8, alarm_minute=15, alarm_favorite=False)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=c.entry.entry_id, identifiers={(const.DOMAIN, c.address)},
    )
    await services.async_register_services(hass)

    async def stop_when_auto_drive_reaches_bed(uuid, packet, **_kwargs):
        if uuid == const.LINAK_CONFIG_CHAR_UUID and packet == bytes.fromhex("89 3b 80 00 01"):
            c.request_command_cancel()

    c.client.write_gatt_char.side_effect = stop_when_auto_drive_reaches_bed
    await hass.services.async_call(const.DOMAIN, "set_alarm", {
        "device_id": [device.id], "enabled": True, "time": "06:00:00", "wake_action": "memory_4",
        "confirm_custom_position": True,
    }, blocking=True)
    assert frames(c.client) == ["893b800001"]
    assert ctrl.persisted_app_state["automatic_drive"] is True
    assert ctrl.persisted_app_state["alarm_enabled"] is True
    assert (ctrl.persisted_app_state["alarm_hour"], ctrl.persisted_app_state["alarm_minute"]) == (8, 15)
    assert ctrl.persisted_app_state["alarm_favorite"] is False
    await shutdown(c)


@pytest.mark.timeout(15)
async def test_support_stop_during_main_readiness_invalidates_timed_move(hass) -> None:
    support = await receiver(hass, suffix="41", mask=b"\x80")
    main = await receiver(hass, support=support.entry.entry_id)
    devices = {
        name: dr.async_get(hass).async_get_or_create(
            config_entry_id=receiver.entry.entry_id, identifiers={(const.DOMAIN, receiver.address)},
        ).id
        for name, receiver in (("main", main), ("support", support))
    }
    await services.async_register_services(hass)
    entered, resume = asyncio.Event(), asyncio.Event()

    async def connect(*args, **kwargs):
        entered.set()
        await resume.wait()
        return True

    main.async_ensure_connected = AsyncMock(side_effect=connect)
    move = asyncio.create_task(hass.services.async_call(const.DOMAIN, "timed_move", {
        "device_id": [devices["main"]], "motor": "back", "direction": "up", "duration_ms": 175,
    }, blocking=True))
    try:
        await entered.wait()
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": [devices["support"]],
        }, blocking=True)
        assert frames(support.client) == ["ff00"]
        resume.set()
        with raises_key("bed_changed"):
            await move
        assert frames(main.client) == []
        assert frames(support.client) == ["ff00"]
    finally:
        resume.set()
        await asyncio.gather(move, return_exceptions=True)
        await shutdown(main)
        await shutdown(support)


@pytest.mark.timeout(15)
async def test_support_stop_ends_active_main_refresh(hass) -> None:
    support = await receiver(hass, suffix="41", mask=b"\x80")
    main = await receiver(hass, support=support.entry.entry_id)
    main_device, support_device = (
        dr.async_get(hass).async_get_or_create(
            config_entry_id=bed.entry.entry_id, identifiers={(const.DOMAIN, bed.address)},
        ).id
        for bed in (main, support)
    )
    await services.async_register_services(hass)
    first_support_refresh = asyncio.Event()
    resume_write = asyncio.Event()

    async def pause_first_support_refresh(_uuid, packet, **_kwargs):
        if packet.hex() == "0b00" and not first_support_refresh.is_set():
            first_support_refresh.set()
            await resume_write.wait()

    support.client.write_gatt_char.side_effect = pause_first_support_refresh
    move = asyncio.create_task(hass.services.async_call(const.DOMAIN, "timed_move", {
        "device_id": [main_device], "motor": "back", "direction": "up", "duration_ms": 1000,
    }, blocking=True))
    stop = None
    try:
        await first_support_refresh.wait()
        epoch = support.stop_epoch
        stop = asyncio.create_task(hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": [support_device],
        }, blocking=True))
        while support.stop_epoch == epoch and not stop.done():
            await asyncio.sleep(0)
        assert support.stop_epoch > epoch
        resume_write.set()
        await stop
        with raises_key("bed_changed"):
            await move
        assert frames(main.client) == ["0b00", "ff00"]
        assert frames(support.client)[0] == "0b00"
        assert set(frames(support.client)[1:]) == {"ff00"}
    finally:
        resume_write.set()
        await asyncio.gather(move, *([stop] if stop is not None else []), return_exceptions=True)
        await shutdown(main)
        await shutdown(support)


@pytest.mark.parametrize("fault", ["stop", "cancel", "disconnect"])
async def test_origin_invalidates_support_only_motion_waiting_for_gatt(hass, fault) -> None:
    support = await receiver(hass, suffix="41", mask=b"\x40")
    main = await receiver(hass, mask=b"\x80", support=support.entry.entry_id)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=main.entry.entry_id, identifiers={(const.DOMAIN, main.address)},
    )
    await services.async_register_services(hass)
    support_controller = support.controller
    main_client = main.client
    entered = asyncio.Event()
    move = stop = None
    original = support_controller._gatt_write_lane

    @asynccontextmanager
    async def watch_lane(skip_if_busy):
        entered.set()
        async with original(skip_if_busy) as acquired:
            yield acquired

    try:
        with patch.object(support_controller, "_gatt_write_lane", watch_lane):
            async with support_controller._ble_lock:
                move = asyncio.create_task(hass.services.async_call(const.DOMAIN, "timed_move", {
                    "device_id": [device.id], "motor": "legs", "direction": "up", "duration_ms": 175,
                }, blocking=True))
                await asyncio.wait_for(entered.wait(), 3)
                if fault == "stop":
                    epoch = main.stop_epoch
                    stop = asyncio.create_task(hass.services.async_call(const.DOMAIN, "stop_all", {
                        "device_id": [device.id],
                    }, blocking=True))
                    async with asyncio.timeout(3):
                        while main.stop_epoch == epoch and not stop.done():
                            await asyncio.sleep(0)
                    assert main.stop_epoch > epoch
                elif fault == "cancel":
                    move.cancel()
                    await asyncio.sleep(0.01)
                else:
                    main_client.is_connected = False
                    main._on_disconnect(main_client)
            await asyncio.wait_for(asyncio.gather(move, return_exceptions=True), 3)
            if stop is not None:
                await asyncio.wait_for(stop, 3)
        assert set(frames(support.client)) <= {"ff00"}
    finally:
        await asyncio.gather(*(task for task in (move, stop) if task is not None), return_exceptions=True)
        main_client.is_connected = False
        await main.async_shutdown()
        await shutdown(support)


@pytest.mark.parametrize("sections", [["back", "base"], ["back", "head", "legs"]])
async def test_multi_bed_section_preflight_rejects_before_older_route_moves(hass, sections) -> None:
    tempur = await receiver(hass, mask=b"\xf8", variant="tempur_relax")
    modern = await receiver(hass, suffix="41", mask=b"\xf8")
    targets = [
        dr.async_get(hass).async_get_or_create(
            config_entry_id=bed.entry.entry_id, identifiers={(const.DOMAIN, bed.address)},
        ).id for bed in (tempur, modern)
    ]
    await services.async_register_services(hass)
    try:
        with virtual_clock(), raises_key("feature_not_supported"):
            await hass.services.async_call(const.DOMAIN, "linak_move_sections", {
                "device_id": targets, "sections": sections, "direction": "up", "duration_ms": 175,
            }, blocking=True)
        assert frames(tempur.client) == frames(modern.client) == []
    finally:
        await shutdown(tempur)
        await shutdown(modern)


async def test_motor_cover_appears_after_support_loads(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client,
    mock_establish_connection, mock_async_ble_device_from_address,
) -> None:
    main_address, support_address = "AA:BB:CC:DD:EE:40", "AA:BB:CC:DD:EE:41"
    extra_client = MagicMock(spec=BleakClient, mtu_size=185)

    async def disconnect_support() -> None:
        extra_client.is_connected = False

    extra_client.disconnect.side_effect = disconnect_support
    gatt(mock_bleak_client, b"\x80", b"\x00")
    gatt(extra_client, b"\x40", b"\x00")
    clients = {main_address: mock_bleak_client, support_address: extra_client}

    async def establish(_cls, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = establish
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_kwargs: SimpleNamespace(
        address=address, name="Bed", details={"source": "local"}, rssi=-51,
    )
    profile = {"bed_type": "linak", "protocol_variant": VARIANT, "disable_angle_sensing": True,
               "motor_count": 2, "connection_mode": "always"}
    support = MockConfigEntry(
        domain=const.DOMAIN, title="Support", version=5, minor_version=6,
        data={**profile, "name": "Support", "address": support_address},
    )
    main = MockConfigEntry(
        domain=const.DOMAIN, title="Main", version=5, minor_version=6,
        data={**profile, "name": "Main", "address": main_address, "linak_support_entry": support.entry_id},
    )
    support.add_to_hass(hass)
    main.add_to_hass(hass)
    assert await hass.config_entries.async_setup(main.entry_id)
    await hass.async_block_till_done()
    if support.state is not ConfigEntryState.LOADED:
        assert await hass.config_entries.async_setup(support.entry_id)
        await hass.async_block_till_done()
    assert Bed(hass, main, mock_bleak_client).entity("cover", "legs")
    assert await hass.config_entries.async_unload(support.entry_id)
    assert await hass.config_entries.async_reload(main.entry_id)
    await hass.async_block_till_done()
    assert loaded_runtime(hass, support.entry_id) is None
    bed = Bed(hass, main, mock_bleak_client)
    controller = bed.runtime.capability_controller
    assert isinstance(controller, BedControlController)
    assert controller.client is mock_bleak_client
    assert controller._capabilities.actuator_mask == 0x80, mock_bleak_client.read_gatt_char.await_args_list
    assert controller.simultaneous_movement_axes == ("back",)
    assert bed.entity("cover", "back")
    assert bed.entity("cover", "legs") is None
    assert await hass.config_entries.async_setup(support.entry_id)
    await hass.async_block_till_done()
    legs = bed.entity("cover", "legs")
    assert legs
    assert loaded_runtime(hass, main.entry_id) is bed.runtime
    support_runtime = loaded_runtime(hass, support.entry_id)
    assert support_runtime is not None
    assert await support_runtime.async_disconnect()
    await hass.async_block_till_done()
    assert bed.entity("cover", "legs") == legs


@pytest.mark.parametrize(("side", "locked", "stopped"), [
    (None, "left", "left_support"),
    ("both", "left", "left_support"),
    ("both", "left", "right_support"),
    ("right", "right", "left_support"),
    ("left", "left", "right_support"),
    ("both", "left_support", "right_support"),
    ("left", "left", "right"),
    ("right", "right", "left"),
])
async def test_support_stop_fences_movement_at_the_gatt_lock(hass, side, locked, stopped) -> None:
    left_support = await receiver(hass, suffix="41", mask=b"\x80")
    left = await receiver(hass, support=left_support.entry.entry_id)
    beds = {"left": left, "left_support": left_support}
    pair = None
    if side is None:
        target = dr.async_get(hass).async_get_or_create(
            config_entry_id=left.entry.entry_id, identifiers={(const.DOMAIN, left.address)},
        )
    else:
        right_support = await receiver(hass, suffix="43", mask=b"\x80")
        right = await receiver(hass, suffix="42", support=right_support.entry.entry_id)
        beds.update(right=right, right_support=right_support)
        entry = MockConfigEntry(domain=const.DOMAIN, data={"pair_id": "bed-control-lock"})
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        for child in (left, right):
            child.entry = ChildEntryView(entry, child.entry.data, lambda _: None)
        pair = PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode="concurrent")
        hass.data[const.DOMAIN][entry.entry_id] = pair
        _async_ensure_paired_device_registry(hass, entry, pair)
        target = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, "bed-control-lock"), entry.entry_id)
    assert target is not None
    support = beds[stopped]
    clients = {role: bed.client for role, bed in beds.items()}
    await services.async_register_services(hass)
    controller = beds[locked].controller
    reached_lock = asyncio.Event()
    original = controller._gatt_write_lane

    @asynccontextmanager
    async def watch_lane(skip_if_busy):
        reached_lock.set()
        async with original(skip_if_busy) as acquired:
            yield acquired

    params = {"device_id": [target.id], "motor": "back", "direction": "up", "duration_ms": 250}
    if side is not None:
        params["side"] = side
    move = None
    try:
        with patch.object(controller, "_gatt_write_lane", watch_lane):
            async with controller._ble_lock:
                move = asyncio.create_task(hass.services.async_call(const.DOMAIN, "timed_move", params, blocking=True))
                await asyncio.wait_for(reached_lock.wait(), 3)
                if stopped.endswith("_support"):
                    stop_target = dr.async_get(hass).async_get_or_create(
                        config_entry_id=support.entry.entry_id, identifiers={(const.DOMAIN, support.address)},
                    )
                    await hass.services.async_call(const.DOMAIN, "stop_all", {
                        "device_id": [stop_target.id],
                    }, blocking=True)
                    assert frames(clients[stopped]) == ["ff00"]
                else:
                    clients[stopped].is_connected = False
                    support._on_disconnect(clients[stopped])
            await asyncio.gather(move, return_exceptions=True)
        for role, client in clients.items():
            sent = frames(client)
            if locked == "left_support" and role == "left":
                assert sent == ["0b00", "ff00"]
            else:
                assert set(sent) <= {"ff00"}
    finally:
        if move is not None:
            await asyncio.gather(move, return_exceptions=True)
        if pair is not None:
            clients["left"].is_connected = clients["right"].is_connected = False
            await pair.async_shutdown()
        for role, bed in beds.items():
            if pair is None or role.endswith("_support"):
                await shutdown(bed)
