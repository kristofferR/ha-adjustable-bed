"""Frozen 21.4.1 vectors and link behavior through the Richmat factory."""

import asyncio
import logging
from collections.abc import Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import restore_state
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import DeviceKind
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.rmcontrol.current import Rmcontrol2141Controller
from custom_components.adjustable_bed.beds.rmcontrol.protocol import Notification, RepeatAlarm
from custom_components.adjustable_bed.beds.rmcontrol.protocol_2141 import (
    Notifications2141,
    action_frame,
    alarm_clock,
    countdown_minutes,
    repeat_alarm,
)
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, DiagnosticReport
from custom_components.adjustable_bed.button import (
    _button_entities_for,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.codec import richmat
from custom_components.adjustable_bed.const import (
    BED_TYPE_RICHMAT,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_PAIR_ID,
    CONF_RMCONTROL_PRODUCT,
    CONF_RMCONTROL_SIDE,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.errors import BedCommandTimedOutError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.media_player import _media_player_entities_for
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import DESK_HEIGHT
from custom_components.adjustable_bed.support_bundle import generate_support_bundle
from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock

_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129608"
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400002-b5a3-f393-e0a9-e50e24dcca98"


@pytest.mark.parametrize(
    ("opcode", "side", "nordic", "action", "frame"),
    [
        (0x24, 0, False, "", "6e01240093"),
        (0x24, 1, False, "", "6e01240194"),
        (0x6E, 0, False, "", "6e016e00dd"),
        (0x6E, 1, False, "", "6e016e01de"),
        (0x6E, 2, False, "", "6e016e02df"),
        (0x6E, 2, True, "", "6e"),
        (0x3F, 2, False, "", "6e013f02b0"),
        (0, 0, False, "ExitLimit", "6e02010071"),
        (0, 0, True, "ExitLimit", "00"),
        (0, 2, False, "ExitLimit", "6e02010273"),
        (1, 2, False, "CheckClock", "6e08010279"),
        (1, 2, False, "CheckLight", "6e0a00027a"),
        (0x4C, 2, False, "", "6e014c02bd"),
        (0x5E, 2, False, "", "6e015e02cf"),
        (0x4C, 2, True, "", "4c"),
        (0x5E, 2, True, "", "5e"),
    ],
)
def test_function_vectors(opcode, side, nordic, action, frame) -> None:
    name = "deviceFunctionItem" + action if action else ""
    assert action_frame(opcode, side, nordic, name) == bytes.fromhex(frame)


def test_alarm_builder_and_timezone_vectors() -> None:
    for offset, frame in ((330, "6e0c200802010102030405b4"), (-210, "6e0c2008020101020304fdac")):
        local = datetime.fromtimestamp(16909060, timezone(timedelta(minutes=offset)))
        assert alarm_clock(local)[0] == bytes.fromhex(frame)
    assert alarm_clock(datetime(2026, 12, 29, 4, 45, 6, tzinfo=UTC))[1] == bytes.fromhex(
        "6e0d20080301380c1d042d063f"
    )
    for flag, extra, frame in (
        (2, b"", "6e0d200501010502061e7f014d"),
        (1, b"\xa0\xb1", "6e0f200501010501061e0001a0b120"),
        (1, b"", "6e0d200501010501061e0001cd"),
    ):
        assert repeat_alarm(RepeatAlarm(5, 6, 30, 127, 1, extra, flag)) == bytes.fromhex(frame)


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        (
            "6e0d2001020201012c0200ffcf",
            Notification(
                "motor_travel",
                {"positions": (1, 2), "travel": (300, 255)},
            ),
        ),
        (
            "6e0a200103030201f496",
            Notification(
                "motor_angle",
                {"positions": (2,), "angle": (500,)},
            ),
        ),
        (
            "6e0a20010302000032d0",
            Notification(
                "motor_angle",
                {"positions": (0,), "angle": (50,)},
            ),
        ),
        ("6e0b200103020101f40095", None),
        ("6e0a200103010201f494", None),
        ("6e0b200102020100640306", None),
        ("6e0d2001020201012c0200ff00", None),
        (
            "6e0e2001020200028a031101f436",
            Notification(
                "motor_height",
                {"height": 65, "type": 3, "angle": 17, "monitor_height": 50},
            ),
        ),
        (
            "6e0b2001020200028a032d",
            Notification(
                "motor_height",
                {"height": 65, "type": 3, "angle": -1, "monitor_height": 0},
            ),
        ),
        ("6e09200702030001a4", Notification("lock", {"locked": True})),
        ("6e09200702020000a2", Notification("lock", {"locked": False})),
    ],
)
def test_notification_vectors_and_split_callbacks(frame, expected) -> None:
    stream = Notifications2141()
    packet = bytes.fromhex(frame)
    assert stream.feed(packet[:3]) == ()
    # A coalesced valid fixed-length packet still arrives following the tested vector.
    aside = Notification("capability", {"light": True})
    assert stream.feed(packet[3:] + bytes.fromhex("6e0e00037f")) == (
        (expected, aside) if expected is not None else (aside,)
    )


def _client(layout):
    client = MagicMock(is_connected=True, services=FakeServices(layout))
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    return client


def _coordinator(hass, client):
    return MagicMock(
        hass=hass,
        client=client,
        name="Test bed",
        controller_state={},
        cancel_command=asyncio.Event(),
        motor_pulse_count=2,
        entry=MagicMock(data={CONF_RMCONTROL_PRODUCT: "21.4.1:T5RN", CONF_RMCONTROL_SIDE: "both"}),
    )


@pytest.fixture
async def receivers(hass, monkeypatch):
    """Real HA service admission, scheduler and controller over mocked GATT links."""
    await async_register_services(hass)
    targets = []
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_, **_kwargs: ([(coordinator, "both") for coordinator in targets], []),
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.rmcontrol.controller._CAPABILITY_TIMEOUT",
        0.01,
    )

    async def add(product, *, current=True, replies=()):
        address = f"AA:BB:CC:DD:EE:{len(targets):02X}"
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=address,
            data={
                CONF_ADDRESS: address,
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_CONNECTION_MODE: "always",
                CONF_RMCONTROL_PRODUCT: f"21.4.1:{product}" if current else product,
                CONF_RMCONTROL_SIDE: "right",
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
        targets.append(coordinator)

        async def connect(*, reports_alarm=True, replies=()):
            scenario = f"rmcontrol:2141:{product}"
            if scenario not in wire_inputs.load_inputs().scenarios:
                scenario = "rmcontrol:2141:T5RN"
            _, layout = wire_inputs.case(scenario)
            client = _client(layout)

            async def subscribe(char, notify):
                if reports_alarm:
                    notify(char, bytearray.fromhex("6e09010078"))
                notify(char, bytearray.fromhex("6e0e00037f"))
                for reply in replies:
                    notify(char, bytearray.fromhex(reply))

            async def disconnect():
                client.is_connected = False

            client.start_notify.side_effect = subscribe
            client.disconnect = AsyncMock(side_effect=disconnect)
            coordinator._client = client
            coordinator._controller = await create_controller(
                coordinator,
                BED_TYPE_RICHMAT,
                "auto",
                client,
            )
            coordinator._position_connection_generation += 1
            await coordinator.controller.start_notify()
            coordinator._link_ready = True
            client.write_gatt_char.reset_mock()
            return client

        async def ensure_connected(*_args, **_kwargs):
            if not coordinator.is_connected:
                await connect(reports_alarm=False)
            return True

        monkeypatch.setattr(coordinator, "async_ensure_connected", ensure_connected)
        return coordinator, await connect(replies=replies)

    yield add
    for coordinator in targets:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("duration", "expected"), [(100, 1), (200, 2)])
async def test_ha_finite_move_measures_from_first_pulse(
    hass,
    receivers,
    monkeypatch,
    duration,
    expected,
):
    writes = []
    with virtual_clock() as clock:
        coordinator, client = await receivers("T5RN")
        started = []
        prepare = coordinator.controller.prepare_for_movement

        async def record_start():
            await prepare()
            started.append(clock.time())

        def write(_char, data, **_kwargs):
            writes.append((clock.time(), data.hex()))

        monkeypatch.setattr(coordinator.controller, "prepare_for_movement", record_start)
        client.write_gatt_char.side_effect = write
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                "device_id": ["bed"],
                "motor": "head",
                "direction": "up",
                "duration_ms": duration,
            },
            blocking=True,
        )
    assert [hex_data for _, hex_data in writes] == ["6e01240194"] * expected + ["6e016e01de"]
    assert [round((at - started[0]) * 1000) for at, _ in writes] == [
        100,
        *([200] if expected == 2 else []),
        100 + duration,
    ]


@pytest.mark.parametrize("release", [False, True])
async def test_ha_lease_ended_before_first_tick_never_moves(hass, receivers, release):
    hold = {"device_id": ["bed"], "hold_owner": "card", "hold_generation": 1}
    with virtual_clock():
        _, client = await receivers("T5RN")
        running = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "timed_move",
                {
                    **hold,
                    "motor": "head",
                    "direction": "up",
                    "duration_ms": 100,
                },
                blocking=True,
            )
        )
        if release:
            await asyncio.sleep(0.06)
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {
                    **hold,
                    "hold_cancelled": True,
                },
                blocking=True,
            )
        await running
        await asyncio.sleep(0.15)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("backend_timeout", [False, True])
async def test_finite_ha_move_reports_write_timeout_after_cleanup(hass, receivers, backend_timeout):
    with virtual_clock():
        _, client = await receivers("T5RN")

        async def write(_char, data, **_kwargs):
            if data.hex() == "6e01240194":
                if backend_timeout:
                    await asyncio.sleep(0.3)
                    raise TimeoutError("GATT backend write timed out")
                await asyncio.Event().wait()

        client.write_gatt_char.side_effect = write
        async with asyncio.timeout(7):
            with pytest.raises(BedCommandTimedOutError):
                await hass.services.async_call(
                    DOMAIN,
                    "timed_move",
                    {"device_id": ["bed"], "motor": "head", "direction": "up", "duration_ms": 200},
                    blocking=True,
                )
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "6e01240194",
        "6e016e01de",
    ]


async def test_finite_ha_move_accepts_ack_after_travel_deadline(hass, receivers):
    with virtual_clock():
        _, client = await receivers("T5RN")
        acknowledged = False

        async def write(_char, data, **_kwargs):
            nonlocal acknowledged
            if data.hex() == "6e01240194":
                await asyncio.sleep(0.3)
                acknowledged = True
            else:
                assert acknowledged

        client.write_gatt_char.side_effect = write
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {"device_id": ["bed"], "motor": "head", "direction": "up", "duration_ms": 200},
            blocking=True,
        )
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "6e01240194",
        "6e016e01de",
    ]


@pytest.mark.parametrize("replacement_kind", ["client", "table", "generation"])
async def test_legacy_ha_timed_move_keeps_fallback_stop_on_origin(
    hass, receivers, replacement_kind
):
    with virtual_clock():
        coordinator, original = await receivers("A0RM", current=False)
        _, layout = wire_inputs.case("rmcontrol:2141:A0RM")
        replacement = _client(layout)
        replacement.disconnect = AsyncMock()

        def write(_char, data, **_kwargs):
            if data.hex() != "6e01012494":
                return
            if replacement_kind == "client":
                coordinator._client = replacement
            elif replacement_kind == "table":
                original.services = replacement.services
            else:
                coordinator._position_connection_generation += 1

        original.write_gatt_char.side_effect = write
        with pytest.raises(ConnectionError):
            await hass.services.async_call(
                DOMAIN,
                "timed_move",
                {"device_id": ["bed"], "motor": "head", "direction": "up", "duration_ms": 200},
                blocking=True,
            )

    original.write_gatt_char.assert_awaited_once()
    assert original.write_gatt_char.await_args.args[1].hex() == "6e01012494"
    replacement.write_gatt_char.assert_not_awaited()


