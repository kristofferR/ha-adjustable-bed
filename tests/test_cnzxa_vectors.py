"""Frozen ZXA frame examples and state-dependent controls through the factory."""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.cnzxa import controller
from custom_components.adjustable_bed.beds.cnzxa import state as st
from custom_components.adjustable_bed.beds.cnzxa.reports import Transfer, summary_slot
from custom_components.adjustable_bed.codec import cnzxa as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_CNZXA,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.cnzxa_vectors import REJECTED, SCENES, TX
from tests.hold_lease_wire import virtual_clock

ADDRESS = "AA:BB:CC:DD:EE:FF"
LAYOUTS = json.loads((Path(__file__).parent / "fixtures/wire_inputs/cnzxa.json").read_text())[
    "scenarios"
]


@pytest.mark.parametrize("route,seq,command,payload,expected", TX)
def test_commands(route, seq, command, payload, expected):
    assert codec.frame(
        codec.Path(route), seq, codec.Command[command], bytes.fromhex(payload)
    ) == bytes.fromhex(expected)


@pytest.mark.parametrize("command,malformed", REJECTED)
def test_invalid_side_or_unreachable_setting(command, malformed):
    wire = bytes.fromhex(malformed)
    with pytest.raises(ValueError):
        codec.frame(codec.Path.DUAL, wire[2], codec.Command[command], wire[10:])


def advertisement(name):
    return SimpleNamespace(
        address=ADDRESS,
        name=name,
        device=SimpleNamespace(name=name, address=ADDRESS),
        advertisement=SimpleNamespace(local_name=name),
        manufacturer_data={},
        service_uuids=[codec.SERVICE],
        rssi=-50,
        connectable=True,
    )


@pytest.mark.parametrize("scenario", LAYOUTS)
async def test_setup(hass, scenario):
    layout = LAYOUTS[scenario]
    info = advertisement(layout["factory_kwargs"]["device_name"])
    result = detect_bed_type_detailed(info)
    assert BED_TYPE_CNZXA in (result.bed_type, *(result.ambiguous_types or []))
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {CONF_BED_TYPE: BED_TYPE_CNZXA, CONF_ADDRESS: ADDRESS}
    flow._discovery_info = info
    await flow.async_step_profile_questions()
    flow._async_finish_family_route = AsyncMock()
    await flow.async_step_profile_questions(
        {CONF_PRODUCT_TYPE: layout["entry_data"]["product_type"]}
    )
    assert layout["entry_data"].items() <= flow._manual_data.items()
    assert flow._manual_data["disable_angle_sensing"] == (
        not layout["entry_data"]["product_type"].startswith(("zxal", "zxap"))
    )


@pytest.mark.parametrize("name", ["ZXAD_1", "Other"])
def test_shared_service_does_not_identify_bed(name):
    result = detect_bed_type_detailed(advertisement(name))
    assert BED_TYPE_CNZXA not in (result.bed_type, *(result.ambiguous_types or []))


