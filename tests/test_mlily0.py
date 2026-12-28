"""MLILY 3.1.1 literal compatibility, catalog gates and owned-link operations."""

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import button, const, number, select
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.entity_specs import ControllerHoldSpec
from custom_components.adjustable_bed.beds.goodvibe.controller import Link
from custom_components.adjustable_bed.beds.mlily0.controller import MlilyController
from custom_components.adjustable_bed.beds.mlily0.receive import Receiver
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles.mlily0 import ACTIONS, PROFILES
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_casper_base import frames
from tests.test_casper_base import make as casper_make
from tests.test_mlily_remote_ha import frames as ha_frames
from tests.test_mlily_remote_ha import shutdown

ROOT = Path(__file__).parent / "fixtures/mlily0"


@pytest.fixture(autouse=True)
async def protocol_clock():
    with virtual_clock():
        yield


def make(product="bedc", transport=1):
    _, coordinator = casper_make(transport=transport)
    return MlilyController(coordinator, product=product), coordinator


@pytest.mark.parametrize("row", json.loads((ROOT / "products.json").read_text()), ids=lambda r: r["key"])
def test_exact_product_actions_and_save_gates(row):
    p = PROFILES[row["key"]]
    for group, expected in zip(p.row[1:6], row["groups"], strict=True):
        assert [dict(zip(("name", "short", "save"), ACTIONS[i], strict=True)) for i in group] == expected
    assert p.row[10] == row["repeat"]
    controller, _ = make(row["key"])
    for name, (_, save) in controller.actions.items():
        assert save is None or any(r["name"] == name and r["save"] == save for g in row["groups"] for r in g)
    assert controller.supports_single_address_pairing is False


@pytest.mark.parametrize("route", ("P1", "P2"))
def test_every_frozen_control_literal_reuses_existing_codec(route):
    vectors = [r for r in json.loads((ROOT / "controls.json").read_text()) if r["route"] == route]
    actions = [(name, code) for name, short, save in ACTIONS for code in ((short,) if save is None else (short, save))]
    assert len(vectors) == len(actions) == 75
    for row, (name, code) in zip(vectors, actions, strict=True):
        assert row["action"].startswith("deviceFunctionItem" + name + " /")
        assert codec.function(code, action="deviceFunctionItem" + name, single=route == "P1").hex() == row["expected"]


@pytest.mark.parametrize("row", json.loads((ROOT / "replay.json").read_text()), ids=lambda r: r["id"])
def test_frozen_builder_and_readback_subset(row):
    p, kind = row["inputs"], row["kind"]
    if kind == "control":
        actual = codec.function(p["code"], single=p["nordic"], action="deviceFunctionItemExitLimit" if p.get("exit_limit") else "").hex()
    elif kind in ("alarm_low", "alarm_high"):
        actual = codec.countdown(p["minutes"], p.get("mode", 0))[kind == "alarm_high"].hex()
    elif kind == "alarm_repeat":
        actual = codec.frame(0x6E, 0x14, int(p["daily"]), 0xFE).hex()
    elif kind == "sync_time":
        actual = [codec.frame(0x6E, 0x13, p["hour"], p["minute"]).hex(), codec.frame(0x6E, 0x14, p["second"], 0xFF).hex()]
    else:
        events = []
        Receiver(lambda name, value: events.append((name, value))).feed(bytes.fromhex(p["bytes"]))
        actual = (events[0][0] if events[0][1] is True else events[0][1]) if events else None
        if events and events[0][0] == "white_led":
            actual = {"white_led": events[0][1]}
    assert actual == row["expected"]


@pytest.mark.parametrize("transport", range(6))
async def test_gatt_response_and_no_invented_startup(transport):
    controller, c = make(transport=transport)
    await controller.start_notify()
    assert frames(c) == []
    await controller.exit_limit()
    assert frames(c) == (["00"] if transport == 0 else ["6e02010071"])
    assert not controller.supports_single_address_pairing
    await controller.stop_notify()


async def test_native_controls_use_product_overrides():
    controller, c = make("bedM6")
    await controller.start_notify()
    await controller.preset_memory(2)
    await controller.program_memory(2)
    assert frames(c) == ["6e0100f05f", "6e0100f160"]
    assert controller.alarm_capability
    with controller.side_scope("right"), raises_key("side_not_supported"):
        await controller.preset_memory(1)
    await controller.stop_notify()


