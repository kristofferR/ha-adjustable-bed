"""Generated blocks of the Richmat 6E codec guide."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta, timezone

from custom_components.adjustable_bed import const as _const
from custom_components.adjustable_bed.beds.casper_base import controller as casper_bed
from custom_components.adjustable_bed.beds.eshine import controller as eshine_bed
from custom_components.adjustable_bed.beds.goodvibe import controller as goodvibe_bed
from custom_components.adjustable_bed.beds.goodvibe import protocol as goodvibe_frames
from custom_components.adjustable_bed.beds.goodvibe.catalog import ACTION_EXPANSIONS
from custom_components.adjustable_bed.beds.goodvibe.catalog import ACTIONS as GOODVIBE_ACTIONS
from custom_components.adjustable_bed.beds.hjbed import catalog as hjbed_catalog
from custom_components.adjustable_bed.beds.hjbed import controller as hjbed_bed
from custom_components.adjustable_bed.beds.hjbed import protocol as hjbed_frames
from custom_components.adjustable_bed.beds.hjbed.controller import action_label as hjbed_label
from custom_components.adjustable_bed.beds.hush_base import catalog as hush_catalog
from custom_components.adjustable_bed.beds.hush_base import controller as hush_bed
from custom_components.adjustable_bed.beds.leggett import lp_legacy as lp_legacy_bed
from custom_components.adjustable_bed.beds.leggett.lp_legacy_profiles import (
    LP_LEGACY_PROFILE_CODES,
    get_lp_legacy_profile,
)
from custom_components.adjustable_bed.beds.luniosmart.discovery import ALIASES as LUNIO_ALIASES
from custom_components.adjustable_bed.beds.luuna import controller as luuna_bed
from custom_components.adjustable_bed.beds.richmat.labels import FAN_KEYS, function_label
from custom_components.adjustable_bed.beds.richmat_classic import dynasty as dynasty_frames
from custom_components.adjustable_bed.beds.richmat_classic import protocol as classic_frames
from custom_components.adjustable_bed.beds.richmat_classic import (
    resource_protocol as resource_frames,
)
from custom_components.adjustable_bed.beds.richmat_classic import rise as rise_frames
from custom_components.adjustable_bed.beds.richmat_classic.profiles import APP_NAMES as CLASSIC_APPS
from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
from custom_components.adjustable_bed.beds.richmat_mh import controller as mh_bed
from custom_components.adjustable_bed.beds.richmat_mh import protocol as mh_frames
from custom_components.adjustable_bed.beds.richmat_mh import thomas as thomas_bed
from custom_components.adjustable_bed.beds.rmcontrol import controller as rmcontrol_bed
from custom_components.adjustable_bed.beds.rmcontrol import current as rmcontrol_2141
from custom_components.adjustable_bed.beds.rmcontrol import products_2141 as rmcontrol_products
from custom_components.adjustable_bed.beds.rmcontrol import protocol as rmcontrol_frames
from custom_components.adjustable_bed.beds.rmcontrol import protocol_2141 as rmcontrol_frames_2141
from custom_components.adjustable_bed.beds.ruf_richmat.profiles import (
    DISPLAY_NAMES as RUF_RICHMAT_APP_NAMES,
)
from custom_components.adjustable_bed.beds.ruf_richmat.profiles import legacy_command_modes
from custom_components.adjustable_bed.beds.ruf_richmat.profiles import profiles as ruf_profiles
from custom_components.adjustable_bed.beds.ruf_richmat.protocol import sleep_frame
from custom_components.adjustable_bed.beds.sonicsleep import protocol as sonic_protocol
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.codec import richmat as richmat_codec
from custom_components.adjustable_bed.profiles import (
    aeroflex,
    aeroflex_bed,
    bedflex,
    diamond_mattress,
    dreamsense,
    lp_control,
    mlily_classic,
    muuegm,
    richmat_page_apps,
    saatva,
    silksnow,
)
from custom_components.adjustable_bed.profiles import bobpowerbase as bob_profiles
from custom_components.adjustable_bed.profiles import casper as casper_profiles
from custom_components.adjustable_bed.profiles import hush as hush_profiles
from custom_components.adjustable_bed.profiles import luniosmart as lunio
from custom_components.adjustable_bed.profiles import luuna as luuna_profiles
from custom_components.adjustable_bed.profiles import majestichome as majestic
from custom_components.adjustable_bed.profiles import mlily0 as mlily156
from custom_components.adjustable_bed.profiles import mlily_remote as remote162
from custom_components.adjustable_bed.profiles import richmat as richmat_profiles
from custom_components.adjustable_bed.profiles import richmat_resource_apps as resource_profiles
from custom_components.adjustable_bed.profiles import richmat_thomas as thomas_profile
from custom_components.adjustable_bed.profiles import sonicsleep as sonic
from custom_components.adjustable_bed.profiles.aeroflex_bed_catalog import (
    layout_for as aeroflex_layout,
)
from custom_components.adjustable_bed.profiles.okimiki import WIRE as OKIMIKI
from custom_components.adjustable_bed.profiles.richmat_drawn_names import (
    CORRECTED,
    MOTORS,
    corrected_names,
)
from custom_components.adjustable_bed.profiles.richmat_legacy import profiles as legacy_profiles
from scripts.codec_docs import (
    _aminach_control,
    _bedtech_classic,
    _dorsal,
    _dreamlab,
    _fafacasa,
    _galaxy,
    _homezone,
    _motionflex,
    _muuegm,
    _okimiki,
    _richmat_blbm,
    _richmat_brand_apps,
    _richmat_early,
    _richmat_legacy,
    _richmat_mh_apps,
    _richmat_page_apps,
    _richmat_remote_apps,
    _rmbed,
    _sleepfunction,
    _tss_remote,
)
from scripts.codec_docs._awmotion import BLOCKS as AWMOTION_BLOCKS
from scripts.codec_docs._bedflex import BLOCKS as BEDFLEX_BLOCKS
from scripts.codec_docs._bedsmart import BLOCKS as BEDSMART_BLOCKS
from scripts.codec_docs._common import Block, _block, _hex, _table
from scripts.codec_docs._diamond_mattress import BLOCKS as DIAMOND_MATTRESS_BLOCKS
from scripts.codec_docs._dreamsense import BLOCKS as DREAMSENSE_BLOCKS
from scripts.codec_docs._innova_control import render as render_innova_control
from scripts.codec_docs._likimio import BLOCKS as LIKIMIO_BLOCKS
from scripts.codec_docs._lp2 import BLOCKS as LP2_BLOCKS
from scripts.codec_docs._maxprime import render_maxprime
from scripts.codec_docs._myside import BLOCKS as MYSIDE_BLOCKS
from scripts.codec_docs._ronco_motion import BLOCKS as RONCO_MOTION_BLOCKS
from scripts.codec_docs._super_colchones import BLOCKS as SUPER_COLCHONES_BLOCKS
from scripts.codec_docs._sven import BLOCKS as SVEN_BLOCKS
from scripts.codec_docs._svenson import BLOCKS as SVENSON_BLOCKS
from scripts.codec_docs._thrivesleep import BLOCKS as THRIVESLEEP_BLOCKS

GUIDE = "docs/beds/richmat.md"
# The Casper Base and Hush Base apps: their profile class and controller module.
_LIBRARY_APPS = {
    "Casper Base": (casper_profiles.PROFILES, _const.BED_TYPE_CASPER_BASE),
    "Hush Base": (hush_profiles.PROFILES, _const.BED_TYPE_HUSH_BASE),
    "Luuna +": (luuna_profiles.PROFILES, _const.BED_TYPE_LUUNA),
    "MLILY Remote": (remote162.PROFILES, _const.BED_TYPE_MLILY_REMOTE),
    "MLILY 3.1.1": (mlily156.PROFILES, _const.BED_TYPE_MLILY0),
}

_RICHMAT_NAMES = {
    "richmat_wilinke": "Richmat WiLinke",
    "richmat_nordic": "Richmat Nordic",
    "richmat_prefix55": "Richmat Prefix55",
    "richmat_prefixaa": "Richmat PrefixAA",
    "bedtech": "BedTech legacy",
    **{p.key: f"Saatva {saatva.CHOICES[key]}" for key, p in saatva.PROFILES.items()},
    bedflex.PROFILE.key: "BedFlex",
    **{
        p.key: f"Diamond Mattress {key.upper().replace('_', '-')}"
        for key, p in diamond_mattress.PROFILES.items()
    },
    **{
        profile.key: f"BedTech app {model.upper()}"
        for model, profile in richmat_profiles.BEDTECH_APP_PROFILES.items()
    },
    "leggett_wilinke": "L&P MlRM",
    lp_control.VARIANT: "LP Control (every motor, massage and light)",
    "hjbed": "HJBed",
    "richmat_app": "Richmat 4.2.0",
    richmat_profiles.GARVEE.key: "Garvee (CNRN)",
    "eshine": "Eshine",
    "galaxy": "Galaxy Bed Control",
    "goodvibe": "Good Vibe Sleep",
    "mlily": "MLILY Control",
    "majestichome": "Majestic Home",
    "okimiki": "Okimiki",
    "bobpowerbase": "Power Bob Base",
    "mlily_remote": "MLILY Remote",
    "leggett_lp_legacy": "L&P legacy app",
    **{
        profile.key: f"Richmat MH {name}"
        for profile, name in zip(
            richmat_profiles.RICHMAT_MH.values(),
            (
                *("Revive Control", "Best Mattress", "Blvd Home", "HARMONY", "Posh+ Lavish", "Idealbed", "Thomas Cole Sleep"),
                *("RUF Betten", "W.Silver", "AMERICANSTAR", "Bailey", "TX"),
                *("Nisco", "MLILY Supreme", "Bed Tech", "DoctorSleep", "RMBed", "RMSmart Bed"),
                "花花卡莎",
            ),
            strict=True,
        )
    },
    **{
        profile.key: f"Classic {CLASSIC_APPS[app]}"
        for app, profile in richmat_profiles.RICHMAT_CLASSIC.items()
    },
}
_FIXED_ROUTES = (
    *richmat_profiles.RICHMAT.values(),
    richmat_profiles.BEDTECH,
    *saatva.PROFILES.values(),
    bedflex.PROFILE,
    *diamond_mattress.PROFILES.values(),
    *richmat_profiles.BEDTECH_APP_PROFILES.values(),
    richmat_profiles.LEGGETT_WILINKE,
    lp_control.profile("pillow_head_lumbar_feet", massage=True, light=True),
)
_BUTTON_LABELS: dict[richmat_profiles.Button, str] = {
    "head_up": "Head up",
    "head_down": "Head down",
    "feet_up": "Feet up",
    "feet_down": "Feet down",
    "head_feet_up": "Head and feet up",
    "head_feet_down": "Head and feet down",
    "pillow_up": "Pillow up",
    "pillow_down": "Pillow down",
    "lumbar_up": "Lumbar up",
    "lumbar_down": "Lumbar down",
    "sleep_aid": "Sleep aid",
    "flat": "Flat",
    "zero_g": "Zero-G",
    "anti_snore": "Anti-Snore",
    "tv": "TV",
    "lounge": "Lounge",
    "save_lounge": "Save lounge",
    "light_toggle": "Light toggle",
    "light_off": "Light off",
    "massage_toggle": "Massage toggle",
    "massage_off": "Massage off",
    "massage_head": "Head massage step",
    "massage_foot": "Foot massage step",
    "massage_mode": "Massage mode step",
    "massage_head_up": "Head massage up",
    "massage_head_down": "Head massage down",
    "massage_foot_up": "Foot massage up",
    "massage_foot_down": "Foot massage down",
    "massage_intensity_up": "Massage intensity up",
    "massage_intensity_down": "Massage intensity down",
    "massage_wave": "Wave massage",
    "massage_timer_10": "Massage timer 10 min",
    "massage_timer_20": "Massage timer 20 min",
    "massage_timer_30": "Massage timer 30 min",
    "sync_on": "Controller sync on",
    "sync_off": "Controller sync off",
}


def _richmat_profiles() -> dict[str, richmat_profiles.RichmatProfile]:
    return {
        profile.key: profile
        for profile in (
            *_FIXED_ROUTES,
            richmat_profiles.HJBED,
            richmat_profiles.RICHMAT_APP,
            richmat_profiles.GARVEE,
            richmat_profiles.ESHINE,
            *richmat_profiles.RICHMAT_MH.values(),
            *richmat_profiles.RICHMAT_CLASSIC.values(),
            richmat_profiles.GALAXY,
            richmat_profiles.GOODVIBE,
            richmat_profiles.MLILY,
            majestic.catalog("FARM").wire,
            OKIMIKI,
            bob_profiles.WIRE,
            richmat_profiles.LP_LEGACY,
        )
    }


def bed_types() -> dict[str, tuple[str, ...]]:
    """Bed types per profile."""
    mh_types = {app: bed_type for bed_type, app in _const.RICHMAT_MH_APPS.items()}
    return {
        **{p.key: ("dreamsense",) for p in dreamsense.PROFILES.values()},
        **{p.key: ("muuegm",) for p in muuegm.PROFILES.values()},
        "one": (_const.BED_TYPE_SONICSLEEP,),
        "afeg302": ("super_colchones",),
        "afeg350": ("super_colchones",),
        **{p.key: ("saatva",) for p in saatva.PROFILES.values()},
        bedflex.PROFILE.key: (_const.BED_TYPE_BEDFLEX,),
        **{
            p.key: (_const.BED_TYPE_DIAMOND_MATTRESS,)
            for p in diamond_mattress.PROFILES.values()
        },
        "luniosmart": (_const.BED_TYPE_LUNIOSMART,),
        **{key: (profile.app,) for key, profile in legacy_profiles().items()},
        **{
            profile.key: (_const.BED_TYPE_RICHMAT,) for profile in richmat_profiles.RICHMAT.values()
        },
        "bedtech": (_const.BED_TYPE_BEDTECH,),
        **{
            profile.key: (_const.BED_TYPE_BEDTECH,)
            for profile in richmat_profiles.BEDTECH_APP_PROFILES.values()
        },
        "leggett_wilinke": (_const.BED_TYPE_LEGGETT_WILINKE,),
        lp_control.VARIANT: (_const.BED_TYPE_LEGGETT_WILINKE,),
        "hjbed": (_const.BED_TYPE_HJBED,),
        "richmat_app": (_const.BED_TYPE_RICHMAT_APP,),
        richmat_profiles.GARVEE.key: (_const.BED_TYPE_RICHMAT_APP,),
        "eshine": (_const.BED_TYPE_ESHINE,),
        **{
            profile.key: (mh_types[profile.key.removeprefix("richmat_mh_")],)
            for profile in richmat_profiles.RICHMAT_MH.values()
        },
        **{
            profile.key: (_const.BED_TYPE_RICHMAT_CLASSIC_APPS,)
            for profile in richmat_profiles.RICHMAT_CLASSIC.values()
        },
        **dict.fromkeys(luuna_profiles.PROFILES, (_const.BED_TYPE_LUUNA,)),
        **dict.fromkeys(remote162.PROFILES, (_const.BED_TYPE_MLILY_REMOTE,)),
        "galaxy": (_const.BED_TYPE_GALAXY,),
        "goodvibe": (_const.BED_TYPE_GOODVIBE,),
        "mlily": (_const.BED_TYPE_MLILY,),
        "majestichome": (_const.BED_TYPE_MAJESTICHOME,),
        "okimiki": (_const.BED_TYPE_OKIMIKI,),
        "bobpowerbase": (_const.BED_TYPE_BOBPOWERBASE,),
        "leggett_lp_legacy": (_const.BED_TYPE_LEGGETT_LP_LEGACY,),
        # Each app's own products; the restored ones are choices on the same bed type.
        **{
            key: (_const.BED_TYPE_CASPER_BASE,)
            for key, profile in casper_profiles.PROFILES.items()
            if profile.current
        },
        **{
            key: (_const.BED_TYPE_HUSH_BASE,)
            for key, profile in hush_profiles.PROFILES.items()
            if profile.current
        },
    }


def _catalog_kind(key: str) -> str:
    if key == richmat_profiles.GARVEE.key:
        return "CNRN catalog"
    if key in ("hjbed", "goodvibe", "mlily", "galaxy", "majestichome", "okimiki", "bobpowerbase"):
        return "per-product catalog"
    if key == "eshine":
        return "[fixed E6000 table](#eshine-commands)"
    if key.startswith("richmat_classic_") or key == "leggett_lp_legacy":
        return "per-layout catalog"
    return "per-model catalog"


def _code_hex(code: int) -> str:
    return f"`{code:02X}`"


def _pulses(profile: richmat_profiles.RichmatProfile, bed_type: str) -> str:
    count, delay = _const.get_motor_pulse_defaults(bed_type)
    if (count, delay) == (1, 0):
        return "one frame"
    # A fixed app cadence replaces the entry's delay.
    return f"{count} × {profile.motor_repeat_ms or delay} ms"


def _recall(profile: richmat_profiles.RichmatProfile) -> str:
    recall = profile.recall
    sends = f"{recall.repeats} × {recall.repeat_ms} ms" if recall.repeats > 1 else "once"
    return f"{sends}, then STOP" if recall.release else sends


def _lease(profile: richmat_profiles.RichmatProfile) -> str:
    if profile.key.startswith("richmat_classic_"):
        # The controller scopes its lease to the keep buttons of the selected layout.
        return "renewable lease on keep buttons"
    if profile.key == "leggett_lp_legacy":
        # The controller scopes its lease to the layout's state-1 (refresh while held) buttons.
        return "renewable lease on held buttons"
    if profile.key in ("goodvibe", "mlily", "majestichome", "okimiki", "bobpowerbase"):
        # The controller scopes its lease to the product's sustained-press controls.
        return "renewable lease on sustained controls"
    return "renewable lease" if profile.execution.hold == "stream" else "no"


def render_richmat_profiles() -> str:
    types = bed_types()
    fixed = _table(
        (
            "Profile",
            "Bed type",
            "Framing",
            "STOP",
            "Default pulses",
            "Presets and recall",
            "Memory",
            "Hold until release",
        ),
        (
            (
                _RICHMAT_NAMES[profile.key],
                ", ".join(f"`{bed_type}`" for bed_type in types[profile.key]),
                profile.framing,
                _hex(profile.frame(profile.stop))
                if profile.stop is not None
                else "End refresh (no frame)",
                _pulses(profile, types[profile.key][0]),
                _recall(profile),
                f"{len(profile.memory)} slots",
                _lease(profile),
            )
            for profile in _FIXED_ROUTES
        ),
    )
    catalog = _table(
        ("Profile", "Bed type", "Transport order", "Commands", "Hold until release"),
        (
            ("Lunio Smart+", "`luniosmart`", "platform GATT order", "fixed two-axis layout", "100 ms stream and explicit release"),
            ("SonicSleep", "`sonicsleep`", "platform GATT order", "fixed IQRM product", "renewable lease; no release packet"),
            ("MLILY 1.0.3", "`mlily_classic`",
             ", ".join(key.upper() for key in richmat_profiles.CLASSIC_TRANSPORTS),
             "explicit remote layout", "renewable lease"),
            ("Early remote apps", "`richmat_classic_apps`", "third service, by position",
             "per-layout keys", "renewable lease"),
            *(
                (
                    _RICHMAT_NAMES[key],
                    ", ".join(f"`{bed_type}`" for bed_type in types[key]),
                    "platform GATT order" if key == richmat_profiles.GARVEE.key else (
                        ", ".join(transport.upper() for transport in profile.transports)
                        or "configured characteristics"
                    ),
                    _catalog_kind(key),
                    _lease(profile),
                )
                for key, profile in _richmat_profiles().items()
                if profile not in _FIXED_ROUTES
            ),
            *(
                (
                    app,
                    f"`{bed_type}`",
                    ", ".join(key.upper() for key in casper_profiles.TRANSPORTS),
                    "per-product catalog",
                    "no"
                    if all(profile.execution.hold != "stream" for profile in profiles.values())
                    else "renewable lease",
                )
                for app, (profiles, bed_type) in _LIBRARY_APPS.items()
            ),
        ),
    )
    return _block(
        "### Fixed-table routes",
        "Movement repeats the code at the entry's pulse count and delay, whose defaults "
        "are listed, then always sends STOP with a fresh cancel event. A profile without "
        "a STOP frame only ends the repeats, and one that lists one frame never repeats. "
        "Every other button is one write. Under a [renewable hold](../SERVICES.md#renewable-holds), "
        "movement repeats at the same delay until the lease ends or STOP arrives, up to "
        "30 s, then sends STOP where the profile has one.",
        fixed,
        "### Catalog apps",
        catalog,
    )


def _genesis_n1() -> str:
    genesis = richmat_page_apps.APPS["genesis"]
    bare = sum(not genesis.always_framed(layout) for layout in genesis.layouts)
    return f"bare code for {bare} remotes, whole frames for the other {len(genesis.layouts) - bare}, such as 208A"


def render_richmat_transports() -> str:
    profiles = _richmat_profiles()
    users: dict[str, list[str]] = {}
    for key, profile in profiles.items():
        for transport in profile.transports:
            name = _RICHMAT_NAMES[key]
            if key == "richmat_classic_genesis" and transport == "n1":
                name += f" ({_genesis_n1()})"
            users.setdefault(transport, []).append(name)
    for app in _LIBRARY_APPS:
        for transport in casper_profiles.TRANSPORTS:
            users.setdefault(transport, []).append(app)
    for transport in richmat_profiles.CLASSIC_TRANSPORTS:
        users.setdefault(transport, []).append("MLILY 1.0.3")
    for transport in sonic.ROUTES.values():
        users.setdefault(transport, []).append("SonicSleep")
    for transport in lunio.PROFILE.transports:
        users.setdefault(transport, []).append("Lunio Smart+ (framed controls on every route)")
    return _block(
        _table(
            ("Key", "Service", "Write", "Notify", "Commands", "Profiles"),
            (
                (
                    key.upper(),
                    f"`{transport.service_uuid}`",
                    f"`{transport.write_uuid}`",
                    f"`{transport.notify_uuid}`",
                    "bare code" if transport.single else "framed",
                    ", ".join(dict.fromkeys(users.get(key, ()))) or "none",
                )
                for key, transport in richmat_codec.TRANSPORTS.items()
            ),
        ),
        "W0 is the legacy custom service, W4 and W5 are name-guarded (see the "
        "Richmat profile's Setup). The Richmat routes try W0 to W5, then N1, then fall "
        "back to W1.",
    )


def render_richmat_framing() -> str:
    flat = richmat_profiles.RICHMAT_CODES["flat"]
    return _block(
        _table(
            ("Framing", "Layout", "Flat"),
            (
                (
                    framing,
                    "bare code"
                    if framing == "nordic"
                    else f"`{richmat_codec.encode(framing, 0)[0]:02X} 01 00 code sum8`",
                    _hex(richmat_codec.encode(framing, flat)),
                )
                for framing in richmat_profiles.RICHMAT
            ),
        )
    )


def render_richmat_commands() -> str:
    def cell(profile: richmat_profiles.RichmatProfile, button: richmat_profiles.Button) -> str:
        frame = profile.button(button)
        return "n/a" if frame is None else _hex(frame)

    routes = (
        richmat_profiles.RICHMAT["wilinke"],
        richmat_profiles.BEDTECH,
        richmat_profiles.LEGGETT_WILINKE,
    )
    rows = [
        (label, *(cell(profile, button) for profile in routes))
        for button, label in _BUTTON_LABELS.items()
    ]
    rows += [
        (
            "STOP",
            *(
                _hex(profile.frame(profile.stop))
                if profile.stop is not None
                else "End refresh (no frame)"
                for profile in routes
            ),
        ),
        (
            "Compatibility STOP (QRRM, BT6500 remotes)",
            _hex(routes[0].frame(richmat_codec.COMPAT_STOP)),
            "n/a",
            "n/a",
        ),
    ]
    return _block(_table(("Command", "Richmat (WiLinke)", "BedTech", "L&P MlRM"), rows))


def render_richmat_memory() -> str:
    routes = (
        richmat_profiles.RICHMAT["wilinke"],
        richmat_profiles.BEDTECH,
        richmat_profiles.LEGGETT_WILINKE,
    )
    top = max(len(profile.memory) for profile in routes)

    def cell(profile: richmat_profiles.RichmatProfile, slot: int, save: bool) -> str:
        if slot > len(profile.memory):
            return "n/a"
        return _hex(profile.frame(profile.memory[slot - 1][int(save)]))

    return _block(
        _table(
            ("Command", "Richmat (WiLinke)", "BedTech", "L&P MlRM"),
            [
                *(
                    (f"Memory {slot} recall", *(cell(p, slot, False) for p in routes))
                    for slot in range(1, top + 1)
                ),
                *(
                    (f"Memory {slot} save", *(cell(p, slot, True) for p in routes))
                    for slot in range(1, top + 1)
                ),
            ],
        ),
        "The Richmat remote code decides how many slots appear (up to three); "
        "recall and save accept every listed slot.",
    )


def render_richmat_fans() -> str:
    route = richmat_profiles.RICHMAT["wilinke"]
    keys: dict[tuple[str, int], list[str]] = {}
    for remote, names in FAN_KEYS.items():
        for code, name in names.items():
            keys.setdefault((name, code), []).append(remote)
    return _block(
        _table(
            ("Key", "Nordic", "Framed", "Remotes"),
            (
                (name, f"`{code:02X}`", _hex(route.frame(code)), ", ".join(remotes))
                for (name, code), remotes in sorted(keys.items())
            ),
        )
    )


def render_richmat_motors() -> str:
    return _block(
        _table(
            ("`3F` / `40` moves", "`41` / `42` moves", "Remotes"),
            ((first or "-", second or "-", remotes.replace(" ", ", "))
             for (first, second), remotes in MOTORS.items()),
        )
    )


def render_richmat_corrected() -> str:
    keys: dict[tuple[str, int], tuple[list[str], list[str]]] = {}
    for remote in sorted({key[:4] for key in CORRECTED.split()}):
        everywhere = corrected_names(remote, words=True)
        for code, name in corrected_names(remote).items():
            keys.setdefault((name, code), ([], []))[code not in everywhere].append(remote)
    return _block(
        _table(
            ("Key", "Code", "All apps", "Pictures only"),
            (
                (name, f"`{code:02X}`", *(", ".join(remotes) or "-" for remotes in groups))
                for (name, code), groups in sorted(keys.items())
            ),
        )
    )


def render_richmat_ggrm() -> str:
    route = richmat_profiles.RICHMAT["wilinke"]
    return _block(
        _table(
            ("GGRM action", "WiLinke frame"),
            (
                (label, _hex(route.frame(code)))
                for code, (label, _) in richmat_profiles.GGRM_ACTIONS.items()
            ),
        )
    )


def render_richmat_lights() -> str:
    return _block(
        _table(
            ("Command", "RGB strip (QRRM family)", "Legacy RGB"),
            (
                (
                    "On",
                    _hex(richmat_codec.strip(0x04, b"\x02")),
                    _hex(richmat_codec.frame(richmat_codec.BED, 0x0A, 0x00, 0x01)),
                ),
                ("Off", _hex(richmat_codec.strip(0x04, b"\x00")), "light toggle"),
                (
                    "Colour",
                    "`04 0B 01 01 00 R G B 00 00 sum8`",
                    "`6E 0C FF R sum8 6E 0D G B sum8` (one write)",
                ),
                (
                    "Timer",
                    f"minutes, for example 5 min {_hex(richmat_codec.strip(0x02, (5).to_bytes(2, 'big')))}",
                    f"seconds, for example 5 min {_hex(richmat_codec.light_timer(*divmod(300, 256)))}",
                ),
                (
                    "Always On",
                    _hex(richmat_codec.strip(0x02, bytes(2))),
                    _hex(richmat_codec.light_timer(0, 0)),
                ),
            ),
        )
    )


def render_richmat_functions() -> str:
    return _block(
        _table(
            ("Catalog action", "Prefix"),
            (
                (
                    f"`{action.removeprefix('deviceFunction')}`",
                    f"`{' '.join(f'{b:02X}' for b in prefix)}`",
                )
                for action, prefix in richmat_codec.FUNCTION_PREFIXES.items()
            ),
        ),
        "Every other catalog action uses `6E 01 side`. HJBed, Casper Base and Hush Base "
        "send only the first four, Good Vibe Sleep the first three.",
    )


def render_richmat_mh_setup() -> str:
    def row(name: str, frame: bytes) -> tuple[str, str, str]:
        return (
            name,
            _hex(frame) if frame in mh_frames.INIT_VER0 else "none",
            _hex(frame) if frame in mh_frames.INIT_VER1 else "none",
        )

    names = {
        mh_frames.TX_EXIT_ONE_MIN: "Exit one-minute",
        mh_frames.TX_ALARM: "Alarm",
        mh_frames.TX_LED: "LED",
        mh_frames.TX_AROMA: "Aroma",
        mh_frames.TX_MATTRESS: "Mattress",
        mh_frames.TX_WAIST_MATTRESS: "Waist mattress",
        mh_frames.TX_SNORE: "Snore",
        mh_frames.TX_SPEECH: "Speech",
        mh_frames.TX_DETECTION: "Detection",
        mh_frames.TX_MOTOR_MODE: "Motor mode",
        mh_frames.TX_QUERY_MASSAGE: "Massage query",
        mh_frames.TX_QUERY_UBL_LOCK: "Button-light lock query",
        **{
            frame: f"Motor {index} angle"
            for index, frame in enumerate(mh_frames.TX_MOTOR_ANGLES, 1)
        },
    }
    steps = list(dict.fromkeys((*mh_frames.INIT_VER0, *mh_frames.INIT_VER1)))
    version = _hex(mh_frames.TX_VERSION)
    return _block(
        _table(
            ("Step", "VER0", "VER1"),
            [
                ("Version query", version, version),
                *(row(names[frame], frame) for frame in steps),
            ],
        ),
        f"The app's stored mattress frame ends in checksum `{mh_frames.RX_MATTRESS[-2:].upper()}`; the sender recomputes "
        "its checksum, so the bed receives the frame above.",
    )


def render_thomas_controls() -> str:
    versions = {"L": "Standard", "C": "First map", "D": "Second map"}

    def row(table: str, name: str, *frames: bytes) -> tuple[str, str, str]:
        return table, name, " / ".join(_hex(frame) for frame in frames)

    bed_rows = []
    for key in thomas_profile.EXAMPLE_LAYOUTS:
        if key == thomas_profile.WAIST_ONLY:
            continue
        layout = thomas_profile.LAYOUTS[key]
        model = mh_bed.load_model(thomas_profile.APP, key)
        assert model is not None
        for control in model.controls:
            name = (
                f"{control.label} {control.kind}"
                if control.area in {"motor", "memory"}
                else control.label
            )
            bed_rows.append(row(
                f"{layout.label} {versions[control.route]}", name, mh_frames.control_frame(control.code)
            ))
        for route, version in versions.items():
            surface = layout.surface(route)
            for key, name in (
                ("lock_direct", "Child lock (direct)"), ("lock_tap", "Child lock (tap)"),
                ("light_off", "Motor tab light off"), ("sync", "Synchronize"),
            ):
                if (code := surface.button(key)) is not None:
                    bed_rows.append(row(f"{layout.label} {version}", name, mh_frames.control_frame(code)))
            if surface.factory_reset is not None:
                bed_rows.append(row(f"{layout.label} {version}", "Factory reset (confirmed)",
                                    mh_frames.control_frame(surface.factory_reset)))
            if surface.combined_up is not None:
                bed_rows.append(row(f"{layout.label} {version}", "Raise head and foot",
                                    mh_frames.control_frame(surface.combined_up)))
        if layout.color_page or layout.rgb_page:
            bed_rows.extend((
                row(layout.label, "RGB example (18, 52, 86)", mh_frames.rgb_frame(18, 52, 86)),
                row(layout.label, "Always on or maximum timer", mh_frames.light_timer_frame(0),
                    mh_frames.light_timer_frame(900 if layout.color_page else 300)),
            ))
        if layout.color_page:
            bed_rows.append(
                row(layout.label, "Under-bed light off", mh_frames.control_frame(mh_frames.BTN_LED_OFF_CODE))
            )
        if layout.snore:
            bed_rows.append(row(layout.label, "Anti-snore position or off",
                                mh_frames.snore_frame(0x46), mh_frames.snore_frame(0)))
        if layout.alarm:
            bed_rows.append(row(layout.label, "Memory 1 alarm example (350 minutes)",
                                *mh_frames.alarm_frames(350, 0x2E)))
    bed_rows.extend((
        row("2i, 3i, 4i", "Head target example (25°)", codec.record_20_len(1, 3, 1, (1, 0, 25))),
        row("4i VER1", "Head target example (10°)", mh_frames.angle_frame(0, 10)),
        row("4i VER1", "Example massage intensity 3 and 2", mh_frames.massage_intensity_frame(3, 2)),
        row("2i, 3i, 4i", "Alarm clock example (07:21:30)", *mh_frames.clock_frames(7, 21, 30)),
        row("4i", "Foot massage intensity example (5)", codec.record_20_len(2, 1, 1, (2, 5))),
        row("Calendar layouts", "List alarms", codec.record_20_len(5, 1, 0, (0,))),
        row("Calendar layouts", "Save slot 1 at 07:30 Monday",
            codec.record_20_len(5, 1, 1, (1, 0, 7, 30, 0x45, 0x81))),
        row("Calendar layouts", "Delete slot 1", codec.record_20_len(5, 2, 1, (1,))),
        row("UYRM, VYRM", "Aroma mode 2, mode 3 and pause at defaults",
            *(mh_frames.aroma_frame(fn, duration)
              for fn, duration in zip(mh_frames.AROMA_FUNCTIONS, (1, 1, 2), strict=True))),
    ))
    bed_rows.append(row("All motor layouts", "End gesture", mh_frames.stop_frame()))
    waist_rows = [row("All sides", "Mode / off", *(mh_frames.waist_frame(mh_frames.WAIST_MODE, value) for value in range(len(mh_frames.WAIST_MODES))))]
    for side, (heat, pressure, duration, cancel, side_code) in mh_frames.WAIST_SIDES.items():
        waist_rows.extend((
            row(side.capitalize(), "Warmth duration", *(mh_frames.waist_frame(heat, value) for value in mh_frames.WAIST_HEAT.values())),
            row(side.capitalize(), "Pressure", *(mh_frames.waist_frame(pressure, value) for value in mh_frames.WAIST_PRESSURE.values())),
            row(side.capitalize(), "Mode duration", *(mh_frames.waist_frame(duration, value) for value in mh_frames.WAIST_DURATION.values())),
            row(side.capitalize(), "Example daily alarm", mh_frames.waist_alarm_frame(2, side_code, 2, 6, 30, 7, 21)),
            row(side.capitalize(), "Cancel alarm", mh_frames.waist_frame(mh_frames.WAIST_ALARM, cancel)),
        ))
    sleep_rows = [
        ("Heartbeat", _hex(sleep_frame(1))),
        ("Acknowledge attributes", _hex(sleep_frame(0xA5, b"\x12"))),
        ("Clock reply, example epoch 0x12345678", _hex(sleep_frame(5, bytes.fromhex("78563412")))),
        *((label, " / ".join(_hex(sleep_frame(0x14, bytes((1, key, setting)))) for setting in settings))
          for key, label, settings in ((1, "Left intervention off / on", (0, 1)),
                                       (2, "Right intervention off / on", (0, 1)),
                                       (3, "One / two sleepers", (1, 2)))),
    ]
    return _block(
        _table(("Layout", "Control", "Frame"), bed_rows),
        _table(("Waist mattress side", "Control", "Frames in option order"), waist_rows),
        _table(("Separate sleep receiver control", "Frame"), sleep_rows),
    )


def render_thomas_timing() -> str:
    timing = [
        ("Delay after subscribing", f"{thomas_profile.VERSION_PROBE_DELAY * 1000:g} ms"),
        ("Version probe", _hex(mh_frames.TX_VERSION)),
        ("Wait for version branch", f"{thomas_profile.VERSION_WAIT * 1000:g} ms"),
        ("Motor hold refresh", f"{thomas_profile.KEEP_MS} ms"),
        ("Gesture release delay", f"{mh_frames.STOP_DELAY_S * 1000:g} ms"),
    ]
    return _block(
        _table(("Step", "Value"), timing),
        _table(("Firmware branch", "Spacing", "Initialization writes in order"), (
            (f"VER{int(version)}", f"{thomas_profile.INIT_INTERVALS[version] * 1000:g} ms",
             " → ".join(_hex(frame) for frame in frames))
            for version, frames in thomas_bed.INIT.items()
        )),
    )


def render_richmat_mh_fixed() -> str:
    return _block(
        _table(
            ("Command", "Frame (single-device group)"),
            (
                ("STOP", _hex(mh_frames.stop_frame())),
                (
                    "Button light off (Revive Control, Best Mattress)",
                    _hex(mh_frames.control_frame(mh_frames.BTN_LED_OFF_CODE)),
                ),
                (
                    "Smart set lock toggle, once",
                    _hex(mh_frames.control_frame(mh_frames.SMART_SET_LOCK_CODE)),
                ),
                ("Start detection", _hex(mh_frames.TX_START_DETECTION)),
                ("Stop detection", _hex(mh_frames.TX_STOP_DETECTION)),
                (
                    "Cancel alarm (single-slot models)",
                    " then ".join(_hex(x) for x in mh_frames.TX_ALARM_CANCEL),
                ),
            ),
        )
    )


_HJBED_GROUPS = {
    "motor": "Motor Control",
    "preset": "Presets",
    "massage": "Massage",
    "light": "Lights",
    "music": "Music",
    "other": "Reset, stop and sync",
}


def _hjbed_group(action: hjbed_catalog.Action) -> str:
    if action.kind in ("motor", "preset", "music"):
        return action.kind
    if "Massage" in action.enum:
        return "massage"
    if "Light" in action.enum:
        return "light"
    return "other"


def _hjbed_gesture(action: hjbed_catalog.Action) -> str:
    gesture = "Refresh 100 ms" if action.sustain else "Once"
    gesture += "; STOP" if action.release else "; no extra STOP"
    return gesture + ("; Motion once" if action.kind == "reset" else "")


def render_hjbed_commands() -> str:
    def frames(action: hjbed_catalog.Action, code: int) -> tuple[str, str, str]:
        right = 0 if action.kind == "music" else 1
        return (
            _code_hex(code),
            _hex(hjbed_frames.function(action.enum, code, 0, False)),
            _hex(hjbed_frames.function(action.enum, code, right, False)),
        )

    groups: dict[str, list[hjbed_catalog.Action]] = {}
    for action in hjbed_catalog.ACTIONS.values():
        groups.setdefault(_hjbed_group(action), []).append(action)
    parts: list[str | list[str]] = []
    for group, title in _HJBED_GROUPS.items():
        parts += [
            f"##### {title}",
            _table(
                (
                    "Command (detail)",
                    "Single code",
                    "Framed left",
                    "Framed right",
                    "Gesture / release",
                ),
                (
                    (
                        f"{hjbed_label(action)} (`{action.object}`)",
                        *frames(action, action.code),
                        _hjbed_gesture(action),
                    )
                    for action in groups[group]
                ),
            ),
        ]
    parts += [
        "##### Memory",
        "Save is available only for selected preset details with a long code. BJRN waits "
        "three seconds; other product saves send once immediately. Recall and save remain "
        "separate actions.",
        _table(
            ("Save command (detail)", "Single code", "Framed left", "Framed right"),
            (
                (f"{hjbed_label(action)} (`{action.object}`)", *frames(action, action.save_code))
                for action in hjbed_catalog.ACTIONS.values()
                if action.save_code is not None
            ),
        ),
    ]
    return _block(*parts)


def _ms(seconds: float) -> str:
    return f"{round(seconds * 1000)} ms"


def render_richmat_catalog_timing() -> str:
    return _block(
        _table(
            ("Profile", "Operation", "Timing"),
            (
                (
                    "RMControl",
                    "Write queue, including release",
                    f"at least {rmcontrol_bed.WRITE_SPACING_MS} ms apart",
                ),
                (
                    "RMControl",
                    "Sustain press",
                    f"entry pulse count at {rmcontrol_bed.WRITE_SPACING_MS} ms, then STOP",
                ),
                ("RMControl", "Short and long press", "one write"),
                ("Richmat MH", "Version query after subscribing", _ms(mh_frames.INIT_DELAY_S)),
                (
                    "Richmat MH",
                    "Initialization tasks",
                    f"{_ms(mh_frames.INIT_TASK_SLEEP_S)} apart, the first {_ms(mh_frames.INIT_DELAY_S)} after the version query",
                ),
                ("Richmat MH", "STOP after a release or a single tap", _ms(mh_frames.STOP_DELAY_S)),
                (
                    "Richmat MH",
                    "VER1 angle target",
                    f"{_ms(mh_frames.ANGLE_SEND_DELAY_S)} after the slider release",
                ),
                (
                    "Richmat MH",
                    "Alarm frames",
                    f"{_ms(mh_frames.ALARM_TASK_SLEEP_S)} apart ({_ms(mh_frames.MULTI_ALARM_SLEEP_S)} for three-slot save/delete)",
                ),
                ("Richmat MH", "Aroma frames", f"{_ms(mh_frames.AROMA_TASK_SLEEP_S)} apart"),
                ("HJBed", "Sustained refresh", f"every {hjbed_bed.TICK_MS} ms from the first tick"),
                ("HJBed", "Write spacing", f"at least {hjbed_bed.TICK_MS} ms between attempts"),
                ("HJBed", "Menu probes at connect", f"{_ms(hjbed_bed.MENU_PROBE_S)} apart"),
                ("HJBed", "BJRN preset save", f"waits {hjbed_bed.BJRN_SAVE_WAIT_S} s"),
                (
                    "Eshine",
                    "Held refresh",
                    f"every {eshine_bed.REFRESH_MS} ms for the entry pulse count, then STOP",
                ),
                ("Eshine", "Other buttons and STOP", "one write"),
                (
                    "Classic apps",
                    "Worker tick",
                    f"{classic_frames.TICK_MS} ms; {classic_frames.FAST_TICK_MS} ms for "
                    + " and ".join(classic_frames.FAST_TICK_NAMES)
                    + " names",
                ),
                (
                    "Classic apps",
                    "Release after a held control",
                    f"{classic_frames.HELD_RELEASE_MS} ms",
                ),
                (
                    "Classic apps",
                    "Once or short press",
                    f"payload, then release {classic_frames.TAP_RELEASE_MS} ms later",
                ),
                (
                    "Classic apps",
                    "Long press",
                    f"{classic_frames.LONG_PRESS_MS} ms, or the node's own threshold",
                ),
                (
                    "Classic apps",
                    "FRAMED startup frame",
                    f"{classic_frames.STARTUP_MS} ms after notifications start",
                ),
                ("Classic apps", "Alarm frames", f"{classic_frames.ALARM_SPACING_MS} ms apart"),
                ("Classic apps", "Settings queries", f"{classic_frames.QUERY_SPACING_MS} ms apart"),
                (
                    "Classic apps",
                    "Aroma frames, RGB busy interval",
                    f"{classic_frames.SETTINGS_SPACING_MS} ms",
                ),
                (
                    "Classic apps",
                    "Desk button refresh",
                    f"every {classic_frames.DESK_REFRESH_MS} ms, with no release frame",
                ),
                (
                    "Good Vibe Sleep",
                    "Sustained press",
                    f"first write after {goodvibe_bed.TICK_MS} ms, then every "
                    f"{goodvibe_bed.TICK_MS} ms; STOP once a write was attempted",
                ),
                (
                    "Good Vibe Sleep",
                    "Long and short-and-long press",
                    f"long action after {goodvibe_bed.LONG_PRESS_MS} ms",
                ),
                (
                    "Good Vibe Sleep",
                    "Menu checks at connect",
                    f"{_ms(goodvibe_bed.MENU_PROBE_S)} apart",
                ),
                (
                    "Good Vibe Sleep",
                    "Incomplete notification bytes",
                    f"dropped after {_ms(goodvibe_bed.EXPIRY_S)}",
                ),
                ("Good Vibe Sleep", "Live sleep data", f"polled every {goodvibe_bed.POLL_S} s"),
                (
                    "L&P legacy app",
                    "Held press",
                    f"every {_ms(lp_legacy_bed.TICK_S)} for the entry pulse count, then its release",
                ),
                (
                    "L&P legacy app",
                    "Long press",
                    f"one write after {_ms(lp_legacy_bed.TICK_S * lp_legacy_bed.LONG_PRESS_TICKS)}",
                ),
                (
                    "L&P legacy app",
                    "One-shot press",
                    f"one write, then one {_ms(lp_legacy_bed.TICK_S)} tick",
                ),
                *(
                    row
                    for app, bed in (("Casper Base", casper_bed), ("Hush Base", hush_bed))
                    for row in (
                        (app, "Every write", f"waits one {_ms(bed.TICK_S)} tick first"),
                        (
                            app,
                            "Movement",
                            f"entry pulse count, one code per {_ms(bed.TICK_S)} tick, then STOP",
                        ),
                        (
                            app,
                            "Soundtrack switch",
                            f"dropped within {bed.SOUNDTRACK_GUARD_S} s of the last; "
                            f"{_ms(bed.SOUNDTRACK_DELAY_S)} after its Bluetooth switch",
                        ),
                        (app, "External snore detector", f"sampled every {bed.SNORE_POLL_S} s"),
                    )
                ),
            ),
        )
    )


def render_rmcontrol_startup() -> str:
    def action(name: str) -> str:
        code = 0 if name == "ExitLimit" else 1
        framed = rmcontrol_frames.build_action(code, action="deviceFunctionItem" + name)
        nordic = rmcontrol_frames.build_action(
            code, nordic=True, action="deviceFunctionItem" + name
        )
        return f"{_hex(framed)} (Nordic {_hex(nordic)})"

    return _block(
        _table(
            ("Step", "Sent when", "Frames"),
            (
                ("Exit limit", "always", action("ExitLimit")),
                (
                    "Time sync",
                    "the product has an alarm catalog",
                    "extended `08 02 01` then `08 03 01`",
                ),
                (
                    "Sleep-advertisement query",
                    "a BLE sleep product",
                    "extended `06 03 00`: `00`",
                ),
                ("Check clock", "always", action("CheckClock")),
                ("Check light", "always", action("CheckLight")),
            ),
        )
    )


def render_rmcontrol_2141_commands() -> str:
    action = rmcontrol_frames_2141.action_frame
    rows = []
    for code in rmcontrol_products.PRODUCTS_2141:
        for detail in rmcontrol_products.product_profile(code).actions:
            name = function_label(detail.action)
            if detail.getter == rmcontrol_products.ALARMS:
                rows.append((code, name, "Wake action", _hex(bytes((detail.short_opcode,))), ""))
                continue
            gesture = "Hold" if detail.operate == "sustainPress" else "Tap"
            if detail.operate != "longPress" and detail.short_opcode != 0xD9:
                rows.append((code, name, gesture, _hex(action(detail.short_opcode, 0, False)),
                             _hex(action(detail.nordic_short_opcode, 0, True))))
            if detail.operate in ("shortAndLongPress", "longPress"):
                rows.append((code, name, "Long press", _hex(action(detail.long_opcode, 0, False)),
                             _hex(action(detail.long_opcode, 0, True))))

    return _block(
        _table(("Function", "Framed (left)", "Nordic"), (
            ("Exit Limit", _hex(action(0, 0, False, "deviceFunctionItemExitLimit")), "`00`"),
            ("Check clock", _hex(action(1, 0, False, "deviceFunctionItemCheckClock")), "`01`"),
            ("Check light", _hex(action(1, 0, False, "deviceFunctionItemCheckLight")), "`01`"),
            ("STOP", _hex(action(0x6E, 0, False)), _hex(action(0x6E, 0, True))),
        )),
        _table(("Product", "Control", "Gesture", "Framed (left) or alarm operand", "Nordic"), rows),
        _table(("Product", "Light duration", "Frame"), (
            (code, label, _hex(rmcontrol_frames.build_light_timer(seconds)))
            for code, timers in (("ADRM", rmcontrol_2141.LIGHT_TIMERS),
                                 ("RNRN", rmcontrol_2141.RNRN_LIGHT_TIMERS))
            for label, seconds in timers.items()
        )),
        _table(("Product", "Massage timer", "Framed (left)", "Nordic"), (
            (code, f"{minutes} min" if minutes else "Off",
             _hex(action(opcode, 0, False)), _hex(action(opcode, 0, True)))
            for code, values in rmcontrol_2141.MASSAGE_COUNTDOWNS.items()
            for minutes, opcode in values.items()
        )),
    )


def render_hjbed_startup() -> str:
    probe = hjbed_bed.MENU_PROBE_S
    return _block(
        _table(
            ("Step", "When", "Framed", "Single-code"),
            (
                (
                    "Exit limit",
                    "first",
                    _hex(hjbed_frames.function("deviceFunctionItemExitLimit", 0, 0, False)),
                    _hex(hjbed_frames.function("deviceFunctionItemExitLimit", 0, 0, True)),
                ),
                ("Time sync", "next, two frames, on products with alarms", "extended `08 02 01` then `08 03 01`", "same"),
                (
                    "Control mode query",
                    "blue, green and orange; green and orange only in the Motion layout",
                    _hex(hjbed_frames.control_mode()),
                    "same",
                ),
                *(
                    (
                        f"{name} menu probe",
                        f"+{_ms(probe * tick)}",
                        _hex(hjbed_frames.function(f"deviceFunctionItemCheck{name}", 1, 0, False)),
                        _hex(hjbed_frames.function(f"deviceFunctionItemCheck{name}", 1, 0, True)),
                    )
                    for tick, name in enumerate(("Clock", "Light", "Music"), start=1)
                ),
            ),
        ),
        "Probe offsets count from the start of the menu request, after the exit frame.",
    )


def render_eshine_commands() -> str:
    assert richmat_profiles.ESHINE.stop is not None
    labels = {button: label for label, button in eshine_bed.EXTRA_BUTTONS.values()}
    held = f"refresh {eshine_bed.REFRESH_MS} ms; STOP"

    def row(name: str, code: int, sends: str, action: str = "") -> tuple[str, ...]:
        bare = richmat_codec.function(code, action=action, single=True)
        return name, _hex(bare), _hex(richmat_codec.function(code, action=action)), sends

    return _block(
        _table(
            ("Command", "Bare (N1)", "Framed", "Sends"),
            (
                *(
                    row(
                        labels.get(button) or _BUTTON_LABELS[button],
                        code,
                        held if button in eshine_bed.HELD else "once",
                    )
                    for button, code in eshine_bed.CODES.items()
                ),
                row("STOP", richmat_profiles.ESHINE.stop, "once"),
                row("ExitLimit (setup)", 0, "once after subscribing", eshine_bed.EXIT_LIMIT),
            ),
        )
    )


def _goodvibe_row(name: str, code: int) -> tuple[str, ...]:
    return (
        name,
        _code_hex(code),
        *(_hex(richmat_codec.function(code, side)) for side in (0, 1, 2)),
    )


def render_goodvibe_commands() -> str:
    assert richmat_profiles.GOODVIBE.stop is not None
    menu = (
        GOODVIBE_ACTIONS[detail] for details in ACTION_EXPANSIONS.values() for detail in details
    )
    return _block(
        _table(
            ("Command", "Single code", "Side 0", "Side 1", "Side 2"),
            (
                _goodvibe_row("Release (STOP)", richmat_profiles.GOODVIBE.stop),
                _goodvibe_row("Close bed light", goodvibe_frames.LIGHT_OFF),
                *(
                    _goodvibe_row(
                        f"Massage countdown {minutes} min" if minutes else "Massage countdown off",
                        code,
                    )
                    for minutes, code in goodvibe_frames.MASSAGE_TIMER.items()
                ),
                *(
                    _goodvibe_row(
                        f"Y6RM {goodvibe_bed.label(action)}, "
                        + re.sub(r"(?=[A-Z])", " ", action.gesture).lower(),
                        action.short,
                    )
                    for action in menu
                ),
            ),
        )
    )


def render_goodvibe_lights() -> str:
    def seconds(model: str, eight: bool) -> str:
        return ", ".join(map(str, goodvibe_frames.light_durations(model, eight)))

    return _block(
        _table(
            ("Products", "Durations (seconds)"),
            (
                ("Full colour", seconds("", False)),
                ("Eight colours", seconds("", True)),
                ("RNRN, eight colours", seconds("RNRN", True)),
            ),
        ),
        "The eight colours are "
        + ", ".join(f"`{color}`" for color in goodvibe_frames.EIGHT_COLORS)
        + ".",
    )


def render_goodvibe_settings() -> str:
    def frames(*writes: bytes) -> str:
        return "; ".join(f"`{write.hex()}`" for write in writes)

    now = datetime.fromtimestamp(1793707200, timezone(timedelta(hours=1)))
    return _block(
        _table(
            ("Operation and example input", "Exact GATT write(s)"),
            (
                (
                    "Single alarm: 4660 minutes, action `05`",
                    frames(*goodvibe_frames.clock(4660, 5)),
                ),
                ("Cancel single alarm", frames(*goodvibe_frames.clock(0, 0))),
                ("Light duration: 300 seconds", frames(goodvibe_frames.light_duration(300))),
                ("Light always on: 0 seconds", frames(goodvibe_frames.light_duration(0))),
                ("Colour: 255, 128, 0; one combined write", frames(richmat_codec.rgb(255, 128, 0))),
                (
                    "Repeat alarm: slot 1, 07:30, action `05`, mask `F9`",
                    frames(goodvibe_frames.repeat_alarm(1, 7, 30, 5, 0xF9)),
                ),
                ("Delete repeat alarm: slot 1", frames(goodvibe_frames.delete_alarm(1))),
                ("Query repeat alarms", frames(goodvibe_frames.QUERIES["alarms"])),
                ("Query sleep name", frames(goodvibe_frames.QUERIES["sleep_name"])),
                ("Snore switch: on", frames(goodvibe_frames.snore_switch(True))),
                ("Snore count: 7", frames(goodvibe_frames.snore_config(True, 7))),
                ("Snore time: 30", frames(goodvibe_frames.snore_config(False, 30))),
                (
                    "Query snore configuration, then switch",
                    frames(
                        goodvibe_frames.QUERIES["snore_config"],
                        goodvibe_frames.QUERIES["snore_switch"],
                    ),
                ),
                (
                    f"Time sync: {now.isoformat(sep=' ')}",
                    frames(*goodvibe_frames.sync_time(now)),
                ),
            ),
        )
    )


def render_goodvibe_startup() -> str:
    def name(action: str) -> str:
        return re.sub(
            r"(?<!^)(?=[A-Z])", " ", action.removeprefix("deviceFunctionItem")
        ).capitalize()

    return _block(
        _table(
            ("Step", "When", "Framed", "Single-code"),
            (
                *(
                    (
                        name(action),
                        f"{_ms(goodvibe_bed.MENU_PROBE_S)} after the previous step"
                        if step
                        else "first",
                        _hex(richmat_codec.function(code, action=action)),
                        _hex(richmat_codec.function(code, action=action, single=True)),
                    )
                    for step, (action, code) in enumerate(goodvibe_bed.STARTUP)
                ),
                (
                    "Time sync",
                    "next, when the product has an alarm menu",
                    "settings records `08 02 01` then `08 03 01`",
                    "same",
                ),
                (
                    "Sleep name query",
                    "next, when the product has sleep monitoring",
                    _hex(goodvibe_frames.QUERIES["sleep_name"]),
                    "same",
                ),
            ),
        )
    )


def _code(code: int | None) -> str:
    return "none" if code is None else f"`{code:02X}`"


def render_casper_startup() -> str:
    def name(action: str) -> str:
        return re.sub(
            r"(?<!^)(?=[A-Z])", " ", action.removeprefix("deviceFunctionItem")
        ).capitalize()

    return _block(
        _table(
            ("Step", "Framed", "N1"),
            (
                *(
                    (
                        name(action),
                        _hex(richmat_codec.function(code, action=action)),
                        _hex(richmat_codec.function(code, action=action, single=True)),
                    )
                    for action, code in casper_profiles.QUERIES
                ),
                (
                    "Time sync, on products with repeating alarms",
                    "calendar record `08 03 01`, length after `20`",
                    "same",
                ),
            ),
        )
    )


def render_casper_music() -> str:
    def code(actions: tuple[casper_profiles.Action, ...], name: str) -> str:
        # The page sends the first catalog entry of that name.
        return _code(next(short for entry, short, _ in actions if entry == name))

    names = dict.fromkeys(
        name for name, _, _ in casper_profiles.ACTIONS if name.startswith("Music")
    )
    return _block(
        _table(
            ("App action", "Casper Base", "Hush Base"),
            (
                (
                    f"`{name}`",
                    code(casper_profiles.ACTIONS, name),
                    code(hush_profiles.ACTIONS, name),
                )
                for name in names
            ),
        )
    )


def render_casper_base_commands() -> str:
    products = [profile for profile in casper_profiles.PROFILES.values() if profile.current]
    rows: dict[str, list[str]] = {}
    for column, profile in enumerate(products):
        for index in (i for group in profile.row[1:6] for i in group):
            name, short, long = casper_profiles.ACTIONS[index]
            save = "" if long is None else f", save {_hex(richmat_codec.command(long))}"
            cells = rows.setdefault(f"`{name}`", ["n/a"] * len(products))
            cells[column] = _hex(richmat_codec.command(short)) + save
    stop = _hex(richmat_codec.command(richmat_codec.STOP))
    return _block(
        _table(
            ("App action", *(profile.label for profile in products)),
            [*((name, *cells) for name, cells in rows.items()), ("STOP", *[stop] * len(products))],
        )
    )


def render_casper_base_stored() -> str:
    def used(current: bool) -> set[int]:
        return {
            index
            for profile in casper_profiles.PROFILES.values()
            if profile.current is current
            for group in profile.row[1:6]
            for index in group
        }

    return _block(
        _table(
            ("App action", "Code", "Program code"),
            (
                (f"`{name}`", _code(short), _code(long))
                for name, short, long in (
                    casper_profiles.ACTIONS[index] for index in sorted(used(False) - used(True))
                )
            ),
        )
    )


def render_hush_base_commands() -> str:
    return _block(
        _table(
            ("App action", "Code", "Program code"),
            (
                (f"`{name}`", _code(short), _code(long))
                for name, short, long in hush_catalog.ACTIONS
                if name != "PhoneLight"
            ),
        )
    )


def render_lp_legacy_tokens() -> str:
    controls = [
        control
        for code in LP_LEGACY_PROFILE_CODES
        for control in get_lp_legacy_profile(code).controls
    ]
    events = {
        action.token: action for control in controls for action in (control.press, control.release)
    }
    releases = sum(control.release.token == "n006E" for control in controls)
    notes = {
        "n006E": f"Release of {releases:,} of the {len(controls):,} catalogued controls",
        "$0024": "",
        "40024": "6BRM; the two modes differ",
        "2": "Single character, Legacy only",
        "": "Empty token; Legacy writes nothing",
    }

    def cell(frame: bytes | None) -> str:
        return "Undefined" if frame is None else _hex(frame) if frame else "Nothing"

    return _block(
        _table(
            ("Token", "Legacy", "Framed", "Notes"),
            (
                (
                    f"`{token}`" if token else "(empty)",
                    cell(events[token].legacy),
                    cell(events[token].framed),
                    note,
                )
                for token, note in notes.items()
            ),
        )
    )


def render_lp_legacy_notifications() -> str:
    return _block(
        _table(
            ("Frame", "Reported effect"),
            (
                (_hex(frame), f"`{effect}`")
                for frame, effect in lp_legacy_bed.NOTIFICATION_EFFECTS.items()
            ),
        )
    )


def render_saatva() -> str:
    rows = []
    for key, profile in saatva.PROFILES.items():
        rows.append((saatva.CHOICES[key], f"`{key}`", saatva.LAYOUTS[key],
                     "yes" if "massage_toggle" in (profile.codes or {}) else "no"))
    commands: dict[richmat_profiles.Button, int] = {button: code for p in saatva.PROFILES.values() for button, code in (p.codes or {}).items()}
    frames = [(_BUTTON_LABELS[button], _hex(codec.command(code)),
               _hex(codec.command(code, 1)) if code in saatva.HEAD_CODES else "shared bank 0",
               f"{saatva.REPEAT_MS} ms until release" if code in saatva.MOTORS else "once")
              for button, code in commands.items()]
    frames.extend((f"Memory {slot} {action}", _hex(codec.command(code)), "shared bank 0", "once")
                  for slot, pair in enumerate(next(iter(saatva.PROFILES.values())).memory, 1)
                  for action, code in zip(("recall", "save"), pair, strict=True))
    return _block(
        _table(("Model / installation", "Profile", "Layout", "Massage and light"), rows),
        _table(("Discovery / timing", "Value"), [
            ("Advertised UUID candidates", ", ".join(f"`{u}`" for u in saatva.SCAN_UUIDS)),
            ("Write characteristic", f"`{saatva.WRITE_UUID}`"),
            ("Refresh", f"{saatva.REPEAT_MS} ms; no release frame"),
            ("Setup test", f"First head, {saatva.TEST_SECONDS} seconds"),
        ]),
        _table(("Control", "Frame", "Split-top right head", "Timing"), frames),
    )


def render_bedtech_models() -> str:
    def cells(model: str, profile: richmat_profiles.RichmatProfile) -> tuple[str, ...]:
        codes: Mapping[richmat_profiles.Button, int] = profile.codes or {}
        return (
            model.upper(),
            "back, legs, pillow, lumbar" if model == "bt6500" else "back, legs",
            ", ".join(
                _BUTTON_LABELS[button]
                for button in codes
                if button in {"flat", "zero_g", "anti_snore", "tv"}
            )
            or "none",
            ", ".join(_BUTTON_LABELS[button] for button in codes if button.startswith("massage_"))
            or "none",
            "toggle" if "light_toggle" in codes else "none",
            "yes, shared foot" if model.endswith("fh") else "no",
        )

    return _block(
        _table(
            ("Model", "Motors", "Presets", "Massage", "Light", "Single-address sides"),
            (
                cells(model, profile)
                for model, profile in richmat_profiles.BEDTECH_APP_PROFILES.items()
            ),
        )
    )


def render_bedtech_commands() -> str:
    codes: dict[richmat_profiles.Button, int] = {
        button: code
        for profile in richmat_profiles.BEDTECH_APP_PROFILES.values()
        for button, code in (profile.codes or {}).items()
    }
    rows = [
        (
            _BUTTON_LABELS[button],
            _code_hex(code),
            _hex(richmat_codec.command(code)),
            "100 ms, without response" if code in {0x24, 0x25, 0x26, 0x27, 0x3F, 0x40, 0x41, 0x42}
            else "once, with response",
        )
        for button, code in codes.items()
    ]
    rows.extend(
        (f"Memory {slot} {action}", _code_hex(code), _hex(richmat_codec.command(code)), "once, with response")
        for slot, pair in enumerate(richmat_profiles.BEDTECH.memory, 1)
        for action, code in zip(("recall", "save"), pair, strict=True)
    )
    return _block(_table(("Action", "Code", "Frame (bank 0)", "Timing"), rows))



def render_luniosmart() -> str:
    return _block(
        _table(("Layout", "Refresh", "Partial receive expiry", "Memory slots"), [
            ("Head and foot", f"{lunio.PROFILE.tick_s * 1000:g} ms", f"{lunio.PROFILE.receive_expiry_s * 1000:g} ms", "1"),
        ]),
        _table(("Route", "Service", "Write", "Declared notify", "Isolated query"), (
            (f"S{i}", f"`{t.service_uuid}`", f"`{t.write_uuid}`", f"`{t.notify_uuid}`",
             _hex(codec.function(0, action="deviceFunctionItemExitLimit", single=t.single)))
            for i, key in enumerate(lunio.PROFILE.transports, 1) for t in (codec.TRANSPORTS[key],)
        )),
        _table(("Control", "All six routes"), (
            (name, _hex(codec.command(code)))
            for name, code in {**lunio.DIRECTIONS, **lunio.PRESETS, "release": lunio.RELEASE}.items()
        )),
        _table(("Startup", "Encoding"), [
            ("Query", "Last matched service selects the isolated query above, independently of the writer"),
            ("Local calendar example, 2026-11-17 12:34:56", _hex(codec.calendar(datetime(2026, 11, 17, 12, 34, 56), build=codec.record_20_len))),
        ]),
        _table(("Discovery", "Value"), [
            ("Explicit case-sensitive substrings", ", ".join(f"`{word}`" for word in lunio.KEYWORDS)),
            ("Catalog", f"{len(LUNIO_ALIASES)} aliases, {sum(row['eligible'] for row in LUNIO_ALIASES)} eligible; discovery only"),
        ]),
    )


def render_sonicsleep() -> str:
    actions = {**sonic.DIRECTIONS, "flat": sonic.FLAT}
    for action, (recall, save) in sonic.PRESETS.items():
        actions[action] = recall
        actions["save_" + action] = save
    return _block(
        _table(("Product", "Stored product", "Physical motors", "Refresh", "Scan name substrings (case sensitive)"), [
            (sonic.PROFILE.label, sonic.PROFILE.key, "2 (head and foot)", f"{sonic.TICK_S * 1000:g} ms", ", ".join(sonic.SCAN_KEYWORDS)),
        ]),
        _table(("Route", "Service", "Write", "Expected notify constant", "Function format"), (
            (name, f"`{t.service_uuid}`", f"`{t.write_uuid}`", f"`{t.notify_uuid}`", "raw" if t.single else "framed")
            for name, key in sonic.ROUTES.items() for t in (codec.TRANSPORTS[key],)
        )),
        _table(("Control", "Nordic", "W1–W5"), (
            (name, _hex(codec.function(code, single=True)), _hex(codec.function(code)))
            for name, code in actions.items()
        )),
        _table(("Startup", "Nordic", "W1–W5"), (
            (name, _hex(codec.function(code, single=True)), _hex(codec.function(code, action=name)))
            for name, code in (sonic.EXIT_LIMIT, sonic.QUERY_CLOCK)
        )),
        _table(("Extended operation (all routes)", "Frame"), [
            ("List alarms", _hex(sonic_protocol.LIST_ALARMS)),
            ("Query bed link name", _hex(sonic_protocol.LINK_NAME)),
            ("Delete received ID 7", _hex(sonic_protocol.delete_alarm(7))),
            ("New/edit ID 3, 06:30, zero gravity, Monday/Sunday, enabled", _hex(sonic_protocol.form_alarm(3, 6, 30, "zero_gravity", (0, 6), True).packet())),
            ("Cached ID 3, opaque 07, 06:30, mode 45, Monday/Sunday, disabled", _hex(sonic_protocol.Alarm(3, 7, 6, 30, 69, 131).toggle(False).packet())),
            ("Epoch, +05:30 truncated to 05", _hex(codec.time_sync(datetime.fromtimestamp(1794441600, timezone(timedelta(minutes=330))))[0])),
            ("Calendar, 2026-11-12 05:30:00", _hex(codec.calendar(datetime(2026, 11, 12, 5, 30)))),
        ]),
    )


def render_luuna() -> str:
    profiles = luuna_profiles.PROFILES
    return _block(
        _table(("Product", "Stored key", "Catalog code", "Motors", "Massage", "Memory slots", "Sleep name", "Light flag"), (
            (p.row[0], f"`{p.key}`", p.code, str(2 if p.key == "rise" else 4),
             "yes" if p.row[2] else "no", "2" if p.key == "risepro" else "1",
             "yes" if p.row[9] else "no", "yes" if p.row[6] else "no")
            for p in profiles.values()
        )),
        _table(("Action", "Normal opcode", "Program opcode", "Framed write", "Products"), (
            (name, f"`{short:02X}`", f"`{long:02X}`" if long is not None else "none",
             _hex(richmat_codec.function(short)),
             ", ".join(p.row[0] for p in profiles.values() if i in (*p.row[1], *p.row[2], *p.row[3])))
            for i, (name, short, long) in enumerate(luuna_profiles.ACTIONS)
        )),
        _table(("Startup/query", "Framed write", "Nordic write"), (
            (name.removeprefix("deviceFunctionItem"), _hex(richmat_codec.function(code, action=name)), _hex(bytes([code])))
            for name, code in (("deviceFunctionItemExitLimit", 0), *luuna_profiles.QUERIES)
        )),
        _table(("Setting", "Value"), (
            ("Transports", ", ".join(luuna_profiles.TRANSPORTS)),
            ("Scan keywords (case-sensitive contains)", ", ".join(luuna_profiles.SCAN_KEYWORDS)),
            ("Write/held refresh tick", f"{luuna_profiles.TICK_S * 1000:g} ms"),
            ("Clock/light query dispatch interval", f"{luuna_profiles.QUERY_INTERVAL_S * 1000:g} ms"),
            ("HA service capability wait budget", f"{luuna_bed.CAPABILITY_WAIT_S:g} s"),
            ("Light duration choices (seconds)", ", ".join(map(str, luuna_profiles.LIGHT_DURATIONS))),
            ("Warm / cold RGB", " / ".join(str(v) for v in luuna_profiles.LIGHT_COLORS.values())),
        )),
    )


def render_mlily_catalog() -> str:
    from custom_components.adjustable_bed.profiles.mlily import catalog

    app = catalog()
    return _block(_table(
        ("Product / explicit remote route", "Control IDs in app order", "Alarm mode IDs", "Sides", "Light menu getter", "Repeat", "BLE sleep", "Massage timer"),
        ((key, ", ".join(product.actions), ", ".join(product.alarms),
          ", ".join(map(str,product.sides)), str(product.light), str(product.repeat_alarm),
          str(product.sleep == "deviceSleepMonitoringBle"), str(product.massage_timer))
         for key, product in app.products.items()),
    ))


def render_mlily_commands() -> str:
    from custom_components.adjustable_bed.profiles.mlily import catalog

    return _block(_table(
        ("ID", "App control", "Gesture", "Framed short / long (Left)", "Nordic short / long", "Flags"),
        ((key, goodvibe_bed.label(action), action.gesture,
          _hex(codec.function(action.short)) + " / " + _hex(codec.function(action.long)),
          _hex(codec.function(action.legacy_short, single=True)) + " / " + _hex(codec.function(action.long, single=True)),
          ", ".join(name for name, active in (("local",action.local),
            ("disabled",not action.interactive), ("force long",action.force_long),
            ("toggle latch",action.memory_toggle)) if active))
         for key, action in catalog().actions.items()),
    ))


def render_rise_commands() -> str:
    """Direct utility tables and exact member-bound resource domains."""
    lines: list[str | list[str]] = [_table(("Utility", "Bytes", "Availability"), [
        ("Alarm query", _hex(classic_frames.ALARM_QUERY), "Selected layout has alarm actions"),
        ("Lamp query", _hex(classic_frames.LAMP_QUERY), "Every selected bed layout"),
        ("Aroma query", _hex(classic_frames.AROMA_QUERY), "Every selected bed layout"),
        ("Aroma 5 min, 60 min, 1 h", " / ".join(_hex(frame) for frame in classic_frames.aroma_settings((5, 60, 1))), "Live aroma capability"),
        ("Cancel alarm", " / ".join(_hex(frame) for frame in classic_frames.alarm(0, 0)), "Live alarm capability"),
        ("Lamp zero, slider", _hex(rise_frames.lamp_timer(0, save=False)), "Live lamp capability"),
        ("Lamp zero, Save", _hex(rise_frames.lamp_timer(0, save=True)), "Live lamp capability"),
        ("Lamp 300 seconds", _hex(rise_frames.lamp_timer(300, save=False)), "Live lamp capability"),
        ("RGB 1,221,255", _hex(classic_frames.rgb(1, 221, 255)), "Live lamp capability; one concatenated write"),
        *[(f"D1RM/D9RM slider {i}", " / ".join(_hex(classic_frames.massage_timer(layout, i)) for layout in ("D1RM", "D9RM")), "Exact selected layout only") for i in range(6)],
        *[(f"Y6RM popup {choice}", _hex(classic_frames.massage_popup(choice)), "Layout offers tag 65") for choice in classic_frames.MASSAGE_POPUP],
    ])]
    lines.append(_table(("Alarm preset byte", "With all massage", "With head massage", "With foot massage"), [
        (_code_hex(preset), *(_code_hex(code) for code in codes))
        for preset, codes in rise_frames.ALARM_COMBINATIONS.items()
    ]))
    for app in ("luunarise2", "powercool"):
        catalog = load_catalog(app)
        groups: dict[tuple[str, ...], list[str]] = {}
        for layout, model in sorted(catalog.models.items()):
            if layout in ("FWRM", "WFRM", "TEST", "RMCS"):
                continue
            for c in model.controls:
                if not c.rich_button or c.status not in (1, 2, 3):
                    continue
                if not any((c.short, c.short_old, c.long, c.tag)):
                    continue
                key = (c.short if not c.excluded_short and c.short else "none", c.short_old if not c.excluded_short and c.short_old else "none", c.long if not c.excluded_long and c.long else "none", str(c.status), c.tag or "none", str(c.threshold_ms), "hidden" if any(v in ("invisible", "gone", "4", "8") for v in c.ancestor_visibility) else "visible")
                if key[:3] == ("none", "none", "none") and key[4] == "none":
                    continue
                groups.setdefault(key, []).append(layout)
        lines.append(f"#### {CLASSIC_APPS[app]} resource commands\n\n<details><summary>Selected-layout command and gesture gates</summary>\n")
        lines.append(_table(("Layouts", "Short", "Raw old-short", "Long", "Status", "Tag", "Threshold ms", "Initial visibility"), [
            (", ".join(sorted(set(layouts))), *key) for key, layouts in sorted(groups.items())
        ]))
        lines.append("\n</details>\n")
    return _block(*lines)


def render_aeroflex() -> str:
    profile = aeroflex.AEROFLEX
    transport = profile.transport(0)
    return _block(
        _table(("Service", "Write characteristic", "Mode"), [
            (f"`{transport.service_uuid}`", f"`{transport.write_uuid}`", "Without response"),
        ]),
        _table(("Control", "GATT payload (hex)"), [
            (_BUTTON_LABELS[button], _hex(profile.frame(value)))
            for button, value in (profile.codes or {}).items()
        ]),
        _table(("Periodic refresh", "App timer counter", "Maximum timer dispatches"), [
            (f"{profile.motor_repeat_ms} ms", f"{aeroflex.HOLD_MS:,} ms", str(aeroflex.MAX_REFRESHES)),
        ]),
    )


BLOCKS: list[Block] = [
    (GUIDE, "aeroflex", render_aeroflex),
    *SVEN_BLOCKS,
    *SVENSON_BLOCKS,
    *RONCO_MOTION_BLOCKS,
    (GUIDE, "homezone-controls", _homezone.render),
    (GUIDE, "dorsal-controls", _dorsal.render),
    (GUIDE, "roomi-s655-plus-controls", _dorsal.render_roomi),
    (GUIDE, "maxprime", render_maxprime),
    (GUIDE, "luniosmart", render_luniosmart),
    (GUIDE, "sonicsleep", render_sonicsleep),
    (GUIDE, "saatva", render_saatva),
    (GUIDE, "bedtech-models", render_bedtech_models),
    (GUIDE, "bedtech-app-commands", render_bedtech_commands),
    (GUIDE, "luuna", render_luuna),
    (GUIDE, "mlily-catalog", render_mlily_catalog),
    (GUIDE, "mlily-commands", render_mlily_commands),
    (GUIDE, "richmat-rise-commands", render_rise_commands),
    (GUIDE, "richmat-profiles", render_richmat_profiles),
    (GUIDE, "richmat-transports", render_richmat_transports),
    (GUIDE, "richmat-framing", render_richmat_framing),
    (GUIDE, "richmat-commands", render_richmat_commands),
    (GUIDE, "richmat-memory", render_richmat_memory),
    (GUIDE, "richmat-fans", render_richmat_fans),
    (GUIDE, "richmat-corrected", render_richmat_corrected),
    (GUIDE, "richmat-motors", render_richmat_motors),
    (GUIDE, "richmat-ggrm", render_richmat_ggrm),
    (GUIDE, "richmat-lights", render_richmat_lights),
    (GUIDE, "richmat-functions", render_richmat_functions),
    (GUIDE, "richmat-mh-setup", render_richmat_mh_setup),
    (GUIDE, "thomas-controls", render_thomas_controls),
    (GUIDE, "thomas-timing", render_thomas_timing),
    (GUIDE, "richmat-mh-fixed", render_richmat_mh_fixed),
    (GUIDE, "hjbed-commands", render_hjbed_commands),
    (GUIDE, "richmat-catalog-timing", render_richmat_catalog_timing),
    (GUIDE, "rmcontrol-startup", render_rmcontrol_startup),
    (GUIDE, "rmcontrol-2141-commands", render_rmcontrol_2141_commands),
    (GUIDE, "hjbed-startup", render_hjbed_startup),
    (GUIDE, "eshine-commands", render_eshine_commands),
    (GUIDE, "goodvibe-commands", render_goodvibe_commands),
    (GUIDE, "goodvibe-lights", render_goodvibe_lights),
    (GUIDE, "goodvibe-settings", render_goodvibe_settings),
    (GUIDE, "goodvibe-startup", render_goodvibe_startup),
    (GUIDE, "lp-legacy-tokens", render_lp_legacy_tokens),
    (GUIDE, "lp-legacy-notifications", render_lp_legacy_notifications),
    (GUIDE, "casper-startup", render_casper_startup),
    (GUIDE, "casper-music", render_casper_music),
    (GUIDE, "casper-base-commands", render_casper_base_commands),
    (GUIDE, "casper-base-stored", render_casper_base_stored),
    (GUIDE, "hush-base-commands", render_hush_base_commands),
]

BLOCKS += SUPER_COLCHONES_BLOCKS
BLOCKS += THRIVESLEEP_BLOCKS
BLOCKS += _galaxy.BLOCKS
BLOCKS += _okimiki.BLOCKS
BLOCKS += _richmat_mh_apps.BLOCKS
BLOCKS += _richmat_remote_apps.BLOCKS
BLOCKS += _richmat_brand_apps.BLOCKS


def render_ruf_richmat_legacy_command_modes() -> str:
    apps = {app: RUF_RICHMAT_APP_NAMES[bed_type] for bed_type, app in _const.RUF_RICHMAT_APPS.items()}
    labels = {"left": "Left", "right": "Right", "mode1": "Mode 1", "mode2": "Mode 2", "mode3": "Mode 3"}
    rows = []
    for app, name in apps.items():
        found: dict[tuple[str, ...], list[str]] = {}
        for model in sorted(ruf_profiles(app)):
            if modes := legacy_command_modes(app, model):
                options = tuple(f"{labels[option]} `{mode:02X}`" for option, mode in modes.items())
                found.setdefault(options, []).append(f"`{model}`")
        rows.extend((name, ", ".join(options), ", ".join(models)) for options, models in found.items())
    return _block(
        _table(("App", "Command modes and mode byte", "Models"), rows),
        _table(
            ("Mode byte", "Head Up", "END"),
            (
                (_hex(bytes([mode])), _hex(mh_frames.control_frame(0x24, mode)), _hex(mh_frames.stop_frame(mode)))
                for mode in range(3)
            ),
        ),
    )


BLOCKS.append(
    (
        "docs/beds/ruf-richmat-apps.md",
        "ruf-richmat-legacy-command-modes",
        render_ruf_richmat_legacy_command_modes,
    )
)


def render_richmat_app_commands() -> str:
    """Per-descriptor literal commands and parameterized records from shipped code."""
    from custom_components.adjustable_bed.beds.richmat_app import catalog, protocol, requests
    from custom_components.adjustable_bed.beds.richmat_app.controller import action_name

    commands = _table(
        ("Descriptor", "Control", "Short (left)", "Save / long (left)"),
        (
            (
                f"`{key}`",
                action_name(action),
                _hex(richmat_codec.function(action["short"], action=action["enum"])),
                _hex(richmat_codec.function(action["long"], action=action["enum"])),
            )
            for key, action in catalog.ACTIONS.items()
        ),
    )
    queries = _table(
        ("Query", "Frame"), ((name, _hex(frame)) for name, frame in protocol.QUERY.items())
    )
    operations = ", ".join(f"`{operation}`" for operation in requests.OPERATIONS)
    startup = _table(
        ("Startup phase", "Function", "Frame"),
        (
            (phase, enum, _hex(richmat_codec.function(catalog.ENUM_CODES[enum], action=enum)))
            for phase, enums in (
                ("Product", protocol.STARTUP),
                ("Protocol version 1", protocol.VERSION_ONE),
            )
            for enum in enums
        ),
    )
    return _block(commands, queries, startup, "Named operations: " + operations + ".")


def render_richmat_app_products() -> str:
    from custom_components.adjustable_bed.beds.richmat_app.catalog import PRODUCTS

    return (
        "<details>\n<summary>Product catalog and protocol branches</summary>\n\n"
        + "\n".join(
            _table(
                (
                    "Product",
                    "Selection",
                    "Motor menus (ordinary / V1)",
                    "Presets (ordinary / V1)",
                    "Blanket",
                    "RGB / therapy / strip / cold-warm",
                    "Sleep / BLE menu",
                ),
                (
                    (
                        key,
                        "manual" if row["manual"] else "restored",
                        f"{len(row['versions']['other']['motors'])} / {len(row['versions']['one']['motors'])}",
                        f"{len(row['versions']['other']['presets'])} / {len(row['versions']['one']['presets'])}",
                        str(bool(row["selectors"]["0xea47"])),
                        " / ".join(
                            str(bool(row["selectors"][s]))
                            for s in ("0xf303", "0xfbbf", "0x1047b", "0x1276b")
                        ),
                        f"{row['selectors']['0x10d37']} / {bool(row['selectors']['0x11a51'])}",
                    )
                    for key, row in PRODUCTS.items()
                ),
            )
        )
        + "\n\n</details>"
    )


def render_garvee_commands() -> str:
    from custom_components.adjustable_bed.beds.richmat_app import catalog, protocol
    from custom_components.adjustable_bed.beds.richmat_app.controller import action_name
    from custom_components.adjustable_bed.beds.richmat_app.garvee import (
        ALARM_ACTIONS,
        GARVEE_PRODUCT,
        clock_frames,
    )

    product = catalog.PRODUCTS[GARVEE_PRODUCT]
    preset_rows = product["versions"]["other"]["presets"]
    actions = (
        *((detail, False) for detail in catalog.descriptors(product, "0x115f3")),
        *((detail, False) for detail in catalog.descriptors(product, "0xeea5")),
        *((str(detail), save) for detail, _ in preset_rows for save in (False, True)),
    )

    def row(label: str, enum: str, code: int) -> tuple[str, str, str]:
        return (
            label,
            _hex(protocol.function(enum, code, 0, single=True)),
            _hex(protocol.function(enum, code, 0, single=False)),
        )

    controls = _table(
        ("Control", "Nordic (P1)", "WiLinke (P2)"),
        (
            row("Stop", "deviceFunctionItemStop", richmat_codec.STOP),
            *(
                row(
                    ("Save " if save else "") + action_name(action),
                    action["enum"], action["long" if save else "short"],
                )
                for detail, save in actions
                for action in (catalog.ACTIONS[detail],)
            ),
        ),
    )
    probes = _table(
        ("Probe", "Nordic (P1)", "WiLinke (P2)"),
        (
            row(enum.removeprefix(prefix), enum, catalog.ENUM_CODES[enum])
            for prefix, enums in (
                ("deviceFunctionItem", ("deviceFunctionItemExitLimit", *protocol.STARTUP)),
                ("deviceFunctionVersionOne", protocol.VERSION_ONE),
            )
            for enum in enums
        ),
    )
    now = datetime.fromisoformat("2024-01-02T03:04:05-05:30")
    zone, calendar = clock_frames(now, now)
    alarm = _table(
        ("Clock and alarm operation", "Example frame (both carriers)"),
        (
            (label, _hex(frame))
            for label, frame in (
                ("Clock and zone", zone),
                ("Local calendar", calendar),
                ("List alarms", protocol.QUERY["alarms"]),
                ("Set alarm", protocol.repeat_alarm(
                    2, 0, 7, 45, catalog.ACTIONS[ALARM_ACTIONS["anti_snore"]]["short"],
                    protocol.repeat_mask((0, 6)),
                )),
                ("Delete alarm", protocol.delete_alarm(2)),
            )
        ),
    )
    return _block(controls, probes, alarm)


BLOCKS += [
    (GUIDE, "richmat-app-commands", render_richmat_app_commands),
    (GUIDE, "richmat-app-products", render_richmat_app_products),
    (GUIDE, "garvee-commands", render_garvee_commands),
]


def render_resource_apps() -> str:
    """One common binding domain, with explicit per-app scopes and parameters."""
    catalog = load_catalog("lady_americana")
    groups: dict[tuple[str, ...], set[str]] = {}
    for layout, model in catalog.models.items():
        if layout == "WFRM":
            continue
        for button in model.controls:
            if not button.rich_button:
                continue
            key = (
                button.label,
                button.short_old or button.short or "none",
                button.short or "none", button.long or "none",
                str(button.status), button.tag or "none",
            )
            groups.setdefault(key, set()).add(layout)
    rows = []
    for key, layouts in sorted(groups.items()):
        label, raw, modern, long, status, tag = key
        framed = _hex(codec.command(int(modern, 16))) if modern != "none" else "none"
        long_frame = _hex(codec.command(int(long, 16))) if long != "none" else "none"
        rows.append((label, raw, framed, long_frame, status, tag, ", ".join(sorted(layouts))))
    return _block(
        _table(("App", "Stored key", "Catalog layouts", "Outside bed setup"), (
            (profile.name, app, str(len(resource_profiles.LAYOUTS)), ", ".join(sorted(profile.excluded_layouts)))
            for app, profile in resource_profiles.APPS.items()
        )),
        _table(("Input alias", "Layout"), resource_profiles.ALIASES.items()),
        _table(("App", "Ordinary refresh", "Raw advertised 6BRM refresh", "Held release", "Tap release", "Long counter numerator"), (
            (profile.name, str(profile.poll_ms), str(profile.raw_6brm_poll_ms), str(profile.held_release_ms), str(profile.tap_release_ms), str(profile.long_press_ms))
            for profile in resource_profiles.APPS.values()
        )),
        _table(("Direct action", "Write", "Gate / sequence"), (
            ("Framed startup", _hex(classic_frames.INITIALIZE), "Before notification registration; none on raw"),
            ("Alarm query", _hex(classic_frames.ALARM_QUERY), "Nonempty layout alarm list; then wait 500 ms"),
            ("LED query", _hex(classic_frames.LAMP_QUERY), "Then wait 500 ms"),
            ("Shared accessory query", _hex(classic_frames.AROMA_QUERY), "Then wait 500 ms; no accessory controls"),
            ("Cancel alarm", " / ".join(_hex(f) for f in classic_frames.alarm(0, 0)), "300 ms after each write"),
            ("RGB example", _hex(classic_frames.rgb(1, 221, 255)), "Observed LED capability; one concatenated write"),
            *[(f"Light timeout {seconds} s", _hex(resource_frames.lamp_timeout(seconds)), "Observed LED capability; byte-pair fold") for seconds in (0, 1, 255, 256, 300)],
            *[(f"D1RM timer index {index}", _hex(classic_frames.massage_timer("D1RM", index)), "D1RM only; direct, no release") for index in range(6)],
        )),
        _table(("Layout", "Alarm tags, in traversal order"), (
            (layout, ", ".join(c.alarm_clock for c in model.controls if c.alarm_clock is not None))
            for layout, model in catalog.models.items() if any(c.alarm_clock for c in model.controls)
        )),
        _table(("Generic BED callback request", "Raw", "Framed", "Execution"), (
            (name, f"{code:02X}", _hex(codec.command(code)), "bounded held refresh, then release" if held else "once, then release")
            for name, (code, held) in resource_frames.BED_COMMANDS.items()
        )),
        "<details><summary>Common layout control bindings</summary>\n",
        _table(("Control", "Raw", "Framed short", "Framed long", "Status", "Local tag", "Layouts"), rows),
        "\n</details>",
    )


BLOCKS.append((GUIDE, "richmat-resource-apps", render_resource_apps))


def render_majestichome() -> str:
    return _block(
        _table(
            ("Product", "Held directions", "Alarm presets"),
            (
                (
                    key,
                    ", ".join(c.label for c in layout.controls if c.held) or "none",
                    ", ".join(layout.control(k).label for k in layout.alarms) or "none",
                )
                for key, layout in majestic.LAYOUTS.items()
            ),
        ),
        _table(
            ("Product", "Action", "Raw", "Framed", "Save raw", "Save framed"),
            (
                (
                    key,
                    c.label,
                    _hex(codec.function(c.code, single=True)),
                    _hex(codec.function(c.code)),
                    _hex(codec.function(c.save, single=True)) if c.save is not None else "none",
                    _hex(codec.function(c.save)) if c.save is not None else "none",
                )
                for key, layout in majestic.LAYOUTS.items()
                for c in layout.controls
            ),
        ),
        _table(
            ("Schedule", "Milliseconds"),
            (
                ("First held refresh", str(majestic.TICK_MS)),
                ("Held refresh / FIFO tick", str(majestic.TICK_MS)),
                ("Clock menu query", str(majestic.QUERY_MS)),
            ),
        ),
        _table(
            ("Session / alarm operation", "Frame"),
            (
                ("Exit limit", _hex(codec.function(0, action="deviceFunctionItemExitLimit"))),
                ("Clock query", _hex(codec.function(1, action="deviceFunctionItemCheckClock"))),
                ("STOP", _hex(codec.function(majestic.STOP))),
                ("Alarm list", _hex(codec.record_20_len(5, 1, 0, (0,)))),
                ("Delete alarm 1", _hex(codec.record_20_len(5, 2, 1, (1,)))),
                (
                    "Alarm 1, memory 1, 07:30 weekdays enabled",
                    _hex(codec.record_20_len(5, 1, 1, (1, 0, 7, 30, 46, 249))),
                ),
            ),
        ),
    )


BLOCKS.append((GUIDE, "majestichome", render_majestichome))


def render_bobpowerbase() -> str:
    from custom_components.adjustable_bed.profiles.bobpowerbase import (
        CATALOG,
        LAYOUTS,
        SCAN_KEYWORDS,
    )

    assert CATALOG.bed is not None
    commands = _table(
        ("Control", "Gesture", "Nordic", "Left", "Right", "Program (left)"),
        (
            (
                key, action.gesture,
                _hex(codec.function(action.short, single=True, action=action.label)),
                _hex(codec.function(action.short, 0, action=action.label)),
                _hex(codec.function(action.short, 1, action=action.label)),
                _hex(codec.function(action.long)) if action.long else "none",
            )
            for key, action in CATALOG.actions.items()
        ),
    )
    return _block(
        _table(("Product", "Stored selector", "Controls", "Sides", "Light page"), (
            (
                product.label, key, ", ".join(product.actions), ", ".join(map(str, product.sides)),
                "After capability reply" if product.light else "Unavailable",
            )
            for key, product in CATALOG.products.items()
        )),
        _table(("Installation", "Stored layout"), ((label, key) for key, label in LAYOUTS.items())),
        _table(("Transport", "Service", "Write", "Catalog notify", "Generic framing"), (
            (key, codec.TRANSPORTS[key].service_uuid, codec.TRANSPORTS[key].write_uuid,
             codec.TRANSPORTS[key].notify_uuid, "raw" if codec.TRANSPORTS[key].single else "6E")
            for key in CATALOG.wire.transports
        )),
        commands,
        _table(("Startup", "Framed", "Nordic"), (
            (name, _hex(codec.function(code, action=name)), _hex(codec.function(code, action=name, single=True)))
            for name, code in CATALOG.startup
        )),
        _table(("Helper / example", "Characteristic write"), (
            ("STOP left", _hex(codec.function(0x6E))),
            ("STOP right", _hex(codec.function(0x6E, 1))),
            ("Ultra light off (Nordic)", _hex(codec.function(goodvibe_frames.LIGHT_OFF, single=True))),
            ("Ultra light off (default left)", _hex(codec.function(goodvibe_frames.LIGHT_OFF))),
            *[(f"Light timeout {minute} min", _hex(goodvibe_frames.light_duration(minute * 60)))
              for minute in (0, 5)],
            ("RGB red", _hex(codec.rgb(255, 0, 0))),
            ("Repeat list", _hex(codec.record_20_len(5, 1, 0, (0,)))),
            ("Delete id 3", _hex(goodvibe_frames.delete_alarm(3))),
            ("Local calendar, 2026-11-17 16:00:00",
             _hex(codec.calendar(datetime(2026, 11, 17, 16), build=CATALOG.record))),
        )),
        _table(("Rule", "Value"), (
            ("Scan (case-sensitive substring)", ", ".join(SCAN_KEYWORDS)),
            ("Movement refresh / pending startup write interval", f"{CATALOG.bed.tick_ms} ms"),
            ("Program threshold", f"{CATALOG.bed.program_ms} ms"),
            ("Light timeout update delay", f"{CATALOG.bed.light_delay_ms} ms"),
            ("Partial notification expiry", f"{CATALOG.bed.receive_expiry_s:g} s"),
            ("Public timeout choices, minutes", ", ".join(map(str, CATALOG.bed.light_minutes))),
        )),
    )


BLOCKS.append((GUIDE, "bobpowerbase", render_bobpowerbase))


BLOCKS += _richmat_legacy.BLOCKS


def render_mlily_remote() -> str:
    return _block(
        _table(("Product", "Catalog code", "Motors", "Massage/cooling", "Alarm modes"), (
            (p.row[0], p.code, "4" if p.key == "ms600" else "2",
             "cooling, 2/3/5 hours" if p.cooling else "massage, 10/20/30 minutes" if p.row[2] else "none",
             ", ".join(remote162.ACTIONS[i][0] for i in p.row[4]) or "none")
            for p in remote162.PROFILES.values()
        )),
        _table(("Action", "Recall/action", "Save", "Framed left", "Products"), (
            (name, f"`{short:02X}`", f"`{long:02X}`" if long is not None else "none",
             _hex(codec.function(short)),
             ", ".join(p.row[0] for p in remote162.PROFILES.values() if any(i in group for group in p.row[1:5])))
            for i, (name, short, long) in enumerate(remote162.ACTIONS)
        )),
        _table(("Alarm/time/release", "Write"), (
            ("STOP left", _hex(codec.function(codec.STOP))),
            ("STOP right", _hex(codec.function(codec.STOP, 1))),
            ("Cancel countdown, low then high", " / ".join(_hex(b) for b in codec.countdown(0, 0))),
            ("300 minutes, memory 1, low then high", " / ".join(_hex(b) for b in codec.countdown(300, 0x2E))),
            ("Calendar, 2026-11-16 12:34:56", _hex(codec.calendar(datetime(2026, 11, 16, 12, 34, 56), build=codec.record_20_len))),
        )),
        _table(("Startup", "Framed", "Nordic"), (
            (name.removeprefix("deviceFunctionItem"), _hex(codec.function(code, action=name)), _hex(codec.function(code, single=True)))
            for name, code in remote162.STARTUP
        )),
    )

BLOCKS.append((GUIDE, "mlily-remote-commands", render_mlily_remote))


BLOCKS += _sleepfunction.BLOCKS

BLOCKS += _bedtech_classic.BLOCKS
BLOCKS += _rmbed.BLOCKS
BLOCKS += _fafacasa.BLOCKS
BLOCKS += _richmat_page_apps.BLOCKS
BLOCKS += _dreamlab.BLOCKS
BLOCKS += _tss_remote.BLOCKS
BLOCKS += _richmat_early.BLOCKS
BLOCKS += _richmat_blbm.BLOCKS


BLOCKS += LP2_BLOCKS


BLOCKS += BEDSMART_BLOCKS


def render_jerome_controls() -> str:
    """Render the selected app's complete command domain from its runtime catalog."""
    from custom_components.adjustable_bed.beds.richmat_classic.caller import (
        Selection,
        selected_operand,
    )
    from custom_components.adjustable_bed.beds.richmat_classic.jerome_controls import (
        actions,
        long_actions,
    )
    from custom_components.adjustable_bed.profiles.jerome2 import (
        ALARM_CODES,
        ALIASES,
        COMBINATIONS,
        EXCLUDED_LAYOUTS,
        LAYOUTS,
        SIDE_LAYOUTS,
    )

    catalog = load_catalog("jerome2")
    groups: dict[tuple[str, ...], list[str]] = {}
    for layout in LAYOUTS:
        if layout in EXCLUDED_LAYOUTS:
            continue
        model = catalog.models[layout]
        controls = {c.node: c for c in model.controls}
        for long_press, choices in ((False, actions(layout)), (True, long_actions(layout))):
            for key, action in choices.items():
                c = controls[action.node]
                cells = []
                for wire in ("RAW", "FRAMED"):
                    operand = selected_operand(c, wire, 3 if action.long_press else 1 if action.keep else 2, Selection(press_flag=action.flag))
                    cells.append(_hex(classic_frames.control(operand, wire)) if isinstance(operand, bytes) else "No write")
                gesture = "long press" if action.long_press else "continuous" if action.keep else "tap"
                if long_press:
                    gesture += " (explicit gesture)"
                groups.setdefault((key, *cells, gesture, str(c.threshold_ms) if action.long_press and not c.mem_special else "0"), []).append(layout)
    return _block(
        "#### Layout actions",
        "Frames below use operating mode zero. Framed modes one and two change the mode byte and checksum. "
        "The raw path has no side or operating-mode field. The layout picker owns the whole layout domain; "
        "a matching Bluetooth name is only an app hint.",
        "<details><summary>All layout action bindings</summary>",
        _table(("Action", "Raw", "Framed mode 0", "Gesture", "Threshold ms", "Layouts"), (
            (*key, ", ".join(sorted(set(layouts)))) for key, layouts in sorted(groups.items())
        )),
        "</details>",
        _table(("Mode choices", "Layouts"), (
            ("Left / Right", ", ".join(sorted(SIDE_LAYOUTS))),
            ("Mode 1 / Mode 2 / Mode 3", ", ".join(k for k, m in catalog.models.items() if m.modes == (0, 1, 2))),
        )),
        _table(("Name alias", "Layout", "Applicability"), (
            (name, layout, "Unused in this package" if name.startswith("L&P") else "Manual layout required" if layout == "QRRM" else "Shorter prefix selects the same layout" if name == "MPE_HJ006-1" else "Explicit app/name choice")
            for name, layout in sorted(ALIASES.items())
        )),
        "#### Settings and timing",
        _table(("Operation", "Write", "Timing"), (
            ("Initialize framed connection", _hex(classic_frames.INITIALIZE), "300 ms after notification registration"),
            ("Alarm query", _hex(classic_frames.ALARM_QUERY), "Only with layout alarm choices; 500 ms afterward"),
            ("Light query", _hex(classic_frames.LAMP_QUERY), "500 ms afterward"),
            ("Aroma query", _hex(classic_frames.AROMA_QUERY), "500 ms afterward"),
            ("Red color example", _hex(classic_frames.rgb(255, 68, 68)), "One 10-byte write; 150 ms afterward"),
            ("Light timeout, 300 seconds", _hex(classic_frames.direct(0x0B, 1, 44)), "One write; valid range 0 to 300 seconds"),
            ("Aroma defaults, 1 / 1 / 2", " / ".join(_hex(classic_frames.aroma(op, value)) for op, value in zip((0x1B, 0x1C, 0x1D), (1, 1, 2), strict=True)), "150 ms between writes"),
            ("Alarm cancellation", " / ".join(_hex(frame) for frame in classic_frames.alarm(0, 0)), "300 ms after each write"),
            ("Alarm, tomorrow at the same minute, TV", " / ".join(_hex(frame) for frame in classic_frames.alarm(1440, 0x58)), "300 ms after each write"),
            ("Held release", _hex(classic_frames.release("FRAMED")), "50 ms after the held action ends"),
            ("Tap release", _hex(classic_frames.release("RAW")), "150 ms after the tap; raw long-only controls define no release"),
            ("Join group 1234 (FFE2)", _hex(codec.local_group("1234")), f"One write; link closes {classic_frames.GROUP_SETTLE_MS} ms afterward"),
            ("Leave group (FFE2)", _hex(codec.local_group(None)), f"One write; link closes {classic_frames.GROUP_SETTLE_MS} ms afterward"),
        )),
        _table(("Massage slider stop", "D1RM", "D9RM"), (
            (label, _hex(classic_frames.massage_timer("D1RM", progress)), _hex(classic_frames.massage_timer("D9RM", progress)))
            for label, progress in zip(("0", "2H", "3H", "5H"), classic_frames.SLIDER_MINUTES.values(), strict=True)
        )),
        _table(("Y6RM popup label", "Write"), (
            (f"{minutes} minutes", _hex(classic_frames.massage_popup(choice))) for minutes, choice in classic_frames.POPUP_MINUTES.items()
        )),
        _table(("Alarm choice", "Operand", "Layouts"), (
            (name.replace("_", " "), _code_hex(code), ", ".join(layout for layout, model in catalog.models.items() if any(c.alarm_clock and int(c.alarm_clock, 16) == code for c in model.controls)))
            for name, code in ALARM_CODES.items()
        )),
        _table(("Refresh interval", "Original Bluetooth name"), (
            (f"{classic_frames.FAST_TICK_MS} ms", "TWRM / MLRM"),
            (str(classic_frames.worker_interval("6BRM", "RAW", rise=True)) + " ms", "6BRM on raw GATT"),
            (f"{classic_frames.TICK_MS} ms", "Other valid names"),
        )),
        _table(("Alarm position", "Both massage", "Head massage", "Foot massage"), (
            (f"`{position:02X}`", *(_code_hex(v) for v in values)) for position, values in COMBINATIONS.items()
        )),
    )


