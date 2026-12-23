"""Bevmarks com.loctek.powerbedapp 1.0.3 (3): two layouts the user picks.

The app keeps the choice itself and never checks it against the bed. Button M2
is wire slot 3 and M3 is wire slot 2, for recall and save alike.
"""

from typing import Final

from .flexispot import FlexispotProfile

NAME: Final = "W_LeGe"
REFRESH_MS: Final = 200
RELEASE_MS: Final = 100
SAVE_HOLD_MS: Final = 5000
MODES: Final = ("mode_0", "mode_1", "mode_2", "mode_3")

_MOTORS: Final = (("back", 1), ("feet", 2))
PROFILES: Final = {
    "s5_v1": FlexispotProfile(
        "s5_v1",
        "S5-V1 (Read books button, no massage)",
        _MOTORS,
        (("anti_snore", 4), ("reading", 3)),
        light=False,
        massage=False,
    ),
    "s5_v2": FlexispotProfile(
        "s5_v2",
        "S5-V2 (M1 to M3 buttons and massage)",
        _MOTORS,
        (("memory_1", 1), ("memory_2", 3), ("memory_3", 2), ("anti_snore", 4)),
        light=False,
    ),
}
