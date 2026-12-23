"""Ativitá family layouts, menus, startup and routine expansion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from .. import const
from ..codec import ativita as wire
from ..execution import ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class AtivitaProfile:
    name: str
    package: str
    version: str
    named_points: bool = False
    manual_light: bool = True
    apply_current: bool = False
    independent_routine_mode: bool = False
    execution: ExecutionCapabilities = ExecutionCapabilities(hold="latched")
    write_delay_ms: int = 300
    config_delay_ms: int = 500
    write_timeout: float = 5
    name_limit: int = 13

    def new_status(self) -> wire.Status:
        return wire.Status(
            values={
                "N": 0,
                "B": 1,
                "D": 1,
                "C": 15,
                "V": 1,
                "I": 1,
                "H": 8,
                "T": 8,
                "J": 15,
                "F": 1,
                "L": 2,
                # Read-only sensors have no editor defaults to report.
                "O": 1 if self.manual_light else None,
                "P": 15 if self.manual_light else None,
                "@U": 1,
                "U": 15,
            },
            selected=set(range(4)),
            alarm_time="1500",
        )


PROFILES: Final = {
    const.BED_TYPE_ATIVITA: AtivitaProfile(
        "Ativitá", "br.com.ativita", "2.0 (22)", apply_current=True
    ),
    const.BED_TYPE_SONO_QUALITY: AtivitaProfile(
        "Sono Quality",
        "br.com.ativita.sonoquality",
        "2.2 (20)",
        named_points=True,
        apply_current=True,
    ),
    const.BED_TYPE_KENKO_LIGHT: AtivitaProfile(
        "Kenko Light", "br.com.ativita.kenkolight", "2.2 (22)"
    ),
    const.BED_TYPE_NIPPON_BRASIL: AtivitaProfile(
        "NipponBrasil", "br.com.ativita.nipponbrasil", "2.2 (20)", named_points=True
    ),
    const.BED_TYPE_PROBEL_CONTROLE: AtivitaProfile(
        "Probel Controle", "br.com.ativitaprobel", "1.0 (3)"
    ),
    const.BED_TYPE_KENKO_PATTO_RELAX: AtivitaProfile(
        "Kenko Patto Relax", "br.com.ativita.kenkopatto", "2.2 (22)", manual_light=False
    ),
    const.BED_TYPE_FISIOSONNO: AtivitaProfile(
        "Fisiosonno", "br.com.ativita.fisiosonno", "2.0 (22)", independent_routine_mode=True
    ),
    const.BED_TYPE_BELL_ARTE: AtivitaProfile(
        "Bell’Arte", "br.com.ativitabarte", "2.0 (6)", independent_routine_mode=True
    ),
    const.BED_TYPE_TAKEDA_COLCHOES: AtivitaProfile(
        "Takeda Colchões", "br.com.ativita.takeda", "1.1 (8)", independent_routine_mode=True
    ),
    const.BED_TYPE_RELAXMAG_INFINITY: AtivitaProfile(
        "RelaxMag Infinity", "br.com.ativita.relaxmag", "2.0 (22)", independent_routine_mode=True
    ),
}
AXES: Final = {"head": ("CC", "CB"), "legs": ("PC", "PB")}
BANKS: Final = {"M": "", "ME": "left_"}
MODES: Final = {"": 20, "X": 50, "Y": 65000}
LEVELS: Final = {"D": 10, "I": 4, "H": 10, "T": 10}
SIDES: Final = ("Both", "Right", "Left")
ZONES: Final = ("neck", "lumbar", "thighs", "calves")
COLORS: Final = (
    "Orange",
    "Yellow",
    "Green",
    "Turquoise",
    "Blue",
    "Violet",
    "Pink",
    "Red",
    "White",
    "F1",
    "F2",
    "F3",
    "F4",
)
MINUTES: Final = tuple(range(5, 46, 5))
TIMERS: Final = {
    "C": MINUTES,
    "P": MINUTES,
    "J": (*range(5, 96, 5), 99),
    "U": tuple(range(5, 91, 5)),
}
QUANTICA: Final = {"H": tuple(range(1, 13)), "M": MINUTES}
ROUTINE_FIELDS: Final = {"B": "NBDC", "L": "L", "O": "OP", "U": "U", "V": "IHJ"}


@dataclass(frozen=True, slots=True)
class Routine:
    """Settings supplied by a card, overlaid on live values in app order."""

    massage: tuple[int, int, int, int] | None = None
    quantum: int | None = None
    color: tuple[int, int] | None = None
    heat: int | None = None
    audio: tuple[int, int, int] | None = None

    def fields(self) -> dict[str, tuple[int, ...] | None]:
        return {
            "B": self.massage,
            "L": (self.quantum,) if self.quantum is not None else None,
            "O": self.color,
            "U": (self.heat,) if self.heat is not None else None,
            "V": self.audio,
        }


ROUTINES: Final = {
    "dormir_bem": Routine((1, 1, 1, 15), 8, (2, 15)),
    "despertar": Routine((0, 10, 1, 5), None, (5, 5)),
    "meditacao": Routine((1, 1, 1, 20), 1),
    "anti_stress": Routine((1, 1, 5, 20), 1, (3, 20)),
}
STOP_ROUTINE: Final = tuple(wire.setting("W" + key, 0) for key in "BLUO")


def routine_frames(
    card: Routine, hidden: set[str], *, independent_mode: bool = False
) -> tuple[bytes, ...]:
    fields = card.fields()
    frames = [
        wire.setting("W" + key, values is not None)
        for key, values in fields.items()
        if not (key in "LOU" and key in hidden or key == "V" and values is None)
    ]
    for key, values in fields.items():
        if values is not None:
            for field, value in zip(ROUTINE_FIELDS[key], values, strict=True):
                # Some apps also keep the program field when BN hides massage.
                separate = field in "LOU" or (field == "B" and independent_mode)
                if (field + "Field" if separate else field) not in hidden:
                    frames.append(wire.setting(field, value))
    return tuple(frames)


ROUTINE_NAMES: Final = {
    "dormir_bem": "Dormir bem",
    "despertar": "Despertar",
    "meditacao": "Meditação",
    "anti_stress": "Anti-stress",
    "current": "Apply current routine settings",
    "free": "Stop routine",
}
