"""Older Linak apps on the choices of their current versions.

Every frame literal comes from the accepted clean-room reports for AA Control
My Bed 4.0.5 (132) and Tempur Relax Control 2.2.0 (23). Each test sets the bed
up in Home Assistant and drives its entities and actions.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from itertools import combinations, groupby
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed.beds.linak.controller import (
    PROTOCOL_ERROR,
    PROTOCOL_ERROR_CODE,
)
from custom_components.adjustable_bed.beds.linak.protocol import LinakModelVariant
from custom_components.adjustable_bed.const import (
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    LINAK_CONFIG_CHAR_UUID,
    LINAK_CONTROL_CHAR_UUID,
    LINAK_DEVICE_NAME_UUID,
    LINAK_ERROR_CHAR_UUID,
    LINAK_POSITION_MASK_UUID,
    LINAK_POSITION_SERVICE_UUID,
    LINAK_VARIANT_AA_CONTROL_MY_BED,
    LINAK_VARIANT_TEMPUR_RELAX,
)
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from tests.error_helpers import raises_key

STOP = "ff00"
# Down frame of every selection; up frames follow. A383 move-* vectors.
SINGLE = {"head": ("02", "03"), "back": ("0a", "0b"), "legs": ("08", "09"), "feet": ("04", "05")}
PAIRS = {
    ("back", "legs"): ("34", "37"),
    ("back", "head"): ("2d", "33"),
    ("legs", "head"): ("2c", "32"),
    ("head", "feet"): ("20", "29"),
    ("back", "feet"): ("22", "2b"),
    ("legs", "feet"): ("21", "2a"),
}
RECALL, STORE = ("0e", "0f", "0c", "44"), ("38", "39", "3a", "45")
MASKS = {2: 0xC0, 3: 0xE0, 4: 0xF0}
AXES = ("back", "legs", "head", "feet")
Start = Callable[..., Awaitable["Bed"]]


class Bed:
    """A bed set up in Home Assistant, seen through its registry entities."""

    def __init__(self, hass: HomeAssistant, entry, client: MagicMock) -> None:
        self.hass, self.entry, self.client = hass, entry, client
        self.device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0].id
        runtime = loaded_runtime(hass, entry.entry_id)
        assert runtime is not None
        self.runtime = runtime

    def entity(self, domain: str, key: str) -> str | None:
        unique_id = self.runtime.entity_unique_id(key)
        return er.async_get(self.hass).async_get_entity_id(domain, DOMAIN, unique_id)

    async def frames(self, call: Awaitable[object]) -> list[str]:
        """Run one user action and return what was sent, with repeats collapsed."""
        self.client.write_gatt_char.reset_mock()
        await call
        await self.hass.async_block_till_done()
        sent = [
            (item.args[0], item.args[1].hex()) for item in self.client.write_gatt_char.call_args_list
        ]
        assert {uuid for uuid, _ in sent} <= {LINAK_CONTROL_CHAR_UUID, LINAK_CONFIG_CHAR_UUID, LINAK_DEVICE_NAME_UUID}
        return [frame for frame, _ in groupby(frame for _, frame in sent)]

    async def act(self, domain: str, key: str, service: str, **data: object) -> list[str]:
        entity_id = self.entity(domain, key)
        assert entity_id is not None, key
        target = DOMAIN if service == "press_confirmed" else domain
        return await self.frames(
            self.hass.services.async_call(target, service, {"entity_id": entity_id, **data}, blocking=True)
        )

    async def press(self, key: str) -> list[str]:
        return await self.act("button", key, "press")

    async def pair(self, first: str, second: str, direction: str) -> list[str]:
        return await self.frames(
            self.hass.services.async_call(
                DOMAIN,
                "linak_move_simultaneously",
                {
                    "device_id": [self.device], "first_motor": first, "first_direction": direction,
                    "second_motor": second, "second_direction": direction, "duration_ms": 100,
                },
                blocking=True,
            )
        )

    def notify(self, uuid: str, data: str) -> None:
        handler = next(
            item.args[1] for item in reversed(self.client.start_notify.await_args_list) if item.args[0] == uuid
        )
        handler(0, bytearray.fromhex(data))


@pytest.fixture
async def start(
    hass: HomeAssistant, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
    enable_custom_integrations,
) -> AsyncIterator[Start]:
    """Set up one bed; ``mask`` None is a bed without the reference output service."""
    real_sleep = asyncio.sleep

    async def yield_only(_seconds: float) -> None:
        await real_sleep(0)

    async def run(variant: str, *, mask: int | None, motors: int = 2, massage: bool = True) -> Bed:
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data, CONF_PROTOCOL_VARIANT: variant, CONF_MOTOR_COUNT: motors,
                CONF_HAS_MASSAGE: massage, CONF_MOTOR_PULSE_COUNT: 2,
            },
        )
        service = SimpleNamespace(uuid=LINAK_POSITION_SERVICE_UUID, characteristics=[])
        services = {} if mask is None else {service.uuid: service}
        mock_bleak_client.services.__iter__ = lambda self: iter(services.values())
        mock_bleak_client.services.get_service = MagicMock(side_effect=services.get)
        mock_bleak_client.read_gatt_char.side_effect = AsyncMock(
            side_effect=lambda uuid: bytes((mask,)) if mask is not None and uuid == LINAK_POSITION_MASK_UUID else b""
        )
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        bed = Bed(hass, mock_config_entry, mock_bleak_client)
        if variant == LINAK_VARIANT_AA_CONTROL_MY_BED:
            # Spend the cold-link readiness probe before frames are counted.
            await bed.runtime.controller.prepare_for_movement()
        return bed

    with (
        patch("homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
              new_callable=PropertyMock, return_value=True),
        patch("custom_components.adjustable_bed.beds.gatt_write.asyncio.sleep", new=yield_only),
    ):
        yield run


@pytest.mark.parametrize("massage", [False, True])
@pytest.mark.parametrize("motors", [2, 3, 4])
@pytest.mark.parametrize("model", ["basic", "td3", "advanced"])
async def test_aa_4_0_5_layouts_reach_every_frame(start: Start, model: str, motors: int, massage: bool) -> None:
    mask = {"basic": None, "td3": 0, "advanced": MASKS[motors]}[model]
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=mask, motors=motors, massage=massage)
    present = AXES[:motors]

    for axis, (down, up) in SINGLE.items():
        if axis not in present:
            assert bed.entity("cover", axis) is None
            continue
        assert await bed.act("cover", axis, "open_cover") == [up + "00", STOP]
        assert await bed.act("cover", axis, "close_cover") == [down + "00", STOP]
        assert await bed.act("cover", axis, "stop_cover") == [STOP]
    for pair in combinations(AXES, 2):
        if not set(pair) <= set(present):
            with pytest.raises(ServiceValidationError):
                await bed.pair(*pair, "up")
            continue
        down, up = PAIRS[pair]
        assert await bed.pair(*pair, "up") == [up + "00", STOP]
        assert await bed.pair(*pair, "down") == [down + "00", STOP]

    # The current app moves Back and Legs as a pair on a two-motor TD3 bed.
    flat, high = ("3400", "3700") if model == "td3" and motors == 2 else ("0000", "0100")
    assert await bed.press("preset_flat") == [flat, STOP]
    assert await bed.press("preset_both_up") == [high, STOP]

    assert await bed.act("light", "under_bed_lights_assumed", "turn_on") == ["9200"]
    assert await bed.act("light", "under_bed_lights_assumed", "turn_on") == ["9200"]
    assert await bed.act("light", "under_bed_lights_assumed", "turn_off") == ["9300"]
    assert await bed.press("toggle_light") == ["9400"]

    advanced = model != "basic"
    for slot, (recall, store) in enumerate(zip(RECALL, STORE, strict=True), 1):
        if not advanced:
            assert bed.entity("button", f"preset_memory_{slot}") is None
            assert bed.entity("button", f"program_memory_{slot}") is None
            continue
        assert await bed.press(f"preset_memory_{slot}") == [recall + "00", STOP]
        assert await bed.press(f"program_memory_{slot}") == [store + "00"]

    toggles = {"both": "9100", "back": "a600", "legs": "a700"}
    for region, frame in toggles.items():
        if not (advanced and massage):
            assert bed.entity("button", f"linak_massage_power_{region}") is None
            continue
        assert await bed.press(f"linak_massage_power_{region}") == [frame]
    if massage:
        for key, frame in {
            "massage_all_up": "a800", "massage_all_down": "a900", "massage_head_up": "8d00",
            "massage_head_down": "8e00", "massage_foot_up": "8f00", "massage_foot_down": "9000",
            "massage_all_off": "8000", "massage_mode_step": "8100",
        }.items():
            assert await bed.press(key) == [frame]
    assert (bed.entity("button", "linak_factory_reset") is not None) == advanced
    assert bed.entity("button", "factory_reset") is None


async def test_aa_factory_reset_needs_confirmation(start: Start) -> None:
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=0xC0)
    await bed.press("massage_head_toggle")
    assert bed.runtime.controller.persisted_app_state == {"massage_selection": "back"}
    with raises_key("button_confirmation_required", ServiceValidationError):
        await bed.press("linak_factory_reset")
    bed.client.write_gatt_char.assert_not_called()

    assert await bed.act("button", "linak_factory_reset", "press_confirmed", confirmed=True) == ["7f1880"]
    assert bed.client.write_gatt_char.call_args.args[0] == LINAK_CONFIG_CHAR_UUID
    assert bed.runtime.controller.persisted_app_state == {}


async def test_aa_massage_power_forgets_the_selected_region(start: Start) -> None:
    """The bed decides whether one frame starts or stops, so the next choice is sent in full."""
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=0xC0)
    # A blind toggle stays on its own side of a pair.
    assert not any(spec.combine_sides for spec in bed.runtime.controller.controller_button_specs)
    assert await bed.press("massage_head_toggle") == ["8900", "8c00"]
    assert await bed.press("linak_massage_power_back") == ["a600"]
    assert await bed.press("massage_head_toggle") == ["8900", "8c00"]


@pytest.mark.parametrize("mask", [None, 0, 0xC0], ids=["basic", "td3", "advanced"])
async def test_aa_bed_faults_reach_the_sensor_on_every_model(start: Start, mask: int | None) -> None:
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=mask)
    # Models the current app leaves silent connect without an extra read.
    reads = [item.args[0] for item in bed.client.read_gatt_char.await_args_list]
    assert (LINAK_ERROR_CHAR_UUID in reads) == bool(mask)
    sensor = bed.entity("sensor", "linak_protocol_error")
    assert sensor is not None
    for report, name, code in (
        ("01 00 53", "massage", 0x53),
        ("01 00 00", "none", 0),
        ("01 00 29", "channel_one_overload_up", 0x29),
        ("01 00 34", "channel_six_overload_down", 0x34),
        # A diagnostic type without a code table is still an active fault.
        ("02 00 08", "unspecified_fault", None),
        ("01 00", "none", 0),
        ("00 00", "unspecified_fault", None),
        ("01 00 6b", "forced_initialisation_reference_eight", 0x6B),
        ("01 00 14", "none", 0),
    ):
        bed.notify(LINAK_ERROR_CHAR_UUID, report)
        assert bed.runtime.controller_state.get(PROTOCOL_ERROR) == name
        assert bed.runtime.controller_state.get(PROTOCOL_ERROR_CODE) == code


async def test_aa_factory_reset_checks_the_connected_receiver(start: Start) -> None:
    """Saved capabilities can offer the button to a receiver without the service."""
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=0xC0)
    controller = bed.runtime.controller
    controller._capabilities = replace(controller._capabilities, model_variant=LinakModelVariant.STANDARD)
    bed.client.write_gatt_char.reset_mock()
    with raises_key("feature_not_supported", ServiceValidationError):
        await controller.aa_factory_reset()
    bed.client.write_gatt_char.assert_not_called()


async def test_aa_idle_read_of_the_fault_report_is_not_a_fault(start: Start) -> None:
    """The older app only listens, so a value read at connect cannot raise a nameless fault."""
    bed = await start(LINAK_VARIANT_AA_CONTROL_MY_BED, mask=0xC0)
    bed.runtime.controller._handle_error_data(bytes(3))
    assert bed.runtime.controller_state.get(PROTOCOL_ERROR) in (None, "none")


@pytest.mark.parametrize("model", ["no memories", "td3", "advanced"])
async def test_tempur_2_2_0_layouts_reach_every_frame(start: Start, model: str) -> None:
    mask = {"no memories": None, "td3": 0, "advanced": 0xC0}[model]
    bed = await start(LINAK_VARIANT_TEMPUR_RELAX, mask=mask, massage=False)
    # The current app ends a TD3 gesture with the wake frame and its recall with none.
    stop = "fe00" if model == "td3" else STOP
    for axis in ("back", "legs"):
        down, up = SINGLE[axis]
        assert await bed.act("cover", axis, "open_cover") == [up + "00", stop]
        assert await bed.act("cover", axis, "close_cover") == [down + "00", stop]
    assert await bed.pair("back", "legs", "up") == ["3700", stop]
    assert await bed.pair("back", "legs", "down") == ["3400", stop]
    assert await bed.press("preset_flat") == ["3400" if model == "td3" else "0000", stop]
    assert await bed.act("light", "under_bed_lights_assumed", "turn_on") == ["9200"]
    assert await bed.act("light", "under_bed_lights_assumed", "turn_off") == ["9300"]
    for slot, (recall, store) in enumerate(zip(RECALL, STORE, strict=True), 1):
        if model == "no memories":
            assert bed.entity("button", f"preset_memory_{slot}") is None
            continue
        assert await bed.press(f"preset_memory_{slot}") == [recall + "00", *([] if model == "td3" else [STOP])]
        assert await bed.press(f"program_memory_{slot}") == [store + "00"]
    bed.client.read_gatt_char.side_effect = AsyncMock(return_value=b"Bed 1")
    assert await bed.frames(
        bed.hass.services.async_call(DOMAIN, "rename", {"device_id": [bed.device], "name": "Bed 1"}, blocking=True)
    ) == ["4265642031"]
