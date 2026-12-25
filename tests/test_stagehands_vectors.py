"""Frozen protocol vector tests for the Stagehands codec and profiles."""

from __future__ import annotations

import struct
from typing import Any

import pytest

from custom_components.adjustable_bed.codec import stagehands as wire
from custom_components.adjustable_bed.codec.stagehands import (
    ErrorCode,
    LedOnOffEncoding,
    LightChannel,
    MoodPreset,
    MotorCommand,
    PairingMode,
)
from custom_components.adjustable_bed.profiles import stagehands as app
from tests import stagehands_vectors as vec


def _channels_map(raw: dict[str, Any]) -> dict[LightChannel, Any]:
    return {LightChannel[k]: v for k, v in raw.items()}


@pytest.mark.parametrize(("vid", "kind", "params", "expected"), vec.TX_VECTORS)
def test_stagehands_tx_vectors(
    vid: str, kind: str, params: dict[str, Any], expected: str
) -> None:
    v2 = bool(params.get("v2", False))
    frames: tuple[bytes, ...]
    if kind == "motor":
        frames = (wire.mux_motor(MotorCommand[params["action"]], v2=v2),)
    elif kind == "all_power":
        model = app.MODELS[params["model"]]
        saved = _channels_map(params.get("saved", {}))
        frames = wire.all_lights_power_frames(
            model.restore_channels,
            bool(params["is_on"]),
            explicit_on_off=bool(params["explicit"]),
            brightness_before_off=saved,
            v2=v2,
        )
    elif kind == "individual_power":
        model = app.MODELS[params["model"]]
        ch_name = str(params["channel"])
        targets = (
            app.resolve_main_light_channels(model, float(params["pos"]))
            if ch_name == "DIRECT"
            else (LightChannel[ch_name],)
        )
        frames = tuple(wire.led_power(ch, bool(params["is_on"]), v2=v2) for ch in targets)
    elif kind == "all_brightness":
        model = app.MODELS[params["model"]]
        prior = _channels_map(params["prior"])
        frames = wire.all_lights_brightness_frames(
            model.all_brightness_checked_channels,
            int(params["pct"]),
            prior,
            explicit_on_off=bool(params["explicit"]),
            v2=v2,
        )
    elif kind == "channel_brightness":
        model = app.MODELS[params["model"]]
        ch_name = str(params["channel"])
        targets = (
            app.resolve_main_light_channels(model, float(params["pos"]))
            if ch_name == "DIRECT"
            else (LightChannel[ch_name],)
        )
        prior = _channels_map(params["prior"])
        frames = wire.channel_brightness_frames(
            targets,
            int(params["pct"]),
            prior,
            explicit_on_off=bool(params["explicit"]),
            v2=v2,
        )
    elif kind == "mood_preset":
        frames = (wire.led_mood_preset(MoodPreset[params["preset"]], v2=v2),)
    elif kind == "mood_rgb":
        r, g, b = params["rgb"]
        frames = (wire.led_mood_rgb(r, g, b, v2=v2),)
    elif kind == "user_name":
        frames = (wire.encode_user_name(str(params["name"])),)
    elif kind == "auth_hmac":
        frames = (wire.auth_hmac(str(params["serial"]), bytes.fromhex(str(params["nonce_hex"]))),)
    else:
        pytest.fail(f"Unknown vector kind: {kind}")

    actual = "; ".join(f.hex() for f in frames)
    assert actual == expected, vid


def test_stagehands_name_classifiers_and_main_light_coupling() -> None:
    assert app.classify_domain_name("WallyCeily") == app.MODEL_CEILY
    assert app.classify_ble_name("WallyCeily") == app.MODEL_WALLY
    assert app.classify_domain_name("Ceil-01") is None
    assert app.classify_ble_name("Ceil-01") == app.MODEL_CEILY
    assert app.classify_ble_name("Wall-01") == app.MODEL_WALLY

    assert app.resolve_main_light_channels(app.CEILY, 0.0) == (LightChannel.DIRECT,)
    assert app.resolve_main_light_channels(app.CEILY, 0.01) == (LightChannel.DIRECT,)
    assert app.resolve_main_light_channels(app.CEILY, 0.5) == (
        LightChannel.DIRECT,
        LightChannel.CEILING,
    )
    assert app.resolve_main_light_channels(app.CEILY, 0.99) == (LightChannel.CEILING,)
    assert app.resolve_main_light_channels(app.CEILY, 1.0) == (LightChannel.CEILING,)
    assert app.resolve_main_light_channels(app.WALLY, 1.0) == (LightChannel.DIRECT,)


