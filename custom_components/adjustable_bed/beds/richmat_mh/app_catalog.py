"""Typed app-local catalogs for the accepted Nisco and MLILY Supreme scopes."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ...catalog_json import Node, load
from ...profiles import fafacasa, posh_lavish, rmbed
from ...profiles.richmat_mh_apps import APPS, models
from .controller import Control, Features, Model


@dataclass(frozen=True, slots=True)
class Surface:
    model: Model
    mode_groups: dict[str, tuple[str, ...]]
    aliases: tuple[tuple[int, int, str], ...]
    speech: tuple[tuple[int, int], ...]
    remote_long: tuple[int, ...]
    # The page a version 2 receiver opens, where the app has one of its own.
    extended: Features | None = None
    extended_speech: tuple[tuple[int, int], ...] = ()


def _control(node: Node) -> Control:
    route, kind, area, group, label, code, interval = node.row(7)
    return Control(
        route.text(), kind.text(), area.text(), group.text(), label.text(),
        code.integer(), interval.integer(),
    )


def _features(node: Node) -> Features:
    (led, button_led, aroma, snore, music, sleep, sleep_type, speech, set_lock,
     light_lock, new_alarm, alarm, snore_list, alarm_call, angles, intensity,
     motor_modes, call) = node.row(18)
    alarm_rows = []
    for item in alarm_call.items():
        name, code = item.row(2)
        alarm_rows.append((name.optional_text(), code.integer()))
    angle_rows = []
    for item in angles.items():
        bits, name, low, high, offset = item.row(5)
        angle_rows.append((bits.integer(), name.text(), low.integer(), high.integer(), offset.integer()))
    intensity_rows = []
    for item in intensity.items():
        zone, name, low, high = item.row(4)
        intensity_rows.append((zone.text(), name.optional_text(), low.integer(), high.integer()))
    return Features(
        led.flag(), button_led.flag(), aroma.flag(), snore.flag(), music.flag(),
        sleep.flag(), sleep_type.optional_text(), speech.flag(), set_lock.flag(),
        light_lock.flag(), new_alarm.flag(), tuple(v.integer() for v in alarm.items()),
        tuple(v.integer() for v in snore_list.items()), tuple(alarm_rows),
        tuple(angle_rows), tuple(intensity_rows), tuple(v.text() for v in motor_modes.items()),
        call.flag(),
    )


def _posh_surfaces() -> dict[str, Surface]:
    result = {}
    for model_id, layout in posh_lavish.LAYOUTS.items():
        features = Features(
            led=False, btn_led=False, aroma=False, snore=False, music=False, sleep=False,
            sleep_type=None, speech=False, smart_set_lock=False, smart_light_lock=False,
            new_alarm=False, alarm=tuple(posh_lavish.CONTROLS[key][4] for key in layout.alarm),
            snore_list=(), alarm_call=(), angles=(), intensity=(), motor_modes=(), call=False,
        )
        model = Model(
            posh_lavish.APP, model_id,
            tuple(Control("L", *posh_lavish.CONTROLS[key]) for key in layout.controls),
            features,
        )
        mode_groups: dict[str, tuple[str, ...]] = (
            {"GROUP_SPLIT": ("Mode1", "Mode2", "Mode3")}
            if model_id == "a7rm_split"
            else {"SINGLE": ("Mode1",)}
        )
        result[model_id] = Surface(model, mode_groups, (), (), ())
    return result


def _pairs(node: Node) -> tuple[tuple[int, int], ...]:
    rows = []
    for item in node.items():
        source, target = item.row(2)
        rows.append((source.integer(), target.integer()))
    return tuple(rows)


def _rmbed_surfaces(app: str) -> dict[str, Surface]:
    """The table both builds share, then the layouts only this one draws its own way."""
    root = load(Path(__file__).with_name("data"), "rmbed").record("layouts", "models")
    rows = root["layouts"].items()
    sections = root["models"].record("shared", *rmbed.BUILDS)
    result = {}
    for section in (sections["shared"], sections[app]):
        for model, index in section.entries().items():
            record = rows[index.integer()].record(
                "controls", "features", "extended", "modes", "speech", "extended_speech"
            )
            controls = tuple(_control(item) for item in record["controls"].items())
            result[model] = Surface(
                Model(app, model, controls, _features(record["features"])),
                {"SINGLE": tuple(mode.text() for mode in record["modes"].items())},
                (),
                _pairs(record["speech"]),
                (),
                _features(record["extended"]) if record["extended"].value is not None else None,
                _pairs(record["extended_speech"]),
            )
    return result


def _fafacasa_surfaces() -> dict[str, Surface]:
    """MLILY Supreme's button pages with this app's differences, and only the pages it has."""
    shared = _surfaces(fafacasa.TABLE)
    keys = {c.code: c for s in shared.values() for c in s.model.controls if c.route == "L"}
    # A lone arrow of the shared table is one of a pair here.
    keys |= {
        c.code: c
        for s in shared.values()
        for c in s.model.controls
        if c.route == "L" and c.kind in ("up", "down")
    }
    plain = Features(
        led=False, btn_led=False, aroma=False, snore=False, music=False, sleep=False,
        sleep_type=None, speech=False, smart_set_lock=False, smart_light_lock=False,
        new_alarm=False, alarm=(), snore_list=(), alarm_call=(), angles=(), intensity=(),
        motor_modes=(), call=False,
    )
    result = {}
    for model in models(fafacasa.APP):
        base = shared[model].model
        labels = fafacasa.UZRM_LABELS if model == fafacasa.AIR_MATTRESS else fafacasa.LABELS
        controls = [
            keys[c.code] if c.kind == "press" and c.keep_ms else c
            for c in base.controls
            if c.route == "L" and c.code not in fafacasa.REMOVED.get(model, ())
        ]
        for code in fafacasa.ADDED.get(model, ()):
            # A second arrow goes beside the first, any other key last.
            group = [i for i, c in enumerate(controls) if c.group == keys[code].group]
            controls.insert(group[-1] + 1 if group else len(controls), keys[code])
        result[model] = Surface(
            Model(
                fafacasa.APP,
                model,
                tuple(
                    c._replace(
                        keep_ms=fafacasa.HOLD_REFRESH_MS
                        if c.kind in ("up", "down") or c.code in fafacasa.HELD
                        else 0,
                        label=labels.get(c.code, c.label),
                    )
                    for c in controls
                ),
                plain._replace(
                    led=model == fafacasa.COLOUR_LIGHT,
                    aroma=model in fafacasa.AROMA,
                    alarm=fafacasa.UZRM_ALARM
                    if model == fafacasa.AIR_MATTRESS
                    else base.features.alarm,
                ),
            ),
            {"SINGLE": ()},
            (),
            (),
            (),
        )
    return result


@cache
def _surfaces(app: str) -> dict[str, Surface]:
    """Load off the HA event loop, only for the explicitly selected app."""
    if app not in APPS:
        raise ValueError("Choose the app that owns this receiver")
    if app == posh_lavish.APP:
        return _posh_surfaces()
    if app in rmbed.BUILDS:
        return _rmbed_surfaces(app)
    if app == fafacasa.APP:
        return _fafacasa_surfaces()
    result = {}
    for model, node in load(Path(__file__).with_name("data"), app).entries().items():
        record = node.record("controls", "features", "mode_groups", "aliases", "speech", "remote_long")
        groups = {
            group: tuple(value.text() for value in values.items())
            for group, values in record["mode_groups"].entries().items()
        }
        parsed = Model(
            app, model, tuple(_control(item) for item in record["controls"].items()),
            _features(record["features"]),
        )
        aliases = []
        for item in record["aliases"].items():
            target, source, label = item.row(3)
            aliases.append((target.integer(), source.integer(), label.text()))
        result[model] = Surface(
            parsed, groups, tuple(aliases), _pairs(record["speech"]),
            tuple(value.integer() for value in record["remote_long"].items()),
        )
    return result


@cache
def catalog(app: str) -> dict[str, Model]:
    return {name: surface.model for name, surface in _surfaces(app).items()}


def details(app: str, model: str) -> Surface:
    return _surfaces(app)[model.removesuffix("_mattress")]


def mode_groups(app: str, model: str) -> dict[str, tuple[str, ...]]:
    return details(app, model).mode_groups


def load_model(app: str, model_id: str) -> Model | None:
    base = model_id.removesuffix("_mattress")
    if base not in models(app) or (base != model_id and not APPS[app].normal_mattress):
        return None
    model = catalog(app).get(base)
    if model is None:
        return None
    return Model(app, model_id, model.controls, model.features)
