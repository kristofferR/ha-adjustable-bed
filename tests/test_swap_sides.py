"""Swapping which receiver of a two-address pair is the left one (#1182)."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.furnimove.repair import ISSUE_PREFIX
from custom_components.adjustable_bed.beds.linak.controller import LinakCommands
from custom_components.adjustable_bed.const import (
    CONF_BACK_MAX_ANGLE,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_MOTOR_PULSE_COUNT,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MEMBER_ADDRESSES,
    CONF_PAIR_MODE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROFILE_REVIEW_KEPT,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    PAIR_MODE_SINGLE_ADDRESS,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.paired_registry import async_swap_sides
from custom_components.adjustable_bed.pairing import (
    KEY_ORIGIN_DATA,
    KEY_ORIGIN_TITLE,
    can_swap_sides,
    get_child,
    name_after_swap,
    swap_pair_sides,
    with_updated_child,
)
from custom_components.adjustable_bed.previous_setup import (
    async_previous_setup,
    async_remember_previous_setup,
)
from custom_components.adjustable_bed.profile_review import (
    _route_signature,
    kept_profile_choices,
)
from tests.error_helpers import raises_key

from .test_paired_setup import LEFT_ADDR, PAIR_ID, RIGHT_ADDR, _paired_entry, _paired_entry_data

# The receiver that starts on the left is A, the other one B.
A, B = LEFT_ADDR, RIGHT_ADDR


def _pair(**both: Any) -> dict[str, Any]:
    data = _paired_entry_data()
    for child in data[CONF_PAIR_CHILDREN]:
        child.update(both)
    return data


@pytest.mark.parametrize(
    ("data", "allowed"),
    [
        (_pair(), True),
        ({**_pair(), CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS}, False),
        ({**_pair(), CONF_PAIR_CHILDREN: _pair()[CONF_PAIR_CHILDREN][:1]}, False),
        # The app's favorites, alarm or model belong to the left receiver.
        (_pair(**{CONF_PROTOCOL_VARIANT: "tempur_relax"}), False),
        (_pair(**{CONF_PROTOCOL_VARIANT: "aa_control_my_bed"}), False),
        (_pair(**{CONF_BED_TYPE: "truemotion"}), False),
        (_pair(**{CONF_BED_TYPE: "aeroflex"}), False),
        # Each receiver is built as the left or the right one.
        (_pair(**{CONF_BED_TYPE: "mls_sleep", CONF_PROTOCOL_VARIANT: "left"}), False),
        (_pair(**{CONF_BED_TYPE: "ruimengsi_sleep", CONF_PROTOCOL_VARIANT: "left_pair"}), False),
    ],
)
def test_swap_needs_sides_that_are_only_names(data: dict[str, Any], allowed: bool) -> None:
    assert can_swap_sides(data) is allowed


@pytest.mark.parametrize(
    ("name", "side", "expected"),
    [
        ("Bed Left", SIDE_LEFT, "Bed Right"),
        ("bed_right", SIDE_RIGHT, "bed_left"),
        ("RIGHT bed", SIDE_RIGHT, "LEFT bed"),
        ("RC2", SIDE_LEFT, "RC2"),
        # Already named after the side it moves to.
        ("RC2 left", SIDE_RIGHT, "RC2 left"),
        ("Bright room", SIDE_RIGHT, "Bright room"),
    ],
)
def test_only_a_name_that_says_the_side_changes(name: str, side: str, expected: str) -> None:
    assert name_after_swap(name, side) == expected


def test_swapping_twice_restores_the_pair() -> None:
    data = _paired_entry_data()
    left = data[CONF_PAIR_CHILDREN][0]
    left[CONF_BLE_BOND_ESTABLISHED] = True
    left[KEY_ORIGIN_TITLE] = "Left bed"
    left[KEY_ORIGIN_DATA] = {CONF_ADDRESS: A, CONF_NAME: "Left bed"}
    data["pair_physical_devices"] = {SIDE_LEFT: {"model": "A"}, SIDE_RIGHT: {"model": "B"}}
    data["profile_migration"] = {"from_version": 4, "sides": {SIDE_LEFT: "a", SIDE_RIGHT: "b"}}
    before = deepcopy(data)

    swapped = swap_pair_sides(data)

    assert data == before
    assert swapped[CONF_PAIR_ID] == PAIR_ID
    assert swapped[CONF_PAIR_MEMBER_ADDRESSES] == [B, A]
    moved = get_child(swapped, SIDE_RIGHT)
    assert moved is not None
    assert (moved["address"], moved["origin_title"]) == (A, "Right bed")
    # The bond belongs to the receiver, so it never stays behind on the side.
    assert moved[CONF_BLE_BOND_ESTABLISHED] is True
    assert CONF_BLE_BOND_ESTABLISHED not in swapped[CONF_PAIR_CHILDREN][0]
    # A later separation names the bed after its new side too.
    assert moved["origin_data"] == {CONF_ADDRESS: A, CONF_NAME: "Right bed"}
    assert swapped["pair_physical_devices"][SIDE_RIGHT] == {"model": "A"}
    assert swapped["profile_migration"]["sides"] == {SIDE_LEFT: "b", SIDE_RIGHT: "a"}
    assert swap_pair_sides(swapped) == before


type Writes = list[tuple[str, bytes]]


@pytest.fixture
def writes(
    mock_coordinator_connected: None,
    mock_establish_connection: AsyncMock,
    mock_async_ble_device_from_address: MagicMock,
    mock_bleak_client: MagicMock,
) -> Writes:
    """Give each receiver its own link; return every frame with its address."""
    del mock_coordinator_connected
    sent: Writes = []

    def device(_hass: HomeAssistant, address: str, **_kwargs: Any) -> MagicMock:
        found = MagicMock(address=address, details={"source": "local"})
        found.name = "Bed"
        return found

    async def connect(_client_class: Any, found: Any, *_args: Any, **_kwargs: Any) -> MagicMock:
        client = MagicMock(is_connected=True, services=mock_bleak_client.services)
        client.start_notify = client.stop_notify = AsyncMock()
        client.pair = AsyncMock(return_value=True)
        client.read_gatt_char = AsyncMock(return_value=b"")

        async def write(_char: Any, data: bytes, **_kwargs: Any) -> None:
            sent.append((found.address, bytes(data)))

        async def disconnect() -> None:
            client.is_connected = False

        client.write_gatt_char = AsyncMock(side_effect=write)
        client.disconnect = AsyncMock(side_effect=disconnect)
        return client

    mock_async_ble_device_from_address.side_effect = device
    mock_establish_connection.side_effect = connect
    return sent


def _estimate_store(address: str, up_s: float) -> dict[str, Any]:
    return {
        "version": pe.STORAGE_VERSION,
        "key": pe.storage_key(address),
        "data": {
            "motors": {
                "back": {"up_s": up_s, "down_s": 10.0, "percent": 40.0, "moves_since_reference": 1}
            },
            "positions": [
                {"id": "both", "name": "Reading", "button": True, "targets": {"back": up_s}, "place": 0},
                *(
                    [{"id": "only", "name": "Snore", "button": True, "targets": {"back": 9.0}, "place": 1}]
                    if address == A
                    else []
                ),
            ],
        },
    }


@pytest.fixture
async def pair(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    writes: Writes,
    enable_custom_integrations: None,
) -> MockConfigEntry:
    """A loaded pair whose receivers differ in everything a swap must not mix up."""
    del writes, enable_custom_integrations
    assert await async_setup_component(hass, "repairs", {})
    for address, up_s in ((A, 20.0), (B, 30.0)):
        hass_storage[pe.storage_key(address)] = _estimate_store(address, up_s)
    entry = _paired_entry(hass)
    data = deepcopy(dict(entry.data))
    data[CONF_PAIR_CHILDREN][0][CONF_MOTOR_PULSE_COUNT] = 7
    data[CONF_PAIR_CHILDREN][1].update({CONF_NAME: "RC2", CONF_PREFERRED_ADAPTER: "proxy"})
    hass.config_entries.async_update_entry(entry, data=data, options={CONF_BACK_MAX_ANGLE: 60.0})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = dr.async_get(hass)
    registry.async_update_child_device(_side_device(hass, entry, B).id, name_by_user="My right bed")
    return entry


def _side_device(hass: HomeAssistant, entry: MockConfigEntry, address: str) -> dr.ChildDeviceEntry:
    device = dr.async_get(hass).async_get_child_device_by_identifier(
        (DOMAIN, address), entry.entry_id
    )
    assert device is not None
    return device


def _runtime(hass: HomeAssistant, entry: MockConfigEntry) -> PairedBedCoordinator:
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert isinstance(runtime, PairedBedCoordinator)
    return runtime


def _rows(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, tuple[Any, ...]]:
    return {
        row.id: (row.entity_id, row.unique_id, row.device_id, row.name, row.area_id)
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


async def _swap_from_the_menu(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Confirm the swap in Configure; return what the screen says it will do."""
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    form = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "swap_sides"}
    )
    # Nothing happens until the box is ticked.
    form = await hass.config_entries.options.async_configure(form["flow_id"], {"confirm": False})
    assert form["type"] is FlowResultType.FORM
    placeholders = form["description_placeholders"]
    assert placeholders is not None
    done = await hass.config_entries.options.async_configure(form["flow_id"], {"confirm": True})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return dict(placeholders)


