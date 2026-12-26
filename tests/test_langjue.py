"""Frozen P1 frames and Langjue Home Assistant admission and STOP behavior."""

from __future__ import annotations

import asyncio
import json
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager, nullcontext
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds import langjue as runtime
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import langjue as codec
from custom_components.adjustable_bed.codec.langjue import Op
from custom_components.adjustable_bed.command_scheduler import HoldLease, check_first_frame
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_LANGJUE,
    BED_TYPE_LIMOSS_REMOTE,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PAIR_ID,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import bed_type_choice, detect_bed_type_detailed
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
    PairedSideProxy,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import langjue as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests.form_helpers import NEW_BED_ROUTES, form_fields, options_of, start_new_bed, suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _patch_gate
from tests.test_detection import _make_service_info

VECTORS = json.loads((Path(__file__).parent / "fixtures/langjue_vectors.json").read_text())
WIRE = {row["id"]: bytes.fromhex(row["bytes"]) for row in VECTORS["writes"]}
ALYA_VECTORS = json.loads((Path(__file__).parent / "fixtures/langjue_alya_vectors.json").read_text())
ALYA_WIRE = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in ALYA_VECTORS}
ADDRESS = "AA:BB:CC:DD:EE:76"
ALARM = bytes.fromhex("5500000032080001010300080000")


@pytest.mark.parametrize("code", ["5515", "0104", "A206"])
def test_catalog_code_from_bluetooth_name(code):
    assert app.model_from_name(f"Smartbed{code}000031") == code


def test_frozen_writes():
    actual = (
        codec.handshake(),
        codec.frame(Op.VERSION),
        codec.frame(Op.READ_LIGHT, 8),
        codec.motion(2, 0, up=True),
        codec.motion(2, 0),
        codec.motion(2, 1, up=True),
        codec.motion(2, 1),
        codec.motion(2),
        codec.preset(app.PRESETS["flat"]),
        codec.preset(app.PRESETS["zero_g"]),
        codec.preset(app.MEMORY_MODES[0]),
        codec.preset(app.MEMORY_MODES[2], save=True),
        codec.light(True),
        codec.light(False),
        codec.massage_level(1, 1),
        codec.frame(Op.READ_ALARM, 1, b"\x00"),
        codec.clock(datetime(2026, 1, 2, 7, 8, 9)),
        codec.alarm(app.ALARM_ACTIONS["flat"], (), 8, 0),
        codec.alarm(app.ALARM_ACTIONS["zero_g"], (0, 6), 6, 30),
        codec.frame(Op.MASSAGE_TIMER, 2, bytes((0, app.MASSAGE_TIMERS[20]))),
        codec.frame(Op.MASSAGE_PATTERN, 2, b"\x00\x04"),
    )
    assert actual == tuple(WIRE.values())
    assert codec.preset(app.PRESETS["anti_snore"]) == bytes.fromhex("55040000020104")


def test_alya_frozen_p1_writes():
    quick = [
        *(codec.motion(2, axis, up=up) for axis in range(2) for up in (True, False)),
        codec.motion(2),
        *(codec.preset(mode) for mode in app.PRESETS.values()),
        *(codec.preset(mode, save=save) for mode in app.MEMORY_MODES for save in (False, True)),
        codec.light(True),
        codec.light(False),
    ]
    assert quick == [ALYA_WIRE[f"tx-{i:02}"] for i in range(1, 21)]
    for vector in ALYA_VECTORS[20:]:
        args = vector["inputs"]
        frame = codec.frame(Op(args["opcode"]), args["count"], bytes(args["payload"]))
        assert frame == ALYA_WIRE[vector["id"]]


@pytest.mark.parametrize("variant", ["auto", app.ALYA_VARIANT, app.REST_ASSIST_VARIANT])
async def test_the_three_apps_send_the_same_frames(hass, variant):
    """Their apps share one frame writer, so a bed gets the same bytes from each."""
    client = make_client(5)
    coordinator, controller = await make_controller(
        hass, client, protocol_variant=variant, product_type="5515",
        motor_pulse_count=1, motor_pulse_delay_ms=500,
    )
    sent = {}
    with virtual_clock():
        await controller.start_notify()
        setup = writes(client)
        for name, call in {
            "head_up": controller.move_back_up,
            "foot_down": controller.move_legs_down,
            "stop": controller.stop_all,
            "flat": controller.preset_flat,
            "memory_1": partial(controller.preset_memory, 1),
            "save_memory_2": partial(controller.program_memory, 2),
            "light_on": controller.lights_on,
            "head_massage": partial(controller.set_massage_intensity, "head", 2),
            "massage_timer": partial(controller.set_massage_timer, 20),
            "massage_start": controller._start_massage,
            "massage_refresh": controller._read_massage,
        }.items():
            await asyncio.sleep(0.5)  # Rest Assist refuses a second quick tap sooner.
            client.write_gatt_char.reset_mock()
            await call()
            sent[name] = [frame.hex() for frame, _response in writes(client)]
    await coordinator.async_shutdown()

    assert setup == [
        (bytes.fromhex(frame), True)
        for frame in ("558d00008108000200007efa1cf7", "550000008200", "550000008300", "550000001808")
    ]
    stop = "558f010001058383838383"
    assert sent == {
        "head_up": ["5591010001058583838383", stop],
        "foot_down": ["5574010001058368838383", stop],
        "stop": [stop],
        "flat": ["55800000020180"],
        "memory_1": ["55050000020105"],
        "save_memory_2": ["55060000040106"],
        "light_on": ["55010000100101"],
        "head_massage": ["5503000020020102"],
        "massage_timer": ["5502000022020002"],
        "massage_start": [
            "5502000020020101", "5503000020020201", "5501000021020001", "5501000022020001",
        ],
        "massage_refresh": ["55010000280101", "55020000280102", "550000002a00", "550000002900"],
    }


def make_client(count=2, *, alarm=ALARM, writer_props=("write", "write-without-response")):
    # Synthetic IDs deliberately differ from the service and from each other.
    writer = SimpleNamespace(
        uuid="00000001-0000-0000-0000-000000000000",
        handle=1,
        properties=writer_props,
        max_write_without_response_size=20,
    )
    notify = SimpleNamespace(
        uuid="00000002-0000-0000-0000-000000000000",
        handle=2,
        properties=["notify"],
    )
    service = SimpleNamespace(uuid=app.SERVICE.upper(), characteristics=[writer, notify])
    client = MagicMock(is_connected=True, services=[service])
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    replies = {
        WIRE["P1-W01"]: bytes.fromhex("550000008101") + bytes((count,)),
        WIRE["P1-W02"]: bytes.fromhex("550000008200"),
        bytes.fromhex("550000008300"): bytes.fromhex("550000008300"),
        WIRE["P1-W03"]: bytes.fromhex(VECTORS["notifications"][2]["bytes"]),
        WIRE["P1-W16"]: alarm,
    }
    client.replies = replies

    async def write(char, frame, *, response):
        assert char is writer
        if frame in replies and (reply := replies[frame]) is not None:
            client.start_notify.await_args.args[1](notify, bytearray(reply))

    client.write_gatt_char = AsyncMock(side_effect=write)

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def writes(client):
    return [
        (call.args[1], call.kwargs["response"]) for call in client.write_gatt_char.await_args_list
    ]


async def make_controller(hass, client, *, address=ADDRESS, **config):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_BED_TYPE: BED_TYPE_LANGJUE, CONF_ADDRESS: address, **config},
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(
        coordinator, BED_TYPE_LANGJUE, config.get(CONF_PROTOCOL_VARIANT, "auto"), client
    )
    assert isinstance(controller, runtime.LangjueController)
    coordinator._controller = controller
    return coordinator, controller


