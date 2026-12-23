"""SLEEPONE AI and SE SLEEP on a simulated device: what differs from ZLEEP AI."""

from __future__ import annotations

import asyncio
import json
from functools import partial
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits, reads_positions
from custom_components.adjustable_bed.codec import zleep as wire
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.profiles import zleep as app
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from scripts.wire_beds.zleep import Sleepone
from tests.sleepone_vectors import (
    CHALLENGES,
    FRAMES,
    MAIN,
    PRESETS,
    SE_SLEEP_FRAMES,
    SE_SLEEP_PRESETS,
    SECONDARY,
    WRITES,
)
from tests.test_zleep import MODELS, Bench, advertise, bench  # noqa: F401
from tests.test_zleep_vectors import encode


@pytest.fixture
def start(bench):  # noqa: F811
    """Set up a SLEEPONE AI product through its setup question and connect it."""
    return partial(bench, app_type="sleepone", receiver=Sleepone)


def firmware(version: str):
    def change(device: Sleepone) -> None:
        device.state[1, 4] = version

    return change


# --- The codec -----------------------------------------------------------------


def test_the_zleep_codec_reproduces_every_frozen_message() -> None:
    frozen = [frame for rows in (FRAMES, SE_SLEEP_FRAMES) for _, frame in rows.values()]
    for frame in (*frozen, *(frame for rows in WRITES.values() for frame in rows.values())):
        assert encode(json.loads(frame)) == frame.encode() + b"\r\n"


@pytest.mark.parametrize(("address", "challenge", "answer"), CHALLENGES)
def test_the_answer_to_a_challenge(address: str, challenge: str, answer: str) -> None:
    assert wire.answer(bytes.fromhex(address), bytes.fromhex(challenge)).hex() == answer


def test_a_secondary_modules_number_is_not_trusted() -> None:
    main, second = (wire.advertised({wire.ADVERTISEMENT: bytes.fromhex(r)}) for r in (MAIN, SECONDARY))
    assert main is not None and second is not None and (main.main, second.main) == (True, False)
    assert app.trusted_product(app.SLEEPONE, main) is app.PROFILES["k1"]
    assert app.trusted_product(app.SLEEPONE, second) is None
    assert app.trusted_product(app.ZLEEP, second) is app.PROFILES["k1"]


def test_one_notification_is_one_message() -> None:
    mended = wire.whole_message(b'{"method":"get_status_reply","params":[{"siid":10,"piid":1,"value":45},]}\r\n')
    assert mended is not None
    assert wire.reports(mended[1]) == [(wire.Property(10, 1), 45)]
    for other in (b'{"method":"get_sta', b"[1]", b"\x81\x01"):
        assert wire.whole_message(other) is None


@pytest.mark.parametrize(("text", "revision"), (
    ("V1.0R14", 14), ("v2 r 7 99", 7), ("1.0.14", 14), ("", None), ("synthetic", None),
))
def test_firmware_revision(text: str, revision: int | None) -> None:
    assert wire.firmware_revision(text) == revision


# --- Discovery and setup --------------------------------------------------------


@pytest.mark.parametrize("main", (True, False))
def test_a_new_device_is_offered_both_apps(main: bool) -> None:
    info = advertise("k1", main=main)
    assert const.BED_TYPE_SLEEPONE in detect_new_bed(info).ambiguous_types
    # The app finds no device that also sends manufacturer data.
    info.manufacturer_data = {wire.COMPANY: bytes(9)}
    result = detect_new_bed(info)
    assert result.bed_type == "zleep" and const.BED_TYPE_SLEEPONE not in result.ambiguous_types
    # A bed already set up keeps its review.
    assert detect_bed_type_detailed(info).bed_type == const.BED_TYPE_LUNA


