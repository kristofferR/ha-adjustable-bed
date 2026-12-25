"""CHEERS Smart Butler 2.0.3 (804), com.motion.rmtrelax.cheers, E1–E8.

The branded motor pages use P1 or P2 and the mattress uses P3. The fixed
P3 initializer comes from the mattress guide and the same app's frozen
vectors. GATT properties, delivery latency, link loss and which of the two
verified sleep replies arrives are synthetic. Android's native write type
is unconfirmed. The motor reply is diagnostic only. The report describes
1 and 2 as true. Its verifier exercises 2 and 4, leaving the disagreement
with Home Assistant on 3 unverified. No page reports travel, angles,
sides or a clock, and P3 has no parsed acknowledgement.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, steps

from . import Notify, Recipe, Route

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_MATTRESS = "0000fff0-0000-1000-8000-00805f9b34fb"
_OUTPUT = "0000fff3-0000-1000-8000-00805f9b34fb"
_QUERY = bytes.fromhex("0102011200000000")
_SLEEP = bytes.fromhex("0782011202000000")
_NO_SLEEP = bytes.fromhex("0782011204000000")
_HIGH_SAVES = {bytes.fromhex(f"ee020506{slot}000000c0") for slot in ("05", "06")}
_INITIALIZE = bytes.fromhex("41542b415554483d313233343536")
_P1 = {"9", "15", "32", "33", "45"}
_P2 = {"500", "725"}
_LIGHT = {"9", "32", "33", "45"}
_MOVEMENT_ERROR = (
    "Choose an available movement direction and a hold duration within the receiver’s limit."
)
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)


class Receiver:
    def __init__(self, model: str, drop: bool, sleep: bool) -> None:
        self.model = model
        self.drop = drop
        self.sleep = sleep
        self.mattress = model == "mattress"
        self.loss_deadline_ms = 200 if self.mattress else 407 if model in _P2 else 1207
        self.loss_write_count = 1 if self.mattress else 2
        self.subscribed = self.ready = self.lost_raise = False
        self.stop_at: int | None = None
        self.held: int | None = None
        self.last_refresh = 0
        self.recall_at: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            up = 2 if self.mattress else 1 if self.model in _P2 else 0x101
            self.lost_raise = self.drop and self.held == up
            self.subscribed = self.ready = False
            self.stop_at = self.held = None
        elif action == "subscribe":
            if self.mattress or self.subscribed or uuid != _RX:
                raise ValueError("unexpected Butler subscription")
            self.subscribed = True
        elif action == "before":
            if not self.ready:
                raise ValueError("missing Butler startup")
            if self.held is not None:
                raise ValueError("missing Butler release before next command")
            self.stop_at = None
        elif action != "write" or uuid != (_OUTPUT if self.mattress else _TX):
            raise ValueError("unexpected Butler GATT operation")
        elif not self.ready:
            if self.mattress:
                if data != _INITIALIZE:
                    raise ValueError("missing Butler mattress initializer")
            elif not self.subscribed or data != _QUERY:
                raise ValueError("expected Butler subscription then sleep query")
            else:
                notify(_RX, _SLEEP if self.sleep and not self.lost_raise else _NO_SLEEP)
            self.ready = True
        elif self.mattress:
            self._output(data)
        elif self.model in _P2:
            self._high(data, now_ms)
        elif not self._low(data, now_ms):
            raise ValueError(f"invalid Butler P1 frame {data.hex()}")
        return b""

    def _output(self, data: bytes) -> None:
        if self.held is not None:
            if data != (b"AT+IO2=1" if self.held == 2 else b"AT+IO3=1"):
                raise ValueError("wrong Butler mattress release")
            self.held = None
        elif data in (b"AT+IO2=0", b"AT+IO3=0"):
            self.held = 2 if data == b"AT+IO2=0" else 3
        else:
            raise ValueError("expected Butler mattress press")

    def _prepare(self, now_ms: int, delay: int) -> None:
        if self.stop_at is None or now_ms - self.stop_at < delay:
            raise ValueError("missing Butler preparatory STOP or dispatch delay")
        self.stop_at = None

    def _low(self, data: bytes, now_ms: int) -> bool:
        if len(data) != 8:
            return False
        # The builder counter can wrap or advance before a send is cancelled.
        pid = data[1]
        cid = int.from_bytes(data[2:4], "little")
        value = int.from_bytes(data[4:], "little")
        if (pid, cid, value) == (1, 1, 0):
            self.held = None
            self.stop_at = now_ms
            return True
        if self.held is not None:
            raise ValueError("expected Butler P1 global STOP")
        if pid == 3:
            return (
                self.model in _LIGHT and cid == 0x1101 and 10 <= value <= 6000 and value % 10 == 0
            )
        if pid != 1:
            return False
        if cid == 0x501:
            return self.model in _LIGHT and value >= 0xFFFFFF00
        if value:
            return False
        if cid in range(0x310, 0x31A, 2):
            return True  # Editor save, no preparatory motor STOP.
        self._prepare(now_ms, 1000)
        # Pad-down and Flat are indistinguishable on the wire (0111).
        # The capture tests verify the caller-specific release sequences.
        moves = {0x110} if self.model == "15" else {0x101, 0x102, 0x105, 0x106}
        if self.model == "9":
            moves.update((0x109, 0x10A))
        if cid in moves:
            self.held = cid
            return True
        if cid in (0x111, 0x301, 0x303) or cid in range(0x311, 0x31A, 2):
            return True
        if self.model == "15":
            return False
        if cid in (0x302, 0x500) or 0x200 <= cid <= 0x206:
            return True
        if cid in (0x123, 0x124):
            return self.model in {"32", "33", "45"}
        # On 32 the third branded rhythm selection falls through to CID zero.
        return self.model == "32" and cid in (0x601, 0x230, 0x231, 0)

    def _high(self, data: bytes, now_ms: int) -> None:
        if data in _HIGH_SAVES:
            if self.held is not None:
                raise ValueError("expected Butler P2 STOP before a save")
            return
        if len(data) != 9 or data[:3] != b"\xee\x01\x05" or data[-2:] != b"\x00\xc0":
            raise ValueError("invalid Butler P2 envelope")
        mask = int.from_bytes(data[3:7], "big")
        if mask == 0:
            self.held = None
            self.stop_at = now_ms
        elif self.held is not None:
            if mask != self.held or now_ms - self.last_refresh != 200:
                raise ValueError("expected identical Butler P2 refresh at 200 ms or STOP")
            self.last_refresh = now_ms
        elif mask in (1, 2, 4, 8) or self.model == "725" and mask in (16, 32):
            tap = (
                self.recall_at is not None and now_ms - self.recall_at < 45_000
                and (mask == 1 or self.model == "725" and mask == 16)
                and (self.stop_at is None or now_ms - self.stop_at < 200)
            )
            if not tap:
                self._prepare(now_ms, 200)
                self.recall_at = None
            self.held, self.last_refresh = mask, now_ms
        elif mask in (0x08000000, 0x10000, 0x40000) or (
            self.model == "725" and mask in (0x1000, 0x8000)
        ):
            self._prepare(now_ms, 1000)
            self.recall_at = now_ms
        else:
            raise ValueError(f"invalid Butler P2 mask {mask:#x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_raise
            and error == "BedNotConnectedError"
            and detail == _DISCONNECTED
        ):
            return "The connection dropped after the raise press and before its release."
        if declared or error != "ServiceValidationError":
            return None
        if (
            self.model in {"15", "mattress"}
            and name
            in {
                "head_up",
                "head_down",
                "back_up",
                "back_down",
                "legs_up",
                "legs_down",
                "feet_up",
                "feet_down",
            }
            and detail == _MOVEMENT_ERROR
        ):
            return "There is only a combined motor on this receiver."
        unsupported = {}
        if self.mattress:
            unsupported.update(
                preset_flat="flat",
                memory_recall_1="memory position",
                memory_program_1="save memory position",
            )
        if self.mattress or self.model == "500":
            unsupported.update(preset_anti_snore="anti_snore", preset_zero_g="zero_g")
        if self.model not in _LIGHT:
            unsupported.update(preset_tv="tv", lights_on="light", lights_off="light")
        if (
            name in unsupported
            and detail == f"Contract Test Bed does not support {unsupported[name]}."
        ):
            return "This control is absent on the selected Butler receiver."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if (
        route.bed_type != "cheers_smart_butler"
        or route.entry_data.get("bed_type") != route.bed_type
        or route.entry_data.get("cheers_smart_butler_receiver") != "AA:BB:CC:DD:EE:FF"
        or route.variant not in {None, "auto"}
        or route.entry_data.get("protocol_variant", "auto") != "auto"
        or not isinstance(model, str)
        or model not in _P1 | _P2 | {"mattress"}
    ):
        return None

    # Only the unambiguous catalog roles are represented. The mattress
    # capture uses the permitted FFF3-only layout, with no subscription.
    mattress = model == "mattress"
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if mattress:
        if services != {_MATTRESS: [_OUTPUT]} or props.get(_OUTPUT) != ["write-without-response"]:
            return None
    elif (
        services != {_SERVICE: [_TX, _RX]}
        or props.get(_TX) not in (["write"], ["write-without-response"])
        or props.get(_RX) not in (["notify"], ["indicate"])
        or route.layout.get("descriptors", {}).get(_RX) != [_CCCD]
    ):
        return None

    options = route.receiver_options
    drop = options.get("drop_during_raise") is True
    reply = options.get("sleep_reply", 2)
    if (
        set(options) - {"sleep_reply", "drop_during_raise"}
        or "sleep_reply" in options
        and (mattress or reply not in (2, 4))
        or "drop_during_raise" in options
        and (not drop or model == "15")
    ):
        return None
    bed = Receiver(model, drop, reply == 2)
    extra = {}
    if model in _P2:
        extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    if drop:
        axis = "all_motors" if mattress else "back"
        extra["fault:link_loss"] = cover(axis, "open")
        extra["after_reconnect:lower"] = cover(axis, "close")
    return Recipe(
        bed,
        renew=(1250, 750),
        observe_after_notify=() if mattress else ("sleep_capability_reported",),
        loss_after_ms=bed.loss_deadline_ms - 100 if drop else None,
        extra=extra,
    )
