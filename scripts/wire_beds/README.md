# Testing one receiver family

Use the controller module name as the family. The bed type and app name can
differ from it. For example, `caresse_limoss` belongs to `fsm_relax`.

| File | Role |
| --- | --- |
| `scripts/wire_beds/<family>.py` | Receiver behavior and route selection |
| `tests/fixtures/wire_inputs/<family>.json` | Capture cases, GATT layouts, environment and startup |
| `tests/test_wire_<family>.py` | Independent examples, negative cases and checks on the resulting traffic |
| `tests/fixtures/wire_snapshot/<family>.json` | Generated self-contained reference |

Changes in different families can be made in separate checkouts. Keep the
index, shared layouts, schema, tracker, virtual clock and call resolver with
one owner. A new operation needed by two families belongs in the common
harness. Never patch the production controller to get a passing capture.

## Build the receiver

1. Identify the exact app, version, transport and route. Check the frozen
   report's checksum manifest. Derive the model and literal examples from
   its command table, parser, traces and vector results. State what is
   synthetic, such as initial values, elapsed travel and reply latency.
   Keep the source files and any audit material outside the repository.
2. Define `build(route: Route) -> Recipe | None`. A public module registers
   its filename by default. Use `BED_TYPES` for a family with several bed
   types. Return `None` on unowned routes. Private helpers start with an
   underscore. Each invocation must start with a fresh receiver. Select
   products by `route.variant`, `route.entry_data` (including defaults)
   and `route.layout`. Keep scenario IDs as labels. Put synthetic initial
   conditions such as a locked receiver or a busy first reply in the input
   scenario's `receiver_options`. Only the capture model consumes them.
   Replay gets the resulting device events directly from the file.
3. Implement `respond(action, uuid, data, now_ms, notify)`. Return bytes for
   reads and `b""` for other operations. Use the documented characteristic
   for notifications. Model state transitions, authentication sequence,
   position and release only where supported. A write-only app can still
   check command bytes and release order. Do not invent an incoming frame.
   An exception from the receiver invalidates the capture even if a
   controller catches it.
   If two services reuse a characteristic UUID, set `service_scoped` to
   true in the explicit GATT layout. Implement an additional
   `respond_gatt(action, service_uuid, uuid, data, now_ms, notify)` to receive
   the selected service. Notifications on repeated UUIDs use that service
   unless the model specifies `service_uuid/uuid`. The file records the
   service for each ambiguous operation, including subscriptions.
4. Keep the old scenario and command IDs. Remove superseded fixed replies.
   Use `Recipe.connect` to replace startup, `startup` to append hooks,
   `extra` to add calls and `observe_after_notify` or `observe_after` to
   sample public diagnostics. A changed connection can make additional
   actions reachable. Check the first and last frames of both lease endings.
   If a tap finishes early but the motor supports a renewable native timed
   move, use `timed_lease=True` to hold it up to the controller's ceiling.
   If the scheduler extends a pulsed cover by raising its repeat count,
   use `pulse_lease=True`. The original tap settings return after the hold.
   If the renewable control has a name, use `lease_control="head_up"`
   with the exact action the controller offers. Pick one of these paths.
   If the previous commands left a selector on a route that cannot hold,
   use `lease_setup` for one public action to restore it. The file records
   that action as a separate command before the two holds.
   Use `renew=(1200, 800)` for a 1,200 ms lease renewed after 800 ms,
   expiring at 2,000 ms. Reserve `FiniteProbe` for controls without a
   renewable hold. A STOP during a write can cancel it before delivery.
   Check `info.interrupted_writes` before assuming the receiver saw it.
   If necessary, use `stop_ms` between refreshes and add a separate case
   for the interrupted write. The lease helper runs STOP in a fresh command
   context that includes the interrupted operation. Check any additional
   releases against the coordinator before treating them as defects.
   Check `info.time_controls` after discovery. Cover `clock` with a successful
   `sync_clock` write. For `alarm`, program an enabled alarm at an explicit
   local time and verify its encoded time and any readback. If a report and
   the controller disagree, check the cited call sites and any accepted
   corrections. Keep an unresolved discrepancy visible even when a shorter
   plan would pass.
