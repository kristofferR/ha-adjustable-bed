"""MPE Smart Bedding 5.8.0 A89 adaptive wire and settings vectors."""

from __future__ import annotations

import asyncio
from datetime import time
from unittest.mock import call

import pytest
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, services
from custom_components.adjustable_bed.beds.ai_bed import adaptive as bed
from custom_components.adjustable_bed.codec import ai_bed
from custom_components.adjustable_bed.codec import ai_bed_adaptive as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.test_mpe_v2 import ADDRESS, live_controller, receiver

# Complete writes from the addendum, including the nonstandard CRC table entry.
MANUAL = {
    True: (
        "aa10257ede3636755b1dbf4882b6c8ac3d740682475777fa03375683e27d43153156124c8f",
        "aa1025eba9f15e230ea3aaa9f9e5ce8e6c1d7682475777fa03375683e27d4315315612128c",
        "aa1025795cb718c1f8c0958256ce40f99c406409b683f7aecffa063657cb1c6efc3dede643",
    ),
    False: (
        "aa10254b1c30b88b23b341b624f198ce349e8682475777fa03375683e27d4315315612577f",
        "aa1025b0e0884363c4454d517efec8daff0b4082475777fa03375683e27d4315315612d58e",
        "aa1025aad4df3bd13f71f9e639472f921bb2e009b683f7aecffa063657cb1c6efc3ded08ac",
    ),
}
MODE = {
    "auto": (
        "aa1015d3fff93deafed0f4ee55a33d26d968e3dad1",
        "aa1015000338a81c6f5418f0bff1d29903a836d83d",
        "aa1015ea01e5519d10078aafaabb9880e8a146d073",
        "aa10155c006633e4565f7b2c01fe9bb76e31bf2524",
    ),
    "sleep_aid": (
        "aa101529ca884b8476fca2a48ddf75de171b18d53d",
        "aa1015a52a78c8ce6eb1e8ca04061379d371d3693b",
        "aa1015e41942649d659dd898a4654153d2c4b10fbc",
        "aa101528f2650ac7568edebc167f63d3580dc2c74b",
    ),
    "floating": (
        "aa10151555bdaef7b57f50764ee65c198a7087e44e",
        "aa10155df78b27cbc4672f484bea8576bc77ff4b90",
        "aa1015e41942649d659dd898a4654153d2c4b10fbc",
        "aa101528f2650ac7568edebc167f63d3580dc2c74b",
    ),
}
SCHEDULE = "aa101546f07b08bd629541a86c9cda1a36a70b6e8c"
HEARTBEAT = "aa1015d3e3e3194c0a0e31b57244aafb875ce987eb"


@pytest.mark.parametrize("h122", [True, False])
def test_manual_builder_and_side_memory_vectors(h122):
    for values, expected in zip((
        (15,) + (0,) * 11,
        (15,) * 6 + (0,) * 6,
        (0,) * 6 + (15,) * 6,
    ), MANUAL[h122], strict=True):
        assert codec.manual(values, h122).hex() == expected


def test_mode_and_settings_write_vectors():
    for mode, expected in MODE.items():
        assert tuple(codec.mode(mode, side, on).hex() for on in (True, False)
                     for side in (0, 1)) == expected
    assert tuple(codec.adjustment(value).hex() for value in range(3)) == (
        "aa10150393f6c1f1d63fc8efdc091aa44ff341bd61",
        "aa1015cc11b7cc755536a4281831a8f420ee1392de",
        "aa101582f1c21e2d41416acf426d911d158c136c1f",
    )
    assert codec.schedule(time(22, 30), time(7)).hex() == SCHEDULE
    assert codec.heartbeat().hex() == HEARTBEAT


def monitor_packet(plain):
    # Use synthetic AES payloads for the parser offsets. The receive path does
    # not validate the two trailer bytes. The header is the addendum's test framing.
    pad = padding.PKCS7(128).padder()
    encrypt = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).encryptor()
    body = encrypt.update(pad.update(plain) + pad.finalize()) + encrypt.finalize()
    return bytes.fromhex("aa1075") + body + b"\x00\x00"


def test_monitor_collection_deduplication_and_feedback():
    assembler = codec.Receiver()
    monitor = bytes.fromhex("68010000690002006c00001000002000")
    packet = monitor_packet(monitor)
    assert assembler.receive(packet[:20]) is None
    assert assembler.receive(packet[:20]) is None
    assert assembler.receive(packet[20:]) == monitor
    assert assembler.receive(packet[20:]) is None

    feedback = bytes.fromhex(HEARTBEAT)
    assert assembler.receive(feedback[:20]) is None
    assert assembler.receive(feedback[20:]) is None
    assert assembler.receive(b"\x00") is None
    assert assembler.receive(packet) is None
    assert assembler.receive(packet[:20]) is None
    assert assembler.receive(packet[20:]) == monitor


