"""A136 signed wire vectors and synthetic probes of the app's callback rules."""

from collections import defaultdict
from pathlib import Path

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.qms_trimix import TrimixReceiver, build
from scripts.wire_contract import Operation, read_json, timeline
from scripts.wire_inputs import case

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/qms_trimix.json"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_STOP = "ffffffff0500000000d700"
_BACK_DOWN = "ffffffff0500000004d6c3"
_LAYOUTS = {
    1: {"back", "waist", "back_and_leg", "legs"},
    2: {"back", "waist", "head", "legs"},
    4: {"back", "hip", "head", "legs"},
    5: {"back", "hip", "head", "legs"},
    6: {"back"},
    7: {"back", "legs"},
    8: {"back", "rise_and_fall"},
}
_AXES = {
    "back": "039701 04d6c3",
    "waist": "0d16c5 0e56c4",
    "back_and_leg": "2b971f 2cd6dd",
    "head": "0116c0 0256c1",
    "hip": "0d16c5 0e56c4",
    "legs": "065702 0796c2",
    "rise_and_fall": "065702 0796c2",
}
_QUERY_GROUPS = {
    1: "1600097ec2 1f0009aec0 2800091f0e 310009cec9 3a0009bf0b",
    6: "1400035f05 1c0003dec7 2400035f0a 2c0003dec8 3a0009bf0b",
    7: "1800039f06 2000031ecb 2800039f09 3000031f0e 3800039ecc",
}


@pytest.mark.parametrize("instant", (0, 1))
def test_all_seven_trimix_routes(instant: int) -> None:
    data = read_json(_SNAPSHOT)
    kinds = set()
    for scenario in data["scenarios"].values():
        info = scenario["info"]
        kind = int(info["setup"]["protocol_variant"].split("_")[-1])
        kinds.add(kind)
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == []  # A136 N1
        run = timeline(scenario, data["chars"], instant)
        rows = {
            **scenario["commands"],
            **(info["second"]["commands"] if instant else {}),
        }
        ops: dict[str, list[Operation]] = defaultdict(list)
        for op in run.operations:
            assert op.characteristic == _FFE1
            assert op.kind is True or op.kind in {"notify", "unnotify", "read"}
            ops[op.command].append(op)

        sent = {
            name: [op.payload.hex() for op in operations if op.kind is True]
            for name, operations in ops.items()
        }

        group = 6 if kind in (6, 8) else 7 if kind == 7 else 1
        connect = ops["connect"]
        assert [op.kind for op in connect[:2]] == ["notify", "read"]
        assert [op.at_ms for op in connect] == [0, 200, 2000, 2207, 2414, 2621, 2828]
        assert sent["connect"] == [
            "ffffffff0300" + suffix for suffix in _QUERY_GROUPS[group].split()
        ]
        assert {
            name[6:-5] for name in rows if name.startswith("cover:") and name.endswith("_open")
        } == _LAYOUTS[kind]
        for axis in _LAYOUTS[kind]:
            up, down = _AXES[axis].split()
            assert sent[f"cover:{axis}_open"] == ["ffffffff05000000" + up, _STOP]
            assert sent[f"cover:{axis}_close"] == ["ffffffff05000000" + down, _STOP]
            assert sent[f"cover:{axis}_stop"] == [_STOP]

        rejected = {"feet_up", "feet_down", "memory_recall_1", "memory:recall_cleared_m2"}
        if kind not in (2, 4, 5):
            rejected.update(("head_up", "head_down"))
        if kind in (6, 8):
            rejected.update(("legs_up", "legs_down", "preset_anti_snore"))
        assert {name for name, row in rows.items() if row.get("intended")} == rejected
        assert all(rows[name]["status"] == "error" and not ops[name] for name in rejected)
        assert rows["memory_recall_1"]["error"] == "ServiceValidationError"
        assert (
            rows["memory:recall_cleared_m2"]["detail"]
            == "Save this memory position before recalling it"
        )
        assert sent["memory_program_1"] == ["ffffffff050000a00a2f07"]
        assert sent["button:qms_trimix_clear_m1"] == ["ffffffff050000af0a2af7"]
        assert sent["memory_recall_2"] == ["ffffffff050000b10be297"]
        assert sent["button:qms_trimix_clear_m2"] == ["ffffffff050000bf0be6f7"]
        assert sent["preset_flat"] == [
            "ffffffff050000f10fd294" if kind in (6, 8) else "ffffffff0500000008d6c6"
        ]
        for action, allowed, frame in (
            ("lumbar", (6, 8), "ffffffff050000002e571c"),
            ("music", (4, 5), "ffffffff0500000028d71e"),
            ("leg_relax", (4, 5), "ffffffff050000002916de"),
            ("circulation_back_and_leg", (1,), "ffffffff05000500e8c74f"),
            ("circulation_waist", (1, 2), "ffffffff05000500e6468b"),
            ("circulation_hip", (4, 5), "ffffffff05000500e6468b"),
        ):
            assert sent.get(f"button:qms_trimix_{action}", []) == (
                [frame] if kind in allowed else []
            )

        for end, offset in (("expire", 2000), ("stop", 1375)):
            name = f"lease:{end}"
            row = rows[name]
            assert row["call"]["renew_after_ms"] == 750
            assert row["before_release"] == 1 and row["ended_ms"] == offset
            # The snapshot helper issues a direct stop_all after the hold's cleanup.
            # The coordinator can de-duplicate STOP using the preempted context.
            assert sent[name] == [_BACK_DOWN, _STOP] + ([_STOP] if end == "stop" else [])
            assert [op.at_ms - row["at_ms"] for op in ops[name]] == (
                [0, offset, offset + 7] if end == "stop" else [0, offset]
            )
        assert sent["timer:massage_off"] == ["ffffffff050000001cd6c9"]
        assert [op.kind for op in ops["session:unsubscribe"]] == ["unnotify"]
        assert not any(op.payload.hex() == "ffffffff0500000000d814" for op in run.operations)
    assert kinds == set(_LAYOUTS)