class Bed:
    def __init__(self, key):
        self.writer = SimpleNamespace(uuid=codec.WRITE, handle=2, properties=["write"])
        self.notifier = SimpleNamespace(uuid=codec.NOTIFY, handle=4, properties=["notify"])
        self.client = SimpleNamespace(
            address=ADDRESS,
            is_connected=True,
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
            disconnect=AsyncMock(),
            write_gatt_char=AsyncMock(),
            services=[
                SimpleNamespace(uuid=codec.SERVICE, characteristics=[self.writer, self.notifier])
            ],
        )
        entry = next(
            s["entry_data"] for s in LAYOUTS.values() if s["entry_data"]["product_type"] == key
        )
        self.owner = Mock(
            spec=AdjustableBedCoordinator,
            client=self.client,
            address=ADDRESS,
            cancel_command=asyncio.Event(),
            connection_generation=1,
            entry=SimpleNamespace(data=entry),
            hass=SimpleNamespace(
                async_create_task=asyncio.create_task,
                async_add_import_executor_job=AsyncMock(return_value=controller),
            ),
        )
        self.state = {}
        self.owner.handle_controller_state_updates.side_effect = self.update

    def update(self, *updates):
        self.state.update((u.key, u.value) for u in updates)

    async def start(self):
        self.ctrl = await create_controller(self.owner, BED_TYPE_CNZXA, None, self.client)
        await self.ctrl.start_notify()
        self.link = self.ctrl.live()
        self.link.wake_read = True
        self.buttons = {b.key: b for b in self.ctrl.controller_button_specs}
        self.client.write_gatt_char.reset_mock()
        return self

    @property
    def writes(self):
        return tuple(c.args[1].hex().upper() for c in self.client.write_gatt_char.call_args_list)

    def notify(self, option, values, size=78):
        packet = bytearray(size)
        packet[:2] = b"\xa5\x23"
        packet[7:9] = option.to_bytes(2)
        for i, n in values.items():
            packet[i] = n
        char, callback = self.client.start_notify.await_args.args
        if self.ctrl.profile.path in (codec.Path.AIR, codec.Path.HEATED):
            packet = bytes(11) + packet
        callback(char, bytearray(packet))

    async def press(self, name, *, confirm=False):
        btn = self.buttons["cnzxa_" + name]
        press = btn.confirmed_press_fn if confirm else btn.press_fn
        assert press is not None
        await press(self.ctrl)


@pytest.mark.parametrize("key,click,scene,strengths,saved,between,writes", SCENES)
async def test_feedback_decides_every_tap(key, click, scene, strengths, saved, between, writes):
    bed = await Bed(key).start()
    if saved:
        bed.link.frame.saved = "waist_traction"
    if strengths:
        bed.notify(0x0580, {13: strengths[0], 14: strengths[1]})
    bed.notify(0x0680, {68: scene})
    if click == "massage":
        await bed.ctrl.massage_toggle()
        if between is not None:
            if between:
                bed.notify(0x0680, {68: 0x12})
            await bed.ctrl.massage_toggle()
    else:
        await bed.press("toggle" if click == "scene" else "scene_sleep")
    assert bed.writes == writes
    bed.ctrl.on_disconnect()


@pytest.mark.parametrize(
    "key,mask,mode,frame",
    [
        ("zxae_right", 1, 0, "A521010600090303A1000101"),
        ("zxae_right", 1, 2, "A5210106000E0303A1000100"),
        ("zxae_right", 3, 0, "A521010600510302A2000101"),
        ("zxai_right", 1, 0, "A521010600510302A2000101"),
        ("zxae_left", 1, 0, "A5210106006E0302A2000201"),
    ],
)
async def test_side_queue_or_active_stop(key, mask, mode, frame):
    bed = await Bed(key).start()
    bed.notify(0x01A4, {35: mask, 36: 1, 44: 2})
    bed.notify(0x02A4, {10: bed.ctrl.profile.side, 22: 1, 23: 1, 24: mode})
    await bed.press("fit")
    assert bed.writes == (frame,)
    bed.ctrl.on_disconnect()


async def test_a_write_that_stop_interrupts_still_counts_once_it_reached_the_bed():
    bed = await Bed("zxap").start()
    bed.notify(0x0680, {68: 0})
    link = bed.link

    async def write(*_args, **_kwargs):
        # Stop cancels the running command; the write itself still finishes.
        bed.owner.cancel_command.set()
        running.cancel()
        await asyncio.sleep(0)

    bed.client.write_gatt_char.side_effect = write
    alarm = AlarmRequest(
        enabled=True, hour=7, wake_action="wake_up", weekdays=(0,), reference_time=datetime(2026, 1, 1)
    )
    for command in (lambda: bed.ctrl.configure_alarm(alarm), lambda: bed.ctrl.scene(link, "waist_traction")):
        bed.owner.cancel_command.clear()
        running = asyncio.create_task(command())
        with contextlib.suppress(asyncio.CancelledError):
            await running
    assert len(bed.writes) == 2
    # The alarm is read back, and the chosen scene is the remembered one.
    assert not link.wake_read
    assert bed.ctrl.saved_scene == "waist_traction"
    bed.ctrl.on_disconnect()


