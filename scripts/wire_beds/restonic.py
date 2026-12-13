"""Restonic 1.0.1 (okin.bedding.restonic), arm64 E-GATT/E-UI/E-HOLD.

The command literals are from frozen_frames.json. E-P15/E-P24's synthetic
parser vectors arrive as unsolicited reports at subscription. The source
leaves measured position and firmware-side memory programming unverified.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_TRANSPORTS = {
    "box15": ("0000ffe5" + _BT, "0000ffe9" + _BT, "0000ffe0" + _BT, "0000ffe4" + _BT),
    "box1220": ("00001000" + _BT, "00001001" + _BT, "00001000" + _BT, "00001002" + _BT),
    "box24": ("6e400001" + _UART, "6e400002" + _UART, "6e400001" + _UART, "6e400003" + _UART),
}
# Columns are P1 / P2 / P3. P2 retains the P3 fallback literals, and aliases
# represent every possible control for those bytes on the chosen layout.
_FRAMES = {
    "anti": "e6fe16008000000085 a55a7c00002063 05020000800000",
    "underbedLighting": "e6fe16000002000003 a55a5f00002080 05020002000000",
    "lounge": "e6fe160020000000e5 a55a7e00002061 05020000200000",
    "m1": "e6fe16000001000004 a55a7b00002064 05020001000000",
    "tv": "e6fe160040000000c5 a55a7d00002062 05020000400000",
    "zeroGravity": "e6fe160010000000f5 a55a7f00002060 05020000100000",
    "massageSwitch": "e6fe16000100000004 05020000020000 05020000020000",
    "waveAdd": "e6fe160000001000f5 05021000000000 05021000000000",
    "massageTimer": "e6fe16000200000003 05020000020000 05020000020000",
    "footStrengthAdd": "e6fe16000400000001 05020000040000 05020000040000",
    "headStrengthAdd": "e6fe160008000000fd 05020000080000 05020000080000",
    "neckTiltDown": "e6fe162000000000e5 05020000002000 05020000002000",
    "neckTiltUp": "e6fe161000000000f5 05020000001000 05020000001000",
    "lumbarDown": "e6fe16800000000085 05020000002000 05020000002000",
    "lumbarUp": "e6fe164000000000c5 05020000001000 05020000001000",
    "footDown": "e6fe160800000000fd a55adb00002004 05020000000800",
    "footUp": "e6fe16040000000001 a55adc00002003 05020000000400",
    "headDown": "e6fe16020000000003 a55add00002002 05020000000200",
    "headUp": "e6fe16010000000004 a55ade00002001 05020000000100",
    "flatPosition": "e6fe160000000800fd a55a7900002066 05020800000000",
    "stop": "e6fe16000000000005 a55adf00002000 05020000000000",
}
_COMMON = frozenset(
    ("underbedLighting", "zeroGravity", "footDown", "footUp", "headDown", "headUp", "flatPosition")
)
_MASSAGE_LUMBAR = frozenset(
    (
        "massageSwitch",
        "waveAdd",
        "massageTimer",
        "footStrengthAdd",
        "headStrengthAdd",
        "lumbarDown",
        "lumbarUp",
    )
)
_LAYOUTS = {
    "prime": _COMMON | {"m1", "anti"},
    "lombar": _COMMON | _MASSAGE_LUMBAR | {"m1", "lounge"},
    "infinity": _COMMON | _MASSAGE_LUMBAR | {"tv", "neckTiltDown", "neckTiltUp"},
}
_REPORTS = {
    "box15": ("ed800001020304", "00000000000000060300000000003200"),
    "box1220": (),
    "box24": ("a50c000001050203", "a50b0e002100030306"),
}
_REFRESH_MS = 200
# Explicit STOP can follow an already settled release write in the harness.
_SETTLEMENT_MS = 7


class Restonic:
    def __init__(self, branch: str, product: str, reports: tuple[bytes, ...]) -> None:
        _, self.writer, _, self.notifier = _TRANSPORTS[branch]
        self.product = product
        self.reports = reports
        column = tuple(_TRANSPORTS).index(branch)
        self.stop = bytes.fromhex(_FRAMES["stop"].split()[column])
        self.controls: dict[bytes, frozenset[str]] = {}
        for control in _LAYOUTS[product]:
            frame = bytes.fromhex(_FRAMES[control].split()[column])
            self.controls[frame] = self.controls.get(frame, frozenset()) | {control}
        self.active: frozenset[str] = frozenset()
        self._refreshed_at: int | None = None
        self._first_stop_at: int | None = None
        self._subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self._subscribed:
            self._subscribed = True
            for report in self.reports:
                notify(self.notifier, report)
        elif action == "write" and uuid == self.writer and self._subscribed:
            self._write(data, now_ms)
        elif action in {"before", "disconnect"}:
            if self.active or self._first_stop_at is not None:
                raise ValueError("Restonic press or STOP pair left incomplete")
            if action == "disconnect":
                self._subscribed = False
        else:
            raise ValueError(f"Unexpected Restonic {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int) -> None:
        if data == self.stop:
            if self._first_stop_at is None:
                if self._refreshed_at is not None and (
                    now_ms - self._refreshed_at > _REFRESH_MS + _SETTLEMENT_MS
                ):
                    raise ValueError("Restonic press went without refresh before STOP")
                self.active = frozenset()
                self._refreshed_at = None
                self._first_stop_at = now_ms
            else:
                if now_ms - self._first_stop_at not in (_REFRESH_MS, _REFRESH_MS + _SETTLEMENT_MS):
                    raise ValueError("Restonic second STOP outside its release cadence")
                self._first_stop_at = None
            return
        if self._first_stop_at is not None:
            raise ValueError("Restonic control before the second STOP")
        if data not in self.controls:
            raise ValueError(f"Restonic frame unavailable on this route: {data.hex()}")
        controls = self.controls[data]
        if self._refreshed_at is not None:
            elapsed = now_ms - self._refreshed_at
            if elapsed > _REFRESH_MS or (controls == self.active and elapsed != _REFRESH_MS):
                raise ValueError("Restonic press outside its 200 ms refresh cadence")
        self.active = controls
        self._refreshed_at = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        action, _, direction = name.rpartition("_")
        absent_motors = {
            "prime": {"lumbar", "neck", "tilt"},
            "lombar": {"neck", "tilt"},
            "infinity": {"tilt"},
        }
        if self.product == "infinity":
            if (
                declared
                and name == "recall_memory_1"
                and detail == "Contract Test Bed does not support that Restonic memory."
            ):
                return "E-UI: Infinity has no M1 control to hold."
            if (
                not declared
                and name == "memory_recall_1"
                and detail == "Contract Test Bed does not support memory preset 1."
            ):
                return "E-UI: Infinity has no M1 control to tap."
        if declared:
            return None
        if (
            name == "memory_program_1"
            and detail == "Contract Test Bed does not support saving memory preset 1."
        ):
            return "E-UI: the app exposes no memory programming command."
        if (
            action in absent_motors[self.product]
            and direction in {"up", "down", "stop"}
            and (action != "neck" or direction != "stop")
            and detail == "Contract Test Bed does not support that Restonic motor."
        ):
            return f"E-UI: {self.product} has no separate {action} control."
        presets = {
            "preset_anti_snore": ("anti", "Anti-snore"),
            "preset_lounge": ("lounge", "Lounge"),
            "preset_tv": ("tv", "TV"),
        }
        if name in presets:
            control, label = presets[name]
            if (
                control not in _LAYOUTS[self.product]
                and detail == f"Contract Test Bed does not support the {label} preset."
            ):
                return f"E-UI: {self.product} has no {label} preset."
        if detail == "Contract Test Bed does not support that Restonic control.":
            if name in {"massage_foot_down", "massage_head_down", "massage_intensity_down"}:
                return "E-UI: the app has no dedicated massage decrease command."
            if self.product == "prime" and name in {
                "massage_toggle",
                "massage_foot_toggle",
                "massage_foot_up",
                "massage_head_toggle",
                "massage_head_up",
                "massage_intensity_up",
                "massage_mode_step",
            }:
                return "E-UI: Prime has no massage controls."
        return None


def build(route: Route) -> Recipe | None:
    branch, product = route.variant, route.entry_data.get("product_type")
    if route.bed_type != "restonic" or not isinstance(branch, str) or branch not in _TRANSPORTS:
        return None
    if not isinstance(product, str) or product not in _LAYOUTS:
        return None
    write_service, writer, notify_service, notifier = _TRANSPORTS[branch]
    services = route.layout.get("services", {})
    if writer not in services.get(write_service, ()) or notifier not in services.get(
        notify_service, ()
    ):
        return None
    reports = tuple(bytes.fromhex(raw) for raw in _REPORTS[branch])
    if extra_reports := route.receiver_options.get("parser_reports"):
        reports += tuple(bytes.fromhex(raw) for raw in extra_reports)
    return Recipe(
        Restonic(branch, product, reports),
        observe_after_notify=("received",),
        timed_lease=True,
        renew=(1250, 750),
        stop_ms=1475,
    )