@pytest.mark.parametrize("instant", (0, 1))
def test_callback_provenance_and_open_foot_bar_discrepancy(instant: int) -> None:
    data = read_json(_SNAPSHOT)
    for scenario in data["scenarios"].values():
        variant = scenario["info"]["setup"]["protocol_variant"]
        kind = int(variant.split("_")[-1])
        run = timeline(scenario, data["chars"], instant)
        assert not any(row[2] == "position" for row in run.published)
        assert run.device[:2] == [
            [0, 1, "notify", _FFE1, "ffffffff050000a00a2f07", 0],
            [200, 2, "value", _FFE1, "ffffffff050000af0a2af7"],
        ]
        assert {event[1] for event in run.device} == {1, 2}

        published: dict[int, dict[str, object]] = defaultdict(dict)
        for at, ordinal, _, key, value in run.published:
            if at <= 200:
                published[ordinal][key] = value

        assert published[1]["qms_trimix_state_source"] == "notification"
        assert published[1]["qms_trimix_m1_saved"] is True
        assert published[2]["qms_trimix_state_source"] == "read"
        assert published[2]["qms_trimix_m1_saved"] is False
        assert published[2]["qms_trimix_m5_saved"] is False
        if kind in (1, 2, 4, 5):
            assert [event[4] for event in run.device[2:6]] == [
                "ffffffff03002800091f0e",
                "000a",
                "ffffffff03001f00091f0e",
                "000a",
            ]
            assert published[4]["memory_parser_n"] == 10
            assert published[4]["qms_trimix_m1_saved"] is False
            assert published[5]["memory_parser_n"] == 12
            assert published[6]["qms_trimix_m1_saved"] is True
        else:
            assert run.device[2][4] == (
                "ffffffff03002800039f09" if kind == 7 else "ffffffff03002400035f0a"
            )
            assert published[3]["memory_parser_n"] == (2 if kind == 7 else 1)
            assert published[4]["qms_trimix_m1_saved"] is True

        count = len(run.device)
        assert [event[4] for event in run.device[-3:]] == ["011f", "0221", "0325"]
        assert published[count - 2]["qms_trimix_head_bar"] == 40
        # A136 HHAnMoFragment.displayData maps 02 21 to foot_fg at 20%.
        # Preserve the observable integration discrepancy until its parser is fixed.
        observed = published[count - 1]
        assert observed["qms_trimix_head_bar"] == 20
        assert observed.keys().isdisjoint({"qms_trimix_leg_bar", "qms_trimix_foot_bar"})
        assert published[count]["qms_trimix_wave_bar"] == 30


def test_receiver_checks_query_order_layout_and_memory_gate() -> None:
    scenario, layout = case("qms_trimix:qms_trimix_6")
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "label", layout, scenario.entry_data
    )
    recipe = build(route)
    assert recipe is not None and isinstance(recipe.bed, TrimixReceiver)
    bed = recipe.bed
    feedback: list[tuple[str, bytes]] = []

    def notify(uuid: str, frame: bytes) -> None:
        feedback.append((uuid, frame))

    def write(frame: str, at: int) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), at, notify)

    assert bed.respond("subscribe", _FFE1, b"", 0, notify) == b""
    assert bed.respond("read", _FFE1, b"", 200, notify) == b""
    with pytest.raises(ValueError, match="invalid Trimix query 1"):
        write("ffffffff03001600097ec2", 2007)  # Standard query on KQ
    for i, suffix in enumerate(_QUERY_GROUPS[6].split()):
        write("ffffffff0300" + suffix, 2007 + i * 207)
    assert not feedback
    with pytest.raises(ValueError, match="TYPE 6 does not have write"):
        write("ffffffff05000000065702", 3000)  # Legs/Rise and Fall unavailable on KQ

    write(_BACK_DOWN, 3100)
    write("ffffffff0500000000d814", 3200)  # Signed trim/massage tap, not the release
    with pytest.raises(ValueError, match="left a Trimix gesture"):
        bed.respond("before", "-", b"", 3300, notify)
    with pytest.raises(ValueError, match="requires release"):
        write("ffffffff0500000000d701", 3400)
    write(_STOP, 3500)
    bed.respond("before", "-", b"", 3500, notify)

    write("ffffffff050000b00be307", 3600)
    write("ffffffff050000b10be297", 3700)
    write("ffffffff050000bf0be6f7", 3800)
    with pytest.raises(ValueError, match="M2 recall without a saved position"):
        write("ffffffff050000b10be297", 3900)

    write("ffffffff0500000017970e", 4000)  # 20-minute massage timer
    assert bed.massage_timer == 20
    write("ffffffff0500000012570d", 4100)  # Foot step
    assert bed.massage_steps == [0, 1, 0]
    write("ffffffff050000001cd6c9", 4200)
    assert bed.massage_timer == 0
    write("ffffffff050000001a56cb", 4300)
    assert bed.light_minutes == 480
