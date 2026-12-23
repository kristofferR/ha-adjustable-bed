"""AirWavy: exact text, the pump's start and stop, reports and the amplifier."""

from __future__ import annotations

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.codec import airwavy as wire
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.profiles import airwavy as app
from scripts import wire_store
from scripts.wire_beds.airwavy import AirWavy
from tests.fake_mattress import Setup, skip_waits

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")

# Frozen from AirWavy 1.2.
HELLO, POFF, PON = "4254434f4e", "504f4646", "504f4e"
FRAMES = {
    "4254434f4e": wire.HELLO, "414f4e": wire.AMPLIFIER_ON, "414f4646": wire.AMPLIFIER_OFF,
    "504f4e": wire.PUMP_ON, "504f4646": wire.PUMP_OFF, "5553424f4e": wire.SOURCE_USB,
    "42544f4e": wire.SOURCE_BLUETOOTH, "55504c4159": wire.PLAY, "555041555345": wire.PAUSE,
    "55464f52": wire.NEXT, "554241434b": wire.PREVIOUS,
}
LEVELS = {("VOL", 0): "564f4c3d30", ("VOL", 20): "564f4c3d3230", ("VIB", 9): "5649423d39",
          ("VIB", 10): "5649423d3130", ("BAR", 5): "4241523d35", ("BAR", 10): "4241523d3130"}
SPEAKER = "speaker"


def test_frames():
    assert {bytes.fromhex(text): frame for text, frame in FRAMES.items()} == {
        frame: frame for frame in FRAMES.values()
    }
    assert {key: wire.level(*key).hex() for key in LEVELS} == LEVELS
    for kind, value in (("VOL", 21), ("BAR", 11), ("BAR", -1)):
        with pytest.raises(ValueError):
            wire.level(kind, value)


@pytest.mark.parametrize(
    ("text", "report"),
    (
        ("VOL=7", ("VOL", 7)), ("VIB:20", ("VIB", 20)), ("BAR=0", ("BAR", 0)), ("BAR=11", None),
        ("VOL=x", None), ("AMPON", ("amplifier_on", None)), ("AMPON ", None),
        ("AUSBACC", ("usb_available", None)), ("USBUACC", ("usb_unavailable", None)),
        ("ABTACC", ("bluetooth_available", None)), ("ABTUACC", ("bluetooth_unavailable", None)),
        ("PUMPOK", ("pump_running", None)), ("PUMPEND", ("pump_idle", None)),
        ("PUMPOFF", ("pump_stopped", None)), ("TR=Rain", ("TR", "Rain")), ("OTHER", None),
    ),
)
def test_reports(text, report):
    assert wire.report(text.encode()) == report


@pytest.mark.parametrize(("name", "found"), (("AIRWAVY", True), ("My AIRWAVY 2", True), ("AirWavy", False)))
def test_only_the_name_identifies_it(mock_bluetooth_service_info, name, found):
    info = mock_bluetooth_service_info
    info.name, info.manufacturer_data, info.service_uuids = name, {}, []
    assert (detect_new_bed(info).bed_type == "airwavy") is found
    info.name, info.service_uuids = "Gadget", [wire.SERVICE]
    assert detect_new_bed(info).bed_type != "airwavy"


@pytest.fixture
async def bed(hass, mock_bleak_client, monkeypatch):
    skip_waits(monkeypatch, app.HELLO_DELAY, app.PUMP_DELAY)
    return await Setup(hass, mock_bleak_client, AirWavy(), "airwavy", {"bed_type": "airwavy"}).start()


async def test_hello_follows_the_subscription_and_reads_the_state(bed):
    assert bed.writes == [HELLO]
    assert bed.state("number", "airwavy_target").state == "2.0"
    assert bed.state("number", "airwavy_vibration").state == "5.0"
    speaker = bed.state("media_player", SPEAKER)
    assert speaker.state == "on" and speaker.attributes["volume_level"] == 0.25


