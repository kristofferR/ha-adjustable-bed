"""SonicSleep 1.0.4 E-GATT, E-SESSION and R179-A001 capture checks."""

from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds.sonicsleep import SonicSleep

_GATT = wire_contract.read_json(Path(__file__).parent / "fixtures/sonicsleep/gatt.json")
_LIST = "6e0820050100009c"
_LINK = "6e0820060300009f"
_NEW = "6e0d2005010101000625458396"
_NEW_REPLY = "6e200d05010201000625458397"


@pytest.mark.parametrize("gatt", _GATT, ids=[row["id"] for row in _GATT])
def test_setup_clocks_leases_and_alarm_transactions(gatt: dict) -> None:
    route = gatt["id"]
    sid = "sonicsleep" if route == "W1" else f"sonicsleep:{route}"
    data = wire_store.load(family="sonicsleep")
    case = data["scenarios"][sid]
    wire_store.require_full(case)
    tx, rx = gatt["write"], gatt["expected_notify_constant"]
    assert case["info"]["setup"]["gatt"]["services"] == [[gatt["service"], [tx, rx]]]
    exit_limit, query, down = (
        ("00", "01", "25") if route == "Nordic" else ("6e02010071", "6e08010178", "6e01002594")
    )
    clocks = (
        # UTC startup at 03:04:05 and explicit sync at 03:04:30.
        (
            ("6e0c20080201695735a5003f", "6e0d20080301380102030405ee"),
            ("6e0c20080201695735be0058", "6e0d2008030138010203041e07"),
        ),
        # Kathmandu startup at 02:19:56 and sync at 02:20:21. The app truncates TZ to +5.
        (
            ("6e0c200802016a57eef00549", "6e0d2008030138071002133843"),
            ("6e0c200802016a57ef090563", "6e0d2008030138071002141521"),
        ),
    )
    for instant, (startup, resync) in enumerate(clocks):
        timeline = wire_contract.timeline(case, data["chars"], instant)
        grouped: dict[str, list[wire_contract.Operation]] = {}
        for op in timeline.operations:
            grouped.setdefault(op.command, []).append(op)
        sub, *writes = grouped["connect"]
        assert (sub.at_ms, sub.characteristic, sub.kind) == (0, rx, "notify")
        assert [op.at_ms for op in writes] == [100, 207, 314, 421, 528]
        assert all(
            op.characteristic == tx and op.kind is False
            for ops in grouped.values()
            for op in ops
            if op is not sub
        )
        assert [op.payload.hex() for op in writes] == [exit_limit, query, _LINK, *startup]

        packets = {name: [op.payload.hex() for op in ops] for name, ops in grouped.items()}

        assert packets["sync_clock"] == list(resync)
        assert packets["alarm:list"] == [_LIST]
        assert packets["alarm:toggle_off"] == ["6e0d200501010307061e458297"]
        assert packets["alarm:toggle_on"] == [_LIST, "6e0d200501010307061e458398"]
        assert packets["alarm:new"] == [_LIST, _NEW]
        assert packets["alarm:readback"] == [_LIST]
        assert packets["alarm:toggle_raw"] == ["6e0d200501010988fafba75423"]
        assert packets["alarm:edit"] == [_LIST, "6e0d200501010900061e458296"]
        assert packets["alarm:delete"] == [_LIST, "6e082005020109a7"]
        assert packets["alarm:after_delete"] == [_LIST]
        assert "preset_zero_g" not in packets
        assert packets["button:sonicsleep_zero_gravity"] == [
            "45" if route == "Nordic" else "6e010045b4"
        ]
        assert timeline.device[:2] == [
            [214, 3, "notify", rx, "6e09010078", 0],
            [321, 4, "notify", rx, "6e200d06030200524d2d4100b3", 0],
        ]

        reads: dict[str, list[str]] = {}
        for _, trigger, kind, uuid, payload, _ in timeline.device:
            assert (kind, uuid) == ("notify", rx)
            if isinstance(trigger, int) and timeline.operations[trigger - 1].payload.hex() == _LIST:
                reads.setdefault(timeline.operations[trigger - 1].command, []).append(payload)
        assert reads["alarm:edit"] == [
            "6e200d0501020307061e458399",
            "6e200d0501020988fafba75424",
            _NEW_REPLY,
        ]
        assert reads["alarm:delete"] == [
            "6e200d0501020307061e458399",
            "6e200d0501020900061e458297",
            _NEW_REPLY,
        ]
        assert reads["alarm:after_delete"] == ["6e200d0501020307061e458399", _NEW_REPLY]
        assert _NEW_REPLY in reads["alarm:readback"]
        alarm_states = [
            value
            for _, _, kind, key, value in timeline.published
            if (kind, key) == ("state", "sonicsleep_alarms")
        ]
        assert {row["id"] for row in alarm_states[-1]} == {1, 3}
        assert alarm_states[-1][0] == {
            "id": 1,
            "opaque": 0,
            "hour": 6,
            "minute": 37,
            "mode": 0x45,
            "repeat": 0x83,
        }

        rows = {**case["commands"], **(case["info"]["second"]["commands"] if instant else {})}
        for end, elapsed, count in (("expire", 2000, 18), ("stop", 1375, 12)):
            name = f"lease:{end}"
            row = rows[name]
            assert (row["ended_ms"], row["before_release"]) == (elapsed, count)
            assert packets[name] == [down] * count
            assert [op.at_ms - row["at_ms"] for op in grouped[name]] == list(
                range(100, elapsed, 107)
            )
            angles = [
                bytes.fromhex(payload)[3]
                for _, trigger, _, _, payload, _ in timeline.device
                if isinstance(trigger, int) and timeline.operations[trigger - 1].command == name
            ]
            assert len(angles) >= 2
            assert all(a > b for a, b in zip(angles, angles[1:], strict=False))
        samples = {
            trigger: bytes.fromhex(payload)[3]
            for _, trigger, _, _, payload, _ in timeline.device
            if trigger in {"before:lease:stop", "before:alarm:list"}
        }
        assert samples["before:alarm:list"] < samples["before:lease:stop"]