BLOCKS.append((GUIDE, "jerome-controls", render_jerome_controls))


BLOCKS += DREAMSENSE_BLOCKS + LIKIMIO_BLOCKS + AWMOTION_BLOCKS


def render_baseremote() -> str:
    from custom_components.adjustable_bed.beds.baseremote import protocol as base_frames
    from custom_components.adjustable_bed.beds.richmat.labels import resource_label
    from custom_components.adjustable_bed.profiles.baseremote import EXCLUDED_LAYOUTS, MODE_LABELS

    catalog = load_catalog("baseremote")
    commands: dict[tuple[str, str, str, str, int, int], list[str]] = {}
    for layout, model in catalog.models.items():
        if layout in EXCLUDED_LAYOUTS:
            continue
        for c in model.controls:
            if c.excluded_short and c.excluded_long or c.status not in (1, 2, 3):
                continue
            short = None if c.excluded_short else c.short
            old = None if c.excluded_short else c.short_old
            long = None if c.excluded_long else c.long
            if not any((short, old, long)):
                continue
            resource = (c.resource_keys.get("press_long") if c.excluded_short else c.resource_keys.get("press_short") or c.resource_keys.get("press_short_old") or c.resource_keys.get("press_long")) or ""
            key = (
                resource_label(resource.removeprefix("@string/")),
                short or "", old or "", long or "", c.status, c.threshold_ms,
            )
            commands.setdefault(key, []).append(layout)
    return _block(
        _table(("Layouts", "Mode labels"), (
            (", ".join(layout for layout in catalog.models if layout not in EXCLUDED_LAYOUTS and layout not in MODE_LABELS), "Default"),
            *((layout, ", ".join(labels.values())) for layout, labels in MODE_LABELS.items()),
        )),
        _table(("Control", "Nordic operand", "Framed operand", "Long operand", "Gesture", "Layouts"), (
            (label, f"`{old or short}`" if old or short else "none",
             f"`{short}`" if short else "none", f"`{long}`" if long else "none",
             f"state {status}; {threshold} ms threshold" if status == 3 else "held" if status == 1 else "once",
             ", ".join(dict.fromkeys(layouts)))
            for (label, short, old, long, status, threshold), layouts in commands.items()
        )),
        _table(("Settings", "Write", "Gate"), (
            ("Startup", _hex(classic_frames.INITIALIZE), "Framed, 300 ms after notification setup"),
            ("Alarm query", _hex(classic_frames.ALARM_QUERY), "Layout has alarm actions"),
            ("Light query", _hex(classic_frames.LAMP_QUERY), "Every bed layout"),
            ("Aromatherapy query", _hex(classic_frames.AROMA_QUERY), "Every bed layout"),
            ("Default green", _hex(codec.rgb(0x98, 0xCB, 0)), "LED capability reply"),
            ("Countdown, 1440 minutes, memory 1", " / ".join(_hex(f) for f in classic_frames.alarm(1440, 0x2E)), "Selected-layout alarm action"),
            ("Light timeout", "0–300 seconds; zero keeps on", "LED capability reply"),
            ("Aromatherapy times", "1–60 minutes, 1–60 minutes, 1–12 hours", "Aroma capability reply"),
            ("Group removal", "`" + codec.local_group(None).hex(" ").upper() + "`", "FFE0/FFE2 local group service"),
        )),
        _table(("Alarm action", "Operand", "Massage combinations (both / head / feet)"), (
            (label, f"`{code:02X}`", " / ".join(f"`{v:02X}`" for v in rise_frames.ALARM_COMBINATIONS[code]) if code in rise_frames.ALARM_COMBINATIONS else "none")
            for code, label in base_frames.ALARM_ACTIONS.items()
            if any(c.alarm_clock and int(c.alarm_clock, 16) == code for m in catalog.models.values() for c in m.controls)
        )),
    )


