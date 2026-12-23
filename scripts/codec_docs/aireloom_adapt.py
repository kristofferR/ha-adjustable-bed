"""Aireloom and iBedFLEX mattress layout, channel, timing and example frame tables."""

from custom_components.adjustable_bed.codec import aireloom_adapt as wire
from custom_components.adjustable_bed.profiles import aireloom_adapt as app
from custom_components.adjustable_bed.profiles import ibedflex
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/aireloom-adapt.md"
CHANNELS = {
    wire.NAME: "Name",
    wire.HARDWARE: "Hardware",
    wire.FIRMWARE: "Firmware",
    wire.SOFTWARE: "Software",
    wire.DATE: "Device date",
    wire.SERIAL: "Serial",
    wire.CLOCK: "Clock",
    wire.PROFILE: "Profile",
    wire.STATUS: "Status",
    wire.HISTORY: "History",
}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {"Aireloom Adapt / React": ("aireloom_adapt",), "iBedFLEX": ("ibedflex",)}


def profiles() -> str:
    return _block(
        f"Select `aireloom_adapt` for advertised services starting with `{app.PREFIX}`.",
        _table(
            ("Layout", "Sides", "Mode", "Correction chambers", "Test chambers"),
            (
                (
                    row.title,
                    ", ".join(row.sides),
                    f"`{row.mode:02X}`",
                    f"{row.zones.start + 1} to {row.zones.stop}",
                    str(row.test_count),
                )
                for row in app.LAYOUTS.values()
            ),
        ),
    )


def transports() -> str:
    return _block(
        _table(
            ("Channel", "Service", "Characteristic", "Write reply timeout"),
            (
                (
                    name,
                    f"`{wire.SERVICES[uuid]}`",
                    f"`{uuid}`",
                    f"{app.RESPONSE_SECONDS[uuid]} s"
                    if uuid in app.RESPONSE_SECONDS
                    else "Read only",
                )
                for uuid, name in CHANNELS.items()
            ),
        ),
        f"Erase uses a shorter serial timeout of {app.ERASE_SECONDS} seconds.",
    )


def commands() -> str:
    rows = [
        ("Configuration", wire.SERIAL, wire.CONFIG),
        *(
            (f"Calibrate {side}", wire.SERIAL, wire.calibration(side, 75.8, 180))
            for side in ("left", "right")
        ),
        *(
            (
                f"Set {side} on {app.LAYOUTS[key].title.split()[0]}",
                wire.PROFILE,
                app.profile_frame(app.LAYOUTS[key].mode, app.levels("saved", "00112345", side)),
            )
            for key, side in (
                ("2", "left"),
                ("3", "right"),
                ("1", "both"),
                ("4", "both"),
                ("5", "left"),
            )
        ),
        ("Set clock", wire.CLOCK, app.clock_frame(16909060)),
        *((f"End recording ({side})", wire.SERIAL, frame) for side, frame in wire.STOPS.items()),
        (
            "Correct low pressures",
            wire.PROFILE,
            app.profile_frame(
                15,
                app.LAYOUTS["4"].correction(
                    wire.direct(bytes.fromhex("fa001628507f" * 2)),
                    wire.status(bytes.fromhex("00040e31777800050f327679") + bytes(8)),
                ),
            ),
        ),
        ("Download sessions", wire.HISTORY, wire.DOWNLOAD),
        ("Erase sessions", wire.SERIAL, wire.ERASE),
        *(
            (
                f"Test {level} ({app.LAYOUTS[key].test_count} chambers)",
                wire.PROFILE,
                app.profile_frame(15, app.LAYOUTS[key].test_values(level == "high")),
            )
            for key in ("4", "5")
            for level in ("high", "low")
        ),
    ]
    return _block(
        _table(
            ("Action", "Channel", "Example write"),
            ((name, CHANNELS[uuid], _hex(frame)) for name, uuid, frame in rows),
        ),
        _table(
            ("Chambers on each side", "Levels 1 and 2 (seconds)", "Levels 3 to 6 (mbar)"),
            (
                (label, ", ".join(map(str, delay)), ", ".join(map(str, app.PRESSURES)))
                for label, delay in zip(("First two", "Remaining four"), app.DELAYS, strict=True)
            ),
        ),
        _table(
            ("Minimum numeric target", "Correct below (mbar)", "Send (mbar)"),
            (
                (str(target), str(minimum), str(pressure))
                for target, minimum, pressure in zip(
                    app.BINS, app.MINIMUM[1:], app.PRESSURES, strict=True
                )
            ),
        ),
    )


def timing() -> str:
    return _block(
        _table(
            ("Stage", "Seconds"),
            (
                ("Settle after connection", str(app.SETTLE_SECONDS)),
                ("Each read or subscription, at most", str(app.CHANNEL_SECONDS)),
                ("Refresh after configuration reply", str(app.CONFIG_REFRESH_SECONDS)),
                ("Before the high test connection", str(app.TEST_HIGH_SETUP_SECONDS)),
                ("Before comparison or low test connection", str(app.TEST_RESUME_SECONDS)),
                ("Before each test write", str(app.TEST_WRITE_SECONDS)),
            ),
        ),
        f"Summary collects readings for {app.SUMMARY_SECONDS} seconds. A quality check waits "
        f"{app.COUNTDOWN} seconds after baseline acceptance and allows {app.QUALITY_RETRIES} "
        f"additional low-pressure writes for outliers. Explicit checksum or synchronization "
        f"rejections allow up to {app.ATTEMPTS} attempts for a profile or clock.",
        _table(
            ("Profile reply", "Result"),
            ((f"`FF {tag:02X}`", name.replace("_", " ")) for tag, name in wire.FAILURES.items()),
        ),
    )