async def test_discovered_properties_control_subscription_and_write_mode() -> None:
    scenario, layout = wire_inputs.case("sonicsleep:W5")
    service, chars = next(iter(layout["services"].items()))
    tx, expected_rx = chars
    alternate_rx = "00000004-3c17-d293-8e48-14fe2e4da212"
    layout["services"][service] = [tx, alternate_rx, expected_rx]
    layout["properties"][alternate_rx] = ["notify"]
    layout["properties"][tx] = ["write"]
    case = await wire_snapshot.capture_scenario(scenario, layout)
    subscribe, *writes = case["commands"]["connect"]["writes"]
    assert subscribe == [0, alternate_rx, "notify", "", 1, 0]
    assert writes[-1][3] == "6e0d20080301380102030405ee"
    assert case["second"]["commands"]["connect"]["writes"][-1][3] == "6e0d2008030138071002133843"
    assert all(uuid == tx and response is True for _, uuid, response, *_ in writes)
    assert case["device"][0][3:5] == [alternate_rx, "6e09010078"]
    assert case["commands"]["alarm:new"]["writes"][-1][3] == _NEW

    layout["properties"][tx] = ["write-without-response"]
    rejected = await wire_snapshot.capture_scenario(scenario, layout)
    connect = rejected["commands"]["connect"]
    assert connect["status"] == "error" and connect["error"] == "ValueError"
    assert connect["detail"] == "SonicSleep requires a supported writable route and notify property"
    assert not connect.get("writes")


def test_receiver_rejects_altered_writes_without_changing_state() -> None:
    w1 = next(row for row in _GATT if row["id"] == "W1")
    tx, rx = w1["write"], w1["expected_notify_constant"]
    receiver = SonicSleep(tx, rx, raw=False)
    notify = Mock()

    def write(packet: str, at_ms: int) -> None:
        receiver.respond("write", tx, bytes.fromhex(packet), at_ms, notify)

    receiver.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="out-of-order"):
        write("6e08010178", 0)
    for tick, packet in enumerate(
        (
            "6e02010071",
            "6e08010178",
            _LINK,
            # Frozen November source vectors encode a +05:30 zone as +5.
            "6e0c200802016af50180058a",
            "6e0d20080301380b0c051e0019",
        ),
        1,
    ):
        write(packet, tick * 100)
    assert receiver.epoch == (0x6AF50180, 5)
    assert receiver.calendar == datetime(2026, 11, 12, 5, 30)
    write("6e01002493", 600)
    write("6e01002493", 700)
    with pytest.raises(ValueError, match="invalid SonicSleep function"):
        write("6e01002492", 750)
    receiver.respond("before", "-", b"", 900, notify)
    assert receiver.positions == (2210, 1200)
    receiver.respond("before", "-", b"", 1900, notify)
    assert receiver.positions == (2210, 1200)

    with pytest.raises(ValueError, match="invalid SonicSleep alarm fields"):
        write("6e0d200501010308061e458298", 2000)  # Valid checksum, altered opaque byte.
    assert receiver.alarms[3] == bytes.fromhex("0307061e4583")
    write("6e0d200501010307061e458297", 2100)
    write(_LIST, 2200)
    assert receiver.alarms[3] == bytes.fromhex("0307061e4582")
    notify.assert_any_call(rx, bytes.fromhex("6e200d0501020307061e458298"))
