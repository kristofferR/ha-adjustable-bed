"""Stored sleep reports of ZLEEP AI, SLEEPONE AI and SE SLEEP: reading, publishing and privacy."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.zleep import nights
from custom_components.adjustable_bed.beds.zleep import state as zleep_state
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import zleep as codec
from custom_components.adjustable_bed.codec import zleep_sleep as wire
from custom_components.adjustable_bed.codec.zleep_sleep import Ask, Reply, Request
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.profiles import zleep as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_data
from custom_components.adjustable_bed.support_bundle import generate_support_bundle
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from scripts.wire_beds.zleep import Sleepone, Zleep, night
from tests.sleepone_vectors import SE_SLEEP_FRAMES
from tests.test_zleep import ADDRESS, Bench, bench, message  # noqa: F401

_LAST = 1_767_044_400
_APPS = {"zleep": {}, "sleepone": {"app_type": "sleepone", "receiver": Sleepone}}


@pytest.fixture(params=_APPS)
def start(bench, request):  # noqa: F811
    """Set up a product in each app."""

    async def run(model: str, **kwargs: Any) -> Bench:
        return await bench(model, **_APPS[request.param], **kwargs)

    return run


def asked(made: Bench) -> list[dict[str, Any]]:
    """The report requests among what was sent."""
    found = []
    for item in made.writes:
        if item["method"] == "control" and isinstance(value := item["params"][0]["value"], str):
            if value.startswith('{"cmd"'):
                found.append(json.loads(value))
    return found


def steps(made: Bench) -> list[tuple[Any, ...]]:
    return [tuple(v for k, v in item.items() if k != "size") for item in asked(made)]


def value(made: Bench, side: str | None, kind: str, beside: str = "") -> Any:
    figure = next(f for f in zleep_state.NIGHT if f.kind == kind)
    return made.coordinator.controller_state.get(zleep_state.night_key(side, figure, beside))


async def look(made: Bench) -> None:
    """Run the coordinator's background read."""
    await made.coordinator.async_execute_controller_query(
        lambda c: c.async_refresh_diagnostics(), skip_disconnect=True
    )


def due(made: Bench) -> None:
    """Let an hour pass since the last check."""
    for memory in made.controller._nights._sleepers.values():
        if memory.checked is not None:
            memory.checked -= nights.CHECK_EVERY_S


# --- Messages --------------------------------------------------------------------


def test_requests_match_the_frozen_messages() -> None:
    frozen = {name: json.loads(frame)["params"][0] for name, (_, frame) in SE_SLEEP_FRAMES.items()
              if "report" in name}
    mattress = codec.Property(9, 1)
    for name, request in {
        "mat-report-count": Request(Ask.COUNT, 0),
        "mat-report-size": Request(Ask.SIZE, 1, 2),
        "mat-report-data-1": Request(Ask.DATA, 1, 2, 0, 5200),
        "mat-report-data-2": Request(Ask.DATA, 1, 2, 400),
    }.items():
        assert request.encode() == frozen[name]["value"]
        assert codec.control(mattress, request.encode()) == (
            SE_SLEEP_FRAMES[name][1].encode() + b"\r\n"
        )
    # ZLEEP AI sends no size with a report's first part.
    assert Request(Ask.DATA, 0, 0, 0).encode() == '{"cmd":"data","bed":0,"rpt":0,"offset":0}'
    # The apps' delete has no counterpart here.
    assert "del" not in list(Ask)


@pytest.mark.parametrize(("text", "reply"), (
    ('{"cmd":"count","bed":0,"count":3}', Reply("count", 0, None, None, 3)),
    ('{"cmd":"size","bed":"1","rpt":"2","size":"5120"}', Reply("size", 1, 2, None, 5120)),
    ('{"cmd":"data","bed":0,"rpt":3,"offset":0,"data":"{"bed":0,"}',
     Reply("data", 0, 3, 0, None, '{"bed":0,')),
    # Whatever the part ends with stays in it.
    ('{"cmd":"data","bed":0,"rpt":3,"offset":9,"data":""a":"b"}"}',
     Reply("data", 0, 3, 9, None, '"a":"b"}')),
    ('{"cmd":"data","bed":0,"rpt":3,"offset":32,"data":""}', Reply("data", 0, 3, 32, None)),
    ('{"cmd":"data","bed":0,"rpt":3,"offset":0,"data":"{\\"bed\\":0,"}',
     Reply("data", 0, 3, 0, None, '{"bed":0,')),
    # An empty part ends a report, so it has to be there.
    ('{"cmd":"data","bed":0,"rpt":3,"offset":32}', None),
    ('{"cmd":"del","bed":0}', None), ("[]", None), ("", None), ('{"cmd":"data","data":"x', None),
))
def test_replies(text: str, reply: Reply | None) -> None:
    assert wire.parse_reply(text) == reply


