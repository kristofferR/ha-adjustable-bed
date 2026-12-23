"""Frozen frames of 蕾丝智慧睡眠V8 1.0 (1), com.leisi, as its report lists them.

Left out: the app's snore frame for hours and sensitivity nobody chose, and the three
frames of its Wi-Fi setup.
"""

from __future__ import annotations

from typing import Final

ALL: Final = ("standard", "lumbar", "sides")

# Action, frame and the layouts that offer it.
CONTROLS: Final = (
    ("stop", "050a000f0d", ALL),
    ("back_up", "050aa0af0d", ALL),
    ("back_down", "050aa1ae0d", ALL),
    ("legs_up", "050aa2ad0d", ALL),
    ("legs_down", "050aa3ac0d", ALL),
    ("lumbar_up", "050aa4ab0d", ("lumbar",)),
    ("lumbar_down", "050aa5aa0d", ("lumbar",)),
    ("preset_flat", "050ab9b60d", ALL),
    ("leisi_sleep", "050ac3cc0d", ALL),
    ("leisi_cradle", "050ac0cf0d", ALL),
    ("leisi_waist", "050ac4cb0d", ALL),
    ("leisi_face_mask", "050ac5ca0d", ALL),
    ("leisi_meditation", "050abcb30d", ALL),
    ("leisi_deep_sleep", "050abdb20d", ALL),
    ("preset_anti_snore", "050ab8b70d", ALL),
    ("leisi_after_drinking", "050a020d0d", ALL),
    ("leisi_yoga", "050ab5ba0d", ALL),
    ("leisi_knees", "050abeb10d", ALL),
    ("preset_zero_g", "050ab2bd0d", ALL),
    ("leisi_immersive", "050a010e0d", ALL),
    ("leisi_pregnancy", "050abab50d", ALL),
    ("leisi_light_reading", "050a030c0d", ALL),
    ("leisi_after_surgery", "050a040b0d", ALL),
    ("leisi_gaming", "050ab7b80d", ALL),
    ("leisi_movie", "050ab0bf0d", ALL),
    ("leisi_nursing", "050ab3bc0d", ALL),
    ("leisi_long_reading", "050a050a0d", ALL),
    ("leisi_work", "050a06090d", ALL),
    ("back_massage_0", "050ae8e70d", ALL),
    ("back_massage_1", "050ac7c80d", ALL),
    ("back_massage_2", "050ac8c70d", ALL),
    ("back_massage_3", "050ac9c60d", ALL),
    ("legs_massage_0", "050ae9e60d", ALL),
    ("legs_massage_1", "050acac50d", ALL),
    ("legs_massage_2", "050acbc40d", ALL),
    ("legs_massage_3", "050accc30d", ALL),
    ("light_on", "050afef10d", ALL),
    ("light_off", "050afcf30d", ALL),
    ("select_both", "050af9f60d", ("sides",)),
    ("select_left", "050afaf50d", ("sides",)),
    ("select_right", "050afbf40d", ("sides",)),
)
FRAMES: Final = {action: frame for action, frame, _ in CONTROLS}

# Wake action, clock, saved time, on, frame.
TIMERS: Final = (
    ("wake_up", (23, 59, 8), (7, 30), True, "050e235908073001004f0d"),
    ("wake_up", (9, 5, 0), (7, 30), False, "050e09050007300000300d"),
    ("flat", (23, 59, 8), (22, 15), True, "051e235908221501005f0d"),
    ("flat", (0, 0, 59), (22, 15), False, "051e00005922150000750d"),
)
# Start, end, on, sensitivity, grade, frame.
SNORE: Final = (
    ((22, 0), (6, 30), True, "high", 0, "052e22000630000102003c0d"),
    ((22, 0), (6, 30), True, "low", 3, "052e22000630000100033d0d"),
    ((22, 0), (6, 30), False, "medium", 0, "052e22000630000001003e0d"),
)

# Bluetooth name and the page the app opens for it, or None for its default page.
SERIALS: Final = (
    ("EC204ABC0100001", "standard"),
    ("EC205ABC0100001", "lumbar"),
    ("EC205ABC0200001", "sides"),
    ("EC204ABC0200001", None),
    ("EC206010", None),
    ("EC20601001", None),
    ("MH101001", None),
    ("ECxyz", None),
)
