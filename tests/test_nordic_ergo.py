"""Frozen Nordic-Ergo frames, setup gates and controller transactions."""

from __future__ import annotations

import asyncio
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_sync_profile_ids, const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.dreamsense.nordic_ergo import (
    ALARM_CONFIRMATION,
    NordicErgoController,
    NordicErgoReceive,
)
from custom_components.adjustable_bed.beds.dreamsense.receive import SIGNALS
from custom_components.adjustable_bed.beds.dreamsense.transport import select
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.discovery_hints._hints import Advertisement
from custom_components.adjustable_bed.discovery_hints.nordic_ergo import HINTS
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.profiles import nordic_ergo as profile
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_dreamsense import make_client, written
from tests.test_richmat_family_flow import setup_flow

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "nordic_ergo_vectors.json").read_text())
STARTUP = {
    "Discovery-completion initializer": "deviceFunctionItemExitLimit",
    "Saved-bed clock capability probe": "deviceFunctionItemCheckClock",
    "Saved-bed light capability probe": "deviceFunctionItemCheckLight",
}
EVENTS = {
    "clock capability": "clock",
    "light capability": "light",
    "alarm save ACK": "alarm_added",
    "alarm cancel ACK": "alarm_cancelled",
}
FIXED_TIME = datetime(2026, 12, 2, 6, 7, 8, tzinfo=UTC)


@pytest.mark.parametrize("vector", VECTORS, ids=lambda vector: vector["id"])
def test_frozen_vectors(vector):
    inputs = vector["inputs"]
    expected = bytes.fromhex(vector["expected_bytes"])
    single = vector["protocol"] == "P1"
    model = profile.PROFILES[profile.AFEG200]
    name = vector["action"]
    match inputs["kind"]:
        case "opcode" | "direct" if name in STARTUP:
            result = model.frame(inputs.get("opcode", 0), action=STARTUP[name], single=single)
        case "opcode":
            code = inputs["opcode"]
            assert code == codec.STOP or any(
                code in (action.code, action.save)
                for product in profile.PROFILES.values()
                for action in product.controls
            )
            result = model.frame(code, single=single)
        case "clock_epoch":
            now = datetime.fromtimestamp(
                inputs["epoch_seconds"], timezone(timedelta(hours=inputs["tz_hours"]))
            )
            result = profile.clock_frames(now)[0]
        case "clock_calendar":
            result = profile.clock_frames(datetime(*inputs["parts"], tzinfo=UTC))[1]
        case "alarm_low":
            result = codec.countdown(inputs["minutes"], 0)[0]
        case "alarm_high":
            result = codec.countdown(inputs["minutes"], inputs["mode"])[1]
        case "receipt":
            rx = NordicErgoReceive()
            assert SIGNALS[expected] == EVENTS[inputs["event"]]
            rx.feed(expected)
            assert EVENTS[inputs["event"]] in rx.capabilities | {rx.last_ack}
            for index, byte in enumerate(expected):
                mutated = expected[:index] + bytes((byte ^ 0x01,)) + expected[index + 1 :]
                altered = NordicErgoReceive()
                altered.feed(mutated)
                assert not altered.capabilities and altered.last_ack is None
            result = expected
        case "fragmented":
            rx = NordicErgoReceive()
            chunks = [bytes.fromhex(chunk) for chunk in inputs["chunks"]]
            assert rx._buffer.feed(chunks[0]) == []
            assert rx._buffer.feed(chunks[1]) == []
            (result,) = rx._buffer.feed(chunks[2])
            rx.feed(result)
            assert not rx.capabilities and rx.last_ack is None and not rx.alarms
        case _:
            pytest.fail(f"Unknown frozen input {inputs}")
    assert result == expected


def test_detection_requires_an_exact_case_advertised_name():
    (hint,) = HINTS
    assert hint.matches(Advertisement("", frozenset(), {}, "Bed TRRN123"))
    assert hint.matches(Advertisement("", frozenset(), {}, "My QRRM"))
    assert not hint.matches(Advertisement("TQRN123", frozenset(), {}))
    assert not hint.matches(Advertisement("", frozenset(), {}, "trrn123"))


