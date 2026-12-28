"""iLift, 造作新家智能床, 福乐智能, Brentwood Base, Platinum by MLILY, Dezzen, MIKA and
OHKAWA against their frozen keys."""

from __future__ import annotations

import gzip
import json
from contextlib import asynccontextmanager
from datetime import datetime
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_classic import protocol as p
from custom_components.adjustable_bed.beds.richmat_classic.controller import _selection_key
from custom_components.adjustable_bed.beds.richmat_classic.innova_control_services import FIELDS
from custom_components.adjustable_bed.beds.richmat_classic.page_app import SAVES, PageAppController
from custom_components.adjustable_bed.beds.richmat_classic.resource_protocol import Request
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import richmat_page_apps as profile
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import published
from tests.test_bluetooth_matchers import _info
from tests.test_richmat_classic import controller as classic_controller
from tests.test_richmat_classic import instant as instant
from tests.test_richmat_classic import packets
from tests.test_richmat_classic_transport import Services, channel, route
from tests.test_richmat_family_flow import answer, fields, setup_flow

# Genesis Control has remotes and keys of its own: test_richmat_genesis presses them.
DOWNLOADED = [app for app in profile.APPS if app != "genesis"]
# Desks, factory pages, two basketball stands, and pages without a key of their own.
OUTSIDE = {"WFRM", "FWRM", "RMCS", "TEST", "BSRM", "E2RM"}
# Keys the apps draw but that send nothing: the code sits where a tap never looks.
DEAD = {("F4RM", "D4"), ("FRRM", "84")}
# A key the app keeps hidden.
HIDDEN = {("DTRM", "84"), ("F6RM", "84"), ("HLRM", "84")}
# Remotes with a MEM key that makes the next key save.
MEM = {"GXRM", "JDRM", "JFRM", "JGRM"}
# Keys with nothing but a long-press code: locks, sync on and off, and two saves.
LONG_ONLY = [
    ("AORM", ["84"]), ("E9RM", ["84"]), ("DXRM", ["bc"]), ("DXRM", ["bd"]), ("H6RM", ["2b"]),
    ("H6RM", ["2c"]),
]


@cache
def frozen() -> dict[str, dict[str, dict]]:
    """Every page of every app: press, framed code, older code, long-press code, name."""
    return json.loads(
        gzip.decompress(
            (Path(__file__).parent / "fixtures/richmat_page_apps/keys.json.gz").read_bytes()
        )
    )


def make(app: str, layout: str, wire: str = "FRAMED") -> tuple[PageAppController, object]:
    base, coord = classic_controller(app, layout, wire)
    ctrl = PageAppController(coord, app=app)
    ctrl._session = base._session
    return ctrl, coord


def frame(code: int | str, wire: str = "FRAMED", mode: int = 0) -> str:
    value = int(code, 16) if isinstance(code, str) else code
    return f"{value:02x}" if wire == "RAW" else codec.command(value, mode).hex()


def end(wire: str = "FRAMED", mode: int = 0) -> str:
    return frame(0x6E, wire, mode)


async def reached(ctrl: PageAppController, coord) -> dict[str, list[list[str]]]:
    """What each entity of this remote sends, by the entity's key."""
    sent: dict[str, list[list[str]]] = {}

    async def record(key: str, press) -> None:
        coord.client.write_gatt_char.reset_mock()
        await press()
        sent.setdefault(key, []).append(packets(coord))

    for spec in ctrl.controller_button_specs:
        if spec.release_only or not ctrl.controller_button_available(spec.key):
            continue
        if spec.enforce_confirmation:
            assert spec.hold is None
            # The entity refuses an ordinary press of every such button. Saves and locks
            # also refuse here; the shared reset rule leaves it to the entity.
            confirmed = spec.confirmed_press_fn
            if confirmed is not None:
                coord.client.write_gatt_char.reset_mock()
                with pytest.raises(ServiceValidationError):
                    await spec.press_fn(ctrl)
                assert packets(coord) == [], spec.key
            await record(spec.key, lambda press=confirmed or spec.press_fn: press(ctrl))
        else:
            await record(spec.key, lambda spec=spec: spec.press_fn(ctrl))
    for minutes in ctrl.massage_timer_options:
        await record(f"timer_{minutes}", lambda minutes=minutes: ctrl.set_massage_timer(minutes))
    if ctrl.supports_light_toggle_control:
        await record("light", ctrl.lights_toggle)
    if ctrl.supports_discrete_light_control:
        await record("light_on", ctrl.lights_on)
        await record("light_off", ctrl.lights_off)
    for switch in ctrl.controller_switch_specs:
        await record("sync_on", lambda switch=switch: switch.set_fn(ctrl, True))
        await record("sync_off", lambda switch=switch: switch.set_fn(ctrl, False))
    return sent