async def test_swap_moves_the_side_and_keeps_everything_else_with_its_receiver(
    hass: HomeAssistant, pair: MockConfigEntry, writes: Writes
) -> None:
    entities = er.async_get(hass)
    back = {
        address: entities.async_get_entity_id("number", DOMAIN, f"{address}_back_position_estimated")
        for address in (A, B)
    }
    assert back[A] is not None and back[B] is not None
    entities.async_update_entity(back[A], name="My left back")
    rows, data = _rows(hass, pair), deepcopy(dict(pair.data))
    devices = {address: _side_device(hass, pair, address) for address in (A, B)}
    await async_remember_previous_setup(hass, pair.entry_id, pair.data, pair.options)
    assert hass.states.get(back[A]).attributes["bed_side"] == SIDE_LEFT

    shown = await _swap_from_the_menu(hass, pair)

    assert shown == {
        "left": "Left",
        "right": "My right bed",
        "new_left": "My left bed",
        "new_right": "Right",
    }
    assert pair.state is ConfigEntryState.LOADED
    runtime = _runtime(hass, pair)
    assert {side: child.address for side, child in runtime.children.items()} == {
        SIDE_LEFT: B,
        SIDE_RIGHT: A,
    }
    # No entity is lost, added, renamed or handed to the other bed.
    assert _rows(hass, pair) == rows
    assert hass.states.get(back[A]).attributes["bed_side"] == SIDE_RIGHT
    assert hass.states.get(back[B]).attributes["bed_side"] == SIDE_LEFT
    renamed = {address: _side_device(hass, pair, address) for address in (A, B)}
    assert {address: device.id for address, device in renamed.items()} == {
        address: device.id for address, device in devices.items()
    }
    assert (renamed[A].name, renamed[A].name_by_user) == ("Right", None)
    assert (renamed[B].name, renamed[B].name_by_user) == ("RC2", "My left bed")

    # Each receiver keeps its own settings, and the shared options stay.
    left, right = get_child(pair.data, SIDE_LEFT), get_child(pair.data, SIDE_RIGHT)
    assert left is not None and right is not None
    assert (left[CONF_PREFERRED_ADAPTER], left.get(CONF_MOTOR_PULSE_COUNT)) == ("proxy", None)
    assert (right[CONF_PREFERRED_ADAPTER], right.get(CONF_MOTOR_PULSE_COUNT)) == ("auto", 7)
    assert pair.options == {CONF_BACK_MAX_ANGLE: 60.0}

    # Calibration and saved positions follow the bed under its new side.
    manager = pe.position_estimates(hass, pair.entry_id)
    assert manager is not None
    assert (manager.beds[A].side, manager.beds[A].motors["back"].up_s) == (SIDE_RIGHT, 20.0)
    assert {position.id: position.targets for position in manager.positions} == {
        "both": {SIDE_LEFT: {"back": 30.0}, SIDE_RIGHT: {"back": 20.0}},
        "only": {SIDE_RIGHT: {"back": 9.0}},
    }

    # The match button and `side` name the side; an entity names its bed.
    match = entities.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_move_left_to_match_right")
    assert match is not None
    with patch(
        "custom_components.adjustable_bed.position_estimate_entities.async_match_side"
    ) as move:
        for bed in manager.beds.values():
            bed.set_reference()
        await hass.services.async_call("button", "press", {"entity_id": match}, blocking=True)
    move.assert_awaited_once_with(hass, manager, manager.beds[B], manager.beds[A])
    parent = _side_device(hass, pair, A).parent_device_id
    for target, address in (
        ({"device_id": parent, "side": SIDE_LEFT}, B),
        ({"device_id": devices[A].id}, A),
    ):
        writes.clear()
        await hass.services.async_call(DOMAIN, "stop_all", target, blocking=True)
        assert {sent_to for sent_to, _frame in writes} == {address}

    # Reconfigure still offers the setup from before the swap, on the new sides.
    previous = await async_previous_setup(hass, pair)
    assert previous is not None
    assert get_child(previous["data"], SIDE_LEFT)["address"] == B

    # Swapping back restores the pair exactly.
    await _swap_from_the_menu(hass, pair)
    assert dict(pair.data) == data
    assert _rows(hass, pair) == rows
    assert _side_device(hass, pair, B).name_by_user == "My right bed"


