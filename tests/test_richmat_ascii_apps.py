"""MLILY 3.3.5, RMControl 5 and W.Silver Products 3.5.6 against their frozen reports."""

import asyncio
from collections import Counter

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_legacy.protocol import LocalState, begin, packet
from custom_components.adjustable_bed.profiles.richmat_legacy import (
    choices,
    matching_profile,
    profiles,
)
from tests.richmat_legacy_vectors import ASCII_APPS, ascii_app_gesture
from tests.test_casper_base import char, frames
from tests.test_richmat_legacy import clock as clock
from tests.test_richmat_legacy import make

APPS = ("mlily_legacy", "rmcontrol_legacy", "wsilver_legacy")
# Around every threshold: 15 ticks end a recall, 15 or 20 start a save.
TICKS = (0, 1, 2, 14, 15, 16, 20, 21, 23)
# W.Silver Products 3.5.6 layouts the older version's choice did not have.
NEW_WSILVER = {"GV2": "GV", "A6": "A6", "T1": "T1", "U3": "U3", "U5": "U5", "X1": "X1"}
NEW_CODES = {screen: code for code, screen in NEW_WSILVER.items()}
_NOTHING = {"6d", "6e"}


def frozen(app, screen):
    """The gestures a frozen screen's controls make, each with its writes per tick count."""
    found = Counter()
    for row in ASCII_APPS[app][screen]["controls"]:
        gesture = tuple(tuple(ascii_app_gesture(row, ticks)) for ticks in TICKS)
        if any(set(writes) - _NOTHING for writes in gesture):
            found[gesture] += 1
    return found


def shipped(profile, screen):
    found = Counter()
    for action in profile.actions:
        if action.screen != screen:
            continue
        states = (
            [LocalState(0, mode) for mode in range(4)]
            if action.select == "mode"
            else [LocalState(axis) for axis in (0, 1)]
            if action.select == "axis"
            else [LocalState(0, 0, led) for led in (0, 1)]
            if action.select == "led"
            else [LocalState(0)]
        )
        for state in states:
            gesture = []
            for ticks in TICKS:
                phase = begin(action, LocalState(state.axis, state.mode, state.led))
                writes, count = list(phase.down), 0
                for _ in range(ticks):
                    sent, count = phase.tick(count)
                    writes.extend(sent)
                gesture.append(tuple(packet(v).hex() for v in (*writes, *phase.release(count))))
            if any(set(writes) - _NOTHING for writes in gesture):
                found[tuple(gesture)] += 1
    return found


def screens(app):
    return [screen for screen in ASCII_APPS[app] if app != "wsilver_legacy" or screen in NEW_WSILVER.values()]


# The app stores these under another slot's key, so only the recall is offered.
RECALL_ONLY = {"A2": 2, "U1": 1, "U2": 1, "Y2": 1}


@pytest.mark.parametrize(
    ("app", "screen"), [(app, screen) for app in APPS[:2] for screen in screens(app)]
)
def test_every_frozen_control_sends_its_frames(app, screen):
    code, _, page = screen.partition("/")
    profile = profiles()[f"{app}:{code}"]
    source = ASCII_APPS[app][screen]
    name = code if app == "rmcontrol_legacy" or not page else "BE_massage"
    assert [name, *source["schedule"]] in [list(schedule) for schedule in profile.schedules]
    actual = shipped(profile, name)
    expected = frozen(app, screen)
    if app == "rmcontrol_legacy":
        # BE's two pages share one schedule, so they are one layout here.
        if code == "BE":
            expected = frozen(app, "BE") + frozen(app, "BE/massage")
    else:
        # LP's SET key has two listeners in the report.
        expected = Counter(set(expected)) if code == "LP" else expected
    if app == "mlily_legacy" and code in RECALL_ONLY:
        saves = [g for g in expected if g not in actual]
        assert len(saves) == RECALL_ONLY[code]
        for save in saves:
            # Same recall, then nothing but the release however long the hold.
            assert save[0] in {g[0] for g in actual}
            assert {g[-1] for g in actual if g[0] == save[0]} == {save[0]}
        return
    assert actual == expected


@pytest.mark.parametrize(("code", "screen"), NEW_WSILVER.items())
def test_every_newer_wsilver_control_sends_its_frames(code, screen):
    profile = profiles()[f"wsilver_legacy:{code}"]
    source = ASCII_APPS["wsilver_legacy"][screen]
    assert [list(schedule) for schedule in profile.schedules] == [[screen, *source["schedule"]]]
    # A selector key repeats its row per state; the choice buttons press once each.
    assert set(shipped(profile, screen)) >= set(frozen("wsilver_legacy", screen)) - _t1_saves()


