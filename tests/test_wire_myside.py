"""My Side 1.0.6, P1/P2 key table, P3 records and Dec 5 corrections."""

import asyncio
from dataclasses import replace

import pytest

from scripts import wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.myside import build
from scripts.wire_contract import Timeline, missing_time_controls, ordered, timeline

_PORTS = {
    "n1": ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    "w1": ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),
    "w2": ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611"),
    "w3": ("0000ffe2-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb"),
    "w4": ("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),
    "w5": ("00000002-3c17-d293-8e48-14fe2e4da212", "00000003-3c17-d293-8e48-14fe2e4da212"),
}
_AGAIN = "reconnect:fault:link_loss"
_MIXED = "myside:79:n1-w1"
_START = ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
_NAME = "6e2008060300009f"
_ALARM = {
    "alarm:list": "6e2008050100009c",
    "alarm:disable": "6e200d0501010137061e45a8eb",
    "alarm:edit": "6e200d0501010100061e45a9b5",
    "alarm:add": "6e200d0501010200071e2e8178",
    "alarm:delete": "6e200805020103a1",
    "alarm:refresh": "6e2008050100009c",
}


def _writes(trace: Timeline, key: str) -> list[str]:
    return [op.payload.hex() for op in trace.operations if op.command == key and op.payload]


@pytest.mark.parametrize("instant", (0, 1))
def test_picker_routes_use_selected_handles_fifo_and_release(instant: int) -> None:
    snapshot = wire_store.load(family="myside")
    assert set(snapshot["scenarios"]) == {"myside", _MIXED} | {
        f"myside:{product}:{port}" for product in range(76, 80) for port in _PORTS
    }
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
        trace = timeline(case, snapshot["chars"], instant)
        _, product, layout = ("myside:76:w1" if sid == "myside" else sid).split(":")
        single = layout == "n1"
        port = layout.split("-")[0]
        tx, rx = _PORTS[port]
        coaxing = product in ("78", "79")
        sleep = product in ("77", "79")
        assert info["time_controls"] == (["clock", "alarm"] if coaxing else [])
        assert not info.get("interrupted_writes")
        for op in trace.operations:
            if op.kind == "notify":
                assert op.characteristic == rx and op.command in ("connect", _AGAIN)
            else:
                assert op.characteristic == tx and op.kind is (port != "n1")
        startup = ["00", "01", "01", "01"] if single else _START.copy()
        if coaxing:
            startup.append(("6e200d080301380102030406ef", "6e200d08030138071002133944")[instant])
        if sleep:
            startup.append(_NAME)
        assert _writes(trace, "connect") == startup
        assert [op.at_ms for op in trace.operations if op.command == "connect"] == [
            0,
            0,
            *range(1000, 900 + 100 * len(startup), 100),
        ]
        up, stop = ("24", "6e") if single else ("6e01002493", "6e01006edd")
        assert _writes(trace, "head_up") == [up] * 10 + [stop]
        assert _writes(trace, "memory_program_2") == ["2c" if single else "6e01002c9b"]
        assert _writes(trace, "preset_flat") == ["31" if single else "6e010031a0"]
        zero = "00" if single else "6e0100006f"
        for control in ("flat", "timer_10", "timer_20", "timer_30") if coaxing else ("flat",):
            key = f"long:{control}"
            assert [
                (op.at_ms - rows[key]["at_ms"], op.payload.hex())
                for op in trace.operations
                if op.command == key
            ] == [(3000, zero)]
        for end, duration, pulses, zeros in (("expire", 2000, 19, 1), ("stop", 1375, 13, 2)):
            key = f"lease:{end}"
            row = rows[key]
            assert row["call"]["mode"] == "stream"
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert (row["ended_ms"], row["before_release"]) == (duration, pulses)
            assert _writes(trace, key) == [up] * pulses + [stop] * zeros
            assert [op.at_ms - row["at_ms"] for op in trace.operations if op.command == key] == [
                100 * n for n in range(1, pulses + zeros + 1)
            ]

        if coaxing:
            assert _writes(trace, "button:myside_massage_head_strengthen") == [
                "4c" if single else "6e01004cbb",
                stop,
            ]
            assert _writes(trace, "sync_clock") == [
                ("6e200d080301380102030415fe", "6e200d08030138071002140c18")[instant]
            ]
            assert [
                (op.command, op.payload.hex())
                for op in trace.operations
                if op.command.startswith("alarm:")
            ] == list(_ALARM.items())
        else:
            for key in ("preset_zero_g", "preset_tv", "preset_anti_snore", "sync_clock"):
                assert rows[key]["intended"] and not _writes(trace, key)
            assert not rows.keys() & _ALARM.keys()
        if sid in (_MIXED, "myside:79:n1"):
            fault = rows["fault:link_loss"]
            assert fault["intended"] and fault["elapsed_ms"] == 200
            assert rows[_AGAIN]["at_ms"] == fault["at_ms"] + 200
            assert _writes(trace, "fault:link_loss") == [up]
            assert [
                op.at_ms - fault["at_ms"]
                for op in trace.operations
                if op.command == "fault:link_loss"
            ] == [100]
            assert [
                fault["at_ms"] + 155,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ] in trace.device
            assert rows[_AGAIN]["handles"][:2] == [[258, tx], [259, rx]]
            startup[4] = ("6e200d08030138010203043a23", "6e200d0803013807100214313d")[instant]
            assert _writes(trace, _AGAIN) == startup
            assert _writes(trace, "after_reconnect:foot_down") == [
                "27" if single else "6e01002796"
            ] * 10 + [stop]


