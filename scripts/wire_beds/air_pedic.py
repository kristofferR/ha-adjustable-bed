"""Air-Pedic Adjustable Air Bed 1.2.238, ANM, RAS and both base layouts.

The ``comfort_*`` and ``instant_*`` models follow Instant Comfort and Personal
Comfort 1.6.219: a two-port target in both value bytes, a port request that
names a side, and a base with a pillow motor and a stored pillow setting.

The pressures, travel duration, notify echoes and GATT properties are synthetic.
The bases never report motor positions. Neither pump has a held motor gesture.
"""

from __future__ import annotations

from scripts.wire_calls import method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_ANM = "0000ffe9-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_STATUS = "084103c2-3350-4fec-9900-84e468c702df"
_STOP = "ff8b5e76-a610-4ccd-9e7e-354f72c902df"
_READ = ("0638f1b8-f242-4c47-b5b1-a07623cc02df", "a3cded49-47e6-4d77-8e10-3e2c5d6602df")
_WRITE = ("ace41e3d-1e48-4fac-bcae-43d7e7d202df", "95ae8e50-29af-47bc-aa34-55daac0202df")
_XOR = "6af87926-dc79-412e-a3e0-5f85c2d55de2"
_SUFFIX = "-f324-29c3-38d1-85c0c2e86885"


class Receiver:
    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class Air(Receiver):
    def __init__(self, ports: int = 0, *, comfort: bool = False) -> None:
        self.ports = ports
        self.comfort = comfort
        self.pressures = [[25, 30], [35, 40]]
        self.reserved = 0
        self.busy = False
        self.target: tuple[int, int, int] | None = None
        self.subscriptions: list[str] = []

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscriptions.clear()
            return b""
        if action == "before":
            return b""
        if action == "subscribe":
            self.subscriptions.append(uuid)
            return b""
        if self.ports:
            if action != "write" or uuid != _ANM or self.subscriptions != [_NOTIFY, _ANM]:
                raise ValueError("Invalid ANM session")
            self.anm(data, notify)
            return b""
        if self.subscriptions != [*_READ[::-1], _STATUS]:
            raise ValueError("Invalid RAS session")
        if action == "read":
            if uuid == _STATUS:
                if self.target is not None:
                    side, middle, ends = self.target
                    if not self.busy:
                        self.busy = True
                        return bytes((0, 4 if side else 7))
                    self.pressures[side] = [middle, ends]
                    self.target = None
                    self.busy = False
                return bytes(2)
            if uuid in _READ:
                middle, ends = self.pressures[_READ.index(uuid)]
                return bytes((ends, middle, ends))
        elif action == "write":
            if uuid == _STOP and data == b"\x01":
                self.busy = False
                self.target = None
                return b""
            if (
                uuid in _WRITE
                and len(data) == 3
                and data[0] == data[2]
                and min(data) >= 10
                and max(data) <= 99
            ):
                self.target = (_WRITE.index(uuid), data[1], data[0])
                return b""
        raise ValueError("Invalid RAS operation")

    def anm(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) != 10
            or data[0] != 85
            or data[-1] != 170
            or sum(data[:8]) % 256 != data[8]
            or data[5:7] != bytes(2)
        ):
            raise ValueError("Invalid ANM envelope")
        ports, op, first, second = data[1:5]
        side = data[7]
        if op == 0x92:
            if (
                ports not in (self.ports, 2 if self.comfort else 4)
                or (side in (2, 3)) != self.comfort
            ):
                raise ValueError("Invalid ports request")
        elif ports != self.ports or side not in (2, 3):
            raise ValueError("Incorrect ANM pressure layout or side")

        def reply(code: int, values: bytes = bytes(4)) -> None:
            body = bytes((85, self.ports, code)) + values + bytes((side,))
            packet = body + bytes((sum(body) % 256, 170))
            notify(_NOTIFY, packet[:6])
            notify(_NOTIFY, packet[6:])

        if op in (0x92, 0x83, 0x69, 4) and (first or second):
            raise ValueError("Unexpected ANM target")
        if op == 0x83:
            if self.target is not None:
                selected, middle, ends = self.target
                if selected != side:
                    raise ValueError("Changed side during adjustment")
                self.pressures[side - 2] = [middle, ends]
                self.target = None
                reply(0x85)
            right, left = self.pressures
            reply(op, bytes((0, right[0], left[0], 0) if ports == 2 else (*right, *left)))
        elif op in (0x92, 0x69, 4):
            if op == 0x69:
                self.reserved = side
            elif op == 4:
                self.reserved = 0
                self.target = None
            reply(op)
        elif self.reserved == side and 10 <= second <= 50:
            if ports == 2:
                if first != (second if self.comfort else 0) or op != (
                    1 if second > self.pressures[side - 2][0] else 2
                ):
                    raise ValueError("Wrong two-port direction")
                self.target = (side, second, 0)
            elif op == 3 and 10 <= first <= 50:
                self.target = (side, first, second)
            else:
                raise ValueError("Invalid four-port target")
            self.reserved = 0
            reply(0x99)
        else:
            raise ValueError("Unreserved ANM target")


