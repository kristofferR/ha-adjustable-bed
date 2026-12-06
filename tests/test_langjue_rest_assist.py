"""Frozen Rest Assist frames exercised through the shared P1 codec."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.langjue import ALARM_ENABLED, ALARM_TIME
from custom_components.adjustable_bed.codec import langjue as codec
from custom_components.adjustable_bed.codec.langjue import Op, WireFormat
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_LANGJUE,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PRODUCT_TYPE,
)
from custom_components.adjustable_bed.detection import bed_type_choice, detect_new_bed
from custom_components.adjustable_bed.profiles import langjue as app
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from tests.form_helpers import form_fields, options_of, start_new_bed, suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_langjue import make_client, make_controller, writes

REST = WireFormat.REST_ASSIST
VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/langjue_rest_assist_vectors.json").read_text()
)


def test_rest_assist_frozen_writes():
    setup = (
        codec.handshake(wire=REST),
        codec.bed_frame(Op.VERSION, wire=REST),
        codec.bed_frame(Op.RELEASE_DATE, wire=REST),
        codec.bed_frame(Op.READ_LIGHT, 8, wire=REST),
    )
    assert setup == tuple(bytes.fromhex(row["expected_bytes"]) for row in VECTORS[:4])

    for row in VECTORS[4:40]:
        inputs = row["inputs"]
        count = inputs.get("count") or (inputs["reported_motor_count"] or 2)
        axes = {
            int(index): direction == "up"
            for index, direction in inputs.get("active", {}).items()
        }
        if "index" in inputs:
            axes[inputs["index"]] = inputs.get("direction", "up") == "up"
        assert codec.motion_vector(count, axes, wire=REST) == bytes.fromhex(row["expected_bytes"])

    presets = (
        codec.preset(app.PRESETS["flat"], wire=REST),
        codec.light(True, wire=REST),
        codec.light(False, wire=REST),
        *(codec.preset(app.PRESETS[key], wire=REST) for key in (
            "relax_to_sleep", "zero_g", "reading", "anti_snore", "stretch", "backrest"
        )),
        *(codec.preset(mode, save=save, wire=REST) for mode in app.MEMORY_MODES
          for save in (False, True)),
    )
    assert presets == tuple(bytes.fromhex(row["expected_bytes"]) for row in VECTORS[40:55])

    accessories = (
        codec.massage_level(1, 3, wire=REST),
        codec.massage_level(2, 3, wire=REST),
        codec.massage_level(1, 0, wire=REST),
        codec.massage_level(2, 0, wire=REST),
        codec.massage_level(1, 1, wire=REST),
        codec.massage_level(2, 1, wire=REST),
        codec.bed_frame(Op.MASSAGE_PATTERN, 2, b"\x00\x01", wire=REST),
        codec.bed_frame(Op.MASSAGE_TIMER, 2, b"\x00\x01", wire=REST),
        codec.bed_frame(Op.MASSAGE_PATTERN, 2, b"\x00\x04", wire=REST),
        codec.bed_frame(Op.MASSAGE_TIMER, 2, b"\x00\x03", wire=REST),
        codec.bed_frame(Op.READ_MASSAGE_LEVEL, 1, b"\x01", wire=REST),
        codec.bed_frame(Op.READ_MASSAGE_LEVEL, 1, b"\x02", wire=REST),
        codec.bed_frame(Op.READ_MASSAGE_TIME, wire=REST),
        codec.bed_frame(Op.READ_MASSAGE_STATE, wire=REST),
        codec.clock(datetime(2026, 12, 6, 23, 59, 58), wire=REST),
        codec.bed_frame(Op.READ_ALARM, 1, b"\x00", wire=REST),
        codec.alarm(4, (0, 6), 7, 45, wire=REST),
        codec.alarm(3, (), 8, 5, wire=REST),
        codec.alarm_enabled(bytes((0, 1, 2, 4, 65, 7, 45, 0)), False, wire=REST),
        codec.alarm_enabled(bytes((0, 0, 2, 4, 65, 7, 45, 0)), True, wire=REST),
    )
    assert accessories == tuple(bytes.fromhex(row["expected_bytes"]) for row in VECTORS[55:75])


@pytest.mark.parametrize("row", VECTORS[75:])
def test_rest_assist_frozen_notifications(row):
    reply = codec.notification(bytes.fromhex(row["inputs"]["notification_hex"]), wire=REST)
    assert reply is not None
    if reply.op is Op.HANDSHAKE:
        actual = {"motor_count": reply.decimal_value or 0}
    elif reply.op in (Op.LIGHT, Op.READ_LIGHT):
        actual = {"light_state": reply.payload[0]}
    elif reply.op is Op.READ_MASSAGE_LEVEL:
        level = reply.massage_level
        assert level is not None
        actual = {f"{level[0]}_level": level[1]}
    elif reply.op is Op.READ_MASSAGE_TIME:
        actual = {"timer_code": reply.decimal_value}
    elif reply.op is Op.READ_MASSAGE_STATE:
        actual = {"massage_type": reply.payload[0]}
    else:
        assert reply.op is Op.READ_ALARM
        actual = {"alarm_payload": list(reply.payload)}
    assert actual == row["expected_parse"]


def rest_assist_client(count=5, *, alarm="aa00000032080001020441072d00"):
    client = make_client()
    client.replies.clear()
    client.replies.update({
        bytes.fromhex("aa8d00008108000200007efa1cf7"): bytes.fromhex("aa0000008101")
        + bytes((count,)),
        bytes.fromhex("aa0000008200"): bytes.fromhex("aa0000008200"),
        bytes.fromhex("aa0000008300"): bytes.fromhex("aa0000008300"),
        bytes.fromhex("aa0000001808"): bytes.fromhex("aa000000180102"),
        bytes.fromhex("aa000000320100"): bytes.fromhex(alarm),
    })
    return client


async def test_rest_assist_is_offered_in_discovered_bed_flow(hass):
    info = _make_service_info(name="Smartbed5515000031", manufacturer_data={89: b"\x00"})
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = info
    form = await flow.async_step_bluetooth_confirm()
    assert form["step_id"] == "bluetooth_disambiguate"
    choices = options_of(form_fields(form["data_schema"])["bed_type_choice"])
    assert BED_TYPE_LANGJUE in choices and "smartbed" in choices
    form = await flow.async_step_bluetooth_disambiguate({"bed_type_choice": BED_TYPE_LANGJUE})
    assert form["step_id"] == "bluetooth_confirm"
    assert bed_type_choice(BED_TYPE_LANGJUE, app.REST_ASSIST_VARIANT) in options_of(
        form_fields(form["data_schema"])["bed_type"],
    )


@pytest.mark.parametrize(("profile", "suggestion"), [
    (app.REST_ASSIST_VARIANT, "5515 · Rondure Rt02 Rotobed · Head, Foot, Stand, Lift, Rotate"),
    ("auto", app.PRESETS_ONLY), (app.ALYA_VARIANT, None),
])
async def test_catalog_setup_defaults_follow_each_apps_name_slice(hass, profile, suggestion):
    info = _make_service_info(name="Smartbed5515000031", manufacturer_data={89: b"\x00"})
    detection = detect_new_bed(info)
    assert detection.confidence < 0.7 and BED_TYPE_LANGJUE in (detection.ambiguous_types or ())
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = info
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "discovered", bed_type_choice(BED_TYPE_LANGJUE, profile))
    assert form["step_id"] == "profile_questions"
    assert suggested(form, CONF_PRODUCT_TYPE) == suggestion
    form = await flow.async_step_profile_questions({CONF_PRODUCT_TYPE: "5515"})
    assert form["step_id"] == "finish_settings"
    assert flow._manual_data[CONF_MOTOR_COUNT] == 5
    assert flow._manual_data[CONF_HAS_LIGHT] and flow._manual_data[CONF_HAS_MASSAGE]


@pytest.mark.parametrize(("layout", "variant", "motor", "port"), [
    ("4434", "auto", "lift", 3),
    ("4442", app.REST_ASSIST_VARIANT, "lumbar", 4),
    ("A206", app.ALYA_VARIANT, "legs", 2),
    ("5517", app.REST_ASSIST_VARIANT, "lumbar_lower", 5),
])
async def test_catalog_keeps_original_ports(hass, layout, variant, motor, port):
    count = len(app.CATALOG[layout].slots)
    client = (
        rest_assist_client(count) if variant == app.REST_ASSIST_VARIANT
        else make_client(count, alya=variant == app.ALYA_VARIANT)
    )
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=variant, product_type=layout,
    )
    try:
        with virtual_clock():
            await bed.start_notify()
            client.write_gatt_char.reset_mock()
            spec = next(spec for spec in bed.motor_control_specs if spec.key == motor)
            assert spec.timed_move_fn is not None
            await spec.timed_move_fn(bed, True, 1)
        [motion, release] = [frame for frame, response in writes(client) if not response]
        assert motion[5 + port] == 0x85
        assert motion[6:] == bytes([0x83] * (port - 1) + [0x85] + [0x83] * (count - port))
        assert release[6:] == b"\x83" * count
    finally:
        await coordinator.async_shutdown()


async def test_rotobed_covers_write_each_direction_and_release(hass):
    client = rest_assist_client()
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    try:
        with virtual_clock():
            await bed.start_notify()
            assert writes(client) == [(bytes.fromhex(row["expected_bytes"]), True) for row in VECTORS[:4]]
            client.write_gatt_char.reset_mock()
            assert [spec.key for spec in bed.motor_control_specs] == ["back", "legs", "stand", "lift", "rotate"]
            for spec in bed.motor_control_specs:
                assert spec.stop_scope == "side"
                assert spec.timed_move_fn is not None
                await spec.timed_move_fn(bed, True, 1)
                await spec.timed_move_fn(bed, False, 1)
        directions = VECTORS[25:35]
        release = (bytes.fromhex(VECTORS[24]["expected_bytes"]), False)
        assert writes(client) == [
            expected
            for row in directions
            for expected in ((bytes.fromhex(row["expected_bytes"]), False), release)
        ]
    finally:
        await coordinator.async_shutdown()


async def test_a_short_receiver_still_controls_slots_inside_its_report(hass):
    client = rest_assist_client(0)
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    try:
        with virtual_clock():
            await bed.start_notify()
            client.write_gatt_char.reset_mock()
            rotate = next(spec for spec in bed.motor_control_specs if spec.key == "rotate")
            with pytest.raises(ServiceValidationError) as error:
                await rotate.open_fn(bed)
            assert error.value.translation_key == "langjue_motor_slot_unavailable"
            await bed.move_feet_down()
        assert writes(client) == [
            (bytes.fromhex("aaeb010001028368"), False),
            (bytes.fromhex("aaeb010001028368"), False),
            (bytes.fromhex("aa06010001028383"), False),
        ]
    finally:
        await coordinator.async_shutdown()


async def test_rest_assist_gates_movement_until_release_date_reply(hass):
    client = rest_assist_client()
    client.replies.pop(bytes.fromhex("aa0000008300"))
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    try:
        with virtual_clock(), pytest.raises(ServiceValidationError) as startup:
            await bed.start_notify()
        assert startup.value.translation_key == "langjue_startup_incomplete"
        with pytest.raises(ConnectionError):
            await bed.move_head_up()
        assert len(writes(client)) == 3
        assert all(response for _, response in writes(client))
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("disconnect", [False, True])
async def test_rotobed_overlapping_holds_release_all_and_never_resume(hass, disconnect):
    client = rest_assist_client()
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    client_frames = asyncio.Queue()
    try:
        with virtual_clock():
            await bed.start_notify()
            client.write_gatt_char.reset_mock()

            async def capture(_char, frame, *, response):
                assert not response
                client_frames.put_nowait((frame, asyncio.get_running_loop().time()))

            client.write_gatt_char.side_effect = capture
            with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
                foot = asyncio.create_task(coordinator.async_execute_stream_member(
                    motor="legs", resource="motor:legs", action="down", duration_s=5,
                    lease=HoldLease("foot", 1, "down", 5),
                ))
                frame, start = await asyncio.wait_for(client_frames.get(), 1)
                assert frame == bytes.fromhex("aa74010001058368838383")
                rotate = asyncio.create_task(coordinator.async_execute_stream_member(
                    motor="rotate", resource="motor:rotate", action="up", duration_s=5,
                    lease=HoldLease("rotate", 1, "up", 5),
                ))
                frame, joined = await asyncio.wait_for(client_frames.get(), 1)
                assert frame == bytes.fromhex("aa76010001058368838385")
                assert joined - start < 0.5
                refresh, refreshed = await asyncio.wait_for(client_frames.get(), 1)
                assert refresh == frame and refreshed - joined == pytest.approx(0.5)
                if disconnect:
                    client.is_connected = False
                    coordinator._on_disconnect(client)
                    replacement = rest_assist_client()
                    coordinator._client = replacement
                    coordinator._controller = bed
                    await asyncio.gather(foot, rotate, return_exceptions=True)
                    replacement.write_gatt_char.assert_not_awaited()
                    assert client_frames.empty()
                else:
                    await coordinator.async_release_hold("rotate", 1)
                    release, _ = await asyncio.wait_for(client_frames.get(), 1)
                    assert release == bytes.fromhex("aa8f010001058383838383")
                    await asyncio.gather(foot, rotate)
                    assert client_frames.empty()
    finally:
        await coordinator.async_shutdown()


async def test_rest_assist_accessories_and_alarm_payload(hass):
    client = rest_assist_client(alarm="aa00000032080001020441072d00aa")
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    try:
        with virtual_clock():
            await bed.start_notify()
            assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
            client.write_gatt_char.reset_mock()
            await bed.lights_on()
            with pytest.raises(ServiceValidationError) as gate:
                await bed.preset_flat()
            assert gate.value.translation_key == "langjue_control_cooldown"
            await bed.preset_reading()  # Separate preset throttle.
            await asyncio.sleep(0.5)
            await bed.preset_flat()
            await bed.preset_memory(3)
            await bed.program_memory(3)
            await bed._set_massage_power(True)
            assert coordinator.controller_state[MASSAGE_ACTIVE] is True
            assert coordinator.controller_state[MASSAGE_TIMER_MINUTES] == 10
            await bed._set_massage_power(False)
            assert coordinator.controller_state[MASSAGE_ACTIVE] is False
            await bed._refresh_alarm()
            assert coordinator.controller_state[ALARM_ENABLED] is True
            assert coordinator.controller_state[ALARM_TIME] == "07:45"
            await bed._set_alarm_enabled(False)
        assert writes(client) == [
            (bytes.fromhex(frame), False) for frame in (
                "aa010000100101", "aa020000020102", "aa800000020180",
                "aa070000020107", "aa070000040107",
            )
        ] + [
            (bytes.fromhex(frame), True) for frame in (
                "aa02000020020101", "aa03000020020201",
                "aa01000021020001", "aa01000022020001",
                "aa01000020020100", "aa02000020020200",
                "aa000000320100", "aa000000320100", "aa25000031080000020441072d00aa",
                "aa000000320100",
            )
        ]
    finally:
        await coordinator.async_shutdown()


async def test_zone_command_uses_massage_feedback_received_during_the_write(hass):
    client = rest_assist_client()
    coordinator, bed = await make_controller(
        hass, client, protocol_variant=app.REST_ASSIST_VARIANT, product_type="5515",
    )
    try:
        with virtual_clock():
            await bed.start_notify()
            receiver, on_notify = client.start_notify.await_args.args
            on_notify(receiver, bytearray.fromhex("aa00000028020101"))
            on_notify(receiver, bytearray.fromhex("aa00000028020201"))
            assert coordinator.controller_state[MASSAGE_ACTIVE] is True

            async def write(_char, frame, *, response):
                assert response and frame == bytes.fromhex("aa01000020020100")
                on_notify(receiver, bytearray.fromhex("aa00000028020200"))

            client.write_gatt_char.side_effect = write
            await bed.set_massage_intensity("head", 0)
        assert coordinator.controller_state[massage_intensity("head")] == 0
        assert coordinator.controller_state[massage_intensity("foot")] == 0
        assert coordinator.controller_state[MASSAGE_ACTIVE] is False
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("payload", [
    b"", bytes((0, 1, 0, 4, 65, 7, 45, 0)), bytes((0, 1, 2, 0, 65, 7, 45, 0)),
])
def test_rest_assist_empty_alarm_cannot_be_toggled(payload):
    assert not codec.has_alarm(payload, wire=REST)
    with pytest.raises(ValueError, match="recognized alarm"):
        codec.alarm_enabled(payload, True, wire=REST)
