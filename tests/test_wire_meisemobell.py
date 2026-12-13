"""Independent unit 140 literals and both capture timelines for MeiseMobell."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.meisemobell import build

FAMILY = "meisemobell"
P1 = "15_22_15a"
P2 = "24_xx_xx"
GATT = {
    P1: ("0000ffe9-0000-1000-8000-00805f9b34fb", "0000ffe4-0000-1000-8000-00805f9b34fb"),
    P2: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
}
STOP = {P1: "e6fe16000000000005", P2: "05020000000000"}
START_UP = {P1: "e6fe16010000000004", P2: "05020000000100"}
START_DOWN = {P1: "e6fe16020000000003", P2: "05020000000200"}
RESET = {P1: "e6fe160010000800ed", P2: "05020800100000"}
QUERY = {P1: ["e180039b", "e180039b"], P2: ["00c0", "00d0"]}


@pytest.mark.parametrize(
    ("variant", "clock", "unknown_control", "raw_alarm"),
    [
        (P1, "e780017e0a1b061e00d0", "e6fe161000000000f5", "ed8003061e8211072d841300"),
        (P2, "07041a0b1b05061e00", "05020000001000", "a50c00008205061e0001"),
    ],
)
def test_receiver_gates_writes_and_rejects_altered_commands(
    variant: str, clock: str, unknown_control: str, raw_alarm: str,
) -> None:
    # The label disagrees with the route. The explicit variant owns the wire.
    recipe = build(Route(FAMILY, variant, P2 if variant == P1 else P1, {}, {}))
    assert recipe is not None
    bed = recipe.bed
    writer, notifier = GATT[variant]
    notifications: list[tuple[str, bytes]] = []

    def write(frame: str, at_ms: int = 0, target: str = writer) -> None:
        assert bed.respond("write", target, bytes.fromhex(frame), at_ms, notify) == b""

    def notify(uuid: str, data: bytes) -> None:
        notifications.append((uuid, data))

    with pytest.raises(ValueError, match="unexpected MeiseMobell write"):
        write(clock)
    bed.respond("subscribe", notifier, b"", 0, notify)
    with pytest.raises(ValueError, match="before startup clock"):
        write(START_UP[variant])
    write(clock)
    with pytest.raises(ValueError, match="unexpected MeiseMobell write"):
        write(STOP[variant], target=notifier)
    with pytest.raises(ValueError, match="unexpected MeiseMobell gesture"):
        write(unknown_control)  # Valid envelope and checksum, but a dormant control.
    write(START_UP[variant])
    with pytest.raises(ValueError, match="cadence"):
        write(START_UP[variant], 299)
    write(START_UP[variant], 300)
    with pytest.raises(ValueError, match="ended without STOP"):
        bed.respond("before", "-", b"", 350, notify)
    write(STOP[variant], 350)
    bed.respond("before", "-", b"", 450, notify)
    assert notifications == []
    write(QUERY[variant][0], 450)
    assert notifications == [(notifier, bytes.fromhex(raw_alarm))]


@pytest.mark.parametrize(("sid", "variant"), [(FAMILY, P1), (f"{FAMILY}:{P2}", P2)])
@pytest.mark.parametrize("index", [0, 1])
def test_snapshot_clocks_alarms_and_renewed_release(sid: str, variant: str, index: int) -> None:
    fixture = wire_store.load(family=FAMILY)
    case = fixture["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model"
    assert info["setup"]["protocol_variant"] == variant
    assert info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps")
    timeline = wire_contract.timeline(case, fixture["chars"], index)
    writer, notifier = GATT[variant]
    grouped: dict[str, list[wire_contract.Operation]] = {}
    for op in timeline.operations:
        grouped.setdefault(op.command, []).append(op)
        if op.kind == "notify":
            assert (op.command, op.characteristic, op.at_ms) == ("connect", notifier, 0)
        else:
            assert (op.characteristic, op.kind) == (writer, False)
    subscribe, clock_at_connect = grouped["connect"]
    assert subscribe.kind == "notify"
    for op in (clock_at_connect, *grouped["sync_clock"]):
        instant = fixture["capture"]["instants"][index]
        utc = datetime.fromisoformat(instant["utc"]).replace(tzinfo=UTC)
        now = (utc + timedelta(milliseconds=op.at_ms)).astimezone(ZoneInfo(instant["zone"]))
        if variant == P1:
            body = bytes((0xE7, 0x80, 1, now.year - 1900, now.month - 1, now.day,
                          now.hour, now.minute, now.second))
            assert op.payload == body + bytes(((255 - sum(body)) % 256,))
        else:
            assert op.payload == bytes((7, 4, now.year - 2000, now.month, now.day,
                                        now.isoweekday(), now.hour, now.minute, now.second))

    week = ("20", "10")[index]  # Friday UTC, Thursday in Kathmandu.
    paired_alarm = ("ed8003072d2010061e83130000000071", "ed8003072d1010061e83130000000081")[index]
    for action, p1, p2, readback in (
        ("slot_2", "ed800300000000061e831300000000d5", "07068306061e000100", (2, "06:30", True)),
        ("slot_1", paired_alarm, f"0705{week}04072d000100", (1, "07:45", True)),
        ("disable_slot_1", "ed800300000000061e831300000000d5", "070500000000000000", (1, "00:00", False)),
    ):
        ops = grouped[f"set_alarm:{action}"]
        assert [op.payload.hex() for op in ops] == [p1 if variant == P1 else p2, *QUERY[variant]]
        # The controller waits after the 7 ms simulated GATT write completes.
        assert [op.at_ms - ops[0].at_ms for op in ops] == ([0, 357, 707] if variant == P1 else [0, 107, 114])
        slot, alarm_time, enabled = readback
        prefix = f"meisemobell_alarm_{slot}"
        reported = [
            (key, value) for _, event, kind, key, value in timeline.published
            if kind == "state" and event
            and timeline.operations[timeline.device[event - 1][1] - 1] in ops[1:]
        ]
        assert (prefix, alarm_time) in reported
        assert (f"{prefix}_enabled", enabled) in reported
        assert (f"{prefix}_source", "reported") in reported
        assert ("meisemobell_alarm_2", "06:30") in reported
        assert ("meisemobell_alarm_2_enabled", True) in reported

    for end, ms, stop_offsets in (("expire", 2000, [2000, 2100]), ("stop", 1375, [1375, 1475, 1482, 1582])):
        label = f"lease:{end}"
        ops = grouped[label]
        row = case["commands"][label]
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream", 1300, 700,
        )
        assert row["ended_ms"] == ms
        held = [(offset, START_DOWN[variant]) for offset in range(0, ms, 300)]
        assert row["before_release"] == len(held)
        assert [(op.at_ms - ops[0].at_ms, op.payload.hex()) for op in ops] == held + [
            (offset, STOP[variant]) for offset in stop_offsets
        ]

    reset = grouped["button:meisemobell_reset_memories"]
    assert [(op.at_ms - reset[0].at_ms, op.payload.hex()) for op in reset] == [
        (offset, RESET[variant]) for offset in range(0, 6200, 200)
    ]
    for label in ("probe:alarm_slot_3", "probe:alarm_wake_lounge"):
        row = case["commands"][label]
        assert row["error"] == "ServiceValidationError" and row["intended"]
        assert label not in grouped
