"""Generate protocol tables for the Stagehands codec guide."""

from __future__ import annotations

from custom_components.adjustable_bed.codec import stagehands as wire
from custom_components.adjustable_bed.codec.stagehands import (
    LightChannel,
    MoodPreset,
    MotorCommand,
)
from custom_components.adjustable_bed.profiles import stagehands as app

from ._common import Block, _block, _hex, _table

_GUIDE = "docs/beds/stagehands.md"


def _profiles() -> str:
    rows = []
    for key, model in app.MODELS.items():
        channels = ", ".join(ch.name.lower() for ch in model.restore_channels)
        rows.append(
            (
                model.label,
                f"`{key}`",
                f"`{model.cover_key}`",
                "Inverted (`1.0 - raw/100`)" if model.inverted_position else "Direct (`raw/100`)",
                channels,
                "Yes" if model.has_head_light else "No",
            )
        )
    return _block(
        _table(
            (
                "Model",
                "Variant",
                "Cover key",
                "App position polarity",
                "Restore light channels",
                "Head light",
            ),
            rows,
        )
    )


def _transports() -> str:
    return _block(
        _table(
            ("Role", "Service UUID", "Characteristic UUID", "Operation", "Transport"),
            (
                (
                    "Motor control (legacy)",
                    f"`{wire.MOTOR_V1_SERVICE}`",
                    f"`{wire.MOTOR_V1_WRITE}`",
                    "Write with response",
                    "P1",
                ),
                (
                    "LED control (legacy)",
                    f"`{wire.LED_SERVICE}`",
                    f"`{wire.LED_WRITE}`",
                    "Write with response",
                    "P1",
                ),
                (
                    "Unified multiplexed motor and LED control",
                    f"`{wire.UNIFIED_V2_SERVICE}`",
                    f"`{wire.UNIFIED_V2_WRITE}`",
                    "Write with response (`LE32(1)` motor, `LE32(2)` LED)",
                    "P2",
                ),
                (
                    "LED status (13-byte or 23-byte)",
                    f"`{wire.LED_SERVICE}`",
                    f"`{wire.LED_STATUS}`",
                    "Read, Notify (essential)",
                    "P1, P2",
                ),
                (
                    "Initial device status TLV",
                    f"`{wire.DEVICE_STATUS_SERVICE}`",
                    f"`{wire.DEVICE_STATUS}`",
                    "Read (or one-shot Notify if read absent)",
                    "P1, P2",
                ),
                (
                    "Live event log (position, faults, emergency stop)",
                    f"`{wire.EVENT_LOG_SERVICE}`",
                    f"`{wire.EVENT_LOG_NOTIFY}`",
                    "Notify (essential)",
                    "P1, P2",
                ),
                (
                    "User registration name",
                    f"`{wire.AUTH_USER_SERVICE}`",
                    f"`{wire.USER_NAME_WRITE}`",
                    "Write with response (up to 32 UTF-8 bytes)",
                    "P1, P2",
                ),
                (
                    "Registered users TLV",
                    f"`{wire.AUTH_USER_SERVICE}`",
                    f"`{wire.USER_LIST_NOTIFY}`",
                    "Notify (optional)",
                    "P1, P2",
                ),
                (
                    "V2 auth challenge nonce (16 bytes)",
                    f"`{wire.AUTH_USER_SERVICE}`",
                    f"`{wire.AUTH_NONCE_READ}`",
                    "Read",
                    "P2 (when present)",
                ),
                (
                    "V2 auth HMAC-SHA256 digest (32 bytes)",
                    f"`{wire.AUTH_USER_SERVICE}`",
                    f"`{wire.AUTH_HMAC_WRITE}`",
                    "Write with response",
                    "P2 (when present)",
                ),
                (
                    "V2 auth status (`0x01` = OK)",
                    f"`{wire.AUTH_USER_SERVICE}`",
                    f"`{wire.AUTH_STATUS_READ}`",
                    "Read (optional)",
                    "P2 (when present)",
                ),
                (
                    "Device Information serial and firmware revision",
                    f"`{wire.DIS_SERVICE}`",
                    f"`{wire.DIS_SERIAL}`, `{wire.DIS_FW_REV}`",
                    "Read",
                    "P1, P2",
                ),
            ),
        )
    )


