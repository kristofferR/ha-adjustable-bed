"""Frozen 纺锤波 1.2.0 (129) frames, transcribed from the accepted report.

A firmness row starts from the reported set-points, a mode row from the reported
mode register. The state replies are constructed, not captured.
"""

READ = "01030000000f05ce"

# (side, button, left set-point, right set-point, frame)
FIRMNESS = (
    ("left", "softest", 3800, 3800, "0106000907d05a64"),
    ("right", "softest", 3800, 3800, "0106000a07d0aa64"),
    ("both", "softest", 3800, 3800, "0110000900020407d007d030e4"),
    ("left", "middle", 3800, 3800, "010600090f3c5c29"),
    ("right", "middle", 3800, 3800, "0106000a0f3cac29"),
    ("both", "middle", 3800, 3800, "011000090002040f3c0f3cf53c"),
    ("left", "firmest", 3800, 3800, "010600092ee045e0"),
    ("right", "firmest", 3800, 3800, "0106000a2ee0b5e0"),
    ("both", "firmest", 3800, 3800, "011000090002042ee02ee02733"),
    ("left", "firmer", 3800, 3800, "010600090fa05c40"),
    ("right", "firmer", 3800, 3800, "0106000a0fa0ac40"),
    ("both", "firmer", 3800, 3800, "011000090002040fa00fa0357b"),
    ("left", "firmer", 4000, 4000, "01060009106855e6"),
    ("right", "firmer", 4000, 4000, "0106000a1068a5e6"),
    ("both", "firmer", 4000, 4000, "0110000900020410681068baf7"),
    ("left", "firmer", 4200, 4200, "010600091838521a"),
    ("right", "firmer", 4200, 4200, "0106000a1838a21a"),
    ("both", "firmer", 4200, 4200, "0110000900020418381838bf7a"),
    ("left", "firmer", 11000, 2000, "010600092ee045e0"),
    ("right", "firmer", 11000, 2000, "0106000a0898afa2"),
    ("both", "firmer", 11000, 2000, "011000090002042ee008983d71"),
    ("left", "softer", 3800, 3800, "010600090e105c64"),
    ("right", "softer", 3800, 3800, "0106000a0e10ac64"),
    ("both", "softer", 3800, 3800, "011000090002040e100e103544"),
    ("left", "softer", 5500, 5501, "0106000914b456bf"),
    ("right", "softer", 5500, 5501, "0106000a0dad6ce5"),
    ("both", "softer", 5500, 5501, "0110000900020414b40dadb33e"),
    ("left", "softer", 12000, 2000, "01060009271043f4"),
    ("right", "softer", 12000, 2000, "0106000a07d0aa64"),
    ("both", "softer", 12000, 2000, "01100009000204271007d03b18"),
)
# (reported mode register, control, option, frame)
MODES = (
    (0x0000, "mode", "sleep", "010600000001480a"),
    (0x0000, "mode", "wake", "010600000002080b"),
    (0x0000, "layout", "single", "010600008000e80a"),
    (0x0000, "layout", "double", "01060000000089ca"),
    (0x1001, "mode", "sleep", "01060000100145ca"),
    (0x1001, "mode", "wake", "01060000100205cb"),
    (0x1001, "layout", "single", "010600009000e5ca"),
    (0x1001, "layout", "double", "010600001000840a"),
    (0x9002, "mode", "sleep", "01060000100145ca"),
    (0x9002, "mode", "wake", "01060000100205cb"),
    (0x9002, "layout", "single", "010600009000e5ca"),
    (0x9002, "layout", "double", "010600001000840a"),
)

STATE = "01031e1001000000000000018141424344313233340ed80f3c00000e7405dc0000a302"
# Single layout, fixed, with a point key, online and in wake mode.
STATE_FIXED = "01031ef002000000000000018141424344313233340ed80f3c00000e7405dc00004b00"

# The app label of a register value.
LEVELS = ((2000, -9), (2200, -8), (3800, 0), (3900, 0), (4000, 1), (6000, 2), (12000, 5))
