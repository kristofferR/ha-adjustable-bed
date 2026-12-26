"""Casper Base 1.0.8 product, transport, cleanup and live sensor integration contracts."""

from __future__ import annotations

import asyncio
import gzip
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.adjustable_bed.app_profiles import hidden_generic_fields, per_side_profile
from custom_components.adjustable_bed.beds.casper_base.catalog import ACTIONS, PRODUCTS
from custom_components.adjustable_bed.beds.casper_base.controller import CasperBaseController
from custom_components.adjustable_bed.beds.casper_base.protocol import Event, Request
from custom_components.adjustable_bed.beds.casper_sleep.controller import CasperSleepController
from custom_components.adjustable_bed.beds.casper_sleep.protocol import (
    NOTIFY,
    SERVICES,
    WRITE,
    envelope,
)
from custom_components.adjustable_bed.codec.richmat import TRANSPORTS
from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
from custom_components.adjustable_bed.profiles.casper import TRANSPORTS as PROFILE_TRANSPORTS
from custom_components.adjustable_bed.validators import get_variants_for_bed_type
from tests.state_helpers import state_writer


def char(uuid, *properties):
    return SimpleNamespace(uuid=uuid, handle=1, properties=list(properties))


def make(model="casperpro", *, transport=1, kind=None):
    c = MagicMock()
    c._protocol_variant = model
    c.cancel_command = asyncio.Event()
    c.position_started_at = None
    c.motor_pulse_count = 3

    def discard_background_task(coro, _name):
        coro.close()
        return MagicMock()

    c.hass.async_create_background_task.side_effect = discard_background_task
    c.controller_state = {}
    c.handle_controller_state_update.side_effect = lambda k, v: c.controller_state.update({k: v})
    c.handle_controller_state_updates.side_effect = state_writer(c.controller_state)
    c.client = MagicMock(is_connected=True, mtu_size=23)
    c.client.write_gatt_char = AsyncMock()
    c.client.start_notify = AsyncMock()
    c.client.stop_notify = AsyncMock()
    gatt = TRANSPORTS[PROFILE_TRANSPORTS[transport]]
    service, write = gatt.service_uuid, gatt.write_uuid
    chars = [char(write, "write", "write-without-response"), char("1234", "notify")]
    if kind:
        service = SERVICES[0]
        chars = [char(WRITE, "write", "write-without-response"), char(NOTIFY, "notify")]
    c.client.services = [SimpleNamespace(uuid=service, characteristics=chars)]
    ctrl = CasperSleepController(c, kind=kind) if kind else CasperBaseController(c, product=model)
    return ctrl, c


def frames(c):
    return [bytes(call.args[1]).hex() for call in c.client.write_gatt_char.call_args_list]


@pytest.fixture(autouse=True)
def fast_sleep(monkeypatch):
    delays = []
    real = asyncio.sleep

    async def short(delay):
        delays.append(delay)
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", short)
    return delays


@pytest.mark.parametrize("transport", range(6))
async def test_gatt_init_and_write_type(transport):
    ctrl, c = make(transport=transport)
    await ctrl.start_notify()
    expected = (
        ["00", "01", "01", "01"]
        if transport == 0
        else ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    )
    assert frames(c) == expected
    assert all(call.kwargs["response"] is False for call in c.client.write_gatt_char.call_args_list)
    assert ctrl._single == (transport == 0)
    assert c.client.start_notify.call_args.args[0].uuid == "1234"


@pytest.mark.parametrize("model", PRODUCTS)
async def test_every_product_has_exact_catalog_actions(model):
    ctrl, c = make(model)
    expected = {
        ACTIONS[i][0]: (ACTIONS[i][1], ACTIONS[i][2])
        for group in PRODUCTS[model][1:6]
        for i in group
    }
    assert ctrl.actions == expected
    assert not ctrl.supports_single_address_pairing  # Transport must be verified first.
    assert len({s.key for s in ctrl.controller_button_specs}) == len(ctrl.controller_button_specs)
    assert ctrl.memory_slot_count == max(
        [i for i in range(1, 4) if f"MemoryPosition{i}" in expected], default=0
    )
    with pytest.raises(ValueError):
        await ctrl.async_perform_casper_base_action("None")
    assert not frames(c)


async def test_model_axes_and_cancelled_cleanup(fast_sleep):
    pro, c = make()
    await pro.start_notify()
    c.client.write_gatt_char.reset_mock()

    async def write(*args, **kwargs):
        c.cancel_command.set()

    c.client.write_gatt_char.side_effect = write
    await pro.async_perform_casper_base_action("LumberUp")
    assert frames(c) == ["6e01003fae", "6e01006edd"]
    maxctrl, c = make("caspermax")
    await maxctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    await maxctrl.async_perform_casper_base_action("LumberUp")
    assert frames(c) == ["6e010041b0"] * 3 + ["6e01006edd"]
    assert fast_sleep.count(0.1) >= 4


async def test_cleanup_on_task_cancel():
    ctrl, c = make()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()

    async def write(*args, **kwargs):
        if bytes(args[1])[3] == 0x24:
            raise asyncio.CancelledError

    c.client.write_gatt_char.side_effect = write
    with pytest.raises(asyncio.CancelledError):
        await ctrl.move_back_up()
    assert frames(c) == ["6e01002493", "6e01006edd"]


