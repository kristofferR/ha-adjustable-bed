"""A Kaidi bed whose product is only learned while the first command sets up the session."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.const import (
    BED_TYPE_KAIDI,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_HAS_MASSAGE,
    CONF_KAIDI_PRODUCT_ID,
    CONF_KAIDI_ROOM_ID,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_IDLE,
    DOMAIN,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    KAIDI_VARIANT_SEAT_2,
    KAIDI_VARIANT_SEAT_3,
    SIDE_LEFT,
    VARIANT_AUTO,
)
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    build_single_address_pair_entry_data,
)
from custom_components.adjustable_bed.runtime_data import loaded_runtime

ADDRESS = "AA:BB:CC:DD:EE:FF"
ROOM = 0x12345678


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


def _advertisement(product: int) -> MagicMock:
    """Mode 02: room, address, product and actuators."""
    payload = bytes.fromhex(f"c0ff0278563412ffeeddccbbaa0000{product:02x}0100a004030201")
    info = MagicMock(
        address=ADDRESS, manufacturer_data={0xFFFF: payload}, service_data={}, service_uuids=[],
        rssi=-60, source="local", connectable=True, time=0, tx_power=None,
    )
    info.name = "Mouselet"
    return info


class _Bed:
    """The loaded entry, driven as a user would, and the command bytes that reached the bed."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry, client: MagicMock) -> None:
        self.hass, self.entry, self.client = hass, entry, client
        self.codes: list[int] = []
        self.last_seen = MagicMock()

    def entity_id(self, domain: str, key: str) -> str:
        entity_id = er.async_get(self.hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
        assert entity_id is not None, f"{domain} {key}"
        return entity_id

    async def call(self, domain: str, service: str, key: str, **data: object) -> None:
        await self.hass.services.async_call(
            domain, service, {"entity_id": self.entity_id(domain, key), **data}, blocking=True
        )

    async def timed_move(self, **data: object) -> None:
        device = next(iter(er.async_get(self.hass).entities.get_entries_for_config_entry_id(
            self.entry.entry_id
        ))).device_id
        await self.hass.services.async_call(
            DOMAIN, "timed_move", {"device_id": [device], "duration_ms": 1000, **data}, blocking=True
        )


@pytest.fixture
def late_bed(
    hass: HomeAssistant, mock_coordinator_connected: None, mock_bleak_client: MagicMock
) -> Callable[..., object]:
    """Load a bed that nothing has described yet; its advertisement arrives after that."""

    @asynccontextmanager
    async def load(
        variant: str,
        product: int | None,
        pair: Callable[[dict[str, object]], dict[str, Any]] = dict,
        **data: object,
    ) -> AsyncGenerator[_Bed]:
        entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data=pair({
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Kaidi", CONF_BED_TYPE: BED_TYPE_KAIDI,
            CONF_PROTOCOL_VARIANT: variant, CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: True,
            CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 10,
            CONF_CONNECTION_MODE: CONNECTION_MODE_IDLE, **data,
        }))
        entry.add_to_hass(hass)
        bed = _Bed(hass, entry, mock_bleak_client)

        async def written(_uuid: object, frame: bytes, **_kwargs: object) -> None:
            reply = mock_bleak_client.start_notify.call_args.args[1]
            if frame[:3] == b"\x01\x16\x01":
                reply(MagicMock(), bytearray.fromhex("021600"))
                reply(MagicMock(), bytearray.fromhex("010a01000000"))
            elif frame[5] == 0xFE:
                reply(MagicMock(), bytearray.fromhex("0300000000ffffeeddccbbaa04030201"))
            else:
                bed.codes.append(frame[11])

        mock_bleak_client.start_notify = AsyncMock()
        mock_bleak_client.write_gatt_char = AsyncMock(side_effect=written)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert not bed.codes
        seen = _advertisement(product) if product is not None else None
        with patch.object(bluetooth, "async_last_service_info", return_value=seen) as bed.last_seen:
            yield bed
            await hass.config_entries.async_unload(entry.entry_id)

    return load


@pytest.mark.parametrize(
    ("variant", "product", "key", "service", "codes"),
    [
        (KAIDI_VARIANT_SEAT_1, 131, "back", "open_cover", [1, 3]),
        (KAIDI_VARIANT_SEAT_1, 134, "head", "open_cover", [122, 124]),
        (KAIDI_VARIANT_SEAT_2, 132, "back", "close_cover", [11, 12]),
        (KAIDI_VARIANT_SEAT_2, 133, "head", "close_cover", [126, 127]),
        (KAIDI_VARIANT_SEAT_1_2, 134, "head", "open_cover", [122, 125, 124, 127]),
        (KAIDI_VARIANT_SEAT_1, 135, "back", "open_cover", [122, 124]),
        (KAIDI_VARIANT_SEAT_3, 134, "back", "open_cover", [19, 21]),
        (KAIDI_VARIANT_SEAT_3, 130, "head", "open_cover", [19, 21]),
    ],
)
async def test_the_first_press_already_sends_the_products_key(
    late_bed, variant: str, product: int, key: str, service: str, codes: list[int]
) -> None:
    async with late_bed(variant, product) as bed:
        await bed.call("cover", service, key)
        assert bed.codes == codes


