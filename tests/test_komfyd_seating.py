"""KomfyD seating setup, entity gestures and feedback through Home Assistant."""

import asyncio
from copy import copy
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.kaidi.comfy import LOCK_STATUS
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_COMFYDS,
    BED_TYPE_DIAGNOSTIC,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KOMFYD_SEATING_CONFIGURED,
    CONF_KOMFYD_SEATING_RECEIVER,
    CONF_PRODUCT_TYPE,
    CONF_PROFILE_ID,
    DOMAIN,
    KAIDI_NOTIFY_CHAR_UUID,
)
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles.komfyd_seating import KomfyDSeatingProfile
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds import Route
from scripts.wire_beds.kaidi import KaidiSeating
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import answer_app, form_fields, past_fitting_apps
from tests.test_comfy import no_real_timers  # noqa: F401
from tests.test_config_flow import _advance_progress

ADDRESS = "AA:BB:CC:DD:EE:FF"
ROOM = 0x12345678
HEADER = "0378563412204433221101"
REPLY_HEADER = "0344332211207856341201"


def advertisement(raw, acu, *, peer="ffeeddccbbaa", kind=1):
    if kind == 1:
        payload = (
            bytes.fromhex("c0ff0178563412") + bytes((raw,)) + acu.to_bytes(2, "big") + bytes(6)
        )
    elif kind == 2:
        payload = (
            bytes.fromhex(f"c0ff0278563412{peer}0000")
            + bytes((raw,))
            + acu.to_bytes(2, "big")
            + bytes.fromhex("a104030201")
        )
    elif kind == 9:
        payload = (
            bytes.fromhex("c0ff09")
            + bytes(6)
            + b"DK"
            + bytes(2)
            + bytes((raw,))
            + acu.to_bytes(2, "big")
        )
    else:
        raise AssertionError(kind)
    return {0xFFFF: payload}


def entry_data(raw, acu):
    return {
        CONF_BED_TYPE: BED_TYPE_KOMFYD_SEATING,
        CONF_ADDRESS: ADDRESS,
        CONF_KOMFYD_SEATING_RECEIVER: ADDRESS,
        CONF_KOMFYD_SEATING_CONFIGURED: True,
        CONF_KAIDI_ROOM_ID: ROOM,
        CONF_KAIDI_SOFA_ACU_NO: acu,
        CONF_PRODUCT_TYPE: raw,
        CONF_CONNECTION_MODE: "always",
        "motor_pulse_count": 1,
        "motor_pulse_delay_ms": 1,
    }


async def choose_profile(hass, info, bed_type=BED_TYPE_KOMFYD_SEATING):
    flows = hass.config_entries.flow
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[]
    ):
        result = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flows.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
        result = await answer_app(hass, result, bed_type)
        result = await flows.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions", result
        if info:
            with patch(
                "homeassistant.components.bluetooth.async_last_service_info", return_value=info
            ):
                return await flows.async_configure(
                    result["flow_id"], {CONF_KOMFYD_SEATING_CONFIGURED: True}
                )
        return await flows.async_configure(
            result["flow_id"], {CONF_KOMFYD_SEATING_CONFIGURED: True}
        )


