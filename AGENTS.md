# AGENTS.md

## Contributor pull requests

- PRs from contributors other than `kristofferR` must include `AI models used: None`
  if no AI helped create or edit the contribution. Otherwise, list every
  model used to create or edit code, tests, or PR text by its most specific
  available name, with its version if it has one, for example
  `AI models used: GPT-6 Astra`.
- Include each model's reasoning level or effort when the tool exposes it, for
  example `Reasoning levels: GPT-6 Astra: high`. If unavailable, say
  `Reasoning levels: Unavailable (not exposed by tool)`. Never guess.
  Missing or unavailable reasoning levels do not block a PR.
- Routine automated review bots need not be listed. Put this disclosure in
  the PR description, never in commit authorship or co-author trailers.

This file provides guidance for agents working with code in this repository.

## Screenshots and visual evidence

- Always open and visually inspect every screenshot and image supplied with a
  task, including attachments and images linked or embedded in issue and PR
  descriptions and comments. Reading the surrounding text, alt text, or logs
  does not replace inspecting the images.
- Correlate visible values, timestamps, labels, and UI state with the other
  evidence before drawing conclusions. If an image cannot be accessed, state
  which image is missing and the resulting limitation.

## Project Overview

This is a Home Assistant custom integration for controlling smart adjustable beds via Bluetooth Low Energy (BLE). It replaces the broken `smartbed-mqtt` addon with a native HA integration that uses Home Assistant's Bluetooth stack directly.

For every current and future bed integration, implement direct BLE bed features only. Bed Wi-Fi provisioning, SSID/password configuration, bed network administration, cloud/account services, separate Bluetooth sleep monitors (bands, pads or sensors that pair on their own rather than through the bed) and unrelated companion-app infrastructure are outside the product boundary, even when their commands travel over BLE. The Casper Base MM and SXB sleep sensors (`casper_sleep`) are the one exception: they were released before this rule and are kept as they are, with maintenance only and no new features, and the exception must never be used to extend them or to add other sensors. Freeze discovered evidence and give items outside the product boundary explicit `EXCLUDED` dispositions; never treat them as implementation debt or feature work. Home Assistant Bluetooth proxy, adapter and setup infrastructure remains supported. Bed audio is in scope: any audio control the app sends to the bed over BLE, such as speaker or music controls, volume, play/pause and track keys, sound or sonic massage, white noise, and the command that puts the bed's own speaker into Bluetooth pairing mode. Audio the phone itself plays or streams (A2DP, the app's own player) is not a bed command and stays outside.

**Current status:** Dozens of bed protocols implemented. The README's "Supported Beds" table is the single source of truth for which protocols exist and which are confirmed working — don't duplicate that list here.

**Baseline:** Work from `main`. It requires Home Assistant 2026.11.0+
and Python 3.14.2+. Start with the [documentation index](docs/README.md).

## GitHub Comment Approval

- Never post GitHub comments (issues, pull requests, discussions, releases, etc.) without explicit and specific user approval for that exact comment action.
- If approval is missing or ambiguous, ask before posting.
- Never use em dashes (—) in drafted/suggested GitHub replies. Rephrase with commas, colons, parentheses, or separate sentences instead.

### Pull request review loops

- A user request to run a PR loop for a specific PR approves only the exact
  `@coderabbitai review` comments needed by that loop: one for its then-current
  head and one for each new head produced while addressing feedback in the same
  loop. This bounded approval expires when the loop converges, the user cancels
  it, or the task changes. It does not authorize any other comment or reply.
- Do not treat `Review skipped: automatic reviews are disabled` as completion.
  Post the approved trigger, then track that specific trigger through completion.
- CodeRabbit is complete only when the newest `@coderabbitai review` trigger has
  a later `Review finished` response, the top CodeRabbit summary no longer says
  `Currently processing new changes in this PR` (or otherwise marks the review
  in progress), and the review covers the latest head commit. An older finished
  response or a green CodeRabbit status is not sufficient for a newer trigger.
- Re-fetch the top summary, trigger/reply timeline, and thread-aware review state
  after the apparent terminal transition. Do not infer completion from cached
  output captured before that transition.
- If the user has also posted `@codex review`, wait for that review and include
  its findings in the same loop.
- After addressing feedback, commit and push the fixes, resolve only the threads
  demonstrably addressed, trigger review for the new head, and continue.
- The loop is complete only when CI is green, all requested review systems have
  finished against the latest head, no unresolved actionable threads remain,
  the PR is mergeable, and the worktree is clean.

## Architecture

Key modules (not an exhaustive listing — check the folder for the rest):

