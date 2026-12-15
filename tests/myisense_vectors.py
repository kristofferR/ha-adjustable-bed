"""Frozen myisense 5.0.3 base notifications and pump writes."""

STATUS = (
    ("a512347856bc9a06020052ea000300cccccccc", False),
    ("a512347856bc9a06020052ea000320cccccccc", None),
    ("a512347856bc9a06020052ea000300cc", False),
    ("a512347856bc9a06020052ea000320cc", True),
    ("a512347856bc9a06020052ea000300cccccccccccccccc", False),
    ("a512347856bc9a06020052ea000320cccccccccccccccc", None),
    ("a512347856bc9a06020052ea000300cccccccccc", False),
    ("a512347856bc9a06020052ea000320cccccccccc", True),
)
PRESSURES = (
    ("left", "95ae8e50-29af-47bc-aa34-55daac0202df", 10, "0a"),
    ("left", "95ae8e50-29af-47bc-aa34-55daac0202df", 55, "37"),
    ("left", "95ae8e50-29af-47bc-aa34-55daac0202df", 100, "64"),
    ("right", "ace41e3d-1e48-4fac-bcae-43d7e7d202df", 10, "0a"),
    ("right", "ace41e3d-1e48-4fac-bcae-43d7e7d202df", 55, "37"),
    ("right", "ace41e3d-1e48-4fac-bcae-43d7e7d202df", 100, "64"),
)
STOPS = (
    ("ff8b5e76-a610-4ccd-9e7e-354f72c902df", False, "01"),
    ("ff8b5e76-a610-4ccd-9e7e-354f72c902df", True, "ff"),
)