def test_the_night_a_report_begins_with() -> None:
    assert wire.in_bed_time('{"bed":0,"inbedTime":1700000000,') == 1_700_000_000
    # A number cut off at the end of a part may go on in the next.
    assert wire.in_bed_time('{"bed":0,"inbedTime":17000') is None


@pytest.mark.parametrize("text", (
    "", "[]", '{"inbedTime":1', '{"outbedTime":9}', '{"inbedTime":0,"outbedTime":9}',
    '{"inbedTime":"x","outbedTime":9}',
))
def test_a_report_without_a_night_is_refused(text: str) -> None:
    for strict in (True, False):
        assert wire.parse_report(text, 0, len(text), strict=strict) is None


@pytest.mark.parametrize(("text", "size"), (
    # Another side, another length, no end, an end before the start.
    ('{"bed":0,"type":0,"inbedTime":5,"outbedTime":9}', None),
    ('{"inbedTime":5,"outbedTime":9}', 40),
    ('{"inbedTime":5}', None), ('{"inbedTime":5,"outbedTime":0}', None),
))
def test_only_zleep_ai_is_strict_about_a_report(text: str, size: int | None) -> None:
    size = len(text) if size is None else size
    assert wire.parse_report(text, 1, size, strict=app.ZLEEP.report_strict) is None
    assert wire.parse_report(text, 1, size, strict=app.SLEEPONE.report_strict) is not None
    good = '{"inbedTime":"5","outbedTime":9}'
    assert wire.parse_report(good, 1, len(good), strict=True) is not None


# --- Reading and publishing --------------------------------------------------------


@pytest.mark.parametrize(("model", "sides"), (
    ("a12", ("left", "right")), ("a8", ("left", "right")), ("a6", ("left",)),
    ("p1", (None,)), ("p2", (None,)),
))
async def test_every_sleepers_last_night_is_published(start, model, sides) -> None:
    made = await start(model)
    for bed, side in enumerate(sides):
        begun = _LAST + 600 * bed
        times = {"bedtime": 0, "sleep_start": 900, "sleep_end": 27900, "getting_up_time": 28800}
        for kind, offset in times.items():
            assert value(made, side, kind) == datetime.fromtimestamp(begun + offset, UTC)
        assert {
            kind: value(made, side, kind) for kind in (f.kind for f in zleep_state.NIGHT)
            if kind not in times
        } == {
            # Durations are stored in seconds and shown in minutes.
            "sleep_duration": 420, "total_time_in_bed": 480, "time_to_fall_asleep": 15,
            "time_to_rem_sleep": 90, "deep_sleep_time": 80, "moderate_sleep_time": 130,
            "light_sleep_time": 120, "rem_sleep_time": 90, "awake_time": 30,
            "sleep_efficiency": 88, "times_awake": 3, "times_out_of_bed": 1,
            "average_heart_rate": 57, "average_breathing_rate": 14, "heart_rate_variability": 42,
            "night_body_movements": 36, "fatigue": 35, "score": 84,
        }
        assert value(made, side, "average_heart_rate", "minimum") == 49
        assert value(made, side, "deep_sleep_time", "percent") == 18
        assert value(made, side, "score", "level") == "B"
        prefix = "zleep" if side is None else f"zleep_{side}"
        assert float(made.state("sensor", f"{prefix}_sleep_report_score")) == 84
        shown = made.state("sensor", f"{prefix}_sleep_report_sleep_start")
        assert datetime.fromisoformat(shown).timestamp() == begun + 900


