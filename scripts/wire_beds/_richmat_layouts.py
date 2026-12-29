"""Controls on the sampled handsets, independently of the HA profile tables.

Each row is scoped to its app and transport. The same number can mean a
different button or even a different gesture on another panel. In particular,
Aeroflex Bed and Sven & Son call Nordic P1, Smart Base calls it P2.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_beds import Route

# MotorAndMassageAllOff in the maker's library. Most remotes do not show it as a key.
ALL_OFF = 0x47


@dataclass(frozen=True)
class Link:
    name: str
    service: str
    tx: str
    rx: str


_NORDIC = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG = "-0000-1000-8000-00805f9b34fb"
_W5 = "-3c17-d293-8e48-14fe2e4da212"
_LINKS = (
    Link("n1", "6e400001" + _NORDIC, "6e400002" + _NORDIC, "6e400003" + _NORDIC),
    Link(
        "w1",
        "0000fee9" + _SIG,
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    Link(
        "w2",
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    Link("w3", "0000ffe0" + _SIG, "0000ffe2" + _SIG, "0000ffe1" + _SIG),
    Link("w4", "0000fff0" + _SIG, "0000fff2" + _SIG, "0000fff1" + _SIG),
    Link("w5", "0000e0ff" + _W5, "00000002" + _W5, "00000003" + _W5),
)


def endpoint(route: Route) -> Link | None:
    """Match a single physical service, including the reversed W2 suffixes."""
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    candidates = []
    for link in _LINKS:
        chars = services.get(link.service, ())
        if link.tx not in chars or not {"write", "write-without-response"}.intersection(
            props.get(link.tx, ())
        ):
            continue
        if route.bed_type == "sven":
            # Sven 1.0.4 chooses by properties. This RX is a synthetic example.
            if link.name != "w1":
                continue
            link = Link(link.name, link.service, link.tx, "0000fff1" + _SIG)
        if route.bed_type != "aeroflex" and (
            link.rx not in chars or "notify" not in props.get(link.rx, ())
        ):
            continue
        candidates.append(link)
    return candidates[0] if len(candidates) == 1 else None


@dataclass(frozen=True)
class Remote:
    held: bytes
    taps: bytes = b""
    timers: bytes = b""
    modes: int = 1
    wake: tuple[str, int] | None = None


def _keys(
    held: str,
    taps: str = "",
    timers: str = "",
    *,
    modes: int = 1,
    wake: tuple[str, int] | None = None,
) -> Remote:
    return Remote(bytes.fromhex(held), bytes.fromhex(taps), bytes.fromhex(timers), modes, wake)


# 1.0.7 corrected-a02 REMOTE-CATALOG. U3RM's extra motors use their
# selector-specific held commands. Its 58 key is Tilt.
_AEROFLEX_BED = {
    "6BRM": _keys("24 25 26 27 29 2a"),
    "A3RM": _keys("35 36 37 38 39 41", "2b 2c 31 32 33 34 42 44 46 48 4a 4b 4c 5f 61 63"),
    "OTRM": _keys(
        "24 25 26 27", "2b 2e 31 39 3c 45 46 47 4c 4d 4e 4f 5f 62 63 66 69", wake=("zero_g", 0x45)
    ),
    "U3RM": _keys(
        "24 25 26 27 3f 40 41 42 71 72",
        "2b 2e 31 3c 45 46 48 4c 4e 58 59 5f 61 63 64 65 66 69 6a 6b",
    ),
    "W3RM": _keys("24 25 26 27 3f 40", "2b 2c 2e 2f 31 3c 45 48 4c 4e 58 59 5f 61 63 64 65 66 75"),
}
# These repeated rows were checked separately against BedTech 2.2.11's
# control matrix, Easy Rest 1.1.1's catalog, Smart Base 1.3.1's Dec 5
# layout controls and Sven & Son 2.0.1's corrected catalog and follow-ups.
_A8 = _keys("24 25 26 27", "31 3c 45 66")
_OLD_6B = _keys("34 36 37 38 39 41")
_E3 = _keys("24 25 26 27 29 2a 2e 2f 30 5b 5c b2", "2b 2c 2d 3c b3 bc bd")
_D9 = _keys("24 25 26 27", "2b 2c 2e 2f 31 3c 45 46 4c 4e 5e 66 69", "8b 5f 61 63")
_GV_NORDIC = _keys("31 32 35 37 38 42 43 44 45 46 47")
_SMART_BASE = {
    "A8RM": _A8,
    "6BRM": _OLD_6B,
    "D9RM": _D9,
    "E3RM": _E3,
    "GVRM": _GV_NORDIC,
    "J7RM": _keys(
        "24 25 26 27", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 59 5e 5f 61 63 64 65 66 69", modes=2
    ),
    "Y6RM": _keys(
        "24 25 26 27 3f 40",
        "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 66 69",
        "5f 61 63",
        wake=("zero_g", 0x45),
    ),
}
_EASY_REST = {
    "A8RM": _A8,
    "A9RM": _keys(
        "24 25 26 27 3f 40",
        "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5f 64 66 69",
        wake=("anti_snore", 0x46),
    ),
    "BCRM": _keys("24 25 26 27", "31 45", wake=("zero_g", 0x45)),
    "D1RM": _keys("24 25 26 27", "2b 2c 2e 2f 31 3c 45 46 4c 4e 5e 66 69", "5e 5f 61 63"),
    "D9RM": _D9,
}
_SVENSON = {
    "A8RM": _A8,
    "6BRM": _OLD_6B,
    "E3RM": _E3,
    "BNRM": _keys("24 25 26 27 29 2a", "2b 2d 2e 2f 30 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69"),
    "BTRM": _keys("24 25 26 27", "2b 2e 31", modes=3),
    "D7RM": _keys(
        "24 25 26 27 29", "2b 2e 31 39 3c 45 46 47 4c 4d 4e 4f 62 66 69", wake=("memory_1", 0x2E)
    ),
}

# Jerome's 1.0.4 fresh models and catalogs reachable from saved 1.0.3 rows.
_JEROME = {
    "HARN": _keys("24 25 26 27 29 2a", "00 2b 2e 31 45 46 58 64 66 69", wake=("tv", 0x58)),
    "HERN": _keys("24 25 26 27 29 2a", "00 2b 2e 31 45 46 58 64 66 69", modes=2, wake=("tv", 0x58)),
    "JERN": _keys(
        "24 25 26 27 29 2a",
        "00 2b 2c 2e 2f 31 45 46 48 4c 4e 50 58 59 5e 5f 61 63 64 65 66 69 75",
        modes=2,
        wake=("tv", 0x58),
    ),
    "HDRN": _keys(
        "24 25 26 27 29 2a",
        "00 2b 2c 2e 2f 31 45 46 48 4c 4e 50 58 59 5e 5f 61 63 64 65 66 69 75",
        wake=("tv", 0x58),
    ),
    "restored_l300sh": _keys(
        "24 25 26 27 29 2a",
        "00 2b 2c 2d 2e 2f 30 31 45 46 48 4c 4e 58 59 5e 5f 61 63 64 65 66 69",
        modes=2,
    ),
    "restored_s175": _keys("24 25 26 27 29 2a", "00 2b 2c 2d 2e 2f 30 31 45 46 58 59 64 65 66 69"),
    "restored_s175sh": _keys(
        "24 25 26 27 29 2a", "00 2b 2c 2d 2e 2f 30 31 45 46 58 59 64 65 66 69", modes=2,
    ),
    "restored_s375": _keys(
        "24 25 26 27 3f 40", "00 2b 2c 2d 2e 2f 30 31 45 46 47 48 4c 4e 58 59 5f 61 63 64 65 66 69",
    ),
}
# Purely Sleep 2.0.1 normal branch.
_PURELY = {
    "F0RM": _keys(
        "24 25 26 27 3f 40",
        "2b 2e 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69 75",
        wake=("zero_g", 0x45),
    ),
    "JLRN": _keys("24 25 26 27 29 2a", "2b 2e 31 45 46 58 59 64 65 66 69"),
    "JNRN": _keys(
        "24 25 26 27 3f 40 41 42",
        "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 59 5e 5f 61 63 64 65 66 69",
        modes=2,
    ),
    "VERM": _keys("24 25 26 27 3f 40 41 42", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 61 64 66 69"),
    "VJRM": _keys("24 25 26 27", "2b 2e 31"),
}

# Sven 1.0.4 is a separate app from com.richmat.svenson.
_SVEN_AXES = {
    "classic": "24 25 26 27",
    "unknown": "24 25 26 27",
    "harmony": "24 25 26 27 41 42",
    "platinum": "24 25 26 27 3f 40 41 42",
    "bliss": "24 25 26 27 3f 40 41 42",
}

# The legacy generic and Casper compatibility routes come from the Richmat
# guide and literal vectors. Neither identifies an RMControl product.
_GENERIC = {
    "auto": _keys("24 25 26 27 3f 40 41 42", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 59 5d bc bd"),
    "qrrm": _keys("24 25 26 27 3f 40 41 42", "2b 2e 31 3c 45 46 48 4c 4e 58 59 5d bc bd"),
}


def handset(route: Route, link: Link) -> tuple[str, Remote] | None:
    """Return only a sampled product on a documented transport."""
    data = route.entry_data
    product = str(data.get("product_type", "")).upper().removeprefix("200IV2_")
    nordic = link.name == "n1"
    remote = None
    match route.bed_type:
        case "richmat":
            product = data.get("richmat_remote", "auto")
            if product == "qrrm" and route.variant != "wilinke":
                return None
            if (nordic and route.variant == "nordic") or (
                link.name == "w1" and route.variant in {"wilinke", "prefix55", "prefixaa"}
            ):
                remote = _GENERIC.get(product)
        case "aeroflex" if nordic and product == "SINGLE":
            remote = _keys("34 36 37 38 39 41")
        case "aeroflex_bed" if data.get("aeroflex_transport") == link.name:
            if product == "6BRM" and nordic:
                remote = _OLD_6B
            elif nordic and product in {"A3RM", "OTRM"}:
                remote = _AEROFLEX_BED[product]
            elif link.name in {"w1", "w2"} and product != "A3RM":
                remote = _AEROFLEX_BED.get(product)
        case "aminach_control":
            remote = _keys("24 25", "31 3c")
        case "avocado_2":
            product = route.variant or ""
            remote = {
                "UTRM": _keys("24 25 26 27 29 2a", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 5f 61 63 66 69"),
                "URRM": _keys("24 25 26 27 3f 40 41 42", "2b 2e 31 3c 46 48 4c 4e 5e 5f 61 63 69"),
                "P4RN": _keys(
                    "24 25 26 27 3f 40", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 59 5e 5f 61 63 64 65 66 69 86",
                    wake=("tv", 0x58),
                ),
            }.get(product)
        case "avocado_plus":
            product = "P4RN"
            remote = _keys(
                "24 25 26 27 3f 40 4c 4e",
                "00 2b 2c 2e 2f 31 3c 45 46 48 58 59 5e 5f 61 63 64 65 66 69 86",
                wake=("tv", 0x58),
            )
        case "atlas_lift":
            remote = _keys("24 25 26 27", "2b 2e 31 45 46 4c 66 69")
        case "topcare":
            remote = _keys("24 25 26 27 29 2a 43 44 5b 5c")
        case "bedtech_bed_control" if product == "A8RM":
            remote = _A8
        case "richmat_easy_rest":
            remote = _EASY_REST.get(product)
        case "smart_base" if nordic or product not in {"6BRM", "GVRM"}:
            remote = _SMART_BASE.get(product)
        case "richmat_classic_apps" if route.variant == "svenson":
            if product == "GVRM":
                remote = _GV_NORDIC if nordic else _keys("31 32 35 37 38")
            elif nordic or product != "6BRM":
                remote = _SVENSON.get(product)
        case "sven" if route.variant in _SVEN_AXES:
            product = route.variant or ""
            taps = "2b 2c 2e 2f 31 45 46 48 4c 4e 58"
            remote = _keys(_SVEN_AXES[product], taps if product == "unknown" else taps + " 3c")
        case "purely_sleep":
            product = route.variant or ""
            remote = _PURELY.get(product)
        case "jerome_adjustable_base":
            product = route.variant or ""
            remote = _JEROME.get(product)
    return (product, remote) if remote is not None else None
