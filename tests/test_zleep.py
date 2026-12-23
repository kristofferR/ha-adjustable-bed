"""ZLEEP AI setup, links, safety rules and entities against a simulated device."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, coordinator_connection
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits, reads_positions
from custom_components.adjustable_bed.beds.zleep import link
from custom_components.adjustable_bed.beds.zleep.link import resolve
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import zleep as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.diagnostic_payloads import format_mapping_payloads
from custom_components.adjustable_bed.discovery_hints import started_by_foreign_service_data
from custom_components.adjustable_bed.discovery_log import DiscoveryLog
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import zleep as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from custom_components.adjustable_bed.unsupported import (
    build_misidentified_issue_url,
    capture_device_info,
)
from scripts.wire_beds.zleep import _PROGRAMS, Zleep
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import start_new_bed
from tests.test_detection import _make_service_info

ADDRESS = "AA:BB:CC:DD:EE:FF"
MODELS = tuple(app.PROFILES)


def advertise(model: str, *, main: bool = True, program: str | None = None) -> MagicMock:
    # Home Assistant names a device that sends no name by its address.
    info = _make_service_info(name=ADDRESS, address=ADDRESS)
    info.device.name = info.advertisement.local_name = None
    info.raw = None
    pid = "009bf1e5" if main else "ffffffff"
    record = "0301" + pid + "a1b2c3d4e5f6" + (program or _PROGRAMS[model]) + "0000000021" + "00"
    info.service_data = {wire.ADVERTISEMENT: bytes.fromhex(record)}
    return info


def message(name: str, *values: tuple[int, int, Any]) -> bytes:
    params = [{"siid": siid, "piid": piid, "value": value} for siid, piid, value in values]
    return json.dumps({"method": name, "params": params}).encode() + b"\r\n"


class Bench:
    """One configured product, its simulated device and Home Assistant's view of both."""

    def __init__(self, hass: Any, client: Any, device: Zleep, entry: MockConfigEntry) -> None:
        self.hass, self.client, self.device, self.entry = hass, client, device, entry
        self.receive: Any = None
        self.writes: list[Any] = []
        # Raises or waits before a message reaches the device.
        self.gate: Any = None

    @property
    def coordinator(self) -> Any:
        return entry_runtime(self.hass, self.entry.entry_id)

    @property
    def controller(self) -> Any:
        return self.coordinator.controller

    def report(self, *values: tuple[int, int, Any]) -> None:
        self.receive(None, bytearray(message("properties_changed", *values)))

    async def settle(self) -> None:
        """Let the connection's own reads finish.

        A read that gives way to a waiting command goes on at the next poll, 10 s later.
        """
        async with asyncio.timeout(30):
            while (
                (controller := self.controller) is None
                or not controller._clock_tries or controller._pending
                or self.reading_nights(controller)
            ):
                await asyncio.sleep(0)
        self.writes.clear()

    @staticmethod
    def reading_nights(controller: Any) -> bool:
        nights = controller._nights
        return nights is not None and any(m.checked is None for m in nights._sleepers.values())

    async def drop(self) -> None:
        self.client.is_connected = False
        self.device.respond("disconnect", "-", b"", 0, lambda *_: None)
        if self.entry.state is ConfigEntryState.LOADED:
            self.coordinator._on_disconnect(self.client)

    def entity(self, domain: str, key: str) -> str:
        rows = er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id)
        found = [row.entity_id for row in rows if row.domain == domain and row.unique_id.endswith(f"_{key}")]
        assert len(found) == 1, (domain, key, found)
        return found[0]

    def keys(self, domain: str) -> set[str]:
        rows = er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id)
        return {row.unique_id for row in rows if row.domain == domain}

    def state(self, domain: str, key: str) -> str:
        found = self.hass.states.get(self.entity(domain, key))
        assert found is not None
        return found.state

    async def do(self, domain: str, service: str, key: str, **data: Any) -> list[Any]:
        self.writes.clear()
        await self.hass.services.async_call(
            domain, service, {"entity_id": self.entity(domain, key), **data}, blocking=True
        )
        return self.sent()

    async def act(self, service: str, **data: Any) -> list[Any]:
        rows = er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id)
        device = next(row.device_id for row in rows if row.device_id)
        self.writes.clear()
        await self.hass.services.async_call(
            const.DOMAIN, service, {"device_id": [device], **data}, blocking=True
        )
        return self.sent()

    async def confirm(self, key: str) -> list[Any]:
        """Press a button the way the card does after its question."""
        self.writes.clear()
        await self.hass.services.async_call(
            const.DOMAIN, "press_confirmed",
            {"entity_id": self.entity("button", key), "confirmed": True}, blocking=True,
        )
        return self.sent()

    def sent(self) -> list[Any]:
        """Commands as (siid, piid, value) and actions as (siid, "action", id), without reads."""
        found = []
        for item in self.writes:
            if item["method"] == "control":
                (p,) = item["params"]
                found.append((p["siid"], p["piid"], p["value"]))
            elif item["method"] == "action":
                found.append((item["params"]["siid"], "action", item["params"]["aiid"]))
        return found