HEAD_UP = "5591010001058583838383"
HEAD_DOWN = "5574010001056883838383"
LIFT_UP = "5591010001058383838583"
HEAD_AND_LIFT_UP = "5593010001058583838583"
RELEASE = "558f010001058383838383"


@asynccontextmanager
async def rotobed_covers(hass, count=5):
    """The Rt02 Rotobed of #1504 in the Comfort app, with two-second presses."""
    client = make_client(count)
    coord, ctrl = await make_controller(
        hass, client, product_type="5515", motor_pulse_count=4, motor_pulse_delay_ms=500
    )
    covers = {}
    for spec in ctrl.motor_control_specs:
        cover = covers[spec.key] = AdjustableBedCover(coord, _build_cover_description(spec))
        cover.hass, cover.async_write_ha_state = hass, MagicMock()
    try:
        with (
            virtual_clock() as clock,
            patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)),
        ):
            await ctrl.start_notify()
            started, frames = clock.now, []

            async def record(_char, frame, *, response):
                assert not response
                frames.append((round(clock.now - started, 3), frame.hex()))

            client.write_gatt_char.side_effect = record
            yield covers, frames
    finally:
        await coord.async_shutdown()


async def test_a_second_cover_press_moves_its_motor_alongside_the_first(hass):
    async with rotobed_covers(hass) as (covers, frames):
        head = asyncio.create_task(covers["back"].async_open_cover())
        await asyncio.sleep(1.1)
        await covers["lift"].async_open_cover()
        assert head.done()
    assert frames == [
        *((at, HEAD_UP) for at in (0, 0.5, 1)),
        *((at, HEAD_AND_LIFT_UP) for at in (1.1, 1.6)),
        # Head's press is over. Lift still runs its own two seconds.
        (2, RELEASE),
        *((at, LIFT_UP) for at in (2, 2.5, 3)),
        (3.1, RELEASE),
    ]


async def test_cancelling_a_finished_press_leaves_the_other_motor_moving(hass):
    async with rotobed_covers(hass) as (covers, frames):

        async def script():
            await covers["back"].async_open_cover()
            await asyncio.Event().wait()

        running = asyncio.create_task(script())
        await asyncio.sleep(1.1)
        lift = asyncio.create_task(covers["lift"].async_open_cover())
        await asyncio.sleep(1)
        running.cancel()
        await lift
    assert frames[5:] == [
        (2, RELEASE), *((at, LIFT_UP) for at in (2, 2.5, 3)), (3.1, RELEASE),
    ]


async def test_reversing_a_cover_releases_the_motor_first(hass):
    async with rotobed_covers(hass) as (covers, frames):
        down = asyncio.create_task(covers["back"].async_close_cover())
        await asyncio.sleep(0.2)
        up = asyncio.create_task(covers["back"].async_open_cover())
        await asyncio.sleep(0.2)
        await covers["back"].async_stop_cover()
        await asyncio.gather(down, up)
    assert frames[:3] == [(0, HEAD_DOWN), (0.2, RELEASE), (0.2, HEAD_UP)]
    assert {frame for _, frame in frames[3:]} == {RELEASE}


async def test_stopping_one_cover_stops_every_motor(hass):
    async with rotobed_covers(hass) as (covers, frames):
        presses = [asyncio.create_task(covers["back"].async_open_cover())]
        await asyncio.sleep(0.1)
        presses.append(asyncio.create_task(covers["lift"].async_open_cover()))
        await asyncio.sleep(0.1)
        await covers["lift"].async_stop_cover()
        await asyncio.gather(*presses)
        await asyncio.sleep(3)
    assert frames[:2] == [(0, HEAD_UP), (0.1, HEAD_AND_LIFT_UP)]
    assert frames[2:] == [(0.2, RELEASE)]


async def test_a_press_on_a_missing_motor_leaves_the_others_moving(hass):
    async with rotobed_covers(hass, count=2) as (covers, frames):
        head = asyncio.create_task(covers["back"].async_open_cover())
        await asyncio.sleep(0.1)
        with pytest.raises(ServiceValidationError) as refused:
            await covers["rotate"].async_open_cover()
        assert refused.value.translation_key == "langjue_motor_slot_unavailable"
        await head
    assert frames == [
        *((at, "5508010001028583") for at in (0, 0.5, 1, 1.5)), (2, "5506010001028383"),
    ]


async def test_massage_writes_publish_state_without_notifications(hass):
    client = make_client()
    coord, ctrl = await make_controller(hass, client, has_massage=True)
    try:
        with virtual_clock():
            await ctrl.start_notify()
            with patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)):
                await coord.async_execute_controller_command(
                    lambda _: ctrl._massage_sequence(app.MASSAGE_START)
                )
                assert coord.controller_state.get(massage_intensity("head")) == 1
                assert coord.controller_state.get(massage_intensity("foot")) == 1
                assert coord.controller_state.get(MASSAGE_TIMER_MINUTES) == 10
                await coord.async_execute_controller_command(
                    lambda _: ctrl.set_massage_intensity("head", 3)
                )
                assert coord.controller_state.get(massage_intensity("head")) == 3
                await coord.async_execute_controller_command(lambda _: ctrl.massage_off())
                assert coord.controller_state.get(massage_intensity("head")) == 0
                assert coord.controller_state.get(massage_intensity("foot")) == 0
    finally:
        await coord.async_shutdown()


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_manual_setup_confirms_direction_and_features(hass, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name="Other Smart device")
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, route, BED_TYPE_LANGJUE)
    assert form["step_id"] == "profile_questions"
    assert set(options_of(form_fields(form["data_schema"])[CONF_PRODUCT_TYPE])) == {
        app.PRESETS_ONLY,
        app.HEAD_FOOT,
        *app.CATALOG,
    }
    form = await flow.async_step_profile_questions(
        {
            CONF_PRODUCT_TYPE: app.HEAD_FOOT,
            CONF_HAS_LIGHT: True,
            CONF_HAS_MASSAGE: True,
        }
    )
    assert form["step_id"] == "finish_settings"
    assert (
        not {CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_HAS_LIGHT}
        & form_fields(form["data_schema"]).keys()
    )
    assert flow._manual_data[CONF_PRODUCT_TYPE] == app.HEAD_FOOT
    assert flow._manual_data[CONF_HAS_LIGHT] is True and flow._manual_data[CONF_HAS_MASSAGE] is True
    assert (
        detect_bed_type_detailed(_make_service_info(name="Other Smart device")).bed_type
        != BED_TYPE_LANGJUE
    )


