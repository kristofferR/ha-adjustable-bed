"""ENSO 1.0.7 bed-only examples v1–v10, v14 and the A01–A04 audit."""

import asyncio

import pytest

from custom_components.adjustable_bed.profiles.richmat_stop import OWN_ONE_BYTE_CODES
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Bed, Route
from scripts.wire_beds.enso2 import build
from tests.richmat_key_tables import all_off

_SIG = "-0000-1000-8000-00805f9b34fb"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_ENDPOINTS = {
    "w1": (_W1_TX, _W1_RX),
    "w2": ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611"),
    "w4": ("0000fff2" + _SIG, "0000fff1" + _SIG),
    "n1": (_N1_TX, _N1_RX),
    "property": ("0000ffb1" + _SIG, "0000ffb2" + _SIG),
}
_END = "6e01006edd"
_ROUTES = {
    "enso2": ("E3RM", "w1", 150, "6e01002493", _END),
    "enso2:bcrm": ("BCRM", "w1", 150, "6e01002493", _END),
    "enso2:btrm": ("BTRM", "w1", 150, "6e01022495", "6e01026edf"),
    "enso2:framed": ("6BRM", "w1", 150, "6e01002493", _END),
    "enso2:property": ("Y6RM", "property", 150, "24", "6e"),
    "enso2:raw": ("6BRM", "n1", 170, "34", "6e"),
    "enso2:twrm": ("TWRM", "n1", 110, "34", "6e"),
    "enso2:w2": ("U3RM", "w2", 150, "6e01002493", _END),
    "enso2:w4": ("A9RM", "w4", 150, "6e01002493", _END),
}


def _receiver(sid: str) -> Bed:
    settings, layout = wire_inputs.case(sid)
    recipe = build(
        Route(
            "enso2",
            settings.protocol_variant,
            "independent",
            layout,
            settings.entry_data,
            settings.receiver_options,
        )
    )
    assert recipe
    return recipe.bed


def test_command_boundary_and_end_must_release_the_same_mode() -> None:
    bed = _receiver("enso2:btrm")
    replies: list[str] = []

    def send(frame: str, action: str = "write", uuid: str = _W1_TX) -> None:
        bed.respond(
            action, uuid, bytes.fromhex(frame), 0, lambda _, value: replies.append(value.hex())
        )

    with pytest.raises(ValueError, match="GATT"):
        send("6e02010071")
    send("", "subscribe", _W1_RX)
    with pytest.raises(ValueError, match="startup"):
        send("6e0a000179")
    send("6e02010071")
    send("6e0a000179")
    send("6e1a000088")
    assert replies == ["6e0e00017d"]
    with pytest.raises(ValueError, match="GATT"):
        send("6e01002493", uuid=_W1_RX)
    with pytest.raises(ValueError, match="checksum"):
        send("6e01012493")
    with pytest.raises(ValueError, match="mode"):
        send("6e01032496")
    send("6e01012494")
    with pytest.raises(ValueError, match="missing END"):
        send("", "before", "-")
    with pytest.raises(ValueError, match="changed mode"):
        send(_END)
    with pytest.raises(ValueError, match="before END"):
        send("6e01022495")
    send("6e01016ede")
    send("", "before", "-")


def test_property_fallback_requires_opt_in_and_the_last_roles_on_service_three() -> None:
    settings, layout = wire_inputs.case("enso2:property")
    assert build(Route("enso2", "Y6RM", "probe", layout, {})) is None
    chars = list(layout["services"].values())[2]
    chars[:0] = ["0000ffb3" + _SIG, "0000ffb4" + _SIG]
    layout["properties"][chars[0]] = ["write"]
    layout["properties"][chars[1]] = ["notify"]
    recipe = build(Route("enso2", "Y6RM", "probe", layout, settings.entry_data))
    assert recipe
    with pytest.raises(ValueError, match="GATT"):
        recipe.bed.respond("subscribe", chars[1], b"", 0, lambda *_: None)
    recipe.bed.respond("subscribe", chars[-1], b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="GATT"):
        recipe.bed.respond("write", chars[0], bytes.fromhex("6e08010178"), 0, lambda *_: None)
    # A broken higher-priority fixed service must block the fallback.
    layout["services"]["0000fee9" + _SIG] = [_W1_RX]
    assert build(Route("enso2", "Y6RM", "probe", layout, settings.entry_data)) is None


