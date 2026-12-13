"""Independent wire examples from the frozen com.cheers.sleep v2.7.0 (40) report."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.cheerssleep import CheersSleep, build

_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"
_P1 = {14, 16, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 57}
_LIGHT = "ee010500020000"
_RELEASE = "ee01050000000000c0"
_STOP = "ee01054000000000c0"
_BURST_TIMES = [0, 107, 214, 321, 428, 535, 542]


def test_receiver_checks_command_bytes_and_applies_press_edges() -> None:
    reports: list[bytes] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _NOTIFY
        reports.append(frame)

    recipe = build(Route("cheerssleep", None, "arbitrary label", {}, {"product_type": "141"}))
    assert recipe is not None and isinstance(recipe.bed, CheersSleep)
    bed = recipe.bed
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)

    def write(hex_frame: str, at: int = 0) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(hex_frame), at, notify)

    write("eeb001aac0")
    assert reports.pop().hex() == "eeb000aa000002030201"  # Report's B0 parser example.
    write("eeb001bbc0")
    assert reports.pop().hex() == "eeb000bb000002030200"
    write("ee010500020000bbc0", 7)
    write("ee010500020000bbc0", 114)
    write("ee010500000000bbc0", 221)
    assert [frame.hex() for frame in reports] == ["eeb000bb000002030201"]
    write("ee020506050000bbc0")  # Report vector P2-save1-right.
    write("ee0205aa000000bbc0")
    write("ee010500010000aac0")
    write("ee010500000000aac0")
    assert bed.recalled is None
    write("ee010500010000bbc0")
    write("ee010500000000bbc0")
    assert bed.recalled == (0xBB, 1)
    with pytest.raises(ValueError, match="Unsupported P2 frame"):
        write("ee010500000400aac0")  # Motor 6 from model 174 does not belong to 141.
    write("ee010500000015aac0")  # Report vector P2-all-three-left.
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 328, notify)
    with pytest.raises(ValueError, match="requires an unscoped P2 release"):
        write("ee010500000000aac0", 328)
    write(_RELEASE, 328)
    bed.respond("before", "-", b"", 335, notify)


def test_p1_counter_rollover_cached_press_and_irregular_right_massage() -> None:
    bed = CheersSleep(52)

    def unexpected_report(uuid: str, frame: bytes) -> None:
        pytest.fail(f"Unexpected report for legacy write: {uuid} {frame.hex()}")

    bed.respond("subscribe", _NOTIFY, b"", 0, unexpected_report)

    def write(frame: str, at: int) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), at, unexpected_report)

    write("0201016400000000", 0)
    write("0201016400000000", 107)  # The app's held-command cache reuses the serial.
    write("0301006400000000", 240)
    write("0401012400000000", 250)  # Frozen right wave intensity vector, command 2401.
    for serial in range(5, 256):
        write(f"{serial:02x}01010000000000", 250 + serial * 7)
    write("0001010000000000", 250 + 256 * 7)
    with pytest.raises(ValueError, match="Unsupported P1 command 0241"):
        write("0101410200000000", 250 + 257 * 7)


@pytest.mark.parametrize("instant", (0, 1))
def test_leases_and_both_clock_instants_for_every_catalog_case(instant: int) -> None:
    fixture = wire_store.load(family="cheerssleep")
    assert len(fixture["scenarios"]) == 37
    for case in fixture["scenarios"].values():
        wire_store.require_full(case)
        info = case["info"]
        model = int(info["setup"]["entry_data"]["product_type"])
        stream = wire_contract.timeline(case, fixture["chars"], instant)
        rows = dict(
            wire_contract.ordered(
                case["commands"],
                info["second"]["commands"] if instant else {},
            )
        )
        writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in stream.operations:
            if op.kind in ("notify", "unnotify"):
                assert op.characteristic == _NOTIFY
            else:
                assert op.kind is True and op.characteristic == _WRITE
                writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

        assert not info["time_controls"]
        assert all(row[2] != "position" for row in stream.published)
        legacy = model in _P1
        for end, ended in (("expire", 2000), ("stop", 1375)):
            row = rows[f"lease:{end}"]
            assert row["call"]["mode"] == ("latched" if legacy else "stream")
            assert row["call"]["renew_after_ms"] == 750 and row["call"]["duration_ms"] == 1250
            assert row["ended_ms"] == ended
            frames = writes[f"lease:{end}"]
            if legacy:
                if model in (14, 16):
                    press, release = "01100100000000", "01010000000000"
                elif model in (51, 52):
                    press, release = "01016400000000", "01006400000000"
                else:
                    press, release = "01010100000000", "01000100000000"
                serial = int(frames[0][1][:2], 16)
                expected = [(0, press), (ended + 120, release)]
                if end == "stop":
                    expected.append((ended + 127, "01010000000000"))
                assert row["before_release"] == 1
                assert frames == [
                    (at, f"{(serial + i) % 256:02x}{data}") for i, (at, data) in enumerate(expected)
                ]
            else:
                side = "aa" if model in (140, 141, 172) else "00"
                held = [(at, f"ee010500000001{side}c0") for at in range(0, ended, 107)]
                assert row["before_release"] == len(held)
                cleanup = [(ended, _RELEASE)]
                if end == "stop":
                    cleanup.append((ended + 7, f"ee010540000000{side}c0"))
                assert frames == held + cleanup

        if model in (45, 53):
            assert writes["connect"] == [(120, "0107000000000000")]
            assert writes["head_up"] == [(0, "0301010100000000"), (1120, "0401000100000000")]
            state = {key: value for _, _, kind, key, value in stream.published if kind == "state"}
            for side, on_bed, heart, breath in (("left", True, 72, 18), ("right", False, 0, 0)):
                assert state[f"cheerssleep_{side}_on_bed"] is on_bed
                assert state[f"cheerssleep_{side}_heart"] == heart
                assert state[f"cheerssleep_{side}_breath"] == breath
        if legacy or "lights_on" not in rows:
            continue
        side = "aa" if model in (140, 141) else "00"
        for name, enabled in (("lights_toggle", False), ("lights_on", True), ("lights_off", False)):
            assert [frame for _, frame in writes[name]] == [
                f"{_LIGHT}{side}c0",
            ] * 3 + [f"ee010500000000{side}c0"] * 4
            assert (rows[name]["at_ms"] + 7, enabled) in {
                (at, value)
                for at, _, _, key, value in stream.published
                if key == "under_bed_lights_on"
            }

        if model == 135:
            assert writes["preset_flat:interrupted_burst"] == list(
                zip(
                    [0, 107, 214, 260, 267],
                    ["ee01050800000000c0"] * 3 + [_RELEASE, _STOP],
                    strict=True,
                )
            )
            assert writes["memory_recall_2:after_interruption"] == [
                (at, _RELEASE) for at in (0, 107, 214, 221)
            ]
            missing = rows["light:missing_report"]
            assert missing["status"] == "error" and missing["error"] == "ServiceValidationError"
            assert (
                missing["intended"]
                == "The first query after resubscribing received no B0 notification."
            )
            assert writes["light:missing_report"] == [(0, "eeb00100c0")]
            assert writes["light:recover_report"][0] == (0, "eeb00100c0")
            assert writes["light:recover_report"][1] == (7, f"{_LIGHT}00c0")
            assert rows["light:already_on"]["status"] == "no_writes"

        if model == 141:
            initial = {key: value for at, _, _, key, value in stream.published if at == 7}
            assert initial["cheerssleep_head_massage_left"] == 3
            assert initial["cheerssleep_foot_massage_left"] == 2
            assert initial["cheerssleep_massage_mode_left"] == 1
            assert "cheerssleep_massage_mode_right" not in initial
        if model == 153:
            # AS position-page light (byte 8) and RGB-panel light (byte 16) can differ.
            assert stream.device[0][4] == "eed000001122332c000000000000000001"
            for action, value in (("speaker:play", True), ("speaker:pause", False)):
                assert (rows[action]["at_ms"] + 556, value) in {
                    (at, state)
                    for at, _, _, key, state in stream.published
                    if key == "cheerssleep_playing"
                }
        if model in (171, 174):
            neck = "0040" if model == 171 else "0400"
            assert writes["hold_head_up"][0] == (0, f"ee01050000{neck}00c0")
            assert writes["hold_head_up"][-1] == (1000, _RELEASE)
            assert "hold_all_up" not in rows
        if "hold_sonic_switch" in rows:
            if model == 172:
                assert writes["hold_sonic_switch"][-1] == (1000, _RELEASE)
            else:
                assert writes["hold_sonic_switch"][-2:] == [
                    (1000, _RELEASE),
                    (1207, "eed00100c0"),
                ]
        if model == 172:
            assert stream.device[0][4] == "eed000001122332c0132463c2100000001"
            initial = {key: value for at, _, _, key, value in stream.published if at == 7}
            assert initial["cheerssleep_massage_mode_left"] == 1
            assert initial["cheerssleep_massage_mode_right"] == 2
            assert initial["cheerssleep_sonic_level"] == 60
            assert writes["light_level_100"] == list(
                zip(
                    _BURST_TIMES,
                    ["ee02050a64000000c0"] * 3 + ["ee0205aa00000000c0"] * 4,
                    strict=True,
                )
            )
            readback = {
                key: value
                for at, _, _, key, value in stream.published
                if at == rows["light:readback"]["at_ms"] + 7
            }
            assert readback["under_bed_lights_rgb"] == [255, 128, 0]
            assert readback["light_level"] == 100
            volume = [
                value for _, _, _, key, value in stream.published if key == "cheerssleep_volume"
            ]
            assert volume[-1] == 37
