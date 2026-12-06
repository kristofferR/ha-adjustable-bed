"""DOT receivers (RF1058, RF34 and RF6707 handsets) on the FurniMove app profile."""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.furnimove.controller import (
    DOT_WRITE,
    FurniMoveController,
)
from custom_components.adjustable_bed.beds.furnimove.profiles import DOT_HANDSETS
from custom_components.adjustable_bed.beds.okin_uuid.controller import OkinUuidController
from custom_components.adjustable_bed.const import (
    BED_TYPE_FURNIMOVE,
    BED_TYPE_OKIN_UUID,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_FURNIMOVE_REMOTE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_PROFILE_ID,
    CONF_PROTOCOL_VARIANT,
    CONF_SIDE,
    DOMAIN,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
    OKIMAT_SERVICE_UUID,
    OKIMAT_WRITE_CHAR_UUID,
    PAIR_MODE_SEPARATE_ADDRESS,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import refine_dot_receiver_from_gatt
from custom_components.adjustable_bed.pairing import effective_child_data
from tests.test_furnimove import char, fast_controller, written


@dataclass
class _FakeCharacteristic:
    uuid: str
    properties: list[str]


class _FakeService:
    def __init__(self, uuid: str, characteristics: list[_FakeCharacteristic]) -> None:
        self.uuid = uuid
        self.characteristics = characteristics

    def get_characteristic(self, uuid: str) -> _FakeCharacteristic | None:
        return next((c for c in self.characteristics if c.uuid.lower() == uuid.lower()), None)


def _nordic_uart_services() -> list[_FakeService]:
    return [
        _FakeService(
            NORDIC_UART_SERVICE_UUID,
            [_FakeCharacteristic(NORDIC_UART_WRITE_CHAR_UUID, ["write", "write-without-response"])],
        )
    ]


def _okimat_services() -> list[_FakeService]:
    return [
        _FakeService(OKIMAT_SERVICE_UUID, [_FakeCharacteristic(OKIMAT_WRITE_CHAR_UUID, ["write"])]),
        *_nordic_uart_services(),
    ]


def _okin_uuid_entry(hass: HomeAssistant, variant: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_NAME: "Bed",
            CONF_BED_TYPE: BED_TYPE_OKIN_UUID,
            CONF_PROTOCOL_VARIANT: variant,
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
        },
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)
    return entry


# A DOT remote code runs its own handset; anything else ran 97450 on Okin DOT.
_HANDSET_OF_CODE = [("97544", "97544"), ("90167", "90167"), ("82417", "97450"), ("auto", "97450")]


@pytest.mark.parametrize(("variant", "handset"), _HANDSET_OF_CODE)
async def test_an_okin_uuid_entry_on_a_dot_box_runs_the_furnimove_handset(
    hass: HomeAssistant, mock_bleak_client: MagicMock, variant: str, handset: str
):
    coordinator = AdjustableBedCoordinator(hass, _okin_uuid_entry(hass, variant))
    mock_bleak_client.services = _nordic_uart_services()

    controller = await create_controller(
        coordinator, BED_TYPE_OKIN_UUID, variant, mock_bleak_client
    )

    assert type(controller) is FurniMoveController
    assert controller.profile.handset_id == handset


async def test_an_okin_uuid_entry_on_an_okimat_box_keeps_its_controller(
    hass: HomeAssistant, mock_bleak_client: MagicMock
):
    """A box with the Okin 62741525 characteristic is not a DOT receiver."""
    coordinator = AdjustableBedCoordinator(hass, _okin_uuid_entry(hass, "82417"))
    mock_bleak_client.services = _okimat_services()

    controller = await create_controller(
        coordinator, BED_TYPE_OKIN_UUID, "82417", mock_bleak_client
    )

    assert type(controller) is OkinUuidController


@pytest.mark.parametrize(
    ("bed_type", "services", "expected"),
    [
        (BED_TYPE_OKIN_UUID, _nordic_uart_services(), BED_TYPE_FURNIMOVE),
        (BED_TYPE_OKIN_UUID, _okimat_services(), BED_TYPE_OKIN_UUID),
        # No GATT snapshot means no correction.
        (BED_TYPE_OKIN_UUID, [], BED_TYPE_OKIN_UUID),
        ("richmat", _nordic_uart_services(), "richmat"),
    ],
)
def test_only_an_okin_uuid_entry_on_a_dot_box_moves_to_furnimove(bed_type, services, expected):
    assert refine_dot_receiver_from_gatt(bed_type, services) == expected


@pytest.mark.parametrize(("variant", "handset"), _HANDSET_OF_CODE)
async def test_the_correction_saves_the_handset_the_box_runs(
    hass: HomeAssistant, variant: str, handset: str
):
    entry = _okin_uuid_entry(hass, variant)
    coordinator = AdjustableBedCoordinator(hass, entry)

    assert coordinator._apply_runtime_bed_type_correction(BED_TYPE_FURNIMOVE)

    # The first setup's entities follow the handset before any reload.
    assert (coordinator.motor_count, coordinator.has_massage) == (2, handset == "90167")
    assert entry.data[CONF_BED_TYPE] == BED_TYPE_FURNIMOVE
    assert entry.data[CONF_FURNIMOVE_REMOTE] == handset
    assert entry.data[CONF_PROTOCOL_VARIANT] == "auto"
    assert entry.data[CONF_PROFILE_ID] == "furnimove"
    assert (entry.data[CONF_MOTOR_COUNT], entry.data[CONF_HAS_MASSAGE]) == (
        2,
        handset == "90167",
    )
    # The FurniMove profile reads no position.
    assert entry.data.get(CONF_DISABLE_ANGLE_SENSING, True) is True


