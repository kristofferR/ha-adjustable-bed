"""Relax Motion 1.5.0 (521) report vectors and selector cases."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.relax_motion import Receiver, build

_WRITER = "00001001-0000-1000-8000-00805f9b34fb"
_NOTIFY = "00001002-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize(
    ("route", "moves"),
    [
        ("", {"back": "01030110270000", "legs": "01070110270000"}),
        (":cheers_en:32", {"back": "01030110270000", "legs": "01070110270000"}),
        (":cheers_zh:32", {"back": "01030110270000", "legs": "01070110270000"}),
        (":legacy:500", {"back": "01030110270000", "legs": "01070110270000"}),
        (":relax:14", {"all_motors": "01100100000000"}),
        (
            ":relax:31",
            {"back": "01030110270000", "legs": "01070110270000", "lumbar": "010b0110270000"},
        ),
        (":relax:500", {"back": "ee01050000000100c0", "legs": "ee01050000000400c0"}),
        (
            ":relax:725",
            {
                "back": "ee01050000000100c0",
                "legs": "ee01050000000400c0",
                "lumbar": "ee01050000001000c0",
            },
        ),
    ],
)
def test_transport_status_and_lease_endings(route: str, moves: dict[str, str]) -> None:
    snapshot = wire_store.load(family="relax_motion")
    case = snapshot["scenarios"]["relax_motion" + route]
    info, commands = case["info"], case["commands"]
    p2 = route in (":relax:500", ":relax:725")
    assert info["receiver"] == "model"
    assert not info.get("gaps")
    assert not info.get("time_controls")
    assert not info.get("no_lease")

    def body(op: wire_contract.Operation) -> str:
        return op.payload.hex() if p2 else op.payload[1:].hex()

    for instant in (0, 1):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        writes: dict[str, list[wire_contract.Operation]] = {}
        for op in timeline.operations:
            if op.kind == "notify":
                assert op.characteristic == _NOTIFY
                continue
            assert op.kind is True and op.characteristic == _WRITER
            writes.setdefault(op.command, []).append(op)
        assert all(row[2] != "position" for row in timeline.published)
        if p2:
            assert timeline.device == []
            assert "connect" not in writes
        else:
            [query] = writes["connect"]
            assert query.payload.hex() == "0102011200000000"
            assert query.at_ms == (1500 if route.startswith(":cheers_") else 200)
            assert timeline.device == [
                [query.at_ms + 7, 2, "notify", _NOTIFY, "de82011203000000", 0]
            ]
            assert [row[3:] for row in timeline.published if row[1] == 1][:2] == [
                ["relax_motion_sleep", True],
                ["relax_motion_snore_ready", True],
            ]
            for command, expected in {
                "switch:relax_motion_snore=on": "03031101000000",
                "switch:relax_motion_snore=off": "03031100000000",
                "number:relax_motion_snore_interval=0": "03051100000000",
                "number:relax_motion_snore_interval=120": "030511201c0000",
            }.items():
                assert [body(op) for op in writes[command]] == [expected]

        stop = "0000000000" if p2 else "01010000000000"
        assert {key for key in writes if key.startswith("cover:") and key.endswith("_open")} == {
            f"cover:{axis}_open" for axis in moves
        }
        for motor, expected in moves.items():
            motion = [body(op) for op in writes[f"cover:{motor}_open"]]
            assert motion[0] == motion[-1] == stop
            assert set(motion) == {stop, expected}

        for ending, at_ms in (("expire", 2000), ("stop", 1375)):
            key = f"lease:{ending}"
            row = commands[key]
            assert row["ended_ms"] == at_ms
            assert row["call"]["renew_after_ms"] == 750
            split = row["before_release"]
            before, release = writes[key][:split], writes[key][split:]
            assert before[0].at_ms - row["at_ms"] == (100 if p2 else 0)
            assert body(before[0]) == stop
            axis = "all_motors" if route == ":relax:14" else "back"
            motor_writes = [op for op in before if body(op) != stop]
            assert {body(op) for op in motor_writes} == {moves[axis]}
            if p2:
                assert len(motor_writes) >= 10
                assert all(b.at_ms - a.at_ms == 107 for a, b in pairwise(motor_writes))
            else:
                assert len(motor_writes) == 1
            offsets = [at_ms + 100, at_ms + 200] if p2 else [at_ms]
            if ending == "stop":
                offsets += [at_ms + 307, at_ms + 407] if p2 else [at_ms + 7]
            assert [op.at_ms - row["at_ms"] for op in release] == offsets
            assert all(body(op) == stop for op in release)


def test_newbox_memory_and_literal_release() -> None:
    fixture = Path(__file__).with_name("fixtures") / "wire_inputs" / "relax_motion.json"
    layout = wire_contract.read_json(fixture)["layouts"]["relax_motion_high_model"]
    recipe = build(
        Route("relax_motion", "relax", "arbitrary label", layout, {"product_type": "500"})
    )
    assert recipe is not None and isinstance(recipe.bed, Receiver)
    receiver = recipe.bed

    def write(hex_bytes: str, now_ms: int) -> None:
        def unexpected_notify(uuid: str, value: bytes) -> None:
            pytest.fail(f"Unexpected new-box reply on {uuid}: {value.hex()}")

        assert (
            receiver.respond("write", _WRITER, bytes.fromhex(hex_bytes), now_ms, unexpected_notify)
            == b""
        )

    write("ee01050000000100c0", 100)
    assert receiver.motion == ("back", 1)
    with pytest.raises(ValueError, match="invalid new-box frame"):
        write("ee01050000000000c0", 200)
    assert receiver.motion == ("back", 1)
    write("0000000000", 300)
    assert receiver.motion is None
    write("ee02050605000000c0", 500)
    write("ee01050800000000c0", 800)
    assert receiver.motion == ("flat", 0)
    write("0000000000", 900)
    write("ee01050001000000c0", 1200)
    assert receiver.motion == ("back", 1)


async def test_altered_sleep_reply_does_not_unlock_snore_settings() -> None:
    snapshot = wire_store.load(family="relax_motion")
    sid = "relax_motion"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    # The report accepts LE32 values 1 through 3. Change only that field.
    snapshot["scenarios"][sid]["info"]["device"][0][4] = "de82011204000000"
    mismatches = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "switch:relax_motion_snore=on" in mismatches[sid]
    assert "number:relax_motion_snore_interval=120" in mismatches[sid]
