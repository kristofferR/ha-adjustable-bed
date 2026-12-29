"""Frozen frames per Richmat profile, the vectors the codec must reproduce.

App profiles list the single-frame literals of their accepted APK Protocol Audit
evidence; a literal of back-to-back 5-byte frames is split into its frames.
Routes without an accepted report list the frames the pre-v5 controller sent,
captured with every remote code, framing and light family. Parameterized colour
frames are left out of those captures.
"""

import gzip
import json
from pathlib import Path

from tests.bedtech_classic_vectors import FROZEN_FRAMES as BEDTECH_CLASSIC_FRAMES
from tests.bedtech_vectors import FROZEN_FRAMES as BEDTECH_APP_FRAMES
from tests.doctor_sleep_vectors import FROZEN_FRAMES as DOCTOR_SLEEP_FRAMES
from tests.fafacasa_vectors import FROZEN_FRAMES as FAFACASA_FRAMES
from tests.jerome_vectors import FROZEN_FRAMES as JEROME_FROZEN_FRAMES
from tests.richmat_axisdrive_vectors import CATALOG as AXISDRIVE_CATALOG
from tests.richmat_axisdrive_vectors import VECTORS as AXISDRIVE_VECTORS
from tests.richmat_rise_vectors import FROZEN_FRAMES as RISE_FROZEN_FRAMES
from tests.rmbed_vectors import FROZEN_FRAMES as RMBED_FRAMES


def _tss_remote_frames() -> frozenset[str]:
    folder = Path(__file__).parent / "fixtures/tss_remote"
    rows = json.loads(gzip.decompress((folder / "command-table.json.gz").read_bytes()))
    frames = {row["mode_zero_literal"].lower() for row in rows}
    for row in json.loads((folder / "fixed-command-table.json").read_text()):
        literal = row["bytes"].lower()
        if literal and all(c in "0123456789abcdef" for c in literal):
            frames.add(literal)
    for row in json.loads((folder / "literal-vectors.json").read_text()):
        literal = row["expected_bytes"].lower()
        if "rgb" in row["inputs"] or "minutes" in row["inputs"]:
            frames.update(literal[i:i + 10] for i in range(0, len(literal), 10))
        else:
            frames.add(literal)
    return frozenset(frames)


def _axisdrive_frames() -> frozenset[str]:
    # The report also freezes the alarm/LED probes and the two cancellation writes.
    frames = {"6e08010178", "6e0a000179", "6e05000073", "6e06000074"}
    frames.update(
        frame for layout in AXISDRIVE_CATALOG.values() for row in layout
        for frame in row[2:] if frame is not None
    )
    for row in AXISDRIVE_VECTORS:
        if row["id"] == "P1-malformed-Y6RM":
            # The raw malformed operand uses the app decoder, not a checksummed frame.
            continue
        literal = row["expected_bytes"]
        if "rgb" in row["inputs"]:
            frames.update(literal[i:i + 10] for i in range(0, len(literal), 10))
        else:
            frames.update(literal.split(" then "))
    return frozenset(frames)


def _mlily() -> frozenset[str]:
    fixture = Path(__file__).parent / "fixtures/mlily/wire.json.gz"
    inherited = {row["hex"] for row in json.loads(gzip.decompress(fixture.read_bytes()))}
    sides = fixture.with_name("sides.json.gz")
    return frozenset(inherited | {row[-1] for row in json.loads(gzip.decompress(sides.read_bytes()))})


def _galaxy() -> frozenset[str]:
    """A09 primary arm64 frozen normal literals, no cross-app inference."""
    root = Path(__file__).parent / "fixtures/galaxy"
    ordinary = json.loads(gzip.decompress((root / "ordinary.json.gz").read_bytes()))
    common = json.loads(gzip.decompress((root / "common.json.gz").read_bytes()))
    frames = {bytes.fromhex(row[5]).hex() for row in ordinary}
    surface = json.loads(gzip.decompress((root / "surface.json.gz").read_bytes()))
    frames.update(row[4] for row in surface)
    countdown = json.loads(gzip.decompress((root / "countdown.json.gz").read_bytes()))
    frames.update(
        bytes.fromhex(call["expected_bytes"]).hex()
        for row in countdown
        for call in row["expected"]["calls"]
    )
    for row in common:
        if row["protocol"] == "P-NORMAL" and row["builder"] not in ("desk", "crc_frame"):
            data = bytes.fromhex(row["expected_bytes"])
            size = 5 if row["builder"] == "color" else len(data)
            frames.update(data[i : i + size].hex() for i in range(0, len(data), size))
    return frozenset(frames)


def _richmat_remote_apps() -> dict[str, frozenset[str]]:
    """The brands of the remote apps: every fixed write their accepted reports list."""
    fixtures = Path(__file__).parent / "fixtures"
    frames = json.loads(gzip.decompress((fixtures / "richmat_remote_apps_frames.json.gz").read_bytes()))
    frames |= json.loads(gzip.decompress((fixtures / "richmat_brand_apps.json.gz").read_bytes()))["frames"]
    return {app: frozenset(rows) for app, rows in frames.items()}


def _goodvibe() -> frozenset[str]:
    """Good Vibe Sleep 2.0.1: the accepted report's vectors in ``fixtures/goodvibe``.

    Every catalog action alternative, the inline startup, release and timer
    frames, and the settings, alarm and time-sync builders, plus the cancelled
    countdown the pre-v5 controller sent, which no fixture lists.
    """
    fixtures = Path(__file__).parent / "fixtures" / "goodvibe"

    def rows(name: str) -> list:
        return json.loads((fixtures / f"{name}.json").read_text())

    writes = [bytes.fromhex(row[4]) for name in ("actions", "inline") for row in rows(name)]
    writes += [bytes(row["expected"]) for row in rows("advanced")]
    writes += [bytes(row["expected_bytes"]) for row in rows("alarms")]
    writes += [bytes(frame) for row in rows("time_sync") for frame in row["frames"]]
    frames = {"6e05000073", "6e06000074"}
    for data in writes:
        # The colour write carries two 5-byte frames.
        size = 5 if data[:2] == b"\x6e\x0c" else len(data)
        frames |= {data[i : i + size].hex() for i in range(0, len(data), size)}
    return frozenset(frames)


