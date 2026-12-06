"""Build the Richmat Easy Rest 1.1.1 catalog from the frozen layout catalog.

Pass the report's layout-catalog.json, followed by the output path
profiles/data/smart_base_easy_rest.json.gz. Every binding comes from the
catalog's own WI_LINKE and NORDIC writes, and alarm choices from the buttons'
alarm tags (134 layouts, as the 2026-12-05 follow-up lists). The 136 layouts
the first catalog shipped keep their keys. Desks, audio, factory screens, the
three A8RM panels Bedtech's catalog serves and phone-only controls are omitted.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from generate_smart_base_layouts import ACTIONS as SMART_BASE_ACTIONS  # noqa: E402

type Binding = tuple[int | None, int | None, int, bool, bool]
type Layout = tuple[int, list[str], dict[str, Binding]]

# Easy Rest's own resource names, where they differ from Smart Base's.
ACTIONS = {
    **SMART_BASE_ACTIONS,
    "k_zg_return": "zero_g",
    "k_zg_set": "save_zero_g",
    "k_snore_return": "anti_snore",
    "k_snore_set": "save_anti_snore",
    "k_tv_return": "tv",
    "k_tv_set": "save_tv",
    "k_lounge_return": "lounge",
    "k_lounge_set": "save_lounge",
    "k_m1_return": "memory_1",
    "k_m1_set": "save_memory_1",
    "k_m2_return": "memory_2",
    "k_m2_set": "save_memory_2",
    "k_m3_return": "memory_3",
    "k_m3_set": "save_memory_3",
    "m4_back_pos": "memory_4",
    "m4_set_pos": "save_memory_4",
    "k_m5_set": "save_memory_5",
    "com_msg_mode": "massage_mode",
    "com_reset": "reset",
    "com_first_second_once_up": "raise_head_and_foot",
    "com_first_up_second_down": "head_up_foot_down",
    "com_second_up_first_down": "foot_up_head_down",
    "com_lumbar_back_pos": "lumbar_position",
    "com_lumbar_set_pos": "save_lumbar_position",
    "com_sleep_back": "sleep_position",
    "com_sleep_set": "save_sleep_position",
    "k_side_sleeper_back": "side_sleeper",
    "k_side_sleeper_set": "save_side_sleeper",
}
AUDIO = frozenset({
    "adjust_volume", "swtch_music", "turn_off_music", "k_music_lock", "k_previous",
    "k_next", "k_on_off", "k_start_pause", "k_volume_down", "k_volume_up", "k_vibration",
})
# Desks, diagnostics and the A8RM panels served from Bedtech's catalog.
SKIPPED = frozenset({"FWRM", "WFRM", "RMCS", "TEST", "A8RM", "A0RM", "A1RM"})
MOTOR = re.compile(r"(?:k|com)_motor(\d(?:_\d)?(?:_tilt)?)_(up|down)")
TIMER = re.compile(r"msg_(\d+)(min|h)")
PRESS_FLAG = re.compile(r"pressFlag selects motor (\d)\.")
# The first catalog shipped these layouts' long massage-off press under this key.
RELEASED_MASSAGE_MODE_SAVE = frozenset({"YGRM", "YMRM", "YPRM"})
HOLD = "User selected Hold on this layout."
RELEASE = "User selected Release on this layout."
ARMED = "Memory combination with local Mem toggle armed"
MEM_OFF = "Memory combination with local Mem toggle off."


def resource(button: dict, attribute: str) -> str | None:
    value = button["attributes"].get(attribute)
    return value.removeprefix("@string/") if value else None


def short_key(button: dict, selectors: bool) -> str | None:
    name = resource(button, "press_short") or resource(button, "press_short_old")
    if name is None or name in AUDIO:
        return None
    if selectors and name in ("com_first_up_second_down", "com_second_up_first_down"):
        return "style_release" if name.startswith("com_first") else "style_hold"
    if match := MOTOR.fullmatch(name):
        return f"motor_{match[1]}_{match[2]}"
    key = ACTIONS[name]
    if key == "flat" and button["attributes"].get("background") == "@drawable/sel_rec_pos1":
        return "position_1"  # ONRM's Position 1 shares Flat's operand but not its raw one.
    if key.startswith("massage_timer_"):
        # Easy Rest names its timer keys from the drawn label, not the shared operand.
        drawable = button["attributes"].get("background", "")
        if "msg_off" in drawable:
            return "massage_off"
        if "msg_on" in drawable:
            return "massage_on"
        if timer := TIMER.search(drawable):
            minutes = int(timer[1]) * (60 if timer[2] == "h" else 1)
            return f"massage_timer_{minutes}"
    return key


def long_key(layout: str, button: dict, short: str | None) -> str:
    name = resource(button, "press_long")
    assert name is not None, button
    if layout in RELEASED_MASSAGE_MODE_SAVE and short == "massage_mode":
        return "save_massage_mode"  # Released key; the long press turns massage off.
    return ACTIONS[name]


def layout_bindings(layout: str, item: dict) -> dict[str, Binding]:
    buttons = item["buttons"]
    selectors = any(
        button["attributes"].get("id") in ("@+id/btnRelease", "@+id/btnHold") for button in buttons
    )
    bindings: dict[str, Binding] = {}
    for button in buttons:
        actions = button["wire_actions"]
        if not actions:
            continue
        # FGRM, FMRM and FNRM's lock key plays audio on a tap and locks on a hold.
        audio = resource(button, "press_short") in AUDIO
        has_short = "press_short" in button["attributes"] or "press_short_old" in button["attributes"]
        hidden = button["attributes"].get("visibility") == "invisible"
        if hidden and not selectors:
            continue  # Only Hold reveals hidden buttons; DTRM's and F6RM's locks stay hidden.
        short = short_key(button, selectors)
        paths: dict[tuple[str, str, str | None], dict[str, int]] = {}
        for action in actions:
            selection = action.get("selection", "")
            if selection.startswith("Unrecognized pressFlag"):
                continue  # U3RM's selector always names motor 3, 4 or 5.
            motor = None
            if match := PRESS_FLAG.fullmatch(selection):
                direction = "up" if button["attributes"]["tag"] == "@string/tag_up" else "down"
                motor = f"motor_{match[1]}_{direction}"
            code = int(action["code"], 16)
            if action["transport"] == "WI_LINKE":
                frame = bytes.fromhex(action["writes"]["0"])
                assert frame == bytes((0x6E, 1, 0, code, (0x6F + code) % 256)), frame.hex()
            else:
                assert action["writes"] == {"raw": action["code"]}
            path = paths.setdefault((action["gesture"], action["condition"], motor), {})
            assert path.setdefault(action["transport"], code) == code, (item["layout"], button)
        for (gesture, condition, motor), codes in paths.items():
            armed = condition.startswith(ARMED)
            if condition == RELEASE or armed and gesture != "store-on-hold":
                continue  # Release and the armed recall repeat other bindings.
            # GVRM-style buttons carry only an old operand, so WI_LINKE sends nothing.
            framed, raw = codes.get("WI_LINKE"), codes["NORDIC"]
            if gesture == "store-on-hold":
                key = long_key(layout, button, short)
                # E3RM's armed Mem toggle saves at once; HA keeps a one-tick wait.
                delay = 1 if armed else int(button["attributes"].get("press_long_time", 3000))
                binding = (framed, raw, delay, False, has_short)
            elif audio:
                continue
            else:
                key = motor or short
                assert key is not None, button
                binding = (framed, raw, 0, gesture == "held", True)
            if hidden:
                # Hold reveals the dedicated save buttons on the Release/Hold panels.
                assert selectors and gesture == "once", button
                key = f"hold:{key}"
            elif condition == HOLD:
                key = f"hold:{key}"
            else:
                assert armed or condition in ("Layout default.", MEM_OFF), condition
            existing = bindings.setdefault(key, binding)
            if existing != binding:
                # HCRM and OMRM save one slot from a dedicated tap and a long press.
                assert key.startswith("save_") and existing[:2] == binding[:2], (
                    item["layout"], key, existing, binding,
                )
                bindings[key] = min(existing, binding, key=lambda value: value[2])
    return bindings


def main() -> None:
    source, output = map(Path, sys.argv[1:])
    result: dict[str, Layout] = {}
    for item in json.loads(source.read_text()):
        layout = item["layout"].removeprefix("f").upper()
        if layout in SKIPPED:
            continue
        bindings = layout_bindings(layout, item)
        if not bindings:
            continue
        modes = sum(
            1 for view in item["auxiliary"]
            if str(view["attributes"].get("id", "")).startswith("@+id/tvMode")
        )
        alarms = sorted({
            name if name.startswith("alarm_mode") else ACTIONS[name]
            for button in item["buttons"]
            if (name := resource(button, "alarm_clock")) and name != "k_zg2_return"
        })
        result[layout] = (max(modes - 1, 0), alarms, bindings)
    print("Layouts:", len(result), "actions:", sum(len(row[2]) for row in result.values()))
    output.write_bytes(
        gzip.compress(json.dumps(result, separators=(",", ":"), sort_keys=True).encode(), mtime=0)
    )


if __name__ == "__main__":
    main()