BLOCKS.append((GUIDE, "baseremote", render_baseremote))


from scripts.codec_docs import _enso2  # noqa: E402

BLOCKS.append((GUIDE, "enso2", _enso2.render))


def render_avocado_plus() -> str:
    from custom_components.adjustable_bed.beds.richmat_app import protocol
    from custom_components.adjustable_bed.profiles import avocado_plus as app

    profile = app.PROFILE
    assert profile.codes is not None and profile.stop is not None
    commands = [
        (label, code, selector)
        for label, (selector, code) in zip(
            ("Exit limit mode", "Check clock", "Check light", "Check music"),
            app.STARTUP, strict=True,
        )
    ]
    commands.extend((_BUTTON_LABELS[key], code, "") for key, code in profile.codes.items())
    commands.append(("Stop", profile.stop, ""))
    commands.extend((f"Massage {m} min", code, "") for m, code in app.TIMERS.items())
    commands.extend((label, app.LONG_CODE, "") for label in app.LONG_KEYS.values())
    commands.extend((f"Save {app.LABELS[key]}", code, "") for key, (_, code) in app.PRESETS.items())
    for slot, (recall, save) in enumerate(app.MEMORY, 1):
        commands.extend([(f"Recall memory {slot}", recall, ""), (f"Save memory {slot}", save, "")])

    def alarm(code: int, enabled: bool = True) -> bytes:
        return protocol.repeat_alarm(3, 0, 7, 30, code, protocol.repeat_mask((0, 2, 4), enabled))

    return _block(
        _table(("Local name contains", "Motor refresh"), (
            (", ".join(f"`{term}`" for term in app.SCAN_TERMS), f"{profile.motor_repeat_ms} ms"),
        )),
        _table(("Transport", "Service", "Write characteristic", "Framing"), (
            (key.upper(), f"`{route.service_uuid}`", f"`{route.write_uuid}`",
             "Nordic" if route.single else "Richmat 6E")
            for key, route in ((key, codec.TRANSPORTS[key]) for key in profile.transports)
        )),
        _table(("Action", "Nordic", "Richmat 6E"), (
            (label, _hex(codec.function(code, action=selector, single=True)),
             _hex(codec.function(code, action=selector)))
            for label, code, selector in commands
        )),
        _table(("Clock and alarm examples", "Both encodings"), (
            ("Sync 2026-12-15 06:07:08", _hex(codec.calendar(
                datetime(2026, 12, 15, 6, 7, 8), build=codec.record_20_len,
            ))),
            ("List alarms", _hex(protocol.QUERY["alarms"])),
            ("Delete slot 3", _hex(protocol.delete_alarm(3))),
            *((f"Slot 3 at 07:30 Mon/Wed/Fri, `{name}`", _hex(alarm(code)))
              for name, code in app.WAKE_ACTIONS.items()),
            ("Disable that TV alarm", _hex(alarm(app.WAKE_ACTIONS["tv"], False))),
        )),
    )


