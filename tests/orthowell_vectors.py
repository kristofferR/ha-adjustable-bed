"""Frozen lines, replies and moves of Ortho-Well 2.0.151 and OrthoWell Smart 3.0.7.

The apps ship no sample replies. The ones here are built from their parsers.
"""

# Ortho-Well: L is the shoulder and R the pelvic zone.
ORTHO_WELL = {
    "stop_shoulder": b"SL2\n",
    "stop_pelvic": b"SR2\n",
    "end": b"S2\n",
    "raise_shoulder": b"SL3\n",
    "raise_pelvic": b"SR3\n",
    "lower_shoulder": b"SL4\n",
    "lower_pelvic": b"SR4\n",
}
ORTHO_WELL_TARGETS = {
    ("shoulder", 25): b"SLb025\n",
    ("pelvic", 0): b"SRb000\n",
    ("pelvic", 60): b"SRb060\n",
}
# Start pressures, action, and everything the app writes for it.
ORTHO_WELL_SEQUENCES = {
    "sleep": ((10, 10), b"SR2 SRb025 SL2 SLb025 S2"),
    # The pelvic zone is at its target already, so only its stop is sent.
    "day": ((25, 40), b"SR2 SL2 SLb040 S2"),
    "shoulder:33": ((20, 20), b"SL2 SLb033 S2"),
}
# Notification, pressures read from it, and whether the pump counts as moving.
ORTHO_WELL_REPORTS = (
    (b"EXxxx025yyy040zz00\n", {"left": 25, "right": 40}, False),
    (b"EXxxx007yyy060zz04", {"left": 7, "right": 60}, True),
    (b"EXxxx0-5yyy012zz01\n", {"right": 12}, True),
    (b"EXxxx025yyy040zz00\r\n", {"left": 25, "right": 40}, True),
    (b"EXxxx025yy", {"left": 25}, True),
    (b"S?xx25yy40", None, None),
)

# OrthoWell Smart: side, value, DG+ line, DG- line.
SMART_TARGETS = (
    ("left", 0, b"C>SETP>0>0\n", b"SLb000\n"),
    ("left", 9, b"C>SETP>0>9\n", b"SLb009\n"),
    ("left", 25, b"C>SETP>0>25\n", b"SLb025\n"),
    ("left", 60, b"C>SETP>0>60\n", b"SLb060\n"),
    ("right", 0, b"C>SETP>1>0\n", b"SRb000\n"),
    ("right", 9, b"C>SETP>1>9\n", b"SRb009\n"),
    ("right", 25, b"C>SETP>1>25\n", b"SRb025\n"),
    ("right", 60, b"C>SETP>1>60\n", b"SRb060\n"),
)
SMART_QUERIES = {
    "dg_plus": (b"C>TPCH>1\n", b"C>TPCH>0\n", b"R>SP\n"),
    "dg_minus": (b"SR2\n", b"SL2\n"),
}
# Start and goal, then the DG- lines that move there. DG+ takes the same steps.
SMART_MOVES = (
    ((40, 40), (20, 20), b"SLb035 SRb035 SLb030 SRb030 SLb025 SRb025 SLb020 SRb020"),
    ((12, 30), (25, 27), b"SLb017 SRb027 SLb025"),
    ((20, 20), (45, 20), b"SLb045"),
)
# Dialect, line, left, right, moving. None is a line the app ignores.
SMART_REPLIES = (
    ("dg_plus", "RET>SP>0000001419", (20, 25, False)),
    ("dg_plus", "RET>SP>000200283C>1", (40, 60, True)),
    ("dg_plus", "RET>SP>0004001414", (20, 20, False)),
    ("dg_plus", "EX0000200000250000", None),
    ("dg_minus", "EX0000200000250000", (20, 25, False)),
    ("dg_minus", "EX0000400000090001", (40, 9, True)),
    ("dg_minus", "RET>SP>0000001419", None),
)


def lines(text: bytes) -> list[bytes]:
    return [line + b"\n" for line in text.split()]