async def test_session_sequence_and_corrected_notifications(hass):
    client = make_client()
    coord, ctrl = await make_controller(hass, client, has_light=True, has_massage=True)
    with virtual_clock():
        await ctrl.start_notify()
    assert writes(client) == [
        (WIRE["P1-W01"], True),
        (WIRE["P1-W02"], True),
        (bytes.fromhex("550000008300"), True),
        (WIRE["P1-W03"], True),
    ]
    assert coord.controller_state[UNDER_BED_LIGHTS_ON] is False

    sender, emit = client.start_notify.await_args.args
    fixtures = VECTORS["notifications"]
    emit(sender, bytearray.fromhex(fixtures[3]["bytes"]))
    assert coord.controller_state[massage_intensity("head")] == 3
    assert massage_intensity("foot") not in coord.controller_state
    emit(sender, bytearray.fromhex(fixtures[4]["bytes"]))
    assert coord.controller_state[massage_intensity("head")] == 3
    assert coord.controller_state[massage_intensity("foot")] == 3
    emit(sender, bytearray.fromhex("55000000280101"))  # Missing zone level.
    emit(sender, bytearray.fromhex(fixtures[5]["bytes"]))
    emit(sender, bytearray.fromhex(fixtures[6]["bytes"]))
    assert coord.controller_state[massage_intensity("foot")] == 3
    assert coord.controller_state[MASSAGE_TIMER_MINUTES] == 10
    assert ctrl.protocol_diagnostics["massage_status_code"] == 3
    assert [spec.key for spec in ctrl.controller_state_sensor_specs] == ["langjue_alarm_time"]
    refresh = next(
        spec for spec in ctrl.controller_button_specs if spec.key == "langjue_massage_refresh"
    )
    assert refresh.diagnostic
    assert not ControllerActionButton(coord, refresh).entity_registry_enabled_default
    await ctrl.stop_notify()
    emit(sender, bytearray.fromhex(fixtures[3]["bytes"]))
    emit(sender, bytearray.fromhex(fixtures[6]["bytes"]))
    assert "massage_status_code" not in ctrl.protocol_diagnostics
    assert coord.controller_state.get(massage_intensity("head")) is None
    assert coord.controller_state.get(UNDER_BED_LIGHTS_ON) is None


@pytest.mark.parametrize("alya", [False, True])
async def test_unmapped_replies_are_connection_scoped_diagnostics(hass, alya):
    client = make_client()
    version_write = ALYA_WIRE["tx-22"] if alya else WIRE["P1-W02"]
    date_write = ALYA_WIRE["tx-23"] if alya else bytes.fromhex("550000008300")
    # Synthetic payloads exercise byte preservation, with no assumed format.
    client.replies[version_write] = bytes.fromhex("55000000820300abff")
    client.replies[date_write] = bytes.fromhex("55000000830420261203")
    config = {CONF_PROTOCOL_VARIANT: app.ALYA_VARIANT, CONF_PRODUCT_TYPE: app.HEAD_FOOT} if alya else {}
    coord, ctrl = await make_controller(hass, client, has_light=True, has_massage=True, **config)
    with virtual_clock():
        await ctrl.start_notify()
    assert coord.controller_state[UNDER_BED_LIGHTS_ON] is False

    sender, emit = client.start_notify.await_args.args
    emit(sender, bytearray.fromhex("550000001001ab"))
    emit(sender, bytearray.fromhex("550000002a0203fe"))
    assert coord.controller_state[UNDER_BED_LIGHTS_ON] is None
    assert massage_intensity("head") not in coord.controller_state
    assert MASSAGE_TIMER_MINUTES not in coord.controller_state
    expected = {"massage_status_code": 3}
    if not alya:
        expected = {
            **expected,
            "reported_motor_count": 2,
            "control_box_version_payload": "00abff",
            "release_date_payload": "20261203",
            "light_state_code": 0xAB,
            "massage_status_payload": "03fe",
        }
    assert ctrl.protocol_diagnostics == expected

    await ctrl.stop_notify()
    emit(sender, bytearray.fromhex("550000008201ff"))
    assert ctrl.protocol_diagnostics == {}


@pytest.mark.parametrize("case", ["no-quick", "two-writers", "wrong-service"])
async def test_ambiguous_gatt_roles_fail_before_any_io(hass, case):
    client = make_client(
        writer_props=("write",) if case == "no-quick" else ("write", "write-without-response")
    )
    service = client.services[0]
    if case == "two-writers":
        service.characteristics.append(SimpleNamespace(properties=["write"]))
    elif case == "wrong-service":
        service.uuid = "c8cc3a71-2e52-4ce7-839e-774ed9703535"
    _, ctrl = await make_controller(hass, client)
    with pytest.raises(ConnectionError):
        await ctrl.start_notify()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("count", "confirmed"), [(2, False), (3, True), (0x0A, True)])
async def test_direction_and_stop_require_the_right_live_count(hass, count, confirmed):
    client = make_client(count)
    _, ctrl = await make_controller(
        hass, client, product_type=app.HEAD_FOOT if confirmed else app.PRESETS_ONLY
    )
    with virtual_clock():
        await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    assert bool(ctrl.motor_control_specs) is confirmed
    with pytest.raises((ValueError, ConnectionError)):
        await ctrl.move_back_up()
    assert writes(client) == []
    if count == 0x0A:
        with pytest.raises(ConnectionError, match="motor count"):
            await ctrl.preset_anti_snore()
        with pytest.raises(ConnectionError, match="motor count"):
            await ctrl.stop_all()
        assert writes(client) == []
    else:
        await ctrl.preset_anti_snore()
        await ctrl.stop_all()
        expected_stop = WIRE["P1-W08"] if count == 2 else bytes.fromhex("558901000103838383")
        assert writes(client) == [(bytes.fromhex("55040000020104"), False), (expected_stop, False)]


@pytest.mark.parametrize("alya", [False, True])
@pytest.mark.parametrize("replace_link", [False, True])
@pytest.mark.parametrize("operation", ["hold", "flat"])
async def test_cancelled_write_settles_before_stop(hass, alya, replace_link, operation):
    client = make_client()
    coord, ctrl = await make_controller(
        hass, client, product_type=app.HEAD_FOOT,
        protocol_variant=app.ALYA_VARIANT if alya else "auto",
    )
    replacement = make_client()
    with virtual_clock():
        await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    entered = asyncio.Event()
    settled = asyncio.Event()
    first_frame = WIRE["P1-W04"] if operation == "hold" else WIRE["P1-W09"]
    if alya and operation == "hold":
        first_frame = ALYA_WIRE["tx-01"]

    async def write(char, frame, *, response):
        if frame == first_frame:
            entered.set()
            await settled.wait()
        else:
            assert settled.is_set()

    client.write_gatt_char.side_effect = write
    task = asyncio.create_task(
        ctrl.hold_control("back_up", 5000) if operation == "hold" else ctrl.preset_flat()
    )
    await entered.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert writes(client) == [(first_frame, False)]
    if replace_link:
        coord._client = replacement
    settled.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    expected = [(first_frame, False)]
    if not replace_link:
        expected.append((ALYA_WIRE["tx-05"] if alya else WIRE["P1-W08"], False))
    assert writes(client) == expected
    replacement.write_gatt_char.assert_not_awaited()


async def test_alya_startup_hold_memory_and_light(hass):
    client = make_client()
    coord, ctrl = await make_controller(
        hass, client, protocol_variant=app.ALYA_VARIANT, product_type=app.HEAD_FOOT,
        has_light=True,
    )
    with virtual_clock() as clock:
        await ctrl.start_notify()
        assert clock.now == 1
        await ctrl.hold_control("back_up", 1100)
        await ctrl.preset_memory(3)
        await ctrl.program_memory(3)
        await ctrl.lights_on()
    assert writes(client) == [
        *((ALYA_WIRE[f"tx-{i:02}"], True) for i in (21, 22, 23, 24)),
        *((ALYA_WIRE[f"tx-{i:02}"], False) for i in (1, 1, 1, 5, 17, 18, 19)),
    ]
    assert coord.controller_state[UNDER_BED_LIGHTS_ON] is False


