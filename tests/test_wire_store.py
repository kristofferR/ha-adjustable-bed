"""One owner per scenario, independent replay files and lossless joins."""

from __future__ import annotations

import json

import pytest

from scripts import wire_contract
from scripts import wire_snapshot as wire
from scripts import wire_store as store


def _row(family: str, uuid: str) -> dict:
    return {
        "module": f"{family}.controller", "bed_type": family, "published": [], "device": [],
        "commands": {"probe": {"status": "ok", "writes": [[0, uuid, True, "01", 1, 0]]}},
    }


@pytest.fixture
def parts(tmp_path):
    original = wire.render({
        "schema": 4, "capture": {"latency_ms": 7},
        "scenarios": {"one": _row("a", "12345678-abcd"), "two": _row("b", "abcdef12-cdef")},
    }, previous={})
    store.split(json.loads(original), tmp_path)
    return tmp_path, original


def test_split_join_and_new_uuid_collisions_preserve_other_families(parts) -> None:
    root, original = parts
    assert store.join(root) == original
    with pytest.raises(ValueError, match="empty"):
        store.split(json.loads(original), root)
    untouched = (root / "a.json").read_bytes()
    part = root / "b.json"
    raw = store.expand(json.loads(part.read_text()))
    raw["scenarios"]["two"]["commands"]["probe"]["writes"][0][1] = "12345678-eeee"
    part.write_text(wire.render(raw, previous=json.loads(original)["chars"], isolated=True))
    combined = json.loads(store.join(root))
    assert combined["chars"] == {"12345678": "12345678-abcd", "12345678-eeee": "12345678-eeee"}
    assert (root / "a.json").read_bytes() == untouched
    assert combined["scenarios"]["one"] == json.loads(original)["scenarios"]["one"]


def test_incomplete_or_contaminated_exports_fail_closed(parts) -> None:
    root, _ = parts
    shard = root / "b.json"
    raw = shard.read_text()
    shard.unlink()
    with pytest.raises(ValueError, match="missing"):
        store.join(root)
    for field, value, message in (
        ("capture", {}, "settings"), ("scenarios", {}, "scenario list"),
        ("chars", {"abcdef12": "different"}, "UUID alias"),
    ):
        data = json.loads(raw)
        data[field] = value
        shard.write_text(json.dumps(data))
        with pytest.raises(ValueError, match=message):
            store.join(root)
    data = json.loads(raw)
    data["scenarios"]["two"]["info"]["module"] = "a.controller"
    shard.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="wrong controller"):
        store.join(root)


def test_refresh_preserves_other_files_and_rejects_lost_families(parts) -> None:
    root, original = parts
    untouched = root / "a.json"
    before = untouched.stat()
    snapshot = json.loads(original)
    snapshot["scenarios"]["two"]["commands"]["probe"]["writes"][0][3] = "ff"
    store.split(snapshot, root, update=True)
    assert store.load(root) == snapshot
    assert store.load(root, family="b")["scenarios"] == {"two": snapshot["scenarios"]["two"]}
    assert untouched.stat().st_ino == before.st_ino
    del snapshot["scenarios"]["one"]
    with pytest.raises(ValueError, match="drop families"):
        store.split(snapshot, root, update=True)
    assert "one" in store.load(root)["scenarios"]


def test_receiver_registration_rejects_ambiguous_routes(monkeypatch) -> None:
    from scripts import wire_beds

    registry = wire_beds._factories()
    assert wire_beds.create("keeson", "unrelated", "unrelated", {}, {}) is None
    monkeypatch.setitem(registry, "linak", registry["linak"] * 2)
    with pytest.raises(ValueError, match="multiple wire models"):
        wire_beds.create("linak", None, "linak", {}, {})


def test_full_evidence_needs_the_same_ordered_plan_at_each_instant() -> None:
    snapshot = store.load(family="sleep_number")
    case = snapshot["scenarios"]["sleep_number"]
    store.require_full(case)
    first = case["commands"]["lease:stop"]
    second = case["info"]["second"]["commands"]
    second["lease:stop"] = {**first, "step": 0}
    with pytest.raises(ValueError, match="command step"):
        store.require_full(case)
    second["lease:stop"] = {**first, "call": {**first["call"], "duration_ms": 800}}
    with pytest.raises(ValueError, match="changed plan"):
        store.require_full(case)
    del second["lease:stop"]
    del case["commands"]["connect"]["call"]
    with pytest.raises(ValueError, match="no recorded plan"):
        store.require_full(case)


