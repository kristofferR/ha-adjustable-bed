"""The download-page remotes' fake bed, and what the captured remotes sent it."""

from __future__ import annotations

import pytest

from scripts import wire_contract, wire_store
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


def test_genesis_controls_bed_needs_no_start_frame_but_berm_a_wake_byte():
    _, send, replies = bed("genesis", "Y6RM")
    send("6e01002493")
    send("6e2100008f")
    assert replies == ["6e21000202010195"]
    with pytest.raises(ValueError, match="no start frame"):
        send("6e02010071")
    model, send, _ = bed("genesis", "BERM", framed=False)
    with pytest.raises(ValueError, match="woken"):
        send("35")
    send("6d")
    send("35")
    send("6e")
    assert model.pressed is None
    _, send, _ = bed("genesis", "AERM")
    with pytest.raises(ValueError, match="not held"):
        send("6e01009200")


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
        ("genesis:Y6RM", "connect", ["6e08010178", "6e0a000179", "6e1a000088", "6e2100008f"]),
        ("genesis:AERM", "button:richmat_classic_13", ["6e01009201", "6e01009200", "6e01006edd"]),
        ("genesis:AERM", "button:richmat_classic_self_test_start", ["6e22010192"]),
        ("genesis:BERM:one_byte", "button:richmat_classic_1", ["6d", "35", "6e"]),
        ("genesis:D9RM:one_byte", "button:richmat_classic_19", ["8b", "6e"]),
        ("genesis:GVRM", "button:richmat_classic_17", ["6e010033a2", "6e01006edd"]),
        # This remote's keys are whole frames on every connection.
        ("genesis:KTRM:one_byte", "lease:expire", ["6e01022495", "6e01026edf"]),
        ("genesis:Y6RM", "lease:expire", ["6e01003fae", "6e01006edd"]),
    ],
)
def test_captured_remotes_send_the_reports_literals(snapshot, scenario, command, frames):
    commands = snapshot["scenarios"][f"richmat_classic_apps:{scenario}"]["commands"]
    captured = commands[commands[command].get("as", command)]
    assert [w[3] for w in captured.get("writes", []) if w[2] != "notify"] == frames


@pytest.mark.parametrize("instant", [0, 1])
def test_genesis_control_repeats_a_leased_hold_and_lets_go_at_once(snapshot, instant):
    seen = 0
    for sid, case in snapshot["scenarios"].items():
        if ":genesis:" not in sid:
            continue
        seen += 1
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        writes = {uuid for op in stream.operations if op.payload for uuid in [op.characteristic]}
        assert writes <= {
            "d44bc439-abfd-45a2-b575-925416129600", "0000fff2-0000-1000-8000-00805f9b34fb",
        }, sid
        for ending, deadline in (("expire", 2000), ("stop", 1375)):
            command = f"lease:{ending}"
            start = case["commands"][command]["at_ms"]
            sent = [
                (op.at_ms - start, op.payload.hex())
                for op in stream.operations
                if op.command == command and op.payload
            ]
            if sid.endswith("BERM:one_byte"):
                # Woken once, and every write takes 7 ms.
                assert sent.pop(0) == (0, "6d")
            held = [at for at, frame in sent if frame == sent[0][1]]
            assert all(after - at == 107 for at, after in zip(held, held[1:], strict=False)), sid
            end = sent[len(held)]
            assert held[-1] < end[0] == deadline and end[1].startswith("6e"), (sid, end)
    assert seen == 6


@pytest.mark.parametrize("instant", [0, 1])
def test_an_alarm_counts_the_minutes_from_the_request(snapshot, instant):
    # 6:45 is 221 minutes after the first instant and 265 after the second.
    minutes, high = (("6e05dd0050", 0), ("6e0509007c", 1))[instant]
    codes = {
        "genesis:Y6RM": 0x46, "brentwood:YGRM": 0x45, "dezzen:Y6RM:nordic": 0x46, "ilift:A9RM": 0x45,
        "mika:FFRM": 0xF6, "ohkawa:LQRM": 0x85, "platinum:XVRM": 0x2F, "zaozuo:YMRM": 0x58,
    }
    family = {sid.removeprefix("richmat_classic_apps:"): c for sid, c in snapshot["scenarios"].items()}
    assert codes.keys() == {sid for sid, c in family.items() if "alarm:set" in c["commands"]}
    for sid, code in codes.items():
        case = family[sid]
        stream = wire_contract.timeline(case, snapshot["chars"], instant)

        def sent(command, case=case, stream=stream):
            start = case["commands"][command]["at_ms"]
            return [
                (op.at_ms - start, op.payload.hex())
                for op in stream.operations
                if op.command == command and op.payload
            ]

        second = 57 if sid.startswith("genesis") else 307
        checksum = (0x6E + 0x06 + high + code) & 0xFF
        assert sent("alarm:set") == [
            (0, minutes), (second, f"6e06{high:02x}{code:02x}{checksum:02x}"),
        ], sid
        assert sent("alarm:cancel") == [(0, "6e05000073"), (second, "6e06000074")], sid
        # The bed answers the second frame of each.
        replies = [
            (event[4], stream.operations[event[1] - 1].command)
            for event in stream.device
            if event[4].startswith("6e07")
        ]
        assert replies == [("6e07010177", "alarm:set"), ("6e07010278", "alarm:cancel")], sid
