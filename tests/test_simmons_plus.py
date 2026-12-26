"""SIMMONS+ 1.1.0 (10) and SIMMONS HK 1.1.1 (11): remotes, alarms, clock and status."""

from __future__ import annotations

import asyncio
from dataclasses import astuple
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.app_session import drop_app_sessions
from custom_components.adjustable_bed.app_state_store import (
    app_state_store,
    discard_app_state_store,
)
from custom_components.adjustable_bed.beds import simmons_plus as bed
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import _configure_questions
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import simmons_plus as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import simmons_hk_vectors as hk_frozen
from tests import simmons_plus_vectors as plus_frozen
from tests.entity_sends import entity_sends, scenario
from tests.error_helpers import raises_key
from tests.form_helpers import complete, form_fields, options_of, select_options, suggested
from tests.hold_lease_wire import virtual_clock
from tests.simmons_plus_vectors import (
    ALARMS,
    CLOCKS,
    IGNORED_STATUS,
    KEYS,
    POLL,
    SNORE_RESPONSE,
    STATUS,
)
from tests.test_config_flow import _PatchGate
from tests.test_langjue import register_bed_device
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_SIMMONS_PLUS
HK = const.SIMMONS_PLUS_VARIANT_HK
HK_CHOICE = f"{BED}:{HK}"
BASIC_NAME, FULL_NAME = "KSBT01C000000", "KSBT05C000000"
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
WORDS = {
    "release": codec.RELEASE,
    "head_up": app.MOTORS["back"][0],
    "head_down": app.MOTORS["back"][1],
    "foot_up": app.MOTORS["legs"][0],
    "foot_down": app.MOTORS["legs"][1],
    "flat": app.FLAT,
    "zero_g": app.ZERO_G,
    "memory": app.MEMORY,
    "tv": app.TV,
    "reading": app.READING,
    "anti_snore": app.ANTI_SNORE,
    "light": app.LIGHT,
    **{key: word for key, (_, word) in (*app.PROGRAMS.items(), *app.MASSAGE.items())},
}


@pytest.mark.parametrize("frozen", [plus_frozen, hk_frozen], ids=["plus", "hk"])
def test_the_keeson_codec_reproduces_every_frozen_frame(frozen):
    assert {key: codec.p2(word, "p2_padded").hex() for key, word in WORDS.items()} == frozen.KEYS
    assert codec.STATUS_QUERY.hex() == frozen.POLL
    assert codec.SIMMONS_PLUS_SNORE.hex() == frozen.SNORE_RESPONSE
    for local, frame in frozen.CLOCKS.items():
        assert codec.clock(datetime.fromisoformat(local)).hex() == frame
    for slots, frame in frozen.ALARMS:
        assert app.alarms([slot and app.alarm_record(*slot) for slot in slots]).hex() == frame


@pytest.mark.parametrize("frozen", [plus_frozen, hk_frozen], ids=["plus", "hk"])
def test_status_parses_the_frozen_replies_only(frozen):
    for frame, values in frozen.STATUS.items():
        status = codec.parse_simmons_plus_status(bytes.fromhex(frame))
        assert status is not None and astuple(status) == values
    assert not any(map(codec.parse_simmons_plus_status, map(bytes.fromhex, frozen.IGNORED_STATUS)))
    # The level is a signed Java byte.
    levels = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 0x7F: 3, 0x80: 1, 0xFF: 1}
    for raw, level in levels.items():
        status = codec.parse_simmons_plus_status(b"\xa5\x0b" + bytes(5) + bytes((raw,)) + bytes(5))
        assert status is not None and status.leg_level == level


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize("uuids", [(), (app.TRANSPORT.service_uuid,), (const.KEESON_KSBT_SERVICE_UUID,)])
@pytest.mark.parametrize(
    ("name", "offered"),
    [(BASIC_NAME, True), (FULL_NAME, True), ("KSBT03C000000", False), ("ksbt05c000000", False)],
)
def test_only_a_new_bed_is_offered_the_app_beside_keeson(sighting, name, offered, uuids):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert found.bed_type == const.BED_TYPE_KEESON
    assert (BED in (found.ambiguous_types or ())) is offered
    configured = detect_bed_type_detailed(info)
    assert (configured.bed_type, configured.confidence) == (const.BED_TYPE_KEESON, 0.9)
    assert BED not in (configured.ambiguous_types or ())
    assert recommend_profile({const.CONF_BED_TYPE: BED}, info, {}) is None