async def test_side_gates_and_link_ownership():
    bed = await Bed("zxai").start()
    assert bed.buttons.keys() == {"cnzxa_reset"}
    with pytest.raises(ServiceValidationError):
        await bed.press("reset")
    assert not bed.writes
    await bed.press("reset", confirm=True)
    assert bed.writes == ("A5210105001D0305A40003",)
    bed.ctrl.on_disconnect()
    bed = await Bed("zxai_right").start()
    bed.notify(0x02A4, {10: 1, 22: 1, 27: 1, 30: 2})
    with pytest.raises(ServiceValidationError):
        await bed.ctrl.switch("automatic_air", True)
    await bed.press("waist_up")
    assert bed.writes == ("A521010D00140301A100010201000000000105",)
    stale = bed.link
    char, callback = bed.client.start_notify.await_args.args
    bed.ctrl.on_disconnect()
    bed.owner.connection_generation += 1
    await bed.ctrl.start_notify()
    callback(char, bytearray.fromhex("0000000000000002a40001") + bytearray(35))
    assert not bed.ctrl.live().sides
    with pytest.raises(BedNotConnectedError):
        await bed.ctrl.send(stale, codec.Command.STOP, b"\1\0", cleanup=True)
    with pytest.raises(ServiceValidationError):
        await bed.press("waist_up")
    assert len(bed.writes) == 1
    bed.ctrl.on_disconnect()


async def test_occupancy_consent_fault_and_release():
    with virtual_clock():
        bed = await Bed("classic").start()
        bed.notify(0x01A4, {33: 1})
        with pytest.raises(ServiceValidationError):
            await bed.press("reset", confirm=True)
        assert not bed.writes
        bed.ctrl.on_disconnect()
        bed = await Bed("zxan").start()
        bed.notify(0x01A4, {33: 1, 53: 1})
        bed.notify(0x0AA4, {61: 2})
        with pytest.raises(ServiceValidationError):
            await bed.ctrl.choose("heat", "high")
        with pytest.raises(ServiceValidationError):
            await bed.press("waist_up")
        await bed.press("consent", confirm=True)
        bed.notify(0x01A4, {33: 0})
        with pytest.raises(ServiceValidationError):
            await bed.press("waist_up")
        assert not bed.writes
        bed.notify(0x01A4, {33: 1, 53: 1})
        await bed.ctrl.hold_control("waist_up", 500)
        assert [w[14:] for w in bed.writes] == ["02A100FF0301B1", "03A100", "03A100"]
        bed.ctrl.on_disconnect()


@pytest.mark.parametrize("key,op,base", [("zxao", 0x01A4, 102), ("zxap", 0x0180, 10)])
async def test_embedded_sleep_sensor_offsets(key, op, base):
    bed = await Bed(key).start()
    bed.notify(op, {10: 1, 12: 74, 13: 17, 102: 1, 104: 91, 105: 12}, 126)
    assert bed.state[st.HEART["left"]] == (91 if base == 102 else 74)
    bed.notify(op, {base: 0}, 126)
    assert bed.state[st.PRESENCE["left"]] == (key == "zxao")
    bed.ctrl.on_disconnect()


@pytest.mark.parametrize("path", [codec.Path.MONITOR, codec.Path.HEATED, codec.Path.FRAME])
async def test_fragmented_reports(path):
    transfer = Transfer(path)
    sent = []

    async def send(op, body):
        sent.append(body.hex())
        transfer.arm(op, body)

        def feed(hex_data):
            raw = bytes.fromhex(hex_data)
            if path == codec.Path.HEATED:
                raw = bytes(11) + raw
            assert transfer.feed(raw, codec.normalize(path, raw))

        if op == codec.Command.REPORT:
            feed("A523010C0000030383000120000100000002")
        elif body == b"\1":
            feed("A5230113000003048300011F8B08000000000002FF")
            assert transfer.feed(bytes.fromhex("AB562A4E"), b"")
        elif body == b"\2":
            feed("A523011700000304830001CE2F4A55B2B230AC05003F616E440C000000")
        else:
            feed("A523011D000003048300")

    result = await transfer.modern(send, 1, 1, date(2026, 12, 20), False)
    assert result == {"available": True, "report": '{"score":81}'}
    assert sent == ["01011a0c14", "01", "02", "ff"]