async def test_native_alarm_and_clock_are_framed_on_nordic():
    controller, c = make(transport=0)
    await controller.start_notify()
    now = datetime(2026, 11, 27, 7, 0, 15, tzinfo=UTC)
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now", return_value=now):
        await controller.configure_alarm(AlarmRequest(enabled=True, hour=12, minute=0,
            wake_action="memory_1", weekdays=tuple(range(7)), reference_time=now))
    assert frames(c) == ["6e052c009f", "6e06012ea3", "6e1401fe81"]

    c.client.write_gatt_char.reset_mock()
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now", return_value=now):
        await controller.sync_clock()
    assert frames(c) == ["6e13070088", "6e140fff90"]
    c.client.write_gatt_char.reset_mock()
    await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
    assert frames(c) == ["6e05000073", "6e06000074"]
    with raises_key("mlily0_alarm_repeat"):
        controller.validate_alarm(AlarmRequest(enabled=True, wake_action="memory_1", weekdays=(1,), reference_time=now))
    await controller.stop_notify()


async def test_alarm_countdown_accounts_for_connection_delay():
    controller, c = make(transport=0)
    await controller.start_notify()
    alarm = AlarmRequest(enabled=True, hour=12, minute=0, wake_action="memory_1",
        reference_time=datetime(2026, 11, 27, 7, 0, 59, tzinfo=UTC))
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now",
        return_value=datetime(2026, 11, 27, 7, 1, tzinfo=UTC)):
        await controller.configure_alarm(alarm)
    assert frames(c) == ["6e052b009e", "6e06012ea3", "6e1400fe80"]


@pytest.mark.parametrize("restored_transport", (0, 1))
async def test_restore_is_silent_and_reapply_sends_the_alarm_that_was_saved(restored_transport):
    controller, c = make("bedM6")
    await controller.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    now = datetime(2026, 11, 27, 7, tzinfo=UTC)
    request = AlarmRequest(
        enabled=True, hour=12, minute=30, wake_action="memory_2",
        weekdays=tuple(range(7)), reference_time=now,
    )
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now", return_value=now):
        await controller.configure_alarm(request)
    assert frames(c) == ["6e054a00bd", "6e0601f065", "6e1401fe81"]
    assert controller.persisted_app_state == {}
    notify(notify_char, bytearray.fromhex("6e07010278"))
    assert controller.persisted_app_state == {}
    notify(notify_char, bytearray.fromhex("6e07010177"))
    c.save_app_state.assert_called_once_with(controller)
    stored = {"hour": 12, "minute": 30, "wake_action": "memory_2", "daily": True}
    assert controller.persisted_app_state == stored

    restored, other = make("bedM6", transport=restored_transport)
    button = next(spec for spec in restored.controller_button_specs if spec.key == "mlily0_reapply_alarm")
    assert not restored.controller_button_available(button.key)
    restored.restore_persisted_app_state(stored)
    await restored.start_notify()
    assert restored.protocol_diagnostics["last_acknowledged_alarm"] == stored
    assert frames(other) == []
    assert restored.controller_button_available(button.key)
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now", return_value=now):
        await button.press_fn(restored)
    # F0 is Memory 2 on this product; 2F, the app's fallback, is its Yoga position.
    assert frames(other) == ["6e054a00bd", "6e0601f065", "6e1401fe81"]
    assert restored.persisted_app_state == stored

    await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
    assert controller.persisted_app_state == stored
    notify(notify_char, bytearray.fromhex("6e07010278"))
    assert controller.persisted_app_state == {}
    assert c.save_app_state.call_count == 2
    assert not controller.controller_button_available(button.key)
    await restored.stop_notify()
    await controller.stop_notify()