def _client(*, write=("write", "write-without-response"), layout="simmons_plus"):
    described = wire_inputs.layouts()[layout]
    if layout == "simmons_plus":
        described = {**described, "properties": {WRITE: list(write), NOTIFY: ["notify"]}}
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(described),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(side_effect=BleakError("not offered")),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize(
    ("name", "default", "chosen"),
    [
        (BASIC_NAME, app.BASIC, app.BASIC),
        # A Hong Kong account shows the full remote for this name too.
        (BASIC_NAME, app.BASIC, app.FULL),
        (FULL_NAME, app.FULL, app.FULL),
    ],
)
async def test_discovery_offers_the_app_and_asks_for_the_remote(
    hass, enable_custom_integrations, sighting, name, default, chosen
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(name)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        choices = select_options(result, "bed_type_choice")
        assert next(iter(choices)) == const.BED_TYPE_KEESON
        assert choices[BED] == "SIMMONS+ or SIMMONS HK app"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        result = await flow.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED})
        assert result["step_id"] == "profile_questions"
        fields = form_fields(result["data_schema"])
        assert options_of(fields[const.CONF_PRODUCT_TYPE]) == [app.BASIC, app.FULL]
        assert suggested(result, const.CONF_PRODUCT_TYPE) == default
        result = await flow.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: chosen})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_PRODUCT_TYPE] == chosen
    assert data[const.CONF_BLE_DEVICE_NAME] == name
    assert data[const.CONF_MOTOR_COUNT] == 2


def test_the_remote_changes_only_in_reconfigure():
    data = {const.CONF_BED_TYPE: BED, const.CONF_PRODUCT_TYPE: app.FULL}
    assert _configure_questions(data, BED) is None


_COVERS = {
    "cover:back:open": "head_up", "cover:back:close": "head_down",
    "cover:legs:open": "foot_up", "cover:legs:close": "foot_down",
}
_FULL_BUTTONS = {
    "button:preset_flat:press": "flat", "button:preset_zero_g:press": "zero_g",
    "button:preset_anti_snore:press": "anti_snore", "button:preset_tv:press": "tv",
    "button:preset_reading:press": "reading", "button:preset_memory_1:press": "memory",
    "button:lull:press": "lull", "button:soothe:press": "soothe",
    "button:leg_massage:press": "leg_massage", "button:massage_mode:press": "massage_mode",
    "button:massage_timer:press": "massage_timer", "action:goto_preset=1": "memory",
}


@pytest.mark.parametrize("name", [BASIC_NAME, FULL_NAME])
async def test_discovery_sets_up_simmons_hk_without_asking_for_a_remote(
    hass, enable_custom_integrations, sighting, name
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(name)
        )
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        apps = select_options(result, const.CONF_BED_TYPE)
        assert (apps[BED], apps[HK_CHOICE]) == ("SIMMONS+ app", "SIMMONS HK app")
        result = await flow.async_configure(result["flow_id"], {const.CONF_BED_TYPE: HK_CHOICE})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
                continue
            fields = form_fields(result["data_schema"])
            assert not {const.CONF_PRODUCT_TYPE, const.CONF_PROTOCOL_VARIANT} & set(fields)
            result = await complete(hass, result)
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PROTOCOL_VARIANT]) == (BED, HK)
    assert data[const.CONF_BLE_DEVICE_NAME] == name
    assert data[const.CONF_MOTOR_COUNT] == 2
    assert (data[const.CONF_MOTOR_PULSE_COUNT], data[const.CONF_MOTOR_PULSE_DELAY_MS]) == (5, 200)