@pytest.mark.parametrize("model", MODELS)
async def test_every_product_sets_up_connects_and_runs(start, model) -> None:
    made = await start(model)
    kind = {"k": DeviceKind.BED, "a": DeviceKind.MATTRESS, "p": DeviceKind.PILLOW}[model[0]]
    assert bed_traits("sleepone", model).kind is kind
    assert reads_positions(made.entry.data) is (model == "k1")
    assert bool(made.keys("cover")) is (model == "k1")
    profile = SETUP_PROFILES["sleepone"]
    assert profile.title is not None
    assert profile.title(made.entry.data) == f"SLEEPONE {app.CHOICES[model]}"
    # The device gets no hello, and no message before it is read or told the time.
    frames = [bytes(call.args[1]) for call in made.client.write_gatt_char.call_args_list]
    assert frames and all(frame[:1] == b"{" for frame in frames)
    assert (await made.act("sync_clock"))[0][1] == 4


async def test_a_secondary_module_is_named_by_the_user(start) -> None:
    # Its advertised number says bed, and is ignored.
    made = await start("p1", main=False, program="10220005")
    assert made.controller.profile.key == "p1"
    made.controller._live().values.clear()
    made.writes.clear()
    made.controller._queue(made.controller._live(), made.controller.profile.startup)
    await made.controller.async_refresh_diagnostics()
    reads = [item for item in made.writes if item["method"] == "get_status"]
    assert len(reads) == len(made.controller.profile.startup)
    assert all(len(item["params"]) == 1 for item in reads)


@pytest.mark.parametrize("main", (True, False))
async def test_a_silent_page_is_given_up_on_a_secondary_module_only(
    start, monkeypatch, main
) -> None:
    made = await start("k1", main=main)
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    made.device._status = lambda *_: None
    made.controller._queue(made.controller._live(), made.controller.profile.startup)
    pages = len(made.controller._pending)
    made.writes.clear()
    await made.controller.async_refresh_diagnostics()
    reads = [item for item in made.writes if item["method"] == "get_status"]
    assert len(reads) == (pages if main else 1)
    assert not made.controller._pending


async def test_an_unknown_product_number_gets_the_users_model(start) -> None:
    made = await start("a6", program="12345678")
    assert made.controller.profile.key == "a6"


async def test_a_known_other_product_is_refused(start, monkeypatch) -> None:
    made = await start("k1")
    await made.drop()
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_last_service_info",
        lambda *_a, **_k: advertise("p1"),
    )
    with pytest.raises(HomeAssistantError):
        await made.act("hold_control", control="back_up", duration=0.1)
    assert made.writes == [] and made.coordinator.controller is None


# --- The link --------------------------------------------------------------------


async def test_a_challenge_is_answered_and_a_refusal_ends_the_link(start) -> None:
    made = await start("k1")
    device_write = made.device.respond
    answers: list[str] = []

    def respond(action: str, uuid: str, data: bytes, now: int, notify: Any) -> bytes:
        if action == "write" and data[:1] == b"\x82":
            answers.append(data.hex())
            return b""
        return device_write(action, uuid, data, now, notify)

    made.device.respond = respond
    made.receive(None, bytearray.fromhex("8301"))
    made.receive(None, bytearray.fromhex("81010203040506"))
    async with asyncio.timeout(5):
        while not answers:
            await asyncio.sleep(0)
    assert answers == ["82a6b7c2d3e4f5"] and made.coordinator.is_connected
    made.receive(None, bytearray.fromhex("8300"))
    async with asyncio.timeout(5):
        while not made.client.disconnect.await_count:
            await asyncio.sleep(0)


async def test_a_cut_off_message_does_not_hide_a_refusal(start) -> None:
    made = await start("k1")
    made.receive(None, bytearray(b'{"method":"get_sta'))
    made.receive(None, bytearray.fromhex("8300"))
    async with asyncio.timeout(5):
        while not made.client.disconnect.await_count:
            await asyncio.sleep(0)


async def test_a_cut_off_message_does_not_swallow_the_next(start) -> None:
    made = await start("k1")
    made.receive(None, bytearray(b'{"method":"get_sta'))
    made.report((10, 1, 77))
    assert made.coordinator.position_data["back"] == 77.0
    # A message in two pieces still arrives.
    whole = b'{"method":"event","params":[{"siid":10,"piid":2,"value":12}]}\r\n'
    made.receive(None, bytearray(whole[:20]))
    made.receive(None, bytearray(whole[20:]))
    assert made.coordinator.position_data["legs"] == 12.0


