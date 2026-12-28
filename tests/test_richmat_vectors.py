"""Every Richmat profile's frozen frames pass through the shared codec byte for byte."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.adjustable_bed.beds.galaxy.catalog import ACTIONS as GALAXY_ACTIONS
from custom_components.adjustable_bed.beds.goodvibe import controller as goodvibe_bed
from custom_components.adjustable_bed.beds.goodvibe import protocol as goodvibe
from custom_components.adjustable_bed.beds.goodvibe.catalog import ACTIONS as GOODVIBE_ACTIONS
from custom_components.adjustable_bed.beds.hjbed import protocol as hj
from custom_components.adjustable_bed.beds.hjbed.catalog import ACTIONS
from custom_components.adjustable_bed.beds.leggett.lp_legacy_profiles import (
    LP_LEGACY_PROFILE_CODES,
    get_lp_legacy_profile,
)
from custom_components.adjustable_bed.beds.okimiki import protocol as okimiki
from custom_components.adjustable_bed.beds.richmat_classic import protocol as classic
from custom_components.adjustable_bed.beds.richmat_classic.page_app import (
    SELF_TEST_QUERY,
    SELF_TEST_START,
    SELF_TEST_STOP,
)
from custom_components.adjustable_bed.beds.richmat_mh import controller as mh_bed
from custom_components.adjustable_bed.beds.richmat_mh import protocol as mh
from custom_components.adjustable_bed.beds.richmat_mh import thomas as thomas_bed
from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.beds.ruf_richmat import controller as ruf_richmat
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import lp_control, majestichome
from custom_components.adjustable_bed.profiles import richmat as profiles
from custom_components.adjustable_bed.profiles.bobpowerbase import WIRE as BOB_WIRE
from custom_components.adjustable_bed.profiles.okimiki import CATALOG as OKIMIKI_CATALOG
from custom_components.adjustable_bed.profiles.okimiki import CONTROLS as OKIMIKI_CONTROLS
from custom_components.adjustable_bed.profiles.okimiki import WIRE as OKIMIKI_WIRE
from custom_components.adjustable_bed.profiles.richmat_page_apps import APPS as PAGE_APPS
from custom_components.adjustable_bed.profiles.richmat_page_apps import FAN_TIMER_LAYOUTS
from custom_components.adjustable_bed.profiles.richmat_remote_apps import APPS as REMOTE_APPS
from custom_components.adjustable_bed.profiles.richmat_remote_apps import (
    controls as remote_controls,
)
from custom_components.adjustable_bed.profiles.richmat_remote_apps import (
    products as remote_products,
)
from custom_components.adjustable_bed.profiles.richmat_resource_apps import APPS as RESOURCE_APPS
from tests.richmat_vectors import FROZEN_FRAMES


def test_atlas_lift_frozen_vectors() -> None:
    """Both encodings use the shared codec, including the three function prefixes."""
    vectors = json.loads(
        (Path(__file__).parent / "fixtures/atlas_lift_vectors.json").read_text()
    )["commands"]
    selectors = {
        "Exit-limit initialization": "deviceFunctionItemExitLimit",
        "Clock capability query": "deviceFunctionItemCheckClock",
        "Light capability query": "deviceFunctionItemCheckLight",
    }
    assert len(vectors) == 36
    for action, vector in vectors.items():
        for framing, single in (("nordic", True), ("framed", False)):
            assert codec.function(
                vector["opcode"], action=selectors.get(action, ""), single=single
            ) == bytes.fromhex(vector[framing]), (action, framing)

FIXED_ROUTES = {
    **{profile.key: profile for profile in profiles.RICHMAT.values()},
    "bedtech": profiles.BEDTECH,
    "leggett_wilinke": profiles.LEGGETT_WILINKE,
}
PROFILES = {
    **FIXED_ROUTES,
    **{profile.key: profile for profile in profiles.BEDTECH_APP_PROFILES.values()},
    "hjbed": profiles.HJBED,
    "richmat_app": profiles.RICHMAT_APP,
    "eshine": profiles.ESHINE,
    "goodvibe": profiles.GOODVIBE,
    "mlily": profiles.MLILY,
    "majestichome": majestichome.catalog("FARM").wire,
    "bobpowerbase": BOB_WIRE,
    "galaxy": profiles.GALAXY,
    **{app.key: app.wire for app in REMOTE_APPS.values()},
    "okimiki": OKIMIKI_WIRE,
    "leggett_lp_legacy": profiles.LP_LEGACY,
    # Every motor, the massage page and the light: the broadest choice.
    "lp_control": lp_control.profile("pillow_head_lumbar_feet", massage=True, light=True),
    **{profile.key: profile for profile in profiles.RICHMAT_MH.values()},
    **{profile.key: profile for profile in profiles.RICHMAT_CLASSIC.values()},
}

_NISCO_QUERY_IDS = (
    "N.C1[108]",
    "N.C1[109]",
    "N.C1[110]",
    "N.C1[112]",
    "N.C1[113]",
    "N.C1[114]",
    "N.C1[116]",
    "N.C1[117]",
    "N.C1[118]",
    "N.C1[119]",
    "N.C1[120]",
    "N.C1[121]",
    "N.C1[122]",
    "N.C1[123]",
    "N.C1[124]",
    "N.C1[101]:phase1",
    "N.C1[101]:phase2",
    "N.C1[106]",
    "N.C1[107]",
)


def _nisco_query_addendum() -> dict[str, dict]:
    path = Path(__file__).parent / "fixtures/richmat_nisco_supreme/nisco_query_addendum.json"
    rows = json.loads(path.read_text())
    assert tuple(row["source_id"] for row in rows) == _NISCO_QUERY_IDS
    assert sum(row["provenance_kind"] == "accepted_finalized_literal" for row in rows) == 15
    assert sum(row["provenance_kind"] == "accepted_formula_expansion" for row in rows) == 4
    return {row["source_id"]: row for row in rows}


def _is_rgb_pair(data: bytes) -> bool:
    return len(data) == 10 and data[:3] == b"\x6e\x0c\xff" and data[5:7] == b"\x6e\x0d"


def _decode(data: bytes) -> bytes:
    """Rebuild a literal through the codec encoder its layout names."""
    if len(data) == 1:
        return codec.encode("nordic", data[0])
    if data[0] == 0x04:
        return codec.strip(data[2], data[5:-3])
    if len(data) == 5 and data[1] == 0x01 and data[0] in (0x6E, 0x55, 0xAA):
        return codec.command(data[3], data[2], header=data[0])
    if _is_rgb_pair(data):
        return codec.rgb(data[3], data[7], data[8])
    if data[0] == codec.BED and data[1] == len(data) and data[2] == 0x20:
        return codec.record_20_len(data[3], data[4], data[5], data[6:-1])
    if len(data) >= 7 and data[0] == codec.BED and data[1] == 0x20 and data[2] == len(data):
        return codec.record_20_len(data[3], data[4], data[5], data[6:-1])
    return codec.frame(*data[:-1])


def _fixed_census(profile: profiles.RichmatProfile) -> set[str]:
    codes = {*(profile.codes or {}).values(), *(c for slot in profile.memory for c in slot)}
    frames = {profile.frame(code).hex() for code in {*codes, profile.stop} if code is not None}
    if profile is profiles.RICHMAT["wilinke"]:
        # Compatibility STOP, GGRM catalog taps and both light packet families.
        frames |= {
            profile.frame(code).hex() for code in (codec.COMPAT_STOP, *profiles.GGRM_ACTIONS)
        }
        frames |= {codec.strip(0x04, bytes((on,))).hex() for on in (0x00, 0x02)}
        frames |= {codec.strip(0x02, minutes.to_bytes(2, "big")).hex() for minutes in range(31)}
        frames |= {codec.frame(codec.BED, 0x0A, 0x00, 0x01).hex()}
        frames |= {codec.light_timer(*divmod(s, 256)).hex() for s in range(0, 301, 60)}
    return frames


# RUF and Richmat session frames beyond the MH queries: the VER2 init, the music query
# and the calendar alarm query, per app as RufRichmatController sends them.
_CALENDAR_QUERY = bytes.fromhex("6e2008050100009c")
_RUF_RICHMAT_QUERIES: dict[str, set[bytes]] = {
    "ruf": {*ruf_richmat.INIT_VER2, ruf_richmat.MUSIC_QUERY},
    "wsilver2": {ruf_richmat.MUSIC_QUERY, _CALENDAR_QUERY},
    "americanstar": {*ruf_richmat.INIT_VER2, ruf_richmat.MUSIC_QUERY, _CALENDAR_QUERY},
    "bailey2": {*ruf_richmat.INIT_VER2, ruf_richmat.MUSIC_QUERY, _CALENDAR_QUERY},
    "tx": {_CALENDAR_QUERY},
    **dict.fromkeys(
        ("rmbed", "rm_smart_bed"),
        {*ruf_richmat.INIT_VER2, ruf_richmat.MUSIC_QUERY, _CALENDAR_QUERY},
    ),
}


def _mh_census(app: str) -> set[str]:
    if app == "thomas":
        return {
            mh.TX_VERSION.hex(),
            mh.stop_frame().hex(),
            *(frame.hex() for frames in thomas_bed.INIT.values() for frame in frames),
            *(frame.hex() for frame in mh.TX_ALARM_CANCEL),
            mh.control_frame(0x75).hex(),
            mh.snore_frame(0).hex(),
            mh.snore_frame(0x46).hex(),
            mh.light_timer_frame(0).hex(),
            mh.light_timer_frame(900).hex(),
            mh.rgb_frame(0x12, 0x34, 0x56).hex(),
            *(frame.hex() for frame in mh.alarm_frames(350, 0x2E)),
            *(frame.hex() for frame in mh.clock_frames(7, 21, 30)),
            codec.record_20_len(1, 3, 1, (1, 0, 25)).hex(),
            codec.record_20_len(2, 1, 1, (2, 5)).hex(),
            *(
                mh.control_frame(code).hex()
                for layout in thomas_bed.app.LAYOUTS.values()
                for surface in (layout.standard, layout.first, layout.second)
                if surface is not None
                for code in (
                    *(code for _, code in surface.buttons),
                    surface.factory_reset,
                    surface.combined_up,
                )
                if code is not None
            ),
            *(
                mh.control_frame(control.code).hex()
                for key in mh_bed.selectable_models(app)
                if (model := thomas_bed.load_model(key)) is not None
                for control in model.controls
            ),
        }
    if app == "fafacasa":
        return {
            frame.hex()
            for frame in (
                mh.stop_frame(), mh.TX_EXIT_ONE_MIN, mh.TX_ALARM, mh.TX_LED, mh.TX_AROMA,
                mh.TX_MATTRESS, *mh.TX_ALARM_CANCEL,
                *(
                    mh.control_frame(control.code)
                    for model in catalog(app).values()
                    for control in model.controls
                ),
            )
        }
    queries = {*mh.INIT_VER0, *mh.INIT_VER1, mh.TX_VERSION, mh.TX_SPEECH, *mh.TX_ALARM_CANCEL}
    if app in {"nisco", "mlily_supreme"}:
        # These apps retain the schedule slots without excluded accessory writes.
        queries.difference_update({mh.TX_AROMA, mh.TX_SPEECH})
    queries |= _RUF_RICHMAT_QUERIES.get(app, set())
    queries |= {mh.TX_START_DETECTION, mh.TX_STOP_DETECTION}
    if app == "posh_lavish":
        queries -= {mh.TX_SPEECH}
        return {frame.hex() for frame in queries} | {
            mh.stop_frame(mode).hex() for mode in (0, 1, 2)
        } | {
            mh.control_frame(control.code).hex()
            for model_id in mh_bed.selectable_models(app)
            if (model := mh_bed.load_model(app, model_id)) is not None
            for control in model.controls
        }
    codes = {
        mh.BTN_LED_OFF_CODE,
        mh.SMART_SET_LOCK_CODE,
        mh_bed.FLAT_CODE,
        mh_bed.LIGHT_TOGGLE_CODE,
    }
    for model_id in mh_bed.selectable_models(app):
        model = mh_bed.load_model(app, model_id)
        assert model is not None
        codes |= {control.code for control in model.controls}
    return (
        {mh.stop_frame().hex()}
        | {query.hex() for query in queries}
        | {mh.control_frame(code).hex() for code in codes}
    )


def _hjbed_census() -> set[str]:
    frames = {hj.control_mode(mode).hex() for mode in (None, 0, 2)}
    frames |= {hj.function("deviceFunctionItemExitLimit", 0, 0, False).hex()}
    frames |= {hj.query_alarms().hex(), *(frame.hex() for frame in hj.clock(0, 0))}
    for enum in ("Clock", "Light", "Music"):
        frames.add(hj.function(f"deviceFunctionItemCheck{enum}", 1, 0, False).hex())
    for side in (0, 1):
        frames.add(hj.function("deviceFunctionItemStop", codec.STOP, side, False).hex())
        for action in ACTIONS.values():
            for code in (action.code, action.save_code):
                if code is not None:
                    frames.add(hj.function(action.enum, code, side, False).hex())
    return frames


def _eshine_census() -> set[str]:
    """Every code, STOP and setup's ExitLimit, framed and bare."""
    codes = {*(profiles.ESHINE.codes or {}).values(), profiles.ESHINE.stop}
    frames = {
        codec.function(code, action=action, single=single)
        for single in (False, True)
        for code, action in ((0, "deviceFunctionItemExitLimit"), *((code, "") for code in codes))
    }
    return {frame.hex() for frame in frames}


