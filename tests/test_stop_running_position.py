"""Stop on beds whose positions run on by themselves after the release.

Each bed is the recorded one of its wire scenario, on virtual time.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from freezegun import freeze_time

from custom_components.adjustable_bed.beds.base import CONTROLLER_GESTURE_RELEASE
from custom_components.adjustable_bed.beds.easy_rest import EasyRestController
from custom_components.adjustable_bed.beds.okin_cb35 import OkinCB35Controller
from custom_components.adjustable_bed.beds.rize_aviada import RizeAviadaController
from custom_components.adjustable_bed.beds.sleepstar import SleepStarCommands
from custom_components.adjustable_bed.beds.sleeptone import SleeptoneController
from custom_components.adjustable_bed.beds.sleepys.app import SleepysEliteAppController
from custom_components.adjustable_bed.beds.starcode.star_elevate import StarElevateController
from custom_components.adjustable_bed.card import CARD_PRESETS
from custom_components.adjustable_bed.codec import (
    keeson,
    okin_5a,
    okin_nframe,
    silvermotion,
    smart_comfort,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedSideError
from custom_components.adjustable_bed.profiles.ifit import IFIT
from custom_components.adjustable_bed.profiles.silvermotion import COMMANDS as SILVERMOTION
from scripts import wire_inputs, wire_snapshot
from tests.hold_lease_wire import virtual_clock
from tests.test_shared_action_hardening import beds

type Step = Callable[[Any], Awaitable[None]]

STAR_STOP = okin_5a.command(0x0F)
STAR_INTERRUPT = okin_5a.command(0x1F)
STAR_HEAD_UP = okin_5a.command(0x00)
# How the app ends a section on its way to a number.
STAR_RESET = okin_5a.position_target(7, 0)
LIFT_INTERRUPT = okin_5a.command(0x4F)
WORD_STOP = okin_nframe.frame40(0)
WORD_HEAD_UP = okin_nframe.frame40(1)
BOX25_INTERRUPT = okin_nframe.position_target(7, 0)
LONG_STOP = okin_nframe.frame(0, 8)
LONG_HEAD_UP = okin_nframe.frame(1 << 32, 8)
CST_STOP = okin_nframe.frame96(0)
CST_HEAD_UP = okin_nframe.frame96(1)
MANUFACTURER = "00002a29"
STAR = {"maker": b"star"}


@dataclass
class Bed:
    controller: Any
    recorder: Any
    refused: set[bytes] = field(default_factory=set)
    """Frames whose writes fail."""

    async def sent(self, step: Step) -> list[bytes]:
        """Run one step and return the frames it wrote."""
        self.recorder.events.clear()
        await step(self.controller)
        await asyncio.sleep(1)
        return [
            data
            for _at, _uuid, kind, data in self.recorder.events
            if kind not in ("notify", "unnotify", "read", "pair")
        ]


class Once(set[bytes]):
    """Frames that fail the first time only."""

    def __contains__(self, frame: object) -> bool:
        failed = super().__contains__(frame)
        self -= {frame}
        return failed


@contextlib.asynccontextmanager
async def bed(
    recorded: str | tuple[Any, dict[str, Any]],
    *,
    maker: bytes = b"",
    model: bool = False,
    without_response: bool = False,
    **entry_data: Any,
) -> AsyncGenerator[Bed]:
    """``model`` uses the recording's fake bed, for a session that needs its answers."""
    scenario, layout = wire_inputs.case(recorded) if isinstance(recorded, str) else recorded
    if without_response:
        layout = {
            **layout,
            "properties": {
                char: ["write-without-response"] if "write" in props else props
                for char, props in layout["properties"].items()
            },
        }
    scenario = replace(scenario, entry_data={**scenario.entry_data, **entry_data})
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        clock = wire_snapshot.FakeClock(frozen)
        recorder = wire_snapshot.Recorder(clock)
        with (
            wire_snapshot.deterministic_process_state(scenario.bcrypt_salt, memory_store=False),
            wire_snapshot.virtual_time(clock),
        ):
            client: Any = wire_snapshot.FakeClient(recorder, layout, scenario.replies)
            if model:
                scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
            made = Bed(None, recorder)
            write, read = client.write_gatt_char, client.read_gatt_char

            async def writing(char: Any, data: bytes, *args: Any, **kwargs: Any) -> Any:
                if bytes(data) in made.refused:
                    raise BleakError("refused")
                return await write(char, data, *args, **kwargs)

            async def reading(char: Any, **kwargs: Any) -> bytes:
                if maker and MANUFACTURER in str(getattr(char, "uuid", char)).lower():
                    return maker
                return bytes(await read(char, **kwargs))

            client.write_gatt_char, client.read_gatt_char = writing, reading
            controller = made.controller = await wire_snapshot._build(scenario, client)
            await wire_snapshot._connect(controller, recorder, clock)
            await asyncio.sleep(1)
            await controller.stop_all()  # Some sessions wake with their first command.
            yield made
            made.refused = set()
            await controller.stop_notify()


async def flat(controller: Any) -> None:
    if isinstance(controller, SleepysEliteAppController):
        await controller._press_app_action("sleepys_app_preset_flat", "flatPosition")
    else:
        await controller.preset_flat()


async def stop(controller: Any) -> None:
    await controller.stop_all()


async def head_up(controller: Any) -> None:
    if isinstance(controller, SleepysEliteAppController):
        await controller.hold_control("headUp", 300)
        return
    specs = controller.motor_control_specs
    await (specs[0].open_fn(controller) if specs else controller.move_back_up())


CB37_RELEASE = bytes.fromhex("aa000001010400000000")
CB37_STOP = bytes.fromhex("aa0000010200")
CB37_QUERY_RELEASE = bytes.fromhex("2a000001010400000000")


@pytest.mark.parametrize(("scenario", "ordinary"), [
    ("doublesleep:p2", [CB37_RELEASE]),
    ("dauphin:p2", [CB37_RELEASE] * 2),
    ("dauphin:p2_duo", [CB37_RELEASE] * 2),
    ("banville:p2_4", [CB37_RELEASE] * 2),
    ("banville:p2_5", [CB37_RELEASE] * 2),
    ("banville:p2_unknown", [CB37_RELEASE] * 2),
    ("nowsleep:okin", [CB37_QUERY_RELEASE]),
    ("whale_sleep:smartbed_18", [CB37_QUERY_RELEASE]),
])
async def test_cb37_interrupts_on_explicit_stop_only(scenario: str, ordinary: list[bytes]) -> None:
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == [*ordinary, CB37_STOP]
        # A state query or a save in between holds no key down.
        made.controller._frame_submitted(bytes.fromhex("2a0000078100"))
        made.controller._frame_submitted(bytes.fromhex("aa000001050125"))
        release = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == []
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(release)

        recalled = await made.sent(flat)
        assert CB37_STOP not in recalled
        assert made.controller.reconnect_for_explicit_stop
        spec = made.controller.motor_control_specs[0]
        assert await made.sent(spec.stop_fn) == [*ordinary, CB37_STOP]
        assert (await made.sent(head_up))[-len(ordinary):] == ordinary
        # Even a failed neutral write leaves the interrupt attempt in place.
        made.refused = {ordinary[0]}
        with pytest.raises(BleakError):
            await made.sent(stop)
        assert made.recorder.events[-1][3] == CB37_STOP


async def test_the_sleepease_stop_button_stops_like_every_stop() -> None:
    async with bed("doublesleep:p2", model=True) as made:
        [button] = [
            spec for spec in made.controller.controller_button_specs if spec.key == "doublesleep_27"
        ]
        assert await made.sent(button.press_fn) == [CB37_RELEASE, CB37_STOP]


async def test_a_refused_sleepease_preset_sends_no_release_after_the_interrupt() -> None:
    async with bed("doublesleep:p2", model=True) as made:
        await made.sent(flat)
        made.refused = {CB37_RELEASE}
        with pytest.raises(BleakError):
            await made.sent(stop)
        made.refused = set()
        # Flat may still wait for its release, so nothing may send one now.
        made.controller.session.child_lock = True
        with pytest.raises(ValueError):
            await made.sent(flat)
        assert made.recorder.events == []


@pytest.mark.parametrize(("scenario", "idle", "tap", "release", "timing"), [
    ("smartrest", "e5fe160000000006", "e5fe160000000105", ["e5fe160000000006"], [200]),
    ("lowrider", "", "ab010101ba", ["ab0101c1ba"], [200]),
    ("power_bob_plus", "", "ab010101ba", ["ab0101c1ba"], [200]),
    ("kingtronic", "", "ab010101ba", ["ab0101c1ba", "ab0101c1ba"], [500, 1000]),
    ("suta_intretech:legacy_500i", "0100000000", "0100000040", ["0100000000"], [120]),
    ("suta_intretech:legacy_900i", "0100000000", "0100000040", ["0100000000"], [120]),
    ("zinus:b800_b900", "0100000000", "0100000040", ["0100000000"], [200]),
])
async def test_stop_presses_latched_direction_once(
    scenario: str, idle: str, tap: str, release: list[str], timing: list[int],
) -> None:
    async with bed(scenario, model=True) as made:
        idle_frames = [bytes.fromhex(idle)] if idle else []
        assert await made.sent(stop) == idle_frames
        await made.sent(flat)
        release_token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == idle_frames
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(release_token)
        frames = [bytes.fromhex(frame) for frame in (tap, *release)]
        assert await made.sent(stop) == frames
        at = [event[0] for event in made.recorder.events]
        delays = [round((when - at[0]) * 1000) for when in at[1:]]
        assert all(expected <= delay <= expected + 10 for delay, expected in zip(delays, timing, strict=True))

        await made.sent(head_up)
        assert await made.sent(stop) == idle_frames
        await made.sent(flat)
        await asyncio.sleep(45)
        assert await made.sent(stop) == idle_frames


@pytest.mark.parametrize("preset", ["preset_flat", "preset_memory", "zero_g"])
async def test_silvermotion_taps_back_up_and_releases_it(preset: str) -> None:
    back_up = silvermotion.encode(SILVERMOTION["back_up"], 10, 30)
    release = silvermotion.encode(SILVERMOTION["release"], 3, 30)

    async def recall(controller: Any) -> None:
        if preset == "zero_g":
            await controller.press(preset)
        elif preset == "preset_memory":
            await controller.preset_memory(1)
        else:
            await controller.preset_flat()

    async with bed("silvermotion", model=True) as made:
        assert b"".join(await made.sent(stop)) == release
        await made.sent(recall)
        assert b"".join(await made.sent(stop)) == back_up + release
        await made.sent(head_up)
        assert b"".join(await made.sent(stop)) == release


