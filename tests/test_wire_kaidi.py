"""Independent literals and rejection paths from the Kaidi family audits."""

import asyncio
from collections import defaultdict

import pytest

from custom_components.adjustable_bed.errors import BedNotConnectedError
from scripts import wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.kaidi import Kaidi, build
from scripts.wire_contract import Timeline, timeline

WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"

# Each header is 03, destination, channel 20, sender and 01. The following
# columns are the leased press, gesture cleanup and explicit STOP, in order.
# Legacy Seat vectors, Floyd E5/E7, Rize E-MOVE, ComfyDS E06 and KomfyD E08.
_SEAT = "030403020120ffffffff01"
_RIZE = "034433221120d4c3b2a101"
_ROUTES = {
    "kaidi": (_SEAT, "02", "03", "0306"),
    "kaidi:seat_2": (_SEAT, "0b", "0c", "0c0f"),
    "kaidi:seat_3": (_SEAT, "14", "15", "15188b"),
    "kaidi:seat_1_2": (_SEAT, "01", "030c", "030c060f"),
    "kaidi:type134": (_SEAT, "01", "030c", "030c060f7c7f8588"),
    "kaidi:floyd": ("0304030201200000000001", "01", "03", "030609"),
    "rize": ("0304030201200100000001", "02", "03", "030609"),
    "rize:type132": ("0344332211200403020101", "02", "03", "03067c8509"),
    "rize:remedy_pro": (_RIZE, "02", "03", "0306858e97"),
    "rize:enrollment": (_RIZE, "02", "03", "0306858e97"),
    "comfyds": ("0304030201204433221101", "02", "03", "030609"),
    "komfyd": ("0304030201204433221101", "02", "03", "030609"),
    "comfyds:type130_right": ("0378563412201122334401", "0b", "0c", "0c0f12"),
    "komfyd:type130_both": ("0378563412204433221101", "14", "15", "15181b"),
    "komfyd:type130_right": ("0378563412204433221101", "0b", "0c", "0c0f12"),
}


def _frames(trace: Timeline, command: str) -> list[str]:
    return [
        op.payload.hex()
        for op in trace.operations
        if op.command == command and isinstance(op.kind, bool)
    ]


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
    with pytest.raises(ValueError, match="before the node answered"):
        write("0304030201204433221101010000", 180)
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

    assert bed.intended("massage_toggle", "unsupported", "", declared=True)
    assert bed.intended("massage_toggle", "ValueError", "unrelated", declared=True) is None
    assert bed.intended("massage_head_up", "unsupported", "", declared=True) is None
    write("0304030201204433221101010000", 250)
    with pytest.raises(ValueError, match="restarted motor without a release"):
        write("0304030201204433221101010000", 320)
    write("0304030201204433221101030000", 520)
    assert bed.last_travel == {1: 270} and not bed.motion
    assert len(reports) == 4  # Manual movement only writes; no position reply.


def test_legacy_seat_rejects_the_other_bank_and_unsent_codes() -> None:
    recipe = build(Route("kaidi", "seat_2", "arbitrary", {}, {}, {"room": 0x12345678}))
    assert recipe
    bed = recipe.bed

    def notify(uuid: str, frame: bytes) -> None:
        assert (uuid, frame.hex()) == (NOTIFY, "021600")

    bed.respond("subscribe", NOTIFY, b"", 0, notify)
    bed.respond("write", WRITE, bytes.fromhex("0116017856341231313232"), 7, notify)

    def send(code: str) -> None:
        bed.respond("write", WRITE, bytes.fromhex(_SEAT + code + "0000"), 10, notify)

    for code in ("01", "1c", "69"):
        with pytest.raises(ValueError, match="Unknown legacy"):
            send(code)
    send("1d")