async def test_a_bed_without_reports_has_none_of_it(start) -> None:
    made = await start("k1")
    await look(made)
    assert asked(made) == []
    assert not any("sleep_report" in key for d in ("sensor", "button") for key in made.keys(d))


@pytest.mark.parametrize("newest", (1, 2))
async def test_the_newest_report_is_read_from_either_end(start, newest) -> None:
    def reorder(device: Zleep) -> None:
        if newest == 1:
            device.nights[0].reverse()

    made = await start("p1", change=reorder)
    assert value(made, None, "score") == 84
    due(made)
    made.device.nights[0].insert(0 if newest == 1 else 2, night(0, _LAST + 86400, 90))
    made.writes.clear()
    await look(made)
    assert value(made, None, "score") == 90
    # The middle report is never asked for, and nothing is ever deleted.
    assert {item.get("rpt") for item in asked(made)} == {None, 1, 3}
    assert {item["cmd"] for item in asked(made)} == {"count", "size", "data"}


async def test_a_known_report_is_not_read_again(start) -> None:
    made = await start("p1", mode=const.CONNECTION_MODE_RELEASE)
    first = made.controller
    for _ in range(3):
        await made.drop()
        assert await made.coordinator.async_connect()
        await look(made)
    assert made.controller is not first
    assert asked(made) == [] and value(made, None, "score") == 84
    # After an hour the start of the reports tells that nothing is new.
    due(made)
    made.writes.clear()
    await look(made)
    assert steps(made) == [
        ("count", 0), ("size", 0, 2), ("data", 0, 2, 0), ("size", 0, 1), ("data", 0, 1, 0),
    ]


async def test_a_reload_shows_the_night_again(start) -> None:
    made = await start("p1")
    assert await made.hass.config_entries.async_reload(made.entry.entry_id)
    await made.hass.async_block_till_done()
    assert await made.coordinator.async_connect()
    assert value(made, None, "score") == 84


async def test_a_lost_link_goes_on_where_it_stopped(start) -> None:
    made = await start("p1")
    due(made)
    made.device.nights[0].append(night(0, _LAST + 86400, 90))
    made.writes.clear()

    async def gate(item: dict[str, Any]) -> None:
        if asked(made) and asked(made)[-1].get("offset") == 800:
            made.gate = None
            await made.drop()

    made.gate = gate
    await asyncio.gather(look(made), return_exceptions=True)
    assert value(made, None, "score") == 84
    made.writes.clear()
    assert await made.coordinator.async_connect()
    await look(made)
    assert steps_of_first_connection(made)[-6:] == [
        ("count", 0), ("size", 0, 3), ("size", 0, 1), ("data", 0, 3, 800), ("data", 0, 3, 1200),
        ("data", 0, 3, 1467),
    ]
    assert value(made, None, "score") == 90


async def test_an_old_download_is_not_continued(start) -> None:
    """The device may have stored another night under the same number since."""
    made = await start("p1")
    memory = made.controller._nights._sleepers[None]
    memory.count = 2
    memory.downloads[2] = nights.Download(2, 1467, text="another report")
    memory.begun = asyncio.get_running_loop().time() - nights.CHECK_EVERY_S
    made.device.nights[0][1] = night(0, _LAST + 86400, 90)
    due(made)
    await look(made)
    assert value(made, None, "score") == 90


# --- Giving way ------------------------------------------------------------------


def _hold_back(made: Bench) -> tuple[asyncio.Event, Any]:
    """Leave the next report request without its reply."""
    waiting, answer = asyncio.Event(), made.device._stored_night

    def silent(*_args: Any) -> None:
        waiting.set()

    made.device._stored_night = silent
    return waiting, answer


