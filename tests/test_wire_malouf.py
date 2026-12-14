"""Malouf, Lucid and Dr Oz exchanges at both capture instants."""

from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.malouf import MaloufBed, build
from tests.keeson_vectors import FROZEN_FRAMES as KEESON
from tests.malouf_vectors import DR_OZ_P3_ROWS, DR_OZ_ROWS, FROZEN_FRAMES

_UART = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_UART_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_E6 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_E6_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FRAMED = "d44bc439-abfd-45a2-b575-925416129600"
_CUSTOM = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_CUSTOM_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_LEGACY = "lucid_app:premium_legacy"
_SINGLE = "lucid_app:richmat_single"
_SECONDARY = "malouf_app:s755_secondary"
_S750 = "malouf_app:s750_custom"
_WWR = "malouf_app:props_wwr"
_NEW = "malouf_app"
_E6_STOP = "e6fe16000000000005"
_NEW_STOP = "0502000000000000"
_CUSTOM_STOP = "04020000000000000000"
# Writer, subscription, down and release on each real layout.
_ROUTES = {
    _NEW: (_UART, _UART_RX, "0502000000020000", _NEW_STOP),
    _SECONDARY: (_FRAMED, None, "6e01012595", "6e01006edd"),
    _S750: (_CUSTOM, _CUSTOM_RX, "04020000000200000000", _CUSTOM_STOP),
    _LEGACY: (_E6, _E6_RX, "e6fe16020000000003", _E6_STOP),
    _SINGLE: (_UART, None, "25", "6e"),
    "dr_oz:p1": (_FRAMED, None, "6e01002594", "6e01006edd"),
    "dr_oz:p2": (_UART, None, "25", "6e"),
    "dr_oz:p3": (_E6, _E6_RX, "e6fe16020000000003", _E6_STOP),
    "malouf_new_okin": (_UART, None, "0502000000020000", _NEW_STOP),
    "malouf_legacy_okin": (_E6, None, "e6fe16020000000003", _E6_STOP),
}


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(case.bed_type, None, "arbitrary", layout, case.entry_data, case.receiver_options)


def _receiver(sid: str) -> MaloufBed:
    recipe = build(_route(sid))
    assert recipe and isinstance(recipe.bed, MaloufBed)
    return recipe.bed


def _frames(trace: wire_contract.Timeline, name: str) -> list[str]:
    return [op.payload.hex() for op in trace.operations if op.command == name]


def test_receiver_requires_complete_roles_correct_side_and_release() -> None:
    route = _route(_NEW)
    assert build(replace(route, layout=_route("malouf_new_okin").layout)) is None
    assert build(replace(route, layout=_route(_LEGACY).layout)) is None
    entry = {**route.entry_data, "malouf_app_model": "unmodelled"}
    assert build(replace(route, entry_data=entry)) is None
    # The modern Dr Oz service prevents fallback to the second, complete UART.
    dr = _route("dr_oz:p1")
    dr.layout["services"]["0000fee9-0000-1000-8000-00805f9b34fb"] = []
    assert build(dr) is None

    def silent(*_: object) -> None:
        pytest.fail("Unexpected feedback")

    bed = _receiver(_SECONDARY)
    for wrong in ("6e01002493", "6e01012493", "6e01012696", "6e01016ede"):
        with pytest.raises(ValueError, match="command or side"):
            bed.respond("write", _FRAMED, bytes.fromhex(wrong), 0, silent)
    bed.respond("write", _FRAMED, bytes.fromhex("6e01012494"), 0, silent)
    with pytest.raises(ValueError, match="150 ms"):
        bed.respond("write", _FRAMED, bytes.fromhex("6e01012494"), 149, silent)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("write", _FRAMED, bytes.fromhex("6e01012595"), 150, silent)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 150, silent)
    bed.respond("write", _FRAMED, bytes.fromhex("6e01006edd"), 300, silent)
    bed.respond("before", "-", b"", 301, silent)

    new = _receiver(_NEW)
    light = bytes.fromhex("0502000200000000")
    with pytest.raises(ValueError, match="subscription"):
        new.respond("write", _UART, light, 0, silent)
    new.respond("subscribe", _UART_RX, b"", 0, silent)
    with pytest.raises(ValueError, match="clock or alarm"):
        new.respond("write", _UART, bytes.fromhex("07050101071e000000"), 7, silent)
    new.respond("write", _UART, light, 7, silent)
    with pytest.raises(ValueError, match="00 B0"):
        new.respond("write", _UART, light, 14, silent)
    legacy = _receiver(_LEGACY)
    legacy.respond("subscribe", _E6_RX, b"", 0, silent)
    with pytest.raises(ValueError, match="clock or alarm"):
        legacy.respond("write", _E6, bytes.fromhex("ed8003071e810d0000000000000000dd"), 7, silent)
    with pytest.raises(ValueError, match="command"):
        legacy.respond("write", _E6, bytes.fromhex("e6fe16010000000005"), 7, silent)


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="malouf")


