"""Pin the two-way Auping replay to the frames of Auping Connect 2.4.4."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from tests.auping_vectors import LAYOUTS

_TAIL = "-7570-696e-6743-6f6e6e656374"
LEFT, RIGHT = "43323141", "43323241"
STOP = "00" * 8
MOTION = {
    "head_up": "6400000064000000", "head_down": "0000000064000000",
    "back_up": "0064000000640000", "back_down": "0000000000640000",
    "legs_up": "0000640000006400", "legs_down": "0000000000006400",
    "all_motors_up": "6464646464646464", "all_motors_down": "0000000064646464",
}
SNAPSHOT = wire_store.load(family="auping")
BEDS = wire_contract.read_json(wire_inputs.INPUT_DIR / "auping.json")["scenarios"]


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_layout(sid: str, instant: int) -> None:
    case = SNAPSHOT["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    two_sided, motors = LAYOUTS[tuple(BEDS[sid]["receiver_options"]["bed"])]
    axes = {1: ("back",), 2: ("back", "legs"), 3: ("head", "back", "legs")}[motors]
    commands = case["commands"]
    if instant:
        commands = {**commands, **info["second"]["commands"]}
    timeline = wire_contract.timeline(case, SNAPSHOT["chars"], instant)
    writes: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    for op in timeline.operations:
        assert op.characteristic.endswith(_TAIL)
        if op.kind == "read":
            assert (op.characteristic[:8], op.at_ms) == ("43303041", commands[op.command]["at_ms"])
            continue
        # Every write waits for the bed's response. Nothing subscribes.
        assert op.kind is True
        writes[op.command].append(
            (op.at_ms - commands[op.command]["at_ms"], op.characteristic[:8], op.payload.hex())
        )
    assert "connect" not in writes and "reconnect:fault:link_loss" not in writes

    sides = (LEFT, RIGHT) if two_sided else (LEFT,)

    def burst(frame: str, at_ms: int = 0, chars: tuple[str, ...] = sides) -> list[tuple[int, str, str]]:
        # A virtual GATT write takes 7 ms.
        return [(at_ms + 7 * i, char, frame) for i, char in enumerate(chars)]

    assert {key for key in commands if key.startswith("cover:")} == {
        f"cover:{axis}_{action}" for axis in (*axes, "all_motors") for action in ("open", "close", "stop")
    }
    for axis in (*axes, "all_motors"):
        for direction in ("up", "down"):
            frame = MOTION[f"{axis}_{direction}"]
            assert writes[f"hold_{axis}_{direction}"] == burst(frame) + burst(STOP, 1000)
    # A renewed hold still writes once.
    assert writes["lease:expire"] == burst(MOTION["back_up"]) + burst(STOP, 2000)
    after = 7 * len(sides)
    assert writes["lease:stop"] == (
        burst(MOTION["back_up"]) + burst(STOP, 1375) + burst(STOP, 1375 + after)
    )
    assert writes["fault:link_loss"] == burst(MOTION["back_up"])

    for slot in (1, 2, 3):
        number = slot - 1 + (4 if two_sided else 0)
        assert writes[f"memory_recall_{slot}"] == burst(f"8{number}" * 4 + "64" * 4)
        assert writes[f"memory_program_{slot}"] == burst(
            f"0{number}", chars=("43323341", "43323441")[: len(sides)]
        )
    assert writes["preset_anti_snore"] == burst("00f0000000640000")
    assert writes["button:auping_anti_snore_nudge"] == burst("00f10000001e0000")
    assert writes["switch:auping_anti_snore_lift=on"] == burst("00f20000001e0000")
    assert writes["switch:auping_anti_snore_lift=off"] == burst("00f30000001e0000")

    # Friday 03:04 in UTC, then Thursday 02:19 in Kathmandu (UTC+5:45). Both alarms are later that day,
    # except 00:30, which is the next day's.
    seconds = {
        "alarm:morning": (4 * 86400 + 7 * 3600, 3 * 86400 + 7 * 3600 - 20700),
        "alarm:after_midnight": (5 * 86400 + 1800, 4 * 86400 + 1800 - 20700),
        "alarm:late": (4 * 86400 + 23 * 3600 + 1800, 3 * 86400 + 23 * 3600 + 1800 - 20700),
    }
    off = "00" * 5

    def alarm(left: str, right: str) -> list[tuple[int, str, str]]:
        return [(0, "43343141", left), (7, "43343241", right)]

    for name, instants in seconds.items():
        frame = instants[instant].to_bytes(4, "little").hex() + "01"
        assert writes[name] == alarm(frame, frame if two_sided else off)
    assert writes["alarm:off"] == alarm(off, off)

    if not two_sided:
        assert not any(name.startswith(("left:", "right:")) for name in commands)
        return
    frame = seconds["alarm:morning"][instant].to_bytes(4, "little").hex() + "01"
    for side, char in (("left", LEFT), ("right", RIGHT)):
        one = (char,)
        assert writes[f"{side}:back_up"] == burst(MOTION["back_up"], 0, one) + burst(STOP, 500, one)
        assert writes[f"{side}:all_down"] == (
            burst(MOTION["all_motors_down"], 0, one) + burst(STOP, 500, one)
        )
        assert writes[f"{side}:recall"] == burst("80" * 4 + "64" * 4, 0, one)
        assert writes[f"{side}:save"] == [(0, "43323341" if side == "left" else "43323441", "00")]
        assert writes[f"{side}:lift"] == burst("00f20000001e0000", 0, one)
        assert writes[f"{side}:lower"] == burst("00f30000001e0000", 0, one)
        assert writes[f"{side}:stop"] == burst(STOP, 0, one)
        assert writes[f"{side}:alarm"] == alarm(*((frame, off) if side == "left" else (off, frame)))
