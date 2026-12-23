"""iBedFLEX 3.2.2, BlueTec 3.2.6, Rezet 1.0.0 and NGmatt 1.2.1 frames and reports, frozen from their shipped code."""

ZERO = "0000"
CHECK_1234 = "ff051a001001020304"
CHECK_DEFAULT = "ff0526001005050606"
SET_1234 = "ff0518000e01020304"
RESET = "ff01110011"
CLOCK = (1700000000, "0f0fa900f15365")
BODY_LEFT = "ff04040104014bb4"
BODY_RIGHT = "ff04050104024bb4"
BODY_255 = "ff04500004014b00"
# Type, sides, app mode byte, one level per zone, frame.
FIRMNESS = (
    ("NGmatt", "both", 0xAF, (2,) * 6, "0faf7800" + "000a" * 12),
    ("NGmatt", "both", 0xBF, (2,) * 6, "0fbf7800" + "000a" * 12),
    ("NGmatt", "left", 0xAF, (0, 1, 2, 3, 4, 5), "0fafdb04fff6fffa000a001e0046007f" + ZERO * 6),
    ("NGmatt", "right", 0xAF, (0,) * 6, "0fafce0b" + ZERO * 6 + "fff6fff6fffafffafffafffa"),
    ("NGmatt", "both", 0xAF, (1,) * 6, "0fafc417" + ("fffa" * 2 + "fffd" * 4) * 2),
    ("NGM-LC", "both", 0xAF, (4, 2, 0, 0, 0, 0), "0fafaa00" + ("0046000f" + ZERO * 4) * 2),
    ("NGM-LC", "left", 0xAF, (5, 5, 0, 0, 0, 0), "0faffc00007e007e" + ZERO * 10),
    ("NGM-WF", "both", 0xAF, (2,) * 6, "0fafb400" + "000f" * 12),
)
TWO_SLEEPERS = "0faf0000" + ZERO * 12
ONE_SLEEPER = "0fbf0000" + ZERO * 12
COPY_LEFT = "0fbfb400" + ZERO * 6 + "001e" * 6
REFILL_ZONE_3 = "0f0f1e00" + ZERO * 2 + "001e" + ZERO * 9
SESSIONS = {"both": "ff01010001", "left": "ff0201000100", "right": "ff0202000101"}
LEAK_SINGLE = "ff0215001500"
LEAK_TWO_SIDES = "ff0216001501"
# Never sent: erase all, left and right, download, and the other app's master code.
EXCLUDED = ("ff01020002", "ff010b000b", "ff010c000c", "ff00", "ff0525000f05050606")

# BlueTec only: the short frame, its two replies, the sensor status and odd stored words.
SHORT = {"two_sleepers": "0faf0000", "one_sleeper": "0fbf0000"}
SHORT_DONE, SHORT_FAILED = "ff010000", "ff000000"
SENSOR_STATUS = "0000c03f000080400000484200004441050af700"
STORED_ODD = "ff000000f6800ac08afffafffdbf3f8040807f0080000040fff6000a"
# Name, the type it gets and the frame for one side, all zones soft.
NAMES = (
    ("RZT-TP", "NGM-WF", "0faf5a00" + "000f" * 6 + ZERO * 6),
    ("WTC-01", "NGM-WF", "0faf5a00" + "000f" * 6 + ZERO * 6),
    ("WTC-02", "NGM-WF", "0faf5a00" + "000f" * 6 + ZERO * 6),
    ("WTC-03", "NGM-WF", "0faf5a00" + "000f" * 6 + ZERO * 6),
    ("WTC-X6A", "wtc_x", "0faf3c00" + "000a" * 6 + ZERO * 6),
    ("WTC-04", "NGmatt", "0faf3c00" + "000a" * 6 + ZERO * 6),
    ("WTC-X3", "wtc_x_readings", None),
)

