"""Dream Motion 1.0.8 settings, actions and feedback from the BLE link."""

import asyncio
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.comfort_motion import ComfortMotionController
from custom_components.adjustable_bed.beds.jiecang import app_services
from custom_components.adjustable_bed.beds.jiecang.app import ALARM as ALARM_STATE
from custom_components.adjustable_bed.beds.jiecang.app import JiecangAppController
from custom_components.adjustable_bed.beds.jiecang.app_services import (
    SERVICE_JIECANG_STOP_WAKE,
    SERVICE_JIECANG_WAKE,
)
from custom_components.adjustable_bed.beds.jiecang.controller import JiecangProfileController
from custom_components.adjustable_bed.binary_sensor import _binary_sensor_entities_for
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.errors import BedCommandTimedOutError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.profiles.jiecang import (
    DREAMOTION,
    DREAMOTION_108,
    wake_schedule,
)
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from custom_components.adjustable_bed.services import (
    SERVICE_GOTO_PRESET,
    SERVICE_HOLD_CONTROL,
    SERVICE_RENAME,
    SERVICE_SAVE_PRESET,
    SERVICE_SET_ALARM,
    SERVICE_SYNC_CLOCK,
    SERVICE_TIMED_MOVE,
    async_register_services,
)
from custom_components.adjustable_bed.state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from tests.dreamotion_108_vectors import CASES, MOVEMENT
from tests.hold_lease_wire import virtual_clock
from tests.test_jiecang_app_controller import packets
from tests.test_jiecang_family_flow import entry_for, jiecang_client, setup_flow
from tests.test_vibradorm_family_flow import bluetooth_patches

PROFILE = const.JIECANG_DREAMOTION_108
REAL_PAUSE = JiecangProfileController._pause
LONG = bytes.fromhex("f1f14e020000507e")
SHORT = bytes.fromhex("f1f14e004e7e")
ALARM = bytes.fromhex("f1f1510801012a061e030203b17e")
CLOCK = bytes.fromhex("f1f15007380c1d02173a3b467e")
REPORTS = (
    "f2f20e00070000",
    "f2f20f00fe0000",
    "f2f2520733221164012c010000",
    "f2f2510801012a061e030203b17e",
    "aaaa06000400030040",
)


@pytest.fixture(autouse=True)
def skip_waits(monkeypatch):
    async def pause(_milliseconds, cancel):
        return cancel.is_set()

    monkeypatch.setattr(JiecangProfileController, "_pause", staticmethod(pause))


async def attach(
    hass, layout, transports, *, light=True, massage=True, address=None, profile=PROFILE
):
    flow = setup_flow(hass, const.BED_TYPE_JIECANG_APP)
    if address is not None:
        flow._manual_data["address"] = address
    form = await flow.async_step_jiecang_family()
    choices = form["data_schema"].schema["choice"].config["options"]
    assert PROFILE in choices and "dreamotion" in choices
    form = await flow.async_step_jiecang_family({"choice": profile})
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    assert schema is not None
    answers = {const.CONF_JIECANG_APP_LAYOUT: layout, const.CONF_HAS_LIGHT: light}
    if profile == PROFILE:
        answers[const.CONF_HAS_MASSAGE] = massage
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions(schema(answers))
    data = finish.call_args.args[0]
    if profile == "comfort_motion":
        # Comfort Motion can load a saved accessory setting outside this form.
        data = {**data, const.CONF_HAS_MASSAGE: massage}
    entry = entry_for(hass, data)
    assert entry.data[const.CONF_JIECANG_APP_PROFILE] == profile
    if profile == PROFILE:
        assert entry.data[const.CONF_MOTOR_PULSE_COUNT] == 1
    client = jiecang_client(*transports)
    client.address = entry.data["address"]
    chars = {char.uuid: char for service in client.services for char in service.characteristics}
    client.services.get_characteristic = chars.get
    if profile == PROFILE:
        flow._pending_entry = dict(entry.data)
        check = flow._migration_probe_check()
        assert check is not None
        check(client)
        with pytest.raises(ConnectionError):
            check(jiecang_client())
    callbacks = {}

    async def subscribe(uuid, callback):
        callbacks[uuid] = callback
        if uuid in {codec.TRANSPORTS[key].notify_uuid for key in transports}:
            for report in REPORTS:
                callback(chars[uuid], bytearray.fromhex(report))

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()

    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(coordinator, const.BED_TYPE_JIECANG_APP, None, None)
    assert isinstance(controller, (JiecangAppController, ComfortMotionController))
    coordinator._client, coordinator._controller, coordinator._link_ready = client, controller, True
    await controller.start_notify()

    def receive(raw):
        uuid = codec.TRANSPORTS[transports[-1]].notify_uuid
        callbacks[uuid](chars[uuid], bytearray.fromhex(raw))

    return coordinator, controller, client, receive