@pytest.mark.parametrize("by_button", (False, True))
async def test_a_command_goes_before_the_rest_of_a_report(
    start, by_button, entity_registry_enabled_by_default
) -> None:
    made = await start("p1")
    due(made)
    made.device.nights[0].append(night(0, _LAST + 86400, 90))
    waiting, answer = _hold_back(made)
    if by_button:
        read = made.hass.async_create_task(made.hass.services.async_call(
            "button", "press", {"entity_id": made.entity("button", "zleep_read_sleep_report")},
            blocking=True,
        ))
    else:
        read = made.hass.async_create_task(made.coordinator.async_execute_controller_query(
            lambda c: c.async_refresh_diagnostics(), skip_disconnect=True
        ))
    await waiting.wait()
    made.writes.clear()
    # Well inside the five seconds a reply may take.
    async with asyncio.timeout(2):
        await made.hass.services.async_call(
            "select", "select_option",
            {"entity_id": made.entity("select", "zleep_pillow_mode"), "option": "breath"},
            blocking=True,
        )
    assert made.sent()[0] == (5, 1, 4)
    await asyncio.gather(read, return_exceptions=True)
    made.device._stored_night = answer
    await look(made)
    assert value(made, None, "score") == 90


async def test_stop_ends_a_read_that_was_asked_for(start) -> None:
    made = await start("a6")
    waiting, answer = _hold_back(made)
    read = asyncio.create_task(made.coordinator.async_execute_controller_command(
        lambda c: c.read_nights(), cancel_running=False
    ))
    await waiting.wait()
    async with asyncio.timeout(2):
        # A mattress has no motor to stop, but the read ends all the same.
        with pytest.raises(ServiceValidationError):
            await made.coordinator.async_stop_command()
    await asyncio.gather(read, return_exceptions=True)
    made.device._stored_night = answer
    assert value(made, "left", "score") == 84


async def test_the_button_looks_without_waiting_for_the_hour(
    start, entity_registry_enabled_by_default
) -> None:
    made = await start("p2")
    made.device.nights[0].append(night(0, _LAST + 86400, 90))
    await made.do("button", "press", "zleep_read_sleep_report")
    assert value(made, None, "score") == 90


# --- Nothing, too little and nonsense ------------------------------------------------


async def test_no_report_yet_is_unknown(start) -> None:
    made = await start("p1", change=lambda device: device.nights[0].clear())
    assert steps_of_first_connection(made) == [("count", 0)]
    assert made.state("sensor", "zleep_sleep_report_score") == "unknown"
    # A night the app deleted from the bed stays the last one known.
    made.device.nights[0].append(night(0, _LAST, 84))
    due(made)
    await look(made)
    made.device.nights[0].clear()
    due(made)
    await look(made)
    assert value(made, None, "score") == 84


def steps_of_first_connection(made: Bench) -> list[tuple[Any, ...]]:
    frames = [bytes(call.args[1]) for call in made.client.write_gatt_char.call_args_list]
    made.writes[:] = [json.loads(frame) for frame in frames if frame[:1] == b"{"]
    return steps(made)


@pytest.mark.parametrize("text", (
    # Cut off, from the future, no report at all.
    night(0, _LAST + 86400, 90)[:-1],
    night(0, _LAST + 86400 * 5000, 90), "x" * 1200,
), ids=("cut", "future", "noise"))
async def test_a_broken_report_changes_nothing(start, text) -> None:
    made = await start("p1")
    due(made)
    made.device.nights[0].append(text)
    await look(made)
    memory = made.controller._nights._sleepers[None]
    assert value(made, None, "score") == 84 and memory.checked is not None
    assert not memory.downloads


async def test_a_broken_newest_report_leaves_the_other_end(start) -> None:
    def spoil(device: Zleep) -> None:
        device.nights[0][1] = device.nights[0][1][:-1]

    made = await start("p1", change=spoil)
    assert value(made, None, "score") == 71


@pytest.mark.parametrize("last", (0, 1200))
async def test_a_newest_report_that_falls_silent_leaves_the_other_end(
    start, monkeypatch, last
) -> None:
    """Also when all its text came and only the empty part that ends it did not."""
    made = await start("p1")
    memory = made.controller._nights._sleepers[None]
    memory.night = None
    due(made)
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    answer = made.device._stored_night

    def falls_silent(key: Any, request: str, notify: Any) -> None:
        fields = json.loads(request)
        if fields.get("rpt") != 2 or fields.get("offset", 0) <= last:
            answer(key, request, notify)

    made.device._stored_night = falls_silent
    for _ in range(2):
        await look(made)
    # The other end answers, but whoever asked still hears that the newest did not.
    with pytest.raises(HomeAssistantError):
        await made.coordinator.async_execute_controller_command(lambda c: c.read_nights())
    assert value(made, None, "score") == 71 and memory.checked is not None


