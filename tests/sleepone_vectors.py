"""What SLEEPONE AI 1.3.5 and SE SLEEP 1.3.4 send over Bluetooth without an account.

Frozen messages, without their CR LF. Each names the models whose page sends it.
"""

from typing import Final

# fmt: off
FRAMES: Final[dict[str, tuple[str, str]]] = {
    "back_up_press": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":1}]}'),
    "back_down_press": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":2,"piid":1}]}'),
    "back_release": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":0,"piid":1}]}'),
    "waist_up_press_3_motors": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":2}]}'),
    "leg_down_press": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":2,"piid":3}]}'),
    "leg_release": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":0,"piid":3}]}'),
    "back_up_without_an_account": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":1}]}'),
    "night_light_on": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":true,"piid":1}]}'),
    "night_light_off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":false,"piid":1}]}'),
    "night_light_time_480": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":480,"piid":2}]}'),
    "head_massage_on": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":true,"piid":1}]}'),
    "head_massage_time_30": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":30,"piid":3}]}'),
    "head_massage_frequency_3": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":3,"piid":4}]}'),
    "head_massage_intensity_85": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":85,"piid":5}]}'),
    "leg_massage_off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":false,"piid":1}]}'),
    "leg_massage_intensity_30": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":30,"piid":5}]}'),
    "save_custom_1": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1,"piid":1}]}'),
    "save_custom_2": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1,"piid":2}]}'),
    "replay_saved_back_angle_45": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":45,"piid":1}]}'),
    "replay_saved_leg_angle_20": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":20,"piid":2}]}'),
    "replay_saved_waist_angle_10": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":10,"piid":3}]}'),
    "bed_clock_1700000000": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1700000000,"piid":3}]}'),
    "bed_time_zone_utc_8": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":80,"piid":4}]}'),
    "bed_time_zone_utc_5_30": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":50,"piid":4}]}'),
    "bed_time_zone_utc_minus_3_30": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":-30,"piid":4}]}'),
    "bed_alarm_1_07_30_mon_fri_weekly_zero_gravity": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":12,"value":"02be071e01","piid":1}]}'),
    "bed_alarm_5_off_22_05_once_on_sunday_flat": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":12,"value":"0001160504","piid":5}]}'),
    "mattress_left_shoulder_target_30": ("a12,a8,a6", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":30,"piid":13}]}'),
    "mattress_right_foot_target_50": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":50,"piid":24}]}'),
    "mattress_left_mode_automatic": ("a12,a8,a6", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":1,"piid":1}]}'),
    "mattress_right_yoga_undulation": ("a12,a8", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":2,"piid":5}]}'),
    "mattress_left_traction_waist": ("a12,a8,a6", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":2,"piid":3}]}'),
    "mattress_right_snore_intervention_on": ("a12,a8", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":true,"piid":8}]}'),
    "mattress_left_leg_heating_50": ("a12,a8,a6", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":50,"piid":3}]}'),
    "mattress_save_left_targets": ("a12,a8,a6", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":5,"aiid":1}}'),
    "mattress_save_right_targets": ("a12,a8", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":5,"aiid":2}}'),
    "mattress_large_adjustment_on": ("a12,a8,a6", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":true,"piid":8}]}'),
    "mattress_sleep_report_count_bed_1": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"count\\",\\"bed\\":1}","piid":1}]}'),
    "pillow_left_airbag_target_35": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":35,"piid":4}]}'),
    "pillow_mode_breath": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":4,"piid":1}]}'),
    "pillow_led_brightness_100": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":100,"piid":9}]}'),
    "pillow_save_targets": ("p1,p2", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":4,"aiid":1}}'),
    "query_motor_and_massage_capability": ("k1", '{"method":"get_status","clientToken":"","params":[{"siid":"8","piid":"5"},{"siid":"8","piid":"6"}]}'),
    "query_device_info_first_batch": ("", '{"method":"get_status","clientToken":"","params":[{"siid":"1","piid":"2"},{"siid":"1","piid":"3"},{"siid":"1","piid":"4"},{"siid":"1","piid":"5"}]}'),
    "preset_flat": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":4,"piid":2}]}'),
    "preset_zero_gravity": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":1,"piid":2}]}'),
    "preset_reading": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":2,"piid":2}]}'),
    "preset_movie": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":3,"piid":2}]}'),
    "preset_assisted_stand": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":5,"piid":2}]}'),
    "preset_gaming": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":6,"piid":2}]}'),
    "preset_leisure": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":18,"piid":2}]}'),
    "preset_sleep_assist": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":10,"piid":2}]}'),
    "preset_yoga": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":11,"piid":2}]}'),
    "preset_snore_intervention": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":7,"piid":2}]}'),
    "preset_custom_1": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":14,"piid":2}]}'),
    "preset_custom_2": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":15,"piid":2}]}'),
}
# fmt: on

# fmt: off
# The older SE SLEEP 1.3.4 runs the same products.
SE_SLEEP_FRAMES: Final[dict[str, tuple[str, str]]] = {
    "bed-back-up": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":1}]}'),
    "bed-back-down": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":2,"piid":1}]}'),
    "bed-back-stop": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":0,"piid":1}]}'),
    "bed-lumbar-up": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":2}]}'),
    "bed-lumbar-down": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":2,"piid":2}]}'),
    "bed-lumbar-stop": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":0,"piid":2}]}'),
    "bed-leg-up": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":1,"piid":3}]}'),
    "bed-leg-down": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":2,"piid":3}]}'),
    "bed-leg-stop": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":11,"value":0,"piid":3}]}'),
    "bed-mode-flat": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":4,"piid":2}]}'),
    "bed-mode-tv": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":3,"piid":2}]}'),
    "bed-mode-reading": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":2,"piid":2}]}'),
    "bed-mode-zero_gravity": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":1,"piid":2}]}'),
    "bed-mode-sleep": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":17,"piid":2}]}'),
    "bed-mode-leisure": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":18,"piid":2}]}'),
    "bed-mode-anti_snore": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":7,"piid":2}]}'),
    "bed-mode-custom1": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":14,"piid":2}]}'),
    "bed-mode-custom2": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":2,"value":15,"piid":2}]}'),
    "bed-save-1": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1,"piid":1}]}'),
    "bed-save-2": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1,"piid":2}]}'),
    "bed-angle-back": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":45,"piid":1}]}'),
    "bed-angle-leg": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":30,"piid":2}]}'),
    "bed-angle-waist": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":10,"value":20,"piid":3}]}'),
    "bed-light-on": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":true,"piid":1}]}'),
    "bed-light-off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":false,"piid":1}]}'),
    "bed-light-time": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":3,"value":120,"piid":2}]}'),
    "bed-massage-back-freq": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":2,"piid":4}]}'),
    "bed-massage-back-int": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":60,"piid":5}]}'),
    "bed-massage-back-time": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":15,"piid":3}]}'),
    "bed-massage-back-off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":false,"piid":1}]}'),
    "bed-massage-leg-freq": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":3,"piid":4}]}'),
    "bed-massage-leg-int": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":85,"piid":5}]}'),
    "bed-massage-leg-time": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":30,"piid":3}]}'),
    "bed-massage-leg-off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":false,"piid":1}]}'),
    "bed-time-zone": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":80,"piid":4}]}'),
    "bed-time-sync": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":1766448000,"piid":3}]}'),
    "bed-alarm-1": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":12,"value":"02be071e11","piid":1}]}'),
    "bed-alarm-5-off": ("k1", '{"method":"control","clientToken":"","params":[{"did":"","siid":12,"value":"0001160504","piid":5}]}'),
    "mat-left-shoulder": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":35,"piid":13}]}'),
    "mat-left-foot": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":10,"piid":18}]}'),
    "mat-right-shoulder": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":50,"piid":19}]}'),
    "mat-right-foot": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":50,"piid":24}]}'),
    "mat-left-custom": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":0,"piid":1}]}'),
    "mat-left-ai": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":1,"piid":1}]}'),
    "mat-left-yoga": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":2,"piid":1}]}'),
    "mat-left-trac": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":3,"piid":1}]}'),
    "mat-right-ai": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":1,"piid":4}]}'),
    "mat-left-yoga-breath": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":1,"piid":2}]}'),
    "mat-right-yoga-und": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":2,"piid":5}]}'),
    "mat-left-trac-waist": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":2,"piid":3}]}'),
    "mat-right-trac-foot": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":5,"piid":6}]}'),
    "mat-left-snore": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":true,"piid":7}]}'),
    "mat-right-snore": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":false,"piid":8}]}'),
    "mat-left-heat": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":38,"piid":3}]}'),
    "mat-right-heat-off": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":0,"piid":4}]}'),
    "mat-left-save": ("a12", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":5,"aiid":1}}'),
    "mat-right-save": ("a12", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":5,"aiid":2}}'),
    "mat-delay": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":20,"piid":5}]}'),
    "mat-threshold": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":5,"piid":6}]}'),
    "mat-threshold2": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":3,"piid":7}]}'),
    "mat-adjusting": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":true,"piid":8}]}'),
    "mat-time-zone": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":-30,"piid":4}]}'),
    "mat-time-sync": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":1766448000,"piid":2}]}'),
    "mat-alarm-right-5": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":8,"value":"02ff060002","piid":10}]}'),
    "mat-report-count": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"count\\",\\"bed\\":0}","piid":1}]}'),
    "mat-report-size": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"size\\",\\"bed\\":1,\\"rpt\\":2}","piid":1}]}'),
    "mat-report-data-1": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"data\\",\\"bed\\":1,\\"rpt\\":2,\\"offset\\":0,\\"size\\":5200}","piid":1}]}'),
    "mat-report-data-2": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"data\\",\\"bed\\":1,\\"rpt\\":2,\\"offset\\":400}","piid":1}]}'),
    "mat-report-del": ("a12", '{"method":"control","clientToken":"","params":[{"did":"","siid":9,"value":"{\\"cmd\\":\\"del\\",\\"bed\\":0}","piid":1}]}'),
    "pil-left": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":20,"piid":4}]}'),
    "pil-neck": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":35,"piid":5}]}'),
    "pil-right": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":4,"value":50,"piid":6}]}'),
    "pil-save": ("p1,p2", '{"method":"action","clientToken":"","actionId":"dev_action","params":{"did":"","siid":4,"aiid":1}}'),
    "pil-mode-0": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":0,"piid":1}]}'),
    "pil-mode-1": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":1,"piid":1}]}'),
    "pil-mode-2": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":2,"piid":1}]}'),
    "pil-mode-3": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":3,"piid":1}]}'),
    "pil-mode-4": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":4,"piid":1}]}'),
    "pil-snore": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":5,"value":true,"piid":2}]}'),
    "pil-led": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":40,"piid":9}]}'),
    "pil-delay": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":20,"piid":5}]}'),
    "pil-threshold": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":5,"piid":6}]}'),
    "pil-threshold2": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":3,"piid":7}]}'),
    "pil-adjusting": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":false,"piid":8}]}'),
    "pil-time-zone": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":10,"piid":4}]}'),
    "pil-time-sync": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":1766448000,"piid":2}]}'),
    "pil-alarm-1": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":6,"value":"0202080f00","piid":1}]}'),
    "pil-report-count": ("p1,p2", '{"method":"control","clientToken":"","params":[{"did":"","siid":7,"value":"{\\"cmd\\":\\"count\\",\\"bed\\":0}","piid":1}]}'),
    "query-info-1": ("", '{"method":"get_status","clientToken":"","params":[{"siid":"1","piid":"2"},{"siid":"1","piid":"3"},{"siid":"1","piid":"4"},{"siid":"1","piid":"5"}]}'),
    "query-info-2": ("", '{"method":"get_status","clientToken":"","params":[{"siid":"2","piid":"1"}]}'),
    "query-one": ("", '{"method":"get_status","clientToken":"","params":[{"siid":"3","piid":"8"}]}'),
    "local-query": ("", '{"method":"get_status","clientToken":"","params":[{"siid":"2","piid":"2"}]}'),
}
# fmt: on