async def test_queued_legacy_ha_timed_move_captures_release_link_after_admission(
    hass, receivers, monkeypatch
):
    with virtual_clock():
        async with asyncio.timeout(3):
            coordinator, original = await receivers("A0RM", current=False)
            _, layout = wire_inputs.case("rmcontrol:2141:A0RM")
            replacement = _client(layout)
            replacement.disconnect = AsyncMock()
            queued = asyncio.Event()
            execute = coordinator.async_execute_controller_command

            async def observe_admission(*args, **kwargs):
                queued.set()
                return await execute(*args, **kwargs)

            monkeypatch.setattr(coordinator, "async_execute_controller_command", observe_admission)
            async with coordinator._command_lock:
                moving = asyncio.create_task(
                    hass.services.async_call(
                        DOMAIN,
                        "timed_move",
                        {
                            "device_id": ["bed"],
                            "motor": "head",
                            "direction": "up",
                            "duration_ms": 200,
                        },
                        blocking=True,
                    )
                )
                await queued.wait()
                original.write_gatt_char.assert_not_awaited()
                coordinator._client = replacement
                coordinator._position_connection_generation += 1
            await moving

    original.write_gatt_char.assert_not_awaited()
    written = [call.args[1].hex() for call in replacement.write_gatt_char.await_args_list]
    assert written == ["6e01012494", "6e01012494", "6e01016ede", "6e01016ede"]


@pytest.mark.parametrize("scope", ["same", "other_side", "new_session"])
async def test_explicit_ha_stop_uses_only_matching_cleanup_receipt(hass, receivers, scope):
    async with asyncio.timeout(3):
        with virtual_clock():
            coordinator, client = await receivers("T5RN")
            first_pulse = asyncio.Event()
            replacement_client = None
            replacement_controller = None
            if scope == "new_session":
                _, layout = wire_inputs.case("rmcontrol:2141:T5RN")
                replacement_client = _client(layout)
                replacement_client.disconnect = AsyncMock()
                replacement_controller = await create_controller(
                    coordinator, BED_TYPE_RICHMAT, "auto", replacement_client
                )

            def write(_char, data, **_kwargs):
                if data.hex() == "6e01240194":
                    first_pulse.set()
                elif replacement_client is not None and data.hex() == "6e016e01de":
                    coordinator._client = replacement_client
                    coordinator._controller = replacement_controller
                    coordinator._position_connection_generation += 1

            client.write_gatt_char.side_effect = write
            movement = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN,
                    "timed_move",
                    {
                        "device_id": ["bed"],
                        "motor": "head",
                        "direction": "up",
                        "duration_ms": 1000,
                    },
                    blocking=True,
                )
            )
            await first_pulse.wait()
            if scope == "other_side":
                # A paired parent's logical side is bound at the coordinator's STOP entry point.
                await coordinator.admit_stop_command(side="left")
            else:
                await hass.services.async_call(
                    DOMAIN,
                    "stop_all",
                    {"device_id": ["bed"]},
                    blocking=True,
                )
            await movement
            packets = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
            assert packets == ["6e01240194", "6e016e01de"] + (
                ["6e016e00dd"] if scope == "other_side" else []
            )
            active = coordinator.client
            if replacement_client is not None:
                assert active is replacement_client
                replacement_client.write_gatt_char.assert_awaited_once()
                assert replacement_client.write_gatt_char.await_args.args[1].hex() == "6e016e01de"
            # A later, independent STOP cannot reuse the interrupted movement's receipt.
            written = active.write_gatt_char.await_count
            await hass.services.async_call(
                DOMAIN, "stop_all", {"device_id": ["bed"]}, blocking=True
            )
            assert active.write_gatt_char.await_args.args[1].hex() == "6e016e01de"
            assert active.write_gatt_char.await_count == written + 1


@pytest.mark.parametrize("current", [False, True])
@pytest.mark.parametrize("release", [False, True])
async def test_ha_stop_waits_for_an_inflight_movement_write(hass, receivers, current, release):
    move = bytes.fromhex("6e01240194" if current else "6e01012494")
    stop = bytes.fromhex("6e016e01de" if current else "6e01016ede")
    hold = {"device_id": ["bed"], "hold_owner": "card", "hold_generation": 1}
    first = asyncio.Event()
    response_received = False

    async def write(_char, data, **_kwargs):
        nonlocal response_received
        if data == move:
            first.set()
            await asyncio.sleep(0.25)
            response_received = True
        elif not response_received:
            raise BleakError("The receiver still has a movement write in progress")

    with virtual_clock():
        async with asyncio.timeout(2):
            _, client = await receivers("A0RM", current=current)
            client.write_gatt_char.side_effect = write
            moving = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN,
                    "timed_move",
                    {**hold, "motor": "head", "direction": "up", "duration_ms": 900},
                    blocking=True,
                )
            )
            await first.wait()
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {**hold, "hold_cancelled": True} if release else {"device_id": ["bed"]},
                blocking=True,
            )
            await moving

    assert response_received
    packets = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert packets[:2] == [move, stop]
    assert packets.count(move) == 1


@pytest.mark.parametrize(
    ("product", "save_key", "recall_key", "saved", "recalled"),
    [
        ("RNRN", "itemantisnoring_20_long", "preset_anti_snore", "6e016901d9", "6e014601b6"),
        ("RNRN:split_head", "itemantisnoring_21_long", "preset_anti_snore", "6e016901d9", "6e014601b6"),
        ("RNRN", "program_memory_1", "preset_memory_1", "6e012b019b", "6e012e019e"),
        ("A4RN", "itemmemoryposition2_8_long", "itemmemoryposition2_8_short", "6e012c019c", "6e012f019f"),
    ],
)
async def test_saving_an_rmcontrol_preset_needs_confirmation_but_recall_does_not(
    hass, receivers, product, save_key, recall_key, saved, recalled
):
    coordinator, client = await receivers(product)
    buttons = _button_entities_for(hass, coordinator)
    save = next(b for b in buttons if b.unique_id.endswith(save_key))
    recall = next(b for b in buttons if b.unique_id.endswith(recall_key))
    with raises_key("button_confirmation_required"):
        await save.async_press()
    client.write_gatt_char.assert_not_awaited()

    await save.async_press_confirmed(True)
    await recall.async_press()
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [saved, recalled]


@pytest.mark.parametrize(
    ("suffix", "saved"),
    [("itemmemoryposition1_2_long", "6e012b019b"), ("itemmemoryposition2_3_long", "6e012c019c")],
)
async def test_rmcontrol_save_preset_long_only_duplicate_asks_first(hass, receivers, suffix, saved):
    coordinator, client = await receivers("H6RM")
    buttons = _button_entities_for(hass, coordinator)
    save = next(b for b in buttons if b.unique_id.endswith(suffix))
    with raises_key("button_confirmation_required"):
        await save.async_press()
    client.write_gatt_char.assert_not_awaited()
    await save.async_press_confirmed(True)
    assert _writes(client) == [saved]


def _both_buttons(hass, left, right):
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "save-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {"left": left, "right": right}, connection_mode=PAIR_CONNECTION_MODE_CONCURRENT
    )
    return _combined_button_entities_for(pair, [left, right])


@pytest.mark.parametrize(("remote", "slot", "name"), [
    ("BLRM", 2, "flat"), ("UZRM", 3, "anti-snore (memory 3)"),
])
async def test_rmcontrol_save_preset_keeps_remote_name_and_card(hass, receivers, remote, slot, name):
    left, _ = await receivers(remote)
    right, _ = await receivers(remote, current=False)
    key = f"program_memory_{slot}"
    side = next(b for b in _button_entities_for(hass, left) if b.unique_id.endswith(key))
    both = next(b for b in _both_buttons(hass, left, right) if b.unique_id.endswith(key + "_both"))
    for save in (side, both):
        assert save.extra_state_attributes["requires_confirmation"] is True
        assert save.translation_key == "catalog_save"
        assert save.translation_placeholders == {"preset": name}
        assert save.capability_attributes["card_section"] == "presets"


@pytest.mark.parametrize(("first_current", "second_current"), [(True, True), (True, False), (False, True)])
async def test_rmcontrol_save_preset_keeps_both_on_sparse_layouts(
    hass, receivers, first_current, second_current
):
    left, first = await receivers("A4RN", current=first_current)
    right, second = await receivers("A4RN", current=second_current)
    both = _both_buttons(hass, left, right)
    save = next(b for b in both if b.unique_id.endswith("itemmemoryposition2_8_long_both"))
    assert save.extra_state_attributes["requires_confirmation"] is True
    with raises_key("button_confirmation_required"):
        await save.async_press()
    for client in (first, second):
        client.write_gatt_char.assert_not_awaited()
    await save.async_press_confirmed(True)
    for client, current in ((first, first_current), (second, second_current)):
        assert _writes(client) == ["6e012c019c" if current else "6e01012c9c"]


async def test_rmcontrol_save_preset_confirms_before_writing_to_any_receiver(hass, receivers):
    _, first = await receivers("A0RM", current=False)
    _, second = await receivers("RNRN:split_head")
    data = {"device_id": ["beds"], "preset": 1}
    with raises_key("button_confirmation_required", ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_preset", data, blocking=True)
    for client in (first, second):
        client.write_gatt_char.assert_not_awaited()

    await hass.services.async_call(DOMAIN, "save_preset", {**data, "confirmed": True}, blocking=True)
    # 21.3.7 places the side before the key, 21.4.1 after it.
    assert [call.args[1].hex() for call in first.write_gatt_char.await_args_list] == ["6e01012b9b"]
    assert [call.args[1].hex() for call in second.write_gatt_char.await_args_list] == ["6e012b019b"]


async def test_t5rn_ha_massage_off_and_alternate_button(hass, receivers):
    coordinator, client = await receivers("T5RN")
    buttons = _button_entities_for(hass, coordinator)
    massage_off = next(button for button in buttons if button.translation_key == "massage_all_off")
    assert massage_off.entity_registry_enabled_default
    await massage_off.async_press()
    assert client.write_gatt_char.await_args.args[1].hex() == "6e015e01ce"
    alternate = next(
        button for button in buttons if button.unique_id.endswith("itemmassagemodealloff_12_short")
    )
    assert alternate.translation_placeholders == {
        "action": "Increase head massage intensity (alternate button)"
    }
    await alternate.async_press()
    assert client.write_gatt_char.await_args.args[1].hex() == "6e014c01bc"
    assert client.write_gatt_char.await_count == 2


async def test_ha_alarm_checks_every_reconnected_bed_before_saving(hass, receivers):
    _, first = await receivers("MXRN")
    second, stale = await receivers("MXRN")
    stale.is_connected = False
    with raises_key("alarm_not_supported", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": ["beds"],
                "enabled": True,
                "time": "04:30:00",
                "wake_action": "tv",
                "slot": 5,
                "weekdays": ["monday"],
            },
            blocking=True,
        )
    assert second.client is not stale
    for client in (first, stale, second.client):
        client.write_gatt_char.assert_not_awaited()


