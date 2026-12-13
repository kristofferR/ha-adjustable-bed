"""Pin the Minamoto Bed 1.1.4 (40) alarm follow-up and scoped parser recheck."""

from collections import defaultdict
from pathlib import Path

import pytest

from custom_components.adjustable_bed.profiles.minamoto import alarm_reports
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.minamoto import build
from scripts.wire_contract import Operation, read_json, timeline
from scripts.wire_inputs import effective_layout, load_inputs

_SCENARIOS = ("minamoto", "minamoto:p2")
_ALARM_COMMANDS = (
    "alarm:set_1", "alarm:set_2", "alarm:disable_1", "alarm:enable_saved_1",
    "alarm:disable_2", "alarm:enable_saved_2", "alarm:set_once_1",
)
_P1_BOTH = "ed8003062dbe111505c113000000009f"
_P1_ALARMS = (
    "ed8003062dbe1116050013000000005f", _P1_BOTH,
    "ed8003062d00001505c113000000006e", _P1_BOTH,
    "ed8003062dbe11150500000000000073", _P1_BOTH,
)
_P2_FIRST = "0705be05062d000101"
_P2_SECOND = "0707c1061505000101"
_P2_ALARMS = (
    _P2_FIRST, _P2_SECOND, "070500000000000000", _P2_FIRST,
    "070700000000000000", _P2_SECOND,
)