@contextmanager
def target(coordinator):
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coordinator, const.SIDE_BOTH)], []),
    ):
        yield


@contextmanager
def two_targets(left, right):
    async_targets = {"first": left, "second": right}
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        side_effect=lambda _, ids, side: (
            [(async_targets[id_], const.SIDE_BOTH) for id_ in ids],
            [],
        ),
    ):
        yield


async def call(hass, service, **data):
    await hass.services.async_call(
        const.DOMAIN, service, {"device_id": "bed", **data}, blocking=True
    )


@pytest.mark.parametrize("matching", [False, True])
async def test_setup_requires_selected_receiver_roles(hass, matching):
    flow = setup_flow(hass, const.BED_TYPE_JIECANG_APP)
    flow._discovery_info = None
    client = jiecang_client("g1") if matching else jiecang_client()
    with ExitStack() as stack:
        bluetooth_patches(stack, client)
        form = await flow.async_step_jiecang_family({"choice": PROFILE})
        schema = form["data_schema"]
        assert schema is not None
        answers = schema({const.CONF_JIECANG_APP_LAYOUT: "standard_2"})
        result = await flow.async_step_profile_questions(answers)
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        await flow.async_step_setup_progress()
        form = await flow.async_step_verify_connection()
        result = await flow.async_step_verify_connection({"action": "finish"})
    if matching:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_JIECANG_APP_PROFILE] == PROFILE
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["step_id"] == "verify_connection"
        assert form["data_schema"].schema["action"].config["options"] == ["retry", "change_app"]


@pytest.mark.parametrize("layout", MOVEMENT)
async def test_setup_layout_controls_and_alarm(hass, layout):
    split = layout in ("split_series", "split_after_bilateral")
    co, controller, client, _ = await attach(hass, layout, ("g1",), massage=not split)
    await async_register_services(hass)
    try:
        bilateral = layout == "standard_4_bilateral"
        payload = b"\0\0" if bilateral else b"\x01"
        covers = _cover_entities_for(hass, co)
        assert set(controller.massage_intensity_zones) == (
            {"head", "right"}
            if split or bilateral or layout == "standard_3_split_upper"
            else {"head", "foot"}
        )
        client.write_gatt_char.reset_mock()
        for cover in covers:
            cover.hass = hass
            cover.async_write_ha_state = Mock()
            await cover.async_open_cover()
            await cover.async_close_cover()
        frames = packets(client)
        expected = {CASES[bytes((op,)) + payload] for op in bytes.fromhex(MOVEMENT[layout])}
        assert set(frames[::3]) == expected
        assert [frame for index, frame in enumerate(frames) if index % 3] == [LONG] * (
            2 * len(expected)
        )

        client.write_gatt_char.reset_mock()
        with target(co):
            await call(
                hass,
                SERVICE_SET_ALARM,
                enabled=True,
                time="06:30:00",
                weekdays=["monday", "wednesday", "friday"],
                wake_action="memory_1",
                head_massage_level=2,
                foot_massage_level=3,
            )
        assert packets(client) == [ALARM]

        client.write_gatt_char.reset_mock()
        with target(co):
            with pytest.raises(ServiceValidationError):
                await call(hass, SERVICE_SAVE_PRESET, preset=1)
            assert not packets(client)
            await call(hass, SERVICE_SAVE_PRESET, preset=1, confirmed=True)
        assert packets(client) == [CASES[b"\x0a\0\0"]] * 3

        client.write_gatt_char.reset_mock()
        with target(co):
            await call(hass, SERVICE_JIECANG_WAKE, preset="memory_2", head_level=1, foot_level=3)
            await call(hass, SERVICE_JIECANG_STOP_WAKE)
        back = bytes.fromhex("f1f1120208021e7e")
        right = bytes.fromhex("f1f1220208022e7e")
        foot = bytes.fromhex("f1f114020804227e")
        burst = [back] * 3 + [SHORT] * 3
        if split:
            burst += [right] * 3 + [SHORT] * 3
        burst += [foot] * 3 + [SHORT] * 3
        assert packets(client) == (
            burst
            + [bytes.fromhex("f1f10d0200000f7e")] * 5
            + [LONG] * (2 if split else 3)
            + [bytes.fromhex("f1f11101081a7e")]
        )
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(
    ("transports", "writer", "name", "wrapped"),
    [
        (("g1",), "g1", "g1", False),
        (("g2",), "g2", None, False),
        (("g3",), "g3", "g3", True),
        (("g1", "g2"), "g2", "g1", False),
        (("g3", "g2"), "g2", "g3", True),
        (("g2", "g3"), "g3", "g3", True),
        (("g1", "g3"), "g3", "g3", False),
    ],
)
async def test_gatt_order_clock_name_and_notifications(hass, transports, writer, name, wrapped):
    co, controller, client, receive = await attach(hass, "standard_2", transports)
    await async_register_services(hass)
    try:
        route = codec.TRANSPORTS[writer]
        assert controller.control_characteristic_uuid == route.write_uuid
        startup = packets(client)
        assert startup == ([frame for _, frame in DREAMOTION_108.bootstrap] if name else [])
        assert route.notify_uuid in [call.args[0] for call in client.start_notify.await_args_list]

        client.write_gatt_char.reset_mock()
        with (
            target(co),
            patch(
                "custom_components.adjustable_bed.beds.jiecang.app.dt_util.now",
                return_value=datetime(2026, 12, 29, 23, 58, 59, tzinfo=UTC),
            ),
        ):
            receive("f2f2500000")
            await hass.async_block_till_done()
            assert packets(client) == []
            receive("f2f250000000")
            await hass.async_block_till_done()
            await call(hass, SERVICE_SYNC_CLOCK)
            assert packets(client) == [CLOCK, CLOCK]

            client.write_gatt_char.reset_mock()
            if name is None:
                with pytest.raises(ServiceValidationError):
                    await call(hass, SERVICE_RENAME, name="Bed9")
                assert packets(client) == []
            else:
                if wrapped:
                    with pytest.raises(ServiceValidationError):
                        await call(hass, SERVICE_RENAME, name="1234567890")
                    assert packets(client) == []
                await call(hass, SERVICE_RENAME, name="Bed9")
                expected = b"\x01\xfc\x07\x04Bed9" if wrapped else b"Bed9"
                assert [write.args for write in client.write_gatt_char.await_args_list] == [
                    (codec.TRANSPORTS[name].name_uuid, expected)
                ] * 2
    finally:
        await co.async_shutdown()