async def test_a_head_without_a_key_is_refused_by_the_first_press(late_bed) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 134) as bed:
        head = bed.entity_id("cover", "head")
        assert _state(bed.hass, head).state != "unavailable"
        with pytest.raises(HomeAssistantError):
            await bed.call("cover", "open_cover", "head")
        assert bed.codes == []
        assert _state(bed.hass, head).state == "unavailable"


@pytest.mark.parametrize("lease", [{}, {"hold_owner": "card", "hold_generation": 1}])
async def test_the_first_timed_move_uses_the_products_key(late_bed, lease: dict[str, object]) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_1, 134) as bed:
        await bed.timed_move(motor="head", direction="up", **lease)
        assert set(bed.codes) == {122, 124}
        assert bed.codes[0] == 122 and bed.codes[-1] != 122


async def test_a_refused_first_timed_move_starts_nothing(late_bed) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 134) as bed:
        with pytest.raises(HomeAssistantError):
            await bed.timed_move(motor="head", direction="up")
        assert set(bed.codes) <= {21}  # The caller's Stop, never a start.


async def test_the_first_timer_choice_uses_the_products_minutes(late_bed) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 143) as bed:
        await bed.call("select", "select_option", "massage_timer", option="30 min")
        assert bed.codes == [91]
        timer = _state(bed.hass, bed.entity_id("select", "massage_timer"))
        assert timer.state == "30 min"
        assert timer.attributes["options"] == ["Off", "10 min", "20 min", "30 min"]


async def test_a_first_movement_already_brings_the_products_timer_choices(late_bed) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 143) as bed:
        timer = bed.entity_id("select", "massage_timer")
        assert "45 min" in _state(bed.hass, timer).attributes["options"]
        await bed.call("cover", "open_cover", "back")
        assert _state(bed.hass, timer).attributes["options"] == ["Off", "10 min", "20 min", "30 min"]


async def test_a_known_room_takes_the_target_from_the_beds_own_reply(late_bed) -> None:
    """The scanner is asked for the missing product only; its address can be from another room."""
    async with late_bed(KAIDI_VARIANT_SEAT_1, 131, **{CONF_KAIDI_ROOM_ID: ROOM}) as bed:
        await bed.call("cover", "open_cover", "back")
        assert bed.codes == [1, 3]
        frames = [call.args[1] for call in bed.client.write_gatt_char.await_args_list]
        assert any(len(frame) > 5 and frame[5] == 0xFE for frame in frames)  # The ping.


@pytest.mark.parametrize(
    ("domain", "service", "key", "data"),
    [
        ("select", "select_option", "massage_timer", {"option": "45 min"}),
        ("number", "set_value", "massage_foot_intensity", {"value": 50}),
    ],
)
async def test_massage_the_product_lacks_is_refused_by_the_first_command(
    late_bed, domain: str, service: str, key: str, data: dict[str, object]
) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 143) as bed:
        with pytest.raises(HomeAssistantError):
            await bed.call(domain, service, key, **data)
        assert bed.codes == []


@pytest.mark.parametrize("product", [None, 134])
@pytest.mark.parametrize(
    ("variant", "press", "codes"),
    [
        (KAIDI_VARIANT_SEAT_1, ("cover", "stop_cover", "back"), [3, 124]),
        (KAIDI_VARIANT_SEAT_1, ("cover", "stop_cover", "head"), [3, 124]),
        (KAIDI_VARIANT_SEAT_1, ("button", "press", "stop"), [3, 6, 124, 133]),
        (KAIDI_VARIANT_SEAT_1_2, ("cover", "stop_cover", "back"), [3, 12, 124, 127]),
        (KAIDI_VARIANT_SEAT_3, ("cover", "stop_cover", "head"), [21]),
        (KAIDI_VARIANT_SEAT_3, ("button", "press", "stop"), [21, 24, 139]),
    ],
)
async def test_a_stop_without_a_known_product_releases_every_motor_it_may_mean(
    late_bed, product: int | None, variant: str, press: tuple[str, str, str], codes: list[int]
) -> None:
    room = {CONF_KAIDI_ROOM_ID: ROOM}  # Without a room nothing can reach the bed.
    async with late_bed(variant, product, **room) as bed:
        await bed.call(*press)
        assert bed.codes == codes


