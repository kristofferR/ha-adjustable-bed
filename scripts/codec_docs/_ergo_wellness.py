"""Ergo Wellness command and timing tables from the Keeson JSON profile."""

from custom_components.adjustable_bed.codec.keeson import TRANSPORTS
from custom_components.adjustable_bed.profiles import ergo_wellness as app
from scripts.codec_docs._common import _block, _table


def render_commands() -> str:
    return _block(
        _table(
            ("Control", "Execution", "UTF-8 JSON example (`dvid` is `D`)"),
            (
                (
                    action.replace("_", " ").capitalize(),
                    timing,
                    f"`{app.remote_frame(action, 'D').decode()}`",
                )
                for actions, timing in (
                    (app.HELD, "Held"),
                    (app.CLICK, "Single write"),
                    (app.TIMED_MODES, "Timed mode start"),
                    (("release",), "Hold release"),
                )
                for action in actions
            ),
        ),
        _table(
            ("Maintenance", "UTF-8 JSON example"),
            (("Run bed self-check", f"`{app.self_check_frame('D').decode()}`"),),
        ),
        _table(
            ("Setting", "Range", "UTF-8 JSON example"),
            (
                (
                    "Under-bed light brightness",
                    "0–100%",
                    f"`{app.brightness_frame(50, 'D').decode()}`",
                ),
                (
                    "Massage duration",
                    f"1–{app.DURATIONS['massage'][2]} min",
                    f"`{app.duration_frame('massage', 15, 'D').decode()}`",
                ),
                (
                    "Motion light duration",
                    f"1–{app.DURATIONS['motion_light'][2]} min",
                    f"`{app.duration_frame('motion_light', 15, 'D').decode()}`",
                ),
            ),
        ),
    )


def render_timing() -> str:
    transport = TRANSPORTS["json"]
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", transport.service_uuid),
                ("Write", transport.write_uuid),
                ("Indicate", transport.notify_uuid),
            ),
        ),
        _table(
            ("Operation", "Value"),
            (
                ("Post-connect wait", f"{app.CONNECT_WAIT * 1000:g} ms"),
                ("App MTU request", str(app.APP_MTU)),
                ("App split threshold", f"{app.APP_SPLIT_BYTES} bytes"),
                ("Indication ready wait", f"{app.INDICATION_WAIT * 1000:g} ms"),
                ("Held command", f"Immediate, then {app.HOLD_MS} ms after each completed write"),
                ("Tap in Home Assistant", f"{app.TAP_MS} ms held command"),
                (
                    "Held command release",
                    "One zero-key write after the last submitted refresh finishes",
                ),
            ),
        ),
    )


BLOCKS = [
    ("docs/beds/keeson.md", "ergo-wellness-controls", render_commands),
    ("docs/beds/keeson.md", "ergo-wellness-timing", render_timing),
]