BLOCKS.append((GUIDE, "avocado-plus", render_avocado_plus))


def render_avocado_2() -> str:
    from custom_components.adjustable_bed.beds.richmat_app import protocol
    from custom_components.adjustable_bed.profiles import avocado_2 as app
    from custom_components.adjustable_bed.profiles import avocado_plus as shared

    actions: dict[tuple[str, int, str], list[str]] = {}
    for model, profile in app.PROFILES.items():
        assert profile.codes and profile.stop
        commands = [("Exit limit mode", 0, "deviceFunctionItemExitLimit")]
        for prefix, probes in (("Item", app.PROBES), ("VersionOne", app.VERSION_ONE)):
            for name, code in probes:
                label = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower()
                label = "Version 1, " + label if prefix == "VersionOne" else label.capitalize()
                commands.append((label, code, f"deviceFunction{prefix}{name}"))
        commands.extend((_BUTTON_LABELS[key], code, "") for key, code in profile.codes.items())
        commands.append(("Stop motion", profile.stop, ""))
        commands.extend((f"Massage {m} min", code, "") for m, code in shared.TIMERS.items())
        commands.extend((f"Save {shared.LABELS[key]}", code, "")
                        for key, (_, code) in shared.PRESETS.items() if key in profile.codes)
        for slot, (recall, save) in enumerate(profile.memory, 1):
            commands.extend([(f"Recall memory {slot}", recall, ""), (f"Save memory {slot}", save, "")])
        commands.extend([("Start self-test", 16, "deviceFunctionItemSendStartDetection"),
                         ("Stop self-test", 0, "")])
        for command in commands:
            actions.setdefault(command, []).append(model)

    plus = app.PROFILES["P4RN"]
    epoch, calendar = codec.time_sync(
        datetime(2026, 12, 15, 6, 7, 8, tzinfo=UTC),
        build=codec.record_20_len, first_hex=plus.epoch_first_hex,
    )
    return _block(
        _table(("Model", "Services", "Motors", "Refresh interval"), (
            (name, ", ".join(k.upper() for k in app.PROFILES[key].transports),
             str(app.MOTORS[key]), f"{app.PROFILES[key].motor_repeat_ms} ms")
            for key, name in app.PRODUCTS.items()
        )),
        _table(("Action", "Models", "Nordic", "Richmat 6E"), (
            (label, "All" if len(models) == len(app.PROFILES) else ", ".join(models),
             _hex(codec.function(code, single=True, action=selector)),
             _hex(codec.function(code, action=selector)))
            for (label, code, selector), models in actions.items()
        )),
        _table(("P4RN clock and alarm examples", "Both encodings"), (
            ("Epoch and zone, 2026-12-15 06:07:08 UTC", _hex(epoch)),
            ("Local calendar", _hex(calendar)),
            *((f"Slot 3 at 07:30 Mon/Wed/Fri, `{name}`", _hex(protocol.repeat_alarm(
                3, 0, 7, 30, code, protocol.repeat_mask((0, 2, 4), True),
            ))) for name, code in shared.WAKE_ACTIONS.items()),
            ("Disable that TV alarm", _hex(protocol.repeat_alarm(
                3, 0, 7, 30, shared.WAKE_ACTIONS["tv"], protocol.repeat_mask((0, 2, 4), False),
            ))),
            ("Delete slot 3", _hex(protocol.delete_alarm(3))),
        )),
    )