```text
custom_components/adjustable_bed/
├── __init__.py           # Integration setup, migration and platform loading
├── services.py           # Generic actions, shared target resolution and admission
├── config_flow.py        # Device discovery and setup wizard
├── coordinator.py        # BLE connection management (central hub)
├── coordinator_bonds.py  # Coordinator mixin: bond verification and pairing
├── coordinator_connection.py # Coordinator mixin: connect, reconnect, idle disconnect
├── coordinator_positions.py # Coordinator mixin: position reads, hydration and seeks
├── const.py              # Constants, UUIDs, bed type definitions, feature flags
├── detection.py          # Bed type auto-detection from BLE services/names
├── controller_factory.py # Factory for creating bed controller instances
├── profile_id.py         # Schema 5 profile id: resolver, migration and setup sync
├── profile_migration.py  # Reconfigure's staged change: snapshot, preview and control changes
├── fitting_apps.py       # Apps made for beds like a configured one, from hints and services
├── previous_setup.py     # The setup Reconfigure can switch back to
├── entity.py             # Base entity class
├── entity_runtime.py     # Typed standalone and paired entity runtime interfaces
├── entity_retypes.py     # Carries user settings over when an entity changes type
├── runtime_data.py       # Typed access to entry runtimes and registries in hass.data
├── command_scheduler.py  # Per-device command lanes, STOP epochs and frame delivery
├── errors.py             # Every user-visible error, built from translation keys
├── paired_coordinator.py # Paired facade, logical side views and entity runtimes
├── paired_topology.py    # Topology strategies: admission, locking, switching, STOP fan-out
├── paired_registry.py    # Device/entity ownership transfer and rollback
├── paired_devices.py     # Native parent/child devices and service targeting
├── codec/                # Wire codecs: one module per proven wire format
├── profiles/             # Typed app profiles that drive a codec
├── beds/                 # Bed controllers and everything bed-specific
│   ├── base.py           # Abstract base class (BedController)
│   ├── entity_specs.py   # Entity spec dataclasses controllers declare
│   ├── catalog_buttons.py # Shared entity shapes for app-catalog buttons
│   ├── gatt_write.py     # Traced, retried GATT writes (BedController's base)
│   ├── builder.py        # BuildContext for async controller builders
│   ├── diagnostic.py     # Debug controller for unsupported beds
│   ├── <family>/         # One package per family with satellites, e.g. gmmotor/:
│   │                     # controller.py plus protocol, catalog, state, services, ...
│   └── <protocol>.py     # A family with only a controller stays one module
├── cover.py / button.py / sensor.py / switch.py / light.py / climate.py /
│       select.py / number.py / binary_sensor.py /
│       media_player.py   # HA entity platforms
├── diagnostics.py        # HA diagnostics download support
├── ble_diagnostics.py    # BLE protocol capture for new bed support
├── bluetooth_transport.py # Which path (host adapter vs proxy) reaches a bed
├── bluetooth_freshness.py # Refuses to connect on stale advertisement history
├── bluetooth_bond.py     # Exact host BlueZ bond inspection and removal
├── bond_verification.py  # Strict bond proof + who owns the bond
├── setup_operation.py    # Progress-backed background operations for flows
└── ...                   # Helpers: adapter, validators, redaction, support_report, etc.
```

### Key Components

**AdjustableBedCoordinator** (`coordinator.py`): Central BLE connection manager
- Handles device discovery via HA's Bluetooth integration
- One connection timing for every bed (some beds and app profiles use a shorter connect timeout); multiple usable paths receive a bounded extra retry budget
- `connection_mode`: release (one-second handoff), idle (`idle_disconnect_seconds`, default 40, one bounded recovery of a dropped link) or always; persistent-connection controllers always hold the link
- Registers conservative BLE connection parameters (30-50ms intervals)
- Supports preferred adapter selection for multi-proxy setups
- Command serialization via `_command_lock` prevents concurrent BLE writes
- `async_execute_controller_command()`: All entities use this for proper locking
- `async_stop_command()`: Cancels running command, acquires lock, then sends STOP
- Disconnect timer is cancelled during commands to prevent mid-command disconnects
- `_intentional_disconnect` flag prevents auto-reconnect after manual/idle disconnect
- Code outside the coordinator uses its public surface (`command_scheduler`,
  `connection_generation`, `cancel_counter`, `connection_creator_task`) and the
  pair's public methods, never private attributes; entry runtimes come from
  `runtime_data.entry_runtime()` / `loaded_runtime()`, not `hass.data[DOMAIN]`

**BedController** (`beds/base.py`): abstract interface every bed type implements:
`write_command()`, `start_notify()` / `stop_notify()`, `read_positions()`, motor
methods (`move_head_up()`, …), presets (`preset_memory()`, `program_memory()`)
and optional features (`lights_on()`, `massage_toggle()`, …).

**Paired beds** (`paired_coordinator.py`, `paired_topology.py`, `paired_registry.py`, `paired_devices.py`):
- Config-entry schema version 5 supports standalone and paired entries; each entry
  and paired side stores a profile id ([design](docs/design/profile-id.md))
- `PairedBedCoordinator` is a facade over one topology strategy: concurrent two-link,
  sequential two-link, or single-link side-aware
- One parent device with native Left/Right children, for both one-address and two-address pairs
- Conversion and unpair preserve side entity/device identities through registry ownership transactions
- Reconfigure changes a pair's app in place, both sides together, when the new app can run it combined
- Child service targets retain their side; conflicting explicit side requests are rejected
- See [runtime boundaries](docs/design/paired-runtime-and-registry.md)

**Config Flow** (`config_flow.py`): discovery, setup by app or remote, Configure
for everyday settings, Reconfigure for the app, model or remote, progress-backed
setup and bond removal, and reversible combination of compatible entries.
Setup, Configure and Repairs share one wording for a shared field.

## Implemented Bed Types

The README's "Supported Beds" table is the single source of truth for which
protocols exist and which are confirmed working; don't mirror it here. To see
how a bed works, read its family package in `beds/` (main controller in
`controller.py`), `detection.py` for auto-detection, `controller_factory.py`
for the bed type to controller mapping (variants can share a controller, e.g.
Serta/Ergomotion → `KeesonController`) and its guide in `docs/beds/`.

## Adding a New Bed Type

Bed support has three layers ([design](docs/design/protocol-codecs.md)): a
**codec** per proven wire format (`codec/<family>.py`), a typed **profile** per
app or route (`profiles/<family>.py`), and thin **controller** glue in `beds/`.
A new app is normally a profile plus its vectors, not a new controller.

1. **Document the BLE protocol** - Use APK reverse engineering (see `docs/apk-analysis/TOOLING.md`) to extract UUIDs and command bytes. The `generate_support_bundle` service captures GATT structure and device responses. User-provided nRF Connect logs can supplement APK analysis with real traffic captures.

