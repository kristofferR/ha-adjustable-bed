"""Scott Living P1. The selected remote owns the controls and timer indicator."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.scott_living import ScottLiving, build

_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_QUERIES = {
    "base00000000": b"7D0E0000000000AB5475",
    "base12345678": b"7D0E0012345678AB54ffffff61",
    "base00000070": b"7D0E0000000070AB545",
    "baseFFFFFFFF": b"7D0E00FFFFFFFFAB54fffffc79",
    "base": b"7D0E00AB5475",
}
_HOLDS = {
    "head_up": "e6fe16010000000103",
    "head_down": "e6fe16020000000102",
    "foot_up": "e6fe16040000000100",
    "foot_down": "e6fe160800000001fc",
    "tilt_up": "e6fe161000000001f4",
    "tilt_down": "e6fe162000000001e4",
}
_CLICKS = {
    "A": {
        "preset_flat": "e6fe160000000801fc",
        "button:zero_g": "e6fe160010000001f4",
        "button:read": "e6fe160020000001e4",
        "button:tv": "e6fe160040000001c4",
    },
    "B": {
        "button:anti_snore": "e6fe16008000000184",
        "button:light": "e6fe16000002000102",
        "button:head_massage": "e6fe160008000001fc",
        "button:foot_massage": "e6fe16000400000100",
        "button:massage_timer": "e6fe16000200000102",
    },
    "C": {"button:m_button": "e6fe160000004001c4", "button:star_button": "e6fe16000001000103"},
}
_TIMER_KEY = "scott_living_timer_indicator"
_OFF = "000000000000000000000000000000ff"
_TEN = "00000000000000000060ea00000001b4"
_TWENTY = "000000000000000000c0d4010000006a"
_THIRTY = "00000000000000000020bf020000001e"
_OUTLIERS = ("000000000000000000c027090000000f", "00000000000000000018fcffff00806d")


async def test_setup_requires_notify_on_the_status_characteristic() -> None:
    scenario, layout = wire_inputs.case("scott_living")
    route = Route("scott_living", None, "arbitrary", layout, scenario.entry_data)
    assert build(route) is not None
    layout["properties"][_RX] = ["indicate"]
    assert build(route) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    client = wire_snapshot.FakeClient(recorder, layout, {})
    ctrl = await wire_snapshot._build(scenario, client)
    with pytest.raises(
        ConnectionError, match="^Scott Living requires writable FFE5/FFE9 and notify FFE0/FFE4$"
    ):
        await ctrl.async_discover_capabilities()
    assert recorder.operations == 0


def test_invalid_query_unavailable_keys_and_bad_refresh_fail_closed() -> None:
    bed, notify = ScottLiving("B", "base00000070"), Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="query"):
        bed.respond("write", _TX, b"7D0E0000000070AB5405", 107, notify)
    bed.respond("write", _TX, _QUERIES["base00000070"], 107, notify)
    notify.assert_called_once_with(_RX, bytes.fromhex(_OFF))
    for data in (
        "e6fe16000000000104",  # Builder zero never serves as STOP.
        "e6fe160500000001ff",  # Combined head/foot key.
        _HOLDS["tilt_up"],
        _CLICKS["C"]["button:m_button"],
    ):
        with pytest.raises(ValueError, match="no Scott Living B key"):
            bed.respond("write", _TX, bytes.fromhex(data), 200, notify)
    for data in ("e6fe16010000000104", "e6fe16010000000004"):
        with pytest.raises(ValueError, match="P1 frame"):
            bed.respond("write", _TX, bytes.fromhex(data), 200, notify)
    head = bytes.fromhex(_HOLDS["head_up"])
    bed.respond("write", _TX, head, 200, notify)
    with pytest.raises(ValueError, match="refresh"):
        bed.respond("write", _TX, head, 299, notify)
    bed.respond("write", _TX, head, 300, notify)
    detail = "This bed model has no 'tilt_up' control"
    assert bed.intended("tilt_up", "ValueError", detail, declared=False)
    assert not bed.intended("tilt_up", "ValueError", detail, declared=True)
    assert not bed.intended("tilt_down", "ValueError", detail, declared=False)
    assert not ScottLiving("C", "base").intended("tilt_up", "ValueError", detail, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
def test_only_live_keys_on_each_remote_and_packet_free_release(instant: int) -> None:
    snapshot = wire_store.load(family="scott_living")
    queries = set()
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        overlay = info["second"] if instant else {}
        rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        entry = info["setup"]["entry_data"]
        layout = entry["product_type"]
        query = _QUERIES[entry["ble_device_name"]]
        queries.add(query)
        assert info["receiver"] == "model" and not info["time_controls"]
        assert not overlay.get("gaps", info.get("gaps"))
        assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
        rejected = {"sync_clock", "stop_wake_routine", "rename_device"}
        if layout != "C":
            rejected.update(("tilt_up", "tilt_down"))
        assert {key for key, row in rows.items() if row.get("intended")} == rejected
        assert all(
            rows[key]["error"] == "ValueError" and not rows[key]["writes"] for key in rejected
        )
        writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        subscriptions = []
        for op in run.operations:
            offset = op.at_ms - rows[op.command]["at_ms"]
            if op.kind == "notify":
                assert op.characteristic == _RX and offset == 0
                subscriptions.append(op.command)
            else:
                assert op.characteristic == _TX and op.kind is sid.endswith(":write")
                writes[op.command].append((offset, op.payload.hex()))
        fault = sid == "scott_living:C"
        assert subscriptions == (["connect", "reconnect:fault:link_loss"] if fault else ["connect"])
        for name in subscriptions:
            assert writes[name] == [(100, query.hex())]
        for remote, clicks in _CLICKS.items():
            for key, frame in clicks.items():
                if remote <= layout:
                    assert writes[key] == [(0, frame)]
                else:
                    assert key not in rows
        for key, frame in _HOLDS.items():
            if key.startswith("tilt") and layout != "C":
                assert f"hold_{key}" not in rows
                continue
            # The virtual floating-point deadline can include the tick at 1000 ms.
            count = 10 if layout == "C" else 11
            assert writes[f"hold_{key}"] == [(100 * i, frame) for i in range(count)]
        for end, deadline, count in (("expire", 2000, 20), ("stop", 1375, 14)):
            name = f"lease:{end}"
            row = rows[name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert (row["ended_ms"], row["before_release"]) == (deadline, count)
            assert writes[name] == [(100 * i, _HOLDS["head_up"]) for i in range(count)]
        assert not writes["stop_all"] and not writes["head_stop"]
        if fault:
            loss = rows["fault:link_loss"]
            assert loss["call"]["args"] == ["tilt_up", 1000]
            assert loss["elapsed_ms"] == 155 and loss["status"] == "ok"
            assert writes["fault:link_loss"] == [(0, _HOLDS["tilt_up"]), (100, _HOLDS["tilt_up"])]
            assert run.device[4] == [
                loss["at_ms"] + 155,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ]
            assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [260, _RX]]
        _check_timer(run, layout, fault)
    assert queries == set(_QUERIES.values())


def _check_timer(run: wire_contract.Timeline, layout: str, fault: bool) -> None:
    expected: list[tuple[str, str, int | None]] = [("connect", _OFF, 0 if layout != "A" else None)]
    if layout != "A":
        expected.append(("button:massage_timer", _TEN, 10))
    if layout == "B":
        expected.extend(
            [("timer:20", _TWENTY, 20), ("timer:30", _THIRTY, 30), ("timer:0", _OFF, 0)]
        )
    if fault:
        expected.extend(("button:massage_timer", data, None) for data in _OUTLIERS)
        expected.extend(
            [("reconnect:fault:link_loss", _TEN, 10), ("after_reconnect:timer", _TWENTY, 20)]
        )
        expected.extend(("after_reconnect:timer", data, None) for data in _OUTLIERS)
    published = [[0, 0, "state", _TIMER_KEY, None]]
    sub = 0
    for i, event in enumerate(run.device, 1):
        if event[2] == "disconnect":
            sub += 1
            # The old session retires, then the new subscription clears stale state.
            published.extend([[event[0], i, "state", _TIMER_KEY, None]] * 2)
            continue
        name, data, value = expected.pop(0)
        op = run.operations[event[1] - 1]
        assert op.command == name
        if not name.startswith(("connect", "reconnect")):
            assert op.payload.hex() == _CLICKS["B"]["button:massage_timer"]
        assert event == [op.at_ms + 7, event[1], "notify", _RX, data, sub]
        if value is not None:
            published.append([event[0], i, "state", _TIMER_KEY, value])
    assert not expected and wire_contract.same_json(run.published, published)


def test_replay_rejects_a_stale_timer_on_the_replacement_link() -> None:
    sid = "scott_living:C"
    snapshot = wire_store.load(family="scott_living")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        report = snapshot["scenarios"][sid]["info"]["device"][5]
        assert report[4:] == [_TEN, 1]
        report[4] = _OFF
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "published" in failure[sid]
