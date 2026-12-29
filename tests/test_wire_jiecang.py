"""Independent P1, pre-v5, Drift and Dreamotion Smart wire examples."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.jiecang import DreamBed, Progressive, Smart, build
from tests.hold_lease_wire import leased_hold
from tests.jiecang_vectors import FROZEN_FRAMES

_FAMILY = "jiecang"
_BASE = "-0000-1000-8000-00805f9b34fb"
_G1 = ("0000ff01" + _BASE, "0000ff02" + _BASE, "0000ff06" + _BASE)
_G3 = ("0000fe61" + _BASE, "0000fe62" + _BASE, "0000fe63" + _BASE)
_SHARED = "88121427-11e2-52a2-4615-ff00dec16801"
_G2 = (_SHARED, _SHARED, "")
_SMART = ("6e40fe61-b5a3-f393-e0a9-e50e24dcca9e", "6e40fe62-b5a3-f393-e0a9-e50e24dcca9e", "")
_SHORT = "f1f14e004e7e"
_LONG = "f1f14e020000507e"
_UP = "f1f1010101037e"
_DOWN = "f1f1020101047e"
_DIVIDED_DOWN = "f1f102020000047e"
_HARDWARE = "f1f1000140417e"
_SOFTWARE = "f1f100024000427e"
_LIGHT = "f1f100020100037e"
_VIBRATION = "f1f1000108097e"
_ALARM = "f1f1000110117e"
_WAVE = [(1000, "f1f1000150517e"), (1200, _HARDWARE), (1400, _VIBRATION), (1600, _ALARM)]
_PHONE = [(0, _SOFTWARE), (800, _LIGHT), *_WAVE, (1800, _SOFTWARE)]
_HD = [(0, "f1f10000007e"), (1000, "f1f1000101027e"), *_WAVE[1:], (1800, _SOFTWARE)]
_RGB_OFF = "f1f1520733221164012c00507e"
_RGB_ON = "f1f1520733221164012c01517e"
_RELAY = "f1f10f020000117e"
_AUTO = "f1f1290200002b7e"
_RECONNECT = "reconnect:fault:link_loss"
type Sequence = list[tuple[int, str]]


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family=_FAMILY)


@pytest.fixture(params=(0, 1))
def instant(request: pytest.FixtureRequest) -> int:
    return request.param


def _pairs(queries: Sequence, delay: int = 0) -> Sequence:
    return [(delay + start + offset, frame) for start, frame in queries for offset in (0, 100)]


class Exchange:
    """Keep operation and reply ordinals when comparing command-relative timing."""

    def __init__(
        self,
        snapshot: wire_store.Snapshot,
        sid: str,
        instant: int,
        link: tuple[str, str, str],
        *,
        response: bool = True,
        rename_response: bool = True,
        subscribe_ms: int = 0,
    ) -> None:
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        self.info = info = case["info"]
        assert info["receiver"] == "model" and not info.get("interrupted_writes")
        self.rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        self.trace = wire_contract.timeline(case, snapshot["chars"], instant)
        self.writes: dict[str, Sequence] = defaultdict(list)
        self.subscriptions: list[tuple[str, int, str]] = []
        tx, rx, name = link
        for op in self.trace.operations:
            offset = op.at_ms - self.rows[op.command]["at_ms"]
            if op.kind == "notify":
                self.subscriptions.append((op.command, offset, op.characteristic))
                continue
            if op.command == "rename_device":
                assert op.characteristic == name and op.kind is rename_response
            else:
                assert op.characteristic == tx and op.kind is response
            self.writes[op.command].append((offset, op.payload.hex()))
        for at, trigger, kind, uuid, _, sub in self.trace.device:
            if kind == "disconnect":
                continue
            op = self.trace.operations[trigger - 1]
            assert (kind, uuid, at) == ("notify", rx, op.at_ms + (0 if op.kind == "notify" else 7))
            new_link = (
                _RECONNECT in self.rows
                and self.rows[op.command]["step"] >= self.rows[_RECONNECT]["step"]
            )
            assert self.subscriptions[sub] == (_RECONNECT if new_link else "connect", subscribe_ms, rx)

    def feedback(self, command: str, request: str, reply: str) -> list[tuple[str, object]]:
        for index, (at, trigger, kind, _, frame, _) in enumerate(self.trace.device, 1):
            if kind != "notify" or frame != reply:
                continue
            op = self.trace.operations[trigger - 1]
            if (op.command, op.payload.hex()) == (command, request):
                return [
                    (field, value)
                    for ms, n, _, field, value in self.trace.published
                    if (ms, n) == (at, index)
                ]
        pytest.fail(f"No {reply} triggered by {command} sending {request}")

    def lease(
        self,
        key: str,
        expiry: Sequence,
        stop: Sequence,
        *,
        interval: int = 100,
        counts: tuple[int, int] = (20, 14),
    ) -> None:
        for name, end, count, releases in (
            ("lease:expire", 2000, counts[0], expiry),
            ("lease:stop", 1350, counts[1], stop),
        ):
            row = self.rows[name]
            assert row["call"]["mode"] == "stream" and row["call"]["renew_after_ms"] == 800
            assert (row["ended_ms"], row["before_release"]) == (end, count)
            assert self.writes[name] == [(i * interval, key) for i in range(count)] + releases

    def drop(self, offset: int, elapsed: int, error: str, presses: Sequence) -> None:
        fault = self.rows["fault:link_loss"]
        assert fault["intended"] and (fault["error"], fault["elapsed_ms"]) == (error, elapsed)
        assert self.writes["fault:link_loss"] == presses
        assert [
            fault["at_ms"] + offset,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in self.trace.device
        assert self.rows[_RECONNECT]["call"]["first_handle"] == 257


@pytest.mark.parametrize("app", ["dreamask", "dreamotion", "dreamhd"])
@pytest.mark.parametrize(
    "selection", ["standard_2:g1", "standard_2:g3", "standard_3_neck:g1", "standard_4_legacy:g1"]
)
def test_dream_reports_keys_and_timing(snapshot, instant, app, selection) -> None:
    g3 = selection.endswith("g3")
    link = _G3 if g3 else _G1
    x = Exchange(snapshot, f"jiecang_app:{app}:{selection}", instant, link)
    hd = app == "dreamhd"
    assert x.info["time_controls"] == ["alarm"]
    boot = _pairs(_HD if hd else _PHONE, 1000)
    clock = ("f1f1500738010205030407a57e", "f1f150073807100402133af97e")[instant]
    assert x.writes["connect"] == [*boot[:-2], (2707, clock), *boot[-2:]]
    x.feedback("connect", _ALARM, "f2f25000507e")
    subs = [("connect", 0, link[1])]
    if g3:
        subs.append(("connect", 4000, link[2]))
    if g3 and app == "dreamask":
        x.drop(350, 450, "ConnectionError", [(i * 100, _UP) for i in range(4)])
        subs += [(_RECONNECT, 0, link[1]), (_RECONNECT, 4000, link[2])]
        later = ("f1f150073801020503042dcb7e", "f1f1500738071004021424e47e")[instant]
        assert x.writes[_RECONNECT] == [*boot[:-2], (2707, later), *boot[-2:]]
        assert ("light_timer_option", "1800") in x.feedback(
            _RECONNECT, _LIGHT, "f2f252070080ff640708004b7e"
        )
    assert x.subscriptions == subs
    rename = "01fc0703426564" if g3 else "426564"
    assert x.writes["rename_device"] == [(0, rename), (507, rename)]

    feature = "f2f20e010a197e" if hd else "f2f20e0107167e"
    assert ("jiecang_capabilities_known", True) in x.feedback("connect", _SOFTWARE, feature)
    rgb = x.feedback("connect", "f1f10000007e" if hd else _LIGHT, "f2f2520733221164012c01517e")
    assert ("under_bed_lights_rgb", [17, 34, 51]) in rgb
    assert ("light_timer_option", "300") in rgb and ("light_level", 100) in rgb
    assert x.writes["lights_toggle"] == (
        [(0, _RGB_OFF), (107, _SHORT), (214, "f1f10f000f7e"), (321, _SHORT)]
        if hd
        else [(0, _RGB_OFF), (157, _RELAY), (244, _SHORT), (251, _LONG)]
    )
    assert x.writes["lights_on"] == [(0, _RGB_ON)]
    assert x.writes["lights_off"] == [(0, _RGB_OFF)]
    assert x.writes["light_color"] == [(0, "f1f152070080ff64012c00697e")]
    assert x.writes["set_automatic_light_on"] == (
        [(0, _AUTO), (107, _SHORT)] if hd else [(0, _AUTO)]
    )
    human = "f2f2530101557e" if hd else "f2f2530100547e"
    assert ("automatic_light", True) in x.feedback("set_automatic_light_on", _AUTO, human)

    tap = (107, _SHORT) if hd else (807, _LONG)
    assert x.writes["preset_yoga"] == [(0, "f1f1280200002a7e"), tap]
    assert x.writes["memory_recall_1"] == [(0, "f1f10b01010d7e" if hd else "f1f10b0200000d7e"), tap]
    assert x.writes["memory_program_1"] == [
        (t, "f1f10a01010c7e" if hd else "f1f10a0200000c7e") for t in (0, 30, 60)
    ]
    assert x.writes["wake_routine"] == [(800 + 30 * i, "f1f10801010a7e") for i in range(5)] + (
        [(927, _SHORT)] if hd else [(1690, _LONG), (1720, _LONG)]
    )
    alarm = "f1f151080100000700020000637e" if hd else "f1f1510801012a061e030203b17e"
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    assert (
        "jiecang_alarm",
        {
            "enabled": True,
            "hour": 7 if hd else 6,
            "minute": 0 if hd else 30,
            "wake": "zero_g" if hd else "memory_1",
            "back_level": 0 if hd else 2,
            "leg_level": 0 if hd else 3,
            "weekdays": [False] * 7 if hd else [True, False, True, False, True, False, False],
        },
    ) in x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:])

    if hd:
        tail = [(907, _UP), (1014, _SHORT)]
        x.lease(_DOWN, [(2100, _SHORT)], [(1350, _SHORT), (1357, _SHORT)])
    elif app == "dreamotion":
        tail = [(907, _UP), (1014, _SHORT), (1714, _LONG)]
        x.lease(
            _DOWN,
            [(2100, _SHORT), (2800, _LONG)],
            [(1350, _SHORT), (1357, _LONG), (1364, _SHORT), (2064, _LONG)],
        )
    else:
        tail = [(957, _LONG), (1057, _LONG)]
        x.lease(
            _DOWN,
            [(2050, _LONG), (2150, _LONG)],
            [(1350, _LONG), (1357, _LONG), (1364, _LONG), (1464, _LONG)],
        )
    assert x.writes["back_up"] == [(i * 100, _UP) for i in range(10)] + tail
    if selection.startswith("standard_2"):
        assert x.writes["cover:both_open"][0] == (0, "f1f1050101077e")
        assert x.rows["head_up"]["intended"]
    else:
        assert x.writes["head_up"][0] == (0, "f1f11901011b7e")
    if selection.startswith("standard_4"):
        assert x.writes["lumbar_down"][0] == (0, "f1f11c01011e7e")
    else:
        assert x.rows["lumbar_down"]["intended"]


def test_dreamask_divided_sides_and_silent_settings(snapshot, instant) -> None:
    x = Exchange(snapshot, "jiecang_app:dreamask:standard_4_bilateral:g1", instant, _G1)
    for axis, up, down in (
        ("back", "f1f101020000037e", _DIVIDED_DOWN),
        ("right_back", "f1f120020000227e", "f1f121020000237e"),
        ("both_backs", "f1f123020000257e", "f1f124020000267e"),
        ("legs", "f1f103020000057e", "f1f104020000067e"),
        ("right_legs", "f1f12a0200002c7e", "f1f12b0200002d7e"),
        ("both_legs", "f1f12c0200002e7e", "f1f12d0200002f7e"),
    ):
        for action, key in (("open", up), ("close", down)):
            assert x.writes[f"cover:{axis}_{action}"] == [
                *((100 * i, key) for i in range(10)),
                (957, _LONG),
                (1057, _LONG),
            ]
    x.lease(
        _DIVIDED_DOWN,
        [(2050, _LONG), (2150, _LONG)],
        [(1350, _LONG), (1357, _LONG), (1364, _LONG), (1464, _LONG)],
    )
    assert x.writes["massage_right_3"] == [(0, "f1f122020004287e"), (807, _LONG)]
    assert ("massage_right_intensity", 3) in x.feedback(
        "massage_right_3", "f1f122020004287e", "000006000400040000"
    )
    assert x.writes["massage_off"] == [(0, "f1f111020000137e")]
    assert x.writes["stop_wake_routine"] == [(0, "f1f11101081a7e")]
    for name in ("massage_foot_down", "massage_foot_up", "light_color"):
        assert x.rows[name]["intended"] and not x.writes[name]

    silent = Exchange(snapshot, "jiecang_app", instant, _G1)
    for action in ("lights_toggle", "lights_on", "lights_off"):
        assert silent.writes[action] == [(0, _LIGHT), (100, _LIGHT)]
        assert silent.rows[action]["intended"]
        assert (
            silent.rows[action]["detail"]
            == "No light state received; preserving unknown color and timer settings"
        )
    assert silent.rows["preset_yoga"]["intended"] and not silent.writes["preset_yoga"]
    assert silent.writes["alarm:enabled"] == [(0, "f1f1510801012a061e030203b17e")]


def test_legacy_write_only_remote_and_all_pre_v5_literals(snapshot, instant) -> None:
    x = Exchange(snapshot, "jiecang", instant, _G3)
    assert not x.trace.device and not x.trace.published and not x.subscriptions
    assert x.info["no_lease"] and not x.info["time_controls"]
    assert {op.payload.hex() for op in x.trace.operations} == FROZEN_FRAMES["legacy"]
    assert x.writes["head_up"] == [(i * 57, _UP) for i in range(25)] + [(1375, _SHORT)]
    assert x.writes["memory_program_3"] == [(0, "f1f1170101197e")]
    assert x.writes["memory_recall_3"] == [(i * 107, "f1f11801011a7e") for i in range(3)]
    assert x.writes["massage:limits"][11:13] == [(77, "f1f11202080a267e"), (84, "f1f11202080a267e")]
    assert x.writes["massage:limits"][-3:] == [
        (154, "f1f11402080a287e"),
        (161, "f1f11402080a287e"),
        (168, "f1f11101081a7e"),
    ]
    assert x.writes["lease:expire"] == [(i * 57, _UP) for i in range(5)] + [(260, _SHORT)]
    assert x.writes["lease:stop"] == [(i * 57, _UP) for i in range(3)] + [
        (140, _SHORT),
        (147, _SHORT),
    ]


def _scheduled(
    x: Exchange,
    instant: int,
    clocks: tuple[str, str],
    alarm: str,
    action: str,
    days: set[int],
) -> None:
    assert x.info["time_controls"] == ["clock", "alarm"]
    assert x.writes["sync_clock"] == [(0, clocks[instant])]
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    state = dict(x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:]))["alarm"]
    assert isinstance(state, dict)
    assert state["enabled"] is True and (state["hour"], state["minute"], state["wake"]) == (
        7,
        30,
        action,
    )
    assert state["weekdays"] == [day in days for day in range(7)]


def test_dreamotion_108_differs_from_105_at_release_and_preset_boundaries(snapshot, instant) -> None:
    current = Exchange(snapshot, "jiecang_app:dreamotion_108:standard_2:g1", instant, _G1)
    previous = Exchange(snapshot, "jiecang_app:dreamotion:standard_2:g1", instant, _G1)
    assert current.writes["back_up"] == [(0, _UP), (57, _LONG), (157, _LONG)]
    assert current.writes["timed:back_up"] == [
        (0, _UP), (100, _UP), (200, _UP), (300, _UP), (400, _LONG), (500, _LONG),
    ]
    assert previous.writes["back_up"] == [(i * 100, _UP) for i in range(10)] + [
        (907, _UP), (1014, _SHORT), (1714, _LONG),
    ]
    assert current.writes["preset_flat"] == [(0, "f1f10801010a7e"), (507, _LONG)]
    assert previous.writes["preset_flat"] == [(0, "f1f10801010a7e"), (807, _LONG)]
    assert current.writes["hold_flat"] == [(i * 100, "f1f10801010a7e") for i in range(10)]
    current.lease(_DOWN, [(2050, _LONG), (2150, _LONG)], [(1350, _LONG), (1450, _LONG)])
    assert current.info["time_controls"] == ["clock", "alarm"]
    clock = ("f1f1500738010205030410ae7e", "f1f1500738071004021407c77e")[instant]
    assert current.writes["sync_clock"] == [(0, clock)]
    assert current.writes["alarm:enabled"] == [(0, "f1f1510801012a061e030203b17e")]
    assert current.writes["button:dreamotion_refresh_light"] == _pairs([(0, _SOFTWARE), (200, _LIGHT)])


def test_dreamotion_108_split_wake_is_separate_from_g2_startup(snapshot, instant) -> None:
    split = Exchange(snapshot, "jiecang_app:dreamotion_108:split_series:g3", instant, _G3)
    assert split.writes["wake:memory_2"] == [
        (start + delay, frame)
        for start, frame, delays in (
            (0, "f1f1120208021e7e", (0, 30, 60)), (90, _SHORT, (0, 30, 60)),
            (180, "f1f1220208022e7e", (0, 30, 60)), (270, _SHORT, (0, 30, 60)),
            (500, "f1f114020804227e", (0, 30, 60)), (590, _SHORT, (0, 30, 60)),
            (800, "f1f10d0200000f7e", (0, 30, 60, 90, 120)), (1390, _LONG, (0, 30)),
        )
        for delay in delays
    ]
    # The two reported split zones are both backs, even after the foot wakes.
    split.feedback("wake:memory_2", "f1f114020804227e", "000006000200020040")
    shared = Exchange(snapshot, "jiecang_app:dreamotion_108:standard_2:g2", instant, _G2)
    assert shared.subscriptions == [("connect", 0, _SHARED)]
    assert not shared.writes["connect"] and not shared.writes["rename_device"]
    assert shared.writes["back_up"] == [(0, _UP), (57, _LONG), (157, _LONG)]


def test_dreamotion_108_prefers_no_response_on_dual_property_characteristics(snapshot, instant) -> None:
    exchange = Exchange(
        snapshot,
        "jiecang_app:dreamotion_108:standard_2:g1_then_g2",
        instant,
        (_SHARED, _SHARED, _G1[2]),
        response=False,
        rename_response=False,
    )
    assert exchange.writes["back_up"] == [(0, _UP), (57, _LONG), (157, _LONG)]
    assert exchange.writes["rename_device"] == [(0, "426564"), (507, "426564")]


def test_dreamotion_108_g1_name_format_on_the_last_name_channel(snapshot, instant) -> None:
    sid = "jiecang_app:dreamotion_108:standard_2:g1_then_g3"
    mixed = Exchange(snapshot, sid, instant, _G3)
    assert mixed.writes["rename_device"] == [(0, "426564"), (507, "426564")]
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route("jiecang_app", None, sid, layout, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, DreamBed)
    recipe.bed.rename(b"1234567890")
    with pytest.raises(ValueError):
        recipe.bed.rename(b"\x01\xfc\x07\x03Bed")


async def test_dreamotion_108_leased_flat_ends_without_a_release_frame() -> None:
    interval = await leased_hold(
        "jiecang_app:dreamotion_108:standard_2:g1",
        lambda controller: controller.hold_control("flat", 200),
        end_after_s=0.65, end="expire",
    )
    assert [(write.at_ms, write.data.hex()) for write in interval.held] == [
        (i * 100, "f1f10801010a7e") for i in range(7)
    ]
    assert not interval.after


@pytest.mark.parametrize("sid", ["beyosa", "beyosa:g3", "beyosa:rgb", "beyosa:four_motor_split"])
def test_beyosa_features_and_relay(snapshot, instant, sid) -> None:
    g3 = sid == "beyosa:g3"
    split = sid == "beyosa:four_motor_split"
    x = Exchange(snapshot, sid, instant, _G3 if g3 else _G1, response=not g3)
    assert x.subscriptions == [("connect", 0, _G3[1] if g3 else _G1[1])]
    rename = "01fc0703426564" if g3 else "426564"
    assert x.writes["rename_device"] == [(0, rename), (507, rename)]
    clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
    assert x.writes["connect"] == _pairs(_PHONE) + ([(1907, clock)] if split else [])
    x.lease(
        "f1f101020000037e" if split else _UP,
        [(2050, _LONG), (2150, _LONG)],
        [(1400, _LONG), (1500, _LONG)],
    )
    if not split and sid != "beyosa:rgb":
        for name in ("preset_yoga", "preset_tv", "memory_program_1", "sync_clock"):
            assert x.rows[name]["intended"] and not x.writes[name]
        assert x.writes["preset_flat"] == [(0, "f1f10801010a7e"), (800, _LONG)]
        return
    assert ("beyosa_software", [2, 255, 36]) in x.feedback("connect", _SOFTWARE, "f2f20e02ff24337e")
    assert x.writes["preset_tv"] == [(0, "f1f1180200001a7e"), (800, _LONG)]
    assert x.writes["memory_recall_3"] == [(0, "f1f135020000377e"), (800, _LONG)]
    if split:
        assert x.writes["cover:right_legs_open"] == [
            (0, "f1f12a0200002c7e"),
            (50, _LONG),
            (150, _LONG),
        ]
        assert x.writes["lights_toggle"] == [(0, _RELAY), (80, _SHORT), (87, _LONG)]
        assert x.rows["light_color"]["intended"] and not x.writes["light_color"]
        assert x.writes["massage_right_3"] == [(0, "f1f122020004287e"), (800, _LONG)]
        _scheduled(
            x,
            instant,
            ("f1f1500738010205030412b07e", "f1f1500738071004021409c97e"),
            "f1f15108010182071e030200077e",
            "memory_1",
            {0, 6},
        )
    else:
        assert x.rows["lights_toggle"]["intended"] and not x.writes["lights_toggle"]
        assert x.writes["lights_off"] == [(0, "f1f1520733221137025800507e")]
        assert ("light_timer_option", "600") in x.feedback(
            "connect", _LIGHT, "f2f2520733221137025801517e"
        )
        assert ("automatic_light", True) in x.feedback(
            "set_automatic_light_on", _AUTO, "f2f2530100547e"
        )


@pytest.mark.parametrize("sid", ["duroflex_wave", "duroflex_wave:g3", "duroflex_wave:top_split"])
def test_wave_requires_layout_and_uses_live_toggle_state(snapshot, instant, sid) -> None:
    g3 = sid == "duroflex_wave:g3"
    split = sid == "duroflex_wave:top_split"
    x = Exchange(snapshot, sid, instant, _G3 if g3 else _G1, response=g3)
    clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
    assert x.writes["connect"] == _pairs(_WAVE) + ([(1707, clock)] if split else [])
    assert x.subscriptions == (
        [("connect", 0, _G3[1]), ("connect", 3000, _G3[2])] if g3 else [("connect", 0, _G1[1])]
    )
    x.feedback("connect", _HARDWARE, "f2f20f0100107e")
    x.lease(_DOWN, [(2100, _SHORT)], [(1450, _SHORT)], counts=(21, 14))
    if split:
        assert x.writes["cover:right_back_open"] == [(0, "f1f1200101227e"), (100, _SHORT)]
        assert x.writes["cover:both_backs_open"] == [(0, "f1f1230101257e"), (100, _SHORT)]
        assert ("massage_right_intensity", 3) in x.feedback(
            "massage_right_3", "f1f122020804307e", "000006000400040000"
        )
        for name, enabled in (("lights_toggle", False), ("lights_on", True), ("lights_off", False)):
            assert x.writes[name] == [(0, "f1f10f000f7e"), (100, _SHORT)]
            report = "000005000000000040" if enabled else "000005000000000000"
            assert ("under_bed_lights_on", enabled) in x.feedback(name, "f1f10f000f7e", report)
        _scheduled(
            x,
            instant,
            ("f1f1500738010205030409a77e", "f1f1500738071004021400c07e"),
            "f1f1510801018a071e040203137e",
            "memory_2",
            {0, 2, 6},
        )
    else:
        for name in ("lights_on", "massage_off", "sync_clock"):
            assert x.rows[name]["intended"] and not x.writes[name]


@pytest.mark.parametrize(
    "sid", ["neomotion", "neomotion:g2", "neomotion:g3", "neomotion:legacy_split_divided"]
)
def test_neomotion_shared_transport_and_split_settings(snapshot, instant, sid) -> None:
    g2, g3 = sid == "neomotion:g2", sid == "neomotion:g3"
    link = _G2 if g2 else _G3 if g3 else _G1
    x = Exchange(snapshot, sid, instant, link, response=g2)
    assert x.subscriptions == [("connect", 0, link[1])] + (
        [("connect", 3000, link[2])] if g3 else []
    )
    x.lease(
        _DIVIDED_DOWN if g3 else _DOWN,
        [(2050, _LONG), (2150, _LONG)],
        [(1400, _LONG), (1500, _LONG)],
        counts=(21 if g2 else 20, 14),
    )
    if g2 or g3:
        assert x.rows["rename_device"]["intended"] and not x.writes["rename_device"]
    else:
        assert x.writes["rename_device"] == [(0, "426564"), (500, "426564")]
    if g2:
        assert not x.writes["connect"] and x.trace.device[0] == [
            0,
            1,
            "notify",
            _SHARED,
            "f2f20f0100107e",
            0,
        ]
        assert x.rows["preset_yoga"]["intended"] and not x.writes["preset_yoga"]
        return
    clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
    assert x.writes["connect"] == _pairs(_PHONE) + ([(1907, clock)] if sid == "neomotion" else [])
    x.feedback("connect", _HARDWARE, "f2f20f0100107e")
    assert x.writes["hold_yoga"] == [(i * 200, "f1f1280200002a7e") for i in range(5)] + [
        (1000, _LONG)
    ]
    relay = [(150, _RELAY), (230, _SHORT), (237, _LONG)]
    if sid == "neomotion":
        assert x.writes["lights_toggle"] == [(0, _RGB_OFF), *relay]
        assert x.writes["lights_on"] == [(0, _RGB_ON), *relay]
        assert ("automatic_light", True) in x.feedback(
            "set_automatic_light_on", _AUTO, "f2f2530100547e"
        )
        _scheduled(
            x,
            instant,
            ("f1f150073801020503040caa7e", "f1f1500738071004021403c37e"),
            "f1f1510801018a071e020103107e",
            "zero_g",
            {0, 2, 6},
        )
    else:
        assert x.writes["preset_flat"] == [(0, "f1f1080200000a7e"), (200, _LONG)]
        assert x.writes["massage_right_3"] == [(0, "f1f122020004287e"), (500, _LONG)]
        if g3:
            assert x.writes["lights_toggle"] == [(0, "f1f15207ffffff64000001bb7e"), *relay]
            assert x.rows["lights_on"]["intended"] and not x.writes["lights_on"]
        else:
            assert x.writes["cover:right_back_open"] == [
                (0, "f1f1200101227e"),
                (50, _LONG),
                (150, _LONG),
            ]
            assert x.writes["number:neomotion_split_right_massage_intensity=3"] == [
                (0, "f1f122020804307e")
            ]


@pytest.mark.parametrize("elite", [False, True])
def test_progressive_sleep_raw_tokens_and_alarm_slots(snapshot, instant, elite) -> None:
    sid = "progressive_sleep:elite" if elite else "progressive_sleep"
    x = Exchange(snapshot, sid, instant, _G1 if elite else _G3, response=not elite)
    stop = "f1f127020000297e"
    x.lease(
        _DIVIDED_DOWN, [(2000, stop)], [(1350, stop), (1357, stop)], interval=200, counts=(10, 7)
    )
    assert x.writes["memory_recall_1"] == [(200, "f1f10b0200000d7e"), (207, _LONG)]
    assert x.writes["connect"] == [(600, _LIGHT)] + ([(607, "f1f1000208000a7e")] if elite else [])
    initial = x.feedback("connect", _LIGHT, "f2f201050a141e2840aa7e")
    assert ("motor_tokens", [10, 20, 30, 40]) in initial and ("lamp_on", True) in initial
    if not elite:
        assert x.writes["sync_clock"] == [
            (0, ("f1f150073801020503040caa7e", "f1f1500738071004021403c37e")[instant])
        ]
        assert x.rows["head_up"]["intended"] and x.rows["lights_toggle"]["intended"]
        return
    assert ("massage_tokens", [2, 0, 4, 0]) in x.feedback(
        "connect", "f1f1000208000a7e", "f2f2060402000400107e"
    )
    assert x.writes["lights_on"] == x.writes["lights_toggle"] == [(0, _RELAY), (607, _LIGHT)]
    assert ("lamp_on", False) in x.feedback("lights_toggle", _LIGHT, "f2f201050a141e28006a7e")
    assert ("lamp_on", True) in x.feedback("lights_on", _LIGHT, "f2f201050a141e2840aa7e")
    assert x.writes["sync_clock"] == [
        (0, ("f1f1500738010205030410ae7e", "f1f1500738071004021407c77e")[instant])
    ]
    assert x.writes["set_alarm:True"] == [
        (0, ("f1f1500738010205030412b07e", "f1f1500738071004021409c97e")[instant]),
        (1007, "f1f1510a01010145071e02030201d07e"),
    ]
    assert x.writes["set_alarm:False"] == [
        (0, ("f1f1500738010205030413b17e", "f1f150073807100402140aca7e")[instant]),
        (1007, "f1f1510a010000000000000000005c7e"),
    ]


_SMART_QUERIES = [
    (0, "f1f100020000027e"),
    (307, "f1f14302a200e77e"),
    (607, "f1f14002a200e47e"),
    (907, "f1f18002a200247e"),
    (1207, "f1f18105a200000000287e"),
    (1507, "f1f18202a200267e"),
    (1514, "f1f14507a2000000000000ee7e"),
    (1521, "f1f1440da2000000000000000000000000f37e"),
    (1528, "f1f18705a2000000002e7e"),
    (1535, "f1f18603a200002b7e"),
    (1542, "f1f15801a2fb7e"),
]


def test_smart_settings_and_bed_audio_survive_link_loss(snapshot, instant) -> None:
    x = Exchange(snapshot, "dreamotion_smart", instant, _SMART)
    assert x.subscriptions == [("connect", 0, _SMART[1]), (_RECONNECT, 0, _SMART[1])]
    x.lease(
        _DIVIDED_DOWN, [(2300, _LONG)], [(1350, _LONG), (1357, _LONG)], interval=307, counts=(7, 5)
    )
    x.drop(150, 307, "BedNotConnectedError", [(0, "f1f101020000037e")])
    for name in ("connect", "button:dreamotion_smart_refresh", "audio:readback", _RECONNECT):
        assert x.writes[name] == _SMART_QUERIES
    assert x.writes["after_reconnect:light"] == [(0, "f1f14302a100e67e")]
    assert x.writes["select:dreamotion_smart_slot=1"] == [
        (0, "f1f1440da164ff00003200ff00190000ff9e7e"),
        (307, "f1f14c05a164ff0000557e"),
    ]
    assert x.writes["select:dreamotion_smart_mode=inherent"] == [
        (0, "f1f18002a132557e"),
        (307, "f1f18105a1000002032c7e"),
    ]
    assert x.writes["select:dreamotion_smart_mode=acoustic"] == [(0, "f1f18002a100237e")]

    # The later audio examples come from the Jiecang guide and test_dreamotion_smart.py.
    assert ("dreamotion_smart_acoustic_volume", 5) in x.feedback(
        "connect", "f1f18202a200267e", "f2f28202a1052a7e"
    )
    assert x.writes["audio:level"] == [(0, "f1f18202a103287e")]
    assert x.writes["select:dreamotion_smart_white_noise_sound=rain"] == [
        (0, "f1f18705a10305001e537e"),
        (307, "f1f18603a10305327e"),
    ]
    x.feedback("connect", "f1f15801a2fb7e", "f2f25801a101fd7e")
    assert x.writes["select:dreamotion_smart_white_noise_sound=custom"] == [
        (0, "f1f18705a1a005001ef07e"),
        (307, "f1f18603a1a005cf7e"),
    ]
    assert x.writes["switch:dreamotion_smart_white_noise=on"] == [(0, "f1f18603a1a105d07e")]
    assert x.writes["switch:dreamotion_smart_white_noise=off"] == [(0, "f1f18603a100052f7e")]
    assert x.writes["number:dreamotion_smart_white_noise_volume=10"] == [
        (0, "f1f18705a1a00a001ef57e")
    ]
    for name in ("audio:readback", _RECONNECT):
        assert ("dreamotion_smart_acoustic_volume", 3) in x.feedback(
            name, "f1f18202a200267e", "f2f28202a103287e"
        )
        assert dict(x.feedback(name, "f1f18705a2000000002e7e", "f2f28705a1a00a001ef57e")) == {
            "dreamotion_smart_white_noise_sound": "custom",
            "dreamotion_smart_white_noise_volume": 10,
            "dreamotion_smart_white_noise_timer": "30 min",
        }


def test_dream_profiles_fail_closed_on_wrong_routes_and_incomplete_releases() -> None:
    scenario, layout = wire_inputs.case("jiecang_app:dreamotion:standard_2:g3")
    route = Route("jiecang_app", None, "not-a-selector", layout, scenario.entry_data)
    for change in (
        {"jiecang_app_profile": "comfort_motion"},
        {"jiecang_app_transport": "g1"},
        {"jiecang_app_profile": "dreamhd", "jiecang_app_layout": "standard_4_bilateral"},
    ):
        assert build(replace(route, entry_data={**route.entry_data, **change})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, DreamBed)
    bed = recipe.bed
    tx, rx, name = _G3
    notify = Mock()

    def send(frame: str, ms: int = 5000) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), ms, notify)

    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        send(_LIGHT)
    boot = _pairs(_PHONE, 1000)
    for at, key in [*boot[:-2], (2707, "f1f1500738010205030407a57e"), *boot[-2:]]:
        send(key, at)
    with pytest.raises(ValueError, match="wrapped"):
        bed.respond("write", name, b"Bed", 4000, notify)
    with pytest.raises(ValueError, match="Unexpected command"):
        send("f1f120020000227e")
    with pytest.raises(ValueError, match="alarm fields"):
        send("f1f1510801012a061e050203b37e")  # Wake code 05 is absent on this phone.
    send(_UP)
    with pytest.raises(ValueError, match="release"):
        send(_LONG)
    send(_SHORT)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 5500, notify)
    with pytest.raises(ValueError, match="release"):
        send(_UP)
    send(_LONG)
    bed.respond("before", "-", b"", 5800, notify)
    assert not bed.intended(
        "lights_toggle",
        "ValueError",
        "No light state received; preserving unknown color and timer settings",
        declared=True,
    )
    assert not bed.intended(
        "preset_yoga",
        "ValueError",
        "The bed has not reported that it offers yoga. Reconnect it and try again",
        declared=False,
    )


def test_progressive_rejects_an_early_alarm_and_incorrect_weekday() -> None:
    # Elite changes the control set, not the transport. FE60 is first here.
    _, g3 = wire_inputs.case("progressive_sleep")
    scenario, g1 = wire_inputs.case("progressive_sleep:elite")
    both = {key: {**g3[key], **g1[key]} for key in ("services", "properties")}
    recipe = build(Route("progressive_sleep", None, "test", both, scenario.entry_data))
    assert recipe and isinstance(recipe.bed, Progressive)
    bed = recipe.bed
    notify = Mock()
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("subscribe", _G1[1], b"", 0, notify)
    bed.respond("subscribe", _G3[1], b"", 0, notify)

    def send(ms: int, frame: str) -> None:
        bed.respond("write", _G3[0], bytes.fromhex(frame), ms, notify)

    send(600, _LIGHT)
    send(607, "f1f1000208000a7e")
    with pytest.raises(ValueError, match="weekday"):
        send(700, "f1f15007380c0600070809b97e")  # Sunday is 7 on Drift.
    send(800, "f1f15007380c0607070809c07e")
    with pytest.raises(ValueError, match="early alarm"):
        send(1799, "f1f1510a01010145071e02030201d07e")
    send(1800, "f1f1510a01010145071e02030201d07e")


def test_smart_rejects_wrong_preview_and_unsupported_audio_level() -> None:
    bed = Smart()
    notify = Mock()
    bed.respond("subscribe", _SMART[1], b"", 0, notify)

    def send(ms: int, frame: str) -> None:
        bed.respond("write", _SMART[0], bytes.fromhex(frame), ms, notify)

    for at, frame in _SMART_QUERIES:
        send(at, frame)
    with pytest.raises(ValueError, match="Invalid Smart settings"):
        send(1600, "f1f18202a10b307e")
    send(1700, "f1f1440da164ff00003200ff00190000ff9e7e")
    with pytest.raises(ValueError, match="preview"):
        send(2000, "f1f14c05a164ff0080d57e")
    send(2010, "f1f14c05a164ff0000557e")


async def test_replay_catches_a_stale_color_after_reconnect() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    sid = "jiecang_app:dreamask:standard_2:g3"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    reports = snapshot["scenarios"][sid]["info"]["device"]
    stale = next(row[4] for row in reports if row[4] == "f2f2520733221164012c01517e")
    changed = next(row for row in reports if row[4] == "f2f252070080ff640708004b7e" and row[5] == 2)
    changed[4] = stale
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published at" in failures[sid]


async def test_replay_of_an_empty_smart_sound_slot_blocks_only_custom_audio() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    sid = "dreamotion_smart"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    for report in snapshot["scenarios"][sid]["info"]["device"]:
        if report[4] == "f2f25801a101fd7e":
            report[4] = "f2f25801a100fc7e"
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert failures[sid].startswith("gaps: ['select:dreamotion_smart_white_noise_sound=custom']")


@pytest.mark.parametrize(("model", "link"), [
    ("livposition", _G1), ("livlt", _G1), ("livwell", _G3),
    ("livposition_head_split", _G1), ("livlt_head_split", _G3),
    ("livposition_split", _G3), ("livlt_split", _G1), ("direct", _G2),
])
def test_avanti_motion_sessions(snapshot, instant, model, link):
    sid = "avanti_motion" if model == "livwell" else f"avanti_motion:{model}"
    x = Exchange(snapshot, sid, instant, link, subscribe_ms=1000)
    assert x.subscriptions == [("connect", 1000, link[1])] + (
        [("connect", 4000, link[2])] if link == _G3 else []
    )
    if link == _G2:
        clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
        assert x.writes["connect"] == [(1000, clock)]
        assert not x.writes["rename_device"]
    else:
        clock = ("f1f1500738010205030407a57e", "f1f150073807100402133af97e")[instant]
        assert x.writes["connect"] == _pairs(_PHONE, 1000) + [(2907, clock)]
        x.feedback("connect", _HARDWARE, "f2f20f0100107e")
        name = "01fc0703426564" if link == _G3 else "426564"
        assert x.writes["rename_device"] == [(0, name), (500, name)]
    divided = model in ("livlt_split", "livposition_split")
    x.lease(_DIVIDED_DOWN if divided else _DOWN, [(2100, _SHORT)], [(1450, _SHORT)], counts=(21, 14))
    flat = "f1f1080200000a7e" if divided else "f1f10801010a7e"
    assert x.writes["hold_flat"] == [(i * 100, flat) for i in range(11)]
    assert x.writes["wake_routine"] == [(800 + i * 30, flat) for i in range(5)]
    assert x.writes["memory_program_1"] == [(i * 30, "f1f10a0200000c7e") for i in range(3)]
    if model.startswith("livlt") or model == "livwell":
        assert x.writes["lights_toggle"] == [(0, _RGB_OFF), (200, _RELAY)]
    if model == "livwell":
        assert ("automatic_light", True) in x.feedback("set_automatic_light_on", _AUTO, "f2f2530100547e")
    alarm = "f1f1510801018a071e0200000c7e" if model.startswith("livposition") else "f1f1510801018a071e020103107e"
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    report = dict(x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:]))
    assert report["avanti_alarm_time"] == "07:30"
    assert report["weekdays"] == ["monday", "wednesday", "sunday"]


_VITAPUR_SESSIONS = {
    "vitapur_risepro": ("standard_4_legacy", _G3),
    "vitapur_risepro:plain": ("standard_2", _G1),
    "vitapur_risepro:standard_2": ("standard_2", _G1),
    "vitapur_risepro:standard_3_hi_low": ("standard_3_hi_low", _G2),
    "vitapur_risepro:standard_3_lumbar": ("standard_3_lumbar", _G1),
    "vitapur_risepro:standard_3_neck": ("standard_3_neck", _G3),
    "vitapur_risepro:standard_3_split_upper": ("standard_3_split_upper", _G1),
    "vitapur_risepro:standard_4_bilateral": ("standard_4_bilateral", _G3),
}


@pytest.mark.parametrize("sid", _VITAPUR_SESSIONS)
def test_vitapur_risepro_sessions(snapshot, instant, sid):
    layout, link = _VITAPUR_SESSIONS[sid]
    fitted, divided = sid != "vitapur_risepro:plain", layout == "standard_4_bilateral"
    x = Exchange(snapshot, sid, instant, link, subscribe_ms=1000)
    assert x.subscriptions == [("connect", 1000, link[1])] + ([("connect", 4000, link[2])] if link == _G3 else [])
    if link == _G2:
        clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
        assert x.writes["connect"] == [(1000, clock)]
        assert not x.writes["rename_device"]
    else:
        clock = ("f1f1500738010205030407a57e", "f1f150073807100402133af97e")[instant]
        assert x.writes["connect"] == _pairs(_PHONE, 1000) + [(2907, clock)]
        x.feedback("connect", _HARDWARE, "f2f20f0100107e")
        name = "01fc0703426564" if link == _G3 else "426564"
        assert x.writes["rename_device"] == [(0, name), (500, name)]
    x.lease(
        _DIVIDED_DOWN if divided else _DOWN, [(2100, _SHORT), (2800, _LONG)], [(1450, _SHORT), (2150, _LONG)],
    )
    flat = "f1f1080200000a7e" if divided else "f1f10801010a7e"
    assert x.writes["preset_flat"] == [(0, flat), (800, _LONG)]
    assert x.writes["hold_flat"] == [(i * 100, flat) for i in range(11)]
    if not divided:
        assert x.writes["button:vitapur_sleep"] == [(0, "f1f12a0200002c7e"), (800, _LONG)]
        assert x.writes["button:vitapur_wake_up"] == [(0, "f1f12b0200002d7e"), (800, _LONG)]
    assert x.writes["memory_program_1"] == [(i * 30, "f1f10a0200000c7e") for i in range(3)]
    if fitted:
        assert [frame for _, frame in x.writes["lights_toggle"]][1:] == [_RELAY, _SHORT, _LONG]
        assert [at for at, _ in x.writes["lights_toggle"]] == [0, 150, 230, 237]
    # Without massage the bed's own levels, 0 and 3, go back unchanged.
    alarm = "f1f1510801018a071e080103167e" if fitted else "f1f1510801018a071e070003147e"
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    report = dict(x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:]))
    assert report["avanti_alarm_time"] == "07:30"
    assert report["wake_action"] == ("wake_up" if fitted else "sleep")
    split = divided or layout == "standard_3_split_upper"
    assert report["left_massage_level" if split else "foot_massage_level"] == 3


@pytest.mark.parametrize(("model", "massage", "light"), [
    ("ecstasy", True, True), ("opulence", True, False),
    ("base", False, False), ("base_massage", True, False), ("base_massage_lamp", True, True),
])
def test_smart_bed_lea_sessions(snapshot, instant, model, massage, light):
    sid = "smart_bed_lea" if model == "ecstasy" else f"smart_bed_lea:{model}"
    actuators, timer, touch_up = "f1f1000101027e", "f1f1000102037e", "f1f10000007e"
    # Beds that advertise both write types get the Android default, without a response.
    x = Exchange(snapshot, sid, instant, _G1, response=model not in ("ecstasy", "base"))
    startup = [(0, actuators), (100, actuators), (200, actuators)]
    page = [
        (207, actuators), (214, actuators),
        (257, _VIBRATION), (357, _VIBRATION), (457, _VIBRATION), (507, timer), (707, timer),
    ]
    assert x.writes["connect"] == startup + (page if massage else [])
    assert dict(x.feedback("connect", actuators, "f2f201050100010000087e"))["lea_back_step"] == 1
    # A lease moves the bed one reported step per refresh and ends with the touch-up only.
    assert x.writes["lease:expire"] == [(i * 200, _DOWN) for i in range(10)] + [(2000, touch_up)]
    assert x.writes["lease:stop"] == [(i * 200, _DOWN) for i in range(7)] + [(1350, touch_up)]
    assert x.writes["back_up"] == [(0, _UP), (200, touch_up)]
    assert x.writes["stop:back_open"] == [(0, _UP), (125, touch_up)]
    assert not x.writes["stop_all"] and not x.writes["cover:back_stop"]
    assert x.writes["preset_flat"] == [(0, touch_up), (7, "f1f10801010a7e")]
    assert x.writes["memory_recall_3"] == [(0, touch_up), (7, "f1f11801011a7e")]
    assert x.writes["memory_program_3"] == [(0, "f1f1170101197e"), (7, touch_up)]
    if massage:
        assert x.writes["button:lea_massage_timer"] == [(0, "f1f10e000e7e"), (100, timer)]
    else:
        assert not any(writes for key, writes in x.writes.items() if "massage" in key)
    assert x.writes["lights_toggle"] == ([(0, touch_up), (7, "f1f10f0101117e")] if light else [])
    assert x.writes["rename_device"] == [(0, "426564")]


_DREAM_MOTION_SESSIONS = {
    "dream_motion": ("standard_4_legacy", _G3),
    "dream_motion:plain": ("standard_2", _G1),
    "dream_motion:standard_2": ("standard_2", _G1),
    "dream_motion:standard_3_hi_low": ("standard_3_hi_low", _G2),
    "dream_motion:standard_3_lumbar": ("standard_3_lumbar", _G1),
    "dream_motion:standard_3_neck": ("standard_3_neck", _G3),
    "dream_motion:standard_3_split_upper": ("standard_3_split_upper", _G1),
}


@pytest.mark.parametrize("sid", _DREAM_MOTION_SESSIONS)
def test_dream_motion_2_sessions(snapshot, instant, sid):
    layout, link = _DREAM_MOTION_SESSIONS[sid]
    fitted = sid != "dream_motion:plain"
    # Beds that advertise both write types get the Android default, without a response.
    x = Exchange(
        snapshot, sid, instant, link, subscribe_ms=1000,
        response=sid not in ("dream_motion:standard_2", "dream_motion:standard_3_neck"),
    )
    assert x.subscriptions == [("connect", 1000, link[1])] + ([("connect", 4000, link[2])] if link == _G3 else [])
    if link == _G2:
        clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
        assert x.writes["connect"] == [(1000, clock)]
        assert not x.writes["rename_device"]
    else:
        clock = ("f1f1500738010205030407a57e", "f1f150073807100402133af97e")[instant]
        assert x.writes["connect"] == _pairs(_PHONE, 1000) + [(2907, clock)]
        x.feedback("connect", _HARDWARE, "f2f20f0100107e")
        name = "01fc0703426564" if link == _G3 else "426564"
        assert x.writes["rename_device"] == [(0, name), (500, name)]
    # A motor ends with the short release alone; nothing else has one.
    x.lease(_DOWN, [(2100, _SHORT)], [(1450, _SHORT)], counts=(21, 14))
    flat = "f1f10801010a7e"
    assert x.writes["preset_flat"] == [(0, flat)]
    assert x.writes["hold_flat"] == [(i * 100, flat) for i in range(11)]
    assert x.writes["memory_recall_1"] == [(0, "f1f10b0200000d7e")]
    assert x.writes["memory_program_1"] == [(i * 30, "f1f10a0200000c7e") for i in range(3)]
    if fitted:
        assert [at for at, _ in x.writes["lights_toggle"]] == [0, 200]
        assert x.writes["lights_toggle"][1][1] == _RELAY
        assert x.writes["massage_mode_step"] == [(0, "f1f116010a217e")]
    if x.writes["light_color"]:
        assert [at for at, _ in x.writes["light_level_50"]] == [0, 100, 200]
        assert [at for at, _ in x.writes["light_timer_60"]] == [0, 100]
    # A passing color test shows the picker; a sensor report on its own does not.
    assert bool(x.writes["light_color"]) is (fitted and sid != "dream_motion:standard_3_lumbar")
    # Without massage the bed's own levels, 2 and 0, go back unchanged.
    alarm = "f1f1510801018a071e060103147e" if fitted else "f1f1510801018a071e0102000d7e"
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    report = dict(x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:]))
    assert (report["avanti_alarm_time"], report["wake_action"]) == ("07:30", "yoga" if fitted else "anti_snore")
    side = "first" if layout == "standard_3_split_upper" else "head"
    assert report[f"{side}_massage_level"] == (1 if fitted else 2)


_DREAM_COMFORT_SESSIONS = {
    "dream_comfort": ("standard_4_legacy", _G3),
    "dream_comfort:plain": ("standard_2", _G1),
    "dream_comfort:standard_2": ("standard_2", _G1),
    "dream_comfort:standard_3_hi_low": ("standard_3_hi_low", _G2),
    "dream_comfort:standard_3_lumbar": ("standard_3_lumbar", _G1),
    "dream_comfort:standard_3_neck": ("standard_3_neck", _G3),
    "dream_comfort:standard_3_split_upper": ("standard_3_split_upper", _G1),
    "dream_comfort:standard_4_bilateral": ("standard_4_bilateral", _G3),
}


@pytest.mark.parametrize("sid", _DREAM_COMFORT_SESSIONS)
def test_dream_comfort_sessions(snapshot, instant, sid):
    layout, link = _DREAM_COMFORT_SESSIONS[sid]
    fitted, divided = sid != "dream_comfort:plain", layout == "standard_4_bilateral"
    # Beds that advertise both write types get the Android default, without a response.
    x = Exchange(
        snapshot, sid, instant, link, subscribe_ms=1000,
        response=sid not in ("dream_comfort:standard_2", "dream_comfort:standard_3_neck"),
    )
    assert x.subscriptions == [("connect", 1000, link[1])] + ([("connect", 4000, link[2])] if link == _G3 else [])
    if link == _G2:
        clock = ("f1f1500738010205030406a47e", "f1f1500738071004021339f87e")[instant]
        assert x.writes["connect"] == [(1000, clock)]
        assert not x.writes["rename_device"]
    else:
        assert x.writes["connect"][:-1] == _pairs(_PHONE, 1000)
        x.feedback("connect", _HARDWARE, "f2f20f0100107e")
        name = "01fc0703426564" if link == _G3 else "426564"
        assert x.writes["rename_device"] == [(0, name), (500, name)]
    x.lease(
        _DIVIDED_DOWN if divided else _DOWN,
        [(2100, _SHORT), (2800, _LONG)], [(1450, _SHORT), (2150, _LONG)], counts=(21, 14),
    )
    # One press holds a preset for 30 seconds. The app releases it as the finger lifts.
    flat = "f1f1080200000a7e" if divided else "f1f10801010a7e"
    for key, frame in (
        ("preset_flat", flat), ("memory_recall_1", "f1f10b0200000d7e"), ("memory_recall_2", "f1f10d0200000f7e"),
    ):
        assert x.writes[key] == [*((at, frame) for at in range(0, 30000, 200)), (30000, _LONG)]
    assert x.writes["hold_flat"] == [*((at, flat) for at in range(0, 1000, 200)), (1000, _LONG)]
    assert bool(x.writes["preset_yoga"]) is fitted  # Only the plain bed reports no Yoga.
    assert x.writes["memory_program_1"] == [(i * 30, "f1f10a0200000c7e") for i in range(3)]
    if fitted:
        assert [frame for _, frame in x.writes["lights_toggle"]][1:] == [_RELAY, _SHORT, _LONG]
        # The app writes both releases at 80 ms; a write takes 7 ms here.
        assert [at for at, _ in x.writes["lights_toggle"]] == [0, 150, 230, 237]
        assert x.writes["massage_left_1" if divided else "massage_mode_step"] == (
            [(0, "f1f112020002167e"), (800, _LONG)] if divided else [(0, "f1f116010a217e"), (1000, _LONG)]
        )
    color = sid in ("dream_comfort", "dream_comfort:standard_2", "dream_comfort:standard_3_hi_low", "dream_comfort:standard_3_split_upper")
    assert bool(x.writes["light_color"]) is color
    if color:
        assert [at for at, _ in x.writes["light_level_50"]] == [0, 100]
    # Without massage the bed's own levels, 2 and 1, go back unchanged.
    alarm = "f1f1510801018a071e060103147e" if fitted else "f1f1510801018a071e0102010e7e"
    assert x.writes["alarm:enabled"] == [(0, alarm)]
    report = dict(x.feedback("alarm:enabled", alarm, "f2f2" + alarm[4:]))
    assert (report["avanti_alarm_time"], report["wake_action"]) == ("07:30", "yoga" if fitted else "anti_snore")
    side = "second" if divided or layout == "standard_3_split_upper" else "foot"
    assert report[f"{side}_massage_level"] == (3 if fitted else 1)


@pytest.mark.parametrize(("model", "link", "massage", "light"), [
    ("vienna", _G1, True, True), ("sydney", _G3, False, True), ("middle_rail", _G3, False, False),
])
def test_dream_relax_sessions(snapshot, instant, model, link, massage, light):
    middle = model == "middle_rail"
    sid = "dream_relax" if model == "vienna" else f"dream_relax:{model}"
    # The Sydney receiver advertises both write types and gets the Android default.
    x = Exchange(snapshot, sid, instant, link, subscribe_ms=1000, response=model != "sydney")
    assert x.subscriptions == [("connect", 1000, link[1])] + ([("connect", 4000, link[2])] if link == _G3 else [])
    kind = _SOFTWARE if middle else _HARDWARE
    queries = [(1000, "f1f1000150517e"), (1200, kind), (1400, _VIBRATION)]
    connect = x.writes["connect"]
    assert connect[:6] == _pairs(queries, 1000)
    assert [at for at, _ in connect[6:]] == [4000, 4100]
    assert all(bytes.fromhex(frame)[:4] == b"\xf1\xf1\x50\x07" for _, frame in connect[6:])
    x.feedback("connect", kind, "f2f2110101137e" if middle else "f2f2110100127e")
    x.feedback("connect", _VIBRATION, "f2f20f0100107e")

    def command(op: int) -> str:
        body = bytes((op, 2, 0, 0)) if middle else bytes((op, 1, 1))
        return (b"\xf1\xf1" + body + bytes((sum(body), 0x7E))).hex()

    x.lease(command(2), [(2100, _SHORT)], [(1450, _SHORT)])
    assert x.writes["back_up"] == [(0, command(1)), (100, _SHORT)]
    for name, op in (("preset_flat", 0x08), ("memory_recall_1", 0x0B), ("memory_recall_2", 0x0D)):
        assert x.writes[name] == [*((at, command(op)) for at in range(0, 5000, 200)), (5100, _SHORT)]
    assert x.writes["hold_flat"] == [*((at, command(8)) for at in range(0, 1000, 200)), (1100, _SHORT)]
    assert x.writes["memory_program_2"] == [(at, command(0x0C)) for at in (0, 30, 60)]
    assert x.writes["button:dream_relax_factory_reset"] == [(0, "f1f11d0200001f7e")]
    assert x.writes["rename_device"] == [(0, "426564" if link == _G1 else "01fc0703426564")]
    # The app writes both releases at 80 ms; a write takes 7 ms here.
    lamp = [(0, "f1f10f000f7e"), (80, _SHORT), (87, _LONG), (100, _SHORT)]
    assert x.writes["lights_toggle"] == (lamp if light else [])
    mode = [(0, "f1f116010a217e"), (1000, _LONG), (1100, _SHORT)]
    assert x.writes["massage_mode_step"] == (mode if massage else [])
    if light:
        report = x.feedback("lights_toggle", "f1f10f000f7e", "0000050000000000" + "40")
        assert dict(report)["under_bed_lights_on"] is True


@pytest.mark.parametrize(
    ("layout", "transport", "down"),
    [
        ("standard_2", "g1", _DOWN),
        ("standard_3_neck", "g3", _DOWN),
        ("standard_3_lumbar", "g1", _DOWN),
        ("standard_3_hi_low", "g1", _DOWN),
        ("standard_3_split_upper", "g3", _DOWN),
        ("standard_4_legacy", "g1", _DOWN),
        ("standard_4_bilateral", "g1", _DIVIDED_DOWN),
        ("split_series", "g1", _DOWN),
        ("split_after_bilateral", "g3", _DOWN),
        ("g2_legacy", "g2", _DOWN),
    ],
)
def test_dreamask_v2_wire_both_instants(snapshot, instant, layout, transport, down):
    sid = f"jiecang_app:dreamask_v2:{layout}:{transport}"
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    rows = dict(wire_contract.ordered(
        case["commands"], case["info"]["second"]["commands"] if instant else {},
    ))

    def writes(name):
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload.hex())
            for op in timeline.operations if op.command == name and op.kind in (True, False)
        ]

    startup = writes("connect")
    clock = [frame for _, frame in startup if frame.startswith("f1f150")]
    if transport == "g2":
        assert not startup
    else:
        assert [row for row in startup if not row[1].startswith("f1f150")] == _pairs(_PHONE, 1000)
        assert clock == ["f1f150073807100402133af97e" if instant else "f1f1500738010205030407a57e"]
    assert writes("sync_clock")[0][1].startswith("f1f15007380710" if instant else "f1f15007380102")
    assert writes("alarm:enabled") == [
        (0, "f1f1510801012a061e060000af7e" if transport == "g2" else "f1f1510801012a061e060203b47e"),
    ]
    assert writes("lease:expire") == [
        *((i * 100, down) for i in range(20)), (2050, _LONG), (2150, _LONG),
    ]
    assert writes("wake:yoga")[-6:] == [
        *((800 + i * 7, "f1f1280200002a7e") for i in range(3)),
        *((1600 + i * 7, _LONG) for i in range(3)),
    ]
    if layout == "standard_3_neck":
        assert rows["fault:link_loss"]["intended"]
        assert writes("fault:link_loss") == [(i * 100, _UP) for i in range(4)]
    if layout == "standard_3_lumbar":
        assert writes("button:dreamask_automatic_light") == [(0, _AUTO)]
        assert not any(frame.startswith("f2f253") for _, _, _, _, frame, _ in timeline.device)
    if layout == "standard_4_bilateral":
        assert writes("lights_toggle") == [
            (0, "f1f15207ffffff00000000567e"), (150, _RELAY), (230, _SHORT), (237, _LONG),
        ]
        assert not any(frame.startswith("f2f252") for _, _, _, _, frame, _ in timeline.device)
