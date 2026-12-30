"""Independent Sleep Assist Pro 1.2.0 receivers and P3 sleep settings."""

from __future__ import annotations

import asyncio
import json

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route
from ._keeson_frames import checked, key_word
from ._keeson_rejections import rejection

_MOTOR = {
    1: (0, 1), 2: (0, -1), 4: (1, 1), 8: (1, -1),
    16: (2, 1), 32: (2, -1), 64: (3, 1), 128: (3, -1),
}
_QUERY = "AA00030002XXXX"
_STOP = "AA050300040000"
_PRESET_FIRMWARE_ELIGIBLE = bytes.fromhex("8b00000218000001050205")
_PRESET_FIRMWARE_BELOW_MINIMUM = bytes.fromhex("8b00000217000001050205")
_ABSENT_LIGHTING_PROBES = {
    f"{axis}_{direction}"
    for axis in ("neck", "pillow", "hip", "bed_height") for direction in ("up", "down", "stop")
} | {"preset_anti_snore", "preset_tv", "massage_toggle", "massage_off"}


def lighting_probe_refusal(name: str, error: str, *, declared: bool) -> str | None:
    if not declared and error == "unsupported" and name in _ABSENT_LIGHTING_PROBES:
        return "The selected remote has no generic control for this probe"
    return None


class P3SleepSettings:
    def __init__(self, report_configuration: bool, *, preset_firmware_transition: bool = False) -> None:
        self.report_configuration = report_configuration
        self.preset_firmware_transition = preset_firmware_transition
        self.preset_firmware_dropped = False
        self.recording_mode = 2 if report_configuration else 0
        self.position = [36, 24, 20, 10]
        self.configuration_pending = False
        self.capacity_prefix = False
        self.alarm_prefix = b""
        self.lamp = False

    def lamp_report(self) -> bytes:
        frame = bytearray.fromhex("ddee0f01000000000000000000000000000000")
        frame[14] = 0x40 if self.lamp else 0
        return bytes(frame)

    def subscribe(self, rx: str, notify: Notify) -> None:
        if self.report_configuration:
            notify(rx, bytes.fromhex("8d14021a004433221188776655bbaa9988ffeeddcc00"))
        if self.preset_firmware_transition:
            notify(rx, _PRESET_FIRMWARE_ELIGIBLE)

    def before(self, rx: str, notify: Notify) -> None:
        if self.preset_firmware_dropped:
            self.preset_firmware_dropped = False
            notify(rx, _PRESET_FIRMWARE_ELIGIBLE)
        if self.configuration_pending:
            self.configuration_pending = False
            # A later passive report, independent of the gain submission.
            notify(rx, bytes.fromhex("8d14021b1b1433221188776655bbaa9988ffeeddcc00"))

    def motion(self, key: int, rx: str, notify: Notify) -> None:
        if key in _MOTOR:
            axis, step = _MOTOR[key]
            self.position[axis] = max(0, min(100, self.position[axis] + step * 3))
        elif key == 0x08000000:
            self.position = [0, 0, 0, 0]
        elif key == 0x8000 and self.preset_firmware_transition:
            self.preset_firmware_dropped = True
            notify(rx, _PRESET_FIRMWARE_BELOW_MINIMUM)

    def write(self, data: bytes, rx: str, notify: Notify) -> bool:
        if data == b"610473653D3F46":
            notify(rx, bytes((0x90, 5, 0x61, 0x65, 0x3D, self.recording_mode, 0)))
        elif data in (b"600473653D0086", b"600473653D0185"):
            self.recording_mode = int(data[11:12])
            if self.recording_mode == 0 and not self.report_configuration:
                # Simulate the first unsolicited configuration while Off readback is pending.
                asyncio.get_running_loop().call_later(
                    0.05, notify, rx, bytes.fromhex("8d140200474433221188776655bbaa9988ffeeddcc00"),
                )
        elif self.report_configuration and data == b"75041B001B0050":
            self.configuration_pending = True
        elif self.report_configuration and data == b"741311223344556677888899AABBCCDDEEFFF8":
            # A successful submission produces no acknowledgement in this simulation.
            pass
        elif len(data) == 13 and data.startswith((b"\xaa\x05\x01\x09\x00", b"\xaa\x01\x00\x09\x00\x21")):
            if data[-1] != 0x55 or not checked(data[1:-1]):
                raise ValueError("invalid Sleep Assist setup or dimmer write")
        elif data == b"AA0100090022E0F7FF1F":
            self.capacity_prefix = True
        elif self.capacity_prefix and data == b"01DD55":
            self.capacity_prefix = False
        elif self.alarm_prefix:
            frame, self.alarm_prefix = self.alarm_prefix + data, b""
            if len(frame) != 26 or not checked(bytes.fromhex(frame.decode("ascii"))):
                raise ValueError("invalid extended Sleep Assist alarm")
        elif len(data) == 20 and data.startswith(b"7B09"):
            self.alarm_prefix = data
        elif data == bytes.fromhex("aa01000901210000020000d155"):
            pass
        else:
            return False
        return True