def ibedflex_types() -> str:
    def frames(levels: tuple[int, ...], layout: str, side: str, model: str = "NGmatt") -> str:
        bed = ibedflex.Mattress(ibedflex.MODELS[model], ibedflex.LAYOUTS[layout])
        return _hex(bed.firmness(side, levels))

    # Each app's own types, after the shared ones of iBedFLEX and BlueTec.
    types = [
        (f"{app}: " if app else "", model)
        for app, variant in (("", "auto"), ("Rezet", "rezet"), ("NGmatt", "ngmatt"))
        for model in ibedflex.APPS[variant].models.values()
        if not app or model not in ibedflex.MODELS.values()
    ]
    # NGmatt writes the same levels as BlueTec.
    levels = [(app, model) for app, model in types if model.firmness and not app.startswith("NGmatt")]

    names = [name.replace("_", " ").capitalize() for name in ibedflex.LEVELS]
    return _block(
        _table(
            ("Mattress", "Tubes on each side", "Shown pressures", "Refills soft zones"),
            (
                (
                    app + row.title,
                    str(row.zones) if row.firmness else "–",
                    f"{row.live_zones} on each side" if row.live_zones else "None",
                    "Yes" if row.refills else "No",
                )
                for app, row in types
            ),
        ),
        _table(
            ("Who sleeps where", "Firmness controls", "Mode"),
            (
                (row.title, ", ".join(row.sides), f"`{row.mode:02X}`")
                for row in ibedflex.LAYOUTS.values()
            ),
        ),
        "Each tube takes a time in seconds or a pressure in mbar.",
        _table(
            ("Firmness", *(f"{app}`{model.names[0]}`, first two / others" for app, model in levels)),
            (
                (
                    label,
                    *(
                        " / ".join(
                            f"{value} s" if value < 0 else f"{value} mbar" if value else "–"
                            for value in (
                                model.frame_values((level,) * ibedflex.ZONES)[1],
                                model.frame_values((level,) * ibedflex.ZONES)[2],
                            )
                        )
                        for _app, model in levels
                    ),
                )
                for level, label in enumerate(names)
            ),
        ),
        _table(
            ("Action", "Channel", "Write"),
            (
                ("Check the default bed key of `AA:BB:CC:DD:EE:FF`", "Serial",
                 _hex(wire.user_code(wire.CHECK_CODE, ibedflex.default_code("AA:BB:CC:DD:EE:FF")))),
                ("Check bed key 1234", "Serial", _hex(wire.user_code(wire.CHECK_CODE, "1234"))),
                ("Set bed key 1234", "Serial", _hex(wire.user_code(wire.SET_CODE, "1234"))),
                ("Remove the bed key", "Serial", _hex(wire.serial(wire.RESET_CODE))),
                ("Body data, left, 75 kg, 180 cm", "Serial", _hex(wire.calibration("left", 75, 180))),
                ("Both sides Soft, two sleepers", "Profile", frames((2,) * 6, "two_sleepers", "both")),
                ("Both sides Soft, one sleeper", "Profile", frames((2,) * 6, "one_sleeper", "both")),
                ("Left side, one level for each zone", "Profile", frames((0, 1, 2, 3, 4, 5), "two_sleepers", "left")),
                ("Left side Extra firm, 4 tubes", "Profile", frames((5,) * 6, "two_sleepers", "left", "NGM-LC")),
                ("Sleeping arrangement, two sleepers", "Profile", _hex(wire.profile(0xAF, (0,) * 12))),
                ("Sleeping arrangement, one sleeper", "Profile", _hex(wire.profile(0xBF, (0,) * 12))),
                ("Refill the third left zone", "Profile",
                 _hex(wire.profile(ibedflex.REFILL_MODE, (0, 0, 30, *((0,) * 9))))),
                ("Air leak test, single mattress", "Serial", _hex(wire.serial(wire.LEAK_TEST, b"\0"))),
                ("Air leak test, two sides", "Serial", _hex(wire.serial(wire.LEAK_TEST, b"\1"))),
            ),
        ),
        _table(
            ("Refill a zone set to", *(f"`{name}` below" for name in ("NGmatt", "NGM-LC"))),
            (
                (label, *(f"{ibedflex.MODELS[name].refill[i]} mbar" for name in ("NGmatt", "NGM-LC")))
                for i, label in enumerate(names[2:])
            ),
        ),
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "aireloom-adapt-profiles", profiles),
    (GUIDE, "aireloom-adapt-transports", transports),
    (GUIDE, "aireloom-adapt-commands", commands),
    (GUIDE, "aireloom-adapt-timing", timing),
    (GUIDE, "ibedflex-types", ibedflex_types),
)