def test_every_build_has_the_pages_of_the_one_before_it():
    previous: set[str] = set()
    for app in map(profile.APPS.get, DOWNLOADED):
        pages = frozen()[app.key]
        # Platinum has the pages of Brentwood Base.
        assert previous <= set(app.layouts)
        previous = set(app.layouts)
        # Left out: pages without a key of their own, and what is not a bed.
        assert set(pages) - set(app.layouts) == OUTSIDE & set(pages) | {
            page for page, row in pages.items() if not row["keys"]
        }


@pytest.mark.parametrize("app", DOWNLOADED)
def test_every_key_is_drawn_as_the_report_lists_it(app):
    """Each page's keys, codes on both connections, and names."""
    for layout in profile.APPS[app].layouts:
        ctrl, _ = make(app, layout)
        ours = sorted(
            (
                {1: "hold", 2: "tap", 3: "long"}[c.status],
                c.short or "",
                c.short_old or "",
                c.long or "",
                ctrl._names[c.node],
            )
            for c in ctrl._controls
            if c.node in ctrl._names and c.node < 0x1000
        )
        theirs = sorted(
            tuple(key)
            for key in frozen()[app][layout]["keys"]
            # A tap key's long-press code is never sent.
            if (layout, key[3]) not in DEAD or key[0] != "tap"
        )
        assert ours == theirs, layout
        # MIKA's alarm page passes over zero gravity 2.
        alarms = set(frozen()[app][layout]["alarms"]) - ({"6B"} if app == "mika" else set())
        assert {f"{code:02X}" for code in ctrl._alarm_actions().values()} == alarms, layout


def _pages_to_press() -> list[tuple[str, str]]:
    """Every page once, and again for each build that draws it differently."""
    pages, seen = [], set()
    for app in reversed(DOWNLOADED):
        for layout in profile.APPS[app].layouts:
            keys = tuple(map(tuple, frozen()[app][layout]["keys"]))
            if (layout, keys) not in seen:
                seen.add((layout, keys))
                pages.append((app, layout))
    return pages


@pytest.mark.parametrize("wire", ["FRAMED", "RAW"])
@pytest.mark.parametrize("part", range(6))
async def test_every_key_of_every_remote_is_reachable(instant, wire, part):
    """Press every entity; the codes sent are the remote's keys, no more and no less."""
    for app, layout in _pages_to_press()[part::6]:
        ctrl, coord = make(app, layout, wire)
        sent = await reached(ctrl, coord)
        got = {run[0] for runs in sent.values() for run in runs}
        want = set()
        for press, short, old, long, _name in frozen()[app][layout]["keys"]:
            if (layout, short) in HIDDEN or layout == "GVRM":
                continue
            tap = old if wire == "RAW" and old else short
            if tap and short != "D9":
                want.add(frame(tap, wire))
            if long and (press == "long" or layout in MEM):
                want.add(frame(long, wire))
        if layout == "GVRM":
            # Its framed keys are only the five that follow the Head choice.
            zone = {"31", "32", "35", "37", "38"}
            keys = {key[2] for key in frozen()[app][layout]["keys"]}
            want = {frame(old, wire) for old in (keys if wire == "RAW" else zone)}
        if layout == "U3RM":
            # Its arrows follow the last preset, Lounge here.
            want |= {frame(0x71, wire), frame(0x72, wire)}
        # Pages of their own send whole frames on both connections.
        if ctrl._timer_page:
            want |= {frame(code) for code in p.MASSAGE_POPUP.values()}
        if layout in profile.FAN_TIMER_LAYOUTS:
            want |= {p.massage_timer(layout, hours).hex() for hours in (0, 2, 3, 5)}
        if profile.APPS[app].voice and layout in profile.VOICE_LAYOUTS:
            want |= {frame(code, wire) for code in profile.VOICE_KEYS}
        assert got == want, (app, layout, got ^ want)
        for key, runs in sent.items():
            for run in runs:
                if key.startswith(("richmat_classic_fan_timer", "richmat_classic_timer")) or (
                    key.startswith("timer_") and ctrl._timer_page
                ):
                    assert len(run) == 1
                elif wire == "RAW" and (layout, run) in LONG_ONLY:
                    # The app ends these on framed receivers only.
                    continue
                else:
                    # A tap sends its code once, a hold repeats it, and both end the same way.
                    assert set(run[:-1]) == {run[0]} and run[-1] == end(wire), (layout, key)


