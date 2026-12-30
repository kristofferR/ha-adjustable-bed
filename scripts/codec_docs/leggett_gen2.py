"""LP Comfort's receiver and ordinary commands from the Gen2 codec."""

from custom_components.adjustable_bed.codec.leggett_gen2 import (
    LP_ERROR_GET,
    LP_ERROR_LOOKUP,
    LP_ESP_VERSION,
    LP_LIGHT_DEFAULT,
    LP_LIGHT_TIMEOUT,
    LP_SECONDARY_ESP_VERSION,
    LP_SECONDARY_SERIAL,
    LP_SECONDARY_STM_VERSION,
    LP_SERIAL,
    LP_STM_VERSION,
    LP_SYNC_DATA,
    LP_SYNC_STATUS,
    control_lock,
    lp_comfort_timer,
    massage_wave_speed,
    rgb_enable,
    rgb_save,
)
from custom_components.adjustable_bed.codec.leggett_gen2 import LeggettGen2Commands as Gen2
from custom_components.adjustable_bed.profiles import lp_comfort as app
from scripts.codec_docs._common import Block, _block, _hex, _table


def gen2_movement() -> str:
    return _block(_table(
        ("Motor", "Raise", "Lower", "Release"),
        (
            (label, *(f"`{frame.decode('ascii')}`" for frame in frames))
            for label, *frames in (
                ("Head", Gen2.MOTOR_HEAD_UP, Gen2.MOTOR_HEAD_DOWN, Gen2.MOTOR_HEAD_STOP),
                ("Feet", Gen2.MOTOR_FEET_UP, Gen2.MOTOR_FEET_DOWN, Gen2.MOTOR_FEET_STOP),
                ("Pillow", Gen2.MOTOR_PILLOW_UP, Gen2.MOTOR_PILLOW_DOWN, Gen2.MOTOR_PILLOW_STOP),
                ("Lumbar", Gen2.MOTOR_LUMBAR_UP, Gen2.MOTOR_LUMBAR_DOWN, Gen2.MOTOR_LUMBAR_STOP),
                (
                    "Second head", Gen2.MOTOR_SECOND_HEAD_UP, Gen2.MOTOR_SECOND_HEAD_DOWN,
                    Gen2.MOTOR_SECOND_HEAD_STOP,
                ),
            )
        ),
    ))


def lp_comfort() -> str:
    return _block(
        _table(
            ("Role", "Characteristic"),
            (
                ("Commands", f"`{app.WRITE}`"),
                ("Acknowledgements", f"`{app.ACK}`"),
                ("State", f"`{app.STATE}`"),
            ),
        ),
        _table(
            ("Catalog ID", "Movement", "Saved positions", "Massage", "Light"),
            (
                (
                    str(product),
                    ", ".join(axis.capitalize() for axis in catalog.axes) or "None",
                    ", ".join(catalog.positions) or "None",
                    ", ".join(part.capitalize() for part in (*catalog.zones, *catalog.modes[1:]))
                    or "None",
                    _light_features(catalog.light),
                )
                for product, catalog in app.CATALOG.items()
            ),
        ),
        _table(
            ("Action", "ASCII", "Bytes"),
            (
                (label, f"`{frame.decode('ascii')}`", _hex(frame))
                for label, frame in (
                    ("Startup heartbeat", app.HEARTBEAT),
                    ("Read state after heartbeat reply", Gen2.GET_STATE),
                    ("Back up", app.MOVEMENT["back_up"]),
                    ("Back down", app.MOVEMENT["back_down"]),
                    ("Feet up", app.MOVEMENT["legs_up"]),
                    ("Feet down", app.MOVEMENT["legs_down"]),
                    ("Pillow up", app.MOVEMENT["pillow_up"]),
                    ("Pillow down", app.MOVEMENT["pillow_down"]),
                    ("Lumbar up", app.MOVEMENT["lumbar_up"]),
                    ("Lumbar down", app.MOVEMENT["lumbar_down"]),
                    ("Release direction", app.RELEASE),
                    ("Stop all movement", Gen2.STOP),
                    ("Flat", Gen2.PRESET_FLAT),
                    *((f"Recall {name}", recall) for name, recall, _ in app.MEMORIES),
                    *((f"Save {name}", save) for name, _, save in app.MEMORIES),
                    ("Anti-snore", Gen2.PRESET_ANTI_SNORE),
                    ("Save anti-snore", app.SNORE_SAVE),
                    ("Turn on Control lock", control_lock(True)),
                    ("Turn off Control lock", control_lock(False)),
                    ("Light on", rgb_enable(True)),
                    ("Light off", rgb_enable(False)),
                    ("Set light color to red at full brightness", Gen2.rgb_set(255, 0, 0)),
                    ("Save blue default at half brightness", rgb_save((0, 0, 255), 0x80)),
                    ("Save custom default in the advanced view", rgb_save((17, 34, 51))),
                    *(
                        (f"Light brightness {index}", Gen2.brightness_set(level))
                        for index, level in enumerate(app.BRIGHTNESS, 1)
                    ),
                    *(
                        (
                            f"{zone.capitalize()} massage level {level}",
                            Gen2.massage_set(channel, level),
                        )
                        for zone, channel in app.MASSAGE_CHANNELS.items()
                        for level in range(4)
                    ),
                    *(
                        (f"{mode.capitalize()} massage", Gen2.massage_mode(code))
                        for mode, code in app.MASSAGE_MODES.items()
                    ),
                    *(
                        (f"Wave speed {speed}", massage_wave_speed(code))
                        for speed, code in app.WAVE_SPEEDS.items()
                    ),
                    ("Set a 15-minute massage timer", lp_comfort_timer("massage", 15)),
                    ("Set a 15-minute light timer", lp_comfort_timer("light", 15)),
                    ("Set a 15-minute anti-snore timer", lp_comfort_timer("snore", 15)),
                    ("Read primary serial", LP_SERIAL),
                    ("Read primary ESP firmware", LP_ESP_VERSION),
                    ("Read primary STM firmware", LP_STM_VERSION),
                    ("Look up reported errors", LP_ERROR_LOOKUP),
                    ("Read reported error codes", LP_ERROR_GET),
                    ("Read light timeout", LP_LIGHT_TIMEOUT),
                    ("Read default color", LP_LIGHT_DEFAULT),
                    ("Check split-king status", LP_SYNC_STATUS),
                    ("Read secondary ESP firmware", LP_SECONDARY_ESP_VERSION),
                    ("Read secondary STM firmware", LP_SECONDARY_STM_VERSION),
                    ("Read secondary serial", LP_SECONDARY_SERIAL),
                    ("Read legacy secondary bed information", LP_SYNC_DATA),
                )
            ),
        ),
    )


def _light_features(light: app.Light | None) -> str:
    if light is None:
        return "None"
    features = ["Toggle"]
    if len(light.colors) > 1:
        features.append(f"{len(light.colors)} presets")
    if light.brightness:
        features.append("brightness")
    if light.saves_default:
        features.append("save default")
    if light.advanced:
        features.append("firmware-gated RGB and timer")
    return ", ".join(features)


BLOCKS: list[Block] = [
    ("docs/beds/leggett-platt.md", "gen2-movement", gen2_movement),
    ("docs/beds/leggett-platt.md", "lp-comfort", lp_comfort),
]
