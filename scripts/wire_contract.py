"""Expand and check schema 4 timelines with only the Python standard library.

Run python -I -S scripts/wire_contract.py FILE on a standalone family.
Use --planned-only on a mixed export. Refuse to infer any missing plan.
This checks the file's internal consistency, independent of controller replay.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, NamedTuple


class Operation(NamedTuple):
    at_ms: int
    command: str
    characteristic: str
    kind: str | bool | None
    payload: bytes


class Timeline(NamedTuple):
    operations: list[Operation]
    device: list[list[Any]]
    published: list[list[Any]]


def read_json(path: Path) -> dict:
    """A repeated key could silently discard a command, argument or entire scenario."""
    def unique(pairs: list[tuple[str, Any]]) -> dict:
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError(f"duplicate JSON key in {path}")
        return result

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def same_json(left: Any, right: Any) -> bool:
    """Python equates 0 and False, but wire modes and published values are typed."""
    return left is right or (
        left == right
        and json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)
    )


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _ms(value: Any) -> int:
    _require(type(value) is int and value >= 0, f"bad time or ordinal {value!r}")
    return value


def _stream(info: dict, overlay: dict, key: str) -> list:
    changes = overlay.get(key + "_changes", [])
    _require(not (changes and key in overlay), f"ambiguous {key} overlay")
    stream = list(overlay.get(key, info[key]))
    previous = -1
    for index, record in changes:
        _require(previous < _ms(index) < len(stream), f"invalid {key} patch")
        stream[index] = record
        previous = index
    return stream


def ordered(commands: dict, delta: dict) -> list[tuple[str, dict]]:
    """Step numbers, never JSON member order, determine execution order."""
    _require(not delta.keys() - commands.keys(), "second instant adds commands")
    run = {**commands, **delta}
    rows = sorted(run.items(), key=lambda item: _ms(item[1]["step"]))
    _require(bool(rows) and rows[0][0] == "connect" and "start" in rows[0][1]["call"], "missing startup")
    previous = None
    for step, (name, row) in enumerate(rows):
        call = row["call"]
        _require(isinstance(call, dict) and bool(call) and row["step"] == step, "missing or duplicate command step")
        if name == "connect":
            _require(isinstance(call["start"], list), "missing startup plan")
        elif name == "background":
            _require(call == {"background": True} and row["status"] == "background", "bad background marker")
        elif name == "disconnect":
            _require(call == {"prepare_disconnect": True} and step == len(rows) - 1, "bad disconnect action")
        if "pulse_lease" in call:
            move = call.get("move", {})
            _require(
                call["pulse_lease"] is True and call.get("mode") == "stream"
                and call.get("lease") in ("expire", "stop") and _ms(call.get("ceiling_ms")) > 0
                and isinstance(move, dict)
                and move.get("entity") == "cover" and move.get("action") in ("open", "close"),
                "pulsed leases require a streaming cover",
            )
        if "cancel_only" in call:
            _require(
                call["cancel_only"] is True and call.get("mode") == "finite_probe"
                and call.get("lease") == "stop" and "move" in call and "stop" not in call
                and call.get("ceiling_ms") is None and not call.get("renew_after_ms"),
                "only a finite STOP probe can cancel without a STOP action",
            )
        if "stop" in call:
            move = call.get("move", {})
            _require(
                call.get("lease") == "stop" and move.get("entity") == "cover" and move.get("key")
                and call["stop"] == {"entity": "cover", "key": move["key"], "action": "stop"},
                "lease STOP must target the moving cover",
            )
        if "expect" in call:
            _require(call["expect"] in ("write", "supported"), "unknown command expectation")
        _require(step == commands[name]["step"] and same_json(call, commands[name]["call"]),
                 f"changed plan at second instant: {name}")
        if "reconnect" in call:
            _require(isinstance(call["reconnect"], list) and call["after"] == previous, "reconnect out of order")
        if row["status"] == "same":
            source = run.get(row["as"])
            if not source or source["status"] == "same" or source["step"] >= step:
                raise ValueError(f"invalid alias: {name}")
            _require(row["ok"] == source["status"] and "writes" not in row, f"ambiguous alias {name}")
        previous = name
    return rows


def _operations(
    commands: dict, delta: dict, chars: dict, plan_end: int | None,
) -> list[Operation]:
    foreground: list[Operation] = []
    background: list[Operation] = []
    ids: list[int] = []
    now = 0
    for name, row in ordered(commands, delta):
        call = row["call"]
        if name == "background":
            ids = row["operation_ids"]
            target, start = background, 0
        else:
            start = _ms(row["at_ms"])
            _require(start >= now, f"backwards command time at {name}")
            now = start
            target = foreground
        source = row["as"] if row["status"] == "same" else name
        original = delta.get(source, commands[source])
        offset = len(target)
        for at, char, kind, payload, count, interval in original.get("writes", []):
            _require(_ms(count) > 0, "empty GATT run")
            # Only the base clock uses aliases. A replacement carries full UUIDs.
            uuid = char if source in delta else chars[char]
            is_write = kind is None or type(kind) is bool or kind == "advertise"
            _require(is_write or kind in {"notify", "unnotify", "read", "pair", "disconnect"}, "bad GATT kind")
            _require(is_write or not payload, "unexpected GATT payload")
            if kind == "advertise":
                _require(uuid == "manufacturer:fff0" and len(payload) == 48, "invalid manufacturer value")
            else:
                _require(uuid == "-" if kind in {"pair", "disconnect"} else len(uuid) == 36, "expected full UUID")
            data = bytes.fromhex(payload)
            origin, spacing = start + _ms(at), _ms(interval)
            for repeat in range(count):
                time = origin + repeat * spacing
                target.append(Operation(time, name, uuid, kind, data))
        if plan_end is not None and name != "background":
            if name == "disconnect":
                _require(start >= plan_end, "disconnect before plan end")
            else:
                _require(start <= plan_end, f"command after plan end: {name}")
                if len(target) > offset:
                    _require(target[-1].at_ms <= plan_end, f"operation after plan end: {name}")
        if "steps" in call:
            boundaries = row["step_starts"]
            _require(bool(boundaries) and boundaries[0] == [0, 0], f"missing first action in {name}")
            _require(len(boundaries) <= len(call["steps"]), f"too many actions in {name}")
            if row["status"] in {"ok", "no_writes"}:
                _require(len(boundaries) == len(call["steps"]), f"incomplete sequence in {name}")
            prev_t = prev_n = 0
            for t, n in boundaries:
                _require(prev_t <= _ms(t) and prev_n <= _ms(n) <= len(target) - offset, "invalid action boundary")
                _require(n == 0 or target[offset + n - 1].at_ms <= start + t, "action before prior operation")
                _require(offset + n == len(target) or target[offset + n].at_ms >= start + t, "late action start")
                prev_t, prev_n = t, n
    _require(len(ids) == len(background), "background count")
    total = len(foreground) + len(background)
    last = 0
    for position in ids:
        _require(last < _ms(position) <= total, "background operation order")
        last = position
    reserved = set(ids)
    fg, bg = iter(foreground), iter(background)
    operations = [next(bg if i in reserved else fg) for i in range(1, total + 1)]
    for before, after in zip(operations, operations[1:], strict=False):
        _require(before.at_ms <= after.at_ms, f"operation order at {after.command}")
    return operations


def _time_control(call: dict) -> str | None:
    """Match the invoked operation, independent of the row's display name."""
    method = call.get("method")
    if method == "sync_clock":
        return "clock"
    if method == "configure_alarm":
        args = call.get("args")
        if not args or not isinstance(args[0], dict):
            return None
        request = args[0].get("alarm")
    elif method == "configure_clock_alarm":
        request = call.get("kwargs")
    elif method == "operation" and call.get("args") in (["add"], ["edit"]):
        request = call.get("kwargs")
        if not isinstance(request, dict):
            return None
        weekdays = request.get("weekdays")
        if (
            request.get("mode") not in (
                "anti_snoring", "zero_gravity", "tv_position", "memory1", "memory2", "memory3",
            )
            or not isinstance(weekdays, dict) or weekdays.keys() != {"tuple"}
            or not isinstance(weekdays["tuple"], list)
            or any(type(day) is not int or not 0 <= day <= 6 for day in weekdays["tuple"])
            or (call["args"] == ["edit"] and (
                type(request.get("alarm_id")) is not int or not 1 <= request["alarm_id"] <= 7
            ))
        ):
            return None
    elif method == "set_alarm":
        # Symphony prepares a mode first. OnlySnore writes a numbered slot.
        request = call.get("kwargs")
        if not isinstance(request, dict) or not (
            {"week", "mode"} <= request.keys()
            or request.keys() == {"slot", "enabled", "hour", "minute", "week", "type_index", "soft"}
        ):
            return None
    elif call.get("service") == "gmmotor.request":
        request = call.get("data")
        if not isinstance(request, dict) or request.get("operation") not in ("alarm_at", "repeat_alarm"):
            return None
        if request["operation"] == "repeat_alarm" and request.get("status", 1) != 1:
            return None
    elif call.get("service") == "majestichome.request":
        request = call.get("data")
        if not isinstance(request, dict) or request.get("operation") not in ("new", "set"):
            return None
    elif call.get("service") == "sonicsleep.request":
        request = call.get("data")
        if not isinstance(request, dict) or request.get("operation") not in ("new", "edit"):
            return None
    elif call.get("service") == "ultramatic.set_alarm":
        request = call.get("data")
    elif call.get("service") in ("goodvibe.request", "hjbed.request", "okimiki.request"):
        request = call.get("data")
        if not isinstance(request, dict) or request.get("operation") not in ("single", "repeat"):
            return None
        local = request.get("local_time")
        # IQRM single always programs a countdown. Cancellation is a separate operation.
        countdown = call["service"] == "okimiki.request" and request["operation"] == "single"
        if (
            (countdown or request.get("enabled") is True) and isinstance(local, list) and len(local) == 2
            and type(local[0]) is int and 0 <= local[0] < 24
            and type(local[1]) is int and 0 <= local[1] < 60
        ):
            return "alarm"
        return None
    elif call.get("service") == "mlily_remote.request":
        request = call.get("data")
        if not isinstance(request, dict) or request.get("operation") != "alarm":
            return None
    elif call.get("service") == "doublesleep.request":
        request = call.get("data")
        if not isinstance(request, dict) or request.get("action") != "alarm":
            return None
        days = request.get("weekdays", [])
        if (
            request.keys() <= {
                "action", "device_id", "side", "hour", "minute", "alarm_preset", "weekdays", "alarm_massage"
            }
            and request.get("alarm_preset") in ("zero_g", "flat", "memory_1", "memory_2", "vibration")
            and isinstance(days, list)
            and all(day in ("sun", "mon", "tue", "wed", "thu", "fri", "sat") for day in days)
            and type(request.get("alarm_massage", False)) is bool
            and type(request.get("hour")) is int and 0 <= request["hour"] < 24
            and type(request.get("minute")) is int and 0 <= request["minute"] < 60
        ):
            return "alarm"
        return None
    elif call.get("service") == "hush_base.request":
        request = call.get("data")
        if not isinstance(request, dict):
            return None
        operation = request.get("operation")
        if operation == "time_sync":
            return "clock"
        if operation not in ("alarm", "repeat_alarm"):
            return None
    else:
        return None
    if (
        isinstance(request, dict) and request.get("enabled") is True
        and request.get("time_provided", True)
        and type(request.get("hour")) is int and 0 <= request["hour"] < 24
        and type(request.get("minute")) is int and 0 <= request["minute"] < 60
    ):
        return "alarm"
    return None


