# Reverie

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed), Vitaliy and [Richard Hopton](https://github.com/richardhopton/smartbed-mqtt)

## Known Models

- Reverie 9T / 8Q / 7S and other Reverie adjustable bases.
- Serta Motion Signature and America's Sleep Specialists beds with one Bluetooth
  receiver or a split King pair.
- Protocol 110 beds ask for your model in setup, with the app's 44 choices: 3E, 5D, 7S, 8Q, 3E Low Pro, 3ET, 3EW, 3EM, 3EMT, 4M,
  4M Low Pro, 4MM, 6S, 7T, 7HT, 8X, 8T, 9T, STK, O300, O300T, O350LP, O400,
  R350LP, R400, R450, Harmoniq Upgrade, R450HT, R550, R510L, R550L, R650,
  Skye 300, Skye 500, Skye 800, Oasis 2.0, Purple Power Base, Other, R310,
  R310LP, R310T, R310TLP, R410, and R410LP. Pick `Other` if yours is not listed.
  O450 and Base are not offered, as in the app.
- Purple Power Base and the 34 other bases of Purple's iPhone app. Choose
  [Purple Powerbase](#purple-powerbase) if that is your app.

## Apps

| Analyzed | App | Package ID |
| --- | --- | --- |
| ✅ | [Reverie Remote 1.2](#reverie-remote-12) | `com.reverie.Reverie_Remote` |
| ✅ | [Reverie Nightstand](https://play.google.com/store/apps/details?id=com.reverie.reverie) 3.3.3.8 | `com.reverie.reverie` |
| ✅ | [Mattress1st Remote 1.3 (3)](#mattress1st-remote) | `com.reverie.Mattress1st_Remote` |
| ✅ | [Serta Motion Signature Remote 1.8 (9)](#serta-motion-signature) | `com.reverie.Serta_Remote` |
| ✅ | [America's Sleep Specialists 1.3 (3)](#serta-motion-signature) | `com.reverie.AmericasSleepSpecialists` |
| ✅ | [Skye Nightstand 1.19 (1)](#skye-nightstand) for iPhone | `com.skye.Reverie` |
| ✅ | [Purple Powerbase](https://apps.apple.com/app/id1509509016) 2.26 (1) for iPhone, shown as **Purple** ([profile](#purple-powerbase)) | `com.purpleV2.Reverie` |

## Features

| Feature | Reverie app (Protocol 108) | Protocol 110 / STK | Pairlink |
| --- | --- | --- | --- |
| Motor Control | ✅ (head/back, foot/legs) | ✅ (head, foot; lumbar, pillow or tilt by model) | ✅ (back, legs; lumbar on R510L) |
| Position Feedback | ✅ (0–100%) | ✅ (0–100%, per side) | ✅ (from the connected bed) |
| Memory Presets | ✅ (recall/save 1–4, by model) | ✅ (recall/save 1–4, by model) | ✅ (recall 1–4; no save) |
| Massage | ✅ (head/foot 0–10, wave pattern) | ✅ (head/foot 0–10, wave pattern, by model) | ✅ (head/foot 0–10, mode/rhythm, timer) |
| Wave Massage | ✅ | ✅ (per side on STK) | See mode/rhythm controls |
| Under-bed Lights | ✅ (toggle, by model) | ✅ (on/off; brightness/RGB where the control box has it) | ✅ (on/off, level, RGB) |
| Zero-G / Anti-Snore / Flat | ✅ (by model) | ✅ (by model) | ✅ |
| Routines and diagnostics | ✅ (per bed) | ✅ (per bed, by model) | ✅ |
| Home Assistant joins the Pairlink network | ❌ | ❌ | ✅ (chosen in setup; needs a Linux Bluetooth adapter on the Home Assistant host and a paired, connected bed; see [Local peripheral role](#local-peripheral-role)) |
| Hold until release | ✅ ([renewable](../SERVICES.md#renewable-holds), latched: up to 10 s, then STOP) | ✅ ([renewable](../SERVICES.md#renewable-holds), latched: up to 10 s, then STOP) | ❌ |

These features are not yet tested on hardware. Which ones you get depends on
the model you pick in setup. See the [Reverie Remote 1.2](#reverie-remote-12)
and [Serta Motion Signature](#serta-motion-signature) profiles for their
controls. Neither remote reports positions. [Purple Powerbase](#purple-powerbase)
runs on both the 108 and 110 modules and adds alarms the bed stores itself.

## Protocol Details

| Route | Service UUID | Write / control | Notify |
| --- | --- | --- | --- |
| Protocol 108 | `1b1d9641-b942-4da8-89cc-98e6a58fbd93` | `6af87926-dc79-412e-a3e0-5f85c2d55de2` | Same characteristic |
| Protocol 110 / STK | `db801000-f324-29c3-38d1-85c0c2e86885` | Separate characteristics in the command table | Per-characteristic feedback |
| Pairlink | Primary / low-power profiles in [Pairlink central route](#pairlink-central-route) | Target-bound framed payload | Central notification or verified local `WriteValue` |

### Packet Format

| Route | Format |
| --- | --- |
| Protocol 108 | `55 payload checksum`; checksum is `55 XOR all payload bytes` |
| Protocol 110 | Characteristic-specific values; STK side-prefixed routes remain separate |
| Pairlink | Type `03`, destination[4], channel, own virtual address[4], four-byte payload blocks; encrypted native frame uses type `06` |

### Write Mode

| Route | GATT write mode |
| --- | --- |
| Reverie app (Protocol 108), Protocol 110 / STK | Write with response |
| Reverie Remote 1.2, Serta Motion Signature 1.8 and America's Sleep Specialists 1.3 | Without response when advertised, otherwise with response |
| Pairlink central | Write without response; the exact target session determines fragmentation |
| Pairlink local | Verified peer `AcquireNotify` socket, separate from central GATT writes |

## Detection / Setup

### Setup and model selection

The integration discovers Protocol 108 from its GATT service and Protocol 110
from the Nightstand service.

For Protocol 108 or 110, choose the **Reverie Nightstand and Reverie apps**
entry in the app or brand list. The advertised service selects the route.

| Advertised service | Route |
|---|---|
| Nightstand `db801000-f324-29c3-38d1-85c0c2e86885` | Protocol 110 (`reverie_nightstand`) |
| `1b1d9641-b942-4da8-89cc-98e6a58fbd93` | Protocol 108 (`reverie`) |

When Home Assistant has seen the advertisement, setup confirms the route from
it without asking. Otherwise it asks whether you use the **Reverie Nightstand
app** or the **Reverie app**, and a detected
route stays one answer away. Either route then asks the model the app shows,
with the app's explicit **Other** fallback as the default (nothing the bed
advertises identifies the model, so there is no automatic choice), and
whether to read the bed's position. **Reconfigure** lists both receivers under
their own names, so an entry on the wrong one can move without being removed;
a working entry needs no change. Pairlink (R510L / Harmoniq) keeps its own row
and setup.

The selected profile controls which movement, position, massage, memory,
preset, lumbar, pillow and tilt entities are created. Every model moves the back
and legs and goes flat. The simplest ones (3E, 3E Low Pro, 3EW, 3EM, O300,
O350LP, R310 and R310LP) have only that and the light, without position
sliders, other presets, memories or massage. The app gives a third motor
one of three names: Lumbar on 8T, 9T, R510L and R550L, Pillow on 7HT, R450HT and
Skye 800, and Tilt on R650. All three use the same commands. The Pillow and Lumbar
position is 0–100%. Tilt is −100 to 100, where 0 is level, and has its own number.

## Commands

### Mattress1st Remote

**App:** Mattress1st Remote 1.3 (3), `com.reverie.Mattress1st_Remote`

**Status:** Not yet tested

#### Setup

Detection requires a manual app choice. Search all apps for **Mattress1st Remote app**. Use a Bluetooth address
that you already control with this exact app. Enter that address again when
setup asks which receiver the app controls. Close the phone app before Home
Assistant checks the connection. **Reconfigure** offers the same app choice
and receiver check.

For a split King or California King with two Bluetooth receivers, set up and
verify each address separately, then use **Combine two beds**. The combined
controls send the same Mattress1st command to both receivers.

Select a compatible ESPHome Bluetooth proxy that forwards raw advertisements.
The connecting scanner must have a recent connectable packet carrying the
complete, case-sensitive name `Reverie`. The current Home Assistant native
Bleak scanner does not expose those raw packets. Home Assistant checks the
live service and writable characteristic without sending any bed commands.
Each new connection checks them again. A proxy that caches GATT services
must be able to refresh the cache and reconnect through the same proxy.

Home Assistant can choose a different scanner even when a preferred proxy
is set. Setup reports the scanner and backend it actually chose when that
happens. Free a Bluetooth connection slot on the qualified proxy, move it
closer to the bed, or make it the only scanner that can reach the bed, then
retry.

#### Controls

Back and leg movement, Zero gravity, and relative head and foot massage
require an ESPHome connection whose control characteristic supports writes
without response. Setup reports when these controls are unavailable. Use the
bed’s remote for them on a response-only connection. Stop works on both, so
it can end a preset or lift target there too.

The head and foot lift target sliders use the app's 0–100 scale. Each slider
shows the last target sent for that side. The receiver has no position feedback.

Flat, Anti-snore, the four memory recalls, confirmed memory saves, Stop
massage, and the under-bed light toggle use command sequences that require no
release in the app. Full massage and waves 1 and 2 are available while the
connection supports writes with response. Head and foot massage levels can
also be set independently from 1 to 10. Under-bed light brightness uses the
app's 0–10 scale, including a nonzero minimum. Set the light timer in minutes.
Off disables the timer, and 1093 minutes sends the receiver's maximum of
65,535 seconds.

<!-- generated:reverie-mattress1st -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID |
|---|---|
| Service | `1b1d9641-b942-4da8-89cc-98e6a58fbd93` |
| Control | `6af87926-dc79-412e-a3e0-5f85c2d55de2` |

| Command | Frames in order |
|---|---|
| Back up | `55 01 54` |
| Back down | `55 03 56` |
| Legs up | `55 02 57` |
| Legs down | `55 04 51` |
| Lift release / Stop | `55 FF AA` |
| Head lift target, 25 | `55 51 19 1D` |
| Foot lift target, 10 | `55 52 0A 0D` |
| Flat | `55 05 50` |
| Zero gravity | `55 15 40` |
| Anti-snore | `55 16 43` |
| Recall memory 1 | `55 11 44` |
| Save memory 1 | `55 21 74` |
| Recall memory 2 | `55 12 47` |
| Save memory 2 | `55 22 77` |
| Recall memory 3 | `55 13 46` |
| Save memory 3 | `55 23 76` |
| Recall memory 4 | `55 14 41` |
| Save memory 4 | `55 24 71` |
| Massage head up | `55 31 64` → `55 00 55` |
| Massage foot up | `55 32 67` → `55 00 55` |
| Massage head down | `55 33 66` → `55 00 55` |
| Massage foot down | `55 34 61` → `55 00 55` |
| Stop massage | `55 35 60` |
| Head massage level, 5 | `55 53 05 03` |
| Foot massage level, 5 | `55 54 05 04` |
| Full massage | `55 54 0A 0B` → `55 53 0A 0C` |
| Massage wave 1 | `55 35 60` → `55 41 14` |
| Massage wave 2 | `55 35 60` → `55 42 17` |
| Toggle under-bed light | `55 55` |
| Light brightness, level 5 | `55 5A 0A EB` |
| Light timeout, 5 minutes | `55 5F 01 2C` |
| Disable light timeout | `55 5F 00 00` |
<!-- /generated -->

#### Timing

Home Assistant sends one direction frame for a tap or renewable hold, then
sends lift release on the same connection. A tap has a 100 ms command window
and a renewable hold has a 10 s ceiling. These are Home Assistant limits.
Flat, Zero gravity and Anti-snore send one frame, and the bed runs until it is
there or gets a Stop. Relative massage taps end with their own release.

For actions with a release, Home Assistant submits both frames without
response through the same ESPHome connection. This avoids waiting for a
response before the release. The host can verify submission to the proxy.
Receiver delivery, movement duration, and the physical effects remain
unverified.

For other actions, Home Assistant uses writes with response when available.
Full massage sends foot then head. Each wave sends Stop massage first.
Both wait for the first write to finish on the same connection. An ambiguous
response blocks subsequent response writes on that link. Stop goes out
without response where the connection allows it and with response otherwise,
after the write before it. Where it goes out without response, it reports an
unconfirmed result while a response write is outstanding. An ambiguous response
also blocks Stop on a response-only connection until Home Assistant reconnects;
use the bed’s remote then. If the direction route drops, the motor covers keep
only Stop available while a lift or preset is active or lift release is
unresolved. Stop checks the original connection or uses its successful
lift release. If neither can settle the Stop, Home Assistant reports it as
unconfirmed. A newly qualified connection can accept a new lift command.
Its successful release clears the unresolved Stop state.

Brightness reapplies the timeout after the level when Home Assistant has
already set a timeout on the current connection. After reconnecting, the timer
shows an unknown value until chosen again.

#### Notifications

The profile makes no subscriptions and has no position, massage or nightlight
feedback.

#### Evidence

Based on Mattress1st Remote 1.3 (3).

### Reverie Remote 1.2

**App:** Reverie Remote 1.2 (3), `com.reverie.Reverie_Remote`.

**Status:** Not yet tested

#### Setup

Select **Reverie Remote app** after choosing the Bluetooth receiver. A device
named exactly `Reverie` can suggest the app. The profile checks the Protocol
108 service and writer before admitting controls. If you use the app's
**All Other Beds** mode, add one receiver. For **King/Cal King**, add the two
receivers separately and combine their devices in Home Assistant. Both
receivers support the same commands.

#### Controls

The direction covers and fixed presets use Protocol 108. Flat, Zero gravity
and direction controls release with the lift STOP. Anti-snore and the four
memory recalls send a single command. Saving a memory requires confirmation
and writes only the selected slot.

Head and foot massage support levels, step buttons, full body massage and
two wave patterns. A held massage adjustment sends one step and its release.
Nightlight has a toggle, brightness level and timeout.
The brightness action reapplies a timer that was explicitly set on the live
link. A receiver's unknown timer remains as it was.

Back and foot position targets are raw percentages. The companion app uses
them from its phone alarm. Home Assistant exposes the bed commands as target
controls, along with **Flatten and stop massage** for the app's auto-off
sequence. Schedule any of these controls with Home Assistant automations.

<!-- generated:reverie-remote-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Example frame |
|---|---|
| Back up | `55 01 54` |
| Back down | `55 03 56` |
| Legs up | `55 02 57` |
| Legs down | `55 04 51` |
| Flat | `55 05 50` |
| Zero gravity | `55 15 40` |
| Massage head up | `55 31 64` |
| Massage head down | `55 33 66` |
| Massage foot up | `55 32 67` |
| Massage foot down | `55 34 61` |
| Release massage adjustment | `55 00 55` |
| Wave 1 after massage stop | `55 41 14` |
| Wave 2 after massage stop | `55 42 17` |
| Nightlight toggle | `55 55` |
| Nightlight brightness, level 5 | `55 5A 0A EB` |
| Nightlight timeout, 5 minutes | `55 5F 01 2C` |
| Disable light timeout | `55 5F 00 00` |
<!-- /generated -->

#### Timing

A direction, Flat or Zero gravity hold sends one press frame. The matching
release goes to the same link when a hold ends or expires, or when Stop cancels
the action. The recorded app has no live movement refresh loop. An ordinary press
of Flat or Zero gravity sends the frame without a release: the bed runs until it
is there or gets a Stop, as after the app's own auto-off.

<!-- generated:reverie-remote-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Home Assistant timing | Duration |
|---|---|
| Tap | 250 ms |
| Hold ceiling | 10 s |
<!-- /generated -->

#### Notifications

The app only logs incoming values. The controls expose commanded values and
connection status.

#### Evidence

Based on the Normal and King/Cal King layouts in Reverie Remote 1.2.

### Serta Motion Signature

**App:** Serta Motion Signature Remote 1.8 (9), `com.reverie.Serta_Remote`, and
America's Sleep Specialists 1.3 (3), `com.reverie.AmericasSleepSpecialists`,
which the phone shows as **America's Sleep Specialist Remote**. They are the
same app under two brands and share one setup choice.

**Status:** Not yet tested

#### Setup

Choose **Serta Motion Signature Remote and America's Sleep Specialists apps**.
Several other apps share the exact Bluetooth name `Reverie` and the Protocol
108 service. You can also enter an address directly. The connection needs the
writable Protocol 108 characteristic in that service. Setup sends no control
commands and needs no PIN.

For **Normal**, add the one receiver you use. For **King**, add each receiver
separately and combine the two entries. You can use just one half on its own.
To control both halves together, both receivers must be connected at the
same time. The combined bed sends the same commands to both addresses.
If only one connection is possible, select a side. Home Assistant chooses
the receiver without adding a side byte to the command.

#### Controls

- Move the back and legs, or use Flat, Zero gravity, Anti-snore and four
  memories. Recall acts on the selected slot once. Each save needs confirmation
  and changes only that slot.
- Set a back or foot target from 0 to 100 on the app's scale. These numbers
  show your last request. The app gives no angle or percentage conversion.
- Adjust head and foot massage by one step or choose levels 1 to 10. Full body
  sets the foot first, then the head. Both wave patterns stop massage before
  starting the selected wave.
- Toggle the nightlight, set its brightness from 0 to 10 and choose a timer.
  Level 0 is the lowest brightness. Each brightness change also sends the
  current timer, initially Off. Choose **5 min** for the app's initial picker
  value. The last minute option sends the maximum timeout. Brightness and
  timeout use a big-endian word in place of the usual XOR checksum.

<!-- generated:serta-motion-signature -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Frames in order |
|---|---|
| Back up | `55 01 54` → `55 FF AA` |
| Back down | `55 03 56` → `55 FF AA` |
| Legs up | `55 02 57` → `55 FF AA` |
| Legs down | `55 04 51` → `55 FF AA` |
| Flat | `55 05 50` → `55 FF AA` |
| Zero gravity | `55 15 40` → `55 FF AA` |
| Anti-snore | `55 16 43` |
| Recall memory 1 | `55 11 44` |
| Recall memory 2 | `55 12 47` |
| Recall memory 3 | `55 13 46` |
| Recall memory 4 | `55 14 41` |
| Save memory 1 | `55 21 74` |
| Save memory 2 | `55 22 77` |
| Save memory 3 | `55 23 76` |
| Save memory 4 | `55 24 71` |
| Back target 25 | `55 51 19 1D` |
| Foot target 10 | `55 52 0A 0D` |
| Massage head up | `55 31 64` → `55 00 55` |
| Massage head down | `55 33 66` → `55 00 55` |
| Massage foot up | `55 32 67` → `55 00 55` |
| Massage foot down | `55 34 61` → `55 00 55` |
| Head massage level 5 | `55 53 05 03` |
| Foot massage level 5 | `55 54 05 04` |
| Full body massage | `55 54 0A 0B` → `55 53 0A 0C` |
| Stop massage | `55 35 60` |
| Wave 1 | `55 35 60` → `55 41 14` |
| Wave 2 | `55 35 60` → `55 42 17` |
| Nightlight toggle | `55 55` |
| Brightness 5 with timer off | `55 5A 0A EB` → `55 5F 00 00` |
| Light timer, 5 minutes | `55 5F 01 2C` |
| Light timer, 1093 minutes | `55 5F FF FF` |
| Flatten and stop massage | `55 05 50` → `55 35 60` |
<!-- /generated -->

#### Timing

Back and leg movement send one press and a lift release. Flat and Zero gravity do
so when they are held; an ordinary press sends no release, and the bed runs until
it is there or gets a Stop. Massage steps have a separate release. Holds never repeat a press and release
on the original connection. Anti-snore, memory actions and wake-up steps send
no release. Home Assistant sets the tap duration and hold ceiling.

<!-- generated:serta-motion-signature-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Action | Time |
|---|---|
| Lift tap | 250 ms |
| Hold ceiling | 10 s |
| Massage to first lift | 2 s |
| Back to foot lift | 30 s |
| Optional auto-off delay | 0–1439 s |
<!-- /generated -->

#### Notifications

Incoming data is available for diagnostics only. The app uses no position
reports, state decoder, acknowledgement or startup query.

#### Services

Schedule [Serta wake-up](../SERVICES.md#serta_wake_up) in a Home Assistant
automation. It runs only the stages you select. The bed stores no schedule.
The **Flatten and stop massage** button also runs the final step on its own.

#### Evidence

Based on Serta Motion Signature Remote 1.8 (9) and America's Sleep Specialists
1.3 (3), Normal and King layouts.

### Purple Powerbase

**App:** Purple Powerbase 2.26 (1) for iPhone, `com.purpleV2.Reverie`. The
phone shows it as **Purple**. It is not the app for the Purple Smart Base
(Premium and Premium Plus), which is a [Keeson](keeson.md#purple-variant) base.

**Status:** Not yet tested

#### Setup

Search for **Purple Powerbase app** and pick your base from the app's list of
35. **Purple Power Base** comes first. The choice changes the controls Home
Assistant shows; nothing is written to the bed.

A Reverie bed that Home Assistant finds is offered both this app and Reverie's
own when its Bluetooth name is in the table below or unknown. The app connects to
those names only, so a bed with another name is set up as a Reverie one.

The 108 and 110 modules of these bases are the ones Reverie's apps use, and Home
Assistant picks the module from the bed's Bluetooth services when it connects.
The Bluetooth name sets the massage scale:

<!-- generated:purple-powerbase-receivers -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Bluetooth name | Module | Massage byte per level |
|---|---|---|
| `Reverie` | 108, older | 1 |
| `RPLC` | 108 | 1 |
| `RPLC_115` | 108 | 1 |
| `RevPLC` | 110 | 6 |
| `RevPLB` | 110 | 6 |
| `RevCB_A1` | 110 | 4 |
| `RevCB_A2` | 110 | 4 |
| `RevCB_C1` | 110 | 4 |
| `RevCB_C2` | 110 | 4 |
| `RevCB_E1` | 110 | 4 |
| `RevCB_E2` | 110 | 4 |
| `Rev_IOT` | 110 | 4 |
<!-- /generated -->

If you add a bed with another name yourself, a 110 module gets 4 per level. For a split
bed, add each base and combine them.

If your base already works with a Reverie choice, there is no need to change.
This app differs in the massage scale of `RevPLC` and `RevPLB`, the light
command of a 108 module, and the alarms.

#### Controls

<!-- generated:purple-powerbase-bases -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Base | Third motor (110) | Massage | Presets, positions, memories, alarms |
|---|---|---|---|
| 3E, 3E Low Pro, 3EW, 3EM, O300, O350LP | None | No | Flat only |
| 3ET, 3EMT, O300T, R350LP, Skye 300 | None | No | Yes |
| 4M, 4M Low Pro, 4MM, 6S, 7T, 8X, 5D, 7S, 8Q, O400, R400, R450, R550, Skye 500, Oasis 2.0, Purple Power Base | None | Yes | Yes |
| 7HT, R450HT, Skye 800 | Pillow | Yes | Yes |
| 8T, 9T, R550L, Other | Lumbar | Yes | Yes |
| R650 | Tilt | Yes | Yes |
<!-- /generated -->

- Every base has back and legs arrows, Flat and the under-bed light. A 108
  module has no third motor and only a light toggle.
- Positions are the bed's own 0–100. The tilt number runs from −100 to 100,
  where 0 is level.
- Saving a memory needs confirmation and changes only that slot.
- **Full body massage** runs head and foot at level 5. The wave select's Off is
  the app's Stop massage, so it stops the head and foot too.
- A 110 module reports whether the bed runs on mains power or its battery. The
  sensor is disabled by default.
- **Identify bed** is the app's bed test: for two seconds the foot massage runs
  one level higher and the light changes. Massage is off afterwards. The button
  is disabled by default.
- [`reverie_set_comfort`](../SERVICES.md#reverie_set_comfort) moves everything in
  one go and [`reverie_run_routine`](../SERVICES.md#reverie_run_routine) runs
  several settings in turn. Give a value for every motor and massage zone the
  base has.
- The app's massage timer, and its alarms that recall a preset or memory, run on
  the phone. Use a Home Assistant automation for those.

#### Alarms

[`set_alarm`](../SERVICES.md#set_alarm) stores a wake-up in the bed, which then
goes off without Home Assistant. Give `head_position` and `foot_position`, and
optionally `lumbar_position` for the third motor and the massage levels 0–10. It
goes off once, at the next occurrence of the time.

- A 110 module keeps several alarms, chosen with `slot`. `enabled: false` clears
  all of them at once, as the app does, so leave out `slot`.
- A newer 108 module keeps one. There is no command to turn it off; set another
  time instead.
- The older 108 module, named `Reverie`, stores none.

#### Frames

On a 110 module the four characters name the characteristic,
`db80xxxx-f324-29c3-38d1-85c0c2e86885`.

<!-- generated:purple-powerbase-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | 108 module | 110 module |
|---|---|---|
| Back up | `55 01 54` | 1021 `01` |
| Back down | `55 03 56` | 1021 `02` |
| Legs up | `55 02 57` | 1022 `01` |
| Legs down | `55 04 51` | 1022 `02` |
| Lumbar, pillow or tilt up | None | 1020 `01` |
| Lumbar, pillow or tilt down | None | 1020 `02` |
| Stop | `55 FF AA` | 1021 `00`<br>1022 `00`<br>1020 `00` |
| Back to 50 | `55 51 32 36` | 1041 `32` |
| Legs to 50 | `55 52 32 35` | 1042 `32` |
| Lumbar or pillow to 50 | None | 1040 `32` |
| Flat | `55 05 50` | 10D0 `03` |
| Zero gravity | `55 15 40` | 10D0 `01` |
| Anti-snore | `55 16 43` | 10D0 `02` |
| Flat, Tilt base | `55 51 00 04`<br>`55 52 00 07` | 10D0 `00 00 00 24 00 00 00 00 00 00` |
| Zero gravity, Tilt base | `55 51 20 24`<br>`55 52 47 40` | 10D0 `00 20 47 24 00 00 00 00 00 00` |
| Anti-snore, Tilt base | `55 51 0C 08`<br>`55 52 00 07` | 10D0 `00 0C 00 24 00 00 00 00 00 00` |
| Recall memory 1 | `55 11 44` | 10D0 `04` |
| Recall memory 2 | `55 12 47` | 10D0 `05` |
| Recall memory 3 | `55 13 46` | 10D0 `06` |
| Recall memory 4 | `55 14 41` | 10D0 `07` |
| Save memory 1 | `55 21 74` | 10D0 `84` |
| Save memory 2 | `55 22 77` | 10D0 `85` |
| Save memory 3 | `55 23 76` | 10D0 `86` |
| Save memory 4 | `55 24 71` | 10D0 `87` |
| Head massage level 5 | `55 53 05 03` | 1061 `14` or `1E` |
| Foot massage level 5 | `55 54 05 04` | 1060 `14` or `1E` |
| Full body massage | `55 53 05 03`<br>`55 54 05 04` | Head, then foot massage level 5 |
| Wave 1 | `55 41 14` | 1080 `01` |
| Wave 2 | `55 42 17` | 1080 `02` |
| Wave 3 | `55 43 16` | 1080 `03` |
| Wave 4 | `55 44 11` | 1080 `04` |
| Stop massage | `55 35 60` | 1061 `00`<br>1060 `00` |
| Light | `55 5B 0E` (toggle) | 10A0 `64` on, `00` off |
| Comfort setting: 40, 30, 20, massage 3 and 2 | Position and massage frames in turn | 10D0 `00 28 1E 14 0C 08 00 00 00 00` |
| Alarm in 1:02:05, the same setting | `55 80 01 01 01 28 01 02 05 00 FA`<br>`55 80 01 01 00 1E 01 02 13 00 DB`<br>`55 80 01 02 01 03 01 02 1B 00 CC`<br>`55 80 01 02 00 02 01 02 1B 00 CC` | 10D0 `8C 28 1E 14 0C 08 01 02 05 00`<br>10C0 `01 03 0C 00 01 02 05 00` |
| Clear all alarms | None | 10C0 `02` |
<!-- /generated -->

An alarm carries the time left in hours, minutes and seconds. On a 108 module
the seconds of its four frames are spread by the time the moves take.

#### Timing

- A movement is one write and ends with Stop. The app sends Stop only when the
  finger lifts inside the button; Home Assistant always sends it.
- A 110 module gets Stop on all three motors. Its head and foot massage writes
  come 0.3 seconds apart for Full body and Stop massage.
- On a 108 module Home Assistant times a comfort setting as the app does: the
  back first, the legs when the back has arrived, massage after both. A motor
  already in place is left out. Stop, a preset or moving the bed ends the rest. A
  110 module with firmware 1.0 is timed in the same way.
- These timed settings need the link to stay open. A split bed whose Bluetooth
  adapter has room for only one side at a time refuses them before anything
  moves: comfort settings on a 108 module or firmware 1.0, and there also Flat,
  Zero gravity and Anti-snore on a Tilt base. Newer 110 modules take them in one
  write and are not affected.

#### Notifications

A 108 module reports positions and massage levels in nine bytes that start with
`55`. The older one also sends eight bytes without that start. A 110 module
reports positions, massage, light and power on their own characteristics.

#### Evidence

Based on Purple Powerbase 2.26 (1).

### Skye Nightstand

**App:** [Skye Nightstand](https://apps.apple.com/app/id1329792170) 1.19 (1) for iPhone, `com.skye.Reverie`

**Status:** Not yet tested on a bed

#### Setup

Choose **Skye Nightstand app (iPhone)** when Home Assistant offers several apps.
Choose the massage panel that matches yours. The slower panel repeats every
half second and refreshes status after a slider change. The faster one repeats
every quarter second and skips that refresh. Reconfigure changes the panel.

<!-- generated:skye-receivers -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Exact Bluetooth name | Usual receiver | Massage byte per level |
|---|---|---|
| `Reverie` | Older 108 | 1 |
| `RPLC` | 108 | 1 |
| `RPLC_115` | 108 | 1 |
| `RevPLB` | 110 | 6 |
| `RevPLC` | 110 | 6 |
<!-- /generated -->

The name lets Home Assistant suggest the app. The connected services decide
how to send commands. The last matching service wins. The 108 service
`1B1D9641-B942-4DA8-89CC-98E6A58FBD93` uses the older format only for
`Reverie`. The 110 service `DB801000-F324-29C3-38D1-85C0C2E86885` and version
service `00001530-1212-EFDE-1523-785FEABCD123` select 110. Version information
alone provides no bed controls.

Add each receiver separately for a split bed, then combine them in the order
you want for Left and Right. Both sends a command to each receiver. A 110
massage step advances once per receiver, so starting from zero the first
receives 6 and the second 12. Choose one side to change only that side.

#### Controls

Use the position sliders for a target or hold a direction and release to stop.
All sliders for position use 0–100%. On a 110 receiver a third direction or
position control appears when the corresponding Bluetooth characteristic is
present. The bed reports whether this is lumbar support, pillow tilt or dual
tilt. **Use lumbar support** and **Use pillow tilt** change the receiver after
confirmation. Dual tilt can only be read.

Massage has two levels from 0 to 10, four waves and a full body button.
The timer stops massage after 10, 15, 20, 25 or 30 minutes. The 108 light
toggles. On 110 use the light and the separate light level slider. The
diagnostic **Identify bed** button increases foot massage and toggles the
light, then stops massage and toggles the light again after two seconds.
It may change a previous massage setting.

Each write requests a response. The 108 data characteristic is
`6AF87926-DC79-412E-A3E0-5F85C2D55DE2`. A 108 frame starts with `55`
and ends with the XOR of all preceding bytes. The 110 column shows the
four-character role at offsets 4 through 7 of the characteristic UUID,
followed by the value in hex. Only newer 108 receivers store alarms.

<!-- generated:skye-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | 108 frame | 110 role and value |
|---|---|---|
| Back up | `55 01 54` | 1021 `01` |
| Back down | `55 03 56` | 1021 `02` |
| Legs up | `55 02 57` | 1022 `01` |
| Legs down | `55 04 51` | 1022 `02` |
| Third motor up | None | 1020 `01` |
| Third motor down | None | 1020 `02` |
| Stop movement | `55 FF AA` | 1021 `00`<br>1022 `00`<br>1020 `00` |
| Back to 37% | `55 51 25 21` | 1041 `25` |
| Legs to 37% | `55 52 25 22` | 1042 `25` |
| Third motor to 37% | None | 1040 `25` |
| Flat | `55 05 50` | 10D0 `03` |
| Zero gravity | `55 15 40` | 10D0 `01` |
| Anti-snore | `55 16 43` | 10D0 `02` |
| Head massage level 5 | `55 53 05 03` | 1061 `1E` |
| Foot massage level 5 | `55 54 05 04` | 1060 `1E` |
| Head step up from level 5 | `55 53 06 00` | 1061 `24` |
| Head step down from level 5 | `55 53 04 02` | 1061 `18` |
| Foot step up from level 5 | `55 54 06 07` | 1060 `24` |
| Foot step down from level 5 | `55 54 04 05` | 1060 `18` |
| Wave 1 | `55 41 14` | 1080 `01` |
| Wave 2 | `55 42 17` | 1080 `02` |
| Wave 3 | `55 43 16` | 1080 `03` |
| Wave 4 | `55 44 11` | 1080 `04` |
| Stop massage | `55 35 60` | 1061 `00`<br>1060 `00` |
| Full body | Stop massage, then both levels at 5 | Stop massage, then both levels at 5 |
| Identify, foot up | `55 32 67` | 1060 `06` from zero |
| Light toggle | `55 5B 0E` | 10A0 `00` or saved level, initially 10A0 `64` |
| Brightness from 45 to 44 | None | 10A0 `2A`<br>10A0 `2C` |
| Read layout | None | 10E0 `00 0A` |
| Use lumbar | None | 10E0 `01 0A 00 00` |
| Use pillow | None | 10E0 `01 0A 01 00` |
| Comfort at 25, 10, 4 with massage 5 and 3 | Timed without third motor | 10D0 `00 19 0A 04 05 03 00 00 00 00` |
| Alarm in 1:02:03 from flat, 108 at 75 and 80, 110 as above | `55 80 01 01 01 4B 01 02 03 00 9F`<br>`55 80 01 01 00 50 01 02 1E 00 98`<br>`55 80 01 02 01 05 01 02 30 00 E1`<br>`55 80 01 02 00 03 01 02 31 00 E7` | 10D0 `8C 19 0A 04 05 03 01 02 03 00`<br>10C0 `01 03 0C 00 01 02 03 00` |
| Clear all alarms | None | 10C0 `02` |
<!-- /generated -->

#### Timing

- A held direction sends once. Release or cancellation stops all available
  directions on that receiver. A position target needs no release.
- A massage hold starts on the first repeat tick. Release adds a step.
  On 108 a tick advances the slider before calculating the next level.
  On 110 the raw byte increases by 6 below 55 or decreases by 6 above zero,
  with a floor of zero. Stop cancels the hold without a final increase.
- Brightness ticks every 50 ms. It rises by up to three points or falls by
  three, sometimes overshooting by one or two points before rising to the goal.
- On 108 the travel estimates in seconds are A = 26 × back change / 75 and
  B = 18 × leg change / 80. Each nonzero estimate is at least two seconds.
  The back starts immediately and the legs at A + 1. Unchanged axes stay put.
  Massage starts at A + B + 1.5, or immediately if neither axis moves.
  Foot massage follows half a second later.
- On 110 firmware 1.0 both multipliers are 20 without a minimum. The legs
  start at A + 1, the third motor at A + B + 1 and massage at A + B and
  A + B + 0.2. Other 110 versions take the whole setting in one write,
  with unscaled massage levels. Timed settings and timers need a stable link.

#### Notifications

The 108 receiver reports back, legs and both massage levels in bytes 2–5
of a nine-byte message beginning with `55`. Older receivers also send an
eight-byte form with the values in bytes 1–4. Older motion indications expire
after half a second. Newer receivers use changes in the last five samples.

A 110 receiver reports each position, raw massage level and light level in byte
zero of its own characteristic. Position reports indicate motion for 0.6 seconds.
Layout comes from byte 2 of `10E0`, with 1 for pillow and 2 for dual tilt.
Other values select lumbar. The version characteristic `1534` gives minor
then major. **Refresh bed status** reads available roles and queries the layout.
With two connected receivers the status pass reads both, even for a single
side. Each layout characteristic triggers a query on each selected side.

#### Services

Use [set comfort and run routine](../SERVICES.md#reverie_set_comfort) for
complete settings. Supply the third position as `lumbar_position` for all
three layouts. Use [set alarm](../SERVICES.md#set_alarm) for one stored alarm
or [load alarms](../SERVICES.md#skye_reload_alarms) for a list. Clearing a
110 alarm clears **all** alarms. The older 108 runs its
[wake-up sequence](../SERVICES.md#skye_wake_up) when an automation calls it.

#### Evidence

Based on Skye Nightstand 1.19 (1). The App Store listing shows 1.17.

### Protocol 108

#### Packet format and release

Protocol 108 uses service `1b1d9641-b942-4da8-89cc-98e6a58fbd93` and its
command characteristic. Each packet starts with `55`, contains the command
bytes, and ends with the XOR of `55` and each command byte. A physical press
sends one movement command. Releasing a movement sends the accepted STOP frame
`55 FF AA` through the coordinator's serialized cleanup path.

#### Protocol 108 command bytes

Command bytes below are wrapped by the Protocol 108 packet builder.

#### Preset Commands

| Command | Payload | Full Packet |
|---------|---------|-------------|
| Flat | `0x05` | `55 05 50` |
| Zero-G | `0x15` | `55 15 40` |
| Anti-Snore | `0x16` | `55 16 43` |
| Memory 1 | `0x11` | `55 11 44` |
| Memory 2 | `0x12` | `55 12 47` |
| Memory 3 | `0x13` | `55 13 46` |
| Memory 4 | `0x14` | `55 14 41` |
| Save Memory 1 | `0x21` | `55 21 74` |
| Save Memory 2 | `0x22` | `55 22 77` |
| Save Memory 3 | `0x23` | `55 23 76` |
| Save Memory 4 | `0x24` | `55 24 71` |
| Stop | `0xFF` | `55 FF AA` |

#### Linear Motor Commands

| Command | Payload | Full Packet |
|---------|---------|-------------|
| Head Up | `0x01` | `55 01 54` |
| Foot Up | `0x02` | `55 02 57` |
| Head Down | `0x03` | `55 03 56` |
| Foot Down | `0x04` | `55 04 51` |
| Stop | `0xFF` | `55 FF AA` |

#### Position Motor Commands

| Command | Payload | Description |
|---------|---------|-------------|
| Head Position | `0x51 {pos}` | Move head to position (0-100) |
| Feet Position | `0x52 {pos}` | Move feet to position (0-100) |

#### Massage Commands

| Command | Payload | Description |
|---------|---------|-------------|
| Head Massage | `0x53 {level}` | Set head massage level (0–10) |
| Foot Massage | `0x54 {level}` | Set foot massage level (0–10) |
| Wave Massage | Decimal text `4n` through `BLE108CRC` / `hex2Byte` | Wave pattern `n`, 1–4; Stop Massage turns it off |
| Stop Massage | `0x35` | Stop all massage |

#### Other Commands

| Command | Payload |
|---------|---------|
| Lights Toggle | `0x5B 0x00` |

The app's four wave buttons send patterns 1 to 4, and tapping the active one
or Stop sends Stop Massage, so the wave select's Off stops head and foot
massage too. The packet builder appends the decimal integer to the text `4`,
then applies the source checksum and complete-hex-pair decoder. The massage
mode button steps through patterns 1 to 4 and then starts again at 1.

### Protocol 110 and STK

#### Protocol 110 (Characteristic-Based)

#### Characteristic commands

UUIDs below share suffix `-f324-29c3-38d1-85c0c2e86885`.
Values come from [`reverie_nightstand.py`](../../custom_components/adjustable_bed/beds/reverie/nightstand.py).
Model capability gates apply to every row.

| Command | Characteristic prefix | Value / bytes |
| --- | --- | --- |
| Head / foot / third motor position | `db801041` / `db801042` / `db801040` | Integer `00`–`64` (0–100%) |
| Linear head / foot / third motor | `db801021` / `db801022` / `db801020` | Up `01`, down `02`, release `00` |
| Zero-G / Anti-Snore / Flat | `db8010d0` | `01` / `02` / `03` (ordinary profiles) |
| Recall memory slot `n` (1–4) | `db8010d0` | `n + 3`, so `04`–`07` |
| Save memory slot `n` (1–4) | `db8010d0` | `n + 83` in hex, so `84`–`87` |
| Head / foot massage intensity | `db801061` / `db801060` | `level × 4`, level 0–10 |
| Massage wave off / pattern 1–4 | `db801080` | `00` / `01`–`04` |
| Nightlight on / off | `db8010a0` | `64` / `00`; on uses retained nonzero brightness when available |
| RGB color / brightness | `db8010a7` | `01 brightness red green blue`; brightness 0–100 and RGB channels 0–255, preserving the known values not being changed. Only on a control box that has this characteristic |
| R650 Zero-G / Anti-Snore / Flat | `db8010d0` | `00 20 47 24 00 00 00 00 00 00` / `00 0C 00 24 00 00 00 00 00 00` / `00 00 00 24 00 00 00 00 00 00` |
| STK side 2/3 head up / down | `db8010a6` | `side 01` / `side 03` |
| STK side 2/3 head release | `db8010a6` | `side FF` |
| STK side 2/3 Zero-G / Anti-Snore / Flat | `db8010a6` | `side 15` / `side 16` / `side 05` |
| STK side 2/3 head strength | `db8010a5` | `side 53 (level × 4)` |
| STK side 2/3 head position | `db8010a5` | `side 51 position` |
| STK side 2/3 wave pattern 1–4 / stop | `db8010a6` | `side (40 + n)` / `side 35` |
| STK side 2/3 memory recall / save | `db8010a6` | `side (n + 16)` / `side (n + 32)` |

STK uses numeric side bytes `01`, `02`, `03`; side 1 uses the ordinary
characteristic route. The `db8010a6` no-data route and R650 body-tilt preset
payloads remain distinct. Their exact builders are `hold_control()`,
`_write_stk_command()` and `_write_preset_mode()` in the controller; no generic
preset byte is substituted for those model-specific frames.

Protocol 110 uses service `db801000-f324-29c3-38d1-85c0c2e86885` and separate
characteristics for linear movement, position, massage, presets, light, and
RGB. Movement sends one `01` press to the selected axis and `00` to that same
axis on release. Position setters write the selected axis value directly.
Nightlight and RGB writes, preset modes, memory recall/save, massage levels,
position sliders and the third motor are exposed only when the selected
model supports them. Existing default/auto Nightstand entries retain their
legacy lumbar control. An explicit app-model selection uses the source
capability table, including the `Other` profile.

### STK side selection

STK exposes a numeric `reverie_stk_side` selector with the app's side values
`1`, `2`, and `3`. This is deliberately separate from Home Assistant paired
bed left/right routing. The integration does not infer a left/right mapping.
The controller follows the accepted data-bearing and no-data characteristic
routes, preserves side-specific feedback, and uses the V1 Composer route for
routines. The STK V2 comfort method is empty in the app and is excluded.
Head massage step buttons follow the same selected numeric side as the head
strength slider.
The back position follows the selected head. Selecting Both reports an unknown
back position until both heads report the same value; the two raw head readings
remain separate for Composer routines.

Stop goes to the selected side and to every side Home Assistant started since
that side's last delivered Stop. It therefore still reaches the head a preset,
memory, position or routine moved after the selector moves on or the bed
reconnects.

A failed or canceled press still releases the side that started the hold,
even if the local side selector changes before cleanup. If the release
itself fails, the hold ends with an error and the next command still runs.

### Paired local Pairlink setup

Paired local Pairlink entries reserve each selected adapter separately. Combining
existing singles validates their exact config-entry and physical-address ownership
before changing leases, stops the old backend before starting its replacement,
and preserves side device and entity IDs. A failed takeover restores each surviving
single's lease and server, with a fresh unauthenticated runtime and no carried
position feedback. A registered server can finish setup before a peer joins;
commands still require a current authenticated, subscribed physical peer.

### Pairlink central route

#### Discovery and GATT profiles

Pairlink discovery recognizes the accepted manufacturer prefix `C0` under
Home Assistant company identifiers `0xFFFF` or `0x05B9`. Android's raw blocks
start with `FF FF C0` or `B9 05 C0`; Home Assistant separates the first two
bytes into the little-endian company ID. Parsing reconstructs that raw block
before applying its length and field offsets. The accepted profiles include R510L and
Harmoniq Upgrade advertisement variants and the documented app-model fallback. The
host manifest uses the same separated company IDs. Manufacturer data refines
an identified Pairlink model; it does not independently claim a bed protocol
from a generic mesh record. Kaidi beds advertise the same service and record.
Product numbers 144 (R510L) and 145 (Harmoniq Upgrade) are only accepted by the
Reverie app, so they tell the two apart.
The central GATT profiles are:

| Profile | Service | Write | Notify |
| --- | --- | --- | --- |
| Primary | `9e5d1e47-5c13-43a0-8635-82adffc0386f` | `9e5d1e47-5c13-43a0-8635-82adffc1386f` | `9e5d1e47-5c13-43a0-8635-82adffc2386f` |
| Low power | `0000ffd0-0000-1000-8000-00805f9b34fb` | `0000ffd1-0000-1000-8000-00805f9b34fb` | `0000ffd2-0000-1000-8000-00805f9b34fb` |

#### Dashboard and setting payloads

Values below come from `dashboard_payload()` / `a7_payload()` and
[`reverie_pairlink.py`](../../custom_components/adjustable_bed/beds/reverie/pairlink.py).
Dashboard payloads are `01 command value 00`; settings are
`01 A7 selector value`. Command numbers are hexadecimal; `value` is one byte.
These four-byte application payloads are inside the authenticated Pairlink
frame, not complete plaintext GATT writes.

| Command | Application payload | Meaning |
|---------|---------------------|---------|
| Back up / down / release | `01 01 FF 00` / `01 02 FF 00` / `01 03 00 00` | Back axis |
| Legs up / down / release | `01 04 FF 00` / `01 05 FF 00` / `01 06 00 00` | Legs axis |
| Lumbar up / down / release | `01 07 FF 00` / `01 08 FF 00` / `01 09 00 00` | R510L only |
| Back / legs / lumbar absolute position | `01 01 value 00` / `01 04 value 00` / `01 07 value 00` | 0–100; lumbar uses `100 − position` |
| Flat / Zero-G / Anti-Snore | `01 1C 00 00` / `01 62 00 00` / `01 65 00 00` | Presets |
| Recall memory 1–4 | `01 29 00 00`–`01 2C 00 00` | The app has no memory-save action |
| Head / foot massage | `01 4D value 00` / `01 4F value 00` | 0 for off; otherwise `5 × level + 15`, levels 1–10 |
| Stop massage | `01 48 00 00` | Massage off |
| Light on / off | `01 5C 00 00` / `01 5D 00 00` | Discrete light commands |
| Brightness / red / green / blue | `01 A7 10 value` / `01 A7 11 value` / `01 A7 12 value` / `01 A7 13 value` | Level 0–100; RGB channels 0–255 |
| Rhythm / mode / timer | `01 A7 14 value` / `01 A7 15 value` / `01 A7 16 value` | Boolean 0/1; mode 0–4; timer in minutes (the app's buttons send 10, 15, 20, 25 or 30) |
| Comfort/alarm prefix | `01 A7 17 01` | Followed by supported fields in source order |
| State request | `01 A7 20 type` | Types and order below |
| Active status sync | `01 A8 00 00` / `01 A9 00 00` | Separate requests |
| Backup exit | `01 15 55` | Private session exit command |

### Packet format and timing

The central codec builds the accepted type-3 frame, encrypts it, applies the
target's four-byte native device key, and fragments central writes using the
ATT-derived fragment size and 15 ms delay after every fragment. The ordinary
dashboard route requests channel 32 and sends wire channel 32; the separate
appearance flag increments the channel only when explicitly set. The sign gate
controls broadcast sends and tracks per-MAC status. GATT write completion is
not bed acknowledgement.

The app's ready-status callback requests the source broadcast ping over the
existing selected BLE session and clears its per-entry discovered-device list.
Ping replies repopulate that list. RTT starts from this request's send time;
local notification completion also refreshes it for the source channel `FE`
guard. Both use the same clock as the receive-side RTT calculation.

### Model controls and value bounds

Pairlink's raw integer position, light-level, and RGB setters retain integer
validation and clamp their channel values to the wire range. The Home Assistant
position sliders and position conversion keep their declared 0–100 bounds.
Lumbar movement, its position and its held-control metadata are exposed for the
R510L profile; the bed counts lumbar down from 100, so the reading is turned
round like the command. Massage strengths come as 20 to 65 in steps of 5 and are
rounded to the nearest of the ten levels.
Harmoniq Upgrade exposes only back and legs, reports no lumbar support, and
rejects comfort requests that specify a lumbar position. Forced comfort calls
require every field supported by the selected profile, while all-target
validation still completes before any target writes.

### HomeID, credentials and session identity

The selected-device central route is the default. It uses an explicit
configured HomeID first, then the accepted HomeID from the bed's current
manufacturer data, then the source-known app default `5566` when neither
caller input nor advertisement supplies one. The default is decimal 5566 and
normalizes to little-endian bytes `BE 15 00 00`; it stays distinguishable from an
explicit value or advertisement. It also uses Home Assistant's declared
password policy: the known default text `1122` and
explicit text are UTF-8 encoded and must produce exactly four bytes. An
optional eight-digit hex value replaces those bytes only while the text remains
at the default. This is an integration policy, not a claim about Android's
unspecified charset. The target BLE MAC is kept with its session key, learned
from an accepted login on that exact central connection. Own virtual address
starts at the accepted zero value and changes only after the source `010A`
message. Native login, join, connection, and sign-gate state are separate
requirements; a stale or incomplete session cannot send an action.

### Notifications and status queries

Raw central notifications enter the accepted native decoder before app event
dispatch. This handles login replies, mesh decryption, event-key seed
replacement, own-address changes, fragmented packets, registered channel-32
state, and eligible SDK status consumers. The accepted state request order is
`01 A7 20` with types `01,02,03,05,06,11,07,08,09,0A,0B,0C,0D,0E`; active
status sync uses separate `01 A8 00 00` and `01 A9 00 00` requests. Generated
queries use existing coordinator serialization. Central status polling and clock
queries preserve the current idle-disconnect deadline and never reconnect an idle-disconnected
receiver. Central frames use the
accepted target/MAC session key and actual ATT MTU. A GATT write completion is
transport acceptance, not confirmation that the bed moved.

Initial dashboard reads and diagnostic starts accept position, massage, and light
feedback between writes while retaining the captured physical session and
authentication guards. Captured-target releases also accept telemetry while waiting
for the writer, without following a replacement primary or changed authentication.

### Local peripheral role

The separate local peripheral role is an explicit choice in **Configure**,
**Join the Pairlink network from this host** (the default, **Connect to this
bed**, is the central route), that makes this Home Assistant host join the
Pairlink network. It uses the integration-owned
Linux BlueZ D-Bus backend at `beds/reverie/pairlink_transport.py`. It is outside
Home Assistant's public server-transport API and never substitutes a central
write for a local write. Setup selects one active local HA scanner source and
binds only to its uniquely verified `/org/bluez/hciN` adapter. The integration
does not power or reset the adapter, alter OS permissions, or stop Home
Assistant scanners.

The accepted BlueZ profile uses FFD0, FFD1 (`read`, `write`) and FFD2 (`read`,
`notify`). Reads return the immutable source values `44` and `66` respectively.
The local advertisement is connectable peripheral mode with company ID `0000`
and payload `C0 FF 05`, the accepted HomeID in little-endian order, and six
generated octets. The generated join address is distinct from the selected
BlueZ adapter address. It has no local name, service UUID, service data, scan
response, or includes. The source's Android advertise-mode integer is retained
in diagnostics but is not treated as a BlueZ interval. HA requests a 100 ms host
interval and requests +1 dBm only when BlueZ reports `CanSetTxPower`. These are
declared host preferences, not measurements from the source phone. The source
TxPowerLevel enum is not serialized as dBm, and `tx-power` is not requested as
an advertisement include.

### BlueZ descriptor and notification mapping

BlueZ owns each peer's standard CCCD and exposes subscription through
`AcquireNotify`. The Android descriptor callback is not recreated: its
`01 00` read and echo behavior have no equivalent server callback in the public
BlueZ API. Android's separate GATT permission metadata also has no matching
field in `GattCharacteristic1.Flags`; the effective BlueZ flags remain the
source-required FFD2 `read|notify`. This platform difference is documented and
does not block the accepted service from starting.

The backend uses
`GattCharacteristic1.AcquireNotify` for per-peer notification delivery. It
verifies the current BlueZ producer and `device` option, then binds the acquired
file descriptor to that peer's verified Device1 path, adapter, address, and
connection generation. Outbound values use that peer's socket. Identity-free
`StartNotify`, `StopNotify`, and `async_notify(bytes)` calls fail closed. It
does not change a shared `Value` property or emit a characteristic-wide value
update, which would notify every subscribed peer. FFD2's `Value` property and
`ReadValue` method always return the immutable profile byte `66`, including
after either peer receives a notification; peer response bytes are never used
as the characteristic read value. FFD1 reads stay at the immutable profile
byte `44`.

The local FFD1 `WriteValue` handler returns BlueZ's ordinary successful GATT
write response after the private session processor accepts the request. That
empty ATT response is not a custom echoed mesh packet. Source-generated Pairlink
replies are separate peer-targeted notifications and are sent only when the
current session requires one. BlueZ also owns CCCD reads and state: Android's
source callback reads `01 00` and echoes descriptor writes, while a standard
BlueZ client may observe its daemon-managed CCCD state instead. The integration
does not add a duplicate `2902` descriptor or claim byte-for-byte Android
descriptor behavior.

Android's backup-peer branch processes an eligible write without calling its
common `sendResponse`. BlueZ's public `WriteValue` contract instead maps method
completion to ATT success and D-Bus errors to ATT errors, with no per-write
silent-response handling. The integration retains BlueZ completion rather
than leave a D-Bus request hanging. This platform qualification affects ATT
acknowledgement only; source reply payloads, peer gates and processing remain
separate. See the [BlueZ GATT API](https://bluez.readthedocs.io/en/latest/gatt-api/).

### Malformed input

Malformed six-byte built-in-channel frames are safely dropped at the receive
boundary. The source channel-12 callback instead reads a missing subtype byte
after its outer six-byte guard. The host retains this bounded safe-drop behavior
without changing well-formed dispatch, state, or packets.

### Startup requirements

Startup requires the actual selected adapter, GATT and advertising managers,
permission to register, an available advertised-instance slot, and every
capability the chosen profile truly requires. Missing optional TX-power
support leaves BlueZ's host power unchanged. A permission or registration
failure is reported as a setup failure; no radio setting or global policy is
changed to work around it.

### Peer identity and lifecycle

Each WriteValue callback requires BlueZ's `device` object-path option. The
backend checks the current Device1 address, adapter, connection state, and
BlueZ message producer before it passes an immutable peer identity and the
unchanged byte payload separately to the private Pairlink session processor.
The identity carries the selected adapter path, current device path and address,
and a connection generation, so auth/session state cannot be reused for a
different peer or a rejoined connection. Invalid or stale identity and missing
session readiness fail closed. No MAC/key association or payload is logged.

The local processor keeps each verified peer's physical connection,
notification subscription, login key, source device type, and session state
separate. A peer's `WriteValue` identity includes the selected adapter, current
BlueZ Device1 object path and verified address, and connection generation. The
processor rejects absent, malformed, stale, or mismatched identity; it does
not infer a MAC from payload bytes or a path alone. Notification-FD hangup
removes only that subscription. Device1 disconnect or BlueZ owner loss ends the
physical generation and clears its source-owned state. Unload awaits backend
cleanup even when there is no central Bleak client, and a rejoin gets a fresh
generation. Known-peer connection observations emit their source status
without repeating admission or provisioning. Identity lookups for ordinary
writes stay deduplicated. Queued writes retain that generation and cannot recreate an ended
peer. Exit is latched before status persistence awaits, so new connections and
payloads cannot enter the runtime during teardown.

Both roles are owned by one config-entry runtime. Local peer credentials and
state are not shared across separate beds or paired sides. A narrow in-memory
lease prevents two entries from registering the same FFD0 server on one BlueZ
adapter; it is released with the entry lifecycle. Actions require the selected
role's current session, authentication, signing permission, and exact target
before writing. The local role sends only through the currently verified peer
notification FD; a type-0 source route stays clear and does not require a key.
No peer identity, MAC/key association, credentials, or payload is logged.

### Backup cleanup timing

After an accepted local welcome, the default-true backup-cleanup flag starts a
one-second check. While that flag remains enabled and subscribed backup peers
remain, HA sends the source exit command and rearms the check after 800 ms.
Primary physical disconnect separately attempts the exit command for current
backup peers, cancels the periodic check, and clears native session keys,
virtual-address state, and provisioning transcripts. Remaining peers retain
their physical connection and subscription state; notification unsubscribe
alone does not run physical-disconnect cleanup.

## Home Assistant actions and automation

`reverie_set_comfort` accepts typed position, massage, mode, and raw timer-byte
fields. Pairlink's massage timer offers the app's 10, 15, 20, 25 and 30 minute
buttons. Every selected physical target validates the request before any target
writes. Protocol 110 Composer requests require its five accepted values.
Protocol 108 applies changed values after notification feedback. Pairlink
ordinary requests send only changed values. Its alarm route starts alarm mode
and writes every field supported by the selected profile, even when values
match current state. Lumbar is required for R510L and must be omitted for
Harmoniq Upgrade.
An admitted Pairlink comfort burst accepts ordinary telemetry between writes,
but a changed peer, physical session, authentication, or STOP aborts the remaining
writes. Removing a backup peer clears only that peer's cached telemetry and
preserves the primary peer's exposed state.

`reverie_run_routine` replaces the selected physical target's protocol queue.
Routine capability is independent of standalone comfort capability: `3EMT`
and `O300T` accept routine steps while `reverie_set_comfort` remains unavailable.
It does not add a general-purpose scheduler. Use Home Assistant automations to
schedule `reverie_set_comfort`, `reverie_run_routine`, `goto_preset`, or
`save_preset` at the desired time. Phone-local alarm storage, Android
notifications, and its scheduler are outside this integration's scope.

The app's factory bed test is not offered as an action. Pairlink's
massage mode select and rhythm switch display receiver feedback; the
controller state keeps the numeric mode for diagnostics. Pairlink RGB light color follows
receiver feedback once all three channels are known for the current peer.
A successful GATT write only shows transport acceptance, not physical bed behavior.

See [Actions and Automations](../SERVICES.md) for action schemas and examples.

## Position Feedback / Notifications

### Position Notifications (9 bytes)

| Protocol 108 notification byte | Content |
| --- | --- |
| 0–1 | Header |
| 2 / 3 | Head / foot position (0–100%) |
| 4 / 5 | Head / foot massage level (0–10) |
| 6–8 | Unknown; no additional state inferred |

### Protocol 108 feedback and Composer timing

The nine-byte position notification reports head and foot position plus
massage values. Duplicate notifications do not repeat state updates. The
comfort action waits for stable repeated notification values before sending
only still-pending changed axes, in head, foot, head massage, foot massage
order. Elapsed time must be strictly greater than zero initially and 2000 ms
after the first eligible callback. A changed sample resets that time origin.
Equal unsent fields are skipped within the same callback to reach the first
unequal field; they remain eligible if later feedback changes. Massage equality
uses the raw notification byte, independently of the visible level conversion.
Errors stop the progression and remain
visible to the command caller. Feedback is checked again after waiting for the
coordinator command lane; changed feedback leaves the field pending until a
fresh eligible repeated notification. If that eligible notification arrives
while an older sample is still queued, the current sample is retained and
consumed inside the existing command lane; it is not replaced with a timed
write during silence.

The BLE connection remains held until all pending comfort fields are consumed,
cancelled, or fail, whatever the **Bluetooth connection** setting. Cancelling
a routine also discards its pending comfort progression.

### Command timing and routines

Each physical address owns a separate Composer routine queue and timer. The
first complete routine item runs immediately. A missing setting aborts queue
construction and leaves any already-built prefix unscheduled. A replacement
cancels that address's pending timer and queue without sending a bed STOP. Each
valid step schedules its exact minute duration before sending comfort, and the
final step still schedules the empty-queue poll. Durations are not clamped to a
minimum.

Pairlink local routines stay with their original peer session. Disconnecting or
replacing that peer cancels pending steps; a replacement receiver needs a new
routine request. Feedback and unrelated backup disconnects preserve the routine.

### Pairlink positions and the Bluetooth connection

Pairlink reports back and legs positions (0–100%) only over a live session.
The bed answers the active status sync with which values changed, and Home
Assistant then asks for each one with a state request. There is no separate
position read.

On the central route, a new Pairlink bed defaults to **Stay connected for a
while**. The link stays open for **Seconds to stay connected** after the last
command. A state request is a command, so every reported change restarts that
window and the sliders follow a preset or a slider move the bed finishes on
its own. Whether the bed accepts the phone app while Home Assistant holds its
link is not known; choose **Release right after each command** if the app
cannot connect.

When Home Assistant releases the link itself (the idle timeout, **Release right
after each command**, the Disconnect button), the sliders keep the last
positions read, and the next session replaces them as soon as the bed reports.
A link the bed or the adapter drops clears them, because nothing is known about
the bed after that. Massage and light feedback is cleared on every disconnect.

A bed set up before this default changed keeps the setting saved with it,
**Release right after each command** unless you chose another; an entry with
no saved setting follows the new default. With **Release right after each
command** the link closes about a second after a command, so the sliders can
keep a value from the middle of a move. Choose **Stay connected for a while**
in **Configure** to follow the whole move.

When Home Assistant joins the Pairlink network from this host, the setting has
no effect: the bed holds the link. Positions follow the primary bed while it
stays joined and are cleared when it leaves.

## Command Timing

| Route | Timing / cleanup |
| --- | --- |
| Protocol 108 / 110 movement | One press; protocol-specific serialized release |
| Protocol 108 comfort | Stable repeated feedback; strictly positive initial elapsed time, then greater than 2000 ms |
| Protocol 108 / 110 routines | Schedule the exact minute duration before each write, including the final empty-queue poll |
| Pairlink central fragments | ATT-derived fragment size, 15 ms after every fragment |
| Pairlink clock query | First query after five seconds; next query five seconds after a time response; preserves the idle deadline |
| Pairlink backup cleanup | First check after one second, then 800 ms while applicable |
| Diagnostic | Protocol 108/110 ten seconds; Pairlink two seconds; connection held through cleanup |

## Notes

### Pairlink source scope and implementation status

The implementation covers central and explicit local runtime consumers.
Delivery to a real bed still needs testing by owners.
The [SDK implementation notes](reverie-pairlink-sdk.md) describe private receive
and metadata consumers. They do not create an arbitrary-packet action.

### Analysis provenance

Based on Reverie 3.3.3.8 (`com.reverie.reverie`).