def test_countdown_uses_absolute_local_calendar_minutes():
    norway = ZoneInfo("Europe/Oslo")
    assert profile.alarm_minutes(datetime(2026, 3, 29, 1, 30, tzinfo=norway), 3, 30) == 60
    assert profile.alarm_minutes(datetime(2026, 3, 29, 3, 30, tzinfo=norway), 1, 30) == 1380
    assert profile.alarm_minutes(datetime(2026, 12, 2, 6, 7, 8, tzinfo=UTC), 6, 7) == 1440
    repeated = datetime(2026, 10, 25, 2, 30, tzinfo=norway, fold=1)
    assert profile.alarm_minutes(repeated, 2, 30) == 1440

    first = repeated.replace(fold=0)
    assert profile.remaining_alarm_minutes(first, repeated, 2, 30) == 1380


def test_countdown_enforces_its_two_byte_range():
    boundary = FIXED_TIME - timedelta(minutes=0xFFFF - 300)
    assert profile.remaining_alarm_minutes(FIXED_TIME, boundary, 11, 7) == 0xFFFF
    assert (
        profile.remaining_alarm_minutes(FIXED_TIME, boundary - timedelta(minutes=1), 11, 7) is None
    )


async def runtime(hass, model, client):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Nordic-Ergo",
        data={
            CONF_ADDRESS: "11:22:33:44:55:68",
            CONF_NAME: "Nordic-Ergo",
            const.CONF_BED_TYPE: const.BED_TYPE_NORDIC_ERGO,
            const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_HAS_MASSAGE: model == profile.AFEG300,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, const.BED_TYPE_NORDIC_ERGO, model, client)
    assert isinstance(controller, NordicErgoController)
    coordinator._controller = controller
    controller._wait = AsyncMock()
    with patch("homeassistant.util.dt.now", return_value=FIXED_TIME):
        await controller.start_notify()
    return coordinator, controller


@pytest.mark.parametrize("layout", range(6))
@pytest.mark.parametrize("model", profile.CHOICES)
async def test_proven_session_order_and_product_surface(hass, model, layout):
    client = make_client(layout, without_response=layout % 2 == 0)
    coordinator, controller = await runtime(hass, model, client)
    bare = layout == 0
    assert written(coordinator) == [
        "00" if bare else "6e020171",
        *(
            [frame.hex() for frame in profile.clock_frames(FIXED_TIME)]
            if model == profile.AFEG200
            else []
        ),
        *(["01", "01"] if bare else ["6e080177", "6e0a0078"]),
    ]
    client.start_notify.assert_awaited_once()
    assert all(
        call.args[0] is client.services[0].characteristics[0]
        and call.kwargs["response"] is (layout % 2 != 0)
        for call in client.write_gatt_char.await_args_list
    )

    assert controller.supports_massage == (model == profile.AFEG300)
    assert controller.supports_light_toggle_control == (model == profile.AFEG300)
    assert bool(controller.alarm_capability) == (model == profile.AFEG200)
    assert controller.memory_slot_count == 1
    keys = {entity.unique_id for entity in _button_entities_for(hass, coordinator)}
    assert any(key.endswith("_preset_memory_1") for key in keys)
    assert not any(key.endswith("_MemoryPosition1") for key in keys)
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    assert ("LoungePosition" in specs) == (model == profile.AFEG200)
    assert specs["HeadAndFootUp"].hold is not None
    assert specs["save_AntiSnoring"].hold is None


