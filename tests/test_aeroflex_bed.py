"""Aeroflex Bed layouts, mandatory read-only setup and connection-owned wire."""

import asyncio
from contextlib import ExitStack
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat import aeroflex
from custom_components.adjustable_bed.card import CardRole, motor_card
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.error_helpers import raises_key
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import _tool, intervals, leased_hold, virtual_clock
from tests.test_vibradorm_family_flow import bluetooth_patches

ADDRESS = "11:22:33:44:55:66"
OTHER = "11:22:33:44:55:67"
W = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
W2 = (
    "0000fee9-0000-1000-8000-00805f9b34bb",
    "d44bc439-abfd-45a2-b575-925416129622",
    "d44bc439-abfd-45a2-b575-925416129611",
)
N = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
ROUTES = {"w1": W, "w2": W2, "n1": N}


def settings(route="w1", model="6BRM", **overrides):
    return {
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: const.BED_TYPE_AEROFLEX_BED,
        const.CONF_AEROFLEX_TRANSPORT: route,
        const.CONF_AEROFLEX_RECEIVER: ADDRESS,
        const.CONF_PRODUCT_TYPE: model,
        const.CONF_MOTOR_PULSE_COUNT: 1,
        **overrides,
    }


def advertisement(name="6BRM-bed", service=W[0]):
    return SimpleNamespace(
        name=name,
        raw=bytes((len(name) + 1, 9)) + name.encode(),
        address=ADDRESS,
        connectable=True,
        manufacturer_data={},
        service_data={},
        service_uuids=[service],
        rssi=-65,
        source="local-hci0",
    )


def client(*routes, modes=("write", "write-without-response"), incomplete=None):
    gatt = {
        "services": {
            service: [writer] if service == incomplete else [writer, reader]
            for service, writer, reader in routes
        },
        "properties": {
            **{writer: list(modes) for _, writer, _ in routes},
            **{reader: ["notify"] for _, _, reader in routes},
        },
    }
    target = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=_tool().FakeServices(gatt),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        target.is_connected = False

    target.disconnect = AsyncMock(side_effect=disconnect)
    return target


def writes(target):
    return [
        (call.args[0].uuid, call.args[1].hex(), call.kwargs["response"])
        for call in target.write_gatt_char.await_args_list
    ]


def model_controller(target, layout, route="w1"):
    coordinator = MagicMock(address=ADDRESS, client=target, cancel_command=asyncio.Event(), position_started_at=None, motor_pulse_count=1)
    coordinator.entry.data = settings(route, layout)
    return aeroflex.AeroflexBedController(coordinator)


async def test_name_selected_layout_admits_its_raw_legacy_motor_and_flat():
    target = client(N)
    controller = model_controller(target, "TWRM", "n1")
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="TWRM-bed"), virtual_clock():
        await controller.start_notify()
        await controller.move_back_up()
        await controller.preset_flat()
    assert [frame for _, frame, _ in writes(target)] == ["34", "6e", "32", "6e"]


async def test_reset_control_is_confirmed_and_keeps_the_selected_writer():
    target = client(W)
    controller = model_controller(target, "MLRM")
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="MLRM-bed"), virtual_clock():
        await controller.start_notify()
        spec = next(spec for spec in controller.controller_button_specs if spec.name == "Reset bed settings")
        assert spec.requires_confirmation and spec.enforce_confirmation and spec.hold is None
        await spec.press_fn(controller)
    assert [frame for _, frame, _ in writes(target)] == ["6e02010071", "6e010062d1", "6e01006edd"]