async def test_ha_alarm_refuses_to_write_when_a_checked_session_is_replaced(
    hass,
    receivers,
    monkeypatch,
):
    first, first_client = await receivers("MXRN")
    second, second_client = await receivers("MXRN")
    _, layout = wire_inputs.case("rmcontrol:2141:MXRN")

    async def replace_before_last_check(_alarm):
        first_client.services = FakeServices(layout)

    monkeypatch.setattr(second.controller, "prepare_alarm_capability", replace_before_last_check)
    with raises_key("bed_changed", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": ["beds"],
                "enabled": True,
                "time": "04:30:00",
                "wake_action": "tv",
                "slot": 5,
                "weekdays": ["monday"],
            },
            blocking=True,
        )
    first_client.write_gatt_char.assert_not_awaited()
    second_client.write_gatt_char.assert_not_awaited()
    assert first.controller.command_capability_session is None


@pytest.mark.parametrize("header", ["6e200f", "6e0f20"])
async def test_alarm_reply_redacted_in_raw_ble_capture(hass, header):
    runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF", capture_duration=0)
    _, layout = wire_inputs.case("rmcontrol:2141:T5RN:w1-n1")
    runner._client = _client(layout)
    alarm = bytes.fromhex(header + "0501020501061e0001a0b121")
    # Subscription can begin partway through an alarm reply.
    parts = (alarm[6:], alarm[:3], alarm[3:8], alarm[8:], bytes.fromhex("6e0e00037f"))
    for part in parts:
        await runner._handle_notification(_W1_RX, part)
    assert [row.data_hex for row in runner._notifications] == [REDACTED] * 4 + [parts[-1].hex()]
    assert list(runner._notification_payloads[_W1_RX]) == [
        *(bytes(len(part)) for part in parts[:-1]),
        parts[-1],
    ]


@pytest.mark.parametrize("header", ["6e200f", "6e0f20"])
@pytest.mark.parametrize(
    ("service_uuid", "name", "mixed"),
    [
        pytest.param(_W1, None, False, id="fee9"),
        pytest.param(_N1, "MXRN123456", False, id="named-nordic"),
        pytest.param("0000ffe0-0000-1000-8000-00805f9b34fb", "MXRN123456", False, id="named-ffe0"),
        pytest.param(_N1, None, False, id="anonymous-nordic"),
        pytest.param("0000ffe0-0000-1000-8000-00805f9b34fb", None, False, id="anonymous-ffe0"),
        pytest.param("0000e0ff-3c17-d293-8e48-14fe2e4da212", None, False, id="anonymous-w5"),
        pytest.param(_N1, None, True, id="anonymous-fee9-write-nordic-notify"),
    ],
)
async def test_raw_address_support_bundle_hides_alarm_tail(
    hass, monkeypatch, header, service_uuid, name, mixed
):
    # A property-based subscription can select a UUID absent from the app's transport table.
    vendor_notify = "6f25ed96-4bee-43c0-9a89-4c6b486a0aa3"
    battery_service = "0000180f-0000-1000-8000-00805f9b34fb"
    battery_level = "00002a19-0000-1000-8000-00805f9b34fb"
    layout = {
        "services": {service_uuid: [vendor_notify], battery_service: [battery_level]},
        "properties": {uuid: ["notify"] for uuid in (vendor_notify, battery_level)},
    }
    if mixed:
        layout["services"][_W1] = [_W1_TX]
        layout["properties"][_W1_TX] = ["write"]
    client = _client(layout)
    client.disconnect = AsyncMock()
    alarm = bytes.fromhex(header + "0501020401072a0091c9caff")
    clock = bytes.fromhex("6e09010078")
    public = clock + bytes.fromhex("6e0e00037f")
    level = b"\x4e"

    async def connect(runner):
        assert runner.coordinator is None
        runner._client = client
        runner._selected_ble_device = BLEDevice(runner.address, name, {})

    def start_notify(characteristic, receive):
        if characteristic.uuid == vendor_notify:
            packets = (alarm[6:], clock, alarm[:3], alarm[3:], public)
        else:
            packets = (level,)
            # The queued callbacks can run after the backend clears the service table.
            client.services = None
        for packet in packets:
            receive(characteristic, bytearray(packet))

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    client.start_notify.side_effect = start_notify
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )

    assert [(row["characteristic"], row["data_hex"]) for row in bundle["notifications"]] == [
        (vendor_notify, REDACTED),
        (vendor_notify, clock.hex()),
        (vendor_notify, REDACTED if name or service_uuid == _W1 else alarm[:3].hex()),
        (vendor_notify, REDACTED),
        (vendor_notify, public.hex()),
        (battery_level, level.hex()),
    ]


@pytest.mark.parametrize(("field", "value"), [(0, 0), (0, 8), (1, 0), (2, 24), (3, 60), (4, 36)])
def test_initial_alarm_body_rejects_invalid_fields_with_correct_checksum(field, value):
    body = bytearray.fromhex("0401072a0091c9ca")
    body[field] = value
    packet = richmat.frame(0x6E, 15, 0x20, 5, 1, 2, *body)
    privacy = richmat.PrivateRecordFilter(check_initial_alarm_body=True)
    assert not privacy.feed(packet[6:])


def test_initial_alarm_body_rejects_bad_checksum_and_inexact_boundary():
    body = bytes.fromhex("0401072a0091c9caff")
    for invalid in (body[:-1], body[:-1] + b"\xfe", body + b"\x00", b"\x01" + body):
        privacy = richmat.PrivateRecordFilter(check_initial_alarm_body=True)
        assert not privacy.feed(invalid, fragmented=False)


def test_interrupted_initial_alarm_preserves_complete_public_records():
    privacy = richmat.PrivateRecordFilter(check_initial_alarm_body=True)
    assert privacy.feed(b"\x04")
    assert not privacy.feed(bytes.fromhex("6e09010078"))


def test_interrupted_countdown_preserves_next_public_status():
    privacy = richmat.PrivateRecordFilter(check_alarm_commands=True)
    assert privacy.feed(bytes.fromhex("6e0565"))
    assert not privacy.feed(bytes.fromhex("6e09010078"))


def test_initial_alarm_body_is_only_checked_before_other_payloads():
    body = bytes.fromhex("0401072a0091c9caff")
    privacy = richmat.PrivateRecordFilter(check_initial_alarm_body=True)
    assert not privacy.feed(b"")
    assert privacy.feed(body)
    assert not privacy.feed(body)
    assert not privacy.feed(bytes.fromhex("6e09010078"))


async def test_raw_capture_preserves_identical_bytes_from_an_unrelated_service(hass):
    runner = BLEDiagnosticRunner(hass, "AA:BB:CC:DD:EE:FF", capture_duration=0)
    service = "99335ed3-d2b3-4cda-adc8-e2e26d29f352"
    notifier = "0d11d1bd-7ac2-489b-b20c-542363bf4cf8"
    runner._client = _client(
        {"services": {service: [notifier]}, "properties": {notifier: ["notify"]}}
    )
    data = bytes.fromhex("0401072a0091c9caff")
    await runner._handle_notification(notifier, data)
    assert [row.data_hex for row in runner._notifications] == [data.hex()]


@pytest.mark.parametrize("split", range(8))
async def test_raw_genesis_capture_preserves_valid_public_component_test_reports(
    hass, monkeypatch, split
):
    client = _client({"services": {_W1: [_W1_RX]}, "properties": {_W1_RX: ["notify"]}})
    client.disconnect = AsyncMock()
    public = "6e21000202010195"
    invalid = "6e21000202010194"
    clock = "6e09010078"
    coalesced = clock + public

    async def connect(runner):
        runner._client = client
        runner._selected_ble_device = BLEDevice(runner.address, "Y6RM123456", {})

    def subscribe(char, receive):
        packets = (
            (public, invalid, coalesced)
            if split == 0
            else (
                clock + public[: split * 2],
                public[split * 2 :] + clock,
                invalid[: split * 2],
                invalid[split * 2 :],
                coalesced,
            )
        )
        for payload in packets:
            receive(char, bytearray.fromhex(payload))

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    client.start_notify.side_effect = subscribe
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )
    expected = (
        [clock, public, clock, REDACTED, REDACTED, coalesced]
        if split
        else [
            public,
            REDACTED,
            coalesced,
        ]
    )
    assert [row["data_hex"] for row in bundle["notifications"]] == expected


@pytest.mark.parametrize("status_cut", range(1, 5))
@pytest.mark.parametrize("report_cut", range(9))
async def test_raw_genesis_capture_recovers_report_after_split_public_status(
    hass, monkeypatch, status_cut, report_cut
):
    client = _client({"services": {_W1: [_W1_RX]}, "properties": {_W1_RX: ["notify"]}})
    client.disconnect = AsyncMock()
    status = bytes.fromhex("6e09010078")
    report = bytes.fromhex("6e21000202010195")
    light = bytes.fromhex("6e0e00037f")

    async def connect(runner):
        runner._client = client
        runner._selected_ble_device = BLEDevice(runner.address, "Y6RM123456", {})

    def subscribe(char, receive):
        for packet in (
            status[:status_cut],
            status[status_cut:] + report[:report_cut],
            report[report_cut:],
            light,
        ):
            if packet:
                receive(char, bytearray(packet))

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    client.start_notify.side_effect = subscribe
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )
    assert [row["data_hex"] for row in bundle["notifications"]] == [
        REDACTED,
        REDACTED,
        report.hex(),
        light.hex(),
    ]


async def test_controller_parses_alarm_without_logging_private_fragments(hass, receivers, caplog):
    coordinator, client = await receivers("MXRN")
    char, notify = client.start_notify.await_args.args
    parts = [bytes.fromhex("6e0f200501"), bytes.fromhex("020501061e0001a0b121")]
    with caplog.at_level(logging.DEBUG, logger="custom_components.adjustable_bed.beds.base"):
        for part in parts:
            notify(char, bytearray(part))
    assert not any(part.hex() in caplog.text for part in parts)
    assert "10 bytes" in caplog.text
    assert coordinator.controller.protocol_diagnostics["last_received_alarm_records"][5][
        "extra"
    ] == (
        0xA0,
        0xB1,
    )


@pytest.mark.parametrize(("current", "header"), [(False, "6e200f"), (True, "6e0f20")])
async def test_shared_capture_seeds_all_alarm_split_boundaries(hass, receivers, current, header):
    coordinator, client = await receivers("MXRN", current=current)
    char, notify = client.start_notify.await_args.args
    alarm = bytes.fromhex(header + "0501020501061e0001a0b121")
    clock = bytes.fromhex("6e09010078")
    orphan = bytes.fromhex("040d00f1")

    for boundary in range(1, len(alarm)):
        notify(char, bytearray(alarm[:boundary]))
        capture = BLEDiagnosticRunner(hass, coordinator.address, coordinator=coordinator)
        capture._client = client
        capture._using_coordinator_connection = True
        await capture._subscribe_to_notifications([])
        try:
            notify(char, bytearray(alarm[boundary:]))
            notify(char, bytearray(orphan))
            notify(char, bytearray(clock))
            await asyncio.gather(*capture._background_tasks)
        finally:
            await capture._unsubscribe_from_notifications([])
        assert [row.data_hex for row in capture._notifications] == [
            REDACTED,
            REDACTED,
            clock.hex(),
        ]
        (saved,) = capture._notification_payloads.values()
        assert list(saved) == [bytes(len(alarm) - boundary), bytes(len(orphan)), clock]