# Short position gestures that outlive their ordinary release.
@pytest.mark.parametrize(("scenario", "tap", "release", "interval"), [
    ("alya", "a55ade00002001", ("a55adf00002000",), 0.3),
    ("alya:dacheng_5", "05020000000101", ("05020000000001",), 0.3),
    ("mline", "05020000000100", ("05020000000000",), 0.2),
    ("mline:okin:two", "e6fe16010000000004", ("e6fe16000000000005",), 0.2),
    ("sinca_comfort", "05020000000100", ("05020000000000",), 0.2),
    ("sinca_comfort:okin:four", "e6fe16010000000004", ("e6fe16000000000005",), 0.2),
    ("nerum", "e6fe16010000000004", ("e6fe16000000000005",) * 2, 0.3),
    ("smart_sleep", "05020000000100", ("05020000000000",), 0.1),
    ("myisense", "e5fe160100000005", (), 0.15),
    ("konfurt", "e6fe16010000000004", ("e6fe16000000000005",) * 2, 0.3),
    ("movita", "e6fe16010000000004", ("e6fe16000000000005",), 0.3),
    ("enso", "e5fe160100000005", ("e5fe160000000006",), 0.1),
    ("dynasty_base_a", "e6fe16010000000004", ("e6fe16000000000005",) * 3, 0.1),
    ("dynasty_base_a:p2:40", "040200000001", ("040200000000",) * 3, 0.1),
    ("ormatek:okin15:new:ffe", "e6fe16010000000004", ("e6fe16000000000005",) * 2, 0.2),
    ("ormatek:okin24:lite:nordic", "05020000000100", ("05020000000000",) * 2, 0.2),
    ("jalon:p1", "e6fe16010000000004", ("e6fe16000000000005",) * 2, 0.3),
    ("jalon", "05020000000100", ("05020000000000",) * 2, 0.3),
    ("dunlopillo:d1", "e5fe160100000005", ("e5fe160000000006",), 0.1),
    ("comfortbase:madrid", "e6fe16010000000004", ("e6fe16000000000005",), 0.1),
    ("jd_jingzao", "04020000000100", ("04020000000000",), 0.1),
    ("smartbed:cb", "e6fe16010000000004", ("e6fe16000000000005",), 0.3),
    ("smartbed:cb24_ab_right", "050200000001bb", ("050200000000bb",), 0.3),
    ("ultramatic_smart_bed", "05020000000100", ("05020000000000",), 0.3),
    ("amada:a", "050200000001aa", ("050200000000aa",), 0.1),
    ("avanti_motion", "f1f1010101037e", ("f1f14e004e7e",), 0.1),
    ("avanti_motion:livposition_split", "f1f123020000257e", ("f1f14e004e7e",), 0.1),
    ("berun:v6", "e6fe16010000000004", ("e6fe16000000000005",), 0.2),
    ("berun:v7", "a55ade00002001", ("a55adf00002000",), 0.2),
    ("berun:v8", "05020000000100", ("05020000000000",), 0.2),
    ("berun:v9", "05020000000100", ("05020000000000",), 0.2),
    ("hugel", "e6fe16010000000004", ("e6fe16000000000005",), 0.3),
    ("kingkoil", "040200000001", (), 0.3),
    ("junasleep", "040200000001", (), 0.3),
    ("moodbase:15", "244b", ("2462",) * 5, 0.1),
    ("vivasleep:15", "244b", ("2462",) * 5, 0.1),
    ("hollywood_dreams:wrapped", "2423244b520d", ("24232462520d",) * 5, 0.1),
    ("keeson:adjustable_lite", "040200000001", (), 0.3),
    ("keeson:ergomotion_sync_rio_6", "040200000001", (), 0.3),
    ("keeson:restonic_a", "e5fe160100000005", ("e5fe160000000006",), 0.1),
    ("keeson:purple", "04020000000100", ("04020000000000",), 0.1),
    ("keeson:sleep_harmony", "040200000001f8", ("040200000000f9",), 0.3),
    (
        "jiecang_app:comfort_motion:standard_2:g1", "f1f1010101037e",
        ("f1f14e004e7e",), 0.1,
    ),
    (
        "jiecang_app:dreamask:standard_2:g1", "f1f1010101037e",
        ("f1f14e020000507e", "f1f14e020000507e"), 0.1,
    ),
    ("somos:e", "05020000000100", (), 0.3),
    ("yamada:p2", "05020000000100", ("05020000000000",), 0.3),
    ("symphony_sleep:400E:box2", "05020000000100", ("05020000000000",) * 3, 0.3),
    ("beyosa:rgb", "f1f1010101037e", ("f1f14e020000507e", "f1f14e020000507e"), 0.1),
    (
        "logicdata_app:phone:p2:middle:t1", "f1f101020000037e",
        ("f1f14e004e7e",), 0.1,
    ),
    ("dream_motion", "f1f1010101037e", ("f1f14e004e7e",), 0.1),
    ("dreamotion_smart", "f1f101020000037e", ("f1f14e020000507e",), 0.3),
    ("progressive_sleep", "f1f101020000037e", ("f1f127020000297e",), 0.2),
    ("duroflex_wave", "f1f1010101037e", ("f1f14e004e7e",), 0.1),
    (
        "neomotion:g2", "f1f1010101037e",
        ("f1f14e020000507e", "f1f14e020000507e"), 0.1,
    ),
    (
        "vitapur_risepro", "f1f1010101037e", ("f1f14e004e7e", "f1f14e020000507e"), 0.1,
    ),
    (
        "comfort_enhancement3:apex_1", "040200000001",
        ("040200000000", "040200000000"), 0.1,
    ),
    (
        "glideaway_motion", "e6fe16010000000004",
        ("e6fe16000000000005", "e6fe16000000000005"), 0.3,
    ),
    (
        "minamoto", "e6fe16010000000004",
        ("e6fe16000000000005", "e6fe16000000000005"), 0.3,
    ),
    (
        "meisemobell", "e6fe16010000000004",
        ("e6fe16000000000005", "e6fe16000000000005"), 0.3,
    ),
    ("n32_motion_bed", "05020000000500", ("05020000000000",), 0.2),
    ("shuda", "05020000000100", ("05020000000000",), 0.2),
    ("sleepys_box15", "e6fe16010000000004", ("e6fe16000000000005",), 0.1),
    ("sleepys_elite_app:box15", "e6fe16010000000004", ("e6fe16000000000005",), 0.1),
    (
        "simmons:ffe", "e6fe16010000000004",
        ("e6fe16000000000005", "e6fe16000000000005"), 0.3,
    ),
    ("restonic", "e6fe16010000000004", ("e6fe16000000000005",) * 2, 0.2),
    ("restonic:box1220:lombar", "a55ade00002001", ("a55adf00002000",) * 2, 0.2),
    ("restonic:box24:infinity", "05020000000100", ("05020000000000",) * 2, 0.2),
    ("dandy_home", "05020000004100", ("05020000000000",) * 3, 0.3),
    # Its manual: in "one touch" mode any other button stops the base.
    ("leggett_okin:prodigy2l_r0", "e5fe160000000105", ("e5fe160000000006",) * 4, 0.1),
    (
        "resident", "08020000000100000000",
        ("08020000000000000000", "08020000000000000000"), 0.3,
    ),
])
async def test_short_position_recall_stops_with_the_app_direction(
    scenario: str, tap: str, release: tuple[str, ...], interval: float,
) -> None:
    async with bed(scenario, model=True) as made:
        ordinary = [bytes.fromhex(frame) for frame in release]
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == [bytes.fromhex(tap)] * 2 + ordinary
        started, refreshed, *_ = (event for event in made.recorder.events if event[2] != "read")
        assert refreshed[0] - started[0] == pytest.approx(interval)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


@pytest.mark.parametrize(
    ("scenario", "left_tap", "right_zero", "both_zero"),
    [
        ("alya:dacheng_5", "05020000000101", "05020000000002", "05020000000000"),
        ("smartbed:cb24_ab", "050200000001aa", "050200000000bb", "05020000000000"),
        ("ultramatic_smart_bed", "05020000000101", "05020000000000", "05020000000000"),
    ],
)
async def test_first_section_stop_taps_only_the_side_with_a_recent_recall(
    scenario: str, left_tap: str, right_zero: str, both_zero: str,
) -> None:
    async with bed(scenario) as made:
        with made.controller.side_scope("left"):
            await made.sent(flat)
        with made.controller.side_scope("right"):
            assert await made.sent(stop) == [bytes.fromhex(right_zero)]
        with made.controller.side_scope("both"):
            assert await made.sent(stop) == [bytes.fromhex(left_tap)] * 2 + [bytes.fromhex(both_zero)]


async def test_prodigy_2l_tells_a_save_from_a_recall_and_stops_from_a_cover() -> None:
    head_up, release = bytes.fromhex("e5fe160000000105"), [bytes.fromhex("e5fe160000000006")] * 4
    async with bed("leggett_okin:prodigy2l_r0", model=True) as made:
        await made.sent(lambda c: c.program_memory(1))
        assert await made.sent(stop) == release
        for from_cover in (lambda c: c.move_back_stop(), lambda c: c.move_legs_stop()):
            await made.sent(lambda c: c.preset_memory(1))
            assert await made.sent(from_cover) == [head_up] * 2 + release
        await made.sent(lambda c: c.move_back_up())
        assert await made.sent(stop) == release


async def test_smartbed_cbnew_keeps_its_distinct_stop_after_recall() -> None:
    async with bed("smartbed:cb27new", model=True) as made:
        await made.sent(flat)
        assert await made.sent(stop) == [bytes.fromhex("aa0000010200")]