2. **Find the codec before writing code.** Add the app's frozen frames to a
   codec's vector file (for example `tests/jiecang_vectors.py`) and run its
   harness (`tests/test_jiecang_vectors.py`). An existing codec is the right one
   only if it reproduces every frozen literal byte for byte. Shared names, UUIDs,
   packet resemblance or constructor calls are not proof.
   - **A codec reproduces the vectors:** add a profile to its
     `profiles/<family>.py`. Timing, layouts, presets, memory slots, setup
     schedules and name rules are profile data, from this app's evidence only.
   - **None does:** add `codec/<family>.py` with its vector file and harness,
     then the profile. Record the reason in the design note.
   - Write controller code only for behavior the evidence proves and data cannot
     express, such as a session, an authentication handshake or a state machine.
     Extend the family's shared controller instead of copying it.
   - A command table keyed by model, product, selector or layout gets a family
     in `tests/test_route_reachability.py`, which fails for every row no entity
     or action sends on that model.

3. **Name the bed type in `const.py`**:
   ```python
   BED_TYPE_NEWBED: Final = "newbed"
   ```
   Its UUIDs, names and other protocol values belong to its profile
   (`profiles/<family>.py`) or codec, not to `const.py`. Hints and detection
   import them from there.
   A product that is not an adjustable bed, such as a seat, desk, lift, mattress
   unit or sleep sensor, gets its `DeviceKind` in `bed_traits.py`: `_KINDS` for
   the bed type, `_VARIANT_KINDS` for a protocol variant.

