"""Independent literals and rejection paths from the Kaidi family audits."""

from collections import defaultdict

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.kaidi import Kaidi, build
from scripts.wire_contract import timeline

WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"

# ComfyDS E05/E06/E08, independently KomfyD E06/E07/E11, and Isleep
# E-BUILDER fixed the three axis banks. Rize E-MOVE and Floyd E7 use bank one
# for the sampled movement; the older Seat 1+2 route sends two distinct banks.
MOTORS = {
    "legacy": ("030403020120ffffffff01", (0x01, 0x02, 0x03)),
    "seat_2": ("030403020120ffffffff01", (0x0A, 0x0B, 0x0C)),
    "seat_3": ("030403020120ffffffff01", (0x13, 0x14, 0x15)),
    "floyd": ("0304030201200000000001", (0x01, 0x02, 0x03)),
    "rize": ("0304030201200100000001", (0x01, 0x02, 0x03)),
    "comfy": ("0304030201204433221101", (0x01, 0x02, 0x03)),
    "comfy_right": ("0304030201204433221101", (0x0A, 0x0B, 0x0C)),
    "comfy_both": ("0304030201204433221101", (0x13, 0x14, 0x15)),
}


def test_comfyds_receiver_rejects_wrong_credentials_sender_and_reserved_byte() -> None:
    recipe = build(
        Route(
            "comfyds",
            None,
            "label unrelated to the controller route",
            {"services": {"0000ffff-0000-1000-8000-00805f9b34fb": [WRITE, NOTIFY]}},
            {"product_type": 130, "kaidi_room_id": 0x12345678},
        )
    )
    assert recipe is not None and isinstance(bed := recipe.bed, Kaidi)
    reports: list[tuple[str, str]] = []

    def notify(uuid: str, value: bytes) -> None:
        reports.append((uuid, value.hex()))

    def write(frame: str, now_ms: int) -> None:
        bed.respond("write", WRITE, bytes.fromhex(frame), now_ms, notify)

    with pytest.raises(ValueError, match="unexpected GATT"):
        write("0116017856341231313232", 0)
    bed.respond("subscribe", NOTIFY, b"", 0, notify)
    write("0116017856341231313233", 10)
    assert reports == [(NOTIFY, "021601")]
    with pytest.raises(ValueError, match="before a successful join"):
        write("03fffffffffe44332211", 70)

    write("0116017856341231313232", 130)
    write("03fffffffffe44332211", 190)
    assert reports[1:] == [
        (NOTIFY, "021600"),
        (NOTIFY, "010a44332211"),
        (NOTIFY, "03ffffffffffffeeddccbbaa04030201"),
    ]
    with pytest.raises(ValueError, match="invalid destination, sender or frame shape"):
        write("0304030201204433221001010000", 250)
    with pytest.raises(ValueError, match="unexpected control parameter"):
        write("0304030201204433221101010001", 250)

    write("0304030201204433221101010000", 250)
    with pytest.raises(ValueError, match="restarted motor without a release"):
        write("0304030201204433221101010000", 320)
    write("0304030201204433221101030000", 520)
    assert bed.last_travel == {1: 270} and not bed.motion
    assert len(reports) == 4  # Manual movement only writes; no position reply.


