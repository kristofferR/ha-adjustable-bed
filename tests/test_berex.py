"""BEREX through Home Assistant: every control on every model, its limits and privacy."""

import asyncio
import logging

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.beds.king_care import state
from custom_components.adjustable_bed.profiles import berex as app
from custom_components.adjustable_bed.profiles import king_care
from custom_components.adjustable_bed.redaction import redact_data
from tests.berex_support import LABELS, attach

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")

PARTS = (("head", "SH", "WC"), ("back", "SW", "WA"), ("legs", "SL", "WB"))


async def _until(home, frame):
    async with asyncio.timeout(5):
        while frame not in home.writes:
            await asyncio.sleep(0.001)


def _moves(writes):
    """The frames that change something: no queries, clocks or stops."""
    return [
        w
        for w in writes
        if w[1:3] in (b"SH", b"SW", b"SL", b"SF")
        and w[4:5] in b"UDC"
        or w[1:3] in (b"WC", b"WA", b"WB")
        and w[4:5] == b"C"
        or w[1:3] == b"RX"
        and w[4:6] in (b"ST", b"SP", b"SC")
        or w[1:2] == b"C"
        and w != b"<CZ>"
        and w[4:5] != b"0"
    ]


@pytest.mark.parametrize("model", list(LABELS))
async def test_controls_on_every_model(hass, mock_bleak_client, monkeypatch, model):
    home = await attach(hass, mock_bleak_client, monkeypatch, model)
    traits = app.MODELS[model]
    single, comfort = traits.single, traits.comfort
    start = home.writes
    assert start[0].startswith(b"<ST") and start[1:] == ([] if single else [b"<OM>"])
    await home.poll()
    platforms = {platform for platform, _key in home.entries}
    assert ("cover" in platforms) is traits.posture
    assert (("select", "king_care_left_relief") in home.entries) is comfort
    assert (("switch", "king_care_left_relax") in home.entries) is comfort
    assert (("number", "king_care_left_hip_firmness") in home.entries) is comfort
    assert (("sensor", "king_care_left_waist_pressure") in home.entries) is comfort
    assert (("sensor", "king_care_alarm_count") in home.entries) is comfort
    both = comfort and not single
    assert (("switch", "king_care_left_relax_fast") in home.entries) is both
    assert (("switch", "king_care_combined") in home.entries) is both
    assert (("switch", "king_care_right_check") in home.entries) is both
    # A Standard mattress for two only reports the mode.
    assert (("binary_sensor", "king_care_combined") in home.entries) is (not single and not comfort)
    for key in ("dismiss_alarm", "delete_sleep_data"):
        assert ("button", "king_care_" + key) not in home.entries
    assert not any("waking" in key or "flat_" in key for _platform, key in home.entries)
    name = home.state("number", "king_care_left_firmness").name
    assert name.endswith("Firmness" if single else "Left firmness")
    values = home.coordinator.controller_state
    assert values[state.VERSION] == "1.0.2"

    async def control(letter, word):
        key = f"king_care_{word}"
        zones = ("", *king_care.ZONES) if comfort else ("",)
        for zone in zones:
            number = f"{key}_{king_care.ZONES[zone] + '_' if zone else ''}firmness"
            frame = f"<C{zone or 'T'}{letter}8>".encode()
            assert frame in await home.call("number", number, "set_value", value=8)
            assert float(home.state("number", number).state) == 8
            await home.poll()
            await home.poll()
            with pytest.raises(HomeAssistantError):
                await home.call("button", number + "_save", "press")
            assert not home.writes
            assert f"<U{zone or 'M'}{letter}8>".encode() in await home.confirm(number + "_save")
            assert values[state.SAVED[letter, zone]] == 8
            assert frame in await home.call("button", number + "_recall", "press")
            await home.poll()
            await home.poll()
        if not comfort:
            return
        assert f"<RX{letter}ST>".encode() in await home.call("switch", key + "_relax", "turn_on")
        assert home.state("switch", key + "_relax").state == "on"
        assert _moves(await home.call("switch", key + "_relax", "turn_on")) == []
        assert f"<RX{letter}ED>".encode() in await home.call("switch", key + "_relax", "turn_off")
        for minutes in king_care.RELAX_MINUTES:
            assert f"<RT{letter}{int(minutes):02}>".encode() in await home.call(
                "select", key + "_relax_time", "select_option", option=minutes
            )
            assert home.state("select", key + "_relax_time").state == minutes
        for option, code in (("once", "OT"), ("automatic", "EN"), ("off", "DS")):
            # One sleeper's mattress takes pressure relief on the combined side.
            side = "C" if single else letter
            assert f"<BP{side}{code}>".encode() in await home.call(
                "select", key + "_relief", "select_option", option=option
            )
            assert home.state("select", key + "_relief").state == option

    for letter, word in ({"L": "left"} if single else {"L": "left", "R": "right"}).items():
        await control(letter, word)
        if letter == "L" or both:
            key = f"king_care_{word}_check"
            assert f"<LG{letter}D>".encode() in await home.call("switch", key, "turn_off")
            assert home.state("switch", key).state == "off"
            assert f"<LG{letter}E>".encode() in await home.call("switch", key, "turn_on")
    with pytest.raises(HomeAssistantError):
        await home.call("button", "king_care_reset_cells", "press")
    assert not home.writes
    assert await home.confirm("king_care_reset_cells") == [b"<ING0>", b"<INST>", b"<ING0>"]
    assert home.state("binary_sensor", "king_care_resetting").state == "on"
    if not both:
        return
    assert b"<OMEN>" in await home.call("switch", "king_care_combined", "turn_on")
    assert home.state("number", "king_care_left_firmness").state == "unavailable"
    await home.poll()
    await control("C", "combined")
    # The app keeps both self-diagnosis switches in this mode.
    assert b"<LGRE>" in await home.call("switch", "king_care_right_check", "turn_on")
    assert b"<OMDS>" in await home.call("switch", "king_care_combined", "turn_off")
    assert home.state("number", "king_care_combined_firmness").state == "unavailable"


