"""Local screen targets and the separate, status-relative iPhone controls."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...codec.yzm_p1 import ZERO, Levels
from ...errors import invalid
from ...profiles import yzm_p1 as app


@dataclass(frozen=True, slots=True)
class Screen:
    """The single and split LDFY screens keep distinct head targets."""

    levels: Levels = ZERO
    single: tuple[int, int] = (0, 0)

    @classmethod
    def reported(cls, levels: Levels) -> Screen:
        return cls(levels, levels[:2])

    def outgoing(self, single: bool) -> Levels:
        return (*self.single, *self.single) if single else self.levels

    def slider(self, layout: app.Layout, axis: int, level: int, *, ldfy: bool) -> Screen:
        single = layout == app.Layout.MIRRORED
        lh, lf, rh, rf = self.levels
        if axis % 2 and layout != app.Layout.SPLIT:
            return Screen((lh, level, rh, level), (self.single[0], level))
        if single and ldfy:
            return replace(self, single=(level, self.single[1]))
        if single:
            return Screen((level, lf, level, rf))
        values = list(self.levels)
        values[axis] = level
        return replace(self, levels=(values[0], values[1], values[2], values[3]))

    def preset(self, scope: str, name: str) -> Screen:
        head, foot = app.SCREEN_PRESETS[name]
        lh = self.levels[0] if scope == "right" else head
        rh = self.levels[2] if scope == "left" else head
        sh = self.single[0] if scope != "all" and name == "relax" else head
        return Screen((lh, foot, rh, foot), (sh, foot))

    def recall(self, saved: Levels, single: bool) -> Screen:
        if single:
            return Screen((self.levels[0], saved[1], self.levels[2], saved[1]), saved[:2])
        return Screen(saved, (self.single[0], saved[1]))


def voice_preset(profile: app.App, name: str, scope: str, levels: Levels) -> Levels:
    """Some scoped presets move both feet even when they leave one head alone."""
    head, foot = profile.voice_presets[name]
    lh, lf, rh, rf = levels
    if scope == "all":
        return head, foot, head, foot
    if scope == "left":
        shared = profile.yunzhimian or name in ("flat", "reading")
        return head, foot, rh, foot if shared else rf
    shared = profile.yunzhimian or name not in ("sleep", "get_up")
    return lh, foot if shared else lf, head, foot


def voice_lift(
    profile: app.App, action: str, scope: str, amount: float, levels: Levels,
) -> Levels:
    if action in profile.voice_presets and scope in ("all", "left", "right"):
        return voice_preset(profile, action, scope, levels)
    indices = app.LIFT_SCOPES[scope]
    if action == "flat" and scope in ("left", "right"):
        indices = (*indices, 1, 3)
    values = list(levels)
    for i in indices:
        if action in ("flat", "lowest"):
            values[i] = 0
        elif action == "highest":
            values[i] = 20
        elif action == "set":
            values[i] = int(amount)
        else:
            delta = amount if action == "raise" else -amount
            values[i] = max(0, min(20, int(values[i] + delta)))
    return values[0], values[1], values[2], values[3]


def accepts_lift(profile: app.App, action: str, scope: str, amount: float) -> bool:
    both_axes = scope in ("all", "left", "right")
    if action in ("raise", "lower"):
        if profile.ldfy:
            # The app's right-foot lower path falls through to both feet.
            return not (action == "lower" and scope == "right_foot") and (not both_axes or amount == 1)
        return True
    if action == "set":
        return not profile.ldfy or not both_axes
    if action == "flat":
        return not profile.yunzhimian or scope not in ("left_foot", "right_foot")
    if action in ("highest", "lowest"):
        return profile.ldfy and scope in ("head", "foot", "left_head", "right_head")
    if action not in profile.voice_presets or not both_axes:
        return False
    if profile.ldfy:
        return action != "anti_snore" or scope == "all"
    return scope == "all" or action in app.SIDE_SCOPED_PRESETS or (
        profile.yunzhimian and action in app.YUN_LONG_TAIL
    )


def reference(values: tuple[int, ...] | None, maximum: int) -> Levels:
    """An indexed receiver cannot report the channels an order has to preserve."""
    if values is None or len(values) != 4 or any(not 0 <= level <= maximum for level in values):
        raise invalid("yzm_reference_needed", maximum=maximum)
    return values[0], values[1], values[2], values[3]