@pytest.mark.parametrize("app", DOWNLOADED)
def test_saves_and_resets_always_ask(app):
    for layout in profile.APPS[app].layouts:
        ctrl, _ = make(app, layout)
        assert ctrl.memory_programming_requires_confirmation
        codes = {c.node: ctrl._key_code(c) for c in ctrl._controls}
        for spec in ctrl.controller_button_specs:
            if spec.release_only or not spec.key.removeprefix("richmat_classic_")[0].isdigit():
                continue
            node = int(spec.key.split("_")[2])
            control = ctrl._button(node)
            long = spec.key.endswith("_long") and not ctrl._long_only(control)
            code = int(control.long, 16) if long and control.long else codes[node]
            assert spec.enforce_confirmation == (
                code in SAVES or code in (0x62, 0xCB, 0x84) or spec.name == "Program"
            ), (layout, spec.name)
            # 62 resets the bed, whatever the key shows: UZRM draws a child lock on it.
            assert (code in (0x62, 0xCB)) == (spec.name == "Factory reset"), layout
            if spec.enforce_confirmation:
                # A reset or a lock follows the shared rule; a save or a lock belongs to one side.
                reset = spec.name == "Factory reset"
                assert (spec.confirmed_press_fn is None) == (reset or code == 0x84), (layout, spec.name)
                assert (spec.combine_sides and spec.combine_confirmed) == reset, (layout, spec.name)
                assert not (reset and spec.entity_registry_enabled_default), layout


async def test_u3rm_arrows_move_the_motor_its_last_preset_picked(instant):
    ctrl, coord = make("ilift", "U3RM")
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}

    async def up() -> str:
        coord.client.write_gatt_char.reset_mock()
        await specs["Selected motor up"].press_fn(ctrl)
        return packets(coord)[0]

    assert await up() == frame(0x3F)
    for preset, code in (("Lounge", 0x71), ("Anti-snore", 0x41), ("Head and lumbar", 0x3F)):
        await specs[preset].press_fn(ctrl)
        assert await up() == frame(code), preset


@pytest.mark.parametrize(
    ("app", "layout", "names"),
    [
        # A key is what it shows: FLAT on a memory code, and its save says so.
        ("ilift", "BLRM", {"Flat": 0x2F, "Save flat": 0x2C, "Stretch": 0x31, "Deep sleep": 0x2E}),
        ("dezzen", "X0RM", {"Flat": 0x30, "Save flat": 0x2D}),
        # Head and foot massage drawn the other way around.
        (
            "brentwood",
            "VURM",
            {"Foot massage intensity up": 0x4C, "Head massage intensity up": 0x4E},
        ),
        # Other motors, sides and times than the codes usually mean.
        ("fule", "UGRM", {"Right head up": 0x24, "Left head up": 0x26}),
        ("zaozuo", "O5RM", {"Whole bed up": 0x3F, "Tilt head end up": 0x41}),
        ("mika", "ZWRM", {"Fan timer 2 hours": 0x5F, "Head fan": 0x4C, "Fan timer or off": 0x5E}),
        # Two remotes save on a tap and recall on a long press.
        ("mika", "FIRM", {"Save reading": 0xF3, "Reading": 0xF2, "Recline": 0xF6}),
        # The builds draw this key differently.
        ("ilift", "UZRM", {"Factory reset": 0x62, "TV (memory 1)": 0x2E}),
        ("dezzen", "UZRM", {"Factory reset": 0x62, "Movie": 0x2E}),
        ("ohkawa", "EQRM", {"Factory reset": 0xCB}),
        # Plain arrows with a picture beside them that says what they move.
        ("ilift", "T1RM", {"Head up": 0x24, "Back up": 0x3F, "Thigh down": 0x42}),
        # One build sends another code from the same key.
        ("brentwood", "XVRM", {"Massage on/off": 0x5D}),
        ("platinum", "XVRM", {"Massage on/off": 0x5E}),
        # Fans under the codes of a massage.
        ("fule", "D3RM", {"Head fan": 0x4C, "Fan off": 0x5E, "Foot fan": 0x4E}),
        ("ohkawa", "J2RM", {"Fan clockwise": 0x49, "Fan mode": 0x48, "Fan timer 5 hours": 0x61}),
        # Holding this Flat key locks the remote.
        ("ohkawa", "K2RM", {"Flat": 0x31, "Lock": 0x84}),
    ],
)
async def test_keys_are_named_after_their_pictures(instant, app, layout, names):
    ctrl, coord = make(app, layout)
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}
    for name, code in names.items():
        coord.client.write_gatt_char.reset_mock()
        await (specs[name].confirmed_press_fn or specs[name].press_fn)(ctrl)
        assert packets(coord)[0] == frame(code), name