def test_monitor_tokens_substitution_clamping_and_family_difference():
    words = bytes.fromhex("ffff 012d 000f 0014 0019 001e 0023 0028 002d 0032 0037 003c")
    plain = bytes.fromhex("680100ff 69010200 6cff001eff003c00 75aabbccdd")
    plain += b"\x1a\x62" + words + b"\x8c" + words + b"\x63" + words
    report = codec.parse_monitor(plain, h122=True)
    assert report.left_modes == (1, 0, 255)
    assert report.right_modes == (1, 2, 0)
    assert report.countdowns == (30, 60)
    assert report.manual == (65535, 301, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60)
    assert report.hardness == (15, 300, *report.manual[2:])
    assert report.secondary == (300, 300, *report.manual[2:])
    shared = codec.parse_monitor(plain, h122=False)
    assert not shared.manual and not shared.secondary
    assert shared.hardness == report.hardness
    assert codec.parse_monitor(bytes.fromhex("a68010000a"), h122=True).left_modes == (1, 0, 0)
    assert not codec.parse_monitor(b"\x68\x69", h122=True).left_modes


@pytest.mark.parametrize(("model", "name", "h122"), [
    ("h122", "H122", True), ("m61s", "M61S", False), ("m62bs", "M62BS", False),
])
async def test_adaptive_link_and_mattress_controls(model, name, h122, monkeypatch):
    client, write = receiver(name=name, model=model, properties=("write",))
    _, controller = await live_controller(client, model, name)
    assert isinstance(controller, bed.MpeAdaptiveController)
    assert not controller.supports_stop_all
    assert not controller.controller_button_specs
    assert len(controller.controller_number_specs) == 12
    assert len(controller.controller_switch_specs) == 6
    heartbeat_written = asyncio.Event()
    delays = []

    async def pause(seconds, *events):
        delays.append(seconds)
        if seconds == 15:
            return heartbeat_written.is_set()
        return any(event.is_set() for event in events)

    async def write_packet(_char, payload, **_kwargs):
        if payload.hex() == HEARTBEAT:
            heartbeat_written.set()

    monkeypatch.setattr(bed, "pause", pause)
    client.write_gatt_char.side_effect = write_packet
    try:
        await controller.start_notify()
        await heartbeat_written.wait()
        notify_role, notify = client.start_notify.await_args.args
        assert notify_role.uuid == "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
        assert write.uuid == "8653000c-43e6-47b7-9cb0-5fc21d4ae340"

        shoulder = next(spec for spec in controller.controller_number_specs
                        if spec.key == "mpe_left_shoulder_firmness")
        await shoulder.set_fn(controller, 12)
        await controller.set_firmness(1, dict.fromkeys(
            ("shoulder", "back", "waist", "lumbar", "hip", "leg"), 15,
        ))
        floating = next(spec for spec in controller.controller_switch_specs
                        if spec.key == "mpe_right_floating")
        await floating.set_fn(controller, True)
        await controller.set_sleep_schedule(time(22, 30), time(7))
        # The heartbeat always writes without response.
        assert client.write_gatt_char.await_args_list == [
            call(write, bytes.fromhex(HEARTBEAT), response=False),
        ] + [
            call(write, bytes.fromhex(packet), response=True)
            for packet in (MANUAL[h122][0], MANUAL[h122][2],
                           MODE["floating"][1], MODE["floating"][1], SCHEDULE)
        ]
        assert delays == [15, 15, 2]

        packet = monitor_packet(bytes.fromhex(
            "68010000 69000200 6c00001e00003c00 8cffff00140019001e00230028002d00320037003c00410046"
        ))
        for pos in range(0, len(packet), 20):
            notify(0, bytearray(packet[pos : pos + 20]))
        assert controller.protocol_diagnostics["adaptive_countdowns"] == (30, 60)
        assert controller.protocol_diagnostics["adaptive_firmness"][:4] == (15, 20, 25, 30)
        updates = controller._coordinator.handle_controller_state_updates.call_args_list
        state = {str(update.key): update.value for args in updates for update in args.args}
        assert state["mpe_left_leg_firmness"] == 25
        assert state["mpe_left_waist_firmness"] == 30
        assert state["mpe_right_floating"] is True
    finally:
        await controller.stop_keepalive()
    assert controller.protocol_diagnostics["adaptive_firmness"] == ()


async def test_adaptive_mode_reports_update_immediately_and_leave_unread_sides_unknown(monkeypatch):
    client, _ = receiver(name="H122", model="h122")
    coordinator, controller = await live_controller(client, "h122", "H122")
    state = coordinator.controller_state
    coordinator.handle_controller_state_updates.side_effect = lambda *updates: state.update(
        (update.key, update.value) for update in updates
    )
    monkeypatch.setattr(bed, "monotonic", lambda: 0.0)
    try:
        await controller.start_notify()
        notify = client.start_notify.await_args.args[1]

        def report(plaintext: str) -> None:
            packet = monitor_packet(bytes.fromhex(plaintext))
            for pos in range(0, len(packet), 20):
                notify(0, bytearray(packet[pos : pos + 20]))

        report("68 01 00 00")
        assert state["mpe_left_auto"] is True
        assert all(state[f"mpe_right_{mode}"] is None for mode in bed.MODES)

        report("68 00 01 00")
        assert state["mpe_left_auto"] is False
        assert state["mpe_left_sleep_aid"] is True

        # Keep the pending right mode until the invalid countdown is corrected.
        report("69 00 02 00 6c 00 00 1e 00 03 85 00")
        assert state["mpe_right_floating"] is None
        report("6c 00 00 1e 00 00 3c 00")
        assert state["mpe_right_floating"] is True
        assert state["mpe_left_sleep_aid"] is True
    finally:
        await controller.stop_keepalive()


