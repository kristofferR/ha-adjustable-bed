"""Ergo Wellness 1.0.0 (2) vectors. Gson outbound member order is inferred."""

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

# V18–V27 are synthetic app-consumer fixtures. The expected classifications
# here use the integration's narrower diagnostic shape, without assuming layout.
INDICATIONS = (
    ("V18", b'{"data":{"timer":45,"key":"0x20000000"}}', "timer"),
    ("V19", b'{"data":{"timer":0,"key":"0x10000000"}}', "timer"),
    ("V20", b'{"data":{"timer":71,"key":"0x08020000"}}', "timer"),
    ("V21", b'{"data":{"timer":45,"key":"20000000"}}', None),
    ("V22", b'{"data":{"Timer":45,"key":"0x20000000"}}', None),
    (
        "V23",
        b'{"di":"DEMO","dt":7,"ts":3000000000,"data":{"si":0,"hr":62,"br":15,"bm":4,"lb":0,"sn":9}}',
        "telemetry",
    ),
    (
        "V24",
        b'{"di":"DEMO","dt":7,"ts":3000000000,"data":{"si":1,"hr":65,"br":17,"bm":4,"lb":1,"sn":0}}',
        "telemetry",
    ),
    (
        "V25",
        b'{"di":"DEMO","dt":7,"ts":3000000000,"data":{"si":3,"hr":68,"br":16,"bm":3,"lb":0,"sn":5}}',
        None,
    ),
    (
        "V26",
        b'{"di":"DEMO","dt":7,"ts":3000000000,"data":{"si":2,"hr":62,"br":15,"bm":0,"lb":0,"sn":0}}',
        None,
    ),
    ("V27", b'{"di":"DEMO","dt":7,"ts":3000000000,"data":null}', None),
)