# RUF and Richmat apps (PR #928): RUF, W.Silver, AMERICANSTAR, Bailey and TX run the MH
# library over their own accepted model catalogs (beds/ruf_richmat/data). Each app freezes
# every fixed frame the merged pre-v5 controller sends: the session queries plus
# each catalog control. The accepted control vectors in
# tests/fixtures/ruf_richmat_control_vectors.json.gz are a subset of each set.
_RUF_RICHMAT_SHARED: frozenset[str] = frozenset(
    {
        "5e1a000179",
        "5e1b00017a",
        "6e01002493",
        "6e01002594",
        "6e01002695",
        "6e01002796",
        "6e01002998",
        "6e01002a99",
        "6e010031a0",
        "6e01003cab",
        "6e01006edd",
        "6e010075e4",
        "6e010084f3",
        "6e02010071",
        "6e05000073",
        "6e06000074",
        "6e08010178",
        "6e0a000179",
        "6e1a000088",
        "6e2100008f",
        "6e22000090",
        "6e88c210c8",
        "6e88c220d8",
        "6e9a000008",
        "6e9a100018",
        "6e9a300139",
        "6e9a30023a",
        "6e9a30033b",
        "6e9a30043c",
        "6e9aa000a8",
        "6e9ab000b8",
        "6e9ac000c8",
    }
)
_RUF_RICHMAT: dict[str, frozenset[str]] = {
    "ruf": _RUF_RICHMAT_SHARED
    | frozenset(
        {
            "6e15010185",
            "6e2008010300009a",
            "6e2008010500009c",
            "6e20080201000099",
            "6e20080b020000a3",
        }
    ),
    "wsilver2": _RUF_RICHMAT_SHARED
    | frozenset(
        {
            "6e0100fe6d",  # W.Silver 1.1.23 DJRN/DKRN timing levelling.
            "6e0100f867",  # W.Silver 1.1.23 ELRN head-up save.
            "6e01002190",
            "6e01002291",
            "6e01002392",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010033a2",
            "6e010034a3",
            "6e010036a5",
            "6e010037a6",
            "6e010038a7",
            "6e010039a8",
            "6e01003aa9",
            "6e01003dac",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010043b2",
            "6e010044b3",
            "6e010045b4",
            "6e010046b5",
            "6e010047b6",
            "6e010048b7",
            "6e010049b8",
            "6e01004ab9",
            "6e01004cbb",
            "6e01004dbc",
            "6e01004ebd",
            "6e01004fbe",
            "6e010050bf",
            "6e010056c5",
            "6e010057c6",
            "6e010058c7",
            "6e010059c8",
            "6e01005bca",
            "6e01005ccb",
            "6e01005dcc",
            "6e01005ecd",
            "6e01005fce",
            "6e010060cf",
            "6e010061d0",
            "6e010062d1",
            "6e010063d2",
            "6e010064d3",
            "6e010065d4",
            "6e010066d5",
            "6e010067d6",
            "6e010068d7",
            "6e010069d8",
            "6e01006ad9",
            "6e01006bda",
            "6e01006cdb",
            "6e01006fde",
            "6e010070df",
            "6e010071e0",
            "6e010072e1",
            "6e010073e2",
            "6e010074e3",
            "6e010076e5",
            "6e010086f5",
            "6e01008efd",
            "6e01008ffe",
            "6e010090ff",
            "6e01009100",
            "6e01009201",
            "6e01009c0b",
            "6e01009d0c",
            "6e01009e0d",
            "6e01009f0e",
            "6e0100a00f",
            "6e0100a110",
            "6e0100a211",
            "6e0100af1e",
            "6e0100b221",
            "6e0100b322",
            "6e0100b726",
            "6e0100b827",
            "6e0100b928",
            "6e0100bc2b",
            "6e0100c433",
            "6e0100c534",
            "6e0100d241",
            "6e0100d342",
            "6e0100d443",
            "6e0100d544",
            "6e0100d645",
            "6e0100d746",
            "6e0100d847",
            "6e0100e04f",
            "6e0100e150",
            "6e0100f05f",
            "6e0100f160",
            "6e0100f261",
            "6e0100f362",
            "6e0100f463",
            "6e0100f564",
            "6e0100f665",
            "6e0100f766",
            "6e15010185",
            "6e2008050100009c",
        }
    ),
    "americanstar": _RUF_RICHMAT_SHARED
    | frozenset(
        {
            "6e01002190",
            "6e01002291",
            "6e01002392",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010033a2",
            "6e010034a3",
            "6e010036a5",
            "6e010037a6",
            "6e010038a7",
            "6e010039a8",
            "6e01003aa9",
            "6e01003dac",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010043b2",
            "6e010044b3",
            "6e010045b4",
            "6e010046b5",
            "6e010047b6",
            "6e010048b7",
            "6e010049b8",
            "6e01004ab9",
            "6e01004cbb",
            "6e01004dbc",
            "6e01004ebd",
            "6e01004fbe",
            "6e010050bf",
            "6e010056c5",
            "6e010057c6",
            "6e010058c7",
            "6e010059c8",
            "6e01005bca",
            "6e01005ccb",
            "6e01005dcc",
            "6e01005ecd",
            "6e01005fce",
            "6e010060cf",
            "6e010061d0",
            "6e010062d1",
            "6e010063d2",
            "6e010064d3",
            "6e010065d4",
            "6e010066d5",
            "6e010067d6",
            "6e010068d7",
            "6e010069d8",
            "6e01006ad9",
            "6e01006bda",
            "6e01006cdb",
            "6e01006fde",
            "6e010070df",
            "6e010071e0",
            "6e010072e1",
            "6e010073e2",
            "6e010074e3",
            "6e010076e5",
            "6e010086f5",
            "6e01008efd",
            "6e01008ffe",
            "6e010090ff",
            "6e01009100",
            "6e01009201",
            "6e01009c0b",
            "6e01009d0c",
            "6e01009e0d",
            "6e01009f0e",
            "6e0100a00f",
            "6e0100a110",
            "6e0100a211",
            "6e0100af1e",
            "6e0100b221",
            "6e0100b322",
            "6e0100b726",
            "6e0100b827",
            "6e0100b928",
            "6e0100bc2b",
            "6e0100c433",
            "6e0100c534",
            "6e0100d241",
            "6e0100d342",
            "6e0100d443",
            "6e0100d544",
            "6e0100d645",
            "6e0100d746",
            "6e0100d847",
            "6e0100e04f",
            "6e0100e150",
            "6e0100f05f",
            "6e0100f160",
            "6e0100f261",
            "6e0100f362",
            "6e0100f463",
            "6e0100f564",
            "6e0100f665",
            "6e0100f766",
            "6e0100fe6d",
            "6e15010185",
            "6e2008010300009a",
            "6e2008010500009c",
            "6e20080201000099",
            "6e2008050100009c",
            "6e20080b020000a3",
        }
    ),
    "bailey2": _RUF_RICHMAT_SHARED
    | frozenset(
        {
            "6e01002190",
            "6e01002291",
            "6e01002392",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010032a1",
            "6e010033a2",
            "6e010036a5",
            "6e010037a6",
            "6e010038a7",
            "6e010039a8",
            "6e01003aa9",
            "6e01003dac",
            "6e01003ead",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010043b2",
            "6e010044b3",
            "6e010045b4",
            "6e010046b5",
            "6e010047b6",
            "6e010048b7",
            "6e01004cbb",
            "6e01004dbc",
            "6e01004ebd",
            "6e01004fbe",
            "6e010056c5",
            "6e010057c6",
            "6e010058c7",
            "6e010059c8",
            "6e01005bca",
            "6e01005ccb",
            "6e01005dcc",
            "6e01005ecd",
            "6e01005fce",
            "6e010061d0",
            "6e010062d1",
            "6e010063d2",
            "6e010064d3",
            "6e010065d4",
            "6e010066d5",
            "6e010067d6",
            "6e010068d7",
            "6e010069d8",
            "6e01006cdb",
            "6e010070df",
            "6e010071e0",
            "6e010072e1",
            "6e010073e2",
            "6e010074e3",
            "6e01009100",
            "6e01009201",
            "6e01009c0b",
            "6e01009d0c",
            "6e01009e0d",
            "6e01009f0e",
            "6e0100a110",
            "6e0100a211",
            "6e0100af1e",
            "6e0100b221",
            "6e0100b322",
            "6e0100bc2b",
            "6e0100d241",
            "6e0100d342",
            "6e0100d443",
            "6e0100d544",
            "6e0100d645",
            "6e0100d746",
            "6e0100f05f",
            "6e0100f160",
            "6e0100f463",
            "6e0100f564",
            "6e15010185",
            "6e2008010300009a",
            "6e2008010500009c",
            "6e20080201000099",
            "6e2008050100009c",
            "6e20080b020000a3",
        }
    ),
    "tx": _RUF_RICHMAT_SHARED
    | frozenset(
        {
            "6e01002190",
            "6e01002291",
            "6e01002392",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010033a2",
            "6e010034a3",
            "6e010036a5",
            "6e010037a6",
            "6e010038a7",
            "6e010039a8",
            "6e01003aa9",
            "6e01003dac",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010043b2",
            "6e010044b3",
            "6e010045b4",
            "6e010046b5",
            "6e010047b6",
            "6e010048b7",
            "6e010049b8",
            "6e01004ab9",
            "6e01004cbb",
            "6e01004dbc",
            "6e01004ebd",
            "6e01004fbe",
            "6e010050bf",
            "6e010056c5",
            "6e010057c6",
            "6e010058c7",
            "6e010059c8",
            "6e01005bca",
            "6e01005ccb",
            "6e01005dcc",
            "6e01005ecd",
            "6e01005fce",
            "6e010061d0",
            "6e010062d1",
            "6e010063d2",
            "6e010064d3",
            "6e010065d4",
            "6e010066d5",
            "6e010067d6",
            "6e010068d7",
            "6e010069d8",
            "6e01006ad9",
            "6e01006bda",
            "6e01006cdb",
            "6e01006fde",
            "6e010070df",
            "6e010071e0",
            "6e010072e1",
            "6e010073e2",
            "6e010074e3",
            "6e010076e5",
            "6e010086f5",
            "6e010090ff",
            "6e01009100",
            "6e01009201",
            "6e01009c0b",
            "6e01009d0c",
            "6e01009e0d",
            "6e01009f0e",
            "6e0100a00f",
            "6e0100a110",
            "6e0100a211",
            "6e0100af1e",
            "6e0100b221",
            "6e0100b322",
            "6e0100b726",
            "6e0100b827",
            "6e0100b928",
            "6e0100bc2b",
            "6e0100c534",
            "6e0100d241",
            "6e0100d342",
            "6e0100d443",
            "6e0100d544",
            "6e0100d645",
            "6e0100d746",
            "6e0100d847",
            "6e0100e04f",
            "6e0100e150",
            "6e0100f05f",
            "6e0100f160",
            "6e0100f261",
            "6e0100f362",
            "6e0100f463",
            "6e0100f564",
            "6e0100f665",
            "6e0100f766",
            "6e2008050100009c",
        }
    ),
}


