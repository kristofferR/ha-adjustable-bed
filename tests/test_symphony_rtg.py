"""Rooms To Go setup and controls through Home Assistant and a simulated receiver."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.services import async_register_services
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed, start_new_bed, suggested
from tests.hold_lease_wire import virtual_clock

ADDRESS = "AA:BB:CC:01:02:03"
NOW = datetime(2026, 12, 29, 7, 8, 9, tzinfo=UTC)
PLATFORMS = [
    Platform.COVER,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.SENSOR,
    Platform.MEDIA_PLAYER,
]
SONIC_REPLY = "2a000006810b00c869000003005902b004"
ALARM_REPLY = "a50c0e003e09071e0001"
STOPS = {
    "4": ["e6fe16000000000005"],
    "5": ["05020000000000"],
    "6": ["05020000000000"],
    "7": ["05020000000000"],
    "8": ["aa000001010400000000", "aa0000010200"],
    "9": ["aa000001010400000000", "aa0000010200"],
}
MOVES = {
    "4": (
        "e6fe16010000000004",
        "e6fe16020000000003",
        "e6fe16040000000001",
        "e6fe160800000000fd",
        "e6fe161000000000f5",
        "e6fe162000000000e5",
    ),
    "6": (
        "05020000000100",
        "05020000000200",
        "05020000000400",
        "05020000000800",
        "05020000001000",
        "05020000002000",
    ),
    "8": (
        "aa000001010401000000",
        "aa000001010402000000",
        "aa000001010404000000",
        "aa000001010408000000",
        "aa000001010410000000",
        "aa000001010420000000",
    ),
}
MOVES.update({"5": MOVES["6"], "7": MOVES["6"], "9": MOVES["8"]})
PRESETS = {
    "4": (
        "e6fe160000000800fd",
        "e6fe160010000000f5",
        "e6fe16008000000085",
        "e6fe16000001000004",
        "e6fe16000004000001",
    ),
    "6": ("05020800000000", "05020000100000", "05020000800000", "05020001000000", "05020004000000"),
    "8": ("aa000001030109", "aa000001030101", "aa000001030104", "aa000001030105", "aa000001030106"),
}
PRESETS.update({"5": PRESETS["6"], "7": PRESETS["6"], "9": PRESETS["8"]})
CLOCKS = {
    "4": ["e780017e0b1d070809d9"] * 2,
    "5": ["070426122902070809"],
    "6": ["07041a0b1d02070809"],
    "7": ["07041a0b1d02070809"],
    "8": ["aa00000301071a0c1d02070809"],
    "9": ["aa00000301071a0c1d02070809"],
}


async def finish_setup(hass, info, product, selector):
    info.device.name = info.name = "SMARTBED466"
    info.address = ADDRESS
    info.manufacturer_data = {}
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = info
    result = await start_new_bed(flow, "discovered", const.BED_TYPE_SYMPHONY, ADDRESS)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, "protocol_variant") == "6"
    assert suggested(result, "product_type") not in ("16", "17")
    rows = result["data_schema"].schema["product_type"].rows()
    label = f"Rooms To Go {'2950' if product == '16' else '4200'}"
    product_choice = next(name for name, value in rows.items() if value == product)
    assert product_choice.startswith(label)
    values = result["data_schema"]({"product_type": product_choice, "protocol_variant": selector})
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await finish_new_bed(
            flow,
            await flow.async_step_profile_questions(values),
            {"name": "Rooms To Go", "connection_mode": "idle"},
        )
    data = finish.call_args.args[0]
    assert data["product_type"] == product and data["protocol_variant"] == selector
    assert data["motor_count"] == (1 if product == "16" else 3)
    assert not reads_positions(data)
    return data


@pytest.mark.parametrize("selector", ("4", "5", "6", "7", "8", "9"))
@pytest.mark.parametrize("product", ("16", "17"))
async def test_configured_rtg_entities_and_actions(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_bluetooth_service_info,
    product,
    selector,
):
    await async_setup_component(hass, "homeassistant", {})
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=await finish_setup(hass, mock_bluetooth_service_info, product, selector),
    )
    entry.add_to_hass(hass)
    target = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = target
    hass.config.components.add(const.DOMAIN)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    _, layout = wire_inputs.case(f"symphony:{product}:{selector}")
    client = mock_bleak_client
    client.services = FakeServices(layout)
    subscription = AsyncMock()
    client.start_notify = subscription
    client.stop_notify = AsyncMock()
    client.read_gatt_char = AsyncMock(return_value=b"1.1.0")
    frames = []
    alarm_enabled = False

    async def write(char, payload, *, response):
        nonlocal alarm_enabled
        assert response and char.uuid == "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
        line = bytes(payload).hex()
        frames.append(line)
        if line.startswith(("ed8003", "0705")):
            alarm_enabled = line not in ("ed80030000000000000000000000008f", "070500000000000000")
        elif line in ("e180039b", "00c0", "2a0000068100"):
            callback = subscription.call_args.args[1]
            reply = (
                SONIC_REPLY
                if line == "2a0000068100"
                else ALARM_REPLY
                if alarm_enabled
                else "a50c0e00000000000001"
            )
            callback(char, bytearray.fromhex(reply))

    client.write_gatt_char = AsyncMock(side_effect=write)
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        assert await target.async_connect()
    controller = target.capability_controller
    assert controller is not None
    registry = er.async_get(hass)
    for spec in controller.controller_button_specs:
        registry.async_get_or_create(
            "button",
            const.DOMAIN,
            target.entity_unique_id(spec.key),
            config_entry=entry,
        )
    await async_register_services(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id,
        device_info=target.device_info,
    )

    def entity(domain, suffix):
        return registry.async_get_entity_id(domain, const.DOMAIN, target.entity_unique_id(suffix))

    async def invoke(domain, service, expected, **fields):
        frames.clear()
        await hass.services.async_call(domain, service, fields, blocking=True)
        assert frames == expected

    try:
        with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
            axes = ("head",) if product == "16" else ("head", "feet", "lumbar")
            for index, axis in enumerate(axes):
                cover = entity("cover", axis)
                assert cover
                await invoke(
                    "cover",
                    "open_cover",
                    [MOVES[selector][2 * index], *STOPS[selector]],
                    entity_id=cover,
                )
                await invoke(
                    "cover",
                    "close_cover",
                    [MOVES[selector][2 * index + 1], *STOPS[selector]],
                    entity_id=cover,
                )
            assert bool(entity("cover", "feet")) == (product == "17")
            presets = (
                "preset_flat",
                "preset_zero_g",
                "preset_anti_snore",
                "preset_memory_1",
                "preset_memory_2",
            )
            for index, preset in enumerate(presets):
                button = entity("button", preset)
                if product == "16" and index:
                    assert button is None
                else:
                    assert button
                    await invoke("button", "press", [PRESETS[selector][index]], entity_id=button)
            assert not entity("button", "program_memory_1")

            query = "e180039b" if selector == "4" else "00c0"
            week = 0xBE
            set_frame = {
                "4": "ed8003071ebe1c000000000000000090",
                "5": "0705be000730000101",
            }.get(selector, f"0705{week:02x}09071e000101")
            close_frame = (
                "ed80030000000000000000000000008f" if selector == "4" else "070500000000000000"
            )
            setup = [*CLOCKS[selector], query, query]
            if selector == "4":
                assert entity("button", "symphony_refresh") is None
                await invoke(
                    "button", "press", setup, entity_id=entity("button", "symphony_alarm_refresh")
                )
                await invoke(
                    "cover", "stop_cover", STOPS[selector], entity_id=entity("cover", "head")
                )
            await invoke(
                const.DOMAIN,
                "set_alarm",
                [*setup, set_frame, query, query],
                device_id=device.id,
                enabled=True,
                time="07:30:00",
                wake_action="flat",
                weekdays=["monday", "tuesday", "wednesday", "thursday", "friday"],
            )
            alarm_entity = entity("sensor", "symphony_alarm")
            alarm = hass.states.get(alarm_entity)
            assert alarm is not None and alarm.state == "7"
            assert alarm.attributes["symphony_alarm_minute"] == 30
            await invoke(
                const.DOMAIN,
                "set_alarm",
                [*setup, close_frame, query],
                device_id=device.id,
                enabled=False,
            )
            alarm = hass.states.get(alarm_entity)
            assert alarm is not None and alarm.state == "unknown"
            assert alarm.attributes["symphony_alarm_enabled"] is False

            async def press(control, expected):
                await invoke("button", "press", expected, entity_id=entity("button", control))

            if product == "17":
                light = "e6fe16000002000003" if selector == "4" else "05020002000000"
                await press("symphony_light_toggle", [light])
                if selector == "6":
                    reader, receive = subscription.call_args.args
                    receive(reader, bytearray.fromhex("a50b000002580302000000012c040800"))
                    timer = hass.states.get(entity("sensor", "symphony_massage"))
                    assert timer is not None and timer.state == "20"
                    assert timer.attributes["symphony_head_strength"] == 3
                    assert timer.attributes["symphony_foot_strength"] == 3
                elif selector == "4":
                    reader, receive = subscription.call_args.args
                    packet = bytearray.fromhex("f4fe16") + bytearray(19)
                    packet[11:13] = bytes((5, 7))
                    timer_entity = entity("sensor", "symphony_massage")
                    for index, wave in ((2, 4), (3, 4), (3, 2)):
                        packet[19], packet[21] = index, wave
                        receive(reader, packet)
                        timer = hass.states.get(timer_entity)
                        assert timer is not None and timer.state == str(index * 10)
                        assert timer.attributes["symphony_massage_wave"] == wave
                prefix = "bed_" if selector in ("8", "9") else ""
                expected = (
                    (
                        "e6fe160008000000fd",
                        "e6fe16000400000001",
                        "e6fe16000200000003",
                        "e6fe160000001000f5",
                    )
                    if selector == "4"
                    else ("05020000080000", "05020000040000", "05020000020000", "05021000000000")
                )
                reads = (
                    [] if selector == "4" else ["2a0000078100"] if selector == "9" else ["00b0"] * 2
                )
                for action, frame in zip(
                    ("head_strength", "foot_strength", "timer", "wave_next"), expected, strict=True
                ):
                    await press(f"symphony_massage_{prefix}{action}", [frame, *reads])
                switch = entity(
                    "switch",
                    "controller_switch_symphony_bed_massage"
                    if prefix
                    else "controller_switch_symphony_massage_running",
                )
                assert switch
                on_off = {
                    "4": ("e6fe16000100000004", "e6fe16000000020003"),
                    "8": ("aa000002010140", "aa000002010141"),
                    "9": ("aa000002010140", "aa000002010141"),
                }
                for action, frame in zip(
                    ("turn_on", "turn_off"),
                    on_off.get(selector, ("05020000010000", "05020200000000")),
                    strict=True,
                ):
                    await invoke(
                        "switch",
                        action,
                        [frame, *reads[:1], *STOPS[selector], *reads[1:]],
                        entity_id=switch,
                    )

            if selector in ("8", "9"):
                player = entity("media_player", "controller_media_player_symphony_speaker")
                assert player and hass.states.get(player).attributes["volume_level"] == 12 / 15
                await invoke(
                    "media_player",
                    "volume_set",
                    ["aa0000060402000c", "2a0000068100"],
                    entity_id=player,
                    volume_level=0.8,
                )
                frames.clear()
                with pytest.raises(ServiceValidationError):
                    await press("symphony_reset_speaker", [])
                assert not frames
                await invoke(
                    const.DOMAIN,
                    "press_confirmed",
                    ["aa00000609020001"] * 17,
                    entity_id=entity("button", "symphony_reset_speaker"),
                    confirmed=True,
                )
                reset = entity("button", "symphony_reset_speaker")
                child_mode = entity("switch", "controller_switch_symphony_child_mode")
                assert reset and child_mode
                for delay, expected_writes in ((0.1, []), (0.35, ["aa00000609020001"])):
                    frames.clear()
                    pending = asyncio.create_task(
                        hass.services.async_call(
                            const.DOMAIN,
                            "press_confirmed",
                            {"entity_id": reset, "confirmed": True},
                            blocking=True,
                        )
                    )
                    await asyncio.sleep(delay)
                    await hass.services.async_call(
                        "switch", "turn_on", {"entity_id": child_mode}, blocking=True
                    )
                    with pytest.raises(ValueError, match="local child mode is on"):
                        await pending
                    assert frames == expected_writes
                    await hass.services.async_call(
                        "switch", "turn_off", {"entity_id": child_mode}, blocking=True
                    )
    finally:
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        await target.async_shutdown()