@pytest.mark.parametrize("key", ["vitapur_sleep", "vitapur_wake_up"])
async def test_vitapur_sleep_and_wake_stop_as_presets(key: str) -> None:
    async with bed("vitapur_risepro", model=True) as made:
        ordinary = await made.sent(stop)
        spec = next(spec for spec in made.controller.controller_button_specs if spec.key == key)
        await made.sent(spec.press_fn)
        assert await made.sent(stop) == [bytes.fromhex("f1f1010101037e")] * 2 + ordinary


@pytest.mark.parametrize("selector", [8, 9])
@pytest.mark.parametrize("preset", ["reading", "tv"])
async def test_symphony_hilo_p3_recall_uses_the_p2_motor_and_release(
    selector: int, preset: str,
) -> None:
    async with bed(f"symphony:20:{selector}", model=True) as made:
        ordinary = [bytes.fromhex("aa000001010400000000"), bytes.fromhex("aa0000010200")]
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == ordinary
        await made.sent(lambda c: c.recall(preset))
        assert await made.sent(stop) == [bytes.fromhex("aa000001010401000000")] + ordinary
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


@pytest.mark.parametrize("scenario", ["dauphin", "banville"])
async def test_box24_sends_the_distinct_stop_only_after_a_recall(scenario: str) -> None:
    async with bed(scenario, model=True) as made:
        ordinary = [WORD_STOP, WORD_STOP]
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == [bytes.fromhex("05020000000300"), *ordinary]
        started, released, *_ = made.recorder.events
        assert 0.1 <= released[0] - started[0] <= 0.11
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


async def test_titan_enso_stop_releases_the_key_after_two_presses() -> None:
    async with bed("titan_enso", model=True) as made:
        assert await made.sent(stop) == []
        await made.sent(flat)
        assert await made.sent(stop) == [
            bytes.fromhex("e5fe160100000005"),
            bytes.fromhex("e5fe160100000005"),
            bytes.fromhex("e5fe160000000006"),
        ]
        first, second, release = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        assert 0.1 <= release[0] - second[0] <= 0.11
        await made.sent(head_up)
        assert await made.sent(stop) == []


@pytest.mark.parametrize(
    ("scenario", "recall"),
    [
        ("konfurt", lambda c: c.preset_reading()),
        ("dunlopillo:d1", lambda c: c.hold_control("raised", 200)),
        ("dynasty_base_a", lambda c: c.hold_control("flat_zero_g", 200)),
        ("titan_enso", lambda c: c.preset_memory(1)),
        ("ormatek:okin15:new:ffe", lambda c: c.preset_lounge()),
    ],
)
async def test_stop_also_ends_the_positions_only_these_apps_have(
    scenario: str, recall: Step
) -> None:
    async with bed(scenario, model=True) as made:
        header = {} if scenario in ("dunlopillo:d1", "titan_enso") else {"header": 0xE6, "side": 0}
        key = keeson.frame(1, **header)
        assert key not in await made.sent(stop)
        await made.sent(recall)
        assert (await made.sent(stop))[:2] == [key, key]


async def test_jingzao_stretch_can_be_stopped_for_its_ten_minutes() -> None:
    async with bed("jd_jingzao", model=True) as made:
        release = [bytes.fromhex("04020000000000")]
        tap = [bytes.fromhex("04020000000100")] * 2
        await made.sent(flat)
        await asyncio.sleep(60)
        assert await made.sent(stop) == release
        await made.sent(lambda c: c.preset_stretch())
        await asyncio.sleep(590)
        assert await made.sent(stop) == [*tap, *release]
        await asyncio.sleep(20)
        assert await made.sent(stop) == release


@pytest.mark.parametrize(
    ("scenario", "save"),
    [
        ("movita", lambda c: c.program_memory(1)),
        ("jalon", lambda c: c.program_memory(1)),
        ("comfortbase:madrid", lambda c: c.save_preset("flat")),
        ("morpheus", lambda c: c.program_memory_confirmed(1)),
        ("sleeptime", lambda c: c.program_memory(1)),
        ("mattresspoint:BOX2422", lambda c: c._preset("tv", 6000)),
    ],
)
async def test_a_stop_after_a_save_moves_nothing(scenario: str, save: Step) -> None:
    async with bed(scenario, model=True) as made:
        ordinary = await made.sent(stop)
        await made.sent(save)
        assert await made.sent(stop) == ordinary


async def test_powerlayer_uses_one_key_through_long_position_travel() -> None:
    async with bed("bedjet_powerlayer", model=True) as made:
        assert await made.sent(stop) == []
        await made.sent(flat)
        await asyncio.sleep(120)
        assert await made.sent(stop) == [bytes.fromhex("0102")]
        await made.sent(head_up)
        assert await made.sent(stop) == []
        await made.sent(flat)
        await asyncio.sleep(150)
        assert await made.sent(stop) == []


async def test_smartrest_single_tap_releases_when_a_write_is_refused() -> None:
    tap = bytes.fromhex("e5fe160000000105")
    release = bytes.fromhex("e5fe160000000006")
    async with bed("smartrest") as made:
        await made.sent(flat)
        made.refused = {tap}
        with pytest.raises(BleakError, match="refused"):
            await made.sent(stop)
        assert [frame for _, _, _, frame in made.recorder.events] == [release]

        made.refused = Once({release})
        assert await made.sent(stop) == [tap, release]
        assert not made.refused


async def test_cancelled_stop_press_still_releases_the_key() -> None:
    tap = bytes.fromhex("e5fe160000000105")
    release = bytes.fromhex("e5fe160000000006")
    async with bed("smartrest") as made:
        await made.sent(flat)
        client = made.controller.client
        original = client.write_gatt_char

        async def write(char: Any, data: bytes, **kwargs: Any) -> None:
            if data == tap:
                raise asyncio.CancelledError
            await original(char, data, **kwargs)

        with patch.object(client, "write_gatt_char", write), pytest.raises(asyncio.CancelledError):
            await made.sent(stop)
        assert [frame for _, _, _, frame in made.recorder.events] == [release]


async def test_stop_retries_a_not_connected_error_on_the_same_connected_link() -> None:
    tap = bytes.fromhex("e5fe160000000105")
    release = bytes.fromhex("e5fe160000000006")
    async with bed("smartrest") as made:
        await made.sent(flat)
        client = made.controller.client
        original = client.write_gatt_char
        failed = False

        async def write(char: Any, data: bytes, **kwargs: Any) -> None:
            nonlocal failed
            if data == release and not failed:
                failed = True
                raise BedNotConnectedError
            await original(char, data, **kwargs)

        with patch.object(client, "write_gatt_char", write):
            assert await made.sent(stop) == [tap, release]
        assert failed


@pytest.mark.parametrize("lost_reply", [False, True])
async def test_rondure_stop_does_not_repeat_a_motor_key_on_a_replacement_link(lost_reply: bool) -> None:
    tap = bytes.fromhex("e5fe160100000005")
    release = bytes.fromhex("e5fe160000000006")
    async with bed("rondure") as made:
        await made.sent(flat)
        original_client = made.controller.client
        replacement = AsyncMock(is_connected=True)
        owner = made.controller._coordinator
        original = original_client.write_gatt_char

        async def write(char: Any, data: bytes, **kwargs: Any) -> None:
            await original(char, data, **kwargs)
            if data == tap:
                owner.client = replacement
                if lost_reply:
                    raise BleakError("reply lost")

        try:
            with patch.object(original_client, "write_gatt_char", write), pytest.raises(BedNotConnectedError):
                await made.sent(stop)
        finally:
            owner.client = original_client
        assert [frame for _, _, _, frame in made.recorder.events] == [tap]
        assert all(call.args[1] == release for call in replacement.write_gatt_char.await_args_list)


async def test_a_stop_that_waits_for_its_turn_presses_no_key_on_a_replacement_link() -> None:
    async with bed("rondure") as made:
        await made.sent(flat)
        owner = made.controller._coordinator
        original, replacement = owner.client, AsyncMock(is_connected=True)
        try:
            async with made.controller._ble_lock:
                stopping = asyncio.create_task(made.controller.stop_all())
                await asyncio.sleep(0.05)
                owner.client = replacement
            with pytest.raises(BedNotConnectedError):
                await stopping
        finally:
            owner.client = original
        written = [call.args[1] for call in replacement.write_gatt_char.await_args_list]
        assert written == [bytes.fromhex("e5fe160000000006")]


@pytest.mark.parametrize(
    "scenario,model,recall",
    [
        ("eshine", False, flat),
        ("eshine_okin:eshine_e30003100", False, flat),
        ("suta_intretech:legacy_500i", True, flat),
        ("smart_comfort_synergy", True, lambda c: c.preset_memory(1)),
    ],
)
async def test_a_stop_stalled_past_the_position_sends_only_its_release(
    scenario: str, model: bool, recall: Step,
) -> None:
    async with bed(scenario, model=model) as made:
        release = await made.sent(stop)
        await made.sent(recall)
        assert made.controller._position_may_run
        async with made.controller._ble_lock:
            waiting = asyncio.create_task(made.sent(stop))
            await asyncio.sleep(0.05)
            assert not waiting.done()
            await asyncio.sleep(46)
        assert await waiting == release


async def test_suta_legacy_500i_stops_only_the_side_with_a_recall() -> None:
    async with bed("suta_intretech:legacy_500i", model=True) as made:
        with made.controller.side_scope("left"):
            await made.sent(flat)
        with made.controller.side_scope("right"):
            assert await made.sent(stop) == [bytes.fromhex("0102000000")]
        with made.controller.side_scope("both"):
            assert await made.sent(stop) == [
                bytes.fromhex("0101000040"), bytes.fromhex("0101000000"),
            ]


@pytest.mark.parametrize(
    ("scenario", "first", "target", "stop_side"),
    [
        ("suta_intretech:legacy_500i", "left", 2, "both"),
        ("suta_intretech:legacy_500i", "left", 2, None),
        ("suta_intretech", "right", 0x21, "both"),
    ],
)
async def test_suta_both_stop_rechecks_each_side_before_the_tap(
    scenario: str, first: str, target: int, stop_side: str | None,
) -> None:
    async with bed(scenario, model=True) as made:
        controller = made.controller
        if scenario == "suta_intretech":
            controller._bed_count = 2
        with controller.side_scope(first):
            await made.sent(flat)
        started = controller._coordinator.position_started_at
        with controller.side_scope("right" if first == "left" else "left"):
            await made.sent(flat)

        # Both are running when Stop is requested. Only the second is still in
        # its travel window when Bluetooth becomes available.
        await asyncio.sleep(started + 44.9 - asyncio.get_running_loop().time())
        with controller.side_scope(stop_side):
            async with controller.ble_lock:
                stopping = asyncio.create_task(made.sent(stop))
                await asyncio.sleep(0.2)
                if stop_side is None:
                    # A standalone legacy selector is local and never waits for BLE.
                    controller.controller_select_specs[0].local_select_fn(first)
            sent = await stopping
        if scenario == "suta_intretech":
            assert [frame[4:8] for frame in sent] == [bytes([7, 2, target, 1]), bytes([7, 2, target, 0])]
        else:
            assert sent == [bytes([1, target, 0, 0, 0x40]), bytes([1, target, 0, 0, 0])]


