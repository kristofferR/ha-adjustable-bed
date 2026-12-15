"""AMINACH Basic com.moteck.AminachBasic 1.02 (accepted A152, Dec 1) and
Platinum com.moteck.AMBA2 1.36 (A153), P1 motor tables and title parsers.

The GATT properties, local adapter availability, timing of the two title
values and link loss are synthetic. B2 only changes title art. Neither app
reads motor positions or key acknowledgements. Basic ends refresh on lift.
Only Platinum has the C1 keys, common release and special Memo interval.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route
from .moteck_tba5 import TX, Uart, has_uart

BED_TYPES = ("aminach", "aminach_basic")
_BASIC = (1, 2, 4, 8, 0x10, 0x20)
_PLATINUM = (0x74, 0x5D, 0x46, 0x2F, 0xA3, 0x8C)
_AXES = ("back_up", "back_down", "legs_up", "legs_down", "head_up", "head_down")
_TITLE_0 = bytes.fromhex("b2020000")


class Aminach(Uart):
    loss_deadline_ms = 340

    def __init__(self, motors: int, *, basic: bool, no_adapter: bool) -> None:
        keys = _BASIC if basic else _PLATINUM
        identity = bytes.fromhex("021122334455" if basic else "0123456789ab")
        super().__init__(None if no_adapter else identity, dict.fromkeys(keys[: 2 * motors], 170))
        self.controls = _AXES[: 2 * motors]
        self.pending: list[bytes] = []
        if not basic:
            self.group = 0xC1
            self.release = 0xFF
            self.intervals.update({0xBA: 170, 0xD1: 170, 0xE9: 90})
            self.controls = ("sleep", "light", "memo", *self.controls)

    def identified(self, notify: Notify) -> None:
        # At delivery Basic already parses indicators. Platinum waits for
        # completion of the reply write. Sample both again during control.
        notify(TX, _TITLE_0)
        self.pending = [
            bytes.fromhex("b202018100" if self.release is None else "b20201ff"),
            _TITLE_0,
        ]

    def pressed(self, key: int, now_ms: int, notify: Notify) -> None:
        if self.recognized and self.pending:
            notify(TX, self.pending.pop(0))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        action = name.replace("feet_", "legs_")
        if (
            not declared
            and action in _AXES
            and action not in self.controls
            and error == "ServiceValidationError"
            and detail
            == f'Contract Test Bed cannot hold "{action}". Choose one of: {", ".join(self.controls)}.'
        ):
            return "The selected motor count omits this axis."
        if self.release is not None and declared and self.lost_hold(0x5D, name, error, detail):
            return (
                "Platinum lost the link before its next refresh and cannot release on a new link."
            )
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None or not has_uart(route):
        return None
    # The unconfigured historical HA probe uses the harness's two motors.
    motors = route.entry_data.get("motor_count", 2)
    if type(motors) is not int or motors not in (1, 2, 3):
        return None
    basic = route.bed_type == "aminach_basic"
    diagnostics = ("recognized", "initiator_address_available", "title_indicator")
    if basic:
        diagnostics += ("address_request_received",)
    return Recipe(
        Aminach(motors, basic=basic, no_adapter=route.receiver_options.get("no_adapter", False)),
        startup=({"wait_ms": 10},),
        observe_after_notify=diagnostics,
        observe_after={"fault:link_loss": diagnostics},
        renew=(1200, 800),
        loss_after_ms=205,
        extra={
            "fault:link_loss": method("hold_control", "back_down", 1000),
            "after_reconnect:back": method("hold_control", "back_up", 500),
        },
    )
