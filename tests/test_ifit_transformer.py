"""iFit Transformer's own controls on the shared iFlex session."""

from unittest.mock import Mock

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.components import bluetooth
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _build_paired_children, const
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    PairedBedCombinedButton,
    _button_entities_for,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.codec.okin_5a import command, request
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.ifit_transformer import IFIT_TRANSFORMER
from custom_components.adjustable_bed.profiles.rize_contempo_iii import TEARDOWN
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.entity_sends import entity_sends, scenario
from tests.hold_lease_wire import leased_hold
from tests.ifit_transformer_vectors import VECTORS
from tests.test_rize_contempo_iii import (
    ADDRESS,
    RIGHT,
    TRANSFORMER,
    packet,
    receiver,
    scanner_view,
    selection,
    written,
)

FRAMES = {action: bytes.fromhex(literal) for _, action, literal in VECTORS}
HOLDS = {
    *(f"{axis}_{way}" for axis in ("head", "feet", "legs") for way in ("up", "down")),
    *(f"massage_{zone}_{way}_held" for zone in ("head", "foot") for way in ("up", "down")),
}


@pytest.mark.parametrize(("vector", "action", "literal"), VECTORS, ids=[row[0] for row in VECTORS])
def test_frozen_literals(vector, action, literal):
    expected = bytes.fromhex(literal)
    encoded = request(expected[1]) if len(expected) == 4 else command(expected[5], expected[4])
    assert encoded == expected, vector
    if action == "activate":
        assert IFIT_TRANSFORMER.wake == (expected,)
    elif action == "teardown":
        assert expected == TEARDOWN
    else:
        assert IFIT_TRANSFORMER.frame(action) == expected
    assert len(VECTORS) == 40 == len(IFIT_TRANSFORMER.frames) + 2


def test_shared_name_offers_the_app_without_choosing_it():
    result = detect_bed_type_detailed(packet())
    assert result.bed_type == const.BED_TYPE_OKIN_NORDIC and result.confidence == 0.5
    assert TRANSFORMER in result.ambiguous_types
    assert TRANSFORMER not in (detect_bed_type_detailed(packet(name=b"iflex")).ambiguous_types or ())


async def test_every_frame_has_an_entity():
    drive = await entity_sends(scenario(TRANSFORMER))
    sent = {(send.source, send.payload) for send in drive.sends}
    # Closing the link sends the last frame; the wire snapshot covers it.
    assert {payload for _, payload in sent} == set(FRAMES.values()) - {FRAMES["teardown"]}
    for source, action in (
        ("cover:legs:open", "legs_up"),
        ("cover:legs:close", "legs_down"),
        ("cover:legs:stop", "stop"),
        ("button:toggle_light:press", "light_toggle"),
        ("light:under_bed_lights:on", "light_on"),
        ("light:under_bed_lights:off", "light_off"),
        ("button:ifit_transformer_inverse:press", "inverse"),
        ("button:ifit_transformer_stretch:press", "stretch"),
        ("button:massage_foot_up:press", "massage_foot_up"),
        ("button:ifit_transformer_massage_foot_up_held:press", "massage_foot_up_held"),
    ):
        assert (source, FRAMES[action]) in sent, source


@pytest.mark.parametrize("control", sorted(HOLDS))
async def test_letting_go_ends_the_repeats_without_a_frame(control):
    wire = await leased_hold(
        TRANSFORMER, lambda c: c.hold_control(control, 350), end_after_s=0.65, end="expire",
    )
    assert [write.at_ms for write in wire.held] == [0, 200, 400, 600]
    assert {write.data for write in wire.held} == {FRAMES[control]}
    assert not wire.after


@pytest.fixture
def wired(monkeypatch, mock_coordinator_connected, mock_establish_connection):
    clients = {
        address: receiver(address, properties=("write",)) for address in (ADDRESS, RIGHT)
    }
    scanner = scanner_view(*(packet(address) for address in clients))
    monkeypatch.setattr(
        bluetooth, "async_last_service_info", lambda _hass, address, **_kw: packet(address)
    )
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda *_a: scanner)
    monkeypatch.setattr(
        bluetooth, "async_ble_device_from_address",
        lambda _hass, address, **_kw: BLEDevice(address, "iFlex", {}),
    )
    for client in clients.values():
        client._connected_scanner = scanner
    mock_establish_connection.side_effect = lambda _cls, device, *_a, **_kw: clients[device.address]
    return clients