BLOCKS.append((GUIDE, "avocado-2", render_avocado_2))


def render_atlas_lift() -> str:
    profile = richmat_profiles.ATLAS_LIFT
    labels = {
        **_BUTTON_LABELS,
        "save_zero_g": "Save Zero Gravity",
        "save_anti_snore": "Save Anti-snore",
    }
    recall, save = profile.memory[0]
    assert profile.codes is not None and profile.stop is not None
    startup = (
        (label, code, selector)
        for label, (selector, code) in zip(
            ("Exit limit mode", "Check clock presence", "Check light presence"),
            richmat_profiles.ATLAS_LIFT_INITIALIZATION,
            strict=True,
        )
    )
    commands = (
        *startup,
        *((labels[key], code, "") for key, code in profile.codes.items()),
        ("Recall Memory 1", recall, ""),
        ("Save Memory 1", save, ""),
        ("Stop", profile.stop, ""),
    )
    return _block(
        _table(("App discovery hint", "Motor refresh"), (
            (f"`{richmat_profiles.ATLAS_LIFT_SCAN_KEYWORD}`", f"{profile.motor_repeat_ms} ms"),
        )),
        _table(("Transport", "Service", "Write characteristic", "Framing"), (
            (key.upper(), f"`{route.service_uuid}`", f"`{route.write_uuid}`",
             "Nordic" if route.single else "Richmat 6E")
            for key, route in ((key, codec.TRANSPORTS[key]) for key in profile.transports)
        )),
        _table(("Action", "Nordic", "Richmat 6E"), (
            (label, _hex(codec.function(code, action=selector, single=True)),
             _hex(codec.function(code, action=selector)))
            for label, code, selector in commands
        )),
    )