async def test_settings_are_confirmed_on_the_same_raw_connection():
    target = client(N)
    controller = model_controller(target, "V4RM", "n1")
    now = datetime(2026, 12, 5, 6, 59, tzinfo=UTC)
    alarm = AlarmRequest(enabled=True, hour=7, wake_action="tv", massage=True, reference_time=now)
    replies = {
        "6e08010178": "6e09010078", "6e0a000179": "6e0e00017d", "6e1a000088": "6e1a000189",
        "6e060077eb": "6e07010177", "6e06000074": "6e07010278", "6e1d000c97": "6e1a00028a",
    }

    async def respond(_characteristic, frame, **_kwargs):
        if packet := replies.get(frame.hex()):
            sender, callback = target.start_notify.await_args.args
            callback(sender, bytearray.fromhex(packet))

    target.write_gatt_char.side_effect = respond
    with (
        patch.object(aeroflex, "async_last_advertised_local_name", return_value="V4RM"),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.start_notify()
        assert not controller.supports_light_color_control
        await controller.async_refresh_diagnostics()
        await controller.configure_alarm(alarm)
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
        await controller.set_light_color((1, 221, 255))
        assert controller.supports_light_timer and controller.controller_number_specs == ()
        await controller.set_light_timer("300 s")
        await controller.set_aroma((1, 60, 12))
    assert [frame for _, frame, _ in writes(target)] == [
        "6e08010178", "6e0a000179", "6e1a000088", "6e05010074", "6e060077eb",
        "6e05000073", "6e06000074", "6e0cff017a6e0dddff57", "6e0b012ca6",
        "6e1b00018a", "6e1c003cc6", "6e1d000c97",
    ]


async def test_otrm_alarms_offer_the_app_presets_and_ignore_the_memory_tag():
    target = client(N)
    controller = model_controller(target, "OTRM", "n1")
    capability = controller.alarm_capability
    assert capability is not None
    assert capability.wake_actions == ("anti_snore", "zero_g", "none")
    assert capability.massage_zones == ("both", "head", "feet")
    assert controller.is_memory_slot_recallable(1)
    now = datetime(2026, 12, 5, 6, 59, tzinfo=UTC)
    for zone in (None, "head", "feet", "both"):
        with raises_key("aeroflex_settings"):
            controller.validate_alarm(AlarmRequest(
                enabled=True, hour=7, wake_action="memory_1", massage=zone is not None,
                massage_zone=zone, reference_time=now,
            ))
    assert writes(target) == []

    async def respond(_characteristic, frame, **_kwargs):
        if frame.hex() == "6e06007cf0":
            sender, receive = target.start_notify.await_args.args
            receive(sender, bytearray.fromhex("6e07010177"))

    target.write_gatt_char.side_effect = respond
    alarm = AlarmRequest(
        enabled=True, hour=7, wake_action="zero_g", massage=True,
        massage_zone="head", reference_time=now,
    )
    with (
        patch.object(aeroflex, "async_last_advertised_local_name", return_value="OTRM"),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.start_notify()
        sender, receive = target.start_notify.await_args.args
        receive(sender, bytearray.fromhex("6e09010078"))
        controller.validate_alarm(alarm)
        await controller.configure_alarm(alarm)
    assert [frame for _, frame, _ in writes(target)] == ["6e05010074", "6e06007cf0"]


@pytest.mark.parametrize(
    ("route", "gatt", "expected"),
    [
        ("w1", W, ["6e02010071", "6e01002e9d", "6e01006edd", "6e01002b9a", "6e01006edd"]),
        ("n1", N, ["2e", "6e", "2b", "6e"]),
    ],
)
async def test_otrm_status_three_has_distinct_memory_recall_and_confirmed_save(route, gatt, expected):
    target = client(gatt)
    controller = model_controller(target, "OTRM", route)
    with (
        patch.object(aeroflex, "async_last_advertised_local_name", return_value="OTRM"),
        virtual_clock(),
    ):
        await controller.start_notify()
        assert controller.is_memory_slot_recallable(1)
        assert controller.is_memory_slot_programmable(1)
        specs = {spec.key: spec for spec in controller.controller_button_specs}
        save = specs["program_memory_1"]
        assert save.requires_confirmation and save.enforce_confirmation and save.hold is None
        assert save.confirmed_press_fn is not None
        with raises_key("button_confirmation_required"):
            await save.press_fn(controller)
        await controller.preset_memory(1)
        await save.confirmed_press_fn(controller)
    assert [frame for _, frame, _ in writes(target)] == expected


async def test_status_three_off_gestures_use_their_own_controls():
    light = client(W)
    light_controller = model_controller(light, "W3RM")
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="W3RM"), virtual_clock():
        await light_controller.start_notify()
        assert light_controller.supports_explicit_light_off_control
        await light_controller.lights_toggle()
        await light_controller.lights_off()
    assert [frame for _, frame, _ in writes(light)] == [
        "6e02010071", "6e01003cab", "6e01006edd", "6e010075e4", "6e01006edd",
    ]

    massage = client(N)
    massage_controller = model_controller(massage, "OTRM", "n1")
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="OTRM"), virtual_clock():
        await massage_controller.start_notify()
        assert massage_controller.supports_massage_off_control
        await massage_controller.massage_off()
    assert [frame for _, frame, _ in writes(massage)] == ["47", "6e"]


