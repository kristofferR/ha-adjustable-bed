"""Estimated-position entities and actions on a set-up OCTO bed (#601)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.octo.controller import (
    OctoController,
    OctoStar2Controller,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_OCTO,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    OCTO_VARIANT_STANDARD,
    OCTO_VARIANT_STAR2,
)
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.position_estimate_entities import (
    MatchSideButton,
    async_setup_estimate_buttons,
)

ADDRESS = "AA:BB:CC:DD:EE:61"
ENTRY_ID = "octo_estimate_entry"


@pytest.fixture
async def octo_bed(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_octo_ready_transport: None,
    enable_custom_integrations: None,
    request: pytest.FixtureRequest,
) -> MockConfigEntry:
    """An OCTO bed with calibrated back and legs and a stored 40% back estimate."""
    hass_storage[pe.storage_key(ADDRESS)] = {
        "version": pe.STORAGE_VERSION,
        "key": pe.storage_key(ADDRESS),
        "data": {
            "motors": {
                "back": {"up_s": 20.0, "down_s": 10.0, "percent": 40.0},
                "legs": {"up_s": 10.0, "down_s": 8.0, "percent": 0.0},
                "head": {"up_s": None, "down_s": None},
            },
            "positions": [],
        },
    }
    motor_count = getattr(request, "param", 2)
    if motor_count == 1:
        hass_storage[pe.storage_key(ADDRESS)]["data"]["motors"] = {
            "tv_lift": {"up_s": 20.0, "down_s": 10.0, "percent": 40.0}
        }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bedroom bed",
        data={
            "address": ADDRESS,
            "name": "Bedroom bed",
            CONF_BED_TYPE: BED_TYPE_OCTO,
            CONF_MOTOR_COUNT: motor_count,
            CONF_OCTO_MOTOR_COUNT_OVERRIDE: str(motor_count),
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PREFERRED_ADAPTER: "auto",
            CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STANDARD,
        },
        unique_id=ADDRESS,
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def entity_id(hass: HomeAssistant, domain: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, key
    return found


def device_id(hass: HomeAssistant) -> str:
    row = er.async_get(hass).async_get(entity_id(hass, "button", "estimate_remote_used"))
    assert row is not None and row.device_id is not None
    return row.device_id


async def call(hass: HomeAssistant, service: str, **data: Any) -> Any:
    return await hass.services.async_call(
        DOMAIN,
        service,
        {"device_id": device_id(hass), **data},
        blocking=True,
        return_response=service == "estimate_save_position",
    )


async def test_restored_estimate_is_unconfirmed_until_the_user_confirms(
    hass: HomeAssistant, octo_bed: MockConfigEntry
) -> None:
    back = entity_id(hass, "number", "back_position_estimated")
    state = hass.states.get(back)
    assert state is not None
    assert state.state == STATE_UNKNOWN
    assert state.attributes["estimate_state"] == "unconfirmed"
    assert state.attributes["last_estimate"] == 40.0
    assert state.attributes["full_travel_up_s"] == 20.0
    assert state.name == "Bedroom bed Back position (estimated)"
    # Enabled but not calibrated: unavailable.
    head = hass.states.get(entity_id(hass, "number", "head_position_estimated"))
    assert head is not None and head.state == STATE_UNAVAILABLE

    with pytest.raises(ServiceValidationError):
        await call(hass, "estimate_save_position", name="Reading")

    await call(hass, "estimate_confirm_unchanged")
    state = hass.states.get(back)
    assert state is not None and state.state == "40"
    assert hass.states.get(entity_id(hass, "sensor", "saved_positions")) is not None


async def test_cover_moves_are_timed_and_remote_use_invalidates(
    hass: HomeAssistant, octo_bed: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    monkeypatch.setattr(pe, "_clock", lambda: clock[0])

    async def move(_self: OctoController) -> None:
        # Time the configured native movement, not a fixed one-second hold.
        clock[0] += 1.2

    await call(hass, "estimate_set_reference", motors=["back"])
    with patch.object(OctoController, "move_back_up", move):
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": entity_id(hass, "cover", "back")}, blocking=True
        )
    back = entity_id(hass, "number", "back_position_estimated")
    assert hass.states.get(back).state == "6"

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id(hass, "button", "estimate_remote_used")},
        blocking=True,
    )
    state = hass.states.get(back)
    assert state.state == STATE_UNKNOWN
    assert state.attributes["estimate_reason"] == "remote"

    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id(hass, "button", "set_back_reference")},
        blocking=True,
    )
    assert hass.states.get(back).state == "0"


@pytest.mark.parametrize("octo_bed", [1], indirect=True)
async def test_tv_lift_estimate_slider_saved_position_and_reference(
    hass: HomeAssistant, octo_bed: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A standalone lift can calibrate, move to a percentage and recall a saved height."""
    clock = [0.0]
    monkeypatch.setattr(pe, "_clock", lambda: clock[0])
    moves: list[tuple[str, int]] = []

    async def hold(_self: OctoController, control: str, duration_ms: int) -> None:
        moves.append((control, duration_ms))
        clock[0] += duration_ms / 1000

    async def delay(_seconds: float) -> None:
        return

    lift_id = entity_id(hass, "number", "tv_lift_position_estimated")
    state = hass.states.get(lift_id)
    assert state is not None and state.state == STATE_UNKNOWN
    assert state.name == "Bedroom bed TV lift position (estimated)"
    assert state.attributes["icon"] == "mdi:television-classic"
    assert "max_angle" not in state.attributes
    cover_state = hass.states.get(entity_id(hass, "cover", "tv_lift"))
    assert cover_state is not None
    assert cover_state.attributes["hold_lease_mode"] == "stream"
    assert cover_state.attributes["hold_lease_motor"] == "tv_lift"
    await call(hass, "estimate_set_reference", motors=["tv_lift"])

    with (
        patch.object(OctoController, "hold_control", hold),
        patch("custom_components.adjustable_bed.services.asyncio.sleep", delay),
    ):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": lift_id, "value": 50}, blocking=True
        )
        assert hass.states.get(lift_id).state == "50"
        await call(hass, "estimate_save_position", name="TV open")
        await hass.services.async_call(
            "number", "set_value", {"entity_id": lift_id, "value": 0}, blocking=True
        )
        await call(hass, "estimate_recall_position", position="TV open")

    assert moves == [("tv_lift_up", 10000), ("tv_lift_down", 5000), ("tv_lift_up", 10000)]
    assert hass.states.get(lift_id).state == "50"
    await call(hass, "estimate_mark_unknown")
    assert hass.states.get(lift_id).state == STATE_UNKNOWN
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": entity_id(hass, "button", "set_tv_lift_reference")},
        blocking=True,
    )
    assert hass.states.get(lift_id).state == "0"


