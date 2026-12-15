"""INTEX profiles through setup, the controller factory, entity actions and notifications."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds import intex as runtime
from custom_components.adjustable_bed.codec import intex as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_INTEX,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PRODUCT_TYPE,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import intex as app
from tests.hold_lease_wire import virtual_clock
from tests.intex_vectors import CLOCK, DISCOVERY, KEYS, PRESSURE, REPLAY, RX, SEQUENCES

ADDRESS = "AA:BB:CC:DD:EE:FF"
TOKENS = {"Simple": "AIRBED-01", "Bed": "AIRBED-10", "Medium": "MEDIUM"}


def _advertisement(ad, name):
    # As on Bleak, split the company id out of each manufacturer structure.
    packet = bytes.fromhex(ad)
    records = {}
    while packet and packet[0]:
        size = packet[0]
        if packet[1] == 255:
            records[int.from_bytes(packet[2:4], "little")] = packet[4 : size + 1]
        packet = packet[size + 1 :]
    return SimpleNamespace(
        name=name,
        device=SimpleNamespace(name=name, address=ADDRESS),
        address=ADDRESS,
        manufacturer_data=records,
        rssi=-120,
        service_uuids=[],
        connectable=True,
    )


@pytest.mark.parametrize("ad,name,expected", DISCOVERY)
def test_enrollment_uses_last_manufacturer_and_device_name(ad, name, expected):
    info = _advertisement(ad, name)
    assert app.identify(info) == TOKENS.get(expected)
    assert (detect_bed_type_detailed(info).bed_type == BED_TYPE_INTEX) == (expected in TOKENS)
    info.rssi = -121
    assert app.identify(info) is None


@pytest.mark.parametrize("ad,name,screen", DISCOVERY[:3])
@pytest.mark.parametrize("manual", (False, True))
async def test_profile_setup_pins_the_route_and_reconnects_by_address(
    hass, ad, name, screen, monkeypatch, manual
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    info = _advertisement(ad, name)
    lookup = Mock(return_value=info)
    if manual:
        monkeypatch.setattr(bluetooth, "async_last_service_info", lookup)
    else:
        flow._discovery_info = info
    flow._manual_data = {CONF_BED_TYPE: BED_TYPE_INTEX, CONF_ADDRESS: ADDRESS}
    form = await flow.async_step_profile_questions()
    if manual:
        lookup.assert_called_with(hass, ADDRESS, connectable=True)
    token = TOKENS[screen]
    schema = form.get("data_schema")
    assert schema and schema({}) == {CONF_PRODUCT_TYPE: token}
    assert config_flow._APP_SETUP_STEPS[BED_TYPE_INTEX] == "profile_questions"
    wrong = next(t for t in TOKENS.values() if t != token)
    result = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: wrong})
    assert result["errors"] == {CONF_PRODUCT_TYPE: "intex_receiver"}
    flow._async_finish_family_route = AsyncMock()
    await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: token})
    data = flow._manual_data
    assert data[CONF_PRODUCT_TYPE] == data[CONF_BLE_DEVICE_NAME] == token
    assert data["disable_angle_sensing"] and not data["has_massage"]
    assert standalone_only_app(BED_TYPE_INTEX) == "INTEX Air Mattress Remote"
    coordinator = Mock(hass=hass, entry=SimpleNamespace(data=data))
    for client in (None, SimpleNamespace(address=ADDRESS)):
        ctrl = await create_controller(coordinator, BED_TYPE_INTEX, None, client)
        assert isinstance(ctrl, runtime.IntexController)
        assert ctrl.profile.screen.name == screen.upper()
        assert not ctrl.supports_motor_control and not ctrl.supports_preset_flat
        assert ctrl.supports_clock_sync == (screen == "Medium")
        assert bool(ctrl.controller_number_specs) == (screen == "Medium")
        assert {"inflate", "deflate", "stop"} | (
            {"adjust"} if screen == "Simple" else set()
        ) == set(ctrl.held_control_options)
        assert ctrl.standard_button_hold_spec("stop").start_delay_ms == 1000
        for spec in ctrl.controller_button_specs:
            if spec.hold:
                assert spec.hold.start_delay_ms == 1000


@pytest.mark.parametrize("screen,key,held,expected", KEYS)
def test_key_vectors(screen, key, held, expected):
    assert app.PROFILES[TOKENS[screen]].frame(key, held=held).hex() == expected


@pytest.mark.parametrize("screen,side,value,expected", PRESSURE)
def test_pressure_vectors(screen, side, value, expected):
    channel = codec.Side.RIGHT if side == "R" else codec.Side.LEFT
    assert codec.pressure(codec.Screen[screen.upper()], channel, value).hex() == expected


@pytest.mark.parametrize("date,expected", CLOCK)
def test_clock_vectors(date, expected):
    assert codec.clock(datetime(*date)).hex() == expected


@pytest.mark.parametrize("screen,body,expected", REPLAY)
def test_replay_vectors(screen, body, expected):
    assert codec.checked(bytes.fromhex(body)).hex() == expected


class Pump:
    def __init__(self, screen):
        token = TOKENS[screen]
        self.writer = SimpleNamespace(
            uuid=codec.WRITE,
            handle=2,
            descriptors=[],
            properties=["write"] if screen == "Bed" else ["write", "write-without-response"],
        )
        self.notifier = SimpleNamespace(
            uuid=codec.NOTIFY,
            handle=4,
            descriptors=[
                SimpleNamespace(
                    uuid="00002902-0000-1000-8000-00805f9b34fb", characteristic_handle=4
                )
            ],
            properties=["notify"],
        )
        self.client = SimpleNamespace(
            is_connected=True,
            address=ADDRESS,
            services=[
                SimpleNamespace(uuid=codec.SERVICE, characteristics=[self.writer, self.notifier])
            ],
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
            write_gatt_char=AsyncMock(side_effect=self.write),
        )
        self.coordinator = Mock(
            spec=AdjustableBedCoordinator,
            client=self.client,
            address=ADDRESS,
            cancel_command=asyncio.Event(),
            connection_generation=1,
            entry=SimpleNamespace(data={CONF_PRODUCT_TYPE: token, CONF_BLE_DEVICE_NAME: token}),
            hass=SimpleNamespace(
                async_create_task=asyncio.create_task,
                async_add_import_executor_job=AsyncMock(return_value=runtime),
            ),
        )
        self.coordinator.handle_controller_state_updates.side_effect = self.update
        self.coordinator.async_execute_controller_command.side_effect = self.execute
        self.writes = []
        self.state = {}

    async def start(self):
        self.ctrl = await create_controller(self.coordinator, BED_TYPE_INTEX, None, self.client)
        self.buttons = {spec.key: spec for spec in self.ctrl.controller_button_specs}
        await self.ctrl.start_notify()
        self.origin = asyncio.get_running_loop().time()
        assert self.client.start_notify.await_args.args[0] is self.notifier
        assert not self.writes

    async def execute(self, operation, **kwargs):
        if kwargs["admit_if"]():
            await operation(self.ctrl)

    def update(self, *updates):
        self.state.update((u.key, u.value) for u in updates)

    async def press(self, name):
        await self.buttons["intex_" + name].press_fn(self.ctrl)

    def notify(self, data):
        char, callback = self.client.start_notify.await_args.args
        callback(char, bytearray.fromhex(data))

    def write(self, char, packet, *, response):
        assert char is self.writer and response == (self.writer.properties == ["write"])
        ms = round(1000 * (asyncio.get_running_loop().time() - self.origin))
        self.writes.append([ms, packet.hex()])


@pytest.mark.parametrize("screen,frame,decoded", RX)
async def test_status_and_automatic_replies(screen, frame, decoded, monkeypatch):
    monkeypatch.setattr(runtime.dt_util, "now", lambda: datetime(*CLOCK[0][0]))
    with virtual_clock():
        pump = Pump(screen)
        await pump.start()
        pump.notify(frame[:6])
        assert not pump.writes and runtime.ACTIVITY not in pump.state
        pump.notify(frame[6:])
        await asyncio.sleep(0.02)
        if isinstance(decoded, str):
            expected = {"time": [[10, CLOCK[0][1]]], "replay": [[10, "ff"]]}.get(decoded, [])
            assert pump.writes == expected
            return
        readings = {
            spec.key: pump.state[spec.state_key] for spec in pump.ctrl.controller_state_sensor_specs
        }
        actual = readings["intex_activity"]
        assert set(actual.split(", ")) == {
            k + (" (held)" if v == "long" else "")
            for k, v in decoded.items()
            if k in ("inflate", "deflate", "stop", "adjust")
        } or (actual == "idle" and not set(decoded) & {"inflate", "deflate", "stop", "adjust"})
        if screen == "Bed":
            assert [readings[f"intex_{s}_pressure"] for s in ("left", "right")] == decoded[
                "display"
            ]
            assert pump.state["left_active"] == ("L" in decoded)
            assert pump.state["right_active"] == ("R" in decoded)
            assert (
                pump.state[runtime.INDICATED]
                == {"L": "left", "R": "right", "none": "none"}[decoded["normal_bg"]]
            )
        if screen == "Medium":
            assert readings["intex_pressure"] == decoded["percent"]
            assert pump.state[runtime.BAND] == ("low", "medium", "high")[decoded["band"] - 1]


async def test_parser_drops_truncated_data_and_corrupt_frames_without_reusing_bytes():
    with virtual_clock():
        pump = Pump("Medium")
        await pump.start()
        good = RX[5][1]
        short = codec.checked(bytes.fromhex("ffff04f501")).hex()
        short_echo = codec.checked(bytes.fromhex("ffff04f5ee")).hex()
        pump.notify("00ff00ffff03ffff64" + good + RX[8][1] + good[:-2] + "00" + short + short_echo)
        await asyncio.sleep(0.1)
        assert pump.state[runtime.PRESSURE] == 61
        assert not pump.writes


@pytest.mark.parametrize("event,mode,changes,expected", SEQUENCES)
async def test_side_and_stop_sequences(event, mode, changes, expected):
    with virtual_clock():
        pump = Pump("Bed")
        await pump.start()
        pump.notify(RX[2][1])
        side = "left" if mode == "L" else "right"
        if mode != "normal":
            await pump.press(f"select_{side}")
            await pump.press(f"select_{side}")
            assert not pump.writes
        if event == "stop":
            await pump.ctrl.stop_all()
            assert pump.state[runtime.MODE] == "normal"
        elif event == "switch":
            await pump.press("select_right" if mode == "L" else "select_left")
        else:
            for change in changes:
                pump.origin = asyncio.get_running_loop().time()
                await pump.press(("increase_" if change == "+" else "decrease_") + side)
        await asyncio.sleep(3.2)
        assert pump.writes == [[offset + 10, frame] for offset, frame in expected]


async def test_switch_uses_edited_target_stop_uses_captured_actual_and_cancels_timer():
    with virtual_clock():
        pump = Pump("Bed")
        await pump.start()
        pump.notify(RX[2][1])
        await pump.press("increase_left")
        pump.notify(RX[4][1])
        assert pump.state["intex_left_pressure"] == 5 and pump.state["intex_left_target"] == 5
        await pump.press("select_right")
        await pump.press("decrease_right")
        assert pump.state["intex_right_target"] == 5 and pump.state["intex_right_pressure"] == 10
        await pump.ctrl.stop_all()
        await asyncio.sleep(4)
        assert [v for _, v in pump.writes] == [
            "888806f20ca12d1b",
            "888806f2011000e4",
            "888806f20ca264e2",
            "888806f2011000e4",
        ]
        assert pump.state["intex_right_target"] == 10


async def test_medium_number_confirm_retains_target_separately_from_pressure():
    with virtual_clock():
        pump = Pump("Medium")
        await pump.start()
        (number,) = pump.ctrl.controller_number_specs
        assert (number.native_min_value, number.native_max_value, number.native_step) == (
            0,
            100,
            10,
        )
        for screen, _, value, expected in PRESSURE:
            if screen == "Medium":
                await number.set_fn(pump.ctrl, value)
                assert pump.writes[-1][1] == expected
        with pytest.raises(ServiceValidationError):
            await number.set_fn(pump.ctrl, 35)
        pump.notify(RX[6][1])
        assert pump.state[runtime.PRESSURE] == 35 and pump.state[number.state_key] == 100
        assert pump.ctrl.persisted_app_state == {"slider": 100}
        restored = Pump("Medium")
        await restored.start()
        await restored.ctrl.stop_notify()
        restored.ctrl.restore_persisted_app_state(pump.ctrl.persisted_app_state)
        await restored.ctrl.start_notify()
        assert restored.state[runtime.TARGET] == 100
        assert not restored.writes


@pytest.mark.parametrize("screen", TOKENS)
async def test_retry_and_heartbeat_for_each_profile(screen):
    with virtual_clock():
        pump = Pump(screen)
        await pump.start()
        tap, held = [v for s, k, _, v in KEYS if s == screen and k == "inflate"]
        await pump.press("inflate")
        assert pump.writes == [[10, tap], [510, tap]]
        active = next(
            raw for s, raw, d in RX if s == screen and isinstance(d, dict) and "inflate" in d
        )
        asyncio.get_running_loop().call_later(0.3, pump.notify, active)
        await pump.ctrl.hold_control("inflate", 1200)
        assert pump.writes[2:] == [[520, held], [1520, held]]
        if screen == "Bed":
            await pump.press("inflate")
            assert pump.state["intex_left_target"] == pump.state["intex_right_target"] == 10


@pytest.mark.parametrize("screen", ("Simple", "Medium"))
async def test_replay_only_during_current_press_and_no_disabled_release_retry(screen):
    with virtual_clock():
        pump = Pump(screen)
        await pump.start()
        echo = next(raw for s, raw, d in RX if s == screen and d == "replay")
        loop = asyncio.get_running_loop()
        loop.call_later(0.2, pump.notify, echo)
        loop.call_later(0.3, pump.coordinator.cancel_command.set)
        await pump.ctrl.hold_control("deflate", 4000)
        pump.notify(echo)
        await asyncio.sleep(4)
        frame = next(v for s, k, h, v in KEYS if s == screen and k == "deflate" and h)
        assert pump.writes == [[10, frame], [210, frame]]


async def test_stale_callback_and_delayed_commands_never_move_to_a_new_link():
    with virtual_clock():
        pump = Pump("Bed")
        await pump.start()
        pump.notify(RX[2][1])
        await pump.press("increase_left")
        asyncio.get_running_loop().call_later(
            0.03, setattr, pump.coordinator, "connection_generation", 2
        )
        with pytest.raises(BedNotConnectedError):
            await pump.ctrl.stop_all()
        pump.notify(RX[4][1])
        await asyncio.sleep(4)
        assert pump.state["intex_right_pressure"] == 6
        assert pump.writes == [[60, "888806f20ca12325"]]


@pytest.mark.parametrize("screen", TOKENS)
async def test_home_assistant_controls_and_feedback(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    mock_config_entry_data,
    screen,
    monkeypatch,
):
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.const import DOMAIN
    from tests.test_tsi_rfp import Table

    for interval in (
        "SUBSCRIBE_DELAY",
        "WRITE_DELAY",
        "RETRY",
        "STOP_GAP",
        "DEBOUNCE",
        "STEP_DELAY",
    ):
        monkeypatch.setattr(app, interval, 0)
    token = TOKENS[screen]
    pump = Pump(screen)
    pump.client.services = Table(pump.client.services)
    pump.client.name = token
    pump.client.disconnect = AsyncMock(
        side_effect=lambda: setattr(pump.client, "is_connected", False)
    )
    mock_async_ble_device_from_address.return_value.name = token
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = pump.client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="INTEX",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_INTEX,
            CONF_PRODUCT_TYPE: token,
            CONF_BLE_DEVICE_NAME: token,
            "disable_angle_sensing": True,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entities = {
        item.unique_id.removeprefix(f"{ADDRESS}_"): item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.disabled_by is None
    }
    assert not pump.client.write_gatt_char.called
    pump.origin = asyncio.get_running_loop().time()
    assert "stop" in entities and "head_up" not in entities
    for name in ("inflate", "deflate", "stop", *(["adjust"] if screen == "Simple" else [])):
        key = "stop" if name == "stop" else f"intex_{name}"
        attrs = hass.states.get(entities[key]).attributes
        assert attrs["held_control"] == name and attrs["hold_start_delay_ms"] == 1000
        assert attrs["tap_before_hold"] and attrs["hold_lease_mode"] == "stream"
    pump.notify(next(raw for s, raw, d in RX if s == screen and isinstance(d, dict)))
    await hass.async_block_till_done()
    assert "inflate" in hass.states.get(entities["intex_activity"]).state
    if screen == "Medium":
        assert hass.states.get(entities["intex_pressure"]).state == "34"
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entities["controller_number_intex_target_pressure"], "value": 70},
            blocking=True,
        )
        assert pump.writes[-1][1] == "888806f50ca146fe"
        assert (
            float(hass.states.get(entities["controller_number_intex_target_pressure"]).state) == 70
        )
    else:
        button = "intex_adjust" if screen == "Simple" else "intex_increase_left"
        await hass.services.async_call(
            "button", "press", {"entity_id": entities[button]}, blocking=True
        )
        await hass.async_block_till_done()
        if screen == "Bed":
            assert hass.states.get(entities["intex_left_pressure"]).state == "4"
            assert hass.states.get(entities["intex_left_target"]).state == "5"
            assert pump.writes[-1][1] == "888806f20ca12d1b"
        else:
            assert pump.writes[-1][1] == "888806f1014000b5"
    await hass.services.async_call(
        "button", "press", {"entity_id": entities["stop"]}, blocking=True
    )
    assert pump.writes[-1][1] == next(
        v for s, k, h, v in KEYS if s == screen and k == "stop" and not h
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_wrong_link_and_split_gatt_roles_do_not_subscribe():
    with virtual_clock():
        pump = Pump("Bed")
        service = pump.client.services[0]
        pump.client.services.append(
            SimpleNamespace(uuid=codec.SERVICE, characteristics=[service.characteristics.pop()])
        )
        with pytest.raises(BedNotConnectedError):
            await pump.start()
        service.characteristics.extend(pump.client.services.pop().characteristics)
        pump.client.address = "00:11:22:33:44:55"
        with pytest.raises(BedNotConnectedError):
            await pump.start()
        pump.client.start_notify.assert_not_awaited()


async def test_retry_cannot_outlive_hold_or_restart_after_an_edit():
    with virtual_clock():
        pump = Pump("Bed")
        await pump.start()
        pump.notify(RX[2][1])
        await pump.press("increase_left")
        await pump.ctrl.hold_control("stop", 505)
        await asyncio.sleep(4)
        assert pump.writes == [[60, "888806f2012000d4"]]


async def test_empty_replay_is_bounded_and_failed_slider_write_is_not_saved():
    with virtual_clock():
        pump = Pump("Medium")
        await pump.start()
        echo = next(raw for s, raw, d in RX if s == "Medium" and d == "replay")
        pump.notify(echo + echo)
        await asyncio.sleep(0.1)
        assert pump.writes == [[10, "ff"]]
        pump.client.write_gatt_char.side_effect = TimeoutError
        with pytest.raises(TimeoutError):
            await pump.ctrl.set_pressure(50)
        assert pump.ctrl.persisted_app_state == {"slider": 0}
        assert pump.state[runtime.TARGET] == 0


async def test_retry_incomplete_advertisement_refreshes_the_selected_address(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    ad, name, _ = DISCOVERY[1]
    flow._discovery_info = _advertisement("", name)
    flow._manual_data = {CONF_BED_TYPE: BED_TYPE_INTEX, CONF_ADDRESS: ADDRESS}
    lookup = Mock(return_value=None)
    monkeypatch.setattr(bluetooth, "async_last_service_info", lookup)
    form = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: "AIRBED-10"})
    assert form["errors"] == {CONF_PRODUCT_TYPE: "intex_receiver"}
    lookup.return_value = _advertisement(ad, name)
    flow._async_finish_family_route = AsyncMock()
    await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: "AIRBED-10"})
    flow._async_finish_family_route.assert_awaited_once()
    assert flow._manual_data[CONF_BLE_DEVICE_NAME] == "AIRBED-10"


async def test_preempted_switch_only_finishes_its_stop():
    with virtual_clock():
        pump = Pump("Bed")
        await pump.start()
        pump.notify(RX[2][1])
        await pump.press("increase_left")
        async with pump.ctrl.ble_lock:
            switch = asyncio.create_task(pump.press("select_right"))
            await asyncio.sleep(0.03)
            pump.coordinator.cancel_command.set()
        await switch
        await asyncio.sleep(4)
        assert pump.writes == [[160, "888806f2011000e4"]]
