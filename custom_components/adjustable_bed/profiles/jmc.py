"""App profiles over the JMC400 codec (``codec/jmc.py``).

``JENSEN`` is the Jensen Adjustable Sleep app's JMC400 route, the ``jensen`` bed
type, from the audits of ``air.no.jensen.adjustablesleep`` 2.0.29 (98) and
2.0.37 (106) and the #631 JMC400 capture. ``SVANE_REMOTE`` is the Svane Remote
1.8 app (``com.svane.svaneremote``): its JMC400 route, the ``svane`` bed
type's ``svane_remote_jmc`` variant, sends every frame below, and its
multi-service route sends the same light frames to its own lamp roles.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, Final

from ..codec import jmc
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities


@dataclass(frozen=True, slots=True, kw_only=True)
class JmcProfile:
    """What one app sends after a light or fan level."""

    key: str
    light_on: bytes
    """The three bytes after a light level."""
    light_off: bytes
    """The three bytes after level 0 in the app's light-off frame."""
    fan: bytes | None = None
    """The four bytes after a fan level; ``None`` when the app sends no fan frame."""
    comfort: tuple[tuple[int, bytes], ...] = ()
    """The box type 2 Comfort favourite: the delay in ms before each frame."""
    execution: ClassVar[ExecutionCapabilities] = NO_EXECUTION_CAPABILITIES
    """Each controller declares its own (#483, #516)."""


# The Comfort favourite's own literal massage timer and light bytes.
_COMFORT_TIMER: Final = bytes((0x00, 0x0A))
_COMFORT_LIGHT: Final = bytes((0x00, 0x0A, 0x02))


def _massage(head: int, foot: int, wave: int) -> bytes:
    return jmc.massage(head, foot, wave, timer=_COMFORT_TIMER)


def _light(level: int) -> bytes:
    return jmc.light(level, _COMFORT_LIGHT)


# Jensen 2.0.37's getComfortMode (TV020-TV067). The app shifts each authored
# timeout one step earlier before it runs the list, so these are the delays it
# waits before each write. The go-to targets are the app's literal bytes.
_JENSEN_COMFORT: Final = (
    (0, jmc.command(jmc.FLAT)),
    (100, _massage(0, 0, 0)),
    (3000, jmc.goto(bytes.fromhex("75eeea60"))),
    (10000, jmc.goto(bytes.fromhex("75ee740e"))),
    (10000, _light(4)),
    (1000, _massage(1, 0, 0)),
    (10000, _light(0)),
    (10000, _massage(1, 1, 0)),
    (12000, _massage(1, 1, 10)),
    (400, _massage(1, 1, 5)),
    (400, _massage(1, 1, 5)),
    (400, _massage(2, 2, 5)),
    (400, _massage(3, 3, 5)),
    (5000, _massage(4, 4, 5)),
    (100, _massage(5, 5, 5)),
    (14900, jmc.goto(bytes.fromhex("76f7740e"))),
    (400, jmc.goto(bytes.fromhex("76f70100"))),
    (400, _massage(5, 5, 5)),
    (400, _massage(6, 5, 5)),
    (400, _massage(7, 5, 5)),
    (400, _massage(8, 5, 5)),
    (5000, _massage(9, 5, 5)),
    (400, _massage(10, 5, 5)),
    (400, _massage(9, 5, 5)),
    (400, _massage(8, 5, 5)),
    (400, _massage(7, 5, 5)),
    (500, _massage(6, 5, 5)),
    (400, _massage(5, 5, 5)),
    (400, _massage(5, 5, 5)),
    (400, _massage(5, 6, 5)),
    (400, _massage(5, 7, 5)),
    (500, _massage(5, 8, 5)),
    (5000, _massage(5, 9, 5)),
    (400, _massage(5, 10, 5)),
    (400, _massage(5, 9, 5)),
    (400, _massage(5, 8, 5)),
    (5000, _massage(5, 7, 5)),
    (5000, _massage(5, 5, 5)),
    (60000, _massage(5, 5, 1)),
    (35000, _massage(5, 5, 5)),
    (10000, jmc.goto(bytes.fromhex("01000100"))),
    (10000, _massage(5, 5, 0)),
    (14000, _massage(2, 2, 0)),
    (6000, jmc.goto(bytes.fromhex("0100ea60"))),
    (5000, _light(6)),
    (100, _massage(0, 0, 0)),
    (100, _light(0)),
    (100, jmc.command(jmc.FLAT)),
)

JENSEN: Final = JmcProfile(
    key="jensen",
    light_on=bytes(3),
    # A fixed frame in 2.0.37 (TV078), unlike the level frame's layout.
    light_off=bytes((0x00, 0x00, 0x32)),
    fan=bytes((0x00, 0x00, 0x00, 0x50)),
    comfort=_JENSEN_COMFORT,
)
SVANE_REMOTE: Final = JmcProfile(
    key="svane_remote",
    light_on=bytes((0x01, 0x00, 0x64)),
    light_off=bytes(3),
)
PROFILES: Final[dict[str, JmcProfile]] = {
    profile.key: profile for profile in (JENSEN, SVANE_REMOTE)
}
