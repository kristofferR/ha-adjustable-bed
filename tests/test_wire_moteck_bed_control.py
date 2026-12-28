"""Pin the two-way Moteck replay to the frozen frames of Moteck Bed Control 1.0.1."""

from collections import defaultdict

import pytest

from custom_components.adjustable_bed.codec import moteck_bed_control as codec
from scripts import wire_contract, wire_store
from tests import moteck_bed_control_vectors as v

SNAPSHOT = wire_store.load(family="moteck_bed_control")
WRITE_MS = 7  # A virtual write. The next frame follows it.


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_remote(sid: str, instant: int) -> None:
    case = SNAPSHOT["scenarios"][sid]
    remote = case["info"]["setup"]["entry_data"]["product_type"]
    wire_store.require_full(case)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in wire_contract.timeline(case, SNAPSHOT["chars"], instant).operations:
        if op.kind == "notify":
            assert op.characteristic == codec.NOTIFY and op.command in (
                "connect", "reconnect:fault:link_loss"
            )
            continue
        assert op.kind is False and op.characteristic == codec.WRITE
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    def once(*frames: str) -> list[tuple[int, str]]:
        return [(WRITE_MS * index, frame) for index, frame in enumerate(frames)]

    def stops(at_ms: int, side: int = 1) -> list[tuple[int, str]]:
        return [(at_ms + 100 * index, v.STOP[side - 1]) for index in range(3)]

    def held(frame: str, duration_ms: int, side: int = 1) -> list[tuple[int, str]]:
        """The first frame follows the touch by 100 ms, and STOP goes out three times."""
        moves = [(at_ms, frame) for at_ms in range(100, duration_ms, 100)]
        return [*moves, *stops(duration_ms, side)]

    # Subscribe, wait a second, finish setup. Never again on a later connection.
    assert writes["connect"] == [(1000, v.SETUP)]
    assert "reconnect:fault:link_loss" not in writes

    for motor, frames in v.MOTORS[remote].items():
        for way, frame in zip(("up", "down"), frames, strict=True):
            assert writes[f"hold_{motor}_{way}"] == held(frame, 1000), motor
    head = v.MOTORS[remote]["head"][0]
    assert writes["lease:expire"] == held(head, 2000)
    assert writes["lease:stop"][:13] == [(100 * n, head) for n in range(1, 14)]
    # Without a side, a pressed Stop is for both sides of T1. A hold's own release is not.
    separate = sid.endswith(":t1")
    stop = [*(v.STOP if separate else v.STOP[:1])] * 3
    assert [frame for _, frame in writes["lease:stop"][13:]] == [*[v.STOP[0]] * 3, *stop]
    assert writes["fault:link_loss"] == [(100 * n, head) for n in range(1, 5)]
    assert writes["after_reconnect:move"] == held(v.MOTORS[remote]["head"][1], 1100)
    assert [frame for _, frame in writes["stop_all"]] == stop
    assert [row for row in writes["stop_all"] if row[1] == v.STOP[0]] == stops(0)

    for name, row in (
        ("flat", "preset_flat"), ("zero_g", "preset_zero_g"), ("tv", "preset_tv"),
        ("sleep", "button:moteck_bed_control_sleep"), ("memory_1", "memory_recall_1"),
        ("memory_2", "memory_recall_2"),
    ):
        assert writes[row] == once(v.RECALL[name][0])
    for table, key in ((v.SAVE, "save"), (v.RESET, "reset")):
        for name, frames in table.items():
            own = f"button:program_{name}" if key == "save" and name.startswith("memory") else (
                f"button:moteck_bed_control_{key}_{name}"
            )
            assert writes[own] == once(frames[0])
    # A motor key goes before STOP only while a position may still run.
    legs, recall = v.MOTORS[remote]["legs"][0], v.RECALL["tv"][0]
    # The routines before these rows also moved Bed 2 of T1, and no motor key followed there.
    second = [v.MOTORS_BED_2["head"][0]] if separate else []
    after = writes["stop:after_position"]
    assert [f for _, f in after] == [recall, head, *second, *stop]
    assert after[:2] == once(recall, head)
    # The STOP rounds are 100 ms apart, from the first.
    first = after[2 + len(second)][0]
    assert [at for at, f in after if f == v.STOP[0]] == [first, first + 100, first + 200]
    assert [f for _, f in writes["stop:after_routine"]] == ["b0085002ffff0008", head, *second, *stop]
    ended = [recall, *[legs] * 10, *[v.STOP[0]] * 3, *second, *stop]
    assert [f for _, f in writes["stop:after_motor"]] == ended
    assert [f for _, f in writes["stop:after_save"]] == [v.SAVE["memory_2"][0], *second, *stop]

    assert writes["lights_toggle"] == once(v.LIGHT[0])
    for position, massage, level, minutes, light, frame in v.ROUTINES:
        if position is not None:
            row = position
        elif massage == "off":
            row = "massage_off"
        elif massage != "none":
            row = f"{massage}_{level}_{minutes}"
        else:
            row = {"off": "off", "on": "light_on", "toggle": "light_toggle"}[light]
        assert writes[f"routine:{row}"] == once(frame), row
    assert writes["lights_on"] == once("b00850ffffff0106")
    assert writes["lights_off"] == once("b00850ffffff0005")

    up, down = (v.STEPS_T1[key][0] for key in ("all_up", "all_down")) if remote == "t1" else (
        v.STEPS[key] for key in ("head_up", "head_down")
    )
    for minutes in (10, 20, 30):
        time, wave = v.TIME[minutes][0], v.WAVE[str(minutes // 10)][0]
        # The time goes out first, and only while no massage runs.
        assert writes[f"massage:{minutes}_step"] == [(0, time), (100, up)]
        assert writes[f"massage:{minutes}_running"] == once(up)
        assert writes[f"massage:{minutes}_down"] == once(down)
        assert writes[f"massage:{minutes}_off"] == once(v.MASSAGE_OFF[0])
        assert writes[f"massage:{minutes}_wave"] == once(time, wave)

    if remote != "t1":
        return
    in_sync = sid.endswith("_sync")
    for side, numbers in (("left", (1,)), ("right", (2,)), ("both", (1, 2))):
        numbers = (1,) if in_sync else numbers

        def pick(pair: tuple[str, str], numbers: tuple[int, ...] = numbers) -> list[str]:
            return [pair[number - 1] for number in numbers]

        for motor in v.MOTORS["t1"]:
            for index, way in enumerate(("up", "down")):
                pair = v.MOTORS["t1"][motor][index], v.MOTORS_BED_2[motor][index]
                expected = [
                    (at_ms + WRITE_MS * order, frame)
                    for at_ms in range(100, 500, 100) for order, frame in enumerate(pick(pair))
                ] + [
                    (at_ms + WRITE_MS * order, frame)
                    for at_ms in (500, 600, 700) for order, frame in enumerate(pick(v.STOP))
                ]
                assert writes[f"{side}:{motor}_{way}"] == expected
        for row, pair in (
            ("flat", v.RECALL["flat"]), ("zero_g", v.RECALL["zero_g"]), ("tv", v.RECALL["tv"]),
            ("memory_1", v.RECALL["memory_1"]), ("memory_2", v.RECALL["memory_2"]),
            ("save_memory_1", v.SAVE["memory_1"]), ("save_memory_2", v.SAVE["memory_2"]),
            ("light", v.LIGHT), ("massage_up_again", v.STEPS_T1["all_up"]),
            ("massage_down", v.STEPS_T1["all_down"]), ("massage_off", v.MASSAGE_OFF),
        ):
            assert writes[f"{side}:{row}"] == once(*pick(pair)), (side, row)
        times = pick(v.TIME[30])
        started = [f for pair in zip(times, pick(v.STEPS_T1["all_up"]), strict=True) for f in pair]
        assert [f for _, f in writes[f"{side}:massage_up"]] == started
        waves = [f for pair in zip(times, pick(v.WAVE["2"]), strict=True) for f in pair]
        assert writes[f"{side}:wave"] == once(*waves)


def test_a_sync_change_during_a_hold_stops_both_sides() -> None:
    commands = SNAPSHOT["scenarios"]["moteck_bed_control:t1"]["commands"]
    moved = v.MOTORS["t1"]["head"][0], v.MOTORS_BED_2["head"][0]
    for name, held in (("sync_starts", 2), ("sync_ends", 1)):
        writes = [(row[3], row[4]) for row in commands[f"right:{name}"]["writes"]]
        order = [v.STOP[held - 1], v.STOP[2 - held]]
        assert writes == [(moved[held - 1], 14), *((frame, 1) for frame in order * 3)]


def test_the_bed_reports_drive_the_shown_massage() -> None:
    case = SNAPSHOT["scenarios"]["moteck_bed_control:t1"]
    received = {row[4] for row in case["info"]["device"]}
    assert {"b0080f0100", "b0080f0103"} <= {data[:10] for data in received}
    sync = SNAPSHOT["scenarios"]["moteck_bed_control:t1_sync"]["info"]
    assert all(row[4].startswith("b0080f00") for row in sync["device"] if row[4])
    assert any(row[3:] == ["moteck_bed_control_in_sync", True] for row in sync["published"])
