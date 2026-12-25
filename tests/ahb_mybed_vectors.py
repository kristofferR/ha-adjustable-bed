"""Frozen AHB MyBed 1.0.1 (2) frames and the reports its two parsers accept."""

# Name: key word, frame. The first group has a control in the app.
BASE = {
    "head_up": (0x1, "e5fe160100000005"),
    "head_down": (0x2, "e5fe160200000004"),
    "foot_up": (0x4, "e5fe160400000002"),
    "foot_down": (0x8, "e5fe1608000000fe"),
    "rest": (0x8000000, "e5fe1600000008fe"),
    "recline": (0x2000, "e5fe1600200000e6"),
    "relax": (0x4000, "e5fe1600400000c6"),
    "recover": (0x1000, "e5fe1600100000f6"),
    "head_massage_plus": (0x800, "e5fe1600080000fe"),
    "head_massage_minus": (0x800000, "e5fe160000800086"),
    "foot_massage_plus": (0x400, "e5fe160004000002"),
    "foot_massage_minus": (0x1000000, "e5fe160000000105"),
    "body_massage": (0x100, "e5fe160001000005"),
    "massage_timer": (0x200, "e5fe160002000004"),
}
# MotorStop is defined by the app and sent from its unlaunched test screen.
BASE_STOP = (0x0, "e5fe160000000006")
# These keys still have no controls.
BASE_UNSENT = {
    "anti_snore": (0x8000, "e5fe160080000086"),
    "reset": (0x8001000, "e5fe1600100008ee"),
    "aux": (0x20000, "e5fe160000020004"),
    "lamp": (0x40000, "e5fe160000040002"),
    "intensity_1": (0x80000, "e5fe1600000800fe"),
    "intensity_2": (0x100000, "e5fe1600001000f6"),
    "intensity_3": (0x200000, "e5fe1600002000e6"),
}
PUMP_STOP = {"left": b"SL9\n", "right": b"SR9\n"}
PUMP_FIRMNESS = {
    "left": tuple(
        b"SLb000 SLb002 SLb004 SLb006 SLb008 SLb010 SLb012 SLb014 SLb016 SLb018 SLb020 "
        b"SLb022 SLb024 SLb026 SLb028 SLb030 SLb032 SLb034 SLb036 SLb038 SLb040".split()
    ),
    "right": tuple(
        b"SRb000 SRb002 SRb004 SRb006 SRb008 SRb010 SRb012 SRb014 SRb016 SRb018 SRb020 "
        b"SRb022 SRb024 SRb026 SRb028 SRb030 SRb032 SRb034 SRb036 SRb038 SRb040".split()
    ),
}
# The app's unreachable pump test screen.
PUMP_UNSENT = (b"SL3\n", b"SL4\n")
# Head and foot count, head and foot level, timer, flags, timer choice, whole-body level.
BASE_STATUS = (
    ("00000034127806040210270000010200", (0x1234, 0x0678, 4, 2, 10000, 1, 2, 2)),
    # Counts above 0x8FFF and a timer choice of FF read as zero, and the average rounds down.
    ("0000000090ff8f00010000000002ff00", (0, 0x8FFF, 0, 1, 0, 2, 0, 0)),
)
