"""Known refusals of the Keeson calibration's explicit capability probes."""

from __future__ import annotations

_AXIS = frozenset(
    f"{motor}_{action}"
    for motor in ("head", "back", "feet", "legs", "lumbar", "tilt")
    for action in ("up", "down", "stop")
)
_EXTRA_AXIS = frozenset(k for k in _AXIS if k.startswith(("lumbar_", "tilt_")))
_MASSAGE = frozenset(
    (
        "massage_toggle",
        "massage_mode_step",
        "massage_intensity_up",
        "massage_intensity_down",
        "massage_off",
        "massage_wave_next",
        "massage_wave_previous",
    )
) | {
    f"massage_{zone}_{operation}"
    for zone in ("head", "foot")
    for operation in ("up", "down", "toggle")
}
_LIGHT = frozenset({"lights_on", "lights_off", "lights_toggle"})
KONFURT_ABSENT = frozenset(
    f"{axis}_{direction}"
    for axis in ("bed_height", "hip", "neck", "pillow")
    for direction in ("up", "down", "stop")
) | {"massage_off", "massage_wave_next", "massage_wave_previous"}
_MEMORY_SAVE = frozenset(f"memory_program_{i}" for i in range(1, 5))
_PRESETS = {
    "preset_anti_snore": "Anti-snore",
    "preset_tv": "TV",
    "preset_lounge": "Lounge",
}
_NO_LIGHT = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed "
    "reports it, then try again."
)
_SELECTED_ROUTE = {
    (
        "luffabenzpro3",
        "ServiceValidationError",
        "Contract Test Bed does not support the Zero G preset.",
    ): ({"preset_zero_g"}, "Selected route does not offer this preset"),
    (
        "askona",
        "ServiceValidationError",
        "This Askona movement has no verified safe stopping behavior.",
    ): (_AXIS | {"stop_all"}, "Askona directional moves and physical STOP are unverified"),
    (
        "axis",
        "ServiceValidationError",
        "This control is unavailable for the selected Axis model.",
    ): (
        _EXTRA_AXIS | _MEMORY_SAVE | _LIGHT,
        "Selected Axis layout has no such axis, lamp or memory save",
    ),
    ("betterliving2", "ValueError", "Choose BetterLiving2 light on or off explicitly"): (
        {"lights_toggle"},
        "BetterLiving2 exposes explicit on and off on this route",
    ),
    ("betterliving2", "ValueError", "This bed has no third motor"): (
        _EXTRA_AXIS,
        "The two-motor layout has no third axis",
    ),
    ("betterliving2", "ValueError", "Unknown BetterLiving2 preset"): (
        set(_PRESETS),
        "The selected BetterLiving2 catalog has no such preset",
    ),
    ("dynasty_base_a", "ValueError", "This layout has no such motor"): (
        _EXTRA_AXIS,
        "The selected Dynasty layout omits the axis",
    ),
    ("dynasty_base_a", "not_implemented", ""): (
        {"massage_intensity_up"},
        "Dynasty P2 has distinct reported-power and zone actions",
    ),
    (
        "enso",
        "ServiceValidationError",
        "This control is not available for the selected bed layout.",
    ): (_EXTRA_AXIS, "Enso selects its axes from its own product layout"),
    (
        "ergo_wellness",
        "ServiceValidationError",
        "This Ergo Wellness control is unavailable with the current setup.",
    ): (_MEMORY_SAVE, "This Ergo Wellness setup does not program these slots"),
    (
        "ergosportive",
        "ServiceValidationError",
        "Memory programming is not available for this ErgoSportive profile.",
    ): (_MEMORY_SAVE, "This ErgoSportive remote has no matching memory program gesture"),
    ("junasleep", "ValueError", "This remote has no such axis"): (
        _EXTRA_AXIS,
        "This JunaSleep remote omits the axis",
    ),
    (
        "kingkoil",
        "ServiceValidationError",
        "Choose a control offered by this King Koil layout and a hold duration from 0.1 to 60 seconds.",
    ): (_AXIS | _MASSAGE, "King Koil exposes the controls of the selected remote"),
    (
        "konfurt",
        "ServiceValidationError",
        "Choose a control offered by this KONFURT layout and a hold of 1 to 60000 milliseconds.",
    ): (
        _EXTRA_AXIS | set(_PRESETS) | {"preset_reading"},
        "KONFURT gates axes and presets by layout",
    ),
    ("konfurt", "unsupported", ""): (KONFURT_ABSENT, "KONFURT has no action for this probe"),
    (
        "powersbedding",
        "ServiceValidationError",
        "Choose a control and value supported by this PowersBedding receiver.",
    ): (_EXTRA_AXIS | _MASSAGE | _LIGHT, "PowersBedding gates controls by its receiver branch"),
    (
        "sleep_assist_pro",
        "ServiceValidationError",
        "This control is unavailable for the selected Sleep Assist Pro bed.",
    ): (
        _EXTRA_AXIS | _LIGHT | {"light_color", "memory_program_1", "memory_recall_1"},
        "The selected Sleep Assist Pro page offers only its configured controls",
    ),
    ("somos", "ValueError", "Unverified Somos axis"): (
        _AXIS,
        "Somos split layouts expose their own numbered axes",
    ),
    (
        "symphony_sleep",
        "ValueError",
        "Choose a control this bed offers and a duration of up to 30 seconds",
    ): (_MASSAGE, "This Symphony Sleep product does not offer the massage gesture"),
    ("symphony_sleep", "ValueError", "This Symphony Sleep model has no such control"): (
        _EXTRA_AXIS,
        "This Symphony Sleep product omits the axis",
    ),
    (
        "titan_enso",
        "ServiceValidationError",
        "This control is not available for the selected bed layout.",
    ): (_EXTRA_AXIS, "Titan selects its axes from its own product layout"),
    ("yamada", "ValueError", "アシステック has only head and foot controls"): (
        _EXTRA_AXIS,
        "Yamada offers head and foot only",
    ),
}
_TIMER_FIRST = {
    "massage_foot_down",
    "massage_foot_up",
    "massage_head_down",
    "massage_head_up",
    "massage_wave_next",
    "massage_wave_previous",
}
_SIMON_LI_WRITE_PROBES = (
    _AXIS
    | _MEMORY_SAVE
    | {
        "stop_all",
        "memory_recall_1",
        "memory_recall_2",
        "massage_foot_toggle",
        "massage_head_toggle",
        "hold_home",
        "hold_memory_1",
        "hold_memory_2",
        "button:okin_app_home",
        "lease:expire",
        "lease:stop",
    }
    | {
        f"hold_{axis}_{direction}"
        for axis in ("back", "foot", "lumbar")
        for direction in ("up", "down")
    }
    | {
        f"cover:{axis}_{action}"
        for axis in ("back", "feet", "lumbar")
        for action in ("open", "close", "stop")
    }
    | {
        f"stop:{axis}_{action}"
        for axis in ("back", "feet", "lumbar")
        for action in ("open", "close")
    }
)


