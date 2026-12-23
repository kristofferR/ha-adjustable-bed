"""Lenart wall bed: discovery, setup, single presses, the version gate and its readings."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError, BleakGATTProtocolError, BleakGATTProtocolErrorCode
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.lenart_wall_bed import CYCLES, VERSION
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import lenart_wall_bed as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.discovery_hints import manifest_matchers
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import lenart_wall_bed as app
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete
from tests.hold_lease_wire import virtual_clock
from tests.lenart_wall_bed_vectors import CLOCKS, COMMANDS, EVENTS, VERSIONS
from tests.lenart_wall_bed_vectors import CYCLES as CYCLE_VECTORS
from tests.test_config_flow import _PatchGate
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_LENART_WALL_BED
NOW, STAMP = next(iter(CLOCKS.items()))
RECORDS = [bytes.fromhex(record) for record in EVENTS]


def test_codec_reproduces_the_frozen_literals():
    assert {action.name.lower(): codec.command(action) for action in codec.Command} == COMMANDS
    assert {now: codec.clock(now) for now in CLOCKS} == CLOCKS
    assert {raw: codec.parse_version(bytes.fromhex(raw)) for raw in VERSIONS} == VERSIONS
    assert {raw: codec.parse_cycles(bytes.fromhex(raw)) for raw in CYCLE_VECTORS} == CYCLE_VECTORS
    parsed = {}
    for record in EVENTS:
        event = codec.parse_event(bytes.fromhex(record))
        assert event is not None
        parsed[record] = (*event, event.label)
    assert parsed == EVENTS
    assert codec.parse_event(bytes(20)) is None


def test_it_is_a_wall_bed_that_is_never_half_of_a_pair():
    assert bed_traits(BED).kind is DeviceKind.WALL_BED
    assert standalone_only_app(BED) == "Lenart Electric Bed Concept"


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
        ("lenart-wallbed", True),
        ("Lenart-Wallbed", False),
        ("lenart-wallbed-2", False),
        # The app's second name belongs to a phone.
        ("Redmi Note 14", False),
    ],
)
def test_only_the_beds_own_name_is_discovered(sighting, name, found):
    result = detect_new_bed(sighting(name))
    assert (result.bed_type == BED) is found
    if not found:
        assert BED not in (result.ambiguous_types or ())
    assert not any("Redmi" in str(matcher) for matcher in manifest_matchers())


def _client(version=b"\x65\x00", cycles=b"\x2a", events=(), layout="lenart_wall_bed"):
    log = [*events, b""]

    async def read(uuid):
        fixed = {codec.VERSION: version, codec.CYCLES: cycles}
        value = fixed[uuid] if uuid in fixed else log.pop(0)
        if isinstance(value, Exception):
            raise value
        return bytearray(value)

    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(wire_inputs.layouts()[layout]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(side_effect=read),
        mtu_size=247,
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def test_a_discovered_wall_bed_is_set_up_without_questions(
    hass, enable_custom_integrations, sighting
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting(app.NAME)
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
    assert data[const.CONF_MOTOR_COUNT] == 1 and data[const.CONF_HAS_MASSAGE] is False


@pytest.fixture
async def link(hass):
    coordinators: list[AdjustableBedCoordinator] = []

    async def connect(client):
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Wall bed", const.CONF_BED_TYPE: BED,
            const.CONF_MOTOR_COUNT: 1, const.CONF_DISABLE_ANGLE_SENSING: True,
        })
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, BED, None, client)
        session = SimpleNamespace(
            client=client, is_current=lambda: coordinator.client is client,
            async_start_notify=coordinator.async_start_notify,
        )
        await coordinator._controller.async_on_connect(session)
        await coordinator._controller.async_after_connect(session)
        coordinator._link_ready = True
        coordinator.async_ensure_connected = AsyncMock(return_value=True)
        return coordinator

    try:
        yield connect
    finally:
        for coordinator in coordinators:
            await close(coordinator)


@pytest.fixture(autouse=True)
def clock():
    with patch.object(dt_util, "utcnow", return_value=NOW):
        yield


def _writes(client):
    return [call.args for call in client.write_gatt_char.await_args_list]


def _pair(action):
    return [(codec.COMMAND, COMMANDS[action]), (codec.CLOCK, STAMP)]


def _cover(coordinator):
    (spec,) = coordinator.controller.motor_control_specs
    cover = AdjustableBedCover(coordinator, _build_cover_description(spec))
    cover.hass, cover.entity_id = coordinator.hass, "cover.wall_bed"
    cover.async_write_ha_state = lambda: None
    return cover


def _button(coordinator, key):
    spec = next(s for s in coordinator.controller.controller_button_specs if s.key == key)
    button = ControllerActionButton(coordinator, spec)
    button.hass = coordinator.hass
    return button


async def test_every_control_sends_its_command_and_the_clock_once():
    drive = await entity_sends(scenario(BED))
    assert not drive.failures
    sent: dict[str, list] = {}
    for send in drive.sends:
        sent.setdefault(send.source, []).append((send.char, send.payload))
    for source, action in {
        "cover:wall_bed:open": "open",
        "cover:wall_bed:close": "close",
        "cover:wall_bed:stop": "stop",
        "button:stop:press": "stop",
        "button:calibrate:press": "calibrate",
    }.items():
        (command, first), (clock, stamp) = sent[source]
        assert (command, first, clock, len(stamp)) == (codec.COMMAND, COMMANDS[action], codec.CLOCK, 4)


async def test_open_runs_on_until_stop_is_pressed(link):
    client = _client()
    cover = _cover(await link(client))
    # The card must press this cover once, not repeat it or stop it on release.
    assert cover.extra_state_attributes["single_press"] is True
    await cover.async_open_cover()
    assert _writes(client) == _pair("open")
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    await cover.async_stop_cover()
    await cover.async_close_cover()
    assert _writes(client) == [*_pair("open"), *_pair("stop"), *_pair("close")]


async def test_stop_waits_for_the_clock_of_the_command_it_interrupts(link):
    client = _client()
    coordinator = await link(client)
    writing = asyncio.Event()

    async def write(*_args, **_kwargs):
        writing.set()
        await asyncio.sleep(0.01)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        opening = asyncio.create_task(_cover(coordinator).async_open_cover())
        await writing.wait()
        await coordinator.async_stop_command()
        await asyncio.gather(opening, return_exceptions=True)
    assert _writes(client) == [*_pair("open"), *_pair("stop")]


async def test_a_stalled_clock_write_does_not_hold_back_stop(link):
    client = _client()
    coordinator = await link(client)
    answers = iter([None, asyncio.Event().wait(), None, None])

    async def write(*_args, **_kwargs):
        if (answer := next(answers)) is not None:
            await answer

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        opening = asyncio.create_task(_cover(coordinator).async_open_cover())
        await asyncio.sleep(0.1)
        began = asyncio.get_running_loop().time()
        await coordinator.async_stop_command()
        assert asyncio.get_running_loop().time() - began <= 2
        await asyncio.gather(opening, return_exceptions=True)
    assert _writes(client) == [*_pair("open"), *_pair("stop")]


@pytest.mark.parametrize(("failing", "attempted"), [(0, 1), (1, 2)])
async def test_a_failed_write_is_reported_and_never_repeated(link, failing, attempted):
    client = _client()
    coordinator = await link(client)
    outcomes = [None, None]
    outcomes[failing] = BleakError("lost")
    client.write_gatt_char.side_effect = outcomes
    with pytest.raises((BleakError, HomeAssistantError)):
        await _cover(coordinator).async_open_cover()
    assert _writes(client) == _pair("open")[:attempted]


async def test_a_reconnect_sends_no_movement(link):
    first = _client()
    coordinator = await link(first)
    await _cover(coordinator).async_open_cover()
    second = _client()
    await coordinator.async_disconnect()
    coordinator._client = second
    coordinator._controller = await create_controller(coordinator, BED, None, second)
    session = SimpleNamespace(
        client=second, is_current=lambda: coordinator.client is second,
        async_start_notify=coordinator.async_start_notify,
    )
    await coordinator._controller.async_on_connect(session)
    await coordinator._controller.async_after_connect(session)
    assert _writes(first) == _pair("open") and _writes(second) == []


async def test_calibrate_asks_first(link):
    client = _client()
    button = _button(await link(client), "calibrate")
    with pytest.raises(ServiceValidationError, match="Confirm"):
        await button.async_press()
    assert _writes(client) == []
    assert button.extra_state_attributes["requires_confirmation"] is True
    assert not button.entity_registry_enabled_default
    await button.async_press_confirmed(True)
    assert _writes(client) == _pair("calibrate")


async def test_a_timed_move_is_refused(link):
    client = _client()
    coordinator = await link(client)
    with pytest.raises(ServiceValidationError):
        coordinator.controller.validate_timed_movement("wall_bed", "up", 1000)
    assert coordinator.controller.held_control_options == ()


@pytest.mark.parametrize("version", [b"\x64\x00", b"\x65\x01", b""])
async def test_another_controller_version_gets_no_command_at_all(link, version):
    client = _client(version=version)
    coordinator = await link(client)
    shown = codec.parse_version(version)
    message = f"version {'?' if shown is None else shown}".replace("?", r"\?")
    for press in (
        _cover(coordinator).async_open_cover,
        _cover(coordinator).async_stop_cover,
        coordinator.async_stop_command,
        lambda: _button(coordinator, "calibrate").async_press_confirmed(True),
    ):
        with pytest.raises(ServiceValidationError, match=message):
            await press()
    await _button(coordinator, "read_records").async_press()
    assert _writes(client) == []
    assert {call.args[0] for call in client.read_gatt_char.await_args_list} == {codec.VERSION}
    # The app still subscribes, and the version is there to report.
    client.start_notify.assert_awaited_once()
    assert coordinator.controller_state[VERSION] == shown
    assert CYCLES not in coordinator.controller_state


async def test_a_failed_version_read_is_repeated_before_the_next_command(link):
    client = _client(version=BleakError("busy"))
    coordinator = await link(client)
    client.start_notify.assert_awaited_once()
    assert coordinator.controller_state[VERSION] is None
    client.read_gatt_char.side_effect = AsyncMock(return_value=bytearray(b"\x65\x00"))
    await coordinator.async_stop_command()
    assert _writes(client) == _pair("stop")


async def test_a_device_without_the_wall_bed_service_is_refused(link):
    with pytest.raises(BedNotConnectedError):
        await link(_client(layout="neuma"))


async def test_a_wall_bed_works_without_its_state_or_cycle_count(link):
    client = _client(cycles=BleakError("busy"))
    client.start_notify.side_effect = BleakError("busy")
    coordinator = await link(client)
    assert coordinator.controller_state[CYCLES] is None
    await _cover(coordinator).async_close_cover()
    assert _writes(client) == _pair("close")


END_OF_LOG = BleakGATTProtocolError(BleakGATTProtocolErrorCode.UNLIKELY_ERROR)
PROXY_END_OF_LOG = BleakError(
    "Bluetooth GATT Error address=AA:BB:CC:DD:EE:FF handle=20 error=14 description=Unlikely error"
)


@pytest.mark.parametrize("end", [bytes(20), END_OF_LOG, PROXY_END_OF_LOG], ids=["short", "gatt", "proxy"])
async def test_the_event_log_ends_as_the_app_ends_it(link, end):
    client = _client(events=[*RECORDS, end])
    coordinator = await link(client)
    assert coordinator.controller_state[CYCLES] == 42
    await _button(coordinator, "read_records").async_press()
    events = [
        dict(zip(("seconds", "code", "value", "label"), event, strict=True))
        for event in EVENTS.values()
    ]
    client.start_notify.await_args.args[1](None, bytearray(b"\x07\x01"))
    state = coordinator.controller.protocol_diagnostics
    assert state == {"version": 101, "state": "0701", "events": events}
    # The next connection builds a new controller, which still has the download.
    replacement = await create_controller(coordinator, BED, None, _client())
    assert replacement.protocol_diagnostics["events"] == events


async def test_a_log_read_is_tried_three_times_and_a_failed_download_keeps_the_last(link):
    retried = [BleakError("busy"), BleakError("busy"), RECORDS[0], END_OF_LOG]
    client = _client(events=[*retried, RECORDS[1], *[BleakError("busy")] * 3])
    coordinator = await link(client)
    with virtual_clock():
        await _button(coordinator, "read_records").async_press()
        saved = coordinator.controller.protocol_diagnostics["events"]
        assert [event["label"] for event in saved] == ["00"]
        with pytest.raises((BleakError, HomeAssistantError)):
            await _button(coordinator, "read_records").async_press()
    assert coordinator.controller.protocol_diagnostics["events"] == saved


async def test_the_log_stops_at_the_apps_limit(link):
    client = _client(events=[RECORDS[0]] * 600)
    coordinator = await link(client)
    await _button(coordinator, "read_records").async_press()
    assert len(coordinator.controller.protocol_diagnostics["events"]) == 512


def test_the_clock_is_utc_whatever_the_local_zone():
    assert codec.clock(datetime(2026, 12, 23, 5, 26, 40, tzinfo=dt_util.get_time_zone("Europe/Oslo"))) == (
        codec.clock(datetime(2026, 12, 23, 4, 26, 40, tzinfo=UTC))
    )