async def test_the_time_goes_out_twice_in_two_passes(start) -> None:
    made = await start("k1")
    assert made.controller._clock_tries == 1 and made.controller.diagnostic_poll_interval == 10
    made.writes.clear()
    for _ in range(2):
        await made.controller.async_refresh_diagnostics()
    assert [item[:2] for item in made.sent()] == [(8, 4), (8, 3)] * 2
    # Nobody reads it back, so a silent device still takes it.
    made.device._status = lambda *_: None
    assert [item[:2] for item in await made.act("sync_clock")] == [(8, 4), (8, 3)] * 2


async def test_a_long_page_does_not_delay_the_second_pass(start) -> None:
    made = await start("k1", main=False)
    controller = made.controller
    controller._queue(controller._live(), controller.profile.startup)
    # The first pass was ten seconds ago, but the page still has reads left.
    controller._clock_tries = controller.app.clock_tries
    controller._clock_due = 0.0
    answered = 0
    status = made.device._status

    def count(*args: Any) -> None:
        nonlocal answered
        answered += 1
        if answered == 3:
            controller._clock_tries = 1
        status(*args)

    made.device._status = count
    made.writes.clear()
    await controller.async_refresh_diagnostics()
    kinds = [item["method"] for item in made.writes]
    assert kinds[:8] == ["get_status"] * 3 + ["control"] * 4 + ["get_status"]


async def test_a_main_modules_capabilities_survive_one_silent_read(start, monkeypatch) -> None:
    made = await start("a12")
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    status = made.device._status
    replies = [lambda *_: None, status]
    made.device._status = lambda *args: replies.pop(0)(*args)
    link = made.controller._live()
    before = link.seen.get(wire.Property(9, 7), 0)
    made.writes.clear()
    assert not await made.controller._ask(link, made.controller._gates)
    assert len(made.writes) == 2 and link.seen[wire.Property(9, 7)] == before + 1


async def test_only_old_levels_and_a_missing_monitor_are_read_again(start) -> None:
    made = await start("a8")
    controller = made.controller
    link = controller._live()
    await controller.async_refresh_diagnostics()

    async def read_again() -> list[tuple[str, str]]:
        made.writes.clear()
        await controller.async_refresh_diagnostics()
        return [(p["siid"], p["piid"]) for item in made.writes for p in item["params"]]

    for level in controller.profile.levels:
        link.heard[level] = asyncio.get_running_loop().time()
    assert await read_again() == []
    link.heard[wire.Property(5, 7)] -= 61
    made.device.state[4, 8] = 0
    made.report((4, 8, 0))
    assert await read_again() == [("5", "7"), ("4", "8")]
    # The level is fresh now; the monitor is asked until it works.
    made.device.state[4, 8] = 1
    assert await read_again() == [("4", "8")]
    assert await read_again() == []


async def test_live_readings_count_only_while_the_monitor_reports_one(start) -> None:
    made = await start("a12")
    # The app never asks for the rates; the mattress reports them.
    made.report((3, 4, 58), (3, 7, 15))
    await made.hass.async_block_till_done()
    assert float(made.state("sensor", "zleep_left_heart_rate")) == 58
    assert float(made.state("sensor", "zleep_left_time_in_bed")) == 5400
    made.report((3, 8, 0))
    await made.hass.async_block_till_done()
    assert made.state("sensor", "zleep_left_heart_rate") == "unknown"
    # The apps take an empty monitor value for a working one.
    made.report((3, 8, ""))
    await made.hass.async_block_till_done()
    assert float(made.state("sensor", "zleep_left_heart_rate")) == 58


# --- The motor bed -----------------------------------------------------------------


async def test_a_short_press_stops_without_waiting(start, monkeypatch) -> None:
    made = await start("k1")
    monkeypatch.setattr(app, "WRITE_GAP_S", 30)
    async with asyncio.timeout(5):
        assert await made.act("hold_control", control="back_up", duration=0.1) == [
            (11, 1, 1), (11, 1, 0),
        ]