async def test_a_confirmed_swap_closes_the_beds_other_dialogs(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    """They were opened for the old sides, so they would save to the wrong bed."""
    options, config = hass.config_entries.options, hass.config_entries.flow
    repairs = repairs_flow_manager(hass)
    assert repairs is not None
    other = MockConfigEntry(domain=DOMAIN, data={CONF_ADDRESS: "AA:BB:CC:DD:EE:09"})
    other.add_to_hass(hass)

    async def open_dialog(step: str) -> str:
        menu = await options.async_init(pair.entry_id)
        form = await options.async_configure(menu["flow_id"], {"next_step_id": step})
        assert form["type"] is FlowResultType.FORM
        return form["flow_id"]

    async def open_repair(entry: MockConfigEntry, side: str | None) -> str:
        issue_id = f"{ISSUE_PREFIX}{entry.entry_id}"
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            config_entry_id=entry.entry_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="furnimove_layout",
            data={"entry_id": entry.entry_id, "side": side},
        )
        form = await repairs.async_init(DOMAIN, context={"issue_id": issue_id})
        assert form["type"] is FlowResultType.FORM
        return form["flow_id"]

    await open_dialog("left_settings")
    stale_swap = await open_dialog("swap_sides")
    await config.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": pair.entry_id}
    )
    await open_repair(pair, SIDE_LEFT)
    others_repair = await open_repair(other, None)

    await _swap_from_the_menu(hass, pair)

    assert not options.async_progress()
    assert not config.async_progress_by_handler(DOMAIN)
    assert [flow["flow_id"] for flow in repairs.async_progress()] == [others_repair]
    with pytest.raises(UnknownFlow):
        await options.async_configure(stale_swap, {"confirm": True})
    assert _runtime(hass, pair).children[SIDE_LEFT].address == B


