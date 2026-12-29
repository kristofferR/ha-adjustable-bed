"""Q-Plus Adjustable Remote position feedback (#239): pulse tables, sliders and targets."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.keeson.layout_app import FFE4, FFE9
from custom_components.adjustable_bed.beds.qplus_app import (
    FOOT_PULSE_TABLE,
    HEAD_PULSE_TABLE,
    QPlusAppController,
    pulse_to_angle,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_QPLUS_APP,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_MOTOR_PULSE_COUNT,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_READ_POSITIONS,
    DOMAIN,
    QPLUS_FOOT_MAX_ANGLE,
    QPLUS_HEAD_MAX_ANGLE,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.services import SERVICE_SET_POSITION
from tests.error_helpers import raises_key
from tests.form_helpers import answer_app, form_fields
from tests.test_keeson_layout_app import coordinator

ADDRESS = "AA:BB:CC:DD:EE:FF"


def test_pulse_tables_end_at_the_travel_limits():
    assert len(HEAD_PULSE_TABLE) == 61 == QPLUS_HEAD_MAX_ANGLE + 1
    assert len(FOOT_PULSE_TABLE) == 33 == QPLUS_FOOT_MAX_ANGLE + 1


@pytest.mark.parametrize(
    ("pulse", "table", "angle"),
    [
        (0, HEAD_PULSE_TABLE, 0),
        (327, HEAD_PULSE_TABLE, 1),
        (163, HEAD_PULSE_TABLE, 0),
        (164, HEAD_PULSE_TABLE, 1),
        (452, HEAD_PULSE_TABLE, 1),
        (453, HEAD_PULSE_TABLE, 2),
        (20413, HEAD_PULSE_TABLE, 60),
        (25000, HEAD_PULSE_TABLE, 60),
        (0, FOOT_PULSE_TABLE, 0),
        (10000, FOOT_PULSE_TABLE, 32),
        # 32768 and above are inverted: 65535 - 65208 is 327.
        (65535, HEAD_PULSE_TABLE, 0),
        (65208, HEAD_PULSE_TABLE, 1),
        (65083, HEAD_PULSE_TABLE, 1),
    ],
)
def test_pulse_to_angle(pulse, table, angle):
    assert pulse_to_angle(pulse, table) == angle


def _frame(head: int, foot: int, length: int = 16) -> bytes:
    """A status frame with the head and foot pulse counts at bytes 3-4 and 5-6."""
    data = bytearray(length)
    data[0] = 0xED
    data[3:5] = head.to_bytes(2, "little")
    data[5:7] = foot.to_bytes(2, "little")
    return bytes(data)


def _positions(controller: QPlusAppController, data: bytes) -> dict[str, float]:
    callback = MagicMock()
    controller._notify_callback = callback
    controller._parse_notification(data)
    return {call.args[0]: call.args[1] for call in callback.call_args_list}


@pytest.mark.parametrize("layout", ["H", "M1", "M2", "M3"])
def test_p1_layouts_report_head_and_foot_as_back_and_legs(layout):
    controller = QPlusAppController(coordinator(), layout=layout)

    assert _positions(controller, _frame(327, 570)) == {"back": 1.0, "legs": 1.0}
    assert _positions(controller, _frame(0, 0)) == {"back": 0.0, "legs": 0.0}
    assert _positions(controller, _frame(20413, 8718)) == {"back": 60.0, "legs": 32.0}
    assert _positions(controller, _frame(65208, 0)) == {"back": 1.0, "legs": 0.0}
    assert _positions(controller, bytes([0xED, 0x00, 0x00])) == {}


def test_the_timer_frame_is_not_read_as_a_position():
    """A5 0B 0D carries the massage timer's seconds where the pulse count sits."""
    coord = coordinator()
    controller = QPlusAppController(coord, layout="H")
    data = bytearray(16)
    data[:5] = bytes.fromhex("a50b0d0259")  # 601 seconds: the 20 minute timer

    assert _positions(controller, bytes(data)) == {}
    assert coord.controller_state["app_timer_status"] == 20


@pytest.mark.parametrize("length", [7, 15, 17, 18, 20, 23, 32])
def test_fragments_and_other_status_packets_cannot_move_the_sliders(length):
    coord = coordinator()
    controller = QPlusAppController(coord, layout="M1")
    data = bytearray(_frame(327, 570, length))
    if length in (20, 23):
        data[14 if length == 20 else 15] = 3
    assert _positions(controller, bytes(data)) == {}
    if length in (20, 23):
        assert coord.controller_state["app_timer_status"] == 30


@pytest.mark.parametrize("side", ["side_a", "side_b", "both"])
@pytest.mark.parametrize(
    ("length", "flags", "accepted"),
    [(16, 0x20, False), (16, 3, True), (19, 0, True), (19, 1, True), (19, 2, False), (19, 3, False)],
)
def test_only_admitted_p1_status_can_update_angles(side, length, flags, accepted):
    coord = coordinator()
    controller = QPlusAppController(coord, layout="M3", side=side)
    data = bytearray(_frame(327, 570, length))
    data[13 if length == 16 else 16] = flags
    data[7] = 1  # Suppresses the massage LED update only.
    data[14 if length == 16 else 15] = 2
    expected = {"back": 1.0, "legs": 1.0} if accepted else {}
    assert _positions(controller, bytes(data)) == expected
    assert coord.controller_state == {}


