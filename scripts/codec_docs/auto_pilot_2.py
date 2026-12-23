"""Auto Pilot 2.0 model gates, GATT channels and profile-specific frames."""

from custom_components.adjustable_bed.codec import auto_pilot_2 as wire
from custom_components.adjustable_bed.profiles import auto_pilot_2 as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/auto-pilot-2.md"
CHANNELS = {
    wire.CLOCK: "Clock",
    wire.BLE: "Bluetooth revision",
    wire.PIC: "Controller revision",
    wire.PROFILE: "Sleeper",
    wire.LEGACY: "Chambers",
    wire.PRESSURE: "Pressure",
    wire.STATUS: "Status",
    wire.BCG: "Sleep readings",
    wire.SERIAL: "Serial",
    wire.CALIBRATION: "Calibration",
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"Auto Pilot 2.0": ("auto_pilot_2",)}


def profiles() -> str:
    return _block(
        "Bluetooth names start with " + ", ".join(f"`{prefix}`" for prefix in app.PREFIXES) + ".",
        _table(
            ("Model", "Status", "Available features"),
            (
                (
                    name if name != "other" else "Other",
                    "Angles" if m.angles else "Pressures",
                    ", ".join(
                        label
                        for flag, label in (
                            (m.setup, "Sleeper profiles"),
                            (m.legacy, "chamber upload"),
                            (m.sensors, "motion calibration"),
                            (m.bcg, "sleep readings"),
                            (m.firmness, "firmness and calibration"),
                            (m.heater, "heating"),
                            (m.vibration, "vibration"),
                            (m.massage, "massage"),
                        )
                        if flag
                    )
                    or "Status and clock",
                )
                for name, m in app.MODELS.items()
            ),
        ),
        _table(
            ("Layout", "Mode", "Allowed selections"),
            (
                (
                    title,
                    f"`{app.Layout(key).mode:02X}`",
                    ", ".join(wire.SIDES[i] for i in app.Layout(key).sides),
                )
                for key, title in app.LAYOUTS.items()
            ),
        ),
    )


def transports() -> str:
    return _block(
        _table(
            ("Channel", "Service", "Characteristic"),
            ((name, f"`{wire.SERVICES[uuid]}`", f"`{uuid}`") for uuid, name in CHANNELS.items()),
        )
    )


def commands() -> str:
    person = wire.metrics(70, 175)
    old, early, current = app.Firmware(), app.Firmware("0.1.5"), app.Firmware("0.1.14")
    rows = [
        ("Set clock, UTC−1", wire.CLOCK, wire.clock(67305985, -3600)),
        ("Set both profiles", wire.PROFILE, wire.paired(191, person, person)),
        ("Set one profile", wire.PROFILE, wire.individual(207, 2, person, 36, True)),
        ("Upload chambers", wire.LEGACY, wire.chambers(175, list(range(7)))),
        ("Live pressure", wire.PRESSURE, wire.pressures(2, app.LIVE_SECONDS, 2000)),
        ("Measure empty", wire.PRESSURE, wire.pressures(0, app.EMPTY_SECONDS)),
        ("Measure posture", wire.PRESSURE, wire.pressures(1, app.POSTURE_SECONDS)),
        ("End pressure stream", wire.PRESSURE, wire.STOP_PRESSURES),
        ("Calibrate motion sensors", wire.SERIAL, wire.ACCELEROMETERS),
        ("Prepare, old software", wire.SERIAL, old.prepare(0)),
        ("Prepare, 0.1.5+", wire.SERIAL, early.prepare(1)),
        ("Apply levels before 0.1.14", wire.SERIAL, early.apply(2, [1] * 4)),
        *(
            (f"Apply {label.replace('_', ' ')}, 0.1.14+", wire.SERIAL, current.apply(2, [n] * 4))
            for label, n in app.LEVELS.items()
        ),
        ("Fine adjustment", wire.SERIAL, wire.fine(1, 5, -5)),
        ("Stop adjustment", wire.SERIAL, wire.firmness(2, 1, bytes(8))),
        ("Save realtime empty", wire.CALIBRATION, current.store(0, 0)),
        *(
            (f"Save guided {name}", wire.CALIBRATION, current.store(2, i))
            for i, name in enumerate(("empty", "back", "side"))
        ),
        ("Heat", wire.SERIAL, wire.heater(5, 5)),
        ("Stop heating", wire.SERIAL, wire.heater(0, 5)),
        *(
            (f"Vibrate, {label}", wire.SERIAL, wire.vibration(0, 5, i, 6))
            for i, label in enumerate(app.VIBRATION)
        ),
        ("Stop vibration", wire.SERIAL, wire.vibration(1, 0, 2, 6)),
        *(
            (f"Massage, {label}", wire.SERIAL, wire.massage(0, 5, i))
            for i, label in enumerate(app.MASSAGE)
        ),
        ("Stop massage", wire.SERIAL, wire.MASSAGE_OFF),
    ]
    return _block(
        _table(
            ("Operation", "Channel", "Example write"),
            ((label, CHANNELS[uuid], _hex(data)) for label, uuid, data in rows),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Operation", "Seconds"),
            (
                ("GATT read or write", str(app.GATT_SECONDS)),
                ("Profile, calibration or massage stop reply", str(app.REPLY_SECONDS)),
                ("Chamber transfer", str(app.LEGACY_SECONDS)),
                ("Level, per target", str(app.FIRMNESS_SECONDS)),
                ("Fine adjustment, per changed target", str(app.FINE_SECONDS)),
                ("Preparation", str(app.PREPARE_SECONDS)),
                ("Live pressures", str(app.LIVE_SECONDS)),
                ("Empty sample", str(app.EMPTY_SECONDS)),
                ("Posture sample", str(app.POSTURE_SECONDS)),
            ),
        ),
        "Heating, vibration and massage durations in minutes are "
        + ", ".join(map(str, app.DURATIONS))
        + ".",
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "auto-pilot-2-profiles", profiles),
    (GUIDE, "auto-pilot-2-transports", transports),
    (GUIDE, "auto-pilot-2-commands", commands),
    (GUIDE, "auto-pilot-2-timing", timing),
)
