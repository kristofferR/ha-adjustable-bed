"""Generate the Zinus app's two transport and command references."""

from functools import partial

from custom_components.adjustable_bed.codec.zinus_p2 import TIMER_REPLIES
from custom_components.adjustable_bed.profiles import zinus as app

from ._common import Block, _block, _hex, _table

_P1 = "docs/beds/suta.md"
_P2 = "docs/beds/zinus.md"


def _transport(model: str) -> str:
    profile = app.PROFILES[model]
    return _block(_table(
        ("Service UUID", "Write mode", "Subscription"),
        ((f"`{profile.service}`",
          "With response" if profile.response else "Without response",
          f"Notify or indicate after {profile.notify_delay:g} s"
          if profile.notify_delay else "Notify or indicate"),),
    ))


def _name(key: str) -> str:
    return (key.replace("head_", "head_tilt_") if key in {"head_up", "head_down"} else key
            ).replace("feet_", "lumbar_").replace("pilates", "yoga").replace("_", " ").capitalize()


def _p1_commands() -> str:
    profile = app.PROFILES[app.M666]
    rows = []
    for key, frame in profile.commands.items():
        timing = "Once"
        if key == "stop":
            timing = f"{app.M666_RELEASE_COUNT} × {app.BURST_MS} ms"
        elif key.startswith("light_"):
            timing = f"{app.M666_LIGHT_COUNT} × {app.BURST_MS} ms"
        elif key in app.P1_COMMANDS and key.endswith(("_up", "_down")):
            timing = f"Tap once or hold every {app.REFRESH_MS} ms, up to {app.MAX_REFRESHES} writes"
        rows.append((_name(key), _hex(frame), timing))

    for zone in ("HEAD", "FOOT"):
        rows.extend(
            (f"{zone.capitalize()} massage {label}",
             _hex(app.massage_frame(zone, timer=True, code=code)),
             f"{app.M666_TIMER_COUNT} × {app.BURST_MS} ms")
            for label, code in zip(("off", "1", "2", "3"), app.TIMER_CODES, strict=True)
        )
        rows.extend(
            (f"{zone.capitalize()} massage mode {index}",
             _hex(app.massage_frame(zone, timer=False, code=code)),
             f"Once after {app.REFRESH_MS} ms" if zone == "FOOT" else "Once")
            for index, code in enumerate(app.LEVEL_CODES)
        )
    return _block(_table(("Control", "Frame", "Timing"), rows))


def _p2_commands() -> str:
    return _block(_table(
        ("Control", "Frame"),
        ((_name(key), _hex(frame)) for key, frame in app.PROFILES[app.B800].commands.items()),
    ))


def _p2_notifications() -> str:
    return _block(_table(
        ("Complete notification", "Timer label"),
        ((_hex(frame), label) for frame, label in TIMER_REPLIES.items()),
    ))


BLOCKS: list[Block] = [
    (_P1, "zinus-p1-transport", partial(_transport, app.M666)),
    (_P1, "zinus-p1-commands", _p1_commands),
    (_P2, "zinus-p2-transport", partial(_transport, app.B800)),
    (_P2, "zinus-p2-commands", _p2_commands),
    (_P2, "zinus-p2-notifications", _p2_notifications),
]
