"""Render the +XP BASE controls by product and side."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import xpbase as app
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    model = app.PROFILES["FNRM"]
    common = app.PROFILES["FMRM"].controls
    commands = []

    def add(label: str, code: int, products: str = "Both", startup: str = "") -> None:
        commands.append(
            (
                label,
                products,
                _hex(model.frame(code, single=True, action=startup)),
                _hex(model.frame(code, single=False, action=startup)),
                "—" if startup else _hex(model.frame(code, single=False, side=1)),
            )
        )

    add("Initialize", 0, startup="deviceFunctionItemExitLimit")
    for key in app.PROBES:
        add("Check " + key[5:].lower(), 1, startup="deviceFunctionItem" + key)
    for key in model.controls:
        add(key.label, key.code, "Both" if key in common else "FNRM")
        if key.save is not None:
            label = (
                "Bed lock (long press)"
                if key.action == "ControlBoxLock"
                else "Save " + key.label.lower()
            )
            add(label, key.save)
    add("Release", codec.STOP)

    def pair(frames: tuple[bytes, bytes]) -> str:
        return " then ".join(map(_hex, frames))

    return _block(
        "Advertised name keywords (case sensitive) include "
        + ", ".join(f"`{word}`" for word in app.SCAN_WORDS)
        + ".",
        _table(
            ("Operation", "Timing"),
            (
                ("First movement and repeats", f"{app.TICK_MS} ms"),
                ("Long press", f"{app.LONG_MS} ms"),
                ("Clock and strip checks", f"{app.PROBE_MS} and {2 * app.PROBE_MS} ms"),
                ("Partial reply expiry", f"{app.EXPIRY_MS} ms"),
                ("Color limit", f"{round(app.COLOR_GATE_S * 1000)} ms"),
                ("Duration delay", f"{app.DURATION_DELAY_MS} ms"),
            ),
        ),
        _table(
            ("Route", "Service", "Write characteristic", "Nominal receive characteristic"),
            (
                (key.upper(), f"`{r.service_uuid}`", f"`{r.write_uuid}`", f"`{r.notify_uuid}`")
                for key in app.TRANSPORTS
                for r in (codec.TRANSPORTS[key],)
            ),
        ),
        _table(("Control", "Models", "Nordic", "W left", "W right (FNRM)"), commands),
        _table(
            ("Setting", "Frames on either route"),
            (
                ("White", _hex(codec.rgb(*app.WHITE))),
                ("Always on", _hex(codec.light_timer(255, 255))),
                *(
                    (
                        f"{p.product} default duration ({p.default_seconds // 60} min)",
                        _hex(codec.light_timer(*divmod(p.default_seconds, 256))),
                    )
                    for p in app.PROFILES.values()
                ),
                (
                    "FNRM clock at 2024-01-01 00:00 UTC",
                    pair(app.clock_frames(datetime(2024, 1, 1, tzinfo=UTC))),
                ),
                *(
                    (
                        "FNRM alarm in 300 minutes, " + key.label,
                        pair(codec.signed_countdown(300, model.alarm[key.action])),
                    )
                    for key in model.controls
                    if key.action in model.alarm
                ),
                ("Cancel FNRM alarm", pair(codec.signed_countdown(0, 0))),
            ),
        ),
    )