class SleepAssistReceiver:
    def __init__(self, route: Route, carrier: str) -> None:
        self.carrier = carrier
        self.route_lamp_on = bool(route.receiver_options.get("catalog_rgb"))
        self.device_id = route.entry_data["ble_device_name"]
        self.realtime = route.receiver_options.get("realtime")
        model = route.entry_data.get("sleep_assist_pro_model")
        self.axes = {
            "64": {"head", "feet", "lumbar"}, "69": {"head"}, "73": {"head", "feet", "side_b"},
            "74": {"head", "feet"}, "75": {"head", "feet"}, "76": {"head", "feet", "lumbar"},
        }.get(model, set(route.entry_data.get("sleep_assist_pro_controls", ())))
        ((self.tx, self.rx),) = route.layout["services"].values()
        self.json_chunks = bytearray()
        self.position = [36, 24, 20, 10]
        self.lamp = False
        self.timer = 600

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("subscribe", "unsubscribe") and uuid != self.rx:
            raise ValueError(f"unexpected Sleep Assist subscription: {uuid}")
        if action == "before":
            self.json_chunks.clear()
        if action in ("before", "subscribe") and self.route_lamp_on:
            self.lamp = True
            self._report(notify)
        if action == "subscribe" and self.carrier == "p4":
            # The app logs P4 indications without decoding a status format.
            notify(self.rx, b"{}")
        if action == "subscribe" and self.realtime == "single":
            notify(self.rx, b'{"data":{"heart":61,"breath":14,')
            notify(self.rx, b'"status":[0,1,2]}}')
        if action == "subscribe" and self.realtime == "split":
            notify(
                self.rx,
                b'{"id":"KSSLBED03-LAB","data":{"heart":44,"breath":8,"status":[0,1,2]}}'
                b'{"id":"KSSLBED06-LAB","data":{"heart":52,"breath":9,"status":[2]}}',
            )
        if action == "write":
            if uuid != self.tx:
                raise ValueError(f"unexpected Sleep Assist write: {uuid}")
            if self.carrier in ("p4", "p5"):
                self._json_write(data, notify)
            elif self.carrier == "p2" and data == b"\x00\xb0":
                self._report(notify)
            elif len(data) == 11 and data.startswith(bytes.fromhex("090a0002000001")) and data[-1] == 0:
                if not self.lamp:
                    raise ValueError("RGB requires a lamp-on report")
            elif len(data) == 13 and data.startswith(b"\xaa\x05\x01\x09\x00"):
                if self.tx != "6e400002-b5a3-f393-e0a9-e50e24dcca9e" or not checked(data[1:-1]) or data[-1] != 0x55:
                    raise ValueError("invalid Sleep Assist movement settings")
            elif data == b"600473653D0185" and self.tx == "6e400002-b5a3-f393-e0a9-e50e24dcca9e":
                pass
            else:
                word = key_word("e6side" if self.carrier == "p1" else "p2", data)
                if word is None or self.carrier == "p1" and data[7]:
                    raise ValueError(f"unexpected Sleep Assist key: {data.hex()}")
                self._apply(word)
                if word == 0:
                    self._report(notify)
        return b""

    def _json_write(self, data: bytes, notify: Notify) -> None:
        if not 1 <= len(data) <= 20:
            raise ValueError("invalid Sleep Assist split length")
        self.json_chunks.extend(data)
        if not self.json_chunks.endswith(b"}"):
            return
        envelope = json.loads(self.json_chunks)
        self.json_chunks.clear()
        if self.carrier == "p4" and "code" in envelope:
            body = envelope["cmd"]
            word = int(body["key"], 16)
            mode = {"key": f"{word:08x}", "km": 1}
            if word in _MOTOR or word in (0x50, 0xA0):
                mode.update(keykt=1, km=5)
            elif word:
                mode.update(ctrm=1, km=6 if word in (0x40000000, 0x80000000) else 1)
            if envelope != {"cmd": mode, "code": 2, "dvid": self.device_id}:
                raise ValueError("invalid Sleep Assist P4 key")
            self._apply(word)
            return
        command = envelope["cmd"]
        if (
            envelope.get("id") != self.device_id or envelope.get("type") != 12
            or type(envelope.get("ts")) is not int
            or set(envelope) != {"cmd", "id", "ts", "type"}
        ):
            raise ValueError("invalid Sleep Assist hex envelope")
        if command == _QUERY:
            if self.carrier == "p5":
                self._report(notify)
            return
        if self.carrier != "p5":
            raise ValueError("unexpected Sleep Assist P4 hex command")
        if command != _STOP:
            raw = bytes.fromhex(command)
            if (
                not raw.startswith(b"\xaa\x01\x08\x05\x01") or len(raw) != 12
                or raw[9] or not checked(raw[3:11]) or not checked(raw)
                or command != raw.hex().upper()
            ):
                raise ValueError("invalid Sleep Assist P5 key")
            self._apply(int.from_bytes(raw[5:9], "little"))

    def _apply(self, word: int) -> None:
        if word in _MOTOR:
            axis, direction = _MOTOR[word]
            self.position[axis] = max(0, min(self.position[axis] + direction * 3, 100))
        elif word == 0x08000000:
            self.position = [0, 0, 0, 0]
        elif word == 0x20000:
            self.lamp = not self.lamp
        elif word == 0x200:
            self.timer = (self.timer + 600) % 2400

    def _report(self, notify: Notify) -> None:
        # The ordinary remote reports lamp and timer, with no motor-position payload.
        if self.carrier == "p5":
            payload = bytearray(18)
            payload[11] = self.lamp
            payload[14:18] = (self.timer * 100).to_bytes(4, "little")
            notify(self.rx, json.dumps({"data_hex": payload.hex()}, separators=(",", ":")).encode())
        else:
            payload = bytearray.fromhex("a50b0f000000000000000000000000000000")
            payload[3:5] = self.timer.to_bytes(2, "big")
            payload[12] = self.lamp
            notify(self.rx, bytes(payload))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.route_lamp_on and (reason := lighting_probe_refusal(name, error, declared=declared)):
            return reason
        if (
            not declared
            and error == "ServiceValidationError"
            and detail == "This control is unavailable for the selected Sleep Assist Pro bed."
        ):
            if name == "sync_clock":
                return "Only the P3 route has the local clock writer"
            if self.axes == {"head"} and name in {
                "legs_up", "legs_down", "feet_up", "feet_down", "preset_zero_g",
            }:
                return "The ErgoBalance 100 remote offers head movement and Flat"
        return rejection(
            "sleep_assist_pro", self.carrier, name, error, detail, declared=declared,
            acknowledged_write_missing=False,
        )


def recipe(route: Route, carrier: str) -> Recipe:
    extra = {"stop:running_flat": steps(method("preset_flat"), method("stop_all"))}
    if route.receiver_options.get("catalog_rgb"):
        extra["catalog:set_rgb"] = method("set_light_color", {"tuple": [12, 34, 56]})
    if route.receiver_options.get("catalog_motion"):
        extra["catalog:apply_model_motion"] = method("apply_motion_setup", None, enable_recording=True)
    return Recipe(
        SleepAssistReceiver(route, carrier),
        extra=extra,
        lease_control=route.receiver_options.get("lease_control", "head_up"),
        renew=(1400, 900),
    )