@pytest.mark.parametrize(
    ("manufacturer", "expected"),
    [
        (advertisement(1, 0x0001), True),
        (advertisement(3, 0x1031, kind=2), True),
        (advertisement(12, 0x1821), True),
        (advertisement(130, 0x1123), False),
        (advertisement(5, 0x1163), False),
        (advertisement(5, 0x1123, peer="010203040506", kind=2), False),
        (advertisement(5, 0x1123, kind=9), False),
        ({}, False),
    ],
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_setup_binds_the_selected_receiver(
    hass,
    mock_bluetooth_service_info,
    mock_bleak_client,
    manufacturer,
    expected,
):
    info = copy(mock_bluetooth_service_info)
    info.address = ADDRESS
    info.manufacturer_data = manufacturer
    form = await choose_profile(hass, info)
    if not expected:
        assert form["step_id"] == "profile_questions"
        assert form["errors"] == {"base": "komfyd_seating_receiver"}
        return
    assert form["step_id"] == "finish_settings"
    from custom_components.adjustable_bed.profiles.komfyd_seating import seating_record

    record = seating_record(ADDRESS, manufacturer)
    h = SeatingHarness(hass, mock_bleak_client, {**entry_data(1, 0), **record})
    with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {
                CONF_NAME: "Recliner",
                CONF_CONNECTION_MODE: "idle",
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][CONF_KOMFYD_SEATING_RECEIVER] == ADDRESS
    assert result["result"].data[CONF_PROFILE_ID] == BED_TYPE_KOMFYD_SEATING
    h.expect(0x46)
    assert bed_traits(result["data"][CONF_BED_TYPE]).kind is DeviceKind.SEAT
    assert bed_traits(BED_TYPE_KOMFYD).kind is bed_traits(BED_TYPE_COMFYDS).kind is DeviceKind.BED


class SeatingHarness:
    """Talk through registered entities and the independent Kaidi receiver model."""

    def __init__(self, hass, client, data):
        self.hass = hass
        self.client = client
        _, layout = case("komfyd_seating:three_seats")
        client.services = FakeServices(layout)
        self.bed = KaidiSeating(Route(BED_TYPE_KOMFYD_SEATING, None, "manual", layout, data, {}))
        self.writes = []
        self.on_control = None

        async def subscribe(uuid, _callback):
            self.bed.respond("subscribe", uuid, b"", 0, self.notify)

        async def write(uuid, frame, *, response):
            assert response
            if frame[:6].hex() == "037856341220":
                self.writes.append(bytes(frame).hex())
                if self.on_control is not None and self.on_control(frame[11]):
                    return
            self.bed.respond("write", uuid, bytes(frame), 0, self.notify)

        client.start_notify = AsyncMock(side_effect=subscribe)
        client.write_gatt_char = AsyncMock(side_effect=write)
        self.entry = MockConfigEntry(
            domain=DOMAIN, title="Seating", unique_id=ADDRESS, data=data, version=5
        )

    def notify(self, uuid, frame):
        callback = self.client.start_notify.await_args.args[1]
        callback(self.client.services.get_characteristic(uuid), bytearray(frame))

    def delay_roster_replies(self, monkeypatch):
        respond = self.bed.respond

        def wait_for_manual_reply(action, uuid, data, time, notify):
            if action == "write" and data.startswith(bytes.fromhex("03fffffffffe")):
                return b""
            return respond(action, uuid, data, time, notify)

        monkeypatch.setattr(self.bed, "respond", wait_for_manual_reply)

    async def start(self):
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        assert self.runtime.is_connected
        self.expect(0x46)

    @property
    def runtime(self):
        return entry_runtime(self.hass, self.entry.entry_id)

    @property
    def device_id(self):
        device = dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, ADDRESS), self.entry.entry_id
        )
        assert device is not None
        return device.id

    def entity(self, domain, unique_suffix):
        return next(
            (
                row.entity_id
                for row in er.async_entries_for_config_entry(
                    er.async_get(self.hass), self.entry.entry_id
                )
                if row.domain == domain and row.unique_id.endswith(f"_{unique_suffix}")
            ),
            None,
        )

    async def call(self, domain, action, entity, **data):
        assert entity is not None
        await self.hass.services.async_call(
            domain, action, {"entity_id": entity, **data}, blocking=True
        )

    async def press(self, key, *, confirmed=False):
        entity = self.entity("button", key)
        if confirmed:
            await self.call(DOMAIN, "press_confirmed", entity, confirmed=True)
        else:
            await self.call("button", "press", entity)

    def state(self, entity):
        assert entity is not None
        state = self.hass.states.get(entity)
        assert state is not None
        return state

    async def select(self, bank):
        await self.call(
            "select", "select_option", self.entity("select", "komfyd_active_seat"), option=str(bank)
        )

    def expect(self, *opcodes):
        assert self.writes == [f"{HEADER}{opcode:02x}0000" for opcode in opcodes]
        self.writes.clear()


@pytest.fixture(autouse=True)
def quick_pacing(monkeypatch):
    seat_test_pacing(monkeypatch)


def seat_test_pacing(monkeypatch):
    monkeypatch.setattr(KomfyDSeatingProfile, "write_spacing_s", 0)
    monkeypatch.setattr(KomfyDSeatingProfile, "first_write_s", 0)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_reconfigure_and_options_own_receiver_record(
    hass, mock_bleak_client, mock_bluetooth_service_info
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    h.entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        h.entry,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_DIAGNOSTIC},
    )
    assert await hass.config_entries.async_setup(h.entry.entry_id)
    info = copy(mock_bluetooth_service_info)
    info.address = ADDRESS
    info.manufacturer_data = advertisement(5, 0x1123)
    flows = hass.config_entries.flow
    options = hass.config_entries.options
    context = {"source": SOURCE_RECONFIGURE, "entry_id": h.entry.entry_id}
    receiver = {
        CONF_PRODUCT_TYPE: 5,
        CONF_KAIDI_ROOM_ID: ROOM,
        CONF_KAIDI_SOFA_ACU_NO: 0x1123,
        CONF_KOMFYD_SEATING_RECEIVER: ADDRESS,
        CONF_KOMFYD_SEATING_CONFIGURED: True,
    }

    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
    ):
        choice = await flows.async_init(DOMAIN, context=context)
        choice = await past_fitting_apps(hass, choice)
        flow_id = choice["flow_id"]
        questions = await flows.async_configure(flow_id, {CONF_BED_TYPE: BED_TYPE_KOMFYD_SEATING})
        assert questions["step_id"] == "profile_questions"
        result = await flows.async_configure(flow_id, {CONF_KOMFYD_SEATING_CONFIGURED: True})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "migration_confirm", result
        result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "migration_applied"
        assert h.entry.data[CONF_PROFILE_ID] == BED_TYPE_KOMFYD_SEATING
        assert receiver.items() <= h.entry.data.items()
        await hass.async_block_till_done()
        await h.press("preset_memory_1")
        h.expect(0x46, 0x29)

        settings = await options.async_init(h.entry.entry_id)
        flow_id = settings["flow_id"]
        settings = await options.async_configure(flow_id, {"next_step_id": "settings"})
        assert settings["step_id"] == "settings"
        assert CONF_DISABLE_ANGLE_SENSING not in form_fields(settings["data_schema"])
        result = await options.async_configure(flow_id, {CONF_CONNECTION_MODE: "idle"})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert receiver.items() <= h.entry.data.items()
        await h.press("preset_memory_1")
        h.expect(0x46, 0x29)

        choice = await flows.async_init(DOMAIN, context=context)
        choice = await past_fitting_apps(hass, choice)
        flow_id = choice["flow_id"]
        result = await flows.async_configure(flow_id, {CONF_BED_TYPE: BED_TYPE_DIAGNOSTIC})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "migration_confirm", result
        result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "migration_applied"
        assert h.entry.data[CONF_BED_TYPE] == BED_TYPE_DIAGNOSTIC
        assert not receiver.keys() & h.entry.data.keys()
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(h.entry.entry_id)