BLOCKS.append((GUIDE, "atlas-lift", render_atlas_lift))
BLOCKS.extend(BEDFLEX_BLOCKS)
BLOCKS.extend(DIAMOND_MATTRESS_BLOCKS)


def render_jerome_adjustable_models() -> str:
    from custom_components.adjustable_bed.profiles import jerome_adjustable_base as jerome

    return _block(_table(
        ("Model", "Setup ID", "Memory slots", "Massage", "Light", "Alarm"),
        (
            (
                model.name,
                f"`{code}`",
                str(model.memory_slots),
                "Yes" if model.massage_off is not None else "No",
                "Yes" if model.light else "No",
                ("Repeat" if model.side_selector else "Countdown") if model.alarm else "None",
            )
            for code, model in jerome.ALL_PRODUCTS.items()
        ),
    ))


def render_jerome_adjustable_commands() -> str:
    from custom_components.adjustable_bed.beds.richmat.jerome_adjustable_base import PRESET_NAMES
    from custom_components.adjustable_bed.profiles import jerome_adjustable_base as jerome

    products = tuple(jerome.ALL_PRODUCTS.values())

    def model_names(selected: Iterable[jerome.Product]) -> str:
        names = [model.name for model in selected]
        return "All models" if len(names) == len(products) else ", ".join(names)

    rows = [
        (f"{label} {direction}", code, model_names(model for model in products if name in model.motors))
        for name, label in (("head", "Head"), ("feet", "Foot"), ("head_feet", "Head and foot"), ("lumbar", "Lumbar"))
        for direction, code in zip(("up", "down"), jerome.MOTORS[name], strict=True)
    ]
    rows += [
        ("STOP", codec.STOP, "All models"),
        ("Flat", jerome.FLAT, "All models"),
        ("Flat (long press)", jerome.FLAT_LONG_PRESS, "All models"),
    ]
    rows += [
        (f"{PRESET_NAMES[name]} {gesture}", code, model_names(model for model in products if name in model.preset_names))
        for name, codes in jerome.PRESETS.items()
        for gesture, code in zip(("recall", "save"), codes, strict=True)
    ]
    massage_rows = dict.fromkeys(row for model in products for row in model.massage.items())
    rows += [(label, code, model_names(model for model in products if model.massage.get(label) == code)) for label, code in massage_rows]
    rows += [
        (f"Massage {minutes} min", code, model_names(model for model in products if model.massage_off is not None))
        for minutes, code in jerome.MASSAGE_TIMERS.items()
    ]
    rows += [
        ("Light toggle", jerome.LIGHT_TOGGLE, "Wave after light reply"),
        ("Light off", jerome.LIGHT_OFF, "Wave after light reply"),
    ]
    return _block(_table(
        ("Control", "Models", "Nordic", "WiLinke left/default", "WiLinke right"),
        (
            (label, models, _hex(codec.encode("nordic", code)), _hex(codec.command(code)), _hex(codec.command(code, 1)))
            for label, code, models in rows
        ),
    ))