async def test_an_earlier_silence_does_not_spoil_a_good_answer(start) -> None:
    made = await start("a8", change=lambda device: [n.clear() for n in device.nights.values()])
    made.controller._nights._sleepers["left"].silences[0] = 1
    made.controller._nights._sleepers["left"].begun = asyncio.get_running_loop().time()
    made.device.nights[1].append(night(1, _LAST, 84))
    await made.coordinator.async_execute_controller_command(lambda c: c.read_nights())
    assert value(made, "right", "score") == 84


def _deaf(made: Bench, monkeypatch: Any, ignores: Any) -> Any:
    """Leave the report requests ``ignores`` picks without an answer; return what undoes it."""
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    answer = made.device._stored_night

    def some(key: Any, request: str, notify: Any) -> None:
        if not ignores(json.loads(request)):
            answer(key, request, notify)

    made.device._stored_night = some

    def undo() -> None:
        made.device._stored_night = answer

    return undo


def _forget_nights(made: Bench) -> None:
    for side, memory in made.controller._nights._sleepers.items():
        memory.night = None
        made.controller._nights._publish(side, {})
    due(made)
    made.writes.clear()


@pytest.mark.parametrize("ask", ("size", "data"))
@pytest.mark.parametrize(("silent", "shown"), ((1, 84), (2, 71)))
async def test_a_silent_end_does_not_hold_back_the_other(
    start, monkeypatch, silent, shown, ask
) -> None:
    made = await start("p1")
    _forget_nights(made)
    undo = _deaf(made, monkeypatch, lambda r: r["cmd"] == ask and r["rpt"] == silent)
    await look(made)
    # Shown at once, while the silent end still has tries left.
    assert value(made, None, "score") == shown
    memory = made.controller._nights._sleepers[None]
    checked = memory.checked
    for _ in range(2):
        await look(made)
    assert memory.checked != checked and value(made, None, "score") == shown
    # The next check hears both ends and settles on the latest night.
    undo()
    due(made)
    await look(made)
    assert value(made, None, "score") == 84


async def test_an_end_that_answers_later_corrects_the_night(start, monkeypatch) -> None:
    made = await start("p1")
    _forget_nights(made)
    undo = _deaf(made, monkeypatch, lambda r: r.get("rpt") == 2)
    await look(made)
    assert value(made, None, "score") == 71
    undo()
    await look(made)
    assert value(made, None, "score") == 84


@pytest.mark.parametrize("other", ("cut", "small", "silent"))
async def test_an_end_of_no_use_leaves_the_readable_one(start, monkeypatch, other) -> None:
    """Whichever end is broken, refused for its size or silent."""
    for broken in (0, 1):
        made = await start("p1")
        good = made.device.nights[0][1 - broken]
        if other == "cut":
            made.device.nights[0][broken] = made.device.nights[0][broken][:-1]
        elif other == "small":
            made.device.nights[0][broken] = "{}"
        else:
            _deaf(made, monkeypatch, lambda r, n=broken + 1: r.get("rpt") == n)
        _forget_nights(made)
        await look(made)
        assert value(made, None, "score") == json.loads(good)["sleepQualityScore"]
        await made.hass.config_entries.async_remove(made.entry.entry_id)


async def test_a_link_lost_between_the_ends_reads_the_other_next(start) -> None:
    made = await start("p1")
    _forget_nights(made)

    async def gate(item: dict[str, Any]) -> None:
        if asked(made) and asked(made)[-1].get("rpt") == 1:
            made.gate = None
            await made.drop()

    made.gate = gate
    await asyncio.gather(look(made), return_exceptions=True)
    assert await made.coordinator.async_connect()
    await look(made)
    assert value(made, None, "score") == 84


@pytest.mark.parametrize("answers", (True, False))
async def test_a_single_report(start, monkeypatch, answers) -> None:
    made = await start("p1", change=lambda device: device.nights[0].pop(0))
    _forget_nights(made)
    if not answers:
        _deaf(made, monkeypatch, lambda r: r["cmd"] != "count")
    for _ in range(3):
        await look(made)
    memory = made.controller._nights._sleepers[None]
    assert memory.checked is not None and memory.begun < 0
    assert (memory.night is not None) is answers