@pytest.mark.parametrize("instant", [0, 1])
def test_every_route_holds_and_releases_the_original_axes(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    for sid, case in snapshot["scenarios"].items():
        info, commands = case["info"], case["commands"]
        wire_store.require_full(case)
        assert info["time_controls"] == []
        trace = timeline(case, snapshot["chars"], instant)
        assert trace.operations[0][2:4] == (NOTIFY, "notify")
        assert not any(row[2] == "position" for row in trace.published)
        writes: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in trace.operations:
            if isinstance(op.kind, bool):
                assert (op.characteristic, op.kind) == (WRITE, sid != "kaidi:props_wwr")
                writes[op.command].append(
                    (op.at_ms - commands[op.command]["at_ms"], op.payload.hex())
                )
            elif op.kind == "notify":
                assert op.characteristic == NOTIFY
            else:
                assert op.kind == "disconnect"
        for time, trigger, kind, uuid, *_ in trace.device:
            if kind == "notify":
                request = trace.operations[trigger - 1]
                assert (uuid, request.characteristic, time) == (NOTIFY, WRITE, request.at_ms + 7)
        app = info["bed_type"]
        if app == "komfyd_seating":
            continue  # Seating holds posture controls and has no standalone STOP frame.
        header, press, cleanup, stop_all = _ROUTES.get(sid, _ROUTES[app])
        legacy = header == _SEAT
        finite = sid in ("kaidi:floyd", "kaidi:seat_1_2", "kaidi:type134")
        spacing = 7 if legacy else 57
        assert writes["stop_all"] == [
            ((0 if legacy else 50) + i * spacing, f"{header}{code:02x}0000")
            for i, code in enumerate(bytes.fromhex(stop_all))
        ], sid
        for ending in ("expire", "stop"):
            name = f"lease:{ending}"
            row = commands[name]
            assert row["status"] == "ok"
            if finite:
                assert row["call"]["mode"] == "finite_probe" and info["no_lease"]
                end = 180 if ending == "expire" else 90
            else:
                assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
                end = 2000 if ending == "expire" else 1375
            assert row["ended_ms"] == end
            presses = range(0, end, 107) if legacy else [50 if ending == "expire" else 0]
            assert row["before_release"] == len(presses)
            # Comfy's STOP leaves out the axis the gesture just released. Other routes
            # follow it with the whole STOP, including both Seat 1+2 banks.
            releases = cleanup
            if ending == "stop":
                comfy = app in ("komfyd", "comfyds")
                releases += stop_all.removeprefix(cleanup) if comfy else stop_all
            assert writes[name] == [
                *((at, f"{header}{press}0000") for at in presses),
                *(
                    (end + i * spacing, f"{header}{code:02x}0000")
                    for i, code in enumerate(bytes.fromhex(releases))
                ),
            ], (sid, name)
        if sid == "kaidi:seat_1_2":
            assert _frames(trace, "back_up") == (
                [_SEAT + "010000"] * 10
                + [_SEAT + "0a0000"] * 10
                + [_SEAT + "030000", _SEAT + "0c0000"]
            )
        if sid == "kaidi:type134":  # HEAD keys lift the back, BACK keys the pillow end.
            assert _frames(trace, "back_stop") == [_SEAT + "030000", _SEAT + "0c0000"]
            assert _frames(trace, "head_stop") == [
                _SEAT + code + "0000" for code in ("7c", "7f")
            ]
            assert _frames(trace, "cover:head_open")[0] == _SEAT + "7a0000"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid,own,lock,unlock,zero,flat,release,head_down,foot_up,timer,light",
    [
        ("comfyds:type130_right", "11223344", "3e", "41", "20", "23", "1d", "4b", "50", "60", "70"),
        ("komfyd:type130_both", "44332211", "3f", "42", "21", "24", "1e", "54", "56", "67", "72"),
        ("komfyd:type130_right", "44332211", "3e", "41", "20", "23", "1d", "4b", "50", "60", "70"),
    ],
)
def test_comfy_side_lock_and_memory_ack(
    instant: int,
    sid: str,
    own: str,
    lock: str,
    unlock: str,
    zero: str,
    flat: str,
    release: str,
    head_down: str,
    foot_up: str,
    timer: str,
    light: str,
) -> None:
    snapshot = wire_store.load(family="kaidi")
    case = snapshot["scenarios"][sid]
    trace = timeline(case, snapshot["chars"], instant)
    header = f"037856341220{own}01"
    reply = f"03{own}207856341201"
    assert _frames(trace, "connect") == [
        "0116017856341231313232",
        "03fffffffffe" + own,
        header + "460000",
    ]
    assert _frames(trace, "button:comfy_zero") == [
        header + zero + "0000",
        header + release + "0000",
    ]
    assert _frames(trace, "preset_flat") == [header + flat + "0000", header + release + "0000"]
    assert _frames(trace, "button:comfy_h_decrease") == [header + head_down + "0000"]
    assert _frames(trace, "button:comfy_f_increase") == [header + foot_up + "0000"]
    assert _frames(trace, "select:comfy_timer_selection=10") == [header + timer + "0000"]
    assert _frames(trace, "lights_on") == [header + light + "0000"]
    for name in ("massage_toggle", "massage_off", "massage_mode_step", "comfy:locked_raise"):
        assert case["commands"][name]["intended"] and not _frames(trace, name)
    assert _frames(trace, "comfy:lock") == [header + lock + "0000"]
    assert _frames(trace, "comfy:unlock") == [header + unlock + "0000"]
    assert _frames(trace, "comfy:unlocked_raise") == _frames(trace, "back_up")
    # The query's owner must agree with the earlier lock reply.
    for number, (time, trigger, *_) in enumerate(trace.device[-3:], len(trace.device) - 2):
        command = trace.operations[trigger - 1].command
        status = "unlocked" if command == "comfy:unlocked_query" else "local"
        assert [time, number, "state", "comfy_lock_status", status] in trace.published
    time = trace.device[-1][0]
    owner = 0 if sid.startswith("komfyd:") else 0xAB
    assert [time, len(trace.device), "state", "comfy_lock_owner", owner] in trace.published
    assert [(trace.operations[e[1] - 1].command, e[4]) for e in trace.device[-3:]] == [
        ("comfy:lock", reply + lock + "ab00"),
        ("comfy:locked_query", reply + "46ab00"),
        ("comfy:unlocked_query", reply + "460000"),
    ]
    # Memory keeps the first bank, including on a split bed. The right-side
    # scenarios deliberately leave the first recall unanswered.
    assert _frames(trace, "memory_program_1") == [header + "250000"]
    recalls = [
        (i, op) for i, op in enumerate(trace.operations, 1) if op.command == "memory_recall_1"
    ]
    offsets = [op.at_ms - recalls[0][1].at_ms for _, op in recalls]
    assert offsets == ([0, 1007] if sid.endswith("_right") else [0])
    assert all(op.payload.hex() == header + "290000" for _, op in recalls)
    assert [(e[1], e[4]) for e in trace.device if e[1] in {i for i, _ in recalls}] == [
        (recalls[-1][0], reply + "290000")
    ]


