"""Dreams by Hollywood tables from its shipped profile."""

from custom_components.adjustable_bed.profiles.hollywood_dreams import HollywoodDreamsProfile
from scripts.codec_docs._common import _block, _table

GUIDE = "docs/beds/motomotion.md"
# Characters 8 and 9 of the name. A 0 in the second place is any character
# without a row of its own, and Z0 is any other name.
# fmt: off
SELECTORS = (
    "00", "11", "12", "13", "10", "15", "21", "22", "23", "20", "25", "31", "32", "33", "34", "30",
    "35", "41", "42", "43", "44", "40", "45", "50", "55", "60", "65", "70", "75", "80", "85", "90",
    "95", "96", "97", "98", "A0", "B0", "C0", "D0", "E0", "Z0",
)
# fmt: on
_AXES = {"combined": "head and foot together"}
_FLAGS = (
    ("rgb", "Light color and brightness"),
    ("timer", "Light timer"),
    ("alarm", "Alarm"),
    ("music", "Music page and wrapped frames"),
    ("sync", "Wired or wireless synchronization"),
)


def name_flags() -> str:
    """Each optional page and the name characters that show it, read from the profile."""

    def shown(flag: str, index: int, value: str) -> bool:
        name = list("HHC0000015B000")
        name[index] = value
        return bool(getattr(HollywoodDreamsProfile("".join(name)), flag))

    rows = []
    for flag, label in _FLAGS:
        for index in (10, 11, 13):
            values = [value for value in "BDEHMX0" if shown(flag, index, value)]
            if values:
                condition = " or ".join(f"`{value}`" for value in values)
                if len(values) > 1:
                    (hidden,) = set("BDEHMX0") - set(values)
                    condition = f"Not `{hidden}`"
                rows.append((label, str(index), condition))
    return _block(_table(("Controls", "Name character (from 0)", "Value"), rows))


def panels() -> str:
    def parts(profile: HollywoodDreamsProfile) -> str:
        third = "third motor" if profile.panel == "PanelZero" else "tilt"
        return ", ".join(
            third if axis == "tilt" else _AXES.get(axis, axis) for axis, _, _ in profile.axes
        )

    return _block(
        _table(
            (
                "Name characters 8 and 9",
                "Panel",
                "Motors",
                "Presets",
                "Memories",
                "Massage",
                "Light button",
            ),
            (
                (
                    f"`{selector[0]}` and any other"
                    if selector.endswith("0") and selector != "Z0"
                    else "Any other"
                    if selector == "Z0"
                    else f"`{selector}`",
                    profile.panel.removeprefix("Panel"),
                    parts(profile),
                    ", ".join(key.replace("_", " ") for key, _ in profile.presets) or "None",
                    str(profile.memory_slots),
                    ", ".join(
                        c.key.removeprefix("massage_").replace("_", " ")
                        for c in profile.controls
                        if c.key.startswith("massage_")
                    )
                    or "None",
                    "Yes" if profile.light else "No",
                )
                for selector in SELECTORS
                for profile in (HollywoodDreamsProfile(f"HHC00000{selector}D000"),)
            ),
        )
    )


BLOCKS = [
    (GUIDE, "hollywood-dreams-name", name_flags),
    (GUIDE, "hollywood-dreams-panels", panels),
]
