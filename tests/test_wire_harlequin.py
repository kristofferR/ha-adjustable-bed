"""Check both Harlequin app dialects against com.okin.oai 0.0.12 and its addenda."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.harlequin import Harlequin, build

_APP = "harlequin"
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MFP = "2a000005810900ffff00002225124b"
_STATE = "2a0000078100"
_MASSAGE = "2a000002810103"
_LEFT, _RIGHT = "2a010003810101", "2a020003810101"
_ROUTES = {
    "harlequin": ("okin24", "0000000002"),
    "harlequin:okin24_split": ("okin24_split", "0000000004"),
    "harlequin:xiaobao": ("xiaobao", "00000000000086"),
    "harlequin:xiaobao_single": ("xiaobao_single", "00000000000088"),
    "harlequin:xiaobao_split": ("xiaobao_split", "00000000000089"),
}
_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MISMATCH = (
    "The Bluetooth device does not match the selected Harlequin receiver. "
    "Check the device and receiver model."
)
_CONFLICT = "The other side already has an alarm at that time. Choose a different time."


class _Trace:
    """Index captured traffic by action and each report by its triggering write."""

    def __init__(self, sid: str, instant: int) -> None:
        self.instant = instant
        self.variant, selector = _ROUTES[sid]
        self.sleep = self.variant.startswith("xiaobao")
        self.split = self.variant.endswith("_split")
        self.side = "01" if self.split else "00"
        snapshot = wire_store.load(family=_APP)
        case = snapshot["scenarios"][sid]
        info = case["info"]
        assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
        for pass_info in (info, info["second"]):
            assert not pass_info.get("gaps") and not pass_info.get("interrupted_writes")
        assert info["setup"]["protocol_variant"] == self.variant
        assert info["setup"]["factory_kwargs"] == {
            "device_name": "sleepbt-example" if self.sleep else "smartbed-example",
            "manufacturer_data": {"89": selector},
        }
        assert info["setup"]["gatt"] == {
            "services": [[_UART, [_TX, _RX]]],
            "properties": {_TX: ["write-without-response"], _RX: ["notify"]},
        }
        self.rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
        self.writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        self.reports: dict[str, list[tuple[str, dict[str, object]]]] = defaultdict(list)
        queries = {"00c0"} if not self.sleep else {_MFP, _STATE, _MASSAGE, "2a000003810101"}
        if self.split and self.sleep:
            queries = {_MFP, _STATE, _MASSAGE, _LEFT, _RIGHT}
        subscriptions = []
        replies = []
        for n, op in enumerate(run.operations, 1):
            offset = op.at_ms - self.rows[op.command]["at_ms"]
            if op.kind == "notify":
                assert (offset, op.characteristic, op.payload) == (0, _RX, b"")
                subscriptions.append(op.command)
                continue
            assert op.kind is False and op.characteristic == _TX
            self.writes[op.command].append((offset, op.payload.hex()))
            if op.payload.hex() in queries:
                replies.append((op.at_ms + 7, n, "notify", _RX, len(subscriptions) - 1))
        assert subscriptions == (
            ["connect", "reconnect:fault:link_loss"] if self.split else ["connect"]
        )
        assert [
            (t, n, kind, uuid, sub) for t, n, kind, uuid, _, sub in run.device if kind == "notify"
        ] == replies
        drops = [e for e in run.device if e[2] != "notify"]
        if self.split:
            assert drops == [
                [
                    self.rows["fault:link_loss"]["at_ms"] + 450,
                    "before:fault:link_loss",
                    "disconnect",
                    "-",
                    "",
                    "link_loss",
                ]
            ]
        else:
            assert not drops
        # A following side selection can publish again at the report's instant.
        fields: dict[tuple[int, int], dict[str, object]] = defaultdict(dict)
        for at, number, kind, key, value in run.published:
            assert kind == ("diagnostic" if key == "split_massage" else "state")
            fields[at, number].setdefault(key, value)
        for number, (at, trigger, kind, _, data, _) in enumerate(run.device, 1):
            if kind == "notify":
                command = run.operations[trigger - 1].command
                self.reports[command].append((data, fields[at, number]))
            elif kind == "disconnect":
                cleared = fields[at, number]
                assert cleared["harlequin_alarm_time"] is cleared["harlequin_alarm_enabled"] is None
                if self.sleep:
                    assert cleared["massage_active"] is cleared["massage_timer"] is None
                    assert cleared["harlequin_sensitivity_left"] is None
                    assert cleared["harlequin_sensitivity_right"] is None

    def report(self, command: str, data: str, index: int = -1, **values: object) -> None:
        raw, published = self.reports[command][index]
        assert raw == data
        for name, value in values.items():
            assert wire_contract.same_json(published[name], value), (command, name)


@pytest.fixture(params=_ROUTES)
def trace(request: pytest.FixtureRequest, instant: int) -> _Trace:
    return _Trace(request.param, instant)


@pytest.fixture(params=[0, 1])
def instant(request: pytest.FixtureRequest) -> int:
    return request.param


def _stream(key: str, neutral: str, end_ms: int) -> list[tuple[int, str]]:
    return [(t, key) for t in range(0, end_ms, 300)] + [(end_ms, neutral)]


def test_motion_stop_and_recovery(trace: _Trace) -> None:
    rows, writes = trace.rows, trace.writes
    initial = [(0, _MFP)] if trace.sleep else []
    assert writes.get("connect", []) == initial
    if trace.sleep:
        trace.report("connect", "2a000005810e00010000010001", harlequin_anti_snore_strength="low")
    if trace.split:
        assert rows["select:harlequin_side=right"]["step"] < rows["lease:expire"]["step"]
    side, selected = trace.side, "02" if trace.split else "00"
    if trace.sleep:
        suffix = "0000" if trace.split else "000000"
        key = f"aa{side}00010104"
        neutral = key + "00" + suffix
        stop = f"aa{side}00010200"
        lease = f"aa{selected}0001010401{suffix}"
        release = f"aa{selected}0001010400{suffix}"
        tile = f"aa{selected}00010200"
    else:
        key, suffix = "0502000000", side
        neutral, stop = f"050200000000{side}", f"050200000003{side}"
        lease, release, tile = (
            f"050200000001{selected}",
            f"050200000000{selected}",
            f"050200000003{selected}",
        )
    for axis, direction, value in (
        ("head", "up", "01"),
        ("head", "down", "02"),
        ("foot", "up", "04"),
        ("foot", "down", "08"),
    ):
        frame = key + value + suffix
        cover = ("head" if axis == "head" else "feet") + (
            "_open" if direction == "up" else "_close"
        )
        assert writes[f"hold_{axis}_{direction}"] == _stream(frame, neutral, 1000)
        for alias in ("head", "back") if axis == "head" else ("feet", "legs"):
            assert writes[f"{alias}_{direction}"] == _stream(frame, neutral, 3000)
            assert writes[f"{alias}_stop"] == [(0, neutral)]
        assert writes[f"cover:{cover}"] == _stream(frame, neutral, 3000)
        assert writes[f"stop:{cover}"] == [(0, frame), (300, neutral), (307, stop)]
    assert writes["cover:head_stop"] == writes["cover:feet_stop"] == [(0, neutral)]
    assert writes["stop_all"] == [(0, stop)]
    for end, deadline, count in (("expire", 2000, 7), ("stop", 1375, 5)):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["before_release"], row["ended_ms"]) == (count, deadline)
        assert row["call"]["mode"] == "stream" and row["call"]["ceiling_ms"] == 30000
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        expected = _stream(lease, release, deadline)
        if end == "stop":
            expected.append((1382, tile))
        assert writes[name] == expected
    if trace.split:
        lost = "aa0200010104080000" if trace.sleep else "05020000000802"
        assert writes["fault:link_loss"] == [(0, lost), (300, lost)]
        fault = rows["fault:link_loss"]
        assert (fault["error"], fault["elapsed_ms"]) == ("BedNotConnectedError", 600)
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
        assert writes.get("reconnect:fault:link_loss", []) == initial
        fresh = "aa0200010104020000" if trace.sleep else "05020000000202"
        assert writes["after_reconnect:hold"] == _stream(fresh, release, 450)
        assert writes["after_reconnect:refresh"] == writes["async_refresh_diagnostics"]


def test_recall_save_and_exact_refusals(trace: _Trace) -> None:
    writes, side = trace.writes, trace.side
    for action, word, code, save_code in (
        ("flat", "08000000", "09", None),
        ("zero_g", "00001000", "01", "21"),
        ("reading", "00002000", "02", "22"),
        ("tv", "00004000", "03", "23"),
        ("anti_snore", "00008000", "04", "24"),
        ("memory_1", "00010000", "05", "25"),
        ("memory_2", "00040000", "06", "26"),
        ("stretch", "80000000", None, None),
    ):
        name = f"preset_{action}"
        if action.startswith("memory"):
            name = f"memory_recall_{action[-1]}"
        if action == "stretch":
            name = "button:harlequin_stretch"
        if trace.sleep:
            if action == "stretch":
                assert (
                    writes[name]
                    == writes["hold_stretch"]
                    == [(0, f"aa{side}000901080000008000000000")]
                )
            else:
                assert writes[name] == [(0, f"aa{side}00010301{code}")]
                if save_code:
                    save = (
                        f"memory_program_{action[-1]}"
                        if action.startswith("memory")
                        else f"button:harlequin_save_{action}"
                    )
                    assert writes[save] == [(0, f"aa{side}00010501{save_code}")]
        else:
            frame, neutral = f"0502{word}{side}", f"050200000000{side}"
            assert writes[name] == _stream(frame, neutral, 5500)
            assert writes[f"hold_{action}"] == _stream(frame, neutral, 1000)
    refused = {"massage_toggle"} if trace.sleep else {"memory_program_1", "memory_program_2"}
    if trace.split and trace.sleep:
        refused.update(("massage_foot_up", "massage_head_up"))
        assert writes["memory:save_right"] == [(0, "aa020001050126")]
        assert writes["memory:recall_right"] == [(0, "aa020001030106")]
    elif trace.split:
        assert writes["memory:recall_right"] == _stream("05020004000002", "05020000000002", 5500)
    for name in refused:
        assert trace.rows[name]["error"] == "ServiceValidationError"
        assert "expect" not in trace.rows[name]["call"] and name not in writes
    for name, row in trace.rows.items():
        if name.startswith(
            ("number:", "select:harlequin_side", "select:harlequin_anti_snore_strength", "side:")
        ):
            assert row["status"] == "no_writes" and name not in writes
    if trace.split:
        refused.add("fault:link_loss")
        if trace.sleep:
            refused.add("alarm:conflict")
    assert {k for k, v in trace.rows.items() if v["status"] == "error"} == refused
    assert {k for k, v in trace.rows.items() if v.get("intended")} == refused


def _clock(trace: _Trace, name: str, delay: int = 0) -> str:
    # Independent local wall times, including Kathmandu's date rollover.
    start = datetime(2026, 7, 16, 2, 19, 56) if trace.instant else datetime(2026, 1, 2, 3, 4, 5)
    t = start + timedelta(milliseconds=trace.rows[name]["at_ms"] + delay)
    values = bytes(
        (
            26,
            t.month if trace.sleep or trace.split else t.month - 1,
            t.day,
            t.isoweekday(),
            t.hour,
            t.minute,
            t.second,
        )
    ).hex()
    return (
        "aa0000030108" + values + ("05" if trace.instant else "00")
        if trace.sleep
        else "0704" + values
    )


def test_alarm_time_flag_peer_guard_and_report(trace: _Trace) -> None:
    writes = trace.writes
    assert writes["sync_clock"] == [(0, _clock(trace, "sync_clock"))]
    bit = "10" if trace.instant else "40"  # The next 03:00: Thursday or Saturday, once.
    daily, close, once = "set_alarm:True", "set_alarm:False", "alarm:once"
    if trace.sleep and trace.split:
        for name, side, peer, query in (
            (daily, "02", _LEFT, _RIGHT),
            ("alarm:left", "01", _RIGHT, _LEFT),
        ):
            assert writes[name] == [
                (0, peer),
                (7, query),
                (14, _clock(trace, name, 14)),
                (21, f"aa{side}0003020801ff0101071e0001"),
                (328, query),
            ]
            trace.report(
                name,
                f"2a{side}0003810801ff0101071e01",
                harlequin_alarm_enabled=True,
                harlequin_alarm_time="07:30",
                harlequin_alarm_weekdays=_DAYS,
                harlequin_alarm_wake="zero_g",
            )
        for name, side, query in (
            (close, "02", _RIGHT),
            ("after_reconnect:clear_left", "01", _LEFT),
        ):
            assert writes[name] == [(0, f"aa{side}000302080100000000000000"), (307, query)]
            trace.report(
                name,
                f"2a{side}0003810801000000000000",
                harlequin_alarm_enabled=False,
                harlequin_alarm_time=None,
            )
        conflict = trace.rows["alarm:conflict"]
        assert (conflict["error"], conflict["detail"]) == ("ServiceValidationError", _CONFLICT)
        # HA refuses after querying the peer. Android calibrates the clock before
        # checking for a conflict (Q1). Both skip the alarm setup write.
        assert writes["alarm:conflict"] == [(0, _LEFT)]
        assert trace.reports["alarm:conflict"] == [("2a010003810801ff0101071e01", {})]
        assert writes[once] == [
            (0, _LEFT),
            (7, _RIGHT),
            (14, _clock(trace, once, 14)),
            (21, f"aa020003020801{bit}090103000001"),
            (328, _RIGHT),
        ]
        response = f"2a020003810801{bit}0901030001"
    else:
        if trace.sleep:
            query, enable, disable = (
                "2a000003810101",
                "aa000003020801ff0501062d0001",
                "aa00000302080100000000000000",
            )
            single = f"aa000003020801{bit}090103000000"
            active, off = "2a000003810801ff0501062d01", "2a000003810801000000000000"
            response = f"2a000003810801{bit}0901030000"
        else:
            query = "00c0"
            enable = "0705ff05062d00010200" if trace.split else "0705ff05062d00010101"
            disable = "07050000000000000200" if trace.split else "07050000000000000000"
            single = f"0705{bit}09030000010{2 if trace.split else 1}00"
            # The split receiver reports the left alarm too, here an empty one before the right.
            head = "a50c0000" + "00" * 7 * trace.split
            active = head + ("ff05062d000100" if trace.split else "ff05062d000101")
            off, response = head + "00" * 7, f"{head}{bit}090300000100"
        assert writes[daily] == [(0, _clock(trace, daily)), (7, enable), (314, query)]
        assert writes[close] == [(0, disable), (307, query)]
        assert writes[once] == [(0, _clock(trace, once)), (7, single), (314, query)]
        trace.report(
            daily,
            active,
            harlequin_alarm_time="06:45",
            harlequin_alarm_enabled=True,
            harlequin_alarm_weekdays=_DAYS,
            harlequin_alarm_wake="memory_1",
        )
        trace.report(
            close, off, harlequin_alarm_enabled=False, harlequin_alarm_time=None,
            harlequin_alarm_weekdays=None, harlequin_alarm_wake=None,
        )
    trace.report(
        once,
        response,
        harlequin_alarm_enabled=True,
        harlequin_alarm_time="03:00",
        harlequin_alarm_weekdays=[],
        harlequin_alarm_wake="flat",
    )
    if trace.split:
        trace.report(
            "after_reconnect:refresh",
            response,
            2 if trace.sleep else 0,
            harlequin_alarm_enabled=True,
            harlequin_alarm_time="03:00",
            harlequin_alarm_weekdays=[],
        )


def test_massage_and_diagnostic_queries(trace: _Trace) -> None:
    writes, side = trace.writes, trace.side
    mode = "massage_mode_step"
    timer = "button:harlequin_massage_timer"
    on, off = "switch:harlequin_massage=on", "switch:harlequin_massage=off"
    if not trace.sleep:
        queries = ["00b0", "00c0"]
        head, foot = "050200000800" + side, "050200000400" + ("02" if trace.split else "00")
        frames = {
            "massage_toggle": "050200000100" + side,
            mode: "050210000000" + side,
            timer: "050200000200" + side,
            "massage_head_up": head,
            "massage_foot_up": foot,
        }
        if trace.split:
            frames.update(
                {"button:harlequin_massage_head": head, "button:harlequin_massage_foot": foot}
            )
    elif not trace.split:
        queries = [_MASSAGE, "2a000003810101", _MFP, _STATE]
        frames = {
            on: "aa000002010140",
            off: "aa000002010141",
            # Each press reads the levels and sends the one after.
            timer: "aa00000201014a",
            mode: "aa000002010144",
            "massage_head_up": "aa000002010151",
            "massage_foot_up": "aa000002010156",
        }
    else:
        queries = [_MASSAGE, _LEFT, _RIGHT, _MFP, _STATE]
        frames = {
            on: "aa020002010140",
            off: "aa020002010141",
            "massage:left_on": "aa010002010140",
            "massage:left_off": "aa010002010141",
            "button:harlequin_massage_intensity": "aa0100020503010101",
            timer: "aa0100020503010201",
            mode: "aa0100020503010301",
        }
        assert writes["massage:right_cycles"] == [
            (0, "aa0200020503020101"),
            (307, _MASSAGE),
            (314, "aa0200020503020201"),
            (621, _MASSAGE),
            (628, "aa0200020503020301"),
            (935, _MASSAGE),
        ]
        trace.report(
            "async_refresh_diagnostics",
            "2a000002810103235802320000",
            0,
            massage_active=True,
            massage_timer=20,
        )
        trace.report(timer, "2a00000281010333b004320000", massage_timer=30)
        trace.report(on, "2a00000281010330b00432b004", massage_active=True, massage_timer=30)
        trace.report(off, "2a00000281010330b004320000", massage_active=False, massage_timer=0)
        trace.report(
            "massage:right_cycles",
            "2a00000281010330b004035802",
            massage_timer=20,
            split_massage={
                "left": {"mode": 3, "intensity": 0, "timer_minutes": 30},
                "right": {"mode": 0, "intensity": 3, "timer_minutes": 20},
            },
        )
        trace.report(
            "massage:left_off",
            "2a000002810103300000035802",
            massage_active=False,
            massage_timer=0,
        )
        trace.report(
            "after_reconnect:refresh",
            "2a000002810103300000035802",
            0,
            massage_active=True,
            massage_timer=20,
        )
    for name, frame in frames.items():
        if trace.sleep and not trace.split and name not in (on, off):
            assert writes[name] == [(0, _MASSAGE), (7, frame)]
            continue
        if trace.sleep and not trace.split:
            assert writes[name] == [(0, frame)]
            continue
        assert writes[name] == [(0, frame), (307 if trace.sleep and trace.split else 7, queries[0])]
    assert (
        writes["button:harlequin_status_refresh"]
        == writes["async_refresh_diagnostics"]
        == [(i * 7, frame) for i, frame in enumerate(queries)]
    )


@pytest.mark.parametrize(
    "variant,part,last",
    [("xiaobao", "01", "33"), ("xiaobao_single", "03", "13"), ("xiaobao_split", "03", "33")],
)
def test_settings_reports_preserve_the_peer(
    variant: str, part: str, last: str, instant: int
) -> None:
    trace = _Trace(f"harlequin:{variant}", instant)
    writes = trace.writes
    for index, level in enumerate(("low", "medium", "high"), 1):
        left = f"select:harlequin_sensitivity_left={level}"
        right = f"select:harlequin_sensitivity_right={level}"
        assert writes[left] == [(0, f"aa0000070403{part}0{index}01"), (207, _STATE)]
        trace.report(
            left,
            f"2a0000078109000001000000001{index}{part}",
            harlequin_sensitivity_left=level,
            harlequin_sensitivity_right="low",
        )
        if variant == "xiaobao_single":
            assert right not in trace.rows
        else:
            assert writes[right] == [(0, f"aa0000070403{part}030{index}"), (207, _STATE)]
            trace.report(
                right,
                f"2a000007810900000100000000{index}3{part}",
                harlequin_sensitivity_left="high",
                harlequin_sensitivity_right=level,
            )
    stop = "aa0200010200" if trace.split else "aa0000010200"
    close = "aa00000701080002010100000000"
    for name, frame, state, power, demo in (
        ("switch:harlequin_anti_snore=on", "aa000007010801020401460a0000", "01000446", True, False),
        ("switch:harlequin_anti_snore=off", close, "00000100", False, False),
        (
            "switch:harlequin_anti_snore_demo=on",
            "aa000007010802020401460a0000",
            "02000446",
            False,
            True,
        ),
        ("switch:harlequin_anti_snore_demo=off", stop, "00000446", False, False),
        ("anti_snore:custom_max", "aa000007010801020401500a0000", "01000450", True, False),
    ):
        assert writes[name] == [(0, frame), (307, _STATE)]
        trace.report(
            name,
            f"2a0000078109{state}000000{last}{part}",
            harlequin_anti_snore=power,
            harlequin_anti_snore_demo=demo,
        )
    assert writes["anti_snore:high"] == [
        (0, close),
        (307, _STATE),
        (314, "aa000007010801020301460a0000"),
        (621, _STATE),
        (628, close),
        (935, _STATE),
    ]
    assert writes["anti_snore:high_demo"] == [
        (0, "aa000007010802020301460a0000"),
        (307, _STATE),
        (314, "aa0100010200" if trace.split else stop),
        (621, _STATE),
    ]
    trace.report(
        "anti_snore:custom_max",
        f"2a000007810901000450000000{last}{part}",
        harlequin_anti_snore_strength="custom",
        harlequin_anti_snore_pwm=55,
    )
    trace.report(
        "anti_snore:high",
        f"2a000007810901000346000000{last}{part}",
        1,
        harlequin_anti_snore_strength="high",
        harlequin_anti_snore_pwm=45,
    )


def test_ownership_requires_the_exact_pair_and_properties() -> None:
    scenario, layout = wire_inputs.case(_APP)
    route = Route(_APP, scenario.protocol_variant, "renamed", layout, {})
    assert build(route)
    assert build(replace(route, variant="auto")) is None
    assert build(replace(route, receiver_options={"part": 1})) is None
    for services in ({_TX: [_TX, _RX]}, {_UART: [_TX], _TX: [_RX]}, {_UART: [_TX, _TX, _RX]}):
        assert build(replace(route, layout={"services": services})) is None
    for props, accepted in (
        ({}, True),
        ({"*": []}, False),
        ({_TX: ["write"]}, False),
        ({"*": ["write-without-response", "notify"], _RX: []}, False),
        ({"*": [], _TX: ["write-without-response"], _RX: ["indicate"]}, True),
    ):
        assert bool(build(replace(route, layout={**layout, "properties": props}))) is accepted


async def test_discovery_refuses_the_other_model_and_read_only_uart() -> None:
    scenario, layout = wire_inputs.case(_APP)
    other = replace(scenario, protocol_variant="okin24_split")
    refused = await wire_snapshot.capture_scenario(other, layout, family=_APP)
    assert refused["build_error"] == "BedNotConnectedError: " + _MISMATCH
    assert not refused["commands"] and not refused["device"]
    layout["properties"][_RX] = ["read"]
    refused = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    row = refused["commands"]["connect"]
    assert (row["error"], row["detail"]) == ("BedNotConnectedError", _MISMATCH)
    assert all(not r.get("writes") for r in refused["commands"].values())


async def test_capture_rejects_a_missing_neutral(monkeypatch: pytest.MonkeyPatch) -> None:
    class DropNeutral(wire_snapshot.ModelClient):
        def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
            if action == "write" and data == bytes.fromhex("05020000000000"):
                return b""
            return super().respond(trigger, action, uuid, data)

    monkeypatch.setattr(wire_snapshot, "ModelClient", DropNeutral)
    scenario, layout = wire_inputs.case(_APP)
    with pytest.raises(ValueError, match="Missing release before next Harlequin command"):
        await wire_snapshot.capture_scenario(scenario, layout, family=_APP)


@pytest.mark.parametrize(
    ("variant", "press", "neutral", "wrong"),
    [
        ("okin24_split", "05020000000802", "05020000000002", "05020000000001"),
        ("xiaobao_split", "aa0200010104080000", "aa0200010104000000", "aa0100010104000000"),
    ],
)
def test_receiver_checks_release_before_the_next_action(
    variant: str, press: str, neutral: str, wrong: str
) -> None:
    bed = Harlequin(variant, 3)
    notify = Mock()

    def write(frame: str, at: int = 0) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(press)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", _TX, _TX, bytes.fromhex(press), 0, notify)
    with pytest.raises(ValueError):
        write(press + "00")
    write(press)
    with pytest.raises(ValueError, match="300 ms"):
        write(press, 299)
    write(press, 300)
    with pytest.raises(ValueError, match="neutral release"):
        write(wrong, 350)
    with pytest.raises(ValueError, match="Missing release"):
        bed.respond("before", "-", b"", 450, notify)
    write(neutral, 450)
    bed.respond("before", "-", b"", 457, notify)
    bed.respond("disconnect", "-", b"", 700, notify)
    with pytest.raises(ValueError, match="subscription"):
        write(neutral, 800)
    notify.assert_not_called()


def test_receiver_rejects_inconsistent_settings_alarm_and_massage() -> None:
    bed = Harlequin("xiaobao_split", 3)
    notify = Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    for frame in (
        "aa0200020503010101",
        "aa0000070403030202",
        "aa0000070403010102",
        "aa020003020801ff0101071e0001",
        "aa00000301081a01020403040500",
    ):
        with pytest.raises(ValueError):
            bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)
    assert not bed.intended("alarm:conflict", "ServiceValidationError", _CONFLICT, declared=True)
    detail = "Contract Test Bed does not support massage."
    assert bed.intended("massage_head_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("massage_head_up", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("massage_head_up", "ServiceValidationError", "", declared=False)
    assert not bed.intended("massage_mode_step", "ServiceValidationError", detail, declared=False)
    notify.assert_not_called()


@pytest.mark.parametrize(
    ("stale", "target", "reason"),
    [
        ("set_alarm:True", "set_alarm:False", "command alarm:once write 1"),
        (
            "select:harlequin_sensitivity_left=medium",
            "select:harlequin_sensitivity_left=high",
            "command select:harlequin_sensitivity_right=low write 0",
        ),
        ("switch:harlequin_anti_snore_demo=on", "anti_snore:high_demo", "published"),
    ],
)
async def test_replay_refuses_earlier_valid_reports(stale: str, target: str, reason: str) -> None:
    sid = "harlequin:xiaobao"
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    run = wire_contract.timeline(case, snapshot["chars"], 0, write_ms=7)
    reports = {run.operations[event[1] - 1].command: event for event in case["info"]["device"]}
    assert reports[stale][1] < reports[target][1]
    reports[target][4] = reports[stale][4]
    failures = await wire_snapshot.replay(snapshot, only=[sid], require_full=True)
    assert reason in failures[sid]
