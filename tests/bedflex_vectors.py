"""BedFlex 1.0 (7)'s nine frozen frames, by button."""

FRAMES = {
    name: bytes.fromhex(frame)
    for name, frame in {
        "head_up": "6e01002493",
        "head_down": "6e01002594",
        "feet_up": "6e01002695",
        "feet_down": "6e01002796",
        "flat": "6e010031a0",
        "zero_gravity": "6e010066d5",
        "memory_1": "6e01002e9d",
        "memory_2": "6e01002f9e",
        "memory_3": "6e0100309f",
    }.items()
}