@pytest.mark.parametrize("sid", _SCENARIOS)
@pytest.mark.parametrize("instant", (0, 1))
def test_both_instants_write_clock_alarms_and_release(sid: str, instant: int) -> None:
    fixture = read_json(Path(__file__).parent / "fixtures/wire_snapshot/minamoto.json")
    case = fixture["scenarios"][sid]
    info = case["info"]
    commands = case["commands"] | (info["second"]["commands"] if instant else {})
    stream = timeline(case, fixture["chars"], instant)
    assert info["receiver"] == "model"
    assert info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps")
    regular = sid == "minamoto"
    if regular:
        writer = "0000ffe9-0000-1000-8000-00805f9b34fb"
        notify = "0000ffe4-0000-1000-8000-00805f9b34fb"
        clock = ("e780017e000203041af6", "e780017e0610021411dc")[instant]
        move, stop = "e6fe16010000000004", "e6fe16000000000005"
        queries = ("e180039b",)
        once = ("ed8003030440111505c1130000000049", "ed8003030410111505c1130000000079")[instant]
        settings = (*_P1_ALARMS, once)
    else:
        writer = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
        notify = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
        clock = ("07041a01020503041a", "07041a071004021411")[instant]
        move, stop = "05020000000100", "05020000000000"
        queries = ("00c0", "00d0")
        once = ("070540050304000101", "070510050304000101")[instant]
        settings = (*_P2_ALARMS, once)

    writes: dict[str, list[Operation]] = defaultdict(list)
    for op in stream.operations:
        if type(op.kind) is bool:
            assert op.characteristic == writer and op.kind is regular
            writes[op.command].append(op)
    assert [op.payload.hex() for op in writes["sync_clock"]] == [clock]

    for slot in (1, 2):
        name = f"button:minamoto_enable_alarm_{slot}"
        failed = commands[name]
        assert failed["step"] < commands[f"alarm:set_{slot}"]["step"]
        assert failed["error"] == "ServiceValidationError" and failed["intended"]
        assert failed["detail"] == (
            f"Home Assistant has no saved schedule for alarm slot {slot}. "
            "Set its time and wake position first."
        )
        assert name not in writes

    for name, ended, count, releases in (
        ("lease:expire", 2000, 7, (2100, 2400)),
        ("lease:stop", 1375, 5, (1475, 1775, 1882, 2182)),
    ):
        row = commands[name]
        assert row["call"]["mode"] == "stream"
        assert (row["status"], row["ended_ms"], row["before_release"]) == ("ok", ended, count)
        assert [(op.at_ms - row["at_ms"], op.payload.hex()) for op in writes[name]] == [
            *((offset, move) for offset in range(0, 300 * count, 300)),
            *((offset, stop) for offset in releases),
        ]

    reports = {}
    for index, (reply, publication) in enumerate(zip(stream.device, stream.published, strict=True), 1):
        at, trigger, kind, uuid, payload, subscription = reply
        queried = stream.operations[trigger - 1]
        assert (kind, uuid, subscription, at - queried.at_ms) == ("notify", notify, 0, 7)
        assert queried.payload.hex() in queries
        if not regular:
            expected = ("a50c0e", 10) if queried.payload.hex() == "00c0" else ("a50d0e", 15)
            assert (payload[:6], len(payload) // 2) == expected
        assert publication[:4] == [at, index, "diagnostic", "alarm_reports"]
        reports[queried.command] = publication[4]

    for name, payload in zip(_ALARM_COMMANDS, settings, strict=True):
        assert commands[name]["status"] == "ok"
        ops = writes[name]
        assert [op.payload.hex() for op in ops] == [*queries, payload, *queries]
        # The readback query starts 300 ms after the mutation write settles.
        assert ops[len(queries) + 1].at_ms - ops[len(queries)].at_ms == 307
        if len(queries) == 2:
            assert ops[1].at_ms - ops[0].at_ms == ops[4].at_ms - ops[3].at_ms == 307
    for slot in (1, 2):
        disabled = reports[f"alarm:disable_{slot}"]
        assert not disabled[slot - 1]["enabled"] and disabled[2 - slot]["enabled"]
        assert reports[f"alarm:enable_saved_{slot}"] == reports["alarm:set_2"]
    assert reports["alarm:set_2"] == [
        {"slot": 1, "enabled": True, "hour": 6, "minute": 45, "weekdays": 0xBE, "mode": 0x11 if regular else 5},
        {"slot": 2, "enabled": True, "hour": 21, "minute": 5, "weekdays": 0xC1, "mode": 0x13 if regular else 6},
    ]
    assert reports["alarm:set_once_1"][0]["weekdays"] == (0x40, 0x10)[instant]


@pytest.fixture(params=_SCENARIOS)
def receiver(request: pytest.FixtureRequest) -> tuple[str, Bed]:
    inputs = load_inputs("minamoto")
    scenario = inputs.scenarios[request.param]
    layout = effective_layout(scenario, inputs.layouts[scenario.layout_id or scenario.id])
    variant = scenario.protocol_variant
    assert variant is not None
    recipe = build(Route(scenario.bed_type, variant, "different-label", layout, scenario.entry_data))
    assert recipe is not None
    return variant, recipe.bed


def test_source_alarm_literals_and_altered_write(receiver: tuple[str, Bed]) -> None:
    variant, bed = receiver
    writer, notify = (
        ("0000ffe9-0000-1000-8000-00805f9b34fb", "0000ffe4-0000-1000-8000-00805f9b34fb")
        if variant == "p1"
        else ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")
    )
    replies: list[str] = []

    def receive(uuid: str, frame: bytes) -> None:
        assert uuid == notify
        replies.append(frame.hex())

    bed.respond("subscribe", notify, b"", 0, receive)
    if variant == "p1":
        # Scoped recheck V40/V41 carry the disabled neighbor's time and mode.
        query = "e180039b"
        first, altered, second = (
            "ed8003072dbe1116050013000000005e",
            "ed8003072dbe1116050013000000005f",  # Invalid one's-complement checksum.
            "ed8003072d001116050000000000002f",
        )
        error = "invalid Minamoto P1 checksum"
        expected = ("ed8003072dbe1116050013", "ed8003072d001116050000")
    else:
        # The follow-up's independent 22:37 slot-2 case uses 07, not 06.
        query = "00d0"
        first, altered, second = "0707c0061625000101", "0706c0061625000101", "070700000000000000"
        error = "unexpected Minamoto p2 write"
        expected = ("a50d0e00c006162500010000000000", "a50d0e000000000000000000000000")

    for at, payload in ((7, first), (307, query)):
        bed.respond("write", writer, bytes.fromhex(payload), at, receive)
    assert replies == [expected[0]]
    with pytest.raises(ValueError, match=error):
        bed.respond("write", writer, bytes.fromhex(altered), 314, receive)
    for at, payload in ((321, query), (328, second), (628, query)):
        bed.respond("write", writer, bytes.fromhex(payload), at, receive)
    assert replies == [expected[0], *expected]


@pytest.mark.parametrize("opcode", (0x0C, 0x0D))
def test_corrected_p2_report_requires_marker_at_either_length(opcode: int) -> None:
    frame = bytes((0xA5, opcode, 0x0E)) + bytes.fromhex("00 c0 06 16 25 00 01")
    first, = alarm_reports("p2", frame)
    assert (first.slot, first.hour, first.minute, first.enabled) == (opcode - 0x0B, 22, 37, True)
    assert alarm_reports("p2", frame + bytes(5)) == (first,)
    assert not alarm_reports("p2", frame[:2] + b"\0" + frame[3:])
