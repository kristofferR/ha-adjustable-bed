"""A154 and A154-A1. Initial has conditional app cancellation and a separate HA bound."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.avek import Avek
from tests.test_wire_moteck_tba5 import LOSS, RECONNECT, RX, STOPS, TX, Writes, leases, uart_session

_VECTORS = {
    row["id"]: bytes.fromhex(row["expected_bytes"]).hex()
    for row in json.loads((Path(__file__).parent / "fixtures/avek/vectors.json").read_bytes())
}
_KEYS = ("shoulder_hard", "shoulder_soft", "hip_hard", "hip_soft", "a", "b", "c", "d")
_RECOVERY = "after_reconnect:initial"


@pytest.mark.parametrize("instant", [0, 1])
def test_avek_keys_identity_and_both_initial_endings(instant: int) -> None:
    info, commands, trace, writes = uart_session(
        "avek", "avek", instant, response=True, loss_ms=135, elapsed_ms=180
    )
    assert info["setup"]["restored_state"] == {"app_id": "001122334455"}
    assert {name for name, row in commands.items() if row.get("intended")} == {"head_up"}
    assert commands["head_up"]["status"] == "unsupported" and commands["head_up"]["inputs"]
    assert commands[LOSS]["status"] == "ok" and commands[LOSS]["call"]["args"] == ["hip_soft", 1000]
    restart = commands[RECONNECT]["at_ms"]
    expected: Writes = {
        name: [] for name in (*STOPS, "head_up", "connect", RECONNECT, "button:avek_release")
    }
    expected["background"] = [(0, _VECTORS["IV01"]), (restart, _VECTORS["IV01"])]
    for n, key in enumerate(_KEYS, 1):
        frame = _VECTORS[f"CV{n:02}"]
        offset = 7 if n == 1 else 0  # The first hold queues behind the app ID write.
        expected[f"hold_{key}"] = [(offset + t, frame) for t in range(0, 1000, 90)]
        expected[f"button:{key}"] = [(t, frame) for t in range(0, 901, 90)]
    expected["button:save"] = [(t, _VECTORS["CV09"]) for t in range(0, 900, 90)]
    expected["button:initial"] = [(t, _VECTORS["CV10"]) for t in range(0, 10000, 90)]
    expected.update(leases(commands, "shoulder_hard", _VECTORS["CV01"], 90))
    expected[LOSS] = [(t, _VECTORS["CV04"]) for t in (0, 90)]
    expected[_RECOVERY] = [(7 + t, _VECTORS["CV10"]) for t in range(0, 3420, 90)]
    assert writes == expected
    assert commands["button:avek_release"]["at_ms"] == commands["button:initial"]["at_ms"] + 10000
    assert info["plan_end_ms"] == restart + 7 + 3420
    _check_counts(trace, commands)


def _check_counts(trace: wire_contract.Timeline, commands: dict) -> None:
    assert [row[4] for row in trace.device[:3]] == [_VECTORS[k] for k in ("PV01", "PV02", "PV03")]
    counts: list[int | None] = [None, None, None]
    published = []
    samples: dict[str, list[tuple[int, int, int]]] = {}
    link = 0
    for event, (t, trigger, kind, uuid, payload, index) in enumerate(trace.device, 1):
        if kind == "disconnect":
            counts = [None, None, None]
            link += 1
            restart = commands[RECONNECT]["at_ms"]
            published.extend(
                [
                    [restart, event, "diagnostic", "identity_reply_sent", False],
                    [restart, event, "diagnostic", "raw_counts", counts.copy()],
                ]
            )
            continue
        assert (uuid, index) == (TX, link)
        op = trace.operations[trigger - 1]
        if op.kind == "notify":
            assert payload == _VECTORS["PV01"] and t == op.at_ms
        else:
            frame = bytes.fromhex(payload)
            assert len(frame) == 9 and frame[:5].hex() == "b0061000c3"
            assert sum(frame[:-1]) % 256 == frame[-1] and t == op.at_ms + 7
            axis = frame[5]
            value = int.from_bytes(frame[6:8], "little", signed=True)
            counts[axis] = value
            offset = t - commands[op.command].get("at_ms", 0)
            samples.setdefault(op.command, []).append((offset, axis, value))
        levels = [None if n is None else min(6, max(0, (n - 10000) // 66)) for n in counts[:2]]
        published.extend(
            [
                [
                    t,
                    event,
                    "diagnostic",
                    "identity_reply_sent",
                    op.command not in ("connect", RECONNECT, "background"),
                ],
                [t, event, "diagnostic", "raw_counts", counts.copy()],
                [t, event, "diagnostic", "app_display_levels", levels],
            ]
        )
    assert wire_contract.same_json(trace.published, published)
    # Each first sample follows a delivered refresh while the key is still held.
    assert samples["hold_shoulder_hard"][0] == (104, 0, 10003)
    assert samples["button:initial"][-1] == (9817, 1, 10102)
    assert samples["lease:expire"] == [
        (97, 0, 10003),
        (637, 0, 10021),
        (1177, 0, 10039),
        (1717, 0, 10057),
    ]
    assert samples["lease:stop"] == [(97, 0, 10069), (637, 0, 10087), (1177, 0, 10105)]
    assert samples[LOSS] == [(97, 1, 10093)]
    assert [row[1:] for row in samples["background"]] == [
        (0, 10000),
        (1, 10462),
        (0, 10111),
        (1, 10093),
    ]
    assert samples[_RECOVERY][-2:] == [(2804, 1, 10000), (3344, 0, 10000)]


def test_initial_needs_identity_again_after_disconnect_and_no_movement_between_taps() -> None:
    bed, notify = Avek(), Mock()
    initial = bytes.fromhex(_VECTORS["CV10"])
    hard = bytes.fromhex(_VECTORS["CV01"])
    bed.respond("subscribe", TX, b"", 0, notify)
    bed.respond("write", RX, hard, 1, notify)
    bed.respond("before", "-", b"", 1000, notify)
    bed.respond("write", RX, hard, 1000, notify)
    assert bed.counts == [10000, 10462]
    bed.respond("write", RX, hard, 1090, notify)
    assert bed.counts == [10003, 10462]
    bed.respond("before", "-", b"", 1100, notify)
    bed.respond("write", RX, bytes.fromhex(_VECTORS["IV01"]), 1100, notify)
    bed.respond("write", RX, initial, 1110, notify)
    bed.respond("disconnect", "-", b"", 1120, notify)
    bed.respond("subscribe", TX, b"", 1121, notify)
    with pytest.raises(ValueError, match="requires this link"):
        bed.respond("write", RX, initial, 1122, notify)
    assert not bed.intended("head_up", "unsupported", "", declared=True)
    assert not bed.intended("head_up", "ServiceValidationError", "", declared=False)


@pytest.mark.parametrize(
    ("target", "prior", "reason"), [(3, 1, "raw_counts"), (-1, -3, "plan_end_ms")]
)
async def test_stale_count_changes_publication_or_delays_initial(
    target: int, prior: int, reason: str
) -> None:
    snapshot = wire_store.load(family="avek")
    assert await wire_snapshot.replay(snapshot, ["avek"], require_full=True) == {}
    events = snapshot["scenarios"]["avek"]["info"]["device"]
    events[target][4] = events[prior][4]
    assert reason in (await wire_snapshot.replay(snapshot, ["avek"], require_full=True))["avek"]