async def test_side_binding_and_music_default_left():
    ctrl, c = make("hushl400sh")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with ctrl.side_scope("right"):
        await ctrl.async_perform_casper_base_action("MotorReset")
    assert frames(c) == ["6e010131a1"]
    ctrl, c = make("nisconup355b")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ValueError):
        await ctrl.async_perform_casper_base_action("MusicNextSong", music_page=True)
    ctrl._consume(Event("music_available", {}))
    await ctrl.async_perform_casper_base_action("MusicNextSong", music_page=True)
    assert frames(c) == ["6e0100d342"]


async def test_external_detector_threshold_distinct_from_manual():
    ctrl, c = make()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    for _ in range(4):
        await ctrl._snore_result(1)
    await ctrl._snore_result(2)
    assert not frames(c)
    await ctrl._snore_result(1)
    assert frames(c) == ["6e010046b5"]
    assert ctrl._snore_count == 0
    await ctrl.async_perform_casper_base_action("AntiSnoring", save=True)
    assert frames(c)[-1] == "6e010069d8"
    await ctrl._snore_result(1)
    await ctrl._snore_result(None)
    assert ctrl._snore_count == 0


async def test_external_detector_recall_invalidates_estimates(monkeypatch):
    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    hook = MagicMock()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.casper_base.controller.notify_untracked_preset",
        hook,
    )
    for _ in range(4):
        await ctrl._snore_result(1)
    hook.assert_not_called()
    await ctrl._snore_result(1)
    hook.assert_called_once_with(c)


def test_max_offers_estimates_for_its_directional_axes():
    from custom_components.adjustable_bed.position_estimate_flow import eligible_motors

    ctrl, _ = make("caspermax")
    assert [spec.key for spec in ctrl.motor_control_specs] == ["back", "legs", "head", "lumbar"]
    assert eligible_motors(ctrl) == ["back", "legs", "head"]


def test_no_estimates_where_the_bed_moves_on_its_own():
    from custom_components.adjustable_bed.position_estimate_flow import eligible_motors
    from tests.test_mlily_remote import make as make_mlily

    # A hardware alarm recalls a preset later, with no command to time.
    alarm, _ = make("nisconup355b")
    assert eligible_motors(alarm) == []
    # The MLILY remote builds its own recall buttons, which leave estimates trusted.
    mlily, _ = make_mlily()
    assert eligible_motors(mlily) == []


def test_only_recalls_that_move_the_bed_invalidate_estimates():
    ctrl, _ = make("caspermax")
    invalidating = {spec.key for spec in ctrl.controller_button_specs if spec.invalidates_position}
    # Flat and memory recall use the shared preset buttons, which already invalidate.
    assert invalidating == {
        "casper_antisnoring",
        "casper_loungeposition",
        "casper_zerogravity",
        "casper_tvposition",
    }


async def test_alarm_and_light_capability_gates():
    ctrl, c = make("nisconup355b")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ValueError):
        await ctrl.async_execute_casper_base_request(Request("rgb_power"))
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_execute_casper_base_request(Request("rgb_timer", value=300))
    assert frames(c) == ["6e200a04020100012ccc"]
    with pytest.raises(ValueError):
        await ctrl.async_execute_casper_base_request(Request("rgb_timer", value=301))
    ctrl._consume(Event("clock_available", {}))
    await ctrl.async_execute_casper_base_request(
        Request("repeat_alarm", slot=1, hour=7, minute=30, mode="ZeroGravity", days=(0,))
    )
    assert frames(c)[-1] == "6e200d0501010100071e45818e"
    with pytest.raises(ValueError):
        await ctrl.async_execute_casper_base_request(
            Request("repeat_alarm", mode="MemoryPosition3")
        )


@pytest.mark.parametrize("kind", ["mm", "sxb"])
async def test_sensor_mtu_write_type_and_per_device_sequence(kind):
    ctrl, c = make(kind=kind)
    await ctrl.start_notify()
    assert all(len(bytes(x.args[1])) <= 20 for x in c.client.write_gatt_char.call_args_list)
    assert all(
        x.kwargs["response"] == (kind == "sxb") for x in c.client.write_gatt_char.call_args_list
    )
    ctrl._sequence = 255
    c.client.write_gatt_char.reset_mock()
    assert isinstance(ctrl, CasperSleepController)
    await ctrl._send("q_part", Request("sensor_query_part"))
    packet = bytes.fromhex("".join(frames(c)))
    assert packet[1] == 1
    assert json.loads(packet[14:]) == {
        "id": 1,
        "cmd": "s_part" if kind == "mm" else "q_part",
        "val": None,
    }
    assert ctrl._sequence == 2


@pytest.mark.parametrize("kind", ["mm", "sxb"])
async def test_late_reply_to_another_command_cannot_complete_a_query(kind):
    ctrl, c = make(kind=kind)
    await ctrl.start_notify()  # sends s_time without awaiting its reply
    ctrl._receive.reset("q_part")
    ctrl._pending = asyncio.get_running_loop().create_future()

    late = {"id": 1, "cmd": "s_time", "val": {"error": 0, "type": "bed-sensor", "ver": "1"}}
    ctrl._on_notification(None, bytearray(envelope(late, 1)))
    assert not ctrl._pending.done()
    assert "casper_sleep_part" not in c.controller_state

    reply = {"id": 2, "cmd": "s_part" if kind == "mm" else "q_part", "val": 3}
    ctrl._on_notification(None, bytearray(envelope(reply, 2)))
    assert ctrl._pending.result() == reply
    assert c.controller_state["casper_sleep_part"] == 3