async def test_e3rm_saves_on_its_own_button_instead_of_arming_the_next_press(instant):
    ctrl, coord = make("dezzen", "E3RM")
    assert ctrl.controller_select_specs == ()
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}
    save = specs["Save anti-snore"]
    with pytest.raises(ServiceValidationError):
        await save.press_fn(ctrl)
    assert save.confirmed_press_fn is not None
    await save.confirmed_press_fn(ctrl)
    assert packets(coord) == [frame(0x69), end()]
    coord.client.write_gatt_char.reset_mock()
    # The next press recalls, repeated as long as the key is held.
    await specs["Anti-snore"].press_fn(ctrl)
    assert set(packets(coord)[:-1]) == {frame(0x46)} and packets(coord)[-1] == end()
    assert specs["Anti-snore"].hold is not None


@pytest.mark.parametrize("wire", ["FRAMED", "RAW"])
@pytest.mark.parametrize("layout", sorted(MEM))
async def test_a_mem_key_is_a_save_button_for_each_position(instant, layout, wire):
    ctrl, coord = make("ohkawa", layout, wire)
    assert "richmat_classic_program" not in {s.key for s in ctrl.controller_select_specs}
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}
    save = specs["Save memory 1"]
    with pytest.raises(ServiceValidationError):
        await save.press_fn(ctrl)
    assert packets(coord) == [] and save.confirmed_press_fn is not None
    await save.confirmed_press_fn(ctrl)
    assert packets(coord) == [frame(0x2B, wire), end(wire)]
    coord.client.write_gatt_char.reset_mock()
    # The next press goes to the position again.
    await specs["Memory 1"].press_fn(ctrl)
    assert packets(coord)[0] == frame(0x2E, wire)


@pytest.mark.parametrize("layout", ["YFRM", "YGRM", "BRRM"])
async def test_saving_works_in_both_press_modes(instant, layout):
    ctrl, coord = make("mika", layout)
    names = [spec.name for spec in ctrl.controller_button_specs]
    assert names.count("Save memory 1") == 1
    save = next(spec for spec in ctrl.controller_button_specs if spec.name == "Save memory 1")
    assert save.confirmed_press_fn is not None
    for name, code, hold in (("Hold mode", 0x22, True), ("Release mode", 0x21, False)):
        coord.client.write_gatt_char.reset_mock()
        await next(s for s in ctrl.controller_button_specs if s.name == name).press_fn(ctrl)
        assert packets(coord) == [frame(code), end()]
        assert ctrl._selection.hold is hold
        assert ctrl.controller_button_available(save.key)
        coord.client.write_gatt_char.reset_mock()
        await save.confirmed_press_fn(ctrl)
        assert packets(coord) == [frame(0x2B), end()]


