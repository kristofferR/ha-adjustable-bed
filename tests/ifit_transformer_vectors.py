"""All 40 command arrays of iFit Transformer, in the frozen reports' order.

Both packages ship the same table under the same names.
"""

# Frozen report analysis.json SHA-256:
# com.customatic.beddingworld.iFit 1.0 (4)
# 2585d00272d1afa49da5d3349bb3ad0ef351dee4ee30785b11f4d55effe4a86d
# com.rle.beddingworld.iFit 1.0 (2)
# 339c41b71f7837466bf8aa9655a7485e724b3c8a90880a57db30bb4f28f9ddb6
VECTORS = (
    ("CBOX_AUTHENTICATION", "activate", "5a 0b 00 a5"),
    ("CBOX_DISCONNECTION", "teardown", "5a 0d 00 a5"),
    ("LIFT_RELEASE", "stop", "5a 01 03 10 30 0f a5"),
    ("LIFT_HEAD_UP", "head_up", "5a 01 03 10 30 00 a5"),
    ("LIFT_HEAD_DOWN", "head_down", "5a 01 03 10 30 01 a5"),
    ("LIFT_FOOT_UP", "feet_up", "5a 01 03 10 30 02 a5"),
    ("LIFT_FOOT_DOWN", "feet_down", "5a 01 03 10 30 03 a5"),
    ("LIFT_LEG_UP", "legs_up", "5a 01 03 10 30 04 a5"),
    ("LIFT_LEG_DOWN", "legs_down", "5a 01 03 10 30 05 a5"),
    ("LIFT_HEAD_UP_MAX", "head_up_max", "5a 01 03 10 40 00 a5"),
    ("LIFT_HEAD_DOWN_MAX", "head_down_max", "5a 01 03 10 40 01 a5"),
    ("LIFT_FOOT_UP_MAX", "feet_up_max", "5a 01 03 10 40 02 a5"),
    ("LIFT_FOOT_DOWN_MAX", "feet_down_max", "5a 01 03 10 40 03 a5"),
    ("LIFT_LEG_UP_MAX", "legs_up_max", "5a 01 03 10 40 04 a5"),
    ("LIFT_LEG_DOWN_MAX", "legs_down_max", "5a 01 03 10 40 05 a5"),
    ("LIFT_PRESET_FLAT", "flat", "5a 01 03 10 30 10 a5"),
    ("LIFT_PRESET_ANTI_SNORE", "anti_snore", "5a 01 03 10 30 16 a5"),
    ("LIFT_PRESET_LOUNGE", "lounge", "5a 01 03 10 30 17 a5"),
    ("LIFT_PRESET_ZERO_G", "zero_g", "5a 01 03 10 30 13 a5"),
    ("LIFT_PRESET_INCLINE", "incline", "5a 01 03 10 30 18 a5"),
    ("LIFT_PRESET_INVERSE", "inverse", "5a 01 03 10 30 14 a5"),
    ("LIFT_PRESET_STRETCH", "stretch", "5a 01 03 10 30 19 a5"),
    ("LIFT_MEMORY_ZERO_G", "save_zero_g", "5a 01 03 10 30 23 a5"),
    ("LIFT_MEMORY_INCLINE", "save_incline", "5a 01 03 10 30 28 a5"),
    ("LIFT_MEMORY_LOUNGE", "save_lounge", "5a 01 03 10 30 27 a5"),
    ("MASSAGE_HEAD_MOTOR_UP", "massage_head_up", "5a 01 03 10 30 60 a5"),
    ("MASSAGE_HEAD_MOTOR_DOWN", "massage_head_down", "5a 01 03 10 30 61 a5"),
    ("MASSAGE_FOOT_MOTOR_UP", "massage_foot_up", "5a 01 03 10 30 62 a5"),
    ("MASSAGE_FOOT_MOTOR_DOWN", "massage_foot_down", "5a 01 03 10 30 63 a5"),
    ("MASSAGE_HEAD_CONS_MOTOR_UP", "massage_head_up_held", "5a 01 03 10 30 66 a5"),
    ("MASSAGE_HEAD_CONS_MOTOR_DOWN", "massage_head_down_held", "5a 01 03 10 30 67 a5"),
    ("MASSAGE_FOOT_CONS_MOTOR_UP", "massage_foot_up_held", "5a 01 03 10 30 68 a5"),
    ("MASSAGE_FOOT_CONS_MOTOR_DOWN", "massage_foot_down_held", "5a 01 03 10 30 69 a5"),
    ("MASSAGE_MOTOR_STOP", "massage_off", "5a 01 03 10 30 6f a5"),
    ("MASSAGE_MOTOR_WAVE1", "massage_wave_1", "5a 01 03 10 30 52 a5"),
    ("MASSAGE_MOTOR_WAVE2", "massage_wave_2", "5a 01 03 10 30 53 a5"),
    ("MASSAGE_MOTOR_WAVE3", "massage_wave_3", "5a 01 03 10 30 54 a5"),
    ("UBL_SWITCH", "light_toggle", "5a 01 03 10 30 70 a5"),
    ("UBL_SWITCH_OFF", "light_off", "5a 01 03 10 30 74 a5"),
    ("UBL_SWITCH_ON", "light_on", "5a 01 03 10 30 73 a5"),
)