@pytest.mark.parametrize("observed", ("absent", "same", "actuators", "bed", "actuators_at_apply"))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_reselect_keeps_verified_receiver(
    hass, mock_bleak_client, mock_bluetooth_service_info, observed
):
    h = SeatingHarness(
        hass,
        mock_bleak_client,
        {**entry_data(5, 0x1123), CONF_PROFILE_ID: BED_TYPE_KOMFYD_SEATING, CONF_NAME: "Seating"},
    )
    await h.start()
    saved_entry = dict(h.entry.data), dict(h.entry.options)
    saved_record = {
        key: h.entry.data[key]
        for key in (
            CONF_ADDRESS,
            CONF_PROFILE_ID,
            CONF_KOMFYD_SEATING_RECEIVER,
            CONF_KOMFYD_SEATING_CONFIGURED,
            CONF_PRODUCT_TYPE,
            CONF_KAIDI_ROOM_ID,
            CONF_KAIDI_SOFA_ACU_NO,
        )
    }
    device_id = h.device_id
    info = copy(mock_bluetooth_service_info)
    info.address = ADDRESS
    info.manufacturer_data = {
        "absent": {},
        "same": advertisement(5, 0x1123),
        "actuators": advertisement(5, 0x1023),
        "bed": advertisement(130, 0x1123),
        "actuators_at_apply": advertisement(5, 0x1123),
    }[observed]

    flows = hass.config_entries.flow
    with (
        patch(
            "homeassistant.components.bluetooth.async_last_service_info",
            return_value=None if observed == "absent" else info,
        ) as last_info,
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
    ):
        choice = await flows.async_init(
            DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": h.entry.entry_id}
        )
        choice = await past_fitting_apps(hass, choice)
        flow_id = choice["flow_id"]
        questions = await flows.async_configure(flow_id, {CONF_BED_TYPE: BED_TYPE_KOMFYD_SEATING})
        assert questions["step_id"] == "profile_questions"
        result = await flows.async_configure(flow_id, {CONF_KOMFYD_SEATING_CONFIGURED: True})
        result = await _advance_progress(hass, result)
        if observed in ("actuators", "bed"):
            assert result["step_id"] == "profile_questions", result
            assert result["errors"] == {"base": "komfyd_seating_receiver"}
            assert saved_record.items() <= h.entry.data.items()
            last_info.return_value = None
            result = await flows.async_configure(flow_id, {CONF_KOMFYD_SEATING_CONFIGURED: True})
            result = await _advance_progress(hass, result)
        if observed == "actuators_at_apply":
            assert result.get("step_id") == "migration_confirm", result
            info.manufacturer_data = advertisement(5, 0x1023)
            result = await flows.async_configure(flow_id, {"action": "apply"})
            assert result.get("step_id") == "migration_confirm", result
            assert result["errors"] == {"base": "komfyd_seating_receiver"}
            assert (dict(h.entry.data), dict(h.entry.options)) == saved_entry
            h.expect()
            info.manufacturer_data = advertisement(5, 0x1123)
        if result.get("step_id") == "migration_confirm":
            result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["type"] is FlowResultType.ABORT, result
        assert result["reason"] in ("migration_applied", "migration_unchanged")

    await hass.async_block_till_done()
    assert saved_record.items() <= h.entry.data.items()
    assert hass.config_entries.async_get_entry(h.entry.entry_id) is h.entry
    assert h.device_id == device_id
    await h.press("preset_memory_1")
    assert h.writes[-1:] == [HEADER + "290000"]


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_store_gate_and_bed_action(hass, mock_bleak_client):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(3, 0x0031))
    await h.start()
    assert h.entity("cover", "seat_1_headrest") is None
    await h.select(3)
    assert h.entity("cover", "seat_3_lumbar") is not None
    await h.call("cover", "open_cover", h.entity("cover", "seat_3_lumbar"))
    h.expect(0x19, 0x1B)
    await h.press("preset_memory_2")
    h.expect(0x3A)
    assert h.entity("button", "program_memory_2") is None
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"device_id": h.device_id, "preset": 2, "confirmed": True},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "comfy_control",
            {"device_id": h.device_id, "action": "unlock"},
            blocking=True,
        )
    h.expect()


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_cancels_with_original_release_after_local_bank_change(
    hass, mock_bleak_client
):
    data = {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000}
    h = SeatingHarness(hass, mock_bleak_client, data)
    await h.start()
    pressed = asyncio.Event()

    def observe(opcode):
        if opcode == 0x07:
            pressed.set()
        return False

    h.on_control = observe
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    )
    await asyncio.wait_for(pressed.wait(), 1)
    await h.select(2)
    await h.press("stop")
    await motion
    h.expect(0x07, 0x09)