async def test_support_and_config_diagnostics_redact_decoded_alarm(hass, receivers, monkeypatch):
    coordinator, client = await receivers("MXRN")
    char, notify = client.start_notify.await_args.args
    head = bytes.fromhex("6e0f20050102")
    tail = bytes.fromhex("0501061e0001a0b121")
    clock = bytes.fromhex("6e09010078")
    saved = bytes.fromhex("6e07010177")

    async def capture(runner):
        notify(char, bytearray(head))
        runner._client = client
        runner._using_coordinator_connection = True
        await runner._subscribe_to_notifications([])
        try:
            notify(char, bytearray(tail))
            notify(char, bytearray(saved))
            notify(char, bytearray(clock))
            await asyncio.gather(*runner._background_tasks)
        finally:
            await runner._unsubscribe_from_notifications([])
        return DiagnosticReport(
            metadata={},
            device={"address": coordinator.address},
            advertisement={},
            advertisements_by_source=[],
            detection={},
            gatt_services=[],
            gatt_summary={},
            device_information={},
            notifications=[asdict(row) for row in runner._notifications],
            notification_summary={},
            adapter_details={},
            connection_history={},
            connection_attempt_details=[],
            command_trace=[],
            errors=[],
        )

    monkeypatch.setattr(BLEDiagnosticRunner, "run_diagnostics", capture)
    bundle = await generate_support_bundle(
        hass,
        address=coordinator.address,
        capture_duration=0,
        include_logs=False,
        coordinator=coordinator,
        entry=coordinator.entry,
    )
    assert [row["data_hex"] for row in bundle["notifications"]] == [
        REDACTED,
        REDACTED,
        clock.hex(),
    ]
    config = await async_get_config_entry_diagnostics(hass, coordinator.entry)
    internal = coordinator.controller.protocol_diagnostics
    assert internal["last_received_alarm_records"][5]["extra"] == (0xA0, 0xB1)
    for report in (bundle, config):
        exported = report["controller"]["protocol_state"]
        assert exported["last_received_alarm_records"] == REDACTED
        assert exported["state"]["rmcontrol_capability_alarm"] is True
        assert exported["state"]["rmcontrol_single_alarm_result"] == REDACTED
        keys = [key for key in internal["state"] if key.startswith("rmcontrol_repeat_alarm_")]
        assert len(keys) == 7
        assert all(exported["state"][key] == REDACTED for key in keys)


@pytest.mark.parametrize("mode", ["raw", "legacy", "current"])
@pytest.mark.parametrize(
    ("command_role", "packet", "expected"),
    [
        (False, "0401072a0091c9caff", REDACTED),
        (True, "6e056500d8", REDACTED),
        (False, "6e09010078", "6e09010078"),
    ],
)
async def test_support_bundle_rmcontrol_gatt_readbacks(
    hass, receivers, monkeypatch, mode, command_role, packet, expected
):
    if mode == "raw":
        coordinator = None
        _, layout = wire_inputs.case("rmcontrol:2141:MXRN")
        client = _client(layout)
        client.disconnect = AsyncMock()

        async def connect(runner):
            runner._client = client

        monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    else:
        coordinator, client = await receivers("MXRN", current=mode == "current")

    role = "write" if command_role else "notify"
    char = next(
        char for char in client.services.characteristics.values() if role in char.properties
    )
    char.properties.append("read")
    client.read_gatt_char = AsyncMock(return_value=bytes.fromhex(packet))
    bundle = await generate_support_bundle(
        hass,
        address=coordinator.address if coordinator is not None else "AA:BB:CC:DD:EE:FF",
        coordinator=coordinator,
        entry=coordinator.entry if coordinator is not None else None,
        capture_duration=0,
        include_logs=False,
    )

    row = next(
        row for row in bundle["gatt_services"][0]["characteristics"] if row["uuid"] == char.uuid
    )
    client.read_gatt_char.assert_awaited_once()
    assert row["read_error"] is None
    assert row["read_result"]["hex"] == expected


@pytest.mark.parametrize(
    ("packet", "private"),
    [
        ("0300071e10835e", True),
        ("0502061e7f014e", True),
        ("0502061e7f014d", False),
        ("0401072a0091c9caff", True),
        ("0401072a0091c9caff6e0901", True),
        ("0401072a0091c9cafe", False),
        ("6e0c2008020101020304ffae", True),
        ("6e200c08020101020304ffae", True),
        ("6e0c2008020101020304ffad", False),
        ("6e056500d8", True),
        ("6e05200093", True),
        ("6e060045b9", True),
        ("6e056500d86e060045b9", True),
        ("6e090100786e0c2008020101020304ffae", True),
        ("6e056501d9", False),
        ("6e0c200802010102", False),
        ("6e09010078", False),
        (richmat.frame(0x6E, 12, 0x20, 0x04, 0x01, 0x02, 0x6E, 5, 0x65, 0, 0xD8).hex(), False),
    ],
)
async def test_raw_mixed_transport_readbacks_use_frame_evidence(hass, monkeypatch, packet, private):
    client = _client(
        {
            "services": {_W1: [_W1_TX], _N1: [_N1_RX]},
            "properties": {_W1_TX: ["write"], _N1_RX: ["notify", "read"]},
        }
    )
    client.disconnect = AsyncMock()
    client.read_gatt_char = AsyncMock(return_value=bytes.fromhex(packet))

    async def connect(runner):
        runner._client = client

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )
    [row] = next(service for service in bundle["gatt_services"] if service["uuid"] == _N1)[
        "characteristics"
    ]
    client.read_gatt_char.assert_awaited_once()
    assert row["read_error"] is None
    assert row["read_result"]["hex"] == (REDACTED if private else packet)


@pytest.mark.parametrize("coalesced_body", [False, True])
async def test_raw_mixed_transport_notifications_redact_valid_private_frames(
    hass, monkeypatch, coalesced_body
):
    other_service = "99335ed3-d2b3-4cda-adc8-e2e26d29f352"
    other_notify = "0d11d1bd-7ac2-489b-b20c-542363bf4cf8"
    client = _client(
        {
            "services": {_W1: [_W1_TX], _N1: [_N1_RX], other_service: [other_notify]},
            "properties": {_W1_TX: ["write"], _N1_RX: ["notify"], other_notify: ["notify"]},
        }
    )
    client.disconnect = AsyncMock()
    body = "0401072a0091c9caff"
    epoch = "6e0c2008020101020304ffae"
    calendar = "6e200d080301380c1d042d063f"
    countdown = "6e056500d86e060045b9"
    clock = "6e09010078"
    if coalesced_body:
        body += clock
    bad_epoch = "6e0c2008020101020304ffad"
    nested = richmat.frame(0x6E, 12, 0x20, 0x04, 0x01, 0x02, 0x6E, 5, 0x65, 0, 0xD8).hex()

    async def connect(runner):
        runner._client = client

    def subscribe(char, receive):
        packets = (
            (
                body,
                epoch,
                calendar,
                countdown,
                clock + epoch,
                # The middle of this clock command is also a valid short record.
                "6e0c20080201",
                "6e90030102",
                "a9",
                clock,
                bad_epoch,
                nested,
            )
            if char.uuid == _N1_RX
            else (countdown,)
        )
        for packet in packets:
            receive(char, bytearray.fromhex(packet))

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    client.start_notify.side_effect = subscribe
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )
    assert [
        row["data_hex"] for row in bundle["notifications"] if row["characteristic"] == _N1_RX
    ] == [
        *([REDACTED] * 8),
        clock,
        bad_epoch,
        nested,
    ]
    assert [
        row["data_hex"] for row in bundle["notifications"] if row["characteristic"] == other_notify
    ] == [countdown]


_OPENING_ALARMS = (
    pytest.param("6e0d200501020502061e7f014e", id="standard"),
    pytest.param("6e200d0501020501061e0001ce", id="extended-without-trailer"),
    pytest.param("6e0f200501020501061e0001a0b121", id="extended-with-trailer"),
    pytest.param("6e200f0501020501061e0001ce009e", id="extended-with-valid-short-prefix"),
)


def _packet_partitions(data: bytes) -> Iterator[tuple[bytes, ...]]:
    """Split at each subset of the boundaries between bytes."""
    for mask in range(1 << (len(data) - 1)):
        cuts = [i for i in range(1, len(data)) if mask & (1 << (i - 1))]
        yield tuple(
            data[start:end] for start, end in zip([0, *cuts], [*cuts, len(data)], strict=True)
        )


@pytest.mark.parametrize("alarm", _OPENING_ALARMS)
def test_opening_alarm_privacy_across_every_fragmentation(alarm):
    status = bytes.fromhex("6e09010078")
    for packets in _packet_partitions(bytes.fromhex(alarm)[6:]):
        privacy = richmat.PrivateRecordFilter(check_initial_alarm_body=True)
        for packet in packets:
            assert privacy.feed(packet), packets
        assert not privacy.feed(status), packets


def test_genesis_report_assembly_across_every_fragmentation():
    status = bytes.fromhex("6e09010078")
    report = bytes.fromhex("6e21000202010195")
    for packets in _packet_partitions(status + report):
        privacy = richmat.PrivateRecordFilter(hide_unknown_fragments=True)
        visible = [
            assembled
            for packet in packets
            for assembled in privacy.assemble_genesis(packet)
            if not privacy.feed(assembled)
        ]
        assert any(report in packet for packet in visible), packets


@pytest.mark.parametrize("alarm", _OPENING_ALARMS)
@pytest.mark.parametrize("status_cut", range(6))
async def test_raw_mixed_capture_hides_all_opening_alarm_body_splits(
    hass, monkeypatch, alarm, status_cut
):
    body = bytes.fromhex(alarm)[6:]
    assert richmat.is_valid(bytes.fromhex(alarm))
    status = bytes.fromhex("6e09010078")
    light = bytes.fromhex("6e0e00037f")

    async def connect(runner):
        runner._client = client

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    for cut in range(len(body)):
        client = _client(
            {
                "services": {_W1: [_W1_TX], _N1: [_N1_RX]},
                "properties": {_W1_TX: ["write"], _N1_RX: ["notify"]},
            }
        )
        client.disconnect = AsyncMock()
        private_packets = tuple(filter(None, (body[:cut], body[cut:] + status[:status_cut])))
        public_packets = tuple(filter(None, (status[status_cut:], light)))

        def subscribe(char, receive, packets=(*private_packets, *public_packets)):
            for packet in packets:
                receive(char, bytearray(packet))

        client.start_notify.side_effect = subscribe
        bundle = await generate_support_bundle(
            hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
        )
        assert [row["data_hex"] for row in bundle["notifications"]] == [
            *([REDACTED] * len(private_packets)),
            *(packet.hex() for packet in public_packets),
        ], (cut, status_cut)