def test_full_requires_enabled_alarm_and_clock_writes_at_both_instants() -> None:
    case = store.load(family="dauphin")["scenarios"]["dauphin"]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    store.require_full(case)
    second = case["info"]["second"]["commands"]
    clock = second["sync_clock"]
    second["sync_clock"] = {**clock, "status": "no_writes", "writes": []}
    with pytest.raises(ValueError, match="missing time control writes.*clock"):
        store.require_full(case)
    second["sync_clock"] = clock
    for action in ("massage", "memory_1", "memory_2"):
        del case["commands"][f"probe:alarm_{action}"]
    # The off command writes an alarm frame but carries no alarm time.
    with pytest.raises(ValueError, match="missing time control writes.*alarm"):
        store.require_full(case)


def test_alarm_toggle_or_disabled_edit_cannot_replace_sonic_sleep_schedule() -> None:
    case = store.load(family="sonicsleep")["scenarios"]["sonicsleep"]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    store.require_full(case)
    del case["commands"]["alarm:new"]
    assert wire_contract.missing_time_controls(case) == {"alarm"}


def test_goodvibe_needs_an_enabled_local_schedule_at_both_instants() -> None:
    request = {"service": "goodvibe.request", "data": {
        "operation": "repeat", "enabled": True, "local_time": [7, 30],
    }}
    row = {"call": request, "status": "ok", "writes": [[0, "tx", True, "00", 1, 0]]}
    second = {"commands": {}}
    case = {"info": {"time_controls": ["alarm"], "second": second}, "commands": {"set": row}}
    assert not wire_contract.missing_time_controls(case)
    for change in ({"operation": "enable_alarm"}, {"enabled": False}, {"local_time": [7, 60]}):
        call = {"service": "goodvibe.request", "data": {**request["data"], **change}}
        second["commands"]["set"] = {**row, "call": call}
        assert wire_contract.missing_time_controls(case) == {"alarm"}


def test_hush_clock_and_alarm_require_separate_writes_at_both_instants() -> None:
    def action(operation, **kwargs):
        call = {"service": "hush_base.request", "data": {"operation": operation, **kwargs}}
        return {"call": call, "status": "ok", "writes": [[0, "tx", False, "00", 1, 0]]}

    commands = {"sync": action("time_sync"), "once": action("alarm", enabled=True, hour=7, minute=30)}
    later = {"once": action("repeat_alarm", enabled=True, hour=8, minute=0, days=[1, 7])}
    case = {"info": {"time_controls": ["clock", "alarm"], "second": {"commands": later}}, "commands": commands}
    assert not wire_contract.missing_time_controls(case)
    later["once"] = action("repeat_query", enabled=True, hour=8, minute=0)
    assert wire_contract.missing_time_controls(case) == {"alarm"}
    later["once"] = action("repeat_alarm", enabled=False, hour=8, minute=0)
    later["sync"] = action("alarm_cancel")
    assert wire_contract.missing_time_controls(case) == {"clock", "alarm"}


def test_alarm_preflight_write_cannot_count_for_the_setting_step() -> None:
    case = store.load(family="morpheus")["scenarios"]["morpheus"]
    del case["commands"]["probe:alarm_once"]
    setting = case["commands"]["set_alarm:True"]
    assert wire_contract.missing_time_controls(case) == set()
    setting["step_starts"][-1][1] = sum(row[4] for row in setting["writes"])
    assert wire_contract.missing_time_controls(case) == {"alarm"}