async def test_tabs_set_the_side_or_mode_of_every_framed_key(instant):
    modes = {"BTRM", "BURM", "BVRM", "BWRM", "DRRM", "EKRM", "GORM", "L5RM"}
    for layout in sorted(profile.SIDE_LAYOUTS & set(profile.APPS["ohkawa"].layouts) | modes):
        ctrl, coord = make("ohkawa", layout)
        (select,) = [s for s in ctrl.controller_select_specs if s.key == "richmat_classic_mode"]
        sides = layout in profile.SIDE_LAYOUTS
        assert select.translation_key == ("richmat_classic_side" if sides else select.key)
        assert select.options == (("0", "1") if sides else ("0", "1", "2"))
        last = int(select.options[-1])
        ctrl._select("mode", str(last))
        await ctrl.execute_action(next(c.node for c in ctrl._controls if c.short == "24"))
        assert packets(coord)[0] == frame(0x24, mode=last)
        assert packets(coord)[-1] == end(mode=last)


async def test_massage_timers_are_one_choice_of_the_times_the_keys_show(instant):
    ctrl, coord = make("ilift", "UBRM")
    # This remote draws 15 and 30 minutes on the codes others use for 10 and 20.
    assert ctrl.massage_timer_options == [15, 30]
    for minutes, code in ((15, 0x5F), (30, 0x63)):
        coord.client.write_gatt_char.reset_mock()
        await ctrl.set_massage_timer(minutes)
        assert packets(coord) == [frame(code), end()]
        calls = coord.handle_controller_state_updates.call_args_list
        assert published(*calls[-1].args)[MASSAGE_TIMER_MINUTES] == minutes
    ctrl, coord = make("dezzen", "Y6RM", "RAW")
    assert ctrl.massage_timer_options == [10, 20, 30]
    await ctrl.set_massage_timer(20)
    # The timer page sends whole frames, also to a raw receiver, and no end code.
    assert packets(coord) == [frame(0x63)]
    with pytest.raises(ServiceValidationError):
        await ctrl.set_massage_timer(45)


def test_light_is_one_entity_with_the_remotes_own_keys(instant):
    toggle, _ = make("ilift", "D0RM")
    assert toggle.supports_light_toggle_control and not toggle.supports_discrete_light_control
    pair, _ = make("ilift", "P2RM")
    assert pair.supports_discrete_light_control and not pair.supports_light_toggle_control
    none, _ = make("ilift", "B2RM")
    assert not none.supports_lights
    assert not any("ight" in spec.name for spec in toggle.controller_button_specs)


async def test_speech_commands_without_a_key_are_offered_where_the_app_listens(instant):
    ctrl, coord = make("ilift", "W9RM")
    specs = {spec.name: spec for spec in ctrl.controller_button_specs}
    for name, code in (("Lounge", 0x59), ("Motor and massage off", 0x47)):
        assert not specs[name].entity_registry_enabled_default
        coord.client.write_gatt_char.reset_mock()
        await specs[name].press_fn(ctrl)
        assert packets(coord) == [frame(code), end()]
    for app in ("dezzen", "mika", "ohkawa"):
        # Their speech is unreachable.
        ctrl, _ = make(app, "W9RM")
        assert "Lounge" not in {spec.name for spec in ctrl.controller_button_specs}


@pytest.mark.parametrize(
    ("app", "name", "wire", "tick"),
    [
        ("ilift", "TWRM0001", "FRAMED", 150),
        ("zaozuo", "TWRM0001", "FRAMED", 150),
        ("fule", "TWRM0001", "FRAMED", 110),
        ("fule", "MLRM0001", "FRAMED", 150),
        ("brentwood", "TWRM0001", "RAW", 110),
        ("platinum", "TWRM0001", "FRAMED", 110),
        ("platinum", "MLRM0001", "FRAMED", 150),
        ("dezzen", "MLRM0001", "FRAMED", 110),
        ("mika", "MLRM0001", "FRAMED", 110),
        ("ohkawa", "TWRM0001", "FRAMED", 110),
        ("ilift", "6BRM0001", "RAW", 170),
        ("mika", "6BRM0001", "RAW", 170),
        ("mika", "6BRM0001", "FRAMED", 150),
        ("mika", None, "RAW", 150),
    ],
)
def test_repeat_interval_follows_the_build_and_the_name(app, name, wire, tick):
    ctrl, _ = make(app, "A8RM")
    assert ctrl._tick_ms(name, wire) == tick