async def test_alarm_reports_hold_flat_and_disabled_accessories(hass):
    co, controller, client, receive = await attach(
        hass,
        "standard_2",
        ("g2",),
        light=False,
        massage=False,
    )
    await async_register_services(hass)
    try:
        assert not controller.supports_massage
        assert not controller.supports_lights
        sensor = next(
            e
            for e in _sensor_entities_for(hass, co)
            if e.unique_id.endswith("dreamotion_alarm_time")
        )
        enabled = next(
            e
            for e in _binary_sensor_entities_for(hass, co)
            if e.unique_id.endswith("dreamotion_alarm_enabled")
        )
        assert (sensor.native_value, enabled.is_on) == ("06:30", True)
        receive("f2f2510801012a061eff0a030000")
        assert sensor.extra_state_attributes["wake_action"] == "memory_1"
        assert sensor.extra_state_attributes.get("head_massage_level") is None
        assert sensor.extra_state_attributes["foot_massage_level"] == 3
        assert controller.protocol_diagnostics["alarm"]["back_level"] == 10
        client.write_gatt_char.reset_mock()
        with target(co):
            with pytest.raises(ServiceValidationError):
                await call(
                    hass,
                    SERVICE_SET_ALARM,
                    enabled=True,
                    time="06:35:00",
                    wake_action="memory_1",
                    head_massage_level=1,
                )
            await call(hass, SERVICE_HOLD_CONTROL, control="flat", duration=0.25)
        assert packets(client) == [bytes.fromhex("f1f10801010a7e")] * 3
    finally:
        await co.async_shutdown()


async def test_light_uses_reported_settings_and_the_app_release_sequence(hass):
    co, _, client, receive = await attach(hass, "standard_4_bilateral", ("g1",))
    try:
        (light,) = _light_entities_for(hass, co)
        light.hass = hass
        light.entity_id = "light.test_bed"
        light.async_write_ha_state = Mock()
        await light.async_added_to_hass()
        client.write_gatt_char.reset_mock()
        assert light.is_on and light.rgb_color == (17, 34, 51)
        await light.async_turn_off()
        assert packets(client) == [
            bytes.fromhex("f1f1520733221164012c00507e"),
            CASES[b"\x0f\0\0"],
            SHORT,
            LONG,
        ]
        receive("123405000000000040")
        assert light.is_on

        buttons = {button.unique_id: button for button in _button_entities_for(hass, co)}
        for name, expected in (
            ("dreamotion_refresh_light", (b"\0\x40\0",) * 2 + (b"\0\x01\0",) * 2),
            ("dreamotion_toggle_automatic_light", (b"\x29\0\0",)),
        ):
            button = next(button for key, button in buttons.items() if key.endswith(name))
            button.hass = hass
            client.write_gatt_char.reset_mock()
            await button.async_press()
            assert packets(client) == [CASES[key] for key in expected]
    finally:
        await co.async_shutdown()