@pytest.mark.parametrize("cancelled", (False, True))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_stop_retries_only_the_failed_original_release(
    hass, mock_bleak_client, cancelled
):
    h = SeatingHarness(
        hass,
        mock_bleak_client,
        {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000 if cancelled else 1},
    )
    await h.start()
    pressed = asyncio.Event()
    failures = 2

    def fail_release(opcode):
        nonlocal failures
        if opcode == 0x07:
            pressed.set()
        if opcode == 0x09 and failures:
            failures -= 1
            raise BleakError("Release write failed")
        return False

    h.on_control = fail_release
    cover = h.entity("cover", "seat_1_lumbar")
    motion = hass.async_create_task(h.call("cover", "open_cover", cover))
    await asyncio.wait_for(pressed.wait(), 1)
    if cancelled:
        motion.cancel()
    with pytest.raises(BedCommandFailedError):
        await motion
    h.expect(0x07, 0x09)

    await h.select(2)
    assert h.state(cover).state == "unavailable"
    with pytest.raises(BedNotConnectedError) as err:
        await h.press("komfyd_seating_upright")
    assert err.value.translation_key == "bed_stop_unconfirmed"
    h.expect()
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa78563412"))
    with pytest.raises(BedNotConnectedError) as err:
        await h.press("stop")
    assert err.value.translation_key == "bed_stop_unconfirmed"
    h.expect(0x09)
    await hass.services.async_call(DOMAIN, "stop_all", {"device_id": h.device_id}, blocking=True)
    h.expect(0x09)
    await h.press("stop")
    h.expect()
    await h.press("komfyd_seating_upright")
    h.expect(0x46, 0x20, 0x1D)


