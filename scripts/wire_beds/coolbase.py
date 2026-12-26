"""Cool Base 1.0.0 (com.keeson.coolbase, accepted repair 002), normal screen V01.

E07–E14 give the live GATT roles, literal trailers, 100 ms hold refreshes
and 28-byte icon fields. Stopping ends refreshes. The trailing query in
these HA gestures requests status. It has no proven motor or ACK semantics.
The name, properties, alternate handle, state transitions, reply timing,
invalid sample, silence and link loss are synthetic. No angle field is known.
"""

from __future__ import annotations

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _BT
_NOTIFY = "0000ffe4" + _BT
_QUERY = bytes.fromhex("e5fe160000000006")
_MOTORS = {
    bytes.fromhex(frame)
    for frame in ("e5fe160100000005", "e5fe160200000004", "e5fe160400000002", "e5fe1608000000fe")
}
_LIGHT = bytes.fromhex("e5fe160000020004")
_SYNC = bytes.fromhex("e5fe160000040002")
_LEVELS = {
    bytes.fromhex("e5fe1600004000c6"): 20,  # left fan
    bytes.fromhex("e5fe1600000040c6"): 21,  # right fan
    bytes.fromhex("e5fe160000000402"): 19,  # massage mode
}
# The app reads no corresponding field for head/foot massage, star or presets.
_TAPS = {
    bytes.fromhex(frame)
    for frame in (
        "e5fe160004000002",
        "e5fe1600080000fe",
        "e5fe160000010005",
        "e5fe1600400000c6",
        "e5fe1600100000f6",
        "e5fe1600000008fe",
        "e5fe160080000086",
    )
}
_UNKNOWN_LIGHT = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed "
    "reports it, then try again."
)


class CoolBase:
    loss_deadline_ms = 214

    def __init__(
        self,
        *,
        initially_off: bool = False,
        silent: bool = False,
        invalid_second_sample: bool = False,
        link_loss: bool = False,
    ) -> None:
        self.silent = silent
        self.link_loss = link_loss
        self.invalid_second_sample = invalid_second_sample
        self.subscribed = False
        self.samples = 0
        self.status = bytearray(28)
        if not initially_off:  # TV-parser-mixed
            self.status[13] = 0x40
            self.status[19:22] = b"\x02\x01\x03"
        self.motion: bytes | None = None
        self.interrupted: bytes | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if (service, uuid) not in {("0000ffe5" + _BT, _WRITE), ("0000ffe0" + _BT, _NOTIFY)}:
            raise ValueError("wrong Cool Base service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.interrupted, self.motion = self.motion, None
        elif action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
        elif action == "before":
            if self.motion is not None:
                raise ValueError("Cool Base gesture ended without its status query")
        elif action == "write" and uuid == _WRITE:
            if data == _QUERY:
                self.motion = None
                if self.subscribed and not self.silent:
                    self.samples += 1
                    reply = self.status.copy()
                    if self.invalid_second_sample and self.samples == 2:  # TV-parser-invalid
                        reply[13] = 0x80
                        reply[19:22] = b"\x04\xff\x04"
                    notify(_NOTIFY, bytes(reply))
            elif self.motion is not None and self.motion != data:
                raise ValueError("changed Cool Base control before the post-motion query")
            elif data in _MOTORS:
                self.motion = data
            elif data == _LIGHT:
                self.status[13] ^= 0x40
            elif data == _SYNC:
                self.status[21] = self.status[20]
            elif data in _LEVELS:
                offset = _LEVELS[data]
                self.status[offset] = (self.status[offset] + 1) % 4
            elif data not in _TAPS:
                raise ValueError(f"unknown Cool Base frame {data.hex()}")
        else:
            raise ValueError(f"unexpected Cool Base {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.link_loss
            and self.interrupted == bytes.fromhex("e5fe160100000005")
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The injected loss cuts off the head-up stream before the third refresh."
        if not declared and error == "ServiceValidationError":
            if name in {"memory_recall_1", "preset_lounge"} and detail == (
                "Contract Test Bed does not support memory preset 1."
            ):
                return "The star has no established memory meaning, and V01 has no lounge preset."
            if name == "memory_program_1" and detail == (
                "Contract Test Bed does not support saving memory presets."
            ):
                return "There is no memory programming action on the Cool Base screen."
        if (
            not declared
            and self.silent
            and self.subscribed
            and name in {"lights_on", "lights_off"}
            and error == "HomeAssistantError"
            and detail == _UNKNOWN_LIGHT
        ):
            return "With no status replies the light toggle cannot guarantee a requested state."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "coolbase"
        or route.variant is not None
        or _WRITE not in services.get("0000ffe5" + _BT, ())
        or _NOTIFY not in services.get("0000ffe0" + _BT, ())
        or not {"write", "write-without-response"}.intersection(props.get(_WRITE, ()))
        or "notify" not in props.get(_NOTIFY, ())
    ):
        return None
    bed = CoolBase(**route.receiver_options)
    extra = {}
    if route.receiver_options.get("initially_off"):
        extra["light:on_after_off"] = method("lights_on")
    if bed.link_loss:
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:light"] = method("lights_on")
    extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=155 if bed.link_loss else None)