def _step_wrote(row: dict, step: int, offset: int, interrupted: set[int]) -> bool:
    """A preparatory query before the alarm write must not satisfy this check."""
    start, end = 0, None
    if "steps" in row["call"]:
        starts = row.get("step_starts", [])
        if len(starts) != len(row["call"]["steps"]):
            return False
        start = starts[step][1]
        if step + 1 < len(starts):
            end = starts[step + 1][1]
            if start >= end:
                return False
    pos = 0
    for _, _, kind, _, count, _ in row.get("writes", []):
        if end is not None and pos >= end:
            break
        first = max(start, pos)
        pos += count
        last = min(end, pos) if end is not None else pos
        if first < last and (type(kind) is bool or kind is None):
            if not interrupted or any(offset + i not in interrupted for i in range(first, last)):
                return True
    return False


def missing_time_controls(case: dict) -> set[str]:
    """A query, a fixed relative delay or a disable cannot pin local alarm time."""
    info, commands = case["info"], case["commands"]
    required = set(info["time_controls"])
    if not required:
        return set()
    missing: set[str] = set()
    for overlay in ({}, info["second"]):
        pending = required.copy()
        rows = {**commands, **overlay.get("commands", {})}
        background = rows.get("background", {}).get("operation_ids", [])
        # Map global, one-based operation IDs to zero-based foreground positions.
        interrupted = {
            i - 1 - sum(b < i for b in background)
            for i, _ in overlay.get("interrupted_writes", info.get("interrupted_writes", []))
            if i not in background
        }
        position = 0
        for row in sorted(rows.values(), key=lambda row: row.get("step", 0)):
            if row["status"] == "background":
                continue
            offset = position
            if interrupted:
                source = rows[row["as"]] if row["status"] == "same" else row
                position += sum(w[4] for w in source.get("writes", []))
            if row["status"] != "ok":
                continue
            call = row.get("call", {})
            for index, op in enumerate(call.get("steps", [call])):
                if (control := _time_control(op)) and _step_wrote(row, index, offset, interrupted):
                    pending.discard(control)
            if not pending:
                break
        missing.update(pending)
    return missing