async def test_a_paired_side_saves_its_handset_and_drops_its_remote_code(hass: HomeAssistant):
    """A side saves only changed keys, so the old code must not survive the correction."""
    from custom_components.adjustable_bed import _build_paired_children

    left, right = "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Pair",
        data={
            CONF_PAIR_ID: "pair_dot",
            CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
            CONF_PAIR_CHILDREN: [
                {
                    CONF_SIDE: "left",
                    CONF_ADDRESS: left,
                    CONF_BED_TYPE: BED_TYPE_OKIN_UUID,
                    CONF_PROTOCOL_VARIANT: "82417",
                },
                {
                    CONF_SIDE: "right",
                    CONF_ADDRESS: right,
                    CONF_BED_TYPE: BED_TYPE_OKIN_UUID,
                    CONF_PROTOCOL_VARIANT: "82417",
                },
            ],
        },
        unique_id="pair_dot",
    )
    entry.add_to_hass(hass)

    assert _build_paired_children(hass, entry)["left"]._apply_runtime_bed_type_correction(
        BED_TYPE_FURNIMOVE
    )

    saved = effective_child_data(entry.data, "left")
    assert (saved[CONF_BED_TYPE], saved[CONF_FURNIMOVE_REMOTE]) == (BED_TYPE_FURNIMOVE, "97450")
    assert saved[CONF_PROTOCOL_VARIANT] == "auto"
    other = effective_child_data(entry.data, "right")
    assert (other[CONF_BED_TYPE], other[CONF_PROTOCOL_VARIANT]) == (BED_TYPE_OKIN_UUID, "82417")


# The covers each handset drives, under the keys the Okin DOT route used.
_AXES = {
    "90167": ("head", "feet"),
    "91983": ("head", "feet"),
    "93558": ("head", "feet"),
    "97450": ("back", "legs"),
    "97544": ("back", "legs"),
    "98035": ("head", "back"),
}


@pytest.mark.parametrize("handset", sorted(DOT_HANDSETS))
async def test_each_dot_handset_keeps_its_motors_and_light_toggle(handset: str):
    controller = await fast_controller(handset, characteristics=[char(DOT_WRITE)])

    assert {spec.key for spec in controller.motor_control_specs} == set(_AXES[handset])
    # The light shows the receiver's state; the handset's toggle stays beside it.
    assert controller.supports_light_state_feedback
    assert controller.exposes_light_toggle_with_feedback
    first = _AXES[handset][0]
    await (controller.move_head_up() if first == "head" else controller.move_back_up())
    # DOT frames: 05 02, the key word big-endian, then 00. The first motor is 0x1.
    assert written(controller)[0] == "05020000000100"


async def test_handset_90167_quiet_sleep_is_its_own_button():
    """The Okin DOT anti-snore button sent this key; FurniMove names it QuietSleep."""
    controller = await fast_controller("90167", characteristics=[char(DOT_WRITE)])

    assert not controller.supports_preset_anti_snore
    button = next(
        spec for spec in controller.controller_button_specs if spec.key == "furnimove_action_17"
    )
    await button.press_fn(controller)
    assert written(controller)[0] == "05020000400000"


@pytest.mark.parametrize(
    ("left", "right", "combined"),
    [
        # 90167 names the 0x4000 preset QuietSleep, the others Snore.
        ("90167", "91983", True),
        ("93558", "90167", True),
        ("91983", "93558", True),
        # Two QuietSleep sides combine their QuietSleep button instead.
        ("90167", "90167", False),
    ],
)
async def test_a_pair_keeps_its_anti_snore_button_across_rf1058_handsets(
    hass: HomeAssistant, left: str, right: str, combined: bool
):
    """Okin DOT gave every RF1058 pair one Anti-snore button for the 0x4000 preset."""
    from custom_components.adjustable_bed.button import _combined_button_entities_for
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
    from tests.test_controller_custom_entities import runtime_for

    controllers = {
        side: await fast_controller(handset, characteristics=[char(DOT_WRITE)])
        for side, handset in (("left", left), ("right", right))
    }
    children = {side: runtime_for(hass, ctrl, side) for side, ctrl in controllers.items()}
    parent = MagicMock(spec=PairedBedCoordinator)
    parent.children = children
    parent.entity_unique_id.side_effect = lambda key: f"pair_{key}"
    buttons = {
        entity.unique_id: entity
        for entity in _combined_button_entities_for(parent, list(children.values()))
    }

    assert ("pair_preset_anti_snore_both" in buttons) is combined
    if combined:
        # Each side presses its own control for the same key.
        for ctrl in controllers.values():
            await buttons["pair_preset_anti_snore_both"].entity_description.press_fn(ctrl)
            assert written(ctrl)[0] == "05020000400000"


async def test_a_remembered_okin_dot_setup_switches_back_as_furnimove(hass: HomeAssistant):
    """Reconfigure's previous setup, saved before the fold, must not restore okin_dot."""
    from custom_components.adjustable_bed.previous_setup import (
        async_previous_setup,
        async_remember_previous_setup,
    )

    entry = _okin_uuid_entry(hass, "82417")
    remembered = {**entry.data, CONF_BED_TYPE: "okin_dot", CONF_PROTOCOL_VARIANT: "98035"}
    await async_remember_previous_setup(hass, entry.entry_id, remembered, {})

    previous = await async_previous_setup(hass, entry)

    assert previous is not None
    assert (previous["data"][CONF_BED_TYPE], previous["data"][CONF_FURNIMOVE_REMOTE]) == (
        BED_TYPE_FURNIMOVE,
        "98035",
    )
    assert CONF_PROTOCOL_VARIANT not in previous["data"]
