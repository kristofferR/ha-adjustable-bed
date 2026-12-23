"""S-Matic frames, and how levels are written and read."""

from custom_components.adjustable_bed.codec import smatic as wire
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/smatic.md"


def commands() -> str:
    return _block(
        _table(
            ("Shoulder", "Hip", "Frame"),
            (
                (str(shoulder), str(hip), _hex(wire.firmness(shoulder, hip)))
                for shoulder, hip in ((1, 1), (20, 1), (1, 20), (20, 20), (11, 16))
            ),
        ),
        f"Recalibrate: {_hex(wire.RECALIBRATE)}.",
    )


def readings() -> str:
    def level(raw: int) -> str:
        levels = wire.levels(bytes((1, 1, raw, 0, 2, raw, 0)))
        assert levels is not None
        return str(levels[0])

    return _block(
        _table(
            ("Byte", "Level when written", "Level when read"),
            (
                (
                    f"`{raw:02X}`",
                    str(raw + 1) if raw + 1 in wire.LEVELS else "–",
                    level(raw),
                )
                for raw in (0x00, 0x01, 0x05, 0x06, 0x13, 0x32, 0x5F)
            ),
        ),
        _table(
            ("Notification starts with", "Meaning"),
            (
                (f"`{wire.CALIBRATION_STARTED:02X}`", "Calibration started"),
                (f"`{wire.CALIBRATION_ENDED:02X}`", "Calibration ended"),
            ),
        ),
    )


BLOCKS: list[Block] = [(GUIDE, f"smatic-{fn.__name__}", fn) for fn in (commands, readings)]
