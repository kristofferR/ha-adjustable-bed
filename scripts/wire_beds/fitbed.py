"""FitBed 1.5.9, from its frozen report. Readings and records are synthetic."""

from __future__ import annotations

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_beds.glamour import absent_controls
from scripts.wire_calls import Description, method, set_value, steps

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_IO = "0000ffe1-0000-1000-8000-00805f9b34fb"
# Frames that carry no sum, by their first three bytes.
_BARE = {
    "1e1007", "1e1010", "1e1013", "1e1014", "1e1015", "1e1016", "1e1017", "1e1021", "1e1022",
    "0e30b0", "0e30b1", "0e30b2", "0e30b3", "0e30ba", "0e30bb", "0e30bc", "0e30bd",
}
# 2026-12-22 21:05
_STAMP = (26 << 20 | 12 << 16 | 22 << 11 | 21 << 6 | 5).to_bytes(4, "big")
_ROW = b"".join((i * 257 & 0xFFFF).to_bytes(2, "big") for i in range(30))
_MODES = {"01": 1, "03": 2, "02": 3, "04": 4}


class FitBed:
    def __init__(self) -> None:
        self.modes = [4, 1]
        self.ready = False
        self.rows: set[int] = set()
        # The legs' limit: 1 firm, 2 soft, 0 neither.
        self.legs = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.ready = False
        elif action == "subscribe" and uuid == _IO and not self.ready:
            self.ready = True
        elif action == "write" and uuid == _IO and self.ready:
            self._checked(data)
            self.write(data, lambda text: notify(_IO, bytes.fromhex(text)))
        elif action != "before":
            raise ValueError("unexpected FitBed GATT operation")
        return b""

    def _checked(self, data: bytes) -> None:
        op = data[:3].hex()
        if op == "1e1043":
            ok = data.hex() == "1e104348000000a900"
        elif op == "1e1003":
            signed = [b - 256 if i in (5, 6) and b > 127 else b for i, b in enumerate(data[:7])]
            ok = len(data) == 9 and sum(signed) & 0xFFFF == int.from_bytes(data[-2:], "little")
        elif op == "1e1009":
            ok = len(data) in (20, 10) and data[-2] == sum(data[:-2]) & 255 and data[-1] == 0
        elif op == "0e30bb":
            ok = len(data) == 11 and data[-2:] == b"\0\0"
        elif op in _BARE or data[:4].hex() in ("1e100608", "1e1006ff"):
            ok = len(data) == 9 and data[-2:] == b"\0\0"
        else:
            size = 8 if op == "1e1008" else 9
            ok = len(data) == size and sum(data[:-2]) == int.from_bytes(data[-2:], "little")
        if not ok:
            raise ValueError("invalid FitBed frame")

    def write(self, data: bytes, notify) -> None:
        op, value, side = data[:3].hex(), data[3], data[6]
        halves = (0, 1) if side == 2 else (side,)
        if op.startswith("1e31") or op in ("1e1015", "1e1017", "1e1021", "0e30bb", "1e1022"):
            return
        if op == "1e1001":
            notify(f"1e10010{self.modes[0]}0{self.modes[1]}00000000")
        elif op == "1e1043":
            notify("1e1043010509000000")
        elif op == "1e3000":
            for half in halves:
                self.modes[half] = 4 if value else 5
        elif op == "1e3002" and data[4] != 0x33 or op in ("1e3001", "1e3003", "1e3004"):
            if op == "1e3002" and data[3] != 0x32:
                self.step(data, notify)
                return
            if op == "1e3003" and value == 1:
                return
            for half in halves:
                self.modes[half] = _MODES[op[4:]]
            notify(f"{op}00000000000000")
            if op in ("1e3001", "1e3004"):
                for moving in ("01", "00"):
                    notify(f"1e31{op[4:]}00{moving}000{side}0000")
            elif op == "1e3003":
                notify("1e310301010000000000")
                notify("1e310301000000000000")
        elif op == "1e3002":
            if data[3:5] == b"\x32\x33":
                for half in halves:
                    self.modes[half] = 3
                notify("1e300200000000000000")
            else:
                self.step(data, notify)
        elif op in ("1e1023", "1e1024"):
            notify(f"{op}01000000000000")
        elif op == "0e2001":
            notify("0e200101")
        elif op in ("1e1002", "1e1003", "1e1004", "1e1008"):
            notify(f"{op}01")
        elif op == "1e1009":
            self.rows.add(value & 15)
            if value & 15 == 5:
                notify("1e1009" + ("01" if self.rows == {1, 2, 3, 4, 5} else "00"))
                self.rows.clear()
        elif op == "1e1006":
            if value == 8:
                notify("1e100605")
            elif value in (0, 1, 2):
                for row in range(5):
                    notify(f"1e10061{row + 1}" + _ROW[row * 14 : row * 14 + 14].hex() + "0000")
        elif op == "1e1013":
            notify("1e101300")
        elif op == "1e1010":
            notify("1e1010000000")
        elif op == "1e1014":
            notify("1e1014000000")
            notify("1e1015000000")
        elif op == "1e1016":
            notify("1e1016000100" if value else "1e1016000000")
            if value:
                notify("1e1021010000")
                notify("1e1017000000")
        elif op == "1e1007":
            notify("1e1007" + "a1b2c3d4e5f6" * 2)
        elif op == "0e30bd":
            notify("0e30bd" + _STAMP.hex())
        elif op == "0e30b0":
            notify("0e30b0000400010002")
        elif op in ("0e30b1", "0e30b2"):
            notify(op + data[3:5].hex() + (_STAMP + b"\x85").hex() * 3)
        elif op == "0e30b3":
            notify(op + data[4:5].hex() + _STAMP.hex() + "00010002000300040100")
        elif op in ("0e30ba", "0e30bc"):
            notify(op)
        else:
            raise ValueError("unexpected FitBed command")

    def step(self, data: bytes, notify) -> None:
        """Moving, then the zones. One step takes the legs to that end."""
        notify("1e310266010000000000")
        notify("1e310266000000000000")
        if data[3] == 0x1E:
            notify("1e310200000100000000")
        else:
            self.legs = {0x20: 1, 0x21: 2}.get(data[3], self.legs)
            notify(f"1e310200{self.legs << 6:02x}0000000000")
        if data[4] & 0x0F == 3 and data[4] >> 4 < 3:
            notify("1e31032d280000000000")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe | None:
    if route.layout.get("services", {}).get(_SERVICE) != [_IO]:
        return None
    pressures = list(range(100, 130))
    extra: dict[str, Description] = {
        f"custom:{posture}": steps(
            method("set_power", True),
            method("set_mode", "custom"),
            set_value("select", "fitbed_posture", posture),
            *(
                method("step", key)
                for key in (
                    "head_down", "head_up", "back_up", "back_down", "legs_up", "legs_down"
                )
            ),
            method("recommend"),
            method("save_posture"),
        )
        for posture in ("back", "left_side", "right_side")
    }
    extra |= {
        "manual": steps(
            method("set_power", True),
            method("set_mode", "manual"),
            *(
                method("step", key)
                for key in ("legs_up", "legs_down", "head_down", "head_up", "back_up", "back_down")
            ),
            method("recommend"),
        ),
        "check:empty": method("self_check", load=False, proceed=False),
        "check:load": method("self_check", load=True, proceed=True),
        "profile": method(
            "operation",
            "send_profile",
            {
                "body": {"sex": "male", "height": 170, "weight": 60, "age": 25},
                "bedding": {
                    "pillow_height": "medium",
                    "pillow_firmness": "medium",
                    "mattress_feel": "medium",
                    "conditions": ["cervical_spondylosis"],
                    "shoulder_preference": "medium",
                    "waist_preference": "medium",
                    "leg_preference": "medium",
                },
                "clothing": {"shirt": "l", "trousers": 30},
            },
        ),
        "pressure:level": method("operation", "level", {}),
        **{
            f"pressure:{posture}": method("operation", "capture_pressure", {"posture": posture})
            for posture in ("back", "left_side", "right_side")
        },
        **{
            f"map:{posture}": method(
                "operation",
                "upload_pressure",
                {"posture": posture, "pressures": pressures, "levels": [10, 20]},
            )
            for posture in ("back", "left_side", "right_side")
        },
    }
    if route.entry_data.get("fitbed_extras"):
        extra["records:read"] = method("operation", "read_records", {})
        extra["records:erase"] = method("operation", "erase_records", {})
    return Recipe(
        FitBed(),
        finite=FiniteProbe(method("sync_clock"), 5, 3, cancel_only=True),
        extra=extra,
        first_command="select:fitbed_mode=custom",
    )
