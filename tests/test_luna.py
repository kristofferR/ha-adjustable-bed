"""Luna's explicit profile wiring and receiver-owned runtime operations."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.luna.aidi import LunaAidiController
from custom_components.adjustable_bed.beds.luna.frames import LunaFrameController
from custom_components.adjustable_bed.beds.luna.jinyatu import LunaJinyatuController
from custom_components.adjustable_bed.beds.luna.mattress import FIRMNESS, MODE, SNORE
from custom_components.adjustable_bed.beds.luna.okin import LunaOkinController
from custom_components.adjustable_bed.beds.luna.transport import resolve_link
from custom_components.adjustable_bed.codec import jinyatu, langjue, sino, stareep_mi
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    Delivery,
    delivered,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_LINAK,
    BED_TYPE_LUNA,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    LINAK_CONTROL_SERVICE_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.coordinator_connection import _ConnectSession
from custom_components.adjustable_bed.detection import (
    bed_type_choice,
    detect_bed_type_detailed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import luna as app
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, entry_for


def _char(uuid, handle, properties):
    return SimpleNamespace(
        position_started_at=None, position_sides={},
        uuid=uuid, handle=handle, properties=properties, max_write_without_response_size=180,
    )


def _receiver(route, *, response=True, fallback=False):
    profile = app.PROFILES[route]
    writer = _char(profile.write or "alternate-tx", 1, ["write"] if response else ["write-without-response"])
    notifier = _char(profile.notify or "alternate-rx", 2, ["notify"])
    if route in (app.Route.AIDI, app.Route.JINYATU, app.Route.SINO_FRAME, app.Route.SINO_MATTRESS):
        writer.properties.append("notify")
        notifier = writer
    if fallback:
        writer = _char("first-writable", 3, ["write-without-response"])
        notifier = _char("first-notify", 4, ["notify"])
    chars = [writer]
    if notifier is not writer:
        chars.append(notifier)
    if fallback:
        chars.extend((_char(profile.write, 5, ["write"]), _char(profile.notify, 6, ["notify"])))
    service = SimpleNamespace(uuid=profile.service, characteristics=chars)
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=SimpleNamespace(get_service=lambda uuid: service if uuid == service.uuid else None),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )
    return client, writer, notifier


async def _attach(hass, route, *, response=True, fallback=False, disable_angles=None):
    client, writer, notifier = _receiver(route, response=response, fallback=fallback)
    data = {CONF_BED_TYPE: BED_TYPE_LUNA, CONF_PROTOCOL_VARIANT: route.value}
    if disable_angles is not None:
        data[CONF_DISABLE_ANGLE_SENSING] = disable_angles
    entry = entry_for(hass, data)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_LUNA, route.value, client)
    coordinator._controller = controller
    session = _ConnectSession(coordinator, client, {}, coordinator.connection_generation)
    with virtual_clock():
        await controller.async_on_connect(session)
    return coordinator, controller, client, writer, notifier


def _writes(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("route", tuple(app.Route))
async def test_luna_profile_and_startup(hass, route):
    assert bed_type_choice(BED_TYPE_LUNA, route.value) in {option["value"] for option in get_bed_type_options()}
    coordinator, controller, client, writer, notifier = await _attach(hass, route)
    try:
        assert controller.control_characteristic_uuid == writer.uuid
        client.start_notify.assert_awaited_once()
        assert client.start_notify.await_args.args[0] is notifier
        assert all(call.args[0] is writer for call in client.write_gatt_char.await_args_list)
        assert all(call.kwargs["response"] is True for call in client.write_gatt_char.await_args_list)
        assert controller.supports_motor_control == bool(app.PROFILES[route].axes)
    finally:
        await coordinator.async_shutdown()


async def test_okin_memory_has_its_own_slots_and_selected_link_roles(hass):
    coordinator, controller, client, writer, notifier = await _attach(
        hass, app.Route.OKIN, fallback=True,
    )
    assert isinstance(controller, LunaOkinController)
    try:
        assert _writes(client) == [frame for _, frame in app.OKIN_STARTUP]
        assert client.start_notify.await_args.args[0] is notifier
        feedback = client.start_notify.await_args.args[1]
        feedback(notifier, bytearray.fromhex("5503000081020003"))
        feedback(notifier, bytearray.fromhex("55010000180101"))
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await controller.preset_memory(1)
            await controller.program_memory_confirmed(2)
            await controller.hold_control("back_up", 750)
        assert _writes(client) == [
            bytes.fromhex("55050000020105"), bytes.fromhex("55060000040106"),
            langjue.payload_motion(3, b"\x85\x83"), langjue.payload_motion(3, b"\x85\x83"),
            langjue.payload_motion(3),
        ]
        assert {call.kwargs["response"] for call in client.write_gatt_char.await_args_list} == {False}
        assert all(call.args[0] is writer for call in client.write_gatt_char.await_args_list)
    finally:
        await coordinator.async_shutdown()


async def test_aidi_memory_queues_its_preamble_and_uses_reported_angles(hass):
    coordinator, controller, client, _, notifier = await _attach(hass, app.Route.AIDI)
    assert isinstance(controller, LunaAidiController)
    try:
        callback = client.start_notify.await_args.args[1]
        callback(notifier, bytearray.fromhex("ffffffff01001814000c221a05aa55353500df05"))
        assert coordinator.position_data == {"back": 34, "legs": 26}
        with virtual_clock():
            await controller.program_memory_confirmed(1)
        assert _writes(client) == [bytes.fromhex("ffffffff0500000000d700"), bytes.fromhex("ffffffff050000a00a2f07")]
    finally:
        await coordinator.async_shutdown()


_AIDI_READING = ["ffffffff0100161455023c00000000000000ba04"] * 2 + ["ffffffff01001614550313000000000000009204"] * 2
_AIDI_PREGNANCY = ["ffffffff01001614320217000000000000007204"] * 2 + ["ffffffff0100161432031b000000000000007704"] * 2
_AIDI_ANGLE_FLAT = ["ffffffff01001614550200000000000000007e04"] * 2 + ["ffffffff01001614550300000000000000007f04"] * 2
_AIDI_KEY_FLAT = ["ffffffff0500000000d700", "ffffffff0500000008d6c6"]


async def test_aidi_angle_presets_send_targets_and_change_the_next_flat(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.AIDI)
    assert isinstance(controller, LunaAidiController)
    pregnancy = next(spec for spec in controller.controller_button_specs if spec.key == "luna_pregnancy")

    async def run(press):
        client.write_gatt_char.reset_mock()
        with virtual_clock() as clock:
            times = []
            client.write_gatt_char.side_effect = lambda *_args, **_kwargs: times.append(clock.now)
            start = clock.now
            await press()
        return [frame.hex() for frame in _writes(client)], [round((at - start) * 1000) for at in times]

    try:
        assert controller.supports_preset_reading
        # Each write waits for the previous one: queue wait plus 1000/1600/2200/2800 ms.
        assert await run(controller.preset_reading) == (_AIDI_READING, [1120, 2840, 5160, 8080])
        assert await run(controller.preset_flat) == (_AIDI_ANGLE_FLAT, [120, 840, 2160, 4080])
        assert (await run(controller.preset_flat))[0] == _AIDI_KEY_FLAT
        assert (await run(lambda: pregnancy.press_fn(controller)))[0] == _AIDI_PREGNANCY
        assert controller.persisted_app_state == {"angle_mode": True}
        await run(controller.preset_tv)
        assert (await run(controller.preset_flat))[0] == _AIDI_KEY_FLAT
    finally:
        await coordinator.async_shutdown()


async def test_aidi_restored_angle_mode_returns_flat_by_angle(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.AIDI)
    assert isinstance(controller, LunaAidiController)
    try:
        controller.restore_persisted_app_state({"angle_mode": True})
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await controller.preset_flat()
        assert [frame.hex() for frame in _writes(client)] == _AIDI_ANGLE_FLAT
        assert controller.persisted_app_state == {"angle_mode": False}
    finally:
        await coordinator.async_shutdown()


async def test_aidi_position_subscription_respects_disabled_angles(hass):
    coordinator, _, client, _, _ = await _attach(hass, app.Route.AIDI, disable_angles=True)
    try:
        client.start_notify.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        (app.Route.JINYATU, ["eebffa0003000002aa0d0a"] * 2),
        (app.Route.XIAOMENG, ["7365746b65793d303430302c30310d0a"] * 2 + ["7365746b65793d303430302c30300d0a"]),
    ],
)
async def test_refresh_only_and_edge_release_are_distinct(hass, route, expected):
    coordinator, controller, client, _, _ = await _attach(hass, route)
    assert isinstance(controller, LunaFrameController)
    try:
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await controller.hold_control("back_up", 600)
        assert [frame.hex() for frame in _writes(client)] == expected
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("route", "press", "release", "pulses"), [
    (app.Route.OKIN, bytes.fromhex("55ed00000103026883"), bytes.fromhex("550800000103028383"), 4),
    (app.Route.JINYATU, bytes.fromhex("eebffa000a000002b10d0a"), None, 5),
    (app.Route.XIAOMENG, b"setkey=4000,01\r\n", b"setkey=4000,00\r\n", 5),
])
@pytest.mark.parametrize("service", ["timed_move", "hold_control"])
async def test_luna_stream_lease_reaches_the_receiver(
    hass, monkeypatch, route, press, release, pulses, service,
):
    await services.async_register_services(hass)
    coordinator, _, client, _, _ = await _attach(hass, route)
    coordinator._link_ready = True
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *a, **kw: ([(coordinator, "both")], []),
    )
    target = {"device_id": ["bed"], "hold_owner": "card", "hold_generation": 1}
    action = (
        {"motor": "back", "direction": "down", "duration_ms": 1250}
        if service == "timed_move" else {"control": "back_down", "duration": 1.25}
    )
    try:
        client.write_gatt_char.reset_mock()
        with virtual_clock() as clock:
            started = clock.time()
            async with asyncio.TaskGroup() as group:
                group.create_task(
                    hass.services.async_call(DOMAIN, service, target | action, blocking=True)
                )
                await asyncio.sleep(0.75)
                await hass.services.async_call(DOMAIN, service, target | action, blocking=True)
                if service == "hold_control":
                    await asyncio.sleep(0.625)
                    await hass.services.async_call(DOMAIN, "stop_all", target, blocking=True)
            elapsed = round((clock.time() - started) * 1000)
        end = 1375 if service == "hold_control" else 2000
        assert end <= elapsed <= end + app.PROFILES[route].queue_ms
        count = pulses - 1 if service == "hold_control" else pulses
        assert _writes(client) == [press] * count + ([release] if release else [])
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route", [route for route, p in app.PROFILES.items() if p.axes])
async def test_luna_frame_hold_limit_matches_the_execution_mode(hass, route):
    coordinator, controller, *_ = await _attach(hass, route)
    try:
        limit = 10_000 if route in (app.Route.AIDI, app.Route.SINO_FRAME) else 30_000
        controller.validate_hold_control("back_up", limit)
        with pytest.raises(ServiceValidationError, match=str(limit)):
            controller.validate_timed_movement("back", "up", limit + 1)
    finally:
        await coordinator.async_shutdown()


def test_service_roles_are_bound_to_the_selected_route():
    client, _, _ = _receiver(app.Route.OKIN)
    with pytest.raises(BedNotConnectedError):
        resolve_link(client, app.Route.JINYATU, lambda: True)


def test_luna_advertisement_priority_and_generic_heart_rate_exclusion():
    frame = bytes.fromhex("0103009bf1e5021122334455000000010000000200")
    assert app.advertised_route("smartbed", [app.MEIMENG_SERVICE], {app.SINO_ADVERTISEMENT: frame}) is app.Route.SINO_FRAME
    assert app.advertised_route("ck001", [app.XIAOMENG_ADVERTISEMENT], {}) is None
    info = _make_service_info(name="Heart rate monitor", service_uuids=[app.XIAOMENG_ADVERTISEMENT])
    assert detect_bed_type_detailed(info).bed_type != BED_TYPE_LUNA


def test_luna_detection_uses_aidi_name_when_service_is_shared():
    info = _make_service_info(name="JDY-16", service_uuids=[LINAK_CONTROL_SERVICE_UUID, app.AIDI_SERVICE])
    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_LINAK
    assert BED_TYPE_LUNA in (result.ambiguous_types or ())


@pytest.mark.parametrize(
    ("route", "expected"),
    [
        (app.Route.SINO_MATTRESS, sino.control(5, 21, 55)),
        (app.Route.MEIMENG, stareep_mi.frame(bytes((98,)) + bytes(18) + b"\x00\x37" + bytes(4))),
    ],
)
async def test_luna_mattress_right_waist_does_not_touch_left(hass, route, expected):
    coordinator, controller, client, _, _ = await _attach(hass, route)
    try:
        setting = next(spec for spec in controller.controller_number_specs if spec.key == "luna_right_waist_firmness")
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await setting.set_fn(controller, 55)
        assert _writes(client) == [expected]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("lower", [False, True])
async def test_jinyatu_stop_discards_pending_countdown(hass, lower):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.JINYATU)
    try:
        with virtual_clock():
            await controller.preset_anti_snore()
            client.write_gatt_char.reset_mock()
            if lower:
                button = next(spec for spec in controller.controller_button_specs if spec.key == "luna_stop_and_reset")
                await button.press_fn(controller)
            else:
                await controller.stop_all()
            if lower:
                assert _writes(client)
            else:
                assert _writes(client) == [bytes.fromhex("eebffa0003000002aa0d0a")] * 2
            client.write_gatt_char.reset_mock()
            await asyncio.sleep(app.JINYATU_DEFAULT_MINUTES * 60 + 31)
            client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("route", "position", "expected_taps"), [
    (app.Route.XIAOMENG, "flat", 0),
    (app.Route.XIAOMENG, "cradle", 2),
    (app.Route.JINYATU, "flat", 0),
])
async def test_stop_waiting_for_bluetooth_rechecks_the_program(hass, route, position, expected_taps):
    coordinator, controller, client, _, _ = await _attach(hass, route)
    try:
        with virtual_clock():
            await controller._preset(position)
            client.write_gatt_char.reset_mock()
            await controller._ble_lock.acquire()
            asyncio.get_running_loop().call_later(46, controller._ble_lock.release)
            await controller.stop_all()
            key = controller._motor_frames("back_up")[0]
            assert _writes(client).count(key) == expected_taps
    finally:
        await coordinator.async_shutdown()


async def test_sino_first_stop_tap_expires_during_its_normal_queue_delay(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.SINO_FRAME)
    try:
        with virtual_clock():
            await controller.preset_flat()
            # Still running when Stop is requested, expired before the 400 ms key.
            await asyncio.sleep(coordinator.position_started_at + 44.9 - asyncio.get_running_loop().time())
            assert controller._position_may_run
            client.write_gatt_char.reset_mock()
            await controller.stop_all()
            assert _writes(client) == [controller._motor_frames("back_up")[1]]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("position", "stall", "taps"), [
    ("flat", 0, 2), ("flat", 46, 1), ("cradle", 46, 1),
])
async def test_stop_only_drops_a_stalled_repeat_and_always_releases(hass, position, stall, taps):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.XIAOMENG)
    try:
        with virtual_clock():
            await controller._preset(position)
            await asyncio.sleep(44.9)
            client.write_gatt_char.reset_mock()
            tap, release = controller._motor_frames("back_up")

            await asyncio.gather(controller.stop_all(), _block_writes(controller, 0.05, stall))
            assert _writes(client) == [tap] * taps + [release]
            if stall:
                client.write_gatt_char.reset_mock()
                await controller.stop_all()
                assert tap not in _writes(client)
    finally:
        await coordinator.async_shutdown()


async def test_sino_stop_finishes_a_key_already_started_on_a_small_link(hass):
    coordinator, controller, client, writer, _ = await _attach(hass, app.Route.SINO_FRAME, response=False)
    try:
        with virtual_clock():
            await controller.preset_flat()
            writer.max_write_without_response_size = 20
            client.write_gatt_char.reset_mock()
            tap, release = controller._motor_frames("back_up")

            # First chunk at 400 ms, next at 430 ms.
            await asyncio.gather(controller.stop_all(), _block_writes(controller, 0.41, 46))
            assert _writes(client)[0] == tap[:20]
            assert b"".join(_writes(client)) == tap + release
    finally:
        await coordinator.async_shutdown()


async def _block_writes(controller, after, seconds):
    await asyncio.sleep(after)
    async with controller._ble_lock:
        await asyncio.sleep(seconds)


@pytest.mark.parametrize(("route", "program", "seconds", "position"), [
    (app.Route.XIAOMENG, "cradle", app.XIAOMENG_CRADLE_SECONDS, "yoga"),
    (app.Route.JINYATU, "lullaby", 60 * 60, "movie"),
])
async def test_stop_ends_a_long_program_until_it_is_over(hass, route, program, seconds, position):
    coordinator, controller, client, _, _ = await _attach(hass, route)
    key = controller._motor_frames("back_up")[0]
    if isinstance(controller, LunaJinyatuController):
        controller._duration[program] = seconds // 60

    async def stop_presses_after(delay: float) -> bool:
        await asyncio.sleep(delay)
        client.write_gatt_char.reset_mock()
        await controller.stop_all()
        return key in _writes(client)

    try:
        with virtual_clock():
            await controller._preset(program)
            assert await stop_presses_after(seconds - 100)
            assert await stop_presses_after(10)  # The bed may have missed the first one.
            assert not await stop_presses_after(46)
            for name, lasts in ((program, seconds), (position, 45)):
                await controller._preset(name)
                assert not await stop_presses_after(lasts + 1)
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("stop_early", [False, True])
async def test_jinyatu_expired_countdown_hands_reset_to_scheduler(hass, stop_early):
    coordinator, _, client, _, _ = await _attach(hass, app.Route.JINYATU)
    coordinator._link_ready = True
    try:
        with virtual_clock() as clock:
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_anti_snore())
            client.write_gatt_char.reset_mock()
            started = asyncio.Event()
            written_at = []

            async def write(*args, **kwargs) -> None:
                written_at.append(clock.now)
                started.set()

            client.write_gatt_char.side_effect = write
            async with asyncio.timeout(app.JINYATU_DEFAULT_MINUTES * 60 + 1):
                await started.wait()
            if stop_early:
                await coordinator.async_stop_command(current_link_only=True)
            reset_seconds = app.JINYATU_RESET_MS / 1000
            await asyncio.sleep(reset_seconds + 1)
        back_down = jinyatu.command(app.JINYATU_KEYS["back_down"])
        legs_down = jinyatu.command(app.JINYATU_KEYS["legs_down"])
        if stop_early:
            assert _writes(client) == [back_down]
        else:
            assert _writes(client)[:2] == [back_down, legs_down]
            assert written_at[-1] - written_at[0] >= reset_seconds - 0.5
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("route", "action"), [
    (app.Route.AIDI, lambda c: c.preset_flat()),
    (app.Route.AIDI, lambda c: c._preset("yoga")),
    (app.Route.AIDI, lambda c: c.set_motor_position("back", 30)),
    (app.Route.SINO_FRAME, lambda c: c.set_motor_position("back", 30)),
    (app.Route.SINO_FRAME, lambda c: c.preset_flat()),
    (app.Route.XIAOMENG, lambda c: c.preset_flat()),
    (app.Route.XIAOMENG, lambda c: c.stop_all()),
])
async def test_an_undelivered_release_goes_out_before_the_next_command(hass, route, action):
    """The receiver still holds the key, so whatever is sent next would run with it down."""
    coordinator, controller, client, _, _ = await _attach(hass, route)
    assert isinstance(controller, LunaFrameController)
    release = controller._motor_frames("back_up")[1]
    lost = True

    async def write(_char, data, **_kwargs):
        if lost and data == release:
            raise TimeoutError

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            with pytest.raises((TimeoutError, BedNotConnectedError)):
                await controller.hold_control("back_up", 300)
            lost = False
            client.write_gatt_char.reset_mock()
            await action(controller)
            await action(controller)
        assert _writes(client)[0] == release
        assert controller._pending_release is None
    finally:
        await coordinator.async_shutdown()


async def test_a_rocking_cradle_is_reset_first_even_after_a_reconnect(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.XIAOMENG)
    keys = {name: f"setkey={key:04X}\r\n".encode() for name, key in app.XIAOMENG_PRESETS.items()}
    try:
        with virtual_clock() as clock:
            await controller._preset("cradle")
            reconnected = await create_controller(
                coordinator, BED_TYPE_LUNA, app.Route.XIAOMENG.value, client
            )
            await reconnected.async_on_connect(
                _ConnectSession(coordinator, client, {}, coordinator.connection_generation)
            )
            coordinator._controller = reconnected
            client.write_gatt_char.reset_mock()
            begin = clock.now
            await reconnected.preset_zero_g()
            assert clock.now - begin >= app.XIAOMENG_RESET_SECONDS
        assert [frame for frame in _writes(client) if frame in keys.values()] == [
            keys["flat"], keys["zero_g"],
        ]
    finally:
        await coordinator.async_shutdown()


async def test_a_cradle_that_stop_interrupts_after_its_write_still_counts(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.XIAOMENG)
    flat = f"setkey={app.XIAOMENG_PRESETS['flat']:04X}\r\n".encode()
    try:
        with virtual_clock():

            async def interrupted(*_args, **_kwargs):
                cradle.cancel()  # Stop lands while the bed gets the last of the key.
                await asyncio.sleep(0)

            client.write_gatt_char.side_effect = interrupted
            cradle = asyncio.create_task(controller._preset("cradle"))
            with pytest.raises(asyncio.CancelledError):
                await cradle
            client.write_gatt_char.reset_mock(side_effect=True)
            await controller.preset_zero_g()
        assert _writes(client)[0] == flat
    finally:
        await coordinator.async_shutdown()


async def test_a_cradle_reset_that_stop_holds_back_is_still_due(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.XIAOMENG)
    flat = f"setkey={app.XIAOMENG_PRESETS['flat']:04X}\r\n".encode()
    try:
        with virtual_clock():
            await controller._preset("cradle")
            coordinator.cancel_command.set()
            await controller.preset_zero_g()
            coordinator.cancel_command.clear()
            client.write_gatt_char.reset_mock()
            await controller.preset_zero_g()
        assert _writes(client)[0] == flat
    finally:
        await coordinator.async_shutdown()


async def test_sino_pregnancy_sends_both_targets_at_once(hass):
    """The app waits for the first section only in an owner's own routine."""
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.SINO_FRAME)
    try:
        with virtual_clock() as clock:
            client.write_gatt_char.reset_mock()
            await controller._preset("pregnancy")
            assert clock.now < 1
        assert _writes(client) == [sino.control(10, 1, 42), sino.control(10, 3, 50)]
    finally:
        await coordinator.async_shutdown()