@pytest.mark.parametrize(
    ("count", "missing", "written"), [(0, None, 1), (2, 21, 1), (2, 22, 2), (2, 23, 3)]
)
async def test_alya_requires_usable_count_and_completed_startup(hass, count, missing, written):
    client = make_client(count)
    if missing is not None:
        client.replies.pop(ALYA_WIRE[f"tx-{missing:02}"])
    _, ctrl = await make_controller(
        hass, client, protocol_variant=app.ALYA_VARIANT, product_type=app.PRESETS_ONLY,
        has_light=True,
    )
    with virtual_clock(), pytest.raises(ConnectionError):
        await ctrl.start_notify()
    client.stop_notify.assert_awaited_once()
    for action in (ctrl.preset_flat, ctrl.stop_all, ctrl.lights_on):
        with pytest.raises(ConnectionError):
            await action()
    assert writes(client) == [(ALYA_WIRE[f"tx-{i:02}"], True) for i in range(21, 21 + written)]


async def test_alya_massage_and_alarm_use_app_sequences(hass):
    client = make_client()
    coord, ctrl = await make_controller(
        hass, client, protocol_variant=app.ALYA_VARIANT, product_type=app.PRESETS_ONLY,
        has_massage=True,
    )
    with virtual_clock():
        await ctrl.start_notify()
        client.write_gatt_char.reset_mock()
        await ctrl._start_massage()
        await ctrl.massage_off()
        await ctrl._read_massage()
        await ctrl._set_alarm_enabled(False)
    assert writes(client) == [
        *((ALYA_WIRE[f"tx-{i:02}"], True) for i in (31, 32, 34, 33, 29, 30, 28, 27, 26, 25, 35)),
        (bytes.fromhex("550c000031080000010300080000"), True),
        (ALYA_WIRE["tx-35"], True),
    ]
    sender, emit = client.start_notify.await_args.args
    emit(sender, bytearray.fromhex("55000000290102"))
    assert coord.controller_state[MASSAGE_TIMER_MINUTES] == 20
    emit(sender, bytearray.fromhex("55000000290115"))
    assert coord.controller_state[MASSAGE_TIMER_MINUTES] is None


async def test_alya_programming_corrects_clock_before_writing_alarm(hass):
    client = make_client()
    _, ctrl = await make_controller(
        hass, client, protocol_variant=app.ALYA_VARIANT, product_type=app.PRESETS_ONLY,
    )
    now = datetime(2026, 12, 3, 12, 0)
    alarm = AlarmRequest(enabled=True, hour=8, wake_action="flat", reference_time=now)
    with virtual_clock(), patch.object(runtime.dt_util, "now", return_value=now):
        await ctrl.start_notify()
        client.write_gatt_char.reset_mock()
        await ctrl.check_alarm(alarm)
        await ctrl.configure_alarm(alarm)
    assert writes(client) == [
        (codec.clock(now), True),
        (codec.alarm(app.ALARM_ACTIONS["flat"], (), 8, 0), True),
        (ALYA_WIRE["tx-35"], True),
    ]


@pytest.mark.parametrize("refused", [1, 2])
async def test_a_stop_on_another_bed_holds_back_the_clock_and_the_alarm(hass, refused):
    """The clock write is checked like the alarm that follows it."""
    client = make_client()
    coord, ctrl = await make_controller(hass, client, product_type=app.HEAD_FOOT)
    now = datetime(2026, 12, 3, 12, 0)
    alarm = AlarmRequest(enabled=True, hour=8, wake_action="flat", reference_time=now)
    checks = 0

    def check():
        nonlocal checks
        checks += 1
        if checks == refused:
            raise ValueError("stopped")

    async def program(controller):
        await controller.check_alarm(alarm)
        client.write_gatt_char.reset_mock()
        with check_first_frame(check):
            await controller.configure_alarm(alarm)

    with virtual_clock(), patch.object(runtime.dt_util, "now", return_value=now):
        await ctrl.start_notify()
        with (
            patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)),
            pytest.raises(ValueError, match="stopped"),
        ):
            await coord.async_execute_controller_command(program)
    assert writes(client) == [(codec.clock(now), True)][: refused - 1]
    await coord.async_shutdown()


async def test_home_assistant_stop_preempts_move_and_reuses_cleanup(hass):
    client = make_client()
    coord, ctrl = await make_controller(hass, client, product_type=app.HEAD_FOOT)
    with virtual_clock():
        await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    entered = asyncio.Event()
    allow_write_to_finish = asyncio.Event()

    async def write(char, frame, *, response):
        if frame == WIRE["P1-W04"]:
            entered.set()
            await allow_write_to_finish.wait()

    client.write_gatt_char.side_effect = write
    try:
        with patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)):
            move = asyncio.create_task(
                coord.async_execute_controller_command(lambda controller: controller.move_back_up())
            )
            await asyncio.wait_for(entered.wait(), 2)
            stop = asyncio.create_task(coord.async_stop_command())
            await asyncio.wait_for(coord.cancel_command.wait(), 2)
            assert writes(client) == [(WIRE["P1-W04"], False)]
            allow_write_to_finish.set()
            await move
            await stop
            assert writes(client) == [(WIRE["P1-W04"], False), (WIRE["P1-W08"], False)]
    finally:
        allow_write_to_finish.set()
        await coord.async_shutdown()


async def test_alarm_action_disables_using_live_alarm_record(hass):
    client = make_client()
    coord, ctrl = await make_controller(hass, client)
    with virtual_clock():
        await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    hass.data.setdefault(DOMAIN, {})[coord.entry.entry_id] = coord
    await async_register_services(hass)
    try:
        with (
            patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)),
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(coord, "both")], []),
            ),
        ):
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {"device_id": ["bed"], "enabled": False},
                blocking=True,
            )
            assert writes(client) == [
                (WIRE["P1-W16"], True),
                (bytes.fromhex("550c000031080000010300080000"), True),
                (WIRE["P1-W16"], True),
            ]
            client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {
                    "device_id": ["bed"],
                    "enabled": True,
                    "weekdays": ["monday", "sunday"],
                    "wake_action": "zero_g",
                    "time": "06:30:00",
                },
                blocking=True,
            )
            # The clock goes first, as in the apps.
            assert writes(client)[0][0][4] == Op.CLOCK
            assert writes(client)[1:] == [(WIRE["P1-W19"], True), (WIRE["P1-W16"], True)]
    finally:
        await coord.async_shutdown()


async def test_hold_deadline_elapses_while_waiting_for_the_gatt_lane(hass):
    client = make_client()
    _, ctrl = await make_controller(hass, client, product_type=app.HEAD_FOOT)
    with virtual_clock():
        await ctrl.start_notify()
        client.write_gatt_char.reset_mock()
        async with ctrl.ble_lock:
            await ctrl.hold_control("back_up", 10)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("operation", ["hold", "preset"])
@pytest.mark.parametrize("cancel_source", ["event", "task"])
async def test_cancelled_queued_frame_releases_wait_without_submitting(
    hass, operation, cancel_source
):
    client = make_client()
    coord, ctrl = await make_controller(hass, client, product_type=app.HEAD_FOOT)
    with virtual_clock():
        await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    command = ctrl.hold_control("back_up", 5000) if operation == "hold" else ctrl.preset_flat()
    async with ctrl.ble_lock:
        task = asyncio.create_task(command)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        if cancel_source == "event":
            coord.cancel_command.set()
        else:
            task.cancel()
        # A cancellation must finish before the queue becomes available.
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
    client.write_gatt_char.assert_not_awaited()