@pytest.mark.parametrize(
    ("product", "move", "codes"),
    [
        (134, "move_lumbar_up", [131, 133]),
        (134, "move_lumbar_stop", [133]),
        (None, "move_lumbar_stop", [133]),
    ],
)
async def test_the_lumbar_gate_waits_for_the_product(
    late_bed, product: int | None, move: str, codes: list[int]
) -> None:
    """Its entity follows with the reload, but a command must not be refused meanwhile."""
    async with late_bed(KAIDI_VARIANT_SEAT_1, product, **{CONF_KAIDI_ROOM_ID: ROOM}) as bed:
        await loaded_runtime(bed.hass, bed.entry.entry_id).async_execute_controller_command(
            lambda controller: getattr(controller, move)()
        )
        assert bed.codes == codes


async def test_an_unknown_product_keeps_the_basic_keys(late_bed) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_1, None, **{CONF_KAIDI_ROOM_ID: ROOM}) as bed:
        await bed.call("cover", "open_cover", "back")
        await bed.call("cover", "open_cover", "head")
        await bed.call("select", "select_option", "massage_timer", option="45 min")
        assert bed.codes == [1, 3, 1, 3, 85]


@pytest.mark.parametrize("still_advertising", [True, False])
async def test_a_late_product_rebuilds_the_entities_once_the_link_is_released(
    late_bed, still_advertising: bool
) -> None:
    async with late_bed(KAIDI_VARIANT_SEAT_3, 143) as bed:
        timer = bed.entity_id("select", "massage_timer")
        assert _state(bed.hass, timer).attributes["options"] == ["Off", "15 min", "30 min", "45 min"]
        await bed.call("select", "select_option", "massage_timer", option="30 min")
        coordinator = loaded_runtime(bed.hass, bed.entry.entry_id)
        if not still_advertising:
            bed.last_seen.return_value = None

        await coordinator.async_disconnect()
        await bed.hass.async_block_till_done()

        assert loaded_runtime(bed.hass, bed.entry.entry_id) is not coordinator
        assert bed.entry.data[CONF_KAIDI_PRODUCT_ID] == 143
        assert "capabilities" not in bed.entry.data
        assert _state(bed.hass, timer).attributes["options"] == ["Off", "10 min", "20 min", "30 min"]


async def test_a_late_product_also_corrects_an_automatic_seat(late_bed) -> None:
    """The keys follow the product at once; which sides it drives follows with the entities."""
    async with late_bed(VARIANT_AUTO, 134) as bed:
        await bed.call("cover", "open_cover", "head")
        assert bed.codes == [122, 124]
        bed.codes.clear()
        await loaded_runtime(bed.hass, bed.entry.entry_id).async_disconnect()
        await bed.hass.async_block_till_done()

        await bed.call("cover", "open_cover", "head")
        assert bed.codes == [122, 125, 124, 127]


async def test_a_product_no_app_lists_is_not_stored(late_bed) -> None:
    """It changes no key, and an automatic seat could not be resolved from it."""
    async with late_bed(VARIANT_AUTO, 150) as bed:
        coordinator = loaded_runtime(bed.hass, bed.entry.entry_id)
        await bed.call("cover", "open_cover", "back")
        assert bed.codes == [1, 3]
        await coordinator.async_disconnect()
        await bed.hass.async_block_till_done()
        assert loaded_runtime(bed.hass, bed.entry.entry_id) is coordinator
        assert "capabilities" not in bed.entry.data


def _one_address(single: dict[str, object]) -> dict[str, Any]:
    return build_single_address_pair_entry_data(single, name="Kaidi")


def _two_addresses(single: dict[str, object]) -> dict[str, Any]:
    other = {**single, CONF_ADDRESS: "AA:BB:CC:DD:EE:01"}
    return build_pair_entry_data(single, other, name="Kaidi")


@pytest.mark.parametrize(
    ("variant", "pair"),
    [(KAIDI_VARIANT_SEAT_1_2, _one_address), (KAIDI_VARIANT_SEAT_1, _two_addresses)],
)
async def test_a_pair_reloads_once_for_a_late_product(
    late_bed, variant: str, pair: Callable[[dict[str, object]], dict[str, Any]]
) -> None:
    async with late_bed(variant, 134, pair) as bed:

        async def raise_left_head() -> object:
            """One press, then a released link."""
            runtime = loaded_runtime(bed.hass, bed.entry.entry_id)
            await runtime.child_for_side(SIDE_LEFT).async_execute_controller_command(
                lambda controller: controller.move_head_up()
            )
            assert bed.codes == [122, 124]
            bed.codes.clear()
            await runtime.async_disconnect()
            await bed.hass.async_block_till_done()
            return runtime

        first = await raise_left_head()
        reloaded = await raise_left_head()
        assert reloaded is not first
        assert loaded_runtime(bed.hass, bed.entry.entry_id) is reloaded
