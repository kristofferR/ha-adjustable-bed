"""A136 signed wire vectors and synthetic probes of the app's callback rules."""

import asyncio
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.qms_trimix import TrimixReceiver, build
from scripts.wire_contract import Operation, ordered, read_json, timeline
from scripts.wire_inputs import case
from scripts.wire_snapshot import replay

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
    vectors = read_json(_SNAPSHOT.parent.parent / "qms_trimix_vectors.json")["writes"]
    kinds = set()
    for scenario in data["scenarios"].values():
        info = scenario["info"]
        kind = int(info["setup"]["protocol_variant"].split("_")[-1])
        kinds.add(kind)
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == []  # A136 N1
        run = timeline(scenario, data["chars"], instant)

        rows = dict(ordered(scenario["commands"], info["second"]["commands"] if instant else {}))
        services = [service for service, _ in info["setup"]["gatt"]["services"]]
        count = len(services)
        ops: dict[str, list[Operation]] = defaultdict(list)
        for index, op in enumerate(run.operations, 1):
            assert op.characteristic == _FFE1
            assert op.kind is True or op.kind in {"notify", "unnotify", "read"}
            if count > 1:
                service = info["gatt_services"][str(index)]
                if op.kind is True:
                    assert service == services[-1]
                else:
                    matches = [previous for previous in ops[op.command] if previous.kind == op.kind]
                    order = list(reversed(services)) if op.kind == "unnotify" else services
                    assert service == order[len(matches)]
            ops[op.command].append(op)

        sent = {
            name: [op.payload.hex() for op in operations if op.kind is True]
            for name, operations in ops.items()
        }
        assert {frame for frames in sent.values() for frame in frames} == {
            frame
            for _, _, frame, layouts, _ in vectors
            if kind in layouts and frame != "ffffffff0500000000d814"
        }
        group = 6 if kind in (6, 8) else 7 if kind == 7 else 1
        connect = ops["connect"]
        assert [op.kind for op in connect] == ["notify"] * count + ["read"] * count + [True] * 5
        assert [op.at_ms for op in connect] == [0] * count + [200] * count + [
            2000,
            2207,
            2414,
            2621,
            2828,
        ]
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

            assert sent[name] == [_BACK_DOWN, _STOP]
            assert [op.at_ms - row["at_ms"] for op in ops[name]] == [0, offset]
        assert sent["timer:massage_off"] == ["ffffffff050000001cd6c9"]
        assert [op.kind for op in ops["session:unsubscribe"]] == ["unnotify"] * count
        if count > 1:
            start = rows["fault:link_loss"]["at_ms"]
            assert sent["fault:link_loss"] == ["ffffffff05000000039701"]
            assert [
                start + 100,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ] in run.device
            reconnect = "reconnect:fault:link_loss"
            assert rows[reconnect]["at_ms"] == start + 1007
            assert rows[reconnect]["handles"] == [[258, _FFE1], [260, _FFE1]]
            assert [(o.at_ms - start - 1007, o.kind, o.payload) for o in ops[reconnect]] == [
                (o.at_ms, o.kind, o.payload) for o in connect
            ]
            assert sent["recovered:back_down"] == [_BACK_DOWN, _STOP]
            assert run.device[-1][-1] == 3
    assert kinds == set(_LAYOUTS)