# Richmat MH apps: the five apps share one BLE library and their
# reconciled builders are identical, so every app freezes the union of the five
# accepted reports: revive3 1.0.26 (-055-006), best_mattress 1.1.1 (-055-005),
# blvd_home 1.0.1 (-055-008), harmony 1.0.0 (-055-006), idealbed 2.4.2 (-055-003).
_RICHMAT_MH: frozenset[str] = frozenset(
    {
        "5e00010261",
        "5e01000362",
        "5e01010161",
        "5e01010363",
        "5e01020061",
        "5e01020364",
        "5e01030163",
        "5e01030264",
        "5e01030365",
        "5e01040366",
        "5e01050064",
        "5e01050367",
        "5e01060065",
        "5e01060166",
        "5e01060368",
        "5e01070369",
        "5e01080168",
        "5e01080269",
        "5e0108036a",
        "5e0109036b",
        "5e010b0102081e0c0fae",
        "5e010b016b",
        "5e010b020300006f",
        "5e010b0203061e050098",
        "5e010b0203071e0c22c2",
        "5e010b0203071e94",
        "5e010b036d",
        "5e010b107a",
        "5e0110107f",
        "5e02000363",
        "5e02010263",
        "5e02010364",
        "5e02020365",
        "5e02030366",
        "5e02040367",
        "5e02050166",
        "5e02050368",
        "5e02060369",
        "5e0207036a",
        "5e02080169",
        "5e0208026a",
        "5e0208036b",
        "5e0209036c",
        "5e020b0203071e0c22c3",
        "5e020b036e",
        "5e020b107b",
        "5e03001071",
        "5e03010062",
        "5e03010163",
        "5e03010264",
        "5e03010365",
        "5e03010466",
        "5e03010567",
        "5e03010668",
        "5e03010769",
        "5e0301086a",
        "5e0301096b",
        "5e0301ff61",
        "5e03020063",
        "5e03020164",
        "5e03020265",
        "5e03020366",
        "5e03030064",
        "5e03030165",
        "5e03030266",
        "5e03030367",
        "5e03040065",
        "5e03040166",
        "5e03040267",
        "5e03040368",
        "5e03050167",
        "5e03050268",
        "5e03050369",
        "5e03060168",
        "5e03060269",
        "5e0306036a",
        "5e03070169",
        "5e0307026a",
        "5e0307036b",
        "5e0308016a",
        "5e0308026b",
        "5e0308036c",
        "5e0309016b",
        "5e0309026c",
        "5e0309036d",
        "5e030a016c",
        "5e030a026d",
        "5e030a036e",
        "5e030b000103071e95",
        "5e030b000203071e96",
        "5e030b000303071e97",
        "5e030b010103071e96",
        "5e030b010203071e162dda",
        "5e030b010203071e97",
        "5e030b010302062d173bf7",
        "5e030b010302071e0c22c5",
        "5e030b010302081e0c0fb3",
        "5e030b010303071e98",
        "5e030b020103071e97",
        "5e030b020103082d060fbc",
        "5e030b020203071e98",
        "5e030b020203082d060fbd",
        "5e030b0203010000173bc4",
        "5e030b020303061e05009d",
        "5e030b020303071e99",
        "5e030b020303082d060fbe",
        "5e030b020403071e9a",
        "5e030b107c",
        "5e030b117d",
        "5e030b127e",
        "5e030bff6b",
        "5e1a00010103020303020403050206010701080109020b0203061eec",
        "5e1a000179",
        "5e1a00100102020303010403050206000701090108010b0202071ef7",
        "5e1b00010102020103020403050306020701080109020a030b010202071efa",
        "5e1b00010107020303000403050306020703080309020a010b020303061e03",
        "5e1b00017a",
        "5e1b00100103020103020403050206010703080209010a030b020302071e0c",
        "6e01002190",
        "6e01002291",
        "6e01002392",
        "6e01002493",
        "6e01002594",
        "6e01002695",
        "6e01002796",
        "6e01002998",
        "6e01002a99",
        "6e01002b9a",
        "6e01002c9b",
        "6e01002d9c",
        "6e01002e9d",
        "6e01002f9e",
        "6e0100309f",
        "6e010031a0",
        "6e010032a1",
        "6e010033a2",
        "6e010034a3",
        "6e010036a5",
        "6e010037a6",
        "6e010038a7",
        "6e010039a8",
        "6e01003aa9",
        "6e01003cab",
        "6e01003dac",
        "6e01003fae",
        "6e010040af",
        "6e010041b0",
        "6e010042b1",
        "6e010043b2",
        "6e010045b4",
        "6e010046b5",
        "6e010047b6",
        "6e010048b7",
        "6e01004cbb",
        "6e01004dbc",
        "6e01004ebd",
        "6e01004fbe",
        "6e010058c7",
        "6e010059c8",
        "6e01005bca",
        "6e01005ccb",
        "6e01005dcc",
        "6e01005ecd",
        "6e01005fce",
        "6e010061d0",
        "6e010062d1",
        "6e010063d2",
        "6e010064d3",
        "6e010065d4",
        "6e010066d5",
        "6e010067d6",
        "6e010068d7",
        "6e010069d8",
        "6e01006cdb",
        "6e01006edd",
        "6e01006fde",
        "6e010070df",
        "6e010071e0",
        "6e010072e1",
        "6e010073e2",
        "6e010074e3",
        "6e010075e4",
        "6e010076e5",
        "6e010084f3",
        "6e010090ff",
        "6e01009100",
        "6e01009201",
        "6e01009c0b",
        "6e01009d0c",
        "6e01009e0d",
        "6e01009f0e",
        "6e0100a110",
        "6e0100a211",
        "6e0100af1e",
        "6e0100b221",
        "6e0100b322",
        "6e0100b726",
        "6e0100b827",
        "6e0100b928",
        "6e0100c02f",
        "6e0100d241",
        "6e0100d342",
        "6e0100d443",
        "6e0100d544",
        "6e0100d645",
        "6e0100d746",
        "6e0100d847",
        "6e0100f05f",
        "6e0100f160",
        "6e0100f261",
        "6e0100f362",
        "6e0100f463",
        "6e0100f564",
        "6e0100f665",
        "6e0100f766",
        "6e01012191",
        "6e01012292",
        "6e01012393",
        "6e01012494",
        "6e01012595",
        "6e01012696",
        "6e01012797",
        "6e01012999",
        "6e01012a9a",
        "6e01012b9b",
        "6e01012c9c",
        "6e01012d9d",
        "6e01012e9e",
        "6e01012f9f",
        "6e010130a0",
        "6e010131a1",
        "6e010132a2",
        "6e010133a3",
        "6e010134a4",
        "6e010136a6",
        "6e010137a7",
        "6e010138a8",
        "6e010139a9",
        "6e01013aaa",
        "6e01013cac",
        "6e01013dad",
        "6e01013faf",
        "6e010140b0",
        "6e010141b1",
        "6e010142b2",
        "6e010143b3",
        "6e010145b5",
        "6e010146b6",
        "6e010147b7",
        "6e010148b8",
        "6e01014cbc",
        "6e01014dbd",
        "6e01014ebe",
        "6e01014fbf",
        "6e010158c8",
        "6e010159c9",
        "6e01015bcb",
        "6e01015ccc",
        "6e01015dcd",
        "6e01015ece",
        "6e01015fcf",
        "6e010161d1",
        "6e010162d2",
        "6e010163d3",
        "6e010164d4",
        "6e010165d5",
        "6e010166d6",
        "6e010167d7",
        "6e010168d8",
        "6e010169d9",
        "6e01016cdc",
        "6e01016ede",
        "6e01016fdf",
        "6e010170e0",
        "6e010171e1",
        "6e010172e2",
        "6e010173e3",
        "6e010174e4",
        "6e010175e5",
        "6e010176e6",
        "6e010184f4",
        "6e01019000",
        "6e01019101",
        "6e01019202",
        "6e01019c0c",
        "6e01019d0d",
        "6e01019e0e",
        "6e01019f0f",
        "6e0101a111",
        "6e0101a212",
        "6e0101af1f",
        "6e0101b222",
        "6e0101b323",
        "6e0101b727",
        "6e0101b828",
        "6e0101b929",
        "6e0101d242",
        "6e0101d343",
        "6e0101d444",
        "6e0101d545",
        "6e0101d646",
        "6e0101d747",
        "6e0101d848",
        "6e0101f060",
        "6e0101f161",
        "6e0101f262",
        "6e0101f363",
        "6e0101f464",
        "6e0101f565",
        "6e0101f666",
        "6e0101f767",
        "6e01022192",
        "6e01022293",
        "6e01022394",
        "6e01022495",
        "6e01022596",
        "6e01022697",
        "6e01022798",
        "6e0102299a",
        "6e01022a9b",
        "6e01022b9c",
        "6e01022c9d",
        "6e01022d9e",
        "6e01022e9f",
        "6e01022fa0",
        "6e010230a1",
        "6e010231a2",
        "6e010232a3",
        "6e010233a4",
        "6e010234a5",
        "6e010236a7",
        "6e010237a8",
        "6e010238a9",
        "6e010239aa",
        "6e01023aab",
        "6e01023cad",
        "6e01023dae",
        "6e01023fb0",
        "6e010240b1",
        "6e010241b2",
        "6e010242b3",
        "6e010243b4",
        "6e010245b6",
        "6e010246b7",
        "6e010247b8",
        "6e010248b9",
        "6e01024cbd",
        "6e01024dbe",
        "6e01024ebf",
        "6e01024fc0",
        "6e010258c9",
        "6e010259ca",
        "6e01025bcc",
        "6e01025ccd",
        "6e01025dce",
        "6e01025ecf",
        "6e01025fd0",
        "6e010261d2",
        "6e010262d3",
        "6e010263d4",
        "6e010264d5",
        "6e010265d6",
        "6e010266d7",
        "6e010267d8",
        "6e010268d9",
        "6e010269da",
        "6e01026cdd",
        "6e01026edf",
        "6e01026fe0",
        "6e010270e1",
        "6e010271e2",
        "6e010272e3",
        "6e010273e4",
        "6e010274e5",
        "6e010275e6",
        "6e010276e7",
        "6e010284f5",
        "6e01029001",
        "6e01029102",
        "6e01029203",
        "6e01029c0d",
        "6e01029d0e",
        "6e01029e0f",
        "6e01029f10",
        "6e0102a112",
        "6e0102a213",
        "6e0102af20",
        "6e0102b223",
        "6e0102b324",
        "6e0102b728",
        "6e0102b829",
        "6e0102b92a",
        "6e0102d243",
        "6e0102d344",
        "6e0102d445",
        "6e0102d546",
        "6e0102d647",
        "6e0102d748",
        "6e0102d849",
        "6e0102f061",
        "6e0102f162",
        "6e0102f263",
        "6e0102f364",
        "6e0102f465",
        "6e0102f566",
        "6e0102f667",
        "6e0102f768",
        "6e02010071",
        "6e05000073",
        "6e052c009f",
        "6e05a00013",
        "6e05c20035",
        "6e05c20338",
        "6e05fe0273",
        "6e06000074",
        "6e06012499",
        "6e06012ea3",
        "6e060177ec",
        "6e060178ed",
        "6e060179ee",
        "6e06017aef",
        "6e06017bf0",
        "6e06017cf1",
        "6e06017df2",
        "6e06017ef3",
        "6e06017ff4",
        "6e060181f6",
        "6e060182f7",
        "6e060183f8",
        "6e0601a61b",
        "6e0601a71c",
        "6e0601a81d",
        "6e0601a91e",
        "6e0601aa1f",
        "6e0601ab20",
        "6e0601ac21",
        "6e0601ad22",
        "6e0601ae23",
        "6e06052ea7",
        "6e06057af3",
        "6e060581fa",
        "6e08010178",
        "6e09010078",
        "6e0a000179",
        "6e0b00017a",
        "6e0b002ca5",
        "6e0b003cb5",
        "6e0b01239d",
        "6e0b012ca6",
        "6e0b02239e",
        "6e0b02ff7a",
        "6e0b038400",
        "6e0bffff77",
        "6e0cff0079",
        "6e0cff118a",
        "6e0cff80f9",
        "6e0cffff78",
        "6e0d01ff7b",
        "6e0d1122ae",
        "6e0d2233d0",
        "6e0d8001fc",
        "6e13010082",
        "6e130145c7",
        "6e13020184",
        "6e130246c9",
        "6e130c22af",
        "6e1438ffb9",
        "6e1a000088",
        "6e1b05008e",
        "6e1b070090",
        "6e1b2d00b6",
        "6e1b3c00c5",
        "6e1c3c00c6",
        "6e1cce469e",
        "6e1d01008c",
        "6e1d02008d",
        "6e1d0c0097",
        "6e1dfe0089",
        "6e2100008f",
        "6e22000090",
        "6e23a06e9f",
        "6e8814000a",
        "6e8818000e",
        "6e881c0012",
        "6e88300026",
        "6e88300f35",
        "6e8830143a",
        "6e88302349",
        "6e88303a60",
        "6e88303b61",
        "6e8830466c",
        "6e88304b71",
        "6e8834002a",
        "6e88341e48",
        "6e8834224c",
        "6e88342a54",
        "6e88342d57",
        "6e8834416b",
        "6e8838002e",
        "6e88381947",
        "6e883c0032",
        "6e883c194b",
        "6e88a00096",
        "6e88a01fb5",
        "6e88a02bc1",
        "6e88a038ce",
        "6e88a039cf",
        "6e88a03bd1",
        "6e88c210c8",
        "6e88c220d8",
        "6e900001ff",
        "6e903480b2",
        "6e903581b4",
        "6e90a123c2",
        "6e9a000008",
        "6e9a100018",
        "6e9a300139",
        "6e9a30023a",
        "6e9a30033b",
        "6e9a30043c",
        "6e9aa000a8",
        "6e9ab000b8",
        "6e9ac000c8",
    }
)