async def test_alarm_stop_cancels_the_queued_right_back_and_wake(hass, monkeypatch):
    co, controller, client, _ = await attach(hass, "split_series", ("g3",))
    await async_register_services(hass)
    ready_for_stop = asyncio.Event()

    async def pause(_milliseconds, cancel):
        if client.write_gatt_char.await_count == 6:
            ready_for_stop.set()
            await cancel.wait()
        return cancel.is_set()

    monkeypatch.setattr(controller, "_pause", pause)
    client.write_gatt_char.reset_mock()
    try:
        with target(co):
            async with asyncio.timeout(2):
                wake = asyncio.create_task(
                    call(
                        hass,
                        SERVICE_JIECANG_WAKE,
                        preset="memory_2",
                        head_level=1,
                        foot_level=3,
                    )
                )
                await ready_for_stop.wait()
                await call(hass, SERVICE_JIECANG_STOP_WAKE)
                await asyncio.gather(wake, return_exceptions=True)
        assert packets(client) == (
            [CASES[b"\x12\x08\x02"]] * 3 + [SHORT] * 3 + [LONG, CASES[b"\x11\x08"]]
        )
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("profile", [PROFILE, "comfort_motion"])
async def test_wake_preflights_massage_on_both_beds(hass, profile):
    left, _, first, _ = await attach(hass, "standard_3_neck", ("g1",))
    right, _, second, _ = await attach(
        hass,
        "standard_2",
        ("g2",),
        address="11:22:33:44:55:67",
        massage=False,
        profile=profile,
    )
    await async_register_services(hass)
    first.write_gatt_char.reset_mock()
    second.write_gatt_char.reset_mock()
    try:
        with two_targets(left, right):
            with pytest.raises(ServiceValidationError):
                await call(hass, SERVICE_JIECANG_WAKE, device_id=["first", "second"], head_level=1)
            assert packets(first) == packets(second) == []
            await call(hass, SERVICE_JIECANG_WAKE, device_id=["first", "second"], preset="flat")
        flat = CASES[b"\x08\x01"]
        assert packets(first) == [flat] * 5 + [LONG] * 2
        assert packets(second) == ([flat] if profile == "comfort_motion" else packets(first))
    finally:
        await left.async_shutdown()
        await right.async_shutdown()


async def test_stop_invalidates_wake_while_another_bed_runs(hass, monkeypatch):
    left, controller, first, _ = await attach(hass, "split_series", ("g1",))
    right, _, second, _ = await attach(hass, "standard_2", ("g2",), address="11:22:33:44:55:67")
    await async_register_services(hass)
    first.write_gatt_char.reset_mock()
    second.write_gatt_char.reset_mock()
    started = asyncio.Event()
    finish = asyncio.Event()

    async def pause(_milliseconds, cancel):
        if packets(first) and not started.is_set():
            started.set()
            await finish.wait()
        return cancel.is_set()

    monkeypatch.setattr(controller, "_pause", pause)
    try:
        with two_targets(left, right):
            async with asyncio.timeout(2):
                batch = asyncio.create_task(
                    call(hass, SERVICE_JIECANG_WAKE, device_id=["first", "second"])
                )
                await started.wait()
                await call(hass, SERVICE_JIECANG_STOP_WAKE, device_id="second")
                finish.set()
                await batch
        assert packets(second) == [CASES[b"\x11\x08"]]
    finally:
        finish.set()
        await left.async_shutdown()
        await right.async_shutdown()


async def test_stop_invalidates_wake_before_validation(hass, monkeypatch):
    coordinator, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    entered_import = asyncio.Event()
    resume_import = asyncio.Event()
    import_modules = app_services.async_import_modules

    async def delayed_import(*args):
        if not entered_import.is_set():
            entered_import.set()
            await resume_import.wait()
        return await import_modules(*args)

    monkeypatch.setattr(app_services, "async_import_modules", delayed_import)
    client.write_gatt_char.reset_mock()
    try:
        with target(coordinator):
            async with asyncio.timeout(2):
                wake = asyncio.create_task(call(hass, SERVICE_JIECANG_WAKE))
                await entered_import.wait()
                await call(hass, SERVICE_JIECANG_STOP_WAKE)
                resume_import.set()
                await wake
        assert packets(client) == [CASES[b"\x11\x08"]]
    finally:
        resume_import.set()
        await coordinator.async_shutdown()