@pytest.mark.parametrize("instant", [0, 1])
def test_routes_hold_and_release_with_exact_frames(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    for sid, case in snapshot["scenarios"].items():
        info, commands = case["info"], case["commands"]
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == []
        captured = timeline(case, snapshot["chars"], instant)
        assert captured.operations[0][2:4] == (NOTIFY, "notify")
        assert not any(row[2] == "position" for row in captured.published)

        writes: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        for event in captured.operations:
            if isinstance(event.kind, bool):
                assert (event.characteristic, event.kind) == (WRITE, sid != "kaidi:props_wwr")
                writes[event.command].append(
                    (event.at_ms - commands[event.command]["at_ms"], event.payload.hex())
                )
        if sid.endswith("_right"):
            route = "comfy_right"
        elif sid.endswith("_both"):
            route = "comfy_both"
        elif sid.startswith(("comfyds", "komfyd")):
            route = "comfy"
        elif sid.startswith("rize"):
            route = "rize"
        else:
            variant = info["setup"]["protocol_variant"]
            route = variant if variant in {"floyd", "seat_2", "seat_3"} else "legacy"
        header, (up, down, stop) = MOTORS[route]
        for ending in ("expire", "stop"):
            name = f"lease:{ending}"
            row = commands[name]
            before, after = (
                writes[name][: row["before_release"]],
                writes[name][row["before_release"] :],
            )
            assert row["status"] == "ok"
            finite = sid in {"kaidi:floyd", "kaidi:seat_1_2"}
            start = up if finite else down
            assert before and all(frame == f"{header}{start:02x}0000" for _, frame in before)
            assert after[0][1] == f"{header}{stop:02x}0000"
            end_ms = (
                (180 if ending == "expire" else 90)
                if finite
                else (2000 if ending == "expire" else 1375)
            )
            assert row["ended_ms"] == end_ms
            assert before[-1][0] < end_ms <= after[0][0] <= end_ms + 57
            if finite:
                assert row["call"]["mode"] == "finite_probe" and info["no_lease"]
            else:
                assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
                repeats = 19 if ending == "expire" else 13
                assert len(before) == (repeats if route in {"legacy", "seat_2", "seat_3"} else 1)
            if sid == "kaidi:seat_1_2":
                assert after[1][1] == "030403020120ffffffff010c0000"


@pytest.mark.parametrize("instant", [0, 1])
def test_lock_power_and_preset_consequences(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    cases = snapshot["scenarios"]

    def evidence(sid: str) -> tuple[dict[str, list[str]], list[list], list[list]]:
        trace = timeline(cases[sid], snapshot["chars"], instant)
        frames: defaultdict[str, list[str]] = defaultdict(list)
        for op in trace.operations:
            if isinstance(op.kind, bool):
                frames[op.command].append(op.payload.hex())
        return frames, trace.device, trace.published

    for sid, lock, unlock in (
        ("comfyds:type130_right", "3e", "41"),
        ("komfyd:type130_both", "3f", "42"),
    ):
        frames, device, published = evidence(sid)
        assert frames["comfy:lock"] == [f"0304030201204433221101{lock}0000"]
        assert frames["comfy:unlock"] == [f"0304030201204433221101{unlock}0000"]
        assert (
            frames["comfy:locked_query"]
            == frames["comfy:unlocked_query"]
            == ["0304030201204433221101460000"]
        )
        assert not frames["comfy:locked_raise"]
        assert frames["comfy:unlocked_raise"] == frames["back_up"]
        assert {"034433221120040302010146ab00", "0344332211200403020101460000"} <= {
            row[4] for row in device if row[2] == "notify"
        }
        assert {"local", "unlocked"} <= {
            row[4] for row in published if row[3] == "comfy_lock_status"
        }
        assert frames["memory_recall_1"] == ["0304030201204433221101290000"] * (
            2 if sid.startswith("comfyds") else 1
        )

    frames, device, published = evidence("rize:remedy_pro")
    assert frames["rize:power_on_battery"] == ["0304030201200100000001a60000"]
    assert "0301000000200403020101a60100" in {event[4] for event in device}
    assert [row[4] for row in published if row[3] == "rize_battery_mode"] == [False, False, True]
    assert not frames["rize:battery_raise"]
    assert frames["rize:battery_lower"] == [
        "0304030201200100000001020000",
        "0304030201200100000001030000",
    ]
    assert not frames["rize:unconfirmed_reading"]
    assert frames["rize:program_reading"] == ["0304030201200100000001a70700"]

    frames, _, published = evidence("kaidi:floyd")
    assert [row[4] for row in published if row[3] == "floyd_battery_mode"] == [False]
    assert frames["floyd:alarm_both_zero_g"] == ["0304030201200000000001640000"]
    assert not frames["floyd:unconfirmed_overwrite"]
    assert frames["floyd:overwrite"] == ["0304030201200000000001a70100"]
    assert frames["floyd:retained_parameter"] == ["03040302012000000000011c0100"]


@pytest.mark.parametrize("instant", [0, 1])
def test_rize_enrollment_precedes_join_roster_and_one_ack(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    existing = snapshot["scenarios"]["rize:remedy_pro"]["commands"]["button:rize_enroll"]
    assert existing["intended"] and not existing["writes"]
    case = snapshot["scenarios"]["rize:enrollment"]
    stream = timeline(case, snapshot["chars"], instant)
    # Rize 1.4.2 E-SCAN and E-SESSION. The second link needs the acknowledged
    # room and a fresh roster before it can send add_device_success.
    assert [(op.at_ms, op.kind, op.payload.hex()) for op in stream.operations[:8]] == [
        (0, "notify", ""),
        (0, True, "0103102700003131323200000000"),
        (7, "disconnect", ""),
        (7, "notify", ""),
        (7, True, "0116011027000031313232"),
        (64, True, "03fffffffffe01000000"),
        (121, True, "0304030201200100000001450000"),
        (178, True, "0304030201200100000001010000"),
    ]
    assert sum(op.payload.hex() == "0304030201200100000001450000" for op in stream.operations) == 1
    assert [event[2:] for event in stream.device[:5]] == [
        ["notify", NOTIFY, "020300", 0],
        ["disconnect", "-", ""],
        ["notify", NOTIFY, "021600", 1],
        ["notify", NOTIFY, "010a01000000", 1],
        ["notify", NOTIFY, "03ffffffffffffeeddccbbaa04030201", 1],
    ]
    assert [entry[3:] for entry in stream.published if entry[2] == "diagnostic"] == [
        ["pending_enrollment_ack", True],
        ["pending_enrollment_ack", False],
        ["authenticated", True],
        ["live_roster", True],
    ]


async def test_rize_replay_requires_the_matching_unprovisioned_advertisement() -> None:
    sid = "rize:enrollment"
    snapshot = wire_store.load(family="kaidi")
    assert not await wire_snapshot.replay(snapshot, [sid], require_full=True)
    scanner = snapshot["scenarios"][sid]["commands"]["connect"]["call"]["scanner"]
    # E-SCAN product byte 15. Another valid Rize product cannot enroll this bed.
    scanner["manufacturer_data"]["65535"] = "ffffc0ff09000000000000444b0000810002"
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "reconnect:button:rize_enroll requires a disconnected client" in failures[sid]