# Classic Richmat apps: the five apps share one builder, so
# every app freezes the union of the five accepted reports' sent single-frame
# literals: avocadoecobase 1.0.4, coastersleep 1.0.10, fortywinks 1.0.1,
# milemont 1.0.4 and superior 1.0.9, with the slider vectors exported from the
# same evidence (tests/fixtures/richmat_classic/slider_vectors.json). A literal of two
# back-to-back frames is split into its frames.
_RICHMAT_CLASSIC: frozenset[str] = frozenset(
    {
        "01",
        "02",
        "21",
        "22",
        "23",
        "24",
        "25",
        "26",
        "27",
        "29",
        "2a",
        "2b",
        "2c",
        "2d",
        "2e",
        "2f",
        "30",
        "31",
        "32",
        "33",
        "34",
        "35",
        "36",
        "37",
        "38",
        "39",
        "3a",
        "3b",
        "3c",
        "3d",
        "3e",
        "3f",
        "40",
        "41",
        "42",
        "43",
        "44",
        "45",
        "46",
        "47",
        "48",
        "49",
        "4a",
        "4b",
        "4c",
        "4d",
        "4e",
        "4f",
        "50",
        "58",
        "59",
        "5a",
        "5b",
        "5c",
        "5d",
        "5e",
        "5f",
        "61",
        "62",
        "63",
        "64",
        "65",
        "66",
        "67",
        "68",
        "69",
        "6a",
        "6b",
        "6c",
        "6e",
        "6e01000170",
        "6e01000271",
        "6e01000473",
        "6e01002190",
        "6e01002291",
        "6e01002392",
        "6e01002493",
        "6e01002594",
        "6e01002695",
        "6e01002796",
        "6e01002998",
        "6e01002a99",
        "6e01002b9a",
        "6e01002c9b",
        "6e01002d9c",
        "6e01002e9d",
        "6e01002f9e",
        "6e0100309f",
        "6e010031a0",
        "6e010032a1",
        "6e010033a2",
        "6e010034a3",
        "6e010035a4",
        "6e010036a5",
        "6e010037a6",
        "6e010038a7",
        "6e010039a8",
        "6e01003aa9",
        "6e01003baa",
        "6e01003cab",
        "6e01003dac",
        "6e01003ead",
        "6e01003fae",
        "6e010040af",
        "6e010041b0",
        "6e010042b1",
        "6e010043b2",
        "6e010044b3",
        "6e010045b4",
        "6e010046b5",
        "6e010047b6",
        "6e010048b7",
        "6e010049b8",
        "6e01004ab9",
        "6e01004bba",
        "6e01004cbb",
        "6e01004dbc",
        "6e01004ebd",
        "6e01004fbe",
        "6e010050bf",
        "6e010058c7",
        "6e010059c8",
        "6e01005ac9",
        "6e01005bca",
        "6e01005ccb",
        "6e01005dcc",
        "6e01005ecd",
        "6e01005fce",
        "6e010061d0",
        "6e010062d1",
        "6e010063d2",
        "6e010064d3",
        "6e010065d4",
        "6e010066d5",
        "6e010067d6",
        "6e010068d7",
        "6e010069d8",
        "6e01006ad9",
        "6e01006bda",
        "6e01006cdb",
        "6e01006edd",
        "6e01006fde",
        "6e010070df",
        "6e010071e0",
        "6e010072e1",
        "6e010073e2",
        "6e010074e3",
        "6e010075e4",
        "6e010076e5",
        "6e010084f3",
        "6e010085f4",
        "6e010086f5",
        "6e01008bfa",
        "6e01008cfb",
        "6e01008dfc",
        "6e01008efd",
        "6e01008ffe",
        "6e010090ff",
        "6e01009100",
        "6e01009201",
        "6e01009302",
        "6e01009403",
        "6e01009504",
        "6e01009605",
        "6e01009706",
        "6e0100a110",
        "6e0100a211",
        "6e0100a312",
        "6e0100a413",
        "6e0100a514",
        "6e0100b221",
        "6e0100b322",
        "6e0100b726",
        "6e0100b827",
        "6e0100b928",
        "6e0100ba29",
        "6e0100bb2a",
        "6e0100bc2b",
        "6e0100bd2c",
        "6e0100be2d",
        "6e0100cb3a",
        "6e0100d03f",
        "6e0100d140",
        "6e0100d241",
        "6e0100d342",
        "6e0100d443",
        "6e0100d544",
        "6e0100d645",
        "6e0100d746",
        "6e0100d847",
        "6e0100d948",
        "6e0100f05f",
        "6e0100f160",
        "6e0100f261",
        "6e0100f362",
        "6e0100f463",
        "6e0100f564",
        "6e0100f665",
        "6e0100f766",
        "6e01012494",
        "6e01012595",
        "6e01012696",
        "6e01012797",
        "6e01012999",
        "6e01012a9a",
        "6e01012b9b",
        "6e01012c9c",
        "6e01012d9d",
        "6e01012e9e",
        "6e01012f9f",
        "6e010130a0",
        "6e010131a1",
        "6e010134a4",
        "6e01013cac",
        "6e010143b3",
        "6e010144b4",
        "6e010145b5",
        "6e010146b6",
        "6e010148b8",
        "6e010149b9",
        "6e01014aba",
        "6e01014cbc",
        "6e01014dbd",
        "6e01014ebe",
        "6e01014fbf",
        "6e010158c8",
        "6e010159c9",
        "6e01015dcd",
        "6e01015ece",
        "6e01015fcf",
        "6e010161d1",
        "6e010162d2",
        "6e010163d3",
        "6e010164d4",
        "6e010165d5",
        "6e010166d6",
        "6e010169d9",
        "6e01016fdf",
        "6e010175e5",
        "6e010184f4",
        "6e0101b222",
        "6e0101b323",
        "6e0101d242",
        "6e0101d343",
        "6e0101d444",
        "6e0101d545",
        "6e0101d646",
        "6e0101d747",
        "6e0101d848",
        "6e0101d949",
        "6e01022495",
        "6e01022596",
        "6e01022697",
        "6e01022798",
        "6e0102299a",
        "6e01022a9b",
        "6e01022b9c",
        "6e01022c9d",
        "6e01022d9e",
        "6e01022e9f",
        "6e01022fa0",
        "6e010230a1",
        "6e010231a2",
        "6e01023cad",
        "6e010243b4",
        "6e010244b5",
        "6e010245b6",
        "6e010246b7",
        "6e010248b9",
        "6e01024cbd",
        "6e01024dbe",
        "6e01024ebf",
        "6e01024fc0",
        "6e010258c9",
        "6e010259ca",
        "6e01025dce",
        "6e01025ecf",
        "6e01025fd0",
        "6e010261d2",
        "6e010263d4",
        "6e010264d5",
        "6e010265d6",
        "6e010266d7",
        "6e010269da",
        "6e0102b223",
        "6e0102b324",
        "6e02010071",
        "6e05000073",
        "6e05010074",
        "6e052c009f",
        "6e05a00013",
        "6e06000074",
        "6e060077eb",
        "6e060078ec",
        "6e060079ed",
        "6e06007aee",
        "6e06007bef",
        "6e06007cf0",
        "6e06007df1",
        "6e06007ef2",
        "6e06007ff3",
        "6e060080f4",
        "6e060081f5",
        "6e060082f6",
        "6e060083f7",
        "6e0600a61a",
        "6e0600a71b",
        "6e0600a81c",
        "6e0600a91d",
        "6e0600aa1e",
        "6e0600ab1f",
        "6e0600ac20",
        "6e0600ad21",
        "6e0600ae22",
        "6e060131a6",
        "6e06052ba4",
        "6e06052ea7",
        "6e060546bf",
        "6e060558d1",
        "6e060577f0",
        "6e060578f1",
        "6e060579f2",
        "6e06057af3",
        "6e06057bf4",
        "6e06057cf5",
        "6e06057df6",
        "6e06057ef7",
        "6e06057ff8",
        "6e060580f9",
        "6e060581fa",
        "6e060582fb",
        "6e060583fc",
        "6e0605a61f",
        "6e0605a720",
        "6e0605a821",
        "6e0605a922",
        "6e0605aa23",
        "6e0605ab24",
        "6e0605ac25",
        "6e0605ad26",
        "6e0605ae27",
        "6e07010177",
        "6e07010278",
        "6e08005ad0",
        "6e08005bd1",
        "6e080064da",
        "6e08010178",
        "6e0801037a",
        "6e08020078",
        "6e0805007b",
        "6e09010078",
        "6e0a000179",
        "6e0b00057e",
        "6e0b000f88",
        "6e0b012ca6",
        "6e0b038400",
        "6e0bffff77",
        "6e0cff0079",
        "6e0cff017a",
        "6e0cff128b",
        "6e0cff9811",
        "6e0cffff78",
        "6e0d00007b",
        "6e0d345605",
        "6e0dcb0046",
        "6e0dddff57",
        "6e0dff007a",
        "6e0dffff79",
        "6e0e00017d",
        "6e0e00037f",
        "6e1a000088",
        "6e1a000189",
        "6e1a00028a",
        "6e1a00038b",
        "6e1b00018a",
        "6e1b003cc5",
        "6e1d000c97",
        "6e880600fc",
        "6e8806504c",
        "6e88073431",
        "6e880a0000",
        "6e880a0505",
        "6e910000ff",
        "6e91000100",
        "6e94000002",
        "6e95000003",
        "6e96000408",
        "6e9600080c",
        "6e96001014",
        "6f",
        "70",
        "71",
        "72",
        "73",
        "74",
        "75",
        "76",
        "84",
        "85",
        "86",
        "8c",
        "8d",
        "8e",
        "8f",
        "90",
        "91",
        "92",
        "93",
        "94",
        "95",
        "96",
        "97",
        "a1",
        "a2",
        "a3",
        "a4",
        "a5",
        "b2",
        "b3",
        "b7",
        "b8",
        "b9",
        "ba",
        "bb",
        "bc",
        "bd",
        "be",
        "cb",
        "d0",
        "d1",
        "d2",
        "d3",
        "d4",
        "d5",
        "d6",
        "d7",
        "d8",
        "d9",
        "f0",
        "f1",
        "f2",
        "f3",
        "f4",
        "f5",
        "f6",
        "f7",
    }
)