async def test_recall_moves_motors_together_while_they_head_the_same_way(
    hass: HomeAssistant, octo_bed: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Back and legs share the bed's combined step, then the further one finishes alone."""
    clock = [0.0]
    monkeypatch.setattr(pe, "_clock", lambda: clock[0])
    moves: list[tuple[str, int]] = []

    async def hold(_self: OctoController, control: str, duration_ms: int) -> None:
        moves.append((control, duration_ms))
        clock[0] += duration_ms / 1000

    async def delay(_seconds: float) -> None:
        return

    back = entity_id(hass, "number", "back_position_estimated")
    legs = entity_id(hass, "number", "legs_position_estimated")

    async def move_to(entity: str, value: int) -> None:
        await hass.services.async_call(
            "number", "set_value", {"entity_id": entity, "value": value}, blocking=True
        )

    await call(hass, "estimate_set_reference", motors=["back", "legs"])
    with (
        patch.object(OctoController, "hold_control", hold),
        patch("custom_components.adjustable_bed.services.asyncio.sleep", delay),
    ):
        await move_to(back, 50)
        await move_to(legs, 40)
        await call(hass, "estimate_save_position", name="Reading")
        await move_to(back, 0)
        await move_to(legs, 0)
        moves.clear()

        # Both rise: 4 s together, then the back's remaining 6 s.
        await call(hass, "estimate_recall_position", position="Reading")
        assert moves == [("back_legs_up", 4000), ("back_up", 6000)]
        assert (hass.states.get(back).state, hass.states.get(legs).state) == ("50", "40")

        # Opposite ways cannot share a step.
        await move_to(back, 0)
        moves.clear()
        await call(hass, "estimate_recall_position", position="Reading")
        assert moves == [("back_up", 10000)]

        await move_to(back, 0)
        await move_to(legs, 80)
        moves.clear()
        await call(hass, "estimate_recall_position", position="Reading")
        assert moves == [("back_up", 10000), ("legs_down", 3200)]


async def test_star2_moves_are_estimated_without_a_stop_frame(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_octo_ready_transport: None,
    enable_custom_integrations: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Star2 move ends with its frame refresh, which times it like a STOP (#1182)."""
    hass_storage[pe.storage_key(ADDRESS)] = {
        "version": pe.STORAGE_VERSION,
        "key": pe.storage_key(ADDRESS),
        "data": {
            "motors": {
                "back": {"up_s": 20.0, "down_s": 10.0},
                "legs": {"up_s": 10.0, "down_s": 8.0},
            },
            "positions": [],
        },
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bedroom bed",
        data={
            "address": ADDRESS,
            "name": "Bedroom bed",
            CONF_BED_TYPE: BED_TYPE_OCTO,
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PREFERRED_ADAPTER: "auto",
            CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STAR2,
            CONF_MOTOR_PULSE_COUNT: 21,
            CONF_MOTOR_PULSE_DELAY_MS: 50,
        },
        unique_id=ADDRESS,
        entry_id=ENTRY_ID,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    clock = [0.0]
    monkeypatch.setattr(pe, "_clock", lambda: clock[0])
    frames: list[tuple[bytes, int]] = []

    async def write(
        _self: OctoStar2Controller, frame: bytes, repeat_count: int = 1, repeat_delay_ms: int = 0
    ) -> None:
        # The motor runs from the first frame until the refresh ends.
        frames.append((frame, repeat_count))
        clock[0] += (repeat_count - 1) * repeat_delay_ms / 1000

    back = entity_id(hass, "number", "back_position_estimated")
    legs = entity_id(hass, "number", "legs_position_estimated")
    await call(hass, "estimate_set_reference")
    with patch.object(OctoStar2Controller, "write_command", write):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": back, "value": 50}, blocking=True
        )
        # Both Up drives both motors for its 21 taps, one second.
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": entity_id(hass, "cover", "back_legs")},
            blocking=True,
        )

    assert frames == [
        (OctoStar2Controller.CMD_HEAD_UP, 201),
        (OctoStar2Controller.CMD_BOTH_UP, 21),
    ]
    assert (hass.states.get(back).state, hass.states.get(legs).state) == ("55", "10")


async def test_moving_a_saved_position_reorders_the_card_list(
    hass: HomeAssistant, octo_bed: MockConfigEntry
) -> None:
    await call(hass, "estimate_set_reference")
    await call(hass, "estimate_save_position", name="Reading")
    await call(hass, "estimate_save_position", name="Sleep")
    await hass.services.async_call(
        DOMAIN,
        "estimate_move_position",
        {"device_id": device_id(hass), "position": "Reading", "direction": "later"},
        blocking=True,
    )
    sensor = hass.states.get(entity_id(hass, "sensor", "saved_positions"))
    assert [item["name"] for item in sensor.attributes["positions"]] == ["Sleep", "Reading"]


async def test_saved_position_gets_an_optional_button(
    hass: HomeAssistant, octo_bed: MockConfigEntry
) -> None:
    await call(hass, "estimate_set_reference")
    response = await call(hass, "estimate_save_position", name="Reading")
    position_id = response["position_id"]
    sensor = hass.states.get(entity_id(hass, "sensor", "saved_positions"))
    assert sensor.state == "1"
    assert sensor.attributes["positions"] == [
        {
            "id": position_id,
            "name": "Reading",
            "button": True,
            "beds": {"bed": {"back": 0.0, "legs": 0.0}},
        }
    ]
    button = entity_id(hass, "button", f"saved_position_{position_id}")
    assert hass.states.get(button).name == "Bedroom bed Reading"

    await call(hass, "estimate_rename_position", position="Reading", name="Read", create_button=False)
    await hass.async_block_till_done()
    assert er.async_get(hass).async_get(button) is None

    await call(hass, "estimate_rename_position", position="Read", name="Read", create_button=True)
    await hass.async_block_till_done()
    assert entity_id(hass, "button", f"saved_position_{position_id}")

    await call(hass, "estimate_delete_position", position=position_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id(hass, "sensor", "saved_positions")).state == "0"
    assert (
        er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, f"{ADDRESS}_saved_position_{position_id}"
        )
        is None
    )


LEFT, RIGHT = "AA:BB:CC:DD:EE:71", "AA:BB:CC:DD:EE:72"


async def paired_estimates(
    hass: HomeAssistant,
) -> tuple[MockConfigEntry, PairedBedCoordinator, pe.PositionEstimates, dr.DeviceEntry]:
    """A two-address OCTO pair whose sides both estimate the back."""
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.adjustable_bed import (
        _async_ensure_paired_device_registry,
        _build_paired_children,
        async_register_services,
    )
    from custom_components.adjustable_bed.const import (
        CONF_PAIR_CHILDREN,
        CONF_PAIR_ID,
        CONF_PAIR_MEMBER_ADDRESSES,
        CONF_PAIR_MODE,
        CONF_SIDE,
        PAIR_MODE_SEPARATE_ADDRESS,
    )
    from custom_components.adjustable_bed.paired_registry import (
        _device_for_entry_and_identifier,
    )

    snapshot = {"octo": {"memory_count": 0, "discovered_motor_count": 2, "has_pin": False}}

    def child(side: str, address: str) -> dict[str, Any]:
        return {
            CONF_SIDE: side,
            "address": address,
            "name": side.capitalize(),
            CONF_BED_TYPE: BED_TYPE_OCTO,
            CONF_MOTOR_COUNT: 2,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PREFERRED_ADAPTER: "auto",
            "capabilities": snapshot,
        }

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_PAIR_ID: "pair_estimates",
            CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
            CONF_BED_TYPE: BED_TYPE_OCTO,
            "name": "Master Bed",
            CONF_PREFERRED_ADAPTER: "auto",
            CONF_PAIR_MEMBER_ADDRESSES: [LEFT, RIGHT],
            CONF_PAIR_CHILDREN: [child("left", LEFT), child("right", RIGHT)],
        },
        unique_id="pair_estimates",
        entry_id="pair_estimates",
        version=4,
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    children = _build_paired_children(hass, entry)
    coordinator = PairedBedCoordinator(hass, entry, children)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    _async_ensure_paired_device_registry(hass, entry, coordinator)
    await async_register_services(hass)
    manager = await pe.async_setup_position_estimates(
        hass, entry.entry_id, [(c.address, side) for side, c in coordinator.children.items()]
    )
    for bed in manager.beds.values():
        bed.configure({"back": (20.0, 10.0)})
    parent = _device_for_entry_and_identifier(
        dr.async_get(hass), entry.entry_id, (DOMAIN, "pair_estimates")
    )
    assert parent is not None
    return entry, coordinator, manager, parent