@pytest.mark.parametrize("instant", (0, 1))
def test_direct_bed_reports_gates_and_alarm_readback(instant: int) -> None:
    snapshot = wire_store.load(family="myside")
    for case in snapshot["scenarios"].values():
        info = case["info"]
        product = info["setup"]["protocol_variant"]
        coaxing = product in ("78", "79")
        trace = timeline(case, snapshot["chars"], instant)
        reports: dict[str, list[str]] = {}
        for index, (at, trigger, kind, uuid, frame, link) in enumerate(trace.device, 1):
            state = {
                key: value
                for t, n, channel, key, value in trace.published
                if (t, n, channel) == (at, index, "state")
            }
            if kind == "disconnect":
                assert state == {
                    "myside_capabilities": [],
                    "myside_sleep_name": None,
                    "myside_alarms": [],
                }
                continue
            op = trace.operations[trigger - 1]
            assert (at, kind, uuid) == (op.at_ms + 7, "notify", trace.operations[0].characteristic)
            assert link == int(op.command in (_AGAIN, "after_reconnect:alarms"))
            reports.setdefault(op.command, []).append(frame)
            assert state["myside_capabilities"] == (["alarm"] if coaxing else [])
            if op.payload.hex() == _NAME:
                assert (
                    frame == "6e200e06030200524d2d30303104"
                    and state["myside_sleep_name"] == "RM-001"
                )
            elif frame.startswith("6e200d05"):
                assert op.payload.hex() == _ALARM.get(op.command, _ALARM["alarm:list"])
                alarm = state["myside_alarms"][-1]
                assert alarm["number"] == int(frame[12:14], 16)
                if op.command == "alarm:disable":
                    assert alarm["enabled"] is False and alarm["unknown"] == 0x37
                if (
                    op.command in ("alarm:refresh", "after_reconnect:alarms")
                    and alarm["number"] == 2
                ):
                    assert state["myside_alarms"] == [
                        {
                            "number": 1,
                            "unknown": 0,
                            "hour": 6,
                            "minute": 30,
                            "opcode": 0x45,
                            "repeat": 0xA9,
                            "enabled": True,
                        },
                        {
                            "number": 2,
                            "unknown": 0,
                            "hour": 7,
                            "minute": 30,
                            "opcode": 0x2E,
                            "repeat": 0x81,
                            "enabled": True,
                        },
                    ]
            else:
                assert op.command in ("connect", _AGAIN)
                assert op.payload.hex() in ("01", _START[len(reports[op.command])])
        startup = ["6e09010078", "6e0e00037f", "6e16010186"]
        if product in ("77", "79"):
            startup.append("6e200e06030200524d2d30303104")
        assert reports["connect"] == startup
        if coaxing:
            assert reports["alarm:list"] == [
                "6e200d0501020137061e45a9ed",
                "6e200d0501020300071e2e817a",
            ]
            assert reports["alarm:disable"] == ["6e200d0501030137061e45a8ed"]
            assert reports["alarm:edit"] == ["6e200d0501030100061e45a9b7"]
            assert reports["alarm:add"] == ["6e200d0501030200071e2e817a"]
            assert reports["alarm:refresh"] == [
                "6e200d0501020100061e45a9b6",
                "6e200d0501020200071e2e8179",
            ]
            if _AGAIN in case["commands"]:
                assert reports[_AGAIN] == startup
                assert reports["after_reconnect:alarms"] == reports["alarm:refresh"]