@pytest.mark.parametrize(
    ("saved", "choice", "asks", "variant"),
    [
        ({const.CONF_PRODUCT_TYPE: app.FULL}, HK_CHOICE, False, HK),
        ({const.CONF_PROTOCOL_VARIANT: HK}, BED, True, "auto"),
    ],
)
async def test_reconfigure_switches_between_the_two_apps(
    hass, enable_custom_integrations, saved, choice, asks, variant
):
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, title="Bed", data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_BLE_DEVICE_NAME: FULL_NAME, **saved,
    })
    entry.add_to_hass(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(const.DOMAIN, context=reconfigure_context(entry))
    result = await flow.async_configure(result["flow_id"], {const.CONF_BED_TYPE: choice})
    assert (result["step_id"] == "profile_questions") is asks
    if asks:
        result = await flow.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: app.BASIC})
    assert result["step_id"] == "migration_confirm"
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await flow.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_BED_TYPE] == BED
    assert entry.data[const.CONF_PROTOCOL_VARIANT] == variant
    assert entry.data[const.CONF_BLE_DEVICE_NAME] == FULL_NAME
    if asks:
        assert entry.data[const.CONF_PRODUCT_TYPE] == app.BASIC


@pytest.mark.parametrize("sid", [
    "simmons_plus", "simmons_plus:full", "simmons_plus:full:ksbt01c",
    "simmons_plus:simmons_hk", "simmons_plus:simmons_hk:ksbt01c",
])
async def test_every_remote_offers_only_its_own_keys(sid):
    full = sid != "simmons_plus"
    drive = await entity_sends(scenario(sid))
    assert not drive.failures
    sent: dict[str, list[str]] = {}
    for send in drive.sends:
        assert send.char == WRITE
        sent.setdefault(send.source, []).append(send.payload.hex())
    for source, key in _COVERS.items():
        assert set(sent.pop(source)) == {KEYS[key], KEYS["release"]}
    if full:
        for source, key in _FULL_BUTTONS.items():
            assert sent.pop(source) == [KEYS[key], KEYS["release"]]
    else:
        for source in ("button:preset_flat:press", "button:preset_zero_g:press"):
            assert sent.pop(source) == [KEYS[_FULL_BUTTONS[source]], KEYS["release"]]
        assert sent.pop("button:preset_anti_snore:press") == [SNORE_RESPONSE]
    # Stop ends the preset before it with the first motor key.
    for source in [source for source in sent if "stop" in source]:
        sent[source] = [frame for frame in sent[source] if frame != KEYS["head_up"]]
    # What is left stops the bed, sets its clock or works the light.
    rest = {payload for payloads in sent.values() for payload in payloads if payload[:4] != "e780"}
    assert rest - {KEYS["release"], POLL} == ({KEYS["light"]} if full else set()), sent


@pytest.fixture
async def link(hass):
    coordinators: list[AdjustableBedCoordinator] = []

    async def connect(client, remote=app.FULL, name=FULL_NAME, variant=None):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_PRODUCT_TYPE: remote, const.CONF_BLE_DEVICE_NAME: name,
            const.CONF_MOTOR_COUNT: 2, const.CONF_DISABLE_ANGLE_SENSING: True,
            **({const.CONF_PROTOCOL_VARIANT: variant} if variant else {}),
        })
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, BED, variant, client)
        await coordinator._controller.async_on_connect(SimpleNamespace(
            client=client, is_current=lambda: coordinator.client is client,
            async_start_notify=coordinator.async_start_notify,
        ))
        coordinator._link_ready = True
        return coordinator

    try:
        yield connect
    finally:
        for coordinator in coordinators:
            await close(coordinator)
        drop_app_sessions(hass, ADDRESS)


def _writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("remote", "name", "variant", "polls", "listens"),
    [
        (app.BASIC, BASIC_NAME, None, False, False),
        (app.FULL, BASIC_NAME, None, False, False),
        (app.BASIC, FULL_NAME, None, False, False),
        (app.FULL, FULL_NAME, None, True, True),
        # SIMMONS HK always has the full remote, whatever a former choice was.
        (app.BASIC, BASIC_NAME, HK, True, False),
        (app.BASIC, FULL_NAME, HK, True, True),
    ],
)
async def test_each_connection_sets_the_clock_and_reads_status_where_the_app_does(
    link, freezer, remote, name, variant, polls, listens
):
    freezer.move_to("2026-12-23T09:05:30+00:00")
    client = _client()
    with patch.object(bed.dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("UTC")):
        coordinator = await link(client, remote, name, variant)
    assert _writes(client) == [CLOCKS["2026-12-23T09:05:30"]]
    assert client.start_notify.await_count == int(polls)
    controller = coordinator.controller
    controller._next_write_at = 0.0  # The frozen clock never leaves SIMMONS HK's write pause.
    assert controller.diagnostic_poll_interval == (1 if polls else None)
    assert bool(controller.controller_state_sensor_specs) is listens
    client.write_gatt_char.reset_mock()
    await controller.async_refresh_diagnostics()
    assert _writes(client) == ([POLL] if polls else [])


