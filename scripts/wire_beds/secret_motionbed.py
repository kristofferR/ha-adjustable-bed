"""Secret Motion Bed 1.0.2 (7), sealed report A71 (GATT, INIT, HOLD, STOP, PRESET).

The report proves the app's notification predicates. The modeled reply values
come from its synthetic vectors. Reply delivery uses the harness's write latency.
Motion and preset state track accepted commands; physical travel and completion
are unknown. The app schedules alarms locally and reports no receiver positions.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
INIT = bytes.fromhex("2a000005810901ffff00002225124b")
STOP = bytes.fromhex("aa0000010200")
_DIRECTIONS = {1: "back_up", 2: "back_down", 4: "legs_up", 8: "legs_down"}
_PRESETS = {4: "anti_snore", 5: "zero_g", 9: "flat"}


class SecretMotionBed:
    # The link drops during the app's 700 ms preset wait. The harness's
    # 7 ms write latency precedes that wait.
    loss_deadline_ms = 707

    def __init__(self, *, retry: bool = False) -> None:
        self.retry = retry
        self.subscribed_at: int | None = None
        self.init_retry_at: int | None = None
        self.flat_retry_at: int | None = None
        self.ready = False
        self.motion: str | None = None
        self.preset: str | None = None

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        match action:
            case "subscribe":
                if uuid != NOTIFY:
                    raise ValueError("Secret Motion Bed subscribes on UART TX")
                self.subscribed_at = now_ms
            case "disconnect":
                self.subscribed_at = self.init_retry_at = self.flat_retry_at = None
                self.ready = False
                self.motion = self.preset = None
            case "write":
                if uuid != WRITE:
                    raise ValueError("Secret Motion Bed writes on UART RX")
                self._write(data, now_ms, notify)
            case "read":
                raise ValueError("Secret Motion Bed has no characteristic reads")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == INIT:
            self._initialize(now_ms, notify)
            return
        if not self.ready:
            raise ValueError("Secret Motion Bed control before INIT")
        if data == STOP:
            self.motion = self.preset = None
            self.flat_retry_at = None
            if not self.retry:
                notify(NOTIFY, STOP)
        elif (len(data) == 10 and data[:6] == bytes.fromhex("2a0000010104")
              and data[7:] == b"\0\0\0" and data[6] in _DIRECTIONS):
            self.motion = _DIRECTIONS[data[6]]
            self.preset = None
            self.flat_retry_at = None
        elif len(data) == 7 and data[:6] == bytes.fromhex("2a0000010301") and data[6] in _PRESETS:
            self._select_preset(_PRESETS[data[6]], now_ms, notify)
        else:
            raise ValueError(f"Unknown Secret Motion Bed frame {data.hex()}")

    def _initialize(self, now_ms: int, notify: Notify) -> None:
        if self.subscribed_at is None or now_ms < self.subscribed_at + 250 or self.ready:
            raise ValueError("Secret Motion Bed INIT outside its startup window")
        if self.retry and self.init_retry_at is None:
            self.init_retry_at = now_ms + 1500
            notify(NOTIFY, bytes.fromhex("2a00000580"))  # A71 init-mismatch
            return
        if self.init_retry_at is not None and now_ms < self.init_retry_at:
            raise ValueError("Secret Motion Bed INIT retried before 1500 ms")
        self.ready = True
        notify(NOTIFY, bytes.fromhex("2a00000581"))  # A71 init-exact

    def _select_preset(self, preset: str, now_ms: int, notify: Notify) -> None:
        if self.retry and preset == "flat":
            if self.flat_retry_at is None:
                self.flat_retry_at = now_ms + 700
                # A71 busy-unchecked-fields. The unused bytes do not identify Flat.
                notify(NOTIFY, bytes.fromhex("2a40880103aa77"))
                return
            if now_ms < self.flat_retry_at:
                raise ValueError("Secret Motion Bed preset retried before 700 ms")
        self.motion = None
        self.preset = preset
        self.flat_retry_at = None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.retry and declared and name == "fault:link_loss" and error == "BedNotConnectedError"
            and detail == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "A71 LIFE and GATT: the lost UART session cannot submit the pending Flat retry."
        if declared or error != "ServiceValidationError":
            return None
        if name == "memory_recall_1" and detail == "Contract Test Bed does not support receiver memory presets.":
            return "A71 MEM and audit: the app recalls phone-local M1 with Flat and timed moves."
        if name == "memory_program_1" and detail == "Contract Test Bed does not support receiver memory programming.":
            return "A71 MEM and audit: saving M1 stores movement durations on the phone."
        return None


def build(route: Route) -> Recipe | None:
    if route.layout.get("services", {}).get(SERVICE) != [WRITE, NOTIFY]:
        return None
    retry = route.receiver_options.get("retry") is True
    extra = {
        "fault:link_loss": {"method": "preset_flat", "args": [], "kwargs": {}, "expect": "write"},
        "after_reconnect:preset": {"method": "preset_zero_g", "args": [], "kwargs": {}, "expect": "write"},
    } if retry else {}
    return Recipe(
        SecretMotionBed(retry=retry),
        timed_lease=True,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=100 if retry else None,
    )
