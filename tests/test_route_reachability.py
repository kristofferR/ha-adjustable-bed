"""Every frame a model's command table says it has must reach the wire for that model.

A command table keyed by model, product, selector or layout lists what the app
sends for each one. A row only counts as implemented when a user can send it:
this builds each model's controller the way setup does, operates every entity
it creates (``tests/entity_sends.py``) and fails for each row whose frame never
reaches the wire. A frame in a table with a vector test, but no entity or action
that sends it, is the gap this catches.

Rows the tables leave out (excluded, diagnostic or value-dependent) are left out
by the tables' own data, never by a list here. A family whose committed table
lists rows no app screen reaches, with that reachability recorded only outside
the repository, stays out: Sleepy's Elite's frozen route table holds every app
builder per selector, including builders no screen calls (#1526).

    uv run --no-sync python -m tests.test_route_reachability   # print every gap
"""

from __future__ import annotations

import asyncio
import functools
import gzip
import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from tests.entity_sends import Operation, entity_sends, layouts, scenario, scenario_ids
from tests.test_sleep_assist_pro_catalog import CASES as SLEEP_ASSIST_PRO_CASES
from tests.test_sleep_assist_pro_catalog import check_picker_reachability
from tests.test_yzm_p1 import general_status, lift_status, waist_status
from tests.test_yzm_p1 import launch as launch

FIXTURES = Path(__file__).parent / "fixtures"


Frames = bytes | tuple[bytes, ...]


@dataclass(frozen=True, slots=True)
class Case:
    """One model's table rows and the setup that reaches that model."""

    family: str
    model: str
    scenario: Any
    # Row label -> the frame the table says this model sends for it, or the
    # frames of each route the model's receiver may use (any one reaches it).
    # A callable reads them from the controller setup built, for a family whose
    # profile setup resolves from the receiver.
    rows: Mapping[str, Frames] | Callable[[Any], Mapping[str, Frames]] = field(default_factory=dict)
    # Reports the bed sends before each operation, where the controller needs one.
    before: tuple[bytes, ...] = ()
    # The controller calls the family's own actions make.
    family_actions: Callable[[Any], Iterable[Operation]] | None = None
    # A GATT layout in place of the scenario's stored one.
    layout: dict[str, Any] | None = None

    @property
    def id(self) -> str:
        return f"{self.family}:{self.model}"


# First seat is always the initial view, even for a disabled first selector.
KOMFYD_SEAT_BANKS = (
    "1",
    "13",
    "13",
    "1",
    "123",
    "12",
    "123",
    "13",
    "1",
    "12",
    "13",
    "123",
    "123",
    "123",
    "123",
)
KOMFYD_SELECTABLE_SEATS = (
    "",
    "13",
    "3",
    "1",
    "123",
    "12",
    "23",
    "13",
    "1",
    "2",
    "3",
    "123",
    "123",
    "123",
    "123",
)
KOMFYD_SEAT_AXES = {
    "headrest": (0x01, 0x02, 0x03),
    "recline": (0x05, 0x04, 0x06),
    "footrest": (0x04, 0x05, 0x06),
    "lumbar": (0x07, 0x08, 0x09),
}


