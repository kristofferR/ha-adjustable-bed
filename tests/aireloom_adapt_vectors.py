"""Aireloom Adapt / React 2.4.5. Writes after profile selection and unit conversion."""

CONFIG = "ff01070007"
ERASE = "ff01020002"
STOPS = {"both": "ff01010001", "left": "ff0201000100", "right": "ff0202000101"}
CLOCKS = (
    (16909060, "0f0f0a04030201"),
    (1700000000, "0f0fa900f15365"),
    (4294967295, "0f0ffcffffffff"),
)
CALIBRATION = (
    ("left", 75.8, 180, "ff04040104014bb4"),
    ("left", 120, 190, "ff043b01040178be"),
    ("left", 255, 168, "ff04ad00040100a8"),
    ("right", 75.8, 180, "ff04050104024bb4"),
    ("right", 120, 190, "ff043c01040278be"),
    ("right", 255, 168, "ff04ae00040200a8"),
)
INPUTS = (
    ("physical", "left", 180, 5, 11, "ff040a01040151b4"),
    ("manual", "left", 180, 5, 11, "ff04be000401b405"),
    ("virtual", "left", 180, 5, 11, "ff040a01040151b4"),
    ("physical", "right", 180, 5, 11, "ff040b01040251b4"),
    ("virtual", "left", 180, 5, None, "ff04ee0004015198"),
    ("physical", "left", 75, 180, None, "ff04040104014bb4"),
    ("manual", "left", 75, 180, None, "ff04040104014bb4"),
    ("edit", "left", 75.8, 180, None, "ff04040104014bb4"),
    ("saved", "right", 511.9, 258, None, "ff04080004020002"),
    ("manual", "right", 180, 5, 11, "ff04bf000402b405"),
    ("saved", "left", 2147483649, 1, None, "ff04060004010001"),
)
LEFT = "0fafdb04fff6fffa000a001e0046007f000000000000000000000000"
RIGHT = "0fafdb04000000000000000000000000fff6fffa000a001e0046007f"
MIRROR = "0fbfb609fff6fffa000a001e0046007ffff6fffa000a001e0046007f"
BOTH = "0fafb609fff6fffa000a001e0046007ffff6fffa000a001e0046007f"
PROFILES = (
    ("2", "left", "saved", "00112345", LEFT),
    ("4", "left", "saved", "11000123", "0faf0b08fffafff6fffafffd000a001e000000000000000000000000"),
    ("2", "left", "physical", "50412345", LEFT),
    (
        "4",
        "left",
        "manual",
        "333333333333",
        "0faf3c00000a000a000a000a000a000a000000000000000000000000",
    ),
    ("3", "right", "saved", "00112345", RIGHT),
    ("4", "right", "saved", "55443322", "0faf1501000000000000000000000000007f0046001e001e000a000a"),
    ("1", "both", "saved", "00112345", MIRROR),
    ("4", "both", "saved", "00112345", BOTH),
    ("5", "left", "saved", "00112345", LEFT),
)
ADJUST = "0f0f6c010000000a001e0046007f00000000000000000000007f0000"
ADJUST_LEFT = "0f0fed000000000a001e0046007f0000000000000000000000000000"
ADJUST_RIGHT = "0f0f7f000000000000000000000000000000000000000000007f0000"
CORRECTIONS = {"1": ADJUST, "2": ADJUST_LEFT, "3": ADJUST_RIGHT, "4": ADJUST, "5": ADJUST_LEFT}
HIGH = "0f0ff405007f007f007f007f007f007f007f007f007f007f007f007f"
LOW = "0f0f7800000a000a000a000a000a000a000a000a000a000a000a000a"
HIGH_SINGLE = "0f0ffa02007f007f007f007f007f007f000000000000000000000000"
LOW_SINGLE = "0f0f3c00000a000a000a000a000a000a000000000000000000000000"
MASK = "0f0f2800000a0000000000000000000a000a0000000000000000000a"