def rejection(
    kind: str,
    product: str,
    name: str,
    error: str,
    detail: str,
    *,
    declared: bool,
    acknowledged_write_missing: bool = False,
) -> str | None:
    if kind == "simon_li" and acknowledged_write_missing and name in _SIMON_LI_WRITE_PROBES:
        if error == "BleakError" and detail == "The FFE9 characteristic does not allow writes":
            return "Simon Li's live FFE9 writer requires PROPERTY_WRITE (1.0.1 report E17)"
    if kind == "heal_every_night" and name in _TIMER_FIRST and declared:
        if error == "ValueError" and detail == "Start the massage with a timer first":
            return "Heal Every Night requires an active timer before adjusting strength or wave"
    if kind == "movita" and name == "massage_all_0" and declared:
        if (
            error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support massage intensity all 0."
        ):
            return "Movita intensity has three levels starting at 1; power is a separate control"
    if declared:
        return None
    if kind == "axis" and product == "rio_6" and name in {"lights_on", "lights_off"}:
        if error == "unsupported" and not detail:
            return "Axis Rio 6 lacks the app's under-bed light control"
    if known := _SELECTED_ROUTE.get((kind, error, detail)):
        actions, reason = known
        if name in actions:
            return reason
    if error != "ServiceValidationError":
        return None
    prefix = "Contract Test Bed does not support "
    if name in _PRESETS and detail == f"{prefix}the {_PRESETS[name]} preset.":
        return "Selected route does not offer this preset"
    if name in _EXTRA_AXIS:
        axis = name.rsplit("_", 1)[0]
        if detail in (f"{prefix}{axis}.", f"{prefix}{name}."):
            return "Selected route omits this axis"
    if name.startswith("memory_recall_"):
        slot = name.removeprefix("memory_recall_")
        if detail in (f"{prefix}memory preset {slot}.", f"{prefix}memory presets."):
            return "Selected route has no such memory position"
    if name in _MEMORY_SAVE:
        slot = name.removeprefix("memory_program_")
        if detail in (
            f"{prefix}saving memory preset {slot}.",
            f"{prefix}programming memory presets.",
        ):
            return "Selected route has no such memory save operation"
    if name == "sync_clock" and kind in {"luffabenzpro3", "sherwood", "smartrest"}:
        if detail == f"{prefix}clock synchronization.":
            return "This app exposes no dedicated clock sync"
    if name in _MASSAGE and (kind, detail) in {
        ("jd_jingzao", f"{prefix}this Bluetooth command."),
        ("movita", f"{prefix}massage."),
        ("titan_enso", f"{prefix}this massage control."),
    }:
        return "Selected app does not expose this massage action"
    if kind == "dynasty_base_a" and product == "p2" and name in {"lights_on", "lights_off"}:
        if detail == _NO_LIGHT:
            return "Dynasty P2 can toggle the light but reports no light state"
    return None