@pytest.mark.parametrize("start_with_alarm_body", [False, True])
@pytest.mark.parametrize(
    ("secret", "secret_cut"),
    [
        ("6e0c2008020101020304ffae", 8),
        ("6e200d080301380c1d042d063f", 8),
        ("6e056500d86e060045b9", 4),
    ],
)
@pytest.mark.parametrize(
    ("split", "split_private"), [(1, False), (2, False), (3, False), (4, False), (3, True)]
)
async def test_raw_mixed_capture_consumes_public_prefix_before_private_records(
    hass, monkeypatch, start_with_alarm_body, secret, secret_cut, split, split_private
):
    client = _client(
        {
            "services": {_W1: [_W1_TX], _N1: [_N1_RX]},
            "properties": {_W1_TX: ["write"], _N1_RX: ["notify"]},
        }
    )
    client.disconnect = AsyncMock()
    clock = "6e09010078"
    light = "6e0e00037f"
    first = ("0401072a0091c9caff" if start_with_alarm_body else "") + clock[: split * 2]
    middle = clock[split * 2 :] + secret + light
    private_packets = (middle,)
    if split_private:
        cut = (5 - split + secret_cut) * 2
        private_packets = (middle[:cut], middle[cut:])

    async def connect(runner):
        runner._client = client

    def subscribe(char, receive):
        for packet in (first, *private_packets, light):
            receive(char, bytearray.fromhex(packet))

    monkeypatch.setattr(BLEDiagnosticRunner, "_connect", connect)
    client.start_notify.side_effect = subscribe
    bundle = await generate_support_bundle(
        hass, address="AA:BB:CC:DD:EE:FF", capture_duration=0, include_logs=False
    )
    assert [row["data_hex"] for row in bundle["notifications"]] == [
        REDACTED if start_with_alarm_body else first,
        *([REDACTED] * len(private_packets)),
        light,
    ]


@pytest.mark.parametrize("current", [False, True])
async def test_live_rmcontrol_capture_and_logs_hide_coalesced_alarm_write(
    hass, receivers, monkeypatch, caplog, current
):
    coordinator, client = await receivers("ADRM", current=current)
    char, notify = client.start_notify.await_args.args
    clock = "6e09010078"
    alarm = "6e056500d86e060045b9"
    subscribe = BLEDiagnosticRunner._subscribe_to_notifications

    async def capture(runner, services):
        await subscribe(runner, services)
        notify(char, bytearray.fromhex(alarm))
        notify(char, bytearray.fromhex(clock))

    monkeypatch.setattr(BLEDiagnosticRunner, "_subscribe_to_notifications", capture)
    with caplog.at_level(logging.DEBUG):
        bundle = await generate_support_bundle(
            hass,
            address=coordinator.address,
            coordinator=coordinator,
            entry=coordinator.entry,
            capture_duration=0,
            include_logs=False,
        )
    assert [row["data_hex"] for row in bundle["notifications"]] == [REDACTED, clock]
    assert alarm not in caplog.text


@pytest.mark.parametrize("reverse", [False, True])
async def test_factory_selects_roles_independently(hass, reverse) -> None:
    _, layout = wire_inputs.case("rmcontrol:2141:T5RN:w1-n1")
    if reverse:
        layout["services"] = dict(reversed(tuple(layout["services"].items())))
    client = _client(layout)
    coordinator = _coordinator(hass, client)
    ctrl = await create_controller(coordinator, BED_TYPE_RICHMAT, "auto", client)
    assert isinstance(ctrl, Rmcontrol2141Controller)
    await ctrl.start_notify()
    assert client.start_notify.await_args.args[0].uuid == (_N1_RX if reverse else _W1_RX)
    char, packet = client.write_gatt_char.await_args_list[0].args
    assert char.uuid == (_N1_TX if reverse else _W1_TX)
    assert packet == bytes.fromhex("6e02010071" if reverse else "00")
    assert client.write_gatt_char.await_args.kwargs["response"] is True
    await ctrl.stop_notify()


@pytest.mark.parametrize("allowed", [False, True])
async def test_factory_refuses_unknown_service_and_missing_write_role(hass, allowed) -> None:
    client = _client(
        {
            "services": {
                _W1 if allowed else "0000180f-0000-1000-8000-00805f9b34fb": [_W1_TX, _W1_RX]
            },
            "properties": {
                _W1_TX: ["write-without-response"] if allowed else ["write"],
                _W1_RX: ["notify"],
            },
        }
    )
    with pytest.raises(ValueError, match="write-with-response and notify"):
        await create_controller(_coordinator(hass, client), BED_TYPE_RICHMAT, "auto", client)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("replacement_kind", ["table", "client", "generation"])
async def test_sustain_cancel_before_first_frame_and_link_replacement(
    hass, replacement_kind
) -> None:
    _, layout = wire_inputs.case("rmcontrol:2141:T5RN")
    original, replacement = _client(layout), _client(layout)
    coordinator = _coordinator(hass, original)
    coordinator.connection_generation = 1
    ctrl = await create_controller(coordinator, BED_TYPE_RICHMAT, "auto", original)
    await ctrl.start_notify()
    original.write_gatt_char.reset_mock()
    # The cancel event is already ready when a queued hold reaches the controller.
    coordinator.cancel_command.set()
    await ctrl.move_head_up()
    original.write_gatt_char.assert_not_awaited()
    coordinator.cancel_command.clear()

    async def replace_link(*_args, **_kwargs):
        if replacement_kind == "client":
            coordinator.client = replacement
        elif replacement_kind == "table":
            original.services = replacement.services
        else:
            coordinator.connection_generation += 1

    original.write_gatt_char.side_effect = replace_link
    with pytest.raises(ConnectionError, match="previous BLE connection"):
        await ctrl.move_head_up()
    original.write_gatt_char.assert_awaited_once()
    assert original.write_gatt_char.await_args.args[1] == bytes.fromhex("6e01240295")
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("new_client", [False, True])
async def test_legacy_rmcontrol_release_stays_on_origin(hass, receivers, new_client) -> None:
    coordinator, original = await receivers("A0RM", current=False)
    _, layout = wire_inputs.case("rmcontrol:2141:A0RM")
    replacement = _client(layout)
    replacement.disconnect = AsyncMock()

    async def replace_link(*_args, **_kwargs):
        if new_client:
            coordinator._client = replacement
        else:
            original.services = replacement.services

    original.write_gatt_char.side_effect = replace_link
    with pytest.raises(ConnectionError):
        await coordinator.controller.move_head_up()

    original.write_gatt_char.assert_awaited_once()
    assert original.write_gatt_char.await_args.args[1] == bytes.fromhex("6e01012494")
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("product", "actions"),
    [
        (
            "ADRM",
            {
                "tv": 0x58,
                "zero_g": 0x45,
                "anti_snore": 0x46,
                "lounge": 0x59,
                "head_massage": 0x4C,
                "foot_massage": 0x4E,
            },
        ),
        (
            "MXRN",
            {
                "reading": 0xF2,
                "zero_g": 0x45,
                "tv": 0x58,
                "get_up": 0x3D,
                "lounge": 0x59,
                "flat_reset": 0x31,
                "yoga": 0x6B,
                "memory_1": 0x2E,
                "memory_2": 0x2F,
            },
        ),
    ],
)
async def test_each_product_wake_action_reaches_the_shared_service(
    hass, monkeypatch, receivers, product, actions
) -> None:
    now = datetime(2026, 12, 29, 4, 0, tzinfo=UTC)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.rmcontrol.controller.dt_util.now",
        lambda: now,
    )
    _, client = await receivers(product)
    for name, opcode in actions.items():
        client.write_gatt_char.reset_mock()
        alarm = {"enabled": True, "time": "04:30:00", "wake_action": name}
        if product == "MXRN":
            alarm.update({"slot": 5, "weekdays": ["monday"]})
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": ["bed"], **alarm}, blocking=True
        )
        packets = [call.args[1] for call in client.write_gatt_char.await_args_list]
        if product == "MXRN":
            prefix = bytes.fromhex("6e0d200501010500041e")
            body = prefix + bytes((opcode, 0x81))
            assert packets == [body + bytes((sum(body) % 256,)), bytes.fromhex("6e0820050100009c")]
        else:
            assert packets == [
                bytes.fromhex("6e051e0091"),
                bytes((0x6E, 6, 0, opcode, (0x74 + opcode) % 256)),
            ]


@pytest.mark.parametrize("instant", [0, 1])
def test_full_clock_alarm_gesture_and_report_examples(instant: int) -> None:
    snapshot = wire_store.load(family="rmcontrol")

    def case(product: str):
        result = snapshot["scenarios"]["rmcontrol:2141:" + product]
        wire_store.require_full(result, snapshot)
        return wire_contract.timeline(result, snapshot["chars"], instant, write_ms=7)

    def packets(stream, operation: str) -> list[str]:
        return [
            op.payload.hex() for op in stream.operations if op.command == operation and op.payload
        ]

    mxrn = case("MXRN")
    assert packets(mxrn, "fault:link_loss") == ["6e01240093"]
    assert packets(mxrn, "reconnect:fault:link_loss") == [
        "6e02010071",
        ("6e0c20080201695735c4005e", "6e0c200802016a57ef0f0569")[instant],
        ("6e0d200803013801020304240d", "6e0d2008030138071002141b27")[instant],
        "6e08010077",
        "6e0a000078",
    ]
    assert packets(mxrn, "alarm:repeat") == ["6e0d20050101030007235983ab", "6e0820050100009c"]
    assert packets(mxrn, "alarm:readback") == ["6e0820050100009c"]
    assert packets(mxrn, "alarm:toggle_extended") == [
        "6e0d200501010501061e00ffcb",
        "6e0820050100009c",
    ]
    assert packets(mxrn, "alarm:delete_row") == ["6e082005020105a3", "6e0820050100009c"]
    assert any(
        key == "rmcontrol_repeat_alarm_repeat_mask" and value == 131
        for _, _, _, key, value in mxrn.published
    )
    assert any(
        key == "rmcontrol_motor_angle_angle" and value == [300, 500]
        for _, _, _, key, value in mxrn.published
    )
    assert (
        packets(mxrn, "sync_clock")
        == [
            ["6e0c20080201695735b5004f", "6e0d20080301380102030415fe"],
            ["6e0c200802016a57ef00055a", "6e0d2008030138071002140c18"],
        ][instant]
    )
    adrm = case("ADRM")
    assert (
        packets(adrm, "sync_clock")
        == [
            ["6e0c20080201695735b60050", "6e0d20080301380102030416ff"],
            ["6e0c200802016a57ef01055b", "6e0d2008030138071002140d19"],
        ][instant]
    )
    assert packets(adrm, "alarm:once") == [("6e05000073", "6e052c009f")[instant], "6e060259cf"]
    assert packets(case("N6RN"), "alarm:allocate") == [
        "6e0820050100009c",
        "6e0d200501010200072d46011f",
        "6e0820050100009c",
    ]
    rnrn = case("RNRN")
    for option, literal in (
        ("Always On", "6e0bffff77"),
        ("30 min", "6e0b070888"),
        ("1 hr", "6e0b0e1097"),
        ("4 hr", "6e0b3840f1"),
        ("8 hr", "6e0b708069"),
    ):
        assert packets(rnrn, "light_timer_" + option) == [literal]
    for model, short, long in (("T5RN", "6e014c02bd", "6e015e02cf"), ("T5RN:w1-n1", "4c", "5e")):
        t5rn = case(model)
        assert packets(t5rn, "massage_off") == [long]
        suffix = "itemmassagemodealloff_12_short"
        assert [op.payload.hex() for op in t5rn.operations if op.command.endswith(suffix)] == [
            short
        ]
        up, stop = ("24", "6e") if model.endswith("w1-n1") else ("6e01240295", "6e016e02df")
        assert packets(t5rn, "timed:head:100") == [up, stop]
        assert packets(t5rn, "timed:head:200") == [up, up, stop]


def _writes(client) -> list[str]:
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def _emit(client, frame: str) -> None:
    char, notify = client.start_notify.await_args.args
    notify(char, bytearray.fromhex(frame))


