"""King Koil 1.16.12 P1 requests, notification boundaries and committed alarms."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.suta_king_koil import KingKoil, build

_BED = "suta_king_koil"
_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_TX = "0000fffa-0000-1000-8000-00805f9b34fb"
_RX = "0000fffb-0000-1000-8000-00805f9b34fb"
_STOP = b"AT+CTRL=BOTH STOP\r\n"
_GA = b"AT+GA\r\n"
_GD = b"AT+GD\r\n"
_RECONNECT = "reconnect:fault:link_loss"


def test_m510_requires_last_fff0_roles_and_complete_release() -> None:
    scenario, layout = wire_inputs.case(_BED)
    layout["services"][_SERVICE] = ["earlier", _TX, _RX, "indicate"]
    layout["properties"].update({"earlier": ["write", "notify"], "indicate": ["indicate"]})
    layout["services"]["other"] = ["earlier"]
    route = Route(_BED, None, "any", layout, scenario.entry_data)
    assert build(replace(route, bed_type="truemotion")) is None
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={"services": {"other": [_TX, _RX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, KingKoil)
    bed = recipe.bed
    notify = Mock()

    def write(data: bytes, at: int = 0) -> None:
        bed.respond("write", _TX, data, at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_GD)
    for rx in ("earlier", "indicate"):
        with pytest.raises(ValueError, match="subscription"):
            bed.respond("subscribe", rx, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="FFF0"):
        bed.respond("write", "earlier", _GD, 0, notify)
    for data in (
        b"AT+CTRL=LEFT BACK UP\r\n",
        b"AT+SETMODE=BOTH M8\r\n",
        b"AT+MASS=BOTH HEAD LV10\r\n",
        b"AT+MASS=BOTH FOOT DT30\r\n",
        b"AT+SA=07235901\r\n",
        b"AT+CA=00073000\r\n",
        b"AT+DA=06235900\r\n",
        b"AT+SA=06240001\r\n",
        b"AT+SD=2602290905\r\n",
        b"AT+GD\n",
    ):
        with pytest.raises(ValueError):
            write(data)
    write(b"AT+CTRL=BOTH BACK UP\r\n")
    write(_STOP, 100)
    write(_STOP, 200)
    with pytest.raises(ValueError, match="three release"):
        bed.respond("before", "-", b"", 207, notify)
    with pytest.raises(ValueError, match="before release"):
        write(_GD, 207)
    write(_STOP, 300)
    write(b"AT+SD=2611270905\r\n", 400)
    write(_GD, 410)
    write(_GD, 60400)
    assert notify.call_args_list == [
        call(_RX, b"+OK:GD=2611270905\r\n"),
        call(_RX, b"+OK:GD=2611270906\r\n"),
    ]
    write(b"AT+MASS=BOTH FOOT DT20\r\n", 60500)
    message = "Turn on head or foot massage before changing the massage mode."
    assert not bed.intended("probe:inactive_mode", "ServiceValidationError", message, declared=True)
    assert not bed.intended("head_up", "ServiceValidationError", "changed", declared=False)


async def test_indicate_only_cannot_supply_the_king_koil_notify_role() -> None:
    scenario, layout = wire_inputs.case(_BED)
    layout["properties"][_RX] = ["indicate"]
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_BED)
    connect = case["commands"]["connect"]
    assert (connect["error"], connect["detail"], connect["writes"]) == (
        "ServiceValidationError",
        "The receiver does not expose the trueMotion write and notification channels.",
        [],
    )


def _burst(frame: bytes, start: int = 100, count: int = 3) -> list[tuple[int, bytes]]:
    return [(start + i * 100, frame) for i in range(count)]


@pytest.mark.parametrize(
    ("instant", "date", "day"), [(0, "2601020304", "6"), (1, "2607160220", "4")]
)
def test_p1_commands_and_feedback(instant: int, date: str, day: str) -> None:
    snapshot = wire_store.load(family=_BED)
    case = snapshot["scenarios"][_BED]
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == ["clock", "alarm"]
    assert info["receiver"] == "model" and not info.get("gaps")
    assert not info.get("interrupted_writes")
    writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    subscriptions = []
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
            subscriptions.append(op.command)
        else:
            assert op.characteristic == _TX and op.kind is False
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
    assert subscriptions == ["connect", _RECONNECT]
    assert rows[_RECONNECT]["handles"] == [[258, _TX], [259, _RX]]
    errors = {"head_up", "head_down", "lights_on", "lights_off", "probe:inactive_mode"}
    assert {k for k, row in rows.items() if row.get("intended")} == errors | {"fault:link_loss"}
    for name in errors:
        assert rows[name]["error"] == "ServiceValidationError" and not rows[name]["writes"]
    vectors = json.loads(
        (Path(__file__).parent / "fixtures/suta_king_koil_vectors.json").read_bytes()
    )
    sent = {op.payload.hex() for op in trace.operations}
    # The two harness clocks replace the report's November example.
    assert [
        v["id"] for v in vectors if v.get("kind") != "parser" and v["expected_bytes"] not in sent
    ] == ["CLOCK-LOCAL"]

    large_stop = [
        *_burst(_STOP, 100, 2),
        *_burst(b"AT+MASS=BOTH HEAD DT00\r\n", 250, 2),
        *_burst(b"AT+MASS=BOTH FOOT DT00\r\n", 400, 2),
    ]
    assert writes["stop_all"] == large_stop
    assert writes["memory_recall_1"] == _burst(b"AT+MODE=BOTH M1\r\n", 100, 5)
    assert writes["memory_program_1"] == _burst(b"AT+SETMODE=BOTH M1\r\n", 5100)
    for name, end, count in (("lease:expire", 2000, 13), ("lease:stop", 1375, 9)):
        row = rows[name]
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert writes[name] == [
            *((i * 150, b"AT+CTRL=BOTH BACK UP\r\n") for i in range(1, count + 1)),
            *_burst(_STOP, end + 100),
            *((end + 307 + t, data) for t, data in large_stop if name == "lease:stop"),
        ]
    assert writes["massage:foot"] == [
        frame
        for i, code in enumerate(("DT20", "LV00", "LV10", "LV20", "LV30"))
        for frame in _burst(f"AT+MASS=BOTH FOOT {code}\r\n".encode(), i * 307 + 100)
    ]
    assert writes["massage:both"] == [
        *_burst(b"AT+MASS=BOTH HEAD DT33\r\n"),
        *_burst(b"AT+MASS=BOTH FOOT DT33\r\n", 407),
        *sorted(
            _burst(b"AT+MASS=BOTH HEAD LV10\r\n", 714) + _burst(b"AT+MASS=BOTH FOOT LV10\r\n", 764)
        ),
    ]
    assert writes["fault:link_loss"] == [
        (150, b"AT+CTRL=BOTH BACK DOWN\r\n"),
        (300, b"AT+CTRL=BOTH BACK DOWN\r\n"),
    ]
    fault = rows["fault:link_loss"]
    assert fault["elapsed_ms"] == 450 and fault["error"] == "BedNotConnectedError"
    assert writes["sync_clock"] == [
        *_burst(f"AT+SD={date}\r\n".encode(), 1100),
        *_burst(_GD, 2100),
        *_burst(_GA, 3100),
    ]
    for name, command in {
        "alarm:once": f"SA=0{day}024500",
        "alarm:weekly": "SA=06235901",
        "alarm:disable": "CA=06235901",
        "alarm:confirm": "DA=06235901",
        "alarm:sunday": "SA=00073000",
    }.items():
        assert writes[name] == [*_burst(f"AT+{command}\r\n".encode()), *_burst(_GA, 1100)]
    for op in ("SA", "CA", "DA"):
        assert writes[f"alarm:{op}"] == [
            *_burst(f"AT+{op}=00073001\r\n".encode()),
            *_burst(f"AT+{op}=06073001\r\n".encode(), 1100),
            *_burst(_GA, 2100),
        ]
    assert writes["after_reconnect:alarms"] == _burst(_GA)
    _check_replies(rows, trace, date, day)


def _check_replies(rows: dict, trace: wire_contract.Timeline, date: str, day: str) -> None:
    enabled = {"07300101": "0,6,"}
    disabled = {"07300100": "0,6,"}
    once = {**disabled, "02450001": day + ","}
    off = {**once, "23590100": "6,"}
    final = {**off, "07300100": "6,", "07300001": "0,"}
    committed = {
        "sync_clock": enabled,
        "button:suta_king_koil_alarms": enabled,
        "alarm:SA": enabled,
        "alarm:CA": disabled,
        "alarm:DA": disabled,
        "alarm:once": once,
        "alarm:weekly": {**once, "23590101": "6,"},
        "alarm:disable": off,
        "alarm:confirm": off,
        "alarm:sunday": final,
        "after_reconnect:alarms": final,
    }
    expected = []
    consumed = {}
    for ordinal, op in enumerate(trace.operations, 1):
        if op.command == _RECONNECT:
            expected.append(
                [
                    rows["fault:link_loss"]["at_ms"] + 375,
                    "before:fault:link_loss",
                    "disconnect",
                    "-",
                    "",
                    "link_loss",
                ]
            )
            continue
        if op.payload == _GD:
            parts = [f"+OK:GD={date}\r\n".encode()]
        elif op.payload == _GA:
            parts = sorted(
                f"+OK:GA=0{d}{key}\r\n".encode()
                for key, days in committed[op.command].items()
                for d in days.strip(",").split(",")
            )
        elif op.payload == b"AT+GETSYSTEM=VERSION\r\n":
            parts = [b"+OK:Ver", b"sion=1.2", b"\r", b"\n"]
        else:
            continue
        subscription = int(op.command == "after_reconnect:alarms")
        expected.extend(
            [op.at_ms + 7, ordinal, "notify", _RX, part.hex(), subscription] for part in parts
        )
        consumed[op.command] = len(expected)
    assert trace.device == expected
    assert [row for row in trace.published if row[3] == "date_raw"] == [
        [rows[name]["at_ms"] + offset, consumed[name], "diagnostic", "date_raw", date]
        for name, offset in (("sync_clock", 4500), ("button:suta_king_koil_clock", 307))
    ]
    assert [row for row in trace.published if row[3] == "alarms_raw"] == [
        [
            rows[name]["at_ms"] + 1500 + (rows[name]["writes"][-1][0] - 100),
            consumed[name],
            "diagnostic",
            "alarms_raw",
            alarms,
        ]
        for name, alarms in committed.items()
    ]
    version = "button:truemotion_version"
    assert [
        rows[version]["at_ms"] + 7,
        consumed[version],
        "state",
        "truemotion_firmware",
        "1.2\r\n",
    ] in trace.published
    lost = rows["fault:link_loss"]["at_ms"] + 375
    assert [row[3:] for row in trace.published if row[0] == lost] == [
        ["suta_king_koil_massage_mode", None],
        ["suta_king_koil_head_step", None],
        ["suta_king_koil_foot_step", None],
    ]
    assert [
        rows["massage:both"]["at_ms"] + 971,
        consumed["alarm:DA"],
        "state",
        "suta_king_koil_massage_mode",
        "Mode 2",
    ] in trace.published


async def test_replay_rejects_stale_enabled_alarm_after_disable() -> None:
    snapshot = wire_store.load(family=_BED)
    assert await wire_snapshot.replay(snapshot, require_full=True) == {}
    case = snapshot["scenarios"][_BED]
    trace = wire_contract.timeline(case, snapshot["chars"], 0)
    stale = next(row for row in trace.device if trace.operations[row[1] - 1].command == "alarm:SA")
    response = next(
        row for row in case["info"]["device"] if trace.operations[row[1] - 1].command == "alarm:CA"
    )
    response[4] = stale[4]
    failure = await wire_snapshot.replay(snapshot, require_full=True)
    assert failure[_BED].startswith("published at ") and "alarms_raw" in failure[_BED]
