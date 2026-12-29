"""RMT-Relax, CHEERS Z series, GERBRSI and Enwo model, motor and command tables."""

from custom_components.adjustable_bed.codec import relax_remote as codec
from custom_components.adjustable_bed.codec.cheerssleep import p1
from custom_components.adjustable_bed.profiles import relax_remote as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/cheerssleep.md"
_PRESETS = {
    "anti_snore": "Anti-snore",
    "tv": "TV",
    "zero_g": "Zero gravity",
    "deep_sleep": "Deep sleep",
    "sleep": "Automatic sleep",
    "lull": "Lull to sleep",
    "lull_left": "Left lull to sleep",
    "lull_right": "Right lull to sleep",
    "yoga": "Yoga",
}


def _timing() -> str:
    def press(remote: app.App) -> str:
        if remote.refresh_ms is None:
            return "One frame"
        return f"Repeats every {remote.refresh_ms} ms"

    def release(remote: app.App) -> str:
        offsets = ", ".join(map(str, remote.release_ms))
        return f"{'All motors' if remote.stops_all else 'The same motor'} at {offsets} ms"

    return _block(
        _table(
            ("App", "While held", "STOP after release", "Serial"),
            (
                (
                    name,
                    press(remote),
                    release(remote),
                    "Counts before every command; settings send 0"
                    if remote in (app.GERBRSI, app.ENWO)
                    else "Counts after a command; settings have their own",
                )
                for name, remote in (
                    ("RMT-Relax", app.RMT_RELAX),
                    ("CHEERS Z series", app.CHEERS_RELAX),
                    ("GERBRSI", app.GERBRSI),
                    ("Enwo", app.ENWO),
                )
            ),
        )
    )


def _enwo_models() -> str:
    def row(model: app.Model) -> tuple[str, ...]:
        page = model.page
        readings = ["temperature, humidity"] if page.climate else []
        readings += ["heart and breathing rates"] if model.sleep_rates else []
        controls = [_PRESETS[name] for name in page.presets if name.startswith(("lull_", "yoga"))]
        controls += ["Color light"] if page.light else []
        controls += ["Heat on the left and right, off and three levels"] if page.heat else []
        zones = ", ".join("whole" if zone == "all" else zone for zone in page.massage)
        return (
            str(model.number),
            model.name,
            model.page_name,
            ", ".join(axis.label for axis in model.axes) or "None",
            str(page.memory),
            zones.capitalize() or "No",
            ", ".join(controls) or "None",
            ", ".join(readings).capitalize() or "None",
        )

    return _block(
        _table(
            ("ID", "App name", "Page", "Motors", "Memories", "Massage", "Extra controls", "Readings"),
            (row(model) for model in app.MODELS["enwo"].values()),
        )
    )


def _enwo_commands() -> str:
    def control(code: int, value: int = 0) -> str:
        return _hex(p1(1, codec.CONTROL, code, value))

    models = app.MODELS["enwo"]
    rows = [
        (
            "Keep moving",
            control(app.KEEP),
            f"{app.ENWO.keeps} times, each {app.KEEP_DELAY_MS} ms later, after a tapped Flat",
        )
    ]
    for zone, forces in models[115].page.forces.items():
        name = "Whole-bed" if zone == "all" else zone.capitalize()
        for level, force in enumerate(forces, 1):
            note = f"{app.ENWO.force_delay_ms[zone]} ms after the mode"
            rows.append((f"{name} massage strength {level}", control(*force), note))
    rows += [
        (f"Whole-bed massage strength {level}", control(*force), "Model 316")
        for level, force in enumerate(models[316].page.forces["all"], 1)
    ]
    color = 0xFF1020C8
    delay = app.ENWO.light_save_delay_ms
    time = _hex(p1(0, codec.SET_PARAMETER, app.LIGHT_TIME, app.LIGHT_TIMES[0]))
    rows += [
        ("Light off", control(app.LIGHT_OFF, color), "Repeats the color"),
        ("Light time", time, "Always this frame, with serial 0"),
        ("Light save", control(app.LIGHT_SAVE, color), f"{delay} ms after the time"),
    ]
    countdown, function, delete = app.SLEEP_TIMER
    rows += [
        ("Sleep countdown", control(countdown, 1800), "Minutes × 60, 1 to 120 minutes"),
        (
            "Sleep countdown function",
            control(function, app.SLEEP_CLOCK_FUNCTION),
            f"{app.CLOCK_DELAY_MS} ms after the countdown",
        ),
        ("Sleep countdown off", control(delete), ""),
    ]
    for zone, codes in models[1200].page.heat.items():
        for level, code in enumerate(codes):
            label = f"level {level}" if level else "off"
            rows.append((f"{zone.capitalize()} heat {label}", control(code), "Model 1200"))
        rows.append(
            (
                f"Read {zone} heat",
                _hex(p1(1, 4, app.HEAT_STATUS[zone])),
                "Model 1200, after connecting",
            )
        )
    return _block(_table(("Command", "Frame (serial 1)", "Notes"), rows))


