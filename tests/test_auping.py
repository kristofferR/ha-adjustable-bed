"""Auping beds with the Smart Base remote, from discovery to the frames a user sends."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import auping
from custom_components.adjustable_bed.beds.auping import AupingController
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, CharacteristicInfo
from custom_components.adjustable_bed.codec import auping as codec
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles import auping as app
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.auping import record
from tests.auping_vectors import LAYOUTS
from tests.form_helpers import start_new_bed
from tests.test_detection import _make_service_info

BED = const.BED_TYPE_AUPING
ADDRESS = "AA:BB:CC:DD:EE:77"
DOUBLE = (1, 3, 3)
LEFT, RIGHT = "43323141", "43323241"
BACK_UP, BACK_DOWN = "0064000000640000", "0000000000640000"
STOP = "00" * 8
# One tap, long enough for every write of a movement to start before its STOP.
TAP_MS = 60


class Link:
    """One Bluetooth connection to the bed."""

    def __init__(self, bed: Bed, on_disconnect: Callable[[Any], None]) -> None:
        self.bed, self.on_disconnect = bed, on_disconnect
        self.is_connected = True
        self.address = ADDRESS
        self.mtu_size = 517
        self.stalled = False
        self.services: list[Any] = []

    async def read_gatt_char(self, char, **_kwargs) -> bytearray:
        assert char == codec.INFO
        return bytearray(self.bed.info)

    async def write_gatt_char(self, char, data, response) -> None:
        assert response is True
        if not self.is_connected:
            raise BleakError("Not connected")
        frame = (str(char)[:8], bytes(data).hex())
        if self.bed.refuse(frame):
            raise BleakError("Refused")
        if self.stalled:
            await asyncio.Event().wait()
        await asyncio.sleep(self.bed.latency)
        self.bed.links.append(self)
        self.bed.writes.append(frame)
        self.bed.wrote.set()

    def drop(self) -> None:
        self.is_connected = False
        self.on_disconnect(self)

    async def disconnect(self) -> None:
        if self.is_connected:
            self.drop()

    async def start_notify(self, *_args, **_kwargs) -> None:
        raise AssertionError("The bed has no notifications")


class Bed:
    """The receiver, across every connection to it."""

    def __init__(self, counts: tuple[int, int, int] = DOUBLE) -> None:
        self.info = record(*counts)
        self.writes: list[tuple[str, str]] = []
        self.links: list[Link] = []
        self.link: Link | None = None
        self.wrote = asyncio.Event()
        self.reachable = True
        self.latency = 0.0
        self.refuse: Callable[[tuple[str, str]], bool] = lambda _frame: False

    async def connect(self, *_args, disconnected_callback, **_kwargs) -> Link:
        if not self.reachable:
            raise BleakError("Out of range")
        self.link = Link(self, disconnected_callback)
        return self.link

    async def moving(self, writes: int = 1) -> None:
        """Wait until this many writes arrived."""
        async with asyncio.timeout(5):
            while len(self.writes) < writes:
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
    return receiver


async def setup(hass: HomeAssistant, bed: Bed, counts: tuple[int, int, int] = DOUBLE) -> MockConfigEntry:
    bed.info = record(*counts)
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
    assert not bed.writes  # Connecting only reads.
    return entry


async def split(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Turn on the Left and Right controls from the Configure menu."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "pair_sides" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "pair_sides"}
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {"confirm": True})
    await hass.async_block_till_done()


def entity(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, sorted(e.unique_id for e in er.async_get(hass).entities.values())
    return found


def device(hass: HomeAssistant, domain: str, key: str) -> str:
    row = er.async_get(hass).async_get(entity(hass, domain, key))
    assert row is not None and row.device_id is not None
    return row.device_id


async def act(hass: HomeAssistant, domain: str, service: str, key: str) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity(hass, domain, key)}, blocking=True
    )


def both(frame: str) -> list[tuple[str, str]]:
    return [(LEFT, frame), (RIGHT, frame)]


# Discovery and setup


@pytest.mark.parametrize("name", ["AUPING_CM", "AUPING_CM_1234", "My AUPING_CM"])
def test_the_name_anywhere_is_an_auping_bed(name):
    info = _make_service_info(name=name)
    for result in (detect_new_bed(info), detect_bed_type_detailed(info)):
        assert (result.bed_type, result.ambiguous_types) == (BED, None)
        assert result.confidence >= 0.7


@pytest.mark.parametrize("name", ["auping_cm", "AUPING", "Auping_CM"])
def test_other_names_are_not(name):
    assert detect_new_bed(_make_service_info(name=name)).bed_type != BED


async def test_setup_says_which_remote_works_and_asks_for_no_layout(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", BED, ADDRESS)
    assert form["step_id"] == "finish_settings"
    note = form["description_placeholders"]["setup_note"]
    assert "Smart Base" in note and "Regular and Royal" in note and "connect button" in note
    assert not {str(key) for key in form["data_schema"].schema} & {
        const.CONF_MOTOR_COUNT, const.CONF_HAS_MASSAGE, const.CONF_PROTOCOL_VARIANT,
    }
    # The app never bonds, so pairing is not announced as a requirement.
    assert not const.requires_pairing(BED)
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    assert finish.call_args.args[0][const.CONF_BED_TYPE] == BED


@pytest.mark.parametrize(("counts", "expected"), LAYOUTS.items())
async def test_the_bed_reports_its_controls(hass, bed, counts, expected):
    two_sided, motors = expected
    entry = await setup(hass, bed, counts)
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, entry.entry_id)
    covers = {e.unique_id.removeprefix(f"{ADDRESS}_") for e in entries if e.domain == "cover"}
    assert covers == {
        1: {"back", "all_motors"}, 2: {"back", "legs", "all_motors"},
        3: {"head", "back", "legs", "all_motors"},
    }[motors]
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert ("pair_sides" in result["menu_options"]) is two_sided

    # A bed without a side choice moves only its left drive.
    await act(hass, "cover", "open_cover", "all_motors")
    up = "64" * 8
    assert bed.writes == (both(up) + both(STOP) if two_sided else [(LEFT, up), (LEFT, STOP)])


async def test_the_saved_layout_keeps_the_controls_offline(hass, bed):
    entry = await setup(hass, bed, (0, 2, 0))
    stored = entry.data["capabilities"][BED]
    assert stored == {"bed_type": 0, "left_motors": 2, "right_motors": 0}
    offline = AupingController(MagicMock(), stored)
    assert [spec.key for spec in offline.motor_control_specs] == ["back", "legs", "all_motors"]
    assert not supports_single_address_pairing(BED, capabilities={BED: stored})
    assert supports_single_address_pairing(BED, capabilities={BED: stored | {"bed_type": 1}})
    assert not supports_single_address_pairing(BED)
    assert not AupingController(MagicMock()).motor_control_specs


async def test_an_unreadable_layout_is_explained(hass, bed):
    bed.info = record(*DOUBLE)[:92]
    controller = AupingController(MagicMock(client=Link(bed, lambda _link: None)))
    with pytest.raises(HomeAssistantError) as error:
        await controller.async_on_connect(MagicMock())
    assert error.value.translation_key == "auping_bed_information"


async def test_versions_and_serial_number(hass, bed):
    await setup(hass, bed)
    registry = er.async_get(hass)
    for key in ("auping_software", "auping_serial"):
        row = registry.async_get(entity(hass, "sensor", key))
        assert row is not None and row.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        registry.async_update_entity(row.entity_id, disabled_by=None)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    software = hass.states.get(entity(hass, "sensor", "auping_software"))
    assert software.state == "1.2.3"
    assert software.attributes.items() >= {
        "left_control_box": 7, "right_control_box": 8, "remote_1": "4.5", "remote_2": "6.7",
    }.items()
    assert hass.states.get(entity(hass, "sensor", "auping_serial")).state == "SN12345"


# Movement


async def test_a_press_is_one_frame_and_one_stop(hass, bed):
    await setup(hass, bed)
    await act(hass, "cover", "open_cover", "back")
    await act(hass, "cover", "close_cover", "back")
    assert bed.writes == both(BACK_UP) + both(STOP) + both(BACK_DOWN) + both(STOP)


@pytest.mark.parametrize("ending", ["stop", "caller", "unload"])
async def test_a_hold_that_ends_early_still_sends_stop(hass, bed, monkeypatch, ending):
    monkeypatch.setattr(app, "TAP_MS", 9_000)
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("back_up", 9_000))
    )
    await bed.moving(2)
    async with asyncio.timeout(3):
        if ending == "stop":
            await act(hass, "button", "press", "stop")
        elif ending == "caller":
            hold.cancel()
        else:
            await hass.config_entries.async_unload(entry.entry_id)
        await asyncio.wait((hold,))
    assert bed.writes[:4] == both(BACK_UP) + both(STOP)
    assert {frame for _, frame in bed.writes[4:]} <= {STOP}


async def test_a_lost_link_is_reopened_to_send_stop(hass, bed):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("back_up", 9_000))
    )
    await bed.moving(2)
    lost = bed.link
    assert lost is not None
    lost.drop()
    async with asyncio.timeout(3):
        with pytest.raises(HomeAssistantError) as error:
            await hold
    assert error.value.translation_key == "bed_not_connected"
    assert bed.writes == both(BACK_UP) + both(STOP)
    assert bed.links[:2] == [lost] * 2 and lost not in bed.links[2:]


async def test_a_link_that_stops_answering_is_replaced_to_send_stop(hass, bed, monkeypatch):
    monkeypatch.setattr(auping, "_WRITE_TIMEOUT", 0.05)
    entry = await setup(hass, bed)
    hold = asyncio.create_task(entry_runtime(hass, entry.entry_id).async_execute_controller_command(
        lambda c: c.hold_control("back_up", 100)
    ))
    await bed.moving(2)
    stalled = bed.link
    assert stalled is not None and stalled.is_connected
    stalled.stalled = True
    async with asyncio.timeout(3):
        await hold
    assert bed.writes == both(BACK_UP) + both(STOP)
    assert not stalled.is_connected and stalled not in bed.links[2:]


async def test_a_leased_hold_that_loses_its_link_is_stopped_on_a_new_one(hass, bed):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), lease=HoldLease("card", 1, "back_up", 5),
    ))
    await bed.moving(2)
    assert bed.link is not None
    bed.link.drop()
    async with asyncio.timeout(3):
        await asyncio.wait((hold,))
    assert bed.writes == both(BACK_UP) + both(STOP)


async def test_an_unreachable_bed_reports_that_stop_was_not_sent(hass, bed, caplog):
    entry = await setup(hass, bed)
    runtime = entry_runtime(hass, entry.entry_id)
    hold = asyncio.create_task(
        runtime.async_execute_controller_command(lambda c: c.hold_control("back_up", 9_000))
    )
    await bed.moving(2)
    bed.reachable = False
    assert bed.link is not None
    bed.link.drop()
    with pytest.raises(HomeAssistantError):
        await hold
    assert bed.writes == both(BACK_UP)
    assert "Could not stop the bed after a failed movement" in caplog.text
    # Stop reconnects once the bed is back.
    bed.reachable = True
    await act(hass, "button", "press", "stop")
    assert bed.writes == both(BACK_UP) + both(STOP)


async def test_one_side_refusing_stop_does_not_leave_the_other_moving(hass, bed):
    await setup(hass, bed)
    refused = [(LEFT, STOP)]
    bed.refuse = lambda frame: frame in refused and refused.remove(frame) is None
    await act(hass, "cover", "open_cover", "back")
    # The left side is tried again after the right side stopped.
    assert bed.writes == [*both(BACK_UP), (RIGHT, STOP), *both(STOP)]


async def test_a_press_that_ended_does_not_start_the_second_side(hass, bed):
    await setup(hass, bed)
    bed.latency = 2 * TAP_MS / 1000
    await act(hass, "cover", "open_cover", "back")
    assert bed.writes == [(LEFT, BACK_UP), *both(STOP)]


async def test_a_position_reaching_one_side_only_is_stopped(hass, bed):
    await setup(hass, bed)
    recall = "84" * 4 + "64" * 4
    bed.refuse = lambda frame: frame == (RIGHT, recall)
    with pytest.raises(HomeAssistantError):
        await act(hass, "button", "press", "preset_memory_1")
    assert bed.writes == [(LEFT, recall), *both(STOP)]


async def test_a_recall_is_left_to_finish(hass, bed):
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_memory_2")
    assert bed.writes == both("85" * 4 + "64" * 4)


# Saved positions, anti-snore and the alarm


async def test_saving_needs_confirmation(hass, bed):
    await setup(hass, bed)
    with pytest.raises(ServiceValidationError):
        await act(hass, "button", "press", "program_memory_1")
    call = {"device_id": [device(hass, "cover", "back")], "preset": 3}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_preset", call, blocking=True)
    assert not bed.writes
    await hass.services.async_call(DOMAIN, "save_preset", call | {"confirmed": True}, blocking=True)
    assert bed.writes == [("43323341", "06"), ("43323441", "06")]


async def test_anti_snore_and_a_lift_that_only_its_switch_lowers(hass, bed):
    await setup(hass, bed)
    await act(hass, "button", "press", "preset_anti_snore")
    await act(hass, "button", "press", "auping_anti_snore_nudge")
    await act(hass, "switch", "turn_on", "controller_switch_auping_anti_snore_lift")
    lift = "00f20000001e0000"
    assert bed.writes == both("00f0000000640000") + both("00f10000001e0000") + both(lift)
    await act(hass, "button", "press", "stop")
    assert bed.writes[-2:] == both(STOP)
    await act(hass, "switch", "turn_off", "controller_switch_auping_anti_snore_lift")
    assert bed.writes[-2:] == both("00f30000001e0000")


async def alarm(hass: HomeAssistant, bed: Bed, devices: list[str], **data: Any) -> list[tuple[str, str]]:
    bed.writes.clear()
    await hass.config.async_set_time_zone("Europe/Oslo")
    now = datetime(2026, 12, 20, 22, 0, tzinfo=ZoneInfo("Europe/Oslo"))  # Sunday
    with patch("custom_components.adjustable_bed.services.dt_util.now", return_value=now):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": devices, **data}, blocking=True
        )
    return bed.writes


async def test_each_side_of_a_double_bed(hass, bed):
    entry = await setup(hass, bed)
    await split(hass, entry)
    bed.writes.clear()

    for side, char in (("left", LEFT), ("right", RIGHT)):
        bed.writes.clear()
        await act(hass, "cover", "open_cover", f"back_{side}")
        await act(hass, "button", "press", f"preset_memory_1_{side}")
        await act(hass, "button", "press", f"preset_anti_snore_{side}")
        await act(hass, "button", "press", f"auping_anti_snore_nudge_{side}")
        await act(hass, "switch", "turn_on", f"controller_switch_auping_anti_snore_lift_{side}")
        await act(hass, "switch", "turn_off", f"controller_switch_auping_anti_snore_lift_{side}")
        assert bed.writes == [(char, frame) for frame in (
            BACK_UP, STOP, "80" * 4 + "64" * 4, "00f0000000640000", "00f10000001e0000",
            "00f20000001e0000", "00f30000001e0000",
        )]

    sides = {side: device(hass, "cover", f"back_{side}") for side in ("left", "right")}
    registry = dr.async_get(hass)
    (parent,) = {
        d.id for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
    } - set(sides.values())

    async def save(target: str) -> list[tuple[str, str]]:
        bed.writes.clear()
        await hass.services.async_call(
            DOMAIN, "save_preset", {"device_id": [target], "preset": 1, "confirmed": True}, blocking=True
        )
        return bed.writes

    # A position saved for both sides is not the one saved for a side alone.
    assert await save(sides["right"]) == [("43323441", "00")]
    assert await save(parent) == [("43323341", "04"), ("43323441", "04")]

    # Monday 07:00 at UTC+1. The app writes both sides, clearing the one not chosen.
    seven, off = "6054000001", "00" * 5
    chars = ("43343141", "43343241")
    request = {"enabled": True, "time": "07:00"}
    assert await alarm(hass, bed, [sides["left"]], **request) == list(zip(chars, (seven, off), strict=True))
    assert await alarm(hass, bed, [sides["right"]], **request) == list(zip(chars, (off, seven), strict=True))
    # Choosing both devices sets one alarm on both sides instead of the last one only.
    assert await alarm(hass, bed, [*sides.values()], **request) == list(zip(chars, (seven, seven), strict=True))
    assert await alarm(hass, bed, [sides["left"]], enabled=False) == list(zip(chars, (off, off), strict=True))

    # One action on both sides reaches both, as the app's own choice of both does.
    for domain, service, key, frames in (
        ("button", "press", "auping_anti_snore_nudge", ["00f10000001e0000"]),
        ("switch", "turn_on", "controller_switch_auping_anti_snore_lift", ["00f20000001e0000"]),
        ("cover", "open_cover", "back", [BACK_UP, STOP]),
    ):
        bed.writes.clear()
        await hass.services.async_call(domain, service, {
            "entity_id": [entity(hass, domain, f"{key}_{side}") for side in ("left", "right")],
        }, blocking=True)
        # Home Assistant picks the order of the two entities. One side finishes before the other starts.
        assert bed.writes in [
            [(char, frame) for char in order for frame in frames]
            for order in ((LEFT, RIGHT), (RIGHT, LEFT))
        ]


@pytest.mark.parametrize(("domain", "service", "key"), [
    ("button", "press", "stop_right"), ("cover", "stop_cover", "back_right"),
])
async def test_a_side_stops_at_once_while_the_other_side_is_held(hass, bed, domain, service, key):
    entry = await setup(hass, bed)
    await split(hass, entry)
    await act(hass, "button", "press", "preset_memory_1_right")
    bed.writes.clear()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, SingleAddressPairedCoordinator)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), side="left",
    ))
    await bed.moving()
    async with asyncio.timeout(3):
        await act(hass, domain, service, key)
        await asyncio.wait((hold,))
    assert bed.writes == [(LEFT, BACK_UP), (LEFT, STOP), (RIGHT, STOP)]


async def test_stop_for_both_sides_ends_a_hold_on_one(hass, bed):
    entry = await setup(hass, bed)
    await split(hass, entry)
    bed.writes.clear()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, SingleAddressPairedCoordinator)
    hold = asyncio.create_task(runtime.async_execute_controller_command(
        lambda c: c.hold_control("back_up", 9_000), side="left",
    ))
    await bed.moving()
    async with asyncio.timeout(3):
        await act(hass, "button", "press", "stop_both")
        await asyncio.wait((hold,))
    assert bed.writes == [(LEFT, BACK_UP), (LEFT, STOP), *both(STOP)]


async def test_an_alarm_is_cleared_on_the_right_when_the_left_refuses(hass, bed):
    await setup(hass, bed)
    bed.refuse = lambda frame: frame == ("43343141", "00" * 5)
    with pytest.raises(HomeAssistantError):
        await alarm(hass, bed, [device(hass, "cover", "back")], enabled=False)
    assert bed.writes == [("43343241", "00" * 5)]


async def test_a_single_bed_keeps_its_alarm_on_the_left(hass, bed):
    await setup(hass, bed, (0, 2, 0))
    bed_device = device(hass, "cover", "back")
    assert await alarm(hass, bed, [bed_device], enabled=True, time="00:30") == [
        ("43343141", "f8f8ffff01"), ("43343241", "00" * 5),
    ]
    with pytest.raises(ServiceValidationError):
        await alarm(hass, bed, [bed_device], enabled=True, time="07:00", weekdays=["monday"])
    assert not bed.writes


# Privacy


async def test_a_support_capture_hides_the_serial_number_and_wifi(hass):
    """A raw-address capture has no controller, and reads every readable characteristic."""
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    client = MagicMock(is_connected=True)
    client.read_gatt_char = AsyncMock(return_value=bytearray(b"HomeNetwork"))
    runner._client = client
    runner._ensure_connected = AsyncMock(return_value=True)
    wifi = {
        "49bfef84-7ced-401b-aaaf-c3fedb7788a0", "df2fd76f-3990-44bb-afd1-ccd059f310c1",
        "2d52e519-6113-4c3d-9335-734243a784a0", "ed5fa5a9-8f94-4a2b-b0c2-2ae7cff6b21e",
        "3f3ed2d9-84b5-43b5-b446-d06fd01b4746",
    }
    for uuid in (codec.INFO, *sorted(wifi)):
        info = CharacteristicInfo(uuid=uuid.upper(), handle=1, properties=["read", "notify"])
        assert await runner._read_characteristic(MagicMock(uuid=uuid), info, client)
        assert info.read_result == {"hex": REDACTED, "length": 11, "ascii_preview": None}
        await runner._handle_notification(uuid, b"HomeNetwork")
        assert runner._notifications[-1].data_hex == REDACTED
