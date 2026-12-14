"""FurniMove and Dunlopillo capture from independent request and parser vectors."""

from itertools import pairwise
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.furnimove import build

_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_FEEDBACK = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_DOT_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_DOT_FEEDBACK = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_RF_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_GAP = "00002a00-0000-1000-8000-00805f9b34fb"
_CSS = "90311725-25fa-3346-12ef-3cfb7a2556ac"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_DOT_AXES = {
    "90167": ("head", "feet"),
    "91983": ("head", "feet"),
    "93558": ("head", "feet"),
    "97450": ("back", "legs"),
    "97544": ("back", "legs"),
    "98035": ("head", "back"),
}
# FurniMove 2.0.1 E08–E10. Dunlopillo A113 L01–L07 independently supplies P1.
_OFFLINE = (
    ("back_up", "040200000001", "e5fe160000000105"),
    ("back_down", "040200000002", "e5fe160000000204"),
    ("legs_up", "040200000004", "e5fe160000000402"),
    ("legs_down", "040200000008", "e5fe1600000008fe"),
    ("preset_flat", "040210000000", "e5fe1610000000f6"),
    ("move_back_legs_up", "040200000005", "e5fe160000000501"),
    ("motion:both_down", "04020000000a", "e5fe160000000afc"),
)


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="furnimove")


