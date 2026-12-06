"""Build the Smart Base 1.3.1 catalog from the frozen Q2 layout and control reports.

Pass the directory containing LAYOUTS.tsv and LAYOUT-CONTROLS.tsv, followed by
the output path profiles/data/smart_base.json.gz. Unsupported navigation grids,
desks, factory controls and audio are omitted from the bed catalog.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

type Binding = tuple[int | None, int | None, int, bool, bool]
type Layout = tuple[int, list[str], dict[str, Binding]]

# The resource keys distinguish controls which share an opcode in different layouts.
ACTIONS = {
    "com_first_up_once": "raise_head",
    "com_second_up_once": "raise_foot",
    "k_first_second_once_up": "raise_head_and_foot",
    "k_first_up_second_down": "head_up_foot_down",
    "k_second_up_first_down": "foot_up_head_down",
    "k_flat": "flat",
    "k_flat2": "flat_2",
    "k_flat_sleep_back": "flat_sleep",
    "k_flat_sleep_save": "save_flat_sleep",
    "k_zg_back": "zero_g",
    "k_zg_save": "save_zero_g",
    "k_zg2_return": "zero_g_2",
    "k_zg2_set": "save_zero_g_2",
    "k_snore_back": "anti_snore",
    "k_snore_save": "save_anti_snore",
    "k_tv_back": "tv",
    "k_tv_save": "save_tv",
    "k_lounge_back": "lounge",
    "k_lounge_save": "save_lounge",
    "k_yoga_back": "yoga",
    "k_yoga_save": "save_yoga",
    "k_read_back": "reading",
    "k_read_set": "save_reading",
    "k_relax_back": "relax",
    "com_relax_set": "save_relax",
    "com_sleep_back": "sleep",
    "com_sleep_set": "save_sleep",
    "com_unwind_back": "unwind",
    "com_unwind_set": "save_unwind",
    "com_wakeup_back": "wake_up",
    "com_wakeup_set": "save_wake_up",
    "com_lumbar_back_pos": "lumbar_preset",
    "com_lumbar_set_pos": "save_lumbar_preset",
    "k_side_sleeper_back": "side_sleep",
    "k_side_sleeper_set": "save_side_sleep",
    "k_m2_back_old2": "memory_2",
    "k_m1_back_old2": "memory_1",
    "k_m1_set_old2": "save_memory_1",
    "k_m2_set_old2": "save_memory_2",
    "k_ubl_on_off": "light_toggle",
    "k_ubl_off": "light_off",
    "k_lock": "child_lock",
    "k_reset": "reset",
    "k_sync_on": "sync_on",
    "k_sync_off": "sync_off",
    "com_msg_on": "massage_on",
    "com_msg_off": "massage_off",
    "com_msg_off2": "massage_off",
    "com_msg_off3": "massage_off",
    "k_msg1_off_old2": "massage_off",
    "k_msg_mode": "massage_mode",
    "k_msg_wave": "massage_wave",
    "com_msg_wave_third": "massage_wave",
    "k_msg_pulse": "massage_pulse",
    "k_msg_pulse_old": "massage_pulse",
    "com_msg_constant": "massage_constant",
    "k_msg_on_off": "massage_toggle",
    "k_msg_first_on_off": "massage_head_toggle",
    "k_msg_second_on_off": "massage_foot_toggle",
    "com_msg1_intensity_inc": "massage_head_up",
    "com_msg1_intensity_dec": "massage_head_down",
    "com_msg2_intensity_inc": "massage_foot_up",
    "com_msg2_intensity_dec": "massage_foot_down",
    "k_msg_intensity_inc": "massage_intensity_up",
    "com_msg_intensity_dec": "massage_intensity_down",
    "com_msg_speed_inc": "massage_speed_up",
    "com_msg_speed_dec": "massage_speed_down",
    "k_msg_intensity_first": "massage_intensity_1",
    "k_msg_intensity2_old": "massage_intensity_2",
    "k_msg_intensity_third": "massage_intensity_3",
    "com_msg_head_intensity2": "massage_head_intensity_2",
    "com_msg_foot_intensity2": "massage_foot_intensity_2",
    "com_msg_aroma": "aroma_mode",
    "k_motor_keep_15": "movement_timer_15",
    "com_motor_keep_30": "movement_timer_30",
    "adjust_volume": "audio_volume_cycle",
    "swtch_music": "audio_track_cycle",
    "turn_off_music": "audio_off",
    "k_music_lock": "audio_lock",
    "k_previous": "audio_previous_track",
    "k_next": "audio_next_track",
    "k_on_off": "audio_toggle",
    "k_start_pause": "audio_play_pause",
    "k_volume_down": "audio_volume_down",
    "k_volume_up": "audio_volume_up",
    "k_vibration": "audio_vibration",
    "alarm_mode1": "wake_mode_1",
    "alarm_mode2": "wake_mode_2",
    "k_motor2_up_old2": "motor_2_up",
    "k_flat_old2": "flat",
    "k_set_old": "massage_head_off",
    "k_lounge_back_old2": "lounge",
    "k_motor1_2_up_old": "motor_1_2_up",
}
for index in range(1, 6):
    ACTIONS[f"k_m{index}_back"] = f"memory_{index}"
    ACTIONS[f"k_m{index}_save"] = f"save_memory_{index}"
for minutes in (10, 20, 30):
    for suffix in ("", "_new"):
        ACTIONS[f"com_msg_{minutes}min{suffix}"] = f"massage_timer_{minutes}"


def action_for(resource: str, layout: str, case: str, frame: int | None) -> str:
    if case.startswith("motor"):
        direction = "up" if frame in (0x3F, 0x41, 0x71) else "down"
        return f"motor_{case[-1]}_{direction}"
    if layout in {"YFRM", "YGRM", "BRRM", "APRM", "AQRM"}:
        if resource in ("k_first_up_second_down", "k_second_up_first_down"):
            return "style_release" if resource.startswith("k_first") else "style_hold"
    match = re.fullmatch(r"(?:k|com)_motor(\d(?:_\d)?(?:_tilt)?)_(up|down)", resource)
    if match:
        return f"motor_{match[1]}_{match[2]}"
    return ACTIONS[resource]


def read_tsv(path: Path) -> list[dict[str, str]]:
    with path.open() as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def main() -> None:
    source, output = map(Path, sys.argv[1:])
    layouts = read_tsv(source / "LAYOUTS.tsv")
    rows = read_tsv(source / "LAYOUT-CONTROLS.tsv")
    result: dict[str, Layout] = {}
    for row in layouts:
        layout = row["layout"]
        modes = row["modes (value:label or drawable)"]
        alarms = row["alarm attributes in traversal order"]
        result[layout] = (
            len(modes.split("; ")) - 1 if modes else 0,
            [ACTIONS[value.split("=")[0]] for value in alarms.split("; ") if value],
            {},
        )

    conflicts: defaultdict[tuple[str, str], set[Binding]] = defaultdict(set)
    for row in rows:
        framed, raw = row["P1 mode 0"], row["P2"]
        if row["case"] == "release/hold selector":
            # traverseView gives the selectors the ordinary touch listener too, so a tap
            # sends their press-short operand once before the click switches the style
            # (RemoteFragment.java:1324-1327, onTouch :1497-1606, Utils.combineData).
            raw = row["short resource"].split("=")[1].lower()
            code = int(raw, 16)
            framed = bytes((0x6E, 1, 0, code, (0x6F + code) % 256)).hex()
        if not (framed or raw):
            continue
        prototype = bytes.fromhex(framed)
        code = prototype[3] if framed else None
        if code is not None:
            assert len(prototype) == 5 and prototype[:3] == b"\x6e\x01\x00"
            assert prototype[4] == sum(prototype[:4]) % 256
            for mode in (1, 2):
                if other := row[f"P1 mode {mode}"]:
                    assert bytes.fromhex(other) == bytes(
                        (0x6E, 1, mode, code, (prototype[4] + mode) % 256)
                    )
        raw_code = int(raw, 16) if raw else None
        if raw:
            assert len(raw) == 2
        case = row["case"]
        if case.endswith("save"):
            resource = row["long resource"]
            delay = 1 if case == "memory armed / save" else int(row["long threshold ms"])
        else:
            resource = row["short resource"] or row["short-old resource"]
            delay = 0
        key = action_for(resource.split("=")[0], row["layout"], case, code)
        if row["layout"] == "A3RM" and row["XML line"] == "87":
            key = "massage_on"
        elif row["layout"] in {"BERM", "MMRM"} and "msg_off" in row["drawable/text"]:
            if key == "massage_timer_10":
                key = "massage_off"
        elif row["layout"] == "ONRM" and row["XML line"] == "9":
            key = "position_1"
        if key.startswith("audio_"):
            continue
        if case.startswith(("Hold /", "Hold only")):
            key = f"hold:{key}"
        bindings = result[row["layout"]][2]
        raw_release = not (case.endswith("save") and not row["short resource"])
        binding = (code, raw_code, delay, row["gesture"] == "1", raw_release)
        if key in bindings and bindings[key] != binding:
            existing = bindings[key]
            if (row["layout"], key) in {
                ("HCRM", "save_memory_1"),
                ("OMRM", "save_memory_1"),
            } and existing[:2] == binding[:2]:
                # Both UI paths save the same slot; prefer the dedicated save control.
                bindings[key] = min(existing, binding, key=lambda item: item[2])
            else:
                conflicts[row["layout"], key].update((existing, binding))
        else:
            bindings[key] = binding

    for layout in (
        "209A05",
        "6HRM",
        "FWRM",
        "QRRM",
        "RMCS",
        "TEST",
        "WFRM",
        "ZRS0",
        "ZRS1",
        "ZRS2",
        "ZRS3",
    ):
        assert not result[layout][2], layout
        del result[layout]
    assert not conflicts, dict(conflicts)
    print("Layouts:", len(result), "actions:", sum(len(row[2]) for row in result.values()))
    output.write_bytes(
        gzip.compress(json.dumps(result, separators=(",", ":"), sort_keys=True).encode(), mtime=0)
    )


if __name__ == "__main__":
    main()
