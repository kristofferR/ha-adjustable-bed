"""LP Comfort's receiver and ordinary commands from the Gen2 codec."""

from custom_components.adjustable_bed.codec.leggett_gen2 import LeggettGen2Commands as Gen2
from custom_components.adjustable_bed.codec.leggett_gen2 import (
    control_lock,
    massage_wave_speed,
    rgb_enable,
)
from custom_components.adjustable_bed.profiles import lp_comfort as app
from scripts.codec_docs._common import Block, _block, _hex, _table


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
            ("Receiver", "Bluetooth name contains", "Movement refresh"),
            ((str(app.PRODUCT_ID), f"`{app.NAME_PART}`", f"{app.MOTION_INTERVAL_MS} ms"),),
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
                )
            ),
        ),
    )


BLOCKS: list[Block] = [("docs/beds/leggett-platt.md", "lp-comfort", lp_comfort)]