async def test_suta_framed_box_ends_a_recall_with_back_up_on_its_own_side() -> None:
    def back_up(sent: list[bytes]) -> list[tuple[int, int, int]]:
        # Bytes 0-3 and 8 are the header, rolling index and checksum.
        return [(frame[4], frame[6], frame[7]) for frame in sent if len(frame) == 9]

    async with bed("suta_intretech", model=True) as made:
        controller = made.controller
        controller._bed_count = 2
        assert await made.sent(stop) == []
        with controller.side_scope("right"):
            await made.sent(lambda c: c.preset_memory(1))
        with controller.side_scope("left"):
            assert await made.sent(stop) == []
        with controller.side_scope("both"):
            assert back_up(await made.sent(stop)) == [(7, 0x22, 1), (7, 0x22, 0)]
        pressed, released = made.recorder.events
        assert released[0] - pressed[0] == pytest.approx(0.12, abs=0.01)
        with controller.side_scope("right"):
            assert back_up(await made.sent(controller.motor_control_specs[0].stop_fn)) == [
                (7, 0x22, 1), (7, 0x22, 0),
            ]
            await made.sent(head_up)
            assert await made.sent(stop) == []


# Beds whose app has an interrupt command: scenario, its options, STOP, the interrupts in
# their order, and whether the first also goes out while no position can be running.
INTERRUPTED = [
    pytest.param("starcode_m5x5", STAR, STAR_STOP, [STAR_INTERRUPT], True, id="m5x5"),
    pytest.param("starcode_m1x12", STAR, STAR_STOP, [STAR_INTERRUPT], True, id="m1x12"),
    pytest.param(
        "sleepys_box25:box25_star", {}, STAR_STOP, [STAR_INTERRUPT, STAR_RESET], True,
        id="sleepys-star",
    ),
    pytest.param(
        "sleepys_box25:box25_legacy", {}, WORD_STOP, [BOX25_INTERRUPT], False, id="sleepys-box25"
    ),
    pytest.param(
        "sleepys_elite_app:box25_star", {}, STAR_STOP, [STAR_INTERRUPT, STAR_RESET], True,
        id="elite-star",
    ),
    pytest.param(
        "sleepys_elite_app:box25_star", {"sleepys_elite_selector": "BOX25"},
        WORD_STOP, [BOX25_INTERRUPT], False, id="elite-box25",
    ),
    pytest.param(
        "sleepstar", {}, SleepStarCommands.STOP, [bytes.fromhex("aa00000902075af003070000a5")],
        False, id="sleepspa",
    ),
]


@pytest.mark.parametrize(
    ("scenario", "options"),
    [
        pytest.param("adjustable_lumbar:adjustable_lumbar_star", {"maker": b"STAR"}, id="lumbar"),
        pytest.param("adjustable_bed:adjustable_bed_star_5a", {}, id="adjustable"),
    ],
)
async def test_the_star_table_interrupts_after_each_of_its_two_stops(
    scenario: str, options: dict[str, Any]
) -> None:
    async with bed(scenario, **options) as made:
        for step in (flat, stop, head_up):
            sent = await made.sent(step)
            assert sent[-1] == (STAR_INTERRUPT if step is stop else STAR_STOP)
            assert await made.sent(stop) == [STAR_STOP, STAR_INTERRUPT] * 2


async def test_stop_ends_the_elevate_lifts_flat_with_its_own_interrupt() -> None:
    async with bed("star_elevate") as made:
        # The app sends Flat once and no STOP, and the lift goes all the way down.
        assert await made.sent(flat) == [okin_5a.command(0x46)]
        for step in (stop, lambda lift: lift.move_head_stop()):
            assert await made.sent(step) == [STAR_STOP, LIFT_INTERRUPT]
        assert (await made.sent(head_up))[-1] == STAR_STOP


@pytest.mark.parametrize(("scenario", "options", "ordinary", "interrupt", "idle"), INTERRUPTED)
async def test_stop_ends_a_position_with_the_apps_interrupt(
    scenario: str, options: dict[str, Any], ordinary: bytes, interrupt: list[bytes], idle: bool
) -> None:
    async with bed(scenario, **options) as made:
        always = [ordinary, interrupt[0]] if idle else [ordinary]
        assert await made.sent(stop) == always
        # The recall itself still ends with the ordinary STOP, which sets the bed moving.
        assert (await made.sent(flat))[-1] == ordinary
        assert made.controller.reconnect_for_explicit_stop
        # The bed confirms nothing, so a second Stop interrupts again.
        for _ in range(2):
            assert await made.sent(stop) == [ordinary, *interrupt]
        # A release after the interrupt stays silent, also when the bed was asked for its
        # position in between.
        if scenario == "sleepstar":
            assert len(await made.sent(lambda spa: spa.read_positions())) == 1
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == []
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)
        # Letting go of a motor key is not a Stop, and the key superseded the position.
        assert (await made.sent(head_up))[-1] == ordinary
        assert not made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == always


@pytest.mark.parametrize("scenario", ["emons", "emons:m1", "emons:m2"])
async def test_emons_stop_sends_the_apps_preset_cancel(scenario: str) -> None:
    interrupt = bytes.fromhex("1d5c5500000083ae")
    async with bed(scenario, model=True) as made:
        assert not await made.sent(stop)
        assert await made.sent(flat) == [bytes.fromhex("1d5c5500000053de")]
        assert made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == [interrupt]
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert not await made.sent(stop)
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)
        await made.sent(head_up)
        assert not await made.sent(stop)


@pytest.mark.parametrize(("scenario", "options", "ordinary", "interrupt", "idle"), INTERRUPTED)
async def test_a_position_waiting_for_its_release_is_interrupted_last(
    scenario: str, options: dict[str, Any], ordinary: bytes, interrupt: list[bytes], idle: bool
) -> None:
    """The ordinary STOP sets such a position moving (#372), so it must not be last."""
    async with bed(scenario, **options) as made:
        made.refused = {ordinary}
        with pytest.raises(BleakError):
            await made.sent(flat)
        made.refused = set()
        assert (await made.sent(stop))[-1] == interrupt[-1]
        # A refused STOP does not hold the interrupt back.
        made.refused = {ordinary}
        with pytest.raises(BleakError):
            await made.sent(stop)
        assert made.recorder.events[-1][3] == interrupt[-1]


@pytest.mark.parametrize("without_response", [False, True])
@pytest.mark.parametrize(("scenario", "release_count", "interval", "split"), [
    ("relax_motion:relax:500", 2, 0.1, False),
    ("relax_motion:relax:725", 2, 0.1, True),
    ("cheers_smart_butler:500", 1, 0.2, False),
    ("cheers_smart_butler:725", 1, 0.2, True),
])
async def test_cheers_p2_stop_taps_each_back_after_recall(
    scenario: str, release_count: int, interval: float, split: bool, without_response: bool
) -> None:
    ordinary = [bytes.fromhex("ee01050000000000c0")] * release_count
    left = bytes.fromhex("ee01050000000100c0")
    right = bytes.fromhex("ee01050000001000c0")
    repeats = 2 if without_response else 1
    async with bed(scenario, model=True, without_response=without_response) as made:
        assert await made.sent(stop) == ordinary
        assert left not in await made.sent(flat)
        assert made.controller.reconnect_for_explicit_stop
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == ordinary
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)
        # Start a fresh recall so the simulated position was reached through its normal path.
        await made.sent(flat)
        expected = [left] * repeats + ordinary
        if split:
            expected += [right] * repeats + ordinary
        assert await made.sent(stop) == expected
        if repeats == 2:
            first, second, *_ = made.recorder.events
            assert second[0] - first[0] == pytest.approx(interval)
        await made.sent(head_up)
        assert not made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == ordinary


async def test_mybed_base_stop_taps_twice_only_after_a_preset() -> None:
    ordinary = bytes.fromhex("e5fe160000000006")
    tap = bytes.fromhex("e5fe160100000005")
    async with bed("ahb_mybed", model=True) as made:
        assert made.controller.supports_stop_all
        assert await made.sent(stop) == [ordinary]
        assert await made.sent(flat) == [bytes.fromhex("e5fe1600000008fe")]
        assert made.controller.reconnect_for_explicit_stop
        for _ in range(2):
            assert await made.sent(stop) == [tap, tap, ordinary]
            first, second, _ = made.recorder.events[:3]
            assert second[0] - first[0] == pytest.approx(0.2)
        release = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == []
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(release)
        await made.sent(head_up)
        assert not made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        await asyncio.sleep(45)
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        made.refused = {tap}
        with pytest.raises(BleakError):
            await made.sent(stop)
        assert made.recorder.events[-1][3] == ordinary


