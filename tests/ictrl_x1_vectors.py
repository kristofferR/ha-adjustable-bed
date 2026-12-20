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

# iCtrlK1 1.91 (1) and iCtrl B1 1.0 (1) use the same eight Home frames.
# Unlike the Home targets, these entry messages include the selector for 20.
B1_ENTRIES = {
    0: "0001",
    1: "ff0e001234ff00ff00",
    2: "ff0e001234ff005678",
    3: "ff0e0012345678ff00",
    4: "ff0e00123456789abc",
    10: "ff0e00ffffff00ff00",
    20: "ff0e00ffffff00ffff",
    30: "ff0e00ffffffffff00",
    40: "ff0e00ffffffffffff",
}
K1_MEMORIES = {
    1: ("010203040506", "ff0a81aafa0102030405063a"),
    2: ("123480ffabcd", "ff0a81aafa123480ffabcd62"),
    3: ("ff00807ffe01", "ff0a81aafaff00807ffe0122"),
    4: ("1122ff00ff00", "ff0a81aafa1122ff00ff0056"),
}
B1_MEMORIES = {
    1: ("0000ff00ff00", "ff0a81aafa0000ff00ff0023"),
    2: ("0000ff000000", "ff0a81aafa0000ff00000024"),
    3: ("00000000ff00", "ff0a81aafa00000000ff0024"),
    4: ("123456789abc", "ff0a81aafa123456789abc8f"),
}

# The first four K1 calls are separate routes to the same query. B1 has
# two editor entry points per slot. Preserve each app's own command order.
HOME_WRITES = {f"home_{n}": home for n, (_, _, home) in LAYOUTS.items() if home}
K1_WRITES = {
    "entry": QUERY, "settings": QUERY, "empty": QUERY, "edit": QUERY,
    "main_up": "ff0581aaf50121", "main_down": "ff0581aaf50222",
    "head_up": "ff0581aaf51030", "head_down": "ff0581aaf52040",
    "lumbar_up": "ff0581aaf50424", "lumbar_down": "ff0581aaf50828",
    "stop": STOP,
    **HOME_WRITES,
    **{f"recall_{n}": recall for n, (_, recall) in K1_MEMORIES.items()},
}
B1_WRITES = {
    "entry": QUERY, "open": "ff0581aaf50121", "close": "ff0581aaf50222", "stop": STOP,
    **HOME_WRITES,
    **{
        f"{action}_{n}": value
        for n, (_, recall) in B1_MEMORIES.items()
        for action, value in (("empty", QUERY), ("edit", QUERY), ("recall", recall))
    },
}