def setup_probe(client):
    """Patch only BLE transport and metadata I/O for real setup progress."""
    stack = ExitStack()
    stack.enter_context(_patch_gate("hci0", -55))
    stack.enter_context(
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    )
    stack.enter_context(
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock())
    )
    stack.enter_context(
        patch(
            "custom_components.adjustable_bed.config_flow.read_ble_device_info",
            AsyncMock(return_value=(None, None)),
        )
    )
    return stack


async def finish_probe(flow, progress):
    assert progress["type"] is FlowResultType.SHOW_PROGRESS
    await progress["progress_task"]
    transition = await flow.async_step_setup_progress()
    assert transition["step_id"] == "verify_connection"
    return await flow.async_step_verify_connection()


@pytest.mark.parametrize("receiver", ["correct", "sleep", "write_only", "offline"])
async def test_new_entry_checks_exact_langjue_receiver_and_preserves_offline_setup(hass, receiver):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    client = make_client(
        writer_props=("write",) if receiver == "write_only" else ("write", "write-without-response")
    )
    if receiver == "sleep":
        client.services[0].uuid = "c8cc3a71-2e52-4ce7-839e-774ed9703535"

    form = await start_new_bed(flow, "typed", BED_TYPE_LANGJUE, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    form = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: app.PRESETS_ONLY})
    assert form["step_id"] == "finish_settings"
    with (
        patch.object(flow, "_verification_possible", return_value=receiver != "offline"),
        setup_probe(client),
    ):
        progress = await flow.async_step_finish_settings({})
        if receiver == "offline":
            assert progress["type"] is FlowResultType.CREATE_ENTRY
        else:
            result = await finish_probe(flow, progress)
            if receiver == "correct":
                assert result["step_id"] == "verify_connection"
                result = await flow.async_step_verify_connection({})
                assert result["type"] is FlowResultType.CREATE_ENTRY
            else:
                assert result["step_id"] in {"manual", "manual_entry"}
                assert result["errors"] == {"base": "langjue_receiver_mismatch"}
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_alya_is_explicit_and_saves_its_own_profile(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    choice = bed_type_choice(BED_TYPE_LANGJUE, app.ALYA_VARIANT)
    form = await start_new_bed(flow, "typed", choice, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    assert suggested(form, CONF_PRODUCT_TYPE) is None
    assert options_of(form_fields(form["data_schema"])[CONF_PRODUCT_TYPE]) == [
        app.PRESETS_ONLY, app.HEAD_FOOT, *app.CATALOG,
    ]
    await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: app.HEAD_FOOT})
    assert flow._manual_data[CONF_PROTOCOL_VARIANT] == app.ALYA_VARIANT
    client = make_client()
    with patch.object(flow, "_verification_possible", return_value=True), setup_probe(client):
        progress = await flow.async_step_finish_settings({})
        result = await finish_probe(flow, progress)
        assert result["step_id"] == "verify_connection"
        result = await flow.async_step_verify_connection({})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PROTOCOL_VARIANT] == app.ALYA_VARIANT
    detection = detect_bed_type_detailed(_make_service_info(name="Smart", service_uuids=[app.SERVICE]))
    assert detection.bed_type != BED_TYPE_LANGJUE
    client.write_gatt_char.assert_not_awaited()


async def test_reconfigure_to_alya_requires_its_own_app_confirmation(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_LANGJUE,
            CONF_PRODUCT_TYPE: app.HEAD_FOOT,
            CONF_HAS_LIGHT: True,
            CONF_HAS_MASSAGE: True,
        },
    )
    entry.add_to_hass(hass)
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    await flow.async_step_reconfigure()
    choice = bed_type_choice(BED_TYPE_LANGJUE, app.ALYA_VARIANT)
    form = await flow.async_step_reconfigure_bed_type({CONF_BED_TYPE: choice})
    assert form["step_id"] == "profile_questions"
    assert suggested(form, CONF_PRODUCT_TYPE) is None
    assert suggested(form, CONF_HAS_LIGHT) is False
    assert suggested(form, CONF_HAS_MASSAGE) is False

    form = await flow.async_step_reconfigure_bed_type({CONF_BED_TYPE: BED_TYPE_LANGJUE})
    assert suggested(form, CONF_PRODUCT_TYPE) == app.HEAD_FOOT
    assert suggested(form, CONF_HAS_LIGHT) is True
    assert suggested(form, CONF_HAS_MASSAGE) is True


@pytest.mark.parametrize("correct", [True, False])
async def test_reconfigure_checks_live_roles_with_no_inherited_langjue_opt_ins(hass, correct):
    old = {
        CONF_ADDRESS: ADDRESS,
        CONF_BED_TYPE: BED_TYPE_LIMOSS_REMOTE,
        CONF_PRODUCT_TYPE: app.HEAD_FOOT,
        CONF_HAS_LIGHT: True,
        CONF_HAS_MASSAGE: True,
    }
    entry = MockConfigEntry(domain=DOMAIN, data=old)
    entry.add_to_hass(hass)
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    flow._async_transport_note = AsyncMock(return_value="")
    client = make_client(
        writer_props=("write",) if not correct else ("write", "write-without-response")
    )

    await flow.async_step_reconfigure()
    form = await flow.async_step_reconfigure_bed_type({CONF_BED_TYPE: BED_TYPE_LANGJUE})
    assert form["step_id"] == "profile_questions"
    assert suggested(form, CONF_PRODUCT_TYPE) == app.PRESETS_ONLY
    assert suggested(form, CONF_HAS_LIGHT) is False
    assert suggested(form, CONF_HAS_MASSAGE) is False
    with setup_probe(client):
        progress = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: app.PRESETS_ONLY})
        result = await finish_probe(flow, progress)
    assert result["step_id"] == ("migration_confirm" if correct else "migration_check_failed")
    assert flow._pending_entry is not None
    assert flow._pending_entry.get(CONF_HAS_LIGHT) is not True
    assert flow._pending_entry.get(CONF_HAS_MASSAGE) is not True
    assert dict(entry.data) == old
    client.write_gatt_char.assert_not_awaited()


def register_bed_device(hass, coordinator, identifier):
    coordinator.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    return (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=coordinator.entry.entry_id,
            identifiers={(DOMAIN, identifier)},
        )
        .id
    )


@pytest.mark.parametrize("variant", ["auto", app.ALYA_VARIANT])
@pytest.mark.parametrize("layout", [app.HEAD_FOOT, app.PRESETS_ONLY])
async def test_reconfigure_same_langjue_profile_keeps_confirmed_controls(hass, variant, layout):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_LANGJUE,
            CONF_BLE_DEVICE_NAME: "Smartbed5515000031",
            CONF_PROTOCOL_VARIANT: variant,
            CONF_PRODUCT_TYPE: layout,
            CONF_HAS_LIGHT: True,
            CONF_HAS_MASSAGE: True,
        },
    )
    entry.add_to_hass(hass)
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    await flow.async_step_reconfigure()
    choice = bed_type_choice(BED_TYPE_LANGJUE, variant)
    form = await flow.async_step_reconfigure_bed_type({CONF_BED_TYPE: choice})
    assert suggested(form, CONF_PRODUCT_TYPE) == layout
    assert suggested(form, CONF_HAS_LIGHT) is True
    assert suggested(form, CONF_HAS_MASSAGE) is True


def make_pair(hass, left, right, *, mode=PAIR_CONNECTION_MODE_CONCURRENT):
    pair_entry = MockConfigEntry(
        domain=DOMAIN,
        data=build_pair_entry_data(left.entry.data, right.entry.data, name="Langjue"),
    )
    pair_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        pair_entry,
        {"left": left, "right": right},
        connection_mode=mode,
    )
    return pair, register_bed_device(hass, pair, pair_entry.data[CONF_PAIR_ID])