async def test_hello_repeats_until_a_level_arrives(hass, mock_bleak_client, monkeypatch):
    skip_waits(monkeypatch, app.HELLO_DELAY)
    monkeypatch.setattr(app, "HELLO_INTERVAL", 0.01)
    quiet = AirWavy()
    answer, calls = quiet.write, []

    def late(text, say):
        calls.append(text)
        if len(calls) > 2:
            answer(text, say)

    quiet.write = late
    await Setup(hass, mock_bleak_client, quiet, "airwavy", {"bed_type": "airwavy"}).start()
    assert calls == ["BTCON"] * 3


async def test_pressure_starts_the_pump_and_shows_it_finish(bed):
    frames = await bed.call("number", "set_value", "airwavy_target", value=5)
    assert frames == ["4241523d35", PON]
    assert bed.state("sensor", "airwavy_pressure").state == "5"
    assert bed.state("sensor", "airwavy_pump").state == "idle"
    # The app sends nothing for the pressure it already has.
    assert await bed.call("number", "set_value", "airwavy_target", value=5) == []


async def test_pressure_nobody_reported_is_not_zero(hass, mock_bleak_client, monkeypatch):
    skip_waits(monkeypatch, app.HELLO_DELAY, app.PUMP_DELAY)
    mattress = AirWavy()
    mattress.write = lambda text, say: say("VOL=3") if text == "BTCON" else None
    bed = await Setup(
        hass, mock_bleak_client, mattress, "airwavy", {"bed_type": "airwavy"}
    ).start()
    assert await bed.call("number", "set_value", "airwavy_target", value=0) == ["4241523d30", PON]


async def test_new_target_and_stop_while_the_pump_runs(bed, monkeypatch):
    answer = bed.bed.write

    def slow(text, say):
        if text == "PON":
            say("PUMPOK")
            say("BAR=3")
        else:
            answer(text, say)

    bed.bed.write = slow
    await bed.call("number", "set_value", "airwavy_target", value=9)
    assert bed.state("sensor", "airwavy_pump").state == "running"
    assert bed.state("number", "airwavy_target").state == "9.0"
    assert bed.state("sensor", "airwavy_pressure").state == "3"
    # Other controls leave the pump alone.
    assert await bed.call("number", "set_value", "airwavy_vibration", value=9) == ["5649423d39"]
    assert await bed.call("number", "set_value", "airwavy_target", value=5) == [POFF, "4241523d35", PON]
    assert await bed.call("button", "press", "stop") == [POFF]
    assert bed.state("sensor", "airwavy_pump").state == "idle"
    assert bed.state("number", "airwavy_target").state == "3.0"
    # A pump that does not confirm POFF gets no new target.
    await bed.call("number", "set_value", "airwavy_target", value=9)
    bed.bed.write = lambda text, say: None
    monkeypatch.setattr(app, "PUMP_STOP_WAIT", 0.01)
    with pytest.raises(HomeAssistantError, match="did not stop"):
        await bed.call("number", "set_value", "airwavy_target", value=5)
    assert bed.writes == [POFF]


async def test_failed_start_sends_the_pump_stop(bed):
    write = bed.client.write_gatt_char.side_effect

    async def fail(char, data, **kwargs):
        if bytes(data) == wire.PUMP_ON:
            raise ConnectionError
        await write(char, data, **kwargs)

    bed.client.write_gatt_char.side_effect = fail
    with pytest.raises((ConnectionError, HomeAssistantError)):
        await bed.call("number", "set_value", "airwavy_target", value=5)
    assert bed.writes[-1] == POFF


@pytest.mark.parametrize("lost", (wire.PUMP_ON, wire.PUMP_OFF))
async def test_link_lost_during_the_start_or_stop_owes_the_stop(bed, lost):
    if lost == wire.PUMP_OFF:
        bed.notify(wire.NOTIFY, b"PUMPOK")
        assert bed.coordinator.controller.requests_connection_recovery
    write = bed.client.write_gatt_char.side_effect

    async def drop(char, data, **kwargs):
        if bytes(data) == lost:
            bed.client.is_connected = False
            raise ConnectionError
        await write(char, data, **kwargs)

    bed.client.write_gatt_char.side_effect = drop
    with pytest.raises((ConnectionError, HomeAssistantError)):
        await bed.call("number", "set_value", "airwavy_target", value=5)
    assert bed.writes[-1] == lost.hex()
    assert bed.coordinator.controller.requests_connection_recovery
    bed.client.write_gatt_char.side_effect = write
    await bed.coordinator.async_disconnect("test")
    for expected in ([POFF, HELLO], [HELLO]):
        bed.client.is_connected = True
        bed.client.write_gatt_char.reset_mock()
        assert await bed.coordinator.async_connect()
        assert bed.writes == expected
        await bed.coordinator.async_disconnect("test")