@pytest.mark.parametrize("end", ("stop", "disconnect", "link_loss"))
async def test_a_running_motor_always_gets_its_stop(start, end) -> None:
    made = await start("k1")
    made.writes.clear()
    hold = asyncio.create_task(made.coordinator.async_execute_controller_command(
        lambda c: c.hold_control("legs_up", 20 if end == "link_loss" else 9000)
    ))
    while not made.sent():
        await asyncio.sleep(0)
    if end == "stop":
        await made.coordinator.async_stop_command()
    elif end == "disconnect":
        await made.coordinator.async_disconnect(serialize_with_commands=True)
    else:
        await made.drop()
    await asyncio.gather(hold, return_exceptions=True)
    if end != "link_loss":
        assert made.sent()[:2] == [(11, 3, 1), (11, 3, 0)]
        return
    assert made.sent() == [(11, 3, 1)]
    made.writes.clear()
    assert await made.coordinator.async_connect()
    assert made.sent()[0] == (11, 3, 0)


async def test_closing_the_link_sends_an_owed_stop_first(start) -> None:
    """A pair closes its links without cancelling the hold itself."""
    made = await start("k1")
    made.controller._owed.add("legs")
    made.writes.clear()

    async def unsubscribe(*_args: Any) -> None:
        # The stop does not wait for a slow unsubscribe.
        assert made.sent() == [(11, 3, 0)]

    made.client.stop_notify.side_effect = unsubscribe
    await made.controller.stop_notify()
    made.client.stop_notify.assert_awaited_once()
    assert not made.controller.owes_stop


@pytest.mark.parametrize(("version", "values"), PRESETS)
async def test_presets_follow_the_firmware(start, version, values) -> None:
    made = await start("k1", change=firmware(version))
    # Both apps send their presets to the same bed, so it has them all.
    assert set(made.controller.presets.values()) == {*values, *SE_SLEEP_PRESETS}
    assert set(made.controller.alarm_capability.wake_actions) == set(made.controller.presets)
    buttons = {"get_up": 5, "gaming": 6, "sleep_aid": 10, "yoga": 11, "sleep": 17, "leisure": 18}
    shown = {name for name in buttons if any(k.endswith(f"_zleep_preset_{name}") for k in made.keys("button"))}
    assert shown == {name for name, value in buttons.items() if value in (*values, 17)}
    with patch.object(type(made.controller), "follow_autonomous_move", new=AsyncMock()):
        for name in shown:
            assert await made.do("button", "press", f"zleep_preset_{name}") == [(2, 2, buttons[name])]
            assert made.state("sensor", "zleep_preset") == name


async def test_a_later_firmware_report_adds_its_presets(start) -> None:
    made = await start("k1", change=firmware(""), mode=const.CONNECTION_MODE_ALWAYS)
    made.report((1, 4, "V1.0R15"))
    await made.hass.async_block_till_done()
    assert await made.do("button", "press", "zleep_preset_gaming") == [(2, 2, 6)]


async def test_the_night_light_is_a_light(start) -> None:
    made = await start("k1")
    assert made.state("light", "under_bed_lights") == "off"
    assert not any(key.endswith("_zleep_night_light") for key in made.keys("binary_sensor"))
    assert await made.do("light", "turn_on", "under_bed_lights") == [(3, 1, True)]
    assert await made.do("light", "turn_off", "under_bed_lights") == [(3, 1, False)]
    made.report((3, 1, 1))
    await made.hass.async_block_till_done()
    assert made.state("light", "under_bed_lights") == "on"
    assert await made.do("number", "set_value", "zleep_night_light_minutes", value=30) == [(3, 2, 30)]