def test_service_precedence_product_gate_and_missing_release() -> None:
    _, layout = wire_inputs.case(_MIXED)
    layout["services"] = dict(reversed(layout["services"].items()))
    route = Route("myside", "76", "renamed", layout, {})
    tx, rx = _PORTS["w1"]
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    reports: list[tuple[str, bytes]] = []

    def receive(action: str, uuid: str, ms: int, frame: str = "") -> None:
        bed.respond(action, uuid, bytes.fromhex(frame), ms, lambda u, b: reports.append((u, b)))

    receive("subscribe", rx, 0)
    for time, frame in ((0, "00"), (1000, "01"), (1100, "01"), (1200, "01")):
        receive("write", tx, time, frame)
    assert reports[0] == (rx, bytes.fromhex("6e09010078"))
    with pytest.raises(ValueError, match="unsupported My Side product"):
        receive("write", tx, 1300, "45")
    receive("write", tx, 1300, "24")
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", 1400)
    with pytest.raises(ValueError, match="before STOP"):
        receive("write", tx, 1400, "26")
    receive("write", tx, 1400, "6e")
    receive("before", "-", 1407)
    assert bed.intended("preset_tv", "ServiceValidationError", "different", declared=False) is None
    assert build(replace(route, variant="80")) is None
    layout["properties"] = {"*": ["write", "notify"], tx: [], _PORTS["n1"][0]: []}
    assert build(route) is None
    layout["properties"] = {"*": ["write-without-response", "notify"]}
    assert build(route) is None


def test_framed_keys_require_a_valid_checksum_and_the_selected_side() -> None:
    _, layout = wire_inputs.case("myside:76:w1")
    recipe = build(Route("myside", "76", "renamed", layout, {}))
    assert recipe
    tx, rx = _PORTS["w1"]

    def receive(action: str, ms: int, frame: str = "") -> None:
        recipe.bed.respond(
            action, rx if action == "subscribe" else tx, bytes.fromhex(frame), ms, lambda *_: None
        )

    receive("subscribe", 0)
    for ms, frame in zip((0, 1000, 1100, 1200), _START, strict=True):
        receive("write", ms, frame)
    # The right-side builder example has a valid checksum but no route here.
    for invalid in ("6e01012494", "6e01002494", "24"):
        with pytest.raises(ValueError, match="invalid My Side"):
            receive("write", 1300, invalid)
    receive("write", 1300, "6e01002493")
    receive("write", 1400, "6e01006edd")
    receive("before", 1407)


def test_file_only_replay_rejects_stale_alarm_record() -> None:
    snapshot = wire_store.load(family="myside")
    events = snapshot["scenarios"][_MIXED]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_MIXED], require_full=True)) == {}
        earlier = next(row for row in events if row[4] == "6e200d0501020137061e45a9ed")
        refreshed = next(row for row in events if row[4] == "6e200d0501020100061e45a9b6")
        refreshed[4] = earlier[4]
        failures = runner.run(wire_snapshot.replay(snapshot, [_MIXED], require_full=True))
    assert failures[_MIXED].startswith("published at")


def test_only_a_timed_enabled_add_or_edit_can_prove_alarm_programming() -> None:
    rows = wire_store.load(family="myside")["scenarios"][_MIXED]["commands"]
    for name, fields in (
        ("add", {"hour": 7, "minute": 30, "mode": "memory1", "weekdays": {"tuple": [0]}}),
        (
            "edit",
            {
                "hour": 6,
                "minute": 30,
                "mode": "zero_gravity",
                "weekdays": {"tuple": [0, 2, 4]},
                "alarm_id": 1,
            },
        ),
    ):
        key = f"alarm:{name}"
        row = rows[key]
        call = row["call"]
        request = {"enabled": True, **fields}
        assert call["args"] == [name] and call["kwargs"] == request
        # Isolate each witness. A changed second pass must fail independently.
        case = {"commands": {key: row}, "info": {"time_controls": ["alarm"], "second": {}}}
        assert not missing_time_controls(case)
        for invalid in (
            {**call, "args": ["query"]},
            {**call, "args": ["enable"]},
            {**call, "kwargs": fields},
            {**call, "kwargs": {**request, "enabled": False}},
            {**call, "kwargs": {**request, "time_provided": False}},
            {**call, "kwargs": {**request, "hour": 24}},
            {**call, "kwargs": {**request, "minute": True}},
            {**call, "kwargs": {**request, "mode": None}},
            {**call, "kwargs": {**request, "mode": "flat"}},
            *(
                {**call, "kwargs": {**request, "weekdays": days}}
                for days in ([0], {"tuple": None}, {"tuple": [True]}, {"tuple": [7]})
            ),
            *(
                {**call, "kwargs": {k: v for k, v in request.items() if k != missing}}
                for missing in fields
            ),
        ):
            case["info"]["second"] = {"commands": {key: {**row, "call": invalid}}}
            assert missing_time_controls(case) == {"alarm"}
