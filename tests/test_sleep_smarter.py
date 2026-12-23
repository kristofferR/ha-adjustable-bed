"""Sleep Smarter (Ormatek): discovery, setup, every control's frames and its safety rules."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.sleep_smarter import FIRMWARE, WAVE
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import sleep_smarter as codec
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import sleep_smarter as app
from custom_components.adjustable_bed.services import handle_save_preset
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete
from tests.hold_lease_wire import virtual_clock
from tests.sleep_smarter_vectors import CLOCKS, FRAMES
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_SLEEP_SMARTER
NAMES = {frame: name for name, frame in FRAMES.items()}
F1A0 = "0000f1a0-0000-1000-8000-00805f9b34fb"


def test_codec_reproduces_every_frozen_frame():
    encoded = {
        **app.MOTIONS,
        "stop": codec.STOP,
        "cancel": codec.auto_mode(0),
        **{name: codec.auto_mode(mode) for name, mode in app.PRESETS.items()},
        "favorite": codec.recall(app.FAVORITE),
        "store": codec.store(app.FAVORITE),
        "light_off": codec.light(False),
        "light_on": codec.light(True),
        "massage_off": codec.massage(False),
        "massage_on": codec.massage(True),
        **{f"timer_{minutes}": codec.massage_timer(step) for minutes, step in app.TIMERS.items()},
        **{f"wave_{wave}": codec.massage_wave(wave) for wave in range(4)},
        **{f"head_{level}": codec.massage_head(level) for level in range(4)},
        **{f"feet_{level}": codec.massage_feet(level) for level in range(4)},
    }
    assert encoded == FRAMES
    assert {now: codec.clock(now) for now in CLOCKS} == CLOCKS


@pytest.mark.parametrize(
    ("raw", "version"),
    [(b"V123456", "V123456"), (b"ATR V1", None), (b"AXTCDV", None), (b"ATCAV", None), (b"1.0", None)],
)
def test_only_text_the_app_takes_for_a_version_is_one(raw, version):
    assert codec.parse_firmware(raw) == version


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("APEX BLE Bedding", True),
        ("apex ble bedding", False),
        ("APEX BLE Bedding 2", False),
        ("APEX", False),
        ("Ormatek", False),
    ],
)
def test_only_the_exact_name_is_this_bed(sighting, name, found):
    result = detect_new_bed(sighting(name, F1A0))
    assert (result.bed_type == BED) is found
    assert not found or result.confidence >= 0.8 and not result.ambiguous_types


def _client(layout="sleep_smarter"):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(return_value=bytearray(b"V1.0.7")),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def test_a_discovered_bed_is_set_up_without_questions(hass, enable_custom_integrations, sighting):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(app.NAME, F1A0)
        )
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                assert result["type"] is FlowResultType.FORM and result["step_id"] != "profile_questions"
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_MOTOR_COUNT] == 2 and data[const.CONF_HAS_MASSAGE] is True


@pytest.fixture
async def link(hass):
    coordinators: list[AdjustableBedCoordinator] = []

    async def connect(client, *, startup=False):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
        })
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, BED, None, client)
        with virtual_clock():
            await coordinator._controller.async_on_connect(SimpleNamespace(
                client=client, is_current=lambda: coordinator.client is client,
                async_start_notify=coordinator.async_start_notify,
            ))
        coordinator._link_ready = True
        coordinator.async_ensure_connected = AsyncMock(return_value=True)
        if not startup:
            client.write_gatt_char.reset_mock()
            coordinator._controller._next_write_at = 0.0
        return coordinator

    try:
        yield connect
    finally:
        for coordinator in coordinators:
            await close(coordinator)


def _writes(client):
    return [NAMES.get(call.args[1], call.args[1]) for call in client.write_gatt_char.await_args_list]


async def test_every_control_is_an_entity_that_sends_the_apps_sequence():
    drive = await entity_sends(scenario(BED))
    assert not drive.failures
    sent: dict[str, list] = {}
    for send in drive.sends:
        sent.setdefault(send.source, []).append(NAMES.get(send.payload, send.payload))
    expected = {
        "cover:head:open": ["head_up", "stop"],
        "cover:head:close": ["head_down", "stop"],
        "cover:feet:open": ["feet_up", "stop"],
        "cover:feet:close": ["feet_down", "stop"],
        "button:preset_flat:press": ["cancel", "flat"],
        "button:preset_zero_g:press": ["cancel", "zero_g"],
        "button:preset_tv:press": ["cancel", "tv"],
        "button:preset_quiet_sleep:press": ["cancel", "quiet_sleep"],
        "button:preset_memory_1:press": ["favorite"],
        "button:program_memory_1:press": ["store"],
        "button:stop:press": ["stop", "cancel"],
        "switch:controller_switch_massage:off": ["massage_off"],
        "switch:controller_switch_massage:on": ["massage_on"],
    }
    assert {source: sent.get(source) for source in expected} == expected
    # Whatever the shared light, number and select entities are asked, every frame is reached.
    assert set(FRAMES) <= {name for names in sent.values() for name in names if isinstance(name, str)}


async def test_startup_sets_the_clock_reads_the_firmware_and_subscribes(link):
    client = _client()
    times: list[tuple[str, float]] = []

    def record(action, result=None):
        async def run(*_args, **_kwargs):
            times.append((action, asyncio.get_running_loop().time()))
            return result

        return run

    client.write_gatt_char.side_effect = record("clock")
    client.read_gatt_char.side_effect = record("firmware", bytearray(b"V1.0.7"))
    client.start_notify.side_effect = record("subscribe")
    now = datetime(2026, 12, 23, 7, 5, 9, tzinfo=dt_util.get_default_time_zone())
    with patch.object(dt_util, "now", return_value=now):
        coordinator = await link(client, startup=True)
    assert _writes(client) == [CLOCKS[now.replace(tzinfo=None)]]
    assert [action for action, _ in times] == ["clock", "firmware", "subscribe"]
    assert [later[1] - earlier[1] for earlier, later in zip(times, times[1:], strict=False)] == (
        pytest.approx([0.2, 0.2])
    )
    assert coordinator.controller_state[FIRMWARE] == "V1.0.7"
    # The status is kept for support, and changes nothing the user sees.
    before = dict(coordinator.controller_state)
    client.start_notify.await_args.args[1](None, bytearray(b"ATR\x01\x02"))
    assert coordinator.controller.protocol_diagnostics["status"] == b"ATR\x01\x02".hex()
    assert dict(coordinator.controller_state) == before


@pytest.mark.parametrize("broken", ["read_gatt_char", "start_notify"])
async def test_the_bed_works_without_its_version_or_status(link, broken):
    client = _client()
    getattr(client, broken).side_effect = BleakError("not offered")
    coordinator = await link(client)
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    assert _writes(client) == ["cancel", "flat"]


async def test_a_device_without_the_control_service_is_refused(link):
    with pytest.raises(BedNotConnectedError):
        await link(_client("neuma"))


@pytest.mark.parametrize(
    ("end", "sent"),
    [
        ("release", ["head_up", "stop"]),
        ("expire", ["head_up", "stop"]),
        # Stop also cancels a preset that ran before the hold.
        ("stop", ["head_up", "stop", "cancel"]),
    ],
)
async def test_a_hold_sends_one_start_and_one_stop(link, end, sent):
    client = _client()
    coordinator = await link(client)
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=2)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("head_up", 1000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(1)
        assert _writes(client) == ["head_up"]  # Nothing repeats while it is held.
        if end == "stop":
            await coordinator.async_stop_command()
        elif end == "release":
            await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
    assert _writes(client) == sent


async def test_stop_and_a_new_command_wait_out_the_apps_pause(link):
    client = _client()
    coordinator = await link(client)
    times: list[float] = []
    client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(asyncio.get_running_loop().time())
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_feet_up())
        )
        await asyncio.sleep(0.05)
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        await asyncio.gather(move, return_exceptions=True)
    assert _writes(client) == ["feet_up", "stop", "cancel", "flat"]
    assert all(b - a >= 0.2 - 1e-9 for a, b in zip(times, times[1:], strict=False))


async def test_stop_ends_a_preset_that_is_already_running(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_tv())
        await coordinator.async_stop_command()
    assert _writes(client) == ["cancel", "tv", "stop", "cancel"]


async def test_a_stop_between_two_frames_holds_back_the_preset(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        preset = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        )
        await asyncio.sleep(0.1)
        await coordinator.async_stop_command()
        await asyncio.gather(preset, return_exceptions=True)
    assert _writes(client) == ["cancel", "stop", "cancel"]


async def test_a_lost_link_never_resends_the_start(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.hold_control("head_up", 5000))
        )
        await asyncio.sleep(0.5)
        coordinator._client = _client()
        with pytest.raises(BedNotConnectedError, match="received Stop"):
            await asyncio.wait_for(move, 10)
    assert _writes(client) == ["head_up"]
    assert _writes(coordinator._client) == []


async def test_a_stalled_start_does_not_hold_back_the_stop_frame(link):
    client = _client()
    coordinator = await link(client)
    times: list[float] = []

    async def write(*_args, **_kwargs):
        times.append(asyncio.get_running_loop().time())
        if len(times) == 1:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises((TimeoutError, HomeAssistantError)):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    assert _writes(client) == ["head_up", "stop"] and times[1] - times[0] <= 2.2


@pytest.mark.parametrize("refusals", [2, 3])
async def test_a_refused_stop_is_tried_three_times(link, refusals):
    client = _client()
    coordinator = await link(client)
    starts: list[float] = []
    ends: list[float] = []

    async def write(*_args, **_kwargs):
        loop = asyncio.get_running_loop()
        starts.append(loop.time())
        try:
            if 1 < len(starts) <= 1 + refusals:
                await asyncio.sleep(0.3)  # A slow failure still gets the whole pause.
                raise BleakError("refused")
        finally:
            ends.append(loop.time())

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
        if refusals == app.STOP_ATTEMPTS:
            with pytest.raises(BedNotConnectedError, match="received Stop"):
                await move
        else:
            await move
    assert _writes(client) == ["head_up", *["stop"] * 3]
    assert all(start - end >= 0.2 - 1e-9 for end, start in zip(ends, starts[1:], strict=False))


@pytest.mark.parametrize("duration", [0, 10_001, True])
async def test_a_hold_outside_the_ceiling_is_refused(link, duration):
    client = _client()
    coordinator = await link(client)
    with pytest.raises(ServiceValidationError):
        await coordinator.controller.hold_control("head_up", duration)
    assert _writes(client) == []


async def test_the_card_waits_as_long_as_the_app_before_it_starts_a_motor(link):
    coordinator = await link(_client())
    for spec in coordinator.controller.motor_control_specs:
        attributes = AdjustableBedCover(coordinator, _build_cover_description(spec)).extra_state_attributes
        assert attributes["hold_start_delay_ms"] == 200
        assert attributes["held_stop_scope"] == "side" and attributes["hold_lease_mode"] == "latched"


async def test_saving_the_favorite_asks_first(hass, link):
    client = _client()
    coordinator = await link(client)
    spec = next(s for s in coordinator.controller.controller_button_specs if s.key == "program_memory_1")
    button = ControllerActionButton(coordinator, spec)
    button.hass = hass
    call = SimpleNamespace(hass=hass, data={"device_id": ["bed"], "preset": 1})
    with (
        virtual_clock(),
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, "both")], []),
        ),
    ):
        for unconfirmed in (button.async_press(), handle_save_preset(call)):
            with pytest.raises(ServiceValidationError, match="Confirm"):
                await unconfirmed
        assert _writes(client) == []
        assert button.extra_state_attributes["requires_confirmation"] is True
        await button.async_press_confirmed(True)
        call.data["confirmed"] = True
        await handle_save_preset(call)
    assert _writes(client) == ["store", "store"]


async def test_a_timer_resends_the_wave_and_levels_that_were_chosen(link):
    client = _client()
    coordinator = await link(client)
    controller, state = coordinator.controller, coordinator.controller_state
    head, feet = massage_intensity("head"), massage_intensity("foot")

    async def run(action):
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            controller._next_write_at = 0.0
            await coordinator.async_execute_controller_command(action)
        return _writes(client)

    # Nothing chosen yet: the app falls back to the highest levels, without a wave.
    assert await run(lambda ctrl: ctrl.set_massage_timer(10)) == [
        "massage_off", "timer_10", "massage_off", "wave_0", "head_3", "feet_3",
    ]
    assert (state[MASSAGE_ACTIVE], state[MASSAGE_TIMER_MINUTES], state[WAVE]) == (True, 10, None)
    assert (state[head], state[feet]) == (3, 3)
    assert await run(lambda ctrl: ctrl.set_wave("2")) == ["massage_on", "wave_2", "head_3", "feet_3"]
    assert await run(lambda ctrl: ctrl.set_massage_intensity("head", 1)) == ["head_1"]
    assert await run(lambda ctrl: ctrl.set_massage_intensity("foot", 0)) == ["feet_0"]
    assert await run(lambda ctrl: ctrl.set_massage_timer(30)) == [
        "massage_off", "timer_30", "massage_on", "wave_2", "head_1", "feet_0",
    ]
    assert (state[WAVE], state[head], state[feet]) == ("2", 1, 0)
    # All Stop keeps the choices for the next timer, as the app's page does.
    assert await run(lambda ctrl: ctrl.set_massage(False)) == ["massage_off"]
    assert (state[MASSAGE_ACTIVE], state[MASSAGE_TIMER_MINUTES]) == (False, None)
    assert (await run(lambda ctrl: ctrl.set_massage_timer(20)))[3:] == ["wave_2", "head_1", "feet_0"]


async def test_a_light_cut_off_after_its_first_frame_is_unknown(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
        assert _writes(client) == ["light_off", "light_on"]
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        client.write_gatt_char.reset_mock()
        light = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
        )
        await asyncio.sleep(0.25)
        await coordinator.async_stop_command()
        await asyncio.gather(light, return_exceptions=True)
    assert _writes(client) == ["light_off", "stop", "cancel"]
    assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None