async def test_discovered_lamp_is_reprobed_on_a_replacement_connection():
    original = client(W)
    controller = model_controller(original, "U3RM")
    target = client(W)
    replacement = model_controller(target, "U3RM")

    async def respond(_characteristic, frame, **_kwargs):
        if frame.hex() == "6e0a000179":
            sender, notify = target.start_notify.await_args.args
            notify(sender, bytearray.fromhex("6e0e00037f"))

    target.write_gatt_char.side_effect = respond
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="U3RM"), virtual_clock():
        await controller.start_notify()
        assert not controller.supports_light_timer
        sender, notify = original.start_notify.await_args.args
        notify(sender, bytearray.fromhex("6e0e00017d"))
        assert controller.supports_light_timer
        controller.on_disconnect()
        replacement.restore_persisted_app_state(controller.persisted_app_state)
        assert not replacement.supports_light_state_feedback
        assert replacement.supports_light_color_control and replacement.supports_explicit_light_off_control
        assert replacement.light_timer_options[0] == "Always On"
        assert replacement.light_timer_options[1:] == [f"{seconds} s" for seconds in range(1, 301)]

        await replacement.start_notify()
        assert replacement.supports_light_state_feedback and replacement.supports_light_color_control
        await replacement.lights_off()
        await replacement.set_light_color((1, 221, 255))
        await replacement.set_light_timer("Always On")

    assert [frame for _, frame, _ in writes(target)] == [
        "6e02010071", "6e0a000179", "6e01003cab", "6e01006edd", "6e0cff017a6e0dddff57", "6e0b000079",
    ]


async def test_saved_lamp_capability_does_not_admit_power_without_a_fresh_reply():
    target = client(W)
    controller = model_controller(target, "U3RM")
    controller.restore_persisted_app_state({"led_discovered": True})
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="U3RM"), virtual_clock():
        await controller.start_notify()
        with raises_key("aeroflex_settings"):
            await controller.lights_off()
    assert [frame for _, frame, _ in writes(target)] == ["6e02010071", "6e0a000179", "6e0a000179"]


@pytest.mark.parametrize(
    ("layout", "scenario", "moves"),
    [
        (
            "6BRM",
            "aeroflex_bed",
            ("6e01002493", "6e01002594", "6e01002695", "6e01002796", "6e01002998", "6e01002a99"),
        ),
        (
            "6BRM",
            "aeroflex_bed:6BRM:w2",
            ("6e01002493", "6e01002594", "6e01002695", "6e01002796", "6e01002998", "6e01002a99"),
        ),
        ("6BRM", "aeroflex_bed:6BRM:n1", ("34", "37", "36", "41", "38", "39")),
        ("A3RM", "aeroflex_bed:A3RM:n1", ("35", "38", "37", "41", "36", "39")),
        (
            "U3RM",
            "aeroflex_bed:U3RM:w1",
            (
                "6e01002493",
                "6e01002594",
                "6e01002695",
                "6e01002796",
                "6e01003fae",
                "6e010040af",
                "6e010041b0",
                "6e010042b1",
                "6e010071e0",
                "6e010072e1",
            ),
        ),
    ],
)
async def test_signed_movement_frames_and_poll_owned_release(layout, scenario, moves):
    async def hold(controller, *, control):
        await controller.hold_control(control, 1000)

    names = {
        "6BRM": ("back_up", "back_down", "legs_up", "legs_down", "both_up", "both_down"),
        "A3RM": ("back_up", "back_down", "legs_up", "legs_down", "both_up", "both_down"),
        "U3RM": (
            "back_up",
            "back_down",
            "legs_up",
            "legs_down",
            "lumbar_up",
            "lumbar_down",
            "tilt_up",
            "tilt_down",
            "lounge_up",
            "lounge_down",
        ),
    }
    for control, literal in zip(names[layout], moves, strict=True):
        wire = await leased_hold(
            scenario, partial(hold, control=control), end_after_s=0.25, end="expire"
        )
        assert {item.data.hex() for item in wire.held} == {literal}
        assert intervals(wire.held) == {107}
        assert [item.data.hex() for item in wire.after] == [
            "6e" if len(literal) == 2 else "6e01006edd"
        ]
        assert wire.after[0].at_ms == wire.held[-1].at_ms + 157


@pytest.mark.parametrize(
    ("route", "roles", "props", "response"),
    [
        ("w1", (N, W2, W), ("write", "write-without-response"), False),
        ("w2", (N, W2), ("write",), True),
        ("n1", (N,), ("write-without-response",), False),
    ],
)
async def test_ordered_routes_and_android_write_default(route, roles, props, response):
    target = client(*roles, modes=props)
    link = aeroflex.select_receiver(target, settings(route), "qrrm")
    assert (link.write.uuid, link.receive.uuid) == ROUTES[route][1:]
    assert link.response is response


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_type",
        "partial_first",
        "no_writer",
        "wrong_peer",
        "wrong_model",
        "no_name",
        "missing_confirm",
    ],
)
async def test_prewrite_gate_rejects_unqualified_connections(fault):
    data = settings("w2")
    target = client(W2)
    name = "6BRM"
    if fault == "wrong_type":
        target = client(N)
    elif fault == "partial_first":
        target = client(W2, W, incomplete=W[0])
        data[const.CONF_AEROFLEX_TRANSPORT] = "w1"
    elif fault == "no_writer":
        target = client(W2, modes=("read",))
    elif fault == "wrong_peer":
        target.address = OTHER
    elif fault == "wrong_model":
        name = "A3RM"
    elif fault == "no_name":
        name = None
    else:
        data.pop(const.CONF_AEROFLEX_RECEIVER)
    with pytest.raises(BedNotConnectedError):
        aeroflex.select_receiver(target, data, name)
    assert not writes(target)