@pytest.mark.parametrize(
    ("product", "wake_action", "high_frame"),
    [
        ("bedc", "flat", "6e060131a6"),
        ("bedc", "zero_g", "6e060145ba"),
        ("bedc", "anti_snore", "6e060146bb"),
        ("bedc", "reading", "6e060130a5"),
        ("bedc", "tv", "6e060158cd"),
        ("bedM6", "yoga", "6e06012fa4"),
        ("bedc", "get_up", "6e06013db2"),
        ("bedHP", "lounge", "6e060159ce"),
        ("M2Pro", "deep_sleep", "6e0601c53a"),
        ("bedc", "memory_1", "6e06012ea3"),
        ("bedM6", "memory_2", "6e0601f065"),
    ],
)
async def test_reapply_alarm_uses_the_products_own_code_for_each_preset(product, wake_action, high_frame):
    controller, coordinator = make(product)
    controller.restore_persisted_app_state({
        "hour": 12, "minute": 30, "wake_action": wake_action, "daily": True,
    })
    await controller.start_notify()
    button = next(spec for spec in controller.controller_button_specs if spec.key == "mlily0_reapply_alarm")
    now = datetime(2026, 11, 27, 7, 0, tzinfo=UTC)
    with patch("custom_components.adjustable_bed.beds.mlily0.controller.dt_util.now", return_value=now):
        await button.press_fn(controller)
    assert frames(coordinator) == ["6e054a00bd", high_frame, "6e1401fe81"]
    await controller.stop_notify()


async def test_reapply_without_an_acknowledged_alarm_sends_nothing():
    controller, c = make()
    await controller.start_notify()
    button = next(spec for spec in controller.controller_button_specs if spec.key == "mlily0_reapply_alarm")
    with raises_key("mlily0_alarm_not_saved"):
        await button.press_fn(controller)
    assert frames(c) == []
    await controller.stop_notify()


@pytest.mark.parametrize("end", ("failure", "disconnect"))
async def test_unfinished_alarm_never_becomes_the_saved_alarm(end):
    controller, c = make()
    await controller.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    now = datetime(2026, 11, 27, 7, tzinfo=UTC)

    async def write(_char, frame, **_kwargs):
        if frame[1] == 6:
            notify(notify_char, bytearray.fromhex("6e07010177"))
        if frame[1] == 0x14 and end == "failure":
            raise TimeoutError("repeat write failed")

    c.client.write_gatt_char.side_effect = write if end == "failure" else None
    request = AlarmRequest(enabled=True, hour=12, wake_action="memory_1", reference_time=now)
    if end == "failure":
        with pytest.raises(TimeoutError, match="repeat write failed"):
            await controller.configure_alarm(request)
    else:
        await controller.configure_alarm(request)
        await controller.stop_notify()
        await controller.start_notify()
        fresh_char, fresh_notify = c.client.start_notify.call_args.args
        fresh_notify(fresh_char, bytearray.fromhex("6e07010177"))
    assert controller.persisted_app_state == {}
    c.save_app_state.assert_not_called()


def test_alarm_restore_rejects_unproved_actions_and_repeat_on_non_repeat_product():
    controller, _ = make("bedpowercool")
    stored = {"hour": 8, "minute": 30, "wake_action": "anti_snore", "daily": False}
    controller.restore_persisted_app_state(stored)
    assert controller.persisted_app_state == stored
    with pytest.raises(ValueError, match="Invalid saved"):
        controller.restore_persisted_app_state({**stored, "wake_action": "memory_2"})
    with pytest.raises(ValueError, match="Invalid saved"):
        controller.restore_persisted_app_state({**stored, "daily": True})


async def test_delayed_ack_cannot_be_assigned_to_a_later_alarm():
    controller, c = make("bedpowercool")
    await controller.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    now = datetime(2026, 11, 27, 7, tzinfo=UTC)
    for hour in (8, 9):
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=hour, wake_action="anti_snore", reference_time=now,
        ))
    notify(notify_char, bytearray.fromhex("6e07010177"))
    assert controller.persisted_app_state == {}
    c.save_app_state.assert_not_called()


@pytest.mark.parametrize("unanswered_adds", (1, 2))
async def test_unanswered_adds_do_not_hide_an_acknowledged_cancel(unanswered_adds):
    controller, c = make("bedpowercool")
    controller.restore_persisted_app_state(
        {"hour": 7, "minute": 30, "wake_action": "anti_snore", "daily": False}
    )
    await controller.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    now = datetime(2026, 11, 27, 7, tzinfo=UTC)
    for hour in range(8, 8 + unanswered_adds):
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=hour, wake_action="anti_snore", reference_time=now,
        ))
    await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
    notify(notify_char, bytearray.fromhex("6e07010278"))
    assert controller.persisted_app_state == {}
    c.save_app_state.assert_called_once_with(controller)
    notify(notify_char, bytearray.fromhex("6e07010177"))
    assert controller.persisted_app_state == {}
    c.save_app_state.assert_called_once_with(controller)