def _goodvibe_census() -> set[str]:
    """Every fixed frame on both framings: startup, catalog actions, STOP, the
    substituted and light-off commands, massage countdowns and settings queries.

    Light durations, colours, alarms, snore values and time sync are parameterized.
    """
    frames = {*goodvibe.QUERIES.values(), *goodvibe.clock(0, 0)}
    frames |= {goodvibe.snore_switch(enabled) for enabled in (False, True)}
    for single in (False, True):
        frames |= {
            codec.function(code, action=action, single=single)
            for action, code in goodvibe_bed.STARTUP
        }
        for side in (0, 1, 2):
            frames |= {
                codec.function(code, side, single=single)
                for code in (
                    profiles.GOODVIBE.stop,
                    0,
                    goodvibe.LIGHT_OFF,
                    *goodvibe.MASSAGE_TIMER.values(),
                )
            }
            frames |= {
                goodvibe.action_frame(action, side, single, long)
                for action in GOODVIBE_ACTIONS.values()
                for long in (False, True)
            }
    return {frame.hex() for frame in frames}


def _galaxy_census() -> set[str]:
    """Every catalog action on both framings and all three side operands."""
    return {
        goodvibe.action_frame(action, side, single, long).hex()
        for action in GALAXY_ACTIONS.values()
        if not action.local
        for side in (0, 1, 2)
        for single in (False, True)
        for long in (False, True)
    }