async def test_information_nullable_error_ignoring_merge():
    ctrl, c = make(kind="sxb")
    ctrl._receive.reset("s_init")
    ctrl._consume({"id": 1, "cmd": "s_init", "val": {"error": 5, "type": "bed-sensor", "ver": "1"}})
    ctrl._consume({"val": {"error": 9, "ver": "2"}})
    assert c.controller_state["casper_sleep_info"] == {"error": 9, "type": "bed-sensor", "ver": "2"}
    with pytest.raises(ValueError):
        ctrl._consume({"val": {"type": 5}})
    assert c.controller_state["casper_sleep_info"]["type"] == "bed-sensor"


@pytest.mark.parametrize(
    ("kind", "live", "expected"),
    [
        ("sxb", [0, 1, 72, 15, 1], (72, 15)),
        ("sxb", [0, 1, 72.0, 15.0, 1], (72, 15)),
        # Whole per-minute values, rounded as the app shows them.
        ("sxb", [0, 1, 72.75, 15.25, 1], (73, 15)),
        ("sxb", [0, 0], (None, None)),
        ("mm", "1-1-0x48-0x0f-1-0-0-0", (72, 15)),
        ("mm", "0-1-72-15-1-0-0-0", (None, None)),
    ],
)
async def test_live_notifications_publish_numeric_rates(kind, live, expected):
    ctrl, c = make(kind=kind)
    ctrl._receive.reset("q_realtime")
    packet = envelope({"id": 1, "cmd": "q_realtime", "val": {"L": live, "R": live}}, 1)
    ctrl._on_notification(None, bytearray(packet))

    for side in ("L", "R"):
        for field, value in zip(("heart", "breath"), expected, strict=True):
            actual = c.controller_state[f"casper_sleep_{side}_{field}"]
            assert actual == value
            assert type(actual) is type(value)


@pytest.mark.parametrize("kind", ["mm", "sxb"])
async def test_sensor_report_handshake_and_decode(kind):
    ctrl, c = make(kind=kind)
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    r = Request("sensor_report", part=1 if kind == "mm" else 11, year=2026, month=11, day=3)
    ctrl._report_request = r
    ctrl._receive.reset("q_report")
    ctrl._consume({"id": 1, "cmd": "q_report", "val": {"fsize": 20}})
    assert ctrl._receive.report_size == 20
    ctrl._receive.reset("q_report_allow")
    body = gzip.compress(json.dumps({"day": "2026-11-03", "score": 80}).encode())
    ctrl._receive.report_size = len(body)
    raw = body if kind == "mm" else bytes(14) + body
    ctrl._on_notification(None, bytearray(raw))
    report = c.controller_state["casper_sleep_report"]
    assert report["key"] == f"2026-11-03-{r.part}"
    assert report["data"]["score"] == 80
    ctrl.on_disconnect()
    assert ctrl._receive.action is None


def test_findable_product_variants_and_profile_ownership():
    assert "Casper Base" in BED_TYPE_DISPLAY_NAMES["casper_base"]
    assert set(get_variants_for_bed_type("casper_base")) == set(PRODUCTS)
    assert per_side_profile("casper_base", "caspermax").variant_owned
    assert "motor_count" in hidden_generic_fields("casper_base", "caspermax")


async def test_automatic_detector_timer_replacement_and_disposal(hass, monkeypatch):
    ctrl, c = make()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    c.hass = hass

    async def execute(fn, **kwargs):
        await fn(ctrl)

    c.async_execute_controller_command = AsyncMock(side_effect=execute)
    real_sleep = asyncio.sleep
    ticks = asyncio.Queue()

    async def controlled_sleep(delay):
        if delay == 3:
            await ticks.get()
        else:
            await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", controlled_sleep)
    hass.states.async_set("sensor.external_detector", "1")
    request = Request("snore_detector", source="sensor.external_detector")
    await ctrl.async_execute_casper_base_request(request)
    first = ctrl._snore_poll
    await real_sleep(0)
    assert not frames(c)  # First sample waits a full detector period.
    await ctrl.async_execute_casper_base_request(request)
    second = ctrl._snore_poll
    await real_sleep(0)
    assert first.cancelled() and ctrl._snore_poll is second
    for _ in range(5):
        ticks.put_nowait(None)
    async with asyncio.timeout(1):
        while not frames(c):
            await real_sleep(0)
    assert frames(c) == ["6e010046b5"]
    ctrl.on_disconnect()
    await real_sleep(0)
    assert second.cancelled() and ctrl._snore_poll is None
    count = len(frames(c))
    ticks.put_nowait(None)
    await real_sleep(0)
    assert len(frames(c)) == count


async def test_sensor_live_replacement_and_local_stop(hass, monkeypatch):
    ctrl, c = make(kind="mm")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    c.hass = hass
    real_sleep = asyncio.sleep
    ticks = asyncio.Queue()

    async def sleep_tick(delay):
        if delay == 2:
            await ticks.get()
        else:
            await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", sleep_tick)

    async def execute(fn, **kwargs):
        await fn(ctrl)

    c.async_execute_controller_command = AsyncMock(side_effect=execute)
    ctrl._query_live = AsyncMock()
    await ctrl.async_execute_casper_base_request(Request("sensor_live"))
    first = ctrl._poll
    await real_sleep(0)
    await ctrl.async_execute_casper_base_request(Request("sensor_live"))
    second = ctrl._poll
    await real_sleep(0)
    assert first.cancelled() and ctrl._poll is second
    ticks.put_nowait(None)
    async with asyncio.timeout(1):
        while not ctrl._query_live.await_count:
            await real_sleep(0)
    await ctrl.async_execute_casper_base_request(Request("sensor_stop"))
    await real_sleep(0)
    assert second.cancelled() and ctrl._poll is None and ctrl._receive.action is None
    assert not frames(c)  # No fabricated sensor STOP packet.