@pytest.mark.parametrize(
    ("product", "enabled", "weekdays", "last_opcode"),
    (
        ("bedpowercool", True, (), 0x06),
        ("bedc", True, tuple(range(7)), 0x14),
        ("bedpowercool", False, (), 0x06),
    ),
)
async def test_acknowledged_alarm_is_saved_when_cancelled_waiter_finishes_write(
    product, enabled, weekdays, last_opcode,
):
    controller, c = make(product)
    saved = {"hour": 8, "minute": 30, "wake_action": "anti_snore", "daily": False}
    if not enabled:
        controller.restore_persisted_app_state(saved)
    await controller.start_notify()
    notify_char, notify = c.client.start_notify.call_args.args
    entered, release = asyncio.Event(), asyncio.Event()
    reply = bytes.fromhex("6e07010177" if enabled else "6e07010278")

    async def write(_char, frame, **_kwargs):
        if frame[1] == last_opcode:
            entered.set()
            await release.wait()
            notify(notify_char, bytearray(reply))

    c.client.write_gatt_char.side_effect = write
    request = AlarmRequest(
        enabled=enabled, hour=8, minute=30, wake_action="anti_snore",
        weekdays=weekdays, reference_time=datetime(2026, 11, 27, 7, tzinfo=UTC),
    )
    task = asyncio.create_task(controller.configure_alarm(request))
    await entered.wait()
    task.cancel()
    c.cancel_command.set()
    await asyncio.sleep(0)
    assert not task.done()
    c.save_app_state.assert_not_called()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    c.save_app_state.assert_called_once_with(controller)
    assert controller.persisted_app_state == ({**saved, "daily": bool(weekdays)} if enabled else {})


@pytest.mark.parametrize("revocation", ["session", "caller"])
async def test_submission_has_no_extra_scheduling_gap(monkeypatch, revocation):
    controller, c = make()
    await controller.start_notify()
    observed = []

    def revoke():
        observed.append("revoked")
        if revocation == "session":
            controller.on_disconnect()
        else:
            c.cancel_command.set()
            task.cancel()

    def trace(*_args, **_kwargs):
        asyncio.get_running_loop().call_soon(revoke)

    async def write(*_args, **_kwargs):
        observed.append("submitted")
        finished = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(finished.set_result, None)
        await finished

    monkeypatch.setattr(c, "record_command_trace", trace)
    c.client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.preset_memory(1))
    if revocation == "caller":
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert observed[:2] == ["submitted", "revoked"]


async def test_release_before_first_tick_sends_nothing():
    controller, c = make()
    await controller.start_notify()
    c.cancel_command.set()
    await controller.hold_control("mlily0_HeadUp", 500)
    assert frames(c) == []
    await controller.stop_notify()


async def test_motor_refresh_ends_in_original_protocol_stop():
    controller, c = make()
    await controller.start_notify()
    await controller.hold_control("mlily0_HeadUp", 300)
    assert frames(c) == ["6e01002493"] * 3 + ["6e01006edd"]
    await controller.stop_notify()


async def test_write_cancellation_settles_before_stop():
    controller, c = make()
    await controller.start_notify()
    entered, release = asyncio.Event(), asyncio.Event()
    writes = []

    async def write(char, packet, **kwargs):
        writes.append(bytes(packet).hex())
        if len(writes) == 1:
            entered.set()
            await release.wait()

    c.client.write_gatt_char = AsyncMock(side_effect=write)
    task = asyncio.create_task(controller.hold_control("mlily0_HeadUp", 500))
    await entered.wait()
    task.cancel()
    c.cancel_command.set()
    await asyncio.sleep(0)
    assert writes == ["6e01002493"]
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert writes == ["6e01002493", "6e01006edd"]
    await controller.stop_notify()


