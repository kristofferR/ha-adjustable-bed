"""FitBed: exact frames, sides, power and limit gates, private data and records."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant.const import EVENT_CALL_SERVICE
from homeassistant.core import Context, callback
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.fitbed.controller import ACTIVITY, MODE, POWER
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import fitbed as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_state import sided
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles import fitbed as app
from custom_components.adjustable_bed.profiles.heka import IO
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import SETUP_PROFILES
from tests.fitbed_vectors import VECTORS
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.mattress_receiver import ADDRESS, answered, connected, script, writes
from tests.test_detection import _make_service_info

FITBED = const.BED_TYPE_FITBED
# The report's own sample rows: seven values, zeros, and the short last row.
ROW = (300, 600, 900, 1200, 100, 200, 500)


def _rows(kind: int, *values: int) -> str:
    first = (kind & 15) - 1
    cells = [*(0,) * first * 7, *values]
    rows = list(wire.pressure_rows(kind >> 4, [*cells, *(0,) * (30 - len(cells))]))
    return rows[first].hex()


BUILDERS: dict[str, Callable[..., bytes]] = {
    "cheakError": lambda: wire.bare(wire.SENSOR_CHECK),
    "checkPingSleepType": lambda: wire.bare(wire.PRESSURE, 8),
    "clearBedData": lambda: wire.bare(wire.ERASE_RECORDS),
    "closeDeepCheck": lambda: wire.bare(wire.DEEP, 0),
    "openDeepCheck": lambda: wire.bare(wire.DEEP, 1),
    "fuZai": lambda: wire.bare(wire.LOAD_CHECK),
    "fuZai2": lambda: wire.bare(wire.LOAD_CHECK, 1),
    "getBedDataAddress": lambda: wire.bare(wire.COUNTS),
    "getBedDeviceVision": lambda: wire.VERSION_REQUEST,
    "getBedMacId": lambda: wire.bare(wire.ADDRESSES),
    "getBedRtcTime": lambda: wire.bare(wire.CLOCK_READ),
    "noMan": lambda: wire.bare(wire.EMPTY_CHECK),
    "queryDeviceMode": lambda: wire.sealed(wire.MODE_STATE),
    "reCheckTidong": lambda: wire.bare(wire.MOVEMENT, 1),
    "reSleepType": lambda: wire.bare(wire.PRESSURE, 255),
    "refuZai": lambda: wire.bare(wire.LOAD_RESULT, 1),
    "renoMan": lambda: wire.bare(wire.EMPTY_RESULT, 1),
    "setInitDeviceModel": lambda: wire.sealed(wire.SENSORS),
    "setRtcTimeToDev": lambda: wire.clock(datetime(2026, 12, 22, 21, 5, 59)),
    "stopGetReportData": lambda: wire.bare(wire.END_RECORDS),
    "wenDu": lambda: wire.bare(wire.TEMPERATURE),
    "setFlatbedModelToDevice": lambda side: wire.sided(wire.FLAT, side),
    "setSuitableModelToDevice": lambda side: wire.sided(wire.ADAPTIVE, side),
    "setIndividuationModelToDevice": lambda a, b, side: wire.sided(wire.CUSTOM, side, a, b),
    "setManualModelToDevice": lambda side, a, b: wire.sided(wire.MANUAL, side, a, b),
    "resFlatbedModelToDevice": lambda side: wire.answer(wire.ZONES, side),
    "ressetManualModelToDevice": lambda side: wire.answer(wire.ZONES, side),
    "resSuitableModelToDevice": lambda side: wire.answer(wire.ADAPTIVE_PROGRESS, side),
    "openOrCloseDevice": lambda on, side: wire.sided(wire.POWER, side, on),
    "getAdjustValueToDevice": lambda side: wire.sided(wire.SPEED, side),
    "setAdjustValueToDevice": lambda side, value: wire.sided(wire.SPEED_SET, side, value),
    "inputPressureToDevice": lambda posture: wire.sealed(wire.PRESSURE, posture),
    "inputSHWToDevice": lambda *values: wire.sealed(wire.BODY, *values),
    "inputChiMaToDevice": lambda *values: wire.sealed(wire.CLOTHING, *values),
    "inputInformationToDevice": lambda a, b, c, d: wire.bedding(a, b, c & 255, d),
    "getBedNumData": lambda index: wire.record_request(wire.OCCUPANCY_RECORDS, index),
    "getBedMoveUpData": lambda index: wire.record_request(wire.MOVEMENT_RECORDS, index),
    "getBedTiyaData": lambda index: wire.record_request(wire.PRESSURE_RECORDS, index),
    "sendCustomInfozishiToDevice": wire.level_pair,
    "sendCustomInfoToDevice": lambda kind: bytes.fromhex(_rows(kind, *ROW)),
    "sendCustomInfoToDevice2": lambda kind: bytes.fromhex(_rows(kind, 300, 255)),
}


@pytest.mark.parametrize(("name", "args", "expected"), VECTORS)
def test_every_frame_the_app_can_send(name, args, expected):
    assert BUILDERS[name](*args).hex() == expected


@pytest.mark.parametrize(
    ("name", "kind"), [("FS1-1234", "single"), ("FL1", "double"), ("FR1x", "double")]
)
async def test_setup_and_discovery(hass, name, kind):
    info = _make_service_info(name=name, service_uuids=[])
    info.advertisement.local_name = name
    assert detect_new_bed(info).bed_type == FITBED
    assert detect_bed_type_detailed(info).bed_type is None
    seed = SETUP_PROFILES[FITBED].seed
    assert seed and seed(hass, {}, info)[const.CONF_PROTOCOL_VARIANT] == kind
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    form = await start_new_bed(flow, "typed", FITBED, ADDRESS)
    assert form["step_id"] == "profile_questions"
    await flow.async_step_profile_questions(
        {const.CONF_PROTOCOL_VARIANT: kind, const.CONF_FITBED_EXTRAS: True}
    )
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_finish_settings({"name": "Bed"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_PROTOCOL_VARIANT] == kind
    assert saved[const.CONF_FITBED_EXTRAS] is True


def test_lowercase_names_are_not_the_app():
    assert app.advertised("fs1-1234") is None and app.advertised(None) is None


async def test_extras_add_the_speed_and_records():
    _, plain = await connected(FITBED, "double")
    _, extra = await connected(FITBED, "double", {const.CONF_FITBED_EXTRAS: True})
    assert {s.key for s in extra.controller_select_specs} - {
        s.key for s in plain.controller_select_specs
    } == {"fitbed_speed"}
    for action in ("read_records", "erase_records"):
        extra.validate_operation(action)
        with pytest.raises(ServiceValidationError):
            plain.validate_operation(action)


async def test_connecting_never_repeats_the_reported_mode():
    """The app sends the mode back after each report. An unattended reconnect must not."""
    co, bed = await connected(FITBED, "double")
    script(co, bed, {"1e1001": "1e10010105000000", "1e1043": "1e1043010509000000"})
    with virtual_clock() as clock:
        await bed.startup(bed.live())
        await bed.pause(bed.live(), 1)
        assert clock.now > 1
    assert [f[:6] for f in writes(co)] == ["0e30bb", "1e1001", "1e1043"]
    state = co.controller_state
    assert state[sided(MODE, "left")] == "adaptive" and state[sided(POWER, "left")] is True
    assert state[sided(MODE, "right")] is None and state[sided(POWER, "right")] is False
    assert state["fitbed_firmware"] == "1.5.9"


@pytest.mark.parametrize(
    ("kind", "side", "byte"),
    [
        ("single", None, 0),
        ("double", None, 2),
        ("double", "left", 0),
        ("double", "right", 1),
        ("double", "both", 2),
    ],
)
async def test_side_byte(kind, side, byte):
    assert supports_single_address_pairing(FITBED, kind) is (kind == "double")
    co, bed = await connected(FITBED, kind)
    with virtual_clock(), bed.side_scope(side):
        await bed.set_mode("flat")
        await bed.set_power(False)
    assert [f[12:14] for f in writes(co)] == [f"0{byte}"] * 2
    halves = {0: ("left",), 1: ("right",), 2: ("left", "right")}[byte]
    assert {k for k, v in co.controller_state.items() if v is False} == {
        sided(POWER, half) for half in halves
    }


async def test_steps_follow_the_mode_and_its_limits():
    co, bed = await connected(FITBED, "single")
    with virtual_clock():
        for prepare in (None, "adaptive", "flat"):
            if prepare:
                await bed.set_mode(prepare)
            co.client.write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError):
                await bed.step("legs_up")
            with pytest.raises(ServiceValidationError):
                await bed.save_posture()
            assert writes(co) == []
        await bed.set_mode("manual")
        co.client.write_gatt_char.reset_mock()
        await bed.step("legs_up")
        # Legs at their firm end, head at its raised end.
        bed.receive(bed.live(), bytes.fromhex("1e3102004800000000"))
        for blocked in ("legs_up", "head_up"):
            with pytest.raises(ServiceValidationError) as err:
                await bed.step(blocked)
            assert err.value.translation_key == "fitbed_limit"
        await bed.step("legs_down")
        await bed.recommend()
        bed.receive(bed.live(), bytes.fromhex("1e3102000001000000"))
        with pytest.raises(ServiceValidationError):
            await bed.recommend()
        await bed.set_mode("custom")
        bed.choose_posture("right_side")
        await bed.step("legs_up")
        await bed.recommend()
        await bed.save_posture()
    assert [f for f in writes(co) if f.startswith("1e30")] == [
        "1e300220330000a300",
        "1e300221330000a400",
        "1e30021e3000009e00",
        "1e3003000400005500",
        "1e3002202300009300",
        "1e30021e2000008e00",
        "1e3003010200005400",
        "1e3003000400005500",
    ]


async def test_nothing_but_power_works_while_off():
    co, bed = await connected(FITBED, "single", {const.CONF_FITBED_EXTRAS: True})
    bed.receive(bed.live(), bytes.fromhex("1e10010500000000"))
    for command in (bed.set_mode("flat"), bed.step("legs_up"), bed.set_speed("fast")):
        with pytest.raises(ServiceValidationError) as err:
            await command
        assert err.value.translation_key == "fitbed_off"
    await bed.set_power(True)
    assert writes(co) == ["1e3000010000004f00"]


@pytest.mark.parametrize(
    ("report", "answer", "activity"),
    [
        ("1e3101000100010000", "1e3101010000015200", {"right": "adjusting"}),
        ("1e3104000000020000", "1e3102010000025400", {"left": "idle", "right": "idle"}),
        ("1e3102660100000000", "1e3102010000025400", {"left": "adjusting", "right": "adjusting"}),
        ("1e3103010000000000", None, {"left": "idle", "right": "idle"}),
        ("1e3103000100000000", None, {"left": "idle", "right": "idle"}),
        ("1e31032d2800000000", None, {}),
        ("1e1015000000", "1e1015010000000000", {}),
        ("1e100605", "1e1006ff0000000000", {}),
    ],
)
async def test_reports_are_answered(report, answer, activity):
    co, bed = await connected(FITBED, "double")
    bed.receive(bed.live(), bytes.fromhex(report))
    await answered(bed)
    assert writes(co) == ([answer] if answer else [])
    assert {
        side: co.controller_state[sided(ACTIVITY, side)]
        for side in ("left", "right")
        if sided(ACTIVITY, side) in co.controller_state
    } == activity


async def test_speed_reads_first_and_retries():
    co, bed = await connected(FITBED, "double", {const.CONF_FITBED_EXTRAS: True})
    replies = iter(((), (), "1e1024"))
    script(co, bed, {"1e1024": lambda _: next(replies), "1e1023": "1e1023"})
    with virtual_clock():
        await bed.set_speed("fast")
    assert writes(co) == ["1e1024000000025400"] * 3 + ["1e1023020000025500"]
    script(co, bed, {})
    co.client.write_gatt_char.reset_mock()
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await bed.set_speed("slow")
    assert writes(co) == ["1e1024000000025400"] * app.SPEED_ATTEMPTS


async def test_self_checks():
    co, bed = await connected(FITBED, "single")
    replies = {
        "1e1013": "1e101310",
        "1e1010": "1e1010001000",
        "1e1014": "1e1014000100",
        "0e2001": "1e1015010010",
    }
    script(co, bed, replies)
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await bed.self_check(load=False, proceed=False)
        assert await bed.self_check(load=False, proceed=True) == {
            "temperature_warning": True,
            "sensor_fault": True,
            "bed_occupied": True,
            "switch_faults": ["second"],
            "motor_drive_fault": True,
        }
        script(co, bed, {"1e101600": "1e1016000100", "1e101601": ()})
        with pytest.raises(ServiceValidationError) as silent:
            await bed.self_check(load=True, proceed=True)
        assert silent.value.translation_key == "heka_reply"
        script(co, bed, {"1e101600": "1e1016000001", "1e101601": "1e1017010000"})
        with pytest.raises(ServiceValidationError) as warned:
            await bed.self_check(load=True, proceed=False)
        assert warned.value.translation_key == "fitbed_load"
        assert await bed.self_check(load=True, proceed=True) == {
            "nobody_on_bed": True,
            "overweight": True,
            "moved": False,
            "torque_fault": True,
        }


async def test_capture_joins_rows_in_any_order_and_reports_failure():
    co, bed = await connected(FITBED, "single")
    values = list(range(1000, 1030))
    raw = b"".join(value.to_bytes(2, "big") for value in values)
    rows = [f"1e10061{i + 1}" + raw[i * 14 : i * 14 + 14].hex() + "0000" for i in range(5)]
    script(co, bed, {"1e1006": (*rows[2:], *rows[:2])})
    with virtual_clock():
        result = await bed.operation("capture_pressure", {"posture": "left_side"})
        assert result == {"pressures": values}
        assert writes(co) == ["1e1006010000003500"]
        for reply in ("1e100620", rows[0], ()):
            script(co, bed, {"1e1006": reply})
            with pytest.raises(ServiceValidationError) as err:
                await bed.operation("capture_pressure", {"posture": "back"})
            assert err.value.translation_key == "fitbed_capture"


@pytest.mark.parametrize("damaged", [False, True])
async def test_an_interrupted_measurement_never_mixes_into_the_next(damaged):
    co, bed = await connected(FITBED, "single")
    first, second = list(range(30)), list(range(500, 530))

    def rows(values):
        raw = b"".join(value.to_bytes(2, "big") for value in values)
        return [f"1e10061{i + 1}" + raw[i * 14 : i * 14 + 14].hex() + "0000" for i in range(5)]

    with virtual_clock() as clock:
        task = asyncio.create_task(bed.operation("capture_pressure", {"posture": "back"}))
        await asyncio.sleep(1)
        if damaged:
            bed.receive(bed.live(), bytes.fromhex("1e10061900000000"))
        else:
            co.cancel_command.set()
        with pytest.raises(ServiceValidationError):
            await task
        co.cancel_command.clear()
        script(co, bed, {"1e100601": tuple(rows(second))})
        task = asyncio.create_task(bed.operation("capture_pressure", {"posture": "left_side"}))
        await asyncio.sleep(1)
        for row in rows(first)[:3]:
            bed.receive(bed.live(), bytes.fromhex(row))
        assert await task == {"pressures": second}
        assert clock.now == pytest.approx(app.CAPTURE_WAIT)


async def test_a_late_report_stays_with_the_side_it_came_from():
    co, bed = await connected(FITBED, "double")
    with virtual_clock():
        with bed.side_scope("left"):
            await bed.set_mode("manual")
            await bed.step("legs_up")
        with bed.side_scope("right"):
            await bed.set_power(False)
        co.client.write_gatt_char.reset_mock()
        bed.receive(bed.live(), bytes.fromhex("1e3102660100000000"))
        await answered(bed)
    assert writes(co) == ["1e3102010000005200"]
    assert co.controller_state[sided(ACTIVITY, "left")] == "adjusting"


async def test_another_position_starts_without_the_last_limits():
    co, bed = await connected(FITBED, "single")
    limit = bytes.fromhex("1e3102004000000000")
    with virtual_clock():
        await bed.set_mode("custom")
        bed.receive(bed.live(), limit)
        with pytest.raises(ServiceValidationError):
            await bed.step("legs_up")
        bed.choose_posture("left_side")
        bed.receive(bed.live(), limit)  # Still about the back position.
        await bed.step("legs_up")
        assert writes(co)[-1] == "1e3002201300008300"
        bed.receive(bed.live(), limit)
        with pytest.raises(ServiceValidationError):
            await bed.step("legs_up")


@pytest.mark.parametrize(
    ("kind", "sides", "expected"),
    [
        ("double", ("left", "right"), {"left": "manual", "right": "flat"}),
        ("double", (None,), {"left": "adaptive", "right": "adaptive"}),
        ("single", (None,), {"left": "adaptive"}),
    ],
)
async def test_an_echo_without_a_side_never_crosses_over(kind, sides, expected):
    co, bed = await connected(FITBED, kind)
    with virtual_clock():
        for side, mode in zip(sides, ("manual", "flat"), strict=False):
            with bed.side_scope(side):
                await bed.set_mode(mode)
        # Late, and about the first of two halves. On a whole bed it is the current mode.
        bed.receive(bed.live(), bytes.fromhex("1e3002" if len(sides) > 1 else "1e3001"))
    shown = {side: co.controller_state.get(sided(MODE, side)) for side in ("left", "right")}
    assert {side: mode for side, mode in shown.items() if mode} == expected


async def test_a_waiting_command_does_not_claim_reports():
    co, bed = await connected(FITBED, "double")
    with virtual_clock():
        with bed.side_scope("left"):
            await bed.set_mode("manual")
        await bed.ble_lock.acquire()
        with bed.side_scope("right"):
            waiting = asyncio.create_task(bed.set_mode("manual"))
            await asyncio.sleep(1)
        bed.receive(bed.live(), bytes.fromhex("1e3102660100000000"))
        bed.ble_lock.release()
        await waiting
        await answered(bed)
    assert co.controller_state[sided(ACTIVITY, "left")] == "adjusting"
    assert sided(ACTIVITY, "right") not in co.controller_state
    assert "1e3102010000005200" in writes(co)


async def test_records_read_each_index_once_and_drop_padding():
    stamp = ((26 << 20) | (12 << 16) | (22 << 11) | (21 << 6) | 5).to_bytes(4, "big").hex()
    co, bed = await connected(FITBED, "double", {const.CONF_FITBED_EXTRAS: True})
    script(
        co,
        bed,
        {
            "1e1007": "1e1007",
            "0e30bd": "0e30bd" + stamp,
            "0e30b0": "0e30b0000400000002",
            "0e30b1": lambda f: f[:10] + (stamp + "85") * 3,
            "0e30b3": lambda f: "0e30b3" + f[8:10] + stamp + "00010002000300040100",
            "0e30ba": "0e30ba",
            "0e30bc": "0e30bc",
        },
    )
    with virtual_clock():
        result = await bed.operation("read_records", {})
    when = "2026-12-22T21:05:00"
    assert result["mattress_clock"] == when
    assert result["occupancy"] == [{"time": when, "mode": 2, "value": 5}] * 4
    assert result["movement"] == []
    assert result["pressure"] == [{"time": when, "values": [1, 2, 3, 4, 256]}] * 2
    sent = writes(co)
    assert [f[:10] for f in sent[3:7]] == ["0e30b10000", "0e30b10003", "0e30b30000", "0e30b30001"]
    # Nothing is erased, and the clock is set after the download.
    assert sent[-2] == "0e30ba000000000000" and sent[-1].startswith("0e30bb")


@pytest.fixture
async def call(hass):
    await async_register_services(hass)
    co, bed = await connected(FITBED, "double", {const.CONF_FITBED_EXTRAS: True})

    async def run(operation, settings=None, *, confirmed=True, context=None):
        with patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(co, "both")], []),
        ):
            return await hass.services.async_call(
                const.DOMAIN,
                "fitbed_mattress",
                {
                    "device_id": "bed",
                    "operation": operation,
                    "confirmed": confirmed,
                    **({"settings": settings} if settings is not None else {}),
                },
                blocking=True,
                return_response=True,
                context=context,
            )

    run.co, run.bed = co, bed
    return run


BODY = {"sex": "female", "height": 200, "weight": 200, "age": 106}


async def test_profile_is_sent_only_when_confirmed_and_stays_private(hass, call):
    script(call.co, call.bed, {f"1e100{n}": f"1e100{n}01" for n in (2, 3, 4)})
    events: list[dict] = []

    @callback
    def listen(event):
        if event.data["service"] == "fitbed_mattress":
            events.append(dict(event.data["service_data"]))

    remove = hass.bus.async_listen(EVENT_CALL_SERVICE, listen)
    with pytest.raises(ServiceValidationError):
        await call("send_profile", {"body": BODY}, confirmed=False)
    with (
        patch.object(hass.auth, "async_get_user", return_value=SimpleNamespace(is_admin=False)),
        pytest.raises(Unauthorized),
    ):
        await call("send_profile", {"body": BODY}, context=Context(user_id="visitor"))
    for wrong in ({}, {"body": {**BODY, "height": 201}}, {"body": BODY, "posture": "back"}):
        with pytest.raises((ServiceValidationError, vol.Invalid)) as err:
            await call("send_profile", wrong)
        assert "201" not in str(err.value)
    assert writes(call.co) == []
    bedding = {
        "pillow_height": "high",
        "pillow_firmness": "soft",
        "mattress_feel": "firm",
        "conditions": ["cervical_spondylosis", "lumbar_pain", "right_rib_pain"],
        "shoulder_preference": "soft",
        "waist_preference": "firm",
    }
    clothing = {"shirt": "l", "trousers": 30}
    result = await call("send_profile", {"body": BODY, "bedding": bedding, "clothing": clothing})
    assert result == {"sent": True}
    assert writes(call.co) == ["1e100200c8c86a2a02", "1e100302009120e4ff", "1e1004041e00005400"]
    script(call.co, call.bed, {"1e1002": "1e100200"})
    with pytest.raises(ServiceValidationError):
        await call("send_profile", {"body": BODY})
    await hass.async_block_till_done()
    remove()
    assert events and all("settings" not in event for event in events)


async def test_upload_sends_five_rows_and_the_pair(call):
    script(call.co, call.bed, {"1e100915": "1e100901", "1e1008": "1e100801"})
    pressures = [*ROW, *(0,) * 21, 300, 255]
    with virtual_clock() as clock:
        await call(
            "upload_pressure", {"posture": "left_side", "pressures": pressures, "levels": [10, 20]}
        )
        assert clock.now == pytest.approx(0.8)
    sent = writes(call.co)
    assert sent[0] == "1e100911012c0258038404b0006400c801f42b00"
    assert sent[4] == "1e100915012c00ff7800"
    # Decimal digits read back as hex, as the app does.
    assert sent[5] == wire.level_pair(1, 0x10, 0x20).hex()
    script(call.co, call.bed, {"1e100905": "1e100900"})
    with virtual_clock(), pytest.raises(ServiceValidationError):
        await call("upload_pressure", {"posture": "back", "pressures": pressures})


async def test_erase_needs_confirmation(call):
    script(call.co, call.bed, {"0e30bc": "0e30bc"})
    with pytest.raises(ServiceValidationError):
        await call("erase_records", confirmed=False)
    assert writes(call.co) == []
    assert await call("erase_records") == {"sent": True}
    assert writes(call.co) == ["0e30bc000000000000"]


async def test_body_and_sleep_frames_stay_out_of_traces_and_captures(hass):
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = MagicMock(is_connected=True)
    _, bed = await connected(FITBED, "single")
    for text in ("1e100201aa3c193001", "1e10061101", "0e30b10000", "1e1007a1b2c3d4e5f6", "0e30b3", "1e1021010001"):
        payload = bytes.fromhex(text)
        assert bed._format_command_trace_payload(payload) is None
        await runner._handle_notification(IO, payload)
        assert runner._notifications[-1].data_hex == REDACTED
    assert bed._format_command_trace_payload(bytes.fromhex("1e3004000000005200")) is not None


async def test_chosen_position_survives_a_reconnect():
    _, bed = await connected(FITBED, "single")
    bed.choose_posture("left_side")
    _, fresh = await connected(FITBED, "single")
    fresh.restore_persisted_app_state(bed.persisted_app_state)
    assert fresh.posture == "left_side"
    fresh.restore_persisted_app_state({"posture": "floating"})
    assert fresh.posture == "left_side"