async def test_paired_sides_save_and_block_independently(hass: HomeAssistant) -> None:
    """A Both save covers both sides, a side save only that side (#601)."""
    entry, coordinator, manager, parent = await paired_estimates(hass)
    left, right = LEFT, RIGHT

    async def call_pair(service: str, **data: Any) -> Any:
        return await hass.services.async_call(
            DOMAIN,
            service,
            {"device_id": parent.id, **data},
            blocking=True,
            return_response=service == "estimate_save_position",
        )

    await call_pair("estimate_set_reference", side="left")
    assert manager.beds[left].tracking(["back"])
    assert not manager.beds[right].tracking(["back"])
    with pytest.raises(ServiceValidationError):
        await call_pair("estimate_save_position", name="Reading")

    await call_pair("estimate_save_position", side="left", name="Snore")
    await call_pair("estimate_set_reference", side="right")
    await call_pair("estimate_save_position", name="Reading", create_button=False)
    assert {p.name: set(p.targets) for p in manager.positions} == {
        "Snore": {"left"},
        "Reading": {"left", "right"},
    }

    # A side selection cannot move or change a position that covers both sides.
    with pytest.raises(ServiceValidationError) as err:
        await call_pair("estimate_delete_position", side="left", position="Reading")
    assert err.value.translation_key == "saved_position_other_side"

    # Matching moves the selected side to the other one, so it needs one side.
    with pytest.raises(ServiceValidationError) as err:
        await call_pair("estimate_match_side")
    assert err.value.translation_key == "match_side_needs_one_side"
    with patch(
        "custom_components.adjustable_bed.position_estimate_services.async_match_side"
    ) as match:
        await call_pair("estimate_match_side", side="left")
    match.assert_awaited_once_with(hass, manager, manager.beds[left], manager.beds[right])

    # A STOP the pair recorded for a side ends that side's request, even one
    # its own scheduler never saw because the side had no link.
    right_epoch = pe._stop_epoch(coordinator, manager.beds[right])
    left_epoch = pe._stop_epoch(coordinator, manager.beds[left])
    coordinator._admission.note_stop("left", ())
    assert pe._stop_epoch(coordinator, manager.beds[left]) != left_epoch
    assert pe._stop_epoch(coordinator, manager.beds[right]) == right_epoch

    # With one side no longer estimated, the whole bed still manages its positions.
    manager.beds[right].configure({})
    await call_pair("estimate_rename_position", position="Reading", name="Read")
    manager.beds[right].configure({"back": (20.0, 10.0)})
    manager.beds[right].set_reference()

    # A recall never silently skips a saved side that is no longer estimated.
    manager.beds[right].configure({})
    with pytest.raises(ServiceValidationError) as err:
        await call_pair("estimate_recall_position", position="Read")
    assert err.value.translation_key == "saved_position_unavailable"
    manager.beds[right].configure({"back": (20.0, 10.0)})
    manager.beds[right].set_reference()

    await call_pair("estimate_mark_unknown", side="right")
    assert manager.beds[left].tracking(["back"])
    with pytest.raises(ServiceValidationError):
        await call_pair("estimate_recall_position", position="Read")
    await pe.async_unload_position_estimates(hass, entry.entry_id)