@pytest.mark.parametrize("instant", (0, 1))
def test_receipt_changes_memory_selection_and_each_bar(instant: int) -> None:
    data = read_json(_SNAPSHOT)
    for scenario in data["scenarios"].values():
        info = scenario["info"]
        kind = int(info["setup"]["protocol_variant"][-1])
        count = len(info["setup"]["gatt"]["services"])
        run = timeline(scenario, data["chars"], instant)
        assert not any(row[2] == "position" for row in run.published)
        assert run.device[:count] == [
            [200, count + i + 1, "value", _FFE1, "ffffffff050000af0a2af7"] for i in range(count)
        ]
        assert [200, 1, "state", "qms_trimix_state_source", "read"] in run.published
        query = run.operations[2 * count + 2]
        assert run.device[count] == [
            2421,
            2 * count + 3,
            "notify",
            _FFE1,
            query.payload.hex(),
            count - 1,
        ]
        marker = 1 if kind in (6, 8) else 2 if kind == 7 else 14
        assert [2421, count + 1, "diagnostic", "memory_parser_n", marker] in run.published
        standard = kind in (1, 2, 4, 5)
        assert [2421, count + 1, "state", "qms_trimix_m4_saved", standard] in run.published
        assert [op.payload.hex() for op in run.operations if op.command == "preset_zero_g"] == [
            "ffffffff05000091097a96" if standard else "ffffffff05000000091706"
        ]
        if standard:
            assert [
                op.payload.hex() for op in run.operations if op.command == "memory:factory_zero_g"
            ] == ["ffffffff05000000091706"]

        reports = {
            "011f": ("head", "up", 40),
            "011e": ("head", "down", 20),
            "0221": ("foot", "up", 20),
            "0200": ("foot", "down", 0),
            "0325": ("wave", "up", 30),
            "0324": ("wave", "down", 15),
        }
        seen = []
        for ordinal, event in enumerate(run.device, 1):
            at, trigger, action, uuid, payload, *_ = event
            if action != "notify":
                continue
            op = run.operations[trigger - 1]
            assert (uuid, at) == (_FFE1, op.at_ms + 7)
            assert [
                at,
                ordinal,
                "state",
                "qms_trimix_state_source",
                "notification",
            ] in run.published
            if payload in reports:
                zone, direction, level = reports[payload]
                assert op.command == f"button:qms_trimix_massage_{zone}_{direction}"
                assert [at, ordinal, "state", f"qms_trimix_{zone}_bar", level] in run.published
                seen.append(payload)
            else:
                assert op.payload.hex() == payload
                if payload == "ffffffff05000500e4c74a":
                    assert op.command == "button:qms_trimix_circulation_whole_body"
                    assert [
                        at,
                        ordinal,
                        "state",
                        "qms_trimix_circulation",
                        "whole_body",
                    ] in run.published
                if payload == "ffffffff050000001cd6c9":
                    assert [at, ordinal, "state", "massage_timer", 0] in run.published
                if payload in ("ffffffff050000b00be307", "ffffffff050000bf0be6f7"):
                    saved = payload == "ffffffff050000b00be307"
                    assert [at, ordinal, "state", "qms_trimix_m2_saved", saved] in run.published
        assert seen == list(reports)


def test_replay_rejects_stale_foot_bar() -> None:
    data = read_json(_SNAPSHOT)
    events = data["scenarios"]["qms_trimix"]["info"]["device"]
    down = next(i for i, event in enumerate(events) if event[4] == "0200")
    assert events[down - 1][4] == "0221"
    events[down][4] = events[down - 1][4]
    with asyncio.Runner(debug=False) as runner:
        changes = runner.run(replay(data, ["qms_trimix"], require_full=True))
    assert changes["qms_trimix"].startswith("published")


def test_receiver_checks_query_order_layout_and_memory_gate() -> None:
    scenario, layout = case("qms_trimix:qms_trimix_6")
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "label", layout, scenario.entry_data
    )
    mismatched = {**scenario.entry_data, "qms_trimix_receiver": "00:11:22:33:44:55"}
    assert build(replace(route, entry_data=mismatched)) is None
    properties = {"*": ["read", "notify", "write"], _FFE1: []}
    assert build(replace(route, layout={**layout, "properties": properties})) is None
    recipe = build(route)
    assert recipe is not None and isinstance(recipe.bed, TrimixReceiver)
    bed = recipe.bed
    feedback: list[tuple[str, bytes]] = []

    def notify(uuid: str, frame: bytes) -> None:
        feedback.append((uuid, frame))

    def write(frame: str, at: int) -> None:
        bed.respond("write", _FFE1, bytes.fromhex(frame), at, notify)

    assert bed.respond("subscribe", _FFE1, b"", 0, notify) == b""
    assert bed.respond("read", _FFE1, b"", 200, notify).hex() == "ffffffff050000af0a2af7"
    with pytest.raises(ValueError, match="invalid Trimix query 1"):
        write("ffffffff03001600097ec2", 2007)  # Standard query on KQ
    for i, suffix in enumerate(_QUERY_GROUPS[6].split()):
        write("ffffffff0300" + suffix, 2007 + i * 207)

    assert feedback == [(_FFE1, bytes.fromhex("ffffffff03002400035f0a"))]
    with pytest.raises(ValueError, match="TYPE 6"):
        write("ffffffff05000000065702", 3000)
    with pytest.raises(ValueError, match="TYPE 6"):
        write("ffffffff0500000004d6c2", 3050)  # altered check byte
    write(_BACK_DOWN, 3100)
    with pytest.raises(ValueError, match="requires release"):
        write("ffffffff0500000000d814", 3200)
    with pytest.raises(ValueError, match="unfinished Trimix gesture"):
        bed.respond("before", "-", b"", 3300, notify)
    write(_STOP, 3500)
    bed.respond("before", "-", b"", 3500, notify)
    write("ffffffff050000b00be307", 3600)
    write("ffffffff050000b10be297", 3700)
    write("ffffffff050000bf0be6f7", 3800)
    with pytest.raises(ValueError, match="unsaved Trimix M2"):
        write("ffffffff050000b10be297", 3900)
    assert (
        bed.intended("memory:recall_cleared_m2", "ValueError", "unrelated", declared=True) is None
    )