def render_jerome_adjustable_timing() -> str:
    from custom_components.adjustable_bed.profiles import jerome_adjustable_base as jerome

    return _block(
        _table(
            ("Startup", "Nordic", "WiLinke"),
            (
                (label, _hex(codec.function(code, action=action, single=True)),
                 _hex(codec.function(code, action=action)))
                for label, (action, code) in zip(
                    ("Exit mode after discovery", "Check clock", "Check light", "Check music"),
                    (jerome.EXIT_MODE, *jerome.PROBES), strict=True,
                )
            ),
        ),
        _table(
            ("Operation", "Timing"),
            (
                ("Bluetooth connection timeout", f"{jerome.CONNECT_TIMEOUT_S:g} s per attempt"),
                ("Notification subscription timeout", f"{jerome.NOTIFY_ENABLE_TIMEOUT_S:g} s"),
                ("Probes", f"Enqueued together {jerome.PROBE_DELAY_S:g} s after discovery and subscription"),
                ("Local clock", "Enqueued after the probes on models with alarms"),
                ("Pending writes", f"Idle writes start immediately. Pending writes run on the {jerome.TICK_MS} ms pump."),
                ("Movement", f"First tick after {jerome.TICK_MS} ms, then every {jerome.TICK_MS} ms"),
                ("Preset save", f"One write after {jerome.PRESET_SAVE_S:g} s"),
                ("Flat (long press)", f"One write after {jerome.FLAT_LONG_PRESS_S:g} s"),
                ("Partial notification expiry", f"{jerome.RECEIVE_EXPIRY_S:g} s"),
            ),
        ),
    )


def render_jerome_adjustable_settings() -> str:
    from custom_components.adjustable_bed.beds.richmat.jerome_alarm import RepeatAlarm
    from custom_components.adjustable_bed.beds.richmat_app import protocol
    from custom_components.adjustable_bed.profiles import jerome_adjustable_base as jerome

    alarm = RepeatAlarm.edited(1, 6, 45, jerome.PRESETS["tv"][0], (0, 2))
    return _block(_table(
        ("Setting", "Write on either transport"),
        (
            ("TV countdown, 300 minutes", " / ".join(map(_hex, codec.countdown(300, alarm.action)))),
            ("Cancel countdown", " / ".join(map(_hex, codec.countdown(0, 0)))),
            ("List repeat alarms", _hex(protocol.QUERY["alarms"])),
            ("Save slot 1, 06:45, Monday and Wednesday, TV", _hex(alarm.encode())),
            ("Disable that alarm", _hex(alarm.with_enabled(False).encode())),
            ("Delete slot 1", _hex(protocol.delete_alarm(1))),
            ("Clock, 2026-11-26 23:59:05", _hex(codec.calendar(
                datetime(2026, 11, 26, 23, 59, 5), build=codec.record_20_len
            ))),
            ("Select white light", _hex(codec.rgb(255, 255, 255))),
            *((f"Light timeout, {label}", _hex(protocol.light_timer(seconds)))
              for label, seconds in jerome.LIGHT_TIMERS.items()),
        ),
    ))


BLOCKS += [
    (GUIDE, "jerome-adjustable-models", render_jerome_adjustable_models),
    (GUIDE, "jerome-adjustable-commands", render_jerome_adjustable_commands),
    (GUIDE, "jerome-adjustable-timing", render_jerome_adjustable_timing),
    (GUIDE, "jerome-adjustable-settings", render_jerome_adjustable_settings),
]


def _mlily0_released_presets() -> dict[tuple[str, int], list[str]]:
    """Each press-only Mode preset and its code, with the products that have it."""
    rows: dict[tuple[str, int], list[str]] = {}
    for p in mlily156.PROFILES.values():
        mode = {mlily156.ACTIONS[i][0]: mlily156.ACTIONS[i][1] for i in p.row[3]}
        for name in p.released_presets:
            rows.setdefault((name, mode[name]), []).append(p.row[0])
    return rows


def render_mlily0() -> str:
    return _block(
        _table(("Product", "Actuators", "Alarm targets", "Repeat"), (
            (p.row[0], ", ".join(mlily156.ACTIONS[i][0] for i in p.row[1]),
             ", ".join(mlily156.ACTIONS[i][0] for i in p.row[4]) or "none",
             "once / daily" if p.row[10] else "once")
            for p in mlily156.PROFILES.values()
        )),
        _table(("Action", "Code", "Save", "Framed", "Products"), (
            (name, f"`{short:02X}`", f"`{save:02X}`" if save is not None else "none",
             _hex(codec.function(short, action="deviceFunctionItem" + name)),
             ", ".join(p.row[0] for p in mlily156.PROFILES.values()
                       if any(i in group for group in p.row[1:6])) or "global")
            for i, (name, short, save) in enumerate(mlily156.ACTIONS)
        )),
        "Mode presets that send STOP when released, with no side:",
        _table(("Action", "Framed", "Nordic", "Products"), (
            (name,
             " then ".join(_hex(codec.function(c)) for c in (code, codec.STOP)),
             " then ".join(f"`{c:02X}`" for c in (code, codec.STOP)),
             ", ".join(products))
            for (name, code), products in _mlily0_released_presets().items()
        )),
        _table(("Setting", "Frames"), (
            ("300 minutes, memory 1", " / ".join(_hex(b) for b in codec.countdown(300, 0x2E))),
            ("Cancel", " / ".join(_hex(b) for b in codec.countdown(0, 0))),
            ("Once", _hex(codec.frame(codec.BED, 0x14, 0, 0xFE))),
            ("Daily", _hex(codec.frame(codec.BED, 0x14, 1, 0xFE))),
            ("Clock, 12:34:56", " / ".join(_hex(b) for b in (
                codec.frame(codec.BED, 0x13, 12, 34), codec.frame(codec.BED, 0x14, 56, 0xFF)))),
        )),
        "Music card ("
        + ", ".join(p.row[0] for p in mlily156.PROFILES.values() if p.music)
        + "), with no side:",
        _table(("Control", "Framed", "Nordic"), (
            *((label,
               " then ".join(_hex(codec.function(c)) for c in (code, codec.STOP)[:1 + releases]),
               " then ".join(f"`{c:02X}`" for c in (code, codec.STOP)[:1 + releases]))
              for label, code, releases in mlily156.MUSIC_KEYS.values()),
            *((name, frame, frame) for name, frame in (
                ("Music volume 8 (0 to 15)", _hex(codec.frame(
                    codec.BED, mlily156.MUSIC_SETTING, mlily156.MUSIC_VOLUME, 8))),
                *((f"Music massage: {option.capitalize()}", _hex(codec.frame(
                    codec.BED, mlily156.MUSIC_SETTING, mlily156.MUSIC_SYNC, level)))
                  for level, option in enumerate(mlily156.MUSIC_SYNC_LEVELS)),
            )),
        )),
    )


BLOCKS.append((GUIDE, "mlily0-commands", render_mlily0))


# Additional MLILY 1.0.3 controls that use a shared entity, by its name.
_MLILY_CLASSIC_SHARED = {
    "intensity_up": "Massage intensity up", "intensity_down": "Massage intensity down",
    "head_toggle": "Massage head toggle", "foot_toggle": "Massage foot toggle",
    "massage_toggle": "Massage toggle", "child_lock": "Child lock",
    "sync_on": "Synchronized movement on", "sync_off": "Synchronized movement off",
}