async def test_pair_match_buttons_need_a_motor_both_sides_estimate(hass: HomeAssistant) -> None:
    """Each side of a pair can match the other from the pair's device (#1182)."""
    entry, _coordinator, manager, parent = await paired_estimates(hass)
    left, right = manager.beds[LEFT], manager.beds[RIGHT]

    def match_buttons() -> dict[str | None, MatchSideButton]:
        added: list[Any] = []
        async_setup_estimate_buttons(hass, entry, added.extend)
        return {b.translation_key: b for b in added if isinstance(b, MatchSideButton)}

    buttons = match_buttons()
    assert set(buttons) == {"move_left_to_match_right", "move_right_to_match_left"}
    move_left = buttons["move_left_to_match_right"]
    assert move_left.unique_id == "pair_estimates_move_left_to_match_right"
    assert move_left.device_info is not None
    assert move_left.device_info.identifiers == parent.identifiers
    assert move_left.capability_attributes == {
        "card_section": "saved_positions",
        "card_role": "match",
    }
    assert move_left.available
    assert move_left.extra_state_attributes == {"motors": ["back"]}

    # A press takes the same path as the estimate_match_side action.
    move_left.hass = hass
    with patch(
        "custom_components.adjustable_bed.position_estimate_entities.async_match_side"
    ) as match:
        await move_left.async_press()
    match.assert_awaited_once_with(hass, manager, left, right)

    # A motor enabled but not measured on one side leaves nothing to match yet.
    right.configure({"back": (None, None)})
    assert not move_left.available

    # Without a motor both sides estimate, the pair gets no match buttons.
    right.configure({"legs": (10.0, 8.0)})
    assert match_buttons() == {}
    right.configure({})
    assert match_buttons() == {}
    await pe.async_unload_position_estimates(hass, entry.entry_id)