def test_mx_reports_no_position():
    """MX is the app's P2 remote; its status frames were never read for positions."""
    controller = QPlusAppController(coordinator(), layout="MX")

    assert not controller.supports_position_feedback
    assert controller.position_number_specs == ()
    assert _positions(controller, _frame(327, 570, length=20)) == {}


class _Gatt:
    def __init__(self, **fields) -> None:
        self.__dict__.update(fields)


async def _loaded(
    hass: HomeAssistant, client: MagicMock, layout: str, *,
    side: str = "both", enable_reset: bool = False,
) -> MockConfigEntry:
    write = _Gatt(uuid=FFE9, properties=("write",), handle=1, descriptors=[])
    notify = _Gatt(uuid=FFE4, properties=("notify",), handle=2, descriptors=[])
    client.services = [_Gatt(uuid="ffe5", characteristics=[write, notify])]
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Q-Plus Test Bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Q-Plus Test Bed",
            CONF_BED_TYPE: BED_TYPE_QPLUS_APP,
            CONF_PRODUCT_TYPE: layout,
            CONF_PROTOCOL_VARIANT: side,
        },
        options={CONF_MOTOR_PULSE_COUNT: 1} if enable_reset else {},
        unique_id=ADDRESS,
        # A new setup; an older entry keeps the angle-sensing choice it ran with.
        version=5,
        minor_version=9,
    )
    entry.add_to_hass(hass)
    if enable_reset:
        er.async_get(hass).async_get_or_create(
            "button", DOMAIN, f"{ADDRESS}_reset", config_entry=entry, disabled_by=None,
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.mark.parametrize("layout", ["H", "M1", "M2", "M3", "MX"])
async def test_registered_layout_renames_sends_ordered_alarms_and_dismisses_wake(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations, monkeypatch, layout,
):
    monkeypatch.setattr(QPlusAppController, "_wait", AsyncMock(return_value=False))
    entry = await _loaded(hass, mock_bleak_client, layout)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert await runtime.async_connect()
    channel, notify = mock_bleak_client.start_notify.await_args.args
    notify(channel, bytearray.fromhex("a50b0d02590000000000000000200000"))
    registry = er.async_get(hass)
    timer = registry.async_get_entity_id("sensor", DOMAIN, f"{ADDRESS}_app_timer_status")
    assert timer is not None
    assert (state := hass.states.get(timer)) is not None and state.state == "20"
    if layout != "MX":
        notify(channel, bytearray(_frame(452, 285)))
        for key, degrees in (("back", 1.0), ("legs", 0.0)):
            slider = registry.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_{key}_position")
            assert slider is not None
            assert (state := hass.states.get(slider)) is not None and float(state.state) == degrees
    mock_bleak_client.write_gatt_char.reset_mock()

    await hass.services.async_call(
        DOMAIN, "rename", {"device_id": device.id, "name": " BED-A "}, blocking=True,
    )
    for slot, when, day in ((1, "09:05:00", "sunday"), (2, "07:15:00", "monday")):
        await hass.services.async_call(
            DOMAIN, "set_alarm",
            {"device_id": device.id, "slot": slot, "time": when, "weekdays": [day], "enabled": True},
            blocking=True,
        )
    dismiss = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{ADDRESS}_dismiss_alarm")
    assert dismiss is not None
    await hass.services.async_call("button", "press", {"entity_id": dismiss}, blocking=True)
    assert [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        "ef024245442d4100000000000000000000d5",
        "ed800309058100000000000000000000",
        "ed8003070f8200090581000000000068",
        *(["e180049a"] * 4),
    ]
    if layout == "MX":
        for key, frame in (
            ("massage_head", "040200000800"),
            ("massage_foot", "040200000400"),
            ("massage_timer", "040200000200"),
        ):
            button = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_{key}")
            assert button is not None
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
            packets = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
            assert packets == [frame, *(["00b0"] * 5)]


async def test_registered_reset_refuses_unconfirmed_press_and_generic_hold(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations, monkeypatch,
):
    monkeypatch.setattr(QPlusAppController, "_wait", AsyncMock(return_value=False))
    entry = await _loaded(hass, mock_bleak_client, "M2", side="side_b", enable_reset=True)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    reset = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{ADDRESS}_reset")
    assert reset is not None
    state = hass.states.get(reset)
    assert state is not None and state.attributes["requires_confirmation"] is True
    assert "held_control" not in state.attributes
    mock_bleak_client.write_gatt_char.reset_mock()
    with raises_key("button_confirmation_required", ServiceValidationError):
        await hass.services.async_call("button", "press", {"entity_id": reset}, blocking=True)
    with raises_key("button_confirmation_required", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "hold_control", {"device_id": device.id, "control": "reset", "duration": 1},
            blocking=True,
        )
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": reset, "confirmed": True}, blocking=True,
    )
    frames = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
    assert frames[-2:] == ["e6fe160010000802eb", "e6fe16000000000203"]


