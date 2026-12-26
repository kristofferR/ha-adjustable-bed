"""Every GM Bed Control gesture on the ordered synthetic writer at both instants."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.richmat_legacy import build
from scripts.wire_inputs import case as wire_case
from tests.gmcontrol_vectors import EVENTS, OWN_SAVES, SCREENS, sid


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family="richmat_legacy")


@pytest.mark.parametrize("variant", [None, "auto"])
def test_wire_receiver_uses_the_stored_screen(variant):
    name = sid("A7RM")
    _, layout = wire_case(name)
    route = Route("gmcontrol", variant, name, layout, {"protocol_variant": "A7RM"})
    assert build(route) is not None


def test_all_bindings_have_a_wire_or_release_route():
    refs = [ref for controls in SCREENS.values() for ids in controls.values() for ref in ids]
    assert len(set(refs)) == 1771  # GVRM and U3RM share mouse-up handlers.
    assert set(refs) | {"V1772"} == EVENTS.keys()
    assert SCREENS["UARM"]["release_only"] == ["V1244"]
    assert SCREENS["V7RM"]["release_only"] == ["V1627"]


def _command(key: str) -> str:
    if key in ("back_up", "back_down", "foot_up", "foot_down"):
        return key.replace("foot_", "legs_")
    if key.endswith("_minute_timer"):
        return "massage_timer_" + key.split("_")[0]
    # MMRM and R2RM: the vectors' recall keys C and E are the ones that save.
    return "button:gmcontrol_" + key.replace("recall_memory", "save_memory")


@pytest.mark.parametrize("code", SCREENS)
@pytest.mark.parametrize("instant", [0, 1])
def test_each_remote_gesture(snapshot, code, instant):
    case = snapshot["scenarios"][sid(code)]
    wire_store.require_full(case)
    stream = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert not stream.device
    writes = defaultdict(bytes)
    for op in stream.operations:
        assert op.characteristic == "0000f457-0000-1000-8000-00805f9b34fb"
        assert op.kind is (code == "B6RU")
        assert len(op.payload) == 1
        writes[op.command] += op.payload

    stop = {"R2RM": b"Pn", "V6RM": b"Gn"}.get(code, b"n")
    assert writes["stop_all"] == stop
    assert writes["lease:expire"].endswith(b"n")
    if code == "R2RM":
        assert b"P" not in writes["lease:expire"]
    assert writes["lease:stop"].endswith(b"n" + stop)
    buttons = set()
    for key, refs in SCREENS[code].items():
        command = _command(key)
        frames = [bytes.fromhex(EVENTS[ref][2]) for ref in refs]
        if key == "release_only":
            assert frames == [writes["stop_all"]]
            continue
        if command.startswith("button:"):
            buttons.add(command)
        if EVENTS[refs[0]][0] == 3:
            buttons.add(command + "_save")
            save = frames[0]
            if (code, key) in OWN_SAVES:
                stored, own = (bytes.fromhex(byte) for byte in OWN_SAVES[code, key])
                assert save == stored * 3
                save = own * 3
            assert writes[command + "_save"] == save + bytes.fromhex(EVENTS["V1772"][2])
            expected = frames[1]
        elif len(refs) == 3 and code == "T1RM":
            # After Set the timer wins the next two batches in this trace.
            extra = 1 if key == "memory_2" else 0
            buttons.add(command + "_save")
            assert writes[command + "_save"] == frames[0] + frames[0][:extra] + frames[2]
            expected = frames[1] + frames[1][:extra] + frames[2]
        elif len(refs) == 3 and code in ("I1RM", "U5RM"):
            assert writes["light:alternate"] == frames[0] + frames[2]
            expected = frames[1] + frames[2]
        else:
            if len(refs) == 3:
                assert code == "GVRM" and frames[0] == frames[1]
            expected = frames[0] + frames[-1]
            if code == "U3RM" and key.startswith(("head_lumbar_", "tilt_zero_gravity_", "lounge_")):
                expected = (b"nn" if key.startswith("lounge_") else b"Yn") + expected
        assert writes[command] == expected, (key, refs)
    assert {name for name in writes if name.startswith("button:")} == buttons


@pytest.mark.parametrize(("command", "direction"), [("hold_back_up", b"4"), ("hold_foot_down", b"A")])
def test_prefix_is_once_per_hold_and_sleep_follows_the_last_write(snapshot, command, direction):
    stream = wire_contract.timeline(
        snapshot["scenarios"][sid("THRM")], snapshot["chars"], 0, write_ms=7
    )
    held = [op for op in stream.operations if op.command == command]
    assert b"".join(op.payload for op in held) == b"m" + direction * 10 + b"n"
    assert held[1].at_ms - held[0].at_ms == 7
    assert held[-1].at_ms - held[0].at_ms == 1000
    assert {b.at_ms - a.at_ms for a, b in zip(held[1:-2], held[2:-1], strict=True)} == {107}


def test_direction_waits_for_the_worker_after_selector_release(snapshot):
    stream = wire_contract.timeline(
        snapshot["scenarios"][sid("U3RM")], snapshot["chars"], 0, write_ms=7
    )
    writes = [op for op in stream.operations if op.command == "button:gmcontrol_head_lumbar_up"]
    assert [op.payload for op in writes] == [b"Y", b"n", b"?", b"n"]
    assert [op.at_ms - writes[0].at_ms for op in writes] == [0, 107, 214, 321]