def _t1_saves():
    """T1's M1 and M2 rows with SET armed, which the Save buttons send."""
    return {
        tuple((value,) * 3 + ("6e",) for _ in TICKS)
        for value in ("2b", "2c")
    }


def test_the_other_wsilver_screens_equal_the_released_ones():
    for screen in ASCII_APPS["wsilver_legacy"]:
        code, _, page = screen.partition("/")
        if code in NEW_WSILVER.values():
            continue
        profile = profiles()[f"wsilver_legacy:{code}"]
        extra = shipped(profile, "BE_massage" if page else code) - Counter(
            set(frozen("wsilver_legacy", screen))
            if code == "LP"
            else frozen("wsilver_legacy", screen)
        )
        # 3.5.6 dropped Ml's All off key; the released button stays.
        assert [g[0] for g in extra] == ([("47", "6e")] if code == "Ml" else [])


def sent(profile, screen, ticks):
    """Every gesture the shipped layout makes when a key is held for that many ticks."""
    gestures = set()
    for action in profile.actions:
        if action.screen != screen:
            continue
        for axis, mode, led in ((0, 0, 0), (1, 1, 1), (0, 2, 0), (0, 3, 0)):
            phase = begin(action, LocalState(axis, mode, led))
            writes, count = list(phase.down), 0
            for _ in range(ticks):
                repeated, count = phase.tick(count)
                writes.extend(repeated)
            gestures.add(" ".join(packet(v).hex() for v in (*writes, *phase.release(count))))
        if action.delayed_save:
            gestures.add(" ".join(packet(v).hex() for v in (*action.delayed_save[1], "n")))
    return gestures


# Holding these keys stores under another slot's key, which is not offered.
_WRONG_SLOT = {"V12", "V13", "V35"}


@pytest.mark.parametrize("vector", ASCII_APPS["vectors"]["mlily_legacy"], ids=lambda v: v[0])
def test_mlily_frozen_timelines_are_sent(vector):
    name, control, hold_ms, phase_ms, expected = vector
    screen = control.split(".")[0]
    code = {
        "New": "LP", "YtMotor": "BE", "YtMassage": "BE_massage", "ControlCenterOne": "ON",
        "ControlCenterDetail": "TH", "B6": "6B", "Tl": "TL", "Touch3": "T3",
    }.get(screen, screen)
    profile = profiles()[f"mlily_legacy:{code.partition('_')[0]}"]
    period = next(schedule[2] for schedule in profile.schedules if schedule[0] == code)
    ticks = len(range(phase_ms, hold_ms, period))
    assert (expected in sent(profile, code, ticks)) == (name not in _WRONG_SLOT)


@pytest.mark.parametrize("vector", ASCII_APPS["vectors"]["wsilver_legacy"], ids=lambda v: v["id"])
def test_wsilver_frozen_gestures_are_sent(vector):
    code = NEW_CODES.get(vector.get("prefix"), vector.get("prefix"))
    # The one vector without a name prefix is on BE's massage page.
    profile = profiles()[f"wsilver_legacy:{code or 'BE'}"]
    screen = vector.get("prefix") or "BE_massage"
    for (_button, ticks), expected in zip(
        vector["steps"], vector["expected"].lower().split(" / "), strict=True
    ):
        assert expected == "(none)" or expected in sent(profile, screen, ticks), expected


def test_prefixes_choose_the_screen_and_dead_ones_are_not_offered():
    for app in APPS[:2]:
        for screen, source in ASCII_APPS[app].items():
            for prefix in source["prefixes"]:
                assert matching_profile(app, prefix + "RM01") == screen.partition("/")[0]
    for name in ("01", "02", "T2", "Vi", "YT", "MM", "B6", "m4", "mlRM"):
        assert matching_profile("mlily_legacy", name + "RM") == ""
    for name in ("Vi", "yt", "6b", "M4"):
        assert matching_profile("rmcontrol_legacy", name + "RM") == ""
    for vector in ASCII_APPS["vectors"]["wsilver_routes"]:
        code = matching_profile("wsilver_legacy", vector["name"])
        assert bool(code) == (vector["screen"] is not None), vector


