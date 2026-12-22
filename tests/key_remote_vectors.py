"""Literals from the frozen iFLEX Remote and Power Bob Plus reports.

iFLEX Remote 1.1.1.022, analysis.json SHA-256
22e4eda0dcc6e2dfe447a6a5027348d12e3cb464d4fbc2925f28af9d80c4c1cd
Power Bob Plus 2.1 (3), analysis.json SHA-256
a5cfbd425ecde8ac699c084008793771a642d9a24be8f9ee48fe1b604e14ddbd
"""

# Press, then the release the app writes twice.
KINGTRONIC = {
    "head_up": ("ab010101ba", "ab0101c1ba"),
    "head_down": ("ab010102ba", "ab0101c2ba"),
    "feet_up": ("ab010103ba", "ab0101c3ba"),
    "feet_down": ("ab010104ba", "ab0101c4ba"),
    "flat": ("ab010105ba", "ab0101c5ba"),
    "light": ("ab010106ba", "ab0101c6ba"),
    "incline": ("ab010107ba", "ab0101c7ba"),
    "zero_g": ("ab010108ba", "ab0101c8ba"),
    "lounge": ("ab010109ba", "ab0101c9ba"),
    "massage_head_up": ("ab01010aba", "ab0101caba"),
    "massage_head_down": ("ab01010bba", "ab0101cbba"),
    "massage_foot_up": ("ab01010cba", "ab0101ccba"),
    "massage_foot_down": ("ab01010dba", "ab0101cdba"),
    "massage_off": ("ab01010eba", "ab0101ceba"),
    "massage_full_body": ("ab01010fba", "ab0101cfba"),
    "massage_wave_1": ("ab010111ba", "ab0101d1ba"),
    "massage_wave_2": ("ab010112ba", "ab0101d2ba"),
    "massage_wave_3": ("ab010113ba", "ab0101d3ba"),
    "waist_up": ("ab010114ba", "ab0101d4ba"),
    "waist_down": ("ab010115ba", "ab0101d5ba"),
}
# Press, then every release frame in order. Presets and the massage buttons
# without a plus or minus are single clicks.
POWER_BOB_PLUS = {
    "head_up": ("ab010101ba", "ab0101c1ba"),
    "head_down": ("ab010102ba", "ab0101c2ba"),
    "feet_up": ("ab010103ba", "ab0101c2ba"),
    "feet_down": ("ab010104ba", "ab0101c2ba"),
    "flat": ("ab010105ba",),
    "incline": ("ab010107ba",),
    "zero_g": ("ab010108ba",),
    "massage_head_up": ("ab01010aba", "ab0101c1ba", "ab0101c2ba"),
    "massage_head_down": ("ab01010bba", "ab0101c1ba", "ab0101c2ba"),
    "massage_foot_up": ("ab01010cba", "ab0101c1ba", "ab0101c2ba"),
    "massage_foot_down": ("ab01010dba", "ab0101c1ba", "ab0101c2ba"),
    "massage_off": ("ab01010eba",),
    "massage_full_body": ("ab01010fba",),
    "massage_wave_1": ("ab010111ba",),
    "massage_wave_2": ("ab010112ba",),
    "massage_wave_3": ("ab010113ba",),
}
SEQUENCES = {
    "kingtronic": {
        name: [bytes.fromhex(frame) for frame in (press, release, release)]
        for name, (press, release) in KINGTRONIC.items()
    },
    "power_bob_plus": {
        name: [bytes.fromhex(frame) for frame in frames]
        for name, frames in POWER_BOB_PLUS.items()
    },
}
