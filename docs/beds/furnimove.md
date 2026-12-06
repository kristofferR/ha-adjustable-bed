# FurniMove / OKIN Smart Remote

**Status:** Partly tested (back and legs work on an RF ECO BT receiver with handset 12234 in [#556](https://github.com/kristofferR/ha-adjustable-bed/issues/556); the receiver in [#633](https://github.com/kristofferR/ha-adjustable-bed/issues/633) does not move yet; other handsets and features need testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

## Known Models

- OKIN receivers used with the FurniMove app, selected by the handset ID
  shown in the app (see [Captured layouts](#captured-layouts))
- Handset families in the catalog: RF-TOPLINE, RF-TOUCH, RF-TOUCHLINE, RF-STYLE,
  RF-LITE / RF-LITELINE, RF-FLASHLINE, RF-ECO / RF-ECO+, RF-FREE-ELEC PLUS,
  HS-IPROXX 2, RF28, RF34, RFS-ELLIPSE, RF HS-Elegance, "REMOTE CONTROL 2,4GHz
  ECO", and the RF1058, RF34 and RF6707 DOT handsets
- RF ECO BT receivers (Device Information model `RF eco BT`, part 88802); see
  [Connection](#connection)
- The receiver type (RF ECO BT, P1103 or another OKIN receiver) does not tell how
  many motors the bed has or which buttons it uses; pick your handset ID in setup

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [FurniMove](https://play.google.com/store/apps/details?id=com.okin.okinsmartcomfort) **2.2.0 (19)** | `com.okin.okinsmartcomfort` |
| ✅ | [Dunlopillo 2.2 (8)](#dunlopillo-offline-controls) | `de.dewertokin.dunlopillo` |

Smart Comfort Pro **1.0.5 (7)**, package `com.okin.seating.smartcomfort`, is a
separate app for chairs and sofas and is not supported. It is not the FurniMove /
OKIN Smart Remote app (`com.okin.okinsmartcomfort`) described here.

## Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ (per handset table: `M1` Head, `M2` Back, `M3` Legs, `M4` Feet) |
| Position Feedback | ❌ |
| Memory Presets | ✅ (up to 4 slots, as your handset has them; recall and save) |
| Named presets and utility buttons | ✅ (your handset's other buttons, e.g. Flat, QuietSleep, Snore) |
| Massage | ✅ (handsets with massage rows: intensity, zones, programs 1-3 and Wave) |
| Under-bed light (UBL) | ✅ (a light that shows its on/off state; DOT handsets also keep a **Toggle light** button) |
| Sync / Child Lock | ✅ (buttons and their on/off state) |
| Simultaneous movement | ✅ (`adjustable_bed.furnimove_move_simultaneously`) |
| Rename | ✅ (`adjustable_bed.rename`) |
| Pairing | Optional; Home Assistant may ask some receivers to pair in the background |
| Hold until release | ✅ ([renewable](../SERVICES.md#renewable-holds) `timed_move`: 100 ms refresh, then the handset's release) |

## Protocol Details

| Role | UUID |
|------|------|
| Ordinary command | `62741525-52f9-8864-b1ab-3b3a8d65950b` |
| Ordinary feedback | `62741625-52f9-8864-b1ab-3b3a8d65950b` |
| DOT command | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| DOT feedback | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |
| CSS write / feedback | `90311625-25fa-3346-12ef-3cfb7a2556ac` / `90311725-25fa-3346-12ef-3cfb7a2556ac` |
| RF rename | `92111422-72ab-4564-62ef-2a881286a6b0` |
| GAP name | `00002a00-0000-1000-8000-00805f9b34fb` |

**Format:** Four-byte keycodes from the selected handset table, wrapped as P1, P2 (RF) or P3 (DOT)

### Transport selection

- GATT roles are selected across all discovered services, preserving ordered
  last-match characteristic instances.
- RF rename presence selects the old frame; CSS feedback can clear that flag.
  DOT selection is independent.
- A characteristic instance is used for writes when UUIDs repeat.

### Packet Format

Valid four-byte keycodes produce these frames:

| Frame | Layout | Checksum |
|-------|--------|----------|
| P1 (ordinary) | `04 02` followed by the big-endian payload | None |
| P2 (RF) | `e5 fe 16`, four payload bytes, checksum | Complemented low byte of the sum of all initialized frame bytes |
| P3 (DOT) | `05 02`, four payload bytes and `00` | None |

- RF wins when RF and DOT flags are both set.
- DOT is passed by main controls, favorites and Sync/Child Lock. Memory
  programming, massage, functioning-mode controls and widgets omit DOT, so they
  use P1 even on a DOT connection unless RF selects P2.
- Composite commands OR complete frames; RF combinations recalculate the
  checksum over the first seven bytes.

### Write Mode

Bleak's write response mode follows the discovered write properties; the APK
sets no explicit Android write type.

## Detection / Setup

### Choosing the layout

- Choose **FurniMove / OKIN Smart Remote app** and select the exact handset ID used
  in the FurniMove app, matching the physical remote. There is no automatic
  handset choice.
- The owner in #633 uses FurniMove; #556's receiver label alone does not tell
  which app it uses. For another app, select that app's integration profile.
- Motor count, massage availability and action ordering come from the selected
  table.
- An unknown/missing handset ID still prevents setup. An unavailable ID requires
  a new verified table; the integration does not contact the cloud or ship the
  app's API credential.
- The RF ECO BT label alone cannot select `90167` or another layout, including
  when no physical wireless handset is present.
- A configured catalog layout loads its control and diagnostic entities even if
  the first BLE connection fails or times out. Commands and **Connect** retry
  the connection on demand. **BLE connection** remains disconnected and live
  feedback stays unknown until startup succeeds. This uses the selected handset
  table; it does not confirm that the receiver supports it.

### Handset catalog

The integration includes **130 production IDs, 75 distinct tables and 1,636
ordered rows**, plus the two shipped local aliases `280702`/`280703` and the
five-row offline table `00000`.

- The app has no list request; it asks for one handset ID at a time. On
  2026-12-06 every known ID (the earlier catalog, the Okin UUID capture, the
  app's seed CSV and IDs from issues) and the IDs next to each live one were
  queried in production. Every handset captured on 2026-09-30 was unchanged.
- `76688` answers the handset request but not the button request, so the app
  cannot load it and it is not listed.
- Alternate debug-environment tables do not replace missing production IDs.
- The captured catalog is finite, not a claim to enumerate every future API ID.

### Select the app as well as the handset

This catalog is also the keycode source for the 123 handsets that the
[Okin UUID](okin-nframe.md#okimat) bed type lists. Their earlier backend
capture matched it byte for byte, including memory-save timing, so that bed
type now derives the keycodes from here. Shared keycodes do not mean the same
bonding or feedback requirements. Explicit FurniMove setup offers every
captured handset, including `82417`:

| Handsets | New setups use | Why |
|---|---|---|
| 123 standard handsets also listed under Okin UUID | FurniMove when using that app; Okin UUID for its documented setup | FurniMove follows the app's advisory bond policy and has no motor positions. Okin UUID requires a BLE bond and adds FFE4 position feedback. |
| DOT handsets 90167, 91983, 93558, 97450, 97544, 98035 | FurniMove, with or without the app | Their receivers run only here; see [DOT receivers](#dot-receivers). |
| 12234, `00000`, `280702`, `280703` | FurniMove | No other bed type lists them. |

Existing Okin UUID entries keep working unchanged.

> [!NOTE]
> For the FurniMove app showing handset **82417**, choose **FurniMove / OKIN
> Smart Remote app**, then **82417: RF-TOPLINE SI/BK/BK/07**. This table exposes Back and
> Legs, with no massage or memory slots. `90167: RF1058` is a different layout
> and is not a fallback for this receiver. Correct an existing entry through its
> **Reconfigure** (see
> [Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed));
> selecting `82417` does not require replacing the entry or removing an
> operating-system bond.

### DOT receivers

DewertOkin "DOT PROTOCOL" receivers, used with the RF1058 (`90167`, `91983`,
`93558`), RF34 (`97450`, `97544`) and RF6707 (`98035`) handsets, have the
Nordic UART write characteristic and no Okin `62741523` service. FurniMove
flags such a link as DOT and sends it P3 frames (see
[Packet Format](#packet-format)). Answer **FurniMove / OKIN Smart Remote app**
and pick the code printed on the remote; the app itself is not needed. The
receivers need no bond and report no position.

- An [Okin UUID](okin-nframe.md#okimat) entry that connects to a DOT receiver
  is saved as FurniMove on the handset of its remote code, or `97450` when its
  code is none of these six.
- Schema 5.13 moved every entry of the former **Okin DOT** bed type
  (`okin_dot`) here on its saved handset: `97450` for Automatic or another
  code, also when its repair had kept Okin DOT. Entity IDs stay. The estimated
  under-bed light becomes the light that shows the receiver's report,
  **Toggle light** stays beside it, and handset `90167`'s **Anti-snore** button
  becomes its **QuietSleep** button, which sends the same key. A pair's own
  **Anti-snore** button stays when one side has Snore (`91983`, `93558`): each
  side sends its `0x4000` preset, QuietSleep on `90167`. Two `90167` sides get
  the pair's **QuietSleep** button under the same entity ID.
- The keys are the ones Okin DOT sent. What differs follows the app: no ASCII
  `affirm` write; Device Information reads and the `00 B0` status query on
  connect; a press refreshes its key every 100 ms for the movement per tap,
  then sends the release (Flat and the presets no longer stream for 30 s, and a
  memory recall or the light is no longer a single frame); memory save,
  massage and the press-and-hold mode switches use P1 frames; and the light
  shows the receiver's report.
- Writes use a write with response when the receiver offers one, as on every
  FurniMove receiver (see [Write Mode](#write-mode)); Okin DOT always wrote
  without response.

### Discovery

Discovery follows the same split:

- DewertOkin manufacturer data, the `1523` service and the RF-Gateway service
  keep their confident DewertOkin route, with FurniMove listed as an optional
  app candidate.
- The app's gateway service `00001420-0000-1000-8000-00805f9b34fb` is its last
  acceptance rule, so it only proposes FurniMove when nothing else matched; with
  another match it adds FurniMove as a candidate without overriding it.

### Service discovery race

FurniMove connections and setup verification wait for live GATT service
discovery before starting subscriptions. A cached BlueZ service collection can
otherwise arrive before its characteristic objects exist, producing
`org.freedesktop.DBus.Error.UnknownObject` on reads and notifications. This fixes
the race observed in #633, but does not explain a link that
disconnects before service discovery completes.

### Home Assistant setup

Select the **FurniMove / OKIN Smart Remote app, Okimat, Lucid, DOT and RF ECO BT remotes · Okin** row, answer **FurniMove / OKIN Smart Remote app** (see the
[Okin question](okin-nframe.md#home-assistant-setup)), then choose the exact
handset ID used by the app. The catalog includes all 130 captured production IDs and three
shipped local/offline IDs. Motor count, massage capability and ordered commands
come from the selected table; manual motor count and pulse delay are hidden.
Shared RF ECO BT receiver labels and GATT UUIDs do not choose a handset.
The profile has no angle feedback or mandatory pairing/protected-read gate.

Old RF ECO BT entries receive a [guided layout repair](#repairing-existing-configurations),
including offline entries and unconfirmed one-motor configurations. It preserves
the existing entry and matching entity IDs. Confirm a staircase or select the
FurniMove handset. For a bed using another app, choose that app through
**Reconfigure**. Paired repairs change only their own physical side.

## Repairing existing configurations

After upgrading, every legacy **RF ECO BT single actuator** entry without an
explicit staircase confirmation receives a fixable warning under **Settings →
System → Repairs**, even if connection fails. A saved count of one motor does
not identify the product. The repair offers these choices:

- **FurniMove adjustable bed:** choose the exact handset layout, restoring the
  selected axes. Every captured FurniMove handset is listed.
- **Single-actuator staircase:** retain its one Stair cover.
- **Keep the current setup:** dismiss the repair without changing any
  setting. A full OKIMAT bed saved as RF ECO BT is promoted at runtime (#406);
  choose its printed handset code through **Reconfigure**, under **No app:
  Okimat or OKIN handset code (requires pairing)**.

A FurniMove entry without a captured handset gets the first two choices.

An **Okin CST** entry whose drive reports an `OKIMAT` Device Information model
(for example `OKIMAT 4 IPS`, #555) receives a fixable warning after it connects.
Older versions chose CST for these drives from shared CSS and Nordic DFU
services. The repair offers **Switch to Okimat** (the route a new setup uses),
**Switch to FurniMove** with a captured handset, or **Keep the current setup**. A remote
code missing from DewertOkin's catalog, such as #555's `90569`, cannot be
selected; the handset list ends with **Switch to Okimat** for that case.

Every repair:

- Updates the same config entry. Bluetooth address, device ownership, entry
  identity and matching entity IDs remain intact.
- Removes a retired Stair cover, unsupported axes and obsolete app action/state
  entities.
- Changes only its selected physical side when paired.
- For FurniMove conversion, clears obsolete mandatory-pairing state and the old
  pairing repair; it never removes an operating-system bond.

Applying the matching profile through **Reconfigure** also clears the layout
repair on the next setup.

## Controls and actions

- Motor rows map `M1` to Head, `M2` to Back, `M3` to Legs and `M4` to Feet. Only
  axes with their exact Out/In rows are exposed. Motor position and angle sliders
  are absent because this app reports no motor positions.
- Named presets and utility buttons are selected by the first exact name,
  independently of category. QuietSleep and Snore are separate commands.
- Memory slots preserve all ordered `memory` rows; arbitrary `memory-preset`
  labels remain separate named buttons. Save-memory uses the requested ordered
  slot.
- Every other handset row the app uses also has a named button, with indexed
  keys that distinguish duplicate labels. Diagnostics list every captured row and
  the indexes in use.
- Actions use the shared command lock and all-target validation; paired sides
  retain their own profiles. An ordered row must have the same action name and
  category on every target. If it differs, select one device or physical side
  instead.

| Action | Parameters | Behavior |
|--------|------------|----------|
| `adjustable_bed.furnimove_action` | `device_id`, `row_index`, optional `duration`, `consumer`, `side` | Dispatch an ordered row through its app consumer. Hold duration is seconds; only held consumers accept an override. `widget` retains its fixed whitelist and timing. |
| `adjustable_bed.furnimove_move_simultaneously` | `first_motor`, `second_motor`, their `*_direction`, `duration_ms`, target | Combine two supported axes with full-frame OR and the RF checksum rule. |
| `adjustable_bed.furnimove_massage_program` | `program` 1–4, target | Programs 1, 2, 3 and Wave (4), including the source queue and local repeated-click behavior. |
| `adjustable_bed.furnimove_massage_duration` | `minutes` 10, 15, 20 or 30, target | Local advisory preference, not a hardware timer. It sends no duration packet and expiry does not stop massage. |
| `adjustable_bed.rename` | `name`, one physical target | Unique name, at most 18 UTF-16 units after trimming. Writes the original untrimmed UTF-8 text, then saves the trimmed name. |

### Massage

- Massage intensity and zone controls use the exact app factory, including its
  150 ms queues, Head/Feet ordering, Wave behavior and missing-key zero frames.
  Those factory frames do not authorize a generic zero STOP.
- Massage running, zone, intensity, program and duration sensors describe
  **local app state**, not receiver acknowledgement. Active zone/intensity and
  duration survive HA restarts; the program-click counter is retained across
  reconnects within one coordinator, matching the app's separate in-process
  behavior.
- Program selection accepts only programs present in the selected handset table;
  the mode-step button cycles those programs and is hidden when none are
  available.
- Wave intensity requires a `Massager3` row. The separate Wave program (4)
  requires `MassagerWave`, so a handset can offer that program without wave
  intensity.

### UBL, Sync and Child Lock

- UBL is a light that shows the reported state, rather than a fabricated
  discrete on/off switch. The [DOT handsets](#dot-receivers) also keep the
  **Toggle light** button their Okin DOT entries had.
- Sync and Child Lock have exact command buttons and reported booleans; Sync
  does not infer physical paired-side addressing.
- Hardware booleans are retained across the same coordinator's reconnects, but
  are not restored from storage as proof of current receiver state.
- The first valid feedback publishes reported off values even when they match
  the controller's defaults, so HA sensors leave unknown without needing an on
  transition.

## Commands

Keycodes are per handset and come from the pinned tables in
`custom_components/adjustable_bed/beds/furnimove/profiles.py`. The two app-shipped
tables below show how keycodes become frames.

### Offline table `00000`

| Row | Keycode | P1 | P2 (RF) | P3 (DOT) |
|-----|---------|----|---------|----------|
| `M2Out` (Back) | `0x00000001` | `04 02 00 00 00 01` | `e5 fe 16 00 00 00 01 05` | `05 02 00 00 00 01 00` |
| `M2In` (Back) | `0x00000002` | `04 02 00 00 00 02` | `e5 fe 16 00 00 00 02 04` | `05 02 00 00 00 02 00` |
| `M3Out` (Legs) | `0x00000004` | `04 02 00 00 00 04` | `e5 fe 16 00 00 00 04 02` | `05 02 00 00 00 04 00` |
| `M3In` (Legs) | `0x00000008` | `04 02 00 00 00 08` | `e5 fe 16 00 00 00 08 fe` | `05 02 00 00 00 08 00` |
| `Flat` | `0x10000000` | `04 02 10 00 00 00` | `e5 fe 16 10 00 00 00 f6` | `05 02 10 00 00 00 00` |

The offline table has no release row: ending refresh is its entire STOP.

### Shipped local aliases `280702` / `280703`

| Row | Keycode | P1 | P2 (RF) | P3 (DOT) |
|-----|---------|----|---------|----------|
| `DisobeyStandbyTime` (release) | `0x00000000` | `04 02 00 00 00 00` | `e5 fe 16 00 00 00 00 06` | `05 02 00 00 00 00 00` |
| `Flat` | `0x08000000` | `04 02 08 00 00 00` | `e5 fe 16 08 00 00 00 fe` | `05 02 08 00 00 00 00` |
| `M2In`, `M2Out` (Back) | `0x00000002`, `0x00000001` | `04 02 00 00 00 02`, `04 02 00 00 00 01` | `e5 fe 16 00 00 00 02 04`, `e5 fe 16 00 00 00 01 05` | `05 02 00 00 00 02 00`, `05 02 00 00 00 01 00` |
| `M3In`, `M3Out` (Legs) | `0x00000008`, `0x00000004` | `04 02 00 00 00 08`, `04 02 00 00 00 04` | `e5 fe 16 00 00 00 08 fe`, `e5 fe 16 00 00 00 04 02` | `05 02 00 00 00 08 00`, `05 02 00 00 00 04 00` |
| `ResetIn` | `0x100000AA` | `04 02 10 00 00 aa` | `e5 fe 16 10 00 00 aa 4c` | `05 02 10 00 00 aa 00` |
| `ResetOut` | `0x00000055` | `04 02 00 00 00 55` | `e5 fe 16 00 00 00 55 b1` | `05 02 00 00 00 55 00` |
| `UBL` | `0x00020000` | `04 02 00 02 00 00` | `e5 fe 16 00 02 00 00 04` | `05 02 00 02 00 00 00` |

### Fixed frames

| Command | Bytes | Description |
|---------|-------|-------------|
| DOT status query | `00 b0` | Sent after 400 ms at startup and 200 ms after **UBL** release on DOT connections |
| RF composite (example) | `e5 fe 16 00 00 00 05 01` | `M2Out` OR `M3Out` with the checksum recalculated over the first seven bytes |

## Feedback

- At least ten bytes are required.
- Ordinary `08/09 0b` frames AND the two big-endian 32-bit words at offsets 2
  and 6.
- RF `*5/*6 fe` frames use the word at offset 3 or 4 and state selector
  `06`/`07`; RF and ordinary parsing are gated by the live RF selection.
- UBL, Sync and Lock masks are respectively `0x00020000`, `0x10000000` and
  `0x04000000`.
- Exact CU170 uses its separate byte masks and retains Sync for byte 9 equal
  to 4.
- DOT's preliminary byte-13 UBL update can then be overridden by the
  ordinary/CU170 path.
- CSS notifications have no payload consumer.
- These paths report no motor angle, battery or current measurement.

## Command Timing

- Held main/favorite commands refresh at **100 ms**. HA bounds and serializes
  that refresh instead of reproducing Android callback races.
- Release uses the first `DisobeyStandbyTime` row only when present, with an
  uncancelled cleanup signal. Main release stops refresh at 100 ms and, for
  non-DOT, sends the optional second release at 200 ms.
- DOT queries `00 b0` after 400 ms at startup and 200 ms after **UBL** release;
  ordinary axis release has no such query.
- The offline table has no release row: ending refresh is its entire STOP.
- Memory programming sends MemoSave, its row-duration/frequency repeats, ends
  refresh after one frequency interval, sends the selected slot after two, then
  ends refresh after three. It does not invent a release opcode.
- Functions use their row timers and source-specific completion checks.
- Consumer cleanup is completed inside the command lock; an explicit STOP after
  cancellation does not append a release from a different consumer.

## Connection

### Bonding

- The app's `createBond()` request is advisory and immediately followed by
  connection; it does not await or prove a bond.
- HA connects without `pair=True` and does not gate FurniMove startup on an
  encrypted probe.
- For eligible named, unbonded receivers it makes an owned background bond
  request after GATT discovery, as a Bleak adaptation. Failure, unsupported
  backends or the operational five-second bound leave ordinary control
  available.
- On BlueZ a rejected request can drop the link, which Android's `createBond()`
  does not. After a rejection, a timeout or an unexpected disconnect while the
  request is pending, later connections skip it until Home Assistant restarts
  or the entry reloads.
- Client replacement, disconnect and unload cancel and join that task.
- An existing OS bond or an `okinmat`-prefixed name skips it; request completion
  never becomes a persisted bond-proof marker.

### RF eco BT receivers

An RF eco BT receiver (Device Information model `RF eco BT`, part 88802) can
keep advertising after a disconnect but refuse or time out reconnects
([#344](https://github.com/kristofferR/ha-adjustable-bed/issues/344),
[#633](https://github.com/kristofferR/ha-adjustable-bed/issues/633)).

- Once a connect to it has timed out or aborted since Home Assistant started, it
  is held connected, overriding the **Bluetooth connection** setting, and an unexpected drop schedules one automatic reconnect.
- Until then it keeps the configured handoff, so a receiver that reconnects
  normally stays free for the FurniMove app
  ([#336](https://github.com/kristofferR/ha-adjustable-bed/issues/336)).
- Holding the link blocks the app; press **Disconnect** to hand the receiver
  back until the next stalled connect. Other receivers keep the configured
  handoff.

### Device Information reads

- The controller owns Device Information reads: it subscribes first, then reads
  model, hardware, software and firmware in the app's staggered order. The
  generic manufacturer/model read pass is skipped for this profile.
- Debug logs identify each subscription and information/feedback read by
  characteristic, so a startup drop can be correlated with the last attempted
  operation.
- No extra handshake or command is sent to compensate for a disconnect.

### Dunlopillo offline controls

**App** [Dunlopillo](https://play.google.com/store/apps/details?id=de.dewertokin.dunlopillo) 2.2 (8), `de.dewertokin.dunlopillo`.

**Status** Not yet tested on hardware.

#### Setup

Choose **Dunlopillo app (offline controls)** for a bed you use with the
DewertOkin Dunlopillo app's offline remote. Pick the receiver by Bluetooth
address. Device Information and the DewertOkin manufacturer ID can suggest
this app alongside other choices. Setup checks the selected receiver for the
ordinary writable command characteristic.

#### Controls

Back, Legs and Flat are available as Home Assistant controls. Use
`adjustable_bed.furnimove_move_simultaneously` for combined back and legs
movement. Home Assistant uses the app's built-in two-motor layout `00000`.
The receiver can still report under-bed light, synchronization and child lock
state. A reported child lock prevents movement.

The `adjustable_bed.rename` action can change the receiver label when its
Device Name characteristic is writable. Pairing uses the Home Assistant
Bluetooth stack and can be requested in the background.

#### Wire format

The receiver's ordinary command, feedback, model, and name characteristics
are looked up across its GATT services. Home Assistant uses the last discovered
instance of each exact UUID and chooses the write mode from its properties.

<!-- generated:furnimove-dunlopillo-offline -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes |
|---|---|
| Back up | `04 02 00 00 00 01` |
| Back down | `04 02 00 00 00 02` |
| Legs up | `04 02 00 00 00 04` |
| Legs down | `04 02 00 00 00 08` |
| Flat | `04 02 10 00 00 00` |
| Back and legs up | `04 02 00 00 00 05` |
| Back and legs down | `04 02 00 00 00 0A` |
<!-- /generated -->

#### Release and feedback

Movement refreshes every 100 ms during a hold. STOP and cancellation end the
refresh without sending another frame. Reports start with `09` and use the
receiver model to choose the status bits. They carry no position values.

At connection, Home Assistant subscribes to feedback if it supports
notifications and reads the model and feedback if they are readable.

## Captured layouts

The setup selector contains every row below. Axes reflect the named commands
the app uses; action and memory counts preserve captured ordering and aliases.

| ID | Description | Axes | Rows | Memory | Massage | Source |
|----|-------------|------|------|--------|---------|--------|
| `12234` | RF HS-Elegance T silver - black | Head, Back, Legs, Feet | 29 | 4 | Yes | production |
| `80599` | RFS-ELLIPSE/SW-SW-06-1844/-/-/-/02 GR/---/--/2 ... | Back, Legs | 9 | 0 | No | production |
| `80601` | RFS-ELLIPSE/SW-SW-09-1845/-/-/M/02 GR/UBB/--/2 ... | Back, Legs | 11 | 1 | No | production |
| `80602` | RFS-ELLIPSE/WA-SW-06-1902/-/-/-/02 SW/---/--/2 ... | Back, Legs | 9 | 0 | No | production |
| `80603` | RFS-ELLIPSE/WS-SW-09-1845/-/-/M/02 | Back, Legs | 11 | 1 | No | production |
| `80604` | RFS-ELLIPSE/WA-SW-09-1845/-/-/M/02 SW/UBB/--/2 ... | Back, Legs | 11 | 1 | No | production |
| `80608` | RFS-ELLIPSE/WA-SW-06-1844/-/-/-/02 SW/---/--/2 ... | Back, Legs | 9 | 0 | No | production |
| `80616` | RFS-ELLIPSE/WS-SW-06-1844/-/-/-/02 GR/---/--/2 ... | Back, Legs | 9 | 0 | No | production |
| `80673` | "REMOTE CONTROL 2,4GHz ECO 2MOT. SW/E.VP/m.BA." | Back, Legs | 9 | 0 | No | production |
| `80674` | "REMOTE CONTROL 2,4GHz ECO 2MOT. SW/E.VP/m.BA./ ..." | Back, Legs | 9 | 0 | No | production |
| `80675` | "REMOTE CONTROL 2,4GHz ECO 2MOT. WA/E.VP/m.BA." | Back, Legs | 9 | 0 | No | production |
| `80676` | "SET REMOTE CONTROL 2,4GHz ECO 2MOTORIG SENDER ..." | Back, Legs | 9 | 0 | No | production |
| `80683` | "SET REMOTE CONTROL 2,4GHz ECO 2MOTORIG SENDER ..." | Back, Legs | 9 | 0 | No | production |
| `80685` | "SET REMOTE CONTROL 2,4GHz ECO 2MOTORIG SENDER ..." | Back, Legs | 9 | 0 | No | production |
| `81619` | "REMOTE CONTROL 2,4GHz ECO 1MOTORIG" | Back | 5 | 0 | No | production |
| `81620` | "SET REMOTE CONTROL 2,4GHz ECO 1MOTORIG" | Head | 5 | 0 | No | production |
| `82292` | RF-TOUCH/BRW/BK/14/2006 | Back, Legs | 14 | 2 | No | production |
| `82295` | RF-TOUCH/BRW/BK/19/2004 | Head, Back, Legs, Feet | 18 | 3 | No | production |
| `82417` | RF-TOPLINE SI/BK/BK/07 | Back, Legs | 9 | 0 | No | production |
| `82418` | RF-TOPLINE SI/BK/BK/11 | Back, Legs | 12 | 2 | No | production |
| `82620` | RF-TOPLINE BK/BK/BK/07/H | Back, Legs | 9 | 0 | No | production |
| `82634` | RF-TOPLINE BK/BK/BK/11 | Head, Back, Legs | 12 | 0 | No | production |
| `82635` | RF-TOPLINE BK/BK/BK/11/H | Head, Back, Legs | 12 | 0 | No | production |
| `82755` | RF-TOPLINE SI/BK/BK/03 | Head | 5 | 0 | No | production |
| `82757` | RF-TOPLINE BK/BK/BK/07/L | Back, Legs | 9 | 0 | No | production |
| `82760` | RF-TOPLINE BK/BK/BK/07/L | Back, Legs | 9 | 0 | No | production |
| `82764` | RF-TOPLINE BK/BK/BK/07/L | Back, Legs | 9 | 0 | No | production |
| `82767` | RF-TOPLINE BK/BK/BK/07/L | Back, Legs | 9 | 0 | No | production |
| `82770` | RF-TOPLINE SI/BK/BK/07/L | Back, Legs | 9 | 0 | No | production |
| `82785` | RF-TOPLINE BK/BK/BK/11 | Head, Back, Legs | 12 | 0 | No | production |
| `82786` | RF-TOPLINE SI/BK/BK/11/L | Head, Back, Legs | 12 | 0 | No | production |
| `82790` | RF-TOPLINE BK/BK/BK/11 | Head, Back, Legs | 12 | 0 | No | production |
| `82794` | RF-TOPLINE BK/BK/BK/11/L | Head, Back, Legs, Feet | 14 | 0 | No | production |
| `82795` | RF-TOPLINE BK/BK/BK/11/L | Head, Back, Legs, Feet | 14 | 0 | No | production |
| `82796` | RF-TOPLINE SI/BK/BK/11/L | Head, Back, Legs, Feet | 14 | 0 | No | production |
| `82797` | RF-TOPLINE BK/BK/BK/11/L | Head, Back, Legs, Feet | 14 | 0 | No | production |
| `82799` | RF-TOPLINE SI/BK/BK/11 | Head, Back, Legs, Feet | 14 | 0 | No | production |
| `83060` | RF-TOUCH/BRW/BK/14/2182/L | Back, Legs | 14 | 2 | No | production |
| `83126` | RF-TOUCH/BRW/BK/19/2114 | Back, Legs | 27 | 3 | Yes | production |
| `83219` | RF-TOUCH/BRW/BK/24/2068/- | Head, Back, Legs, Feet | 30 | 3 | Yes | production |
| `83358` | RF-TOPLINE BK/BK/BK/07 | Back, Legs | 9 | 0 | No | production |
| `83462` | SET RF-TOPLINE SI/BK/BK/07/M2/ST/DP2/LI/FL | Back, Legs | 9 | 0 | No | production |
| `83489` | RF-TOPLINE SI/BK/BK/11/L | Back, Legs | 9 | 0 | No | production |
| `84148` | "REMOTE CONTROL 2,4GHz ECO 2MOTORIG" | Back, Legs | 9 | 0 | No | production |
| `84149` | "SET REMOTE CONTROL 2,4GHz ECO 2MOTORIG" | Back, Legs | 9 | 0 | No | production |
| `84150` | "REMOTE CONTROL 2,4GHz ECO 2MOTORIG" | Back, Legs | 9 | 0 | No | production |
| `84151` | "SET REMOTE CONTROL 2,4GHz ECO 2MOTORIG" | Back, Legs | 9 | 0 | No | production |
| `84562` | RF-ECO+/06/AL/BK/L | Back, Legs | 9 | 0 | No | production |
| `84563` | RF-ECO+/07/AL/BK/L | Back, Legs | 9 | 0 | No | production |
| `84564` | RF-ECO+/09/AL/BK/L | Head, Back, Legs | 11 | 0 | No | production |
| `84582` | RF-ECO+/05/AL/BK/L | Head | 7 | 0 | No | production |
| `84762` | HS-IPROXX 2/09/GY/GY/SMP/H | Back, Legs | 11 | 0 | No | production |
| `84931` | RF-TOPLINE/07/AL/BK/L | Back, Legs | 9 | 0 | No | production |
| `84963` | RF-TOPLINE/07/BK/BK/L | Back, Legs | 8 | 0 | No | production |
| `85057` | RF-TOPLINE/11/AL/BK/L | Head, Back, Legs, Feet | 17 | 4 | No | production |
| `85058` | RF-TOPLINE/11/AL/BK/L | Back, Legs | 12 | 2 | No | production |
| `85124` | RF-LITE/06/BK/BK | Back, Legs | 9 | 0 | No | production |
| `85126` | SET RF-LITE/06/BK/BK/M2/S/IP20 | Back, Legs | 9 | 0 | No | production |
| `85281` | RF-FREE-ELEC PLUS/16/GY/GY/KL | Head, Back, Legs, Feet | 17 | 4 | No | production |
| `86432` | RF-STYLE | Back, Legs | 15 | 2 | No | production |
| `88875` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `88877` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `89137` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `89138` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `89139` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `89424` | RF ECO | Back, Legs | 8 | 0 | No | production |
| `89441` | RF-FREE-ELEC PLUS/12/GY/GY/KL | Back, Legs | 13 | 4 | No | production |
| `89448` | RF-FREE-ELEC PLUS/14/GY/GY/KL | Back, Legs, Feet | 14 | 4 | No | production |
| `89476` | RF-TOPLINE/11/AL/BK | Head, Back, Legs, Feet | 18 | 4 | No | production |
| `89545` | RF-TOPLINE/11/AL/BK | Back, Legs | 11 | 2 | No | production |
| `89746` | TOPLINE-11-SL-2M | Back, Legs | 10 | 2 | No | production |
| `89803` | LITELINE-7-SL-2M | Back, Legs | 8 | 0 | No | production |
| `89837` | RF-TOUCH/18/WH/BK/KL/L | Back, Legs | 26 | 3 | Yes | production |
| `90167` | RF1058 | Head, Feet | 23 | 4 | Yes | production |
| `90199` | TOPLINE-11-SL-3M/4M | Back, Legs | 9 | 2 | No | production |
| `90269` | RF-STYLE/07/WH/WH | Back, Legs | 14 | 4 | No | production |
| `90354` | RF-STYLE/07/WH/WH | Head, Back, Legs | 14 | 2 | No | production |
| `90392` | HS-IPROXX 2/09/GY/GY/SMP/H | Back, Legs | 11 | 0 | No | production |
| `90658` | RF-TOUCHLINE/15/BK/BK/KL | Head, Back | 16 | 4 | No | production |
| `90675` | RF-TOUCHLINE/15/AL/BK/KL | Head, Back | 16 | 4 | No | production |
| `90678` | RF-TOUCHLINE/19/AL/BK/KL | Head, Back, Legs, Feet | 20 | 4 | No | production |
| `90679` | RF-TOUCHLINE/19/BK/BK/KL | Head, Back, Legs, Feet | 20 | 4 | No | production |
| `90882` | TOPLINE-11-BK-2M | Back, Legs | 11 | 2 | No | production |
| `90916` | RF-TOUCHLINE/21/AL/BK/KL | Head, Back, Legs, Feet | 29 | 2 | Yes | production |
| `90918` | RF-TOUCHLINE/21/AL/BK/KL | Back, Legs | 27 | 3 | Yes | production |
| `90926` | RF-ECO+/04/AL/BK | Back, Feet | 6 | 0 | No | production |
| `90928` | TOPLINE-11-SL-3M/4M | Back, Legs | 12 | 2 | Yes | production |
| `91050` | RF-TOUCHLINE/21/AL/BK/KL | Back, Legs | 24 | 3 | Yes | production |
| `91244` | RF-FLASHLINE/07/WH/GY | Back, Legs | 8 | 0 | No | production |
| `91246` | RF-FLASHLINE/09/WH/GY | Back, Legs | 11 | 2 | No | production |
| `91334` | TOPLINE-11-BK-2M | Back, Legs | 10 | 2 | No | production |
| `91616` | HS-IPROXX 2/09/GY/GY/SMP/H/L | Back, Legs | 11 | 0 | No | production |
| `91751` | LITELINE-7-BK-2M | Back, Legs | 8 | 0 | No | production |
| `91914` | RF-TOUCH/23/WH/BK/KL | Head, Back, Legs, Feet | 30 | 3 | Yes | production |
| `91983` | RF1058 (91983) with CU458-2 (92264) and/or HE200 (90168 | Head, Feet | 21 | 3 | Yes | production |
| `92063` | LITELINE-7-GR-2M | Back, Legs | 8 | 0 | No | production |
| `92113` | RF-STYLE/BK/BK/14/2009 | Back, Legs | 14 | 4 | No | production |
| `92129` | TOPLINE-11-SL-2M | Back, Legs | 24 | 2 | Yes | production |
| `92428` | RF Topline | Back, Legs | 15 | 2 | No | production |
| `92461` | \n  RF-TOPLINE\n  SI/BK/BK/07\n | Back, Legs | 9 | 0 | No | production |
| `92471` | RF Topline | Back, Legs | 12 | 2 | No | production |
| `92535` | RF-LITELINE/07/ | Back, Legs | 9 | 0 | No | production |
| `92591` | RF-FLASHLINE/09/WH/GY | Back, Legs | 11 | 2 | No | production |
| `93025` | RF-STYLE/07/WH/WH | Back, Legs | 9 | 0 | No | production |
| `93055` | RF-TOPLINE/15/WH/BK M2/S/ST/IP20/BLI/FL/LED/M/EXCL | Back, Legs | 15 | 2 | No | production |
| `93300` | RF-STYLE/07/WH/WH | Back, Legs | 14 | 4 | No | production |
| `93305` | RF-TOPLINE SI/BK/BK/07 | Back, Legs | 9 | 0 | No | production |
| `93306` | RF-TOPLINE SI/BK/BK/11 | Back, Legs | 12 | 2 | No | production |
| `93329` | RF-TOPLINE/15/AL/BK/M3/S/ST/IP20/BLI/FL/LED/M | Head, Back, Legs | 17 | 4 | No | production |
| `93332` | RF-TOPLINE/15/AL/BK/M4/S/ST/IP20/BLI/FL/LED/M | Head, Back, Legs, Feet | 17 | 2 | No | production |
| `93339` | RF-TOPLINE/15/AL/BK | Back, Legs | 23 | 2 | Yes | production |
| `93558` | RF1058 | Head, Feet | 21 | 3 | Yes | production |
| `94186` | RF-TOPLINE BICO/BK/11 | Back, Legs | 13 | 2 | No | production |
| `94238` | "RF Flashline memory-black " | Back, Legs | 11 | 2 | No | production |
| `94239` | RF Flashline black | Back, Legs | 8 | 0 | No | production |
| `94369` | RF-TOPLINE BICO/BK/15 | Head, Back, Legs, Feet | 20 | 4 | No | production |
| `94428` | RF-TOPLINE LATTOFLEX/4M/15/BK | Head, Back, Legs, Feet | 20 | 4 | No | production |
| `94429` | RF-TOPLINE LATTOFLEX/3M/BK/15 | Head, Back, Legs | 17 | 4 | No | production |
| `94430` | RF-TOPLINE LATTOFLEX/2M/BK/11 | Back, Legs | 12 | 2 | No | production |
| `94495` | RF-FLASHLINE/TEMPUR/07/BLACK | Back, Legs | 8 | 0 | No | production |
| `94500` | RF-FLASHLINE/TEMPUR/09/BLACK | Back, Legs | 12 | 2 | No | production |
| `96312` | RF34/07/BK/BK | Back, Legs | 9 | 0 | No | production |
| `96313` | RF34/07/WH/GY | Back, Legs | 9 | 0 | No | production |
| `96314` | RF28/07/BK/BK | Back, Legs | 9 | 0 | No | production |
| `96315` | RF28/07/WH/GY | Back, Legs | 9 | 0 | No | production |
| `97134` | RF-TOPLINE/11/AL/BK/L | Back, Legs | 12 | 2 | No | production |
| `97135` | RF-TOPLINE/15/AL/BK/L | Head, Back, Legs, Feet | 16 | 2 | No | production |
| `97450` | RF34/09/WH/GY/ M2/S/IP20/M/FL/DOT PROTOCOL | Back, Legs | 10 | 2 | No | production |
| `97544` | RF34/09/BK/BK/ M2/S/IP20/M/FL/DOT PROTOCOL | Back, Legs | 10 | 2 | No | production |
| `98035` | RF6707 | Head, Back | 7 | 0 | No | production |
| `00000` | Offline two-motor controls | Back, Legs | 5 | 0 | No | shipped-offline |
| `280702` | RF-TOPLINE SI/BK/BK/11 | Back, Legs | 9 | 0 | No | shipped-local |
| `280703` | RF-TOPLINE SI/BK/BK/11 | Back, Legs | 9 | 0 | No | shipped-local |

## Notes

### Analysis provenance

Based on FurniMove 2.2.0 (`com.okin.okinsmartcomfort`), with its product
tables captured on 2026-09-30 and refreshed on 2026-12-06. Ref [#633](https://github.com/kristofferR/ha-adjustable-bed/issues/633)
and [#556](https://github.com/kristofferR/ha-adjustable-bed/issues/556).
