# Leggett & Platt

**Status:** Partly tested (Gen2 pairing and movement, and the QRRM route's presets; other variants and features need testing)

**Testing:** Gen2 LP Comfort Connect pairing and movement in [discussion #614](https://github.com/kristofferR/ha-adjustable-bed/discussions/614) and [#385](https://github.com/kristofferR/ha-adjustable-bed/issues/385); the QRRM Richmat route's presets in [#504](https://github.com/kristofferR/ha-adjustable-bed/issues/504).

[Discussion #614](https://github.com/kristofferR/ha-adjustable-bed/discussions/614) confirms that a Prodigy LBR with an LP Comfort Connect 209-M001 controller was detected, bonded through an ESPHome Bluetooth proxy, and moved with tested commands. The reporter has not yet checked every motor, preset, massage and lighting control, or long-term connection stability.

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed), MarcusW, [Josh Pearce](https://github.com/joshpearce), and [Richard Hopton](https://github.com/richardhopton/smartbed-mqtt)

## Known Models

- Leggett & Platt Prodigy 2.0 / S-Cape 2.0
- [Prodigy HF](#lp-comfort-prodigy-hf) with LP Comfort
- Leggett & Platt Prodigy LBR (LP Comfort Connect 209-M001; Gen2 movement and bonding confirmed)
- Leggett & Platt Prodigy Comfort Elite / Prodigy CE (`LP BED CONTROL`, CU170)
- Leggett & Platt beds with "MlRM" Bluetooth name prefix
- Some Tempur-Pedic bases (non-Ergo)
- Fashion Bed Group bases

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [L&P Adjustable Base](https://play.google.com/store/apps/details?id=com.richmat.lp2) 2.3.25 | `com.richmat.lp2` |
| ✅ | L&P Adjustable Base 2.2.1 (legacy) | `com.richmat.lp` |
| ✅ | [LP Comfort](#lp-comfort-prodigy-hf) 1.16.0 | `com.leggett.patterns` |
| ✅ | [LP Control](https://play.google.com/store/apps/details?id=com.leggett.android.universal) 2.13.0 (Gen2, Okin and [Richmat](richmat.md#lp-control) receivers) | `com.leggett.android.universal` |

## Features

| Feature | Gen2 | Okin | MlRM | QRRM profile |
|---------|------|------|------|--------------|
| Motor Control | ✅ (head, feet, pillow, lumbar, optional second head) | ✅ (head, feet, tilt, lumbar) | ✅ (discrete) | ✅ (head, feet) |
| Position Feedback | ❌ | ❌ | ❌ | ❌ |
| Memory Presets | ✅ (4 slots) | ✅ (4 slots) | ✅ (2 slots) | ✅ (2 slots) |
| Massage | ✅ (level 0-3 per zone, mode, wave speed) | ✅ (wave, timer) | ✅ (discrete UP/DOWN) | ❌ |
| Lighting | ✅ RGB | ✅ Toggle | ✅ Toggle | ❌ |
| Anti-Snore | ✅ | ❌ | ✅ | ❌ |
| Zero-G | ❌ | ✅ | ✅ | ✅ |
| TV Preset | ❌ | ❌ | ✅ | ❌ |
| Lounge Preset | ❌ | ❌ | ✅ | ❌ |
| Hold until release | ✅ ([renewable](../SERVICES.md#renewable-holds): 200 ms refresh, then STOP) | ❌ | ❌ | ❌ |

## Home Assistant setup

The bed-type list has one **Prodigy CE, Prodigy 2, Prodigy 2L, U Series, LP
Control, LP Comfort and L&P Adjustable Base apps · Leggett & Platt** row. Setup asks which app or remote you use.

| Answer | Route |
|---|---|
| Prodigy CE (Prodigy 4) app: back, feet, pillow and lumbar | [Leggett Okin](okin-nframe.md#leggett-okin-family) with that app's layout; requires pairing |
| Prodigy 2 app: back, feet and pillow | Leggett Okin with that app's layout; requires pairing |
| Prodigy 2L app: back, feet and lumbar | Leggett Okin with that app's layout; requires pairing |
| U Series app: back, feet and pillow | Leggett Okin with that app's layout; requires pairing |
| LP Control app with an LP BED receiver | [Leggett Okin](okin-nframe.md#lp-control) with LP Control's own profile; requires pairing |
| LP Control app with an LP Comfort Connect base | [Gen2](#gen2-variant); requires pairing |
| LP Control app with another base | [LP Control](richmat.md#lp-control) on the MlRM receiver; setup asks the motors, massage and light |
| LP Comfort | [Prodigy, Flight and other Gen2 catalog receivers](#lp-comfort-prodigy-hf) |
| L&P Adjustable Base app, MlRM remote | [MlRM](#mlrm-variant) |
| L&P Adjustable Base app with a QRRM remote (Flat, Zero G, Custom 1, Custom 2) | [Richmat](richmat.md) with the **L&P QRRM (Head, Feet, Flat, Zero G, Custom 1/2)** remote |
| L&P Adjustable Base app (older) | [L&P legacy app](richmat.md#lp-legacy-app) (version 2.2.1), which keeps its own row and settings |
| Keep the detected or saved controls | The detected or chosen route |

LP Control on an LP BED receiver has every motor its setup can choose; its
listed Okin products are subsets of those.

For an existing bed, open the entry's three-dot menu and **Reconfigure** (see
[Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed));
**Keep the detected or saved controls** leaves the entry as it is. An entry on the legacy app or on the L&P
app's QRRM remote gets the same question. A change to the Okin route pairs the
bed before the review. A change to the Gen2 route pairs on the first connection
after saving. The MlRM, LP Control Richmat, Richmat and legacy routes switch
unchecked. A bed on the older automatic setup becomes the route you choose. The
review lists the added and removed controls before **Apply this change** saves it.
**Configure** keeps routine settings. Use **Reconfigure** to change the app,
layout or route.

For a bed with two independently adjustable head sections on one LP Comfort
Connect receiver, choose **LP Control app with an LP Comfort Connect base**, then
turn on **Split head on one Bluetooth receiver**. Setup and **Reconfigure** offer
this setting when Home Assistant identifies a Gen2 product with a head motor plus
a foot or lumbar motor. It starts off. **Back** moves the first head and **Second head**
moves the second. Changing this setting on an existing Gen2 entry keeps its
current Bluetooth connection. If Home Assistant identifies a different Gen2
product during Reconfigure, the split-head choice starts off for that product.
Use the normal combined-bed setup for a bed with two Bluetooth receivers.

## Detection

Leggett & Platt beds have four protocol variants with different detection methods:

### QRRM Richmat Variant

Some L&P bases advertise as `QRRM` and are configured as the **Richmat** bed
type, rather than one of the three Leggett-specific variants below. QRRM does
not identify the physical remote layout. If the remote has Flat, Zero G,
Custom 1, and Custom 2 buttons, answer the [L&P question](#home-assistant-setup)
with **L&P Adjustable Base app with a QRRM remote (Flat, Zero G, Custom 1, Custom
2)**, or select **L&P QRRM (Head, Feet, Flat, Zero G, Custom 1/2)** as
the Richmat remote in an existing Richmat entry's options. The current L&P and Richmat apps likewise require a typed,
scanned, or previously saved physical remote profile because the BLE peripheral
does not expose one. Flat is confirmed on the issue #504 hardware; the other
command frames are recovered consistently from the current apps and still need
physical validation. See [Richmat](richmat.md) for the protocol details.

### Gen2 Variant
- **Service UUID:** `45e25100-...` (unique to Gen2), when advertised
- **LP Comfort Connect (control box 209-M001, ESP32):** advertises **no service
  UUID**, only manufacturer data under company ID `0x092D` (2349) whose payload
  begins with ASCII `XP` or `CP` (e.g. `58 50 05 00 00 00` = `"XP"…`). Detected
  from that prefix, matching the LP Control app's `isGen2Box()` check.
- Detection: automatic by service UUID **or** the `XP`/`CP` manufacturer prefix.

> **Connection & bonding (LP Comfort Connect):** LP Control requests an Android
> **BLE bond** for an unbonded Gen2 device, but only after service discovery
> (`BLEConnectionViewModel.java:210-218`: `SERVICES_DISCOVERED` + bond state
> `BOND_NONE` + Gen2 → `createBond()`), while the Gen2 controller concurrently
> configures its GATT receive paths.
>
> **The bond is advisory, not required.** That `createBond()` is the only one in
> the whole app, there is no `ACTION_BOND_STATE_CHANGED` receiver and no bond
> retry anywhere, and the call site deliberately falls through rather than
> returning, so the app never learns whether the bond succeeded and simply
> keeps using the same link either way. It also connects with
> `connectGatt(ctx, autoConnect=true, cb, TRANSPORT_LE)`
> (`BLEService.java:195`), i.e. an untimed background connection, and never
> disconnects to "retry properly".
>
> **The box grants roughly one connection per power cycle.** The issue #385
> bundles record exactly one completed connection followed by an unbroken run of
> connect timeouts (3.3.0: `connect_completed_total: 1` at 39s after startup,
> then 41 consecutive failures, every one of them this bed) until the base is
> unplugged. Whether the firmware filters unbonded peers at the link layer or
> stops advertising connectably is hardware behaviour the APK cannot prove.
>
> Both facts drive the same rule: **never spend or discard a live link.** The
> integration therefore mirrors the app on the first connection: connect
> without a bond, discover the live GATT services, then create the BLE bond
> while that link is active. If the bond fails it logs the failure, raises
> the pairing repair, and *keeps the connection* rather than reconnecting.
> For the same reason the setup capability probe, the config flow's "Pair Now"
> step and the pairing repair flow do not open their own throwaway connection
> for this bed type; the repair drives the coordinator instead. All connect
> paths also share a per-address lock so two attempts cannot collide into
> `org.bluez.Error.InProgress` and abort each other.
>
> **A reconnect without pairing is unencrypted, not unbonded.** Through an ESP32
> Bluetooth proxy, a reconnect that skips the bond request leaves the link
> unencrypted even though the bed still holds the bond, so commands fail with
> "Insufficient encryption" (issue #709). BlueZ raises link security on that
> reply by itself; the proxy in that report did not. When a command hits that
> error on a link that has not paired, the integration first pairs the live
> link in place.
> With stored keys this needs no pairing mode. The repair is raised only when
> the bed refuses, or when a link that already paired fails again. After the
> first such failure, every reconnect requests the bond after service discovery,
> and a reconnect that bonds clears any earlier repair, because this bed has no
> Device Information characteristic for the usual bond probe.
>
> Pairing should still happen during the pairing window:
>
> - **Entering pairing mode** (per the LP Control app): unplug the bed, remove
>   any batteries from the power supply, plug it back in. A small chime plays
>   and a pulsing blue light shows under the bed. Pair promptly while it pulses;
>   the APK does not state the duration of this initial power-cycle window.
>   A connected client can also re-open the window with the `PAIR ENABLE`
>   serial command; for that "Pair Another Phone" flow, the app states that
>   pairing mode remains active for 2 minutes. On the reported Prodigy LBR,
>   **LP Control → Settings → Change Bed settings → Re-enable pairing mode**
>   opened the pairing window without a power cycle; the integration's
>   **Begin pairing** action then bonded through an ESPHome proxy.
> - `DWIPE` is the app's Gen2 factory-reset command, and its own dialog lists
>   "Bluetooth Pairings" among what it erases. The app's take-ownership copy
>   also tells the user to remove the bond from phone settings afterwards, so
>   `DWIPE` does not clear the central-side bond. It needs an existing
>   connection, so it is a recovery tool after connecting, not a way in.
> - **A bond that fails to authenticate (`AuthenticationFailed` /
>   `AuthenticationRejected`).** The
>   issue #385 logs show the box accepting an unbonded GATT link, failing the bond at the
>   SMP authentication stage, and dropping the connection about a second later,
>   repeatedly. BlueZ's `AuthenticationFailed` is generic, so the cause is not proven from
>   the error alone. The reading that best fits the evidence is stale key material: the box
>   still holds a pairing for the connecting adapter while that adapter no longer
>   has the matching key, so neither side accepts the other and re-pairing alone
>   changes nothing. `DWIPE`'s own dialog lists "Bluetooth Pairings" among what
>   it erases, and the app tells the user to remove the bond from phone settings
>   as well, which is the same both-sides asymmetry. Recovery therefore means
>   clearing the connecting adapter (`bluetoothctl remove` on a host, or the
>   proxy itself when connecting through ESPHome) **and** the box's own pairing
>   table, then pairing inside the power-cycle window. Unverified on hardware:
>   no reporter has yet confirmed that this restores pairing.
>
> - No per-box limit on how many phones can be paired appears anywhere in the
>   app: an exhaustive search of the base string table and all shipped locale
>   tables found no cap, no "already paired to another phone" error, and no
>   eviction policy. That is absence of evidence in the app, not proof about the
>   firmware.
>
> Once BlueZ confirms the bond the integration records it and skips `pair=True`
> on later connections. The initial bond is confirmed on the Prodigy LBR in
> [discussion #614](https://github.com/kristofferR/ha-adjustable-bed/discussions/614);
> subsequent reconnects and long-term stability remain unverified. The
> integration holds the link open for this bed type (no idle disconnect); LP
> Control's own UI warns that the remote does not function while the app is
> connected.

### Okin Variant
- **Service UUID:** `62741523-...` (shared with Okimat and Nectar)
- **Device name:** `LP BED...` (LP Control's own prefix), or a name containing
  "leggett" / "l&p"
- Detection: automatic from the name plus the shared Okin service
- Some Prodigy CE / CU170 receivers also expose CSS `90311623-...` and Nordic
  DFU `00001530-...`. LP Control ignores both services for bed control, so their
  presence must not override the `LP BED` identity to Okin CST.

### MlRM Variant
- **Service UUID:** WiLinke service (`f0010001-...` or `fee9`)
- **Device Name:** Starts with "MlRM"
- Detection: Automatic by device name prefix + WiLinke service UUID

**If your Okin bed is misidentified as Okimat:** open **Reconfigure**, choose the Leggett & Platt row, then the app layout it shows. LP Control with an LP BED receiver uses LP Control's own profile.

See also: the [brand lookup](../SUPPORTED_ACTUATORS.md)

### Aliases

`leggett_platt` is the automatic setup of 4.x, shown as **Gen2 or MlRM, found
automatically (Leggett & Platt)**. It is kept for the beds that use it and is not
offered in the bed-type list. Each time it connects it builds the MlRM
controller when the bed exposes a WiLinke service, and otherwise the same Gen2
controller with the same timing as `leggett_gen2`, so the two send identical
bytes; the wire snapshot (`tests/test_wire_snapshot.py`) proves it by capture.
It does not get the Gen2 route's pairing handling. To fix the model, open
**Reconfigure** and choose the bed's app.

A bed that 4.x saved with the Gen2, Okin or MlRM model is saved as
`leggett_gen2`, `leggett_okin` or `leggett_wilinke`, the bed type it ran
(schema 5.11). Its entities, entity IDs and commands are unchanged. An MlRM bed
without a saved repeat interval now repeats a held motor command every 110 ms,
the MlRM cadence, instead of every 100 ms.

## Gen2 Variant (ASCII Commands)

**Bed moving** reports motion and the target of a saved-position recall. Models with LP Sense also show the frame sensor status and sensitivity. **Refresh bed information** requests the controller versions. **Enable pairing mode** opens pairing on a connected bed.

**Service UUID:** `45e25100-3171-4cfc-ae89-1d83cf8d8071`
**Format:** ASCII text (UTF-8)

### Preset Commands

| Command | Text |
|---------|------|
| Flat | `MEM 0` |
| Unwind (Memory 1) | `MEM 1` |
| Sleep (Memory 2) | `MEM 2` |
| Wake Up (Memory 3) | `MEM 3` |
| Relax (Memory 4) | `MEM 4` |
| Anti-Snore | `SNR` |
| Stop | `STOP` |

The app sends a position once, and the bed goes there by itself. `STOP` ends it.

### Save Commands

| Command | Text |
|---------|------|
| Save Unwind | `SMEM 1` |
| Save Sleep | `SMEM 2` |
| Save Wake Up | `SMEM 3` |
| Save Relax | `SMEM 4` |

### Motor Commands

Format: `M {down}:{up}:{stop}`: three colon-separated fields, each a list of
motor numbers. For a single press the motor number goes in **exactly one**
field and the others are empty; there is no trailing stop list. The app
re-sends the move command every 200 ms while a button is held and sends a
per-actuator stop on release.

Different motors can occupy different fields in one command. For example,
`M 0:1:` lowers the head and raises the feet.

<!-- generated:gen2-movement -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Motor | Raise | Lower | Release |
|---|---|---|---|
| Head | `M :0:` | `M 0::` | `M ::0` |
| Feet | `M :1:` | `M 1::` | `M ::1` |
| Pillow | `M :2:` | `M 2::` | `M ::2` |
| Lumbar | `M :3:` | `M 3::` | `M ::3` |
| Second head | `M :4:` | `M 4::` | `M ::4` |
<!-- /generated -->

The **Second head** cover supports raise, lower and stop, including holds in
the dashboard card and the `adjustable_bed.timed_move` action. Releasing a hold
stops the motor it started. **Stop all** stops the receiver and remains
available while the controls are locked. The second-head commands have been
checked against the LP Control app and in simulation. Physical movement is
unverified.

### Massage Commands

The massage page sets each zone's level with `MVI`: **Head massage intensity** and
**Foot massage intensity** (0 to 3, 0 is off), for the zones the model has. The
step buttons use the relative `VII`. On 10012, 10016 and 10017 the step buttons
for the end without massage are disabled by default. Channel: 0=head, 1=foot, `0123`=all. Mode
codes: 0=wave, 1=pulse, 2=always-on. **Wave speed** (slow, medium, fast) is `WSP`
on models with wave massage.

**Massage mode** on a bed whose massage is off first sets all four channels to
level 2, 150 ms apart, and sends the mode 200 ms later. **Massage off** sets them to 0
the same way and then sends always-on. Both are what the app does.

| Command | Text |
|---------|------|
| Increase intensity | `VII :{channel}` |
| Decrease intensity | `VII {channel}::` |
| Set intensity (absolute) | `MVI {channel}:{level}` (level 0-3; 0=off) |
| Set massage mode | `MMODE 0:{mode}` |
| Set wave speed | `WSP 0:{speed}` (0 slow, 1 medium, 2 fast) |
| Toggle wave | `WVE TOGGLE` |

### Light Commands

Under-bed light (LightID `0`). The toggle is the only on/off primitive.

| Command | Text | Description |
|---------|------|-------------|
| Toggle | `UBL TOGGLE` | Toggle the under-bed light on/off |
| Set colour | `RGBSET 0:RRGGBBAA` | Set colour (8 hex: red, green, blue, alpha/brightness). A new colour keeps the brightness the bed last reported; full when the light is off or reports zero |
| Set brightness | `RGBBRT 0:AA` | Set brightness (2 hex) |
| Default colour | `RGD 0[,<decimal>]` | Get/set the stored default colour |

Live light state (on/off + colour) is reported in the `45e25103` STATE frame, see
[Notifications](#notifications).

On models with a brightness slider, the light's brightness and the **Light level**
number send `RGBSET` with the shown colour and the brightness as its alpha byte,
as the app's slider does. **Save light default**, on every colour or
single-colour light, stores the colour and brightness the light last showed as
its default: `RGD 0,<decimal>`, the decimal of the `RRGGBBAA` value. It needs
the light to have shown a colour since the bed connected.

### Settings

| Control | Text | Models |
|---------|------|--------|
| **Remote control lock** | `LOCK ON` / `LOCK OFF` | every model except 10027 |
| **Sensor sensitivity**: high, medium, low, off | `LPSENS 0:{0..3}` | 10, 11, 10036 |
| **Sensor sensitivity**: high, medium high, medium, medium low, low, off | `LPSENS 0:{0..5}` | 12, 13, 15, 16, 10029 |

### Notifications

The bed reports its state on `45e25103`. `GET STATE` asks for it once per
connection.

| Byte | Meaning |
|------|---------|
| 0 | Massage: wave speed in the high four bits (0 slow, 1 medium, 2 fast), mode in the low four (0 wave, 1 pulse, 2 always-on) |
| 2, 3 | Head and foot massage: bit 6 set when the byte holds a level, bit 7 on, low four bits 0 to 2 for level 1 to 3 |
| 6 | Light: `0x01` on, `0x04` off |
| 7 to 10 | Light colour: red, green, blue, brightness |
| 12 | Bit 7 the lock, low four bits the sensor sensitivity (the order in [Settings](#settings); on the older scale 4 is low and 5 is high) |

Byte 0 counts only when byte 2 or 3 holds a level.

### Per-model capabilities

Gen2 beds **do not report their feature set over BLE**. The app ships a bundled
profile per model (`assets/ID_<productId>.json`) and selects it by a `productId`
it derives from the advertisement manufacturer data (hex each payload byte after
the `XP`/`CP` prefix, reverse, take the first four, parse base-16, for example
`58 50 05 …` → `5`). The profile declares the under-bed light style
(**none / toggle / single-colour / RGB**; a ten-colour palette without a
palette name, as on 8, 9 and 10034, is RGB), which actuators are present (**pillow
and lumbar vary by model**), massage and its zones (10012 and 10016 have head
massage only, 10017 foot massage only), the lock, the sensor sensitivity scale and
its saved positions: Unwind, Sleep, Wake up and usually Relax. Unknown product ids fall back to a
fully-featured profile.

## LP Comfort (Prodigy HF)

**App:** LP Comfort 1.16.0, `com.leggett.patterns`

**Status:** Not yet tested

### Setup

Select **LP Comfort (Prodigy, Flight and Gen2 beds)** in the Leggett & Platt app list and choose
the Bluetooth receiver you already use with LP Comfort. During setup, Home
Assistant checks the selected address, observed Bluetooth name, manufacturer
product, and live GATT characteristics. The Bluetooth name must contain
`Smart Bed` with that capitalization. As in the app, a CP or XP marker
anywhere in the manufacturer data admits the receiver, and bytes 2-3 of the
first manufacturer value identify the product. A later value that starts with
its own different product makes the product ambiguous, so setup rejects it.
Home Assistant uses that product's catalog. For example, 10001 uses catalog 5
and 12007 uses catalog 7. Direct products 4 and 6 have no usable catalog.
Home Assistant subscribes to both notification channels during the connection
check and verifies the product again when opening a control session. If
another app is using the Bluetooth connection, close it and retry.

### Controls

The controls follow the selected receiver's catalog. Prodigy HF has back and
leg movement, four memories and Anti-snore. Other models may add pillow or
lumbar movement, use a different set of memories, or have massage and light
controls only. Saving a memory or Anti-snore requires confirmation. Control
lock uses the receiver's reported state.

Multi-color models offer the app's color presets, and brightness is available
where the catalog declares it. Catalogs 7 and 10010 require writes without
response for color previews. With that write mode, these catalogs switch to the
advanced RGB controls when the receiver reports ESP firmware 1.3.0 or later
and STM firmware 0.3.0 or later. Set the current color before pressing **Save light
default**. Catalog 10010 also offers massage, light and anti-snore timers
from 1 to 60 minutes.

Every catalog has the app's Bed Info as diagnostic entities, disabled by
default: **Serial number**, **Software version** (ESP firmware), **Firmware
version** (STM firmware) and **Reported errors**. Reported errors shows the
error codes the receiver reports, or `none`. Home Assistant reads them once
after the first connection, and again on the next state report when a command
cut that read short. **Refresh bed information** reads them again, as opening
Bed Info does in the app. A split-king second bed's serial and versions appear as
attributes of the same sensors and follow the same rule. Serial numbers stay out of diagnostics
downloads and support bundles.

<!-- generated:lp-comfort -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Characteristic |
|---|---|
| Commands | `45e25101-3171-4cfc-ae89-1d83cf8d8071` |
| Acknowledgements | `45e25102-3171-4cfc-ae89-1d83cf8d8071` |
| State | `45e25103-3171-4cfc-ae89-1d83cf8d8071` |

| Catalog ID | Movement | Saved positions | Massage | Light |
|---|---|---|---|---|
| 5 | Pillow, Back, Lumbar, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 15 presets, brightness, save default |
| 7 | Pillow, Back, Lumbar, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 15 presets, brightness, save default, firmware-gated RGB and timer |
| 8 | Back, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 10 presets, brightness, save default |
| 9 | Pillow, Back, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 10 presets, brightness, save default |
| 10000 | Back, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 15 presets, brightness, save default |
| 10002 | Pillow, Back, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 15 presets, brightness, save default |
| 10010 | Pillow, Back, Lumbar, Legs | Flat, Unwind, Sleep, Wake up, Relax, Anti-snore | Head, Foot, Wave | Toggle, 15 presets, brightness, save default, firmware-gated RGB and timer |
| 10011 | Back | Flat, Unwind | None | None |
| 10012 | Back, Legs | Sleep, Wake up, Relax, Flat, Anti-snore | Head, Pulse | Toggle |
| 10013 | Pillow, Back, Legs | Flat, Sleep, Tilt | None | None |
| 10014 | None | None | Head, Foot, Wave, Pulse | Toggle, 15 presets, save default |
| 10015 | Pillow, Lumbar | Flat | Head, Foot, Pulse | Toggle, brightness, save default |
| 10016 | Lumbar | Flat, Rls, Sleep | Head | Toggle, brightness, save default |
| 10017 | Back, Lumbar, Legs | None | Foot, Wave | None |
| 10018 | Pillow, Back, Lumbar, Legs | Flat, Sleep, Unwind, Wake up, Relax, Anti-snore | None | None |
| 10019 | Back | Flat, Unwind | None | Toggle, brightness, save default |

| Action | ASCII | Bytes |
|---|---|---|
| Startup heartbeat | `HBEAT` | `48 42 45 41 54` |
| Read state after heartbeat reply | `GET STATE` | `47 45 54 20 53 54 41 54 45` |
| Back up | `M :0:` | `4D 20 3A 30 3A` |
| Back down | `M 0::` | `4D 20 30 3A 3A` |
| Feet up | `M :1:` | `4D 20 3A 31 3A` |
| Feet down | `M 1::` | `4D 20 31 3A 3A` |
| Pillow up | `M :2:` | `4D 20 3A 32 3A` |
| Pillow down | `M 2::` | `4D 20 32 3A 3A` |
| Lumbar up | `M :3:` | `4D 20 3A 33 3A` |
| Lumbar down | `M 3::` | `4D 20 33 3A 3A` |
| Release direction | `M ::0123` | `4D 20 3A 3A 30 31 32 33` |
| Stop all movement | `STOP` | `53 54 4F 50` |
| Flat | `MEM 0` | `4D 45 4D 20 30` |
| Recall Unwind | `MEM 1` | `4D 45 4D 20 31` |
| Recall Sleep | `MEM 2` | `4D 45 4D 20 32` |
| Recall Wake up | `MEM 3` | `4D 45 4D 20 33` |
| Recall Relax | `MEM 4` | `4D 45 4D 20 34` |
| Save Unwind | `SMEM 1` | `53 4D 45 4D 20 31` |
| Save Sleep | `SMEM 2` | `53 4D 45 4D 20 32` |
| Save Wake up | `SMEM 3` | `53 4D 45 4D 20 33` |
| Save Relax | `SMEM 4` | `53 4D 45 4D 20 34` |
| Anti-snore | `SNR` | `53 4E 52` |
| Save anti-snore | `SNPOS 0` | `53 4E 50 4F 53 20 30` |
| Turn on Control lock | `LOCK ON` | `4C 4F 43 4B 20 4F 4E` |
| Turn off Control lock | `LOCK OFF` | `4C 4F 43 4B 20 4F 46 46` |
| Light on | `RGBENABLE 0:1` | `52 47 42 45 4E 41 42 4C 45 20 30 3A 31` |
| Light off | `RGBENABLE 0:0` | `52 47 42 45 4E 41 42 4C 45 20 30 3A 30` |
| Set light color to red at full brightness | `RGBSET 0:FF0000FF` | `52 47 42 53 45 54 20 30 3A 46 46 30 30 30 30 46 46` |
| Save blue default at half brightness | `RGBSAVE 0:0000FF80` | `52 47 42 53 41 56 45 20 30 3A 30 30 30 30 46 46 38 30` |
| Save custom default in the advanced view | `RGBSAVE 0:112233` | `52 47 42 53 41 56 45 20 30 3A 31 31 32 32 33 33` |
| Light brightness 1 | `RGBBRT 0:40` | `52 47 42 42 52 54 20 30 3A 34 30` |
| Light brightness 2 | `RGBBRT 0:80` | `52 47 42 42 52 54 20 30 3A 38 30` |
| Light brightness 3 | `RGBBRT 0:BF` | `52 47 42 42 52 54 20 30 3A 42 46` |
| Light brightness 4 | `RGBBRT 0:FF` | `52 47 42 42 52 54 20 30 3A 46 46` |
| Head massage level 0 | `MVI 0:0` | `4D 56 49 20 30 3A 30` |
| Head massage level 1 | `MVI 0:1` | `4D 56 49 20 30 3A 31` |
| Head massage level 2 | `MVI 0:2` | `4D 56 49 20 30 3A 32` |
| Head massage level 3 | `MVI 0:3` | `4D 56 49 20 30 3A 33` |
| Foot massage level 0 | `MVI 1:0` | `4D 56 49 20 31 3A 30` |
| Foot massage level 1 | `MVI 1:1` | `4D 56 49 20 31 3A 31` |
| Foot massage level 2 | `MVI 1:2` | `4D 56 49 20 31 3A 32` |
| Foot massage level 3 | `MVI 1:3` | `4D 56 49 20 31 3A 33` |
| Regular massage | `MMODE 0:2` | `4D 4D 4F 44 45 20 30 3A 32` |
| Wave massage | `MMODE 0:0` | `4D 4D 4F 44 45 20 30 3A 30` |
| Pulse massage | `MMODE 0:1` | `4D 4D 4F 44 45 20 30 3A 31` |
| Wave speed 1 | `WSP 0:0` | `57 53 50 20 30 3A 30` |
| Wave speed 2 | `WSP 0:1` | `57 53 50 20 30 3A 31` |
| Wave speed 3 | `WSP 0:2` | `57 53 50 20 30 3A 32` |
| Set a 15-minute massage timer | `MTO 0,15` | `4D 54 4F 20 30 2C 31 35` |
| Set a 15-minute light timer | `UTO 0,15` | `55 54 4F 20 30 2C 31 35` |
| Set a 15-minute anti-snore timer | `STO 15` | `53 54 4F 20 31 35` |
| Read primary serial | `ESP SERIAL` | `45 53 50 20 53 45 52 49 41 4C` |
| Read primary ESP firmware | `ESP VER` | `45 53 50 20 56 45 52` |
| Read primary STM firmware | `STM VER` | `53 54 4D 20 56 45 52` |
| Look up reported errors | `FLOOKUP` | `46 4C 4F 4F 4B 55 50` |
| Read reported error codes | `FGET` | `46 47 45 54` |
| Read light timeout | `UTG 0` | `55 54 47 20 30` |
| Read default color | `RGD 0` | `52 47 44 20 30` |
| Check split-king status | `SYNC STATUS` | `53 59 4E 43 20 53 54 41 54 55 53` |
| Read secondary ESP firmware | `S ESP VER` | `53 20 45 53 50 20 56 45 52` |
| Read secondary STM firmware | `S STM VER` | `53 20 53 54 4D 20 56 45 52` |
| Read secondary serial | `S ESP SERIAL` | `53 20 45 53 50 20 53 45 52 49 41 4C` |
| Read legacy secondary bed information | `SYNC DATA` | `53 59 4E 43 20 44 41 54 41` |
<!-- /generated -->

### Timing

The controller subscribes to acknowledgements and state, then sends the
heartbeat. Its reply enables the initial state request. Each movement starts
on the first 250 ms refresh tick. A finite timed move requires at least
251 ms to leave time for that first write. A movement reply permits the next
refresh. Timed movement and dashboard release send one neutral release to the
same connection that sent movement. Direction writes expire while waiting for
the Bluetooth writer.
The timed move reports an error if no direction write made its deadline.
A write already submitted settles before the neutral release. An explicit Stop
sends the separate stop command after any active release.

Wave and Pulse require at least one active massage zone. Enabling either
selects the default speed after 350 ms. Catalog 10014 lets you choose a pattern
before you turn it on. Turning off the last active zone returns a running
pattern to Regular after 200 ms on the same connection.

### Notifications

The state packet supplies light power, color and a brightness bucket, the
current head and foot massage levels, massage mode and speed, and the Control
lock setting. Ordinary controls wait briefly for the first report and require
an unlocked state when Home Assistant submits their writes. Stop remains available
while a command waits. Home Assistant queries state if a lock write does not
produce the requested report. An acknowledged GATT write and a bed movement
reply are separate events. Catalogs 7 and 10010 use the ordinary command
characteristic without response for color previews. Other catalog color writes
use the reported brightness, or full brightness when the primary light flag
is set.

Bed information follows the app's order. The serial request comes first and
only a 16-character reply counts as the serial. Bed Info then sends `ESP VER`,
`STM VER` 750 ms later and `FLOOKUP` 750 ms after that. Catalogs 7 and 10010
already read the versions on connect, so their Bed Info read skips them. When
`ESP VER` goes unanswered, `STM VER` waits for the reply timeout instead, which
makes a late ESP reply unlikely to be taken for the STM version.
`FLOOKUP ACK` permits `FGET`. A reply containing `No Errors` means none;
otherwise the codes are the reply without its last character.

When the receiver reports a secondary split-king bed, Home Assistant queries
its information over the primary Bluetooth connection, but only after the
receiver acknowledges `SYNC STATUS`. A `NACK` to a later query switches to
`SYNC DATA`, whose first 16 characters are the serial. The firmware versions
and whether a serial was reported appear in diagnostics. Control commands
continue to target the selected receiver.

## Okin Variant (Binary)

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b`
**Format:** 6 bytes `[0x04, 0x02, ...int_bytes]` (big-endian)
**Note:** Requires BLE pairing
**Write characteristic:** `62741525-52f9-8864-b1ab-3b3a8d65950b`

The motor and massage keycodes overlap with Keeson's, but the preset ladder,
repeat behaviour and release semantics do **not** - see
[Leggett & Platt Okin](okin-nframe.md#leggett-okin-family) for the protocol as it was actually
recovered from the vendor apps, including the memory ladder, the two-stage
memory store, and the second (checksummed) frame format used by older control
boxes.

### Motor Commands

| Command | 32-bit Value | Description |
|---------|-------------|-------------|
| Head Up | `0x00000001` | Raise head |
| Head Down | `0x00000002` | Lower head |
| Feet Up | `0x00000004` | Raise feet |
| Feet Down | `0x00000008` | Lower feet |
| Tilt Up | `0x00000010` | Raise tilt (pillow) |
| Tilt Down | `0x00000020` | Lower tilt (pillow) |
| Lumbar Up | `0x00000040` | Raise lumbar |
| Lumbar Down | `0x00000080` | Lower lumbar |
| Stop | `0x00000000` | Stop all motors |

Multiple motors can be moved simultaneously by OR-ing their command values together.

### Massage Commands

| Command | 32-bit Value | Description |
|---------|-------------|-------------|
| Head Massage Up | `0x00000800` | Increase head massage intensity |
| Head Massage Down | `0x00800000` | Decrease head massage intensity |
| Foot Massage Up | `0x00000400` | Increase foot massage intensity |
| Foot Massage Down | `0x01000000` | Decrease foot massage intensity |
| Massage Step | `0x00000100` | Cycle through massage modes |
| Massage Wave Step | `0x10000000` | Cycle through massage wave patterns |

## MlRM Variant (WiLinke)

This variant uses Richmat WiLinke BLE hardware with Leggett & Platt codes: discrete
massage up/down commands instead of the Richmat step commands, and held presets.
Its frames, timing and controls are in the [L&P MlRM profile](richmat.md#lp-mlrm)
of the Richmat codec guide.

## Legacy App Variant (Richmat 6E)

The L&P Adjustable Base 2.2.1 legacy app (`leggett_lp_legacy`) sends Richmat 6E
packets built from its per-layout catalog tokens, as one bare byte or a
`6E 01` frame depending on the entry's packet mode. Its layouts, packet modes,
event states and timing are in the [L&P legacy app profile](richmat.md#lp-legacy-app)
of the Richmat codec guide.
