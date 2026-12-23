"""GM Control controller lifecycle, cancellation and source event consumption."""

import asyncio
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.adjustable_bed.beds.gmmotor.controller import GmmotorController
from custom_components.adjustable_bed.beds.gmmotor.notifications import Event
from custom_components.adjustable_bed.beds.gmmotor.requests import Request
from custom_components.adjustable_bed.beds.gmmotor.transport import E0FF, P1_SERVICES


def controller(profile: str = "6BRM", side: str = "left") -> GmmotorController:
    coordinator = MagicMock()
    coordinator.hass.data = {}
    coordinator.cancel_command = asyncio.Event()
    coordinator.client.is_connected = True
    coordinator.client.mtu_size = 23
    coordinator.client.write_gatt_char = AsyncMock()
    return GmmotorController(coordinator, profile=profile, side=side)


def named(ctrl: GmmotorController, name: str) -> str:
    return next(f"gm_{i}" for i, a in enumerate(ctrl.profile.controls) if a.material.name == name)


async def test_sustain_tick_and_failure_cleanup_use_fresh_side_release() -> None:
    ctrl = controller(side="right")
    ctrl._pause = AsyncMock(return_value=True)
    ctrl.write_command = AsyncMock(side_effect=[RuntimeError("failed"), None])
    with pytest.raises(RuntimeError, match="failed"):
        await ctrl.hold_control(named(ctrl, "deviceFunctionItemHeadUp"), 100)
    assert [c.args[0] for c in ctrl.write_command.call_args_list] == [
        bytes.fromhex("6e01012494"),
        bytes.fromhex("6e01016ede"),
    ]
    assert not ctrl.write_command.call_args_list[-1].kwargs["cancel_event"].is_set()
    assert (
        ctrl.write_command.call_args_list[-1].kwargs["cancel_event"]
        is not ctrl._coordinator.cancel_command
    )


async def test_sub_tick_and_cancelled_before_first_tick_do_not_release() -> None:
    ctrl = controller()
    ctrl.write_command = AsyncMock()
    await ctrl.hold_control(named(ctrl, "deviceFunctionItemHeadUp"), 99)
    ctrl.write_command.assert_not_awaited()
    ctrl._pause = AsyncMock(return_value=False)
    await ctrl.hold_control(named(ctrl, "deviceFunctionItemHeadUp"), 100)
    ctrl.write_command.assert_not_awaited()


async def test_cancelled_running_hold_still_releases_bound_child() -> None:
    ctrl = controller("V9RM:1")
    ctrl._pause = AsyncMock(return_value=True)
    ctrl.write_command = AsyncMock(side_effect=[asyncio.CancelledError(), None])
    with pytest.raises(asyncio.CancelledError), ctrl.side_scope("right"):
        await ctrl.hold_control(named(ctrl, "deviceFunctionItemHeadUp"), 100)
    assert ctrl.write_command.call_args_list[-1].args[0] == bytes.fromhex("6e01016ede")


async def test_long_phase_waits_source_threshold_without_release() -> None:
    ctrl = controller("6DRM")
    ctrl._pause = AsyncMock(return_value=True)
    ctrl.write_command = AsyncMock()
    await ctrl.hold_control(named(ctrl, "deviceFunctionItemZeroGravity"), 3000)
    ctrl._pause.assert_awaited_once_with(3, ctrl._coordinator.cancel_command)
    assert [c.args[0] for c in ctrl.write_command.call_args_list] == [bytes.fromhex("6e010066d5")]


def test_outer_zero_length_does_not_promote_unreachable_ack() -> None:
    ctrl = controller()
    sender = MagicMock(uuid="notify")
    ctrl._receive(sender, bytearray.fromhex("6e090100786e2100008f"))
    assert ctrl._invalid_notifications == 1
    assert not ctrl._events
    ctrl._receive(sender, bytearray.fromhex("6e09010078"))
    assert ctrl._events == {"clock_capability": None}


def test_ha_raw_capture_fault_is_isolated_before_semantic_dispatch() -> None:
    ctrl = controller()

    def observer(_uuid, payload):
        assert payload == bytes.fromhex("6e09010078")
        assert not ctrl._events
        raise RuntimeError("capture failed")

    ctrl.set_raw_notify_callback(observer)
    ctrl._receive(MagicMock(uuid="notify"), bytearray.fromhex("6e09010078"))
    assert ctrl._events == {"clock_capability": None}


def test_required_field_failure_retains_prior_effect_and_drops_later_frames() -> None:
    ctrl = controller()
    sender = MagicMock(uuid="notify")
    ctrl._receive(sender, bytearray.fromhex("6e090100786e2004926e0e00037f"))
    assert ctrl._events == {"clock_capability": None}
    assert ctrl._invalid_notifications == 1
    assert ctrl._remainder_timer is None


