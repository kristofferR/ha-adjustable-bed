"""Known negative controls from the sampled app layouts and accessory gates."""

from __future__ import annotations

from scripts.wire_beds._richmat_layouts import Remote

_MASSAGE = {"massage_toggle", "massage_foot_toggle", "massage_head_toggle", "massage_mode_step"}
_MEMORY = {"memory_recall_1", "memory_program_1"}
_NO_TV = {"preset_tv", "preset_lounge"}
_NO_PRESETS = _NO_TV | {"preset_flat", "preset_zero_g", "preset_anti_snore"}
_MOTION_ONLY = _NO_PRESETS | _MEMORY | {"lights_toggle"}
_AEROFLEX_MISSING = {
    "6BRM": _MOTION_ONLY,
    "A3RM": {"preset_anti_snore", "lights_toggle"},
    "OTRM": _NO_TV,
    "U3RM": {"preset_tv"},  # 58 is the Tilt key.
    "W3RM": {"preset_anti_snore"},
}
_SMART_MISSING = {
    "6BRM": _MOTION_ONLY,
    "A9RM": {"preset_lounge"},
    "BCRM": _MOTION_ONLY - {"preset_flat", "preset_zero_g"},
    "D1RM": _NO_TV,
    "D9RM": _NO_TV,
    "E3RM": _NO_PRESETS,
    "GVRM": {"preset_zero_g", "preset_anti_snore", "preset_tv", "lights_toggle"} | _MEMORY,
    "Y6RM": _NO_TV,
}
_GV_NORDIC = {
    "button:svenson_gvrm_tv": "TV",
    "button:svenson_gvrm_lounge": "Lounge",
    "button:svenson_gvrm_zero_gravity": "Zero gravity",
    "button:svenson_gvrm_flat": "Flat",
    "button:svenson_gvrm_bed_light": "Toggle bed light",
    "button:svenson_gvrm_massage_off": "Massage off",
}
_WAVE_LIGHT = {
    "light_timer_Always On",
    "light_timer_5 min",
    "light_timer_10 min",
    "light_timer_15 min",
    "button:jerome_adjustable_base_light_off",
    "button:jerome_adjustable_base_light_toggle",
    "button:jerome_adjustable_base_light_white",
}
_SMART_LIGHT_ERROR = (
    "Reconnect and refresh bed settings. The bed must report this feature on the current "
    "connection; choose a valid color or 0 to 300 seconds."
)


def _sven_missing(name: str, remote: Remote) -> str | None:
    for axis, key in (
        ("neck", None),
        ("tilt", None),
        ("hip", None),
        ("bed_height", None),
        ("lumbar", 0x3F),
        ("pillow", 0x41),
    ):
        if (key is None or key not in remote.held) and name in {
            f"{axis}_{op}" for op in ("up", "down", "stop")
        }:
            return f"The selected Sven motor layout has no {axis} controls"
    if name == "lights_toggle" and 0x3C not in remote.taps:
        return "The unknown Sven layout has no light button"
    if name in {"lights_on", "lights_off"}:
        return "Sven has no absolute light power keys"
    if name == "massage_toggle":
        return "Sven controls massage by zone"
    if name == "preset_lounge":
        return "The Sven remote has no reachable Lounge button"
    return None


def rejection(
    app: str,
    product: str,
    remote: Remote,
    *,
    nordic: bool,
    lamp: bool,
    name: str,
    error: str,
    detail: str,
    declared: bool,
) -> str | None:
    """Match the request, current route, exception, exact message and probe kind."""
    if error == "unsupported" and not detail:
        if app in {"aeroflex", "topcare"} and declared and name in _MASSAGE:
            return "The motor page has no massage controls"
        if app == "sven" and not declared:
            return _sven_missing(name, remote)
    if error != "ServiceValidationError":
        return None

    if declared:
        if (
            app == "jerome_adjustable_base"
            and product == "HDRN"
            and not lamp
            and name in _WAVE_LIGHT
            and detail == "The bed has not reported the Wave light capability."
        ):
            return "The Wave receiver did not report a light on this connection"
        if (
            app == "richmat_classic_apps"
            and product == "GVRM"
            and not nordic
            and (label := _GV_NORDIC.get(name))
            and detail
            == f"Contract Test Bed does not support {label} on WI_LINKE (requires Nordic)."
        ):
            return "The six lower Sven & Son GVRM keys have only Nordic commands"
        return None

    if (
        app == "aeroflex_bed"
        and name in _AEROFLEX_MISSING[product]
        and detail == ("The selected Aeroflex Bed remote does not offer this control.")
    ):
        return f"The Aeroflex Bed {product} panel has no such key"
    if app == "aminach_control":
        if name in {"legs_up", "legs_down", "feet_up", "feet_down"} and detail == (
            "Aminach Control can only move the head of this bed."
        ):
            return "Aminach SJRN has one head motor"
        if name in _MEMORY and detail == "Aminach Control does not offer memory presets.":
            return "Aminach SJRN has Flat but no memory keys"
    if app in {"smart_base", "richmat_easy_rest", "bedtech_bed_control"}:
        if name == "light_color" and not lamp and detail == _SMART_LIGHT_ERROR:
            return "The receiver did not report a color strip on this connection"
        if name in _SMART_MISSING.get(product, set()) and detail == (
            "The bed no longer offers this option. Reload the bed, then try again."
        ):
            return f"The {product} catalog has no key for this action"
    if app == "avocado_2" and product in {"UTRM", "URRM"}:
        if name == "sync_clock" and detail == "Contract Test Bed has no clock to set.":
            return f"Avocado 2.0 has no clock menu on {product}"
    if app == "purely_sleep" and product in {"JLRN", "JNRN", "VERM", "VJRM"}:
        if (
            name in {"lights_off", "light_color"}
            and not lamp
            and detail == ("The bed has not reported color light support on this connection.")
        ):
            return f"The {product} menu has no color strip"
        if name == "sync_clock" and detail == "Contract Test Bed has no clock to set.":
            return f"The {product} normal menu has an empty alarm list"
    if app == "richmat_classic_apps":
        if (
            product in {"6BRM", "A8RM", "GVRM"}
            and name in _MEMORY
            and detail == ("Contract Test Bed does not support Memory 1.")
        ):
            return f"Sven & Son {product} has no Memory 1 key"
        if (
            product == "BNRM"
            and name in {"memory_program_2", "memory_recall_2"}
            and detail == ("Contract Test Bed does not support Memory 2.")
        ):
            return "Sven & Son BNRM has memory slots 1 and 3, with 2F assigned to Flat"
    return None
