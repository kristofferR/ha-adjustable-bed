"""MLILY (com.richmat.mlily0 3.1.1 / 31100), original report and 2026-12-05 addendum.

GATT and key membership come from the original gatt-routes, variant inventory
and action catalog. The follow-up Q1/Q2 establish the framed clock and alarms,
the enum default on reapply, and the exact add/cancel ACKs. ACK delivery on
completion of the high frame, the starting pose and travel are synthetic.
No request or product/axis mapping is proven for the extended telemetry, so
motion stays inside the model. The follow-up decodes alarm-list offsets but
leaves their meanings unresolved. Reapply covers the saved memory-2 case;
the app's other persisted enum values have no verified current UI producer.
The advertised product × GATT matrix does not prove hardware compatibility.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import Description, method

# Service, writer, declared notification characteristic, from gatt-routes.json.
_GATT = (
    (
        "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    ),
    (
        "0000fee9-0000-1000-8000-00805f9b34fb",
        "d44bc439-abfd-45a2-b575-925416129600",
        "d44bc439-abfd-45a2-b575-925416129601",
    ),
    (
        "0000fee9-0000-1000-8000-00805f9b34bb",
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    (
        "0000ffe0-0000-1000-8000-00805f9b34fb",
        "0000ffe2-0000-1000-8000-00805f9b34fb",
        "0000ffe1-0000-1000-8000-00805f9b34fb",
    ),
    (
        "0000fff0-0000-1000-8000-00805f9b34fb",
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    (
        "0000e0ff-3c17-d293-8e48-14fe2e4da212",
        "00000002-3c17-d293-8e48-14fe2e4da212",
        "00000003-3c17-d293-8e48-14fe2e4da212",
    ),
)

# The key rows are grouped by identical app membership. Each preset specifies
# its short opcode and, where present, the independently reachable long opcode.
_PRESETS = (
    (
        "bedc bedm10 bedm3pro bedm3promusic bedp bedx3",
        "get_up=3d memory_2=2f/2c reading=30/2d tv=58/64 yoga=6b/6a",
    ),
    (
        "bedM11 bedM11P bedM11W bedM12 bedM12P bedM12W bedsl",
        "get_up=3d memory_2=2f/2c reading=f2/f3 tv=58/64 yoga=6b/6a",
    ),
    ("M2Pro", "deep_sleep=c5 get_up=3d memory_2=2f/2c reading=f2/f3 tv=58/64 yoga=6b/6a"),
    ("bedHP", "get_up=3d/f8 lounge=59/65 reading=f2/f3 tv=58/64 yoga=6b/6a"),
    ("bedM6 bedsa", "get_up=59 memory_2=f0/f1 reading=30/2d tv=58/64 yoga=2f/2c"),
    ("bedm3 bedzero", "get_up=30/2d reading=59/65 tv=58/64 yoga=2f/2c"),
    ("beds", "get_up=30/2d reading=30/2d tv=58/64 yoga=2f/2c"),
    ("bedm4 bedm5", "get_up=3d memory_2=2f/2c yoga=6b/6a"),
    ("bedse", "get_up=3d reading=f2/f3 tv=58/64 yoga=6b/6a"),
    ("bednl400 bedpowercool", "memory_2=2f/2c"),
    ("bedsmart", "reading=30/2d tv=58/64 yoga=2f/2c"),
    ("bedthreepro", ""),
)
_ACTUATORS = (
    ("bedM11P bedM11W bedM12P bedM12W bedm4 bedsl", "lumbar=3f"),
    ("bedHP", "lumbar=3f pillow=41"),
    ("bedp bedx3", "lumbar=41"),
    ("bednl400", "pillow=3f"),
)
_ACCESSORIES = (
    ("bedthreepro", "3c"),
    ("bedHP bedm5 bednl400", "3c 48 4c 4e 5e 5f 61 63"),
    ("M2Pro", "3c 48 4e 5e 5f 61 63"),
    ("bedpowercool", "3c 4c 4e 5e 5f 61 63"),
    ("bedm10 bedM11P bedM12P bedm3promusic bedp bedsl bedx3", "48 4c 4e 5e 5f 61 63"),
    ("bedm3pro bedm4", "48 4c 5e 5f 61 63"),
    ("bedc", "48 4e 5e 5f 61 63"),
)
_ALARM_MODES = (
    (
        "bedc bedm10 bedM11 bedM11P bedM11W bedM12 bedM12P bedM12W bedm3promusic bedM6 bedp bedsa bedsl bedx3",
        "flat anti_snore zero_g get_up memory_1 memory_2 reading tv yoga",
    ),
    ("M2Pro", "flat anti_snore zero_g get_up memory_1 memory_2 reading tv yoga deep_sleep"),
    ("bedHP", "flat anti_snore zero_g get_up memory_1 reading tv yoga lounge"),
    ("bednl400", "flat anti_snore zero_g memory_1 memory_2"),
    ("bedpowercool", "flat anti_snore"),
)
_MUSIC_MODELS = frozenset(("bedm10", "bedm3promusic"))

# Follow-up Q2 common-frame literals.
_ADD_ACK = bytes.fromhex("6e07010177")
_CANCEL_ACK = bytes.fromhex("6e07010278")
# The older report excluded speaker controls from its detailed audit. Retain
# the existing speaker write probes on the two products with the music flag.
_MUSIC_KEYS = frozenset((0xC4, 0xD2, 0xD3, 0xD7, 0xD8))
_MUSIC_RELEASE = frozenset((0xD2, 0xD3, 0xD7))


def _group(groups: tuple[tuple[str, str], ...], variant: str, default: str = "") -> str:
    return next((row for variants, row in groups if variant in variants.split()), default)


@dataclass(frozen=True)
class _Product:
    moves: dict[int, tuple[str, int]]
    recall: frozenset[int]
    save: dict[int, int]
    release: frozenset[int]
    accessories: bytes
    alarm_modes: dict[str, int]
    daily: bool
    music: bool


def _product(variant: str) -> _Product:
    rows = _group(_PRESETS, variant, "-")
    if rows == "-":
        raise ValueError(f"unknown MLILY 3.1.1 product {variant!r}")
    motors = f"back=24 legs=26 {_group(_ACTUATORS, variant)}"
    moves: dict[int, tuple[str, int]] = {}
    for item in motors.split():
        axis, value = item.split("=")
        up = int(value, 16)
        moves.update({up: (axis, 1), up + 1: (axis, -1)})
    recall: dict[str, int] = {}
    save: dict[int, int] = {}
    release = set()
    common = "flat=31 anti_snore=46/69 zero_g=45/66 memory_1=2e/2b"
    for item in f"{common} {rows}".split():
        name, sequence = item.split("=")
        short, _, long = sequence.partition("/")
        code = int(short, 16)
        recall[name] = code
        if long:
            save[int(long, 16)] = code
        else:
            release.add(code)
    alarm_modes = {name: recall[name] for name in _group(_ALARM_MODES, variant).split()}
    return _Product(
        moves,
        frozenset(recall.values()),
        save,
        frozenset(release),
        bytes.fromhex(_group(_ACCESSORIES, variant)),
        alarm_modes,
        # Product off_38 is true for all alarm menus except these two.
        bool(alarm_modes) and variant not in {"bednl400", "bedpowercool"},
        variant in _MUSIC_MODELS,
    )


@dataclass(frozen=True)
class _Alarm:
    minutes: int
    preset: int
    daily: bool | None


@dataclass
class _Receiver:
    product: _Product
    writer: str
    notify: str
    nordic: bool
    restored_code: int | None = None
    subscribed: bool = False
    last_write_ms: int | None = None
    pressed: int | None = None
    position: dict[str, int] = field(default_factory=dict)
    memories: dict[int, dict[str, int]] = field(default_factory=dict)
    light: bool = False
    massage_timer: int = 0
    clock: tuple[int, int, int] | None = None
    alarm: _Alarm | None = None
    pending_clock: tuple[int, int] | None = None
    pending_alarm_low: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect") and uuid == "-":
            if self.pressed is not None:
                raise ValueError("MLILY movement crossed a command boundary without STOP")
            if self.pending_clock or self.pending_alarm_low is not None or self._needs_repeat:
                raise ValueError("incomplete MLILY clock/alarm sequence")
            if action == "disconnect":
                self.subscribed = False
        elif action == "subscribe" and uuid == self.notify:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected MLILY {action} on {uuid}")
        return b""

    @property
    def _needs_repeat(self) -> bool:
        return self.alarm is not None and self.alarm.daily is None

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.last_write_ms is not None and now_ms - self.last_write_ms < 100:
            raise ValueError("MLILY writes must be paced by the 100 ms queue")
        if self.pressed in self.product.moves and self.last_write_ms is not None:
            axis, direction = self.product.moves[self.pressed]
            elapsed = now_ms - self.last_write_ms
            # Synthetic travel units, with STOP freezing the pose at delivery time.
            self.position[axis] = max(0, self.position.get(axis, 0) + elapsed * direction)
        self.last_write_ms = now_ms

        if len(data) == 1 and self.nordic:
            command, first, value = 0x01, 0, data[0]
        elif len(data) == 5 and data[0] == 0x6E and sum(data[:4]) % 256 == data[4]:
            command, first, value = data[1:4]
        else:
            raise ValueError(f"invalid MLILY frame {data.hex()}")
        if self.pending_clock and (command, value) != (0x14, 0xFF):
            raise ValueError("MLILY clock missing seconds")
        if self.pending_alarm_low is not None and command != 0x06:
            raise ValueError("MLILY alarm missing high countdown")
        if self._needs_repeat and (command, value) != (0x14, 0xFE):
            raise ValueError("MLILY alarm missing repeat selector")
        match command:
            case 0x01 if first == 0 and self.nordic == (len(data) == 1):
                self._key(value)
            case 0x02 if not self.nordic and (first, value) == (1, 0):
                pass  # Exit Limit has its own framed prefix, but no ACK.
            case 0x13 if first < 24 and value < 60:
                self.pending_clock = first, value
            case 0x14 if value == 0xFF and first < 60 and self.pending_clock:
                self.clock = *self.pending_clock, first
                self.pending_clock = None
            case 0x05 if value == 0 and self.product.alarm_modes:
                self.pending_alarm_low = first
            case 0x06 if self.pending_alarm_low is not None:
                self._set_alarm(first, value, notify)
            case 0x14 if value == 0xFE and first in (0, 1) and self.alarm and self._needs_repeat:
                self.alarm = replace(self.alarm, daily=bool(first))
            case 0x88 if self.product.music and (
                (first == 0xD1 and value <= 15) or (first == 0xD2 and value <= 3)
            ):
                pass  # No speaker state report in the accepted trace.
            case _:
                raise ValueError(f"unavailable MLILY frame {data.hex()}")

    def _key(self, code: int) -> None:
        if code == 0x6E:
            self.pressed = None
        elif self.pressed is not None and code != self.pressed:
            raise ValueError("MLILY key replaced before STOP")
        elif code == 0 and self.nordic:
            pass  # Exit Limit on Nordic.
        elif code in self.product.moves:
            self.pressed = code
        elif code in self.product.recall:
            if code == 0x31:
                self.position.clear()
            elif code in self.memories:
                self.position = self.memories[code].copy()
            if code in self.product.release:
                self.pressed = code
        elif code in self.product.save:
            self.memories[self.product.save[code]] = self.position.copy()
        elif code in self.product.accessories:
            if code == 0x3C:
                self.light = not self.light
            elif code in (0x5E, 0x5F, 0x63, 0x61):
                self.massage_timer = {0x5E: 0, 0x5F: 10, 0x63: 20, 0x61: 30}[code]
        elif self.product.music and code in _MUSIC_KEYS:
            if code in _MUSIC_RELEASE:
                self.pressed = code
        else:
            raise ValueError(f"unavailable MLILY key {code:02x}")

    def _set_alarm(self, high: int, preset: int, notify: Notify) -> None:
        assert self.pending_alarm_low is not None
        minutes = high * 256 + self.pending_alarm_low
        self.pending_alarm_low = None
        if minutes == 0 and preset == 0:
            self.alarm = None
            notify(self.notify, _CANCEL_ACK)
        elif 0 < minutes <= 1440 and (
            preset in self.product.alarm_modes.values() or preset == self.restored_code
        ):
            self.alarm = _Alarm(minutes, preset, None if self.product.daily else False)
            notify(self.notify, _ADD_ACK)
        else:
            raise ValueError("MLILY alarm countdown/preset is unavailable for this product")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in {"head_up", "head_down"}
            and all(axis != "pillow" for axis, _ in self.product.moves.values())
            and error == "ValueError"
            and detail == "Action unavailable for this MLILY Remote product"
        ):
            return "This MLILY 3.1.1 product lacks a separate pillow actuator"
        return None


def _alarm_call(wake: str, weekdays: list[int], *, enabled: bool = True) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 2,
                "minute": 30,
                "wake_action": wake,
                "weekdays": weekdays,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe:
    if route.variant is None:
        raise ValueError("MLILY 3.1.1 needs an explicit product")
    product = _product(route.variant)
    services = {uuid: tuple(chars) for uuid, chars in route.layout["services"].items()}
    channel = next((row for row in _GATT if services == {row[0]: row[1:]}), None)
    if channel is None:
        raise ValueError(f"unexpected MLILY 3.1.1 GATT layout {services}")
    service, writer, notify = channel
    restored = route.receiver_options.get("restored_wake_action")
    if restored is not None and (restored != "memory_2" or restored not in product.alarm_modes):
        raise ValueError("unexpected MLILY restore case")
    receiver = _Receiver(
        product, writer, notify, service == _GATT[0][0], 0x2F if restored else None
    )
    extra: dict[str, Description] = {}
    if product.alarm_modes:
        # Prefer a product-specific short code; the restore case also proves
        # that a new M6 memory-2 alarm uses F0 while reapply sends 2F.
        product_codes = (
            ("deep_sleep", 0xC5),
            ("memory_2", 0xF0),
            ("reading", 0x30),
            ("get_up", 0x3D),
        )
        wake = next(
            (target for target, code in product_codes if product.alarm_modes.get(target) == code),
            "memory_1" if "memory_1" in product.alarm_modes else "flat",
        )
        extra["alarm:enable_once"] = _alarm_call(wake, [])
        if product.daily:
            extra["alarm:enable_daily"] = _alarm_call(wake, list(range(7)))
        extra["alarm:disable"] = _alarm_call("none", [], enabled=False)
    observed: dict[str, tuple[str, ...]] = dict.fromkeys(extra, ("last_acknowledged_alarm",))
    if restored:
        observed["button:mlily0_reapply_alarm"] = ("last_acknowledged_alarm",)
    return Recipe(
        receiver,
        extra=extra,
        observe_after=observed,
        lease_control="mlily0_HeadUp",
        renew=(1200, 800),
    )