class Base(Receiver):
    def __init__(self, variant: str) -> None:
        self.variant = variant
        self.moving: str | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.moving:
            raise ValueError("Missing release")
        if action in ("before", "disconnect", "subscribe"):
            return b""
        if action != "write":
            raise ValueError("Unexpected base read")
        if self.variant == "reverie" and uuid == _XOR:
            if (
                len(data) not in (3, 4)
                or data[0] != 85
                or data[-1] != 85 ^ data[1] ^ (data[2] if len(data) == 4 else 0)
            ):
                raise ValueError("Invalid XOR")
            code = data[1]
            if code in (83, 84):
                if len(data) != 4 or data[2] > 10:
                    raise ValueError("Invalid massage level")
            elif len(data) != 3 or code not in (
                *range(1, 6),
                *range(17, 23),
                *range(33, 37),
                53,
                *range(65, 69),
                91,
                113,
                114,
                255,
            ):
                raise ValueError("Unexpected base key")
            if code in (1, 2, 3, 4):
                self.moving = uuid
            elif code == 255:
                self.moving = None
            notify(uuid, data)
        elif (
            self.variant != "reverie"
            and uuid.startswith("db8010")
            and uuid[8:] == _SUFFIX
            and (len(data) == 1 or uuid[6:8] == "e0")
        ):
            key = uuid[6:8]
            values = {
                "21": range(3),
                "22": range(3),
                "60": range(0, 101, 10),
                "61": range(0, 101, 10),
                "80": range(5),
                "a0": (0, 100),
                "d0": (*range(1, 8), *range(132, 136)),
            }
            if self.variant in ("rev_lumbar", "instant_base_pillow"):
                values["20"] = range(3)
            elif self.variant == "instant_base":
                values["20"] = (0,)
            if key == "e0" and self.variant.startswith("instant_"):
                if data != bytes((1, 10, self.variant == "instant_base_pillow", 0)):
                    raise ValueError("Unexpected pillow setting")
            elif data[0] not in values.get(key, ()):
                raise ValueError("Unexpected REV value or destination")
            if key in ("20", "21", "22"):
                if self.moving not in (None, uuid):
                    raise ValueError("Changed axis before release")
                self.moving = uuid if data[0] else None
            notify("db801040" + _SUFFIX, data)
        else:
            raise ValueError("Invalid base operation")
        return b""


def build(route: Route) -> Recipe | None:
    if route.variant in ("anm", "ras"):
        two = route.receiver_options.get("ports") == 2
        return Recipe(
            Air(**route.receiver_options),
            finite=FiniteProbe(method("set_pressures", "right", 29, None), 400, 200),
            extra={
                "both:left": method("set_pressures", "left", 22, None if two else 37),
                "both:right": method("set_pressures", "right", 33, None if two else 42),
                "right:stop": method("stop_all"),
                "right:refresh": method("async_refresh_diagnostics"),
            },
        )
    if route.variant in ("comfort_anm", "comfort_ras"):
        two = route.receiver_options.get("ports") == 2
        zones = {"middle": (22, 33)} if two else {"middle": (22, 33), "ends": (37, 42)}
        return Recipe(
            Air(**route.receiver_options, comfort=True),
            finite=FiniteProbe(method("set_pressures", "right", 29, None), 400, 200),
            extra={
                **{
                    f"{side}:{zone}": set_value("number", f"air_pedic_{side}_{zone}", levels[index])
                    for index, side in enumerate(("left", "right"))
                    for zone, levels in zones.items()
                },
                "right:stop": method("stop_all"),
                "right:refresh": method("async_refresh_diagnostics"),
            },
        )
    if route.variant in ("reverie", "rev", "rev_lumbar", "instant_base", "instant_base_pillow"):
        return Recipe(Base(route.variant), lease_control="head_up", renew=(1200, 800))
    return None