async def test_reconnect_forgets_light_reports_and_power_requests_can_be_noops(hass):
    co, controller, client, receive = await attach(hass, "standard_2", ("g2",))
    try:
        receive("f2f25300000000")
        timer = next(
            entity
            for entity in _select_entities_for(hass, co)
            if entity.translation_key == "light_timer"
        )
        assert timer.available
        assert timer.current_option == "300"
        assert co.controller_state[AUTOMATIC_LIGHT] is True
        assert co.controller_state[LIGHT_LEVEL] == 100
        await controller.stop_notify()
        client.start_notify.side_effect = None
        await controller.start_notify()
        uuid, fresh = client.start_notify.await_args.args
        characteristic = client.services.get_characteristic(uuid)
        assert all(
            co.controller_state.get(key) is None
            for key in (
                AUTOMATIC_LIGHT,
                LIGHT_LEVEL,
                LIGHT_TIMER_OPTION,
                UNDER_BED_LIGHTS_ON,
                UNDER_BED_LIGHTS_RGB,
            )
        )

        client.write_gatt_char.reset_mock()
        (light,) = _light_entities_for(hass, co)
        receive("f2f2520733221164012c010000")
        fresh(characteristic, bytearray.fromhex("123405000000000040"))
        assert not light.available
        assert not timer.available
        assert timer.current_option is None
        await controller.lights_on()
        fresh(characteristic, bytearray.fromhex("123405000000000000"))
        await controller.lights_off()
        assert packets(client) == []

        fresh(characteristic, bytearray.fromhex("f2f2520733221164012c000000"))
        fresh(characteristic, bytearray.fromhex("f2f25300ff0000"))
        assert light.available
        assert timer.available
        assert co.controller_state[AUTOMATIC_LIGHT] is False
        assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (17, 34, 51)

        await controller.lights_on()
        assert packets(client) == [
            bytes.fromhex("f1f1520733221164012c01517e"),
            CASES[b"\x0f\0\0"],
            SHORT,
            LONG,
        ]
        client.write_gatt_char.reset_mock()
        await timer.async_select_option("600")
        assert packets(client) == [bytes.fromhex("f1f15207332211640258017e7e")] * 2
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("action", ["wake", "alarm", "massage"])
async def test_late_writes_and_notifications_belong_to_the_original_link(
    hass,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    action,
):
    co, _, old, receive_old = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    link = jiecang_client("g2")
    link.mtu_size = 23
    link.write_gatt_char = AsyncMock()
    link.stop_notify = AsyncMock()
    uuid = codec.TRANSPORTS["g2"].notify_uuid
    sender = next(iter(link.services)).get_characteristic(uuid)

    async def subscribe(_uuid, callback):
        for report in (
            REPORTS[0],
            "f2f2520703020132025800007e",
            "aaaa06000200020000",
            "f2f25300ff0000",
            REPORTS[3],
        ):
            callback(sender, bytearray.fromhex(report))

    link.start_notify = AsyncMock(side_effect=subscribe)
    mock_async_ble_device_from_address.return_value.address = co.address
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = link
    submitted = asyncio.Event()
    complete = asyncio.Event()

    async def write(*_args, **_kwargs):
        submitted.set()
        await complete.wait()

    old.write_gatt_char.side_effect = write

    async def command():
        if action == "wake":
            await call(hass, SERVICE_JIECANG_WAKE, preset="memory_2", head_level=1)
        elif action == "alarm":
            await call(hass, SERVICE_SET_ALARM, enabled=True, time="09:20:00", wake_action="flat")
        else:
            await co.async_execute_controller_command(
                lambda controller: controller.set_massage_intensity("head", 3)
            )

    try:
        with target(co):
            async with asyncio.timeout(4):
                old_command = asyncio.create_task(command())
                try:
                    await submitted.wait()
                    old.is_connected = False
                    co._on_disconnect(old)
                    assert await co.async_connect()
                    assert co.client is link
                    keys = (
                        ALARM_STATE,
                        AUTOMATIC_LIGHT,
                        LIGHT_TIMER_OPTION,
                        massage_intensity("head"),
                    )
                    fresh = tuple(co.controller_state[key] for key in keys)
                    assert fresh[1:] == (False, "600", 1)
                    for raw in (REPORTS[2], "aaaa06000400040040", "f2f25300000000"):
                        receive_old(raw)
                finally:
                    complete.set()
                    (outcome,) = await asyncio.gather(old_command, return_exceptions=True)
                assert isinstance(outcome, HomeAssistantError)
                assert packets(link) == []
                assert tuple(co.controller_state[key] for key in keys) == fresh

                await call(hass, SERVICE_JIECANG_WAKE, preset="flat")
                assert packets(link) == [CASES[b"\x08\x01"]] * 5 + [LONG] * 2
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(("duration", "ack_ms"), [(350, 0), (3000, 0), (110, 30), (300, 100)])
async def test_finite_move_refreshes_until_its_deadline(hass, monkeypatch, duration, ack_ms):
    co, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    monkeypatch.setattr(JiecangProfileController, "_pause", staticmethod(REAL_PAUSE))
    writes = []
    try:
        with target(co), virtual_clock() as clock:

            async def write(_uuid, frame, **_kwargs):
                writes.append((round(clock.time() * 1000), frame))
                if frame != LONG and ack_ms:
                    await asyncio.sleep(ack_ms / 1000)

            client.write_gatt_char.side_effect = write
            await call(hass, SERVICE_TIMED_MOVE, motor="back", direction="up", duration_ms=duration)
        assert writes == [(offset, CASES[b"\x01\x01"]) for offset in range(0, duration, 100)] + [
            (duration + 50, LONG),
            (duration + 150, LONG),
        ]
    finally:
        await co.async_shutdown()


