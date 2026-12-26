"""LowRider 2.4 (7) P1-C002, frozen E06–E11.

The picker supplies a named peer. Service UUIDs and ATT properties are synthetic.
The direct control path has no startup bytes, replies, positions or clock fields.
"""

from scripts.wire_calls import method, set_value, steps

from . import Notify, Recipe, Route, gatt_properties

_WRITE = "0000c002-0000-1000-8000-00805f9b34fb"
_RELEASE = {
    "ab010101ba": "ab0101c1ba",
    "ab010102ba": "ab0101c2ba",
    "ab010103ba": "ab0101c2ba",
    "ab010104ba": "ab0101c2ba",
}
_CLICKS = {
    "ab010105ba",
    "ab010107ba",
    "ab010108ba",
    "ab010109ba",
    "ab01010eba",
    "ab010111ba",
    "ab010112ba",
    "ab010113ba",
}


class LowRiderBed:
    def __init__(self, service: str) -> None:
        self.service = service
        self.pending: str | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.service:
            raise ValueError("LowRider requires the last matching service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in {"before", "disconnect"}:
            if self.pending:
                raise ValueError("Missing LowRider directional release")
        elif action != "write" or uuid != _WRITE:
            raise ValueError("Unexpected LowRider operation")
        elif self.pending:
            if data.hex() != self.pending:
                raise ValueError("Expected one matching LowRider release, without refresh")
            self.pending = None
        elif data.hex() in _RELEASE:
            self.pending = _RELEASE[data.hex()]
        elif data.hex() not in _CLICKS:
            raise ValueError("Unknown LowRider click or press")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in ("memory_recall_1", "memory_program_1")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support memory presets."
        ):
            return "LowRider has four fixed presets and no memory slots."
        return None


def build(route: Route) -> Recipe | None:
    matches = [
        service
        for service, chars in route.layout.get("services", {}).items()
        if "ff02" in service and _WRITE in chars
    ]
    if (
        route.bed_type != "lowrider"
        or route.variant not in (None, "auto")
        or not matches
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, _WRITE)
        )
    ):
        return None
    return Recipe(
        LowRiderBed(matches[-1]),
        lease_control="head_up",
        renew=(1200, 800),
        # The shared number plan already covers the two endpoints.
        extra={
            **{
                f"number:massage_intensity={level}": set_value("number", "massage_intensity", level)
                for level in (1, 2)
            },
            "stop:running_zero_g": steps(method("preset_zero_g"), method("stop_all")),
        },
    )
