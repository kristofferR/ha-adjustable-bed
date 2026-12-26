"""Comfort Motion 2.2.1 (com.jiecang.app.android.jiecangbed), SOL-001/002.

The corrected setup trace, T1/T2 roles, 33 reachable actions and 0F/05/06
consumers define this profile. Report timing, query association, properties,
starting layout, lamp and intensities are synthetic. No angle, clock or
bed-side alarm is inferred. The wake routine is a sequence of ordinary keys.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method, steps

from . import FiniteProbe, Notify, Recipe, Route
from .jiecang import G1, G2, SHORT, STANDARD, Link, Receiver, axis_refusal

BED_TYPES = ("jiecang_app",)
_QUERIES = (b"\x00\x01", b"\x00\x40", b"\x00\x08")
_LAYOUT = {"standard_2": 2, "standard_3_neck": 4, "standard_4_legacy": 6}


class ComfortMotion(Receiver):
    loss_deadline_ms = 314  # Two 107 ms pulse intervals and the 100 ms release delay.

    def __init__(self, link: Link, layout: str, *, silent: bool) -> None:
        super().__init__(link, STANDARD[layout], b"\x01", (SHORT,))
        self.layout = layout
        self.silent = silent
        self.light = True
        self.levels = [2, 3]
        self.startup = tuple(q for q in _QUERIES for _ in range(2))

    def rename(self, data: bytes) -> None:
        if not re.fullmatch(rb"[._0-9A-Za-z]{1,18}", data):
            raise ValueError("Invalid raw Comfort Motion name")

    def _status(self, notify: Notify, tag: int) -> None:
        if not self.silent:
            back, foot = self.levels
            self.status(notify, tag, back, foot, self.light)

    def command(self, key: bytes, now_ms: int, notify: Notify) -> None:
        if key in _QUERIES:
            if key == b"\x00\x40":
                notify(self.link.rx, bytes((0xF2, 0xF2, 0x0F, 1, _LAYOUT[self.layout], 0, 0x7E)))
            else:
                self._status(notify, 5 if key == b"\x00\x01" else 6)
        elif key == b"\x0f":
            self.light = not self.light
            self._status(notify, 5)
        elif key == b"\x11\x08":
            self.levels = [0, 0]
            self._status(notify, 6)
        elif len(key) == 3 and key[:2] in (b"\x12\x08", b"\x14\x08") and key[2] in (0, 2, 3, 4):
            self.levels[0 if key[0] == 0x12 else 1] = key[2]
            self._status(notify, 6)
        elif key in (b"\x16\x0a", b"\x0a\x01", b"\x0c\x01"):
            return
        elif key[0] in (7, 8, 9, 11, 13) and key[1:] == b"\x01":
            # The delayed wake action has no release. Ordinary taps do.
            if now_ms - self.started_ms < 500:
                self.pending = (SHORT,)
        else:
            super().command(key, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.link == G2
            and self.lost == b"\x01\x01"
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Not connected to bed")
        ):
            return "T2 disconnected during back-up. The old link cannot deliver the next pulse or release."
        if declared or error != "ValueError":
            return None
        if self.link == G2 and name == "rename_device" and detail == "This bed cannot be renamed":
            return "T2 has no name characteristic."
        if (
            self.silent
            and name in ("lights_on", "lights_off")
            and detail == "Read light state before using a desired-state light action"
        ):
            return "With no 05/06 report the relative light key cannot set a known power state."
        if name in ("head_up", "head_down", "lumbar_up", "lumbar_down"):
            return axis_refusal(self.layout, name, error, detail)
        return None


def build(route: Route) -> Recipe | None:
    data = route.entry_data
    layout = data.get("jiecang_app_layout")
    link = {"g1": G1, "g2": G2}.get(data.get("jiecang_app_transport", ""))
    if (
        route.bed_type != "jiecang_app"
        or data.get("jiecang_app_profile") != "comfort_motion"
        or layout not in _LAYOUT
        or link is None
        or not link.present(route)
    ):
        return None
    return Recipe(
        ComfortMotion(link, layout, silent=route.receiver_options.get("silent_status") is True),
        finite=FiniteProbe(method("move_back_up"), 260, 160),
        loss_after_ms=160 if link == G2 else None,
        extra={
            **({"fault:link_loss": method("move_back_up")} if link == G2 else {}),
            "wake:massage": method(
                "execute_wake_routine", preset="zero_g", head_level=1, foot_level=3
            ),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        },
    )