@pytest.fixture
def bench(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations, monkeypatch
):
    """Set up a product through its setup question and connect it."""
    client = mock_bleak_client
    for name in ("WRITE_GAP_S", "CLOCK_GAP_S", "REPORT_GAP_S", "NOTIFY_SETTLE_S"):
        monkeypatch.setattr(app, name, 0)

    async def start(
        model: str, *, layout: str = "zleep", change: Any = None, main: bool = True,
        mode: str = const.CONNECTION_MODE_IDLE, app_type: str = "zleep",
        receiver: type[Zleep] = Zleep, program: str | None = None,
    ) -> Bench:
        gatt = case(layout)[1] if layout == "zleep" else case("zleep:a8")[1]
        client.services = FakeServices(gatt)
        client.address = ADDRESS
        io = resolve(client)
        device = receiver(model, io.uuid)
        if change is not None:
            change(device)
        info = advertise(model, main=main, program=program)
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_k: info)
        flow = AdjustableBedConfigFlow()
        flow.hass, flow.context = hass, {}
        flow._discovery_info = info
        form = await start_new_bed(flow, "typed", app_type, ADDRESS)
        assert form["step_id"] == "profile_questions"
        if program is None and (main or app_type == "zleep"):
            answers = form["data_schema"]({})
            assert answers == {const.CONF_PROTOCOL_VARIANT: model}, "the advertisement names the model"
        else:
            with pytest.raises(Exception, match="required"):
                form["data_schema"]({})
            answers = {const.CONF_PROTOCOL_VARIANT: model}
        form = await flow.async_step_profile_questions(answers)
        with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
            await flow.async_step_finish_settings({"name": "Bed"})
        data = {
            **finish.call_args.args[0], "address": ADDRESS, "name": "Bed",
            const.CONF_CONNECTION_MODE: mode,
        }
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Bed", unique_id=ADDRESS, data=data,
            version=AdjustableBedConfigFlow.VERSION,
            minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
        )
        made = Bench(hass, client, device, entry)
        clock = iter(range(0, 10**9, 1000))

        def notify(_uuid: str, data: bytes) -> None:
            made.receive(None, bytearray(data))

        async def subscribe(_char: Any, callback: Any) -> None:
            made.receive = callback
            device.phase = "offline"
            device.respond("subscribe", io.uuid, b"", next(clock), notify)

        async def write(char: Any, frame: bytes, *, response: bool) -> None:
            assert char.handle == io.handle
            assert response is ("write-without-response" not in io.properties)
            if frame[:1] == b"{":
                made.writes.append(json.loads(frame))
                if made.gate is not None:
                    await made.gate(made.writes[-1])
            device.respond("write", char.uuid, bytes(frame), next(clock), notify)

        client.start_notify = AsyncMock(side_effect=subscribe)
        client.stop_notify = AsyncMock()
        client.disconnect = AsyncMock(side_effect=made.drop)
        client.write_gatt_char = AsyncMock(side_effect=write)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert await made.coordinator.async_connect()
        await made.settle()
        await hass.async_block_till_done()
        return made

    return start


# --- Discovery and setup -----------------------------------------------------


@pytest.mark.parametrize("model", MODELS)
def test_a_new_device_is_offered_by_its_program_number(model: str) -> None:
    result = detect_new_bed(advertise(model))
    assert result.bed_type == "zleep" and result.confidence < 0.7
    assert result.ambiguous_types == [const.BED_TYPE_LUNA, const.BED_TYPE_SLEEPONE]
    # A bed already set up with Luna keeps its review as it was.
    assert detect_bed_type_detailed(advertise(model)).bed_type == const.BED_TYPE_LUNA


async def test_discovery_offers_zleep_and_ignores_other_makers_records(
    hass, enable_custom_integrations
):
    manager = hass.config_entries.flow
    known = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=advertise("k1")
    )
    assert known["type"] is FlowResultType.FORM and known["step_id"] == "bluetooth_disambiguate"
    options = known["data_schema"].schema["bed_type_choice"].config["options"]
    assert {option["value"] for option in options[:3]} == {
        "zleep", const.BED_TYPE_SLEEPONE, const.BED_TYPE_LUNA,
    }
    manager.async_abort(known["flow_id"])

    other = advertise("k1", program="12345678")
    other.name = other.device.name = "Mesh Lamp"
    # Luna's app takes any such record, so a picked device still offers it.
    assert detect_new_bed(other).bed_type == const.BED_TYPE_LUNA
    ignored = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=other
    )
    assert ignored["type"] is FlowResultType.ABORT and ignored["reason"] == "not_supported"
    # A name only detection reads did not start this discovery; one the manifest admits did.
    other.name = "Room ZXA-123"
    ignored = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=other
    )
    assert ignored["type"] is FlowResultType.ABORT and ignored["reason"] == "not_supported"
    assert started_by_foreign_service_data(other, "cnzxa")
    other.name = "ZXA-123"
    assert not started_by_foreign_service_data(other, "cnzxa")
    other.name = "Mesh Lamp"
    # Its own service still starts discovery for Luna.
    other.service_uuids = [wire.ALTERNATE_SERVICE]
    offered = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=other
    )
    assert offered["type"] is FlowResultType.FORM
    manager.async_abort(offered["flow_id"])


