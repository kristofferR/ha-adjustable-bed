"""Tests for the Kaidi controller and protocol helpers."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.kaidi.controller import KaidiController
from custom_components.adjustable_bed.beds.kaidi.protocol import (
    KAIDI_ADV_TYPE_BROADCAST,
    KAIDI_ADV_TYPE_SINGLE,
    extract_best_kaidi_advertisement,
    extract_kaidi_advertisement,
    kaidi_advertisement_to_dict,
    parse_kaidi_manufacturer_payload,
)
from custom_components.adjustable_bed.codec import kaidi as codec
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandIntent,
    CommandKind,
    DeviceCommandScheduler,
)
from custom_components.adjustable_bed.const import (
    CONF_KAIDI_ROOM_ID,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    KAIDI_VARIANT_SEAT_2,
    KAIDI_VARIANT_SEAT_3,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
    VARIANT_AUTO,
)
from custom_components.adjustable_bed.controller_state import ControllerState, StateUpdate, sided
from custom_components.adjustable_bed.profiles.kaidi import (
    SEAT_PROFILES,
    resolve_kaidi_variant,
)
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_TIMER_MINUTES,
    massage_intensity,
    massage_state_side,
)
from tests.hold_lease_wire import virtual_clock

BROADCAST_MANUFACTURER_DATA = {
    0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
}
SINGLE_MANUFACTURER_DATA = {
    0xFFFF: bytes.fromhex("c0ff017856341281010000000000000000")
}
ISSUE247_BROADCAST_PAYLOAD = bytes.fromhex(
    "c0ff025e270000e55d547fc5ec0200882004a101000000"
)


class _KaidiCoordinator(SimpleNamespace):
    """Minimal coordinator stub for Kaidi controller tests."""

    def __init__(
        self,
        client: MagicMock,
        address: str = "AA:BB:CC:DD:EE:FF",
        has_massage: bool = True,
    ) -> None:
        super().__init__(
            client=client,
            cancel_command=asyncio.Event(),
            motor_pulse_count=1,
            motor_pulse_delay_ms=1,
            hass=MagicMock(),
            address=address,
            name="Kaidi Test Bed",
            entry=SimpleNamespace(data={}),
            has_massage=has_massage,
            record_command_trace=MagicMock(),
            controller_state=ControllerState(),
        )

    def handle_controller_state_update(self, key: str, value: object) -> None:
        self.controller_state[key] = value

    def handle_controller_state_updates(self, *updates: StateUpdate) -> None:
        self.controller_state.update((update.key, update.value) for update in updates)


async def _prepare_controller(
    mock_bleak_client: MagicMock,
    *,
    variant: str = KAIDI_VARIANT_SEAT_1,
    manufacturer_data: dict[int, bytes] | None = None,
    entry_data: dict[str, int] | None = None,
) -> KaidiController:
    """Create a Kaidi controller with a primed session."""
    coordinator = _KaidiCoordinator(mock_bleak_client)
    if entry_data:
        coordinator.entry.data.update(entry_data)

    controller = KaidiController(
        coordinator,
        device_name="Mouselet",
        manufacturer_data=manufacturer_data or BROADCAST_MANUFACTURER_DATA,
        variant=variant,
    )

    notify_callback: Callable[..., None] | None = None

    async def start_notify(_uuid: str, callback: Callable[..., None]) -> None:
        nonlocal notify_callback
        notify_callback = callback

    async def write_side_effect(_uuid: str, data: bytes, response: bool = True) -> None:
        del response
        assert notify_callback is not None
        if data == codec.join(0x12345678):
            notify_callback(MagicMock(), bytearray([0x02, 0x16, 0x00]))

    mock_bleak_client.start_notify = AsyncMock(side_effect=start_notify)
    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=write_side_effect)

    # The bed never reports its own address here, so priming waits out that
    # one-second timeout and falls back to broadcast; on virtual time it is instant.
    with virtual_clock():
        await controller._ensure_session_ready()
    mock_bleak_client.write_gatt_char = AsyncMock()
    return controller


# ---------------------------------------------------------------------------
# Protocol parsing tests
# ---------------------------------------------------------------------------


def test_parse_broadcast_advertisement_payload() -> None:
    """Broadcast advertisements should expose room ID and virtual address."""
    parsed = parse_kaidi_manufacturer_payload(
        bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
    )

    assert parsed is not None
    assert parsed.adv_type == KAIDI_ADV_TYPE_BROADCAST
    assert parsed.room_id == 0x12345678
    assert parsed.vaddr == 0x01020304
    assert parsed.sofa_type == 0x81
    assert parsed.product_id == 0x81
    assert parsed.sofa_acu_no == 0x0100


def test_parse_issue247_broadcast_payload() -> None:
    """The issue-247 payload should decode Kaidi metadata from manufacturer data."""
    parsed = parse_kaidi_manufacturer_payload(ISSUE247_BROADCAST_PAYLOAD)

    assert parsed is not None
    assert parsed.adv_type == KAIDI_ADV_TYPE_BROADCAST
    assert parsed.room_id == 0x275E
    assert parsed.vaddr == 0x00000001
    assert parsed.product_id == 136
    assert parsed.sofa_acu_no == 0x2004

    serialized = kaidi_advertisement_to_dict(parsed)
    assert serialized["seat_1_bars"] == 4
    assert serialized["seat_2_bars"] == 0
    assert serialized["seat_3_bars"] == 0
    assert serialized["is_store"] is True


def test_extract_single_advertisement_payload() -> None:
    """Single-bed advertisements should still expose the room/home ID."""
    parsed = extract_kaidi_advertisement(SINGLE_MANUFACTURER_DATA)

    assert parsed is not None
    assert parsed.adv_type == KAIDI_ADV_TYPE_SINGLE
    assert parsed.room_id == 0x12345678
    assert parsed.vaddr is None
    assert parsed.product_id == 0x81
    assert parsed.sofa_acu_no == 0x0100


def test_merge_kaidi_advertisement_snapshots() -> None:
    """Mixed advertisement snapshots should combine room ID and VADDR state."""
    parsed = extract_best_kaidi_advertisement(
        [
            SINGLE_MANUFACTURER_DATA,
            BROADCAST_MANUFACTURER_DATA,
        ]
    )

    assert parsed is not None
    assert parsed.adv_type == KAIDI_ADV_TYPE_BROADCAST
    assert parsed.room_id == 0x12345678
    assert parsed.vaddr == 0x01020304
    assert parsed.product_id == 0x81
    assert parsed.sofa_acu_no == 0x0100


def test_node_address_formats_as_mac() -> None:
    """Ping response node addresses should format to standard MAC notation."""
    assert codec.node_address(bytes.fromhex("ffeeddccbbaa")) == "AA:BB:CC:DD:EE:FF"


# ---------------------------------------------------------------------------
# Variant resolution tests
# ---------------------------------------------------------------------------


def test_resolve_kaidi_variant_manual_override() -> None:
    """Manual variant overrides must win over advertised metadata."""
    resolution = resolve_kaidi_variant(
        KAIDI_VARIANT_SEAT_2,
        product_id=129,
        sofa_acu_no=0x2004,
    )

    assert resolution.variant == KAIDI_VARIANT_SEAT_2
    assert resolution.source == "manual_override"


def test_resolve_kaidi_variant_manual_override_seat_1_2() -> None:
    """Manual seat_1_2 override should be accepted."""
    resolution = resolve_kaidi_variant(
        KAIDI_VARIANT_SEAT_1_2,
        product_id=129,
    )

    assert resolution.variant == KAIDI_VARIANT_SEAT_1_2
    assert resolution.source == "manual_override"


def test_resolve_kaidi_variant_single_product_id() -> None:
    """Single-base product IDs should resolve to seat_1."""
    for pid in (129, 131, 132, 135, 136, 137, 138, 142):
        resolution = resolve_kaidi_variant(VARIANT_AUTO, product_id=pid)
        assert resolution.variant == KAIDI_VARIANT_SEAT_1, f"product_id={pid}"
        assert resolution.source == "product_id"


def test_resolve_kaidi_variant_double_product_id() -> None:
    """Double-base product IDs should resolve to seat_1_2."""
    for pid in (130, 133, 134, 143):
        resolution = resolve_kaidi_variant(VARIANT_AUTO, product_id=pid)
        assert resolution.variant == KAIDI_VARIANT_SEAT_1_2, f"product_id={pid}"
        assert resolution.source == "product_id"


def test_resolve_kaidi_variant_issue247_uses_product_id() -> None:
    """Product 136 (Rize Remedy 4) should resolve to seat_1 via product_id."""
    resolution = resolve_kaidi_variant(
        VARIANT_AUTO,
        product_id=136,
        sofa_acu_no=0x2004,
    )

    assert resolution.variant == KAIDI_VARIANT_SEAT_1
    assert resolution.source == "product_id"


def test_resolve_kaidi_variant_sofa_acu_no_fallback() -> None:
    """When product_id is unknown, seat-bar heuristic should be used."""
    resolution = resolve_kaidi_variant(
        VARIANT_AUTO,
        product_id=999,
        sofa_acu_no=0x2004,
    )

    assert resolution.variant == KAIDI_VARIANT_SEAT_1
    assert resolution.source == "sofa_acu_no"
    assert resolution.seat_bars is not None
    assert resolution.seat_bars.populated_seats == (1,)


def test_resolve_kaidi_variant_without_metadata_falls_back_to_legacy() -> None:
    """Legacy Kaidi entries without metadata should keep the old seat-1 behavior."""
    resolution = resolve_kaidi_variant(VARIANT_AUTO)

    assert resolution.variant == KAIDI_VARIANT_SEAT_1
    assert resolution.source == "legacy_fallback"


def test_resolve_kaidi_variant_with_unknown_metadata_requires_override() -> None:
    """Unknown Kaidi metadata should refuse to guess a profile automatically."""
    resolution = resolve_kaidi_variant(
        VARIANT_AUTO,
        product_id=999,
        sofa_acu_no=0x0000,
    )

    assert resolution.variant is None
    assert resolution.source == "unresolved_metadata"


# ---------------------------------------------------------------------------
# Session management tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_uses_advertised_vaddr_without_ping(mock_bleak_client: MagicMock) -> None:
    """Broadcast advertisements should avoid the extra ping step."""
    coordinator = _KaidiCoordinator(mock_bleak_client)
    controller = KaidiController(
        coordinator,
        device_name="Mouselet",
        manufacturer_data=BROADCAST_MANUFACTURER_DATA,
    )

    notify_callback: Callable[..., None] | None = None

    async def start_notify(_uuid: str, callback: Callable[..., None]) -> None:
        nonlocal notify_callback
        notify_callback = callback

    async def write_side_effect(_uuid: str, data: bytes, response: bool = True) -> None:
        del response
        if data == codec.join(0x12345678):
            assert notify_callback is not None
            notify_callback(MagicMock(), bytearray([0x02, 0x16, 0x00]))

    mock_bleak_client.start_notify = AsyncMock(side_effect=start_notify)
    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=write_side_effect)

    await controller._ensure_session_ready()

    assert controller._room_id == 0x12345678
    assert controller._target_vaddr == 0x01020304
    assert controller._own_vaddr == codec.BROADCAST
    assert mock_bleak_client.write_gatt_char.await_count == 1


async def test_stop_during_the_handshake_does_not_wait_for_a_reply_to_nothing(
    hass, mock_coordinator_connected, mock_bleak_client: MagicMock
) -> None:
    """Stop used to queue behind a release that waited 5 s for a join it never sent."""
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    entry = MockConfigEntry(
        domain="adjustable_bed",
        data={
            "address": "AA:BB:CC:DD:EE:FF",
            "name": "Kaidi",
            "bed_type": "kaidi",
            "protocol_variant": KAIDI_VARIANT_SEAT_1,
            "kaidi_room_id": 0x12345678,
            "connection_mode": "always",
            "disable_angle_sensing": True,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    notify: list[Callable[..., None]] = []
    joining = asyncio.Event()
    mock_bleak_client.start_notify = AsyncMock(side_effect=lambda _uuid, cb: notify.append(cb))
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, KaidiController)
    controller._target_vaddr = 0x01020304
    written: list[bytes] = []

    async def write(_char, data, response=True) -> None:
        written.append(bytes(data))
        if data == codec.join(0x12345678):
            if not joining.is_set():
                joining.set()  # Stop is pressed before the first join is answered.
                await asyncio.sleep(1)
            notify[-1](MagicMock(), bytearray([0x02, 0x16, 0x00]))

    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=write)
    with virtual_clock() as clock:
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
        )
        await joining.wait()
        pressed = clock.now
        await coordinator.async_stop_command()
        assert clock.now - pressed < 2
        await move
    profile = controller._command_profile
    assert written[:2] == [codec.join(0x12345678)] * 2
    # The product is unknown, so any of the motors may be running.
    assert [frame[11] for frame in written[2:]] == [
        profile.head_stop, profile.foot_stop, profile.back_stop, profile.waist_stop,
    ]
    await coordinator.async_shutdown()


@pytest.mark.asyncio
async def test_session_pings_when_advertisement_lacks_vaddr(mock_bleak_client: MagicMock) -> None:
    """Single-bed advertisements should fall back to ping discovery."""
    coordinator = _KaidiCoordinator(mock_bleak_client)
    controller = KaidiController(
        coordinator,
        device_name="Mouselet",
        manufacturer_data=SINGLE_MANUFACTURER_DATA,
    )

    notify_callback: Callable[..., None] | None = None

    async def start_notify(_uuid: str, callback: Callable[..., None]) -> None:
        nonlocal notify_callback
        notify_callback = callback

    async def write_side_effect(_uuid: str, data: bytes, response: bool = True) -> None:
        del response
        assert notify_callback is not None
        if data == codec.join(0x12345678):
            notify_callback(MagicMock(), bytearray([0x02, 0x16, 0x00]))
        elif data == controller._build_ping_packet():
            notify_callback(
                MagicMock(),
                bytearray.fromhex("0300000000ffffeeddccbbaa04030201"),
            )

    mock_bleak_client.start_notify = AsyncMock(side_effect=start_notify)
    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=write_side_effect)

    await controller._ensure_session_ready()

    assert controller._target_vaddr == 0x01020304
    assert mock_bleak_client.write_gatt_char.await_count == 2


@pytest.mark.asyncio
async def test_session_uses_cached_room_id_when_manufacturer_data_is_missing(
    mock_bleak_client: MagicMock,
) -> None:
    """Cached Kaidi room IDs should recover sessions without fresh manufacturer data."""
    coordinator = _KaidiCoordinator(mock_bleak_client)
    coordinator.entry.data[CONF_KAIDI_ROOM_ID] = 0x12345678
    controller = KaidiController(
        coordinator,
        device_name="Mouselet",
        manufacturer_data=None,
    )

    notify_callback: Callable[..., None] | None = None

    async def start_notify(_uuid: str, callback: Callable[..., None]) -> None:
        nonlocal notify_callback
        notify_callback = callback

    async def write_side_effect(_uuid: str, data: bytes, response: bool = True) -> None:
        del response
        assert notify_callback is not None
        if data == codec.join(0x12345678):
            notify_callback(MagicMock(), bytearray([0x02, 0x16, 0x00]))
        elif data == controller._build_ping_packet():
            notify_callback(
                MagicMock(),
                bytearray.fromhex("0300000000ffffeeddccbbaa04030201"),
            )

    mock_bleak_client.start_notify = AsyncMock(side_effect=start_notify)
    mock_bleak_client.write_gatt_char = AsyncMock(side_effect=write_side_effect)

    await controller._ensure_session_ready()

    assert controller._room_id == 0x12345678
    assert controller._target_vaddr == 0x01020304


# ---------------------------------------------------------------------------
# Motor command tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "move_command", "stop_command"),
    [
        (KAIDI_VARIANT_SEAT_1, 0x01, 0x03),
        (KAIDI_VARIANT_SEAT_2, 0x0A, 0x0C),
        (KAIDI_VARIANT_SEAT_3, 0x13, 0x15),
    ],
)
async def test_move_head_up_uses_variant_specific_command_profile(
    mock_bleak_client: MagicMock,
    variant: str,
    move_command: int,
    stop_command: int,
) -> None:
    """Head movement should follow the selected Kaidi profile."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)

    await controller.move_head_up()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 2
    assert calls[0].args[1] == controller._build_control_packet(move_command)
    assert calls[1].args[1] == controller._build_control_packet(stop_command)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "move_command", "stop_command"),
    [
        (KAIDI_VARIANT_SEAT_1, 0x05, 0x06),
        (KAIDI_VARIANT_SEAT_2, 0x0E, 0x0F),
        (KAIDI_VARIANT_SEAT_3, 0x17, 0x18),
    ],
)
async def test_move_legs_down_uses_variant_specific_command_profile(
    mock_bleak_client: MagicMock,
    variant: str,
    move_command: int,
    stop_command: int,
) -> None:
    """Leg movement should follow the selected Kaidi profile."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)

    await controller.move_legs_down()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 2
    assert calls[0].args[1] == controller._build_control_packet(move_command)
    assert calls[1].args[1] == controller._build_control_packet(stop_command)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "product", "stops"),
    [
        (KAIDI_VARIANT_SEAT_1, 129, (0x03, 0x06)),
        (KAIDI_VARIANT_SEAT_2, 130, (0x0C, 0x0F)),
        (KAIDI_VARIANT_SEAT_3, 129, (0x15, 0x18, 0x8B)),
        (KAIDI_VARIANT_SEAT_1, 131, (0x03, 0x06, 0x7C)),
        (KAIDI_VARIANT_SEAT_2, 134, (0x0C, 0x0F, 0x7F, 0x88)),
        (KAIDI_VARIANT_SEAT_1, 136, (0x03, 0x06, 0x7C, 0x85)),
    ],
)
async def test_stop_all_releases_the_supported_seat_axes(
    mock_bleak_client: MagicMock, variant: str, product: int, stops: tuple[int, ...]
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=variant)
    controller._product_id = product
    controller._coordinator.cancel_command.set()
    await controller.stop_all()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in stops
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "method_name", "expected_command"),
    [
        (KAIDI_VARIANT_SEAT_1, "preset_flat", 28),
        (KAIDI_VARIANT_SEAT_2, "preset_flat", 29),
        (KAIDI_VARIANT_SEAT_2, "preset_zero_g", 0x63),
        (KAIDI_VARIANT_SEAT_2, "preset_anti_snore", 0x66),
        (KAIDI_VARIANT_SEAT_3, "preset_flat", 30),
        (KAIDI_VARIANT_SEAT_3, "preset_zero_g", 100),
        (KAIDI_VARIANT_SEAT_3, "preset_anti_snore", 103),
        (KAIDI_VARIANT_SEAT_3, "massage_toggle", 75),
        (KAIDI_VARIANT_SEAT_3, "massage_off", 76),
    ],
)
async def test_preset_commands_use_variant_specific_profile(
    mock_bleak_client: MagicMock,
    variant: str,
    method_name: str,
    expected_command: int,
) -> None:
    """Seat-profile preset buttons should emit the APK-backed opcodes."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)

    await getattr(controller, method_name)()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 1
    assert calls[0].args[1] == controller._build_control_packet(expected_command)


