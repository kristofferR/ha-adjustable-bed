"""DAUPHIN A33 transport and the repository's corrected alarm literals."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route, dauphin

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FIXTURES = Path(__file__).parent / "fixtures"
_VECTORS = [
    json.loads(line) for line in (_FIXTURES / "dauphin_vectors.jsonl").read_text().splitlines()
]
_REPORTS = {
    name: payload.replace(" ", "")
    for name, _, payload, _ in map(
        json.loads, (_FIXTURES / "dauphin_notifications.jsonl").read_text().splitlines()
    )
}
type Traffic = dict[str, list[tuple[int, str]]]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["dauphin", "dauphin:p2", "dauphin:p1_duo", "dauphin:p2_duo"])
def test_confort_and_duo(sid: str, instant: int) -> None:
    data = wire_store.load(family="dauphin")
    case = data["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    p2, duo = ":p2" in sid, sid.endswith("_duo")
    route = "P2" if p2 else "P1"
    assert info["setup"]["protocol_variant"] == route.lower()
    tx = {
        name[3:]: payload.replace(" ", "")
        for name, protocol, _, payload in _VECTORS
        if protocol == route
    }
    assert info["setup"]["entry_data"]["product_type"] == ("duo" if duo else "confort")
    if duo:
        assert info["setup"]["factory_kwargs"]["device_name"] == (
            "SmartBedD1" if p2 else "SmartBed1"
        )
    traffic: Traffic = {}
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.kind is False and op.characteristic == _TX
        traffic.setdefault(op.command, []).append(
            (op.at_ms - rows[op.command]["at_ms"], op.payload.hex())
        )

    def clock(command: str, wait: int) -> str:
        start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
        local = start + timedelta(milliseconds=rows[command]["at_ms"] + wait)
        time = bytes((local.hour, local.minute, local.second)).hex()
        if p2:
            return (
                ("aa00000301081a071004" if instant else "aa00000301081a010205")
                + time
                + ("05" if instant else "00")
            )
        return ("07047e061003" if instant else "07047e000204") + time

    queries = [tx["checkAlarm-1"]]
    if not duo:
        queries.append(tx["checkMassage-1"])
        if p2:
            queries.append(tx["checkLight-1"])
    for name in ("connect", "reconnect:fault:link_loss"):
        startup = [(0, "")]
        if p2:
            startup.append((0, tx["checkMFP-1"]))
            if name == "connect":
                startup.append((7, tx["checkMFP-2"]))
        startup.append((300, clock(name, 300)))
        startup.extend((307 + 7 * i, q) for i, q in enumerate(queries))
        assert traffic[name] == startup
    assert traffic["sync_clock"] == [(0, clock("sync_clock", 0))]
    refresh = dict.fromkeys([tx["checkState-1"], *queries])
    for name in ("async_refresh_diagnostics", "button:dauphin_refresh", "after_reconnect:refresh"):
        assert traffic[name] == [(7 * i, q) for i, q in enumerate(refresh)]

    # Enabled reports carry soft wake. A disabled report leaves it untouched.
    enabled = tx["setupAlarm-2" if duo else "setupAlarm-1"]
    for label, frame in (
        ("enable", enabled),
        ("disable", tx["closeAlarm-1"]),
        ("restore", tx["setupAlarm-2"][:-2] + ("01" if duo else "00")),
    ):
        assert traffic[f"alarm:{label}"] == [(0, frame), (300, tx["checkAlarm-1"])]
    _motor_controls(traffic, tx, p2, duo)
    _accessories(traffic, tx, p2, duo)
    rejected = set() if p2 else {"memory_program_1", "memory_program_2"}
    if not p2 or duo:
        rejected.update(("lights_on", "lights_off"))
    if duo:
        rejected.add("lights_toggle")
    assert {name for name, row in rows.items() if row["status"] == "error"} == rejected | {
        "fault:link_loss"
    }
    for name in rejected:
        assert rows[name]["error"] == "ServiceValidationError" and name not in traffic
    for name in ("lease:expire", "lease:stop"):
        assert rows[name]["call"]["renew_after_ms"] == 800
    fault = rows["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 200
    assert rows["reconnect:fault:link_loss"]["at_ms"] == fault["at_ms"] + 200
    _reports(trace, tx, p2, duo, fault["at_ms"])


def _motor_controls(traffic: Traffic, tx: dict[str, str], p2: bool, duo: bool) -> None:
    stop = tx["stop-1"]

    def hold(frame: str, end: int) -> list[tuple[int, str]]:
        return [(t, frame) for t in range(0, end, 200)] + [(end, stop), (end + 100, stop)]

    axes = (
        {
            "left_head": "m1",
            "right_head": "m2",
            "both_heads": "m1m2",
            "left_tilt": "m4",
            "right_tilt": "m3",
            "both_tilts": "m3m4",
            "feet": "m5",
        }
        if duo
        else {"head": "m1", "feet": "m2", "tilt": "m3"}
    )
    for axis, key in axes.items():
        for direction in ("up", "down"):
            assert traffic[f"hold_{axis}_{direction}"] == hold(tx[f"{key}{direction}-1"], 1000)
    up = tx["m1up-1"]
    assert traffic["head_up"] == hold(tx["m1m2up-1"] if duo else up, 200)
    assert traffic["lease:expire"] == hold(up, 2000)
    interrupt = "aa0000010200"
    assert traffic["lease:stop"] == hold(up, 1375) + ([(1482, interrupt)] if p2 else [])
    assert traffic["fault:link_loss"] == [(0, up)]
    tap = "stop:left_head_open" if duo else "stop:head_open"
    assert traffic[tap] == hold(up, 200) + [(307, stop), (407, stop)] + (
        [(414, interrupt)] if p2 else []
    )
    for name, key in (
        ("preset_flat", "flat"),
        ("preset_zero_g", "zero"),
        ("preset_tv", "tv"),
        ("preset_anti_snore", "antisnore"),
        ("memory_recall_1", "m1m5"),
        ("memory_recall_2", "m2m6"),
    ):
        frame = tx[f"{key}-1"]
        assert traffic[name] == ([(0, frame)] if p2 else hold(frame, 5000))
        if p2 and key != "flat":
            save = (
                name.replace("recall", "program")
                if name.startswith("memory")
                else f"button:dauphin_save_{name}"
            )
            assert traffic[save] == [(0, tx[f"save_{key}-1"])]


def _accessories(traffic: Traffic, tx: dict[str, str], p2: bool, duo: bool) -> None:
    if duo:
        assert not any("light" in command or "massage" in command for command in traffic)
        return
    query = tx["checkMassage-1"]
    if not p2:
        assert traffic["lights_toggle"] == [(0, tx["lightTurnOnOff-1"])]
        for key, action in (
            ("mode", "waveUp"),
            ("timer", "timeUp"),
            ("head", "strengHeadUp"),
            ("foot", "strengFootUp"),
        ):
            assert traffic[f"button:dauphin_massage_{key}"] == [
                (0, tx[f"{action}-1"]),
                (200, query),
            ]
        return
    light = tx["checkLight-1"]
    for command, key in (
        ("lights_toggle", "lightTurnOnOff-2"),
        ("lights_off", "lightTurnOnOff-2"),
        ("after_reconnect:light", "lightTurnOnOff-1"),
    ):
        assert traffic[command] == [(0, light), (7, tx[key]), (14, light)]
    assert traffic["lights_on"] == [(0, light), (7, "aa000004010602013c5080c4"), (14, light)]
    for command, key in (
        ("button:dauphin_massage_mode", "waveUp-2"),
        ("massage:wrap", "waveUp-3"),
        ("massage:off", "timeUp-4"),
        ("massage:from_idle", "waveUp-1"),
        ("massage_timer_10", "timeUp-1"),
        ("massage_timer_20", "timeUp-2"),
        ("massage_timer_30", "timeUp-3"),
        ("massage_head_0", "strengHeadUp-3"),
        ("massage_head_1", "strengHeadUp-1"),
        ("massage_head_4", "strengHeadUp-2"),
        ("massage_foot_0", "strengFootUp-3"),
        ("massage_foot_1", "strengFootUp-1"),
        ("massage_foot_4", "strengFootUp-2"),
    ):
        assert traffic[command] == [(0, tx[key]), (200, query)]


def _reports(
    trace: wire_contract.Timeline, tx: dict[str, str], p2: bool, duo: bool, lost: int
) -> None:
    subscriber = 0
    reports = []
    for n, (at, trigger, kind, target, frame, index) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert (at, trigger, index) == (lost + 135, "before:fault:link_loss", "link_loss")
            subscriber += 1
            continue
        op = trace.operations[trigger - 1]
        assert (at, kind, target, index) == (op.at_ms + 7, "notify", _RX, subscriber)
        reports.append(trigger)
        q = op.payload.hex()
        state = {
            k: v for t, i, category, k, v in trace.published if (t, i, category) == (at, n, "state")
        }
        if q == tx.get("checkMFP-1"):
            assert frame == _REPORTS["P2-MFP-page-done" if subscriber else "P2-MFP-page-advance"]
        elif q == tx.get("checkMFP-2"):
            assert frame == "2a000005810e02020000000000" and not subscriber
        elif q == tx["checkAlarm-1"]:
            if op.command == "alarm:disable":
                assert state == {"dauphin_alarm_enabled": False, "dauphin_alarm_time": None}
            else:
                expected = "07:45"
                if op.command == "alarm:enable" and not duo:
                    expected = "06:45"
                    assert frame == (
                        "2a000003810101ff0801062d00" if p2 else "a50c0000ff08062d000100"
                    )
                elif op.command.startswith("alarm:") or subscriber:
                    expected = "23:07"
                elif duo:
                    assert frame == _REPORTS["P2-alarm-open" if p2 else "P1-alarm-open"]
                assert state == {
                    "dauphin_alarm_enabled": True,
                    "dauphin_alarm_time": expected,
                    "dauphin_alarm_soft": duo,
                }
        elif q == tx.get("checkLight-1"):
            if op.command == "connect" or op.command.startswith("reconnect:"):
                assert frame == _REPORTS["P2-light-normal" if subscriber else "P2-light-RGB"]
            assert state["under_bed_lights_on"] is (frame[14:16] == "01")
        elif (p2 and q == tx["checkState-1"]) or duo:
            assert frame == _REPORTS["P2-status" if p2 else "P1-status"] and not state
        elif op.command == "connect":
            assert frame == _REPORTS["P2-massage-active" if p2 else "P1-massage-only"]
            assert state == {
                "massage_active": True,
                "massage_head_intensity": 2 if p2 else 4,
                "massage_foot_intensity": 2,
                "massage_timer": 20,
                "massage_mode": 3,
            }
        elif op.command == "button:dauphin_massage_mode":
            assert state["massage_mode"] == 4
        elif op.command == "async_refresh_diagnostics" and not p2:
            assert frame == _REPORTS["P1-massage-active"]
        elif op.command == "massage:wrap":
            assert state["massage_mode"] == 1
        elif op.command == "massage:off":
            assert frame == _REPORTS["P2-massage-inactive"]
            assert state["massage_active"] is False and state["massage_timer"] == 0
    queries = {payload for name, payload in tx.items() if name.startswith("check")}
    assert reports == [i for i, op in enumerate(trace.operations, 1) if op.payload.hex() in queries]
    assert subscriber == 1
    assert not any(row[2] == "position" for row in trace.published)


def test_p2_requires_unique_uart_roles_and_a_complete_release() -> None:
    scenario, layout = wire_inputs.case("dauphin:p2")
    route = Route("dauphin", "p2", scenario.id, layout, scenario.entry_data)
    layout["services"]["other"] = [_RX]
    assert dauphin.build(route) is None
    del layout["services"]["other"]
    layout["properties"] = {"*": ["write-without-response", "indicate"], _TX: []}
    assert dauphin.build(route) is None
    del layout["properties"][_TX]
    recipe = dauphin.build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    for t, payload in (
        (7, "2a000005810901ffff00002225124b"),
        (14, "2a000005810902ffff00002225124b"),
        (307, "aa00000301081a01020503040500"),
    ):
        bed.respond("write", _TX, bytes.fromhex(payload), t, notify)
    with pytest.raises(ValueError, match="unknown DAUPHIN P2"):
        bed.respond("write", _TX, bytes.fromhex("aa0000010104010000"), 314, notify)
    # Reject the superseded time-before-days order and a duration in place of a flag.
    for malformed in ("aa000003020801062d01ff080000", "aa000003020801ff0801062d000a"):
        with pytest.raises(ValueError, match="alarm fields"):
            bed.respond("write", _TX, bytes.fromhex(malformed), 314, notify)
    bed.respond("write", _TX, bytes.fromhex("aa000001010401000000"), 321, notify)
    with pytest.raises(ValueError, match="both STOPs"):
        bed.respond("before", "-", b"", 521, notify)
    bed.respond("write", _TX, bytes.fromhex("aa000001010400000000"), 521, notify)
    with pytest.raises(ValueError, match="before release"):
        bed.respond("write", _TX, bytes.fromhex("aa000001030105"), 621, notify)
    assert (
        bed.intended(
            "lights_on",
            "ServiceValidationError",
            "Contract Test Bed does not support light power.",
            declared=False,
        )
        is None
    )


async def test_replay_requires_the_last_mode_before_wrap() -> None:
    data = wire_store.load(family="dauphin")
    sid = "dauphin:p2"
    assert not await wire_snapshot.replay(data, [sid], require_full=True)
    case = data["scenarios"][sid]
    reports = case["info"]["device"]
    after_step = case["commands"]["button:dauphin_massage_mode"]["at_ms"] + 207
    latest = next(row for row in reports if row[0] == after_step)
    earlier = next(row for row in reports if row[4] == _REPORTS["P2-massage-active"])
    latest[4] = earlier[4]
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("command massage:wrap write")