type _Value = bool | int | str


def _write(siid: int, piid: int, value: _Value) -> str:
    """A write as the frozen messages spell it, without the codec under test."""
    text = str(value).lower() if isinstance(value, bool) else f'"{value}"' if isinstance(value, str) else value
    return (
        '{"method":"control","clientToken":"","params":'
        f'[{{"did":"","siid":{siid},"value":{text},"piid":{piid}}}]}}'
    )


_MASSAGE: Final = {1: (True, False), 3: (1, 30), 4: (0, 3), 5: (30, 85)}
_ALARM: Final = "02be071e01"
# Every write the report's command tables list, with the ends of its range.
_BED: Final[dict[tuple[int, int], tuple[_Value, ...]]] = {
    **{(11, motor): (1, 2, 0) for motor in (1, 2, 3)},
    # SE SLEEP also has 17.
    (2, 2): (4, 1, 2, 3, 5, 6, 18, 10, 11, 7, 14, 15, 17),
    **{(10, axis): (30,) for axis in (1, 2, 3)},
    (8, 1): (1,), (8, 2): (1,), (3, 1): (True, False), (3, 2): (0, 480),
    **{(zone, piid): values for zone in (4, 5) for piid, values in _MASSAGE.items()},
    **{(12, slot): (_ALARM,) for slot in range(1, 6)},
}