def _remote_app_census(app: str) -> set[str]:
    """Every button on both framings and each product's sides, STOP and the startup queries."""
    single = {codec.STOP, 0x75, 0, 1}
    framed = {(codec.STOP, 0)}
    for remote in remote_products(app).values():
        for control in remote_controls(remote).values():
            framed |= {
                (code, side)
                for code in (control.code, control.save, codec.STOP) if code
                for side in range(remote.sides)
            }
            single.add(control.code if control.nordic is None else control.nordic)
            if control.save:
                single.add(control.save if control.nordic_save is None else control.nordic_save)
    queries = {"ExitLimit": 0, "CheckClock": 1, "CheckLight": 1}
    return {
        *(codec.function(code, single=True).hex() for code in single),
        *(codec.function(code, side).hex() for code, side in framed),
        *(codec.function(code, action=f"deviceFunctionItem{name}").hex() for name, code in queries.items()),
    }


def _classic_census() -> set[str]:
    """The classic apps' fixed frames, in mode 0.

    Catalog controls are data: each is ``codec.command(operand, mode)`` for an
    operand and mode its layout ships. The accepted reports freeze 127 of the 206
    operand and mode pairs, so the census covers the frames no catalog selects.
    """
    frames = {classic.release("RAW"), classic.release("FRAMED"), *classic.alarm(0, 0)}
    frames |= {
        classic.INITIALIZE,
        classic.DESK_QUERY,
        classic.ALARM_QUERY,
        classic.LAMP_QUERY,
        classic.AROMA_QUERY,
        classic.lamp_timer(0),
    }
    frames |= {classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP}
    frames |= {classic.desk_unit(inches) for inches in (False, True)}
    frames |= {classic.desk_button(slot) for slot in (1, 2, 3, 4)}
    frames |= {
        classic.massage_timer(layout, progress)
        for layout in ("D1RM", "D9RM")
        for progress in range(6)
    }
    return {frame.hex() for frame in frames}