async def test_reconnect_does_not_receive_old_alarm_tail():
    controller, c = make()
    await controller.start_notify()
    original = c.client

    async def replace_link(*args, **kwargs):
        controller.on_disconnect()
        c.client = AsyncMock(is_connected=True)

    original.write_gatt_char.side_effect = replace_link
    with pytest.raises(ConnectionError):
        await controller.configure_alarm(AlarmRequest(enabled=True, hour=12, minute=0,
            wake_action="memory_1", reference_time=datetime(2026, 11, 27, 7, tzinfo=UTC)))
    assert original.write_gatt_char.await_count == 1
    c.client.write_gatt_char.assert_not_awaited()


async def test_failed_movement_is_not_retried_and_still_releases():
    controller, c = make()
    await controller.start_notify()
    c.client.write_gatt_char.side_effect = [TimeoutError("write failed"), None]
    with pytest.raises(TimeoutError):
        await controller.hold_control("mlily0_HeadUp", 300)
    assert frames(c) == ["6e01002493", "6e01006edd"]
    await controller.stop_notify()


async def test_native_alarm_action_exposes_product_modes(hass):
    from tests.alarm_helpers import call_set_alarm

    controller, c = make("bedM6", transport=0)
    await controller.start_notify()
    await call_set_alarm(hass, controller, {
        "enabled": True, "time": "12:00:00", "wake_action": "memory_2",
    }, bed_type="mlily0")
    # The high countdown frame carries this product's F0 override on Nordic too.
    assert bytes(c.client.write_gatt_char.call_args_list[1].args[1])[3] == 0xF0
    c.client.write_gatt_char.reset_mock()
    with raises_key("mlily0_alarm_repeat"):
        await call_set_alarm(hass, controller, {
            "enabled": True, "time": "12:00:00", "wake_action": "memory_2",
            "weekdays": ["monday"],
        }, bed_type="mlily0")
    assert frames(c) == []
    await controller.stop_notify()


@pytest.mark.parametrize("row", json.loads((ROOT / "gatt.json").read_text()), ids=lambda r: r["name"])
def test_frozen_gatt_routes(row):
    key = "n1" if row["name"].endswith("Nordic") else row["name"][-2:].lower()
    route = codec.TRANSPORTS[key]
    assert (route.service_uuid, route.write_uuid, route.notify_uuid) == tuple(
        row[k].lower() for k in ("service", "write", "declared_notify")
    )


def spec_for(controller, key):
    return next(s for s in controller.controller_button_specs if s.key == key)


async def preset_flat(controller):
    await controller.preset_flat()


@pytest.mark.parametrize(
    ("product", "transport", "press", "expected"),
    [
        ("bedc", 1, preset_flat, ["6e010031a0", "6e01006edd"]),
        ("bedc", 0, preset_flat, ["31", "6e"]),
        ("bedc", 1, "mlily0_helpgetup", ["6e01003dac", "6e01006edd"]),
        ("M2Pro", 1, "mlily0_sleepposition", ["6e0100c534", "6e01006edd"]),
        ("bedM6", 1, "mlily0_helpgetup", ["6e010059c8", "6e01006edd"]),
        ("bedM6", 0, "mlily0_helpgetup", ["59", "6e"]),
    ],
)
async def test_press_only_mode_preset_stops_one_tick_later(product, transport, press, expected):
    # The Mode card's press-only control sends STOP at touch-up; a tap puts it
    # on the wire one 100 ms tick after the preset.
    controller, c = make(product, transport=transport)
    await controller.start_notify()
    loop = asyncio.get_running_loop()
    times = []
    c.client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(loop.time())
    await (press(controller) if callable(press) else spec_for(controller, press).press_fn(controller))
    assert frames(c) == expected
    assert times[1] - times[0] == pytest.approx(0.1)

    # A preset held back by STOP sends no release of its own.
    c.client.write_gatt_char.reset_mock()
    c.cancel_command.set()
    await controller.preset_flat()
    assert frames(c) == []
    await controller.stop_notify()


@pytest.mark.parametrize(
    ("product", "key", "expected"),
    [
        # HP's Get Up is a short and long Mode button: no STOP, and a save.
        ("bedHP", "mlily0_helpgetup", ["6e01003dac"]),
        ("bedHP", "mlily0_helpgetup_save", ["6e0100f867"]),
        ("bedc", "mlily0_zerogravity", ["6e010045b4"]),
        ("bedc", "mlily0_zerogravity_save", ["6e010066d5"]),
    ],
)
async def test_short_and_long_presets_send_once(product, key, expected):
    controller, c = make(product)
    await controller.start_notify()
    spec = spec_for(controller, key)
    assert spec.hold is None
    await spec.press_fn(controller)
    assert frames(c) == expected
    await controller.stop_notify()