async def test_receiver_cancelled_last_direction_write_is_not_a_successful_move(hass, monkeypatch):
    co, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    monkeypatch.setattr(JiecangProfileController, "_pause", staticmethod(REAL_PAUSE))
    writes = []
    try:
        with target(co), virtual_clock() as clock:
            async def write(_uuid, frame, **_kwargs):
                writes.append((round(clock.time() * 1000), frame))
                if len(writes) == 2:
                    await asyncio.sleep(0.030)
                    raise asyncio.CancelledError

            client.write_gatt_char.side_effect = write
            with pytest.raises(HomeAssistantError) as err:
                await call(hass, SERVICE_TIMED_MOVE, motor="back", direction="up", duration_ms=110)
        assert err.value.translation_key == "bluetooth_command_failed"
        up = CASES[b"\x01\x01"]
        assert writes == [(0, up), (100, up), (160, LONG), (260, LONG)]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(
    ("failure", "on_timeout"),
    [(ConnectionError, False), (asyncio.CancelledError, False), (ConnectionError, True)],
)
async def test_failed_release_on_live_receiver_still_attempts_the_second(hass, failure, on_timeout):
    co, controller, client, _ = await attach(hass, "standard_2", ("g2",))

    async def write(_uuid, frame, **_kwargs):
        if frame == LONG and packets(client).count(LONG) == 1:
            if on_timeout:  # The backend translates its cancellation into a connection error.
                with suppress(asyncio.CancelledError):
                    await asyncio.sleep(17)
            raise failure

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock(), pytest.raises(HomeAssistantError) as err:
            await controller.stop_all()
        assert err.value.translation_key == "bed_stop_unconfirmed"
        assert packets(client) == [LONG, LONG]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(("stall", "absorb"), [(1, False), (2, False), (3, False), (1, True), (2, True)])
