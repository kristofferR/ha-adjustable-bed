"""The Mok Planet SDC100 bed, from its advertisement to the frames a user sends."""

from __future__ import annotations

import asyncio
import json
import struct
import zlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.components.bluetooth.match import IntegrationMatcher
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import mok_planet
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import mok_planet as codec
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.discovery_hints import manifest_matchers
from custom_components.adjustable_bed.discovery_log import async_get_discovery_log
from custom_components.adjustable_bed.profiles import mok_planet as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.support_bundle import _nearby_device_snapshot
from custom_components.adjustable_bed.support_report import _get_bluetooth_info
from tests.form_helpers import start_new_bed
from tests.mok_planet_vectors import ADVERTISEMENTS

BED = const.BED_TYPE_MOK_PLANET
ADDRESS = "AA:BB:CC:DD:EE:78"
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
SHARED = ["0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe5-0000-1000-8000-00805f9b34fb"]
SERIAL = "C1000000001"  # As Home Assistant splits it: the first two letters are the company ID.

BACK_UP, BACK_DOWN, LEGS_UP, LEGS_DOWN = "020100", "010100", "020101", "010101"
STOP_BACK, STOP_LEGS, STOP_ALL = "000000", "000001", "0000ff"
DEMO_ON, DEMO_OFF = "demo 01", "demo 00"
# Shortened protocol waits, in milliseconds. A tap outlasts a silent bed's reply wait.
TAP_MS, REPLY_MS = 60, 30


def advertisement(record: str, *, services: list[str] | None = None) -> BluetoothServiceInfoBleak:
    """One packet as Home Assistant delivers it."""
    raw = bytes.fromhex(record)
    packet = parse_advertisement_data((raw,))
    device = BLEDevice(ADDRESS, packet.local_name, {})
    return BluetoothServiceInfoBleak(
        name=packet.local_name or ADDRESS, address=ADDRESS, rssi=-60,
        manufacturer_data=dict(packet.manufacturer_data), service_data=dict(packet.service_data),
        service_uuids=[*packet.service_uuids, *(services or [])], source="local", device=device,
        advertisement=MagicMock(local_name=packet.local_name), connectable=True, time=0,
        tx_power=None, raw=raw,
    )


class Link:
    """One Bluetooth connection to the bed."""

    def __init__(self, bed: Bed, on_disconnect: Callable[[Any], None]) -> None:
        self.bed, self.on_disconnect = bed, on_disconnect
        self.is_connected = True
        self.address, self.mtu_size = ADDRESS, 517
        self.buffer = b""
        self.reports_errors = True
        self.stalled = False
        self.notify: Callable[[Any, bytearray], None] | None = None
        self.services = [
            SimpleNamespace(uuid=service, characteristics=[
                SimpleNamespace(uuid=char, properties=properties, handle=handle, descriptors=[])
            ])
            for handle, (service, char, properties) in enumerate((
                (SHARED[0], NOTIFY, ["notify"]), (SHARED[1], WRITE, bed.properties),
            ))
        ]

    async def start_notify(self, char, callback, **_kwargs) -> None:
        assert char.uuid == NOTIFY
        self.notify = callback

    async def stop_notify(self, char) -> None:
        assert char.uuid == NOTIFY
        if self.stalled:
            await asyncio.Event().wait()
        self.notify = None

    async def read_gatt_char(self, char, **_kwargs) -> bytearray:
        raise BleakError("Not readable")

    async def write_gatt_char(self, char, data, response) -> None:
        assert char.uuid == WRITE and self.notify is not None
        assert response is ("write-without-response" not in self.bed.properties)
        if not self.is_connected:
            raise BleakError("Not connected")
        await asyncio.sleep(0)
        if self.stalled:
            await asyncio.Event().wait()
        if self.bed.refuse(bytes(data)):
            if self.reports_errors:
                raise BleakError("Refused")
            return
        self.buffer += data
        self.bed.pieces += 1
        self.bed.wrote.set()
        if self.buffer.endswith(b"$_@-"):
            frame, self.buffer = self.buffer, b""
            self.bed.receive(self, frame)

    def drop(self) -> None:
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()