@pytest.mark.asyncio
async def test_book_and_leisure_presets_map_to_tv_and_lounge_capabilities(
    mock_bleak_client: MagicMock,
) -> None:
    """Kaidi book/leisure opcodes should surface through the existing TV/lounge presets."""
    controller = await _prepare_controller(
        mock_bleak_client,
        variant=KAIDI_VARIANT_SEAT_1,
    )
    controller._product_id = 135

    assert controller.supports_preset_tv is True
    assert controller.supports_preset_lounge is True

    await controller.preset_tv()
    await controller.preset_lounge()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 2
    assert calls[0].args[1] == controller._build_control_packet(0x9E)
    assert calls[1].args[1] == controller._build_control_packet(0xA1)


@pytest.mark.asyncio
async def test_strength_codes_set_massage_and_are_not_bed_positions(
    mock_bleak_client: MagicMock,
) -> None:
    """The apps name codes 77 and 79 massage strength; no app sets a position."""
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1)

    assert not controller.supports_direct_position_control
    assert controller.massage_intensity_zones == ["head", "foot"]

    await controller.set_massage_intensity("head", 37)
    await controller.set_massage_intensity("foot", 64)

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert [call.args[1] for call in calls] == [
        controller._build_control_packet(0x4D, param=37),
        controller._build_control_packet(0x4F, param=64),
    ]