async def _waiting_write(controller, monkeypatch, frame, action, while_waiting):
    """Deliver a notification while the actual write is waiting for the GATT lock."""
    waiting = asyncio.Event()
    original = controller._write_gatt_with_retry

    async def write(uuid, payload, **kwargs):
        if payload.hex() == frame:
            waiting.set()
        await original(uuid, payload, **kwargs)

    monkeypatch.setattr(controller, "_write_gatt_with_retry", write)
    async with asyncio.TaskGroup() as tasks, controller._ble_lock:
        tasks.create_task(action())
        async with asyncio.timeout(2):
            await waiting.wait()
        while_waiting()


@pytest.mark.parametrize(
    ("product", "stop"),
    [("FWRM", "6e016e00dd"), ("WFRM", "6e")],
)
async def test_current_desks_keep_desk_traffic_separate(hass, receivers, product, stop):
    from custom_components.adjustable_bed.beds.richmat_app.catalog import PRODUCTS

    # Richmat App 4.2's restored selectors have no desk motor or preset list.
    assert all(
        not version["motors"] and not version["presets"]
        for version in PRODUCTS[product]["versions"].values()
    )
    coordinator, client = await receivers(
        product,
        replies=("6e94000000000006320c460300073ed4",),
    )
    assert coordinator.controller_state[DESK_HEIGHT] == 76.2
    assert coordinator.controller.static_traits.kind is DeviceKind.DESK
    assert not coordinator.controller.supports_single_address_pairing
    assert not coordinator.controller.supports_motor_control
    select = next(e for e in _select_entities_for(hass, coordinator) if e.options == ["cm", "inch"])
    number = next(e for e in _number_entities_for(hass, coordinator) if e.native_min_value == 65)
    await select.async_select_option("inch")
    await number.async_set_native_value(95.5)
    assert _writes(client) == ["6e91000100", "6e88093736"]
    _emit(client, "6e900001023233")
    assert coordinator.controller_state[DESK_HEIGHT] == 63.5

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": ["bed"], "control": "desk_up", "duration": 0.1},
            blocking=True,
        )
    assert _writes(client) == ["6e01000170", stop]
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        "hold_control",
        {"device_id": ["bed"], "control": "desk_memory_3", "duration": 0.1},
        blocking=True,
    )
    assert _writes(client) == ["6e0100107f"]


@pytest.mark.parametrize("product", ["FWRM", "WFRM"])
async def test_desk_rechecks_height_bounds_at_submission(hass, receivers, monkeypatch, product):
    coordinator, client = await receivers(product, replies=("6e94000000000006320c460300073ed4",))
    height = next(e for e in _number_entities_for(hass, coordinator) if e.native_min_value == 65)

    async def write_height():
        with pytest.raises(ServiceValidationError):
            await height.async_set_native_value(120)

    await _waiting_write(
        coordinator.controller,
        monkeypatch,
        "6e880c0002",
        write_height,
        lambda: _emit(client, "6e94000000000006320a000300073e8c"),
    )
    assert _writes(client) == []


async def test_speaker_rechecks_playback_at_submission(hass, receivers, monkeypatch):
    coordinator, client = await receivers("RNRN", replies=("6e09200901020200a5",))
    (speaker,) = _media_player_entities_for(hass, coordinator)
    await _waiting_write(
        coordinator.controller,
        monkeypatch,
        "6e01d70147",
        speaker.async_media_play,
        lambda: _emit(client, "6e09200901020201a6"),
    )
    assert _writes(client) == []


async def test_truncated_speaker_reply_cannot_send_a_play_toggle(hass, receivers):
    coordinator, client = await receivers("RNRN", replies=("6e09200901020201a6",))
    (speaker,) = _media_player_entities_for(hass, coordinator)
    _emit(client, "6e082009010200a2")
    await speaker.async_media_play()
    assert _writes(client) == []


@pytest.mark.parametrize(
    ("domain", "branch", "body"),
    [
        (7, 2, (0,)),
        (9, 2, (2,)),
        (9, 3, (0,)),
        (9, 4, (0,)),
        (14, 1, (0,)),
        (16, 1, (0,)),
        (16, 2, (0, 0)),
        (17, 2, (1, 0)),
        (17, 3, (1, 0)),
        (17, 5, ()),
    ],
)
def test_short_current_reports_cannot_use_checksum_as_data(domain, branch, body):
    packet = richmat.record_len_20(domain, branch, 2, body)
    assert Notifications2141().feed(packet) == ()


@pytest.mark.parametrize("product", ["A0RM", "FWRM", "WFRM"])
async def test_desk_factory_preloads_its_controller_on_executor(receivers, monkeypatch, product):
    original = BuildContext.preload
    requested = []

    async def preload(ctx, module):
        requested.append(module)
        await original(ctx, module)

    monkeypatch.setattr(BuildContext, "preload", preload)
    await receivers(product)
    assert ("rmcontrol.desk" in requested) == (product != "A0RM")


async def test_speaker_reported_controls_survive_reconnect(hass, receivers):
    coordinator, client = await receivers("RNRN", replies=("6e09200901020201a6",))
    (speaker,) = _media_player_entities_for(hass, coordinator)
    client.is_connected = False
    await speaker.async_media_next_track()
    with raises_key("speaker_playback_unknown"):
        await speaker.async_media_pause()
    await speaker.async_media_play_pause()
    assert coordinator.client is not client
    assert _writes(coordinator.client) == ["6e01d30143", "6e016e01de", "6e01d70147", "6e016e01de"]


@pytest.mark.parametrize(("restored", "first", "packet"), [
    (None, (255, 255, 255), "6e0cffff786e0dffff79"),
    ((1, 2, 3), (1, 2, 3), "6e0cff017a6e0d020380"),
])
async def test_strip_without_power_key_remembers_turn_on_color(hass, receivers, restored, first, packet):
    coordinator, client = await receivers("A0RM")
    (light,) = _light_entities_for(hass, coordinator)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    last = State("light.bed", "on", {"rgb_color": restored}) if restored else None
    light.async_get_last_state = AsyncMock(return_value=last)
    await light.async_added_to_hass()
    await light.async_turn_on()
    assert light.is_on and light.rgb_color == first
    char, notify = client.start_notify.await_args.args
    notify(char, bytearray.fromhex("6e0b20040103001234563d"))
    assert light.rgb_color == (18, 52, 86)
    await light.async_turn_on()
    await light.async_turn_on(rgb_color=(11, 20, 31))
    await light.async_turn_off()
    await light.async_turn_on()
    assert light.is_on and light.rgb_color == (11, 20, 31)
    assert _writes(client) == [
        packet, "6e0cff128b6e0d345605", "6e0cff0b846e0d141fae", "6e017500e4", "6e0cff0b846e0d141fae",
    ]
    client.is_connected = False
    await light.async_turn_on()
    assert coordinator.client is not client
    assert _writes(coordinator.client) == ["6e0cff0b846e0d141fae"]
    await light.async_will_remove_from_hass()


@pytest.mark.parametrize("reported", [False, True])
async def test_strip_without_power_key_restores_color_while_off(hass, receivers, reported):
    coordinator, client = await receivers("A0RM")
    cache = restore_state.async_get(hass)

    async def add_strip():
        (light,) = _light_entities_for(hass, coordinator)
        light.hass = hass
        light.entity_id = "light.bed"
        light.async_write_ha_state = MagicMock()
        cache.async_restore_entity_added(light)
        await light.async_added_to_hass()
        return light

    original = await add_strip()
    await original.async_turn_on(rgb_color=(11, 20, 31))
    await original.async_turn_off()
    off = State(original.entity_id, original.state, original.state_attributes)
    assert off.state == "off" and off.attributes.get("rgb_color") is None
    await original.async_will_remove_from_hass()
    cache.async_restore_entity_removed(original.entity_id, off, original.extra_restore_state_data)
    client.is_connected = False
    await coordinator.async_ensure_connected()
    if reported:
        char, notify = coordinator.client.start_notify.await_args.args
        notify(char, bytearray.fromhex("6e0b20040103001234563d"))
    restored = await add_strip()
    coordinator.client.is_connected = False
    await restored.async_turn_on()
    expected = "6e0cff128b6e0d345605" if reported else "6e0cff0b846e0d141fae"
    assert _writes(coordinator.client) == [expected]
    await restored.async_will_remove_from_hass()
    cache.async_restore_entity_removed(restored.entity_id, None, None)


@pytest.mark.parametrize("product", ["RNRN", "RNRN:split_head", "LCRN", "PARN", "V9RM:split_head"])
async def test_eight_color_panel_reaches_every_exact_color(hass, receivers, product):
    coordinator, client = await receivers(product)
    chooser = next(
        e
        for e in _select_entities_for(hass, coordinator)
        if e.unique_id.endswith("_rmcontrol_light_color")
    )
    vectors = {
        "yellow": "6e0cffff786e0dff007a",
        "green": "6e0cff00796e0dff007a",
        "azure": "6e0cff00796e0d7ffff9",
        "blue": "6e0cff00796e0d00ff7a",
        "violet": "6e0cff8b046e0d00ff7a",
        "white": "6e0cffff786e0dffff79",
        "red": "6e0cffff786e0d00007b",
        "orange": "6e0cffff786e0da50020",
    }
    assert tuple(chooser.options) == tuple(vectors)
    with virtual_clock():
        for color, packet in vectors.items():
            await chooser.async_select_option(color)
            assert _writes(client)[-1] == packet


async def test_repeat_alarm_list_uses_reported_row_identity(hass, receivers):
    coordinator, client = await receivers("MXRN")

    def record(kind, hour, trailer):
        body = bytes((0x6E, 14, 0x20, 5, 1, kind, 5, 1, hour, 30, 127, 254, trailer))
        return (body + bytes((sum(body) & 255,))).hex()

    _emit(client, record(3, 7, 3))
    assert coordinator.controller_state.get("rmcontrol_repeat_alarm_count") is None
    _emit(client, record(2, 6, 1))
    _emit(client, record(2, 6, 1))
    _emit(client, record(2, 6, 2))
    assert coordinator.controller_state["rmcontrol_repeat_alarm_count"] == 2
    _emit(client, record(3, 7, 3))
    assert [row["time"] for row in coordinator.controller_state["rmcontrol_repeat_alarm_rows"]] == [
        "07:30",
        "06:30",
    ]

    async def call(operation, **kwargs):
        return await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {"device_id": ["bed"], "operation": operation, "slot": 5, **kwargs},
            blocking=True,
        )

    with raises_key("rmcontrol_alarm_occurrence"):
        await call("toggle", enabled=True)
    await call("toggle", enabled=True, occurrence=2)
    assert _writes(client) == ["6e0d200501010501061e00ffcb", "6e0820050100009c"]
    assert coordinator.controller_state["rmcontrol_repeat_alarm_count"] is None


def _alarm_report(kind, slot, hour, tail):
    return richmat.record_len_20(5, 1, kind, (slot, 0, hour, 30, 0x46, 0xFF, tail)).hex()


async def test_alarm_selection_is_captured_before_module_preload(hass, receivers, monkeypatch):
    _, client = await receivers("MXRN", replies=(_alarm_report(2, 5, 6, 1),))

    async def preload(*_args):
        _emit(client, _alarm_report(3, 5, 7, 2))

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.rmcontrol.services.async_import_modules", preload
    )
    with raises_key("rmcontrol_alarm_changed"):
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {
                "device_id": ["bed"],
                "operation": "toggle",
                "slot": 5,
                "enabled": True,
            },
            blocking=True,
        )
    assert _writes(client) == []