def test_summary_and_odd_prefix():
    packet = bytes.fromhex("a5230116000003098300") + bytes(range(18))
    assert summary_slot(packet, 2, 2) == "0203"
    assert summary_slot(packet, 1, 1) == "0607"
    assert summary_slot(packet[:-1], 1, 1) is None
    assert codec.normalize(codec.Path.MONITOR, b"\x00" + packet) == packet
    assert codec.normalize(codec.Path.MONITOR, bytes.fromhex("0a5110") + packet) == b""


@pytest.mark.parametrize("configured", [None, "cnzxa", "other"])
async def test_report_continuations_never_enter_captures(hass, configured, caplog):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
    from custom_components.adjustable_bed.redaction import REDACTED

    owner = (
        SimpleNamespace(bed_type=configured, address=ADDRESS, controller=None)
        if configured
        else None
    )
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=owner)
    runner._client = SimpleNamespace(
        services=[
            SimpleNamespace(
                uuid=codec.SERVICE, characteristics=[SimpleNamespace(uuid=codec.NOTIFY)]
            )
        ]
    )
    for sample in (bytes.fromhex("a5230113000003048300011f8b08"), b"continuation"):
        await runner._handle_notification(codec.NOTIFY, sample)
        assert runner._notifications[-1].data_hex == REDACTED
        assert sample.hex() not in caplog.text


@pytest.mark.parametrize(
    "key,position,summary",
    [
        ("zxam", 2, False),
        ("zxao", 2, True),
        ("zxan2", 2, False),
        ("zxal", 1, False),
        ("zxap", 1, True),
        ("zxap2", 1, False),
    ],
)
async def test_registered_report_targets_one_sleeper(hass, key, position, summary):
    from unittest.mock import patch

    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_generic_services import select

    await async_register_services(hass)
    bed = await Bed(key).start()
    co = bed.owner
    co.capability_controller = co.controller = bed.ctrl
    co.stop_epoch = 0
    co.controller_side = None
    co.bed_type = BED_TYPE_CNZXA

    async def execute(command, **kwargs):
        await command(bed.ctrl)

    co.async_execute_controller_command = AsyncMock(side_effect=execute)

    def reply(char, packet, **kwargs):
        if packet[7:9] == b"\x09\x83":
            bed.notify(0x0983, {3: 22}, 28)
        else:
            bed.notify(0x0383, {3: 12, 10: 2, 13: position, 17: 0}, 18)

    bed.client.write_gatt_char.side_effect = reply
    try:
        with patch("custom_components.adjustable_bed.services._resolve_sided_targets") as resolved:
            select(resolved, (co, bed.ctrl))
            result = await hass.services.async_call(
                "adjustable_bed",
                "cnzxa_sleep_report",
                {"device_id": "bed", "period": "month", "sleeper": "left", "date": "2026-12-20"},
                blocking=True,
                return_response=True,
            )
        assert result["available"] is False
        assert [w[14:] for w in bed.writes] == (["098300"] if summary else []) + [
            f"0383000{position}021A0C01"
        ]
    finally:
        bed.ctrl.on_disconnect()