@pytest.mark.asyncio
async def test_massage_timer_commands_update_local_state(
    mock_bleak_client: MagicMock,
) -> None:
    """Kaidi massage timers should send the correct opcode and update select state."""
    controller = await _prepare_controller(
        mock_bleak_client,
        variant=KAIDI_VARIANT_SEAT_1,
    )
    controller._product_id = 135

    assert controller.supports_massage_timer is True
    assert controller.massage_timer_options == [15, 30, 45]

    await controller.set_massage_timer(30)

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 1
    assert calls[0].args[1] == controller._build_control_packet(0x54)
    assert controller._coordinator.controller_state[MASSAGE_TIMER_MINUTES] == 30
    await controller.massage_off()
    assert controller._coordinator.controller_state[MASSAGE_TIMER_MINUTES] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "product", "zones", "minutes"),
    [
        (KAIDI_VARIANT_SEAT_3, 130, ["head", "foot"], [15, 30, 45]),
        (KAIDI_VARIANT_SEAT_3, 143, ["head"], [10, 20, 30]),
        # Released with every control on every product.
        (KAIDI_VARIANT_SEAT_1_2, 143, ["head", "foot"], [15, 30, 45]),
    ],
)
async def test_seat_3_massage_follows_the_product(
    mock_bleak_client: MagicMock, variant: str, product: int, zones: list[str], minutes: list[int]
) -> None:
    """ISleep has no foot massage on 143 and writes 10/20/30 on the same timer keys."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)
    controller._product_id = product
    assert controller.massage_intensity_zones == zones
    assert controller.massage_timer_options == minutes
    if variant != KAIDI_VARIANT_SEAT_3:
        return
    for choice in minutes:
        await controller.set_massage_timer(choice)
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in (89, 90, 91)
    ]
    if "foot" not in zones:
        with pytest.raises(ServiceValidationError):
            await controller.set_massage_intensity("foot", 50)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "codes"),
    [
        (KAIDI_VARIANT_SEAT_1, (119,)),
        (KAIDI_VARIANT_SEAT_2, (120,)),
        (KAIDI_VARIANT_SEAT_3, (121,)),
        (KAIDI_VARIANT_SEAT_1_2, (119, 120)),
    ],
)
async def test_turning_the_timer_off_leaves_the_massage_running(
    mock_bleak_client: MagicMock, variant: str, codes: tuple[int, ...]
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=variant)
    state = controller._coordinator.controller_state
    await controller.massage_toggle()
    await controller.set_massage_intensity("head", 40)
    await controller.set_massage_timer(15)
    mock_bleak_client.write_gatt_char.reset_mock()

    await controller.set_massage_timer(0)

    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in codes
    ]
    assert state[MASSAGE_TIMER_MINUTES] == 0
    assert state[massage_intensity("head")] == 40
    assert controller._massage_active


@pytest.mark.asyncio
async def test_a_timer_only_one_seat_got_is_not_shown_for_the_whole_base(
    mock_bleak_client: MagicMock,
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    coordinator = controller._coordinator
    await controller.set_massage_timer(15)
    mock_bleak_client.write_gatt_char.reset_mock()

    async def stop_between_the_seats(_char, _data, **_kwargs):
        coordinator.cancel_command.set()

    async def start(context):
        coordinator.cancel_command = context.cancel_event
        await controller.set_massage_timer(30)

    mock_bleak_client.write_gatt_char.side_effect = stop_between_the_seats
    scheduler = DeviceCommandScheduler("kaidi-seats")
    await scheduler.execute(CommandIntent(start))
    await scheduler.async_shutdown()
    mock_bleak_client.write_gatt_char.assert_awaited_once()
    assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] is None
    # The seat that did start still counts, so the toggle turns it off.
    assert controller._massage_active


@pytest.mark.asyncio
async def test_verified_kaidi_profiles_do_not_expose_massage_mode_step(
    mock_bleak_client: MagicMock,
) -> None:
    """JS-only Kaidi massage mode buttons should stay disabled until verified."""
    controller = await _prepare_controller(
        mock_bleak_client,
        variant=KAIDI_VARIANT_SEAT_1,
    )
    controller._product_id = 135

    assert controller.supports_massage_mode_step_control is False

    with pytest.raises(NotImplementedError, match="does not support massage modes"):
        await controller.massage_mode_step()


@pytest.mark.asyncio
async def test_discrete_light_control_follows_product_family_capability(
    mock_bleak_client: MagicMock,
) -> None:
    """Kaidi should only expose discrete light control on light-capable product families."""
    unsupported = await _prepare_controller(
        mock_bleak_client,
        variant=KAIDI_VARIANT_SEAT_1,
    )
    unsupported._product_id = 129
    supported = await _prepare_controller(
        mock_bleak_client,
        variant=KAIDI_VARIANT_SEAT_1,
    )
    supported._product_id = 135

    assert unsupported.supports_discrete_light_control is False
    assert supported.supports_discrete_light_control is True


@pytest.mark.asyncio
async def test_seat_3_lumbar_moves_only_the_waist(
    mock_bleak_client: MagicMock,
) -> None:
    """Seat_3 should expose waist control through the lumbar surface."""
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_3)

    assert controller.has_lumbar_support is True

    await controller.move_lumbar_up()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 2
    assert calls[0].args[1] == controller._build_control_packet(0x89)
    assert calls[1].args[1] == controller._build_control_packet(0x8B)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "memory_slot", "expected_command"),
    [
        (KAIDI_VARIANT_SEAT_1, 4, 0x2C),
        (KAIDI_VARIANT_SEAT_2, 4, 0x34),
        (KAIDI_VARIANT_SEAT_3, 3, 0x3B),
    ],
)
async def test_memory_recall_commands_use_variant_specific_profile(
    mock_bleak_client: MagicMock,
    variant: str,
    memory_slot: int,
    expected_command: int,
) -> None:
    """Memory recall should follow the selected seat profile."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)

    await controller.preset_memory(memory_slot)

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 1
    assert calls[0].args[1] == controller._build_control_packet(expected_command)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "memory_slot", "expected_command"),
    [
        (KAIDI_VARIANT_SEAT_1, 1, 0x25),
        (KAIDI_VARIANT_SEAT_2, 2, 0x2E),
        (KAIDI_VARIANT_SEAT_3, 4, 0x38),
    ],
)
async def test_memory_programming_commands_use_variant_specific_profile(
    mock_bleak_client: MagicMock,
    variant: str,
    memory_slot: int,
    expected_command: int,
) -> None:
    """Memory programming should follow the selected seat profile."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)

    await controller.program_memory(memory_slot)

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 1
    assert calls[0].args[1] == controller._build_control_packet(expected_command)


# ---------------------------------------------------------------------------
# Dual-bed (seat_1_2) tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "product", "method", "codes"),
    [
        (KAIDI_VARIANT_SEAT_1, 131, "move_back_up", (1, 3)),
        (KAIDI_VARIANT_SEAT_1, 132, "move_back_down", (2, 3)),
        (KAIDI_VARIANT_SEAT_1, 132, "move_head_up", (122, 124)),
        (KAIDI_VARIANT_SEAT_1_2, 133, "move_back_up", (1, 10, 3, 12)),
        (KAIDI_VARIANT_SEAT_1_2, 134, "move_head_down", (123, 126, 124, 127)),
        (KAIDI_VARIANT_SEAT_1_2, 134, "move_back_stop", (3, 12)),
        # Head may have been started on the back's keys before the product was known.
        (KAIDI_VARIANT_SEAT_1_2, 134, "move_head_stop", (124, 127, 3, 12)),
        # One key lifts the whole upper body: HEAD on most beds, BACK on 142.
        (KAIDI_VARIANT_SEAT_1, 129, "move_back_up", (1, 3)),
        (KAIDI_VARIANT_SEAT_1, 142, "move_back_up", (122, 124)),
    ],
)
async def test_back_and_head_send_the_keys_the_apps_draw_for_them(
    mock_bleak_client: MagicMock, variant: str, product: int, method: str, codes: tuple[int, ...]
) -> None:
    """On three- and four-motor beds HEAD is drawn as the back and BACK as the pillow end."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)
    controller._product_id = product
    await getattr(controller, method)()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in codes
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("variant", "product", "available"),
    [
        *((KAIDI_VARIANT_SEAT_3, product, False) for product in (131, 132, 133, 134)),
        (KAIDI_VARIANT_SEAT_3, 130, True),
        (KAIDI_VARIANT_SEAT_1, 132, True),
    ],
)
async def test_seat_3_head_never_moves_the_back_instead(
    mock_bleak_client: MagicMock, variant: str, product: int, available: bool
) -> None:
    """No app has a key for both pillow ends, so the control stays but is unavailable."""
    controller = await _prepare_controller(mock_bleak_client, variant=variant)
    controller._product_id = product
    controller._coordinator.motor_count = 3
    (head,) = [spec for spec in controller.motor_control_specs if spec.key == "head"]
    assert (head.available_fn is None or head.available_fn(controller)) is available
    if available:
        await controller.move_head_up()
        controller.validate_timed_movement("head", "up", 1000)
        return
    for call in (controller.move_head_up, controller.move_head_down):
        with pytest.raises(ServiceValidationError):
            await call()
    with pytest.raises(ServiceValidationError):
        controller.validate_timed_movement("head", "up", 1000)
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    await controller.move_head_stop()  # A Stop is never refused.
    await controller.move_back_up()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in (21, 19, 21)
    ]