def test_first_write_and_notify_last_format_with_optional_subscription():
    client = make_client(0, without_response=False)
    bare_write, first_notify = client.services[0].characteristics
    client.services += make_client(1).services
    link = select(client, 0, profile.AFEG200, routes=profile.ROUTES, requires_notify=False)
    assert (link.write, link.notify, link.single, link.response) == (
        bare_write,
        first_notify,
        False,
        True,
    )
    for service in client.services:
        service.characteristics[1].properties = ["indicate"]
    bare_write.properties = ["write-without-response"]
    link = select(client, 0, profile.AFEG200, routes=profile.ROUTES, requires_notify=False)
    assert link.notify is None
    assert link.write is client.services[1].characteristics[0]
    assert not link.response


async def test_bounded_motion_releases_on_original_link_and_one_shots_do_not(hass):
    client = make_client(1)
    coordinator, controller = await runtime(hass, profile.AFEG300, client)
    client.write_gatt_char.reset_mock()
    await controller.hold_control("HeadUp", 99)
    assert written(coordinator) == []
    await controller.hold_control("HeadAndFootDown", 100)
    await controller.lights_toggle()
    await controller.program_memory(1)
    await controller.set_massage_timer(20)
    assert written(coordinator) == [
        "6e01002a99",
        "6e01006edd",
        "6e01003cab",
        "6e01002b9a",
        "6e010063d2",
    ]
    client.write_gatt_char.reset_mock()
    started, completed = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, **_kwargs):
        if frame == codec.command(0x24):
            started.set()
            await completed.wait()

    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.hold_control("HeadUp", 100))
    await started.wait()
    task.cancel()
    hass.config_entries.async_update_entry(
        coordinator.entry,
        data={**coordinator.entry.data, const.CONF_PROTOCOL_VARIANT: profile.AFEG200},
    )
    completed.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert written(coordinator) == ["6e01002493", "6e01006edd"]


@pytest.mark.parametrize(
    ("now", "alarm_time", "low", "high"),
    [
        (FIXED_TIME, "11:07:00", "6e052c009f", "6e06012ea3"),
        (
            datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Oslo"), fold=1),
            "02:30:00",
            "6e05a00013",
            "6e06052ea7",
        ),
    ],
    ids=("utc", "second-fall-back-hour"),
)
async def test_alarm_matches_each_ack_then_allows_cancel(hass, now, alarm_time, low, high):
    client = make_client(1)
    coordinator, controller = await runtime(hass, profile.AFEG200, client)
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e09010078"))

    async def reply(_char, data, **_kwargs):
        if data == bytes.fromhex(high):
            callback(notify, bytearray.fromhex("6e07010177 6e07010278"))
        if data == bytes.fromhex("6e06000074"):
            callback(notify, bytearray.fromhex("6e07010278 6e07010177"))

    client.write_gatt_char.side_effect = reply
    await services.async_register_services(hass)
    with (
        patch("homeassistant.util.dt.now", return_value=now),
        patch.object(
            services, "_resolve_sided_targets", return_value=([(coordinator, const.SIDE_BOTH)], [])
        ),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {
                "device_id": "bed",
                "enabled": True,
                "time": alarm_time,
                "wake_action": "memory_1",
                "confirm_custom_position": True,
            },
            blocking=True,
        )
        assert coordinator.controller_state[ALARM_CONFIRMATION] == "saved"
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
        )
        assert coordinator.controller_state[ALARM_CONFIRMATION] == "cancelled"
    assert written(coordinator) == [low, high, "6e05000073", "6e06000074"]
    assert controller.supports_clock_sync

    with raises_key("nordic_ergo_product"):
        await create_controller(coordinator, const.BED_TYPE_NORDIC_ERGO, "auto", client)


