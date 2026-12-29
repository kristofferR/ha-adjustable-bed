"""BedTech 8.1.0 routing and Bed Tech 2.8.3 Classic A1-A3 wire evidence."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.bedtech import build
from scripts.wire_contract import Timeline
from tests.bedtech_vectors import APP_FRAMES
from tests.richmat_vectors import FROZEN_FRAMES as LEGACY_FRAMES

_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_W1 = "d44bc439-abfd-45a2-b575-925416129600"
_R1 = "d44bc439-abfd-45a2-b575-925416129601"
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_G6 = "26f66991-68ee-c2be-444d-b95c3f2dc38a"
_CERM = "bedtech_classic:advanced"
_KJRM = "bedtech_classic:calendar"
_CFRM = ("bedtech_classic:cfrm", "bedtech_classic:cfrm_mode2")
_CLASSIC = (
    "bedtech_classic",
    _CERM,
    _KJRM,
    *_CFRM,
    "bedtech_classic:fixed_aerm",
    "bedtech_classic:model_3i",
    "bedtech_classic:model_ktrm",
)


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="bedtech")


def _trace(snapshot: dict, sid: str, instant: int) -> Timeline:
    return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)


def _writes(trace: Timeline, command: str) -> list[tuple[int, str]]:
    ops = [op for op in trace.operations if op.command == command]
    return [(op.at_ms - ops[0].at_ms, op.payload.hex()) for op in ops]


def _pulse(frame: str, count: int, period: int = 100) -> list[tuple[int, str]]:
    return [(i * period, frame) for i in range(count)]


def _feedback(
    trace: Timeline,
    command: str,
    request: str,
    reply: str,
    *,
    subscription: int = 0,
) -> dict:
    """Find the matching input by GATT ordinal, then only state published by that input."""
    for index, (at, trigger, event, _, raw, sub) in enumerate(trace.device, 1):
        if raw != reply or not isinstance(trigger, int):
            continue
        op = trace.operations[trigger - 1]
        if (op.command, op.payload.hex()) != (command, request):
            continue
        assert (event, sub, at) == ("notify", subscription, op.at_ms + 7)
        return {
            k: v
            for ms, source, kind, k, v in trace.published
            if (ms, source, kind) == (at, index, "state")
        }
    pytest.fail(f"Missing {reply} after {command} wrote {request}")


@pytest.mark.parametrize("model", sorted(set(APP_FRAMES) - {"bt9000"}))
def test_app_reachable_frames_setup_timer_and_refresh_only_stop(snapshot: dict, model: str) -> None:
    sid = f"bedtech:{model}"
    case = snapshot["scenarios"][sid]
    rows = case["commands"]
    assert case["info"]["setup"]["gatt"]["services"] == [[_FEE9, [_W1]]]
    assert case["info"]["time_controls"] == []
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        assert all(op.characteristic == _W1 for op in trace.operations)
        assert all(event[2] == "disconnect" for event in trace.device)
        assert {op.payload for op in trace.operations} >= set(APP_FRAMES[model].values())
        assert _writes(trace, "connect") == _writes(trace, "stop_all") == []
        if model.endswith("fh"):
            # This explicit Stop follows an autonomous preset in the capture.
            # Lease release below proves that stopping held motion sends no frame.
            assert _writes(trace, "cover:back_stop") == [
                (0, "6e01012494"), (100, "6e01012494"), (207, "6e01006edd"),
            ]
        else:
            assert _writes(trace, "cover:back_stop") == []
        assert _writes(trace, "app:connectionTest") == _pulse("6e01002493", 19, 107)
        for name in ("cover:back_open", "app:connectionTest", "lease:expire", "lease:stop"):
            assert all(op.kind is False for op in trace.operations if op.command == name)
        for name in ("preset_flat", "memory_recall_1", "memory_program_2"):
            assert all(op.kind is True for op in trace.operations if op.command == name)
        for end, deadline in (("expire", 2000), ("stop", 1375)):
            row = rows[f"lease:{end}"]
            assert row["call"]["renew_after_ms"] == 800
            assert row["ended_ms"] == deadline
            writes = _writes(trace, f"lease:{end}")
            assert writes == _pulse("6e01002594", row["before_release"])
            assert deadline - 100 <= writes[-1][0] <= deadline

        for action, literal, minutes in (
            ("massage_off", "6e01005ecd", 0),
            ("massage_timer_10", "6e01005fce", 10),
            ("massage_timer_20", "6e010063d2", 20),
        ):
            if action in rows:
                assert _writes(trace, action) == [(0, literal)]
                assert [rows[action]["at_ms"] + 7, 0, "state", "massage_timer", minutes] in trace.published
        if model == "bt2500":
            assert rows["app:lightToggle"]["intended"] and not _writes(trace, "app:lightToggle")


@pytest.mark.parametrize("model", ["bt3000fh", "btx4fh", "btx5fh"])
def test_fh_heads_change_bank_and_share_foot_presets_and_light(snapshot: dict, model: str) -> None:
    sid = f"bedtech:{model}"
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        assert _writes(trace, "cover:back_open") == _pulse("6e01002493", 10)
        assert _writes(trace, "right:headUp") == _pulse("6e01012494", 10)
        assert _writes(trace, "right:footUp") == _pulse("6e01002695", 10)
        assert _writes(trace, "right:presetFlat") == [(0, "6e010031a0")]
        assert _writes(trace, "right:memory1Save") == [(0, "6e01002b9a")]
        assert _writes(trace, "both:headDown") == [
            (i * 100 + delay, frame)
            for i in range(10)
            for delay, frame in ((0, "6e01002594"), (7, "6e01012595"))
        ]
        for stop in ("both:stopAfterFlat", "unscoped:stopAfterFlat"):
            assert _writes(trace, stop) == [
                (0, "6e010031a0"),
                (7, "6e01002493"), (14, "6e01012494"),
                (107, "6e01002493"), (114, "6e01012494"),
                (221, "6e01006edd"),
            ]
        if model != "btx4fh":
            assert _writes(trace, "right:headMassageUp") == [(0, "6e01014cbc")]
            assert _writes(trace, "right:headMassageDown") == [(0, "6e01014dbd")]
            assert _writes(trace, "right:lightToggle") == [(0, "6e01003cab")]


def test_bt9000_status_and_actuators_in_both_wire_instants(snapshot: dict) -> None:
    sid = "bedtech:bt9000"
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == []
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        assert _feedback(trace, "connect", "eed00100c0", "eed0010006070864032d175a0000000001") == {
            "under_bed_lights_rgb": [6, 7, 8],
            "light_level": 100,
            "under_bed_lights_on": True,
            "bt9000_music_volume": 50,
            "bt9000_bass": 26,
            "bt9000_sonic_massage": 100,
        }
        assert all(p[1] != 1 for p in trace.published)
        assert {op.payload for op in trace.operations} >= set(APP_FRAMES["bt9000"].values())
        for name, payload in (
            ("cover:bt9000_frame_rear_open", "ee01050000010000c0"),
            ("cover:bt9000_frame_front_open", "ee01050000004000c0"),
            ("cover:bt9000_frame_open", "ee01050000014000c0"),
            ("hold_bt9000_switch_audio", "ee010500000c0c00c0"),
        ):
            assert _writes(trace, name) == _pulse(payload, 10)
        assert _writes(trace, "app:connectionTest") == _pulse("ee01050000000100c0", 19, 107)
        assert all(op.kind is False for op in trace.operations if op.command == "app:connectionTest")
        assert all(op.kind is True for op in trace.operations if op.payload and op.command != "app:connectionTest")


def test_unselected_compatibility_route_keeps_its_finite_release(snapshot: dict) -> None:
    for instant in (0, 1):
        trace = _trace(snapshot, "bedtech", instant)
        assert {op.payload.hex() for op in trace.operations} == LEGACY_FRAMES["bedtech"]
        assert all(op.characteristic == _W1 and op.kind is True for op in trace.operations)
        assert not trace.device
        assert _writes(trace, "lease:expire") == [
            *_pulse("6e01002493", 4, 107),
            (375, "6e01005ecd"),
        ]
        assert _writes(trace, "lease:stop") == [
            *_pulse("6e01002493", 3, 107),
            (245, "6e01005ecd"),
            (252, "6e01005ecd"),
        ]


@pytest.mark.parametrize("sid", _CLASSIC)
def test_classic_setup_order_mode_and_release(snapshot: dict, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    service, tx, rx = (_FEE9, _W1, _R1) if sid == _KJRM else (_UART, _TX, _RX)
    assert case["info"]["setup"]["gatt"]["services"] == [[service, [tx, rx]]]
    init = [
        "6e02010071",
        "6e08010178",
        "6e0a000179",
        "6e1a000088",
        "5e1a000179",
        "5e1b00017a",
        "6e2100008f",
    ]
    interval = 407 if sid == _CERM else 307
    setup = [(0, ""), (300, "6e9a000008")] + [
        (607 + i * interval, raw) for i, raw in enumerate(init)
    ]
    if sid == _CERM:
        setup.extend(
            (3856 + 407 * i, raw)
            for i, raw in enumerate(
                [
                    "6e9a100018",
                    "6e9a300139",
                    "6e9a30023a",
                    "6e9a30033b",
                    "6e9a30043c",
                    "6e9aa000a8",
                    "6e9ab000b8",
                ]
            )
        )
    else:
        setup.append((3056, "6e9ac000c8"))
    if sid == _KJRM:
        setup.append((3663, "6e2008050100009c"))
    else:
        assert case["commands"]["sync_clock"]["intended"]
    mode2 = sid == _CFRM[1]
    press, end = ("6e01022495", "6e01026edf") if mode2 else ("6e01002493", "6e01006edd")
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        assert trace.operations[0] == (0, "connect", rx, "notify", b"")
        for op in trace.operations:
            if op.kind == "notify":
                assert op.characteristic == rx
            else:
                assert op.characteristic == tx and op.kind is (sid != _KJRM)
            if op.payload.startswith(b"\x6e\x01"):
                assert op.payload[2] == (2 if mode2 else 0)
        assert all(e[3] == rx for e in trace.device if e[2] == "notify")
        assert _writes(trace, "connect") == setup
        assert _writes(trace, "stop_all") == [(0, end)]
        assert _writes(trace, "stop:head_open") == [*_pulse(press, 3), (420, end), (427, end)]
        move = "6e01002594" if sid == _CERM else press
        for name, deadline, count in (("lease:expire", 2000, 20), ("lease:stop", 1375, 14)):
            row = case["commands"][name]
            assert row["call"]["renew_after_ms"] == 800
            assert (row["ended_ms"], row["before_release"]) == (deadline, count)
            release = [(deadline + 120, end)]
            if name == "lease:stop":
                release.append((deadline + 127, end))  # Explicit STOP also sends END.
            assert _writes(trace, name) == _pulse(move, count) + release


@pytest.mark.parametrize("sid", _CFRM)
def test_cfrm_live_lock_and_snore_callbacks_follow_corrected_consumers(
    snapshot: dict, sid: str
) -> None:
    mode2 = sid == _CFRM[1]
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        # INIT grants the snore page but its offset comparison never selects a preset.
        initial = _feedback(trace, "connect", "6e2100008f", "6e214500d4")
        assert "richmat_mh_snore" not in initial
        lock = "6e23010a9c" if mode2 else "6e23000a9b"
        index = next(i for i, e in enumerate(trace.device, 1) if e[4] == lock)
        stamp, trigger = trace.device[index - 1][:2]
        assert trigger == "before:head_up"
        assert [
            row
            for row in trace.published
            if row[1] == index and row[3] == "richmat_mh_smart_light_lock"
        ] == [[stamp, index, "state", "richmat_mh_smart_light_lock", not mode2]]
        assert not any(
            op.payload[3:4] == b"\xc0" and op.payload[:2] == b"\x6e\x01" for op in trace.operations
        )
        for option, normal, split, report in (
            ("off", "6e13000081", "6e13020083", "6e230021b2"),
            ("anti_snore", "6e130046c7", "6e130246c9", "6e234621f8"),
            ("zero_g", "6e130045c6", "6e130245c8", "6e234521f7"),
        ):
            command = f"select:richmat_mh_snore={option}"
            if mode2 and option == "anti_snore":
                # A2's exact two chunks must both belong to the same request.
                first = next(i for i, event in enumerate(trace.device) if event[4] == "6e23")
                assert trace.device[first][:4] == trace.device[first + 1][:4]
                assert all(p[1] != first + 1 for p in trace.published)
                report = "4621f8"
            state = _feedback(trace, command, split if mode2 else normal, report)
            assert state["richmat_mh_snore"] == option


def test_garm_speaker_keys_rgb_and_session_feedback(snapshot: dict) -> None:
    for instant in (0, 1):
        trace = _trace(snapshot, "bedtech_classic", instant)
        for raw in ("6e0100d443", "6e0100d544", "6e0100d645", "6e0100d847"):
            assert _writes(trace, f"button:richmat_mh_{raw[6:8]}") == [
                (0, raw),
                (127, "6e01006edd"),
            ]
        assert _writes(trace, "light:rgb") == [(0, "6e0cff128b6e0d345605")]
        assert _writes(trace, "number:richmat_mh_light_timer_minutes=15") == [(0, "6e0b038400")]
        for action, request, reply, status in (
            ("start", "6e88c210c8", "6e90c210d0", "running"),
            ("stop", "6e88c220d8", "6e90c220e0", "stopped"),
        ):
            state = _feedback(trace, f"button:richmat_mh_{action}_detection", request, reply)
            assert state["richmat_mh_detection"] == status
        for option, request, reply in (
            ("off", "6e13000081", "6e07010278"),
            ("anti_snore", "6e130046c7", "6e07010177"),
        ):
            state = _feedback(trace, f"select:richmat_mh_snore={option}", request, reply)
            assert state["bedtech_snore_enabled"] is (option != "off")


@pytest.mark.parametrize("sid", ["bedtech_classic", *_CFRM, "bedtech_classic:model_3i", _CERM])
def test_countdown_uses_live_local_minute_and_acks_second_half(snapshot: dict, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ([] if sid == _CERM else ["alarm"])
    alarm = case["commands"]["alarm:enable"]["call"]["args"][0]["alarm"]
    assert (alarm["enabled"], alarm["hour"], alarm["minute"], alarm["wake_action"]) == (
        True,
        7,
        30,
        "memory_1",
    )
    # 03:04 -> 07:30 is 266 minutes, 02:20 -> 07:30 is 310. Kathmandu
    # crossed a minute boundary since startup at 02:19:56.
    for instant, low in enumerate(("6e050a007d", "6e053600a9")):
        trace = _trace(snapshot, sid, instant)
        for action, first, second, reply, value in (
            ("enable", low, "6e06012ea3", "6e07010177", "set"),
            ("disable", "6e05000073", "6e06000074", "6e07010278", "cancelled"),
        ):
            name = f"alarm:{action}"
            assert _writes(trace, name) == [(0, first), (307, second)]
            state = _feedback(trace, name, second, reply, subscription=int(sid == _CERM))
            assert state["richmat_mh_alarm"] == value


def test_l2_local_clock_and_live_slot_save_disable_delete(snapshot: dict) -> None:
    case = snapshot["scenarios"][_KJRM]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    query = "6e2008050100009c"
    # Epoch is big-endian. The zone byte carries whole hours (+05), but
    # the calendar includes the full Kathmandu offset and rolls to July 16.
    for instant, (sync, enable, disable) in enumerate(
        (
            (
                ("6e200c080201695735b70051", "6e200d08030138010203041700"),
                ("6e200c080201695735c5005f", "6e200d0803013801020304250e"),
                ("6e200c080201695735c60060", "6e200d0803013801020304260f"),
            ),
            (
                ("6e200c0802016a57ef02055c", "6e200d08030138071002140e1a"),
                ("6e200c0802016a57ef10056a", "6e200d08030138071002141c28"),
                ("6e200c0802016a57ef11056b", "6e200d08030138071002141d29"),
            ),
        )
    ):
        trace = _trace(snapshot, _KJRM, instant)
        assert _writes(trace, "sync_clock") == [(0, sync[0]), (7, sync[1])]
        initial = _feedback(
            trace, "button:bedtech_refresh_alarms", query, "6e20000501020201060f4500"
        )
        assert initial["ruf_richmat_calendar_alarms"]["2"]["bed"] == 1
        for name, clock, raw, reply, week in (
            (
                "alarm:enable",
                enable,
                "6e200d0501010201071e2e837b",
                "6e20000501020201071e2e83",
                0x83,
            ),
            (
                "alarm:disable",
                disable,
                "6e200d0501010201071e2e827a",
                "6e20000501020201071e2e82",
                0x82,
            ),
        ):
            assert case["commands"][name]["call"]["steps"][1]["bind"] == "alarm_record_identity"
            assert _writes(trace, name) == [
                (0, query),
                (207, clock[0]),
                (414, clock[1]),
                (421, raw),
                (728, query),
            ]
            state = _feedback(trace, name, query, reply)
            assert state["ruf_richmat_calendar_alarms"] == {
                "2": {"bed": 1, "hour": 7, "minute": 30, "mode": 0x2E, "week": week}
            }
        assert _writes(trace, "alarm:delete") == [(0, "6e200805020102a0"), (307, query)]
        assert trace.published[-2][3:] == ["ruf_richmat_calendar_alarms", {}]
        assert trace.published[-1][3:] == ["ruf_richmat_calendar_alarm_count", 0]


@pytest.mark.parametrize("sid", ["bedtech:bt3000fh", _CERM])
def test_interrupted_press_does_not_reach_replacement_link(snapshot: dict, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    fault = case["commands"]["fault:link_loss"]
    rebound = case["commands"]["reconnect:fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == (127 if sid == _CERM else 7)
    assert rebound["call"]["first_handle"] == 257
    assert rebound["handles"] == ([[258, _TX], [259, _RX]] if sid == _CERM else [[258, _W1]])
    for instant in (0, 1):
        trace = _trace(snapshot, sid, instant)
        press = "6e01002493" if sid == _CERM else "6e01012494"
        assert _writes(trace, "fault:link_loss") == [(0, press)]
        ((ordinal, at),) = case["info"]["interrupted_writes"]
        assert trace.operations[ordinal - 1].command == "fault:link_loss"
        assert at == fault["at_ms"] + 7
        assert [
            at - 4,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        assert not any(e[1] == ordinal for e in trace.device)
        retry = _pulse(press, 10)
        if sid == _CERM:
            retry.append((1120, "6e01006edd"))
            assert _writes(trace, "reconnect:fault:link_loss") == _writes(trace, "connect")
        assert _writes(trace, "probe:after_reconnect") == retry


def test_cerm_travel_rebind_and_nonaccumulating_capability_replies(snapshot: dict) -> None:
    for instant, pair in enumerate((("6e13030488", "6e1439ffba"), ("6e13021497", "6e1430ffb1"))):
        trace = _trace(snapshot, _CERM, instant)
        for name, request, reply, angle, sub in (
            ("connect", "6e9a300139", "6e90300c3a", 12, 0),
            ("number:richmat_mh_back_angle=58", "6e88303a60", "6e90303a68", 58, 0),
            ("lease:expire", "6e01006edd", "6e90302553", 37, 0),
            ("lease:stop", "6e01006edd", "6e90301745", 23, 0),
            ("angle:back_30", "6e88301e44", "6e90301e4c", 30, 0),
            ("reconnect:fault:link_loss", "6e9a300139", "6e90301e4c", 30, 1),
            ("probe:after_reconnect", "6e01006edd", "6e90302957", 41, 1),
        ):
            assert (
                _feedback(trace, name, request, reply, subscription=sub)["richmat_mh_back_angle"]
                == angle
            )
        assert (
            _feedback(
                trace, "reconnect:fault:link_loss", "6e9a30023a", "6e90342a5c", subscription=1
            )["richmat_mh_foot_angle"]
            == 42
        )
        # The first alarm flag is cleared by LED. Only the second session lacks that reply.
        assert [e[-1] for e in trace.device if e[4] == "6e09010078"] == [0, 1]
        assert [e[-1] for e in trace.device if e[4] == "6e0e00037f"] == [0]
        assert not _writes(trace, "sync_clock")
        assert _writes(trace, "clock:after_reconnect") == [(0, pair[0]), (7, pair[1])]


def _route(sid: str) -> Route:
    scenario, layout = wire_inputs.case(sid)
    return Route(
        scenario.bed_type,
        scenario.protocol_variant,
        "renamed",
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )


def test_write_only_receiver_rejects_wrong_bank_endpoint_checksum_and_release() -> None:
    route = _route("bedtech:btx4fh")
    assert build(replace(route, variant="unknown")) is None
    assert build(replace(route, layout=_route(_KJRM).layout)) is None
    recipe = build(route)
    assert recipe is not None
    bed, notify = recipe.bed, Mock()
    for uuid, raw in (
        (_W1, "6e010131a1"),
        (_W1, "6e01002a99"),
        (_W1, "6e01012493"),
        (_TX, "6e01012494"),
    ):
        with pytest.raises(ValueError, match="bad BedTech"):
            bed.respond("write", uuid, bytes.fromhex(raw), 0, notify)
    bed.respond("write", _W1, bytes.fromhex("6e01012494"), 0, notify)
    with pytest.raises(ValueError, match="refresh"):
        bed.respond("write", _W1, bytes.fromhex("6e01012595"), 100, notify)
    with pytest.raises(ValueError, match="bad BedTech"):
        bed.respond("write", _W1, bytes.fromhex("6e01005ecd"), 100, notify)
    notify.assert_not_called()


def test_classic_enforces_setup_and_end_even_when_frames_have_valid_sums(snapshot: dict) -> None:
    route = _route(_CFRM[1])
    assert build(replace(route, variant="model_garm")) is None
    recipe = build(route)
    assert recipe is not None
    bed, notify = recipe.bed, Mock()
    with pytest.raises(ValueError, match="subscription"):
        bed.respond("write", _TX, bytes.fromhex("6e9a000008"), 300, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        bed.respond("write", _TX, bytes.fromhex("6e08010178"), 307, notify)
    for op in _trace(snapshot, _CFRM[1], 0).operations:
        if op.command == "connect" and op.payload:
            bed.respond("write", _TX, op.payload, op.at_ms + 7, notify)
    for raw in ("6e01002493", "6e0102c031"):
        with pytest.raises(ValueError, match="key or transmit mode"):
            bed.respond("write", _TX, bytes.fromhex(raw), 4000, notify)
    bed.respond("write", _TX, bytes.fromhex("6e01022495"), 4000, notify)
    with pytest.raises(ValueError, match="early"):
        bed.respond("write", _TX, bytes.fromhex("6e01026edf"), 4007, notify)
    with pytest.raises(ValueError, match="before END"):
        bed.respond("write", _TX, bytes.fromhex("6e01022596"), 4100, notify)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 4200, notify)
    bed.respond("write", _TX, bytes.fromhex("6e01026edf"), 4220, notify)
    bed.respond("before", "-", b"", 4227, notify)
    with pytest.raises(ValueError, match="RGB"):
        bed.respond("write", _TX, bytes.fromhex("6e0cff128b6e0d345604"), 4234, notify)
    bed.respond("write", _TX, bytes.fromhex("6e01022b9c"), 4241, notify)
    with pytest.raises(ValueError, match="before END"):
        bed.respond("write", _TX, bytes.fromhex("6e01022b9c"), 4341, notify)


def test_existing_g6_settings_require_physical_selection(snapshot: dict) -> None:
    sid = "bedtech_classic:sleep"
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ["clock"]
    for instant, raw in enumerate(("fa067905a6355769", "fa061d05f1ee576a")):
        trace = _trace(snapshot, sid, instant)
        assert [(op.characteristic, op.kind, op.payload.hex()) for op in trace.operations] == [
            (_G6, "notify", ""),
            (_G6, True, "fa0330a512"),
            (_G6, True, "fa025e01"),
            (_G6, True, raw),
        ]
    scenario, layout = wire_inputs.case(sid)
    selected = replace(scenario, entry_data={"address": "AA:BB:CC:DD:EE:FF"})
    with asyncio.Runner(debug=False) as runner:
        live = runner.run(wire_snapshot.capture_scenario(selected, layout, family="bedtech"))
    for key, raw, ack in (
        ("select:ruf_richmat_sleep_mode=single", "fa059614010301", "fa05f7a5140301"),
        ("select:ruf_richmat_sleep_mode=double", "fa057414010302", "fa0515a5140302"),
        ("switch:ruf_richmat_sleep_left_intervention=on", "fa050714010101", "fa0566a5140101"),
        ("switch:ruf_richmat_sleep_left_intervention=off", "fa055914010100", "fa0538a5140100"),
        ("switch:ruf_richmat_sleep_right_intervention=on", "fa055214010201", "fa0533a5140201"),
        ("switch:ruf_richmat_sleep_right_intervention=off", "fa050c14010200", "fa056da5140200"),
    ):
        refusal = case["commands"][key]
        assert refusal["error"] == "ValueError" and refusal["intended"] and not refusal["writes"]
        row = live["commands"][key]
        (write,) = row["writes"]
        assert row["status"] == "ok" and write[1:] == [_G6, True, raw, 1, 0]
        at = row["at_ms"] + write[0] + 7
        index = next(i for i, event in enumerate(live["device"], 1) if event[4] == ack)
        entity, value = key.split(":")[1].split("=")
        assert [at, index, "state", entity, value] in live["published"]


def test_replay_rejects_a_stale_valid_calendar_record(snapshot: dict) -> None:
    case = deepcopy(snapshot["scenarios"][_KJRM])
    sample = {**snapshot, "scenarios": {_KJRM: case}}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(sample, require_full=True)) == {}
        # The final read still reports the old enabled week after the disable.
        readback = case["info"]["device"][-1]
        assert readback[4] == "6e20000501020201071e2e82"
        readback[4] = "6e20000501020201071e2e83"
        assert "published" in runner.run(wire_snapshot.replay(sample, require_full=True))[_KJRM]