async def test_unconfirmed_stop_is_sent_once_more_after_a_drop(bed):
    bed.bed.write = lambda text, say: say("BAR=2") if text == "BTCON" else None
    assert await bed.call("button", "press", "stop") == [POFF]
    controller = bed.coordinator.controller
    assert controller.requests_connection_recovery
    await bed.coordinator.async_disconnect("test")
    bed.client.write_gatt_char.reset_mock()
    assert await bed.coordinator.async_connect()
    assert bed.writes == [POFF, HELLO, POFF]
    assert not bed.coordinator.controller.requests_connection_recovery


async def test_owed_stop_does_not_wait_for_an_answer_to_the_hello(bed, monkeypatch):
    monkeypatch.setattr(app, "HELLO_INTERVAL", 0.01)
    bed.notify(wire.NOTIFY, b"PUMPOK")
    bed.bed.write = lambda text, say: None
    assert await bed.call("button", "press", "stop") == [POFF]
    await bed.coordinator.async_disconnect("test")
    # The mattress takes writes but reports nothing, on every attempt.
    for _ in range(2):
        bed.client.is_connected = True
        bed.client.write_gatt_char.reset_mock()
        assert not await bed.coordinator.async_connect()
        assert bed.writes[:2] == [POFF, HELLO]


async def test_speaker(bed):
    async def call(service, **data):
        return await bed.call("media_player", service, SPEAKER, **data)

    assert await call("turn_off") == ["414f4646"]
    assert bed.state("media_player", SPEAKER).state == "off"
    assert await call("turn_on") == ["414f4e"]
    assert await call("volume_set", volume_level=1.0) == ["564f4c3d3230"]
    assert await call("media_play") == ["55504c4159"]
    assert bed.state("media_player", SPEAKER).state == "playing"
    assert await call("media_next_track") == ["55464f52"]
    assert bed.state("media_player", SPEAKER).attributes["media_title"] == "Example"
    assert await call("media_previous_track") == ["554241434b"]
    assert await call("media_pause") == ["555041555345"]
    assert bed.state("media_player", SPEAKER).state == "paused"
    assert await call("select_source", source="Bluetooth") == ["42544f4e"]
    speaker = bed.state("media_player", SPEAKER)
    assert speaker.attributes["source"] == "Bluetooth" and speaker.state == "on"
    assert "media_title" not in speaker.attributes
    bed.notify(wire.NOTIFY, b"TR=Late")
    await bed.hass.async_block_till_done()
    assert "media_title" not in bed.state("media_player", SPEAKER).attributes
    # The app shows the playback keys for USB only.
    with pytest.raises(ServiceValidationError):
        await call("media_play")
    assert await call("select_source", source="USB") == ["5553424f4e"]
    bed.notify(wire.NOTIFY, b"USBUACC")
    bed.notify(wire.NOTIFY, b"ABTUACC")
    await bed.hass.async_block_till_done()
    assert "media_title" not in bed.state("media_player", SPEAKER).attributes
    for service, data in (("media_play", {}), ("select_source", {"source": "Bluetooth"})):
        with pytest.raises(ServiceValidationError):
            await call(service, **data)
        assert bed.writes == []


@pytest.mark.parametrize("end", ("expire", "stop"))
def test_change_cancelled_before_the_pump_start_still_sends_the_stop(end):
    case = wire_store.load(family="airwavy")["scenarios"]["airwavy"]
    wire_store.require_full(case)
    frames = [row[3] for row in case["commands"][f"lease:{end}"]["writes"]]
    assert frames[-2:] == ["4241523d39", POFF] and PON not in frames