async def test_remote_finder_sends_no_bed_setup_or_locator_command():
    from custom_components.adjustable_bed.beds.casper_sleep.controller import CasperRemoteController

    _, c = make()
    c.client.services = []
    ctrl = CasperRemoteController(c)
    await ctrl.start_notify()
    await ctrl.async_execute_casper_base_request(Request("remote_find"))
    assert not frames(c)
    assert c.controller_state["casper_remote_status"] == "connected"
    with pytest.raises(ValueError):
        ctrl.validate_casper_base_request(Request("sensor_time"))


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("RM-123", "casper_sleep_mm"),
        ("HJ-123", "casper_sleep_sxb"),
        ("rm-123", None),
        ("prefixRM-123", None),
    ],
)
def test_sensor_classifier_is_separate_from_scan_substring(name, expected):
    from custom_components.adjustable_bed.detection import detect_bed_type

    info = SimpleNamespace(
        name=name,
        address="AA:BB:CC:DD:EE:FF",
        service_uuids=[],
        manufacturer_data={},
        service_data={},
    )
    result = detect_bed_type(info)
    assert (result if result in ("casper_sleep_mm", "casper_sleep_sxb") else None) == expected


async def test_side_bound_button_and_cover_callbacks_keep_their_side():
    ctrl, c = make("hushl400sh")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with ctrl.side_scope("right"):
        # Flat is the app's Motor reset action.
        await ctrl.preset_flat()
        assert frames(c) == ["6e010131a1"]
        c.client.write_gatt_char.reset_mock()
        back = next(s for s in ctrl.motor_control_specs if s.key == "back")
        await back.open_fn(ctrl)
    assert frames(c) == ["6e01012494"] * 3 + ["6e01016ede"]


async def assert_timer_select_sends_the_timer_actions(build) -> None:
    """The massage timer select sends exactly what each timer action's button sent."""
    ctrl, _ = build()
    timers = ctrl.massage_timer_actions
    assert ctrl.supports_massage_timer is bool(timers)
    assert ctrl.massage_timer_options == sorted(timers)
    assert not ctrl.massage_timer_can_turn_off
    assert not {
        spec.key for spec in ctrl.controller_button_specs if "minutetimer" in spec.key
    }


    async def sent(run) -> list[str]:
        connected, c = build()
        await connected.start_notify()
        c.client.write_gatt_char.reset_mock()
        await run(connected)
        return frames(c)

    for minutes, action in timers.items():
        by_button = await sent(lambda b, a=action: b.async_perform_casper_base_action(a))
        by_select = await sent(lambda b, m=minutes: b.set_massage_timer(m))
        assert by_select == by_button != []
    with pytest.raises(ValueError):
        await ctrl.set_massage_timer(15)


@pytest.mark.parametrize("model", PRODUCTS)
async def test_massage_timer_actions_are_one_select(model):
    await assert_timer_select_sends_the_timer_actions(lambda: make(model))


@pytest.mark.parametrize(("model", "clock"), [("caspermax", False), ("nisconup355b", True)])
async def test_startup_queries_survive_a_stale_stop(model, clock, monkeypatch):
    from custom_components.adjustable_bed.beds.casper_base import controller as casper
    from custom_components.adjustable_bed.codec import richmat as codec

    now = datetime(2026, 12, 4, 3, 30, 15)
    monkeypatch.setattr(casper.dt_util, "now", lambda: now)
    ctrl, c = make(model)
    c.cancel_command.set()
    await ctrl.start_notify()
    sent = frames(c)
    # The four startup queries, then clock sync on models with repeating alarms.
    assert len(sent) == 4 + clock
    if clock:
        assert sent[-1] == codec.calendar(now, build=codec.record_20_len).hex()


async def test_light_page_opens_the_rgb_light_and_timer():
    ctrl, c = make("caspermax")
    assert not ctrl.supports_light_color_control
    assert ctrl.light_color_control_pending and ctrl.light_timer_pending
    assert ctrl.retained_entity_keys == {
        ("light", "under_bed_lights"),
        ("select", "light_timer"),
        ("number", "light_level"),
    }
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    assert ctrl.supports_light_color_control and ctrl.supports_discrete_light_control
    assert ctrl.supported_color_mode == "rgb" and ctrl.light_state_is_assumed
    assert not ctrl.light_color_control_pending and ctrl.retained_entity_keys == frozenset()
    assert ctrl.light_timer_options[:3] == ["Always On", "1 min", "2 min"]
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color((255, 0, 0))
    await ctrl.lights_off()
    await ctrl.lights_on()
    from custom_components.adjustable_bed.codec import richmat as codec

    # Off is the light-off command; on repeats the last colour, which also lights it.
    red = codec.rgb(255, 0, 0).hex()
    assert frames(c) == [red, "6e010075e4", red]
    await ctrl.set_light_timer("Always On")
    assert frames(c)[-1] == "6e0bffff77"
    await ctrl.set_light_timer("5 min")
    assert frames(c)[-1] == "6e0b012ca6"