@pytest.mark.parametrize(
    ("name", "service", "candidate"),
    (
        ("6BRM-bed", W[0], True),
        ("6brm-bed", N[0], True),
        ("QRRM", W2[0], True),
        ("6BR-device", N[0], False),
        ("6BRM-bed", "0000180a-0000-1000-8000-00805f9b34fb", False),
        ("Other bed", W[0], False),
    ),
)
def test_shared_name_and_service_only_offer_the_app(name, service, candidate):
    detected = detect_bed_type_detailed(advertisement(name, service))
    assert (
        const.BED_TYPE_AEROFLEX_BED in {detected.bed_type, *(detected.ambiguous_types or ())}
    ) is candidate
    if detected.bed_type == const.BED_TYPE_AEROFLEX_BED:
        assert detected.confidence < 0.5


@pytest.mark.parametrize(
    ("supported", "proxy", "wrong_cached_peer"),
    [
        (True, False, False),
        (False, False, False),
        (True, True, False),
        (False, True, False),
        (True, True, True),
    ],
)
async def test_reconfigure_checks_physical_gatt_before_saving(
    hass,
    enable_custom_integrations,
    supported,
    proxy,
    wrong_cached_peer,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        version=5,
        data=settings("n1"),
    )
    entry.add_to_hass(hass)
    probe = client(W if supported else W2)
    if proxy:
        as_proxy(probe, caching=wrong_cached_peer, clearing=wrong_cached_peer)
    if wrong_cached_peer:
        probe.address = OTHER
    flow = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, probe)
        if wrong_cached_peer:
            connect.side_effect = [probe, as_proxy(client(W), caching=True, clearing=True)]
        stack.enter_context(
            patch.object(bluetooth, "async_last_service_info", return_value=advertisement())
        )
        result = await flow.async_init(
            const.DOMAIN,
            context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        flow_id = result["flow_id"]
        result = await past_fitting_apps(hass, result)
        assert result["step_id"] == "reconfigure_bed_type"
        result = await flow.async_configure(
            flow_id, {const.CONF_BED_TYPE: const.BED_TYPE_AEROFLEX_BED}
        )
        assert result["step_id"] == "profile_questions"
        answers = {
            k: settings()[k]
            for k in (
                const.CONF_PRODUCT_TYPE,
                const.CONF_AEROFLEX_RECEIVER,
                const.CONF_AEROFLEX_TRANSPORT,
            )
        }
        result = await flow.async_configure(flow_id, answers)
        assert result["step_id"] == "migration_check"
        await hass.async_block_till_done()
        result = await flow.async_configure(flow_id)
        connect.assert_awaited_once()
        assert connect.await_args.kwargs["use_services_cache"] is False
        assert not writes(probe)
        if proxy:
            probe.clear_cache.assert_not_awaited()
        assert entry.data[const.CONF_AEROFLEX_TRANSPORT] == "n1"
        if supported and not wrong_cached_peer:
            assert result["step_id"] == "migration_confirm"
            result = await flow.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_AEROFLEX_TRANSPORT] == "w1"
        else:
            assert result["step_id"] == "migration_check_failed"