async def test_standard_mattress_follows_the_reported_mode(hass, mock_bleak_client, monkeypatch):
    home = await attach(
        hass, mock_bleak_client, monkeypatch, "berex_standard_double", combined=True
    )
    assert home.coordinator.controller_state[state.COMBINED] is True
    assert home.state("number", "king_care_left_firmness").state == "unavailable"
    assert b"<CTC4>" in await home.call(
        "number", "king_care_combined_firmness", "set_value", value=4
    )


@pytest.mark.parametrize("model", ["berex_deluxe_plus_single", "berex_deluxe_plus_double"])
async def test_lifts_care_and_flat(hass, mock_bleak_client, monkeypatch, model):
    home = await attach(hass, mock_bleak_client, monkeypatch, model)
    await home.poll()
    for letter, side in {"L": "left", "R": "right"}.items():
        if side == "right" and model.endswith("single"):
            continue
        for part, posture, care in PARTS:
            key = f"king_care_{side}_{part}"
            for service, action, level in (("open_cover", "U", "9"), ("close_cover", "D", "0")):
                writes = await home.call("cover", key, service)
                # One tap, then questions until the mattress says it has stopped.
                assert _moves(writes) == [f"<{posture}{letter}{action}>".encode()]
                assert f"<{posture}{letter}P>".encode() not in writes
                assert home.state("sensor", key + "_level").state == level
            for rounds in king_care.CARE_ROUNDS:
                assert not await home.call(
                    "select", f"king_care_{side}_care_rounds", "select_option", option=rounds
                )
                assert _moves(await home.call("switch", key + "_care", "turn_on")) == [
                    f"<{care}{letter}C{rounds}>".encode()
                ]
                assert home.state("sensor", key + "_care").state == "running"
                assert not _moves(await home.call("switch", key + "_care", "turn_on"))
                writes = await home.call("switch", key + "_care", "turn_off")
                assert writes[0] == f"<{care}{letter}P>".encode()
        await home.call("cover", f"king_care_{side}_back", "open_cover")
        flat = f"king_care_{side}_flat"
        assert _moves(await home.call("switch", flat, "turn_on")) == [f"<SF{letter}C>".encode()]
        assert home.state("switch", flat).state == "on"
        # A part's own stop does nothing while the side flattens.
        writes = await home.call("cover", f"king_care_{side}_back", "stop_cover")
        assert writes[0] == f"<SF{letter}P>".encode()
        assert home.state("switch", flat).state == "off"
        await home.call("switch", flat, "turn_on")
        for _ in range(4):
            await home.poll()
        assert home.state("switch", flat).state == "off"
        assert home.state("sensor", f"king_care_{side}_back_level").state == "0"


