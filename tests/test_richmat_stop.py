"""Stop on beds with a Richmat box, whose ``6E`` only lets a key go.

``47``, "motor and massage all off", ends a position there. It is another key on a few
remotes, Flat on one, so Stop sends it only where the makers' own tables allow it.
Elsewhere a tap on a motor key ends the position.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from dataclasses import replace
from typing import Any, Final
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.base import (
    CONTROLLER_GESTURE_RELEASE,
    MOVEMENT_RELEASE,
)
from custom_components.adjustable_bed.beds.richmat.aminach_control import AminachControlController
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import richmat_stop
from custom_components.adjustable_bed.profiles.richmat_stop import stop_keys
from scripts import wire_inputs
from tests.entity_sends import layouts
from tests.hold_lease_wire import virtual_clock
from tests.richmat_key_tables import Key, keys
from tests.test_atlas_lift import service, session_for
from tests.test_richmat_fans import APPS
from tests.test_shared_action_hardening import beds
from tests.test_stop_running_position import Bed, Once, bed, stop

# What the app tables call a key that ends every motor, and one that turns off a massage.
MOTORS_OFF: Final = {"MotorAndMassageAllOff", "STOP"}
MASSAGE_OFF: Final = {
    "MassageModeAllOff", "com_msg_off", "com_msg_first_off_old2", "k_msg1_off_old2",
    "massage_off", "ALL OFF",
}


FAKED: Final = ("bedtech_bed_control", "richmat_easy_rest")


def _name(key: Key) -> str:
    return key.name.removeprefix("deviceFunctionItem").removeprefix("@string/")


def test_47_is_no_other_key_on_any_remote_and_box_that_stop_sends_it_to() -> None:
    """On K6RN it is Flat: Stop would lay that bed down."""
    # Any app may send it, so any table can rule it out.
    names: dict[tuple[str, bool], set[str]] = defaultdict(set)
    holds = set()
    for key in keys():
        remote, code = key.remote[:4], key.code
        if code != richmat_stop.ALL_OFF:
            continue
        sent = stop_keys((code,), sends_all_off=True, remote=remote, one_byte=key.one_byte)
        if sent is None or not sent.all_off:
            continue
        if key.hold:
            holds.add((remote, key.one_byte))  # Named only by its short press.
        else:
            names[remote, key.one_byte].add(_name(key))
    assert len(names) > 60
    for (remote, one_byte), found in names.items():
        assert found <= MOTORS_OFF | MASSAGE_OFF, (remote, one_byte, found)
        # Where one table has it for the massage alone, another has to say that it ends motors.
        if "MassageModeAllOff" in found:
            assert (names[remote, False] | names[remote, True]) & MOTORS_OFF, (remote, found)
    assert holds <= names.keys()


def test_the_remotes_ruled_out_are_the_ones_the_tables_rule_out() -> None:
    other, ends, boxes = set(), set(), defaultdict(lambda: (set(), set()))
    for key in keys():
        remote, name = key.remote[:4], _name(key)
        if key.code == richmat_stop.ALL_OFF and not key.hold and not key.one_byte:
            if name in MOTORS_OFF:
                ends.add(remote)
            elif name not in MASSAGE_OFF or name == "MassageModeAllOff":
                other.add(remote)
        elif key.code == richmat_stop.ALL_OFF and name in MOTORS_OFF:
            ends.add(remote)
        if key.code and key.app != "lp_legacy":
            boxes[key.app, remote, key.name, key.hold][key.one_byte].add(key.code)
    assert ends == richmat_stop.ALL_OFF_KEYS
    # HTRM has its all-off key elsewhere, and PERM is in no table.
    assert other - ends == richmat_stop.WITHOUT_ALL_OFF - {"HTRM", "PERM"}
    own = {remote for (_, remote, *_), (new, old) in boxes.items() if new and old and new != old}
    assert own == richmat_stop.OWN_ONE_BYTE_CODES - {"GVRM"}  # Which only has older codes.


@pytest.mark.parametrize("name", APPS)
def test_no_app_sends_47_to_a_remote_that_rules_it_out(name: str) -> None:
    """Through the controller that setup builds, with a position running."""
    app = APPS[name]
    refused = {(remote, box) for remote in ("K6RN", "D7RM", "HTRM", "E9RM") for box in (0, 1)}
    refused |= {(remote, 1) for remote in ("ONRM", "THRM", "BERM")}

    async def frames(remote: str, box: int) -> list[int]:
        setup = app.setup(remote, box)
        if name == "richmat" and box:  # Its base entry is set to the newer box.
            setup = replace(setup, protocol_variant="nordic")
        layout = wire_inputs.effective_layout(setup, layouts()[setup.layout_id])
        # Easy Rest and BedTech Bed Control stay connected only on their fake bed.
        async with bed((setup, layout), model=name in FAKED) as made:
            side = made.controller._stopped_side
            made.controller._position_started(2 if side is None else side)
            return _codes(await made.sent(stop))

    for remote, box in sorted(refused):
        if remote in set(app.remotes):
            sent = asyncio.run(frames(remote, box))
            assert 0x47 not in sent and sent[-1] == 0x6E, (remote, app.links[box], sent)


# One recorded bed for each controller. With the frames of its Stop: beds whose app sends
# 47 to end a movement, at any time, and the ones that get a motor key, sent twice.
ALL_OFF: Final = {
    "47 6e": """
        aeroflex_bed:OTRM:n1 aminach_control avocado_2 dorsal enso2 galaxy:APRM garvee:p1
        gmcontrol:V6RM gmmotor:KBRN:right leggett_wilinke longlife mlily_classic okimiki
        purely_sleep richmat_app:A5RN richmat_classic_apps
        richmat_classic_apps:axisdrive:WLRM:w4 richmat_classic_apps:bedsmart:DHRM
        richmat_classic_apps:dreamlab2:APRM richmat_classic_apps:dynasty:U3RM
        richmat_classic_apps:fule:TWRM richmat_classic_apps:homezone:D9RM
        richmat_classic_apps:innova2:BRRM richmat_classic_apps:jerome2:DXRM:nordic
        richmat_classic_apps:lp2:APRM richmat_classic_apps:maxprime:DXRM:raw
        richmat_classic_apps:tss_remote:A9RM:n1 rmcontrol:HNRN:n1 smart_base svenson:bnrm
        xpbase
    """,
    "47 47 47 6e 6e 6e": """
        richmat_classic_apps:baseremote:BURM
    """,
    "47 47 6e 6e": """
        richmat_classic_apps:sleepfunction:DHRM
    """,
}
TAPPED: Final = {
    "35 35 6e": """
        aeroflex_bed:A3RM:n1 richmat_classic_apps:axisdrive:A3RM:n1
        richmat_classic_apps:ilift:A3RM:nordic sleepmor:MMRM:n1
    """,
    "24 24 6e": """
        ai_bed:qrrm atlas_lift avocado_plus awmotion bedflex bedtech:btx4 bedtech_classic
        bobpowerbase casper_base comfort_bed diamond_mattress doctor_sleep dorsal:roomi
        dr_oz:p1 dreamsense eshine fafacasa flexx_link flexx_motion gmcontrol:A2RM hjbed
        hush_base instant_comfort jerome_adjustable_base leggett_wilinke:lp_control
        likimio luniosmart luuna majestichome malouf_app:s755_secondary mlily0
        mlily_remote motionflex muuegm myside nordic_ergo nowsleep personal_comfort
        posh_lavish richmat:nordic richmat_nisco richmat_revive:auto_7irm richmat_thomas
        richmat_tx:model_3i rmbed ronco_motion saatva silksnow sonicsleep super_colchones
        sven svenson:d7rm thrivesleep
    """,
    "33 33 6e": """
        richmat_classic_apps:lp:GVRM:bare
    """,
    "34 34 6e": """
        enso2:twrm mlily_classic:6CRM:n1
    """,
    "24 24 00 6e": """
        gmmotors_302
    """,
    "6d 24 24 6e": """
        zero_g:02
    """,
    "29 29 6e": """
        bedtech:btx4fh
    """,
    "5e": """
        bedtech:bt6500
    """,
    "24 24 24 24 6e": """
        saatva:bt3000fh_split_top
    """,
    "6d 35 35 6e": """
        gmcontrol:BERM
    """,
}


# These sessions need the answers of their recorded fake bed.
MODELLED: Final = ("aeroflex_bed", "dr_oz", "gmcontrol", "richmat_classic_apps:lp:")


def _beds(table: dict[str, str]) -> list[Any]:
    return [
        pytest.param(scenario, frames, id=scenario)
        for frames, scenarios in table.items()
        for scenario in scenarios.split()
    ]


def _codes(frames: list[bytes]) -> list[int]:
    return [frame[3] if len(frame) == 5 and frame[1] == 1 else frame[0] for frame in frames]


async def _recall(made: Bed) -> list[int]:
    """Start a position with the first control that does, as a tap on it."""
    controller = made.controller
    specs = getattr(controller, "controller_button_specs", ())
    presets = ("flat", "zero", "snore", "recall", "position", "memory", "m1", "lounge", "tv")
    recalls = [
        lambda bed: bed.preset_flat(),
        lambda bed: bed.preset_memory(1),
        *(
            spec.press_fn
            for spec in specs
            if any(word in f"{spec.name} {spec.key}".lower() for word in presets)
            and not spec.requires_confirmation
        ),
    ]
    for recall in recalls:
        controller._coordinator.cancel_command.clear()
        try:
            sent = await made.sent(recall)
        except Exception:  # noqa: BLE001, S112 - this remote has no such preset
            continue
        if controller._coordinator.position_started_at is not None:
            return _codes(sent)
    raise AssertionError("This remote starts no position")


@pytest.mark.parametrize(("scenario", "expected"), _beds(ALL_OFF))
async def test_stop_presses_all_off_and_lets_it_go(scenario: str, expected: str) -> None:
    wanted = [int(code, 16) for code in expected.split()]
    pressed = wanted.count(0x47)
    async with bed(scenario, model=scenario.startswith(MODELLED)) as made:
        # At any time: it also ends what a wall remote started.
        assert _codes(await made.sent(stop)) == wanted
        times = [at for at, _uuid, kind, _data in made.recorder.events if kind != "notify"]
        assert times[pressed] - times[pressed - 1] >= 0.1
        # The recall itself, the card's Release and the end of a timed move do not.
        assert 0x47 not in await _recall(made)
        for releases in (CONTROLLER_GESTURE_RELEASE, MOVEMENT_RELEASE):
            token = releases.set(True)
            try:
                assert 0x47 not in _codes(await made.sent(stop))
            finally:
                releases.reset(token)
        # A refused key does not hold its release back.
        made.refused = set((await made.sent(stop))[:pressed])
        with pytest.raises((BleakError, BedNotConnectedError)):
            await made.sent(stop)
        assert _codes([made.recorder.events[-1][3]]) == [0x6E]


@pytest.mark.parametrize(("scenario", "expected"), _beds(TAPPED))
async def test_stop_ends_a_position_with_a_motor_key(scenario: str, expected: str) -> None:
    wanted = [int(code, 16) for code in expected.split()]
    async with bed(scenario, model=scenario.startswith(MODELLED)) as made:
        # A bed standing still gets no nudge.
        idle = _codes(await made.sent(stop))
        assert set(idle) <= {0x6E, 0}
        tap = next(code for code in wanted if code != 0x6D)  # Some screens wake the box first.
        assert tap not in await _recall(made)
        # The key goes first, and nothing confirms it, so a second Stop taps again.
        for _ in range(2):
            assert _codes(await made.sent(stop)) == wanted
        await asyncio.sleep(46)
        assert _codes(await made.sent(stop)) == idle


@pytest.mark.parametrize(("delay", "taps"), [(0, 2), (46, 1)])
async def test_a_last_second_stop_only_drops_a_stalled_repeat(delay: int, taps: int) -> None:
    async with bed("eshine") as made:
        await _recall(made)
        controller = made.controller
        repeat = controller._repeat_stop_key

        async def delayed(code: int) -> None:
            await asyncio.sleep(delay)
            await repeat(code)

        controller._repeat_stop_key = delayed
        started = max(controller._coordinator.position_sides.values())
        await asyncio.sleep(started + 44.99 - asyncio.get_running_loop().time())
        assert _codes(await made.sent(stop)) == [0x24] * taps + [0x6E]


async def test_a_key_on_one_side_leaves_the_other_side_running() -> None:
    """Both sides of this bed share one link."""
    async with bed("hjbed") as made:
        controller = made.controller

        async def on(side: str, step: Any) -> list[int]:
            controller._coordinator.cancel_command.clear()
            with controller.side_scope(side):
                return _codes(await made.sent(step))

        assert 0x31 in await on("left", lambda c: c.preset_flat())
        await on("right", lambda c: c.move_back_up())
        assert await on("left", stop) == [0x24, 0x24, 0x6E]
        # The right side has no position, so its Stop does not move it.
        assert await on("right", stop) == [0x6E]
        await on("left", lambda c: c.move_back_up())
        assert await on("left", stop) == [0x6E]

        # A Stop for both sides moves only the one that runs, and lets both keys go.
        await on("left", lambda c: c.preset_flat())
        controller._coordinator.cancel_command.clear()
        with controller.side_scope("both"):
            sent = await made.sent(stop)
        assert [(frame[2], frame[3]) for frame in sent] == [
            (0, 0x24), (0, 0x24), (0, 0x6E), (1, 0x6E),
        ]


async def test_each_side_has_its_own_time() -> None:
    async with bed("hjbed") as made:
        controller = made.controller

        async def on(side: str, step: Any) -> list[tuple[int, int]]:
            controller._coordinator.cancel_command.clear()
            with controller.side_scope(side):
                return [(frame[2], frame[3]) for frame in await made.sent(step)]

        both = [(0, 0x24), (1, 0x24)] * 2 + [(0, 0x6E), (1, 0x6E)]
        for side in ("left", "right"):
            await on(side, lambda c: c.preset_flat())
        assert await on("both", stop) == both
        # The left motor key ends the left position, not the right one.
        await on("left", lambda c: c.move_back_up())
        assert await on("left", stop) == [(0, 0x6E)]
        assert await on("right", stop) == [(1, 0x24), (1, 0x24), (1, 0x6E)]
        await asyncio.sleep(40)
        await on("left", lambda c: c.preset_flat())
        await asyncio.sleep(10)
        assert await on("right", stop) == [(1, 0x6E)]


async def test_a_refused_motor_key_is_pressed_again() -> None:
    async with bed("hjbed") as made:
        await _recall(made)
        made.refused = Once({(await made.sent(stop))[0]})
        with pytest.raises((BleakError, BedNotConnectedError)):
            await made.sent(stop)
        assert _codes([event[3] for event in made.recorder.events]) == [0x24, 0x6E]


@pytest.mark.parametrize(
    "scenario", ["hjbed", "bedtech:btx4", "malouf_app:s755_secondary", "richmat_classic_apps:baseremote:BURM"]
)
async def test_a_refused_release_is_sent_again_on_the_same_link(scenario: str) -> None:
    """No key may stay down, on any side that Stop pressed it."""
    async with bed(scenario) as made:
        await _recall(made)
        frames = await made.sent(stop)
        releases = [frame for frame in frames if _codes([frame]) == [0x6E]]
        assert releases
        made.refused = Once({releases[-1]})
        again = await made.sent(stop)
        assert set(again) == set(frames)
        assert _codes(again[-1:]) == [0x6E]


async def test_a_remote_chosen_without_an_app_keeps_the_ordinary_keys() -> None:
    """GVRM's own keys on the older box are only known to the apps' routes."""
    async with bed("richmat:nordic", richmat_remote="GVRM") as made:
        assert await _recall(made) == [0x31]
        assert _codes(await made.sent(stop)) == [0x24, 0x24, 0x6E]


@pytest.mark.parametrize("scenario", ["bedtech:bt2000", "bedtech:bt3000fh"])
async def test_a_motor_key_ends_a_recalled_memory(scenario: str) -> None:
    async with bed(scenario) as made:
        await made.sent(lambda c: c.preset_memory(2))
        await made.sent(lambda c: c.move_head_down())
        assert not await made.sent(stop)


async def test_a_motor_key_ends_a_position_that_was_started_with_a_bare_byte() -> None:
    async with bed("dorsal:roomi") as made:
        [snore] = [s for s in made.controller.controller_button_specs if s.key == "roomi_snore_trigger"]
        assert await made.sent(snore.press_fn) == [b"\x46"]
        assert 0x24 in _codes(await made.sent(stop))
        await made.sent(lambda c: c.move_head_down())
        assert _codes(await made.sent(stop)) == [0x6E]


async def test_the_key_for_both_heads_ends_both_positions() -> None:
    async with bed("bedtech:bt3000fh") as made:
        controller = made.controller
        with controller.side_scope("right"):
            await made.sent(lambda c: c.preset_flat())
        controller._coordinator.cancel_command.clear()
        # The entry's own Stop moves only the head that runs.
        assert [(frame[2], frame[3]) for frame in await made.sent(stop)][:2] == [(1, 0x24)] * 2
        controller._coordinator.cancel_command.clear()
        with controller.side_scope("both"):
            assert 0x29 in _codes(await made.sent(lambda c: c.move_head_up()))
        with controller.side_scope("right"):
            assert 0x24 not in _codes(await made.sent(stop))


def test_gvrm_has_its_own_keys_on_the_older_box_in_every_app() -> None:
    async def frames(app: Any) -> list[int]:
        setup = app.setup("GVRM", 1)
        layout = wire_inputs.effective_layout(setup, layouts()[setup.layout_id])
        async with bed((setup, layout), model=app.name in FAKED) as made:
            await _recall(made)
            return _codes(await made.sent(stop))

    # A remote chosen without an app sends the ordinary keys.
    apps = [app for app in APPS.values() if "GVRM" in set(app.remotes) and app.name != "richmat"]
    assert len(apps) > 20
    sent = {app.name: asyncio.run(frames(app)) for app in apps}
    assert set(map(tuple, sent.values())) == {(0x31, 0x31, 0x6E)}, sent


@pytest.mark.parametrize(
    ("scenario", "select", "expected"),
    [
        ("bobpowerbase:elite_sh:w1", "goodvibe_side", [(0, 0x24), (0, 0x24), (0, 0x6E), (1, 0x6E)]),
        ("dreamsense:AFEG300-SH", "dreamsense_selected_side", [(0, 0x24), (0, 0x24), (0, 0x6E), (1, 0x6E)]),
        ("comfort_bed:w1", "comfort_bed_side", [(0, 0x24), (0, 0x24), (0, 0x6E), (1, 0x6E)]),
        (
            "richmat_app:7IRM:v1", "richmat_app_side",
            [(0, 0x47), (0, 0x6E), (1, 0x47), (1, 0x6E)],
        ),
        (
            "jerome_adjustable_base", "jerome_adjustable_base_side",
            [(0, 0x24), (0, 0x24), (0, 0x6E), (1, 0x6E)],
        ),
        (
            "purely_sleep:JNRN:w1", "purely_sleep_side",
            [(0, 0x47), (0, 0x6E), (1, 0x47), (1, 0x6E)],
        ),
        (
            "xpbase:FNRM:dreamsense:gatt:1", "dreamsense_selected_side",
            [(0, 0x47), (0, 0x6E), (1, 0x47), (1, 0x6E)],
        ),
    ],
)
async def test_the_beds_stop_follows_the_side_that_still_runs(
    scenario: str, select: str, expected: list[tuple[int, int]]
) -> None:
    """One entry with a side to choose: choosing the other one does not hide the first."""
    pressed = [code for side, code in expected if side == 0 and code != 0x6E]
    async with bed(scenario) as made:
        spec = next(s for s in made.controller.controller_select_specs if s.key == select)
        assert spec.local_select_fn is not None

        def choose(index: int) -> None:
            spec.local_select_fn(spec.options[index])

        choose(0)
        await _recall(made)
        choose(1)
        sent = await made.sent(stop)
        assert [(frame[2], frame[3]) for frame in sent] == expected
        # With a position on each side, it ends both.
        await _recall(made)
        sent = await made.sent(stop)
        assert [(frame[2], frame[3]) for frame in sent] == [
            (side, code) for side in (0, 1) for code in (*pressed, 0x6E)
        ]


async def _released_beds(made: Any, bed_type: str) -> list[tuple[Any, Any]]:
    """Two real Aminach Control beds whose sessions this collects, both out of reach."""
    sessions: list[tuple[Any, Any]] = []

    def connector(coordinator: Any) -> Any:
        async def connect(**kwargs: Any) -> bool:
            if coordinator.is_connected:
                return True
            assert await coordinator.fake_connect(**kwargs)
            client = coordinator.client
            client.services = [service("w1", "write")]
            client.write_gatt_char = AsyncMock()
            client.start_notify = client.stop_notify = AsyncMock()
            controller = coordinator._controller = AminachControlController(coordinator)
            await controller.async_on_connect(session_for(controller, client))
            client.write_gatt_char.reset_mock()
            sessions.append((coordinator, client))
            return True

        return connect

    for coordinator in made.items:
        coordinator._bed_type = bed_type
        coordinator._offline_controller = AminachControlController(coordinator)
        coordinator.async_connect.side_effect = connector(coordinator)
        coordinator.async_ensure_connected.side_effect = connector(coordinator)
    return sessions


def _sent(client: Any) -> list[int]:
    return _codes([call.args[1] for call in client.write_gatt_char.await_args_list])


@pytest.mark.parametrize("motor", [False, True], ids=["bed_stop", "cover_stop"])
@pytest.mark.parametrize("bed_type", ["aminach_control", "mlily_classic", "xpbase"])
@pytest.mark.parametrize("topology", ["concurrent", "sequential"])
async def test_a_pair_stops_a_position_on_the_sides_it_released(
    hass: Any, topology: str, bed_type: str, motor: bool
) -> None:
    """These beds keep an ordinary Stop to the link it was pressed on."""
    async with beds(hass, topology=topology, connected=False) as made:
        sessions = await _released_beds(made, bed_type)
        with virtual_clock():
            await made.pair.async_execute_controller_command(lambda c: c.preset_flat(), side="both")
            for coordinator in made.items:
                await coordinator.async_disconnect()
                assert not coordinator.is_connected
            started = len(sessions)
            if motor:
                await made.pair.async_stop_motor(
                    lambda c: c.move_back_stop(), "motor:back", side="both"
                )
            else:
                await made.pair.async_stop_command(side="both")
        assert {id(coordinator) for coordinator, _ in sessions[started:]} == {
            id(coordinator) for coordinator in made.items
        }
        assert all(_sent(client) == [0x47, 0x6E] for _, client in sessions[started:])


@pytest.mark.parametrize("motor", [False, True], ids=["bed_stop", "cover_stop"])
async def test_a_dropped_bed_is_reached_again_only_while_a_position_may_run(
    hass: Any, motor: bool
) -> None:
    async with beds(hass, 1, connected=False) as made:
        sessions = await _released_beds(made, "aminach_control")
        (coordinator,) = made.items

        async def stop_it() -> None:
            if motor:
                await coordinator.async_stop_motor(lambda c: c.move_back_stop(), "motor:back")
            else:
                await coordinator.async_stop_command()

        with virtual_clock():
            await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
            await coordinator.async_disconnect()
            await stop_it()
            assert _sent(sessions[-1][1]) == [0x47, 0x6E]
            await coordinator.async_disconnect()
            coordinator.position_started_at = None
            with pytest.raises(BedNotConnectedError):
                await stop_it()
        assert len(sessions) == 2


async def test_a_cover_stop_ends_a_position_whose_release_just_went_out(hass: Any) -> None:
    """The recall it interrupts has let its key go, which does not stop this bed."""
    async with beds(hass, 1, connected=False) as made:
        sessions = await _released_beds(made, "aminach_control")
        (coordinator,) = made.items
        await coordinator.async_connect()
        client = sessions[0][1]
        written, settle = asyncio.Event(), asyncio.Event()

        async def write(_char: Any, frame: bytes, **_kwargs: Any) -> None:
            if _codes([frame]) == [0x31]:
                written.set()
                await settle.wait()

        client.write_gatt_char.side_effect = write
        recall = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        )
        await written.wait()
        pending = asyncio.create_task(
            coordinator.async_stop_motor(lambda c: c.move_back_stop(), "motor:back")
        )
        await asyncio.sleep(0)
        settle.set()
        await asyncio.gather(recall, pending)
        assert _sent(client)[0] == 0x31 and _sent(client)[-2:] == [0x47, 0x6E]
