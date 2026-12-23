"""The Fangchuibo mattress through setup and Home Assistant's own services."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import detection
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.fangchuibo import FangchuiboController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import fangchuibo as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.fangchuibo import FIXED, NOTIFY, ONLINE, SINGLE, WRITE, Mattress
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests import fangchuibo_vectors as v
from tests.form_helpers import select_options

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")

ADDRESS = "AA:BB:CC:DD:EE:FF"
FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"


class Home:
    def __init__(self, hass, coordinator, bed, client, entries) -> None:
        self.hass, self.coordinator, self.bed = hass, coordinator, bed
        self.client, self.entries = client, entries

    def state(self, platform, key):
        return self.hass.states.get(self.entries[platform, f"fangchuibo_{key}"].entity_id)

    def level_of(self, key) -> float:
        return float(self.state("number", key).state)

    def push(self, data: bytes) -> None:
        sender, callback = self.client.start_notify.await_args.args
        callback(sender, bytearray(data))

    async def call(self, platform, key, service, **data) -> list[str]:
        """Run one action and return what it wrote besides reading the state."""
        self.client.write_gatt_char.reset_mock()
        try:
            await self.hass.services.async_call(
                platform,
                service,
                {"entity_id": self.entries[platform, f"fangchuibo_{key}"].entity_id, **data},
                blocking=True,
            )
        finally:
            await self.hass.async_block_till_done()
            frames = [c.args[1].hex() for c in self.client.write_gatt_char.await_args_list]
            self.written = [frame for frame in frames if frame != v.READ]
            self.reads = frames.count(v.READ)
        return self.written

    async def press(self, key):
        return await self.call("button", key, "press")

    async def select(self, key, option):
        return await self.call("select", key, "select_option", option=option)

    async def level(self, key, value):
        return await self.call("number", key, "set_value", value=value)


@pytest.fixture
async def attach(hass, mock_bleak_client, monkeypatch):
    client = mock_bleak_client
    monkeypatch.setattr(app, "READ_DELAY", 0)
    monkeypatch.setattr(app, "ACK_SECONDS", 0.02)
    monkeypatch.setattr(app, "REPLY_SECONDS", 0.05)

    async def build(**options) -> Home:
        bed = Mattress(**options)
        client.services = FakeServices(case("fangchuibo")[1])
        clock = SimpleNamespace(ms=0)

        async def subscribe(char, _callback):
            bed.respond("subscribe", char.uuid, b"", clock.ms, lambda *_: None)

        async def write(char, data, *, response):
            assert char.uuid == WRITE and response is False
            clock.ms += 1000
            sender, callback = client.start_notify.await_args.args
            assert sender.uuid == NOTIFY
            bed.respond(
                "write", char.uuid, data, clock.ms, lambda _, value: callback(sender, bytearray(value))
            )
            await asyncio.sleep(0)

        client.start_notify = AsyncMock(side_effect=subscribe)
        client.stop_notify = AsyncMock()
        client.write_gatt_char = AsyncMock(side_effect=write)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Mattress",
            unique_id=ADDRESS,
            data={
                "address": ADDRESS,
                "bed_type": "fangchuibo",
                "name": "Mattress",
                "motor_count": 2,
                "has_massage": False,
                "disable_angle_sensing": True,
                "connection_mode": "idle",
                "preferred_adapter": "auto",
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry_runtime(hass, entry.entry_id)
        assert await coordinator.async_connect()
        await hass.async_block_till_done()
        assert isinstance(coordinator.controller, FangchuiboController)
        entries = {}
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
            key = row.unique_id.removeprefix(f"{ADDRESS}_")
            entries[row.domain, key.removeprefix(f"controller_{row.domain}_")] = row
        return Home(hass, coordinator, bed, client, entries)

    return build


def _advertise(info, name, services=()):
    info.name = info.device.name = info.advertisement.local_name = name
    info.manufacturer_data = info.advertisement.manufacturer_data = {}
    info.service_data = info.advertisement.service_data = {}
    info.service_uuids = info.advertisement.service_uuids = list(services)
    return info


@pytest.mark.parametrize("name", ["FangChuiBo-01", "FCB1234"])
@pytest.mark.parametrize("services", [(), (FFF0,)])
async def test_discovery_asks_for_the_app(hass, mock_bluetooth_service_info, name, services):
    info = _advertise(mock_bluetooth_service_info, name, services)
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    assert result["step_id"] == "bluetooth_disambiguate"
    assert "纺锤波" in select_options(result, "bed_type_choice")["fangchuibo"]
    result = await flow.async_configure(result["flow_id"], {"bed_type_choice": "fangchuibo"})
    while result["type"] == "form":
        # Nothing to ask besides the shared settings: the mattress reports its layout.
        assert result["step_id"] in ("bluetooth_confirm", "finish_settings")
        fields = {str(key) for key in result["data_schema"].schema}
        assert not fields & {"motor_count", "has_massage", "read_positions", "timing"}
        answers = result["data_schema"]({})
        result = await flow.async_configure(result["flow_id"], answers)
    # The connection check is the last step.
    assert result["type"] == "progress"
    flow.async_abort(result["flow_id"])


@pytest.mark.parametrize("name", ["HLK-BLE_1234", "fcb1234", "FANGCHUIBO", "My FCB", "Speaker"])
@pytest.mark.parametrize("services", [(), (FFF0,)])
async def test_other_names_never_start_discovery(
    hass, mock_bluetooth_service_info, name, services
):
    info = _advertise(mock_bluetooth_service_info, name, services)
    assert detection.detect_new_bed(info).bed_type is None
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["reason"] == "not_supported"


def test_a_known_receiver_keeps_its_type(mock_bluetooth_service_info):
    """Neither the module name nor FCB changes what another rule already knows."""
    info = mock_bluetooth_service_info
    ffe0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
    plain = detection.detect_new_bed(_advertise(info, "Bedroom", (ffe0,)))
    module = detection.detect_new_bed(_advertise(info, "HLK-BLE_1234", (ffe0,)))
    assert (module.bed_type, module.confidence, module.ambiguous_types) == (
        plain.bed_type,
        plain.confidence,
        plain.ambiguous_types,
    )
    configured = detection.detect_bed_type_detailed(_advertise(info, "FCB1", (ffe0,)))
    assert configured.bed_type == plain.bed_type
    assert "fangchuibo" not in (configured.ambiguous_types or ())
    offered = detection.detect_new_bed(info)
    assert offered.bed_type == plain.bed_type and "fangchuibo" in offered.ambiguous_types


@pytest.mark.parametrize(("name", "suggested"), [("HLK-BLE_1234", True), ("Speaker", False)])
async def test_module_name_suggests_the_app_for_a_picked_device(
    hass, mock_bluetooth_service_info, monkeypatch, name, suggested
):
    info = _advertise(mock_bluetooth_service_info, name)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        lambda *_args, **_kwargs: [info],
    )
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], {"address": "manual"})
    result = await flow.async_configure(result["flow_id"], {"address": info.address})
    assert result["step_id"] == "select_app"
    marker = next(key for key in result["data_schema"].schema if key == "bed_type")
    value = (marker.description or {}).get("suggested_value")
    assert ("纺锤波" in value) if suggested else value is None


async def test_it_is_a_mattress_without_motors(attach):
    home = await attach()
    assert bed_traits("fangchuibo").kind is DeviceKind.MATTRESS
    platforms = {platform for platform, _ in home.entries}
    assert not platforms & {"cover", "light", "switch", "climate"}
    own = {key for _, key in home.entries if key.startswith("fangchuibo_")}
    # Connection helpers aside, everything belongs to the mattress.
    rest = {key for _, key in home.entries} - own
    assert not {key for key in rest if "preset" in key or "memory" in key or "stop" in key}, rest
    assert len(own) == 15 + 1 + 3 + 3 + 2 + 2


@pytest.mark.parametrize(("side", "button", "left", "right", "frame"), v.FIRMNESS)
async def test_every_firmness_button(attach, side, button, left, right, frame):
    home = await attach(single=side == "both")
    # The mattress was changed elsewhere since the last report.
    home.bed.registers[9:11] = left, right
    prefix = "" if side == "both" else f"{side}_"
    assert await home.press(prefix + button) == [frame]
    assert home.reads == 2
    word = 10 if side == "right" else 9
    assert home.level_of(f"{prefix}firmness") == app.level(home.bed.registers[word])


@pytest.mark.parametrize("side", ["left", "right", "both"])
async def test_every_level(attach, side):
    home = await attach(single=side == "both")
    prefix = "" if side == "both" else f"{side}_"
    for level in range(-9, 6):
        value = app.set_point(level)
        head = {"left": "01060009", "right": "0106000a", "both": "01100009000204"}[side]
        word = f"{value:04x}" * (2 if side == "both" else 1)
        (frame,) = await home.level(f"{prefix}firmness", level)
        assert frame[:-4] == head + word
        assert home.level_of(f"{prefix}firmness") == level


@pytest.mark.parametrize(("register", "control", "option", "frame"), v.MODES)
async def test_modes_show_the_report(attach, register, control, option, frame):
    home = await attach()
    home.bed.registers[0] = register
    assert await home.select(control, option) == [frame]
    assert home.state("select", control).state == option
    # A mode write leaves the layout bit out, so this mattress is back to two sleepers.
    if control == "mode":
        assert home.state("select", "layout").state == "double"
        assert home.level_of("left_firmness") == 0
    else:
        assert home.state("select", "mode").state == "unknown"


async def test_the_mattress_decides_what_is_shown(attach, monkeypatch):
    """A mattress that keeps its layout and ignores a write is shown as it is."""
    home = await attach(single=True)
    monkeypatch.setattr(home.bed, "set", lambda *_: None)
    assert await home.press("firmest") == ["011000090002042ee02ee02733"]
    assert home.level_of("firmness") == 0
    home.bed.own = SINGLE
    await home.select("mode", "sleep")
    assert home.state("select", "mode").state == "sleep"
    assert home.state("select", "layout").state == "single"


async def test_layout_selects_the_controls(attach):
    home = await attach()
    assert home.level_of("left_firmness") == 0
    assert home.state("sensor", "left_current_firmness").state == "0"
    assert home.state("sensor", "right_current_firmness").state == "-7"
    assert home.state("number", "firmness").state == "unavailable"
    assert home.state("button", "firmer").state == "unavailable"
    await home.select("layout", "single")
    for side in ("left", "right"):
        assert home.state("number", f"{side}_firmness").state == "unavailable"
        assert home.state("button", f"{side}_softest").state == "unavailable"
        assert home.state("sensor", f"{side}_current_firmness").state == "unknown"
    assert home.level_of("firmness") == 0
    assert home.state("button", "firmer").state != "unavailable"
    assert home.state("sensor", "current_firmness").state == "0"


async def test_a_layout_changed_elsewhere_refuses_the_other_controls(attach):
    home = await attach()
    home.bed.registers[0] |= SINGLE
    with pytest.raises(ServiceValidationError, match="does not match the mattress layout"):
        await home.press("left_firmer")
    assert not home.written
    assert home.state("button", "left_firmer").state == "unavailable"
    home.bed.registers[0] &= ~SINGLE
    with pytest.raises(ServiceValidationError, match="does not match the mattress layout"):
        await home.level("firmness", 3)
    assert not home.written


@pytest.mark.parametrize("single", [False, True])
async def test_wake_mode_refuses_softer_steps(attach, single):
    home = await attach(single=single)
    home.bed.registers[0] |= 2
    prefix = "" if single else "left_"
    with pytest.raises(ServiceValidationError, match="wake up mode"):
        await home.press(f"{prefix}softer")
    assert not home.written
    with pytest.raises(ServiceValidationError, match="wake up mode"):
        await home.level(f"{prefix}firmness", -4)
    assert not home.written
    # The app allows its fixed softest and middle buttons, and every firmer step.
    assert len(await home.press(f"{prefix}firmer")) == 1
    assert len(await home.press(f"{prefix}softest")) == 1
    assert len(await home.level(f"{prefix}firmness", 2)) == 1


async def test_fixed_single_layout(attach):
    home = await attach(fixed=True)
    assert home.state("select", "layout").state == "unavailable"
    assert home.level_of("firmness") == 0
    with pytest.raises(ServiceValidationError, match="only the layout for one sleeper"):
        await home.coordinator.async_execute_controller_command(
            lambda controller: controller.set_layout("double")
        )


async def test_presses_are_not_lost(attach):
    """Each press is a step from the report after the one before it."""
    home = await attach()
    entity = home.entries["button", "fangchuibo_left_firmer"].entity_id
    await asyncio.gather(*(
        home.hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
        for _ in range(3)
    ))
    assert home.bed.registers[9] == 6200


async def test_untrusted_replies_change_nothing(attach):
    home = await attach()
    good = bytes.fromhex(v.STATE_FIXED)
    for data in (good[:-1] + b"\xff", b"\x02" + good[1:], good[:20], bytes(35)):
        home.push(data)
    await home.hass.async_block_till_done()
    assert home.state("select", "layout").state == "double"
    home.push(good)
    await home.hass.async_block_till_done()
    assert home.level_of("firmness") == 0
    assert home.state("select", "mode").state == "wake"


async def test_a_silent_mattress_is_reported(attach, monkeypatch):
    home = await attach()
    home.client.write_gatt_char.side_effect = None
    with pytest.raises(HomeAssistantError):
        await home.press("left_firmest")
    # Without a fresh report there is nothing to step from, so nothing is written.
    assert not home.written and home.reads == 1
    # Its late answer must not pass for the next report, so the link is replaced.
    assert home.coordinator.controller.requires_connection_reset


async def test_a_cancelled_read_replaces_the_link(attach):
    """Its answer can still arrive and must not pass for a later report."""
    home = await attach()
    writer = home.client.write_gatt_char
    answer, writer.side_effect = writer.side_effect, None
    writer.reset_mock()
    read = asyncio.create_task(home.coordinator.controller.refresh())
    async with asyncio.timeout(1):
        while not writer.await_count:
            await asyncio.sleep(0)
    read.cancel()
    with pytest.raises(asyncio.CancelledError):
        await read
    writer.side_effect = answer
    generation = home.coordinator.connection_generation
    assert await home.press("left_firmest") == ["010600092ee045e0"]
    assert home.coordinator.connection_generation > generation
    # A settled link is kept.
    generation = home.coordinator.connection_generation
    await home.press("left_softest")
    assert home.coordinator.connection_generation == generation


async def test_another_product_on_the_service_is_not_accepted(attach, monkeypatch):
    """Only a checked state proves the mattress."""
    home = await attach()
    await home.coordinator.async_disconnect()
    answer = home.bed.write
    monkeypatch.setattr(home.bed, "write", lambda _: b"\x01\x03")
    home.client.write_gatt_char.reset_mock()
    assert not await home.coordinator.async_connect()
    sent = {call.args[1].hex() for call in home.client.write_gatt_char.await_args_list}
    assert sent == {v.READ}
    monkeypatch.setattr(home.bed, "write", answer)
    assert await home.coordinator.async_connect()


async def test_a_lost_link_ends_the_command(attach):
    home = await attach()

    async def drop(*_args, **_kwargs):
        home.coordinator.controller.on_disconnect()

    home.client.write_gatt_char.side_effect = drop
    with pytest.raises(HomeAssistantError):
        await home.press("left_firmest")
    assert not home.written


async def test_a_receiver_without_the_service_is_refused(attach):
    home = await attach()
    controller = home.coordinator.controller
    controller.on_disconnect()
    home.client.services = FakeServices(case("king_care")[1])
    with pytest.raises(HomeAssistantError, match="Fangchuibo mattress controls"):
        await controller.start_notify()


async def test_point_key_stays_private(attach, caplog):
    home = await attach(fixed=True)
    seen = []
    home.coordinator.controller.set_raw_notify_callback(lambda _uuid, data: seen.append(data))
    with caplog.at_level(logging.DEBUG):
        await home.call("select", "mode", "select_option", option="sleep")
    assert any(len(data) == 35 for data in seen)
    assert not any(b"ABCD1234" in data for data in seen)
    assert b"ABCD1234".hex() not in caplog.text and "ABCD1234" not in caplog.text


async def test_versions_and_refresh(attach):
    home = await attach()
    state = home.coordinator.controller_state
    assert state["fangchuibo_hardware_version"] == 1
    assert state["fangchuibo_firmware_version"] == 129
    for key in ("hardware_version", "firmware_version"):
        assert home.entries["sensor", f"fangchuibo_{key}"].disabled
    home.bed.registers[0] = ONLINE | FIXED | SINGLE
    await home.coordinator.async_execute_controller_command(
        lambda controller: controller.refresh()
    )
    await home.hass.async_block_till_done()
    assert home.state("select", "layout").state == "unavailable"