def test_both_wsilver_versions_of_gv_are_offered_and_the_name_picks_neither():
    offered = choices("wsilver_legacy")
    assert offered["GV"] == "GV (app 3.3.7)" and offered["GV2"] == "GV (app 3.5.6)"
    assert matching_profile("wsilver_legacy", "GVRM01") == ""


def names(app, code):
    ctrl, _ = make(app, code)
    return {spec.name for spec in ctrl.controller_button_specs}


def test_rmcontrol_names_come_from_its_own_key_numbers():
    # 5 is SET here and massage intensity in the other apps' alphabet.
    for code in ("ON", "TH", "LP"):
        assert "Set position" in names("rmcontrol_legacy", code)
    assert {"Position 1", "Position 2", "Position 3", "Flat"} <= names("rmcontrol_legacy", "ON")
    assert {"Pillow up", "Upper section up", "All Off"} <= names("rmcontrol_legacy", "BE")
    assert {"Intensity 1", "Intensity 2", "Intensity 3", "Stop"} <= names("rmcontrol_legacy", "R2")
    assert {"Head Up Foot Down", "Head Up Foot Up", "Head Down Foot Up"} <= names("rmcontrol_legacy", "MM")
    assert {"Head On/Off", "Foot On/Off", "All Off"} <= names("rmcontrol_legacy", "GV")


@pytest.mark.parametrize("code", ("TH", "ON"))
def test_mlily_directions_the_app_contradicts_are_not_covers(code):
    ctrl, _ = make("mlily_legacy", code)
    assert ctrl.motor_control_specs == ()
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}
    for name, key in (("Head down or foot up", "hddn"), ("Foot up or head down", "ftup")):
        assert specs[name].hold is not None and specs[name].hold.control == key
    # Released apps keep the covers their users have.
    for app in ("sleep_evolution", "wsilver_legacy"):
        old, _ = make(app, code)
        assert [spec.key for spec in old.motor_control_specs] == ["back", "legs"]


def test_labels_follow_the_pictures_that_replace_the_placeholders():
    for code in ("T3", "T4"):
        assert {"Lounge", "TV", "Zero Gravity", "Toggle Light", "Massage mode"} <= names("mlily_legacy", code)
        assert not {"Memory 1", "Memory 2"} & names("mlily_legacy", code)
    assert {"Pillow up", "Pillow down"} <= names("mlily_legacy", "M4")
    assert {"Head tilt up", "Head tilt down"} <= names("mlily_legacy", "Ms")
    assert "Flat" in names("mlily_legacy", "ON")


@pytest.mark.parametrize(
    ("app", "code", "key", "expected"),
    [
        ("mlily_legacy", "ON", "sydn", "6d 2e 6e"),
        ("rmcontrol_legacy", "ON", "p", "39 6e"),
        ("rmcontrol_legacy", "YT", "flashlight", "49 6e"),
        ("rmcontrol_legacy", "TW", "flashlight", "6d 31 6e"),
    ],
)
async def test_a_key_of_unknown_effect_is_an_action_without_an_entity(clock, app, code, key, expected):
    ctrl, coordinator = make(app, code)
    await ctrl.start_notify()
    assert f"richmat_legacy_{key}" not in {spec.key for spec in ctrl.controller_button_specs}
    await ctrl.action(key, press=True)
    assert frames(coordinator) == expected.split()


async def test_u5_light_has_a_toggle_and_an_off_button_on_every_connection(clock):
    ctrl, coordinator = make("wsilver_legacy", "U5")
    names = {spec.name: spec for spec in ctrl.controller_button_specs}
    for _ in range(2):
        # The app's alternation restarts with each session; the buttons do not.
        await ctrl.start_notify()
        await names["Turn under-bed light off"].press_fn(ctrl)
        await names["Toggle Light"].press_fn(ctrl)
    assert frames(coordinator) == ["75", "75", "75", "6e", "3c", "3c", "3c", "6e"] * 2
    # 3C is a toggle on this receiver, so no light entity claims an on state.
    assert not ctrl.supports_discrete_light_control
    # The released layout keeps its one alternating button.
    old, _ = make("sleep_evolution", "U5")
    assert "Turn under-bed light off" not in {spec.name for spec in old.controller_button_specs}