async def test_memory_recall_and_save_send_once():
    controller, c = make("bedc")
    await controller.start_notify()
    await controller.preset_memory(1)
    await controller.program_memory(1)
    assert frames(c) == ["6e01002e9d", "6e01002b9a"]
    await controller.stop_notify()


@pytest.mark.parametrize(
    ("product", "held"),
    [
        ("bedc", ("mlily0_MotorReset", "mlily0_HelpGetUp")),
        ("M2Pro", ("mlily0_MotorReset", "mlily0_HelpGetUp", "mlily0_SleepPosition")),
        ("bedHP", ("mlily0_MotorReset",)),
    ],
)
def test_press_only_presets_offer_the_apps_hold(product, held):
    controller, _ = make(product)
    assert tuple(
        o for o in controller.held_control_options
        if o.removeprefix("mlily0_") not in controller.movement_actions
    ) == held
    assert controller.standard_button_hold_spec("preset_flat") == ControllerHoldSpec("mlily0_MotorReset")
    holds = {s.key: s.hold for s in controller.controller_button_specs if s.hold is not None}
    assert holds == {
        "mlily0_" + control.removeprefix("mlily0_").lower(): ControllerHoldSpec(control)
        for control in held if control != "mlily0_MotorReset"
    }


async def test_card_holds_the_press_only_presets(hass):
    c = music_runtime(hass, "bedc")
    try:
        # What the card reads to press-and-hold a button.
        held = {
            spec.key if (spec := getattr(e, "_spec", None)) else e.entity_description.key:
            e.extra_state_attributes.get("held_control")
            for e in button._button_entities_for(hass, c)
        }
        assert held["preset_flat"] == "mlily0_MotorReset"
        assert held["mlily0_helpgetup"] == "mlily0_HelpGetUp"
        assert held["mlily0_zerogravity"] is None
    finally:
        await shutdown(c)


async def test_held_preset_sends_once_then_stop_at_release():
    # No 100 ms refresh: the app sends the preset once at touch-down.
    controller, c = make("bedc")
    await controller.start_notify()
    loop = asyncio.get_running_loop()
    times = []
    c.client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(loop.time())
    held = loop.time()
    await controller.hold_control("mlily0_HelpGetUp", 1500)
    assert frames(c) == ["6e01003dac", "6e01006edd"]
    # The preset waits at most one pacing tick; STOP goes out when the hold ends.
    assert times[0] - held <= 0.1
    assert times[1] - held == pytest.approx(1.5)

    c.client.write_gatt_char.reset_mock()
    c.cancel_command.set()
    await controller.hold_control("mlily0_MotorReset", 1500)
    assert frames(c) == []
    await controller.stop_notify()


@pytest.mark.parametrize("replacement", ("stop_event", "task_cancel"))
async def test_released_or_cancelled_hold_still_stops(replacement):
    controller, c = make("bedc")
    await controller.start_notify()
    pressed = asyncio.Event()

    async def write(_char, packet, **_kwargs):
        if bytes(packet) == codec.function(0x31):
            pressed.set()

    c.client.write_gatt_char.side_effect = write
    task = asyncio.create_task(controller.hold_control("mlily0_MotorReset", 30000))
    await pressed.wait()
    c.cancel_command.set()
    if replacement == "task_cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert frames(c) == ["6e010031a0", "6e01006edd"]
    await controller.stop_notify()


