"""Render the Sleep Assist Pro selector, BLE roles and wire tables."""

from custom_components.adjustable_bed.codec import sleep_assist_pro as codec
from custom_components.adjustable_bed.codec import sleep_assistant
from custom_components.adjustable_bed.profiles import sleep_assist_pro as app
from custom_components.adjustable_bed.profiles.sleep_assist_pro_catalog import (
    ONLINE_MODELS,
    PICKER_CHOICES,
)

from ._common import _block, _hex, _table

GUIDE = "docs/beds/sleep-assist-pro.md"
IDS: dict[codec.Route, str] = {
    "p1": "BASE-I4.demo",
    "p2": "KSBT012345678901",
    "p3": "KSBT012345678",
    "p4": "KSWF012345678901",
    "p5": "KSPSBED_TEST",
}


def transports() -> str:
    return _block(
        _table(
            ("Route", "Service", "Write", "Receive", "Subscription"),
            (
                (
                    route.upper(),
                    gatt.service_uuid,
                    gatt.write_uuid,
                    gatt.notify_uuid,
                    "Indicate" if route == "p4" else "Notify (1.2.0), indicate (1.1.3)" if route == "p5" else "Notify",
                )
                for route, transports in app.TRANSPORTS.items()
                for gatt in transports
            ),
        )
    )


def controls() -> str:
    return _block(
        _table(
            ("Action", "Key", "Routes"),
            (
                (
                    action.replace("_", " "),
                    f"`{word:08x}`",
                    "P4"
                    if action in ("bed_up", "bed_down")
                    else "P1, P2, P4, P5"
                    if action == "sleep_routine"
                    else "P4, P5"
                    if action in ("bed_in", "bed_out")
                    else "P1–P5",
                )
                for action, word in app.WORDS.items()
            ),
        )
    )


def frames() -> str:
    return _block(
        _table(
            ("Route", "Head up", "Held movement follow-up"),
            (
                (
                    route.upper(),
                    _hex(codec.key(route, app.WORDS["head_up"], device, epoch_seconds=1700000000)),
                    _hex(codec.release(route, device, epoch_seconds=1700000000)),
                )
                for route, device in IDS.items()
            ),
        )
    )


def models() -> str:
    return _block(
        _table(
            ("Model", "Movement", "Preset buttons", "Massage", "Under-bed light"),
            (
                (
                    model.name,
                    ", ".join(
                        label for axis, label in {
                            "head": "Head", "feet": "foot", "side_b": "second head", "lumbar": "lumbar",
                        }.items() if axis in model.controls
                    ),
                    ", ".join(
                        label for action, label in {
                            "flat": "Flat", "zero_g": "Zero gravity", **app.PRESETS,
                            "demonstration": "Demonstration",
                        }.items() if action in model.controls
                    ),
                    "Head, foot and timer" if model.controls >= app.MASSAGE_ZONES else "—",
                    "Yes" if model.light else "—",
                )
                for model in app.MODELS.values()
            ),
        )
    )


def recording() -> str:
    return _block(_table(
        ("Action", "ASCII frame"),
        (
            ("Read recording mode", f"`{sleep_assistant.storage_query().decode()}`"),
            ("Enable recording for all sleepers", f"`{sleep_assistant.storage(1).decode()}`"),
            ("Turn recording off", f"`{sleep_assistant.storage(0).decode()}`"),
        ),
    ))


def picker_catalog() -> str:
    return _block(_table(
        ("Model ID", "Model", "1.2.0 receivers", "1.1.3 receivers"),
        (
            (
                key, model.name.replace("|", r"\|"),
                ", ".join(route.upper() for route in PICKER_CHOICES[f"1.2.0:{key}"].routes),
                ", ".join(route.upper() for route in old.routes) if (
                    old := PICKER_CHOICES.get(f"1.1.3:{key}")
                ) else "—",
            )
            for key, model in ONLINE_MODELS.items()
        ),
    ))


BLOCKS = [
    (GUIDE, "sleep-assist-pro-models", models),
    (GUIDE, "sleep-assist-pro-picker", picker_catalog),
    (GUIDE, "sleep-assist-pro-transports", transports),
    (GUIDE, "sleep-assist-pro-controls", controls),
    (GUIDE, "sleep-assist-pro-frames", frames),
    (GUIDE, "sleep-assist-pro-recording", recording),
]