@pytest.mark.parametrize(
    ("app", "code", "covers"),
    [
        ("wsilver_legacy", "T1", ["head_tilt", "back", "legs", "feet"]),
        ("rmcontrol_legacy", "TH", ["back", "legs"]),
        ("rmcontrol_legacy", "GV", ["back", "legs"]),
        ("mlily_legacy", "6B", ["back", "legs"]),
        ("mlily_legacy", "B2", ["back"]),
    ],
)
def test_covers(app, code, covers):
    ctrl, _ = make(app, code)
    assert [spec.key for spec in ctrl.motor_control_specs] == covers


async def press(app, code, name, clock):
    ctrl, coordinator = make(app, code)
    await ctrl.start_notify()
    spec = next(s for s in ctrl.controller_button_specs if s.name == name)
    await (spec.confirmed_press_fn or spec.press_fn)(ctrl)
    return frames(coordinator)


@pytest.mark.parametrize(
    ("app", "code", "name", "expected"),
    [
        ("mlily_legacy", "M4", "Lounge", "59 59 59 6e"),
        ("mlily_legacy", "M4", "Save Lounge", "65 6e"),
        ("mlily_legacy", "A1", "Save to Memory 3", "2d 6e"),
        ("mlily_legacy", "A2", "Memory 2", "2f 2f 2f 6e"),
        ("mlily_legacy", "Y2", "Zero Gravity", "45 45 45 6e"),
        ("mlily_legacy", "Y2", "Massage on/off", "6f 6e"),
        ("mlily_legacy", "S9", "Factory Reset", "62 6e"),
        ("mlily_legacy", "TL", "Toggle Light", "32 6e"),
        ("mlily_legacy", "GV", "Flat", "6d 31 6e"),
        ("mlily_legacy", "LP", "Flat", "6d 35 6e"),
        ("wsilver_legacy", "T1", "Memory 1", "2e 2e 2e 6e"),
        ("wsilver_legacy", "T1", "Save to Memory 1", "2b 2b 2b 6e"),
        ("wsilver_legacy", "T1", "Save to Memory 2", "2c 2c 2c 6e"),
        ("wsilver_legacy", "GV2", "Flat", "6d 45 6e"),
        ("rmcontrol_legacy", "YT", "Flat", "31 6e"),
        ("rmcontrol_legacy", "YT", "Save to Memory 2", "45 6e"),
        ("rmcontrol_legacy", "TH", "Set position", "6d 35 6e"),
        ("rmcontrol_legacy", "TH", "Position 1", "6d 31 6e"),
        ("rmcontrol_legacy", "TL", "Toggle Light", "32 6e"),
        ("rmcontrol_legacy", "R2", "Stop", "50 6e"),
        ("rmcontrol_legacy", "GV", "All Off", "6d 47 6e"),
    ],
)
async def test_a_button_sends_one_tap(clock, app, code, name, expected):
    assert await press(app, code, name, clock) == expected.split()


def one_tap(action):
    """What the app sends for a quick tap: at most the first repeat."""
    if action.short:
        return [*action.down, *action.short, *action.release]
    phase = begin(action, LocalState(0))
    repeat = phase.branch.writes if phase.branch and set(phase.down) <= {"m"} else ()
    return [*phase.down, *repeat, *phase.cleanup]


@pytest.mark.parametrize(
    "key", [key for key, p in profiles().items() if p.app in APPS and p.strict]
)
async def test_every_control_is_reachable_and_sends_one_tap(clock, key):
    ctrl, coordinator = make(*key.split(":"))
    await ctrl.start_notify()
    keys = {spec.key.removeprefix("richmat_legacy_") for spec in ctrl.controller_button_specs}
    covered = {
        control
        for spec in ctrl.motor_control_specs
        for control in (spec.hold.up_control, spec.hold.down_control)
    }
    for action in ctrl.profile.actions:
        sent = {*action.down, *action.short, *(w for _, b in action.branches for w in b.writes)}
        reached = (
            action.key in covered
            or action.key in ctrl._massage_timer_controls.values()
            or any(key == action.key or key.startswith(f"{action.key}_") for key in keys)
            or action.action_only
        )
        # U3's TILT ZG key picks what its arrows move; the arrow buttons do that.
        assert reached or sent <= {"m", "n"} or action.label.startswith("Tilt ZG selector")
        if action.motion or action.select:
            continue
        coordinator.client.write_gatt_char.reset_mock()
        await ctrl.action(action.key, press=True, confirmed=True)
        assert frames(coordinator) == [packet(v).hex() for v in one_tap(action)], action.key


