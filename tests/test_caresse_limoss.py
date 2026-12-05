"""Frozen Caresse Limoss frames and runtime tests."""

import asyncio
from itertools import count
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.fsm_relax import caresse as runtime
from custom_components.adjustable_bed.beds.fsm_relax.caresse import CaresseController
from custom_components.adjustable_bed.beds.fsm_relax.controller import FsmRelaxSetup
from custom_components.adjustable_bed.beds.fsm_relax.state import FsmRelaxSession
from custom_components.adjustable_bed.codec import limoss as codec
from custom_components.adjustable_bed.const import BED_TYPE_CARESSE_LIMOSS, BED_TYPE_LIMOSS
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profiles.limoss import CARESSE
from tests.hold_lease_wire import virtual_clock
from tests.limoss_vectors import CARESSE_VECTORS
from tests.test_fsm_relax import make_controller as make_fsm_controller


@pytest.mark.parametrize(
    ("body", "frame"), [(body, frame) for name, body, _, frame in CARESSE_VECTORS if name.startswith("V-rx")],
)
def test_frozen_caresse_replies_reassemble(body, frame):
    expected = bytes.fromhex(frame)
    parser = codec.StreamParser(verify=CARESSE.verify_notifications)
    assert parser.feed(bytes.fromhex("00 01") + expected[:5]) == []
    assert parser.feed(expected[5:]) == [bytes.fromhex(body)]


async def _make_caresse(setup=None, *, key_count=8, mem=2):
    original = make_fsm_controller(cap=None)
    coordinator = original._coordinator
    client = coordinator.client
    client.services[0].characteristics[0].properties = ["notify", "write-without-response"]
    controller = CaresseController(
        coordinator, setup=setup or FsmRelaxSetup("bed"), session=FsmRelaxSession(),
    )
    coordinator.controller = controller
    await controller.start_notify()
    callback = client.start_notify.await_args.args[1]
    data = codec.frame(bytes((2, key_count, 0, 0, mem)), 12)
    callback(None, bytearray(data[:5]))
    assert not controller._live_capabilities
    callback(None, bytearray(data[5:]))
    return controller, coordinator


def test_caresse_key_order_is_independent_from_fsm_relax():
    assert tuple(CARESSE.layouts["chair/04"]) == (0x12, 0x13, 0x22, 0x23, 0x50, 0x51)
    assert CARESSE.layouts["chair/06"] == CARESSE.layouts["chair/08"] == (
        0x12, 0x13, 0x22, 0x23, 0x50, 0x51, 0x32, 0x33,
    )
    assert CARESSE.layouts["keyboard/06/1"] == (0x12, 0x13, 0x22, 0x23, 0x32, 0x33, 0x70, 0x54)


async def test_caresse_uses_frozen_key_and_release_frames(monkeypatch):
    monkeypatch.setattr(runtime, "_COUNTER", count(7))
    controller, coordinator = await _make_caresse(
        FsmRelaxSetup("bed", reversals=(False, True, False, False)),
    )
    with virtual_clock():
        await controller.hold_control("back_up", 1)
        assert not coordinator.client.write_gatt_char.await_args_list
        await controller.hold_control("back_up", 120)
    bodies = [codec.decode(call.args[1]) for call in coordinator.client.write_gatt_char.await_args_list]
    assert bodies == [bytes.fromhex("12 00 01 00 00")] * 2 + [bytes.fromhex("80 00 01 00 00")] * 5
    assert all(
        call.kwargs["response"] is False for call in coordinator.client.write_gatt_char.await_args_list
    )
    assert controller.memory_slot_count == 2
    assert all(
        spec.hold is None for spec in controller.controller_button_specs if spec.requires_confirmation
    )


async def test_off_bursts_and_counter_are_shared_across_caresse_links(monkeypatch):
    monkeypatch.setattr(runtime, "_COUNTER", count(255))
    first, first_coordinator = await _make_caresse(FsmRelaxSetup("bed", True, True))
    second, second_coordinator = await _make_caresse()
    with virtual_clock():
        await first.turn_off_features(False, True)
        await second.hold_control("back_down", 60)
    off = bytes.fromhex("71 00 00 00 00")
    assert [call.args[1] for call in first_coordinator.client.write_gatt_char.await_args_list] == [
        codec.frame(off, sequence) for sequence in range(255, 265)
    ]
    second_frame = second_coordinator.client.write_gatt_char.await_args_list[0].args[1]
    assert second_frame == codec.frame(bytes.fromhex("13 00 00 00 00"), 265)


