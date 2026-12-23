"""Frozen commands of Stareep 1.0.2 (com.dreame.yuexsleep, 8): every row of the report.

R3 rows are ``id: (models, frame)``. S3 rows are ``id: (models, plaintext, frame)``.
"""

R3 = {
    # HEAD_UP (hold)
    1: ("fi21 fi22", "ffffffff050000000116c0"),
    # HEAD_DOWN (hold)
    2: ("fi21 fi22", "ffffffff050000000256c1"),
    # BACK_UP (hold)
    3: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000000039701"),
    # BACK_DOWN (hold)
    4: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000004d6c3"),
    # WAIST_UP (hold)
    5: ("fi21 fi22", "ffffffff050000000d16c5"),
    # WAIST_DOWN (hold)
    6: ("fi21 fi22", "ffffffff050000000e56c4"),
    # LEG_UP (hold)
    7: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000000065702"),
    # LEG_DOWN (hold)
    8: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000000796c2"),
    # STOP (release of any motor hold)
    9: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000000d700"),
    # One-key sleep aid
    10: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000006a572f"),
    # One-key flat
    11: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000008d6c6"),
    # Scene: Assist rising
    12: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000028d71e"),
    # Scene: Reading
    13: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000048d736"),
    # Scene: Zero gravity
    14: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000a0911a6"),
    # Scene: Snore relief
    15: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000a0f91a4"),
    # Scene: Movie
    16: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000a0511a3"),
    # Scene: Waist care (traction)
    17: ("fi12 fi21 fi22", "ffffffff050000004e5734"),
    # Scene: REMOVE_CLASS_SMELL, back to 8
    18: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: REMOVE_CLASS_SMELL, leg to 40
    19: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032800000000000000a704"),
    # Scene: REMOVE_CLASS_SMELL, waist to 0
    20: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: REMOVE_CLASS_SMELL, head to 0
    21: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: RELIEVE_PRESSURE, back to 8
    22: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: RELIEVE_PRESSURE, leg to 40
    23: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032800000000000000a704"),
    # Scene: RELIEVE_PRESSURE, waist to 0
    24: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: RELIEVE_PRESSURE, head to 0
    25: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: POST_STANDING_RELAX, back to 8
    26: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: POST_STANDING_RELAX, leg to 20
    27: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: POST_STANDING_RELAX, waist to 0
    28: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: POST_STANDING_RELAX, head to 0
    29: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: SEARCH_BEAT_SPREAD, back to 60
    30: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023c00000000000000ba04"),
    # Scene: SEARCH_BEAT_SPREAD, leg to 20
    31: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: SEARCH_BEAT_SPREAD, waist to 4
    32: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: SEARCH_BEAT_SPREAD, head to 5
    33: ("fi12 fi21 fi22", "ffffffff01001614550105000000000000008204"),
    # Scene: WATCH_SHORT_VIDEOS, back to 45
    34: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455022d00000000000000ab04"),
    # Scene: WATCH_SHORT_VIDEOS, leg to 20
    35: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: WATCH_SHORT_VIDEOS, waist to 4
    36: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: WATCH_SHORT_VIDEOS, head to 3
    37: ("fi12 fi21 fi22", "ffffffff01001614550103000000000000008004"),
    # Scene: LEG_LIFT_RELAX, back to 8
    38: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: LEG_LIFT_RELAX, leg to 40
    39: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032800000000000000a704"),
    # Scene: LEG_LIFT_RELAX, waist to 0
    40: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: LEG_LIFT_RELAX, head to 0
    41: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: POSTPARTUM_RECOVERY, back to 10
    42: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455020a000000000000008804"),
    # Scene: POSTPARTUM_RECOVERY, leg to 45
    43: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032d00000000000000ac04"),
    # Scene: POSTPARTUM_RECOVERY, waist to 0
    44: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: POSTPARTUM_RECOVERY, head to 0
    45: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: BREASTFEEDING, back to 60
    46: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023c00000000000000ba04"),
    # Scene: BREASTFEEDING, leg to 20
    47: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: BREASTFEEDING, waist to 0
    48: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: BREASTFEEDING, head to 0
    49: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: PREVENT_SPITTING_UP, back to 8
    50: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: PREVENT_SPITTING_UP, leg to 5
    51: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550305000000000000008404"),
    # Scene: PREVENT_SPITTING_UP, waist to 0
    52: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: PREVENT_SPITTING_UP, head to 0
    53: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: LITTLE_SWALLOW_FLY, back to 40
    54: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455022800000000000000a604"),
    # Scene: LITTLE_SWALLOW_FLY, leg to 40
    55: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032800000000000000a704"),
    # Scene: LITTLE_SWALLOW_FLY, waist to 0
    56: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: LITTLE_SWALLOW_FLY, head to 0
    57: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: APPLY_FACE_MASK, back to 8
    58: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: APPLY_FACE_MASK, leg to 40
    59: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455032800000000000000a704"),
    # Scene: APPLY_FACE_MASK, waist to 0
    60: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: APPLY_FACE_MASK, head to 0
    61: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: SLEEP_BEAUTY_SLEEP, back to 8
    62: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550208000000000000008604"),
    # Scene: SLEEP_BEAUTY_SLEEP, leg to 0
    63: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550300000000000000007f04"),
    # Scene: SLEEP_BEAUTY_SLEEP, waist to 0
    64: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: SLEEP_BEAUTY_SLEEP, head to 0
    65: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: CLEAR_SHOPPING_CART, back to 45
    66: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455022d00000000000000ab04"),
    # Scene: CLEAR_SHOPPING_CART, leg to 15
    67: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455030f000000000000008e04"),
    # Scene: CLEAR_SHOPPING_CART, waist to 4
    68: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: CLEAR_SHOPPING_CART, head to 5
    69: ("fi12 fi21 fi22", "ffffffff01001614550105000000000000008204"),
    # Scene: EDEMA_RELIEF, back to 0
    70: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550200000000000000007e04"),
    # Scene: EDEMA_RELIEF, leg to 20
    71: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: EDEMA_RELIEF, waist to 0
    72: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: EDEMA_RELIEF, head to 0
    73: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: ZERO_PRESSURE_SLEEP, back to 10
    74: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455020a000000000000008804"),
    # Scene: ZERO_PRESSURE_SLEEP, leg to 25
    75: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550319000000000000009804"),
    # Scene: ZERO_PRESSURE_SLEEP, waist to 0
    76: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: ZERO_PRESSURE_SLEEP, head to 0
    77: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: FOCUS_STUDY, back to 50
    78: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023200000000000000b004"),
    # Scene: FOCUS_STUDY, leg to 15
    79: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455030f000000000000008e04"),
    # Scene: FOCUS_STUDY, waist to 4
    80: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: FOCUS_STUDY, head to 5
    81: ("fi12 fi21 fi22", "ffffffff01001614550105000000000000008204"),
    # Scene: POST_EXERCISE_RELAX, back to 0
    82: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550200000000000000007e04"),
    # Scene: POST_EXERCISE_RELAX, leg to 25
    83: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550319000000000000009804"),
    # Scene: POST_EXERCISE_RELAX, waist to 0
    84: ("fi12 fi21 fi22", "ffffffff01001614550400000000000000008004"),
    # Scene: POST_EXERCISE_RELAX, head to 0
    85: ("fi12 fi21 fi22", "ffffffff01001614550100000000000000007d04"),
    # Scene: I_AM_LUCKY_KING, back to 52
    86: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023400000000000000b204"),
    # Scene: I_AM_LUCKY_KING, leg to 20
    87: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: I_AM_LUCKY_KING, waist to 4
    88: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: I_AM_LUCKY_KING, head to 5
    89: ("fi12 fi21 fi22", "ffffffff01001614550105000000000000008204"),
    # Scene: ENTERTAINMENT_MOMENT, back to 60
    90: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023c00000000000000ba04"),
    # Scene: ENTERTAINMENT_MOMENT, leg to 20
    91: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Scene: ENTERTAINMENT_MOMENT, waist to 4
    92: ("fi12 fi21 fi22", "ffffffff01001614550404000000000000008404"),
    # Scene: ENTERTAINMENT_MOMENT, head to 6
    93: ("fi12 fi21 fi22", "ffffffff01001614550106000000000000008304"),
    # Scene: FLEXIBLE_HELP_STAND, pre-step leg to 0
    94: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500161455030000000000000000"),
    # Scene: FLEXIBLE_HELP_STAND, pre-step waist to 0
    95: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500161455040000000000000000"),
    # Scene: FLEXIBLE_HELP_STAND, pre-step head to 0
    96: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500161455010000000000000000"),
    # Scene: FLEXIBLE_HELP_STAND, back to 30
    97: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455021e000000000000009c04"),
    # Scene: FLEXIBLE_HELP_STAND, back to 40
    98: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455022800000000000000a604"),
    # Scene: FLEXIBLE_HELP_STAND, back to 50
    99: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455023200000000000000b004"),
    # Scene: BLIND_BOX, example back 35 leg 20 (first frame)
    100: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100161455022300000000000000a104"),
    # Scene: BLIND_BOX, example back 35 leg 20 (second frame)
    101: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001614550314000000000000009304"),
    # Massage back force 0 (stops back massage)
    102: ("fi21 fi22", "ffffffff050000004f96f4"),
    # Massage back force 1
    103: ("fi21 fi22", "ffffffff0500000050d73c"),
    # Massage back force 2
    104: ("fi21 fi22", "ffffffff050000005116fc"),
    # Massage back force 3
    105: ("fi21 fi22", "ffffffff050000005256fd"),
    # Massage leg force 0 (stops leg massage)
    106: ("fi11 fi12 fi21 fi22", "ffffffff0500000053973d"),
    # Massage leg force 1
    107: ("fi11 fi12 fi21 fi22", "ffffffff0500000054d6ff"),
    # Massage leg force 2
    108: ("fi11 fi12 fi21 fi22", "ffffffff0500000055173f"),
    # Massage leg force 3
    109: ("fi11 fi12 fi21 fi22", "ffffffff0500000056573e"),
    # Massage frequency 1
    110: ("fi11 fi12 fi21 fi22", "ffffffff050000005796fe"),
    # Massage frequency 2
    111: ("fi11 fi12 fi21 fi22", "ffffffff0500000058d6fa"),
    # Massage frequency 3
    112: ("fi11 fi12 fi21 fi22", "ffffffff0500000059173a"),
    # Massage frequency 4
    113: ("fi11 fi12 fi21 fi22", "ffffffff050000005a573b"),
    # Massage time 10 min
    114: ("fi11 fi12 fi21 fi22", "ffffffff050000001656ce"),
    # Light on for 10 min
    115: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000001916ca"),
    # Light on for 8 h
    116: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000001a56cb"),
    # Light on for 10 h
    117: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000001b970b"),
    # Light off
    118: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000004b9737"),
    # Light brightness 0
    119: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000002396d9"),
    # Light brightness 1
    120: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000001239749"),
    # Light brightness 2
    121: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000022397b9"),
    # Light brightness 3
    122: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000003239629"),
    # Light brightness 4
    123: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000004239419"),
    # Light brightness 5
    124: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000005239589"),
    # Light brightness 6
    125: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000006239579"),
    # Light brightness 7
    126: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050000072394e9"),
    # Light brightness 8
    127: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000008239119"),
    # Light brightness 9
    128: ("fi10 fi11 fi12 fi21 fi22", "ffffffff05000009239089"),
    # Light brightness 10
    129: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500000a239079"),
    # Query light state
    130: ("fi10 fi11 fi12 fi21 fi22", "ffffffff050005ff23c728"),
    # Query massage state
    131: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001c14040000000000000000003104"),
    # Remote child lock on
    132: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500050c0cc204"),
    # Remote child lock off
    133: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500050a0cc1a4"),
    # Query child lock
    134: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0500050f0cc2f4"),
    # Automatic snore relief on
    135: ("fi11 fi12 fi21 fi22", "ffffffff01002c11000000000000003a04"),
    # Automatic snore relief off
    136: ("fi11 fi12 fi21 fi22", "ffffffff01002c11000200000000003c04"),
    # Query automatic snore relief
    137: ("fi11 fi12 fi21 fi22", "ffffffff01002c11ff0000000000003905"),
    # Massage during sleep aid on
    138: ("fi11 fi12 fi21 fi22", "ffffffff01001a146f0001000000000000009b04"),
    # Massage during sleep aid off
    139: ("fi11 fi12 fi21 fi22", "ffffffff01001a146f0000000000000000009a04"),
    # Query massage during sleep aid
    140: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01001a140a0000000000000000003504"),
    # Clock sync and alarm query, example Wed 2026-12-23 07:08:09
    141: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01000111070809031a0c176704"),
    # Alarm save, example 07:30 weekdays, zero gravity, massage, buzzer
    142: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100021301071e003e010101017a04"),
    # Alarm save, example 07:30 once (no days), no action
    143: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100021301071e0000000300003b04"),
    # Alarm off, example 07:30 weekdays
    144: ("fi10 fi11 fi12 fi21 fi22", "ffffffff01000213a1071e003e010300001a05"),
    # Query control box version
    145: ("fi10 fi11 fi12 fi21 fi22", "ffffffff0100f10b00f904"),
}