class Bed:
    """The receiver, across every connection to it."""

    def __init__(self) -> None:
        self.properties = ["write-without-response", "write"]
        self.replies = True
        self.reachable = True
        self.writes: list[str] = []
        self.sequences: list[int] = []
        self.times: list[float] = []
        self.links: list[Link] = []
        self.pieces = 0
        self.link: Link | None = None
        self.wrote = asyncio.Event()
        self.refuse: Callable[[bytes], bool] = lambda _data: False

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        if not self.reachable:
            raise BleakError("Out of range")
        self.link = Link(self, disconnected_callback)
        return self.link

    def receive(self, link: Link, frame: bytes) -> None:
        sequence, message = struct.unpack_from(">HH", frame, 11)
        content = frame[15:-8]
        if frame != codec.Request(message, content).frame(sequence):
            self.writes.append("broken")
            return
        self.writes.append({0x2500: "", 0x25F1: "demo "}[message] + content.hex())
        self.sequences.append(sequence)
        self.times.append(asyncio.get_running_loop().time())
        self.links.append(link)
        if self.replies and link.notify is not None:
            head = bytearray(frame[:15])
            head[6] = 3
            body = bytes(head) + b"\0\0"
            reply = body + zlib.crc32(body).to_bytes(4) + codec.END
            link.notify(None, bytearray(reply[:20]))
            link.notify(None, bytearray(reply[20:]))

    async def saw(self, frames: int) -> None:
        """Wait until this many whole frames arrived."""
        async with asyncio.timeout(5):
            while len(self.writes) < frames:
                self.wrote.clear()
                await self.wrote.wait()


@pytest.fixture
def bed(mock_coordinator_connected, monkeypatch) -> Bed:
    receiver = Bed()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=receiver.connect),
    )
    monkeypatch.setattr(app, "TAP_MS", TAP_MS)
    monkeypatch.setattr(app, "ANTI_SNORE_DEMO_MS", TAP_MS)
    monkeypatch.setattr(codec, "PIECE_GAP_MS", 1)
    monkeypatch.setattr(codec, "reply_wait_ms", lambda _frame: REPLY_MS)
    return receiver


async def setup(hass: HomeAssistant, bed: Bed) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_MOTOR_COUNT: 2, const.CONF_HAS_MASSAGE: False,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_PREFERRED_ADAPTER: "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not bed.writes  # Connecting only subscribes.
    return entry


def entity(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, sorted(e.unique_id for e in er.async_get(hass).entities.values())
    return found


async def act(hass: HomeAssistant, domain: str, service: str, key: str) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity(hass, domain, key)}, blocking=True
    )


async def enable_demo(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    registry = er.async_get(hass)
    row = registry.async_get(entity(hass, "button", "mok_planet_anti_snore_demo"))
    assert row is not None and row.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    registry.async_update_entity(row.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def hold(hass: HomeAssistant, entry: MockConfigEntry, **kwargs: Any) -> asyncio.Task[Any]:
    return asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda ctrl: ctrl.hold_control("back_up", 9_000), **kwargs,
    ))


# Discovery and setup


@pytest.mark.parametrize(("record", "found"), ADVERTISEMENTS.values(), ids=list(ADVERTISEMENTS))
def test_the_whole_serial_number_identifies_the_bed(record, found):
    info = advertisement(record)
    for result in (detect_new_bed(info), detect_bed_type_detailed(info)):
        assert (result.bed_type == BED) is found
        if found:
            assert result.ambiguous_types is None and result.confidence > 0.9
            assert result.signals == ["manufacturer:mok_planet"]


@pytest.mark.parametrize(("record", "found"), ADVERTISEMENTS.values(), ids=list(ADVERTISEMENTS))
def test_home_assistant_starts_discovery_for_the_serial_number(record, found):
    gate = IntegrationMatcher([
        {"domain": DOMAIN, **matcher} for matcher in manifest_matchers()
        if matcher.get("manufacturer_id") == 0x4453
    ])
    gate.async_setup()
    # Home Assistant only compares the first bytes, so a malformed serial number gets this far.
    starts = found or record in {ADVERTISEMENTS[key][0] for key in ("too short", "not a serial number")}
    assert (DOMAIN in gate.match_domains(advertisement(record))) is starts


