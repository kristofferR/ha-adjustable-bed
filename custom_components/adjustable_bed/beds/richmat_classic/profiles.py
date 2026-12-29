"""Package-local catalogs for the older Richmat apps, Luuna Rise and Power Cool.

Each app's catalog is ``data/<app>.json.gz``, generated outside this
repository from its accepted APK Protocol Audit report; no generator is checked in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Final

from ...catalog_json import Node, load
from ...profiles import axisdrive, dreamlab, richmat_blbm, richmat_page_apps, svenson, tss_remote
from ...profiles.richmat_early import APPS as EARLY_APPS
from ...profiles.richmat_page_apps import APPS as PAGE_APPS
from ...profiles.richmat_resource_apps import APPS as RESOURCE_APPS
from ..richmat.labels import REUSED_CODES, key_code

DATA_DIR: Final = Path(__file__).with_name("data")

# Entity keys and held controls start with KEY_PREFIX; 4.4 shipped them under
# LEGACY_KEY_PREFIX, which the schema 5.4 migration and hold_control still read.
KEY_PREFIX: Final = "richmat_classic_"
LEGACY_KEY_PREFIX: Final = "cluster018_"
# 4.4 also prefixed each app's stored state slot key (``app:layout``).
LEGACY_APP_STATE_KEY_PREFIX: Final = "cluster018:"

APP_NAMES = {
    richmat_blbm.APP: richmat_blbm.NAME,
    "baseremote": "Base Remote",
    "maxprime": "Maxprime",
    svenson.APP: svenson.NAME,
    "homezone": "Home Zone Adjustable",
    "innova2": "Innova Control",
    "avocadoecobase": "Avocado Eco Base",
    "coastersleep": "CoasterSleep",
    "fortywinks": "Forty Winks",
    "milemont": "Milemont",
    "superior": "Superior",
    "dynasty": "Dynasty DM9000",
    "sleepfunction": "SleepFunction Bed Control",
    "luunarise2": "Luuna Rise",
    "powercool": "Power Cool Sleep System",
    "lp2": "L&P Adjustable Base",
    "bedsmart": "BedSmart / X-Series",
    "jerome2": "Jerome's power base",
    axisdrive.APP: axisdrive.NAME,
    dreamlab.APP: dreamlab.NAME,
    tss_remote.APP: tss_remote.NAME,
    **{app: profile.name for app, profile in RESOURCE_APPS.items()},
    **{app: profile.name for app, profile in EARLY_APPS.items()},
    **{app: profile.name for app, profile in PAGE_APPS.items()},
}

RISE_APPS: Final = frozenset({"luunarise2", "powercool"})


def current_control_name(control: str) -> str:
    """Return a held control's current name, accepting the name 4.4 shipped."""
    if control.startswith(LEGACY_KEY_PREFIX):
        return KEY_PREFIX + control.removeprefix(LEGACY_KEY_PREFIX)
    return control


@dataclass(frozen=True, slots=True)
class Control:
    """One exact XML node and its actually initialized getter fields."""

    node: int
    status: int
    threshold_ms: int
    tag: str | None
    view_id: str
    rich_button: bool
    show_type: int
    extra: str | None
    short: str | None
    short_old: str | None
    long: str | None
    visibility: str
    alarm_clock: str | None
    modes: tuple[int, ...]
    tv_mem: bool
    select_view: bool
    mem_special: bool
    select_special: bool
    hold_affected: bool
    resource_keys: dict[str, str]
    ancestor_visibility: tuple[str, ...]
    excluded_short: bool = False
    excluded_long: bool = False
    # The app's own names of a key that ``REUSED_CODES`` corrects.
    app_resource_keys: dict[str, str] | None = None
    # The long press of a one-byte connection, where it differs.
    long_old: str | None = None
    # Repeated while held on a one-byte connection, and sent once on a framed one.
    one_byte_hold: bool = False

    @property
    def label(self) -> str:
        value = self.resource_keys.get("press_short") or self.resource_keys.get("press_long")
        if value:
            return value.removeprefix("@string/").replace("_", " ")
        return self.view_id or f"Control {self.node}"


    def code(self, *, long: bool = False) -> int | None:
        """The code of the key's tap or long press, whichever operand the connection sends."""

        def operand(value: str | None) -> int | None:
            return int(value, 16) if value and re.fullmatch(r"[0-9A-F]{2}", value) else None

        if long:
            return operand(self.long)
        return key_code(operand(self.short or self.short_old), operand(self.short_old))