async def test_sliders_are_the_reported_back_and_legs_axes(
    hass: HomeAssistant, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations
):
    """A new setup reads positions, and gets the two axes the notifications report."""
    entry = await _loaded(hass, mock_bleak_client, "H")

    registry = er.async_get(hass)
    for key, max_angle in (("back", 60), ("legs", 32)):
        entity_id = registry.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_{key}_position")
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.attributes["max"] == max_angle
        assert state.attributes["unit_of_measurement"] == "°"
    for key in ("head", "feet"):
        assert registry.async_get_entity_id("number", DOMAIN, f"{ADDRESS}_{key}_position") is None
    # Validation and slider limits agree, connected or not.
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert (coordinator.get_max_angle("back"), coordinator.get_max_angle("legs")) == (60, 32)


@pytest.mark.parametrize(
    ("layout", "motor", "position", "message"),
    [
        ("H", "head", 10, "invalid_motor_for_bed_type"),
        ("H", "back", 61, "invalid_position_range"),
        ("H", "legs", 33, "invalid_position_range"),
        ("MX", "back", 10, "position_feedback_not_supported"),
    ],
)
async def test_set_position_rejects_axes_and_angles_it_cannot_report(
    hass: HomeAssistant,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    layout: str,
    motor: str,
    position: int,
    message: str,
):
    """Targets beyond the pulse tables would only stall the seek; MX reports nothing."""
    entry = await _loaded(hass, mock_bleak_client, layout)
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    with raises_key(message, ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {"device_id": [device.id], "motor": motor, "position": position},
            blocking=True,
        )


def test_the_mx_remote_is_saved_with_position_reading_off():
    """MX reports no position, so a new setup does not try to read one."""
    from custom_components.adjustable_bed.const import (
        CONF_DISABLE_ANGLE_SENSING,
        CONF_PRODUCT_TYPE,
    )
    from custom_components.adjustable_bed.setup_questions import setup_profile

    profile = setup_profile("qplus_app")
    assert profile is not None
    assert profile.derive is not None
    assert profile.derive({CONF_PRODUCT_TYPE: "MX"})[CONF_DISABLE_ANGLE_SENSING] is True
    assert CONF_DISABLE_ANGLE_SENSING not in profile.derive({CONF_PRODUCT_TYPE: "H"})


@pytest.mark.parametrize("layout", ["M2", "MX"])
async def test_manual_setup_offers_position_reading_only_for_p1(
    hass, enable_custom_integrations, mock_coordinator_connected, monkeypatch, layout,
):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    monkeypatch.setattr(AdjustableBedConfigFlow, "_verification_possible", lambda self: False)
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": "user"})
    result = await flow.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
    result = await answer_app(hass, result, BED_TYPE_QPLUS_APP)
    result = await flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    result = await flow.async_configure(
        result["flow_id"], {CONF_PRODUCT_TYPE: layout, CONF_PROTOCOL_VARIANT: "both"},
    )
    assert result["step_id"] == "finish_settings"
    assert (CONF_READ_POSITIONS in form_fields(result["data_schema"])) is (layout == "M2")
    result = await flow.async_configure(result["flow_id"], result["data_schema"]({CONF_NAME: "Bed"}))
    while result["type"] == "progress":
        await hass.async_block_till_done()
        result = await flow.async_configure(result["flow_id"])
    assert result["type"] == "create_entry"
    entry = result["result"]
    assert entry.data.get(CONF_DISABLE_ANGLE_SENSING, False) is (layout == "MX")

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "settings"},
    )
    assert (CONF_READ_POSITIONS in form_fields(result["data_schema"])) is (layout == "M2")


async def test_a_renamed_button_never_takes_another_entrys_row(hass):
    """A unique id held by another config entry is left alone."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import _free_unique_id
    from custom_components.adjustable_bed.const import DOMAIN

    mine = MockConfigEntry(domain=DOMAIN, data={})
    other = MockConfigEntry(domain=DOMAIN, data={})
    mine.add_to_hass(hass)
    other.add_to_hass(hass)
    registry = er.async_get(hass)
    theirs = registry.async_get_or_create("button", DOMAIN, "AA_zero_g", config_entry=other)
    own = registry.async_get_or_create("button", DOMAIN, "AA_tv", config_entry=mine)

    assert _free_unique_id(registry, mine, "button", "AA_zero_g") is False
    assert registry.async_get(theirs.entity_id) is not None
    assert _free_unique_id(registry, mine, "button", "AA_tv") is True
    assert registry.async_get(own.entity_id) is None
    assert _free_unique_id(registry, mine, "button", "AA_free") is True
