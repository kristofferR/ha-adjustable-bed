"""Frozen texts and replies of TEC MOON 1.6.1 and Shindo 1.1.0. Both apps send the same bytes."""

SERVICE = "c1457816-ce55-48a1-aa97-42cf9db791e3"
WRITE = "f4320c41-5031-410f-a4c4-83743594b086"
NOTIFY = "eef9b4a7-947d-45dd-9562-622958bd2d2a"
IDS = ("AABBCCDDEEFF", "001122AABBCC")

GETID = '{"cmd":"GETID"}'
CHKID = {
    "AABBCCDDEEFF": '{"cmd":"CHKID","params":["AABBCCDDEEFF"]}',
    "001122AABBCC": '{"cmd":"CHKID","params":["001122AABBCC"]}',
}
VERS = '{"cmd":"VERS","params":[]}'
STATUS = '{"cmd":"STATUS","params":[]}'
# Every key a button sends, except the padlock key the bundled firmware refuses.
KEYS = {
    name: f'{{"cmd":"KEYP","params":["{name}"]}}'
    for name in (
        "V_ONOFF",
        "V_MODE_SELECT", "V_MODE_SELECT_LONG",
        "V_MODE_WAVE1", "V_MODE_WAVE1_LONG",
        "V_MODE_WAVE2", "V_MODE_WAVE2_LONG",
        "V_MODE_WAVE3", "V_MODE_WAVE3_LONG",
        "V_MODE_PULSE", "V_MODE_PULSE_LONG",
        "V_INT_UP", "V_INT_DOWN", "V_SPEED_UP", "V_SPEED_DOWN",
        "H_12", "H_OFF",
        "V_ZONE_1", "V_ZONE_1_LONG", "V_ZONE_2", "V_ZONE_2_LONG",
        "V_ZONE_3", "V_ZONE_3_LONG", "V_ZONE_4", "V_ZONE_4_LONG",
    )
}
# One complete frame as the apps' own scripts produced it.
FRAME_VERS = "7b22636d64223a2256455253222c22706172616d73223a5b5d7d" + "00" * 214


def frame(text: str) -> bytes:
    return text.encode() + bytes(240 - len(text))


# Reply text -> program, zones, intensity, speed, heat level.
REPLIES = {
    '{"STATUS":{"vbr":{"pulse":{"zd":5,"i":3,"s":2}},"heat":{"mode":"MODE2"},"alarm":0,"warnings":0}}':
        ("pulse", (0, 1, 0, 1), 3, 2, 2),
    '{"STATUS":{"vbr":{"select":{"z1":1,"z2":0,"z3":5,"z4":2}},"heat":{"mode":"MODE1"},"alarm":0,"warnings":0}}':
        ("select", (1, 0, 5, 2), None, None, 1),
    '{"STATUS":{"vbr":{"wave2":{"zd":8}},"alarm":0,"warnings":0}}':
        ("wave2", (1, 1, 1, 0), None, None, 0),
    '{"STATUS":{"alarm":0,"warnings":0}}': (None, None, None, None, 0),
}