@pytest.mark.asyncio
async def test_seat_1_2_sends_both_sides_for_head_up(mock_bleak_client: MagicMock) -> None:
    """seat_1_2 should send seat_1 HEAD_UP then seat_2 HEAD_UP."""
    controller = await _prepare_controller(
        mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2
    )

    await controller.move_head_up()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    # move: seat_1 head_up + seat_2 head_up, then stop: seat_1 head_stop + seat_2 head_stop
    assert len(calls) == 4
    assert calls[0].args[1] == controller._build_control_packet(0x01)  # SEAT_1_HEAD_UP
    assert calls[1].args[1] == controller._build_control_packet(0x0A)  # SEAT_2_HEAD_UP
    assert calls[2].args[1] == controller._build_control_packet(0x03)  # SEAT_1_HEAD_STOP
    assert calls[3].args[1] == controller._build_control_packet(0x0C)  # SEAT_2_HEAD_STOP


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("side", "stops"),
    [
        (None, (3, 12, 6, 15, 124, 127, 133, 136)),
        (SIDE_BOTH, (3, 12, 6, 15, 124, 127, 133, 136)),
        (SIDE_LEFT, (3, 6, 124, 133)),
        (SIDE_RIGHT, (12, 15, 127, 136)),
    ],
)
async def test_seat_1_2_stop_all_uses_only_releases_for_the_selected_lanes(
    mock_bleak_client: MagicMock, side: str | None, stops: tuple[int, ...]
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    controller._product_id = 134
    with controller.side_scope(side):
        await controller.stop_all()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in stops
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "failures", "attempts"),
    [
        ("stop_all", (0,), (3, 12, 6, 15)),
        ("stop_all", (1, 2), (3, 12, 6, 15)),
        ("move_head_stop", (0,), (3, 12)),
        ("move_head_up", (2,), (1, 10, 3, 12)),
        ("move_head_up", (0,), (1, 3, 12)),
    ],
)
async def test_split_seat_finishes_releases_after_write_failure(
    mock_bleak_client: MagicMock,
    operation: str,
    failures: tuple[int, ...],
    attempts: tuple[int, ...],
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    controller._product_id = 130
    results: list[BleakError | None] = [None] * len(attempts)
    for index in failures:
        results[index] = BleakError(f"failure {index}")
    mock_bleak_client.write_gatt_char.side_effect = results
    with pytest.raises(BleakError, match=f"failure {failures[0]}"):
        await getattr(controller, operation)()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        controller._build_control_packet(code) for code in attempts
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("queued", [False, True])
async def test_legacy_stop_aborts_if_the_mesh_route_changes(
    mock_bleak_client: MagicMock, queued: bool
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    first = controller._build_control_packet(3)
    trace = controller._coordinator.record_command_trace
    assert isinstance(trace, MagicMock)
    trace.reset_mock()

    def change_target(*args, **kwargs) -> None:
        controller._handle_notification(
            MagicMock(), bytearray.fromhex("0300000000ffffeeddccbbaa78563412")
        )

    if queued:
        async with controller.ble_lock:
            task = asyncio.create_task(controller.stop_all(), eager_start=True)
            controller._handle_notification(MagicMock(), bytearray.fromhex("010a01020304"))
    else:
        mock_bleak_client.write_gatt_char.side_effect = change_target
        task = asyncio.create_task(controller.stop_all())
    with pytest.raises(ConnectionError):
        await task
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == (
        [] if queued else [first]
    )
    assert trace.call_count == mock_bleak_client.write_gatt_char.await_count


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("operation", "swap_after"), [("stop_all", 1), ("move_head_up", 1), ("move_head_up", 2)]
)
async def test_split_seat_does_not_continue_on_a_replacement_link(
    mock_bleak_client: MagicMock, operation: str, swap_after: int
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    replacement = MagicMock(is_connected=True)
    replacement.write_gatt_char = AsyncMock()

    async def replace_client(*args: object, **kwargs: object) -> None:
        if mock_bleak_client.write_gatt_char.await_count == swap_after:
            controller._coordinator.client = replacement

    mock_bleak_client.write_gatt_char.side_effect = replace_client
    with pytest.raises(ConnectionError, match="previous BLE connection"):
        await getattr(controller, operation)()
    assert mock_bleak_client.write_gatt_char.await_count == swap_after
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.asyncio
async def test_seat_1_2_preset_sends_both_sides(mock_bleak_client: MagicMock) -> None:
    """seat_1_2 presets should send for both seats."""
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)

    await controller.preset_flat()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert len(calls) == 2
    assert calls[0].args[1] == controller._build_control_packet(28)  # SEAT_1_FLAT
    assert calls[1].args[1] == controller._build_control_packet(29)  # SEAT_2_FLAT


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("side", "move_command", "stop_command"),
    [
        (SIDE_LEFT, 0x01, 0x03),
        (SIDE_RIGHT, 0x0A, 0x0C),
    ],
)
async def test_seat_1_2_side_binding_targets_one_lane(
    mock_bleak_client: MagicMock,
    side: str,
    move_command: int,
    stop_command: int,
) -> None:
    """A Phase 3 logical side must not write to the other Kaidi lane."""
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)

    with controller.side_scope(side):
        await controller.move_head_up()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert [call.args[1] for call in calls] == [
        controller._build_control_packet(move_command),
        controller._build_control_packet(stop_command),
    ]


