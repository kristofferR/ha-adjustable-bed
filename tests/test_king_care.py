"""King Care through Home Assistant: every control, its limits, alarms and privacy."""

import asyncio
import logging

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import detection
from custom_components.adjustable_bed.beds.king_care import state
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import king_care as app
from custom_components.adjustable_bed.redaction import redact_data
from tests.form_helpers import select_options
from tests.king_care_support import ADDRESS, NAMES, attach
from tests.test_king_care_vectors import _payload

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")


async def _until(home, frame):
    async with asyncio.timeout(5):
        while frame not in home.writes:
            await asyncio.sleep(0.001)


def _advertise(info, name, manufacturer=None):
    info.name = info.device.name = info.advertisement.local_name = name
    info.manufacturer_data = info.advertisement.manufacturer_data = manufacturer or {}
    info.service_uuids = info.advertisement.service_uuids = []
    return info


async def test_discovery_offers_the_app(hass, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    for name, manufacturer in (
        ("King-IK12345", None),
        ("COWAY-BS12345", None),
        ("Bed-WK12345", {app.COMPANY: _payload(4100738)}),
    ):
        _advertise(info, name, manufacturer)
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        choices = select_options(result, "bed_type_choice")
        assert "King Care" in choices["king_care"]
        # KingKoil Smartlife registers the COWAY names too. Neither app is assumed.
        assert ("smartlife" in choices) == name.startswith("COWAY")
        hass.config_entries.flow.async_abort(result["flow_id"])


def test_other_products_are_not_offered(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    for name, manufacturer in (
        ("COWAY-EK12345", None),
        ("COWAY-HK12345", {app.COMPANY: _payload(4100833)}),
        ("King-Size speaker", None),
        ("Tag", {app.COMPANY: bytes(8)}),
    ):
        result = detection.detect_bed_type_detailed(_advertise(info, name, manufacturer))
        assert "king_care" not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize(("model", "wrapped"), list(NAMES))
async def test_controls_on_every_model(hass, mock_bleak_client, monkeypatch, model, wrapped):
    home = await attach(hass, mock_bleak_client, monkeypatch, model, wrapped=wrapped)
    assert home.writes[0].startswith(b"<ST") and b"<TTE>" not in home.writes
    single, posture = model.endswith("single"), model.startswith("s7")
    await home.poll()
    sides = {"L": "left"} if single else {"L": "left", "R": "right"}
    assert ("cover", "king_care_left_head") in home.entries or not posture
    assert (("switch", "king_care_right_relax") in home.entries) is not single
    assert (("switch", "king_care_left_relax_fast") in home.entries) is not single
    assert (("switch", "king_care_combined") in home.entries) is not single
    assert (("switch", "king_care_left_head_care") in home.entries) is posture
    name = home.state("number", "king_care_left_firmness").name
    assert name.endswith("Firmness" if single else "Left firmness")

    async def control(side):
        letter, word = side
        key = f"king_care_{word}"
        for zone, zone_name in (("", ""), *((z, n + "_") for z, n in app.ZONES.items())):
            number = f"{key}_{zone_name}firmness"
            frame = f"<C{zone or 'T'}{letter}8>".encode()
            assert frame in await home.call("number", number, "set_value", value=8)
            assert float(home.state("number", number).state) == 8
            with pytest.raises(HomeAssistantError):
                await home.call("button", number + "_save", "press")
            assert not home.writes
            assert f"<U{zone or 'M'}{letter}8>".encode() in await home.confirm(number + "_save")
            assert frame in await home.call("button", number + "_recall", "press")
        assert f"<RX{letter}ST>".encode() in await home.call("switch", key + "_relax", "turn_on")
        assert home.state("switch", key + "_relax").state == "on"
        assert f"<RX{letter}ED>".encode() in await home.call("switch", key + "_relax", "turn_off")
        for minutes in app.RELAX_MINUTES:
            assert f"<RT{letter}{int(minutes):02}>".encode() in await home.call(
                "select", key + "_relax_time", "select_option", option=minutes
            )
        for option, code in (("once", "OT"), ("automatic", "EN"), ("off", "DS")):
            assert f"<BP{letter}{code}>".encode() in await home.call(
                "select", key + "_relief", "select_option", option=option
            )
            assert home.state("select", key + "_relief").state == option

    for side in sides.items():
        await control(side)
        letter, key = side[0], f"king_care_{side[1]}"
        assert f"<LG{letter}E>".encode() in await home.call("switch", key + "_check", "turn_on")
        assert f"<LG{letter}D>".encode() in await home.call("switch", key + "_check", "turn_off")
        if not single:
            assert f"<RX{letter}SP>".encode() in await home.call(
                "switch", key + "_relax_fast", "turn_on"
            )
            assert f"<RX{letter}SC>".encode() in await home.call(
                "switch", key + "_relax_fast", "turn_off"
            )
    if single:
        return
    assert b"<OMEN>" in await home.call("switch", "king_care_combined", "turn_on")
    assert home.state("number", "king_care_left_firmness").state == "unavailable"
    assert home.state("button", "king_care_left_firmness_recall").state == "unavailable"
    await control(("C", "combined"))
    assert b"<LGLE>" in await home.call("switch", "king_care_left_check", "turn_on")
    assert b"<OMDS>" in await home.call("switch", "king_care_combined", "turn_off")
    assert home.state("number", "king_care_combined_firmness").state == "unavailable"


@pytest.mark.parametrize("model", ["s7_single", "s7_double"])
async def test_lifts_care_and_flat(hass, mock_bleak_client, monkeypatch, model):
    home = await attach(hass, mock_bleak_client, monkeypatch, model)
    await home.poll()
    for letter, side in {"L": "left", "R": "right"}.items():
        if side == "right" and model == "s7_single":
            continue
        for part, posture, care in (
            ("head", "SH", "WC"),
            ("back", "SW", "WA"),
            ("legs", "SL", "WB"),
        ):
            key = f"king_care_{side}_{part}"
            shown = part.capitalize() if model == "s7_single" else f"{side.capitalize()} {part}"
            assert home.state("cover", key).name.endswith(shown)
            writes = await home.call("cover", key, "open_cover")
            # One tap, then questions until the mattress says it has stopped.
            assert writes.count(f"<{posture}{letter}U>".encode()) == 1
            assert f"<{posture}{letter}P>".encode() not in writes
            assert home.state("sensor", key + "_level").state == "9"
            assert f"<{posture}{letter}D>".encode() in await home.call("cover", key, "close_cover")
            assert home.state("sensor", key + "_level").state == "0"
            assert await home.call("cover", key, "stop_cover") == [f"<{posture}{letter}P>".encode()]
            for rounds in app.CARE_ROUNDS:
                rows = await home.call(
                    "select", f"king_care_{side}_care_rounds", "select_option", option=rounds
                )
                assert rows == []  # Choosing the rounds sends nothing.
                assert f"<{care}{letter}C{rounds}>".encode() in await home.call(
                    "switch", key + "_care", "turn_on"
                )
                assert home.state("sensor", key + "_care").state == "running"
                assert f"<{care}{letter}P{rounds}>".encode() in await home.call(
                    "switch", key + "_care", "turn_off"
                )
        flat = f"king_care_{side}_flat"
        with pytest.raises(ServiceValidationError, match="already flat"):
            await home.call("switch", flat, "turn_on")
        assert f"<SF{letter}C>".encode() not in home.writes
        await home.call("cover", f"king_care_{side}_back", "open_cover")
        assert f"<SF{letter}C>".encode() in await home.call("switch", flat, "turn_on")
        assert home.state("switch", flat).state == "on"
        assert f"<SF{letter}P>".encode() in await home.call("switch", flat, "turn_off")


@pytest.mark.parametrize("combined", [False, True])
async def test_a_new_mode_reads_its_own_settings(
    hass, mock_bleak_client, monkeypatch, combined
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "s5_double")
    home.receiver.combined = combined
    home.receiver.relief.update(L="OT", R="EN", C="EN")
    before, after = (("C",), ("L", "R")) if combined else (("L", "R"), ("C",))
    values = home.coordinator.controller_state

    def known(side):
        return values.get(state.RELIEF[side]), values.get(state.SAVED[side, "H"])

    expected = {"L": ("once", 3), "R": ("automatic", 7), "C": ("automatic", 2)}
    await home.poll()
    assert all(known(side) == expected[side] for side in before)
    assert all(known(side) == (None, None) for side in after)
    # The switch itself, then a change made on the phone.
    await home.call("switch", "king_care_combined", "turn_off" if combined else "turn_on")
    await home.poll()
    assert all(known(side) == expected[side] for side in after)
    home.clear()
    await home.poll()
    assert b"<SG>" not in home.writes  # Settings are read once for each mode.
    home.receiver.combined = combined
    home.receiver.relief.update(dict.fromkeys("LRC", "DS"))
    await home.poll()
    assert all(known(side)[0] == "off" for side in before)
    assert b"<TTA>" not in home.writes


async def test_lift_needs_equal_zones(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.call("number", "king_care_left_hip_firmness", "set_value", value=3)
    for platform, key, service in (
        ("cover", "king_care_left_head", "open_cover"),
        ("switch", "king_care_left_flat", "turn_on"),
    ):
        with pytest.raises(ServiceValidationError, match="same firmness"):
            await home.call(platform, key, service)
        assert home.writes == [b"<OM>", b"<CZ>"]
    # The other side keeps its own condition.
    assert b"<SHRU>" in await home.call("cover", "king_care_right_head", "open_cover")


async def _running(hass, home, monkeypatch, key="king_care_left_head", query=b"<SHLS>"):
    """Start a lift that takes far longer than the test."""
    monkeypatch.setattr(app, "FOLLOW_SECONDS", 5)
    monkeypatch.setattr(app, "FOLLOW_STEP", 0.001)
    task = hass.async_create_task(home.call("cover", key, "open_cover"))
    await _until(home, query)
    return task


async def _press(hass, home, platform, key, service):
    entity = home.entries[platform, key].entity_id
    await hass.services.async_call(platform, service, {"entity_id": entity}, blocking=True)


@pytest.mark.parametrize(
    ("platform", "key", "service"),
    [("cover", "king_care_left_head", "stop_cover"), ("button", "stop", "press")],
)
async def test_stop_pauses_a_running_lift(
    hass, mock_bleak_client, monkeypatch, platform, key, service
):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    assert b"<SHLP>" not in home.writes
    await _press(hass, home, platform, key, service)
    await running
    assert b"<SHLP>" in home.writes and home.receiver.lifts["SH", "L"].state == "P"
    assert home.coordinator.controller_state[state.MOTION["L", "head"]] == "paused"


async def test_reversing_pauses_first(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    lowering = hass.async_create_task(
        _press(hass, home, "cover", "king_care_left_head", "close_cover")
    )
    await _until(home, b"<SHLD>")
    assert home.writes.index(b"<SHLP>") < home.writes.index(b"<SHLD>")
    await _press(hass, home, "button", "stop", "press")
    await asyncio.gather(running, lowering)


async def test_two_parts_lift_together_and_stop_together(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    head = await _running(hass, home, monkeypatch)
    legs = hass.async_create_task(
        _press(hass, home, "cover", "king_care_right_legs", "open_cover")
    )
    await _until(home, b"<SLRU>")
    await head
    assert b"<SHLP>" not in home.writes
    await _press(hass, home, "button", "stop", "press")
    await legs
    assert {b"<SHLP>", b"<SLRP>"} <= set(home.writes)


async def test_lost_link_never_moves_the_next_one(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    running = await _running(hass, home, monkeypatch)
    controller = home.coordinator.controller
    controller.on_disconnect()
    before = len(home.writes)
    home.coordinator.cancel_command.set()
    home.coordinator.command_scheduler.request_cancel()
    with pytest.raises((HomeAssistantError, asyncio.CancelledError)):
        await running
    assert len(home.writes) == before


async def test_stop_all_ends_what_is_running(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    assert await home.call("button", "stop", "press") == []
    await home.call("select", "king_care_right_care_rounds", "select_option", option="5")
    await home.call("switch", "king_care_right_legs_care", "turn_on")
    await home.call("switch", "king_care_left_relax", "turn_on")
    assert await home.call("button", "stop", "press") == [b"<WBRP5>", b"<RXLED>"]


def _silence(monkeypatch, home, *queries):
    original = home.receiver.write
    monkeypatch.setattr(
        home.receiver, "write", lambda text: (original(text), [])[1] if text in queries else original(text)
    )


async def test_stop_all_trusts_only_this_session(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    # The care start arrives, but its status reply is lost.
    _silence(monkeypatch, home, "<WCLS>")
    await home.call("switch", "king_care_left_head_care", "turn_on")
    assert home.state("sensor", "king_care_left_head_care").state == "idle"
    assert await home.call("button", "stop", "press") == [b"<WCLP3>"]
    # Nor does a pause or a stop that the mattress never confirmed.
    _silence(monkeypatch, home, "<SHLS>", "<SFLS>")
    await home.call("cover", "king_care_left_head", "stop_cover")
    await home.call("switch", "king_care_left_flat", "turn_off")
    assert await home.call("button", "stop", "press") == [b"<SHLP>", b"<SFLP>", b"<WCLP3>"]
    # Values from an earlier connection prove nothing on a new one.
    home.coordinator.controller.link.reported.clear()
    writes = await home.call("button", "stop", "press")
    assert {b"<SHLP>", b"<SFRP>", b"<WBRP3>", b"<RXLED>"} <= set(writes)


async def test_mode_change_checks_unknown_programs(hass, mock_bleak_client, monkeypatch):
    """After a reconnect the last report is old, so the switch asks before it writes."""
    home = await attach(hass, mock_bleak_client, monkeypatch)
    home.receiver.care["WA", "R"] = "I13"
    with pytest.raises(ServiceValidationError, match="Stop the running"):
        await home.call("switch", "king_care_combined", "turn_on")
    assert b"<WARS>" in home.writes and b"<OMEN>" not in home.writes
    home.receiver.care["WA", "R"] = "K"
    home.coordinator.controller.link.reported.clear()
    home.receiver.relax["C"] = "AC"
    with pytest.raises(ServiceValidationError, match="Stop the running"):
        await home.call("switch", "king_care_combined", "turn_on")
    assert b"<RXCG0>" in home.writes and b"<OMEN>" not in home.writes
    home.receiver.relax["C"] = "CM"
    home.coordinator.controller.link.reported.clear()
    assert b"<OMEN>" in await home.call("switch", "king_care_combined", "turn_on")


async def test_stop_all_covers_every_side_after_an_unconfirmed_mode(
    hass, mock_bleak_client, monkeypatch
):
    home = await attach(hass, mock_bleak_client, monkeypatch, "s5_double")
    await home.poll()
    await home.call("switch", "king_care_left_relax", "turn_on")
    home.receiver.relax["L"] = "CM"
    await home.poll()
    _silence(monkeypatch, home, "<OM>")
    with pytest.raises(HomeAssistantError):
        await home.call("switch", "king_care_combined", "turn_on")
    home.coordinator.controller.link.reported.discard(state.RELAX["L"])
    assert {b"<RXLED>", b"<RXCED>"} <= set(await home.call("button", "stop", "press"))


async def test_unanswered_checks_send_nothing(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    for part in ("SH", "SW", "SL"):
        home.receiver.lifts[part, "L"].level = 0
    with monkeypatch.context() as quiet:
        _silence(quiet, home, "<SWLS>")
        with pytest.raises(HomeAssistantError):
            await home.call("switch", "king_care_left_flat", "turn_on")
        assert b"<SFLC>" not in home.writes
    _silence(monkeypatch, home, "<OM>")
    for platform, key, service, data in (
        ("number", "king_care_left_firmness", "set_value", {"value": 8}),
        ("switch", "king_care_right_check", "turn_on", {}),
        ("switch", "king_care_left_relax", "turn_on", {}),
    ):
        with pytest.raises(HomeAssistantError):
            await home.call(platform, key, service, **data)
        assert set(home.writes) == {b"<OM>"}
    # Turning a program off does not wait for the mode.
    assert b"<RXLED>" in await home.call("switch", "king_care_left_relax", "turn_off")


async def test_one_idle_report_does_not_end_a_lift(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    original, early = home.receiver.write, ["<SHLK3>"]
    monkeypatch.setattr(
        home.receiver,
        "write",
        lambda text: [early.pop()] if text == "<SHLS>" and early else original(text),
    )
    await home.call("cover", "king_care_left_head", "open_cover")
    assert home.state("sensor", "king_care_left_head_level").state == "9"


async def test_lift_is_paused_when_the_mattress_goes_silent(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    _silence(monkeypatch, home, "<SHLS>")
    writes = await home.call("cover", "king_care_left_head", "open_cover")
    assert writes[-1] == b"<SHLP>" and writes.count(b"<SHLS>") == app.REPLY_ATTEMPTS


async def test_reset_and_erase_need_confirmation(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "s5_double")
    for key, frame in (
        ("king_care_reset_cells", b"<INST>"),
        ("king_care_delete_sleep_data", b"<TTA>"),
    ):
        with pytest.raises(HomeAssistantError):
            await home.call("button", key, "press")
        assert not home.writes
        assert frame in await home.confirm(key)
    assert home.writes[0] == b"<TTA>" and home.writes[1].startswith(b"<ST")
    # The app answers odd dates by erasing the store. Here nothing but the button does.
    for reply in ("<DSL000000000000>", "<DSL269999269999>"):
        monkeypatch.setattr(home.receiver, "stored", lambda: False)
        original = home.receiver.write
        monkeypatch.setattr(
            home.receiver,
            "write",
            lambda text, reply=reply, original=original: (
                [reply] if text == "<DSL>" else original(text)
            ),
        )
        with pytest.raises(ServiceValidationError, match="no stored sleep history"):
            await home.act("history")
        assert set(home.writes) == {b"<DSL>"}


async def test_reset_refuses_while_cells_are_resetting(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "s5_single")
    await home.confirm("king_care_reset_cells")
    assert home.state("binary_sensor", "king_care_resetting").state == "on"
    with pytest.raises(ServiceValidationError, match="already resetting"):
        await home.confirm("king_care_reset_cells")
    assert home.writes == [b"<ING0>"]


async def test_alarms(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    monday = {"weekdays": ["monday"], "mattress_side": "left"}
    for data, error in (
        ({"time": "07:05", **monday}, "steps of 10"),
        ({"time": "07:10", "mattress_side": "left"}, "weekday"),
        ({"time": "07:10", "weekdays": ["monday"]}, "side"),
        ({"time": "07:10", "weekdays": ["monday"], "mattress_side": "both"}, "not available"),
    ):
        with pytest.raises(ServiceValidationError, match=error):
            await home.set_alarm(**data)
        assert not any(frame.startswith(b"<AS") for frame in home.writes)
    assert b"<ASL011107101000000>" in await home.set_alarm(time="07:10", **monday)
    with pytest.raises(ServiceValidationError, match="already has an alarm"):
        await home.set_alarm(time="07:10", **monday)
    # Another side, day or time is a different alarm.
    assert b"<ASR021107101000000>" in await home.set_alarm(
        time="07:10", weekdays=["monday"], mattress_side="right"
    )
    assert (await home.act("alarms"))["alarms"][1] == {
        "slot": 2,
        "enabled": True,
        "time": "07:10",
        "weekdays": ["monday"],
        "mattress_side": "right",
    }
    for action in ("edit", "delete"):
        with pytest.raises(ServiceValidationError):
            await home.act(action, slot=2)
        assert not home.writes
    with pytest.raises(ServiceValidationError, match="only the alarm number"):
        await home.act("toggle", slot=2, enabled=False, time="07:05")
    assert home.writes == [b"<AG>"]
    await home.act("toggle", slot=2, enabled=False)
    assert b"<ASR021007101000000>" in home.writes
    await home.act("toggle", slot=2, enabled=False)
    assert home.writes == [b"<AG>"]
    await home.act("edit", slot=2, time="22:30", weekdays=["sunday"], confirmed=True)
    assert b"<ASR021022300000001>" in home.writes
    await home.act("delete", slot=2, confirmed=True)
    assert b"<ASR020022300000001>" in home.writes and "02" not in home.receiver.alarms
    with pytest.raises(ServiceValidationError, match="no alarm number 2"):
        await home.act("delete", slot=2, confirmed=True)
    for hour in range(8, 12):
        await home.set_alarm(time=f"{hour:02}:00", **monday)
    assert set(home.receiver.alarms) == {"01", "02", "03", "04", "05"}
    with pytest.raises(ServiceValidationError, match="already has 5"):
        await home.set_alarm(time="12:00", **monday)
    # A list the mattress does not finish or a damaged record authorizes nothing.
    original = home.receiver.write
    monkeypatch.setattr(app, "LIST_SECONDS", 0.05)
    for reply in (["<ARS>", "<ARL0110700>", "<ARE>"], ["<ARS>"], ["<ARE>"]):
        monkeypatch.setattr(
            home.receiver,
            "write",
            lambda text, reply=reply: reply if text == "<AG>" else original(text),
        )
        with pytest.raises(HomeAssistantError):
            await home.act("delete", slot=1, confirmed=True)
        assert home.writes == [b"<AG>"]


async def test_ringing_alarm_is_announced_and_dismissed(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch, "s5_single")
    key = "king_care_left_waking"
    home.receiver.waking = "L"
    home.push("<AMLI2>")
    await hass.async_block_till_done()
    waking = home.state("binary_sensor", key)
    assert waking.state == "on" and waking.attributes["king_care_left_waking_progress"] == 40
    assert await home.call("button", "king_care_dismiss_alarm", "press") == [b"<AE>"]
    home.clear()
    await home.poll()
    assert home.writes[-1] == b"<AMLS>"
    assert home.state("binary_sensor", key).state == "off"


async def test_mode_waits_for_running_programs(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    await home.call("switch", "king_care_right_back_care", "turn_on")
    with pytest.raises(ServiceValidationError, match="Stop the running"):
        await home.call("switch", "king_care_combined", "turn_on")
    assert not home.writes
    await home.call("switch", "king_care_right_back_care", "turn_off")
    assert b"<OMEN>" in await home.call("switch", "king_care_combined", "turn_on")


async def test_busy_mattress_refuses_changes(hass, mock_bleak_client, monkeypatch):
    home = await attach(hass, mock_bleak_client, monkeypatch)
    original = home.receiver.write
    monkeypatch.setattr(
        home.receiver, "write", lambda text: ["<SRRW>"] if text == "<SG>" else original(text)
    )
    home.push("<SRRW>")
    with pytest.raises(ServiceValidationError, match="busy"):
        await home.call("number", "king_care_left_firmness", "set_value", value=8)
    assert set(home.writes) == {b"<SG>"}
    # Stops go out all the same.
    assert b"<RXLED>" in await home.call("switch", "king_care_left_relax", "turn_off")
    assert b"<SHLP>" in await home.call("cover", "king_care_left_head", "stop_cover")
    monkeypatch.setattr(home.receiver, "write", original)
    assert b"<CTL8>" in await home.call(
        "number", "king_care_left_firmness", "set_value", value=8
    )


async def test_private_records_stay_in_the_response(
    hass, mock_bleak_client, monkeypatch, caplog, freezer
):
    # The public startup clock frame must not coincide with the private 06:40 alarm.
    freezer.move_to("2026-12-05T12:15:00+00:00")
    caplog.set_level(logging.DEBUG)
    home = await attach(hass, mock_bleak_client, monkeypatch)
    await home.poll()
    await home.set_alarm(time="06:40", weekdays=["friday"], mattress_side="left")
    result = await home.act("history", date="2026-12-05")
    assert b"<DGL261205261215>" in home.writes and b"<DGR261205261215>" in home.writes
    assert result["first"] == "2026-12-01"
    assert result["left"] == [
        {"date": "2026-12-05", "hours": list(range(24)), "total": 276}
    ]
    with pytest.raises(ServiceValidationError, match="2026-12-01 to 2026-12-15"):
        await home.act("history", date="2026-12-16")
    published = str(home.coordinator.controller_state)
    for secret in ("06:40", "0640", "276", "00010203"):
        assert secret not in published
    assert "0640" not in caplog.text and b"0640".hex() not in caplog.text
    assert "00010203" not in caplog.text and b"00010203".hex() not in caplog.text
    trace = str(home.coordinator.command_trace)
    assert b"<ASL".hex() not in trace and b"<DGL".hex() not in trace
    assert b"<AG>".hex() in trace
    shown = redact_data({"king_care_left_waist_pressure": 1.5, "king_care_left_firmness": 5})
    assert "1.5" not in str(shown) and shown["king_care_left_firmness"] == 5
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    for uuid in (app.PLAIN.notify, app.WRAPPED.notify):
        await runner._handle_notification(uuid, b"<ARL01106400000100>")
    assert b"0640".hex() not in str(runner._notifications)


def test_unknown_reply_fields_stay_unknown():
    from custom_components.adjustable_bed.codec import king_care as wire

    single = app.MODELS["s5_single"]
    double = app.MODELS["s7_double"]
    (saved,) = state.updates(wire.parse("<USL4>")[0], single)
    assert saved == state.SAVED["L", "S"](4)
    assert state.updates(wire.parse("<USR4>")[0], single) == []
    assert state.updates(wire.parse("<SHLU3>")[0], single) == []
    care = state.updates(wire.parse("<WBRK>")[0], double)
    assert care == [
        state.CARE["R", "legs"]("idle"),
        state.CARE_DONE["R", "legs"](None),
        state.CARE_TOTAL["R", "legs"](None),
    ]