@pytest.mark.parametrize("changed", ("record", "roster", "source", "link"))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_drops_failed_release_after_route_changes(
    hass, mock_bleak_client, mock_bluetooth_service_info, monkeypatch, changed
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()

    def fail_release(opcode):
        if opcode == 0x09:
            raise BleakError("Release write failed")
        return False

    h.on_control = fail_release
    with pytest.raises(HomeAssistantError):
        await h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    h.expect(0x07, 0x09)
    assert h.runtime.has_failed_hold_release
    h.on_control = None

    if changed == "record":
        info = copy(mock_bluetooth_service_info)
        info.address = ADDRESS
        info.manufacturer_data = advertisement(5, 0x1023)
        with (
            patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
            pytest.raises(BedNotConnectedError) as err,
        ):
            await h.press("stop")
        assert err.value.translation_key == "bed_stop_unconfirmed"
    elif changed == "roster":
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa04030201"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa78563412"))
    elif changed == "source":
        h.delay_roster_replies(monkeypatch)
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a04030201"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a44332211"))
        await hass.async_block_till_done()
    else:
        await h.press("disconnect")
        await h.press("connect")
        h.expect(0x46)

    assert not h.runtime.has_failed_hold_release
    write_count = mock_bleak_client.write_gatt_char.await_count
    await h.press("stop")
    assert mock_bleak_client.write_gatt_char.await_count == write_count
    h.expect()


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_stop_bounds_an_unanswered_release_retry(
    hass, mock_bleak_client
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    releasing = asyncio.Event()
    resume = asyncio.Event()
    write = mock_bleak_client.write_gatt_char.side_effect

    async def stall_release(uuid, frame, *, response):
        await write(uuid, frame, response=response)
        if frame.hex() == HEADER + "090000":
            releasing.set()
            await resume.wait()

    mock_bleak_client.write_gatt_char.side_effect = stall_release
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    )
    await asyncio.wait_for(releasing.wait(), 1)
    stop = hass.async_create_task(h.press("stop"))
    try:
        _, pending = await asyncio.wait((motion, stop), timeout=1.75)
    finally:
        resume.set()
        results = await asyncio.gather(motion, stop, return_exceptions=True)
    assert not pending
    assert isinstance(results[1], BedNotConnectedError)
    assert results[1].translation_key == "bed_stop_unconfirmed"
    assert h.runtime.has_failed_hold_release
    h.expect(0x07, 0x09, 0x09)
    await h.press("stop")
    h.expect(0x09)
    assert not h.runtime.has_failed_hold_release


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_cancellation_after_release_submission_needs_no_retry(
    hass, mock_bleak_client
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    releasing = asyncio.Event()
    finish_release = asyncio.Event()
    write = mock_bleak_client.write_gatt_char.side_effect

    async def delay_release(uuid, frame, *, response):
        if frame.hex() == HEADER + "090000":
            releasing.set()
            await finish_release.wait()
        await write(uuid, frame, response=response)

    mock_bleak_client.write_gatt_char.side_effect = delay_release
    cover = h.entity("cover", "seat_1_lumbar")
    motion = hass.async_create_task(h.call("cover", "open_cover", cover))
    await asyncio.wait_for(releasing.wait(), 1)
    motion.cancel()
    await asyncio.sleep(0)
    finish_release.set()
    with pytest.raises(asyncio.CancelledError):
        await motion
    h.expect(0x07, 0x09)
    assert not h.runtime.has_failed_hold_release
    await h.press("stop")
    h.expect()


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_recall_keeps_the_original_bank_and_rejects_unrelated_feedback(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    monkeypatch.setattr(KomfyDSeatingProfile, "memory_repeat_s", 0.025)
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    sent = asyncio.Event()

    def intercept(opcode):
        if opcode != 0x2A:
            return False
        if not sent.is_set():
            sent.set()
            return True
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "2a0000"))
        return True

    h.on_control = intercept
    recall = hass.async_create_task(h.press("preset_memory_2"))
    await asyncio.wait_for(sent.wait(), 1)
    await h.select(2)
    for reply in (
        REPLY_HEADER + "320000",  # The same slot on the newly selected seat.
        "03443322112011223344012a0000",  # Another receiver.
        "03ffffffff2078563412012a0000",  # A broadcast reply.
        REPLY_HEADER + "2a00",  # A short reply.
    ):
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(reply))
    await asyncio.wait_for(recall, 1)
    h.expect(0x2A, 0x2A)

    await h.press("preset_memory_2")
    h.expect(0x32)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"device_id": h.device_id, "preset": 2},
            blocking=True,
        )
    await hass.services.async_call(
        DOMAIN,
        "save_preset",
        {"device_id": h.device_id, "preset": 2, "confirmed": True},
        blocking=True,
    )
    h.expect(0x2E)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_blocks_changed_record_and_unmatched_lock_feedback(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    info = copy(mock_bluetooth_service_info)
    info.address = ADDRESS
    info.manufacturer_data = advertisement(130, 0x1123)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        pytest.raises(BedNotConnectedError),
    ):
        await h.press("komfyd_seating_upright")
    h.expect()

    h.on_control = lambda opcode: opcode == 0x3D
    await h.press("komfyd_seating_lock")
    h.expect(0x3D)
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03443322112011223344013dab00"))
    assert h.runtime.controller_state[LOCK_STATUS] is None
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "3dab00"))
    assert h.runtime.controller_state[LOCK_STATUS] == "local"
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "460000"))
    assert h.runtime.controller_state[LOCK_STATUS] == "local"