async def test_mode_cancel_during_repeat_and_reject_other_adaptive_receiver(monkeypatch):
    client, _ = receiver(name="M61S", model="m62bs")
    _, invalid = await live_controller(client, "m62bs", "M61S")
    with pytest.raises(BedNotConnectedError):
        await invalid.start_notify()
    client.start_notify.assert_not_awaited()

    client, write = receiver(name="M62BS", model="m62bs")
    coordinator, controller = await live_controller(client, "m62bs", "M62BS")

    async def pause(seconds, *events):
        if seconds == 2:
            coordinator.cancel_command.set()
        return True

    monkeypatch.setattr(bed, "pause", pause)
    assert isinstance(controller, bed.MpeAdaptiveController)
    try:
        await controller.start_notify()
        await controller.set_adaptive_mode(0, "auto", True)
        client.write_gatt_char.assert_awaited_once_with(
            write, bytes.fromhex(MODE["auto"][0]), response=False,
        )
    finally:
        await controller.stop_keepalive()


async def test_adaptive_actions_send_valid_settings_and_reject_unencodable_inputs(hass, monkeypatch):
    model, name = "m62bs", "M62BS"
    client, write = receiver(name=name, model=model)
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: name,
        const.CONF_BED_TYPE: const.BED_TYPE_MPE_V2, const.CONF_PROTOCOL_VARIANT: model,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(coordinator, const.BED_TYPE_MPE_V2, model, client,
                                         device_name=name)
    coordinator._controller = controller
    coordinator._client = client
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_: ([(coordinator, "both")], []))
    await services.async_register_services(hass)
    try:
        await controller.start_notify()
        await hass.services.async_call(const.DOMAIN, "mpe_set_firmness", {
            "device_id": "bed", "mattress_side": "left", "shoulder": 15,
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "mpe_set_sleep_schedule", {
            "device_id": "bed", "start_time": "22:30", "end_time": "07:00",
        }, blocking=True)
        assert client.write_gatt_char.await_args_list == [
            call(write, bytes.fromhex(packet), response=False)
            for packet in (MANUAL[False][0], SCHEDULE)
        ]
        for action, data in (
            ("mpe_set_firmness", {"mattress_side": "left", "lumbar": 75}),
            ("mpe_set_sleep_schedule", {"start_time": "22:30", "end_time": "07:37"}),
        ):
            with pytest.raises(ServiceValidationError) as failure:
                await hass.services.async_call(const.DOMAIN, action, {"device_id": "bed", **data},
                                               blocking=True)
            assert failure.value.translation_key == "mpe_adaptive_checksum"
        assert client.write_gatt_char.await_count == 2
    finally:
        await coordinator.async_shutdown()


def test_mpe_settings_minimums_validation_and_effective_values():
    def reply(text):
        packet = bytes.fromhex(text)
        checksum = 0
        for byte in packet:
            checksum ^= byte
        return packet + bytes((checksum,))

    assert ai_bed.parse_mpe_settings(reply("bb ff a4 03 00")) == (
        "capabilities", {"protocol_version": 3, "capability_length": 0,
                         "capability_byte": 0, "vibration_flag": False},
    )
    assert ai_bed.parse_mpe_settings(reply("bb ff a4 03 02 06")) is None
    assert ai_bed.parse_mpe_settings(reply("bb ff 23 02 06 10 40 07 10 00")) is None
    assert ai_bed.parse_mpe_settings(reply("bb 08 23 05 06 30 40 01 02 03 07 08 04 20 05 16 30 01")) is None
    assert ai_bed.parse_mpe_settings(reply(
        "bb 08 23 05 06 30 40 01 02 03 07 08 04 20 05 16 30 01 03"
    )) == ("wake_and_sleep_timer", {
        "hour": 6, "minute": 48, "week": 64,
        "headMassage": True, "footMassage": False, "mode": 3, "headGear": 3, "footGear": 4,
        "selectedMode": 4, "relaxationTime": 32, "flatTime": 5,
        "sleepHour": 22, "sleepMinute": 48, "sleepWeek": 1, "sleepMode": 3,
        "flatAfterWake": 0, "sleepEnabled": True,
    })
    assert ai_bed.parse_mpe_settings(reply("bb 03 23 08 17 3c 1c 20 03 02 02 01 03")) == (
        "heating", {"roomC": 23, "humidity": 60, "waistC": 28, "footC": 32,
                    "waistOn": True, "footOn": True, "waistLevel": 2, "footLevel": 1,
                    "remainingSeconds": 15483},
    )
    assert ai_bed.parse_mpe_settings(reply("bb 03 23 08 17 3c 1c 20 03 02 02 01")) is None