def verified_selection_refusal(case: dict) -> bool:
    """A negative factory probe must name its reason and remain completely silent."""
    info = case["info"]
    expected = info.get("setup", {}).get("rejected_selection")
    return (
        isinstance(expected, dict)
        and set(expected) == {"detail", "reason"}
        and all(isinstance(s, str) and s.strip() for s in expected.values())
        and info.get("build_error") == f"ValueError: {expected['detail']}"
        and case["commands"] == {} and info.get("device") == [] and info.get("published") == []
        and not info.get("gaps") and not info.get("connect_error")
        and same_json(info.get("second"), {"instant": 1, "commands": {}})
    )


_SIMON_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"


def _simon_subscriptions(gatt: dict) -> int:
    properties = gatt.get("properties", {})
    roles = properties.get(_SIMON_RX, properties.get("*", []))
    if not isinstance(roles, list) or "notify" not in roles:
        return 0
    return sum(uuids.count(_SIMON_RX) for _, uuids in gatt.get("services", []))


def verified_writer_refusal(case: dict, chars: dict) -> bool:
    """Simon Li 1.0.1 E17 checks WRITE on FFE9 after subscribing to each FFE4."""
    info, commands = case["info"], case["commands"]
    setup = info["setup"]
    expected = setup.get("rejected_writer")
    if not (
        isinstance(expected, dict) and set(expected) == {"uuid", "detail", "reason"}
        and all(isinstance(s, str) and s.strip() for s in expected.values())
        and info.get("bed_type") == "keeson" and setup.get("protocol_variant") == "simon_li"
        and expected["uuid"] == "0000ffe9-0000-1000-8000-00805f9b34fb"
        and expected["detail"] == "The FFE9 characteristic does not allow writes"
        and "build_error" not in info and "rejected_selection" not in setup
        and info.get("receiver") == "model" and info.get("time_controls") == []
        and info.get("device") == [] and info.get("published") == []
        and not info.get("gaps") and not info.get("connect_error") and not info.get("no_lease")
        and same_json(info.get("second"), {"instant": 1, "commands": {}})
    ):
        return False
    gatt, target = setup.get("gatt", {}), expected["uuid"]
    properties = gatt.get("properties", {})
    roles = properties.get(target, properties.get("*", []))
    subscriptions = _simon_subscriptions(gatt)
    if not (
        any(target in uuids for _, uuids in gatt.get("services", []))
        and isinstance(roles, list) and "write-without-response" in roles and "write" not in roles
        and subscriptions
    ):
        return False

    connect = commands.get("connect", {})
    writes = connect.get("writes", [])
    if not (
        connect.get("status") == "ok" and connect.get("call", {}).get("start")
        and len(writes) == 1 and isinstance(writes[0], list) and len(writes[0]) == 6
        and chars.get(writes[0][1]) == _SIMON_RX
        and same_json(writes[0][2:], ["notify", "", subscriptions, 0])
    ):
        return False
    for end in ("expire", "stop"):
        call = commands.get(f"lease:{end}", {}).get("call", {})
        if not (
            call.get("lease") == end and call.get("expect") == "write" and call.get("mode") == "stream"
            and call.get("move") and call.get("renew_after_ms")
        ):
            return False
    for name, row in commands.items():
        if name == "connect":
            continue
        if name in {"async_refresh_diagnostics", "read_positions"}:
            if row.get("call") != {"method": name, "args": [], "kwargs": {}}:
                return False
            if row.get("status") != "no_writes" or row.get("writes"):
                return False
        elif not (
            row.get("call") and row.get("status") == "error" and row.get("writes") == []
            and row.get("error") == "BleakError" and row.get("detail") == expected["detail"]
            and row.get("intended") == expected["reason"]
        ):
            return False
    return True