# L&P Adjustable Base 2.2.1 legacy app: every Legacy and Framed packet
# the accepted catalog stored for its 122 layouts, frozen from
# the catalog (then ``lp_legacy_profiles.json``) before it kept only the app's tokens.
_LP_LEGACY: frozenset[str] = frozenset(
    {
        "21",
        "22",
        "23",
        "24",
        "25",
        "26",
        "27",
        "29",
        "2a",
        "2b",
        "2c",
        "2e",
        "2f",
        "30",
        "31",
        "32",
        "33",
        "34",
        "35",
        "36",
        "37",
        "38",
        "39",
        "3a",
        "3c",
        "3f",
        "40",
        "41",
        "42",
        "43",
        "44",
        "45",
        "46",
        "47",
        "48",
        "49",
        "4a",
        "4b",
        "4c",
        "4d",
        "4e",
        "4f",
        "50",
        "58",
        "59",
        "5a",
        "5b",
        "5c",
        "5d",
        "5e",
        "5f",
        "61",
        "62",
        "63",
        "67",
        "68",
        "6b",
        "6e",
        "6f",
        "70",
        "71",
        "72",
        "73",
        "74",
        "6e0100006f",
        "6e01002493",
        "6e01002594",
        "6e01002695",
        "6e01002796",
        "6e01002998",
        "6e01002a99",
        "6e01002e9d",
        "6e01002f9e",
        "6e010031a0",
        "6e010032a1",
        "6e010033a2",
        "6e010034a3",
        "6e010035a4",
        "6e010036a5",
        "6e010037a6",
        "6e010038a7",
        "6e010039a8",
        "6e01003aa9",
        "6e01003cab",
        "6e01003fae",
        "6e010040af",
        "6e010041b0",
        "6e010042b1",
        "6e010043b2",
        "6e010044b3",
        "6e010045b4",
        "6e010046b5",
        "6e010047b6",
        "6e010048b7",
        "6e01004cbb",
        "6e01004dbc",
        "6e01004ebd",
        "6e01004fbe",
        "6e010053c2",
        "6e010058c7",
        "6e010059c8",
        "6e01005bca",
        "6e01005ccb",
        "6e01005dcc",
        "6e01005ecd",
        "6e01005fce",
        "6e010061d0",
        "6e010062d1",
        "6e010063d2",
        "6e01006bda",
        "6e01006edd",
    }
)

