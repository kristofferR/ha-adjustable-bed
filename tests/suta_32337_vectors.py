"""Expected SUTA Smart Home text clicks by panel, with exact GATT payloads."""

# Panel aliases are expanded only for resolving test configurations.
TEXT_CLICKS = (
    ("both_close_all", b"AT+MODE=BOTH CLOSEALL\r\n", (200, 400, 600), "B302C"),
    ("both_open_all", b"AT+MODE=BOTH OPENALL\r\n", (200, 400, 600), "B302C"),
    (
        "both_snore",
        b"AT+MODE=BOTH SNORE\r\n",
        (0,),
        "A810 B206E B207 B212D B702 B801 B803 B805 B901 B905 F500 H820 J200 J300 M205 M500 M500D M510 M510C M510D M530 M666 Motor N520 U600",
    ),
    (
        "both_tv",
        b"AT+MODE=BOTH TV\r\n",
        (0,),
        "A810 B206E B207 B212D B301C B604 B702 B801 B803 B805 B901 B903 B905 F260A F500 H820 J300 M205 M500 M500D M510 M510C M510D M530 M666 Motor N520 U600 Y255",
    ),
    ("mode_bed", b"AT+MODE=BOTH BED\r\n", (0,), "Motor"),
    ("mode_bed", b"AT+MODE=BOTH BED\r\n", (200, 400, 600), "N520"),
    (
        "mode_both_m1",
        b"AT+MODE=BOTH M1\r\n",
        (0,),
        "A810 B206E B207 B212D B603 B604 B702 B801 B803 B805 B901 B903 F260A F500 H820 J200 J300 M205 M500 M500D M510 M510C M510D M530 M666 Motor P200 U600 Y255",
    ),
    (
        "mode_both_m2",
        b"AT+MODE=BOTH M2\r\n",
        (0,),
        "B207 B212D B603 B702 B803 B903 F500 H820 M205 M510 Motor",
    ),
    ("mode_both_m3", b"AT+MODE=BOTH M3\r\n", (0,), "B702 B803"),
    ("mode_both_m4", b"AT+MODE=BOTH M4\r\n", (0,), "B702"),
    ("mode_chair", b"AT+MODE=BOTH CHAIR\r\n", (0,), "Motor"),
    ("mode_chair", b"AT+MODE=BOTH CHAIR\r\n", (200, 400, 600), "N520"),
    ("mode_close_bk", b"AT+MODE=BOTH CLOSEBK\r\n", (200, 400, 600), "B302C"),
    ("mode_close_ft", b"AT+MODE=BOTH CLOSEFT\r\n", (200, 400, 600), "B302C"),
    ("mode_close_hd", b"AT+MODE=BOTH CLOSEHD\r\n", (200, 400, 600), "B302C"),
    (
        "mode_flat",
        b"AT+MODE=BOTH FLAT\r\n",
        (0,),
        "A810 B206E B207 B212D B301C B603 B604 B702 B801 B803 B805 B810i B901 B903 B905 F260A F500 J300 M205 M500 M500D M510 M510C M510D M530 M666 Motor P200 U600 Y255 YogoController",
    ),
    ("mode_flat", b"AT+MODE=BOTH FLAT\r\n", (200, 400, 600), "H820 J200"),
    ("mode_m8", b"AT+MODE=BOTH M8\r\n", (0,), "A810 B801 B905 M510C M666"),
    ("mode_m8", b"AT+MODE=BOTH M8\r\n", (200, 400, 600), "H820 M510D"),
    ("mode_open_bk", b"AT+MODE=BOTH OPENBK\r\n", (200, 400, 600), "B302C"),
    ("mode_open_ft", b"AT+MODE=BOTH OPENFT\r\n", (200, 400, 600), "B302C"),
    ("mode_open_hd", b"AT+MODE=BOTH OPENHD\r\n", (200, 400, 600), "B302C"),
    ("mode_pilates", b"AT+MODE=BOTH PILATES\r\n", (0,), "B207"),
    ("mode_read", b"AT+MODE=BOTH READ\r\n", (0,), "B207 M510 M510C"),
    ("mode_sofa", b"AT+MODE=BOTH SOFA\r\n", (0,), "RollSofaController SofaBedController"),
    ("mode_sofa_bed", b"AT+MODE=BOTH SBED\r\n", (0,), "RollSofaController SofaBedController"),
    (
        "mode_swing",
        b"AT+MODE=BOTH SWING\r\n",
        (0,),
        "A810 B206E B212D B801 B905 H820 J300 M205 M500D M530 M666 U600",
    ),
    ("mode_swing", b"AT+MODE=BOTH SWING\r\n", (200, 400, 600), "M510C M510D"),
    (
        "mode_zerog",
        b"AT+MODE=BOTH ZEROG\r\n",
        (0,),
        "A810 B206E B207 B212D B603 B604 B702 B801 B803 B805 B810i B901 B903 B905 F260A F500 H820 J200 J300 M205 M500 M500D M510 M510C M510D M530 M666 N520 P200 U600 Y255",
    ),
    ("panel_stop", b"AT+CTRL=BOTH STOP\r\n", (0,), "H820"),
    ("set_lock_off", b"AT+SETLOCK=OFF\r\n", (200, 400), "B207 B702"),
    ("set_lock_on", b"AT+SETLOCK=ON\r\n", (200, 400), "B207 B702"),
)

STANDARD_BUTTONS = {
    "mode_flat": "preset_flat",
    "mode_zerog": "preset_zero_g",
    "both_tv": "preset_tv",
    "both_snore": "preset_anti_snore",
    **{f"mode_both_m{slot}": f"preset_memory_{slot}" for slot in range(1, 5)},
}
LOCK_KEYS = {"set_lock_on": True, "set_lock_off": False}
YOGA_BED_CLICKS = {
    "mode_swing": b"AT+MODE=BOTH SWING\r\n",
    "mode_chair": b"AT+MODE=BOTH CHAIR\r\n",
    "mode_both_yoga": b"AT+MODE=BOTH YOGA\r\n",
    "mode_both_pull": b"AT+MODE=BOTH PULL\r\n",
}
