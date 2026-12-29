"""Symphony's independent product choice and selector-6 actions through HA."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles.symphony import change_light, soundwave_alarm
from custom_components.adjustable_bed.services import async_register_services
from scripts import wire_inputs
from scripts.wire_beds import Route
from scripts.wire_beds.symphony import build
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed, start_new_bed, suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_symphony_rtg import ADDRESS, NOW

# Ordered axes and the up masks. The down masks are exactly twice these values.
LAYOUTS = {
    "0": {"head": 1, "feet": 4, "lumbar": 16, "head_foot": 5},
    "1": {"head": 1, "feet": 4},
    "2": {"head": 1, "elevation": 64, "feet": 4},
    "3": {"head": 1, "feet": 4, "elevation": 64, "head_foot": 5},
    "4": {"head": 1, "feet": 4, "neck": 16, "elevation": 64},
    "5": {"head": 1, "feet": 4, "elevation": 64, "head_foot": 5},
    "6": {"head": 1, "feet": 4, "lumbar": 16, "elevation": 64},
    "8": {"head": 1, "feet": 4, "elevation": 64, "head_foot": 5},
    "9": {"head": 1, "feet": 4, "lumbar": 16, "elevation": 64},
    "10": {"head": 1, "feet": 4, "elevation": 64, "head_foot": 5},
    "11": {"head": 1, "feet": 4, "elevation": 64, "head_foot": 5},
    "12": {"head": 1, "feet": 4, "lumbar": 16, "elevation": 64},
    "13": {"head": 1, "feet": 4, "neck": 16, "lumbar": 64, "elevation": 0},
    "14": {"head": 1, "feet": 4, "head_foot": 5},
    "15": {"head": 16, "feet": 4, "elevation": 1, "head_foot": 20},
    "16": {"head": 1},
    "17": {"head": 1, "feet": 4, "lumbar": 16},
}
ALL_AXES = {"tilt", "head_foot_lift"}.union(*(axes.keys() for axes in LAYOUTS.values()))
PREMIER = {"3", "4", "8", "9"}
LEGACY_MASSAGE = PREMIER | {"0", "5", "6", "10", "11", "14", "15", "17"}
SOUNDWAVE = {"12", "13"}
LIGHT_QUERY = "2a0000048100"
WAVE_ALARM_QUERY = "2a000003810101"
WAVE_CLOCK = "aa00000301071a0c1d02070809"
P3_CLOCK = "07041a0b1d02070809"
P2_STOP = ["aa000001010400000000", "aa0000010200"]


def _p1(word: str, side: int) -> str:
    prefix = bytes.fromhex(f"e6fe16{word}{side:02x}")
    return f"{prefix.hex()}{(255 - sum(prefix)) & 255:02x}"


@pytest.fixture
async def setup_layout(
    hass, enable_custom_integrations, mock_coordinator_connected,
    mock_bleak_client, mock_bluetooth_service_info,
):
    await async_setup_component(hass, "homeassistant", {})
    entries = []

    async def setup(product, selector="6", side=0, *, intercept=None):
        flow = AdjustableBedConfigFlow()
        flow.hass, flow.context = hass, {}
        info = mock_bluetooth_service_info
        info.name = info.device.name = "SMARTBED466"
        info.address, info.manufacturer_data = ADDRESS, {}
        flow._discovery_info = info
        question = await start_new_bed(flow, "discovered", const.BED_TYPE_SYMPHONY, ADDRESS)
        assert question["step_id"] == "profile_questions"
        assert suggested(question, "protocol_variant") == "6"
        assert suggested(question, "product_type") in (None, "0")
        choices = question["data_schema"].schema["product_type"].rows()
        assert set(choices.values()) == set(LAYOUTS)
        label = next(key for key, value in choices.items() if value == product)
        values = question["data_schema"]({"product_type": label, "protocol_variant": selector})
        with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
            await finish_new_bed(
                flow, await flow.async_step_profile_questions(values),
                {"name": "Test bed", "connection_mode": "idle"},
            )
        data = finish.call_args.args[0]
        assert data["product_type"] == product and data["protocol_variant"] == selector
        assert data["motor_count"] == len(LAYOUTS[product]) - ("head_foot" in LAYOUTS[product])
        if side:
            data["symphony_side"] = "right" if side == 2 else "left"
        entry = MockConfigEntry(domain=const.DOMAIN, data=data)
        entry.add_to_hass(hass)
        target = AdjustableBedCoordinator(hass, entry)
        entries.append((entry, target))
        hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = target
        hass.config.components.add(const.DOMAIN)
        entry.mock_state(hass, ConfigEntryState.LOADED)

        _, layout = wire_inputs.case(f"symphony:{product}:6")
        recipe = build(Route(const.BED_TYPE_SYMPHONY, selector, "test", layout, data, {}))
        assert recipe is not None
        client = mock_bleak_client
        client.services = FakeServices(layout)
        client.read_gatt_char = AsyncMock(return_value=b"1.1.0")
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        writes = []

        def receive(packet):
            reader, callback = client.start_notify.call_args.args
            callback(reader, bytearray.fromhex(packet))

        async def write(char, payload, *, response):
            assert response and char.uuid == "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
            now = round(asyncio.get_running_loop().time() * 1000)
            frame = bytes(payload).hex()
            writes.append((now, frame))
            if intercept and await intercept(frame, receive, target):
                return
            recipe.bed.respond("write", char.uuid, bytes(payload), now, lambda _, data: receive(data.hex()))

        client.write_gatt_char = AsyncMock(side_effect=write)
        # The fake subscribes before HA's first write, just as the wire model does.
        client.start_notify.side_effect = lambda reader, _: recipe.bed.respond(
            "subscribe", reader.uuid, b"", 0, lambda *_: None,
        )
        assert await target.async_connect()
        controller = target.capability_controller
        assert controller is not None
        registry = er.async_get(hass)
        for spec in controller.controller_button_specs:
            registry.async_get_or_create(
                "button", const.DOMAIN, target.entity_unique_id(spec.key), config_entry=entry,
            )
        await async_register_services(hass)
        await hass.config_entries.async_forward_entry_setups(
            entry, [Platform.COVER, Platform.BUTTON, Platform.SWITCH, Platform.SENSOR, Platform.SELECT],
        )
        device = dr.async_get(hass).async_get_or_create_from_info(
            config_entry_id=entry.entry_id, device_info=target.device_info,
        )

        def entity(domain, key):
            return registry.async_get_entity_id(domain, const.DOMAIN, target.entity_unique_id(key))

        async def call(domain, service, **fields):
            writes.clear()
            start = round(asyncio.get_running_loop().time() * 1000)
            await hass.services.async_call(domain, service, fields, blocking=True)
            return [(at - start, packet) for at, packet in writes]

        return entity, call, receive, device.id, writes

    yield setup
    for entry, target in entries:
        await hass.config_entries.async_unload_platforms(
            entry, [Platform.COVER, Platform.BUTTON, Platform.SWITCH, Platform.SENSOR, Platform.SELECT],
        )
        await target.async_disconnect()


@pytest.mark.parametrize(("product", "side"), [
    *((key, 1 if key in ("10", "15") else 0) for key in LAYOUTS), ("10", 2), ("15", 2),
])
async def test_selector6_catalog_position_and_alarm(hass, setup_layout, product, side):
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, _, device, writes = await setup_layout(product, side=side)
        assert {key for key in ALL_AXES if entity("cover", key)} == set(LAYOUTS[product])
        stop = _p1("00000000", side) if product == "15" else f"050200000000{side:02x}"
        for axis, mask in LAYOUTS[product].items():
            if product == "15" and side == 2 and axis in ("head", "head_foot"):
                mask += 48
            for index, action in enumerate(("open_cover", "close_cover")):
                value = mask << index
                if product == "15":
                    expected = [_p1(f"{value:02x}000000", side), stop]
                elif product == "13" and axis == "elevation":
                    expected = [f"aa000001010400{index + 1:02x}0000", *P2_STOP, stop]
                else:
                    expected = [f"0502000000{value:02x}{side:02x}", stop]
                assert [packet for _, packet in await call("cover", action, entity_id=entity("cover", axis))] == expected

        flat = entity("button", "preset_flat")
        if product in SOUNDWAVE:
            assert await call("button", "press", entity_id=flat) == [(0, "aa000001030109")]
            save = entity("button", "program_memory_1")
            assert await call("button", "press", entity_id=save) == [(0, "aa000001050125")]
        elif product == "15":
            assert await call("button", "press", entity_id=flat) == [(0, _p1("00000008", side)), (100, stop)]
        else:
            expected = [(0, f"050208000000{side:02x}")]
            if product not in ("16", "17"):
                expected.append((100, stop))
            assert await call("button", "press", entity_id=flat) == expected
        assert bool(entity("button", "program_memory_1")) == (product in SOUNDWAVE)
        assert bool(entity("button", "preset_zero_g")) == (product != "16")
        assert bool(entity("button", "preset_memory_2")) == (product not in ("1", "16"))
        massage = entity("switch", "controller_switch_symphony_massage_running")
        assert bool(massage) == (product in LEGACY_MASSAGE)
        if massage:
            pressed = _p1("00010000", side) if product == "15" else f"050200000100{side:02x}"
            release = "05020000000000" if product == "10" else stop
            assert await call("switch", "turn_on", entity_id=massage) == [
                (0, pressed), (0, "00b0"),
                (100, "00b0" if product in PREMIER else release), (300, "00b0"),
            ]
            assert hass.states.get(massage).state == "on"
            off = _p1("00000002", side) if product == "15" else f"050202000000{side:02x}"
            assert await call("switch", "turn_off", entity_id=massage) == [
                (0, off), (0, "00b0"),
                *([] if product in PREMIER else [(100, release)]), (300, "00b0"),
            ]
            assert hass.states.get(massage).state == "off"
            timer = entity("button", "symphony_massage_timer")
            timer_write = _p1("00020000", side) if product == "15" else f"050200000200{side:02x}"
            assert await call("button", "press", entity_id=timer) == [
                (0, timer_write), (0, "00b0"), (300, "00b0"),
            ]
        assert not entity("switch", "controller_switch_symphony_sonic")
        assert not entity("button", "symphony_previous_track")
        toggle = entity("button", "symphony_light_toggle")
        assert bool(toggle) == (product not in ("2", "12", "13", "16"))
        if toggle:
            assert await call("button", "press", entity_id=toggle) == [(0, "05020002000000")]

        alarm = entity("button", "symphony_alarm_refresh")
        entry = [(0, WAVE_CLOCK), (0, WAVE_ALARM_QUERY)] if product in SOUNDWAVE else [
            (200, P3_CLOCK), (300, "00c0"), (400, "00c0"),
        ]
        assert await call("button", "press", entity_id=alarm) == entry
        wake_action = "memory_1" if product in PREMIER | {"2"} else "flat"
        writes = await call(const.DOMAIN, "set_alarm", device_id=device, enabled=True,
                            time="07:30:00", wake_action=wake_action, weekdays=["monday"])
        assert writes[:len(entry)] == entry
        if product in SOUNDWAVE:
            assert writes[len(entry):] == [(0, "aa000003020701820901071e00"), (0, WAVE_ALARM_QUERY)]
        elif product != "15":
            mode = 5 if wake_action == "memory_1" else 9
            assert writes[len(entry):] == [
                (400, f"070582{mode:02x}071e0001{side or 1:02x}"), (700, "00c0"), (700, "00c0"),
            ]
        else:
            at, packet = writes[len(entry)]
            alarm_table = bytes.fromhex(packet)
            start = 3 + side * 4
            assert at == 400 and alarm_table[start:start + 4] == bytes.fromhex("071e821c")
            assert writes[-2:] == [(500, "00c0"), (700, "00c0")]
        if product not in SOUNDWAVE:
            assert hass.states.get(entity("sensor", "symphony_alarm")).attributes["symphony_alarm_minute"] == 30


@pytest.mark.parametrize("product", sorted(SOUNDWAVE))
@pytest.mark.parametrize("selector", ("6", "8", "9"))
async def test_soundwave_feedback_gate_and_change_buttons(hass, setup_layout, product, selector):
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, receive, device, writes = await setup_layout(product, selector)
        light = entity("switch", "controller_switch_symphony_light")
        color = entity("select", "controller_select_symphony_light_color")
        change_color = entity("button", "symphony_light_change_color")
        change_level = entity("button", "symphony_light_change_brightness")
        receive("2a0000048106020400000028")
        assert hass.states.get(color).state == ("unknown" if selector == "6" else "yellow")
        assert await call("button", "press", entity_id=change_color) == [
            (0, "aa0000040105020100000014" if selector == "6" else "aa0000040105020500000028"),
            (0, LIGHT_QUERY),
        ]
        # Refresh with the same literal to distinguish the two Change callbacks.
        receive("2a0000048106020400000028")
        assert await call("button", "press", entity_id=change_level) == [
            (0, "aa0000040105020100000014" if selector == "6" else "aa0000040105020400000032"),
            (0, LIGHT_QUERY),
        ]
        for _ in range(2):
            assert await call("switch", "turn_on", entity_id=light) == [(0, "aa00000401050001"), (0, LIGHT_QUERY)]
        if selector == "6":
            # Even valid records from the fixed query never reach selector 6's cache.
            receive("2a000003810701820901071e00")
            with pytest.raises(ServiceValidationError):
                await call("switch", "turn_off", entity_id=light)
            assert not writes
            with pytest.raises(ServiceValidationError):
                await call(const.DOMAIN, "set_alarm", enabled=False, device_id=device)
            assert writes[-2:] == [(writes[0][0], WAVE_CLOCK), (writes[0][0], WAVE_ALARM_QUERY)]
            for _ in range(2):
                assert await call(
                    const.DOMAIN, "set_alarm", enabled=True, device_id=device,
                    time="07:30:00", wake_action="flat", weekdays=["monday"],
                ) == [
                    (0, WAVE_CLOCK), (0, WAVE_ALARM_QUERY),
                    (0, "aa000003020701820901071e00"), (0, WAVE_ALARM_QUERY),
                ]
            assert await call(const.DOMAIN, "symphony_set_light", device_id=device, color=7, brightness=80) == [
                (0, "aa0000040105020700000050"), (0, LIGHT_QUERY),
            ]
        else:
            assert await call("switch", "turn_off", entity_id=light) == [(0, "aa00000401050000"), (0, LIGHT_QUERY)]
            assert hass.states.get(light).state == "off"
            await call(const.DOMAIN, "set_alarm", enabled=True, device_id=device, time="07:30:00", wake_action="flat")
            assert await call(const.DOMAIN, "set_alarm", enabled=False, device_id=device) == [
                (0, WAVE_CLOCK), (0, WAVE_ALARM_QUERY), (0, "aa000003020701000000000000"),
                (0, WAVE_ALARM_QUERY),
            ]


@pytest.mark.parametrize(("color", "level", "action", "literal"), [
    (0, 0, "color", "aa0000040105020100000014"),
    (0, 0, "brightness", "aa0000040105020100000014"),
    (4, 40, "color", "aa0000040105020500000028"),
    (4, 40, "brightness", "aa0000040105020400000032"),
    (7, 80, "color", "aa0000040105020100000050"),
    (7, 80, "brightness", "aa0000040105020700000014"),
    (255, 255, "color", "aa0000040105020100000050"),
    (255, 255, "brightness", "aa0000040105020700000014"),
])
def test_soundwave_change_literal(color, level, action, literal):
    assert change_light(color, level, change=action).hex() == literal


@pytest.mark.parametrize(("index", "mode"), [(0, "09"), (1, "01"), (9, "09"), (10, "01")])
def test_soundwave_alarm_builder_wraps_the_mode(index, mode):
    assert soundwave_alarm(23, 59, 128, index).hex() == f"aa00000302070180{mode}01173b00"


@pytest.mark.parametrize(("product", "selector"), [("12", "8"), ("13", "9")])
@pytest.mark.parametrize("setting", ("light", "alarm"))
async def test_soundwave_off_uses_a_fresh_delayed_report(setup_layout, product, selector, setting):
    query, frame, cached, fresh = {
        "light": (LIGHT_QUERY, "aa00000401050000", "2a0000048106020000000000", "2a0000048106020400000028"),
        "alarm": (WAVE_ALARM_QUERY, "aa000003020701000000000000", "2a000003810701000000000000", "2a000003810701820901071e00"),
    }[setting]
    pending = []
    requested = False

    async def intercept(packet, receive, _target):
        if not requested or packet != query or pending:
            return False

        async def reply():
            await asyncio.sleep(0.06)
            receive(fresh)

        pending.append(asyncio.create_task(reply()))
        return True

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, receive, device, _ = await setup_layout(product, selector, intercept=intercept)
        receive(cached)
        requested = True
        try:
            if setting == "light":
                light = entity("switch", "controller_switch_symphony_light")
                writes = await call("switch", "turn_off", entity_id=light)
                assert writes == [(0, query), (60, frame), (60, query)]
            else:
                writes = await call(const.DOMAIN, "set_alarm", device_id=device, enabled=False)
                assert writes == [(0, WAVE_CLOCK), (0, query), (60, frame), (60, query)]
        finally:
            await asyncio.gather(*pending)


@pytest.mark.parametrize("selector", ("8", "9"))
@pytest.mark.parametrize(("change", "expected"), (
    ("off", None),
    ("color", "aa000004010502060000003c"),
    ("brightness", "aa0000040105020500000046"),
))
async def test_queued_light_uses_feedback_at_gatt_dispatch(setup_layout, monkeypatch, selector, change, expected):
    coordinator = None

    async def remember(_frame, _receive, target):
        nonlocal coordinator
        coordinator = target
        return False

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, receive, _, writes = await setup_layout("13", selector, intercept=remember)
        assert coordinator is not None
        lane = coordinator.capability_controller.ble_lock
        receive("2a0000048106020400000028")
        queued = asyncio.Event()
        acquire = lane.acquire

        async def watch():
            queued.set()
            return await acquire()

        async with lane:
            monkeypatch.setattr(lane, "acquire", watch)
            if change == "off":
                action = call("switch", "turn_off", entity_id=entity("switch", "controller_switch_symphony_light"))
            else:
                action = call("button", "press", entity_id=entity("button", f"symphony_light_change_{change}"))
            task = asyncio.create_task(action)
            async with asyncio.timeout(2):
                await queued.wait()
            receive("2a0000048106020000000000" if change == "off" else "2a000004810602050000003c")
        if expected is None:
            with pytest.raises(ServiceValidationError):
                await task
            assert not writes
        else:
            assert await task == [(0, expected), (0, LIGHT_QUERY)]


async def test_single_light_setting_preserves_feedback_after_query(setup_layout, monkeypatch):
    coordinator = None

    async def reply(frame, receive, target):
        nonlocal coordinator
        coordinator = target
        if frame == LIGHT_QUERY:
            receive("2a0000048106020400000028")
            return True
        return False

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, receive, _, writes = await setup_layout("13", "9", intercept=reply)
        color = entity("select", "controller_select_symphony_light_color")
        lane = coordinator.capability_controller.ble_lock
        acquire = lane.acquire

        async def update_before_write():
            if [frame for _, frame in writes] == [LIGHT_QUERY]:
                receive("2a000004810602050000003c")
            return await acquire()

        monkeypatch.setattr(lane, "acquire", update_before_write)
        assert await call("select", "select_option", entity_id=color, option="orange") == [
            (0, LIGHT_QUERY), (0, "aa000004010502030000003c"), (0, LIGHT_QUERY),
        ]


@pytest.mark.parametrize("product", ("5", "10", "15", "17"))
async def test_massage_toggle_reports_loss_of_its_release_link(setup_layout, product):
    async def replace_link(frame, _receive, target):
        if frame not in ("05020000010000", "05020000010001", "e6fe16000100000103"):
            return False
        controller = target.capability_controller
        controller.on_disconnect()
        await controller.start_notify()
        return True

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, _, _, writes = await setup_layout(product, intercept=replace_link)
        with pytest.raises(HomeAssistantError):
            await call("switch", "turn_on", entity_id=entity("switch", "controller_switch_symphony_massage_running"))
        assert len(writes) == 1


async def test_split_alarm_partial_left_report_keeps_complete_peer(hass, setup_layout):
    full = "a50c0e008105080a0001008205070b0001"
    partial_left = "a50c0e008105092a0001008205070b"

    async def report(frame, receive, _target):
        if frame != "00c0":
            return False
        receive(full)
        receive(partial_left)
        return True

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, call, _, device, _ = await setup_layout("10", side=1, intercept=report)
        writes = await call(const.DOMAIN, "set_alarm", device_id=device, enabled=True, time="07:30:00", wake_action="flat", weekdays=["monday"])
        assert (400, "07058209071e000101") in writes
        alarm = hass.states.get(entity("sensor", "symphony_alarm"))
        assert alarm.state == "9" and alarm.attributes["symphony_alarm_minute"] == 42


@pytest.mark.parametrize("product", ("0", "3", "10", "14", "15"))
async def test_short_selector6_massage_report_can_be_followed_by_a_full_report(hass, setup_layout, product):
    async def silence_startup_massage(frame, _receive, _target):
        return frame == "00b0"

    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=NOW):
        entity, _, receive, _, _ = await setup_layout(product, side=2, intercept=silence_startup_massage)
        switch = entity("switch", "controller_switch_symphony_massage_running")
        receive("a50b00000000000000000002580302")
        assert hass.states.get(switch).state == "on"
        receive("a50b0000025803030000000000000000")
        assert hass.states.get(switch).state == "off"
