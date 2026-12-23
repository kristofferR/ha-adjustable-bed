"""ANM pump frames and the pillow setup write of the Comfort 1.6 apps.

The envelope, replies and RAS values are those of ``air_pedic``. A two-port
target fills both value bytes here, every request names a side, and the pump's
own port count goes in the frame.
"""

from .air_pedic import SIDES, Pressure
from .personal_comfort import Side, anm_frame, reverie_uuid


def anm(ports: int, op: int, side: Side = "left", target: Pressure | None = None) -> bytes:
    first = second = 0
    if target is not None:
        ends = target.middle if ports == 2 else target.ends
        if ends is None:
            raise ValueError("Missing head and foot pressure")
        first, second = target.middle, ends
    # The app asks for the port count as a two-port pump until it knows better.
    return anm_frame(ports or 2, op, first, second, SIDES[side])


def anm_target(ports: int, side: Side, target: Pressure, current: Pressure) -> bytes:
    direction = 1 if target.middle > current.middle else 2
    return anm(ports, direction if ports == 2 else 3, side, target)


def pillow_setup(fitted: bool) -> tuple[str, bytes]:
    return reverie_uuid("db8010e0"), bytes((1, 10, fitted, 0))