def test_only_the_unacknowledged_writer_is_refused(snapshot: wire_store.Snapshot) -> None:
    refused = _receiver(_WWR)
    assert refused.refusal
    detail = refused.refusal["detail"]
    assert refused.intended("connect", "ValueError", detail, declared=False)
    assert not refused.intended("unknown", "ValueError", detail, declared=False)
    assert not refused.intended("head_up", "ValueError", detail + "!", declared=True)
    assert not _receiver(_NEW).intended("head_up", "ValueError", detail, declared=True)
    assert not _receiver(_LEGACY).intended(
        "lights_on",
        "ValueError",
        "Light state is unknown; use the native light toggle",
        declared=False,
    )
    case = snapshot["scenarios"][_WWR]
    wire_store.require_full(case)
    assert case["commands"]["connect"]["detail"] == detail
    assert case["info"]["setup"]["gatt"]["properties"] == {
        _UART: ["write-without-response"],
        _UART_RX: ["notify"],
    }
    for instant in (0, 1):
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        assert not (trace.operations or trace.device or trace.published)
    healthy = snapshot["scenarios"][_NEW]["commands"]
    assert healthy["head_up"]["writes"][0][2:] == [True, "0502000000010000", 7, 150]
    assert healthy["lumbar_up"]["intended"] and healthy["move_back_legs_up"]["intended"]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", _ROUTES)