def test_stagehands_parsers() -> None:
    # DIS Firmware Revision -> LedOnOffEncoding
    fw_v2 = wire.parse_firmware_revision("v2.1.0-abc123-p2\x00")
    assert fw_v2.encoding is LedOnOffEncoding.LED_STATE
    assert fw_v2.protocol_version == 2
    assert fw_v2.version == (2, 1, 0)

    fw_on_bit = wire.parse_firmware_revision("1.0.8-def456-p1")
    assert fw_on_bit.encoding is LedOnOffEncoding.ON_BIT
    assert fw_on_bit.encoding.supports_explicit_on_off is True

    fw_none = wire.parse_firmware_revision("1.0.7-def456-p1")
    assert fw_none.encoding is LedOnOffEncoding.NONE
    assert fw_none.encoding.supports_explicit_on_off is False

    assert wire.parse_firmware_revision("unknown").encoding is LedOnOffEncoding.LED_STATE

    # LED status 13B LED_STATE
    led_13 = bytes([0, 50, 3, 0, 80, 1, 0, 40, 5, 0, 90, 2, 1])
    parsed_13 = wire.parse_led_status(led_13, LedOnOffEncoding.LED_STATE)
    assert parsed_13 is not None
    assert parsed_13.channels[LightChannel.MOOD].is_on is False
    assert parsed_13.channels[LightChannel.DIRECT].is_on is True
    assert parsed_13.channels[LightChannel.DIRECT].brightness == 80
    assert parsed_13.channels[LightChannel.CEILING].is_on is False
    assert parsed_13.channels[LightChannel.HEAD].is_on is True
    assert parsed_13.color_index == 1
    assert parsed_13.mood_rgb is None

    # LED status 23B ON_BIT scaling + mood RGB
    led_23 = bytes(
        [0, 128, 0x80, 0, 255, 0x00, 0, 0, 0, 0, 0, 0, 1, 0x11, 0x22, 0x33, 0xAA, 0xBB, 0xCC, 0, 0, 0, 0]
    )
    parsed_23 = wire.parse_led_status(led_23, LedOnOffEncoding.ON_BIT)
    assert parsed_23 is not None
    assert parsed_23.channels[LightChannel.MOOD].is_on is True
    assert parsed_23.channels[LightChannel.MOOD].brightness == 50
    assert parsed_23.channels[LightChannel.DIRECT].is_on is False
    assert parsed_23.channels[LightChannel.DIRECT].brightness == 100
    assert parsed_23.mood_rgb == (0xAA, 0xBB, 0xCC)

    # LED status NONE encoding uses brightness > 0
    parsed_none = wire.parse_led_status(led_13, LedOnOffEncoding.NONE)
    assert parsed_none is not None
    assert parsed_none.channels[LightChannel.MOOD].is_on is True
    assert wire.parse_led_status(b"\x00" * 12, LedOnOffEncoding.LED_STATE) is None

    # Device Status TLV: LAST complete tag in {1, 2} wins and clamps raw_pos to 0..100
    tlv_multi = bytes([0x01, 0x02, 0x01, 0x03, 0x00, 0x00, 25, 0x02, 0x03, 0x01, 0x00, 120])
    ceily_st = wire.parse_device_status_tlv(tlv_multi, inverted=True)
    assert ceily_st == wire.DeviceStatus(motion_code=1, raw_pos_pct=100, position_ratio=0.0)

    wally_st = wire.parse_device_status_tlv(
        bytes([0x01, 0x01, 0x01, 0x03, 0x01, 0x00, 75]), inverted=False
    )
    assert wally_st == wire.DeviceStatus(motion_code=1, raw_pos_pct=75, position_ratio=0.75)
    assert wire.parse_device_status_tlv(bytes([0x02, 0x01, 0x01, 0x03, 0, 0, 50]), inverted=False) is None

    # Event Log Notification: >= 15B BE, Type 2 unclamped position + error, Type 10 estop
    evt_ceily = struct.pack(">IHB", 1_700_000_000, 2, 8) + bytes([0, 3, ErrorCode.OBJECT_DETECTED, 120, 0, 0, 0, 0])
    parsed_evt = wire.parse_event_notification(evt_ceily, inverted=True)
    assert parsed_evt is not None
    assert parsed_evt.motion_code == 3
    assert parsed_evt.error_code == ErrorCode.OBJECT_DETECTED
    assert parsed_evt.raw_pos_pct == 120
    assert parsed_evt.position_ratio == -0.2
    assert parsed_evt.estop is False

    evt_estop = struct.pack(">IHB", 1_700_000_001, 10, 0) + bytes(8)
    parsed_estop = wire.parse_event_notification(evt_estop, inverted=False)
    assert parsed_estop is not None and parsed_estop.estop is True
    assert wire.parse_event_notification(bytes(14), inverted=False) is None

    # User List TLV
    u_tlv = bytes([0x01, 4]) + b"Kris" + bytes.fromhex("aabbccddeeff") + bytes([1]) + struct.pack("<I", 1_700_000_200)
    users = wire.parse_user_list_tlv(u_tlv)
    assert len(users) == 1
    assert users[0] == wire.RegisteredUser(
        name="Kris", mac="AA:BB:CC:DD:EE:FF", is_active=True, timestamp_s=1_700_000_200
    )

    # Pairing mode 0xFFFF
    assert wire.parse_pairing_mode(None) is PairingMode.LEGACY
    assert wire.parse_pairing_mode(b"") is PairingMode.LEGACY
    assert wire.parse_pairing_mode(b"\x01") is PairingMode.PAIRING_ACTIVE
    assert wire.parse_pairing_mode(b"\x00") is PairingMode.LOCKED
    assert wire.parse_pairing_mode(b"\x02") is PairingMode.LEGACY
