"""MLILY 3.1.1 (31100) P1/P2 literals, product gates and December alarm addendum."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Notify, Route
from scripts.wire_beds.mlily0 import Mlily, build
from scripts.wire_contract import Operation

_FIXTURES = Path(__file__).parent / "fixtures/mlily0"
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_ADD, _CANCEL = "6e07010177", "6e07010278"
_REAPPLY = "button:mlily0_reapply_alarm"
_RESTORED = "mlily0:restored-alarm"
_READING = "mlily0:restored-reading"
_RECONNECT = "reconnect:fault:link_loss"
_MOTOR_30 = "6e200e010202000064011e2c0151"
_MOTOR_31 = "6e200e010202000064011f2c0152"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="mlily0")


def _frame(op: int, a: int, b: int) -> str:
    return bytes((0x6E, op, a, b, (0x6E + op + a + b) % 256)).hex()


class _Run:
    """Associate feedback with the delivered write and its own diagnostic sample."""

    def __init__(self, snapshot: wire_store.Snapshot, sid: str, instant: int) -> None:
        case = snapshot["scenarios"][sid]
        wire_store.require_full(case)
        info = case["info"]
        self.rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        self.trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
        self.product = info["setup"]["protocol_variant"]
        ((self.service, (self.tx, self.rx)),) = info["setup"]["gatt"]["services"]
        assert info["setup"]["gatt"]["properties"] == {
            self.tx: ["write", "write-without-response"],
            self.rx: ["notify"],
        }
        assert info["receiver"] == "model" and not info.get("interrupted_writes")
        subscriptions = [(0, "connect", self.rx, "notify", b"")]
        if sid == "mlily0":
            subscriptions.append(
                (self.rows[_RECONNECT]["at_ms"], _RECONNECT, self.rx, "notify", b"")
            )
        end = "session:unsubscribe"
        subscriptions.append((self.rows[end]["at_ms"], end, self.rx, "unnotify", b""))
        assert [op for op in self.trace.operations if op.kind is not False] == subscriptions
        assert self.trace.operations[-1] == subscriptions[-1]
        self.writes: dict[str, list[Operation]] = defaultdict(list)
        last = -100
        for op in self.trace.operations:
            if op.kind is False:
                assert op.characteristic == self.tx
                assert op.at_ms - last >= 100
                self.writes[op.command].append(op)
                last = op.at_ms
        samples = {
            (at, count): value
            for at, count, kind, key, value in self.trace.published
            if (kind, key) == ("diagnostic", "events")
        }
        self.replies: dict[Operation, tuple[int, str, dict]] = {}
        subscription = 0
        for count, (at, trigger, kind, uuid, frame, sub) in enumerate(self.trace.device, 1):
            if kind == "disconnect":
                assert sid == "mlily0" and sub == "link_loss"
                subscription += 1
                continue
            op = self.trace.operations[trigger - 1]
            assert (at, kind, uuid, sub) == (op.at_ms + 7, "notify", self.rx, subscription)
            assert op.kind is False and op not in self.replies
            self.replies[op] = count, frame, samples[at, count]

    def frames(self, name: str) -> list[str]:
        return [op.payload.hex() for op in self.writes[name]]

    def offsets(self, name: str) -> list[int]:
        return [op.at_ms - self.rows[name]["at_ms"] for op in self.writes[name]]

    def angles(self, name: str) -> list[int]:
        return [self.replies[op][2]["motor"]["angle"] for op in self.writes[name][:2]]


def _check_motion(run: _Run) -> None:
    move, stop = ("24", "6e") if run.service == _N1 else ("6e01002493", "6e01006edd")
    assert run.frames("back_up") == [move] * 10 + [stop]
    assert run.offsets("back_up") == list(range(100, 1101, 100))
    assert run.angles("back_down") == [40, 39]
    for op, frame, angle in zip(
        run.writes["back_up"][:2], (_MOTOR_30, _MOTOR_31), (30, 31), strict=True
    ):
        _, packet, events = run.replies[op]
        assert packet == frame
        assert events["motor"] == {"angle": angle, "type": 1, "height": 10.0, "monitorHeight": 30.0}
    for name, ended, ticks, releases, angles in (
        ("lease:expire", 2000, 19, [2000], [0, 1]),
        ("lease:stop", 1375, 13, [1400, 1500], [19, 20]),
    ):
        row = run.rows[name]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert call["move"]["args"] == ["mlily0_HeadUp", 30000]
        assert (row["status"], row["ended_ms"], row["before_release"]) == ("ok", ended, ticks)
        assert run.frames(name) == [move] * ticks + [stop] * len(releases)
        assert run.offsets(name) == [*range(100, 100 * (ticks + 1), 100), *releases]
        assert run.angles(name) == angles

    for name, direction in (("head_up", 0), ("head_down", 1)):
        if run.product in {"bedHP", "bednl400"}:
            code = (0x41 if run.product == "bedHP" else 0x3F) + direction
            pillow = f"{code:02x}" if run.service == _N1 else _frame(1, 0, code)
            assert run.frames(name) == [pillow] * 10 + [stop]
        else:
            row = run.rows[name]
            assert row["status"] == "error" and row["intended"] and not run.frames(name)
            assert (row["error"], row["detail"]) == (
                "ValueError",
                "Action unavailable for this MLILY Remote product",
            )


def _check_alarm(run: _Run, name: str, start: datetime, repeat: bool) -> None:
    ops = run.writes[name]
    row = run.rows[name]
    cancel = name == "alarm:cancel"
    assert row["status"] == "ok" and ops[1].at_ms - ops[0].at_ms == 100
    if cancel:
        expected = {}
        assert row["call"]["args"][0]["alarm"]["enabled"] is False
        assert run.frames(name) == ["6e05000073", "6e06000074"]
    else:
        daily = name != "alarm:once"
        if name == _REAPPLY:
            hour, minute = 8, 4
            wake, code = {"bedM6": ("memory_2", 0x2F), "bedc": ("reading", 0xF2)}[run.product]
        else:
            requested = row["call"]["args"][0]["alarm"]
            assert requested["enabled"] is True and requested["reference_time"] == "local_start"
            assert requested["weekdays"] == (list(range(7)) if daily else [])
            hour, minute, wake = requested["hour"], requested["minute"], requested["wake_action"]
            assert (hour, minute) == ((2, 30) if daily else (8, 4))
            code = {
                "memory_1": 0x2E,
                "memory_2": 0xF0,
                "reading": 0x30,
                "deep_sleep": 0xC5,
                "lounge": 0x59,
                "flat": 0x31,
            }[wake]
        local = start + timedelta(milliseconds=row["at_ms"])
        # HA measures from this minute's boundary. The app truncates elapsed seconds.
        minutes = ((hour - local.hour) * 60 + minute - local.minute) % 1440 or 1440
        expected = {"hour": hour, "minute": minute, "wake_action": wake, "daily": daily}
        frames = [_frame(5, minutes % 256, 0), _frame(6, minutes // 256, code)]
        if repeat:
            frames.append("6e1401fe81" if daily else "6e1400fe80")
            assert ops[2].at_ms - ops[1].at_ms == 107
        assert run.frames(name) == frames
    ordinal, reply, events = run.replies[ops[1]]
    assert reply == (_CANCEL if cancel else _ADD)
    assert events["alarm_cancelled" if cancel else "alarm_added"] is True
    assert [
        ops[-1].at_ms + 7,
        ordinal,
        "diagnostic",
        "last_acknowledged_alarm",
        expected,
    ] in run.trace.published


@pytest.mark.parametrize("instant", [0, 1])
def test_products_on_all_six_links(snapshot: wire_store.Snapshot, instant: int) -> None:
    links = {
        "n1" if row["name"].endswith("Nordic") else row["name"][-2:].lower(): tuple(
            row[k].lower() for k in ("service", "write", "declared_notify")
        )
        for row in json.loads((_FIXTURES / "gatt.json").read_text())
    }
    products = {p["key"]: p for p in json.loads((_FIXTURES / "products.json").read_text())}
    assert (len(products), len(links)) == (27, 6)
    assert set(snapshot["scenarios"]) == {
        "mlily0",
        _RESTORED,
        _READING,
        *(f"mlily0:{key}:{link}" for key in products for link in links),
    }
    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    for sid, case in snapshot["scenarios"].items():
        run = _Run(snapshot, sid, instant)
        key, layout = {
            "mlily0": ("bedc", "w1"),
            _RESTORED: ("bedM6", "n1"),
            _READING: ("bedc", "w1"),
        }.get(sid, sid.split(":")[1:])
        assert (run.product, run.service, run.tx, run.rx) == (key, *links[layout]), sid
        _check_motion(run)
        local = start + timedelta(milliseconds=run.rows["sync_clock"]["at_ms"])
        assert run.frames("sync_clock") == [
            _frame(0x13, local.hour, local.minute),
            _frame(0x14, local.second, 0xFF),
        ]
        alarm, repeat = bool(products[key]["groups"][3]), products[key]["repeat"]
        assert case["info"]["time_controls"] == (["clock", "alarm"] if alarm else ["clock"])
        assert ("alarm:once" in run.rows) == ("alarm:cancel" in run.rows) == alarm
        assert ("alarm:daily" in run.rows) == repeat
        assert (_REAPPLY in run.rows) == (sid in (_RESTORED, _READING))
        for name in (_REAPPLY, "alarm:once", "alarm:daily", "alarm:cancel"):
            if name in run.rows:
                _check_alarm(run, name, start, repeat)
        assert [
            value
            for _, _, kind, field, value in run.trace.published
            if kind == "state" and field == "mlily0_saved_alarm_available"
        ] == ([True, False] if alarm else [])


@pytest.mark.parametrize("instant", [0, 1])
def test_link_loss_stops_the_hold_and_reconnects(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    base = _Run(snapshot, "mlily0", instant)
    fault = base.rows["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 300
    assert (fault["error"], fault["detail"]) == (
        "ConnectionError",
        "MLILY Remote BLE session changed",
    )
    assert base.offsets("fault:link_loss") == [100, 200]
    assert base.frames("fault:link_loss") == ["6e01002594"] * 2
    assert base.angles("fault:link_loss") == [32, 31]
    assert [
        fault["at_ms"] + 250,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in base.trace.device
    assert base.rows[_RECONNECT]["handles"] == [[258, base.tx], [259, base.rx]]
    assert base.angles("after_reconnect:head") == [31, 32]
    assert base.frames("after_reconnect:head") == ["6e01002493"] * 3 + ["6e01006edd"]


@pytest.mark.parametrize("instant", [0, 1])
def test_product_specific_presets_and_speaker_keys(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    base = _Run(snapshot, "mlily0:bedc:w1", instant)
    assert base.frames("button:mlily0_exit_limit") == ["6e02010071"]
    assert base.frames("memory_recall_1") == ["6e01002e9d"]
    assert base.frames("memory_program_1") == ["6e01002b9a"]
    assert base.offsets("memory_program_1") == [3000]
    # F2 is absent from bedc's picker. M6 alone cannot prove that the
    # saved default is admitted, as its 2F also names the Yoga choice.
    reading = _Run(snapshot, _READING, instant)
    assert reading.frames(_REAPPLY)[1] == "6e0601f267"
    assert reading.frames("alarm:once")[1] == "6e060130a5"
    m6 = _Run(snapshot, _RESTORED, instant)
    assert m6.frames("memory_recall_2") == ["f0"] and m6.frames("memory_program_2") == ["f1"]
    assert m6.frames(_REAPPLY)[1] == "6e06012fa4"
    assert m6.frames("alarm:once")[1] == "6e0601f065"
    assert m6.trace.published[0] == [0, 0, "state", "mlily0_saved_alarm_available", True]

    m2 = _Run(snapshot, "mlily0:M2Pro:w2", instant)
    assert m2.frames("button:mlily0_sleepposition") == ["6e0100c534", "6e01006edd"]
    assert m2.offsets("button:mlily0_sleepposition") == [93, 193]
    assert m2.frames("hold_mlily0_SleepPosition") == ["6e0100c534", "6e01006edd"]
    assert m2.offsets("hold_mlily0_SleepPosition") == [93, 1000]
    assert m2.frames("button:mlily0_bedlight") == ["6e01003cab"]
    _, frame, events = m2.replies[m2.writes["button:mlily0_bedlight"][0]]
    assert frame == "6e200903010200019e" and events["white_led"] is True
    _, frame, events = m2.replies[m2.writes["button:mlily0_massagemodealloff"][0]]
    assert frame == "6e20090206020000a1" and events["deviceMassagePowerStatusEvent"] is False
    hp = _Run(snapshot, "mlily0:bedHP:n1", instant)
    assert hp.frames("button:mlily0_helpgetup") == ["3d"]
    assert hp.frames("button:mlily0_helpgetup_save") == ["f8"]
    assert hp.frames("hold_mlily0_LumberUp") == ["3f"] * 10 + ["6e"]
    assert "button:music_play_pause" not in hp.rows
    for sid, track, stop in (
        ("mlily0:bedm10:w1", "6e0100d746", "6e01006edd"),
        ("mlily0:bedm3promusic:n1", "d7", "6e"),
    ):
        music = _Run(snapshot, sid, instant)
        assert music.frames("button:music_play_pause") == [track, stop]
        assert music.offsets("button:music_play_pause") == [93, 193]
        assert music.frames("number:mlily0_music_volume=15") == ["6e88d10fd6"]
        assert music.frames("select:mlily0_music_sync=high") == ["6e88d203cb"]
        assert not any("music" in op.command for op in music.replies)


def _nordic(product: str = "bedc") -> Mlily:
    layout = {"services": {_N1: [_TX, _RX]}, "properties": {_TX: ["write"], _RX: ["notify"]}}
    recipe = build(Route("mlily0", product, "label", layout, {}))
    assert recipe and isinstance(recipe.bed, Mlily)
    return recipe.bed


def test_receiver_checks_transactions_and_remembers_the_released_pose() -> None:
    bed = _nordic()
    packets: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _RX
        packets.append(frame.hex())

    def send(ms: int, frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="Unexpected MLILY write"):
        send(0, "24")
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="Unavailable MLILY frame"):
        send(100, "6e01002493")
    with pytest.raises(ValueError, match="Unavailable MLILY key"):
        send(100, "41")
    send(100, "24")
    with pytest.raises(ValueError, match="100 ms"):
        send(199, "24")
    send(200, "24")
    with pytest.raises(ValueError, match="before STOP"):
        send(300, "2b")
    send(300, "6e")
    send(400, "2b")
    send(500, "31")
    send(600, "6e")
    send(700, "2e")
    send(800, "25")
    send(900, "6e")
    assert packets == [_MOTOR_30, _MOTOR_31, "6e200e01020200006401202c0153"]
    packets.clear()
    send(1000, "6e13080992")
    with pytest.raises(ValueError, match="clock seconds"):
        send(1100, "6e1401fe81")
    send(1100, "6e140aff8b")
    assert bed.clock == (8, 9, 10)
    send(1200, "6e052c009f")
    with pytest.raises(ValueError, match="checksum"):
        send(1300, "6e06012ea2")
    with pytest.raises(ValueError, match="countdown or preset"):
        send(1300, "6e0601f065")
    assert not packets
    send(1300, "6e06012ea3")
    assert packets == [_ADD]
    with pytest.raises(ValueError, match="repeat selector"):
        send(1400, "6e05000073")
    send(1400, "6e1401fe81")
    send(1500, "6e05000073")
    assert bed.alarm == (300, 0x2E, True) and packets == [_ADD]
    send(1600, "6e06000074")
    assert bed.alarm is None and packets == [_ADD, _CANCEL]
    send(1700, "6e052c009f")
    send(1800, "6e06012ea3")
    bed.respond("disconnect", "-", b"", 1850, notify)
    bed.respond("subscribe", _RX, b"", 1900, notify)
    bed.respond("before", "-", b"", 1900, notify)
    with pytest.raises(ValueError, match="Unavailable MLILY frame"):
        send(2000, "6e1401fe81")
    assert bed.alarm is None


def test_only_known_products_and_endpoints_can_explain_a_rejection() -> None:
    def select(props: dict, service: str = _N1, product: str = "bedc"):
        layout = {"services": {service: [_TX, _RX]}, "properties": props}
        return build(Route("mlily0", product, "label", layout, {}))

    assert select({}, product="unknown") is None
    assert select({}, service="0000fee9-0000-1000-8000-00805f9b34fb") is None
    assert select({"*": ["write", "notify"], _TX: []}) is None
    assert select({"*": ["write", "notify"], _TX: ["write-without-response"]}) is None
    assert select({"*": [], _TX: ["write"]}) is None
    default = select({})
    assert default and isinstance(default.bed, Mlily) and default.bed.rx == _TX
    args = ("head_up", "ValueError", "Action unavailable for this MLILY Remote product")
    assert _nordic().intended(*args, declared=False)
    assert not _nordic("bedHP").intended(*args, declared=False)
    assert not _nordic().intended(*args, declared=True)
    assert not _nordic().intended("head_up", "ValueError", "other", declared=False)
    assert not _nordic().intended(
        "fault:link_loss", "ConnectionError", "MLILY Remote BLE session changed", declared=True
    )


def test_w2_requires_global_framed_keys_on_its_own_writer() -> None:
    layout = wire_inputs.load_inputs("mlily0").layouts["mlily_remote:w2"]
    recipe = build(Route("mlily0", "bedc", "label", layout, {}))
    assert recipe
    tx = "d44bc439-abfd-45a2-b575-925416129622"
    rx = "d44bc439-abfd-45a2-b575-925416129611"
    packets: list[tuple[str, str]] = []

    def notify(uuid: str, frame: bytes) -> None:
        packets.append((uuid, frame.hex()))

    respond = recipe.bed.respond
    respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="Unexpected MLILY write"):
        respond("write", _TX, bytes.fromhex("6e01002493"), 100, notify)
    with pytest.raises(ValueError, match="Invalid MLILY frame"):
        respond("write", tx, b"\x24", 100, notify)
    with pytest.raises(ValueError, match="Unavailable MLILY frame"):
        respond("write", tx, bytes.fromhex("6e01012494"), 100, notify)  # No side selector.
    respond("write", tx, bytes.fromhex("6e01002493"), 100, notify)
    respond("write", tx, bytes.fromhex("6e01006edd"), 200, notify)
    assert packets == [(rx, _MOTOR_30)]


async def test_acknowledged_writer_and_missing_release(monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = wire_inputs.load_inputs("mlily0").scenarios["mlily0:bedM6:n1"]
    # A synthetic NOTIFY before the nominal RX must receive the subscription.
    first = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"
    layout = {"services": {_N1: [_TX, first, _RX]}, "properties": {"*": ["notify"], _TX: ["write"]}}
    case = await wire_snapshot.capture_scenario(scenario, layout, family="mlily0")
    assert case["receiver"] == "model" and not case.get("gaps")
    commands = {k: v for k, v in case["commands"].items() if wire_store.visible(v)}
    for delta in ({}, case["second"]["commands"]):
        rows = dict(wire_contract.ordered(commands, delta))
        assert rows["connect"]["writes"] == [[0, first, "notify", "", 1, 0]]
        assert rows["back_up"]["writes"] == [
            [100, _TX, True, "24", 10, 100],
            [1100, _TX, True, "6e", 1, 0],
        ]
        assert all(op[1] == _TX and op[2] is True for op in rows["alarm:once"]["writes"])

    respond = Mlily.respond

    def omit_stop(
        bed: Mlily, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if action == "write" and data == b"\x6e" and bed.held == 0x24:
            return b""
        return respond(bed, action, uuid, data, now_ms, notify)

    monkeypatch.setattr(Mlily, "respond", omit_stop)
    with pytest.raises(ValueError, match="Missing MLILY STOP before next command"):
        await wire_snapshot.capture_scenario(scenario, layout, family="mlily0")


def test_file_only_replay_rejects_a_stale_angle_and_a_stale_add_ack(
    snapshot: wire_store.Snapshot,
) -> None:
    swaps = {"mlily0:bedM11:w1": (_MOTOR_31, _MOTOR_30), _RESTORED: (_CANCEL, _ADD)}
    selected = {sid: deepcopy(snapshot["scenarios"][sid]) for sid in swaps}
    isolated = {**snapshot, "scenarios": selected}
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(isolated, require_full=True))
        for sid, (target, earlier) in swaps.items():
            events = selected[sid]["info"]["device"]
            index = next(i for i, event in enumerate(events) if event[4] == target)
            assert any(e[4] == earlier for e in events[:index])
            events[index][4] = earlier
        failures = runner.run(wire_snapshot.replay(isolated, require_full=True))
    for sid in swaps:
        assert "published" in failures[sid]