def test_endpoints_static_vectors_and_renewed_holds(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    case = snapshot["scenarios"][sid]
    info, rows = case["info"], case["commands"]
    wire_store.require_full(case)
    writer, rx, down, stop = _ROUTES[sid]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    profile = info["setup"]["entry_data"].get("malouf_app_profile", sid)
    frozen = KEESON[sid] if sid == "malouf_legacy_okin" else FROZEN_FRAMES[profile]
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == rx
            assert op.command in {"connect", "reconnect:fault:link_loss"}
        else:
            assert op.kind is True and op.characteristic == writer
            if not op.command.startswith(("sync_clock", "alarm:")):
                assert op.payload.hex() in frozen
    assert _frames(trace, "connect") == ([""] if rx else [])
    if not rx:
        assert not (trace.device or trace.published)
    assert not info.get("interrupted_writes")
    interval = {"malouf_legacy_okin": 157, "malouf_new_okin": 107}.get(sid, 150)
    delay = 150 if interval == 150 else 0
    for end, deadline in (("expire", 2000), ("stop", 1450)):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline
        held = [(ms, down) for ms in range(0, deadline, interval)]
        assert row["before_release"] == len(held) and held[-1][0] > 1200
        released = [(deadline + delay, stop)]
        # Dr Oz credits the original-link cleanup to the scheduler's STOP.
        if end == "stop" and profile != "dr_oz":
            released.append((deadline + delay + 7, stop))
        assert [
            (op.at_ms - row["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == name
        ] == held + released


@pytest.mark.parametrize("instant", (0, 1))
def test_dr_oz_corrected_dispatch_sequences(snapshot: wire_store.Snapshot, instant: int) -> None:
    actions = {
        "headUp": "head_up",
        "headDown": "head_down",
        "footUp": "feet_up",
        "footDown": "feet_down",
        "headTiltUp": "tilt_up",
        "headTiltDown": "tilt_down",
        "lumbarUp": "lumbar_up",
        "lumbarDown": "lumbar_down",
        "stopDriver": "stop_all",
        "allFlat": "preset_flat",
        "Oz Spine Relief": "preset_zero_g",
        "zeroG": "preset_zero_g",
        "Oz Anti Snore": "preset_anti_snore",
        "antiSnore": "preset_anti_snore",
        "TV": "preset_tv",
        "tvRead": "preset_tv",
        "lounge": "preset_lounge",
        "Lounge": "preset_lounge",
        "lightSwitch": "lights_toggle",
        "massageFoot": "massage_foot_toggle",
        "massageHead": "massage_head_toggle",
        "massageWave": "massage_mode_step",
        "massageOff": "massage_off",
        "massage10": "massage_timer_10",
        "massage20": "massage_timer_20",
        "massage30": "massage_timer_30",
    }
    for sid in ("dr_oz:p1", "dr_oz:p2", "dr_oz:p3"):
        case = snapshot["scenarios"][sid]
        trace = wire_contract.timeline(case, snapshot["chars"], instant)
        stop = _ROUTES[sid][3]
        if sid == "dr_oz:p3":
            vectors = {
                token: [frame] * 3 + [stop] if preset else [frame]
                for token, frame, preset in DR_OZ_P3_ROWS
            }
        else:
            vectors = {
                token: (p1 if sid == "dr_oz:p1" else p2).split() for token, p1, p2 in DR_OZ_ROWS
            }
        for token, expected in vectors.items():
            if token.endswith(("Up", "Down")):
                expected = expected * 7 + [stop]
            assert _frames(trace, actions[token]) == expected, (sid, token)
        for key in (
            "memory_recall_1",
            "memory_program_1",
            "move_back_legs_up",
            "sync_clock",
            "massage_toggle",
        ):
            assert case["commands"][key]["intended"] and not _frames(trace, key)
        assert case["info"]["time_controls"] == []


@pytest.mark.parametrize("instant", (0, 1))
def test_model_selectors_presets_and_memory(snapshot: wire_store.Snapshot, instant: int) -> None:
    def trace(sid: str) -> wire_contract.Timeline:
        return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)

    # The reports' headUp builder examples use opposite P1/P2 numbering.
    for sid, frame in (
        (_NEW, "0502000000010000"),
        (_S750, "04020000000100000000"),
        (_SECONDARY, "6e01012494"),
        (_LEGACY, "e6fe16010000000004"),
        (_SINGLE, "24"),
    ):
        assert _frames(trace(sid), "head_up") == [frame] * 7 + [_ROUTES[sid][3]]

    rich = trace(_SECONDARY)
    for key, expected in {
        "head_down": "6e01012595",
        "legs_up": "6e01002695",
        "move_back_legs_up": "6e01002998",
        "move_back_legs_down": "6e01002a99",
    }.items():
        assert _frames(rich, key) == [expected] * 7 + ["6e01006edd"]
    for key, expected in {
        "preset_flat": "6e010131a1",
        "preset_zero_g": "6e010145b5",
        "preset_anti_snore": "6e010146b6",
        "preset_tv": "6e010058c7",
        "massage_head_toggle": "6e01014cbc",
        "massage_foot_toggle": "6e01004ebd",
        "massage_off": "6e010047b6",
        "massage_timer_10": "6e01005fce",
        "massage_timer_20": "6e010063d2",
        "massage_timer_30": "6e010061d0",
        "memory_program_1": "6e01002b9a",
        "memory_recall_2": "6e01002f9e",
    }.items():
        assert _frames(rich, key) == [expected]

    single = trace(_SINGLE)
    assert _frames(single, "preset_tv") == ["58", "6e"]
    assert _frames(single, "preset_zero_g") == ["45", "6e"]
    assert _frames(single, "preset_anti_snore") == ["46", "6e"]
    assert _frames(single, "button:malouf_oz_save_memory_2") == ["2c"]
    assert _frames(single, "move_back_legs_up") == ["29"] * 7 + ["6e"]
    assert _frames(single, "move_back_legs_down") == ["2a"] * 7 + ["6e"]
    assert _frames(single, "massage_off") == ["47"]
    assert _frames(single, "massage_timer_10") == ["5f"]
    assert _frames(single, "massage_timer_20") == ["63"]
    assert _frames(single, "massage_timer_30") == ["61"]
    legacy = trace(_LEGACY)
    assert _frames(legacy, "button:malouf_read") == ["e6fe160020000000e5"] * 3
    assert snapshot["scenarios"][_LEGACY]["commands"]["preset_lounge"]["intended"]
    assert _frames(legacy, "preset_flat") == ["e6fe160000000800fd"] * 3
    assert _frames(legacy, "move_back_legs_up") == ["e6fe16050000000000"] * 7 + [_E6_STOP]
    assert _frames(legacy, "move_back_legs_down") == ["e6fe160a00000000fb"] * 7 + [_E6_STOP]
    assert _frames(trace(_S750), "preset_flat") == ["04020800000000000000"] * 3 + [_CUSTOM_STOP]
    assert _frames(trace(_NEW), "preset_flat") == ["0502080000000000", _NEW_STOP]
    for sid, count, period, gap, frame in (
        (_LEGACY, 85, 150, 150, "e6fe16000001000004"),
        (_S750, 85, 150, 150, "04020001000000000000"),
        (_NEW, 55, 100, 100, "0502000100000000"),
        ("malouf_legacy_okin", 85, 150, 157, "e6fe16000001000004"),
        ("malouf_new_okin", 55, 100, 107, "0502000100000000"),
    ):
        # Programming and recall can share a word. Programming waits one period,
        # refreshes the whole burst and has no terminal release.
        start = snapshot["scenarios"][sid]["commands"]["memory_program_1"]["at_ms"]
        assert [
            (op.at_ms - start, op.payload.hex())
            for op in trace(sid).operations
            if op.command == "memory_program_1"
        ] == [(period + i * gap, frame) for i in range(count)]
    assert _frames(legacy, "memory_program_2") == ["e6fe16000004800081"] * 85
    assert _frames(trace(_S750), "memory_program_2") == ["04028004000000000000"] * 85


@pytest.mark.parametrize(
    "instant, local_start",
    [(0, datetime(2026, 1, 2, 3, 4, 5)), (1, datetime(2026, 7, 16, 2, 19, 56))],
)
@pytest.mark.parametrize("sid", (_NEW, _LEGACY, _S750))
def test_clock_precedes_enabled_local_alarm_only(
    snapshot: wire_store.Snapshot, instant: int, local_start: datetime, sid: str
) -> None:
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    new = sid == _NEW
    count = 1 if new else 3
    # 03:00 has passed on Friday UTC but is still ahead on Thursday in Kathmandu.
    expected = {
        "sync_clock": "",
        "alarm:sunday": "07050101071e000100" if new else "ed8003071e810d0000000000000000dc",
        "alarm:next": ("070540010300000100", "070510010300000100")[instant]
        if new
        else ("ed80030300400d00000000000000003f", "ed80030300100d00000000000000006f")[instant],
        "alarm:clear": "070500f40000000000" if new else "ed80030000000000000000000000008f",
    }
    for key, alarm in expected.items():
        start = case["commands"][key]["at_ms"]
        now = local_start + timedelta(milliseconds=start)
        if new:
            clock = bytes(
                (
                    7,
                    4,
                    0xEA,
                    now.month,
                    now.day,
                    now.isoweekday() % 7,
                    now.hour,
                    now.minute,
                    now.second,
                )
            )
        else:
            body = bytes(
                (0xE7, 0x80, 1, 126, now.month - 1, now.day, now.hour, now.minute, now.second)
            )
            clock = body + bytes([255 - sum(body) % 256])
        frames = [] if key == "alarm:clear" else [clock.hex()] * count
        if alarm:
            frames.extend([alarm] * count)
        assert [
            (op.at_ms - start, op.payload.hex()) for op in trace.operations if op.command == key
        ] == [(7 * i, frame) for i, frame in enumerate(frames)]


_MINUTES = "massage_remaining_minutes"
_LIGHT = "under_bed_lights_on"
_SHORT = "00000000000000400200"
_QUERY = "00b0"
_E6_TOGGLE = "e6fe16000002000003"
_NEW_TOGGLE = "0502000200000000"
type Updates = list[tuple[str, int | bool | None]]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", (_NEW, _LEGACY, "dr_oz:p3", _S750))
def test_feedback_and_recovery(snapshot: wire_store.Snapshot, instant: int, sid: str) -> None:
    case = snapshot["scenarios"][sid]
    rows = case["commands"]
    writer, rx, down, _ = _ROUTES[sid]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    reports: dict[str, list[tuple[str, Updates]]] = defaultdict(list)
    subscription = 0
    delivery_light: dict[int, Updates] = defaultdict(list)
    for index, (at, trigger, kind, char, payload, source) in enumerate(trace.device, 1):
        updates: Updates = []
        for ts, ordinal, stream, key, value in trace.published:
            if ordinal != index:
                continue
            assert stream == "state"
            if key == "malouf_massage_action_seq":
                assert sid == _LEGACY and ts == at
                continue
            if ts != at:
                # Toggle writes publish delivered light state 7 ms before the
                # follow-up 00 B0 status query completes and delivers the reply.
                assert sid == _NEW and key == _LIGHT
                delivery_light[index + 1].append((key, value))
                continue
            updates.append((key, value))
        if kind == "disconnect":
            assert (trigger, char, payload, source) == (
                "before:fault:link_loss",
                "-",
                "",
                "link_loss",
            )
            assert at == rows["fault:link_loss"]["at_ms"] + 50
            assert updates == [(_LIGHT, None), (_MINUTES, None)]
            subscription += 1
            continue
        updates = [*delivery_light.pop(index, []), *updates]
        op = trace.operations[trigger - 1]
        assert (kind, char, source, at) == ("notify", rx, subscription, op.at_ms + 7)
        assert op.kind is True and op.characteristic == writer
        if sid == _NEW:
            assert op.payload.hex() == _QUERY
        reports[op.command].append((payload, updates))
    assert not delivery_light

    if sid == _S750:
        assert _frames(trace, "lights_toggle") == ["04020002000000000000"]
        assert rows["lights_on"]["intended"] and rows["lights_off"]["intended"]
        assert _frames(trace, "massage_toggle") == ["04020000020000000000"]
        assert reports == {"massage_toggle": [("00" * 10 + "02", [(_MINUTES, 20)])]}
        assert subscription == 0
        return

    # The same ten-byte message establishes Lucid light state but fails Dr Oz's length gate.
    first: Updates = [(_MINUTES, 20), (_LIGHT, True)]
    toggle = [_NEW_TOGGLE, _QUERY] if sid == _NEW else [_E6_TOGGLE]
    assert _frames(trace, "lights_toggle") == toggle
    if sid == _LEGACY:
        assert reports.pop("lights_toggle") == [(_SHORT, first)]
        assert rows["lights_on"]["status"] == rows["light:off"]["status"] == "no_writes"
        assert _frames(trace, "lights_off") == toggle
        assert reports.pop("lights_off") == [("00" * 8 + "0200", [(_LIGHT, False)])]
        assert _frames(trace, "massage_toggle") == ["e6fe16000200000003"]
        on, off = "00" * 7 + "400300", "00" * 8 + "0300"
        assert reports.pop("massage_toggle") == [(off, [(_MINUTES, 30)])]
    else:
        invalid = "000a000003000000000100000001" if sid == _NEW else _SHORT
        assert reports.pop("lights_toggle") == [(invalid, [])]
        for key in ("lights_on", "lights_off"):
            assert rows[key]["intended"]
            assert _frames(trace, key) == ([_QUERY] if sid == _NEW else [])
            assert reports.pop(key, []) == ([(invalid, [])] if sid == _NEW else [])
        if sid == _NEW:
            on, off = "000b000003000000000100000001", "000b000003000000000000000000"
            assert _frames(trace, "massage_toggle") == ["0502000002000000", _QUERY]
            assert reports.pop("massage_toggle") == [(on, first)]
        else:
            on, off = "00" * 18 + "4032", "00" * 18 + "0032"
            assert _frames(trace, "massage_foot_toggle") == ["e6fe16000400000001"]
            assert reports.pop("massage_foot_toggle") == [(on, first)]
        assert _frames(trace, "light:off") == toggle
        assert reports.pop("light:off") == [(off, [(_LIGHT, False)])]

    for key in ("massage_foot_toggle", "massage_head_toggle", "massage_mode_step"):
        if sid != "dr_oz:p3" or key != "massage_foot_toggle":
            assert reports.pop(key) == [(off if sid == _LEGACY else on, [])]
    for key in ("light:on", "light:on_again"):
        assert _frames(trace, key) == toggle
        assert reports.pop(key) == [(on, [(_LIGHT, True)])]

    fault = rows["fault:link_loss"]
    assert subscription == 1 and fault["intended"] and fault["elapsed_ms"] == 300
    assert _frames(trace, "fault:link_loss") == [down]
    # The error text alone cannot justify a failed movement on a live link.
    assert not _receiver(sid).intended(
        "fault:link_loss", fault["error"], fault["detail"], declared=True
    )
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["call"]["first_handle"] == 257
    assert reconnect["handles"] == [[258, writer], [259 if sid == _NEW else 260, rx]]
    assert _frames(trace, "reconnect:fault:link_loss") == [""]
    if sid == _NEW:
        # A fresh read is required before deciding whether to toggle.
        assert _frames(trace, "async_refresh_diagnostics") == [_QUERY]
        assert reports.pop("async_refresh_diagnostics") == [(on, [])]
        assert _frames(trace, "light:reconnect") == [_QUERY, *toggle]
        assert reports.pop("light:reconnect") == [(on, first), (off, [(_LIGHT, False)])]
    else:
        assert _frames(trace, "light:reconnect") == toggle
        assert reports.pop("light:reconnect") == [
            (off, [(_MINUTES, 30 if sid == _LEGACY else 20), (_LIGHT, False)])
        ]
    assert not reports


async def test_replay_uses_reported_light_and_timer() -> None:
    data = wire_store.load(family="malouf")
    cases = data["scenarios"]
    ids = [_LEGACY, _S750]
    assert await wire_snapshot.replay(data, ids, require_full=True) == {}
    lucid = cases[_LEGACY]["info"]["device"]
    assert lucid[0][4] == _SHORT and lucid[1][4] == "00" * 8 + "0200"
    lucid[0][4] = lucid[1][4]  # Light off forces an extra toggle at lights_on.
    timer = cases[_S750]["info"]["device"][0]
    assert timer[4] == "00" * 10 + "02"
    timer[4] = "00" * 10 + "03"  # A valid 30-minute reply changes only the publication.
    failures = await wire_snapshot.replay(data, ids, require_full=True)
    assert failures[_LEGACY].startswith("plan_end_ms:")
    assert failures[_S750].startswith("published at 0") and _MINUTES in failures[_S750]