async def test_registered_hold_memory_and_release_actions(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_establish_connection,
    monkeypatch,
):
    from homeassistant.helpers import device_registry as dr

    target = client(N)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = target
    monkeypatch.setattr(
        bluetooth, "async_last_service_info", lambda *_a, **_kw: advertisement("QRRM", N[0])
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Aeroflex",
        unique_id=ADDRESS,
        version=5,
        data=settings("n1", "A3RM", connection_mode="always"),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert target.start_notify.await_args.args[0].uuid == N[2]
    assert not writes(target)
    with virtual_clock():
        for action, payload in (
            ("hold_control", {"control": "both_down", "duration": 0.2}),
            ("goto_preset", {"preset": 1}),
        ):
            await hass.services.async_call(
                const.DOMAIN,
                action,
                {"device_id": device.id, **payload},
                blocking=True,
            )
    assert writes(target) == [(N[1], value, False) for value in ("39", "39", "6e", "42", "6e")]

    target.write_gatt_char.reset_mock()
    moved = asyncio.Event()

    async def record_move(_char, frame, **_kwargs):
        if frame == bytes.fromhex("35"):
            moved.set()

    target.write_gatt_char.side_effect = record_move
    with virtual_clock():
        moving = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {"device_id": device.id, "control": "back_up", "duration": 5},
                blocking=True,
            )
        )
        await moved.wait()
        await hass.services.async_call(
            const.DOMAIN,
            "stop_all",
            {"device_id": device.id},
            blocking=True,
        )
        await moving
    assert writes(target) == [(N[1], "35", False), (N[1], "6e", False)]


@pytest.mark.parametrize(
    ("layout", "slot", "operand"),
    [("6BRM", 1, None), ("A3RM", 1, "2b"), ("A3RM", 2, "2c"), ("U3RM", 1, "2b")],
)
async def test_registered_save_preset_uses_the_layouts_writable_slots(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_establish_connection,
    monkeypatch,
    layout,
    slot,
    operand,
):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    target = client(N)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = target
    monkeypatch.setattr(
        bluetooth, "async_last_service_info", lambda *_a, **_kw: advertisement("QRRM", N[0])
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Aeroflex",
        unique_id=ADDRESS,
        version=5,
        data=settings("n1", layout, connection_mode="always"),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    async def save(*, confirmed: bool = False) -> None:
        await hass.services.async_call(
            const.DOMAIN,
            "save_preset",
            {"device_id": device.id, "preset": slot, "confirmed": confirmed},
            blocking=True,
        )

    with virtual_clock():
        if operand is None:
            with pytest.raises(ServiceValidationError) as error:
                await save()
            assert error.value.translation_key == "memory_programming_not_supported"
        else:
            with pytest.raises(ServiceValidationError) as error:
                await save()
            assert error.value.translation_key == "button_confirmation_required"
            assert not writes(target)
            await save(confirmed=True)

    expected = [(N[1], operand, False), (N[1], "6e", False)] if operand is not None else []
    assert writes(target) == expected
    if operand is not None:
        target.write_gatt_char.reset_mock()
        [button] = [
            entity
            for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if entity.translation_key == f"program_memory_{slot}"
        ]
        state = hass.states.get(button.entity_id)
        assert state is not None and state.attributes["requires_confirmation"] is True
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call("button", "press", {"entity_id": button.entity_id}, blocking=True)
        assert error.value.translation_key == "button_confirmation_required"
        assert not writes(target)
        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN,
                "press_confirmed",
                {"entity_id": button.entity_id, "confirmed": True},
                blocking=True,
            )
        assert writes(target) == expected


@pytest.mark.parametrize("accepted", (True, False))
async def test_new_app_setup_requires_read_only_receiver_probe(
    hass,
    enable_custom_integrations,
    accepted,
):
    from homeassistant.config_entries import SOURCE_USER
    from homeassistant.data_entry_flow import FlowResultType

    probe = client(W, incomplete=None if accepted else W[0])
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, probe)
        stack.enter_context(
            patch.object(bluetooth, "async_last_service_info", return_value=advertisement())
        )
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        for step, answers in (
            ("user", {CONF_ADDRESS: "select_by_app"}),
            ("select_app", {const.CONF_BED_TYPE: const.BED_TYPE_AEROFLEX_BED}),
            ("manual_entry", {CONF_ADDRESS: ADDRESS}),
            (
                "profile_questions",
                {
                    const.CONF_PRODUCT_TYPE: "6BRM",
                    const.CONF_AEROFLEX_RECEIVER: ADDRESS,
                    const.CONF_AEROFLEX_TRANSPORT: "w1",
                },
            ),
        ):
            assert result["step_id"] == step
            result = await manager.async_configure(flow_id, answers)

        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, result["data_schema"]({}))
        assert result["type"] == FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        result = await manager.async_configure(flow_id)
        assert result["step_id"] == "verify_connection"
        assert not writes(probe)
        probe.start_notify.assert_not_awaited()
        connect.assert_awaited_once()
        if accepted:
            result = await manager.async_configure(flow_id, result["data_schema"]({}))
            assert result["type"] == FlowResultType.CREATE_ENTRY
            from custom_components.adjustable_bed.profile_id import resolve_profile_id

            assert resolve_profile_id(result["data"]) == const.BED_TYPE_AEROFLEX_BED
            assert result["data"][const.CONF_AEROFLEX_RECEIVER] == ADDRESS
        else:
            options = result["data_schema"].schema["action"].config["options"]
            assert "finish" not in options


