"""The bed remotes of Paulsvee Labs (Korea), one code family under several brands.

나우슬립 (Nowsleep) 1.0.68, 노바앤슬립 (Nova & Sleep) 1.0.10, 베드스테이 (Bed Stay)
1.0.4, 모션샵 (Motion Shop) 1.0.5 and 웨일슬립 (whaleSLEEP) 1.2.34. They all show
the same movement and preset buttons for a two-motor bed. The control box in the
bed decides the frames: ``codec/richmat.py`` for a Richmat box, and
``codec/okin_cb37.py``, ``codec/okin_nframe.py`` or ``codec/keeson.py`` for an
OKIN one. Nowsleep and whaleSLEEP disagree on what an OKIN box on the Nordic UART
service takes, so whaleSLEEP is its own bed type.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import keeson, okin_cb37, okin_nframe, richmat
from ..const import (
    BED_TYPE_NOWSLEEP,
    BED_TYPE_WHALE_SLEEP,
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..execution import STREAM_HOLD, ExecutionCapabilities
from .richmat_stop import StopKeys

# A held button repeats this often.
REPEAT_MS: Final = 150
# The Nowsleep apps end a held button after ten seconds. whaleSLEEP allows a minute,
# which is more than the shared ceiling of a renewable hold.
NOWSLEEP_HOLD: Final = ExecutionCapabilities(hold="stream", max_hold_ms=10_000)
STOP: Final = "stop"
# whaleSLEEP waits this long for the bed to confirm a save.
SAVE_REPLY_SECONDS: Final = 3.0
MEMORY_1: Final = 5


@dataclass(frozen=True, slots=True)
class Route:
    """One GATT service with the frame each control sends on it."""

    key: str
    service: str
    write: str
    notify: str
    frames: Mapping[str, bytes]
    # The write type used where the bed allows both.
    prefers_response: bool = True
    # Sent once per connection, after notifications are enabled.
    greeting: bytes | None = None
    # Whether the app reads the bed's answer to a save.
    confirms_save: bool = False
    interrupt: bytes | None = None
    stop_keys: StopKeys | None = None

    def slots(self, action: str) -> tuple[int, ...]:
        """The memory positions with a ``memory`` or ``save`` frame here."""
        return tuple(slot for slot in (1, 2) if f"{action}_{slot}" in self.frames)


@dataclass(frozen=True, slots=True)
class ControlBox:
    """One answer of setup's question. The first route the bed has is used."""

    label: str
    routes: tuple[Route, ...]
    execution: ExecutionCapabilities = STREAM_HOLD

    @property
    def save_slots(self) -> tuple[int, ...] | None:
        """The positions every route can overwrite, or None when the route decides."""
        found = {route.slots("save") for route in self.routes}
        return found.pop() if len(found) == 1 else None


_RICHMAT_CODES: Final = {
    "back_up": 0x24, "back_down": 0x25, "legs_up": 0x26, "legs_down": 0x27,
    "all_motors_up": 0x29, "all_motors_down": 0x2A, STOP: richmat.STOP,
    "flat": 0x31, "lounge": 0xAC, "zero_g": 0x79,
    "memory_1": 0x2E, "memory_2": 0x2F, "save_1": 0x2B, "save_2": 0x2C,
}
# The zero gravity and lounge here also start the massage.
_RICHMAT_STOP: Final = StopKeys(
    all_off=False,
    tap=_RICHMAT_CODES["back_up"],
    motors=frozenset(code for key, code in _RICHMAT_CODES.items() if key.endswith(("_up", "_down"))),
    positions=frozenset(
        _RICHMAT_CODES[key] for key in ("flat", "lounge", "zero_g", "memory_1", "memory_2")
    ),
)
_OKIN_MOTORS: Final = {
    "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8,
    "all_motors_up": 0x5, "all_motors_down": 0xA, STOP: 0,
}
_OKIN_KEYS: Final = {
    **_OKIN_MOTORS,
    "flat": 0x08000000, "lounge": 0x2000, "zero_g": 0x1000, "memory_1": 0x10000,
}
_CB37_PRESETS: Final = {"flat": 9, "lounge": 2, "zero_g": 1, "memory_1": MEMORY_1}


def _richmat_route(key: richmat.TransportKey) -> Route:
    transport = richmat.TRANSPORTS[key]
    return Route(
        f"richmat_{key}", transport.service_uuid, transport.write_uuid, transport.notify_uuid,
        {
            control: richmat.function(code, single=transport.single)
            for control, code in _RICHMAT_CODES.items()
        },
        stop_keys=_RICHMAT_STOP,
    )


