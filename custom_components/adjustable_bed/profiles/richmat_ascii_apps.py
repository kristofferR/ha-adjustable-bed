"""Two-letter Nordic remotes from MLILY 3.3.5, RMControl 5 and W.Silver Products 3.5.6.

The first two characters of the Bluetooth name choose the screen. MLILY sends
the older W.Silver app's bytes and W.Silver 3.5.6 sends SleepEvolution's, so
only what differs from those tables is listed here. RMControl 5 sends key
numbers instead: one character means something else on every screen.

Input analysis.json SHA-256:
    com.richmat.mlily 3.3.5: 59c5987bb8eab8f898c29ef7bc396cd6bedc6e3364089c9e7a582e686376440a
    com.richmat.rmcontrol 5: e1110a392908d0b457a36013b1cb31d357f0d409e1877adcf5cb7926f6d3f60f
    com.richmat.wsilver 3.5.6: 09bb52e1d239a7b117165d3b336bd119341aa4d9dbcaeff8dd6c7fbfddf4bcbd
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Final

from ..const import BED_TYPE_MLILY_LEGACY, BED_TYPE_RMCONTROL_LEGACY, BED_TYPE_WSILVER_LEGACY
from .richmat_legacy import Action, Branch, LegacyProfile

# Keys that recall a position, by label.
_RECALLS: Final = frozenset({
    "flat", "lounge", "tv", "read tv", "relax", "zg", "zero/g", "zero gravity", "0 gravity",
    "anti snore", "snore", "m", "mem", "m1", "m2", "m3", "memory 1", "memory 2", "memory 3",
    "post1", "post2", "post3", "compound posture pictogram hufu",
    "compound posture pictogram hufd", "compound posture pictogram hdfu",
})
# Keys whose effect on the bed no screen states: a letter P, and what the bed is
# sent while the phone's own lamp is on.
_UNKNOWN: Final = frozenset({"p", "flashlight"})
# Keys that overwrite a position or wipe the remote's settings.
_DESTRUCTIVE: Final = frozenset({"factory reset", "set position", "save to memory 1", "save to memory 2"})

_Changes = Mapping[str, Mapping[str, Any]]


def _labels(**labels: str) -> dict[str, dict[str, Any]]:
    return {key: {"label": label} for key, label in labels.items()}


def _up_down(up: str, down: str, name: str) -> dict[str, dict[str, Any]]:
    return _labels(**{up: f"{name} up", down: f"{name} down"})


def _marked(action: Action) -> Action:
    label = action.label.lower()
    return replace(
        action,
        repositions=label in _RECALLS and not action.motion,
        destructive=label in _DESTRUCTIVE,
        action_only=label in _UNKNOWN,
    )


def _profile(
    app: str,
    code: str,
    schedules: tuple[tuple[str, int, int], ...],
    actions: tuple[Action, ...],
    *,
    route: str = "",
    aliases: tuple[str, ...] = (),
    label: str = "",
    stop_control: str | None = None,
) -> LegacyProfile:
    """One layout: keys are tapped once, and movement runs for the requested time."""
    return LegacyProfile(
        f"{app}:{code}", app, code, (route or code, *aliases), schedules,
        tuple(_marked(action) for action in actions),
        single_tick_press=True,
        prefer_unacknowledged=True,
        stop_control=stop_control,
        strict=True,
        label=label,
    )


def _adopt(
    source: LegacyProfile, app: str, code: str, changes: _Changes | None = None, **fields: Any
) -> LegacyProfile:
    """Another app's layout with this app's code and the keys that differ."""
    changes = changes or {}
    if unknown := changes.keys() - {action.key for action in source.actions}:
        raise ValueError(f"{source.key} has no {sorted(unknown)}")
    screen = fields.get("route") or code

    def renamed(name: str) -> str:
        return screen if name == source.code else name

    return _profile(
        app, code,
        tuple((renamed(name), initial, period) for name, initial, period in source.schedules),
        tuple(
            replace(action, screen=renamed(action.screen), **changes.get(action.key, {}))
            for action in source.actions
        ),
        **fields,
    )


# --- MLILY 3.3.5 ------------------------------------------------------------

_MLILY_CODES: Final = (
    "A1", "A2", "B1", "B2", "BZ", "D2", "D4", "GV", "M2", "M3", "M4", "M5", "M9", "Ml", "Mr", "Ms",
    "LP", "P9", "R5", "S9", "TH", "ON", "TL", "T3", "T4", "TW", "TZ", "U1", "U2", "W2", "Y2", "Y3",
    "BE", "Z4",
)
# These keys store under another slot's key: A2 swaps memories 2 and 3, and the
# others store zero gravity as memory 3. They recall and never store.
_RECALL_ONLY: Final[dict[str, Any]] = {"branches": (), "states": ()}
# The key pictures show foot up on 25 and head down on 26. The key names and
# every other screen say the opposite, so neither is a cover direction.
_UNSETTLED: Final = _labels(hddn="Head down or foot up", ftup="Foot up or head down")
_PILLOW_TILT: Final = _up_down("h26_tiltup", "h26_tiltdn", "Head tilt")
_PILLOW: Final = _up_down("h26_mema", "h26_memb", "Pillow")
_MLILY_CHANGES: Final[dict[str, _Changes]] = {
    "A2": {"h26_tv": _RECALL_ONLY, "h26_zg": _RECALL_ONLY},
    "U1": {"h26_zg": _RECALL_ONLY},
    "U2": {"h26_zg": _RECALL_ONLY},
    "Y2": {"iv_post8": _RECALL_ONLY},
    "M3": _PILLOW_TILT,
    "Mr": _PILLOW_TILT,
    "Ms": _PILLOW_TILT,
    "M4": _PILLOW,
    "T4": _PILLOW,
    "BE": _up_down("h26_lrup", "h26_lrdn", "Pillow"),
    "TH": {**_UNSETTLED, **_up_down("syup", "sydn", "Head and foot")},
    "ON": {
        **_UNSETTLED,
        "syup": {"label": "FLAT", "motion": False},
        "sydn": {"label": "P", "motion": False},
    },
    "LP": _labels(set="Set position"),
}


def _mlily(shipped: Mapping[str, LegacyProfile]) -> list[LegacyProfile]:
    source = {code: shipped[f"{BED_TYPE_WSILVER_LEGACY}:{code}"] for code in (*_MLILY_CODES, "B6")}
    return [
        *(
            _adopt(
                source[code], BED_TYPE_MLILY_LEGACY, code, _MLILY_CHANGES.get(code),
                aliases=("0B",) if code == "M4" else (),
                stop_control="stop" if code == "LP" else None,
            )
            for code in _MLILY_CODES
        ),
        # 6B opens the screen the other apps call B6.
        _adopt(source["B6"], BED_TYPE_MLILY_LEGACY, "6B"),
    ]


# --- W.Silver Products 3.5.6 ------------------------------------------------


def _key(key: str, label: str, code: str, *, motion: bool = False) -> Action:
    """A key that sends its code on press and on every tick until release."""
    return Action(
        key, label, "T1", (code,), (("1", Branch((code,), None)),), ("1",), (), None, ("n",),
        None, None, motion,
    )


def _slot(key: str, label: str, recall: str, save: str) -> Action:
    """A memory key; the screen's SET key makes it store instead."""
    return Action(
        key, label, "T1", (recall,) * 3, (), (), (), None, ("n",), None, None, False,
        delayed_save=(0, save * 3),
    )