@pytest.mark.parametrize(("model", "kind"), (
    ("k1", DeviceKind.BED), ("a12", DeviceKind.MATTRESS), ("a8", DeviceKind.MATTRESS),
    ("a6", DeviceKind.MATTRESS), ("p1", DeviceKind.PILLOW), ("p2", DeviceKind.PILLOW),
))
async def test_every_product_sets_up_connects_and_runs(bench, model, kind) -> None:
    made = await bench(model)
    traits = bed_traits("zleep", model)
    assert traits.kind is kind and traits.connection_mode == const.CONNECTION_MODE_IDLE
    assert traits.position_feedback is reads_positions(made.entry.data) is (model == "k1")
    assert made.entry.data[const.CONF_PROTOCOL_VARIANT] == model
    assert bool(made.keys("cover")) is (model == "k1")
    assert made.controller.protocol_diagnostics["model"] == app.CHOICES[model]
    assert "firmware" in made.controller.protocol_diagnostics
    assert (await made.act("sync_clock"))[0][1] == 4


async def test_setup_without_an_advertisement_asks_for_the_model(hass, monkeypatch) -> None:
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_k: None)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", "zleep", ADDRESS)
    assert form["step_id"] == "profile_questions"
    with pytest.raises(Exception, match="required"):
        form["data_schema"]({})


# --- The link ----------------------------------------------------------------


async def test_the_last_control_service_wins(bench) -> None:
    made = await bench("a8", layout="both")
    assert made.controller.control_characteristic_uuid == wire.ALTERNATE_IO
    client = SimpleNamespace(services=FakeServices(case("zleep")[1]))
    assert resolve(client).uuid == wire.IO
    client.services.get_characteristic(wire.IO).properties = ["read"]
    with pytest.raises(BedNotConnectedError):
        resolve(client)


async def test_bluez_is_asked_for_the_negotiated_message_size(bench, monkeypatch) -> None:
    backend = SimpleNamespace(_acquire_mtu=AsyncMock(), mtu_size=247)
    monkeypatch.setattr(link, "native_bluez_backend", lambda _client: backend)

    made = await bench("a12")
    backend._acquire_mtu.assert_not_awaited()
    await made.drop()
    io = resolve(made.client)
    io.max_write_without_response_size = 20
    io.properties = ["notify", "write-without-response"]
    assert await made.act("sync_clock")
    backend._acquire_mtu.assert_awaited_once()

    # Without an answer the size stays at the default, which no message fits.
    await made.drop()
    backend._acquire_mtu.side_effect = BleakError("busy")
    with pytest.raises(HomeAssistantError):
        await made.act("sync_clock")


async def test_a_secondary_module_reads_one_property_per_message(bench) -> None:
    made = await bench("p1", main=False)
    made.writes.clear()
    await made.controller.async_refresh_diagnostics()
    assert len(made.writes) == len(app.PROFILES["p1"].refresh)
    assert all(len(item["params"]) == 1 for item in made.writes)


@pytest.mark.parametrize("fault", ("silent", "rejected", "other_model", "no_advertisement"))
async def test_a_failed_handshake_sends_no_command(bench, monkeypatch, fault) -> None:
    made = await bench("k1")
    await made.drop()
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    if fault == "silent":
        made.device._authenticate = lambda *_: None
    elif fault == "rejected":
        made.device._authenticate = lambda data, notify: notify("", bytes.fromhex("8300"))
    elif fault == "other_model":
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_k: advertise("p1"))
    else:
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_k: None)
    with pytest.raises(HomeAssistantError):
        await made.act("hold_control", control="back_up", duration=0.1)
    assert made.writes == []
    assert made.coordinator.controller is None


async def test_private_values_stay_out_of_captures(bench, caplog) -> None:
    caplog.set_level("DEBUG")
    made = await bench("a12")
    seen: list[bytes] = []
    made.controller.set_raw_notify_callback(lambda _uuid, data: seen.append(data))
    made.report((3, 4, 87), (3, 7, 13))
    made.report((1, 3, "SERIAL-1"))
    assert seen == [] and "SERIAL-1" not in caplog.text
    made.report((5, 1, 40))
    assert len(seen) == 1
    diagnostics = json.dumps(made.controller.protocol_diagnostics)
    trace = json.dumps(list(made.coordinator.command_trace), default=str)
    for text in (diagnostics, trace, caplog.text):
        assert "a1b2c3d4e5f6" not in text.lower() and "a6b7c2d3e4f5" not in text.lower()
    for key in made.controller._live_keys[:12]:
        assert redact_data({str(key): 58}) == {str(key): "<int>"}, key