@pytest.mark.parametrize(
    "roster",
    (
        "ffeeddccbbaa00000000",  # The matching row lost its destination.
        "ffeeddccbbaa04030201",  # Two destinations for the same MAC in one roster.
        "01020304050678563412",  # A different MAC claims the original destination.
    ),
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_refuses_stale_or_ambiguous_roster(hass, mock_bleak_client, roster):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffff" + roster))
    with pytest.raises(HomeAssistantError):
        await h.press("komfyd_seating_upright")
    h.expect()


@pytest.mark.parametrize(
    ("target", "route_change"),
    (
        ("78563412", None),
        ("04030201", None),
        ("78563412", "source"),
        ("78563412", "destination"),
        ("78563412", "lost_destination"),
        ("78563412", "destination_claimed"),
    ),
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_stop_after_roster_refresh(
    hass, mock_bleak_client, monkeypatch, target, route_change
):
    h = SeatingHarness(
        hass, mock_bleak_client, {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000}
    )
    await h.start()
    pressed = asyncio.Event()

    def observe(opcode):
        if opcode == 0x07:
            pressed.set()
        return False

    h.on_control = observe
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    )
    await asyncio.wait_for(pressed.wait(), 1)
    if route_change == "source":
        h.delay_roster_replies(monkeypatch)
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a04030201"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a44332211"))
    elif route_change is not None:
        intermediate = {
            "destination": "ffeeddccbbaa04030201",
            "lost_destination": "ffeeddccbbaa00000000",
            "destination_claimed": "01020304050678563412",
        }[route_change]
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffff" + intermediate))
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa" + target))
    stop = hass.async_create_task(h.press("stop"))
    results = await asyncio.gather(motion, stop, return_exceptions=True)
    if target == "78563412" and route_change is None:
        assert results == [None, None]
        h.expect(0x07, 0x09)
    else:
        for result in results:
            assert isinstance(result, BedNotConnectedError)
            assert result.translation_key == "bed_lost_during_movement"
        assert not h.runtime.has_failed_hold_release
        h.expect(0x07)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_keeps_active_seat_after_idle_disconnect(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    h = SeatingHarness(
        hass, mock_bleak_client, {**entry_data(5, 0x1123), CONF_CONNECTION_MODE: "idle"}
    )
    disconnected = asyncio.Event()
    disconnect = mock_bleak_client.disconnect

    async def observe_disconnect():
        await disconnect()
        disconnected.set()

    mock_bleak_client.disconnect = AsyncMock(side_effect=observe_disconnect)
    await h.start()
    await h.select(2)
    with monkeypatch.context() as timers:
        timers.setattr(AdjustableBedCoordinator, "_idle_disconnect_delay", lambda _: 0)
        h.runtime.resume_disconnect_timer()
        await asyncio.wait_for(disconnected.wait(), 1)
    await hass.async_block_till_done()
    assert not h.runtime.is_connected

    await h.press("preset_memory_1")
    h.expect(0x46, 0x31)
    assert h.state(h.entity("select", "komfyd_active_seat")).state == "2"


@pytest.mark.parametrize(
    "entry_point", ("save_button", "save_service", "recall", "posture", "lock", "cover")
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_queued_action_does_not_retarget(
    hass,
    mock_bleak_client,
    monkeypatch,
    entry_point,
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    await h.select(2)
    releasing = asyncio.Event()
    finish_release = asyncio.Event()
    write = mock_bleak_client.write_gatt_char

    async def wait_in_release(uuid, frame, *, response):
        await write(uuid, frame, response=response)
        if bytes(frame).hex() == HEADER + "0c0000":
            releasing.set()
            await finish_release.wait()

    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=wait_in_release)
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_2_headrest"))
    )
    await asyncio.wait_for(releasing.wait(), 1)

    admitted = asyncio.Event()
    scheduler = h.runtime.command_scheduler
    execute = scheduler.execute

    async def observe_admission(*args, **kwargs):
        admitted.set()
        return await execute(*args, **kwargs)

    monkeypatch.setattr(scheduler, "execute", observe_admission)
    if entry_point == "save_service":
        request = hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"device_id": h.device_id, "preset": 1, "confirmed": True},
            blocking=True,
        )
    elif entry_point == "cover":
        request = h.call("cover", "open_cover", h.entity("cover", "seat_2_recline"))
    else:
        key = {
            "save_button": "program_memory_1",
            "recall": "preset_memory_1",
            "posture": "komfyd_seating_upright",
            "lock": "komfyd_seating_lock",
        }[entry_point]
        request = h.press(key, confirmed=entry_point == "save_button")
    command = hass.async_create_task(request)
    try:
        await asyncio.wait_for(admitted.wait(), 1)
        await h.select(3)
        if entry_point == "cover":
            await h.select(2)
    finally:
        finish_release.set()
    await motion
    with pytest.raises(ServiceValidationError):
        await command
    h.expect(0x0A, 0x0C)


@pytest.mark.parametrize("refresh_during_release", (False, True))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_stop_waits_for_same_link_roster_reply(
    hass,
    mock_bleak_client,
    monkeypatch,
    refresh_during_release,
):
    h = SeatingHarness(
        hass, mock_bleak_client, {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000}
    )
    await h.start()
    pressed = asyncio.Event()
    waiting_for_roster = asyncio.Event()
    def observe(opcode):
        if opcode == 0x07:
            pressed.set()
        return False

    controller = h.runtime.controller
    roster = controller._roster
    send_release = controller._send_release

    async def refresh_at_write(*args, **kwargs):
        if not waiting_for_roster.is_set():
            h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
        await send_release(*args, **kwargs)

    wait = roster.wait

    async def observe_wait():
        waiting_for_roster.set()
        return await wait()

    h.delay_roster_replies(monkeypatch)
    monkeypatch.setattr(roster, "wait", observe_wait)
    h.on_control = observe
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    )
    await asyncio.wait_for(pressed.wait(), 1)
    if refresh_during_release:
        monkeypatch.setattr(controller, "_send_release", refresh_at_write)
    else:
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
    stop = hass.async_create_task(h.press("stop"))
    await asyncio.wait_for(waiting_for_roster.wait(), 1)
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa78563412"))
    await asyncio.gather(motion, stop)
    h.expect(0x07, 0x09)


