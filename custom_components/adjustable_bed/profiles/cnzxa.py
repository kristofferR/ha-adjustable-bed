"""众信安智能设备 1.1.6. A page choice is independent of the shared GATT service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec.cnzxa import Path
from ..execution import ExecutionCapabilities

PREFIX: Final = "ZXA"
ZONES: Final = (
    "Europe/London",
    "Europe/Paris",
    "Europe/Athens",
    "Europe/Moscow",
    "Asia/Dubai",
    "Asia/Karachi",
    "Asia/Dhaka",
    "Asia/Bangkok",
    "Asia/Shanghai",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Pacific/Noumea",
    "Pacific/Auckland",
    "Etc/GMT+12",
    "Pacific/Pago_Pago",
    "Pacific/Honolulu",
    "America/Anchorage",
    "America/Los_Angeles",
    "America/Denver",
    "America/Chicago",
    "America/New_York",
    "America/Halifax",
    "America/Sao_Paulo",
    "Etc/GMT+2",
    "Atlantic/Azores",
)
# Outgoing selection and actual status keys (running, completed, ended).
SCENES: Final = {
    "sleep": (9, 0x11, 0x12, 0xB2),
    "reading": (6, 0x0B, 0x0C, 0xAC),
    "movie": (3, 0x05, 0x06, 0xA6),
    "zero_gravity": (5, 0x09, 0x0A, 0xAA),
    "flat": (2, 0x03, 0x04, 0xA4),
    "yoga": (7, 0x0D, 0x0E, 0xAE),
    "assist_rise": (8, 0x0F, 0x10, 0xB0),
    "waist_traction": (11, 0x17, 0x18, 0xB8),
}
LIMITS: Final = {"back": 60, "legs": 40, "lumbar": 30}
SETTINGS: Final = {
    "zone": ZONES,
    "partition": ("single", "double"),
    "heat": ("off", "low", "medium", "high", "smart"),
    "frequency": ("continuous", "slow", "medium", "fast"),
    "area": ("back", "legs", "both"),
    "timer": ("off", "1", "10", "30"),
    "sore_interval": ("30", "60", "120"),
    "waist": ("upper", "lower"),
    "mattress_timer": ("off", "1", "5", "30"),
}
LEGACY: Final = ("classic", "zxah", "hotel")
MODERN: Final = ("zxaa", "zxab", "zxab2", "zxan", "zxan2")
MANUAL: Final = ("waist_up", "waist_down", "legs_up", "legs_down")


@dataclass(frozen=True, slots=True)
class Profile:
    key: str
    label: str
    path: Path
    side: int | None = None

    @property
    def frame(self) -> bool:
        return self.path == Path.FRAME

    @property
    def mattress(self) -> bool:
        return self.frame and self.key != "zxap2"

    @property
    def reports(self) -> bool:
        return self.frame or self.path == Path.MONITOR or self.key == "zxan2"

    @property
    def manual(self) -> tuple[str, ...]:
        if self.side and self.key.startswith("zxai"):
            return MANUAL[:2]
        return MANUAL if self.key in (*LEGACY, "zxag", "zxab2", "zxan", "zxan2") else ()

    @property
    def double_stop(self) -> bool:
        return self.key in ("zxab2", "zxan", "zxan2")

    @property
    def execution(self) -> ExecutionCapabilities:
        if self.manual and self.key not in LEGACY:
            return ExecutionCapabilities(hold="stream", hold_controls=frozenset(self.manual))
        return ExecutionCapabilities()

    @property
    def choices(self) -> dict[str, tuple[str, ...]]:
        choices: dict[str, tuple[str, ...]] = {}
        if self.reports:
            choices["zone"] = ZONES
            choices["partition"] = SETTINGS["partition"]
        if self.frame:
            choices.update(area=SETTINGS["area"], frequency=SETTINGS["frequency"])
            if self.mattress:
                for side in ("left", "right"):
                    choices[f"{side}_timer"] = SETTINGS["mattress_timer"]
        elif self.path == Path.DUAL:
            if self.key.startswith("zxae"):
                choices.update(
                    waist=SETTINGS["waist"],
                    timer=SETTINGS["timer"],
                    automatic=("off", "fit", "traction"),
                )
        elif self.path in (Path.AIR, Path.HEATED):
            choices["timer"] = SETTINGS["timer"]
            choices["activity"] = (
                ("off", "30", "unlimited")
                if self.key in ("classic", "zxah")
                else ("off", "unlimited", "60")
            )
            choices["automatic"] = (
                ("off", "fit", "quick", "traction", "massage", "sore")
                if self.key in ("classic", "zxah")
                else ("off", "fit")
                if self.key == "zxag"
                else ("off", "fit", "quick")
            )
            if self.path == Path.HEATED:
                choices["heat"] = SETTINGS["heat"]
            if self.key == "classic":
                choices["sore_interval"] = SETTINGS["sore_interval"]
        return choices


PROFILES: Final = {
    p.key: p
    for p in (
        Profile("zxaa", "ZXAA · standard", Path.AIR),
        Profile("zxab", "ZXAB · standard", Path.AIR),
        Profile("classic", "ZXAA · classic with massage", Path.AIR),
        Profile("zxah", "ZXAH · standard fit and massage", Path.AIR),
        Profile("hotel", "Hotel · massage and hotel settings", Path.AIR),
        Profile("zxag", "ZXAG · held air adjustment", Path.AIR),
        Profile("zxab2", "ZXAB2 · traction and held air adjustment", Path.AIR),
        Profile("zxan", "ZXAN · heating", Path.HEATED),
        Profile("zxan2", "ZXAN2 · heating and sleep reports", Path.HEATED),
        Profile("zxam", "ZXAM · sleep monitoring", Path.MONITOR),
        Profile("zxao", "ZXAO · dual sleep monitoring", Path.MONITOR),
        Profile("zxae_right", "ZXAE · right", Path.DUAL, 1),
        Profile("zxae_left", "ZXAE · left", Path.DUAL, 2),
        Profile("zxai", "ZXAI · monitoring and reset only", Path.DUAL),
        Profile("zxai_right", "ZXAI model 3 · retained numeric side 1 (right)", Path.DUAL, 1),
        Profile("zxai_left", "ZXAI model 3 · retained numeric side 2 (left)", Path.DUAL, 2),
        Profile("zxal", "ZXAL · frame and mattress", Path.FRAME),
        Profile("zxap", "ZXAP · frame, mattress and report summary", Path.FRAME),
        Profile("zxap2", "ZXAP2 · frame only", Path.FRAME),
    )
}


def matches(profile: Profile, name: str) -> bool:
    if profile.frame:
        return name.startswith(profile.key.upper()) and (
            profile.key == "zxap2" or not name.startswith("ZXAP2")
        )
    if profile.path == Path.MONITOR:
        return profile.key.upper() in name
    if profile.path == Path.HEATED:
        return "ZXAN" in name
    if profile.path == Path.DUAL:
        return "ZXAE" in name
    return name in ("ZXA", "ZXAA", "ZXAB")


def receiver(*names: str | None) -> str:
    """Ignore display aliases but fail closed on conflicting ZXA identities."""
    observed = {name for name in names if name and PREFIX in name}
    name = max(observed, key=len, default="")
    token = _route(name)
    # A shortened local name may contain just the model. Two different
    # complete names, even for the same model, are different identities.
    model = name.partition("_")[0]
    if any(n != name and (n != model or _route(n) != token) for n in observed):
        return ""
    return token


def _route(name: str) -> str:
    if not name or "ZXAD" in name:
        return ""
    token = next(
        (
            code
            for code in ("ZXAP2", "ZXAP", "ZXAL", "ZXAO", "ZXAM", "ZXAN", "ZXAE", "ZXAB", "ZXAA")
            if name.startswith(code)
        ),
        "",
    )
    if token == "ZXAP" and "ZXAN" in name:
        return "ZXAP_ZXAN"
    return token or next(
        (code for code in ("ZXAN", "ZXAE", "ZXAM", "ZXAO") if code in name), PREFIX
    )
