"""Frozen lines of the BTvibro massage apps, without their CR LF.

Therapy BTvibro 1.8.1 (32), Keiko, Vida&Saúde and KenkoLight BTvibro 1.7.3 (30),
Eko'7 1.7.3 (30), mills power 1.5.5 (25), Photon BTvibro 1.4.1, and Perfect Spine,
Sol, Olpe, Beaumont, Relaxtek, Maca Desejo, Ciclo do Sono and Revigore BTvibro
1.9.0 (37). All send the same bytes for a control they show.
"""

SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE = "0000ffe1-0000-1000-8000-00805f9b34fb"

# Every control all apps show.
SHARED = {
    "massage": {True: "AT+A01", False: "AT+A00"},
    "automatic": {True: "AT+E01", False: "AT+E00"},
    "turbo": {True: "AT+P01", False: "AT+P00"},
    "sleep": {True: "AT+D01", False: "AT+D00"},
    "intensity": {1: "AT+B01", 2: "AT+B02", 9: "AT+B09", 10: "AT+B10"},
    "dynamic": {1: "AT+J01", 2: "AT+J02", 9: "AT+J09", 10: "AT+J10"},
    "program": {
        1: "AT+N01",
        9: "AT+N09",
        10: "AT+N10",
        99: "AT+N99",
        100: "AT+N100",
        999: "AT+N999",
        1000: "AT+N1000",
        2000: "AT+N2000",
    },
    "minutes": {
        5: "AT+Q05", 10: "AT+Q10", 15: "AT+Q15", 20: "AT+Q20", 25: "AT+Q25", 30: "AT+Q30",
        35: "AT+Q35", 40: "AT+Q40", 45: "AT+Q45", 50: "AT+Q50", 55: "AT+Q55", 60: "AT+Q60",
    },
}  # fmt: skip
# (left, right), right first on the wire.
SIDES = {
    (True, True): "AT+K11",
    (False, True): "AT+K10",
    (True, False): "AT+K01",
    (False, False): "AT+K00",
}
# (motors 1 and 2 at the upper body, motors 3 and 4 at the legs), motor 4 first.
MOTORS = {
    (True, True): "AT+C1111",
    (False, True): "AT+C1100",
    (True, False): "AT+C0011",
    (False, False): "AT+C0000",
}
QUANTUM = {
    "off": "AT+I00", "2": "AT+I01", "4": "AT+I02", "8": "AT+I03", "10": "AT+I04", "12": "AT+I05",
}  # fmt: skip
LIGHT = {
    "off": "AT+F00", "yellow": "AT+F01", "blue": "AT+F02", "white": "AT+F03", "gray": "AT+F04",
    "orange": "AT+F05", "brown": "AT+F06", "gold": "AT+F07", "pink": "AT+F08",
    "purple": "AT+F09", "turquoise": "AT+F10", "green": "AT+F11", "red": "AT+F12",
    "variable_1": "AT+F13", "variable_2": "AT+F14", "variable_3": "AT+F15", "variable_4": "AT+F16",
}  # fmt: skip
SOUND = {True: "AT+O01", False: "AT+O00"}
HEAT = {
    "off": "AT+T00", "5": "AT+T05", "10": "AT+T10", "15": "AT+T15", "20": "AT+T20",
    "25": "AT+T25", "30": "AT+T30", "35": "AT+T35", "40": "AT+T40", "45": "AT+T45",
    "50": "AT+T50", "55": "AT+T55", "60": "AT+T60", "65": "AT+T65", "70": "AT+T70",
    "75": "AT+T75", "80": "AT+T80", "85": "AT+T85", "90": "AT+T90",
}  # fmt: skip
HEAT_SIDE = {"both": "AT+U00", "right": "AT+U01", "left": "AT+U02"}
MOVES = {
    "back_up": "AT+U0001",
    "back_down": "AT+U0010",
    "back_legs_up": "AT+U0101",
    "back_legs_down": "AT+U1010",
    "legs_up": "AT+U0100",
    "legs_down": "AT+U1000",
}
STOP = "AT+U0000"
# (year, month, day, hour, minute) of the phone's local time.
CLOCK = {
    (2026, 12, 23, 8, 5): "AT+H080523122026",
    (2027, 1, 2, 23, 59): "AT+H235902012027",
}
# (on, hour, minute, days with Monday as 0).
ALARM = {
    (False, 8, 0, ()): "AT+G0008000000000",
    (True, 7, 30, (0, 1, 2, 3, 4)): "AT+G0107301111100",
    (True, 22, 45, (6,)): "AT+G0122450000001",
}

EXTRAS = {"quantum": QUANTUM, "light": LIGHT, "sound": SOUND, "heat": HEAT, "heat_side": HEAT_SIDE}
_HEATING = ("heat", "heat_side")
# What each app shows beyond the shared controls. The rest is in its code, but hidden.
APPS = {
    "auto": ("quantum", "light", "sound", *_HEATING, "moves"),
    "keiko": ("quantum", "light", "sound", *_HEATING),
    "vida_saude": ("quantum", "light", "sound", *_HEATING),
    "kenko": ("quantum", "light"),
    "mills": ("quantum", "light"),
    "photon": ("quantum",),
    "perfect_spine": ("quantum",),
    "sol": ("quantum",),
    "olpe": ("quantum",),
    "beaumont": (),
    "eko7": ("quantum", "light", "moves"),
    "relaxtek": ("quantum", "light", "sound", *_HEATING, "moves"),
    "maca_desejo": ("quantum", "light", "sound", *_HEATING, "moves"),
    "ciclo_do_sono": ("quantum", "light", "sound", *_HEATING, "moves"),
    "revigore": ("quantum",),
}
# Apps that name FFE1 in FFE0. The others use the first characteristic of the
# table that takes writes without response.
FIXED_WRITER = ("mills", "photon")


def line(text: str) -> bytes:
    return text.encode("ascii") + b"\r\n"


def lines(app: str) -> dict[str, bytes]:
    """Every line a user of ``app`` can send with its controls, by label."""
    tables = {
        **SHARED,
        "sides": SIDES,
        "motors": MOTORS,
        **{key: EXTRAS[key] for key in APPS[app] if key in EXTRAS},
    }
    if "moves" in APPS[app]:
        tables["moves"] = {**MOVES, "stop": STOP}
    return {
        f"{table}={value}": line(text)
        for table, rows in tables.items()
        for value, text in rows.items()
    }