def _lp_legacy_census() -> set[str]:
    """Both packet modes of every event in every layout; an empty token writes nothing."""
    actions = [
        action
        for code in LP_LEGACY_PROFILE_CODES
        for control in get_lp_legacy_profile(code).controls
        for action in (control.press, control.release)
    ]
    frames = {action.legacy for action in actions} | {action.framed for action in actions}
    return {frame.hex() for frame in frames if frame}


def _census(key: str) -> set[str]:
    if key == "majestichome":
        # Every reachable layout operand, save and STOP on both actual framings.
        # Parameterized alarms/time retain their dedicated accepted-vector proof.
        codes = {majestichome.STOP}
        for layout in majestichome.LAYOUTS.values():
            for control in layout.controls:
                codes.add(control.code)
                if control.save is not None:
                    codes.add(control.save)
        return {
            codec.function(code, single=single).hex()
            for code in codes for single in (False, True)
        } | {
            codec.function(code, action=action, single=single).hex()
            for action, code in majestichome.catalog("FARM").startup
            for single in (False, True)
        } | {codec.record_20_len(5, 1, 0, (0,)).hex()}
    if key == "okimiki":
        # Actual four-product controls, STOP/light-off and startup builders.
        # Parameterized alarms, RGB, time and duration retain their 71 literals.
        codes = {
            code
            for product in OKIMIKI_CATALOG.products.values()
            for name in product.actions
            for control in (OKIMIKI_CONTROLS[name],)
            for code in (control.opcode, control.save)
            if code is not None
        } | {0x6E, 0x75}
        return {
            codec.function(code, single=single).hex()
            for code in codes for single in (False, True)
        } | {
            codec.function(code, action=action, single=single).hex()
            for action, code in OKIMIKI_CATALOG.startup for single in (False, True)
        } | {
            codec.record_20_len(5, 1, 0, (0,)).hex(),
            *(frame.hex() for frame in okimiki.countdown(0, 0)),
        }
    if key == "bobpowerbase":
        from custom_components.adjustable_bed.profiles.bobpowerbase import ACTIONS, CATALOG

        return {
            codec.function(code, side, single=raw, action=action.label).hex()
            for action in ACTIONS.values() for side in (0, 1) for raw in (False, True)
            for code in ((action.short, action.long) if action.long else (action.short,))
        } | {
            codec.function(code, single=raw, action=name).hex()
            for name, code in (*CATALOG.startup, ("deviceFunctionItemStop", 0x6E))
            for raw in (False, True)
        }
    if key == "mlily":
        from custom_components.adjustable_bed.profiles.mlily import catalog

        app = catalog()
        return {
            codec.function(code, side, single=single).hex()
            for product in app.products.values()
            for detail in product.actions
            for expanded in app.expansions.get(detail, (detail,))
            for action in (app.actions[expanded],)
            if not action.local and action.interactive
            for side in product.sides for single in (False, True)
            for code in (
                *( () if action.force_long else (action.legacy_short if single else action.short,) ),
                *((action.long,) if action.force_long or action.gesture in ("longPress", "shortAndLongPress")
                  or goodvibe.memory_eligible(product.label, action.label) else ()),
            )
        }
    if key == "richmat_app":
        from custom_components.adjustable_bed.beds.richmat_app.catalog import ACTIONS as app_actions
        from custom_components.adjustable_bed.beds.richmat_app.catalog import ENUM_CODES
        from custom_components.adjustable_bed.beds.richmat_app.protocol import STARTUP, VERSION_ONE

        return {
            codec.function(action[press], side, action=action["enum"], single=single).hex()
            for action in app_actions.values()
            for press in ("short", "long")
            for side in (0, 1)
            for single in (True, False)
        } | {
            codec.function(ENUM_CODES[enum], action=enum).hex() for enum in (*STARTUP, *VERSION_ONE)
        }
    if key == "hjbed":
        return _hjbed_census()
    if key == "eshine":
        return _eshine_census()
    if key == "goodvibe":
        return _goodvibe_census()
    if key == "galaxy":
        return _galaxy_census()
    if key in REMOTE_APPS:
        return _remote_app_census(key)
    if key == "leggett_lp_legacy":
        return _lp_legacy_census()
    if key == "richmat_classic_jerome2":
        from custom_components.adjustable_bed.beds.richmat_classic.caller import (
            Selection,
            selected_operand,
        )
        from custom_components.adjustable_bed.beds.richmat_classic.jerome_controls import (
            actions,
            long_actions,
        )
        from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
        from custom_components.adjustable_bed.profiles.jerome2 import EXCLUDED_LAYOUTS

        frames = {classic.release("RAW"), classic.release("FRAMED"), classic.INITIALIZE,
                  classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY, *classic.alarm(0, 0)}
        for layout, model in load_catalog("jerome2").models.items():
            if layout in EXCLUDED_LAYOUTS:
                continue
            buttons = {c.node: c for c in model.controls}
            for action in (*actions(layout).values(), *long_actions(layout).values()):
                for wire in ("RAW", "FRAMED"):
                    operand = selected_operand(buttons[action.node], wire, 3 if action.long_press else 1 if action.keep else 2, Selection(press_flag=action.flag))
                    if isinstance(operand, bytes):
                        frames.add(classic.control(operand, wire))
        frames.update(classic.massage_timer(layout, progress) for layout in ("D1RM", "D9RM") for progress in (0, 2, 3, 5))
        frames.update(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP)
        return {frame.hex() for frame in frames}
    if key in ("richmat_classic_homezone", "richmat_classic_innova2"):
        # These profiles' fixed BED paths; catalog literals have their own harnesses.
        return {frame.hex() for frame in (
            classic.release("RAW"), *(classic.release("FRAMED", mode) for mode in (0, 1, 2)),
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
            *classic.alarm(0, 0),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
            *(classic.massage_timer(layout, progress)
              for layout in ("D1RM", "D9RM") for progress in range(6)),
        )}
    if key == "richmat_classic_genesis":
        # Every remote's keys are pressed in test_richmat_genesis.
        return {frame.hex() for frame in (
            classic.release("RAW"), *(classic.release("FRAMED", mode) for mode in (0, 1, 2)),
            classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY, *classic.alarm(0, 0),
            SELF_TEST_QUERY, SELF_TEST_START, SELF_TEST_STOP,
        )}
    if (page_app := PAGE_APPS.get(key.removeprefix("richmat_classic_"))) is not None:
        # Every page's keys are pressed in test_richmat_page_apps.
        modes = (0, 1, 2) if "BTRM" in page_app.layouts else (0,)
        return {frame.hex() for frame in (
            classic.release("RAW"), *(classic.release("FRAMED", mode) for mode in modes),
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
            *classic.alarm(0, 0),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
            *(classic.massage_timer(layout, progress)
              for layout in FAN_TIMER_LAYOUTS & set(page_app.layouts) for progress in (0, 2, 3, 5)),
        )}
    if key in ("richmat_classic_maxprime", "richmat_classic_dreamlab2"):
        return {frame.hex() for frame in (
            classic.release("RAW"), *(classic.release("FRAMED", mode) for mode in (0, 1, 2)),
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
        )}
    if key == "richmat_classic_tss_remote":
        # Its complete catalog membership and parameterized helpers are checked
        # against the same sealed fixtures in test_tss_remote.
        return {frame.hex() for frame in (
            classic.release("RAW"), classic.release("FRAMED"),
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY,
        )}
    if key == "richmat_classic_axisdrive":
        from custom_components.adjustable_bed.beds.richmat_classic.caller import (
            Selection,
            selected_operand,
        )
        from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
        from custom_components.adjustable_bed.beds.richmat_classic.resource_protocol import (
            lamp_timeout,
        )

        frames = {
            classic.control(operand, wire)
            for model in load_catalog("axisdrive").models.values()
            for button in model.controls
            for wire in ("RAW", "FRAMED")
            for gesture in ((2, 3) if button.status == 3 else (button.status,))
            if isinstance(operand := selected_operand(button, wire, gesture, Selection()), bytes)
        }
        frames.update((
            classic.release("RAW"), classic.release("FRAMED"),
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY,
            *classic.alarm(0, 0), lamp_timeout(300),
        ))
        return {frame.hex() for frame in frames}
    if key == "richmat_classic_baseremote":
        # Base Remote has no desk, manufacturing or TEST command path.
        return {frame.hex() for frame in (
            classic.release("RAW"), classic.release("FRAMED"), classic.INITIALIZE,
            classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
            *classic.alarm(0, 0),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
        )}
    if key.removeprefix("richmat_classic_") in RESOURCE_APPS:
        # These bed-only apps do not expose the older apps' desk or aroma writers.
        # Parameterized alarm/RGB/timeout builders have their own literal harness.
        return {
            frame.hex() for frame in (
                classic.release("RAW"), classic.release("FRAMED"), classic.INITIALIZE,
                classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
                *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
                *(classic.massage_timer("D1RM", progress) for progress in range(6)),
            )
        }
    if key in ("richmat_classic_luunarise2", "richmat_classic_powercool"):
        frames = {
            classic.release("RAW"), classic.release("FRAMED"), classic.INITIALIZE,
            classic.ALARM_QUERY, classic.LAMP_QUERY, *classic.alarm(0, 0),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
            *(classic.massage_timer(layout, progress) for layout in ("D1RM", "D9RM") for progress in range(6)),
        }
        return {frame.hex() for frame in frames}
    if key == "richmat_classic_sleepfunction":
        return {frame.hex() for frame in (
            classic.release("RAW"), *(classic.release("FRAMED", mode) for mode in (0, 1, 2)), classic.INITIALIZE,
            classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
            *classic.alarm(0, 0),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
            *(classic.massage_timer(layout, progress) for layout in ("D1RM", "D9RM") for progress in (0,2,3,5)),
        )}
    if key in ("richmat_classic_lp2", "richmat_classic_bedsmart"):
        return {classic.release("RAW").hex(), classic.release("FRAMED").hex(), classic.INITIALIZE.hex(), classic.ALARM_QUERY.hex(), classic.LAMP_QUERY.hex(), classic.AROMA_QUERY.hex()}
    if key == "richmat_classic_dynasty":
        # Only the supported bed subset, with Dynasty's literal-zero timeout.
        return {frame.hex() for frame in (
            classic.INITIALIZE, classic.ALARM_QUERY, classic.LAMP_QUERY, classic.AROMA_QUERY,
            *classic.alarm(0, 0), codec.light_timer(0, 0),
            classic.release("RAW"), classic.release("FRAMED"),
            *(classic.massage_popup(choice) for choice in classic.MASSAGE_POPUP),
        )}
    if key.startswith("richmat_classic_"):
        return _classic_census()
    if key.startswith("richmat_mh_"):
        return _mh_census(key.removeprefix("richmat_mh_"))
    return _fixed_census(PROFILES[key])