@pytest.mark.parametrize("route", ("original", "source_changed", "reconnected"))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_stop_uses_late_roster_only_on_original_route(
    hass, mock_bleak_client, monkeypatch, route
):
    h = SeatingHarness(
        hass, mock_bleak_client, {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000}
    )
    await h.start()
    pressed = asyncio.Event()
    roster_waits = asyncio.Queue()
    loop = asyncio.get_running_loop()
    respond = h.bed.respond

    def observe(opcode):
        if opcode == 0x07:
            pressed.set()
        return False

    roster = h.runtime.controller._roster
    wait = roster.wait

    async def observe_wait():
        roster_waits.put_nowait(loop.time())
        return await wait()

    h.delay_roster_replies(monkeypatch)
    monkeypatch.setattr(roster, "wait", observe_wait)
    h.on_control = observe
    motion = hass.async_create_task(
        h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    )
    await asyncio.wait_for(pressed.wait(), 1)
    await h.select(2)
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
    motion.cancel()
    started = await asyncio.wait_for(roster_waits.get(), 1)
    with pytest.raises(BedNotConnectedError) as err:
        await motion
    assert err.value.translation_key == "bed_lost_during_movement"
    assert h.runtime.has_failed_hold_release
    h.expect(0x07)

    if route == "reconnected":
        monkeypatch.setattr(h.bed, "respond", respond)
        await h.press("disconnect")
        await h.press("connect")
        h.expect(0x46)

    stop = hass.async_create_task(h.press("stop"))
    if route != "reconnected":
        await asyncio.wait_for(roster_waits.get(), 1)
    if route == "source_changed":
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a04030201"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("010a44332211"))
    await asyncio.sleep(max(0, started + 0.34 - loop.time()))
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa78563412"))
    if route == "source_changed":
        with pytest.raises(BedNotConnectedError) as err:
            await stop
        assert err.value.translation_key == "bed_stop_unconfirmed"
    else:
        await stop
    if route == "original":
        h.expect(0x09)
    else:
        h.expect()
    assert not h.runtime.has_failed_hold_release


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_original_cover_can_stop_after_seat_switch(hass, mock_bleak_client):
    from homeassistant.components.cover import CoverEntityFeature

    h = SeatingHarness(
        hass, mock_bleak_client, {**entry_data(5, 0x1123), "motor_pulse_delay_ms": 2000}
    )
    await h.start()
    pressed = asyncio.Event()

    def observe(opcode):
        if opcode == 0x07:
            pressed.set()
        return False

    h.on_control = observe
    cover = h.entity("cover", "seat_1_lumbar")
    motion = hass.async_create_task(h.call("cover", "open_cover", cover))
    await asyncio.wait_for(pressed.wait(), 1)
    try:
        await h.select(2)
        assert h.state(cover).attributes["supported_features"] == CoverEntityFeature.STOP
        await h.call("cover", "stop_cover", cover)
        await asyncio.wait_for(asyncio.shield(motion), 0.6)
    finally:
        if not motion.done():
            await h.press("stop")
            await motion
    h.expect(0x07, 0x09)
    assert h.state(cover).state == "unavailable"


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_zero_owner_lock_ack_leaves_controls_unknown(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 0.05)
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    h.on_control = lambda opcode: opcode in (0x3D, 0x46)
    await h.press("komfyd_seating_lock")
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "3d0000"))
    assert h.runtime.controller_state[LOCK_STATUS] is None
    with pytest.raises(ServiceValidationError):
        await h.call("cover", "open_cover", h.entity("cover", "seat_1_lumbar"))
    h.expect(0x3D, 0x46)