async def test_light_state_follows_what_was_sent_and_saves_ask_first(hass, monkeypatch, wired):
    client = wired[ADDRESS]
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=TRANSFORMER))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert await coordinator.async_connect()
        assert set(coordinator.controller.held_control_options) == HOLDS
        buttons = {button.unique_id: button for button in _button_entities_for(hass, coordinator)}
        (light,) = _light_entities_for(hass, coordinator)
        toggle = buttons[coordinator.entity_unique_id("toggle_light")]
        for entity in (light, toggle):
            entity.hass = hass
            monkeypatch.setattr(entity, "async_write_ha_state", Mock())
        assert light.assumed_state
        state = coordinator.controller_state
        await toggle.async_press()
        assert state.get(UNDER_BED_LIGHTS_ON) is None  # Unknown stays unknown.
        await light.async_turn_on()
        assert state[UNDER_BED_LIGHTS_ON] is True
        await toggle.async_press()
        assert state[UNDER_BED_LIGHTS_ON] is False
        sent = ["activate", "light_toggle", "light_on", "light_toggle"]
        specs = {spec.key: spec for spec in coordinator.controller.controller_button_specs}
        for action in ("save_zero_g", "save_incline", "save_lounge"):
            save = ControllerActionButton(coordinator, specs[f"{TRANSFORMER}_{action}"])
            with pytest.raises(ServiceValidationError):
                await save.async_press()
            await save.async_press_confirmed(True)
            sent.append(action)
        assert written(client) == [FRAMES[action] for action in sent]
        await light.async_turn_on()
        client.is_connected = False
        coordinator._on_disconnect(client)
        assert state.get(UNDER_BED_LIGHTS_ON) is None
    finally:
        await coordinator.async_shutdown()


async def test_stop_is_sent_after_every_limit_command(hass, wired):
    client = wired[ADDRESS]
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=TRANSFORMER))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    limits = [action for action in FRAMES if action.endswith("_max")]
    try:
        assert await coordinator.async_connect()
        buttons = {button.unique_id: button for button in _button_entities_for(hass, coordinator)}
        for action in limits:
            await buttons[coordinator.entity_unique_id(f"{TRANSFORMER}_{action}")].async_press()
            await buttons[coordinator.entity_unique_id("stop")].async_press()
        # The section may still travel, so Stop taps a motor key before the app's STOP.
        expected = [step for action in limits for step in (action, "head_up", "stop")]
        assert len(limits) == 6
        assert written(client) == [FRAMES[action] for action in ("activate", *expected)]
    finally:
        await coordinator.async_shutdown()


async def test_connecting_both_beds_moves_neither(hass, wired):
    data = build_pair_entry_data(
        selection(bed_type=TRANSFORMER), selection(RIGHT, bed_type=TRANSFORMER), name="Pair",
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    pair = PairedBedCoordinator(hass, entry, children)
    for child in children.values():
        child._max_retries = 1
        await child.async_prime_offline_controller()
    try:
        for child in children.values():
            assert await child.async_connect()
        # The app sends Massage stop and Flat here, which would move a bed unasked.
        assert [written(client) for client in wired.values()] == [[FRAMES["activate"]]] * 2
        buttons = {
            button.entity_description.key: button
            for button in _combined_button_entities_for(pair, list(children.values()))
            if isinstance(button, PairedBedCombinedButton)
        }
        for action in ("light_on", "light_off"):
            await buttons[f"{TRANSFORMER}_{action}"].async_press()
        await buttons["massage_all_off"].async_press()
        assert f"{TRANSFORMER}_massage_off" not in buttons
        expected = [FRAMES[a] for a in ("activate", "light_on", "light_off", "massage_off")]
        assert [written(client) for client in wired.values()] == [expected] * 2
    finally:
        await pair.async_shutdown()
