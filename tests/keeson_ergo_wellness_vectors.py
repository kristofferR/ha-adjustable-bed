"""Ergo Wellness 1.0.0 (2) outbound vectors. Gson member order is inferred."""

# Frozen evidence V1–V7 and V9–V17. V8 uses a separate JSONObject envelope.
REMOTE = (
    (
        "V1",
        "head_up",
        "DEMO",
        b'{"cmd":{"ctrm":0,"key":"00000001","keykt":1,"km":5},"code":2,"dvid":"DEMO"}',
    ),
    (
        "V2",
        "head_massage",
        "DEMO",
        b'{"cmd":{"ctrm":1,"key":"00000800","keykt":0,"km":1},"code":2,"dvid":"DEMO"}',
    ),
    (
        "V3",
        "release",
        "DEMO",
        b'{"cmd":{"ctrm":0,"key":"00000000","keykt":0,"km":1},"code":2,"dvid":"DEMO"}',
    ),
    ("V4", "circulation", "DEMO", b'{"cmd":{"key":"20000000","km":2},"code":2,"dvid":"DEMO"}'),
    ("V5", "sleep", "DEMO", b'{"cmd":{"key":"10000000","km":2},"code":2,"dvid":"DEMO"}'),
    ("V6", "relax", "DEMO", b'{"cmd":{"key":"08020000","km":2},"code":2,"dvid":"DEMO"}'),
    (
        "V7",
        "flat",
        "DEMO",
        b'{"cmd":{"ctrm":1,"key":"08000000","keykt":0,"km":1},"code":2,"dvid":"DEMO"}',
    ),
    (
        "V9",
        "flat",
        "DEMO",
        b'{"cmd":{"ctrm":1,"key":"08000000","keykt":0,"km":1},"code":2,"dvid":"DEMO"}',
    ),
)

DURATION = (
    (
        "V10",
        "massage",
        1,
        b'{"cmd":{"bright":0,"cmd":16,"dummy":0,"key":"00000000","massagT":60},"code":8,"dvid":"DEMO"}',
    ),
    (
        "V11",
        "massage",
        15,
        b'{"cmd":{"bright":0,"cmd":16,"dummy":0,"key":"00000000","massagT":900},"code":8,"dvid":"DEMO"}',
    ),
    (
        "V12",
        "massage",
        60,
        b'{"cmd":{"bright":0,"cmd":16,"dummy":0,"key":"00000000","massagT":3600},"code":8,"dvid":"DEMO"}',
    ),
    (
        "V13",
        "motion_light",
        1,
        b'{"cmd":{"bright":0,"cmd":17,"dummy":0,"key":"00000000","massagT":60},"code":9,"dvid":"DEMO"}',
    ),
    (
        "V14",
        "motion_light",
        15,
        b'{"cmd":{"bright":0,"cmd":17,"dummy":0,"key":"00000000","massagT":900},"code":9,"dvid":"DEMO"}',
    ),
    (
        "V15",
        "motion_light",
        30,
        b'{"cmd":{"bright":0,"cmd":17,"dummy":0,"key":"00000000","massagT":1800},"code":9,"dvid":"DEMO"}',
    ),
)

SERIALIZER = (
    ("V16", None, b'{"cmd":{"ctrm":0,"key":"00000001","keykt":1,"km":5},"code":2}'),
    ("V17", "", b'{"cmd":{"ctrm":0,"key":"00000001","keykt":1,"km":5},"code":2,"dvid":""}'),
)