@pytest.mark.parametrize(
    ("service", "fields", "right_count"),
    [
        ("hold_control", {"control": "back_up", "duration": 0.5}, 3),
        ("timed_move", {"motor": "back", "direction": "up", "duration_ms": 500}, 3),
        ("goto_preset", {"preset": 1}, 0x0A),
    ],
)
async def test_linked_motion_checks_both_receivers_before_sending(
    hass, service, fields, right_count
):
    clients = (make_client(), make_client(right_count))
    left, right = [
        await make_controller(
            hass, client, address=f"AA:BB:CC:DD:EE:{suffix}", product_type=app.HEAD_FOOT
        )
        for client, suffix in zip(clients, ("76", "77"), strict=True)
    ]
    with virtual_clock():
        await left[1].start_notify()
        await right[1].start_notify()
    for client in clients:
        client.write_gatt_char.reset_mock()
    pair, device_id = make_pair(hass, left[0], right[0])
    await async_register_services(hass)
    try:
        with (
            patch.object(left[0], "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(right[0], "async_ensure_connected", AsyncMock(return_value=True)),
            pytest.raises(PairedSideError) as failure,
        ):
            await hass.services.async_call(
                DOMAIN,
                service,
                {"device_id": [device_id], **fields},
                blocking=True,
            )
        assert failure.value.action == "linked readiness"
        assert set(failure.value.side_errors) == {"right"}
        for client in clients:
            client.write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("enabled", [False, True])
async def test_shared_alarm_checks_all_device_targets_before_first_mutation(hass, enabled):
    clients = (make_client(), make_client(0x0A, alarm=None))
    beds = [
        await make_controller(hass, client, address=f"AA:BB:CC:DD:EE:{suffix}")
        for client, suffix in zip(clients, ("76", "77"), strict=True)
    ]
    with virtual_clock():
        for _, ctrl in beds:
            await ctrl.start_notify()
    for client in clients:
        client.write_gatt_char.reset_mock()
    device_ids = [register_bed_device(hass, coord, coord.address) for coord, _ in beds]
    await async_register_services(hass)
    fields = {"wake_action": "flat", "time": "06:30:00"} if enabled else {}
    try:
        with (
            patch.object(beds[0][0], "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(beds[1][0], "async_ensure_connected", AsyncMock(return_value=True)),
            virtual_clock(),
            pytest.raises((HomeAssistantError, ConnectionError)) as failure,
        ):
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {"device_id": device_ids, "enabled": enabled, **fields},
                blocking=True,
            )
        expected = [] if enabled else [(WIRE["P1-W16"], True)]
        assert writes(clients[0]) == writes(clients[1]) == expected, str(failure.value)
    finally:
        for coord, _ in beds:
            await coord.async_shutdown()


@pytest.mark.parametrize("right_count", [2, 3])
async def test_linked_alarm_readiness_precedes_mutation_on_any_device(hass, right_count):
    clients = (make_client(), make_client(), make_client(right_count))
    beds = [
        await make_controller(
            hass,
            client,
            address=f"AA:BB:CC:DD:EE:{suffix}",
            product_type=app.HEAD_FOOT,
        )
        for client, suffix in zip(clients, ("75", "76", "77"), strict=True)
    ]
    with virtual_clock():
        for (_, ctrl), client in zip(beds, clients, strict=True):
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()
    pair, pair_id = make_pair(hass, beds[1][0], beds[2][0])
    single_id = register_bed_device(hass, beds[0][0], beds[0][0].address)
    await async_register_services(hass)
    try:
        with ExitStack() as connections:
            for coord, _ in beds:
                connections.enter_context(
                    patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True))
                )
            data = {"device_id": [single_id, pair_id], "enabled": False}
            if right_count == 2:
                await hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
                for client in clients:
                    assert writes(client) == [
                        (WIRE["P1-W16"], True),
                        (bytes.fromhex("550c000031080000010300080000"), True),
                        (WIRE["P1-W16"], True),
                    ]
                for client in clients[1:]:
                    client.write_gatt_char.reset_mock()
                await hass.services.async_call(
                    DOMAIN,
                    "goto_preset",
                    {"device_id": [pair_id], "preset": 1},
                    blocking=True,
                )
                for client in clients[1:]:
                    assert writes(client) == [(WIRE["P1-W11"], False)]
            else:
                with pytest.raises(PairedSideError) as failure:
                    await hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
                assert failure.value.action == "linked readiness"
                for client in clients:
                    client.write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()
        await beds[0][0].async_shutdown()


async def test_scheduler_lease_expires_while_waiting_for_gatt(hass):
    client = make_client()
    coord, ctrl = await make_controller(hass, client, product_type=app.HEAD_FOOT)
    try:
        with virtual_clock():
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()
            with patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)):
                async with ctrl.ble_lock:
                    await coord.async_execute_controller_command(
                        lambda bed: bed.hold_control("back_up", 5000),
                        lease=HoldLease("card", 1, "back_up", 0.01),
                    )
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coord.async_shutdown()


@pytest.mark.parametrize("variant", ["auto", app.REST_ASSIST_VARIANT])
async def test_a_reply_without_the_first_byte_is_ignored(hass, variant):
    """A stray report must not set the motor count that sizes Stop."""
    client = make_client()
    client.replies[WIRE["P1-W01"]] = bytes.fromhex("aa000000810103")
    _, ctrl = await make_controller(
        hass, client, protocol_variant=variant, product_type=app.HEAD_FOOT
    )
    refused = pytest.raises(ServiceValidationError) if variant != "auto" else nullcontext()
    with virtual_clock(), refused:
        await ctrl.start_notify()
    assert ctrl._link is None or ctrl._link.motor_count == 0


@pytest.mark.parametrize("variant", ["auto", app.ALYA_VARIANT, app.REST_ASSIST_VARIANT])
def test_an_alarm_record_keeps_its_extra_bytes(variant):
    record = bytes.fromhex("0001020441072d00aa")
    rest_assist = app.selected_profile(variant) is app.REST_ASSIST
    assert codec.alarm_enabled(record, False, rest_assist=rest_assist) == bytes.fromhex(
        "5525000031080000020441072d00aa"
    )


async def test_alarm_disable_uses_latest_record_at_gatt_admission(hass):
    client = make_client()
    _, ctrl = await make_controller(hass, client)
    with virtual_clock():
        await ctrl.start_notify()
    alarm = AlarmRequest(enabled=False, reference_time=datetime(2026, 1, 2))
    await ctrl.check_alarm(alarm)
    client.write_gatt_char.reset_mock()
    sender, emit = client.start_notify.await_args.args
    latest = bytes.fromhex("5500000032080001020441061eab")
    async with ctrl.ble_lock:
        task = asyncio.create_task(ctrl.configure_alarm(alarm))
        await asyncio.sleep(0)
        emit(sender, bytearray(latest))
    await task
    assert writes(client) == [
        (codec.alarm_enabled(latest[6:], False), True),
        (WIRE["P1-W16"], True),
    ]


