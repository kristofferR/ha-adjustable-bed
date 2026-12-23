"""RMT-Relax, CHEERS Z series and GERBRSI remotes on CheersSleep's P1 frame.

Based on RMT-Relax v1.202202101448 (47), 芝华仕智能床-Z系 v1.202112141512 (15) and
博蕊斯 V1.0 (3). In each app the lowest advertised company ID picks the model:
its motors, its control page and its settings. The apps give the same ID
different names, motors and pages, and each has its own press and release.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal

from ..execution import ExecutionCapabilities

# Command codes, the same in every app.
STOP: Final = 0x0001
FLAT: Final = 0x0111
MASSAGE_OFF: Final = 0x0200
MASSAGE_FORCE: Final = {"all": 0x0210, "head": 0x0211, "foot": 0x0212}
MASSAGE_FORCES: Final = (5, 8, 10)
MASSAGE_MINUTES: Final = (10, 20, 30)
MEMORY_RECALL: Final = (0x0311, 0x0313, 0x0315)
MEMORY_SAVE: Final = (0x0310, 0x0312, 0x0314)
LIGHT_OFF: Final = 0x0500
LIGHT_COLOR: Final = 0x0501
LIGHT_SAVE: Final = 0x050F
LIGHT_TIME: Final = 0x1101
LIGHT_TIMES: Final = (10, 120)
HEAT_OFF: Final = 0x7000
# Countdown, function with weekdays, and delete, of the wake-up and sleep clocks.
CLOCKS: Final = ((0x0410, 0x0411, 0x0412), (0x0413, 0x0414, 0x0415))
SLEEP_CLOCK_FUNCTION: Final = 3

LIGHT_SAVE_DELAY_MS: Final = 500
CLOCK_DELAY_MS: Final = 150
FORCE_DELAY_MS: Final = {"all": 100, "head": 200, "foot": 200}


@dataclass(frozen=True, slots=True, kw_only=True)
class App:
    """How one app presses and releases Up and Down."""

    bed_type: str
    label: str
    # Repeats a held press this often; None sends it once.
    refresh_ms: int | None = None
    # When each STOP follows the release.
    release_ms: tuple[int, ...]
    # Every release stops all motors instead of the one that moved.
    stops_all: bool = False
    subscribes: bool = True


RMT_RELAX: Final = App(bed_type="rmt_relax", label="RMT-Relax", release_ms=(120,))
CHEERS_RELAX: Final = App(
    bed_type="cheers_relax",
    label="芝华仕智能床-Z系",
    refresh_ms=100,
    release_ms=(0, 20, 40),
    stops_all=True,
)
GERBRSI: Final = App(
    bed_type="gerbrsi", label="博蕊斯", release_ms=(0, 20, 40), subscribes=False
)


@dataclass(frozen=True, slots=True)
class Axis:
    key: str
    label: str
    translation_key: str
    up: int
    down: int
    stop: int


# Up, down and stop codes of one motor, all of them, or motors 1 and 3.
_ALL: Final = (0x0110, 0x0111, STOP)
_M1: Final = (0x0101, 0x0102, 0x0100)
_M2: Final = (0x0105, 0x0106, 0x0104)
_M3: Final = (0x0109, 0x010A, 0x0108)
_M4: Final = (0x010D, 0x010E, 0x010C)
_M13: Final = (0x0114, 0x0115, STOP)

# What an app's picture shows a motor move: its label and cover name.
_PARTS: Final = {
    "all_motors": ("all motors", "all_motors"),
    "motor": ("one motor", "moteck_single_motor"),
    "storage_platform": ("storage platform", "storage_platform"),
    "back": ("back", "back"),
    "feet": ("feet", "feet"),
    "head": ("head", "head"),
    "neck": ("neck", "neck"),
    "waist": ("waist", "waist"),
    "middle": ("middle", "easyctrl_middle"),
    "head_back": ("head + back", "head_back"),
    "left_back": ("left back", "easyctrl_left_back"),
    "right_back": ("right back", "right_back"),
    "both_backs": ("both backs", "both_backs"),
    "seat_1": ("seat 1", "easyctrl_seat_1"),
    "seat_2": ("seat 2", "easyctrl_seat_2"),
    "seat_3": ("seat 3", "easyctrl_seat_3"),
    "back_middle_feet": ("back + middle + feet", "relax_remote_back_middle_feet"),
    "head_back_middle": ("head + back + middle", "relax_remote_head_back_middle"),
    "head_back_feet": ("head + back + feet", "relax_remote_head_back_feet"),
    "back_feet": ("back + feet", "relax_remote_back_feet"),
    "back_middle": ("back + middle", "relax_remote_back_middle"),
}


def _axes(**parts: tuple[int, int, int]) -> tuple[Axis, ...]:
    return tuple(Axis(key, *_PARTS[key], *codes) for key, codes in parts.items())


_SINGLE: Final = _axes(motor=_ALL)
_STORAGE: Final = _axes(storage_platform=_ALL)
_TWO: Final = _axes(all_motors=_ALL, back=_M1, feet=_M2)
_HEAD: Final = _axes(all_motors=_ALL, back=_M1, feet=_M2, head=_M3)
_NECK: Final = _axes(all_motors=_ALL, back=_M1, feet=_M2, neck=_M3)
_WAIST: Final = _axes(all_motors=_ALL, back=_M1, waist=_M3, feet=_M2)
_WAIST_LAST: Final = _axes(all_motors=_ALL, back=_M1, feet=_M2, waist=_M3)
_SPLIT_BACK: Final = _axes(all_motors=_ALL, left_back=_M1, feet=_M2, right_back=_M3)
_TWO_SEATS: Final = _axes(all_motors=_ALL, seat_1=_M1, seat_2=_M2)
_THREE_SEATS: Final = _axes(all_motors=_ALL, seat_1=_M1, seat_2=_M2, seat_3=_M3)
_HEAD_BACK: Final = _axes(all_motors=_ALL, head_back=_M1, feet=_M2)
_HEAD_BACK_MIDDLE: Final = _axes(all_motors=_ALL, head_back=_M1, feet=_M2, middle=_M3)
_BOTH_BACKS: Final = _axes(
    all_motors=_ALL, both_backs=_M13, right_back=_M1, feet=_M2, left_back=_M3
)
_FOUR: Final = _axes(all_motors=_ALL, back=_M1, feet=_M2, head=_M3, middle=_M4)
# Sofas join different parts on one motor.
_SOFA_HEAD: Final = _axes(all_motors=_ALL, head=_M1, back_middle_feet=_M2)
_SOFA_FEET: Final = _axes(all_motors=_ALL, feet=_M1, head_back_middle=_M2)
_SOFA_MIDDLE: Final = _axes(all_motors=_ALL, middle=_M1, head_back_feet=_M2)
_SOFA_HEAD_MIDDLE: Final = _axes(all_motors=_ALL, head=_M1, middle=_M2, back_feet=_M3)
_SOFA_FEET_HEAD: Final = _axes(all_motors=_ALL, feet=_M1, back_middle=_M2, head=_M3)
_SOFA_MIDDLE_FEET: Final = _axes(all_motors=_ALL, middle=_M1, back=_M2, feet=_M3)


@dataclass(frozen=True, slots=True, kw_only=True)
class Page:
    """The buttons of one control page."""

    # Up, Stop and Down are taps: a press runs until Stop, and there is no Flat.
    taps: bool = False
    presets: Mapping[str, int] = field(default_factory=dict)
    memory: int = 0
    # The massage modes of each zone. Timed modes run for a chosen time and force.
    massage: Mapping[str, tuple[int, ...]] = field(default_factory=dict)
    timed_massage: bool = False
    heat: tuple[int, ...] = ()
    # A lamp button that always sends the same frame, or a color light.
    light: Literal["button", "color"] | None = None


_SNORE: Final = {"anti_snore": 0x0301}
_TV: Final = {"tv": 0x0302}
_ZERO_G: Final = {"zero_g": 0x0303}
_ZERO_G_4: Final = {"zero_g": 0x0304}
_HEAD_FOOT: Final = {"head": (0x0201, 0x0202, 0x0203), "foot": (0x0204, 0x0205, 0x0206)}
_ZONES: Final = {**_HEAD_FOOT, "all": (0x0207, 0x0208, 0x0209)}
_HEAT: Final = (0x7001, 0x7002)

# The pages RMT-Relax and CHEERS Z series share.
_PAGES: Final[dict[str, Page]] = {
    "One": Page(),
    "Two": Page(memory=2, massage=_HEAD_FOOT, light="button"),
    "Three": Page(presets=_SNORE | _TV | _ZERO_G, memory=2, light="button"),
    "Four": Page(
        presets=_SNORE | _TV | _ZERO_G, memory=2, massage=_HEAD_FOOT, light="button"
    ),
    "Five": Page(),
    "Six": Page(presets=_SNORE | _ZERO_G, memory=1, massage=_HEAD_FOOT),
    "Seven": Page(presets=_ZERO_G, memory=2, massage=_HEAD_FOOT),
}
_RMT_PAGES: Final = _PAGES | {
    "ThreeM": Page(presets=_SNORE | _TV | _ZERO_G, memory=3),
    "Eight": Page(presets=_SNORE | _TV | _ZERO_G, memory=2),
    "Inclinebed": Page(taps=True),
}
_CHEERS_PAGES: Final = _PAGES | {
    "Eight": Page(
        presets={"deep_sleep": 0x0301, "sleep": 0x0380} | _TV | _ZERO_G, memory=2
    ),
}
_GERBRSI_PAGES: Final = {
    "One": Page(
        presets=_SNORE | _TV | _ZERO_G,
        memory=2,
        massage=_ZONES,
        timed_massage=True,
        light="color",
    ),
    "Two": Page(presets=_SNORE | _TV | _ZERO_G_4, memory=2, light="color"),
    "Three": Page(presets=_SNORE | _TV | _ZERO_G_4, memory=2),
    "Seven": Page(),
    "Eight": Page(memory=2, massage=_HEAD_FOOT, light="color"),
    "Nine": Page(presets=_SNORE | _ZERO_G, memory=1, massage=_HEAD_FOOT),
    "Thirteen": Page(presets=_ZERO_G, memory=2, massage=_HEAD_FOOT),
    "Fourteen": Page(
        presets=_SNORE | _TV | _ZERO_G, memory=2, massage=_HEAD_FOOT, light="color"
    ),
    "Fifteen": Page(
        presets=_SNORE | _TV | _ZERO_G, memory=2, massage=_ZONES, timed_massage=True
    ),
    # Sofas.
    "Ten": Page(memory=2, massage={"all": (0x0201, 0x0202)}, heat=_HEAT, light="color"),
    "TenOne": Page(memory=2, massage={"all": (0x0201, 0x0202)}, heat=_HEAT, light="color"),
    "Eleven": Page(memory=2, light="color"),
    "ElevenOne": Page(memory=2, light="color"),
    "Twelve": Page(memory=2),
    "TwelveOne": Page(memory=2),
    "FourteenOne": Page(memory=2, heat=(0x7001, 0x7003)),
    "SofaoneML3Btn": Page(memory=2, massage={"all": (0x0201,)}, light="color"),
    "Threepush": Page(memory=2),
    "Twopush": Page(memory=2),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Model:
    """One company ID of one app."""

    app: App
    number: int
    name: str
    page_name: str
    page: Page
    axes: tuple[Axis, ...]
    # Brightness or color, a time and Save.
    light_settings: bool = False
    password: bool = False
    clocks: bool = False
    seat: bool = False

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="stream" if self.app.refresh_ms else "latched")

    @property
    def motor_count(self) -> int:
        """The motors the app can move alone, or one."""
        singles = {codes[0] for codes in (_M1, _M2, _M3, _M4)}
        return sum(axis.up in singles for axis in self.axes) or 1

    def axis(self, key: str) -> Axis | None:
        return next((axis for axis in self.axes if axis.key == key), None)

    def release(self, axis: Axis, *, up: bool) -> tuple[tuple[int, ...], int]:
        """When the STOP frames follow a release, and their code."""
        if self.page.taps:
            return (0,), axis.stop
        if self.app is CHEERS_RELAX and self.page_name == "Four" and up:
            return (120,), axis.stop
        return self.app.release_ms, STOP if self.app.stops_all else axis.stop

    @property
    def label(self) -> str:
        """The model as setup lists it: its app name, ID and what it controls."""
        parts = [axis.label for axis in self.axes if axis.key != "all_motors"]
        extras = [
            ("password", self.password),
            ("presets", self.page.presets),
            ("massage", self.page.massage),
            ("heat", self.page.heat),
            ("color light", self.page.light == "color"),
            ("light", self.page.light == "button" or self.page.light is None and self.light_settings),
            (f"{self.page.memory} memories" if self.page.memory > 1 else "1 memory", self.page.memory),
        ]
        details = "; ".join([", ".join(parts), *(name for name, offered in extras if offered)])
        return f"{self.name or 'Unnamed model'} ({self.number}): {details}"


_Row = tuple[int, str, str, tuple[Axis, ...]]

# fmt: off
_RMT_ROWS: Final[tuple[_Row, ...]] = (
    (1, "RMT-TwoMotor", "One", _TWO),
    (2, "BA201A", "Three", _TWO),
    (3, "B", "Seven", _TWO),
    (4, "2C", "Two", _TWO),
    (5, "BG203M", "Six", _TWO),
    (6, "RMT-ThreeMotor", "One", _HEAD),
    (7, "3A", "Three", _HEAD),
    (8, "3B", "Seven", _HEAD),
    (9, "3C", "Two", _HEAD),
    (10, "3D", "Six", _HEAD),
    (11, "RMT-TwoMotor", "Four", _TWO),
    (12, "RMT-ThreeMotor-Function", "Four", _HEAD),
    (13, "RMT-Y-Bed", "One", _SPLIT_BACK),
    (14, "RMT-Storage_Bed", "Inclinebed", _STORAGE),
    (15, "RMT-OneMotor", "Five", _SINGLE),
    (16, "RMT-Storage_Bed", "Inclinebed", _STORAGE),
    (17, "BA201A", "Three", _TWO),
    (22, "BH200", "One", _TWO),
    (23, "BA200", "One", _TWO),
    (24, "BH200", "One", _TWO),
    (25, "BT300", "One", _SPLIT_BACK),
    (26, "BH200", "One", _TWO),
    (27, "", "Three", _TWO),
    (28, "BG200M", "Two", _TWO),
    (29, "BG200M", "Two", _TWO),
    (30, "BG200M", "Six", _TWO),
    (31, "BG200A", "Three", _WAIST_LAST),
    (32, "", "Two", _TWO),
    (33, "", "Three", _TWO),
    (34, "BH200A", "Three", _TWO),
    (35, "", "Two", _HEAD),
    (36, "", "Two", _HEAD),
    (37, "", "Three", _HEAD),
    (38, "", "One", _TWO),
    (39, "BG200", "One", _TWO),
    (43, "BA201A", "ThreeM", _TWO),
    (61, "", "Eight", _TWO),
    (127, "", "Three", _TWO),
    (128, "BG200M", "Two", _TWO),
    (129, "BG200M", "Two", _TWO),
    (130, "BG200M", "Six", _TWO),
    (131, "BG200A", "Three", _TWO),
    (132, "", "Two", _TWO),
    (134, "BH200A", "Three", _TWO),
    (135, "", "Two", _HEAD),
    (136, "", "Two", _HEAD),
    (137, "", "Three", _HEAD),
    (138, "", "One", _TWO),
    (139, "BG200", "One", _TWO),
    (222, "BH200", "One", _TWO),
    (224, "BH200", "One", _TWO),
    (226, "BH200", "One", _TWO),
    (233, "", "Three", _TWO),
    (623, "BA200", "One", _TWO),
    (725, "BT300", "One", _SPLIT_BACK),
    (1066, "Sofa-Three-seat", "One", _THREE_SEATS),
    (1077, "Sofa-One-seat", "Five", _SINGLE),
    (1084, "Sofa-Two-seat", "One", _TWO_SEATS),
)
_CHEERS_ROWS: Final[tuple[_Row, ...]] = (
    (2, "BA201A", "Three", _TWO),
    (3, "B", "Seven", _TWO),
    (4, "2C", "Two", _TWO),
    (5, "BG203M", "Six", _TWO),
    (6, "RMT-ThreeMotor", "One", _NECK),
    (7, "3A", "Three", _NECK),
    (8, "3B", "Seven", _NECK),
    (9, "BP300D", "Eight", _WAIST),
    (10, "3D", "Six", _NECK),
    (11, "RMT-TwoMotor", "Four", _TWO),
    (12, "RMT-ThreeMotor-Function", "Four", _NECK),
    (13, "RMT-Y-Bed", "One", _SPLIT_BACK),
    (14, "RMT-Storage_Bed", "Five", _STORAGE),
    (15, "RMT-OneMotor", "Five", _SINGLE),
    (22, "BH200", "One", _TWO),
    (23, "BA200", "One", _TWO),
    (24, "BH200", "One", _TWO),
    (25, "BT300", "One", _SPLIT_BACK),
    (26, "BH200", "One", _TWO),
    (27, "", "Three", _TWO),
    (28, "", "Two", _TWO),
    (29, "BG200M", "Two", _TWO),
    (30, "BG200M", "Six", _TWO),
    (31, "BP300D", "Eight", _WAIST),
    (32, "", "Two", _TWO),
    (33, "", "Three", _TWO),
    (34, "BH200A", "Three", _TWO),
    (35, "", "Two", _NECK),
    (36, "", "Two", _NECK),
    (37, "", "Three", _NECK),
    (38, "", "One", _TWO),
    (39, "BG200", "One", _TWO),
    (127, "", "Three", _TWO),
    (128, "", "Two", _TWO),
    (129, "BG200M", "Two", _TWO),
    (130, "BG200M", "Six", _TWO),
    (131, "BG200A", "Three", _TWO),
    (132, "", "Two", _TWO),
    (134, "BH200A", "Three", _TWO),
    (135, "", "Two", _NECK),
    (136, "", "Two", _NECK),
    (137, "", "Three", _NECK),
    (138, "", "One", _TWO),
    (139, "BG200", "One", _TWO),
    (222, "BH200", "One", _TWO),
    (224, "BH200", "One", _TWO),
    (226, "BH200", "One", _TWO),
    (233, "", "Three", _TWO),
    (623, "BA200", "One", _TWO),
    (725, "BT300", "One", _SPLIT_BACK),
)
_GERBRSI_ROWS: Final[tuple[_Row, ...]] = (
    (1, "TwoMotor", "Seven", _HEAD_BACK),
    (2, "BA201A", "Two", _HEAD_BACK),
    (3, "B", "Thirteen", _HEAD_BACK),
    (4, "2C", "Eight", _HEAD_BACK),
    (5, "BG203M", "Nine", _HEAD_BACK),
    (6, "ThreeMotor", "Seven", _HEAD),
    (7, "3A", "Two", _HEAD),
    (8, "3B", "Thirteen", _HEAD),
    (9, "3C", "Eight", _HEAD),
    (10, "3D", "Nine", _HEAD),
    (11, "TwoMotor", "Fourteen", _HEAD_BACK),
    (12, "ThreeMotor-Function", "Fourteen", _HEAD),
    (13, "Y-Bed", "Seven", _SPLIT_BACK),
    (14, "Storage_Bed", "Seven", _STORAGE),
    (15, "OneMotor", "Seven", _SINGLE),
    (100, "Bed-TwoMotor", "One", _HEAD_BACK),
    (101, "Bed-TwoMotor", "Two", _HEAD_BACK),
    (102, "Bed-TwoMotor", "Three", _HEAD_BACK),
    (103, "Bed-ThreeMotor", "One", _HEAD),
    (104, "Bed-ThreeMotor", "Two", _HEAD),
    (105, "Bed-ThreeMotor", "Three", _HEAD),
    (106, "Bed-ThreeMotor", "One", _HEAD_BACK_MIDDLE),
    (107, "Bed-ThreeMotor", "Two", _HEAD_BACK_MIDDLE),
    (108, "Bed-ThreeMotor", "Three", _HEAD_BACK_MIDDLE),
    (109, "Bed-ThreeMotor", "One", _BOTH_BACKS),
    (110, "Bed-ThreeMotor", "Two", _BOTH_BACKS),
    (111, "Bed-ThreeMotor", "Three", _BOTH_BACKS),
    (112, "Bed-FourMotor", "One", _FOUR),
    (113, "Bed-FourMotor", "Two", _FOUR),
    (114, "Bed-FourMotor", "Three", _FOUR),
    (115, "Bed-TwoMotor", "Fifteen", _HEAD_BACK),
    (116, "Bed-ThreeMotor", "Fifteen", _HEAD),
    (117, "Bed-ThreeMotor", "Fifteen", _HEAD_BACK_MIDDLE),
    (118, "Bed-FourMotor", "Fifteen", _BOTH_BACKS),
    (1000, "Sofa-OneMotor-HML", "TenOne", _SINGLE),
    (1001, "Sofa-OneMotor-L", "ElevenOne", _SINGLE),
    (1002, "Sofa-OneMotor", "TwelveOne", _SINGLE),
    (1003, "Sofa-TwoMotor-HML", "Ten", _SOFA_HEAD),
    (1004, "Sofa-TwoMotor-L", "Eleven", _SOFA_HEAD),
    (1005, "Sofa-TwoMotor", "Twelve", _SOFA_HEAD),
    (1006, "Sofa-TwoMotor-HML", "Ten", _SOFA_FEET),
    (1007, "Sofa-TwoMotor-L", "Eleven", _SOFA_FEET),
    (1008, "Sofa-TwoMotor", "Twelve", _SOFA_FEET),
    (1009, "Sofa-TwoMotor-HML", "Ten", _SOFA_MIDDLE),
    (1010, "Sofa-TwoMotor-L", "Eleven", _SOFA_MIDDLE),
    (1011, "Sofa-TwoMotor", "Twelve", _SOFA_MIDDLE),
    (1012, "Sofa-ThreeMotor-HML", "Ten", _SOFA_HEAD_MIDDLE),
    (1013, "Sofa-ThreeMotor-L", "Eleven", _SOFA_HEAD_MIDDLE),
    (1014, "Sofa-ThreeMotor", "Twelve", _SOFA_HEAD_MIDDLE),
    (1015, "Sofa-ThreeMotor-HML", "Ten", _SOFA_FEET_HEAD),
    (1016, "Sofa-ThreeMotor-L", "Eleven", _SOFA_FEET_HEAD),
    (1017, "Sofa-ThreeMotor", "Twelve", _SOFA_FEET_HEAD),
    (1018, "Sofa-ThreeMotor-HML", "Ten", _SOFA_MIDDLE_FEET),
    (1019, "Sofa-ThreeMotor-L", "Eleven", _SOFA_MIDDLE_FEET),
    (1020, "Sofa-ThreeMotor", "Twelve", _SOFA_MIDDLE_FEET),
    (1021, "Sofa-FourMotor-HML", "Ten", _FOUR),
    (1022, "Sofa-FourMotor-L", "Eleven", _FOUR),
    (1023, "Sofa-FourMotor", "Twelve", _FOUR),
    (1024, "沙发-单电机-H", "FourteenOne", _SINGLE),
    (1025, "Sofa-OneMotor-ML", "SofaoneML3Btn", _SINGLE),
    (1066, "Sofa-Three-Push", "Threepush", _THREE_SEATS),
    (1084, "Sofa-Two-Push", "Twopush", _TWO_SEATS),
    (1501, "EC25 制冷", "FourteenOne", _SINGLE),
    (1502, "EC25 体感", "FourteenOne", _SINGLE),
    (1510, "EC24 制冷", "FourteenOne", _SINGLE),
)
# fmt: on


def _models(app: App, rows: tuple[_Row, ...], pages: Mapping[str, Page]) -> Mapping[int, Model]:
    return MappingProxyType(
        {
            number: Model(
                app=app,
                number=number,
                name=name,
                page_name=page,
                page=pages[page],
                axes=axes,
                light_settings=(
                    pages[page].light == "color"
                    if app is GERBRSI
                    else page in ("Two", "Three", "Four") or app is RMT_RELAX and page == "Eight"
                ),
                password=app is RMT_RELAX and number == 16,
                clocks=app is GERBRSI and number < 1000,
                seat=number >= 1000,
            )
            for number, name, page, axes in rows
        }
    )


MODELS: Final[Mapping[str, Mapping[int, Model]]] = {
    RMT_RELAX.bed_type: _models(RMT_RELAX, _RMT_ROWS, _RMT_PAGES),
    CHEERS_RELAX.bed_type: _models(CHEERS_RELAX, _CHEERS_ROWS, _CHEERS_PAGES),
    GERBRSI.bed_type: _models(GERBRSI, _GERBRSI_ROWS, _GERBRSI_PAGES),
}
# Curtains and a clothes airer that GERBRSI also controls.
NOT_BEDS: Final = frozenset({2000, 2001, 2002, 2005, 2006, 2007, 2010, 2011, 2012, 3001})


def choices(bed_type: str) -> dict[str, str]:
    """The models of one app, by saved protocol variant."""
    return {str(number): model.label for number, model in MODELS[bed_type].items()}


def model(bed_type: str, variant: str | None) -> Model | None:
    """The model saved as ``variant``."""
    return (
        MODELS[bed_type].get(int(variant))
        if variant and variant.isascii() and variant.isdecimal()
        else None
    )


def advertised(manufacturer_data: Mapping[int, bytes] | None) -> int | None:
    """The company ID the apps read: only the lowest one."""
    return min(manufacturer_data) if manufacturer_data else None