@pytest.mark.parametrize("deaf", (0, 1))
@pytest.mark.parametrize("ask", ("count", "size", "data"))
async def test_a_silent_sleeper_does_not_hold_back_the_other(
    start, monkeypatch, deaf, ask
) -> None:
    made = await start("a12")
    _forget_nights(made)
    _deaf(made, monkeypatch, lambda r: r["bed"] == deaf and r["cmd"] == ask)
    await look(made)
    sleepers = list(made.controller._nights._sleepers.values())
    assert sleepers[1 - deaf].night is not None and sleepers[deaf].night is None


async def test_a_read_that_breaks_off_says_so(start, monkeypatch) -> None:
    """An answered part in between does not hide the silence after it."""
    made = await start("p1")
    made.device.nights[0].append(night(0, _LAST + 86400, 90))
    memory = made.controller._nights._sleepers[None]
    memory.silences[3], memory.begun = 1, asyncio.get_running_loop().time()
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    answer = made.device._stored_night
    made.device._stored_night = lambda key, request, notify: (
        None if json.loads(request).get("offset") else answer(key, request, notify)
    )
    with pytest.raises(HomeAssistantError):
        await made.coordinator.async_execute_controller_command(lambda c: c.read_nights())


async def test_missing_and_empty_figures_are_unknown(start) -> None:
    record = json.loads(night(0, _LAST + 86400, 90))
    del record["deepSleepDuration"], record["sleepLevel"]
    record |= {
        "asleepTime": 0, "avgHR": 0, "minHR": 0, "avgBR": "14.6", "fatigue": None,
        "sleepDuration": -1, "awakeTime": 10**30, "timeAxis": [0] * 200,
    }
    made = await start("p1")
    due(made)
    made.device.nights[0].append(json.dumps(record, separators=(",", ":")))
    await look(made)
    unknown = ("deep_sleep_time", "sleep_start", "average_heart_rate", "fatigue", "sleep_duration", "sleep_end")
    assert [value(made, None, kind) for kind in unknown] == [None] * 6
    assert value(made, None, "average_heart_rate", "minimum") is None
    assert value(made, None, "score", "level") is None
    assert (value(made, None, "score"), value(made, None, "average_breathing_rate")) == (90, 14)


async def test_a_report_too_small_for_the_app_is_skipped(bench) -> None:  # noqa: F811
    small = '{"bed":0,"inbedTime":1767130800,"outbedTime":1767159600,"sleepQualityScore":90}'
    for kind, score in (("zleep", 90), ("sleepone", 84)):
        made = await bench("p1", **_APPS[kind])
        due(made)
        made.device.nights[0].append(small)
        await look(made)
        assert value(made, None, "score") == score
        await made.hass.config_entries.async_remove(made.entry.entry_id)


async def test_a_silent_device_is_left_alone_after_three_tries(start, monkeypatch) -> None:
    made = await start("a8")
    due(made)
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    made.device._stored_night = lambda *_: None
    made.writes.clear()
    # Somebody who asks for it hears about it.
    with pytest.raises(HomeAssistantError):
        await made.coordinator.async_execute_controller_command(lambda c: c.read_nights())
    due(made)
    for memory in made.controller._nights._sleepers.values():
        memory.start_over()
    made.writes.clear()
    # Each side gets three tries, one in every pass.
    for _ in range(8):
        await look(made)
    assert steps(made) == [("count", 0), ("count", 1)] * 3
    assert value(made, "left", "score") == 84


async def test_one_side_without_answers_does_not_hold_back_the_other(start, monkeypatch) -> None:
    """Its count still comes, so only the parts tell that nothing gets through."""
    made = await start("a8")
    due(made)
    for bed in (0, 1):
        made.device.nights[bed].append(night(bed, _LAST + 86400, 90))
    monkeypatch.setattr(app, "REPLY_TIMEOUT_S", 0)
    answer = made.device._stored_night

    def left_is_deaf(key: Any, request: str, notify: Any) -> None:
        fields = json.loads(request)
        if fields["bed"] or fields["cmd"] != "data":
            answer(key, request, notify)

    made.device._stored_night = left_is_deaf
    for _ in range(4):
        await look(made)
    assert (value(made, "left", "score"), value(made, "right", "score")) == (84, 90)