async def test_timed_move_reports_stalled_writes_and_attempts_both_releases(hass, monkeypatch, stall, absorb):
    co, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    monkeypatch.setattr(JiecangProfileController, "_pause", staticmethod(REAL_PAUSE))
    writes = []
    try:
        with target(co), virtual_clock() as clock:
            async def write(_uuid, frame, **_kwargs):
                writes.append((round(clock.time() * 1000), frame))
                if len(writes) == stall:
                    try:
                        await asyncio.sleep(17)
                    except asyncio.CancelledError:
                        if not absorb:
                            raise
                        await asyncio.sleep(0)

            client.write_gatt_char.side_effect = write
            with pytest.raises(BedCommandTimedOutError):
                await call(hass, SERVICE_TIMED_MOVE, motor="back", direction="up", duration_ms=100)
            assert clock.time() < 6
        assert writes[:2] == [(0, CASES[b"\x01\x01"]), (150, LONG)]
        assert [frame for _, frame in writes[2:]] == [LONG]
        if stall != 2:
            assert writes[2][0] == 250
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("action", ["preset", "alarm"])
async def test_yoga_is_rechecked_at_the_writer(hass, action):
    co, controller, client, receive = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)
    waiting = asyncio.Event()
    acquire = controller._ble_lock.acquire

    async def acquire_after_report():
        waiting.set()
        return await acquire()

    async def send():
        if action == "alarm":
            await call(hass, SERVICE_SET_ALARM, enabled=True, time="09:30:00", wake_action="yoga")
        else:
            button = next(
                e for e in _button_entities_for(hass, co) if e.unique_id.endswith("_preset_yoga")
            )
            button.hass = hass
            await button.async_press()

    try:
        client.write_gatt_char.reset_mock()
        with target(co):
            async with asyncio.timeout(2):
                async with controller._ble_lock:
                    with patch.object(
                        controller._ble_lock, "acquire", side_effect=acquire_after_report
                    ):
                        command = asyncio.create_task(send())
                        await waiting.wait()
                        receive("f2f20e00040000")
                with pytest.raises(ServiceValidationError):
                    await command
        assert not packets(client)
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("failure", [ConnectionError, asyncio.CancelledError])
@pytest.mark.parametrize("rejected", [1, 2])
async def test_preset_requires_both_the_key_and_release(hass, failure, rejected):
    co, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)

    async def write(_uuid, frame, **_kwargs):
        if len(packets(client)) == rejected:
            raise failure

    client.write_gatt_char.side_effect = write
    try:
        with target(co), pytest.raises(HomeAssistantError) as err:
            await call(hass, SERVICE_GOTO_PRESET, preset=1)
        assert err.value.translation_key == ("bluetooth_command_failed" if rejected == 1 else "bed_stop_unconfirmed")
        assert packets(client) == [CASES[b"\x0b\0\0"], LONG]
    finally:
        await co.async_shutdown()


async def test_recall_reports_a_lost_link_during_cleanup(hass):
    co, _, client, _ = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)

    async def drop(*_args, **_kwargs):
        client.is_connected = False

    client.write_gatt_char.side_effect = drop
    try:
        with target(co), pytest.raises(HomeAssistantError) as err:
            await call(hass, SERVICE_GOTO_PRESET, preset=1)
        assert err.value.translation_key == "bed_not_connected"
        assert packets(client) == [CASES[b"\x0b\0\0"]]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
async def test_submitted_yoga_is_released_when_gatt_write_fails(hass, failure):
    co, controller, client, _ = await attach(hass, "standard_2", ("g2",))
    yoga = bytes.fromhex("f1f1280200002a7e")

    async def write(_uuid, frame, **_kwargs):
        if frame == yoga:
            await asyncio.sleep(0)
            raise failure

    client.write_gatt_char.side_effect = write
    try:
        with pytest.raises(BleakError if failure is asyncio.CancelledError else failure):
            await controller.preset_yoga()
        assert packets(client) == [yoga, LONG]
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("outcome", ["failed", "reported", "stopped", "power", "power_failed"])
async def test_light_setting_settles_all_repeats_together(hass, outcome):
    co, controller, client, receive = await attach(hass, "standard_2", ("g2",))
    client.write_gatt_char.reset_mock()

    async def write(_uuid, _frame, **_kwargs):
        if client.write_gatt_char.await_count == 1:
            if outcome == "reported":
                receive("f2f2520703020132025801007e")
            elif outcome == "stopped":
                co.cancel_command.set()
            elif outcome in ("power", "power_failed"):
                receive("aaaa05000000000000")
        elif outcome in ("failed", "power_failed"):
            raise TimeoutError("missed the timer repeat")

    client.write_gatt_char.side_effect = write
    try:
        timer = next(e for e in _select_entities_for(hass, co) if e.translation_key == "light_timer")
        availability = []
        unregister = co.register_controller_state_callback(lambda _: availability.append(timer.available))
        task = co.async_execute_controller_command(lambda bed: bed.set_light_timer("1800"))
        if outcome in ("failed", "power_failed"):
            with pytest.raises(HomeAssistantError):
                await task
        else:
            await task
        assert client.write_gatt_char.await_count == (1 if outcome == "stopped" else 2)
        if outcome.startswith("power"):
            assert co.controller_state[UNDER_BED_LIGHTS_ON] is False
        if outcome == "power":
            assert co.controller_state[LIGHT_TIMER_OPTION] == "1800"
            assert controller.default_light_rgb_color == (17, 34, 51)
        elif outcome == "reported":
            assert co.controller_state[LIGHT_TIMER_OPTION] == "600"
            assert controller.default_light_rgb_color == (1, 2, 3)
        else:
            assert co.controller_state.get(LIGHT_TIMER_OPTION) is None
            assert controller.default_light_rgb_color is None
            assert not availability[-1]
            receive(REPORTS[2])
            assert availability[-1]
            assert co.controller_state[LIGHT_TIMER_OPTION] == "300"
            assert controller.default_light_rgb_color == (17, 34, 51)
    finally:
        unregister()
        await co.async_shutdown()