@pytest.mark.asyncio
async def test_seat_1_2_both_binding_preserves_dual_write(
    mock_bleak_client: MagicMock,
) -> None:
    """The logical both view should retain Kaidi's serialized two-lane write."""
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)

    with controller.side_scope(SIDE_BOTH):
        await controller.preset_flat()

    calls = mock_bleak_client.write_gatt_char.await_args_list
    assert [call.args[1] for call in calls] == [
        controller._build_control_packet(28),
        controller._build_control_packet(29),
    ]


@pytest.mark.asyncio
async def test_a_split_base_keeps_each_sides_massage_apart(mock_bleak_client: MagicMock) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    state = controller._coordinator.controller_state

    def shown(side: str) -> tuple[object, object]:
        own = massage_state_side("kaidi", side, controller_side=side)
        return state.get(sided(massage_intensity("head"), own)), state.get(
            sided(MASSAGE_TIMER_MINUTES, own)
        )

    with controller.side_scope(SIDE_LEFT):
        await controller.massage_toggle()
        await controller.set_massage_intensity("head", 40)
        await controller.set_massage_timer(15)
    assert shown(SIDE_LEFT) == (40, 15)
    assert shown(SIDE_RIGHT) == (None, 0)

    with controller.side_scope(SIDE_RIGHT):
        await controller.massage_toggle()
        start = mock_bleak_client.write_gatt_char.await_args.args[1]
        assert start == controller._build_control_packet(SEAT_PROFILES[KAIDI_VARIANT_SEAT_2].massage_start)
        await controller.massage_off()
    assert shown(SIDE_LEFT) == (40, 15)
    assert shown(SIDE_RIGHT) == (0, 0)

    with controller.side_scope(SIDE_LEFT):
        await controller.massage_off()
    assert shown(SIDE_LEFT) == shown(SIDE_RIGHT) == (0, 0)

    await controller.massage_toggle()  # Both sides are off, so this starts them.
    start = mock_bleak_client.write_gatt_char.await_args.args[1]
    assert start == controller._build_control_packet(SEAT_PROFILES[KAIDI_VARIANT_SEAT_2].massage_start)


