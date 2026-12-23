"""The early Richmat apps' fake bed, and what the captured remotes sent it."""

from __future__ import annotations

import pytest

from scripts import wire_store
from scripts.wire_beds.richmat_early import EarlyBed

WRITE, REPLY = "write", "reply"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="richmat_early")


def bed(app: str, layout: str, *, framed: bool):
    model = EarlyBed(app, layout, WRITE, REPLY, framed=framed)
    replies: list[str] = []

    def send(frame: str, uuid: str = WRITE) -> None:
        model.respond("write", uuid, bytes.fromhex(frame), 0, lambda _uuid, data: replies.append(data.hex()))

    return model, send, replies


def test_a_framed_bed_wants_its_greeting_and_only_this_remotes_keys():
    model, send, _ = bed("apprmcontrol", "V4RM", framed=True)
    model.respond("subscribe", REPLY, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="greeted first"):
        send("6e01002493")
    send("6e02010071")
    send("6e01002493")
    assert model.pressed
    send("6e01006edd")
    assert not model.pressed
    for wrong in ("24", "6e01002494", "6e01007170"):
        with pytest.raises(ValueError, match="not a key"):
            send(wrong)
    with pytest.raises(ValueError, match="wrong characteristic"):
        send("6e01002493", REPLY)


def test_only_berm_and_thrm_are_announced():
    _, send, _ = bed("baileys", "BERM", framed=False)
    send("6d")
    send("35")
    with pytest.raises(ValueError, match="not a key"):
        send("6d")
    _, send, _ = bed("baileys", "VARM", framed=False)
    with pytest.raises(ValueError, match="not a key"):
        send("6d")


def test_the_alarm_needs_both_frames_in_order_and_a_known_action():
    model, send, replies = bed("apprmcontrol", "V4RM", framed=False)
    model.respond("subscribe", REPLY, b"", 0, lambda *_: None)
    send("6e08010178")
    with pytest.raises(ValueError, match="unknown setting"):
        send("6e060079ed")
    send("6e055a00cd")
    with pytest.raises(ValueError, match="not an alarm"):
        send("6e06003ba" + "f")
    send("6e055a00cd")
    send("6e060079ed")
    assert model.alarm == (90, 0x79)
    send("6e05000073")
    send("6e06000074")
    assert model.alarm is None
    assert replies == ["6e09010078", "6e07010177", "6e07010278"]


def sent(snapshot, scenario: str, command: str) -> list[tuple[str, int]]:
    case = snapshot["scenarios"][f"richmat_classic_apps:{scenario}"]
    wire_store.require_full(case, snapshot)
    captured = case["commands"][command]
    # A command that sent the same frames as an earlier one names it instead.
    captured = case["commands"][captured.get("as", command)]
    return [(write[3], write[4]) for write in captured["writes"] if write[2] != "notify"]


@pytest.mark.parametrize(
    ("scenario", "command", "frames"),
    [
        ("apprmcontrol:V4RM:framed", "connect", [("6e02010071", 1)]),
        ("apprmcontrol:V4RM:bare", "connect", []),
        ("apprmcontrol:V4RM:framed", "preset_zero_g", [("6e010045b4", 2)]),
        ("apprmcontrol:V4RM:bare", "preset_zero_g", [("45", 1), ("6e", 1)]),
        ("appinnova:MLRM:bare", "preset_zero_g", [("45", 3), ("6e", 1)]),
        ("baileys:BERM:bare", "cover:pillow_open", [("6d", 1), ("44", 10), ("6e", 1)]),
        ("baileys:6BRM:bare", "head_up", [("34", 10), ("6e", 1)]),
        ("baileys:6BRM:framed", "head_up", [("6e01002493", 10), ("6e01006edd", 1)]),
        ("w_silver:U3RM:framed", "cover:motor_5_open", [("6e010071e0", 10), ("6e01006edd", 1)]),
        # Refreshed every 100 ms until the renewed lease ends at 2 s, then released once.
        ("w_silver:VRRM:framed", "lease:expire", [("6e01002594", 19), ("6e01006edd", 1)]),
    ],
)
def test_captured_remotes_send_the_reports_literals(snapshot, scenario, command, frames):
    assert sent(snapshot, scenario, command) == frames