@pytest.mark.parametrize("receipt", ["silent", "same_slot"])
async def test_repeat_alarm_delete_addresses_slot_and_refreshes_without_selecting_a_row(
    hass,
    receivers,
    receipt,
):
    coordinator, client = await receivers(
        "MXRN",
        replies=(
            _alarm_report(2, 5, 6, 1),
            _alarm_report(2, 5, 7, 2),
        ),
    )

    async def delete(**fields):
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {
                "device_id": ["bed"],
                "operation": "delete",
                "slot": 5,
                "confirm": True,
                **fields,
            },
            blocking=True,
        )

    with raises_key("rmcontrol_alarm_delete_slot"):
        await delete(occurrence=2)
    assert _writes(client) == []
    if receipt == "same_slot":
        _reply_to_alarm_list(client, _alarm_report(2, 5, 7, 2))
    await delete()
    assert _writes(client) == ["6e082005020105a3", "6e0820050100009c"]
    if receipt == "silent":
        assert coordinator.controller_state["rmcontrol_repeat_alarm_count"] is None
    else:
        assert coordinator.controller_state["rmcontrol_repeat_alarm_rows"][0]["time"] == "07:30"


@pytest.mark.parametrize("same_record", [False, True])
async def test_alarm_list_matches_last_displayed_record_across_reconnect(
    hass,
    receivers,
    monkeypatch,
    same_record,
):
    left, client = await receivers("MXRN", replies=(_alarm_report(2, 5, 6, 1),))
    right, other = await receivers("MXRN")
    other.is_connected = False
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "reconnected-alarm-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {"left": left, "right": right}, connection_mode=PAIR_CONNECTION_MODE_SEQUENTIAL
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_, **_kwargs: ([(pair, "left")], []),
    )
    client.is_connected = False
    original = left.async_ensure_connected
    refreshed = []

    async def connect(*args, **kwargs):
        result = await original(*args, **kwargs)
        if left.client and left.client is not client and not refreshed:
            refreshed.append(left.client)
            _emit(left.client, "6e09010078")
            _reply_to_alarm_list(left.client, _alarm_report(2, 5, 6 if same_record else 7, 1))
        return result

    monkeypatch.setattr(left, "async_ensure_connected", connect)

    async def toggle():
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {
                "device_id": ["bed"],
                "operation": "toggle",
                "slot": 5,
                "enabled": True,
            },
            blocking=True,
        )

    if same_record:
        await toggle()
        assert _writes(refreshed[0]) == [
            "6e0820050100009c",
            "6e0d200501010500061e46ff10",
            "6e0820050100009c",
        ]
    else:
        with raises_key("rmcontrol_alarm_changed"):
            await toggle()
        assert _writes(refreshed[0]) == ["6e0820050100009c"]
    assert not left.is_connected
    assert _writes(client) == []


async def test_repeated_slot_refuses_toggle_with_identical_wire_bytes_and_editor_save(
    hass, receivers
):
    _, client = await receivers(
        "MXRN",
        replies=(
            _alarm_report(2, 5, 6, 1),
            _alarm_report(2, 5, 6, 2),
        ),
    )
    with raises_key("rmcontrol_alarm_ambiguous_slot"):
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {
                "device_id": ["bed"],
                "operation": "toggle",
                "slot": 5,
                "occurrence": 2,
                "enabled": True,
            },
            blocking=True,
        )
    with raises_key("rmcontrol_alarm_ambiguous_slot"):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": ["bed"],
                "time": "07:30:00",
                "slot": 5,
                "enabled": True,
                "wake_action": "lounge",
            },
            blocking=True,
        )
    assert _writes(client) == []


async def test_sequential_alarm_query_collects_delayed_reply_before_disconnect(
    hass, receivers, monkeypatch
):
    left, client = await receivers("MXRN")
    right, _ = await receivers("MXRN")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "list-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {"left": left, "right": right}, connection_mode=PAIR_CONNECTION_MODE_SEQUENTIAL
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_, **_kwargs: ([(pair, "left")], []),
    )
    delivered_at = []

    async def notify():
        await asyncio.sleep(0.05)
        delivered_at.append(client.is_connected)
        _emit(client, _alarm_report(2, 5, 6, 1))

    async with asyncio.TaskGroup() as replies:

        def write(_uuid, payload, **_kwargs):
            if payload.hex() == "6e0820050100009c":
                replies.create_task(notify())

        client.write_gatt_char.side_effect = write
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {
                "device_id": ["bed"],
                "operation": "query",
            },
            blocking=True,
        )
    assert delivered_at == [True]
    assert left.controller_state["rmcontrol_repeat_alarm_count"] == 1
    assert not left.is_connected


@pytest.mark.parametrize(
    ("operation", "fields", "frame"),
    [
        ("toggle", {"enabled": True}, "6e0d200501010500061e46ff10"),
        ("delete", {"confirm": True}, "6e082005020105a3"),
    ],
)
async def test_alarm_list_rechecks_selected_row_at_submission(
    hass,
    receivers,
    monkeypatch,
    operation,
    fields,
    frame,
):
    coordinator, client = await receivers("MXRN", replies=(_alarm_report(2, 5, 6, 1),))

    async def mutate():
        with raises_key("rmcontrol_alarm_changed"):
            await hass.services.async_call(
                DOMAIN,
                "rmcontrol_alarm_list",
                {"device_id": ["bed"], "operation": operation, "slot": 5, **fields},
                blocking=True,
            )

    await _waiting_write(
        coordinator.controller,
        monkeypatch,
        frame,
        mutate,
        lambda: _emit(client, _alarm_report(3, 5, 6, 2)),
    )
    assert _writes(client) == []


@pytest.mark.parametrize("side", ["both", "left"])
async def test_alarm_list_keeps_selected_sequential_link(hass, receivers, monkeypatch, side):
    left, client = await receivers("MXRN", replies=(_alarm_report(2, 5, 6, 1),))
    right, other = await receivers("MXRN")
    other.is_connected = False
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "alarm-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        entry,
        {"left": left, "right": right},
        connection_mode=PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_, **_kwargs: ([(pair, side)], []),
    )

    async def delete():
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_alarm_list",
            {"device_id": ["bed"], "operation": "delete", "slot": 5, "confirm": True},
            blocking=True,
        )

    if side == "both":
        with raises_key("live_capabilities_sequential"):
            await delete()
        assert _writes(client) == []
    else:

        async def after_delete():
            await asyncio.sleep(0.05)
            _emit(client, _alarm_report(2, 2, 8, 0))

        async with asyncio.TaskGroup() as replies:

            def write(_uuid, payload, **_kwargs):
                if payload.hex() == "6e0820050100009c":
                    replies.create_task(after_delete())

            client.write_gatt_char.side_effect = write
            await delete()
        assert _writes(client) == ["6e082005020105a3", "6e0820050100009c"]
        assert left.controller_state["rmcontrol_repeat_alarm_rows"][0]["slot"] == 2
        assert not left.is_connected
    assert not right.is_connected
    assert _writes(other) == []


@pytest.mark.parametrize("interrupt", ["stop", "selection_changed"])
async def test_alarm_list_rechecks_all_receivers_at_submission(
    hass, receivers, monkeypatch, interrupt
):
    row = _alarm_report(2, 5, 6, 1)
    left, first = await receivers("MXRN", replies=(row,))
    right, second = await receivers("MXRN", replies=(row,))
    selected = [left, right]

    def resolve(_hass, device_ids, *_args, **_kwargs):
        return ([(bed, "both") for bed in ([right] if device_ids == ["right"] else selected)], [])

    monkeypatch.setattr("custom_components.adjustable_bed.services._resolve_sided_targets", resolve)
    waiting = asyncio.Event()
    original = left.controller._write_gatt_with_retry

    async def write(uuid, payload, **kwargs):
        if payload.hex() == "6e082005020105a3":
            waiting.set()
        await original(uuid, payload, **kwargs)

    monkeypatch.setattr(left.controller, "_write_gatt_with_retry", write)
    async with asyncio.timeout(3):
        async with left.controller.ble_lock:
            deleting = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN,
                    "rmcontrol_alarm_list",
                    {"device_id": ["both"], "operation": "delete", "slot": 5, "confirm": True},
                    blocking=True,
                )
            )
            await waiting.wait()
            if interrupt == "stop":
                await hass.services.async_call(
                    DOMAIN, "stop_all", {"device_id": ["right"]}, blocking=True
                )
            else:
                selected.remove(right)
        with raises_key("action_stopped" if interrupt == "stop" else "bed_changed"):
            await deleting
    assert _writes(first) == []
    assert _writes(second) == (["6e016e01de"] if interrupt == "stop" else [])


def test_countdown_uses_whole_seconds_and_retries_nonpositive_minutes():
    now = datetime(2026, 12, 29, 0, 0, 30, tzinfo=UTC)
    assert countdown_minutes(now + timedelta(seconds=30), now) == 1440
    assert countdown_minutes(now - timedelta(seconds=30), now) == 1439


@pytest.mark.parametrize("product", ["HNRN", "HQRN", "HSRN", "HURN", "M7RN", "MJRN", "MHRN:HNRN"])
async def test_anti_snore_options_require_the_bed_report(hass, receivers, product):
    coordinator, client = await receivers(product)
    controller = coordinator.controller
    assert not controller.supports_rmcontrol_anti_snore
    _emit(client, "6e09200603020000a2")
    assert controller.supports_rmcontrol_anti_snore
    entity = next(
        e
        for e in _select_entities_for(hass, coordinator)
        if e.unique_id.endswith("_rmcontrol_anti_snore_time")
    )
    await entity.async_select_option("5")
    assert _writes(client) == ["6e0a20060501020005ab"]
    _emit(client, "6e0a2006050200020ab1")
    assert coordinator.controller_state["rmcontrol_anti_snore_time_option"] == "10"


@pytest.mark.parametrize(
    ("mode", "value"),
    [
        ("count", 0),
        ("count", 31),
        ("count", 3.5),
        ("time", 1),
        ("time", 6),
        ("time", 255),
        ("time", 5.9),
    ],
)
async def test_current_anti_snore_service_preflights_all_targets(hass, receivers, mode, value):
    _, legacy = await receivers("HNRN", current=False, replies=("6e20090603020000a2",))
    _, current = await receivers("HNRN", replies=("6e09200603020000a2",))
    with raises_key("rmcontrol_anti_snore_value"):
        await hass.services.async_call(
            DOMAIN,
            "rmcontrol_anti_snore",
            {
                "device_id": ["bed"],
                "operation": "configure",
                "mode": mode,
                "value": value,
            },
            blocking=True,
        )
    assert _writes(legacy) == _writes(current) == []


def _reply_to_alarm_list(client, frame):
    async def write(_uuid, payload, **_kwargs):
        if payload.hex() == "6e0820050100009c":
            _emit(client, frame)

    client.write_gatt_char.side_effect = write


