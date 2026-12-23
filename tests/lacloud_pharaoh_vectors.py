"""Frozen frames of 라클라우드 파라오 모션케어 1.10, ``com.bodyfriend.pharaohbed``."""

KEYS = {
    "back_up": "e6fe16010000000004",
    "back_down": "e6fe16020000000003",
    "legs_up": "e6fe16040000000001",
    "legs_down": "e6fe160800000000fd",
    "head_up": "e6fe161000000000f5",
    "head_down": "e6fe162000000000e5",
    "breathing_comfort": "e6fe16000004000001",
    "zero_g": "e6fe160010000000f5",
    "stomach_comfort": "e6fe16000000040001",
    "waist_comfort": "e6fe160020000000e5",
    "leg_comfort": "e6fe160040000000c5",
    "flat": "e6fe160000000800fd",
    "memory_1": "e6fe16008000000085",
    "memory_2": "e6fe16000001000004",
}
# One byte shorter than a key.
STOP = "e6fe160000000005"
CLOCKS = {"2026-12-23T13:41:30": "e780017e0c170d291ea2"}
ALARM_READ = "e180039b"
END_REPORT = "e180009e"
ALARM_OFF = "ed80030000000000000000000000008f"
ALARMS = {
    (7, 30, "memory_1"): "ed8003071eff1000000000000000005b",
    (22, 5, "memory_2"): "ed80031605ff11000000000000000064",
}
