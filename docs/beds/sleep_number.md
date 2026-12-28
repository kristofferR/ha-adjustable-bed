# Sleep Number

**Status:** Partly tested (Climate 360 and i8 / FlexFit 2 beds; the newer SleepIQ controls need testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed) with protocol detail and field testing from [@homer-aty](https://github.com/homer-aty) and [@JonGilmore](https://github.com/JonGilmore)

**Testing:** Climate 360 (Fuzion) beds in [#318](https://github.com/kristofferR/ha-adjustable-bed/issues/318), [#574](https://github.com/kristofferR/ha-adjustable-bed/issues/574) and [#623](https://github.com/kristofferR/ha-adjustable-bed/issues/623), and i8 / FlexFit 2 (BAM/MCR) beds in [#322](https://github.com/kristofferR/ha-adjustable-bed/issues/322) and [#565](https://github.com/kristofferR/ha-adjustable-bed/issues/565); the controls added from SleepIQ 5.4.11 need testing.

## Known Models

- Sleep Number Climate 360 bases advertising as `Smart bed *`
- Sleep Number FlexFit / FlexFit Smart bases using the Fuzion bamkey protocol
- Older Sleep Number BAM/MCR bases such as some i8 / 360 FlexFit 2 beds
  advertising the MCR UART service

| Transport | Service | Typical models |
|---|---|---|
| Fuzion | `09d23fae-90e6-44c2-95b6-0b3d0f1abf25` | Climate 360, FlexFit, FlexFit Smart |
| MCR | `ffffd1fd-388d-938b-344a-939d1f6efee0` | Older BAM / i8 / 360 FlexFit 2 |

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [SleepIQ](https://play.google.com/store/apps/details?id=com.selectcomfort.SleepIQ) 5.4.11 (code `1787576046`) | `com.selectcomfort.SleepIQ` |

## Features

Controls appear according to what the connected bed reports it has; the model
name alone adds none.

| Feature | Fuzion | MCR |
|---|---|---|
| Head/foot movement and percentage targets | ✅ Yes (0-100%) | ✅ When foundation supports them |
| Position feedback | ✅ | ✅ |
| Foundation presets | ✅ Supported presets (Flat, Zero-G, Anti-Snore, TV) | ✅ Supported presets per side |
| Favorite memory | ✅ Slot 1: recall and save | ✅ `Favorite` foundation preset |
| Firmness (Sleep Number setting) | ✅ Configured side | ✅ Left and right |
| Favorite firmness and responsive air | ✅ Named service commands | ✅ Named service commands |
| Under-bed lighting | ✅ Level and timer | ✅ Foundation lighting and options |
| Core heating/cooling | ✅ On beds that have it (one climate entity; heating only on beds with Heidi) | ❌ |
| Footwarming | ✅ On beds that have it | ✅ On bases that have it |
| Temperature schedules | ✅ Named service commands | ❌ |
| Massage and outlets | ❌ | ✅ On bases that have them |
| Presence polling | ✅ Left/right, disabled by default | ❌ |

Use the normal cover, position, firmness, preset, lighting and climate entities
for everyday controls. Additional controls and structured queries are available
through [`adjustable_bed.sleep_number_command`](sleep-number-services.md),
including temperature programs, firmness favorites, responsive air, older-bed
massage, footwarming, outlets and foundation settings. The service validates
parameters and capabilities before executing requests; it does not accept raw
protocol bytes or arbitrary command strings.

## Connection and authentication

Sleep Number uses two distinct BLE transports. Detection selects the controller
from the advertised service, rather than assuming all models share one protocol.
The bed allows only one BLE client at a time, so close the phone app before
connecting.

### Fuzion

The application connects and discovers GATT services, requests bonding, reads
Auth, and only then subscribes to notifications. The integration follows that
order. It does not request pairing during the initial connection or repeatedly
pair a connection whose bond is still usable.

**Auth results:**

- Auth must return a 16-byte session UUID. The read uses the app's three
  attempts, each with a 10-second timeout.
- An empty or short value such as `0000` is an authentication failure, as is
  UUID one. These failures invalidate the cached bond marker, allow the next
  connection attempt to request pairing, and raise the pairing repair if
  recovery fails.
- The all-zero UUID means the connection limit was reached; it blocks startup
  without invalidating the bond or requesting re-pairing.
- None of these responses permit notification startup or commands. Successful
  notification subscription alone does not prove authentication.
- An ATT error 15 (`Insufficient encryption`) is an authentication failure, just
  like ATT error 5.

**Transport and bonding:**

- Recovery tracks the adapter or Bluetooth proxy that actually carried the
  connection. Pairing on the Home Assistant host does not create a bond on a
  separate ESPHome proxy. Use the integration's pairing repair for the active
  transport and close the phone app before connecting.
- If the bed needs pairing, [check which button your system uses](../SETUP_BY_MODEL.md#sleep-number).
  On FlexFit and Climate360, hold **Favorite** on the frame near your hip
  until it flashes blue. For a system that pairs at the pump, hold **Pair**
  on the pump until the indicator flashes yellow.
- An authentication failure through an ESPHome proxy clears both the proxy's
  cached GATT table and Home Assistant's copy of it while the link is still up.
  `use_services_cache=False` does not bypass either cache.
- The next coordinator attempt and the setup and repair retries discover the
  real layout and verify the existing bond without pairing again, because
  re-pairing a bonded ESPHome device can fail with error 82.
- Only a second authentication failure through the same proxy clears the bond
  marker and requests pairing.
- A link that a one-connection bed must retain keeps its services and is not
  cleared.

> [!NOTE]
> Earlier documentation incorrectly stated that Fuzion never bonds. The 5.4.11
> application explicitly bonds after service discovery. This ordering matters
> for the proxy failures reported in #318 and the startup failures in #565 and
> #574.

#### Field evidence

- **#574:** the September 22 captures show that the ESPHome proxy completed
  pairing and retained a bond, while the subsequent Auth read returned zero
  bytes. Other GATT reads worked. That identifies the failed step but does not
  show why the bed returned an empty Auth value.
- **#660:** support bundles from the same bed show four different handle layouts
  for the Fuzion service across ten days: same characteristics, different order.
  After a power outage, the ESPHome proxy kept serving the table it had cached
  in flash. The Auth read landed on another characteristic and returned 2 bytes,
  and notification subscriptions hit descriptors (`Write not permitted`) or
  encrypted values (`Insufficient encryption`). Every error matches the layout
  discovered after the user erased the proxy, so the bond itself was intact. The
  empty Auth value in #574 fits the same cause.
- **#318:** earlier releases forced OS pairing on every connection
  (`pair=True`), which made ESP32 / ESPHome Bluetooth proxies report
  `auth fail reason=82` and leave the connection wedged in the `ESTABLISHED`
  state, breaking every reconnect until the proxy was factory-reset.
- Regular support bundles now retain the latest setup/pairing HA trace and
  available proxy logs, including Auth outcome and read length, so this does
  not require a separate diagnostic HA build or manual debug-log download. The
  standard ESPHome API cannot report stored bond keys or link-security details;
  those fields require proxy firmware support.
- The runtime recovery correction is not yet confirmed to work on Climate 360
  hardware.

### MCR

- MCR uses its own binary session binding. The integration persists a random
  nonzero 64-bit client identity and uses the addresses assigned by the bind
  response for subsequent frames. It does not derive the client identity from
  the bed's Bluetooth address or continue after a missing bind response.
- Basic BLE control works without OS-level pairing.
- MCR keeps its Bluetooth connection open after startup. **Bluetooth
  connection** does not change this behavior. A dropped link reconnects on the
  next command, avoiding repeated connections between notification subscription,
  session binding and follow-up reads on older BAM/MCR beds.

## Protocol Details

### Fuzion / Climate 360 / FlexFit

**Service UUID:** `09d23fae-90e6-44c2-95b6-0b3d0f1abf25`
**BamKey UUID (write/notify):** `421e00f3-ae76-4c49-ab6e-39e4df4a5333`
**Auth UUID:** `8d4675a5-b5fa-42b2-b587-0ee71c46b709`
**Transfer Info UUID:** `e8d06e2a-c987-48f8-93a8-4d18d56b4337` (must be present and readable when connecting; the bed's controls never read it)
**Bulk Transfer Notify UUID:** `0ec9a5a3-8ac3-4582-92f3-1666421f323d` (must be present with read, write-without-response and notify when connecting; the bed's controls never use it)
**Format:** `fUzIoN` framed bamkey blobs with CRC validation

- Fuzion reads Auth (`8d4675a5-b5fa-42b2-b587-0ee71c46b709`) before subscribing
  to BamKey (`421e00f3-ae76-4c49-ab6e-39e4df4a5333`) notifications. It does not
  subscribe to bulk transfer notifications (`0ec9a5a3-8ac3-4582-92f3-1666421f323d`).
- The logical command payloads are bamkey strings, `<BAMKEY> <arg1> <arg2> ...`.
  Text commands, including the trailing space on commands without arguments,
  are wrapped in CRC-checked `fUzIoN` frames.
- Frames are written to the BamKey characteristic without response. Writes
  respect the characteristic's supported chunk size.
- Session UUID notifications signal that a framed response is available to
  read; unrelated sessions are ignored and fragmented reads are assembled before
  parsing.
- Command acknowledgements and query responses depend on the
  notification/readback path, so the integration keeps the BamKey notification
  channel subscribed even when **Read bed position** is off.
- `head` is mapped to the integration's `back` actuator and `foot` is mapped to
  `legs`.

### BAM / MCR (older i8 / 360 FlexFit 2)

**Service UUID:** `ffffd1fd-388d-938b-344a-939d1f6efee0`
**Notify UUID:** `ffffd1fd-388d-938b-344a-939d1f6efee1`
**Write UUID:** `ffffd1fd-388d-938b-344a-939d1f6efee2`
**Format:** MCR binary frames with `0x16 0x16` sync bytes and Fletcher-style CRC

- Older BAM/MCR beds use a binary request/response protocol instead of BamKey
  text commands.
- Framed requests use assigned session addresses, integrity checks, response
  correlation and fragmented transport.
- On the wire, right is side 0 and left is side 1. Two-side replies list right
  first: pump status (node `0x02`, function `0x12`) is `[adjusting, right,
  left]`, and chamber and favorite firmness replies use the same order.
- Foundation and pump operations retain their distinct message layouts and
  capability checks.

## Detection

Detection uses the unique Sleep Number service UUID for each protocol family:

- `09d23fae-90e6-44c2-95b6-0b3d0f1abf25` (Fuzion)
- `ffffd1fd-388d-938b-344a-939d1f6efee0` (MCR)

The bed-type list has one **SleepIQ app, Fuzion (Climate 360, FlexFit) and older
(i8, 360 FlexFit 2) bases · Sleep Number** row. When Home Assistant has
seen the advertisement, setup confirms the transport from its service without
asking; otherwise it asks which base the bed is, and a detected transport stays
one answer away. A Fuzion entry then asks its side; a BAM/MCR entry asks no
side, since it exposes both. Either then asks **Read bed position**. A model name alone never chooses the
transport, and existing entries are not moved to the other one. **Reconfigure**
lists both transports under their own names.

Typical device names look like:

- `Smart bed 0074E7` (Fuzion)
- `64:DB:A0:07:DD:02` (MCR; the BLE name may just be the MAC address)

### Sides

- Fuzion entries control the selected side: the `auto` protocol variant defaults
  to the left side, `left` and `right` target that side explicitly.
- Paired entries bind commands to their selected side.
- A standalone MCR entry exposes both sides, with separate firmness, preset and
  supported motor controls.
- One side per Fuzion entry keeps the implementation compatible with the
  entity model while still exposing split-base control.

## Commands

The integration's everyday Fuzion entities use the bamkeys below. The complete
Fuzion and MCR command and parameter lists, including temperature programs, are
in [Sleep Number BLE commands](sleep-number-services.md).

### Actuator Control

| Command | Bamkey | Description |
|---------|--------|-------------|
| Read head position | `ACTG <side> head` | Native percentage |
| Read foot position | `ACTG <side> foot` | Native percentage |
| Set head target | `ACTS <side> head <0-100>` | Percentage target |
| Set foot target | `ACTS <side> foot <0-100>` | Percentage target |
| Halt | `ACHA` | Global halt of every actuator |
| Movement status | `ACTM` | Per-actuator movement status for both sides |
| Current preset | `AGCP <side>` | Preset in progress |
| Homing state | `ACHG` | Homing progress |

The global `ACHA` halt can stop the other side of a split base too. The
integration does not invent a side-specific release from unused generated
methods.

> [!NOTE]
> Earlier versions of this document listed per-side `ACTH <side> head|foot`
> stops and said the integration avoided `ACHA`. The controller now sends the
> app's global `ACHA` for every stop, including on user release.

### Presets

| Command | Bamkey | Description |
|---------|--------|-------------|
| Flat | `ACSP <side> flat 0` | Preset, timer 0 |
| Zero-G | `ACSP <side> zero_g 0` | Preset, timer 0 |
| Anti-Snore | `ACSP <side> snore 0` | Preset, timer 0 |
| TV | `ACSP <side> watch_tv 0` | Preset, timer 0 |
| Favorite (memory 1) | `ACSP <side> favorite 0` | Recall the single native memory |
| Save Favorite | `ACPS <side> favorite <head> <foot>` | Saves the side's current actuator positions |

### Under-Bed Light

| Command | Bamkey | Description |
|---------|--------|-------------|
| Read light settings | `UBLG` | Level and timer |
| Set light level and timer | `UBLS <off\|low\|medium\|high> <minutes>` | Untouched field is preserved |
| Read automatic light | `UBAG` | On or off, and its level |
| Turn automatic light on, or set its level | `UBAS true <low\|medium\|high>` | |
| Turn automatic light off | `UBAS false low` | The app sends `low` with every disable |

### Bed Presence

| Command | Bamkey | Description |
|---------|--------|-------------|
| Read occupancy | `BAMG [{"bamkey":"LBPG","args":"left"},{"bamkey":"LBPG","args":"right"}]` | Both sides in one grouped request |
| Read occupancy (fallback) | `LBPG <side>` | Used per side when the bed reports `BAMG` as unknown |

### Sleep Number Setting

| Command | Bamkey | Description |
|---------|--------|-------------|
| Read Sleep Number setting | `SNCG <side>` | Adjustment status, ambient and user Sleep Number |
| Set Sleep Number setting | `PSNS <side> <5-100>` | Starts an asynchronous adjustment, steps of 5 |

> [!NOTE]
> Earlier versions of this document listed `PSNG <side>` for reading the
> setting. The controller now reads firmness from `SNCG`.

### Climate / Thermal Controls

The SleepIQ app internally names the two thermal hardware modules **Frosty**
(the "Cooling Module", cooling-only) and **Heidi** (the "Core Temperature
Module", which supports both heating *and* cooling). Only one is typically
present on a given bed; Heidi is the more modern superset.

| Command | Bamkey |
|---------|--------|
| Check footwarming presence | `FWPG <side>` |
| Read footwarming state | `FWTG <side>` |
| Set footwarming level/timer | `FWTS <side> <off\|low\|medium\|high> <minutes>` |
| Check cooling-module (Frosty) presence | `CLPG <side>` |
| Read cooling-module mode | `CLMG <side>` |
| Set cooling-module mode/timer | `CLMS <side> <mode> <minutes>` |
| Check core-temperature-module (Heidi) presence | `THPG <side>` |
| Read core-temperature-module mode | `THMG <side>` |
| Set core-temperature-module mode/timer | `THMS <side> <mode> <minutes>` |

Mode values come from the SleepIQ app's `ThermalMode` enum:

- `off`
- `cooling_pull_low`, `cooling_pull_med`, `cooling_pull_high` (Frosty + Heidi)
- `cooling_push_high` (Heidi only, exposed as the `boost` preset)
- `heating_push_low`, `heating_push_med`, `heating_push_high` (Heidi only)

- Thermal and footwarming entities are created from the system configuration
  (`SYCG`) flags and each side's presence query, which the integration reads
  itself.
- Turning Frosty or Heidi off sends `timer=0` to match the SleepIQ app's
  behaviour. Footwarming keeps the current remaining timer when turned off, also
  matching the app.
- System capabilities come from `SYCG`.

## Home Assistant entities

| Entity | Transport | Notes |
|--------|-----------|-------|
| `Under-bed lights` light | Fuzion, MCR | |
| `Light level` number | Fuzion | Values `0-3`; the manual light only |
| `Automatic under-bed light` switch | Fuzion, MCR | |
| `Automatic under-bed light level` select | Fuzion | `Low`, `Medium`, `High` |
| `Light timer` select | Fuzion | `Off`, `15 min`, `30 min`, `45 min`, `1 hr`, `2 hr`, and `3 hr` |
| `Left in bed` / `Right in bed` binary sensors | Fuzion | Enabled by default. They update only while the bed is connected and never keep it connected |
| `Sleep Number setting` number | Fuzion | Configured side |
| `Sleep Number setting left` / `Sleep Number setting right` numbers | MCR | |
| `Foundation preset left` / `Foundation preset right` selects | MCR | `Favorite`, `Read`, `Watch TV`, `Flat`, `Zero G`, `Snore`, as supported |
| `Climate` climate | Fuzion | Unified entity routed to whichever module the bed has. HVAC modes `off`, `cool`, and (Heidi only) `heat`; preset modes `low`, `medium`, `high`, and (Heidi only) `boost` |
| `Footwarming` climate | Fuzion | `low`, `medium`, and `high` presets |
| `Climate timer` select | Fuzion | `30 min` through `10 hr` |
| `Footwarming timer` select | Fuzion | `30 min` through `6 hr` |

- Occupancy polling sends a grouped `BAMG` request for both sides in one call,
  then publishes separate left/right binary sensors. The poll runs only over
  an open link and does not extend **Seconds to stay connected**; choose
  "Always stay connected" for continuous occupancy.
  The former single `Bed Presence` alias is removed once the per-side sensors
  exist.
- Implemented BAM/MCR operations include the init handshake, reading and setting
  left/right firmness, triggering left/right foundation presets, and reading and
  writing under-bed light state.

## Position Feedback

Position values are native percentages, not degrees, so the integration exposes
0-100 direct-position controls instead of degree-based sliders. Enable position
feedback in integration options to expose position sliders. Optional polling can
keep the BLE connection occupied, so leave it disabled if it interferes with
another controller.

### Fuzion

- For a single-address Fuzion pair, each position report belongs to the side
  that was queried. Commands refresh that side before releasing the command
  lock, and the side's entities receive each new reading immediately.
- With position feedback enabled, all articulation targets and preset entry
  points, including sliders, held controls and named service commands, monitor
  movement at the app's one-second interval.
- Targets use the selected actuator's `ACTM` status; presets use `AGCP <side>`.
  Both read the side's enabled `ACTG` axes and publish intermediate and final
  measured percentages, rather than leaving the initial position on screen until
  the next press (#623).
- Bluetooth response time adds to the interval; Fuzion does not stream actuator
  positions like Linak. Stop or a replacement command can cancel the refresh.
- Cancellation, failure and timeout send the global halt before releasing the
  command queue, then attempt bounded readback with a fresh cancellation event.
  Explicit Stop also refreshes both physical sides because Fuzion's halt is
  global.
- A halt, preset cancellation or firmness interrupt goes out immediately
  even if the previous request is still awaiting a reply. The bed identifies
  the session but omits the command ID. The integration assumes replies
  arrive in order and skips the outstanding notification before reading
  the stop reply. If only one notification arrives for the two writes,
  the stop stays unconfirmed. With position monitoring enabled, a global
  halt still requests the stopped positions after the response deadline.
- Other commands wait for the cancelled request's notification or its
  original deadline. Restoring notifications on the same connection and
  authenticated session preserves that wait. A new connection or session
  starts with no outstanding replies.
- A 90-second integration timeout bounds the wait if the bed never reports
  completion; it is not a hardware movement deadline.
- Homing polls every 300 ms using its separate `ACHG` progress state and reads both sides on
  completion; it does not infer progress percentages.
- Preset monitoring follows the current movement, without holding the command
  queue for a preset timer's countdown.

### MCR

- MCR movement performs its own status checks even with optional angle sensing
  disabled. Held controls send continued-adjustment requests; position targets
  and presets wait for stationary feedback.
- A target that stops short reports an error instead of treating command
  delivery as completed movement. Positions are read again after release,
  including cancellation.
- Like the app, the integration sends the side's halt (`MFHL`/`MFHR` `110`)
  only when a held control is released or movement is cancelled or fails. A
  finished preset or position target is not halted, because the halt clears
  the bed's active preset.
- A side that stands still at flat with no active preset shows **Flat** in its
  preset select instead of unknown.
- If MCR reports that it needs homing, use the selected side's **Flat** preset.
  Recovery is monitored and succeeds only after the homing flag clears. Other
  configuration, actuator and obstruction faults still block motion. The
  integration does not bypass those faults to force a reset.
- MCR presets retain the app's selected-side routing. A side selector does not
  guarantee mechanically independent movement on foundations with shared
  sections. Firmware/layout-specific reports that some presets move both sides
  remain pending real-user validation; there is no blanket whole-bed preset
  restriction.

## Wire codec

`codec/sleepiq.py` implements the two independent formats. The controllers keep
Auth/binding, capability hydration, movement checks and cancellation cleanup.
The example frames below are built from the app's encoders, not captured from
a bed. `tests/test_sleepiq_vectors.py`
checks framing, corruption rejection, address fields and notification splits.

<!-- generated:sleepiq-frames -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Example | Frame |
|---|---|
| Fuzion halt | `66 55 7A 49 6F 4E 13 00 00 00 41 43 48 41 20 42 8F 7B AF` |
| Fuzion left head 100 | `66 55 7A 49 6F 4E 20 00 00 00 41 43 54 53 20 6C 65 66 74 20 68 65 61 64 20 31 30 30 2D D0 43 18` |
| MCR flat, assigned addresses 1234 / 5678 | `16 16 42 12 34 56 78 42 12 34 15 02 04 00 10 4C` |
<!-- /generated -->

## Profiles

### SleepIQ Fuzion and MCR

**Status:** Partly tested (the foundation and pressure controls have field reports; the diagnostic and configuration actions need testing)

<!-- generated:sleepiq-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Profile | Response timeout | Response retries | Discovery delay | Selection |
|---|---|---|---|---|
| fuzion | 7.128 s | 0 | 0 s | FUZION generation |
| mcr | 0.9 s | 3 | 0.128 s | Other generations, UART service |
<!-- /generated -->

#### Setup

Choose **SleepIQ app, Fuzion (Climate 360, FlexFit) and older (i8, 360 FlexFit
2) bases · Sleep Number**, then the route advertised by the bed: **Fuzion base:
Climate 360, FlexFit or FlexFit Smart** or **Older base: i8 or 360 FlexFit 2**. Service UUIDs determine the
route; Bluetooth names and product names do not enable optional hardware.
Fuzion requires readable Auth and TransferInfo, readable/notifiable/writable
BulkTransfer and public command characteristics. BulkTransfer is validated but
is never used to transfer files. MCR requires writable RX and notifiable TX.
Home Assistant manages the host's MTU and bond; Android SDK-specific MTU and
CCCD operations are not issued through unrelated backend APIs.

#### Controls

Privacy, per-side responsive air and automatic under-bed lighting are native
switches. Discrete under-bed lighting uses the light entity. MCR also offers a
head-tilt switch for a HEADTILT chamber and local outlet/automatic night-light
switches when their nodes are present. Extra local light/outlet and timer
parameters remain on the structured action, which sends immediately.

On Fuzion the automatic light has its own level, separate from the manual
light's: **Automatic under-bed light level** changes it without turning the
automatic light on or off, and without touching the manual light. The bed does
not keep that level while the automatic light is off, so a level chosen then is
kept by Home Assistant until the connection ends and is sent when the automatic
light is turned on. If the bed does not report its automatic light setting, the
level is unknown and cannot be set; the manual light keeps working.

Fuzion has a **Reading** preset where the bed reports it. Once the bed's
configuration has been read, it also has diagnostic **Restart bed**,
**Calibrate bed position** and **Reset saved positions** buttons (the last two
only with articulation), disabled by default; the dashboard card asks for
confirmation before pressing them. **Restart bed** restarts both components.
An MCR base has a diagnostic, confirmed **Reset** button per side for each preset
it reports, such as **Reset left Zero G position**, also disabled by default.
Clock synchronization
uses the shared `sync_clock` action. Local hardware diagnostics and their results
use the structured action. Requests cannot enable cloud uploads or network tests.
The beds have no bed alarm here; phone alarms are outside this integration.

#### Notifications and state

Fuzion's text parser removes the first `PASS:ACK` occurrence and then the first
`PASS:` occurrence, even within JSON. MCR compares the full weighted checksum
before accepting a response, and its notification merger emits the first complete
frame, discarding trailing bytes in that callback. Massage and footwarming reply
timers use signed shorts; foundation timer fields use unsigned arithmetic.

A fragmented command finishes before cancellation can send Stop. A Fuzion
notification or the start of an MCR reply that arrives before the
last part of Stop goes out cannot confirm it. A complete MCR reply can
still arrive ahead of a partial one. Some commands have identical replies,
so a very late reply can still be ambiguous.

Queued work, readback and cleanup are fenced to the original client, controller,
profile and connection. Queries, binding and release frames do not count as the
user's control write. Optional thermal hardware must pass the per-side presence
query as well as the system feature flag.

## Notes

### Analysis provenance

Based on SleepIQ 5.4.11 (`com.selectcomfort.SleepIQ`). Wi-Fi and account
provisioning, firmware and file transfers, destructive factory operations and
cloud report export are outside the integration's scope.