@pytest.mark.parametrize("reply", ["occupied", "silent", "slot_taken", "six_rows", "seven_rows"])
async def test_add_repeat_alarm_queries_writing_link(hass, receivers, monkeypatch, reply):
    coordinator, client = await receivers("N6RN")
    if reply in ("six_rows", "seven_rows"):
        # Different times can share a number. The add screen counts every row.
        slots = (1, 1, 3, 4, 5, 6)
        if reply == "seven_rows":
            slots += (7,)
        _reply_to_alarm_list(
            client, "".join(_alarm_report(2, slot, hour, 0) for hour, slot in enumerate(slots))
        )
    elif reply != "silent":
        _reply_to_alarm_list(client, "6e0d200501020100061e46ff0d")
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.rmcontrol.controller.dt_util.now",
        lambda: datetime(2026, 12, 29, 4, 0, tzinfo=UTC),
    )

    async def set_alarm(confirmed, **fields):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": ["bed"],
                "enabled": True,
                "time": "06:30:00",
                "wake_action": "anti_snore",
                "confirm_slot_overwrite": confirmed,
                **fields,
            },
            blocking=True,
        )

    with raises_key("rmcontrol_alarm_confirm_slot"):
        await set_alarm(False)
    assert _writes(client) == []
    query, add = "6e0820050100009c", "6e0d200501010200061e46010f"
    if reply == "silent":
        with raises_key("rmcontrol_alarm_list_unread"):
            await set_alarm(True)
        assert _writes(client) == [query]
        await set_alarm(False, slot=2)
        assert _writes(client) == [query, add, query]
    elif reply == "seven_rows":
        with raises_key("richmat_repeat_alarm_full"):
            await set_alarm(True)
        assert _writes(client) == [query]
    elif reply == "slot_taken":

        async def rejected_add():
            with raises_key("rmcontrol_alarm_changed"):
                await set_alarm(True)

        # The query must finish before the lock is held for an attempted mutation.
        original = coordinator.controller._write_gatt_with_retry

        async def write(uuid, payload, **kwargs):
            if payload.hex() == add:
                async with coordinator.controller._ble_lock:
                    pending = asyncio.create_task(original(uuid, payload, **kwargs))
                    await asyncio.sleep(0)
                    _emit(client, _alarm_report(2, 2, 6, 0))
                await pending
            else:
                await original(uuid, payload, **kwargs)

        monkeypatch.setattr(coordinator.controller, "_write_gatt_with_retry", write)
        await rejected_add()
        assert _writes(client) == [query]
    else:
        await set_alarm(True)
        assert _writes(client) == [query, add, query]


@pytest.mark.parametrize(
    ("peer", "paired"),
    [
        ("silent", False),
        ("readable", False),
        ("slot_taken", False),
        ("readable", True),
    ],
)
async def test_batch_repeat_alarm_queries_and_checks_every_receiver(
    hass,
    receivers,
    monkeypatch,
    peer,
    paired,
):
    coordinator, first = await receivers("N6RN")
    other, second = await receivers("N6RN")
    if paired:
        entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "repeat-pair"})
        entry.add_to_hass(hass)
        pair = PairedBedCoordinator(
            hass,
            entry,
            {"left": coordinator, "right": other},
            connection_mode=PAIR_CONNECTION_MODE_CONCURRENT,
        )
        monkeypatch.setattr(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            lambda *_, **_kwargs: ([(pair, "both")], []),
        )
    _reply_to_alarm_list(first, "6e0d200501020100061e46ff0d")
    if peer != "silent":
        _reply_to_alarm_list(second, _alarm_report(2, 2, 6, 0))
    writes = MagicMock()
    writes.attach_mock(first.write_gatt_char, "first")
    writes.attach_mock(second.write_gatt_char, "second")

    query = "6e0820050100009c"
    add = "6e0d200501010200061e46010f"
    if paired:
        sent = asyncio.Event()
        previous = first.write_gatt_char.side_effect
        original = other.controller._write_gatt_with_retry

        async def write_first(uuid, payload, **kwargs):
            await previous(uuid, payload, **kwargs)
            if payload.hex() == query and first.write_gatt_char.await_count == 3:
                sent.set()

        async def write_other(uuid, payload, **kwargs):
            if payload.hex() != query:
                async with asyncio.timeout(3):
                    await sent.wait()
            await original(uuid, payload, **kwargs)

        first.write_gatt_char.side_effect = write_first
        monkeypatch.setattr(other.controller, "_write_gatt_with_retry", write_other)
    elif peer == "slot_taken":
        original = coordinator.controller._write_gatt_with_retry

        async def write(uuid, payload, **kwargs):
            if payload.hex() == add:
                _emit(second, _alarm_report(2, 1, 7, 0))
            await original(uuid, payload, **kwargs)

        monkeypatch.setattr(coordinator.controller, "_write_gatt_with_retry", write)

    async def save():
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": ["bed"],
                "enabled": True,
                "time": "06:30:00",
                "wake_action": "anti_snore",
                "confirm_slot_overwrite": True,
            },
            blocking=True,
        )

    if peer == "readable":
        await save()
        assert [(call[0], call.args[1].hex()) for call in writes.mock_calls] == [
            ("first", query),
            ("second", query),
            ("first", add),
            ("first", query),
            ("second", "6e0d200501010100061e46010e"),
            ("second", query),
        ]
    else:
        with raises_key(
            "rmcontrol_alarm_list_unread" if peer == "silent" else "rmcontrol_alarm_changed"
        ):
            await save()
        assert _writes(first) == _writes(second) == [query]


async def test_legacy_anti_snore_service_keeps_its_released_numeric_coercion(hass, receivers):
    _, legacy = await receivers("HNRN", current=False, replies=("6e20090603020000a2",))
    await hass.services.async_call(
        DOMAIN,
        "rmcontrol_anti_snore",
        {
            "device_id": ["bed"],
            "operation": "configure",
            "mode": "time",
            "value": 5.9,
        },
        blocking=True,
    )
    assert _writes(legacy) == ["6e200a060501020005ab"]


@pytest.mark.parametrize("interrupt", ["before_write", "after_first_frame"])
async def test_countdown_stop_protects_first_submission_and_finishes_started_pair(
    hass,
    receivers,
    monkeypatch,
    interrupt,
):
    coordinator, client = await receivers("ADRM")
    async with asyncio.timeout(3):
        waiting = asyncio.Event()
        finish_write = asyncio.Event()
        if interrupt == "before_write":
            original = coordinator.controller._write_gatt_with_retry

            async def await_lane(uuid, payload, **kwargs):
                if payload[1] == 5:
                    waiting.set()
                    await finish_write.wait()
                await original(uuid, payload, **kwargs)

            monkeypatch.setattr(coordinator.controller, "_write_gatt_with_retry", await_lane)
        else:

            async def write(_uuid, payload, **_kwargs):
                if payload[1] == 5:
                    waiting.set()
                    await finish_write.wait()

            client.write_gatt_char.side_effect = write

        schedule = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {
                    "device_id": ["bed"],
                    "enabled": True,
                    "time": "06:30:00",
                    "wake_action": "lounge",
                },
                blocking=True,
            )
        )
        await waiting.wait()
        stop_epoch = coordinator.stop_epoch
        stop = asyncio.create_task(
            hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": ["bed"]},
                blocking=True,
            )
        )
        while coordinator.stop_epoch == stop_epoch:
            await asyncio.sleep(0)
        finish_write.set()
        await asyncio.gather(schedule, stop)
    assert [packet[2:4] for packet in _writes(client)] == (
        ["05", "06", "01"] if interrupt == "after_first_frame" else ["01"]
    )


async def test_auxiliary_reports_keep_branches_and_positions(hass, receivers):
    coordinator, client = await receivers("LCRN")
    _emit(client, "6e90c321e26e90c311d2" + richmat.record_len_20(10, 1, 2, (1,)).hex())
    diagnostics = coordinator.controller.protocol_diagnostics["auxiliary_reports"]["diagnostic"]
    assert diagnostics["motor:2"] == {"channel": "motor", "selector": 2, "status": "normal"}
    assert diagnostics["motor:1"] == {"channel": "motor", "selector": 1, "status": "normal"}
    assert diagnostics["1"]["branch"] == 1
    for branch, body in ((2, (1, 0, 20)), (3, (2, 0, 40)), (2, (3, 0, 30))):
        _emit(client, richmat.record_len_20(17, branch, 2, body).hex())
    assert coordinator.controller.protocol_diagnostics["auxiliary_reports"]["heating"] == {
        "2:1": {"branch": 2, "position": 1, "timer_type": 2, "timer_value": 20},
        "3:2": {"branch": 3, "position": 2, "temperature": 40},
        "2:3": {"branch": 2, "position": 3, "timer_type": 2, "timer_value": 30},
    }


@pytest.mark.parametrize(
    ("name", "russian", "expected"),
    [
        ("N6RN Receiver", False, "N6RN"),
        ("OTRM Base", False, "OTRM"),
        ("OTRM Base", True, "O0RM"),
        ("DEVICE 200i", False, None),
        ("200i", False, None),
        ("QRRN Base", False, None),
        ("GXRN Seat", False, None),
        ("ZRS1 Base", False, None),
        ("RNRN Base", False, None),
        ("FWRM Desk", False, "FWRM"),
    ],
)
def test_scan_admission_and_product_selection_are_independent(name, russian, expected):
    from custom_components.adjustable_bed.beds.rmcontrol.discovery import (
        current_scan_words,
        current_suggested_product,
    )

    assert len(current_scan_words()) == 872
    assert current_suggested_product(name, russian=russian) == expected


@pytest.mark.parametrize(
    ("literal", "kind", "values"),
    [
        ("6e900000063236", "desk_height", {"inch": False, "inch_height": 65.0, "cm_height": 65.0}),
        (
            "6e94010000000006320c460300073ed5",
            "desk_height",
            {
                "inch": True,
                "inch_height": 30.0,
                "cm_height": 76.2,
                "minimum": 65.0,
                "maximum": 127.0,
            },
        ),
        (
            "6e210d0f0102028a123456784e",
            "desk_motor_height",
            {
                "height": 65.0,
                "desk_code": 0x12345678,
            },
        ),
        (
            "6e210a0f0102028a0037",
            "desk_motor_height",
            {
                "height": 65.0,
                "desk_code": 0x02028A00,
            },
        ),
        (
            "6e21120f060301028a001e00140000000078",
            "desk_pair_status",
            {
                "online": True,
                "height": 65.0,
                "sedentary_setting": 30,
                "sedentary_countdown": 20,
                "desk_code": 0,
            },
        ),
    ],
)
def test_desk_vectors_reassemble_at_every_boundary(literal, kind, values):
    from custom_components.adjustable_bed.beds.rmcontrol.desk import DeskNotifications

    frame = bytes.fromhex(literal)
    for split in range(len(frame)):
        parser = DeskNotifications()
        assert parser.feed(frame[:split]) == ()
        assert parser.feed(frame[split:]) == (Notification(kind, values),)


def test_desk_rejects_the_nine_byte_height_candidate():
    from custom_components.adjustable_bed.beds.rmcontrol.desk import DeskNotifications

    assert DeskNotifications().feed(bytes.fromhex("6e21090f0102028a36")) == ()


def test_desk_rejects_a_pair_status_that_overlaps_its_header():
    from custom_components.adjustable_bed.beds.rmcontrol.desk import DeskNotifications

    body = bytes.fromhex("6e210c0f060301028a001e")
    assert DeskNotifications().feed(body + bytes((sum(body) & 255,))) == ()


def test_current_auxiliary_guards_use_the_complete_record():
    assert Notifications2141().feed(bytes.fromhex("6e08200702026001")) == ()
    vectors = (
        ("6e09200702020001a3", "lock", {"locked": True}),
        (
            "6e07200a0600a5",
            "diagnostic",
            {
                "branch": 6,
                "record": tuple(bytes.fromhex("6e07200a0600a5")),
            },
        ),
        ("6e08200d010200a6", "blanket", {"branch": 1}),
    )
    for literal, kind, values in vectors:
        assert Notifications2141().feed(bytes.fromhex(literal)) == (Notification(kind, values),)