def _cb37_route(presets: Mapping[str, int], *, confirms_save: bool) -> Route:
    return Route(
        "okin_cb37",
        NORDIC_UART_SERVICE_UUID, NORDIC_UART_WRITE_CHAR_UUID, NORDIC_UART_READ_CHAR_UUID,
        {
            **{key: okin_cb37.remote_key(mask) for key, mask in _OKIN_MOTORS.items()},
            **{key: okin_cb37.remote_preset(number) for key, number in presets.items()},
            # Neither app has a frame that saves a second position.
            "save_1": okin_cb37.save_position(MEMORY_1),
        },
        prefers_response=False,
        greeting=okin_cb37.QUERY_CONFIG,
        confirms_save=confirms_save,
        interrupt=okin_cb37.STOP,
    )


def _ffe5_route(keys: Mapping[str, int]) -> Route:
    """This receiver recalls positions, but neither app can save one on it."""
    return Route(
        "okin_ffe5",
        KEESON_BASE_SERVICE_UUID, KEESON_BASE_WRITE_CHAR_UUID,
        # The apps look for FFE4 inside the FFE5 service, unlike Keeson.
        "0000ffe4-0000-1000-8000-00805f9b34fb",
        {key: keeson.frame(word, header=0xE6, side=0) for key, word in keys.items()},
    )


_OKIN_64BIT_ROUTE: Final = Route(
    "okin_64bit",
    NORDIC_UART_SERVICE_UUID, NORDIC_UART_WRITE_CHAR_UUID, NORDIC_UART_READ_CHAR_UUID,
    # The first half of the 64-bit word holds the same 32-bit keys.
    {key: okin_nframe.frame(word << 32, 8) for key, word in _OKIN_KEYS.items()},
    prefers_response=False,
)

APPS: Final[Mapping[str, Mapping[str, ControlBox]]] = {
    BED_TYPE_NOWSLEEP: {
        "richmat": ControlBox(
            "Richmat control box: Bluetooth name starts with QRRM, QRM, ZRS, H6RM, CORM or HTRM",
            tuple(map(_richmat_route, ("n1", "w0", "w1", "w2", "w3", "w4", "w5"))),
            NOWSLEEP_HOLD,
        ),
        "okin": ControlBox(
            "OKIN control box: Bluetooth name starts with OKIN, OKIMAT, SMARTBED, BTCB, NORA or RF3409",
            (
                _cb37_route({**_CB37_PRESETS, "memory_2": 6}, confirms_save=False),
                _ffe5_route({**_OKIN_KEYS, "memory_2": 0x40000}),
            ),
            NOWSLEEP_HOLD,
        ),
    },
    BED_TYPE_WHALE_SLEEP: {
        "smartbed_18": ControlBox(
            "Bluetooth name starts with SmartBed and is 18 characters long",
            (_cb37_route(_CB37_PRESETS, confirms_save=True), _ffe5_route(_OKIN_KEYS)),
        ),
        "other": ControlBox(
            "Any other Bluetooth name", (_OKIN_64BIT_ROUTE, _ffe5_route(_OKIN_KEYS))
        ),
    },
}

RICHMAT_NAMES: Final = ("QRRM", "QRM", "ZRS", "H6RM", "CORM", "HTRM")
OKIN_NAMES: Final = ("OKIN", "OKIMAT", "SMARTBED", "SMART BED", "BTCB", "NORA", "RF3409")
# The apps list any name starting with NORA, but people name phones that.
BROAD_NAME: Final = "NORA"
_OKIN_SERVICES: Final = frozenset({
    "01000001-0000-1000-8000-00805f9b34fb", KEESON_BASE_SERVICE_UUID,
})


def app_name(advertised: object, cached: str | None) -> str | None:
    """The name the apps read: the advertised one, or else the device's cached one."""
    return advertised if isinstance(advertised, str) and advertised else cached


def control_box(name: str | None, services: Iterable[str] = ()) -> str | None:
    """The Nowsleep choice an advertisement shows, or None when only the user can tell.

    Both makers use the Nordic UART service, so it proves neither.
    """
    if not _OKIN_SERVICES.isdisjoint(str(uuid).lower() for uuid in services):
        return "okin"
    shown = (name or "").strip().upper()
    if shown.startswith(OKIN_NAMES):
        return "okin"
    return "richmat" if shown.startswith(RICHMAT_NAMES) else None


def whale_choice(name: str | None, services: Iterable[str] = ()) -> str | None:
    """The whaleSLEEP choice for a Bluetooth name, or None without one."""
    if not name:
        return None
    shown = name.strip()
    return "smartbed_18" if shown.lower().startswith("smartbed") and len(shown) == 18 else "other"


CHOOSE: Final = {BED_TYPE_NOWSLEEP: control_box, BED_TYPE_WHALE_SLEEP: whale_choice}