# T1's pictures name the section each row moves.
_T1: Final = (
    _slot("h26_m1", "M1", ".", "+"),
    _slot("h26_m2", "M2", "/", ","),
    _key("h26_hdup", "Head section up", "$", motion=True),
    _key("h26_hddn", "Head section down", "%", motion=True),
    _key("h26_ftup", "Back section up", "&", motion=True),
    _key("h26_ftdn", "Back section down", "'", motion=True),
    _key("h26_wt1up", "Leg section up", "?", motion=True),
    _key("h26_wt1dn", "Leg section down", "@", motion=True),
    _key("h26_wt2up", "Foot section up", "A", motion=True),
    _key("h26_wt2dn", "Foot section down", "B", motion=True),
    _key("h26_led", "LED", "<"),
)


def _split_light(profile: LegacyProfile) -> LegacyProfile:
    """U5's light key alternates between the toggle and the off code from its first press.

    That count restarts with every connection, so each code is its own key here.
    """
    actions: list[Action] = []
    for action in profile.actions:
        if action.select != "led":
            actions.append(action)
            continue
        toggle, off = action.down_by_selection
        key = replace(action, select=None, down_by_selection=())
        actions += [
            replace(key, down=toggle),
            replace(key, key="light_off", label="Turn under-bed light off", down=off),
        ]
    return replace(profile, actions=tuple(actions))