@dataclass(frozen=True, slots=True)
class Model:
    """One layout: its controls, operating modes, app views and name aliases."""

    controls: tuple[Control, ...]
    modes: tuple[int, ...]
    views: tuple[str, ...]
    aliases: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class Catalog:
    """One app's layouts and its alarm opcodes."""

    models: dict[str, Model]
    alarm_allowlist: dict[str, str]


# The catalog's control columns, in order.
_COLUMNS = (
    "node", "status", "threshold_ms", "tag", "view_id", "rich_button", "show_type", "extra",
    "short", "short_old", "long", "visibility", "alarm_clock", "modes", "tvMem", "selectView",
    "mem_special", "select_special", "hold_affected", "resource_keys", "ancestor_visibility",
)


def _control(node: Node, *, scoped: bool = False) -> Control:
    cells = node.row(len(_COLUMNS) + (2 if scoped else 0))
    return Control(
        node=cells[0].integer(),
        status=cells[1].integer(),
        threshold_ms=cells[2].integer(),
        tag=cells[3].optional_text(),
        view_id=cells[4].text(),
        rich_button=cells[5].flag(),
        show_type=cells[6].integer(),
        extra=cells[7].optional_text(),
        short=cells[8].optional_text(),
        short_old=cells[9].optional_text(),
        long=cells[10].optional_text(),
        visibility=cells[11].text(),
        alarm_clock=cells[12].optional_text(),
        modes=tuple(mode.integer() for mode in cells[13].items()),
        tv_mem=cells[14].flag(),
        select_view=cells[15].flag(),
        mem_special=cells[16].flag(),
        select_special=cells[17].flag(),
        hold_affected=cells[18].flag(),
        resource_keys={key: value.text() for key, value in cells[19].entries().items()},
        ancestor_visibility=tuple(value.text() for value in cells[20].items()),
        excluded_short=cells[21].flag() if scoped else False,
        excluded_long=cells[22].flag() if scoped else False,
    )


def _name_as_drawn(control: Control, layout: str) -> Control:
    """Correct the resource name of a key whose single-byte code the remote reuses."""
    reused, code = REUSED_CODES.get(layout), control.short_old or control.short
    if reused is None or code is None or (drawn := reused.get(int(code, 16))) is None:
        return control
    keys = control.resource_keys
    named = keys.get("press_short_old") or keys["press_short"]
    return replace(
        control,
        resource_keys={key: "@string/" + drawn if name == named else name for key, name in keys.items()},
        app_resource_keys=keys,
    )


def _model(node: Node, layout: str, *, scoped: bool = False) -> Model:
    data = node.record("controls", "modes", "views", "aliases")
    aliases = (alias.record("from", "to") for alias in data["aliases"].items())
    return Model(
        controls=tuple(
            _name_as_drawn(_control(row, scoped=scoped), layout) for row in data["controls"].items()
        ),
        modes=tuple(mode.integer() for mode in data["modes"].items()),
        views=tuple(view.text() for view in data["views"].items()),
        aliases=tuple((alias["from"].text(), alias["to"].text()) for alias in aliases),
    )


_PRESS_STATUS: Final[dict[richmat_page_apps.Press, int]] = {"hold": 1, "tap": 2, "long": 3}
# A speech command's control number is this plus its code.
VOICE_NODE: Final = 0x1000


def _page_control(key: richmat_page_apps.Key) -> Control:
    return Control(
        node=key.node,
        status=_PRESS_STATUS[key.press],
        threshold_ms=3000,
        tag=None,
        view_id="",
        rich_button=True,
        show_type=0,
        extra=None,
        short=None if key.code is None else f"{key.code:02X}",
        short_old=key.old,
        long=None if key.long is None else f"{key.long:02X}",
        long_old=key.old_long,
        visibility="visible",
        alarm_clock=None,
        modes=(0,),
        tv_mem=False,
        select_view=False,
        mem_special=False,
        select_special=key.armed,
        hold_affected=False,
        resource_keys={},
        ancestor_visibility=(),
    )


