"""Secret Motion Bed 1.0.2 (7), A71 GATT, INIT, HOLD, STOP, PRESET and MEM.

The app has notification predicates for readiness, STOP and preset busy.
Reply timing, missing echoes, contention and link loss are synthetic. A hold
tracks a submitted direction only. There is no measured position or receiver
alarm in this protocol.
"""

from __future__ import annotations

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, timed_move

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_INIT = bytes.fromhex("2a000005810901ffff00002225124b")
_STOP = bytes.fromhex("aa0000010200")
_FLAT = bytes.fromhex("2a000001030109")
_PRESETS = frozenset((_FLAT, bytes.fromhex("2a000001030105"), bytes.fromhex("2a000001030104")))
_DIRECTIONS = frozenset(bytes.fromhex(f"2a0000010104{mask:02x}000000") for mask in (1, 2, 4, 8))


class _SecretMotionBed:
    loss_write_count = 2
    loss_deadline_ms = 600

    def __init__(self, *, retry: bool, busy_flat: bool) -> None:
        self.retry = retry
        self.busy_flat = busy_flat
        self.subscribed_at: int | None = None
        self.init_retry_at: int | None = None
        self.busy_at: int | None = None
        self.stop_retry_at: int | None = None
        self.ready = False
        self.held: tuple[bytes, int] | None = None
        self.lost_while_held = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("Secret Motion Bed requires the selected UART service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        match action:
            case "subscribe" if uuid == _NOTIFY and self.subscribed_at is None:
                self.subscribed_at = now_ms
            case "disconnect":
                self.lost_while_held = self.held is not None
                self.subscribed_at = self.init_retry_at = self.busy_at = None
                self.stop_retry_at = None
                self.ready = False
                self.held = None
            case "before":
                # These are independent actions. A later STOP must not mask a
                # missing release from a previous gesture.
                if self.held is not None:
                    raise ValueError("Secret Motion Bed direction missing STOP")
                if self.stop_retry_at is not None:
                    raise ValueError("Secret Motion Bed missing STOP retry")
                self.busy_at = None
            case "write" if uuid == _WRITE:
                self._write(data, now_ms, notify)
            case _:
                raise ValueError(f"unexpected Secret Motion Bed GATT {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _INIT:
            if self.subscribed_at is None or now_ms < self.subscribed_at + 250 or self.ready:
                raise ValueError("Secret Motion Bed INIT outside its startup window")
            if self.retry and self.init_retry_at is None:
                self.init_retry_at = now_ms + 1500
                notify(_NOTIFY, bytes.fromhex("2a00000580"))
                return
            if self.init_retry_at is not None and now_ms < self.init_retry_at:
                raise ValueError("Secret Motion Bed INIT retried before 1500 ms")
            self.ready = True
            notify(_NOTIFY, bytes.fromhex("2a00000581"))
            return
        if not self.ready:
            raise ValueError("Secret Motion Bed control before INIT")
        if self.stop_retry_at is not None:
            if data != _STOP or now_ms != self.stop_retry_at:
                raise ValueError("Secret Motion Bed expects a STOP retry at 500 ms")
            self.stop_retry_at = None
            return
        if data == _STOP:
            self.held = None
            self.busy_at = None
            if self.retry:
                self.stop_retry_at = now_ms + 500
            else:
                notify(_NOTIFY, _STOP)
            return
        if self.held is not None:
            direction, previous = self.held
            if data != direction or now_ms - previous != 300:
                raise ValueError("unexpected Secret Motion Bed change before STOP")
        if data in _DIRECTIONS:
            self.held = (data, now_ms)
        elif data == _FLAT and self.busy_flat:
            if self.busy_at is None:
                self.busy_at = now_ms
                # A71 busy-unchecked-fields. No preset ID is decoded.
                notify(_NOTIFY, bytes.fromhex("2a40880103aa77"))
            else:
                if now_ms < self.busy_at + 700:
                    raise ValueError("Secret Motion Bed preset retried before 700 ms")
                # Even a second busy response must not start another retry.
                notify(_NOTIFY, bytes.fromhex("2a400001030109"))
        elif data not in _PRESETS:
            raise ValueError(f"unknown Secret Motion Bed frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.retry
            and self.lost_while_held
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The held direction lost its original UART link before the next refresh."
        if declared or error != "ServiceValidationError":
            return None
        if (
            name == "memory_recall_1"
            and detail == "Contract Test Bed does not support receiver memory presets."
        ):
            return "The app recalls phone-local M1 with Flat and timed moves."
        if (
            name == "memory_program_1"
            and detail == "Contract Test Bed does not support receiver memory programming."
        ):
            return "The app saves M1 as movement durations on the phone."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    chars = services.get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    descriptors = route.layout.get("descriptors", {}).get(_NOTIFY, ())
    if (
        route.bed_type != "secret_motionbed"
        or chars.count(_WRITE) != 1
        or chars.count(_NOTIFY) != 1
        or "write-without-response" not in props.get(_WRITE, default)
        or "notify" not in props.get(_NOTIFY, default)
        or descriptors.count(_CCCD) != 1
    ):
        return None
    if not route.layout.get("service_scoped") and any(
        _WRITE in others or _NOTIFY in others
        for service, others in services.items()
        if service != _SERVICE
    ):
        return None
    retry = route.receiver_options.get("retry") is True
    busy_flat = retry or route.receiver_options.get("busy_flat") is True
    extra = {}
    if retry:
        extra["fault:link_loss"] = timed_move("legs", True, 1500)
        extra["after_reconnect:preset"] = method("preset_zero_g")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        _SecretMotionBed(retry=retry, busy_flat=busy_flat),
        timed_lease=True,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=450 if retry else None,
    )
