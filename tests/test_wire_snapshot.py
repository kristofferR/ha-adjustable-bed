"""Guard the bytes every bed controller writes to the wire.

``scripts/wire_snapshot.py`` drives each bed type, protocol variant and app
profile route through the real controller factory and records the characteristic,
bytes, write mode, order and virtual timing of every GATT write, subscription,
read and pairing, on stored GATT layouts. The committed snapshot is the contract
for the v5 protocol-split refactors (#742): a refactor that moves code between
codecs and profiles must keep this test green without touching it. A deliberate wire change (a bug fix) regenerates them in the same PR:

    uv run --no-sync python scripts/wire_snapshot.py
"""

from __future__ import annotations

import asyncio
import difflib
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_store

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "wire_snapshot.py"
CAPTURE_PARTS = 8


def _load_tool():
    spec = importlib.util.spec_from_file_location("wire_snapshot", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module", params=("0", "1"))
def wire_catalog(request):
    hash_seed = request.param
    listed = subprocess.run(
        [sys.executable, str(SCRIPT), "--probe", "--list"],
        env={**os.environ, "PYTHONHASHSEED": hash_seed},
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert listed.returncode == 0, listed.stderr
    ids = sorted(listed.stdout.splitlines())
    committed = wire_store.load()
    assert len(ids) == len(set(ids)), "Duplicate wire scenario ids"
    assert set(ids) == set(committed["scenarios"]), "Wire catalog and committed scenarios differ"
    return hash_seed, ids, committed


@pytest.mark.parametrize("part", range(CAPTURE_PARTS))
def test_wire_bytes_match_committed_snapshot(wire_catalog, part: int) -> None:
    # Bound each case's work while covering the entire catalog under each seed.
    # Each part runs as one subprocess, so the parts spread over workers and shards.
    hash_seed, ids, committed = wire_catalog
    selected = ids[part::CAPTURE_PARTS]
    assert selected, "Empty wire capture part"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--probe", "--only", *selected],
        env={**os.environ, "PYTHONHASHSEED": hash_seed},
        stdout=subprocess.PIPE,
        stderr=None if os.environ.get("WIRE_SNAPSHOT_VERBOSE") else subprocess.PIPE,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode == 0, (
        f"Wire capture failed for hash seed {hash_seed}:\n"
        + result.stdout[-6000:]
        + (result.stderr or "")[-2000:]
    )
    scenarios = {sid: committed["scenarios"][sid] for sid in selected}
    used_chars = {
        write[1]
        for scenario in scenarios.values()
        for command in scenario["commands"].values()
        for write in command.get("writes", [])
    }
    fresh = json.loads(result.stdout)
    assert fresh["schema"] == committed["schema"]
    assert fresh["capture"] == committed["capture"]
    assert fresh["chars"] == {k: v for k, v in committed["chars"].items() if k in used_chars}
    assert fresh["scenarios"].keys() == scenarios.keys()
    # Limit diagnostic output and diff work to the first failing scenario.
    for sid, expected in scenarios.items():
        actual = fresh["scenarios"][sid]
        if json.dumps(actual) == json.dumps(expected):
            continue
        diff = difflib.unified_diff(
            json.dumps(expected, indent=2).splitlines(), json.dumps(actual, indent=2).splitlines(),
            "committed", "fresh", n=0, lineterm="",
        )
        pytest.fail(
            f"Wire snapshot changed for {sid}. Review the diff before regenerating with "
            "`uv run --no-sync python scripts/wire_snapshot.py`:\n"
            + "\n".join(line[:240] for _, line in zip(range(20), diff, strict=False))
        )


@pytest.fixture(scope="module")
def recorded_ids() -> list[str]:
    # Family additions are valid even before promotion to the shared index.
    return sorted(wire_store.load()["scenarios"])


@pytest.mark.parametrize("part", range(CAPTURE_PARTS))
def test_recorded_plan_replays_without_capture_inputs(recorded_ids: list[str], part: int) -> None:
    """Replay the committed artifact independently of capture and the hash-seed runs."""
    selected = recorded_ids[part::CAPTURE_PARTS]
    assert selected
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--replay", "--only", *selected],
        env={**os.environ, "PYTHONHASHSEED": "0"},
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stdout[:4000] + result.stderr[-2000:]


@pytest.mark.parametrize("hash_seed", ("0", "1"))
@pytest.mark.parametrize("verbose", [False, True])
@pytest.mark.parametrize("returncode", [0, 1])
def test_wire_subprocess_diagnostic_routing(monkeypatch, verbose, returncode, hash_seed) -> None:
    if verbose:
        monkeypatch.setenv("WIRE_SNAPSHOT_VERBOSE", "1")
    else:
        monkeypatch.delenv("WIRE_SNAPSHOT_VERBOSE", raising=False)
    stderr = None if verbose else "snapshot stderr"
    committed = {"schema": 4, "capture": {}, "chars": {}, "scenarios": {"one": {"commands": {}}}}
    stdout = "snapshot stdout" if returncode else json.dumps(committed)
    run = Mock(return_value=subprocess.CompletedProcess([], returncode, stdout, stderr))
    monkeypatch.setattr(subprocess, "run", run)

    if returncode:
        with pytest.raises(AssertionError, match="snapshot stdout") as error:
            test_wire_bytes_match_committed_snapshot((hash_seed, ["one"], committed), 0)
        assert ("snapshot stderr" in str(error.value)) is (not verbose)
    else:
        test_wire_bytes_match_committed_snapshot((hash_seed, ["one"], committed), 0)

    run.assert_called_once_with(
        [sys.executable, str(SCRIPT), "--probe", "--only", "one"],
        env={**os.environ, "PYTHONHASHSEED": hash_seed},
        stdout=subprocess.PIPE,
        stderr=None if verbose else subprocess.PIPE,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


def test_existing_snapshot_has_canonical_rendering_without_capture() -> None:
    """Appending accepted captures must retain the renderer's canonical order."""
    for family in wire_store.read_index()["families"]:
        path = wire_store.family_path(wire_store.SNAPSHOT_DIR, family)
        stored = wire_store.load(family=family)
        assert wire_store.render(
            wire_store.expand(stored), previous=stored["chars"]
        ) == path.read_text(encoding="utf-8"), family


async def test_replay_uses_saved_inputs_and_detects_changed_publications(monkeypatch) -> None:
    tool = _load_tool()
    snapshot = wire_store.load(family="fsm_relax")
    sid = "caresse_limoss"
    snapshot["scenarios"] = {sid: snapshot["scenarios"][sid]}
    forbidden = Mock(side_effect=AssertionError("replay accessed capture inputs"))
    monkeypatch.setattr(tool, "build_scenarios", forbidden)
    monkeypatch.setattr(tool, "_base_entry_data", forbidden)
    monkeypatch.setattr(tool, "plan_commands", forbidden)
    monkeypatch.setattr(tool, "_preparation", forbidden)
    monkeypatch.setattr(tool, "capture_client", forbidden)
    monkeypatch.setattr(tool.FakeClient, "__init__", forbidden)
    monkeypatch.setattr(tool, "load_inputs", forbidden)
    assert await tool.replay(snapshot) == {}
    snapshot["scenarios"][sid]["info"]["published"][0][-1] = "incorrect publication"
    assert "published" in (await tool.replay(snapshot))[sid]
    forbidden.assert_not_called()


async def test_both_instants_ignore_and_restore_the_callers_time_zone() -> None:
    from zoneinfo import ZoneInfo

    from homeassistant.util import dt as dt_util

    tool = _load_tool()
    snapshot = wire_store.load(family="sonicsleep")
    previous = dt_util.get_default_time_zone()
    caller = ZoneInfo("Asia/Kathmandu")
    try:
        dt_util.set_default_time_zone(caller)
        assert await tool.replay(snapshot, ["sonicsleep"]) == {}
        assert dt_util.get_default_time_zone() == caller
    finally:
        dt_util.set_default_time_zone(previous)


async def test_app_memory_survives_reopening_but_starts_empty_at_each_instant() -> None:
    from homeassistant.helpers.storage import Store

    tool = _load_tool()
    hass = tool.Coordinator("jensen", None, {}).hass
    for _ in range(2):
        with tool.deterministic_process_state(memory_store=True):
            store = Store(hass, 1, "positions")
            assert await store.async_load() is None
            positions = {"1": [123, 45]}
            await store.async_save(positions)
            positions["1"][0] = 0
            reopened = Store(hass, 1, "positions")
            assert await reopened.async_load() == {"1": [123, 45]}
            assert await Store(hass, 1, "other").async_load() is None


async def test_recorded_link_drop_and_read_value() -> None:
    tool = _load_tool()
    clock = tool.FakeClock()
    recorder = tool.Recorder(clock)
    events = [[0, 1, "value", "status", "01"], [80, 2, "disconnect", "-", ""]]
    client = tool.ReplayClient(recorder, {"pool": ["status"]}, events)
    with tool.virtual_time(clock):
        clock.begin_phase()
        assert await client.read_gatt_char("status") == b"\x01"
        await client.write_gatt_char("status", b"\x02")
        assert client.is_connected
        await asyncio.sleep(0.1)
        assert not client.is_connected
        assert recorder.device == events


@pytest.mark.parametrize("second", [False, True])
async def test_loop_and_controller_deadlines_use_distinct_clock_origins(second: bool) -> None:
    """The loop keeps sub-microsecond precision while the controller sees Unix time."""
    from freezegun import freeze_time

    tool = _load_tool()
    instant = tool.capture_settings()["instants"][int(second)]
    with freeze_time(instant["utc"], real_asyncio=True) as frozen:
        clock = tool.FakeClock(frozen, second=second)
        with tool.virtual_time(clock):
            loop = asyncio.get_running_loop()
            epoch = int(clock.local_start.timestamp())
            assert (loop.time(), time.monotonic()) == (0.0, epoch)
            await asyncio.sleep(1.0000007)
            assert loop.time() == 1.0000007
            assert time.monotonic() == epoch + 1 + 1e-6
            assert time.monotonic_ns() == (epoch + 1) * 1_000_000_000 + 1000


async def test_virtual_clock_orders_sleeps_and_timeouts() -> None:
    """Timeouts fire at their own deadline, after runnable work, and sleeps wake in order."""
    tool = _load_tool()
    clock = tool.FakeClock()
    woke: list[str] = []
    real_timeout_at = asyncio.timeout_at

    async def sleeper(name: str, delay: float) -> None:
        await asyncio.sleep(delay)
        woke.append(name)

    async def noop() -> None:
        return None

    async def busy_then_return() -> str:
        await asyncio.sleep(0.9)
        await asyncio.gather(*(asyncio.ensure_future(noop()) for _ in range(100)))
        return "done"

    with tool.virtual_time(clock):
        await asyncio.gather(sleeper("late", 0.5), sleeper("early", 0.2))
        assert woke == ["early", "late"]
        assert clock.now == 0.5

        # Runnable work inside the body must not trigger the timeout.
        assert await asyncio.wait_for(busy_then_return(), 1) == "done"
        async with asyncio.timeout(1):
            assert await busy_then_return() == "done"
        async with asyncio.timeout_at(asyncio.get_running_loop().time() + 1) as budget:
            assert await busy_then_return() == "done"
        assert not budget.expired()
        async with asyncio.timeout_at(None):
            await asyncio.sleep(0.1)

        # An inner timeout that fires first is handled before an outer one can fire.
        inner_fired = False
        async with asyncio.timeout(1):
            try:
                await asyncio.wait_for(asyncio.Event().wait(), 0.08)
            except TimeoutError:
                inner_fired = True
        assert inner_fired

        # A pending background sleep does not delay a timeout past its own deadline.
        background = asyncio.ensure_future(asyncio.sleep(5))
        start = clock.now
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.sleep(10), 1)
        assert clock.now == start + 1
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(1):
                await asyncio.sleep(10)
        assert clock.now == start + 2
        with pytest.raises(TimeoutError):
            async with asyncio.timeout_at(asyncio.get_running_loop().time() + 1) as budget:
                await asyncio.sleep(10)
        assert budget.expired()
        assert clock.now == start + 3

        # ``asyncio.wait`` and ``call_later`` run on the same clock.
        done, pending = await asyncio.wait({asyncio.ensure_future(asyncio.sleep(10))}, timeout=1)
        assert not done and len(pending) == 1 and clock.now == start + 4
        pending.pop().cancel()
        fired: list[float] = []
        asyncio.get_running_loop().call_later(2, lambda: fired.append(clock.now))
        await asyncio.sleep(3)
        assert fired == [start + 6]
        background.cancel()

    assert asyncio.timeout_at is real_timeout_at


async def test_clock_waits_for_callbacks_and_uncollected_results() -> None:
    """A completed wait_for is runnable even before its caller polls again."""
    tool = _load_tool()
    clock = tool.FakeClock()
    with tool.virtual_time(clock):
        loop = asyncio.get_running_loop()
        result = loop.create_future()

        def finish_after(turns: int) -> None:
            if turns:
                loop.call_soon(finish_after, turns - 1)
            else:
                result.set_result("done")

        # Complete the future immediately before the earlier timer's turn.
        loop.call_soon(finish_after, 7)
        timer = asyncio.create_task(asyncio.sleep(1))
        assert await asyncio.wait_for(result, 5) == "done"
        assert clock.now == 0 and not timer.done()
        await timer
        assert clock.now == 1
        assert await asyncio.wait_for(asyncio.sleep(1, "tie"), 1) == "tie"
        assert clock.now == 2

        # A controller test may install its own clock inside a module fixture.
        inner = tool.FakeClock()
        with tool.virtual_time(inner):
            await asyncio.create_task(asyncio.sleep(0.25))
        await asyncio.sleep(0.5)
        assert (clock.now, inner.now) == (2.5, 0.25)


def test_background_reads_map_to_the_right_operation_at_equal_times() -> None:
    """Reconstruct operation order using the fixture alone, including simultaneous reads."""
    snapshot = wire_store.load()

    def expand(row):
        for _, uuid, kind, _, count, _ in row.get("writes", []):
            for _ in range(count):
                yield kind, snapshot["chars"][uuid]

    for sid, scenario in snapshot["scenarios"].items():
        commands = scenario["commands"]
        if "background" not in commands:
            continue
        operations = []
        for name, row in commands.items():
            if name != "background":
                operations.extend(expand(commands[row["as"]] if row["status"] == "same" else row))
        background = commands["background"]
        for index, operation in zip(background["operation_ids"], expand(background), strict=True):
            operations.insert(index - 1, operation)
        for _, index, kind, uuid, *_ in scenario["info"]["device"]:
            if kind in {"value", "read_error"}:
                assert operations[index - 1] == ("read", uuid), sid


def test_stored_random_values_do_not_depend_on_a_python_seed() -> None:
    import random
    import secrets

    from scripts.wire_entropy import draw_inputs

    draws = []
    with draw_inputs(0, saved=None, recorded=draws):
        values = (secrets.randbits(64), random.random(), random.choice((5, 8, 13)))
    assert draws[0] == ["bits", 64, "629f6fbed82c07cd"]
    with draw_inputs(123, saved=draws, recorded=[]):
        assert (secrets.randbits(64), random.random(), random.choice((5, 8, 13))) == values
    with pytest.raises(ValueError, match="random input"), draw_inputs(0, saved=draws, recorded=[]):
        secrets.randbits(32)
    with pytest.raises(ValueError, match="consumed"), draw_inputs(0, saved=draws, recorded=[]):
        secrets.randbits(64)


def test_mcr_bind_replay_depends_on_recorded_input() -> None:
    tool = _load_tool()
    snapshot = wire_store.load(family="sleep_number")
    sid = "sleep_number_mcr"
    case = snapshot["scenarios"][sid]
    snapshot["scenarios"] = {sid: case}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(tool.replay(snapshot)) == {}
        case["info"]["entropy"][0][2] = "0102030405060708"
        assert "wrong persisted identifier" in runner.run(tool.replay(snapshot))[sid]
        stored = case["commands"]["reconnect:fault:link_loss"]["call"]["entry_u64"]
        stored["sleep_number_mcr_client_id"] = "102030405060708"
        assert "connect write 1" in runner.run(tool.replay(snapshot))[sid]
        del case["info"]["entropy"]
        assert sid in runner.run(tool.replay(snapshot))


def test_only_complete_simultaneous_sided_position_pairs_commute() -> None:
    tool = _load_tool()
    pairs = [["right_back", "right_legs"], ["left_back", "left_legs"]]
    ordered = [[1, 2, "position", key, n] for n, key in enumerate(pairs[0] + pairs[1])]
    swapped = ordered[2:] + ordered[:2]
    actual = ordered + swapped + ordered
    tool._order_position_pairs(actual, pairs)
    assert actual == ordered * 3
    for start in ([2, 2, "position"], [1, 3, "position"], [1, 2, "state"]):
        rows = [[*start, *swapped[0][3:]], *swapped[1:]]
        before = rows.copy()
        tool._order_position_pairs(rows, pairs)
        assert rows == before


async def test_imported_sleep_follows_each_session_clock() -> None:
    from custom_components.adjustable_bed.beds.resident import controller as resident

    tool = _load_tool()
    original = resident.sleep
    first, second = tool.FakeClock(), tool.FakeClock(second=True)
    for clock in (first, second):
        with tool.virtual_time(clock):
            await resident.sleep(0.3)
        assert resident.sleep is original
        assert first.now == 0.3
    assert second.now == 0.3