async def test_motion_release_keeps_original_connected_client_after_replacement():
    controller, c = make()
    await controller.start_notify()
    old = c.client

    async def replace_link(*args, **kwargs):
        if old.write_gatt_char.await_count == 1:
            controller.on_disconnect()
            c.client = AsyncMock(is_connected=True)
            c.cancel_command.set()

    old.write_gatt_char.side_effect = replace_link
    await controller.hold_control("mlily0_HeadUp", 300)
    assert [bytes(call.args[1]).hex() for call in old.write_gatt_char.call_args_list] == [
        "6e01002493", "6e01006edd",
    ]
    c.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("packet", "expected"), [
    ("6e200b02010201040206b5", [("deviceMassageHeadStrengthStatusEvent", 4), ("deviceMassageFootStrengthStatusEvent", 6)]),
    ("6e2009020202000370", [("deviceMassageModeStatusEvent", 3)]),
    ("6e200b0401020012345636", [("deviceRGBStripColorStatusEvent", {"rgba_bytes": [18, 52, 86, 255]})]),
])
def test_accepted_massage_and_rgb_fields_are_diagnostics(packet, expected):
    # Synthetic frames built from the accepted field offsets, not hardware captures.
    b = bytearray.fromhex(packet)
    b[-1] = sum(b[:-1]) & 0xFF
    events = []
    receiver = Receiver(lambda name, value: events.append((name, value)))
    receiver.feed(bytes(b))
    assert events == expected
    events.clear()
    b[-1] ^= 1
    receiver.feed(bytes(b))
    assert events == [] and receiver.rejection == "Invalid notification checksum"


# The two products whose objects set the music card flag (offset 0x40).
MUSIC_PRODUCTS = {"bedm10", "bedm3promusic"}
# The volume step keys are left out: the Music volume number sets any level.
MUSIC_KEYS = {
    "music_bluetooth", "music_source", "music_previous", "music_play_pause", "music_next",
}


@pytest.mark.parametrize("product", PROFILES)
def test_music_card_controls_follow_the_product_flag(product):
    controller, _ = make(product)
    music = product in MUSIC_PRODUCTS
    keys = {s.key for s in controller.controller_button_specs if s.key.startswith("music_")}
    assert keys == (MUSIC_KEYS if music else set())
    assert [s.key for s in controller.controller_number_specs] == (["mlily0_music_volume"] if music else [])
    assert [s.key for s in controller.controller_select_specs] == (["mlily0_music_sync"] if music else [])
    # No capability reply gates the card: it is offered before any connection.
    assert all(controller.controller_button_available(key) for key in keys)
    assert not any(
        s.requires_live_connection for s in controller.controller_button_specs if s.key in keys
    )


def music_runtime(hass, product, *, nordic=False):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: "AA:BB:CC:DD:EE:30", CONF_NAME: "MLILY",
        const.CONF_BED_TYPE: const.BED_TYPE_MLILY0, const.CONF_PROTOCOL_VARIANT: product,
    })
    entry.add_to_hass(hass)
    c = AdjustableBedCoordinator(hass, entry)
    c._client = MagicMock(is_connected=True)
    c._client.write_gatt_char = AsyncMock()
    c._client.stop_notify = AsyncMock()
    c._client.disconnect = AsyncMock()
    c._controller = MlilyController(c, product=product)
    c._offline_controller = MlilyController(c, product=product)
    c._controller._link = Link(
        c._client,
        SimpleNamespace(uuid="tx", handle=1, properties=["write"]),
        SimpleNamespace(uuid="rx", handle=2, properties=["notify"]),
        nordic,
    )
    c.async_ensure_connected = AsyncMock(return_value=True)
    c._async_refresh_controller_auth = AsyncMock()
    return c


async def test_powercool_fans_and_hours_keep_their_entity_keys_and_commands(hass):
    c = music_runtime(hass, "bedpowercool")
    try:
        buttons = {
            spec.key: spec.name for e in button._button_entities_for(hass, c)
            if (spec := getattr(e, "_spec", None)) is not None
        }
        assert buttons["mlily0_massageheadinstensitystrengthen"] == "Head fan"
        assert buttons["mlily0_massagefootinstensitystrengthen"] == "Foot fan"
        timer = next(e for e in select._select_entities_for(hass, c)
                     if e.entity_description.key == "massage_timer")
        assert timer.translation_key == "fan_timer"
        assert timer.options == ["120 min", "180 min", "300 min"]
        for option in timer.options:
            await timer.async_select_option(option)
        assert ha_frames(c) == ["6e01005fce", "6e010063d2", "6e010061d0"]
    finally:
        await shutdown(c)


