"""HILDING ANDERS 1.0 (1), de.dewertokin.hildinganders, A105 E04–E13.

The app searches by characteristic across services. Its RX example is a
log-only slice. HA uses only the writer. The HILDING ANDERS guide in
docs/beds/okin-nframe.md gives the transport restrictions and coalesced
release. Service, ATT properties, backend and link loss are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route

_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)
_PROBES = {"preset_flat": "Flat", "memory_recall_1": "Memory", "memory_program_1": "Memory"}


class HildingAnders:
    loss_deadline_ms = 180  # Third 90 ms tick finds the original link gone.
    loss_write_count = 2

    def __init__(self, *, response: bool) -> None:
        self.response = response
        self.interrupted = False
        self.held = 0
        self.zeros_due = 0
        self.last_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.zeros_due:
                raise ValueError("incomplete HILDING ANDERS release before the next command")
        elif action == "disconnect":
            self.interrupted = self.response and self.held == 0x0A
            self.held = self.zeros_due = 0
        elif action == "write" and uuid == _TX:
            if len(data) != 8 or data[:3] != b"\xe5\xfe\x16" or sum(data) % 256 != 255:
                raise ValueError(f"invalid HILDING ANDERS frame {data.hex()}")
            mask = int.from_bytes(data[3:7])
            if mask not in {0, 1, 2, 4, 8, 0x0A}:
                raise ValueError(f"unknown HILDING ANDERS key {mask:x}")
            if mask:
                if self.zeros_due and (self.held != mask or now_ms - self.last_ms != 90):
                    raise ValueError("expected the same key at 90 ms or release")
                self.held = mask
                # HA combines the immediate zero and the zero-delay idle tick.
                self.zeros_due = 11
            else:
                if not self.zeros_due or (not self.held and now_ms - self.last_ms != 90):
                    raise ValueError("unexpected HILDING ANDERS neutral")
                self.held = 0
                self.zeros_due -= 1
            self.last_ms = now_ms
        else:
            raise ValueError(f"unexpected HILDING ANDERS {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.interrupted
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail == _DISCONNECTED
        ):
            return "The link dropped while the combined down key was held."
        if (
            not declared
            and name in _PROBES
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {_PROBES[name]}."
        ):
            return "A105 exposes a held both-down key, with no Flat preset or memory slots."
        return None


def build(route: Route) -> Recipe | None:
    confirmed = route.entry_data.get("hilding_anders_receiver_address")
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    modes = {"write", "write-without-response"}
    writers = modes.intersection(props.get(_TX, props.get("*", modes)))
    if (
        route.bed_type != "hilding_anders"
        or not isinstance(confirmed, str)
        or confirmed.strip().upper() != "AA:BB:CC:DD:EE:FF"
        or sum(chars.count(_TX) for chars in services.values()) != 1
        or len(writers) != 1
    ):
        return None
    bed = HildingAnders(response="write" in writers)
    if not bed.response:
        return Recipe(bed, lease_control="combined_down", renew=(1200, 800))
    return Recipe(
        bed,
        renew=(1200, 800),
        loss_after_ms=150,
        extra={
            "fault:link_loss": method("hold_control", "combined_down", 1000),
            "after_reconnect:lower_both": press("hilding_anders_lower_both"),
        },
    )