async def test_floyd_loses_link_after_press_and_rejoins_without_a_stale_release() -> None:
    scenario, layout = wire_inputs.case("kaidi:floyd")
    clock = wire_snapshot.FakeClock()
    with wire_snapshot.virtual_time(clock):
        recorder = wire_snapshot.Recorder(clock)
        scenario, client = wire_snapshot.capture_client(scenario, recorder, layout, family="kaidi")
        assert isinstance(client, wire_snapshot.ModelClient) and isinstance(client.bed, Kaidi)
        controller = await wire_snapshot._build(scenario, client)
        assert (await wire_snapshot._connect(controller, recorder, clock))["status"] == "ok"
        await controller.lights_on()  # Join and establish the first node address.
        await asyncio.sleep(0.1)
        recorder.events.clear()
        moving_at_drop = []

        def drop() -> None:
            moving_at_drop.extend(client.bed.motion)
            client.lose_link("before:hold")

        asyncio.get_running_loop().call_later(0.1, drop)
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("head_up", 500)
        assert moving_at_drop == [1]
        assert [data.hex() for _, _, _, data in recorder.events] == ["0304030201200000000001010000"]

        client.services = wire_snapshot.FakeServices({**layout, "first_handle": 257})
        client.lost, client.is_connected, client.rebound = False, True, True
        replacement = await wire_snapshot._build(scenario, client)
        assert (await wire_snapshot._connect(replacement, recorder, clock))["status"] == "ok"
        await replacement.hold_control("head_down", 500)
        client.check_model()
    assert [(uuid, data.hex()) for _, uuid, _, data in recorder.events] == [
        (NOTIFY, ""),
        (WRITE, "0116017856341231313232"),
        (WRITE, "03fffffffffe04030201"),
        (WRITE, "0378563412200403020101020000"),
        (WRITE, "0378563412200403020101030000"),
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_floyd_rejoins_after_an_interrupted_write_and_retains_overwrite(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    case = snapshot["scenarios"]["kaidi:floyd"]
    trace = timeline(case, snapshot["chars"], instant)
    commands = case["commands"]
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 7
    assert _frames(trace, "fault:link_loss") == ["03040302012000000000015c0000"]
    assert trace.device[3] == [
        fault["at_ms"] + 3,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert commands["reconnect:fault:link_loss"]["handles"] == [[258, WRITE], [259, NOTIFY]]
    assert [e[4:] for e in trace.device[4:]] == [
        ["021600", 1],
        ["010a04030201", 1],
        ["03ffffffffffffeeddccbbaa78563412", 1],
        ["0304030201207856341201a60000", 1],
    ]
    assert [p[4] for p in trace.published if p[3] == "floyd_battery_mode"] == [False, None, False]
    # Floyd E5/E7 literal cmd-1, cmd-3 on the replacement session.
    assert _frames(trace, "after_reconnect:raise") == [
        "0116017856341231313232",
        "03fffffffffe04030201",
        "0378563412200403020101010000",
        "0378563412200403020101030000",
    ]
    assert _frames(trace, "floyd:alarm_both_zero_g") == ["0378563412200403020101640000"]
    assert commands["floyd:unconfirmed_overwrite"]["intended"]
    assert not _frames(trace, "floyd:unconfirmed_overwrite")
    assert _frames(trace, "floyd:overwrite") == ["0378563412200403020101a70100"]
    assert [p[4] for p in trace.published if p[3] == "floyd_retained_parameter"] == [1]
    assert _frames(trace, "floyd:retained_parameter") == ["03785634122004030201011c0100"]


@pytest.mark.parametrize("instant", [0, 1])
def test_rize_layout_gates_mode_four_and_power(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    cases = snapshot["scenarios"]
    single = cases["rize"]["commands"]
    for name in (
        "head_up",
        "lumbar_up",
        "neck_up",
        "preset_tv",
        "preset_lounge",
        "button:rize_enroll",
    ):
        assert single[name]["intended"] and not single[name]["writes"]
    four = timeline(cases["rize:type132"], snapshot["chars"], instant)
    assert _frames(four, "back_up") == [
        "0344332211200403020101010000",
        "0344332211200403020101030000",
    ]
    assert _frames(four, "head_up") == [
        "03443322112004030201017a0000",
        "03443322112004030201017c0000",
    ]
    case = cases["rize:remedy_pro"]
    trace = timeline(case, snapshot["chars"], instant)
    assert _frames(trace, "lumbar_up") == [_RIZE + "830000", _RIZE + "850000"]
    assert _frames(trace, "neck_up") == [_RIZE + "8c0000", _RIZE + "8e0000"]
    assert _frames(trace, "preset_tv") == [_RIZE + "9e0000"]
    assert _frames(trace, "preset_lounge") == [_RIZE + "a10000"]
    assert _frames(trace, "massage_head_50") == ["034433221120d4c3b2a1014d3200"]
    assert _frames(trace, "button:rize_pattern_4") == ["034433221120d4c3b2a101a70101"]
    assert _frames(trace, "rize:cancel_mode4") == ["034433221120d4c3b2a101a70104"]
    for name in ("rize:unconfirmed_reading", "rize:battery_raise", "button:rize_enroll"):
        assert case["commands"][name]["intended"] and not _frames(trace, name)
    assert _frames(trace, "rize:program_reading") == ["034433221120d4c3b2a101a70700"]
    for i, command in enumerate(
        ("connect", "async_refresh_diagnostics", "rize:power_on_battery"), 3
    ):
        time, trigger, _, _, reply, _ = trace.device[i]
        request = trace.operations[trigger - 1]
        assert (request.command, request.payload.hex()) == (command, _RIZE + "a60000")
        assert reply == (
            "03d4c3b2a1204433221101a60100" if i == 5 else "03d4c3b2a1204433221101a60000"
        )
        assert [time, i + 1, "state", "rize_battery_mode", i == 5] in trace.published
    assert _frames(trace, "back_up") == [_RIZE + "010000", _RIZE + "030000"]
    assert _frames(trace, "rize:battery_lower") == [_RIZE + "020000", _RIZE + "030000"]


@pytest.mark.parametrize("instant", [0, 1])
def test_rize_enrollment_precedes_join_roster_and_one_ack(instant: int) -> None:
    snapshot = wire_store.load(family="kaidi")
    case = snapshot["scenarios"]["rize:enrollment"]
    stream = timeline(case, snapshot["chars"], instant)
    # Rize E-SCAN and E-SESSION. The new link needs the assigned room and a
    # fresh matching roster before it can send add_device_success.
    assert case["commands"]["connect"]["call"]["scanner"]["manufacturer_data"] == {
        "65535": "ffffc0ff09000000000000444b00008c0002"
    }
    assert [(op.at_ms, op.kind, op.payload.hex()) for op in stream.operations[:8]] == [
        (0, "notify", ""),
        (0, True, "0103102700003131323200000000"),
        (7, "disconnect", ""),
        (7, "notify", ""),
        (7, True, "0116011027000031313232"),
        (64, True, "03fffffffffed4c3b2a1"),
        (121, True, "034433221120d4c3b2a101450000"),
        (178, True, "034433221120d4c3b2a101010000"),
    ]
    assert sum(op.payload.hex() == _RIZE + "450000" for op in stream.operations) == 1
    assert stream.device[:5] == [
        [7, 2, "notify", NOTIFY, "020300", 0],
        [7, 3, "disconnect", "-", ""],
        [14, 5, "notify", NOTIFY, "021600", 1],
        [14, 5, "notify", NOTIFY, "010ad4c3b2a1", 1],
        [71, 6, "notify", NOTIFY, "03ffffffffffffeeddccbbaa44332211", 1],
    ]
    assert [entry[3:] for entry in stream.published if entry[2] == "diagnostic"] == [
        ["pending_enrollment_ack", True],
        ["pending_enrollment_ack", False],
        ["authenticated", True],
        ["live_roster", True],
    ]


async def test_replay_identifies_changed_addresses_owners_and_enrollment() -> None:
    snapshot = wire_store.load(family="kaidi")
    cases = snapshot["scenarios"]
    floyd, comfy, rize = "kaidi:floyd", "comfyds:type130_right", "rize:enrollment"
    ids = [floyd, comfy, rize]
    assert not await wire_snapshot.replay(snapshot, ids, require_full=True)
    # A stale valid roster directs the same command to the previous node.
    device = cases[floyd]["info"]["device"]
    device[6][4] = device[1][4]
    # A query returning a different owner preserves the lock but changes its publication.
    cases[comfy]["info"]["device"][-2][4] = "031122334420785634120146ac00"
    scanner = cases[rize]["commands"]["connect"]["call"]["scanner"]
    scanner["manufacturer_data"]["65535"] = "ffffc0ff09000000000000444b0000810002"
    failures = await wire_snapshot.replay(snapshot, ids, require_full=True)
    assert failures[floyd].startswith("command after_reconnect:raise write 2")
    assert "published" in failures[comfy] and "other" in failures[comfy]
    assert "reconnect:button:rize_enroll requires a disconnected client" in failures[rize]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    ("model", "hold", "release", "moves", "recall", "save", "lock", "unlock"),
    (
        (None, "21", "1e", {}, (), (), (), ()),
        ("single_preset", "1f", "1c", {}, (), (), (), ()),
        ("two_seats", "21", "1e", {"headrest_open": ("0a", "0c"), "footrest_open": ("0d", "0f"),
                                  "lumbar_open": ("19", "1b")}, ("3a",), ("38",), ("3f",), ("42", "46")),
        ("three_seats", "21", "1e", {"recline_open": ("0e", "0f"), "recline_close": ("0d", "0f")},
                                   ("32",), ("30",), ("3e",), ("41", "46")),
        ("fresh_selectors", "21", "1e", {"footrest_open": ("16", "18"), "lumbar_open": ("19", "1b")},
                                       ("3a",), ("38",), ("3f",), ("42", "46")),
    ),
)
def test_komfyd_seating_full_matches_ordinary_wire_rows(
    instant, model, hold, release, moves, recall, save, lock, unlock,
):
    snapshot = wire_store.load(family="kaidi")
    case = snapshot["scenarios"][f"komfyd_seating:{model}" if model else "komfyd_seating"]
    wire_store.require_full(case)
    trace = timeline(case, snapshot["chars"], instant)
    header = "0378563412204433221101"

    def frames(*codes):
        return [f"{header}{code}0000" for code in codes]

    assert _frames(trace, "connect")[-1:] == frames("46")
    assert _frames(trace, "lease:expire") == _frames(trace, "lease:stop") == frames(hold, release)
    assert case["commands"]["lease:expire"]["ended_ms"] == 2000
    assert case["commands"]["lease:stop"]["ended_ms"] == 1375
    assert _frames(trace, "stop_all") == _frames(trace, "seating:select") == []
    assert _frames(trace, "memory_recall_1") == frames(
        *(("29", "29") if model == "three_seats" else ("29",))
    )
    assert _frames(trace, "seating:recall") == frames(*recall)
    assert _frames(trace, "seating:save") == frames(*save)
    assert _frames(trace, "seating:lock") == frames(*lock)
    assert _frames(trace, "seating:unlock") == frames(*unlock)
    for motion, codes in moves.items():
        assert _frames(trace, f"seating:{motion}") == frames(*codes)