def test_alarm_list_dedup_and_escalation_replace_existing_id_only() -> None:
    ctrl = controller()
    record = {"id": 1, "repeat": 0, "hour": 6, "minute": 30, "mode": 88, "status": 1}
    ctrl._accept(Event("alarm_list", record))
    ctrl._accept(Event("alarm_list", dict(record)))
    ctrl._accept(Event("alarm_escalation", {**record, "id": 2}))
    assert ctrl._alarms == [record]
    replacement = {**record, "hour": 7}
    ctrl._accept(Event("alarm_escalation", replacement))
    assert ctrl._alarms == [replacement]


async def test_write_uses_selected_role_no_retry_and_att_limit() -> None:
    ctrl = controller()
    write = MagicMock(uuid=P1_SERVICES[E0FF], properties=["write"], handle=7)
    notify = MagicMock(uuid="any-notify", properties=["notify"])
    ctrl.client.services = [MagicMock(uuid=E0FF, characteristics=[write, notify])]
    ctrl.client.start_notify = AsyncMock()
    ctrl.client.stop_notify = AsyncMock()
    with patch.object(ctrl, "write_command", new_callable=AsyncMock):
        ctrl._pause = AsyncMock(return_value=True)
        await ctrl.start_notify()
    assert ctrl._transport is not None and ctrl._subscribed
    ctrl.client.write_gatt_char.side_effect = RuntimeError("ATT failure")
    with pytest.raises(RuntimeError, match="ATT failure"):
        await ctrl.write_command(b"test")
    ctrl.client.write_gatt_char.assert_awaited_once_with(write, b"test", response=True)
    with pytest.raises(ValueError, match="ATT payload"):
        await ctrl.write_command(b"x" * 21)
    await ctrl.stop_notify()
    assert ctrl._transport is None and not ctrl._subscribed
    ctrl.client.stop_notify.assert_awaited_once_with(notify)


async def test_secondary_gates_are_exact_not_legacy_capabilities() -> None:
    ctrl = controller("FTRN")
    assert ctrl.profile.repeat_alarm and ctrl.profile.sleep_kind == "none"
    with pytest.raises(ValueError, match="no sleep sensor"):
        ctrl.validate_gmmotor_request(Request("sleep_name"))
    ctrl.write_command = AsyncMock()
    ctrl.validate_gmmotor_request(Request("light_color"))
    with pytest.raises(ValueError, match="live light_capability"):
        await ctrl.async_execute_gmmotor_request(Request("light_color"))
    ctrl.write_command.assert_not_awaited()
    ctrl._accept(Event("light_capability"))
    await ctrl.async_execute_gmmotor_request(Request("light_color"))
    ctrl.write_command.assert_awaited_once()


async def test_alarm_and_snore_pages_require_their_actual_admission_paths() -> None:
    countdown = controller("A0RN")
    mode = countdown.profile.alarm_choices[0][0]
    countdown.write_command = AsyncMock()
    with pytest.raises(ValueError, match="live clock_capability"):
        await countdown.async_execute_gmmotor_request(Request("alarm_at", mode=mode, hour=7))
    countdown.write_command.assert_not_awaited()
    countdown._accept(Event("clock_capability"))
    countdown.validate_gmmotor_request(Request("alarm_at", mode=mode, hour=7))
    repeat = controller("FTRN")
    repeat._accept(Event("clock_capability"))
    with pytest.raises(ValueError, match="repeating alarm operation"):
        repeat.validate_gmmotor_request(
            Request("alarm_at", mode=repeat.profile.alarm_choices[0][0])
        )
    snore = controller("HNRN")
    snore.validate_gmmotor_request(Request("snore_query"))
    snore.validate_gmmotor_request(Request("snore_time", value=5))
    with pytest.raises(ValueError, match="anti-snore value"):
        snore.validate_gmmotor_request(Request("snore_count", value=0))


@pytest.mark.parametrize("end", ["timeout", "disconnect", "stop", "cancel"])
async def test_missing_capability_never_writes_and_wait_ends(monkeypatch, end) -> None:
    ctrl = controller("FTRN")
    ctrl._subscribed = True
    ctrl.write_command = AsyncMock()
    waiting = asyncio.Event()
    wait = ctrl._capability_changed.wait

    async def observed_wait():
        waiting.set()
        await wait()

    monkeypatch.setattr(ctrl._capability_changed, "wait", observed_wait)
    if end == "timeout":
        monkeypatch.setattr("custom_components.adjustable_bed.beds.gmmotor.controller._CAPABILITY_TIMEOUT", 0)
        with pytest.raises(ValueError, match="live light_capability"):
            await ctrl.async_execute_gmmotor_request(Request("light_off"))
    else:
        task = asyncio.create_task(ctrl.async_execute_gmmotor_request(Request("light_off")))
        await asyncio.wait_for(waiting.wait(), 1)
        if end == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            if end == "disconnect":
                ctrl.on_disconnect()
            else:
                await ctrl.stop_notify()
            with pytest.raises(ValueError, match="live light_capability"):
                await task
    ctrl.write_command.assert_not_awaited()