FROZEN_FRAMES: dict[str, frozenset[str]] = {
    "bobpowerbase": frozenset(
        frame
        for row in json.loads((Path(__file__).parent / "fixtures/bobpowerbase/vectors.json").read_text())
        if row["scope"] == "BED" and not row["builder"].startswith("parse_") and row["builder"] != "repeat_code"
        for frame in (
            [row["expected_bytes"][offset:offset + 10] for offset in (0, 10)]
            if row["builder"] == "light_rgb" else [row["expected_bytes"]]
        )
    ) | {
        json.loads((Path(__file__).parent / "fixtures/bobpowerbase/commands_110.json").read_text())[
            "P2-music-query"
        ]["frame"]
    },
    # pre-v5 RichmatController, WiLinke framing, every remote code (smartbed-mqtt and app catalogs)
    "richmat_wilinke": frozenset(
        {
            "040904010000000012",
            "040904010002000014",
            "040a0201000000000011",
            "040a0201000001000012",
            "040a0201000002000013",
            "040a0201000003000014",
            "040a0201000004000015",
            "040a0201000005000016",
            "040a0201000006000017",
            "040a0201000007000018",
            "040a0201000008000019",
            "040a020100000900001a",
            "040a020100000a00001b",
            "040a020100000b00001c",
            "040a020100000c00001d",
            "040a020100000d00001e",
            "040a020100000e00001f",
            "040a020100000f000020",
            "040a0201000010000021",
            "040a0201000011000022",
            "040a0201000012000023",
            "040a0201000013000024",
            "040a0201000014000025",
            "040a0201000015000026",
            "040a0201000016000027",
            "040a0201000017000028",
            "040a0201000018000029",
            "040a020100001900002a",
            "040a020100001a00002b",
            "040a020100001b00002c",
            "040a020100001c00002d",
            "040a020100001d00002e",
            "040a020100001e00002f",
            "6e01002493",
            "6e01002594",
            "6e01002695",
            "6e01002796",
            "6e01002998",
            "6e01002a99",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010031a0",
            "6e01003cab",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010045b4",
            "6e010046b5",
            "6e010048b7",
            "6e01004cbb",
            "6e01004ebd",
            "6e010058c7",
            "6e010059c8",
            "6e01005dcc",
            "6e01005ecd",
            "6e01005fce",
            "6e010061d0",
            "6e010063d2",
            "6e010065d4",
            "6e010066d5",
            "6e010069d8",
            "6e01006edd",
            "6e0100b221",
            "6e0100b322",
            "6e0100bc2b",
            "6e0100bd2c",
            "6e0100f463",
            "6e0100f564",
            "6e0a000179",
            "6e0b000079",
            "6e0b003cb5",
            "6e0b0078f1",
            "6e0b00b42d",
            "6e0b00f069",
            "6e0b012ca6",
        }
    ),
    # pre-v5 RichmatController, Nordic UART single-byte framing
    "richmat_nordic": frozenset(
        {
            "24",
            "25",
            "26",
            "27",
            "29",
            "2a",
            "2b",
            "2c",
            "2d",
            "2e",
            "2f",
            "30",
            "31",
            "3c",
            "3f",
            "40",
            "41",
            "42",
            "45",
            "46",
            "48",
            "4c",
            "4e",
            "58",
            "59",
            "5d",
            "5e",
            "65",
            "6e",
            "b2",
            "b3",
            "bc",
            "bd",
            "f4",
            "f5",
        }
    ),
    # pre-v5 RichmatController, 55 header
    "richmat_prefix55": frozenset(
        {
            "550100247a",
            "550100257b",
            "550100267c",
            "550100277d",
            "550100297f",
            "5501002a80",
            "5501002b81",
            "5501002c82",
            "5501002d83",
            "5501002e84",
            "5501002f85",
            "5501003086",
            "5501003187",
            "5501003c92",
            "5501003f95",
            "5501004096",
            "5501004197",
            "5501004298",
            "550100459b",
            "550100469c",
            "550100489e",
            "5501004ca2",
            "5501004ea4",
            "55010058ae",
            "55010059af",
            "5501005db3",
            "5501005eb4",
            "55010065bb",
            "5501006ec4",
            "550100b208",
            "550100b309",
            "550100bc12",
            "550100bd13",
            "550100f44a",
            "550100f54b",
        }
    ),
    # pre-v5 RichmatController, AA header
    "richmat_prefixaa": frozenset(
        {
            "aa010024cf",
            "aa010025d0",
            "aa010026d1",
            "aa010027d2",
            "aa010029d4",
            "aa01002ad5",
            "aa01002bd6",
            "aa01002cd7",
            "aa01002dd8",
            "aa01002ed9",
            "aa01002fda",
            "aa010030db",
            "aa010031dc",
            "aa01003ce7",
            "aa01003fea",
            "aa010040eb",
            "aa010041ec",
            "aa010042ed",
            "aa010045f0",
            "aa010046f1",
            "aa010048f3",
            "aa01004cf7",
            "aa01004ef9",
            "aa01005803",
            "aa01005904",
            "aa01005d08",
            "aa01005e09",
            "aa01006510",
            "aa01006e19",
            "aa0100b25d",
            "aa0100b35e",
            "aa0100bc67",
            "aa0100bd68",
            "aa0100f49f",
            "aa0100f5a0",
        }
    ),
    # pre-v5 BedTechController (BedTech 2.8.3 has no accepted report)
    "bedtech": frozenset(
        {
            "6e01002493",
            "6e01002594",
            "6e01002695",
            "6e01002796",
            "6e01002998",
            "6e01002a99",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002e9d",
            "6e01002f9e",
            "6e010031a0",
            "6e01003cab",
            "6e010045b4",
            "6e010046b5",
            "6e010048b7",
            "6e01004cbb",
            "6e01004ebd",
            "6e010058c7",
            "6e01005dcc",
            "6e01005ecd",
            "6e010065d4",
            "6e010075e4",
        }
    ),
    # pre-v5 LeggettWilinkeController, plus the L&P Adjustable Base 2.3.25 MLRM
    # screen's long-press saves and Reset (command_matrix.json MLRM nodes 3, 2 and 5:
    # 66, 69, 62)
    "leggett_wilinke": frozenset(
        {
            "6e010062d1",
            "6e01002493",
            "6e01002594",
            "6e01002695",
            "6e01002796",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002e9d",
            "6e01002f9e",
            "6e010031a0",
            "6e010032a1",
            "6e010033a2",
            "6e010034a3",
            "6e010035a4",
            "6e010038a7",
            "6e010039a8",
            "6e01003cab",
            "6e010045b4",
            "6e010046b5",
            "6e010047b6",
            "6e01004cbb",
            "6e01004dbc",
            "6e01004ebd",
            "6e01004fbe",
            "6e010058c7",
            "6e010059c8",
            "6e01005fce",
            "6e010061d0",
            "6e010063d2",
            "6e010066d5",
            "6e010069d8",
            "6e01006edd",
        }
    ),
    # HJBed 2.1.2: wire fields of the accepted ledger, frames pinned in tests/test_hjbed.py,
    # and the builder examples in the guide (light 600 s, RGB 11/22/33, clock sync 2026-11-03 12:00 +01:00)
    "hjbed": frozenset(
        {
            "6e01002493",
            "6e01002594",
            "6e01002695",
            "6e01002796",
            "6e01002998",
            "6e01002a99",
            "6e01002b9a",
            "6e01002c9b",
            "6e01002d9c",
            "6e01002e9d",
            "6e01002f9e",
            "6e0100309f",
            "6e010031a0",
            "6e010034a3",
            "6e01003cab",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010045b4",
            "6e010046b5",
            "6e010048b7",
            "6e01004cbb",
            "6e01004ebd",
            "6e010050bf",
            "6e010058c7",
            "6e010059c8",
            "6e01005bca",
            "6e01005ccb",
            "6e01005ecd",
            "6e01005fce",
            "6e010061d0",
            "6e010063d2",
            "6e010064d3",
            "6e010065d4",
            "6e010066d5",
            "6e010069d8",
            "6e01006edd",
            "6e01006fde",
            "6e010075e4",
            "6e010086f5",
            "6e010089f8",
            "6e0100b221",
            "6e0100b322",
            "6e0100bc2b",
            "6e0100bd2c",
            "6e0100c433",
            "6e0100d241",
            "6e0100d342",
            "6e0100d443",
            "6e0100d544",
            "6e0100d645",
            "6e0100d746",
            "6e0100d847",
            "6e0100e554",
            "6e01012494",
            "6e01012595",
            "6e01012696",
            "6e01012797",
            "6e01012999",
            "6e01012a9a",
            "6e01012b9b",
            "6e01012c9c",
            "6e01012d9d",
            "6e01012e9e",
            "6e01012f9f",
            "6e010130a0",
            "6e010131a1",
            "6e010134a4",
            "6e01013cac",
            "6e01013faf",
            "6e010140b0",
            "6e010141b1",
            "6e010142b2",
            "6e010145b5",
            "6e010146b6",
            "6e010148b8",
            "6e01014cbc",
            "6e01014ebe",
            "6e010150c0",
            "6e010158c8",
            "6e010159c9",
            "6e01015bcb",
            "6e01015ccc",
            "6e01015ece",
            "6e01015fcf",
            "6e010161d1",
            "6e010163d3",
            "6e010164d4",
            "6e010165d5",
            "6e010166d6",
            "6e010169d9",
            "6e01016ede",
            "6e01016fdf",
            "6e010175e5",
            "6e010186f6",
            "6e010189f9",
            "6e0101b222",
            "6e0101b323",
            "6e0101bc2c",
            "6e0101bd2d",
            "6e0101c434",
            "6e0101d242",
            "6e0101d343",
            "6e0101d444",
            "6e0101d545",
            "6e0101d646",
            "6e0101d747",
            "6e0101d848",
            "6e0101e555",
            "6e02010071",
            "6e05000073",
            "6e05a00013",
            "6e06000074",
            "6e060545be",
            "6e07010177",
            "6e07010278",
            "6e08010178",
            "6e2008050100009c",
            "6e2008050201019f",
            "6e20080b020000a3",
            "6e09010078",
            "6e20090b02010000a5",
            "6e20090b02010002a7",
            "6e0a000179",
            "6e0b0258d3",
            "6e0b038400",
            "6e0bffff77",
            "6e200c0802016ae9beb00167",
            "6e0cff0b84",
            "6e0cffff78",
            "6e0d1621b2",
            "6e200d0501010100071e45818e",
            "6e200d050101010009004501f2",
            "6e200d080301380b030c0000f9",
            "6e0d8000fb",
            "6e0e00037f",
            "6e15010185",
            "6e16010186",
            "6e1a000189",
            "6e20070b0202a4",
            "6e200903010200019e",
            "6e200d0501020100071e2efff6",
            "6e2100008f",
            "6e23008415",
            "6e23018416",
            "6e23a06e9f",
            "6e90c101c0",
        }
    ),
    # Eshine 1.0.1: the artifact vectors pinned in tests/test_eshine.py, framed and
    # bare (N1), including setup's ExitLimit.
    "eshine": frozenset(
        {
            "00",
            "24",
            "25",
            "26",
            "27",
            "31",
            "3c",
            "3f",
            "40",
            "41",
            "42",
            "45",
            "46",
            "48",
            "4c",
            "4e",
            "5e",
            "5f",
            "61",
            "63",
            "66",
            "69",
            "6e",
            "6e01002493",
            "6e01002594",
            "6e01002695",
            "6e01002796",
            "6e010031a0",
            "6e01003cab",
            "6e01003fae",
            "6e010040af",
            "6e010041b0",
            "6e010042b1",
            "6e010045b4",
            "6e010046b5",
            "6e010048b7",
            "6e01004cbb",
            "6e01004ebd",
            "6e01005ecd",
            "6e01005fce",
            "6e010061d0",
            "6e010063d2",
            "6e010066d5",
            "6e010069d8",
            "6e01006edd",
            "6e02010071",
        }
    ),
    "richmat_mh_revive": _RICHMAT_MH,
    "richmat_mh_best_mattress": _RICHMAT_MH,
    "richmat_mh_blvd_home": _RICHMAT_MH,
    "richmat_mh_harmony": _RICHMAT_MH,
    "richmat_mh_idealbed": _RICHMAT_MH,
    # Thomas Cole Sleep 1.0.1. Legacy mode-0 formula expansions from its stock
    # buttons plus literals from the stock version and accessory senders.
    "richmat_mh_thomas": frozenset({
        # Remote tab bindings addendum Q1: LED, factory reset and synchronization.
        "6e010050bf", "6e010062d1", "6e0100bc2b",
        # Follow-up addendum Q1 legacy memory, Q3 extra axes, and Q6 massage.
        "6e01002190", "6e01002291", "6e01002392", "6e010032a1", "6e010033a2",
        "6e010036a5", "6e010037a6", "6e010038a7", "6e010039a8", "6e01003aa9",
        "6e01003dac", "6e01003ead", "6e010043b2", "6e010044b3", "6e010047b6",
        "6e01004dbc", "6e01004fbe", "6e010056c5", "6e010057c6", "6e01005bca",
        "6e01005ccb", "6e01005dcc", "6e010067d6", "6e010068d7", "6e01006cdb",
        "6e010070df", "6e010073e2", "6e010074e3", "6e01009100", "6e01009201",
        "6e01009c0b", "6e01009d0c", "6e01009e0d", "6e01009f0e", "6e0100a110",
        "6e0100a211", "6e0100af1e", "6e0100b221", "6e0100b322", "6e0100f05f",
        "6e0100f160", "6e0100f463", "6e0100f564",
        "6e9a000008", "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
        "5e1a000179", "5e1b00017a", "6e2100008f", "6e22000090", "6e9ac000c8",
        "6e15010185", "6e9a100018", "6e9a300139", "6e9a30023a", "6e9a30033b",
        "6e9a30043c", "6e9aa000a8", "6e9ab000b8", "6e01006edd", "6e01002493",
        "6e01002594", "6e01002695", "6e01002796", "6e01002998", "6e01002a99",
        "6e010031a0", "6e01002e9d", "6e01002b9a", "6e01002f9e", "6e01002c9b",
        "6e010041b0", "6e010042b1", "6e01003fae", "6e010040af", "6e010071e0",
        "6e010072e1", "6e010045b4", "6e010066d5",
        "6e0100309f", "6e01002d9c", "6e010058c7", "6e010064d3", "6e010059c8",
        "6e010065d4", "6e010034a3", "6e010048b7", "6e01005fce", "6e010063d2",
        "6e010061d0", "6e01004cbb", "6e01004ebd", "6e01005ecd", "6e01003cab", "6e010084f3",
        "6e0100d443", "6e0100d544", "6e0100d645", "6e0100d847", "6e010075e4",
        # Legacy massage page music cards: previous, next, pause/start.
        "6e0100d241", "6e0100d342", "6e0100d746",
        "6e010046b5", "6e010069d8", "6e130046c7", "6e13000081",
        "6e0bffff77", "6e0b038400", "6e0cff128b6e0d345605",
        "6e055e00d1", "6e06012ea3", "6e05000073", "6e06000074",
        "6e1307159d", "6e141eff9f",
        "6e2008010300009a", "6e2008010500009c", "6e20080b020000a3", "6e20080201000099",
        "6e200a010301010019b7", "6e20090201010205a2",
    }),
    **{f"richmat_mh_{app}": frames for app, frames in _RUF_RICHMAT.items()},
    "richmat_classic_avocadoecobase": _RICHMAT_CLASSIC,
    "richmat_classic_coastersleep": _RICHMAT_CLASSIC,
    "richmat_classic_fortywinks": _RICHMAT_CLASSIC,
    "richmat_classic_milemont": _RICHMAT_CLASSIC,
    "richmat_classic_superior": _RICHMAT_CLASSIC,
    "richmat_classic_jerome2": JEROME_FROZEN_FRAMES,
    "galaxy": _galaxy(),
    **RISE_FROZEN_FRAMES,
    "richmat_classic_dynasty": frozenset(
        row[6] for row in json.loads(gzip.decompress(
            (Path(__file__).parent / "fixtures/dynasty/wire.json.gz").read_bytes()
        ))
    ) | frozenset({"6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
                   "6e05000073", "6e06000074", "6e0b000079", "6e0b012ca6", "6e", "6e01006edd"}),
    "goodvibe": _goodvibe(),
    **_richmat_remote_apps(),
    "mlily": _mlily(),
    "leggett_lp_legacy": _LP_LEGACY,
}


