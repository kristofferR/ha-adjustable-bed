"""Eight Richmat remotes and the NEB300 run fans with codes that are massage elsewhere.

Every app that offers one of them shows the fans, whatever the app calls the key,
and a remote with massage keeps its massage under the same codes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.catalog_buttons import catalog_button
from custom_components.adjustable_bed.beds.galaxy.catalog import PROFILE_CHOICES as GALAXY
from custom_components.adjustable_bed.beds.gmmotor.catalog import PROFILES as GMMOTOR
from custom_components.adjustable_bed.beds.goodvibe.catalog import PRODUCTS as GOODVIBE
from custom_components.adjustable_bed.beds.richmat.key_names import key_names
from custom_components.adjustable_bed.beds.richmat.labels import FAN_KEYS
from custom_components.adjustable_bed.beds.richmat_app.catalog import PRODUCTS as RICHMAT_APP
from custom_components.adjustable_bed.beds.richmat_classic.profiles import APP_NAMES, load_catalog
from custom_components.adjustable_bed.beds.richmat_mh.controller import load_model
from custom_components.adjustable_bed.beds.rmcontrol.profiles import RICHMAT_PRODUCT_CODES
from custom_components.adjustable_bed.profiles import (
    dorsal,
    enso2,
    mlily_classic,
    richmat_early,
    richmat_remote_apps,
    smart_base,
    svenson,
)
from custom_components.adjustable_bed.profiles.mlily import catalog as mlily_catalog
from custom_components.adjustable_bed.profiles.richmat_drawn_names import CORRECTED
from tests.entity_sends import entity_sends, scenario, scenario_ids

ROOT = Path(__file__).parents[1]
NAMES = json.loads((ROOT / "custom_components/adjustable_bed/strings.json").read_text())["entity"]
# Two remotes that send the same codes for a massage. D0RM prints the hours of the fan remotes,
# but no app draws a fan on it.
MASSAGE_REMOTES = ("A0RM", "D0RM")
MASSAGE_CODES = frozenset({0x48, 0x4C, 0x4E, 0x5E, 0x5F, 0x61, 0x63})
_NAMED_BY_BED = {
    const.BED_TYPE_RICHMAT_REVIVE, const.BED_TYPE_RICHMAT_BEST_MATTRESS,
    const.BED_TYPE_RICHMAT_BLVD_HOME, const.BED_TYPE_RICHMAT_HARMONY,
}
WILINKE, NORDIC = "richmat_classic_apps", "richmat_classic_apps_nordic"


@dataclass(frozen=True, slots=True)
class App:
    """One app: the setup that picks a remote, and its layouts on a framed and a Nordic bed."""

    name: str
    base: Any
    # The remotes it offers; a mapping gives the variant that selects each.
    remotes: Collection[str] | Mapping[str, Any]
    # Where the setup stores the remote.
    field: str
    links: tuple[str, str] = (WILINKE, NORDIC)

    def setup(self, remote: str, link: int) -> Any:
        data, changes = dict(self.base.entry_data), {}
        if self.field == "selector":
            assert isinstance(self.remotes, Mapping)
            changes["protocol_variant"] = self.remotes[remote]
        elif self.field == "variant":
            changes["protocol_variant"] = remote
            data |= {"protocol_variant": remote, "ble_device_name": remote}
        elif self.field == "model":
            # Four apps of this family go by the Bluetooth name alone.
            if self.name not in _NAMED_BY_BED:
                changes["protocol_variant"] = f"model_{remote.lower()}"
            data |= {"ble_device_name": f"{remote}123456", "capabilities": {"richmat_mh": {
                "app": const.RICHMAT_MH_APPS[self.name], "model": remote.lower(),
                "transmit_mode": 0, "group_type": None,
            }}}
        else:
            data[self.field] = remote
        if self.name == "svenson":
            changes["factory_kwargs"] = {"device_name": remote}
        # The receivers that check the name in a fresh advertisement.
        changes["advertisement_hex"] = (b"\x05\x09" + remote.encode()).hex()
        writer = {}
        if self.links[link] == "rmcontrol:n1":
            source = scenario("sleepmor:MMRM:n1")
            writer = {"properties": source.properties, "property_target": source.property_target}
        return replace(
            self.base, entry_data=data, layout_id=self.links[link], receiver_options={},
            **{"properties": None, "property_target": None, **writer}, **changes,
        )


def apps() -> Iterator[App]:
    corrected = sorted({key[:4] for key in CORRECTED.split()})
    classic = scenario("richmat_classic_apps:baseremote:6BRM")
    for app in APP_NAMES:
        if app != svenson.APP and app not in richmat_early.APPS:
            own = scenario_ids(f"richmat_classic_apps:{app}:")
            base = scenario(own[0]) if own else replace(classic, protocol_variant=app)
            # Genesis Control writes to the last characteristic that takes a write, so it needs a
            # receiver whose notify channel takes none, as the real ones.
            links = (
                ("richmat_genesis", "richmat_genesis_one_byte")
                if app == "genesis"
                else (WILINKE, NORDIC)
            )
            yield App(app, base, load_catalog(app).models, "product_type", links)
    yield App(
        svenson.APP, scenario("svenson:6brm-raw"), svenson.LAYOUTS, "product_type",
        ("smart_base", "dorsal:n1"),
    )
    for name, app in (
        ("smart_base", smart_base.SMART_BASE),
        ("bedtech_bed_control", smart_base.BEDTECH),
        ("richmat_easy_rest", smart_base.EASY_REST),
    ):
        remotes = {*FAN_KEYS, *MASSAGE_REMOTES, *corrected}
        layouts = [r for r in sorted(remotes) if smart_base.app_layout(app, r)]
        yield App(name, scenario(name), layouts, "product_type", ("smart_base", "dorsal:n1"))
    for name, base, remotes, field, links in (
        ("gmmotor", "gmmotor", GMMOTOR, "product_type", ("gmmotor", NORDIC)),
        ("dorsal", "dorsal:restored", dorsal.products(), "product_type", ("dorsal", "dorsal:n1")),
        ("rmcontrol", "rmcontrol:MXRN:w1", RICHMAT_PRODUCT_CODES, "rmcontrol_product",
         ("rmcontrol:w1", "rmcontrol:n1")),
        ("mlily_classic", "mlily_classic", mlily_classic.FACEPLATES, "variant",
         ("mlily_remote:w1", "mlily_remote:n1")),
        ("galaxy", "galaxy", GALAXY, "variant", ("galaxy", "galaxy_nordic")),
        ("enso2", "enso2", enso2.LAYOUT_CHOICES, "variant", ("enso2", "enso2:nordic")),
        ("richmat_app", "richmat_app", RICHMAT_APP, "variant", ("richmat_app", NORDIC)),
    ):
        yield App(name, scenario(base), remotes, field, links)
    for name, products in (("goodvibe", GOODVIBE), ("mlily", mlily_catalog().products)):
        selectors = {product.label.upper(): key for key, product in products.items()}
        yield App(name, scenario(name), selectors, "selector", (name, f"{name}_nordic"))
    generic = scenario("richmat:wilinke")
    generic = replace(generic, entry_data={**generic.entry_data, "has_massage": True})
    remotes = {"D3RM", "D9RM", "ZERM", "D0RM", *corrected}
    yield App("richmat", generic, remotes, "richmat_remote",
              ("richmat", "richmat:nordic"))
    for name, links in (
        ("nisco_base", ("rmcontrol:w1", "rmcontrol:n1")),
        *((name, ("mlily_remote:w1", "mlily_remote:n1")) for name in ("casper_base", "hush_base", "silksnow")),
    ):
        product = "NEB300" if name == "nisco_base" else "nisconeb300"
        yield App(name, scenario(name), {"NEB300": product}, "selector", links)
    for name in ("sleepmor", "longlife"):
        yield App(
            name, replace(scenario("sleepmor"), bed_type=name), richmat_remote_apps.products(name),
            "variant", ("rmcontrol:w1", "rmcontrol:n1"),
        )
    for bed_type, app in const.RICHMAT_MH_APPS.items():
        models = [
            r for r in dict.fromkeys((*FAN_KEYS, *MASSAGE_REMOTES, *corrected))
            if load_model(app, r.lower())
        ]
        base = scenario(scenario_ids(bed_type)[0])
        yield App(bed_type, base, models, "model", (base.layout_id or base.id, "ruf_richmat:multi"))


APPS = {app.name: app for app in apps()}


def _name(domain: str, entity: Any) -> str:
    text = NAMES[domain][entity.translation_key]["name"]
    return text.format(**(getattr(entity, "translation_placeholders", None) or {}))


def _section(entity: Any) -> str:
    return (entity.capability_attributes or {})["card_section"]


def _code(frame: bytes) -> int | None:
    """The key code of a bare Nordic byte or a ``6E 01`` frame."""
    if len(frame) == 1:
        return frame[0]
    return frame[3] if frame[:2] == b"\x6e\x01" else None


async def _keys(setup: Any) -> list[tuple[str, str, str, dict[str, int | None]]]:
    """Each massage or fan control: its domain, name, card section and the codes it sends."""

    def shown(domain: str, entity: Any) -> bool:
        return domain in ("button", "select", "number") and (
            _section(entity) in ("massage", "climate")
            or any(word in _name(domain, entity).lower() for word in ("massage", "fan"))
        )

    drive = await entity_sends(setup, only=shown)
    # A command a connection does not take is no frame: some apps' sliders on Nordic beds.
    first: dict[str, bytes] = {}
    for send in drive.sends:
        first.setdefault(send.source, send.payload)
    result = []
    for domain, entity in drive.entities:
        spec = getattr(entity, "_spec", None)
        key = getattr(getattr(entity, "entity_description", None), "key", None) or spec.key
        prefix = f"{domain}:{key}"
        result.append((domain, _name(domain, entity), _section(entity), {
            source.removeprefix(prefix)[1:]: _code(frame)
            for source, frame in first.items() if source.startswith((f"{prefix}:", f"{prefix}="))
        }))
    return result


@pytest.mark.parametrize("name", [n for n, app in APPS.items() if FAN_KEYS.keys() & set(app.remotes)])
def test_every_app_shows_the_fans_of_a_fan_remote(name: str) -> None:
    app, covered = APPS[name], set()
    for remote in FAN_KEYS.keys() & set(app.remotes):
        names = FAN_KEYS[remote]
        for link in (0, 1):
            where, fans = (name, remote, app.links[link]), set()
            for _domain, label, section, sent in asyncio.run(_keys(app.setup(remote, link))):
                codes = set(sent.values()) & names.keys()
                if not codes:
                    continue
                fans |= codes
                assert "fan" in label.lower() and "massage" not in label.lower(), (*where, label)
                assert section == "climate", (*where, label)
                for option, code in sent.items():
                    # A timer choice states the time the remote prints.
                    if option.endswith(" min") and code in names:
                        minutes = int(option.split()[0])
                        shown = f"{minutes // 60} hours" if minutes >= 60 else f"{minutes} minutes"
                        assert names[code] == f"Fan timer {shown}", where
            # RMControl and the Dorsal app list some of these remotes without any keys.
            if fans:
                assert {0x4C, 0x4E} <= fans, where
                covered.add(link)
    assert covered == {0, 1}


_HOURS = {"Fan timer 2 hours": 0x5F, "Fan timer 3 hours": 0x63, "Fan timer 5 hours": 0x61}
_DIRECTIONS = {"Fan mode": 0x48, "Fan clockwise": 0x49, "Fan counterclockwise": 0x4A}


@pytest.mark.parametrize(
    ("remote", "keys"),
    [
        ("D1RM", {"Fan off": 0x5E}),
        ("D9RM", {"Fan off": 0x5E}),
        ("D3RM", {"Fan off": 0x5E, **_HOURS}),
        ("J2RM", {"Fan off": 0x5E, **_DIRECTIONS, **_HOURS}),
        ("J3RM", {"Fan off": 0x5E, **_DIRECTIONS, **_HOURS}),
        ("J7RM", {"Fan off": 0x5E, **_DIRECTIONS, **_HOURS}),
        ("ZWRM", {"Fan timer or off": 0x5E, "Fan mode": 0x48, **_HOURS}),
        ("ZERM", {
            "Fan timer or off": 0x5E, "Fan mode": 0x48, "Fan timer 10 minutes": 0x5F,
            "Fan timer 20 minutes": 0x63, "Fan timer 30 minutes": 0x61,
        }),
    ],
)
def test_the_fan_keys_are_named_as_the_remote_draws_them(remote: str, keys: dict[str, int]) -> None:
    shown = asyncio.run(_keys(APPS["avocadoecobase"].setup(remote, 0)))
    assert {label: sent["press"] for _domain, label, _section, sent in shown} == {
        "Head fan": 0x4C, "Foot fan": 0x4E, **keys,
    }


@pytest.mark.parametrize(
    ("right", "names"),
    [("D3RM", ("Head fan", "Fan off")), ("ZERM", ("Head fan", "Fan off")), ("A0RM", (None, None))],
)
def test_a_pair_shows_a_fan_when_both_remotes_run_it(right: str, names: tuple[str | None, ...]) -> None:
    from custom_components.adjustable_bed.button import (
        BUTTON_DESCRIPTIONS,
        _shown_description,
        _shown_spec,
    )

    remotes = [key_names("D1RM"), key_names(right)]
    for key, name in zip(("massage_head_up", "massage_all_off"), names, strict=True):
        description = next(d for d in BUTTON_DESCRIPTIONS if d.key == key)
        assert (_shown_description(description, remotes).placeholders or {}).get("action") == name
        spec = catalog_button("node", "Massage off" if key.endswith("off") else "Massage head up", AsyncMock())
        assert spec is not None and spec.translation_key == key
        shown = _shown_spec((spec, names) for names in remotes)
        assert (shown.translation_placeholders or {}).get("action") == name


@pytest.mark.parametrize("name", [n for n, app in APPS.items() if set(MASSAGE_REMOTES) & set(app.remotes)])
def test_the_same_codes_stay_massage_on_a_remote_with_massage(name: str) -> None:
    app = APPS[name]
    for remote in set(MASSAGE_REMOTES) & set(app.remotes):
        for link in (0, 1):
            found = set()
            for _domain, label, section, sent in asyncio.run(_keys(app.setup(remote, link))):
                if codes := set(sent.values()) & MASSAGE_CODES:
                    found |= codes
                    assert "fan" not in label.lower(), (name, remote, link, label)
                    assert section == "massage", (name, remote, link, label)
            assert {0x4C, 0x4E} <= found, (name, remote, link)