async def test_one_light_key_switches_by_the_state_the_bed_reports(instant):
    ctrl, coord = make("dezzen", "E3RM")
    coord.controller_state = {UNDER_BED_LIGHTS_ON: True}
    ctrl._receive.light_capable = True
    await ctrl.lights_on()
    assert packets(coord) == []
    await ctrl.lights_off()
    assert packets(coord) == [frame(0x3C), end()]


async def test_ohkawa_sets_the_light_time_in_whole_minutes(instant):
    ctrl, coord = make("ohkawa", "A8RM")
    ctrl._receive.light_capable = True
    (spec,) = [s for s in ctrl.controller_number_specs if "lamp_timeout" in s.key]
    assert (spec.native_max_value, spec.native_step) == (900, 60)
    for seconds, sent in ((900, "6e0b038400"), (300, "6e0b012ca6"), (0, "6e0bffff77")):
        coord.client.write_gatt_char.reset_mock()
        await spec.set_fn(ctrl, seconds)
        assert packets(coord) == [sent]
    for refused in (90, 960):
        with pytest.raises(ServiceValidationError):
            await ctrl.execute_request(Request("lamp_timeout", seconds=refused))
    ctrl, _ = make("mika", "A8RM")
    ctrl._receive.light_capable = True
    (spec,) = [s for s in ctrl.controller_number_specs if "lamp_timeout" in s.key]
    assert (spec.native_max_value, spec.native_step) == (300, 1)
    # The shared action takes OHKAWA's range; each app still checks its own.
    vol.Schema(FIELDS)({"device_id": "bed", "operation": "lamp_timeout", "seconds": 900})
    with pytest.raises(ServiceValidationError):
        await ctrl.execute_request(Request("lamp_timeout", seconds=900))


async def test_light_time_is_sent_whole(instant):
    """iLift, ZaoZuo, Fule and Platinum fold 256 to 300 seconds into one byte and send 300 as 45."""
    for app in DOWNLOADED:
        ctrl, coord = make(app, "A8RM")
        ctrl._receive.light_capable = True
        await ctrl.execute_request(Request("lamp_timeout", seconds=300))
        assert packets(coord) == ["6e0b012ca6"], app


WAKES = {
    "58": "tv", "59": "lounge", "45": "zero_g", "46": "anti_snore", "2E": "memory_1",
    "2F": "memory_2", "30": "memory_3", "6B": "zero_g_2", "85": "wake_up", "F4": "memory_5",
    "F6": "flat_sleep", "B0": "wake_mode_1", "B1": "wake_mode_2",
}


@pytest.mark.parametrize("app", DOWNLOADED)
async def test_every_alarm_preset_of_every_remote_can_be_set(instant, app):
    seen = set()
    for layout in profile.APPS[app].layouts:
        alarms = tuple(sorted({*frozen()[app][layout]["alarms"]} - ({"6B"} if app == "mika" else set())))
        if not alarms or alarms in seen:
            continue
        seen.add(alarms)
        ctrl, coord = make(app, layout)
        capability = ctrl.alarm_capability
        assert capability is not None
        for code in alarms:
            massage = code in ("4C", "4E", "5D")
            assert massage or WAKES[code] in capability.wake_actions, (layout, code)
            zone = {"4C": "head", "4E": "feet"}.get(code)
            alarm = AlarmRequest(
                enabled=True, hour=6, minute=45, weekdays=(),
                wake_action="none" if massage else WAKES[code],
                massage=massage, massage_zone=zone,
                reference_time=datetime(2026, 1, 1, 6, 0),
            )
            coord.client.write_gatt_char.reset_mock()
            await ctrl.configure_alarm(alarm)
            low, high = packets(coord)
            assert low.startswith("6e05") and high[6:8] == code.lower(), (layout, code)