def test_raw_alarm_needs_the_high_frame_and_a_supported_wake_action() -> None:
    bed = _receiver("enso2:property")
    tx, rx = _ENDPOINTS["property"]
    replies: list[str] = []

    def send(frame: str) -> None:
        bed.respond(
            "write", tx, bytes.fromhex(frame), 0, lambda _, value: replies.append(value.hex())
        )

    bed.respond("subscribe", rx, b"", 0, lambda *_: None)
    send("6e08010178")
    send("6e0a000179")
    send("6e1a000088")
    assert replies == ["6e0901", "0078", "6e0e00017d"]
    with pytest.raises(ValueError, match="encoding"):
        send("6e01002493")
    send("6e05ce0041")
    with pytest.raises(ValueError, match="accessory frames"):
        bed.respond("before", "-", b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="wake action"):
        send("6e060079ed")  # Both massage zones are absent on this remote.
    detail = "This layout or receiver does not offer the requested alarm."
    assert bed.intended("alarm:both", "ServiceValidationError", detail, declared=True) is None
    send("6e060045b9")
    assert replies[3:] == ["6e07010177"]
    assert bed.intended("alarm:both", "ServiceValidationError", detail, declared=True)
    assert bed.intended("alarm:both", "ServiceValidationError", "changed", declared=True) is None
    assert bed.intended("alarm:enable", "ServiceValidationError", detail, declared=True) is None


def _run(
    sid: str, instant: int
) -> tuple[dict, wire_contract.Timeline, dict[str, list[tuple[int, str]]]]:
    snapshot = wire_store.load(family="enso2")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    delta = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    wire = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = {}
    for op in wire.operations:
        if isinstance(op.kind, bool):
            offset = op.at_ms - rows[op.command]["at_ms"]
            writes.setdefault(op.command, []).append((offset, op.payload.hex()))
    return rows, wire, writes


