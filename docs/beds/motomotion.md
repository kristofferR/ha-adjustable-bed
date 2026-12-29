# MotoMotion, MotoSleep, Power Bob and HHC apps

**Status:** Partly tested (the MotoSleep HHC models; MotoMotion, Power Bob and the other MotoSleep models need testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed), waynebowie99 and [Richard Hopton](https://github.com/richardhopton/smartbed-mqtt)

**Testing:** MotoSleep HHC support was user tested in [#51](https://github.com/kristofferR/ha-adjustable-bed/issues/51) and [#445](https://github.com/kristofferR/ha-adjustable-bed/issues/445).

## Known Models

- **MotoMotion:** 17 panel layouts (13 panels and four aliases). Setup finds
  devices whose Bluetooth name contains `SOFA` (15 characters long), `BT201`
  (9 characters long) or `MOTO`, anywhere in the name and case-sensitive.
- **MotoSleep / Power Bob:** beds with HHC (Hangzhou Huaci) controllers and
  Power Bob. Device names contain "HHC" (e.g., `HHC3611243CDEF`,
  `HHC0069815CDEF`).
- Binary `MOTOB...` and `MOTOS...` receivers, including headboards and lift tables.
- Dedicated MotoSleep model pages: WR1140, the WRS14 series (WRS14Dmm,
  WRS14ms), WRS16ms, WRS18ms, WRS20ms, WRS20ms Swing, WRS23ms, WRS27ms, WRC30Mms
  and WR219.
- MotoMotion, MotoSleep and Power Bob are separate app profiles; pick the app
  you use. A model in one app is not assumed to match a model in another.
- **MoodBase:** HHC receivers that appear in Bob Mills Furniture’s MoodBase app.
  The app lists Bluetooth names with uppercase `HHC` and 14 UTF-16 code units.
- **Adjustable Lift Bed:** HHC receivers the owner has confirmed in the app.
  The Bluetooth name selects the layout.
- **Dreams by Hollywood:** Hollywood Bed adjustable bases with HHC receivers. The
  Bluetooth name selects one of 15 remote panels.
- **CHEERS Z series:** beds of 芝华仕智能床Z系, models Z007, Z008-A, Z008-B, Z009-A
  and Z009-B. Their Bluetooth name contains `RMT`.
- **SS-Sleep:** models SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 and
  SS300-001. Their Bluetooth name has nine characters and contains `SS` and `CZ`.

## Apps

| Analyzed | App | Package ID | Profile |
|----------|-----|------------|---------|
| ✅ | [Intellibed Sleep Genius](https://play.google.com/store/apps/details?id=com.mobile.intellibed) 2.1.67 | `com.mobile.intellibed` | [HHC](#intellibed-sleep-genius-hhc) |
| ✅ | [Leon's L2Motion](https://play.google.com/store/apps/details?id=com.leon.l2motion) | `com.leon.l2motion` | [L2 Motion](#l2-motion) |
| ✅ | [Bedgear](https://play.google.com/store/apps/details?id=com.Bedgear.AdjustableBed) 2.0.1 (`2024031901`) | `com.Bedgear.AdjustableBed` | [Bedgear](#bedgear) |
| ✅ | [MoodBase](https://play.google.com/store/apps/details?id=com.BobMills.MoodBase) 1.0.5 | `com.BobMills.MoodBase` | [MoodBase](#moodbase) |
| ✅ | [ErgoBed Control](https://play.google.com/store/apps/details?id=com.FOA.ergobed) 1.0.3 | `com.FOA.ergobed` | [ErgoBed Control](#ergobed-control) |
| ✅ | [Adjustable Lift Bed](https://play.google.com/store/apps/details?id=com.MotoPalliser.AjustableBeds) 1.0.4 (2025060301) | `com.MotoPalliser.AjustableBeds` | [Adjustable Lift Bed](#adjustable-lift-bed) |
| ✅ | [MotoMotion](https://play.google.com/store/apps/details?id=com.HHC.MotoMotion) 3.1.9 (code 2026051101) | `com.HHC.MotoMotion` | [MotoMotion](#motomotion) |
| ✅ | [MotoSleep](https://play.google.com/store/apps/details?id=com.HHC.MotoSleep) 5.1.7 (`2026092801`) | `com.HHC.MotoSleep` | [MotoSleep](#motosleep) |
| ✅ | [Power Bob for Adjustable Bed](https://play.google.com/store/apps/details?id=com.HHC.PowerBob) 2.0.3 (`2025061101`) | `com.HHC.PowerBob` | [Power Bob](#power-bob) |
| ✅ | [VivaSleep](https://play.google.com/store/apps/details?id=com.vivasleep.bed) 1.0.4 | `com.vivasleep.bed` | [VivaSleep](#vivasleep) |
| ✅ | [Dreams by Hollywood](https://play.google.com/store/apps/details?id=com.hollywoodbed.dreams) 1.0.0 (`2026072801`) | `com.hollywoodbed.dreams` | [Dreams by Hollywood](#dreams-by-hollywood) |
| ✅ | 芝华仕智能床Z系 (CHEERS smart bed, Z series) 1.0.2 (3) | `com.rmt.adjustablebed` | [CHEERS Z series](#cheers-z-series) |
| ✅ | SS-Sleep 1.0.0 (1) | `com.sushi.smartbed` | [SS-Sleep](#ss-sleep) |

## Features

| Feature | MotoMotion | MotoSleep | Power Bob | Legacy route | Bedgear |
|---------|------------|-----------|-----------|--------------| --- |
| Motor Control | ✅ Headrest, lumbar, main, back, legrest and tilt, by panel, named as in the app | ✅ By model: back, legs, head, feet, lumbar, neck, tilt | ✅ By model: back, legs, lumbar, neck, tilt, head and feet together | ✅ Back and legs | ✅ Motor zones, by model name |
| Position Feedback | ❌ | ❌ | ❌ | ❌ | ❌ |
| Memory Presets | ✅ 0–4 slots, recall and save, by panel | ✅ 2 slots on most profiles; none on WR219 and the smallest panels | ✅ 2 slots on most profiles; none on the smallest panels | ❌ | ✅ 0 or 2 slots; Panel E snore save |
| Zero-G / Anti-Snore / TV / Flat | Home only | ✅ By model | ✅ By model | Flat | ✅ By layout |
| Swing | ❌ | ✅ WRS20ms Swing and WR219 | ❌ | ❌ | ❌ |
| Massage | ✅ Level controls, by model name | ✅ Head/foot vibration, sound vibration, intensity steps and stop, by model | ✅ Head/foot vibration, sound vibration, intensity steps and stop, by model | ❌ | ✅ Buttons, by layout |
| Heat | ✅ Level or cycle controls, by model | ❌ | ❌ | ❌ | ❌ |
| Lights | ✅ Light cycle or toggle; RGB and timer where the panel has them | ✅ Under-bed toggle or RGB, by model | ✅ Toggle, by model; RGB by name; motion sensor timer | ❌ | ✅ Toggle, RGB and shutdown minutes where the layout has them |
| Split-King Sync | ❌ | ✅ Panels F, G, H, WR1140 and the `New` variants | ❌ | ❌ | ✅ On layouts that have it |
| Clock and alarm | ❌ | ✅ Alarm, by model | ✅ By name | ❌ | ✅ Alarm only, by name |
| Music / Audio | ✅ Equalizer controls; playback buttons on some panels | ✅ HHC sound modes and MOTO speaker controls, by model | ❌ Not supported | ❌ | ❌ Not supported |
| User postures | ✅ Measure positions, four saved postures, fine tuning | ❌ | ❌ | ❌ | ❌ |
| Side selection | ✅ Left/right on sofas whose name has `S` as its 11th character; remembered across reconnects | ❌ | ❌ | ❌ | ❌ No side choice; two receivers can be paired in Home Assistant |
| Binding | ✅ Bind and unbind, as the app does | ❌ | ❌ | ❌ | Not needed |

## Choosing a profile

The advertised local name selects the profile. Detection suggests `motosleep`
for an HHC or exact MOTO name. Bedgear's exact name gate adds an app candidate,
or a low-confidence candidate when no existing route matches. L2 Motion adds its
own app candidate for matching names, as do MoodBase, ErgoBed Control, VivaSleep
and Dreams by Hollywood. See each profile's Setup.

| Profile | Key | Bed type | Selected by |
|---------|-----|----------|-------------|
| [L2 Motion](#l2-motion) | `l2motion` | `l2motion` | Explicit app choice; original Bluetooth name selects its controls |
| [Bedgear](#bedgear) | `bedgear` | `bedgear` | Explicit app choice; exact 14-unit Bluetooth name selects the layout and independent flags |
| [MoodBase](#moodbase) | `moodbase` | `moodbase` | Explicit app choice; the original Bluetooth name selects controls |
| [ErgoBed Control](#ergobed-control) | `ergobed` | `ergobed` | Explicit app choice and a Bluetooth local name with a supported panel selector |
| [Adjustable Lift Bed](#adjustable-lift-bed) | `adjustable_lift_bed` | `adjustable_lift_bed` | Explicit app choice, confirmed address and original Bluetooth name checked on the live link |
| [VivaSleep](#vivasleep) | `vivasleep` | `vivasleep` | Explicit app choice and the original Bluetooth name; its own controls and optional gates |
| [Dreams by Hollywood](#dreams-by-hollywood) | `hollywood_dreams` | `hollywood_dreams` | Explicit app choice and the original Bluetooth name, which selects the panel and pages |
| [CHEERS Z series](#cheers-z-series) | `cheers_z_series` | `cheers_z_series` | Explicit app choice and the bed model, filled in from the Bluetooth name |
| [SS-Sleep](#ss-sleep) | `ss_sleep` | `ss_sleep` | Explicit app choice and the bed model, filled in from the Bluetooth name |
| [MotoMotion](#motomotion) | `motomotion` | `motomotion` | The explicit app choice; the exact Bluetooth name selects the panel and flags |
| [MotoSleep](#motosleep) | `motosleep` | `motosleep` | An HHC name with a model from `E` up or with `M` as character 11, or a name starting with `MOTO` |
| [Power Bob](#power-bob) | `power_bob` | `motosleep` | Any other name of at least 14 characters containing `HHC` |
| [Legacy route](#legacy-route) | `legacy` | `motosleep` | Any other name, such as a manual entry without a usable advertised name |

Each profile keeps its own command table and timing; none reuses a sibling's.

### Aliases

None. `motomotion` and `motosleep` build different controllers.

## Wire codec

`codec/motomotion.py` builds every frame of the three apps. Which commands a
panel sends, its name flags and its timing are profile data
(`profiles/motomotion.py`, `profiles/motosleep.py`).

### Transports

MotoMotion:

| Service match | Write characteristic match | Notify characteristic match | Binding |
|---------------|----------------------------|-----------------------------|---------|
| `FFE0` | `FFE1` | Same `FFE1`, after 100 ms | `FFE2` |
| Otherwise `FFF0` | `FFF1` | `FFF2` | None |

Matches use the discovered UUID strings uppercased and containing the indicated fragment. The full discovered characteristic is retained. Later matching services may replace roles. Normal writes require a response. Only application unbinding uses write without response. Unbinding resolves FFE0/FFE1 independently, even when later FFF0 roles win for normal commands. Home Assistant/Bleak owns notification subscription and CCCD management.

MotoSleep and Power Bob retain the exact discovered UUID and use these
roles within each service:

| Role | Preferred | Fallback |
|------|-----------|----------|
| Service | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000fff0-0000-1000-8000-00805f9b34fb` |
| Write | `0000ffe1-0000-1000-8000-00805f9b34fb` | `0000fff1-0000-1000-8000-00805f9b34fb` |
| Notify | `0000ffe1-0000-1000-8000-00805f9b34fb` or `0000ffe2-…`, whichever can notify | `0000fff2-0000-1000-8000-00805f9b34fb` |

MotoSleep uses the last service with a usable write and report pair. Reports
can arrive as notifications or indications. If GATT discovery refreshes
while a command is running, the next write resolves the same service and
characteristic again on the original connection.
A characteristic whose UUID contains both `FFF1` and `FFF2` can fill both
roles under `FFF0`. Power Bob keeps its `FFE0` preference and writes without
response. MotoSleep HHC and MOTO binary write with response.

### Framing and checksum

| Format | Bytes |
|--------|-------|
| A | ASCII `$#` + command padded to five decimal digits + parameter padded to five digits + numeric-digit XOR padded to five digits + `R\r` |
| B | `24 23 cmdHi cmdLo paramHi paramLo xor(bytes2..5) 41 0d` |
| C | ASCII `$#` + `M`, `T`, `B` or `V` + truncated value padded to two digits + `\r` |
| D | `41 49 4f 4b` + five big-endian saturated unsigned 16-bit targets in head/lumbar/back/base/tilt order + `52 0d` |
| E | Eight random bytes, each 0–254, without framing/checksum |
| F | `24` + one case-sensitive ASCII command letter; wrapped, `24 23 24` + letter + `52 0d` |

Padding does not truncate A/C values. B masks words to 16 bits. D saturates each word to 0–65535. No extra CRC, encryption, fragmentation or command acknowledgment layer is inferred.

- **B, MOTO binary:** command and data are unsigned 16-bit big-endian values.
  For example, standard head/back up (`0x0002`, data `0x0000`) is
  `24 23 00 02 00 00 02 41 0D`.
- **F, HHC letters:** a raw action is a dollar sign plus one case-sensitive
  command letter, such as `$K` (`24 4B`). The wrapped form of `$K` is
  `$#$KR\r`.

### Command encoders

| Encoder | Format | Used by |
| --- | --- | --- |
| `ascii_command(command, parameter)` | A | MotoMotion; MotoSleep and Power Bob RGB and sync frames |
| `binary_command(command, parameter)` | B | MotoMotion `MOTO` names; MotoSleep MOTO pages; CHEERS Z series; SS-Sleep |
| `music_command(letter, value)` | C | MotoMotion |
| `Position(...).to_bytes()` | D | MotoMotion |
| `binding_code(draws)` | E | MotoMotion |
| `letter_command(letter, wrapped=...)` | F | MotoMotion's `$z` timer prefix; MotoSleep and Power Bob |

`A(c,p)` and `B(c,p)` below refer to the first two encoders. Command values are
profile data: see the [MotoMotion](#motomotion) and
[MotoSleep and Power Bob](#motosleep-and-power-bob-family) controls.

### Responses

MotoMotion parses `$`…CR notifications into status, heat, massage and RGB
state (see [MotoMotion](#motomotion)). Power Bob reads status reports (see
[Power Bob status, clock and alarm](#power-bob-status-clock-and-alarm)). MotoSleep
reads no notifications, and neither app reports positions.

### STOP and release behavior

- **MotoMotion:** STOP is B(0,0) for `MOTOA` names, otherwise A(0,S), three
  writes at the same 50 ms deadline after release. The shared Home control ends
  by stopping its refresh, without a release frame.
- **MotoSleep HHC and Power Bob:** `$b` five times at 30 ms intervals on
  release, on the panels that have it; panels A, D, Zero and Five stop when the
  movement writes cease.
- **MotoSleep MOTO pages:** permitted rocker releases send six frames at
  100 ms intervals. WR219 uses `0x9088/0x0001` on ordinary release of head
  tilt, lift and foot tilt. Cancellation and the other releases use
  `0x0000/0x0000`.
- **CHEERS Z series:** B(0,0) twice, 100 ms apart, after every motor key. Flat has
  no release.
- **SS-Sleep:** B(0,0) six times, 100 ms apart, after every motor key. Flat, the
  positions and massage have no release.
- Every release uses a fresh cancel event, so cancellation cannot suppress it.

### Vectors

- `tests/motomotion_vectors.py` freezes the MotoMotion report's test vectors
  (`REPORT_VECTORS`) and every fixed frame the MotoSleep, Power Bob and legacy
  profiles send (`MOTOSLEEP_FRAMES`).
- `tests/test_motomotion_vectors.py` proves that each round-trips through the
  codec and that the MotoSleep, Power Bob and legacy profiles send exactly
  their frozen frames.

## Profiles

### MotoMotion

**App:** [MotoMotion](https://play.google.com/store/apps/details?id=com.HHC.MotoMotion) 3.1.9 (code 2026051101), `com.HHC.MotoMotion`

**Status:** Not yet tested

#### Setup

Choose **MotoMotion app** in the bed-type list; searching for MotoMotion finds it. The next question asks the exact Bluetooth local name, filled in from the advertisement when there is one. Configure asks the same name and checks it the same way. The Home Assistant display name never selects a panel. Discovery offers a candidate without overriding another app's confident match. Shared service UUIDs alone do not select this app.

- `BT201` selects binary music first. Otherwise zero-based name index 9 selects `1`, `2`, `3`, `5`, `6`, `7`, `8`, `9`, `A`, `D`, `E`, `G`, `H`, or `J`. `MM` at indices 9 and 10 selects ASCII music. Other selectors use the One panel.
- Home Assistant's automatic name index requires three literal leading characters, so its name-only hints are `SOFA*`, `BT201*` and `MOTO*`. Names with another prefix can still reach discovery through advertised service hints, or through **Pick any Bluetooth device** and manual setup. The app's case-sensitive substring rules and exact Bluetooth name remain the profile inputs; a shared service does not select the MotoMotion app automatically.

Name lengths and zero-based indices follow the app’s UTF-16 code units. A supplementary Unicode character occupies two units in both profile selection and receive routing.

Name flags are independent:

| Name condition | Behavior |
|----------------|----------|
| `SOFA`, index 10 `S` | Left parameter `S=0`, right `S=10000` |
| `SOFA`, index 12 `E` | Memory recall release requests STOP |
| `SOFA`, index 11 `B`/`D` | Light kind 1; index 11 `C` selects kind 2 |
| `SOFA`, index 13 `F` | Kind 2 still validates RGB, then sends A(300,S) |
| `SOFA`, index 14 `H` | Heat-only mode; `M` admits heat/massage tab |
| `SOFA`, index 11 `D` | RGB tab, except panel 6 with index 10 `A` |
| `SOFA`, index 10 `A` | Users/posture tab |
| `SOFA`, index 9/10 `M`, index 9 `8`, or index 10 `S` | Music tab |
| Contains `MOTO` | Shared movement uses B; STOP independently tests `MOTOA` |
| Panel Five, index 14 `M`/`X` | Main up/down use 32776/32775; its embedded heat button is hidden |

Short names that would make the app index outside the name are rejected during HA setup. Controls are available from the stored profile before connecting. Two-address pairs keep profile names, binding codes, users and settings per physical address. One-address side controls are available only for the exact S name flag and retain their child side. Parent Both operations fan out left then right; there is no native Both value or synchronized hardware operation claim.

##### Binding

Binding status uses manufacturer ID 1465 (`0x05b9`): empty data is unbound, leading `01` requests binding, other first bytes indicate bound. The app and HA reject bound devices unless the entire advertised hex suffix after the first byte exactly matches the saved code for that address. A missing or mismatched code rejects session admission before notification subscription or ordinary writes; no additional mask or firmware ACK is inferred. A binding request generates eight bytes, updates local cache and starts a persistence request before the FFE2 write. Neither the app nor HA claims that durability has completed at that point. No cached-code retransmission, auth ACK gate, PIN, or OS bond is invented.

#### Controls

`S` is a decimal parameter, never a bit mask. Tables describe app-labelled actions, without inferred motor remapping.

##### Motor Control

| Panel/action | Command up / down |
|--------------|-------------------|
| Shared headrest | A(2,S) / A(1,S); selector `2` is labelled Back in the app and always uses ASCII A(32,S) / A(16,S), including MOTO names |
| Shared lumbar | A(8,S) / A(4,S) |
| Shared main | A(128,S) / A(85,S); home A(262,S) |
| G main | A(32773,S) / A(32774,S) |
| A/H main | A(165,S) / A(64,S) |
| J/Five main | A(165,S) / A(80,S), with Five M/X override above |
| Explicit back | A(32,S) / A(16,S) |
| Five back slider | A(16,S) / A(32,S), intentionally reversed from the button bar |
| Explicit legrest | A(64,S) / A(128,S) |
| Six main | A(1445,S) / A(80,S), or B(1445,0) / B(80,0) |
| Six tilt | A(337,S) / A(338,S), or B(512,0) / B(256,0) |
| Shared binary headrest / lumbar / back / legrest | B(2/1,0), B(128/64,0), B(32/16,0), B(8/4,0) |
| STOP | B(0,0) for `MOTOA`; otherwise A(0,S), three writes at the same 50 ms deadline |

##### Memory

| Panel | Available hardware memories |
|-------|-----------------------------|
| One (including aliases), Three, Five, J | 2 |
| G | 4 |
| D | 1 exposed slot, using the app's M2 command |
| E | 1 |
| Six | 1, or none when its heat-only center is selected |
| A, Seven, H, ASCII/binary music | None |

| Action | Command |
|--------|---------|
| Recall slots 1/2/3/4 | A(256,S), A(257,S), A(32779,S), A(32780,S) |
| Program slots 1/2/3/4 | A(263,S), A(264,S), A(33052,S), A(33053,S) |
| D single exposed memory | Recall A(257,S), program A(264,S) |
| E program | A(33050,0), then A(263,S) after 300 ms |
| Six binary recall/program | B(32777,0) / B(33050,0) |
| Program/release button | A(0,S) |
| D memory/lumbar combined gesture | Wait 3000 ms, then A(33050,0); programming remains an explicit separate action |

##### Massage, Heat and Lights

| Action | Commands |
|--------|----------|
| Heat levels 0–3 | A(335/332/333/334,S) |
| Massage levels 0–3 | A(353/350/351/352,S) |
| Five heat cycle | A([332,333,334][heat % 3],S) |
| H heat cycle | A([332,334,335][heat % 3],S); CM heat 3 displays as 2, HSW is unchanged |
| Six heat cycle | A([335,332,333,334][(heat + (2 if heat==1 else 1)) & 3],S) |
| D lumbar, unknown / known zero | A(33055,0) at 0/100/200 ms / once |
| D lumbar, known nonzero | A(33050,0), then A(16,0) after 300 ms |
| E lumbar | A(352,0) if unknown/zero, otherwise A(353,0), at 0/100/200 ms |
| D/E light cycle | A(32787+next,0), `next` in 1–8; off A(32787,0) |
| Kind 1 light | A(262,S) |
| Kind 2 light | RGB zero total selects white (120 each), nonzero selects black (0 each), or A(300,S) for flag F |
| RGB | A(315/316/317,S+level), level=floor(channel/255*120), values below 10 become 0 |
| RGB timer | Literal `24 7a`, then A(32999,seconds) after 50 ms; off 0, enable default 15, picker 0–120 minutes and 0–59 seconds |

Level up/down normalizes received 4 to 0, then bounds to 0–3. D/E light cycling wraps each signed 64-bit increment before remainder modulo nine and maps zero to one. RGB zero testing wraps each intermediate signed 64-bit addition. Invalid strings fail before a new command. Partial receive stores can change the next action without an event.

##### Music and Postures

| Action | Command / range |
|--------|-----------------|
| Binary music initialization | B(10,0), B(8,0) |
| Binary play / next / previous | B(14,0) / B(12,0) / B(13,0) |
| Binary volume / treble / bass / vibration | B(9,v), B(1,v) then B(2,v) after 50 ms, B(3,v), B(4,v); ranges 0–63 / 0–31 / 0–31 / 0–31 |
| ASCII channels | C(M/T/B/V,value); ranges volume 0–22, other channels 0–15 |
| Music modes | Custom, wide, electric, live; volume retained; binary seven writes spaced 50 ms, ASCII concatenates four frames |
| User posture / fine tune | One full D frame, raw Hall targets; no degree feedback |
| Application unbinding | Literal `$#005001234500004R\r`, without response; disconnect after 1000 ms |

#### Timing

Held movement refreshes every 100 ms, first write after 100 ms. HA button presses are bounded to one second; the hold action accepts an explicit duration. STOP cleanup uses a fresh cancellation event. The shared Home control refreshes every 100 ms and ends by stopping refresh, without a release frame. The controller owns the first-tick and release timing; the card adds no extra delay. Card gesture release cancels the admitted hold and lets that hold own its cleanup; a separate explicit STOP still sends the source STOP packets. Normal settings are one-shots; source nonrepeat controls use a 200 ms delay. RGB components are sent at 0/100/200 ms. Notify callbacks and pending commands are tied to the current connection session.

The selected side and posture, current music mode/EQ, RGB timer and user-owned working Hall targets survive an idle disconnect and controller replacement. Working targets belong to the selected user, posture and current measurements; changing those inputs invalidates the working edit while saved custom postures stay with their user. Raw helper targets retain their full 16-bit domain, including values outside an individual edit slider's range. Live bed feedback and connection/hold state are refreshed for each session.

A malformed saved posture requires an explicit valid posture selection before posture controls can move the bed. Malformed optional working/music/timer state is handled locally and cannot reset a valid side selection. Restoring preferences sends no BLE settings or movement frames.

HA deliberately cancels delayed writes on release/cancellation, always performs admitted movement cleanup, and separates saving from recall. The shipped app can retain a delayed write after release, suppress queued STOP on re-press, or recall on the release of a save gesture. Those hazards are not reproduced.

#### Notifications

The framer waits for `$` then CR, discards preceding noise and the entire coalesced suffix, and clears the buffer before parsing. It strips all characters other than ASCII digits/spaces, then splits literal spaces, retaining empty tokens. Supported token counts: 11, 16, 24, 31, 37, 38, 39, 42, 43, 50, 62 and 71. Count 43 emits two events.

The status sensor retains RGB/D/comfort/HSW fields and parse errors. Heat, massage, lift/calibration flags and the unidentified `field_1b` remain protocol state, not invented angle sensors. Completed stores survive later parse failures. Events are asynchronous names and read current state when delivered. Numeric consumers accept nonnegative signed-64-bit decimal values with arbitrarily many leading zeroes; actual overflow and empty fields fail in source order.

#### Services

The `adjustable_bed.motomotion` action manages named local users and postures. `dimensions` is `[height, buttocks_height, knee_height]` in centimetres. All must be finite. The Height number accepts 122 to 271 cm, the span of the app's pickers (140 to 220 cm, or 4 ft 0 in to 8 ft 11 in). The Upright, Recline, TV and Lie flat buttons each select that posture and move the bed to it in one press, as tapping a posture does in the app; they need the selected user's measurements or a saved custom posture. The Posture select only stores the choice and never moves the bed, so a scene can restore it safely; Recall posture then sends it. A posture becomes the selection, and its targets become available to Save posture, only once its frame has reached the bed. The four posture keys are `upright`, `recline`, `tv`, and `lay`. Fine-tuning targets require all five keys: head 0–863, base 0–3174, back 0–1454, lumbar 0–874, tilt 0–629. Generated head targets can reach 867; that source mismatch is preserved. Local custom saves do not program hardware memory. Switching user or posture invalidates unsent working targets; a save request must match the user and posture that own those targets.

#### Evidence

MotoMotion 3.1.9: its test vectors round-trip through the codec.

### MotoSleep and Power Bob family

**Status:** Partly tested (the original HHC models are tested; the other models need testing)

This integration follows the controller routing in the two shipped Android
apps. It does not treat every device using the shared HHC UUID as one universal
bed. The advertised local name selects the transport, motor layout, presets,
features, and STOP behavior.

- **Existing HHC support:** ✅ User tested
- **Expanded model matrix:** needs testing on hardware. Owners of these beds can help confirm
  them. The apps show what they send, but not how every firmware and actuator
  behaves.

#### Setup

Detection: a local name starting with `HHC`, a name of at least 14 characters
containing `HHC`, or an exact MOTO bed name selects the `motosleep` bed type.

Character positions in these sections are zero-based string indexes, matching
the apps' `localName[index]` expressions. For example, `HHC0069815CDEF` has `1`
at index 8 and `5` at index 9, which selects the Power Bob A15 panel.

- HHC names have 14 characters. Both apps read the same positions: 8 and 9 are
  the model, which selects the panel and its motors, and 10 to 13 are options.
  MotoSleep knows every Power Bob model and some more, with the same keys. See
  [models](#hhc-models).
- Home Assistant drives a model that Power Bob knows as Power Bob does. The models
  `E` to `J`, unknown models and names with `M` as character 11 follow MotoSleep.
  Unknown models get the app's default panel, One.
- Binary MOTO receivers use names beginning with the 14-character `MOTOB...` or `MOTOS...` names matching
  `^MOTO(B|S)(\d{2})(\w)([0-9])([BCD])([A-Za-f])(\w)(\w)(\w)`. Character 7
  selects the control page: WRS23ms, WRS14Dmm, WRS18ms, WRS14ms, WRS20ms, WRS16ms,
  WRC30Mms, WRS27ms, WRS20ms Swing, and WR219. Pages A and B select a
  headboard, and T selects a lift table. Other valid page letters open WRS23ms.
- Home Assistant retains the advertised spelling. Lowercase feature letters
  `a` through `f` encode additional combinations. Trailing zero bytes are ignored.
  A recognized packet name from a live connection is saved for that receiver.
  Each side of a pair can recover its own controls when a later scan only has
  a Bluetooth alias. The integration refreshes those controls when the
  receiver profile changes on reconnect.
- Malformed MOTO names receive no speculative controls. Manual configurations
  without a usable advertised name keep a conservative two-axis fallback (see
  [Legacy route](#legacy-route)).
- AUDIO and MotoAMP names are intentionally not bed controllers.

#### Controls

"All four presets" means Flat `$O`, Anti-snore `$R`, TV `$S` and Zero-G `$T`;
"memory" means recall `$U`/`$V` and save `$Z`/`$a`.

##### HHC Motor Control

| Command | Bytes | ASCII | Description |
|---------|-------|-------|-------------|
| Main head/back up | `24 4B` | `$K` | |
| Main head/back down | `24 4C` | `$L` | |
| Legs/feet up | `24 4D` | `$M` | |
| Legs/feet down | `24 4E` | `$N` | |
| Upper pair up | `24 50` | `$P` | Neck, tilt or lumbar, per [model](#hhc-models) |
| Upper pair down | `24 51` | `$Q` | |
| Lower pair up | `24 70` | `$p` | Lumbar, tilt, or head and feet together, per model |
| Lower pair down | `24 71` | `$q` | |
| Explicit motor STOP | `24 62` | `$b` | Sent when a motor is released |

The model decides which pair is which motor. The A15 panel selected by
`HHC0069815CDEF` has its lumbar motor on `$P/$Q`, not `$p/$q`
([issue #445](https://github.com/kristofferR/ha-adjustable-bed/issues/445)).

##### HHC models

First matching row wins. `x` is any character. Back is the apps' "Head" and Legs
their "Foot". The apps' own model list gives the same number of motors.

| Characters 8 and 9 | Panel | Motors besides Back `$K`/`$L` |
|---|---|---|
| `15`, `Ax` | A | Legs, Lumbar `$P`/`$Q` |
| `11` / `12` / `16` / other `1x` | One | none / Legs / Legs, Tilt / Neck, Legs |
| `46` | One | Legs, Tilt |
| `35`, `Cx` / `36` / `45` / `85` | D | Legs and Neck / Tilt / Lumbar / Tilt, each on `$P`/`$Q` |
| `41` / `43` / `44` / other `4x`, `Bx` | Four | none / Neck, Legs / Neck, Lumbar, Legs / Legs |
| `25` / `55` | Four | Lumbar `$P`/`$Q`, Legs / Neck, Legs, Tilt `$p`/`$q` |
| `95` / `96` / `97` / `98` | WR1140 | Legs, Tilt / Legs / Neck, Lumbar, Legs / Lumbar, Legs |
| `0x` | Zero | Legs, Head and feet `$p`/`$q`, Tilt |
| `21` / `23` / other `2x` | Two | none / Neck, Legs / Legs |
| `31` / `33` / `34` / other `3x` | Three | none / Neck, Legs / Neck, Lumbar, Legs / Legs |
| `65` / `75` | Three | Lumbar `$P`/`$Q`, Legs / Neck, Lumbar, Legs |
| `5x` / `6x` / `7x` / `8x` / `9x` | Five / Six / Seven / Eight / Nine | none / Legs / Legs / Legs / Legs |
| `Dx` | Six ZG | Legs |
| `Ex` / `Fx` | E / F | none / Legs |
| `Gx` / `Hx` | G / H | Legs, Lumbar `$p`/`$q` / Legs, Tilt `$p`/`$q` |
| `Ix` | I | none |
| `Jx` | J | Three binary rockers, numbered left to right |
| anything else | One | as `1x` |

- Unless the table says otherwise, Neck and Tilt are `$P`/`$Q` and Lumbar is `$p`/`$q`.
- On panel A, `H` as character 13 moves Lumbar to `$p`/`$q`. On panel D, `H` as
  character 12 or 13 does that to its third motor.
- The third and fourth motor of some models were first released as `auxiliary`,
  `auxiliary_1`, `auxiliary_2` or, on panel Zero, `lumbar`. They show the app's
  name, but actions such as `timed_move` still take that key.
- Versions before this table offered some motors that the app does not draw on a
  model. Existing setups keep them; new setups have them disabled.

##### HHC Presets and Memory

| Command | Bytes | ASCII |
|---------|-------|-------|
| Home/Flat | `24 4F` | `$O` |
| Anti-Snore | `24 52` | `$R` |
| TV | `24 53` | `$S` |
| Zero-G | `24 54` | `$T` |
| Memory 1 recall | `24 55` | `$U` |
| Memory 2 recall | `24 56` | `$V` |
| Save Memory 1 | `24 5A` | `$Z` |
| Save Memory 2 | `24 61` | `$a` |

##### HHC Light, Massage and Other

| Command | Bytes | ASCII | Description |
|---------|-------|-------|-------------|
| Light toggle | `24 41` | `$A` | |
| Head massage | `24 43` | `$C` | Standard panels |
| Foot massage | `24 42` | `$B` | Standard panels |
| Massage stop | `24 44` | `$D` | |
| Extended head intensity up | `24 47` | `$G` | |
| Extended head intensity down | `24 48` | `$H` | |
| Extended foot intensity up | `24 45` | `$E` | |
| Extended foot intensity down | `24 46` | `$F` | |
| Extended head massage toggle | `24 4A` | `$J` | PanelZero equivalent of `$C` |
| Extended foot massage toggle | `24 49` | `$I` | PanelZero equivalent of `$B` |
| Save Anti-snore | `24 57` | `$W` | Panel E only |

> [!WARNING]
> Earlier versions of this document listed `$Y`/`$X`/`$W` as Save Zero-G, Save
> TV and Save Anti-Snore, `$z` as a sync toggle, `$J`/`$I` as head/foot massage
> off, and `$P`/`$p` as neck/lumbar on every bed. The apps show `$W` is
> only Panel E's key and `$X`/`$Y` are not sent by any profile.
> `$z` is not a sync toggle: MotoSleep's wrapped path drops it, Power Bob sends
> it before its light settings, and sync uses the numeric MainPanel frames below.

On panel E, holding the light key starts the app's save mode. The snore key then
sends `$W`, which stores the current position for Anti-snore.

##### Numeric frames (RGB, timer and sync)

- Both apps scale each RGB component from 0..255 to 0..120. Red, green, and
  blue use decimal selectors `00315`, `00316`, and `00317`, with 20 ms between
  writes. The apps write `$z` before each channel, also 20 ms apart.
- The selector comes before the value, A(selector,value). Values are five
  decimal digits.
- Both XOR the decimal digits and append a five-digit decimal checksum plus
  `R\r`, after a `$#` prefix. Example (red 255): `$#003150012000004R\r`.
- RGB channels are absolute: a non-zero color turns the LEDs on and three zero
  channels turn them off. On RGB profiles, the light entity uses them for on and
  off and never sends `$A`. Power Bob keeps `$A` as a separate **Toggle light**
  button, because its app shows the remote light button beside the RGB page.
- Power Bob's motion sensor timer sends `$z`, then register `00319` with the
  seconds 50 ms later, A(319,seconds): 0 (Off) to 540. 30 s is
  `$#003190003000008R\r`.
- MotoSleep's MainPanel sync frame is `$#` + opcode + `00000` + checksum +
  `R\r`, A(opcode,0): enable sends `00012` (`$#000120000000003R\r`), disable
  sends `00015` (`$#000150000000004R\r`).

#### Timing

- Movement actions repeat at 100 ms while active (the configured motor pulse
  count bounds a Home Assistant cover movement).
- Power Bob sends its first movement pulse after the first 100 ms interval; it
  does not send an immediate pulse on press.
- A motor's release sends `$b` five times at 0, 30, 60, 90, and 120 ms on every
  panel. The apps leave it out for one key, Tilt down (`$Q`) on panel Zero; Home
  Assistant sends it there too.
- Presets, memory, light toggle, and massage actions are single writes.
- The STOP schedule uses a fresh cancel event so cancellation cannot suppress it.

> [!NOTE]
> Older documentation described HHC movement as one command per press and a
> `$b` STOP sent 3 times with a 50 ms delay. The apps and the current
> code use the schedule above.

#### Evidence

Based on MotoSleep 5.1.5 and 5.1.7 and Power Bob 2.0.3; the legacy route sends the pre-v5
controller's frames. See [Analysis provenance](#analysis-provenance).

### MotoSleep

**App:** [MotoSleep](https://play.google.com/store/apps/details?id=com.HHC.MotoSleep) 5.1.7 (`2026092801`), `com.HHC.MotoSleep`

**Status:** Partly tested (the original HHC models are tested; the other profiles and MOTO binary pages need testing)

Behaves as the [MotoSleep and Power Bob family](#motosleep-and-power-bob-family), except as below.

#### Setup

##### HHC panels

[Models](#hhc-models) says which model gets which panel. Names with `M` as
character 11 wrap a key such as `$K` as `$#$KR\r`. MotoSleep writes with response.
Its models E to J and the wrapped names also have [Power Bob's
Settings](#power-bob-light-settings), which that app opens for every HHC name.
Wrapped names leave out its `$z`.

| Panel | Presets and memory | Light, massage, extras |
|---|---|---|
| E | Flat, anti-snore | `$A`; save Anti-snore `$W` |
| F, G, H | All four, memory | `$A`; massage `$C`/`$B`/`$D` and Cycle massage mode; sync |
| Seven | Flat, memory 1, and either memory 2 or Zero gravity | `$A`; head massage and stop, with foot massage on supported names |
| I, J | None | None |
| Any other, with wrapped keys | As for [Power Bob](#power-bob) | As for Power Bob; WR1140, Five New and Six New also sync |

- MotoSleep has no light page for names with `B` as character 10, the colour wheel,
  brightness and motion sensor timer for `D`, and only the timer for the rest. The
  others keep the color light that earlier releases offered; it may do nothing.
  Its color steps are 100 ms apart, Power Bob's 20 ms.
- Panel J exposes three numbered rockers with command pairs `0002/0001`,
  `000A/0005` and `0008/0004`, in remote order.
- WR1140 secondary 7 exposes Neck. Secondary 5 uses the same `$P/$Q` pair for
  Tilt. Secondaries 6 and 8 omit that pair. WR1140 and the other HHC memory
  panels have separate Save and Recall actions. Saving a position leaves
  the bed where it is.
- Seven shows Zero gravity in place of memory 2 when character 13 is `Z`.
  Character 12 `H` removes the foot massage control. Head massage and
  massage stop are available in both layouts. Letting go of a short Zero
  gravity press sends three recall frames. Cancelling a press or letting
  its lease expire ends the refresh.

##### MOTO binary pages

**MOTO binary status:** needs testing on hardware

WRS and WRC bed pages have Flat `0x800E`, Anti-snore `0x8009`, TV `0x800A`,
Zero-G `0x800B`, memory recall `0x800C`/`0x800D` and save `0x811D`/`0x811E`.
The Save position buttons for named presets require confirmation. Motor
labels follow each page's app buttons.

<!-- generated:motosleep-pages -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Page character | Motors (up/down) | Memory slots | Special controls | Preset saves |
|---|---|---|---|---|
| `0` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, head `0x0020`/`0x0010`, lumbar `0x0080`/`0x0040`, feet `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `1` | back `0x0020`/`0x0010`, legs `0x0200`/`0x0100`, head `0x0002`/`0x0001` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c` |
| `2` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, lumbar `0x0080`/`0x0040`, feet `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `3` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, feet `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `4` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, head `0x0020`/`0x0010`, lumbar `0x0080`/`0x0040`, feet `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `5` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, feet `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `6` | neck `0x0020`/`0x0010`, back `0x0002`/`0x0001`, lumbar `0x0080`/`0x0040`, legs `0x0008`/`0x0004` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c`, flat `0x811f` |
| `7` | back `0x000a`/`0x0005`, legs `0x00a0`/`0x0050`, lumbar `0x0200`/`0x0100` | 2 | — | anti snore `0x811a`, tv `0x811b`, zero g `0x811c` |
| `8` | back `0x0002`/`0x0001`, legs `0x0200`/`0x0100`, head `0x0020`/`0x0010`, lumbar `0x0080`/`0x0040`, feet `0x0008`/`0x0004` | 1 | Swing `0x8014` | anti snore `0x811a`, tv `0x811b`, zero g `0x811c` |
| `9` | back `0x000a`/`0x0005`, lumbar `0x0200`/`0x0100`, legs `0x00a0`/`0x0050`, head tilt `0x9031`/`0x9032`, lift `0x9033`/`0x9034`, foot tilt `0x9035`/`0x9036` | 0 | Swing `0x9089`, Head and foot massage, 10, 20, 30 min timer | — |
| `A` | — | 0 | Fan cycle (0, 200, 255) | — |
| `B` | — | 0 | Fan cycle (2000, 14, 0) | — |
| `T` | lift `0x0008`/`0x0004` | 0 | — | — |
<!-- /generated -->

#### Controls

##### MOTO Binary Commands

Every command is B(command,data). Model profiles select the exposed axes from
the exact app page controls, including WRC30M neck/back/lumbar/foot axes and
WR219's distinct motor values. Common fixed commands include:

| Function | Command |
|----------|---------|
| Standard head/back up/down | `0x0002` / `0x0001` |
| Standard legs up/down | `0x0008` / `0x0004` |
| MotoB/Swing legs up/down | `0x0200` / `0x0100` |
| MotoS back up/down | `0x0020` / `0x0010` |
| Anti-snore, TV, zero gravity | `0x8009`, `0x800A`, `0x800B` |
| Memory 1, memory 2, flat | `0x800C`, `0x800D`, `0x800E` |
| Save memory 1/2 | `0x811D`, `0x811E` |
| WRS20 Swing | `0x8014` |
| WR219 flat, swing | `0x5555`, `0x9089` |
| Normal release | `0x0000` / data `0x0000` |
| WR219 upper/lower tilt and lift on let-go | `0x9088` / data `0x0001` |
| Headboard fan and light | `0x8120` then `0x8121` for fan, `0x88c4` for light |
| Page LED toggle and buffer clear | `0x812e` then `0x8129` |
| MOTO alarm | `0x8444` with minutes until the selected time plus one |

#### Timing

MOTO and MotoSleep HHC rockers start on the first 100 ms
tick. Card holds use a renewable command lease. An enabled MOTO release sends
six frames, beginning immediately and continuing at 100 ms intervals. WR219
uses `0x9088/0x0001` on normal release of head tilt, lift and foot tilt. STOP
and cancellation use the zero frame, as do the other rockers. Shared WRS
head and leg controls and the LiftTable have fixed STOP permission. The
other WRS, WRC30Mms and WR219 rockers use the receiver's STOP feature once
status arrives. WR1140 text rockers release with five `$b` frames at 30 ms
intervals. Held HHC preset recall stops refreshing when the press ends.

Timed holds admit refreshes only before the requested deadline and release
as soon as the Bluetooth write lane is available. On an ESPHome proxy, a
write already sent may take longer to settle because replies identify the
receiver and characteristic rather than the individual request.
If its reply times out, the integration can still attempt Stop on the original
link. Further movement requires that link to be torn down.

##### Sound and feedback

HHC names with `M` at index 11 have four sound sliders. A mode change sends
volume, treble, bass and sound vibration in one write. It uses the last sent
volume, including after the Bluetooth link reconnects. Treble and bass edits
are available in Custom mode.

On binary MOTO receivers the Speaker feature enables amplifier buttons.
Volume plus sends `88bc` and minus sends `88bd` on both the vertical and
horizontal layouts. Pages other than A also offer the speaker light key.
Amplifier rockers send one buffer clear followed by the selected action.
WRS23ms has a second volume control in its main panel. The six WRS vibration
pages use the reported mode and head, foot and sound vibration levels to
choose their next level. WR219 reads the latest head or foot level when
the massage write is due. Its foot massage press ends with six zero
frames. Its timer offers 10, 20 or 30 minutes.

<!-- generated:motosleep-sound -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| HHC sound mode | Treble | Bass | Sound vibration |
|---|---|---|---|
| Custom | 11 | 11 | 11 |
| Vocal | 15 | 19 | 17 |
| Cinema | 18 | 16 | 15 |
| Entertainment | 10 | 5 | 5 |

| MOTO speaker key | Frame after buffer clear |
|---|---|
| Treble up | `24 23 88 B8 00 00 30 41 0D` |
| Treble down | `24 23 88 B9 00 00 31 41 0D` |
| Bass up | `24 23 88 BA 00 00 32 41 0D` |
| Bass down | `24 23 88 BB 00 00 33 41 0D` |
| Music volume up | `24 23 88 BC 00 00 34 41 0D` |
| Music volume down | `24 23 88 BD 00 00 35 41 0D` |
| Sound vibration up | `24 23 88 BE 00 00 36 41 0D` |
| Sound vibration down | `24 23 88 BF 00 00 37 41 0D` |
| Toggle speaker power | `24 23 88 C0 00 00 48 41 0D` |
| Pair speaker | `24 23 88 C1 00 00 49 41 0D` |
| Pair speaker, double tap | `24 23 88 C3 00 00 4B 41 0D` |

Speaker controls start with `24 23 81 29 00 00 A8 41 0D`.

| WRS vibration control | First command in level bank |
|---|---|
| Head (DC motor) | `0x82dc` |
| Foot (DC motor) | `0x8340` |
| Head (vibrator) | `0x8408` |
| Foot (vibrator) | `0x8412` |
| Sound vibration | `0x8214` |

| Massage control | Frame |
|---|---|
| HHC F/G/H mode | `24 23 82 E2 00 00 60 41 0D` then `24 23 81 29 00 00 A8 41 0D` |
| WR219 timer, 10 min | `24 23 81 34 02 58 EF 41 0D` |
| WR219 timer, 20 min | `24 23 81 34 04 B0 01 41 0D` |
| WR219 timer, 30 min | `24 23 81 34 07 08 BA 41 0D` |
<!-- /generated -->

MOTO status reports provide headboard fan and light state, WRS vibration
levels, and the configured alarm where available. No motor angles are reported.
The fan button selects the next speed from the receiver’s last report. Pressing
it again before a new report repeats the same request. The two headboard models
use different speed ranges and cycle orders.
On toggle-only headboards, turning the light on or off requires power feedback
from the current link. The explicit toggle is available as soon as the link is
connected.

### Power Bob

**App:** [Power Bob for Adjustable Bed](https://play.google.com/store/apps/details?id=com.HHC.PowerBob) 2.0.3 (`2025061101`), `com.HHC.PowerBob`

**Status:** Not yet tested

Behaves as the [MotoSleep and Power Bob family](#motosleep-and-power-bob-family), except as below.

#### Setup

##### HHC panels of both apps

[Models](#hhc-models) says which model gets which panel. Raw keys, written
without response. Where the apps differ, Home Assistant offers what either one
shows. Light settings are separate from the panel; see
[Light settings](#power-bob-light-settings).

| Panel | Presets and memory | Light and massage |
|---|---|---|
| A | All four, memory | `$A` only, no RGB |
| D | Flat, memory; all four on model `36` | `$A`; massage `$C`/`$B`/`$D`, except on model `36` |
| Four, WR1140 | All four, memory | `$A`; massage `$C`/`$B`/`$D` |
| Zero | Flat, memory | `$A`; massage `$J`/`$I`, `$G`/`$H`, `$E`/`$F` |
| One | Flat; model `46` as panel Four | None |
| Two | Flat, memory | `$A`; massage `$C`/`$B`/`$D` |
| Three | All four, memory | `$A` |
| Five | Flat | None |
| Six | Flat; Zero-G too with `I` as character 13 | None |
| Seven | Flat, memory; Zero-G too with `Z` as character 13 | `$A` only, no RGB; massage `$C`/`$B`/`$D` |
| Eight | All four, memory | `$A` only, no RGB |
| Nine | Flat | None |
| Six ZG | Zero-G | None |

- Short HHC names that select Power Bob Panel Eight retain Home as `$O`. A
  user-confirmed device uses this shared command, matching the
  MotoSleep 5.1.5 PanelEight action even though Power Bob 2.0.3 does not render
  that action on its separate Panel Eight
  ([issue #468](https://github.com/kristofferR/ha-adjustable-bed/issues/468)).
- The same user-confirmed Panel Eight hardware exposes its under-bed light as
  the root `$A` toggle. It does not support the generic Power Bob RGB settings,
  so Home Assistant keeps the toggle button and does not expose RGB controls
  ([issue #470](https://github.com/kristofferR/ha-adjustable-bed/issues/470)).
- A reported Panel Seven bed has a single-colour light that ignores the RGB
  settings, so Home Assistant sends the root `$A` toggle and exposes no RGB
  controls. The reporter confirmed the toggle on 5.0.1
  ([issue #973](https://github.com/kristofferR/ha-adjustable-bed/issues/973)).
- A Panel A15 bed (Motomotion CB18B-CH13C, `HHC4197815CDEF`) has a
  single-colour light that ignores the RGB settings. The root `$A` toggle is
  user-confirmed to switch it, so Home Assistant exposes no RGB controls.

##### Power Bob light settings

Whatever the profile, the app's Settings adds one light page once connected:

| Character 10 | Page | Home Assistant |
|---|---|---|
| `D` (uppercase) | Night | **Motion sensor timer** |
| Anything else | Mood | RGB light with brightness, **Light level** and **Motion sensor timer** |

The timer is 0–540 seconds, and 0 is Off. Brightness scales the three colour
channels, as the app's brightness slider does. Profiles with `$A` keep it as the
**Toggle light** button on both pages, as the app's remote does. The Mood page
shows that the app reaches the colour settings, not that the light has colour:
the reported Panel A15, Panel Seven and Panel Eight beds have Mood names but
single-colour lights, so they get the **Toggle light** button and the timer,
without RGB.

##### Power Bob status, clock and alarm

Power Bob subscribes to FFE1. A notification that contains `$` starts a report,
and a later notification ends it at its first CR, so one notification never
both starts and ends a report. The report is split on spaces:

| Tokens | Red, green, blue, timer | Alarm hour, minute, strength |
|---|---|---|
| 39 or 71 | 18, 19, 20, 30 | None |
| 75 | 28, 29, 30, 54 | 8, 9, 11 |

Colour channels are 0–120 and scale to 0–255 by ×2.125, capped at 255. The
timer is capped at 540 seconds. The app reads these only when a settings page
opens, so Home Assistant uses a report to fill in values it does not know yet,
for example after a restart. Values Home Assistant sent itself stay, because a
report can describe the bed before or during that write.

Names with an uppercase `E` at index 11 add the clock and alarm:

- 500 ms after connecting, Home Assistant sends `$z`, then the local time as
  unpadded hour, minute and second followed by `1100`, in an `A` record:
  07:05:09 is `$#759110000011A\r`. **Sync clock** sends the same frames.
- The alarm takes a time and a strength of Off, 1 or 2, through the shared
  `set_alarm` action. It sends `$z`, then 50 ms later the time as `HHMM00`
  followed by `0017` (Off), `0118` (strength 1) or `0219` (strength 2):
  06:30 at strength 2 is `$#063000021900015R\r`. Turning the alarm off without
  a time keeps the last known alarm time, or 00:00 as the app does.
- **Alarm time** and **Alarm strength** show the last alarm sent or reported.

### Legacy route

**Status:** Not yet tested (the fallback for manual entries without a usable advertised name)

Behaves as the [MotoSleep and Power Bob family](#motosleep-and-power-bob-family), except as below.

#### Setup

Manual configurations created before model routing had no reliable local name.
Any name that selects neither app keeps their prior two-axis behavior, without
speculative auxiliary, massage, light, memory, or sync entities.

#### Controls

Back `$K`/`$L`, legs `$M`/`$N`, Flat `$O` and STOP `$b`, each wrapped as
`$#$KR\r` and written with response. STOP follows the MotoSleep HHC release
schedule.

### Bedgear

**App:** [Bedgear](https://play.google.com/store/apps/details?id=com.Bedgear.AdjustableBed) 2.0.1 (`2024031901`), `com.Bedgear.AdjustableBed`

**Status:** Not yet tested

#### Setup

Choose **Bedgear app** during setup and enter the exact Bluetooth local name.
Configure can update that name. Eligible names contain uppercase `HHC` anywhere
and have exactly 14 UTF-16 code units. Case matters. The advertised name adds
Bedgear as an app candidate; it does not replace an existing MotoSleep route.
Manual model titles do not select a protocol.

The primary layout and feature gates are independent. Name index 10 other than
`B` enables the light shutdown timer; `D` also enables RGB and brightness.
Index 11 `E` enables alarm settings, while `M` wraps short commands,
suppresses the query and opens the music page. Index 13 `X` enables
synchronization settings. These indices are zero-based UTF-16 positions.

GATT selection matches uppercase UUID strings containing `FFE0` and `FFE1`.
The last matching characteristic receives writes, without response. Every
matching characteristic is subscribed. HA/Bleak manages CCCD and Bluetooth
connection retries. No application PIN, authentication or startup query is sent.

<!-- generated:bedgear-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Panel selector example (name[8:10]) | Layout | Motor zones | Memory slots | Presets |
|---|---|---|---|---|
| 15 | PanelA | head, foot, lumbar | 2 | flat, anti_snore, tv, zero_g |
| 35 | PanelD | head, foot, neck | 2 | flat |
| E1 | PanelE | actuator | 0 | flat, anti_snore |
| 81 | PanelEight | head, foot | 2 | flat, anti_snore, tv, zero_g |
| 51 | PanelFive | actuator | 0 | flat |
| 44 | PanelFour | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
| 91 | PanelNine | head, foot | 0 | flat |
| 13 | PanelOne | neck, head, foot | 0 | flat |
| 71 | PanelSeven | head, foot | 2 | flat |
| 61 | PanelSix | head, foot | 0 | flat |
| D1 | PanelSixZG | head, foot | 0 | zero_g |
| 34 | PanelThree | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
| 23 | PanelTwo | neck, head, foot | 2 | flat |
| 01 | PanelZero | head, foot, combined, tilt | 2 | flat |
| 97 | WR1140 | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
<!-- /generated -->

#### Controls

Motor covers expose the selected head, foot, neck, lumbar, tilt, combined or
single-actuator controls. The card supports renewable holds; `timed_move` gives
a finite movement. Presets, memory recall and memory save appear only on layouts
that provide them. Buttons expose light toggle and the layout's massage controls.
SixZG has a Zero-G preset without an guessed Flat action. There are no measured
motor positions or absolute seeks.

Names with `M` at index 11 also get the app's music page: **Music volume**,
**Music treble**, **Music bass** and **Music massage strength** (0–22) and a **Sound mode** select
(Custom, Vocal, Cinema, Entertainment). Treble and bass change only in Custom.
Choosing a mode sends the current volume and that mode's treble, bass and
vibration in one write. Vibration changed in a mode stays with that mode for
the session. The values are what Home Assistant sent, not readback.
Custom's treble, bass and vibration are kept across connections and
restarts, as the app keeps them on the phone. A mode is sent only when the
Bluetooth connection can carry its four levels in one write; otherwise the
change is refused.

<!-- generated:bedgear-sound -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Frame |
|---|---|
| Volume 22 | `24 23 4D 32 32 0D 52 0D` |
| Treble 22 | `24 23 54 32 32 0D 52 0D` |
| Bass 22 | `24 23 42 32 32 0D 52 0D` |
| Vibration 22 | `24 23 56 32 32 0D 52 0D` |
| Initial custom sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 31 0D 24 23 42 31 31 0D 24 23 56 31 31 0D 52 0D` |
| Initial vocal sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 30 0D 24 23 42 30 35 0D 24 23 56 30 35 0D 52 0D` |
| Initial cinema sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 38 0D 24 23 42 31 36 0D 24 23 56 31 35 0D 52 0D` |
| Initial entertainment sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 35 0D 24 23 42 31 39 0D 24 23 56 31 37 0D 52 0D` |
<!-- /generated -->

The layout selector gives pair rules priority: 15, then 35/45/85, then index 8
`4` or 25/55, then 95–98, then 65/75, then single-character layout rules.
One/Two accept head or head+foot or neck+head+foot. Three/Four additionally use
source-selected lumbar/tilt arrays. No hidden axis is exposed merely because
its command appears in a switch branch.

<!-- generated:bedgear-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Plain bytes | M-name bytes | Press | Release |
|---|---|---|---|---|
| head up | `24 4B` | `24 23 24 4B 52 0D` | 100 ms refresh | stop |
| head down | `24 4C` | `24 23 24 4C 52 0D` | 100 ms refresh | stop |
| foot up | `24 4D` | `24 23 24 4D 52 0D` | 100 ms refresh | stop |
| foot down | `24 4E` | `24 23 24 4E 52 0D` | 100 ms refresh | stop |
| lumbar up | `24 50` | `24 23 24 50 52 0D` | 100 ms refresh | stop |
| lumbar down | `24 51` | `24 23 24 51 52 0D` | 100 ms refresh | stop |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | 100 ms refresh | fallback |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | 100 ms refresh | fallback |
| preset tv | `24 53` | `24 23 24 53 52 0D` | 100 ms refresh | fallback |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | 100 ms refresh | fallback |
| memory 1 | `24 55` | `24 23 24 55 52 0D` | 100 ms refresh | none |
| memory 2 | `24 56` | `24 23 24 56 52 0D` | 100 ms refresh | none |
| light toggle | `24 41` | `24 23 24 41 52 0D` | once | none |
| neck up | `24 50` | `24 23 24 50 52 0D` | 100 ms refresh | stop |
| neck down | `24 51` | `24 23 24 51 52 0D` | 100 ms refresh | stop |
| massage head | `24 43` | `24 23 24 43 52 0D` | once | none |
| massage foot | `24 42` | `24 23 24 42 52 0D` | once | none |
| massage stop | `24 44` | `24 23 24 44 52 0D` | once | none |
| actuator up | `24 4B` | `24 23 24 4B 52 0D` | 100 ms refresh | stop |
| actuator down | `24 4C` | `24 23 24 4C 52 0D` | 100 ms refresh | stop |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | 100 ms refresh | none |
| lumbar up | `24 70` | `24 23 24 70 52 0D` | 100 ms refresh | stop |
| lumbar down | `24 71` | `24 23 24 71 52 0D` | 100 ms refresh | stop |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | 100 ms refresh | none |
| preset tv | `24 53` | `24 23 24 53 52 0D` | 100 ms refresh | none |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | 100 ms refresh | none |
| combined up | `24 70` | `24 23 24 70 52 0D` | 100 ms refresh | stop |
| combined down | `24 71` | `24 23 24 71 52 0D` | 100 ms refresh | stop |
| tilt up | `24 50` | `24 23 24 50 52 0D` | 100 ms refresh | stop |
| tilt down | `24 51` | `24 23 24 51 52 0D` | 100 ms refresh | fallback |
| massage head up | `24 47` | `24 23 24 47 52 0D` | 100 ms refresh | fallback |
| massage head down | `24 48` | `24 23 24 48 52 0D` | 100 ms refresh | fallback |
| massage head stop | `24 4A` | `24 23 24 4A 52 0D` | 100 ms refresh | fallback |
| massage foot up | `24 45` | `24 23 24 45 52 0D` | 100 ms refresh | fallback |
| massage foot down | `24 46` | `24 23 24 46 52 0D` | 100 ms refresh | fallback |
| massage foot stop | `24 49` | `24 23 24 49 52 0D` | 100 ms refresh | fallback |
<!-- /generated -->

#### Timing

<!-- generated:bedgear-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Behavior | Value |
|---|---|
| First held tick and interval | 100 ms, no immediate write |
| Motor STOP | 5 writes, 30 ms apart |
| Short up, fewer than five ticks and no custom up | 3 extra writes, 100 ms apart |
<!-- /generated -->

Motor releases use STOP except Zero tilt-down, whose normal short up can repeat
the movement command and whose cancellation only ends refresh. Presets use their
own release policy. Memory recalls and LCD presets end refresh without a STOP;
classical presets and Zero massage buttons can use the short-up fallback.

The first-tick delay above applies to renewable card gestures. Finite Home
Assistant holds send their first pulse immediately, then refresh at 100 ms
intervals within the requested duration. This keeps short memory and motor
actions usable despite event-loop wake latency. Expired queued pulses are
discarded; the captured gesture still owns its normal release policy.

HA serializes commands. Each action captures its BLE session, so cancellation,
reconnection or controller replacement cannot send delayed writes on a new link.
The RGB transaction captures one requested color and completes in source order;
it avoids the app's overlapping mutable timer chains. No phone timer or local
LCD animation is exposed as a measured bed value.

#### Notifications

Only received RGB, light minutes, alarm time/strength and bind/synchronization
fields become state. Disconnect clears them. The receiver preserves the source's
first-chunk CR deferral, pre-CR byte removal, dollar-suffix buffering and literal
space splitting. HA bounds the buffer and rejects malformed numeric projections.
The app emits its `OK` event only for a successful 39-token response; this is not
an acknowledgement for a particular command. Other known response lengths are
44, 71 and 75 tokens.

#### Services

`adjustable_bed.bedgear` accepts `device_id`, optional physical `side`, and:

| Operation | Parameters and behavior |
| --- | --- |
| `rgb` | `rgb: [red, green, blue]` (0–255), `brightness` (0–1). Brightness scales the channels before 0–120 conversion. Red below 10, green/blue below 30 become zero. Sends red, green, then blue with the source queries and delays. |
| `light_timer` | `minutes: 0..1439`. Zero disables shutdown; 10 is the app's on-switch value. This is minutes, not brightness. |
| `sync_mode` | `wired: false` selects wireless, true wired. Requires `confirm: true`. This is bed synchronization, not Bluetooth pairing or network membership. |
| `toggle_sync` | Requires a received available bind state. The current active/inactive state selects the source command. |
| `save_memory` | `slot: 1..2`, subject to layout. Optional `recall_on_release: true` sends recall after save, matching the source's up-before-rebuild branch. |
| `save_snore` | Panel E only, sends save without a release recall. Use the separate held anti-snore preset to recall. |

Set the alarm with `set_alarm`: `time`, `enabled` and optional
`massage_intensity` 1 or 2 (the alarm strength); disabling sends strength 0
with the time the bed reported, when it has reported one.
The alarm gate is name character 11 `E`. There is no weekday or repeat
parameter.

Memory saves default to save only. Panel E snore save has no release-send branch.
HA does not reproduce a race against a Flutter widget rebuild. Synchronization does not select another Bluetooth
address; independent paired beds retain HA's normal physical-side routing.

#### Evidence

Bedgear 2.0.1 frames match the shared HHC codec byte for byte,
including six-plus-four-digit alarm fields. All selected layouts have their own
Bedgear profile rules. The app does not confirm physical movement,
STOP completion or firmware compatibility. External owners can
qualify those behaviors with timestamps, GATT details and physical observations.


### L2 Motion

**App:** [Leon's L2Motion](https://play.google.com/store/apps/details?id=com.leon.l2motion)

**Status:** Not yet tested

#### Setup

Choose **L2 Motion app** for beds controlled by Leon's L2Motion app. Setup and
Reconfigure ask for the bed's exact Bluetooth name, which decides the controls;
there are no motor or massage questions. A combined bed keeps each side's name.

Choose **L2 Motion app** and enter the original Bluetooth name exactly, including case.
Names contain `HHC` and have exactly fourteen UTF-16 units. Display renames do not
change the layout. Matching names are app candidates; choose the app actually used
with the bed. Each physical side keeps its own name when combining two entries.

The service UUID is selected by an uppercase substring match for `FFE0`, and all
characteristics matching `FFE1` are subscribed. Writes use the actual last matching
characteristic with no response. No application handshake or startup write is sent.

#### Controls

The name selects the layout, axes, memory capacity, presets and massage
controls below. A shared UUID does not grant another app's controls.

<!-- generated:l2motion-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Name selector example | Layout | Motor zones | Memory slots | Presets |
|---|---|---|---|---|
| 15 | PanelA | head, foot, lumbar | 2 | flat, anti_snore, tv, zero_g |
| 35 | PanelD | head, foot, neck | 2 | flat |
| E1 | PanelE | head | 0 | flat, anti_snore |
| 81 | PanelEight | head, foot | 2 | flat, anti_snore, tv, zero_g |
| 51 | PanelFive | head | 0 | flat |
| 44 | PanelFour | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
| 91 | PanelNine | head, foot | 0 | flat |
| 13 | PanelOne | neck, head, foot | 0 | flat |
| 71 | PanelSeven | head, foot | 2 | flat |
| 61 | PanelSix | head, foot | 0 | flat |
| D1 | PanelSixZG | head, foot | 0 | zero_g |
| 34 | PanelThree | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
| 23 | PanelTwo | neck, head, foot | 2 | flat |
| 01 | PanelZero | head, foot, combined, tilt | 2 | flat |
| 97 | WR1140 | neck, head, lumbar, foot | 2 | flat, anti_snore, tv, zero_g |
<!-- /generated -->

<!-- generated:l2motion-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Plain bytes | M-name bytes | Press | Release |
|---|---|---|---|---|
| head up | `24 4B` | `24 23 24 4B 52 0D` | Periodic | stop |
| head down | `24 4C` | `24 23 24 4C 52 0D` | Periodic | stop |
| foot up | `24 4D` | `24 23 24 4D 52 0D` | Periodic | stop |
| foot down | `24 4E` | `24 23 24 4E 52 0D` | Periodic | stop |
| lumbar up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| lumbar down | `24 51` | `24 23 24 51 52 0D` | Periodic | stop |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic | fallback |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic | fallback |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic | fallback |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic | fallback |
| memory 1 | `24 55` | `24 23 24 55 52 0D` | Periodic | none |
| memory 2 | `24 56` | `24 23 24 56 52 0D` | Periodic | none |
| light toggle | `24 41` | `24 23 24 41 52 0D` | Completed tap | none |
| neck up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| neck down | `24 51` | `24 23 24 51 52 0D` | Periodic | stop |
| massage head | `24 43` | `24 23 24 43 52 0D` | Once on press | none |
| massage foot | `24 42` | `24 23 24 42 52 0D` | Once on press | none |
| massage stop | `24 44` | `24 23 24 44 52 0D` | Once on press | none |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic | none |
| lumbar up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| lumbar down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic | none |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic | none |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic | none |
| combined up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| combined down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| tilt up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| tilt down | `24 51` | `24 23 24 51 52 0D` | Periodic | fallback |
| massage head up | `24 47` | `24 23 24 47 52 0D` | Periodic | fallback |
| massage head down | `24 48` | `24 23 24 48 52 0D` | Periodic | fallback |
| massage head stop | `24 4A` | `24 23 24 4A 52 0D` | Periodic | fallback |
| massage foot up | `24 45` | `24 23 24 45 52 0D` | Periodic | fallback |
| massage foot down | `24 46` | `24 23 24 46 52 0D` | Periodic | fallback |
| massage foot stop | `24 49` | `24 23 24 49 52 0D` | Periodic | fallback |
<!-- /generated -->

Toggle light sends a completed tap only. Save position actions save directly,
without arming a subsequent action or automatically recalling it. The single-axis
anti-snore layout also has **Save anti-snore position**. The phone's programming
gesture can recall after saving only when its current widget still permits that
release; a rebuild that clears programming suppresses the recall. HA saves
directly and does not assume the phone's widget state or rebuild order.

The lighting page is available unless name character 10 is `B`. Color and brightness
are unavailable when character 11 is `D`, while the light timer remains available.
RGB changes scale the selected channels by brightness, then apply the channel
thresholds. **Light timer** sends minutes immediately and shows received timer
minutes. Incoming values can exceed the range accepted for setting the timer.

Character 11 `M` enables sound controls and letter wrapping. Volume and vibration
remain adjustable in every sound mode; treble and bass can be changed only in
Custom. Choosing a mode sends the current volume and that mode's current treble,
bass and vibration together. Changed vibration survives switching away and back
within the session. Sound controls show successfully sent intent, not readback;
local unsent drafts are never entities.
Custom's treble, bass and vibration are kept across connections and
restarts, as the app keeps them on the phone. A mode is sent only when the
Bluetooth connection can carry its four levels in one write; otherwise the
change is refused.

<!-- generated:l2motion-auxiliary -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Value or frame |
|---|---|
| First periodic tick and interval | 100 ms |
| Motor release | 5 writes, 30 ms apart |
| Short normal-UP filler | 3 writes, 100 ms apart |
| Red / green / blue at full scale | `24 23 30 30 33 31 35 30 30 31 32 30 30 30 30 30 34 52 0D`; `24 23 30 30 33 31 36 30 30 31 32 30 30 30 30 30 37 52 0D`; `24 23 30 30 33 31 37 30 30 31 32 30 30 30 30 30 36 52 0D` |
| Light timer, 10 minutes | `24 23 30 30 33 31 39 30 30 30 31 30 30 30 30 31 30 52 0D` |
| Synchronization on / off | `24 23 30 30 30 31 32 30 30 30 30 30 30 30 30 30 33 52 0D`; `24 23 30 30 30 31 35 30 30 30 30 30 30 30 30 30 34 52 0D` |
| Wireless / wired synchronization | `24 23 33 33 30 34 39 30 30 30 30 30 30 30 30 31 33 52 0D`; `24 23 33 33 30 34 39 30 30 30 30 31 30 30 30 31 32 52 0D` |
| Alarm 06:30, strengths off / 1 / 2 | `24 23 30 36 33 30 30 30 30 30 31 37 30 30 30 30 33 52 0D`; `24 23 30 36 33 30 30 30 30 31 31 38 30 30 30 31 33 52 0D`; `24 23 30 36 33 30 30 30 30 32 31 39 30 30 30 31 35 52 0D` |
| Initial custom sound, volume 11 | `24 23 4D 31 31 0D 24 23 54 31 31 0D 24 23 42 31 31 0D 24 23 56 31 31 0D 52 0D` |
| Initial vocal sound, volume 11 | `24 23 4D 31 31 0D 24 23 54 31 30 0D 24 23 42 30 35 0D 24 23 56 30 35 0D 52 0D` |
| Initial cinema sound, volume 11 | `24 23 4D 31 31 0D 24 23 54 31 38 0D 24 23 42 31 36 0D 24 23 56 31 35 0D 52 0D` |
| Initial entertainment sound, volume 11 | `24 23 4D 31 31 0D 24 23 54 31 35 0D 24 23 42 31 39 0D 24 23 56 31 37 0D 52 0D` |
<!-- /generated -->

#### Timing

Periodic controls wait for the first timer tick. Arrows add no movement write on
release. Their cleanup drains the five-write STOP sequence on normal release and
cancellation. Short normal releases add filler only for periodic controls with
fewer than five ticks and no release callback. Cancellation and failed writes
never add filler. A finite hold includes its final due periodic tick when the
timer wakes less than one interval late; a write queued past the deadline is
discarded. Missed periods are not replayed after slow writes.
PanelZero tilt-down deliberately lacks tilt-up's STOP callback. Preset callbacks
can end refresh without a release packet; no extra hardware frame is added.

Color writes query before each channel, delay before each non-M channel, then
wait between channels. Busy updates use the latest requested color with a replaced
debounce. Each channel callback reads the current requested fields. The
integration drains a color sequence in its serialized command lane before
starting the debounced final sequence. Timer and alarm writes query, then
wait before sending. All delayed work retains its original physical session;
reconnection cannot redirect old writes to a replacement bed.

#### Notifications

The stream parser preserves the app's fragmented-message behavior, including
ignoring a terminator in an initial packet and removing the byte before a later
terminator. Only token counts 39, 44, 71 and 75 update state. RGB, light timer and
alarm time/strength are projected from their own offsets; synchronization is
available only after the bed reports support. Unknown synchronization values and
raw color state stay in diagnostics. The bed reports no position, firmware or
movement feedback. There is no command acknowledgement correlation.

#### Services

Use `set_alarm` with time, `enabled` and optional `massage_intensity` 1 or 2.
Disabling maps to strength 0, with the time the bed reported when it has one. The alarm gate is name character 11 `E`; weekdays,
extra slots, wake actions, dates and timezone settings are unsupported.

`l2motion` sets RGB color/brightness or synchronization mode. Changing wired or
wireless synchronization requires name character 13 `X` and `confirm: true`.
The synchronization switch requires received support. Synchronization never
selects a left or right receiver and does not enable concurrent motor movement.
Use the standard memory, timed-movement and held-control actions for motion.

#### Evidence

Based on Leon's L2Motion 2.0.2 (`com.leon.l2motion`).


### MoodBase

**App:** [MoodBase](https://play.google.com/store/apps/details?id=com.BobMills.MoodBase) 1.0.5, `com.BobMills.MoodBase`

**Status:** Not yet tested

#### Setup

Choose **MoodBase app** and keep the receiver’s Bluetooth name exactly as the
app shows it. The name contains uppercase `HHC` anywhere and is 14 UTF-16
code units long. Positions 9 and 10 select the button layout. Other characters
independently enable the extra axis command pair, light and timer, the music
page, alarm, or synchronization settings. The name and the shared FFE0 service
can offer MoodBase as an app choice. Choose the app explicitly because other
HHC apps use the same receiver identifiers. One Bluetooth connection controls
one receiver. Separate receivers can be combined in Home Assistant with their
own Bluetooth names.

On the live connection the selected service must contain `FFE0` and its
write characteristic `FFE1`, case-insensitively. The receiver must also expose
notifications on a matching characteristic for status. The integration binds
writes and notifications to that connection.

<!-- generated:moodbase-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Name selector | Layout | Axes and letter pairs | Memory slots | Presets |
|---|---|---|---|---|
| 15 | PanelA | head (K/L), foot (M/N), lumbar (P/Q) | 2 | flat, anti snore, tv, zero g |
| 15 / H | PanelA | head (K/L), foot (M/N), lumbar (p/q) | 2 | flat, anti snore, tv, zero g |
| 35 | PanelD | head (K/L), foot (M/N), neck (P/Q) | 2 | flat |
| 35 / H | PanelD | head (K/L), foot (M/N), neck (p/q) | 2 | flat |
| E1 | PanelE | head (K/L) | 0 | flat, anti snore |
| 81 | PanelEight | head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 51 | PanelFive | head (K/L) | 0 | flat |
| 44 | PanelFour | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 91 | PanelNine | head (K/L), foot (M/N) | 0 | flat |
| 13 | PanelOne | neck (P/Q), head (K/L), foot (M/N) | 0 | flat |
| 71 | PanelSeven | head (K/L), foot (M/N) | 2 | flat |
| 61 | PanelSix | head (K/L), foot (M/N) | 0 | flat |
| D1 | PanelSixZG | head (K/L), foot (M/N) | 0 | zero g |
| 34 | PanelThree | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 23 | PanelTwo | neck (P/Q), head (K/L), foot (M/N) | 2 | flat |
| 01 | PanelZero | head (K/L), foot (M/N), combined (p/q), tilt (P/Q) | 2 | flat |
| 97 | WR1140 | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 25 | PanelFour | head (K/L), lumbar (P/Q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 55 | PanelFour | neck (P/Q), head (K/L), foot (M/N), tilt (p/q) | 2 | flat, anti snore, tv, zero g |
| 65 | PanelThree | head (K/L), lumbar (P/Q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 75 | PanelThree | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 95 | WR1140 | head (K/L), foot (M/N), tilt (P/Q) | 2 | flat, anti snore, tv, zero g |
| 96 | WR1140 | head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 98 | WR1140 | head (K/L), lumbar (p/q), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 41 | PanelFour | head (K/L) | 2 | flat, anti snore, tv, zero g |
| 42 | PanelFour | head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 43 | PanelFour | neck (P/Q), head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 31 | PanelThree | head (K/L) | 2 | flat, anti snore, tv, zero g |
| 32 | PanelThree | head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| 11 | PanelOne | head (K/L) | 0 | flat |
| 12 | PanelOne | head (K/L), foot (M/N) | 0 | flat |
| 21 | PanelTwo | head (K/L) | 2 | flat |
| 22 | PanelTwo | head (K/L), foot (M/N) | 2 | flat |
| 45 | PanelD | head (K/L), foot (M/N), lumbar (P/Q) | 2 | flat |
| 45 / H | PanelD | head (K/L), foot (M/N), lumbar (p/q) | 2 | flat |
| 85 | PanelD | head (K/L), foot (M/N), tilt (P/Q) | 2 | flat |
| 85 / H | PanelD | head (K/L), foot (M/N), tilt (p/q) | 2 | flat |
| C1 | PanelD | head (K/L), foot (M/N), neck (P/Q) | 2 | flat |
| C1 / H | PanelD | head (K/L), foot (M/N), neck (p/q) | 2 | flat |
| B1 | PanelFour | head (K/L), foot (M/N) | 2 | flat, anti snore, tv, zero g |
| Z4 | PanelOne | neck (P/Q), head (K/L), foot (M/N) | 0 | flat |
<!-- /generated -->

#### Controls

The layout adds only its own motor zones, presets, numbered memories, light
toggle and massage buttons. Panel E saves its anti-snore position through a
separate confirmed button. The timer appears with an `M` in position 12. RGB
color and brightness additionally need `D` in position 11. The under-bed toggle
is a separate control. Position 12 `E` enables the alarm, and position 14 `X`
enables wired or wireless settings. The synchronization switch becomes
available when the receiver reports bound bases. To change wired or wireless
mode, wait for an unbound report on the current connection. There is no
motor-position feedback.

An `M` in position 12 also opens the music page: **Music volume**, **Music
treble**, **Music bass** and **Music massage strength** (0–22) and a **Sound mode** select (Custom, Vocal,
Cinema, Entertainment). Treble and bass change only in Custom. Choosing a mode
sends the current volume and that mode's treble, bass and vibration in one
write. Vibration changed in a mode stays with that mode for the session. The
values are what Home Assistant sent, not readback.
Custom's treble, bass and vibration are kept across connections and
restarts, as the app keeps them on the phone. A mode is sent only when the
Bluetooth connection can carry its four levels in one write; otherwise the
change is refused.
Without the `M`, a `B` in
position 11 keeps the **Music massage strength** slider, sent without the
envelope.

<!-- generated:moodbase-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Plain bytes | M-name bytes | Gesture | Release |
|---|---|---|---|---|
| head up | `24 4B` | `24 23 24 4B 52 0D` | Periodic | stop |
| head down | `24 4C` | `24 23 24 4C 52 0D` | Periodic | stop |
| foot up | `24 4D` | `24 23 24 4D 52 0D` | Periodic | stop |
| foot down | `24 4E` | `24 23 24 4E 52 0D` | Periodic | stop |
| lumbar up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| lumbar down | `24 51` | `24 23 24 51 52 0D` | Periodic | stop |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic | fallback |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic | fallback |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic | fallback |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic | fallback |
| memory 1 | `24 55` | `24 23 24 55 52 0D` | Periodic | none |
| memory 2 | `24 56` | `24 23 24 56 52 0D` | Periodic | none |
| light toggle | `24 41` | `24 23 24 41 52 0D` | Completed tap | none |
| lumbar up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| lumbar down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| neck up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| neck down | `24 51` | `24 23 24 51 52 0D` | Periodic | stop |
| massage head | `24 43` | `24 23 24 43 52 0D` | Direct | none |
| massage foot | `24 42` | `24 23 24 42 52 0D` | Direct | none |
| massage stop | `24 44` | `24 23 24 44 52 0D` | Direct | none |
| neck up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| neck down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic | none |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic | none |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic | none |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic | none |
| combined up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| combined down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| tilt up | `24 50` | `24 23 24 50 52 0D` | Periodic | stop |
| tilt down | `24 51` | `24 23 24 51 52 0D` | Periodic | fallback |
| massage head up | `24 47` | `24 23 24 47 52 0D` | Direct | none |
| massage head down | `24 48` | `24 23 24 48 52 0D` | Direct | none |
| massage head stop | `24 4A` | `24 23 24 4A 52 0D` | Direct | none |
| massage foot up | `24 45` | `24 23 24 45 52 0D` | Direct | none |
| massage foot down | `24 46` | `24 23 24 46 52 0D` | Direct | none |
| massage foot stop | `24 49` | `24 23 24 49 52 0D` | Direct | none |
| tilt up | `24 70` | `24 23 24 70 52 0D` | Periodic | stop |
| tilt down | `24 71` | `24 23 24 71 52 0D` | Periodic | stop |
| tilt down | `24 51` | `24 23 24 51 52 0D` | Periodic | stop |
| save memory 1 | `24 5A` | `24 23 24 5A 52 0D` | Direct | none |
| save memory 2 | `24 61` | `24 23 24 61 52 0D` | Direct | none |
| save anti-snore position | `24 57` | `24 23 24 57 52 0D` | Direct | none |
| motion stop | `24 62` | `24 23 24 62 52 0D` | Direct | five writes |
| status query | `24 7A` | suppressed | Direct | never sent on M |
<!-- /generated -->

#### Timing

If the panel sends a short tail after a preset tap, pressing Stop during
a recent recall sends two Back up writes 100 ms apart and then the five
ordinary Stop writes.

Motion sends periodic pulses and uses STOP on release or cancellation where
the layout defines it. Panel Zero tilt-down refreshes while held and can send
the short-release repeat, without an automatic STOP for that direction.
Other presets and memory recall stop refreshing when released. Saving a
position sends its own command without also recalling it.

RGB channels are sent in order in a serialized command. Brightness scales
the requested color before the channel conversion. Turning off the RGB
light sends zero for all channels. A zero-minute timer turns the timer off;
turning it on from its switch sets the default duration.

<!-- generated:moodbase-auxiliary -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Behavior | Value or example bytes | Notes |
|---|---|---|
| Service and write/notify channel | `0000ffe0-0000-1000-8000-00805f9b34fb` / `0000ffe1-0000-1000-8000-00805f9b34fb` | Case-insensitive identifier substrings; write without response |
| Held controls | First tick at 100 ms; repeat every 100 ms | STOP, where used, sends 5 writes 30 ms apart |
| Short release fallback | 3 extra frames 100 ms apart | Only after a completed release with fewer than five ticks and no release callback |
| Red | `24 23 30 30 33 31 35 30 30 31 32 30 30 30 30 30 34 52 0D` | Maximum channel value at +0 ms nominally |
| Green | `24 23 30 30 33 31 36 30 30 31 32 30 30 30 30 30 37 52 0D` | Maximum channel value at +100 ms nominally |
| Blue | `24 23 30 30 33 31 37 30 30 31 32 30 30 30 30 30 36 52 0D` | Maximum channel value at +200 ms nominally |
| Light timer on | `24 23 30 30 33 31 39 30 30 30 31 30 30 30 30 31 30 52 0D` | Set 10 minutes, after 50 ms |
| Light timer off | `24 23 30 30 33 31 39 30 30 30 30 30 30 30 30 31 31 52 0D` | Set zero, after 50 ms |
| Light timer maximum | `24 23 30 30 33 31 39 30 31 34 33 39 30 30 30 30 34 52 0D` | Minutes from 0 to 1439 |
| Alarm off | `24 23 30 37 33 30 30 30 30 30 31 37 30 30 30 30 32 52 0D` | 07:30 example, 50 ms after query |
| Alarm strength 1 | `24 23 30 37 33 30 30 30 30 31 31 38 30 30 30 31 32 52 0D` | 07:30 example, 50 ms after query |
| Alarm strength 2 | `24 23 30 36 34 35 30 30 30 32 31 39 30 30 30 31 33 52 0D` | 06:45 example, 50 ms after query |
| Synchronize bases | `24 23 30 30 30 31 32 30 30 30 30 30 30 30 30 30 33 52 0D` | Available when the bed reports bound and unsynchronized |
| Stop synchronization | `24 23 30 30 30 31 35 30 30 30 30 30 30 30 30 30 34 52 0D` | Available when the bed reports bound and synchronized |
| Wireless mode | `24 23 33 33 30 34 39 30 30 30 30 30 30 30 30 31 33 52 0D` | Sync settings when unbound |
| Wired mode | `24 23 33 33 30 34 39 30 30 30 30 31 30 30 30 31 32 52 0D` | Sync settings when unbound |
| Vibration | `24 23 56 32 32 0D` | Level 0–22; M names add the shared envelope |
| Volume 22 | `24 23 4D 32 32 0D 52 0D` | Music page, M names |
| Treble 22 | `24 23 54 32 32 0D 52 0D` | Music page, M names |
| Bass 22 | `24 23 42 32 32 0D 52 0D` | Music page, M names |
| Vibration 22 | `24 23 56 32 32 0D 52 0D` | Music page, M names |
| Initial custom sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 31 0D 24 23 42 31 31 0D 24 23 56 31 31 0D 52 0D` | Music page, M names |
| Initial vocal sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 30 0D 24 23 42 30 35 0D 24 23 56 30 35 0D 52 0D` | Music page, M names |
| Initial cinema sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 38 0D 24 23 42 31 36 0D 24 23 56 31 35 0D 52 0D` | Music page, M names |
| Initial entertainment sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 35 0D 24 23 42 31 39 0D 24 23 56 31 37 0D 52 0D` | Music page, M names |
<!-- /generated -->

#### Notifications

The same connection carries status. The receiver parser starts at a dollar
marker, retains partial chunks and uses the first carriage return in an active
chunk. Supported status sizes are 39, 44, 71 and 75 space-separated fields.
They can report RGB and timer minutes. A 75-field message also carries alarm
time and strength. A 39-field message carries synchronization and binding
status. Receive state is scoped to the connection.

#### Services

Use [hold control](../SERVICES.md#hold_control) for finite holds and
[set alarm](../SERVICES.md#set_alarm) for the bed’s alarm. The bed’s
wired/wireless controls synchronize motion between bases. The app’s nickname
is local to the app, and Home Assistant’s device name can be edited in device
settings.

#### Evidence

Based on MoodBase 1.0.5. The HHC letter, decimal and vibration frames share the
MotoMotion codec. See [the MoodBase literal vectors](../../tests/test_moodbase_vectors.py).

### ErgoBed Control

**App:** [ErgoBed Control](https://play.google.com/store/apps/details?id=com.FOA.ergobed) 1.0.3, `com.FOA.ergobed`

**Status:** Not yet tested

#### Setup

Choose **ErgoBed Control app** and enter the exact Bluetooth name shown in the
app. The local name must contain uppercase `HHC` and be 14 UTF-16 code units
long. The characters at indices 8 and 9 select the panel. Setup can offer the
app from a matching local name even if Home Assistant shows a different cached
name. Automatic name-based discovery uses the `HHC` prefix. For a name with
`HHC` elsewhere, use the nearby device picker or enter the name manually.
Choose the app explicitly. Each receiver keeps its own name when combining two
Bluetooth devices.

The receiver uses one characteristic for notifications and writes without
response. Home Assistant starts notifications even with position sensing
disabled. This profile exposes no motor position feedback.

#### Controls

Each panel exposes its own axes, presets, memory, lamp button and massage
controls. PanelZero sends a single command for the combined head-and-foot
control shown in the app. Axis labels follow the app's controls and illustrations.
The receiver's actual range, motion and response to release need hardware
confirmation.

<!-- generated:ergobed-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selector examples | Panel | Motor controls | Presets | Memory slots |
|---|---|---|---|---|
| 01 | PanelZero | head (K/L), foot (M/N), combined (p/q), tilt (P/Q) | flat | 2 |
| 11 | PanelOne | head (K/L) | flat | 0 |
| 12 | PanelOne | head (K/L), foot (M/N) | flat | 0 |
| 13, 19 | PanelOne | neck (P/Q), head (K/L), foot (M/N) | flat | 0 |
| 15, A1 | PanelA | head (K/L), foot (M/N), lumbar (P/Q) | flat, anti snore, tv, zero g | 2 |
| 21 | PanelTwo | head (K/L) | flat | 2 |
| 22, 29 | PanelTwo | head (K/L), foot (M/N) | flat | 2 |
| 23 | PanelTwo | neck (P/Q), head (K/L), foot (M/N) | flat | 2 |
| 25 | PanelFour | head (K/L), lumbar (P/Q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 31 | PanelThree | head (K/L) | flat, anti snore, tv, zero g | 2 |
| 32, 34 | PanelThree | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 33 | PanelThree | neck (P/Q), head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 35, C1 | PanelD | head (K/L), foot (M/N), neck (P/Q) | flat | 2 |
| 41 | PanelFour | head (K/L) | flat, anti snore, tv, zero g | 2 |
| 42, 46, B1 | PanelFour | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 43 | PanelFour | neck (P/Q), head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 44 | PanelFour | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 45 | PanelD | head (K/L), foot (M/N), lumbar (P/Q) | flat | 2 |
| 51 | PanelFive | head (K/L) | flat | 0 |
| 55 | PanelFour | neck (P/Q), head (K/L), foot (M/N), tilt (p/q) | flat, anti snore, tv, zero g | 2 |
| 61 | PanelSix | head (K/L), foot (M/N) | flat | 0 |
| 65 | PanelThree | head (K/L), lumbar (P/Q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 71 | PanelSeven | head (K/L), foot (M/N) | flat | 2 |
| 75 | PanelThree | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 81 | PanelEight | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 85 | PanelD | head (K/L), foot (M/N), tilt (P/Q) | flat | 2 |
| 91 | PanelNine | head (K/L), foot (M/N) | flat | 0 |
| 95 | WR1140 | head (K/L), foot (M/N), tilt (P/Q) | flat, anti snore, tv, zero g | 2 |
| 96 | WR1140 | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 97 | WR1140 | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 98 | WR1140 | head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| D1 | PanelSixZG | head (K/L), foot (M/N) | zero g | 0 |
<!-- /generated -->

<!-- generated:ergobed-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Writes |
|---|---|---|
| head up | `24 4B` | First tick, then every 100 ms |
| head down | `24 4C` | First tick, then every 100 ms |
| foot up | `24 4D` | First tick, then every 100 ms |
| foot down | `24 4E` | First tick, then every 100 ms |
| combined up | `24 70` | First tick, then every 100 ms |
| combined down | `24 71` | First tick, then every 100 ms |
| tilt up | `24 50` | First tick, then every 100 ms |
| tilt down | `24 51` | First tick, then every 100 ms |
| preset flat | `24 4F` | First tick, then every 100 ms |
| memory 1 | `24 55` | First tick, then every 100 ms |
| memory 2 | `24 56` | First tick, then every 100 ms |
| light toggle | `24 41` | Once |
| massage head up | `24 47` | First tick, then every 100 ms |
| massage head down | `24 48` | First tick, then every 100 ms |
| massage head stop | `24 4A` | First tick, then every 100 ms |
| massage foot up | `24 45` | First tick, then every 100 ms |
| massage foot down | `24 46` | First tick, then every 100 ms |
| massage foot stop | `24 49` | First tick, then every 100 ms |
| neck up | `24 50` | First tick, then every 100 ms |
| neck down | `24 51` | First tick, then every 100 ms |
| lumbar up | `24 50` | First tick, then every 100 ms |
| lumbar down | `24 51` | First tick, then every 100 ms |
| preset anti snore | `24 52` | First tick, then every 100 ms |
| preset tv | `24 53` | First tick, then every 100 ms |
| preset zero g | `24 54` | First tick, then every 100 ms |
| massage head | `24 43` | Once |
| massage foot | `24 42` | Once |
| massage stop | `24 44` | Once |
| lumbar up | `24 70` | First tick, then every 100 ms |
| lumbar down | `24 71` | First tick, then every 100 ms |
| tilt up | `24 70` | First tick, then every 100 ms |
| tilt down | `24 71` | First tick, then every 100 ms |
| Save memory 1 | `24 5A` | Once |
| Save memory 2 | `24 61` | Once |
<!-- /generated -->

On memory-enabled panels, **Save memory** sends a single save command.
**Recall memory** is a separate held action. On panels that have a light
toggle, the toggle is a separate button. Names with `D` at index 10 add the
RGB light. Turning that entity off sends zero to all three color channels.
Other names expose the light timer without color control. All supported names
can set the timer in seconds.

#### Timing

Held controls send on the first tick and refresh at the interval above. Release
or cancellation ends that refresh. **Stop massage** sends its own command on
panels with a three-button massage group. Saving a position sends no extra
recall on release.

The clock and status query run once per connection when the name has `E` at
index 11. Use `adjustable_bed.sync_clock` to set the clock on those layouts.
Settings writes run in order on the current connection. Each query
and subsequent write follows the schedule below without waiting for a reply.

<!-- generated:ergobed-settings -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Value or example bytes | Schedule |
|---|---|---|
| Transport | `FFE0` / `FFE1` | Service / shared write and notify characteristic, matched by UUID substring |
| Status query | `24 7A` | Before each settings write and at 500 ms after discovery on alarm layouts |
| Local clock | `24 23 39 37 35 31 31 30 30 30 30 30 31 31 41 0D` | 09:07:05 example, immediately after the startup query |
| Red | `24 23 30 30 33 31 35 30 30 31 32 30 30 30 30 30 34 52 0D` | 255/255, at +50 ms |
| Green | `24 23 30 30 33 31 36 30 30 30 36 30 30 30 30 30 32 52 0D` | 128/255, at +150 ms |
| Blue | `24 23 30 30 33 31 37 30 30 30 30 30 30 30 30 30 35 52 0D` | 0/255, at +250 ms |
| Light timer | `24 23 30 30 33 31 39 30 30 31 32 30 30 30 30 30 38 52 0D` | 120 s example. Range 0–540 s, 50 ms after query |
| Alarm off | `24 23 30 37 33 30 30 30 30 30 31 37 30 30 30 30 32 52 0D` | 07:30 example, 50 ms after query |
| Alarm strength 1 | `24 23 31 32 33 34 30 30 30 31 31 38 30 30 30 31 32 52 0D` | 12:34 example, 50 ms after query |
| Alarm strength 2 | `24 23 32 33 34 35 30 30 30 32 31 39 30 30 30 31 30 52 0D` | 23:45 example, 50 ms after query |
<!-- /generated -->

#### Notifications

The receiver processes fragmented dollar/CR traffic in the app's delimiter
order and accepts exactly 75 space-separated tokens. RGB uses offsets 28–30,
the timer uses offset 54, and the alarm uses offsets 8, 9 and 11. The
integration discards partial state on disconnect. The RGB light shows off
when the receiver reports three zero channels. Missing or invalid channels
leave its power state unknown. RGB and timer values are bounded to their
entity ranges.

#### Services

Use [Set alarm](../SERVICES.md#set_alarm) on layouts with `E` at index 11.
It accepts a time and massage strength 1 or 2. An off request without a time
keeps the time reported on the current connection. If the receiver has not
reported a valid time, supply one to turn the alarm off.

#### Evidence

Based on ErgoBed Control 1.0.3. The [literal vector tests](../../tests/test_ergobed.py)
cover its short letters, decimal settings and clock records.

### Adjustable Lift Bed

**App:** [Adjustable Lift Bed](https://play.google.com/store/apps/details?id=com.MotoPalliser.AjustableBeds) 1.0.4, `com.MotoPalliser.AjustableBeds`

**Status:** Not yet tested

#### Setup

In the official app, confirm which Bluetooth receiver controls your bed. Copy
the exact Bluetooth name shown in its device picker, including capitalization,
and close the app. In Home Assistant select **Adjustable Lift Bed app**, choose
that receiver, enter its Bluetooth address again to confirm it and enter the
name from the app. The name must contain uppercase `HHC` and be 14 UTF-16 code
units long. Home Assistant uses indices 8 and 9 to select the layout.

Home Assistant checks the Bluetooth address and the exact local name in a
recent raw advertisement from the adapter or proxy that opens the connection.
It uses your preferred adapter when that adapter has a matching packet and
limits setup and reconnects to routes with matching packets. Support for the
BlueZ Bleak fallback that provides only decoded properties is deferred because
a connection change can repeat a cached name and signal reading. Home Assistant
also requires the service and characteristic below and a successful notification
subscription before sending commands. Select the app manually because other
apps use the same HHC names and UUIDs. Repeat setup through Reconfigure if the
receiver or its advertised name changes.

#### Controls

The selector determines the movement axes, preset buttons, memories, light
toggle and massage controls. Save memory writes the selected slot once.
The combined head-and-foot control on PanelZero moves both with a single
command. PanelZero's fourth axis, drawn with a lift pictogram in the app, is
the **Lift** control; which actuator it moves is unverified.

<!-- generated:adjustable-lift-bed-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selector examples | Panel | Motor controls | Presets | Memory slots |
|---|---|---|---|---|
| 01 | PanelZero | head (K/L), foot (M/N), combined (p/q), lift (P/Q) | flat | 2 |
| 11 | PanelOne | head (K/L) | flat | 0 |
| 12 | PanelOne | head (K/L), foot (M/N) | flat | 0 |
| 13, 19 | PanelOne | neck (P/Q), head (K/L), foot (M/N) | flat | 0 |
| 15, A1 | PanelA | head (K/L), foot (M/N), lumbar (P/Q) | flat, anti snore, tv, zero g | 2 |
| 21 | PanelTwo | head (K/L) | flat | 2 |
| 22, 29 | PanelTwo | head (K/L), foot (M/N) | flat | 2 |
| 23 | PanelTwo | neck (P/Q), head (K/L), foot (M/N) | flat | 2 |
| 25 | PanelFour | head (K/L), lumbar (P/Q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 31 | PanelThree | head (K/L) | flat, anti snore, tv, zero g | 2 |
| 32, 34 | PanelThree | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 33 | PanelThree | neck (P/Q), head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 35, C1 | PanelD | head (K/L), foot (M/N), neck (P/Q) | flat | 2 |
| 41 | PanelFour | head (K/L) | flat, anti snore, tv, zero g | 2 |
| 42, 46, 96, B1 | PanelFour | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 43 | PanelFour | neck (P/Q), head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 44, 97 | PanelFour | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 45 | PanelD | head (K/L), foot (M/N), lumbar (P/Q) | flat | 2 |
| 51 | PanelFive | head (K/L) | flat | 0 |
| 55 | PanelFour | neck (P/Q), head (K/L), foot (M/N), tilt (p/q) | flat, anti snore, tv, zero g | 2 |
| 61 | PanelSix | head (K/L), foot (M/N) | flat | 0 |
| 65 | PanelThree | head (K/L), lumbar (P/Q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 71 | PanelSeven | head (K/L), foot (M/N) | flat | 2 |
| 75 | PanelThree | neck (P/Q), head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 81 | PanelEight | head (K/L), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| 85 | PanelD | head (K/L), foot (M/N), tilt (P/Q) | flat | 2 |
| 91 | PanelNine | head (K/L), foot (M/N) | flat | 0 |
| 95 | PanelFour | head (K/L), foot (M/N), tilt (p/q) | flat, anti snore, tv, zero g | 2 |
| 98 | PanelFour | head (K/L), lumbar (p/q), foot (M/N) | flat, anti snore, tv, zero g | 2 |
| D1 | PanelSixZG | head (K/L), foot (M/N) | zero g | 0 |
<!-- /generated -->

<!-- generated:adjustable-lift-bed-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Writes |
|---|---|---|
| head up | `24 4B` | First tick, then every 100 ms |
| head down | `24 4C` | First tick, then every 100 ms |
| foot up | `24 4D` | First tick, then every 100 ms |
| foot down | `24 4E` | First tick, then every 100 ms |
| combined up | `24 70` | First tick, then every 100 ms |
| combined down | `24 71` | First tick, then every 100 ms |
| lift up | `24 50` | First tick, then every 100 ms |
| lift down | `24 51` | First tick, then every 100 ms |
| preset flat | `24 4F` | First tick, then every 100 ms |
| memory 1 | `24 55` | First tick, then every 100 ms |
| memory 2 | `24 56` | First tick, then every 100 ms |
| light toggle | `24 41` | Once |
| massage head up | `24 47` | First tick, then every 100 ms |
| massage head down | `24 48` | First tick, then every 100 ms |
| massage head stop | `24 4A` | First tick, then every 100 ms |
| massage foot up | `24 45` | First tick, then every 100 ms |
| massage foot down | `24 46` | First tick, then every 100 ms |
| massage foot stop | `24 49` | First tick, then every 100 ms |
| neck up | `24 50` | First tick, then every 100 ms |
| neck down | `24 51` | First tick, then every 100 ms |
| lumbar up | `24 50` | First tick, then every 100 ms |
| lumbar down | `24 51` | First tick, then every 100 ms |
| preset anti snore | `24 52` | First tick, then every 100 ms |
| preset tv | `24 53` | First tick, then every 100 ms |
| preset zero g | `24 54` | First tick, then every 100 ms |
| massage head | `24 43` | Once |
| massage foot | `24 42` | Once |
| massage stop | `24 44` | Once |
| lumbar up | `24 70` | First tick, then every 100 ms |
| lumbar down | `24 71` | First tick, then every 100 ms |
| tilt up | `24 70` | First tick, then every 100 ms |
| tilt down | `24 71` | First tick, then every 100 ms |
| tilt up | `24 50` | First tick, then every 100 ms |
| tilt down | `24 51` | First tick, then every 100 ms |
| Save memory 1 | `24 5A` | Once |
| Save memory 2 | `24 61` | Once |
<!-- /generated -->

Index 10 equal to `D` enables mood color. Other values enable the night-light
motion sensor timer, where zero seconds turns the timer off. The panel's light
toggle is available independently of the setting. Index 11 equal to `E`
enables [Set alarm](../SERVICES.md#set_alarm) with two massage strengths.
Turning the alarm off uses its reported time or a time you supply.
On other layouts the controller requests status and sets the local clock on
connect. The same layouts support the shared clock sync action.

#### Timing

Motion, held presets and held memory recall send the first frame at the first
refresh tick. Releasing or stopping ends the refresh without writing a motor
STOP frame. A release before the first tick can send zero frames. The Stop
massage button is a separate command on panels with massage cycles.

<!-- generated:adjustable-lift-bed-settings -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Value or example bytes | Schedule |
|---|---|---|
| Transport | `0000ffe0-0000-1000-8000-00805f9b34fb` / `0000ffe1-0000-1000-8000-00805f9b34fb` | One exact service / shared write and notify characteristic |
| Status query | `24 7A` | Before each settings write and at 500 ms after discovery on layouts without alarm |
| Local clock | `24 23 39 37 35 31 31 30 30 30 30 30 31 31 41 0D` | 09:07:05 example, immediately after the startup query |
| Red | `24 23 30 30 33 31 35 30 30 31 32 30 30 30 30 30 34 52 0D` | 255/255, at +50 ms |
| Green | `24 23 30 30 33 31 36 30 30 30 36 30 30 30 30 30 32 52 0D` | 128/255, at +150 ms |
| Blue | `24 23 30 30 33 31 37 30 30 30 30 30 30 30 30 30 35 52 0D` | 0/255, at +250 ms |
| Light timer | `24 23 30 30 33 31 39 30 30 31 32 30 30 30 30 30 38 52 0D` | 120 s example. Range 0–540 s, 50 ms after query |
| Alarm off | `24 23 30 37 33 30 30 30 30 30 31 37 30 30 30 30 32 52 0D` | 07:30 example, 50 ms after query |
| Alarm strength 1 | `24 23 31 32 33 34 30 30 30 31 31 38 30 30 30 31 32 52 0D` | 12:34 example, 50 ms after query |
| Alarm strength 2 | `24 23 32 33 34 35 30 30 30 32 31 39 30 30 30 31 30 52 0D` | 23:45 example, 50 ms after query |
<!-- /generated -->

#### Notifications

The shared ErgoBed parser assembles status notifications on the subscribed
characteristic. The reply contains 75 space-separated fields and the profile
uses only the fields for the exposed alarm, mood color or motion sensor timer.
State stays unknown until a value is reported or sent on the current link.
The receiver provides no movement position feedback or command acknowledgement.

#### Evidence

The [vector and Home Assistant tests](../../tests/test_adjustable_lift_bed.py)
cover the app's short commands, settings, notification parser and selector
table. Physical motion, timing and receiver compatibility need hardware validation.

### VivaSleep

**App:** [VivaSleep](https://play.google.com/store/apps/details?id=com.vivasleep.bed) 1.0.4, `com.vivasleep.bed`

**Status:** Not yet tested

#### Setup

Choose **VivaSleep app** and enter the original Bluetooth name shown in the app,
with its exact case. A nickname does not select the model. Shared HHC names
can suggest several apps; choose the app you use. A changed live name must be
updated in Reconfigure before controls can run.

<!-- generated:vivasleep-setup -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Selection |
|---|---|
| App | vivasleep |
| Original Bluetooth name | Exactly 14 UTF-16 units, case-sensitive HHC anywhere |
| Service / write and notify role | Uppercase runtime UUID contains FFE0 / FFE1; retain discovered UUIDs |
| Write response | False |
| RGB and light timer | Name[10] is not B |
| Brightness | Name[10] is D |
| Alarm | Name[11] is E |
| Wrapped writer | Name[11] is M; exact $z is suppressed |
| Wired/wireless synchronization mode | Name[13] is X; explicit confirmation |
| Synchronization on/off | Only after recognized live bed synchronization feedback |
<!-- /generated -->

The name selects the controls below. Each receiver keeps its own profile when
combined in Home Assistant. The synchronization controls configure the selected
receiver; they do not select left/right or open a second Bluetooth connection.

<!-- generated:vivasleep-panels -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Name[8:10] example | Layout | Motor controls | Presets | Memory slots | Massage | Light toggle |
|---|---|---|---|---|---|---|
| 00 | PanelZero | head, foot, head and feet together, tilt | flat | 2 | head up, head down, head stop, foot up, foot down, foot stop | Yes |
| 11 | PanelOne | head | flat | 0 |  | No |
| 12 | PanelOne | head, foot | flat | 0 |  | No |
| 13 | PanelOne | neck, head, foot | flat | 0 |  | No |
| 19 | PanelOne | neck, head, foot | flat | 0 |  | No |
| 21 | PanelTwo | head | flat | 2 | head, foot, stop | Yes |
| 22 | PanelTwo | head, foot | flat | 2 | head, foot, stop | Yes |
| 23 | PanelTwo | neck, head, foot | flat | 2 | head, foot, stop | Yes |
| 29 | PanelTwo | head, foot | flat | 2 | head, foot, stop | Yes |
| 31 | PanelThree | head | flat, anti snore, tv, zero g | 2 |  | Yes |
| 32 | PanelThree | head, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 33 | PanelThree | neck, head, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 34 | PanelThree | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 39 | PanelThree | head, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 41 | PanelFour | head | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 42 | PanelFour | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 43 | PanelFour | neck, head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 44 | PanelFour | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 49 | PanelFour | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 25 | PanelFour | head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 55 | PanelFour | neck, head, foot, tilt | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 65 | PanelThree | head, lumbar, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 75 | PanelThree | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 50 | PanelFive | head | flat | 0 |  | No |
| 60 | PanelSix | head, foot | flat | 0 |  | No |
| D0 | PanelSixZG | head, foot | zero g | 0 |  | No |
| 70 | PanelSeven | head, foot | flat | 2 | head, foot, stop | Yes |
| 80 | PanelEight | head, foot | flat, anti snore, tv, zero g | 2 |  | Yes |
| 90 | PanelNine | head, foot | flat | 0 |  | No |
| 15 | PanelA | head, foot, lumbar | flat, anti snore, tv, zero g | 2 |  | Yes |
| 35 | PanelD | head, foot, neck | flat | 2 | head, foot, stop | Yes |
| 45 | PanelD | head, foot, lumbar | flat | 2 | head, foot, stop | Yes |
| 85 | PanelD | head, foot, tilt | flat | 2 | head, foot, stop | Yes |
| A0 | PanelA | head, foot, lumbar | flat, anti snore, tv, zero g | 2 |  | Yes |
| B0 | PanelFour | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| C0 | PanelD | head, foot, neck | flat | 2 | head, foot, stop | Yes |
| E0 | PanelE | head | flat, anti snore | 0 |  | Yes |
| 95 | WR1140 | head, foot, tilt | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 96 | WR1140 | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 97 | WR1140 | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| 98 | WR1140 | head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| X0 | PanelOne | neck, head, foot | flat | 0 |  | No |
<!-- /generated -->

PanelA uses the lower-case lumbar command pair when name[13] is H. Otherwise it
uses the upper-case pair. Dedicated motor controls replace the app's local
actuator selector.

#### Controls

Movement, presets and memory use the shared held controls. **Save memory** and
**Save anti-snore position** are separate confirmed actions; no long BLE hold
is needed to program them. The under-bed toggle is one relative action, so its
button does not claim an on/off state. RGB-capable models also have a native
color light and the shared **Light timer** selector.

<!-- generated:vivasleep-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Plain bytes | M writer bytes | Press | Release policy | Layouts |
|---|---|---|---|---|---|
| head up | `24 4B` | `24 23 24 4B 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelE, PanelEight, PanelFive, PanelFour, PanelNine, PanelOne, PanelSeven, PanelSix, PanelSixZG, PanelThree, PanelTwo, PanelZero, WR1140 |
| head down | `24 4C` | `24 23 24 4C 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelE, PanelEight, PanelFive, PanelFour, PanelNine, PanelOne, PanelSeven, PanelSix, PanelSixZG, PanelThree, PanelTwo, PanelZero, WR1140 |
| foot up | `24 4D` | `24 23 24 4D 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelEight, PanelFour, PanelNine, PanelOne, PanelSeven, PanelSix, PanelSixZG, PanelThree, PanelTwo, PanelZero, WR1140 |
| foot down | `24 4E` | `24 23 24 4E 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelEight, PanelFour, PanelNine, PanelOne, PanelSeven, PanelSix, PanelSixZG, PanelThree, PanelTwo, PanelZero, WR1140 |
| combined up | `24 70` | `24 23 24 70 52 0D` | Periodic 100 ms | stop | PanelZero |
| combined down | `24 71` | `24 23 24 71 52 0D` | Periodic 100 ms | stop | PanelZero |
| tilt up | `24 50` | `24 23 24 50 52 0D` | Periodic 100 ms | stop | PanelD, PanelZero, WR1140 |
| tilt down | `24 51` | `24 23 24 51 52 0D` | Periodic 100 ms | fallback | PanelZero |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic 100 ms | fallback | PanelA, PanelD, PanelE, PanelEight, PanelFive, PanelSeven, PanelSix, PanelZero |
| memory 1 | `24 55` | `24 23 24 55 52 0D` | Periodic 100 ms | none | PanelA, PanelD, PanelEight, PanelFour, PanelSeven, PanelThree, PanelTwo, PanelZero, WR1140 |
| memory 2 | `24 56` | `24 23 24 56 52 0D` | Periodic 100 ms | none | PanelA, PanelD, PanelEight, PanelFour, PanelSeven, PanelThree, PanelTwo, PanelZero, WR1140 |
| light toggle | `24 41` | `24 23 24 41 52 0D` | Once on release | none | PanelA, PanelD, PanelE, PanelEight, PanelFour, PanelSeven, PanelThree, PanelTwo, PanelZero, WR1140 |
| massage head up | `24 47` | `24 23 24 47 52 0D` | Periodic 100 ms | fallback | PanelZero |
| massage head down | `24 48` | `24 23 24 48 52 0D` | Periodic 100 ms | fallback | PanelZero |
| massage head stop | `24 4A` | `24 23 24 4A 52 0D` | Periodic 100 ms | fallback | PanelZero |
| massage foot up | `24 45` | `24 23 24 45 52 0D` | Periodic 100 ms | fallback | PanelZero |
| massage foot down | `24 46` | `24 23 24 46 52 0D` | Periodic 100 ms | fallback | PanelZero |
| massage foot stop | `24 49` | `24 23 24 49 52 0D` | Periodic 100 ms | fallback | PanelZero |
| preset flat | `24 4F` | `24 23 24 4F 52 0D` | Periodic 100 ms | none | PanelFour, PanelNine, PanelOne, PanelThree, PanelTwo, WR1140 |
| neck up | `24 50` | `24 23 24 50 52 0D` | Periodic 100 ms | stop | PanelD, PanelFour, PanelOne, PanelThree, PanelTwo, WR1140 |
| neck down | `24 51` | `24 23 24 51 52 0D` | Periodic 100 ms | stop | PanelD, PanelFour, PanelOne, PanelThree, PanelTwo, WR1140 |
| massage head | `24 43` | `24 23 24 43 52 0D` | Once | none | PanelD, PanelFour, PanelSeven, PanelTwo, WR1140 |
| massage foot | `24 42` | `24 23 24 42 52 0D` | Once | none | PanelD, PanelFour, PanelSeven, PanelTwo, WR1140 |
| massage stop | `24 44` | `24 23 24 44 52 0D` | Once | none | PanelD, PanelFour, PanelSeven, PanelTwo, WR1140 |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic 100 ms | none | PanelE, PanelFour, PanelThree, WR1140 |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic 100 ms | none | PanelFour, PanelThree, WR1140 |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic 100 ms | none | PanelFour, PanelThree, WR1140 |
| lumbar up | `24 70` | `24 23 24 70 52 0D` | Periodic 100 ms | stop | PanelA, PanelFour, PanelThree, WR1140 |
| lumbar down | `24 71` | `24 23 24 71 52 0D` | Periodic 100 ms | stop | PanelA, PanelFour, PanelThree, WR1140 |
| lumbar up | `24 50` | `24 23 24 50 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelFour, PanelThree |
| lumbar down | `24 51` | `24 23 24 51 52 0D` | Periodic 100 ms | stop | PanelA, PanelD, PanelFour, PanelThree |
| tilt up | `24 70` | `24 23 24 70 52 0D` | Periodic 100 ms | stop | PanelFour |
| tilt down | `24 71` | `24 23 24 71 52 0D` | Periodic 100 ms | stop | PanelFour |
| preset zero g | `24 54` | `24 23 24 54 52 0D` | Periodic 100 ms | fallback | PanelA, PanelEight, PanelSixZG |
| preset anti snore | `24 52` | `24 23 24 52 52 0D` | Periodic 100 ms | fallback | PanelA, PanelEight |
| preset tv | `24 53` | `24 23 24 53 52 0D` | Periodic 100 ms | fallback | PanelA, PanelEight |
| tilt down | `24 51` | `24 23 24 51 52 0D` | Periodic 100 ms | stop | PanelD, WR1140 |
| Save memory 1 | `24 5A` | `24 23 24 5A 52 0D` | Once | none | Layouts with numbered memory |
| Save memory 2 | `24 61` | `24 23 24 61 52 0D` | Once | none | Layouts with numbered memory |
| Save anti-snore position | `24 57` | `24 23 24 57 52 0D` | Once | none | PanelE |
<!-- /generated -->

Set a bed alarm with the shared `set_alarm` action. Its intensity parameter
selects the app's strength 1 or 2; the physical effect of those strengths is
unknown. Turning it off retains a valid time freshly reported by this receiver,
or requires an explicit time. There are no weekday, current-clock, sound or
inferred wake-position commands.

Names with `M` at index 11 also get the app's music page: **Music volume**,
**Music treble**, **Music bass** and **Music massage strength** (0–22) and a **Sound mode** select
(Custom, Vocal, Cinema, Entertainment). Treble and bass change only in Custom.
Choosing a mode sends the current volume and that mode's treble, bass and
vibration in one write. Vibration changed in a mode stays with that mode for
the session. The values are what Home Assistant sent, not readback. The frames
are in the settings table below.
Custom's treble, bass and vibration are kept across connections and
restarts, as the app keeps them on the phone. A mode is sent only when the
Bluetooth connection can carry its four levels in one write; otherwise the
change is refused.

**Base synchronization** becomes available after the bed reports recognized
synchronization state. **Use wired synchronization** and **Use wireless
synchronization** require confirmation. A sent command does not prove that the
bed applied it.

<!-- generated:vivasleep-settings -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Example bytes | Range / admission |
|---|---|---|
| RGB channel 1 | `24 23 30 30 33 31 35 30 30 31 32 30 30 30 30 30 34 52 0D` | Example channel value 120/120 |
| RGB channel 2 | `24 23 30 30 33 31 36 30 30 30 36 30 30 30 30 30 32 52 0D` | Example channel value 60/120 |
| RGB channel 3 | `24 23 30 30 33 31 37 30 30 30 30 30 30 30 30 30 35 52 0D` | Example channel value 0/120 |
| Light timer | `24 23 30 30 33 31 39 30 30 30 31 30 30 30 30 31 30 52 0D` | Example 10 min; Off or 1 through 1439 min |
| Alarm | `24 23 30 37 33 30 30 30 30 32 31 39 30 30 30 31 34 52 0D` | 07:30, strength 2 example; strengths 0 (off), 1 and 2 |
| Synchronization on | `24 23 30 30 30 31 32 30 30 30 30 30 30 30 30 30 33 52 0D` | One write after recognized feedback |
| Synchronization off | `24 23 30 30 30 31 35 30 30 30 30 30 30 30 30 30 34 52 0D` | One write after recognized feedback |
| Wireless synchronization | `24 23 33 33 30 34 39 30 30 30 30 30 30 30 30 31 33 52 0D` | Send confirmed action with confirmed: true, one receiver |
| Wired synchronization | `24 23 33 33 30 34 39 30 30 30 30 31 30 30 30 31 32 52 0D` | Send confirmed action with confirmed: true, one receiver |
| Volume 22 | `24 23 4D 32 32 0D 52 0D` | Music page, M names |
| Treble 22 | `24 23 54 32 32 0D 52 0D` | Music page, M names |
| Bass 22 | `24 23 42 32 32 0D 52 0D` | Music page, M names |
| Vibration 22 | `24 23 56 32 32 0D 52 0D` | Music page, M names |
| Initial custom sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 31 0D 24 23 42 31 31 0D 24 23 56 31 31 0D 52 0D` | Music page, M names |
| Initial vocal sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 30 0D 24 23 42 30 35 0D 24 23 56 30 35 0D 52 0D` | Music page, M names |
| Initial cinema sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 38 0D 24 23 42 31 36 0D 24 23 56 31 35 0D 52 0D` | Music page, M names |
| Initial entertainment sound, volume 0 | `24 23 4D 30 30 0D 24 23 54 31 35 0D 24 23 42 31 39 0D 24 23 56 31 37 0D 52 0D` | Music page, M names |
<!-- /generated -->

#### Timing

If the panel sends a short tail after a preset tap, pressing Stop during
a recent recall sends two Back up writes 100 ms apart and then the five
ordinary Stop writes.

The release column above is per control. PanelZero tilt-down and the listed
presets use their same-command short tail; motor controls with a stop policy
send the stop sequence. Presets with a UI-only release callback simply stop
refreshing. An explicit Stop cancels the running work before sending stop.

<!-- generated:vivasleep-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Behavior | Schedule |
|---|---|
| Held control | First emission at 100 ms, then the same interval |
| stop release | Fresh cancellation token; offsets (0, 30, 60, 90, 120) ms |
| fallback release | Fewer than 5 ticks: same-command tail at (0, 100, 200) ms on normal release; none on cancellation |
| none release | End refresh without another frame |
| Normal RGB | Markers at 0/200/400 ms; red/green/blue at 100/300/500 ms; finish 600 ms |
| M writer RGB | Markers suppressed; red/green/blue at 0/100/200 ms; finish 300 ms |
| Timer / alarm | Marker then one combined setting frame after 50 ms |
<!-- /generated -->

All writes run in the receiver's ordered command lane. Delayed writes and
cleanup retain their original Bluetooth session. Reconnects, replacement
commands and cancellation cannot redirect a pending sequence to another bed.
RGB changes use the app's channel quantization and separate normal/M pacing;
brightness is available only on the models that declare it. Turning the light off keeps its
selected color and brightness for the next turn-on, including after reconnecting.
A different color reported by the bed updates the selection; an off report only
changes its power state.

#### Notifications

Reported RGB channels scale by 255/120 and cap at 255; timer values are minutes.
Alarm and synchronization state appear only after matching notifications from
the current session. App defaults and retained caches are never published as
hardware feedback. Disconnecting clears connection-scoped state.

<!-- generated:vivasleep-notifications -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Token count | Consumed state | Zero-based indices or rule |
|---|---|---|
| 75 | RGB channels / light timer in minutes | (28, 29, 30, 54) |
| 71 | RGB channels / light timer in minutes | (18, 19, 20, 30) |
| 39 | RGB channels / light timer in minutes | (18, 19, 20, 30) |
| 44 | RGB channels / light timer in minutes | (18, 19, 20, 30) |
| 75 | Alarm hour / minute / strength | (8, 9, 11) |
| 39 | Synchronization available / enabled | Token 27: 00065 = on, 00066 = off; otherwise unavailable |
| 39 | Synchronization mode | Decimal token 24: 0 wireless, 1 wired; app event OK follows valid parsing |
<!-- /generated -->

The stream collector preserves the app's first-dollar/first-carriage-return
behavior, including fragmented records and the discarded byte before the
terminator. It uses a bounded buffer in Home Assistant. There is no checksum
validation or request/response acknowledgement contract. Malformed sync mode
can leave the newly received RGB/bind fields valid while retaining the last
valid mode. Unused tokens remain diagnostic data. No position, angle, battery,
sleep or measured massage-level feedback is inferred.

### Dreams by Hollywood

**App:** [Dreams by Hollywood](https://play.google.com/store/apps/details?id=com.hollywoodbed.dreams) 1.0.0, `com.hollywoodbed.dreams`

**Status:** Not yet tested

Behaves as [VivaSleep](#vivasleep), except as below. The commands, settings,
timing and status reports are the ones listed there.

#### Setup

Choose **Dreams by Hollywood app** and enter the Bluetooth name the app shows for
the bed: 14 characters with an uppercase `HHC`. Setup fills it in for a bed it has
found. Other apps use the same names, so Home Assistant lists this app as a
choice and never picks it by itself.

The name decides which controls you get. Characters are counted from 0.

<!-- generated:hollywood-dreams-name -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Controls | Name character (from 0) | Value |
|---|---|---|
| Light color and brightness | 10 | `D` |
| Light timer | 10 | Not `B` |
| Alarm | 11 | `E` |
| Music page and wrapped frames | 11 | `M` |
| Wired or wireless synchronization | 13 | `X` |
<!-- /generated -->

Panel A uses its other lumbar command when character 13 is `H`.

<!-- generated:hollywood-dreams-panels -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Name characters 8 and 9 | Panel | Motors | Presets | Memories | Massage | Light button |
|---|---|---|---|---|---|---|
| `0` and any other | Zero | head, foot, head and foot together, third motor | flat | 2 | head up, head down, head stop, foot up, foot down, foot stop | Yes |
| `11` | One | head | flat | 0 | None | No |
| `12` | One | head, foot | flat | 0 | None | No |
| `13` | One | neck, head, foot | flat | 0 | None | No |
| `1` and any other | One | neck, head, foot | flat | 0 | None | No |
| `15` | A | head, foot, lumbar | flat, anti snore, tv, zero g | 2 | None | Yes |
| `21` | Two | head | flat | 2 | head, foot, stop | Yes |
| `22` | Two | head, foot | flat | 2 | head, foot, stop | Yes |
| `23` | Two | neck, head, foot | flat | 2 | head, foot, stop | Yes |
| `2` and any other | Two | head, foot | flat | 2 | head, foot, stop | Yes |
| `25` | Four | head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `31` | Three | head | flat, anti snore, tv, zero g | 2 | None | Yes |
| `32` | Three | head, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `33` | Three | neck, head, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `34` | Three | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `3` and any other | Three | head, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `35` | D | head, foot, neck | flat | 2 | head, foot, stop | Yes |
| `41` | Four | head | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `42` | Four | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `43` | Four | neck, head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `44` | Four | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `4` and any other | Four | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `45` | D | head, foot, lumbar | flat | 2 | head, foot, stop | Yes |
| `5` and any other | Five | head | flat | 0 | None | No |
| `55` | Four | neck, head, foot, tilt | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `6` and any other | Six | head, foot | flat | 0 | None | No |
| `65` | Three | head, lumbar, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `7` and any other | Seven | head, foot | flat | 2 | head, foot, stop | Yes |
| `75` | Three | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `8` and any other | Eight | head, foot | flat, anti snore, tv, zero g | 2 | None | Yes |
| `85` | D | head, foot, tilt | flat | 2 | head, foot, stop | Yes |
| `9` and any other | Nine | head, foot | flat | 0 | None | No |
| `95` | WR1140 | head, foot, tilt | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `96` | WR1140 | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `97` | WR1140 | neck, head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `98` | WR1140 | head, lumbar, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `A` and any other | A | head, foot, lumbar | flat, anti snore, tv, zero g | 2 | None | Yes |
| `B` and any other | Four | head, foot | flat, anti snore, tv, zero g | 2 | head, foot, stop | Yes |
| `C` and any other | D | head, foot, neck | flat | 2 | head, foot, stop | Yes |
| `D` and any other | SixZG | head, foot | zero g | 0 | None | No |
| `E` and any other | E | head | flat, anti snore | 0 | None | Yes |
| Any other | One | neck, head, foot | flat | 0 | None | No |
<!-- /generated -->

#### Controls

If the panel sends a short tail after a preset tap, pressing Stop during
a recent recall sends two Back up writes 100 ms apart and then the five
ordinary Stop writes.

- **Motors, presets and memories** repeat while held. Releasing a motor sends the
  stop command; a preset or memory only stops repeating. On panels A, D, Seven,
  Eight and Zero a short press sends a preset three more times, as the app does.
- **Panel Zero's third motor** is called **Motor 3**. The app shows it only as a
  picture, so which part of the bed it moves is not known. Its down button sends
  no stop command when released.
- **Save memory** and **Save anti-snore position** (panel E) replace the stored
  position, so both ask for confirmation. `save_preset` needs `confirmed: true`.
- **Light:** the color light sends the chosen color multiplied by the brightness.
  Names without the color page have only the **Light timer**: Off, or 1 minute to
  23 hours 59 minutes. The switch beside the app's timer sends 10 minutes for on
  and 0 for off. **Toggle light** is the panel's light button; the bed does not
  report it.
- **Music page:** the bed never reports its volume or sound mode, so Home Assistant
  shows what it last sent.


### CHEERS Z series

**App:** 芝华仕智能床Z系 1.0.2, `com.rmt.adjustablebed`

**Status:** Not yet tested

#### Setup

Choose **CHEERS Z series, Z007 to Z009 models (芝华仕智能床Z系) app**, then your bed's
model. The app shows the model beside the bed in its device list. Setup fills it in
from the Bluetooth name when it can; a typed address without a sighting has no name
to read.

<!-- generated:cheers-z-series-models -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Bluetooth name | Motors | Zero gravity, TV, anti-snore | Massage | Memory | Light |
|---|---|---|---|---|---|---|
| Z007 | contains `RMT`, without `CZJM` | head, feet, all motors | No | No | No | No |
| Z008-A | contains both tokens and ends in `0` | back, legs, all motors | Yes | No | 2 slots | Yes |
| Z008-B | contains both tokens and ends in `1` | back, legs, all motors | No | Yes | 2 slots | Yes |
| Z009-A | contains both tokens and ends in `8` or any other character | head, back, legs, all motors | Yes | No | 2 slots | Yes |
| Z009-B | contains both tokens and ends in `9` | head, back, legs, all motors | No | Yes | 2 slots | Yes |
<!-- /generated -->

- Detection: a name containing `RMT`, case-sensitive. The `FFE0` service is shared
  with many beds, so setup always asks which app the bed uses. A bed already set up
  is never asked to change.
- No pairing or PIN. The app writes `FFE1` under `FFE0` and reads nothing.

#### Controls

<!-- generated:cheers-z-series-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Action | Frame | Models | Sent |
|---|---|---|---|
| Head up | `24 23 00 02 00 00 02 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| Head down | `24 23 00 01 00 00 01 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| Feet up | `24 23 00 08 00 00 08 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| Feet down | `24 23 00 04 00 00 04 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| All motors up | `24 23 00 0A 00 00 0A 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| All motors down | `24 23 00 05 00 00 05 41 0D` | Z007 | every 100 ms, then Stop 2 times |
| Back up | `24 23 00 02 00 00 02 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Back down | `24 23 00 01 00 00 01 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Legs up | `24 23 00 08 00 00 08 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Legs down | `24 23 00 04 00 00 04 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| All motors up | `24 23 00 AA 00 00 AA 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| All motors down | `24 23 00 55 00 00 55 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Head up | `24 23 00 20 00 00 20 41 0D` | Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Head down | `24 23 00 10 00 00 10 41 0D` | Z009-A, Z009-B | every 100 ms, then Stop 2 times |
| Flat | `24 23 55 55 00 00 00 41 0D` | All | every 100 ms, no release |
| Anti-snore | `24 23 80 0B 00 00 8B 41 0D` | Z008-A, Z009-A | 3 times, 100 ms apart |
| TV | `24 23 80 0C 00 00 8C 41 0D` | Z008-A, Z009-A | 3 times, 100 ms apart |
| Zero gravity | `24 23 80 0D 00 00 8D 41 0D` | Z008-A, Z009-A | 3 times, 100 ms apart |
| Recall memory 1 | `24 23 80 09 00 00 89 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | 3 times, 100 ms apart |
| Recall memory 2 | `24 23 80 0A 00 00 8A 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | 3 times, 100 ms apart |
| Save memory 1 | `24 23 81 1A 00 00 9B 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | 3 times, 100 ms apart |
| Save memory 2 | `24 23 81 1B 00 00 9A 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | 3 times, 100 ms apart |
| Head massage | `24 23 80 FE 00 00 7E 41 0D` | Z008-B, Z009-B | once, 100 ms after the prelude |
| Foot massage | `24 23 80 FF 00 00 7F 41 0D` | Z008-B, Z009-B | once, 100 ms after the prelude |
| Massage off | `24 23 81 00 00 00 81 41 0D` | Z008-B, Z009-B | once, 100 ms after the prelude |
| Light | `24 23 80 FA 00 00 7A 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | once, 100 ms after the prelude |
| Prelude | `24 23 81 01 00 00 80 41 0D` | Z008-A, Z008-B, Z009-A, Z009-B | once before massage and light |
| Stop | `24 23 00 00 00 00 00 41 0D` | All | 2 times, 100 ms apart |
<!-- /generated -->

- **Flat** repeats for up to 30 seconds, or until you press Stop or use another
  control. In the dashboard card you can also hold it, and it then ends when you let
  go, as in the app.
- **Save memory** asks for confirmation. The app saves after a five-second press.
- The light and massage keys report no state. The app does not say whether a massage
  key switches or steps the massage.

#### Timing

A motor key goes out at once and repeats until release. The release frames also
follow a Stop, a cancelled action and a disconnect from Home Assistant. The app
itself sends none when you leave its screen.

#### Notifications

None. The bed reports no position, light or massage state.

#### Evidence

Based on 芝华仕智能床Z系 1.0.2. `tests/cheers_z_series_vectors.py` holds its frames,
and `tests/test_cheers_z_series.py` sends them from every model's entities.

### SS-Sleep

**App:** SS-Sleep 1.0.0 (1), `com.sushi.smartbed`

**Status:** Not yet tested

#### Setup

Choose **SS-Sleep app**, then your bed's model. Setup fills the model in from the
Bluetooth name when it can. It asks when the ninth character is not in this table, or
when Home Assistant has not seen the bed's name.

<!-- generated:ss-sleep-models -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Ninth character | Motors | Zero gravity, TV, anti-snore | Massage | Presets | Light |
|---|---|---|---|---|---|---|
| SS200-200 | `0` | Head, Feet, All motors | No | No | No | No |
| SS200-200A | `1` | Head, Feet, All motors | Yes | No | 2 | Yes |
| SS200-200M | `2` | Head, Feet, All motors | No | Yes | 1 | Yes |
| SS200-201M | `3` | Head, Feet, All motors | Yes | Yes | No | No |
| SS200-202 | `4` | Head, Feet, All motors | Yes | Yes | 1 | Yes |
| SS300-001 | `5` | Left back, Right back, Feet | No | No | No | No |
<!-- /generated -->

- Detection: a name of exactly nine characters that contains `SS` and `CZ`,
  case-sensitive and in any order. The `FFE0` service is shared with many beds, so
  setup always asks which app the bed uses. A bed already set up is never asked to
  change.
- Home Assistant finds the bed by itself when it advertises `FFE0`, or when its name
  starts with `SSCZ` or `CZSS`. Otherwise add it by its Bluetooth address.
- No pairing or PIN. The app writes the characteristic whose UUID contains `FFE1`,
  under the service whose UUID contains `FFE0`, without a response.

#### Controls

<!-- generated:ss-sleep-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Action | Frame | Models | Sent |
|---|---|---|---|
| Head up | `24 23 00 02 00 00 02 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| Head down | `24 23 00 01 00 00 01 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| Feet up | `24 23 00 08 00 00 08 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| Feet down | `24 23 00 04 00 00 04 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| All motors up | `24 23 00 0A 00 00 0A 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| All motors down | `24 23 00 05 00 00 05 41 0D` | SS200-200, SS200-200A, SS200-200M, SS200-201M, SS200-202 | every 100 ms, then Stop 6 times |
| Left back up | `24 23 00 02 00 00 02 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Left back down | `24 23 00 01 00 00 01 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Right back up | `24 23 00 08 00 00 08 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Right back down | `24 23 00 04 00 00 04 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Feet up | `24 23 00 20 00 00 20 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Feet down | `24 23 00 10 00 00 10 41 0D` | SS300-001 | every 100 ms, then Stop 6 times |
| Flat | `24 23 00 55 00 00 55 41 0D` | All | every 100 ms, no release |
| Stop | `24 23 00 00 00 00 00 41 0D` | All | 6 times, 100 ms apart |
| Zero gravity | `24 23 02 02 00 00 00 41 0D` | SS200-200A, SS200-201M, SS200-202 | every 100 ms, no release |
| TV | `24 23 02 01 00 00 03 41 0D` | SS200-200A, SS200-201M, SS200-202 | every 100 ms, no release |
| Anti-snore | `24 23 02 00 00 00 02 41 0D` | SS200-200A, SS200-201M, SS200-202 | every 100 ms, no release |
| Memory 1 | `24 23 02 03 00 00 01 41 0D` | SS200-200A, SS200-200M, SS200-202 | once |
| Memory 2 | `24 23 02 04 00 00 06 41 0D` | SS200-200A | once |
| Light on | `24 23 02 22 00 00 20 41 0D` | SS200-200A, SS200-200M, SS200-202 | once |
| Light off | `24 23 02 21 00 00 23 41 0D` | SS200-200A, SS200-200M, SS200-202 | once |
| Massage prelude | `24 23 02 20 00 00 22 41 0D` | SS200-200M, SS200-201M, SS200-202 | once before back or leg massage |
| Back massage | `24 23 02 26 00 00 24 41 0D` | SS200-200M, SS200-201M, SS200-202 | 100 ms after the prelude, every 100 ms, no release |
| Leg massage | `24 23 02 27 00 00 25 41 0D` | SS200-200M, SS200-201M, SS200-202 | 100 ms after the prelude, every 100 ms, no release |
| Massage off | `24 23 02 19 00 00 1B 41 0D` | SS200-200M, SS200-201M, SS200-202 | every 100 ms, no release |
<!-- /generated -->

- **Flat**, **Zero gravity**, **TV** and **Anti-snore** repeat for up to 30 seconds,
  or until you press Stop or use another control. In the dashboard card you can also
  hold them, and they then end when you let go, as in the app.
- **Back massage**, **Leg massage** and **Massage off** send one short press. Holding
  them in the dashboard card repeats the key. The app does not say whether a massage
  key switches or steps the massage.
- **Memory 1** and **Memory 2** are the app's Preset 1 and Preset 2. On SS200-200M and
  SS200-202 both app buttons send the same frame, so there is only Memory 1. The app
  cannot save a preset, so there is no save here.
- The **light** shows what Home Assistant last sent. The bed does not report it.
- The app's lock only changes its own screen. On SS200-200 and SS300-001 the button
  also sends the Stop frame, which is the **Stop** button here. It does not lock the
  bed or its remote, so there is no lock control.

#### Timing

A motor key goes out at once and repeats until release. The six Stop frames also
follow a Stop, a cancelled action and a disconnect from Home Assistant. The app sends
none when a touch is cancelled or the link drops.

The app sends nothing when you let go of Flat, a position or a massage key, and
neither does Home Assistant. The **Stop** button always sends the six Stop frames.
They are known to end a motor movement. Whether they also end a position that is still
moving is not known.

#### Notifications

None. The app subscribes to `FFE1` but only logs what arrives, so Home Assistant does
not subscribe. There is no position, light or massage state.

#### Evidence

Based on SS-Sleep 1.0.0. `tests/ss_sleep_vectors.py` holds its frames, and
`tests/test_ss_sleep.py` sends them from every model's entities.

## Notes

The speaker controls address the entertainment hardware in the bed. The
similarly named audio-only app screen has no effective Unbind action.

### Analysis provenance

Based on MotoMotion 3.1.9 (`com.HHC.MotoMotion`), MotoSleep 5.1.5 and 5.1.7
(`com.HHC.MotoSleep`) and Power Bob 2.0.3 (`com.HHC.PowerBob`).
Based on Bedgear 2.0.1 (`2024031901`).

### Intellibed Sleep Genius (HHC)

**App:** [Intellibed Sleep Genius](https://play.google.com/store/apps/details?id=com.mobile.intellibed) 2.1.67, `com.mobile.intellibed`

**Status:** Not yet tested

#### Setup

Choose **Intellibed Sleep Genius app**, then **Old / white remote** or
**HHC / silver remote**. Neither shared services nor the `base-i4` / `hhc`
substring name hints choose this app or its remote automatically. Bluetooth names
are shared hints, not model proof. Each receiver keeps its own remote selection.

#### Controls

HHC offers back and leg movement, Flat, TV, Zero gravity, Lounge, massage
and lighting. Controls operate one explicitly selected receiver. The app does
not establish position feedback, memory, a hardware motion STOP, or
synchronized control.

HHC provides blue, green, light blue and purple lighting presets. Head and foot
massage intensity numbers accept 0 (off), 1 (low),
2 (medium) and 3 (high). Relative increase/decrease and all-massage off remain
buttons. HHC also offers a native white-light on/off entity; OLD offers a light
toggle. The numbers show the last successfully delivered level commands, not
reported hardware feedback. The commands and exact GATT destinations are
generated below.

<!-- generated:intellibed-hhc -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Service | Characteristic |
|---|---|---|
| Write (HA acknowledged path) | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe1-0000-1000-8000-00805f9b34fb` |
| Subscribe | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe1-0000-1000-8000-00805f9b34fb` |
| App UI dispatch filter, not a subscription | Not applicable | `0000ffe4-0000-1000-8000-00805f9b34fb` |

| Control | Bytes | Delay |
|---|---|---|
| Increase head massage | `24 23 81 02 00 00 83 41 0D` | 0 ms, once |
| Decrease head massage | `24 23 81 04 00 00 85 41 0D` | 0 ms, once |
| Increase feet massage | `24 23 81 03 00 00 82 41 0D` | 0 ms, once |
| Decrease feet massage | `24 23 81 05 00 00 84 41 0D` | 0 ms, once |
| Stop all massage | `24 23 81 00 00 00 81 41 0D` | 0 ms, once |
| Head massage off | `24 23 82 79 00 00 FB 41 0D` | 100 ms, once |
| Head massage low | `24 23 82 79 00 28 D3 41 0D` | 100 ms, once |
| Head massage medium | `24 23 82 79 00 50 AB 41 0D` | 100 ms, once |
| Head massage high | `24 23 82 79 00 78 83 41 0D` | 100 ms, once |
| Feet massage off | `24 23 82 7A 00 00 F8 41 0D` | 100 ms, once |
| Feet massage low | `24 23 82 7A 00 28 D0 41 0D` | 100 ms, once |
| Feet massage medium | `24 23 82 7A 00 50 A8 41 0D` | 100 ms, once |
| Feet massage high | `24 23 82 7A 00 78 80 41 0D` | 100 ms, once |
| White light on | `24 23 80 F1 00 00 71 41 0D` | 100 ms, once |
| White light off | `24 23 80 F2 00 00 72 41 0D` | 100 ms, once |
| Flat | `24 23 55 55 00 00 00 41 0D` | 0 ms, once |
| TV | `24 23 80 0A 00 00 8A 41 0D` | 0 ms, once |
| Zero gravity | `24 23 80 0B 00 00 8B 41 0D` | 0 ms, once |
| Lounge | `24 23 80 0C 00 00 8C 41 0D` | 0 ms, once |
| Massage timer 10 minutes | `24 23 82 7B 00 00 F9 41 0D` | 100 ms, once |
| Massage timer 20 minutes | `24 23 82 7C 00 00 FE 41 0D` | 100 ms, once |
| Massage timer 30 minutes | `24 23 82 7D 00 00 FF 41 0D` | 100 ms, once |
| Raise back | `24 23 00 02 00 00 02 41 0D` | Every 100 ms while held |
| Lower back | `24 23 00 01 00 00 01 41 0D` | Every 100 ms while held |
| Raise legs | `24 23 00 08 00 00 08 41 0D` | Every 100 ms while held |
| Lower legs | `24 23 00 04 00 00 04 41 0D` | Every 100 ms while held |
| Increase massage timer | `00 02 00 00` | 0 ms, once |

| Color | Power on at 300 ms | Component at 400 ms | Component at 500 ms | Component at 600 ms |
|---|---|---|---|---|
| Blue | `24 23 80 F1 00 00 71 41 0D` | `24 23 80 E8 00 02 6A 41 0D` | `24 23 80 E9 00 52 3B 41 0D` | `24 23 80 EA 00 77 1D 41 0D` |
| Green | `24 23 80 F1 00 00 71 41 0D` | `24 23 80 E8 00 00 68 41 0D` | `24 23 80 E9 00 40 29 41 0D` | `24 23 80 EA 00 00 6A 41 0D` |
| Light blue | `24 23 80 F1 00 00 71 41 0D` | `24 23 80 E8 00 02 6A 41 0D` | `24 23 80 E9 00 78 11 41 0D` | `24 23 80 EA 00 32 58 41 0D` |
| Purple | `24 23 80 F1 00 00 71 41 0D` | `24 23 80 E8 00 50 38 41 0D` | `24 23 80 E9 00 02 6B 41 0D` | `24 23 80 EA 00 77 1D 41 0D` |
<!-- /generated -->

#### Timing

Held movement sends a frame immediately and then every 100 ms. Releasing the
control ends the refresh. After a one-shot preset, **Stop all** writes Back up
twice at a 100 ms interval and ends the refresh. The color sequence powers
on the light at 300 ms and sends three components at 400, 500 and 600 ms from
the start of the command. Home Assistant serializes the sequence and binds all
four writes to the same subscription.

The massage timer offers 10, 20 and 30 minutes. Home Assistant keeps the
connection open while counting down and sends head and foot massage off when
it expires. Two-address pairs need concurrent Bluetooth connections to start
this countdown. **Increase massage timer** sends the app's separate receiver
command. It does not change Home Assistant's countdown. The receiver's
timer behavior remains unverified.

#### Notifications

Status bytes remain diagnostic; they do not report positions. The subscription
and app UI filter are distinct roles in the table. HHC's subscription does not
match the app UI filter, so its bytes are not promoted to native measured state.
Short buffers are retained without indexing beyond their length. No header,
checksum or position unit is inferred.

#### Services

Use `number.set_value` for HHC's head and foot massage levels. Use `button.press`
for relative massage steps and all-massage off. The numbers start unknown;
a delivered relative step makes its zone's absolute level unknown, and a
delivered all-massage off command sets both commanded levels to zero.
Use `light.turn_on` and `light.turn_off` for power and `select.select_option`
for the four HHC colors. The light shows on after the power frame succeeds. The
color select shows the last complete color sequence. A separate power command or
an interrupted sequence that delivered its power frame clears that selection.
Retiring the subscription clears the assumed massage levels and light settings.
No app-specific action or combined control is registered.

#### Evidence

Based on Intellibed Sleep Genius 2.1.67 (`com.mobile.intellibed`). Frozen literals:
`tests/fixtures/intellibed/vectors.json`; native and byte tests: `tests/test_intellibed.py`
and `tests/test_intellibed_levels.py`.
