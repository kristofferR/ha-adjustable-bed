"""OKIN motion Bed 1.1 (2), com.ore.cowayandroid. Literal T01–T30 writes."""

from datetime import datetime

REMOTE = {
    "back_up": "e6fe16010000000004",
    "back_down": "e6fe16020000000003",
    "legs_up": "e6fe16040000000001",
    "legs_down": "e6fe160800000000fd",
    "head_up": "e6fe161000000000f5",
    "head_down": "e6fe162000000000e5",
    "hold_zero_g": "e6fe160010000000f5",
    "zero_g": "e6fe160010000000f5",
    "hold_tv": "e6fe160040000000c5",
    "tv": "e6fe160040000000c5",
    "hold_memory_1": "e6fe16000001000004",
    "memory_1": "e6fe16000001000004",
    "hold_memory_2": "e6fe16000004000001",
    "memory_2": "e6fe16000004000001",
    "flat": "e6fe160000000800fd",
    "stop": "e6fe16000000000005",
}
QUERY = "e180039b"
END_REPORT = "e180009e"
DISABLE = "ed80030000000000000000000000008f"
CLOCKS = (
    (datetime(2026, 12, 15, 23, 58, 59), "e780017e0b0f173a3b73"),
    (datetime(2024, 1, 1), "e780017c00010000001a"),
)
# The last two cases reuse the app's numeric day preferences, alone or with Friday.
ALARMS = (
    ("tv", 6, 30, ("mon", "wed", "fri"), datetime(2024, 1, 1, 7), "ed8003061eaa0f0000000000000000b2"),
    ("memory_1", 23, 59, ("sun", "sat"), datetime(2024, 1, 1, 7), "ed8003173bc11000000000000000006c"),
    ("head_up", 0, 0, (), datetime(2024, 1, 6, 23, 59), "ed80030000011300000000000000007b"),
    ("foot_up", 7, 5, (), datetime(2024, 1, 2, 7, 4), "ed80030705041b000000000000000064"),
    ("memory_2", 8, 0, ("sun", "mon", "tue", "wed", "thu", "fri", "sat"),
     datetime(2024, 1, 3, 9), "ed80030800ff11000000000000000077"),
    ("zero_g", 9, 15, (), datetime(2024, 1, 3, 9, 15), "ed8003090f100d00000000000000005a"),
    ("none", 12, 1, ("tue", "thu"), datetime(2024, 1, 5, 1), "ed80030c0194000000000000000000ee"),
    ("memory_1", 6, 30, ("2", "4", "6"), datetime(2024, 1, 1, 7), "ed8003061e80100000000000000000db"),
    ("memory_2", 6, 30, ("2", "fri"), datetime(2024, 1, 1, 7), "ed8003061ea0110000000000000000ba"),
)