@pytest.mark.parametrize(
    ("key", "literal"),
    [(key, literal) for key, frames in FROZEN_FRAMES.items() for literal in sorted(frames)],
)
def test_frozen_frame_round_trips_through_codec(key: str, literal: str) -> None:
    data = bytes.fromhex(literal)
    assert _decode(data) == data
    frames = (data[:5], data[5:]) if _is_rgb_pair(data) else (data,)
    assert all(len(frame) == 1 or codec.is_valid(frame) for frame in frames)


def test_every_profile_has_vectors() -> None:
    assert set(PROFILES) == set(FROZEN_FRAMES)
    assert all(profile.key == key for key, profile in PROFILES.items())


@pytest.mark.parametrize("key", sorted(PROFILES))
def test_profile_sends_only_frozen_frames(key: str) -> None:
    census = _census(key)
    expected = FROZEN_FRAMES[key]
    if key == "richmat_mh_nisco":
        # Separate15-literal/4-formula addendum; original frozen vectors unchanged.
        expected |= frozenset(row["expected_hex"] for row in _nisco_query_addendum().values())
    assert census <= expected
    if key in FIXED_ROUTES or key == "leggett_lp_legacy":
        # The pre-v5 controller's frames, or the LP catalog's, are the complete vector set.
        assert census == FROZEN_FRAMES[key]