def test_the_shared_services_alone_change_nothing():
    """Many beds have these services, and the serial number is what tells this one apart."""
    plain = detect_new_bed(advertisement("020106", services=SHARED))
    assert BED not in (plain.bed_type, *(plain.ambiguous_types or ()))
    record, _ = ADVERTISEMENTS["serial number"]
    assert detect_new_bed(advertisement(record, services=SHARED)).bed_type == BED


async def test_discovery_leads_to_setup_without_a_layout_question(
    hass, enable_custom_integrations
):
    record, _ = ADVERTISEMENTS["serial number"]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=advertisement(record)
    )
    assert result["step_id"] == "bluetooth_confirm"
    assert result["data_schema"]({})[const.CONF_BED_TYPE] == BED
    hass.config_entries.flow.async_abort(result["flow_id"])

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", BED, ADDRESS)
    assert form["step_id"] == "finish_settings"
    assert not {str(key) for key in form["data_schema"].schema} & {
        const.CONF_MOTOR_COUNT, const.CONF_HAS_MASSAGE, const.CONF_PROTOCOL_VARIANT,
    }
    assert not const.requires_pairing(BED)
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    assert finish.call_args.args[0][const.CONF_BED_TYPE] == BED


async def test_a_device_without_the_controls_is_explained(hass, bed):
    controller_link = Link(bed, lambda _link: None)
    controller_link.services = controller_link.services[:1]
    from custom_components.adjustable_bed.beds.mok_planet import MokPlanetController

    controller = MokPlanetController(MagicMock(client=controller_link, hass=hass, address=ADDRESS))
    with pytest.raises(HomeAssistantError) as error:
        await controller.async_on_connect(MagicMock())
    assert error.value.translation_key == "mok_planet_receiver"


# Movement


async def test_a_press_is_one_frame_and_one_stop_for_its_section(hass, bed):
    await setup(hass, bed)
    for service, key in (
        ("open_cover", "back"), ("close_cover", "back"), ("open_cover", "legs"), ("close_cover", "legs"),
    ):
        await act(hass, "cover", service, key)
    assert bed.writes == [
        BACK_UP, STOP_BACK, BACK_DOWN, STOP_BACK, LEGS_UP, STOP_LEGS, LEGS_DOWN, STOP_LEGS,
    ]
    assert bed.sequences == list(range(8))


@pytest.mark.parametrize(("key", "frame"), [
    ("preset_reading", "140000"), ("mok_planet_comfort", "150000"), ("preset_flat", "160000"),
    ("mok_planet_sit_up", "170000"), ("mok_planet_sleep_aid", "180000"),
    ("mok_planet_stretch", "190000"),
])
async def test_a_mode_runs_until_stop_ends_everything(hass, bed, key, frame):
    await setup(hass, bed)
    await act(hass, "cover", "open_cover", "legs")
    await act(hass, "button", "press", key)
    assert bed.writes == [LEGS_UP, STOP_LEGS, frame]
    await act(hass, "button", "press", "stop")
    assert bed.writes[3:] == [STOP_ALL]


async def test_stop_names_the_last_section_and_everything_before_any(hass, bed):
    await setup(hass, bed)
    await act(hass, "button", "press", "stop")
    await act(hass, "cover", "open_cover", "legs")
    await act(hass, "button", "press", "stop")
    await act(hass, "cover", "open_cover", "back")
    await act(hass, "button", "press", "stop")
    assert bed.writes == [
        STOP_ALL, LEGS_UP, STOP_LEGS, STOP_LEGS, BACK_UP, STOP_BACK, STOP_BACK,
    ]