async def test_memory_axes_and_recall_use_opaque_positions_and_zero_flag_release():
    controller, coordinator = await _make_caresse(
        FsmRelaxSetup("chair", reversals=(True, True, False, False)), key_count=6,
    )
    positions = {"10": 18, "20": -220, "30": 40}
    callback = coordinator.client.start_notify.await_args.args[1]

    async def send(_char, data, *, response):
        body = codec.decode(bytes(data))
        position = positions.get(body[:1].hex())
        if position is not None:
            callback(None, bytearray(codec.frame(body[:1] + position.to_bytes(4, "big", signed=True), 1)))

    coordinator.client.write_gatt_char.side_effect = send
    with virtual_clock():
        await controller.program_memory(1)
        await controller.recall_memory(1, hold_ms=180)
    assert controller.session.slots[1] == {0: 18, 1: -220, 2: 40}
    frames = [codec.decode(call.args[1]) for call in coordinator.client.write_gatt_char.await_args_list]
    assert frames[3:6] == [bytes.fromhex(h) for h in ("11 00 00 00 12", "21 ff ff ff 24", "31 00 00 00 28")]
    assert frames[6:] == [bytes.fromhex("03 00 00 00 00")] * 5


async def test_confirmed_calibration_waits_for_reply_and_requires_a_memory_slot():
    controller, coordinator = await _make_caresse()
    await controller.calibrate(confirmed=True)
    with pytest.raises(ServiceValidationError):
        await controller.calibrate(confirmed=True)
    callback = coordinator.client.start_notify.await_args.args[1]
    callback(None, bytearray(codec.frame(codec.body(codec.CALIBRATE), 5)))
    await controller.calibrate(confirmed=True)
    assert len(coordinator.client.write_gatt_char.await_args_list) == 2
    no_slot, _ = await _make_caresse(mem=0)
    with pytest.raises(ServiceValidationError):
        await no_slot.calibrate(confirmed=True)


async def test_caresse_calibration_cancelled_before_gatt_write_can_be_retried():
    controller, coordinator = await _make_caresse()
    async with controller._ble_lock:
        attempt = asyncio.create_task(controller.calibrate(confirmed=True), eager_start=True)
        await asyncio.sleep(0)
        assert not attempt.done()
        coordinator.cancel_command.set()

    await attempt
    coordinator.client.write_gatt_char.assert_not_awaited()

    coordinator.cancel_command.clear()
    await controller.calibrate(confirmed=True)
    coordinator.client.write_gatt_char.assert_awaited_once()
    assert codec.decode(coordinator.client.write_gatt_char.await_args.args[1]) == bytes.fromhex(
        "05 00 00 00 00"
    )


async def test_caresse_notification_bootstrap_requests_information_in_reply_order():
    controller, coordinator = await _make_caresse()
    callback = coordinator.client.start_notify.await_args.args[1]
    answers = {
        2: bytes.fromhex("02 03 01 00 02"),
        0: bytes.fromhex("00 FF 01 02 03"),
        1: bytes.fromhex("01 01 02 03 FF"),
    }
    queries = []

    with virtual_clock():
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def send(_char, data, *, response):
            body = codec.decode(bytes(data))
            assert body is not None
            queries.append((body, round(1000 * (loop.time() - started))))
            packet = codec.frame(answers[body[0]], 3)
            callback(None, bytearray(packet[:4]))
            callback(None, bytearray(packet[4:]))

        coordinator.client.write_gatt_char.side_effect = send
        await controller.async_discover_capabilities()
        assert controller._optional_task is not None
        await controller._optional_task

    assert queries == [(codec.query(op), ms) for op, ms in ((2, 0), (0, 120), (1, 240))]
    assert controller.key_count == 8
    assert controller.protocol_diagnostics["fsm_relax_hardware_version"] == "1.23"
    assert controller.protocol_diagnostics["fsm_relax_software_version"] == "12.3"
    coordinator.remember_limoss_keyboard_capabilities.assert_called_once_with(answers[2])


def test_caresse_scan_is_an_explicit_app_candidate():
    info = SimpleNamespace(
        name="Bed limoss", address="AA:BB:CC:DD:EE:FF", service_uuids=[codec.SERVICE_UUID],
        manufacturer_data={},
    )
    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_LIMOSS
    assert BED_TYPE_CARESSE_LIMOSS in (result.ambiguous_types or ())