async def test_the_advertised_address_stays_out_of_every_export(
    hass, enable_custom_integrations, caplog
) -> None:
    caplog.set_level("DEBUG")
    info = advertise("k1")
    record = info.service_data[wire.ADVERTISEMENT]
    info.manufacturer_data = {wire.COMPANY: record, 0x0001: b"other"}
    flow = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    hass.config_entries.flow.async_abort(flow["flow_id"])
    log = DiscoveryLog(hass)
    await log.async_record(
        address=ADDRESS, name=None, service_uuids=[], manufacturer_data=info.manufacturer_data,
        bed_type="zleep", confidence=0.6, signals=[],
    )
    exports = (
        json.dumps(await log.async_all()),
        build_misidentified_issue_url(capture_device_info(info), "zleep", 0.6, []),
        json.dumps(format_mapping_payloads(info.manufacturer_data)),
    )
    for text in exports:
        assert b"other".hex() in text
    service_data = json.dumps(redact_data({"service_data": format_mapping_payloads(info.service_data)}))
    # What BlueZ and Home Assistant themselves log about an advertisement.
    logged = [
        sanitize_log_message(line) for line in (
            f"PropertiesChanged {{'ServiceData': <dbus_fast.signature.Variant ('a{{sv}}', "
            f"{{'{wire.ADVERTISEMENT}': {record!r}}})>}}",
            f"PropertiesChanged {{'ManufacturerData': {{{wire.COMPANY}: {record!r}}}}}",
            f"BluetoothServiceInfoBleak(manufacturer_data={{}}, service_data={info.service_data})",
        )
    ]
    for text in (*exports, *logged, service_data, caplog.text):
        assert "a1b2c3d4e5f6" not in text.lower() and r"\xa1\xb2" not in text


@pytest.mark.parametrize("channel", wire.ROLES.values())
async def test_a_raw_capture_hides_the_property_channel(hass, channel) -> None:
    """Without a controller nothing separates sleep readings from other properties."""
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    await runner._handle_notification(channel, message("event", (3, 4, 62)))
    assert [item.data_hex for item in runner._notifications] == [REDACTED]
    # A controller forwards only the messages it checked.
    runner._using_coordinator_connection = True
    await runner._handle_notification(channel, message("event", (5, 1, 40)))
    assert b"event" in bytes.fromhex(runner._notifications[-1].data_hex)


# --- The motor bed -----------------------------------------------------------


async def test_optional_parts_follow_the_beds_own_report(bench) -> None:
    def plain(device: Zleep) -> None:
        device.state |= {(8, 5): False, (8, 6): False}

    made = await bench("k1", change=plain)
    assert made.controller.axes == ("back", "legs")
    assert not made.controller.supports_massage
    assert made.entry.data["capabilities"]["zleep"] == {"model": "k1", "features": []}
    made.report((8, 5, True), (8, 6, True))
    assert made.controller.axes == ("back", "legs", "lumbar")
    assert made.controller.supports_massage
    # The report itself is stored, without waiting for a command.
    assert made.entry.data["capabilities"]["zleep"]["features"] == ["lumbar", "massage"]


async def test_a_press_starts_once_and_stops_on_release(bench) -> None:
    made = await bench("k1")
    assert await made.act("hold_control", control="legs_down", duration=0.1) == [
        (11, 3, 2), (11, 3, 0),
    ]
    with pytest.raises(ServiceValidationError):
        await made.act("hold_control", control="legs_down", duration=10.1)


async def test_stop_ends_a_held_axis_first(bench) -> None:
    made = await bench("k1")
    made.writes.clear()
    hold = asyncio.create_task(made.coordinator.async_execute_controller_command(
        lambda c: c.hold_control("lumbar_up", 9000)
    ))
    while not made.sent():
        await asyncio.sleep(0)
    await made.coordinator.async_stop_command()
    await asyncio.gather(hold, return_exceptions=True)
    sent = made.sent()
    assert sent[:2] == [(11, 2, 1), (11, 2, 0)]
    assert {(11, 1, 0), (11, 2, 0), (11, 3, 0)} <= set(sent)
    assert not made.controller.requests_connection_recovery


async def test_a_lost_link_owes_its_stop_to_the_next_one(bench) -> None:
    made = await bench("k1")
    made.writes.clear()
    hold = asyncio.create_task(made.coordinator.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 20)
    ))
    while not made.sent():
        await asyncio.sleep(0)
    await made.drop()
    with pytest.raises(HomeAssistantError):
        await hold
    assert made.sent() == [(11, 1, 1)]
    assert made.coordinator.capability_controller.requests_connection_recovery

    made.writes.clear()
    assert await made.coordinator.async_connect()
    assert made.sent()[0] == (11, 1, 0)
    assert not made.controller.requests_connection_recovery


def _refuse_stops(made: Bench, times: int) -> None:
    left = [None] * times

    async def gate(item: dict[str, Any]) -> None:
        if item["method"] == "control" and item["params"][0]["value"] == 0 and left:
            left.pop()
            raise BleakError("busy")

    made.gate = gate