# --- Privacy ------------------------------------------------------------------------


async def test_a_night_stays_out_of_every_log_and_export(start, caplog) -> None:
    caplog.set_level("DEBUG")
    made = await start("a12", mode=const.CONNECTION_MODE_ALWAYS)
    seen: list[bytes] = []
    made.controller.set_raw_notify_callback(lambda _uuid, data: seen.append(data))
    # Also an acknowledgement or an error that repeats the text.
    for name, code in (("control_reply", 0), ("event", -4004)):
        params = [{"siid": 9, "piid": 1, "code": code, "value": '{"cmd":"data"'}]
        made.receive(None, bytearray(json.dumps({"method": name, "params": params}).encode()))
    # Values no other part of the bed uses.
    text = night(0, 1_767_131_971, 97)
    made.device.nights[0].append(text)
    due(made)
    await look(made)
    await made.hass.async_block_till_done()
    assert value(made, "left", "score") == 97
    assert not any(b"cmd" in data for data in seen)

    diagnostics = await async_get_config_entry_diagnostics(made.hass, made.entry)
    bundle = await generate_support_bundle(
        made.hass, address=ADDRESS, capture_duration=0, include_logs=False,
        coordinator=made.coordinator, entry=made.entry,
    )
    trace = list(made.coordinator.command_trace)
    begun = datetime.fromtimestamp(1_767_131_971, UTC)
    for name, exported in (
        ("log", caplog.text), ("diagnostics", json.dumps(diagnostics, default=str)),
        ("bundle", json.dumps(bundle, default=str)), ("trace", json.dumps(trace, default=str)),
    ):
        for private in (
            "1767131971", "inbedTime", "sleepQualityScore", text[:60], begun.isoformat(),
            begun.isoformat(sep=" "), text[:40].encode().hex(),
        ):
            assert private not in exported, (name, private)
    state = made.coordinator.controller_state
    mine = {key: item for key, item in state.items() if "sleep_report" in key}
    assert len(mine) == 2 * sum(1 + len(figure.beside) for figure in zleep_state.NIGHT)
    assert all(str(item).startswith("<") for item in redact_data(mine).values())


async def test_a_raw_capture_and_the_bluetooth_logs_hide_a_report(hass) -> None:
    part = night(0, _LAST, 84)[:400]
    frame = message("event", (9, 1, f'{{"cmd":"data","bed":0,"rpt":1,"offset":0,"data":"{part}"}}'))
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    for channel in codec.ROLES.values():
        await runner._handle_notification(channel, frame)
    assert {item.data_hex for item in runner._notifications} == {REDACTED}
    for line in (
        f"received D-Bus signal: PropertiesChanged {{'Value': <dbus_fast.signature.Variant ('ay', {frame!r})>}}",
        f"Received notification from characteristic: {bytearray(frame)!r}",
        f"Write Characteristic {codec.IO}: {frame!r}",
    ):
        assert "inbedTime" not in sanitize_log_message(line)


async def test_a_request_leaves_no_trace(start) -> None:
    made = await start("p1")
    due(made)
    before = len(made.coordinator.command_trace)
    made.writes.clear()
    await look(made)
    others = len(made.writes) - len(asked(made))
    assert asked(made) and len(made.coordinator.command_trace) == before + others
    frame = codec.control(codec.Property(7, 1), Request(Ask.SIZE, 0, 3).encode())
    assert made.controller.loggable_hex(frame) == "**REDACTED**"


async def test_removing_the_bed_forgets_its_nights(start) -> None:
    made = await start("p1")
    sleepers = made.controller._nights._sleepers
    await made.hass.config_entries.async_remove(made.entry.entry_id)
    from custom_components.adjustable_bed.app_session import app_session

    fresh = app_session(made.hass, ADDRESS, ("zleep_nights", "p1"), dict, exclusive=False)
    assert fresh is not sleepers and not fresh