def has_working_writer(case: dict, snapshot: dict) -> bool:
    """Require the same control plan on the same layout with WRITE, at both clocks."""
    setup = case["info"]["setup"]
    writer = setup["rejected_writer"]["uuid"]
    calls = {name: row["call"] for name, row in case["commands"].items()}
    refused = {name for name, row in case["commands"].items() if row["status"] == "error"}
    for other in snapshot["scenarios"].values():
        info = other["info"]
        peer = info.get("setup", {})
        if (
            info.get("bed_type") != case["info"]["bed_type"] or info.get("receiver") != "model"
            or "rejected_writer" in peer or peer.get("protocol_variant") != setup["protocol_variant"]
            or peer.get("entry_data") != setup.get("entry_data")
            or peer.get("gatt", {}).get("services") != setup["gatt"]["services"]
        ):
            continue
        properties = peer["gatt"].get("properties", {})
        roles = properties.get(writer, properties.get("*", []))
        subscriptions = _simon_subscriptions(peer["gatt"])
        if not subscriptions or not isinstance(roles, list) or "write" not in roles:
            continue
        # The app requires WRITE but keeps Android's default mode on dual-property targets.
        response = "write-without-response" not in roles
        if not same_json(calls, {name: row.get("call") for name, row in other["commands"].items()}):
            continue
        for instant in (0, 1):
            try:
                trace = timeline(other, snapshot["chars"], instant)
            except (KeyError, TypeError, IndexError, ValueError):
                break
            overlay = info["second"] if instant else {}
            run = {**other["commands"], **overlay.get("commands", {})}
            if run["connect"]["status"] != "ok" or any(
                (row["ok"] if row["status"] == "same" else row["status"]) != "ok"
                for name, row in run.items() if name in refused
            ):
                break
            startup = [(op.characteristic, op.kind) for op in trace.operations if op.command == "connect"]
            if startup != [(_SIMON_RX, "notify")] * subscriptions:
                break
            interrupted = {i for i, _ in overlay.get("interrupted_writes", info.get("interrupted_writes", []))}
            delivered = {
                op.command for i, op in enumerate(trace.operations, 1)
                if i not in interrupted and op.characteristic == writer and op.kind is response and op.payload
            }
            if delivered != refused:
                break
        else:
            return True
    return False