# Rezet only: name, the type it gets in this app, side, mode byte, levels and frame.
_RAMP = "fff6fffa000a001e0046007f"
REZET = (
    ("NGmatt", "NGmatt", "both", 0xBF, (2,) * 6, "0fbf7800" + "000a" * 12),
    ("NGmatt", "NGmatt", "left", 0xAF, (0, 1, 2, 3, 4, 5), "0fafdb04" + _RAMP + ZERO * 6),
    ("NGmatt", "NGmatt", "right", 0xAF, (0, 1, 2, 3, 4, 5), "0fafdb04" + ZERO * 6 + _RAMP),
    ("NGmatt", "NGmatt", "both", 0xAF, (0, 1, 2, 3, 4, 5), "0fafb609" + _RAMP * 2),
    ("NGM-WF", "NGM-WF", "left", 0xAF, (0, 1, 2, 3, 4, 5), "0fafdb04" + _RAMP + ZERO * 6),
    ("NGM-LC", "NGM-LC", "both", 0xBF, (5, 2, 0, 0, 0, 0), "0fbf1a01" + ("007e000f" + ZERO * 4) * 2),
    ("RZT-TP", "RZT-TP", "both", 0xBF, (5, 2, 0, 0, 0, 0), "0fbf1a01" + ("007e000f" + ZERO * 4) * 2),
    ("RZT-TP", "RZT-TP", "left", 0xAF, (0, 1, 0, 0, 0, 0), "0fafee03" + "fff6fffa" + ZERO * 10),
)
REZET_KEY = ("00:07:80:A7:FB:DF", "7353", "ff0522001007030503")
# Copies the ramp above, and the refills of an NGmatt and the left side of an NGM-LC.
REZET_COPY = "0fbfdb04" + ZERO * 6 + _RAMP
REZET_REFILL = (
    ("NGmatt", "two_sleepers", (-10, -6, 10, 30, 70, 127, 30, *(10,) * 5),
     (0, 0, 5, 22, 40, 80, 21, *(6,) * 5), "0f0f2800" + ZERO * 2 + "000a" + ZERO * 3 + "001e" + ZERO * 5),
    ("NGM-LC", "left", (15, 30, 0, 0, 0, 0, 70, 126, 0, 0, 0, 0),
     (9, 25, *(0,) * 10), "0f0f0f00000f" + ZERO * 11),
)
# NGmatt only: name, its type, side, mode byte, levels and frame.
NGMATT = (
    ("NGmatt", "NGmatt", "both", 0xAF, (2,) * 6, "0faf7800" + "000a" * 12),
    ("RZT-6V", "NGmatt", "both", 0xBF, (5,) * 6, "0fbff405" + "007f" * 12),
    ("WTC-00", "NGmatt", "left", 0xAF, (0,) * 6, "0fafce0b" + "fff6" * 2 + "fffa" * 4 + ZERO * 6),
    ("ERA-TP", "NGmatt", "right", 0xAF, (1,) * 6, "0fafe20b" + ZERO * 6 + "fffa" * 2 + "fffd" * 4),
    ("Other", "NGmatt", "left", 0xAF, (0, 2, 3, 3, 4, 5), "0faf0003fff6000a001e001e0046007f" + ZERO * 6),
    ("NGM-LC", "NGM-LC", "both", 0xAF, (2,) * 6, "0faf3c00" + ("000f" * 2 + ZERO * 4) * 2),
    *(
        (name, "NGM-WF", "left", 0xAF, (5,) * 6, "0faff402" + "007e" * 6 + ZERO * 6)
        for name in ("NGM-WF", "RZT-TP", "WTC-01", "WTC-02", "WTC-03")
    ),
)
NGMATT_REFILL_LC = "0f0f3c00" + ("000f" * 2 + ZERO * 4) * 2
NGMATT_BODY = ("ff04f500040146aa", "ff04f600040246aa")
NGMATT_CLOCK = ((1704067200, "0f0f7780009265"), (1798030800, "0f0f2bd0c52b6b"))
NGMATT_STORED = "ff0000000a001e0046007f00f6fffafffdff058000000f007e000a00"
# Status with byte 13 bit 5 clear, then set with a quality of the right and the left side.
NGMATT_STATUS = (
    ("0a0b0c0d0e0f10111213141531023f200f502c01", ("on", "off", "on", "off"), ("recording", "standby")),
    ("0a0a0a0a0a0a0a0a0a0a0a0a4272c0a1c0b3100e", ("off", "on", "off", "on"), ("recording", "standby")),
    ("0a0a0a0a0a0a0a0a0a0a0a0a512a3f100020100e", ("on", "off", "off", "off"), ("recording", "recording")),
)
NGMATT_VERSIONS = (
    ("200a45", ("2.0.10", "5.1")), ("110307", ("1.1.3", "7")), ("000008", ("0.0.8", "-")),
    ("3f0101", ("63.1.1", "-")), ("013100", ("0.1.49", "0")),
)
REZET_STATUS = "0a0a1e467f7f0a0a1e467f7f01220f000f003c00"
REZET_STORED = "ff000000f6fffaff0a001e0046007f00f6fffaff0a001e0046007f00"

STATUS = "0a0a1e1e467f00000505050501020f001f002c01"
STORED = "ff0000000a00f6ff8580" + "00" * 18

