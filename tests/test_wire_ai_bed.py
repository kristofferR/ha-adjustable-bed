"""Direct BLE exchanges on the separate AI Bed and MPE Smart Bedding routes."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from functools import reduce
from operator import xor
from types import SimpleNamespace

import pytest

from scripts import wire_calls, wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ai_bed import _crc, build
from tests import ai_bed_adaptive_vectors as adaptive

_FAMILY = "ai_bed"
_NUMBERED = {
    "ai_bed": 500,
    "ai_bed:201": 300,
    "ai_bed:209": 500,
    "mpe_v2": 300,
    "mpe_v2:202": 500,
    "mpe_v2:203": 300,
    "mpe_v2:305": 500,
}
_HJ = ("ai_bed:hj001", "ai_bed:qrrm", "mpe_v2:hj001", "mpe_v2:qrrm")
_LIMOS = ("ai_bed:limos", "mpe_v2:limos")
_ADAPTIVE = ("ai_bed:h122", "ai_bed:m62bs", "mpe_v2:h122", "mpe_v2:m62bs")
_SPEAKERS = ("ai_bed", "ai_bed:209")
_SETTINGS = (*_SPEAKERS, "mpe_v2:305")
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_HJ_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_HJ_NOTIFY = "d44bc439-abfd-45a2-b575-925416129601"
_MATTRESS_WRITE = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
_MATTRESS_NOTIFY = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
_STOP = "aa080800000000aa"
_STATUS = "aa04228c"
_QUERY = "aa0741020407ed"


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(case.bed_type, case.protocol_variant, "arbitrary", layout, case.entry_data)


def _silent(*_: object) -> None:
    pytest.fail("unexpected notification")


def test_receiver_requires_the_selected_app_name_and_gatt_roles() -> None:
    route = _route("ai_bed:209")
    assert build(route)
    assert build(replace(route, bed_type="mpe_v2")) is None
    assert build(replace(route, variant="305")) is None
    assert build(replace(route, entry_data={"ble_device_name": "MpeV2L-3"})) is None
    props = route.layout["properties"] = {"*": ["write", "notify"], _FFE1: []}
    assert build(route) is None
    del props[_FFE1]
    assert build(route)
    props[_FFE1] = ["write-without-response"]
    assert build(route) is None

    route = _route("mpe_v2:h122")
    props = route.layout["properties"] = {"*": ["indicate"], _MATTRESS_WRITE: ["write"]}
    assert build(route)
    props[_MATTRESS_NOTIFY] = ["read"]
    assert build(route) is None
    route.layout["services"] = {_FFE1: [_MATTRESS_WRITE, _MATTRESS_NOTIFY]}
    del route.layout["properties"]
    assert build(route) is None


def test_numbered_receiver_needs_both_releases_on_the_same_link() -> None:
    recipe = build(_route("ai_bed:201"))
    assert recipe
    bed = recipe.bed
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _FFE1, bytes.fromhex(_STATUS), 0, _silent)
    bed.respond("subscribe", _FFE1, b"", 0, _silent)
    for bad in (
        "aa080801000000aa",
        "aa080801000200a9",
        "aa06140c00b4",
        "aa051c01b2",
        _QUERY,
        _STOP,
    ):
        with pytest.raises(ValueError):
            bed.respond("write", _FFE1, bytes.fromhex(bad), 10, _silent)
    reports: list[bytes] = []
    bed.respond(
        "write", _FFE1, bytes.fromhex("aa080801000000ab"), 307, lambda _, b: reports.append(b)
    )
    assert reports == [bytes.fromhex("bb1323010024160000000001010c0f000000bb")]
    for count in range(2):
        with pytest.raises(ValueError, match="both releases"):
            bed.respond("before", "-", b"", 600, _silent)
        with pytest.raises(ValueError, match="both releases"):
            bed.respond("write", _FFE1, bytes.fromhex("aa06140200ba"), 600, _silent)
        bed.respond("write", _FFE1, bytes.fromhex(_STOP), 607 + 7 * count, _silent)
    bed.respond("before", "-", b"", 615, _silent)


def test_keypad_acceptance_is_app_specific() -> None:
    for sid, good, wrong in (
        ("ai_bed:limos", "dd86655c88f60bb73498", "dd86655c88f60bb7347a"),
        ("mpe_v2:limos", "dd86655c88f60bb7347a", "dd86655c88f60bb73498"),
        ("ai_bed:qrrm", "6e010031a0", "6e01002e9d"),
        ("mpe_v2:qrrm", "6e01002e9d", "6e01002e9c"),
    ):
        recipe = build(_route(sid))
        assert recipe
        bed = recipe.bed
        writer, receiver = (_FFE1, _FFE1) if sid in _LIMOS else (_HJ_WRITE, _HJ_NOTIFY)
        bed.respond("subscribe", receiver, b"", 0, _silent)
        with pytest.raises(ValueError):
            bed.respond("write", writer, bytes.fromhex(wrong), 7, _silent)
        bed.respond("write", writer, bytes.fromhex(good), 14, _silent)
        with pytest.raises(ValueError):
            bed.respond("write", writer, bytes.fromhex(_STOP), 21, _silent)


def test_audio_inputs_are_link_scoped() -> None:
    recipe = build(_route("mpe_v2:305"))
    assert recipe
    bed = recipe.bed

    def receive(_: str, _frame: bytes) -> None:
        pass

    def write(frame: str) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), 0, receive)

    bed.respond("subscribe", _FFE1, b"", 0, receive)
    write("aa06a9ffff05")
    with pytest.raises(ValueError):
        write("aa06a9010105")  # Plugged, capability still unknown.
    write("aa04a30d")
    write("aa06a9010105")
    write(_STATUS)
    write("aa053e0190")
    with pytest.raises(ValueError):
        write("aa053e0190")  # A second step needs a fresh reading.
    bed.respond("disconnect", "-", b"", 1, _silent)
    bed.respond("subscribe", _FFE1, b"", 2, receive)
    with pytest.raises(ValueError):
        write("aa06a9010105")


def test_shared_speaker_and_local_time_calls_reject_unsupported_values() -> None:
    start = datetime.fromisoformat("2026-01-02T03:04:05+00:00")
    call = {"entity": "media_player", "key": "speaker", "action": "play"}
    ctrl = SimpleNamespace(controller_media_player_specs=())
    with pytest.raises(ValueError, match="no media_player spec"):
        wire_calls.resolve(ctrl, call, start)
    spec = SimpleNamespace(
        key="speaker",
        play_fn=None,
        pause_fn=None,
        previous_fn=None,
        next_fn=None,
        set_volume_fn=None,
        volume_min=0,
        volume_max=31,
    )
    ctrl.controller_media_player_specs = (spec,)
    for action in ("play", "pause", "next", "previous", "shuffle"):
        with pytest.raises(ValueError, match="unsupported media player action"):
            wire_calls.resolve(ctrl, {**call, "action": action}, start)
    volume = {**call, "action": "set_volume"}
    with pytest.raises(ValueError, match="speaker volume"):
        wire_calls.resolve(ctrl, {**volume, "value": 5}, start)
    spec.set_volume_fn = lambda *_: None
    for invalid in (-1, 32, 0.5, True):
        with pytest.raises(ValueError, match="speaker volume"):
            wire_calls.resolve(ctrl, {**volume, "value": invalid}, start)
    for invalid_time in ([24, 0], [6, 60], [-1, 15]):
        with pytest.raises(ValueError):
            wire_calls.resolve(
                ctrl,
                wire_calls.method(
                    "set_sleep_schedule", {"local_time": [22, 30]}, {"local_time": invalid_time}
                ),
                start,
            )


class Trace:
    """Expand a single clock overlay, keeping write offsets and reply ordinals."""

    def __init__(self, snapshot: dict, sid: str, instant: int) -> None:
        case = snapshot["scenarios"][sid]
        self.instant = instant
        info = case["info"]
        self.info = {**info, **info["second"]} if instant else info
        self.rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        self.run = wire_contract.timeline(case, snapshot["chars"], instant)
        self.writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in self.run.operations:
            if op.kind != "notify":
                self.writes[op.command].append(
                    (op.at_ms - self.rows[op.command].get("at_ms", 0), op.payload.hex())
                )

    def frames(self, name: str) -> list[str]:
        return [frame for _, frame in self.writes[name]]

    def replies(self, name: str, prefix: str = "") -> list[tuple[str, dict]]:
        result = []
        for i, (at, trigger, kind, _, frame, _) in enumerate(self.run.device, 1):
            if (
                kind != "notify"
                or self.run.operations[trigger - 1].command != name
                or not frame.startswith(prefix)
            ):
                continue
            states = {
                key: value
                for t, n, event, key, value in self.run.published
                if (t, n, event) == (at, i, "state")
            }
            result.append((frame, states))
        return result


@pytest.fixture(scope="module", params=(0, 1))
def traces(request: pytest.FixtureRequest) -> dict[str, Trace]:
    snapshot = wire_store.load(family=_FAMILY)
    assert set(snapshot["scenarios"]) == {*_NUMBERED, *_HJ, *_LIMOS, *_ADAPTIVE}
    return {sid: Trace(snapshot, sid, request.param) for sid in snapshot["scenarios"]}


def test_gatt_delivery_and_rejection_scope(traces: dict[str, Trace]) -> None:
    for sid, t in traces.items():
        if sid in _HJ:
            service, writer, notifier = (
                "0000fee9-0000-1000-8000-00805f9b34fb",
                _HJ_WRITE,
                _HJ_NOTIFY,
            )
        elif sid in _ADAPTIVE:
            service, writer, notifier = (
                "8653000a-43e6-47b7-9cb0-5fc21d4ae340",
                _MATTRESS_WRITE,
                _MATTRESS_NOTIFY,
            )
        else:
            service, writer, notifier = "0000ffe0-0000-1000-8000-00805f9b34fb", _FFE1, _FFE1
        assert t.info["setup"]["gatt"]["services"] == [
            [service, list(dict.fromkeys((writer, notifier)))]
        ]
        assert (
            t.info["receiver"] == "model"
            and not t.info.get("gaps")
            and not t.info.get("interrupted_writes")
        )
        assert not any(row[2] == "position" for row in t.run.published)
        subscriptions = []
        for op in t.run.operations:
            if op.kind == "notify":
                assert op.characteristic == notifier
                subscriptions.append(op.command)
            else:
                assert op.characteristic == writer
                assert op.kind is (sid == "ai_bed" and op.payload.hex() == _QUERY)
                if sid in _NUMBERED:
                    assert (
                        op.payload[:2] == bytes((0xAA, len(op.payload)))
                        and reduce(xor, op.payload) == 0
                    )
        assert subscriptions == (
            ["connect", "reconnect:fault:link_loss"] if sid in _SETTINGS else ["connect"]
        )
        for at, trigger, kind, uuid, payload, sub in t.run.device:
            if kind == "disconnect":
                assert sid in _SETTINGS and sub == "link_loss"
                continue
            op = t.run.operations[trigger - 1]
            assert kind == "notify" and uuid == notifier
            assert at == op.at_ms + (0 if op.kind == "notify" else 7)
            assert sub == int(
                sid in _SETTINGS and at >= t.rows["reconnect:fault:link_loss"]["at_ms"]
            )
            if sid in _NUMBERED:
                frame = bytes.fromhex(payload)
                assert frame[:2] == bytes([0xBB, len(frame)]) and reduce(xor, frame) == 0
        for command in ("lights_on", "lights_off", "sync_clock"):
            offered = sid in (
                ("ai_bed", "ai_bed:201")
                if command == "sync_clock"
                else ("ai_bed", "ai_bed:209", "mpe_v2:202")
            )
            if not offered:
                assert t.rows[command]["intended"] and t.rows[command]["error"] == "ValueError"
                assert not t.writes[command]
        assert not t.writes["stop_all"]


def _renewed(t: Trace, key: str, interval: int, frame: str, *, releases: bool) -> None:
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = t.rows[name]
        call = row["call"]
        assert call["move"]["args"] == [key, 30000]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        last = end - 1 if releases else end
        expected = [(ms, frame) for ms in range(interval, last + 1, interval)]
        assert (row["ended_ms"], row["before_release"]) == (end, len(expected))
        if releases:
            expected.extend(((end, _STOP), (end + 7, _STOP)))
        assert t.writes[name] == expected


@pytest.mark.parametrize("sid", _NUMBERED)
def test_numbered_motion_and_preset_selectors(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    interval = _NUMBERED[sid]
    for control, frame in (
        ("head_up", "aa080801000000ab"),
        ("head_down", "aa080802000000a8"),
        ("foot_up", "aa080800000100ab"),
        ("foot_down", "aa080800000200a8"),
        ("both_up", "aa080801000100aa"),
        ("both_down", "aa080802000200aa"),
    ):
        release = 1007 if interval == 500 else 1000
        expected = [(ms, frame) for ms in range(interval, 1001, interval)] + [
            (release, _STOP),
            (release + 7, _STOP),
        ]
        assert t.writes[f"hold_{control}"] == t.writes[f"button:ai_bed_{control}"] == expected
    _renewed(t, "head_up", interval, "aa080801000000ab", releases=True)
    for key, recall, save in (
        ("sleep", "aa06140200ba", None),
        ("deep", "aa06140600be", "aa06140500bd"),
        ("leisure", "aa06140400bc", "aa06140300bb"),
        ("relax", "aa06140800b0", "aa06140700bf"),
        ("sleep_aid", "aa06140f00b7", "aa06140e00b6"),
        (
            ("wake_up", "aa06140c00b4", None)
            if sid in ("ai_bed", "mpe_v2:305")
            else ("decomp", "aa06141100a9", "aa06141000a8")
        ),
    ):
        assert t.writes[f"button:ai_bed_{key}_recall"] == [(0, recall)]
        assert t.writes[f"button:ai_bed_{key}_program"] == ([(0, save)] if save else [])
    assert "aa07c900000064" in t.frames("background")
    height = 35
    for name in ("lease:expire", "lease:stop"):
        samples = t.replies(name, "bb132301")
        if not sid.startswith("ai_bed"):
            assert not samples
            continue
        assert len(samples) == t.rows[name]["before_release"]
        for frame, states in samples:
            height += 1
            assert bytes.fromhex(frame)[5:7] == bytes((height, 22))
            status = json.loads(states["ai_bed_raw_state"])
            assert (status["height1"], status["height2"]) == (height, 22)
        for at, trigger, kind, _, _, _ in t.run.device:
            if kind == "notify" and (op := t.run.operations[trigger - 1]).command == name:
                assert op.payload.hex() == "aa080801000000ab"
                assert at < t.rows[name]["at_ms"] + t.rows[name]["ended_ms"]


@pytest.mark.parametrize("sid", _HJ)
def test_hj_and_qrrm_screen_keys(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    assert not t.run.device
    for key, tail in (
        ("head_rise", "2493"),
        ("head_down", "2594"),
        ("foot_rise", "2695"),
        ("foot_down", "2796"),
        ("both_rise", "2998"),
        ("both_down", "2a99"),
    ):
        frame = "6e0100" + tail
        assert t.writes[f"button:ai_bed_{key}"] == [(0, frame)]
        assert t.writes[f"hold_{key}"] == [(ms, frame) for ms in range(30, 1001, 30)]
    _renewed(t, "head_rise", 30, "6e01002493", releases=False)
    assert t.frames("button:ai_bed_recall_sleep") == ["6e010031a0"]
    for key, recall, program in (
        ("leisure", "2e9d", "2b9a"),
        ("relax", "45b4", "66d5"),
        ("deep", "46b5", "69d8"),
        ("sleep_aid", "2f9e", "2c9b"),
        ("decomp", "309f", "2d9c"),
    ):
        for action, tail in (("recall", recall), ("program", program)):
            name = f"button:ai_bed_{action}_{key}"
            if sid == "ai_bed:qrrm":
                assert name not in t.rows
            else:
                assert t.writes[name] == [(0, "6e0100" + tail)]


@pytest.mark.parametrize("sid", _LIMOS)
def test_limos_trailer_and_deep_program_stream(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    assert not t.run.device
    ai = sid == "ai_bed:limos"
    up = "dd86655c88f60bb73498" if ai else "dd86655c88f60bb7347a"
    deep = "dd49f740ef79427f971d" if ai else "dd49f740ef79427f975c"
    program = "dd568df00f9cf1430897" if ai else "dd568df00f9cf143085a"
    assert t.writes["button:ai_bed_head_up"] == [(0, up)]
    assert t.writes["hold_head_up"] == [(ms, up) for ms in range(100, 1001, 100)]
    _renewed(t, "head_up", 100, up, releases=False)
    assert t.writes["button:ai_bed_deep_program"] == [
        (0, program),
        *((ms, deep) for ms in range(100, 1001, 100)),
    ]


@pytest.mark.parametrize("sid", ("ai_bed", "ai_bed:201", "ai_bed:209"))
def test_local_clock_weekdays_and_alarm_readback(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    assert t.writes["alarm:enable"] == [(0, "aa0820061e7f14f1")]
    assert t.writes["alarm:weekdays"] == [(0, "aa0820061e2514ab")]
    assert t.writes["alarm:disable"] == [(0, "aa08200000001496")]
    name = "alarm:readback"
    assert t.frames(name)[0] == (_QUERY if sid == "ai_bed:209" else _STATUS)
    samples = t.replies(name, "bb0c2302")
    assert len(samples) == (2 if sid == "ai_bed:209" else 1)
    for frame, states in samples:
        assert bytes.fromhex(frame)[7:10] == bytes([6, 30, 0x25])
        wake = json.loads(states["ai_bed_raw_state"])
        assert (wake["wakeHour"], wake["wakeMinute"], wake["wakeWeek"]) == (6, 30, 37)
    if sid == "ai_bed:209":
        assert t.info["time_controls"] == ["alarm"]
        return
    assert t.info["time_controls"] == ["clock", "alarm"]
    start = datetime.fromisoformat(
        ("2026-01-02T03:04:05+00:00", "2026-07-16T02:19:56+05:45")[t.instant]
    )
    assert t.writes["sync_clock"][0] == (0, _STATUS)
    assert t.writes["sync_clock"][1][0] == 507
    clocks = [
        (i, op)
        for i, op in enumerate(t.run.operations, 1)
        if op.payload[:3] == bytes.fromhex("aa1104")
    ]
    assert len(clocks) == 3  # Startup, manual and either status readback or a fresh link.
    for trigger, op in clocks:
        local = start + timedelta(milliseconds=op.at_ms)
        assert op.payload[3:10] == bytes(
            [local.isoweekday(), 26, local.month, local.day, local.hour, local.minute, local.second]
        )
        assert op.payload[10:-1] == bytes.fromhex("f1044f701aa0")
        replies = [(n, e) for n, e in enumerate(t.run.device, 1) if e[1] == trigger]
        [(n, reply)] = replies
        assert reply[4] == "bb110500000000000000000000000000af"
        received = (local + timedelta(milliseconds=7)).isoformat()
        assert [op.at_ms + 7, n, "state", "ai_bed_clock_ack", received] in t.run.published


def test_primary_settings_and_vibration_rollback(traces: dict[str, Trace]) -> None:
    t = traces["ai_bed"]
    assert t.writes["waist:repeat"] == [(0, "aa061000328e"), (7, "aa06100000bc")]
    assert t.frames("inflation:enable") == ["aa071e061e7fd4"]
    assert t.writes["inflation:disable"] == [(0, _STATUS), (7, "aa071e061e00ab")]
    [(report, states)] = t.replies("inflation:disable", "bb0c2302")
    assert report == "bb0c2302061e7f0000000afb"
    assert json.loads(states["ai_bed_raw_state"])["inflationWeek"] == 127
    assert t.writes["vibration:preview"] == [
        (0, "aa09a10201050f010a"),
        (67, "aa051801b6"),
        (134, "aa06160101ba"),
        (3141, "aa06160202ba"),
        (3148, "aa09a1020104050101"),
    ]
    assert t.frames("vibration:apply") == ["aa09a10201050f000b"]
    assert t.replies("speaker:play", "bb0ea2")[0][0] == "bb0ea202000000020506030f071f"
    for key, request, reply, value in (
        ("capabilities", "aa04a30d", "bb07a403010218", 2),
        ("firmware", "aa04a50b", "bb08a60301020316", "1.2.3"),
        ("build_target", "aa04a709", "bb0aa8030102024d3264", "BED-M2"),
    ):
        name = "button:ai_bed_" + key
        assert t.frames(name) == [request]
        assert t.replies(name)[-1][0] == reply
        assert t.replies(name)[-1][1]["ai_bed_" + key] == value
    first = t.replies("button:ai_bed_build_target")[0]
    assert first[0] == "bb0ca8030002044245442d74" and "ai_bed_build_target" not in first[1]


def test_comfort_and_mpe_settings_have_different_publications(traces: dict[str, Trace]) -> None:
    for sid in ("ai_bed", "ai_bed:209", "mpe_v2:202"):
        t = traces[sid]
        assert t.frames("lights_on") == ["aa051c01b2"]
        assert t.frames("lights_off") == ["aa051c00b3"]
        assert t.frames("switch:ai_bed_massage_head=on") == ["aa06160100bb"]
        assert t.frames("switch:ai_bed_massage_foot=off") == ["aa06160002b8"]
        assert t.frames("massage_timer_30") == ["aa051a03b6"]
    _, status = traces["ai_bed:209"].replies("lease:expire")[0]
    assert status["under_bed_lights_on"] is False
    assert status["ai_bed_massage_mode"] == "3" and status["massage_timer"] == 30
    for sid in ("mpe_v2:202", "mpe_v2:305"):
        t = traces[sid]
        esp = sid == "mpe_v2:305"
        command = "button:mpe_read_settings"
        assert t.frames(command) == ([_STATUS, "aa04a30d"] if esp else [_STATUS])
        assert t.replies(command, "bb142305")[0][0] == "bb1423050800010100020608010a00161e00018f"
        diagnostic = {
            key: value for _, _, kind, key, value in t.run.published if kind == "diagnostic"
        }
        assert diagnostic["inflation_and_wake"]["wakeHour"] == 8
        timer = diagnostic["wake_and_sleep_timer"]
        assert (timer["headGear"], timer["footGear"], timer["sleepMinute"]) == (3, 4, 30)
        if esp:
            assert t.replies("connect")[0][0] == "bb0e23081632252403041e0014b6"
            heat = diagnostic["heating"]
            assert (heat["waistLevel"], heat["footLevel"], heat["remainingSeconds"]) == (2, 3, 1820)
            assert diagnostic["capabilities"]["capability_byte"] == 4


@pytest.mark.parametrize("sid", _SPEAKERS)
def test_music_keys_query_the_speaker_and_publish_its_reply(
    traces: dict[str, Trace], sid: str
) -> None:
    t = traces[sid]
    assert t.replies("background", "bb0f2304")[0][0] == "bb0f23040101051400000001000c8f"
    assert t.writes["button:ai_bed_sleep_aid_reset"] == [
        (0, "aa09610200001301d2"),
        (1507, "aa0a390f010100000096"),
    ]
    assert t.writes["sleep_aid:save"] == [(0, "aa09610200000001c1"), (5007, "aa0a390f010102030f98")]
    assert t.writes["sleep_aid:timed"] == [
        (0, "aa0961011e011304cb"),
        (5007, "aa0a390f010102030f98"),
    ]
    assert t.frames("music:track_12") == ["aa05630cc0"]
    for action, key, playing, track, volume in (
        ("play", "aa055901f7", True, "12", 20),
        ("next", "aa056202cf", True, "1", 20),
        ("previous", "aa056201cc", True, "12", 20),
        ("set_volume", "aa056005ca", True, "12", 5),
        ("pause", "aa055902f4", False, "12", 5),
    ):
        name = "speaker:" + action
        assert t.writes[name] == [(0, key), (7, _QUERY)]
        [(frame, state)] = t.replies(name, "bb0f2304")
        assert bytes.fromhex(frame)[6:8] == bytes([int(track), volume])
        assert state["ai_bed_music_playing"] is playing
        assert state["ai_bed_music_track"] == track and state["ai_bed_music_volume"] == volume
    [(reply, state)] = t.replies("speaker:play", "bb0f2307")
    assert reply == "bb0f2307000000020313041e010f96"
    assert json.loads(state["ai_bed_raw_state"])["musicStopMinutes"] == 30


def test_mpe_blind_music_keys_and_two_sided_speaker(traces: dict[str, Trace]) -> None:
    for sid in ("mpe_v2:202", "mpe_v2:305"):
        t = traces[sid]
        assert t.writes["switch:ai_bed_music=on"] == [(0, "aa055901f7")]
        assert t.writes["button:ai_bed_music_next"] == [(0, "aa056202cf")]
        assert t.writes["number:ai_bed_music_volume=31"] == [(0, "aa05601fd0")]
        assert not any(name.startswith("speaker:") for name in t.rows)
    t = traces["mpe_v2:305"]
    command = "switch:ai_bed_bone_conduction_"
    assert t.replies("button:mpe_read_settings", "bb07a4") == [
        ("bb07a40301041e", {"ai_bed_bone_conduction_capable": True})
    ]
    for name in ("connect", "reconnect:fault:link_loss"):
        assert t.writes[name] == [(0, "aa06a9ffff05"), (47, "aa04a30d")]
        assert t.replies(name, "bb07a4")[0][0] == "bb07a40301041e"
    assert not t.replies("reconnect:fault:link_loss", "bb07a9")
    [(frame, state)] = t.replies("connect", "bb07a9")
    assert frame == "bb07a901000115" and state["ai_bed_bone_conduction_right"] is True
    for side, frames in (
        ("left=on", [(0, "aa06a9010105")]),
        ("left=off", [(0, "aa06a9000104")]),
        ("right=on", [(0, "aa06a9000104")]),
        ("right=off", [(0, "aa06a9000005")]),
    ):
        assert t.writes[command + side] == frames
        negative = "unanswered:" + side
        assert (
            t.rows[negative]["error"] == "ServiceValidationError" and t.rows[negative]["intended"]
        )
        assert t.writes[negative] == [(0, "aa06a9ffff05")] and not t.replies(negative)


@pytest.mark.parametrize("sid", _SETTINGS)
def test_volume_steps_then_link_loss_and_unanswered_queries(
    traces: dict[str, Trace], sid: str
) -> None:
    t = traces[sid]
    query = {"ai_bed": [_QUERY], "ai_bed:209": [_QUERY, _STATUS], "mpe_v2:305": [_STATUS]}[sid]
    for target, key, levels in (
        (1, "aa053e0293", range(4, 0, -1)),
        (10, "aa053e0190", range(1, 11)),
    ):
        name = f"number:ai_bed_voice_volume={target}"
        assert t.frames(name) == query + [key, *query] * (len(levels) - 1)
        samples = t.replies(name, "bb0c2302")
        assert [state["ai_bed_voice_volume"] for _, state in samples] == [
            level for level in levels for _ in query
        ]
        negative = f"unanswered:voice={target}"
        assert t.rows[negative]["error"] == "HomeAssistantError" and t.rows[negative]["intended"]
        assert t.frames(negative) == query and not t.replies(negative)
    fault = t.rows["fault:link_loss"]
    assert t.writes["fault:link_loss"] == [(500, "aa080800000200a8")]
    assert fault["elapsed_ms"] == 650
    assert [
        fault["at_ms"] + 650,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in t.run.device
    assert t.rows["reconnect:fault:link_loss"]["handles"] == [[258, _FFE1]]
    assert t.writes["after_reconnect:motion"] == [
        (500, "aa080800000200a8"),
        (1000, "aa080800000200a8"),
        (1007, _STOP),
        (1014, _STOP),
    ]


def test_adaptive_negative_checksum_and_model_boundaries() -> None:
    # MPE's three checksum-stage examples. F9 reaches the exceptional table entry.
    for data, trailer in (("f8", "bec2"), ("f9", "8002"), ("aa1015", "9def")):
        assert _crc(bytes.fromhex(data)).to_bytes(2, "little").hex() == trailer
    # M62BS p7 alone at 100. Formatting 8E with one leading zero still leaves
    # three digits. A repaired two-byte trailer is not an app frame.
    body = bytes.fromhex("aa1025aad4df3bd13f71f9e639472f921bb2e0919ae0bfbfc27c5729ab07fad5fe7bcf")
    assert _crc(body) == 0x8E
    recipe = build(_route("ai_bed:m62bs"))
    assert recipe
    bed = recipe.bed
    refusal = "The mattress protocol cannot encode these settings. Choose a different firmness level or time."
    reason = "number:mpe_right_shoulder_firmness=100"
    assert bed.intended(reason, "ServiceValidationError", refusal, declared=True)
    assert not bed.intended(reason, "ServiceValidationError", "unexpected", declared=True)
    assert not bed.intended("manual:right:95", "ServiceValidationError", refusal, declared=True)
    bed.respond("subscribe", _MATTRESS_NOTIFY, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="three-digit"):
        bed.respond("write", _MATTRESS_WRITE, body + bytes.fromhex("8e00"), 10, _silent)
    for invalid in (
        adaptive.ZONE_FRAMES["left", "shoulder"][0],
        adaptive.MODE_FRAMES["auto", 1, True],
        adaptive.HEARTBEAT_FRAME[:-2] + "00",
    ):
        with pytest.raises(ValueError):
            bed.respond("write", _MATTRESS_WRITE, bytes.fromhex(invalid), 20, _silent)


# P4 manual memory vectors from MPE's own December 5 addendum, all six at 15.
_MPE_MEMORY = {
    "h122": (
        "aa1025eba9f15e230ea3aaa9f9e5ce8e6c1d7682475777fa03375683e27d4315315612128c",
        "aa1025795cb718c1f8c0958256ce40f99c406409b683f7aecffa063657cb1c6efc3dede643",
    ),
    "m62bs": (
        "aa1025b0e0884363c4454d517efec8daff0b4082475777fa03375683e27d4315315612d58e",
        "aa1025aad4df3bd13f71f9e639472f921bb2e009b683f7aecffa063657cb1c6efc3ded08ac",
    ),
}


@pytest.mark.parametrize("sid", _ADAPTIVE)
def test_adaptive_finite_controls_and_sleep_window(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    ai = sid.startswith("ai_bed:")
    h122 = sid.endswith(":h122")
    assert t.info["no_lease"] and not t.info["time_controls"]
    # Both addenda give these exact mode vectors. Only AI Bed hides the
    # right group on M62BS. The left and right manual grids remain available.
    for (mode, side, enabled), frame in adaptive.MODE_FRAMES.items():
        key = f"switch:mpe_{('left', 'right')[side]}_{mode}={'on' if enabled else 'off'}"
        if ai and not h122 and side:
            assert key not in t.rows
        else:
            assert t.writes[key] == [(0, frame), (2007, frame)]
    for option, frame in adaptive.ADJUSTMENT_FRAMES.items():
        assert t.writes[f"select:mpe_adjustment_mode={option}"] == [(0, frame)]
    for name, ms in (("lease:expire", 1750), ("lease:stop", 800)):
        row = t.rows[name]
        assert row["call"]["mode"] == "finite_probe" and row["ended_ms"] == ms
        assert row["before_release"] == 1
        assert t.writes[name] == [(0, "aa1015d3fff93deafed0f4ee55a33d26d968e3dad1")]
    assert t.writes["background"][0] == (15000, adaptive.HEARTBEAT_FRAME)
    assert t.frames("sleep:app_example") == [
        adaptive.SCHEDULE_FRAME if ai else "aa101546f07b08bd629541a86c9cda1a36a70b6e8c"
    ]
    assert t.rows["sleep:schedule"]["call"]["args"] == [
        {"local_time": [22, 30]},
        {"local_time": [6, 15]},
    ]
    assert t.frames("sleep:schedule") == ["aa1015abb4ad284621f80cfad2846efddd5d876435"]
    upper = "number:mpe_right_shoulder_firmness=100"
    if h122:
        assert t.frames(upper) == [
            "aa1025795cb718c1f8c0958256ce40f99c4064919ae0bfbfc27c5729ab07fad5fe7bcf60ef"
        ]
    else:
        assert not t.frames(upper) and t.rows[upper]["intended"]
        assert t.frames("manual:right:95") == [
            "aa1025aad4df3bd13f71f9e639472f921bb2e02c227783fd5d90830d7632f89afc1f1a3172"
        ]


@pytest.mark.parametrize("sid", _ADAPTIVE)
def test_adaptive_monitor_assembly_and_side_memory(traces: dict[str, Trace], sid: str) -> None:
    t = traces[sid]
    app, model = sid.split(":")
    initial = t.replies("connect")
    if app == "ai_bed":
        assert tuple(frame for frame, _ in initial) == adaptive.MONITOR_CHUNKS
        for (side, zone), frames in adaptive.ZONE_FRAMES.items():
            assert t.frames(f"manual:{side}:{zone}") == [frames[0 if model == "h122" else 1]]
        expected = [15, 20, 25, 30, 35, 40] * 2
        memory = [adaptive.RECALL_FRAMES[side, model == "h122"] for side in ("left", "right")]
    else:
        expected = [15] * 12
        memory = _MPE_MEMORY[model]
    assert all(not states for _, states in initial[:-1])
    _, state = initial[-1]
    assert state["mpe_left_auto"] is True and state["mpe_right_floating"] is True
    assert (
        state["mpe_left_adaptive_countdown"] == 60 and state["mpe_right_adaptive_countdown"] == 120
    )
    assert state["mpe_left_shoulder_firmness"] == 15
    assert state["mpe_right_leg_firmness"] == 60 and state["mpe_right_hip_firmness"] == 75
    assert "mpe_adjustment_mode" not in state
    for side, frame in zip(("left", "right"), memory, strict=True):
        assert t.writes["memory:" + side] == [(0, frame)]
        chunks = t.replies("memory:" + side)
        assert [len(bytes.fromhex(payload)) for payload, _ in chunks] == [20, 20, 20, 9]
        assert all(not state for _, state in chunks[:-1])
        assert chunks[-1][1][f"mpe_{side}_leg_firmness"] == expected[2]
    assert [
        v
        for _, _, kind, key, v in t.run.published
        if (kind, key) == ("diagnostic", "adaptive_firmness")
    ] == [expected]


async def test_replay_rejects_valid_stale_reports_from_each_app() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    for sid, earlier, later, prefix in (
        ("ai_bed", "speaker:play", "speaker:next", "bb0f2304"),
        ("mpe_v2:m62bs", "memory:left", "memory:right", ""),
    ):
        case = snapshot["scenarios"][sid]
        run = wire_contract.timeline(case, snapshot["chars"], 0)
        messages: dict[str, list[list]] = defaultdict(list)
        for event in case["info"]["device"]:
            if event[2] == "notify" and event[4].startswith(prefix):
                messages[run.operations[event[1] - 1].command].append(event)
        assert messages[earlier] and messages[later]
        for previous, current in zip(messages[earlier], messages[later], strict=True):
            current[4] = previous[4]
    ids = ["ai_bed", "mpe_v2:m62bs"]
    failures = await wire_snapshot.replay(snapshot, ids, require_full=True)
    for sid in ids:
        assert "published at" in failures[sid]
