"""Aminach Control's routes and SJRN command table."""

from custom_components.adjustable_bed.codec.richmat import TRANSPORTS
from custom_components.adjustable_bed.profiles import aminach_control as app
from scripts.codec_docs._common import Block, _block, _hex, _table


def render() -> str:
    controls = (
        (label, action)
        for label, action in zip(("Head up", "Head down"), app.MOVEMENT.values(), strict=True)
    )
    commands = (*controls, ("Flat", app.FLAT), ("Toggle bed light", app.LAMP), ("STOP", app.STOP))
    return _block(
        _table(
            ("Services", "Command frames", "Movement refresh"),
            (
                (
                    ", ".join(app.SJRN.transports),
                    "Nordic singleton or WiLinke 6E",
                    f"{app.SJRN.tick_ms} ms",
                ),
            ),
        ),
        _table(
            ("Command", "Nordic", "WiLinke"),
            (
                (label, _hex(action.encode(single=True)), _hex(action.encode(single=False)))
                for label, action in commands
            ),
        ),
        _table(
            ("Startup write", "Scheduled (ms)", "Nordic", "WiLinke"),
            (
                (
                    label,
                    str(delay),
                    _hex(action.encode(single=TRANSPORTS["n1"].single)),
                    _hex(action.encode(single=TRANSPORTS["w1"].single)),
                )
                for delay, label, action in app.STARTUP
            ),
        ),
    )


BLOCKS: list[Block] = [("docs/beds/richmat.md", "aminach-control", render)]
