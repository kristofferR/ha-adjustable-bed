"""S-Matic: discovery by name, the two scales, both zones and the guarded recalibration."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec import smatic as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.discovery_hints import manifest_matchers
from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.one_link_mattress import Bed
from tests.smatic_vectors import ENDED, FIRMNESS, READS, RECALIBRATE, STARTED
from tests.test_detection import _make_service_info

SMATIC = const.BED_TYPE_SMATIC
CHANNEL = "0000ffe1-0000-1000-8000-00805f9b34fb"
SHOULDER, HIP = "smatic_shoulder_firmness", "smatic_hip_firmness"
RECALIBRATE_BUTTON, CALIBRATING = "smatic_recalibrate", "smatic_calibrating"
READ = "01013200024b00"  # 11 and 16


async def link(bed: Bed, read: str = READ, properties: tuple[str, ...] | None = None) -> None:
    """Connect, or connect again with a new controller and what the last one saved."""
    saved = bed.ctrl.persisted_app_state if hasattr(bed, "ctrl") else None
    await bed.build()
    if saved is not None:
        bed.ctrl.restore_persisted_app_state(saved)
    if properties is not None:
        bed.client.services.get_characteristic(CHANNEL).properties = list(properties)
    bed.client.read_gatt_char.return_value = bytearray.fromhex(read)
    await bed.connect()


async def connected(read: str = READ, **options) -> Bed:
    bed = Bed(SMATIC, "smatic", name="Smatic Bed")
    await link(bed, read, **options)
    return bed


def levels(bed: Bed) -> tuple[float | None, float | None]:
    return bed.number(SHOULDER).native_value, bed.number(HIP).native_value


@pytest.mark.parametrize("name", ["SMATIC-1", "smatic", "My SMatic bed", "C&D 12", "bed c&d"])
def test_a_new_bed_is_asked_about_the_name(name):
    info = _make_service_info(name, service_uuids=[])
    result = detect_new_bed(info)
    assert result.bed_type == SMATIC and result.confidence == 0.3
    # A bed already set up is never questioned over a loose name.
    assert detect_bed_type_detailed(info).bed_type is None


def test_other_names_and_known_beds_keep_their_route():
    assert detect_new_bed(_make_service_info("S-Matic", service_uuids=[])).bed_type is None
    known = _make_service_info("Neuma c&d", service_uuids=["1b7e8251-2877-41c3-b46e-cf057c562023"])
    result = detect_new_bed(known)
    assert result.bed_type == "neuma" and SMATIC not in (result.ambiguous_types or ())


def test_the_short_name_never_starts_discovery():
    prefixes = [str(matcher.get("local_name", "")).lower() for matcher in manifest_matchers()]
    assert not any(prefix.startswith("c&d") for prefix in prefixes)
    assert any(prefix.startswith("sma[tt]") for prefix in prefixes)


async def test_setup_needs_no_questions(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", SMATIC, "AA:BB:CC:DD:EE:FF")
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    assert finish.call_args.args[0][const.CONF_BED_TYPE] == SMATIC


@pytest.mark.parametrize(("read", "expected"), READS.items())
async def test_the_first_read_sets_both_levels(read, expected):
    assert levels(await connected(read)) == expected


def test_a_reading_above_the_scale_is_the_firmest_level():
    assert wire.levels(bytes.fromhex("010164000260")) == (20, 20)


@pytest.mark.parametrize("read", ["", "01", "0101320002"])
async def test_a_mattress_without_levels_has_no_controls(read):
    bed = Bed(SMATIC, "smatic", name="Smatic Bed")
    with pytest.raises(BedNotConnectedError) as err:
        await link(bed, read)
    assert err.value.translation_key == "smatic_levels"
    bed.client.start_notify.assert_not_awaited()


@pytest.mark.parametrize(("wanted", "frame"), FIRMNESS.items())
async def test_every_frame_carries_both_zones(wanted, frame):
    bed = await connected()
    await bed.number(SHOULDER).async_set_native_value(wanted[0])
    await bed.number(HIP).async_set_native_value(wanted[1])
    # The first change keeps the hip level the mattress reported.
    first = bytes((1, 1, wanted[0] - 1, 0, 2, 15, 0)).hex()
    assert bed.writes == [(CHANNEL, first), (CHANNEL, frame)]
    assert levels(bed) == wanted


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("read", "notify", "write"), True),
        (("read", "notify", "write", "write-without-response"), False),
    ],
)
async def test_the_write_type_follows_the_channel(properties, response):
    bed = await connected(properties=properties)
    await bed.number(HIP).async_set_native_value(3)
    assert bed.client.write_gatt_char.await_args.kwargs["response"] is response


async def test_a_written_frame_read_back_keeps_its_level():
    bed = await connected()
    await bed.number(SHOULDER).async_set_native_value(20)
    bed.lose_link()
    assert levels(bed) == (20, 16)
    # The mattress returns the frame itself, whose bytes would decode as 5 and 4.
    await link(bed, "01011300020f00")
    assert levels(bed) == (20, 16)
    # Anything else is its own report, such as a change from the app.
    bed.lose_link()
    await link(bed, "01011300020f0000")
    assert levels(bed) == (5, 4)
    bed.lose_link()
    await link(bed, "01013200024b00")
    assert levels(bed) == (11, 16)


async def test_saved_levels_must_be_valid():
    bed = await connected()
    for sent in ([20], [0, 5], ["20", 5], [21, 1], None):
        bed.ctrl.restore_persisted_app_state({"sent": sent})
        assert bed.ctrl.persisted_app_state == {}


async def test_recalibration_is_confirmed_sent_once_and_blocks_firmness():
    with virtual_clock():
        bed = await connected()
        bed.on_write({(CHANNEL, RECALIBRATE): ((CHANNEL, STARTED),)})
        button = bed.button(RECALIBRATE_BUTTON)
        with pytest.raises(ServiceValidationError) as err:
            await button.async_press()
        assert err.value.translation_key == "smatic_confirm_recalibrate"
        assert bed.writes == []
        await button.async_press_confirmed(True)
        assert bed.flag(CALIBRATING).is_on is True
        # Only this link reports the end, so it stays up until then.
        assert bed.ctrl.requires_persistent_connection
        for blocked in (
            bed.number(SHOULDER).async_set_native_value(5),
            button.async_press_confirmed(True),
        ):
            with pytest.raises(ServiceValidationError) as busy:
                await blocked
            assert busy.value.translation_key == "smatic_calibrating"
        assert bed.writes == [(CHANNEL, RECALIBRATE)]
        for ignored in ("01", "04", STARTED):
            bed.push(CHANNEL, ignored)
        assert bed.flag(CALIBRATING).is_on is True
        bed.client.read_gatt_char.return_value = bytearray.fromhex("01010000020000")
        bed.push(CHANNEL, ENDED)
        await asyncio.sleep(0)
        assert bed.flag(CALIBRATING).is_on is False and levels(bed) == (1, 1)
        assert not bed.ctrl.requires_persistent_connection
        bed.owner.async_execute_controller_inspection.assert_awaited_once()
        await bed.number(HIP).async_set_native_value(20)
        # A repeated report is stale, as in the app.
        bed.push(CHANNEL, ENDED)
        assert bed.writes[1:] == [(CHANNEL, FIRMNESS[1, 20])] and levels(bed) == (1, 20)


@pytest.mark.parametrize("early", ["01", "04"])
async def test_an_early_report_does_not_lift_the_block(early):
    with virtual_clock():
        bed = await connected()
        bed.on_write({(CHANNEL, RECALIBRATE): ((CHANNEL, early),)})
        await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
        assert bed.flag(CALIBRATING).is_on is True
        with pytest.raises(ServiceValidationError):
            await bed.number(HIP).async_set_native_value(5)
        assert bed.writes == [(CHANNEL, RECALIBRATE)]


@pytest.mark.parametrize("background", [True, False])
async def test_the_levels_are_read_again_before_the_next_change(background):
    with virtual_clock():
        bed = await connected()
        if not background:
            bed.owner.async_execute_controller_inspection.side_effect = TimeoutError
        bed.on_write({(CHANNEL, RECALIBRATE): ((CHANNEL, ENDED),)})
        await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
        await asyncio.sleep(0)
        assert levels(bed) == ((11, 16) if background else (1, 1))
        await bed.number(HIP).async_set_native_value(20)
        assert bed.writes[1:] == [(CHANNEL, "01010a00021300")]
        assert bed.client.read_gatt_char.await_count == 2


async def test_a_second_recalibration_hears_the_same_reports_again():
    with virtual_clock():
        bed = await connected()
        bed.on_write({(CHANNEL, RECALIBRATE): ((CHANNEL, ENDED),)})
        for _ in range(2):
            await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
            assert bed.flag(CALIBRATING).is_on is False
        assert bed.writes == [(CHANNEL, RECALIBRATE)] * 2


async def test_a_lost_link_ends_the_recalibration():
    with virtual_clock():
        bed = await connected()
        bed.on_write({(CHANNEL, RECALIBRATE): ((CHANNEL, STARTED),)})
        await bed.number(SHOULDER).async_set_native_value(20)
        await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
        bed.lose_link()
        assert bed.flag(CALIBRATING).is_on is None
        assert bed.ctrl.persisted_app_state == {}
        await link(bed)
        assert bed.flag(CALIBRATING).is_on is False
        await bed.number(SHOULDER).async_set_native_value(5)
        assert bed.writes == [(CHANNEL, "01010400020f00")]


async def test_a_silent_mattress_reports_a_problem_and_stays_blocked():
    with virtual_clock():
        bed = await connected()
        start = asyncio.get_running_loop().time()
        with pytest.raises(HomeAssistantError) as err:
            await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
        assert err.value.translation_key == "smatic_calibration_silent"
        assert asyncio.get_running_loop().time() - start == pytest.approx(5)
        with pytest.raises(ServiceValidationError):
            await bed.number(HIP).async_set_native_value(5)
        assert bed.writes == [(CHANNEL, RECALIBRATE)]
        # Nothing says it runs, so the idle disconnect may end the wait.
        assert not bed.ctrl.requires_persistent_connection
        # A late start holds the link again.
        bed.push(CHANNEL, STARTED)
        assert bed.ctrl.requires_persistent_connection
        bed.owner.resume_disconnect_timer.assert_called_once()


@pytest.mark.parametrize("error", [BleakError, TimeoutError])
async def test_a_failed_recalibration_blocks_until_the_link_ends_and_keeps_the_levels(error):
    bed = await connected()
    await bed.number(SHOULDER).async_set_native_value(20)
    bed.client.write_gatt_char.side_effect = error("NoReply")
    with pytest.raises(error):
        await bed.button(RECALIBRATE_BUTTON).async_press_confirmed(True)
    # It may have arrived all the same.
    with pytest.raises(ServiceValidationError) as busy:
        await bed.number(HIP).async_set_native_value(5)
    assert busy.value.translation_key == "smatic_calibrating"
    bed.lose_link()
    await link(bed, "01011300020f00")
    await bed.number(HIP).async_set_native_value(5)
    assert bed.writes == [(CHANNEL, "01011300020400")]


async def test_only_an_s_matic_receiver_is_accepted():
    for name, layout in (("Neuma 1", "smatic"), ("Smatic Bed", "neuma")):
        bed = Bed(SMATIC, layout, name=name)
        with pytest.raises(BedNotConnectedError) as err:
            await bed.build()
            await bed.connect()
        assert err.value.translation_key == "smatic_receiver"
    # An address in place of the name says nothing about the mattress.
    await Bed(SMATIC, "smatic", name="AA-BB-CC-DD-EE-FF").build()
