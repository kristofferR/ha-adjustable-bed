"""AHB MyBed's Keeson base profile and its text-command mattress pump."""

from custom_components.adjustable_bed.codec import ahb_mybed as wire
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.profiles import ahb_mybed as app
from custom_components.adjustable_bed.profiles.keeson import PRESET_NAMES
from custom_components.adjustable_bed.profiles.keeson import KeesonCommands as K
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/ahb-mybed.md"
KEESON = "docs/beds/keeson.md"


def _bytes(frame: bytes) -> str:
    text = frame.decode("ascii").replace("\n", "\\n")
    return f"`{text}` ({_hex(frame)})"


def base() -> str:
    rows = [
        ("Head up / down", "Head", K.MOTOR_HEAD_UP, K.MOTOR_HEAD_DOWN),
        ("Feet up / down", "Foot", K.MOTOR_FEET_UP, K.MOTOR_FEET_DOWN),
        ("Stop", "MotorStop", app.MOTOR_STOP, None),
        *(
            (PRESET_NAMES[key], app.PRESET_LABELS[key], word, None)
            for key, word in app.BASE.presets.items()
        ),
        ("Head massage up / down", "Head + / -", K.MASSAGE_HEAD_UP, K.MASSAGE_HEAD_DOWN),
        ("Foot massage up / down", "Foot + / -", K.MASSAGE_FOOT_UP, K.MASSAGE_FOOT_DOWN),
        ("Cycle whole-body massage level", "Body massage", K.MASSAGE_STEP, None),
        ("Massage timer", "Massage Timer", K.MASSAGE_TIMER_STEP, None),
    ]
    return _block(
        _table(
            ("Home Assistant", "App", "Write with response"),
            (
                (name, label, " / ".join(_hex(keeson.frame(w)) for w in words if w is not None))
                for name, label, *words in rows
            ),
        ),
        f"A held movement repeats every {app.INTERVAL_MS} ms. Releasing it ends the refresh. "
        "Pressing Stop sends MotorStop. If a preset may still be running, two Head up writes "
        f"spaced {app.INTERVAL_MS} ms apart go out before MotorStop.",
    )


def base_status() -> str:
    return _block(
        _table(
            ("Offset", "Field", "Home Assistant"),
            (
                ("3-4, 5-6", "Head and foot count, little-endian. Above `0x8FFF` reads as 0", "Diagnostics only: no unit is known"),
                ("7, 8", "Head and foot massage level", "Head and foot massage level sensors"),
                ("9-12", "Running massage timer, little-endian", "Diagnostics only: no unit is known"),
                ("13", "Bits 0 and 1 keep the app connected", "Diagnostics only: their meaning is not known"),
                ("14", "Timer choice 0-3, `FF` reads as 0", "Massage timer: " + ", ".join(f"{m}" for m in app.TIMER_MINUTES) + " minutes"),
            ),
        ),
        "**Whole-body massage level** is the average of bytes 7 and 8, rounded down: "
        "0 is off, 1-2 low, 3-5 medium and 6 or more high.",
    )


def pump_profile() -> str:
    pump = app.PUMP
    width = pump.maximum // len(pump.bands)
    last = len(pump.bands) - 1
    return _block(
        f"Bed type `ahb_mybed_pump`. Each side takes {pump.minimum}-{pump.maximum} in steps of {pump.step}.",
        _table(
            ("Pressure", "Firmness level"),
            (
                (
                    f"{i * width}-{pump.maximum if i == last else (i + 1) * width - 1}",
                    band.replace("_", " ").capitalize(),
                )
                for i, band in enumerate(pump.bands)
            ),
        ),
    )


def pump_transport() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Commands, write with response", f"`{wire.PUMP_SERVICE}`", f"`{wire.PUMP_CHAR}`"),
                ("Reports, indication", f"`{wire.PUMP_SERVICE}`", f"`{wire.PUMP_CHAR}`"),
            ),
        )
    )


def pump_commands() -> str:
    return _block(
        _table(
            ("Command", "Left", "Right"),
            (
                *(
                    (f"Set firmness {n}", *(_bytes(wire.set_firmness(s, n)) for s in wire.SIDES))
                    for n in (app.PUMP.minimum, 20, app.PUMP.maximum)
                ),
                ("Stop", *(_bytes(wire.stop(s)) for s in wire.SIDES)),
            ),
        )
    )


def pump_state() -> str:
    return _block(
        _table(
            ("Bit", "State"),
            (
                (f"`{int(flag):03X}`", str(flag.name).replace("_", " ").capitalize())
                for flag in wire.PumpState
            ),
        )
    )


BLOCKS: tuple[Block, ...] = (
    (KEESON, "keeson-ahb-mybed", base),
    (KEESON, "keeson-ahb-mybed-status", base_status),
    (GUIDE, "ahb-mybed-profile", pump_profile),
    (GUIDE, "ahb-mybed-transports", pump_transport),
    (GUIDE, "ahb-mybed-commands", pump_commands),
    (GUIDE, "ahb-mybed-state", pump_state),
)