def _models(remote: app.App) -> str:
    def light(model: app.Model) -> str:
        if model.page.light == "color":
            return "Color, time"
        parts = ["button"] if model.page.light else []
        parts += ["level, time"] if model.light_settings else []
        return ", ".join(parts).capitalize() or "No"

    def row(model: app.Model) -> tuple[str, ...]:
        page = model.page
        massage = "No"
        if page.massage:
            zones = ", ".join("whole" if zone == "all" else zone for zone in page.massage)
            massage = f"{zones}{' (timed)' if page.timed_massage else ''}".capitalize()
            if model.number == 1076 and remote is app.GERBRSI:
                massage = "Airbag"
        return (
            str(model.number),
            model.name or "(none)",
            model.page_name,
            ", ".join(axis.label for axis in model.axes),
            ", ".join(_PRESETS[name] for name in page.presets) or "None",
            str(page.memory),
            massage,
            light(model),
        )

    return _block(
        _table(
            ("ID", "App name", "Page", "Motors", "Presets", "Memories", "Massage", "Light"),
            (row(model) for model in app.MODELS[remote.bed_type].values()),
        )
    )


def _commands() -> str:
    def control(code: int, value: int = 0) -> str:
        return _hex(p1(1, codec.CONTROL, code, value))

    motors = {
        "All motors": app.MODELS["gerbrsi"][100].axes[0],
        "Motor 1": app.MODELS["gerbrsi"][112].axes[1],
        "Motor 2": app.MODELS["gerbrsi"][112].axes[2],
        "Motor 3": app.MODELS["gerbrsi"][112].axes[3],
        "Motor 4": app.MODELS["gerbrsi"][112].axes[4],
        "Motors 1 and 3": app.MODELS["gerbrsi"][109].axes[1],
    }
    presets: dict[str, int] = {}
    for models in app.MODELS.values():
        for model in models.values():
            for name, code in model.page.presets.items():
                label = _PRESETS[name]
                if name == "zero_g" and code == 0x0304:
                    label = "Zero gravity (GERBRSI pages Two and Three)"
                presets.setdefault(label, code)
    timed = app.MODELS["gerbrsi"][100].page.massage
    # Older sofa pages number their own massage from the first head code.
    sofas: dict[int, list[str]] = {}
    for model in app.MODELS["gerbrsi"].values():
        if model.number == 1076:
            continue
        for code in () if "head" in model.page.massage else model.page.massage.get("all", ()):
            pages = sofas.setdefault(code, [])
            if model.page_name not in pages:
                pages.append(model.page_name)
    rows = [
        (f"{name} {direction}", control(code), "")
        for name, axis in motors.items()
        for direction, code in (("up", axis.up), ("down", axis.down), ("STOP", axis.stop))
    ]
    rows.append(("Flat", control(app.FLAT), "The all-motors Down, once"))
    rows += [
        (name, control(code, app.PARAMETERS.get(code, 0)), "") for name, code in presets.items()
    ]
    rows += [
        (f"Memory {slot} {verb}", control(codes[slot - 1]), "")
        for slot in (1, 2, 3)
        for verb, codes in (("recall", app.MEMORY_RECALL), ("save", app.MEMORY_SAVE))
    ]
    rows += [
        (
            f"{'Whole-bed' if zone == 'all' else zone.capitalize()} massage mode {mode}",
            control(code, 600 if zone == "all" else 0),
            f"Beds; minutes × 60 on timed pages{'' if zone == 'all' else ', else 0'}",
        )
        for zone, codes in timed.items()
        for mode, code in enumerate(codes, 1)
    ]
    rows += [
        (f"Sofa massage mode {mode}", control(code), f"Pages {', '.join(pages)}")
        for mode, (code, pages) in enumerate(sofas.items(), 1)
    ]
    airbag = app.MODELS["gerbrsi"][1076].page
    airbag_codes = (airbag.massage_off, *airbag.massage["all"])
    rows += [
        (f"Airbag massage {f'mode {mode}' if mode else 'off'}", control(code), "Sofaland model 1076")
        for mode, code in enumerate(airbag_codes)
        if code is not None
    ]
    rows += [
        (
            f"{'Whole-bed' if zone == 'all' else zone.capitalize()} massage strength",
            control(code, app.MASSAGE_FORCES[0]),
            f"{', '.join(map(str, app.MASSAGE_FORCES))}; sent {app.FORCE_DELAY_MS[zone]} ms after the mode",
        )
        for zone, code in app.MASSAGE_FORCE.items()
    ]
    rows += [
        ("Massage off", control(app.MASSAGE_OFF), "Every zone"),
        ("Heat level 1", control(0x7001), ""),
        ("Heat level 2", control(0x7002), "`7003` on page FourteenOne"),
        ("Heat off", control(app.HEAT_OFF), ""),
        ("Lamp button", control(app.LIGHT_COLOR), "Always the same frame"),
        ("Light", control(app.LIGHT_COLOR, 0xFF1020C8), "Brightness, blue, green, red"),
        ("Light off", control(app.LIGHT_OFF), "GERBRSI"),
        (
            "Light time",
            _hex(p1(1, codec.SET_PARAMETER, app.LIGHT_TIME, 30)),
            f"{app.LIGHT_TIMES[0]} to {app.LIGHT_TIMES[1]}",
        ),
        (
            "Light save",
            control(app.LIGHT_SAVE, 0xFFFFFFC8),
            f"Sent {app.LIGHT_SAVE_DELAY_MS} ms after the time",
        ),
    ]
    for name, (countdown, function, delete) in zip(("Wake-up", "Sleep"), app.CLOCKS, strict=True):
        wake = name == "Wake-up"
        rows += [
            (f"{name} clock time", control(countdown, 3600), "Seconds until it first rings"),
            (
                f"{name} clock function",
                control(function, (4 if wake else app.SLEEP_CLOCK_FUNCTION) | 5 << 8),
                (
                    "0 none, 1 massage, 2 back, 4 both"
                    if wake
                    else f"Always {app.SLEEP_CLOCK_FUNCTION}"
                )
                + f", then the weekday mask; sent {app.CLOCK_DELAY_MS} ms after the time",
            ),
            (f"{name} clock delete", control(delete), ""),
        ]
    rows += [
        (
            f"{verb} password",
            _hex(p1(1, codec.SET_PARAMETER, code, codec.password_value("123456"))),
            "RMT-Relax model 16",
        )
        for verb, code in (("Enter", codec.PASSWORD_ENTER), ("Change", codec.PASSWORD_CHANGE))
    ]
    return _block(_table(("Command", "Frame (serial 1)", "Notes"), rows))


BLOCKS: list[Block] = [
    (GUIDE, "relax-remote-timing", _timing),
    (GUIDE, "relax-remote-commands", _commands),
    (GUIDE, "rmt-relax-models", lambda: _models(app.RMT_RELAX)),
    (GUIDE, "cheers-relax-models", lambda: _models(app.CHEERS_RELAX)),
    (GUIDE, "gerbrsi-models", lambda: _models(app.GERBRSI)),
    (GUIDE, "enwo-models", _enwo_models),
    (GUIDE, "enwo-commands", _enwo_commands),
]