async def test_a_stop_refused_once_is_sent_again(bench) -> None:
    made = await bench("k1")
    _refuse_stops(made, 1)
    assert await made.act("hold_control", control="back_up", duration=0.1) == [
        (11, 1, 1), (11, 1, 0), (11, 1, 0),
    ]
    assert made.coordinator.is_connected and not made.controller.requests_connection_recovery


async def test_a_link_that_refuses_a_stop_is_replaced(bench) -> None:
    made = await bench("k1")
    _refuse_stops(made, 2)
    with pytest.raises(HomeAssistantError):
        await made.act("hold_control", control="back_up", duration=0.1)
    assert made.sent() == [(11, 1, 1), (11, 1, 0), (11, 1, 0)]
    assert not made.coordinator.is_connected
    assert made.coordinator.capability_controller.requests_connection_recovery
    assert await made.act("hold_control", control="legs_up", duration=0.1) == [
        (11, 1, 0), (11, 3, 1), (11, 3, 0),
    ]
    assert not made.controller.requests_connection_recovery


@pytest.mark.parametrize("refused", (2, 5))
async def test_a_link_that_cannot_be_closed_still_gets_the_stop(bench, refused) -> None:
    made = await bench("k1")
    _refuse_stops(made, refused)
    made.client.disconnect.side_effect = BleakError("busy")
    hold = made.act("hold_control", control="back_up", duration=0.1)
    if refused < 5:
        assert await hold == [(11, 1, 1), *[(11, 1, 0)] * (refused + 1)]
        return
    with pytest.raises(HomeAssistantError):
        await hold
    assert made.coordinator.is_connected and made.controller.owes_stop
    # The background refresh sends it on the same authenticated link, before its reads.
    made.writes.clear()
    await made.coordinator.async_execute_controller_query(
        lambda c: c.async_refresh_diagnostics(), preserve_idle_deadline=True
    )
    assert made.writes[0]["method"] == "control" and made.sent() == [(11, 1, 0)]
    assert not made.controller.owes_stop


@pytest.mark.parametrize("reason", ("idle_timeout", "intentional"))
async def test_an_owed_stop_outlives_the_release_of_its_link(bench, monkeypatch, reason) -> None:
    made = await bench("k1", mode=const.CONNECTION_MODE_RELEASE)
    monkeypatch.setattr(coordinator_connection, "_AUTO_RECONNECT_DELAY_SECONDS", 0)
    _refuse_stops(made, 5)
    made.client.disconnect.side_effect = BleakError("busy")
    with pytest.raises(HomeAssistantError):
        await made.act("hold_control", control="back_up", duration=0.1)
    made.client.disconnect.side_effect = made.drop
    made.writes.clear()
    if reason == "idle_timeout":
        await _idle_release(made)
    else:
        await made.coordinator.async_disconnect()
    await _delivered(made)


async def _idle_release(made: Bench) -> None:
    """Release the link as its idle timer would, without waiting for it."""
    made.coordinator._cancel_disconnect_timer()
    await made.coordinator._async_idle_disconnect()


async def _delivered(made: Bench) -> None:
    """Wait for the owed stop on the next link, without a command."""
    async with asyncio.timeout(5):
        while made.coordinator.capability_controller.owes_stop:
            await asyncio.sleep(0)
    assert made.sent()[0] == (11, 1, 0)


async def test_a_link_lost_while_disconnecting_still_gets_its_stop(bench, monkeypatch) -> None:
    made = await bench("k1")
    # Long enough for the disconnect to cancel the recovery the drop scheduled.
    monkeypatch.setattr(coordinator_connection, "_AUTO_RECONNECT_DELAY_SECONDS", 0.1)

    async def gate(item: dict[str, Any]) -> None:
        if item["method"] == "control" and item["params"][0]["value"] == 0:
            made.gate = None
            made.writes.clear()
            await made.drop()
            raise BleakError("gone")

    hold = asyncio.create_task(made.coordinator.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9000)
    ))
    while not made.sent():
        await asyncio.sleep(0)
    made.gate = gate
    # The Disconnect button ends the hold before it takes the link.
    await made.coordinator.async_disconnect(serialize_with_commands=True)
    await asyncio.gather(hold, return_exceptions=True)
    await _delivered(made)


async def test_a_restored_session_authenticates_before_its_owed_stop(bench) -> None:
    made = await bench("k1")

    async def unsubscribe(*_args: Any) -> None:
        # Without its subscription the device takes no message until a handshake.
        made.device.phase = "offline"

    made.client.stop_notify.side_effect = unsubscribe
    _refuse_stops(made, 5)
    made.client.disconnect.side_effect = BleakError("busy")
    with pytest.raises(HomeAssistantError):
        await made.act("hold_control", control="back_up", duration=0.1)
    made.writes.clear()
    # The old subscription ends in the middle of a reply.
    made.receive(None, bytearray(b'{"method":'))
    await _idle_release(made)
    await _delivered(made)
    assert made.device.phase == "ready"


