"""HEKA selection, link ownership, permission gates, settings and private reports."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Context, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.heka import reports, setup
from custom_components.adjustable_bed.beds.heka.controller import Mattress
from custom_components.adjustable_bed.beds.heka.electric import Electric
from custom_components.adjustable_bed.beds.heka.transport import Link
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, CharacteristicInfo
from custom_components.adjustable_bed.codec import aidi
from custom_components.adjustable_bed.codec import heka as wire
from custom_components.adjustable_bed.codec import heka_report as report
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import heka as app
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_bedtech_services import pair
from tests.test_detection import _make_service_info
from tests.test_generic_services import target

ADDRESS = "AA:BB:CC:DD:EE:FF"


@pytest.mark.parametrize("key", app.CHOICES)
async def test_picker_and_discovery(hass, key):
    model = key.split("_")[0]
    name = model.upper() + "-123456"
    info = _make_service_info(name=name, service_uuids=[app.SERVICE])
    info.advertisement.local_name = name
    result = detect_bed_type_detailed(info)
    assert "heka" in (result.bed_type, *(result.ambiguous_types or []))
    seed = SETUP_PROFILES["heka"].seed
    assert seed and seed(hass, {}, info)[const.CONF_PROTOCOL_VARIANT] == model
    assert seed(hass, {const.CONF_PROTOCOL_VARIANT: key}, info)[const.CONF_PROTOCOL_VARIANT] == key
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", "heka", ADDRESS)
    assert form["step_id"] == "profile_questions"
    form = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: key})
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_PROTOCOL_VARIANT] == key
    assert saved[const.CONF_MOTOR_COUNT] == {"l7": 4, "l5": 3}.get(key, 2)
    assert saved[const.CONF_HAS_MASSAGE] is (key in ("l5", "l7"))
    assert reads_positions(saved) is (key in app.BASES)


def test_scanner_and_identifiers():
    assert app.advertised(" aIr -123 ") == "air"
    assert all(
        app.advertised(n) is None for n in ("l3-123", "AT-1", "S4-1", "AP-1", "HMSoft", "DfuTarg")
    )
    assert app.home_address("aa-bb cc:dd:ee:ff") == "AABBCCDDEEFF"
    assert app.binding_address(" aa：bb:cc-dd ") == "AABBCC-DD"


def receiver(model="al", second=False):
    co, _ = target("heka")
    co.address = "AA:BB:CC:DD:EE:00" if second else ADDRESS
    co.cancel_command = asyncio.Event()
    state = co.controller_state = ControllerState()
    co.handle_controller_state_updates.side_effect = lambda *updates: state.update(
        {update.key: update.value for update in updates}
    )
    co.handle_controller_state_update.side_effect = state.__setitem__
    co.client = MagicMock(address=co.address, is_connected=True)
    co.client.write_gatt_char = AsyncMock()
    bed = Mattress(SimpleNamespace(coordinator=co), app.Mattress(model, second))
    co.capability_controller = co.controller = bed
    bed.firmware = app.Firmware(48, 7, 5)
    bed.activation = 1
    bed._link = Link(
        co.client, MagicMock(uuid=app.IO, properties=["notify", "write"]), lambda: True, ready=True
    )

    async def execute(command, **kwargs):
        await command(bed)

    co.async_execute_controller_command = AsyncMock(side_effect=execute)
    return co, bed


@pytest.fixture
async def resolve(hass):
    await async_register_services(hass)
    with patch("custom_components.adjustable_bed.services._resolve_sided_targets") as resolve:
        yield resolve


async def call(hass, operation, settings=None, *, confirmed=True, context=None):
    return await hass.services.async_call(
        const.DOMAIN,
        "heka_mattress",
        {
            "device_id": "bed",
            "operation": operation,
            "settings": settings or {},
            "confirmed": confirmed,
        },
        blocking=True,
        return_response=True,
        context=context,
    )


async def test_permissions_and_erase(hass, resolve):
    co, _ = receiver()
    resolve.return_value = ([(co, "both")], [])
    for flag in (False, "true", 1):
        with pytest.raises((ServiceValidationError, vol.Invalid)):
            await call(hass, "clear_report", confirmed=flag)
    with pytest.raises(ServiceValidationError):
        await call(hass, "monitor")
    with pytest.raises(ServiceValidationError):
        await call(hass, "clear_report", {"samples": 1})
    with (
        patch.object(hass.auth, "async_get_user", return_value=SimpleNamespace(is_admin=False)),
        pytest.raises(Unauthorized),
    ):
        await call(hass, "clear_report", context=Context(user_id="visitor"))
    resolve.assert_not_called()
    assert await call(hass, "clear_report") == {"primary": {"sent": True}}
    co.async_execute_controller_command.assert_awaited_once()
    assert co.client.write_gatt_char.await_args.args[1] == bytes.fromhex("eaea0505")


def select_pair(resolve, first, second):
    parent = pair(first, second)
    parent.connection_mode = "concurrent"

    async def both(command, **kwargs):
        await asyncio.gather(
            *(co.async_execute_controller_command(command) for co in (first, second))
        )

    parent.async_execute_controller_command.side_effect = both
    resolve.return_value = ([(parent, "both")], [])


@pytest.mark.parametrize("primary,other", [("al", "ar"), ("ar", "al"), ("as", "am")])
async def test_pair_checks_both_then_sends_matching_profile(hass, resolve, primary, other):
    first, a = receiver(primary)
    second, b = receiver(other, True)
    select_pair(resolve, first, second)
    options = {"scene": "home", "left": [170, 65, 48]}
    with pytest.raises(ServiceValidationError):
        await call(hass, "scene", options)
    assert not first.client.write_gatt_char.called and not second.client.write_gatt_char.called

    def reply(controller):
        def write(_, data, **kwargs):
            controller.receive(
                controller.live(), data[:3] + (data[4:7] if data[:3] == wire.PROFILE else b"")
            )

        return write

    first.client.write_gatt_char.side_effect = reply(a)
    second.client.write_gatt_char.side_effect = reply(b)
    assert await call(hass, "scene", {**options, "right": [182, 80, 51]}) == {
        "primary": {"sent": True},
        "secondary": {"sent": True},
    }
    frames = [co.client.write_gatt_char.await_args.args[1].hex() for co in (first, second)]
    expected = ["8e5a5401aa41300258", "8e5a5401b650330276"]
    assert frames == (expected if primary == "al" else expected[::-1])


async def test_session_and_interruption():
    co, bed = receiver()
    link = bed.live()
    wait = asyncio.create_task(bed.wait(link, lambda data: True, 120))
    await asyncio.sleep(0)
    co.cancel_command.set()
    with pytest.raises(ServiceValidationError) as err:
        await asyncio.wait_for(wait, 1)
    assert err.value.translation_key == "heka_cancelled"
    co.client = MagicMock(address=ADDRESS, is_connected=True)
    assert not bed.owns(link)


def test_firmware_thresholds_and_sides():
    assert not app.Firmware(48, 7, 4).binding and app.Firmware(48, 7, 5).binding
    assert not app.Firmware(48, 6, 8).waist and app.Firmware(48, 6, 9).waist
    assert app.Firmware(48, 1, 10).minor == 110
    assert not app.Firmware(13, 5, 0).eligible(41)
    assert app.Firmware(14, 4, 1).eligible(41)
    assert not app.Firmware(14, 4, 4).eligible(45)
    assert app.Firmware(14, 4, 5).eligible(45)
    assert app.Firmware(0, 3, 3).temperature("am")
    assert not app.Firmware(10, 6, 9).temperature("al")
    assert app.Firmware(14, 5, 6).mode("al", 0) == (False, 0)
    assert app.Firmware(14, 5, 6).mode("am", 0) == (False, 1)
    assert app.Firmware(14, 5, 6).mode("as", 0) == (True, 1)
    assert app.Firmware(14, 5, 7).mode("al", 0) == (True, 1)
    assert app.Firmware(31, 0, 0).mode("ar", 1) == (True, 0)
    _, bed = receiver("am")
    bed.receive(bed.live(), wire.WORK + b"\1\0")
    assert not bed.work
    bed.receive(bed.live(), wire.ACTIVATION + b"\3")
    assert not bed.can_work() and not bed.supports_clock_sync
    _, ordinary = receiver()
    ordinary.receive(ordinary.live(), wire.ACTIVATION + b"\3")
    ordinary.receive(ordinary.live(), wire.WORK + b"\0")
    assert not ordinary.work


def test_children_and_pressure():
    assert setup.child_profile(2026, 2019, "female", 125, 24).hex() == "8e5a207d18070001a4"
    assert setup.child_profile(2026, 1990, "female", 170, 65)[5] == 19
    assert setup.child_profile(2026, 1990, "male", 170, 65)[5] == 21
    with pytest.raises(ServiceValidationError):
        setup.child_profile(2026, 2019, "female", 125, 100)
    assert wire.weights(bytes.fromhex("009fffa000ffff000100020003")) == (40959, -24576, -1, 1, 2, 3)
    assert wire.pressure(bytes.fromhex("01ffff7fff")) == (-1, 32767)
    assert wire.pressure(bytes(range(16))) == tuple(range(1, 16))


async def test_raw_capture_and_command_trace(hass):
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    client = MagicMock(is_connected=True)
    runner._client = client
    _, bed = receiver()
    for data in (
        "8e5a5401aa41300258",
        "0e2005010000000034",
        "eaea0602010203040c04",
        "eeee0302010203040c04",
    ):
        payload = bytes.fromhex(data)
        await runner._handle_notification(app.IO, payload)
        assert runner._notifications[-1].data_hex == REDACTED
        assert not any(runner._notification_payloads[app.IO][-1])
        assert bed._format_command_trace_payload(payload) is None

        client.read_gatt_char = AsyncMock(return_value=bytearray(payload))
        info = CharacteristicInfo(uuid=app.IO, handle=3, properties=["read"])
        await runner._read_characteristic(MagicMock(), info, client)
        assert info.read_result == {"hex": REDACTED, "length": len(payload), "ascii_preview": None}


async def test_paged_report_wrap_and_retry():
    _, bed = receiver()
    bed.clock_anomaly = True
    with pytest.raises(ServiceValidationError):
        await reports.read(bed, bed.live(), False)
    bed.request = AsyncMock(
        side_effect=[
            report.frame(3, 16, 0, 2, 0, 0, 0, 32, 0),
            b"\xea\xea\x04\x00",
            report.frame(4, *bytes.fromhex("00a01040901a"), *([255] * 10)),
            report.frame(4, *bytes.fromhex("901a00a01040"), *([255] * 10)),
        ]
    )
    rows = await reports.read(bed, bed.live(), True)
    assert [
        (row.year, row.month, row.day, row.hour, row.minute, row.start, row.status) for row in rows
    ] == [(2026, 1, 8, 0, 32, True, 0), (2026, 1, 8, 4, 1, True, 2)]
    assert [c.args[1].hex() for c in bed.request.await_args_list] == [
        "eaea0303",
        "eaea04100014",
        "eaea04100014",
        "eaea04000004",
    ]


@pytest.mark.parametrize("model", ["l5", "l7"])
async def test_base_stop_ends_massage_without_resetting_preferences_on_restart(model):
    co, mattress = receiver()
    bed = Electric(co, model)
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    write = co.client.write_gatt_char
    with virtual_clock():
        await bed.set_level("back", 3)
        await bed.set_massage_timer(10)
        await bed.set_massage_timer(20)
        assert write.await_args.args[1] == aidi.massage(3, 1, 2, 1)
        expiry = bed._expiry
        assert expiry is not None
        write.side_effect = [None, RuntimeError("Zero strengths failed")]
        with pytest.raises(RuntimeError, match="Zero strengths failed"):
            await bed.stop_all()
        assert bed.timer == 1 and bed._expiry is expiry
        write.side_effect = None
        await bed.stop_all()
        assert write.await_args.args[1] == aidi.massage(0, 0, 2, 1)
        await asyncio.sleep(0)  # Let the virtual expiry task process cancellation.
        assert bed.timer == -1 and expiry.cancelled()
        co.handle_controller_state_update.assert_any_call(MASSAGE_TIMER_MINUTES, 0)
        write.reset_mock()
        await bed.set_level("back", 2)
        write.assert_not_awaited()


async def test_only_a_timer_that_runs_out_resets_the_massage_levels():
    co, _ = receiver()

    def connect() -> Electric:
        _, other = receiver()
        bed = Electric(co, "l7")
        co.controller = co.capability_controller = bed
        bed._link = other.live()
        co.client = bed._link.client
        return bed

    bed = connect()
    chosen = {"back": 3, "legs": 0, "frequency": 4}
    with virtual_clock():
        for zone, level in chosen.items():
            await bed.set_level(zone, level)
        for end in (bed.massage_off, bed.stop_all, bed.preset_flat):
            await bed.set_massage_timer(10)
            await end()
            bed.receive(bed.live(), bytes((*bytes(6), 0x1C, *bytes(13))))
            assert bed.levels == chosen
        bed.on_disconnect()
        bed = connect()
        assert bed.levels == chosen

        # A new strength starts the ten minutes again, a new frequency does not.
        await bed.set_massage_timer(10)
        await asyncio.sleep(300)
        await bed.set_level("back", 2)
        await asyncio.sleep(299)
        await bed.set_level("frequency", 1)
        await asyncio.sleep(302)
        assert bed.timer == -1
        assert bed.levels == {"back": 1, "legs": 1, "frequency": 2}


@pytest.mark.parametrize(
    ("motor", "position", "sent"),
    [("back", 60, 58), ("head", 45, 43), ("lumbar", 40, 38), ("lumbar", 45, 45), ("legs", 40, 40)],
)
async def test_a_motor_stops_two_degrees_short_of_its_end(motor: str, position: int, sent: int):
    co, mattress = receiver()
    bed = Electric(co, "l7")
    bed._link = mattress._link
    bed.pause = AsyncMock(side_effect=lambda *_: bed._settled.add(motor))
    await bed.set_motor_position(motor, position)
    frames = [call.args[1] for call in co.client.write_gatt_char.await_args_list]
    assert aidi.target(app.AXES[motor][0], app.SPEED, sent) in frames


async def test_a_massage_the_bed_started_ends_on_screen_even_if_stop_came_meanwhile():
    co, mattress = receiver()
    bed = Electric(co, "l5")
    co.controller = co.capability_controller = bed
    bed._link = mattress._link

    async def write(_char, data, **_kwargs):
        if data == aidi.massage(1, 1, 2, 1):
            co.cancel_command.set()

    co.client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await bed.set_massage_timer(20)
        assert bed.timer == 1
        await asyncio.sleep(20 * 60 + 1)
        assert bed.timer == -1
    co.handle_controller_state_update.assert_any_call(MASSAGE_TIMER_MINUTES, 0)


async def test_a_timer_write_that_ends_after_the_link_was_lost_starts_no_timer():
    co, mattress = receiver()
    bed = Electric(co, "l5")
    co.controller = co.capability_controller = bed
    bed._link = mattress._link

    async def write(_char, data, **_kwargs):
        if data == aidi.massage(1, 1, 2, 1):
            bed.on_disconnect()

    co.client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await bed.set_massage_timer(20)
    assert bed.timer == -1


@pytest.mark.parametrize(("model", "program", "failure"), [("l5", "Memory", 1), ("l7", "Reading", 2)])
async def test_program_retires_timer_only_after_zero_strengths(model, program, failure):
    co, mattress = receiver()
    bed = Electric(co, model)
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    write = co.client.write_gatt_char
    with virtual_clock():
        await bed.set_massage_timer(20)
        expiry = bed._expiry
        assert expiry is not None
        co.handle_controller_state_update.reset_mock()
        write.side_effect = [None] * (failure - 1) + [RuntimeError("Stop failed")]
        with pytest.raises(RuntimeError, match="Stop failed"):
            await bed.program(program)
        assert bed.timer == 1 and bed._expiry is expiry and not expiry.cancelled()
        co.handle_controller_state_update.assert_not_called()
        write.side_effect = None
        await bed.set_level("back", 3)
        assert write.await_args.args[1] == aidi.massage_level("back", 3)

        write.reset_mock()
        await bed.program(program)
        assert write.await_args_list[1].args[1] == aidi.massage(0, 0, 2, -1)
        assert bed.timer == -1 and expiry.cancelled()
        assert bed.levels["back"] == 3
        co.handle_controller_state_update.assert_called_once_with(MASSAGE_TIMER_MINUTES, 0)


@pytest.mark.parametrize(
    ("model", "program", "frequency"),
    [("l5", "Relax", 1), ("l7", "Leisure", 1), ("l7", "Health", 2)],
)
async def test_program_starts_its_own_massage_and_keeps_the_owners_levels(model, program, frequency):
    co, mattress = receiver()
    bed = Electric(co, model)
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    write = co.client.write_gatt_char
    with virtual_clock():
        await bed.set_level("back", 3)
        await bed.set_level("legs", 0)
        await bed.set_level("frequency", 4)
        await bed.program(program)
        assert write.await_args_list[2].args[1] == aidi.massage(1, 1, frequency, 0)
        assert bed.timer == 0 and bed._expiry is not None
        assert bed.levels == {"back": 3, "legs": 0, "frequency": 4}
        updates = co.handle_controller_state_updates.call_args.args
        assert {update.key: update.value for update in updates} == {MASSAGE_TIMER_MINUTES: 10}
        await bed.set_level("back", 2)
        assert write.await_args.args[1] == aidi.massage_level("back", 2)
        await asyncio.sleep(601)
        assert bed.timer == -1
        assert bed.levels == {"back": 2, "legs": 0, "frequency": 4}


async def test_moving_a_motor_after_a_program_with_massage_stops_first():
    co, mattress = receiver()
    bed = Electric(co, "l5")
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    write = co.client.write_gatt_char
    with virtual_clock():
        await bed.set_level("frequency", 3)
        await bed.program("Relax")
        write.reset_mock()
        with pytest.raises(ServiceValidationError):  # This bed never reports its angle.
            await bed.set_motor_position("back", 30)
        assert [c.args[1] for c in write.await_args_list[:3]] == [
            aidi.fixed("stop"),
            aidi.massage(0, 0, 3, -1),
            aidi.target(app.AXES["back"][0], app.SPEED, 30),
        ]
        assert bed.timer == -1


async def test_program_disconnect_discards_countdown_before_reconnecting():
    co, mattress = receiver()
    bed = Electric(co, "l7")
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    with virtual_clock():
        await bed.program("Relax")
        expiry = bed._expiry
        assert expiry is not None
        co.handle_controller_state_update.reset_mock()
        bed.on_disconnect()
        await asyncio.sleep(0)
        assert bed.timer == -1 and expiry.cancelled()
        co.handle_controller_state_update.assert_called_once_with(MASSAGE_TIMER_MINUTES, 0)

        _, other = receiver()
        bed._link = other.live()
        co.client = bed._link.client
        await bed.startup(bed.live())
        co.client.write_gatt_char.reset_mock()
        await bed.set_level("back", 2)
        co.client.write_gatt_char.assert_not_awaited()


async def test_failed_program_massage_start_keeps_preferences_and_timer_off():
    co, mattress = receiver()
    bed = Electric(co, "l5")
    co.controller = co.capability_controller = bed
    bed._link = mattress._link
    with virtual_clock():
        await bed.set_level("back", 3)
        co.client.write_gatt_char.side_effect = [None, None, RuntimeError("Start failed"), None, None]
        with pytest.raises(RuntimeError, match="Start failed"):
            await bed.program("Relax")
        assert bed.timer == -1 and bed._expiry is None
        assert bed.levels["back"] == 3
        co.handle_controller_state_updates.assert_not_called()


def test_samples_and_base_notifications():
    assert report.sample(bytes.fromhex("eaea0602010203040c04")) == (0x4030201, 12, 4)
    assert report.sample(bytes.fromhex("eaea0602010203041104")) is None
    assert report.sample(bytes.fromhex("eeee0302010203040c04")) is None
    assert report.sample(bytes.fromhex("eeee0302010203040c040d")) == (0x4030201, 12, 4)
    data = bytes(6) + bytes([24, 0, 0, 7, 14, 21, 28, 53, 53, 0, 0, 0, 0, 0])
    assert aidi.heka_positions(data, app.BASES["l5"]) == {
        "lumbar": (7, True),
        "back": (14, True),
        "legs": (21, False),
    }
    assert aidi.heka_positions(data, app.BASES["l7"])["lumbar"] == (28, False)


async def test_occupied_activation_never_levels():
    co, bed = receiver()
    bed.pause = AsyncMock()

    def write(_, payload, **kwargs):
        if payload.startswith(wire.OCCUPANCY):
            bed.receive(bed.live(), wire.OCCUPANCY + b"\0")
            # A second notification arrives after the empty reply, before the delayed write.
            asyncio.get_running_loop().call_soon(bed.receive, bed.live(), wire.PRESENCE + b"\1")

    co.client.write_gatt_char.side_effect = write
    with pytest.raises(ServiceValidationError) as err:
        await bed.operation("activate", {"scene": "display"})
    assert err.value.translation_key == "heka_occupied"
    assert [c.args[1].hex() for c in co.client.write_gatt_char.await_args_list] == [
        "8e5a61000000000149",
        "8e5a27010000000110",
        "8e5a4502000000012f",
    ]


async def test_study_declines_adjustment_and_closes_upload():
    co, bed = receiver()
    bed.pause = AsyncMock()

    def write(_, payload, **kwargs):
        head = payload[:3]
        if head == wire.UPLOAD and payload[3]:
            bed.receive(bed.live(), wire.UPLOAD + b"\1")
        elif head == wire.LEVEL:
            bed.receive(bed.live(), wire.LEVEL_DONE)
        elif head == wire.POSTURE:
            bed.receive(bed.live(), wire.ADJUSTING + bytes(6))

    co.client.write_gatt_char.side_effect = write
    with (
        patch("custom_components.adjustable_bed.beds.heka.setup.asyncio.sleep", new=AsyncMock()),
        pytest.raises(ServiceValidationError) as err,
    ):
        await bed.operation("study", {"study_side": 1})
    assert err.value.translation_key == "heka_posture"
    sent = [c.args[1] for c in co.client.write_gatt_char.await_args_list]
    assert sent[-1].hex() == "1e100a00010100003a"
    assert all(data[:3] != wire.CONFIRM for data in sent)


async def test_monitor_stops_after_enable_failure_only():
    co, bed = receiver()
    bed.wait = AsyncMock(side_effect=[report.frame(2, 1), TimeoutError(), report.frame(6, 0)])
    with pytest.raises(TimeoutError):
        await reports.monitor(bed, bed.live(), 1)
    assert [c.args[1] for c in co.client.write_gatt_char.await_args_list][1:] == [
        report.frame(6, 1),
        report.frame(6, 0),
    ]
    co.client.write_gatt_char.reset_mock()
    bed.wait = AsyncMock(return_value=report.frame(2, 0))
    with pytest.raises(ServiceValidationError):
        await reports.monitor(bed, bed.live(), 1)
    assert co.client.write_gatt_char.await_count == 1


async def test_settings_length_and_serial_matching():
    _, bed = receiver()
    bed.send = AsyncMock()

    async def reply(link, match, timeout):
        assert not match(wire.PROFILE + b"\1\2")
        assert match(wire.PROFILE + b"\1\2\3")
        return wire.PROFILE + b"\1\2\3"

    bed.wait = reply
    await setup.settings(bed, bed.live(), "profile", {"left": [170, 65, 48]}, paired=False)

    async def serial_reply(link, match, timeout):
        assert match(wire.PROFILE)
        return wire.PROFILE

    bed.wait = serial_reply
    await setup.settings(
        bed, bed.live(), "profile", {"left": [170, 65, 48]}, paired=False, serial=True
    )


async def test_private_profiles_are_absent_from_recordable_events(hass, resolve):
    co, bed = receiver()
    resolve.return_value = ([(co, "both")], [])
    events = []

    @callback
    def listen(event):
        if event.data["service"] == "heka_mattress":
            events.append(dict(event.data["service_data"]))

    remove = hass.bus.async_listen(EVENT_CALL_SERVICE, listen)
    try:
        co.client.write_gatt_char.side_effect = lambda *_args, **_kwargs: bed.receive(
            bed.live(), wire.PROFILE + b"\1\2\3"
        )
        await call(hass, "profile", {"left": [170, 65, 48]})
        assert co.client.write_gatt_char.await_args.args[1].hex() == "8e5a5401aa41300258"
        with (
            patch.object(hass.auth, "async_get_user", return_value=SimpleNamespace(is_admin=False)),
            pytest.raises(Unauthorized),
        ):
            await call(
                hass,
                "scene",
                {
                    "scene": "home",
                    "child": {
                        "birth_year": 2019,
                        "gender": "female",
                        "height": 125,
                        "weight": 24,
                    },
                },
                context=Context(user_id="visitor"),
            )
        await hass.async_block_till_done()
    finally:
        remove()
    assert len(events) == 2
    assert all(set(event) == {"device_id", "operation", "confirmed"} for event in events)


@pytest.mark.parametrize("variant", ("l3", "l5", "l7"))
async def test_position_preflight_uses_actual_sliders(hass, resolve, variant):
    from custom_components.adjustable_bed.services import _position_config

    co, _ = target("heka")
    co.entry.data = {
        "bed_type": "heka",
        "motor_count": len(app.BASES[variant]),
        "protocol_variant": variant,
    }
    co.disable_angle_sensing = False
    co.controller = co.capability_controller = bed = Electric(co, variant)
    resolve.return_value = ([(co, "both")], [])
    for spec in bed.position_number_specs:
        assert (
            _position_config(co, bed, spec.position_key, spec.native_max_value)["position_key"]
            == spec.position_key
        )
    for motor, value in (
        ("back", 61),
        ("legs", 41),
        ("head", 46 if variant == "l7" else 5),
        ("feet", 1),
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                const.DOMAIN,
                "set_positions",
                {
                    "device_id": "bed",
                    "positions": [
                        {"motor": "legs" if motor == "back" else "back", "position": 10},
                        {"motor": motor, "position": value},
                    ],
                },
                blocking=True,
            )
    co.async_seek_position.assert_not_awaited()


async def test_unlock_reads_each_tab_and_reloads_unknown_before_toggle():
    co, bed = receiver("am")
    bed.pause = AsyncMock()
    bed.receive(bed.live(), wire.ACTIVATION + b"\3")

    def reply(_, data, **kwargs):
        if data.startswith(wire.ACTIVATION):
            bed.receive(bed.live(), wire.ACTIVATION + b"\1")
        else:
            bed.receive(bed.live(), wire.WORK + bytes([data[4] if data[3] else 0]))

    co.client.write_gatt_char.side_effect = reply
    await bed.operation("unlock", {})
    assert bed.work == {0: False, 1: False}
    bed.work.clear()
    await bed.set_work(0, True)
    assert bed.work == {0: True}
    assert [c.args[1].hex() for c in co.client.write_gatt_char.await_args_list] == [
        "8e5a4501000000012e",
        "8e5a4c000100000135",
        "8e5a4c000000000134",
        "8e5a4c000100000135",
        "8e5a4c010101000137",
    ]


async def test_ac_primary_selects_serial_on_both_links_before_v7(hass, resolve):
    first, a = receiver("ac")
    second, b = receiver("ar", True)
    select_pair(resolve, first, second)

    def respond(controller):
        def write(_, data, **kwargs):
            controller.receive(controller.live(), data[:3] + b"\1")

        return write

    for bed, co in ((a, first), (b, second)):
        bed.firmware = app.Firmware(27, 5, 6)
        co.client.write_gatt_char.side_effect = respond(bed)
    with patch.object(setup, "_level", AsyncMock(return_value={})):
        await call(
            hass,
            "prepare",
            {
                "scene": "home",
                "child": {"height": 170, "weight": 65, "birth_year": 2000, "gender": "female"},
                "left": [170, 65, 48],
            },
        )
    assert [c.args[1].hex() for c in first.client.write_gatt_char.await_args_list] == [
        "8e5a5301010000013d",
        "8e5a20aa4113000206",
    ]
    assert [c.args[1].hex() for c in second.client.write_gatt_char.await_args_list] == [
        "8e5a5301010000013d",
        "8e5a5401aa41300258",
    ]


async def test_occupied_at_level_deadline_cannot_fall_through():
    _, bed = receiver()
    bed.pause = AsyncMock()
    link = bed.live()

    async def reply(*args):
        if link.occupied:
            pytest.fail("Unexpected additional wait")
        if bed.wait.await_count == 1:
            return wire.OCCUPANCY + b"\0"
        # The acceptance reply and occupied push arrive in the same loop turn.
        bed.receive(link, wire.PRESENCE + b"\1")
        return wire.LEVEL

    bed.wait = AsyncMock(side_effect=reply)
    with patch.object(setup, "asyncio") as clock:
        clock.get_running_loop.return_value.time.side_effect = [0, 0.2, 0.2, 0.4, 0.41, 120]
        with pytest.raises(ServiceValidationError) as err:
            await setup._level(bed, link, calibrate=False, v7=False)
    assert err.value.translation_key == "heka_occupied"


@pytest.mark.parametrize("when", ("paired_wait", "start"))
async def test_occupancy_after_level_aborts_before_work(when):
    co, bed = receiver()
    _, other = receiver("ar", True)
    bed.pause = AsyncMock()
    ready = AsyncMock()

    def occupy():
        other.receive(other.live(), wire.PRESENCE + b"\1")

    def write(_, data, **kwargs):
        if data.startswith(wire.ACTIVATION + b"\1"):
            bed.receive(bed.live(), wire.ACTIVATION + b"\1")
            occupy()

    if when == "paired_wait":
        ready.wait.side_effect = occupy
    co.client.write_gatt_char.side_effect = write
    with (
        patch.object(setup, "_level", AsyncMock(return_value={})),
        pytest.raises(ServiceValidationError) as err,
    ):
        await bed.operation(
            "activate", {}, paired=True, v7=False, ready=ready, links=(bed.live(), other.live())
        )
    assert err.value.translation_key == "heka_occupied"
    frames = [c.args[1] for c in co.client.write_gatt_char.await_args_list]
    expected = [] if when == "paired_wait" else [wire.frame(wire.ACTIVATION, 1)]
    assert frames == [*expected, wire.frame(wire.ACTIVATION, 2)]


async def test_resume_refreshes_both_tabs_before_switching_off():
    co, bed = receiver("am")
    bed.pause = AsyncMock()
    bed.work = {0: False, 1: False}
    states = [False, False]

    def write(_, data, **kwargs):
        if data.startswith(wire.WORK):
            if data[3]:
                side = data[5]
                if data[4]:
                    assert 1 - side not in bed.work
                states[side] = bool(data[4])
            else:
                side = data[4]
            bed.receive(bed.live(), wire.WORK + bytes([states[side]]))

    co.client.write_gatt_char.side_effect = write
    await bed.operation("resume", {})
    assert bed.work == {0: True, 1: True}
    await bed.set_work(1, False)
    assert states == [False, True]


async def test_capture_receives_only_live_notifications_without_logging_private_data(caplog):
    co, bed = receiver()
    link = bed.live()
    link.ready = False
    co.client.start_notify = AsyncMock()
    captured = MagicMock()
    bed.set_raw_notify_callback(captured)
    await bed.start_notify()
    notify = co.client.start_notify.await_args.args[1]
    data = report.frame(report.STREAM, 1, 2, 3)
    with caplog.at_level("DEBUG", logger="custom_components.adjustable_bed.beds.base"):
        notify(SimpleNamespace(handle=-1), bytearray(data))
        notify(link.char, bytearray(data))
        co.client.is_connected = False
        notify(link.char, bytearray(data))
    captured.assert_called_once_with(app.IO, data)
    assert data.hex() not in caplog.text


@pytest.mark.parametrize(
    ("year", "month", "day", "valid"),
    [(2026, 2, 29, False), (2028, 2, 29, True), (2028, 2, 30, False), (2029, 4, 31, False)],
)
def test_report_date_controls_continuation_across_pages(year, month, day, valid):
    records = report.Records()
    assert records.decode(bytes.fromhex("00840000"))  # January 1, 2026
    header = ((year - 2026) << 27 | month << 23 | day << 18).to_bytes(4)
    expected = [report.Record(year, month, day, 0, 0, 0, False)] if valid else []
    assert records.decode(header) == expected
    assert records.decode(b"\x80\x00") == expected