async def test_sequential_explicit_stop_reconnects_after_a_preset(hass):
    client, peer = make_client(), make_client()
    left, ctrl = await make_controller(hass, client)
    right, _ = await make_controller(hass, peer, address="AA:BB:CC:DD:EE:77")
    peer.is_connected = False
    pair, _ = make_pair(hass, left, right, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)

    async def connect(**_kwargs):
        if not client.is_connected:
            client.is_connected = True
            left._client = client
            left._controller = ctrl
            await ctrl.start_notify()
        return True

    try:
        with (
            virtual_clock(),
            patch.object(left, "async_connect", side_effect=connect),
            patch.object(left, "async_ensure_connected", side_effect=connect),
        ):
            await ctrl.start_notify()
            left.cache_capability_controller()
            client.write_gatt_char.reset_mock()
            await pair.async_execute_controller_command(lambda bed: bed.preset_flat(), side="left")
            assert not left.is_connected
            assert (WIRE["P1-W08"], False) not in writes(client)
            await pair.async_stop_command(side="left")
            assert writes(client)[-1] == (WIRE["P1-W08"], False)
            assert not left.is_connected
            peer.write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()


async def test_sequential_alarm_checks_and_writes_one_side_on_the_same_connection(hass):
    clients = (make_client(), make_client())
    beds = [
        await make_controller(hass, client, address=f"AA:BB:CC:DD:EE:{suffix}")
        for client, suffix in zip(clients, ("76", "77"), strict=True)
    ]
    with virtual_clock():
        for (_, ctrl), client in zip(beds, clients, strict=True):
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()
    left, right = (coord for coord, _ in beds)
    pair, device_id = make_pair(hass, left, right, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
    await async_register_services(hass)
    try:
        with pytest.raises(HomeAssistantError, match="one receiver at a time"):
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {"device_id": [device_id], "enabled": False},
                blocking=True,
            )
        for client in clients:
            client.write_gatt_char.assert_not_awaited()
        # The retained left session can complete its read and write within one cycle.
        with (
            patch.object(left, "async_connect", AsyncMock(return_value=True)) as connect,
            patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)),
        ):
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {"device_id": [device_id], "side": "left", "enabled": False},
                blocking=True,
            )
        connect.assert_awaited_once()
        assert writes(clients[0]) == [
            (WIRE["P1-W16"], True),
            (bytes.fromhex("550c000031080000010300080000"), True),
            (WIRE["P1-W16"], True),
        ]
        clients[1].write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("operation", ["hold", "flat"])
@pytest.mark.parametrize("linked", [False, True])
async def test_cancel_public_scheduler_caller_as_gatt_lane_opens(hass, operation, linked):
    clients = [make_client() for _ in range(2 if linked else 1)]
    beds = [
        await make_controller(
            hass,
            client,
            address=f"AA:BB:CC:DD:EE:{76 + index}",
            product_type=app.HEAD_FOOT,
        )
        for index, client in enumerate(clients)
    ]
    with virtual_clock():
        for (_, ctrl), client in zip(beds, clients, strict=True):
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()

    target = make_pair(hass, beds[0][0], beds[1][0])[0] if linked else beds[0][0]
    command = (
        (lambda bed: bed.hold_control("back_up", 5000))
        if operation == "hold"
        else (lambda bed: bed.preset_flat())
    )
    queued = [asyncio.Event() for _ in beds]

    def watch_gatt(ctrl, ready):
        send = ctrl._send_motion_frame

        async def waiting(*args, **kwargs):
            ready.set()
            return await send(*args, **kwargs)

        return patch.object(ctrl, "_send_motion_frame", waiting)

    try:
        with ExitStack() as patches:
            for (coord, ctrl), ready in zip(beds, queued, strict=True):
                patches.enter_context(watch_gatt(ctrl, ready))
                patches.enter_context(
                    patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True))
                )
            async with AsyncExitStack() as lanes:
                for _, ctrl in beds:
                    await lanes.enter_async_context(ctrl.ble_lock)
                task = asyncio.create_task(target.async_execute_controller_command(command))
                for ready in queued:
                    await asyncio.wait_for(ready.wait(), 2)
            # Releasing the locks schedules both waiters. Cancel their public
            # caller before yielding to either the writer or cancellation handler.
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        for client in clients:
            if linked:
                # The group performs its own best-effort STOP on abort.
                assert all(frame == (WIRE["P1-W08"], False) for frame in writes(client))
            else:
                client.write_gatt_char.assert_not_awaited()
    finally:
        await target.async_shutdown()


@pytest.mark.parametrize(
    ("operation", "abort"),
    [
        ("hold", "cancel"),
        ("hold", "failure"),
        ("flat", "cancel"),
        ("flat", "failure"),
        ("flat", "peer_completed"),
    ],
)
async def test_linked_abort_stops_only_original_submitted_sessions(hass, operation, abort):
    clients = [make_client(), make_client()]
    beds = [
        await make_controller(
            hass, client, address=f"AA:BB:CC:DD:EE:{76 + index}", product_type=app.HEAD_FOOT
        )
        for index, client in enumerate(clients)
    ]
    (left, _), (right, _) = beds
    pair, _ = make_pair(hass, left, right)
    entered = [asyncio.Event(), asyncio.Event()]
    finish = [asyncio.Event(), asyncio.Event()]
    right_completed = asyncio.Event()
    frame = WIRE["P1-W04" if operation == "hold" else "P1-W09"]

    def hold_write(client, index):
        original = client.write_gatt_char.side_effect

        async def write(char, data, *, response):
            if data == frame:
                entered[index].set()
                await finish[index].wait()
                if index == 0 and abort != "cancel":
                    raise ConnectionError("Original left link lost after submission")
            await original(char, data, response=response)

        client.write_gatt_char.side_effect = write

    try:
        with virtual_clock():
            for index, ((_, ctrl), client) in enumerate(zip(beds, clients, strict=True)):
                await ctrl.start_notify()
                client.write_gatt_char.reset_mock()
                hold_write(client, index)

        async def command(bed):
            if operation == "hold":
                await bed.hold_control("back_up", 5000)
            else:
                await bed.preset_flat()
            if bed is beds[1][1]:
                right_completed.set()

        with (
            patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)) as ensure,
            patch.object(right, "async_ensure_connected", AsyncMock(return_value=True)),
        ):
            move = asyncio.create_task(pair.async_execute_controller_command(command))
            try:
                for event in entered:
                    await asyncio.wait_for(event.wait(), 2)
                if abort == "peer_completed":
                    finish[1].set()
                    await asyncio.wait_for(right_completed.wait(), 2)
                    assert writes(clients[1]) == [(frame, False)]

                # Replace both the GATT client and the negotiated session while
                # the original ATT submission is still outstanding.
                clients[0].is_connected = False
                replacement = make_client()
                left._client = replacement
                replacement_ctrl = await create_controller(
                    left, BED_TYPE_LANGJUE, "auto", replacement
                )
                left._controller = replacement_ctrl
                with virtual_clock():
                    await replacement_ctrl.start_notify()
                replacement.write_gatt_char.reset_mock()
                ensure_calls = ensure.await_count

                if abort == "cancel":
                    move.cancel()
                finish[0].set()
                if abort != "peer_completed":
                    await asyncio.wait_for(right.cancel_command.wait(), 2)
                    finish[1].set()
                expected_error = asyncio.CancelledError if abort == "cancel" else PairedSideError
                with pytest.raises(expected_error):
                    await move

                assert writes(clients[0]) == [(frame, False)]
                assert writes(clients[1]) == [(frame, False), (WIRE["P1-W08"], False)]
                replacement.write_gatt_char.assert_not_awaited()
                assert ensure.await_count == ensure_calls

                await pair.async_stop_command(side="left")
                manual_stop = [(WIRE["P1-W08"], False)]
                if operation == "flat":
                    manual_stop = [(bytes.fromhex("5508010001028583"), False)] * 2 + manual_stop
                assert writes(replacement) == manual_stop
            finally:
                for event in finish:
                    event.set()
                move.cancel()
                await asyncio.gather(move, return_exceptions=True)
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("sequential", [False, True])
async def test_alarm_switch_cannot_preempt_a_claimed_write(hass, sequential):
    clients = (make_client(), make_client())
    beds = [
        await make_controller(hass, client, address=f"AA:BB:CC:DD:EE:{suffix}")
        for client, suffix in zip(clients, ("76", "77"), strict=True)
    ]
    with virtual_clock():
        for (_, ctrl), client in zip(beds, clients, strict=True):
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()

    (left, _), (right, right_ctrl) = beds
    pair = None
    if sequential:
        pair, device_id = make_pair(hass, left, right, mode=PAIR_CONNECTION_MODE_SEQUENTIAL)
        target = PairedSideProxy(pair, right, "right")
        fields = {"device_id": [device_id], "side": "right"}
    else:
        target = right
        fields = {"device_id": [register_bed_device(hass, coord, coord.address) for coord, _ in beds]}
    switch = AdjustableBedControllerSwitch(target, right_ctrl.controller_switch_specs[0])
    switch.hass = hass
    await async_register_services(hass)
    before_write, resume = asyncio.Event(), asyncio.Event()
    configure_alarm = right_ctrl.configure_alarm

    async def paused_write(alarm):
        before_write.set()
        await resume.wait()
        await configure_alarm(alarm)

    disabled = (codec.alarm_enabled(ALARM[6:], False), True)
    read = (WIRE["P1-W16"], True)
    try:
        with (
            patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(right, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(right, "async_connect", AsyncMock(return_value=True)),
            patch.object(right_ctrl, "configure_alarm", paused_write),
        ):
            disable = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN, "set_alarm", {**fields, "enabled": False}, blocking=True
                )
            )
            try:
                await asyncio.wait_for(before_write.wait(), 2)
                assert writes(clients[0]) == ([] if sequential else [read, disabled, read])
                assert writes(clients[1]) == [read]

                with pytest.raises(ServiceValidationError) as busy:
                    await asyncio.wait_for(switch.async_turn_on(), 2)
                assert busy.value.translation_key == "langjue_alarm_busy"
                assert writes(clients[1]) == [read]
            finally:
                resume.set()
                await disable

            assert writes(clients[1]) == [read, disabled, read]
            if not sequential:
                await switch.async_turn_on()
                assert writes(clients[1])[-3:] == [
                    read,
                    (codec.alarm_enabled(ALARM[6:], True), True),
                    read,
                ]
    finally:
        if pair is not None:
            await pair.async_shutdown()
        else:
            for coord, _ in beds:
                await coord.async_shutdown()


