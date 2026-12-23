"""花花卡莎 1.0: frozen writes and the keys and alarms of every layout.

The literals are the test vectors of the clean-room report. ``fixtures/fafacasa_layouts``
lists each layout's key codes, ``*`` for one that repeats while held, and its alarm codes.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Final

LAYOUTS: Final[dict[str, tuple[str, str]]] = {
    layout: (keys, alarms)
    for layout, (keys, alarms) in json.loads(
        gzip.decompress((Path(__file__).parent / "fixtures/fafacasa_layouts.json.gz").read_bytes())
    ).items()
}
QUERIES: Final = ("6e02010071", "6e08010178", "6e0a000179", "6e1a000088", "5e1a000179")
FROZEN_FRAMES: Final = frozenset({
    *QUERIES,
    # The colour frame as the app builds it. It then overwrites two bytes and the sum of
    # what it writes, which is not copied here.
    "6e0cffff786e0dffff79",
    *["6e01002190", "6e01002291", "6e01002392", "6e01002493", "6e01002594", "6e01002695", "6e01002796", "6e01002998", "6e01002a99", "6e01002b9a", "6e01002c9b", "6e01002d9c", "6e01002e9d", "6e01002f9e", "6e0100309f", "6e010031a0", "6e010032a1", "6e010033a2", "6e010034a3", "6e010035a4", "6e010036a5", "6e010037a6", "6e010038a7", "6e010039a8", "6e01003aa9", "6e01003cab", "6e01003dac", "6e01003fae", "6e010040af", "6e010041b0", "6e010042b1", "6e010043b2", "6e010044b3", "6e010045b4", "6e010046b5", "6e010047b6", "6e010048b7", "6e01004cbb", "6e01004dbc", "6e01004ebd", "6e01004fbe", "6e010058c7", "6e010059c8", "6e01005bca", "6e01005ccb", "6e01005dcc", "6e01005ecd", "6e01005fce", "6e010061d0", "6e010062d1", "6e010063d2", "6e010064d3", "6e010065d4", "6e010066d5", "6e010067d6", "6e010068d7", "6e010069d8", "6e01006cdb", "6e01006edd", "6e010070df", "6e010071e0", "6e010072e1", "6e010073e2", "6e010074e3", "6e010075e4", "6e01009100", "6e01009201", "5e01010161", "5e01010262", "5e01010363", "5e01020061", "5e01020162", "5e01020263", "5e01020364", "5e01030163", "5e01030264", "5e01030365", "5e01030466", "5e01040063", "5e01040164", "5e01040265", "5e01040366", "5e01050064", "5e01050165", "5e01050266", "5e01050367", "5e01050468", "5e01060065", "5e01060166", "5e01060267", "5e01070167", "5e01070268", "5e01070369", "5e01090169", "5e0109026a", "5e0109036b", "5e010b0203071e1605af", "5e010b107a", "5e02010162", "5e02010263", "5e02010364", "5e02020062", "5e02020163", "5e02020264", "5e02020365", "5e02030164", "5e02030265", "5e02030366", "5e02030467", "5e02040064", "5e02040165", "5e02040266", "5e02040367", "5e02050065", "5e02050166", "5e02050267", "5e02050368", "5e02050469", "5e02060066", "5e02060167", "5e02060268", "5e02070168", "5e02070269", "5e0207036a", "5e0209016a", "5e0209026b", "5e0209036c", "5e020b107b", "6e05000073", "6e055a00cd", "6e05a00013", "6e06000074", "6e06002ea2", "6e06002fa3", "6e060030a4", "6e060045b9", "6e060046ba", "6e06004cc0", "6e06004dc1", "6e06004ec2", "6e060058cc", "6e060059cd", "6e06007aee", "6e06007bef", "6e06007cf0", "6e06007df1", "6e06007ef2", "6e06007ff3", "6e060082f6", "6e060083f7", "6e0600a71b", "6e0600a81c", "6e0600aa1e", "6e0600ab1f", "6e0600ad21", "6e0600ae22", "6e0600b024", "6e0600b125", "6e06057cf5", "6e1b0a0093", "6e1c05008f", "6e1d02008d"],
})