@pytest.mark.parametrize("app", APPS)
def test_saves_and_resets_need_confirmation(app):
    for profile in profiles().values():
        if profile.app != app or not profile.strict:
            continue
        ctrl, _ = make(app, profile.code)
        for spec in ctrl.controller_button_specs:
            stores = spec.name.startswith(("Save", "Set")) or spec.name == "Factory Reset"
            assert (spec.confirmed_press_fn is not None) == stores, (profile.key, spec.name)
            assert spec.requires_confirmation == spec.enforce_confirmation == stores
        for action in profile.actions:
            if action.destructive:
                with pytest.raises(ServiceValidationError):
                    ctrl.validate_request(action.key, 100, press=True)
                ctrl.validate_request(action.key, 100, press=True, confirmed=True)
            if action.programmable:
                with pytest.raises(ServiceValidationError):
                    ctrl.validate_request(action.key, 100, program=True)


async def test_a_cancelled_recall_does_not_move_the_bed(clock):
    ctrl, coordinator = make("mlily_legacy", "T3")
    await ctrl.start_notify()
    writes = []

    async def write(_char, data, **_kwargs):
        writes.append(data)
        if len(writes) == 1:
            coordinator.cancel_command.set()

    coordinator.client.write_gatt_char.side_effect = write
    await ctrl.action("h26_lounge", press=True)
    assert writes == [b"m", b"n"]


@pytest.mark.parametrize(
    ("app", "code", "expected"),
    [
        ("mlily_legacy", "LP", ["6d", "32", "6e"]),
        ("rmcontrol_legacy", "LP", ["6d", "32", "6e"]),
        ("rmcontrol_legacy", "R2", ["6e"]),
        ("mlily_legacy", "M4", ["6e"]),
    ],
)
async def test_stop(clock, app, code, expected):
    ctrl, coordinator = make(app, code)
    await ctrl.start_notify()
    await ctrl.stop_all()
    assert frames(coordinator) == expected


async def test_the_write_type_is_androids_default(clock):
    # Android picks a write without response where the characteristic offers one.
    ctrl, coordinator = make("rmcontrol_legacy", "6B")
    write = coordinator.client.services[0].characteristics[0]
    coordinator.client.services[0].characteristics = [
        char(write.uuid, "write", "write-without-response")
    ]
    await ctrl.start_notify()
    await ctrl.hold_control("head_up", 250)
    assert frames(coordinator)[0] == "6d" and frames(coordinator)[-1] == "6e"
    assert {call.kwargs["response"] for call in coordinator.client.write_gatt_char.await_args_list} == {False}


@pytest.mark.parametrize(
    ("route", "control", "held"),
    [
        ("mlily_legacy", "h26_hdup", {"6d", "24"}),
        ("mlily_legacy:TH", "hddn", {"6d", "25"}),
        ("mlily_legacy:6B", "iv_post1", {"24"}),
        ("rmcontrol_legacy:6B", "head_up", {"6d", "34"}),
        ("rmcontrol_legacy", "tilt_up", {"36"}),
        ("wsilver_legacy:T1", "h26_wt2up", {"41"}),
        ("wsilver_legacy:GV2", "btn_posup@1", {"6d", "33"}),
    ],
)
@pytest.mark.parametrize("end", ("expire", "stop"))
async def test_a_leased_hold_repeats_until_release(route, control, held, end):
    from tests.hold_lease_wire import leased_hold

    async def move(controller):
        await controller.hold_control(control, 30000)

    wire = await leased_hold(route, move, end_after_s=2, end=end)
    assert len(wire.held) > 2
    assert {write.data.hex() for write in wire.held} == held
    assert {write.data.hex() for write in wire.after} == {"6e"}


def test_the_older_apps_keep_their_released_behaviour():
    for profile in profiles().values():
        if profile.app == "sleep_evolution" or (
            profile.app == "wsilver_legacy" and profile.code not in NEW_WSILVER
        ):
            assert not profile.strict and not profile.single_tick_press
            assert not profile.prefer_unacknowledged and profile.stop_control is None
            assert not any(action.destructive for action in profile.actions)


async def test_a_factory_reset_names_itself_in_the_confirmation():
    ctrl, _ = make("mlily_legacy", "M9")
    with pytest.raises(ServiceValidationError) as error:
        await ctrl.action("h26_moff", press=True)
    assert error.value.translation_placeholders == {"action": "reset the bed"}
    await asyncio.sleep(0)
