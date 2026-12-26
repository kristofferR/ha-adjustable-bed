"""The explicit remote layouts in Softide 3.3.5 (com.sfd.smartbedpro)."""

from dataclasses import dataclass
from typing import Final

from ..codec.sleep_assistant import aa_key
from ..execution import STREAM_HOLD
from . import softide

REFRESH_MS: Final = 300
EXECUTION: Final = STREAM_HOLD
RELEASE_OFFSETS_MS: Final = (200, 800)
RELEASE: Final = aa_key(0)


def _rows(**rows: tuple[int, int]) -> dict[str, bytes]:
    """Name each held row's up and down keys after the motor it drives."""
    return {
        f"{motor}_{direction}": aa_key(key)
        for motor, keys in rows.items()
        for direction, key in zip(("up", "down"), keys, strict=True)
    }


MOVEMENT: Final = _rows(back=(1, 2), legs=(4, 8))
# The app's Head and Foot rows are back and legs. S700's middle rows are the
# upper-head icon and waist. Double Star labels its middle rows only A and B.
# On the Y layouts A and B are separate head sections, Head sends both (5 = 1 | 4)
# and Foot has its own keys.
LAYOUT_MOVEMENT: Final = {
    "R639": {**MOVEMENT, **_rows(lumbar=(64, 128))},
    "S700": {**MOVEMENT, **_rows(head=(16, 32), lumbar=(64, 128))},
    "Double Star": {**MOVEMENT, **_rows(section_a=(64, 128), section_b=(16, 32))},
    **dict.fromkeys(
        ("S300Y", "S500Y"),
        _rows(back=(5, 10), legs=(16, 32), section_a=(1, 2), section_b=(4, 8)),
    ),
}
MOTOR_TRANSLATION_KEYS: Final = {
    "section_a": "softide_section_a",
    "section_b": "softide_section_b",
}
PRESETS: Final = {"Flat": aa_key(134217728), "Zero gravity": aa_key(4096)}
DEFAULT_MODEL: Final = "44"
FALLBACK_LAYOUT: Final = "SFD2 Point Zero"
UNLISTED_MODEL: Final = "unlisted"
CONF_YOGA: Final = "softide_335_yoga"
YOGA_MODELS: Final = frozenset(
    map(
        str,
        (
            *range(38, 50),
            53,
            54,
            *range(59, 68),
            70,
            71,
            74,
            76,
            77,
            78,
            200,
            201,
            *range(204, 209),
            *range(400, 406),
            408,
            *range(410, 414),
        ),
    )
)
YOGA_COMPOSITE_MODELS: Final = frozenset(map(str, (60, 62, 71, 78, 201, 205, 402, 404, 413)))
MODEL_LAYOUTS: Final = {
    "Binny": (63, 206, 410),
    "Dormitory": (72,),
    "Double Star": (43,),
    "IQ3": (48,),
    "Olympics": (79,),
    "Peak": (54,),
    "R314": (45, 47),
    "R4160": (39,),
    "R500": (46,),
    "R639": (40,),
    "S100": (58, 68, 69, 80, 202, 203, 209, 406, 407, 409),
    "S300": (59, 61, 70, 74, 76, 77, 204, 400, 401, 405, 408),
    "S300Y": (60, 62, 71, 78, 205, 402, 413),
    "S500": (200, 403),
    "S500Y": (201, 404),
    "S700": (64, 65, 66, 67, 207, 208, 411, 412),
    "SFD": (38,),
    "SFD1": (44,),
    "SFD2": (41,),
    "S Teener": (210, 414),
}
_LAYOUT_BY_MODEL: Final = {
    str(model): layout for layout, models in MODEL_LAYOUTS.items() for model in models
}
MODEL_CHOICES: Final = {
    **{
        model: f"{_LAYOUT_BY_MODEL.get(model, FALLBACK_LAYOUT)} ({model})"
        for model in sorted(_LAYOUT_BY_MODEL.keys() | YOGA_MODELS, key=int)
    },
    UNLISTED_MODEL: f"{FALLBACK_LAYOUT} (unlisted model)",
}


def layout_for_model(model: str) -> str:
    return _LAYOUT_BY_MODEL.get(model, FALLBACK_LAYOUT)


def movement_for_layout(layout: str) -> dict[str, bytes]:
    return LAYOUT_MOVEMENT.get(layout, MOVEMENT)


ANTI_SNORE: Final = aa_key(0x8000)
MOVIE: Final = aa_key(0x4000)
READING: Final = aa_key(0x2000)
MEMORY: Final = {
    "SFD": (READING, MOVIE),
    "R4160": (aa_key(0x40000000),),
    "R500": (aa_key(0x40000000),),
}
ANTI_SNORE_LAYOUTS: Final = frozenset({"R314", "R639"})
READING_EXCEPTIONS: Final = frozenset({"R639", "SFD", "SFD1", "S Teener"})
MOVIE_EXCEPTIONS: Final = frozenset({"SFD", "SFD1"})

