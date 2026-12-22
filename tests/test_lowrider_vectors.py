"""LowRider profile and codec against every handler's literal."""

from custom_components.adjustable_bed.codec.lowrider import Key, frame
from custom_components.adjustable_bed.profiles.lowrider import FLAT_GUARD_MS, MASSAGE, MOTIONS
from tests.lowrider_vectors import FRAMES


def test_lowrider_frames() -> None:
    actions = {
        **{control: motion.press for control, motion in MOTIONS.items()},
        **{f"{control}_release": motion.releases[0] for control, motion in MOTIONS.items()},
        "pre_release": Key.RELEASE,
        "flat": Key.FLAT,
        **{key.name.lower(): key for key in FLAT_GUARD_MS},
        "massage_on": MASSAGE[1],
        **{key.name.lower(): key for key in MASSAGE},
    }
    assert {action: frame(key).hex() for action, key in actions.items()} == FRAMES