@pytest.mark.parametrize("source_id", _NISCO_QUERY_IDS)
def test_nisco_query_addendum_round_trips_through_codec(source_id: str) -> None:
    row = _nisco_query_addendum()[source_id]
    expected = bytes.fromhex(row["expected_hex"])
    if row["provenance_kind"] == "accepted_formula_expansion":
        assert row["literal_hex"] is None  # Formula expectation, not artifact literal.
    else:
        assert row["literal_hex"] == row["expected_hex"]
    assert _decode(expected) == expected


def test_super_colchones_complete_frozen_wire_corpus():
    """Both app formats, including all three non-command prefixes."""
    from tests.super_colchones_vectors import WIRE

    assert len(WIRE) == 58
    prefixes = {
        (110, 2, 1): "deviceFunctionItemExitLimit",
        (110, 8, 1): "deviceFunctionItemCheckClock",
        (110, 10, 0): "deviceFunctionItemCheckLight",
    }
    for row in WIRE:
        args = row["inputs"]
        actual = codec.function(
            args["opcode"], action=prefixes.get(tuple(args["prefix"]), ""),
            single=args["mode"] == "raw",
        )
        assert actual == bytes.fromhex(row["expected_bytes"]), row["id"]


def test_gmmotors_302_frozen_frames() -> None:
    """The first glyph and the two hex slices are independent operands."""
    from custom_components.adjustable_bed.profiles import gmmotors_302 as app

    vectors = json.loads((Path(__file__).parent / "fixtures/gmmotors_302.json").read_text())
    for token, cases in vectors["tokens"].items():
        if "P1" in cases:
            assert app.frame(token, raw=True).hex() == cases["P1"]
        if "P2" in cases:
            assert app.frame(token, raw=False).hex() == cases["P2"]
    assert app.ALARM_QUERY.hex() == "6e08010178"
    assert app.ALARM_ACTIONS.keys() == vectors["alarms"].keys()
    for model, rows in vectors["alarms"].items():
        for _now, _target, wake, massage, minutes, first, second in rows:
            actions = app.V4RM_WITH_MASSAGE if massage else app.ALARM_ACTIONS[model]
            assert [f.hex() for f in codec.countdown(minutes, actions[wake])] == [first, second]
    assert app.READY.hex() == "6e02010071"
    assert app.RECOVER.hex() == "6e03010072"
    assert app.CLEAR[0].hex() == "6e05000073"
    assert app.CLEAR[1].hex() == "6e06000074"
    assert codec.frame(codec.BED, 5, 0x77, 0).hex() == "6e057700ea"
    assert codec.frame(codec.BED, 6, 0x12, 0x34).hex() == "6e061234ba"