4. **Wire the controller in `beds/`.** A profile over an existing codec usually
   needs only its family controller and the profile's key. A new family adds a
   controller that drives its codec from the profile, as `beds/newbed.py`, or as
   a `beds/newbed/` package (`controller.py` plus satellites such as
   `protocol.py`, `state.py` and `services.py`) once it needs more than one
   module. Keep the package's `__init__.py` empty so importing a satellite never
   loads the controller:
   - Extend `BedController`, or the family's shared controller
   - Implement all abstract methods
   - Build every frame through the codec, never as literals in the controller
   - Declare capabilities by **overriding the properties `BedController` already
     defines** (`supports_massage`, `memory_slot_count`, `auto_stops_on_idle`, …).
     Entity platforms read these directly, so a typo is a type error rather than a
     silently-wrong default. Do not invent a new capability by setting an
     undeclared attribute — add it to the base class first.
   - Publish non-position state through declared keys, never raw strings:
     `KEY: Final = StateKey[T]("name")` next to the controller, or in
     `state_keys.py` when a platform or the coordinator reads it. Write with
     `self.forward_controller_state_updates(KEY(value), ...)` and give specs the
     same key.
   - Put connect-time startup in the controller's lifecycle hooks
     (`async_on_connect`, `async_after_connect`, `capability_snapshot_policy`
     and the others at the end of `beds/base.py`), never in the coordinator.
     Entry setup a family needs before or instead of the first connection is
     registered in `entry_hooks.py`.
   - Held and concurrent execution (#483, #516) is the profile's `execution`
     field, or an `execution` override on a standalone controller. Declare
     only what the app's evidence proves (see
     [protocol codecs](docs/design/protocol-codecs.md#execution-capabilities)).

5. **Add detection to `detection.py`.** `detect_bed_type()` only wraps
   `detect_bed_type_detailed()`, whose first pass matches the hints you declare
   in step 8. Add the rule that turns a matched hint into the bed type there,
   reading `first.service(BED_TYPE_NEWBED)` or `first.name(BED_TYPE_NEWBED)`
   rather than repeating the profile's values. When the signal is shared with
   other apps, offer the bed type as a low-confidence app candidate so setup
   asks, as the existing candidate rules do.

6. **Register the controller in `controller_factory.py`.** The factory imports
   bed modules lazily, so integration startup does not pay for unused
   controllers. A controller built from the coordinator plus fixed kwargs is one
   line in `_SIMPLE_CONTROLLERS`:

   ```python
   BED_TYPE_NEWBED: _ControllerSpec("newbed", "NewbedController"),
   ```

   The module is relative to `beds/`, so a family package registers
   `_ControllerSpec("newbed.controller", "NewbedController")`.

   When construction needs the variant, entry data, the advertisement or the
   live GATT table, write an async builder in the bed module that takes a
   `BuildContext` (`beds/builder.py`) and register it in `_BUILDERS`:

   ```python
   BED_TYPE_NEWBED: _BuilderSpec("newbed"),  # beds/newbed.py: build_controller(ctx)
   ```

   A builder reads its settings from `ctx.data`; never add a bed-specific
   parameter to `create_controller()`. A builder that picks a class from another
   module loads it with `await ctx.preload("family.module")` first; the name is
   relative to `beds/`. A bed type is in one of the two registries, never both.

7. **Add to `const.py`** `SUPPORTED_BED_TYPES` list

8. **Declare discovery hints** in `discovery_hints/<family>.py`, then run
   `scripts/generate_bluetooth_matchers.py` to regenerate the manifest's
   `bluetooth` list. Never edit that list by hand; CI checks it
   ([design](docs/design/discovery-hints.md)).

9. **If the bed reports motor positions**, override `position_number_specs` to
   return the sliders, building each with `build_position_number_spec()` from
   `beds/entity_specs.py`:

   ```python
   @property
   def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
       return (
           build_position_number_spec("back", max_value=68.0, unit=POSITION_UNIT_DEGREES),
           build_position_number_spec("legs", max_value=45.0, unit=POSITION_UNIT_DEGREES),
       )
   ```

   Pass `position_key=` when the firmware reports an axis under a different name.
   Also give the bed type `position_feedback=True` in its `bed_traits.py` record,
   plus `percentage_positions=True` if it reports 0-100 percentages rather than
   degrees. A bed that reports no position data at all needs neither, or
   `no_angle_feedback=True` if angle sensing would otherwise create degree
   sensors stuck at "unknown". The same record declares a persistent connection
   and connection-scoped state. The factory stamps it on the controller, whose
   properties override it only to refine it at runtime. Note that
   `position_number_specs` requires a live controller, so these entities only
   appear once the bed has connected.

10. **Create documentation** using the [bed guide format](docs/BED_GUIDE_FORMAT.md).
    A profile over an existing codec adds a profile section, with the format's
    fixed headings, to that codec's guide. A new codec gets a new codec guide in
    the [codec guide format](docs/BED_GUIDE_FORMAT.md#codec-guides), with a
    renderer in its own `scripts/codec_docs/<family>.py` for every table its code
    knows.
    A protocol outside the codec split gets `docs/beds/newbed.md` in the
    single-protocol format. Evidence and dispositions go in the discovery ledger,
    not the guide, and the ledger never goes in `docs/` (see post-freeze
    convergence below).

11. **For an app profile, make the app findable and declare what it owns.**
    Users search the bed-type list by app name. An app that is its own bed type
    is named in `BED_TYPE_DISPLAY_NAMES`. An app chosen by a protocol variant
    gets an entry in `APP_VARIANT_CHOICES` (`detection.py`); the bed type's own
    label names the app its `auto` variant selects. An app chosen inside its app
    step (for example `vibradorm_app_profile`) is named in its bed type's label.
    In `setup_questions.py`, declare the profile's setup questions and the
    generic fields it sets itself; in `app_profiles.py`, list
    the settings that belong to one side of a two-address pair. Reuse the shared
    keys (`has_massage`, `has_light`, `product_type`, `reverse_motor_1`–`4`,
    `ble_device_name`) instead of adding per-app copies.

12. **Name and expose entities for the person looking at their bed.** Every
    entity must be a control or value a user understands and wants. Names describe
    the physical thing in sentence case, never a brand, app, provenance note
    ("(app)", "Raw …"), protocol word (hex, "field", "axis N", "Part N",
    "code") or ALL-CAPS app label; give unknown-meaning values no entity. An on/off
    pair is one `ControllerSwitchSpec`, a refresh button is `diagnostic=True`, and
    raw or protocol state stays in `protocol_diagnostics`. Controller state
    sensors are disabled by default: set `entity_registry_enabled_default=True`
    only for dashboard values (motion, presets, massage and light state, timers).

13. **Use the shared shapes and plumbing.**
    - A control takes its shared shape: an on/off light is a `light`, timers are
      the shared massage and light timer selects, a settable level is a number,
      a bed speaker that reports its power, playback or volume is one
      `ControllerMediaPlayerSpec` (blind speaker keys stay buttons),
      sleep readings use the shared sleep sensor builders, and app-catalog
      buttons go through `beds/catalog_buttons.py`. A type change of an existing
      entity needs a `Retype` row in `entity_retypes.py`.
    - Every `write_gatt_char` call declares whether its write is one of the
      command's own frames, and a frame held back is marked skipped
      (`tests/test_frame_delivery_guard.py`).
    - The shared writer checks a `set_alarm` call right before the bed's first
      alarm frame, so a stop on another bed of the call holds it back. A
      controller with its own write loop calls `admit_frame()` there, and one
      that sends a clock or wake frame first calls `recheck_next_frame()` before
      the alarm (`tests/test_alarm_write_admission.py`).
    - Entities show commanded values through `_async_send`; controllers publish
      them with `sent_state()` around the write. Only `delivered()` reads
      delivery.
    - Build user-visible errors in `errors.py` with a translation key.
    - Set a clock through the `supports_clock_sync` / `sync_clock` hook, never a
      per-bed button or operation. Expose an alarm through `alarm_capability`
      and the shared `set_alarm` action; keep a bed-specific alarm action only
      where the bed's alarm needs checks `set_alarm` cannot express.
    - A button that asks for confirmation never publishes a held gesture.

## Configuration Options

| Option | Description | Default |
|--------|-------------|---------|
| `motor_count` | **Number of motors**: 2, 3 or 4; 1 only where the app or remote has one motor | 2 |
| `malouf_layout` | **Malouf/Lucid motor layout**, independent of the receiver | auto |
| `malouf_memory_slots` | **Malouf/Lucid memory positions** (auto, 1 or 2) | auto |
| `has_massage` | **Massage controls** | false |
| `protocol_variant` | **Bed model or remote**; changed in Reconfigure | auto |
| `disable_angle_sensing` | Stored inverse of the "Read bed position" field, saved only where it differs from the route | depends on bed type and setup route |
| `passive_position_reconciliation` | **Refresh positions while idle**, when supported and the connection mode is not release | bed-specific |
| `preferred_adapter` | **Bluetooth adapter**; HA may reroute at connection time | auto |
| `connection_mode` | **Bluetooth connection**: `release`, `idle` or `always` | per bed type (`bed_traits.default_connection_mode`) |
| `idle_disconnect_seconds` | **Seconds to stay connected** for the `idle` mode | 40 |
| `motor_pulse_count` | **Movement per tap**: command repeat count | per bed type |
| `motor_pulse_delay_ms` | Delay between repeats; not shown, a saved value still applies | per bed type |
| `disable_discovery` | Inverse of **Suggest newly found beds** (global, stored via `discovery_settings`) | false |
| `octo_pin` | **Octo PIN** | "" |
| `jensen_pin` | **Jensen PIN** | "" |
| `cb24_bed_selection` | **Bed side** of a CB24 split bed | both sides |
| `richmat_remote` | **Richmat remote** code | auto |
| `back_max_angle` | **Maximum back angle (degrees)** | 68.0 |
| `legs_max_angle` | **Maximum legs angle (degrees)** | 45.0 |

App/product-specific fields and their capability gates are documented in
[Configuration](docs/CONFIGURATION.md#app-and-product-profiles). Do not infer an
app profile from a shared transport or propagate side-specific settings across
a two-address pair.

## Services

The complete public action index is [Actions and Automations](docs/SERVICES.md).
`services.yaml` defines the UI fields. `services.py` holds the generic actions,
target resolution and preflight admission, and calls each family module's
register function; a family's own actions live in its package's `services.py`
(for example `beds/reverie/services.py` or `beds/sleep_number/services.py`).
Memory actions take a slot number from 1 to 255; the controller's `memory_slot_count` decides which slots a bed accepts. `set_positions` validates all requested
targets before executing the ordered movement. Control actions support paired
side routing; support capture requires one physical target.

## Critical Implementation Details

**IMPORTANT: Protocol values are hardware-specific.** Timing values (repeat counts, delays), command bytes, and packet formats vary between bed types. Do NOT copy values from one bed's protocol documentation to another. Each bed type's parameters must come from actual device testing or reverse engineering - never guess or extrapolate from other implementations.

1. **Always perform protocol-specific STOP/release cleanup after movement** - Movement methods use `try/finally` so cleanup runs even if cancelled. When the protocol defines a STOP or release frame, send it with a fresh `asyncio.Event()` so the cancel signal cannot suppress it. If complete artifact evidence proves that a protocol stops solely by ending its held-command refresh and defines no release frame, ending that cancellable refresh is the required cleanup; never invent or extrapolate a hardware command merely to send an extra packet.

2. **Command serialization** - All entities must use `coordinator.async_execute_controller_command()` instead of calling controller methods directly. This ensures proper locking and prevents concurrent BLE writes.

3. **Cancel event handling** - `write_command()` checks `coordinator.cancel_command` by default, which is the running command's own cancel event. When stop is requested, the cancel event is set, the running command exits early, then STOP is sent.

4. **Disconnect timer and intentional disconnect** - The timer is cancelled when a command starts (inside the lock) and reset when it ends, so long operations are never cut off. `_intentional_disconnect` is set before `client.disconnect()`, checked in `_on_disconnect` to skip auto-reconnect, and cleared in a finally block since the callback may not fire on clean disconnects.

## Releases

When creating a release:

1. Update the version in **both** files:
   - `custom_components/adjustable_bed/manifest.json` - the `"version"` field
   - `pyproject.toml` - the `version` field in `[project]`

2. Rebuild and validate the committed dashboard card bundle after changing the
   manifest version. The bundle embeds that version even when its source is unchanged:
   ```bash
   cd custom_components/adjustable_bed/frontend
   bun install --frozen-lockfile
   bun run check
   bun test
   ```
   Include `frontend/dist/adjustable-bed-card.js` in the release commit.

3. Commit, tag, and push:
   ```bash
   git commit -m "chore: Bump version to X.Y.Z"
   git tag vX.Y.Z
   git push && git push origin vX.Y.Z
   ```

4. Create a GitHub release with `gh release create` including a changelog with:
   - **What's New** - New features, new bed support
   - **Bug Fixes** - List of fixes with brief descriptions
   - Do NOT include an "Upgrading" section - users already know how to update.
     Exception: a new major version opens its notes with one, naming the
     minimum Home Assistant version, saying that a Home Assistant backup taken
     before the upgrade is the only way back, and linking the upgrade page.

## Frontend (Lovelace Card)

The integration ships a native Lovelace card, `custom:adjustable-bed-card`,
under `custom_components/adjustable_bed/frontend/`.

- **Source**: `frontend/src/*.ts` (Lit + TypeScript). Key modules:
  - `discovery.ts` — given a `device_id`, buckets the device's entities into
    UI sections by the placement each publishes (`card_section`, plus
    `card_role`, `card_motor` and `card_slot` where needed). This is what makes
    the card generic across all bed types. The placement is declared in Python
    (`card.py`): each spec type has a default (controller buttons, selects and
    numbers go to utility, controller state stays hidden), so **when you add an
    entity that belongs elsewhere in the card, set `card=` on its spec or
    description**; never add key lists to the card. The placement attributes are
    capability attributes, so the card still finds an entity while it is
    unavailable. Then regenerate the card's test fixture with
    `uv run --no-sync python -m tests.card_placements`.
  - `adjustable-bed-card.ts` — the card element (renders only sections that have
    entities; all colour comes from HA theme CSS variables).
  - `editor.ts` — visual editor (`ha-form` + device picker + section toggles).
  - `hold.ts` — movement pulse repetition and side-scoped release/STOP handling.
  - `bed-graphic.ts` — theme-aware angle SVG. `localize.ts` + `translations/`
    hold the card's own strings (section headers / editor labels);
    entity labels come from `hass.formatEntityName` (`names.ts`), never from
    `friendly_name`.
- **Build** (requires [bun](https://bun.sh)):
  ```bash
  cd custom_components/adjustable_bed/frontend
  bun install --frozen-lockfile
  bun run check   # tsc (TypeScript 7) typecheck + esbuild bundle
  bun test        # discovery, paired-state and hold behavior
  bun run test:browser  # compact card in Chromium; set CHROMIUM_PATH if needed
  ```
  The browser check uses synthetic Home Assistant state and recorded service
  calls.
  The bundle is written to `frontend/dist/adjustable-bed-card.js` and is
  **committed** (it ships with the integration). Rebuild and commit it whenever
  you change `frontend/src`.
- **Registration**: `frontend.py` serves the committed bundle and a stable,
  uncached module loader at `/adjustable_bed_frontend/adjustable-bed-card.js`.
  It registers a Lovelace resource and an extra frontend module automatically,
  consolidating old storage-mode resources. `frontend` and `lovelace` are in
  `after_dependencies`; registration is best-effort and does not block setup.

## Development

### Running tests

Install dependencies and HA's managed Bluetooth stack before running tests:

```sh
uv sync --extra dev
uv run --no-sync python scripts/ha_bluetooth_test_requirements.py > /tmp/ha-bluetooth-requirements.txt
uv pip install -r /tmp/ha-bluetooth-requirements.txt
uv run --no-sync pytest
```

Use `--no-sync` after installing the HA-managed pins so resolution does not
replace them. Automatic worker selection uses one worker per physical core,
bounded by free memory (512 MiB per worker); `PYTEST_XDIST_AUTO_NUM_WORKERS`
or an explicit `-n` overrides it.
Use `uv run --no-sync pytest -n 0 <test-path>` for focused or debug runs. Agents must not
run multiple full suites concurrently, since the worker cap applies to each
pytest process.

Tests must not wait on real protocol timers. `tests/conftest.py` zeroes the
coordinator's connection retry and post-connect delays (opt out with
`@pytest.mark.real_connect_delays`) and shortens discovery probes that mocked
beds never answer. Patch any other long protocol wait in the test that hits it.

### Type checking

`uv run --no-sync ty check` checks the whole repository in about a second, so
run it after every edit, not only before a commit. CI runs the same command and
fails on any error; keep warnings at zero too. Its settings live in
`[tool.ty]` in `pyproject.toml`. Fix what it reports; where ty is wrong,
suppress that one rule on that line with `# ty: ignore[<rule>]` and a comment
saying why. ty ignores mypy-style `# type: ignore[<code>]` comments.

### Testing in Home Assistant

Copy `custom_components/adjustable_bed` to `config/custom_components/`, restart
Home Assistant, and use the entry's **Enable debug logging** to capture a log.

### Using BLE Diagnostics

The `generate_support_bundle` service captures protocol data for debugging and adding new bed support:
1. Call the service with either a configured device (`device_id`) or a raw MAC address (`target_address`) - exactly one of the two
2. Operate the physical remote during the capture period (default 120 seconds)
3. A persistent notification provides a download link; the JSON report is also saved in the HA config directory as `adjustable_bed_support_bundle_*.json`
4. The report contains GATT services, characteristics, captured notifications, advertisements per source, pairing evidence, and the recent command trace

### Common Issues

Troubleshooting belongs in [the troubleshooting guide](docs/TROUBLESHOOTING.md),
not in auto-injected instructions. Clean-room analysts must not open that guide.

## Documentation

[`docs/README.md`](docs/README.md) indexes every guide. Bed guides follow
[`docs/BED_GUIDE_FORMAT.md`](docs/BED_GUIDE_FORMAT.md). A change that removes or
renames a setting, entity, action or field updates the docs in the same PR.

## Reference Materials

These folders are ignored by git and exist only in the maintainer's checkout, not
in a public clone:

- `smartbed-mqtt/` - Old Node.js addon (broken, but has protocol implementations for many bed types)
- `smartbed-mqtt-discord-chats/` - Discord exports with reverse-engineering discussions and user reports

## APK Reverse Engineering

The `disassembly/` folder (maintainer checkout only, ignored by git) contains tools and output from reverse engineering bed controller Android apps to extract BLE protocols.

### Mandatory clean-room analysis

Any task that inspects an APK must produce reusable APK Protocol Audit evidence so the package does not need to be analyzed again later. This is also required before implementing a bug fix or enhancement that depends on BLE protocol behavior, including command bytes, packet construction, timing, STOP/release behavior, discovery, authentication, parsing, model variants, or capability selection. The first queue, [issue #436](https://github.com/kristofferR/ha-adjustable-bed/issues/436), finished on 2026-12-13 and is closed. [Issue #1670](https://github.com/kristofferR/ha-adjustable-bed/issues/1670) is the current queue: it holds the apps #436 could not obtain and takes every new app or app version, under the same rules.

- Speed matters as much as rigor. The goal is merged PRs, and evidence serves them. Coordinators follow the budgets, the single audit plus one recheck, and the stall rule in [the coordinator workflow](docs/apk-analysis/phase4-coordinator-workflow.md#ship-do-not-prove). Never build proof infrastructure around a report, and never let one stuck unit hold the queue for more than a day.
- Use the verified latest artifact from the frozen acquisition corpus. Include the complete APK/XAPK/split set and record its identity and hashes.
- Follow the clean-room workflow and completion gates in [issue #443](https://github.com/kristofferR/ha-adjustable-bed/issues/443). Analyze the artifact in a fresh isolated workspace before consulting integration code, existing protocol documentation, legacy analyses, issues, PRs, commits, captures, or reports for other apps.
- On Omarchy, coordinators use the [permanent evidence library](docs/apk-analysis/phase4-coordinator-workflow.md#permanent-evidence-library) in the main checkout, even when implementing in a linked worktree. Create each fresh run in its machine-local `disassembly/output/phase4-early/<package_id>-<version>-<date>/` with `input/`, `work/` and `report/` subdirectories. Never put evidence in a task checkout or volatile `/tmp`. Name runs by package ID only, never a presumed protocol family (#443 §4.1). Analysts stay inside their assigned sandbox.
- Contamination firewall: this file is auto-injected into every agent, including the analyst. Every auto-injected instruction file is process instructions only, never evidence. Brand, protocol-family, controller-class and model names appear in this file; the analyst must not use them to name, group, select, or corroborate anything in a report, must not read any other file in this repository, and must record in `SEARCH_LOG.md` which instruction files were injected and that nothing in them was used as evidence. Stop and report BLOCKED if an injected file hands over protocol answers: a service or characteristic UUID, a command or packet byte value, a framing or checksum description, a device-name matching pattern, or a command repeat/hold interval attributed to a bed protocol. That is a repository defect, not an acceptable exposure. Integration-level configuration defaults and BLE connection-management timeouts documented in this file are not protocol evidence and are not grounds to block, but they are still unusable as evidence. `disassembly/PROTOCOL_NOTES.md` is exactly such a file, and it sits directly above the run workspaces, so it must never be named `AGENTS.md` or `CLAUDE.md`: either name is auto-injected by directory and would hand the analyst the comparison notes before its first action. Only the repository root may hold an instruction file under those names. `tests/test_cleanroom_guard.py` enforces this.
- If the current context has already accessed forbidden comparison material, start a new isolated analyst context with only the artifact, identity manifest, pinned schema, protocol-neutral tools, and the reusable #443 prompt. Do not call a contaminated run clean-room or COMPLETE.
- Cover every application stack that contains app logic. Flutter requires Dart analysis with a decoder verified for the shipped snapshot and architecture, such as Blutter or Jadart. A 32-bit build alone is no blocker. React Native/Hermes requires shipped-bundle analysis, AIR requires FFDec, and suspicious or failed jadx output requires smali or another authoritative fallback.
- Freeze package-local `ANALYSIS.md`, schema-valid `analysis.json`, `SEARCH_LOG.md`, reproducer/test-vector scripts, and `REPORT.SHA256`. A PARTIAL or BLOCKED report must identify the exact gap and actionable next step.
- Register analyses completed ahead of the scheduled APK Protocol Audit bulk analysis run in [issue #447](https://github.com/kristofferR/ha-adjustable-bed/issues/447), including the exact package/version, artifact-set hash, report status, and originating issue or PR. An accepted COMPLETE report that passes the #443 gates replaces that package's APK Protocol Audit route and must be excluded from the later bulk run. PARTIAL or BLOCKED work remains in the completion queue.
- Use the single ordered work queue in [issue #1670](https://github.com/kristofferR/ha-adjustable-bed/issues/1670#queue); the [published queue view](https://plans.kristofferr.com/d/ch8geif5zzyg) shows the same rows. A new app or app version gets a `QUEUED` row at the end of it before work on it starts. New versions of audited apps are found and judged by [a weekly check](docs/apk-analysis/APP_UPDATES.md). An app that exists only for iPhone follows [its own page](docs/apk-analysis/IPHONE_APPS.md) for files, duplicates and tooling. The completed-batch ledger in #443 and the early-exclusion registry in #447 are not competing queues. When both are ready, finish an accepted unit's PR before starting new analysis, but a stuck, blocked or stopped unit never holds back the rows after it.
- Only after a clean-room report is frozen may a separate comparison pass inspect the integration and historical evidence. For a formal cluster, accept the member reports and the cluster reconciliation before changing integration code. Then make one proper, full, non-draft integration PR as the final cluster step, covering every actionable finding with focused tests, durable documentation, and an explicit disposition. A `BLOCKED`, `PARTIAL` or stopped member does not hold its accepted siblings: the PR names it and it stays a follow-up. Do not create per-APK implementation PRs. A standalone FULL route follows the same evidence-first, implementation-PR-last ordering as a one-package work unit.
- After a work unit's analysis or implementation status changes, update the trackers in the same task by following [the tracker rules](docs/apk-analysis/TRACKERS.md): edit the affected #1670 queue row in place (the guard workflow updates the counts), add one evidence row to #443 or #447, and regenerate the published queue view from #1670. The trackers are reference pages, not logs. Never prepend or append run journals, review or CI state, receipts or compacted text, and never post status comments on them. Run status belongs in the handoff and on the live status page. Check every draft with `.github/scripts/apk_tracker_guard.py` before publishing; the guard workflow restores rule-breaking edits. [The wire snapshot tracker](docs/apk-analysis/TRACKERS.md#wire-snapshot-tracker) in #936 is generated; write only its Notes column.
- Keep raw artifacts, decompilation output, and APK Protocol Audit reports machine-local and ignored as required by #1670. Commit only durable integration, test, documentation, and workflow-instruction changes.
- The APK queue never waits for or defers work to hardware tests, receiver records or BLE captures. A report may be COMPLETE with hardware unverified when the artifact exhaustively establishes the app's behavior and all gates pass.
- Never guess missing behavior. Record the exact unresolved code path, missing artifact or runtime table and the next static check. When the app chooses an endpoint at runtime, trace the selection rule and its preconditions instead of requiring fixed identifiers from a physical bed.
- Product, model or capability catalogs that an app downloads from its vendor backend to choose a BLE profile are evidence the coordinator downloads in full without asking, by replaying the app's own read-only requests politely, archiving the responses machine-local and shipping the BLE-relevant rows as profile data. Follow [the runtime catalog procedure](docs/apk-analysis/phase4-coordinator-workflow.md#acquire-runtime-catalogs-without-asking). Fetching one is evidence collection, not an in-scope cloud feature. Analysts stay offline.

### Mandatory post-freeze implementation convergence

A COMPLETE clean-room report is evidence collection, not the end of an APK-driven
integration task. After freezing the report, the separate comparison pass must
account for every reachable discovery before the task can be called complete.

- Build a discovery ledger covering every reachable BLE behavior, including commands, packet builders, responses and notifications, parsers, timing, release behavior, pairing/authentication, discovery rules, model/variant selection, capability gates, configuration writes, and user-visible state.
- Give every ledger item exactly one disposition: `IMPLEMENTED`, `ALREADY_IMPLEMENTED`, `EXCLUDED`, or `DEFERRED`. `DEFERRED` is only for a claim whose code path the artifact leaves unresolved, named in the PR body with its next static step. Missing hardware or a missing capture is never a reason to defer; see the [stall rule](docs/apk-analysis/phase4-coordinator-workflow.md#ship-do-not-prove).
- `IMPLEMENTED` and `ALREADY_IMPLEMENTED` mean a user reaches the behavior on every model, product, selector or layout the app offers it for: a control through an entity or an action, a parsed value or state through a user-visible entity or the behavior it drives, and discovery, pairing or setup through the normal setup path. A codec route, or a frame with a vector test, is not implemented on its own. Prove it for each of those models, products, selectors and layouts with a test that sets the controller up as setup would, goes through that path and asserts the outcome: the frame an entity or action sends, the entity value or behavior a response drives, or the setup result.
- Record for every `IMPLEMENTED` or `ALREADY_IMPLEMENTED` item which codec carries it, existing or new. Reuse an existing codec only when it reproduces the item's frozen literals byte for byte. The clean-room analysis itself does not change; this mapping belongs to the post-freeze pass.
- Implement every in-scope item marked `IMPLEMENTED` in the same task, with focused artifact-vector tests, the entity, action or setup path that reaches it, and durable protocol documentation: a bed guide in the [bed guide format](docs/BED_GUIDE_FORMAT.md) with command tables from the shipped code. Never write the guide as audit prose.
- Pin the unit in the wire snapshot at the level [issue #936](https://github.com/kristofferR/ha-adjustable-bed/issues/936) calls Full: a fake bed built from the frozen report, never from integration code, that answers the handshake and moves its reported positions while a motor runs; both directions recorded; no command failing unmarked; a leased hold; and the clock-dependent commands at a second instant. The unit's #1670 row becomes `MERGED` only then, which needs the two-way snapshot schema from #936. Acquisition, analysis and implementation do not wait for that schema.
- The discovery ledger is an audit record, not documentation. Keep it machine-local with the APK Protocol Audit report, and put its totals, every exclusion and every deferral in the implementation PR body. Never commit a ledger or a test that checks one: tests drive behavior with real frames and vectors. Never add ledgers, disposition files or audit records to `docs/`. Do not silently defer reachable discoveries or wait for the user to ask whether anything was missed.
- `ALREADY_IMPLEMENTED` requires a concrete code and test reference showing behavior equivalent to the frozen artifact, not a family resemblance or an assumed shared protocol.
- `EXCLUDED` requires the exact evidence and reason. Valid reasons are an out-of-scope transport or product boundary (for example WiFi/cloud behavior in this BLE-only integration), a safety constraint, dead or unreachable artifact code, or behavior unrelated to bed integration. Convenience, uncertain model prevalence, missing maintainer hardware, or lack of an existing entity are not valid exclusions.
- Implement the behavior the artifact proves. Keep physical effects the app cannot establish explicitly unverified, with no hardware follow-up in the APK queue.
- The task completion summary must state the ledger totals and list every exclusion and deferral. Any item without a disposition keeps the implementation task incomplete.
- Before handing back or merging an implementation PR, and after every rebase onto `main`, go through the [pull request checklist](#pull-request-checklist) and [rebase rules](docs/apk-analysis/phase4-coordinator-workflow.md#rebasing-parallel-prs).
- The final and most important step: when the implementation PR opens, and again when it merges, record its link in the #1670 queue row, the unit's #443 or #447 evidence row, the regenerated queue view and the live status page, as [the tracker rules](docs/apk-analysis/TRACKERS.md#the-final-step-record-the-pr) describe. The task is not complete until all of them show the PR.

See **[docs/apk-analysis/TOOLING.md](docs/apk-analysis/TOOLING.md)** for decompiler setup and
invocation (jadx, apktool, Blutter, Jadart, FFDec) and the required per-stack coverage. It is method-only
by construction and states no UUID, byte value, or device-name pattern, so it is safe to hand to a
clean-room analyst.

Coordinators follow [the APK Protocol Audit operational workflow](docs/apk-analysis/phase4-coordinator-workflow.md)
for ownership, affected-scope audit repairs, preserved accepted work, and the bounded pilot.
It does not replace the analyst prompt, report schema, or completion gates. Launch every
analyst, auditor and repair worker as a visible T3 thread (`delegate_task`) confined by the run
workspace's `sandbox.sh` wrappers, never as a hidden background process such as a direct
`codex exec` or detached job.

The canonical #443 analyst prompt and pinned `analysis.json` schema are
[`docs/apk-analysis/phase4-analyst-prompt.md`](docs/apk-analysis/phase4-analyst-prompt.md) and
[`docs/apk-analysis/analysis.schema.json`](docs/apk-analysis/analysis.schema.json). Copy both into
a run's `input/` unchanged and fill only the `<<...>>` placeholders. Do not hand-edit a workspace
copy.

**Evidence folders in the maintainer checkout:**
- `disassembly/output/intake/` - new acquisition sets, including pending APKs
- `disassembly/apk/analyzed/` and `disassembly/apk/not-analyzed/` - historical archives only
- `disassembly/output/phase4-early/<package_id>-<version>-<date>/` - clean-room run workspace
  (`input/`, `work/`, `report/`), machine-local and gitignored

`disassembly/PROTOCOL_NOTES.md` holds historical protocol and cross-app comparison notes. It is for the
post-freeze comparison pass only and must never be read during a clean-room run.

## Pull request checklist

CI checks the mechanical rules, and each failure says what to change: doc
links, tables and leaks (`tests/test_docs.py`), translations and setup exits
(`tests/test_translations.py`), imports and packaging
(`tests/test_package_layout.py`), discovery matchers, card placements and the
wire snapshot. Check by hand what CI cannot:

- **Released identities:** a bed type, entity key or setting that shipped in a
  release keeps its name, or gets a migration. Renaming before the first release
  is free.
- **No lost entities:** a released entity is never removed, and a type change
  gets a `Retype` row.
- **Safety:** destructive actions and buttons ask for confirmation before the
  command is admitted, and movement releases settle on the starting link.
- **Privacy:** PINs, typed names and raw health samples stay redacted in
  diagnostics, logs and raw-address captures.
- **Names:** every entity name passes rule 12 of
  [Adding a New Bed Type](#adding-a-new-bed-type).
- **Wire snapshot:** after a fix, the wire snapshot pins the fixed behavior,
  not the old one. Regenerate the scenarios the fix changes
  (`uv run --no-sync python scripts/wire_snapshot.py`), check that each changed
  frame is one the fix meant to change, and correct anything the fix shows is
  wrong, such as a fake bed's reply or a fixed path no scenario covers. If a
  fix merges without this, or merged fixes leave the snapshot on `main` out of
  date, correct it straight away, usually in its own PR.
