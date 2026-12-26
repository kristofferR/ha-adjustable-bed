"""GM Bed Control 3.0.0 screen gates, ordered writer, cancellation and gestures."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_NAME
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.richmat_legacy import controller as single_byte
from custom_components.adjustable_bed.beds.richmat_legacy import gmcontrol as bed
from custom_components.adjustable_bed.beds.richmat_legacy.protocol import packet
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import BED_TYPE_GMCONTROL, CONF_PROTOCOL_VARIANT
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles.gmcontrol import batch
from tests.form_helpers import (
    NEW_BED_ROUTES,
    finish_new_bed,
    form_fields,
    options_of,
    start_new_bed,
    suggested,
)
from tests.gmcontrol_vectors import EVENTS, SCREENS
from tests.test_config_flow import _patch_gate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info


def test_all_frozen_worker_vectors():
    assert len(EVENTS) == 1772
    for ref, (mode, token, writes) in EVENTS.items():
        count = 31 if mode == 3 or ref == "V1772" else 0
        actual = batch(mode, token, count=count, armed=mode == 7)
        assert [packet(x).hex() for x in actual] == writes.split(), ref


@pytest.mark.parametrize(
    ("timer", "mode", "token", "count", "armed", "expected"),
    [
        (False, 3, "s", 30, False, b""),
        (False, 3, "s", 31, False, b"sss"),
        (False, 4, ".", 30, False, b"...n"),
        (False, 4, ".", 31, False, b"n"),
        (False, 7, "$", 0, True, b"m$"),
        (False, 7, "$", 0, False, b"$"),
        (False, 6, "", 0, False, b""),
        (True, 3, "s", 20, False, b""),
        (True, 3, "s", 21, False, b"s"),
        (True, 4, ".", 20, False, b"...n"),
        (True, 4, ".", 21, False, b"n"),
        (True, 5, "D", 0, False, b"DDDD"),
    ],
)
def test_scheduler_cases(timer, mode, token, count, armed, expected):
    values = batch(mode, token, timer=timer, count=count, armed=armed)
    assert [packet(x) for x in values] == [bytes([x]) for x in expected]


@pytest.mark.parametrize("code", SCREENS)
def test_discovery_offers_app_and_setup_uses_original_prefix(code):
    assert len(SCREENS) == 60
    for spelling in (code, code[:1] + code[1:].lower()):
        name = spelling + "-Bed"
        result = detect_bed_type_detailed(_make_service_info(name))
        assert BED_TYPE_GMCONTROL in {result.bed_type, *(result.ambiguous_types or ())}
        data = {"ble_device_name": name}
        config_flow._apply_route_defaults(data, BED_TYPE_GMCONTROL, None)
        assert data.get(CONF_PROTOCOL_VARIANT) == (code if spelling == code else None)


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_select_screen(hass, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    picker = (await flow.async_step_select_app())["data_schema"].schema["bed_type"]
    choice = picker.rows()["Germany Motions GM Bed Control (3.0.0)"]
    flow._discovery_info = _make_service_info("B6RU-Bed")
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        form = await start_new_bed(flow, route, choice)
    assert form["step_id"] == "profile_questions"
    assert (
        set(options_of(form_fields(form["data_schema"])[CONF_PROTOCOL_VARIANT])) == SCREENS.keys()
    )
    assert suggested(form, CONF_PROTOCOL_VARIANT) == (None if route == "typed" else "B6RU")
    result = await flow.async_step_profile_questions({CONF_PROTOCOL_VARIANT: "B6RM"})
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await finish_new_bed(flow, result, {CONF_NAME: "Bed"})
    saved = finish.call_args.args[0]
    assert resolve_profile_id(saved) == "gmcontrol:B6RM"


def client_with_writer(*properties):
    def service(uuid, handle):
        return SimpleNamespace(
            uuid=uuid,
            handle=handle,
            characteristics=[
                SimpleNamespace(uuid="other", handle=handle + 1, properties=["write"]),
                SimpleNamespace(uuid="target", handle=handle + 2, properties=list(properties)),
                SimpleNamespace(uuid="later", handle=handle + 3, properties=["write"]),
            ],
        )

    return SimpleNamespace(
        services=[service("first", 1), service("second", 5), service("third", 9)],
        is_connected=True,
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )


def test_writer_uses_att_order_even_when_bluez_enumerates_sets():
    client = client_with_writer("write")
    target = client.services[2].characteristics[1]
    client.services.reverse()
    chars = client.services[0].characteristics
    chars.append(chars.pop(0))
    assert bed.select_writer(client) is target


@pytest.mark.parametrize("missing", ["service", "duplicate", "characteristic", "write"])
def test_no_fallback_to_another_writable_characteristic(missing):
    client = client_with_writer("write")
    if missing == "service":
        client.services.pop()
    elif missing == "duplicate":
        client.services[0].uuid = "third"
    elif missing == "characteristic":
        del client.services[2].characteristics[1:]
    else:
        client.services[2].characteristics[1].properties = ["notify"]
    with pytest.raises(BedNotConnectedError):
        bed.select_writer(client)


@pytest.mark.parametrize("valid", [True, False])
async def test_verification_uses_same_index_without_startup_commands(hass, monkeypatch, valid):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    monkeypatch.setattr(flow, "_verification_possible", lambda: True)
    client = client_with_writer("write" if valid else "notify")
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    data = {
        "address": "11:22:33:44:55:66",
        "name": "Bed",
        "bed_type": "gmcontrol",
        "protocol_variant": "A7RM",
    }
    with _patch_gate("hci0", -55):
        progress = await flow._finish_with_verify(data, "Bed")
        assert progress["progress_task"] is not None
        await progress["progress_task"]
        await flow.async_step_setup_progress()
    verify = await flow.async_step_verify_connection()
    assert flow.operation.result.payload.gmcontrol_writer_valid is valid
    if not valid:
        assert (
            "writable channel GM Bed Control" in verify["description_placeholders"]["capabilities"]
        )
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()


async def test_setup_keeps_a_writer_rejection_until_a_successful_retry(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    monkeypatch.setattr(flow, "_verification_possible", lambda: True)
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection",
        AsyncMock(
            side_effect=[client_with_writer("notify"), TimeoutError(), client_with_writer("write")]
        ),
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    data = {
        "address": "AA:11:22:33:44:55",
        "name": "Bed",
        "bed_type": "gmcontrol",
        "protocol_variant": "MLRM",
    }
    with _patch_gate("hci0", -55):
        progress = await flow._finish_with_verify(data, "Bed")
        for attempt in range(3):
            assert progress["progress_task"] is not None
            await progress["progress_task"]
            await flow.async_step_setup_progress()
            await flow.async_step_verify_connection()
            result = await flow.async_step_verify_connection({"action": "finish"})
            if attempt == 2:
                assert result["type"] == "create_entry"
            else:
                assert result["step_id"] == "verify_connection"
                selector = next(iter(result["data_schema"].schema.values()))
                assert selector.config["options"] == ["retry", "change_app"]
                progress = await flow.async_step_verify_connection({"action": "retry"})


async def connected(code):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = client_with_writer("write", "write-without-response")
    controller = coordinator.controller = await create_controller(
        coordinator, "gmcontrol", code, client
    )
    await controller.async_on_connect(coordinator)
    return coordinator, controller, client


async def test_r2rm_stop_uses_its_own_gesture_after_cancellation(monkeypatch):
    owner, ctrl, client = await connected("R2RM")
    owner.cancel_command.set()

    async def pause(seconds, cancel):
        assert not cancel.is_set()
        return False

    monkeypatch.setattr(bed, "_pause", pause)
    await ctrl.stop_all()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [b"P", b"n"]
    assert owner.cancel_command.is_set()


async def test_diagnostic_notification_cycle_keeps_connection_writer():
    _, ctrl, client = await connected("A2RM")
    link = ctrl._live()
    await ctrl.stop_notify()
    assert ctrl._live() is link
    await ctrl.start_notify()
    assert ctrl._live() is link
    await ctrl.stop_all()
    assert client.write_gatt_char.await_args.args[1] == b"n"
    ctrl.on_disconnect()
    with pytest.raises(ConnectionError):
        await ctrl.stop_all()


@pytest.mark.parametrize("disconnect", [True, False])
async def test_finite_hold_releases_at_deadline_or_reports_lost_link(monkeypatch, disconnect):
    _, ctrl, client = await connected("A2RM")
    now = 0.0
    writes = []

    async def write(_writer, data, **_kwargs):
        nonlocal now
        writes.append((round(now * 1000), data))
        now += 0.007

    async def pause(seconds, cancel):
        nonlocal now
        now += seconds
        if disconnect and len(writes) == 2:
            client.is_connected = False
        return cancel.is_set()

    client.write_gatt_char.side_effect = write
    monkeypatch.setattr(bed, "monotonic", lambda: now)
    monkeypatch.setattr(single_byte, "monotonic", lambda: now)
    monkeypatch.setattr(bed, "_pause", pause)
    if disconnect:
        with pytest.raises(ConnectionError):
            await ctrl.hold_control("back_up", 150)
    else:
        await ctrl.hold_control("back_up", 150)
        assert writes.pop() == (150, b"n")
    assert [at for at, _ in writes] == [0, 107]


async def test_expired_hold_releases_after_prefix_without_starting_motion(monkeypatch):
    _, ctrl, client = await connected("THRM")
    now = 0.0
    writes = []

    async def write(_writer, data, **_kwargs):
        nonlocal now
        writes.append((round(now * 1000), data))
        now += 0.2

    monkeypatch.setattr(bed, "monotonic", lambda: now)
    monkeypatch.setattr(single_byte, "monotonic", lambda: now)
    client.write_gatt_char.side_effect = write
    await ctrl.hold_control("back_up", 150)
    assert writes == [(0, b"m"), (200, b"n")]


async def test_cancellation_during_release_still_delays_next_worker(monkeypatch):
    _, ctrl, client = await connected("A2RM")
    started, finish = asyncio.Event(), asyncio.Event()

    async def write(_writer, data, **_kwargs):
        assert data == b"n"
        started.set()
        await finish.wait()

    monkeypatch.setattr(bed, "monotonic", lambda: 1.0)
    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(ctrl.stop_all())
    await started.wait()
    task.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ctrl._live().epochs["worker"] == pytest.approx(1.1)


@pytest.mark.parametrize("replace_link", [True, False])
async def test_cancel_during_prefix_never_starts_motion_or_migrates_release(replace_link):
    owner, ctrl, client = await connected("THRM")

    async def cancel(writer, data, *, response):
        assert writer is client.services[2].characteristics[1] and not response
        if data == b"m":
            owner.cancel_command.set()
            if replace_link:
                owner.client = client_with_writer("write")
                await ctrl.async_on_connect(owner)

    client.write_gatt_char.side_effect = cancel
    if replace_link:
        with pytest.raises(ConnectionError, match="session changed"):
            await ctrl.hold_control("back_up", 1000)
    else:
        await ctrl.hold_control("back_up", 1000)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == (
        [b"m"] if replace_link else [b"m", b"n"]
    )
    if replace_link:
        owner.client.write_gatt_char.assert_not_awaited()


async def test_save_needs_confirmation_and_interrupted_save_never_recalls(monkeypatch):
    owner, ctrl, client = await connected("A7RM")
    save = next(s for s in ctrl.controller_button_specs if s.key == "gmcontrol_memory_save")
    assert save.hold is None and save.enforce_confirmation
    with pytest.raises(ServiceValidationError):
        await save.press_fn(ctrl)
    with pytest.raises(ValueError):
        await ctrl.hold_control("memory", 5000)
    client.write_gatt_char.assert_not_awaited()

    async def stop(seconds, cancel):
        owner.cancel_command.set()
        return True

    monkeypatch.setattr(bed, "_pause", stop)
    await save.confirmed_press_fn(ctrl)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [b"n"]


@pytest.mark.parametrize(
    ("cancel_save", "timer_running", "expected"),
    [(True, False, b"nn...n"), (True, True, b"nn....n"), (False, False, b"n+++n....n")],
)
async def test_queued_t1rm_save_preserves_timer_phase(
    monkeypatch, cancel_save, timer_running, expected
):
    owner, ctrl, client = await connected("T1RM")
    memory = ctrl.profile.controls["memory_1"]
    now = 0.0
    if timer_running:
        ctrl._live().epochs["timer"] = now

    async def write(_writer, data, **_kwargs):
        nonlocal now
        now += 0.007

    async def pause(seconds, cancel):
        nonlocal now
        now += seconds
        if cancel_save and now < 0.11:
            cancel.set()  # STOP and the wait timeout can occur on the same turn.
        return False

    client.write_gatt_char.side_effect = write
    monkeypatch.setattr(bed, "monotonic", lambda: now)
    monkeypatch.setattr(bed, "_pause", pause)
    await ctrl.stop_all()
    now = 0.025
    await ctrl.press(memory, save=True)
    if cancel_save:
        await ctrl.stop_all()
        owner.cancel_command.clear()
    else:
        now = 0.310
    await ctrl.press(memory)
    assert b"".join(call.args[1] for call in client.write_gatt_char.await_args_list) == expected


@pytest.mark.parametrize("code", ["R2RM", "MMRM", "I1RM"])
async def test_memory_recalls_and_confirmed_long_presses_are_enabled(code):
    _, controller, _ = await connected(code)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    if code == "I1RM":
        assert controller.supports_massage_timer and controller.massage_timer_is_assumed
        for key in ("tv", "zero_gravity", "anti_snore"):
            long = buttons[f"gmcontrol_{key}_save"]
            assert long.entity_registry_enabled_default
            assert long.enforce_confirmation and long.hold is None
    else:
        for slot in ("a", "b"):
            recall, save = buttons[f"gmcontrol_memory_{slot}"], buttons[f"gmcontrol_save_memory_{slot}"]
            assert recall.entity_registry_enabled_default and not recall.requires_confirmation
            assert recall.invalidates_position and not save.invalidates_position
            assert save.enforce_confirmation and save.name == f"Save memory {slot.upper()}"
            # The app's keys: a tap on A3RM's Memory 1 sends B, and holding it saves with C.
            memory = controller.profile.controls
            assert memory[f"memory_{slot}"].token == {"a": "B", "b": "D"}[slot]
            assert memory[f"save_memory_{slot}"].token == {"a": "C", "b": "E"}[slot]