def test_avocado_plus_vectors() -> None:
    """All 52 cases on each encoding, including repeated gestures and switch variants."""
    from datetime import datetime

    vectors = json.loads((Path(__file__).parent / "fixtures/avocado_plus.json").read_text())
    for key, roles in vectors["routes"].items():
        route = codec.TRANSPORTS[key]
        assert [route.service_uuid, route.write_uuid, route.notify_uuid] == roles
    assert len(vectors["commands"]) == 52
    for action, row, nordic, framed in vectors["commands"]:
        for single, literal in ((True, nordic), (False, framed)):
            match row["kind"]:
                case "function":
                    frame = codec.function(
                        row["opcode"], row["side"], single=single, action="deviceFunctionItem" + action
                    )
                case "sync":
                    frame = codec.calendar(datetime(*row["local"]), build=codec.record_20_len)
                case "list":
                    frame = codec.record_20_len(5, 1, 0, (0,))
                case "delete":
                    frame = codec.record_20_len(5, 2, 1, (row["slot"],))
                case "save":
                    mask = int(row["enabled"]) | sum(0x80 >> d for d in row["days"])
                    mode = 0 if row["type"] == 1 else row["mode"]
                    frame = codec.record_20_len(
                        5, 1, 1,
                        (row["slot"], row["type"], row["hour"], row["minute"], mode, mask, *row["tail"]),
                    )
                case _:
                    pytest.fail(action)
            assert frame.hex() == literal, (action, row, single)