async def test_positions_presets_and_memory(bench) -> None:
    made = await bench("k1")
    assert made.coordinator.position_data == {"back": 20.0, "legs": 10.0, "lumbar": 5.0}
    with patch.object(type(made.controller), "follow_autonomous_move", new=AsyncMock()):
        positions = [{"motor": "back", "position": 30}, {"motor": "lumbar", "position": 100}]
        assert await made.act("set_positions", positions=positions) == [(10, 1, 30), (10, 3, 100)]
        assert await made.do("button", "press", "preset_reading") == [(2, 2, 2)]
        assert made.state("sensor", "zleep_preset") == "reading"
        assert await made.do("button", "press", "zleep_preset_leisure") == [(2, 2, 18)]
        assert await made.act("goto_preset", preset=2) == [(2, 2, 15)]
    made.report((2, 2, 10))
    await made.hass.async_block_till_done()
    assert made.state("sensor", "zleep_preset") == "unknown"


@pytest.mark.parametrize("slot", (1, 2))
async def test_saving_a_memory_position_needs_a_confirmation(bench, slot) -> None:
    made = await bench("k1")
    key = f"program_memory_{slot}"
    made.writes.clear()
    for unconfirmed in (
        lambda: made.do("button", "press", key),
        lambda: made.act("save_preset", preset=slot),
        lambda: made.act("save_preset", preset=slot, confirmed=False),
        lambda: made.coordinator.async_execute_controller_command(
            lambda c: c.program_memory(slot)
        ),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await unconfirmed()
        assert error.value.translation_key == "button_confirmation_required"
        assert made.sent() == []
    assert await made.confirm(key) == [(8, slot, 1)]
    assert await made.act("save_preset", preset=slot, confirmed=True) == [(8, slot, 1)]


async def test_the_massage_timer_is_locked_while_that_zone_runs(bench) -> None:
    made = await bench("k1")
    timer = "zleep_back_massage_timer"
    assert await made.do("select", "select_option", timer, option="15 min") == [(4, 3, 15)]
    assert await made.do("switch", "turn_on", "zleep_back_massage") == [(4, 1, True)]
    await made.hass.async_block_till_done()
    assert made.state("select", timer) == "unavailable"
    assert made.state("select", "zleep_legs_massage_timer") == "10 min"
    with pytest.raises(ServiceValidationError):
        await made.coordinator.async_execute_controller_command(
            lambda c: c.set_zone_massage_timer("back", "20 min")
        )
    # Frequency and intensity have no such lock, and frequencies read 1 to 4.
    level = "zleep_back_massage_frequency"
    assert await made.do("number", "set_value", level, value=4) == [(4, 4, 3)]
    assert await made.do("switch", "turn_off", "zleep_back_massage") == [(4, 1, False)]
    assert await made.do("select", "select_option", timer, option="20 min") == [(4, 3, 20)]


# --- Mattress and pillow -------------------------------------------------------


async def test_mattress_levels_and_modes(bench) -> None:
    made = await bench("a8")
    assert not any(zone in key for key in made.keys("number") for zone in ("_legs_", "_feet_"))
    hip = "zleep_right_hip_firmness"
    assert float(made.state("number", hip)) == 23
    assert await made.do("number", "set_value", hip, value=45) == [(5, 22, 45), (6, 4, 0)]
    mode = "zleep_right_mode"
    assert made.state("select", mode) == "manual"
    assert "traction_legs" not in made.hass.states.get(made.entity("select", mode)).attributes["options"]
    assert await made.do("select", "select_option", mode, option="traction_hip") == [
        (6, 6, 3), (6, 4, 3),
    ]
    assert made.state("select", mode) == "traction_hip"
    # Another controller picks a yoga mode; the bed names only the mode.
    made.device.state |= {(6, 1): 2, (6, 2): 1}
    made.report((6, 1, 2))
    await made.controller.async_refresh_diagnostics()
    await made.hass.async_block_till_done()
    assert made.state("select", "zleep_left_mode") == "yoga_breath"


async def test_leg_heating_needs_a_temperature(bench) -> None:
    def cold(device: Zleep) -> None:
        device.state[7, 2] = 0

    made = await bench("a12", change=cold)
    assert await made.coordinator.async_execute_controller_query(_heat("left", True, None)) is None
    assert made.sent()[-1] == (7, 3, 1), "the app switches heating on at one degree"
    await made.coordinator.async_execute_controller_query(_heat("left", None, 38))
    await made.coordinator.async_execute_controller_query(_heat("left", False, None))
    assert made.sent()[-2:] == [(7, 3, 38), (7, 3, 0)]
    with pytest.raises(ServiceValidationError):
        await made.coordinator.async_execute_controller_query(_heat("right", True, None))
    assert [spec.key for spec in made.controller.controller_temperature_specs] == ["zleep_left_leg_heat"]


def _heat(side, on, target):
    return lambda controller: controller.set_heat(side, on, target)


async def test_late_reports_add_entities_on_a_held_link(bench) -> None:
    def cold(device: Zleep) -> None:
        device.state |= {(7, 1): 0, (7, 2): 0}
        del device.state[9, 8]

    made = await bench("a12", change=cold, mode=const.CONNECTION_MODE_ALWAYS)
    loaded = made.coordinator
    assert not made.keys("climate")
    made.report((7, 1, 24), (9, 8, False))
    await made.hass.async_block_till_done()
    assert made.coordinator is loaded and loaded.is_connected
    assert made.state("climate", "zleep_left_leg_heat") == "off"
    assert made.state("switch", "zleep_large_adjustments") == "off"


async def test_saving_levels_needs_a_confirmation(bench) -> None:
    made = await bench("a6")
    key = "zleep_left_save_firmness"
    with pytest.raises(ServiceValidationError):
        await made.do("button", "press", key)
    assert made.writes == []
    assert await made.confirm(key) == [(5, "action", 1), (6, 1, 1)]


async def test_pillow_gates(bench) -> None:
    made = await bench("p1")
    neck = "zleep_pillow_neck_height"
    assert await made.do("number", "set_value", neck, value=60) == [(4, 5, 60), (5, 1, 0)]
    height = "zleep_pillow_height_low"
    with pytest.raises(ServiceValidationError):
        await made.do("button", "press", height)
    assert made.writes == []
    assert await made.confirm(height) == [
        (4, 4, 20), (4, 5, 20), (4, 6, 20), (4, "action", 1), (5, 1, 1),
    ]
    snore = "zleep_snore_intervention"
    assert await made.do("switch", "turn_on", snore) == [(5, 2, True)]
    made.report((3, 8, 0))
    await made.hass.async_block_till_done()
    assert made.state("switch", snore) == "unavailable"
    with pytest.raises(ServiceValidationError):
        await made.coordinator.async_execute_controller_command(lambda c: c.set_snore(False))


async def test_led_and_large_adjustments_appear_once_reported(bench) -> None:
    def plain(device: Zleep) -> None:
        for key in ((7, 8), (7, 9)):
            del device.state[key]

    made = await bench("p2", change=plain)
    keys = lambda specs: {spec.key for spec in specs}  # noqa: E731
    assert "zleep_led_brightness" not in keys(made.controller.controller_number_specs)
    made.report((7, 9, 40), (7, 8, False))
    assert "zleep_led_brightness" in keys(made.controller.controller_number_specs)
    assert "zleep_large_adjustments" in keys(made.controller.controller_switch_specs)
    assert made.controller.capability_snapshot() == {
        "model": "p2", "features": ["large_adjustments", "led"],
    }


async def test_sleep_readings_count_only_while_the_monitor_works(bench) -> None:
    made = await bench("a12")
    readings = {
        "zleep_left_heart_rate": "58", "zleep_left_breathing_rate": "15",
        "zleep_left_time_in_bed": "5400", "zleep_left_body_movements": "12",
        "zleep_left_snore_count": "3",
    }
    await made.controller.async_refresh_diagnostics()
    await made.hass.async_block_till_done()
    for key, value in readings.items():
        assert float(made.state("sensor", key)) == float(value), key
    assert made.state("binary_sensor", "zleep_left_bed_presence") == "on"
    made.report((3, 1, False))
    await made.hass.async_block_till_done()
    assert made.state("binary_sensor", "zleep_left_bed_presence") == "off"
    assert made.state("sensor", "zleep_left_heart_rate") == "unknown"
    made.report((3, 1, True), (3, 4, 0), (3, 8, 0))
    await made.hass.async_block_till_done()
    assert made.state("binary_sensor", "zleep_left_bed_presence") == "unknown"
    assert {made.state("sensor", key) for key in readings} == {"unknown"}
    # The app takes an empty monitor value for a working one.
    made.report((3, 8, ""))
    await made.hass.async_block_till_done()
    assert made.state("binary_sensor", "zleep_left_bed_presence") == "on"
    made.report((3, 8, 0))
    assert made.state("binary_sensor", "zleep_right_bed_presence") == "on"
    await made.drop()
    await made.hass.async_block_till_done()
    assert made.state("binary_sensor", "zleep_right_bed_presence") in ("unknown", "unavailable")


# --- Alarms and the clock --------------------------------------------------------


async def test_alarms_on_every_product(bench, freezer) -> None:
    # A Wednesday, 20:00 in the test's time zone (US/Pacific).
    freezer.move_to("2026-01-08T04:00:00+00:00")
    alarm = {"enabled": True, "time": "07:30:00", "slot": 2}
    made = await bench("k1")
    assert await made.act("set_alarm", **alarm, wake_action="sleep") == [(12, 2, "0210071e11")]
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", **alarm)
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", **alarm, wake_action="memory_1")
    days = ["monday", "sunday"]
    assert await made.act(
        "set_alarm", **alarm, weekdays=days, wake_action="memory_1", confirm_custom_position=True
    ) == [(12, 2, "0283071e0e")]
    # Turning one off keeps its time, days and action.
    assert await made.act("set_alarm", enabled=False, slot=2) == [(12, 2, "0083071e0e")]
    assert made.controller._coordinator.controller_state["zleep_alarm_2"] == "07:30"
    assert made.controller._coordinator.controller_state["zleep_alarm_2_weekdays"] == ("sunday", "monday")
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", enabled=False, slot=3)
    assert made.sent() == []


async def test_a_mattress_alarm_names_its_side(bench, freezer) -> None:
    # A Tuesday, 06:00 in the test's time zone, so the alarm rings today.
    freezer.move_to("2026-01-06T14:00:00+00:00")
    alarm = {"enabled": True, "time": "07:30:00", "slot": 5}
    made = await bench("a12")
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", **alarm)
    assert await made.act("set_alarm", **alarm, mattress_side="right", wake_action="breath") == [
        (8, 10, "0204071e01")
    ]
    assert await made.act("set_alarm", **alarm, mattress_side="left") == [(8, 5, "0204071e00")]


async def test_a_pillow_alarm_has_no_choice_of_action(bench, freezer) -> None:
    freezer.move_to("2026-01-06T14:00:00+00:00")
    made = await bench("p1")
    alarm = {"enabled": True, "time": "05:00:00", "slot": 1}
    assert await made.act("set_alarm", **alarm) == [(6, 1, "0208050000")]
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", **alarm, wake_action="wave")


async def test_the_clock_is_set_in_whole_hours_and_checked(bench, freezer, monkeypatch) -> None:
    freezer.move_to("2026-01-06T14:00:00+00:00")
    made = await bench("p1")
    await made.hass.config.async_set_time_zone("Asia/Kolkata")
    assert await made.act("sync_clock") == [(7, 4, 50), (7, 2, 1767708000)]
    await made.hass.config.async_set_time_zone("America/St_Johns")
    assert (await made.act("sync_clock"))[0] == (7, 4, -30)
    # Three attempts, then an error, when the device never answers.
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    made.device._status = lambda *_: None
    with pytest.raises(HomeAssistantError):
        await made.act("sync_clock")
    assert len(made.sent()) == 6


async def test_a_command_goes_before_the_background_reads(bench) -> None:
    made = await bench("k1")
    made.writes.clear()
    reading, go = asyncio.Event(), asyncio.Event()

    async def gate(item: dict[str, Any]) -> None:
        if item["method"] == "get_status":
            reading.set()
            await go.wait()

    made.gate = gate
    made.controller._queue(made.controller._live(), made.controller.profile.startup)
    poll = asyncio.create_task(made.coordinator.async_execute_controller_query(
        lambda c: c.async_refresh_diagnostics(), skip_disconnect=True
    ))
    await reading.wait()
    press = asyncio.create_task(
        made.hass.services.async_call(
            "switch", "turn_on", {"entity_id": made.entity("switch", "zleep_back_massage")},
            blocking=True,
        )
    )
    while not made.coordinator.command_scheduler.active:
        await asyncio.sleep(0)
    go.set()
    await asyncio.gather(poll, press)
    assert [item["method"] for item in made.writes[:2]] == ["get_status", "control"]
    assert made.controller._pending


async def test_a_command_queued_between_clock_messages_goes_first(bench, monkeypatch) -> None:
    made = await bench("k1")
    scheduler = made.coordinator.command_scheduler
    cancellable = link.cancellable
    presses: list[asyncio.Task[Any]] = []

    async def pace(wait: Any, cancel: asyncio.Event) -> None:
        await cancellable(wait, cancel)
        if presses or [item[:2] for item in made.sent()] != [(8, 4)]:
            return
        presses.append(asyncio.create_task(made.hass.services.async_call(
            "switch", "turn_on", {"entity_id": made.entity("switch", "zleep_back_massage")},
            blocking=True,
        )))
        while not scheduler.has_pending:
            await asyncio.sleep(0)
        # Queued, but not running yet.
        assert scheduler.active is None

    monkeypatch.setattr(link, "cancellable", pace)
    made.controller._clock_tries = 0
    made.controller._live().seen.clear()
    made.writes.clear()
    await made.coordinator.async_execute_controller_query(
        lambda c: c.async_refresh_diagnostics(), skip_disconnect=True
    )
    await presses[0]
    assert made.sent() == [(8, 4, made.sent()[0][2]), (4, 1, True)]
    assert made.controller._clock_tries == 0


async def test_an_unanswered_clock_holds_nothing_up(bench) -> None:
    made = await bench("p1")
    made.device._status = lambda *_: None
    await made.drop()
    assert await made.coordinator.async_connect()
    made.writes.clear()
    async with asyncio.timeout(1):
        for _ in range(5):
            await made.controller.async_refresh_diagnostics()
    # Three attempts per link in all, counting the connection's own refresh.
    assert len([item for item in made.sent() if item[:2] == (7, 2)]) in (2, 3)