@pytest.mark.parametrize(("scenario", "ordinary", "tap", "interval"), [
    ("keeson:base", "e5fe160000000006", "e5fe160100000005", 0.4),
    ("keeson:mmkdt", "", "040200000001", 0.4),
    ("ergomotion_app", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("tempur_curve", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("tempur_au", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("serta_mp_remote", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("qplus_app", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("row_control", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("ergo_slim", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("omazz_adjusto_iii", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("lotus_slimflex", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("emmas_remote", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("scott_living", "", "e6fe16010000000103", 0.1),
    ("coolbase", "e5fe160000000006", "e5fe160100000005", 0.1),
    ("lacloud_pharaoh", "e6fe160000000005", "e6fe161000000000f5", 0.12),
    ("axis", "", "040200000001", 0.03),
    ("axis:rio_5", "", "040200000001", 0.2),
    ("axis:rio_6", "", "040200000010", 0.03),
])
async def test_keeson_explicit_stop_taps_for_a_running_preset(
    scenario: str, ordinary: str, tap: str, interval: float
) -> None:
    released = [bytes.fromhex(ordinary)] if ordinary else []
    if scenario == "emmas_remote":
        released *= 2  # The app's release is two zero keys.
    key = bytes.fromhex(tap)
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == released
        assert key not in await made.sent(flat)
        assert made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == [key, key, *released]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(interval)
        await made.sent(head_up)
        assert not made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == released


@pytest.mark.parametrize(("scenario", "idle_release"), [
    ("gardaflex", True),
    ("sherwood", False),
    ("soflier", False),
])
async def test_qualified_keeson_stop_interrupts_one_shot_flat(
    scenario: str, idle_release: bool,
) -> None:
    tap = bytes.fromhex("e5fe160100000005")
    ordinary = bytes.fromhex("e5fe160000000006")
    idle = [ordinary] if idle_release else []
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == idle
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        release = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == idle
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(release)
        await made.sent(head_up)
        assert await made.sent(stop) == idle


async def test_coway_interrupts_recall_and_releases_even_if_the_tap_fails() -> None:
    tap = bytes.fromhex("e6fe16010000000004")
    ordinary = [bytes.fromhex("e6fe16000000000005")] * 2
    async with bed("okin_coway", model=True) as made:
        assert await made.sent(stop) == ordinary
        await made.sent(lambda c: c.preset_memory(1))
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        made.refused = {tap}
        with pytest.raises(BleakError):
            await made.sent(stop)
        assert [event[3] for event in made.recorder.events[-2:]] == ordinary


@pytest.mark.parametrize("scenario", ["ortho_falcon", "ortho_falcon_102", "ortho_titan", "ortho_titan_10"])
async def test_ortho_interrupts_flat_then_sends_both_releases(scenario: str) -> None:
    tap = bytes.fromhex("e6fe16010000000004")
    ordinary = [bytes.fromhex("e6fe16000000000005")] * 2
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


@pytest.mark.parametrize("scenario", [
    "jalon_bed", "jalon_bed:layout_20", "jalon_bed:layout_30", "jalon_bed:layout_31",
])
async def test_jalon_taps_back_up_after_a_recall(scenario: str) -> None:
    tap = bytes.fromhex("e6fe16010000000004")
    ordinary = [bytes.fromhex("e6fe16000000000005")] * 3
    async with bed(scenario) as made:
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


async def test_meise_motion_stops_a_recent_preset() -> None:
    tap = bytes.fromhex("05020000000100")
    ordinary = bytes.fromhex("05020000000000")
    async with bed("meise_motion", model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.2)
        await made.sent(lambda c: c.move_back_up())
        assert await made.sent(stop) == [ordinary]


@pytest.mark.parametrize(("scenario", "press", "release"), [
    ("langjue:5515", "5591010001058583838383", "558f010001058383838383"),
    ("langjue:head_foot", "5508010001028583", "5506010001028383"),
    ("langjue:alya_smart_bed", "5508010001028583", "5506010001028383"),
    ("langjue:rest_assist", "5591010001058583838383", "558f010001058383838383"),
    ("langjue:rest_assist:4442", "550e0100010485838383", "550c0100010483838383"),
])
async def test_langjue_stops_one_shot_flat_on_the_configured_layout(
    scenario: str, press: str, release: str,
) -> None:
    tap, ordinary = bytes.fromhex(press), bytes.fromhex(release)
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.5)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]


@pytest.mark.parametrize(("scenario", "head"), [
    ("softide_335", "aa03000a00040101000000f9f355"),
    ("softide_335:sfd1_p2", "aa03000a00040101000000f9f355"),
])
async def test_softide_335_stops_positions_with_its_scheduled_releases(
    scenario: str, head: str,
) -> None:
    tap = bytes.fromhex(head)
    release = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed(scenario, model=True) as made:
        assert not await made.sent(stop)
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, release, release]
        first, second, *tail = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.3)
        assert tail[1][0] - tail[0][0] == pytest.approx(0.6)


async def test_softide_335_stop_ends_the_soothing_and_music_positions() -> None:
    """The IQ3 remote has both among its positions."""
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    release = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed("softide_335", model=True, product_type="48") as made:
        specs = {spec.key: spec for spec in made.controller.controller_button_specs}
        for key, name in (("soothing", "Soothing position"), ("music_mode", "Music position")):
            spec = specs[f"softide_335_{key}"]
            assert (spec.name, spec.card) == (name, CARD_PRESETS)
            await made.sent(spec.press_fn)
            assert await made.sent(stop) == [tap, tap, release, release]


@pytest.mark.parametrize("scenario", ["softide", "softide:-1:care"])
async def test_softide_stops_one_shot_positions_with_the_route_release(scenario: str) -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    async with bed(scenario, model=True) as made:
        ordinary = await made.sent(stop)
        assert len(ordinary) == (0 if scenario.endswith(":care") else 1)
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.3)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


async def test_lea_taps_after_a_recall_and_sends_the_touch_up_query() -> None:
    tap = bytes.fromhex("f1f1010101037e")
    query = bytes.fromhex("f1f10000007e")
    async with bed("smart_bed_lea", model=True) as made:
        assert made.controller.supports_stop_all
        assert not await made.sent(stop)
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, query]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.2)
        await made.sent(lambda c: c.move_back_up())
        assert not await made.sent(stop)


@pytest.mark.parametrize("scenario", ["linx", "linx:orbes:a00a"])
async def test_linx_stops_recalled_positions_with_the_model_specific_release(scenario: str) -> None:
    async with bed(scenario, model=True) as made:
        ordinary = await made.sent(stop)
        assert len(ordinary) == 1 and b'"00000000"' in ordinary[0]
        await made.sent(flat)
        taps = await made.sent(stop)
        assert len(taps) == 3 and taps[0] == taps[1] and b'"00000001"' in taps[0]
        assert taps[2:] == (
            [bytes.fromhex("aa03000a0004010000000000faf355")] if "orbes" in scenario else ordinary
        )


async def test_leva_ascent_taps_the_same_transport_as_the_recall() -> None:
    tap = bytes.fromhex("05020000000100")
    ordinary = bytes.fromhex("05020000000000")
    async with bed("leva", model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)


@pytest.mark.parametrize(("scenario", "side"), [("tsi_rfp", 0), ("tsi_rfp:best_b", 2)])
async def test_tsi_rfp_stops_a_preset_and_a_routine_with_the_apps_interrupt(
    scenario: str, side: int,
) -> None:
    interrupt = [bytes((side, 2, 0, 0, 3))] * 3 + [bytes((side, 0, 0, 0, 0))] * 3
    async with bed(scenario, model=True) as made:
        assert not await made.sent(stop)
        await made.sent(flat)
        assert [frame[3:] for frame in await made.sent(stop)] == interrupt
        await asyncio.sleep(60)
        assert not await made.sent(stop)
        # A routine goes on for minutes, until the interrupt.
        await made.sent(lambda c: c.start_routine("sleep_aid"))
        await asyncio.sleep(60)
        assert [frame[3:] for frame in await made.sent(stop)] == interrupt
        assert not await made.sent(stop)


async def test_wellness_retreat_stop_taps_only_the_side_with_a_recall() -> None:
    async with bed("wellness_retreat", model=True) as made:
        made.controller.select_side("side_b")
        await made.sent(flat)
        made.controller.select_side("side_a")
        assert await made.sent(stop) == [bytes.fromhex("aa03000b0004010000000001f9f355")]
        made.controller.select_side("both")
        tap = bytes.fromhex("aa03000b0004010100000002f7f355")
        assert await made.sent(stop) == [tap, tap, bytes.fromhex("aa03000b0004010000000002f8f355")]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.2)
        await made.sent(head_up)
        assert await made.sent(stop) == [bytes.fromhex("aa03000b0004010000000000faf355")]
        # Renew's UP and DOWN drive two motors, and nothing says that they tilt.
        assert [spec.translation_key for spec in made.controller.motor_control_specs] == [
            "back", "legs", "motors_3_4"
        ]
        # The app's code calls Renew's position I "music".
        [position] = [
            spec for spec in made.controller.controller_button_specs
            if spec.key == "wellness_retreat_music"
        ]
        await made.sent(position.press_fn)
        assert [frame[7] for frame in await made.sent(stop)] == [1, 1, 0]


@pytest.mark.parametrize(("scenario", "head", "zero"), [
    ("malouf_legacy_okin", "e6fe16010000000004", "e6fe16000000000005"),
    ("malouf_new_okin", "0502000000010000", "0502000000000000"),
])
async def test_malouf_okin_stops_presets_and_ignores_memory_save(
    scenario: str, head: str, zero: str,
) -> None:
    tap, ordinary = bytes.fromhex(head), bytes.fromhex(zero)
    async with bed(scenario, model=True) as made:
        await made.sent(lambda c: c.program_memory(1))
        assert await made.sent(stop) == [ordinary]
        await interrupt_save(made, save)
        assert await made.sent(stop) == [tap, tap, ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.15)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]


@pytest.mark.parametrize("action", ["zero_g", "demonstration"])
async def test_sleep_assist_pro_stop_interrupts_one_shot_positions(action: str) -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    ordinary = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed(
        "sleep_assist_pro", model=True,
        sleep_assist_pro_controls=["head", "feet", "flat", "zero_g", "demonstration"],
    ) as made:
        await made.sent(lambda c: c.run_action(action))
        assert await made.sent(stop) == [tap, tap, ordinary]


@pytest.mark.parametrize(("scenario", "tap", "release"), [
    ("rondure", "e5fe160100000005", "e5fe160000000006"),
    ("malouf_legacy_okin", "e6fe16010000000004", "e6fe16000000000005"),
    ("malouf_new_okin", "0502000000010000", "0502000000000000"),
])
async def test_cover_stop_interrupts_a_preset_but_automatic_release_does_not(
    scenario: str, tap: str, release: str,
) -> None:
    from custom_components.adjustable_bed.beds.base import end_movement

    async with bed(scenario) as made:
        release_frame = bytes.fromhex(release)
        await made.sent(flat)
        cover_stop = made.controller.motor_control_specs[0].stop_fn
        assert await made.sent(lambda c: end_movement(lambda: cover_stop(c))) == [release_frame]
        assert await made.sent(cover_stop) == [bytes.fromhex(tap)] * 2 + [release_frame]


async def test_leva_dual_home_preset_stops_with_the_directional_remote() -> None:
    async with bed("leva:ascent:dual", model=True) as made:
        idle = await made.sent(stop)
        [home_flat] = [spec for spec in made.controller.controller_button_specs if spec.key == "leva_home_flat"]
        await made.sent(home_flat.press_fn)
        frames = [frame for frame in await made.sent(stop) if not frame.startswith(b"\x07\x04")]
        assert frames == [bytes.fromhex("05020000000100")] * 2 + idle


@pytest.mark.parametrize("scenario", ["sinca_comfort", "meise_motion", "ergosportive"])
async def test_stop_interrupts_a_position_demo(scenario: str) -> None:
    async with bed(scenario, model=True) as made:
        idle = await made.sent(stop)
        if scenario == "sinca_comfort":
            await made.sent(lambda c: c.set_anti_snore(True, 1, 1, demo=True))
            tap = bytes.fromhex("05020000000100")
        elif scenario == "meise_motion":
            await made.sent(lambda c: c.anti_snore_demo(1))
            tap = bytes.fromhex("05020000000100")
        else:
            await made.sent(lambda c: c.run_sequence("little_swallow"))
            tap = bytes.fromhex("aa03000a00040101000000f9f355")
        assert await made.sent(stop) == [tap] * 2 + idle


async def test_softide_stop_interrupts_the_pose_inside_a_program() -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    async with bed("softide", model=True) as made:
        idle = await made.sent(stop)
        await made.sent(lambda c: c.perform("reverse_arrow"))
        assert await made.sent(stop) == [tap, tap, *idle]


async def test_softide_335_stop_interrupts_waist_care_flattening() -> None:
    async with bed("softide_335:heating", model=True) as made:
        await made.sent(lambda c: c.end_waist_care())
        presses = await made.sent(stop)
        assert len(presses) == 4 and presses[0] == presses[1] != presses[2] == presses[3]


async def test_sleep_assist_pro_stops_p3_presets() -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    ordinary = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed("sleep_assist_pro", model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.2)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]