@pytest.mark.parametrize(
    ("raw", "acu"), [(raw, 0x1123) for raw in range(1, 16)] + [(5, 0x1832)],
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_seating_ha_entities_reach_every_bank(
    hass, mock_bleak_client, raw, acu, monkeypatch,
):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.beds.kaidi.comfy import LOCK_OWNER, LOCK_STATUS
    from tests.test_komfyd_seating import SeatingHarness, entry_data, seat_test_pacing

    seat_test_pacing(monkeypatch)
    h = SeatingHarness(hass, mock_bleak_client, entry_data(raw, acu))
    await h.start()
    select_entity = h.entity("select", "komfyd_active_seat")
    if len(KOMFYD_SEAT_BANKS[raw - 1]) == 1:
        assert select_entity is None
    else:
        assert h.state(select_entity).state == "1"

    for bank in map(int, KOMFYD_SEAT_BANKS[raw - 1]):
        if bank != 1:
            await h.select(bank)
            assert h.state(select_entity).state == str(bank)
            options = h.state(select_entity).attributes["options"]
            assert options == list(KOMFYD_SELECTABLE_SEATS[raw - 1])
            if "1" not in options:
                with pytest.raises(ServiceValidationError):
                    await h.select(1)
                h.expect()

        # 1123 gives three controls on seat 1, combined on seat 2, and posture
        # only on seat 3 except for the two-seat receivers. 1832 exercises the
        # reverse arrangement and a bank-3 ACU nibble with its high bit set.
        if acu == 0x1832:
            motors = ("headrest", "recline") if bank == 1 else ("headrest", "footrest", "lumbar")
        else:
            motors = (
                ("headrest", "footrest", "lumbar") if bank == 1
                else ("headrest", "recline") if bank == 2 or raw in (2, 3)
                else ()
            )
        for key in KOMFYD_SEAT_AXES:
            entity = h.entity("cover", f"seat_{bank}_{key}")
            if key not in motors:
                assert entity is None
                continue
            up, down, release = KOMFYD_SEAT_AXES[key]
            group = 2 if raw in (2, 3) and bank == 3 else bank
            shift = (group - 1) * 9
            await h.call("cover", "open_cover", entity)
            h.expect(up + shift, release + shift)
            await h.call("cover", "close_cover", entity)
            h.expect(down + shift, release + shift)

        await h.press("komfyd_seating_upright")
        h.expect(0x1E + bank, 0x1B + bank)
        await h.press("komfyd_seating_reclined")
        h.expect(0x21 + bank, 0x1B + bank)
        for slot in range(1, 5):
            await h.press(f"preset_memory_{slot}")
            h.expect(0x28 + slot + (bank - 1) * 8)
            with pytest.raises(ServiceValidationError):
                await h.press(f"program_memory_{slot}")
            h.expect()
            await h.press(f"program_memory_{slot}", confirmed=True)
            h.expect(0x24 + slot + (bank - 1) * 8)

        await h.press("komfyd_seating_lock")
        h.expect(0x3C + bank)
        assert h.runtime.controller_state[LOCK_STATUS] == "local"
        with pytest.raises(ServiceValidationError):
            await h.press("komfyd_seating_upright")
        with pytest.raises(ServiceValidationError):
            await h.press("komfyd_seating_unlock")
        h.expect()
        await h.press("komfyd_seating_unlock", confirmed=True)
        h.expect(0x3F + bank, 0x46)
        assert h.runtime.controller_state[LOCK_STATUS] == "unlocked"
        assert h.runtime.controller_state[LOCK_OWNER] == 0

    assert h.entity("switch", "comfy_timer") is None
    assert h.entity("button", "comfy_h_increase") is None
    assert h.entity("button", "preset_flat") is None
    if len(KOMFYD_SEAT_BANKS[raw - 1]) > 1:
        stale = h.entity("cover", "seat_1_headrest")
        assert h.state(stale).state == "unavailable"
        await h.call("cover", "open_cover", stale)
        h.expect()
    assert await hass.config_entries.async_unload(h.entry.entry_id)


@pytest.mark.parametrize(
    ("model", "features"),
    (
        ("IoT-MatT", "SA"),
        ("WTC-Matt", "SA"),
        ("WTC-01", "SL"),
        ("RZT-TP", "SLB"),
        ("WTC-02", "SLB"),
        ("WTC-03", "SLB"),
        ("WTC-04", "SLB"),
        ("WTC-X0A", "SAHV"),
        ("WTC-X1", "M"),
        ("WTC-X2", "F"),
        ("WTC-X3", "SAF"),
        ("WTC-X3H", "SAFH"),
        ("WTC-X4A", "SAHVM"),
        ("WTC-X4B", "SAFHV"),
        ("WTC-X5", "SFB"),
        ("WTC-X6A", "SBHVM"),
        ("WTC-X6B", "SFBHV"),
        ("WTC-XAB", "SFBM"),
        ("WTC-X3AB", "SAFM"),
        ("WTC-XABV", "SAFBM"),
        ("WTC-BCG", "SB"),
        ("BCG", "SB"),
        ("other", ""),
    ),
)
async def test_auto_pilot_2_routes(
    model,
    features,
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    monkeypatch,
):
    """S setup, A sensors, L legacy, B BCG, F firmness, H heat, V vibration, M massage."""
    from homeassistant.exceptions import ServiceValidationError

    from scripts.wire_beds.auto_pilot_2 import USER
    from tests import auto_pilot_2_vectors as v
    from tests.auto_pilot_2_support import attach, writes

    run, _, _, _, control = await attach(hass, mock_bleak_client, monkeypatch, model)
    status = await run("status")
    assert status["pic"] == "0.1.14"
    assert bool(status["status"]["angles"]) == ("A" in features and "B" not in features)
    assert bool(status["sleep"]) == ("B" in features)
    if "S" in features:
        person = {"weight": 80, "height": 180, "age": 40, "sex": "male"}
        if "L" in features:
            person["chambers"] = list(range(7))
        await run("configure", mattress_side="right", people={"right": person}, confirmed=True)
        assert writes(mock_bleak_client) == [v.T009] + ([v.T010] if "L" in features else [])
    else:
        with pytest.raises(ServiceValidationError):
            await run("configure", people={"left": USER}, confirmed=True)
    if "A" in features:
        await run("calibrate_sensors", confirmed=True)
        assert writes(mock_bleak_client) == [v.T016]
    if "F" in features:
        await run("firmness", mattress_side="left", firmness="soft")
        assert writes(mock_bleak_client) == [v.T103]
    else:
        with pytest.raises(ServiceValidationError):
            await run("firmness", firmness="soft")
    if any(key in features for key in "HVM"):
        await control("select", "auto_pilot_2_side", "left")
    if "H" in features:
        await control("select", "auto_pilot_2_duration", "5")
        await control("switch", "auto_pilot_2_heater", True)
        assert writes(mock_bleak_client) == [v.T039]
        await control("switch", "auto_pilot_2_heater", False)
        assert writes(mock_bleak_client) == [v.T046]
    if "V" in features:
        await control("number", "auto_pilot_2_intensity", 6)
        await control("switch", "auto_pilot_2_vibration", True)
        assert writes(mock_bleak_client) == [v.T040]
        await control("switch", "auto_pilot_2_vibration", False)
        assert writes(mock_bleak_client) == [v.T047]
    if "M" in features:
        await control("select", "massage_timer", "5 min")
        assert writes(mock_bleak_client) == [v.T041]
        await control("switch", "auto_pilot_2_massage", False)
        assert writes(mock_bleak_client) == [v.T080]


@pytest.mark.parametrize("key", ("1", "2", "3", "4", "5"))
async def test_aireloom_adapt_routes(
    key, hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations, monkeypatch,
):
    from custom_components.adjustable_bed.profiles.aireloom_adapt import LAYOUTS
    from tests import aireloom_adapt_vectors as vectors
    from tests.aireloom_adapt_support import attach, writes

    run, _, _, _ = await attach(hass, mock_bleak_client, monkeypatch, key)
    status = await run("status")
    assert len(status["pressures"]) == 12
    assert len(status["display"]["levels"]) == (16 if key == "4" else 8)
    assert status["targets"][0] == {"value": -6, "unit": "s"}
    assert (await run("configuration"))["left_calibration"] == -2
    assert writes(mock_bleak_client) == [vectors.CONFIG]
    downloaded = await run("correct", confirmed=True)
    assert writes(mock_bleak_client)[1:] == [vectors.CORRECTIONS[key], "ff00"]
    assert downloaded["sessions"][0]["targets"][0] == {"value": 10, "unit": "s"}
    assert downloaded["sessions"][0]["movements"][0][1]["pressures"][0] == 138
    result = await run("erase", confirmed=True, saved=True, archive=downloaded["archive"])
    assert result["result"] == "erased"
    assert writes(mock_bleak_client)[1:] == ["ff00", vectors.ERASE]
    for side in LAYOUTS[key].sides:
        response = await run("apply_profile", source="saved", mattress_side=side,
                             levels="00112345", weight=75.8, height=180, confirmed=True)
        assert response["result"] == "reported"
        frames = writes(mock_bleak_client)
        expected = {"left": vectors.LEFT, "right": vectors.RIGHT,
                    "both": vectors.MIRROR if key == "1" else vectors.BOTH}
        assert frames[-2] == expected[side] and frames[-1].startswith("0f0f")
        assert frames[:-2] == [frame for target, weight, _, frame in vectors.CALIBRATION
                               if weight == 75.8 and side in (target, "both")]
        await run("stop_session", mattress_side=side, confirmed=True)
        clock, stop = writes(mock_bleak_client)
        assert clock.startswith("0f0f")
        assert stop == vectors.STOPS["both" if key == "5" else side]


@pytest.mark.parametrize(
    "sid", ("adaptiq:restore", "adaptiq:v2", "adaptiq:v2:restore-active")
)
def test_adaptiq_characteristic_routes(sid: str) -> None:
    """The same bytes have different effects depending on the destination."""
    vectors = json.loads((FIXTURES / "adaptiq/vectors.json").read_text())

    def presets(controller: Any) -> Iterator[Operation]:
        from custom_components.adjustable_bed.profiles.adaptiq import POSTURES

        # The preceding switch test leaves detection on. Replace the profile
        # explicitly before assigning individual presets.
        yield "action:adaptiq_profile=select", functools.partial(
            controller.profile_action, "select_profile", body="undefined", weight_kg=80, enabled=False
        )
        if sid == "adaptiq:v2":
            # On V2 a fifth bound target is reachable via the shared sweep.
            for level in range(11):
                yield "action:adaptiq_profile=apply", functools.partial(
                    controller.profile_action, "apply", adjustments=[level - 5] * 5
                )
        for args, _, _ in vectors:
            if args["kind"] != "profile":
                continue
            key = args["selector"].lower()
            edits = [
                round(level * 10) - 5 - offset
                for level, offset in zip(args["value"], POSTURES[key], strict=True)
            ]
            yield f"action:adaptiq_profile={key}", functools.partial(
                controller.profile_action, "assign",
                posture=key, adjustments=edits,
            )
        yield "action:adaptiq_profile=enable", functools.partial(
            controller.profile_action, "select_profile", enabled=True
        )

    drive = asyncio.run(entity_sends(scenario(sid), family_actions=presets))
    reached = {(s.char, s.payload.hex()) for s in drive.sends if s.source != "connect"}
    expected = {
        (uuid, payload)
        for args, uuid, payload in vectors
        if not (sid.endswith("restore-active") and args["kind"] == "cell" and args["selector"] == 5)
    }
    assert not (missing := expected - reached), sorted(missing)


def softide_cases() -> Iterator[Case]:
    from custom_components.adjustable_bed.profiles import softide as app

    for sid in ("softide", *scenario_ids("softide:")):
        # ATT mode is covered independently by the two-way wire scenarios.
        if sid.endswith(":no_response"):
            continue
        selected = scenario(sid)
        settings = {**selected.entry_data, app.CONF_PREPARE: True}
        profile = app.selected(settings)
        rows = {"query": app.frame("query")}
        for axis in profile.axes:
            for direction in ("up", "down"):
                key = f"{axis}_{direction}"
                rows[key] = app.frame(key)
        for action in profile.controls:
            rows[action] = app.frame(action)
        for action in profile.programs:
            for step, (_, frame) in enumerate(app.program(action)):
                rows[f"{action}:{step}"] = frame
        if profile.controls:
            rows["prepare_frequency"] = app.frame("prepare_frequency")
        if profile.route == "primary":
            rows["stop"] = app.frame("stop")
            rows["disable_uploads"] = app.frame("disable_uploads")
        yield Case("softide", f"{profile.model}:{profile.route}", replace(selected, entry_data=settings), rows)


def homelink_cases() -> Iterator[Case]:
    """Each targeted command in the same layouts as the signed advertising values."""
    from custom_components.adjustable_bed.codec.homelink import angles
    from custom_components.adjustable_bed.profiles.homelink import DIRECTIONS, PRESETS, STOP

    rows = {**DIRECTIONS, "stop": STOP, **{name: angles(*pair) for name, pair in PRESETS.items()}}
    for key in scenario_ids("homelink"):
        yield Case("homelink", key, scenario(key), rows)


def ativita_cases() -> Iterator[Case]:
    """Every Ativitá app, both motor layouts and their live control menus."""
    from custom_components.adjustable_bed.codec import ativita as wire
    from custom_components.adjustable_bed.profiles import ativita as app

    def section(key: str) -> str:
        return {"@U": "U", "P": "O", "T": "V", "I": "V", "H": "V", "J": "V"}.get(key, key.removeprefix("W"))

    for profile, settings in app.PROFILES.items():
        if profile == "ativita_lite":
            continue
        for dual in (False, True):
            name = profile + (":dual" if dual else "")
            rows = {
                f"{bank}:{code}": wire.motion(bank, code)
                for bank in app.BANKS if dual or bank == "M"
                for code in ("", *wire.DIRECTIONS)
                if "M" not in settings.sections_off
            }
            for key, options in {
                **settings.timers,
                "L": app.QUANTICA["M" if dual else "H"],
                "F": range(1, len(app.SIDES) + 1),
                "@U": range(1, len(app.SIDES) + 1),
                "O": range(1, len(app.COLORS) + 1),
                "B": (1, app.MODES["X" if dual else ""]),
                "H": (1, 10), "I": (1, 4), "D": (10,),
                **({"T": (1, 10)} if dual else {}),
                **dict.fromkeys(("N", "WB", "WV", "WU", "WO", "WL"), (0, 1)),
            }.items():
                if key in ("WO", "O", "P") and not settings.manual_light:
                    continue  # Only the routine rows below can write these settings.
                if section(key) in settings.sections_off:
                    continue
                for option in options:
                    rows[f"{key}{option}"] = wire.setting(key, option)
            for routine, card in app.ROUTINES.items():
                for frame in app.routine_frames(card, set()):
                    rows[f"{routine}:{frame.decode()}"] = frame
            for day in settings.day_codes:
                rows |= {f"{day}{on}": wire.setting("R" + day, on) for on in (0, 1)}
            yield Case("ativita", name, scenario(name), rows)

    lite = app.PROFILES["ativita_lite"]
    codes = ((), *((code,) for code in wire.DIRECTIONS), *lite.combined.values())
    rows = {"+".join(code) or "stop": wire.motion("M", *code) for code in codes}
    for key, options in {
        **lite.timers, "L": app.QUANTICA["H"], "B": range(1, 21, 19), "D": (10,),
        "F": range(1, 4), "O": range(1, 14), "H": (1, 10), "I": (1, 4),
        **dict.fromkeys(("N", "WB", "WV", "WU", "WO", "WL", "WG", "RRE"), (0, 1)),
        **{"R" + day: (0, 1) for day in wire.DAYS},
    }.items():
        rows |= {f"{key}{option}": wire.setting(key, option) for option in options}
    yield Case("ativita", "ativita_lite", scenario("ativita_lite"), rows)
    # A head-only board with two zones: N slots stay in every movement write.
    rows = {
        "+".join(code) or "stop": wire.motion("M", *code, absent=("PC", "PB"))
        for code in ((), ("CC",), ("CB",))
    }
    rows |= {f"points {on}": wire.points("s", set(on)) for on in ((0,), (3,), (0, 3))}
    yield Case("ativita", "ativita_lite:partial", scenario("ativita_lite:partial"), rows)


def auping_cases() -> Iterator[Case]:
    """The bed information picks the motors, and whether each side has its own controls."""
    from scripts.wire_beds.auping import record
    from tests.auping_vectors import VECTORS

    for sid in scenario_ids("auping"):
        setup = scenario(sid)
        counts = setup.receiver_options["bed"]
        bed_type, left, right = record(*counts)[90:93]
        double = bed_type == 1 or counts == [0, 0, 0]
        motors = 3 if counts == [0, 0, 0] else max(n if n in (2, 3) else 1 for n in (left, right))
        shown = {None, "BACK", *(("LEGS",) if motors > 1 else ()), *(("HEAD",) if motors > 2 else ())}
        rows = {
            f"{action} {uuid}": bytes.fromhex(frame)
            for action, inputs, frames in VECTORS
            # The alarm needs a time, which the generic operations do not set.
            if not str(inputs["kind"]).startswith("alarm")
            and inputs.get("motor") in shown
            and (double or inputs["side"] != "AB" or inputs["kind"] in ("move", "snore"))
            for uuid, frame in frames
        }
        yield Case("auping", sid, setup, rows)


def leisi_cases() -> Iterator[Case]:
    """Every key of the layout. A side is selected before each command, for the side it is for."""
    from tests.leisi_vectors import CONTROLS

    for layout, sid in (("standard", "leisi"), ("lumbar", "leisi:lumbar"), ("sides", "leisi:sides")):
        yield Case(
            "leisi", layout, scenario(sid),
            {
                action: bytes.fromhex(frame) for action, frame, layouts in CONTROLS
                # Only a Left or Right device selects one side; test_leisi.py covers those.
                if layout in layouts and action not in ("select_left", "select_right")
            },
        )


def medeli_lace_cases() -> Iterator[Case]:
    """Each proved key has a control on every layout where the app sends it."""
    from tests.test_medeli_lace_vectors import LACE, MEDELI, key_frames

    for app, data in (("medeli", MEDELI), ("lace_smart_bed", LACE)):
        for motors, sid in ((2, app), (3, f"{app}:lumbar")):
            yield Case(
                "medeli_lace", sid, scenario(sid),
                {f"key {code:02x}": frame for code, frame in key_frames(data).items()
                 if motors == 3 or code not in {9, 10}},
            )


def _moteck_bed_control_actions(controller: Any) -> Iterator[Operation]:
    """The routine action, with every choice it offers."""
    from tests.moteck_bed_control_vectors import ROUTINES

    for position, massage, level, minutes, light, frame in ROUTINES:
        yield f"routine {frame}", functools.partial(
            controller.run_routine, position=position, massage=massage, level=level,
            minutes=minutes, light=light,
        )


def moteck_bed_control_cases() -> Iterator[Case]:
    """Every remote against its keys. Bed 2 needs a Right device; test_moteck_bed_control.py has it."""
    from tests import moteck_bed_control_vectors as v

    for remote, motors in v.MOTORS.items():
        steps = v.STEPS if remote != "t1" else {key: pair[0] for key, pair in v.STEPS_T1.items()}
        frames = {
            "stop": v.STOP[0], "light": v.LIGHT[0], "massage off": v.MASSAGE_OFF[0],
            **{f"{key} {way}": frame for key, pair in motors.items()
               for way, frame in zip(("up", "down"), pair, strict=True)},
            **{f"{action} {name}": pair[0]
               for action, table in (("recall", v.RECALL), ("save", v.SAVE), ("reset", v.RESET))
               for name, pair in table.items()},
            **steps,
            **{f"wave {wave}": pair[0] for wave, pair in v.WAVE.items()},
            "massage time": v.TIME[10][0],
            **{f"routine {row[-1]}": row[-1] for row in v.ROUTINES},
        }
        yield Case(
            "moteck_bed_control", remote,
            scenario("moteck_bed_control" if remote == "t2" else f"moteck_bed_control:{remote}"),
            {label: bytes.fromhex(frame) for label, frame in frames.items()},
            family_actions=_moteck_bed_control_actions,
        )


def mok_planet_cases() -> Iterator[Case]:
    """The bed's one layout. The first piece of a frame holds everything but the checksum's end."""
    from zlib import crc32

    from tests.mok_planet_vectors import VECTORS

    def starts(frame: bytes) -> tuple[bytes, ...]:
        """The frame with every sequence number the app can give it."""
        heads = (frame[:11] + bytes((0, sequence)) + frame[13:-8] for sequence in range(127))
        return tuple((head + crc32(head).to_bytes(4))[:20] for head in heads)

    rows = {name: starts(bytes.fromhex(frame)) for name, (_, frame) in VECTORS.items()}
    yield Case("mok_planet", "mok_planet", scenario("mok_planet"), rows)


def mobe_motionbed_cases() -> Iterator[Case]:
    """The app's one layout. Three saves need the preset before them to be over."""
    from tests import mobe_motionbed_vectors as v

    def saves(controller: Any) -> Iterator[Operation]:
        async def save(name: str) -> None:
            await controller.stop_all()
            await controller.save(name)

        for name in v.SAVES:
            yield f"save:{name}", functools.partial(save, name)

    rows = {"start": v.INIT, "release": v.RELEASE, "stop": v.STOP, **v.MOVES}
    rows |= {f"preset {name}": frame for name, frame in v.PRESETS.items()}
    rows |= {f"save {name}": frame for name, frame in v.SAVES.items()}
    yield Case(
        "mobe_motionbed", "mobe_motionbed", scenario("mobe_motionbed"),
        {name: bytes.fromhex(frame) for name, frame in rows.items()}, family_actions=saves,
    )


def ictrl_x1_cases() -> Iterator[Case]:
    """The entry reply picks the controls. Stored local slots supply the recall targets."""
    from dataclasses import replace

    from tests.ictrl_x1_vectors import (
        B1_MEMORIES,
        DIRECTIONS,
        K1_MEMORIES,
        LAYOUTS,
        MEMORIES,
        QUERY,
        STOP,
    )

    for app, slots in (("ictrl_x1", MEMORIES), ("ictrl_k1", K1_MEMORIES), ("ictrl_b1", B1_MEMORIES)):
        for number, (_, motors, home) in LAYOUTS.items():
            setup = scenario(f"{app}:{number}" if number else app)
            rows = {"query": bytes.fromhex(QUERY), "stop": bytes.fromhex(STOP)}
            axes = ("back",) if app == "ictrl_b1" else motors
            rows.update({
                key: bytes.fromhex(frame) for key, frame in DIRECTIONS.items()
                if key.split("_")[0] in axes
            })
            if home:
                rows["home"] = bytes.fromhex(home)
            if number < 10 or app == "ictrl_b1":
                setup = replace(setup, restored_state={str(n): v[0] for n, v in slots.items()})
                rows.update({f"recall_{n}": bytes.fromhex(v[1]) for n, v in slots.items()})
            yield Case(app, str(number), setup, rows)


def doctor_sleep_cases() -> Iterator[Case]:
    """Numbered and bare-name controls, then the reply-hydrated callback maps."""
    from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog, details
    from custom_components.adjustable_bed.codec.richmat import command

    for key, model in catalog("doctor_sleep").items():
        for route in ("L", "C") if model.features.call else ("L",):
            rows = {
                f"{control.group}:{control.kind}:{control.code:02x}": command(control.code)
                for control in model.controls
                if control.route == route or route == "L" and control.route == "B"
            }
            for source, target in details("doctor_sleep", key).speech:
                rows[f"shortcut:{source:02x}"] = command(target)
            before = ("6e900001ff", "6e09010078") if route == "C" else ("6e0e00037f",)
            yield Case(
                "doctor_sleep", f"{key}:{route}",
                scenario("doctor_sleep", id="doctor_sleep:routes", protocol_variant=f"model_{key}"),
                rows, before=tuple(bytes.fromhex(frame) for frame in before),
            )


def ruf_motor2_cases() -> Iterator[Case]:
    """The fixed six-key page on every startup branch and setup selector."""
    move = {
        "head up": "6e01002493",
        "head down": "6e01002594",
        "foot up": "6e01002695",
        "foot down": "6e01002796",
        "both up": "6e01002998",
        "both down": "6e01002a99",
        "release": "6e01006edd",
    }
    for sid in ("ruf_betten", *scenario_ids("ruf_betten:")):
        yield Case(
            "ruf_motor2", sid, scenario(sid),
            {name: bytes.fromhex(frame) for name, frame in move.items()},
        )


def vitapur_cases() -> Iterator[Case]:
    """Vitapur RisePro 1.0.1: the controls each of its seven layouts shows, as report vector ids."""
    from tests.jiecang_vectors import VITAPUR_VECTORS

    heads, feet = ("01", "02"), ("03", "04")
    moves = {
        "standard_2": (*heads, *feet),
        "standard_3_neck": ("19", "1A", *heads, *feet),
        "standard_3_lumbar": (*heads, "1B", "1C", *feet),
        "standard_3_hi_low": (*heads, *feet, "19", "1A"),
        "standard_3_split_upper": (*heads, "20", "21", "23", "24", *feet),
        "standard_4_legacy": ("19", "1A", *heads, "1B", "1C", *feet),
        "standard_4_bilateral": (*heads, "20", "21", "23", "24", *feet, "2A", "2B", "2C", "2D"),
    }
    for layout, opcodes in moves.items():
        divided = layout == "standard_4_bilateral"
        second = "22" if divided or layout == "standard_3_split_upper" else "14"
        form = "NEW" if divided else "OLD"
        labels = [
            *(f"{form}-{opcode}" for opcode in (*opcodes, "07", "08", "09", "11", "16")),
            *(f"{form}-{zone}-{level}" for zone in ("12", second) for level in (0, 2, 3, 4)),
            "OLD-28", "NEW-2A", "NEW-2B", "ANY-0A", "ANY-0B", "ANY-0C", "ANY-0D", "ANY-0F", "ANY-4E0", "NEW-4E",
        ]
        if not divided:
            labels.append("ANY-29")
        sid = "vitapur_risepro" if layout == "standard_4_legacy" else f"vitapur_risepro:{layout}"
        # The snapshot's lumbar bed fails the app's light test; a passing one offers every control.
        yield Case(
            "vitapur_risepro", layout, scenario(sid, receiver_options={"automatic_report": False}),
            {label: bytes.fromhex(VITAPUR_VECTORS[label]) for label in labels},
        )


def dream_motion_cases() -> Iterator[Case]:
    """Dream Motion 2.4.3: every live command on the layouts whose screen offers it, by report action."""
    from tests.jiecang_vectors import DREAM_MOTION, DREAM_MOTION_VECTORS

    scenarios = {
        "2": "standard_2", "3-neck": "standard_3_neck", "3-lumber": "standard_3_lumbar",
        "3-hilow": "standard_3_hi_low", "3-topsplit": "standard_3_split_upper", "4": "standard_4_legacy",
    }
    everywhere = (
        "zero_gravity", "flat", "anti_snore", "yoga", "memory1_save", "memory1_recall", "memory2_save",
        "memory2_recall", "light_toggle", "massage_stop", "massage_mode", "human_sensor_toggle", "release",
    )
    for key, layout in scenarios.items():
        labels = list(everywhere)
        for action, inputs, _ in DREAM_MOTION_VECTORS:
            if action.startswith(f"layout {key} / massage "):
                labels += (f"massage_{action.rpartition(' ')[2]}_{level}" for level in (0, 2, 3, 4))
            elif action.startswith(f"layout {key} / "):
                labels += (str(inputs["up"]), str(inputs["down"]))
        sid = "dream_motion" if layout == "standard_4_legacy" else f"dream_motion:{layout}"
        # A bed that never reports its sensor setting keeps the toggle button.
        yield Case(
            "dream_motion", layout, scenario(sid, receiver_options={"sensor_report": False}),
            {label: bytes.fromhex(DREAM_MOTION[label]) for label in labels},
        )


def dreamotion_108_cases() -> Iterator[Case]:
    """Dream Motion 1.0.8 motions, presets, memories, massage and light per layout."""
    from tests.dreamotion_108_vectors import CASES, MOVEMENT

    for layout, opcodes in MOVEMENT.items():
        bilateral = layout in ("standard_4_bilateral", "split_after_bilateral")
        split = layout in ("standard_3_split_upper", "split_series", "split_after_bilateral")
        motion_payload = "0000" if layout == "standard_4_bilateral" else "01"
        preset_payload = "0000" if bilateral else "01"
        zone_prefix = "00" if bilateral else "08"
        zones = ("12", "22") if bilateral or split else ("12", "14")
        variants = {
            "standard_3_neck": "g3", "standard_3_hi_low": "g3",
            "standard_4_legacy": "g3", "split_series": "g3",
        }
        labels = [
            *(op + motion_payload for op in opcodes.split()),
            *(op + preset_payload for op in ("07", "08", "09")),
            "0a0000", "0b0000", "0c0000", "0d0000", "280000", "290000", "0f0000", "4e0000",
            *(zone + zone_prefix + level for zone in zones for level in ("00", "02", "03", "04")),
            "110000" if bilateral else "1108", "160000" if bilateral else "160a",
        ]
        if layout == "split_after_bilateral":
            labels.extend(zone + "08" + level for zone in zones for level in ("00", "02", "03", "04"))
        sid = f"jiecang_app:dreamotion_108:{layout}:{variants.get(layout, 'g1')}"
        yield Case("dreamotion_108", layout, scenario(sid), {key: CASES[bytes.fromhex(key)] for key in labels})


def dream_comfort_cases() -> Iterator[Case]:
    """Dream Comfort 1.0.0: the controls each of its seven layouts shows, as report vector ids."""
    from tests.jiecang_vectors import DREAM_COMFORT

    parts = {
        "standard_2": ("back", "leg"),
        "standard_3_neck": ("neck", "back", "leg"),
        "standard_3_lumbar": ("back", "lumbar", "leg"),
        "standard_3_hi_low": ("back", "leg", "neck"),
        "standard_3_split_upper": ("back", "right_back", "both_backs", "leg"),
        "standard_4_legacy": ("neck", "back", "lumbar", "leg"),
        "standard_4_bilateral": tuple(
            f"v7_{side}_{part}" for side in ("left", "right", "both") for part in ("head", "foot")
        ),
    }
    for layout, moves in parts.items():
        divided = layout == "standard_4_bilateral"
        prefix = "v7_" if divided else ""
        zones = ("left", "right") if divided else ("first", "right" if layout == "standard_3_split_upper" else "leg")
        labels = [
            *(f"{part}_{direction}" for part in moves for direction in ("up", "down")),
            *(prefix + key for key in ("zg", "flat", "anti_snore", "massage_mode", "massage_stop")),
            *(f"{prefix}massage_{zone}_{level}" for zone in zones for level in (0, 2, 3, 4)),
            "yoga", "memory1_go", "memory1_save", "memory2_go", "memory2_save", "light_toggle",
            "release_short", "release_long",
        ]
        sid = "dream_comfort" if layout == "standard_4_legacy" else f"dream_comfort:{layout}"
        yield Case(
            "dream_comfort", layout, scenario(sid), {label: bytes.fromhex(DREAM_COMFORT[label]) for label in labels},
        )


def dream_relax_cases() -> Iterator[Case]:
    """Dream Relax 1.0.1: every live frame the app shows for each of its three beds."""
    from tests.jiecang_vectors import DREAM_RELAX

    everywhere = {key: DREAM_RELAX[key] for key in ("P1.release", "P1.reset")}
    one_byte = {
        key: frame for key, frame in DREAM_RELAX.items()
        if key.startswith("P1") and "massage" not in key and "query" not in key
    }
    massage = {key: frame for key, frame in DREAM_RELAX.items() if "massage" in key}
    middle = {key: frame for key, frame in DREAM_RELAX.items() if key.startswith("P2") and "query" not in key}
    for model, frames in (
        ("sydney", one_byte), ("vienna", one_byte | massage), ("middle_rail", middle),
    ):
        sid = "dream_relax" if model == "vienna" else f"dream_relax:{model}"
        yield Case("dream_relax", model, scenario(sid), {
            key: bytes.fromhex(frame) for key, frame in (everywhere | frames).items()
        })


def smart_bed_lea_cases() -> Iterator[Case]:
    """Smart Bed LEA 1.2 and Smart Bed 1.2: every live frame the app shows for each bed type."""
    from scripts.wire_beds.jiecang import LEA_TYPES
    from tests.jiecang_vectors import LEA_VECTORS

    for model, (massage, light) in LEA_TYPES.items():
        sid = "smart_bed_lea" if model == "ecstasy" else f"smart_bed_lea:{model}"
        yield Case("smart_bed_lea", model, scenario(sid), {
            key: bytes.fromhex(frame) for key, frame in LEA_VECTORS.items()
            if (massage or "massage" not in key) and (light or key != "light_toggle")
        })


def rmbed_cases() -> Iterator[Case]:
    """The keys the reports list for every layout, on each page its receiver can open."""
    from custom_components.adjustable_bed.codec.richmat import command
    from tests.rmbed_vectors import LAYOUT_KEYS

    replies = {
        # The button-light page, and the music player's USB mode.
        "": ("6e0e00037f", "6e90b000ae"),
        "1": ("6e900001ff", "6e09010078"),
        "2": ("6e900002ff", "6e09010078"),
    }
    # RMBed runs the shared layouts from the same rows: tests/test_rmbed.py.
    for app, pages in (
        ("rm_smart_bed", LAYOUT_KEYS["shared"] | LAYOUT_KEYS["rm_smart_bed"]),
        ("rmbed", LAYOUT_KEYS["rmbed"]),
    ):
        for page, codes in pages.items():
            layout, _, version = page.partition("@")
            # BGRN opens on Left, which is its second mode.
            mode = int(layout == "bgrn")
            yield Case(
                app, page,
                scenario(app, id=f"{app}:routes", protocol_variant=f"model_{layout}"),
                {f"{code:02x}": command(code, mode) for code in bytes.fromhex(codes)},
                before=tuple(bytes.fromhex(frame) for frame in replies[version]),
            )


def fafacasa_cases() -> Iterator[Case]:
    """The keys the report lists for every different layout of 花花卡莎."""
    from custom_components.adjustable_bed.codec.richmat import command
    from tests.fafacasa_vectors import LAYOUTS

    seen = set()
    for layout, (keys, _alarms) in LAYOUTS.items():
        codes = frozenset(key[:2] for key in keys.split())
        if codes in seen:
            continue
        seen.add(codes)
        yield Case(
            "fafacasa", layout,
            scenario("fafacasa", id="fafacasa:routes", protocol_variant=f"model_{layout}"),
            {code: command(int(code, 16)) for code in codes},
        )


def bedtech_cases() -> Iterator[Case]:
    """BedTech: every model's reachable UI routes, each command a frozen frame."""
    from tests.bedtech_vectors import APP_FRAMES

    for model, frames in sorted(APP_FRAMES.items()):
        yield Case(
            "bedtech",
            model,
            scenario(f"bedtech:{model}"),
            frames,
            family_actions=_bedtech_app_commands,
        )


def _bedtech_app_commands(controller: Any) -> Iterator[Operation]:
    """``bedtech_app_command`` for every app action and sleeper, as its handler runs it."""
    from custom_components.adjustable_bed.beds.bedtech.routing import APP_ACTION_CHOICES, app_side

    if not controller.app_model:
        return
    for action in APP_ACTION_CHOICES:
        if action == "stop":
            continue  # The handler sends STOP through the coordinator, as Stop does.
        for sleeper in range(1, 6):
            side = app_side(controller.model, sleeper, action)

            async def run(action: str = action, side: str = side) -> None:
                with controller.side_scope(side):
                    await controller.app_action(action)

            yield f"action:bedtech_app_command={action}:{sleeper}", run


def okin_coway_cases() -> Iterator[Case]:
    from tests.okin_coway_vectors import QUERY, REMOTE

    yield Case(
        "okin_coway", "three_motors", scenario("okin_coway"),
        {key: bytes.fromhex(frame) for key, frame in {**REMOTE, "query": QUERY}.items()},
    )


def keeson_layout_app_cases() -> Iterator[Case]:
    """Keeson layout apps: the accepted reports' actions for each app and layout.

    A receipt's first frame is the action's own; the rest are its refresh and release.
    """
    from custom_components.adjustable_bed.const import CONF_PRODUCT_TYPE

    receipts = json.loads((FIXTURES / "keeson_layout_app/action_receipts.json").read_text())
    qplus = json.loads((FIXTURES / "keeson_layout_app/qplus_frames.json").read_text())
    by_layout: dict[tuple[str, str], dict[str, bytes]] = {}
    for receipt in receipts["receipts"]:
        frames = receipt["attempted_frames_300ms_adapter"]
        by_layout.setdefault((receipt["app"], receipt["layout"]), {})[receipt["key"]] = (
            bytes.fromhex(frames[0])
        )
    for (app, layout), rows in sorted(by_layout.items()):
        if app == "qplus_app" and layout != "MX":
            for variant, side in (("both", "Both"), ("side_a", "A"), ("side_b", "B")):
                yield Case(
                    app,
                    f"{layout}:{variant}",
                    scenario("qplus_app", protocol_variant=variant, entry_data={CONF_PRODUCT_TYPE: layout}),
                    {
                        key: bytes.fromhex(qplus["p1"][f"{int.from_bytes(frame[3:7], 'little'):08x}"][side])
                        for key, frame in rows.items()
                    },
                )
            continue
        if app == "qplus_app":
            rows = {
                key: bytes.fromhex(qplus["mx"][frame[2:].hex()])
                for key, frame in rows.items()
            }
        yield Case(
            app,
            layout,
            scenario(app, id=f"{app}:{layout}", entry_data={CONF_PRODUCT_TYPE: layout}, layout_id=app),
            rows,
        )


def members_mark_cases() -> Iterator[Case]:
    vectors = json.loads((FIXTURES / "members_mark_1_1.json").read_text())
    for layout in ("H", "M1", "M2", "M3"):
        for configured, wire in (("both", "Both"), ("side_a", "A"), ("side_b", "B")):
            rows = {
                row["id"]: bytes.fromhex(row["expected_bytes"])
                for row in vectors
                if row["id"].startswith(f"{layout}-")
                and row["id"].endswith(f"-{wire}")
                and "-btnReset-" not in row["id"]
            }
            rows["release"] = next(
                bytes.fromhex(row["expected_bytes"])
                for row in vectors if row["id"] == f"release-{wire}"
            )
            sid = f"members_mark:{layout}:{configured}"
            yield Case("members_mark", f"{layout}:{configured}", scenario(sid), rows)


def gmcontrol_cases() -> Iterator[Case]:
    """All GM Bed Control screens, including the second press of the local light toggle."""
    from tests.gmcontrol_vectors import EVENTS, OWN_SAVES, SCREENS, sid

    def alternate_light(controller: Any) -> Iterator[Operation]:
        light = next(s for s in controller.controller_button_specs if s.key == "gmcontrol_under_bed_light")
        yield "button:light_again", lambda: light.press_fn(controller)

    for code, controls in SCREENS.items():
        yield Case(
            "gmcontrol", code, scenario(sid(code)),
            {
                f"{key}:{ref}:{byte}": bytes.fromhex(own if byte == stored else byte)
                for key, refs in controls.items()
                for stored, own in (OWN_SAVES.get((code, key), ("", "")),)
                for ref in refs for byte in EVENTS[ref][2].split()
            },
            family_actions=alternate_light if code in {"I1RM", "U5RM"} else None,
        )


def flexispot_cases() -> Iterator[Case]:
    """Flexispot: each model's motors, memories and light from its profile, as frozen literals.

    The controller reads the bed's settings report before each write, so the
    source-derived report the wire snapshot replays precedes every operation.
    """
    from custom_components.adjustable_bed.profiles.flexispot import PROFILES

    vectors = {
        row["id"]: bytes.fromhex(row["expected_bytes"])
        for row in json.loads((FIXTURES / "flexispot_vectors.json").read_text())
    }
    report = bytes.fromhex("9b002701651e02061eff01072d8002239500009d")
    for model, profile in PROFILES.items():
        ids = [f"motor-{key}-{action}" for _, key in profile.motors for action in ("up", "down", "stop")]
        ids += [f"{action}-{slot}" for _, slot in profile.memories for action in ("recall", "save")]
        ids += ["light-1", "light-2"] if profile.light else []
        yield Case(
            "flexispot",
            model,
            scenario(
                "flexispot", id=f"flexispot:{model}", entry_data={"product_type": model},
                layout_id="flexispot",
            ),
            {name: vectors[name] for name in ids},
            before=(report,),
        )


def bevmarks_cases() -> Iterator[Case]:
    """Bevmarks: every frozen frame of the layout, from its own buttons, covers and massage page."""
    rows = json.loads((FIXTURES / "bevmarks_vectors.json").read_text())
    for layout, sid in (("s5_v1", "bevmarks:s5_v1"), ("s5_v2", "bevmarks")):
        yield Case(
            "bevmarks", layout, scenario(sid),
            {
                row["id"]: bytes.fromhex(row["expected_bytes"])
                for row in rows if layout in row["layouts"]
            },
        )


def bedflex_cases() -> Iterator[Case]:
    from tests.bedflex_vectors import FRAMES

    yield Case("bedflex", "nine keys", scenario("bedflex"), FRAMES)


def diamond_mattress_cases() -> Iterator[Case]:
    from tests.diamond_mattress_vectors import FRAMES

    for layout, sid in (("af_dm05", "diamond_mattress"), ("af_dm06", "diamond_mattress:af_dm06")):
        yield Case("diamond_mattress", layout, scenario(sid), FRAMES[layout])


def gmmotors_302_cases() -> Iterator[Case]:
    """Check the frozen branches independently of the profile's command table."""
    vectors = json.loads((FIXTURES / "gmmotors_302.json").read_text())
    for route, column in (("p1", 0), ("p2", 1)):
        for model, keys in {**vectors, "TE00": []}.items():
            if not isinstance(keys, list):
                continue
            rows: dict[str, Frames] = {}
            for number, (mode, downs, _, up) in enumerate(keys, 1):
                for branch, down in enumerate(downs):
                    if down[column] is not None:  # Stale worker slots have no command.
                        rows[f"{number}.{branch}"] = bytes.fromhex(down[column])
                    if mode == 7 and route == "p1":
                        rows["prefix"] = b"m"
                rows[f"{number}.up"] = bytes.fromhex(up[column])
            if model == "TE00":
                rows.update({
                    name: bytes.fromhex(pair[column])
                    for name, pair in vectors["playback"].items()
                })
            alarms = vectors["alarms"].get(model, ())
            if alarms:
                rows["alarm:probe"] = bytes.fromhex("6e08010178")
                rows["alarm:clear:low"] = bytes.fromhex("6e05000073")
                rows["alarm:clear:high"] = bytes.fromhex("6e06000074")
                for _, _, wake, massage, _, low, high in alarms:
                    rows[f"alarm:{wake}:{massage}:low"] = bytes.fromhex(low)
                    rows[f"alarm:{wake}:{massage}:high"] = bytes.fromhex(high)
            yield Case(
                "gmmotors_302", f"{route}:{model}",
                scenario(
                    "gmmotors_302:p1:b8tt", layout_id=f"gmmotors_302:{route}", protocol_variant=model,
                    entry_data={"ble_device_name": model}, factory_kwargs={"device_name": model},
                    pulse=(1, 100),
                ),
                rows,
                family_actions=functools.partial(_gmmotors_302_actions, alarms=alarms),
            )


def _gmmotors_302_actions(controller: Any, *, alarms: Iterable[list[Any]]) -> Iterator[Operation]:
    """Numbered keys, the local selectors and the recording action."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.profiles.gmmotors_302 import PLAYBACK

    async def set_alarm(wake: str = "none", massage: bool = False, minutes: int = 0) -> None:
        now = dt_util.now()
        target = now + timedelta(minutes=minutes)
        await controller.configure_alarm(AlarmRequest(
            enabled=bool(minutes), hour=target.hour, minute=target.minute, reference_time=now,
            wake_action=wake, massage=massage, time_provided=bool(minutes),
        ))

    if controller.alarm_capability:
        for _, _, wake, massage, minutes, _, _ in alarms:
            yield f"set_alarm:{wake}:{massage}", functools.partial(set_alarm, wake, massage, minutes)
        yield "set_alarm:clear", set_alarm

    if controller.layout == "TE00":
        for step in ("record", *list(PLAYBACK)[1:], "finish", "play"):
            yield f"record:{step}", functools.partial(controller.recording, step, 28 if step == "play" else 0)
        return

    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    for i, key in controller.keys.items():
        if key.raw_only and not controller.raw:
            continue
        for branch in range(len(key.tokens)):
            if controller.layout == "GVRM":
                select = buttons[f"gm_select_{branch}"]
                yield f"select:{branch}", functools.partial(select.press_fn, controller)
            elif controller.layout == "U3RM" and i in (3, 6):
                yield f"select:{branch}", functools.partial(controller.preset_memory, (5, 3, 1)[branch])
            elif key.mode == "choice" and branch:
                yield "arm", functools.partial(buttons["gm_arm"].press_fn, controller)
            yield f"gmmotors_302_key:{i}.{branch}", functools.partial(controller.press, i)


def alya_cases() -> Iterator[Case]:
    """Alya: each layout's command table, which the reachability fixture checks against the report.

    Massage settings need a reported running massage; the layout's own frozen
    parser vector with a head or foot level reports it before each operation.
    """
    from custom_components.adjustable_bed.beds.alya.protocol import parse
    from custom_components.adjustable_bed.profiles.alya import PROFILES

    reports = [bytes(row["inputs"]["data"]) for row in json.loads((FIXTURES / "alya_parsers.json").read_text())]
    for key, profile in PROFILES.items():
        running = next(
            (data for data in reports if any(parse(profile, data).get(z, 0) > 0 for z in ("head", "foot"))),
            None,
        )
        yield Case(
            "alya",
            key,
            scenario(f"alya:{key}"),
            {name: command.encode(profile.protocol) for name, command in profile.commands.items()},
            before=() if running is None else (running,),
        )


def avanti_cases() -> Iterator[Case]:
    """Avanti Motion 1.2.9 controls by picker selection, including direct entry."""
    from tests.jiecang_vectors import AVANTI_VECTORS

    literals = {label: bytes.fromhex(value) for label, _, value in AVANTI_VECTORS}
    tokens = {
        "livposition": (1, 3),
        "livlt": (1, 3),
        "livwell": (7, 8, 9, 10),
        "livposition_head_split": (11, 12, 13, 14),
        "livlt_head_split": (11, 12, 13, 14),
        "livposition_split": (40, 41, 42, 43, 44, 45),
        "livlt_split": (40, 41, 42, 43, 45),
        "direct": (7, 8, 9, 10),
    }
    for model, selectors in tokens.items():
        sid = "avanti_motion" if model == "livwell" else f"avanti_motion:{model}"
        divided = 40 in selectors
        labels = [
            "release", "recallA", "recallB", "saveA", "saveB", "yoga",
            *(f"{preset}{5 if divided else 0}" for preset in ("zg", "flat", "snore")),
            *(f"move{token}{direction}" for token in selectors for direction in ("up", "down")),
        ]
        if not model.startswith("livposition"):
            pair = ("standardhead", "standardfoot")
            if model == "livlt_head_split":
                pair = ("topleft", "topright")
            elif divided:
                pair = ("splitleft", "splitright")
            labels += [
                "Stop6" if divided else "Stop1", "Chan6" if divided else "Chan1",
                *(zone + step for zone in pair for step in ("increase0", "increase2", "increase3", "decrease2", "decrease3", "decrease4")),
            ]
            if model != "direct":
                labels.append("toggle2")
            if model == "livwell":
                labels.append("human")
        yield Case("avanti_motion", model, scenario(sid), {key: literals[key] for key in labels})


def axisdrive_cases() -> Iterator[Case]:
    """AxisDrive: each remote layout's qualified catalog operands, raw or framed by route."""
    from tests.richmat_axisdrive_vectors import CATALOG

    for scenario_id in sorted(scenario_ids("richmat_classic_apps:axisdrive:")):
        _, _, layout, route = scenario_id.split(":")
        framed = not route.startswith("n")
        rows: dict[str, bytes] = {}
        for node, _status, raw_short, raw_long, framed_short, framed_long in CATALOG[layout]:
            short, long = (framed_short, framed_long) if framed else (raw_short, raw_long)
            if short is not None:
                rows[f"node{node}"] = bytes.fromhex(short)
            if long is not None:
                rows[f"node{node}:long"] = bytes.fromhex(long)
        yield Case("axisdrive", f"{layout}:{route}", scenario(scenario_id), rows)


def jerome_adjustable_cases() -> Iterator[Case]:
    """Every product's ordinary controls against the fixed Nordic and framed literals."""
    from tests.test_jerome_adjustable_base import UPDATE

    literals = [
        (action, inputs["form"], bytes.fromhex(frame))
        for _, action, inputs, frame in UPDATE["outbound"]
        if inputs["form"] in ("single", "side") and not inputs.get("side")
        and not action.startswith("Onboarding")
    ]
    restored = dict(zip(
        range(58, 62), ("restored_l300sh", "restored_s175", "restored_s175sh", "restored_s375"),
        strict=True,
    ))
    catalogs = {
        restored[row["stored_product"]]: set(row["commands"])
        for row in UPDATE["restored"]
        if row["stored_layout"] == 8
    }
    wave = {action for action, _, _ in literals if not action.startswith("Restored ")}
    elevate = {
        action for action in wave
        if "massage" not in action.lower() and not action.startswith(("Lounge", "Memory 2", "Under-bed"))
    }
    catalogs.update(HARN=elevate, HERN=elevate, HDRN=wave, JERN=wave)
    for product, actions in catalogs.items():
        for form, layout in (("single", "dorsal:n1"), ("side", "dorsal")):
            yield Case(
                "jerome_adjustable_base", f"{product}:{form}",
                scenario("jerome_adjustable_base", protocol_variant=product, layout_id=layout),
                {action: data for action, encoding, data in literals if action in actions and encoding == form},
                before=(bytes.fromhex("6e0e00037f"),),
            )


def _richmat_product_rows(
    actions: tuple[tuple[str, int, int | None], ...],
    indices: Iterable[int],
    raw: bool | None = None,
) -> dict[str, tuple[bytes, ...]]:
    """A Richmat app product's actions: each tap and long-press save.

    ``raw`` picks the route's encoding: the single-byte Nordic one or the framed
    one. ``None`` accepts either, for a product whose stored route is not named.
    """
    from custom_components.adjustable_bed.codec import richmat as codec

    encodings = (False, True) if raw is None else (raw,)
    rows: dict[str, tuple[bytes, ...]] = {}
    for index in indices:
        name, short, long = actions[index]
        action = f"deviceFunctionItem{name}"
        for label, code in ((name, short), (f"{name}:save", long)):
            if code is not None:
                rows[label] = tuple(
                    codec.function(code, action=action, single=single) for single in encodings
                )
    return rows


def rmcontrol_2141_cases() -> Iterator[Case]:
    """Every selectable layout's exact controls, on framed and Nordic links."""
    from custom_components.adjustable_bed.beds.rmcontrol import products_2141 as products
    from custom_components.adjustable_bed.beds.rmcontrol.protocol import build_light_timer

    def frame(code: int, nordic: bool) -> bytes:
        if nordic:
            return bytes((code,))
        return bytes((0x6E, 1, code, 0, (0x6F + code) & 255))

    before = (
        bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f"),
        bytes.fromhex("6e09200603020000a2"), bytes.fromhex("6e09200901020201a6"),
    )
    for model in products.product_choices():
        if model in products.DESKS:
            continue
        profile = products.product_profile(model)
        for nordic in (False, True):
            suffix = ":nordic" if nordic else ""
            name = model + suffix
            base = "rmcontrol:2141:T5RN:w1-n1" if nordic else "rmcontrol:2141:T5RN"
            setup = scenario(base, id="rmcontrol:2141:" + name,
                             entry_data={"rmcontrol_product": "21.4.1:" + model})
            rows = {}
            for item in profile.actions:
                if item.getter != products.DETAILS:
                    continue
                opcode = item.nordic_short_opcode if nordic else item.short_opcode
                key = f"{item.action}:{item.occurrence}"
                if item.operate != "longPress" and opcode not in (0, 0xD9):
                    rows[key] = frame(opcode, nordic)
                if item.operate in ("longPress", "shortAndLongPress") and item.long_opcode != 0:
                    rows[key + ":long"] = frame(item.long_opcode, nordic)
            if profile.settings.is_have_light_strip:
                timers = (0, 1800, 3600, 14400, 28800) if profile.code == "RNRN" else (0, 300, 600, 900)
                rows.update({f"timer:{time}": build_light_timer(time) for time in timers})
            yield Case("rmcontrol_2141", name, setup, rows, before=before)


def _rmcontrol_alarm_profiles() -> Iterator[tuple[str, tuple[int, ...], bool]]:
    from custom_components.adjustable_bed.beds.rmcontrol import products_2141 as products

    for model in products.product_choices():
        if model in products.DESKS:
            continue
        profile = products.product_profile(model)
        modes = tuple(row.short_opcode for row in profile.actions if row.getter == products.ALARMS)
        if modes:
            yield model, modes, profile.settings.is_support_repeat_alarm


@pytest.mark.parametrize(
    ("model", "modes", "repeat"),
    tuple(_rmcontrol_alarm_profiles()),
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_rmcontrol_2141_alarm_modes_reach_the_shared_action(
    model: str, modes: tuple[int, ...], repeat: bool,
) -> None:
    from custom_components.adjustable_bed.alarm import AlarmRequest

    def wake_actions(controller: Any) -> Iterator[Operation]:
        async def set_alarm(wake_action: str) -> None:
            request = AlarmRequest(
                enabled=True, hour=6, minute=30, slot=1, wake_action=wake_action,
                reference_time=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
            )
            controller.validate_alarm(request)
            await controller.configure_alarm(request)

        for name in controller.alarm_capability.wake_actions:
            yield f"action:set_alarm:{name}", functools.partial(set_alarm, name)

    setup = scenario(
        "rmcontrol:2141:T5RN",
        id=f"rmcontrol:2141:{model}:alarm-modes",
        entry_data={"rmcontrol_product": "21.4.1:" + model},
    )
    drive = asyncio.run(entity_sends(
        setup, before=(bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f")),
        family_actions=wake_actions, only=lambda _domain, _entity: False,
    ))
    assert not drive.failures
    frames = []
    for code in set(modes):
        body = (
            bytes.fromhex("6e0d200501010100061e") + bytes((code, 1))
            if repeat else bytes((0x6E, 6, 0, code))
        )
        frames.append(body + bytes((sum(body) & 255,)))
    assert not set(frames).difference(
        send.payload for send in drive.sends if "action:set_alarm:" in send.source
    )


def richmat_blbm_cases() -> Iterator[Case]:
    from scripts.wire_beds.richmat_blbm import LAYOUT_KEYS, MOVEMENT, PRESETS

    for layout, keys in LAYOUT_KEYS.items():
        yield Case(
            "richmat_blbm", layout, scenario(f"richmat_classic_apps:blbm:{layout}"),
            {name: bytes.fromhex(frame) for name, frame in (MOVEMENT | PRESETS | keys).items()},
        )


def richmat_early_cases() -> Iterator[Case]:
    """Every distinct key row of the five early Richmat apps, on each connection it works on."""
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.profiles import richmat_early as early
    from custom_components.adjustable_bed.profiles.richmat_early_data import ROWS

    apps = {app.letter: key for key, app in early.APPS.items()}
    for letters, codes, _keys in ROWS:
        app, layout = apps[letters[0]], codes.split()[0]
        for link in ("bare", "framed") if early.APPS[app].framed else ("bare",):
            keys = early.remote(app, layout, nordic=link == "bare")
            if not keys:
                continue
            commands = {
                **{f"{axis}:{way}": code for axis, pair in keys.axes.items()
                   for way, code in zip(("up", "down"), pair, strict=True)},
                **{f"{name}:recall": preset.recall.code for name, preset in keys.presets.items()},
                **{f"{name}:save": preset.save.code for name, preset in keys.presets.items() if preset.save},
                **{name: command.code for name, command in keys.buttons.items()},
                **{f"{minutes} minutes": code for minutes, code in keys.timers.items()},
            }
            yield Case(
                "richmat_early", f"{app}:{layout}:{link}",
                scenario(
                    "richmat_classic_apps:apprmcontrol:V4RM:" + link,
                    protocol_variant=app, entry_data={"product_type": layout},
                ),
                {
                    name: codec.encode("nordic", code) if link == "bare" else codec.frame(codec.BED, 1, 0, code)
                    for name, code in commands.items() if code is not None
                },
            )


def richmat_page_app_cases() -> Iterator[Case]:
    """Each different page of the download-page remotes, and its older codes alone.

    Genesis Control comes last: the other apps have most of its pages.
    """
    from custom_components.adjustable_bed.codec import richmat as codec
    from custom_components.adjustable_bed.profiles.richmat_page_apps import APPS

    frozen = json.loads(gzip.decompress((FIXTURES / "richmat_page_apps/keys.json.gz").read_bytes()))
    light = bytes.fromhex("6e0e00037f")
    seen = set()
    genesis = {
        raw: scenario(f"richmat_classic_apps:genesis:{'BERM:one_byte' if raw else 'AERM'}")
        for raw in (False, True)
    }
    for app in [*(a for a in reversed(list(APPS)) if a != "genesis"), "genesis"]:
        for layout in APPS[app].layouts:
            # GVRM's keys follow its Head and Foot choice, and three locks are hidden or need a
            # press the app never makes: test_richmat_page_apps presses those remotes.
            keys = [key for key in frozen[app][layout]["keys"] if key[1] not in ("84", "D9")]
            for sid, raw in (("", False), (":nordic", True)):
                bare = frozen[app][layout].get("old_long", {}) if raw else {}
                codes = {(key[2] or key[1]) if raw else key[1] for key in keys} | {
                    bare.get(key[3], key[3])
                    for key in keys
                    if key[0] == "long" and key[3] != "84"
                }
                blocked = APPS[app].framed_only(layout) if raw and app == "genesis" else ()
                rows = frozenset(code for code in codes if code and int(code, 16) not in blocked)
                if app == "genesis" and raw and (frozen[app][layout]["framed"]):
                    # Its keys are whole frames there too.
                    continue
                if layout in ("GVRM", "E3RM") or raw and not any(key[2] for key in keys) or (raw, rows) in seen:
                    continue
                seen.add((raw, rows))
                yield Case(
                    "richmat_page_apps", f"{app}:{layout}{sid}",
                    scenario(
                        genesis[raw].id
                        if app == "genesis"
                        else "richmat_classic_apps:" + ("ilift:A3RM:nordic" if raw else "ilift:W0RM"),
                        protocol_variant=app,
                        entry_data={"product_type": layout, "ble_device_name": layout + "0001"},
                    ),
                    {code: bytes.fromhex(code) if raw else codec.command(int(code, 16))
                     for code in rows},
                    before=(light,),
                )


def idealbed_1_cases() -> Iterator[Case]:
    """The five models RM Bed Control 1.0 offers, on the shipped Idealbed app's pages."""
    from custom_components.adjustable_bed.codec import richmat as codec

    motors, presets = "24 25 26 27", "2B 2C 2E 2F 31 45 66"
    more = "3C 46 48 4C 4E 58 5E 5F 61 63 64 69"
    for model, codes in {
        "3i": f"{motors} {presets}",
        "4i": f"{motors} {presets} {more} 29 2A 2D 30",
        "5i": f"{motors} {presets} {more} 29 2D 30",
        "6i": f"{motors} {presets} {more} 3F 40",
        "7i": f"{motors} {presets} {more} 3F 40 41 42",
    }.items():
        yield Case(
            "idealbed_1", model,
            scenario("richmat_idealbed:model_3i", protocol_variant=f"model_{model}", receiver_options={}),
            {
                **{code: codec.command(int(code, 16)) for code in (*codes.split(), "6E")},
                # What it asks once connected.
                **{x: bytes.fromhex(x) for x in (
                    "6e02010071", "6e08010178", "6e0a000179", "6e1a000088", "5e1a000179",
                    "6e2100008f", "6e22000090",
                )},
            },
        )


def richmat_remote_app_cases() -> Iterator[Case]:
    """Every different remote of SleepMor and 朗乐福, framed and with its own Nordic keys."""
    from custom_components.adjustable_bed.codec import richmat as codec
    from tests.richmat_remote_apps_vectors import FROZEN, frozen_keys

    light, clock = bytes.fromhex("6e0e00037f"), bytes.fromhex("6e09010078")
    seen = set()
    for app in ("longlife", "sleepmor"):
        for code, product in FROZEN["products"][app].items():
            keys = frozen_keys(code, product)
            for sid, single in ((app, False), ("sleepmor:MMRM:n1", True)):
                frames = frozenset(codec.function(key[1 + single], single=single) for key in keys)
                if single and all(key == nordic for _, key, nordic in keys) or (single, frames) in seen:
                    continue
                seen.add((single, frames))
                yield Case(
                    app, f"{code}:{'n1' if single else 'w1'}",
                    scenario(sid, bed_type=app, protocol_variant=code),
                    {frame.hex(): frame for frame in frames}, before=(clock, light),
                )


def richmat_brand_app_cases() -> Iterator[Case]:
    """Every different product of the four brand apps, and three on Nordic's bare keys."""
    from custom_components.adjustable_bed.codec import richmat as codec
    from tests.richmat_brand_apps_vectors import PRODUCTS, keys, page_frames, page_keys

    replies = tuple(bytes.fromhex(x) for x in ("6e09010078", "6e0e00037f", "6e16010186"))
    nordic = {"BASEPLUS": "nisco_base:BASEPLUS:n1", "NXCD450": "nisco_base:BASEPLUS:n1", "ICARE_MASSAGE": "perdormire:ICARE:n1"}
    seen = set()
    for app, products in PRODUCTS.items():
        for code in products:
            sent = {key for row in keys(app, code) for key in row[1:] if key} | page_keys(app, code)
            for sid, single in ((app, False), (nordic.get(code), True)):
                rows = {f"{key:02x}": codec.function(key, single=single) for key in sent}
                rows |= page_frames(app, code)
                if sid is None or (app, frozenset(rows.values())) in seen:
                    continue
                seen.add((app, frozenset(rows.values())))
                yield Case(
                    app, f"{code}:{'n1' if single else 'w1'}",
                    scenario(sid, bed_type=app, protocol_variant=code), rows, before=replies,
                )


def wsilver_cases() -> Iterator[Case]:
    """Each verified updated W.Silver widget reaches the selected model's GATT role."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from tests.wsilver_vectors import CONTROLS, SHORT_LAYOUTS

    for model, rows in (CONTROLS | SHORT_LAYOUTS).items():
        yield Case(
            "wsilver_products",
            model,
            scenario(
                "wsilver_products:auto_vhrn" if model == "vhrn" else f"wsilver_products:model_{model}"
            ),
            {label: bytes.fromhex(frame) for label, frame in rows.items()},
        )
    legacy = json.loads(gzip.decompress((FIXTURES / "wsilver_legacy_vectors.json.gz").read_bytes()))
    for model, frames in legacy.items():
        yield Case(
            "wsilver_products",
            f"{model}:legacy",
            scenario(
                "wsilver_products:model_6brm",
                id=f"wsilver_products:model_{model}:legacy",
                protocol_variant=f"model_{model}",
            ),
            {frame[6:8]: bytes.fromhex(frame) for frame in frames},
            before=(bytes.fromhex("6e90b0600e"),) if model in ("e2rn", "enrn") else (),
        )

    def esrn_alarms(controller: Any) -> Iterator[Operation]:
        async def alarm_mode() -> None:
            now = dt_util.now()
            at = now + timedelta(minutes=15)
            await controller.configure_alarm(AlarmRequest(
                enabled=True, hour=at.hour, minute=at.minute, wake_action="alarm_mode",
                confirm_custom_position=True, reference_time=now,
            ))

        yield "action:set_alarm:alarm_mode", alarm_mode

        async def cancel() -> None:
            await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=dt_util.now()))

        yield "action:set_alarm:cancel", cancel

    before = (bytes.fromhex("6e09010078"),)
    for route in ("", ":ver1"):
        reports = (bytes.fromhex("6e900001ff"), *before) if route else before
        yield Case(
            "wsilver_products", f"esrn:alarm{route}", scenario(f"wsilver_products:model_esrn{route}"),
            {
                "alarm mode low minutes": bytes.fromhex("6e050f0082"),
                "alarm mode high minutes and operand": bytes.fromhex("6e0600f569"),
                "cancel first": bytes.fromhex("6e05000073"),
                "cancel second": bytes.fromhex("6e06000074"),
            },
            before=reports, family_actions=esrn_alarms,
        )


def dock_86_cases() -> Iterator[Case]:
    """DOCK 86 on the Richmat app's controller: each product that adds a button."""
    from custom_components.adjustable_bed.codec import richmat as codec

    frozen = json.loads(gzip.decompress((FIXTURES / "richmat_app/dock86.json.gz").read_bytes()))
    support = (bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f"))
    for route, keys, lists, version in (
        ("other", "keys", ("motorList", "memoryList", "massageList"), ()),
        ("one", "v1Keys", ("versionOneMotorList", "versionOneMemoryList"), (bytes.fromhex("6e900001ff"),)),
    ):
        seen: set[int] = set()
        for code, product in frozen["products"].items():
            items = {item for name in lists for item in product.get(name, ())}
            if items <= seen:
                continue
            seen |= items
            yield Case(
                "dock_86", f"{code}:{route}", scenario("richmat_app", protocol_variant=code),
                # The music lock tap is refused for every Richmat speaker.
                {f"{key:02x}": codec.function(key) for key in product[keys] if key != 0xD9},
                before=(*version, *support),
            )


def avocado_2_cases() -> Iterator[Case]:
    """Every normal key and confirmed save for each picker on each encoding."""
    vectors = json.loads((FIXTURES / "avocado_2.json").read_text())
    for model in ("UTRM", "URRM", "P4RN"):
        for link, column in (("n1", 4), ("w1", 3)):
            sid = "avocado_2" if (model, link) == ("P4RN", "n1") else f"avocado_2:{model}:{link}"
            yield Case(
                "avocado_2", sid, scenario(sid),
                {row[0]: bytes.fromhex(row[column]) for row in vectors[17:55] if model in row[1]},
                before=(bytes.fromhex("6e90c101c0"),),
            )


def avocado_plus_cases() -> Iterator[Case]:
    """Every Plus function key, including the alternative long gestures."""
    frozen = json.loads((FIXTURES / "avocado_plus.json").read_text())
    for sid, column in (("avocado_plus", 2), ("avocado_plus:w1", 3)):
        yield Case(
            "avocado_plus", sid, scenario(sid),
            {row[0]: bytes.fromhex(row[column]) for row in frozen["commands"]
             if row[1]["kind"] == "function"},
            before=(bytes.fromhex("6e09010078"),),
        )


def casper_hush_cases() -> Iterator[Case]:
    """Casper Base and Hush Base: each product's motor, massage, preset and fan actions.

    Clock (alarm wake) actions are left out. The base scenario's reply to the
    framed light query is kept for every product.
    """
    from custom_components.adjustable_bed.beds.casper_base import catalog as casper
    from custom_components.adjustable_bed.beds.hush_base import catalog as hush

    for family, base, catalog in (
        ("casper_base", "casper_base:caspermax", casper),
        ("hush_base", "hush_base", hush),
    ):
        for product, row in catalog.PRODUCTS.items():
            groups = (row[1], row[2], row[3], row[5])
            yield Case(
                family,
                product,
                scenario(
                    base,
                    id=f"{family}:{product}",
                    protocol_variant=product,
                    layout_id=scenario(base).layout_id or base,
                    # Use the base transport without its product-specific fault injection.
                    receiver_options={},
                ),
                _richmat_product_rows(catalog.ACTIONS, (i for g in groups for i in g)),
            )


def serta_motion_signature_cases() -> Iterator[Case]:
    """The same commands reach each selected receiver in Normal and King mode."""
    vectors = json.loads((FIXTURES / "serta_motion_signature.json").read_text())["vectors"]
    rows = {
        f"{site}:{index}": bytes.fromhex(frame)
        for index, (site, _, frame) in enumerate(vectors, 1)
    }
    for sid in sorted(scenario_ids("serta_motion_signature")):
        yield Case("serta_motion_signature", sid, scenario(sid), rows)


def skye_cases() -> Iterator[Case]:
    """The three Skye receivers have no user memories, and only 110 has a third motor."""
    vectors = json.loads((FIXTURES / "skye_nightstand.json").read_text())
    for sid in sorted(scenario_ids("skye_nightstand")):
        if ":108" in sid:
            ids = [*range(1, 22, 2), 25, 40, 49, 60, 62, 80]
        else:
            ids = [*range(2, 23, 2), 26, 43, 52, 61, 70, 71, 72]
            if not sid.endswith(":two"):
                ids += [23, 24]
        rows = {str(n): bytes.fromhex(vectors[f"V{n:03}"]["frames"][0]) for n in ids}
        yield Case("skye_nightstand", sid, scenario(sid), rows)


def purple_powerbase_cases() -> Iterator[Case]:
    """Every base of Purple's app on both modules, with the frames its screens send."""
    from custom_components.adjustable_bed.profiles.purple_powerbase import BASES

    vectors = json.loads((FIXTURES / "purple_powerbase.json").read_text())
    plain = ("head-up", "head-down", "foot-up", "foot-down", "motor-stop")
    comfort = ("zero-g", "anti-snore", *(f"{a}-{n}" for a in ("memory", "save") for n in range(1, 5)))
    massage = ("full-body", "massage-stop", *(f"wave-{n}" for n in range(1, 5)))
    for sid, prefix in (("purple_powerbase:108", "P1"), ("purple_powerbase", "P2")):
        for name, base in BASES.items():
            keys = [*plain, "flat" if base.third_motor != "tilt" else None]
            if base.comfort:
                keys += comfort if base.third_motor != "tilt" else comfort[2:]
            if base.massage:
                keys += massage
            if prefix == "P1":
                keys += ["light", *(("head-massage-5", "foot-massage-5") if base.massage else ())]
            else:
                keys += ["light-off", "light-on-default"]
                keys += ["head-massage-5-cb"] if base.massage else []
                keys += ["third-up", "third-down"] if base.third_motor else []
                keys += ["tilt-flat", "tilt-anti-snore", "tilt-zero-g"] if base.third_motor == "tilt" else []
            rows = {
                f"{key}:{index}": bytes.fromhex(frame.split(": ")[-1])
                for key in keys if key
                for index, frame in enumerate(vectors[f"{prefix}-{key}"].split(" | "))
            }
            yield Case(
                "purple_powerbase", f"{prefix}:{name}",
                scenario(sid, id=f"{sid}:{name}", protocol_variant=name), rows,
                layout=layouts()[sid],
            )


def ergomotion_sync_cases() -> Iterator[Case]:
    vectors = json.loads((FIXTURES / "ergomotion_sync_vectors.json").read_text())
    snore_on = next(
        bytes.fromhex(row["input"]) for row in vectors["notifications"]
        if row["id"] == "snore-valid-after-invalid"
    )
    for remote, route in vectors["profiles"].items():
        suffix = ":cached_dock" if remote == "P2-A" else ""
        route_id = "ergomotion_sync" if remote == "P1-A" else f"ergomotion_sync:{route['variant']}{suffix}"
        dock = route["name"] == "Ergo_dock"
        drives = dict(vectors["frames"][remote])
        if remote == "P3-S2":
            drives.pop("dock_query")
        if dock:
            drives.update(vectors["frames"]["P2-settings"])
        yield Case(
            "ergomotion_sync",
            remote,
            scenario(
                route_id,
                startup=["async_discover_capabilities", "start_notify", "async_refresh_diagnostics"],
            ),
            {name: bytes.fromhex(value) for name, value in drives.items()},
            before=(snore_on,) if dock else (),
        )


def keeson_cases() -> Iterator[Case]:
    """Keeson receivers: each variant's preset, memory and held-control words.

    Presets the profile marks unlisted are left out, and so are JSON-carrier
    routes, whose frames embed the device's own identifier.
    """
    from custom_components.adjustable_bed.codec import keeson as codec
    from custom_components.adjustable_bed.profiles.keeson import PROFILES

    for scenario_id in sorted(scenario_ids("keeson:")):
        variant = scenario_id.removeprefix("keeson:")
        if ":" in variant or variant not in PROFILES:
            continue
        if PROFILES[variant].carrier == "json":
            continue
        yield Case("keeson", variant, scenario(scenario_id), _keeson_rows)
    # Purple's stored receiver resolves Premium Plus by its KSBT service; the
    # same receiver without that service is the Premium, with its own words.
    stored = layouts()["keeson:purple"]
    premium = {
        **stored,
        "services": {
            uuid: chars for uuid, chars in stored["services"].items()
            if uuid != codec.TRANSPORTS["ksbt"].service_uuid
        },
    }
    yield Case(
        "keeson",
        "purple_premium",
        scenario("keeson:purple", id="keeson:purple_premium"),
        functools.partial(_keeson_rows, expected="purple"),
        layout=premium,
    )


def _keeson_rows(controller: Any, expected: str | None = None) -> dict[str, bytes]:
    """The words of the profile the controller resolved from the receiver."""
    from custom_components.adjustable_bed.profiles.keeson import encode

    profile = controller.profile
    assert expected in (None, profile.key), f"resolved {profile.key}, not {expected}"
    saves = profile.memory_save.words if profile.memory_save is not None else {}
    words = {
        **{f"preset:{name}": word for name, word in profile.presets.items()
           if name not in profile.unlisted_presets},
        **{f"memory:{slot}": word for slot, word in profile.memory.items()
           if slot <= profile.memory_slots},
        **{f"save:{slot}": word for slot, word in saves.items() if slot <= profile.memory_slots},
        **{f"control:{name}": word for name, (word, _held) in profile.held_controls.items()},
    }
    return {label: encode(profile, word) for label, word in words.items()}


def sleeptone_cases() -> Iterator[Case]:
    """All held controls, alarm effects and refresh commands on both transports."""
    from datetime import UTC, datetime

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.profiles import sleeptone

    def alarms(controller: Any) -> Iterator[Operation]:
        for effect in ("memory_1", "memory_2", "massage", "none"):
            alarm = AlarmRequest(
                enabled=effect != "none", hour=6, minute=45,
                wake_action=effect, reference_time=datetime(2026, 1, 2, tzinfo=UTC),
                confirm_custom_position=effect in {"memory_1", "memory_2"},
            )
            yield f"action:set_alarm:{effect}", functools.partial(controller.configure_alarm, alarm)

    literals = json.loads((FIXTURES / "sleeptone.json").read_text())
    for sid in scenario_ids("sleeptone"):
        setup = scenario(sid)
        route = setup.protocol_variant
        frames = literals[route]["frames"]
        rows = {key: bytes.fromhex(frames[key]) for key in sleeptone.PROFILES[route].keys}
        rows.update({
            name: bytes.fromhex(frame) for name, frame in frames.items()
            if name.startswith(("query_", "alarm_")) and name != "alarm_enable-alternate-time"
        })
        yield Case("sleeptone", route, setup, rows, family_actions=alarms)


def mlily_remote_cases() -> Iterator[Case]:
    """MLILY Remote: each product's manual, massage and preset actions, on every transport.

    Alarm wake choices are left out.
    """
    from custom_components.adjustable_bed.profiles.mlily_remote import ACTIONS, PROFILES

    for scenario_id in sorted(scenario_ids("mlily_remote:")):
        setup = scenario(scenario_id)
        row = PROFILES[setup.protocol_variant].row
        raw = setup.layout_id == "mlily_remote:n1"
        yield Case(
            "mlily_remote",
            scenario_id.removeprefix("mlily_remote:"),
            setup,
            _richmat_product_rows(ACTIONS, (*row[1], *row[2], *row[3]), raw=raw),
        )


def stareep_s3_cases() -> Iterator[Case]:
    """Every S3 command of Stareep 1.0.2 on each model that offers it."""
    from tests.stareep_102_vectors import S3

    # The later builds recall the bed's own reading position instead, and 34 is
    # one random pair of positions (tests/test_stareep_s3.py).
    superseded = {14, 34}
    # Only firmware before 00.00.68 takes positions for the two comfort modes.
    old, new = {17, 28}, {35, 36}
    setups = {
        "mi01": "stareep:mi01", "mi10": "stareep:mi10", "mi20": "stareep", "mi30": "stareep:mi30",
    }
    for model, scenario_id in setups.items():
        for version, other in (("00.00.67", new), ("00.00.68", old)):
            setup = scenario(scenario_id)
            yield Case(
                "stareep_s3", f"{model}-{version}",
                replace(setup, receiver_options={**(setup.receiver_options or {}), "version": version}),
                {
                    f"P2-{row:03}": bytes.fromhex(frame)
                    for row, (models, _, frame) in S3.items()
                    if model in models.split() and row not in superseded | other
                },
                family_actions=_stareep_s3_actions,
            )


def _stareep_s3_actions(controller: Any) -> Iterator[Operation]:
    """The set_alarm and Stareep actions, and the report's examples with several fields."""
    from datetime import datetime, time

    from custom_components.adjustable_bed.alarm import AlarmRequest

    weekdays, weekend = (0, 1, 2, 3, 4), (5, 6)
    model = controller.model
    for side in ("left", "right"):
        def alarm(slot: int, enabled: bool, hour: int, minute: int, days: tuple[int, ...],
                  side: str = side) -> AlarmRequest:
            return AlarmRequest(
                enabled=enabled, slot=slot, hour=hour, minute=minute, weekdays=days,
                mattress_side=side, reference_time=datetime.now(),
            )

        async def unreported(alarm: Callable[..., AlarmRequest] = alarm) -> None:
            # A bed that does not answer the question leaves the other alarms alone.
            async def silent(*_: Any, **__: Any) -> bool:
                return False

            original, controller.await_report = controller.await_report, silent
            try:
                await controller.configure_alarm(alarm(1, True, 7, 30, weekdays))
            finally:
                controller.await_report = original

        async def reported(alarm: Callable[..., AlarmRequest] = alarm) -> None:
            for slot, (hour, minute, days) in enumerate(((7, 30, weekdays), (0, 0, ()), (0, 0, ())), 1):
                await controller.configure_alarm(alarm(slot, False, hour, minute, days))
            await controller.configure_alarm(alarm(2, False, 8, 0, weekend))

        yield f"alarm:{side}", unreported
        yield f"alarm_list:{side}", reported
        yield (
            f"bedtime:{side}",
            functools.partial(controller.set_sleep_schedule, side, time(22), time(7, 15)),
        )
        if model.heat:
            async def heat(side: str = side) -> None:
                await controller.set_heating_time(side, "30_minutes")
                await controller.set_heating(side, True, 35)
                await controller.set_heating(side, False, None)
                await controller.set_heating_timer(side, time(22), time(6, 30), 0x1F, 35)
                await controller.turn_off_heating_timer(side)

            yield f"heat:{side}", heat
    if model.ultra:
        yield "firmness", functools.partial(
            controller.set_firmness, ["left_left_shoulder", "left_waist"], 73
        )
        numbers = {spec.key: spec for spec in controller.controller_number_specs}
        selects = {spec.key: spec for spec in controller.controller_select_specs}
        switches = {spec.key: spec for spec in controller.controller_switch_specs}

        async def breathing() -> None:
            async def start(on: bool, interval: int) -> None:
                await switches["stareep_breathing_light"].set_fn(controller, on)
                await selects["stareep_breathing_time"].select_fn(controller, "8_hours")
                await numbers["stareep_breathing_interval"].set_fn(controller, interval)

            for on in (True, False):
                await start(on, 5)
                await start(on, 3)
                await selects["stareep_breathing_time"].select_fn(controller, "10_minutes")
            await start(True, 3)
            await selects["stareep_breathing_time"].select_fn(controller, "10_hours")
            for interval in range(1, 6):
                await start(True, interval)

        yield "breathing", breathing


def ai_mattress_cases() -> Iterator[Case]:
    """Every named screen selection, with both volume encodings on air models."""
    from scripts.wire_beds.ai_mattress import MODELS, names
    from scripts.wire_beds.stareep import _mi_report
    from tests.ai_mattress_vectors import VECTORS

    for model, flags in MODELS.items():
        name, ad = names(model)
        single = "c" in flags
        count = 2 if single else 4
        for volume in (98, 139) if "d" in flags else (98,):
            rows = [1, 2, 6 if model == "MM" else 5]
            if model != "MM":
                rows += [30, 31, 32, 33, 113, 114]
                rows += [n for n in range(101, 113) if not single or n % 2 == 0]
                if not single:
                    rows += [68, 69, 70, 71]
            if not set(flags).intersection("78ij"):
                rows += [34, 35] if single else [34, 35, 72, 73]
            if "e" in flags:
                rows += [*range(15, 30), 90, 91, 92]
                if not single:
                    rows += [*range(56, 68), 88, 89, 93]
            if "d" in flags:
                rows += list(range(7, 15))
                if not single:
                    rows += list(range(48, 56))
                six = single == ("h" in flags)
                rows.append((95 if six else 97) + (0 if volume == 98 else 3))
                rows.append(202 if volume == 98 else 203)
                if six and not single:
                    rows.append(96 if volume == 98 else 99)
            if "f" in flags:
                rows += [94, 115, 116, 117, 118, 123, 124, 125, 126, 131, 132]
                if not single:
                    rows += [119, 120, 121, 122, 127, 128, 129, 130]
            if "i" in flags or "j" in flags:
                rows += list(range(38, 48 if "i" in flags else 44))
                if not single:
                    rows += list(range(76, 86 if "i" in flags else 82))
            if model == "L22":
                rows += [36, 37, 74, 75]
            if model == "sofa":
                rows += [*range(133, 139), *range(141, 157), 211]
            if flags == "8":
                rows += [
                    157,
                    158,
                    163,
                    164,
                    167,
                    168,
                    171,
                    176,
                    177,
                    178,
                    179,
                    180,
                    181,
                    182,
                    183,
                    184,
                    185,
                    194,
                    201,
                    204,
                    205,
                ]
            before = (_mi_report(b"\x8d\x00"),)
            if "i" in flags:
                before += (_mi_report(b"\x7e" + bytes.fromhex("00000000000000000000050000") * 2),)
            yield Case(
                "ai_mattress",
                f"{model}-{volume:02x}",
                scenario(
                    "ai_mattress",
                    entry_data={"ble_device_name": name},
                    factory_kwargs={"device_name": name, "advertisement_local_name": ad},
                    receiver_options={"model": model, "motors": count, "volume": volume},
                    restored_state={"dual": True} if flags == "8" else None,
                    cache_feedback=True,
                ),
                {f"V{n:03}": bytes.fromhex(VECTORS[n][1]) for n in rows},
                before=before,
                family_actions=_ai_mattress_actions,
            )


def _ai_mattress_actions(controller: Any) -> Iterator[Operation]:
    from datetime import datetime, time

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.beds.ai_mattress.protocol import plan

    p = controller.route
    reported = controller._coordinator.controller_state
    for i, side in enumerate(p.sides):
        prefix = f"sensai_{side}_"
        if p.motors:
            assert reported[prefix + "head"] == 1 + i * 2
            assert reported[prefix + "foot"] == 2 + i * 2
            yield (
                "motor:" + side,
                functools.partial(controller.saved_motor, side, 10, 1 if i else 6),
            )
        if p.alarms:
            assert reported[prefix + "alarm_1"] == "07:30 Mon Tue Wed Thu Fri Sat Sun"
            alarm = AlarmRequest(
                enabled=True,
                slot=2,
                hour=8,
                minute=0,
                weekdays=(1, 2, 3, 4, 5),
                reference_time=datetime.now(),
                mattress_side=side,
            )
            for slot in (0, 2):
                yield (
                    f"disable:{side}:{slot}",
                    functools.partial(controller.set_alarm_slot, side, slot, False),
                )
            yield "alarm:" + side, functools.partial(controller.configure_alarm, alarm)
        if p.settings:
            assert reported[prefix + "sleep_window"] == ("22:30 – 07:00", "23:00 – 08:30")[i]
            yield (
                "sleep:" + side,
                functools.partial(controller.sleep_window, side, time(22, 30), time(7)),
            )
        if p.rates:
            assert reported[prefix + "heart_rate"] == (66, 65)[i]
        if p.heat:
            assert reported[prefix + "zone_1_timer"] == 1
        if p.knead:
            assert (prefix + "vibration_level" in reported) == p.vibration
        if p.zones:
            for j, zone in enumerate(p.zones):
                word = i * len(p.zones) + ((0, 1, 3, 4, 5, 2)[j] if len(p.zones) == 6 else j)
                assert reported[f"{prefix}{zone}_firmness"] == 15 + word * 5
                assert reported[f"{prefix}{zone}_pressure"] == 514 * word + 1
    if p.zones:
        zones = ["left_" + z for z in p.zones]
        selection, level = ([zones[0], zones[2]], 50) if len(zones) == 6 else (zones, 30)
        yield "adjust", functools.partial(controller.firmness, selection, level)
        if len(zones) == 6 and len(p.sides) == 2:
            yield (
                "both",
                functools.partial(controller.firmness, ["left_leg", "right_leg", "right_hip"], 70),
            )
        ordered = [zones[0], zones[1], zones[-1]] if len(zones) == 6 else zones
        yield (
            "saved",
            functools.partial(
                controller.set_pressure, dict(zip(ordered, (32, 33, 34), strict=True)), saved=True
            ),
        )
    if p.heat:
        yield "recall_heat", functools.partial(controller.saved_heat, {"left_1": 33, "left_2": 34})
        yield (
            "schedule",
            functools.partial(controller.schedule, 16, True, time(22), time(7), 62, 33, 32),
        )
    if p.pad:
        assert reported["sensai_left_pad_temperature"] == 25

        async def linked():
            await controller.anti_mite("off")
            await controller.anti_mite("two_hours")
            await controller.anti_mite("off")
            await controller.change_layout(False)
            await controller.change_unit("fahrenheit")
            await controller.pad_climate("left", False, None)
            await controller.pad_climate("left", True, None)
            for level in (60, 104):
                await controller.pad_target("left", level)
            await controller.timer("left", 2)
            await controller.edit_plan(
                "left",
                1,
                "edit",
                plan(time(22, 30), time(7), 127, True, False, [32, 31, 33], [30, 100, 60]),
            )
            await controller.upload_curve("left", 2, [20] * 36)
            await controller.edit_plan("left", 1, "delete")

        yield "linked pad", linked


def sensai_cases() -> Iterator[Case]:
    """Exercise each catalog row, including both pressure formats and all visible sides."""
    from scripts.wire_beds.sensai import MODELS, SLOTS, _mi_report
    from tests.sensai_vectors import VECTORS, WHOLE

    literals: dict[int, list[bytes]] = {}
    for command, _, wire in VECTORS:
        literals.setdefault(command, []).append(bytes.fromhex(WHOLE.get(wire, wire)))
    for model, flags in MODELS.items():
        name = {"other": "H-other", "MM": "MM_012"}.get(model, model + "-123")
        single = "a" in flags
        air = "b" in flags or model == "other"
        kneading = "g" in flags or "h" in flags
        alarms = not kneading and model != "MM"
        # Restore all three slots before each independent edit or enable/disable.
        alarm_state = _mi_report(b"\x6a" + SLOTS, b"\x6b" + SLOTS)
        before = (
            tuple(alarm_state[i : i + 20] for i in range(0, len(alarm_state), 20)) if alarms else ()
        )
        for volume in (98, 139) if air else (98,):
            expected = [1, 2, *range(108, 121)]
            if "c" in flags:
                expected += [106, 107]
            for offset in (0,) if single else (0, 51):
                rows = [21, 22, 23, 35]
                if "c" in flags:
                    rows.extend(range(4, 13))
                if air:
                    rows.extend(range(13, 21))
                if "d" in flags:
                    rows.extend((24, 25))
                if kneading:
                    rows.extend(range(26, 35 if "g" in flags else 32))
                if alarms:
                    rows.extend(range(36, 45))
                if model == "MM":
                    rows.extend(range(45, 55))
                expected.extend(offset + n for n in rows)
            commands = {f"C{n:03}": tuple(literals[n]) for n in expected}
            if air:
                six = single == ("f" in flags)
                pressure = 122 + int(not single) + 2 * six + 4 * (volume == 139)
                # Every individual slider and one combined action. The empty edit changes no zone.
                commands.update(
                    {f"zone {i}": (frame,) for i, frame in enumerate(literals[pressure][1:])}
                )
            yield Case(
                "sensai",
                f"{model}-{volume:02x}",
                scenario(
                    "sensai",
                    entry_data={"ble_device_name": name},
                    factory_kwargs={"device_name": name},
                    receiver_options={"motors": 4, "volume": volume},
                    cache_feedback=True,
                ),
                commands,
                before=before,
                family_actions=_sensai_actions,
            )


def _sensai_actions(controller: Any) -> Iterator[Operation]:
    from datetime import datetime, time

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from scripts.wire_beds.sensai import SLOTS

    # The receiver's initial reports must reach the states used by each model's controls.
    profile = controller.profile
    reported = controller._coordinator.controller_state
    for i, side in enumerate(profile.sides):
        prefix = f"sensai_{side}_"
        assert reported[prefix + "intensity"] == ("standard", "soft")[i]
        assert reported[prefix + "sleep_window"] == ("22:15 – 07:30", "22:00 – 08:00")[i]
        if profile.motors:
            assert reported[prefix + "head"] == 8 + i * 2
            assert reported[prefix + "foot"] == 9 + i * 2
            assert reported[prefix + "preset"] == ("Zero gravity", "Cradle")[i]
        if profile.zones:
            for j, zone in enumerate(profile.zones):
                word = i * len(profile.zones) + (
                    (0, 1, 3, 4, 5, 2)[j] if len(profile.zones) == 6 else j
                )
                assert reported[f"{prefix}{zone}_firmness"] == 25 + 5 * word
                assert reported[f"{prefix}{zone}_pressure"] == 514 * word + 1
            assert reported[prefix + "air_mode"] == "off"
        if profile.rates:
            assert reported[prefix + "heart_rate"] == (66, 65)[i]
            assert reported[prefix + "breathing_rate"] == (18, 14)[i]
        if profile.heat:
            assert reported[prefix + "zone_1_temperature"] == 30
            assert reported[prefix + "zone_2_heating"] == bool(i)
        if profile.knead:
            assert reported[prefix + "knead"] == "off"
            assert (prefix + "vibration_level" in reported) == profile.vibration
        if profile.pad:
            assert reported[prefix + "pad_temperature"] == 25 + 2 * i
            assert reported[prefix + "water_alert"] == (i == 0)
            assert reported[prefix + "pad_mode"] == ("sleep", "pre_warming")[i]
        if profile.alarms:
            assert reported[prefix + "alarm_2"] == "08:00 Sat Sun"
            assert reported[prefix + "alarm_2_enabled"] is True
            for i in range(3):
                alarm = AlarmRequest(
                    enabled=bool(SLOTS[4 * i]),
                    slot=i + 1,
                    hour=21,
                    minute=45,
                    weekdays=(0, 6),
                    reference_time=datetime.now(),
                    mattress_side=side,
                )
                yield f"alarm:{side}:{i}", functools.partial(controller.configure_alarm, alarm)
    # The window echo requests live settings, which would replace the independent slot fixtures.
    for side in profile.sides:
        yield (
            f"window:{side}",
            functools.partial(controller.sleep_window, side, time(22, 15), time(7, 30)),
        )
    zones = [f"{side}_{z}" for side in profile.sides for z in profile.zones]
    if zones:
        yield "combined firmness", functools.partial(controller.firmness, zones, 15)


def innova_sleep_cases() -> Iterator[Case]:
    """Each bed type's keys. The counter is left out: it runs through every frame sent."""
    from custom_components.adjustable_bed.codec import innova_sleep as codec
    from custom_components.adjustable_bed.profiles import innova_sleep as app
    from custom_components.adjustable_bed.profiles import m_motion

    beds = [("innova_sleep", "M5W", name, bed) for name, bed in app.BED_TYPES.items()]
    beds += [("m_motion", "4", name, bed) for name, bed in m_motion.LAYOUTS.items()]
    for family, first, name, bed in beds:
        codes = {key: control.opcode for key, control in bed.controls().items()}
        codes.update({f"save_{key}": memory.save for key, memory in bed.positions().items()})
        codes.update(settings=app.SETTINGS, stop=codec.STOP)
        yield Case(
            family, name,
            scenario(family if name == first else f"{family}:{name.lower()}"),
            # Whichever counter value a press happened to use reaches the row.
            {
                key: tuple(codec.key(opcode, counter) for counter in range(256))
                for key, opcode in codes.items()
            },
        )


def cheerssleep_cases() -> Iterator[Case]:
    from tests.cheerssleep_vectors import VECTORS_290

    for key in range(288, 298):
        rows = {
            v["id"]: bytes.fromhex(v["expected_bytes"])
            for v in VECTORS_290
            if v["id"].startswith("N") and key in v["models"] and int(v["id"][1:4]) <= 67
        }
        yield Case(
            "cheerssleep", str(key), scenario(f"cheerssleep:{key}"), rows,
            before=(bytes.fromhex("eed00000112233640132463c0032000001"),),
        )


def easyctrl_cases() -> Iterator[Case]:
    vectors = json.loads((FIXTURES / "easyctrl" / "v1_4_vectors.json").read_text())
    rows = {
        row["action"]: bytes.fromhex(row["expected_bytes"])[1:]
        for row in vectors["transmit"]
        if row["inputs"]["kind"] in {"control", "query"}
    }
    rows.update({
        "all up": bytes.fromhex("01100100000000"),
        "all down": bytes.fromhex("01110100000000"),
        "global STOP": bytes.fromhex("01010000000000"),
        "KEEP": bytes.fromhex("01030000000000"),
        "back up": bytes.fromhex("01010100000000"),
        "back down": bytes.fromhex("01020100000000"),
        "back STOP": bytes.fromhex("01000100000000"),
        "legs up": bytes.fromhex("01050100000000"),
        "legs down": bytes.fromhex("01060100000000"),
        "legs STOP": bytes.fromhex("01040100000000"),
    })
    yield Case("easyctrl", "325", scenario("easyctrl:325"), rows, family_actions=_easyctrl_alarms)


def _easyctrl_alarms(controller: Any) -> Iterator[Operation]:
    from custom_components.adjustable_bed.alarm import AlarmRequest

    # Monday, Saturday and Sunday yield the frozen action mask 0x61.
    alarm = AlarmRequest(
        enabled=True, hour=7, minute=30, weekdays=(0, 5, 6),
        wake_action="backrest", massage=True,
        reference_time=datetime(2026, 12, 28, 7, 29, tzinfo=UTC),
    )
    yield "action:set_alarm", lambda: controller.configure_alarm(alarm)
    yield "action:delete_alarm", lambda: controller.configure_alarm(replace(alarm, enabled=False))
    yield "number:sleep_countdown=120", lambda: controller.set_sleep_minutes(120.0)
    yield "switch:sleep_countdown=on", lambda: controller.sleep_timer(True)


def cheers_z_series_cases() -> Iterator[Case]:
    """Each model's remote, with its own motors and either presets or massage."""
    from custom_components.adjustable_bed.codec.motomotion import binary_command
    from custom_components.adjustable_bed.profiles import cheers_z_series as app

    for model, remote in app.REMOTES.items():
        codes = {"flat": app.FLAT, "stop": app.STOP}
        for axis, (up, down) in remote.motors.items():
            codes.update({f"{axis}_up": up, f"{axis}_down": down})
        if remote.presets:
            codes.update(app.PRESETS)
        if remote.massage:
            codes.update(head=app.MASSAGE_HEAD, foot=app.MASSAGE_FOOT, off=app.MASSAGE_OFF)
        if remote.memory:
            codes.update({f"recall_{n}": code for n, code in enumerate(app.MEMORY_RECALL)})
            codes.update({f"save_{n}": code for n, code in enumerate(app.MEMORY_SAVE)})
        if remote.light:
            codes.update(light=app.LIGHT, prelude=app.PRELUDE)
        sid = "cheers_z_series" if model == "Z009-A" else f"cheers_z_series:{model.lower()}"
        yield Case(
            "cheers_z_series", model, scenario(sid),
            {name: binary_command(code) for name, code in codes.items()},
        )


def nowsleep_cases() -> Iterator[Case]:
    """Each control box, in every frame format its app picks from the bed's services."""
    from custom_components.adjustable_bed.profiles.nowsleep import APPS
    from scripts import wire_inputs

    for sid in wire_inputs.load_inputs("nowsleep").families["nowsleep"]:
        case = scenario(sid)
        bed_type, choice = case.bed_type, case.entry_data["product_type"]
        services = wire_inputs.layouts()[case.layout_id]["services"]
        route = next(r for r in APPS[bed_type][choice].routes if r.service in services)
        yield Case(bed_type, f"{choice} on {route.key}", case, dict(route.frames))


def flexsteel_pulse_cases() -> Iterator[Case]:
    """Drive the legacy keys, seating air patterns, and proven receiver startup."""
    from custom_components.adjustable_bed.codec import okin_seating
    from custom_components.adjustable_bed.profiles import flexsteel_pulse as app

    for model in app.MODELS.values():
        setup = scenario(f"flexsteel_pulse:{model.key}")
        if model.wire == app.Wire.SEATING and okin_seating.Group.AIR in model.accessories:
            rows = {
                "climb": (bytes.fromhex("a55aef01010b070301"), bytes.fromhex("a55a9402010b070301")),
                "pulse": (bytes.fromhex("a55ae601010b070302"), bytes.fromhex("a55a9d02010b070302")),
                "wave": (bytes.fromhex("a55ae101010b070303"), bytes.fromhex("a55a9a02010b070303")),
                "read_air": (bytes.fromhex("a55a9201000b0103"), bytes.fromhex("a55a3402000b0103")),
            }
            yield Case("flexsteel_pulse", model.key, setup, rows)
            continue
        if model.wire == app.Wire.DESK:
            yield Case("flexsteel_pulse", model.key, setup, {"startup": bytes.fromhex("0000aa1000000055")})
            continue
        if model.wire == app.Wire.F23:
            yield Case("flexsteel_pulse", model.key, setup, {"clock": bytes.fromhex("5a14074a010205030405a5")})
            continue
        if model.wire != app.Wire.LEGACY:
            continue
        palliser = model.key == "palliser"
        keys = app.PALLISER_KEYS if palliser else app.DOT_KEYS
        rows = {
            f"direction_{index}": okin_seating.legacy(key)
            for index, key in enumerate(keys)
        }
        rows["stop"] = okin_seating.legacy(0)
        if model.home:
            rows["home"] = okin_seating.legacy(0x08000000)
        if model.lock:
            rows["query"] = okin_seating.LEGACY_QUERY
            for index, key in enumerate(app.LEGACY_MEMORY):
                rows[f"recall_{index}"] = okin_seating.legacy(key)
                rows[f"save_{index}"] = okin_seating.legacy(key, int(not palliser))
        if palliser:
            rows["program"] = okin_seating.legacy(app.PALLISER_SAVE)
            rows["lock"] = okin_seating.legacy(0x20000002)
            rows.update({
                f"air_{index}": okin_seating.legacy(key)
                for index, key in enumerate(app.PALLISER_AIR)
            })
        elif model.lock:
            rows["lock"] = okin_seating.legacy(0x20000000, 1)
            rows["unlock"] = okin_seating.legacy(0x20000000)
        yield Case("flexsteel_pulse", model.key, setup, rows)


def ss_sleep_cases() -> Iterator[Case]:
    """Each SS-Sleep model, with its own motors, positions, presets, massage and light."""
    from custom_components.adjustable_bed.codec.motomotion import binary_command
    from custom_components.adjustable_bed.profiles import ss_sleep as app
    from custom_components.adjustable_bed.profiles.hhc_binary import STOP

    for key, model in app.MODELS.items():
        codes = {"flat": app.FLAT, "stop": STOP}
        for axis, (up, down) in model.motors.items():
            codes.update({f"{axis}_up": up, f"{axis}_down": down})
        if model.positions:
            codes.update(app.POSITIONS)
        if model.massage:
            codes.update(
                back=app.MASSAGE_BACK, legs=app.MASSAGE_LEGS, off=app.MASSAGE_OFF,
                prelude=app.MASSAGE_PRELUDE,
            )
        if model.light:
            codes.update(light_on=app.LIGHT_ON, light_off=app.LIGHT_OFF)
        codes.update({f"preset_{slot}": code for slot, code in enumerate(model.presets, 1)})
        sid = "ss_sleep" if key == "SS200-202" else f"ss_sleep:{key.lower()}"
        yield Case(
            "ss_sleep", key, scenario(sid),
            {name: binary_command(code) for name, code in codes.items()},
        )


def _hollywood_dreams_alarms(controller: Any) -> Iterator[Operation]:
    from datetime import UTC, datetime

    from custom_components.adjustable_bed.alarm import AlarmRequest

    for hour, minute, strength in ((7, 30, 0), (7, 30, 1), (22, 5, 2)):
        alarm = AlarmRequest(
            enabled=strength > 0, hour=hour, minute=minute, massage_intensity=strength or 1,
            time_provided=True, reference_time=datetime(2026, 1, 1, tzinfo=UTC),
        )
        yield f"action:set_alarm={strength}", lambda a=alarm: controller.configure_alarm(a)


def hollywood_dreams_cases() -> Iterator[Case]:
    """Every button of the app's 44 names, and every setting of its three extra pages."""
    from tests import hollywood_dreams_vectors as v

    def case(model: str, name: str, rows: dict[str, bytes], **kwargs: Any) -> Case:
        return Case(
            "hollywood_dreams", model,
            scenario("hollywood_dreams", entry_data={"ble_device_name": name}), rows, **kwargs,
        )

    def buttons(panel: v.Panel, *, wrapped: bool = False) -> dict[str, bytes]:
        axes = "".join(axis.split("=")[1] for axis in panel.axes.split())
        return {
            f"${key}": v.letter(key, wrapped=wrapped)
            for key in "b" + axes + panel.fallback + panel.held + panel.tap
        }

    for panel in v.PANELS:
        yield case(
            panel.selector + panel.flag, v.name(panel.selector, light="B", flag=panel.flag),
            buttons(panel),
        )
    colors = {f"color {i}": frame for i, frame in enumerate((*v.RED, *v.WHITE))}
    yield case(
        "settings", v.name(page="E", flag="X"),
        {
            **colors,
            "wake": b"$z",
            "timer 10": v.LIGHT_10_MINUTES, "timer 90": v.LIGHT_90_MINUTES, "timer off": v.LIGHT_OFF,
            "sync on": v.SYNC_ON, "sync off": v.SYNC_OFF,
            "wireless": v.SYNC_WIRELESS, "wired": v.SYNC_WIRED,
            "alarm off": v.ALARM_OFF_0730, "alarm 1": v.ALARM_1_0730, "alarm 2": v.ALARM_2_2205,
        },
        family_actions=_hollywood_dreams_alarms,
    )
    yield case(
        "music", v.name(page="M"),
        {
            **buttons(v.PANELS[0], wrapped=True), **colors,
            **{f"{c} {n}": f"$#{c}{n:02d}\rR\r".encode() for c in "MTBV" for n in (0, 11, 22)},
        },
    )


def pmt_cases() -> Iterator[Case]:
    """Each PMT button-count layout sends only its own motors plus light."""
    from custom_components.adjustable_bed.codec.octo_star2 import Key, key_frame
    from custom_components.adjustable_bed.profiles import pmt as app

    for key, layout in app.LAYOUTS.items():
        codes = {"light": Key.LIGHT}
        for axis, (up, down) in layout.motors.items():
            codes[f"{axis}_open"] = up
            codes[f"{axis}_close"] = down
        sid = "pmt" if key == app.DEFAULT_LAYOUT else f"pmt:{key}"
        yield Case(
            "pmt", key, scenario(sid),
            {name: key_frame(code) for name, code in codes.items()},
        )


def lacloud_pharaoh_cases() -> Iterator[Case]:
    """The alarm itself is covered through ``set_alarm`` in tests/test_lacloud_pharaoh.py."""
    from tests.lacloud_pharaoh_vectors import ALARM_READ, KEYS, STOP

    frames = {**KEYS, "stop": STOP, "alarm_read": ALARM_READ}
    yield Case(
        "lacloud_pharaoh", "one_remote", scenario("lacloud_pharaoh"),
        {key: bytes.fromhex(frame) for key, frame in frames.items()},
    )


def simmons_plus_cases() -> Iterator[Case]:
    """Each SIMMONS+ remote and SIMMONS HK send their own keys; KSBT05C also reports status."""
    from tests import simmons_hk_vectors as hk
    from tests.simmons_plus_vectors import KEYS, POLL, SNORE_RESPONSE

    basic = {"head_up", "head_down", "foot_up", "foot_down", "flat", "zero_g", "release"}
    frames = {key: bytes.fromhex(frame) for key, frame in KEYS.items()}
    yield Case(
        "simmons_plus", "basic", scenario("simmons_plus"),
        {**{key: frames[key] for key in basic}, "anti_snore": bytes.fromhex(SNORE_RESPONSE)},
    )
    yield Case(
        "simmons_plus", "full", scenario("simmons_plus:full"),
        {**frames, "status": bytes.fromhex(POLL)},
    )
    yield Case("simmons_plus", "full-ksbt01c", scenario("simmons_plus:full:ksbt01c"), frames)
    frames = {key: bytes.fromhex(frame) for key, frame in hk.KEYS.items()}
    yield Case(
        "simmons_plus", "simmons-hk", scenario("simmons_plus:simmons_hk"),
        {**frames, "status": bytes.fromhex(hk.POLL)},
    )
    yield Case("simmons_plus", "simmons-hk-ksbt01c", scenario("simmons_plus:simmons_hk:ksbt01c"), frames)


def cnzxa_cases() -> Iterator[Case]:
    """Check real entities against the side, scene and timer tables on every layout."""
    from custom_components.adjustable_bed.profiles.cnzxa import PROFILES, SCENES

    for sid in scenario_ids("cnzxa"):
        setup = scenario(sid)
        profile = PROFILES[setup.entry_data["product_type"]]
        rows: dict[str, Frames] = {}
        if profile.frame:
            rows.update({k: bytes((2, 129, 0, code)) for k, (code, *_) in SCENES.items()})
            rows["snore"] = bytes.fromhex("08810001")
            rows["light"] = bytes.fromhex("0681000001")
            if profile.mattress:
                for side in (1, 2):
                    for index, label in enumerate(profile.choices["left_timer"]):
                        rows[f"timer:{side}:{label}"] = bytes((6, 130, 0, side, index, 0))
                    rows[f"fit:{side}"] = bytes((2, 130, 0, side))
        elif profile.side:
            rows["fit"] = bytes((2, 162, 0, profile.side, 1))
            rows["strength"] = bytes((2, 162, 0, profile.side, 0, 2, 1))
        elif profile.key == "zxai":
            rows["reset"] = bytes.fromhex("05a40003")
        elif profile.key not in ("zxao", "zxam"):
            rows["flat"] = bytes.fromhex("01a200")
            rows["fit"] = bytes.fromhex("02a200")
            if "heat" in profile.choices:
                rows["smart heating"] = bytes.fromhex("19a300ff281e00010f")
        if profile.reports:
            rows.update(single=bytes.fromhex("02830001"), double=bytes.fromhex("02830002"))
        yield Case("cnzxa", sid, setup, rows)


def relax_remote_cases() -> Iterator[Case]:
    """Each distinct motor and page layout of the four reports' model tables."""

    def frame(code: int, value: int = 0, kind: int = 1) -> bytes:
        return bytes((kind,)) + code.to_bytes(2, "little") + value.to_bytes(4, "little")

    for bed_type, report in json.loads((FIXTURES / "relax_remote.json").read_text()).items():
        seen: set[str] = set()
        for number, row in report["models"].items():
            layout = json.dumps({key: value for key, value in row.items() if key != "name"})
            # The app sends a color with Light off, whichever was shown last.
            colored_off = [0x500, 0xFFFFFF80] in row["codes"]
            if layout in seen:
                continue
            seen.add(layout)
            rows: dict[str, Frames] = {"stop": frame(1)} if row["axes"] else {}
            for up, down, stop in row["axes"]:
                rows |= {f"{code:04x}": frame(code) for code in (up, down)}
                if bed_type != "cheers_relax" or row["screen"] == "Four":
                    rows[f"{stop:04x}"] = frame(stop)
            for code in row["codes"]:
                command, value = code if isinstance(code, list) else (code, 0)
                rows[f"{command:04x}:{value}"] = frame(command, value)
            if colored_off:
                # Every other light control may run first, so accept its color too.
                rows["0500:4294967168"] = tuple(
                    frame(0x500, color) for color in (0xFFFFFF80, 0xFFFFFF7F, 0xFFFFFFFF)
                )
            if row.get("led"):
                rows |= {"level": frame(0x501, 0xFFFFFF7F), "save": frame(0x50F, 0xFFFFFFFF)}
            if row.get("led") or [0x501, 0xFFFFFF80] in row["codes"]:
                rows |= {"light time": frame(0x1101, 10, 3)}
            if row.get("clocks"):
                rows |= {"wake clock": frame(0x411, 0x0104), "wake clock off": frame(0x412)}
                if bed_type == "enwo":
                    rows |= {
                        "sleep countdown": tuple(frame(0x441, 60 * m) for m in range(1, 121)),
                        "sleep countdown function": frame(0x442, 3),
                        "sleep countdown off": frame(0x443),
                    }
                else:
                    rows |= {
                        "sleep clock": frame(0x414, 0x0103),
                        "sleep clock off": frame(0x415),
                    }
            if bed_type == "enwo" and not row["axes"]:
                rows |= {f"read {code:04x}": frame(code, kind=4) for code in (0x301, 0x321)}
            if row.get("password"):
                rows |= {
                    "enter password": frame(0xF000, 123456, 3),
                    "change password": frame(0xF002, 123456, 3),
                }
            yield Case(
                "relax_remote",
                f"{bed_type}:{number}",
                scenario(bed_type, protocol_variant=number, receiver_options={}),
                rows,
                family_actions=_relax_remote_actions,
            )


def _relax_remote_actions(controller: Any) -> Iterator[Operation]:
    """Massage settings together, ``set_alarm``'s clocks and the password action."""
    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest

    if controller.supports_massage_timer:
        # The mode, timer and strength entities, in every combination.
        for zone, modes in controller.profile.page.massage.items():
            for mode in range(1, len(modes) + 1):
                yield f"{zone} mode {mode}", functools.partial(controller.massage_mode, zone, mode)
                for minutes in controller.massage_timer_options:
                    yield f"{minutes} min", functools.partial(controller.set_massage_timer, minutes)
            for force in (1, 2, 3):
                yield f"{zone} {force}", functools.partial(controller.massage_force, zone, force)
    if controller.profile.clocks:
        now = dt_util.now()
        ring = now + timedelta(hours=1)
        for slot in range(1, controller.alarm_capability.slots + 1):
            for enabled in (True, False):
                request = AlarmRequest(
                    enabled=enabled, hour=ring.hour, minute=ring.minute,
                    weekdays=(ring.weekday(),), slot=slot, reference_time=now,
                    wake_action="backrest" if slot == 1 else "none", massage=slot == 1,
                )
                yield (
                    f"clock {slot} {enabled}",
                    functools.partial(controller.configure_alarm, request),
                )
    if controller.profile.password:
        for change in (False, True):
            yield (
                f"password change={change}",
                functools.partial(controller.send_password, "123456", change=change),
            )


def smart_air_bed_cases() -> Iterator[Case]:
    """Every distinct pressure layout exercises the selected side and chamber."""
    from custom_components.adjustable_bed.codec import smart_air_bed as codec
    from custom_components.adjustable_bed.profiles.smart_air_bed import MODELS

    for sid in scenario_ids("smart_air_bed"):
        setup = scenario(sid)
        prefix = setup.entry_data["product_type"]
        layout = MODELS[prefix]
        yield Case(
            "smart_air_bed", prefix, setup,
            {
                "firm": codec.pump(0), "deflate": codec.pump(0, deflate=True),
                "automatic": codec.pump(0, fast=True), "stop": codec.STOP,
                "recall": codec.recall(0, whole=layout.zones > 1),
                "target": codec.pressure(0, 0),
                **{f"save:{ch}": codec.save(ch) for ch in layout.channels[0]},
            },
        )


def smart_mattress_pro_cases() -> Iterator[Case]:
    """One selection and every setting on all three MED hardware branches."""
    from custom_components.adjustable_bed.codec.smart_mattress_pro import adjust
    from custom_components.adjustable_bed.profiles.smart_mattress_pro import (
        PRESETS,
        SETTINGS,
        STRENGTHS,
        TURN,
    )

    def cells(controller: Any) -> Iterator[Operation]:
        for direction in ("raise", "lower"):
            for strength in STRENGTHS:
                yield f"{direction}:{strength}", functools.partial(
                    controller.adjust_cells, [1, 33], direction, strength
                )

    rows = {
        **{preset.key: preset.frame() for preset in PRESETS},
        **{f"{s.key}:{v}": s.frame(v) for s in (*SETTINGS, TURN) for v in s.options},
        **{
            f"{d}:{strength}": adjust([1, 33], d, level)
            for d in ("raise", "lower") for level, strength in enumerate(STRENGTHS)
        },
    }
    for sid in scenario_ids("smart_mattress_pro"):
        yield Case("smart_mattress_pro", sid, scenario(sid), rows, family_actions=cells)


def intex_cases() -> Iterator[Case]:
    """Run every key pair for each screen, including the shared Stop route."""
    from custom_components.adjustable_bed.profiles.intex import PROFILES

    for sid in scenario_ids("intex"):
        setup = scenario(sid)
        profile = PROFILES[setup.entry_data["product_type"]]
        yield Case(
            "intex", profile.screen.name, setup,
            {
                f"{control}:{'hold' if held else 'tap'}": profile.frame(control, held=held)
                for control in profile.keys for held in (False, True)
            },
        )


def smartlife_cases() -> Iterator[Case]:
    """The registration chooses the settings. The receiver chooses the firmness sides."""
    for variant in ("iobed_remote", "adaptive_sleep", "auto_pilot", "iobed"):
        for layout, sides in (("single", "L"), ("dual", "LR")):
            rows = {"calibrate": b"<INST>", "right relief query": b"<BRR>"}
            reads = ()
            if variant == "iobed":
                rows |= {"calibration query": b"<ING0>", "firmware": b"<VG>", "alarms": b"<AG>"}
                reads = ("RX{}G0", "BR{}", "CT{}0", "RT{}G0", "QG{}")
            for side in sides:
                for op in ("RX{}ST", "RX{}ED", "BP{}EN", "BP{}DS", "LG{}", *reads):
                    key = op.format(side)
                    rows[key] = f"<{key}>".encode()
                for command, values in (("CT", range(1, 10)), ("RT", (5, 10, 20, 30))):
                    for value in values:
                        key = command + side + str(value).zfill(2 if command == "RT" else 1)
                        rows[key] = f"<{key}>".encode()
            route = f"smartlife:{variant}:{layout}"
            yield Case("smartlife", f"{variant}:{layout}", scenario(route), rows)
    for route, sides in (("smartlife", "LR"), ("smartlife:cow", "LR"), ("smartlife:combined", "C")):
        rows = {"calibrate": b"<INST>", "zones": b"<CZ>", "memories": b"<UZ>"}
        for s in sides:
            base = "LRC".index(s)
            for z, zone in enumerate("SWHC"):
                digit = "123456789123"[base * 4 + z]
                rows[f"save {s} {zone}"] = f"<U{zone}{s}{digit}>".encode()
                rows[f"apply {s} {zone}"] = f"<C{zone}{s}{digit}>".encode()
            if route != "smartlife":
                rows[f"save {s}"] = f"<UM{s}{'579'[base]}>".encode()
        if route != "smartlife":
            rows.update(combine=b"<OMEN>", split=b"<OMDS>", fast=b"<RXLSP>", slow=b"<RXRSC>")
        yield Case("smartlife", route.split(":")[-1], scenario(route), rows)


    yield from _berex_cases()


def _berex_cases() -> Iterator[Case]:
    """The product ID sets the model, and the mode sets the sides."""
    from custom_components.adjustable_bed.profiles.berex import MODELS

    for sid in scenario_ids("smartlife"):
        if ":berex:" not in sid:
            continue
        setup = scenario(sid)
        model = MODELS[setup.entry_data["product_type"]]
        combined = sid.endswith(":combined")
        both = model.comfort and not model.single
        saves: dict[str, tuple[bytes, ...]] = {}
        # tests/test_berex.py reads the body pressure, which only the status poll asks for.
        rows = ["INST", "ING0", "VG"]
        rows += ["AG", "CZ", "UZ"] if model.comfort else []
        rows += ["OMEN", "OMDS"] if both else []
        for s in "C" if combined else model.sleepers:
            zones = "TSWHC" if model.comfort else "T"
            rows += [f"C{z}{s}{level}" for z in zones for level in range(1, 10)]
            rows += [f"UM{s}", f"CT{s}0", f"RX{s}G0"]
            saves |= {
                f"save {z}{s}": tuple(f"<U{z}{s}{level}>".encode() for level in range(1, 10))
                for z in ("MSWHC" if model.comfort else "M")
            }
            if model.comfort:
                rows += [f"RX{s}{op}" for op in ("ST", "ED")]
                rows += [f"RT{s}{op}" for op in ("05", "10", "15", "G0")]
                rows += [f"BP{'C' if model.single else s}{op}" for op in ("EN", "DS", "OT")]
                rows += [f"BR{q}" for q in ("LR" if model.single else s)]
                rows += [f"RX{s}SP", f"RX{s}SC"] if both and not combined else []
        for s in model.sleepers if model.comfort else "L":
            rows += [f"LG{s}{op}" for op in ("", "E", "D")]
        if model.posture and not combined:
            # tests/test_berex.py starts every part with 3, 4 and 5 rounds.
            for s in model.sleepers:
                rows += [f"S{p}{s}{op}" for p in "HWL" for op in "UDPS"]
                rows += [f"W{p}{s}{op}" for p in "CAB" for op in ("C5", "P", "S")]
                rows += [f"SF{s}{op}" for op in "CPS"]
        yield Case(
            "smartlife",
            sid.removeprefix("smartlife:"),
            setup,
            saves | {row: f"<{row}>".encode() for row in rows},
            family_actions=_king_care_modes if both else None,
        )


def fangchuibo_cases() -> Iterator[Case]:
    """The layout chooses the firmness frames. Steps depend on the reported set-point,
    so tests/test_fangchuibo.py presses them from every frozen starting point."""
    from custom_components.adjustable_bed.codec.fangchuibo import set_points
    from custom_components.adjustable_bed.profiles.fangchuibo import set_point
    from tests.fangchuibo_vectors import FIRMNESS, MODES

    fixed = {"softest", "middle", "firmest"}
    for sid in scenario_ids("fangchuibo"):
        sides = ("left", "right") if sid == "fangchuibo" else ("both",)
        rows = {
            f"{side}:{button}": bytes.fromhex(frame)
            for side, button, *_, frame in FIRMNESS if side in sides and button in fixed
        }
        rows |= {
            f"{control}:{option}": bytes.fromhex(frame)
            for register, control, option, frame in MODES
            if register == 0x1001 and (control == "mode" or not sid.endswith(":fixed"))
        }
        if not sid.endswith(":single"):
            # The last select tap leaves the switchable mattress with two sleepers.
            rows |= {
                f"{side}:{level}": set_points(side, set_point(level), set_point(level))
                for side in sides for level in range(-9, 6)
            }
        yield Case("fangchuibo", sid, scenario(sid), rows)


def king_care_cases() -> Iterator[Case]:
    """The model sets the functions, the mode sets the sides and the name sets the wrapping."""
    from custom_components.adjustable_bed.codec.king_care import wrap
    from custom_components.adjustable_bed.profiles.king_care import MODELS

    for sid in scenario_ids("king_care"):
        setup = scenario(sid)
        model = MODELS[setup.entry_data["product_type"]]
        combined = ":combined" in sid
        rows = ["INST", "TTA", "AE", "SG", "AG"]
        rows += [] if model.single else ["OMEN", "OMDS"]
        for s in "C" if combined else model.sleepers:
            rows += [f"C{z}{s}{level}" for z in "TSWHC" for level in (1, 9)]
            rows += [f"U{z}{s}{level}" for z in "MSWHC" for level in ("", 5)]
            rows += [f"RX{s}{op}" for op in ("ST", "ED")]
            rows += [f"RT{s}{op}" for op in ("05", "10", "15")]
            rows += [f"BP{s}{op}" for op in ("EN", "DS", "OT")]
            if not combined:
                rows += [f"LG{s}{op}" for op in "ED"]
                rows += [] if model.single else [f"RX{s}SP", f"RX{s}SC"]
        if model.posture and not combined:
            # tests/test_king_care.py starts every part with 3, 4 and 5 rounds.
            for s in model.sleepers:
                rows += [f"S{p}{s}{op}" for p in "HWL" for op in "UDP"]
                rows += [f"W{p}{s}{op}5" for p in "CAB" for op in "CP"]
                rows += [f"SF{s}P"]
        yield Case(
            "king_care",
            sid,
            setup,
            {
                row: wrap(f"<{row}>".encode()) if ":wrapped" in sid else f"<{row}>".encode()
                for row in rows
            },
            family_actions=None if model.single else _king_care_modes,
        )


def sleepyq_cases() -> Iterator[Case]:
    """The bed type sets the lift, the name sets the protocol and the zones.

    Modes 1 and 3 need a bed that reports anti-snore; tests/test_sleepyq.py sends them.
    """
    from custom_components.adjustable_bed.codec import shus
    from custom_components.adjustable_bed.codec import sleepyq as wire
    from custom_components.adjustable_bed.profiles import sleepyq as app

    for sid in scenario_ids("sleepyq"):
        setup = scenario(sid)
        lift, name = setup.entry_data["product_type"], setup.entry_data["ble_device_name"]
        plain = not app.encrypted(name)
        send_lift = shus.motor_vector if plain else wire.lift
        rows: dict[str, Frames] = {
            f"mode {mode}": (shus if plain else wire).mode(mode) for mode in (0, 2, 4)
        }
        if lift != "none":
            for preset, (head, foot, _label) in app.PRESETS.items():
                rows[preset] = send_lift(head // 5, foot // 5, head // 5, foot // 5)
        top_up = (22, 30, 65)
        rows["top up"] = (
            shus.schedule(shus.ScheduleKind.INFLATION, *top_up) if plain else wire.top_up(*top_up)
        )
        if not plain:
            rows |= {
                "automatic query": wire.AUTOMATIC_QUERY,
                "version query": wire.VERSION_QUERY,
                "pressure on": wire.experience(True),
                "pressure off": wire.experience(False),
            }
            for side in (0, 1):
                rows[f"automatic off {side}"] = wire.automatic_off(side)
                rows[f"automatic reset {side}"] = wire.automatic_reset(side)
                rows[f"hours {side}"] = wire.automatic_hours(side, (22, 30), (7, 5))
                for mode, code in app.AUTOMATIC.items():
                    rows[f"automatic {mode} {side}"] = wire.automatic(
                        side, code, age=30, height=175, weight=65, sex=1, levels=(55, 70, 60, 55)
                    )
                for zone in range(len(app.zones(name))):
                    for level in (15, 100):
                        values = [0] * 8
                        values[side * 4 + zone] = level
                        rows[f"zone {side} {zone} {level}"] = wire.zones(
                            values, short=app.short_zones(name)
                        )
            if lift != "none":
                # The select drive decides which lift strength the alarm gets.
                alarms = [[(6, 40, 31, level)] for level in app.STRENGTHS.values()]
                rows["alarm"] = tuple(
                    wire.wake([], alarm) if lift == "split" else wire.wake(alarm, [])
                    for alarm in alarms
                )
                rows["no alarm"] = wire.wake([], [])
        yield Case("sleepyq", sid, setup, rows, family_actions=_sleepyq_actions)


def _sleepyq_actions(controller: Any) -> Iterator[Operation]:
    from custom_components.adjustable_bed.alarm import AlarmRequest

    call = functools.partial
    # The switch drive leaves child mode on, which refuses most of the rest.
    yield "child off", call(controller.set_child, False)
    yield "privacy on", call(controller.set_privacy, True)
    yield "privacy off", call(controller.set_privacy, False)
    yield "startup", controller.async_refresh_diagnostics
    yield "top_up", call(controller.set_top_up, (22, 30), 65)
    if controller.plain:
        return
    for side in ("left", "right"):
        for mode in ("adaptive", "sleep", "sleep_aid"):
            yield mode, call(controller.set_automatic, side, mode, ("male", 30, 175, 65))
        yield "reset", call(controller.reset_automatic, side)
        yield "off", call(controller.set_automatic, side, "off", None)
        yield "hours", call(controller.set_automatic_hours, side, (22, 30), (7, 5))
    if controller.alarm_capability is not None:
        for enabled in (True, False):
            alarm = AlarmRequest(
                enabled=enabled,
                hour=6,
                minute=40,
                weekdays=(0, 1, 2, 3, 4),
                mattress_side="right" if controller.alarm_capability.mattress_sides else None,
                reference_time=datetime(2026, 1, 2, tzinfo=UTC),
            )
            yield "alarm", call(controller.configure_alarm, alarm)


def _king_care_modes(controller: Any) -> Iterator[Operation]:
    """The side switch refuses while the massage runs that an earlier tap left on."""
    yield "stop", controller.stop_all
    for on in (True, False):
        yield f"combine:{on}", functools.partial(controller.combine, on)


def stawett_cases() -> Iterator[Case]:
    """Every keyboard and memory body with any low byte of the app counter."""
    from scripts.wire_beds.fsm_relax import STAWETT_LAYOUTS
    from scripts.wire_beds.limoss import dd_frame

    @functools.cache
    def frames(body: bytes) -> tuple[bytes, ...]:
        return tuple(dd_frame(body, sequence) for sequence in range(256))

    for layout, keys in STAWETT_LAYOUTS.items():
        product, count, *options = layout.split("/")
        features = int(options[0]) if options else 0
        settings = {
            "has_light": bool(features & 1),
            "has_massage": bool(features & 2),
        }
        rows = {
            f"key {op:02x}": frames(bytes((op, 0, 0, 0, 0)))
            for op in (*keys, 0x80, 0x03, 0x05) if op is not None
        }
        for index, position in enumerate((48, -96, 144, 192)[:int(count) // 2], 1):
            axis = index * 16
            rows[f"save {index}"] = frames(bytes((axis,)) + bytes(4))
            rows[f"recall {index}"] = frames(bytes((axis + 1,)) + position.to_bytes(4, "big", signed=True))
        # The two apps name chair keys differently, so each app's chair reaches them itself.
        for choice in ("chair", "pm_control_chair") if product == "chair" else ("bed",):
            yield Case(
                "stawett_remote", layout if choice != "pm_control_chair" else f"pm_control/{layout}",
                scenario(
                    "stawett_remote", entry_data={**settings, "product_type": choice},
                    receiver_options={"key_count": int(count)},
                ),
                rows,
            )


def _heka_actions(controller: Any) -> Iterator[Operation]:
    from datetime import date

    from custom_components.adjustable_bed.beds.heka.electric import Electric

    if isinstance(controller, Electric):
        for axis in controller.offsets:
            yield f"position:{axis}", lambda a=axis: controller.set_motor_position(a, 5)
        if controller.supports_massage:
            yield "start", lambda: controller.set_massage_timer(10)
            for zone in ("back", "legs", "frequency"):
                for value in range(int(zone == "frequency"), 4):
                    yield f"{zone}:{value}", lambda z=zone, v=value: controller.set_level(z, v)
        return
    for op in ("bind", "monitor", "read_report", "clear_report"):
        yield op, lambda o=op: controller.operation(o, {"companion_ready": True})
    if controller.profile.ordinary:
        for op in ("lock", "unlock", "status", "resume", "activate", "calibrate"):
            yield op, lambda o=op: controller.operation(o, {"scene": "display"})
        yield "scene", lambda: controller.operation("scene", {
            "scene": "home", "left": [170, 65, 48],
            "child": {"height": 125, "weight": 24, "birth_year": 2019, "gender": "female"},
        })
        if not controller.profile.secondary:
            for i in range(2):
                yield f"study:{i}", lambda side=i: controller.operation("study", {"study_side": side, "confirm_adjustment": True})
            for row in ([5, 0, 1, 2, 3], [6, 15, 255, 0, 4], [7, 1, 2, 3, 4]):
                yield f"lumbar:{row[0]}", lambda fields=row: controller.operation("lumbar", {"lumbar": fields})
            if controller.profile.model in ("al", "ar", "am"):
                yield "temperature", lambda: controller.operation("temperature", {"production_date": date(2022, 11, 1)})


def heka_cases() -> Iterator[Case]:
    """Each base menu and mattress route against the corresponding app literals."""
    from tests.heka_vectors import VECTORS

    for sid in scenario_ids("heka"):
        setup = scenario(sid)
        model = setup.protocol_variant
        if model in ("l3", "l5", "l7"):
            axes = {"l3": (2, 3), "l5": (2, 3, 4), "l7": (1, 2, 3, 4)}[model]
            ids = [1, 2, 3, 4, 5, 17, *range(257, 312)]
            ids += [i for i, (key, args, _) in enumerate(VECTORS, 1) if key == "angle" and args[0] in axes and args[1] == 5]
            if model == "l3":
                ids = [i for i in ids if VECTORS[i-1][0] != "massage"]
            else:
                ids.extend(range(6, 17))
        else:
            name, _, second = model.partition("_")
            ids = [312 + int(name.endswith("r")), 314, 380, 383, 384, 388, 389, 390]
            if name in ("al", "ar", "am", "as", "asl", "asr", "ac"):
                ids += [315, 317, 319, 320 if second else 321, 324, *range(326, 332),
                        334 if name == "ac" else 332, 337, 344, 346, 347, *range(349, 353), 379]
                if name != "ac":
                    ids.append(336)
                if not second:
                    ids += [339, 340, 341, 345, *range(353, 366), 368, *range(370, 379)]
                    if name in ("am", "as"):
                        ids += [318, 320, 325]
                    if name in ("al", "ar", "am"):
                        ids += [342, 343]
        yield Case(
            "heka", model, setup,
            {f"V{i:04d} {VECTORS[i-1][0]}": bytes.fromhex(VECTORS[i-1][2]) for i in ids},
            family_actions=_heka_actions,
        )


def _zleep_actions(controller: Any) -> Iterator[Operation]:
    """Position targets, alarms and the live-link reads, which no entity operation runs here."""
    from datetime import UTC, datetime

    from custom_components.adjustable_bed.alarm import AlarmRequest

    yield "read settings", controller.async_refresh_diagnostics
    yield "refresh", controller.async_refresh_diagnostics
    if controller.supports_motor_control:
        for axis in ("back", "legs", "lumbar"):
            yield f"position:{axis}", lambda a=axis: controller.set_motor_position(a, 30)
    capability = controller.alarm_capability

    async def alarm(day: int, hour: int, **fields: Any) -> None:
        await controller.configure_alarm(AlarmRequest(
            hour=7, minute=30, reference_time=datetime(2026, 1, 4 + day, hour, tzinfo=UTC), **fields,
        ))

    for side in capability.mattress_sides or (None,):
        weekly = {"enabled": True, "weekdays": (0, 1, 2, 3, 4), "mattress_side": side}
        for slot in range(1, 6):
            action = {"zero_g": "zero_g", "wave": "breath"}.get(next(iter(capability.wake_actions), ""), "none")
            yield f"alarm:{side}:{slot}", lambda w=weekly, s=slot, a=action: alarm(2, 20, slot=s, wake_action=a, **w)
        yield f"alarm off:{side}", lambda s=side: alarm(2, 20, enabled=False, slot=1, mattress_side=s)
        for action in capability.wake_actions:
            yield f"alarm:{side}:{action}", lambda w=weekly, a=action: alarm(2, 20, slot=1, wake_action=a, **w)
        # Bed: Tuesday evening. Mattress: Tuesday morning. Pillow: Saturday evening.
        for day, hour, action in ((2, 20, "zero_g"), (2, 6, "wave"), (6, 20, "none")):
            if action in (*capability.wake_actions, "none"):
                yield f"alarm once:{side}:{action}", lambda d=day, h=hour, a=action, s=side: alarm(
                    d, h, enabled=True, slot=1, wake_action=a, mattress_side=s
                )


def zleep_cases() -> Iterator[Case]:
    """Every message each product's pages send, except one-sided refreshes and serial numbers."""
    from custom_components.adjustable_bed.profiles.zleep import PROFILES
    from tests.zleep_vectors import FRAMES

    for sid in scenario_ids("zleep"):
        setup = scenario(sid)
        profile = PROFILES[setup.protocol_variant]
        rows = {
            label: frame.encode() + b"\r\n"
            for label, (models, frame) in FRAMES.items()
            if profile.key in models.split(",")
            # A frozen instant; tests/test_zleep.py sets the clock.
            and not label.endswith(("_time", "_timezone_utc2"))
            # The app reads one side while its page shows one. Home Assistant shows both.
            and not (len(profile.sides) == 2 and label.startswith(("mat_left_refresh", "mat_right_refresh")))
        }
        yield Case("zleep", profile.key, setup, rows, family_actions=_zleep_actions)


def _address(frame: str) -> tuple[int, int] | None:
    message = json.loads(frame)
    if message["method"] != "control":
        return None
    (item,) = message["params"]
    return item["siid"], item["piid"]


def sleepone_cases() -> Iterator[Case]:
    """Every write and action each product's pages send, except the time and sleep reports."""
    from tests.sleepone_vectors import FRAMES, SE_SLEEP_FRAMES, WRITES

    # The clock follows the time and reads are batched in another order; both have
    # tests in tests/test_sleepone.py. Sleep reports are not supported.
    left_out = (
        "bed_clock", "bed_time_zone", "query", "mattress_sleep_report",
        "bed-time", "mat-time", "pil-time", "mat-report", "pil-report",
        # Alarms at other times than this test sets.
        "bed_alarm_5_off", "bed-alarm", "mat-alarm", "pil-alarm",
    )
    # A level between the ends of its range, which are in WRITES.
    levels = {(3, 2), (4, 3), (4, 4), (4, 5), (4, 6), (5, 3), (5, 4), (5, 5), (7, 3), (7, 9), (9, 5), (9, 6), (9, 7), (7, 5), (7, 6), (7, 7), (10, 1), (10, 2), (10, 3), *((5, p) for p in range(13, 25))}
    for sid in scenario_ids("sleepone"):
        setup = scenario(sid)
        model = setup.protocol_variant
        frames = WRITES[model] | {
            label: frame for label, (models, frame) in (FRAMES | SE_SLEEP_FRAMES).items()
            if model in models.split(",") and not label.startswith(left_out)
            and _address(frame) not in levels
        }
        rows = {label: frame.encode() + b"\r\n" for label, frame in frames.items()}
        yield Case("sleepone", model, setup, rows, family_actions=_zleep_actions)


def ormatek_smartbed_cases() -> Iterator[Case]:
    """Touch the immediate entity routes using the frozen layout's literal controls."""
    from scripts.wire_beds.ormatek_smartbed import layouts, vectors

    frames = vectors()
    groups = {
        "head": "head", "foot": "foot", "head_foot": "m1m2", "lumbar": "m3",
        "flat_column": "m3m4", "midbody_combined": "m3m4", "midbody_solo": "m3",
        "head_tilt_combined": "m3m4", "head_tilt_solo": "m4", "tflat": "m4",
    }
    for layout in layouts():
        commands = {"release"}
        for group in layout["system_top"]:
            commands.update(f"{groups[group]}_{direction}" for direction in ("up", "down"))
        commands.update("qs" if key == "zz" else key for key in layout["favorites_presets"])
        commands.update(key for key in ("flat", "tilt") if key in layout["system_bottom"])
        if layout["system_underbed"]:
            commands.add("bed_light")
        if layout["favorites_recall_and_save"]:
            commands.add("memory_store")
            commands.update(key.replace("memory_", "m") for key in layout["favorites_recall_and_save"])
        if layout["massage_tab"]:
            commands.update(("massage_timer_kick", "massage_head", "massage_foot",
                             "massage_wave", "massage_off", "massage_off_sequence"))
        model = f"ormatek_{layout['index']}"
        yield Case(
            "ormatek_smartbed", model, scenario(f"ormatek_smartbed:{model}"),
            {key: frames[key][0] for key in sorted(commands)},
            family_actions=_ormatek_massage_modes if layout["massage_tab"] else None,
        )


def _ormatek_massage_modes(controller: Any) -> Iterator[Operation]:
    select, = controller.controller_select_specs
    switch, = controller.controller_switch_specs
    assert set(select.options) == {"head", "feet", "both", "wave"}

    for mode in select.options:
        async def run(mode: str = mode) -> None:
            await select.select_fn(controller, mode)
            await switch.set_fn(controller, True)
            await switch.set_fn(controller, False)

        yield f"massage_mode:{mode}", run


def neuma_cases() -> Iterator[Case]:
    from tests.neuma_vectors import FIRMNESS, QUERIES

    def adjustments(controller: Any) -> Iterator[Operation]:
        numbers = {n.key: n for n in controller.controller_number_specs}
        buttons = {b.key: b for b in controller.controller_button_specs}

        async def apply(side: str, level: int) -> None:
            await numbers[f"neuma_{side}_target"].set_fn(controller, level)
            await buttons[f"neuma_{side}_apply"].press_fn(controller)

        for side in FIRMNESS:
            for level in range(10, 101, 10):
                yield f"apply:{side}:{level}", functools.partial(apply, side, level)

    rows = {
        f"{side}:{level * 10}": bytes([op])
        for side, values in FIRMNESS.items() for level, op in enumerate(values, 1)
    }
    for side, (pressure, status, _) in QUERIES.items():
        rows.update({f"{side}:pressure": pressure, f"{side}:status": status})
    for size in ("queen", "king"):
        yield Case("neuma", size, scenario("neuma" if size == "queen" else "neuma:king"), rows, family_actions=adjustments)


def teralife_cases() -> Iterator[Case]:
    from tests import teralife_vectors as v

    zones = {**v.ZONES, "both": v.BOTH_ZONES[1], "a1_off": v.MIXED_A1_OFF, "b2_on": v.MIXED_B2_ON}

    def taps(controller: Any) -> Iterator[Operation]:
        """The zone switches, from the states the app's frames start in."""
        switches = {s.key: s for s in controller.controller_switch_specs}

        async def switch(*changes: tuple[str, int, bool]) -> None:
            for side, zone, on in changes:
                await switches[f"teralife_{side}_zone_{zone}"].set_fn(controller, on)

        clear = tuple((side, zone, False) for side in "ab" for zone in range(1, 5))
        for side, zone in v.ZONES:
            yield f"zone:{side}{zone}", functools.partial(switch, *clear, (side, zone, True))
        yield "zone:both", functools.partial(switch, *clear, ("a", 1, True), ("b", 1, True))
        mixed = tuple(("a", zone, True) for zone in range(1, 5)) + (("b", 1, True), ("b", 3, True))
        yield "zone:a1_off", functools.partial(switch, *clear, *mixed, ("a", 1, False))
        yield "zone:b2_on", functools.partial(switch, *clear, *mixed, ("b", 2, True))

    rows = {
        **v.LEVELS, **zones, **{f"timer:{key}": frame for key, frame in v.TIMERS.items()},
        **{f"quantilife:{on}": frame for on, frame in v.QUANTILIFE.items()},
        "power_on": v.POWER_ON, **{f"power_off:{key}": frame for key, frame in v.POWER_OFF.items()},
    }
    yield Case(
        "teralife", "mattress", scenario("teralife"),
        {str(key): bytes.fromhex(frame) for key, frame in rows.items()}, before=(v.STATUS,),
        family_actions=taps,
    )


def _tec_moon_actions(controller: Any) -> Iterator[Operation]:
    """The entities' own setters, with each kind of program running first."""
    selects = {s.key: s.select_fn for s in controller.controller_select_specs}
    program = selects["tec_moon_program"]
    programs = ("detox", "relax", "pain_relief", "lymphatic", "muscle_release")
    for name in programs:
        yield f"start:{name}:off", lambda: program(controller, "off")
        yield f"start:{name}", lambda n=name: program(controller, n)
    for name in programs:
        yield f"switch:{name}", lambda n=name: program(controller, n)
        for number in controller.controller_number_specs:
            for value in (number.native_max_value, number.native_min_value + 1):
                yield (
                    f"{name}:{number.key}:{value}",
                    lambda n=number, v=value: n.set_fn(controller, v),
                )
        for switch in controller.controller_switch_specs[1:]:
            for on in (False, True):
                yield f"{name}:{switch.key}:{on}", lambda s=switch, v=on: s.set_fn(controller, v)
        for button in controller.controller_button_specs:
            yield f"{name}:{button.key}", lambda b=button: b.press_fn(controller)
    for level in ("high", "off"):
        yield f"heat:{level}", lambda v=level: selects["heat_level"](controller, v)


def tec_moon_cases() -> Iterator[Case]:
    from tests import tec_moon_vectors as v

    # Setup sends GETID; tests/test_tec_moon.py covers it.
    texts = {"CHKID": v.CHKID["001122AABBCC"], "VERS": v.VERS, "STATUS": v.STATUS, **v.KEYS}
    rows = {name: v.frame(text) for name, text in texts.items()}
    yield Case(
        "tec_moon", "tec_moon", scenario("tec_moon"), rows, family_actions=_tec_moon_actions
    )


def solaire_cases() -> Iterator[Case]:
    """All seven size choices, including both single and dual Queen."""
    from custom_components.adjustable_bed.profiles.smart_zone_bed import SOLAIRE_LAYOUTS
    from tests.saatva_solaire_vectors import TX

    for size in SOLAIRE_LAYOUTS:
        dual = size.startswith("dual_")
        setup = scenario("saatva_solaire:dual" if dual else "saatva_solaire", entry_data={"product_type": size})
        rows = {key: frame for key, frame in TX.items() if dual or not (
            key.startswith("check_") or key.endswith("_1")
        )}
        yield Case("saatva_solaire", size, setup, rows)


def myisense_cases() -> Iterator[Case]:
    from custom_components.adjustable_bed.codec.keeson import frame
    from custom_components.adjustable_bed.profiles.myisense import LAYOUTS, WORDS

    for layout in LAYOUTS:
        yield Case("myisense", layout, scenario(f"myisense:{layout}"),
                   {name: frame(word) for name, word in WORDS.items()})


def ahb_mybed_cases() -> Iterator[Case]:
    from tests.ahb_mybed_vectors import BASE, PUMP_FIRMNESS, PUMP_STOP

    yield Case("ahb_mybed", "base", scenario("ahb_mybed"),
               {name: bytes.fromhex(frame) for name, (_, frame) in BASE.items()})
    yield Case("ahb_mybed", "pump", scenario("ahb_mybed_pump"), {
        **{f"stop:{side}": frame for side, frame in PUMP_STOP.items()},
        **{f"{side}:{i * 2}": frame + b"\n"
           for side, frames in PUMP_FIRMNESS.items() for i, frame in enumerate(frames)},
    })


def orthowell_cases() -> Iterator[Case]:
    """Every pressure and query on both apps, and on both pumps of OrthoWell Smart."""
    from tests.orthowell_vectors import ORTHO_WELL, SMART_QUERIES

    letters = {f"{z}:{v}": f"S{z}b{v:03d}\n".encode() for z in "LR" for v in range(61)}
    channels = {f"{c}:{v}": f"C>SETP>{c}>{v}\n".encode() for c in (0, 1) for v in range(61)}
    yield Case("orthowell", "ortho_well", scenario("ortho_well"), {**ORTHO_WELL, **letters})
    for dialect, sid, targets in (
        ("dg_plus", "orthowell_smart", channels),
        ("dg_minus", "orthowell_smart:dg_minus", letters),
    ):
        queries = {f"query:{i}": line for i, line in enumerate(SMART_QUERIES[dialect])}
        yield Case("orthowell", dialect, scenario(sid), {**queries, **targets})


def mianchong_cases() -> Iterator[Case]:
    """Both products, and the bed base under both kinds of name."""
    from tests.test_mianchong_vectors import VECTORS

    literals = {vector["id"]: bytes.fromhex(vector["expected_bytes"]) for vector in VECTORS}
    # Pairing sends its own code. Settings and alarms start from what the bed reports, so
    # tests/test_mianchong.py checks those frames with the reports they need.
    for sid, prefixes in (
        ("mianchong_sleep", ("BR", "A01")),
        ("mianchong_sleep:mb_650", ("BN", "A01")),
        ("mianchong_sleep:air_mattress", ("M01", "M03", "M13", "M14", "M20", "M26")),
    ):
        yield Case("mianchong", sid, scenario(sid), {
            key: frame for key, frame in literals.items() if key.startswith(prefixes)
        })


def xpbase_cases() -> Iterator[Case]:
    from custom_components.adjustable_bed.profiles.xpbase import PROFILES

    for product, profile in PROFILES.items():
        for route, single in (("dreamsense", True), ("dreamsense:gatt:1", False)):
            rows = {
                prefix + key.action: profile.frame(code, single=single)
                for key in profile.controls
                for prefix, code in (("", key.code), ("long:", key.save))
                if code is not None
            }
            model = f"{product}:{route}"
            yield Case("xpbase", model, scenario("xpbase:" + model), rows)


def richmat_ascii_cases() -> Iterator[Case]:
    """MLILY 3.3.5, RMControl 5 and W.Silver 3.5.6: every character of every screen."""
    from custom_components.adjustable_bed.profiles.richmat_legacy import profiles

    def unnamed_keys(controller: Any) -> Iterator[Operation]:
        """``richmat_legacy`` for the keys no entity shows, as its handler runs it."""
        for action in controller.profile.actions:
            if action.action_only:
                yield action.key, functools.partial(controller.action, action.key)

    for profile in profiles().values():
        if not profile.strict or profile.app == "zero_g":
            continue
        rows = {
            f"{action.key}:{char}": char.encode()
            for action in profile.actions
            for char in {
                *action.down, *action.short,
                *(value for values in action.down_by_selection for value in values),
                *(value for _, branch in action.branches for value in branch.writes),
                *(action.delayed_save[1] if action.delayed_save else ""),
            }
            # Wake and release are sent with every key.
            if char not in ("m", "n")
        }
        route = scenario(
            profile.app, protocol_variant=profile.code,
            entry_data={"protocol_variant": profile.code},
        )
        yield Case(
            "richmat_ascii", f"{profile.app}:{profile.code}", route, rows,
            family_actions=unnamed_keys,
        )


def _glamour_actions(controller: Any) -> Iterator[Operation]:
    yield "check", lambda: controller.self_check(load=False, proceed=True)
    if controller.app.feel:
        # The selects end on strong, so soft is a change again.
        yield "soft", lambda: controller.set_feel("soft")


def glamour_cases() -> Iterator[Case]:
    """Each receiver of the three Glamour mattress apps against its own app's literals.

    An interrupted check and a failed activation send one more frame each, which
    ``tests/test_glamour.py`` covers.
    """
    from custom_components.adjustable_bed.profiles.glamour import APPS
    from tests.glamour_vectors import CONTROL, SHORT

    failure_only = {("8e5a60", (0,)), ("8e5a45", (2,))}
    mode_pushes = ("8e5a38", "8e5a39", "8e5a3a", "8e5a3d")
    for sid in (sid for bed_type in APPS for sid in scenario_ids(bed_type)):
        setup = scenario(sid)
        role = APPS[setup.bed_type].receivers[setup.protocol_variant]
        rows = {}
        for apps, head, fields, frame in (*CONTROL, *SHORT):
            sides = {
                "8e5a31": role.modes,
                "8e5a30": (*role.modes, role.side),
                "8e5a32": (role.side,),
                "a5a50d": (role.side,),
            }
            if (
                setup.bed_type not in apps
                or (head, fields) in failure_only
                or (head in sides and fields[0] not in sides[head])
                # The fake bed pushes these after a mode change on the same link.
                or (head in mode_pushes and not role.modes)
            ):
                continue
            rows[f"{head} {fields}"] = bytes.fromhex(frame)
        yield Case(
            setup.bed_type, setup.protocol_variant, setup, rows, family_actions=_glamour_actions
        )


def _fitbed_actions(controller: Any) -> Iterator[Operation]:
    from custom_components.adjustable_bed.profiles import fitbed as app

    def steps(label: str) -> Iterator[Operation]:
        for key, *_ in app.STEPS:
            yield f"{label}:{key}", lambda k=key: controller.step(k)
        yield f"{label}:recommend", controller.recommend

    yield "on", lambda: controller.set_power(True)
    yield "manual", lambda: controller.set_mode("manual")
    yield from steps("manual")
    for posture in app.POSTURES:
        yield f"custom:{posture}", lambda: controller.set_mode("custom")

        async def choose(value: str = posture) -> None:
            controller.choose_posture(value)

        yield f"choose:{posture}", choose
        yield from steps(posture)
        yield f"save:{posture}", controller.save_posture
        yield (
            f"capture:{posture}",
            lambda p=posture: controller.operation("capture_pressure", {"posture": p}),
        )
    yield "level", lambda: controller.operation("level", {})
    for load in (False, True):
        yield f"check:{load}", lambda value=load: controller.self_check(load=value, proceed=True)
    if controller.extras:
        for value in app.SPEEDS:
            yield f"speed:{value}", lambda v=value: controller.set_speed(v)
        yield "read", lambda: controller.operation("read_records", {})
        yield "erase", lambda: controller.operation("erase_records", {})


def fitbed_cases() -> Iterator[Case]:
    """Every fixed FitBed frame on every side its mattress type has.

    Frames that carry a user's value or a record number are in ``tests/test_fitbed.py``.
    """
    from tests.fitbed_vectors import VECTORS

    valued = {
        "inputSHWToDevice", "inputInformationToDevice", "inputChiMaToDevice", "setRtcTimeToDev",
        "sendCustomInfoToDevice", "sendCustomInfoToDevice2", "sendCustomInfozishiToDevice",
        "getBedNumData", "getBedMoveUpData", "getBedTiyaData",
    }  # fmt: skip
    # Only mattresses the app's account marks as having them.
    extras = {
        "getAdjustValueToDevice", "setAdjustValueToDevice", "getBedDataAddress", "getBedMacId",
        "getBedRtcTime", "stopGetReportData", "clearBedData",
    }  # fmt: skip
    for sid in scenario_ids("fitbed"):
        setup = scenario(sid)
        double = setup.protocol_variant == "double"
        rows = {}
        for name, args, frame in VECTORS:
            data = bytes.fromhex(frame)
            sided = data[:2] in (b"\x1e\x30", b"\x1e\x31") or "AdjustValue" in name
            if name in valued or (not double and (name in extras or (sided and data[6]))):
                continue
            rows[f"{name}{args}"] = data
        yield Case("fitbed", setup.protocol_variant, setup, rows, family_actions=_fitbed_actions)


def emma_motion_cases() -> Iterator[Case]:
    """Both hardware versions, whose receivers take different bytes for three actions."""
    from tests.emma_motion_vectors import COMMANDS, INVENTORY_REQUEST, SIDE_SLEEPER, STEPS

    for version, sid in (("v1", "emma_motion:v1"), ("v2", "emma_motion")):
        rows = {**STEPS, "inventory": INVENTORY_REQUEST}
        rows.update({action: frame for action, (_, frame) in COMMANDS[version].items()})
        yield Case(
            "emma_motion", version, scenario(sid),
            {label: bytes.fromhex(frame) for label, frame in rows.items()},
            before=(bytes.fromhex(SIDE_SLEEPER),),
        )


def _ibedflex_actions(controller: Any) -> Iterator[Operation]:
    # The action's own operations, after the entities. The code comes last.
    if controller.copies_sides:
        for side in ("left", "right"):
            yield f"copy:{side}", lambda s=side: controller.copy_side(s)
    yield "set code", lambda: controller.set_code("1234")
    yield "reset code", controller.reset_code


def ibedflex_cases() -> Iterator[Case]:
    """Each tube type and sleeping arrangement against the frames its app sends for it."""
    from tests import ibedflex_vectors as v

    for sid in scenario_ids("ibedflex"):
        setup = scenario(sid)
        model, layout = setup.entry_data["product_type"], setup.entry_data["ibedflex_layout"]
        sides, sessions, mode = {
            "one_sleeper": (("both",), ("both",), v.ONE_SLEEPER),
            "left": (("left",), ("left",), v.TWO_SLEEPERS),
            "right": (("right",), ("right",), v.TWO_SLEEPERS),
            "two_sleepers": (tuple(v.SESSIONS), tuple(v.SESSIONS), v.TWO_SLEEPERS),
            "single": (("left",), ("both",), v.TWO_SLEEPERS),
        }[layout]
        short = model == "wtc_x_readings"
        rows = {
            f"{side} {level}": bytes.fromhex(mode[:4] + frame[4:])
            for side in (() if short else sides)
            for level, frame in enumerate(v.levels(setup.protocol_variant, model, side))
        }
        rows |= {f"end {side}": bytes.fromhex(v.SESSIONS[side]) for side in sessions}
        rows |= {
            "arrangement": bytes.fromhex(v.SHORT[layout] if short else mode),
            "set code": bytes.fromhex(v.SET_1234),
            "reset code": bytes.fromhex(v.RESET),
        }
        # NGmatt has no way to start it.
        if setup.protocol_variant != "ngmatt":
            rows["leak test"] = bytes.fromhex(v.LEAK_SINGLE if layout == "single" else v.LEAK_TWO_SIDES)
        yield Case("ibedflex", sid, setup, rows, family_actions=_ibedflex_actions)


def _btvibro_actions(controller: Any) -> Iterator[Operation]:
    """The shared frames of both sides and both motor pairs, through their switches."""
    from tests.btvibro_vectors import MOTORS, SHARED, SIDES

    switches = {spec.key: spec.set_fn for spec in controller.controller_switch_specs}
    numbers = {spec.key: spec.set_fn for spec in controller.controller_number_specs}

    async def use(key: str, on: bool) -> None:
        await switches[f"btvibro_{key}"](controller, on)

    yield "sleep off", functools.partial(use, "sleep", False)
    yield "massage on", functools.partial(use, "massage", True)
    for minutes in controller.massage_timer_options:
        # What the massage timer select calls. It needs a running massage.
        yield f"timer={minutes}", functools.partial(controller.set_massage_timer, minutes)
    for key in ("automatic", "turbo"):
        for on in (True, False):
            yield f"{key}={on}", functools.partial(use, key, on)
    for table, first, second in (
        (SIDES, "left_side", "right_side"),
        (MOTORS, "upper_massage", "lower_massage"),
    ):
        for values in table:
            for key, on in zip((first, second), values, strict=True):
                yield f"{key}={on}", functools.partial(use, key, on)
    for value in SHARED["program"]:
        yield (
            f"program={value}",
            functools.partial(numbers["btvibro_program"], controller, float(value)),
        )
    # Sleep mode needs the massage off.
    yield "massage off", functools.partial(use, "massage", False)
    yield "sleep on", functools.partial(use, "sleep", True)


def btvibro_cases() -> Iterator[Case]:
    """Each massage app against the frozen lines of the controls it shows."""
    from tests.btvibro_vectors import APPS, lines

    for app in APPS:
        setup = scenario("btvibro" if app == "auto" else f"btvibro:{app}")
        yield Case("btvibro", app, setup, lines(app), family_actions=_btvibro_actions)


def adjustable_lumbar_cases() -> Iterator[Case]:
    """Drive all settled table/layout combinations through their HA controls."""
    from custom_components.adjustable_bed.beds.adjustable_lumbar import (
        check_massage_frame,
        control_frame,
    )
    from custom_components.adjustable_bed.profiles import adjustable_lumbar as profile
    from custom_components.adjustable_bed.profiles.okin_nframe import ADJUSTABLE_LUMBAR_KEYS

    combinations: tuple[tuple[str, profile.Table, bool], ...] = (
        ("adjustable_lumbar", "25_42_02", False),
        ("adjustable_lumbar:three_motor_long", "25_42_02", True),
        ("adjustable_lumbar:star_manufacturer", "35_22_01", False),
        ("adjustable_lumbar:three_motor_5a", "35_22_01", True),
        ("adjustable_lumbar:adjustable_lumbar_okin", "36_33_04a", False),
    )
    for sid, table, modern in combinations:
        rows = {key: control_frame(table, key) for key in ADJUSTABLE_LUMBAR_KEYS}
        rows.update(status_query=profile.STATUS_QUERY[table], massage_query=check_massage_frame(table))
        if table == "35_22_01":
            keys = ("white_light", *profile.VOICE_MOTORS)
            if modern:
                keys = tuple(profile.STAR_KEYS)
                rows.update(
                    {f"timer_{minutes}": profile.massage_timer_frame(minutes) for minutes in profile.MASSAGE_TIMERS}
                )
        elif modern:
            keys = (*profile.LONG_MEMORY_KEYS, *profile.MASSAGE_STEP_KEYS)
        else:
            keys = ()
        rows.update(
            {key: frame for key in keys if (frame := profile.layout_frame(table, key)) is not None}
        )
        yield Case("adjustable_lumbar", sid.removeprefix("adjustable_lumbar:") or sid, scenario(sid), rows)


def motosleep_cases() -> Iterator[Case]:
    for route, rows in (
        ("hhc_wr1140", {"neck up": "24232450520d", "neck down": "24232451520d"}),
        ("hhc_j", {
            "rocker 1 up": "24230002000002410d", "rocker 1 down": "24230001000001410d",
            "rocker 2 up": "2423000a00000a410d", "rocker 2 down": "24230005000005410d",
            "rocker 3 up": "24230008000008410d", "rocker 3 down": "24230004000004410d",
        }),
        ("moto_wr219", {
            "head tilt up": "242390310000a1410d", "head tilt down": "242390320000a2410d",
            "lift up": "242390330000a3410d", "lift down": "242390340000a4410d",
            "foot tilt up": "242390350000a5410d", "foot tilt down": "242390360000a6410d",
            "alternate release": "24239088000119410d",
        }),
        ("moto_lift_table", {"up": "24230008000008410d", "down": "24230004000004410d"}),
        ("moto_wrc30mms", {"save flat": "2423811f00009e410d"}),
    ):
        yield Case(
            "motosleep", route, scenario(f"motosleep:{route}"),
            {key: bytes.fromhex(value) for key, value in rows.items()},
        )


def symphony_cases() -> Iterator[Case]:
    """Exercise selector 6 on every selectable layout and both split receivers."""
    from custom_components.adjustable_bed.profiles import symphony

    for key, product in symphony.CATALOG_PRODUCTS.items():
        for side in (1, 2) if product.page in ("split_p1", "split_p3") else (1,):
            profile = symphony.SymphonyProfile(product, 6, side)
            axes = product.axes + (("head_foot",) if product.combined else ())
            rows = {
                f"cover:{axis}:{direction}": symphony.movement(profile, axis, direction == "open", side)
                for axis in axes
                for direction in ("open", "close")
            }
            for save, names in ((False, profile.presets), (True, profile.saves)):
                for name in names:
                    action = f"preset_{name}"
                    if save:
                        action = f"program_{name}" if name.startswith("memory_") else f"symphony_save_{name}"
                    rows[f"button:{action}:press"] = symphony.preset(profile, name, side, save=save)
            route = f"{key}:6" + (":right" if side == 2 else "")
            yield Case("symphony", route, scenario(f"symphony:{route}"), rows)


def sleep_spa_cases() -> Iterator[Case]:
    from custom_components.adjustable_bed.codec import okin_5a, okin_cb37
    from custom_components.adjustable_bed.profiles import sleep_spa as profile
    from custom_components.adjustable_bed.profiles.easy_rest import Receiver, flat_frame, stop_frame

    def rows(controller: Any) -> Mapping[str, Frames]:
        star = controller.star
        receiver = controller.receiver
        if not receiver.cb25:
            motor_keys = {}
            for index, axis in enumerate(controller.motors):
                for direction, name in enumerate(("up", "down")):
                    key = profile.MOTORS[axis][direction]
                    if receiver == Receiver.ELEVATE:
                        frame = okin_5a.command(0x40 + index * 2 + direction)
                    elif receiver == Receiver.CB37:
                        frame = okin_cb37.motion(key.bitmap)
                    else:
                        frame = key.frame(False)
                    motor_keys[f"{axis}_{name}"] = frame
            return {
                **motor_keys,
                "flat": flat_frame(receiver, star),
                "stop": stop_frame(receiver, star),
                **({"cycle light": okin_cb37.LIGHT_CYCLE} if receiver == Receiver.CB37 else {}),
            }
        motor_keys = {
            f"{axis}_{direction}": key.frame(star)
            for axis in controller.motors
            for direction, key in zip(("up", "down"), profile.MOTORS[axis], strict=True)
        }
        preset_keys = {
            name: key.frame(star)
            for name, key in profile.PRESETS.items()
        }
        memory_keys = {f"save_{name}": key.frame(star) for name, key in profile.SAVE.items()}
        return {
            **motor_keys, **preset_keys, **memory_keys,
            "cycle light": profile.CYCLE.frame(controller.f23 or star),
            "stop": profile.STOP.frame(star),
        }

    for sid in scenario_ids("sleep_spa"):
        yield Case("sleep_spa", sid.removeprefix("sleep_spa:"), scenario(sid), rows)


def smartoffice_cases() -> Iterator[Case]:
    from custom_components.adjustable_bed.profiles import smartoffice as app

    for variant, model in app.OFFICE_MODELS.items():
        sid = "smartoffice" if variant == "dot_desk" else f"smartoffice:{variant}"
        movement = app.DESK_MOVE if model.desk else app.TV_MOVE
        rows = {
            f"{axis}:{direction}": frame
            for axis, frames in movement.items()
            if axis != "rotation" or model.rotates
            for direction, frame in zip(("up", "down"), frames, strict=True)
        }
        commands: dict[str, tuple[bytes, ...]]
        if model.desk:
            commands = {
                "stop": (app.DESK_STOP,),
                "reset": app.DESK_RESET,
                **{f"recall {slot}": frames for slot, frames in app.DESK_RECALL.items()},
                **{f"save {slot}": frames for slot, frames in app.DESK_SAVE.items()},
                **{f"units {unit}": frames for unit, frames in app.DESK_UNITS.items()},
            }
            if variant == "desk_bt":
                commands["start"] = app.DESK_START
        else:
            commands = {
                "stop": (app.TV_STOP,),
                "change mode": app.TV_MODE,
                "home": app.TV_HOME,
                "calibrate": (app.TV_CALIBRATE, app.TV_END_CALIBRATION),
                **{f"recall {slot}": frames for slot, frames in app.TV_RECALL.items()},
                **{f"save {slot}": frames for slot, frames in app.TV_SAVE.items()},
            }
        for command, frames in commands.items():
            rows.update(
                {f"{command}:{index}": frame for index, frame in enumerate(dict.fromkeys(frames))}
            )
        yield Case("smartoffice", variant, scenario(sid), rows)


def _best_mattress_actions(controller: Any) -> Iterator[Operation]:
    from datetime import UTC, datetime

    from custom_components.adjustable_bed.alarm import AlarmRequest

    if controller.repeat_alarms:
        request = AlarmRequest(
            enabled=False, hour=0, minute=0, slot=3, time_provided=False,
            reference_time=datetime(2026, 1, 2, tzinfo=UTC),
        )
        yield "delete repeat alarm", functools.partial(controller.configure_alarm, request)
    if controller.code == "KWRM":
        yield "set head position", functools.partial(controller.set_motor_position, "back", 35)
        yield "set foot position", functools.partial(controller.set_motor_position, "legs", 31)
    if controller.code == "QLRN_split_head":
        async def move_right() -> None:
            controller._select_side("1")
            await controller.move_back_up()

        yield "move right head", move_right


def best_mattress_power_cases() -> Iterator[Case]:
    from scripts.wire_beds.best_mattress_power import _KEYS, _MOTION, _PROBES, _checked

    for sid in scenario_ids("best_mattress_power"):
        selected = scenario(sid)
        product = selected.protocol_variant
        motion = bytes.fromhex("24252627" + _MOTION[product])
        controls = bytes.fromhex(_KEYS[product])
        if product in ("D1RN", "J3RN", "JZRN"):
            # Volume and playback are on the media player, tested separately through HA.
            controls = bytes(code for code in controls if code not in (0xD4, 0xD5, 0xD7))
        keys = {
            f"{code:02x}": bytes((code,)) if sid.endswith(":nordic")
            else _checked(bytes((0x6E, 0x01, 0, code)))
            for code in (*motion, *controls, 0x6E)
        }
        probes = {
            f"startup_{i}": bytes((packet[3],)) if sid.endswith(":nordic") else packet
            for i, packet in enumerate(_PROBES)
        }
        settings = {}
        if product in ("MQRN", "MTRN", "QLRN_split_head", "JZRN"):
            settings["alarm_delete"] = bytes.fromhex("6e200805020103a1")
            settings["alarm_list"] = bytes.fromhex("6e2008050100009c")
        if product == "HMRN":
            settings["blanket_power_query"] = bytes.fromhex("6e20090d01000000a5")
            settings["blanket_settings_query"] = bytes.fromhex("6e20090d08000000ac")
            settings["blanket_zone_b_query"] = bytes.fromhex("6e20080d070002ac")
        if sid.endswith(":legacy-strip") or product == "JZRN":
            settings["strip_off"] = bytes.fromhex("6e010075e4")
            settings["warm_white"] = bytes.fromhex("6e0cffff786e0d8c141b") if product == "JZRN" else (
                bytes.fromhex("6e0cffff786e0dffff79"),
                bytes.fromhex("6e0cffff786e0d00007b"),
            )
        if product == "KWRM":
            settings["foot_angle"] = bytes.fromhex("6e88341f49")
            settings["head_angle"] = bytes.fromhex("6e88302349")
        if product == "QLRN_split_head":
            settings["right_head_up"] = bytes.fromhex("6e01012494")
            settings["right_stop"] = bytes.fromhex("6e01016ede")
        if product == "CFRM":
            settings["snore_query"] = bytes.fromhex("6e2008060000009c")
            settings["snore_position"] = bytes.fromhex("6e130045c6")
        yield Case("best_mattress_power", sid.removeprefix("best_mattress_power:"),
                   selected, keys | probes | settings, family_actions=_best_mattress_actions)


def bobpowerbase_cases() -> Iterator[Case]:
    """Drive each product's frozen commands through its entities and startup."""
    rows = json.loads((FIXTURES / "bobpowerbase/commands_110.json").read_text())
    for sid in sorted(scenario_ids("bobpowerbase:")):
        _, product, transport = sid.split(":") if sid.count(":") == 2 else ("", "", "")
        if not product or transport not in ("n1", "w1", "w2", "w3", "w4", "w5"):
            continue
        protocol = "P1" if transport == "n1" else "P2"
        supported = {
            key: bytes.fromhex(row["frame"])
            for key, row in rows.items()
            if key.startswith(protocol)
            and "fallback" not in key
            and "with-right-selected" not in key
            and product in row.get("products", (product,))
            and (not key.endswith("-1") or product.endswith("_sh"))
        }
        yield Case("bobpowerbase", f"{product}:{transport}", scenario(sid), supported,
                   before=(bytes.fromhex("6e0e00037f"),))


def vibradorm_vmat_cases() -> Iterator[Case]:
    """Every VMAT wire layout has a route through its actual entities or actions."""
    from tests.vibradorm_vectors import CBI, FROZEN

    for sid in scenario_ids("vibradorm_app:vmat_"):
        remote = sid[-2:]
        basic = remote in ("00", "01", "12")
        movement = "0000 0008 0009 000a 000b 0010 00ff"
        if remote in ("11", "13"):
            movement += " 0002 0003"
        if remote == "13":
            movement += " 0004 0005"
        rows: dict[str, Frames] = {}
        for packet in movement.split():
            data = bytes.fromhex(packet)
            rows[packet] = data[1:] if basic else (data, b"\x80" + data[1:])
        if not basic:
            for packet in ("000d", "000e", "000f", "000c", "001a", "001b", "001c"):
                data = bytes.fromhex(packet)
                rows[packet] = (data, b"\x80" + data[1:])
        if remote in ("07", "11"):
            rows["sync query"] = (bytes.fromhex("003d3f"), bytes.fromhex("803d3f"))
        if remote == "01":
            rows["floor light"] = bytes.fromhex("c00000")
        if remote == "07":
            rows["floor light"] = (bytes.fromhex("0011c000"), bytes.fromhex("8011c000"))
        if remote in ("12", "13"):
            header = "0077" if basic else "1077"
            for packet in sorted(FROZEN["vmat"][CBI]):
                if packet.startswith(header) and len(packet) > 4:
                    data = bytes.fromhex(packet)
                    rows[packet] = (data, bytes((data[0] | 0x80,)) + data[1:])
            rows["mood toggle"] = (bytes.fromhex("1077"), bytes.fromhex("9077"))
        yield Case("vibradorm_vmat", remote, scenario(sid), rows)


def sealy_motionflex_cases() -> Iterator[Case]:
    """The accessible massage panel and speaker previews on the FFFE1 route."""
    massage = {
        "back up": "0500000010d6cc", "back down": "0500000011170c",
        "foot up": "0500000012570d", "foot down": "050000001396cd",
        "frequency up": "0500000014d70f", "frequency down": "050000001516cf",
        "10 minutes": "050000001656ce", "20 minutes": "0500000017970e",
        "30 minutes": "0500000018d70a", "clear timer": "050000001cd6c9",
    }
    previews = dict(zip(
        ("preview 1", "preview 2", "preview 3", "preview 4", "preview 5"),
        ("0100130b819c04", "0100130b829d04", "0100130b839e04", "0100130b849f04", "0100130b85a004"),
        strict=True,
    ))
    for sid in ("solace:auto:motion_flex", *scenario_ids("solace:motion_flex:")):
        audio = not sid.endswith(":qms2")
        rows = {**massage, **(previews if audio else {})}
        yield Case(
            "sealy_motionflex", sid, scenario(sid),
            {name: bytes.fromhex("ffffffff" + frame) for name, frame in rows.items()},
            before=(bytes.fromhex("ffffffff0100030b01" if audio else "ffffffff0100030b00"),),
        )


FAMILIES: tuple[Callable[[], Iterator[Case]], ...] = (
    sealy_motionflex_cases,
    smartoffice_cases,
    motosleep_cases,
    symphony_cases,
    vibradorm_vmat_cases,
    ruf_motor2_cases,
    sleep_spa_cases,
    best_mattress_power_cases,
    bobpowerbase_cases,
    ibedflex_cases,
    btvibro_cases,
    rmcontrol_2141_cases,
    richmat_blbm_cases,
    richmat_early_cases,
    richmat_ascii_cases,
    glamour_cases,
    fitbed_cases,
    ai_mattress_cases,
    stareep_s3_cases,
    xpbase_cases,
    sensai_cases,
    auping_cases,
    leisi_cases,
    medeli_lace_cases,
    mobe_motionbed_cases,
    mok_planet_cases,
    moteck_bed_control_cases,
    ictrl_x1_cases,
    stawett_cases,
    ativita_cases,
    myisense_cases,
    ahb_mybed_cases,
    orthowell_cases,
    mianchong_cases,
    neuma_cases,
    emma_motion_cases,
    teralife_cases,
    tec_moon_cases,
    solaire_cases,
    bedtech_cases,
    doctor_sleep_cases,
    rmbed_cases,
    fafacasa_cases,
    homelink_cases,
    softide_cases,
    keeson_layout_app_cases,
    members_mark_cases,
    gmcontrol_cases,
    flexispot_cases,
    bevmarks_cases,
    bedflex_cases,
    diamond_mattress_cases,
    gmmotors_302_cases,
    cheerssleep_cases,
    cheers_z_series_cases,
    nowsleep_cases,
    flexsteel_pulse_cases,
    ss_sleep_cases,
    innova_sleep_cases,
    hollywood_dreams_cases,
    pmt_cases,
    simmons_plus_cases,
    lacloud_pharaoh_cases,
    cnzxa_cases,
    relax_remote_cases,
    smart_air_bed_cases,
    intex_cases,
    smart_mattress_pro_cases,
    smartlife_cases,
    fangchuibo_cases,
    king_care_cases,
    sleepyq_cases,
    alya_cases,
    heka_cases,
    zleep_cases,
    sleepone_cases,
    axisdrive_cases,
    jerome_adjustable_cases,
    sleeptone_cases,
    mlily_remote_cases,
    avanti_cases,
    vitapur_cases,
    dream_motion_cases,
    dreamotion_108_cases,
    dream_comfort_cases,
    smart_bed_lea_cases,
    dream_relax_cases,
    avocado_2_cases,
    avocado_plus_cases,
    richmat_page_app_cases,
    idealbed_1_cases,
    richmat_remote_app_cases,
    richmat_brand_app_cases,
    wsilver_cases,
    dock_86_cases,
    ormatek_smartbed_cases,
    casper_hush_cases,
    serta_motion_signature_cases,
    skye_cases,
    purple_powerbase_cases,
    keeson_cases,
    ergomotion_sync_cases,
    okin_coway_cases,
    adjustable_lumbar_cases,
    easyctrl_cases,
)


def cases() -> list[Case]:
    return [case for family in FAMILIES for case in family()]


async def unreached(case: Case) -> tuple[list[str], list[str]]:
    """The case's rows whose frame no entity, action or connection step writes.

    Also returns the operations that failed, which may explain a missing row.
    """
    drive = await entity_sends(
        case.scenario, case.layout, before=case.before,
        family_actions=case.family_actions,
    )
    sent = {send.payload for send in drive.sends}
    if case.family == "cnzxa":
        # Remove only the changing sequence/checksum header, retaining option and body.
        sent = {packet[7:] for packet in sent}
    if case.family in {"easyctrl", "relax_remote"}:
        sent = {packet[1:] for packet in sent}  # The serial counts on.
    if case.family == "sleepyq":
        # An encrypted command goes out in two parts.
        parts = [send.payload for send in drive.sends]
        sent |= {a + b for a, b in pairwise(parts) if a.startswith(b"\xaa\x10")}
    if case.family == "homelink":
        from scripts.wire_beds.homelink import command

        target = drive.controller.session.target
        sent = {
            action for packet in sent if (action := command(packet, target.key, target.address))
        }
    rows = case.rows(drive.controller) if callable(case.rows) else case.rows
    if case.family == "symphony":
        # A hold, a service call or the other side can send the same frame.
        writes = {(send.source, send.payload) for send in drive.sends}
        return sorted(label for label, frame in rows.items() if (label, frame) not in writes), drive.failures
    missing = sorted(
        label
        for label, frames in rows.items()
        if sent.isdisjoint(frames if isinstance(frames, tuple) else (frames,))
    )
    return missing, drive.failures


@pytest.mark.parametrize("case", cases(), ids=lambda case: case.id)
def test_every_table_row_reaches_the_wire(case: Case) -> None:
    missing, failures = asyncio.run(unreached(case))
    mode_failures = [failure for failure in failures if failure.startswith("massage_mode:")]
    assert not mode_failures, f"{case.id}: {', '.join(mode_failures)}"
    assert not missing, (
        f"{case.id}: no entity or action sends these rows the table gives this model: "
        f"{', '.join(missing)}. Operations that failed: {', '.join(failures) or 'none'}"
    )


@pytest.mark.parametrize(
    ("key", "route", "remote", "shortcuts", "motion"), SLEEP_ASSIST_PRO_CASES,
    ids=[f"{route}-{key}" for key, route, *_ in SLEEP_ASSIST_PRO_CASES],
)
async def test_sleep_assist_picker_reaches_each_models_controls(hass, key, route, remote, shortcuts, motion):
    await check_picker_reachability(hass, key, route, remote, shortcuts, motion)


def main() -> None:
    async def run() -> None:
        for case in cases():
            missing, _failures = await unreached(case)
            if missing:
                print(f"{case.id}\t{len(missing)}\t{' '.join(missing)}")

    asyncio.run(run())


if __name__ == "__main__":
    main()


@pytest.mark.parametrize(
    "variant", ["reverie", "rev", "rev_lumbar", "instant_base", "instant_base_pillow"]
)
def test_air_pedic_base_routes(variant: str) -> None:
    from custom_components.adjustable_bed.codec.comfort_air import pillow_setup
    from custom_components.adjustable_bed.profiles.air_pedic import (
        OCTETS,
        PILLOW,
        PROFILES,
        XOR,
        base_frame,
    )

    profile = PROFILES[variant]
    actions = XOR.keys() if variant == "reverie" else OCTETS.keys()
    drive = asyncio.run(entity_sends(scenario(f"air_pedic:{variant}")))
    reached = {(s.char, s.payload) for s in drive.sends}
    expected = {
        base_frame(profile, name, level)
        for name in actions
        if not name.startswith("lumbar_") or "lumbar" in profile.axes
        for level in (range(11) if name in {"massage_head", "massage_foot"} else [0])
    }
    if variant.startswith("instant_"):
        pillow = "pillow" in profile.axes
        expected |= {
            base_frame(profile, name) for name in (PILLOW if pillow else ["pillow_stop"])
        }
        expected.add(pillow_setup(pillow))
    assert not expected - reached
    assert not reached - expected


@pytest.mark.parametrize(
    "variant", ["anm2", "anm4", "ras", "comfort_anm2", "comfort_anm4", "comfort_ras"]
)
def test_air_pedic_mattress_routes(variant: str) -> None:
    from custom_components.adjustable_bed.codec import air_pedic as wire
    from custom_components.adjustable_bed.codec import comfort_air

    encode = comfort_air.anm if variant.startswith("comfort_") else wire.anm

    drive = asyncio.run(entity_sends(scenario(f"air_pedic:{variant}")))
    reached = {(s.char, s.payload) for s in drive.sends}
    if variant.endswith("ras"):
        assert wire.ras_stop() in reached
        for side in wire.SIDES:
            assert wire.ras_target(side, wire.Pressure(99, 99)) in reached
        return
    ports = int(variant[-1])
    for side in wire.SIDES:
        assert (wire.ANM_WRITE, encode(ports, wire.RESERVE, side)) in reached
        assert (wire.ANM_WRITE, encode(ports, wire.PRESSURE, side)) in reached
        assert {payload[2] for _,payload in reached if payload[7] == wire.SIDES[side]} >= (
            {1, 2} if ports == 2 else {3}
        )


@pytest.mark.parametrize("variant", ["reverie", "epitome", "body_motion", "lifted"])
def test_kingsdown_base_routes(variant: str) -> None:
    from tests import kingsdown_vectors as vectors

    drive = asyncio.run(entity_sends(scenario(f"kingsdown:{variant}")))
    frames = set(vectors.BASES[variant].values())
    if variant == "reverie":
        frames.update(vectors.HEAD_MASSAGE, vectors.FOOT_MASSAGE)
    assert {(s.char, s.payload) for s in drive.sends} == {
        (vectors.WRITE[variant], bytes.fromhex(frame)) for frame in frames
    }


def test_kingsdown_pump_routes() -> None:
    from tests import kingsdown_vectors as vectors

    def firmness_action(controller: Any) -> Iterator[Operation]:
        # The kingsdown_firmness action sets both zones of a side together.
        for side, target, _frame in vectors.PUMP:
            if isinstance(target, tuple):
                yield f"action:{side}={target}", functools.partial(controller.set_pressures, side, *target)

    drive = asyncio.run(entity_sends(scenario("kingsdown"), family_actions=firmness_action))
    assert not drive.failures
    reached = {s.payload for s in drive.sends if s.char == vectors.WRITE["pump"]}
    assert not {bytes.fromhex(frame) for *_, frame in vectors.PUMP} - reached
    # The four presets are entities of their own.
    presets = {s.payload[3] for s in drive.sends if s.source.startswith("select:") and s.payload[2] == 3}
    assert presets == {10, 24, 37, 50}


@pytest.mark.parametrize("sid", ["sofasis_home", "sofasis_home:single", "sofasis_home:older"])
def test_sofasis_routes(sid: str) -> None:
    """Forward, reverse and STOP reach every unit the main unit lists, and nothing else is sent."""
    from scripts.wire_beds.sofasis import COMMAND, MAIN, motors

    setup = scenario(sid)
    drive = asyncio.run(entity_sends(setup))
    reached = set()
    for send in drive.sends:
        assert send.char == COMMAND
        frame = json.loads(send.payload)
        del frame["id"]
        # A run time only bounds the same movement.
        frame.pop("dur", None)
        reached.add(json.dumps(frame))
    expected = {'{"op": "GET_LIST"}'} | {
        json.dumps({"t": "MASTER", "ch": "MOTOR1", "act": act} if unit.mac == MAIN
                   else {"t": "NODE", "ch": "MOTOR1", "act": act, "mac": unit.mac})
        for unit in motors(setup.receiver_options["units"]) for act in ("FWD", "REV", "STOP")
    }
    assert reached == expected


def test_suta_current_panel_routes() -> None:
    """Every released text route has a Home Assistant operation in both captures."""
    from scripts import wire_contract, wire_inputs, wire_store
    from tests.suta_32337_vectors import LOCK_KEYS, STANDARD_BUTTONS, TEXT_CLICKS

    setup = wire_inputs.load_inputs("suta")
    snapshot = wire_store.load(family="suta")
    panels = json.loads((FIXTURES / "suta/current_receiver.json").read_text())
    click_panels = set()
    covered = set()
    for sid, configured in setup.scenarios.items():
        if not (panel := configured.receiver_options.get("current_panel")):
            continue
        covered.add(panel)
        for instant in (0, 1):
            case = snapshot["scenarios"][sid]
            trace = wire_contract.timeline(case, snapshot["chars"], instant)
            frames = {
                op.payload[:-2].decode()
                for op in trace.operations
                if type(op.kind) is bool and op.payload.isascii() and op.payload.endswith(b"\r\n")
            }
            missing = [
                key for key, (stem, suffixes) in panels[panel].items()
                if not any(frame.startswith(stem) if suffixes else frame == stem for frame in frames)
            ]
            assert not missing, f"{sid} at instant {instant}: {missing}"
            model = panel.removeprefix("MattressController").removesuffix("Fragment")
            for key, frame, offsets, models in TEXT_CLICKS:
                if model not in models.split():
                    continue
                click_panels.add(model)
                if key in LOCK_KEYS:
                    phase = "switch:suta_lock=" + ("on" if LOCK_KEYS[key] else "off")
                elif key.startswith("mode_both_m"):
                    phase = f"memory_recall_{key[-1]}"
                elif key in STANDARD_BUTTONS:
                    phase = STANDARD_BUTTONS[key]
                else:
                    phase = f"button:suta_{key}"
                overlay = case["info"]["second"]["commands"] if instant else {}
                start = overlay.get(phase, case["commands"][phase])["at_ms"]
                calls = [(op.at_ms - start, op.payload) for op in trace.operations
                         if op.command == phase and type(op.kind) is bool]
                assert calls == [(offset, frame) for offset in offsets], (sid, instant, phase)
    assert set(panels) - covered == {"MattressControllerDrawerFragment"}
    assert click_panels == {model for _, _, _, models in TEXT_CLICKS for model in models.split()}


@pytest.mark.parametrize(
    ("sid", "expected_keys"),
    [
        (
            "suta_intretech",
            {
                0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
                0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x15,
            },
        ),
        (
            "suta_intretech:500i",
            {
                0x03, 0x04, 0x07, 0x08,
                0x0C, 0x0D, 0x12, 0x14, 0x15, 0x1A, 0x20, 0x21, 0x22, 0x23, 0x24,
            },
        ),
        (
            "suta_intretech:legacy_900i",
            {
                0x000001, 0x000002, 0x000004, 0x000008, 0x000010, 0x000020, 0x000040, 0x000080,
                0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000, 0x004000,
                0x008000, 0x010000, 0x020000, 0x040000, 0x200000, 0x000000,
            },
        ),
        (
            "suta_intretech:legacy_500i",
            {
                0x000004, 0x000008, 0x000040, 0x000080,
                0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000,
                0x008000, 0x020000, 0x100000, 0x200000, 0x400000, 0x000000,
            },
        ),
    ],
)
def test_suta_intretech_routes(sid: str, expected_keys: set[int]) -> None:
    """Every key in a SUTA (Intretech) model layout reaches the wire in its full snapshot."""
    from scripts import wire_contract, wire_store

    snapshot = wire_store.load(family="suta_intretech")
    trace = wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], 0)
    payloads = [op.payload for op in trace.operations if op.kind != "notify"]
    if ":legacy_" in sid:
        reached = {(p[2] << 16) | (p[3] << 8) | p[4] for p in payloads if len(p) == 5 and p[0] == 0x01}
    else:
        reached = {p[4] for p in payloads if len(p) >= 8 and p[0] == 0xAF and p[3] == 0x22 and p[5] == 0x02}
    assert not expected_keys - reached, f"{sid} missing keys: {sorted(hex(k) for k in expected_keys - reached)}"


@pytest.mark.parametrize(
    ("model", "intretech", "expected_motors", "expected_keys"),
    [
        (
            "suta_200i",
            True,
            ("back", "legs"),
            {0x03, 0x04, 0x07, 0x08, 0x0C, 0x0D, 0x15},
        ),
        (
            "suta_800l",
            True,
            ("back", "lumbar", "legs"),
            {
                0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
                0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x15,
            },
        ),
        (
            "suta_800h",
            True,
            ("head", "back", "legs"),
            {
                0x01, 0x02, 0x03, 0x04, 0x07, 0x08,
                0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x15,
            },
        ),
        (
            "suta_200i",
            False,
            ("back", "legs"),
            {0x000004, 0x000008, 0x000040, 0x000080, 0x000800, 0x001000, 0x200000, 0x000000},
        ),
        (
            "suta_800l",
            False,
            ("head", "back", "lumbar", "legs"),
            {
                0x000001, 0x000002, 0x000004, 0x000008, 0x000010, 0x000020, 0x000040, 0x000080,
                0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000, 0x004000,
                0x008000, 0x010000, 0x020000, 0x040000, 0x200000, 0x000000,
            },
        ),
        (
            "suta_800h",
            False,
            ("head", "back", "lumbar", "legs"),
            {
                0x000001, 0x000002, 0x000004, 0x000008, 0x000010, 0x000020, 0x000040, 0x000080,
                0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000, 0x004000,
                0x008000, 0x010000, 0x020000, 0x040000, 0x200000, 0x000000,
            },
        ),
    ],
)
def test_suta_intretech_remaining_layouts_reachability(
    model: str,
    intretech: bool,
    expected_motors: tuple[str, ...],
    expected_keys: set[int],
) -> None:
    """Verify 200i, 800l and 800h expose only their layout controls and reach every layout key."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from bleak.backends.characteristic import BleakGATTCharacteristic

    from custom_components.adjustable_bed.beds.suta_intretech.controller import (
        SutaIntretechController,
    )
    from custom_components.adjustable_bed.codec import suta_intretech as wire
    from custom_components.adjustable_bed.profiles import suta_intretech as app

    async def exercise() -> tuple[SutaIntretechController, set[int]]:
        address = "A4:0D:BC:22:33:44" if intretech else "AA:BB:CC:22:33:44"
        layout = app.resolve_layout(model, None, intretech=intretech)

        writer = MagicMock(spec=BleakGATTCharacteristic)
        writer.uuid = wire.WRITE_CHAR_UUID
        writer.handle = 12
        writer.properties = ["write", "write-without-response"]
        notifier = MagicMock(spec=BleakGATTCharacteristic)
        notifier.uuid = wire.NOTIFY_CHAR_UUID
        notifier.handle = 14
        notifier.properties = ["notify"]
        service = MagicMock()
        service.uuid = wire.SERVICE_UUID
        service.characteristics = [writer, notifier]
        service.get_characteristic.side_effect = lambda u: (
            writer if u.lower() == wire.WRITE_CHAR_UUID else notifier if u.lower() == wire.NOTIFY_CHAR_UUID else None
        )

        sent: list[bytes] = []

        class _Client:
            is_connected = True
            services = [service]

            async def start_notify(self, _char, _cb) -> None:
                pass

            async def write_gatt_char(self, _char, data: bytes, response: bool = False) -> None:
                del response
                sent.append(bytes(data))

        coordinator = MagicMock()
        coordinator.hass = SimpleNamespace(data={})
        coordinator.address = address
        coordinator.client = _Client()
        coordinator.connection_generation = 1
        coordinator.cancel_command = asyncio.Event()
        coordinator.disable_angle_sensing = not intretech
        coordinator.motor_pulse_count = 1
        coordinator.motor_pulse_delay_ms = 120
        coordinator.entry = MagicMock()
        coordinator.entry.data = {}
        coordinator.controller_state = {}

        ctrl = SutaIntretechController(
            coordinator,
            layout=layout,
            intretech=intretech,
            capability_snapshot={"bed_count": 2, "fw_minor": 22} if intretech else None,
        )
        await ctrl.start_notify()
        assert ctrl._link is not None
        ctrl._link.ready = True

        # Exercise every exposed control on this layout (zero-sleep hold to stay fast).
        original_pace = app.MIN_INTER_FRAME_MS
        app.MIN_INTER_FRAME_MS = 0
        try:
            for control in ctrl.held_control_options:
                await ctrl.hold_control(control, 1)
            await ctrl.preset_flat()
            await ctrl.preset_zero_g()
            await ctrl.program_zero_g_confirmed()
            for slot in range(1, ctrl.memory_slot_count + 1):
                await ctrl.preset_memory(slot)
                await ctrl.program_memory_confirmed(slot)
            if ctrl.supports_massage:
                await ctrl.massage_head_toggle()
                await ctrl.massage_foot_toggle()
                if ctrl.supports_massage_mode_step_control:
                    await ctrl.massage_mode_step()
                await ctrl.massage_timer_step()
            if ctrl.supports_light_toggle_control:
                await ctrl.lights_toggle()
        finally:
            app.MIN_INTER_FRAME_MS = original_pace

        if intretech:
            keys = {p[4] for p in sent if len(p) >= 8 and p[0] == 0xAF and p[3] == 0x22 and p[5] == 0x02}
        else:
            keys = {(p[2] << 16) | (p[3] << 8) | p[4] for p in sent if len(p) == 5 and p[0] == 0x01}
        return ctrl, keys

    ctrl, reached = asyncio.run(exercise())
    assert tuple(spec.key for spec in ctrl.motor_control_specs) == expected_motors
    assert ctrl.has_lumbar_support is ("lumbar" in expected_motors)
    assert [spec.position_key for spec in ctrl.position_number_specs] == (
        ([axis for axis in ("head", "back", "legs") if axis in expected_motors]) if intretech else []
    )
    assert ctrl.memory_slot_count == (0 if model == "suta_200i" else 2)
    assert ctrl.supports_massage is (model != "suta_200i")
    assert ctrl.supports_light_toggle_control is (model != "suta_200i")
    assert ctrl.supports_automatic_light is (intretech and model in ("suta_800l", "suta_800h"))
    assert reached == expected_keys, (
        f"{model} (intretech={intretech}) keys mismatch: "
        f"missing={sorted(hex(k) for k in expected_keys - reached)}, "
        f"extra={sorted(hex(k) for k in reached - expected_keys)}"
    )


@pytest.mark.parametrize("model_key", ["ceily", "wally"])
@pytest.mark.parametrize("v2", [False, True])
def test_stagehands_routes_reach_every_model_command(model_key: str, v2: bool) -> None:
    """Every Stagehands Ceily and Wally control reaches the wire on both P1 and P2."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.adjustable_bed.beds.stagehands.controller import StagehandsController
    from custom_components.adjustable_bed.codec import stagehands as wire
    from custom_components.adjustable_bed.profiles import stagehands as app

    model = app.MODELS[model_key]

    def _char(uuid: str, props: list[str]) -> MagicMock:
        c = MagicMock()
        c.uuid = uuid
        c.properties = props
        c.handle = 1
        return c

    def _svc(uuid: str, chars: list[MagicMock]) -> MagicMock:
        s = MagicMock()
        s.uuid = uuid
        s.characteristics = chars
        s.get_characteristic.side_effect = lambda u: next(
            (c for c in chars if c.uuid.lower() == u.lower()), None
        )
        return s

    async def exercise() -> tuple[StagehandsController, list[tuple[str, bytes]]]:
        sent: list[tuple[str, bytes]] = []
        services_list = [
            _svc(
                wire.LED_SERVICE,
                [_char(wire.LED_WRITE, ["write"]), _char(wire.LED_STATUS, ["read", "notify"])],
            ),
            _svc(wire.DEVICE_STATUS_SERVICE, [_char(wire.DEVICE_STATUS, ["read", "notify"])]),
            _svc(wire.EVENT_LOG_SERVICE, [_char(wire.EVENT_LOG_NOTIFY, ["notify"])]),
            _svc(wire.DIS_SERVICE, [_char(wire.DIS_SERIAL, ["read"]), _char(wire.DIS_FW_REV, ["read"])]),
        ]
        auth_chars = [_char(wire.USER_NAME_WRITE, ["write"]), _char(wire.USER_LIST_NOTIFY, ["notify"])]
        if v2:
            services_list.append(_svc(wire.UNIFIED_V2_SERVICE, [_char(wire.UNIFIED_V2_WRITE, ["write"])]))
            auth_chars.extend(
                [
                    _char(wire.AUTH_NONCE_READ, ["read"]),
                    _char(wire.AUTH_HMAC_WRITE, ["write"]),
                    _char(wire.AUTH_STATUS_READ, ["read"]),
                ]
            )
        else:
            services_list.append(_svc(wire.MOTOR_V1_SERVICE, [_char(wire.MOTOR_V1_WRITE, ["write"])]))
        services_list.append(_svc(wire.AUTH_USER_SERVICE, auth_chars))

        class _Services(list):
            def get_service(self, u: str) -> Any:
                return next((s for s in self if s.uuid.lower() == u.lower()), None)

        reads = {
            wire.DIS_FW_REV: b"v2.1.0-abc-p2",
            wire.DIS_SERIAL: b"CEILY-0001",
            wire.AUTH_NONCE_READ: bytes.fromhex("00112233445566778899aabbccddeeff"),
            wire.AUTH_STATUS_READ: b"\x01",
            wire.LED_STATUS: bytes([0, 40, 1, 1, 80, 1, 2, 60, 1, 3, 90, 1, 0]),
            wire.DEVICE_STATUS: bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100]),
        }

        class _Client:
            is_connected = True
            services = _Services(services_list)

            async def start_notify(self, _c: Any, _cb: Any) -> None:
                pass

            async def read_gatt_char(self, char: Any) -> bytes:
                return reads[char.uuid.lower()]

            async def write_gatt_char(self, char: Any, data: bytes, response: bool = False) -> None:
                del response
                sent.append((char.uuid.lower(), bytes(data)))

        coordinator = MagicMock()
        coordinator.hass = SimpleNamespace(data={})
        coordinator.address = "AA:BB:CC:DD:EE:01"
        coordinator.client = _Client()
        coordinator.connection_generation = 1
        coordinator.cancel_command = asyncio.Event()
        coordinator.entry = MagicMock()
        coordinator.entry.data = {}
        coordinator.controller_state = {}

        ctrl = StagehandsController(coordinator, model)
        session = SimpleNamespace(
            coordinator=coordinator,
            controller=ctrl,
            client=coordinator.client,
            generation=1,
            is_current=lambda: True,
            async_start_notify=ctrl.start_notify,
            async_read_positions=ctrl.read_positions,
            async_update_stored_capabilities=AsyncMock(),
            async_update_entry_data=AsyncMock(),
            notify_entity_discovery=lambda: None,
        )
        await ctrl.async_on_connect(session)  # type: ignore[arg-type]

        for spec in ctrl.motor_control_specs:
            await spec.open_fn(ctrl)
            await spec.close_fn(ctrl)
            await spec.stop_fn(ctrl)
        await ctrl.lights_off()
        await ctrl.lights_on()
        await ctrl.set_light_level(50)
        await ctrl.set_light_color((17, 34, 51))
        for sw in ctrl.controller_switch_specs:
            await sw.set_fn(ctrl, False)
            await sw.set_fn(ctrl, True)
        for num in ctrl.controller_number_specs:
            await num.set_fn(ctrl, 60)
        for sel in ctrl.controller_select_specs:
            for opt in sel.options:
                await sel.select_fn(ctrl, opt)
        for btn in ctrl.controller_button_specs:
            await btn.press_fn(ctrl)
        await ctrl.register_user("Alice")
        return ctrl, sent

    ctrl, sent = asyncio.run(exercise())
    assert [s.key for s in ctrl.motor_control_specs] == [model.cover_key]
    expected_switches = ["stagehands_main_light", "stagehands_mood_light"] + (
        ["stagehands_head_light"] if model.has_head_light else []
    )
    assert [s.key for s in ctrl.controller_switch_specs] == expected_switches
    expected_numbers = ["stagehands_main_light_brightness", "stagehands_mood_light_brightness"] + (
        ["stagehands_head_light_brightness"] if model.has_head_light else []
    )
    assert [s.key for s in ctrl.controller_number_specs] == expected_numbers

    motor_char = wire.UNIFIED_V2_WRITE if v2 else wire.MOTOR_V1_WRITE
    led_char = wire.UNIFIED_V2_WRITE if v2 else wire.LED_WRITE
    expected_frames: set[tuple[str, bytes]] = {
        (motor_char, wire.mux_motor(wire.MotorCommand.OPEN, v2=v2)),
        (motor_char, wire.mux_motor(wire.MotorCommand.CLOSE, v2=v2)),
        (motor_char, wire.mux_motor(wire.MotorCommand.STOP, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.ALL, False, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.ALL, True, v2=v2)),
        (led_char, wire.led_brightness(wire.LightChannel.ALL, 50, v2=v2)),
        (led_char, wire.led_mood_rgb(17, 34, 51, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.DIRECT, False, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.DIRECT, True, v2=v2)),
        (led_char, wire.led_brightness(wire.LightChannel.DIRECT, 60, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.MOOD, False, v2=v2)),
        (led_char, wire.led_power(wire.LightChannel.MOOD, True, v2=v2)),
        (led_char, wire.led_brightness(wire.LightChannel.MOOD, 60, v2=v2)),
        (led_char, wire.led_mood_preset(wire.MoodPreset.WHITE, v2=v2)),
        (led_char, wire.led_mood_preset(wire.MoodPreset.WARM, v2=v2)),
        (wire.USER_NAME_WRITE, b"Alice"),
    }
    if model.has_head_light:
        expected_frames.update(
            {
                (led_char, wire.led_power(wire.LightChannel.HEAD, False, v2=v2)),
                (led_char, wire.led_power(wire.LightChannel.HEAD, True, v2=v2)),
                (led_char, wire.led_brightness(wire.LightChannel.HEAD, 60, v2=v2)),
            }
        )
    if v2:
        expected_frames.add(
            (
                wire.AUTH_HMAC_WRITE,
                wire.auth_hmac("CEILY-0001", bytes.fromhex("00112233445566778899aabbccddeeff")),
            )
        )
    assert expected_frames <= set(sent), f"Missing frames: {expected_frames - set(sent)}"


@pytest.mark.parametrize("instant", (0, 1))
def test_adjustable_bed_layouts_reach_every_current_literal(instant: int) -> None:
    from scripts import wire_contract, wire_store

    vectors = Path(__file__).parent / "fixtures" / "adjustable_bed_43_vectors.tsv"
    snapshot = wire_store.load(family="adjustable_lumbar")
    scenarios = snapshot["scenarios"]
    surfaces = {
        ("25_42_02", "legacy"): ("adjustable_bed_star",),
        ("25_42_02", "normal"): ("p1_normal",),
        ("25_42_02", "normalBaseMotor"): ("p1_base",),
        ("25_42_02", "normalTwoMotor"): ("p1_massage",),
        ("25_42_02", "split"): ("p1_split",),
        ("35_22_01", "legacy"): ("adjustable_bed_star_5a",),
        ("35_22_01", "normal"): ("p2_normal",),
        ("35_22_01", "normalBaseMotor"): ("p2_base",),
        ("35_22_01", "normalTwoMotor"): ("p2_massage",),
        ("35_22_01", "split"): ("p2_split", "p2_split_right"),
        ("36_33_04a", "legacy"): ("adjustable_bed_okin",),
    }
    observed = {}
    for surface, variants in surfaces.items():
        frames = set()
        for variant in variants:
            entry = scenarios[f"adjustable_bed:{variant}"]
            wire_store.require_full(entry, snapshot)
            operations, _, _ = wire_contract.timeline(entry, snapshot["chars"], instant)
            frames.update(op.payload.hex() for op in operations if type(op.kind) is bool)
        observed[surface] = frames

    missing = []
    for row in vectors.read_text().splitlines():
        table, action, layout, side, frame = row.split("\t")
        if frame not in observed[table, layout]:
            missing.append((table, action, layout, side, frame))
    assert missing == []


@pytest.mark.parametrize(("profile", "version", "zones", "traction"), [
    ("mindcloud", 1, (0, 1), False),
    ("mindcloud", 2, (0, 1, 2, 3), False),
    ("mindcloud", 3, (0, 1), True),
    ("mindcloud", 6, (0, 1, 2, 3), False),
    ("mindcloud", 31, (0, 1), False),
    ("mindcloud", 32, (0, 1, 2, 3), False),
    ("mindcloud", 33, (0, 1), True),
    ("mindcloud", 36, (), False),
    ("mindcloud", 37, (), False),
    ("mindcloud", 38, (), False),
    ("mindcloud", 39, (), False),
    ("cisleep", 1, (0, 1), False),
    ("cisleep", 2, (0, 1, 2, 3), False),
    ("cisleep", 3, (0, 1), True),
])
async def test_yzm_p1_product_firmness_and_traction(launch, profile, version, zones, traction):
    home = await launch(profile, "split", f"YZM_{version:02}")
    initial = (10, 20, 30, 40)
    suffix = "1412" if profile == "mindcloud" else ""
    for zone in range(4):
        assert (("number", f"yzm_firmness_{zone}") in home.entities) == (zone in zones)
        if zone in zones:
            home.push(general_status(initial), waist_status(initial))
            levels = list(initial)
            levels[zone] = 35
            assert await home.number(f"yzm_firmness_{zone}", 34) == [
                "AA08C5" + bytes(levels).hex().upper() + suffix
            ]
            home.settle_targets()
    for side, on, off in (("left", "1400", "0A00"), ("right", "0014", "000A")):
        key = f"yzm_traction_{side}"
        assert (("switch", key) in home.entities) == traction
        if traction:
            assert await home.switch(key, True) == ["0706170000" + on + suffix]
            assert await home.switch(key, False) == ["0706170000" + off + suffix]


@pytest.mark.parametrize("layout", ["mirrored", "shared_foot", "split"])
@pytest.mark.parametrize(("profile", "tv"), [("mindcloud", "AA0AC70306140A1412"), ("cisleep", "AA0AC703060A001412")])
async def test_yzm_p1_scoped_preset_routes(launch, layout, profile, tv):
    home = await launch(profile, layout)
    for preset, scope, packet in (
        ("sleep", "all", "AA0AC7000000001412"),
        ("get_up", "all", "AA0AC7110011001412"),
        ("relax", "all", "AA0AC70A0A0A0A1412"),
        ("tv", "right", tv),
        ("reading", "left", "AA0AC71106090C1412"),
    ):
        home.push(lift_status(cisleep=profile == "cisleep"))
        assert await home.action("yzm_p1_lift", action=preset, scope=scope) == [packet]
        home.settle_targets()


@pytest.mark.parametrize(("route", "layout"), [
    (route, layout)
    for route in ("yunzhimian", "ldfy", "ecbed_order", "okin")
    for layout in ("mirrored", "shared_foot", "split")
    if layout != "split" or route == "yunzhimian"
])
async def test_yzm_direct_layout_buttons_and_sliders(launch, route, layout, monkeypatch):
    """Exercise every side and preset through the entities the chosen layout installs."""
    from custom_components.adjustable_bed.profiles import yzm_p1
    from tests.test_yzm_direct import E_STOP, O_SERVICE, PRESETS, open_bed

    monkeypatch.setattr(yzm_p1, "INDEXED_DELAY", 0)
    home = await open_bed(launch, O_SERVICE if route == "okin" else route, layout)
    home.push(lift_status((0, 0, 0, 0)))
    names = ("both",) if layout == "mirrored" else ("left", "right")
    indexed = {
        "both": ("2003", "2103", "1101", "2303", "2203", "2403"),
        "left": ("2803", "2903", "2D03", "2B03", "2A03", "2C03"),
        "right": ("3003", "3103", "3503", "3303", "3203", "3403"),
    }
    count = 1
    prefix = "090818" if route == "okin" else "AA0AC7"
    tail = "1412" if route == "yunzhimian" else "1414"
    left = right = 0
    for side in names:
        for i, (head, foot) in enumerate(((5, 0), (0, 20), (0, 0), (20, 20), (10, 20), (20, 0))):
            key = "yzm_" + PRESETS[i] + ("_right" if side == "right" else "")
            if side == "both" and PRESETS[i] == "flat":
                key = "preset_flat"
            writes = await home.button(key)
            if route == "ecbed_order":
                assert writes == [f"{count:02X}{E_STOP}", f"{count+1:02X}01{indexed[side][i]}00000000"]
                count += 2
                continue
            if side != "right":
                left = head
            if side != "left":
                right = head
            assert writes == [f"{prefix}{left:02X}{foot:02X}{right:02X}{foot:02X}{tail}"]
    levels = [left, 0, right, 0]
    axes = {"mirrored": 2, "shared_foot": 3, "split": 4}[layout]
    for axis in range(axes):
        writes = await home.number(f"yzm_lift_{axis}", 10)
        if route == "ecbed_order":
            motor = ("03", "07", "0B")[axis]
            assert writes == [f"{count:02X}{E_STOP}", f"{count+1:02X}01{motor}0126020000"]
            count += 2
        else:
            levels[axis] = 10
            if layout == "mirrored" or layout == "shared_foot" and axis == 1:
                levels[axis + 2] = 10
            assert writes == [prefix + bytes(levels).hex().upper() + tail]
