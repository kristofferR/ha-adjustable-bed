"""Generate protocol tables for the SUTA (Intretech) codec guide."""

from __future__ import annotations

from custom_components.adjustable_bed.codec import suta_intretech as wire
from custom_components.adjustable_bed.profiles import suta_intretech as app

from ._common import Block, _block, _hex, _table

_GUIDE = "docs/beds/suta-intretech.md"


def _transport() -> str:
    return _block(
        _table(
            ("Protocol selector", "Service UUID", "Write UUID", "Notify UUID", "Write mode"),
            (
                (
                    f"MAC prefix `{wire.INTRETECH_MAC_PREFIX}` (Intretech framed)",
                    f"`{wire.SERVICE_UUID}`",
                    f"`{wire.WRITE_CHAR_UUID}`",
                    f"`{wire.NOTIFY_CHAR_UUID}`",
                    f"With response when advertised, {wire.MTU_CHUNK_SIZE}-byte chunks",
                ),
                (
                    f"Other MAC addresses (Legacy 5-byte)",
                    f"`{wire.SERVICE_UUID}`",
                    f"`{wire.WRITE_CHAR_UUID}`",
                    f"`{wire.NOTIFY_CHAR_UUID}`",
                    "With response when advertised",
                ),
            ),
        )
    )


def _models() -> str:
    rows = []
    for key, layout in app.LAYOUTS.items():
        prefixes = ", ".join(
            f"`{prefix}`" for prefix, target in app.MODEL_NAME_PREFIXES if target == key
        )
        rows.append(
            (
                layout.label,
                f"`{key}`",
                prefixes,
                ", ".join(layout.motors),
                str(layout.memory_slots),
                "500i low/med/high" if layout.uses_500i_massage else ("Yes" if layout.has_massage else "No"),
                "Yes" if layout.has_light else "No",
            )
        )
    return _block(
        _table(
            ("Model", "Variant", "Bluetooth name prefixes", "Motors", "Memories", "Massage", "Light"),
            rows,
        )
    )


def _intretech_keys() -> str:
    entries: tuple[tuple[str, int, str], ...] = (
        ("Head up (press / release)", wire.KEY_HEAD_UP, "800h, 900i"),
        ("Head down (press / release)", wire.KEY_HEAD_DOWN, "800h, 900i"),
        ("Foot / legs up (press / release)", wire.KEY_FOOT_UP, "All"),
        ("Foot / legs down (press / release)", wire.KEY_FOOT_DOWN, "All"),
        ("Lumbar / waist up (press / release)", wire.KEY_WAIST_UP, "800l, 900i"),
        ("Lumbar / waist down (press / release)", wire.KEY_WAIST_DOWN, "800l, 900i"),
        ("Back up (press / release)", wire.KEY_BACK_UP, "All"),
        ("Back down (press / release)", wire.KEY_BACK_DOWN, "All"),
        ("Head massage step", wire.KEY_HEAD_SHAKE, "800l, 800h, 900i"),
        ("Foot massage step", wire.KEY_FOOT_SHAKE, "800l, 800h, 900i"),
        ("Massage mode step", wire.KEY_MASSAGE, "800l, 800h, 900i"),
        ("Head massage toggle", wire.KEY_HEAD_SHAKE_SWITCH, "500i"),
        ("Foot massage toggle", wire.KEY_FOOT_SHAKE_SWITCH, "500i"),
        ("Massage intensity low", wire.KEY_INTENSITY_LOW, "500i"),
        ("Massage intensity medium", wire.KEY_INTENSITY_MEDIUM, "500i"),
        ("Massage intensity high", wire.KEY_INTENSITY_HIGH, "500i"),
        ("Massage timer step", wire.KEY_TIMER, "500i, 800l, 800h, 900i"),
        ("Zero gravity", wire.KEY_ZEROG, "All"),
        ("Save zero gravity", wire.KEY_SAVE_ZEROG, "All (confirmed)"),
        ("Flat", wire.KEY_FLAT, "All"),
        ("Memory 1", wire.KEY_M1, "800l, 800h, 900i"),
        ("Memory 2", wire.KEY_M2, "800l, 800h, 900i"),
        ("Save memory 1", wire.KEY_SAVE_M1, "800l, 800h, 900i (confirmed)"),
        ("Save memory 2", wire.KEY_SAVE_M2, "800l, 800h, 900i (confirmed)"),
        ("Memory (500i)", wire.KEY_MEMORY, "500i"),
        ("Save memory (500i)", wire.KEY_SAVE_MEMORY, "500i (confirmed)"),
        ("Under-bed light toggle", wire.KEY_LIGHT, "800l, 800h, 900i"),
    )
    rows = []
    for label, key, models in entries:
        press = _hex(wire.key_frame(key, bed=wire.BED_LEFT, is_action=True, package_index=0))
        if key <= wire.KEY_BACK_DOWN:
            rel = _hex(wire.key_frame(key, bed=wire.BED_LEFT, is_action=False, package_index=1))
            frame_col = f"{press} / {rel}"
        else:
            frame_col = press
        rows.append((label, f"`0x{key:02X}`", frame_col, models))
    return _block(_table(("Control", "Key", "Example frame (Left, index 0)", "Models"), rows))


