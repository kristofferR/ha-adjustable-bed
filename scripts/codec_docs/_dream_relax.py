"""Dream Relax 1.0.1 bed, control and timing tables."""

from datetime import datetime

from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.profiles.jiecang import (
    DREAM_RELAX,
    DREAM_RELAX_CLOCK_MS,
    DREAM_RELAX_DATA_NOTIFY_MS,
    DREAM_RELAX_LIGHT_RELEASES,
    DREAM_RELAX_MIDDLE_RAIL,
    DREAM_RELAX_MODE_RELEASES,
    DREAM_RELAX_MODELS,
    DREAM_RELAX_RECALL,
    DREAM_RELAX_RECALL_PRESS_MS,
    MOTION_NAME_NOTIFY_MS,
    massage_command,
    memory_command,
    motion_command,
)
from scripts.codec_docs._common import _block, _hex, _table


def _offsets(*offsets: int) -> str:
    return ", ".join(map(str, offsets))


def render() -> str:
    beds = (DREAM_RELAX, DREAM_RELAX_MIDDLE_RAIL)
    controls = [
        *((f"{name} {direction}", [motion_command(bed, "standard_2", axis, direction == "up") for bed in beds])
          for axis, name in (("back", "Back"), ("legs", "Legs")) for direction in ("up", "down")),
        ("Flat", [codec.preset("flat", bed.memory_payload) for bed in beds]),
        *((f"{action} memory {slot}", [memory_command(bed, slot, save=action == "Save") for bed in beds])
          for slot in (1, 2) for action in ("Recall", "Save")),
    ]
    hold, save = DREAM_RELAX.hold, DREAM_RELAX.memory_save
    recall, = DREAM_RELAX_RECALL.releases
    queries = zip(DREAM_RELAX.bootstrap[::2], DREAM_RELAX_MIDDLE_RAIL.bootstrap[::2], strict=True)
    return _block(
        _table(("Bed", "Massage", "Light"), (
            (model.label, *("yes" if fitted else "no" for fitted in (model.massage, model.light)))
            for model in DREAM_RELAX_MODELS.values()
        )),
        _table(("Control", "Cosmo Sydney Comfort, Cosmo Vienna Luxe", "Middle Rail"), (
            (label, *map(_hex, frames)) for label, frames in controls
        )),
        _table(("Massage level", "Head", "Foot"), (
            (str(level), *(_hex(massage_command(DREAM_RELAX, "standard_2", zone, level)) for zone in ("back", "legs")))
            for level in range(len(DREAM_RELAX.massage_levels))
        )),
        _table(("Control or example", "Bytes (hex)"), (
            ("Light toggle", _hex(codec.light_toggle())),
            ("Stop massage", _hex(codec.massage_stop())),
            ("Change massage mode", _hex(codec.massage_mode())),
            ("Short release", _hex(codec.SHORT_RELEASE)),
            ("Long release", _hex(codec.LONG_RELEASE)),
            ("Factory reset", _hex(codec.FACTORY_RESET)),
            ("Clock, 2026-12-23 07:05:09", _hex(codec.clock(datetime(2026, 12, 23, 7, 5, 9)))),
            ("FF06 name Bed1", _hex(b"Bed1")),
            ("FE63 name Bed1", _hex(codec.g3_name(b"Bed1"))),
        )),
        _table(("Gesture", "Milliseconds"), (
            ("Movement repeat while held", str(hold.repeat_ms)),
            ("Flat and memory recall repeat while held", str(DREAM_RELAX_RECALL.repeat_ms)),
            ("Short release after letting go", f"{hold.releases[0][0]} (movement), {recall[0]} (flat and memories)"),
            ("One press of Flat or a memory in Home Assistant", str(DREAM_RELAX_RECALL_PRESS_MS)),
            ("Memory save", _offsets(*(i * save.repeat_ms for i in range(save.repeats)))),
            ("Short, long and short release after the light toggle", _offsets(*(at for at, _ in DREAM_RELAX_LIGHT_RELEASES))),
            ("Long and short release after a massage mode change", _offsets(*(at for at, _ in DREAM_RELAX_MODE_RELEASES))),
            ("Subscribe to data after discovery", str(DREAM_RELAX_DATA_NOTIFY_MS)),
            ("Clock after subscribing", _offsets(*DREAM_RELAX_CLOCK_MS)),
            ("Subscribe to FE63 after data", str(MOTION_NAME_NOTIFY_MS)),
        )),
        _table(("Query after subscribing (ms)", "Cosmo Sydney Comfort, Cosmo Vienna Luxe", "Middle Rail"), (
            (_offsets(at, at + 100), _hex(first), _hex(second)) for (at, first), (_, second) in queries
        )),
    )