def test_pro_and_rgb_products_have_no_ordinary_light_entity():
    pro, _ = make("casperpro")
    pro._consume(Event("light_available", {}))
    assert not pro.supports_light_color_control and pro.retained_entity_keys == frozenset()


async def test_light_command_right_after_connect_waits_for_the_light_reply():
    ctrl, c = make("caspermax")
    await ctrl.start_notify()

    async def reply():
        await asyncio.sleep(0)
        ctrl._consume(Event("light_available", {}))

    task = asyncio.create_task(reply())
    await ctrl.set_light_timer("Always On")
    await task
    assert frames(c)[-1] == "6e0bffff77"


async def test_sequential_switch_keeps_recall_protected_during_light_reconnect(
    held_light_controller, monkeypatch
):
    old, c, _ = held_light_controller
    await old.start_notify()
    old._consume(Event("light_available", {}))
    await old.async_perform_casper_base_action("LoungePosition")
    old.on_connection_release("sequential_switch")
    old.on_disconnect()
    request = Request("light_off")
    old.validate_casper_base_request(request)  # Offline service preflight.

    c.capability_controller = old
    c.last_disconnect_reason = "sequential_switch"
    current = CasperBaseController(c, product="caspermax")
    c.client.write_gatt_char.reset_mock()
    await current.start_notify()
    assert frames(c) == []  # Startup queries would interrupt the recall, too.
    current.validate_casper_base_request(request)

    real_wait = asyncio.wait_for
    waiting = asyncio.Event()
    settled = asyncio.Event()

    async def wait_for(awaitable, timeout):
        if timeout > 1:
            # Advance the simulated recall without waiting for its real timeout.
            awaitable.close()
            waiting.set()
            await settled.wait()
            raise TimeoutError
        return await real_wait(awaitable, timeout)

    async def light_reply(_characteristic, packet, **kwargs):
        if packet.hex() == "6e0a000179":
            current._consume(Event("light_available", {}))

    monkeypatch.setattr(asyncio, "wait_for", wait_for)
    c.client.write_gatt_char.side_effect = light_reply
    command = asyncio.create_task(current.async_execute_casper_base_request(request))
    await waiting.wait()
    assert frames(c) == []
    current._preset_until = 0.0
    settled.set()
    await command
    assert frames(c) == ["6e02010071", "6e08010178", "6e0a000179", "6e15010185", "6e010075e4"]


def test_hush_keeps_confirmed_light_capability_after_disconnect():
    from custom_components.adjustable_bed.beds.hush_base.controller import HushBaseController

    _, c = make()
    ctrl = HushBaseController(c, product="hushl400")
    ctrl._consume(Event("light_available", {}))
    ctrl.on_disconnect()
    # L400's light is the ordinary light page, not the RGB strip.
    ctrl.validate_casper_base_request(Request("light_seconds", value=300))


async def test_movement_cleanup_cannot_send_stop_on_a_replacement_link():
    ctrl, c = make()
    await ctrl.start_notify()
    old_client = c.client
    new_client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
    c.motor_pulse_count = 1

    async def replace_link(*_args, **_kwargs):
        c.client = new_client

    old_client.write_gatt_char.reset_mock()
    old_client.write_gatt_char.side_effect = replace_link
    with pytest.raises(ConnectionError, match="previous BLE connection"):
        await ctrl.move_back_up()
    old_client.write_gatt_char.assert_awaited_once()
    new_client.write_gatt_char.assert_not_awaited()


async def test_reconnected_light_entity_can_turn_off_before_the_capability_reply():
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.capability_controller = ctrl
    light = AdjustableBedLight(c, LIGHT_DESCRIPTION)

    reconnected, new = make("caspermax")
    await reconnected.start_notify()
    c.capability_controller = reconnected

    async def execute(fn, **kwargs):
        await fn(reconnected)

    async def reply():
        await asyncio.sleep(0)
        reconnected._consume(Event("light_available", {}))

    c.async_execute_controller_command = AsyncMock(side_effect=execute)
    task = asyncio.create_task(reply())
    await light.async_turn_off()
    await task
    assert frames(new)[-1] == "6e010075e4"


async def test_light_level_dims_the_colour():
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    assert ctrl.supports_light_level_control and ctrl.light_level_max == 100
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color((200, 100, 0))
    await ctrl.set_light_level(50)
    await ctrl.set_light_level(0)
    assert frames(c) == [
        codec.rgb(200, 100, 0).hex(),
        codec.rgb(100, 50, 0).hex(),
        "6e010075e4",
    ]


async def test_colour_change_sends_one_spaced_light_frame(fast_sleep):
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    assert not ctrl.supports_explicit_light_on_control
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color((0, 0, 255))
    await ctrl.set_light_level(100)  # the level the colour frame already carried
    await ctrl.set_light_level(40)
    assert frames(c) == [codec.rgb(0, 0, 255).hex(), codec.rgb(0, 0, 102).hex()]
    assert any(0 < d <= 0.4 for d in fast_sleep)


@pytest.mark.parametrize("rgb", [(255, 110, 84), (245, 0, 0), (0, 200, 43), (110, 110, 110)])
def test_light_colour_frame_never_carries_the_frame_marker(rgb):
    from custom_components.adjustable_bed.beds.casper_base.controller import light_colour_frame
    from custom_components.adjustable_bed.codec import richmat as codec

    packet = light_colour_frame(*rgb)
    assert packet[0] == packet[5] == 0x6E
    assert 0x6E not in packet[1:5] + packet[6:10]
    assert codec.is_valid(packet[:5]) and codec.is_valid(packet[5:])
    sent = (packet[3], packet[7], packet[8])
    assert all(abs(a - b) <= 2 for a, b in zip(sent, rgb, strict=True))


