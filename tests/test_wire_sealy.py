"""Sealy Posturematic A36 command, gesture, clock and parser vectors."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.sealy import Sealy

TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
STOP = "5a010310300fa5"
VOICE_STOP = "5a010310301fa5"
FAULT = "fault:link_loss"
RECONNECT = f"reconnect:{FAULT}"


def test_hold_requires_the_same_key_until_release() -> None:
    bed, notify = Sealy(True, 16), Mock()

    def send(key: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(key), ms, notify)

    send("5a0b00a5")
    with pytest.raises(ValueError, match="before subscription"):
        send("5a0103103000a5")
    bed.respond("subscribe", RX, b"", 0, notify)
    with pytest.raises(ValueError, match="reset chord"):
        send("5a0103103096a5")
    send("5a0103103000a5")
    with pytest.raises(ValueError, match="changed before release"):
        send("5a0103103000a5", 299)
    with pytest.raises(ValueError, match="changed before release"):
        send("5a0103103001a5", 300)
    send("5a0103103000a5", 300)
    with pytest.raises(ValueError, match="Missing Sealy STOP"):
        bed.respond("before", "-", b"", 600, notify)
    send(STOP, 600)
    bed.respond("before", "-", b"", 907, notify)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("suffix", "pinch"), [("", 16), (":1", 19), (":2", 20)])
def test_posturematic_session(instant: int, suffix: str, pinch: int) -> None:
    snapshot = wire_store.load(family="sealy")
    case = snapshot["scenarios"]["sealy_posturematic" + suffix]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == ["clock"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    line = wire_contract.timeline(case, snapshot["chars"], instant)
    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )

    def calendar(ms: int) -> str:
        local = start + timedelta(milliseconds=ms)
        return bytes(
            (
                7,
                4,
                local.year - 2000,
                local.month,
                local.day,
                local.isoweekday(),
                local.hour,
                local.minute,
                local.second,
            )
        ).hex()

    def relative(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload.hex())
            for op in line.operations
            if op.command == name
        ]

    for op in line.operations:
        if op.kind == "notify":
            assert op.characteristic == RX and op.command in ("connect", RECONNECT)
        else:
            assert op.characteristic == TX and op.kind is (op.payload.hex() == "5a0b00a5")
    for name in ("connect", RECONNECT):
        assert relative(name) == [
            (0, "5a0b00a5"),
            (7, ""),
            (7, calendar(rows[name]["at_ms"] + 7)),
            (114, "5ae000a5"),
            (121, "5ab000a5"),
        ]
    assert relative("sync_clock") == [(0, calendar(rows["sync_clock"]["at_ms"]))]

    def stop(ms: int) -> list[tuple[int, str]]:
        return [(ms, STOP), (ms + 307, STOP)]

    for end, count, ms in (("expire", 7, 2000), ("stop", 5, 1375)):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        expected = [(50 + 300 * i, "5a0103103000a5") for i in range(count)] + stop(ms)
        if end == "stop":
            expected += [(ms + 314, VOICE_STOP), (ms + 621, VOICE_STOP)]
        assert relative(name) == expected

    for key, code in (
        ("flat", "10"),
        ("tv", "11"),
        ("zero_g", "13"),
        ("anti_snore", "16"),
        ("memory_1", "1a"),
        ("memory_2", "1b"),
        ("both_down", "0d"),
    ):
        payload = "5a01031030" + code + "a5"
        assert relative("button:sealy_once_" + key) == [(0, payload)]
        assert relative("hold_" + key) == [(50 + 300 * i, payload) for i in range(4)] + stop(1050)
    assert relative("button:sealy_voice_stop") == [(0, VOICE_STOP), (307, VOICE_STOP)]
    assert relative("button:sealy_force_flat") == [
        (0, "5a010310307ea5"),
        (300, "5a010310307ea5"),
    ] + stop(600)
    saves = {
        "button:sealy_save_zero_g": "90",
        "button:sealy_save_tv": "92",
        "memory_program_1": "94",
        "memory_program_2": "95",
    }
    if suffix:
        saves["button:sealy_reset"] = "96"
    else:
        assert relative("button:sealy_reset") == stop(0) + [(6014, "5a0103103037a5")]
    for name, code in saves.items():
        assert relative(name) == [(i * 300, "5a01031030" + code + "a5") for i in range(20)] + stop(
            6000
        )

    assert rows[FAULT]["intended"] and rows[FAULT]["elapsed_ms"] == 650
    assert relative(FAULT) == [(50, "5a0103103000a5")]
    assert [
        rows[FAULT]["at_ms"] + 175,
        "before:" + FAULT,
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in line.device
    assert rows[RECONNECT]["handles"] == [[258, TX], [259, RX]]
    assert relative("after_reconnect:lower") == [
        (50, "5a0103103001a5"),
        (350, "5a0103103001a5"),
    ] + stop(650)

    # The device's trigger and each publication's consumed-event count are one-based.
    def feedback(name: str, query: str, payload: str) -> dict:
        index, op = next(
            (i, x)
            for i, x in enumerate(line.operations, 1)
            if x.command == name and x.payload.hex() == query
        )
        event = [op.at_ms + 7, index, "notify", RX, payload, int(name == RECONNECT)]
        ordinal = line.device.index(event) + 1
        source = "diagnostic" if query == "5ae000a5" else "state"
        return {
            key: value
            for t, n, kind, key, value in line.published
            if t == event[0] and n == ordinal and kind == source
        }

    for name, code in (("connect", pinch), ("button:sealy_query_anti_pinch", 21), (RECONNECT, 0)):
        assert feedback(name, "5ae000a5", f"a50e0000000000000000{code:02x}") == {
            "anti_pinch_status": code
        }

    def massage(name: str, mode: int, head: int, foot: int) -> None:
        # P-time-601 rounds up to the second timer step, high wave nibble ignored.
        assert feedback(name, "5ab000a5", f"a50b00000259f{mode}{foot}{head}") == {
            "sealy_massage_wave": mode,
            "massage_head_intensity": head,
            "massage_foot_intensity": foot,
            "massage_all_intensity": max(head, foot),
            "massage_timer": 20,
        }

    massage("connect", 3, 2, 7)
    assert relative("massage_mode_step") == [(0, "5a010310306fa5")]
    for step, code in enumerate(("52", "53", "54", "6f")):
        massage(f"status:{step}", step, 2, 7)
        assert relative(f"mode:{step}") == [(0, f"5a01031030{code}a5")]
    assert relative("strength:head") == [(0, "5a0103103060a5")]
    assert relative("strength:foot") == [(0, "5a0103103063a5")]
    massage("status:adjusted", 0, 3, 6)
    massage(RECONNECT, 0, 3, 6)


async def test_replaying_an_earlier_wave_changes_the_next_mode() -> None:
    snapshot = wire_store.load(family="sealy")
    sid = "sealy_posturematic"
    device = snapshot["scenarios"][sid]["info"]["device"]
    stale = next(e for e in device if e[4] == "a50b00000259f072")
    current = next(e for e in device if e[4] == "a50b00000259f272")
    assert stale[0] < current[0] and stale[3] == current[3] == RX and stale[5] == current[5] == 0
    current[4] = stale[4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command mode:2 write 0" in failures[sid]