def test_pressure_history_side_and_sensor_byte_order():
    packed = bytes.fromhex(
        "0000000000000001A40002090000000000000000E803FFFF0080D00700000000000D0500000600000000000A0014001E0028003203000402580000025A010001001205030000000000000000000000000000000000001234"
    )
    air = st.Air.parse(packed, prior=2)
    assert air.pressure == {"air": [1, 0, 0, 2], "waist": 2, "surface": [10, 30, 50, 25], "pose": 2}
    assert (
        air.occupied,
        air.auto,
        air.keep,
        air.flat,
        air.flat_time,
        air.interval,
        air.settings["sore_remaining"],
    ) == (True, True, True, True, 600, 12, 4660)
    assert st.Air.parse(packed).waist == 0
    history = bytes.fromhex(
        "0000000000000001A500000A0014001E00280032FFFF03E8FC188000000100020003000400050000000100020003"
    )
    assert st.history(history, 1)["before"] == {
        "air": [-0.001, 1, -1, -32.768],
        "surface": [10, 20, 50, 25],
    }
    side = st.Dual.parse(
        bytes.fromhex(
            "0000000000000002A40002E8032A00EAFF00000000010103054B0302260012580220000000002A0000801500FFFF"
        )
    )
    assert side.pressure == {
        "resistance": 500,
        "air": [2, -1],
        "before_after": [2, 0, 1, 0],
        "action": "inflating",
    }
    assert (side.waist, side.keep, side.strength, side.flat_time, side.interval) == (
        2,
        True,
        2,
        600,
        32,
    )
    for big, power, pressure in ((True, 258, 17), (False, 513, 273)):
        readings = st.Sleeper().read(bytes.fromhex("01094A100102070203041101"), None, 0, big=big)
        values = {u.key: u.value for u in readings}
        assert values[st.VITALS[None]]["power"] == power
        assert values[st.VITALS[None]]["pressure"] == pressure


async def test_disconnect_aborts_partial_report_and_drops_old_listener():
    bed = await Bed("zxam").start()
    char, old = bed.client.start_notify.await_args.args
    started = asyncio.Event()

    def reply(_writer, packet, **kwargs):
        if packet[7:9] == b"\x03\x83":
            bed.notify(0x0383, {3: 12, 10: 1, 13: 2, 17: 1}, 18)
        else:
            old(char, bytearray.fromhex("A5230113000003048300011F8B08000000000002FF"))
            started.set()

    bed.client.write_gatt_char.side_effect = reply
    task = asyncio.create_task(bed.ctrl.report("day", "left", None, 0))
    await asyncio.wait_for(started.wait(), 1)
    assert bed.link.transfer and bed.link.transfer.partial
    bed.ctrl.on_disconnect()
    with pytest.raises((ServiceValidationError, BedNotConnectedError)):
        await task
    bed.client.write_gatt_char.side_effect = None
    bed.owner.connection_generation += 1
    await bed.ctrl.start_notify()
    link = bed.ctrl.live()
    link.transfer = Transfer(codec.Path.MONITOR)
    link.transfer.arm(codec.Command.REPORT, b"\x01\x01")
    old(char, bytearray.fromhex("A523010C0000030383000120000100000002"))
    assert link.transfer.inbox.empty()
    bed.ctrl.on_disconnect()


async def test_packet_name_and_conflicting_cached_identity(hass):
    info = advertisement("Bedroom")
    info.advertisement = SimpleNamespace(local_name="ZXAP2_1", platform_data=(1,))
    result = detect_bed_type_detailed(info)
    assert BED_TYPE_CNZXA in (result.bed_type, *(result.ambiguous_types or []))
    data = {CONF_ADDRESS: ADDRESS}
    from custom_components.adjustable_bed.setup_questions import _cnzxa_seed

    assert _cnzxa_seed(hass, data, info)["ble_device_name"] == "ZXAP2"
    bed = Bed("zxap2")
    ctrl = await create_controller(
        bed.owner,
        BED_TYPE_CNZXA,
        None,
        bed.client,
        advertisement_name=info.name,
        advertisement_local_name="ZXAP2_1",
    )
    assert ctrl.profile.key == "zxap2"
    info.name = "ZXAP2"
    assert _cnzxa_seed(hass, data, info)["ble_device_name"] == "ZXAP2"
    for info.name in ("ZXAP", "ZXAP2_10", "ZXAP2_2"):
        assert not _cnzxa_seed(hass, data, info)["ble_device_name"]
    info.name = "ZXAE_1"
    result = detect_bed_type_detailed(info)
    assert BED_TYPE_CNZXA not in (result.bed_type, *(result.ambiguous_types or []))
    assert not _cnzxa_seed(hass, data, info)["ble_device_name"]
    with pytest.raises(BedNotConnectedError):
        await create_controller(
            bed.owner,
            BED_TYPE_CNZXA,
            None,
            bed.client,
            advertisement_name=info.name,
            advertisement_local_name="ZXAP2_1",
        )