async def test_colour_and_level_travel_in_one_frame():
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color_with_level((255, 0, 0), 10)
    await ctrl.set_light_level(10)
    assert frames(c) == [codec.rgb(26, 0, 0).hex()]


async def test_repeated_light_off_is_not_sent_again(monkeypatch):
    from custom_components.adjustable_bed.beds.casper_base import controller as mod

    monkeypatch.setattr(mod, "PRESET_SETTLE_S", 0.0)
    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.lights_off()
    await ctrl.preset_memory(1)
    await ctrl.lights_off()  # still differs from the last light frame? no: recall is not a light frame
    await ctrl.lights_off()
    assert frames(c).count("6e010075e4") == 1
    await ctrl.set_light_color((255, 0, 0))
    await ctrl.lights_off()
    assert frames(c).count("6e010075e4") == 2


async def test_light_level_is_published_and_restores_after_off():
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.state_keys import LIGHT_LEVEL

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    # The light entity sends its colour with every brightness change.
    assert ctrl.light_color_carries_level
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color_with_level((255, 0, 0), 40)
    assert c.controller_state[LIGHT_LEVEL] == 40
    await ctrl.set_light_level(0)
    # The same level again turns the light back on.
    await ctrl.set_light_level(40)
    assert frames(c) == [codec.rgb(102, 0, 0).hex(), "6e010075e4", codec.rgb(102, 0, 0).hex()]


async def test_light_off_after_the_light_rgb_action_is_sent():
    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.lights_off()
    await ctrl.async_execute_casper_base_request(Request("light_rgb", rgb=(255, 0, 0)))
    await ctrl.lights_off()
    assert frames(c).count("6e010075e4") == 2


async def test_light_off_held_back_by_stop_is_sent_on_retry():
    from custom_components.adjustable_bed.command_scheduler import (
        _CURRENT_COMMAND_CONTEXT,
        CommandContext,
        CommandKind,
    )

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    context = CommandContext(
        object(), c.cancel_command, 0, "light", CommandKind.COMMAND, None, frozenset({"light"})
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        c.cancel_command.set()
        await ctrl.lights_off()
        c.cancel_command.clear()
        await ctrl.lights_off()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(c) == ["6e010075e4"]


async def test_light_errors_are_translated(monkeypatch):
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    ctrl, _ = make("caspermax")
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.casper_base.controller.LIGHT_PAGE_WAIT_S", 0
    )
    with pytest.raises(HomeAssistantError) as err:
        await ctrl.lights_off()
    assert err.value.translation_key == "casper_base_light_unavailable"
    with pytest.raises(ServiceValidationError) as err:
        await ctrl.set_light_timer("16 min")
    assert err.value.translation_key == "casper_base_light_timer"


def test_subclasses_keep_their_own_light():
    from custom_components.adjustable_bed.beds.hush_base.controller import HushBaseController

    _, c = make("caspermax")
    hush = HushBaseController(c, product="hushl400")
    hush._consume(Event("light_available", {}))
    # Hush drives its strip through its own records, not the ordinary light page.
    assert not hush.supports_light_color_control and not hush.supports_light_timer


async def test_light_power_follows_the_level_number_and_bed_light_button():
    from custom_components.adjustable_bed.state_keys import (
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_level(40)  # the colour frame also lights it
    assert c.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert c.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 255, 255)
    await ctrl.lights_off()
    assert c.controller_state[UNDER_BED_LIGHTS_ON] is False
    # The bed light button turns it back on outside the light history.
    await ctrl.async_perform_casper_base_action("BedLight")
    await ctrl.lights_off()
    assert frames(c).count("6e010075e4") == 2


async def test_light_actions_keep_colour_power_and_spacing(fast_sleep):
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.async_execute_casper_base_request(Request("light_rgb", rgb=(255, 0, 0)))
    await ctrl.set_light_level(40)  # dims the action's red, not white
    assert frames(c)[-1] == codec.rgb(102, 0, 0).hex()
    fast_sleep.clear()
    await ctrl.set_light_timer("5 min")  # spaced from the colour frame
    assert any(0 < d <= 0.4 for d in fast_sleep)
    await ctrl.lights_off()
    await ctrl.async_perform_casper_base_action("BedLight")
    assert c.controller_state[UNDER_BED_LIGHTS_ON] is True


async def test_a_new_connection_dims_the_last_colour():
    from custom_components.adjustable_bed.codec import richmat as codec

    old, _ = make("caspermax")
    old._consume(Event("light_available", {}))
    await old.set_light_color_with_level((255, 0, 0), 60)
    saved = old.persisted_app_state
    ctrl, c = make("caspermax")
    ctrl.restore_persisted_app_state(saved)
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_level(40)
    assert frames(c) == [codec.rgb(102, 0, 0).hex()]
    with pytest.raises(ValueError):
        ctrl.restore_persisted_app_state({"light_rgb": [1, 2], "light_level": 40})


async def test_empty_saved_light_state_keeps_the_defaults():
    ctrl, _ = make("caspermax")
    ctrl.restore_persisted_app_state({})
    assert ctrl._light_rgb == (255, 255, 255) and ctrl._light_level == 100