@pytest.mark.parametrize("ending", ["stop", "caller", "unload"])
async def test_a_hold_that_ends_early_still_sends_stop(hass, bed, ending):
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    await bed.saw(1)
    async with asyncio.timeout(3):
        if ending == "stop":
            await act(hass, "button", "press", "stop")
        elif ending == "caller":
            task.cancel()
        else:
            await hass.config_entries.async_unload(entry.entry_id)
        await asyncio.wait((task,))
    assert bed.writes[:2] == [BACK_UP, STOP_BACK]
    assert set(bed.writes[2:]) <= {STOP_BACK}


@pytest.mark.parametrize("lease", [None, HoldLease("card", 1, "back_up", 5)])
async def test_a_lost_link_is_reopened_to_send_stop(hass, bed, lease):
    entry = await setup(hass, bed)
    task = hold(hass, entry, **({"lease": lease} if lease else {}))
    await bed.saw(1)
    lost = bed.link
    assert lost is not None
    lost.drop()
    async with asyncio.timeout(3):
        await asyncio.wait((task,))
    if lease is None:
        assert isinstance(task.exception(), HomeAssistantError)
    assert bed.writes == [BACK_UP, STOP_BACK]
    assert bed.links[0] is lost and bed.links[1] is not lost
    # The app counts on across connections.
    assert bed.sequences == [0, 1]


async def test_a_link_that_stops_answering_is_replaced_to_send_stop(hass, bed, monkeypatch):
    monkeypatch.setattr(mok_planet, "_WRITE_TIMEOUT", 0.05)
    entry = await setup(hass, bed)
    task = asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda ctrl: ctrl.hold_control("back_up", 100)
    ))
    await bed.saw(1)
    stalled = bed.link
    assert stalled is not None and stalled.is_connected
    stalled.stalled = True
    async with asyncio.timeout(3):
        await task
    assert bed.writes == [BACK_UP, STOP_BACK]
    assert not stalled.is_connected and bed.links[1] is not stalled


async def test_an_unreachable_bed_reports_that_stop_was_not_sent(hass, bed, caplog):
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    await bed.saw(1)
    bed.reachable = False
    assert bed.link is not None
    bed.link.drop()
    with pytest.raises(HomeAssistantError):
        await task
    assert bed.writes == [BACK_UP]
    assert "Could not stop the bed after a failed movement" in caplog.text
    # The next connection ends the movement before anything else, whatever opened it.
    bed.reachable = True
    await act(hass, "button", "press", "preset_flat")
    assert bed.writes == [BACK_UP, STOP_BACK, "160000"]


@pytest.mark.parametrize("reported", [True, False])
async def test_stop_is_sent_again_when_its_own_link_drops(hass, bed, reported):
    """A write without response can also succeed on a link that is gone."""
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_flat")
    link = bed.link
    assert link is not None

    def drop(data: bytes) -> bool:
        """Lose the link before the second piece of STOP."""
        if len(data) < 20 and bed.link is link:
            link.drop()
            return True
        return False

    bed.refuse = drop
    link.reports_errors = reported
    await act(hass, "button", "press", "stop")
    assert bed.writes == ["160000", STOP_ALL]
    assert bed.links[1] is not link


async def test_a_mode_cancelled_during_its_frame_is_stopped(hass, bed, monkeypatch):
    monkeypatch.setattr(codec, "PIECE_GAP_MS", 40)
    entry = await setup(hass, bed)
    task = asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda ctrl: ctrl.start_mode("comfort")
    ))
    async with asyncio.timeout(3):
        while not bed.pieces:
            await asyncio.sleep(0)
        await hass.config_entries.async_unload(entry.entry_id)
        await asyncio.wait((task,))
    assert bed.writes == ["150000", STOP_ALL]


# Frames


async def test_a_silent_bed_gets_the_next_frame_after_the_wait(hass, bed):
    bed.replies = False
    bed.properties = ["write"]
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_flat")
    await act(hass, "button", "press", "stop")
    assert bed.writes == ["160000", STOP_ALL]
    assert bed.times[1] - bed.times[0] >= REPLY_MS / 1000 * 0.9


