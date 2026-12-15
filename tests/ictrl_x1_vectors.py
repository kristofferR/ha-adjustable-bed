"""iCtrl X1 1.91 (8) writes and synthetic entry notifications, independent of the codec."""

QUERY = "ff0381cc4d"
STOP = "ff0581aaf50020"
DIRECTIONS = {
    "back_up": "ff0581aaf50121",
    "back_down": "ff0581aaf50222",
    "head_up": "ff0581aaf51030",
    "head_down": "ff0581aaf52040",
    "lumbar_up": "ff0581aaf50424",
    "lumbar_down": "ff0581aaf50828",
}
# Entry reply, available controls, Home write (absent on the initial fallback).
LAYOUTS: dict[int, tuple[str, tuple[str, ...], str | None]] = {
    0: ("0001", ("back", "head", "lumbar"), None),
    1: ("000e001234ff00ff00", ("back",), "ff0a81aafa0000ff00ff0023"),
    2: ("000e0001feff008080", ("back", "head"), "ff0a81aafa0000ff00000024"),
    3: ("000e00abcd00feff00", ("back", "lumbar"), "ff0a81aafa00000000ff0024"),
    4: ("000e00123456789abc", ("back", "head", "lumbar"), "ff0a81aafa00000000000025"),
    10: ("000e00ffffff00ff00", ("back",), "ff0a81aafaffffff00ff0021"),
    20: ("000e00ffffff00ffff", ("back", "head"), "ff0a81aafaffffff000fff30"),
    30: ("000e00ffffffffff00", ("back", "lumbar"), "ff0a81aafaffffffffff0020"),
    40: ("000e00ffffffffffff", ("back", "head", "lumbar"), "ff0a81aafaffffffffffff1f"),
}
MEMORIES = {
    1: ("1234ff00ff00", "ff0a81aafa1234ff00ff0069"),
    2: ("01feff008080", "ff0a81aafa01feff00808023"),
    3: ("abcd00feff00", "ff0a81aafaabcd00feff009a"),
    4: ("123456789abc", "ff0a81aafa123456789abc8f"),
}