async def test_sino_target_wait_releases_immediately_on_stop(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.SINO_FRAME)
    try:
        with virtual_clock() as clock:
            client.write_gatt_char.reset_mock()

            async def stop() -> None:
                await asyncio.sleep(1)
                coordinator.cancel_command.set()

            await asyncio.gather(controller.set_motor_positions({"back": 42, "legs": 50}), stop())
            assert clock.now == pytest.approx(1)
        assert _writes(client) == [sino.control(10, 1, 42)]
    finally:
        await coordinator.async_shutdown()


async def test_meimeng_cannot_replace_unknown_alarm_bank(hass):
    coordinator, controller, client, _, _ = await _attach(hass, app.Route.MEIMENG)
    try:
        client.write_gatt_char.reset_mock()
        assert controller.alarm_capability is None
        with pytest.raises(NotImplementedError, match="Clock alarm not supported"):
            await controller.configure_alarm(AlarmRequest(
                enabled=True, hour=7, slot=2, reference_time=datetime(2026, 1, 1, tzinfo=UTC),
            ))
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


async def test_luna_cancel_between_chunks_marks_command_partial(hass):
    coordinator, controller, client, writer, _ = await _attach(hass, app.Route.SINO_MATTRESS, response=False)
    context = CommandContext(
        coordinator.command_scheduler.token, asyncio.Event(), 0, "write", CommandKind.COMMAND, None, frozenset(),
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        frame = sino.control(5, 13, 50)
        writer.max_write_without_response_size = 20
        client.write_gatt_char.reset_mock()

        async def write(*args, **kwargs) -> None:
            context.cancel_event.set()

        client.write_gatt_char.side_effect = write
        outcomes: list[Delivery] = []
        with virtual_clock(), delivered(outcomes.append):
            await controller.write_command(frame)
        assert _writes(client) == [frame[:20]]
        assert outcomes == [Delivery.PARTIAL]
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
        await coordinator.async_shutdown()


async def test_sino_mode_reports_update_only_the_addressed_side(hass):
    coordinator, _, client, _, notifier = await _attach(hass, app.Route.SINO_MATTRESS)
    try:
        receive = client.start_notify.await_args.args[1]
        receive(notifier, bytearray(
            b'{"method":"get_status_reply","params":[{"siid":6,"piid":1,"value":0},'
            b'{"siid":6,"piid":4,"value":1}]}\r\n'
        ))
        assert coordinator.controller_state.get(MODE["left"]) == "manual"
        assert coordinator.controller_state.get(MODE["right"]) == "smart"
        receive(notifier, bytearray(
            b'{"method":"get_status_reply","params":[{"siid":6,"piid":1,"value":2}]}\r\n'
        ))
        assert coordinator.controller_state.get(MODE["left"]) is None
        assert coordinator.controller_state.get(MODE["right"]) == "smart"
        receive(notifier, bytearray(
            b'{"method":"control_reply","params":[{"siid":6,"piid":1,"code":0},'
            b'{"siid":6,"piid":2,"value":2}]}\r\n'
        ))
        assert coordinator.controller_state.get(MODE["left"]) == "wave"
        assert coordinator.controller_state.get(MODE["right"]) == "smart"
    finally:
        await coordinator.async_shutdown()


async def test_sino_mattress_success_ack_does_not_replace_reported_settings(hass):
    coordinator, _, client, _, notifier = await _attach(hass, app.Route.SINO_MATTRESS)
    try:
        receive = client.start_notify.await_args.args[1]
        receive(notifier, bytearray(sino.frame("get_status_reply", ((5, 13, 50), (6, 7, 1)))))
        receive(notifier, bytearray(
            b'{"method":"control_reply","params":[{"siid":5,"piid":13,"code":0},'
            b'{"siid":6,"piid":7,"code":0}]}\r\n'
        ))
        assert coordinator.controller_state.get(FIRMNESS["left", 0]) == 50
        assert coordinator.controller_state.get(SNORE["left"]) is True
    finally:
        await coordinator.async_shutdown()
