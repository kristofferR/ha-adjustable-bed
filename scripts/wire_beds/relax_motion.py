"""Relax Motion 1.5.0 (521), E-SELECT, E-GATT, E-P1, E-NEWBOX and E-REPLY.

Service order, characteristic UUIDs, latency, link loss and silence on the
new link are synthetic. The dual subscription exercises E-REPRO's sticky
snore gate. P1's initial reply is the sleep-true-reply vector.
P2 has no feedback parser. Neither page reports angles, sides or a clock.
The older page's supplied model 500 is a compatibility probe (its scanner
reads only one byte). The two Cheers locales are conditional pages of this
app, independent of CHEERS Smart Butler.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, press, set_value, steps, stop

from . import Notify, Recipe, Route

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_SLEEP = bytes.fromhex("de82011203000000")
_SLEEP_FALSE = bytes.fromhex("0082011200000000")
_RELEASE = bytes(5)
_STOP = bytes.fromhex("ee01050000000000c0")
_FLAT = bytes.fromhex("ee01050800000000c0")
_RECALL = bytes.fromhex("ee01050001000000c0")
_SAVE = bytes.fromhex("ee02050605000000c0")
_MODELS = {
    "relax": {"14", "31", "32", "500", "725"},
    "legacy": {"500"},
    "cheers_en": {"32"},
    "cheers_zh": {"32"},
}
_CONTROL_ERROR = (
    "This control is unavailable for the selected Relax Motion model, app page or current state."
)
_MEMORY_ERROR = "Choose a memory slot supported by the selected Relax Motion model."
_UNANSWERED = {
    "unanswered:snore_on": set_value("switch", "relax_motion_snore", True),
    "unanswered:snore_off": set_value("switch", "relax_motion_snore", False),
    "unanswered:interval_min": set_value("number", "relax_motion_snore_interval", 0),
    "unanswered:interval_max": set_value("number", "relax_motion_snore_interval", 120),
}


class Receiver:
    loss_deadline_ms = 300
    loss_write_count = 2

    def __init__(
        self, page: str, model: str, writer: str, notifications: tuple[str, ...], drop: bool
    ) -> None:
        self.page = page
        self.model = model
        self.writer = writer
        self.notifications = notifications
        self.drop = drop
        self.new_box = page == "relax" and model in {"500", "725"}
        self.slots = (
            0 if page == "cheers_en" or model in {"14", "725"} else 1 if self.new_box else 5
        )
        self.subscribed = 0
        self.queries = 0
        self.lost_hold = False
        self.snore_ready = False
        self.rhythm = False
        self.held: bytes | None = None
        self.first_zero: int | None = None
        self.burst: bytes | None = None
        self.repeats = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            up = "01100100000000" if self.model == "14" else "01030110270000"
            self.lost_hold = self.drop and self.held == bytes.fromhex(up)
            self.subscribed = self.queries = 0
            self.snore_ready = self.rhythm = False
            self.held = None
            self.burst = self.first_zero = None
            self.repeats = 0
        elif action == "subscribe":
            if (
                self.subscribed == len(self.notifications)
                or self.notifications[self.subscribed] != uuid
            ):
                raise ValueError("unexpected Relax Motion subscription")
            self.subscribed += 1
        elif self.subscribed != len(self.notifications):
            raise ValueError("incomplete Relax Motion subscriptions")
        elif action == "before":
            if not self.new_box and self.queries != self.subscribed:
                raise ValueError("missing Relax Motion sleep query")
            if self.held is not None or self.burst is not None or self.first_zero is not None:
                raise ValueError("missing Relax Motion release before next command")
        elif action != "write" or uuid != self.writer:
            raise ValueError("unexpected Relax Motion GATT operation")
        elif self.new_box:
            self._new_box(data, now_ms)
        elif not self._legacy(data, notify):
            raise ValueError(f"invalid Relax Motion P1 frame {data.hex()}")
        return b""

    def _legacy(self, data: bytes, notify: Notify) -> bool:
        if len(data) != 8:
            return False
        pid = data[1]
        cid = int.from_bytes(data[2:4], "little")
        value = int.from_bytes(data[4:], "little")
        if self.queries < self.subscribed:
            if (pid, cid, value) != (2, 0x1201, 0):
                return False
            target = self.notifications[self.queries]
            self.queries += 1
            if not self.lost_hold:
                reply = _SLEEP if self.queries == 1 else _SLEEP_FALSE
                self.snore_ready |= reply == _SLEEP
                notify(target, reply)
            return True
        if (pid, cid, value) == (1, 1, 0):
            self.held = None
            return True
        if self.held is not None:
            raise ValueError("expected global Relax Motion STOP")
        if pid == 3:
            if cid == 0x1101:
                return 10 <= value <= 6000 and value % 10 == 0
            if not self.snore_ready:
                return False
            if cid == 0x1103:
                return value in (0, 1)
            return cid == 0x1105 and value <= 7200 and value % 60 == 0
        if pid != 1:
            return False
        axes = {0x103, 0x107, 0x10B} if self.model == "31" else {0x103, 0x107}
        if self.model != "14" and cid in axes and value in (0, 10000):
            self.held = data[1:]
            return True
        if cid == 0x501 and self.model in {"31", "32"}:
            return value >= 0xFFFFFF00
        if value:
            return False
        # Pad-down and one-shot Flat share 0111. Only the caller distinguishes
        # them, so the capture tests check their respective STOP sequences.
        if self.model == "14" and cid == 0x110:
            self.held = data[1:]
            return True
        if cid == 0x111 or (cid in (0x301, 0x302, 0x303, 0x500) and self.model in {"31", "32"}):
            return True
        if 0x310 <= cid < 0x310 + 2 * self.slots or self.slots and cid + 3 in axes:
            return True
        if self.model != "32":
            return False
        if cid == 0x601:
            return self.page in {"cheers_zh", "cheers_en"}
        if cid == 0x200:
            self.rhythm = False
            return True
        if self.page == "cheers_en":
            return False
        if self.page == "cheers_zh" and cid in (0x230, 0x231):
            self.rhythm = True
            return True
        if self.rhythm:
            return 0x220 <= cid <= 0x222 or 0x228 <= cid <= 0x22A
        return cid in (0x123, 0x124) or 0x201 <= cid <= 0x206

    def _new_box(self, data: bytes, now_ms: int) -> None:
        if data == _STOP and self.burst is not None:
            raise ValueError("a preset burst must not end in Relax Motion's Stop")
        if data == _RELEASE and self.held is not None:
            raise ValueError("a held Relax Motion key must end in Stop")
        if data in (_RELEASE, _STOP):
            if self.burst is not None and self.repeats != 3:
                raise ValueError("incomplete Relax Motion preset burst")
            if self.first_zero is None:
                self.first_zero = now_ms
                self.held = self.burst = None
                self.repeats = 0
            elif now_ms - self.first_zero == 100:
                self.first_zero = None
            else:
                raise ValueError("mistimed Relax Motion release pair")
            return
        if self.first_zero is not None:
            raise ValueError("missing second Relax Motion release")
        if self.held is not None or self.burst is not None:
            if data == self.burst and self.repeats < 3:
                self.repeats += 1
                return
            if data == self.held:
                return
            raise ValueError("expected identical refresh or Relax Motion release")
        if data == _FLAT or self.slots and data in (_RECALL, _SAVE):
            self.burst = data
            self.repeats = 1
        elif (
            len(data) == 9
            and data[:6] == bytes.fromhex("ee0105000000")
            and data[-2:] == b"\x00\xc0"
            and (data[6] in (1, 2, 4, 8) or self.model == "725" and data[6] in (16, 32))
        ):
            self.held = data
        else:
            raise ValueError(f"invalid Relax Motion P2 frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and self.lost_hold:
            if (
                name == "fault:link_loss"
                and error == "HomeAssistantError"
                and detail
                == "The Relax Motion Bluetooth session or selected model changed. Reconnect the bed and try again."
            ):
                return "The original link was lost during motion, before the requested STOP."
            if (
                name in _UNANSWERED
                and self.queries
                and not self.snore_ready
                and error == "ServiceValidationError"
                and detail == _CONTROL_ERROR
            ):
                return "The new link has not reported sleep capability."
        if declared or error != "ServiceValidationError":
            return None
        if (
            detail == _MEMORY_ERROR
            and not self.slots
            and name in {"memory_program_1", "memory_recall_1"}
        ):
            if self.page == "cheers_en":
                return "The alternative page only populates memory under the Chinese label."
            return "This model has no memory editor."
        if detail != _CONTROL_ERROR:
            return None
        if self.model not in {"31", "32"}:
            if name in {"preset_anti_snore", "preset_tv", "preset_zero_g"}:
                return "This model offers only recovery."
            if name in {"lights_on", "lights_off"}:
                return "This model has no light toggle."
        if name == "massage_off" and self.model != "32":
            return "This model has no massage controls."
        if self.model == "14" and name in {
            "head_up",
            "head_down",
            "back_up",
            "back_down",
            "legs_up",
            "legs_down",
            "feet_up",
            "feet_down",
        }:
            return "Storage Bed has a combined actuator only."
        return None


def build(route: Route) -> Recipe | None:
    page = route.variant or route.entry_data.get("protocol_variant", "relax")
    if page == "auto":
        page = "relax"
    model = str(route.entry_data.get("product_type"))
    if (
        route.bed_type != "relax_motion"
        or route.entry_data.get("bed_type", route.bed_type) != route.bed_type
        or route.entry_data.get("protocol_variant", page)
        not in ({page, "auto"} if page == "relax" else {page})
        or model not in _MODELS.get(page, set())
    ):
        return None
    # All synthetic services here are primary.
    services = route.layout.get("services", {})
    if not services:
        return None
    chars = (
        services.get(_SERVICE, next(iter(services.values())))
        if int(model) > 450
        else next(reversed(services.values()))
    )
    props = route.layout.get("properties", {})
    writers = [
        c for c in chars if {"write", "write-without-response"}.intersection(props.get(c, ()))
    ]
    rx = tuple(c for c in chars if {"notify", "indicate"}.intersection(props.get(c, ())))
    if not writers or not rx:
        return None
    drop = route.receiver_options.get("silent_after_loss") is True
    bed = Receiver(page, model, writers[-1], rx, drop)
    if route.receiver_options and (
        set(route.receiver_options) != {"silent_after_loss"} or not drop or bed.new_box
    ):
        return None
    extra = {}
    if bed.new_box:
        extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    if model == "32" and page != "cheers_en":
        for zone in ("head", "foot"):
            extra[f"massage:{zone}_middle"] = set_value(
                "number", f"relax_motion_{zone}_intensity", 2
            )
        if page == "cheers_zh":
            extra["massage:ordinary"] = press("relax_motion_rhythm_0")
            extra["massage:ordinary_head"] = set_value("number", "relax_motion_head_intensity", 2)
    if len(rx) > 1 and not bed.new_box:
        extra["snore:two_minutes"] = set_value("number", "relax_motion_snore_interval", 2)
    if drop:
        axis = "all_motors" if model == "14" else "back"
        extra["fault:link_loss"] = stop(cover(axis, "open"), scheduled=False, after_s=0.3)
        extra.update(_UNANSWERED)
        extra["after_reconnect:close"] = cover(axis, "close")
    return Recipe(bed, renew=(1250, 750), extra=extra, loss_after_ms=250 if drop else None)