@pytest.mark.parametrize("cut", ["before", "during"])
async def test_a_stop_between_the_seats_keeps_showing_their_massage(
    mock_bleak_client: MagicMock, cut: str
) -> None:
    controller = await _prepare_controller(mock_bleak_client, variant=KAIDI_VARIANT_SEAT_1_2)
    coordinator = controller._coordinator
    await controller.set_massage_timer(15)
    cancel = coordinator.cancel_command
    context = CommandContext(object(), cancel, 0, "massage", CommandKind.COMMAND, None, frozenset("*"))
    if cut == "before":
        mock_bleak_client.write_gatt_char = AsyncMock(side_effect=lambda *_a, **_k: cancel.set())
    else:
        mock_bleak_client.write_gatt_char = AsyncMock(side_effect=[None, asyncio.CancelledError])
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with contextlib.suppress(asyncio.CancelledError):
            await controller.massage_off()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] == 15
    assert controller._massage_active  # The next toggle still turns massage off.


def test_only_seat_1_2_supports_single_address_pairing() -> None:
    """Single-seat Kaidi variants must not invent a second physical lane."""
    assert KaidiController(
        MagicMock(), variant=KAIDI_VARIANT_SEAT_1_2
    ).supports_single_address_pairing
    assert not KaidiController(
        MagicMock(), variant=KAIDI_VARIANT_SEAT_1
    ).supports_single_address_pairing