async def test_timed_move_times_only_the_hold(
    hass: HomeAssistant, octo_bed: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    monkeypatch.setattr(pe, "_clock", lambda: clock[0])

    async def hold(_self: OctoController, control: str, duration_ms: int) -> None:
        assert (control, duration_ms) == ("back_up", 2000)
        clock[0] += 2.0

    async def delay(seconds: float) -> None:
        clock[0] += seconds

    await call(hass, "estimate_set_reference", motors=["back"])
    with (
        patch.object(OctoController, "hold_control", hold),
        patch("custom_components.adjustable_bed.services.asyncio.sleep", delay),
    ):
        await call(hass, "timed_move", motor="back", direction="up", duration_ms=2000)
    assert hass.states.get(entity_id(hass, "number", "back_position_estimated")).state == "10"


async def test_configured_max_angle_reaches_the_card(
    hass: HomeAssistant, octo_bed: MockConfigEntry
) -> None:
    """Only an axis with a configured maximum angle gets the dashed graphic."""
    from custom_components.adjustable_bed.const import CONF_BACK_MAX_ANGLE

    back = entity_id(hass, "number", "back_position_estimated")
    assert "max_angle" not in hass.states.get(back).attributes
    hass.config_entries.async_update_entry(octo_bed, options={CONF_BACK_MAX_ANGLE: 60.0})
    await hass.async_block_till_done()
    assert hass.states.get(back).attributes["max_angle"] == 60.0
    legs = hass.states.get(entity_id(hass, "number", "legs_position_estimated"))
    assert "max_angle" not in legs.attributes