def test_model_name_matters_even_when_routes_are_shared():
    from custom_components.adjustable_bed.profiles.cnzxa import receiver

    assert receiver("ZXAN2_1", "ZXAN2") == "ZXAN"
    assert not receiver("ZXAN2_1", "ZXAN")


@pytest.mark.parametrize("report", ["new_angles", "moving", "expired"])
async def test_partial_target_checks_the_other_angles_at_the_writer(report):
    with virtual_clock():
        bed = await Bed("zxal").start()
        try:
            bed.notify(0x0680, {62: 10, 64: 5})
            async with bed.ctrl.ble_lock:
                move = asyncio.create_task(bed.ctrl.set_motor_position("legs", 15))
                await asyncio.sleep(32 if report == "expired" else 0.6)
                if report == "new_angles":
                    bed.notify(0x0680, {62: 14, 64: 5, 66: 3})
                elif report == "moving":
                    bed.notify(0x0680, {69: 1})
            if report == "new_angles":
                await move
                assert bed.writes[-1][14:] == "0181000E000F000300"
            else:
                with pytest.raises(ServiceValidationError):
                    await move
                assert not bed.writes
        finally:
            bed.ctrl.on_disconnect()


async def test_stop_invalidates_pending_frame_angles():
    with virtual_clock():
        bed = await Bed("zxal").start()
        try:
            bed.notify(0x0680, {62: 10, 64: 5})
            await bed.ctrl.set_motor_position("back", 30)
            assert bed.link.frame.angles["back"] == 10
            await bed.ctrl.stop_all()
            with pytest.raises(ServiceValidationError):
                await bed.ctrl.set_motor_position("legs", 15)
            assert len(bed.writes) == 2
            await asyncio.sleep(3)
            bed.notify(0x0680, {62: 14, 64: 5})
            await bed.ctrl.set_motor_position("legs", 15)
            assert bed.writes[-1][14:] == "0181000E000F000000"
        finally:
            bed.ctrl.on_disconnect()


async def test_report_cancellation_fences_old_packets_and_recovers_session():
    bed = await Bed("zxam").start()
    try:
        waiting = asyncio.Event()

        def reply(_writer, packet, **kwargs):
            bed.notify(0x0383, {3: 12, 10: 1, 13: 1, 17: 1}, 18)
            waiting.set()

        bed.client.write_gatt_char.side_effect = reply
        task = asyncio.create_task(bed.ctrl.report("day", "left", None, 0))
        await asyncio.wait_for(waiting.wait(), 1)
        assert bed.link.transfer and bed.link.transfer.inbox.empty()
        bed.owner.cancel_command.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        bed.owner.cancel_command.clear()
        bed.notify(0x0383, {3: 12, 10: 1, 13: 2, 17: 1}, 18)
        with pytest.raises(ServiceValidationError):
            await bed.ctrl.report("day", "right", None, 0)
        assert len(bed.writes) == 1
        await asyncio.sleep(0)
        bed.owner.async_recover_unresponsive_session.assert_awaited_once()
    finally:
        bed.ctrl.on_disconnect()


async def test_heated_partition_write_gates_next_report():
    bed = await Bed("zxan2").start()
    try:
        await bed.ctrl.choose("partition", "single")
        with pytest.raises(ServiceValidationError):
            await bed.ctrl.report("day", "left", None, 0)
        assert len(bed.writes) == 1
    finally:
        bed.ctrl.on_disconnect()