def _wsilver(shipped: Mapping[str, LegacyProfile]) -> list[LegacyProfile]:
    app = BED_TYPE_WSILVER_LEGACY

    def adopt(code: str, changes: _Changes | None = None, **fields: Any) -> LegacyProfile:
        source = shipped[f"sleep_evolution:{fields.get('route') or code}"]
        return _adopt(source, app, code, changes, **fields)

    return [
        # Both versions list GV, with different bytes.
        replace(shipped[f"{app}:GV"], label="GV (app 3.3.7)"),
        adopt("GV2", route="GV", label="GV (app 3.5.6)"),
        adopt("A6"),
        _profile(app, "T1", (("T1", 0, 100),), _T1),
        adopt("U3"),
        _split_light(adopt("U5", _up_down("neckinc", "neckdec", "Pillow"))),
        adopt("X1"),
    ]


# --- RMControl 5 ------------------------------------------------------------

_RMCONTROL_MOTION: Final = {
    "head_up": "Head up", "head_down": "Head down", "feet_up": "Foot up", "feet_down": "Foot down",
    "both_up": "Head and foot up", "both_down": "Head and foot down",
    "tilt_up": "Upper section up", "tilt_down": "Upper section down",
    "pillow_up": "Pillow up", "pillow_down": "Pillow down",
    "zero_g_up": "ZG up", "zero_g_down": "ZG down",
}
_RMCONTROL_LABELS: Final = {
    **_RMCONTROL_MOTION,
    "flat": "Flat", "lounge": "Lounge", "tv": "TV", "zero_g": "Zero gravity", "p": "P",
    "head_up_feet_down": "compound posture pictogram hufd",
    "head_up_feet_up": "compound posture pictogram hufu",
    "head_down_feet_up": "compound posture pictogram hdfu",
    "post_1": "POST1", "post_2": "POST2", "post_3": "POST3", "set": "Set position",
    "memory_1": "Memory 1", "memory_2": "Memory 2", "memory_3": "Memory 3",
    "memory_1_save": "Save to Memory 1", "memory_2_save": "Save to Memory 2",
    "light": "LED", "flashlight": "Flashlight", "stop": "Stop",
    "massage_head_toggle": "Head massage on/off", "massage_foot_toggle": "Foot massage on/off",
    "massage_head_up": "Head massage +", "massage_head_down": "Head massage −",
    "massage_foot_up": "Foot massage +", "massage_foot_down": "Foot massage −",
    "massage_up": "Intensity +", "massage_down": "Intensity −",
    "massage_speed_up": "Speed +", "massage_speed_down": "Speed −",
    "gentle_touch_up": "Gentle touch +", "gentle_touch_down": "Gentle touch −",
    "massage_toggle": "ON/OFF", "massage_mode": "Mode", "massage_off": "All off",
    "massage_wave": "Wave", "massage_pulse": "Pulse", "massage_constant": "Constant",
    "massage_level_1": "One intensity arc", "massage_level_2": "Two intensity arcs",
    "massage_level_3": "Three intensity arcs",
    "timer_off": "Timer / all off", "timer_10": "10MIN", "timer_20": "20MIN", "timer_30": "30MIN",
    "power_off": "Prohibited / off pictogram",
}
_WAKE: Final = "m"
# Each screen: what a press sends before the code repeats ("m", or the code
# itself), then "key:code" pairs. A "!" code is sent once, on press.
_RMCONTROL: Final[dict[str, tuple[str, str]]] = {
    "6B": (_WAKE, "head_up:4 head_down:7 feet_up:6 feet_down:A both_up:8 both_down:9"),
    "ON": (
        "",
        "post_1:1 post_2:2 post_3:3 set:5 head_up:4 feet_up:6 head_down:7 feet_down:A flat:8 p:9 "
        "massage_head_toggle:B massage_foot_toggle:D light:C massage_wave:E massage_pulse:F "
        "massage_constant:G massage_speed_up:H massage_speed_down:I massage_up:J massage_down:K",
    ),
    "TH": (
        _WAKE,
        "post_1:1 post_2:2 post_3:3 set:5 head_up:4 feet_up:6 head_down:7 feet_down:A both_up:8 "
        "both_down:9 massage_head_toggle:B massage_foot_toggle:D light:C massage_wave:E "
        "massage_pulse:F massage_constant:G massage_speed_up:H massage_speed_down:I massage_up:J "
        "massage_down:K",
    ),
    "LP": (
        _WAKE,
        "head_up:1 stop:2 head_down:4 feet_up:3 flat:5 feet_down:6 memory_1:7 memory_2:8 "
        "memory_3:9 massage_head_up:A set:B massage_foot_up:C massage_head_down:D "
        "massage_toggle:E massage_foot_down:F gentle_touch_up:G light:H gentle_touch_down:I",
    ),
    "GV": (
        _WAKE,
        "massage_head_up:7 massage_foot_up:9 massage_head_toggle:5 massage_foot_toggle:6 "
        "massage_head_down:8 massage_foot_down:A tv:B lounge:C zero_g:D flat:E head_up:1 "
        "feet_up:3 head_down:2 feet_down:4 light:F power_off:G",
    ),
    "YT": (
        "",
        "flat:1 lounge:2 tv:3 zero_g:4 head_up:5 tilt_up:6 feet_up:7 head_down:8 tilt_down:9 "
        "feet_down:A memory_1:B memory_1_save:C memory_2:D memory_2_save:E light:F timer_off:L "
        "massage_up:H flashlight:I! massage_mode:J massage_down:K timer_10:L timer_20:M timer_30:N",
    ),
    "MM": (
        "",
        "flat:1 head_up_feet_down:2 head_up_feet_up:3 head_down_feet_up:4 head_up:5 both_up:6 "
        "feet_up:7 head_down:8 both_down:9 feet_down:A memory_1:B memory_1_save:C memory_2:D "
        "memory_2_save:E light:F timer_off:L massage_up:H flashlight:I! massage_mode:J "
        "massage_down:K timer_10:L timer_20:M timer_30:N",
    ),
    "A3": (
        "",
        "flat:1 lounge:2 tv:3 zero_g:4 head_up:5 both_up:6 feet_up:7 head_down:8 both_down:9 "
        "feet_down:A memory_1:B memory_1_save:C memory_2:D memory_2_save:E light:F timer_off:L "
        "massage_up:H massage_mode:J massage_down:K timer_10:L timer_20:M timer_30:N",
    ),
    "R2": (
        "",
        "flat:1 lounge:2 tv:3 zero_g:4 head_up:5 both_up:6 feet_up:7 head_down:8 both_down:9 "
        "feet_down:A memory_1:B memory_1_save:C memory_2:D memory_2_save:E light:F stop:P "
        "massage_foot_up:H massage_head_up:I massage_head_down:J massage_foot_down:K "
        "massage_level_1:L massage_level_2:M massage_level_3:N",
    ),
    "TZ": (
        _WAKE,
        "head_up:4 head_down:7 feet_up:6 feet_down:A zero_g_up:B zero_g_down:C flashlight:1 flat:2",
    ),
    "TW": (
        _WAKE,
        "head_up:4 head_down:7 feet_up:6 feet_down:A both_up:8 both_down:9 flashlight:1 flat:2",
    ),
    "TL": (
        _WAKE,
        "head_up:4 head_down:7 feet_up:6 feet_down:A both_up:8 both_down:9 flashlight:1 light:2!",
    ),
    "BE": (
        _WAKE,
        "flat:1 lounge:2 tv:3 zero_g:4 head_up:5 light:6 feet_up:7 head_down:8 feet_down:A "
        "tilt_up:B tilt_down:C pillow_up:D pillow_down:E massage_head_up:F massage_off:G "
        "massage_foot_up:H massage_head_down:I massage_mode:J massage_foot_down:K timer_10:L "
        "timer_20:M timer_30:N",
    ),
}


def _rmcontrol_action(screen: str, wake: str, row: str) -> Action:
    key, _, code = row.partition(":")
    once = code.endswith("!")
    code = code.removesuffix("!")
    return Action(
        key, _RMCONTROL_LABELS[key], screen,
        (code if once else wake or code,),
        () if once else (("1", Branch((code,), None)),),
        () if once else ("1",),
        (), None, ("n",), None, None, key in _RMCONTROL_MOTION,
    )


def _rmcontrol() -> list[LegacyProfile]:
    return [
        _profile(
            BED_TYPE_RMCONTROL_LEGACY, code, ((code, 500, 100),),
            tuple(_rmcontrol_action(code, wake, row) for row in rows.split()),
            # R2's STOP sits where the other screens turn massage off, so it
            # stays a button there.
            stop_control="stop" if code == "LP" else None,
        )
        for code, (wake, rows) in _RMCONTROL.items()
    ]


def ascii_app_profiles(shipped: Mapping[str, LegacyProfile]) -> dict[str, LegacyProfile]:
    """The three apps' layouts, given the tables two of them share."""
    return {
        profile.key: profile
        for profile in (*_wsilver(shipped), *_mlily(shipped), *_rmcontrol())
    }