# Every level by type and side, for two sleepers. One sleeper differs only in the mode byte, BF.
MATRIX = {
    ("NGmatt", "left"): (
        "0fafce0bfff6fff6fffafffafffafffa000000000000000000000000",
        "0fafe20bfffafffafffdfffdfffdfffd000000000000000000000000",
        "0faf3c00000a000a000a000a000a000a000000000000000000000000",
        "0fafb400001e001e001e001e001e001e000000000000000000000000",
        "0fafa401004600460046004600460046000000000000000000000000",
        "0faffa02007f007f007f007f007f007f000000000000000000000000",
    ),
    ("NGmatt", "right"): (
        "0fafce0b000000000000000000000000fff6fff6fffafffafffafffa",
        "0fafe20b000000000000000000000000fffafffafffdfffdfffdfffd",
        "0faf3c00000000000000000000000000000a000a000a000a000a000a",
        "0fafb400000000000000000000000000001e001e001e001e001e001e",
        "0fafa401000000000000000000000000004600460046004600460046",
        "0faffa02000000000000000000000000007f007f007f007f007f007f",
    ),
    ("NGmatt", "both"): (
        "0faf9c17fff6fff6fffafffafffafffafff6fff6fffafffafffafffa",
        "0fafc417fffafffafffdfffdfffdfffdfffafffafffdfffdfffdfffd",
        "0faf7800000a000a000a000a000a000a000a000a000a000a000a000a",
        "0faf6801001e001e001e001e001e001e001e001e001e001e001e001e",
        "0faf4803004600460046004600460046004600460046004600460046",
        "0faff405007f007f007f007f007f007f007f007f007f007f007f007f",
    ),
    ("NGM-LC", "left"): (
        "0fafea03fff6fff60000000000000000000000000000000000000000",
        "0faff203fffafffa0000000000000000000000000000000000000000",
        "0faf1e00000f000f0000000000000000000000000000000000000000",
        "0faf3c00001e001e0000000000000000000000000000000000000000",
        "0faf8c00004600460000000000000000000000000000000000000000",
        "0faffc00007e007e0000000000000000000000000000000000000000",
    ),
    ("NGM-LC", "right"): (
        "0fafea03000000000000000000000000fff6fff60000000000000000",
        "0faff203000000000000000000000000fffafffa0000000000000000",
        "0faf1e00000000000000000000000000000f000f0000000000000000",
        "0faf3c00000000000000000000000000001e001e0000000000000000",
        "0faf8c00000000000000000000000000004600460000000000000000",
        "0faffc00000000000000000000000000007e007e0000000000000000",
    ),
    ("NGM-LC", "both"): (
        "0fafd407fff6fff60000000000000000fff6fff60000000000000000",
        "0fafe407fffafffa0000000000000000fffafffa0000000000000000",
        "0faf3c00000f000f0000000000000000000f000f0000000000000000",
        "0faf7800001e001e0000000000000000001e001e0000000000000000",
        "0faf1801004600460000000000000000004600460000000000000000",
        "0faff801007e007e0000000000000000007e007e0000000000000000",
    ),
    ("NGM-WF", "left"): (
        "0fafce0bfff6fff6fffafffafffafffa000000000000000000000000",
        "0fafe20bfffafffafffdfffdfffdfffd000000000000000000000000",
        "0faf5a00000f000f000f000f000f000f000000000000000000000000",
        "0fafb400001e001e001e001e001e001e000000000000000000000000",
        "0fafa401004600460046004600460046000000000000000000000000",
        "0faff402007e007e007e007e007e007e000000000000000000000000",
    ),
    ("NGM-WF", "right"): (
        "0fafce0b000000000000000000000000fff6fff6fffafffafffafffa",
        "0fafe20b000000000000000000000000fffafffafffdfffdfffdfffd",
        "0faf5a00000000000000000000000000000f000f000f000f000f000f",
        "0fafb400000000000000000000000000001e001e001e001e001e001e",
        "0fafa401000000000000000000000000004600460046004600460046",
        "0faff402000000000000000000000000007e007e007e007e007e007e",
    ),
    ("NGM-WF", "both"): (
        "0faf9c17fff6fff6fffafffafffafffafff6fff6fffafffafffafffa",
        "0fafc417fffafffafffdfffdfffdfffdfffafffafffdfffdfffdfffd",
        "0fafb400000f000f000f000f000f000f000f000f000f000f000f000f",
        "0faf6801001e001e001e001e001e001e001e001e001e001e001e001e",
        "0faf4803004600460046004600460046004600460046004600460046",
        "0fafe805007e007e007e007e007e007e007e007e007e007e007e007e",
    ),
}
# The same frames as NGmatt, by BlueTec's default type.
MATRIX |= {("wtc_x", side): MATRIX["NGmatt", side] for side in ("left", "right", "both")}
# Rezet gives these the tubes and levels of another type.
REZET_TYPES = {"NGM-WF": "NGmatt", "RZT-TP": "NGM-LC"}


def levels(app: str | None, model: str, side: str) -> tuple[str, ...]:
    """The app's six frames for one level on every zone of ``side``."""
    return MATRIX[REZET_TYPES.get(model, model) if app == "rezet" else model, side]