def _timer_controls(ctrl: GmmotorController) -> dict[str, int]:
    return {
        f"gm_{i}": minutes
        for i, a in enumerate(ctrl.profile.controls)
        if (minutes := {95: 10, 99: 20, 97: 30}.get(a.material.opcode))
        and a.material.name.endswith("MinuteTimer")
    }


async def test_massage_timer_controls_are_one_select_sending_the_same_frames() -> None:
    """Each timer button's press (a zero-length hold) is what the timer select sends."""
    from custom_components.adjustable_bed.beds.gmmotor.profiles import profile_choices

    checked = 0
    for key in profile_choices():
        ctrl = controller(key)
        controls = _timer_controls(ctrl)
        keys = {s.key for s in ctrl.controller_button_specs}
        if len(set(controls.values())) < 2:
            # One duration (or none) keeps its button.
            assert not ctrl.supports_massage_timer
            assert set(controls) <= keys
            continue
        checked += 1
        assert ctrl.massage_timer_options == sorted(set(controls.values()))
        assert ctrl.auto_enable_massage and not ctrl.massage_timer_can_turn_off
        assert not set(controls) & keys
        for control, minutes in controls.items():
            sent = []
            for run in (
                lambda c, k=control: c.hold_control(k, 0),
                lambda c, m=minutes: c.set_massage_timer(m),
            ):
                fresh = controller(key)
                fresh.write_command = AsyncMock()
                await run(fresh)
                sent.append([call.args[0] for call in fresh.write_command.call_args_list])
            assert sent[0] == sent[1] != []
        with pytest.raises(ValueError):
            await ctrl.set_massage_timer(15)
    assert checked == 342


async def test_one_address_pair_sides_each_show_their_own_massage_timer() -> None:
    """Both sides share one controller; each side's select shows what was sent to it."""
    from custom_components.adjustable_bed.select import (
        MASSAGE_TIMER_DESCRIPTION,
        AdjustableBedMassageTimerSelect,
    )
    from tests.state_helpers import state_writer

    ctrl = controller("DHRM")
    assert ctrl.supports_single_address_pairing and ctrl.supports_massage_timer
    state: dict[str, object] = {}
    ctrl._coordinator.handle_controller_state_updates.side_effect = state_writer(state)
    ctrl.write_command = AsyncMock()
    for side, minutes in (("left", 10), ("right", 20)):
        with ctrl.side_scope(side):
            await ctrl.set_massage_timer(minutes)
    selects = {}
    for side in ("left", "right"):
        runtime = MagicMock(bed_type="gmmotor", entity_side=side, controller_side=side)
        runtime.controller_state = state
        selects[side] = AdjustableBedMassageTimerSelect(
            runtime, MASSAGE_TIMER_DESCRIPTION, ctrl.massage_timer_options, has_off=False
        )
    assert (selects["left"].current_option, selects["right"].current_option) == (
        "10 min",
        "20 min",
    )


async def test_product_buttons_take_the_catalog_shape_and_send_what_they_sent() -> None:
    ctrl = controller("6DRM")
    ctrl._pause = AsyncMock(return_value=True)
    specs = {s.key: s for s in ctrl.controller_button_specs}
    zero_g = named(ctrl, "deviceFunctionItemZeroGravity")
    assert specs[zero_g].translation_key == "preset_zero_g"
    # Zero gravity's own long operand saves it: a confirmed preset save.
    save = specs[zero_g + "_long"]
    assert save.name == "Save Zero gravity" and save.requires_confirmation and save.hold is None
    assert specs[named(ctrl, "deviceFunctionItemHeadUp")].translation_key == "head_up"
    # MotorReset is the app's Flat (its flat icon, 0x31).
    reset = specs[named(ctrl, "deviceFunctionItemMotorReset")]
    assert reset.translation_key == "preset_flat" and reset.entity_registry_enabled_default
    for key in (zero_g, zero_g + "_long"):
        ctrl.write_command = AsyncMock()
        await specs[key].press_fn(ctrl)
        assert ctrl.write_command.call_args.args[0][3] == (0x66 if key.endswith("_long") else 0x45)


