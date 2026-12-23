"""Independent P1 checks from Comfort W01–21, Alya tx-01–35 and Rest Assist V01–95."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.langjue import Langjue, build

_SERVICE = "5a020001-c591-e131-0eb8-a30e24fe1275"
_TX = "00000001-0000-0000-0000-000000000000"
_RX = "00000002-0000-0000-0000-000000000000"
_MODES = ["write", "write-without-response"]
_COMFORT = "langjue:head_foot"
_ALYA = "langjue:alya_smart_bed"
_ROTOBED = "langjue:rest_assist"
_LUMBAR = "langjue:rest_assist:4442"
_COMFORT_ROTOBED = "langjue:5515"
# Up, down, all-neutral. Comfort's byte 2 is the width, Alya's byte 5 is.
_MOTION = {
    _COMFORT: ("5508020001018583", "55eb020001016883", "5506020001018383"),
    _ALYA: ("5508010001028583", "55eb010001026883", "5506010001028383"),
    _ROTOBED: ("aa91010001058583838383", "aa74010001056883838383", "aa8f010001058383838383"),
    _LUMBAR: ("aa0e0100010485838383", "aaf10100010468838383", "aa0c0100010483838383"),
    _COMFORT_ROTOBED: ("5591050001018583838383", "5574050001016883838383", "558f050001018383838383"),
}
# Foot down alone, then with the second motor up, then that motor alone.
_OVERLAP = {
    _COMFORT: ("55eb020001018368", "55ed020001018568", "5508020001018583"),
    _ALYA: ("55eb010001028368", "55ed010001028568", "5508010001028583"),
    _ROTOBED: ("aa74010001058368838383", "aa76010001058368838385", "aa91010001058383838385"),
    _LUMBAR: ("aaf10100010483688383", "aaf30100010485688383", "aa0e0100010485838383"),
    _COMFORT_ROTOBED: ("5574050001018368838383", "5576050001018368838385", "5591050001018383838385"),
}
_LOCAL = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))


def test_gatt_roles_startup_and_rejected_frames() -> None:
    layout = {"services": {_SERVICE: [_TX, _RX]}, "properties": {_TX: _MODES, _RX: ["notify"]}}
    route = Route("langjue", None, "", layout, {"product_type": "head_foot"})
    assert build(replace(route, variant="unknown")) is None
    assert build(replace(route, layout={**layout, "services": {"other": [_TX, _RX]}})) is None
    for props in (
        {_TX: [], _RX: ["notify"], "*": _MODES},
        {_TX: ["write"], _RX: ["notify"]},
        {_TX: _MODES, _RX: ["write", "notify"]},
        {_TX: _MODES, _RX: [], "*": ["notify"]},
    ):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    multi = {
        "services": {_SERVICE: ["early", _TX, _RX]},
        "properties": {"*": ["notify"], _TX: _MODES},
    }
    assert build(replace(route, layout=multi)) is None
    rest = replace(route, variant="rest_assist", layout=multi, entry_data={"product_type": "4442"})
    recipe = build(rest)
    assert recipe and isinstance(recipe.bed, Langjue)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="GATT"):
        bed.respond("subscribe", "early", b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write("aa0000008200")
    for frame in ("aa8d00008108000200007efa1cf7", "aa0000008200", "aa0000008300", "aa0000001808"):
        write(frame)
    assert [call.args[1].hex() for call in notify.call_args_list] == [
        "aa000000810104",
        "aa0000008200",
        "aa0000008300",
        "aa000000180102",
    ]
    for invalid in (
        "550e0100010485838383",  # Wrong family marker.
        "aa0f0100010485838383",  # Bad checksum.
        "aa0e0400010185838383",  # Comfort's envelope on the AA route.
        "aa0e0100010483838583",  # The 4442 receiver has no third control.
        "aa010000040101",  # Alya memory index on Rest Assist.
        "aa04000022020004",  # There is no fourth timer setting.
    ):
        with pytest.raises(ValueError):
            write(invalid)
    write("aa0e0100010483838385")
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="release"):
        write("aa0e0100010485838383")
    with pytest.raises(ValueError, match="release"):
        write("aa800000020180")
    write("aa0c0100010483838383")
    bed.respond("before", "-", b"", 0, notify)
    assert bed.intended("lumbar_up", "unsupported", "", declared=False)
    assert not bed.intended("lumbar_up", "unsupported", "", declared=True)
    assert not bed.intended("lumbar_up", "unsupported", "new", declared=False)
    assert not bed.intended("cover:lumbar_open", "unsupported", "", declared=False)
    assert not bed.intended("fault:link_loss", "ConnectionError", "lost", declared=True)


def _capture(
    sid: str, instant: int
) -> tuple[
    wire_store.Snapshot, dict[str, dict], wire_contract.Timeline, dict[str, list[tuple[int, str]]]
]:
    snapshot = wire_store.load(family="langjue")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind != "notify":
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    return info, rows, trace, writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["langjue", *_MOTION])
def test_startup_settings_and_live_alarm(sid: str, instant: int) -> None:
    info, rows, trace, writes = _capture(sid, instant)
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert (
        not info.get("gaps")
        and not info.get("position_pairs")
        and not info.get("interrupted_writes")
    )
    assert info["setup"]["gatt"]["services"][0][0] == _SERVICE
    rest, alya = sid in (_ROTOBED, _LUMBAR), sid == _ALYA
    marker = "aa" if rest else "55"
    zero = "00" if alya else ""
    header = marker + "000000" + zero
    syncs = set()
    replies = {e[1]: (i, e) for i, e in enumerate(trace.device, 1) if e[2] == "notify"}
    for n, op in enumerate(trace.operations, 1):
        offset = op.at_ms - rows[op.command]["at_ms"]
        if op.kind == "notify":
            assert op.characteristic == _RX and offset == 0
            assert op.command in ("connect", "reconnect:fault:link_loss")
            continue
        frame = op.payload
        assert op.characteristic == _TX and frame[0] == int(marker, 16)
        idx = 5 if alya and frame[4] == 0 else 4
        opcode, data = frame[idx], frame[idx + 2 :]
        assert frame[1] == sum(data) & 255
        assert op.kind is (opcode not in (1, 2, 4, 0x10))
        if opcode == 0x30:
            syncs.add(op.command)
            at = _LOCAL[instant] + timedelta(milliseconds=op.at_ms)
            assert data == bytes((at.weekday(), at.hour, at.minute, at.second))
        if opcode == 1:
            assert n not in replies
            continue
        index, (t, _, _, target, payload, sub) = replies[n]
        assert (target, t) == (_RX, op.at_ms + 7)
        assert sub == int(op.command.startswith(("reconnect:", "after_reconnect:")))
        assert payload[:10] == marker + "000000" + f"{opcode:02x}"
        if alya and opcode == 4:
            assert payload == "5500000004"
        if opcode in (0x10, 0x18) and sid != "langjue":
            assert [
                t,
                index,
                "state",
                "under_bed_lights_on",
                opcode == 0x10 and data == b"\x01",
            ] in trace.published

    assert writes["connect"] == [
        (1000, marker + "8d0000" + zero + "8108000200007efa1cf7"),
        (1007, header + "8200"),
        (1014, header + "8300"),
        (1021, header + "1808"),
    ]
    width = {_ROTOBED: 5, _LUMBAR: 4, _COMFORT_ROTOBED: 5}.get(sid, 2)
    assert trace.device[0][4] == marker + "0000008101" + f"{width:02x}"
    if not alya:
        assert [
            rows["stop_all"]["at_ms"] + 7,
            4,
            "diagnostic",
            "reported_motor_count",
            width,
        ] in trace.published
    assert syncs == (
        {"sync_clock", "alarm:once", "alarm:weekly"} if alya or rest else {"sync_clock"}
    )
    for slot in (1, 2, 3):
        code = slot if alya else slot + 4
        for name, opcode in (("program", 4), ("recall", 2)):
            assert writes[f"memory_{name}_{slot}"] == [
                (0, f"{marker}{code:02x}0000{opcode:02x}01{code:02x}")
            ]
    assert writes["preset_flat"] == [(0, marker + "800000020180")]
    once = "aa12000031080001010300080500" if rest else "550d0000" + zero + "31080001010300080000"
    weekly = "aa7c000031080001020441072d00" if rest else "556c0000" + zero + "31080001020441061e00"
    query = header + "320100"
    delay = 7 if rest or alya else 0
    for cmd, frame in (("alarm:once", once), ("alarm:weekly", weekly)):
        assert writes[cmd][-2:] == [(delay, frame), (delay + 7, query)]
        expected = marker + "0000003208" + frame[-16:]
        event = next(
            e
            for e in trace.device
            if e[2] == "notify" and trace.operations[e[1] - 1].command == cmd and e[4] == expected
        )
        prefix = [event[0], trace.device.index(event) + 1, "state"]
        repeat = cmd == "alarm:weekly"
        time = ("07:45" if rest else "06:30") if repeat else ("08:05" if rest else "08:00")
        assert [*prefix, "langjue_alarm_enabled", True] in trace.published
        assert [*prefix, "langjue_alarm_time", time] in trace.published
        assert [
            *prefix,
            "alarm_weekdays",
            ["monday", "sunday"] if repeat else [],
        ] in trace.published
        assert [*prefix, "alarm_wake_action", "zero_g" if repeat else "flat"] in trace.published
    if sid == "langjue":
        return
    assert writes["reconnect:fault:link_loss"] == writes["connect"]
    assert trace.device[-1][4] == marker + "0000003208" + weekly[-16:]
    if rest:
        assert writes["alarm:disable_weekly"] == [
            (0, query),
            (7, "aa7b000031080000020441072d00"),
            (14, query),
        ]
        assert writes["alarm:enable_weekly"] == [(0, query), (7, weekly), (14, query)]
        if sid == _LUMBAR:
            assert any(e[4] == "aa00000032080001020441072d00aa" for e in trace.device)
            assert writes["switch:langjue_alarm_enabled=off"][1] == (
                7,
                "aa25000031080000020441072d00aa",
            )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _MOTION)
def test_massage_order_and_readback(sid: str, instant: int) -> None:
    _, _, trace, writes = _capture(sid, instant)
    rest, alya = sid in (_ROTOBED, _LUMBAR), sid == _ALYA
    name = "switch:langjue_massage_power=on" if rest else "button:langjue_massage_start"
    order = (
        ["20020101", "20020201", "21020001", "22020001"]
        if rest
        else (
            ["20020101", "20020201", "22020001", "21020001"]
            if alya
            else ["20020101", "22020001", "21020001", "20020201"]
        )
    )
    assert [(t, f[-8:]) for t, f in writes[name]] == list(
        zip((0, 50, 100, 150), order, strict=True)
    )
    refresh = writes["button:langjue_massage_refresh"]
    assert [t for t, _ in refresh] == ([0, 100, 200, 300] if alya or rest else [0, 7, 14, 21])
    assert [f[10 if alya else 8 :] for _, f in refresh] == (
        ["280101", "280102", "2a00", "2900"]
        if rest or alya
        else ["2900", "2a00", "280101", "280102"]
    )
    readings = {}
    for index, (t, trigger, kind, _, payload, *_) in enumerate(trace.device, 1):
        if kind == "notify" and trace.operations[trigger - 1].command == "massage:asymmetric":
            readings[payload[8:]] = [t, index, "state"]
    assert [*readings["28020103"], "massage_head_intensity", 3] in trace.published
    assert [*readings["28020202"], "massage_foot_intensity", 2] in trace.published
    if rest:
        assert [*readings["2a0104"], "langjue_massage_mode", "4"] in trace.published
    else:
        assert "2a0103" in readings
    assert [
        *readings["290103" if rest or alya else "290130"],
        "massage_timer",
        30,
    ] in trace.published


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["langjue", *_MOTION])
def test_complete_release_and_link_loss(sid: str, instant: int) -> None:
    _, rows, trace, writes = _capture(sid, instant)
    intended = {name for name, row in rows.items() if row.get("intended")}
    if sid == "langjue":
        assert intended == {
            f"{axis}_{d}" for axis in ("head", "feet", "back", "legs") for d in ("up", "down")
        } | {"lights_on", "lights_off", "massage_off"}
        for end, ms in (("expire", 5), ("stop", 3)):
            row = rows[f"lease:{end}"]
            assert row["call"]["mode"] == "finite_probe" and row["ended_ms"] == ms
            assert writes[f"lease:{end}"] == [(0, "55800000020180"), (7, "5506020001018383")]
        return
    up, down, stop = _MOTION[sid]
    rest = sid in (_ROTOBED, _LUMBAR)
    for name, frame in (("open", up), ("close", down)):
        assert writes[f"cover:back_{name}"] == [(0, frame), (500, frame), (1000, stop)]
        assert writes[f"stop:back_{name}"] == [(0, frame), (300, stop), (307, stop)]
    for end, ms, count in (("expire", 2000, 4), ("stop", 1375, 3)):
        row = rows[f"lease:{end}"]
        assert (row["ended_ms"], row["before_release"]) == (ms, count)
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert writes[f"lease:{end}"] == [(i * 500, down) for i in range(count)] + [
            (ms, stop)
        ]
    first, both, second = _OVERLAP[sid]
    assert writes["overlap:two_slots"] == [
        (0, first), (100, both), (600, both), (900, stop), (907, second), (1100, stop),
    ]
    if rest:
        assert len(intended) == 22
        for probe in intended - {"fault:link_loss"}:
            assert rows[probe]["status"] == "unsupported" and rows[probe]["inputs"]
            assert rows[probe]["call"]["before"] == {"wait_ms": 500}
        if sid == _LUMBAR:
            assert writes["cover:lumbar_open"][0] == (0, "aa0e0100010483838385")
            assert "lumbar_up" in intended
            assert all(
                op.payload[8] == 0x83 for op in trace.operations if op.payload[4:5] == b"\x01"
            )
    else:
        assert intended == {"fault:link_loss"}
    fault = rows["fault:link_loss"]
    assert writes["fault:link_loss"] == [(0, up)]
    assert fault["elapsed_ms"] == 500 and fault["error"] == "ConnectionError"
    lost = trace.device[-6]
    assert lost == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    first = 260 if sid == _LUMBAR else 258
    assert rows["reconnect:fault:link_loss"]["handles"][-2:] == [[first, _TX], [first + 1, _RX]]


async def test_replay_rejects_a_valid_stale_alarm() -> None:
    snapshot = wire_store.load(family="langjue")
    assert await wire_snapshot.replay(snapshot, [_ROTOBED], require_full=True) == {}
    events = snapshot["scenarios"][_ROTOBED]["info"]["device"]
    assert events[-1][4] == "aa00000032080001020441072d00"
    events[-1][4] = next(e[4] for e in events if e[4] == "aa00000032080001010300080500")
    failure = await wire_snapshot.replay(snapshot, [_ROTOBED], require_full=True)
    assert "published at" in failure[_ROTOBED]