async def test_a_running_movement_stops_on_its_own_bed_before_the_swap(
    hass: HomeAssistant, pair: MockConfigEntry, writes: Writes
) -> None:
    move = hass.async_create_task(
        _runtime(hass, pair).async_execute_controller_command(
            lambda controller: controller.move_back_up(), side=SIDE_LEFT
        )
    )
    writes.clear()
    async with asyncio.timeout(5):
        while not writes:
            await asyncio.sleep(0)
    before_swap: Writes = []

    def swap(data: dict[str, Any]) -> dict[str, Any]:
        before_swap.extend(writes)
        return swap_pair_sides(data)

    with patch("custom_components.adjustable_bed.paired_registry.swap_pair_sides", swap):
        await async_swap_sides(hass, pair)
    await asyncio.gather(move, return_exceptions=True)

    assert {address for address, _frame in before_swap} == {A}
    assert before_swap[-1] == (A, LinakCommands.MOVE_STOP)
    assert _runtime(hass, pair).children[SIDE_RIGHT].address == A


async def test_a_reload_during_the_swap_waits_for_it(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    reloads: list[asyncio.Task[bool]] = []

    async def migrate(*_args: Any) -> bool:
        reloads.append(hass.async_create_task(hass.config_entries.async_reload(pair.entry_id)))
        await asyncio.sleep(0.01)
        return True

    with patch(
        "custom_components.adjustable_bed.paired_registry.async_migrate_entry_store", migrate
    ):
        await async_swap_sides(hass, pair)
    assert await reloads[0]
    assert _runtime(hass, pair).children[SIDE_LEFT].address == B


async def test_a_save_accepted_during_the_swap_is_kept(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    async def migrate(*_args: Any) -> bool:
        hass.config_entries.async_update_entry(
            pair, data=with_updated_child(pair.data, SIDE_LEFT, {CONF_MOTOR_PULSE_COUNT: 3})
        )
        return True

    with patch(
        "custom_components.adjustable_bed.paired_registry.async_migrate_entry_store", migrate
    ):
        await async_swap_sides(hass, pair)
    moved = get_child(pair.data, SIDE_RIGHT)
    assert moved is not None
    assert (moved["address"], moved.get(CONF_MOTOR_PULSE_COUNT)) == (A, 3)


async def test_a_swap_before_the_integration_has_started_finishes(
    hass: HomeAssistant, writes: Writes, enable_custom_integrations: None
) -> None:
    entry = _paired_entry(hass)
    assert DOMAIN not in hass.config.components
    async with asyncio.timeout(5):
        await async_swap_sides(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert _runtime(hass, entry).children[SIDE_LEFT].address == B


async def test_a_kept_app_review_is_not_asked_again(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    """The review is stored by route in side order, which differs on a mixed pair."""
    data = deepcopy(dict(pair.data))
    data[CONF_PAIR_CHILDREN][1][CONF_PROTOCOL_VARIANT] = "carpe_diem"
    data[CONF_PROFILE_REVIEW_KEPT] = {"route": _route_signature(data), "apps": ["app"]}
    hass.config_entries.async_update_entry(pair, data=data)
    await hass.async_block_till_done()

    await async_swap_sides(hass, pair)

    assert kept_profile_choices(pair.data) == {"app"}


async def test_a_pair_that_cannot_start_gets_its_sides_back(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    rows, data = _rows(hass, pair), deepcopy(dict(pair.data))

    def refuse_swapped(entry: MockConfigEntry) -> None:
        if entry.data[CONF_PAIR_MEMBER_ADDRESSES] == [B, A]:
            raise ConfigEntryError("refused")

    with (
        patch(
            "custom_components.adjustable_bed.async_track_combine_beds_issue",
            side_effect=lambda _hass, entry: refuse_swapped(entry),
        ),
        raises_key("pair_change_failed", HomeAssistantError),
    ):
        await async_swap_sides(hass, pair)

    assert pair.state is ConfigEntryState.LOADED
    assert dict(pair.data) == data
    assert _rows(hass, pair) == rows
    assert _side_device(hass, pair, B).name_by_user == "My right bed"


async def test_a_pair_that_does_not_unload_is_left_alone(
    hass: HomeAssistant, pair: MockConfigEntry
) -> None:
    data = deepcopy(dict(pair.data))
    with (
        patch.object(hass.config_entries, "async_unload", return_value=False),
        raises_key("pair_change_failed", HomeAssistantError),
    ):
        await async_swap_sides(hass, pair)
    assert dict(pair.data) == data
    assert _side_device(hass, pair, B).name_by_user == "My right bed"


async def test_beds_out_of_reach_still_swap(
    hass: HomeAssistant, pair: MockConfigEntry, mock_establish_connection: AsyncMock
) -> None:
    """Home Assistant retries unreachable beds, so the swap itself is done."""
    mock_establish_connection.side_effect = TimeoutError
    await async_swap_sides(hass, pair)
    assert pair.state is ConfigEntryState.SETUP_RETRY
    assert get_child(pair.data, SIDE_LEFT)["address"] == B
