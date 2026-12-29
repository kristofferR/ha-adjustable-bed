"""Ergomotion Sync layouts, command frames and schedules."""

from custom_components.adjustable_bed.codec import axis
from custom_components.adjustable_bed.codec import ergomotion_sync as wire
from custom_components.adjustable_bed.profiles import ergomotion_sync as app
from scripts.codec_docs._common import _block, _hex, _table

_GUIDE = "docs/beds/keeson.md"

_MOTORS = {
    "back": "Back",
    "legs": "Legs",
    "head": "Head tilt",
    "lumbar": "Lumbar",
    "head_extension": "Head extension",
    "bed_height": "Bed height",
    "seat_extension": "Seat extension",
    "side_a_head": "Side A head",
    "side_b_head": "Side B head",
    "both_heads": "Both heads",
}


def _controls(remote: app.Remote, dock: bool):
    for motor, (up, down) in remote.motors.items():
        yield _MOTORS[motor] + " up / down", f"{_hex(remote.key(up, dock))} / {_hex(remote.key(down, dock))}"
    yield "Flat", _hex(remote.key(app.FLAT, dock))
    yield "Zero gravity", _hex(remote.key(app.ZERO_G, dock))
    for slot, mask in enumerate(remote.memory, 1):
        yield f"Memory {slot}", _hex(remote.key(mask, dock))
    if remote.anti_snore is not None:
        yield "Anti-snore position", _hex(remote.key(remote.anti_snore, dock))
    if remote.light is not None:
        yield "Light", _hex(remote.key(remote.light, dock))
    if remote.massage:
        for label, mask in (
            ("Head massage", app.HEAD_MASSAGE), ("Foot massage", app.FOOT_MASSAGE),
            ("Cycle massage timer", app.TIMER_KEY),
        ):
            yield label, _hex(remote.key(mask, dock))
    if remote.massage_icons:
        for label, mask in zip((10, 20, 30), app.MASSAGE_ICONS, strict=True):
            yield f"Massage preset {label}", _hex(remote.key(mask, dock))


def render_routes() -> str:
    return _block(_table(
        ("Bluetooth name prefix", "Remote", "Motor controls", "Memory slots", "Massage", "Light"),
        (
            (f"`{remote.prefix}`", remote.label, ", ".join(_MOTORS[motor] for motor in remote.motors),
             str(len(remote.memory)), "Yes" if remote.massage else "—",
             "Reported state" if remote.feedback == "skin" else "Toggle" if remote.light else "—")
            for remote in app.REMOTES.values()
        ),
    ))


def render_controls() -> str:
    tables: dict[tuple[tuple[str, str], ...], list[str]] = {}
    for remote in app.REMOTES.values():
        rows = tuple(_controls(remote, remote.prefix == app.DOCK_NAME))
        tables.setdefault(rows, []).append(remote.title)
    return _block(
        *(
            section
            for rows, labels in tables.items()
            for section in (f"**{', '.join(labels)}**", _table(("Control", "Frame"), rows))
        ),
        _table(
            ("Automatic anti-snore", "Frame"),
            ((name.capitalize(), _hex(wire.snore_setting(level)))
             for level, name in enumerate(("off", *app.SNORE_LEVELS))),
        ),
    )


def render_session() -> str:
    transports = ((key, app.transport_for_name(name)) for key, name in (
        ("Dock name", app.DOCK_NAME), ("Other or unknown name", None),
    ))
    return _block(
        _table(
            ("Live Bluetooth name", "Service UUID", "Write characteristic", "Notify characteristic"),
            ((key, f"`{route.service_uuid}`", f"`{route.write_uuid}`", f"`{route.notify_uuid}`")
             for key, route in transports),
        ),
        _table(
            ("Operation", "Value"),
            (
                ("Movement start", f"Wait {app.MOVE_DELAY_S * 1000:g} ms, send {_hex(wire.CLEAR)}, then the direction"),
                ("Held direction refresh", f"{app.REPEAT_MS} ms"),
                ("Release", _hex(wire.CLEAR)),
                ("Idle poll interval", f"{app.POLL_INTERVAL:g} s"),
                ("GATT write timeout", f"{app.GATT_TIMEOUT:g} s"),
            ),
        ),
        _table(
            ("Remote", "First poll flag", "Query", "Count and spacing"),
            ((remote.title, _hex(axis.model_flag(remote.bed_type_flag)),
              _hex(remote.query(remote.prefix == app.DOCK_NAME)),
              f"{remote.poll_count} × {remote.poll_delay_s * 1000:g} ms")
             for remote in app.REMOTES.values()),
        ),
    )


BLOCKS = [
    (_GUIDE, "ergomotion-sync-routes", render_routes),
    (_GUIDE, "ergomotion-sync-controls", render_controls),
    (_GUIDE, "ergomotion-sync-session", render_session),
]