def render_mlily_classic() -> str:
    rows: dict[tuple[str, str, str], list[str]] = {}
    for code, faceplate in mlily_classic.FACEPLATES.items():
        actions: dict[str, mlily_classic.Action | None] = {}
        for label, directions in (
            ("Back", faceplate.back), ("Legs", faceplate.legs), ("Back and legs", faceplate.both),
        ):
            if directions:
                actions[f"{label} up"], actions[f"{label} down"] = directions
        for label, preset in (
            ("Zero gravity", faceplate.zero_g), ("Anti-snore", faceplate.anti_snore),
            ("TV position", faceplate.tv), ("Lounge position", faceplate.lounge),
            *((f"Memory {i}", p) for i, p in enumerate(faceplate.memories, 1)),
        ):
            if preset:
                actions[label], actions[f"Save {label.lower()}"] = preset.recall, preset.save
        for label, action in (
            ("Flat", faceplate.flat), ("Under-bed light toggle", faceplate.light),
            ("Massage mode", faceplate.massage_mode), ("Massage off", faceplate.massage_off),
            ("Reset bed settings", faceplate.reset),
            *((f"Massage timer ({minutes} minutes)", action) for minutes, action in faceplate.timer if not faceplate.popup),
        ):
            if action:
                actions[label] = action
        for direction, levels in (("up", faceplate.massage_up), ("down", faceplate.massage_down)):
            if levels:
                actions[f"Head massage {direction}"], actions[f"Foot massage {direction}"] = levels
        extras = dict(faceplate.additional)
        names = {
            **{f"{axis}_{way}": f"{label} {way}" for axis, label in mlily_classic.AXIS_LABELS.items()
               for way in ("up", "down")},
            **{key: label for key, (label, _kind) in mlily_classic.EXTRA_LABELS.items()},
            **{f"{key}_save": f"Save {label.lower()}" for key, (label, _kind) in mlily_classic.EXTRA_LABELS.items()},
            **_MLILY_CLASSIC_SHARED,
        }
        # A key without a name (the music lock) is not offered.
        for key, action in extras.items():
            if key in names:
                actions[names[key]] = action
        for label, action in actions.items():
            if action is None:
                continue
            note = " (long press only)" if any(
                extras.get(key) is action for key in faceplate.long_only
            ) else ""
            row = (
                label + note,
                "—" if action.raw_only else _hex(classic_frames.control(action.payload(raw=False), "FRAMED")),
                _hex(classic_frames.control(action.payload(raw=True), "RAW")),
            )
            rows.setdefault(row, []).append(code)
    return _block(
        _table(("Action", "P1", "P2", "Remote layouts"), (
            (*row, ", ".join(codes)) for row, codes in rows.items()
        )),
        _table(("Direct setting", "P1 and P2"), (
            ("Y6RM massage popup toggle", _hex(classic_frames.massage_popup("toggle"))),
            *((f"Y6RM massage timer, {minutes} minutes", _hex(codec.command(opcode)))
              for minutes, opcode in mlily_classic.Y6RM_TIMERS.items()),
            *((f"{code} timer slider, off", _hex(codec.command(opcode)))
              for code, opcode in mlily_classic.SLIDER_OFF.items()),
            *((f"D1RM and D9RM timer slider, {minutes // 60} hours", _hex(codec.command(opcode)))
              for minutes, opcode in mlily_classic.SLIDER_TIMERS.items()),
            ("Alarm capability probe", _hex(classic_frames.ALARM_QUERY)),
            ("Alarm in 90 minutes, memory 1", " / ".join(_hex(p) for p in codec.countdown(90, 0x2E))),
            ("Cancel alarm", " / ".join(_hex(p) for p in codec.countdown(0, 0))),
            ("LED capability probe", _hex(classic_frames.LAMP_QUERY)),
            ("LED timeout at 300 seconds", _hex(codec.light_timer(300 >> 8, 300))),
            ("LED color #123456", _hex(codec.rgb(0x12, 0x34, 0x56))),
            ("Aroma capability probe", _hex(classic_frames.AROMA_QUERY)),
            ("Aroma mode 2 at 60 minutes, mode 3 at 1 minute and pause at 12 hours",
             " / ".join(_hex(classic_frames.aroma(opcode, value))
                        for opcode, value in ((0x1B, 60), (0x1C, 1), (0x1D, 12)))),
        )),
    )


def render_mlily_classic_timing() -> str:
    return _block(_table(("Operation", "Timing", "P1", "P2"), (
        ("Startup after notification subscription", f"{classic_frames.STARTUP_MS} ms",
         _hex(classic_frames.INITIALIZE), "No initializer"),
        ("Default movement refresh", f"{classic_frames.TICK_MS} ms", "Repeat action", "Repeat action"),
        ("Movement refresh for TWRM or MLRM device names", f"{classic_frames.FAST_TICK_MS} ms",
         "Repeat action", "Repeat action"),
        ("P2 movement refresh for 6BRM device names",
         f'{classic_frames.worker_interval("6BRM", "RAW", rise=True)} ms', "Use default", "Repeat action"),
        ("End held movement", f"{classic_frames.HELD_RELEASE_MS} ms",
         _hex(classic_frames.release("FRAMED")), _hex(classic_frames.release("RAW"))),
        ("End one-shot preset or control", f"{classic_frames.TAP_RELEASE_MS} ms",
         _hex(classic_frames.release("FRAMED")), _hex(classic_frames.release("RAW"))),
        ("End a long-press-only control", f"{classic_frames.HELD_RELEASE_MS} ms",
         _hex(classic_frames.release("FRAMED")), "No end"),
        ("Settings capability probes", f"{classic_frames.QUERY_SPACING_MS} ms apart", "Direct", "Direct"),
        ("Alarm countdown writes", f"{classic_frames.ALARM_SPACING_MS} ms apart", "Direct", "Direct"),
        ("Aroma timer writes", f"{classic_frames.SETTINGS_SPACING_MS} ms apart", "Direct", "Direct"),
    )))


BLOCKS += [
    (GUIDE, "mlily-classic-commands", render_mlily_classic),
    (GUIDE, "mlily-classic-timing", render_mlily_classic_timing),
]


def render_dynasty_commands() -> str:
    catalog = load_catalog("dynasty")
    rows = sorted({
        (control.label, control.short_old or control.short or "", control.short or "", control.long or "")
        for layout, model in catalog.models.items() if layout not in ("TEST", "RMCS", "WFRM", "FWRM")
        for control in model.controls if control.status in (1, 2, 3)
        and (control.short or control.short_old or control.long)
    })
    return _block(_table(
        ("Bound resource", "RAW short operand", "Current short operand", "Long operand"),
        ((f"`{label}`", *(f"`{cell}`" if cell else "None" for cell in values)) for label, *values in rows),
    ))


def render_dynasty_timing() -> str:

    return _block(_table(
        ("Path", "Schedule"),
        (
            ("Ordinary refresh", f"{classic_frames.TICK_MS} ms"),
            ("TWRM / MLRM actual name", f"{classic_frames.FAST_TICK_MS} ms"),
            ("RAW 6BRM actual name", f"{classic_frames.worker_interval("6BRM", "RAW", rise=True)} ms"),
            ("FRAMED initialization", f"write after subscribing, then wait {classic_frames.STARTUP_MS} ms"),
            ("Held release", f"{classic_frames.HELD_RELEASE_MS} ms"),
            ("Short/long release", f"{classic_frames.TAP_RELEASE_MS} ms"),
            ("Timeout zero", _hex(dynasty_frames.lamp_timeout(0))),
            ("Timeout maximum", _hex(dynasty_frames.lamp_timeout(300))),
        ),
    ))



BLOCKS += [(GUIDE, "dynasty-commands", render_dynasty_commands), (GUIDE, "dynasty-timing", render_dynasty_timing)]


BLOCKS += _muuegm.BLOCKS


def render_silksnow_products() -> str:
    return _block(_table(("Product key", "Label", "Manual", "Massage", "Presets", "Split / alarm list", "Fan / heat", "Light", "RGB", "Repeating clock", "Sides"), (
        (f"`{key}`", row[0], *(", ".join(f"{silksnow.ACTIONS[i][0]} ({_hex(codec.function(silksnow.ACTIONS[i][1], single=True))})" for i in group) or "none" for group in row[1:6]), *("yes" if row[i] else "no" for i in (6, 7, 10, 11)))
        for key in silksnow.CHOICES for row in (silksnow.PROFILES[key].row,)
    )))


def render_silksnow_commands() -> str:
    return _block(_table(("Action", "Raw", "Framed, left", "Program"), (
        (name, _hex(codec.function(short, single=True)), _hex(codec.function(short, action="deviceFunctionItem" + name)), "n/a" if long is None else _hex(codec.function(long)))
        for name, short, long in silksnow.ACTIONS
        if name != "None"
    )))


def render_silksnow_settings() -> str:
    rows = [(action, _hex(codec.function(code, action=action))) for action, code in (("deviceFunctionItemExitLimit", 0), ("deviceFunctionItemCheckClock", 1), ("deviceFunctionItemCheckLight", 1), ("deviceFunctionItemCheckMusic", 1))]
    rows += [("RGB power on", _hex(codec.record_20_len(4, 4, 1, (0, 1)))), ("RGB power off", _hex(codec.record_20_len(4, 4, 1, (0, 0)))), ("RGB color 18, 52, 86", _hex(codec.record_20_len(4, 1, 1, (0, 18, 52, 86)))), ("RGB timer 300 minutes", _hex(codec.record_20_len(4, 2, 1, (0, 1, 44)))), ("RGB scroll", _hex(codec.record_20_len(4, 5, 1, (0, 2, 4)))), ("RGB cycling", _hex(codec.record_20_len(4, 5, 1, (0, 1, 3)))), ("RGB breathe", _hex(codec.record_20_len(4, 6, 1, (0,)))), ("White color 18, 52, 86 (one write)", _hex(codec.rgb(18, 52, 86))), ("White timer 300 seconds", _hex(codec.light_timer(1, 44))), ("White always on", _hex(codec.light_timer(255, 255))), ("Cancel legacy clock, low then high", "; ".join(_hex(frame) for frame in codec.countdown(0, 0))), ("List repeating alarms", _hex(codec.record_20_len(5, 1, 0, (0,)))), ("Delete alarm 1", _hex(codec.record_20_len(5, 2, 1, (1,)))), ("Local calendar example", _hex(codec.calendar(datetime(2026, 11, 27, 8, 30, 15))))]
    rows += [
        (
            "Set legacy alarm to zero gravity in 300 minutes, low then high",
            "; ".join(_hex(frame) for frame in codec.countdown(
                300, silksnow.PROFILES["niscobaseplus"].alarm_actions["zero_g"]
            )),
        ),
        (
            "Set repeating alarm 1 to zero gravity at 07:30 on Monday and Sunday",
            _hex(codec.record_20_len(
                5, 1, 1, (1, 0, 7, 30, silksnow.PROFILES["nisconup300"].alarm_actions["zero_g"], 0x83)
            )),
        ),
    ]
    return _block(_table(("Setting", "Frame"), rows))


BLOCKS += [(GUIDE, "silksnow-products", render_silksnow_products), (GUIDE, "silksnow-commands", render_silksnow_commands), (GUIDE, "silksnow-settings", render_silksnow_settings)]

from scripts.codec_docs._purely_sleep import BLOCKS as PURELY_SLEEP_BLOCKS  # noqa: E402

BLOCKS.extend(PURELY_SLEEP_BLOCKS)

BLOCKS += _motionflex.BLOCKS


BLOCKS.append((GUIDE, "innova-control", render_innova_control))


BLOCKS.extend(MYSIDE_BLOCKS)
BLOCKS.extend(_aminach_control.BLOCKS)


def render_topcare() -> str:
    profile = richmat_profiles.TOPCARE
    assert profile.codes is not None and profile.motor_repeat_ms is not None
    commands = (
        *((key, code, "") for key, code in profile.codes.items()),
        ("stop", codec.STOP, ""),
        *((action, code, action) for action, code in richmat_profiles.TOPCARE_INITIALIZATION),
    )
    return _block(
        _table(("Scan keyword (case-sensitive contains)", "Held refresh"), (
            (richmat_profiles.TOPCARE_SCAN_KEYWORD, f"{profile.motor_repeat_ms} ms"),
        )),
        _table(("Service", "Write", "Declared notify", "Encoding"), (
            (f"`{route.service_uuid}`", f"`{route.write_uuid}`", f"`{route.notify_uuid}`",
             "Single byte" if route.single else "Framed")
            for route in (codec.TRANSPORTS[key] for key in profile.transports)
        )),
        _table(("Action", "Nordic (single byte)", "W1–W5 (framed)"), (
            (name, _hex(codec.function(code, action=action, single=True)),
             _hex(codec.function(code, action=action)))
            for name, code, action in commands
        )),
    )


BLOCKS.append((GUIDE, "topcare", render_topcare))

from scripts.codec_docs import _comfort_bed  # noqa: E402

BLOCKS.append((GUIDE, "comfort-bed", _comfort_bed.render))

from scripts.codec_docs import _flexx_motion  # noqa: E402

BLOCKS.append((GUIDE, "flexx-motion", _flexx_motion.render))

from scripts.codec_docs import _flexx_link  # noqa: E402

BLOCKS.append((GUIDE, "flexx-link", _flexx_link.render))


def render_aeroflex_bed() -> str:
    def role_rows():
        for key in aeroflex_bed.ROUTES:
            route = codec.TRANSPORTS[key]
            yield (
                aeroflex_bed.ROUTE_LABELS[key],
                f"`{route.service_uuid}`",
                f"`{route.write_uuid}`",
                f"`{route.notify_uuid}`",
            )

    def bindings(name: str, *, raw: bool) -> dict[str, tuple[str, str]]:
        layout = aeroflex_layout(name, raw=raw)
        commands: dict[str, tuple[str, str]] = {}

        def add(key: str, label: str, code: aeroflex_bed.Code | None) -> None:
            if code is not None:
                wire = "nordic" if raw else "wilinke"
                commands[key] = label, _hex(codec.encode(wire, code.operand(raw=raw)))

        for key, code in layout.movement.items():
            if key not in layout.actions:
                add(key, key.replace("_", " ").capitalize(), code)
        for key, preset in (
            *layout.presets.items(),
            *((f"memory_{slot}", preset) for slot, preset in enumerate(layout.memory, 1)),
        ):
            if preset is not None:
                label = key.replace("_", " ")
                add(key, label.capitalize(), preset.recall)
                add(f"save_{key}", f"Save {label}", preset.save)
        for key, code in layout.massage_for(raw=raw).items():
            add(key, key.replace("_", " ").capitalize(), code)
        timers = aeroflex_bed.MASSAGE_MINUTES if name in aeroflex_bed.LAYOUTS and layout.massage else layout.timers
        for minutes, code in timers.items():
            add(f"massage_{minutes}", f"Massage for {minutes} minutes", code)
        if not raw or layout.raw_light:
            add("light", "Under-bed light toggle", layout.light)
        add("light_off", "Turn off under-bed light", layout.light_off)
        add("massage_off", "Turn off massage", layout.massage_off)
        for key, action in layout.actions.items():
            label = action.label + (" (Head selected)" if action.head_only else "")
            add(key, label, action.code)
            add(f"save_{key}", f"Save {label.lower()}", action.save)
        return commands

    rows: dict[tuple[str, str, str], set[str]] = {}
    for name in aeroflex_bed.LAYOUT_LABELS:
        framed, raw = bindings(name, raw=False), bindings(name, raw=True)
        for key in framed.keys() | raw.keys():
            label = (framed.get(key) or raw[key])[0]
            framed_value = framed[key][1] if key in framed else "Unavailable"
            raw_value = raw[key][1] if key in raw else "Unavailable"
            rows.setdefault((label, framed_value, raw_value), set()).add(name)

    return _block(
        _table(("Receiver priority", "Service", "Write", "Receive"), role_rows()),
        _table(("Control", "WiLinke", "Nordic UART", "Layouts"), (
            ("Startup", _hex(classic_frames.INITIALIZE), "None", "All"),
            ("Touch release", _hex(codec.command(codec.STOP)), _hex(bytes((codec.STOP,))), "All"),
            *((*row, ", ".join(sorted(layouts))) for row, layouts in sorted(rows.items())),
        )),
        _table(("Settings command", "WiLinke and Nordic UART"), (
            ("Alarm capability probe", _hex(classic_frames.ALARM_QUERY)),
            ("Alarm in one minute, TV position", " / ".join(_hex(p) for p in codec.countdown(1, 0x58))),
            ("Cancel alarm", " / ".join(_hex(p) for p in codec.countdown(0, 0))),
            ("LED capability probe", _hex(classic_frames.LAMP_QUERY)),
            ("LED timeout at 300 seconds", _hex(codec.light_timer(300 >> 8, 300))),
            ("LED color #01DDFF", _hex(codec.rgb(1, 221, 255))),
            ("Aroma capability probe", _hex(classic_frames.AROMA_QUERY)),
            ("Aroma modes 2 and 3 at 1 and 60 minutes, mode 3 pause at 12 hours",
             " / ".join(_hex(classic_frames.aroma(opcode, value))
                        for opcode, value in ((0x1B, 1), (0x1C, 60), (0x1D, 12)))),
        )),
    )


BLOCKS.append((GUIDE, "aeroflex-bed", render_aeroflex_bed))


def render_axisdrive_motion() -> str:
    from custom_components.adjustable_bed.profiles.axisdrive import APP

    labels = (
        "Head up", "Head down", "Foot up", "Foot down", "Head and foot up", "Head and foot down",
    )
    rows = []
    for label, button in zip(labels, load_catalog(APP).models["B6RM"].controls, strict=True):
        operand = classic_frames.decode_resource(button.short)
        assert operand is not None
        rows.append((label, _hex(classic_frames.control(operand, "RAW")),
                     _hex(classic_frames.control(operand, "FRAMED"))))
    rows.append(("Release", _hex(classic_frames.release("RAW")), _hex(classic_frames.release("FRAMED"))))
    return _block(_table(("B6RM control", "P1", "P2"), rows))


BLOCKS.append((GUIDE, "axisdrive-motion", render_axisdrive_motion))

from scripts.codec_docs import _nordic_ergo  # noqa: E402

BLOCKS.append((GUIDE, "nordic-ergo", _nordic_ergo.render))

from scripts.codec_docs import _gmmotors_302  # noqa: E402

BLOCKS.append((GUIDE, "gmmotors-302", _gmmotors_302.render))

from scripts.codec_docs import _xpbase  # noqa: E402

BLOCKS.append((GUIDE, "xpbase", _xpbase.render))