async def test_status_drives_the_light_massage_and_program_entities(link):
    client = _client()
    coordinator = await link(client)
    char, receive = client.start_notify.await_args.args
    assert char.uuid == NOTIFY
    state = coordinator.controller_state

    def shown():
        return tuple(state.get(key) for key in (
            UNDER_BED_LIGHTS_ON, massage_intensity("foot"), bed.MASSAGE_MODE, MASSAGE_TIMER_MINUTES,
            bed.PROGRAM, bed.PROGRAM_PHASE, bed.PROGRAM_MINUTES,
        ))

    expected = [
        (True, 1, "fascia_wave", 10, "off", None, 0),
        (False, 3, "rhythmic_wave", 30, "lull", 2, 10),
        (True, 3, "microcirculation_wave", 10, "soothe", 1, 9),
        (False, 0, "off", 0, "off", None, 0),
    ]
    for frame, values in zip(STATUS, expected, strict=True):
        receive(char, bytearray.fromhex(frame))
        assert shown() == values
    for frame in IGNORED_STATUS:
        receive(char, bytearray.fromhex(frame))
        assert shown() == expected[-1]
    coordinator.controller.invalidate_diagnostics()
    assert set(shown()) == {None}


@pytest.mark.parametrize(("lit", "on", "presses"), [(True, True, 0), (True, False, 1), (False, True, 1)])
async def test_the_light_toggle_follows_the_reported_state(link, lit, on, presses):
    client = _client()
    coordinator = await link(client)
    char, receive = client.start_notify.await_args.args
    receive(char, bytearray(b"\xa5\x0b" + bytes(10) + bytes((lit,))))
    client.write_gatt_char.reset_mock()
    await (coordinator.controller.lights_on() if on else coordinator.controller.lights_off())
    assert _writes(client) == [KEYS["light"], KEYS["release"]] * presses
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is on


@pytest.mark.parametrize("error", [BleakError("busy"), TimeoutError()])
async def test_controls_work_without_the_clock_or_status(link, error):
    client = _client()
    client.write_gatt_char.side_effect = [error, None, None]
    client.start_notify.side_effect = error
    coordinator = await link(client)
    await coordinator.controller.preset_flat()
    assert _writes(client)[1:] == [KEYS["flat"], KEYS["release"]]


async def test_a_bed_without_the_key_service_is_refused(link):
    with pytest.raises(BedNotConnectedError):
        await link(_client(layout="jd_jingzao"))


@pytest.mark.parametrize(
    ("write", "response"),
    [(("write",), True), (("write", "write-without-response"), False)],
)
async def test_the_write_type_follows_the_characteristic(link, write, response):
    client = _client(write=write)
    coordinator = await link(client)
    await coordinator.controller.stop_all()
    assert {call.kwargs["response"] for call in client.write_gatt_char.await_args_list} == {response}


async def test_the_basic_remote_refuses_the_full_remotes_keys(link):
    client = _client()
    controller = (await link(client, app.BASIC, BASIC_NAME)).controller
    client.write_gatt_char.reset_mock()
    for press in (controller.preset_tv, controller.preset_reading, controller.lights_toggle):
        with pytest.raises(ServiceValidationError):
            await press()
    with pytest.raises(ValueError):
        await controller.preset_memory(1)
    assert _writes(client) == []