async def test_stop_during_pending_light_repeat_does_not_confirm_the_timer(hass):
    co, controller, client, _ = await attach(hass, "standard_2", ("g2",))
    pending = asyncio.Event()
    client.write_gatt_char.reset_mock()

    async def write(_uuid, frame, **_kwargs):
        if frame.startswith(bytes.fromhex("f1f152")) and client.write_gatt_char.await_count == 2:
            pending.set()
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(co.async_execute_controller_command(lambda bed: bed.set_light_timer("1800")))
    try:
        async with asyncio.timeout(3):
            await pending.wait()
            await co.async_stop_command()
            await task
        assert co.controller_state.get(LIGHT_TIMER_OPTION) is None
        assert controller.default_light_rgb_color is None
    finally:
        await co.async_shutdown()


async def test_newer_massage_and_light_reports_win_during_a_write(hass):
    co, _, client, receive = await attach(hass, "standard_2", ("g2",))

    async def report(_uuid, frame, **_kwargs):
        if frame.startswith(bytes.fromhex("f1f112")):
            receive("aaaa06000200020040")
        elif frame.startswith(bytes.fromhex("f1f152")):
            receive("f2f2520703020132025801007e")

    client.write_gatt_char.side_effect = report
    try:
        await co.async_execute_controller_command(lambda bed: bed.set_massage_intensity("head", 3))
        await co.async_execute_controller_command(lambda bed: bed.lights_off())
        assert co.controller_state[massage_intensity("head")] == 1
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (1, 2, 3)
        assert co.controller_state[LIGHT_TIMER_OPTION] == "600"

        client.write_gatt_char.reset_mock(side_effect=True)
        await co.async_execute_controller_command(lambda bed: bed.lights_on())
        assert not packets(client)
    finally:
        await co.async_shutdown()


async def test_alarm_report_during_write_preserves_received_settings(hass):
    co, _, client, receive = await attach(hass, "standard_2", ("g2",))
    await async_register_services(hass)

    async def written(_uuid, _frame, **_kwargs):
        receive("f2f25108010000060f030000727e")

    client.write_gatt_char.side_effect = written
    try:
        with target(co):
            await call(hass, SERVICE_SET_ALARM, enabled=True, time="09:30:00", wake_action="yoga")
        sensor = next(
            e
            for e in _sensor_entities_for(hass, co)
            if e.unique_id.endswith("dreamotion_alarm_time")
        )
        assert sensor.native_value == "06:15"
        assert sensor.extra_state_attributes["wake_action"] == "memory_1"
    finally:
        await co.async_shutdown()


def test_codec_matches_current_literals_and_retains_baseline_release_order():
    for key, frame in CASES.items():
        assert codec.frame(key[0], key[1:]) == frame
    assert DREAMOTION_108.hold.releases == ((50, LONG), (150, LONG))
    assert not DREAMOTION_108.hold.final_frame
    assert DREAMOTION.hold.releases == ((100, SHORT), (800, LONG))
    assert DREAMOTION.hold.final_frame
    assert DREAMOTION.recall.release_after_ms == 800
    assert DREAMOTION_108.recall.release_after_ms == 500
    assert codec.rgb(17, 34, 51, 100, 300, True) == bytes.fromhex("f1f1520733221164012c01517e")
    assert codec.clock(datetime(1970, 1, 1, tzinfo=UTC)) == bytes.fromhex(
        "f1f15007000101040000005d7e"
    )


@pytest.mark.parametrize(
    ("layout", "foot", "ends"),
    [
        ("standard_3_split_upper", 300, (1300, 1390, 1420)),
        ("split_series", 500, (1390, 1420)),
        ("split_after_bilateral", 500, (1390, 1420)),
    ],
)
def test_split_wake_alarm_deadlines(layout, foot, ends):
    schedule = wake_schedule(DREAMOTION_108, layout, "memory_2", 1, 3)

    def offsets(hex_bytes):
        return tuple(offset for offset, frame in schedule if frame == bytes.fromhex(hex_bytes))

    assert offsets("f1f1120208021e7e") == (0, 30, 60)
    assert offsets("f1f1220208022e7e") == ((180, 210, 240) if foot == 500 else ())
    assert offsets("f1f114020804227e") == (foot, foot + 30, foot + 60)
    assert offsets("f1f10d0200000f7e") == (800, 830, 860, 890, 920)
    assert offsets(LONG.hex()) == ends
