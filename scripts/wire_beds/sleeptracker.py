"""Horizon 3.6.2, the frozen hello/auth and BLE status/control addenda.

The documented ActiveBreeze example seeds state. Use synthetic challenge,
token, timing and fragmentation, with no hardware position or timer claims.
"""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

import bcrypt

from . import FiniteProbe, Notify, Recipe, Route

HELLO = "4bc4783d-64a3-45b0-9a4a-06cb7713e32b"
CONFIG = "a5a25fb5-500f-436b-8d36-447bc5f30a29"
CONTROL = "3d91d13b-2310-43d1-b991-9e915b047653"
_MAC = "aabbccddeeff"
_STRENGTH = (0, 4, 6, 8)


def _reply(value: dict[str, Any]) -> list[bytes]:
    raw = json.dumps(value, separators=(",", ":")).encode()
    chunks = []
    for index, offset in enumerate(range(0, len(raw), 160)):
        part = raw[offset:offset + 160]
        header = len(part) | (index << 9)
        if not index:
            header |= 0x8000
        if offset + len(part) == len(raw):
            header |= 0x4000
        chunks.append(header.to_bytes(2, "little") + part)
    return chunks


class Sleeptracker:
    def __init__(self) -> None:
        self.link = 1
        self.subscribed: set[str] = set()
        self.request = bytearray()
        self.pending: dict[str, list[bytes]] = {}
        self.challenge = ""
        self.token: str | None = None
        self.ready = False
        self.snapshot: dict[str, Any] = {
            "side": 0, "massagePattern": 2,
            "head": {"massage": {"strength": 6}},
            "foot": {"massage": {"strength": 8}},
            "speakerSync": False, "safetyLightOn": True, "windDownMode": 1,
            "fan": {
                "leftIsHeating": False, "leftLevel": 3,
                "rightIsHeating": True, "rightLevel": 1,
            },
        }

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.link += 1
            self.token = None
            self.challenge = ""
            self.ready = False
            self.request.clear()
            self.pending.clear()
            self.subscribed.clear()
        if action == "subscribe":
            self.subscribed.add(uuid)
        if action == "read":
            if uuid == HELLO:
                if not self.subscribed.issuperset({HELLO, CONFIG, CONTROL}):
                    raise ValueError("hello requires all three subscriptions")
                self.challenge = f"demo-{self.link}"
                return _reply({"macAddress": _MAC, "authCode": self.challenge})[0]
            if uuid == "00002a26-0000-1000-8000-00805f9b34fb":
                return b""  # This synthetic processor reports no firmware revision.
            return self.pending[uuid].pop(0)
        if action != "write":
            return b""
        header = int.from_bytes(data[:2], "little")
        # The app sends sequence zero even when the request spans several writes.
        if not 0 < len(data) - 2 <= 500 or header & 0x3FFF != len(data) - 2:
            raise ValueError("bad length or sequence on Horizon request")
        if bool(header & 0x8000) == bool(self.request):
            raise ValueError("bad first bit on Horizon request")
        self.request.extend(data[2:])
        if not header & 0x4000:
            return b""
        request = json.loads(self.request)
        self.request.clear()
        if uuid == CONFIG:
            if not self.challenge:
                raise ValueError("authentication before hello")
            password = base64.b64decode(request["password"], validate=True)
            if (request["type"] != "authenticate" or request["clientId"] != "sleeptracker-android-tsi"
                    or not bcrypt.checkpw((_MAC.upper() + self.challenge).encode(), password)):
                raise ValueError("unexpected processor authentication")
            self.token = f"wire-{self.link}"
            response = {"details": {"token": self.token, "validUntil": 2000000000}}
        elif uuid == CONTROL:
            response = self._control(request)
        else:
            raise ValueError("unexpected Horizon channel")
        chunks = _reply(response)
        generation = self.link

        def send() -> None:
            if self.link == generation:
                self.pending[uuid] = chunks[1:]
                notify(uuid, chunks[0])

        if "movement" in request.get("request", {}):
            # Model an outstanding exchange during cancellation. An old
            # connection's queued reply cannot acknowledge the next command.
            asyncio.get_running_loop().call_later(0.100, send)
        else:
            send()
        return b""

    def _control(self, envelope: dict[str, Any]) -> dict[str, Any]:
        if not self.token:
            raise ValueError("control before authentication")
        if self.ready and envelope.get("command") == "light":
            self._light(envelope["params"]["operation"])
        elif envelope.get("authToken") != self.token:
            raise ValueError("missing or stale processor token")
        elif envelope.get("wsCommand") == "motor-status":
            if set(envelope) != {"authToken", "wsCommand"}:
                raise ValueError("status takes no selectors")
            self.ready = True
        elif not self.ready:
            raise ValueError("expected initial status")
        else:
            request = envelope["request"]
            verb = "motor-command"
            if "savePreset" in request:
                verb = "motor-control"
            elif "statement" in request:
                verb = "motor-animation"
            if envelope.get("wsCommand") != verb or len(request) != 1:
                raise ValueError("incorrect Horizon command envelope")
            if "movement" in request:
                move = request["movement"]
                if move["action"] not in {"up", "down", "stop"} or move["position"]["location"] not in {
                    "head", "foot", "lumbar",
                }:
                    raise ValueError("unknown Horizon axis movement")
                if move["action"] != "stop" and (move["ticks"] != 4 or move["waitForResponse"] is not False):
                    raise ValueError("invalid increments for Horizon movement")
                # No measured position in the remote status parser.
                return {"details": {"body": {}}}
            self._apply(request)
        return {"details": {"body": {
            "snapshots": [self.snapshot],
            "invariants": [{"type": "controller", "model": "ACTIVE_BREEZE_BIG", "version": 97}],
        }}}

    def _light(self, operation: str) -> None:
        self.snapshot["safetyLightOn"] = operation == "toggle" and not self.snapshot["safetyLightOn"]

    def _apply(self, request: dict[str, Any]) -> None:
        state = self.snapshot
        if "massage" in request:
            massage = request["massage"]
            if massage["action"] == "step":
                zone = state[massage["position"]["location"]]["massage"]
                zone["strength"] = _STRENGTH[(_STRENGTH.index(zone["strength"]) + 1) % 4]
            elif massage["action"] == "pattern":
                state["massagePattern"] = pattern = (state["massagePattern"] + 1) % 4
                if pattern in (0, 1):
                    for key in ("head", "foot"):
                        state[key]["massage"]["strength"] = 4 * pattern
        elif "stop" in request:
            state["massagePattern"] = state["windDownMode"] = 0
            for key in ("head", "foot"):
                state[key]["massage"]["strength"] = 0
        elif "fanControl" in request:
            fan = request["fanControl"]
            if fan["position"] != {"side": 0}:
                raise ValueError("climate targets use field names, not position.side")
            for side in ("left", "right"):
                if side + "Level" not in fan:
                    continue
                heat = fan[side + "IsHeating"]
                if fan[side + "Timer"] != (3600 if heat else 36000):
                    raise ValueError("incorrect Horizon fan timer")
                for suffix in ("IsHeating", "Level"):
                    state["fan"][side + suffix] = fan[side + suffix]
        elif "safetyLight" in request:
            self._light(request["safetyLight"]["action"])
        elif "windDown" in request:
            state["windDownMode"] = request["windDown"]["mode"]
        elif "speakerSync" in request:
            state["speakerSync"] = request["speakerSync"]["action"] == "on"
        elif not request.keys() & {"preset", "savePreset", "statement"}:
            raise ValueError("unknown Horizon request")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.entry_data.get("sleeptracker_restricted"):
        return None  # Only the authenticated session is modeled.
    move = {"entity": "cover", "key": "back", "action": "open"}
    return Recipe(Sleeptracker(), finite=FiniteProbe(move, 725, 435))