async def test_in_flight_write_settles_before_release_and_release_stays_on_origin(hass):
    from unittest.mock import MagicMock

    original, replacement = client(W), client(W)
    coordinator = MagicMock()
    coordinator.address = ADDRESS
    coordinator.hass = hass
    coordinator.entry.data = settings()
    coordinator.entry.options = {}
    coordinator.client = original
    coordinator.cancel_command = asyncio.Event()
    coordinator.position_started_at = None
    controller = aeroflex.AeroflexBedController(coordinator)
    with patch.object(bluetooth, "async_last_service_info", return_value=advertisement()):
        await controller.start_notify()
        original.write_gatt_char.reset_mock()
        submitted, completed = asyncio.Event(), asyncio.Event()

        async def write(_char, _frame, **_kwargs):
            submitted.set()
            await completed.wait()

        original.write_gatt_char.side_effect = write
        with virtual_clock():
            move = asyncio.create_task(controller.hold_control("back_up", 250))
            await submitted.wait()
            move.cancel()
            await asyncio.sleep(0)
            assert not move.done()
            original.is_connected = False
            controller.on_disconnect()
            coordinator.client = replacement
            startup = asyncio.create_task(controller.start_notify())
            await asyncio.sleep(0)
            completed.set()
            with pytest.raises(asyncio.CancelledError):
                await move
            await startup

    assert writes(original) == [(W[1], "6e01002493", False)]
    assert writes(replacement) == [(W[1], "6e02010071", False)]


def as_proxy(target, *, caching=False, clearing=False, source=ADDRESS):
    from unittest.mock import Mock

    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    flags = BluetoothProxyFeature.ACTIVE_CONNECTIONS
    if caching:
        flags |= BluetoothProxyFeature.REMOTE_CACHING
    if clearing:
        flags |= BluetoothProxyFeature.CACHE_CLEARING
    target._backend = Mock(spec=ESPHomeClient, _feature_flags=flags)
    target._connected_scanner = SimpleNamespace(source=source)
    target.clear_cache = AsyncMock(return_value=clearing)
    return target


@pytest.mark.parametrize("phase", ("setup", "runtime"))
@pytest.mark.parametrize(
    "case", ("uncached", "cannot_clear", "stale", "refreshed", "rerouted", "wrong_first_peer")
)
async def test_proxy_cache_features_and_fresh_receiver_qualification(
    hass,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_establish_connection,
    monkeypatch,
    phase,
    case,
):
    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from tests.test_config_flow import _fresh_gate

    initial = as_proxy(
        client(W), caching=case != "uncached", clearing=case not in ("uncached", "cannot_clear")
    )
    if case == "wrong_first_peer":
        initial.address = OTHER
    refreshed = as_proxy(
        client(W if case != "stale" else W2),
        caching=True,
        clearing=True,
        source=OTHER if case == "rerouted" else ADDRESS,
    )
    ready = case in ("uncached", "refreshed")
    first = refreshed if case == "refreshed" else initial
    reconnects = case in ("stale", "refreshed", "rerouted")
    links = [initial, refreshed] if reconnects or case == "wrong_first_peer" else [initial]
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: advertisement())
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_establish_connection.side_effect = links

    if phase == "setup":
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        flow._pending_entry = settings()
        evidence, device = _fresh_gate(ADDRESS, -55)
        monkeypatch.setattr(
            config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device)
        )
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(
            ADDRESS,
            "auto",
            const.BED_TYPE_AEROFLEX_BED,
            migration_check=flow._migration_probe_check(),
            require_fresh_gatt=True,
        )
        assert report.connected is ready, report.error
        assert not writes(initial) and not writes(refreshed)
    else:
        entry = MockConfigEntry(domain=const.DOMAIN, data=settings())
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is ready
            if ready:
                assert writes(first) == [(W[1], "6e02010071", False)]
            else:
                assert not writes(initial) and not writes(refreshed)
        finally:
            await coordinator.async_shutdown()

    assert mock_establish_connection.await_count == 1 + reconnects
    assert all(
        not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list
    )
    assert initial.clear_cache.await_count == int(reconnects)
    refreshed.clear_cache.assert_not_awaited()


