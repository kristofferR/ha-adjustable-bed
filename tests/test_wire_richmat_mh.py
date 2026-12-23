"""Richmat MH app selections, published replies and command boundaries."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.richmat_mh import build
from scripts.wire_contract import Timeline

_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "d44bc439-abfd-45a2-b575-925416129600"
_R1 = "d44bc439-abfd-45a2-b575-925416129601"
_G6 = "26f66991-68ee-c2be-444d-b95c3f2dc38a"

_REVIVE = "richmat_revive:auto_7irm"
_IDEAL = "richmat_idealbed:model_7i"
_NISCO = "richmat_nisco:advanced"
_WAIST = "richmat_thomas:model_waist"
_NORMAL = "richmat_mlily_supreme:normal"
_DEFAULTS = {
    "richmat_revive": "vjrm",
    "richmat_idealbed": "3i",
    "richmat_harmony": "t3rm",
    "richmat_blvd_home": "bfrm",
    "richmat_best_mattress": "bfrm",
}
_SPLIT = (
    "posh_lavish:model_a7rm_split",
    "richmat_nisco:cfrm_mode2",
    "richmat_mlily_supreme:cfrm_mode2",
)
_COMPAT = ("richmat_mlily_supreme:sleep", "richmat_nisco:sleep", "richmat_sleep_receiver:thomas")
_FIXED = (
    "richmat_mlily_supreme:fixed_aerm",
    "richmat_nisco:fixed_aerm",
    "richmat_nisco:model_6brm",
)
_END = "6e01006edd"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="richmat_mh")


@pytest.fixture(params=(0, 1))
def instant(request: pytest.FixtureRequest) -> int:
    return request.param


def _run(snapshot: dict, sid: str, instant: int) -> tuple[dict, Timeline]:
    case = snapshot["scenarios"][sid]
    overlay = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay))
    return rows, wire_contract.timeline(case, snapshot["chars"], instant)


def _writes(trace: Timeline, name: str) -> list[tuple[int, str]]:
    ops = [op for op in trace.operations if op.command == name]
    return [(op.at_ms - ops[0].at_ms, op.payload.hex()) for op in ops]


def _feedback(trace: Timeline, name: str, command: str, reply: str, sub: int = 0) -> dict:
    """Only publications attributed to this reply at the completion of this write."""
    for index, (at, trigger, kind, _, raw, subscription) in enumerate(trace.device, 1):
        if raw != reply or not isinstance(trigger, int):
            continue
        op = trace.operations[trigger - 1]
        if (op.command, op.payload.hex()) != (name, command):
            continue
        assert (at, kind, subscription) == (op.at_ms + 7, "notify", sub)
        return {
            key: value for t, source, _, key, value in trace.published if (t, source) == (at, index)
        }
    pytest.fail(f"missing {reply} for {name} writing {command}")


def _route(sid: str) -> Route:
    setup, layout = wire_inputs.case(sid)
    return Route(
        setup.bed_type,
        setup.protocol_variant,
        "any label",
        layout,
        {"ble_device_name": "STAR252201123456", **setup.entry_data},
        setup.receiver_options,
    )


def test_unknown_raw_name_and_explicit_picker(snapshot: dict, instant: int) -> None:
    for app, model in _DEFAULTS.items():
        rows, trace = _run(snapshot, app, instant)
        assert not trace.operations and not trace.device and not trace.published
        assert list(rows) == [
            "connect",
            "head_stop",
            "back_stop",
            "legs_stop",
            "feet_stop",
            "stop_all",
        ]
        assert rows["connect"]["error"] == "ValueError"
        assert rows["connect"]["detail"] == (
            "The app has no model for this Bluetooth name; choose the model explicitly"
        )
        for name, row in rows.items():
            assert row["status"] == "error" and row["intended"]
            if name != "connect":
                assert row["error"] == "ConnectionError"
                assert row["detail"] == "Richmat MH write role is not resolved"

        # The same raw name with an explicit model has a real endpoint.
        _, selected = _run(snapshot, f"{app}:model_{model}", instant)
        assert _writes(selected, "head_up") == [
            *((t, "6e01002493") for t in range(0, 1000, 100)),
            (1027, _END),
        ]
        assert _writes(selected, "stop_all") == [(0, _END)]


def test_selection_and_rejection_cannot_follow_a_label() -> None:
    route = _route("richmat_revive")
    refused = build(route)
    assert refused and build(replace(route, entry_data={"ble_device_name": "7IRM-test"}))
    assert build(replace(route, entry_data={"ble_device_name": "qrrm-test"})) is None
    assert build(replace(route, variant="model_7i_unknown")) is None
    assert build(replace(_route(_IDEAL), variant=None)) is None
    assert build(replace(_route(_IDEAL), bed_type="richmat_revive")) is None
    assert build(replace(_route(_REVIVE), layout={"services": {_N1: [_TX]}})) is None
    assert build(replace(_route(_SPLIT[1]), variant="model_garm")) is None
    doctor = _route("doctor_sleep:model_3i")
    assert build(doctor) is not None
    assert build(replace(doctor, variant="model_qrrm")) is None
    callback = _route("doctor_sleep:callback")
    assert build(callback) is not None
    # A legacy 7irm must not receive startup replies that switch it to callback controls.
    assert build(replace(callback, receiver_options={})) is None
    assert build(replace(doctor, layout={"services": {_N1: [_TX]}})) is None
    # The 3i name alone does not grant Thomas's VER2 angle parser to other apps.
    thomas = _route("richmat_thomas:model_3i")
    for sid in ("richmat_idealbed:model_3i", "richmat_mlily_supreme:advanced"):
        other = _route(sid)
        assert build(replace(other, receiver_options=thomas.receiver_options)) is None
        options = {**other.receiver_options, "angles": [14, 8]}
        assert build(replace(other, receiver_options=options)) is None
    with pytest.raises(ValueError, match="angle outside"):
        build(replace(_route(_IDEAL), receiver_options={"version": 1, "angles": [71, 9, 4]}))
    reason = refused.bed.intended
    assert (
        reason("head_up", "ConnectionError", "Richmat MH write role is not resolved", declared=True)
        is None
    )
    assert reason("stop_all", "ConnectionError", "link dropped", declared=True) is None
    assert reason("connect", "ValueError", "Choose the app", declared=False) is None
    with pytest.raises(ValueError, match="unselected"):
        refused.bed.respond("subscribe", _RX, b"", 0, Mock())


def test_endpoints_modes_renewal_and_stop(snapshot: dict, instant: int) -> None:
    for sid, case in snapshot["scenarios"].items():
        if sid in _DEFAULTS or sid in _COMPAT or sid == "richmat_sleep_receiver":
            continue
        if case["info"]["bed_type"] in ("rmbed", "rm_smart_bed", "fafacasa"):
            continue  # tests/test_wire_rmbed.py and tests/test_wire_fafacasa.py
        rows, trace = _run(snapshot, sid, instant)
        info = case["info"]
        app = info["bed_type"]
        tx, rx = (_W1, _R1) if sid == _IDEAL else (_TX, _RX)
        response = app in ("richmat_mlily_supreme", "richmat_nisco", "doctor_sleep") or sid in (
            _IDEAL,
            "richmat_idealbed:model_3i:props_write",
        )
        subscriber = -1
        subscriptions = {}
        for index, op in enumerate(trace.operations, 1):
            if op.kind == "notify":
                subscriber += 1
                assert op.characteristic == rx
            else:
                assert subscriber >= 0
                assert (op.characteristic, op.kind) == (tx, response), (sid, op)
            subscriptions[index] = subscriber
        for at, trigger, kind, uuid, _, sub in trace.device:
            if kind != "disconnect":
                request = trace.operations[trigger - 1]
                assert (uuid, kind, sub, at) == (
                    rx,
                    "notify",
                    subscriptions[trigger],
                    request.at_ms + 7,
                )
        if sid == _WAIST:
            continue
        model = info["setup"]["protocol_variant"]
        # Legacy selectors change the target locally before the lease begins.
        if model in ("model_a7rn", "model_acrn", "model_burn", "model_l7rm"):
            key, end = "6e01012494", "6e01016ede"
        elif sid in _SPLIT or model == "model_b1rn":
            key, end = "6e01022495", "6e01026edf"
        elif (
            sid in (_REVIVE, _IDEAL, _NISCO)
            or model in ("model_2i", "model_4i", "model_4i_2")
            or sid in ("richmat_thomas:model_3i", "richmat_thomas:model_7irm")
        ):
            key, end = "6e01002594", _END
        else:
            key, end = "6e01002493", _END
        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            name = "lease:" + ending
            row = rows[name]
            assert row["ended_ms"] == deadline
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            tick = 150 if sid in _FIXED else 100
            motion = [(ms, key) for ms in range(0, deadline, tick)]
            release = deadline + (0 if sid in _FIXED else 120)
            if (
                sid in ("richmat_thomas:model_zqrm", "doctor_sleep", "doctor_sleep:callback")
                and ending == "expire"
            ):
                # One submission precedes cancellation in the same rounded ms.
                motion.append((2000, key))
                release += 7
            cleanup = [(release, end)]
            if ending == "stop" and app != "richmat_thomas":
                cleanup.append((release + 7, end))  # Explicit STOP after the gesture's own END.
            assert row["before_release"] == len(motion)
            assert _writes(trace, name) == motion + cleanup, sid


def test_doctor_sleep_3i_countdown(snapshot: dict, instant: int) -> None:
    _, trace = _run(snapshot, "doctor_sleep:model_3i", instant)
    countdown = ("6e050a007d", "6e053600a9")[instant]
    assert _writes(trace, "alarm:enable") == [(0, countdown), (307, "6e06012ea3")]
    assert _feedback(trace, "alarm:enable", "6e06012ea3", "6e07010177")["richmat_mh_alarm"] == "set"
    assert _writes(trace, "alarm:disable") == [(0, "6e05000073"), (307, "6e06000074")]
    assert (
        _feedback(trace, "alarm:disable", "6e06000074", "6e07010278")["richmat_mh_alarm"]
        == "cancelled"
    )


def test_doctor_sleep_3i_rejects_second_memory_alarm(snapshot: dict) -> None:
    bed = _connected(snapshot, "doctor_sleep:model_3i")
    notify = Mock()
    bed.respond("write", _TX, bytes.fromhex("6e050a007d"), 6000, notify)
    with pytest.raises(ValueError, match="unexpected 3i write"):
        bed.respond("write", _TX, bytes.fromhex("6e06012fa4"), 6307, notify)
    notify.assert_not_called()


def test_doctor_sleep_o2rm_combined_motion(snapshot: dict, instant: int) -> None:
    _, trace = _run(snapshot, "doctor_sleep:model_o2rm", instant)
    for direction, frame in (("open", "6e01002998"), ("close", "6e01002a99")):
        assert _writes(trace, f"cover:head_feet_{direction}") == [
            *((ms, frame) for ms in range(0, 1000, 100)),
            (1120, _END),
        ]
        assert _writes(trace, f"stop:head_feet_{direction}") == [
            (0, frame),
            (100, frame),
            (200, frame),
            (420, _END),
            (427, _END),
        ]


def test_revive_name_and_idealbed_picker_mount_typed_pages(snapshot: dict, instant: int) -> None:
    for sid in (_REVIVE, _IDEAL):
        rows, trace = _run(snapshot, sid, instant)
        setup = snapshot["scenarios"][sid]["info"]["setup"]
        expected = ("7IRM123456", None) if sid == _REVIVE else ("Cool Touch 7i", "model_7i")
        assert (setup["entry_data"]["ble_device_name"], setup["protocol_variant"]) == expected
        clock, seconds = (("6e13030488", "6e1406ff87"), ("6e13021396", "6e1439ffba"))[instant]
        assert _writes(trace, "connect") == [
            (0, ""),
            (300, "6e9a000008"),
            (607, "6e02010071"),
            (914, "6e08010178"),
            (1221, clock),
            (1228, seconds),
            (1235, "6e0a000179"),
            (1542, "6e1a000088"),
            (1849, "5e1a000179"),
            (2156, "5e1b00017a"),
            (2463, "6e2100008f"),
            (2770, "6e22000090"),
            (3077, "6e9a100018"),
            (3384, "6e9a300139"),
            (3691, "6e9a30023a"),
            (3998, "6e9a30033b"),
            (4305, "6e9a30043c"),
            (4612, "6e9aa000a8"),
            (4919, "6e9ab000b8"),
        ]
        _feedback(trace, "connect", "6e9a000008", "6e900001ff")
        _feedback(trace, "connect", "6e08010178", "6e09010179" if sid == _REVIVE else "6e09010078")
        _feedback(trace, "connect", "6e9a300139", "6e90300c3a" if sid == _REVIVE else "6e90300e3c")
        assert _feedback(trace, "head_up", _END, "6e90301644" if sid == _REVIVE else "6e90301846")[
            "richmat_mh_back_angle"
        ] == (22 if sid == _REVIVE else 24)
        for axis, key in (("pillow", "6e010041b0"), ("lumbar", "6e01003fae")):
            assert _writes(trace, f"cover:{axis}_open") == [
                *((ms, key) for ms in range(0, 1000, 100)),
                (1027, _END),
            ]
        slider = "number:richmat_mh_pillow_angle=25"
        assert rows[slider]["writes"][0][0] == 100
        assert _feedback(trace, slider, "6e883c194b", "6e903c1953")["richmat_mh_pillow_angle"] == 25
        assert _feedback(
            trace, "number:richmat_mh_foot_massage_intensity=7", "6e88a03fd5", "6e90a03fdd"
        ) == {
            "richmat_mh_head_massage_intensity": 7,
            "richmat_mh_foot_massage_intensity": 7,
        }
        if sid == _REVIVE:
            assert (
                _feedback(trace, "select:richmat_mh_motor_mode=mode2", "6e8818000e", "6e90180016")[
                    "richmat_mh_motor_mode"
                ]
                == "mode2"
            )
        assert _writes(trace, "memory_program_2") == [(0, "6e01002c9b"), (127, _END)]
        assert _feedback(trace, "lease:expire", _END, "6e9030315f")["richmat_mh_back_angle"] == 49
        assert _feedback(trace, "lease:stop", _END, "6e90302351")["richmat_mh_back_angle"] == 35
        assert _writes(trace, "probe:recall_saved") == [(0, "6e01002f9e"), (127, _END)]
        assert (
            _feedback(trace, "probe:recall_saved", _END, "6e9030002e")["richmat_mh_back_angle"] == 0
        )
        assert (
            _feedback(trace, "probe:recall_saved", _END, "6e90402f6d")["richmat_mh_memory_arrival"]
            == "M2"
        )


def test_indexed_and_single_alarm_ack_only_on_second_half(snapshot: dict, instant: int) -> None:
    for sid, first, delay, wake, cancel in (
        (_REVIVE, ("6e050a0380", "6e053603ac"), 157, "6e060130a5", "6e05000376"),
        (_IDEAL, ("6e050a007d", "6e053600a9"), 307, "6e06012ea3", "6e05000073"),
    ):
        rows, trace = _run(snapshot, sid, instant)
        request = rows["alarm:enable"]["call"]["args"][0]["alarm"]
        assert (request["hour"], request["minute"], request["slot"]) == (
            7,
            30,
            3 if sid == _REVIVE else 1,
        )
        assert _writes(trace, "alarm:enable") == [(0, first[instant]), (delay, wake)]
        assert _writes(trace, "alarm:disable") == [(0, cancel), (delay, "6e06000074")]
        assert _feedback(trace, "alarm:enable", wake, "6e07010177")["richmat_mh_alarm"] == "set"
        assert (
            _feedback(trace, "alarm:disable", "6e06000074", "6e07010278")["richmat_mh_alarm"]
            == "cancelled"
        )
        assert [event[4] for event in trace.device if event[4].startswith("6e07")] == [
            "6e07010177",
            "6e07010278",
        ]


def test_legacy_pages_and_direct_split_controls(snapshot: dict, instant: int) -> None:
    _, best = _run(snapshot, "richmat_best_mattress:model_vsrm", instant)
    assert _writes(best, "light_color") == [(0, "6e0cffff786e0d8000fb")]
    assert _writes(best, "number:richmat_mh_light_timer=300") == [(0, "6e0b012ca6")]
    _, harmony = _run(snapshot, "richmat_harmony:model_t3rm", instant)
    assert _writes(harmony, "button:richmat_mh_5d") == [(0, "6e01005dcc"), (127, _END)]
    _, blvd = _run(snapshot, "richmat_blvd_home:model_eorm", instant)
    assert _writes(blvd, "cover:pillow_open") == [
        *((t, "6e01003fae") for t in range(0, 1000, 100)),
        (1027, _END),
    ]
    for trace in (best, blvd):
        _feedback(trace, "connect", "6e9ac000c8", "6e90c101c0")
        for action, request, response, state in (
            ("start", "6e88c210c8", "6e90c210d0", "running"),
            ("stop", "6e88c220d8", "6e90c220e0", "stopped"),
        ):
            assert _writes(trace, f"button:richmat_mh_{action}_detection") == [(0, request)]
            assert (
                _feedback(trace, f"button:richmat_mh_{action}_detection", request, response)[
                    "richmat_mh_detection"
                ]
                == state
            )

    for sid in _SPLIT:
        _, trace = _run(snapshot, sid, instant)
        assert _writes(trace, "memory_program_1") == [(0, "6e01022b9c"), (127, "6e01026edf")]
        assert _writes(trace, "memory_recall_1") == [(0, "6e01022e9f"), (127, "6e01026edf")]
    _, posh = _run(snapshot, "posh_lavish:model_ufrm", instant)
    assert _writes(posh, "alarm:enable") == [
        (0, ("6e050a007d", "6e053600a9")[instant]),
        (307, "6e06012ea3"),
    ]
    assert [event[4] for event in posh.device] == ["6e09010078"]

    _, nisco = _run(snapshot, "richmat_nisco:cfrm_mode2", instant)
    _, mlily = _run(snapshot, "richmat_mlily_supreme:cfrm_mode2", instant)
    # The two command paths with opcode 84 differ in who appends END.
    tap = "button:richmat_mh_84"
    lock = "button:richmat_mh_toggle_smart_set_lock"
    assert _writes(nisco, tap) == [(0, "6e010284f5"), (127, "6e01026edf")]
    assert _writes(nisco, lock) == _writes(mlily, lock) == [(0, "6e010284f5")]
    assert _feedback(nisco, tap, "6e010284f5", "6e23008415")["richmat_mh_smart_set_lock"] is True
    assert _feedback(nisco, lock, "6e010284f5", "6e23018416")["richmat_mh_smart_set_lock"] is False
    assert _writes(mlily, "button:richmat_mh_toggle_smart_light_lock") == [(0, "6e0100c02f")]
    assert _writes(mlily, "number:richmat_mh_light_timer=300") == [(0, "6e0b022ca7")]
    assert _writes(nisco, "number:richmat_mh_light_timer=300") == [(0, "6e0b012ca6")]
    # Nisco A001 corrects the final transmit mode, including the off operation.
    for option, raw in (
        ("off", "6e13020083"),
        ("anti_snore", "6e130246c9"),
        ("zero_g", "6e130245c8"),
    ):
        assert _writes(nisco, f"select:richmat_mh_snore={option}") == [(0, raw)]
    _, legacy = _run(snapshot, "richmat_mlily_supreme:model_3i", instant)
    _, typed = _run(snapshot, "richmat_mlily_supreme:advanced", instant)
    assert _writes(legacy, "memory_program_3") == [(0, "6e01002d9c"), (127, _END)]
    assert _writes(typed, "memory_program_3") == [(0, "6e0100b322"), (127, _END)]


def test_link_loss_rebinds_the_subscription_and_capability(snapshot: dict, instant: int) -> None:
    for sid in (_NISCO, *("richmat_thomas:model_" + m for m in ("bfrn", "burn", "hxrm", "a5rn"))):
        rows, trace = _run(snapshot, sid, instant)
        info = snapshot["scenarios"][sid]["info"]
        fault = rows["fault:link_loss"]
        assert (
            fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 127 and fault["intended"]
        )
        index = next(
            i for i, op in enumerate(trace.operations, 1) if op.command == "fault:link_loss"
        )
        assert info["interrupted_writes"] == [[index, fault["at_ms"] + 7]]
        assert [
            fault["at_ms"] + 3,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
        assert _writes(trace, "reconnect:fault:link_loss") == _writes(trace, "connect")
        right = sid.endswith("burn")
        key, end = ("6e01012494", "6e01016ede") if right else ("6e01002493", _END)
        assert _writes(trace, "fault:link_loss") == [(0, key)]
        assert _writes(trace, "probe:after_reconnect") == [
            *((t, key) for t in range(0, 1000, 100)),
            (1120 if sid == _NISCO else 1027, end),
        ]
        _feedback(trace, "reconnect:fault:link_loss", "6e0a000179", "6e0e00037f", 1)
        if sid == _NISCO:
            assert _feedback(trace, "lease:stop", _END, "6e90301745")["richmat_mh_back_angle"] == 23
            _feedback(trace, "reconnect:fault:link_loss", "6e9a300139", "6e90301745", 1)
            assert (
                _feedback(trace, "probe:after_reconnect", _END, "6e90302250", 1)[
                    "richmat_mh_back_angle"
                ]
                == 34
            )
            assert (
                _feedback(trace, "probe:recall_saved", _END, "6e90402f6d", 1)[
                    "richmat_mh_memory_arrival"
                ]
                == "M2"
            )
        else:
            assert [event[4] for event in trace.device] == ["", "6e0e00037f"]
            assert (
                rows["lights_off"]["error"] == "ServiceValidationError"
                and rows["lights_off"]["intended"]
            )
            assert not _writes(trace, "lights_off")
            assert _writes(trace, "probe:lights_off") == [
                (0, "6e010175e5" if right else "6e010075e4"),
                (127, end),
            ]


def test_thomas_extended_sliders_clocks_and_calendar_readback(snapshot: dict, instant: int) -> None:
    _, trace = _run(snapshot, "richmat_thomas:model_4i", instant)
    _feedback(trace, "connect", "6e9a000008", "6e900002ff")
    assert _feedback(trace, "connect", "6e2008010300009a", "6e200d01030201000e020008ba") == {
        "richmat_mh_back_angle": 14,
        "richmat_mh_foot_angle": 8,
    }
    assert (
        _feedback(
            trace, "number:richmat_mh_back_angle=35", "6e200a010301010023c1", "6e200a010302010023c2"
        )["richmat_mh_back_angle"]
        == 35
    )
    assert _feedback(
        trace,
        "number:richmat_mh_foot_massage_intensity=7",
        "6e20090201010207a4",
        "6e200b02010201070207af",
    ) == {
        "richmat_mh_head_massage_intensity": 7,
        "richmat_mh_foot_massage_intensity": 7,
    }
    clock = ("6e13030488", "6e13021497")[instant]
    assert _writes(trace, "sync_clock") == [(0, clock), (7, ("6e1415ff96", "6e140cff8d")[instant])]
    assert _writes(trace, "thomas_bed_alarm_set") == [
        (0, clock),
        (7, ("6e141aff9b", "6e1411ff92")[instant]),
        (14, ("6e050a007d", "6e053600a9")[instant]),
        (321, "6e06012ea3"),
    ]
    _, calendar = _run(snapshot, "richmat_thomas:model_b1rn", instant)
    assert _writes(calendar, "sync_clock") == [
        (0, ("6e200c080201695735b5004f", "6e200c0802016a57ef00055a")[instant]),
        (207, ("6e200d080301380102030415fe", "6e200d08030138071002140c18")[instant]),
    ]
    query = "6e2008050100009c"
    assert _writes(calendar, "thomas_bed_alarm_set") == [
        (0, query),
        (307, "6e200d0501010100071e45818e"),
        (614, query),
    ]
    assert _writes(calendar, "thomas_bed_alarm_cancel") == [(0, "6e2008050201019f"), (307, query)]
    # An empty list has no end marker. Only the re-list after save returns a row.
    (event,) = calendar.device
    assert calendar.operations[event[1] - 1].at_ms - calendar.operations[event[1] - 3].at_ms == 614
    assert _feedback(calendar, "thomas_bed_alarm_set", query, "6e200d0501020100071e45818f")[
        "calendar_alarms"
    ] == {"1": {"bed": 0, "mode": 0x45, "time": "07:30", "week": 0x81}}
    _, aroma = _run(snapshot, "richmat_thomas:model_uyrm", instant)
    _feedback(aroma, "connect", "6e1a000088", "6e1a000189")
    assert _writes(aroma, "aroma:timers") == [
        (0, "6e1b3c00c5"),
        (157, "6e1c1e00a8"),
        (314, "6e1d02008d"),
    ]
    _, zqrm = _run(snapshot, "richmat_thomas:model_zqrm", instant)
    assert _writes(zqrm, "button:richmat_thomas_child_lock") == [(0, "6e010084f3"), (127, _END)]


def test_mattress_pillow_release_and_local_alarm_side(snapshot: dict, instant: int) -> None:
    _, normal = _run(snapshot, _NORMAL, instant)
    assert _writes(normal, "cover:ruf_richmat_mattress_right_pillow_open") == [
        (0, "5e02060167"),
        (1007, "5e02060066"),
    ]
    assert _writes(normal, "stop:ruf_richmat_mattress_left_pillow_open") == [
        (0, "5e01060166"),
        (300, "5e01060065"),
        (307, _END),
    ]
    right = ("5e020b0202071e03049b", "5e020b0202071e0214aa")[instant]
    assert (
        _feedback(normal, "mattress:enable_alarm", right, "5e020b0202071e94")[
            "ruf_richmat_mattress_right_alarm"
        ]
        == "07:30"
    )
    assert (
        _feedback(normal, "mattress:disable_alarm", "5e020b107b", "5e020b107b")[
            "ruf_richmat_mattress_right_alarm"
        ]
        == "off"
    )
    for sid in (_WAIST, "richmat_mlily_supreme:waist"):
        rows, trace = _run(snapshot, sid, instant)
        both = ("5e030b020302071e03049f", "5e030b020302071e0214ae")[instant]
        state = _feedback(trace, "mattress:enable_alarm", both, "5e030b020302071e98")
        assert state["richmat_mh_waist_both_alarm"] == "07:30"
        assert state["richmat_mh_waist_both_alarm_repeat"] == "daily"
        assert state["richmat_mh_waist_both_alarm_intensity"] == 2
        assert (
            _feedback(trace, "mattress:disable_alarm", "5e030b127e", "5e030b127e")[
                "richmat_mh_waist_both_alarm"
            ]
            == "off"
        )
        if sid == _WAIST:
            for ending, ms in (("expire", 5), ("stop", 3)):
                name = "lease:" + ending
                assert rows[name]["call"]["mode"] == "finite_probe" and rows[name]["ended_ms"] == ms
                assert _writes(trace, name) == [(0, "5e03010163")]
                assert (
                    _feedback(trace, name, "5e03010163", "5e03010163")["richmat_mh_waist_mode"]
                    == "left_relax"
                )


def test_changed_angle_comes_from_a_delivered_refresh_before_end(
    snapshot: dict, instant: int
) -> None:
    for sid, raw, value in (
        (_REVIVE, "6e90300e3c", 14),
        (_IDEAL, "6e9030103e", 16),
        (_NISCO, "6e90300e3c", 14),
        ("richmat_thomas:model_7irm", "6e90300a38", 10),
        ("richmat_thomas:model_4i_2", "6e90341042", 16),
        *((f"richmat_thomas:model_{n}i", "6e200a010302010010af", 16) for n in (2, 3, 4)),
    ):
        rows, trace = _run(snapshot, sid, instant)
        start = rows["head_up"]["at_ms"]
        # A synthetic sample on the third head frame, before the next refresh.
        event = next(e for e in trace.device if e[0] == start + 207)
        assert event[4] == raw
        op = trace.operations[event[1] - 1]
        assert (op.command, op.at_ms, op.payload.hex()) == ("head_up", start + 200, "6e01002493")
        assert _feedback(trace, "head_up", "6e01002493", raw)["richmat_mh_back_angle"] == value
        assert _writes(trace, "head_up")[-1][0] > 207
        if sid == "richmat_thomas:model_4i_2":
            assert not any(trace.operations[e[1] - 1].command == "feet_up" for e in trace.device)
    for sid in ("richmat_revive:model_vjrm", "richmat_idealbed:model_3i", "posh_lavish:ver1"):
        _, trace = _run(snapshot, sid, instant)
        assert not any(trace.operations[e[1] - 1].command == "head_up" for e in trace.device)


def test_compatibility_traffic_is_unchanged_and_address_bound(snapshot: dict, instant: int) -> None:
    assert wire_contract.verified_selection_refusal(snapshot["scenarios"]["richmat_sleep_receiver"])
    attributes = (
        "fa2a28127b2253444d6f6465223a322c2253444d6f6465536574223a322c224c49223a312c225249223a307d"
    )
    for sid in _COMPAT:
        rows, trace = _run(snapshot, sid, instant)
        selected = sid == "richmat_sleep_receiver:thomas"
        assert all(op.characteristic == _G6 for op in trace.operations)
        requests = [(op.at_ms, op.kind, op.payload.hex()) for op in trace.operations]
        assert requests[0] == (1000, "notify", "")
        if selected:
            assert requests[1:] == [
                (1000, False, "fa025e01"),
                (1300, False, "fa0330a512"),
                (1600, False, "fa059614010301"),
                (1907, False, "fa057414010302"),
                (2214, False, "fa050714010101"),
                (2521, False, "fa055914010100"),
                (2828, False, "fa055214010201"),
                (3135, False, "fa050c14010200"),
            ]
            assert trace.device == [
                [1007, 2, "notify", _G6, part, 0] for part in (attributes[:80], attributes[80:])
            ]
        else:
            assert requests[1:] == [(1000, True, "fa0330a512"), (1007, True, "fa025e01")]
            assert trace.device == [[1000, 1, "notify", _G6, attributes, 0]]
            assert rows["head_up"]["status"] == "unsupported" and rows["head_up"]["intended"]
            settings = [row for k, row in rows.items() if k.startswith(("select:", "switch:"))]
            assert len(settings) == 6 and all(
                r["error"] == "ValueError"
                and r["intended"]
                and not r["writes"]
                and r["detail"] == "Select the physical sleep receiver before changing its settings"
                for r in settings
            )
        assert [r[3:] for r in trace.published] == [
            ["ruf_richmat_sleep_attributes", {"LI": 1, "RI": 0, "SDMode": 2, "SDModeSet": 2}],
            ["ruf_richmat_sleep_firmware", None],
            ["ruf_richmat_sleep_mode", "double"],
            ["ruf_richmat_sleep_left_intervention", "on"],
            ["ruf_richmat_sleep_right_intervention", "off"],
        ]


def _connected(snapshot: dict, sid: str) -> Bed:
    recipe = build(_route(sid))
    assert recipe is not None
    _, trace = _run(snapshot, sid, 0)
    for op in trace.operations:
        if op.command != "connect":
            break
        action = "subscribe" if op.kind == "notify" else "write"
        recipe.bed.respond(action, op.characteristic, op.payload, op.at_ms + 7, Mock())
    return recipe.bed


def test_receiver_checks_binding_startup_and_command_boundaries(snapshot: dict) -> None:
    recipe = build(_route(_IDEAL))
    assert recipe
    send = recipe.bed.respond
    notify = Mock()
    with pytest.raises(ValueError, match="endpoint"):
        send("subscribe", _RX, b"", 0, notify)
    send("subscribe", _R1, b"", 0, notify)
    with pytest.raises(ValueError, match="expected 6e9a000008"):
        send("write", _W1, bytes.fromhex("6e08010178"), 307, notify)
    with pytest.raises(ValueError, match="checksum"):
        send("write", _W1, bytes.fromhex("6e9a000009"), 307, notify)
    assert not notify.called
    bed = _connected(snapshot, _REVIVE)
    # The typed surface has an anti-snore recall but no 69 save control.
    with pytest.raises(ValueError, match="unbound"):
        bed.respond("write", _TX, bytes.fromhex("6e010069d8"), 6000, notify)
    with pytest.raises(ValueError, match="target"):
        bed.respond("write", _TX, bytes.fromhex("6e8830476d"), 6000, notify)
    bed.respond("write", _TX, bytes.fromhex("6e01002493"), 6000, notify)
    with pytest.raises(ValueError, match="cadence"):
        bed.respond("write", _TX, bytes.fromhex("6e01002493"), 6150, notify)
    with pytest.raises(ValueError, match="mode"):
        bed.respond("write", _TX, bytes.fromhex("6e01026edf"), 6220, notify)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 6230, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("write", _TX, bytes.fromhex("6e8830466c"), 6230, notify)
    bed.respond("write", _TX, bytes.fromhex(_END), 6230, notify)
    bed.respond("before", "-", b"", 6230, notify)
    with pytest.raises(ValueError, match="slot"):
        bed.respond("write", _TX, bytes.fromhex("6e050a007d"), 6300, notify)
    bed.respond("write", _TX, bytes.fromhex("6e050a0380"), 6300, notify)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 6500, notify)

    mattress = _connected(snapshot, _NORMAL)
    mattress.respond("write", _TX, bytes.fromhex("5e02060167"), 6200, notify)
    with pytest.raises(ValueError, match="same-side"):
        mattress.respond("write", _TX, bytes.fromhex("5e01060065"), 6500, notify)
    with pytest.raises(ValueError, match="unfinished"):
        mattress.respond("before", "-", b"", 6550, notify)
    mattress.respond("write", _TX, bytes.fromhex("5e02060066"), 6700, notify)
    mattress.respond("before", "-", b"", 6700, notify)


def test_replay_rejects_stale_angle_on_moving_refresh(snapshot: dict) -> None:
    case = deepcopy(snapshot["scenarios"][_REVIVE])
    sample = {**snapshot, "scenarios": {_REVIVE: case}}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(sample, require_full=True)) == {}
        # Substitute the valid startup sample (12) for the first moving sample (14).
        event = next(
            e for e in case["info"]["device"] if e[0] == case["commands"]["head_up"]["at_ms"] + 207
        )
        assert event[4] == "6e90300e3c"
        event[4] = "6e90300c3a"
        assert "published" in runner.run(wire_snapshot.replay(sample, require_full=True))[_REVIVE]