def _intretech_queries() -> str:
    rows = (
        (
            "Verify PIN (`123456`)",
            "`0x44` / `0x32`",
            _hex(wire.pin_frame(wire.SUBCMD_TEST_PIN, app.DEFAULT_PIN, package_index=0)),
        ),
        (
            "Modify PIN (`654321`)",
            "`0x44` / `0x30`",
            _hex(wire.pin_frame(wire.SUBCMD_MODIFY_PIN, "654321", package_index=0)),
        ),
        (
            "Reset BLE ACK (after PIN change)",
            "`0x66` / `0x44`",
            _hex(wire.reset_ble_ack_frame(package_index=0)),
        ),
        (
            "Rename BLE (`MYBED1`)",
            "`0x44` / `0x31`",
            _hex(wire.rename_frame("MYBED1", package_index=0)),
        ),
        (
            "Get split bed count",
            "`0x22` / `0x52`",
            _hex(wire.query_frame(wire.SUBCMD_GET_BED_COUNT, bed=wire.BED_LEFT, package_index=0)),
        ),
        (
            "Get bed position",
            "`0x22` / `0x53`",
            _hex(wire.query_frame(wire.SUBCMD_GET_BED_POSITION, bed=wire.BED_LEFT, package_index=0)),
        ),
        (
            "Get electronic diagnostics",
            "`0x22` / `0x55`",
            _hex(wire.query_frame(wire.SUBCMD_GET_BED_STATUS, bed=wire.BED_LEFT, package_index=0)),
        ),
        (
            "Get firmware version",
            "`0x22` / `0x58`",
            _hex(wire.query_frame(wire.SUBCMD_GET_BED_VERSION, bed=wire.BED_LEFT, package_index=0)),
        ),
        (
            "Get lamp sensor status",
            "`0x22` / `0x71`",
            _hex(wire.query_frame(wire.SUBCMD_GET_SENSOR_STATUS, bed=wire.BED_LEFT, package_index=0)),
        ),
        (
            "Set lamp sensor on",
            "`0x22` / `0x72`",
            _hex(wire.set_sensor_frame(True, package_index=0)),
        ),
        (
            "Sync clock (2026-12-22 14:30:45 Tue)",
            "`0x22` / `0x50`",
            _hex(
                wire.sync_time_frame(
                    year=2026,
                    month=12,
                    day=22,
                    weekday_mon1_sun7=2,
                    hour=14,
                    minute=30,
                    second=45,
                    package_index=0,
                )
            ),
        ),
        (
            "Set alarm (slot 1, 07:30 Mon-Fri, ZeroG)",
            "`0x22` / `0x51`",
            _hex(
                wire.alarm_frame(
                    bed=wire.BED_LEFT,
                    clock_id=0,
                    minute=30,
                    hour=7,
                    week_mask=0x1F,
                    position_id=wire.ALARM_POS_ZEROG,
                    shake_mask=wire.encode_alarm_shake_mask(1, 0),
                    clock_type=wire.ALARM_TYPE_REPEAT,
                    package_index=0,
                )
            ),
        ),
    )
    return _block(_table(("Operation", "Type / Subcmd", "Example frame (index 0)"), rows))