def _page_model(app: richmat_page_apps.PageApp, layout: str, shared: Model) -> Model:
    """The shared page with the keys this build draws differently, and its speech commands."""
    own, without = app.keys(layout)
    keys = {key.node: _page_control(key) for key in own}
    keys_armed = {key.node: key.armed for key in own}
    controls = [
        # A remote's MEM key works on the keys at these places, whatever they send. ``_ALARMS``
        # already holds the pages whose alarm keys differ.
        replace(
            keys.pop(control.node),
            mem_special=control.mem_special and not keys_armed[control.node],
            tv_mem=control.tv_mem,
            alarm_clock=control.alarm_clock,
        )
        if control.node in keys
        else control
        for control in shared.controls
        if control.node not in without
    ]
    controls.extend(keys.values())
    if app.voice and layout in richmat_page_apps.VOICE_LAYOUTS:
        shown = {control.short for control in controls}
        controls.extend(
            _page_control(richmat_page_apps.Key(VOICE_NODE + code, "hold" if held else "tap", code))
            for code, held in richmat_page_apps.VOICE_KEYS.items()
            if f"{code:02X}" not in shown
        )
    if held := app.one_byte_held(layout):
        controls = [replace(c, one_byte_hold=c.node in held) for c in controls]
    return replace(shared, controls=tuple(controls))


@lru_cache(maxsize=len(APP_NAMES))
def load_catalog(app: str) -> Catalog:
    """Load and validate on an executor before constructing a controller."""
    if app not in APP_NAMES:
        raise ValueError("Choose a supported app")
    if (page_app := PAGE_APPS.get(app)) is not None:
        shared, pages = load_catalog(richmat_page_apps.CATALOG), dict[str, Model]()
        if not shared.models.keys() >= set(page_app.layouts):
            pages |= load_catalog(richmat_page_apps.NEWER_CATALOG).models
        pages |= shared.models
        return replace(
            shared,
            models={
                layout: _page_model(
                    page_app,
                    layout,
                    pages.get(page_app.page(layout))
                    or Model(controls=(), modes=page_app.modes(layout), views=(), aliases=()),
                )
                for layout in page_app.layouts
            },
        )
    data = load(DATA_DIR, "resource_apps" if app in RESOURCE_APPS else app).record("models", "fields", "alarm_allowlist")
    scoped = app in RISE_APPS or app in ("bedsmart", "baseremote", dreamlab.APP, tss_remote.APP, "maxprime", "homezone", "innova2")
    columns = _COLUMNS + (("excluded_short", "excluded_long") if scoped else ())
    if tuple(column.text() for column in data["fields"].items()) != columns:
        data["fields"].fail(f"the control columns {_COLUMNS}")
    catalog = Catalog(
        models={layout: _model(model, layout, scoped=scoped) for layout, model in data["models"].entries().items()},
        alarm_allowlist={
            key: value.text() for key, value in data["alarm_allowlist"].entries().items()
        },
    )
    if app in RESOURCE_APPS:
        profile = RESOURCE_APPS[app]
        return replace(catalog, models={
            layout: replace(model, controls=tuple(
                replace(c, excluded_short=True, excluded_long=True)
                if layout in profile.excluded_layouts
                else c for c in model.controls
            )) for layout, model in catalog.models.items()
        })
    return catalog


def controls(app: str, layout: str) -> tuple[Control, ...]:
    model = load_catalog(app).models.get(layout)
    if model is None:
        raise ValueError("This layout is absent from the selected app")
    return model.controls


def resolve_layout(app: str, value: str, *, from_name: bool = False, russian: bool = False) -> str:
    """Exact alias precedence and four-character manual/QR selection."""
    catalog = load_catalog(app).models
    aliases = {
        source.upper(): target.upper()
        for model in catalog.values() for source, target in model.aliases
    }
    name = value.upper() if from_name else value.strip().upper()
    if from_name:
        selected = next((aliases[name[:n]] for n in (9, 8, 7, 6, 5, 4) if name[:n] in aliases and len(name) >= n), None)
        if selected is None and len(name) == 10:
            selected = aliases.get(name)
        selected = selected or name[:4]
    else:
        if len(name) != 4:
            raise ValueError("A manual/QR layout must contain exactly four characters")
        selected = aliases.get(name, name)
    if russian and selected == "OTRM":
        selected = "O0RM"
    if selected not in catalog:
        raise ValueError("The selected app has no matching layout")
    return selected
