"""MOBE 모션베드 1.0.13 (32), com.mobe.motionbed: every frame its bed controls send."""

INIT = "2a000005810901ffff00002225124b"
RELEASE = "aa000001010400000000"
STOP = "aa0000010200"
MOVES = {
    "back_up": "aa000001010401000000",
    "back_down": "aa000001010402000000",
    "legs_up": "aa000001010404000000",
    "legs_down": "aa000001010408000000",
}
PRESETS = {
    "zero_g": "aa000001030101",
    "memory_1": "aa000001030102",
    "tv": "aa000001030103",
    "anti_snore": "aa000001030104",
    "wake_up": "aa000001030105",
    "flat": "aa000001030109",
}
SAVES = {
    "zero_g": "aa000001050121",
    "memory_1": "aa000001050122",
    "tv": "aa000001050123",
    "anti_snore": "aa000001050124",
    "wake_up": "aa000001050125",
}
INIT_REPLY = "2a00000581"
# A refused preset. The app reads only bytes 0, 1, 3 and 4 and the length.
REFUSALS = ("aa400001030100", "2a400001030100", "2a40880103aa77", "aa40000103010000")
NOT_REFUSALS = ("aa4000010301", "aa000001030100", "ab400001030100", "aa400002030100", "aa400001020100")
