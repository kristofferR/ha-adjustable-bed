"""Teralife 1.0.9 (9): frozen frames V02 to V45 and the synthetic report cases.

V01 (``10 00``) is absent on purpose: the app never delivers it on a first
connection, so the integration must not send it.
"""

LEVELS = {
    # (setting, side, value): frame
    ("intensity", "a", 1): "030f01000000000000",
    ("intensity", "b", 1): "030f00000000000000",
    ("intensity", "a", 20): "030f01130000000000",
    ("intensity", "b", 20): "030f00130000000000",
    ("speed", "a", 1): "031001000000000000",
    ("speed", "b", 1): "031000000000000000",
    ("speed", "a", 20): "031001130000000000",
    ("speed", "b", 20): "031000130000000000",
    ("program", "a", 1): "031101000000000000",
    ("program", "b", 1): "031100000000000000",
    ("program", "a", 20): "031101130000000000",
    ("program", "b", 20): "031100130000000000",
}
# (side, zone) switched on with every zone off before.
ZONES = {
    ("a", 1): "020a10000000000000",
    ("b", 1): "020a01000000000000",
    ("a", 2): "020a20000000000000",
    ("b", 2): "020a02000000000000",
    ("a", 3): "020a40000000000000",
    ("b", 3): "020a04000000000000",
    ("a", 4): "020a80000000000000",
    ("b", 4): "020a08000000000000",
}
# Zone taps on the app's Both tab, all zones off before.
BOTH_ZONES = {
    1: "020a11000000000000", 2: "020a22000000000000",
    3: "020a44000000000000", 4: "020a88000000000000",
}
# Side A zones 1 to 4 on, side B zones 1 and 3 on.
MIXED = 0xF5
MIXED_A1_OFF = "020ae5000000000000"
MIXED_B2_ON = "020af7000000000000"
TIMERS = {"a": "020c010000000000", "b": "020c000000000000", "both": "020c020000000000"}
QUANTILIFE = {True: "010400000000000000", False: "010500000000000000"}
POWER_ON = "050102c8c803000000"
POWER_OFF = {"a": "020201000000000000", "b": "020200000000000000", "both": "0202c8c803000000"}
HELLO = "1000"

STATUS = bytes((0, 0, 0, 0x21, 0xF3, 0x30, 4, 9, 2, 7, 0, 19, 1, 0, 7, 8, 0, 0, 14, 59))
CONTINUATION = bytes((12, 5, 0, 0, 0, 0x0B, 0, 0, 0, 0, 0, 0, 0))

# Controle Bioquântico 1.5.0 (35): the level and zone frames beyond those above,
# and its two report cases. Every other frame of the app is one of the above.
BIO_LEVELS = {
    ("intensity", "a", 7): "030f01060000000000",
    ("intensity", "b", 7): "030f00060000000000",
    ("speed", "a", 7): "031001060000000000",
    ("speed", "b", 7): "031000060000000000",
    ("program", "a", 7): "031101060000000000",
    ("program", "b", 7): "031100060000000000",
}
# (reported zones, tab): the zone byte after tapping zone 1, 2, 3 and 4.
BIO_ZONES = {
    (0x00, "a"): (0x10, 0x20, 0x40, 0x80),
    (0x00, "b"): (0x01, 0x02, 0x04, 0x08),
    (0x00, "both"): (0x11, 0x22, 0x44, 0x88),
    (0x21, "a"): (0x31, 0x01, 0x61, 0xA1),
    (0x21, "b"): (0x20, 0x23, 0x25, 0x29),
    (0x21, "both"): (0x20, 0x23, 0x65, 0xA9),
    (0x10, "a"): (0x00, 0x30, 0x50, 0x90),
    (0x01, "b"): (0x00, 0x03, 0x05, 0x09),
    (0x11, "both"): (0x00, 0x33, 0x55, 0x99),
}
BIO_STATUS = bytes.fromhex("00 00 00 21 73 10 84 05 83 06 09 0D 01 00 07 08 00 00 0E 1E")
BIO_CONTINUATION = bytes.fromhex("0C 2D 00 00 00 0B 00 00 00 00 00 00 00")