async def test_ohkawa_alarms_take_a_position_or_a_massage_never_both(instant):
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=45, weekdays=(), wake_action="zero_g", massage=True,
        massage_zone="head", reference_time=datetime(2026, 1, 1, 6, 0),
    )
    for app, combined in (("mika", True), ("ohkawa", False)):
        ctrl, coord = make(app, "F0RM" if "4C" in frozen()[app]["F0RM"]["alarms"] else "A9RM")
        capability = ctrl.alarm_capability
        assert capability is not None
        if combined:
            await ctrl.configure_alarm(alarm)
            assert packets(coord)[1][6:8] == "7c"
            continue
        with pytest.raises(ServiceValidationError):
            await ctrl.configure_alarm(alarm)
        assert packets(coord) == []
        for layout in profile.APPS[app].layouts:
            offered, _ = make(app, layout)
            zones = offered.alarm_capability.massage_zones if offered.alarm_capability else ()
            assert "both" not in zones or "5D" in frozen()[app][layout]["alarms"], layout


async def test_the_remotes_own_choices_survive_the_link(instant):
    """Home Assistant releases the link after a command and builds a new controller."""

    def again(ctrl: PageAppController, app: str, layout: str) -> tuple[PageAppController, object]:
        ctrl.on_disconnect()
        fresh, coord = make(app, layout)
        fresh.restore_persisted_app_state(json.loads(json.dumps(ctrl.persisted_app_state)))
        return fresh, coord

    ctrl, _ = make("ohkawa", "DHRM")
    ctrl._select("mode", "1")
    # On the same controller, and on the next one.
    ctrl.on_disconnect()
    assert ctrl._mode == 1
    ctrl, coord = again(ctrl, "ohkawa", "DHRM")
    await ctrl.execute_action(next(c.node for c in ctrl._controls if c.short == "24"))
    assert packets(coord)[0] == frame(0x24, mode=1)

    ctrl, _ = make("ohkawa", "YGRM")
    ctrl._select("hold", "hold")
    ctrl, _ = again(ctrl, "ohkawa", "YGRM")
    assert ctrl._selection.hold is True

    ctrl, _ = make("ilift", "U3RM")
    await next(b for b in ctrl.controller_button_specs if b.name == "Lounge").press_fn(ctrl)
    ctrl, coord = again(ctrl, "ilift", "U3RM")
    await next(b for b in ctrl.controller_button_specs if b.name == "Selected motor up").press_fn(ctrl)
    assert packets(coord)[0] == frame(0x71)

    with pytest.raises(ValueError, match="saved app selection"):
        ctrl.restore_persisted_app_state({"mode": 7})


@pytest.mark.parametrize(
    ("layout", "key", "value"), [("DHRM", "mode", "1"), ("YGRM", "hold", "hold")]
)
def test_a_disconnect_never_shows_another_choice(layout, key, value):
    ctrl, _ = make("ohkawa", layout)
    ctrl._select(key, value)
    with patch.object(ctrl, "forward_controller_state_updates") as forward:
        ctrl.on_disconnect()
    shown = [
        update.value
        for call in forward.call_args_list
        for update in call.args
        if update.key == _selection_key(key)
    ]
    assert shown and set(shown) == {value}


def test_mmrm_has_no_light_that_moves_the_bed():
    framed, _ = make("ohkawa", "MMRM")
    assert framed.supports_lights
    alone, _ = make("ohkawa", "MMRM", "RAW")
    assert not alone.supports_lights
    names = [spec.name for spec in alone.controller_button_specs]
    assert "Light" not in names and "Head and foot up" in names


def test_ilift_has_no_alarm_for_lounge_or_memory_3_with_massage():
    for app, refused in (("ilift", True), ("platinum", True), ("dezzen", False)):
        ctrl, _ = make(app, "BCRM")
        actions = {code: key for key, code in ctrl._alarm_actions().items()}
        if 0x59 not in actions:
            continue
        request = Request("alarm", actions=(actions[0x59], actions[0x4C]))
        object.__setattr__(request, "native_alarm", SimpleNamespace())
        if refused:
            with pytest.raises(ServiceValidationError):
                ctrl.validate_request(request)
        else:
            ctrl.validate_request(request)


async def test_only_builds_with_a_group_menu_group_receivers():
    for app, groups in (("ilift", True), ("platinum", True), ("dezzen", False), ("mika", False), ("ohkawa", False), ("genesis", True)):
        ctrl, _ = make(app, "A8RM")
        with (
            patch.object(PageAppController, "has_live_session", True),
            patch.object(PageAppController, "_group_transport"),
        ):
            if groups:
                ctrl.validate_group_request()
            else:
                with pytest.raises(ServiceValidationError):
                    ctrl.validate_group_request()