def _motor_commands() -> str:
    rows = [
        (
            "Stop",
            _hex(wire.mux_motor(MotorCommand.STOP, v2=False)),
            _hex(wire.mux_motor(MotorCommand.STOP, v2=True)),
            "Halts movement immediately",
        ),
        (
            "Open / Up",
            _hex(wire.mux_motor(MotorCommand.OPEN, v2=False)),
            _hex(wire.mux_motor(MotorCommand.OPEN, v2=True)),
            "Single-shot Ceily raise or Wally open",
        ),
        (
            "Close / Down",
            _hex(wire.mux_motor(MotorCommand.CLOSE, v2=False)),
            _hex(wire.mux_motor(MotorCommand.CLOSE, v2=True)),
            "Single-shot Ceily lower or Wally close",
        ),
    ]
    return _block(_table(("Action", "P1 (`0000ff21`)", "P2 (`c09827c2`)", "Notes"), rows))


def _led_commands() -> str:
    restore_equal_p1 = " ; ".join(
        _hex(frame)
        for frame in wire.all_lights_power_frames(
            app.WALLY.restore_channels,
            True,
            explicit_on_off=False,
            brightness_before_off={LightChannel.DIRECT: 60, LightChannel.MOOD: 60},
            v2=False,
        )
    )
    restore_equal_p2 = " ; ".join(
        _hex(frame)
        for frame in wire.all_lights_power_frames(
            app.WALLY.restore_channels,
            True,
            explicit_on_off=False,
            brightness_before_off={LightChannel.DIRECT: 60, LightChannel.MOOD: 60},
            v2=True,
        )
    )
    rows = [
        (
            "All lights on (explicit firmware)",
            _hex(wire.led_power(LightChannel.ALL, True, v2=False)),
            _hex(wire.led_power(LightChannel.ALL, True, v2=True)),
        ),
        (
            "All lights off (explicit firmware)",
            _hex(wire.led_power(LightChannel.ALL, False, v2=False)),
            _hex(wire.led_power(LightChannel.ALL, False, v2=True)),
        ),
        (
            "All lights off (`NONE` firmware)",
            _hex(wire.led_brightness(LightChannel.ALL, 0, v2=False)),
            _hex(wire.led_brightness(LightChannel.ALL, 0, v2=True)),
        ),
        (
            "All lights on restore (`NONE` firmware, equal 60%)",
            restore_equal_p1,
            restore_equal_p2,
        ),
        (
            "Direct light on",
            _hex(wire.led_power(LightChannel.DIRECT, True, v2=False)),
            _hex(wire.led_power(LightChannel.DIRECT, True, v2=True)),
        ),
        (
            "Ceiling light off (Ceily)",
            _hex(wire.led_power(LightChannel.CEILING, False, v2=False)),
            _hex(wire.led_power(LightChannel.CEILING, False, v2=True)),
        ),
        (
            "Head light on (Ceily)",
            _hex(wire.led_power(LightChannel.HEAD, True, v2=False)),
            _hex(wire.led_power(LightChannel.HEAD, True, v2=True)),
        ),
        (
            "Mood light brightness 75%",
            _hex(wire.led_brightness(LightChannel.MOOD, 75, v2=False)),
            _hex(wire.led_brightness(LightChannel.MOOD, 75, v2=True)),
        ),
        (
            "Mood preset: White",
            _hex(wire.led_mood_preset(MoodPreset.WHITE, v2=False)),
            _hex(wire.led_mood_preset(MoodPreset.WHITE, v2=True)),
        ),
        (
            "Mood preset: Warm",
            _hex(wire.led_mood_preset(MoodPreset.WARM, v2=False)),
            _hex(wire.led_mood_preset(MoodPreset.WARM, v2=True)),
        ),
        (
            "Mood custom RGB (default `#FF804D`)",
            _hex(wire.led_mood_rgb(*wire.DEFAULT_CUSTOM_MOOD_RGB, v2=False)),
            _hex(wire.led_mood_rgb(*wire.DEFAULT_CUSTOM_MOOD_RGB, v2=True)),
        ),
    ]
    return _block(_table(("Command", "P1 (`07ecc81b...0001`)", "P2 (`c09827c2`)"), rows))


def _timing() -> str:
    return _block(
        _table(
            ("Operation", "Timeout"),
            (
                ("Control writes (motor and lighting)", f"{app.CONTROL_WRITE_TIMEOUT_S:g} s"),
                (
                    "Status reads, DIS firmware read, and CCCD subscriptions",
                    f"{app.STATUS_READ_TIMEOUT_S:g} s",
                ),
                ("V2 authentication and user registration I/O", f"{app.AUTH_IO_TIMEOUT_S:g} s"),
            ),
        )
    )


BLOCKS: list[Block] = [
    (_GUIDE, "stagehands-profiles", _profiles),
    (_GUIDE, "stagehands-transports", _transports),
    (_GUIDE, "stagehands-motor", _motor_commands),
    (_GUIDE, "stagehands-led", _led_commands),
    (_GUIDE, "stagehands-timing", _timing),
]