@pytest.mark.parametrize("slot", (1, 2))
async def test_saving_a_memory_position_needs_a_confirmation(start, slot) -> None:
    made = await start("k1")
    for unconfirmed in (
        lambda: made.do("button", "press", f"program_memory_{slot}"),
        lambda: made.act("save_preset", preset=slot),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await unconfirmed()
        assert error.value.translation_key == "button_confirmation_required"
        assert made.sent() == []
    assert await made.confirm(f"program_memory_{slot}") == [(8, slot, 1)]
    assert await made.act("save_preset", preset=slot, confirmed=True) == [(8, slot, 1)]


async def test_alarms(start, freezer) -> None:
    # A Tuesday, 06:00 in the test's time zone, so the alarms ring today.
    freezer.move_to("2026-01-06T14:00:00+00:00")
    alarm = {"enabled": True, "time": "07:30:00", "slot": 5}
    made = await start("k1", change=firmware("V1.0R13"))
    assert await made.act("set_alarm", **alarm, wake_action="sleep_aid") == [(12, 5, "0204071e0a")]
    # Revision 13 has no gaming position, so its alarms have none either.
    with pytest.raises(ServiceValidationError):
        await made.act("set_alarm", **alarm, wake_action="gaming")


@pytest.mark.parametrize(("model", "siid"), (("a6", 9), ("p1", 7)))
async def test_the_service_page_settings_start_disabled(start, model, siid) -> None:
    made = await start(model)
    registry = er.async_get(made.hass)
    entity = made.entity("number", "zleep_adjustment_threshold")
    row = registry.async_get(entity)
    assert row is not None and row.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    made.writes.clear()
    for name in ("delay", "threshold", "second_threshold"):
        await made.coordinator.async_execute_controller_command(lambda c, n=name: c.set_tuning(n, 40))
    assert made.sent() == [(siid, 5, 40), (siid, 6, 40), (siid, 7, 40)]


async def test_a_pillow_alarm_keeps_the_action_it_holds(start, freezer) -> None:
    """SE SLEEP numbers the same relaxation 0, SLEEPONE AI 2."""
    freezer.move_to("2026-01-06T14:00:00+00:00")

    def set_by_se_sleep(device: Sleepone) -> None:
        device.state[6, 1] = "02be071e00"

    made = await start("p1", change=set_by_se_sleep)
    alarm = {"enabled": True, "time": "07:30:00"}
    # Also when nothing has read the slot yet on this link.
    made.controller._live().values.clear()
    assert await made.act("set_alarm", **alarm, slot=1) == [(6, 1, "0204071e00")]
    assert await made.act("set_alarm", **alarm, slot=2) == [(6, 2, "0204071e02")]


async def test_a_pillow_wakes_with_relaxation_and_needs_no_monitor(start, freezer) -> None:
    freezer.move_to("2026-01-06T14:00:00+00:00")
    made = await start("p2")
    alarm = {"enabled": True, "time": "07:30:00", "slot": 1}
    assert await made.act("set_alarm", **alarm) == [(6, 1, "0204071e02")]
    made.report((3, 8, 0))
    await made.hass.async_block_till_done()
    snore = "zleep_snore_intervention"
    assert await made.do("switch", "turn_on", snore) == [(5, 2, True)]


async def test_the_answered_address_stays_out_of_captures(start, caplog) -> None:
    caplog.set_level("DEBUG")
    made = await start("a12")
    seen: list[bytes] = []
    made.controller.set_raw_notify_callback(lambda _uuid, data: seen.append(data))
    answered = asyncio.Event()
    respond = made.device.respond
    made.device.respond = lambda *args: (
        (answered.set(), b"")[1] if args[2][:1] == b"\x82" else respond(*args)
    )
    made.report((3, 4, 87), (3, 7, 13))
    made.receive(None, bytearray.fromhex("81010203040506"))
    async with asyncio.timeout(5):
        await answered.wait()
    # Neither the health readings nor the challenge are forwarded.
    assert seen == []
    trace = json.dumps(list(made.coordinator.command_trace), default=str)
    for text in (trace, caplog.text, json.dumps(made.controller.protocol_diagnostics)):
        assert "a1b2c3d4e5f6" not in text.lower() and "a6b7c2d3e4f5" not in text.lower()
