"""Eshine Sleep P1 exchanges with the model-specific key and status vectors."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.eshine_okin import Eshine

TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
PRODUCTS = ("eshine_e2000", "eshine_e30003100", "eshine_e3101g", "eshine_e5000")
# The app's fixed vectors, grouped by product.
COMMON = {
    "00c0",
    "00b0",
    "070500000000000000",
    "05020000000000",
    "05020000800000",
    "05020000100000",
    "05020000000800",
    "05020000000400",
    "05020000000200",
    "05020000000100",
    "05020800000000",
    "05020800100000",
}
READING_TV = {"05020000200000", "05020000400000"}
LIGHT = "05020002000000"
MEMORY = "05020001000000"
STOP = "05020000000000"
MASSAGE = {
    "05021000000000",
    "05020000040000",
    "05020000080000",
    "05020000020000",
    "05020200000000",
    "05020000010000",
}
TILT = {"05020000002000", "05020000001000"}
CLOCK = {
    "eshine_e2000": ("07041a010205030439", "07041a071004021430"),
    "eshine_e30003100": ("07041a010205030506", "07041a071004021439"),
    "eshine_e3101g": ("07041a010205030509", "07041a071004021500"),
    "eshine_e5000": ("07041a010205030513", "07041a07100402150a"),
}


def test_receiver_follows_frozen_status_and_alarm_vectors() -> None:
    bed = Eshine("eshine_e5000")
    notify = Mock()

    def write(hex_data: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(hex_data), ms, notify)

    with pytest.raises(ValueError, match="subscription"):
        write("00b0")
    bed.respond("subscribe", RX, b"", 0, notify)
    write("05020000010000")
    notify.assert_not_called()
    write("00b0")
    # MASSAGE-TIME-600 and MASSAGE-TIME-599.
    notify.assert_called_with(RX, bytes.fromhex("a50b0e0002580203010000000001"))
    write("00b0", 1000)
    notify.assert_called_with(RX, bytes.fromhex("a50b0e0002570203010000000001"))
    with pytest.raises(ValueError, match="disabled wave"):
        write("05021000000000", 600000)
    write("07050108061e000101", 600010)
    write("00c0", 600210)
    # ALARM-PARSE-ON, then TIME-2026 and TIME-WRAP with no clock acknowledgment.
    notify.assert_called_with(RX, bytes.fromhex("a50c0e000108061e0001"))
    notify.reset_mock()
    write("07041a0b03020e2f09", 600230)
    write("0704ff010206000102", 600237)
    notify.assert_not_called()
    with pytest.raises(ValueError, match="one-day"):
        write("07050308061e000101", 600240)


def test_unselected_product_refuses_before_gatt() -> None:
    reference = wire_store.load(family="eshine_okin")
    case = reference["scenarios"]["eshine_okin"]
    assert wire_contract.verified_selection_refusal(case)
    assert case["info"]["build_error"] == (
        "ValueError: Choose E2000, E3000/E3100, E3101G or E5000 from the eShine app"
    )
    for instant in (0, 1):
        assert wire_contract.timeline(case, reference["chars"], instant) == ([], [], [])


@pytest.mark.parametrize("product", PRODUCTS)
@pytest.mark.parametrize("instant", (0, 1))
def test_selected_product_traffic(product: str, instant: int) -> None:
    reference = wire_store.load(family="eshine_okin")
    case = reference["scenarios"][f"eshine_okin:{product}"]
    wire_store.require_full(case)
    operations, device, published = wire_contract.timeline(case, reference["chars"], instant)
    subscriptions = [("connect", RX)]
    has_fault = product in {"eshine_e3101g", "eshine_e5000"}
    if has_fault:
        subscriptions.append(("reconnect:fault:link_loss", RX))
    assert [
        (op.command, op.characteristic) for op in operations if op.kind == "notify"
    ] == subscriptions
    assert all(
        op.kind is False and op.characteristic == TX for op in operations[1:] if op.kind != "notify"
    )
    assert [(op.at_ms, op.payload.hex()) for op in operations[1:3]] == [(0, "00b0"), (207, "00c0")]

    commands: dict[str, list[tuple[int, str]]] = defaultdict(list)
    delta = case["info"]["second"]["commands"] if instant else {}
    for op in operations[1:]:
        if op.kind == "notify":
            continue
        start = delta.get(op.command, case["commands"][op.command])["at_ms"]
        commands[op.command].append((op.at_ms - start, op.payload.hex()))

    memory, tilt = product == "eshine_e3101g", product == "eshine_e5000"
    light_enabled = product != "eshine_e2000"
    has_massage = product in {"eshine_e30003100", "eshine_e5000"}
    expected = (
        COMMON | ({MEMORY} if memory else READING_TV)
        | ({LIGHT} if light_enabled else set())
        | (MASSAGE if has_massage else set())
        | (TILT if tilt else set())
    )
    assert {
        frame
        for rows in commands.values()
        for _, frame in rows
        if not frame.startswith(("0704", "0705"))
    } == (expected - {"070500000000000000"})
    if memory:
        assert commands["memory_recall_1"] == [
            *((n * 307, MEMORY) for n in range(10)), (2970, STOP),
        ]
        assert commands["memory_program_1"] == commands["button:program_memory_1"] == [
            *((n * 307, MEMORY) for n in range(18)), (5700, STOP),
        ]
        assert commands["hold_memory_1"] == [
            *((n * 307, MEMORY) for n in range(4)), (1200, STOP),
        ]
        assert commands["probe:memory_recall_limit"] == [
            *((n * 307, MEMORY) for n in range(17)), (5200, STOP),
        ]
        assert commands["hold_light"] == [
            *((n * 307, LIGHT) for n in range(4)), (1200, STOP), (1307, "00b0"),
        ]
        for name in ("preset_reading", "preset_tv"):
            assert case["commands"][name]["intended"] and name not in commands
    for end, count, releases in (("expire", 7, [2200]), ("stop", 5, [1575, 1782])):
        name = f"lease:{end}"
        assert case["commands"][name]["call"]["renew_after_ms"] == 800
        assert commands[name] == [
            *((n * 307, "05020000000100") for n in range(count)),
            *((t, "05020000000000") for t in releases),
        ]

    assert commands["sync_clock"] == [(100, CLOCK[product][instant]), (307, "00c0")]
    mask = ("40", "10")[instant]  # Friday elapsed, then Thursday still ahead in Kathmandu.
    alarm_types = {"zero_g": "01", "flat": "09"}
    if has_massage:
        alarm_types["massage"] = "08"
    else:
        assert "probe:alarm_massage" not in commands
    alarm_data = [row[4] for row in published if row[3] == "eshine_okin_alarm_data" and row[4]]
    for name, choice in alarm_types.items():
        alarm = f"0705{mask}{choice}0300000101"
        assert commands[f"probe:alarm_{name}"] == [
            (0, alarm),
            (207, "00c0"),
            (214, alarm),
            (421, "00c0"),
        ]
        assert any(
            state["enabled"] is True
            and state["action"] == name
            and state["weekday_mask"] == int(mask, 16)
            and (state["raw_hour"], state["raw_minute"]) == (3, 0)
            for state in alarm_data
        )
    assert commands["probe:alarm_off"] == [(0, "070500000000000000"), (207, "00c0")]
    assert alarm_data[0]["enabled"] is False and alarm_data[0]["raw_enabled"] == 1
    assert alarm_data[-1]["enabled"] is False and alarm_data[-1]["raw_enabled"] == 0

    for at_ms, ordinal, kind, uuid, value, subscription in device:
        if kind == "disconnect" and has_fault:
            continue  # The fault boundary and its subscription are checked below.
        query = operations[ordinal - 1]
        assert (kind, uuid, subscription, at_ms - query.at_ms) == (
            "notify",
            RX,
            int(query.command == "reconnect:fault:link_loss"),
            7,
        )
        header, size = {b"\x00\xb0": ("a50b0e", 14), b"\x00\xc0": ("a50c0e", 10)}[query.payload]
        assert value.startswith(header) and len(bytes.fromhex(value)) == size
    assert all(row[2] != "position" for row in published)
    light = [row[4] for row in published if row[3] == "under_bed_lights_on" and row[4] is not None]
    assert set(light) == ({True, False} if light_enabled else set())
    massage = [row[4] for row in published if row[3] == "eshine_okin_massage_data" and row[4]]
    assert any(state["enabled"] for state in massage) is has_massage
    if memory:
        assert not massage
    disabled_wave = case["commands"]["massage_mode_step"]
    assert disabled_wave["intended"] and not disabled_wave.get("writes")
    if has_massage:
        assert commands["probe:active_wave"] == [(0, "05021000000000"), (57, "00b0")]
        assert any(value == "a50b0e0002580203010000000001" for _, _, _, _, value, _ in device)
        assert any(
            state["enabled"] is True
            and state["seconds"] == 600
            and state["timer_index"] == 1
            and (state["wave"], state["head"], state["foot"], state["light"]) == (1, 2, 1, True)
            for state in massage
        )
    if not tilt:
        assert all(
            case["commands"][name]["intended"] and name not in commands
            for name in ("pillow_up", "pillow_down")
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_e5000_head_refresh_loss_invalidates_feedback_and_renews_uart(instant: int) -> None:
    snapshot = wire_store.load(family="eshine_okin")
    case = snapshot["scenarios"]["eshine_okin:eshine_e5000"]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    loss, reopen, recovered = (
        "fault:link_loss",
        "reconnect:fault:link_loss",
        "after_reconnect:head_down",
    )
    fault = rows[loss]
    assert rows["lease:stop"]["step"] < fault["step"]
    assert (fault["status"], fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "error",
        "ConnectionError",
        "The eShine BLE session changed or disconnected",
        514,
    )
    assert fault["intended"]
    start = fault["at_ms"]
    [(interrupted, completed_at)] = delta.get("interrupted_writes", info["interrupted_writes"])
    up = bytes.fromhex("05020000000100")
    assert operations[interrupted - 2] == (start, loss, TX, False, up)
    assert operations[interrupted - 1] == (start + 307, loss, TX, False, up)
    assert completed_at == start + 314

    link = rows[reopen]
    assert (link["status"], link["at_ms"], link["call"]["first_handle"]) == ("ok", start + 514, 257)
    assert link["handles"] == [[258, TX], [259, RX]]
    assert rows[recovered]["status"] == "ok"
    down = bytes.fromhex("05020000000200")
    assert operations[interrupted:] == [
        (start + 514, reopen, RX, "notify", b""),
        (start + 514, reopen, TX, False, b"\x00\xb0"),
        (start + 721, reopen, TX, False, b"\x00\xc0"),
        *((start + t, recovered, TX, False, down) for t in (728, 1035, 1342)),
        (start + 1578, recovered, TX, False, bytes.fromhex("05020000000000")),
    ]
    assert [event for event in device if event[0] >= start + 310] == [
        [start + 310, f"before:{loss}", "disconnect", "-", "", "link_loss"],
        [start + 521, interrupted + 2, "notify", RX, "a50b0e0004a60300020000000001", 1],
        [start + 728, interrupted + 3, "notify", RX, "a50c0e00000000000000", 1],
    ]
    retired = [(key, value) for at, _, _, key, value in published if at == start + 310]
    assert retired == [
        ("eshine_okin_massage", None),
        ("eshine_okin_massage_data", None),
        ("eshine_okin_alarm", None),
        ("eshine_okin_alarm_data", None),
        ("under_bed_lights_on", None),
    ]
    assert all(value is None for at, _, _, _, value in published if start + 310 < at < start + 521)
    restored = {(at - start, key): value for at, _, _, key, value in published if at >= start + 521}
    assert restored[(521, "under_bed_lights_on")] is True
    assert restored[(521, "eshine_okin_massage_data")]["seconds"] == 1190
    assert restored[(728, "eshine_okin_alarm_data")]["enabled"] is False
    assert {at for at, _ in restored} == {521, 728}


@pytest.mark.parametrize("instant", [0, 1])
def test_e3101g_link_loss_restarts_with_fresh_status_queries(instant: int) -> None:
    snapshot = wire_store.load(family="eshine_okin")
    case = snapshot["scenarios"]["eshine_okin:eshine_e3101g"]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    loss, reconnect = "fault:link_loss", "reconnect:fault:link_loss"
    fault = rows[loss]
    assert fault["intended"] and fault["elapsed_ms"] == 514
    start = fault["at_ms"]
    assert [(op.at_ms - start, op.payload.hex()) for op in operations if op.command == loss] == [
        (0, LIGHT), (307, LIGHT),
    ]
    assert rows[reconnect]["handles"] == [[258, TX], [259, RX]]
    assert [(op.at_ms - start, op.payload.hex()) for op in operations if op.command == reconnect] == [
        (514, ""), (514, "00b0"), (721, "00c0"),
    ]
    assert [event for event in device if event[2] == "disconnect"] == [
        [start + 310, f"before:{loss}", "disconnect", "-", "", "link_loss"]
    ]
    light = [row for row in published if row[0] >= start + 310 and row[3] == "under_bed_lights_on"]
    assert [(row[0] - start, row[4]) for row in light] == [(310, None), (514, None), (521, False)]
    assert rows["after_reconnect:head_down"]["status"] == "ok"


def test_replay_detects_changed_reports_operations_and_refusals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def capture_forbidden(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Replay used a capture model")

    monkeypatch.setattr(wire, "capture_client", capture_forbidden)
    reference = wire_store.load(family="eshine_okin")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(reference, require_full=True)) == {}
        _validate_mutations(runner, reference)


def _validate_mutations(runner: asyncio.Runner, reference: wire_store.Snapshot) -> None:
    sid = "eshine_okin:eshine_e5000"
    case = reference["scenarios"][sid]
    info = case["info"]

    def replay_failure(scenario: str = sid) -> str:
        return runner.run(wire.replay(reference, [scenario], require_full=True))[scenario]

    # Alter a saved light field, then replace the same report with the repaired
    # report's exact fe/16 marker. HA drops that unknown header atomically.
    light = info["device"][0]
    original = light[4]
    assert original.endswith("01")
    for payload in (original[:-2] + "00", "00fe16" + "00" * 17):
        light[4] = payload
        assert replay_failure()
    light[4] = original

    reply = next(row for row in info["device"] if row[4] == "a50c0e00400903000001")
    original = reply[4]
    reply[4] = "a50c0e00400103000001"  # Valid earlier Zero Gravity reply after setting Flat.
    assert replay_failure()
    reply[4] = original

    release = case["commands"]["lease:expire"]["writes"][-1]
    original = release[3]
    release[3] = "05020000000100"
    assert "command lease:expire write" in replay_failure()
    release[3] = original

    second_clock = info["second"]["commands"]["sync_clock"]["writes"][0]
    original = second_clock[3]
    second_clock[3] = case["commands"]["sync_clock"]["writes"][0][3]
    assert "second clock capture differs" in replay_failure()
    second_clock[3] = original

    # A startup refusal prevents the E5000 fault probe from reaching the link.
    # Exercise the same UART property rule on the ordinary E3000/E3100 route.
    ordinary = "eshine_okin:eshine_e30003100"
    props = reference["scenarios"][ordinary]["info"]["setup"]["gatt"]["properties"]
    props[TX] = ["write"]
    assert replay_failure(ordinary).startswith("gaps:")
    props[TX] = ["write-without-response"]

    # Replace every status response with MASSAGE-SHORT-3. The supported
    # massage actions need a usable reply before writing.
    replies = []
    for instant in (0, 1):
        device = wire_contract.timeline(case, reference["chars"], instant).device
        replies.append(
            [
                [*row[:4], "a50b0e", *row[5:]] if row[4].startswith("a50b0e") else row
                for row in device
            ]
        )
    info["device"] = replies[0]
    info["second"].pop("device_changes", None)
    info["second"]["device"] = replies[1]
    assert replay_failure() == "gaps: ['massage_toggle', 'probe:active_wave'] != None"

    refused = reference["scenarios"]["eshine_okin"]["info"]
    refused["setup"]["rejected_selection"]["detail"] = "Choose any Smartbed"
    refused["build_error"] = "ValueError: Choose any Smartbed"
    assert "Choose E2000, E3000/E3100, E3101G or E5000 from the eShine app" in replay_failure("eshine_okin")