def test_avocado_2_vectors() -> None:
    """All 80 examples on each transport, including framed Nordic schedules."""
    from datetime import datetime, timedelta, timezone

    from custom_components.adjustable_bed.beds.richmat.jerome_alarm import RepeatAlarm
    from custom_components.adjustable_bed.beds.richmat_app.protocol import delete_alarm

    vectors = json.loads((Path(__file__).parent / "fixtures/avocado_2.json").read_text())
    assert len(vectors) == 80
    for name, _, row, framed, nordic in vectors:
        for single, literal in ((False, framed), (True, nordic)):
            match name:
                case "sync":
                    now = datetime.fromtimestamp(
                        row["seconds"], timezone(timedelta(minutes=row["offset_minutes"]))
                    )
                    frame = b"".join(codec.time_sync(now, build=codec.record_20_len, first_hex=True))
                case "alarm":
                    frame = RepeatAlarm.edited(
                        row["slot"], row["hour"], row["minute"], row["key"], tuple(row["days"])
                    ).with_enabled(row["enabled"]).encode()
                case "toggle":
                    frame = RepeatAlarm(*row["row"]).with_enabled(row["enabled"]).encode()
                case "delete":
                    frame = delete_alarm(row["slot"])
                case _:
                    prefix = "deviceFunction" if name.startswith("VersionOne") else "deviceFunctionItem"
                    frame = codec.function(row, single=single, action=prefix + name)
            assert frame.hex() == literal, (name, row, single)