@pytest.mark.parametrize("scenario", ["ergosportive", "ergosportive:hardware221"])
async def test_ergosportive_stop_keeps_the_remotes_release(scenario: str) -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    async with bed(scenario, model=True) as made:
        ordinary = await made.sent(stop)
        assert len(ordinary) == (2 if scenario.endswith("221") else 1)
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


async def test_ergo_wellness_stops_one_shot_positions() -> None:
    async with bed("ergo_wellness", model=True) as made:
        ordinary = await made.sent(stop)
        assert len(ordinary) == 1 and b'"00000000"' in ordinary[0]
        await made.sent(flat)
        taps = await made.sent(stop)
        assert len(taps) == 3
        assert b'"00000001"' in taps[0] and taps[0] == taps[1]
        assert taps[2:] == ordinary
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.2)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


async def test_ergoguest_stop_uses_the_app_direction_interval() -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    ordinary = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed("ergoguest", model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]


@pytest.mark.parametrize(("scenario", "frame"), [
    ("intellibed", "e5fe160100000005"),
    ("intellibed:hhc", "24230002000002410d"),
])
async def test_intellibed_stops_presets_by_ending_the_motor_refresh(
    scenario: str, frame: str,
) -> None:
    async with bed(scenario, model=True) as made:
        assert made.controller.supports_stop_all
        assert not await made.sent(stop)
        await made.sent(flat)
        assert await made.sent(stop) == [bytes.fromhex(frame)] * 2
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert not await made.sent(stop)


@pytest.mark.parametrize("scenario", ["smart_comfort_synargy", "smart_comfort_synergy"])
async def test_smart_comfort_taps_only_after_memory_on_the_selected_seat(scenario: str) -> None:
    ordinary = smart_comfort.command("stop")
    other = smart_comfort.command("stop", 2)
    tap = smart_comfort.command("head_up", 2)
    async with bed(scenario, model=True) as made:
        await made.sent(flat)
        assert await made.sent(stop) == [ordinary]
        await made.sent(lambda c: c.select_seat("2"))
        await made.sent(lambda c: c.program_memory(1))
        assert await made.sent(stop) == [other]
        await made.sent(lambda c: c.preset_memory(1))
        await made.sent(lambda c: c.select_seat("0"))
        assert await made.sent(stop) == [ordinary]
        await made.sent(lambda c: c.select_seat("2"))
        assert await made.sent(stop) == [tap, tap, other]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        await made.sent(head_up)
        assert await made.sent(stop) == [other]


@pytest.mark.parametrize(("scenario", "interval"), [
    ("sleep_assistant", 0.2), ("smart_life_base", 0.1),
])
async def test_sleep_assistant_apps_refresh_head_up_after_one_shot_flat(
    scenario: str, interval: float,
) -> None:
    tap = bytes.fromhex("aa03000a00040101000000f9f355")
    ordinary = bytes.fromhex("aa03000a00040100000000faf355")
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(interval)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]


async def test_rondure_taps_only_on_the_recalled_side() -> None:
    both_zero = bytes.fromhex("e5fe160000000006")
    left_zero = bytes.fromhex("e6fe16000000000104")
    right_tap = bytes.fromhex("e6fe16010000000202")
    async with bed("rondure") as made:
        assert await made.sent(stop) == [both_zero]
        with made.controller.side_scope("right"):
            await made.sent(flat)
        with made.controller.side_scope("left"):
            assert await made.sent(stop) == [left_zero]
        assert await made.sent(stop) == [right_tap, right_tap, both_zero]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.1)
        with made.controller.side_scope("right"):
            await made.sent(head_up)
        assert await made.sent(stop) == [both_zero]


@pytest.mark.parametrize(("scenario", "side"), [
    ("luxury_20_remote", 1),
    ("softide_ble_h:right", 2),
    ("softide_ble_m:both", 3),
])
async def test_softide_eebb_interrupt_uses_the_receivers_selected_side(
    scenario: str, side: int,
) -> None:
    async with bed(scenario, model=True) as made:
        assert not await made.sent(stop)
        await made.sent(flat)
        writes = await made.sent(stop)
        assert [frame[:4] for frame in writes] == [bytes((0xEE, 0xBB, side, 7))] * 2
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.19)
        await made.sent(head_up)
        assert not await made.sent(stop)


@pytest.mark.parametrize("scenario", ["simmons_blue", "simmons_blue:motion2"])
async def test_simmons_blue_interrupts_flat_and_memory_recall(scenario: str) -> None:
    tap = bytes.fromhex("05020000000100")
    ordinary = bytes.fromhex("05020000000000")
    async with bed(scenario) as made:
        assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, ordinary]
        await made.sent(lambda c: c.hold_control("first_up", 200))
        assert await made.sent(stop) == [ordinary]
        await made.sent(lambda c: c.program_memory(1))
        assert await made.sent(stop) == [ordinary]
        await made.sent(lambda c: c.preset_memory(1))
        assert await made.sent(stop) == [tap, tap, ordinary]