@pytest.mark.parametrize(
    ("admission_delay", "write_delay", "alarm_time", "expected"),
    [
        (1, 0, "06:08:00", None),
        (0, 1, "06:08:00", None),
        (1, 0, "06:10:00", ["6e05020075", "6e06002ea2"]),
    ],
    ids=("expired-during-admission", "expired-during-write-pacing", "elapsed-minute"),
)
async def test_public_alarm_keeps_the_occurrence_chosen_on_request(
    hass, admission_delay, write_delay, alarm_time, expected
):
    client = make_client(1)
    coordinator, controller = await runtime(hass, profile.AFEG200, client)
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("6e09010078"))
    await services.async_register_services(hass)

    async def reply(_char, data, **_kwargs):
        if data[1] == 0x06:
            callback(notify, bytearray.fromhex("6e07010177"))

    check_alarm = controller.check_alarm

    async def delayed_check(request):
        await check_alarm(request)
        await asyncio.sleep(admission_delay)

    async def pace_write(_milliseconds, _cancel):
        await asyncio.sleep(write_delay)

    client.write_gatt_char.side_effect = reply
    start = FIXED_TIME.replace(second=59)
    with (
        virtual_clock() as clock,
        patch(
            "homeassistant.util.dt.now", side_effect=lambda: start + timedelta(seconds=clock.now)
        ),
        patch.object(controller, "check_alarm", side_effect=delayed_check),
        patch.object(controller, "_wait", side_effect=pace_write),
        patch.object(controller, "_last_write", 0.0),
        patch(
            "custom_components.adjustable_bed.beds.dreamsense.controller.monotonic",
            side_effect=lambda: clock.now,
        ),
        patch.object(
            services, "_resolve_sided_targets", return_value=([(coordinator, const.SIDE_BOTH)], [])
        ),
    ):
        data = {
            "device_id": "bed",
            "enabled": True,
            "time": alarm_time,
            "wake_action": "memory_1",
            "confirm_custom_position": True,
        }
        if expected is None:
            with raises_key("nordic_ergo_alarm_time"):
                await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        else:
            await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
    assert written(coordinator) == (expected or [])


@pytest.mark.parametrize("model", profile.CHOICES)
async def test_setup_persists_the_explicit_product(hass, model):
    flow = setup_flow(hass, **{const.CONF_BED_TYPE: const.BED_TYPE_NORDIC_ERGO})
    flow._discovery_info = None
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: model})
        result = await finish_new_bed(flow, result)
    saved = MockConfigEntry(domain=const.DOMAIN, data=result["data"])
    saved.add_to_hass(hass)
    _async_sync_profile_ids(hass, saved)
    assert saved.data[const.CONF_PROFILE_ID] == f"nordic_ergo:{model}"
    assert saved.data[const.CONF_HAS_MASSAGE] is (model == profile.AFEG300)
    coordinator = AdjustableBedCoordinator(hass, saved)
    await coordinator.async_prime_offline_controller()
    assert coordinator.capability_controller.profile == profile.PROFILES[model]


async def test_clock_capability_is_required_and_unrelated_ack_does_not_confirm(hass):
    client = make_client()
    coordinator, controller = await runtime(hass, profile.AFEG200, client)
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args
    request = AlarmRequest(enabled=False, reference_time=FIXED_TIME)

    async def wrong_ack(_char, _data, **_kwargs):
        callback(notify, bytearray.fromhex("6e07010177"))

    client.write_gatt_char.side_effect = wrong_ack
    with patch("custom_components.adjustable_bed.beds.dreamsense.nordic_ergo.REPLY_TIMEOUT_S", 0):
        with raises_key("dreamsense_capability"):
            await controller.configure_alarm(request)
        assert written(coordinator) == []
        callback(notify, bytearray.fromhex("6e09010078"))
        with raises_key("nordic_ergo_alarm_unconfirmed"):
            await controller.configure_alarm(request)
        assert written(coordinator) == ["6e05000073", "6e06000074"]
        with raises_key("nordic_ergo_alarm_unconfirmed"):
            await controller.configure_alarm(request)
        assert written(coordinator) == ["6e05000073", "6e06000074"]