def _timed(client):
    """Record each write with the time since this call."""
    frames: list[tuple[int, str]] = []
    start = asyncio.get_running_loop().time()

    async def write(_char, data, **_kwargs):
        frames.append((round((asyncio.get_running_loop().time() - start) * 1000), data.hex()))

    client.write_gatt_char.side_effect = write
    return frames


def _hold(coordinator, motor, *, lease=None, duration_s=5.0):
    return asyncio.create_task(coordinator.async_execute_stream_member(
        motor=motor, action="up", resource=f"motor:{motor}", duration_s=duration_s, lease=lease,
    ))


async def test_two_held_motors_interleave_and_letting_go_of_one_stops_both(link):
    """The frozen two-button trace: head at 0 ms, foot at 30 ms, head released at 250 ms."""
    client = _client()
    coordinator = await link(client)
    head = HoldLease(owner="head", generation=1, action="up", duration_s=5)
    foot = HoldLease(owner="foot", generation=1, action="up", duration_s=5)
    with virtual_clock():
        frames = _timed(client)
        coordinator.claim_hold_lease(head)
        first = _hold(coordinator, "back", lease=head)
        await asyncio.sleep(0.03)
        coordinator.claim_hold_lease(foot)
        second = _hold(coordinator, "legs", lease=foot)
        await asyncio.sleep(0.22)
        coordinator.stop_stream_member("motor:back")
        await asyncio.gather(first, second, return_exceptions=True)
        await asyncio.sleep(0.5)
    up, down = KEYS["head_up"], KEYS["foot_up"]
    assert frames[:6] == [(0, up), (30, down), (100, up), (130, down), (200, up), (230, down)]
    assert frames[6:] == [(250, KEYS["release"])] * 2


async def test_a_timed_move_that_ends_leaves_the_other_motor_moving(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        frames = _timed(client)
        tasks = [
            _hold(coordinator, "back", duration_s=0.25), _hold(coordinator, "legs", duration_s=0.42),
        ]
        await asyncio.gather(*tasks)
    after = [frame for at, frame in frames if at >= 250]
    zero, foot = KEYS["release"], KEYS["foot_up"]
    assert after == [zero, zero, foot, foot, zero, zero]


async def test_stop_during_a_tap_still_releases_the_key(link):
    client = _client()
    coordinator = await link(client)
    with virtual_clock():
        frames = _timed(client)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.preset_zero_g()
        ))
        await asyncio.sleep(0.05)
        await coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
    assert frames[0] == (0, KEYS["zero_g"])
    # The tap lets go first. The bed still runs on, so Stop then presses a motor key.
    assert [frame for _, frame in frames[1:]] == [
        KEYS["release"], *[KEYS["head_up"]] * 2, *[KEYS["release"]] * 2,
    ]
    assert frames[1][0] == 50


async def _hk(link):
    client = _client()
    coordinator = await link(client, variant=HK)
    coordinator.controller._next_write_at = 0.0  # The virtual clock starts over.
    return client, coordinator


async def test_simmons_hk_repeats_a_hold_every_200_ms_and_releases_it_once(link):
    client, coordinator = await _hk(link)
    lease = HoldLease(owner="head", generation=1, action="up", duration_s=5)
    with virtual_clock():
        frames = _timed(client)
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.move_back_up(), lease=lease
        ))
        await asyncio.sleep(0.6 - 0.05)
        await coordinator.async_stop_command()
        await asyncio.gather(task, return_exceptions=True)
    held = [(at, hk_frozen.KEYS[key]) for at, key in hk_frozen.HOLD_700 if key != "release"]
    expected = [*held, (550, hk_frozen.KEYS["release"])]
    assert frames[:len(expected)] == expected
    assert {frame for _, frame in frames[len(expected):]} <= {hk_frozen.KEYS["release"]}


async def test_simmons_hk_keeps_100_ms_between_writes(link):
    client, coordinator = await _hk(link)
    controller = coordinator.controller
    with virtual_clock():
        frames = _timed(client)
        await controller.async_refresh_diagnostics()
        await controller.preset_flat()
        await controller.stop_all()
    keys = hk_frozen.KEYS
    assert frames == [
        (0, hk_frozen.POLL), (100, keys["flat"]), (200, keys["release"]),
        # Stop ends the running Flat with a motor key, at this app's 200 ms.
        (300, keys["head_up"]), (500, keys["head_up"]), (600, keys["release"]),
    ]