def _mattress(sides: int, zones: int) -> dict[tuple[int, int], tuple[_Value, ...]]:
    rows: dict[tuple[int, int], tuple[_Value, ...]] = {
        (9, 8): (True, False), **{(9, piid): (0, 100) for piid in (5, 6, 7)},
    }
    for side in range(sides):
        rows |= {(5, 13 + 6 * side + zone): (10, 50) for zone in range(zones)}
        rows |= {
            (6, 1 + 3 * side): (0, 1, 2, 3), (6, 2 + 3 * side): (0, 1, 2),
            (6, 3 + 3 * side): tuple(range(zones)), (6, 7 + side): (True, False),
            (7, 3 + side): (0, 1, 50),
        }
        rows |= {(8, slot + 5 * side): (_ALARM,) for slot in range(1, 6)}
    return rows


_PILLOW: Final[dict[tuple[int, int], tuple[_Value, ...]]] = {
    **{(4, bag): (10, 60, 20, 35, 50) for bag in (4, 5, 6)},
    (5, 1): (0, 1, 2, 3, 4), (5, 2): (True, False), (7, 8): (True, False), (7, 9): (0, 100),
    **{(7, piid): (0, 100) for piid in (5, 6, 7)},
    **{(6, slot): ("02be071e02",) for slot in range(1, 6)},
}
WRITES: Final[dict[str, dict[str, str]]] = {
    model: {
        f"{siid}/{piid}={value}": _write(siid, piid, value)
        for (siid, piid), values in rows.items()
        for value in values
    }
    for model, rows in {
        "k1": _BED, "a12": _mattress(2, 6), "a8": _mattress(2, 4), "a6": _mattress(1, 6),
        "p1": _PILLOW, "p2": _PILLOW,
    }.items()
}

# Addresses, challenges and answers.
CHALLENGES: Final = (
    ("a1b2c3d4e5f6", "81010203040506", "82a6b7c2d3e4f5"),
    ("a1b2c3d4e5f6", "8101", "82a1b2c3d4e5f6"),
)
# A main and a secondary module of the same bed.
MAIN: Final = "030100000012a1b2c3d4e5f610220005010203040506"
SECONDARY: Final = "0300ffffffffa1b2c3d4e5f610220005010203040506"
# What SLEEPONE AI's bed page offers, in its order, by firmware version.
PRESETS: Final = (
    ("V1.0R14", (4, 1, 2, 3, 5, 6, 18, 10, 11, 7, 14, 15)),
    ("V1.0R13", (4, 1, 2, 3, 18, 10, 7, 14, 15)),
    ("", (4, 1, 2, 3, 18, 10, 7, 14, 15)),
)
# What SE SLEEP offers, whatever the firmware.
SE_SLEEP_PRESETS: Final = (4, 3, 2, 1, 17, 18, 7, 14, 15)