def _legacy_keys() -> str:
    entries: tuple[tuple[str, int, str], ...] = (
        ("Stop / release", wire.LEGACY_KEY_STOP, "All"),
        ("Head up", wire.LEGACY_KEY_HEAD_UP, "900i"),
        ("Head down", wire.LEGACY_KEY_HEAD_DOWN, "900i"),
        ("Foot / legs up", wire.LEGACY_KEY_FOOT_UP, "All"),
        ("Foot / legs down", wire.LEGACY_KEY_FOOT_DOWN, "All"),
        ("Lumbar / waist up", wire.LEGACY_KEY_WAIST_UP, "900i"),
        ("Lumbar / waist down", wire.LEGACY_KEY_WAIST_DOWN, "900i"),
        ("Back up", wire.LEGACY_KEY_BACK_UP, "All"),
        ("Back down", wire.LEGACY_KEY_BACK_DOWN, "All"),
        ("Head massage", wire.LEGACY_KEY_HEAD_SHAKE, "500i, 900i"),
        ("Foot massage", wire.LEGACY_KEY_FOOT_SHAKE, "500i, 900i"),
        ("Massage mode (900i) / medium intensity (500i)", wire.LEGACY_KEY_MASSAGE_TWO, "500i, 900i"),
        ("Massage intensity low", wire.LEGACY_KEY_MASSAGE_ONE, "500i"),
        ("Massage intensity high", wire.LEGACY_KEY_MASSAGE_THREE, "500i"),
        ("Massage timer", wire.LEGACY_KEY_TIMER, "500i, 900i"),
        ("Zero gravity", wire.LEGACY_KEY_ZEROG, "All"),
        ("Save zero gravity", wire.LEGACY_KEY_SAVE_ZEROG, "All (confirmed)"),
        ("Flat", wire.LEGACY_KEY_FLAT, "All"),
        ("Memory 1 (900i) / Memory (500i)", wire.LEGACY_KEY_M1, "500i, 900i"),
        ("Memory 2", wire.LEGACY_KEY_M2, "900i"),
        ("Save memory 1 (900i) / Save memory (500i)", wire.LEGACY_KEY_SAVE_M1, "500i, 900i (confirmed)"),
        ("Save memory 2", wire.LEGACY_KEY_SAVE_M2, "900i (confirmed)"),
        ("Under-bed light toggle", wire.LEGACY_KEY_LIGHT, "900i"),
    )
    rows = [
        (
            label,
            _hex(wire.legacy_frame(code, bed=wire.LEGACY_BED_BOTH)),
            _hex(wire.legacy_frame(code, bed=wire.LEGACY_BED_LEFT)),
            models,
        )
        for label, code, models in entries
    ]
    return _block(_table(("Control", "Both (`0x00`)", "Left (`0x01`)", "Models"), rows))


BLOCKS: list[Block] = [
    (_GUIDE, "suta-intretech-transport", _transport),
    (_GUIDE, "suta-intretech-models", _models),
    (_GUIDE, "suta-intretech-keys", _intretech_keys),
    (_GUIDE, "suta-intretech-queries", _intretech_queries),
    (_GUIDE, "suta-intretech-legacy", _legacy_keys),
]
