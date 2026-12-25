"""Frozen wire vectors for Stagehands 1.0.0 (12) (``com.rovothome.stagehandss``).

Every expected hex string and parsed record comes directly from the frozen
Stagehands 1.0.0 (12) protocol artifact.
"""

from __future__ import annotations

from typing import Final

AUTH_NONCE_HEX: Final = "00112233445566778899aabbccddeeff"

# (id, kind, params, expected_seq_hex)
TX_VECTORS: Final[tuple[tuple[str, str, dict[str, object], str], ...]] = (
    # ---- P1 (legacy direct) ----
    ("V01", "motor", {"action": "STOP", "v2": False}, "00"),
    ("V02", "motor", {"action": "OPEN", "v2": False}, "01"),
    ("V03", "motor", {"action": "CLOSE", "v2": False}, "02"),
    (
        "V04",
        "all_power",
        {"model": "ceily", "is_on": True, "explicit": True, "v2": False},
        "01ff01",
    ),
    (
        "V05",
        "all_power",
        {"model": "ceily", "is_on": False, "explicit": True, "v2": False},
        "01ff00",
    ),
    (
        "V06",
        "all_power",
        {"model": "wally", "is_on": False, "explicit": False, "v2": False},
        "02ff00",
    ),
    (
        "V07",
        "all_power",
        {
            "model": "wally",
            "is_on": True,
            "explicit": False,
            "saved": {"DIRECT": 60, "MOOD": 60},
            "v2": False,
        },
        "02ff3c; 01ff01",
    ),
    (
        "V08",
        "all_power",
        {
            "model": "ceily",
            "is_on": True,
            "explicit": False,
            "saved": {"DIRECT": 80, "CEILING": 60, "HEAD": 0, "MOOD": 40},
            "v2": False,
        },
        "020150; 02023c; 020364; 020028; 01ff01",
    ),
    (
        "V09",
        "individual_power",
        {"model": "ceily", "channel": "DIRECT", "pos": 0.5, "is_on": False, "v2": False},
        "010100; 010200",
    ),
    (
        "V10_explicit",
        "all_brightness",
        {
            "model": "wally",
            "pct": 0,
            "prior": {"DIRECT": (True, 50), "MOOD": (True, 50)},
            "explicit": True,
            "v2": False,
        },
        "01ff00",
    ),
    (
        "V10_none",
        "all_brightness",
        {
            "model": "wally",
            "pct": 0,
            "prior": {"DIRECT": (True, 50), "MOOD": (True, 50)},
            "explicit": False,
            "v2": False,
        },
        "02ff00",
    ),
    (
        "V11",
        "all_brightness",
        {
            "model": "ceily",
            "pct": 75,
            "prior": {"DIRECT": (True, 50), "MOOD": (False, 0), "HEAD": (True, 40)},
            "explicit": True,
            "v2": False,
        },
        "02ff4b; 01ff01",
    ),
    (
        "V12_mid_on",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 0.5,
            "pct": 75,
            "prior": {"DIRECT": (True, 50), "CEILING": (False, 0)},
            "explicit": True,
            "v2": False,
        },
        "02014b; 02024b; 010201",
    ),
    (
        "V12_zero_explicit",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 0.0,
            "pct": 0,
            "prior": {"DIRECT": (True, 50)},
            "explicit": True,
            "v2": False,
        },
        "010100",
    ),
    (
        "V12_zero_none",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 0.0,
            "pct": 0,
            "prior": {"DIRECT": (True, 50)},
            "explicit": False,
            "v2": False,
        },
        "020100",
    ),
    ("V14_white", "mood_preset", {"preset": "WHITE", "v2": False}, "0300"),
    ("V14_warm", "mood_preset", {"preset": "WARM", "v2": False}, "0301"),
    ("V15_default", "mood_rgb", {"rgb": (255, 128, 77), "v2": False}, "0402ff804d"),
    ("V15_custom", "mood_rgb", {"rgb": (255, 128, 64), "v2": False}, "0402ff8040"),
    ("V18", "user_name", {"name": "Pixel 9"}, "506978656c2039"),
    # ---- P2 (v2 multiplexed + HMAC-SHA256) ----
    (
        "V19",
        "auth_hmac",
        {"serial": "CEILY-0001", "nonce_hex": AUTH_NONCE_HEX},
        "0232f9c68746889ed924dc3c728823dc2059830675a5b7359eb9962692423cfe",
    ),
    ("V20_stop", "motor", {"action": "STOP", "v2": True}, "0100000000"),
    ("V20_open", "motor", {"action": "OPEN", "v2": True}, "0100000001"),
    ("V20_close", "motor", {"action": "CLOSE", "v2": True}, "0100000002"),
    (
        "V21",
        "all_power",
        {
            "model": "wally",
            "is_on": True,
            "explicit": False,
            "saved": {"DIRECT": 50, "MOOD": 50},
            "v2": True,
        },
        "0200000002ff32; 0200000001ff01",
    ),
    (
        "V22",
        "all_power",
        {
            "model": "wally",
            "is_on": True,
            "explicit": False,
            "saved": {"DIRECT": 80, "MOOD": 30},
            "v2": True,
        },
        "02000000020150; 0200000002001e; 0200000001ff01",
    ),
    (
        "V23_all_off",
        "all_power",
        {"model": "wally", "is_on": False, "explicit": False, "v2": True},
        "0200000002ff00",
    ),
    (
        "V23_mood_on",
        "individual_power",
        {"model": "wally", "channel": "MOOD", "pos": 0.0, "is_on": True, "v2": True},
        "02000000010001",
    ),
    (
        "V24_zero_explicit",
        "all_brightness",
        {
            "model": "wally",
            "pct": 0,
            "prior": {"DIRECT": (True, 50), "MOOD": (True, 50)},
            "explicit": True,
            "v2": True,
        },
        "0200000001ff00",
    ),
    (
        "V24_zero_none",
        "all_brightness",
        {
            "model": "wally",
            "pct": 0,
            "prior": {"DIRECT": (True, 50), "MOOD": (True, 50)},
            "explicit": False,
            "v2": True,
        },
        "0200000002ff00",
    ),
    (
        "V24_pos_prev_off",
        "all_brightness",
        {
            "model": "wally",
            "pct": 50,
            "prior": {"DIRECT": (False, 0), "MOOD": (True, 50)},
            "explicit": True,
            "v2": True,
        },
        "0200000002ff32; 0200000001ff01",
    ),
    (
        "V25_zero_explicit",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 1.0,
            "pct": 0,
            "prior": {"CEILING": (True, 40)},
            "explicit": True,
            "v2": True,
        },
        "02000000010200",
    ),
    (
        "V25_zero_none",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 1.0,
            "pct": 0,
            "prior": {"CEILING": (True, 40)},
            "explicit": False,
            "v2": True,
        },
        "02000000020200",
    ),
    (
        "V25_pos_prev_off",
        "channel_brightness",
        {
            "model": "ceily",
            "channel": "DIRECT",
            "pos": 1.0,
            "pct": 60,
            "prior": {"CEILING": (False, 0)},
            "explicit": True,
            "v2": True,
        },
        "0200000002023c; 02000000010201",
    ),
    ("V27_white", "mood_preset", {"preset": "WHITE", "v2": True}, "020000000300"),
    ("V27_warm", "mood_preset", {"preset": "WARM", "v2": True}, "020000000301"),
    ("V27_custom", "mood_rgb", {"rgb": (255, 128, 64), "v2": True}, "020000000402ff8040"),
)