@pytest.mark.parametrize("overlap", ["action", "switch"])
async def test_overlapping_alarm_action_cannot_consume_a_batchs_checked_record(hass, overlap):
    clients = (make_client(), make_client())
    beds = [
        await make_controller(hass, client, address=f"AA:BB:CC:DD:EE:{suffix}")
        for client, suffix in zip(clients, ("76", "77"), strict=True)
    ]
    with virtual_clock():
        for (_, ctrl), client in zip(beds, clients, strict=True):
            await ctrl.start_notify()
            client.write_gatt_char.reset_mock()

    (left, _), (right, right_controller) = beds
    ids = [register_bed_device(hass, coord, coord.address) for coord, _ in beds]
    await async_register_services(hass)
    before_write, resume = asyncio.Event(), asyncio.Event()
    execute_alarm_step = services._execute_alarm_step

    async def pause_batch(parent, side, command, plan, **kwargs):
        if parent is left and kwargs.get("cancel_running") is None:
            before_write.set()
            await resume.wait()
        await execute_alarm_step(parent, side, command, plan, **kwargs)

    try:
        with (
            patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(right, "async_ensure_connected", AsyncMock(return_value=True)),
            patch.object(services, "_execute_alarm_step", pause_batch),
        ):
            disable = asyncio.create_task(
                hass.services.async_call(
                    DOMAIN,
                    "set_alarm",
                    {"device_id": ids, "enabled": False},
                    blocking=True,
                )
            )
            try:
                await asyncio.wait_for(before_write.wait(), 2)
                # Both live records were read and neither receiver has mutated.
                for client in clients:
                    assert writes(client) == [(WIRE["P1-W16"], True)]

                with pytest.raises(ServiceValidationError) as busy:
                    if overlap == "action":
                        await hass.services.async_call(
                            DOMAIN,
                            "set_alarm",
                            {
                                "device_id": ids[1:],
                                "enabled": True,
                                "time": "07:15:00",
                                "wake_action": "zero_g",
                            },
                            blocking=True,
                        )
                    else:
                        switch = AdjustableBedControllerSwitch(
                            right, right_controller.controller_switch_specs[0]
                        )
                        switch.hass = hass
                        await switch.async_turn_on()
                assert busy.value.translation_key == "langjue_alarm_busy"
            finally:
                resume.set()
                await disable

            for client in clients:
                assert writes(client) == [
                    (WIRE["P1-W16"], True),
                    (bytes.fromhex("550c000031080000010300080000"), True),
                    (WIRE["P1-W16"], True),
                ]

            # The reservation was released with the completed batch.
            await hass.services.async_call(
                DOMAIN,
                "set_alarm",
                {
                    "device_id": ids[1:],
                    "enabled": True,
                    "time": "07:15:00",
                    "wake_action": "zero_g",
                },
                blocking=True,
            )
            assert writes(clients[1])[-2:] == [
                (codec.alarm(4, (), 7, 15), True),
                (WIRE["P1-W16"], True),
            ]
    finally:
        for coord, _ in beds:
            await coord.async_shutdown()


@pytest.mark.parametrize("alya", [False, True])
async def test_alarm_refresh_shows_the_stored_record(hass, alya):
    from custom_components.adjustable_bed.beds.langjue import ALARM_ENABLED, ALARM_TIME
    from custom_components.adjustable_bed.state_keys import ALARM_WAKE_ACTION, ALARM_WEEKDAYS

    # The app's clock page reads the record and shows its time, days and action.
    client = make_client()
    config = {"protocol_variant": app.ALYA_VARIANT, "product_type": app.PRESETS_ONLY} if alya else {}
    coord, ctrl = await make_controller(hass, client, **config)
    with virtual_clock():
        await ctrl.start_notify()
    refresh = next(s for s in ctrl.controller_button_specs if s.key == "langjue_alarm_refresh")
    sensor, = ctrl.controller_state_sensor_specs
    assert sensor.state_key == ALARM_TIME
    with virtual_clock():
        await refresh.press_fn(ctrl)
    assert coord.controller_state[ALARM_ENABLED] is True
    assert coord.controller_state[ALARM_TIME] == "08:00"
    assert coord.controller_state[ALARM_WEEKDAYS] == ()
    assert coord.controller_state[ALARM_WAKE_ACTION] == "flat"
    await coord.async_shutdown()


@pytest.mark.parametrize("alya", [False, True])
async def test_an_empty_alarm_record_shows_no_alarm_time(hass, alya):
    from custom_components.adjustable_bed.beds.langjue import ALARM_TIME

    client = make_client(alarm=bytes.fromhex("5500000032080000000000000000"))
    config = {"protocol_variant": app.ALYA_VARIANT, "product_type": app.PRESETS_ONLY} if alya else {}
    coord, ctrl = await make_controller(hass, client, **config)
    with virtual_clock():
        await ctrl.start_notify()
        await ctrl._refresh_alarm()
    assert coord.controller_state.get(ALARM_TIME) is None
    await coord.async_shutdown()