def _run(snapshot: dict, sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    case = snapshot["scenarios"][sid]
    delta = case["info"]["second"]["commands"] if instant else {}
    return dict(wire_contract.ordered(case["commands"], delta)), wire_contract.timeline(
        case, snapshot["chars"], instant
    )


def _frames(wire: wire_contract.Timeline, name: str) -> list[tuple[str, bool | str | None, str]]:
    return [
        (op.characteristic, op.kind, op.payload.hex())
        for op in wire.operations
        if op.command == name
    ]


def _bed(sid: str) -> Bed:
    case, layout = wire_inputs.case(sid)
    recipe = build(
        Route(case.bed_type, None, "unrelated", layout, case.entry_data, case.receiver_options)
    )
    assert recipe
    return recipe.bed


def test_receiver_refuses_bad_endpoints_opposing_axes_and_wrong_release() -> None:
    notify = Mock()
    offline = _bed("dunlopillo_offline")
    for key in ("040200000000", "040200000003"):
        with pytest.raises(ValueError, match="unmapped offline"):
            offline.respond("write", _WRITE, bytes.fromhex(key), 0, notify)
    with pytest.raises(ValueError, match="invalid rf frame"):
        _bed("furnimove:rf").respond("write", _WRITE, bytes.fromhex("e5fe160000000401"), 0, notify)
    dot = _bed("furnimove:dot:90167")
    with pytest.raises(ValueError, match="unexpected FurniMove write"):
        dot.respond("write", _DOT_FEEDBACK, bytes.fromhex("05020000000100"), 0, notify)
    with pytest.raises(ValueError, match="unmapped FurniMove"):
        dot.respond("write", _DOT_WRITE, bytes.fromhex("0502deadbeef00"), 0, notify)
    dot.respond("write", _DOT_WRITE, bytes.fromhex("05020000000100"), 0, notify)
    with pytest.raises(ValueError, match="without release"):
        dot.respond("before", "-", b"", 100, notify)
    for key in ("040200000000", "05020000000200", "00b0"):
        with pytest.raises(ValueError, match="release"):
            dot.respond("write", _DOT_WRITE, bytes.fromhex(key), 100, notify)
    dot.respond("write", _DOT_WRITE, bytes.fromhex("05020000000000"), 100, notify)
    dot.respond("before", "-", b"", 200, notify)
    main = _bed("furnimove:83126")
    main.respond("write", _WRITE, bytes.fromhex("040200000001"), 0, notify)
    main.respond("write", _WRITE, bytes.fromhex("040200000000"), 100, notify)
    with pytest.raises(ValueError, match="without release"):
        main.respond("before", "-", b"", 300, notify)
    main.respond("write", _WRITE, bytes.fromhex("040200000000"), 300, notify)
    main.respond("before", "-", b"", 500, notify)
    notify.assert_not_called()


def test_same_slot_and_save_key_still_needs_the_delayed_slot_write() -> None:
    bed = _bed("furnimove:dot:97544")
    notify = Mock()
    key = bytes.fromhex("040200010000")
    bed.respond("write", _DOT_WRITE, key, 0, notify)
    bed.respond("write", _DOT_WRITE, key, 200, notify)
    with pytest.raises(ValueError, match="early memory slot"):
        bed.respond("write", _DOT_WRITE, bytes.fromhex("040200040000"), 400, notify)
    with pytest.raises(ValueError, match="memory save"):
        bed.respond("before", "-", b"", 2400, notify)
    bed.respond("write", _DOT_WRITE, key, 2407, notify)
    bed.respond("before", "-", b"", 2607, notify)


def test_intent_requires_the_specific_probe_binding_and_failure() -> None:
    probe = ("massage_foot_up", "ValueError", "The handset does not expose massage")
    offline = _bed("dunlopillo_offline")
    assert offline.intended(*probe, declared=True)
    assert _bed("furnimove:83126").intended(*probe, declared=True) is None
    assert offline.intended("back_up", *probe[1:], declared=False) is None
    assert offline.intended(probe[0], "KeyError", probe[2], declared=True) is None
    assert offline.intended(probe[0], probe[1], "unexpected", declared=True) is None
    locked = (
        "motion:locked",
        "ServiceValidationError",
        "The bed reports that child lock is on. Turn it off with the bed remote before moving the bed.",
    )
    assert _bed("dunlopillo_offline:props_write").intended(*locked, declared=True) is None
    assert _bed("furnimove:83126").intended(*locked, declared=True) is None
    # 90167's separate QuietSleep binding also handles the paired Snore probe.
    assert (
        _bed("furnimove:dot:90167").intended(
            "preset_anti_snore",
            "ValueError",
            "The selected handset has no Snore action",
            declared=False,
        )
        is None
    )


@pytest.mark.parametrize("instant", (0, 1))
def test_offline_literals_and_discovery_order(snapshot: dict, instant: int) -> None:
    for sid, label, status in (
        ("dunlopillo_offline", _GAP, "09000000000000000000"),
        ("furnimove:ordinary", _GAP, "080b1402000010020000"),
        ("furnimove:rf", _RF_NAME, "e6fe0700140200000000"),
    ):
        _, wire = _run(snapshot, sid, instant)
        for command, p1, p2 in _OFFLINE:
            if sid == "dunlopillo_offline" and command == "motion:both_down":
                command = "move_back_legs_down"
            assert _frames(wire, command) == [(_WRITE, True, p2 if label == _RF_NAME else p1)] * 10
        assert _frames(wire, "rename_device") == [(label, True, "426564")]
        connect = [op for op in wire.operations if op.command == "connect"]
        if sid == "dunlopillo_offline":
            assert [(op.at_ms, op.characteristic, op.kind) for op in connect] == [
                (0, _FEEDBACK, "notify"),
                (400, _MODEL, "read"),
                (600, _FEEDBACK, "read"),
            ]
        else:
            assert [op.characteristic for op in connect if op.kind == "notify"] == [_FEEDBACK, _CSS]
        consumed, report = next((i, r) for i, r in enumerate(wire.device, 1) if r[3] == _FEEDBACK)
        assert report[1:] == [len(connect), "value", _FEEDBACK, status]
        lights = sid == "furnimove:ordinary"
        assert [
            (key, value)
            for _, count, _, key, value in wire.published
            if count == consumed
            and key in {"furnimove_ubl", "furnimove_sync", "furnimove_child_lock"}
            and value is not None
        ] == [
            ("furnimove_ubl", lights),
            ("furnimove_sync", lights),
            ("furnimove_child_lock", False),
        ]


@pytest.mark.parametrize("instant", (0, 1))
def test_lease_renewal_and_release_by_handset(snapshot: dict, instant: int) -> None:
    refused = snapshot["scenarios"]["furnimove:unknown_handset"]
    assert wire_contract.verified_selection_refusal(refused)
    assert (
        not refused["commands"]
        and not refused["info"]["device"]
        and not refused["info"]["published"]
    )
    for sid, case in snapshot["scenarios"].items():
        if sid == "furnimove:unknown_handset":
            continue
        rows, wire = _run(snapshot, sid, instant)
        info = case["info"]
        assert info["receiver"] == "model" and info["time_controls"] == []
        assert not any(event[2] == "position" for event in wire.published)
        handset = info["setup"]["entry_data"].get("furnimove_remote", "00000")
        response = not sid.endswith("props_wwr")
        if handset in _DOT_AXES:
            writer = _DOT_WRITE
            held = "05020000000800" if handset == "98035" else "05020000000200"
            releases = ["05020000000000"]
        elif sid in {"furnimove", "furnimove:props_write", "furnimove:props_wwr", "furnimove:rf"}:
            writer = _WRITE if sid == "furnimove:rf" else _DOT_WRITE
            held = "e5fe160000000204"
            releases = []
        else:
            writer = _WRITE
            held = "040200000002"
            releases = ["040200000000"] * 2 if handset == "83126" else []
        for name, deadline, count in (("lease:expire", 2000, 20), ("lease:stop", 1375, 14)):
            row = rows[name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert (row["ended_ms"], row["before_release"]) == (deadline, count)
            assert _frames(wire, name) == [
                (writer, response, key) for key in [held] * count + releases
            ]
            times = [op.at_ms - row["at_ms"] for op in wire.operations if op.command == name]
            assert times[0] == 0 and all(100 <= b - a <= 101 for a, b in pairwise(times[:count]))
            assert times[count - 1] < deadline
            if releases:
                assert times[count] == deadline
            if len(releases) == 2:
                assert 200 <= times[-1] - times[-2] <= 201


@pytest.mark.parametrize("instant", (0, 1))
def test_dot_handsets_use_their_own_axes_and_report_light_after_each_query(
    snapshot: dict, instant: int
) -> None:
    for handset, (first, second) in _DOT_AXES.items():
        rows, wire = _run(snapshot, f"furnimove:dot:{handset}", instant)
        combined = "move_back_legs_up"
        if first != "back":
            assert rows[combined]["intended"] and not _frames(wire, combined)
            combined = "motion:actual_axes"
        assert rows[combined]["call"]["args"] == [first, True, second, True]
        for name, key in (
            (first + "_up", "05020000000100"),
            (second + "_down", "05020000000800"),
            (combined, "05020000000500"),
            ("motion:both_down", "05020000000a00"),
            ("preset_flat", "05020800000000"),
        ):
            assert _frames(wire, name) == [(_DOT_WRITE, True, key)] * 10 + [
                (_DOT_WRITE, True, "05020000000000")
            ]
        assert _frames(wire, "connect")[0] == (_DOT_FEEDBACK, "notify", "")
        for name in ("lights_toggle", "lights_on", "lights_off"):
            assert _frames(wire, name) == [(_DOT_WRITE, True, "05020002000000")] * 10 + [
                (_DOT_WRITE, True, "05020000000000"),
                (_DOT_WRITE, True, "00b0"),
            ]
            times = [op.at_ms for op in wire.operations if op.command == name]
            assert 200 <= times[-1] - times[-2] <= 201
        results = []
        for i, event in enumerate(wire.device, 1):
            if event[2] != "notify":
                continue
            at, trigger, _, target, data, _ = event
            query = wire.operations[trigger - 1]
            assert (query.characteristic, query.kind, query.payload) == (
                _DOT_WRITE,
                True,
                b"\x00\xb0",
            )
            assert at == query.at_ms + 7 and target == _DOT_FEEDBACK
            assert data in {"00" * 15, "00" * 13 + "0100"}
            reported = data != "00" * 15
            assert [at, i, "state", "furnimove_ubl", reported] in wire.published
            assert [at, i, "state", "under_bed_lights_on", reported] in wire.published
            results.append((query.command, reported))
        assert results == [
            ("connect", True),
            ("lights_toggle", False),
            ("lights_on", True),
            ("lights_off", False),
            ("read_positions", False),
        ]
        assert next(op.at_ms for op in wire.operations if op.payload == b"\x00\xb0") == 400


@pytest.mark.parametrize("instant", (0, 1))
def test_missing_light_report_denies_only_absolute_actions_until_refresh(
    snapshot: dict, instant: int
) -> None:
    rows, wire = _run(snapshot, "furnimove:dot:missing_status", instant)
    for name in ("lights_on", "lights_off"):
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
        assert not _frames(wire, name)
    reports = [event for event in wire.device if event[2] == "notify"]
    assert [wire.operations[e[1] - 1].command for e in reports] == [
        "read_positions",
        "light:recovered_off",
        "light:recovered_on",
    ]
    assert [bytes.fromhex(e[4])[13] for e in reports] == [1, 0, 1]
    assert (
        _frames(wire, "light:recovered_on")
        == _frames(wire, "light:recovered_off")
        == _frames(wire, "lights_toggle")
    )
    assert _frames(wire, "lights_toggle")[-1] == (_DOT_WRITE, True, "00b0")


@pytest.mark.parametrize("instant", (0, 1))
def test_dot_programming_uses_p1_and_recall_uses_p3(snapshot: dict, instant: int) -> None:
    # The RF34 variants have different MemoSave keys. The RF1058 variants differ on slot 1.
    for handset, save, slot, repeats, delay in (
        ("90167", "040200010000", "040200003000", 25, 5407),
        ("91983", "040200010000", "040200002000", 25, 5407),
        ("93558", "040200010000", "040200002000", 25, 5407),
        ("97450", "04020001f000", "040200010000", 10, 2407),
        ("97544", "040200010000", "040200010000", 10, 2407),
    ):
        _, wire = _run(snapshot, f"furnimove:dot:{handset}", instant)
        program = _frames(wire, "memory_program_1")
        assert program == [(_DOT_WRITE, True, save)] * repeats + [(_DOT_WRITE, True, slot)]
        times = [op.at_ms for op in wire.operations if op.command == "memory_program_1"]
        assert times[1] - times[0] == 7 and times[-1] - times[0] == delay
        assert all(200 <= b - a <= 201 for a, b in pairwise(times[1:-1]))
        assert _frames(wire, "memory_recall_1") == [
            (_DOT_WRITE, True, "05" + slot[2:] + "00")
        ] * 10 + [(_DOT_WRITE, True, "05020000000000")]
    _, wire = _run(snapshot, "furnimove:dot:90167", instant)
    assert _frames(wire, "massage_toggle") == [
        (_DOT_WRITE, True, key)
        for key in ("040200000800", "040200000000", "040200000400", "040200000000")
    ]
    assert (
        _frames(wire, "button:furnimove_action_17")
        == _frames(wire, "preset_anti_snore")
        == [(_DOT_WRITE, True, "05020000400000")] * 10 + [(_DOT_WRITE, True, "05020000000000")]
    )


@pytest.mark.parametrize("instant", (0, 1))
def test_dunlopillo_retries_a_short_read_and_checks_cu170_lock(
    snapshot: dict, instant: int
) -> None:
    _, retry = _run(snapshot, "dunlopillo_offline:props_wwr", instant)
    short, valid = [row for row in retry.device if row[3] == _FEEDBACK]
    assert short[4] == valid[4][:-2] == "090014020000100000"
    assert valid[4] == "09001402000010000000"
    assert [
        (at, value)
        for at, _, _, key, value in retry.published
        if key == "furnimove_sync" and value is not None
    ] == [(valid[0], True)]
    rows, wire = _run(snapshot, "dunlopillo_offline:props_write", instant)
    locked = next(i for i, r in enumerate(wire.device, 1) if r[4] == "09000000000400000004")
    assert [r[4] for r in wire.device if r[3] == _MODEL] == [b"CU170".hex()] * 3
    # The byte 9 sentinel must leave the buffered report's sync value alone.
    assert (locked - 1, "furnimove_sync", True) in [(n, k, v) for _, n, _, k, v in wire.published]
    assert [(k, v) for _, n, _, k, v in wire.published if n == locked and v is not None] == [
        ("furnimove_ubl", False),
        ("under_bed_lights_on", False),
        ("furnimove_child_lock", True),
    ]
    assert rows["motion:locked"]["intended"] and not _frames(wire, "motion:locked")
    assert _frames(wire, "motion:unlocked") == [(_WRITE, True, "040200000001")] * 10


@pytest.mark.parametrize("instant", (0, 1))
def test_83126_reports_each_toggle_once_and_retains_state_across_reads(
    snapshot: dict, instant: int
) -> None:
    rows, wire = _run(snapshot, "furnimove:83126", instant)
    empty = "090b0000000000000000"
    locked = "090b0400000004000000"
    synced = "090b1000000010000000"
    expected = [
        ("lights_toggle", "040200020000", empty, "furnimove_ubl", False),
        ("lights_on", "040200020000", "090b0002000000020000", "furnimove_ubl", True),
        ("lights_off", "040200020000", empty, "furnimove_ubl", False),
        ("child_lock_toggle", "040208000000", locked, "furnimove_child_lock", True),
        ("sync_positions", "040200000100", "090b1400000014000000", "furnimove_sync", True),
        ("lease:setup", "040208000000", synced, "furnimove_child_lock", False),
        ("state:sync_clear", "040200000100", empty, "furnimove_sync", False),
    ]
    reports = [(i, r) for i, r in enumerate(wire.device, 1) if r[2] == "notify"]
    for (i, event), (name, key, status, field, value) in zip(reports, expected, strict=True):
        at, trigger, _, uuid, payload, _ = event
        press = wire.operations[trigger - 1]
        assert (press.command, press.characteristic, press.kind, press.payload.hex()) == (
            name,
            _WRITE,
            True,
            key,
        )
        assert (at, uuid, payload) == (rows[name]["at_ms"] + 7, _FEEDBACK, status)
        assert [at, i, "state", field, value] in wire.published
    assert [
        (wire.operations[r[1] - 1].command, r[4])
        for r in wire.device
        if r[2:4] == ["value", _FEEDBACK]
    ] == [
        ("connect", "090b0002000000020000"),
        ("read_positions", locked),
        ("state:readback", synced),
    ]
    # This records HA's traffic. Row 157 does not establish a motion gate for this handset.
    assert (
        rows["child_lock_toggle"]["at_ms"]
        < rows["move_back_legs_up"]["at_ms"]
        < rows["lease:setup"]["at_ms"]
        < rows["lease:expire"]["at_ms"]
    )
    release = (_WRITE, True, "040200000000")
    assert (
        _frames(wire, "move_back_legs_up") == [(_WRITE, True, "040200000005")] * 10 + [release] * 2
    )
    assert (
        _frames(wire, "massage:active_foot_down") == [(_WRITE, True, "040201000000"), release] * 4
    )
    assert _frames(wire, "furnimove_massage_program_1") == [(_WRITE, True, "040220000000"), release]


@pytest.mark.parametrize("instant", (0, 1))
def test_offline_link_loss_ends_refresh_and_reconnects_on_new_handles(
    snapshot: dict, instant: int
) -> None:
    rows, wire = _run(snapshot, "furnimove:ordinary", instant)
    lost = rows["fault:link_loss"]["at_ms"] + 155
    assert _frames(wire, "fault:link_loss") == [(_WRITE, True, "040200000005")] * 2
    assert [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"] in wire.device
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["at_ms"] > lost and [258, _WRITE] in rows[reconnect]["handles"]
    assert _frames(wire, reconnect) == _frames(wire, "connect")
    assert wire.device[-1][2:] == ["value", _FEEDBACK, "080b1402000010020000"]
    assert [
        wire.device[-1][0],
        len(wire.device),
        "state",
        "under_bed_lights_on",
        True,
    ] in wire.published
    assert _frames(wire, "motion:reconnected") == [(_WRITE, True, "040200000001")] * 10


async def test_replay_rejects_a_stale_dot_light_report() -> None:
    data = wire_store.load(family="furnimove")
    sid = "furnimove:dot:97450"
    assert await wire_snapshot.replay(data, [sid], require_full=True) == {}
    reports = [r for r in data["scenarios"][sid]["info"]["device"] if r[2] == "notify"]
    reports[1][4] = reports[0][4]  # Still on after toggle, suppressing lights_on.
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("plan_end_ms:")
    assert int(failures[sid].split()[1]) < data["scenarios"][sid]["info"]["plan_end_ms"]