S3 = {
    # Back up (hold)
    1: ("mi01 mi10 mi20 mi30", "07069201ffffff", "aa1015d1579a2219eb2d9f965fbd2943261b4ea27e"),
    # Back down (hold)
    2: ("mi01 mi10 mi20 mi30", "07069202ffffff", "aa10152044fa29303b5eab606983c2fa574b961f70"),
    # Leg up (hold)
    3: ("mi01 mi10 mi20 mi30", "070692ff01ffff", "aa101526d5cc46f6ed22ed15bc9a98035e8b9f6218"),
    # Leg down (hold)
    4: ("mi01 mi10 mi20 mi30", "070692ff02ffff", "aa1015b14c8d714607ef68817c709359e5cf47ca90"),
    # Back stop
    5: ("mi01 mi10 mi20 mi30", "07069200ffffff", "aa1015d46d82c21ca1acb0d18d50d169bfd68c470a"),
    # Leg stop
    6: ("mi01 mi10 mi20 mi30", "070692ff00ffff", "aa101573b9f683270a309c91234866afdd33c242de"),
    # One-key sleep aid (cradle)
    7: ("mi01 mi10 mi20 mi30", "05045305ff", "aa1015e353c9f73c7505aa3a0e7e46ad6fc9e44bb4"),
    # One-key flat
    8: ("mi01 mi10 mi20 mi30", "05045306ff", "aa1015515c980edb57749030429924b83c313a87ef"),
    # Zero gravity
    9: ("mi01 mi10 mi20 mi30", "05045303ff", "aa1015ac3df6a422f160e05032667f1b293d0fc7bc"),
    # Movie
    10: ("mi01 mi10 mi20 mi30", "05045301ff", "aa1015a61bca0d1b705cf6f5f63628d33269189729"),
    # Flexible assisted rising
    11: ("mi01 mi10 mi20 mi30", "0504530dff", "aa1015eba9c8e80de661fe1c3fce9f1688963256ad"),
    # Quick: REMOVE_CLASS_SMELL (back 5, leg 40)
    12: ("mi01 mi10 mi20 mi30", "0908180314ffff0808", "aa10151fc06db6319dfcfced0ece255010ef009a5f"),
    # Quick: HELP_STAND_UP (back 40, leg 0)
    13: ("mi01 mi10 mi20 mi30", "0908180f00ffff0808", "aa1015d8daae90f9dd4359f8245fac6fd0e5d1a107"),
    # Quick: READING (back 40, leg 18)
    14: ("mi01 mi10 mi20 mi30", "0908180f0affff0808", "aa1015360fb604d03126f6865926d46bc3289b548e"),
    # Quick: RELIEVE_SNORING (back 12, leg 0)
    15: ("mi01 mi10 mi20 mi30", "0908180400ffff0808", "aa101548a8dc609de5f372f69427c40aa59d50f284"),
    # Quick: RELIEVE_PRESSURE (back 5, leg 40)
    16: ("mi01 mi10 mi20 mi30", "0908180314ffff0808", "aa10151fc06db6319dfcfced0ece255010ef009a5f"),
    # Quick: POST_STANDING_RELAX (back 5, leg 20)
    17: ("mi01 mi10 mi20 mi30", "090818030bffff0808", "aa1015973d4e61fffc46c9d8d4e05a2aced8358f27"),
    # Quick: SEARCH_BEAT_SPREAD (back 60, leg 20)
    18: ("mi01 mi10 mi20 mi30", "090818140bffff0808", "aa101508f17c67b44c607611e7ea7873c1b64fcf32"),
    # Quick: WATCH_SHORT_VIDEOS (back 45, leg 20)
    19: ("mi01 mi10 mi20 mi30", "090818100bffff0808", "aa1015f0665a6eaaafa96eac3afef9a7eaa49bd3a0"),
    # Quick: LEG_LIFT_RELAX (back 5, leg 40)
    20: ("mi01 mi10 mi20 mi30", "0908180314ffff0808", "aa10151fc06db6319dfcfced0ece255010ef009a5f"),
    # Quick: POSTPARTUM_RECOVERY (back 10, leg 45)
    21: ("mi01 mi10 mi20 mi30", "0908180414ffff0808", "aa10153a4bef2a4e88f01960d39b778c838250694c"),
    # Quick: BREASTFEEDING (back 60, leg 20)
    22: ("mi01 mi10 mi20 mi30", "090818140bffff0808", "aa101508f17c67b44c607611e7ea7873c1b64fcf32"),
    # Quick: PREVENT_SPITTING_UP (back 3, leg 0)
    23: ("mi01 mi10 mi20 mi30", "0908180300ffff0808", "aa101550fdd78fc6966aa0e2bccf033cd1d82be858"),
    # Quick: LITTLE_SWALLOW_FLY (back 40, leg 40)
    24: ("mi01 mi10 mi20 mi30", "0908180f14ffff0808", "aa10157077f9917efe31c2ad5d415ad5d46e312dfa"),
    # Quick: APPLY_FACE_MASK (back 5, leg 40)
    25: ("mi01 mi10 mi20 mi30", "0908180314ffff0808", "aa10151fc06db6319dfcfced0ece255010ef009a5f"),
    # Quick: SLEEP_BEAUTY_SLEEP (back 5, leg 0)
    26: ("mi01 mi10 mi20 mi30", "0908180300ffff0808", "aa101550fdd78fc6966aa0e2bccf033cd1d82be858"),
    # Quick: CLEAR_SHOPPING_CART (back 45, leg 15)
    27: ("mi01 mi10 mi20 mi30", "0908181009ffff0808", "aa1015246f61d3cabe0c5c959e391b1c7ad5d9178c"),
    # Quick: EDEMA_RELIEF (back 0, leg 20)
    28: ("mi01 mi10 mi20 mi30", "090818000bffff0808", "aa1015c96fb3121966c5366208703a6d640b01245e"),
    # Quick: ZERO_PRESSURE_SLEEP (back 10, leg 25)
    29: ("mi01 mi10 mi20 mi30", "090818040effff0808", "aa1015fdbc21e05b2958aa243be036499e7d9f81d8"),
    # Quick: FOCUS_STUDY (back 50, leg 15)
    30: ("mi01 mi10 mi20 mi30", "0908181209ffff0808", "aa101562a9a31bd5003e0fa973a8fa40b66c343faa"),
    # Quick: POST_EXERCISE_RELAX (back 0, leg 25)
    31: ("mi01 mi10 mi20 mi30", "090818000effff0808", "aa101516b6113795264e2c6fcf00d4121441ac0d09"),
    # Quick: I_AM_LUCKY_KING (back 52, leg 20)
    32: ("mi01 mi10 mi20 mi30", "090818130bffff0808", "aa1015319a29d88299df34a30d9868722ec566f962"),
    # Quick: ENTERTAINMENT_MOMENT (back 60, leg 20)
    33: ("mi01 mi10 mi20 mi30", "090818140bffff0808", "aa101508f17c67b44c607611e7ea7873c1b64fcf32"),
    # Quick: BLIND_BOX, example back 35 leg 20
    34: ("mi01 mi10 mi20 mi30", "0908180d0bffff0808", "aa1015334e18fe57951ca633e9a11ef7439eac39ca"),
    # Quick: POST_STANDING_RELAX, firmware 00.00.68 and later
    35: ("mi01 mi10 mi20 mi30", "0b0568ff11ff0569ff11ff", "aa10156861493c78577f80ec94d005b2a57402ec10"),
    # Quick: EDEMA_RELIEF, firmware 00.00.68 and later
    36: ("mi01 mi10 mi20 mi30", "0b0568ff12ff0569ff12ff", "aa1015802dc0974466c6cafd3297d829fa15961d58"),
    # AI auto adjust on, left
    37: ("mi01 mi10 mi20 mi30", "06056801ffff", "aa101569017d192a4b85cb69170211341650f9e474"),
    # AI auto adjust off, left
    38: ("mi01 mi10 mi20 mi30", "06056800ffff", "aa1015fc85fa819677dbd1c54f7bb4b3f51d62ecfd"),
    # Massage sleep aid on, left
    39: ("mi01 mi10 mi20 mi30", "060568ff01ff", "aa101593d4b97bdfef374eb1c80cb631800b18dd02"),
    # Floating sleep aid on, left
    40: ("mi10 mi20 mi30", "060568ff02ff", "aa10153e32b6516f30f2fdc80e4add96d9d22f223e"),
    # Massage or floating sleep aid off, left
    41: ("mi01 mi10 mi20 mi30", "060568ff00ff", "aa1015e9f8cb97677e212b166b977d2bdbacce8f4e"),
    # AI firmness on, left
    42: ("mi30", "0605681fffff", "aa101532820ccbf87a67c3e0f2f0d6f84c20b03017"),
    # AI firmness off, left
    43: ("mi30", "0605680fffff", "aa1015084c5a3a7f5e1854fd8e2cfd9c74dfc49c9c"),
    # Smart snore relief on, left
    44: ("mi20 mi30", "060568ffff01", "aa101525586965c2e90b532b478014e2aae712fdce"),
    # Smart snore relief off, left
    45: ("mi20 mi30", "060568ffff00", "aa10157bbaacc808ca095086e672b9b202ed0feeb9"),
    # AI auto adjust on, right
    46: ("mi01 mi10 mi20 mi30", "06056901ffff", "aa10151f508e7f8e723a058365f63fc266483bb8cb"),
    # AI auto adjust off, right
    47: ("mi01 mi10 mi20 mi30", "06056900ffff", "aa101535aa08eedc3b1503c5ab42efd24f239a0bf1"),
    # Massage sleep aid on, right
    48: ("mi01 mi10 mi20 mi30", "060569ff01ff", "aa1015c25daa9e644ab35758488cca87e0b5580b1f"),
    # Floating sleep aid on, right
    49: ("mi10 mi20 mi30", "060569ff02ff", "aa10153c89d310000ab3848fa1b73ae4bc6abcd5ea"),
    # Massage or floating sleep aid off, right
    50: ("mi01 mi10 mi20 mi30", "060569ff00ff", "aa10159a1e985f1df8f16ea7345babdb3ae95b8976"),
    # AI firmness on, right
    51: ("mi30", "0605691fffff", "aa1015e05f9c10afe5278206a976b96271e3bb8388"),
    # AI firmness off, right
    52: ("mi30", "0605690fffff", "aa10153088e74ba668bfffb8436514770c8d998a7d"),
    # Smart snore relief on, right
    53: ("mi20 mi30", "060569ffff01", "aa1015723d91cafe9eef8ebee8a1e7078b734eb64c"),
    # Smart snore relief off, right
    54: ("mi20 mi30", "060569ffff00", "aa10155837303315c3ecd42f981310fcc36b2a9cf0"),
    # Airbag firmness HAND, left, example 50 %
    55: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000001005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8cd1084d55d8b30fff0ecd074d4f8c3ff5ee6f7ef998da955e26ab7eae07e277cce3f",
    ),
    # Airbag firmness HAND, right, example 50 %
    56: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000008005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef89a773bcfd012c6906956966c9c764a7e5ee6f7ef998da955e26ab7eae07e277c1962",
    ),
    # Airbag firmness WAIST_HAND, left, example 50 %
    57: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000002005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef86502c9327ce7e25bd0bead65c81c7a895ee6f7ef998da955e26ab7eae07e277c2a5d",
    ),
    # Airbag firmness WAIST_HAND, right, example 50 %
    58: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000010005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef884d048f4fda983084e0f1eacf018793f5ee6f7ef998da955e26ab7eae07e277cd532",
    ),
    # Airbag firmness BUTTOCKS, left, example 50 %
    59: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000004005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef829a4c71c264a0f8bd9ecef05c401a6255ee6f7ef998da955e26ab7eae07e277cda8a",
    ),
    # Airbag firmness BUTTOCKS, right, example 50 %
    60: (
        "mi01",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000020005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8bbc2836315ce8c71330e01a6970e212a5ee6f7ef998da955e26ab7eae07e277caba8",
    ),
    # Airbag firmness LEFT_HAND, left, example 50 %
    61: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000001005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8cd1084d55d8b30fff0ecd074d4f8c3ff5ee6f7ef998da955e26ab7eae07e277cce3f",
    ),
    # Airbag firmness LEFT_HAND, right, example 50 %
    62: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000040005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef812b8eb2e8814241af18801914c2489255ee6f7ef998da955e26ab7eae07e277c1c36",
    ),
    # Airbag firmness RIGHT_HAND, left, example 50 %
    63: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000008005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef89a773bcfd012c6906956966c9c764a7e5ee6f7ef998da955e26ab7eae07e277c1962",
    ),
    # Airbag firmness RIGHT_HAND, right, example 50 %
    64: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000200005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef808c61d9d456cf9131d146abd1848cefe5ee6f7ef998da955e26ab7eae07e277c7db2",
    ),
    # Airbag firmness WAIST_HAND, left, example 50 %
    65: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000004005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef829a4c71c264a0f8bd9ecef05c401a6255ee6f7ef998da955e26ab7eae07e277cda8a",
    ),
    # Airbag firmness WAIST_HAND, right, example 50 %
    66: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000100005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8ed3afeacf27dd421427ffd4ab1d77fa05ee6f7ef998da955e26ab7eae07e277cff8b",
    ),
    # Airbag firmness LEFT_BUTTOCKS, left, example 50 %
    67: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000010005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef884d048f4fda983084e0f1eacf018793f5ee6f7ef998da955e26ab7eae07e277cd532",
    ),
    # Airbag firmness LEFT_BUTTOCKS, right, example 50 %
    68: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000400005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8b6c041c031fda0dd3c4aa1cf82d967e85ee6f7ef998da955e26ab7eae07e277c9f64",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, left, example 50 %
    69: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000002005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef86502c9327ce7e25bd0bead65c81c7a895ee6f7ef998da955e26ab7eae07e277c2a5d",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, right, example 50 %
    70: (
        "mi10",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000080005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8102fd2492497fbb8cf51c08535f275e05ee6f7ef998da955e26ab7eae07e277cfbfe",
    ),
    # Airbag firmness LEFT_HAND, left, example 50 %
    71: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000001005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8cd1084d55d8b30fff0ecd074d4f8c3ff5ee6f7ef998da955e26ab7eae07e277cce3f",
    ),
    # Airbag firmness LEFT_HAND, right, example 50 %
    72: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000040005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef812b8eb2e8814241af18801914c2489255ee6f7ef998da955e26ab7eae07e277c1c36",
    ),
    # Airbag firmness RIGHT_HAND, left, example 50 %
    73: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000020005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8bbc2836315ce8c71330e01a6970e212a5ee6f7ef998da955e26ab7eae07e277caba8",
    ),
    # Airbag firmness RIGHT_HAND, right, example 50 %
    74: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000800005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef82304b513345cd7bd7ed0520f2e8296705ee6f7ef998da955e26ab7eae07e277c99a3",
    ),
    # Airbag firmness BACK_HAND, left, example 50 %
    75: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000004005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef829a4c71c264a0f8bd9ecef05c401a6255ee6f7ef998da955e26ab7eae07e277cda8a",
    ),
    # Airbag firmness BACK_HAND, right, example 50 %
    76: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000100005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8ed3afeacf27dd421427ffd4ab1d77fa05ee6f7ef998da955e26ab7eae07e277cff8b",
    ),
    # Airbag firmness WAIST_HAND, left, example 50 %
    77: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000008005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef89a773bcfd012c6906956966c9c764a7e5ee6f7ef998da955e26ab7eae07e277c1962",
    ),
    # Airbag firmness WAIST_HAND, right, example 50 %
    78: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000200005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef808c61d9d456cf9131d146abd1848cefe5ee6f7ef998da955e26ab7eae07e277c7db2",
    ),
    # Airbag firmness LEFT_BUTTOCKS, left, example 50 %
    79: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000010005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef884d048f4fda983084e0f1eacf018793f5ee6f7ef998da955e26ab7eae07e277cd532",
    ),
    # Airbag firmness LEFT_BUTTOCKS, right, example 50 %
    80: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000400005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8b6c041c031fda0dd3c4aa1cf82d967e85ee6f7ef998da955e26ab7eae07e277c9f64",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, left, example 50 %
    81: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000002005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef86502c9327ce7e25bd0bead65c81c7a895ee6f7ef998da955e26ab7eae07e277c2a5d",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, right, example 50 %
    82: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000080005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8102fd2492497fbb8cf51c08535f275e05ee6f7ef998da955e26ab7eae07e277cfbfe",
    ),
    # Airbag firmness BIG_LEG_HAND, left, example 50 %
    83: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000008005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef89a773bcfd012c6906956966c9c764a7e5ee6f7ef998da955e26ab7eae07e277c1962",
    ),
    # Airbag firmness BIG_LEG_HAND, right, example 50 %
    84: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000200005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef808c61d9d456cf9131d146abd1848cefe5ee6f7ef998da955e26ab7eae07e277c7db2",
    ),
    # Airbag firmness SMALL_LEG_HAND, left, example 50 %
    85: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000004005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef829a4c71c264a0f8bd9ecef05c401a6255ee6f7ef998da955e26ab7eae07e277cda8a",
    ),
    # Airbag firmness SMALL_LEG_HAND, right, example 50 %
    86: (
        "mi20",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000100005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8ed3afeacf27dd421427ffd4ab1d77fa05ee6f7ef998da955e26ab7eae07e277cff8b",
    ),
    # Airbag firmness LEFT_HAND, left, example 50 %
    87: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000001005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8cd1084d55d8b30fff0ecd074d4f8c3ff5ee6f7ef998da955e26ab7eae07e277cce3f",
    ),
    # Airbag firmness LEFT_HAND, right, example 50 %
    88: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000400005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8b6c041c031fda0dd3c4aa1cf82d967e85ee6f7ef998da955e26ab7eae07e277c9f64",
    ),
    # Airbag firmness RIGHT_HAND, left, example 50 %
    89: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000020005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8bbc2836315ce8c71330e01a6970e212a5ee6f7ef998da955e26ab7eae07e277caba8",
    ),
    # Airbag firmness RIGHT_HAND, right, example 50 %
    90: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00008000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef838768ba4a4e3d3e98c6de3ed9ef8bc5a5ee6f7ef998da955e26ab7eae07e277ce9cf",
    ),
    # Airbag firmness BACK_HAND, left, example 50 %
    91: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000004005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef829a4c71c264a0f8bd9ecef05c401a6255ee6f7ef998da955e26ab7eae07e277cda8a",
    ),
    # Airbag firmness BACK_HAND, right, example 50 %
    92: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00001000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8e7924421b93b46595bd39d61418a835a5ee6f7ef998da955e26ab7eae07e277cffca",
    ),
    # Airbag firmness WAIST_HAND, left, example 50 %
    93: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000080005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8102fd2492497fbb8cf51c08535f275e05ee6f7ef998da955e26ab7eae07e277cfbfe",
    ),
    # Airbag firmness WAIST_HAND, right, example 50 %
    94: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00020000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8d9777dd88ba0042b746fc8f488d3b6525ee6f7ef998da955e26ab7eae07e277c3493",
    ),
    # Airbag firmness LEFT_BUTTOCKS, left, example 50 %
    95: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000040005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef812b8eb2e8814241af18801914c2489255ee6f7ef998da955e26ab7eae07e277c1c36",
    ),
    # Airbag firmness LEFT_BUTTOCKS, right, example 50 %
    96: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00010000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef80f080ed7a7778eee91f018dca2f26bb15ee6f7ef998da955e26ab7eae07e277c9110",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, left, example 50 %
    97: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000002005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef86502c9327ce7e25bd0bead65c81c7a895ee6f7ef998da955e26ab7eae07e277c2a5d",
    ),
    # Airbag firmness RIGHT_BUTTOCKS, right, example 50 %
    98: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000800005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef82304b513345cd7bd7ed0520f2e8296705ee6f7ef998da955e26ab7eae07e277c99a3",
    ),
    # Airbag firmness BIG_LEG_HAND, left, example 50 %
    99: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000008005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef89a773bcfd012c6906956966c9c764a7e5ee6f7ef998da955e26ab7eae07e277c1962",
    ),
    # Airbag firmness BIG_LEG_HAND, right, example 50 %
    100: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00002000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8e02cd4d53648983b817568afec8192275ee6f7ef998da955e26ab7eae07e277ca691",
    ),
    # Airbag firmness SMALL_LEG_HAND, left, example 50 %
    101: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000100005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8ed3afeacf27dd421427ffd4ab1d77fa05ee6f7ef998da955e26ab7eae07e277cff8b",
    ),
    # Airbag firmness SMALL_LEG_HAND, right, example 50 %
    102: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00040000005a",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8b1ad6079620417769fff8357db9fac405ee6f7ef998da955e26ab7eae07e277c6861",
    ),
    # Airbag firmness LEFT_HAND + WAIST_HAND, left, example 73 %
    103: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff000000810083",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef8e589dd4d4a592b3337f9aab74d185a14fabd941b13d7c143e011850fc7bea6cc9a8e",
    ),
    # Overall firmness, left, example 60 %
    104: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00000010006c",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef884d048f4fda983084e0f1eacf018793f8db2a50923dd8fa693b445cae68e7f35844e",
    ),
    # Overall firmness, right, example 60 %
    105: (
        "mi30",
        "31308bffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff00004000006c",
        "aa104510f75e6e5636a07b618f2f7065b43e07caed00070fa5fd21ab9b9cace3e37ef86758d9eb888d23fa149d95c182cd040a8db2a50923dd8fa693b445cae68e7f35fe08",
    ),
    # Heating on, left, example 35 C 30 min
    106: ("mi20 mi30", "0e0d6620ffffffffffffff23001e", "aa101548eb18b559d28fa2ee91df8d3525a3db8f29"),
    # Heating off, left, example 35 C
    107: ("mi20 mi30", "0e0d6620ffffffffffffff230000", "aa10152509c68b86fa898e6887463366ba7859c20b"),
    # Heating timer save, left, example 22:00-06:30 weekdays 35 C
    108: ("mi20 mi30", "0e0d6620011600061e1f23ffffff", "aa10157624e98386633b0cae004f9d97415448626b"),
    # Heating timer off, left
    109: ("mi20 mi30", "0e0d662000000000001f1effffff", "aa10154e915da29327fe7f792c325e5408a5c323a6"),
    # Heating on, right, example 35 C 30 min
    110: ("mi20 mi30", "0e0d6602ffffffffffffff23001e", "aa101560a1fee7e6f2a04fde9edaa744426ccdbd8a"),
    # Heating off, right, example 35 C
    111: ("mi20 mi30", "0e0d6602ffffffffffffff230000", "aa101580aeb5066f5031f4a507d8d8ef261c1d942b"),
    # Heating timer save, right, example 22:00-06:30 weekdays 35 C
    112: ("mi20 mi30", "0e0d6602011600061e1f23ffffff", "aa10152e678841e9b4f3cd3e1f1a5cf48e6dfb68c5"),
    # Heating timer off, right
    113: ("mi20 mi30", "0e0d660200000000001f1effffff", "aa10152a7a05d3f1317f9f80dceabaea5ea56c3366"),
    # Alarm 1 save, left, example 07:30 weekdays, other slots not cached
    114: (
        "mi01 mi10 mi20 mi30",
        "0f0e6a01071e1fffffffffffffffff",
        "aa101587a11120ef245b76416ea668cd4b71dae7b6",
    ),
    # Alarm 2 off, left, example 08:00 weekend, other slots off
    115: (
        "mi01 mi10 mi20 mi30",
        "0f0e6a00071e1f0008006000000000",
        "aa101501506d1c8f14af2ddbd7e4001726e4f366ad",
    ),
    # Alarm 1 save, right, example 07:30 weekdays, other slots not cached
    116: (
        "mi01 mi10 mi20 mi30",
        "0f0e6b01071e1fffffffffffffffff",
        "aa10153921b1d9916fd2211f3fc753ebc3b8550b70",
    ),
    # Alarm 2 off, right, example 08:00 weekend, other slots off
    117: (
        "mi01 mi10 mi20 mi30",
        "0f0e6b00071e1f0008006000000000",
        "aa101584f55afc63feb64da3be670c6b31b8559466",
    ),
    # Alarm action airbag only, left
    118: ("mi01 mi10 mi20 mi30", "05049101ff", "aa101539427f7077637e4af1fa7f4ba576496db128"),
    # Alarm action airbag and base, left
    119: ("mi01 mi10 mi20 mi30", "05049103ff", "aa10158b5193625811ce8ee2abb098ffcd5eb96bad"),
    # Alarm action airbag only, right
    120: ("mi01 mi10 mi20 mi30", "050491ff01", "aa101584f38fbdd444545d4f9c334f40778cefa9c5"),
    # Alarm action airbag and base, right
    121: ("mi01 mi10 mi20 mi30", "050491ff03", "aa1015cc8b64e18a433e18a1f9b65d211bb0a6d18b"),
    # Alarm base lift angle 20
    122: ("mi01 mi10 mi20 mi30", "09089e010700000000", "aa1015ba561d641c28269ebebd37fede697997a397"),
    # Alarm base lift angle 40
    123: ("mi01 mi10 mi20 mi30", "09089e010e00000000", "aa1015a5897d779f78bd6d17389d7f27c4ac3d0a8f"),
    # Alarm base lift angle 30
    124: ("mi01 mi10 mi20 mi30", "09089e010a00000000", "aa1015c7861f6d5a5b17508c3782b6034ed7f7c81d"),
    # Alarm base lift not linked
    125: ("mi01 mi10 mi20 mi30", "09089eff0000000000", "aa10158e4a903d3573071bebd40648792f18069581"),
    # Snore relief action airbag only
    126: ("mi20 mi30", "0504900101", "aa1015379700cbc4d01d5fe49142fc332b1b218f46"),
    # Snore relief action base only
    127: ("mi20 mi30", "0504900202", "aa1015afebbafbd233661beba71840547bde1b04be"),
    # Snore relief action airbag and base
    128: ("mi20 mi30", "0504900303", "aa10158a2ca1aca8ce2ef81e82800298847c36df1a"),
    # Query left alarms
    129: ("mi01 mi10 mi20 mi30", "0403946a", "aa1015735b137f5a987e72c3845a4d0846994e71d9"),
    # Query right alarms
    130: ("mi01 mi10 mi20 mi30", "0403946b", "aa10156568dc6d21a0bb85c7207598a78413aff5d7"),
    # Query alarm action
    131: ("mi01 mi10 mi20 mi30", "04039491", "aa10158665fe0df48deef683cfa1dbb306ffd18b7a"),
    # Query alarm base angle
    132: ("mi01 mi10 mi20 mi30", "0504949e01", "aa1015a9f24dad37fa5b88faf80cfd0db191599240"),
    # Query sleep schedule
    133: ("mi01 mi10 mi20 mi30", "04039458", "aa10154f2165cec2f5311a14ee6425c4e181162dda"),
    # Query snore relief action
    134: ("mi20 mi30", "04039490", "aa101547579c2fb9d894dbebaf5ef40d78f9b60c6f"),
    # Sleep schedule save, left, example 22:00 to 07:15
    135: ("mi01 mi10 mi20 mi30", "0b0a58070f1600ffffffff", "aa1015e5c012298d4684949c8e6ffbeca40723fcba"),
    # Sleep schedule save, right, example 22:00 to 07:15
    136: ("mi01 mi10 mi20 mi30", "0b0a58ffffffff070f1600", "aa10157abbab240d02497d6557b07660b6e90e8f53"),
    # Remote child lock on
    137: ("mi10 mi20 mi30", "04038d01", "aa1015a2472d5edfebd4fbda83cae4094e83924929"),
    # Remote key response (beep) on
    138: ("mi01 mi10 mi20 mi30", "04039301", "aa1015b5b023db43b36a2c7abc3defc8a81fdb697c"),
    # Remote child lock off
    139: ("mi10 mi20 mi30", "04038d00", "aa101528e8119e5e87910ac03f68c6c59efbde5972"),
    # Remote key response (beep) off
    140: ("mi01 mi10 mi20 mi30", "04039300", "aa10158b5c90a83cbe472b28a07d0bb9f79fe0e969"),
    # Motor travel limit head, start
    141: ("mi10 mi20 mi30", "0504740102", "aa101568ce4064e4fad6ef56673603d4c05026c393"),
    # Motor travel limit head, end
    142: ("mi10 mi20 mi30", "0504740202", "aa101597ded43742aa6e36340ed1548043301aac6d"),
    # Motor travel limit head, reset
    143: ("mi10 mi20 mi30", "050474aa02", "aa10153a203cebab485100b541290fb7b104e35b9a"),
    # Motor travel limit foot, start
    144: ("mi10 mi20 mi30", "0504740104", "aa1015b150c0f15acc42a2a031f838f3bce72c1ea4"),
    # Motor travel limit foot, end
    145: ("mi10 mi20 mi30", "0504740204", "aa101566740c9ab241deb807a3cfd8cdfcbe2a3d33"),
    # Motor travel limit foot, reset
    146: ("mi10 mi20 mi30", "050474aa04", "aa1015821f3dbe631f64b355c4919323c5ec6421f3"),
    # Motor travel calibration
    147: ("mi10 mi20 mi30", "040367aa", "aa10151d00b9439b516393d5d623d0d1d7d7454e5e"),
    # Breathing light on, example interval 3, 480 min
    148: ("mi30", "0908a5010301e001e0", "aa101568dddcf5985d57b9b37d7c50de6753c8ca12"),
    # Breathing light off, example interval 3, 480 min
    149: ("mi30", "0908a5000301e001e0", "aa101565e36134bc8b1d67e99e9100cc4772c5661b"),
    # Bed music play
    150: ("mi30", "0c0bd1ff01ffffffffffff00", "aa1015956478f9f3b70e28b1a7bc86919e1499708e"),
    # Bed music pause
    151: ("mi30", "0c0bd1ff00ffffffffffff00", "aa10156cfd25fc5031403f3107f6db931679e5a41e"),
    # Bed music next track
    152: ("mi30", "0c0bd1ffff01ffffffffff00", "aa1015e96d63c312d0a93375492009042368719fe0"),
    # Bed music previous track
    153: ("mi30", "0c0bd1ffff00ffffffffff00", "aa1015ecc1d861ec8b8dfba5c878f403e16eaa2af4"),
    # Bed music volume, example 40
    154: ("mi30", "0c0bd1ffffffff28ffffff00", "aa10151b99e0440cfe0e2cb5f1988381424e7581a2"),
    # Bed music timer 30 min
    155: ("mi30", "0c0bd1ffffffffff1effff00", "aa1015bc2f509a83dbfb231b0293e793460cd7205c"),
    # Bed music timer off
    156: ("mi30", "0c0bd1ffffffffff00ffff00", "aa1015c6a283bb523cd8f7652271dc61b467afa456"),
    # Bed music order default
    157: ("mi30", "0c0bd1ffffffffffff00ff00", "aa1015bb428fe3dbed34e3a8694bfeb9c951d64825"),
    # Bed music order single loop
    158: ("mi30", "0c0bd1ffffffffffff01ff00", "aa1015982030f13fc0517cd1414b6b2cce12b5e7c8"),
    # Bed music order random
    159: ("mi30", "0c0bd1ffffffffffff02ff00", "aa10152a6de3b78d609983a8349f60f3335ac64a79"),
    # Bed music source built-in sleep music
    160: ("mi30", "0c0bd1ffffffffffffff0000", "aa1015936ae5e10a752b371a4c794129244448b819"),
    # Bed music source Bluetooth speaker
    161: ("mi30", "0c0bd1ffffffffffffff0100", "aa10150b1a511a12c7892b2f650e14e880d364611b"),
    # State poll
    162: ("mi01 mi10 mi20 mi30", "07033400033500", "aa101580e9f2124d61e6ab1e97f472fc3e54acd8c3"),
    # Breathing light interval 1 s, example light on, 480 min
    163: ("mi30", "0908a5010101e001e0", "aa1015d75efcfe08436ad1ad5a6ed84d2d872499c6"),
    # Breathing light interval 2 s, example light on, 480 min
    164: ("mi30", "0908a5010201e001e0", "aa10154a12766fc1e9e8a5d080f10bfb00fa204be8"),
    # Breathing light interval 3 s, example light on, 480 min
    165: ("mi30", "0908a5010301e001e0", "aa101568dddcf5985d57b9b37d7c50de6753c8ca12"),
    # Breathing light interval 4 s, example light on, 480 min
    166: ("mi30", "0908a5010401e001e0", "aa101539f2280faeef1afbeefe9520b8c6cb5c5f88"),
    # Breathing light interval 5 s, example light on, 480 min
    167: ("mi30", "0908a5010501e001e0", "aa1015710a95cf3fa5fa765e430740ec7cc7c495a1"),
    # Breathing light interval 5 s, example light off, 480 min
    168: ("mi30", "0908a5000501e001e0", "aa1015fab1d804ebe8d5757409f20bb670d60c6021"),
    # Breathing light duration 10 min, example light on, interval 3
    169: ("mi30", "0908a50103000a01e0", "aa1015872831cf77c0edb14c6cc5e5ca785afffd4b"),
    # Breathing light duration 480 min, example light on, interval 3
    170: ("mi30", "0908a5010301e001e0", "aa101568dddcf5985d57b9b37d7c50de6753c8ca12"),
    # Breathing light duration 600 min, example light on, interval 3
    171: ("mi30", "0908a50103025801e0", "aa10154678a3271df5b4259b51f231f72a2e53ea1c"),
    # Breathing light duration 10 min, example light off, interval 3
    172: ("mi30", "0908a50003000a01e0", "aa1015df4bda1b70d7edcc4891f844abd05a4bb328"),
    # Bed music timer 15 min
    173: ("mi30", "0c0bd1ffffffffff0fffff00", "aa1015762e09dc176ebca181309e864ab5e7c6448a"),
    # Bed music timer 45 min
    174: ("mi30", "0c0bd1ffffffffff2dffff00", "aa1015c319479d9c6159596f22448a5e3b9277aa86"),
    # Bed music timer 60 min
    175: ("mi30", "0c0bd1ffffffffff3cffff00", "aa101523b70236f7d8dad299c966d17217565e06a1"),
    # Bed music timer 120 min
    176: ("mi30", "0c0bd1ffffffffff78ffff00", "aa1015f247c186cebc4707d6dc362811ca07f037c3"),
    # Bed music timer 240 min
    177: ("mi30", "0c0bd1fffffffffff0ffff00", "aa1015a39936e5077aef497a30f981d2eac9bce361"),
}
