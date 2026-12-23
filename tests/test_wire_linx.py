"""Linx 1.0.7 P1–P4, including audit001's independent routing and setup cases."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest
from bleak.exc import BleakError

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.linx import build

_B002 = "0000b002-0000-1000-8000-00805f9b34fb"
_B004 = "0000b004-0000-1000-8000-00805f9b34fb"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MODE = b'{"dvid":"KSWF07D00000000","code":7,"cmd":{"bedmd":100}}'
_STATUS = b'{"dvid":"KSWF07D00000000","code":4,"cmd":{"sw":1}}'
_ASCII = b"7D0E0000000000AB5475"
_CHECK = b'{"dvid":"KSWF07D00000000","code":6,"cmd":{"key":"80000000","km":2}}'
_AA_ZERO = bytes.fromhex("aa03000a0004010000000000faf355")
_POSITIONS = {
    "zero_g": ("00001000", "aa03000a0004010010000000eaf355"),
    "memory_1": ("00008000", "aa03000a00040100800000007af355"),
    "memory_2": ("00010000", "aa03000a0004010000010000f9f355"),
    "memory_3": ("00002000", "aa03000a0004010020000800d2f355"),
    "memory_4": ("00004000", "aa03000a0004010040000800b2f355"),
}
_ENABLE_ERROR = "This bed's alarms can only be turned off from Home Assistant"
_FAULTS = {"linx", "linx:orbes:a00a_uart"}
_RECONNECT = "reconnect:fault:link_loss"


def _control(key: str, km: int = 1, *, alarm: int = 0) -> bytes:
    return (
        f'{{"cmd":{{"ctrm":{alarm},"key":"{key}","keykt":{int(km != 1)},"km":{km}}},'
        '"code":2,"dvid":"KSWF07D00000000"}'
    ).encode()


_ZERO = _control("00000000")


@pytest.mark.parametrize(
    ("sid", "rx", "role", "wrong"),
    [("linx", _B004, "indicate", "notify"), ("linx:quest:uart", _RX, "notify", "indicate")],
)
async def test_reject_wrong_subscription_before_startup(
    sid: str, rx: str, role: str, wrong: str
) -> None:
    scenario, layout = wire_inputs.case(sid)
    route = Route("linx", scenario.protocol_variant, "label", layout, scenario.entry_data)
    assert build(route)
    layout["properties"][rx] = [wrong]
    assert build(route) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    ctrl = await wire_snapshot._build(scenario, wire_snapshot.FakeClient(recorder, layout, {}))
    with pytest.raises(BleakError, match=f"^Linx requires {role} on {rx}$"):
        await ctrl.async_discover_capabilities()
    assert recorder.operations == 0


def test_orbes_requires_release_on_the_running_link_before_any_other_command() -> None:
    scenario, layout = wire_inputs.case("linx:orbes:a00a_uart")
    recipe = build(Route("linx", "a00a_uart", "any", layout, scenario.entry_data))
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _B004, b"", 300, notify)
    with pytest.raises(ValueError, match="query order"):
        bed.respond("write", _B002, _MODE, 307, notify)
    bed.respond("write", _B002, _STATUS, 307, notify)
    bed.respond("write", _B002, _MODE, 314, notify)
    with pytest.raises(ValueError, match="unknown Linx"):
        bed.respond("write", _B002, _control("04000000"), 321, notify)
    bed.respond("write", _B002, _control("00000001", 10), 328, notify)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 330, notify)
    for uuid, frame in ((_TX, _AA_ZERO), (_B002, _ZERO), (_B002, _CHECK)):
        with pytest.raises(ValueError, match="release"):
            bed.respond("write", uuid, frame, 335, notify)
    bed.respond("write", _B002, _AA_ZERO, 342, notify)
    bed.respond("before", "-", b"", 342, notify)
    assert not bed.intended(
        "fault:link_loss",
        "ConnectionError",
        "Linx operation belongs to an ended BLE session",
        declared=True,
    )
    assert not bed.intended("alarm:reject_enable", "ValueError", _ENABLE_ERROR, declared=True)
    assert not bed.intended("alarm:clear_1", "AlarmError", _ENABLE_ERROR, declared=True)
    assert not bed.intended("alarm:reject_enable", "AlarmError", "wrong slot", declared=True)
    assert not bed.intended(
        "memory_recall_1", "ValueError", "This memory slot is unavailable", declared=True
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_running_and_stored_routes_at_both_instants(instant: int) -> None:
    snapshot = wire_store.load(family="linx")
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        overlay = info["second"] if instant else {}
        rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        variant = info["setup"]["protocol_variant"]
        quest = info["setup"]["entry_data"]["product_type"] == "quest"
        uart = variant in {"uart", "uart_json"}
        binary = variant in {"uart", "a00a_uart"}
        writer, reader = (_TX, _RX) if uart else (_B002, _B004)
        stored = _TX if binary else writer
        assert info["receiver"] == "model" and info["time_controls"] == []
        assert not overlay.get("gaps", info.get("gaps"))
        assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
        rejected = {"alarm:reject_enable"}
        if not quest:
            rejected.update(("memory_recall_1", "massage_mode_step"))
        if sid in _FAULTS:
            rejected.add("fault:link_loss")
        assert {name for name, row in rows.items() if row.get("intended")} == rejected
        writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
        subscriptions = []
        for op in run.operations:
            offset = op.at_ms - rows[op.command].get("at_ms", 0)
            if op.kind == "notify":
                assert op.characteristic == reader and offset == 300
                subscriptions.append(op.command)
                continue
            target = writer
            if op.command.startswith(("alarm_recall:", "snore:")):
                target = stored
            if op.command == "background":
                target = _B002
            assert op.characteristic == target and op.kind is True
            writes[op.command].append((offset, op.payload))
        assert subscriptions == (["connect", _RECONNECT] if sid in _FAULTS else ["connect"])
        for name in subscriptions:
            assert writes[name] == [(300, _ASCII if uart else _STATUS), (307, _MODE)]
        assert writes["button:linx_self_check"] == [(0, _CHECK)]
        assert writes["lights_toggle"] == [(0, _control("00020000"))]
        assert writes["preset_flat"] == [(0, _control("08000000"))]
        assert writes["preset_zero_g"] == [(0, _control("00001000"))]
        if quest:
            for action, key in (("head", "00000800"), ("foot", "00000400"), ("timer", "00000200")):
                assert writes[f"button:linx_massage_{action}"] == [(0, _control(key))]
            assert writes["massage_mode_step"] == [(0, _control("04000000"))]
        else:
            assert writes["preset_anti_snore"] == [(0, _control("00008000"))]
            for name in ("memory_recall_1", "massage_mode_step"):
                assert rows[name]["error"] == "ValueError" and not writes[name]
        _check_alarms(rows, writes, quest=quest, binary=binary)
        _check_motion(rows, writes, quest=quest, fault=sid in _FAULTS)
        _check_feedback(run, rows, sid, quest=quest, uart=uart)
        if binary:
            default = bytes.fromhex("ab03000b0a070100008000000a0a7af355")
            immediate = bytes.fromhex("ab03000b000701000080000080ff7af355")
            assert rows["snore:immediate"]["call"]["kwargs"] == {
                "keep": 0,
                "speed": 384,
                "lift": 511,
            }
        else:
            default = b'{"dvid":"KSWF07D00000000","code":3,"cmd":{"key":"00008000","pwm":10,"pwmt":10,"pwkt":600,"ctrm":0,"pwsw":1}}'
            immediate = default.replace(b'"pwkt":600', b'"pwkt":0')
        assert writes["snore:default"] == [(0, default)]
        assert writes["snore:immediate"] == [(0, immediate)]
        assert writes["background"] == [
            (rows["snore:immediate"]["at_ms"] + 7, bytes.fromhex("ab03020b1d0701000080000080ca55"))
        ]


def _check_alarms(rows: dict, writes: dict, *, quest: bool, binary: bool) -> None:
    invalid = rows["alarm:reject_enable"]
    assert invalid["call"]["method"] == "validate_alarm"
    assert invalid["call"]["args"] == [
        {
            "alarm": {
                "slot": 1,
                "enabled": True,
                "hour": 7,
                "minute": 30,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
            }
        }
    ]
    assert invalid["error"] == "AlarmError" and invalid["detail"] == _ENABLE_ERROR
    assert invalid["status"] == "error" and not writes["alarm:reject_enable"]
    clears = [name for name, row in rows.items() if row["call"].get("method") == "configure_alarm"]
    assert clears == [f"alarm:clear_{slot}" for slot in range(1, 7)]
    for slot, name in enumerate(clears, 1):
        alarm = rows[name]["call"]["args"][0]["alarm"]
        assert (
            alarm["slot"] == slot and alarm["enabled"] is False and alarm["time_provided"] is False
        )
        assert rows[name]["status"] == "ok"
        assert writes[name] == [
            (
                0,
                b'{"dvid":"KSWF07D00000000","code":15,"cmd":{"nm":%d,"blmd":0,"blpt":0,"blat":0,"blsw":0}}'
                % slot,
            )
        ]
    positions = (
        _POSITIONS
        if quest
        else {"zero_g": _POSITIONS["zero_g"], "anti_snore": _POSITIONS["memory_1"]}
    )
    assert {name for name in rows if name.startswith("alarm_recall:")} == {
        f"alarm_recall:{p}" for p in positions
    }
    for label, (word, aa) in positions.items():
        if label.startswith("memory_"):
            assert writes[f"memory_recall_{label[-1]}"] == [(0, _control(word))]
        payload = bytes.fromhex(aa) if binary else _control(word, alarm=1)
        assert writes[f"alarm_recall:{label}"] == [(0, payload)]


def _check_motion(rows: dict, writes: dict, *, quest: bool, fault: bool) -> None:
    km = 6 if quest else 10
    head = _control("00000001", km)
    release = _ZERO if quest else _AA_ZERO
    assert writes["stop_all"] == [(0, _ZERO)]
    # Both combined directions release with JSON even on Orbes.
    for name, key in (("hold_both_up", "00000005"), ("hold_both_down", "0000000a")):
        assert writes[name] == [(t, _control(key, km)) for t in range(0, 1000, 10)] + [
            (1000, _ZERO)
        ]
    assert writes["stop:feet_close"] == [
        (t, _control("00000008", km)) for t in range(0, 300, 10)
    ] + [(300, release), (307, _ZERO)]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1378)):
        row = rows[name]
        assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
        assert row["ended_ms"] == end
        assert writes[name] == [(t, head) for t in range(0, end, 10)] + [(end, release)]
    if fault:
        loss = rows["fault:link_loss"]
        assert loss["error"] == "ConnectionError" and loss["elapsed_ms"] == 160
        assert loss["call"]["args"] == ["head_up", 1000]
        assert writes["fault:link_loss"] == [(t, head) for t in range(0, 160, 10)]
        assert rows[_RECONNECT]["handles"][:2] == [[258, _B002], [259, _B004]]
        # The replacement bedmd selects 10 on Quest once, 6 on Orbes persistently.
        for name, key, mode in (("head", "00000002", 10 if quest else 6), ("feet", "00000004", 6)):
            assert writes[f"after_reconnect:{name}"] == [
                (t, _control(key, mode)) for t in range(0, 100, 10)
            ] + [(100, release)]


def _check_feedback(
    run: wire_contract.Timeline, rows: dict, sid: str, *, quest: bool, uart: bool
) -> None:
    published = []
    events = []

    def publish(at: int, key: str, value: object) -> None:
        published.append([at, len(events), "state", "linx_" + key, value])

    def reply(command: str, request: bytes, response: bytes, sub: int = 0) -> int:
        index, op = next(
            (i, op)
            for i, op in enumerate(run.operations, 1)
            if op.command == command and op.payload == request
        )
        events.append([op.at_ms + 7, index, "notify", _RX if uart else _B004, response.hex(), sub])
        return op.at_ms + 7

    def status(command: str, mode: int, sub: int) -> None:
        at = reply(command, _STATUS, b'{"data":{"apld":2,"mgmd":3,"blsw":1}}', sub)
        if quest:
            publish(at, "massage_minutes", 20)
            publish(at, "massage_mode", 3)
        reply(command, _MODE, b'{"bedmd":%d}' % mode, sub)

    silent = sid == "linx:quest:a00a"
    if uart:
        data, result = {
            "linx:orbes:uart_json": ("8e00000001000000", "connection_failed"),
            "linx:quest:uart_json": ("8e000000020a3400", "invalid_version"),
        }.get(sid, ("8e00000002123400", "version_received"))
        at = reply("connect", _ASCII, bytes.fromhex(data))
        publish(at, "setup_reply", result)
        if result == "version_received":
            publish(at, "device_version", "12.3.4")
    elif not silent:
        status("connect", 2 if quest else 0, 0)
    check = "button:linx_self_check"
    publish(rows[check]["at_ms"], "self_check", "running")
    publish(rows[check]["at_ms"], "self_check_detail", None)
    if not uart and not silent:
        at = reply(check, _CHECK, b'{"chkStatu":230,"headPlus":17,"footPlus":9}')
        publish(at, "self_check", "complete")
        publish(
            at,
            "self_check_detail",
            {
                "head_fault": 2,
                "foot_fault": 1,
                "head_massage_connected": True,
                "foot_massage_connected": False,
                "head_ripple": 17,
                "foot_ripple": 9,
                "head_ripple_max": 17,
                "foot_ripple_max": 9,
            },
        )
    if sid in _FAULTS:
        at = rows["fault:link_loss"]["at_ms"] + 160
        events.append([at, "before:fault:link_loss", "disconnect", "-", "", "link_loss"])
        for key in (
            "massage_minutes",
            "massage_mode",
            "device_version",
            "setup_reply",
            "self_check",
            "self_check_detail",
        ):
            publish(at, key, None)
        status(_RECONNECT, 0 if quest else 2, 1)
    assert run.device == events
    assert wire_contract.same_json(run.published, published)


def test_replay_rejects_stale_bed_mode_on_reconnect() -> None:
    snapshot = wire_store.load(family="linx")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, ["linx"], require_full=True)) == {}
        reports = snapshot["scenarios"]["linx"]["info"]["device"]
        assert reports[-1][4:] == [b'{"bedmd":0}'.hex(), 1]
        reports[-1][4] = reports[1][4]
        failure = runner.run(wire_snapshot.replay(snapshot, ["linx"], require_full=True))
        assert "command after_reconnect:head write 0" in failure["linx"]