LIGHT_LABELS: Final = {
    **dict.fromkeys(
        ("Double Star", "R314", "R639", "S500", "S500Y", "S700", "SFD2", FALLBACK_LAYOUT),
        "Night light",
    ),
    "Binny": "Ambient light",
    "S Teener": "Backrest light",
}
LIGHT_TOGGLE: Final = aa_key(0x20000)
MASSAGE_GROUPS: Final = {
    "S100": 1,
    **dict.fromkeys(("Binny", "S300", "S300Y", "S500", "S500Y", "S700"), 2),
    **dict.fromkeys(("IQ3", "Peak", "R4160", "R500"), 3),
    **dict.fromkeys(("R314", "R639"), 4),
    FALLBACK_LAYOUT: 5,
    **dict.fromkeys(("Dormitory", "Double Star", "SFD2"), 6),
    "S Teener": 7,
}
MASSAGE_TIMER_LAYOUTS: Final = frozenset(
    {"Binny", "S100", "S300", "S300Y", "S500", "S500Y", "S700", "S Teener"}
)
MASSAGE_BOTH: Final = aa_key(0x100)
MASSAGE_FOOT: Final = aa_key(0x400)
MASSAGE_HEAD: Final = aa_key(0x800)
MASSAGE_STOP: Final = aa_key(0x02000000)
MASSAGE_TIMER: Final = aa_key(0x200)
# The remotes show these two among the positions, outside the massage section. On the
# maker's other beds both keys recall a memory.
SOOTHING_MODE: Final = aa_key(0x40000)
SOOTHING_LAYOUTS: Final = frozenset({"IQ3", "R314", "R639", FALLBACK_LAYOUT})
MASSAGE_MODES: Final = {
    "mode_1": aa_key(0x100000),
    "mode_2": aa_key(0x200000),
    "mode_3": aa_key(0x80000),
}
MUSIC_MODE: Final = aa_key(0x10000)
MUSIC_MODE_LAYOUTS: Final = frozenset(
    {"Double Star", "IQ3", "Peak", "R314", "R4160", "R500", "SFD2"}
)

FREQUENCY_PROGRAMS: Final = {
    "Decompression massage": bytes.fromhex("AA0B001000100A040404040000EE0A0000DDE555"),
    "Sleep aid massage": bytes.fromhex("AA0B001000100A020202020000EE090000E6E555"),
    "Waist massage": bytes.fromhex("AA0B001000100A030303030000EE0E0000DDE555"),
}
FREQUENCY_RESTORE: Final = bytes.fromhex("AA0B001000100A000000000000EE040000F3E555")
FREQUENCY_RESTORE_MODELS: Final = frozenset(
    map(
        str,
        (
            59,
            60,
            61,
            62,
            63,
            64,
            65,
            66,
            67,
            70,
            71,
            74,
            76,
            77,
            78,
            200,
            201,
            204,
            205,
            206,
            207,
            208,
            400,
            401,
            402,
            403,
            404,
            408,
            410,
            411,
            412,
            413,
        ),
    )
)
MUSIC_PROGRAMS: Final = {
    "Entertainment": bytes.fromhex("AA0B001000100A040404040000EE070100DFE555"),
    "Leisure": bytes.fromhex("AA0B001000100A020202020000EE070100E7E555"),
    "Sleep aid": bytes.fromhex("AA0B001000100A010101010000EE070100EBE555"),
}
MUSIC_STOP: Final = bytes.fromhex("AA0B001000100A000000000000EE000000F7E555")
MUSIC_MODELS: Final = frozenset(map(str, (63, 66, 67, 206, 208, 405, 410, 412)))
WAIST_CARE_MODELS: Final = frozenset(map(str, (64, 65, 66, 67, 207, 208, 411, 412)))
HEATING_MODELS: Final = frozenset({"64", "67"})
PREPARE_PROGRAM: Final = bytes.fromhex("AA07000C00040501680100000090E955")
WAIST_CARE_MOVE: Final = aa_key(64)
YOGA_MOVE: Final = aa_key(9)
YOGA_COMPOSITE_MOVE: Final = aa_key(37)
HEAT_QUERIES: Final = (
    bytes.fromhex("AA0700170008100100000000CE000000000000000000000020DA55"),
    bytes.fromhex("AA0700170008100100000000CE01000000000000000000001FDA55"),
)


@dataclass(frozen=True, slots=True)
class Route:
    label: str
    service: str
    write: str
    notify: str


ROUTES: Final = {
    "sfd1_p1": Route(
        "Standard Bluetooth name",
        "d973f2e0-b19e-11e2-9e96-0800200c9a66",
        "d973f2e2-b19e-11e2-9e96-0800200c9a66",
        "d973f2e1-b19e-11e2-9e96-0800200c9a66",
    ),
    "sfd1_p2": Route(
        "Bluetooth name containing 14S or 20S",
        softide.SERVICE,
        softide.WRITE,
        softide.NOTIFY,
    ),
}
CHOICES: Final = {key: route.label for key, route in ROUTES.items()}


def route_for_name(name: object) -> str | None:
    """Select the app's GATT roles from its exact selected receiver name."""
    if not isinstance(name, str) or not name.strip():
        return None
    return "sfd1_p2" if "14S" in name or "20S" in name else "sfd1_p1"