async def test_strict_replay_cannot_invoke_an_unconverted_plan(monkeypatch) -> None:
    from unittest.mock import Mock

    snapshot = store.load(family="linak")
    case = snapshot["scenarios"]["linak:aa_control_my_bed"]
    del case["commands"]["connect"]["call"]
    forbidden = Mock(side_effect=AssertionError("called a Python plan"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    snapshot["scenarios"] = {"incomplete": case}
    assert await wire.replay(snapshot, require_full=True) == {
        "incomplete": "ValueError: no recorded plan"
    }
    forbidden.assert_not_called()


async def test_virtual_startup_wait_allows_a_reply_before_the_first_control() -> None:
    import asyncio
    from types import SimpleNamespace

    from homeassistant.components import bluetooth

    clock = wire.FakeClock()
    recorder = wire.Recorder(clock)
    recorder.advertisement_hex = "020106"
    scanner = {"backend": "esphome", "source": "demo", "connectable": True, "rssi": -64}
    client = SimpleNamespace(is_connected=True)
    coordinator = SimpleNamespace(client=client, address="AA:BB:CC:DD:EE:FF", hass=None)
    ready = []

    async def start(session):
        assert session.is_current()
        proxy = bluetooth.async_scanner_by_source(session.hass, "demo")
        assert proxy.source == "demo" and proxy.connectable
        devices = proxy.serialize_discovered_devices()
        assert devices.discovered_device_raw[session.address] == bytes.fromhex("020106")
        assert devices.discovered_device_advertisement_datas[session.address][1].rssi == -64
        asyncio.get_running_loop().call_later(0.007, lambda: ready.append(recorder.now_ms))

    controller = SimpleNamespace(client=client, _coordinator=coordinator, async_on_connect=start)
    with wire.virtual_time(clock):
        result = await wire._connect(controller, recorder, clock, ["async_on_connect", {"wait_ms": 20}], scanner)
        assert result == {"status": "no_writes"}
        assert ready == [7] and recorder.now_ms == 20
        for step in ({"wait_ms": -1}, {"wait_ms": True}, {"wait": 5}):
            assert (await wire._connect(controller, recorder, clock, [step]))["error"] == "ValueError"


async def test_raw_sighting_survives_startup_only_for_the_recorded_receiver() -> None:
    from types import SimpleNamespace

    from homeassistant.components import bluetooth

    from custom_components.adjustable_bed.bluetooth_freshness import (
        async_freshest_raw_advertisements,
    )

    address = "AA:BB:CC:DD:EE:FF"
    hass = SimpleNamespace(bluetooth_scanners={})
    coordinator = SimpleNamespace(client=SimpleNamespace(), address=address, hass=hass)
    scanner = {"backend": "adapter", "source": "demo", "name": "Bed", "connectable": False, "rssi": -57}
    with wire.deterministic_process_state():
        assert not async_freshest_raw_advertisements(hass, address)
        await wire.wire_startup.run(SimpleNamespace(_coordinator=coordinator), [], scanner, "04ff4f4b36")
        assert not bluetooth.async_scanner_devices_by_address(hass, address)
        assert not async_freshest_raw_advertisements(hass, "00:01:02:03:04:05")
        assert async_freshest_raw_advertisements(hass, address) == (("Bed", b"\x04\xffOK6"),)


async def test_enrollment_sighting_is_scoped_to_the_receiver_and_connectability() -> None:
    from types import SimpleNamespace

    from homeassistant.components import bluetooth

    address = "AA:BB:CC:DD:EE:FF"
    hass = SimpleNamespace()
    coordinator = SimpleNamespace(client=SimpleNamespace(), address=address, hass=hass)
    scanner = {
        "backend": "service_info", "source": "adapter", "rssi": -56, "connectable": False,
        "manufacturer_data": {"65535": "00ff09"},
    }
    with wire.deterministic_process_state():
        await wire.wire_startup.run(SimpleNamespace(_coordinator=coordinator), [], scanner, None)
        lookup = bluetooth.async_last_service_info
        assert lookup(hass, address, connectable=True) is None
        assert lookup(hass, "00:01:02:03:04:05", connectable=False) is None
        assert lookup(SimpleNamespace(), address, connectable=False) is None
        info = lookup(hass, address, connectable=False)
        assert info and info.manufacturer_data == {65535: bytes.fromhex("00ff09")}


def test_duplicate_command_keys_and_lost_commands_are_rejected(parts, tmp_path) -> None:
    root, original = parts
    ambiguous = tmp_path / "duplicates"
    ambiguous.write_text('{"commands":{"move":1,"move":2}}')
    with pytest.raises(ValueError, match="duplicate JSON key"):
        store.load(ambiguous)
    changed = json.loads(original)
    del changed["scenarios"]["one"]["commands"]["probe"]
    with pytest.raises(ValueError, match="lost commands"):
        store.split(changed, root, update=True)
    assert store.join(root) == original