async def test_stalled_write_retires_its_link_for_everything_but_stop(hass):
    from unittest.mock import MagicMock

    original, replacement = client(W), client(W)
    coordinator = MagicMock()
    coordinator.address = ADDRESS
    coordinator.hass = hass
    coordinator.entry.data = settings()
    coordinator.entry.options = {}
    coordinator.client = original
    coordinator.cancel_command = asyncio.Event()
    coordinator.position_started_at = None
    controller = aeroflex.AeroflexBedController(coordinator)
    sent, allow_reply, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def stalled(_char, _frame, **_kwargs):
        sent.set()
        try:
            await allow_reply.wait()
        except asyncio.CancelledError:
            # Returning from cancellation of the waiter may take arbitrarily long.
            await allow_reply.wait()
        finally:
            finished.set()

    with (
        patch.object(bluetooth, "async_last_service_info", return_value=advertisement()),
        virtual_clock(),
    ):
        await controller.start_notify()
        original.write_gatt_char.reset_mock(side_effect=True)
        original.write_gatt_char.side_effect = stalled
        moving = asyncio.create_task(controller.hold_control("back_up", 50))
        await sent.wait()
        await asyncio.sleep(0.05)
        moving.cancel()
        try:
            # The write's own wait, the pause before STOP and STOP's wait.
            await asyncio.wait((moving,), timeout=0.60)
            assert moving.done()
            with pytest.raises(BedNotConnectedError) as failed:
                await moving
            assert failed.value.translation_key == "aeroflex_write_unconfirmed"
            assert controller.requires_connection_reset
            assert not finished.is_set()
            stop = (W[1], "6e01006edd", False)
            assert writes(original) == [(W[1], "6e01002493", False), stop]
            original.write_gatt_char.side_effect = None
            with pytest.raises(BedNotConnectedError) as unconfirmed:
                await controller.stop_all()
            assert unconfirmed.value.translation_key == "aeroflex_write_unconfirmed"
            with pytest.raises(BedNotConnectedError):
                await controller.hold_control("back_up", 50)
            all_off = (W[1], "6e010047b6", False)
            # Nothing confirms the release, and the link is still up, so it goes out twice.
            assert writes(original) == [(W[1], "6e01002493", False), stop, all_off, stop, stop]
            await controller.stop_notify()
            with pytest.raises(BedNotConnectedError):
                await controller.start_notify()

            original.is_connected = False
            controller.on_disconnect()
            coordinator.client = replacement
            await controller.start_notify()
            assert not controller.requires_connection_reset
            assert not finished.is_set()
        finally:
            allow_reply.set()
            await asyncio.gather(moving, return_exceptions=True)
        await finished.wait()
        assert len(writes(original)) == 5

    assert writes(replacement) == [(W[1], "6e02010071", False)]


@pytest.mark.parametrize(
    ("model", "movements"),
    (
        ("6BRM", {"both": "head_feet"}),
        ("A3RM", {"both": "head_feet"}),
        ("U3RM", {"lumbar": "lumbar", "tilt": "tilt", "lounge": "lounge"}),
    ),
)
def test_catalog_movements_are_enabled_motor_buttons(model, movements):
    controller = aeroflex.AeroflexBedController(
        MagicMock(entry=SimpleNamespace(data=settings("w1", model), options={}))
    )
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    for action, motor in movements.items():
        for role in (CardRole.UP, CardRole.DOWN):
            control = f"{action}_{role.value}"
            spec = specs[f"aeroflex_{control}"]
            assert spec.entity_registry_enabled_default
            assert spec.card == motor_card(motor, role)
            assert spec.hold is not None and spec.hold.control == control


@pytest.mark.parametrize(
    ("route", "roles", "recall", "save", "release"),
    (
        ("w1", W, "6e010058c7", "6e010064d3", "6e01006edd"),
        ("n1", N, "58", "64", "6e"),
    ),
)
async def test_u3rm_tilt_buttons_follow_artwork_and_require_save_confirmation(
    hass,
    route,
    roles,
    recall,
    save,
    release,
):
    target = client(roles)
    coordinator = MagicMock(
        hass=hass,
        address=ADDRESS,
        client=target,
        cancel_command=asyncio.Event(),
        position_started_at=None,
        entry=SimpleNamespace(data=settings(route, "U3RM"), options={}),
    )
    controller = aeroflex.AeroflexBedController(coordinator)
    tv = aeroflex.AeroflexBedController(
        MagicMock(
            entry=SimpleNamespace(data=settings(route, "A3RM"), options={}),
        )
    )
    assert tv.supports_preset_tv
    assert not controller.supports_preset_tv
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    assert specs["aeroflex_tilt"].name == "Tilt"
    saves = {
        "aeroflex_save_zero_gravity": "Save zero gravity",
        "aeroflex_save_tilt": "Save tilt",
        "aeroflex_save_lounge": "Save lounge",
        "aeroflex_save_head_lumbar": "Save head and lumbar",
        "aeroflex_save_anti_snore": "Save anti-snore",
        "program_memory_1": "Save memory 1",
    }
    assert {key: spec.name for key, spec in specs.items() if spec.requires_confirmation} == saves
    for key in saves:
        assert specs[key].enforce_confirmation and specs[key].hold is None
    saver = specs["aeroflex_save_tilt"]

    with (
        patch.object(bluetooth, "async_last_service_info", return_value=advertisement("U3RM")),
        virtual_clock(),
    ):
        await controller.start_notify()
        target.write_gatt_char.reset_mock()
        await specs["aeroflex_tilt"].press_fn(controller)
        await saver.press_fn(controller)
    assert [payload for _, payload, _ in writes(target)] == [recall, release, save, release]


