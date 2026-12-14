"""Adjustable Sleep 2.0.37 and 2.0.29 JMC400, plus 2.0.37 LinOn.

The JMC400 transport, controls and parser follow the P1 tables in 2.0.37
and the P2 vectors in 2.0.29. The position query, little-endian axes and
travel limits use the hardware evidence in docs/beds/jmc.md. That guide
also documents the integration's zero timers, measured for massage only.
Initial pose, accessory mask, acceptance of a test PIN,
travel rates, report timing and link loss during a lift are synthetic.
Box 4 uses the report's single hardware slot. Its initial target and
stopping on loss of the simulated link are test conditions.

LinOn uses the 2.0.37 P2 vectors TV099–126 and TV133–134. The Svane Remote
1.8 report confirms the shared GATT roles but describes a different app.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, stop

BED_TYPES = ("jensen", "svane")


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


_JMC = _uuid("1234")
_CONTROL = _uuid("1111")
_HEAD, _FOOT, _LIGHT = map(_uuid, ("abcb", "c258", "d07b"))
_UP, _DOWN, _POSITION, _LAMP = map(_uuid, ("01ac", "bae9", "143d", "a8e0"))
_QUERY = bytes.fromhex("10ff00000000")
_CONFIG_REQUEST = bytes.fromhex("0a00000000")
# The app interprets the decimal spelling of the config byte as hex: 17 -> 0x17.
_CONFIG = bytes.fromhex("0a00110001")
_SLOT_CONFIG = bytes.fromhex("0a00400004")  # Adjustable Sleep 2.0.37, config parser example.


@dataclass
class _Motor:
    position: float
    flat: int
    raised: int
    target: float

    def advance(self, seconds: float) -> None:
        # Both synthetic axes take 20 seconds for a complete sweep.
        travel = abs(self.raised - self.flat) * seconds / 20
        self.position += max(-travel, min(travel, self.target - self.position))

    def steer(self, direction: int) -> None:
        self.target = {0: self.position, 1: self.raised, 2: self.flat}[direction]

    def seek(self, position: int) -> None:
        low, high = sorted((self.flat, self.raised))
        self.target = max(low, min(high, position))


class _JmcBed:
    # One 7 ms write and a 300 ms refresh wait precede the next delivery check.
    loss_deadline_ms = 307

    def __init__(
        self,
        pin: str,
        push_reports: bool,
        *,
        device_memory: bool = False,
        drop_startup_reports: bool = False,
    ) -> None:
        self.pin = bytes(int(digit) for digit in pin)
        self.push_reports = push_reports
        # Synthetic loss of just the warm-up and config responses on first connect.
        self.dropped = {_QUERY, _CONFIG_REQUEST} if drop_startup_reports else set()
        self.authenticated: bool | None = None
        self.subscribed = False
        self.lost_during_lift = False
        self.head = _Motor(30300, 30000, 30804, 30300)
        self.foot = _Motor(29800, 30000, 29369, 29800)
        self.updated_ms = 0
        self.movement = 0
        self.report_timer: asyncio.TimerHandle | None = None
        self.massage = (0, 0, 0)
        self.light = 0
        self.fan = 0
        self.slot = (30200, 29900) if device_memory else None

    def _advance(self, now_ms: int) -> None:
        seconds = (now_ms - self.updated_ms) / 1000
        self.head.advance(seconds)
        self.foot.advance(seconds)
        self.updated_ms = now_ms

    def _report(self, notify: Notify, *, query: bool = False) -> bool:
        moving = self.head.position != self.head.target or self.foot.position != self.foot.target
        position = round(self.head.position).to_bytes(2, "little")
        position += round(self.foot.position).to_bytes(2, "little")
        state = self.movement if moving else 0
        notify(_CONTROL, bytes((0x10, 0xFF if query else state)) + position)
        return moving

    def _push(self, now_ms: int, notify: Notify) -> None:
        self.report_timer = None
        self._advance(now_ms)
        if self._report(notify):
            self._schedule_report(now_ms, notify)

    def _schedule_report(self, now_ms: int, notify: Notify) -> None:
        if self.push_reports:
            self.report_timer = asyncio.get_running_loop().call_later(
                0.5,
                self._push,
                now_ms + 500,
                notify,
            )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self._advance(now_ms)
            self.lost_during_lift = self.movement == 1 and self.head.position < self.head.target
            self.head.steer(0)
            self.foot.steer(0)
            self.authenticated = None
            self.subscribed = False
            if self.report_timer is not None:
                self.report_timer.cancel()
                self.report_timer = None
            return b""
        if action == "subscribe" and uuid == _CONTROL:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _CONTROL or not data:
            raise ValueError(f"Unexpected JMC400 operation {action} on {uuid}")

        if data[0] == 0x1E:
            if len(data) != 5 or any(digit > 9 for digit in data[1:]):
                raise ValueError("JMC400 PIN must encode four decimal digits")
            if not self.subscribed:
                raise ValueError("JMC400 PIN requires the notification subscription")
            self.authenticated = data[1:] == self.pin
            notify(_CONTROL, bytes((0x1E, self.authenticated)))
        elif self.authenticated is None:
            raise ValueError("JMC400 command before PIN")
        elif not self.authenticated:
            # The rejection report is documented. Silence for later locked writes
            # is the receiver's synthetic policy.
            return b""
        elif data in self.dropped:
            self.dropped.remove(data)
        elif data == _CONFIG_REQUEST:
            notify(_CONTROL, _SLOT_CONFIG if self.slot is not None else _CONFIG)
        elif len(data) == 6 and data[0] == 0x10:
            self._move(data, now_ms, notify)
        elif len(data) == 6 and data[0] == 0x12 and max(data[1:4]) <= 10 and data[4:] == b"\0\0":
            self.massage = (data[1], data[2], data[3])
        elif data == bytes.fromhex("130200000032"):
            self.light = 0
        elif (
            len(data) == 6
            and data[:2] == b"\x13\x02"
            and 1 <= data[2] <= 10
            and data[3:] == b"\0\0\0"
        ):
            self.light = data[2]
        elif len(data) == 6 and data[0] == 0x14 and data[1] <= 10 and data[2:] == b"\0\0\0\x50":
            self.fan = data[1]
        else:
            raise ValueError(f"Unexpected JMC400 frame {data.hex()}")
        return b""

    def _move(self, data: bytes, now_ms: int, notify: Notify) -> None:
        self._advance(now_ms)
        if data == _QUERY:
            self._report(notify, query=True)
            return

        code, body = data[1], data[2:]
        if code == 0x40 and body == bytes(4) and self.slot is not None:
            self.slot = round(self.head.position), round(self.foot.position)
            return
        if code == 0x80 and body == bytes(4) and self.slot is not None:
            self.head.seek(self.slot[0])
            self.foot.seek(self.slot[1])
        elif code == 4:
            self.head.seek(int.from_bytes(body[:2], "little"))
            self.foot.seek(int.from_bytes(body[2:], "little"))
        elif code == 0x81 and body == bytes(4):
            self.head.steer(2)
            self.foot.steer(2)
        elif code & ~0x33 == 0 and body == bytes(4) and 3 not in (code & 3, code >> 4):
            self.head.steer(code & 3)
            self.foot.steer(code >> 4)
        else:
            raise ValueError(f"Unexpected JMC400 movement frame {data.hex()}")

        self.movement = code
        if self.report_timer is not None:
            self.report_timer.cancel()
            self.report_timer = None
        if self._report(notify):
            self._schedule_report(now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_during_lift
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after the first lift write, before the next held refresh."
        if (
            self.slot is not None
            and declared
            and name in {"massage_toggle", "massage_head_toggle", "massage_foot_toggle"}
            and (error, detail) == ("unsupported", "")
        ):
            return "The box 4 configuration reports neither massage motor (mask 0x64)."
        if (
            self.slot is None
            and declared
            and name == "memory_recall_1"
            and error == "ValueError"
            and detail == "Jensen memory slot 1 has not been saved yet"
        ):
            return "The first app-stored favourite starts empty. The plan recalls it again after saving."
        return None


class _LinonBed:
    def __init__(self) -> None:
        self.motion: dict[str, str] = {}
        self.light = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.motion.clear()
        elif action != "before":
            raise ValueError(f"Unexpected unqualified LinOn operation {action} on {uuid}")
        return b""

    def respond_gatt(
        self,
        action: str,
        service: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "write":
            if service in (_HEAD, _FOOT):
                if uuid in (_UP, _DOWN) and data == b"\x01":
                    self.motion[service] = "up" if uuid == _UP else "down"
                    return b""
                if uuid == _UP and data == b"\xff":
                    self.motion.pop(service, None)
                    return b""
                if uuid == _POSITION and data == b"\0":
                    self.motion[service] = "flat"
                    return b""
            elif service == _LIGHT and uuid == _LAMP and data in (b"\x01\0\0", b"\0\0\0"):
                self.light = bool(data[0])
                return b""
        raise ValueError(f"Unexpected LinOn {action} on {service}/{uuid}: {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    """Match the app route and GATT roles, independent of scenario labels."""
    services = route.layout.get("services", {})
    # Mixed directions distinguish the JMC400 flags and the two LinOn services.
    # Pass legs first to check that the wire still sends head before foot.
    combined = {
        "motion:head_up_foot_down": method("move_simultaneously", "legs", False, "back", True),
        "motion:head_down_foot_up": method("move_simultaneously", "legs", True, "back", False),
        "motion:both_down": method("move_simultaneously", "back", False, "legs", False),
    }
    if route.bed_type == "svane" and route.variant == "jensen_linon":
        if not (
            route.layout.get("service_scoped")
            and all(
                {_UP, _DOWN, _POSITION} <= set(services.get(axis, ())) for axis in (_HEAD, _FOOT)
            )
            and _LAMP in services.get(_LIGHT, ())
        ):
            return None
        return Recipe(_LinonBed(), renew=(1200, 800), stop_ms=1300, extra=combined)
    if route.bed_type != "jensen" or _CONTROL not in services.get(_JMC, ()):
        return None
    loss = route.receiver_options.get("drop_during_motion")
    drop_startup = route.receiver_options.get("drop_startup_reports", False)
    device_memory = route.receiver_options.get("device_memory", False)
    extra = {
        "motion:read_after_leases": method("read_positions"),
        "motion:read_at_rest": {**method("read_positions"), "before": {"wait_ms": 500}},
    }
    # Save three different poses before reconnecting so a slot mix-up changes the target.
    app_rebind = loss and not device_memory
    if app_rebind:
        extra["memory:save_2"] = method("program_memory", 2)
    extra["memory:recall_saved_1"] = method("preset_memory", 1)
    extra["memory:read_recalled_1"] = method("read_positions")
    extra["motion:prepare_interrupted_flat"] = method("set_motor_position", "back", 50)
    if app_rebind:
        extra["memory:save_3"] = method("program_memory", 3)
    if device_memory:
        extra["memory:replace_slot"] = method("program_memory", 1)
    extra["motion:interrupt_flat"] = stop(method("preset_flat"), scheduled=True, after_s=0.65)
    if app_rebind:
        extra["memory:save_4"] = method("program_memory", 4)
    if device_memory:
        extra["memory:recall_replaced"] = method("preset_memory", 1)
    extra["link:refresh_pin"] = method("async_refresh_auth")
    if loss:
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:recall"] = method("preset_memory", 1)
        extra.update(combined)
        if app_rebind:
            for slot in (2, 3, 4):
                extra[f"after_reconnect:recall_{slot}"] = method("preset_memory", slot)
    extra["link:unsubscribe"] = method("stop_notify")
    return Recipe(
        _JmcBed(
            route.receiver_options.get("pin", "3060"),
            route.receiver_options.get("push_reports", True),
            device_memory=device_memory,
            drop_startup_reports=drop_startup,
        ),
        connect=("async_discover_capabilities", "start_notify", "async_after_connect"),
        first_command="position_back_50" if drop_startup else None,
        renew=(1200, 800),
        stop_ms=1375,
        loss_after_ms=175 if loss else None,
        lease_setup=method("set_motor_position", "back", 50),
        extra=extra,
    )
