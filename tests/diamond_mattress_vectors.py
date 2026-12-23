"""Diamond Mattress 17's frozen frames, by layout."""

_BOTH = {
    "head_up": "6e01002493",
    "head_down": "6e01002594",
    "foot_up": "6e01002695",
    "foot_down": "6e01002796",
    "flat": "6e010031a0",
    "tv": "6e010058c7",
    "lounge": "6e010059c8",
    "zero_gravity": "6e010045b4",
    "anti_snore": "6e010046b5",
    "m1_recall": "6e01002e9d",
    "m2_recall": "6e01002f9e",
    "light": "6e01003cab",
}
_AF_DM05 = {
    "m1_save": "6e01002b9a",
    "m2_save": "6e01002c9b",
    "head_massage": "6e01004cbb",
    "foot_massage": "6e01004ebd",
    "massage_mode": "6e010048b7",
}
FRAMES = {
    layout: {name: bytes.fromhex(frame) for name, frame in rows.items()}
    for layout, rows in {"af_dm05": _BOTH | _AF_DM05, "af_dm06": _BOTH}.items()
}
