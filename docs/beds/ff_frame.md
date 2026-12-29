# Solace, Woosa Sleep, BedSense, Adjustable bed, Motion Bed and ELECTROBED

**Status:** Partly tested (the Solace S4-Y layout and Woosa Sleep work; the other profiles need testing)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed), Bonopaws and [Richard Hopton](https://github.com/richardhopton/smartbed-mqtt)

**Testing:** Woosa Sleep was confirmed in [#606](https://github.com/kristofferR/ha-adjustable-bed/issues/606).

One wire codec (`FF FF FF FF ...` frames on one FFE1 characteristic) serves the
**Solace** routes, **Woosa Sleep**, **BedSense**, **Adjustable bed**, **Motion Bed**, **Sophie**,
**Sealy FlexiRest** and **ELECTROBED S3-4**.
See [Protocol codecs and app profiles](../design/protocol-codecs.md) for the architecture.

The apps overlap, but each has its own features. Each bed type and variant is
chosen in setup or by its own Bluetooth name rules; a name another app also uses
never switches you to that app's controls.

## Known Models

- Solace hospital/care beds and some medical adjustable beds
- Sealy adjustable bases (MotionFlex, `SealyMF*` names)
- QMS-series beds (QMS-IQ, QMS-I06, QMS-LQ, QMS-L04, QMS-JQ-D, QMS-NQ, QMS-MQ,
  QMS2, QMS3, QMS4, etc.) and S-series beds (S3-2, S3-3, S3-4, S4-N, S4-Y, S5-Y, S6-Y)
- Woosa Sleep adjustable bases controlled by the Woosa Sleep app (Android and iOS)
- BedSense app layouts: BEDSENSE-850, BEDSENSE-890, BEDSENSE-1150, BEDSENSE-1050,
  BEDSENSE-250, BEDSENSE-150, BEDSENSE-350, Resten Hi-Low and the app's Default layout
- Adjustable bed 8.0 models in the [Adjustable bed setup](#adjustable-bed-80).
- Motion Bed modular products: TL-B motor module, TL-A air massage, TL-W thermal
  control and the TL-Q hub
- ELECTROBED app: S3-4 beds

Bluetooth names such as `QMS-MQ` and `QMS2` are used by several of these apps,
so the name does not tell which app's controls your bed needs.

## Apps

| Analyzed | App | Package ID | Profile |
|----------|-----|------------|---------|
| ✅ | [HomeKobo](https://play.google.com/store/apps/details?id=com.ly.homekobo) 1.4 | `com.ly.homekobo` | [Solace name routes](#solace-name-routes) (Home K1, Home K2, Home W4) |
| ✅ | [Sealy MotionFlex](https://play.google.com/store/apps/details?id=com.sealy.motionflex) 1.0.5 | `com.sealy.motionflex` | [Solace name routes](#solace-name-routes) (MotionFlex) |
| ✅ | [Sweet Night](https://play.google.com/store/apps/details?id=com.sn.dianqi) 1.0.6 | `com.sn.dianqi` | [Solace name routes](#solace-name-routes) (common) |
| ✅ | [Woosa Sleep](https://play.google.com/store/apps/details?id=com.sn.woosa) 1.1.9 (13) | `com.sn.woosa` | [Woosa Sleep](#woosa-sleep) |
| ✅ | Sleep Sophie 4.0 (4) | `com.sddq.sophie` | [Sleep Sophie](#sleep-sophie) |
| ✅ | [BedSense](https://play.google.com/store/apps/details?id=com.fenmenbielei.bedsense) 1.8 (18) | `com.fenmenbielei.bedsense` | [BedSense](#bedsense) |
| ✅ | Adjustable bed 8.0 (8) | `com.wnhz.shidaodianqi` | [Adjustable bed 8.0](#adjustable-bed-80) |
| ✅ | [Motion Bed](https://play.google.com/store/apps/details?id=com.sn.blackdianqi) 1.24 (34), 1.36 (36) | `com.sn.blackdianqi` | [Motion Bed](#motion-bed) |
| ✅ | [ELECTROBED](https://apkpure.net/electrobed/com.sn.b4u) 1.6 (6) | `com.sn.b4u` | [ELECTROBED S3-4](#electrobed-s3-4) |
| ✅ | [Stareep](https://play.google.com/store/apps/details?id=com.dreame.yuexsleep) 1.1.0 (17) | `com.dreame.yuexsleep` | [Stareep R3 (FI)](stareep.md#r3-fi) |

- Bedsense Bases (`com.ore.bedsense`) is a different app and wire format; see its
  [profile](keeson.md#ore-comfort-bed-profiles).
- Motion Bed and Woosa Sleep share a developer (`com.sn` prefix) but are separate
  profiles; Motion Bed never changes the Solace routes.
- The [Stareep R3 profile](stareep.md#r3-fi) shares the fixed-frame encoders.
  It binds to the selected receiver's live GATT roles.

## Features

| Feature | Solace name routes | Woosa Sleep | BedSense | Motion Bed | ELECTROBED S3-4 |
|---------|--------------------|-------------|----------|------------|-----------------|
| Motor Control | ✅ Back and legs; head plus hip (K1) or lumbar (K2); bed height and tilt on the S4-Y | ✅ Back and legs | ✅ Per layout: back, waist/hip, head, legs, back and leg, lift, rise and fall | ✅ Your layout's controls, including split and linked sides | ✅ Back, Legs and Lift |
| Position Feedback | ❌ | ❌ | ❌ | ⚠️ Raw positions A–D (units unknown) | ❌ |
| Presets | ✅ Flat, Zero-G, Anti-Snore, TV on every identified route (none on beds whose route is unknown); relaxing bedtime on MotionFlex | ✅ Flat, Favourite, Anti-Snore, TV, Zero-G | ✅ Flat, TV, Zero Gravity, Anti Snore where your layout has them | ✅ The app's named presets, recall and save | ❌ |
| Memory Presets | ✅ 2 numbered slots | ✅ 1 Favourite slot, saves for four stored presets | ✅ Five recalls and saves, plus clear buttons | ✅ As named in the app | ❌ |
| Massage | ⚠️ HomeKobo routes only (zones, wave, timers) | ✅ Back and leg levels 0–3, four modes, timers, steps, Off | ✅ Head/foot, wave, timers | ✅ Bed massage; TL-A air programs and pressure | ❌ |
| Lights | ⚠️ MotionFlex levels 0–10 and timers; timers only on HomeKobo and Sweet Night routes | ✅ Levels 0–10, timed lighting, Off | ⚠️ Light-duration buttons only | ✅ | ❌ |
| Audio, clock and alarm | ⚠️ MotionFlex | ⚠️ Alarm only | ❌ | ✅ | ❌ |
| Sleep, thermal and hub controls | ❌ | ❌ | ❌ | ✅ Sleep angles, calibration, timers, reports; TL-W thermal; TL-Q modules | ❌ |
| Wi-Fi provisioning and cloud | ❌ | ❌ | ❌ | ❌ | ❌ |
| Hold until release | ✅ ([renewable](../SERVICES.md#renewable-holds), latched: up to 10 s, then STOP); ❌ on the older S4-Y route and on beds whose route is unknown | ✅ ([renewable](../SERVICES.md#renewable-holds), latched: up to 10 s, then STOP) | ✅ ([renewable](../SERVICES.md#renewable-holds), latched: up to 10 s, then STOP) | ❌ | ✅ ([renewable](../SERVICES.md#renewable-holds), up to 10 s, then STOP) |

## Choosing a profile

- **Solace** (bed type `solace`, variant `auto`) picks the narrowest route its
  Bluetooth name allows (see [Solace name routes](#solace-name-routes)). For
  beds that use the HomeKobo app, answer **HomeKobo app** (variant
  `homekobo`), and for the Woosa Sleep app **Woosa Sleep app** (variant
  `woosa`), in the [Solace question](#home-assistant-setup).
- **BedSense** (bed type `bedsense`) is an explicit choice; its layout comes from
  the Bluetooth name or a `bedsense_1` to `bedsense_9` variant.
- **Adjustable bed app (QMS / Tri-mix)** (bed type `qms_trimix`) requires explicit
  selection of the app, the model and the confirmed Bluetooth address.
- **Motion Bed** (bed type `motion_bed`) is an explicit choice that follows the
  app's ordered name routing.
- **ELECTROBED app** (bed type `electrobed`) is an explicit choice for
  S3-4, QMS-NQ, QMS3, QMS-MQ and S5-Y beds.

### Home Assistant setup

QMS and similar names are shared by several apps, so choosing the **HomeKobo, Sealy MotionFlex and Sweet Night apps · Solace** row,
or a bed detected as Solace, asks which app you use:

| Answer | Route |
|---|---|
| Sealy MotionFlex or Sweet Night app | [Solace name routes](#solace-name-routes), variant `auto` |
| Sealy MotionFlex app | [Solace name routes](#solace-name-routes), variant `motion_flex` |
| HomeKobo app | [Solace name routes](#solace-name-routes), variant `homekobo` |
| Woosa Sleep app | [Woosa Sleep](#woosa-sleep), after a note on its own Favourite, massage, light and alarm controls |
| Sleep Sophie app | [Sleep Sophie](#sleep-sophie), variant `sleep_sophie` |
| Motion Bed app | [Motion Bed](#motion-bed), a separate bed type |
| BedSense app | [BedSense](#bedsense), a separate bed type, then its layout |
| Keep the detected or saved controls | The detected or chosen route |

The **Woosa Sleep app** row in the bed-type list answers the question itself and
shows the same note. For an existing bed, open the entry's three-dot menu and
**Reconfigure** (see
[Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed));
**Keep the detected or saved controls** leaves the entry as it is. An older
Solace entry on the name routes is asked once, through a repair, whether it uses
Woosa Sleep. A Solace route change has nothing to check, because the controller
never refuses a link. A
review lists the added and removed controls before **Apply this change** saves
it. **Configure** keeps routine settings; the app changes only through
**Reconfigure**.

<!-- generated:ff-frame-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### Solace routes

| Route | Key | Axes | Presets | Memory | Status query | Massage | Lights | Extras |
|---|---|---|---|---|---|---|---|---|
| Common | `common` | back, legs | yes | 2 slots | Q2 | none | light timer | none |
| Home W4 | `home_w4` | back, legs | yes | 2 slots | Q2 | massage | light timer | none |
| Home K1 | `home_k1` | back, legs, head, hip | yes | 2 slots | Q1 | massage, circulation | light timer | none |
| Home K2 | `home_k2` | back, legs, head, lumbar | yes | 2 slots | Q1 (Q2 for compound names) | massage, circulation | light timer | none |
| MotionFlex | `motion_flex` | back, legs | yes | 2 slots | Q2 | massage | light levels, light timer | relaxing bedtime, audio, alarm, clock sync |
| Woosa Sleep | `woosa` | back, legs | yes | 1 slot | Woosa | massage | light levels, light timer | alarm |
| Sophie | `sophie` | back, legs | yes | 2 slots | Named03 / fallback09 | massage | light levels, light timer | none |
| Sleep Sophie | `sleep_sophie` | back, legs | yes | 2 slots | Seven name-selected schedules | massage | light timer | none |
| Legacy S4-Y | `legacy_s4_y` | back, legs, bed_height, tilt | yes | 2 slots | none, no notifications | none | none | none |
| Unverified | `unverified` | back, legs | no | 0 slots | none, no notifications | none | none | none |

### Timing

Offsets count from notification start. Movement and STOP timing are in [STOP and
release behavior](#stop-and-release-behavior).

| Profile | Startup | Other pacing |
|---|---|---|
| Common | +300 ms: Q2 queries, 500 ms apart | none |
| Home W4 | +300 ms: Q2 queries, 500 ms apart | none |
| Home K1 | +300 ms: Q1 queries, 500 ms apart | none |
| Home K2 | +300 ms: Q1 (Q2 for compound names) queries, 500 ms apart | none |
| MotionFlex | +300 ms: clock, Q2 queries, light status, 500 ms apart | none |
| Sophie | Sophie startup schedule | none |
| Sleep Sophie | Sleep Sophie startup schedule | none |
| Legacy S4-Y | none | none |
| Unverified | none | none |
| Woosa Sleep | Woosa startup schedule | presets: STOP, 200 ms, preset; massage start steps 400 ms apart; after a save, each preset query 300 ms apart |
| BedSense | read every FFE1 characteristic after 200 ms; memory queries from +2000 ms, 200 ms apart | memory refresh: +2000 ms, then 200 ms apart |
| Adjustable bed 8.0 | subscribe, read FFE1 after 200 ms, query at +2000 ms | five memory queries, 200 ms apart |
| ELECTROBED | FFE1 notifications; startup clock and queries | tap: 1000 ms, then release |

### Woosa startup schedule

Both app startup workers, serialized; equal offsets keep their order.

| Offset | Bytes (hex) |
|---|---|
| 500 ms | `FF FF FF FF 02 00 0E 0B 00 17 04` |
| 600 ms | `FF FF FF FF 03 00 28 00 03 9F 09` |
| 900 ms | `FF FF FF FF 03 00 18 00 03 9F 06` |
| 1000 ms | clock |
| 1200 ms | `FF FF FF FF 03 00 20 00 03 1E CB` |
| 1500 ms | `FF FF FF FF 01 00 0A 0B 0F 21 04` |
| 1500 ms | `FF FF FF FF 03 00 38 00 03 9E CC` |
| 1500 ms | `FF FF FF FF 05 00 05 FF 23 C7 28` |

### BedSense layouts

| Type | Movement axes | App actions |
|---|---|---|
| 1 | back, waist, back_and_leg, legs | 51 |
| 2 | back, waist, head, legs | 51 |
| 3 | back, waist, head, legs | 51 |
| 4 | back, hip, head, legs | 53 |
| 5 | back, hip, head, legs | 53 |
| 6 | back | 39 |
| 7 | back, legs | 43 |
| 8 | back, rise_and_fall | 41 |
| 9 | back, hip, lift, legs | 49 |

### Motion Bed actions

714 app actions over 190 distinct frames; which ones appear depends on the layout,
module and state.
<!-- /generated -->

## Wire codec

`codec/ff_frame.py` builds every frame the profiles send.

### Transports

<!-- generated:ff-frame-transports -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Service | Write and notify | Profiles |
|---|---|---|
| `0000ffe0-0000-1000-8000-00805f9b34fb` (advertised, not required) | `0000ffe1-0000-1000-8000-00805f9b34fb` | Solace routes, Woosa Sleep, BedSense, Motion Bed, Sophie, Sleep Sophie, and Sealy FlexiRest |
| Any discovered service | `0000ffe1-0000-1000-8000-00805f9b34fb` (qualified read/notify; last instance writes) | Adjustable bed 8.0 |
| Any discovered service | `0000ffe1-0000-1000-8000-00805f9b34fb` (one writable instance) | ELECTROBED |
<!-- /generated -->

- Every app traverses all discovered services; none requires the service UUID.
- No profile uses authentication, bonding, a PIN, MTU negotiation or encryption.
- Each profile's Setup says which FFE1 characteristic it subscribes to and
  writes when several exist.

### Framing and checksum

Every frame starts `FF FF FF FF`. The fifth byte (the kind) selects the trailer:

| Kind | Layout | Trailer |
|------|--------|---------|
| `05` | `FF FF FF FF 05 00 <group> <arg> <code>`, 11 bytes | CRC-16/MODBUS |
| `03` | `FF FF FF FF 03 00 <register> 00 <count>`, 11 bytes | CRC-16/MODBUS |
| `01`, `02` | `FF FF FF FF <kind> 00 <opcode> <length> <payload>`; `length` counts the whole frame | 16-bit sum |
| `FE`, `FF` | Motion Bed module frames (`FF` air, `FE` thermal) | CRC-16/MODBUS |

- **CRC-16/MODBUS**: initial value `FFFF`, reflected polynomial `A001`, over every
  preceding byte including the header, appended low byte first.
- **Sum**: the sum of every preceding byte, appended little-endian. The header
  alone sums to `03FC`, so every frame carries two trailer bytes.
- The apps ship most frames as fixed hex literals. They all follow these two
  rules except the BedSense background-tap frame (`FF FF FF FF 05 00 00 00 00 D8 14`),
  whose trailer is not its CRC. No control sends it.
- Motion Bed module builders keep the app's fixed length bytes, which do not
  always count the frame.

### Command encoders

| Encoder | Frame |
|---------|-------|
| `control(code, arg=0, group=0)` | Kind `05` control frame |
| `query(register, count)` | Kind `03` status query |
| `summed(kind, opcode, payload)` | Kind `01`/`02` frame with its length byte |
| `clock(now, weekday)` | `01 00 01 11` with BCD hour, minute, second, raw weekday 1-7, BCD year, month, day |
| `alarm(...)` | `01 00 02 13` with switch, BCD hour, BCD minute, `00`, weekday mask, repeat, mode, massage, sound |
| `with_crc(body)`, `with_sum(body)` | Trailers for module frames and fixed-length builders |

The tables below cover the Solace routes and Woosa. BedSense and Motion Bed have
their own tables in their sections.

#### Motion

<!-- generated:ff-frame-motion -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Axis | Up | Down | Routes |
|---|---|---|---|
| Back | `FF FF FF FF 05 00 00 00 03 97 01` | `FF FF FF FF 05 00 00 00 04 D6 C3` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y, Unverified |
| Legs | `FF FF FF FF 05 00 00 00 06 57 02` | `FF FF FF FF 05 00 00 00 07 96 C2` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y, Unverified |
| Head | `FF FF FF FF 05 00 00 00 01 16 C0` | `FF FF FF FF 05 00 00 00 02 56 C1` | Home K1, Home K2 |
| Hip | `FF FF FF FF 05 00 00 00 0D 16 C5` | `FF FF FF FF 05 00 00 00 0E 56 C4` | Home K1 |
| Lumbar | `FF FF FF FF 05 00 00 00 0D 16 C5` | `FF FF FF FF 05 00 00 00 0E 56 C4` | Home K2 |
| Bed height | `FF FF FF FF 05 00 00 00 21 17 18` | `FF FF FF FF 05 00 00 00 22 57 19` | Legacy S4-Y |
| Tilt | `FF FF FF FF 05 00 00 00 28 D7 1E` | `FF FF FF FF 05 00 00 00 29 16 DE` | Legacy S4-Y |

STOP is `FF FF FF FF 05 00 00 00 00 D7 00` on every route. Woosa's leg-down
control sends Flat.
<!-- /generated -->

#### Presets

<!-- generated:ff-frame-presets -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

Programming a named preset is Woosa only; the other routes recognize these program
frames in replies and echoes.

| Preset | Recall | Recall while selected | Program | Clear | Routes |
|---|---|---|---|---|---|
| Flat | `FF FF FF FF 05 00 00 00 08 D6 C6` | n/a | n/a | n/a | every route with presets except Legacy S4-Y |
| Flat (legacy all-flat) | `FF FF FF FF 05 00 00 00 2A 56 DF` | n/a | n/a | n/a | Legacy S4-Y |
| TV | `FF FF FF FF 05 00 00 00 05 17 03` | `FF FF FF FF 05 00 00 51 05 2A 93` | `FF FF FF FF 05 00 00 50 05 2B 03` | `FF FF FF FF 05 00 00 5F 05 2E F3` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y |
| Zero-G | `FF FF FF FF 05 00 00 00 09 17 06` | `FF FF FF FF 05 00 00 91 09 7A 96` | `FF FF FF FF 05 00 00 90 09 7B 06` | `FF FF FF FF 05 00 00 9F 09 7E F6` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y |
| Anti-Snore (Woosa: Love) | `FF FF FF FF 05 00 00 00 0F 97 04` | `FF FF FF FF 05 00 00 F1 0F D2 94` | `FF FF FF FF 05 00 00 F0 0F D3 04` | `FF FF FF FF 05 00 00 FF 0F D6 F4` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y |
| Relaxing bedtime | `FF FF FF FF 05 00 00 00 6A 57 2F` | n/a | n/a | n/a | MotionFlex |
<!-- /generated -->

#### Memory

<!-- generated:ff-frame-memory -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Slot | Recall | Program | Program while selected | Routes |
|---|---|---|---|---|
| 1 | `FF FF FF FF 05 00 00 A1 0A 2E 97` | `FF FF FF FF 05 00 00 A0 0A 2F 07` | `FF FF FF FF 05 00 00 AF 0A 2A F7` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie, Legacy S4-Y |
| 2 | `FF FF FF FF 05 00 00 B1 0B E2 97` | `FF FF FF FF 05 00 00 B0 0B E3 07` | `FF FF FF FF 05 00 00 BF 0B E6 F7` | Common, Home W4, Home K1, Home K2, MotionFlex, Sophie, Sleep Sophie, Legacy S4-Y |

Woosa saves its Favourite slot with the program frame only.
<!-- /generated -->

#### Massage

<!-- generated:ff-frame-massage -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Bytes (hex) | Routes |
|---|---|---|
| Head + | `FF FF FF FF 05 00 00 00 10 D6 CC` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Head - | `FF FF FF FF 05 00 00 00 11 17 0C` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Foot + | `FF FF FF FF 05 00 00 00 12 57 0D` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Foot - | `FF FF FF FF 05 00 00 00 13 96 CD` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Stop | `FF FF FF FF 05 00 00 00 1C D6 C9` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Timer 10 min | `FF FF FF FF 05 00 00 00 16 56 CE` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Timer 20 min | `FF FF FF FF 05 00 00 00 17 97 0E` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Timer 30 min | `FF FF FF FF 05 00 00 00 18 D7 0A` | Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Wave + | `FF FF FF FF 05 00 00 00 14 D7 0F` | Home W4, Home K1, Home K2, MotionFlex, Sophie, Sleep Sophie |
| Wave - | `FF FF FF FF 05 00 00 00 15 16 CF` | Home W4, Home K1, Home K2, MotionFlex, Sophie, Sleep Sophie |
| Cycle full body | `FF FF FF FF 05 00 05 00 E4 C7 4A` | Home K1, Home K2 |
| Cycle head | `FF FF FF FF 05 00 05 00 E3 86 88` | Home K1, Home K2 |
| Cycle leg | `FF FF FF FF 05 00 05 00 E5 06 8A` | Home K1, Home K2 |
| Cycle hip | `FF FF FF FF 05 00 05 00 E6 46 8B` | Home K1 |
| Cycle lumbar | `FF FF FF FF 05 00 05 00 E6 46 8B` | Home K2 |

**Woosa massage levels and modes**

| Command | Bytes (hex) |
|---|---|
| Head level 0 | `FF FF FF FF 05 00 00 00 4F 96 F4` |
| Head level 1 | `FF FF FF FF 05 00 00 00 50 D7 3C` |
| Head level 2 | `FF FF FF FF 05 00 00 00 51 16 FC` |
| Head level 3 | `FF FF FF FF 05 00 00 00 52 56 FD` |
| Foot level 0 | `FF FF FF FF 05 00 00 00 53 97 3D` |
| Foot level 1 | `FF FF FF FF 05 00 00 00 54 D6 FF` |
| Foot level 2 | `FF FF FF FF 05 00 00 00 55 17 3F` |
| Foot level 3 | `FF FF FF FF 05 00 00 00 56 57 3E` |
| Mode 1 | `FF FF FF FF 05 00 00 00 57 96 FE` |
| Mode 2 | `FF FF FF FF 05 00 00 00 58 D6 FA` |
| Mode 3 | `FF FF FF FF 05 00 00 00 59 17 3A` |
| Mode 4 | `FF FF FF FF 05 00 00 00 5A 57 3B` |
| Mode step | `FF FF FF FF 05 00 05 00 14 C7 0E` |

##### Woosa massage replies

| Reply | Level or mode 0-3 (mode 1-4) |
|---|---|
| Head | `FF FF FF FF 05 00 00 01 00 D6 90`, `FF FF FF FF 05 00 00 01 1E 56 98`, `FF FF FF FF 05 00 00 01 1F 97 58`, `FF FF FF FF 05 00 00 01 20 D7 48` |
| Foot | `FF FF FF FF 05 00 00 02 00 D6 60`, `FF FF FF FF 05 00 00 02 21 16 78`, `FF FF FF FF 05 00 00 02 22 56 79`, `FF FF FF FF 05 00 00 02 23 97 B9` |
| Mode | `FF FF FF FF 05 00 00 03 24 D7 EB`, `FF FF FF FF 05 00 00 03 25 16 2B`, `FF FF FF FF 05 00 00 03 26 56 2A`, `FF FF FF FF 05 00 00 03 27 97 EA` |
<!-- /generated -->

#### Lights

<!-- generated:ff-frame-lights -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Bytes (hex) | Routes |
|---|---|---|
| Level 0 | `FF FF FF FF 05 00 00 00 23 96 D9` | MotionFlex, Woosa Sleep, Sophie |
| Level 1 | `FF FF FF FF 05 00 00 01 23 97 49` | MotionFlex, Woosa Sleep, Sophie |
| Level 2 | `FF FF FF FF 05 00 00 02 23 97 B9` | MotionFlex, Woosa Sleep, Sophie |
| Level 3 | `FF FF FF FF 05 00 00 03 23 96 29` | MotionFlex, Woosa Sleep, Sophie |
| Level 4 | `FF FF FF FF 05 00 00 04 23 94 19` | MotionFlex, Woosa Sleep, Sophie |
| Level 5 | `FF FF FF FF 05 00 00 05 23 95 89` | MotionFlex, Woosa Sleep, Sophie |
| Level 6 | `FF FF FF FF 05 00 00 06 23 95 79` | MotionFlex, Woosa Sleep, Sophie |
| Level 7 | `FF FF FF FF 05 00 00 07 23 94 E9` | MotionFlex, Woosa Sleep, Sophie |
| Level 8 | `FF FF FF FF 05 00 00 08 23 91 19` | MotionFlex, Woosa Sleep, Sophie |
| Level 9 | `FF FF FF FF 05 00 00 09 23 90 89` | MotionFlex, Woosa Sleep, Sophie |
| Level 10 | `FF FF FF FF 05 00 00 0A 23 90 79` | MotionFlex, Woosa Sleep, Sophie |
| Status query | `FF FF FF FF 05 00 05 FF 23 C7 28` | MotionFlex, Woosa Sleep |
| Timer 10 min | `FF FF FF FF 05 00 00 00 19 16 CA` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Timer 8 hours | `FF FF FF FF 05 00 00 00 1A 56 CB` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Timer 10 hours | `FF FF FF FF 05 00 00 00 1B 97 0B` | Common, Home W4, Home K1, Home K2, MotionFlex, Woosa Sleep, Sophie, Sleep Sophie |
| Off | `FF FF FF FF 05 00 00 00 4B 97 37` | Woosa Sleep |

Routes with brightness offer an Off light timer, which sends level 0 (Woosa: Off).
<!-- /generated -->

#### Audio

<!-- generated:ff-frame-audio -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

Routes: MotionFlex.

| Command | Bytes (hex) |
|---|---|
| Music toggle | `FF FF FF FF 01 00 13 0B FF 1A 05` |
| Music off | `FF FF FF FF 01 00 13 0B 00 1B 04` |
| Volume query | `FF FF FF FF 01 00 15 0B 00 1D 04` |
| Music track 1 | `FF FF FF FF 01 00 13 0B 01 1C 04` |
| Music track 2 | `FF FF FF FF 01 00 13 0B 02 1D 04` |
| Music track 3 | `FF FF FF FF 01 00 13 0B 03 1E 04` |
| Music track 4 | `FF FF FF FF 01 00 13 0B 04 1F 04` |
| Music track 5 | `FF FF FF FF 01 00 13 0B 05 20 04` |
| Music volume 1 | `FF FF FF FF 01 00 14 0B 01 1D 04` |
| Music volume 2 | `FF FF FF FF 01 00 14 0B 02 1E 04` |
| Music volume 3 | `FF FF FF FF 01 00 14 0B 03 1F 04` |
| Music volume 4 | `FF FF FF FF 01 00 14 0B 04 20 04` |
| Music volume 5 | `FF FF FF FF 01 00 14 0B 05 21 04` |
| Alarm sound preview 1 | `FF FF FF FF 01 00 13 0B 81 9C 04` |
| Alarm sound preview 2 | `FF FF FF FF 01 00 13 0B 82 9D 04` |
| Alarm sound preview 3 | `FF FF FF FF 01 00 13 0B 83 9E 04` |
| Alarm sound preview 4 | `FF FF FF FF 01 00 13 0B 84 9F 04` |
| Alarm sound preview 5 | `FF FF FF FF 01 00 13 0B 85 A0 04` |
<!-- /generated -->

#### Queries

<!-- generated:ff-frame-queries -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

**Q1**

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 28 00 09 1F 0E` |
| 2 | `FF FF FF FF 03 00 31 00 09 CE C9` |
| 3 | `FF FF FF FF 03 00 16 00 09 7E C2` |
| 4 | `FF FF FF FF 03 00 1F 00 09 AE C0` |
| 5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` |

**Q2**

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 28 00 03 9F 09` |
| 2 | `FF FF FF FF 03 00 30 00 03 1F 0E` |
| 3 | `FF FF FF FF 03 00 18 00 03 9F 06` |
| 4 | `FF FF FF FF 03 00 20 00 03 1E CB` |
| 5 | `FF FF FF FF 03 00 38 00 03 9E CC` |

**Woosa preset queries** (also re-sent after each save)

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 28 00 03 9F 09` |
| 2 | `FF FF FF FF 03 00 18 00 03 9F 06` |
| 3 | `FF FF FF FF 03 00 20 00 03 1E CB` |
| 4 | `FF FF FF FF 03 00 38 00 03 9E CC` |

Woosa also sends init `FF FF FF FF 02 00 0E 0B 00 17 04` and alarm query
`FF FF FF FF 01 00 0A 0B 0F 21 04` at startup.

**BedSense Default (types 1-5, 9)**

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 16 00 09 7E C2` |
| 2 | `FF FF FF FF 03 00 1F 00 09 AE C0` |
| 3 | `FF FF FF FF 03 00 28 00 09 1F 0E` |
| 4 | `FF FF FF FF 03 00 31 00 09 CE C9` |
| 5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` |

**BedSense Types 6 and 8**

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 14 00 03 5F 05` |
| 2 | `FF FF FF FF 03 00 1C 00 03 DE C7` |
| 3 | `FF FF FF FF 03 00 24 00 03 5F 0A` |
| 4 | `FF FF FF FF 03 00 2C 00 03 DE C8` |
| 5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` |

**BedSense Type 7**

| Order | Bytes (hex) |
|---|---|
| 1 | `FF FF FF FF 03 00 18 00 03 9F 06` |
| 2 | `FF FF FF FF 03 00 20 00 03 1E CB` |
| 3 | `FF FF FF FF 03 00 28 00 03 9F 09` |
| 4 | `FF FF FF FF 03 00 30 00 03 1F 0E` |
| 5 | `FF FF FF FF 03 00 38 00 03 9E CC` |
<!-- /generated -->

#### Clock and alarm

- Clock: `clock(now, weekday)` with Home Assistant local time and the ISO weekday.
- Alarm switch byte: `01` enabled, `A1` disabled (Motion Bed modular alarms also
  `00` uninitialized). The weekday mask sets bit `1 << weekday` for weekdays 1-7;
  the repeat byte is `01` when any weekday map is present.

| Alarm field | Solace and Woosa values |
|-------------|-------------------------|
| Mode | `zero_g` `01`, `memory_1` `02`, `no_action` `03` |
| Sound | `none` `00`, `alarm` `01`, `music_1`-`music_5` `11`-`15` (MotionFlex only) |

### Responses

Replies arrive as notifications in the same framing. No app checks their
trailers. Each profile section names the replies it consumes:

- **Solace routes** and **Woosa**: substring parsers in `beds/solace/controller.py` and
  `beds/woosa.py` (preset state `03 06 00` or `03 12 00` after the header, program echoes,
  light, volume, alarm and Woosa massage replies).
- **BedSense**: the ordered memory-indicator rules in `profiles/ff_frame.py`.
- **Adjustable bed app (QMS / Tri-mix)**: the shared memory and accessory indicator parser with
  the app's additional default Q3 observation rules.
- **Motion Bed**: the state parser in `beds/motion_bed/state.py`.
- **ELECTROBED S3-4**: forwards raw notifications to support captures.

### STOP and release behavior

- STOP is the kind `05` frame with code `00` (see [Motion](#motion)) on every
  profile. Motion Bed air and thermal surfaces stop with their module's own
  frames (see [Motion Bed](#motion-bed)).
- Movement sends one start frame. Home Assistant sends STOP after a bounded
  window or on release or cancellation, with a fresh cancel event for cleanup.
  Solace and Woosa use 5 s, BedSense uses the motor pulse count times its delay,
  and Motion Bed uses the action's duration. See [Timing](#timing) for ELECTROBED.
- These windows are integration safety caps, not firmware timeouts.

### Vectors

`tests/ff_frame_vectors.py` lists each profile's frozen frames, including the
ELECTROBED S3-4 W11 manual controls and the pre-v5 controller's frames for the
Legacy S4-Y and Unverified routes. `tests/test_ff_frame_vectors.py` proves that
every literal round-trips through the codec byte for byte (the BedSense background-tap
frame, whose trailer is not its CRC, is listed separately and must not), and that every fixed frame a
profile can send is among its frozen literals.

## Profiles

### Solace name routes

**App:** [HomeKobo](https://play.google.com/store/apps/details?id=com.ly.homekobo) 1.4, `com.ly.homekobo`; [Sealy MotionFlex](https://play.google.com/store/apps/details?id=com.sealy.motionflex) 1.0.5, `com.sealy.motionflex`; [Sweet Night](https://play.google.com/store/apps/details?id=com.sn.dianqi) 1.0.6, `com.sn.dianqi`

**Status:** Partly tested (the legacy S4-Y layout is user-confirmed; the app routes need testing)

#### Setup

Bed type `solace` with variant `auto` or `homekobo` picks a route from the
observed Bluetooth name. Detection is limited to names beginning with the values below, plus
`My QMS2`; matching is case-folded. The route table in
[Choosing a profile](#choosing-a-profile) lists what each route exposes.

| Observed name | Route |
|---|---|
| `QMS-IQ`, `QMS-I06`, `QMS-LQ`, `QMS-L04`, then `QMS-NQ`, `QMS3` | Home K1 |
| `QMS-JQ-D`, `QMS4` | Home K2 |
| `QMS2`, `My QMS2`, `QMS-MQ` | Common; Home W4 with variant `homekobo` |
| `SealyMF*` | MotionFlex |
| Exact `S4-Y-<digits>-<id>` | Legacy S4-Y |
| Any unidentified manual entry | Unverified |

- HomeKobo and Sweet Night both route `QMS2` and `QMS-MQ`; only HomeKobo adds
  massage to them, so only variant `homekobo` uses the Home W4 route (HomeKobo's
  K2 presets and back and legs, plus massage). Variant `auto` keeps the Common
  route, and variant `woosa` the Woosa Sleep profile.
- A Home K2 name is a compound Q2 name when it also contains `qms-mq`, `qms2`,
  `qms3` or `s3-2`; it then uses the Q2 queries.
- Legacy S4-Y keeps a user-confirmed four-cover layout and the deployed legacy
  all-flat frame. Unverified entries keep back/legs movement and STOP only.
- A name merely containing `solace` is not detected. An FFE0 advertisement with
  an unmatched name defaults to Octo, with Solace, MotoSleep and (for its names)
  Motion Bed offered as alternatives.
- Woosa Sleep beds may also advertise an `ECBLE*` module that does not respond to
  bed commands; configure the `QMS-MQ-*` device.
- Routes with a status query subscribe to FFE1 even when angle sensing is
  disabled, because preset and accessory state arrive there.

#### Controls

- Movement covers follow the route's axes ([Motion](#motion)). K1's fourth axis
  is hip and K2's lumbar; both send the same frames.
- Flat, TV, Zero-G and Anti-Snore on every route with presets
  ([Presets](#presets)). TV, Zero-G and Anti-Snore send their "while selected"
  branch when the bed reports that preset selected.
- Two numbered memories ([Memory](#memory)). Programming sends the "while
  selected" branch when the slot is reported selected. Sweet Night's own Memory 2
  short press duplicates Memory 1; the integration sends the distinct Memory 2
  frame that HomeKobo and MotionFlex send.
- HomeKobo routes (Home K1, Home K2 and Home W4): head, foot and wave massage
  steps, stop and timers. K1 and K2 also have the full body, head and leg cycles,
  plus a fourth cycle named after the layout's fourth axis: hip on K1, lumbar on
  K2. Both send the same frame ([Massage](#massage)).
- Home K1 also has a Music position (`FF FF FF FF 05 00 00 00 28 D7 1E`) and Leg
  relaxation (`FF FF FF FF 05 00 00 00 29 16 DE`), each sent once.
- For a bed used with Sealy MotionFlex, choose **Sealy MotionFlex app** even if
  the Bluetooth name contains a shared `QMS` label. The automatic route still
  recognizes names starting with `SealyMF`. If the bed exposes FFE1 under
  several services, MotionFlex listens on each one and sends to the last.
- MotionFlex: back and foot massage steps, wave frequency, and 10-, 20- and
  30-minute timers. Select an active duration again or select **Off** to clear
  the timer and stop massage. The **Save or clear** preset buttons require
  confirmation because the bed clears an already saved position. A memory
  position the bed reports as cleared must be saved again before recall.
  If the position has not been reported on the open link, Home Assistant
  queries it before choosing which frame to send. Home Assistant waits for a
  new report after any save or clear before it will choose the next branch.
  A save or clear across receivers needs every selected position reported on
  open links. Select the matching **Both** button or select one **Save or
  clear** button per receiver. When the bed does not report a position,
  enable its **Save current position** button to save it explicitly. An
  explicit save can replace an existing position.
- MotionFlex: brightness 0-10, where level 0 is off; every route with presets
  except Legacy S4-Y has the three light timers ([Lights](#lights)).
  Selecting an active MotionFlex light timer again clears its displayed
  selection. Home Assistant shows **Off** when the last commanded light or
  massage timer elapses. The countdown is local and works between Bluetooth
  connections. Light brightness and massage levels still use their own state.
- MotionFlex: relaxing bedtime, **Music** and **Music off** buttons, a
  **Music track** select (tracks 1-5) showing the track last sent, and a
  **Speaker** media player that sets the volume (levels 1-5) and shows the
  level the bed reports ([Audio](#audio)). The bed reports its volume only when
  asked, so the volume query follows the startup queries, again on its own if a
  command interrupts them, and every volume change. With the **Release**
  Bluetooth connection the link can close before the startup query, so the
  volume stays unknown until the first change. The bed must report a speaker
  before its music, volume, alarm sound preview and relaxing bedtime controls
  are available. Each write needs a report from the current connection. For a
  Both action, both sides must report a speaker before either side sends.
  With sequential Bluetooth switching, use each side's controls separately.

#### Timing

See [Timing](#timing). Presets are single writes without STOP.

#### Notifications

- Q2 replies start with `FF FF FF FF 03 06 00`. Selectors `0A`, `0B`, `05`,
  `09` and `0F` mark Memory 1, Memory 2, TV, Zero-G and Anti-Snore selected.
- Q1 uses `FF FF FF FF 03 12 00` with `AA`, `AB`, `A5`, `A9` and `AF` on Home K1.
  The Home K2 app checks `AB` for both Memory 2 and TV. On K2 with Q1 the
  integration treats `AB` as Memory 2 and requires a TV program echo to
  change TV selection. Program echoes ([Presets](#presets), [Memory](#memory))
  set or clear individual flags on both query families.
- MotionFlex: brightness (`FF FF FF FF 05 00 01`, level in the next byte),
  music volume (`FF FF FF FF 01 00 15 0B`, the low nibble of the next byte,
  read as a decimal digit. Digits 1–5 map to HA volume steps, digits 0 and 6–9
  have no corresponding step, and A–F do not update the volume),
  no-alarm and audio availability (`FF FF FF FF 01 00 03 0B`) and alarm
  settings (`FF FF FF FF 01 00 04 13`) are decoded into controller state.
  An unset reply clears the stored schedule attributes. A save acknowledgement
  alone does not update the **Alarm** sensor. That sensor updates from a
  complete receiver status.

#### Services

- `adjustable_bed.set_alarm` (MotionFlex) programs enabled state, time,
  weekdays, bed action, massage and sound ([Clock and alarm](#clock-and-alarm)).
  QMS2 beds hide alarm massage and must report the alarm first so Home
  Assistant can keep that setting when editing the alarm. Audio-equipped beds
  offer five sounds and **Preview alarm sound** buttons. Other beds offer the
  built-in buzzer.
  Enable the **Reapply reported alarm** button to resave a schedule reported
  on the current connection, including a stored left- or right-side wake mode.
  If the reported time is invalid or the wake mode is unrecognized, that
  value stays unknown and the button is unavailable.
- `adjustable_bed.sync_clock` sends Home Assistant's local time to MotionFlex.
- `adjustable_bed.solace_audio` (5.1.0) is gone: the **Music track** select
  and the **Speaker** replace its track and volume operations. The Speaker's
  `volume_level` is (`volume` - 1) / 4 of the old 1-5 `volume`. Its volume
  query is sent by the Speaker itself. Use the **Preview alarm sound** buttons
  on Sealy MotionFlex ([migration](../SERVICES.md#solace)).

#### Evidence

Based on MotionFlex, HomeKobo and Sweet Night; Legacy S4-Y and Unverified send
the pre-v5 controller's frames. Useful
captures after release: one movement start and STOP per route, the five startup
status replies, Flat and one named preset per route, and Sweet Night's Memory 2
short press.

### Woosa Sleep

**App:** [Woosa Sleep](https://play.google.com/store/apps/details?id=com.sn.woosa) 1.1.9 (13), `com.sn.woosa`

**Status:** Tested (everything but the alarm, which the reporter does not use)

Reported in [#606](https://github.com/kristofferR/ha-adjustable-bed/issues/606#issuecomment-5982450770) and a [later comment](https://github.com/kristofferR/ha-adjustable-bed/issues/606#issuecomment-6610197925).

Behaves as the [Solace name routes](#solace-name-routes), except as below.

#### Setup

Detection: none. Choose **Woosa Sleep app** in the bed-type list or in the
[Solace question](#home-assistant-setup). For an existing Solace bed, open the
entry's three-dot menu, **Reconfigure**, and answer **Woosa Sleep app**.

- The app accepts names containing `QMS-MQ` or `QMS2`, which other apps share.
  Choose this profile from the app you use, not from the name.
- For a separate-address pair, separate the combined bed and configure each side first.
- Massage controls are enabled automatically.

#### Controls

- Back and legs. The leg-down arrow sends the Flat frame, as the app does.
- Favourite (Memory 1) recall is refused until the bed reports a saved
  Favourite. Saves exist for Favourite, Anti-Snore, TV and Zero-G.
- Anti-Snore is the app's **Love** preset; HA uses the reporter's iOS app and
  remote label.
- Lights: brightness 0-10, timers 10 min, 8 h and 10 h, and the dedicated Off
  frame ([Lights](#lights)). Turning the light on uses the last timer (10 min by
  default). Light state is optimistic and turns off when the timer elapses.
- Massage: back and leg levels 0-3, four modes, mode step, timers, steps and Off
  ([Massage](#massage)). Massage start sends Off, timer, back level, leg level and
  mode from the stored preferences (back 2, leg 2, mode 2, 10 min until set),
  and sends Off if interrupted. Steps stay within 0-3.
- No HomeKobo hip, lumbar or cycle controls, and no wave controls.

#### Timing

See [Timing](#timing) and [Woosa startup schedule](#woosa-startup-schedule).
Flat sends its frame alone; every other preset uses the STOP preamble.

#### Notifications

- Saved-preset replies start `FF FF FF FF 03 06 00` followed by `0A`
  (Favourite), `0F` (Love), `05` (TV) or `09` (Zero-G). They report that a
  saved position exists, not a measured angle.
- Massage replies set the back and leg levels and the mode
  ([Woosa massage replies](#woosa-massage-replies)).
- Byte 7 of any `FF FF FF FF 05 00` reply is kept as a diagnostic light
  candidate, never as light state.
- Alarm replies starting `FF FF FF FF 01 00 03 0B 00` report no alarm; replies
  starting `FF FF FF FF 01 00 04 13` carry enabled state, time, weekdays, action,
  massage and sound. The **Alarm** binary sensor shows them.

#### Services

`adjustable_bed.set_alarm` programs the controller alarm, then sends the
alarm query. Modes are `memory_1` (Favourite), `zero_g` and `no_action`; sound
is `none` or `alarm`. Save the Favourite position before choosing `memory_1`.

```yaml
action: adjustable_bed.set_alarm
data:
  device_id: YOUR_BED_DEVICE_ID
  enabled: true
  time: "07:30:00"
  weekdays: [monday, tuesday, wednesday, thursday, friday]
  wake_action: zero_g
  massage: false
  sound: alarm
```

Run it with `enabled: false` to disable the alarm. Saving an alarm does not
prove the hardware executed it.

#### Evidence

Based on Woosa Sleep. Useful captures after release: leg down versus Flat, the
four preset save and recall paths, brightness, clock and alarm, and runtime GATT
properties.

### BedSense

**App:** [BedSense](https://play.google.com/store/apps/details?id=com.fenmenbielei.bedsense) 1.8 (18), `com.fenmenbielei.bedsense`

**Status:** Not yet tested

#### Setup

Detection: none. Select **BedSense app** (`com.fenmenbielei.bedsense`) in manual
setup, then choose a layout or **Automatic (recommended)**, which takes it from
the Bluetooth name. Auto
uses the original, case-sensitive name; a custom HA display name does not
select the layout. The first matching rule wins:

| Type | Name rule | App layout |
| --- | --- | --- |
| 2 | `JQ-D` | BEDSENSE-890 |
| 1 | `JQ` or `NQ` | BEDSENSE-850 |
| 4 | `IQ` | BEDSENSE-1150 |
| 5 | `LQ` | BEDSENSE-1050 |
| 6 | `KQ` without `H` | BEDSENSE-250 |
| 7 | `MQ` or `UPS` | BEDSENSE-150 |
| 9 | `S4-2` | Resten Hi-Low |
| 8 | `H` without `S4` | BEDSENSE-350 |
| 3 | anything else | Default |

- The movement axes per type are in [BedSense layouts](#bedsense-layouts).
- The controller subscribes to and reads every FFE1 characteristic, then writes
  to the last one. It writes without response when that property exists,
  otherwise with response.
- The type 3 waist label reads HIP while pressed in the app; HA keeps the idle
  label. The axes shown do not tell how many motors the bed has.

##### Home Assistant setup

Select **BedSense app** and a layout, or **Automatic (recommended)** for its
case-sensitive Bluetooth-name layout rule. Layout owns the motion controls;
generic motor count, massage and angle-sensing choices are hidden. The original
Bluetooth name and layout belong to each side of a two-address pair. There is no
single-address left/right command. This profile section covers all nine
layouts, memory indicators and app-labelled massage/light actions.

#### Controls

Every action is a row of the command table at the end of this section; **Types**
lists the layouts that expose it.

- Covers send one movement frame and release with STOP after the motor pulse
  window. RISE and DECLINE (type 9) are single clicks without release.
- Memory: five recalls and saves with explicit clear buttons. Slots 1 and 2
  need a saved indicator; slots 3 to 5 recall the stored or the built-in TV,
  Zero Gravity and Anti Snore by the indicator. Types 6 and 8 replace slot 5
  with the special Flat Bed and have no slot-5 clear.
- Movement loops on types 1-5 (type 3 has its own whole-bed frame): the bed raises
  and lowers one section, or all of it, until Stop. The app calls them circulation
  or cycle. They are on its motor page, behind a switch that turns the section
  tiles from hold-to-move into tap-to-loop. An earlier release showed them as
  massage.
- Massage steps and wave on every layout. The **Massage timer** select sends
  the layout's timers, and its Off sends the cancel frame; choosing the running
  timer again keeps it. Step counters clamp at 0-3 (wave 0-4) but every tap
  writes.
- Light durations only, as the **Light timer** select: there is no off,
  brightness or colour command.
- Memory indicators are queried on every connection; there is no refresh button.

<!-- generated:ff-frame-bedsense -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Row | Action | Bytes (hex) | Types |
|---|---|---|---|
| C001 | back up | `FF FF FF FF 05 00 00 00 03 97 01` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C002 | back down | `FF FF FF FF 05 00 00 00 04 D6 C3` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C003 | head up | `FF FF FF FF 05 00 00 00 01 16 C0` | 2, 3, 4, 5 |
| C004 | head down | `FF FF FF FF 05 00 00 00 02 56 C1` | 2, 3, 4, 5 |
| C005 | lift up | `FF FF FF FF 05 00 00 00 01 16 C0` | 9 |
| C006 | lift down | `FF FF FF FF 05 00 00 00 02 56 C1` | 9 |
| C007 | waist up (TYPE 3 pressed label HIP) | `FF FF FF FF 05 00 00 00 0D 16 C5` | 1, 2, 3 |
| C008 | waist down (TYPE 3 pressed label HIP) | `FF FF FF FF 05 00 00 00 0E 56 C4` | 1, 2, 3 |
| C009 | hip up | `FF FF FF FF 05 00 00 00 0D 16 C5` | 4, 5, 9 |
| C010 | hip down | `FF FF FF FF 05 00 00 00 0E 56 C4` | 4, 5, 9 |
| C011 | leg up | `FF FF FF FF 05 00 00 00 06 57 02` | 1, 2, 3, 4, 5, 7, 9 |
| C012 | leg down | `FF FF FF FF 05 00 00 00 07 96 C2` | 1, 2, 3, 4, 5, 7, 9 |
| C013 | rise and fall up | `FF FF FF FF 05 00 00 00 06 57 02` | 8 |
| C014 | rise and fall down | `FF FF FF FF 05 00 00 00 07 96 C2` | 8 |
| C015 | back and leg up | `FF FF FF FF 05 00 00 00 2B 97 1F` | 1 |
| C016 | back and leg down | `FF FF FF FF 05 00 00 00 2C D6 DD` | 1 |
| C017 | Release / quick-background or light-background tap | `FF FF FF FF 05 00 00 00 00 D7 00` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C018 | Movement or massage background tap (physical meaning unverified) | `FF FF FF FF 05 00 00 00 00 D8 14` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C019 | whole bed movement loop | `FF FF FF FF 05 00 05 00 E4 C7 4A` | 1, 2, 4, 5 |
| C020 | whole bed movement loop, type 3 | `FF FF FF FF 05 00 00 00 E7 97 4A` | 3 |
| C021 | back and leg movement loop | `FF FF FF FF 05 00 05 00 E8 C7 4F` | 1 |
| C022 | head movement loop | `FF FF FF FF 05 00 05 00 E3 86 88` | 2, 3, 4, 5 |
| C023 | waist movement loop | `FF FF FF FF 05 00 05 00 E6 46 8B` | 1, 2, 3 |
| C024 | hip movement loop | `FF FF FF FF 05 00 05 00 E6 46 8B` | 4, 5 |
| C025 | leg movement loop | `FF FF FF FF 05 00 05 00 E5 06 8A` | 1, 2, 3, 4, 5 |
| C026 | Flat Bed / recovery | `FF FF FF FF 05 00 00 00 08 D6 C6` | 1, 2, 3, 4, 5, 7, 9 |
| C027 | Lumbar shortcut | `FF FF FF FF 05 00 00 00 2E 57 1C` | 6, 8 |
| C028 | Music shortcut | `FF FF FF FF 05 00 00 00 28 D7 1E` | 4, 5 |
| C029 | Leg Relax shortcut | `FF FF FF FF 05 00 00 00 29 16 DE` | 4, 5 |
| C030 | RISE click | `FF FF FF FF 05 00 00 00 01 16 C0` | 9 |
| C031 | DECLINE click | `FF FF FF FF 05 00 00 00 02 56 C1` | 9 |
| C032 | M1 save | `FF FF FF FF 05 00 00 A0 0A 2F 07` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C033 | M1 clear | `FF FF FF FF 05 00 00 AF 0A 2A F7` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C034 | M1 recall | `FF FF FF FF 05 00 00 A1 0A 2E 97` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C035 | M2 save | `FF FF FF FF 05 00 00 B0 0B E3 07` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C036 | M2 clear | `FF FF FF FF 05 00 00 BF 0B E6 F7` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C037 | M2 recall | `FF FF FF FF 05 00 00 B1 0B E2 97` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C038 | TV save | `FF FF FF FF 05 00 00 50 05 2B 03` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C039 | TV clear | `FF FF FF FF 05 00 00 5F 05 2E F3` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C040 | TV recall | `FF FF FF FF 05 00 00 51 05 2A 93` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C041 | TV built-in recall | `FF FF FF FF 05 00 00 00 05 17 03` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C042 | Zero Gravity save | `FF FF FF FF 05 00 00 90 09 7B 06` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C043 | Zero Gravity clear | `FF FF FF FF 05 00 00 9F 09 7E F6` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C044 | Zero Gravity recall | `FF FF FF FF 05 00 00 91 09 7A 96` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C045 | Zero Gravity built-in recall | `FF FF FF FF 05 00 00 00 09 17 06` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C046 | Anti Snore save | `FF FF FF FF 05 00 00 F0 0F D3 04` | 1, 2, 3, 4, 5, 7, 9 |
| C047 | Anti Snore clear | `FF FF FF FF 05 00 00 FF 0F D6 F4` | 1, 2, 3, 4, 5, 7, 9 |
| C048 | Anti Snore recall | `FF FF FF FF 05 00 00 F1 0F D2 94` | 1, 2, 3, 4, 5, 7, 9 |
| C049 | Anti Snore built-in recall | `FF FF FF FF 05 00 00 00 0F 97 04` | 1, 2, 3, 4, 5, 7, 9 |
| C050 | Special Flat Bed save (slot 5) | `FF FF FF FF 05 00 00 F0 0F D3 04` | 6, 8 |
| C051 | Special Flat Bed recall (slot 5) | `FF FF FF FF 05 00 00 F1 0F D2 94` | 6, 8 |
| C052 | Head massage increase | `FF FF FF FF 05 00 00 00 10 D6 CC` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C053 | Head massage decrease | `FF FF FF FF 05 00 00 00 11 17 0C` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C054 | Foot massage increase | `FF FF FF FF 05 00 00 00 12 57 0D` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C055 | Foot massage decrease | `FF FF FF FF 05 00 00 00 13 96 CD` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C056 | Wave/frequency increase | `FF FF FF FF 05 00 00 00 14 D7 0F` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C057 | Wave/frequency decrease | `FF FF FF FF 05 00 00 00 15 16 CF` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C058 | Massage 10-minute selection | `FF FF FF FF 05 00 00 00 16 56 CE` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C059 | Massage 20-minute selection | `FF FF FF FF 05 00 00 00 17 97 0E` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C060 | Massage 30-minute selection | `FF FF FF FF 05 00 00 00 18 D7 0A` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C061 | Cancel selected massage timer | `FF FF FF FF 05 00 00 00 1C D6 C9` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C062 | Light duration 10 min | `FF FF FF FF 05 00 00 00 19 16 CA` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C063 | Light duration 8 h | `FF FF FF FF 05 00 00 00 1A 56 CB` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C064 | Light duration 10 h | `FF FF FF FF 05 00 00 00 1B 97 0B` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| C065 | Qdefault query 1 TV/M3 | `FF FF FF FF 03 00 16 00 09 7E C2` | 1, 2, 3, 4, 5, 9 |
| C066 | Qdefault query 2 Zero Gravity/M4 | `FF FF FF FF 03 00 1F 00 09 AE C0` | 1, 2, 3, 4, 5, 9 |
| C067 | Qdefault query 3 M1 | `FF FF FF FF 03 00 28 00 09 1F 0E` | 1, 2, 3, 4, 5, 9 |
| C068 | Qdefault query 4 M2 | `FF FF FF FF 03 00 31 00 09 CE C9` | 1, 2, 3, 4, 5, 9 |
| C069 | Qdefault query 5 Anti Snore/M5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` | 1, 2, 3, 4, 5, 9 |
| C070 | Q68 query 1 TV/M3 | `FF FF FF FF 03 00 14 00 03 5F 05` | 6, 8 |
| C071 | Q68 query 2 Zero Gravity/M4 | `FF FF FF FF 03 00 1C 00 03 DE C7` | 6, 8 |
| C072 | Q68 query 3 M1 | `FF FF FF FF 03 00 24 00 03 5F 0A` | 6, 8 |
| C073 | Q68 query 4 M2 | `FF FF FF FF 03 00 2C 00 03 DE C8` | 6, 8 |
| C074 | Q68 query 5 Anti Snore/M5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` | 6, 8 |
| C075 | Q7 query 1 TV/M3 | `FF FF FF FF 03 00 18 00 03 9F 06` | 7 |
| C076 | Q7 query 2 Zero Gravity/M4 | `FF FF FF FF 03 00 20 00 03 1E CB` | 7 |
| C077 | Q7 query 3 M1 | `FF FF FF FF 03 00 28 00 03 9F 09` | 7 |
| C078 | Q7 query 4 M2 | `FF FF FF FF 03 00 30 00 03 1F 0E` | 7 |
| C079 | Q7 query 5 Anti Snore/M5 | `FF FF FF FF 03 00 38 00 03 9E CC` | 7 |
<!-- /generated -->

#### Timing

See [Timing](#timing). Memory queries go in slot order 3, 4, 1, 2, 5
([Queries](#queries)).

#### Notifications

- Successful local writes and notifications both feed the app's ordered
  memory-indicator rules, as the app's write callbacks do. `bedsense_state_source`
  names the last source; failed writes do not.
- Memory indicators (disabled by default), step counters, the running loop and the
  selected durations are entities. They are app indicators, not measured
  positions. The app's display bars repeat the step counters and stay in
  diagnostics only.
- Saved-memory flags persist per bed across restarts; the other indicators live
  in a per-address session.

#### Evidence

BedSense commands match the app's command table. No control sends the
background-tap frame.
Useful captures after release: GATT roles and properties, memory
replies, lift hold versus click, background taps, massage and light durations.

### Adjustable bed 8.0

**App:** Adjustable bed 8.0 (8), `com.wnhz.shidaodianqi`

**Status:** Not yet tested

Signed app commands and app indicators were verified with Bluetooth mocks.

#### Setup

Under **Add integration**, choose **Select by app**, then **Adjustable bed app
(QMS / Tri-mix)**. Choose the model shown in the app and confirm the
Bluetooth address the app controls. Wake the bed and close its app for the
connection check. Bluetooth names and shared service advertisements do not
select this profile.

<!-- generated:ff-frame-qms-trimix-layouts -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Type | Layout | Movement axes |
|---|---|---|---|
| QMS-NQ | 1 | `qms_trimix_1` | back, waist, back_and_leg, legs |
| QMS-JQ-D | 2 | `qms_trimix_2` | back, waist, head, legs |
| QMS-IQ | 4 | `qms_trimix_4` | back, hip, head, legs |
| QMS-LQ | 5 | `qms_trimix_5` | back, hip, head, legs |
| Tri-mix-KQ | 6 | `qms_trimix_6` | back |
| Tri-mix-UPS | 7 | `qms_trimix_7` | back, legs |
| Tri-mix-KQH | 8 | `qms_trimix_8` | back, rise_and_fall |
<!-- /generated -->

Home Assistant checks the chosen live address, enumerates FFE1 across
discovered services and requires a readable and a notification-capable FFE1
role. The final FFE1 instance must support a qualified write mode. Home
Assistant prefers write with response and supports command-only writes through
BlueZ and ESPHome. The native HCI management backend is unavailable for this
profile because it can queue or retry writes after command admission ends.

#### Controls

- Covers follow the selected model's axes. Holding or tapping sends one
  movement start, followed by STOP when released on the same connection.
- TV, Zero Gravity and Sleep (shown as Anti-snore in Home Assistant) use the
  saved slot or factory position as indicated by the app's memory rules.
  Tri-mix-KQ and Tri-mix-KQH offer Lumbar and a saveable Flat position in place
  of Sleep.
- Save and clear are separate actions. M1 has Save and Clear. M2 can also
  recall a saved position. QMS-IQ and QMS-LQ have Music position and Leg Relax
  shortcuts.
- Head and foot massage levels, massage frequency, the massage timer, and
  light duration use the app's step and timer actions. Movement loops are available
  on the QMS layouts. Clear buttons in the card ask for confirmation.

<!-- generated:ff-frame-qms-trimix -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Action | Bytes (hex) | Types |
|---|---|---|
| back_up | `FF FF FF FF 05 00 00 00 03 97 01` | 1, 2, 4, 5, 6, 7, 8 |
| back_down | `FF FF FF FF 05 00 00 00 04 D6 C3` | 1, 2, 4, 5, 6, 7, 8 |
| head_up | `FF FF FF FF 05 00 00 00 01 16 C0` | 2, 4, 5 |
| head_down | `FF FF FF FF 05 00 00 00 02 56 C1` | 2, 4, 5 |
| waist_up | `FF FF FF FF 05 00 00 00 0D 16 C5` | 1, 2 |
| waist_down | `FF FF FF FF 05 00 00 00 0E 56 C4` | 1, 2 |
| hip_up | `FF FF FF FF 05 00 00 00 0D 16 C5` | 4, 5 |
| hip_down | `FF FF FF FF 05 00 00 00 0E 56 C4` | 4, 5 |
| legs_up | `FF FF FF FF 05 00 00 00 06 57 02` | 1, 2, 4, 5, 7 |
| legs_down | `FF FF FF FF 05 00 00 00 07 96 C2` | 1, 2, 4, 5, 7 |
| rise_and_fall_up | `FF FF FF FF 05 00 00 00 06 57 02` | 8 |
| rise_and_fall_down | `FF FF FF FF 05 00 00 00 07 96 C2` | 8 |
| back_and_leg_up | `FF FF FF FF 05 00 00 00 2B 97 1F` | 1 |
| back_and_leg_down | `FF FF FF FF 05 00 00 00 2C D6 DD` | 1 |
| release | `FF FF FF FF 05 00 00 00 00 D7 00` | 1, 2, 4, 5, 6, 7, 8 |
| circulation_whole_body | `FF FF FF FF 05 00 05 00 E4 C7 4A` | 1, 2, 4, 5 |
| circulation_back_and_leg | `FF FF FF FF 05 00 05 00 E8 C7 4F` | 1 |
| circulation_head | `FF FF FF FF 05 00 05 00 E3 86 88` | 2, 4, 5 |
| circulation_waist | `FF FF FF FF 05 00 05 00 E6 46 8B` | 1, 2 |
| circulation_hip | `FF FF FF FF 05 00 05 00 E6 46 8B` | 4, 5 |
| circulation_legs | `FF FF FF FF 05 00 05 00 E5 06 8A` | 1, 2, 4, 5 |
| flat | `FF FF FF FF 05 00 00 00 08 D6 C6` | 1, 2, 4, 5, 7 |
| lumbar | `FF FF FF FF 05 00 00 00 2E 57 1C` | 6, 8 |
| music | `FF FF FF FF 05 00 00 00 28 D7 1E` | 4, 5 |
| leg_relax | `FF FF FF FF 05 00 00 00 29 16 DE` | 4, 5 |
| save_m1 | `FF FF FF FF 05 00 00 A0 0A 2F 07` | 1, 2, 4, 5, 6, 7, 8 |
| clear_m1 | `FF FF FF FF 05 00 00 AF 0A 2A F7` | 1, 2, 4, 5, 6, 7, 8 |
| save_m2 | `FF FF FF FF 05 00 00 B0 0B E3 07` | 1, 2, 4, 5, 6, 7, 8 |
| clear_m2 | `FF FF FF FF 05 00 00 BF 0B E6 F7` | 1, 2, 4, 5, 6, 7, 8 |
| recall_m2 | `FF FF FF FF 05 00 00 B1 0B E2 97` | 1, 2, 4, 5, 6, 7, 8 |
| save_tv | `FF FF FF FF 05 00 00 50 05 2B 03` | 1, 2, 4, 5, 6, 7, 8 |
| clear_tv | `FF FF FF FF 05 00 00 5F 05 2E F3` | 1, 2, 4, 5, 6, 7, 8 |
| recall_tv | `FF FF FF FF 05 00 00 51 05 2A 93` | 1, 2, 4, 5, 6, 7, 8 |
| builtin_tv | `FF FF FF FF 05 00 00 00 05 17 03` | 1, 2, 4, 5, 6, 7, 8 |
| save_zero_g | `FF FF FF FF 05 00 00 90 09 7B 06` | 1, 2, 4, 5, 6, 7, 8 |
| clear_zero_g | `FF FF FF FF 05 00 00 9F 09 7E F6` | 1, 2, 4, 5, 6, 7, 8 |
| recall_zero_g | `FF FF FF FF 05 00 00 91 09 7A 96` | 1, 2, 4, 5, 6, 7, 8 |
| builtin_zero_g | `FF FF FF FF 05 00 00 00 09 17 06` | 1, 2, 4, 5, 6, 7, 8 |
| save_anti_snore | `FF FF FF FF 05 00 00 F0 0F D3 04` | 1, 2, 4, 5, 7 |
| clear_anti_snore | `FF FF FF FF 05 00 00 FF 0F D6 F4` | 1, 2, 4, 5, 7 |
| recall_anti_snore | `FF FF FF FF 05 00 00 F1 0F D2 94` | 1, 2, 4, 5, 7 |
| builtin_anti_snore | `FF FF FF FF 05 00 00 00 0F 97 04` | 1, 2, 4, 5, 7 |
| save_flat | `FF FF FF FF 05 00 00 F0 0F D3 04` | 6, 8 |
| recall_flat | `FF FF FF FF 05 00 00 F1 0F D2 94` | 6, 8 |
| massage_head_up | `FF FF FF FF 05 00 00 00 10 D6 CC` | 1, 2, 4, 5, 6, 7, 8 |
| massage_head_down | `FF FF FF FF 05 00 00 00 11 17 0C` | 1, 2, 4, 5, 6, 7, 8 |
| massage_foot_up | `FF FF FF FF 05 00 00 00 12 57 0D` | 1, 2, 4, 5, 6, 7, 8 |
| massage_foot_down | `FF FF FF FF 05 00 00 00 13 96 CD` | 1, 2, 4, 5, 6, 7, 8 |
| massage_wave_up | `FF FF FF FF 05 00 00 00 14 D7 0F` | 1, 2, 4, 5, 6, 7, 8 |
| massage_wave_down | `FF FF FF FF 05 00 00 00 15 16 CF` | 1, 2, 4, 5, 6, 7, 8 |
| massage_timer_10 | `FF FF FF FF 05 00 00 00 16 56 CE` | 1, 2, 4, 5, 6, 7, 8 |
| massage_timer_20 | `FF FF FF FF 05 00 00 00 17 97 0E` | 1, 2, 4, 5, 6, 7, 8 |
| massage_timer_30 | `FF FF FF FF 05 00 00 00 18 D7 0A` | 1, 2, 4, 5, 6, 7, 8 |
| massage_timer_cancel | `FF FF FF FF 05 00 00 00 1C D6 C9` | 1, 2, 4, 5, 6, 7, 8 |
| light_10_min | `FF FF FF FF 05 00 00 00 19 16 CA` | 1, 2, 4, 5, 6, 7, 8 |
| light_8_h | `FF FF FF FF 05 00 00 00 1A 56 CB` | 1, 2, 4, 5, 6, 7, 8 |
| light_10_h | `FF FF FF FF 05 00 00 00 1B 97 0B` | 1, 2, 4, 5, 6, 7, 8 |
| query_default_3 | `FF FF FF FF 03 00 16 00 09 7E C2` | 1, 2, 4, 5 |
| query_default_4 | `FF FF FF FF 03 00 1F 00 09 AE C0` | 1, 2, 4, 5 |
| query_default_1 | `FF FF FF FF 03 00 28 00 09 1F 0E` | 1, 2, 4, 5 |
| query_default_2 | `FF FF FF FF 03 00 31 00 09 CE C9` | 1, 2, 4, 5 |
| query_default_5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` | 1, 2, 4, 5 |
| query_68_3 | `FF FF FF FF 03 00 14 00 03 5F 05` | 6, 8 |
| query_68_4 | `FF FF FF FF 03 00 1C 00 03 DE C7` | 6, 8 |
| query_68_1 | `FF FF FF FF 03 00 24 00 03 5F 0A` | 6, 8 |
| query_68_2 | `FF FF FF FF 03 00 2C 00 03 DE C8` | 6, 8 |
| query_68_5 | `FF FF FF FF 03 00 3A 00 09 BF 0B` | 6, 8 |
| query_7_3 | `FF FF FF FF 03 00 18 00 03 9F 06` | 7 |
| query_7_4 | `FF FF FF FF 03 00 20 00 03 1E CB` | 7 |
| query_7_1 | `FF FF FF FF 03 00 28 00 03 9F 09` | 7 |
| query_7_2 | `FF FF FF FF 03 00 30 00 03 1F 0E` | 7 |
| query_7_5 | `FF FF FF FF 03 00 38 00 03 9E CC` | 7 |

Signed panel background click: ``FF FF FF FF 05 00 00 00 00 D8 14``. Its physical
effect is unknown, so there is no Home Assistant action for it.
<!-- /generated -->

#### Timing

See [Timing](#timing) and [Queries](#queries) for the default, KQ/KQH and UPS
memory schedules. Setup itself checks roles before enabling any command.
After a link is lost, an interrupted movement's start and release stay
bound to the original link.

#### Notifications

The app's memory flags and loop indicators use the same parser for
reads, notifications and successful local submissions. The state source is
recorded as `read`, `notification`, `local_write` or `restored_app_state`.
These are app indicators. Physical positions, measured massage intensity
and receiver-confirmed preset storage are unverified. Diagnostics keep
separate head, foot and wave display bars. An `02 00` or `02 21` through
`02 23` callback changes only the foot bar. Timer off (`00 1C`) clears all three.

#### Evidence

The signed Android artifact establishes the seven models, fixed frames and
observer grammar. The app assigns an M1 recall value locally without
submitting it. The Android stack's ATT write mode and the bed's physical
response still need a receiver-side capture.

### Motion Bed

**App:** [Motion Bed](https://play.google.com/store/apps/details?id=com.sn.blackdianqi) 1.24 (34) and 1.36 (36), `com.sn.blackdianqi`

**Status:** Not yet tested

#### Setup

Detection: none by itself. Select **Motion Bed app** and enter the original
Bluetooth name the app used, preserving case.

- Shared FFE1 or FFE0 transport never selects this app. Hardware-confirmed Solace
  names keep Solace preselected with Motion Bed as an alternative; other accepted
  names, including TL-Q, QMS-430 and S5-Y, offer Motion Bed in the app chooser.
- The controller binds to the **last** FFE1 characteristic object and its client;
  duplicate UUIDs cannot redirect an operation. It prefers the write property,
  otherwise write-without-response.
- Rules are checked in order against the saved title; the first match wins:

| Saved title contains | Surface | Preset layout | Movement layout |
|---|---|---|---|
| `TL-Q` / `TL-A` / `TL-B` / `TL-W` (in that order) | Hub / air / motor / thermal | modular | modular |
| `QMS-IQ`, `QMS-LQ`, `QMS-I06`-`QMS-I96`, `QMS-L04`-`QMS-L94` (or an empty restored title) | Home | K1 | W1 |
| `QMS-JQ-D`, `QMS4`, `S4-N` | Home | K2M | W2 |
| `QMS-NQ`, `QMS3` | Home | K2M (K2 for `QMS3-N93-327`) | W3 |
| `QMS-MQ`, `QMS2`, `SealyMF` | Home | K2M | W4 |
| `QMS-KQ-H`, `QMS-H02` | Home | K3 | W6 |
| `QMS-DFQ`, `QMS-430`, `QMS-444` | Home | K4 | W7 |
| `QMS-DQ`, `QMS-443` | Home | K5 | W8 |
| `S3-2` | Home | K2M | W10 |
| `S3-3` | Home | K8 | W11 |
| `S3-4` | Home | K9 | W11 |
| `S4-Y` | Home | K11 | W12 |
| `S5-Y` | Home | K11 | W13 |
| `S6-Y` | Home | K11 | W14 |
| `S4-4` | Home | K2M | W18 |
| Any other accepted marker | Home | K2M | W2 |

- Auto layout follows the app's saved-title character replacement (`<` → `C`,
  `:` → `A`, `;` → `B`, `=` → `D`, `>` → `E`, `?` → `F`).
- Retained preset and movement overrides apply only to the same physical target
  and cannot cross between ordinary beds and modular products. An empty or
  unknown restored title needs the explicit app-restored option.
- Each side of a paired bed keeps its own profile. Separate the combined bed before changing fields
  that differ between two addresses; a two-address pair cannot be converted into
  Motion Bed in shared options.
- **Modular hub**: TL-Q reports motor, air and thermal modules on the same
  address. The Active hub module select chooses which surface owns startup and
  thermal polling; all reported module controls stay available. Hub STOP uses the
  active module's STOP, air stop or thermal off, and rejects STOP when the module
  is unknown. Button identities survive temporarily unknown inventory; a
  process-local snapshot keeps validated controls for the same address and
  profile across reconnects.

##### Home Assistant setup

Select the explicit **Motion Bed app** route and the original case-sensitive Bluetooth name. Auto chooses the app’s ordered layout; retained overrides belong to the same physical target. FFE1 alone does not identify this app. Two-address pairs preserve each side’s settings and must be separated before a profile change.

#### Controls

- Movement covers use only the selected layout's control pairs and app labels.
  Selectors per layout (up/down; the frames are in the table at the end of this
  section):

| Layout | Controls (app label, up/down selector) |
|--------|-----------------------------------------|
| W1 | BACK `03`/`04`, HIP `0D`/`0E`, HEAD `01`/`02`, LEG `06`/`07` |
| W2 | BACK `03`/`04`, LUMBAR `0D`/`0E`, HEAD `01`/`02`, LEG `06`/`07` |
| W3 | BACK `03`/`04`, BACK LEG `2B`/`2C`, LUMBAR `0D`/`0E`, LEG `06`/`07` |
| W4 | BACK `03`/`04`, LEG `06`/`07` |
| W6 | BACK `03`/`04`, LIFT `06`/`07` |
| W7 | Split: Left BACK `03`/`04`, Right BACK `0D`/`0E`, Split Legs Left `01`/`02`, Split Legs Right `06`/`07`; coupled: BACK `35`/`36`, LEG `37`/`38` |
| W8 | Split: Left BACK `03`/`04`, Right BACK `0D`/`0E`, LEG `06`/`07`; coupled: BACK `35`/`36`, LEG `06`/`07` |
| W10 | BACK `03`/`04`, HEAD `01`/`02`, LEG `06`/`07` |
| W11 | BACK `03`/`04`, LIFT `0D`/`0E`, LEG `06`/`07` |
| W12 | BACK `03`/`04`, LEG `06`/`07`, LIFT `21`/`22`, TILT `28`/`29` |
| W13, W14 | BACK `03`/`04`, LUMBAR `0D`/`0E`, HEAD `01`/`02`, LEG `06`/`07`, LIFT `21`/`22`, TILT `28`/`29` |
| W18 | BACK `03`/`04`, LUMBAR `0D`/`0E`, LIFT `01`/`02`, LEG `06`/`07` |
| Modular motor | **Back down** `04`, **Leg down** `07` only |

- Named presets, massage, lighting, sync, audio and sleep controls are buttons or
  validated actions; diagnostics list the available action keys. Light
  brightness is the **Light brightness** number, the massage and light timers
  are the **Massage timer** and **Light timer** selects, and the night light,
  smart sleep and the module light, massage, climate timer and adaptive air
  settings are switches where the layout has them. Entity
  identities follow the control's function, so a layout change keeps a shared
  control's name and settings. Screens that send identical frames share one
  button.
- Preset-selected flags describe app state, not a measured position. Recall and
  programming keep the app's state-dependent branches; persistent programming
  needs confirmation. K3's Flat sends the app's anti-snore custom recall, so it
  is not offered as a guaranteed flat.
- Audio availability follows the target's reported flag, remembered per target
  and profile; the exact `QMS3-N93-327` title overrides positive home audio
  feedback.
- State entities: massage levels and frequency, air massage levels and timer, climate level, temperature and water, faults, alarm
  (details as attributes), module presence and the sleep report totals.
  Preset-selected flags, raw positions, calibration samples and pressure
  readbacks stay in diagnostics. Thermal gears are cooling 4-1, off and
  heating 1-4, not setpoints. Alarm-sound previews are only available through
  the audio action.

<!-- generated:ff-frame-motion-bed -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

**Movement selectors**

| Selector (up / down) | Up | Down |
|---|---|---|
| `01` / `02` | `FF FF FF FF 05 00 00 00 01 16 C0` | `FF FF FF FF 05 00 00 00 02 56 C1` |
| `03` / `04` | `FF FF FF FF 05 00 00 00 03 97 01` | `FF FF FF FF 05 00 00 00 04 D6 C3` |
| `06` / `07` | `FF FF FF FF 05 00 00 00 06 57 02` | `FF FF FF FF 05 00 00 00 07 96 C2` |
| `0D` / `0E` | `FF FF FF FF 05 00 00 00 0D 16 C5` | `FF FF FF FF 05 00 00 00 0E 56 C4` |
| `21` / `22` | `FF FF FF FF 05 00 00 00 21 17 18` | `FF FF FF FF 05 00 00 00 22 57 19` |
| `28` / `29` | `FF FF FF FF 05 00 00 00 28 D7 1E` | `FF FF FF FF 05 00 00 00 29 16 DE` |
| `35` / `36` | `FF FF FF FF 05 00 00 00 35 17 17` | `FF FF FF FF 05 00 00 00 36 57 16` |
| `37` / `38` | `FF FF FF FF 05 00 00 00 37 96 D6` | `FF FF FF FF 05 00 00 00 38 D6 D2` |
| BACK LEG `2B` / `2C` | `FF FF FF FF 05 00 05 00 2B 87 1E` | `FF FF FF FF 05 00 05 00 2C C6 DC` |

**Sleep adjustment** (`arg` 02)

| Control | Up | Down |
|---|---|---|
| Head | `FF FF FF FF 05 00 00 02 01 17 A0` | `FF FF FF FF 05 00 00 02 02 57 A1` |
| Back | `FF FF FF FF 05 00 00 02 03 96 61` | `FF FF FF FF 05 00 00 02 04 D7 A3` |
| Legs | `FF FF FF FF 05 00 00 02 06 56 62` | `FF FF FF FF 05 00 00 02 07 97 A2` |
| Lumbar | `FF FF FF FF 05 00 00 02 0D 17 A5` | `FF FF FF FF 05 00 00 02 0E 57 A4` |

**Startup, status and stop frames**

| Frame | App callsite | Bytes (hex) |
|---|---|---|
| Home startup and sleep configuration | `HomeActivity:321` | `FF FF FF FF 02 00 0E 0B 00 17 04` |
| Bed status | `HomeActivity:311` | `FF FF FF FF 01 00 0A 0B 0F 21 04` |
| Hub module status | `MainMcuActivity:182` | `FF FF FF FF 01 00 26 14 0F 00 00 00 00 00 00 00 00 00 46 04` |
| Motor module startup | `DiandongFragment:319` | `FF FF FF FF 01 00 2A 14 00 00 00 00 00 00 00 00 00 00 3B 04` |
| Air module startup | `QinangFragment:133` | `FF FF FF FF FF 14 02 09 00 00 00 00 00 00 00 00 00 00 A6 40` |
| Thermal module startup and status | `LengnuanFragment:183` | `FF FF FF FF FE 10 00 00 00 00 00 00 00 AA 4D 8B` |
| Thermal status (timer on) | `LengnuanFragment:58` | `FF FF FF FF FE 10 00 01 00 00 00 00 00 AA 5D 4B` |
| Audio status | `KuaijieK2MFragment:466` | `FF FF FF FF 01 00 15 0B 00 1D 04` |
| Brightness status | `HomeActivity:455` | `FF FF FF FF 05 00 05 FF 23 C7 28` |
| Raw positions | `SleepAdjustActivity:255` | `FF FF FF FF 02 00 0F 0B 00 18 04` |
| Calibration, sleep configuration and exit status | `HomeActivity:463` | `FF FF FF FF 02 00 0A 0A 12 04` |
| Calibration debug sample | `SleepDataEntryActivity:293` | `FF FF FF FF 02 00 09 0F 03 00 00 00 00 19 04` |
| Capture flat calibration | `SleepDataEntryActivity:248` | `FF FF FF FF 02 00 09 0D 01 00 00 15 04` |
| Capture side calibration | `SleepDataEntryActivity:253` | `FF FF FF FF 02 00 09 0D 02 00 00 16 04` |
| Air status | `AnmoSetActivity:260` | `FF FF FF FF FF 0D 02 08 00 03 00 7F B2` |
| Pressure status | `PressSetActivity:224` | `FF FF FF FF FF 0B 02 04 00 AE 30` |
| Air stop | `QinangFragment:302` | `FF FF FF FF FF 0B 01 00 00 5C F0` |
<!-- /generated -->

#### Timing

| Operation | Timing |
|-----------|--------|
| Home startup | 500 ms, home startup frame; 500 ms, clock; 500 ms, bed status; 700 ms, the preset layout's status queries 500 ms apart |
| Hub startup | 300 ms, hub module status |
| Motor module startup | 400 ms, motor clock followed by motor status |
| Air module startup | 200 ms, air status |
| Thermal module startup | 400 ms, full thermal status followed by thermal clock |
| Movement hold | Default 1 s, maximum 10 s, then STOP |
| Sleep adjustment | Positions every 500 ms while held, then STOP and a query after 100 ms |
| Calibration debug | Polls every 2 s, at most ten samples |
| Thermal status | First poll after 2 s, then every 5 s while the thermal surface is active |
| Pressure live edit | Waits 2.5 s |

Sleep adjustment always offers Back and Legs. A saved name containing
`QMS-I<digit>6`, `QMS-L<digit>4`, `QMS4` or `QMS3` adds Lumbar. Otherwise,
`S4-N` in the name adds both Head and Lumbar. This selection is separate
from the ordinary movement controls.

Frames are in the table under Controls. Thermal polling holds the
connection across its waits and stops when the module changes, polling is
cancelled or the session drops.

#### Notifications

- Replies are parsed per active receiver. Malformed or short notifications leave
  state unchanged and record a diagnostic rejection; a complete shorter reply is
  kept while a longer receiver is active.
- Sleep day and window state separates decoded windows from the app's faulty
  historical-window assignment; a new report clears prior aggregation.
- Replies carry no request identifier, so a report's route flags belong to the
  current request.

#### Services

All actions accept `device_id` and optional `side`. Every target is validated
before any write; persistent changes need `confirmed: true`.

| Action | Main fields |
|---|---|
| `motion_bed_action` | `action`, a [control name](#control-names-for-motion_bed_action); `branch` app/save/clear; movement `duration` in seconds |
| [`set_alarm`](../SERVICES.md#set_alarm) | `enabled`, `time`, `weekdays`, `wake_action` (`zero_g`, `memory_1`, `none`), `massage`, `sound` (music only on targets with audio). No `confirmed` needed |
| [`sync_clock`](../SERVICES.md#sync_clock) | Sets the motor or thermal module clock to Home Assistant's time; a hub sets the clock of the module in use, so select the motor or heating module first. No `confirmed` needed |
| `motion_bed_sleep_angles` | page 2/3/4, four `flat` and four `side_positions` raw values |
| `motion_bed_calibration` | integer `flat`, `side_position`; odd-width encodings are rejected before I/O |
| `motion_bed_sleep_timer` | bedtime slot 0-8 or `fall: true` slot 0-4 |
| `motion_bed_sleep_report` | month/real/timer/day, historical day `offset` 0-29, graph `window_offset` 0-4 |
| `motion_bed_module` | query/bind/delete, module type 10/11/12 (motor/air/thermal), module MAC for bind |
| `motion_bed_air_setting` | mode 3/18/4/5/12, `query`, gear 1-8, optional timer 0/1/2 |
| `motion_bed_pressure` | live channel 0-11 and value 0-9, or save twelve `values` |
| `motion_bed_thermal_schedule` | `hour`, `minute`, mode 1 heat/2 cool, gear 1-4 |
| `motion_bed_audio` | track/volume, `value` 1-5, optional track `preview`; needs reported audio support |

| Field | Values |
|---|---|
| Alarm mode | 1 zero gravity, 2 memory 1, 3 no action, 4 left zero gravity, 5 right zero gravity, 6 coupled zero gravity |
| Alarm sound | 0 none, 1 buzzer, `0x11`-`0x15` music 1-5 |
| Modular alarm `switch` | `00` uninitialized (unavailable once alarm state arrives), `01` enabled, `A1` disabled |
| Air mode | 3 full, 18 back, 4 neck, 5 waist, 12 yoga |
| Air timer | 0 = 10 minutes, 1 = 20 minutes, 2 = 30 minutes |

- `repeat: true` with an empty weekday list keeps a present but empty weekday
  map, as the app can.
- Pressure live edits bind their channel explicitly; whole pressure save is one
  47-byte frame.
- The sleep timer action writes the selected bedtime or fall-timer slot. Use the
  sleep report action with `kind: timer` to read back the fall-timer slot.
- A thermal schedule requires an explicit local hour and minute, heat or cool,
  and a gear from 1 to 4. Use the climate timer switch to enable or disable it.

##### Control names for `motion_bed_action`

A name is the app screen and the control, joined by underscores. The preset and
movement screens carry your layout from the [Setup](#setup-3) table, in lower
case: on a K2M / W2 bed the Flat preset is `kuaijie_k2mfragment_flat` and
moving the back up is `weitiao_w2fragment_back_up`. On another layout, change
`k2m` or `w2`, for example `kuaijie_k1fragment_flat` or
`weitiao_w4fragment_legs_up`. Not every layout has every control; a name your
layout lacks is refused before anything is sent.

| Name | What it does |
|---|---|
| `kuaijie_k2mfragment_flat`, `kuaijie_k2mfragment_zero_gravity`, `kuaijie_k2mfragment_tv`, `kuaijie_k2mfragment_snore`, `kuaijie_k2mfragment_relax` | Flat, Zero Gravity, Watch TV, Anti-snore and Relax presets |
| `kuaijie_k2mfragment_memory1`, `kuaijie_k2mfragment_memory2` | Recall memory 1 or 2. Sends nothing until the bed reports that slot as saved |
| `kuaijie_k2mfragment_memory1_program`, `kuaijie_k2mfragment_memory2_program`, `kuaijie_k2mfragment_zero_gravity_program`, `kuaijie_k2mfragment_tv_program`, `kuaijie_k2mfragment_snore_program` | Save the current position to that preset (`branch: save`) or clear it (`branch: clear`); needs `confirmed: true` |
| `kuaijie_k2mfragment_music`, `kuaijie_k2mfragment_audio_off`, `kuaijie_k2mfragment_audio_stop` | Sleep and music, stop audio, stop an audio preview (beds with audio) |
| `kuaijie_k2mfragment_stop`, `kuaijie_k2mfragment_sync`, `kuaijie_k2mfragment_status` | Stop, Sync and refresh the preset state |
| `weitiao_w2fragment_back_up`, `weitiao_w2fragment_back_down`, `weitiao_w2fragment_head_up`, `weitiao_w2fragment_head_down`, `weitiao_w2fragment_lumbar_up`, `weitiao_w2fragment_lumbar_down`, `weitiao_w2fragment_legs_up`, `weitiao_w2fragment_legs_down` | Move one part for `duration` seconds |
| `weitiao_w2fragment_air_fullgxunhuan`, `weitiao_w2fragment_upperxunhuan`, `weitiao_w2fragment_lumbarxunhuan`, `weitiao_w2fragment_legsxunhuan` | The app's Full, Head, Lumbar and Leg cycle buttons: that section goes up and down until Stop |
| `weitiao_w2fragment_stop`, `weitiao_w2fragment_sync` | Stop and Sync on the movement screen |
| `massage_fragment_massage_upper_increase`, `massage_fragment_massage_upper_decrease`, `massage_fragment_massage_lower_increase`, `massage_fragment_massage_lower_decrease`, `massage_fragment_massage_wave_increase`, `massage_fragment_massage_wave_decrease` | Back and leg massage strength and massage wave |
| `massage_fragment_10time`, `massage_fragment_20time`, `massage_fragment_30time` | Start a 10, 20 or 30 minute massage timer; the name of the timer that is already running cancels it |
| `light_fragment_brightness_0` to `light_fragment_brightness_10` | Light brightness, 0 (off) to 10 |
| `light_fragment_tv_10fenzhong`, `light_fragment_tv_8xiaoshi`, `light_fragment_tv_10xiaoshi` | Light timer of 10 minutes, 8 hours or 10 hours |
| `smart_sleep_fragment_sleepmian`, `smart_sleep_fragment_night_light` | Smart sleep and smart light on or off |
| `sleep_adjust_activity_adjust_head_up`, `sleep_adjust_activity_adjust_back_up`, `sleep_adjust_activity_adjust_legs_up`, `sleep_adjust_activity_adjust_lumbar_up`, the matching `_down` names, `sleep_adjust_activity_stop` | Sleep-adjustment moves and stop |
| `sleep_data_entry_activity_calibration_flat_position`, `sleep_data_entry_activity_calibration_next_position` | Move to the calibration positions |
| `sleep_data_entry_activity_reset_calibration` | Reset calibration; needs `confirmed: true` |
| `alarm_activity_audio_preview_1` to `alarm_activity_audio_preview_5`, `alarm_activity_audio_stop` | Preview an alarm sound, or stop the preview |

Other layouts name a few controls after the app, such as
`kuaijie_k1fragment_yujia` (yoga) or `weitiao_w12fragment_wholelift_up`. Split
layouts (K4, K5, W7, W8) name their sides differently from layout to layout, for
example `kuaijie_k4fragment_split_flat_left`,
`kuaijie_k4fragment_coupled_zero_gravity`,
`weitiao_w7fragment_split_back_left_up` and `weitiao_w8fragment_split_legs_up`.
On K4 and K5, each side's preset recalls the position saved for that side.
The modular TL-Q hub, TL-A air, TL-B motor and TL-W thermal products have their
own names. For those, download the bed's diagnostics: it lists every name the
bed accepts.

#### Evidence

Based on Motion Bed. Its Wi-Fi provisioning and cloud controls are not
supported.

### Sophie

**App:** [Sophie](https://play.google.com/store/apps/details?id=com.sddq.sophienew) 1.0.6 (8), `com.sddq.sophienew`

**Status:** Not yet tested

#### Setup

1. Choose **Sophie app** (in the Solace question).
2. Keep the bed's exact Bluetooth name. Saved positions, the alarm side options
   and alarm massage depend on it.

Two motors and massage are fixed, and **Read bed position** is off. When you
combine two beds, each side keeps its own name.

Choose **Sophie app · Solace** explicitly. Shared names and FFE1 do not identify
this app. Keep the actual Bluetooth name in setup: it selects the saved-query
route, alarm modes and alarm-massage gate independently. Name punctuation is
normalized as the app does before these feature checks.

The app accepts case-sensitive substrings anywhere in the raw name. Home
Assistant's advertisement index can register only literal three-character
prefixes, so names outside those generated matchers require active discovery or
manual setup. The profile fixes two motors, enables massage and disables angle
sensing. It never infers a service UUID: the last FFE1 characteristic in the
GATT table carries writes and notifications, with its runtime write properties.
No application authentication or ordinary single-address side control is known.
Two physical addresses can be combined using Home Assistant's paired bed setup;
each side retains its own name, state and session.

#### Controls

Back and legs have one start frame and one global release. Flat is a single
write. TV, zero gravity and anti-snore recall their saved version when reported
saved, or the built-in version otherwise. Memory 1/2 recall requires a saved
report. Memory programming and the **Save or clear TV / zero gravity /
anti-snore position** buttons choose save or clear from the last report, shown by
the matching **… position saved** binary sensors. Home Assistant exposes confirmed explicit actions
instead of delayed Android long-press callbacks that can survive cancellation.

Massage has head and foot minus/plus, wave minus/plus and three timers. Selecting
an already selected massage timer sends the app's timer deselect/stop frame. That
frame stops the massage, so the head, foot and wave levels return to 0, as the
app's indicators do.
The minus/plus labels describe app intent; physical stepping still needs testing.
Brightness uses the shared literal levels after a brightness reply; the
brightness query is part of every connection's startup. Light timers are receiver commands;
Home Assistant does not invent countdown tasks or periodic writes.

**Refresh bed status** sends the app's movement / massage header tap (STOP's
body with a different trailer), as Sleep Sophie does. Its physical effect is
unverified; use the normal motor STOP for release. Bed synchronization is the **Controller sync** switch. The shared movement, massage and lighting command tables above
apply to Sophie; the additional rows and exact startup offsets follow.

<!-- generated:sophie -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Sophie action | Frame |
|---|---|
| Synchronization off | `FF FF FF FF 01 00 09 0B 00 11 04` |
| Synchronization on | `FF FF FF FF 01 00 09 0B 01 12 04` |
| Synchronization query | `FF FF FF FF 01 00 0A 0B 0F 21 04` |
| Refresh bed status | `FF FF FF FF 05 00 00 00 00 D8 14` |
| Save memory_1 | `FF FF FF FF 05 00 00 A0 0A 2F 07` |
| Clear memory_1 | `FF FF FF FF 05 00 00 AF 0A 2A F7` |
| Recall saved memory_1 | `FF FF FF FF 05 00 00 A1 0A 2E 97` |
| Save memory_2 | `FF FF FF FF 05 00 00 B0 0B E3 07` |
| Clear memory_2 | `FF FF FF FF 05 00 00 BF 0B E6 F7` |
| Recall saved memory_2 | `FF FF FF FF 05 00 00 B1 0B E2 97` |
| Save tv | `FF FF FF FF 05 00 00 50 05 2B 03` |
| Clear tv | `FF FF FF FF 05 00 00 5F 05 2E F3` |
| Recall saved tv | `FF FF FF FF 05 00 00 51 05 2A 93` |
| Save zero_g | `FF FF FF FF 05 00 00 90 09 7B 06` |
| Clear zero_g | `FF FF FF FF 05 00 00 9F 09 7E F6` |
| Recall saved zero_g | `FF FF FF FF 05 00 00 91 09 7A 96` |
| Save anti_snore | `FF FF FF FF 05 00 00 F0 0F D3 04` |
| Clear anti_snore | `FF FF FF FF 05 00 00 FF 0F D6 F4` |
| Recall saved anti_snore | `FF FF FF FF 05 00 00 F1 0F D2 94` |

| Startup action | Offset |
|---|---|
| Saved preset queries | 300 ms, then 500 ms apart |
| Local clock | 500 ms |
| Synchronization query | 1000 ms |
| Brightness query | 1000 ms |
| Android save / clear threshold | 2000 ms; HA uses confirmed explicit actions |

| Selector | Result |
|---|---|
| MQ, 1520, 1320 | Raw case-sensitive substring discovery candidates |
| QMS-MQ, QMS2, S3-2, QMS3 | Named03 saved queries; fallback09 otherwise |
| QMS-DFQ, QMS-430, QMS-444 | Side alarm modes; ordinary movement has no side byte |
| QMS2 (case-insensitive) | No alarm massage control |
<!-- /generated -->

#### Timing

Startup queries run at the generated offsets after notifications start, through
Home Assistant's serialized query path. Each scheduled write checks the captured
connection. Disconnect cancels startup and rejects stale notifications. Movement
is bounded by Home Assistant's action duration or hold lease, with release on
cancellation. A delayed release can never target a replacement link.

#### Notifications

Only the name-selected query family updates saved flags. Named03 replies mark
the five presets saved. Fallback09's duplicated AB marks
both memory 2 and TV saved, matching the shipped app. Save/clear echoes update
the corresponding flags, with clear taking precedence. Massage frames report
head/foot levels and wave, preserving head-before-foot-before-wave priority.
Brightness retains the reported byte, including values outside the control's
supported range. The app's unusual timer-cleared signature is retained.

Alarm replies expose enabled, time, weekdays, mode, massage and ring attributes.
The no-alarm reply clears the previous alarm record, including its time. Alarm
transmit enable and received enable use different values. Synchronization is
available only after its own support reply. Alarm and synchronization
support stay with that physical bed across idle disconnects; the current
synchronization value becomes unknown until refreshed or changed. The alarm-present reply takes
precedence over synchronization. Home Assistant checks lengths and frame starts
for offset-based fields instead of reproducing Android's crashes and unrelated
callback offsets. State is scoped to each physical bed, without static caches.

#### Services

[`set_alarm`](../SERVICES.md#set_alarm) sets the bed alarm once the bed reports
alarm support: time, `weekdays` or once, `massage` and `sound: alarm` (the ring).
Ordinary models wake with `none`, `zero_g` or `memory_1`. QMS-DFQ, QMS-430 and
QMS-444 names wake with `none`, `zero_g_left`, `zero_g_right` or `zero_g` (both
sides). QMS2 has no alarm massage. Every target is checked before any is
written. The side-specific wake actions apply only to the alarm, and do not
enable normal movement addressing.
`adjustable_bed.sync_clock` sends the local Home Assistant clock. The
**Controller sync** switch (disabled by default) sends on/off only after the bed
reports synchronization support. Its state resets to unknown on disconnect and
updates after a report or a successful command.

### Sleep Sophie

**App:** Sleep Sophie 4.0 (4), `com.sddq.sophie`

**Status:** Not yet tested

#### Setup

Choose **Sleep Sophie app** in the Solace question and keep your bed's exact
Bluetooth name. The app accepts names containing case-sensitive `MQ`, `1520`
or `1320`. These names are shared with other apps. The selected bed uses the
last FFE1 characteristic for writes, with or without a response according to
its runtime properties. Every readable FFE1 can supply the initial status
read, and every notifying FFE1 can report state. Setup enables massage and uses
back and legs controls with angle sensing off.

#### Controls

Back and legs use one start frame on press and one STOP on release or cancel.
Flat is a single write. TV, zero gravity and anti-snore use the saved position
when available and the built-in one otherwise. Memory 1 and 2 recall requires
a saved position. Confirmed save-or-clear actions use the last saved-position
state. The shared FFFF tables list these commands, the head and foot massage
steps, the wave steps, and the massage and light durations. A second selection
of the same massage timer sends the massage stop frame. **Refresh bed status**
sends the app's diagnostic background tap.

#### Timing

The initial read is scheduled at +200 ms. The controller checks the name
groups in the order below and falls back to A. Group B also matches `KQ` if
the name contains neither `H` nor `2`. Startup sends the five commands for
the selected group. The offsets below are nominal. The next query waits
200 ms after the previous write attempt finishes.

<!-- generated:sleep-sophie -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Action | Frame |
|---|---|
| Refresh bed status | `FF FF FF FF 05 00 00 00 00 D8 14` |

| Group | Raw Bluetooth name contains |
|---|---|
| A | JQ, NQ, QMS-700, QMS-923, QMS-N03, QMS-J04, QMS-950, QMS-914, QMS-954, IQ, I06, LQ, L04 |
| B | QMS-K01, H |
| E | 420, 443, 720 |
| F | U700 |
| G | 430, 444, 730 |
| D | KQ2, QMS-K12 |
| C | 540Q, 370Q, QMS-MQ2, QMS-M02, QMS-UPS441, QMS-UPS100, QMS-442, QMS-192, QMS-542, QMS-152, QMS-UPS, MQ |

| Group | +2000 ms | +2200 ms | +2400 ms | +2600 ms | +2800 ms |
|---|---|---|---|---|---|
| A | `FF FF FF FF 03 00 16 00 09 7E C2` | `FF FF FF FF 03 00 1F 00 09 AE C0` | `FF FF FF FF 03 00 28 00 09 1F 0E` | `FF FF FF FF 03 00 31 00 09 CE C9` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
| B | `FF FF FF FF 03 00 14 00 03 5F 05` | `FF FF FF FF 03 00 1C 00 03 DE C7` | `FF FF FF FF 03 00 24 00 03 5F 0A` | `FF FF FF FF 03 00 2C 00 03 DE C8` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
| C | `FF FF FF FF 03 00 18 00 03 9F 06` | `FF FF FF FF 03 00 20 00 03 1E CB` | `FF FF FF FF 03 00 28 00 03 9F 09` | `FF FF FF FF 03 00 30 00 03 1F 0E` | `FF FF FF FF 03 00 38 00 03 9E CC` |
| D | `FF FF FF FF 03 00 18 00 03 9F 06` | `FF FF FF FF 03 00 20 00 03 1E CB` | `FF FF FF FF 03 00 28 00 03 9F 09` | `FF FF FF FF 03 00 30 00 03 1F 0E` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
| E | `FF FF FF FF 03 00 76 00 09 7E DC` | `FF FF FF FF 03 00 7F 00 09 AE DE` | `FF FF FF FF 03 00 64 00 09 DE D9` | `FF FF FF FF 03 00 6D 00 09 0E DB` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
| F | `FF FF FF FF 03 00 64 00 09 DE D9` | `FF FF FF FF 03 00 6D 00 09 0E DB` | `FF FF FF FF 03 00 64 00 09 DE D9` | `FF FF FF FF 03 00 7F 00 09 AE DE` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
| G | `FF FF FF FF 03 00 64 00 09 DE D9` | `FF FF FF FF 03 00 6D 00 09 0E DB` | `FF FF FF FF 03 00 76 00 09 7E DC` | `FF FF FF FF 03 00 7F 00 09 AE DE` | `FF FF FF FF 03 00 3A 00 09 BF 0B` |
<!-- /generated -->

#### Notifications

The original app uses the first matching rule for each callback. Query echoes
set the context for short saved-position replies. The controller also consumes
save and clear echoes, the head and foot levels, the wave level and the light
timer reset. Position replies describe whether a preset is saved.

#### Services

Use the shared memory, preset, movement and STOP actions. Motion holds are
latched and send STOP to the starting link when they end.

#### Evidence

Sleep Sophie 4.0 fixes the command literals and the seven startup schedules.
The FFFF vector harness reproduces the CRC frames and preserves the diagnostic
tap's literal trailer. The hosting service and physical response depend on the
receiver.

### Sealy FlexiRest

**App:** Sealy FlexiRest 1.0.4 (4), `com.sealy.flexirest`.

**Status:** Not yet tested

#### Setup

Choose **Sealy FlexiRest app** explicitly, either in the bed-type list or the
Solace app question. Enter the Bluetooth name as advertised. The generated
selectors below identify candidates, not the app or a different motor layout.
Every accepted name uses the same K1 layout with back and feet controls.
There is no extra model or side selector.

The receiver uses the last FFE1 characteristic found across all discovered
services for writes and notifications. No enclosing service UUID, bonding,
PIN, MTU or fixed response mode is required by this app. Home Assistant chooses
the write mode from the live characteristic properties. A discovery-time Android
write without an assigned value has no defined payload and is not replayed.

#### Controls

The shared preset, memory, massage and brightness tables above apply. There are
two numbered memories and three named presets (TV, zero gravity and anti-snore)
with saved-state selection. A reported saved setting chooses saved recall and
the clear branch; otherwise the named preset recalls its built-in setting.
Save/clear actions require confirmation. Only replies establish saved state.
Physical save/clear behavior still needs hardware confirmation.

Cradle is a direct preset with no inferred target angle. Android places
it inside an initially hidden audio panel. A received audio event applies the
per-device preference to show or hide that panel; a persisted preference alone
does not show it. This is an app UI gate, not a proven hardware requirement, so
Home Assistant offers the bed preset independently of music playback.

Massage offers relative head/feet levels, frequency, timers and off. Lighting
offers timers and a distinct off command before brightness support is reported;
the brightness controls accept their supported range after a brightness reply.
No motor position, angle, extra axes, circulation zones or addressed side controls are exposed.

The bed's own speaker uses MotionFlex's [audio frames](#audio). Like the app's
music panel, **Music**, **Music off**, **Music track** (tracks 1-5) and the
**Speaker** media player appear once a reply reports audio (the no-alarm or
alarm status reply's audio byte), and the choice is remembered for the bed. The
track shows what was last sent. The Speaker sets volume 1-5 and shows the level
the bed reports: the volume query is sent after startup (once the first reply
reports audio, if that comes later) and after every volume
change, since the bed answers only when asked. With the **Release** Bluetooth
connection the link closes before the startup query, so the volume stays
unknown until the first change. Sleep sensing, phone files, privacy/license screens, Wi-Fi provisioning,
bed network/cloud/account services and firmware updates are outside this
profile.

<!-- generated:flexirest -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | First frame | Second frame |
|---|---|---|
| Back up / down | `FF FF FF FF 05 00 00 00 03 97 01` | `FF FF FF FF 05 00 00 00 04 D6 C3` |
| Feet up / down | `FF FF FF FF 05 00 00 00 06 57 02` | `FF FF FF FF 05 00 00 00 07 96 C2` |
| Head massage increase / decrease | `FF FF FF FF 05 00 00 00 10 D6 CC` | `FF FF FF FF 05 00 00 00 11 17 0C` |
| Feet massage increase / decrease | `FF FF FF FF 05 00 00 00 12 57 0D` | `FF FF FF FF 05 00 00 00 13 96 CD` |
| Massage frequency increase / decrease | `FF FF FF FF 05 00 00 00 14 D7 0F` | `FF FF FF FF 05 00 00 00 15 16 CF` |
| Controller sync on / off | `FF FF FF FF 01 00 09 0B 01 12 04` | `FF FF FF FF 01 00 09 0B 00 11 04` |

| Action | Frame |
|---|---|
| Movement release / STOP | `FF FF FF FF 05 00 00 00 00 D7 00` |
| Flat | `FF FF FF FF 05 00 00 00 08 D6 C6` |
| Cradle | `FF FF FF FF 05 00 00 00 6A 57 2F` |
| Massage off | `FF FF FF FF 05 00 00 00 1C D6 C9` |
| Light off (independent of brightness support) | `FF FF FF FF 05 00 00 00 4B 97 37` |
| Brightness query | `FF FF FF FF 05 00 05 FF 23 C7 28` |
| Controller sync query | `FF FF FF FF 01 00 0A 0B 0F 21 04` |
| Fault query | `FF FF FF FF 03 00 5A 00 02 FE D2` |
| Music (beds with audio) | `FF FF FF FF 01 00 13 0B FF 1A 05` |
| Music off (beds with audio) | `FF FF FF FF 01 00 13 0B 00 1B 04` |
| Music volume query (beds with audio) | `FF FF FF FF 01 00 15 0B 00 1D 04` |
| Saved memory_1 query | `FF FF FF FF 03 00 28 00 03 9F 09` |
| Saved memory_2 query | `FF FF FF FF 03 00 30 00 03 1F 0E` |
| Saved tv query | `FF FF FF FF 03 00 18 00 03 9F 06` |
| Saved zero_g query | `FF FF FF FF 03 00 20 00 03 1E CB` |
| Saved anti_snore query | `FF FF FF FF 03 00 38 00 03 9E CC` |

| Control | Value 1 | Value 5 |
|---|---|---|
| Music track (beds with audio) | `FF FF FF FF 01 00 13 0B 01 1C 04` | `FF FF FF FF 01 00 13 0B 05 20 04` |
| Music volume (beds with audio) | `FF FF FF FF 01 00 14 0B 01 1D 04` | `FF FF FF FF 01 00 14 0B 05 21 04` |

| Startup / gesture | Milliseconds |
|---|---|
| Local clock | 1000 |
| Brightness query | 1000 |
| Controller sync query | 1500 |
| First saved preset query | 2300 |
| Between saved preset queries | 500 |
| Music volume query (beds with audio) | 4800 |
| Android long-press save / clear threshold | 2000 |

| Selector | Effect |
|---|---|
| QMS, QMS2, QMS4, Sealy, S4-6 | Raw case-sensitive substring discovery candidates, explicit app selection required |
| QMS-IQ, QMS-I06, QMS-I16, QMS-I26, QMS-I36, QMS-I46, QMS-I56, QMS-I66, QMS-I76, QMS-I86, QMS-I96, QMS-L04, QMS-L14, QMS-L24, QMS-L34, QMS-L44, QMS-L54, QMS-L64, QMS-L74, QMS-L84, QMS-L94 | Hide fault query |
| QMS2, case-insensitive | Hide alarm massage, manual massage remains available |
<!-- /generated -->

#### Timing

The generated offsets merge the app's independent clock, lighting and saved-state
workers into Home Assistant's serialized query lane. Movement sends one press
and one release, with no invented refresh cadence. Home Assistant bounds a hold
by its requested duration or safety cap and sends cleanup on cancellation.
An in-flight write settles before the lane is released; cleanup stays with the
original BLE client and characteristic. Startup and notifications reject stale
connections and changed profiles. Presets are single writes with no extra STOP.

#### Notifications

Named03 saved-state markers and exact save/clear echoes update the five saved
flags. Exact massage frames report head/feet levels and frequency, retaining
the app's head-before-feet-before-frequency priority. Brightness replies carry
the reported level; out-of-range bytes stay in protocol diagnostics and leave
the brightness entity unknown. No remaining light duration is inferred.

Alarm replies expose time, enabled state, weekdays, mode and massage. Raw status,
sound and retained modes outside the selectable set stay in protocol diagnostics.
The reply's audio flag selects the alarm's chime or music choices and shows the
music controls. A volume reply (`FF FF FF FF 01 00 15 0B`) reports the Speaker's volume. A no-alarm reply clears the prior alarm. Fault replies expose
the named part and fault, with raw codes retained only in protocol diagnostics.
Fault part labels do not create extra motor controls.

Synchronization support and state come from its own replies. Android's Home
alarm callback also hides its sync rows using a default UI event; its separate
Alarm fragment callback does not. Neither proves that the receiver changed sync
state, so Home Assistant retains the last explicit sync report. Offset-based
parsers require a complete, aligned notification and ignore truncated or
misaligned packets safely. No checksum validation or reassembly is invented.

#### Services

Use the standard movement, memory and lighting entities, `timed_move`,
`sync_clock`, and the **Controller sync** switch. `set_alarm` uses the shared
native alarm fields once the bed reports support: time, weekdays, wake action
(`none`, `zero_g`, `memory_1`), massage and sound. QMS2 names omit alarm massage.
Chime-only receivers offer `none` and `alarm`; audio-equipped receivers offer
`none` and their five onboard alarm tracks. Received modes 04/05/06 are readback,
not additional selectable side controls. The confirmed **Reapply reported alarm**
button (disabled by default) resends a complete alarm reported on the current
connection, retaining these modes without offering new mode choices.
**Refresh bed fault** is a diagnostic
button, disabled by default and hidden for the names in the generated selector
table. **Bed fault** reports its response.

#### Evidence

Based on Sealy FlexiRest 1.0.4 (4). Static app behavior is covered by packet,
parser, native entity/service and captured-session tests. Actual GATT properties,
successful write mode, motor mapping, release behavior, save/clear semantics and
onboard alarm/light behavior still need external user validation.

### ELECTROBED S3-4

**App:** [ELECTROBED](https://apkpure.net/electrobed/com.sn.b4u) 1.6 (6), `com.sn.b4u`

**Status:** Not yet tested

#### Setup

Choose **ELECTROBED app** in setup or Reconfigure and select your bed. The
advertised Bluetooth name selects the controls below. The names are shared with
other apps. A manual entry without a matching Bluetooth name keeps the original
S3-4 controls. The profile needs one writable FFE1 characteristic
in the discovered GATT table. It uses write without response when the
characteristic advertises that property and write with response otherwise.

#### Controls

Every layout has back and leg adjustment, Flat, TV, Zero Gravity, Anti-snore
and two memory slots. W3 adds combined back and leg adjustment, lumbar and four
cycle controls. W11 adds Lift. W13 adds lumbar, whole-bed height and tilt, and
the quick controls for those axes and All flat. The shared `timed_move` action
accepts the axes available on the selected layout.

The bed reports whether a saved preset is selected. An empty memory slot sends
no recall. The app's save/clear choice is available as a confirmed action.
K9 offers Anti-snore recall. Its Anti-snore save/clear action is unavailable.

Controls include light brightness and timers, head and foot massage, massage
frequency and a massage timer. Titles containing `QMS2` hide the massage controls.

<!-- generated:ff-frame-electrobed -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Bluetooth name includes | Layout | Adjustments |
|---|---|---|
| QMS-NQ or QMS3 | K2 / W3 | Back, Legs, Back and legs, Lumbar |
| QMS-MQ | K2 / W4 | Back, Legs |
| S3-4 | K9 / W11 | Back, Legs, Lift |
| S5-Y | K11 / W13 | Back, Legs, Lumbar, Lift, Tilt |

| S3-4 control | Raise (hex) | Lower (hex) | Release (hex) |
|---|---|---|---|
| Back | `FF FF FF FF 05 00 00 00 03 97 01` | `FF FF FF FF 05 00 00 00 04 D6 C3` | `FF FF FF FF 05 00 00 00 00 D7 00` |
| Legs | `FF FF FF FF 05 00 00 00 06 57 02` | `FF FF FF FF 05 00 00 00 07 96 C2` | `FF FF FF FF 05 00 00 00 00 D7 00` |
| Lift | `FF FF FF FF 05 00 00 00 0D 16 C5` | `FF FF FF FF 05 00 00 00 0E 56 C4` | `FF FF FF FF 05 00 00 00 00 D7 00` |

| S3-4 shortcut | Press (hex) | Release (hex) |
|---|---|---|
| Flat | `FF FF FF FF 05 00 00 00 08 D6 C6` | n/a |
| Rise | `FF FF FF FF 05 00 00 00 0D 16 C5` | `FF FF FF FF 05 00 00 00 00 D7 00` |
| Decline | `FF FF FF FF 05 00 00 00 0E 56 C4` | `FF FF FF FF 05 00 00 00 00 D7 00` |
<!-- /generated -->

#### Timing

The controller sends one direction frame when movement starts and sends the
shared STOP on release, cancellation or timeout. A STOP acts on the bed side.
On the S3-4, Rise and Decline keep the integration's bounded movement of Lift.
On W13 the quick controls send a single frame, and the adjustment controls
send a release. See [Timing](#timing) for the Home Assistant tap duration.
Flat and memory shortcuts send one frame when used.

#### Notifications

The controller subscribes on FFE1. Startup submits the Smart Sleep probe, clock
and sync query in order, the layout-specific series of preset queries in order,
and a light status query. The app runs these on overlapping schedules. Home
Assistant serializes the writes. Replies enable synchronization, light
brightness and the wake alarm independently. Light timers work before the
brightness reply. Position feedback is unavailable.

Use the shared `sync_clock` and `set_alarm` actions. The wake alarm supports
weekday repeats, optional massage and ring, and a choice of no movement, Zero
Gravity or Memory 1.

#### Evidence

Based on ELECTROBED 1.6. Hardware behavior remains unverified, including which
parts of an S3-4 bed move for Lift.

## Notes

### Analysis provenance

- Solace MotionFlex, HomeKobo and Sweet Night: based on their apps.
- Woosa Sleep: based on Woosa Sleep 1.1.9 (`com.sn.woosa`), [#606](https://github.com/kristofferR/ha-adjustable-bed/issues/606).
- BedSense: based on BedSense 1.8 (`com.fenmenbielei.bedsense`).
- Adjustable bed: based on the signed Adjustable bed 8.0 (8) APK
  (`com.wnhz.shidaodianqi`).
- Sleep Sophie: based on Sleep Sophie 4.0 (`com.sddq.sophie`).
- Sophie: based on Sophie 1.0.6 (`com.sddq.sophienew`).
- Motion Bed: based on Motion Bed 1.24 and 1.36 (`com.sn.blackdianqi`).
- ELECTROBED S3-4: based on ELECTROBED 1.6 (`com.sn.b4u`).