FROZEN_FRAMES.update(BEDTECH_APP_FRAMES)


# Richmat app: all preserved generic, extended and receive literal fixtures.
def _richmat_app() -> frozenset[str]:
    rows = json.loads(
        gzip.decompress(
            (Path(__file__).parent / "fixtures/richmat_app/wire.json.gz").read_bytes()
        )
    )
    frames = set()
    for row in rows:
        inputs = row["inputs"]
        if (
            row["protocol"] == "P3"
            or any(key in inputs for key in ("layer", "scope", "current_command"))
            or inputs.get("kind") == "groove"
        ):
            continue
        data = bytes.fromhex(row["expected_bytes"])
        if inputs.get("kind") == "light_rgb_octets":
            frames.update(data[index : index + 5].hex() for index in (0, 5))
        else:
            frames.add(data.hex())
    return frozenset(frames)


FROZEN_FRAMES["richmat_app"] = _richmat_app() | frozenset(
    {
        # Accepted fresh-enum startup constants, distinct from static descriptors.
        "6e02010071",
        "6e08010178",
        "6e0a000179",
        "6e1a000088",
        "5e1a000179",
        "6e01000170",
        "6e2100008f",
        "6e22000090",
        "6e9ac000c8",
        "6e9a000008",
        "6e9a100018",
        "6e9a300139",
        "6e9a30023a",
        "6e9a30033b",
        "6e9a30043c",
        "6e9aa000a8",
        "6e9ab000b8",
    }
)


def _resource_app_frames() -> dict[str, frozenset[str]]:
    root = Path(__file__).parent / "fixtures/richmat_resource_apps"
    rows = json.loads(gzip.decompress((root / "wire.json.gz").read_bytes()))
    frames: dict[str, set[str]] = {}
    for app, _source, _wire, _operand, literal in rows:
        frames.setdefault(app, set()).add(literal.lower())
    for app, values in frames.items():
        vectors = json.loads(gzip.decompress((root / f"{app}_vectors.json.gz").read_bytes()))
        for row in vectors:
            kind = row.get("builder", row["inputs"].get("kind"))
            if kind in ("rx", "parser") or row["id"].startswith("parser-"):
                continue  # Receive defect vectors belong to the parser harness.
            literal = row["expected_bytes"].lower().replace("|", "").replace(";", "")
            if len(literal) == 2:
                values.add(literal)
            # Direct RGB/alarm examples carry successive independent frames.
            if len(literal) >= 10 and len(literal) % 10 == 0 and literal.startswith("6e"):
                values.update(literal[i:i + 10] for i in range(0, len(literal), 10))
        # Each accepted D1RM builder preserves slider values 1 and 4 literally;
        # only 0/2/3/5 are replaced with named massage timer operands.
        values.update({"6e", "6e01000170", "6e01000473"})
        frames[app] = values
    return {"richmat_classic_" + app: frozenset(values) for app, values in frames.items()}


FROZEN_FRAMES.update(_resource_app_frames())

# Majestic Home 1.0.4 literals, frozen before the production codec was selected.
_MAJESTICHOME = json.loads(
    (Path(__file__).parent / "fixtures/majestichome/protocol.json").read_text()
)
FROZEN_FRAMES["majestichome"] = frozenset(
    row["expected_bytes"] for row in _MAJESTICHOME if row["protocol"] in ("P1", "P2", "P_EXT")
)


def _okimiki() -> frozenset[str]:
    """Okimiki 1.0.1: the original 42 plus focused 29 literals, unchanged."""
    root = Path(__file__).parent / "fixtures" / "okimiki"
    frames = set()
    for file in ("vectors.json", "focused_vectors.json"):
        for row in json.loads((root / file).read_text()):
            data = bytes.fromhex(row["expected_bytes"])
            if row["kind"] in ("light_color", "one_shot"):
                frames.update(data[i:i + 5].hex() for i in range(0, len(data), 5))
            else:
                frames.add(data.hex())
    return frozenset(frames)


# Okimiki 1.0.1's P1 command table: Nordic saves. The 42+29 fixtures are unchanged.
FROZEN_FRAMES["okimiki"] = _okimiki() | frozenset({"2b", "2c", "65", "66"})
# LP Control 2.9.0 (com.leggett.android.universal) on its Richmat receiver: every
# legacy key the accepted report lists, as the app frames it (key plus sum8).
FROZEN_FRAMES["lp_control"] = frozenset(
    {
        "6e01000574", "6e01002190", "6e01002291", "6e01002392", "6e01002493", "6e01002594",
        "6e01002695", "6e01002796", "6e01002998", "6e01002a99", "6e01002b9a", "6e01002c9b",
        "6e01002d9c", "6e01002e9d", "6e01002f9e", "6e0100309f", "6e010031a0", "6e010032a1",
        "6e010033a2", "6e010034a3", "6e010035a4", "6e010036a5", "6e010037a6", "6e010038a7",
        "6e010039a8", "6e01003aa9", "6e01003cab", "6e01003fae", "6e010040af", "6e010041b0",
        "6e010042b1", "6e010045b4", "6e010046b5", "6e010047b6", "6e01004cbb", "6e01004dbc",
        "6e01004ebd", "6e01004fbe", "6e01005fce", "6e010061d0", "6e010062d1", "6e010063d2",
        "6e010071e0", "6e010072e1", "6e010073e2", "6e010074e3", "6e0100d03f", "6e0100d140",
        "6e0100d847", "6e0100dd4c", "6e0100de4d", "6e0100df4e", "6e012e009d", "6e014500b4",
        "6e014600b5",
        # The enhanced receiver's head massage level 3.
        "6e200902010101039f",
    }
)


def _nisco_supreme_frames() -> dict[str, frozenset[str]]:
    result = {}
    directory = Path(__file__).parent / "fixtures/richmat_nisco_supreme"
    for app in ("nisco", "mlily_supreme"):
        values = set()
        for row in json.loads((directory / f"{app}_vectors.json").read_text()):
            if row["builder"].startswith("parse_") or row["builder"] == "queue_long_at_threshold":
                continue
            for literal in row["expected_bytes"].split(" | "):
                if not literal.startswith(("6e", "5e")):
                    continue  # FA uses the shared sleep builder in the outbound proof.
                if len(literal) == 20 and row["builder"] in ("color", "led_rgb"):
                    values.update((literal[:10], literal[10:]))
                else:
                    values.add(literal)
        result[f"richmat_mh_{app}"] = frozenset(values)
    return result


FROZEN_FRAMES.update(_nisco_supreme_frames())


def _sleepfunction_frames() -> frozenset[str]:
    import gzip
    import json
    from pathlib import Path

    rows = json.loads(gzip.decompress((Path(__file__).parent / "fixtures/sleepfunction/frames.json.gz").read_bytes()))
    frames=set()
    for row in rows:
        value=row["expected_bytes"].lower()
        if len(value)<=10:
            frames.add(value)
        if len(value)>10 and len(value)%10==0:
            frames.update(value[i:i+10] for i in range(0,len(value),10))
    frames.update({"6e01016ede", "6e01026edf", "6e", "6e05000073", "6e06000074", "6e01006edd", "6e01008bfa"})
    return frozenset(frames)


FROZEN_FRAMES["richmat_classic_sleepfunction"] = _sleepfunction_frames()


# Bed Tech has its own literals, separate from both modern and older sibling apps.
FROZEN_FRAMES["richmat_mh_bedtech_classic"] = BEDTECH_CLASSIC_FRAMES
FROZEN_FRAMES["richmat_mh_doctor_sleep"] = DOCTOR_SLEEP_FRAMES
FROZEN_FRAMES.update({f"richmat_mh_{app}": frames for app, frames in RMBED_FRAMES.items()})
FROZEN_FRAMES["richmat_mh_fafacasa"] = FAFACASA_FRAMES


# L&P Adjustable Base 2.3.25, ordinary and direct literal writes.
FROZEN_FRAMES["richmat_classic_lp2"] = frozenset(json.loads(gzip.decompress(
    (Path(__file__).parent / "fixtures/lp2/outbound.json.gz").read_bytes()
)))

def _bedsmart_frames() -> frozenset[str]:
    # Release/end is shared by all layouts, outside the widget vector catalog.
    frames = {"6e", "6e01006edd", "6e01016ede", "6e01026edf"}
    rows = json.loads((Path(__file__).parent / "fixtures/bedsmart/wire.json").read_text())
    for row in rows:
        for literal in row["expected"].split():
            # RGB writes contain two independently checksummed five-byte frames.
            size = 10 if row["kind"] == "rgb" else len(literal)
            frames.update(literal[i : i + size] for i in range(0, len(literal), size))
    return frozenset(frames)


FROZEN_FRAMES["richmat_classic_bedsmart"] = _bedsmart_frames()


def _baseremote_frames() -> frozenset[str]:
    rows = json.loads(gzip.decompress((Path(__file__).parent / "fixtures/baseremote/commands.json.gz").read_bytes()))
    return frozenset(row[5].lower() for row in rows if row[5]) | frozenset({
        "6e", "6e01006edd", "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
        "6e0cff9811", "6e0dcb0046", "6e05a00013", "6e06052ea7", "6e05000073", "6e06000074",
    })


FROZEN_FRAMES["richmat_classic_baseremote"] = _baseremote_frames()

# Maxprime 1.0.7 session frames, with the full layout rows in fixtures/maxprime.
FROZEN_FRAMES["richmat_classic_maxprime"] = frozenset({
    "6e", "6e01006edd", "6e01016ede", "6e01026edf",
    "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
})

# Dreamlab 5.1.8 session frames; control and accessory vectors have their own harness.
FROZEN_FRAMES["richmat_classic_dreamlab2"] = frozenset({
    "6e", "6e01006edd", "6e01016ede", "6e01026edf",
    "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
})


