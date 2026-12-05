"""The fixed A8RM profile tables."""

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import smart_base as p

from ._common import _hex, _table


def render(app: p.A8rmApp = p.SMART_BASE) -> str:
    commands = [
        (f"Motor {i} {direction}", code)
        for i, codes in enumerate(p.MOTORS, 1)
        for direction, code in zip(("up", "down"), codes, strict=True)
    ]
    commands.extend((name.replace("_", " "), code) for name, code in (p.PROFILE.codes or {}).items())
    assert p.PROFILE.stop is not None
    commands.append(("Release / STOP", p.PROFILE.stop))
    headers: tuple[str, ...] = ("Action", "W1 value" if app is p.EASY_REST else "P1 value")
    rows: list[tuple[str, ...]] = [(name, _hex(codec.command(code))) for name, code in commands]
    if app is p.SMART_BASE:
        headers = (*headers, "P2 value")
        rows = [
            (name, _hex(codec.command(code)), _hex(codec.encode("nordic", code)))
            for name, code in commands
        ]
    settings = [
        ("Service", f"`{p.SERVICE}`"),
        ("Write", f"`{p.TX}`"),
        ("Notify", f"`{p.RX}`"),
        ("Initialization", _hex(p.INITIALIZE)),
        ("LED query", _hex(p.QUERIES[0])),
        ("Aroma capability probe", _hex(p.QUERIES[1])),
        ("RGB white (one write)", _hex(codec.rgb(255, 255, 255))),
        (
            "Timeout: 0 seconds" if app is p.EASY_REST else "Timeout: keep on",
            _hex(codec.light_timer(app.zero_timeout >> 8, app.zero_timeout & 255)),
        ),
        ("Timeout: 300 seconds", _hex(codec.light_timer(1, 44))),
    ]
    query_timing = ("Initialization delay / query spacing", f"{p.STARTUP_MS} / {p.QUERY_MS} ms")
    if app.alarm:
        settings.append(
            ("Cancel alarm (separate writes)", " / ".join(_hex(frame) for frame in codec.countdown(0, 0)))
        )
        query_timing = (
            query_timing[0] + " / alarm spacing",
            f"{p.STARTUP_MS} / {p.QUERY_MS} / {p.ALARM_MS} ms",
        )
    settings.extend([
        ("Held refresh / release delay", f"{p.TICK_MS} / {p.HELD_RELEASE_MS} ms"),
        ("Tap release delay / save threshold", f"{p.TAP_RELEASE_MS} / {p.SAVE_MS} ms"),
        query_timing,
    ])
    rendered = (
        "\n".join(_table(headers, rows))
        + "\n\n"
        + "\n".join(_table(("Setting", "Value"), settings))
    )
    routes = [
        (key.upper(), f"`{route.service_uuid}`", "Raw key" if route.single else "Framed key")
        for key in ("w1", "w2", "n1", "w4")
        for route in (codec.TRANSPORTS[key],)
    ]
    if app is p.SMART_BASE:
        routes.append(("Third service", "Last write and last readable characteristic", "Raw key"))
        return rendered + "\n\n" + "\n".join(_table(("Priority", "Service", "Key encoding"), routes))
    models = p.bedtech_layouts()
    extra = [
        (key, action.replace("_", " "), _hex(codec.command(move.framed)), _hex(bytes((move.raw,))))
        for key in ("A0RM", "A1RM")
        for action, move in models[key].bindings.items()
        if move.framed is not None and move.raw is not None and action in {
            "motor_3_up", "motor_3_down", "motor_4_up", "motor_4_down", "tv", "anti_snore",
        }
    ]
    return (
        rendered + "\n\n" + "\n".join(_table(("Priority", "Service", "Key encoding"), routes))
        + "\n\n" + "\n".join(_table(("Layout", "Action", "Framed", "Raw"), extra))
    )


BLOCKS = [
    ("docs/beds/richmat.md", "smart-base", render),
    ("docs/beds/richmat.md", "bedtech-bed-control", lambda: render(p.BEDTECH)),
    ("docs/beds/richmat.md", "richmat-easy-rest", lambda: render(p.EASY_REST)),
]