@pytest.mark.parametrize(("scenario", "release_count", "interval"), [
    ("simmons_plus", 2, 0.1),
    ("simmons_plus:full", 2, 0.1),
    ("simmons_plus:simmons_hk", 1, 0.2),
])
async def test_simmons_plus_taps_with_each_apps_refresh(
    scenario: str, release_count: int, interval: float,
) -> None:
    tap = bytes.fromhex("04020000000100")
    ordinary = [bytes.fromhex("04020000000000")] * release_count
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == ordinary
        await made.sent(flat)
        assert await made.sent(stop) == [tap, tap, *ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(interval)
        await made.sent(head_up)
        assert await made.sent(stop) == ordinary


@pytest.mark.parametrize("scenario", ["customatic_clarity", "customatic_jeromes", "customatic_remedy"])
async def test_customatic_interrupts_flat_but_not_held_memory(scenario: str) -> None:
    tap = bytes.fromhex("040200000001")
    ordinary = bytes.fromhex("040200000000")
    async with bed(scenario, model=True) as made:
        assert await made.sent(stop) == [ordinary]
        assert tap not in await made.sent(flat)
        assert made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == [tap, tap, ordinary]
        first, second, *_ = made.recorder.events
        assert second[0] - first[0] == pytest.approx(0.12)
        release = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            assert await made.sent(stop) == [ordinary]
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(release)
        await made.sent(head_up)
        assert await made.sent(stop) == [ordinary]
        if scenario != "customatic_jeromes":
            await made.sent(lambda c: c.hold_control("flat", 240))
            assert await made.sent(stop) == [ordinary]
        await made.sent(flat)
        made.refused = {tap}
        with pytest.raises(BleakError):
            await made.sent(stop)
        assert made.recorder.events[-1][3] == ordinary
        await asyncio.sleep(45)
        assert await made.sent(stop) == [ordinary]


async def test_serta_mp_stop_ends_a_drive_to_a_target() -> None:
    ordinary = bytes.fromhex("e5fe160000000006")
    key = bytes.fromhex("e5fe160100000005")

    async def memory(controller: Any) -> None:
        await controller.preset_memory(1)

    async def angle(controller: Any) -> None:
        await controller.set_motor_position("back", 30)

    async with bed("serta_mp_remote", model=True) as made:
        for target in (memory, angle):
            await made.sent(target)
            assert await made.sent(stop) == [key, key, ordinary]
            await made.sent(head_up)
            assert await made.sent(stop) == [ordinary]


async def test_tempur_china_stop_ends_a_running_preset_on_its_qualified_link() -> None:
    tap = bytes.fromhex("e5fe160100000005")
    ordinary = bytes.fromhex("04020000000000")
    async with bed("tempur_china", model=True) as made:
        assert await made.sent(stop) == []
        await made.sent(flat)
        assert made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == [tap, tap, ordinary]
        await made.sent(head_up)
        assert not made.controller.reconnect_for_explicit_stop
        assert await made.sent(stop) == []


async def test_tempur_china_remembers_a_preset_that_the_host_adapter_sent() -> None:
    qualified = "custom_components.adjustable_bed.beds.keeson.qualified."

    async def write(
        client: Any, _backend: object, writer: Any, frame: bytes, *,
        response: bool, admit: Callable[[], None], on_submit: Callable[[], None], **_options: Any,
    ) -> None:
        admit()
        on_submit()
        await client.write_gatt_char(writer, frame, response=response)

    async with bed("tempur_china", model=True) as made:
        with (
            patch(qualified + "native_bluez_backend", return_value=object()),
            patch(qualified + "write_bluez_with_admission", write),
        ):
            await made.sent(flat)
            assert len(await made.sent(stop)) == 3


@pytest.mark.parametrize("scenario", ["keeson:base", "qplus_app"])
async def test_a_stop_for_both_sides_presses_the_key_only_where_a_preset_runs(scenario: str) -> None:
    async with bed(scenario) as made:
        with made.controller.side_scope("left"):
            await made.sent(flat)
            [tap, again, _release] = await made.sent(stop)
        assert tap == again
        with made.controller.side_scope("both"):
            assert (await made.sent(stop))[:2] == [tap, tap]


async def test_a_refused_release_after_a_motor_key_is_sent_again() -> None:
    async with bed("keeson:base") as made:
        await made.sent(flat)
        frames = await made.sent(stop)
        made.refused = Once({frames[-1]})
        assert await made.sent(stop) == frames


async def test_member_mark_single_link_stop_observes_the_recalled_side() -> None:
    async with bed("keeson:base") as made:
        with made.controller.side_scope("left"):
            await made.sent(flat)
        with made.controller.side_scope("right"):
            assert await made.sent(stop) == [bytes.fromhex("e6fe16000000000104")]
        with made.controller.side_scope("left"):
            tap = bytes.fromhex("e6fe16010000000202")
            assert await made.sent(stop) == [tap, tap, bytes.fromhex("e6fe16000000000203")]


@pytest.mark.parametrize(("scenario", "key", "result"), [
    ("ergomotion_4", "c050", ["e5fe160100000005"] * 2 + ["e5fe160000000006"]),
    ("ergomotion_4:M19", "c175", ["040200000001"] * 2 + ["00b0"] * 3),
])
async def test_ergomotion_four_stops_a_catalog_preset(
    scenario: str, key: str, result: list[str]
) -> None:
    async with bed(scenario, model=True) as made:
        spec = next(spec for spec in made.controller.controller_button_specs if spec.key == key)
        await made.sent(spec.press_fn)
        assert made.controller.reconnect_for_explicit_stop
        assert [frame.hex() for frame in await made.sent(stop)] == result


# Beds that end a position with a key press: the app's own, or a motor key where it has
# none. Scenario, its options, STOP, the key.
TAPPED = [
    *(
        pytest.param(scenario, {}, CST_STOP, CST_HEAD_UP, id=scenario)
        for scenario in (
            "okin_cst",
            "okin_cst:cst_aviada",
            "okin_cst:cst_bob",
            "okin_cst:cst_carefree",
            "okin_cst:cst_clarity",
            "okin_cst:cst_contempo",
            "okin_cst:cst_nectar_move",
            "okin_cst:cst_resident",
            "okin_cst:cst_sanctuary",
            "okin_cst:cst_support",
            "serenity",
            "tranquil",
            "restful",
            "customatic_zseries",
            "rize_remedy_ii",
            "jobs",
        )
    ),
    pytest.param(
        "superior_sleep:ss350:nordic", {}, WORD_STOP, okin_nframe.frame40(3), id="superior"
    ),
    pytest.param(
        "rize_home:remedy_iii", {}, bytes.fromhex("050200000000"),
        bytes.fromhex("05020000000300"), id="rize-home",
    ),
    pytest.param(
        "adjustable_lumbar:adjustable_lumbar_star", {}, LONG_STOP, LONG_HEAD_UP, id="lumbar-star"
    ),
    pytest.param("adjustable_bed:adjustable_bed_okin", {}, LONG_STOP, LONG_HEAD_UP, id="adjustable"),
    pytest.param("starcode_abm5_4:box25", STAR, STAR_STOP, STAR_HEAD_UP, id="m5x4-star"),
    pytest.param("starcode_abm5_4", {}, WORD_STOP, WORD_HEAD_UP, id="m5x4-box3633"),
    # The app's library knows an interrupt for this box, but the app never calls it.
    pytest.param("starcode_abm5_4:box25", {}, WORD_STOP, WORD_HEAD_UP, id="m5x4-box25"),
    pytest.param(
        "sleepys_elite_app", {"sleepys_elite_selector": "BOX24"},
        WORD_STOP, WORD_HEAD_UP, id="elite-box24",
    ),
    pytest.param("sleepys_box24", {}, WORD_STOP, WORD_HEAD_UP, id="sleepys-box24"),
    *(
        pytest.param(scenario, {}, STAR_STOP, STAR_HEAD_UP, id=scenario)
        for scenario in ("okin_cb35", "okin_7byte", "okin_nordic", "ifit")
    ),
    *(
        pytest.param(scenario, {"model": True}, STAR_STOP, STAR_HEAD_UP, id=scenario)
        for scenario in (
            "m_firm_900",
            "rize_contempo_iii",
            "rize_clarity_ii",
            "jerome_c3",
            "ifit_transformer",
            "power_bob_ultra",
            "beyond_sleep:star",
            "calma:cb25-star",
            "easy_rest:cb254202:star",
        )
    ),
    pytest.param(
        "rize_aviada", {"model": True}, STAR_STOP, okin_5a.command(0x00, okin_5a.ALTERNATE),
        id="rize_aviada",
    ),
    pytest.param("eshine_okin:eshine_e30003100", {}, WORD_STOP, WORD_HEAD_UP, id="eshine"),
    *(
        pytest.param(scenario, {"model": True}, WORD_STOP, WORD_HEAD_UP, id=scenario)
        for scenario in (
            "beyond_sleep", "calma", "calma:cb25", "easy_rest", "sleeptone:box24",
            "mattresspoint:BOX2422", "mattresspoint:BOX2442", "morpheus",
        )
    ),
    *(
        pytest.param(
            scenario, {"model": True}, WORD_STOP, okin_nframe.frame40(1, 1), id=scenario
        )
        for scenario in ("sleeptime", "sleeptime:402")
    ),
]


@pytest.mark.parametrize(("scenario", "options", "ordinary", "tap"), TAPPED)
async def test_stop_ends_a_position_with_a_motor_key(
    scenario: str, options: dict[str, Any], ordinary: bytes, tap: bytes
) -> None:
    async with bed(scenario, **options) as made:
        idle = await made.sent(stop)
        assert set(idle) == {ordinary}
        assert tap not in await made.sent(flat)
        # The key goes first, so that the STOP lets it go. No key is confirmed, so a
        # second Stop taps again.
        for _ in range(2):
            assert await made.sent(stop) == [tap, *idle]
        # Neither a bed standing still nor one that follows a motor key gets a nudge.
        await asyncio.sleep(60)
        assert await made.sent(stop) == idle
        await made.sent(flat)
        await made.sent(head_up)
        assert await made.sent(stop) == idle
        await made.sent(flat)
        # A refused tap does not hold the STOP back.
        made.refused = {tap}
        with pytest.raises((BleakError, BedNotConnectedError)):
            await made.sent(stop)
        assert made.recorder.events[-1][3] == ordinary


@pytest.mark.parametrize(
    ("scenario", "options"),
    [
        pytest.param(*case.values[:2], id=case.id)
        for case in (*INTERRUPTED, *TAPPED)
        if case.id != "rize_aviada"  # A lost write retires its proxy link.
    ],
)
async def test_a_motor_key_that_never_left_ends_no_position(
    scenario: str, options: dict[str, Any]
) -> None:
    async with bed(scenario, **options) as made:
        await made.sent(flat)
        ended = await made.sent(stop)
        made.refused = set(made.controller.motor_frames) or {STAR_HEAD_UP, WORD_HEAD_UP}
        with contextlib.suppress(BleakError, BedNotConnectedError):
            await made.sent(head_up)
        made.refused = set()
        assert await made.sent(stop) == ended


async def test_a_position_slider_the_app_never_sent_leaves_stop_alone() -> None:
    async def slider(controller: Any) -> None:
        await controller.set_position_target(0, 40)

    async with bed("sleepys_elite_app:box25_star", sleepys_elite_selector="BOX25") as made:
        with (
            patch.object(made.controller, "_characteristic", side_effect=ConnectionError),
            pytest.raises(ConnectionError),
        ):
            await made.sent(slider)
        assert await made.sent(stop) == [WORD_STOP]
        assert await made.sent(slider) == [okin_nframe.position_target(0, 40)]
        assert await made.sent(stop) == [WORD_STOP, BOX25_INTERRUPT]


@pytest.mark.parametrize(
    ("scenario", "key"),
    [
        ("keeson:simon_li", "memory_1"),
        ("mline", "memory_1"),
        ("nerum", "memory_1"),
        ("smart_sleep", "preset_memory_1"),
        ("ultramatic_smart_bed", "M1"),
    ],
)
async def test_releasing_a_memory_key_after_it_saved_leaves_only_the_normal_stop(
    scenario: str, key: str,
) -> None:
    async with bed(scenario, model=True) as made:
        ordinary = await made.sent(stop)

        async def hold(controller: Any) -> None:
            await controller.hold_control(key, 12000)

        await interrupt_save(made, hold, after_s=6.5)
        assert await made.sent(stop) == ordinary


@pytest.mark.parametrize(
    ("key", "frame"),
    [
        ("sleepys_app_save_zero_gravity", "e6fe160010000000f5"),
        ("sleepys_app_save_lounge", "e6fe160020000000e5"),
        ("sleepys_app_save_tv", "e6fe160040000000c5"),
    ],
)
async def test_sleepys_box15_holds_shared_save_keys_until_they_save(key: str, frame: str) -> None:
    async with bed("sleepys_elite_app:box15", model=True) as made:
        ordinary = await made.sent(stop)

        async def save_position(controller: Any) -> None:
            spec = next(
                spec for spec in controller.controller_button_specs if spec.key == key
            )
            await spec.press_fn(controller)

        writes = await made.sent(save_position)
        assert len(writes) > 20
        assert writes == [bytes.fromhex(frame)] * (len(writes) - 1) + ordinary
        assert made.recorder.events[-1][0] - made.recorder.events[0][0] == pytest.approx(3, abs=0.05)
        assert await made.sent(stop) == ordinary
        for after_s in (1, 2.8):
            await interrupt_save(made, save_position, after_s=after_s)
            assert await made.sent(stop) == [bytes.fromhex("e6fe16010000000004")] * 2 + ordinary


async def test_holding_a_preset_until_the_bed_saves_with_it_is_no_position() -> None:
    """BOX15 has one key for Zero gravity and for saving it."""
    async with bed("sleepys_elite_app:box15", model=True) as made:
        ordinary = await made.sent(stop)
        for held_ms, taps in ((1000, 2), (2800, 2), (4000, 0)):
            await made.sent(lambda c, ms=held_ms: c.hold_control("zeroGravity", ms))
            assert await made.sent(stop) == [bytes.fromhex("e6fe16010000000004")] * taps + ordinary


async def test_a_save_counts_from_the_first_key_that_goes_out() -> None:
    async with bed("mline", model=True) as made:
        ordinary = await made.sent(stop)
        write = made.controller._write
        waiting = iter((0.8,))

        async def late(*args: Any, **kwargs: Any) -> Any:
            await asyncio.sleep(next(waiting, 0))
            return await write(*args, **kwargs)

        with patch.object(made.controller, "_write", late):
            await made.sent(lambda c: c.hold_control("memory_1", 5500))
        assert await made.sent(stop) == [bytes.fromhex("05020000000100")] * 2 + ordinary


async def test_mline_marks_a_demo_but_not_an_anti_snore_setting() -> None:
    async with bed("mline", model=True) as made:
        ordinary = await made.sent(stop)
        await made.sent(lambda c: c.configure_anti_snore(True, 1, 1))
        assert await made.sent(stop) == ordinary
        await made.sent(lambda c: c.configure_anti_snore(False, 0, 1, demo=True))
        assert await made.sent(stop) == [bytes.fromhex("05020000000100")] * 2 + ordinary


async def save(controller: Any) -> None:
    for spec in controller.controller_button_specs:
        if spec.key == "ifit_save_zero_g":
            await spec.press_fn(controller)
            return
    await controller.program_memory(1)


async def interrupt_save(made: Bed, save_step: Step, *, after_s: float = 1) -> None:
    cancel = made.controller._coordinator.cancel_command
    asyncio.get_running_loop().call_later(after_s, cancel.set)
    try:
        with contextlib.suppress(asyncio.CancelledError):
            await made.sent(save_step)
    finally:
        cancel.clear()


@pytest.mark.parametrize(
    ("scenario", "hold_key", "hold_ms"),
    [
        ("alya:dacheng_5", None, 0),
        ("keeson:simon_li", None, 0),
        ("mline", "memory_1", 5500),
        ("nerum", "memory_1", 5200),
        ("smart_sleep", "preset_memory_1", 5500),
        ("smartbed:cb24_ab", None, 0),
        ("ultramatic_smart_bed", None, 0),
        ("amada:a", None, 0),
        ("glideaway_motion", None, 0),
        ("hugel", None, 0),
        ("keeson:purple", None, 0),
        ("meisemobell", None, 0),
        ("meisemobell", "memory_1", 5000),
        ("minamoto", None, 0),
        ("sealy_smart_life", None, 0),
        ("shuda", None, 0),
        ("simmons:ffe", None, 0),
        ("simmons:ffe", "memory", 5500),
        ("simmons_blue", None, 0),
        ("sinca_comfort", None, 0),
        ("symphony_sleep:400E:box2", None, 0),
        ("yamada:p2", None, 0),
    ],
)
async def test_held_memory_key_recalls_only_if_the_save_is_cut_short(
    scenario: str, hold_key: str | None, hold_ms: int,
) -> None:
    async def save_step(controller: Any) -> None:
        if hold_key is not None:
            await controller.hold_control(hold_key, hold_ms)
        elif scenario in ("hugel", "sealy_smart_life"):
            await controller.program_memory_confirmed(1)
        elif scenario == "smartbed:cb24_ab":
            await controller.save("memory_1")
        else:
            await controller.program_memory(1)

    async with bed(scenario, model=True) as made:
        idle = await made.sent(stop)
        await made.sent(save_step)
        assert await made.sent(stop) == idle
        await interrupt_save(made, save_step)
        first, second, *released = await made.sent(stop)
        assert first == second and first not in idle
        assert released == idle


# Beds whose save holds a recall key.
SAVES = (
    "superior_sleep:ss350:nordic",
    "rize_home:remedy_iii",
    "calma",
    "easy_rest",
    "starcode_abm5_4:box25",
    "ifit",
)


@pytest.mark.parametrize("scenario", SAVES)
async def test_a_save_that_holds_the_recall_key_recalls_only_when_cut_short(scenario: str) -> None:
    async with bed(scenario, model=scenario in ("calma", "easy_rest")) as made:
        idle = await made.sent(stop)
        await made.sent(save)
        assert await made.sent(stop) == idle
        await interrupt_save(made, save)
        tap, *released = await made.sent(stop)
        assert tap not in idle
        assert released == idle


@pytest.mark.parametrize("scenario", SAVES)
async def test_a_save_that_loses_its_link_may_have_recalled(scenario: str) -> None:
    async with bed(scenario, model=scenario in ("calma", "easy_rest")) as made:
        client = made.controller.client
        asyncio.get_running_loop().call_later(1, setattr, client, "is_connected", False)
        with contextlib.suppress(BedNotConnectedError, ConnectionError):
            await made.sent(save)
        assert made.controller._coordinator.position_started_at is not None
        client.is_connected = True


async def test_a_stop_during_the_last_write_of_a_save_does_not_undo_it() -> None:
    async with bed("ifit") as made:
        idle = await made.sent(stop)
        client, cancel = made.controller.client, made.controller._coordinator.cancel_command
        write = client.write_gatt_char

        async def writing(char: Any, frame: bytes, *args: Any, **kwargs: Any) -> None:
            await write(char, frame, *args, **kwargs)
            if frame == IFIT.frame(IFIT.save_actions["zero_g"]):
                cancel.set()

        client.write_gatt_char = writing
        await made.sent(save)
        assert cancel.is_set()
        cancel.clear()
        assert await made.sent(stop) == idle


async def held(controller: Any) -> None:
    await controller.hold_control(controller.held_control_options[0], 300)


@pytest.mark.parametrize(
    ("scenario", "key"),
    [
        ("star_elevate", head_up),
        ("star_elevate:adjustable_comfort_m1x12", head_up),
        ("star_elevate:adjustable_comfort_m1x12", held),
    ],
)
async def test_a_pair_reopens_the_lift_only_while_flat_may_run(scenario: str, key: Step) -> None:
    async with bed(scenario) as made:
        assert not made.controller.reconnect_for_explicit_stop
        await made.sent(flat)
        assert made.controller.reconnect_for_explicit_stop
        await made.sent(key)
        assert not made.controller.reconnect_for_explicit_stop


async def test_the_cst_release_follows_the_key_as_in_the_app() -> None:
    """The app calls motorStop 100 ms after Head up, which posts its STOPs 100 and 200 ms later."""
    async with bed("okin_cst") as made:
        await made.sent(flat)
        assert await made.sent(stop) == [CST_HEAD_UP, CST_STOP, CST_STOP]
        first, *rest = (at for at, _uuid, _kind, _data in made.recorder.events)
        assert [round(at - first, 1) for at in rest] == [0.2, 0.3]


@pytest.mark.parametrize("motor", [False, True])
@pytest.mark.parametrize(
    ("bed_type", "make", "topology"),
    [
        pytest.param(bed_type, make, topology, id=f"{bed_type}-{topology}")
        for bed_type, make in (
            ("rize_aviada", RizeAviadaController),
            ("easy_rest", EasyRestController),
            ("sleeptone", lambda side: SleeptoneController(side, "box24")),
        )
        for topology in ("sequential", "concurrent")
    ],
)
async def test_a_pair_reopens_a_released_side_whose_position_may_still_run(
    hass: Any, topology: str, motor: bool, bed_type: str, make: Callable[[Any], Any]
) -> None:
    async with beds(hass, topology=topology, connected=False) as made:
        pair, side = made.pair, made.items[0]
        assert pair is not None
        side._bed_type = bed_type
        controller = side._offline_controller = make(side)
        controller.stop_all = AsyncMock()

        async def connect(**kwargs: Any) -> bool:
            if not side.is_connected:
                assert await side.fake_connect(**kwargs)
                side._controller = controller
            return True

        side.async_ensure_connected.side_effect = side.async_connect.side_effect = connect

        async def press() -> None:
            # A side that cannot take the STOP reports it, or has nothing to stop.
            with contextlib.suppress(PairedSideError):
                if motor:
                    await pair.async_stop_motor(
                        lambda ctrl: ctrl.stop_all(), "motor:*", side="left"
                    )
                else:
                    await pair.async_stop_command(side="left")

        with virtual_clock():
            controller._position_started()
            release = CONTROLLER_GESTURE_RELEASE.set(True)
            await press()
            CONTROLLER_GESTURE_RELEASE.reset(release)
            controller.stop_all.assert_not_awaited()
            await press()
            controller.stop_all.assert_awaited_once()


@pytest.mark.parametrize(
    ("make", "released"),
    [(OkinCB35Controller, [STAR_STOP] * 3), (StarElevateController, [STAR_STOP])],
)
async def test_a_failed_pair_movement_lets_go_without_a_stop(
    hass: Any, make: Callable[[Any], Any], released: list[bytes]
) -> None:
    async with beds(hass, topology="concurrent") as made:
        assert made.pair is not None
        left, right = made.items
        sent: list[bytes] = []
        left.client.write_gatt_char = AsyncMock(
            side_effect=lambda _char, data, **_kwargs: sent.append(bytes(data))
        )
        controller = left._controller = left._offline_controller = make(left)
        controller._initialized = True

        async def move(ctrl: Any) -> None:
            if ctrl is not controller:
                raise BleakError("refused")
            controller._position_started()

        with virtual_clock(), pytest.raises(PairedSideError):
            await made.pair.async_execute_controller_command(move)
        assert sent == released
        assert right.client is not None