async def test_light_seconds_action_updates_the_timer_select():
    from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_timer("5 min")
    await ctrl.async_execute_casper_base_request(Request("light_seconds", value=0))
    assert c.controller_state[LIGHT_TIMER_OPTION] == "Always On"


async def test_same_level_is_resent_after_the_light_timer_could_have_ended(monkeypatch):
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_level(40)
    ctrl._light_frame_at -= 60  # a minute later the bed's timer may have switched it off
    ctrl._light_state_at -= 60
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_level(40)
    assert frames(c) == [codec.rgb(102, 102, 102).hex()]


async def test_light_frames_wait_for_a_recall_to_finish(held_light_controller):
    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.client.write_gatt_char.reset_mock()
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_color((255, 0, 0))
    await ctrl.lights_off()
    assert frames(c) == ["6e010059c8"]  # only the recall: lights are held
    assert len(tasks) == 1
    await ctrl.stop_all()
    await tasks[0]  # STOP wakes the watcher to send the latest light state.
    assert frames(c)[-2:] == ["6e01006edd", "6e010075e4"]


async def test_a_recall_right_after_a_light_frame_waits_for_the_gap(fast_sleep):
    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_color((255, 255, 255))
    fast_sleep.clear()
    await ctrl.async_perform_casper_base_action("LoungePosition")
    assert any(0.3 < d <= 0.4 for d in fast_sleep)
    assert frames(c)[-1] == "6e010059c8"


async def test_timed_move_prepares_the_light_gap_before_movement(fast_sleep):
    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_color((255, 255, 255))
    fast_sleep.clear()
    c.client.write_gatt_char.reset_mock()
    await ctrl.prepare_for_movement()
    assert any(0.3 < delay <= 0.4 for delay in fast_sleep)
    assert frames(c) == []


@pytest.fixture
def held_light_controller():
    ctrl, c = make("caspermax")
    tasks = []

    def create(coro, name):
        tasks.append(coro)
        return MagicMock(done=MagicMock(return_value=False))

    async def execute(fn, **kwargs):
        await fn(ctrl)

    c.hass.async_create_background_task.side_effect = create
    c.async_execute_controller_command = AsyncMock(side_effect=execute)
    yield ctrl, c, tasks
    for coro in tasks:
        coro.close()