@pytest.mark.parametrize(
    ("end", "recover"),
    (("timeout", "reply"), ("stop", "reply"), ("timeout", "reconnect"), ("stop", "roster")),
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_late_lock_reply_cannot_arm_movement(
    hass, mock_bleak_client, monkeypatch, end, recover
):
    monkeypatch.setattr(
        KomfyDSeatingProfile, "lock_query_timeout_s", 0.05 if end == "timeout" else 1
    )
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    querying = asyncio.Event()

    def suppress(opcode):
        if opcode == 0x46:
            querying.set()
        return opcode in (0x3D, 0x46)

    h.on_control = suppress
    await h.press("komfyd_seating_lock")
    motion = hass.async_create_task(h.press("komfyd_seating_upright"))
    await asyncio.wait_for(querying.wait(), 1)
    if end == "stop":
        await h.press("stop")
        await motion
    else:
        with pytest.raises(ServiceValidationError):
            await motion
    h.expect(0x3D, 0x46)

    late_reply = bytes.fromhex(REPLY_HEADER + "460000")
    if recover == "roster":
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000100"))
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("03ffffffffffffeeddccbbaa78563412"))

    def reply_to_abandoned_query_on_reissue(opcode):
        if opcode == 0x46:
            # Query B gets no reply of its own. Only A arrives after B is sent.
            h.notify(KAIDI_NOTIFY_CHAR_UUID, late_reply)
            return True
        return False

    h.on_control = reply_to_abandoned_query_on_reissue
    with pytest.raises(ServiceValidationError):
        await h.press("komfyd_seating_upright")
    assert h.runtime.controller_state[LOCK_STATUS] is None
    with pytest.raises(ServiceValidationError):
        await h.press("komfyd_seating_unlock", confirmed=True)
    h.expect()

    if recover == "reconnect":
        await h.press("disconnect")
        assert not h.runtime.is_connected
    else:
        h.notify(KAIDI_NOTIFY_CHAR_UUID, late_reply)
        assert h.runtime.controller_state[LOCK_STATUS] is None
    h.on_control = None
    await h.press("komfyd_seating_upright")
    h.expect(0x46, 0x1F, 0x1C)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_unanswered_startup_lock_query_is_not_reissued(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 0)
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    h.on_control = lambda opcode: opcode == 0x46
    await h.start()

    # A different receiver cannot drain the query for the configured receiver.
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("0344332211201122334401460000"))
    with pytest.raises(ServiceValidationError):
        await h.press("komfyd_seating_reclined")
    h.expect()

    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "460000"))
    assert h.runtime.controller_state[LOCK_STATUS] is None
    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 1)
    h.on_control = None
    await h.press("komfyd_seating_reclined")
    h.expect(0x46, 0x22, 0x1C)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_expired_refresh_invalidates_previous_unlock_state(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    refresh = h.entity("button", "komfyd_seating_query")
    assert refresh is not None
    er.async_get(hass).async_update_entity(refresh, disabled_by=None)
    assert await hass.config_entries.async_reload(h.entry.entry_id)
    await hass.async_block_till_done()
    h.expect(0x46)
    assert h.runtime.controller_state[LOCK_STATUS] == "unlocked"

    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 0)
    h.on_control = lambda opcode: opcode == 0x46
    await h.press("komfyd_seating_query")
    h.expect(0x46)
    status_while_refreshing = h.runtime.controller_state[LOCK_STATUS]
    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "46ab00"))
    status_after_late_reply = h.runtime.controller_state[LOCK_STATUS]

    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 1)
    h.on_control = None
    h.bed.lock_owner = 0xAB
    with pytest.raises(ServiceValidationError):
        await h.press("komfyd_seating_upright")
    h.expect(0x46)
    assert status_while_refreshing is None
    assert status_after_late_reply is None
    assert h.runtime.controller_state[LOCK_STATUS] == "other"

    await h.press("komfyd_seating_unlock", confirmed=True)
    await h.press("komfyd_seating_upright")
    h.expect(0x40, 0x46, 0x1F, 0x1C)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_first_movement_reuses_slow_startup_query_after_reconnect(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    await h.start()
    await h.press("disconnect")
    assert not h.runtime.is_connected

    # The startup reply arrives while a redundant write would still be pacing.
    monkeypatch.setattr(KomfyDSeatingProfile, "write_spacing_s", 0.08)
    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 0.25)
    replied = asyncio.Event()
    startup_queries = 0

    def answer_startup():
        h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "460000"))
        replied.set()

    def observe(opcode):
        nonlocal startup_queries
        if opcode != 0x46:
            return False
        startup_queries += 1
        if startup_queries == 1:
            hass.loop.call_later(0.02, answer_startup)
        return True  # A second query would never receive a reply.

    h.on_control = observe
    await h.press("komfyd_seating_upright")
    assert replied.is_set()
    assert startup_queries == 1
    h.expect(0x46, 0x1F, 0x1C)


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_stop_abandons_startup_query_used_by_movement(
    hass,
    mock_bleak_client,
    monkeypatch,
):
    monkeypatch.setattr(KomfyDSeatingProfile, "lock_query_timeout_s", 1)
    h = SeatingHarness(hass, mock_bleak_client, entry_data(5, 0x1123))
    h.on_control = lambda opcode: opcode == 0x46
    await h.start()

    lock_updated = h.runtime.controller._lock_updated
    wait = lock_updated.wait
    waiting = asyncio.Event()

    async def observe_wait():
        waiting.set()
        return await wait()

    monkeypatch.setattr(lock_updated, "wait", observe_wait)
    motion = hass.async_create_task(h.press("komfyd_seating_upright"))
    await asyncio.wait_for(waiting.wait(), 1)
    await h.press("stop")
    await motion
    h.expect()

    h.notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex(REPLY_HEADER + "460000"))
    assert h.runtime.controller_state[LOCK_STATUS] is None
    h.on_control = None
    await h.press("komfyd_seating_upright")
    h.expect(0x46, 0x1F, 0x1C)