async def test_a_reply_ends_the_wait(hass, bed, monkeypatch):
    monkeypatch.setattr(codec, "reply_wait_ms", lambda _frame: 60_000)
    await setup(hass, bed)
    async with asyncio.timeout(5):
        await act(hass, "button", "press", "preset_flat")
        await act(hass, "button", "press", "stop")
    assert bed.writes == ["160000", STOP_ALL]


async def test_a_cancelled_press_does_not_leave_half_a_frame(hass, bed, monkeypatch):
    """The bed would join STOP to the half and drop it."""
    monkeypatch.setattr(codec, "PIECE_GAP_MS", 40)
    entry = await setup(hass, bed)
    task = hold(hass, entry)
    async with asyncio.timeout(3):
        while not bed.pieces:
            await asyncio.sleep(0)
        assert not bed.writes
        task.cancel()
        await asyncio.wait((task,))
    assert bed.writes == [BACK_UP, STOP_BACK]


async def test_stop_is_repeated_after_a_frame_whose_end_was_lost(hass, bed):
    entry = await setup(hass, bed)
    refused = [True]
    bed.refuse = lambda data: len(data) < 20 and bool(refused) and refused.pop()
    with pytest.raises(HomeAssistantError):
        await hold(hass, entry)
    # The first STOP closes the half frame. The bed hears the second.
    assert bed.writes == ["broken", STOP_BACK]


async def test_sequence_numbers_wrap(hass, bed):
    await setup(hass, bed)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    controller = entry_runtime(hass, entry.entry_id).controller
    controller._session.sequence = 125
    for _ in range(3):
        await act(hass, "button", "press", "preset_flat")
    assert bed.sequences == [125, 126, 0]


# Anti-snore demonstration


async def test_the_demonstration_ends_by_itself(hass, bed):
    await enable_demo(hass, await setup(hass, bed))
    await act(hass, "button", "press", "mok_planet_anti_snore_demo")
    assert bed.writes == [DEMO_ON, DEMO_OFF]


async def test_stop_ends_the_demonstration(hass, bed, monkeypatch):
    monkeypatch.setattr(app, "ANTI_SNORE_DEMO_MS", 9_000)
    await enable_demo(hass, await setup(hass, bed))
    demo = asyncio.create_task(act(hass, "button", "press", "mok_planet_anti_snore_demo"))
    await bed.saw(1)
    async with asyncio.timeout(3):
        await act(hass, "button", "press", "stop")
        await asyncio.wait((demo,))
    assert bed.writes == [DEMO_ON, DEMO_OFF, STOP_ALL]


# Privacy


async def test_no_report_or_log_shows_the_serial_number(hass, bed, caplog):
    caplog.set_level("DEBUG", logger="custom_components.adjustable_bed")
    record, _ = ADVERTISEMENTS["serial number"]
    info = advertisement(record)
    assert info.manufacturer_data == {0x4453: SERIAL.encode()}
    detect_new_bed(info)
    entry = await setup(hass, bed)
    log = async_get_discovery_log(hass)
    await log.async_record(
        address=ADDRESS, name=None, service_uuids=[], bed_type=BED, confidence=0.99,
        manufacturer_data=info.manufacturer_data, signals=["manufacturer:mok_planet"],
    )
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    with patch(
        "custom_components.adjustable_bed.support_report.find_service_info_by_address",
        return_value=(info, True),
    ), patch(
        "custom_components.adjustable_bed.diagnostics.find_service_info_by_address",
        return_value=(info, True),
    ):
        reports = [
            await async_get_config_entry_diagnostics(hass, entry),
            await _get_bluetooth_info(hass, entry_runtime(hass, entry.entry_id)),
            runner._service_info_snapshot_to_dict(info, True, selected_for_connection=True),
            _nearby_device_snapshot(info, ADDRESS),
            await log.async_all(),
        ]
    text = json.dumps(reports, default=str) + caplog.text
    assert "manufacturer:mok_planet" in text  # Reports still say what was recognized.
    assert SERIAL not in text and SERIAL.encode().hex() not in text.lower()
    assert SERIAL[1:] not in text
