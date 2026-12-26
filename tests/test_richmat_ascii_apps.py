"""MLILY 3.3.5, RMControl 5 and W.Silver Products 3.5.6 against their frozen reports."""

import asyncio

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_legacy.protocol import LocalState, begin, packet
from custom_components.adjustable_bed.card import CardSection
from custom_components.adjustable_bed.profiles.richmat_ascii_apps import ascii_app_profiles
from custom_components.adjustable_bed.profiles.richmat_legacy import (
    app_profiles,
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


# What each app sends, before the corrections in richmat_legacy._FIXES.
AS_APP = app_profiles() | ascii_app_profiles(app_profiles())

# The report names a control by its view; the layouts keep the app's field names.
_VIEWS = {
    "h26_flattest": "h26_flat", "h26_motor": "h26_hddn", "h72hddn": "h26_hddn",
    "h26_massage": "h26_ftdn", "h55_snore": "h26_lounge",
    "h72_neckinc": "neckinc", "h72_neckdec": "neckdec",
}
_TOUCH_VIEWS = {
    "tv_post1": "post1", "tv_post2": "post2", "tv_post3": "post3", "tv_set": "set",
    "posture1": "hdup", "posture2": "ftup", "posture3": "hddn", "posture4": "ftdn",
    "up_btn": "syup", "down_btn": "sydn", "iv_switch1": "mhon", "iv_switch2": "ledb",
    "iv_switch3": "mfon", "tv_wave": "wave", "tv_pulse": "puls", "tv_constant": "cnst",
    "add_speed": "sinc", "sub_speed": "sdec", "add_intensity": "iinc", "sub_intensity": "idec",
}
_SCREEN_VIEWS = {
    "TH": _TOUCH_VIEWS,
    "ON": _TOUCH_VIEWS,
    "BE": {"h26_mema": "h26_tiltup", "h26_memb": "h26_lrup", "h26_remmemb": "h26_lrdn"},
    "LP": {
        "h26_lounge": "hdup", "h55_snore": "hdup", "h26_tv": "stop", "h26_hdup": "hddn",
        "h26_zg": "ftup", "h26_led": "flat", "h26_ftup": "ftdn", "h26_motor": "m1",
        "h72hddn": "m1", "h26_remlounge": "m2", "h26_massage": "m3", "h26_tiltdn": "hdinc",
        "h26_memb": "set", "h26_remmemb": "ftinc", "h26_mhinc": "hddec", "h26_moff": "swicth",
        "h26_mfinc": "ftdec", "h26_mhdec": "add", "h26_mode": "led", "h26_mfdec": "sub",
    },
}
_RMCONTROL_KEYS = {
    "memory_a": "memory_1", "memory_a_save": "memory_1_save", "memory_b": "memory_2",
    "memory_b_save": "memory_2_save", "timer_all_off": "timer_off", "all_off": "massage_off",
    "massage_plus": "massage_up", "massage_minus": "massage_down",
    "massage_intensity_up": "massage_up", "massage_intensity_down": "massage_down",
    "massage_bars_1": "massage_level_1", "massage_bars_2": "massage_level_2",
    "massage_bars_3": "massage_level_3", "head_massage_plus": "massage_head_up",
    "head_massage_minus": "massage_head_down", "head_massage_power": "massage_head_toggle",
    "leg_massage_plus": "massage_foot_up", "leg_massage_minus": "massage_foot_down",
    "leg_massage_power": "massage_foot_toggle", "head_position_up": "head_up",
    "head_position_down": "head_down", "leg_position_up": "feet_up",
    "leg_position_down": "feet_down", "lr_up": "pillow_up", "lr_down": "pillow_down",
    "stop_key": "stop", "on_off": "massage_toggle", "unknown_p": "p",
}


def action_key(app, screen, control):
    if app == "rmcontrol_legacy":
        return _RMCONTROL_KEYS.get(control, control)
    code, _, page = screen.partition("/")
    control = control.partition(".")[0]  # GV's rows add the zone they act on.
    if page:
        return f"massage_{control}"
    if control in _SCREEN_VIEWS.get(code, {}):
        return _SCREEN_VIEWS[code][control]
    keys = {action.key for action in AS_APP[f"wsilver_legacy:{NEW_CODES.get(screen, code)}"].actions}
    return control if control in keys else _VIEWS.get(control, control)


def gestures(action):
    """What the key writes per tick count, once for each choice it depends on."""
    states = {
        "axis": [LocalState(axis) for axis in (0, 1)],
        "mode": [LocalState(0, mode) for mode in range(4)],
        "led": [LocalState(0, 0, led) for led in (0, 1)],
    }.get(action.select, [LocalState(0)])
    found = []
    for state in states:
        gesture = []
        for ticks in TICKS:
            phase = begin(action, LocalState(state.axis, state.mode, state.led))
            writes, count = list(phase.down), 0
            for _ in range(ticks):
                sent, count = phase.tick(count)
                writes.extend(sent)
            gesture.append(tuple(packet(v).hex() for v in (*writes, *phase.release(count))))
        found.append(tuple(gesture))
    if action.delayed_save and action.key in ("h26_m1", "h26_m2"):
        # T1's memory keys store while its SET key is armed: the Save buttons.
        store = tuple(packet(value).hex() for value in (*action.delayed_save[1], "n"))
        found.append((store,) * len(TICKS))
    return [gesture for gesture in found if any(set(writes) - _NOTHING for writes in gesture)]


def layouts():
    for app in APPS:
        found = {}
        for screen in ASCII_APPS[app]:
            found.setdefault(screen.partition("/")[0], []).append(screen)
        for code, pages in found.items():
            yield pytest.param(app, code, pages, id=f"{app}-{code}")


@pytest.mark.parametrize(("app", "code", "pages"), layouts())
def test_every_frozen_control_sends_its_frames(app, code, pages):
    """Each key against the same key in the report, so exchanged directions fail."""
    shipped = NEW_CODES.get(code, code) if app == "wsilver_legacy" else code
    profile = AS_APP[f"{app}:{shipped}"]
    schedules = {schedule[0]: list(schedule[1:]) for schedule in profile.schedules}
    expected = {}
    for screen in pages:
        source = ASCII_APPS[app][screen]
        massage = "BE_massage" if screen == "BE/massage" and app != "rmcontrol_legacy" else code
        assert schedules[massage] == source["schedule"], screen
        for row in source["controls"]:
            gesture = tuple(tuple(ascii_app_gesture(row, ticks)) for ticks in TICKS)
            if any(set(writes) - _NOTHING for writes in gesture):
                expected.setdefault(action_key(app, screen, row["control"]), []).append(gesture)
    if app == "wsilver_legacy" and code == "U5":
        # The report's one alternating light key is two keys here.
        expected["light_off"] = [expected["h26_mhinc"].pop()]
    actual = {a.key: sent for a in profile.actions if (sent := gestures(a))}
    if app == "wsilver_legacy" and code == "Ml":
        # 3.5.6 dropped this All off key; the released button stays.
        (key,) = actual.keys() - expected.keys()
        assert actual.pop(key)[0][0] == ("47", "6e")
    assert actual.keys() == expected.keys()
    for key, rows in expected.items():
        if profile.action(key).select == "axis":
            assert actual[key] == rows, key
        else:
            # A chooser's rows repeat keys whose gesture the choice does not change.
            assert set(actual[key]) == set(rows), key


def test_the_corrected_keys_differ_from_the_apps_only_where_listed():
    """What each app sends or shows, and what the key does here instead."""
    sent, renamed = {}, {}
    for key, profile in profiles().items():
        if key not in AS_APP:
            continue
        for ours, theirs in zip(profile.actions, AS_APP[key].actions, strict=True):
            assert ours.key == theirs.key
            if ours.label != theirs.label:
                renamed.setdefault((profile.code, ours.key), set()).add(ours.label)
            if gestures(ours) != gestures(theirs):
                sent.setdefault((profile.code, ours.key), set()).add(
                    (" ".join(gestures(theirs)[0][-1][-2:]), " ".join(gestures(ours)[0][-1][-2:]))
                )
    assert sent == {
        # Saves that landed in another key's slot, and a light key that ran head massage.
        ("A2", "h26_tv"): {("2d 6e", "2c 6e")},
        ("A2", "h26_zg"): {("2c 6e", "2d 6e")},
        ("U1", "h26_zg"): {("2d 6e", "66 6e")},
        ("U2", "h26_zg"): {("2d 6e", "66 6e")},
        ("Y2", "iv_post8"): {("2d 6e", "66 6e")},
        ("TL", "iv_post8"): {("32 6e", "3c 6e")},
    }
    assert renamed == {
        ("TH", "hddn"): {"Head down"}, ("TH", "ftup"): {"Foot up"},
        ("TH", "syup"): {"Head and foot up"}, ("TH", "sydn"): {"Head and foot down"},
        ("ON", "hddn"): {"Head down"}, ("ON", "ftup"): {"Foot up"},
        ("ON", "syup"): {"Flat"}, ("ON", "sydn"): {"Position P"},
        ("M4", "h26_mema"): {"Pillow up"}, ("M4", "h26_memb"): {"Pillow down"},
        ("T4", "h26_mema"): {"Pillow up"}, ("T4", "h26_memb"): {"Pillow down"},
        ("BE", "h26_lrup"): {"Pillow up"}, ("BE", "h26_lrdn"): {"Pillow down"},
        ("U5", "neckinc"): {"Pillow up"}, ("U5", "neckdec"): {"Pillow down"},
        **{
            (code, f"h26_tilt{way[:2] if way == 'up' else 'dn'}"): {f"Head tilt {way}"}
            for code in ("M3", "Mr", "Ms") for way in ("up", "down")
        },
    }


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


@pytest.mark.parametrize("vector", ASCII_APPS["vectors"]["mlily_legacy"], ids=lambda v: v[0])
def test_mlily_frozen_timelines_are_sent(vector):
    name, control, hold_ms, phase_ms, expected = vector
    screen = control.split(".")[0]
    code = {
        "New": "LP", "YtMotor": "BE", "YtMassage": "BE_massage", "ControlCenterOne": "ON",
        "ControlCenterDetail": "TH", "B6": "6B", "Tl": "TL", "Touch3": "T3",
    }.get(screen, screen)
    profile = AS_APP[f"mlily_legacy:{code.partition('_')[0]}"]
    period = next(schedule[2] for schedule in profile.schedules if schedule[0] == code)
    ticks = len(range(phase_ms, hold_ms, period))
    assert expected in sent(profile, code, ticks), name


@pytest.mark.parametrize("vector", ASCII_APPS["vectors"]["wsilver_legacy"], ids=lambda v: v["id"])
def test_wsilver_frozen_gestures_are_sent(vector):
    code = NEW_CODES.get(vector.get("prefix"), vector.get("prefix"))
    # The one vector without a name prefix is on BE's massage page.
    profile = AS_APP[f"wsilver_legacy:{code or 'BE'}"]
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


# The vendor's shared code list. LP, GV and RMControl 5 number their keys themselves,
# and T1's rows are four sections of their own.
_MOVES = {
    "Head up": "$", "Head down": "%", "Foot up": "&", "Foot down": "'",
    "Head and foot up": ")", "Head and foot down": "*",
}
_SLOTS = {".": "+", "/": ",", "0": "-", "E": "f", "F": "i", "X": "d", "Y": "e", "k": "j"}


@pytest.mark.parametrize(
    "key",
    [
        key for key, profile in profiles().items()
        if profile.app != "rmcontrol_legacy" and profile.code not in ("LP", "GV", "GV2", "T1")
    ],
)
def test_keys_move_what_they_name_and_save_where_they_recall(key):
    ctrl, _ = make(*key.split(":"))
    named = {
        spec.hold.control: spec.name
        for spec in ctrl.controller_button_specs if spec.hold is not None
    }
    for cover, name in (("back", "Head"), ("legs", "Foot")):
        for spec in ctrl.motor_control_specs:
            if spec.key == cover:
                named |= {spec.hold.up_control: f"{name} up", spec.hold.down_control: f"{name} down"}
    for action in ctrl.profile.actions:
        writes = {write for _, branch in action.branches for write in branch.writes}
        if expected := _MOVES.get(named.get(action.key, "")):
            assert writes == {expected}, action.key
        if action.programmable and action.short:
            assert writes == {_SLOTS[action.short[0]]}, action.key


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


@pytest.mark.parametrize("app", ("sleep_evolution", "wsilver_legacy", "mlily_legacy"))
@pytest.mark.parametrize("code", ("TH", "ON"))
async def test_head_down_lowers_the_head_and_foot_up_raises_the_feet(clock, app, code):
    ctrl, coordinator = make(app, code)
    await ctrl.start_notify()
    covers = {spec.key: spec.hold for spec in ctrl.motor_control_specs}
    assert covers.keys() == {"back", "legs"}
    for control, command in (
        (covers["back"].up_control, "24"), (covers["back"].down_control, "25"),
        (covers["legs"].up_control, "26"), (covers["legs"].down_control, "27"),
    ):
        coordinator.client.write_gatt_char.reset_mock()
        await ctrl.hold_control(control, 1000)
        assert set(frames(coordinator)) == {"6d", command, "6e"}


@pytest.mark.parametrize("app", ("sleep_evolution", "wsilver_legacy"))
def test_released_keys_keep_their_kind_of_button(app):
    """FLAT and P on ON are hold buttons since their release; only the names changed."""
    ctrl, _ = make(app, "ON")
    specs = {spec.key: spec for spec in ctrl.controller_button_specs}
    for key, name in (("syup", "Flat"), ("sydn", "Position P")):
        spec = specs[f"richmat_legacy_{key}"]
        assert spec.name == name and spec.hold.control == key
        assert spec.card.section == CardSection.PRESETS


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
        ("mlily_legacy", "TL", "Toggle Light", "3c 6e"),
        ("sleep_evolution", "TL", "Toggle Light", "3c 6e"),
        ("mlily_legacy", "A2", "Save to Memory 2", "2c 6e"),
        ("sleep_evolution", "A2", "Save to Memory 2", "2c 6e"),
        ("wsilver_legacy", "A2", "Save to Memory 3", "2d 6e"),
        ("mlily_legacy", "U1", "Save Zero Gravity", "66 6e"),
        ("sleep_evolution", "U2", "Save Zero Gravity", "66 6e"),
        ("wsilver_legacy", "Y2", "Save Zero Gravity", "66 6e"),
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
        ("rmcontrol_legacy", "ON", "All Off", "39 6e"),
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
            assert not profile.prefer_unacknowledged
            assert profile.stop_control == ("stop" if profile.code == "LP" else None)
            assert not any(action.destructive for action in profile.actions)


async def test_a_factory_reset_names_itself_in_the_confirmation():
    ctrl, _ = make("mlily_legacy", "M9")
    with pytest.raises(ServiceValidationError) as error:
        await ctrl.action("h26_moff", press=True)
    assert error.value.translation_placeholders == {"action": "reset the bed"}
    await asyncio.sleep(0)
