"""The numbered keys and timing on GM Bed Control 3.0.2 remotes."""

from custom_components.adjustable_bed.const import BED_TYPE_GMMOTORS_302
from custom_components.adjustable_bed.profiles import gmmotors_302 as app
from scripts.codec_docs._common import _block, _hex, _table


def _write(token: str, raw: bool) -> str:
    return _hex(app.frame(token, raw=raw)) if token or not raw else "Empty"


def _gesture(key: app.Key, release: str, raw: bool) -> str:
    if not raw and key.raw_only:
        return "Unavailable"
    down = " / ".join(_write(token, raw) for token in key.tokens)
    if key.mode == "prefix":
        down = _write("m", raw) + " then " + down
    if key.mode == "memory":
        return _write(key.recall, raw) + " or save " + down
    if key.mode == "double":
        return down + " twice" + (" then " + _write("n", raw) if raw else "")
    return down + " → " + _write(release, raw)


def _keys():
    for model, keys in app.LAYOUTS.items():
        slot = 0
        for number, key in enumerate(keys, 1):
            if key.mode == "memory":
                slot += 1
                label = f"Memory slot {slot}" + (f" ({key.label})" if key.label else "")
            else:
                label = key.label or "Button"
                if key.raw_only:
                    label += " (text only)"
            yield (
                model,
                str(number),
                label,
                key.mode,
                _gesture(key, app.release(model), True),
                _gesture(key, app.release(model), False),
            )


def render() -> str:
    return _block(
        f"Bed type `{BED_TYPE_GMMOTORS_302}`. Each hold repeats the down write every "
        f"{app.POLL_MS} ms plus write time. On memory buttons poll {app.STORE_POLL - 1} "
        f"suppresses recall and poll {app.STORE_POLL} stores. Memory gestures finish with "
        f"{_write('n', True)} on text receivers only.",
        _table(
            ("Receiver or event", "Write or report"),
            (
                ("Framed subscription ready", _hex(app.READY)),
                ("Framed service recovery", _hex(app.RECOVER)),
                ("Clear alarm on a framed receiver", " then ".join(map(_hex, app.CLEAR))),
                ("Receiver status 5", _hex(app.STATUS)),
                *(
                    ("Alarm set" if enabled else "Alarm cleared", _hex(frame))
                    for frame, enabled in app.ALARM.items()
                ),
            ),
        ),
        _table(
            ("Selector", "Remote choices"),
            ((name, ", ".join(options)) for name, options in app.CHILDREN.items()),
        ),
        _table(
            ("TE00 recording step", "Text", "Framed"),
            (
                (f"`{step}`", _write(token, True), _write(token, False))
                for step, token in app.PLAYBACK.items()
            ),
        ),
        _table(("Remote", "Key", "Control", "Gesture", "Text", "Framed"), _keys()),
    )
