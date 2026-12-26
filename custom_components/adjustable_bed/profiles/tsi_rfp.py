"""The single-receiver TSI RFP app profile."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dc4179"
WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dc4179"
NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dc4179"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
AB: Final = 0
CHANNELS: Final = {"both": ("Both channels", AB), "a": ("Channel A", 1), "b": ("Channel B", 2)}
BURST_COUNT: Final = 3
BURST_INTERVAL_MS: Final = 100
STATUS_REPLY_SECONDS: Final = 2.0
STATUS_FRESH_SECONDS: Final = 10.0
ROUTINE_COUNTER_LIMIT: Final = 50
YOGA_DELAY_SECONDS: Final = 5
SLEEP_AID_SECONDS: Final = 900
FREQUENCY_DEFAULT: Final = 35
FREQUENCY_MIN: Final = 10
FREQUENCY_MAX: Final = 100


@dataclass(frozen=True, slots=True)
class Layout:
    slots: tuple[int, ...]
    massage: bool = True
    weaken_head: bool = False
    frequency: bool = False
    picker: bool = False
    routine_counters: int = 3
    frequency_from_tail: bool = False


LAYOUTS: Final = {
    "GOOD_BOX": Layout((4,), massage=False),
    "GOOD+_BOX": Layout((2, 4, 5), weaken_head=True),
    "BETTER_BOX": Layout((2, 3, 4, 5)),
    "BEST_BOX": Layout((2, 3, 4, 5, 6, 7, 8), frequency=True, picker=True, routine_counters=2),
    "BEST+_BOX": Layout((2, 3, 4, 5, 6, 7, 8), frequency=True, picker=True, frequency_from_tail=True),
}
# The app's buttons have pictures and no way to save. BEST and BEST+ pick 2, 6, 7 and 8
# from four coloured dots.
POSITION_NAMES: Final = {
    2: "White dot position",
    3: "TV",
    4: "Anti-snore",
    5: "Star position",
    6: "Red dot position",
    7: "Yellow dot position",
    8: "Purple dot position",
}
PICKER_NAMES: Final = POSITION_NAMES | {2: "Green dot position"}
LAYOUT_CHOICES: Final = {"auto": "Bluetooth name", **{name: name for name in LAYOUTS}}


def selected_layout(selection: object, advertised_name: str | None) -> Layout | None:
    if isinstance(selection, str) and selection != "auto":
        return LAYOUTS.get(selection)
    name = advertised_name or ""
    return next(
        (LAYOUTS[prefix] for prefix in ("GOOD_BOX", "BETTER_BOX", "BEST_BOX", "GOOD+_BOX", "BEST+_BOX")
         if prefix in name),
        None,
    )


def selected_channel(selection: object) -> int:
    if isinstance(selection, str) and selection in CHANNELS:
        return CHANNELS[selection][1]
    return AB


def receiver_confirmed(address: object, confirmed: object) -> bool:
    """Bind the owner's app confirmation to this exact receiver."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )
