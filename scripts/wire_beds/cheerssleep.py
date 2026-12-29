"""CheersSleep v2.7.0 (40), com.cheers.sleep, E-GATT, E-P1, E-P2 and E-NOTIFY.

The call-site tables include the bed speaker writes filed under excluded-paths
before bed audio entered scope. OBS-098-02 distinguishes the 500I switch.
The app leaves the write mode at its platform default. HA uses a response.
HA also sends the family's explicit STOP on pages without a preset toggle
(docs/beds/cheerssleep.md, STOP and release behavior).
Report timing, identity, initial values, state transitions and faults here are
synthetic. Neither protocol reports travel or acknowledges movement.
"""

from __future__ import annotations

from collections.abc import Container
from dataclasses import dataclass, field
from struct import unpack

from scripts import wire_calls
from scripts.wire_calls import method, steps

from . import Bed, Notify, Recipe, Route
from ._cheerssleep_p3 import build as build_p3

# Both reports establish these roles and P1 fields. The two apps select
# different write modes, notification subscriptions and release schedules.
SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
P1_AXES = (
    (0x110, 0x111, 1),
    (0x101, 0x102, 0x100),
    (0x105, 0x106, 0x104),
    (0x109, 0x10A, 0x108),
)


def select_route(
    route: Route, family: str, products: Container[int]
) -> tuple[int, set[str], set[str]] | None:
    """Resolve the catalog key and properties on the fixed service only."""
    key = str(route.entry_data.get("product_type"))
    if route.bed_type != family or route.variant is not None or not key.isdecimal():
        return None
    services = route.layout.get("services", {})
    if int(key) not in products or not {TX, RX}.issubset(services.get(SERVICE, ())):
        return None
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    return int(key), set(props.get(TX, default)), set(props.get(RX, default))


def p1_fields(data: bytes) -> tuple[int, int, int, int]:
    if len(data) != 8:
        raise ValueError("Expected an eight-byte P1 frame")
    return unpack("<BBHI", data)


class SynData(Bed):
    """Both apps address characteristic objects on the selected service."""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != SERVICE:
            raise ValueError("Wrong service for the bed characteristic")
        return self.respond(action, uuid, data, now_ms, notify)


_LEGACY = {14, 16, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 57}
_STORAGE = {14, 16}
_MAC = {45, 53}
_SIMPLE = {134, 137, 142, 175}
_WAIST = {48, 49, 50, 51, 52, 54, 57, 137, 138, 139, 140, 141, 154, 170, 171, 172, 173, 174, 177}
_SPLIT = {51, 52, 140, 141, 172}
_MASSAGE = {47, 50, 52, 54, 55, 136, 139, 141, 176, 177}
_AS = {153, 154, 169}
_SONIC = {145, 170, 171, 172, 173, 174, 179}
_SHARED = _AS | _SONIC
_RGB = _SHARED - {179}
_PRESETS = {46, 49, 51, 57, 135, 138, 140} | _SHARED
_MODELS = _LEGACY | _SIMPLE | _MASSAGE | _PRESETS
_P1_SPLIT = (
    (0x6444, 0x6445, 0x6443),
    (0x6456, 0x6457, 0x6455),
    (0x6401, 0x6402, 0x6400),
    (0x6404, 0x6405, 0x6403),
    (0x640D, 0x640E, 0x640C),  # Both sides share the foot.
    (0x6407, 0x6408, 0x6406),
    (0x640A, 0x640B, 0x6409),
)
_P1_MASSAGE = {
    0x123,
    0x124,
    *range(0x201, 0x207),
    *range(0x220, 0x223),
    *range(0x228, 0x22B),
    0x230,
    0x231,
}
_P1_SPLIT_MASSAGE = {
    0x133,
    0x134,
    *range(0x207, 0x20D),
    0x233,
    0x240,
    0x2401,
    0x242,
    *range(0x248, 0x24B),
    0x250,
    0x251,
    0x253,
}
_P1_SPLIT_MEMORY = {base + i for base in (0x6530, 0x6538, 0x6540, 0x6548) for i in (0, 1)}
_VIBRATION = {0x10000000: 0, 0x200000: 1, 0x400000: 2}
_SPEAKER = {0x0F, 0x33, 0xC3}
_LIGHT = 0x20000
_MISSING_LIGHT = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


@dataclass
class Panel:
    light: bool = True
    vibration: list[int] = field(default_factory=lambda: [2, 3, 2])
    mode: int = 1


class CheersSleep(SynData):
    loss_deadline_ms = 214  # The next refresh after two 100 ms waits and two 7 ms writes.

    def __init__(self, model: int, *, drop_report: bool = False, drop_mac: bool = False) -> None:
        self.model = model
        self.subscribed = False
        self.drop_report = drop_report
        self.drop_mac = drop_mac
        self.suppress = self.lost_during_hold = False
        self.dropped_queries = 0
        self.dropped_toggle = False
        self.sequence = self.settings = 1
        self.save_after: int | None = None
        self.held: int | None = None
        self.started = 0
        axes = P1_AXES[:1] if model in _STORAGE else P1_AXES[: 4 if model in _WAIST else 3]
        if model in _SPLIT:
            axes = _P1_SPLIT
        self.stops = {code: stop for up, down, stop in axes for code in (up, down)}
        self.press = b""
        self.release = b""
        self.burst_step = 0
        self.panels = {0: Panel(), 0xAA: Panel(), 0xBB: Panel(light=False, mode=2)}
        self.rgb = bytes.fromhex("112233")
        self.brightness = 100
        self.playing = False
        self.as_position_light = False
        self.music_mode = True
        self.levels = [50, 70, 60]  # D0 volume, bass and sonic massage.
        self.saved: set[tuple[int, int]] = set()
        self.recalled: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            # P1 Flat (including Storage b4Home, C1025) is an immediate tap
            # of the all-down word. A held gesture also needs a release.
            if self.held == 0x111 and now_ms == self.started:
                self.held = None
            if self.held is not None or self.press:
                raise ValueError("CheersSleep press ended without release")
            if self.burst_step != 0:
                raise ValueError("Incomplete P2 release burst")
            if self.save_after is not None:
                raise ValueError("Missing P1 RGB save")
        elif action == "disconnect":
            self.lost_during_hold = self.press == bytes.fromhex("ee010500000001bbc0")
            self.held, self.press, self.release, self.subscribed = None, b"", b"", False
            self.burst_step = 0
        elif action == "subscribe" and uuid == RX:
            self.suppress = self.subscribed and self.drop_report
            self.subscribed = True
            if self.model in _MAC:
                # Synthetic direct-bed reports from the ListActivity parser example.
                notify(RX, bytes.fromhex("01870f481200000205"))
                notify(RX, bytes.fromhex("028800fffe00000000"))
        elif action == "write" and uuid == TX and self.subscribed:
            if self.model in _LEGACY:
                self._legacy(data, now_ms, notify)
            else:
                self._modern(data, notify)
        else:
            raise ValueError(f"Unexpected CheersSleep GATT operation {action} on {uuid}")
        return b""

    def _legacy(self, data: bytes, now: int, notify: Notify) -> None:
        serial, pid, word, value = p1_fields(data)
        if self.held is not None:
            if (pid, word, value) != (1, self.stops[self.held], 0) or now < self.started + 120:
                raise ValueError("Expected the delayed P1 release for the held motor")
        if self.save_after is not None and (pid != 1 or word != 0x50F or now < self.save_after):
            raise ValueError("P1 color save must follow the delay setting after 500 ms")
        if pid == 7 and (serial, word, value) == (self.sequence, 0, 0) and self.model in _MAC:
            self.sequence = (serial + 1) % 256
            if not self.drop_mac:
                notify(RX, bytes.fromhex("0189020000000001"))
            return
        if pid == 3 and serial == self.settings:
            if word == 0x1101 and 10 <= value <= 120:
                self.save_after = now + 500
            elif word not in (0x1102, 0x1103) or value not in (0, 1):
                raise ValueError("Unexpected P1 setting or value")
            self.settings = (serial + 1) % 256
            return
        if pid != 1 or serial != (self.sequence + 1) % 256:
            raise ValueError("Unexpected P1 PID or serial")
        if word == 0x50F and self.save_after is not None:
            self.save_after = None
        elif word == 0x501 and self.model in _MASSAGE | _PRESETS:
            self.panels[0].light = True
            if value:
                self.rgb, self.brightness = value.to_bytes(4, "big")[:3], value & 0xFF
        elif word == 0x500 and self.model in _MASSAGE | _PRESETS and value == 0:
            self.panels[0].light = False
        elif value:
            raise ValueError("Unexpected P1 parameter")
        elif self.held is not None or word == 1:
            self.held = None
        elif word in self.stops:
            self.held, self.started = word, now
        elif not self._legacy_tap(word):
            raise ValueError(f"Unsupported P1 command {word:04x} for model {self.model}")
        self.sequence = serial

    def _legacy_tap(self, word: int) -> bool:
        split = self.model in _SPLIT
        if word == 0x111:
            return True  # Global Flat on a split model.
        if self.model in _PRESETS | _MASSAGE:
            if word in (_P1_SPLIT_MEMORY if split else range(0x310, 0x314)):
                return True
        if self.model in _PRESETS:
            return word in (
                (0x6511, 0x6512, 0x6513, 0x6521, 0x6522, 0x6523) if split else (0x301, 0x302, 0x303)
            )
        if self.model in _MASSAGE:
            return word in _P1_MASSAGE or word in (_P1_SPLIT_MASSAGE if split else {0x200})
        return False

    def _report(self, side: int, notify: Notify) -> None:
        panel = self.panels[side]
        if self.model not in _SHARED:
            vibration = panel.vibration if self.model in _MASSAGE else (0, 0, 0)
            notify(RX, bytes((0xEE, 0xB0, 0, side, 0, 0, *vibration, panel.light)))
            return
        color = self.rgb + bytes((self.brightness,)) if self.model in _RGB else bytes(4)
        if self.model in _AS:
            # The AS position-page lamp (byte 8) is distinct from the RGB lamp (16).
            status = bytes((self.as_position_light, self.playing, 0, 0, 0))
        else:
            mode = (
                self.panels[0xAA].mode | self.panels[0xBB].mode << 4
                if self.model == 172
                else panel.mode
            )
            status = bytes((self.music_mode, *self.levels, mode))
        notify(
            RX,
            bytes((0xEE, 0xD0, 0, side)) + color + status + bytes((0, 0, 0, self.panels[0].light)),
        )

    def _modern(self, data: bytes, notify: Notify) -> None:
        if self.press and data == self.press:
            if self.burst_step == 3:
                raise ValueError("Expected the release after three P2 tap frames")
            if self.burst_step:
                self.burst_step += 1
            return  # A refresh is not a second toggle.
        if (
            self.model in _RGB
            and self.press == bytes.fromhex("ee01050002000000c0")
            and data == bytes.fromhex("ee0205aa00000000c0")
        ):
            # The RGB tab uses setting release while the position page uses zero.
            self.release = data
        if (self.press or self.burst_step) and data == self.release:
            if self.burst_step:
                if self.burst_step < 3:
                    raise ValueError("Early release in a P2 tap burst")
                if (
                    self.model in _AS
                    and self.burst_step == 3
                    and self.press == bytes.fromhex("ee01050002000000c0")
                ):
                    if data[1] == 2:
                        self.panels[0].light = not self.panels[0].light
                    else:
                        self.as_position_light = not self.as_position_light
                    self._report(0, notify)
                self.burst_step = (self.burst_step + 1) % 6
            self.press = b""
            return
        if self.press:
            raise ValueError("Previous P2 key requires its matching release")
        if self.burst_step:
            # Explicit STOP cancels the remaining app callbacks. The next
            # burst starts with a clean counter.
            stop = bytes((0xEE, 1, 5, 0x40, 0, 0, 0, self.release[-2], 0xC0))
            if self.burst_step == 4 and data == stop:
                self.burst_step = 0
                return
            raise ValueError("Incomplete P2 release burst")
        if len(data) not in (5, 9) or data[0] != 0xEE or data[-1] != 0xC0:
            raise ValueError(f"Invalid P2 frame {data.hex()}")
        kind, length, side = data[1], data[2], data[-2]
        if side not in self.panels or side and self.model not in _SPLIT:
            raise ValueError("Unexpected P2 side")
        if len(data) == 5 and length == 1:
            if (
                self.model in _SIMPLE
                or kind != (0xD0 if self.model in _SHARED else 0xB0)
                or self.model in (140, 141)
                and not side
            ):
                raise ValueError("Unexpected P2 query")
            if self.suppress:
                self.suppress = False
                self.dropped_queries += 1
            else:
                self._report(side, notify)
            return
        if len(data) != 9 or length != 5 or kind not in (1, 2):
            raise ValueError("Invalid P2 type or length")
        word = int.from_bytes(data[3:7], "big")
        shared = (kind == 2 and data[3] != 6) or (kind == 1 and word in _SPEAKER)
        if (
            self.model in _SPLIT
            and not side
            and not (shared or word == _LIGHT and self.model in _RGB)
        ):
            raise ValueError("Missing side on split P2 control")
        if kind == 1 and word == 0x40000000:
            return  # Explicit STOP is distinct from a held-key release.
        if kind == 1:
            held = self._normal(word, side, notify)
        else:
            held = self._setting(*data[3:8])
        if held:
            self.release = bytes.fromhex("ee01050000000000c0")
        elif kind == 2 or word in _SPEAKER:
            self.release = bytes((0xEE, 2, 5, 0xAA, 0, 0, 0, side, 0xC0))
        else:
            self.release = bytes((0xEE, 1, 5, 0, 0, 0, 0, side, 0xC0))
        self.press = data
        self.burst_step = 0 if held else 1

    def _normal(self, word: int, side: int, notify: Notify) -> bool:
        """Apply one key edge. Return whether it uses the unscoped held release."""
        motion = {1, 2, 4, 8}
        if self.model in _WAIST:
            motion.update((16, 32))
        if self.model not in (171, 174):
            motion.update((21, 42) if self.model in _WAIST else (5, 10))
        if self.model in (171, 173, 174):
            motion.update((64, 128))
        if self.model in (173, 174):
            motion.update((256, 512, 320, 640))
        if self.model == 174:
            motion.update((1024, 2048))
        if word in motion:
            return True
        panel = self.panels[side]
        if word == _LIGHT and self.model not in _SIMPLE:
            if self.model in _AS:
                return False  # The release distinguishes two different light switches.
            # Position500i tags its key with a side, but D0 reports one lamp.
            lamp = self.panels[0] if self.model in _SHARED else panel
            lamp.light = not lamp.light
            if self.suppress:
                self.suppress = False
                self.dropped_toggle = True
            else:
                self._report(side, notify)
        elif word in _VIBRATION and self.model in _MASSAGE:
            index = _VIBRATION[word]
            levels = panel.vibration
            levels[index] = 1 + levels[index] % 3 if index == 0 else (levels[index] + 1) % 4
            self._report(side, notify)
        elif word in (0x10000, 0x40000) and self.model not in _SIMPLE:
            slot = (side, 1 if word == 0x10000 else 2)
            self.recalled = slot if slot in self.saved else None
        elif word == 0x08000000 or self.model in _PRESETS and word in (0x1000, 0x4000, 0x8000):
            return False
        elif self.model in _SONIC and word == 0xC0C:
            self.music_mode = not self.music_mode
            return True
        elif self.model in _SONIC and word in (0xCC, 0x30C):
            panel.mode = 1 if word == 0xCC else 2
        elif self.model in _SONIC and (
            word in (0x3C, 0x303, 0xC03) or word in _SPEAKER and not side
        ):
            return False  # No playback/track/zone feedback on these pages.
        else:
            raise ValueError(f"Unsupported P2 key {word:08x} for model {self.model}")
        return False

    def _setting(self, opcode: int, a: int, b: int, c: int, side: int) -> bool:
        if opcode == 6 and a in (5, 6) and not (b or c) and self.model not in _SIMPLE:
            self.saved.add((side, a - 4))
        elif opcode == 5 and not side and self.model in _RGB:
            self.rgb = bytes((a, b, c))
        elif opcode == 10 and a <= 100 and not (b or c or side) and self.model in _RGB:
            self.brightness = a
        elif opcode == 11 and not (c or side):
            if self.model in _SONIC and a in (1, 2, 3) and b <= 100:
                self.levels[a - 1] = b
            elif self.model in _AS and a == 0 and b in range(4):
                if b in (2, 3):
                    self.playing = b == 2
            elif self.model in _AS and a in (1, 2, 3) and b in (0, 1, 3):
                return b != 3  # Relative key held, or a single channel toggle.
            else:
                raise ValueError("Unsupported P2 speaker setting")
        else:
            raise ValueError("Unsupported P2 setting or side")
        return False

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if self.model in (135, 145) and (error, detail) == (
            "ServiceValidationError",
            _MISSING_LIGHT,
        ):
            if self.dropped_queries == 2 and name in (
                "light:missing_report",
                "light:missing_off_report",
            ):
                return "The first light query after resubscribing received no notification."
            if self.dropped_toggle and name in ("light:pending_on", "light:pending_off"):
                return "The bed has not confirmed the previous toggle, so another toggle is unsafe."
        if (
            self.model == 172
            and self.lost_during_hold
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Serial/PID physical session changed")
        ):
            return "The link dropped while the right back key was held, before its next refresh."
        return None


def _right(action: str, *args: object) -> wire_calls.Description:
    return {**method(action, *args), "side": "right"}


def _request(operation: str, **data: object) -> wire_calls.Description:
    return {"service": "cheerssleep.request", "data": {"operation": operation, **data}}


def _massage_cycle(*, right: bool = False) -> wire_calls.Description:
    # Start in wave mode 1. Each intensity wraps to 1. Cycle to mode 2,
    # then off, and repeat in steady mode where each intensity wraps to 0.
    action = _right if right else method
    wave = ("head",) * 3 + ("foot",) * 3
    steady = ("head",) * 4 + ("foot",) * 4
    return steps(*(action("massage_action", key) for key in (*wave, "mode", "mode", *steady)))


def build(route: Route) -> Recipe | None:
    if (modern := build_p3(route)) is not None:
        return modern
    selected = select_route(route, "cheerssleep", _MODELS)
    if selected is None:
        return None
    model, tx, rx = selected
    if "write" not in tx or "notify" not in rx:
        return None
    drop_report = route.receiver_options.get("drop_first_report_after_resubscribe") is True
    drop_hold = route.receiver_options.get("drop_hold") is True
    extra: dict[str, wire_calls.Description] = {}
    if model == 46:
        # Exercise the conditional P1 RGB screen on one light-equipped route.
        color = {"rgb": [17, 34, 51], "brightness": 68}
        extra["light:rgb_preview"] = _request("rgb_preview", **color)
        extra["light:rgb_commit"] = _request("rgb_commit", value=10, **color)
        extra["light:white_preview"] = _request("rgb2_preview", brightness=68)
        extra["light:white_commit"] = _request("rgb2_commit", value=120, brightness=68)
    if model == 53:
        # These are conditional settings on the bed connection.
        extra["sleep:snore"] = _request("snore_setting", value=1)
        extra["sleep:out_of_bed"] = _request("out_of_bed_setting", value=0)
    if model in _RGB:
        extra["light:readback"] = method("refresh_state")
    if model in _AS:
        extra["speaker:play"] = method("set_playing", True)
        extra["speaker:pause"] = method("set_playing", False)
        extra["speaker:toggle"] = steps(method("toggle_as_playback"), method("toggle_as_playback"))
        extra["light:position"] = _request("position_light_toggle")
    if model in _SONIC:
        extra["speaker:volume"] = method("set_level", "volume", 37)
    if model in _SHARED:
        extra["speaker:tracks"] = steps(
            method("music_action", "previous_track"), method("music_action", "next_track")
        )
    if model == 145:
        extra["light:rgb"] = steps(
            method("set_light_color", {"tuple": [17, 34, 51]}), method("refresh_state")
        )
        extra["sonic:level"] = steps(method("set_level", "sonic", 60), method("refresh_state"))
    if model in _LEGACY & _MASSAGE:
        extra["massage:cycle"] = _massage_cycle()
    if model == 52:
        extra["right:wave"] = steps(
            _right("massage_action", "mode"), _right("massage_action", "head")
        )
        extra["right:cycle"] = _massage_cycle(right=True)
    if model in _SPLIT:
        extra["right:hold"] = _right("hold_control", "back_up", 500)
        extra["right:flat"] = _right("preset_flat")
        extra["right:save"] = _right("program_memory", 1)
        extra["right:recall"] = _right("preset_memory", 1)
        extra["right:memory_2"] = steps(_right("program_memory", 2), _right("preset_memory", 2))
        if model in _PRESETS:
            extra["right:presets"] = steps(
                _right("preset_anti_snore"),
                _right("preset_tv"),
                _right("preset_zero_g"),
                _right("preset_zero_g"),
            )
        if model in _LEGACY:
            # P1 has distinct right-hand axis words, except for the shared foot.
            for control in (
                "back_down",
                "all_up",
                "all_down",
                "lumbar_up",
                "lumbar_down",
                "legs_up",
                "legs_down",
            ):
                extra[f"right:{control}"] = _right("hold_control", control, 500)
        if model in (141, 172):
            extra["right:status"] = _right("refresh_state")
    if model == 135:
        extra["preset_flat:interrupted_burst"] = wire_calls.stop(
            method("preset_flat"), False, 0.260
        )
        extra["memory_recall_2:after_interruption"] = method("preset_memory", 2)
    if drop_report:
        for label, action in (("missing_report", "on"), ("missing_off_report", "off")):
            extra[f"light:{label}"] = steps(
                method("stop_notify"), method("start_notify"), method(f"lights_{action}")
            )
        extra["light:recover_report"] = method("lights_on")
        extra["light:already_on"] = method("lights_on")
        # Preserve the original no-write refusals after an unconfirmed toggle.
        extra["light:unconfirmed"] = steps(
            method("stop_notify"), method("start_notify"), method("lights_toggle")
        )
        extra["light:pending_on"] = method("lights_on")
        extra["light:pending_off"] = method("lights_off")
        extra["light:confirm"] = steps(method("refresh_state"), method("lights_on"))
    if drop_hold:
        extra["fault:link_loss"] = _right("hold_control", "back_up", 1000)
        extra["after_reconnect:hold"] = _right("hold_control", "back_up", 500)
    return Recipe(
        CheersSleep(
            model, drop_report=drop_report, drop_mac=route.receiver_options.get("drop_mac") is True
        ),
        extra=extra,
        renew=(1250, 750),
        loss_after_ms=155 if drop_hold else None,
    )