async def _running(hass, home, monkeypatch, key="king_care_left_head", query=b"<SHLS>"):
    """Start a lift that takes far longer than the test."""
    monkeypatch.setattr(king_care, "FOLLOW_SECONDS", 5)
    monkeypatch.setattr(king_care, "FOLLOW_STEP", 0.001)
    home.clock.step = 1
    home.clear()
    task = hass.async_create_task(home.press("cover", key, "open_cover"))
    await _until(home, query.replace(b"S>", b"U>"))
    async with asyncio.timeout(5):
        while home.writes[-1] != query:
            await asyncio.sleep(0.001)
    return task


@pytest.mark.parametrize(
    ("platform", "key", "service"),
    [("cover", "king_care_left_head", "stop_cover"), ("button", "stop", "press")],
)
async def test_every_way_to_stop_sends_the_stop(
    hass, mock_bleak_client, monkeypatch, platform, key, service
):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    assert b"<SHLP>" not in home.writes
    await home.press(platform, key, service)
    await running
    assert b"<SHLP>" in home.writes and home.receiver.parts["SH", "L"].state == "P"


async def test_a_timed_move_ends_with_the_stop(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    home.clear()
    controller = home.coordinator.controller
    (spec,) = [s for s in controller.motor_control_specs if s.key == "king_care_right_legs"]
    await home.coordinator.async_execute_controller_command(
        lambda ctrl: spec.timed_move_fn(ctrl, True, 10)
    )
    assert _moves(home.writes) == [b"<SLRU>"] and home.writes[-1] == b"<SLRP>"


async def test_reversing_stops_first_and_waits(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    home.clock.step = 200  # The stop takes the mattress a few questions to finish.
    lowering = hass.async_create_task(
        home.press("cover", "king_care_left_head", "close_cover")
    )
    await _until(home, b"<SHLD>")
    stop, start = home.writes.index(b"<SHLP>"), home.writes.index(b"<SHLD>")
    assert home.writes[stop:start].count(b"<SHLS>") > 1
    await home.press("button", "stop", "press")
    await asyncio.gather(running, lowering)


async def test_one_part_moves_at_a_time_on_a_side(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    for platform, key, service in (
        ("cover", "king_care_left_legs", "open_cover"),
        ("switch", "king_care_left_flat", "turn_on"),
    ):
        with pytest.raises(ServiceValidationError, match="still moving"):
            await home.press(platform, key, service)
    # The other side is free, and the first lift goes on until the stop.
    right = hass.async_create_task(home.press("cover", "king_care_right_legs", "open_cover"))
    await _until(home, b"<SLRU>")
    await running
    assert _moves(home.writes) == [b"<SHLU>", b"<SLRU>"] and b"<SHLP>" not in home.writes
    await home.press("button", "stop", "press")
    await right
    assert {b"<SHLP>", b"<SLRP>"} <= set(home.writes)


async def test_a_lift_left_running_stops_before_the_link_closes(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    right = hass.async_create_task(home.press("cover", "king_care_right_legs", "open_cover"))
    await _until(home, b"<SLRU>")
    await running
    assert b"<SHLP>" not in home.writes
    await home.coordinator.controller.stop_keepalive()
    assert home.writes.count(b"<SHLP>") == 1 and b"<SLRP>" not in home.writes
    await home.coordinator.controller.stop_keepalive()
    assert home.writes.count(b"<SHLP>") == 1
    await home.press("button", "stop", "press")
    await right


async def test_a_lift_left_running_stops_when_the_mattress_goes_silent(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    right = hass.async_create_task(home.press("cover", "king_care_right_legs", "open_cover"))
    await _until(home, b"<SLRU>")
    await running
    await home.press("cover", "king_care_right_legs", "stop_cover")
    await right
    original = home.receiver.write
    monkeypatch.setattr(
        home.receiver, "write", lambda text: [] if text == "<SHLS>" else original(text)
    )
    home.clear()
    await home.poll()
    assert home.writes.count(b"<SHLS>") == king_care.REPLY_ATTEMPTS
    assert home.writes.count(b"<SHLP>") == 1


async def test_unconfirmed_firmness_blocks_the_next_change(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "berex_standard_double")
    await home.poll()
    home.clock.step = 1
    original = home.receiver.write

    def write(text):
        replies = original(text)
        return [] if text[:4] == "<CTL" else replies

    with monkeypatch.context() as quiet:
        quiet.setattr(home.receiver, "write", write)
        await home.call(*FIRMNESS[:3], **FIRMNESS[3])
    await _refused(
        home,
        "changing its firmness",
        ("number", "king_care_right_firmness", "set_value", {"value": 4}),
    )
    assert b"<CTL0>" in home.writes


async def test_lost_link_never_moves_the_next_one(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    home.coordinator.controller.on_disconnect()
    before = len(home.writes)
    home.coordinator.cancel_command.set()
    home.coordinator.command_scheduler.request_cancel()
    with pytest.raises((HomeAssistantError, asyncio.CancelledError)):
        await running
    assert len(home.writes) == before


async def _refused(home, message, *calls):
    for platform, key, service, data in calls:
        with pytest.raises(ServiceValidationError, match=message):
            await home.call(platform, key, service, **data)
        assert _moves(home.writes) == []


FIRMNESS = ("number", "king_care_left_firmness", "set_value", {"value": 3})
ZONE = ("number", "king_care_left_hip_firmness", "set_value", {"value": 3})
RECALL = ("button", "king_care_left_firmness_recall", "press", {})
RELAX = ("switch", "king_care_left_relax", "turn_on", {})
FAST = ("switch", "king_care_left_relax_fast", "turn_on", {})
CARE = ("switch", "king_care_left_head_care", "turn_on", {})
OTHER_CARE = ("switch", "king_care_left_legs_care", "turn_on", {})
LIFT = ("cover", "king_care_left_head", "open_cover", {})
FLAT = ("switch", "king_care_left_flat", "turn_on", {})


async def test_functions_on_one_side_wait_for_each_other(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    home.clock.step = 1
    await home.call(*RELAX[:3])
    await _refused(home, "relax massage is still active", FIRMNESS, ZONE, RECALL, CARE, LIFT, FLAT)
    home.clock.step = 1000
    await home.call("switch", "king_care_left_relax", "turn_off")
    home.clock.step = 1
    await home.call(*CARE[:3])
    await _refused(home, "care program", FIRMNESS, RELAX, FAST, OTHER_CARE, LIFT, FLAT)
    home.clock.step = 1000
    await home.call("switch", "king_care_left_head_care", "turn_off")
    home.clock.step = 1
    await home.call(*FLAT[:3])
    await _refused(home, "still flattening", FIRMNESS, RELAX, CARE, LIFT)
    home.clock.step = 1000
    await home.call("switch", "king_care_left_flat", "turn_off")
    home.clock.step = 1
    await home.call(*FIRMNESS[:3], **FIRMNESS[3])
    assert home.state("binary_sensor", "king_care_left_adjusting").state == "on"
    await _refused(home, "changing its firmness", ZONE, RELAX, FAST, CARE, LIFT, FLAT)
    # The other side works on its own.
    assert b"<CTR3>" in await home.call("number", "king_care_right_firmness", "set_value", value=3)
    home.clock.step = 1000
    await home.poll()
    assert b"<CHL3>" in await home.call(*ZONE[:3], **ZONE[3])


@pytest.mark.parametrize("model", ["berex_standard_double", "berex_deluxe_double"])
async def test_standard_changes_one_side_at_a_time(hass, mock_bleak_client, monkeypatch, model):
    home = await attach(hass, mock_bleak_client, monkeypatch, model)
    await home.poll()
    home.clock.step = 1
    await home.call(*FIRMNESS[:3], **FIRMNESS[3])
    right = ("number", "king_care_right_firmness", "set_value")
    if model == "berex_deluxe_double":
        assert b"<CTR4>" in await home.call(*right, value=4)
        return
    await _refused(home, "changing its firmness", (*right, {"value": 4}))
    home.clock.step = 3000
    assert b"<CTR4>" in await home.call(*right, value=4)


async def test_fast_relax_runs_on_one_side(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "berex_deluxe_double")
    await home.poll()
    right_relax = ("switch", "king_care_right_relax", "turn_on")
    right_fast = ("switch", "king_care_right_relax_fast", "turn_on")
    await home.call(*RELAX[:3])
    # Normal massages may run side by side, a fast one not.
    await _refused(home, "one side at a time", (*right_fast, {}))
    assert _moves(await home.call(*right_relax)) == [b"<RXRST>"]
    await home.call("switch", "king_care_right_relax", "turn_off")
    # The app starts the massage with the speed, unless it already runs.
    await home.call("switch", "king_care_left_relax", "turn_off")
    assert _moves(await home.call(*FAST[:3])) == [b"<RXLSP>", b"<RXLST>"]
    await _refused(
        home,
        "other side is using the fast",
        (*right_relax, {}),
        ("switch", "king_care_right_relax_fast", "turn_off", {}),
    )
    assert _moves(await home.call("switch", "king_care_left_relax_fast", "turn_off")) == [
        b"<RXLSC>"
    ]
    assert _moves(await home.call(*right_relax)) == [b"<RXRST>"]
    await home.call("switch", "king_care_left_relax", "turn_off")
    # A side that is set to fast follows the rule for fast.
    home.receiver.fast["L"] = "1"
    await _refused(home, "one side at a time", RELAX)
    await home.call("switch", "king_care_right_relax", "turn_off")
    assert _moves(await home.call(*RELAX[:3])) == [b"<RXLST>"]


async def test_combined_mode_refuses_lifts_and_care(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, combined=True)
    await home.poll()
    assert not any(w.startswith((b"<PD", b"<SH", b"<SF", b"<WC")) for w in home.writes)
    assert home.state("cover", "king_care_left_head").state == "unavailable"
    with pytest.raises(ServiceValidationError, match="not available for that side"):
        await home.coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.posture("L", "head", True)
        )
    assert _moves(home.writes) == []
    # The mode does not change while something runs.
    await home.call("switch", "king_care_combined_relax", "turn_on")
    with pytest.raises(ServiceValidationError, match="Stop the running"):
        await home.call("switch", "king_care_combined", "turn_off")
    assert b"<OMDS>" not in home.writes


async def test_stop_button_ends_what_is_running(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    assert await home.call("button", "stop", "press") == []
    await home.call("switch", "king_care_right_legs_care", "turn_on")
    await home.call("switch", "king_care_left_flat", "turn_on")
    assert await home.call("button", "stop", "press") == [b"<SFLP>", b"<WBRP>"]
    # What an earlier connection reported proves nothing.
    home.coordinator.controller.link.reported.clear()
    writes = await home.call("button", "stop", "press")
    assert {b"<SHLP>", b"<SFRP>", b"<WBRP>", b"<RXLED>", b"<RXCED>"} <= set(writes)


async def test_no_answer_sends_no_movement(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    original = home.receiver.write
    monkeypatch.setattr(
        home.receiver, "write", lambda text: [] if text == "<SWLS>" else original(text)
    )
    with pytest.raises(HomeAssistantError):
        await home.call(*LIFT[:3])
    assert _moves(home.writes) == []


async def test_a_silent_mattress_gets_the_stop(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    original, started = home.receiver.write, []

    def write(text):
        started.extend([text] if text == "<SHLU>" else [])
        return [] if started and text == "<SHLS>" else original(text)

    monkeypatch.setattr(home.receiver, "write", write)
    assert (await home.call(*LIFT[:3]))[-1] == b"<SHLP>"


async def test_pressure_relief_on_one_sleeper(hass, mock_bleak_client, monkeypatch):
    """The query stays the left and right pair, but only the combined value counts."""
    home = await attach(hass, mock_bleak_client, monkeypatch, "berex_deluxe_single")
    await home.poll()
    assert b"<BRL>" in home.writes and b"<BRR>" in home.writes and b"<BRC>" not in home.writes
    assert home.state("select", "king_care_left_relief").state == "unknown"
    home.push("<BSCEN>")
    await hass.async_block_till_done()
    assert home.state("select", "king_care_left_relief").state == "automatic"


async def test_alarms(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    monday = {"weekdays": ["monday"], "mattress_side": "left"}
    for data, error in (
        ({"time": "07:05", "mattress_side": "left"}, "weekday"),
        ({"time": "07:05", "weekdays": ["monday"]}, "side"),
        ({"time": "07:05", "weekdays": ["monday"], "mattress_side": "both"}, "not available"),
    ):
        with pytest.raises(ServiceValidationError, match=error):
            await home.set_alarm(**data)
        assert not any(frame.startswith(b"<AS") for frame in home.writes)
    # Any minute is fine, but one side has one alarm at a time of day.
    assert b"<ASL011107051000000>" in await home.set_alarm(time="07:05", **monday)
    with pytest.raises(ServiceValidationError, match="already has an alarm"):
        await home.set_alarm(time="07:05", weekdays=["sunday"], mattress_side="left")
    assert b"<ASR021107051000000>" in await home.set_alarm(
        time="07:05", weekdays=["monday"], mattress_side="right"
    )
    for action in ("edit", "delete"):
        with pytest.raises(ServiceValidationError):
            await home.act(action, slot=2)
        assert not home.writes
    await home.act("toggle", slot=2, enabled=False)
    assert b"<ASR021007051000000>" in home.writes
    await home.act("edit", slot=2, time="22:33", weekdays=["sunday"], confirmed=True)
    assert b"<ASR021022330000001>" in home.writes
    assert (await home.act("alarms"))["alarms"][0]["time"] == "07:05"
    # A removal echoes the alarm, with its own enabled flag.
    await home.act("delete", slot=1, confirmed=True)
    assert b"<ASL010107051000000>" in home.writes
    await home.act("delete", slot=2, confirmed=True)
    assert b"<ASR020022330000001>" in home.writes and not home.receiver.alarms
    for hour in range(8, 13):
        await home.set_alarm(time=f"{hour:02}:00", **monday)
    with pytest.raises(ServiceValidationError, match="already has 5"):
        await home.set_alarm(time="13:00", **monday)
    original = home.receiver.write
    monkeypatch.setattr(king_care, "LIST_SECONDS", 0.05)
    for reply in (["<ARS>", "<ARL0110700>", "<ARE>"], ["<ARS>", "<AR>", "<ARE>"], ["<ARE>"]):
        monkeypatch.setattr(
            home.receiver,
            "write",
            lambda text, reply=reply: reply if text == "<AG>" else original(text),
        )
        with pytest.raises(HomeAssistantError):
            await home.act("delete", slot=1, confirmed=True)
        assert home.writes == [b"<AG>"]


async def test_one_sleeper_alarm_and_history(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "berex_deluxe_single")
    assert b"<ASL011106300000011>" in await home.set_alarm(
        time="06:30", weekdays=["saturday", "sunday"]
    )
    result = await home.act("history", date="2026-12-22")
    assert home.writes == [b"<DSL>", b"<DGL261222261222>"]
    assert result["days"] == [{"date": "2026-12-22", "hours": list(range(24)), "total": 276}]


async def test_standard_has_no_alarms_or_history(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "berex_standard_single")
    await home.poll()
    home.clear()
    for action in ("alarms", "history"):
        with pytest.raises(HomeAssistantError, match="does not support"):
            await home.act(action)
    with pytest.raises(HomeAssistantError):
        await home.set_alarm(time="06:30", weekdays=["monday"])
    assert home.writes == []


async def test_private_records_stay_in_the_response(
    hass, mock_bleak_client, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    pressure = home.coordinator.controller_state[state.PRESSURE["L", "W"]]
    assert pressure == 75  # As the app shows it: 0 to 150 without a unit.
    await home.set_alarm(time="06:43", weekdays=["friday"], mattress_side="left")
    result = await home.act("history")
    assert (result["first"], result["last"]) == ("2026-12-01", "2026-12-22")
    assert result["right"][0]["total"] == 276
    published = str(home.coordinator.controller_state)
    for secret in ("06:43", "0643", "276", "00010203"):
        assert secret not in published
    product_id = LABELS["berex_deluxe_plus_double"][0]
    for secret in ("0643", "00010203", "010,075", product_id):
        assert secret not in caplog.text and secret.encode().hex() not in caplog.text
    trace = str(home.coordinator.command_trace)
    assert b"<ASL".hex() not in trace and b"<DGL".hex() not in trace
    assert product_id not in str(home.coordinator.entry.as_dict())
    assert "75" not in str(redact_data({str(state.PRESSURE["L", "W"]): pressure}))