@pytest.mark.parametrize("global_stop", [False, True])
@pytest.mark.parametrize("right", ["fresh", "absent", "stale"])
async def test_retained_right_uses_left_queue_and_numeric_destination(global_stop, right):
    bed = await Bed("zxai_right").start()
    try:
        bed.notify(0x01A4, {35: 2, 36: 1, 44: 2})
        bed.notify(0x02A4, {10: 2, 22: 1, 23: 1})
        if right == "fresh":
            bed.notify(0x02A4, {10: 1, 22: 1, 23: 1}, 33)
        elif right == "stale":
            bed.notify(0x02A4, {10: 1, 22: 1, 23: 1, 24: 2}, 33)
            bed.link.last_status -= 20
        if right != "fresh":
            with pytest.raises(ServiceValidationError):
                await bed.press("flat", confirm=True)
        if global_stop:
            await bed.ctrl.stop_all()
        else:
            await bed.press("fit")
        assert bed.writes == ("A521010600090303A1000101",)
    finally:
        bed.ctrl.on_disconnect()


async def test_cancel_while_waiting_for_lane_keeps_partition():
    bed = await Bed("zxan2").start()
    try:
        bed.link.partition = 2
        async with bed.ctrl.ble_lock:
            task = asyncio.create_task(bed.ctrl.choose("partition", "single"))
            await asyncio.sleep(0)
            bed.owner.cancel_command.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not bed.writes and bed.link.partition == 2
    finally:
        bed.ctrl.on_disconnect()


@pytest.mark.parametrize("interrupt", ["stop", "button"])
async def test_health_check_survives_being_dropped_from_the_queue(hass, interrupt):
    bed = Bed("zxaa")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_CNZXA, **bed.owner.entry.data},
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = bed.client
    ctrl = await create_controller(coordinator, BED_TYPE_CNZXA, None, bed.client)
    coordinator._controller = ctrl

    async def busy(_controller):
        await coordinator.cancel_command.wait()

    async def button(_controller):
        return

    with virtual_clock():
        try:
            await ctrl.start_notify()
            running = asyncio.create_task(coordinator.async_execute_controller_command(busy))
            await asyncio.sleep(6)  # The five-second check now waits behind ``busy``.
            bed.client.write_gatt_char.assert_not_awaited()
            if interrupt == "stop":
                await coordinator.async_stop_command()
            else:
                await coordinator.async_execute_controller_command(button)
            await running
            bed.client.write_gatt_char.reset_mock()
            await asyncio.sleep(12)
            assert len(bed.writes) >= 2
        finally:
            await coordinator.async_shutdown()


async def test_date_ack_before_submission_cannot_seed_another_transfer():
    bed = await Bed("zxam").start()
    try:

        def reply(_writer, packet, **kwargs):
            bed.notify(0x0383, {3: 12, 10: 1, 13: 2, 17: 0}, 18)
            bed.notify(0x0383, {3: 12, 10: 1, 13: 2, 17: 3}, 18)

        bed.client.write_gatt_char.side_effect = reply
        async with bed.ctrl.ble_lock:
            task = asyncio.create_task(bed.ctrl.report("day", "left", None, 0))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            bed.notify(0x0383, {3: 12, 10: 1, 13: 2, 17: 3}, 18)
            assert bed.link.transfer and bed.link.transfer.inbox.empty()
        assert await asyncio.wait_for(task, 1) == {"available": False}
        assert len(bed.writes) == 1
    finally:
        bed.ctrl.on_disconnect()


async def test_report_timeout_discards_racing_reply_but_retains_fragments():
    transfer = Transfer(codec.Path.MONITOR)
    transfer.arm(codec.Command.SUMMARY, b"")
    summary = bytes.fromhex("A5230116000003098300") + bytes(18)
    asyncio.get_running_loop().call_soon(transfer.feed, summary, summary)
    with pytest.raises(TimeoutError):
        await transfer.receive(0)
    assert transfer.inbox.empty()

    transfer.index = transfer.total = 1
    transfer.arm(codec.Command.PACKAGE, b"\x01")
    partial = bytes.fromhex("A5230107000003048300011F")
    assert transfer.feed(partial, partial)
    with pytest.raises(TimeoutError):
        await transfer.receive(0)
    assert not transfer.feed(b"\xff", b"")
    transfer.arm(codec.Command.PACKAGE, b"\x01")
    assert transfer.feed(b"\x8b", b"")
    assert await transfer.receive(1) == partial + b"\x8b"