def timeline(case: dict, chars: dict, instant: int, *, write_ms: int | None = None) -> Timeline:
    """Materialize absolute operations in trigger order, then validate both event streams."""
    info, commands = case["info"], case["commands"]
    _require(_ms(instant) in (0, 1) and _ms(info["second"]["instant"]) == 1, "unknown instant")
    overlay = info["second"] if instant else {}
    _require(isinstance(overlay.get("commands"), dict) or instant == 0, "missing second command overlay")
    delta = overlay.get("commands", {})
    device = _stream(info, overlay, "device")
    published = _stream(info, overlay, "published")
    if "rejected_selection" in info.get("setup", {}):
        _require(verified_selection_refusal(case), "invalid rejected selection")
    if "rejected_writer" in info.get("setup", {}):
        _require(verified_writer_refusal(case, chars), "invalid rejected writer")
    if "build_error" in info:
        _require(
            bool(info["build_error"]) and "setup" in info and not (commands or delta or device or published),
            "unexpected activity on a rejected selection",
        )
        return Timeline([], [], [])
    if "time_controls" in info:
        _require(info["time_controls"] in ([], ["clock"], ["alarm"], ["clock", "alarm"]),
                 "invalid time controls")
    plan_end = None
    if "plan_end_ms" in info or "plan_end_ms" in overlay:
        plan_end = _ms(info.get("plan_end_ms"))
        if "plan_end_ms" in overlay:
            plan_end = _ms(overlay["plan_end_ms"])
    operations = _operations(commands, delta, chars, plan_end)
    gatt = info.get("setup", {}).get("gatt", {})
    targets = overlay.get("gatt_services", info.get("gatt_services", {}))
    if gatt.get("service_scoped") or targets:
        _require(gatt.get("service_scoped") is True and bool(gatt.get("services")), "unknown GATT scope")
        services: dict[str, set[str]] = {}
        for service, uuids in gatt["services"]:
            for uuid in uuids:
                services.setdefault(uuid, set()).add(service)
        required = {
            str(i): services[op.characteristic] for i, op in enumerate(operations, 1)
            if len(services.get(op.characteristic, ())) > 1
        }
        _require(isinstance(targets, dict) and targets.keys() == required.keys(), "missing or extra GATT scope")
        for key, service in targets.items():
            _require(service in required[key], "wrong GATT service")
    interrupted: set[int] = set()
    for i, at_ms in overlay.get("interrupted_writes", info.get("interrupted_writes", [])):
        _require(1 <= _ms(i) <= len(operations) and i not in interrupted, "unknown or repeated interruption")
        op = operations[i - 1]
        _require(not isinstance(op.kind, str) and op.at_ms <= _ms(at_ms), "invalid interrupted write")
        if write_ms is not None:
            # Cancellation and completion can round to the same millisecond.
            _require(at_ms - op.at_ms <= _ms(write_ms), "interruption after write completion")
        interrupted.add(i)
    reads = {i for i, op in enumerate(operations, 1) if op.kind == "read"}
    closes = {i for i, op in enumerate(operations, 1) if op.kind == "disconnect"}
    subscriptions: list[Operation] = []
    active: dict[tuple[str | None, str], int] = {}
    retired: dict[int, int] = {}
    for ordinal, op in enumerate(operations, 1):
        if op.kind == "disconnect":
            retired.update((index, ordinal) for index in active.values())
            active.clear()
        elif op.kind in {"notify", "unnotify"}:
            target = targets.get(str(ordinal)), op.characteristic
            if (index := active.pop(target, None)) is not None:
                retired[index] = ordinal
            if op.kind == "notify":
                active[target] = len(subscriptions)
                subscriptions.append(op)
    last_loss = -1
    now = 0
    for t, trigger, kind, uuid, payload, *args in device:
        _require(_ms(t) >= now, "out-of-order receiver event")
        now = t
        bytes.fromhex(payload)
        if isinstance(trigger, str):
            prefix, _, name = trigger.partition(":")
            _require(prefix == "before" and name in commands, "unknown input boundary")
            _require(t >= delta.get(name, commands[name])["at_ms"], "input before command boundary")
        else:
            _require(1 <= _ms(trigger) <= len(operations), "unknown trigger")
            _require(trigger not in interrupted, "reply to an interrupted write")
            _require(operations[trigger - 1].at_ms <= t, "input before trigger")
        if kind == "scan":
            _require(
                type(trigger) is int
                and operations[trigger - 1].kind == "advertise"
                and operations[trigger - 1].characteristic == uuid
                and not args
                and len(payload) in (32, 48),
                "unexpected manufacturer response",
            )
        elif kind in {"value", "read_error"}:
            _require(trigger in reads, "duplicate or unsolicited read response")
            read = operations[trigger - 1]
            _require((read.characteristic, read.at_ms) == (uuid, t), "wrong read target or time")
            _require(not args if kind == "value" else len(args) == 1 and not payload, "malformed read")
            reads.remove(trigger)
        elif kind == "notify":
            (index,) = args
            _require(_ms(index) < len(subscriptions), "unknown subscription")
            sub = subscriptions[index]
            _require(sub.characteristic == uuid and sub.at_ms <= t, "wrong notification target or time")
            _require(sub.at_ms >= last_loss, "notification on a lost link")
            if index in retired:
                # Events and unsubscribe can share a rounded millisecond.
                end = retired[index]
                _require(t <= operations[end - 1].at_ms and (isinstance(trigger, str) or trigger < end),
                         "notification on a retired subscription")
        else:
            _require(kind == "disconnect" and uuid == "-" and not payload and args in ([], ["link_loss"]),
                     "bad disconnect")
            if args:
                last_loss = t
            else:
                _require(trigger in closes and operations[trigger - 1].at_ms == t, "unexpected disconnect")
                closes.remove(trigger)
    _require(not reads, "missing read response")
    _require(not closes, "unacknowledged disconnect")
    now = consumed = 0
    for t, n, kind, key, _ in published:
        _require(_ms(t) >= now and consumed <= _ms(n) <= len(device), "out-of-order publication")
        _require(kind in {"state", "position", "diagnostic"} and bool(key), "invalid publication")
        _require(not n or device[n - 1][0] <= t, "published before input")
        _require(n == len(device) or device[n][0] >= t, "published after unconsumed input")
        now, consumed = t, n
    return Timeline(operations, device, published)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--planned-only", action="store_true", help="count and skip legacy scenarios")
    args = parser.parse_args()
    data = read_json(args.file)
    _require(data["schema"] == 4 and len(data["capture"]["instants"]) == 2, "unsupported schema")
    checked = skipped = errors = operations = inputs = outputs = 0
    for sid, case in data["scenarios"].items():
        if "second" not in case["info"] and "call" not in case["commands"].get("connect", {}):
            skipped += 1
            continue
        try:
            for clock in (0, 1):
                stream = timeline(case, data["chars"], clock, write_ms=_ms(data["capture"]["write_ms"]))
                operations += len(stream.operations)
                inputs += len(stream.device)
                outputs += len(stream.published)
            if "rejected_writer" in case["info"].get("setup", {}):
                _require(has_working_writer(case, data), "missing working writer for rejected controls")
            checked += 1
        except (KeyError, TypeError, IndexError, ValueError) as err:
            print(f"{sid}: {err}")
            errors += 1
    print(f"{checked} checked at both instants, {skipped} without plans, {errors} errors")
    print(f"{operations} operations, {inputs} device events, {outputs} publications")
    return int(not checked or errors > 0 or (skipped > 0 and not args.planned_only))


if __name__ == "__main__":
    raise SystemExit(main())
