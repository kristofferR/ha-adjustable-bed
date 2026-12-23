"""SleepMor 1.0.3 and 朗乐福 (Longlife) 2.0.5: every product's buttons as frozen.

``fixtures/richmat_remote_apps.json.gz`` holds them as the accepted reports list
them: item, gesture, key, long key, Nordic key and whether a tap sends the long key.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

FROZEN = json.loads(
    gzip.decompress((Path(__file__).parent / "fixtures/richmat_remote_apps.json.gz").read_bytes())
)
GESTURES = {"sustainPress": "hold", "shortPress": "tap", "shortAndLongPress": "once", "longPress": "once"}
# These products arm their save with a separate MEM button.
MEM = {"E3RM", "GXRM", "JDRM", "JFRM", "JGRM"}


def frozen_keys(code: str, product: dict) -> set[tuple[str, int, int]]:
    """Each (gesture, key, Nordic key) a product's buttons send."""
    keys = set()
    for index in product["cells"]:
        item, operate, short, long, raw, taps_long = FROZEN["cells"][index]
        gesture = GESTURES[operate]
        if taps_long:
            keys.add((gesture, long, long))
            continue
        # A lone long press sends only its long key. The speaker's lock key has
        # no known effect on a tap; holding it locks the control box.
        # T5RN's power button repeats its head massage key.
        if operate != "longPress" and (item, short) != ("ControlBoxLock", 0xD9) and (code, item, short) != ("T5RN", "MassageModeAllOff", 0x4C):
            keys.add((gesture, short, raw))
        if long:
            keys.add(("tap" if code in MEM else "once", long, long))
    # Key 0 is a blank cell, a heading, the phone's own torch or the MEM button.
    return {key for key in keys if key[1]}