@pytest.mark.parametrize("exact_tx", (False, True))
async def test_live_setup_requires_the_runtime_tx_but_notify_is_optional(
    hass,
    enable_custom_integrations,
    exact_tx,
):
    from homeassistant.config_entries import SOURCE_BLUETOOTH

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from tests.form_helpers import form_answers, options_of
    from tests.test_atlas_lift import packet_info
    from tests.test_config_flow import _advance_only_progress, _patch_gate

    manager = hass.config_entries.flow
    choice = await manager.async_init(
        const.DOMAIN,
        context={"source": SOURCE_BLUETOOTH},
        data=packet_info("Receiver", "xTQRN123"),
    )
    confirm = await manager.async_configure(
        choice["flow_id"], {"bed_type_choice": const.BED_TYPE_NORDIC_ERGO}
    )
    product = await manager.async_configure(
        confirm["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_NORDIC_ERGO}
    )
    assert product["step_id"] == "profile_questions"
    settings = await manager.async_configure(
        product["flow_id"], {const.CONF_PROTOCOL_VARIANT: profile.AFEG200}
    )
    assert settings["step_id"] == "finish_settings"

    client = make_client(1)
    client.services[0].characteristics.pop()  # This route can operate without Notify.
    if not exact_tx:
        client.services[0].characteristics[0].uuid = "11111111-0000-0000-0000-000000000000"
    client.disconnect = AsyncMock()
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -53),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
    ):
        progress = await manager.async_configure(settings["flow_id"], form_answers(settings))
        report = await _advance_only_progress(hass, progress)

    assert report["step_id"] == "verify_connection", report
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    message = report["description_placeholders"]["capabilities"]
    if exact_tx:
        assert "The app's connection type is available" in message
        assert not report.get("errors")
    else:
        assert "lacks the command characteristic Nordic-Ergo needs" in message
        assert options_of(report["data_schema"].schema["action"]) == ["retry", "change_app"]


@pytest.mark.parametrize("replace_link", (False, True), ids=("lost", "replaced"))
@pytest.mark.parametrize("paired", (False, True), ids=("standalone", "paired"))
async def test_public_stop_stays_on_the_link_admitted_before_the_wire_wait(
    hass, replace_link, paired
):
    client = make_client(1)
    coordinator, controller = await runtime(hass, profile.AFEG300, client)
    target, side = coordinator, const.SIDE_BOTH
    if paired:
        pair_entry = MockConfigEntry(
            domain=const.DOMAIN, data={const.CONF_PAIR_ID: "nordic-ergo-test"}
        )
        pair_entry.add_to_hass(hass)
        side = const.SIDE_LEFT
        target = PairedBedCoordinator(hass, pair_entry, {side: coordinator})
    client.write_gatt_char.reset_mock()
    successor = make_client(1)
    admitted = asyncio.Event()
    admit_stop = coordinator.admit_stop_command

    def admit(**kwargs):
        task = admit_stop(**kwargs)
        admitted.set()
        return task

    await services.async_register_services(hass)
    ensure_connected = AsyncMock(return_value=False)
    with (
        patch.object(services, "_resolve_sided_targets", return_value=([(target, side)], [])),
        patch.object(coordinator, "admit_stop_command", side_effect=admit),
        patch.object(coordinator, "async_ensure_connected", ensure_connected),
    ):
        await hass.services.async_call(
            const.DOMAIN, "stop_all", {"device_id": "bed"}, blocking=True
        )
        assert written(coordinator) == ["6e01006edd"]
        client.write_gatt_char.reset_mock()
        admitted.clear()
        pair_lock = target._connection_mode_transition_lock if paired else nullcontext()
        async with pair_lock, coordinator._command_lock:
            stop = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": "bed"}, blocking=True
                )
            )
            async with asyncio.timeout(1):
                await admitted.wait()
            client.is_connected = False
            controller.on_disconnect()
            if replace_link:
                coordinator._client = successor
                coordinator._position_connection_generation += 1
                await controller.start_notify()
                successor.write_gatt_char.reset_mock()
        if paired:
            with pytest.raises(PairedSideError) as error:
                await stop
            assert isinstance(error.value.side_errors[side], BedNotConnectedError)
        else:
            with raises_key("bed_not_connected"):
                await stop
    ensure_connected.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    successor.write_gatt_char.assert_not_awaited()