# ---------------------------------------------------------------------------
# Extended command tests
# ---------------------------------------------------------------------------


def test_primary_seat_profiles_have_verified_extended_commands() -> None:
    """Seat_1 and seat_2 profiles should include verified Kaidi OEM commands."""
    for variant_key in (KAIDI_VARIANT_SEAT_1, KAIDI_VARIANT_SEAT_2):
        profile = SEAT_PROFILES[variant_key]
        assert profile.back_up is not None, f"{variant_key} missing back_up"
        assert profile.waist_up is not None, f"{variant_key} missing waist_up"
        assert profile.neck_up is not None, f"{variant_key} missing neck_up"
        assert profile.light_on is not None, f"{variant_key} missing light_on"
        assert profile.massage_start is not None, f"{variant_key} missing massage_start"
        assert profile.massage_timer_15 is not None, f"{variant_key} missing massage_timer_15"
        assert profile.preset_book is not None, f"{variant_key} missing preset_book"
        assert profile.preset_leisure is not None, f"{variant_key} missing preset_leisure"


def test_seat_3_profile_has_the_apps_waist_commands() -> None:
    """25 to 27 are the apps' SEAT_1_2_ALL keys; the waist is 137 to 139."""
    profile = SEAT_PROFILES[KAIDI_VARIANT_SEAT_3]
    assert (profile.waist_up, profile.waist_down, profile.waist_stop) == (137, 138, 139)


def test_seat_1_2_profile_uses_seat_1_values() -> None:
    """seat_1_2 profile should have the same command values as seat_1."""
    seat_1 = SEAT_PROFILES[KAIDI_VARIANT_SEAT_1]
    seat_1_2 = SEAT_PROFILES[KAIDI_VARIANT_SEAT_1_2]

    assert seat_1_2.head_up == seat_1.head_up
    assert seat_1_2.foot_down == seat_1.foot_down
    assert seat_1_2.back_up == seat_1.back_up
    assert seat_1_2.light_on == seat_1.light_on


def test_no_bed_variant_profiles_exist() -> None:
    """BED_* variant profiles must not exist — they used wrong command values."""
    for key in SEAT_PROFILES:
        assert not key.startswith("bed_"), f"Found legacy BED profile: {key}"