async def test_simmons_hk_ignores_a_ksbt01c_beds_reports(link):
    client = _client()
    coordinator = await link(client, name=BASIC_NAME, variant=HK)
    char, receive = client.start_notify.await_args.args
    receive(char, bytearray.fromhex(next(iter(STATUS))))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    assert coordinator.controller_state.get(bed.PROGRAM) is None
    assert not coordinator.controller.supports_light_state_feedback


async def test_simmons_hk_moves_one_motor_at_a_time(link):
    """As in the app, a second held motor takes over from the first."""
    client, coordinator = await _hk(link)
    leases = {
        "back": HoldLease(owner="back", generation=1, action="up", duration_s=5),
        "legs": HoldLease(owner="legs", generation=1, action="up", duration_s=0.5),
    }
    tasks = []
    with virtual_clock():
        frames = _timed(client)
        for spec in coordinator.controller.motor_control_specs:
            lease = leases[spec.key]
            resource = spec.scheduler_resource or f"motor:{spec.key}"
            coordinator.claim_hold_lease(lease, resource=resource)
            tasks.append(asyncio.create_task(coordinator.async_execute_controller_command(
                spec.open_fn, resource=resource, lease=lease
            )))
            await asyncio.sleep(0.3)
        await asyncio.gather(*tasks)
    keys = hk_frozen.KEYS
    assert frames == [
        (0, keys["head_up"]), (200, keys["head_up"]), (300, keys["release"]),
        (400, keys["foot_up"]), (600, keys["foot_up"]), (800, keys["release"]),
    ]


NOW = datetime(2026, 12, 23, 9, 0, tzinfo=ZoneInfo("Europe/Oslo"))


def _alarm(
    slot, hour=0, minute=0, days=(), effect="zero_g", *, enabled=True, now=NOW, confirm=False
):
    return AlarmRequest(
        enabled=enabled, slot=slot, hour=hour, minute=minute, weekdays=days,
        wake_action=effect, reference_time=now, confirm_slot_overwrite=confirm,
    )


async def test_every_alarm_write_carries_all_three_slots(link, freezer):
    freezer.move_to(NOW)
    client = _client()
    coordinator = await link(client)
    controller = coordinator.controller
    client.write_gatt_char.reset_mock()
    await controller.configure_alarm(_alarm(1, 7, 30, (0, 1, 2, 3, 4), "head_up", confirm=True))
    await controller.configure_alarm(_alarm(3, 22, 5))
    assert _writes(client)[-1] == ALARMS[2][1]

    # A new controller, as after a restart, knows the alarms from the saved state.
    saved = controller.persisted_app_state
    drop_app_sessions(coordinator.hass, ADDRESS)
    controller.restore_persisted_app_state(saved)
    # The one-time alarm rang at 22:05, so the next write no longer carries it.
    later = datetime(2026, 12, 24, 9, 0, tzinfo=NOW.tzinfo)
    freezer.move_to(later)
    await controller.configure_alarm(_alarm(2, enabled=False, now=later))
    assert _writes(client)[-1] == "ed8003071ebe9000000000000000001c"
    await controller.configure_alarm(_alarm(1, enabled=False, now=later))
    assert _writes(client)[-1] == ALARMS[0][1]


