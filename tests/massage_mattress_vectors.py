"""Massage Mattress 1.0.1 (1), the twelve synthetic receive examples."""

from datetime import date

from custom_components.adjustable_bed.codec.massage_mattress import Day, Settings

ACTIVE = "aabbcc000000000000000402030259"
IDLE = "aabbcc000000000000000000000000"
VERSION = "aabbcc0000000100002101020a"
OFF = "aabbcc000000ff000010080303"
TWIST = "aabbcc000000ff000013080301"
IGNORED = "aabbcc000000ff000001"
HISTORY = "aabbcc00000001000020021b0102000100020003000400050006000701081b010300000000000000000000000000000001"
ONE_DAY = "aabbcc00000001000020011b010200010002000300040005000600070108"
FIRST = Day(date(2027, 1, 2), (1, 2, 3, 4, 5, 6, 7, 264))
SECOND = Day(date(2027, 1, 3), (0, 0, 0, 0, 0, 0, 0, 1))
REPORTS = (
    (ACTIVE, Settings(4, 2, 3, 601)),
    (IDLE, Settings(0, 0, 0, 0)),
    (VERSION, "v1.2.10"),
    (OFF, Settings(0, 0, 0)),
    (TWIST, Settings(8, 3, 1)),
    (IGNORED, None),
    ("aabbcc00000002", None),
    ("aabbcc0000000100002105", None),  # Do not invent two missing version components.
    (ONE_DAY, (FIRST,)),
    (HISTORY, (FIRST, SECOND)),
    ("aabbcc00000001000020021b010200010002000300040005000600070108", None),
    ("aabbcc00000001000020011b0102000100020003000400050006000701", None),
)