@pytest.mark.parametrize(
    ("app", "name", "layout"),
    [
        ("ilift", "A8RM12345", "A8RM"),
        ("ilift", "200IV2-1", "A8RM"),
        ("ilift", "MPE_HJ001234", "ZRA2"),
        ("ilift", "200I1234", None),
        ("fule", "200I1234", "A8RM"),
        ("ilift", "208A141", None),
        ("dezzen", "208A141", "A8RM"),
        ("dezzen", "200U&I-1", "A0RM"),
        # Names of six or seven characters crash the apps.
        ("ilift", "400I12", "A0RM"),
        # The app asks for the code.
        ("ilift", "QRRM1234", None),
        ("mika", "COOL TOUCH", None),
        # A page this build does not have yet, and a desk.
        ("ilift", "E3RM1234", None),
        ("dezzen", "E3RM1234", "E3RM"),
        ("mika", "WFRM1234", None),
        ("mika", "GXRM1234", None),
        ("ohkawa", "GXRM1234", "GXRM"),
    ],
)
def test_the_bluetooth_name_picks_the_page(app, name, layout):
    assert profile.APPS[app].layout_for_name(name) == layout


def test_name_admission_and_russian_page():
    ilift, mika = profile.APPS["ilift"], profile.APPS["mika"]
    assert ilift.scan_matches("QRRM1234") and mika.scan_matches("Cool Touch 2")
    assert not ilift.scan_matches("Cool Touch 2") and not ilift.scan_matches("ZR901234")
    assert not ilift.scan_matches("A8R") and not ilift.scan_matches(None)
    assert ilift.layout_for_name("OTRM0001") == "OTRM"
    assert ilift.layout_for_name("OTRM0001", russian=True) == "O0RM"


@pytest.mark.parametrize(
    ("app", "name", "layout"),
    [
        ("dezzen", "E3RM0001", "E3RM"),
        ("fule", "200I1234", "A8RM"),
        # A page this app does not have yet, and a receiver without a code.
        ("ilift", "E3RM0001", None),
        ("mika", "QRRM0001", None),
    ],
)
async def test_setup_suggests_the_code_in_the_bluetooth_name(hass, app, name, layout):
    flow = setup_flow(hass, name)
    info = _info(name=name)
    # The name came in this receiver's own packet.
    flow._discovery_info = SimpleNamespace(
        name=name, address=info.address, service_uuids=[], manufacturer_data={}, raw=None,
        advertisement=SimpleNamespace(local_name=name, platform_data=("scanner",)),
    )
    result, _ = await answer(flow, app)
    assert result["step_id"] == "profile_questions"
    marker = fields(result)["product_type"]
    suggested = (marker.description or {}).get("suggested_value")
    if layout is None:
        assert suggested is None and marker.default is vol.UNDEFINED
        return
    assert layout in (suggested, marker.default is not vol.UNDEFINED and marker.default())
    with patch.object(flow, "_finish_with_verify") as finish:
        await flow.async_step_profile_questions({"product_type": layout, "advanced": {}})
    saved = finish.call_args.args[0]
    assert (saved["bed_type"], saved["protocol_variant"], saved["product_type"]) == (
        "richmat_classic_apps", app, layout,
    )
    assert saved["ble_device_name"] == name


async def test_joining_and_leaving_a_group_sends_the_reports_text():
    for name, sent in (("1234", "41542b47524f5550313233340d0a"), (None, "41542b524542494e440d0a")):
        ctrl, coord = make("platinum", "A8RM")
        group = route(0)
        group.uuid = "0000ffe0-0000-1000-8000-00805f9b34fb"
        write = channel("0000ffe2-0000-1000-8000-00805f9b34fb", "write")
        group.characteristics = [write, channel("0000ffe1-0000-1000-8000-00805f9b34fb", "notify")]
        coord.client.services = Services([group])

        @asynccontextmanager
        async def guard():
            yield AsyncMock(return_value=True)

        coord.async_connection_operation_guard = guard
        with virtual_clock():
            await ctrl.async_group(name)
        assert packets(coord) == [sent]
        assert coord.client.write_gatt_char.await_args.args[0] is write
