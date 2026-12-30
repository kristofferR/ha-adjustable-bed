"""Build 43 routes, selector gates, and status on a real HA coordinator."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import Context
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import adjustable_lumbar as bed_app
from custom_components.adjustable_bed.beds.base import CONTROLLER_GESTURE_RELEASE, MOVEMENT_RELEASE
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.command_scheduler import PAIRED_CLEANUP_STOP
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.profiles import adjustable_bed as app
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
)
from custom_components.adjustable_bed.switch import _switch_entities_for
from tests.error_helpers import raises_key
from tests.form_helpers import form_fields, marker_default, options_of
from tests.hold_lease_wire import virtual_clock
from tests.test_adjustable_lumbar import make_controller
from tests.test_app_family_flow import entry_for, setup_flow

# The frozen bytes are independent of these names and of the integration codec.
_VECTORS = Path(__file__).parent / "fixtures" / "adjustable_bed_43_vectors.tsv"
_WHITE_REQUEST = bytearray.fromhex("a50b0000006403520000000000000010")
_WHITE_CLEAR = bytearray.fromhex("a50b0000006403520000000000000000")
_P2_STOP = ["5a010310300fa5"] * 3 + ["5a010410301f01a5", "5a010410301f02a5"]
_ASSET_NAMES = {
    "checkMassage": "check_massage",
    "checkState": "check_state",
    "headUp": "head_up",
    "headDown": "head_down",
    "footUp": "feet_up",
    "footDown": "feet_down",
    "lumbarUp": "lumbar_up",
    "lumbarDown": "lumbar_down",
    "lighting": "light",
    "changeWhiteLight": "white_light",
    "hfUp": "head_feet_up",
    "hfDown": "head_feet_down",
    "massageOpen": "massage_on",
    "massageStop": "massage_stop",
    "massageWaveSwitch": "wave_step",
    "memory1M5": "memory_1",
    "memory2M6": "memory_2",
    "memoryAntiSnore": "anti_snore",
    "memoryFlat": "flat",
    "memoryLounge": "lounge",
    "memoryTvpc": "incline",
    "memoryZero": "zero_g",
    "setMemory1M5": "save_memory_1",
    "setMemory2M6": "save_memory_2",
    "setMemoryAntiSnore": "save_anti_snore",
    "setMemoryLounge": "save_lounge",
    "setMemoryTvpc": "save_incline",
    "setMemoryZero": "save_zero_g",
    "strengthDown": "massage_down",
    "strengthUp": "massage_up",
    "strengthHeadUp": "massage_head_up",
    "strengthHeadDown": "massage_head_down",
    "strengthFootUp": "massage_foot_up",
    "strengthFootDown": "massage_foot_down",
    "wave1": "wave_1",
    "wave2": "wave_2",
    "wave3": "wave_3",
    "stop": "stop",
}
_VOICE_NAMES = {
    "Anti": "anti_snore",
    "Flat": "flat",
    "Memory1": "memory_1",
    "Memory2": "memory_2",
    "Reading": "lounge",
    "Tv": "incline",
    "Zg": "zero_g",
}


def _compile(table: str, route: str, layout: str, selected: str) -> bytes:
    profile = app.PROFILES[table]
    side = int(selected) if layout == "split" and table == "35_22_01" else None
    section, key = route.split(".")
    if section == "custom":
        return app.timer_frame(int(key[-2:]), side)
    if section == "ordinary":
        for token, number in (("leftHead", 1), ("rightHead", 2)):
            if key.startswith(token):
                direction = "up" if "Up" in key else "down"
                prefix = "voice_" if key.endswith("Voice") else ""
                return profile.frame(f"{prefix}head_{direction}", number)
        return profile.frame(_ASSET_NAMES[key], side)
    if key.startswith("all"):
        return app.all_motion(key == "allDown")
    for token, direction in (("Left", "left"), ("Right", "right")):
        if key.startswith(f"save{token}"):
            return app.side_voice_preset("save_" + _VOICE_NAMES[key[4 + len(token) :]], direction)
        if key.startswith(direction):
            return app.side_voice_preset(_VOICE_NAMES[key[len(direction) :]], direction)
    if key in {"lightOff", "lightOn", "lightUp", "lightDown", "initMemory", "stop"}:
        action = {
            "lightOff": "light_off",
            "lightOn": "light_on",
            "lightUp": "light_up",
            "lightDown": "light_down",
            "initMemory": "reset_memory",
            "stop": "voice_stop",
        }[key]
    else:
        action = "voice_" + _ASSET_NAMES[key]
    return profile.frame(action, side)


@pytest.mark.parametrize("line", _VECTORS.read_text().splitlines())
def test_current_literal_vectors(line: str) -> None:
    table, route, layout, side, expected = line.split("\t")
    assert _compile(table, route, layout, side).hex() == expected


@pytest.mark.parametrize(
    ("name", "selection", "manufacturer", "layout", "timer", "head"),
    [
        ("OKIN-1", "auto", b"STAR", "legacy", False, True),
        ("STAR25", "auto", b"STAR\0", "legacy", False, True),
        ("STAR252202", "auto", b"STAR", "normal", False, True),
        ("star252202", "base", b"STAR", "base", False, True),
        ("Star252202", "massage", b"STAR", "massage", True, True),
        ("Star252202", "massage", b"", "massage", False, True),
        ("Star254205", "auto", b"STAR", "split", True, True),
        ("Star254205", "auto", b"", "split", False, False),
    ],
)
async def test_layout_choice_reaches_the_ha_entities(
    hass, name, selection, manufacturer, layout, timer, head
):
    flow = setup_flow(hass, const.BED_TYPE_ADJUSTABLE_BED, const.VARIANT_AUTO)
    flow._manual_data[const.CONF_BLE_DEVICE_NAME] = name
    form = await flow.async_step_profile_questions()
    assert set(options_of(form_fields(form["data_schema"])[const.CONF_PRODUCT_TYPE])) == {
        "legacy",
        "auto",
        "base",
        "massage",
    }
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: selection})
    data = finish.call_args.args[0]
    assert data[const.CONF_BLE_DEVICE_NAME] == name
    assert data[const.CONF_MOTOR_COUNT] == (3 if layout == "legacy" else 2)
    assert data[const.CONF_HAS_MASSAGE] is (layout in ("legacy", "massage", "split"))

    coordinator, controller, client, _, _ = await _connected(hass, data, manufacturer)
    assert controller.layout == layout
    assert {spec.key for spec in controller.motor_control_specs} == (
        {"head", "feet", "lumbar"} if layout == "legacy" else {"head", "feet"} if head else {"feet"}
    )
    selects = _select_entities_for(hass, coordinator)
    assert any(entity.unique_id.endswith("_massage_timer") for entity in selects) is timer
    assert any(entity.unique_id.endswith("_adjustable_bed_side") for entity in selects) is (
        layout == "split" and manufacturer == b"STAR"
    )
    cover = next(
        entity
        for entity in _cover_entities_for(hass, coordinator)
        if entity.unique_id.endswith("_feet")
    )
    cover.hass = hass
    cover.async_write_ha_state = Mock()
    await cover.async_open_cover()
    assert client.write_gatt_char.await_args_list[0].args[1].hex() == (
        "5a010410300201a5"
        if layout == "split" and manufacturer == b"STAR"
        else "5a0103103002a5"
        if name.lower().startswith("star") and manufacturer == b"STAR"
        else "08020000000400000000"
    )
    await coordinator.async_shutdown()


async def _connected(hass, data, manufacturer, *, mode=const.CONNECTION_MODE_ALWAYS):
    entry = entry_for(
        hass,
        {
            **data,
            const.CONF_CONNECTION_MODE: mode,
            const.CONF_MOTOR_PULSE_COUNT: 1,
        },
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    return coordinator, *await _attach_link(coordinator, manufacturer)


async def _attach_link(coordinator, manufacturer, *, write=None):
    data = coordinator.entry.data
    client = make_controller(data[const.CONF_BLE_DEVICE_NAME], manufacturer=manufacturer).client

    async def disconnect():
        client.is_connected = False
        coordinator._on_disconnect(client)

    client.disconnect = AsyncMock(side_effect=disconnect)
    client.write_gatt_char.side_effect = write
    coordinator._client = client
    coordinator._position_connection_generation += 1
    controller = await create_controller(
        coordinator,
        const.BED_TYPE_ADJUSTABLE_BED,
        data.get(const.CONF_PROTOCOL_VARIANT),
        client,
        device_name=data[const.CONF_BLE_DEVICE_NAME],
    )
    coordinator._controller = controller
    await controller.async_discover_capabilities()
    session = SimpleNamespace(
        client=client,
        is_current=lambda: coordinator.client is client and client.is_connected,
        async_start_notify=controller.start_notify,
        persist_capability_snapshot=Mock(),
    )
    await controller.async_on_connect(session)
    client.write_gatt_char.reset_mock()
    coordinator._link_ready = True
    receive = client.start_notify.call_args.args[1]
    return controller, client, receive, session


def _data(name: str = "star254205", product: str = "auto") -> dict[str, object]:
    return {
        const.CONF_BED_TYPE: const.BED_TYPE_ADJUSTABLE_BED,
        const.CONF_BLE_DEVICE_NAME: name,
        const.CONF_PRODUCT_TYPE: product,
    }


async def test_split_feedback_timer_and_fixed_save_use_real_entities(hass):
    coordinator, controller, client, receive, _ = await _connected(hass, _data(), b"STAR")
    selects = _select_entities_for(hass, coordinator)
    side = next(entity for entity in selects if entity.unique_id.endswith("_adjustable_bed_side"))
    timer = next(entity for entity in selects if entity.unique_id.endswith("_massage_timer"))
    for entity in (side, timer):
        entity.hass = hass
    assert side.current_option == "Left"
    assert not timer.available
    with raises_key("option_unavailable"):
        await timer.async_select_option("30 min")
    client.write_gatt_char.assert_not_awaited()

    receive(None, bytearray.fromhex("a50b000002000352"))
    assert not timer.available
    receive(None, bytearray.fromhex("a50b000002010352"))
    assert timer.available
    assert timer.current_option == "10 min"
    assert coordinator.controller_state[MASSAGE_PATTERN] == 3
    assert coordinator.controller_state[bed_app.HEAD_INTENSITY] == 2
    assert coordinator.controller_state[bed_app.FOOT_INTENSITY] == 5
    assert coordinator.controller_state[bed_app.INTENSITY] == 5

    await side.async_select_option("Right")
    await timer.async_select_option("30 min")
    assert [row.args[1].hex() for row in client.write_gatt_char.await_args_list] == [
        "5ae0050703000002a5",
    ]
    assert timer.current_option == "10 min"

    buttons = _button_entities_for(hass, coordinator)
    save = next(
        entity for entity in buttons if entity.unique_id.endswith("_voice_left_save_memory_1")
    )
    save.hass = hass
    with raises_key("button_confirmation_required"):
        await save.async_press()
    await save.async_press_confirmed(True)
    assert [row.args[1].hex() for row in client.write_gatt_char.await_args_list[1:]] == [
        "5a010410301f02a5",
        "5a010410409401a5",
        "5a010410409401a5",
    ]

    controller.on_disconnect()
    assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] is None
    assert not timer.available
    await coordinator.async_shutdown()


@pytest.mark.parametrize("stale", (False, True))
async def test_automatic_white_light_is_session_bound_and_deduplicated(hass, stale):
    coordinator, controller, client, receive, _ = await _connected(hass, _data(), b"STAR")
    if stale:
        # Enqueue behind an occupied wire lane, then invalidate the notification's session.
        async with coordinator._command_lock:
            receive(None, _WHITE_REQUEST)
            await asyncio.sleep(0)
            controller.on_disconnect()
        await asyncio.sleep(0)
        client.write_gatt_char.assert_not_awaited()
    else:
        receive(None, _WHITE_REQUEST)
        receive(None, _WHITE_REQUEST)
        await controller._white_task
        receive(None, _WHITE_REQUEST)
        await asyncio.sleep(0)
        assert [row.args[1].hex() for row in client.write_gatt_char.await_args_list] == [
            "5a010410308901a5",
            "5ab000a5",
        ]
    await coordinator.async_shutdown()


async def test_motion_cleanup_rejects_the_replacement_link(hass):
    coordinator, controller, client, _, _ = await _connected(hass, _data(), b"STAR")
    replacement = make_controller("star254205", manufacturer=b"STAR").client
    replacement.disconnect = AsyncMock()

    async def replace_after_submit(*args, **kwargs):
        coordinator._client = replacement

    client.write_gatt_char.side_effect = replace_after_submit
    with pytest.raises(BedNotConnectedError):
        await controller.move_feet_up()
    replacement.write_gatt_char.assert_not_awaited()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("instant", (0, 1))
def test_receiver_snapshot_pins_queries_global_stop_and_timer_feedback(instant: int) -> None:
    from scripts import wire_contract, wire_store

    snapshot = wire_store.load(family="adjustable_lumbar")
    for sid, expected in (
        ("adjustable_bed", [(400, "0204")]),
        ("adjustable_bed:adjustable_bed_star", [(100, "000b"), (400, "0204")]),
        ("adjustable_bed:p2_split", [(100, "5a0b00a5"), (400, "5ab000a5")]),
    ):
        entry = snapshot["scenarios"][sid]
        wire_store.require_full(entry, snapshot)
        operations, _, published = wire_contract.timeline(entry, snapshot["chars"], instant)
        writes = [op for op in operations if type(op.kind) is bool]
        assert [
            (op.at_ms, op.payload.hex()) for op in writes if op.command == "connect"
        ] == expected
        assert not entry["info"]["time_controls"]
        if sid.endswith(":p2_split"):
            assert any(row[2:] == ["state", "massage_timer", 10] for row in published)
            stops = [
                op.at_ms
                for op in writes
                if op.command == "right:feet" and op.payload.hex() == "5a010310300fa5"
            ]
            assert len(stops) == 3
            assert [t - stops[0] for t in stops] == [0, 100, 200]
            automatic = [op for op in writes if op.command == "background"]
            assert [(op.at_ms - automatic[0].at_ms, op.payload.hex()) for op in automatic] == [
                (0, "5a010410308901a5"),
                (300, "5ab000a5"),
            ]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_numbered_save_requires_confirmation_in_ha_services(hass, hass_admin_user):
    coordinator, controller, client, _, _ = await _connected(hass, _data(), b"STAR")
    entry = coordinator.entry
    hass.config.components.add(const.DOMAIN)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, (Platform.BUTTON,))
    await hass.async_block_till_done()

    try:
        registry = er.async_get(hass)
        save = registry.async_get_entity_id(
            "button", const.DOMAIN, coordinator.entity_unique_id("adjustable_bed_save_memory_1")
        )
        assert save is not None
        assert (
            registry.async_get_entity_id(
                "button", const.DOMAIN, coordinator.entity_unique_id("program_memory_1")
            )
            is None
        )
        with raises_key("button_confirmation_required"):
            await controller.program_memory(1)
        with raises_key("button_confirmation_required"):
            await hass.services.async_call("button", "press", {"entity_id": save}, blocking=True)
        with pytest.raises(vol.Invalid, match="confirmed"):
            await hass.services.async_call(
                const.DOMAIN,
                "press_confirmed",
                {"entity_id": save, "confirmed": False},
                blocking=True,
            )
        device = registry.async_get(save).device_id
        action = {"device_id": device, "preset": 2}
        with raises_key("button_confirmation_required"):
            await hass.services.async_call(const.DOMAIN, "save_preset", action, blocking=True)
        other = registry.async_get_entity_id(
            "button", const.DOMAIN, coordinator.entity_unique_id("adjustable_bed_save_memory_2")
        )
        assert other is not None
        with virtual_clock(), raises_key("confirmed_live_button_targets"):
            await hass.services.async_call(
                const.DOMAIN, "press_confirmed", {"entity_id": [save, other], "confirmed": True}, blocking=True,
            )
        client.write_gatt_char.assert_not_awaited()

        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN,
                "press_confirmed",
                {"entity_id": save, "confirmed": True},
                blocking=True,
            )
        assert _writes(client)[0] == "5a010410309401a5"
        assert _writes(client)[-3:] == ["5a010310300fa5"] * 3
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN, "save_preset", {**action, "confirmed": True}, blocking=True
            )
        assert _writes(client)[0] == "5a010410309501a5"
        assert _writes(client)[-3:] == ["5a010310300fa5"] * 3

        # The selector routes this same button to a different physical side.
        selector = next(
            entity for entity in _select_entities_for(hass, coordinator)
            if entity.unique_id.endswith("_adjustable_bed_side")
        )
        selector.hass = hass
        get_user = hass.auth.async_get_user

        async def switch_side(user_id):
            await selector.async_select_option("Right")
            return await get_user(user_id)

        async def confirm_after_switch(entity_id):
            await selector.async_select_option("Left")
            client.write_gatt_char.reset_mock()
            with patch.object(hass.auth, "async_get_user", switch_side), virtual_clock():
                await hass.services.async_call(
                    const.DOMAIN, "press_confirmed", {"entity_id": entity_id, "confirmed": True},
                    context=Context(user_id=hass_admin_user.id), blocking=True,
                )

        reset = registry.async_get_entity_id(
            "button", const.DOMAIN, coordinator.entity_unique_id("adjustable_bed_reset_memory")
        )
        assert reset is not None
        for action_id in (save, reset):
            with raises_key("bed_changed"):
                await confirm_after_switch(action_id)
            client.write_gatt_char.assert_not_awaited()

        # An explicitly addressed shortcut does not use the selector.
        fixed = registry.async_get_entity_id(
            "button", const.DOMAIN, coordinator.entity_unique_id("adjustable_bed_voice_left_save_memory_1")
        )
        assert fixed is not None
        await confirm_after_switch(fixed)
        assert _writes(client)[1:] == ["5a010410409401a5"] * 2
    finally:
        await hass.config_entries.async_unload_platforms(entry, (Platform.BUTTON,))
        await coordinator.async_shutdown()


async def test_massage_memory_tiles_use_the_touch_save_not_the_voice_shortcut(hass):
    coordinator, _, client, _, _ = await _connected(hass, _data("Star252202", "massage"), b"STAR")
    try:
        buttons = {entity.unique_id: entity for entity in _button_entities_for(hass, coordinator)}
        for slot, frame in ((1, "5a0103103094a5"), (2, "5a0103103095a5")):
            touch = buttons[coordinator.entity_unique_id(f"adjustable_bed_save_memory_{slot}")]
            voice = buttons[coordinator.entity_unique_id(f"adjustable_bed_voice_save_memory_{slot}")]
            touch.hass = voice.hass = hass
            assert touch.capability_attributes["card_slot"] == slot
            assert touch.capability_attributes["card_role"] == "save"
            assert voice.capability_attributes["card_section"] == "presets"
            assert voice.capability_attributes["card_role"] == "save"
            for entity, expected in (
                (touch, [frame] * 60 + ["5a010310300fa5"] * 2),
                (voice, ["5a010310301fa5", frame, frame]),
            ):
                client.write_gatt_char.reset_mock()
                with raises_key("button_confirmation_required"):
                    await entity.async_press()
                client.write_gatt_char.assert_not_awaited()
                with virtual_clock():
                    await entity.async_press_confirmed(True)
                assert _writes(client) == expected
    finally:
        await coordinator.async_shutdown()


def _writes(client) -> list[str]:
    return [row.args[1].hex() for row in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("action", "confirmed"),
    [("right_head_up", False), ("voice_right_flat", False), ("voice_left_save_memory_1", True)],
)
async def test_split_button_revalidates_after_reconnect_to_the_long_table(hass, action, confirmed):
    co, _, _, _, _ = await _connected(hass, _data(), b"STAR")
    button = next(
        entity for entity in _button_entities_for(hass, co)
        if entity.unique_id.endswith(f"_adjustable_bed_{action}")
    )
    button.hass = hass
    await co.async_disconnect(reason="idle_timeout")
    replacement = None

    async def reconnect(**_kwargs):
        nonlocal replacement
        _, replacement, _, _ = await _attach_link(co, b"STAR\0")
        return True

    try:
        with (
            virtual_clock(),
            patch.object(co, "async_ensure_connected", side_effect=reconnect),
            raises_key("option_unavailable"),
        ):
            if confirmed:
                await button.async_press_confirmed(True)
            else:
                await button.async_press()
        assert replacement is not None
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        await co.async_shutdown()


async def test_confirmed_save_cannot_acquire_a_side_on_reconnect(hass):
    co, _, _, _, _ = await _connected(hass, _data(), b"STAR\0")
    co.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[co.entry.entry_id] = co
    button = next(
        entity for entity in _button_entities_for(hass, co)
        if entity.unique_id.endswith("_adjustable_bed_save_zero_g")
    )
    button.hass = hass
    try:
        selection = button.capture_confirmed_stop()
        assert selection is not None
        await co.async_disconnect(reason="idle_timeout")
        _, replacement, _, _ = await _attach_link(co, b"STAR")
        with virtual_clock(), raises_key("bed_changed"):
            await button.async_press_confirmed(True, selection=selection)
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        await co.async_shutdown()


async def test_first_release_os_error_keeps_later_attempts_on_the_live_link(hass):
    co, _, client, _, _ = await _connected(hass, _data(), b"STAR")
    feet = next(
        entity for entity in _cover_entities_for(hass, co) if entity.unique_id.endswith("_feet")
    )
    feet.hass = hass
    feet.async_write_ha_state = Mock()
    release_failed = False

    async def write(_characteristic, frame, **_kwargs):
        nonlocal release_failed
        if frame.hex() == _P2_STOP[0] and not release_failed:
            release_failed = True
            raise OSError("first STOP failed")

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock(), pytest.raises(OSError, match="first STOP failed"):
            await feet.async_open_cover()
        assert _writes(client) == ["5a010410300201a5", *_P2_STOP[:3]]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("failed", [0, 2, 3])
async def test_split_stop_keeps_interrupts_after_live_link_io_error(hass, failed):
    co, controller, client, _, _ = await _connected(hass, _data(), b"STAR")
    failure = BrokenPipeError("one release was lost")
    client.write_gatt_char.side_effect = [
        failure if i == failed else None for i in range(len(_P2_STOP))
    ]
    try:
        with virtual_clock(), pytest.raises(BrokenPipeError) as error:
            await controller.stop_all()
        assert error.value is failure
        assert _writes(client) == _P2_STOP
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("split", [True, False])
async def test_stop_delay_never_hands_release_to_a_new_session_on_the_same_client(hass, split):
    co, controller, client, _, session = await _connected(
        hass, _data(product="auto" if split else "legacy"), b"STAR"
    )
    replacement = SimpleNamespace(client=client, is_current=session.is_current)
    failure = BrokenPipeError("first STOP failed")

    async def write(*_args, **_kwargs):
        if client.write_gatt_char.await_count == 1:
            asyncio.get_running_loop().call_later(0.05, setattr, controller, "_session", replacement)
            if split:
                raise failure

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock(), pytest.raises(ConnectionError) as error:
            await controller.stop_all()
        assert controller._session is replacement
        if split:
            assert error.value is failure
            assert _writes(client) == _P2_STOP[:1]
        else:
            assert isinstance(error.value, BedNotConnectedError)
            assert _writes(client) == ["5a010310300fa5", "5a010310301fa5"]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("failed_query", ["5a0b00a5", "5ab000a5"])
async def test_cold_stop_sends_interrupt_when_an_optional_startup_query_fails(hass, failed_query):
    co, _, _, _, _ = await _connected(hass, _data(), b"STAR")
    await co.async_disconnect(reason="idle_timeout")
    frames = []

    async def write(_characteristic, frame, **_kwargs):
        frames.append(frame.hex())
        if frame.hex() == failed_query:
            raise BleakError("optional query failed")

    async def reconnect(**_kwargs):
        await _attach_link(co, b"STAR", write=write)
        return True

    try:
        with (
            virtual_clock(),
            patch.object(co, "async_ensure_connected", side_effect=reconnect) as connect,
        ):
            await co.async_stop_command()
        connect.assert_awaited_once()
        assert frames == ["5a0b00a5", "5ab000a5", *_P2_STOP]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("motor_stop", (False, True))
async def test_queued_stop_stays_bound_but_fresh_stop_can_reconnect(hass, motor_stop):
    data = _data()
    co, _, old, _, _ = await _connected(hass, data, b"STAR")
    new = make_controller("star254205", manufacturer=b"STAR").client
    new.disconnect = AsyncMock()

    async def stop_motor():
        await co.async_stop_motor(
            resource="motor:feet",
            stop_fn=lambda ctrl: ctrl.move_feet_stop(),
        )

    assert co.position_started_at is None
    # A link already closing is still the original link at admission.
    co._intentional_disconnect = True
    fresh = AsyncMock()
    with patch.object(co, "async_ensure_connected", fresh):
        async with co._command_lock:
            if motor_stop:
                stop = asyncio.create_task(stop_motor())
                await asyncio.sleep(0)
            else:
                stop = co.admit_stop_command()
            co._client = new
            co._position_connection_generation += 1
        with pytest.raises(BedNotConnectedError):
            await stop
    fresh.assert_not_awaited()
    old.write_gatt_char.assert_not_awaited()
    new.write_gatt_char.assert_not_awaited()

    co._intentional_disconnect = False
    old.is_connected = False
    co._client = None
    co._controller = None
    assert co.capability_controller is None
    assert co.stop_opens_link

    async def reconnect(**_kwargs):
        co._client = new
        live = await create_controller(
            co,
            const.BED_TYPE_ADJUSTABLE_BED,
            None,
            new,
            device_name="star254205",
        )
        co._controller = live
        await live.async_discover_capabilities()
        return True

    with (
        patch.object(co, "async_ensure_connected", side_effect=reconnect) as connect,
        virtual_clock(),
    ):
        if motor_stop:
            await stop_motor()
        else:
            await co.async_stop_command()
    connect.assert_awaited_once()
    assert _writes(new) == _P2_STOP
    await co.async_shutdown()


@pytest.mark.parametrize(
    ("context", "value"),
    [(CONTROLLER_GESTURE_RELEASE, True), (MOVEMENT_RELEASE, True), (PAIRED_CLEANUP_STOP, {})],
)
async def test_disconnected_cleanup_never_reconnects_to_send_stop(hass, context, value):
    co, controller, client, _, _ = await _connected(hass, _data(), b"STAR")
    await controller.preset_flat()
    assert co.position_may_run
    await co.async_disconnect(reason="idle_timeout")
    client.write_gatt_char.reset_mock()
    token = context.set(value)
    try:
        with patch.object(co, "async_ensure_connected", AsyncMock()) as connect:
            assert not co.stop_opens_link
            with pytest.raises(BedNotConnectedError):
                await co.async_stop_command()
        connect.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
    finally:
        context.reset(token)
        await co.async_shutdown()


async def test_paired_stop_binds_before_waiting_for_connection_mode_transition(hass):
    left, _, old, _, _ = await _connected(hass, _data(), b"STAR")
    right, _, _, _, _ = await _connected(
        hass, {**_data(), "address": "AA:BB:CC:DD:EE:02"}, b"STAR"
    )
    entry = SimpleNamespace(data={const.CONF_PAIR_ID: "pair"})
    pair = PairedBedCoordinator(hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right})
    replacement = make_controller("star254205", manufacturer=b"STAR").client
    try:
        with patch.object(left, "async_ensure_connected", AsyncMock()) as connect:
            async with pair._connection_mode_transition_lock, left._command_lock:
                stop = asyncio.create_task(pair.async_stop_command(side=const.SIDE_LEFT))
                await asyncio.sleep(0)
                assert left.command_scheduler.has_pending_stop
                old.is_connected = False
                left._client = replacement
                left._position_connection_generation += 1
            with pytest.raises(PairedSideError):
                await stop
        connect.assert_not_awaited()
        old.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        left._client = None
        await pair.async_shutdown()


@pytest.mark.parametrize("active_cycle", (False, True), ids=("live-idle", "active-cycle"))
async def test_sequential_stop_both_finishes_on_the_live_link_before_cold_peer(hass, active_cycle):
    left, _, live_client, _, _ = await _connected(hass, _data(), b"STAR")
    right = AdjustableBedCoordinator(
        hass, entry_for(hass, {**_data(), "address": "AA:BB:CC:DD:EE:02"})
    )
    entry = entry_for(
        hass,
        {**_data(), const.CONF_PAIR_ID: "a471-sequential-stop", "address": "AA:BB:CC:DD:EE:03"},
    )
    pair = PairedBedCoordinator(
        hass,
        entry,
        {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    hass.config.components.add(const.DOMAIN)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = pair
    parent = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=pair.device_info
    )
    await async_register_services(hass)

    move_submitted = asyncio.Event()
    finish_move = asyncio.Event()
    stop_admitted = asyncio.Event()
    disconnect_started = asyncio.Event()
    frames_at_disconnect = []
    original_disconnect = left.async_disconnect
    admit = left.admit_stop_command
    cold_client = None
    left_move = "5a010410300201a5"

    async def write(_char, frame, **_kwargs):
        if frame.hex() == left_move:
            move_submitted.set()
            await finish_move.wait()

    def admit_live_stop(**kwargs):
        task = admit(**kwargs)
        stop_admitted.set()
        return task

    async def do_disconnect(reason, **kwargs):
        if reason == "sequential_switch":
            disconnect_started.set()
        return await original_disconnect(reason, **kwargs)

    async def disconnect_live_transport():
        frames_at_disconnect.extend(_writes(live_client))
        live_client.is_connected = False
        left._on_disconnect(live_client)

    async def reconnect_peer(**_kwargs):
        nonlocal cold_client
        assert not left.is_connected
        assert right.position_started_at is None
        _, cold_client, _, _ = await _attach_link(right, b"STAR")
        return True

    assert not right.is_connected and right.capability_controller is None
    live_client.write_gatt_char.side_effect = write
    live_client.disconnect.side_effect = disconnect_live_transport
    try:
        with (
            virtual_clock(),
            patch.object(left, "async_connect", AsyncMock(return_value=True)),
            patch.object(left, "admit_stop_command", side_effect=admit_live_stop),
            patch.object(left, "async_disconnect", side_effect=do_disconnect),
            patch.object(right, "async_ensure_connected", side_effect=reconnect_peer) as connect,
        ):
            moving = None
            if active_cycle:
                moving = asyncio.create_task(
                    pair.async_execute_controller_command(
                        lambda ctrl: ctrl.move_feet_up(), side=const.SIDE_LEFT, resource="motor:feet"
                    )
                )
                await asyncio.wait_for(move_submitted.wait(), 1)
            else:
                await left._command_lock.acquire()

            stop = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": parent.id}, blocking=True
                )
            )
            try:
                await asyncio.wait_for(stop_admitted.wait(), 1)
                if not active_cycle:
                    await asyncio.wait_for(disconnect_started.wait(), 1)
            finally:
                if active_cycle:
                    finish_move.set()
                else:
                    left._command_lock.release()
            if moving is not None:
                await moving
            await stop
            connect.assert_awaited_once()

        motion_and_release = [left_move] + _P2_STOP[:3] if active_cycle else []
        assert frames_at_disconnect == motion_and_release + _P2_STOP
        assert cold_client is not None and _writes(cold_client) == _P2_STOP
        assert not left.is_connected and not right.is_connected
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("recalled", [False, True], ids=["idle", "preset"])
async def test_p1_split_cold_stop_only_moves_a_motor_after_a_known_recall(hass, recalled):
    co, controller, _, _, _ = await _connected(hass, _data(), b"")
    frames = []

    async def write(_characteristic, frame, **_kwargs):
        frames.append(frame.hex())

    async def reconnect(**_kwargs):
        await _attach_link(co, b"", write=write)
        return True

    try:
        with virtual_clock():
            if recalled:
                await controller.preset_flat()
            await co.async_disconnect(reason="idle_timeout")
            with patch.object(co, "async_ensure_connected", side_effect=reconnect) as connect:
                await co.async_stop_command()
            connect.assert_awaited_once()
        interrupt = ["08020000000400000000"] if recalled else []
        assert frames == ["000b", "0204", *interrupt, *(["08020000000000000000"] * 3)]
    finally:
        await co.async_shutdown()


async def test_p1_split_interrupts_a_preset_only_for_explicit_stop(hass):
    co, controller, client, _, _ = await _connected(hass, _data(), b"")
    await controller.preset_flat()
    assert co.position_may_run
    client.write_gatt_char.reset_mock()
    token = CONTROLLER_GESTURE_RELEASE.set(True)
    try:
        with virtual_clock():
            await co.async_stop_command()
    finally:
        CONTROLLER_GESTURE_RELEASE.reset(token)
    assert _writes(client) == ["08020000000000000000"] * 3
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await co.async_stop_command()
    assert _writes(client) == ["08020000000400000000"] + ["08020000000000000000"] * 3
    await co.async_shutdown()


async def test_fixed_star_does_not_override_the_observed_table_for_auto(hass):
    data = {**_data(), const.CONF_PROTOCOL_VARIANT: "adjustable_bed_star_5a"}
    co, controller, *_ = await _connected(hass, data, b"other")
    try:
        assert controller.supports_massage_timer
        assert controller.capability_snapshot() == {"star_table": False}
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(("name", "old_product"), [("STAR252202", None), ("star254205", "bed")])
async def test_saved_routes_keep_legacy_controls_and_configure_offers_legacy(
    hass, name, old_product
):
    data = {const.CONF_BED_TYPE: const.BED_TYPE_ADJUSTABLE_BED, const.CONF_BLE_DEVICE_NAME: name}
    if old_product is not None:
        data[const.CONF_PRODUCT_TYPE] = old_product
    co, controller, client, _, _ = await _connected(hass, data, b"STAR")
    assert controller.layout == "legacy"
    assert controller.has_lumbar_support and controller.supports_massage
    assert _select_entities_for(hass, co) == []
    assert "save_zero_g" not in controller.held_control_options
    with raises_key("button_confirmation_required"):
        await controller.hold_control("save_zero_g", 6000)
    client.write_gatt_char.assert_not_awaited()
    flow = await hass.config_entries.options.async_init(co.entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "settings"}
    )
    fields = form_fields(form["data_schema"])
    marker = next(marker for marker in fields if marker.schema == const.CONF_PRODUCT_TYPE)
    assert marker_default(marker) == "legacy"
    assert set(options_of(fields[marker])) == {"legacy", "auto", "base", "massage"}
    await co.async_shutdown()


@pytest.mark.parametrize("new_report", (False, True))
async def test_latest_white_report_is_checked_again_at_the_writer(hass, new_report):
    co, controller, client, receive, _ = await _connected(hass, _data(), b"STAR")
    waiting = asyncio.Event()
    original_write = controller._write

    async def observe_wait(*args, **kwargs):
        waiting.set()
        await original_write(*args, **kwargs)

    with patch.object(controller, "_write", side_effect=observe_wait):
        async with controller._ble_lock:
            receive(None, _WHITE_REQUEST)
            operation = controller._white_task
            await asyncio.wait_for(waiting.wait(), 1)
            receive(None, _WHITE_CLEAR)
            if new_report:
                receive(None, _WHITE_REQUEST)
        await operation
    assert _writes(client) == (["5a010410308901a5", "5ab000a5"] if new_report else [])
    await co.async_shutdown()


async def test_new_white_request_received_after_submission_is_processed(hass):
    co, controller, client, receive, _ = await _connected(hass, _data(), b"STAR")
    reported = False

    async def report_after_submit(_char, frame, **_kwargs):
        nonlocal reported
        if frame.hex() == "5a010410308901a5" and not reported:
            reported = True
            receive(None, _WHITE_CLEAR)
            receive(None, _WHITE_REQUEST)

    client.write_gatt_char.side_effect = report_after_submit
    with virtual_clock():
        receive(None, _WHITE_REQUEST)
        await controller._white_task
    assert _writes(client) == ["5a010410308901a5", "5ab000a5"] * 2
    await co.async_shutdown()


async def test_real_stop_cancels_a_white_request_waiting_for_the_writer(hass):
    co, controller, client, receive, _ = await _connected(hass, _data(), b"STAR")
    waiting = asyncio.Event()
    original_write = controller._write
    cancelled = asyncio.Event()

    async def observe_wait(*args, **kwargs):
        waiting.set()
        try:
            await original_write(*args, **kwargs)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    with patch.object(controller, "_write", side_effect=observe_wait):
        async with controller._ble_lock:
            receive(None, _WHITE_REQUEST)
            operation = controller._white_task
            await asyncio.wait_for(waiting.wait(), 1)
            stop = co.admit_stop_command()
            await asyncio.wait_for(cancelled.wait(), 1)
        await asyncio.gather(operation, return_exceptions=True)
        await stop
    assert _writes(client) == _P2_STOP
    assert controller._white_request is None
    assert controller._white_task is None
    await co.async_shutdown()


async def test_massage_switch_clears_commanded_state_when_selecting_the_other_side(hass):
    co, _, client, _, _ = await _connected(hass, _data(), b"STAR")
    switch = next(
        entity
        for entity in _switch_entities_for(hass, co)
        if entity.unique_id.endswith("_adjustable_bed_massage")
    )
    select = next(
        entity
        for entity in _select_entities_for(hass, co)
        if entity.unique_id.endswith("_adjustable_bed_side")
    )
    switch.hass = select.hass = hass
    switch.async_write_ha_state = Mock()
    with virtual_clock():
        await switch.async_turn_on()
    assert switch.is_on is True
    assert _writes(client)[0] == "5a010410305201a5"
    await select.async_select_option("Left")
    assert switch.is_on is True
    await select.async_select_option("Right")
    assert switch.is_on is None
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await switch.async_turn_off()
    assert switch.is_on is False
    assert _writes(client)[0] == "5a010410306f02a5"
    await co.async_shutdown()


async def test_massage_handoff_rejects_delayed_reports_and_preserves_commanded_state(hass):
    co, _, old, receive_old, _ = await _connected(
        hass, _data(), b"STAR", mode=const.CONNECTION_MODE_RELEASE
    )
    switch = next(
        entity
        for entity in _switch_entities_for(hass, co)
        if entity.unique_id.endswith("_adjustable_bed_massage")
    )
    switch.hass = hass
    switch.async_write_ha_state = Mock()
    with virtual_clock():
        await switch.async_turn_on()
        receive_old(None, _WHITE_CLEAR)
        assert switch.is_on is True
        assert co.controller_state[MASSAGE_TIMER_MINUTES] is not None
        handoff = co._disconnect_timer
        assert handoff is not None
        assert handoff.when() - hass.loop.time() == pytest.approx(1.0, abs=0.1)
        co._cancel_disconnect_timer()
        await co._async_idle_disconnect()
        old.disconnect.assert_awaited_once()
        assert co.last_disconnect_reason == "idle_timeout"
        assert switch.is_on is True
        assert co.controller_state[MASSAGE_TIMER_MINUTES] is None

        controller, new, receive_new, _ = await _attach_link(co, b"STAR")
        receive_old(None, _WHITE_REQUEST)
        await asyncio.sleep(0)
        assert co.controller_state[MASSAGE_TIMER_MINUTES] is None
        assert controller._white_task is None
        assert switch.is_on is True
        new.write_gatt_char.assert_not_awaited()

        receive_new(None, _WHITE_REQUEST)
        await controller._white_task
        assert _writes(new) == ["5a010410308901a5", "5ab000a5"]
        assert co.controller_state[MASSAGE_TIMER_MINUTES] is not None
        new.is_connected = False
        co._on_disconnect(new)
        assert co.last_disconnect_reason == "unexpected"
        assert switch.is_on is None
        assert co.controller_state[MASSAGE_TIMER_MINUTES] is None
    await co.async_shutdown()


@pytest.mark.parametrize("on", (True, False), ids=("on", "off"))
@pytest.mark.parametrize("reconnect", (False, True), ids=("lost", "replacement"))
async def test_massage_query_completion_cannot_publish_from_an_ended_session(hass, on, reconnect):
    co, _, old, _, _ = await _connected(hass, _data(), b"STAR")
    switch = next(
        entity
        for entity in _switch_entities_for(hass, co)
        if entity.unique_id.endswith("_adjustable_bed_massage")
    )
    switch.hass = hass
    switch.async_write_ha_state = Mock()
    querying = asyncio.Event()
    finish_query = asyncio.Event()

    async def block_query(_char, frame, **_kwargs):
        if frame.hex() == "5ab000a5":
            querying.set()
            await finish_query.wait()

    try:
        with virtual_clock():
            await (switch.async_turn_off() if on else switch.async_turn_on())
            assert switch.is_on is (not on)
            old.write_gatt_char.reset_mock()
            old.write_gatt_char.side_effect = block_query
            operation = asyncio.create_task(switch.async_turn_on() if on else switch.async_turn_off())
            try:
                await asyncio.wait_for(querying.wait(), 1)
                old.is_connected = False
                co._on_disconnect(old)
                assert switch.is_on is None
                if reconnect:
                    await _attach_link(co, b"STAR")
            finally:
                finish_query.set()
            await operation
            assert switch.is_on is None
        key = "5a010410305201a5" if on else "5a010410306f01a5"
        assert _writes(old) == [key] * 2 + _P2_STOP[:2] + ["5ab000a5"]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("on", (True, False), ids=("on", "off"))
async def test_light_write_completion_cannot_publish_after_replacement(hass, on):
    co, _, old, _, _ = await _connected(hass, _data(), b"STAR")
    (light,) = _light_entities_for(hass, co)
    light.hass = hass
    light.async_write_ha_state = Mock()
    unsubscribe = co.register_controller_state_callback(light._handle_controller_state_update)
    target = "5a010410307301a5" if on else "5a010410307401a5"
    submitted = asyncio.Event()
    finish = asyncio.Event()

    async def write(_characteristic, frame, **_kwargs):
        if frame.hex() == target and _writes(old).count(target) == 2:
            submitted.set()
            await finish.wait()

    old.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            operation = asyncio.create_task(light.async_turn_on() if on else light.async_turn_off())
            try:
                await asyncio.wait_for(submitted.wait(), 1)
                old.is_connected = False
                co._on_disconnect(old)
                _, replacement, _, _ = await _attach_link(co, b"STAR")
            finally:
                finish.set()
            await operation
        assert _writes(old) == ["5a010410301f01a5", target, target]
        replacement.write_gatt_char.assert_not_awaited()
        assert light.is_on is None
        assert co.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    finally:
        unsubscribe()
        await co.async_shutdown()