@pytest.mark.parametrize(("product", "nordic"), [("bedm10", False), ("bedm3promusic", True)])
async def test_music_card_entities_send_the_cards_frames(hass, product, nordic):
    c = music_runtime(hass, product, nordic=nordic)
    buttons = {
        e._spec.key: e for e in button._button_entities_for(hass, c)
        if getattr(e, "_spec", None) is not None and e._spec.key in MUSIC_KEYS
    }
    volume = next(e for e in number._number_entities_for(hass, c)
                  if e.translation_key == "mlily0_music_volume")
    sync = next(e for e in select._select_entities_for(hass, c)
                if e.translation_key == "mlily0_music_sync")
    stop = "6e" if nordic else "6e01006edd"

    def key(code):
        return f"{code:02x}" if nordic else codec.function(code).hex()

    try:
        expected = {
            "music_bluetooth": [key(0xD8)],
            "music_source": [key(0xC4)],
            # The card's tap-and-release control sends STOP on release.
            "music_previous": [key(0xD2), stop],
            "music_play_pause": [key(0xD7), stop],
            "music_next": [key(0xD3), stop],
        }
        assert set(buttons) == set(expected)
        with virtual_clock():
            await volume.async_set_native_value(8)
            assert volume.native_value == 8
            for name, sent in expected.items():
                c._client.write_gatt_char.reset_mock()
                await buttons[name].async_press()
                assert ha_frames(c) == sent, name
            # No key steps the volume, so the level sent stays shown.
            assert volume.native_value == 8
            c._client.write_gatt_char.reset_mock()
            await volume.async_set_native_value(15)
            for option in ("low", "medium", "high", "off"):
                await sync.async_select_option(option)
                assert sync.current_option == option
        # The card's settings stay framed on Nordic too.
        assert ha_frames(c) == ["6e88d10fd6", "6e88d201c9", "6e88d202ca", "6e88d203cb", "6e88d200c8"]
        assert volume.native_value == 15
    finally:
        await shutdown(c)


async def test_track_key_releases_one_tick_later_and_only_after_the_key():
    controller, c = make("bedm10")
    await controller.start_notify()
    loop = asyncio.get_running_loop()
    times = []
    c.client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(loop.time())
    next_track = next(s for s in controller.controller_button_specs if s.key == "music_next")
    await next_track.press_fn(controller)
    assert frames(c) == ["6e0100d342", "6e01006edd"]
    assert times[1] - times[0] == pytest.approx(0.1)

    # A key held back by STOP sends no release of its own.
    c.client.write_gatt_char.reset_mock()
    c.cancel_command.set()
    await next_track.press_fn(controller)
    assert frames(c) == []
    await controller.stop_notify()


async def test_music_card_has_no_side():
    controller, c = make("bedm10")
    await controller.start_notify()
    with controller.side_scope("right"), raises_key("side_not_supported"):
        await controller.music_key("music_play_pause")
    with controller.side_scope("left"), raises_key("side_not_supported"):
        await controller.set_music_volume(3)
    assert frames(c) == []
    await controller.stop_notify()


@pytest.mark.parametrize("replacement", ("stop_event", "task_cancel"))
async def test_submitted_track_key_always_gets_its_release(replacement):
    controller, c = make("bedm10")
    await controller.start_notify()
    keyed = asyncio.Event()

    async def write(_char, packet, **_kwargs):
        if bytes(packet) == codec.function(0xD3):
            keyed.set()
            # A replacing command arrives once the key has gone out.
            c.cancel_command.set()

    c.client.write_gatt_char.side_effect = write
    next_track = next(s for s in controller.controller_button_specs if s.key == "music_next")
    task = asyncio.create_task(next_track.press_fn(controller))
    await keyed.wait()
    if replacement == "task_cancel":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        await task
    assert frames(c) == ["6e0100d342", "6e01006edd"]
    await controller.stop_notify()


async def test_music_vibration_asks_not_to_cancel_running_commands(hass):
    c = music_runtime(hass, "bedm10")
    sync = next(e for e in select._select_entities_for(hass, c)
                if e.translation_key == "mlily0_music_sync")
    try:
        with (
            virtual_clock(),
            patch.object(
                c, "async_execute_controller_command", wraps=c.async_execute_controller_command
            ) as execute,
        ):
            await sync.async_select_option("medium")
        # Like the music buttons and Volume, it does not cancel a running movement.
        assert execute.call_args.kwargs["cancel_running"] is False
        assert ha_frames(c) == ["6e88d202ca"]
    finally:
        await shutdown(c)
