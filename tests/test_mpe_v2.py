"""Stock MPE Smart Bedding receiver selection and wire contract."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.ai_bed import controller as bed
from custom_components.adjustable_bed.beds.ai_bed.requests import Request
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.ai_bed import FFE0, PROFILES
from custom_components.adjustable_bed.profiles.mpe_v2 import MODEL_PROFILES, receiver_model
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_setup_routes import ADDRESS, _typed

# Literal payloads from A89 P1-01–19 and P1-36.
MOTION = {
    "head_up": "aa080801000000ab",
    "head_down": "aa080802000000a8",
    "foot_up": "aa080800000100ab",
    "foot_down": "aa080800000200a8",
    "both_up": "aa080801000100aa",
    "both_down": "aa080802000200aa",
}
RECALLS = {
    "sleep_recall": "aa06140200ba",
    "leisure_recall": "aa06140400bc",
    "deep_recall": "aa06140600be",
    "relax_recall": "aa06140800b0",
    "sleep_aid_recall": "aa06140f00b7",
    "decomp_recall": "aa06141100a9",
}
SAVES = {
    "leisure_program": "aa06140300bb",
    "deep_program": "aa06140500bd",
    "relax_program": "aa06140700bf",
    "sleep_aid_program": "aa06140e00b6",
    "decomp_program": "aa06141000a8",
}
RELEASE = bytes.fromhex("aa080800000000aa")
HEARTBEAT = bytes.fromhex("aa07c900000064")


@pytest.mark.parametrize(
    ("model", "selectors", "interval"),
    [
        ("201", ("MpeV2B-1", "MpeV2L-1", "MpeV2B-3"), 300),
        ("203", ("MpeV2L-3",), 300),
        ("202", ("MpeV2L-2", "MpeV2B-2"), 500),
        ("207", ("MpeV2L-7", "MpeV2B-7"), 500),
        ("209", ("MpeV2L-9", "MpeV2B-9"), 500),
    ],
)
def test_stock_models_and_vectors(model, selectors, interval):
    for selector in selectors:
        assert receiver_model(f"prefix-{selector}-M2") == model
        assert receiver_model(selector.lower()) is None
    profile = MODEL_PROFILES[model]
    assert profile.refresh_ms == interval
    expected = MOTION | RECALLS | SAVES
    assert {k: profile.encode(a).hex() for k, a in profile.actions.items()} == expected
    assert profile.execution.hold_controls == MOTION.keys()

    ai_bed = PROFILES[model]
    assert ai_bed.refresh_ms == interval
    assert {k: ai_bed.encode(a).hex() for k, a in ai_bed.actions.items()} == MOTION | RECALLS | SAVES
    assert ai_bed.execution.hold_controls == MOTION.keys()


def test_factory_priority_and_other_routes():
    assert receiver_model("MpeV2L-3-MpeV2B-3") == "201"
    assert receiver_model("MpeV2B-7-MpeV2L-9") == "209"
    assert receiver_model("MpeV3L-5-MpeV2L-1") == "305"
    assert receiver_model("MpeV2B-2-limos-HJ") == "202"
    assert receiver_model("limos-MPE_HJ001") == "limos"
    assert receiver_model("MPE_HJ001-QRRM") == "hj001"
    assert receiver_model("H122-MpeV2L-1") == "h122"
    for name in ("MpeV2C-5", "MpeV3C-5", "MPE_HJ008-limos", "M800"):
        assert receiver_model(name) is None


@pytest.mark.parametrize(("name", "candidate"), [
    ("MpeV2B-3", True), ("mpev2b-3", False), ("Receiver", False),
    ("MpeV3L-9", True), ("MPE_HJ010", True), ("MPE_HJ008", False), ("limos", True),
    ("H122", True), ("M62BS", True), ("M61S", True), ("m61s", False),
])
def test_shared_service_cannot_select_the_app(mock_bluetooth_service_info, name, candidate):
    info = mock_bluetooth_service_info
    info.name = info.device.name = name
    info.service_uuids = [FFE0]
    match = detect_bed_type_detailed(info)
    assert (const.BED_TYPE_MPE_V2 in (match.bed_type, *(match.ambiguous_types or ()))) is candidate
    assert config_flow._confident_auto_detect(match) != const.BED_TYPE_MPE_V2


def receiver(
    address=ADDRESS, *, name="MpeV2B-3", properties=("write-without-response", "notify"),
    service=True, model="201", include_notify=True,
):
    profile = MODEL_PROFILES[model]
    control = SimpleNamespace(uuid=profile.write, handle=7, properties=properties)
    chars = [control]
    if profile.notify != profile.write and include_notify:
        chars.append(SimpleNamespace(uuid=profile.notify, handle=8, properties=("notify",)))
    services = MagicMock()
    services.get_service.side_effect = lambda uuid: (
        SimpleNamespace(characteristics=chars) if uuid == profile.service and service else None
    )
    client = MagicMock(
        address=address,
        is_connected=True,
        services=services,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        _connected_device=BLEDevice(address, name, {}),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, control


@pytest.mark.parametrize(("model", "suffix"), [("305", "5"), ("307", "7"), ("309", "9")])
async def test_v3_uses_its_own_proven_actions_and_no_ai_bed_only_controls(model, suffix):
    name = f"MpeV3L-{suffix}-M2"
    client, control = receiver(name=name, model=model)
    _, controller = await live_controller(client, model, name)
    expected = (MOTION | RECALLS | SAVES | {"wake_up_recall": "aa06140c00b4"}).copy()
    del expected["decomp_program"], expected["decomp_recall"]
    assert {key: controller.profile.encode(action).hex()
            for key, action in controller.profile.actions.items()} == expected
    assert not controller.supports_lights
    assert not controller.supports_clock_sync
    # Only the music screen's switches (an -M2 name has its smart switch), none of AI Bed's own.
    assert [spec.key for spec in controller.controller_switch_specs] == ["mpe_music", "mpe_music_smart_switch"]
    assert controller.alarm_capability is None
    try:
        await controller.start_notify()
        await controller.action("wake_up_recall")
        client.write_gatt_char.assert_awaited_once_with(
            control, bytes.fromhex(expected["wake_up_recall"]), response=False,
        )
    finally:
        await controller.stop_keepalive()


@pytest.mark.parametrize(("model", "name"), [
    ("201", "MpeV2B-3"), ("203", "MpeV2L-3"), ("202", "MpeV2B-2"),
])
async def test_v2_presets_are_single_writes(model, name):
    client, control = receiver(name=name, model=model)
    _, controller = await live_controller(client, model, name)
    try:
        await controller.start_notify()
        for key, frame in (RECALLS | SAVES).items():
            spec = next(spec for spec in controller.controller_button_specs if spec.key == f"ai_bed_{key}")
            assert spec.requires_confirmation == (key in SAVES)
            assert spec.hold is None
            await controller.action(key)
            client.write_gatt_char.assert_awaited_once_with(
                control, bytes.fromhex(frame), response=False,
            )
            client.write_gatt_char.reset_mock()
    finally:
        await controller.stop_keepalive()


async def test_settings_readback_is_xor_checked_and_independent_of_comfort_choices():
    name = "MpeV3B-5E"
    client, control = receiver(name=name, model="305")
    _, controller = await live_controller(client, "305", name, massage=True, light=False)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]
        capability = bytes.fromhex("bb f5 a4 03 01 00 e8")
        notify(0, bytearray(capability))
        assert controller.protocol_diagnostics["capabilities"] == {
            "protocol_version": 3, "capability_length": 1,
            "capability_byte": 0, "vibration_flag": False,
        }
        assert controller.supports_massage and not controller.supports_lights
        notify(0, bytearray(bytes.fromhex("bb 00 23 02 07 30 40 08 00 01 0a ee")))
        assert controller.protocol_diagnostics["inflation_and_wake"] == {
            "inflationHour": 7, "inflationMinute": 48, "inflationWeek": 64,
            "wakeHour": 8, "wakeMinute": 0, "wakeWeek": 1,
            "inflationEnabled": True, "wakeEnabled": True,
        }
        notify(0, bytearray(capability[:-1] + b"\x00"))
        assert controller.protocol_diagnostics["capabilities"]["capability_byte"] == 0
        button = next(spec for spec in controller.controller_button_specs if spec.key == "mpe_read_settings")
        await button.press_fn(controller)
        assert client.write_gatt_char.await_args_list == [
            call(control, bytes.fromhex(frame), response=False) for frame in ("aa04228c", "aa04a30d")
        ]
    finally:
        await controller.stop_keepalive()
    assert "capabilities" not in controller.protocol_diagnostics


@pytest.mark.parametrize(("model", "name"), [("202", "MpeV2B-2"), ("305", "MpeV3B-5")])
async def test_selected_comfort_features_send_app_frames(model, name):
    client, control = receiver(name=name, model=model)
    _, controller = await live_controller(client, model, name, massage=True, light=True)
    try:
        await controller.start_notify()
        assert controller.supports_discrete_light_control
        await controller.lights_on()
        await controller.lights_off()
        switches = [s for s in controller.controller_switch_specs if not s.key.startswith("mpe_")]
        assert [spec.key for spec in switches] == ["ai_bed_massage_head", "ai_bed_massage_foot"]
        for spec in switches:
            await spec.set_fn(controller, True)
            await spec.set_fn(controller, False)
        (mode,) = [s for s in controller.controller_select_specs if not s.key.startswith("mpe_")]
        for option in mode.options:
            await mode.select_fn(controller, option)
        for minutes in controller.massage_timer_options:
            await controller.set_massage_timer(minutes)
        # A89 P1-23–34. All are isolated writes on the qualified FFE1 role.
        assert client.write_gatt_char.await_args_list == [
            call(control, bytes.fromhex(frame), response=False)
            for frame in (
                "aa051c01b2", "aa051c00b3",
                "aa06160100bb", "aa06160200b8", "aa06160001bb", "aa06160002b8",
                "aa051800b7", "aa051801b6", "aa051802b5",
                "aa051a01b4", "aa051a02b7", "aa051a03b6",
            )
        ]
        with pytest.raises(ValueError, match="not supported"):
            await controller.set_massage("both", True)
    finally:
        await controller.stop_keepalive()


@pytest.mark.parametrize(("model", "name", "massage", "light", "expected"), [
    ("201", "MpeV2B-1", True, True, (False, False)),
    ("202", "MpeV2B-2", False, True, (False, True)),
    ("305", "MpeV3B-5", True, False, (True, False)),
    ("limos", "limos", True, True, (False, False)),
])
async def test_comfort_flags_are_independent_and_route_scoped(model, name, massage, light, expected):
    client, _ = receiver(name=name, model=model)
    _, controller = await live_controller(client, model, name, massage=massage, light=light)
    assert (controller.supports_massage, controller.supports_lights) == expected


@pytest.mark.parametrize(("model", "name"), [("hj001", "MPE_HJ010"), ("qrrm", "QRRM")])
async def test_hj_screen_requires_distinct_notification_role(model, name):
    client, _ = receiver(name=name, model=model, include_notify=False)
    _, controller = await live_controller(client, model, name)
    with pytest.raises(BedNotConnectedError) as failure:
        await controller.start_notify()
    assert failure.value.translation_key == "mpe_v2_gatt"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()

    client, control = receiver(name=name, model=model, properties=("write",))
    _, controller = await live_controller(client, model, name)
    try:
        await controller.start_notify()
        assert client.start_notify.await_args.args[0].uuid == controller.profile.notify
        await controller.action("recall_sleep")
        client.write_gatt_char.assert_awaited_once_with(
            control, bytes.fromhex("6e010031a0"), response=True,
        )
    finally:
        await controller.stop_keepalive()


# A89 P2-07..P2-17: HJ001, HJ010, HJ011 and QRRM share the HJ001 screen.
HJ_PRESETS = {
    "recall_sleep": "6e010031a0",
    "recall_leisure": "6e01002e9d",
    "recall_relax": "6e010045b4",
    "recall_deep": "6e010046b5",
    "recall_sleep_aid": "6e01002f9e",
    "recall_decomp": "6e0100309f",
    "program_leisure": "6e01002b9a",
    "program_relax": "6e010066d5",
    "program_deep": "6e010069d8",
    "program_sleep_aid": "6e01002c9b",
    "program_decomp": "6e01002d9c",
}


async def test_qrrm_offers_every_hj001_preset_recall_and_save():
    client, control = receiver(name="QRRM", model="qrrm", properties=("write", "notify"))
    _, controller = await live_controller(client, "qrrm", "QRRM")
    try:
        await controller.start_notify()
        specs = {spec.key: spec for spec in controller.controller_button_specs}
        for key, frame in HJ_PRESETS.items():
            assert specs[f"ai_bed_{key}"].requires_confirmation == key.startswith("program_")
            await controller.action(key)
            client.write_gatt_char.assert_awaited_once_with(
                control, bytes.fromhex(frame), response=True,
            )
            client.write_gatt_char.reset_mock()
    finally:
        await controller.stop_keepalive()


async def test_limos_stock_app_has_its_own_trailer_and_save_gesture(monkeypatch):
    expected = {
        "head_up": "dd86655c88f60bb7347a",
        "foot_up": "dd78a1aa601f8258189a",
        "head_down": "dda4c8643981475fab7c",
        "foot_down": "dde7738f1bacf3b3a09c",
        "both_up": "dd1f05263a25cab1ecf6",
        "both_down": "dd286dd2e942a64daaf8",
        "sleep_recall": "dddba60a8fb9dd02b158",
        "deep_program": "dd568df00f9cf143085a",
        "deep_recall": "dd49f740ef79427f975c",
        "leisure_recall": "dd4ac24a6b81229fec5e",
    }
    client, _ = receiver(name="limos", model="limos")
    _, controller = await live_controller(client, "limos", "limos")
    assert {key: controller.profile.encode(action).hex()
            for key, action in controller.profile.actions.items()} == expected
    for key in expected:
        ai_bed_profile = PROFILES["limos"]
        assert ai_bed_profile.encode(ai_bed_profile.actions[key]).hex() != expected[key]
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            await controller.action("deep_program")
            payloads = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
            assert payloads[0] == expected["deep_program"]
            assert payloads[1:] == [expected["deep_recall"]] * 10
    finally:
        await controller.stop_keepalive()


async def live_controller(
    client, model, name, *, massage=False, light=False, bed_type=const.BED_TYPE_MPE_V2,
):
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.address = ADDRESS
    coordinator.entry.data[const.CONF_BLE_DEVICE_NAME] = "MpeV2B-3"
    coordinator.entry.data.update({const.CONF_HAS_MASSAGE: massage, const.CONF_HAS_LIGHT: light})
    coordinator.handle_controller_state_updates = MagicMock()
    coordinator.record_command_trace = MagicMock()
    coordinator.hass.async_create_background_task = lambda coro, name: asyncio.create_task(coro)
    controller = await create_controller(
        coordinator, bed_type, model, client, device_name=name,
    )
    assert isinstance(controller, bed.MpeV2Controller)
    return coordinator, controller


@pytest.mark.parametrize(("model", "name"), [("201", "MpeV2B-3"), ("209", "MpeV2B-9-M1")])
async def test_ai_bed_v2_uses_live_app_route_and_wake_schedule(model, name):
    client, control = receiver(name=name, model=model)
    _, controller = await live_controller(
        client, model, name, massage=True, light=True, bed_type=const.BED_TYPE_AI_BED,
    )
    try:
        await controller.start_notify()
        assert controller.supports_massage is (model == "209")
        assert controller.supports_lights is (model == "209")
        assert controller.supports_clock_sync is (model == "201")
        assert controller.alarm_capability is not None
        assert "mpe_read_settings" not in {spec.key for spec in controller.controller_button_specs}
        await controller.action("decomp_program")
        now = datetime(2026, 11, 27, 11, 22, 33, tzinfo=UTC)
        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled, hour=7, minute=30, weekdays=(0, 6), reference_time=now,
            )
            await controller.check_alarm(alarm)
            await controller.configure_alarm(alarm)
        assert client.write_gatt_char.await_args_list == [
            call(control, bytes.fromhex(frame), response=False)
            for frame in ("aa06141000a8", "aa0820071e4114ce", "aa08200000001496")
        ]
    finally:
        await controller.stop_keepalive()


async def test_ai_bed_v2_rejects_a_different_live_model():
    client, _ = receiver(name="MpeV2B-3")
    _, controller = await live_controller(client, "203", "MpeV2L-3", bed_type=const.BED_TYPE_AI_BED)
    with pytest.raises(BedNotConnectedError, match="selected"):
        await controller.start_notify()
    client.write_gatt_char.assert_not_called()


async def test_ai_bed_shared_v2_reads_comfort_feedback_and_saves_settings():
    name = "MpeV2B-9-M1"
    client, control = receiver(name=name, model="209")
    coordinator, controller = await live_controller(
        client, "209", name, massage=True, light=True, bed_type=const.BED_TYPE_AI_BED,
    )
    coordinator.handle_controller_state_updates.side_effect = (
        lambda *updates: coordinator.controller_state.update((u.key, u.value) for u in updates)
    )
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]
        # On: head massage and lamp. Mode 3, timer 20 minutes. Positions stay raw.
        notify(control, bytearray.fromhex("bb122301000000000000010302000001008a"))
        assert coordinator.controller_state[bed.MASSAGE_HEAD] is True
        assert coordinator.controller_state[bed.MASSAGE_FOOT] is False
        assert coordinator.controller_state[bed.MASSAGE_MODE] == "3"
        assert coordinator.controller_state[bed.MASSAGE_TIMER_MINUTES] == 20
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        before = coordinator.controller_state.copy()
        notify(control, bytearray.fromhex("bb122301000000000000020302000000008a"))
        assert coordinator.controller_state == before

        with virtual_clock():
            for request in (Request("settings_query"), Request("sleep_aid", head=2, foot=3, duration=15)):
                await controller.execute_request(request, await controller.prepare_request(request))
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "aa0741020407ed", "aa04228c", "aa0a390f010102030f98",
        ]
    finally:
        await controller.stop_keepalive()


@pytest.mark.parametrize(
    ("name", "address", "properties", "service", "error"),
    [
        (None, ADDRESS, ("write", "notify"), True, "mpe_v2_model"),
        ("MpeV2B-2", ADDRESS, ("write", "notify"), True, "mpe_v2_model"),
        ("MpeV2B-3", "11:22:33:44:55:77", ("write", "notify"), True, "mpe_v2_address"),
        ("MpeV2B-3", ADDRESS, ("read", "notify"), True, "mpe_v2_gatt"),
        ("MpeV2B-3", ADDRESS, ("write", "read"), True, "mpe_v2_gatt"),
        ("MpeV2B-3", ADDRESS, ("write", "notify"), False, "mpe_v2_gatt"),
    ],
)
async def test_runtime_gate_requires_live_name_address_and_roles(name, address, properties, service, error):
    client, _ = receiver(address, name=name, properties=properties, service=service)
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    with pytest.raises(BedNotConnectedError) as failure:
        await controller.start_notify()
    assert failure.value.translation_key == error
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_failed_subscription_never_enables_writes():
    client, _ = receiver()
    client.start_notify.side_effect = BleakError("subscription failed")
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    with pytest.raises(BleakError, match="subscription failed"):
        await controller.start_notify()
    with pytest.raises(BleakError, match="connection changed"):
        await controller.action("head_up")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("model", "name", "interval", "properties", "response"),
    [
        ("203", "MpeV2L-3", 0.3, ("write", "indicate"), True),
        ("207", "MpeV2B-7", 0.5, ("write", "write-without-response", "notify"), False),
    ],
)
async def test_bounded_motion_cadence_and_release(monkeypatch, model, name, interval, properties, response):
    client, control = receiver(name=name, properties=properties)
    _, controller = await live_controller(client, model, name)
    writes = []

    async def write(_control, data, *, response):
        writes.append((asyncio.get_running_loop().time(), data))

    client.write_gatt_char.side_effect = write
    movement = bytes.fromhex(MOTION["head_up"])
    duration = 2 * interval + 0.02
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            start = clock.time()
            await controller.hold_control("head_up", round(duration * 1000))
            assert [when - start for when, _ in writes] == pytest.approx([
                interval, 2 * interval, duration, duration,
            ])
            assert client.write_gatt_char.await_args_list == [
                call(control, movement, response=response),
                call(control, movement, response=response),
                call(control, RELEASE, response=response),
                call(control, RELEASE, response=response),
            ]
            if model == "207":
                await controller.action("decomp_recall")
                assert client.write_gatt_char.await_args == call(
                    control, bytes.fromhex(RECALLS["decomp_recall"]), response=False
                )
                assert len(writes) == 5
            await asyncio.sleep(15)
            if response:
                assert len(writes) == 4
            else:
                assert writes[-1] == (pytest.approx(start + 15), HEARTBEAT)
                assert client.write_gatt_char.await_args == call(control, HEARTBEAT, response=False)
    finally:
        await controller.stop_keepalive()


async def test_waiting_for_ble_lock_cannot_start_an_expired_hold(monkeypatch):
    client, control = receiver()
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            async with controller._ble_lock:
                hold = asyncio.create_task(controller.hold_control("head_up", 400))
                await asyncio.sleep(0.8)
            await hold
    finally:
        await controller.stop_keepalive()
    assert client.write_gatt_char.await_args_list == [call(control, RELEASE, response=False)] * 2


async def test_cancel_after_motion_drops_release_when_the_link_changes(monkeypatch):
    client, control = receiver()
    replacement, _ = receiver()
    coordinator, controller = await live_controller(client, "201", "MpeV2B-3")
    first = asyncio.Event()

    async def write(*_args, **_kwargs):
        first.set()

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            task = asyncio.create_task(controller.hold_control("head_up", 1000))
            await first.wait()
            coordinator.client = replacement
            coordinator.cancel_command.set()
            await task
            with pytest.raises(BedNotConnectedError) as failure:
                await controller.start_notify()
            assert failure.value.translation_key == "mpe_v2_address"
    finally:
        await controller.stop_keepalive()
    client.write_gatt_char.assert_awaited_once_with(
        control, bytes.fromhex(MOTION["head_up"]), response=False,
    )
    replacement.start_notify.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize(("model", "name", "receiver_status"), [
    ("201", "MpeV2B-3", "qualified"),
    ("201", "MpeV2B-3", "wrong_model"),
    ("201", "MpeV2B-3", "wrong_gatt"),
    ("201", "MpeV2B-3", "stale"),
    ("305", "MpeV3B-5", "qualified"),
    ("h122", "H122", "qualified"),
    ("hj001", "MPE_HJ011", "qualified"),
    ("limos", "limos", "qualified"),
])
async def test_setup_and_reconfigure_require_read_only_receiver_qualification(
    hass, enable_custom_integrations, monkeypatch, reconfigure, model, name, receiver_status,
):
    manager = hass.config_entries.flow
    client, _ = receiver(
        name="MpeV2L-3" if receiver_status == "wrong_model" else name,
        service=receiver_status != "wrong_gatt", model=model,
    )
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    device.name = name
    if receiver_status == "stale":
        evidence = replace(evidence, status=FreshnessStatus.MISSING)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    dis = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", dis)
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)

    entry = None
    before = {}
    if reconfigure:
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK},
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": const.BED_TYPE_MPE_V2})
    else:
        result = await _typed(hass, const.BED_TYPE_MPE_V2)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, "protocol_variant") is None
    flow_id = result["flow_id"]
    answers: dict[str, str | bool] = {"protocol_variant": model}
    if model == "305":
        answers.update(has_massage=True, has_light=True)
    result = await manager.async_configure(flow_id, answers)
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)

    if entry is not None:
        assert result["step_id"] == (
            "migration_confirm" if receiver_status == "qualified" else "migration_check_failed"
        )
        assert dict(entry.data) == before
        manager.async_abort(flow_id)
    else:
        assert result["step_id"] == "verify_connection"
        if receiver_status == "qualified":
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"]["protocol_variant"] == model
            assert result["data"]["has_massage"] is (model == "305")
            assert result["data"]["has_light"] is (model == "305")
        else:
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)

    if receiver_status == "stale":
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    dis.assert_not_awaited()


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
async def test_cached_proxy_roles_cannot_admit_mpe_v2(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached, _ = receiver()
    fresh, _ = receiver(service=False)
    for client in (cached, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = [cached, fresh]

    if runtime:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={"address": ADDRESS, "bed_type": const.BED_TYPE_MPE_V2, "protocol_variant": "201"},
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert not await coordinator.async_connect()
        finally:
            await coordinator.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
        monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_MPE_V2, "201")
        assert report.mpe_v2_receiver_valid is False

    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    assert mock_establish_connection.await_count == 2
    assert all(
        not attempt.kwargs["use_services_cache"]
        for attempt in mock_establish_connection.await_args_list
    )
    for client in (cached, fresh):
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


def _xor_reply(*values: int) -> bytearray:
    body = bytes(values)
    check = 0
    for value in body:
        check ^= value
    return bytearray(body + bytes((check,)))


def _music_reply(*, playing=0, single=0, track=1, volume=10, smart=0, total=12) -> bytearray:
    return _xor_reply(0xBB, 0x0F, 0x23, 0x04, playing, single, track, volume, 0, 0, 0, smart, 0, total)


@pytest.mark.parametrize(("model", "name", "ask"), [("202", "MpeV2B-2-M1", "aa04228c"), ("309", "MpeV3B-9", "aa054104ea")])
async def test_music_screen_asks_first_then_sends_the_app_frames(model, name, ask):
    client, control = receiver(name=name, model=model)
    coordinator, controller = await live_controller(client, model, name)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]
        client.write_gatt_char.reset_mock()
        music = next(s for s in controller.controller_switch_specs if s.key == "mpe_music")
        # No music reported: the app asks, waits, and opens nothing.
        with virtual_clock(), pytest.raises(Exception, match="no music"):
            await music.set_fn(controller, True)
        assert client.write_gatt_char.await_args_list == [call(control, bytes.fromhex(ask), response=False)]
        notify(0, _music_reply(playing=0, single=1, track=3, volume=12, total=8))
        updates = coordinator.handle_controller_state_updates.call_args.args
        assert {(str(u.key), u.value) for u in updates} >= {
            ("mpe_music_playing", False), ("mpe_music_repeat", "one"), ("mpe_music_track", 3),
            ("mpe_music_volume", 12),
        }
        client.write_gatt_char.reset_mock()
        specs = {s.key: s for s in (*controller.controller_button_specs, *controller.controller_number_specs)}
        await music.set_fn(controller, True)
        await music.set_fn(controller, False)
        await specs["mpe_music_previous"].press_fn(controller)
        await specs["mpe_music_next"].press_fn(controller)
        (repeat,) = [s for s in controller.controller_select_specs if s.key == "mpe_music_repeat"]
        await repeat.select_fn(controller, "all")
        await specs["mpe_music_volume"].set_fn(controller, 31)
        # Eight tracks reported: the app's six-name list.
        await specs["mpe_music_track"].set_fn(controller, 6)
        with pytest.raises(Exception, match="1 to 6"):
            await specs["mpe_music_track"].set_fn(controller, 7)
        assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
            "aa055901f7", "aa055902f4", "aa056201cc", "aa056202cf", "aa055802f5", "aa05601fd0",
            "aa056306ca",
        ]
        smart = {s.key for s in controller.controller_switch_specs}
        assert ("mpe_music_smart_switch" in smart) is (name.endswith("M1"))
    finally:
        await controller.stop_keepalive()


async def test_bone_conduction_switches_send_both_sides():
    name = "MpeV3B-5E"
    client, control = receiver(name=name, model="305")
    _, controller = await live_controller(client, "305", name)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]
        left = next(s for s in controller.controller_switch_specs if s.key == "mpe_bone_conduction_left")
        right = next(s for s in controller.controller_switch_specs if s.key == "mpe_bone_conduction_right")
        client.write_gatt_char.reset_mock()

        async def answer(_char, data, **_kwargs):
            # A fresh link: the capabilities and the bone state come only when asked.
            if data == bytes.fromhex("aa04a30d"):
                notify(0, bytearray(bytes.fromhex("bb f5 a4 03 01 04 ec")))
            if data == bytes.fromhex("aa06a9ffff05"):
                notify(0, _xor_reply(0xBB, 0x07, 0xA9, 0x01, 0x01, 0x02))

        client.write_gatt_char.side_effect = answer
        with virtual_clock():
            # The right byte is 2: shown off, sent back unchanged with the left side.
            await left.set_fn(controller, False)
            await right.set_fn(controller, True)
        assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
            "aa04a30d", "aa06a9ffff05", "aa06a9000207", "aa06a9000104",
        ]
    finally:
        await controller.stop_keepalive()


async def test_309_refresh_asks_for_its_music_package():
    name = "MpeV3B-9E"
    client, control = receiver(name=name, model="309")
    _, controller = await live_controller(client, "309", name)
    try:
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        button = next(s for s in controller.controller_button_specs if s.key == "mpe_read_settings")
        await button.press_fn(controller)
        assert [c.args[1].hex() for c in client.write_gatt_char.await_args_list] == [
            "aa04228c", "aa04a30d", "aa054104ea",
        ]
    finally:
        await controller.stop_keepalive()


def test_music_state_follows_the_app_screen():
    updates = {
        str(u.key): u.value
        for u in bed._music_state_updates(
            {"playing": True, "single": False, "track": 0, "volume": 40, "smart": True, "total": 12}
        )
    }
    # The app highlights the first row for zero and caps the slider at 31.
    assert updates["mpe_music_track"] == 1 and updates["mpe_music_volume"] == 31
    assert updates["mpe_music_repeat"] == "all" and updates["mpe_music_playing"] is True


async def test_a_bone_report_during_the_write_wins():
    name = "MpeV3B-5E"
    client, control = receiver(name=name, model="305")
    _, controller = await live_controller(client, "305", name)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]
        notify(0, bytearray(bytes.fromhex("bb f5 a4 03 01 04 ec")))
        notify(0, _xor_reply(0xBB, 0x07, 0xA9, 0x01, 0x00, 0x00))
        left = next(s for s in controller.controller_switch_specs if s.key == "mpe_bone_conduction_left")

        async def unplug(_char, data, **_kwargs):
            if data == bytes.fromhex("aa06a9010004"):
                notify(0, _xor_reply(0xBB, 0x07, 0xA9, 0x00, 0x00, 0x00))

        client.write_gatt_char.side_effect = unplug
        with virtual_clock():
            await left.set_fn(controller, True)
            # The bed reported the speaker unplugged meanwhile: nothing more is sent.
            with pytest.raises(Exception, match="bone conduction"):
                await left.set_fn(controller, False)
    finally:
        await controller.stop_keepalive()