5. In `intended`, identify the precise rejected action, route, exception
   and relevant detail. An unexpected failure returns `None`. Confirm a
   previously explained failure cannot hide a changed outcome. Keep missing
   evidence, unsupported simulations and possible integration defects open.
   A deliberately incomplete factory selection can declare
   `rejected_selection` in its scenario input with the exact ValueError
   `detail` and a `reason` supported by the app. Both attempts must fail
   before any activity. Preserve positive scenarios for selectable products.
   When subscription succeeds but the target only offers unacknowledged
   writes, an app that explicitly requires WRITE can exercise a
   `rejected_writer` layout. Record its `uuid`, exact BleakError `detail`
   and evidence-backed `reason`. Both lease attempts stay in the plan.
   Pair every rejected control with the same working call on a compatible
   layout and test both passes. A silent device alone is insufficient.
6. Test a valid exchange and an altered input. Check independent bytes,
   response mode, characteristic, time, decoded publications and cleanup
   as applicable. If a write-only protocol has no receive parser, change a
   command or a release. For an acknowledgment, substitute an earlier valid
   reply for a different target. A stale reply can add a silent timeout
   even when all bytes sent and all state updates match. Replay compares
   `info.plan_end_ms` before the final drain to catch this on the last call.
   A replay match alone cannot verify the device model.

## State across connections

Put inputs the controller needs in the scenario so replay can use them.

- For monitored motion, set `environment.disable_angle_sensing` to `false`.
  For app-local presets, `environment.memory_store: true` keeps saved values
  by storage key across reconnects and starts empty at each instant.
- For enrollment, `Recipe.first_command` moves an existing control ahead of
  the rest of the plan. A `service_info` scanner can supply `manufacturer_data`
  as decimal company IDs mapped to hex strings. Set
  `environment.reconnect_on_disconnect` to `true` when the controller requests
  a disconnect and needs its last saved app state on the next connection.

## Check and regenerate

Run from the repository root with the test environment in AGENTS.md.
The example below updates just one family. Linak, Octo and Sleeptracker
share [the reference tests](../../tests/test_wire_beds.py). New families
can keep their tests in their own files.

```sh
family=linak
uv run --no-sync python scripts/wire_snapshot.py --list --family "$family"
uv run --no-sync python scripts/wire_snapshot.py --family "$family" --update-family
uv run --no-sync python scripts/wire_snapshot.py --family "$family" --check --require-full
uv run --no-sync python -I -S scripts/wire_contract.py "tests/fixtures/wire_snapshot/$family.json"
uv run --no-sync pytest -n 0 -q tests/test_wire_beds.py
```

The update rejects lost commands or cases. Compare existing traffic at both
instants using offsets from each command's start. If new device feedback
makes a previously active command silent, keep a positive example in a
state where the action should still write. For example, turn a light off
before checking an idempotent light-on action. For a partial implementation omit
`--require-full` to diagnose replay, then run it again for acceptance.
A passing check covers both clock instants, two hash seeds, the committed
bytes and replay from the saved inputs. Keep failure reasons visible.

Check for tests outside the family that read these snapshots or depend on
old fixed replies. For example, `test_jmc_vectors.py` checks Jensen writes
against the codec's vector inventory. Verify a new target against the saved
or reported position before freezing it as a synthetic example.

```sh
rg 'wire_store\.load\(|scenario\.replies|\.capture_client\(' tests -g 'test_*.py' -g '!test_wire_*.py'
```

## Assemble

Run `uv run --no-sync python scripts/wire_snapshot.py --check` after combining
families. The complete regeneration command, without arguments, promotes
new scenario IDs into the shared index. Existing UUID aliases stay fixed.
Export a single file without constructing any controllers as follows.

```sh
uv run --no-sync python -m scripts.wire_store join tests/fixtures/wire_snapshot /tmp/wire.json
uv run --no-sync python -I -S scripts/wire_contract.py /tmp/wire.json
uv run --no-sync python scripts/wire_snapshot.py --replay /tmp/wire.json
```

The standard-library reader expands repeats, aliases, background operations
and the second instant. The replay command runs the integration against the
recorded input stream. See the docstring of `scripts/wire_snapshot.py` for
the schema and execution rules.