def _homezone_frames() -> frozenset[str]:
    """Home Zone1.0.3 literals from its frozen accepted fixture, not an encoder.

    Parameterized control/setting formulas have their own exhaustive catalog
    harness. The explicit literals below expand only this app's P2-C179 and
    P2-C192/193 release/popup/slider formulas; no desk or factory route is added.
    """
    rows = json.loads(gzip.decompress(
        (Path(__file__).parent / "fixtures/homezone/accepted.json.gz").read_bytes()
    ))
    frames = {
        "6e01016ede",  # P2-C179: release, mode1.
        "6e01005ecd", "6e01005fce", "6e010063d2", "6e010061d0",  # P2-C192.
        "6e01008bfa", "6e01000170", "6e01000473",  # P2-C193: second off, raw stops1/4.
    }
    for row in rows["vectors"]:
        if row["inputs"]["kind"] == "rmcs":
            continue  # Excluded motor/radio administration.
        value = row["expected_bytes"].lower()
        if len(value) == 2:
            frames.add(value)
        else:
            # RGB is one write containing two frames; alarm is two writes.
            frames.update(value[i:i + 10] for i in range(0, len(value), 10))
    for protocol in ("P1", "P2"):
        for row in rows["commands"][protocol]:
            if row.get("scope", "").startswith("EXCLUDED") or row["id"].endswith("-TEST"):
                continue
            value = row["bytes"].lower()
            if len(value) in (2, 10) and all(c in "0123456789abcdef" for c in value):
                frames.add(value)
    return frozenset(frames)


FROZEN_FRAMES["richmat_classic_homezone"] = _homezone_frames()


# Innova Control's fixed BED helpers: accepted V04/V06-V11, release modes,
# zero-duration countdown and the catalog's massage slider/popup operands.
# Its catalog, RGB, grouping and parameterized writers are also checked in
# test_innova_control against this app's independent accepted fixture.
FROZEN_FRAMES["richmat_classic_innova2"] = frozenset({
    "6e", "6e01006edd", "6e01016ede", "6e01026edf",
    "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
    "6e05000073", "6e06000074",
    "6e01000170", "6e01000473", "6e01005ecd", "6e01005fce",
    "6e010061d0", "6e010063d2", "6e01008bfa",
})


# The bed frames in each download-page app's accepted report, desks left out. Every page's
# keys are in fixtures/richmat_page_apps, which test_richmat_page_apps presses.
_PAGE_APP_SESSION = (
    "6e 6e01006edd 6e02010071 6e08010178 6e0a000179 6e1a000088 6e05000073 6e06000074 "
    "6e01005ecd 6e01005fce 6e010061d0 6e010063d2"
)
for _app, _frames in {
    "ilift": (
        "6e01002493 6e01002b9a 6e01002e9d 6e010031a0 6e01003fae 6e010041b0 6e010071e0 "
        "6e0100f665 6e0100ff6e 6e05010074 6e055a00cd 6e05a00013 6e060058cc 6e0600a81c "
        "6e060579f2 6e0b000079 6e0b00017a 6e0b002da6 6e0b003cb5 6e0b00ff78 6e0cffff78 "
        "6e0d448847 6e0dffff79 6e1b000a93 6e1c00149e 6e1d00038e"
    ),
    "zaozuo": (
        "6e01002493 6e01002b9a 6e01002e9d 6e010031a0 6e059f0012 6e05a00013 6e060558d1 "
        "6e060579f2 6e0b000079 6e0b002da6 6e0cffff78 6e0d8000fb 6e1b000a93 6e1c00058f "
        "6e1d00028d"
    ),
    "fule": (
        "6e01002493 6e01002b9a 6e01002e9d 6e010041b0 6e052b009e 6e06027cf2 6e0b002da6 "
        "6e0cffff78 6e0d444403 6e0dffff79 6e1b001ea7 6e1c000a94 6e1d00028d"
    ),
    "brentwood": (
        "6e01002493 6e01002b9a 6e010031a0 6e05fe0071 6e060179ee 6e0b012ca6 6e0cff9811 "
        "6e0dcb0046 6e1b00018a 6e1c003cc6 6e1d00028d"
    ),
    "platinum": (
        "6e01002493 6e01002594 6e01002695 6e01002796 6e01002998 6e01002a99 6e01002b9a "
        "6e01002c9b 6e01002e9d 6e010031a0 6e01003cab 6e01003fae 6e010041b0 6e010045b4 "
        "6e010066d5 6e010071e0 6e0100b322 6e0100f160 6e055a00cd 6e05a00013 6e060045b9 "
        "6e060579f2 6e0b002da6 6e0b00c841 6e0cff017a 6e0dddff57 6e1b00058e 6e1c000791 "
        "6e1d00028d"
    ),
    "dezzen": (
        "6e01002493 6e01002594 6e01002695 6e01002796 6e010031a0 6e010045b4 6e010066d5 "
        "6e01008bfa 6e010131a1 6e010231a2 6e055a00cd 6e05a00013 6e06005dd1 6e060545be "
        "6e0b012ca6 6e0cff0079 6e0dff007a 6e1b00018a 6e1c00018b 6e1d00028d"
    ),
    "mika": (
        "6e01002493 6e01002594 6e01002695 6e01002796 6e01002998 6e01002a99 6e01002b9a "
        "6e010031a0 6e01003fae 6e010040af 6e010041b0 6e010042b1 6e010045b4 6e010066d5 "
        "6e010071e0 6e010084f3 6e01016ede 6e01022495 6e055a00cd 6e05a00013 6e060045b9 "
        "6e060577f0 6e0b012ca6 6e0cffff78 6e0d444403 6e1b00018a 6e1c00018b 6e1d00028d"
    ),
    "ohkawa": (
        "6e01002493 6e01002594 6e01002695 6e01002796 6e01002998 6e01002a99 6e01002b9a "
        "6e01002e9d 6e010031a0 6e01003cab 6e01003fae 6e010040af 6e010041b0 6e010042b1 "
        "6e010045b4 6e010066d5 6e01008bfa 6e0100d443 6e01012494 6e01016ede 6e01022495 "
        "6e055a00cd 6e05a00013 6e060045b9 6e060558d1 6e0b012ca6 6e0bffff77 6e0cffff78 "
        "6e0d8000fb 6e1b000a93 6e1c00149e 6e1d00038e"
    ),
}.items():
    FROZEN_FRAMES[f"richmat_classic_{_app}"] = frozenset((_PAGE_APP_SESSION + " " + _frames).split())
# The reports' command tables: D9RM's off mark, and the end code of the second and third tab.
for _app in ("fule", "brentwood", "platinum", "dezzen", "mika", "ohkawa"):
    FROZEN_FRAMES[f"richmat_classic_{_app}"] |= {"6e01008bfa"}
for _app in ("dezzen", "mika", "ohkawa"):
    FROZEN_FRAMES[f"richmat_classic_{_app}"] |= {"6e01016ede", "6e01026edf"}


# Genesis Control 4.2's accepted report: its P1 vectors, and the end code alone. Two of its
# constants have no valid sum: the end of the lumbar memory key, which test_richmat_genesis
# presses, and Y4RM's save for reading, which goes out with its sum here.
FROZEN_FRAMES["richmat_classic_genesis"] = frozenset({
    "6e", "6e01000170", "6e01000271", "6e01000372", "6e01000473", "6e01000574",
    "6e01000675", "6e01002190", "6e01002291", "6e01002392", "6e01002493", "6e01002594",
    "6e01002695", "6e01002796", "6e01002998", "6e01002a99", "6e01002b9a", "6e01002c9b",
    "6e01002d9c", "6e01002e9d", "6e01002f9e", "6e0100309f", "6e010031a0", "6e010032a1",
    "6e010033a2", "6e010034a3", "6e010035a4", "6e010036a5", "6e010037a6", "6e010038a7",
    "6e010039a8", "6e01003aa9", "6e01003baa", "6e01003cab", "6e01003dac", "6e01003ead",
    "6e01003fae", "6e010040af", "6e010041b0", "6e010042b1", "6e010043b2", "6e010044b3",
    "6e010045b4", "6e010046b5", "6e010047b6", "6e010048b7", "6e010049b8", "6e01004ab9",
    "6e01004bba", "6e01004cbb", "6e01004dbc", "6e01004ebd", "6e01004fbe", "6e010050bf",
    "6e010058c7", "6e010059c8", "6e01005ac9", "6e01005bca", "6e01005ccb", "6e01005dcc",
    "6e01005ecd", "6e01005fce", "6e010061d0", "6e010062d1", "6e010063d2", "6e010064d3",
    "6e010065d4", "6e010066d5", "6e010067d6", "6e010068d7", "6e010069d8", "6e01006ad9",
    "6e01006bda", "6e01006cdb", "6e01006ddc", "6e01006edd", "6e01006fde", "6e010070df",
    "6e010071e0", "6e010072e1", "6e010073e2", "6e010074e3", "6e010075e4", "6e01008bfa",
    "6e010090ff", "6e0100a110", "6e0100a211", "6e0100a312", "6e0100a413", "6e0100a514",
    "6e0100b221", "6e0100b322", "6e0100f05f", "6e0100f160", "6e0100f261", "6e01012494",
    "6e01012a9a", "6e01016ede", "6e01026edf", "6e05000073", "6e06000074", "6e08010178",
    "6e0a000179", "6e0bffff77", "6e0cff8b046e0d00ff7a", "6e0cffff786e0da50020", "6e1a000088", "6e2100008f",
    "6e22010192", "6e22ff0190",
})


FROZEN_FRAMES["richmat_classic_tss_remote"] = _tss_remote_frames()
FROZEN_FRAMES["richmat_classic_axisdrive"] = _axisdrive_frames()


def _posh_lavish_frames() -> frozenset[str]:
    evidence = json.loads((Path(__file__).parent / "fixtures/posh_lavish_vectors.json").read_text())
    frames = {
        bytes.fromhex(literal).hex()
        for commands in evidence["catalog"].values()
        for _label, literal in commands
    }
    for vector in evidence["tests"]:
        kind = vector["inputs"]["kind"]
        if kind in ("frame", "basic"):
            frames.add(bytes.fromhex(vector["expected_bytes"]).hex())
    frames.update(("6e05000073", "6e06000074"))
    return frozenset(frames)


FROZEN_FRAMES["richmat_mh_posh_lavish"] = _posh_lavish_frames()