async def test_a_control_without_a_button_sends_what_a_listed_control_sends() -> None:
    """Every app control without a button of its own writes what a listed button
    or timer option writes, or, as an empty slot or heading, no command at all.

    A long press waits for its hold before writing; only the writes are compared.
    """
    from custom_components.adjustable_bed.beds.gmmotor.profiles import profile_choices

    async def writes(profile: str, press: Callable[[GmmotorController], Awaitable[None]]) -> tuple:
        ctrl = controller(profile)  # Fresh: a press's frames follow the app's UI state.
        ctrl._pause = AsyncMock(return_value=True)
        ctrl.write_command = AsyncMock()
        await press(ctrl)
        return tuple(call.args for call in ctrl.write_command.call_args_list)

    removed = slots = 0
    for profile in profile_choices():
        ctrl = controller(profile)
        specs = ctrl.controller_button_specs
        keys = {spec.key for spec in specs}
        missing = [
            (f"gm_{i}{suffix}", action)
            for i, action in enumerate(ctrl.profile.controls)
            if not action.phone_only
            for suffix in ("", "_long")
            if (not suffix or action.gesture in (3, 4) and "long" in action.phases)
            and f"gm_{i}{suffix}" not in keys
        ]
        if not missing:
            continue
        listed = {await writes(profile, spec.press_fn) for spec in specs}
        listed |= {
            await writes(profile, lambda c, m=minutes: c.set_massage_timer(m))
            for minutes in (ctrl.massage_timer_options if ctrl.supports_massage_timer else ())
        }
        for key, action in missing:
            # The duration each button pressed with before.
            duration = 3000 if key.endswith("_long") or action.gesture == 2 else 0
            duration = 1000 if action.gesture == 1 else duration
            control = key.removesuffix("_long")
            if not key.endswith("_long") and action.codes("normal") == {0xD9}:
                continue  # The music lock key's tap, which no action offers.
            sent = await writes(profile, lambda c, k=control, d=duration: c.hold_control(k, d))
            if sent not in listed:
                # An empty slot or heading: a zero command and its STOP, nothing else.
                assert {frame[0][3] for frame in sent} <= {0x00, 0x6E}, (profile, key, sent)
                slots += 1
                continue
            removed += 1
    assert removed and slots


def test_a_control_the_app_lists_twice_gets_one_button():
    keys = [spec.key for spec in controller("DWRN").controller_button_specs]
    assert {"gm_0", "gm_1"} <= set(keys)
    assert not {"gm_2", "gm_3"} & set(keys)  # The same pillow up and down again.


async def test_motor_reset_is_the_flat_preset() -> None:
    # The app's MotorReset image button shows its flat icon and sends 0x31.
    ctrl = controller("6CRM")
    key = named(ctrl, "deviceFunctionItemMotorReset")
    spec = next(s for s in ctrl.controller_button_specs if s.key == key)
    assert spec.translation_key == "preset_flat"
    assert spec.card.section == "presets" and spec.entity_registry_enabled_default
    assert ("button", key) in ctrl.newly_enabled_entities
    ctrl.write_command = AsyncMock()
    ctrl._pause = AsyncMock(return_value=True)
    await spec.press_fn(ctrl)
    assert ctrl.write_command.call_args_list[0].args[0][3] == 0x31


def test_a_motor_reset_that_sends_another_command_stays_motor_reset() -> None:
    # K6RN's Motor reset sends 0x47, not Flat: it keeps its name and default.
    ctrl = controller("K6RN")
    key = named(ctrl, "deviceFunctionItemMotorReset")
    spec = next(s for s in ctrl.controller_button_specs if s.key == key)
    assert spec.translation_placeholders == {"action": "Motor reset"}
    assert not spec.entity_registry_enabled_default
    assert ("button", key) not in ctrl.newly_enabled_entities


def test_the_lock_keys_music_lock_tap_is_refused_and_its_long_press_kept() -> None:
    ctrl = controller("FGRM")
    keys = {spec.key for spec in ctrl.controller_button_specs}
    assert "gm_0" not in keys and "gm_0_long" in keys
    with pytest.raises(ValueError):
        ctrl.validate_hold_control("gm_0", 0)
    ctrl.validate_hold_control("gm_0", 3000)


def test_press_setting_keys_carry_the_app_s_words() -> None:
    """These two keys change how the remote's held keys work; elsewhere they move two motors."""
    def names(product):
        ctrl = controller(product)
        specs = {s.key: s.name for s in ctrl.controller_button_specs}
        return [
            specs[named(ctrl, f"deviceFunctionItem{key}")]
            for key in ("HeadUpAndFootDown", "FootUpAndHeadDown")
        ]

    assert names("BRRM") == ["Press and release", "Press and hold"]
    assert names("OURM") == ["Head up and foot down", "Foot up and head down"]