async def test_cancelled_movement_waits_for_a_late_reply_before_releasing(hass):
    from unittest.mock import MagicMock

    target = client(W2, modes=("write",))
    coordinator = MagicMock(
        hass=hass,
        address=ADDRESS,
        client=target,
        cancel_command=asyncio.Event(),
        position_started_at=None,
        entry=SimpleNamespace(data=settings("w2"), options={}),
    )
    controller = aeroflex.AeroflexBedController(coordinator)
    submitted, reply = asyncio.Event(), asyncio.Event()
    events = []

    async def write(_char, frame, *, response):
        assert response
        loop = asyncio.get_running_loop()
        events.append((frame.hex(), loop.time()))
        if frame == bytes.fromhex("6e01002493"):
            submitted.set()
            await reply.wait()
            events.append(("reply", loop.time()))

    with (
        patch.object(bluetooth, "async_last_service_info", return_value=advertisement()),
        virtual_clock(),
    ):
        await controller.start_notify()
        target.write_gatt_char.side_effect = write
        moving = asyncio.create_task(controller.hold_control("back_up", 50))
        await submitted.wait()
        await asyncio.sleep(0.05)
        moving.cancel()
        await asyncio.sleep(0.07)
        assert len(events) == 1 and not moving.done()
        reply.set()
        with pytest.raises(asyncio.CancelledError):
            await moving

    assert [event for event, _ in events] == ["6e01002493", "reply", "6e01006edd"]
    assert events[2][1] - events[1][1] == pytest.approx(0.15)
    assert not controller.requires_connection_reset


@pytest.mark.parametrize(
    ("model", "key", "section", "motor"),
    (
        ("OURM", "aeroflex_catalog_1", "presets", None),
        ("OWRM", "aeroflex_catalog_3", "presets", None),
        ("ZR70", "aeroflex_catalog_9", "motors", "motors_3_4_tilt"),
    ),
)
def test_catalog_motor_moves_start_enabled(model, key, section, motor):
    controller = aeroflex.AeroflexBedController(
        MagicMock(entry=SimpleNamespace(data=settings("w1", model), options={}))
    )
    spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
    assert spec.entity_registry_enabled_default
    assert (spec.card.section.value, spec.card.motor) == (section, motor)


async def test_app_buttons_the_catalog_had_dropped():
    target = client(N)
    onrm = model_controller(target, "ONRM", "n1")
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="ONRM-bed"), virtual_clock():
        await onrm.start_notify()
        second = next(spec for spec in onrm.controller_button_specs if spec.name == "Second flat")
        await second.press_fn(onrm)
    # ONRM's second Flat button sends its own Nordic code, then the touch release.
    assert [frame for _, frame, _ in writes(target)] == ["38", "6e"]
    target = client(N)
    gvrm = model_controller(target, "GVRM", "n1")
    listed = {spec.key: spec for spec in gvrm.controller_button_specs}
    # Named after what the app draws; 43 and 45 are other remotes' memory saves.
    assert {key: listed[f"aeroflex_catalog_{key}"].name for key in (2, 3, 4, 5, 6, 7, 8, 9, 10, 12)} == {
        2: "Massage 1 intensity up", 3: "TV", 4: "Motor 1 up", 5: "Massage 1 on/off", 6: "Lounge",
        7: "Zero Gravity", 8: "Motor 1 down", 9: "Massage 1 intensity down", 10: "Flat",
        12: "Underbed light on/off",
    }
    assert all(listed[f"aeroflex_catalog_{key}"].hold is not None for key in (6, 10))
    with patch.object(aeroflex, "async_last_advertised_local_name", return_value="GVRM-bed"), virtual_clock():
        await gvrm.start_notify()
        off = next(spec for spec in gvrm.controller_button_specs if spec.name == "Massage 1 off")
        await off.press_fn(gvrm)
    # The Nordic-only GVRM button: its raw code, then the touch release.
    assert [frame for _, frame, _ in writes(target)][-2:] == ["47", "6e"]