async def test_the_first_alarm_change_needs_confirmation_until_home_assistant_wrote_the_set(
    hass, mock_coordinator_connected, mock_establish_connection, hass_storage
):
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: app.FULL, const.CONF_BLE_DEVICE_NAME: FULL_NAME,
        const.CONF_MOTOR_COUNT: 2, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    entry.add_to_hass(hass)
    client = _client()

    async def establish(*_args, **_kwargs):
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = establish
    coordinator = AdjustableBedCoordinator(hass, entry)
    device_id = register_bed_device(hass, coordinator, ADDRESS)
    await async_register_services(hass)

    async def set_alarm(**data):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": device_id, **data}, blocking=True
        )
        return [frame for frame in _writes(client) if frame.startswith("ed80")]

    try:
        assert await coordinator.async_connect()
        # Turning one alarm off writes the whole set too.
        for refused in (
            {"enabled": False, "slot": 2},
            {"enabled": True, "time": "07:30", "weekdays": ["monday"], "wake_action": "zero_g"},
        ):
            with raises_key("alarm_set_overwrite"):
                await set_alarm(**refused)
            assert not [frame for frame in _writes(client) if frame.startswith("ed80")]

        first = "ed8003071ebe9000000000000000001c"
        weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday"]
        assert await set_alarm(
            enabled=True, time="07:30", weekdays=weekdays, wake_action="head_up",
            confirm_slot_overwrite=True,
        ) == [first]
        assert await set_alarm(enabled=False, slot=2) == [first]

        # A new link has a new controller, which knows the set.
        controller = coordinator.controller
        await coordinator.async_disconnect()
        assert await coordinator.async_connect()
        assert coordinator.controller is not controller
        assert await set_alarm(enabled=False, slot=2) == [first]

        # After a restart only the stored file is left.
        await coordinator.async_shutdown()
        await app_state_store(hass, ADDRESS).async_save()
        drop_app_sessions(hass, ADDRESS)
        discard_app_state_store(hass, ADDRESS)
        coordinator = AdjustableBedCoordinator(hass, entry)
        register_bed_device(hass, coordinator, ADDRESS)
        assert await coordinator.async_connect()
        assert await set_alarm(enabled=False, slot=2) == [first]
        # An emptied set is still Home Assistant's own.
        assert await set_alarm(enabled=False, slot=1) == [ALARMS[0][1]]
        assert await set_alarm(enabled=False, slot=1) == [ALARMS[0][1]]

        # Without the stored set, Home Assistant asks again.
        await coordinator.async_shutdown()
        drop_app_sessions(hass, ADDRESS)
        discard_app_state_store(hass, ADDRESS)
        hass_storage.clear()
        coordinator = AdjustableBedCoordinator(hass, entry)
        register_bed_device(hass, coordinator, ADDRESS)
        assert await coordinator.async_connect()
        with raises_key("alarm_set_overwrite"):
            await set_alarm(enabled=False, slot=1)
    finally:
        await coordinator.async_shutdown()
        drop_app_sessions(hass, ADDRESS)


async def test_a_one_time_alarm_whose_minute_passed_while_waiting_is_refused(link, freezer):
    freezer.move_to(NOW)
    client = _client()
    controller = (await link(client)).controller
    client.write_gatt_char.reset_mock()
    freezer.move_to(datetime(2026, 12, 23, 9, 1, 5, tzinfo=NOW.tzinfo))
    with pytest.raises(ServiceValidationError) as error:
        await controller.configure_alarm(_alarm(1, 9, 1, confirm=True))
    assert error.value.translation_key == "alarm_time_passed"
    assert _writes(client) == []


async def test_an_alarm_that_did_not_reach_the_bed_is_not_kept(link):
    client = _client()
    controller = (await link(client)).controller
    client.write_gatt_char.side_effect = BleakError("lost")
    with pytest.raises(BleakError):
        await controller.configure_alarm(_alarm(1, 7, 30, (0,), confirm=True))
    assert controller.persisted_app_state == {"alarms": None}


@pytest.mark.parametrize("stored", [
    [], "x", {"4": [7, 30, [0], "zero_g", None]}, {"1": [7, 30, [0], "zero_g"]},
    {"1": [24, 30, [0], "zero_g", None]}, {"1": [7, 30, [7], "zero_g", None]},
    {"1": [7, 30, [], "zero_g", None]}, {"1": [7, 30, [0], "tv", None]},
    {"1": [7, 30, [], "zero_g", "2026-12-23T07:30:00"]}, {"1": [7, 30, [], "zero_g", "soon"]},
])
async def test_damaged_stored_alarms_are_refused(link, stored):
    controller = (await link(_client())).controller
    with pytest.raises((ValueError, TypeError)):
        controller.restore_persisted_app_state({"alarms": stored})
    assert controller.persisted_app_state == {"alarms": None}


def test_the_snapshot_is_complete():
    for case in wire_store.load(family=BED)["scenarios"].values():
        wire_store.require_full(case)
