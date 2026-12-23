"""Frozen test vectors from `com.intretech.app.suta` 1.0.3 (versionCode 3)."""

from __future__ import annotations

from typing import Final

# Intretech framed TX vectors (MAC starts with A4:0D:BC, MyBleUtil.makePackage)
TX_INTRETECH_VECTORS: Final[tuple[tuple[str, dict[str, object], str], ...]] = (
    ("verify_pin_default_123456", {"kind": "pin", "subcmd": 0x32, "pin": "123456", "pkg_idx": 0}, "AF08004432040001E240AB"),
    ("get_bed_count", {"kind": "query", "subcmd": 0x52, "bed": 0x21, "pkg_idx": 1}, "AF06012252022101B1"),
    ("get_bed_position_left_or_both", {"kind": "query", "subcmd": 0x53, "bed": 0x23, "pkg_idx": 2}, "AF06022253022101AF"),
    ("get_bed_position_right", {"kind": "query", "subcmd": 0x53, "bed": 0x22, "pkg_idx": 3}, "AF06032253022201AD"),
    ("sync_device_time_2026_12_22_tue_08_30_45", {"kind": "sync_time", "year": 2026, "month": 12, "day": 22, "week": 2, "hour": 8, "minute": 30, "second": 45, "pkg_idx": 4}, "AF0D04225009231A0C1602081E2D010F"),
    ("get_device_version", {"kind": "query", "subcmd": 0x58, "bed": 0x21, "pkg_idx": 5}, "AF06052258022101A7"),
    ("head_up_press_left", {"kind": "key", "key": 0x01, "bed": 0x21, "is_action": True, "pkg_idx": 6}, "AF06062201022101FD"),
    ("head_up_release_stop_left", {"kind": "key", "key": 0x01, "bed": 0x21, "is_action": False, "pkg_idx": 7}, "AF06072201022100FD"),
    ("back_up_press_both", {"kind": "key", "key": 0x07, "bed": 0x23, "is_action": True, "pkg_idx": 8}, "AF06082207022301F3"),
    ("back_up_release_stop_both", {"kind": "key", "key": 0x07, "bed": 0x23, "is_action": False, "pkg_idx": 9}, "AF06092207022300F3"),
    ("waist_lumbar_up_press_right", {"kind": "key", "key": 0x05, "bed": 0x22, "is_action": True, "pkg_idx": 10}, "AF060A2205022201F4"),
    ("flat_preset_left", {"kind": "key", "key": 0x0D, "bed": 0x21, "is_action": True, "pkg_idx": 11}, "AF060B220D022101EC"),
    ("zero_gravity_save_left", {"kind": "key", "key": 0x15, "bed": 0x21, "is_action": True, "pkg_idx": 12}, "AF060C2215022101E3"),
    ("memory_m1_recall", {"kind": "key", "key": 0x0E, "bed": 0x21, "is_action": True, "pkg_idx": 13}, "AF060D220E022101E9"),
    ("memory_500i_save", {"kind": "key", "key": 0x1A, "bed": 0x21, "is_action": True, "pkg_idx": 14}, "AF060E221A022101DC"),
    ("under_bed_light_toggle", {"kind": "key", "key": 0x13, "bed": 0x21, "is_action": True, "pkg_idx": 15}, "AF060F2213022101E2"),
    ("massage_500i_intensity_high", {"kind": "key", "key": 0x24, "bed": 0x21, "is_action": True, "pkg_idx": 16}, "AF06102224022101D0"),
    ("get_electronic_status", {"kind": "query", "subcmd": 0x55, "bed": 0x21, "pkg_idx": 17}, "AF061122550221019E"),
    ("get_light_sensor_status", {"kind": "query", "subcmd": 0x71, "bed": 0x21, "pkg_idx": 18}, "AF0612227102210181"),
    ("set_light_sensor_on", {"kind": "sensor", "enabled": True, "pkg_idx": 19}, "AF061322720223017D"),
    ("set_alarm_left_id0_0730_weekdays_zerog_backlow_repeat", {"kind": "alarm", "bed": 0x21, "clock_id": 0, "minute": 30, "hour": 7, "week_mask": 0x1F, "position_id": 0, "shake_mask": 0x12, "clock_type": 2, "pkg_idx": 20}, "AF0C1422510821001E071F0012023C"),
    ("delete_alarm_left_id0", {"kind": "alarm", "bed": 0x21, "clock_id": 0, "minute": 30, "hour": 7, "week_mask": 0x1F, "position_id": 0, "shake_mask": 0x12, "clock_type": -1, "pkg_idx": 21}, "AF0C1522510821001E071F0012FF3E"),
    ("modify_pin_654321", {"kind": "pin", "subcmd": 0x30, "pin": "654321", "pkg_idx": 22}, "AF08164430040009FBF1C5"),
    ("reset_ble_after_pin_change", {"kind": "reset_ack", "pkg_idx": 23}, "AF0617664402210165"),
    ("rename_ble_MYBED", {"kind": "rename", "name": "MYBED", "pkg_idx": 24}, "AF0A184431064D594245440042"),
)

# Legacy raw 5-byte TX vectors (non-A4:0D:BC MAC, RemoteOldFragment)
TX_LEGACY_VECTORS: Final[tuple[tuple[str, int, int, str], ...]] = (
    ("head_up_press_both", 0x00, 0x000001, "0100000001"),
    ("release_stop_both", 0x00, 0x000000, "0100000000"),
    ("back_up_press_left", 0x01, 0x000040, "0101000040"),
    ("foot_down_press_right", 0x02, 0x000008, "0102000008"),
    ("zero_gravity_recall_both", 0x00, 0x000800, "0100000800"),
    ("zero_gravity_save_both", 0x00, 0x200000, "0100200000"),
    ("flat_both", 0x00, 0x001000, "0100001000"),
    ("under_bed_light_both", 0x00, 0x040000, "0100040000"),
    ("timer_press_both", 0x00, 0x020000, "0100020000"),
    ("massage_500i_high_left", 0x01, 0x400000, "0101400000"),
)

# RX parser frozen vectors (0xBF Intretech + unframed Legacy timer)
RX_INTRETECH_POSITION_HEX: Final = "BF11540F2132196432000A000F00080014440150"
RX_INTRETECH_VERSION_HEX: Final = "BF0456021601CD"
RX_INTRETECH_PIN_OK_HEX: Final = "BF0332010109"
RX_INTRETECH_STATUS_HEX: Final = "BF0E550C010101000101010100000101C8"
RX_INTRETECH_ALARM_HEX: Final = "BF0A510821001E071F00120264"
RX_INTRETECH_TIMER_HEX: Final = "BF0302010139"
RX_INTRETECH_BED_COUNT_HEX: Final = "BF03530102E7"
RX_INTRETECH_SENSOR_HEX: Final = "BF03570101E4"
RX_LEGACY_900I_TIMER_30_HEX: Final = "100002"
