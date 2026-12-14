# Sleeptracker Smart Bed processor

**Status:** Partly tested (partly confirmed on an ActiveBreeze STS-60; other hardware needs testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

The **Tempur Sleeptracker-AI (ProSmart, ActiveBreeze)** selection
controls the bed directly over Bluetooth, as Tempur Sleeptracker-AI
`com.fullpower.applications.horizon` **3.6.2 (262)** does.

## Known Models

- TEMPUR-Ergo ProSmart / ProSmart Air beds operated with Tempur Sleeptracker-AI
- TEMPUR ActiveBreeze beds (large and small layouts), including a user-confirmed
  ActiveBreeze STS-60 ([issue #693](https://github.com/kristofferR/ha-adjustable-bed/issues/693))
- Ergo, Ergo Smart, Slim, Slim Smart and Slim ProSmart app layouts (see
  [App layout and sides](#app-layout-and-sides))
- The reported KSSF05C / MC232SC entries of the same bed expose UART and are
  configured separately; see [Select the processor](#select-the-processor)

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [Tempur Sleeptracker-AI](https://play.google.com/store/apps/details?id=com.fullpower.applications.horizon) 3.6.2 (262) | `com.fullpower.applications.horizon` |

## Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Back, legs, lumbar (layout-dependent; generic layout back and legs) |
| Position Feedback | ⚠️ Motor positions in pulses on processors that report them |
| Position Control | ⚠️ Back and legs targets in pulses on ProSmart, Slim ProSmart and ActiveBreeze layouts |
| Wireless sync | ✅ Read-only status when reported |
| Presets | ✅ Flat, Zero G, Anti-Snore, TV, favorite 1 / favorite 2 (layout-dependent) |
| Preset save | ✅ Zero G, Anti-Snore, TV and favorites; Flat cannot be saved; processor types 5, 6 and 7 disable saving |
| Massage | ✅ Pattern on all layouts; head/foot steps on supported layouts; premium 28/40 Hz, wave, wind-down, strength and pattern selects |
| Safety light | ✅ Toggle button and a sensor showing its state |
| ActiveBreeze climate | ✅ Left/right Off / Cool / Heat, levels 0–3, Constant / Curve |
| Automation actions | ✅ Five [typed actions](../SERVICES.md#sleeptracker-smart-bed) |
| Pairing two sides | ⚠️ Only two beds with their own Bluetooth addresses; one address cannot be split into sides |

## Protocol Details

**Service UUID:** `f6380280-6d90-442c-8feb-3aec76948f06`
**Write Characteristic:** `3d91d13b-2310-43d1-b991-9e915b047653` (bed control, write/read/notify)
**Notify Characteristics:** hello, authentication and bed control
**Format:** Framed JSON with a two-byte little-endian header

| Role | UUID |
|------|------|
| Preferred service | `f6380280-6d90-442c-8feb-3aec76948f06` |
| Fallback service, manual verification only | `0000180a-0000-1000-8000-00805f9b34fb` |
| Hello, read/notify | `4bc4783d-64a3-45b0-9a4a-06cb7713e32b` |
| Authentication, write/read/notify | `a5a25fb5-500f-436b-8d36-447bc5f30a29` |
| Bed control, write/read/notify | `3d91d13b-2310-43d1-b991-9e915b047653` |
| Optional unframed firmware revision | `00002a26-0000-1000-8000-00805f9b34fb` |

### Packet Format

- Frames use a two-byte little-endian header: nine length bits, five sequence
  bits, first `0x8000` and last `0x4000`. Outgoing sequence is zero.
- HA uses a payload ceiling of `min(500, negotiated MTU - 5)`, further bounded
  by the characteristic's no-response write limit.
- Replies reassemble per channel and can continue by reading the same
  characteristic.

### Transactions

- Transactions are serialized and replies bounded to 60 seconds.
- Every awaited exchange validates JSON before acknowledgement, including
  identification's final light-off cleanup.
- Cancelled, malformed or timed-out exchanges invalidate the session, attempt
  cleanup and disconnect before reuse, since there is no reply request ID.
- Empty JSON objects cannot acknowledge a command or establish a session. Valid
  nonempty replies without snapshots retain the applicable partial-state rules.
- Climate timer and curve metadata publish only after a valid acknowledgement.
- Continuation tasks register before execution, including with HA's eager task
  scheduling.

## Select the processor

Choose **Tempur Sleeptracker-AI (ProSmart, ActiveBreeze)** for
TEMPUR-Ergo ProSmart Air / ActiveBreeze beds operated with that app. It provides
the app's TV and Anti-Snore presets, ActiveBreeze climate and premium massage
controls. Adjustable Lite was a compatibility selection for the reported bed;
its Tempur-specific massage and preset workarounds are removed.

- Select the Sleeptracker processor's own Bluetooth address. The app
  uses framed JSON there, while the reported KSSF05C / MC232SC entries expose
  UART. Add the verified processor as a separate entry. Do not change those
  UART addresses to this profile solely because they belong to the same bed.
- A Bluetooth name does not identify the app protocol or a physical half.
- Automatic discovery requires the unique preferred service. For manual setup,
  select the processor's actual Bluetooth address and this app's bed type.
- The standard Device Information service alone does not identify a bed.
- Verification requires the hello and control characteristics inside the
  selected service, including for the fallback service route. Authenticated
  sessions additionally require the authentication characteristic.
- The first present supported service wins. Missing characteristics there cause
  verification to fail; the controller does not search a second service to make
  an incomplete path appear valid. It never writes JSON to a UART
  characteristic.

## App layout and sides

| Layout | App ID | Axes offered | Presets | Massage and climate |
|--------|--------|--------------|---------|---------------------|
| Ergo / Slim | 17 / 22 | Back, legs, lumbar | Flat, Zero G, Anti-Snore, favorite 1 | Pattern massage |
| Ergo Smart / Slim Smart | 18 / 23 | Back, legs, lumbar | Add TV and favorite 2 | Pattern and head/foot step |
| Ergo ProSmart / ProSmart Air / Slim ProSmart | 19 / 24 | Back, legs, lumbar | Add TV and favorite 2 | Add 28/40 Hz, wave, wind-down and local animation |
| ActiveBreeze large / small | 20 / 21 | Back, legs, lumbar | Add TV and favorite 2 | Premium massage plus left/right climate |
| Generic app layout | Default | Back and legs | Flat, Zero G, Anti-Snore, TV, favorite 1 | Pattern and head/foot step |

- These are app controls, not a measurement of physical motor count. Wire
  `head` is exposed as HA **Back**, and wire `foot` as **Legs**.
- The generic layout has no lumbar position sensor. The processor does not
  report bed height.
- Raw motor and massager bitfields are diagnostic metadata. They never create
  additional axes.
- Select the persisted app layout explicitly. Hello names `SLIM_GOOD`,
  `SLIM_BETTER` and `SLIM_BEST` alias 17, 18 and 19 in the app, while saved Slim
  layouts use 22, 23 and 24. A hello alias does not overwrite the selected
  layout.

Setup also records these settings, independently for each physical processor:

| Setting | Meaning |
|---------|---------|
| Processor unit number | The signed integer the app sends as `position.side`. Examples 0, 1 and 2 do not prove physical left/right/all mapping. Use the recorded app value. |
| Status snapshot side | App `Sensor` ordinal: 0 left, 1 right, 2 entire bed, 3 other. This selects a two-snapshot massage pattern; it does not change the command unit number. |
| Restricted session | Explicit app route without authentication; commands use unit 0. It is never an automatic authentication fallback. |
| Processor type | Raw app type, 0 if unknown. Values 5, 6 and 7 disable preset saving. |
| Foundation size | App metadata such as Queen or SplitKing. It does not infer a command-side mapping. |

- Two separate addresses can use HA's ordinary Left/Right children and service
  targeting.
- One-address pairing is unavailable because the app does not show how
  unit numbers map to physical halves.
- ActiveBreeze `fan_side` selects left/right fan fields inside a processor; it
  is independent of HA's paired device `side` target.

## Commands

Control requests are JSON written to the bed-control characteristic. Each
request is wrapped in an envelope, `{"wsCommand": <operation>, "authToken":
<token>, "request": {...}}`, where `<unit>` is the configured processor unit
number. The token is omitted when there is none.

### Motor Control

| Command | `wsCommand` | `request` | Description |
|---------|-------------|-----------|-------------|
| Move up / down | `motor-command` | `{"movement": {"position": {"side": <unit>, "location": "head"\|"foot"\|"lumbar"}, "action": "up"\|"down", "ticks": 4, "waitForResponse": false}}` | One increment per reply |
| Axis stop | `motor-command` | `{"movement": {"position": {"side": <unit>, "location": <axis>}, "action": "stop"}}` | Release cleanup for that axis |
| Stop All | `motor-command` | `{"stop": {"action": "all", "position": {"side": <unit>}}}` | All features; also stops the local motor/massage animation |
| Move to position | `motor-animation` | `{"statement": {"type": "sequence", "statements": [{"type": "command", "command": {"pulseCounts": {"position": {"side": <unit>}, "pulseCountSettings": [{"location": "head"\|"foot", "pulseCount": <count>}]}}, "startDelayMs": 0}]}}` | The local animation's pulse count statement alone; the processor stops the motor at the count |
| Read motor status | `motor-status` | none | Status refresh |

### Presets

| Command | `wsCommand` | `request` | Description |
|---------|-------------|-----------|-------------|
| Recall preset | `motor-command` | `{"preset": {"name": <name>, "position": {"side": <unit>}}}` | `all_flat`, `zero_g`, `anti_snore`, `user_favorite`, `tv_pc`, `favorite_2` |
| Save preset | `motor-control` | `{"savePreset": {"position": {"side": <unit>}, "name": <name>}}` | Not available for `all_flat` |

### Massage

| Command | `wsCommand` | `request` | Description |
|---------|-------------|-----------|-------------|
| Head / foot step | `motor-command` | `{"massage": {"action": "step", "value": 1, "position": {"side": <unit>, "location": "head"\|"foot"}}}` | Supported layouts |
| Pattern step | `motor-command` | `{"massage": {"action": "pattern", "value": 1, "position": {"side": <unit>}}}` | All layouts |
| 28 Hz / 40 Hz | `motor-command` | `{"massage": {"action": "28Hz"\|"40Hz", "value": 1, "position": {"side": <unit>}}}` | Premium layouts |
| Massage off | `motor-command` | `{"stop": {"action": "massage", "position": {"side": <unit>}}}` | Stops both massage zones |
| Wind-down | `motor-command` | `{"windDown": {"position": {"side": <unit>}, "mode": 1\|2}}` | Premium layouts |
| Sound massage (SoundScape) | `motor-command` | `{"speakerSync": {"action": "on"\|"off", "position": {"side": <unit>}}}` | Premium layouts |
| Wave | `motor-animation` | `{"statement": {"type": "sequence", "statements": [...]}}` | See [Wave and local animation](#wave-and-local-animation) |

### Lights

| Command | Payload | Description |
|---------|---------|-------------|
| Safety light toggle | `motor-command`, `{"safetyLight": {"action": "toggle", "position": {"side": <unit>}}}` | Normal session |
| Restricted toggle / off | `{"command": "light", "params": {"operation": "toggle"\|"off"}}` (no envelope) | Restricted session |
| Split identification | `{"side" : 1, "command" : "light", "params" : {"operation":"toggle"} }` (or `"off"`) | Literal unit-1 request |

### ActiveBreeze climate

| Command | `wsCommand` | `request` |
|---------|-------------|-----------|
| Fan control | `motor-command` | `{"fanControl": {"position": {"side": 0}, "<fan>IsConstant": <bool>, "<fan>IsHeating": <bool>, "<fan>Level": 0-3, "<fan>Timer": 3600\|36000}}` |

`<fan>` is `left`, `right`, or both. Heat uses the 3600-second timer and
cooling the 36000-second timer.

### Wave and local animation

- **Wave:** a `motor-animation` sequence with two statements: a massage
  `pulse` at `startDelayMs` 0 (location `ignore_this`, strength value 4/5/3/2/1
  for 28/40/52/68/88 Hz, duration minutes × 600), then a massage `frequency`
  command with the chosen Hz at `startDelayMs` 500.
- **Local animation:** the app's video sequence, a `motor-animation` sequence
  of twelve statements with these `startDelayMs` values: `all_flat` preset
  (0), pulse counts head 4000 / foot 5000 (11000), `speakerSync` off (15000),
  `speakerSync` on (0), massage toggle (0), `speakerSync` off (13000),
  `speakerSync` off (20000), `speakerSync` on (0), massage toggle (0),
  `speakerSync` off (38000), pulse counts head 6000 (7000), `all_flat` preset
  (34000). Each `speakerSync` statement is
  `{"speakerSync": {"position": {"side": <unit>}, "action": "on"|"off"}}`.

### Authentication

`{"type" : "authenticate", "password" : "<base64 bcrypt hash>", "clientId" : "sleeptracker-android-tsi"}`
written to the authentication characteristic. See
[Session and privacy](#session-and-privacy) for the hash input.

## Controls and state

### Movement

- Movement repeats an increment only after its reply, using `ticks: 4` and
  `waitForResponse: false`. There is no invented refresh delay.
- HA bounds the hold using its pulse/timed movement budget and always attempts
  the corresponding axis stop in `finally`, with a fresh cancellation event.
  Increments start only within the budget.
- The last one may await its reply for one more budget, so the stop is
  acknowledged on the same session. Abandoning that reply would leave the
  session ambiguous and force a disconnect after every hold, which issue #693
  reported during lumbar commands.
- A reply missing past that bound still sends a blind stop and closes the
  session. Transport loss can prevent delivery; a sent stop is not proof of a
  physical stop.
- Movement's local hold deadline ends a normal hold after the last increment's
  reply; an earlier ATT or reply timeout propagates after fresh axis cleanup and
  session closure.

### Position targets

- **Back position** and **Legs position** set a target from 0 to 20000 pulses
  on the ProSmart, Slim ProSmart and ActiveBreeze layouts, the ones whose app
  sends pulse counts. Each shows the last reported count.
- The app sends pulse counts only inside its local animation. An ActiveBreeze
  small STS-60 owner confirmed free targets for back and legs in
  [issue #1668](https://github.com/kristofferR/ha-adjustable-bed/issues/1668):
  the motor ends exactly on the count, a fully raised base reported about
  13900 back and 13400 legs pulses, and a higher target stops at the motor's
  own limit. Lumbar targets are untested, so lumbar has no target.
- The processor reports positions only when asked. After the target, Home
  Assistant reads motor status every 2 seconds until the count reaches the
  target or stops changing, for at most 2 minutes.
- A command sent during a target move ends the move and is itself ignored.
  A new target therefore waits for the running one. Stop and other controls
  end the move with Stop All first, so their own command still runs.

### Presets and memory

- Preset buttons recall the app names. Memory slots 1 and 2 mean
  `user_favorite` and `favorite_2` where available.
- Save Zero G, Anti-Snore and TV buttons plus `sleeptracker_preset` expose the
  supported save builders. Flat cannot be saved.
- The existing generic memory actions also work within the selected capacity.

### Massage

- All layouts have pattern massage and local safety-light toggle. Supported
  layouts add head/foot massage steps.
- Premium layouts also add **Head/Foot massage strength** (Off, 1, 2, 3) and
  **Massage pattern** (Off, Wave Form One, Two, Three) selects. The app has no
  direct setter for either: it steps, and draws reported strengths 4/6/8 as one
  to three bars and patterns 1–3 as One to Three, and any other reported value
  as off.
- A select sends one step per reply until the processor reports the chosen
  value, at most three steps. It refuses until the processor has reported a
  value, for example when status replies carry two snapshots and therefore no
  strengths.
- **Massage pattern: Off** instead sends the selected processor unit's
  massage-stop command once, stopping both massage zones without cycling through
  other patterns. It works without a reported starting pattern; displayed state
  still comes from the reply.
- Head/foot strength Off continues stepping only that zone, since no separate
  zone-stop command exists in the app.
- Premium layouts add **28 Hz**, **40 Hz**, wave frequency/duration selectors,
  wind-down 1/2 and local motor/massage animation.
- Wave choices are 28, 40, 52, 68 and 88 Hz, with 5–105 minutes in steps of
  five. The wire duration is minutes times 600; its physical tick unit remains
  unverified.
- Wind-down uses modes 1 and 2; the app shows 16- and 10-minute countdowns,
  without sending those countdown lengths as parameters.
- Use massage off to stop wave or wind-down, and Stop all to stop the local
  motor/massage animation.
- Premium layouts add the **Sound massage** switch, the app's SoundScape mode:
  the base's vibroacoustic massage follows the audio it plays, which the phone
  streams to the base's own Bluetooth speaker. The switch sends `speakerSync`
  on or off and shows the processor's reported `speakerSync`.
- The local animation is the app's video sequence: its six motor and massage
  statements and its six SoundScape mode switches, in order and with their
  delays. The video's audio itself plays from the phone.

### Wind-down state

Premium layouts expose **Wind-down running (reported)** from the first parsed
status snapshot, independent of the configured snapshot side.

- A numeric mode truncates toward zero and is running when the converted integer
  is nonzero; missing or invalid mode values on a present snapshot mean idle.
- Missing/empty snapshots retain the previous state. The sensor is unknown
  before observation; disconnect keeps the last reported value.
- Later ordinary scalar entries do not invalidate this independent
  first-snapshot consumer or close its session. If those entries cannot be
  interpreted by the remote/climate consumer, its last safe values remain
  unchanged.
- Malformed consumed fields and nested-array shapes still fail validation,
  including values that a later duplicate JSON key overwrites.
- Only the reply envelope's `details.body.snapshots` is consumed.
- There is no device countdown readback or new BLE polling interval: the app's
  local countdown recheck uses cloud transport and is excluded.

### ActiveBreeze climate

- ActiveBreeze adds left/right **Off / Cool / Heat**, levels **0–3** and
  **Constant / Curve** controls.
- The app's builder accepts levels 0–3; the stock app's heat UI chooses off or
  level 3.
- Constant applies to cooling levels 1–3 only. Heat and off always send
  constant `false`, as the app's heat and off actions do.
- Every heat command carries a **3600-second timer** and every cooling command
  **36000 seconds**, including level 0. Timers are fixed wire values, not
  adjustable countdowns.
- Last commanded timer sensors and curve selections describe acknowledged
  commands, since the status parser has no timer or curve readback.

### Lighting

- Lighting uses the app-specific toggle button and reported-state sensor; an
  assumed-state light and duplicate generic toggle button are not exposed.
- Identify split light sends the app's literal unit-1 light request at 1500 ms,
  bounded to four cycles by HA, and sends explicit light off during cleanup.
- Restricted sessions also expose response-driven local light identification
  (four alternating toggle/off requests) and explicit local light off.
- Neither identification route proves physical left/right mapping.

### Entities, actions and the card

- Controls removed by a layout, processor type or restricted-session change,
  including timer and wind-down state sensors, are retired from the entity
  registry for the affected physical bed.
- The five [typed actions](../SERVICES.md#sleeptracker-smart-bed) expose
  presets, climate, wave, massage and relaxation for automations.
- The dashboard card uses its existing lighting, massage, climate and utility
  sections.

## State

### Motor positions and wireless sync

On the device page, enable **Back motor position**, **Legs motor position**,
**Lumbar motor position** (where available) and **Wireless sync** under
diagnostics. These read-only sensors are disabled by default. Layouts with
[position targets](#position-targets) show back and legs through their
**Back position** and **Legs position** controls instead of sensors.

A single status snapshot can report `motor.pulseCount` under `head`, `foot`
and `lumbar`, plus a separate `wirelessSync` flag. The processor supplies no
calibration for degrees or percentages, so Home Assistant shows pulses.
Each sensor stays unknown until its first reading. Zero pulses and sync off
are valid readings. Missing fields and two-snapshot replies leave these
readings unchanged.

Home Assistant reads motor status on connection, when you refresh and while
a position target runs. Command replies can also update the readings. The
processor does not report positions by itself during or after a move, not
even after a remote press
([issue #1668](https://github.com/kristofferR/ha-adjustable-bed/issues/1668)).

### Other reported state

- One snapshot reports pattern, raw head/foot massage strength and safety light.
  Two snapshots report only the selected ordinal's pattern.
- A reply updates only the fields it carries: the app draws zeros for a reply
  without snapshots, an unmatched ordinal, or a split reply's strengths and
  light, but those are display defaults, not reports. HA keeps the last reported
  value instead, so command replies without snapshots do not show pattern 0 or
  unknown selects.
- Within a consumed snapshot, a missing field still takes the app's default.
- Climate updates only from a single snapshot's nested fan object, clamps levels
  to 0–3 and retains absent fields.
- Disconnect clears authentication but keeps the last reported state, because
  the processor drops the link shortly after each command; the next connection's
  status replaces it.
- Local wave preferences are shared by offline and connected controllers and
  saved per physical address and app layout. Reconnecting or restarting Home
  Assistant retains the selected frequency and duration, without restoring
  remote state.

## Session and privacy

HA subscribes hello, authentication and control, reads hello, authenticates
using bcrypt `$2a$`, cost 10, a fresh salt and the processor's own MAC text plus
hello challenge, then reads motor status.

- The MAC text is the hello's `macAddress`, uppercased with its separators kept,
  because the app hashes that text rather than the colon form of the Bluetooth
  address. The configured address is used only when the hello omits it;
  diagnostics report `auth_identifier_source`.
- As in the app, a login reply without a token does not end setup by itself.
  Status is requested without a token, and the processor's refusal text is
  reported as the startup error.
- Tokens stay in memory and are cleared on disconnect.
- Raw hello/auth/control reads, notifications and command traces are redacted,
  including raw-address support captures. Debug logs name each control reply's
  snapshot sides and field names, never their values.
- HA owns adapters, standard notification descriptors, connection parameters and
  bond lifecycle. The integration does not remove a host bond automatically,
  force pairing, impose the app's RSSI thresholds or block commands on app
  firmware UI gates.
- Reported model mismatch and numeric firmware thresholds remain diagnostic
  information.
- Untrusted strings are JSON-escaped; the app's unsafe formatter and truncation
  behavior are not reproduced.

## Notes

### Product boundary and deferred hardware validation

Wi-Fi/AP/SSID/password provisioning, network configuration and reboot,
HTTP/WebSocket/cloud/account/sleep/alarm infrastructure, DFU/firmware updates,
help/media playback on the phone and synchronization controls are excluded.
The audio the phone streams to the base is the phone's; SoundScape mode and its
reported state are bed controls (see Massage).
Dead enum mappings and unused UUID/read paths are excluded too.

Owners can help confirm the selected processor address,
negotiated transport and framing, unit/snapshot physical mapping, climate
heat/cool levels and timer expiry, massage frequencies/durations, local sequence
effects and stop delivery under release, cancel, timeout and disconnect. Captures
must redact challenges and tokens. 

### Analysis provenance

Based on Sleeptracker 3.6.2 (`com.fullpower.applications.horizon`). An
ActiveBreeze STS-60 user has confirmed setup, strength/climate readback, Wave
Form One and lumbar movement in
[issue #693](https://github.com/kristofferR/ha-adjustable-bed/issues/693).
An ActiveBreeze small STS-60 snapshot shows motor pulse counts and wireless
sync in [issue #1668](https://github.com/kristofferR/ha-adjustable-bed/issues/1668),
where the same owner also confirmed back and legs position targets.