async def test_held_light_change_is_not_shown_until_it_is_sent(held_light_controller):
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.command_scheduler import (
        _CURRENT_COMMAND_CONTEXT,
        CommandContext,
        CommandKind,
    )
    from custom_components.adjustable_bed.profiles.casper import light_duration
    from custom_components.adjustable_bed.state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION

    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    c.client.write_gatt_char.reset_mock()
    context = CommandContext(
        object(), c.cancel_command, 0, "light", CommandKind.COMMAND, None, frozenset({"light"})
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        await ctrl.set_light_color_with_level((255, 0, 0), 40)
        await ctrl.set_light_timer("5 min")
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    # Both are held: marked skipped, nothing shown, nothing sent.
    assert context.frames_skipped == 2 and frames(c) == []
    assert LIGHT_LEVEL not in c.controller_state and LIGHT_TIMER_OPTION not in c.controller_state
    # The recall ends on its own; the flush keeps the link up and sends both.
    ctrl._preset_until = 0.0
    await tasks[0]
    c.hold_command_connection.assert_called_once()
    timer = codec.light_timer(*light_duration(300)).hex()
    assert frames(c) == [codec.rgb(102, 0, 0).hex(), timer]
    assert c.controller_state[LIGHT_LEVEL] == 40
    assert c.controller_state[LIGHT_TIMER_OPTION] == "5 min"


async def test_a_newer_light_change_replaces_a_held_one(held_light_controller):
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_color((255, 0, 0))  # held
    await ctrl.async_perform_casper_base_action("HeadUp")  # a move ends the hold
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_color((0, 0, 255))
    await tasks[0]  # wakes on the ended hold; nothing older is left to send
    assert frames(c) == [codec.rgb(0, 0, 255).hex()]


async def test_brightness_only_entity_request_keeps_a_held_colour(held_light_controller):
    from homeassistant.components.light import ATTR_BRIGHTNESS, ATTR_RGB_COLOR

    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.command_scheduler import _CURRENT_COMMAND_CONTEXT
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    c.capability_controller = ctrl
    light = AdjustableBedLight(c, LIGHT_DESCRIPTION)
    await ctrl.async_perform_casper_base_action("LoungePosition")

    token = _CURRENT_COMMAND_CONTEXT.set(_light_context(c))
    try:
        await light.async_turn_on(**{ATTR_RGB_COLOR: (255, 0, 0)})
        await light.async_turn_on(**{ATTR_BRIGHTNESS: 102})
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert ctrl.persisted_app_state == {"light_rgb": [255, 255, 255], "light_level": 100}

    c.client.write_gatt_char.reset_mock()
    ctrl._end_preset_hold()
    await tasks[0]
    assert frames(c) == [codec.rgb(102, 0, 0).hex()]
    assert ctrl.persisted_app_state == {"light_rgb": [255, 0, 0], "light_level": 40}


async def test_light_action_during_a_recall_is_held(held_light_controller):
    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    c.client.write_gatt_char.reset_mock()
    await ctrl.async_execute_casper_base_request(Request("light_off"))
    await ctrl.async_execute_casper_base_request(Request("light_seconds", value=60))
    assert frames(c) == []


async def test_a_recall_keeps_the_link_up_until_it_ends(held_light_controller):
    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    # The watch starts with the recall, before any light change arrives.
    assert len(tasks) == 1
    watch = asyncio.ensure_future(tasks[0])
    await asyncio.sleep(0)
    c.hold_command_connection.assert_called_once()
    assert not watch.done()
    await ctrl.stop_all()
    await watch


async def test_held_light_is_rewatched_when_a_newer_recall_holds_it_again(held_light_controller):
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.state_keys import (
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    ctrl, c, tasks = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_color((255, 0, 0))  # held
    calls = 0

    async def execute(fn, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            ctrl._start_preset_hold()  # another recall got in first
        await fn(ctrl)

    c.async_execute_controller_command.side_effect = execute
    ctrl._end_preset_hold()
    c.client.write_gatt_char.reset_mock()
    watch = asyncio.ensure_future(tasks[0])
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert frames(c) == [] and not watch.done()  # held again, still watched
    ctrl._end_preset_hold()
    await watch
    assert frames(c) == [codec.rgb(255, 0, 0).hex()]
    assert c.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert c.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 0, 0)


@pytest.mark.parametrize("action", ["BedLight", "LightBoard"])
async def test_light_button_waits_for_a_recall(held_light_controller, action):
    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    c.client.write_gatt_char.reset_mock()
    await ctrl.async_perform_casper_base_action(action)
    assert frames(c) == []


async def test_held_bed_light_buttons_preserve_each_side(held_light_controller):
    _, c, _ = held_light_controller
    ctrl = CasperBaseController(c, product="hushl300sh")
    await ctrl.start_notify()
    with ctrl.side_scope("both"):
        await ctrl.async_perform_casper_base_action("LoungePosition")
        await ctrl.async_perform_casper_base_action("BedLight")
    with ctrl.side_scope("right"):
        await ctrl.async_perform_casper_base_action("BedLight")
    c.client.write_gatt_char.reset_mock()
    await ctrl.stop_all()
    await ctrl._send_pending_light(ctrl)
    assert frames(c)[-2:] == ["6e01003cab", "6e01013cac"]


def _light_context(c):
    from custom_components.adjustable_bed.command_scheduler import CommandContext, CommandKind

    return CommandContext(
        object(), c.cancel_command, 0, "light", CommandKind.COMMAND, None, frozenset({"light"})
    )


async def test_a_cancelled_send_keeps_the_held_light(held_light_controller):
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.command_scheduler import _CURRENT_COMMAND_CONTEXT

    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_color((255, 0, 0))  # held
    ctrl._end_preset_hold()
    c.client.write_gatt_char.reset_mock()
    token = _CURRENT_COMMAND_CONTEXT.set(_light_context(c))
    try:
        c.cancel_command.set()  # a newer command cancels the send
        await ctrl._send_pending_light(ctrl)
        assert frames(c) == [] and ctrl._pending_light
        c.cancel_command.clear()
        await ctrl._send_pending_light(ctrl)
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(c) == [codec.rgb(255, 0, 0).hex()] and not ctrl._pending_light


async def test_a_repeated_held_off_is_still_marked_not_sent(held_light_controller):
    from custom_components.adjustable_bed.command_scheduler import _CURRENT_COMMAND_CONTEXT

    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_color((255, 0, 0))
    await ctrl.async_perform_casper_base_action("LoungePosition")
    context = _light_context(c)
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        await ctrl.lights_off()
        await ctrl.lights_off()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert context.frames_skipped == 2


async def test_an_off_replaces_a_held_colour_even_right_after_an_off(held_light_controller):
    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.lights_off()  # delivered
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_color((255, 0, 0))  # held
    await ctrl.lights_off()  # must replace the held colour, not be dropped
    assert ctrl._pending_light["state"].packet == bytes.fromhex("6e010075e4")


async def test_a_level_replaces_a_held_off(held_light_controller):
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c, _ = held_light_controller
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_level(40)  # delivered
    await ctrl.async_perform_casper_base_action("LoungePosition")
    await ctrl.set_light_level(0)  # held off
    await ctrl.set_light_level(40)  # must replace it, not be skipped
    assert ctrl._pending_light["state"].packet == codec.rgb(102, 102, 102)


async def test_a_timer_frame_does_not_make_an_old_colour_look_recent():
    from custom_components.adjustable_bed.codec import richmat as codec

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_level(40)
    ctrl._light_frame_at -= 60  # the bed's timer has since switched it off
    ctrl._light_state_at -= 60
    await ctrl.set_light_timer("Always On")  # a fresh frame, but not a colour
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_level(40)  # must switch it back on
    assert frames(c) == [codec.rgb(102, 102, 102).hex()]


async def test_a_cancelled_colour_is_not_revived_by_a_level_change():
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.command_scheduler import _CURRENT_COMMAND_CONTEXT

    ctrl, c = make("caspermax")
    await ctrl.start_notify()
    ctrl._consume(Event("light_available", {}))
    await ctrl.set_light_color((255, 0, 0))  # delivered
    token = _CURRENT_COMMAND_CONTEXT.set(_light_context(c))
    try:
        c.cancel_command.set()  # a STOP cancels the blue request
        await ctrl.set_light_color((0, 0, 255))
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
        c.cancel_command.clear()
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_light_level(40)
    assert frames(c) == [codec.rgb(102, 0, 0).hex()]
