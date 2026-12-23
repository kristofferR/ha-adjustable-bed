"""The download-page remotes' fake bed, and what the captured remotes sent it."""

from __future__ import annotations

import pytest

from scripts import wire_store
from scripts.wire_beds._richmat_page_apps import APPS, PageRemote

WRITE, REPLY = "write", "reply"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="richmat_classic")


def bed(app: str, layout: str, *, framed: bool = True):
    model = PageRemote(app, layout, WRITE, REPLY, framed=framed)
    replies: list[str] = []

    def send(frame: str) -> None:
        model.respond(
            "write", WRITE, bytes.fromhex(frame), 0, lambda _uuid, data: replies.append(data.hex())
        )

    model.respond("subscribe", REPLY, b"", 0, lambda *_: None)
    return model, send, replies


def test_the_bed_takes_only_this_remotes_keys_after_its_start_frame():
    model, send, _ = bed("dezzen", "E3RM")
    with pytest.raises(ValueError, match="started first"):
        send("6e01002493")
    send("6e02010071")
    send("6e01002493")
    assert model.pressed == (0, 0x24)
    send("6e01006edd")
    assert model.pressed is None
    for wrong, why in (("24", "not a frame"), ("6e01002494", "not a frame"), ("6e010084f3", "not a key"),
                       ("6e01012494", "no such tab")):
        with pytest.raises(ValueError, match=why):
            send(wrong)


def test_a_one_byte_bed_knows_the_older_codes_and_the_timer_page():
    _, send, _ = bed("ilift", "A3RM", framed=False)
    send("34")
    with pytest.raises(ValueError, match="not a key"):
        send("24")
    _, send, _ = bed("dezzen", "Y6RM", framed=False)
    send("6e01005fce")
    with pytest.raises(ValueError, match="one byte"):
        send("6e01002493")


def test_the_alarm_needs_both_frames_and_ohkawa_counts_the_light_in_minutes():
    model, send, replies = bed("ohkawa", "LQRM")
    send("6e02010071")
    send("6e055a00cd")
    with pytest.raises(ValueError, match="second frame is missing"):
        send("6e0a000179")
    send("6e060085f9")
    assert model.alarm == (90, 0x85) and replies == ["6e07010177"]
    send("6e0bffff77")
    with pytest.raises(ValueError, match="unknown setting"):
        send("6e0b005ad3")
    _, send, _ = bed("mika", "FFRM")
    send("6e02010071")
    send("6e0b005ad3")


def test_every_scenario_is_a_full_two_way_capture(snapshot):
    apps = set()
    for sid, case in snapshot["scenarios"].items():
        if (app := (sid.split(":") + [""])[1]) in APPS:
            wire_store.require_full(case, snapshot)
            apps.add(app)
    assert apps == APPS


@pytest.mark.parametrize(
    ("scenario", "command", "frames"),
    [
        ("ilift:A9RM", "connect", ["6e02010071", "6e08010178", "6e0a000179", "6e1a000088"]),
        ("dezzen:Y6RM:nordic", "connect", ["6e08010178", "6e0a000179", "6e1a000088"]),
        # Held keys repeat until released.
        ("fule:TWRM", "button:richmat_classic_1", ["6e01002493", "6e01006edd"]),
        ("platinum:6BRM:nordic", "button:richmat_classic_1", ["34", "6e"]),
        ("mika:BTRM", "select:richmat_classic_mode=2", []),
        ("ohkawa:LQRM", "lease:expire", ["6e01002493", "6e01006edd"]),
        ("fule:D9RM:nordic", "button:richmat_classic_fan_timer_5", ["6e010061d0"]),
        ("ohkawa:GXRM", "button:richmat_classic_4_long", ["6e01002b9a", "6e01006edd"]),
        ("ohkawa:LQRM", "number:richmat_resource_lamp_timeout=0", ["6e0bffff77"]),
        ("ohkawa:LQRM", "number:richmat_resource_lamp_timeout=900", ["6e0b038400"]),
    ],
)
def test_captured_remotes_send_the_reports_literals(snapshot, scenario, command, frames):
    commands = snapshot["scenarios"][f"richmat_classic_apps:{scenario}"]["commands"]
    captured = commands[commands[command].get("as", command)]
    assert [w[3] for w in captured.get("writes", []) if w[2] != "notify"] == frames
