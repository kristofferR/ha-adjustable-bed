"""AI Bed reference tables rendered through their proved codecs."""

from custom_components.adjustable_bed.beds.ai_bed.controller import FIXED, FIXED_LABELS
from custom_components.adjustable_bed.beds.ai_bed.qc import ITEMS
from custom_components.adjustable_bed.codec import ai_bed as codec
from custom_components.adjustable_bed.profiles.ai_bed import (
    AUDIO_COMMANDS,
    PROFILES,
    SLEEP_AID_RESET_VOLUME,
    Profile,
)
from custom_components.adjustable_bed.profiles.mpe_v2 import (
    COMFORT_COMMANDS,
    MODEL_PROFILES,
    MODEL_SELECTORS,
)

from ._common import Block, _block, _hex, _table


def route_commands(profile: Profile) -> list[str]:
    return _table(
        ("Action", "Frame", "Gesture"),
        (
            (
                action.label,
                _hex(profile.encode(action)),
                "Held" if action.motion else "Save" if action.save else "Recall",
            )
            for action in profile.actions.values()
        ),
    )


def primary() -> str:
    return _block(
        [
            *route_commands(PROFILES["305"]),
            "",
            *_table(
                ("Action", "Frame"),
                (
                    (FIXED_LABELS[key], _hex(codec.frame(opcode, params)))
                    for key, (opcode, params) in FIXED.items()
                ),
            ),
        ]
    )


def routes() -> str:
    return _block(
        _table(
            ("Profile", "Service", "Write", "Notify", "Refresh ms", "Release frames"),
            (
                (p.key, p.service, p.write, p.notify, str(p.refresh_ms), str(p.release_count))
                for p in PROFILES.values()
                if p.key != "unselected"
            ),
        )
    )


def qc_phases() -> str:
    rows = []
    for name, item in ITEMS.items():
        packets = [phase.packet for phase in item.phases if phase.packet]
        if item.finish:
            packets.append(item.finish)
        rows.append((name.replace("_", " ").capitalize(), ", ".join(map(_hex, packets))))
    return _block(
        _table(("Check", "Phase writes"), rows)
    )


def mpe_models() -> str:
    return _block(
        _table(
            ("Model", "Bluetooth name contains", "Refresh ms"),
            (
                (
                    model,
                    ", ".join(f"`{name}`" for name in MODEL_SELECTORS[model]),
                    str(MODEL_PROFILES[model].refresh_ms or "n/a"),
                )
                for model in sorted(MODEL_SELECTORS)
            ),
        )
    )


def mpe_comfort() -> str:
    return _block(
        _table(
            ("Action", "Frame"),
            (
                (FIXED_LABELS[key], _hex(codec.frame(opcode, params)))
                for key, (opcode, params) in COMFORT_COMMANDS.items()
            ),
        )
    )


def audio() -> str:
    return _block(
        _table(
            ("Action", "Frame"),
            [
                *(
                    (key.replace("_", " ").capitalize(), _hex(codec.frame(opcode, params)))
                    for key, (opcode, params) in AUDIO_COMMANDS.items()
                ),
                ("Music track 1 (1 to 12)", _hex(codec.music_track(1))),
                ("Music volume 31 (0 to 31)", _hex(codec.music_volume(31))),
                ("Music state query (309)", _hex(codec.query((4,)))),
                ("Bone conduction query", _hex(codec.BONE_CONDUCTION_QUERY)),
                ("Bone conduction left on, right off", _hex(codec.bone_conduction(1, 0))),
                ("Sleep Aid music: stop after 30 min, volume 19, track 4",
                 _hex(codec.sleep_aid_music(30, 19, 4))),
                ("Sleep Aid music: timed stop off", _hex(codec.sleep_aid_music(None))),
                ("Sleep Aid reset music", _hex(codec.sleep_aid_music(None, SLEEP_AID_RESET_VOLUME))),
            ],
        )
    )


BLOCKS: list[Block] = [
    ("docs/beds/ai_bed.md", "ai-bed-routes", routes),
    ("docs/beds/ai_bed.md", "ai-bed-primary", primary),
    ("docs/beds/ai_bed.md", "ai-bed-qc", qc_phases),
    ("docs/beds/ai_bed.md", "ai-bed-audio", audio),
    ("docs/beds/ai_bed.md", "ai-bed-v2-controls", lambda: _block(route_commands(PROFILES["201"]))),
    ("docs/beds/ai_bed.md", "mpe-models", mpe_models),
    ("docs/beds/ai_bed.md", "mpe-v2-controls", lambda: _block(route_commands(MODEL_PROFILES["202"]))),
    ("docs/beds/ai_bed.md", "mpe-comfort", mpe_comfort),
    ("docs/beds/ai_bed.md", "mpe-limos-controls", lambda: _block(route_commands(MODEL_PROFILES["limos"]))),
    ("docs/beds/limoss.md", "ai-bed-limos", lambda: _block(route_commands(PROFILES["limos"]))),
    ("docs/beds/richmat.md", "ai-bed-hj001", lambda: _block(route_commands(PROFILES["hj001"]))),
    ("docs/beds/richmat.md", "ai-bed-qrrm", lambda: _block(route_commands(PROFILES["qrrm"]))),
]