@pytest.mark.parametrize("instant", (0, 1))
def test_transports_startup_and_renewed_motion(instant: int) -> None:
    snapshot = wire_store.load(family="enso2")
    assert snapshot["scenarios"].keys() == _ROUTES.keys()
    for sid, (model, link, tick, up, end) in _ROUTES.items():
        rows, wire, writes = _run(sid, instant)
        case = snapshot["scenarios"][sid]
        info = case["info"]
        assert info["receiver"] == "model"
        setup = info["setup"]
        assert setup["protocol_variant"] == setup["entry_data"]["ble_device_name"] == model
        assert not any(row[2] == "position" for row in wire.published)
        tx, rx = _ENDPOINTS[link]
        framed = link in {"w1", "w2", "w4"}
        props = setup["gatt"]["properties"]
        assert props[tx] == (["write"] if framed else ["write-without-response"])
        assert props[rx] == (["indicate"] if link == "property" else ["notify"])
        for op in wire.operations:
            if op.kind == "notify":
                assert op.characteristic == rx and op.command in {
                    "connect",
                    "reconnect:fault:link_loss",
                }
            else:
                assert op.characteristic == tx and op.kind is framed
        for t, trigger, kind, uuid, _, subscription in wire.device:
            if kind == "notify":
                op = wire.operations[trigger - 1]
                assert (t, uuid) == (op.at_ms + 7, rx)
                assert subscription == int(op.command == "reconnect:fault:link_loss")

        alarm = model in {"BCRM", "A9RM", "Y6RM"}
        assert info["time_controls"] == (["alarm"] if alarm else [])
        assert not wire_contract.missing_time_controls(case)
        startup = [(300, "6e02010071")] if framed else []
        queries = (["6e08010178"] if alarm else []) + ["6e0a000179", "6e1a000088"]
        startup.extend(((307 if framed else 0) + 507 * i, q) for i, q in enumerate(queries))
        assert wire.operations[0].kind == "notify"
        assert writes["connect"] == startup
        for name, elapsed in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = rows[name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert row["ended_ms"] == elapsed
            ticks = list(range(0, elapsed, tick))
            assert row["before_release"] == len(ticks)
            moved = len(ticks) + 1
            assert writes[name][:moved] == [(ms, up) for ms in ticks] + [(elapsed + 50, end)]
            # The scheduler's Stop presses all off, except on a remote with codes of its own.
            after = [frame for _, frame in writes[name][moved:]]
            own = model in OWN_ONE_BYTE_CODES and not framed
            assert after == ([] if own or name == "lease:expire" else [all_off(end), end])
        if model == "BTRM":
            assert writes["mode:2"] == [(ms, "6e01012494") for ms in range(0, 500, 150)] + [
                (550, "6e01016ede")
            ]
            assert [r[4] for r in wire.published if r[3] == "enso2_mode"][-3:] == [
                "mode_2",
                "mode_3",
                "mode_2",
            ]
        if model == "TWRM":
            assert writes["button:enso2_lounge"] == [(0, "32"), (157, "6e")]


@pytest.mark.parametrize("instant", (0, 1))
def test_memory_and_preset_release_select_the_next_motor(instant: int) -> None:
    _, _, writes = _run("enso2", instant)
    # A02 describes eligible polls, without guaranteeing fast-UP atomicity.
    for slot, (recall, program) in enumerate(
        (
            ("6e01002e9d", "6e01002b9a"),
            ("6e01002f9e", "6e01002c9b"),
            ("6e0100309f", "6e01002d9c"),
            ("6e0100b221", "6e0100b322"),
        ),
        1,
    ):
        assert writes[f"memory_recall_{slot}"] == [(ms, recall) for ms in range(0, 1000, 150)] + [
            (1050, _END)
        ]
        name = f"memory_program_{slot}"
        assert writes[name] == [(0, program), (57, _END)]
    rows, _, writes = _run("enso2:w2", instant)
    assert writes["hold_selected_motor_up"][0] == (0, "6e01003fae")
    for name, preset, next_key, wait in (
        ("zero_gravity", "6e010045b4", "6e010041b0", 0),
        ("lounge", "6e010059c8", "6e010071e0", 0),
        ("zero_gravity_2", "6e01006bda", "6e01003fae", 0),
        ("save_lounge", "6e010065d4", "6e010072e1", 3000),
    ):
        row = f"selected:{name}"
        assert rows[row]["step_starts"] == [[0, 0], [wait + 164, 2]]
        assert writes[row] == [
            (wait, preset),
            (wait + 157, _END),
            (wait + 164, next_key),
            (wait + 314, next_key),
            (wait + 464, next_key),
            (wait + 614, next_key),
            (wait + 714, _END),
        ]


@pytest.mark.parametrize("instant", (0, 1))
def test_accessory_replies_toggle_and_complete_aroma_save(instant: int) -> None:
    _, wire, writes = _run("enso2", instant)
    assert writes["rgb:source_vector"] == [(0, "6e0cff128b6e0d345605")]
    assert writes["number:enso2_light_timer=300"] == [(0, "6e0b012ca6")]
    assert writes["button:enso2_under_bed_light_on_off"] == [(0, "6e01003cab"), (157, _END)]
    assert [v for _, _, _, key, v in wire.published if key == "under_bed_lights_rgb"][-1] == [
        18,
        52,
        86,
    ]
    assert [event[4] for event in wire.device] == [
        "6e0e00037f",
        "6e1a000189",
        "6e0e00017d",
        "6e1a00038b",
        "6e1a00028a",
    ]
    for number, status, request in ((1, True, "6e0a000179"), (3, False, "6e01003cab")):
        at, ordinal, *_ = wire.device[number - 1]
        assert wire.operations[ordinal - 1].payload.hex() == request
        assert [at, number, "state", "under_bed_lights_on", status] in wire.published
    for name, index, status in (("aroma:save", 4, "rejected"), ("aroma:retry", 5, "accepted")):
        assert writes[name] == [(0, "6e1b003cc5"), (157, "6e1c00018b"), (314, "6e1d000c97")]
        at, ordinal, *_ = wire.device[index - 1]
        trigger = wire.operations[ordinal - 1]
        assert (trigger.command, trigger.payload.hex()) == (name, "6e1d000c97")
        assert [at, index, "state", "enso2_aroma_status", status] in wire.published
    rows, wire, _ = _run("enso2:framed", instant)
    assert not wire.device and "number:enso2_light_timer=300" not in rows
    assert rows["light_color"]["intended"] and not rows["light_color"]["writes"]


@pytest.mark.parametrize("instant", (0, 1))
def test_alarm_gates_countdowns_and_acknowledgments(instant: int) -> None:
    # The first clock crosses a minute during the longer A9RM plan.
    for sid, low, high in (
        (
            "enso2:bcrm",
            "6e052c009f" if instant else "6e05a00013",
            "6e060045b9" if instant else "6e060545be",
        ),
        ("enso2:property", "6e05fa006d" if instant else "6e05cd0040", "6e060045b9"),
        ("enso2:w4", "6e05fa006d" if instant else "6e05cd0040", "6e060045b9"),
    ):
        rows, wire, writes = _run(sid, instant)
        assert writes["alarm:enable"] == [(0, low), (307, high)]
        assert writes["alarm:cancel"] == [(0, "6e05000073"), (307, "6e06000074")]
        if sid == "enso2:bcrm":
            # The status-7 button works without a Settings presence notification.
            assert not any(event[4] == "6e09010078" for event in wire.device)
        elif sid == "enso2:property":
            assert [event[1:5] for event in wire.device[:2]] == [
                [2, "notify", _ENDPOINTS["property"][1], chunk] for chunk in ("6e0901", "0078")
            ]
            for name in ("alarm:both", "aroma:unavailable"):
                assert rows[name]["intended"] and not rows[name]["writes"]
            for option, frame in (
                ("toggle", "6e01005ecd"),
                ("10", "6e01005fce"),
                ("20", "6e010063d2"),
                ("30", "6e010061d0"),
            ):
                assert writes[f"select:enso2_timer_options={option}"] == [(0, frame)]
        else:
            assert wire.device[0][4] == "6e09010078"
            assert writes["alarm:both"] == [(0, low), (307, "6e060079ed")]
        acknowledgments = [
            (i, event) for i, event in enumerate(wire.device, 1) if event[4].startswith("6e07")
        ]
        commands = (
            ["alarm:enable"] + (["alarm:both"] if sid == "enso2:w4" else []) + ["alarm:cancel"]
        )
        for name, (i, (at, ordinal, _, _, frame, _)) in zip(commands, acknowledgments, strict=True):
            trigger = wire.operations[ordinal - 1]
            assert trigger.command == name and trigger.payload[1] == 6
            cancelled = name == "alarm:cancel"
            assert frame == ("6e07010278" if cancelled else "6e07010177")
            assert [
                at,
                i,
                "state",
                "enso2_alarm_status",
                "cancelled" if cancelled else "set",
            ] in wire.published


@pytest.mark.parametrize("instant", (0, 1))
def test_link_loss_during_6brm_motion_and_recovery(instant: int) -> None:
    rows, wire, writes = _run("enso2:raw", instant)
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 220
    assert writes["fault:link_loss"] == [(0, "34")]
    assert writes["stop:motor_1_open"] == [(0, "34"), (170, "34"), (350, "6e"), (357, "6e")]
    lost = fault["at_ms"] + 90
    assert wire.device[1] == [lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    assert [lost, 2, "state", "under_bed_lights_on", None] in wire.published
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["handles"] == [[258, _N1_TX], [259, _N1_RX]]
    assert writes[reconnect] == writes["connect"]
    assert wire.device[-1][3:] == [_N1_RX, "6e0e00017d", 1]
    assert writes["fault:recovered"] == [(0, "37"), (170, "37"), (340, "37"), (550, "6e")]


def test_replay_rejects_stale_aroma_ack_and_a_corrupt_fragment() -> None:
    snapshot = wire_store.load(family="enso2")
    cases = snapshot["scenarios"]
    selected = ["enso2", "enso2:property"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, selected, require_full=True)) == {}
        # A valid ACK for the previous save leaves the writes unchanged.
        replies = cases["enso2"]["info"]["device"]
        replies[-1][4] = replies[-2][4]
        cases["enso2:property"]["info"]["device"][1][4] = "0079"
        diff = runner.run(wire_snapshot.replay(snapshot, selected, require_full=True))
    assert "published" in diff["enso2"]
    assert "alarm:enable" in diff["enso2:property"]
