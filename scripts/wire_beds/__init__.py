"""Capture-side models. Replay only consumes the resulting GATT event stream."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

Notify = Callable[[str, bytes], None]


class ReadDenied(Exception):
    """A planned BLE read failure from the receiver."""


class Bed(Protocol):
    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        """Handle a GATT operation, returning the value for reads."""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        """Explain a known rejected probe. Leave new errors visible."""


def create(bed_type: str, variant: str | None, sid: str, layout: dict[str, Any]) -> Bed | None:
    """A new receiver per connection, including the second clock run."""
    if bed_type == "hjbed" and variant == "hj_bedbjrn":
        from .hjbed import HJBed

        return HJBed(layout.get("properties", {}).get("*", []))
    if bed_type == "sleep_number":
        from .sleep_number import Fuzion

        return Fuzion(bonded=sid != "sleep_number:unbonded")
    if bed_type == "sleep_number_mcr":
        from .sleep_number import MCR

        return MCR()
    if bed_type == "linak":
        from .linak import Linak

        return Linak(variant)
    if bed_type in {"octo", "cosyworld"}:
        from .octo import Octo

        return Octo(sid)
    if bed_type == "keeson" and variant in {"ore_ultramatic", "leva_sleep"}:
        from .ore_ultramatic import OreUltramatic

        return OreUltramatic(variant, list(layout.get("services") or layout.get("pool", ())))
    if bed_type == "mlily_classic" and variant:
        from .mlily_classic import MlilyClassic

        return MlilyClassic(variant)
    if bed_type == "sleeptracker":
        from .sleeptracker import Sleeptracker

        return Sleeptracker()
    return None
