# Jiecang

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

One wire codec (`F1 F1 ... 7E` frames over three GATT transports) serves the legacy
remotes, Jiecang apps including Beyosa, and the LOGICDATA apps.
This guide covers the codec first, then one section per profile. See
[Protocol codecs and app profiles](../design/protocol-codecs.md) for the architecture.

The MOTIONrelax phone and tablet apps and the bed side of the Sleep Smart
Air Mattress app use the `logicdata_app` bed type
([LOGICDATA app family](#logicdata-app-family)). Existing working Jiecang
configurations keep the legacy route.

## Known Models

Brands using Jiecang actuators:

- Avanti Motion LivPosition, Livlt and LivWell beds
- Comfort Motion
- Dream Comfort beds with two, three or four motors
- Dream Motion / Dreamotion Smart
- Dream Motion 2 beds with two, three or four motors
- Dream Motion HD tablet app beds
- Dream Relax Cosmo Sydney Comfort, Cosmo Vienna Luxe and Middle Rail beds
- Progressive Sleep Drift Classic, Pro and Elite (A80)
- Beyosa standard and split layouts with two, three or four motors
- Duroflex Wave standard two-, three- and four-motor layouts and top split
- NeomotionF beds with the app's two-, three-, or four-motor layouts
- Smart Bed beds: Base, Base + Massage, and Base + Massage + Night Lamp
- Smart Bed LEA Ecstasy Bed and Opulence Bed
- Vitapur RisePro beds with two, three or four motors
- ERGOBALANCE beds (app package name: Dreamask)
- Glide adjustable beds
- LOGICDATA MOTIONrelax beds, standard (P1) and middle-motor (P2) families
- LOGICDATA Vienna and Toronto (two-motor beds, P1) and Middle Rail (P2), also with
  the Sleep Smart Air Mattress app
- Jiecang-branded controllers

The Comfort Motion app does not check the model or Bluetooth name; it works with
G1 and G2 receivers, not G3. The ERGOBALANCE, Dream Motion and Dream Motion HD apps look
the same over Bluetooth, so pick the app you use in setup (see
[Choosing a profile](#choosing-a-profile)).

## Apps

| Analyzed | App | Package ID | Profile |
|----------|-----|------------|---------|
| ✅ | [Dreamotion Smart](https://play.google.com/store/apps/details?id=com.sendinfo.dreammotionpro) 1.1.8 (8) | `com.sendinfo.dreammotionpro` | [Dreamotion Smart](#dreamotion-smart) |
| ✅ | Avanti Motion 1.2.9 (12) | `com.avanti.motion.app.android.bed1` | [Avanti Motion](#avanti-motion) |
| ✅ | Vitapur RisePro 1.0.1 (2) | `com.vitapur.app.android.bed` | [Vitapur RisePro](#vitapur-risepro) |
| ✅ | Smart Bed 1.2 (3) | `com.jiecang.app.android.bed` | [Smart Bed and Smart Bed LEA](#smart-bed-and-smart-bed-lea) |
| ✅ | Smart Bed LEA 1.2 (3) | `com.lea.app.android.bed` | [Smart Bed and Smart Bed LEA](#smart-bed-and-smart-bed-lea) |
| ✅ | NeomotionF 1.0.1 (3) | `com.neomotion.app.android` | [NeomotionF](#neomotionf) |
| ✅ | Duroflex Wave 1.0.2 (3) | `com.droflex.app.android.bed` | [Duroflex Wave](#duroflex-wave) |
| ◐ | Progressive Sleep 1.4.8 (148) | `progressive.app` | [Progressive Sleep A80](#progressive-sleep-a80) |
| ✅ | Beyosa 1.0.0 (1) | `com.beyosa.bed` | [Beyosa](#beyosa) |
| ✅ | [Jiecang Bed / Comfort Motion](https://play.google.com/store/apps/details?id=com.jiecang.app.android.jiecangbed) 2.2.1 (28) | `com.jiecang.app.android.jiecangbed` | [Comfort Motion](#comfort-motion-app); the legacy route covers the same beds |
| ✅ | LOGICDATA MOTIONrelax | `com.logicdata.motionrelax` | [Legacy route](#legacy-route); app profiles in the [LOGICDATA app family](#logicdata-app-family) |
| ✅ | [MOTIONrelax phone](https://play.google.com/store/apps/details?id=com.logicdata.app.android.bed) 1.1.2 (11) | `com.logicdata.app.android.bed` | [MOTIONrelax phone and tablet](#motionrelax-phone-and-tablet) |
| ✅ | [MOTIONrelax tablet](https://play.google.com/store/apps/details?id=com.logicdata.app.android.pad.bed) 1.0.4 (5) | `com.logicdata.app.android.pad.bed` | [MOTIONrelax phone and tablet](#motionrelax-phone-and-tablet) |
| ✅ | [Sleep Smart Air Mattress](https://play.google.com/store/apps/details?id=com.logicdata.app.mattress.bed) 1.0.0 (1) | `com.logicdata.app.mattress.bed` | [Sleep Smart Air Mattress (bed)](#sleep-smart-air-mattress-bed); the pump is a [separate bed type](logicdata-sleep-smart.md) |
| ✅ | [ERGOBALANCE](https://play.google.com/store/apps/details?id=com.jiecang.dreamask.app.android.bed) 1.0.8 (8), 2.0.0 (11) | `com.jiecang.dreamask.app.android.bed` | [ERGOBALANCE (Dreamask)](#ergobalance-dreamask), [ERGOBALANCE 2.0](#ergobalance-20) |
| ✅ | [Dream Motion](https://play.google.com/store/apps/details?id=com.jiecang.dreamotion.app.android.bed) 1.0.8 (12) and 1.0.5 (11) | `com.jiecang.dreamotion.app.android.bed` | [Dream Motion 1.0.8](#dream-motion-108), [Dream Motion 1.0.5](#dream-motion-dreamotion) |
| ✅ | Dream Motion 2.4.3 (19) | `com.dreamotion.app.android.bed` | [Dream Motion 2](#dream-motion-2) |
| ✅ | [Dream Comfort](https://play.google.com/store/apps/details?id=com.jiecang.dreamotion.app.android.bed.dotmove) 1.0.0 (1) | `com.jiecang.dreamotion.app.android.bed.dotmove` | [Dream Comfort](#dream-comfort) |
| ✅ | [Dream Relax](https://play.google.com/store/apps/details?id=com.logicdata.app.android.bed.dotmove) 1.0.1 (2) | `com.logicdata.app.android.bed.dotmove` | [Dream Relax](#dream-relax) |
| ✅ | [Dream Motion HD](https://play.google.com/store/apps/details?id=com.dreamhd.jiecang.android.pad.bed) 1.0.4 (4) | `com.dreamhd.jiecang.android.pad.bed` | [Dream Motion HD](#dream-motion-hd) |

## Features

| Feature | Legacy route | Comfort Motion | ERGOBALANCE / Dream Motion | Dream Motion HD |
|---------|--------------|----------------|----------------------------|-----------------|
| Motor Control | ✅ (back and legs) | ✅ (2/3/4-motor layouts; the two-motor layout also moves back and legs together) | ✅ (by the layout you pick) | ✅ (by the layout you pick) |
| Hold Until Release | ❌ (finite pulses) | ❌ (finite pulses) | ✅ ([renewable hold](../SERVICES.md#renewable-holds)) | ✅ (renewable hold) |
| Position Feedback | ❌ | ❌ | ❌ | ❌ |
| Presets | ✅ Flat, Zero-G, Anti-Snore | ✅ Flat, Zero-G, Anti-Snore | ✅ Flat, Zero-G, Anti-Snore; Yoga when the bed reports it | ✅ same |
| Memory Presets | ✅ (3 slots, recall and save) | ✅ (2 slots, recall and save) | ✅ (2 slots, recall and save) | ✅ (2 slots, recall and save) |
| Massage | ✅ (back/leg, 0-10 levels) | ✅ (back and foot levels 0-3, mode cycling, stop; current mode not shown) | ✅ (Off and levels 1-3 per layout zone, mode, stop) | ✅ (same) |
| Lights | ✅ (toggle) | ✅ (toggle, with its state) | ✅ (toggle; RGB, brightness, timeout and automatic under-bed lighting when the bed reports them) | ✅ (same) |
| Alarm | ❌ | ❌ | ✅ (`adjustable_bed.set_alarm`) | ✅ |
| Wake Routine | ❌ | ✅ (`adjustable_bed.jiecang_wake`) | ✅ (`adjustable_bed.jiecang_wake`) | ✅ |
| Clock | ❌ | ❌ | ✅ (set when the bed asks for it) | ✅ |
| Bluetooth Rename | ❌ | ✅ (G1 only) | ✅ (G1 or G3) | ✅ (G1 or G3) |

The LOGICDATA app profiles:

| Feature | MOTIONrelax phone / tablet | Sleep Smart (bed) |
|---------|----------------------------|-------------------|
| Motor Control | ✅ (per layout) | ✅ Back, legs, both |
| Hold Until Release | ✅ ([renewable hold](../SERVICES.md#renewable-holds)) | ✅ (renewable hold) |
| Position Feedback | ❌ | ❌ |
| Presets | ✅ P1: Flat, Zero-G, Anti-Snore. P2: Flat | ✅ Flat, Zero Gravity, Anti-Snore (hold-only) |
| Memory Presets | ✅ (2 slots, recall and save, both families) | ✅ (1 slot) |
| Held Presets | ✅ P2: `adjustable_bed.logicdata_hold_preset` | ✅ Every preset and memory 1 |
| Massage | ✅ P1 only: Off and levels 1–3 per zone, mode, stop | ✅ (Off and levels 1–3 per zone, stop, mode, **Massage mode** sensor) |
| Lights | ✅ (a light that shows its state; no brightness or RGB) | ✅ (under-bed toggle) |
| Clock | ✅ Phone app (both families); ❌ tablet | ✅ (set when the bed asks for it) |
| Alarm | ✅ Phone app with P1; ❌ tablet | ❌ |
| Reset | ⚠️ Phone only, resets saved positions with confirmation, disabled by default | ⚠️ Factory reset, disabled by default |
| Bluetooth Rename | ✅ (T1 or T3) | ✅ (T1 or T3) |

Enable massage and light controls only when fitted.

Beyosa supports renewable directional holds and presets across its standard and
split layouts. See the [Beyosa profile](#beyosa) for receiver requirements.

## Choosing a profile

Detection suggests the legacy route (see its [Setup](#legacy-route)); the app
profiles are explicit choices.

### Home Assistant setup

The bed-type list groups **Beyosa, ERGOBALANCE, Dream Motion, Dream Motion HD and
Comfort Motion apps, Glide and Lierda remotes** under **Jiecang**. Setup then asks which
app or remote you use; the bed's name and services never decide it.

1. Choose the app on your phone. Dream Motion has separate choices for 1.0.8 and 1.0.5.
   Then choose the layout the app shows and whether the bed has a light. See
   [Dream Motion 2](#dream-motion-2) for the app with the 2.x version number. The transport stays **Automatic (recommended)**
   unless you open **Advanced**. For **Beyosa**, follow the separate [receiver setup](#beyosa).
2. Without an app, choose the remote's legacy controls: **No app: Glide, Comfort
   Motion or Lierda remote** (`jiecang`), then the motor count. See the
   [legacy route](#legacy-route).
3. When detection found a legacy bed, **Keep the detected or saved controls**
   saves the detected legacy route.

For an existing bed, open the entry's three-dot menu and **Reconfigure** (see
[Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed)).
The same question appears, with **Keep the detected or saved controls** leaving
the entry as it is. Choosing an
app checks the bed's Bluetooth services with the app's own transport selection
before anything is saved; a bed without that app's services keeps its setup.
Choosing a legacy route needs no check. A review lists the added and removed
controls before **Apply this change** saves it, with the same entry, address,
device and unchanged entity IDs.

Existing legacy Jiecang entries keep their original behavior until you change
them. **Configure** keeps routine settings, such as the light,
massage and connection options; the app, layout, transport and legacy-or-app
route change only through **Reconfigure**. Settings belong to one physical bed and
remain independent across a two-address pair.

LOGICDATA beds use their own bed type, `logicdata_app`; detection never selects it
(see the [LOGICDATA app family](#logicdata-app-family), which has its own
generated tables).

The tables below come from the profile data.

<!-- generated:jiecang-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### Profile summary

| Profile | Bed type | Transports | Memory | Massage levels | Name rule | Startup |
|---|---|---|---|---|---|---|
| Legacy route | `jiecang` | G3, G1 | 3 slots, payload `01` | 0-10 (wire equals level) | none | none |
| Comfort Motion | `jiecang_app` | G1, G2 | 2 slots, payload `01` | 0-3 (wire 00 02 03 04) | `[._0-9A-Za-z]{1,18}` | 6 queries, last at +700 ms |
| ERGOBALANCE (Dreamask) | `jiecang_app` | G3, G1, G2 | 2 slots, payload `00 00` | 0-3 (wire 00 02 03 04) | `[0-9A-Za-z]{1,20}` | 14 queries, last at +1900 ms |
| ERGOBALANCE 2.0 | `jiecang_app` | G1, G3, G2 | 2 slots, payload `00 00` | 0-3 (wire 00 02 03 04) | `[0-9A-Za-z]{1,20}` | 14 queries, last at +1900 ms |
| Dream Motion (version 1) | `jiecang_app` | G3, G1, G2 | 2 slots, payload `00 00` | 0-3 (wire 00 02 03 04) | `[0-9A-Za-z]{1,20}` | 14 queries, last at +1900 ms |
| Dream Motion 1.0.8 | `jiecang_app` | G1, G2, G3 | 2 slots, payload `00 00` | 0-3 (wire 00 02 03 04) | `[0-9A-Za-z]{1,20}` | 14 queries, last at +1900 ms |
| Dream Motion HD | `jiecang_app` | G3, G1, G2 | 2 slots, payload `01` | 0-3 (wire 00 02 03 04) | `[ -~]{1,20}` | 12 queries, last at +1900 ms |

### Hold and release timing

Release offsets count from the last hold frame.

| Profile | Hold refresh | Repeats | Hold until release | Final frame | Release after hold | Explicit stop |
|---|---|---|---|---|---|---|
| Legacy route | 50 ms (after each write) | 25 | no | no | +0 ms short release | +0 ms short release |
| Comfort Motion | 100 ms (after each write) | motor pulse count | no | no | +100 ms short release | +0 ms short release |
| ERGOBALANCE (Dreamask) | 100 ms (fixed rate) | motor pulse count | renewable lease | no | +50 ms long release, +150 ms long release | +0 ms long release, +100 ms long release |
| ERGOBALANCE 2.0 | 100 ms (fixed rate) | motor pulse count | renewable lease | no | +50 ms long release, +150 ms long release | +0 ms long release, +100 ms long release |
| Dream Motion (version 1) | 100 ms (fixed rate) | motor pulse count | renewable lease | yes | +100 ms short release, +800 ms long release | +0 ms short release, +700 ms long release |
| Dream Motion 1.0.8 | 100 ms (fixed rate) | 1 | renewable lease | no | +50 ms long release, +150 ms long release | +0 ms long release, +100 ms long release |
| Dream Motion HD | 100 ms (fixed rate) | motor pulse count | renewable lease | yes | +100 ms short release | +0 ms short release |

### One-shot timing

| Profile | Presets and memory recall | Memory save |
|---|---|---|
| Legacy route | 3 × 100 ms, no release | once, no release |
| Comfort Motion | once, short release after 100 ms | once, no release |
| ERGOBALANCE (Dreamask) | once, long release after 800 ms | 3 × 30 ms, no release |
| ERGOBALANCE 2.0 | once, long release after 800 ms | 3 × 30 ms, no release |
| Dream Motion (version 1) | once, long release after 800 ms | 3 × 30 ms, no release |
| Dream Motion 1.0.8 | once, long release after 500 ms | 3 × 30 ms, no release |
| Dream Motion HD | once, short release after 100 ms | 3 × 30 ms, no release |

### Layouts and axes

| Layout | Axes | Motion payload | Bilateral presets and massage | Massage zones | Profiles |
|---|---|---|---|---|---|
| `standard_2` (Back and legs (2 motors)) | back, both, legs | `01` | no | back, legs | Comfort Motion |
| `standard_2` (Back and legs (2 motors)) | back, legs, both | `01` | no | back, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| `standard_3_neck` (Back, legs and neck) | head, back, legs | `01` | no | back, legs | Comfort Motion |
| `standard_3_neck` (Back, legs and neck) | back, legs, head | `01` | no | back, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| `standard_3_lumbar` (Back, legs and lumbar) | back, legs, lumbar | `01` | no | back, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| `standard_3_hi_low` (Back, legs and height) | back, legs, bed_height | `01` | no | back, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| `standard_3_split_upper` (Split upper (3 motors)) | back, legs, right_back, both_backs | `01` | no | back, right, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion HD |
| `standard_3_split_upper` (Split upper (3 motors)) | back, legs, right_back, both_backs | `01` | no | back, right | Dream Motion 1.0.8 |
| `standard_4_legacy` (Back, legs, neck and lumbar (legacy)) | head, back, lumbar, legs | `01` | no | back, legs | Comfort Motion, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| `standard_4_bilateral` (Bilateral (4 motors)) | back, both_backs, right_back, legs, both_legs, right_legs | `00 00` | yes | back, right | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8 |
| `split_series` (Split series) | back, legs, right_back, both_backs | `01` | no | back, right, legs | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion HD |
| `split_series` (Split series) | back, legs, right_back, both_backs | `01` | no | back, right | Dream Motion 1.0.8 |
| `split_after_bilateral` (Split after bilateral) | back, legs, right_back, both_backs | `01` | yes | back, right | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8 |

Legacy route has no selectable layouts: it uses the entry's motor count.

### Startup queries

Offsets count from the start of the profile's startup sequence (see its Timing).
Each query is listed with every offset it is sent at.

**Comfort Motion**

| Offset | Query | Bytes (hex) |
|---|---|---|
| 200 ms, 300 ms | Actuator status (selector `01`) | `F1 F1 00 01 01 02 7E` |
| 400 ms, 500 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 600 ms, 700 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |

**ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8**

| Offset | Query | Bytes (hex) |
|---|---|---|
| 0 ms, 100 ms | Software | `F1 F1 00 02 40 00 42 7E` |
| 800 ms, 900 ms | Light | `F1 F1 00 02 01 00 03 7E` |
| 1000 ms, 1100 ms | Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` |
| 1200 ms, 1300 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |
| 1600 ms, 1700 ms | Alarm | `F1 F1 00 01 10 11 7E` |
| 1800 ms, 1900 ms | Software | `F1 F1 00 02 40 00 42 7E` |

**Dream Motion HD**

| Offset | Query | Bytes (hex) |
|---|---|---|
| 0 ms, 100 ms | Initial status | `F1 F1 00 00 00 7E` |
| 1000 ms, 1100 ms | Actuator status (selector `01`) | `F1 F1 00 01 01 02 7E` |
| 1200 ms, 1300 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |
| 1600 ms, 1700 ms | Alarm | `F1 F1 00 01 10 11 7E` |
| 1800 ms, 1900 ms | Software | `F1 F1 00 02 40 00 42 7E` |
<!-- /generated -->

### Aliases

A bed saved as the `comfort_motion` bed type is saved as `jiecang`, which built
the same [legacy route](#legacy-route) controller with the same timing
(schema 5.14). Its entities, entity IDs and commands are unchanged, and so are
its three memories, 0-10 massage and G3 support. The device manufacturer reads
**Jiecang**. Its app review still offers the LOGICDATA app while the bed
advertises the G1 or G3 service.

## Wire codec

Implemented once in `custom_components/adjustable_bed/codec/jiecang.py`. Profiles
(`profiles/jiecang.py`) decide which of the frames below an app sends and how it
times them. Every frame table in this section is generated from the codec.

### Transports

<!-- generated:jiecang-transports -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selection | Service | Write | Notify | Name | Profiles |
|---|---|---|---|---|---|
| G1 (Lierda1 / Comfort Motion) | `0000ff12-0000-1000-8000-00805f9b34fb` | `0000ff01-0000-1000-8000-00805f9b34fb` | `0000ff02-0000-1000-8000-00805f9b34fb` | `0000ff06-0000-1000-8000-00805f9b34fb` | Legacy route, Comfort Motion, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD, Avanti Motion, Vitapur RisePro, Smart Bed and Smart Bed LEA, Dream Motion (version 2), Dream Comfort, Dream Relax |
| G2 | `88121427-11e2-52a2-4615-ff00dec16800` | `88121427-11e2-52a2-4615-ff00dec16801` | same as write | none | Comfort Motion, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD, Avanti Motion, Vitapur RisePro, Dream Motion (version 2), Dream Comfort, Dream Relax |
| G3 (Lierda3 / LOGICDATA) | `0000fe60-0000-1000-8000-00805f9b34fb` | `0000fe61-0000-1000-8000-00805f9b34fb` | `0000fe62-0000-1000-8000-00805f9b34fb` | `0000fe63-0000-1000-8000-00805f9b34fb` | Legacy route, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD, Avanti Motion, Vitapur RisePro, Dream Motion (version 2), Dream Comfort, Dream Relax |
<!-- /generated -->

The LOGICDATA profiles drive all three, which their apps call T1, T2 and T3. Each
profile chooses among its transports as described in its Setup. Writes use
a response when the write characteristic advertises `write`, otherwise
write-without-response, except where a profile states otherwise.

### Framing and checksum

**Request:** `F1 F1 | opcode | length | payload | checksum | 7E`. The checksum is
the low byte of the sum of opcode, length and payload. Variable-length packets;
common single-byte commands occupy 7 bytes.

**Payload shapes:** controllers take either `01` (standard) or `00 00`
(bilateral). Which shape a command uses is a layout and profile rule.

**Response:** the same layout behind an `F2 F2` header (see [Responses](#responses)).

### Command encoders

Values below are what `codec/jiecang.py` builds.

#### Motion

Each down opcode is the up opcode plus one. Head and bed height share an opcode.
Only the `standard_4_bilateral` layout moves motors with the `00 00` payload.
`split_after_bilateral` moves with `01` and keeps `00 00` for presets and massage;
every other layout uses `01` throughout. The
[layout table](#layouts-and-axes) lists each layout's payloads.

<!-- generated:jiecang-motion -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Axis | Up | Down | Bilateral up / down |
|---|---|---|---|
| Back | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` | `F1 F1 01 02 00 00 03 7E` / `F1 F1 02 02 00 00 04 7E` |
| Legs | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` | `F1 F1 03 02 00 00 05 7E` / `F1 F1 04 02 00 00 06 7E` |
| Both (back and legs) | `F1 F1 05 01 01 07 7E` | `F1 F1 06 01 01 08 7E` | n/a |
| Head / neck, bed height | `F1 F1 19 01 01 1B 7E` | `F1 F1 1A 01 01 1C 7E` | n/a |
| Lumbar | `F1 F1 1B 01 01 1D 7E` | `F1 F1 1C 01 01 1E 7E` | n/a |
| Right back | `F1 F1 20 01 01 22 7E` | `F1 F1 21 01 01 23 7E` | `F1 F1 20 02 00 00 22 7E` / `F1 F1 21 02 00 00 23 7E` |
| Both backs | `F1 F1 23 01 01 25 7E` | `F1 F1 24 01 01 26 7E` | `F1 F1 23 02 00 00 25 7E` / `F1 F1 24 02 00 00 26 7E` |
| Right legs | n/a | n/a | `F1 F1 2A 02 00 00 2C 7E` / `F1 F1 2B 02 00 00 2D 7E` |
| Both legs | n/a | n/a | `F1 F1 2C 02 00 00 2E 7E` / `F1 F1 2D 02 00 00 2F 7E` |

| Release | Bytes (hex) | Description |
|---|---|---|
| Short release | `F1 F1 4E 00 4E 7E` | Button release / stop all |
| Long release | `F1 F1 4E 02 00 00 50 7E` | Bilateral release |
<!-- /generated -->

#### Presets

Preset frames use payload `01`, or `00 00` in bilateral layouts
(`standard_4_bilateral`, `split_after_bilateral`) and for Yoga.

<!-- generated:jiecang-presets -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Standard | Bilateral layouts |
|---|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` | `F1 F1 08 02 00 00 0A 7E` |
| Zero-G | `F1 F1 07 01 01 09 7E` | `F1 F1 07 02 00 00 09 7E` |
| Anti-Snore | `F1 F1 09 01 01 0B 7E` | `F1 F1 09 02 00 00 0B 7E` |
| Yoga (only when the bed reports it) | `F1 F1 28 02 00 00 2A 7E` | `F1 F1 28 02 00 00 2A 7E` |
<!-- /generated -->

#### Memory

Each profile fixes the payload shape and slot count (see the
[profile summary](#profile-summary)). The LOGICDATA apps use `01` for P1 and, in
MOTIONrelax, `00 00` for P2; Sleep Smart saves its one slot with the payload-less
`F1 F1 0A 00 0A 7E`.

<!-- generated:jiecang-memory -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Payload `01` | Payload `00 00` |
|---|---|---|
| Memory 1 recall | `F1 F1 0B 01 01 0D 7E` | `F1 F1 0B 02 00 00 0D 7E` |
| Memory 2 recall | `F1 F1 0D 01 01 0F 7E` | `F1 F1 0D 02 00 00 0F 7E` |
| Memory 3 recall | `F1 F1 18 01 01 1A 7E` | n/a |
| Memory 1 save | `F1 F1 0A 01 01 0C 7E` | `F1 F1 0A 02 00 00 0C 7E` |
| Memory 2 save | `F1 F1 0C 01 01 0E 7E` | `F1 F1 0C 02 00 00 0E 7E` |
| Memory 3 save | `F1 F1 17 01 01 19 7E` | n/a |
<!-- /generated -->

#### Massage

Zone frames are `F1 F1 | zone | 02 | 08 | level | checksum | 7E`, with `00`
instead of `08` in bilateral layouts. `level` is the wire byte, which each
profile maps from its user-facing levels.

<!-- generated:jiecang-massage -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Zone | Zone byte | Off | Level 1 | Level 2 | Level 3 |
|---|---|---|---|---|---|
| Head (back) | `12` | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 12 02 08 04 20 7E` |
| Foot (legs) | `14` | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 14 02 08 04 22 7E` |
| Right | `22` | `F1 F1 22 02 08 00 2C 7E` | `F1 F1 22 02 08 02 2E 7E` | `F1 F1 22 02 08 03 2F 7E` | `F1 F1 22 02 08 04 30 7E` |

Level columns show the app levels 0-3 (wire `00`/`02`/`03`/`04`). The legacy route
sends wire levels 0-10 directly for the back and foot zones, for example
`F1 F1 12 02 08 05 21 7E`.

| Command | Standard | Bilateral layouts |
|---|---|---|
| Massage start | `F1 F1 10 01 08 19 7E` | n/a |
| Massage stop | `F1 F1 11 01 08 1A 7E` | `F1 F1 11 02 00 00 13 7E` |
| Massage mode | `F1 F1 16 01 0A 21 7E` | `F1 F1 16 02 00 00 18 7E` |
<!-- /generated -->

Massage stop differs from movement release.

#### Lights

<!-- generated:jiecang-lights -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Bytes (hex) | Description |
|---|---|---|
| Light toggle: Legacy route, Comfort Motion, Dream Motion HD | `F1 F1 0F 00 0F 7E` | Sent alone on routes without RGB lighting, otherwise after the RGB state write |
| Light toggle: ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8 | `F1 F1 0F 02 00 00 11 7E` | Sent after the RGB state write |
| Automatic light toggle | `F1 F1 29 02 00 00 2B 7E` | The switch sends it when the reported state differs. ERGOBALANCE 2.0 shows a toggle button before its first report. Written once, except by Dream Motion HD, which sends it as a tap with a short release 100 ms later |
| RGB state | `F1 F1 52 07 BB GG RR brightness time_hi time_lo on checksum 7E` | Blue, green, red 0-255. The picker sends brightness 0-100. ERGOBALANCE 2.0 can preserve the reported brightness byte and timeout when switching power. Timeout is big-endian, power is `00`/`01`. |

Timeouts: 0, 60, 120, 180, 240, 300, 600, 900, 1200, 1500 or 1800 seconds.
<!-- /generated -->

#### Queries

Status and configuration queries share opcode `00`; the payload selects one.
Each profile's startup order is in [Startup queries](#startup-queries).

<!-- generated:jiecang-queries -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Query | Bytes (hex) | Startup query of |
|---|---|---|
| Initial status | `F1 F1 00 00 00 7E` | Dream Motion HD |
| Actuator status (selector `01`) | `F1 F1 00 01 01 02 7E` | Comfort Motion, Dream Motion HD |
| Vibration (massage) | `F1 F1 00 01 08 09 7E` | Comfort Motion, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| Alarm | `F1 F1 00 01 10 11 7E` | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| Hardware | `F1 F1 00 01 40 41 7E` | Comfort Motion, ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
| Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8 |
| Light | `F1 F1 00 02 01 00 03 7E` | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8 |
| Software | `F1 F1 00 02 40 00 42 7E` | ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1), Dream Motion 1.0.8, Dream Motion HD |
<!-- /generated -->

#### Alarm and clock

| Command | Bytes (hex) |
|---------|-------------|
| Alarm | `F1 F1 51 08 enabled any_day mask hour minute wake back leg checksum 7E` |
| Clock | `F1 F1 50 07 year-1970 month day weekday hour minute second checksum 7E` |

- Alarm `mask` sets bit 1 for Monday through bit 7 for Sunday; `any_day` is `01`
  when any weekday is selected. Massage levels are 0-3.
- Alarm wake codes: flat `0`, anti-snore `1`, zero-g `2`, memory 1 `3`,
  memory 2 `4`, yoga `6`. Yoga requires the bed's reported capability.
- Clock weekday uses Sunday = 0. HA sends it when the bed requests the clock.
  The MOTIONrelax phone always builds this P1 clock, including for the P2 family.

#### Rename

| Transport | Payload on the name characteristic |
|-----------|------------------------------------|
| G1 | Bare ASCII name |
| G3 | `01 FC 07`, name length, ASCII name |

The Dream apps write the name twice, 500 ms apart. Each profile has its own name
rule (see the [profile summary](#profile-summary)). Sleep Smart wraps its UTF-8
name on G1 too.

#### Other frames

No profile sends the timer frame (`F1 F1 0E 00 0E 7E`, timer function).

| Command | Bytes (hex) | Profiles |
|---------|-------------|----------|
| Reset | `F1 F1 1D 02 00 00 1F 7E` | Reset saved positions on MOTIONrelax phone, factory reset on Sleep Smart |
| Massage parameters query | `F1 F1 00 02 08 00 0A 7E` | Sleep Smart's massage tab |
| LOGICDATA light toggle | P1 `F1 F1 0F 00 0F 7E`, MOTIONrelax P2 `F1 F1 0F 02 00 00 11 7E` | Sleep Smart sends the P1 toggle for every family |

The legacy route does not send the both-motors, neck/height, lumbar and split
frames in the motion table above, though the bed may accept them: its former
definitions called them "Head Up/Down (Alt)" (4-motor beds), "Waist" (lumbar) and
"Back Right" / "Back Top Split" (split beds).

### Responses

Responses use the request layout behind an `F2 F2` header. Each route parses
them its own way:

- **ERGOBALANCE, Dream Motion and Dream Motion HD** use the codec's
  `parse_notification()`, below.
- **Comfort Motion** uses its own handler (see its
  [Notifications](#comfort-motion-app)).
- **The legacy route** does not subscribe to notifications.
- **The LOGICDATA profiles** use `parse_notification()` in `profiles/logicdata.py`:
  the codec parser below for clock, alarm and status replies, gated per app, plus
  two app replies. Their profile sections list what each reads.

| Prefix | Minimum length | Meaning |
|--------|----------------|---------|
| `F2 F2 11` | 5 bytes | MOTIONrelax packet family: byte 4 = `01` is the middle (P2) family |
| `F2 F2 0D` | 5 bytes | Sleep Smart massage mode from byte 4, read as two hex digits parsed as decimal: `01` long interval, `02` short interval, `03` wave, `04` continuous; non-decimal text is ignored |

#### Dream app parser

`parse_notification()` returns raw values where the apps disagree, such as the
automatic-light byte. No response checksum is required: the apps accept bad
trailers. Malformed fields are ignored instead of overwriting state, and
notifications are consumed per callback without frame assembly.

| Prefix | Minimum length | Meaning |
|--------|----------------|---------|
| `F2 F2 50` | 6 bytes | Clock request; HA replies with the clock frame |
| `F2 F2 0E` | 7 bytes | Capabilities: Yoga from byte 4 bit 1. Light configuration from a binary-string test of byte 4 (its binary digits padded with zeros to eight, reversed, character 5), not a bit mask |
| `F2 F2 0F` | 7 bytes | Layout re-apply request. Only Dream Motion HD consumes it, for light-control visibility |
| `F2 F2 51` | 7 bytes | Alarm page visible; with 14+ valid bytes: enabled (byte 4), weekday bits (byte 6), hour, minute, wake code, back and leg levels (bytes 7-11) |
| `F2 F2 52 07` | 13 bytes | RGB: blue, green, red (bytes 4-6), brightness (byte 7, at most 100), timeout (bytes 8-9), on (byte 10) |
| `F2 F2 53` | 7 bytes | Automatic light state from byte 4. ERGOBALANCE and Dream Motion treat zero as on; Dream Motion HD treats non-zero as on |
| Byte 2 `05`/`06` | 9 bytes | Light on from byte 8 bit 6; `06` also reports back (byte 4) and legs (byte 6) massage. Byte 6 is the right zone in bilateral layouts |

This parser dispatches status replies `05`/`06` on byte 2 under any header and
drops massage values outside the profile's levels. Actuator-status packets are
not motor position feedback, and no motor positions are decoded.

### STOP and release behavior

- Held movement writes the motion frame at the profile's refresh interval, then
  runs the profile's release schedule (see
  [Hold and release timing](#hold-and-release-timing)). The schedule always runs
  with a fresh event, so a cancelled action still releases the motors.
- An explicit STOP sends the same release frames with the first at offset 0.
- With a [renewable hold](../SERVICES.md#renewable-holds), ERGOBALANCE, Dream
  Motion and Dream Motion HD refresh the motion frame at their own interval
  until the lease ends or a STOP arrives, as the apps do while a button is held,
  up to the 30 s ceiling. Lease expiry runs the release schedule above. A leased
  hold never sends the final frame, so motion never restarts after it ends. The
  legacy route and Comfort Motion keep finite pulses.
- A stop during a hold ends the refresh immediately, then runs the release
  schedule from its first offset. The coordinator's STOP then sends the explicit
  stop schedule.
- Presets and memory recall are sent once or repeated, then released as the
  profile specifies. Memory save is never followed by a release.
- Massage stop is a separate frame and is not a movement release.
- Whether this works as a physical emergency stop is not known.

### Vectors

`tests/jiecang_vectors.py` lists each profile's frozen single-frame literals:
the test vectors of the accepted Comfort Motion 2.2.1, ERGOBALANCE 1.0.8, Dream
Motion 1.0.5 and Dream Motion HD 1.0.4 reports, and for the legacy route (which
has no report) the frames the pre-v5 controller sent.
`tests/test_jiecang_vectors.py` checks that every literal round-trips through
`codec.frame()` byte for byte and that each profile sends only its frozen frames.
`tests/logicdata_vectors.py` and `tests/test_logicdata_vectors.py` do the same for
the LOGICDATA profiles, from the accepted MOTIONrelax phone 1.0.6, tablet 1.0.4
and Sleep Smart 1.0.0 reports. The phone report states its massage-level rows as
a template, which the vector file expands.
Profile behavior is covered by `tests/test_jiecang.py`,
`tests/test_jiecang_app_controller.py`, `tests/test_jiecang_app_entities.py`,
`tests/test_jiecang_app_config.py` and `tests/test_dreamhd.py`; LOGICDATA behavior
by the `tests/test_logicdata_app_*.py` and `tests/test_logicdata_sleep_smart*.py`
tests.

## Profiles

Each profile section uses the fixed headings of the
[codec guide format](../BED_GUIDE_FORMAT.md#profile-sections), omitting any that
do not apply. Timing values live in the generated tables under
[Choosing a profile](#choosing-a-profile); the sections describe only what the
data cannot express.

### Legacy route

**Status:** Not yet tested

The frames are those the original controller sent, taken from earlier decompiles of Comfort Motion 2.1.6
([#127](https://github.com/kristofferR/ha-adjustable-bed/issues/127)) and
`com.logicdata.motionrelax` ([#260](https://github.com/kristofferR/ha-adjustable-bed/issues/260)).
smartbed-mqtt has no Jiecang implementation.

#### Setup

- Bed type `jiecang` ("Glide, Comfort Motion and Lierda remotes (Jiecang)"),
  which the `comfort_motion` bed type folded into (see [Aliases](#aliases)).
- Detection: the G1 or G3 service UUID, or a device name containing `jiecang`,
  `jc-`, `dream motion`, `glide`, `comfort motion` or `lierda`, yields
  `jiecang`.
- Transport: G3, then G1, otherwise the generic write characteristic
  `0000ff01-0000-1000-8000-00805f9b34fb`. Always written with response.
- Motor count selects the motors. The head and feet controls drive the back and
  legs motors.
- Only the back and legs motors are controlled. The route sends no head, lumbar,
  neck, height or right-side split frames, because no issue, capture or report
  shows a legacy bed accepting them. For a 3 or 4-motor or split bed, select the
  app profile for the bed's app instead: [Comfort Motion](#comfort-motion-app),
  [ERGOBALANCE](#ergobalance-dreamask), [Dream Motion](#dream-motion-dreamotion),
  [Dream Motion HD](#dream-motion-hd), or the
  [LOGICDATA app family](#logicdata-app-family) for MOTIONrelax and Sleep Smart beds.
- Existing legacy entries stay on this route: it keeps three memory slots, 0-10
  massage and G3 support, which the Comfort Motion app profile does not, so
  migrating them would drop entities and break G3 beds.

#### Controls

| Control | Frames |
|---------|--------|
| Back / head and legs | Motion table, standard payload |
| Flat, Zero-G, Anti-Snore | Preset table, standard payload |
| Memory 1-3 recall and program | Memory table, payload `01`; others warn and do nothing |
| Massage back and foot, 0-10 | Massage zones `12` and `14`; levels step 0-10, off writes level 0 to both |
| Massage toggle | Massage start when both levels are 0, otherwise massage stop |
| Massage mode cycle | Massage mode, standard |
| Light toggle | Light toggle without payload |

#### Timing

See the [generated tables](#hold-and-release-timing).

#### Notifications

None: the legacy route does not subscribe.

#### Evidence

None beyond the controller's own tests.

#### MOTIONrelax beds on this route

The accepted MOTIONrelax 1.0.6 and 1.0.4 apps find a bed only by scanning for
the G1 (T1) and G3 (T3) services; neither app has a name, manufacturer-data or
service-data filter. While a `jiecang` bed advertises either service, its
profile review and Jiecang question offer the
[LOGICDATA app](#logicdata-app-family). A bed that lands on `jiecang` by its name
alone is not known to be a MOTIONrelax bed.

A MOTIONrelax bed that still runs this route, for example one whose services were
missing from the advertisement, differs from the apps. This route:

- sends P1 frames only, so a P2 (middle-motor) bed gets frames from the other
  packet family;
- refreshes movement every 50 ms for 25 frames and releases at once, where the
  apps refresh every 100 ms, add one final movement frame and release 100 ms later;
- offers memory slot 3 and massage levels 1 and 5-10, which the apps never send;
- prefers G3, then G1, and never writes T2, where the apps write to whichever
  transport service enumerates last, which can be T2;
- subscribes to no notifications.

Set such a bed up with the LOGICDATA row, or choose the LOGICDATA app in
Reconfigure's bed-type list, which then asks the app, packet family and layout.

### Comfort Motion app

**App:** [Comfort Motion](https://play.google.com/store/apps/details?id=com.jiecang.app.android.jiecangbed)
2.2.1 (28), `com.jiecang.app.android.jiecangbed`.

**Status:** Not yet tested

#### Setup

1. Select the Jiecang bed type, then **Comfort Motion app**.
2. Choose the physical layout used in the app: back/legs, back/legs/neck, or
   back/legs/neck/lumbar.
3. Enable massage and light controls only when fitted.

- Detection: none. Shared Bluetooth UUIDs do not identify the app. The app scans
  only G1's service, with no name, manufacturer or RSSI restrictions, and its
  barcode and saved-address routes also reach G2. HA uses its own Bluetooth
  scanner and manual address selection; select this app explicitly, including
  for G2.
- There is no PIN, bonding or login exchange.
- Transport **Auto** uses the last complete matching transport in GATT
  enumeration order, retaining both notification subscriptions when both exist.
  Select G1 or G2 to pin one. G3 is unsupported by this app.
- Writable name roles are rediscovered per connection; G2 alone cannot reuse an
  old G1 name handle.
- Write response mode comes from the discovered characteristic properties.
- Comfort Motion sends only the app's frames and the raw rename.

#### Controls

| Control | Frames and layouts |
|---------|--------------------|
| Back, legs | Motion table, all layouts |
| Back/legs together | Two-motor layout |
| Neck (HA `head` axis) | Three- and four-motor layouts |
| Lumbar | Four-motor layout |
| Flat, Zero-G, Anti-Snore | Preset table |
| Memory 1-2 recall and save | Memory table |
| Massage back (HA `head` zone) and foot, 0-3 | Massage zones `12` and `14` |
| Massage mode | Massage mode, standard, without a release or an invented mode number |
| Massage stop | Massage stop, standard |
| Light | Light toggle without payload |

- Massage up/down uses the last tag-06 state; bounds do nothing. Unrecognized wire
  levels leave the slider unknown and make stepping a no-op. Writes do not
  optimistically change reported state.
- Light on/off actions toggle only when the last reported state differs and refuse
  unknown state. The native toggle remains available before feedback. Neither
  writes nor disconnects fabricate feedback.
- Each hold ends with its release, including on cancellation and exceptions.
- When a position recall is recent, pressing Stop sends two Back up writes
  100 ms apart and then the ordinary short release.

#### Timing

- Hold, release and one-shot timing: see the
  [generated tables](#hold-and-release-timing).
- Connection setup: HA subscribes to notifications 100 ms after setup starts,
  then sends the [startup queries](#startup-queries) at their offsets from setup
  start, serialized. Queries run without a layout or massage gate, including with
  massage disabled. They are scheduled duplicate writes, not ACK retries.
- HA cancels a failed setup and removes its subscriptions instead of letting old
  timers write after a reconnect. The next connection gets a fresh batch.

#### Notifications

`ComfortMotionController._handle_notification` reads the tag at byte 2 under any
header, without frame validation or assembly:

| Tag at byte 2 | Minimum length | Consumed fields |
|---------------|----------------|-----------------|
| `0F` | 7 bytes | byte 4: layout 1..6, otherwise 0 |
| `05` | 9 bytes | byte 8, bit 6: light on |
| `06` | 9 bytes | byte 4: unsigned back massage; byte 6: unsigned foot massage; byte 8, bit 6: light on |

- Raw massage values outside the profile's levels are kept and shown as unknown.
- Other, short or empty values are ignored safely.
- Layout 1/2 describes two motors, 3/4 three, and 5/6 four; even values
  initially show massage navigation. These are app UI layouts, not continuing
  write gates.
- The app retains motor selection, massage zone and intensity and active panels
  through repeated, changed or invalid layouts and same-instance reconnect.
- HA keeps explicitly selected axes stable, retains reported state across its
  controller replacement on reconnect, and never clears massage or light state on
  a layout reply.
- The latest reported layout and raw intensity values remain in protocol
  diagnostics.
- A user can change physical layout or massage presence in options without
  relying on the app's stale-selector behavior.

#### Services

**Wake routine:** `adjustable_bed.jiecang_wake` with `preset` set to `memory_1`,
`memory_2`, `zero_g`, `flat` or `anti_snore`, and optional
`head_level`/`foot_level` 0..3.

| Offset | Action |
|--------|--------|
| 0 ms | Back massage at `head_level`, release 100 ms later (zero skips the zone) |
| 200 ms | Foot massage at `foot_level`, release 100 ms later (zero skips the zone) |
| 500 ms | Preset, without a subsequent release, as on the app's conditional alarm path |

- Cancellation always releases; stop the massage with `adjustable_bed.jiecang_stop_wake`.
- Massage must be enabled before using nonzero levels. Yoga is unsupported and
  rejected before writes.
- Schedule the service with Home Assistant automations. There is no BLE alarm
  programming or clock-setting command.

**Rename:** `adjustable_bed.rename` writes the name bare to the discovered G1
name role, following the profile's name rule (see the
[profile summary](#profile-summary)). There is no name acknowledgment. This does
not change HA's local device name.

#### Evidence

Physical actuator effects, ATT properties, release effects, mode
names and whether renames persist still need testing by owners.

### Dream app family

**Status:** Not yet tested

ERGOBALANCE, Dream Motion and Dream Motion HD share the behavior below. Their own
sections list what differs.

#### Setup

- Detection: none. The apps use the same Bluetooth services, so a service UUID
  cannot determine which app's release behavior or layout applies. No pairing,
  PIN or device-name pattern comes from these apps. Layout, massage and light are
  your choices; the name or a shared service never sets them.
- Automatic transport selection uses a coherent GATT service and its
  corresponding write, notification and name channels, trying G3, then G1, then
  G2. Explicit G1/G2/G3 overrides are available.
- Layouts are listed in the [layout table](#layouts-and-axes). The separate
  split-after-bilateral option keeps the app's combination of standard split
  movement with bilateral presets and massage. It does not rely on accidentally
  retained Android settings.

#### Controls

- Movement, presets and memory follow the command tables and the layout's
  payloads. Yoga appears only when the bed reports it.
- Massage level writes one frame. In bilateral layouts it is followed by the
  profile's recall release (see [One-shot timing](#one-shot-timing)).
- Massage mode writes one frame, then a long release after 1000 ms.
- Lights: on, off, color, brightness and timer write the full RGB state. When no
  light state has been received, HA first sends the light query twice (100 ms
  apart) and waits up to 1 s; without a reply it refuses the change, preserving
  unknown color and timer settings.
- Light toggle: RGB state write, the toggle after 150 ms, then short and long
  release 80 ms later.
- Automatic light: the toggle frame is written once, only when the reported state
  differs. With no report yet, HA waits up to 2 s for one without sending a query,
  since no known query asks for it.
- Color, brightness, timeout and automatic lighting require the light option, a
  non-bilateral layout and the bed's reported light-configuration capability.
  Dream Motion HD has its own visibility rules (see its Notifications).
- Cleanup also runs when Home Assistant cancels a command; a cancelled hold never
  sends the final movement packet. Presets, save operations, massage and lighting
  keep their own command sequences instead of sharing a universal repeat/stop
  schedule.

#### Timing

- Hold, release and one-shot timing: see the
  [generated tables](#hold-and-release-timing).
- Startup: when the selected transport has a complete G1 or G3 profile (or G2 next
  to one), HA waits 1 s after subscribing, then sends the
  [startup queries](#startup-queries) at their offsets. It then waits up to 0.5 s
  for the capability reply. On G3, the name characteristic is subscribed 3 s after
  the queries start when it supports notifications.
- HA subscribes before the first query and sends the startup sequence once per
  connection, with each query twice as the apps do.

#### Notifications

The [Dream app parser](#dream-app-parser). Capability replies gate Yoga and the
light controls; HA answers clock requests with the clock frame.

#### Services

- `adjustable_bed.set_alarm` writes the app's weekly alarm configuration.
  It accepts a time, weekdays, wake preset and massage levels. Storing that
  configuration is separate from executing the Android app's local wake routine.
  On an older Dream Motion or Dream Motion HD pair using one connection at a
  time, both sides must already have reported Yoga to use it as a wake preset.
  Home Assistant checks both sides before saving, then checks each side again
  when it reconnects. If the second side fails then, the first may already have
  saved the alarm. Check both sides before retrying.
  Dream Motion 1.0.8 requires two simultaneous connections for a two-sided
  Yoga alarm. With one connection, set each side separately.
- `adjustable_bed.jiecang_wake` executes the app's wake packet sequence. Use a
  Home Assistant time trigger when local scheduling is required. Yoga can be
  encoded in the alarm configuration but is not an implemented wake choice in any
  app's executor.
- `adjustable_bed.jiecang_stop_wake` stops active wake massage without changing
  the saved alarm schedule. It sends the standard massage stop, even on bilateral
  layouts.
- `adjustable_bed.rename` (or the older `rename`) writes a Bluetooth name
  that matches the profile's name rule (see the
  [profile summary](#profile-summary)). This changes the advertised device name,
  separately from its friendly name in Home Assistant.
- The normal cover, button, light, number and select actions remain available for
  individual movement, presets, massage and lighting.

**Wake sequence.** Alarm massage uses standard-payload frames on every layout,
including bilateral ones. ERGOBALANCE and Dream Motion send a long release when
the routine is cancelled; [Dream Motion HD](#dream-motion-hd) handles completion
and cancellation itself.

<!-- generated:jiecang-wake -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

Offsets count from the start of the routine. A zone at level 0 is skipped, and a
preset replaces the memory recall.

**ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1)**, every other layout

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Leg massage | 300 ms, 330 ms, 360 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 390 ms, 420 ms, 450 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 02 00 00 0F 7E` |
| Long release, memory 2 only | 1600 ms | long release |
| Long release | 1690 ms, 1720 ms | long release |

**ERGOBALANCE (Dreamask), ERGOBALANCE 2.0, Dream Motion (version 1)**, `split_series`, `split_after_bilateral`

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Right massage, at the back level | 180 ms, 210 ms, 240 ms | `F1 F1 22 02 08 02 2E 7E` |
| Short release | 270 ms, 300 ms, 330 ms | short release |
| Leg massage | 500 ms, 530 ms, 560 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 590 ms, 620 ms, 650 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 02 00 00 0F 7E` |
| Long release | 1690 ms, 1720 ms | long release |

**Dream Motion 1.0.8**, every other layout

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Leg massage | 300 ms, 330 ms, 360 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 390 ms, 420 ms, 450 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 02 00 00 0F 7E` |
| Long release, memory 2 only | 1300 ms | long release |
| Long release | 1390 ms, 1420 ms | long release |

**Dream Motion 1.0.8**, `split_series`, `split_after_bilateral`

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Right massage, at the back level | 180 ms, 210 ms, 240 ms | `F1 F1 22 02 08 02 2E 7E` |
| Short release | 270 ms, 300 ms, 330 ms | short release |
| Leg massage | 500 ms, 530 ms, 560 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 590 ms, 620 ms, 650 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 02 00 00 0F 7E` |
| Long release | 1390 ms, 1420 ms | long release |

**Dream Motion HD**, every other layout

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Leg massage | 500 ms, 530 ms, 560 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 590 ms, 620 ms, 650 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 01 01 0F 7E` |

**Dream Motion HD**, `standard_3_split_upper`, `split_series`

| Step | Offsets | Frame at level 1, memory 2 |
|---|---|---|
| Back massage | 0 ms, 30 ms, 60 ms | `F1 F1 12 02 08 02 1E 7E` |
| Short release | 90 ms, 120 ms, 150 ms | short release |
| Right massage, at the back level | 180 ms, 210 ms, 240 ms | `F1 F1 22 02 08 02 2E 7E` |
| Short release | 270 ms, 300 ms, 330 ms | short release |
| Leg massage | 500 ms, 530 ms, 560 ms | `F1 F1 14 02 08 02 20 7E` |
| Short release | 590 ms, 620 ms, 650 ms | short release |
| Preset or memory recall | 800 ms, 830 ms, 860 ms, 890 ms, 920 ms | `F1 F1 0D 01 01 0F 7E` |
<!-- /generated -->

#### Evidence


After a recent recall in ERGOBALANCE, Dream Motion, Dream Motion HD or
Beyosa, pressing Stop sends two Back up writes 100 ms apart and then the
app's ordinary releases. Split-back layouts with a combined Back up command
use it because their recalls address the whole base.

### ERGOBALANCE (Dreamask)

**App:** [ERGOBALANCE](https://play.google.com/store/apps/details?id=com.jiecang.dreamask.app.android.bed)
1.0.8 (8), `com.jiecang.dreamask.app.android.bed`.

**Status:** Not yet tested

Behaves as the [Dream app family](#dream-app-family), except as below.

#### Setup

- Selecting G2 requires G1 or G3 to be present as well.

#### Timing

See the [generated tables](#hold-and-release-timing).

#### Evidence


### ERGOBALANCE 2.0

**App:** [ERGOBALANCE](https://play.google.com/store/apps/details?id=com.jiecang.dreamask.app.android.bed)
2.0.0 (11), `com.jiecang.dreamask.app.android.bed`.

**Status:** Not yet tested on a physical receiver

#### Setup

Choose **ERGOBALANCE 2.0 app**. **Detect from bed** uses the software, actuator
and controller replies to select a layout. You can also choose the layout
shown in the phone app. Receivers that only expose the shared G2 characteristic
can use a manual layout. **Split after bilateral** uses split upper movement
with bilateral presets and massage.

The standard Bluetooth discovery uses G1 and G3. A configured address can
also use G2. Automatic selection uses the current service discovery order.
The advanced Bluetooth receiver field can pin the command channel.

#### Controls

- Back and legs, with additional sections depending on the layout. Includes
  a combined back-and-legs control on the two-motor layout and combined
  upper or leg controls where the receiver offers them.
- Flat and the reported Zero gravity, Anti-snore, Yoga and memory presets.
  Up to two memory positions can be saved after confirmation.
- Up to three massage zones with four settings, including Off. Extended
  firmware reports whether it supports massage. Enable **Massage controls**
  in setup for older firmware with massage.
- Under-bed light on supported receivers. Compatible non-bilateral layouts
  can adjust color, brightness and the light timer. Automatic light also
  requires the sensor flag on extended firmware. Use the toggle button until
  the bed reports its state on the current connection. The switch becomes
  available when that report arrives.

#### Timing

See the [generated tables](#hold-and-release-timing) for movement, startup
and memory. The automatic light toggle sends one frame. The main light
toggle sends the last reported light settings or the app's defaults, then
the toggle after 150 ms and both releases after 230 ms. Legacy power feedback
is enough to turn the light on or off. The Yoga wake action sends three preset frames at
800 ms and three long releases at 1,600 ms.

#### Notifications

Configuration replies describe the controls. Light replies update power,
color, brightness and the timer. Massage levels follow the active layout.
Movement uses timed controls and the receiver reports no motor positions.
The alarm sensor shows the last reported time, schedule, wake position and
massage strengths. A disabled alarm reports a display time of 07:00.

#### Services

- Use [Set alarm](../SERVICES.md#set_alarm) to store the bed alarm and
  [Sync clock](../SERVICES.md#sync_clock) to set its clock.
- On a sequential pair, select one side for alarm changes, memory recall or
  saving, and timed moves that use a receiver-detected layout. These actions
  use settings read on the same connection that sends the command.
- Use **Jiecang wake** for immediate motion and optional massage from a Home
  Assistant automation. Wake presets other than Flat and wake massage require
  a software report on the current connection. For a pair using sequential
  connections, target one side per call. Flat without massage can run on both
  sides when both layouts are selected manually. **Jiecang stop wake** stops
  wake massage without changing the stored alarm.
- **Rename** accepts 1–20 ASCII letters or digits on an unwrapped name
  channel. Wrapped names accept 1–9 or 16–20 characters.

#### Evidence

The 2.0.0 app and the simulated receivers cover the BLE routes. Physical
movement, receiver defaults and scheduled wake behavior are unverified.

### Dream Motion (Dreamotion)

**App:** [Dream Motion](https://play.google.com/store/apps/details?id=com.jiecang.dreamotion.app.android.bed)
1.0.5 (11), `com.jiecang.dreamotion.app.android.bed`.

**Status:** Not yet tested

Behaves as the [Dream app family](#dream-app-family), except as below.

#### Setup

- Standalone G2 is supported through the manual connection route.

#### Timing

See the [generated tables](#hold-and-release-timing).

#### Evidence


### Dream Motion 1.0.8

**App:** Dream Motion 1.0.8 (12), `com.jiecang.dreamotion.app.android.bed`.

**Status:** Not yet tested

Behaves as the [Dream app family](#dream-app-family), except as below.

#### Setup

Choose **Dream Motion app (1.0.8)** under **Jiecang**, then select the layout from
the app. There are seven standard layouts and one top-split series. If the app
was set to the new four-motor layout before switching to the top-split series,
choose **Split after bilateral** to preserve the two-byte preset and massage controls.
Choose which accessories the bed has. The top-split series offers back massage
on both sides. On the two top-split layouts, foot massage is available through
the alarm.

Automatic transport uses the last matching GATT control route. A compatible G2
receiver can be added by address. G2 alone opens a notification channel and
sends no startup query train. Control and rename writes use write without
response when available, including when the characteristic supports both modes.
Otherwise they use write with response.

G1 and G3 provide the name channel. G1 names use 1–20 ASCII letters or digits.
With both services present, the name goes to the last matching name channel
using the G1 format. G3 alone wraps names of 1–9 or 16–20 characters.

#### Controls

When under-bed lighting is enabled in setup, use **Refresh light settings** to
request its settings. The light and timer controls become available once the
receiver reports its color and timer on the current connection.
Saving either memory position requires confirmation, including a combined save
on a pair of Dream Motion 1.0.8 receivers.

#### Timing

See the [hold and release timing](#hold-and-release-timing) and [one-shot timing](#one-shot-timing).
Tap **Flat** on the dashboard card to recall the flat position. Holding **Flat**
repeats the key every 100 ms. The app ends a Flat hold by ending the repeats
and sends no separate release frame. How the bed responds when the repeats
end has not been verified on hardware.

The `timed_move` action refreshes a motor direction for the requested duration
before releasing it. See the [Dream app wake sequence](#dream-app-family) for
the split massage and preset timing.

#### Notifications

The hardware report reuses the chosen layout. These receivers send light and
massage status and alarm settings, and may request the clock. See the
**Alarm enabled** and **Alarm time** diagnostics for the reported settings.

#### Services

Use `adjustable_bed.sync_clock` to set the receiver's clock, and
`adjustable_bed.hold_control` with `flat` for a timed Flat hold. In the top-split
series, the back alarm level drives the left and right back zones in sequence.

#### Evidence

Based on Dream Motion 1.0.8 (12).

### Dream Motion HD

**App:** [Dream Motion HD](https://play.google.com/store/apps/details?id=com.dreamhd.jiecang.android.pad.bed)
1.0.4 (4), `com.dreamhd.jiecang.android.pad.bed`.

**Status:** Not yet tested

Behaves as the [Dream app family](#dream-app-family), except as below.

#### Setup

- An explicit tablet profile. It does not migrate existing phone-app or legacy
  entries.
- Layouts: the standard layouts with independent massage and light choices, plus
  the split-series layout (see the [layout table](#layouts-and-axes)).
  Bilateral and split-after-bilateral belong to other profiles and are rejected
  for HD.
- The existing setup massage option and **Enable light controls** apply.
- Standalone G2 is supported through the manual connection route. G2 has no name
  channel and no startup queries when selected alone; standalone setup completion
  is not a hardware claim.

#### Controls

- Massage is Off and levels 1-3; normal steps, mode changes and stop write once.
  Intensity changes await notification feedback.
- Lights: RGB color, brightness and timeout use the app's BGR packet. When no
  light state has been received, HA sends the initial status query instead of the
  light query.
- Light toggle: the RGB state at 0 ms, a short release at +100 ms, the light
  toggle without payload at +200 ms and a final short release at +300 ms. A
  cancelled toggle still ends with the short release.
- Automatic light: the toggle frame is sent as a tap with a short release (see
  the [lights table](#lights)), not written once.
- HA always honors **Enable light controls**, even where the Android UI would
  reveal a picker despite that preference.

#### Timing

See the [generated tables](#hold-and-release-timing). HD has its own startup
queries, without a light-status query.

#### Notifications

- Right-back and leg feedback share byte 6 on split layouts, so both sliders
  report that value rather than inventing a third feedback field.
- A negative light-configuration reply hides the picker and persists
  suppression. A later positive reply reveals it without clearing suppression. A
  light-status reply reveals only the picker when suppression is clear, never the
  automatic-light switch.
- A layout re-apply request hides the light controls when light is disabled and
  the layout is not split series.
- Connection resets light visibility and cached color.
- Automatic-light status treats zero as off and any nonzero value as on. Its
  physical sensor meaning is not known.
- Late capability and RGB replies add the corresponding controls without
  reloading HA. Repeated negative and positive feature replies retire and
  recreate the RGB, brightness, timer, automatic-light and Yoga controls as their
  gates change.
- For paired HD beds, each side's Yoga button follows that side's reported
  capability. The combined Yoga button appears only when both sides support it,
  and follows later withdrawals and replies without reloading the pair.

#### Services

- The weekly-alarm and wake services of the [Dream app family](#dream-app-family)
  work for HD.
- Wake routine: see the [wake sequence](#dream-app-family); it has none of the
  phone apps' long releases. HA sends a short release on completion and stops
  wake massage on cancellation or failure, including a failed release write.
- `adjustable_bed.rename` accepts printable ASCII names, including spaces. G1
  writes the bare name; G3 prefixes the name's byte length, correct for every
  length. Non-ASCII names are rejected. The older `rename` alias keeps its
  narrower released schema.

#### Evidence


### LOGICDATA app family

**Status:** Not yet tested

The `logicdata_app` bed type selects one of three app profiles in
`profiles/logicdata.py`: `phone`, `tablet` or `sleep_smart`. Each drives two packet
families, chosen independently of the GATT transport: P1 sends the standard `01`
payload and P2 the `00 00` payload. Their own sections list what differs. Existing
[Jiecang legacy](#legacy-route) and [SILVERmotion/SimplicityFrame](logicdata.md)
configurations retain their previous behavior.

#### Setup

1. Select **SILVERmotion (SimplicityFrame), MOTIONrelax phone and tablet, and
   Sleep Smart Air Mattress apps · LOGICDATA** in the bed-type list, or
   **LOGICDATA: SILVERmotion (SimplicityFrame), MOTIONrelax phone and tablet, and
   Sleep Smart Air Mattress apps** under the brands. Searching for SILVERmotion, MOTIONrelax or Sleep
   Smart finds the same row.
2. Choose the app: the MOTIONrelax phone or tablet app, or the Sleep Smart Air
   Mattress app's bed base. SILVERmotion runs the [SimplicityFrame](logicdata.md)
   protocol and the Sleep Smart air mattress pump is
   [its own device](logicdata-sleep-smart.md), so both are answers of the same
   question.
3. Answer the app's own questions: the packet family, then the physical layout
   the app offers (see each profile below), the light and, under Advanced, the
   transport.

- Configure keeps the light setting. Another app, family, layout or transport
  goes through **Reconfigure**, which checks that the link has the chosen app's
  transport before it saves and lists the controls that change. A bed entry
  never changes into the pump.
- A legacy `jiecang` entry whose bed advertises the G1 or G3 service has a
  profile review that suggests this family. Its Repairs
  issue opens the Reconfigure question with **LOGICDATA app: MOTIONrelax, or the
  Sleep Smart Air Mattress bed base** as one more answer; that answer continues
  with these questions and the LOGICDATA transport check. The issue stays open
  until a change is saved or you choose **Keep the detected or saved controls**.

- Detection: none. The Bluetooth service alone cannot identify those choices; the
  `ff12` and `fe60` services are shared with other Jiecang/Lierda-based apps, and
  existing entries keep their bed type.
- Automatic transport selection keeps each service's write, notification and
  name characteristics together. It needs exactly one complete transport; when
  GATT is ambiguous, select one explicitly. Explicit T1, T2 and T3 choices are
  available.
- Writes use a response when the characteristic advertises `write`, otherwise
  write-without-response. The apps use no PIN or pairing flow.
- For two separately addressed beds, configure each side before combining them.
  Shared paired-bed options preserve each side's app, packet family, layout and
  transport. Separate the combined bed temporarily to change those per-side settings.

#### Controls

- Every axis uses the global short release, so all motor controls on one bed
  share one scheduler resource. An explicit stop sends the short release
  immediately.
- Massage levels are Off and levels 1–3, wire values `00`/`02`/`03`/`04`. HA's
  head zone is the back (left back in `split_series`), the foot zone the legs,
  and the right zone the right back in `split_series`. Massage level and massage
  stop are single frames.
- When lighting is enabled, the Under-bed lights binary sensor exposes the
  latest notification state. The light button remains toggle-only; pressing it
  does not optimistically replace the reported state.
- Neither app reports motor positions, brightness or RGB color, so the
  integration does not create those controls.

#### Timing

Every LOGICDATA profile supports a
[renewable hold](../SERVICES.md#renewable-holds): movement refreshes at the
movement interval until the lease ends or a STOP arrives, up to the 30 s
ceiling, then sends the touch release. A leased hold sends no final frame.

The tables below come from the profile data.

<!-- generated:logicdata-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

**LOGICDATA profile summary**

| Profile | P2 payload `00 00` on | Presets (P1 / P2) | Memory | Massage | Clock request | Alarm | Name rule | Name writes |
|---|---|---|---|---|---|---|---|---|
| MOTIONrelax phone app | back and legs movement, presets, memory, light | flat, zero_g, anti_snore / flat | 2 slots | P1 | 6+ bytes | P1 | `[ -~]{1,255}` (ascii) | +0 ms; T1 bare |
| MOTIONrelax tablet app | back and legs movement, presets, memory, light | flat, zero_g, anti_snore / flat | 2 slots | P1 | none | none | `[ -~]{1,255}` (ascii) | +0 ms, +500 ms; T1 bare |
| Sleep Smart Air Mattress app (bed base) | back and legs movement | flat, zero_g, anti_snore / flat, zero_g, anti_snore | 1 slot | P1, P2 | 3+ bytes | none | `[0-9a-zA-ZäöüÄÖÜß]{1,20}` (utf-8) | +0 ms; always wrapped |

**LOGICDATA timing**

| Profile | Movement refresh | Hold until release | Touch release | Held presets (P1 / P2) | Hold refresh | Memory save | Light | Massage mode | Massage query |
|---|---|---|---|---|---|---|---|---|---|
| MOTIONrelax phone app | 100 ms, final frame | renewable lease | +100 ms short release | none / flat, memory_1, memory_2 | flat 100 ms + final frame, memory_1 200 ms, memory_2 200 ms | +0 ms, +30 ms, +60 ms | +80 ms short release, +80 ms long release, +100 ms short release | +1000 ms long release, +1100 ms short release | none |
| MOTIONrelax tablet app | 100 ms, final frame | renewable lease | +100 ms short release | none / flat, memory_1, memory_2 | flat 100 ms + final frame, memory_1 200 ms, memory_2 200 ms | +0 ms, +30 ms, +60 ms | +80 ms short release, +80 ms long release, +100 ms short release | none | none |
| Sleep Smart Air Mattress app (bed base) | 100 ms, final frame | renewable lease | +100 ms short release | flat, zero_g, anti_snore, memory_1 / flat, zero_g, anti_snore, memory_1 (buttons hold) | flat 200 ms, zero_g 200 ms, anti_snore 200 ms, memory_1 200 ms | +0 ms, no payload | +80 ms short release, +80 ms long release, +100 ms short release | +1000 ms long release, +1100 ms short release | +100 ms, +250 ms, +450 ms |

**LOGICDATA startup**

| Profile | Wait, then subscribe | T3 name subscription | Clock |
|---|---|---|---|
| MOTIONrelax phone app | 1000 ms | at +3000 ms | at +3000 ms, +3100 ms |
| MOTIONrelax tablet app | 1000 ms | at +3000 ms | none |
| Sleep Smart Air Mattress app (bed base) | 300 ms | 100 ms after T3 data; queries only once both succeed | on request |

**MOTIONrelax phone app P1**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 1000 ms, 1100 ms | Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` |
| 1200 ms, 1300 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |

**MOTIONrelax phone app P2**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 1000 ms, 1100 ms | Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` |
| 1200 ms, 1300 ms | Software | `F1 F1 00 02 40 00 42 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |

**MOTIONrelax tablet app P1**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 1000 ms, 1100 ms | Actuator status (selector `01`) | `F1 F1 00 01 01 02 7E` |
| 1200 ms, 1300 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |

**MOTIONrelax tablet app P2**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 1000 ms, 1100 ms | Actuator status (selector `01`) | `F1 F1 00 01 01 02 7E` |
| 1200 ms, 1300 ms | Software | `F1 F1 00 02 40 00 42 7E` |
| 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |

**Sleep Smart Air Mattress app (bed base) P1**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 300 ms | Software | `F1 F1 00 02 40 00 42 7E` |
| 600 ms, 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |
| 900 ms, 1200 ms, 1300 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1000 ms, 1100 ms, 1200 ms, 1500 ms | Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` |
| 1800 ms, 2100 ms | Light | `F1 F1 00 02 01 00 03 7E` |
| 2400 ms, 2700 ms | Device status | `F1 F1 00 00 00 7E` |

**Sleep Smart Air Mattress app (bed base) P2**

| Offsets | Query | Bytes (hex) |
|---|---|---|
| 300 ms, 1200 ms, 1300 ms | Software | `F1 F1 00 02 40 00 42 7E` |
| 600 ms, 1400 ms, 1500 ms | Vibration (massage) | `F1 F1 00 01 08 09 7E` |
| 900 ms | Hardware | `F1 F1 00 01 40 41 7E` |
| 1000 ms, 1100 ms, 1200 ms, 1500 ms | Actuator status (selector `50`) | `F1 F1 00 01 50 51 7E` |
| 1800 ms, 2100 ms | Light | `F1 F1 00 02 01 00 03 7E` |
| 2400 ms, 2700 ms | Device status | `F1 F1 00 00 00 7E` |

**LOGICDATA layouts and axes**

| Layout | Axes | Massage zones | Profiles |
|---|---|---|---|
| `standard_2` (Back and legs (2 motors)) | back, legs, both | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app, Sleep Smart Air Mattress app (bed base) |
| `standard_3_neck` (Back, legs and neck) | back, legs, head | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app |
| `standard_3_lumbar` (Back, legs and lumbar) | back, legs, lumbar | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app |
| `standard_3_hi_low` (Back, legs and height) | back, legs, bed_height | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app |
| `standard_3_split_upper` (Split upper (3 motors)) | back, right_back, both_backs, legs | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app |
| `standard_4` (Back, legs, neck and lumbar) | head, back, lumbar, legs | back, legs | MOTIONrelax phone app, MOTIONrelax tablet app |
| `split_series` (Split series) | back, right_back, legs | back, right | MOTIONrelax phone app, MOTIONrelax tablet app |
| `split_series` (Split series) | back, legs, both | back, right | Sleep Smart Air Mattress app (bed base) |
| `middle` (Middle layout) | back, legs | none | MOTIONrelax phone app, MOTIONrelax tablet app |
| `vienna_split` (Vienna with left and right massage (2 motors)) | back, legs | back, right | MOTIONrelax phone app |
<!-- /generated -->

- Movement repeats at the refresh interval for the motor pulse count; on normal
  completion the app's final movement write, then the touch release. A cancelled
  movement sends the release without another movement write.
- Timed moves include the terminal write and release delay in the requested
  duration, rounded up to the next refresh interval, so the release lands at the
  requested duration.
- Startup offsets count from the start of the query sequence: after the data
  subscription for MOTIONrelax, after readiness for Sleep Smart.

#### Notifications

The apps do not validate checksum/trailer or declared payload lengths; HA
preserves that and only guards field bounds. Status replies `05`/`06` (any header,
9+ bytes) report the light and massage levels. The second level describes the
right zone in `split_series` and `vienna_split`, and the legs on other layouts.

#### Evidence

Based on the MOTIONrelax phone, MOTIONrelax tablet and Sleep Smart Air Mattress
apps (`tests/test_logicdata_vectors.py`).

### MOTIONrelax phone and tablet

**App:** [MOTIONrelax phone](https://play.google.com/store/apps/details?id=com.logicdata.app.android.bed)
1.1.2 (11), `com.logicdata.app.android.bed`, and
[MOTIONrelax tablet](https://play.google.com/store/apps/details?id=com.logicdata.app.android.pad.bed)
1.0.4 (5), `com.logicdata.app.android.pad.bed`.

**Status:** Not yet tested

Behaves as the [LOGICDATA app family](#logicdata-app-family), except as below.

#### Setup

- P2 is the dedicated middle layout, so setup asks no layout for it; the
  remaining layouts use P1.
- The standard family supports two motors; three motors with neck, lumbar, height
  or split-upper controls; four motors; and split-series controls. Standard
  layouts have independent massage and under-bed light settings. The middle-motor
  family provides back, legs, flat, two memory slots and lighting.
- For Vienna and Toronto select **Back and legs (2 motors)**. Enable massage
  for Vienna and leave it off for Toronto. For Middle Rail choose P2.
- If Vienna shows separate left and right massage controls but only back and
  leg movement, choose **Vienna with left and right massage (2 motors)** and
  enable massage. This can happen after restoring a split setup. Use **Split
  series** only if your bed also has a separate right back motor.
- If the bed's family reply contradicts the configured family, controls other
  than release are refused until the bed is reconfigured. The disabled-by-default
  `logicdata_app_family_match` sensor shows the result.
- When a T1 or T3 transport is present, HA sends the startup queries after
  subscribing. T2 can be used through a known address, but its standalone route
  has no startup query burst in either app. On T3 the name characteristic is
  subscribed too. The phone writes the clock during startup; the tablet has no
  clock writer.

#### Controls

| Action | Sequence |
|--------|----------|
| Presets and memory recall | One frame, then the touch release |
| Memory save | The save frame at the memory-save offsets |
| Reset saved positions (phone only) | One reset frame after confirmation, with no movement or release |
| Light toggle | Toggle, then the light releases |
| Massage mode | Phone: two releases. Tablet: none |
| Held flat or memory (P2) | `adjustable_bed.logicdata_hold_preset`: refresh, then the touch release |

- P1 exposes Flat, Zero-G and Anti-Snore; P2 only Flat. Both families have two
  memory slots. Massage is P1 only.
- For the middle family, `adjustable_bed.logicdata_hold_preset` holds flat,
  memory 1 or memory 2 for a chosen duration and releases on completion or
  cancellation. Ordinary one-shot preset buttons remain available.
- **Reset saved positions** is available on the phone profile for Vienna,
  Toronto and Middle Rail while the bed is connected. It is disabled by
  default. Enable it on the device page only to restore all preset memories.
  Connect to the bed, then confirm on the card or
  use [`adjustable_bed.press_confirmed`](../SERVICES.md#press_confirmed).
  The app describes a double click and a separate reference movement by
  selecting Back or Legs and holding Down. Home Assistant never starts that
  movement after a reset. The app does not wait for a reset response.

> [!NOTE]
> A P2 flat tap is followed by the short release, as a held flat is, so movement
> always ends with cleanup.

#### Timing

See the [LOGICDATA tables](#logicdata-app-family) for every interval and offset.

#### Notifications

| Prefix | Minimum length | Meaning |
|--------|----------------|---------|
| `F2 F2 11` | 5 bytes | Packet family (see [Responses](#responses)) |
| `F2 F2 0F` | 7 bytes | Hardware acknowledgment; no state |
| `F2 F2 50` (phone) | 6 bytes | Clock request; HA answers with the clock frame |
| `F2 F2 51` (phone) | 14 bytes | Alarm: enabled (byte 4), weekday bits (byte 6), hour, minute, wake code, back and leg levels (bytes 7–11) |
| Byte 2 `05`/`06`, any header | 9 bytes | Light and massage status |

MOTIONrelax drops a clock request that arrives while an earlier request is still
being answered. The tablet decodes neither clock nor alarm replies.

#### Services

- The phone profile synchronizes the clock and supports weekly native alarm
  configuration through `adjustable_bed.set_alarm` when the standard
  family is selected: weekdays, time, a supported preset (wake codes flat `0`,
  anti-snore `1`, zero-g `2`, memory 1 `3`, memory 2 `4`) and back/leg massage
  levels. The alarm state is exposed as the `logicdata_app_alarm` sensor. The
  tablet profile has no clock or alarm BLE implementation.
- `adjustable_bed.rename` changes the Bluetooth device name when the chosen
  transport provides a name characteristic (T1 bare, T3 wrapped). This is
  separate from the Home Assistant friendly name; the older `rename`
  name still works. The controller accepts 1–255 printable ASCII characters, a
  deliberate input policy that avoids the tablet app's malformed Unicode name
  encoding.

#### Evidence

Based on MOTIONrelax phone 1.1.2 (11) and MOTIONrelax tablet 1.0.4 (5).

For a recent MOTIONrelax recall, pressing Stop sends two Back up writes
100 ms apart, followed by the ordinary short release.

### Sleep Smart Air Mattress (bed)

**App:** [Sleep Smart Air Mattress](https://play.google.com/store/apps/details?id=com.logicdata.app.mattress.bed)
1.0.0 (1), `com.logicdata.app.mattress.bed`, app profile `sleep_smart`. The app
also drives a separate air mattress pump, configured as its own
[`logicdata_air_pump` entry](logicdata-sleep-smart.md).

**Status:** Not yet tested

Behaves as the [LOGICDATA app family](#logicdata-app-family), except as below.

#### Setup

| Setting | Choices |
|---|---|
| Command family | `p1` for the Vienna and Toronto beds; `p2` for the Middle Rail bed |
| Layout | `standard_2` (standard series) or `split_series` (split series) |
| Massage | Enable when the bed has massage. The app shows its massage tab for every bed profile |
| Light | Enable for under-bed lighting |
| Transport | `auto`, `t1`, `t2` or `t3`, as for MOTIONrelax |

- The bed always uses a two-motor movement layout: back, legs and both together.
- The series only chooses the massage zones: standard has back and foot, split
  has left back and right back.
- The Middle Rail family changes only back and legs movement to the two-byte
  zero payload. Combined movement (`F1 F1 05 01 01 07 7E` / `F1 F1 06 01 01 08 7E`),
  presets, memory, light and massage keep their P1 frames.
- Only a T3 connection becomes ready in the app: both T3 subscriptions (data and
  name) must succeed. Every other data notify role the app finds is subscribed
  too. A T3 service next to a selected T1 or T2 transport also makes the bed
  ready, and startup queries then use the selected write role. T1 or T2 alone
  stays silent until a control is used. A failed name subscription leaves
  controls available without queries.

#### Controls

| Control | Behavior |
|---|---|
| Flat, Zero Gravity, Anti-Snore, Memory 1 recall | Hold-only in the app: a tap sends nothing. A button holds the preset for the motor pulse count × the hold refresh, then releases |
| `logicdata_hold_preset` | The same hold for an explicit 0.2–60 s duration |
| Memory 1 save | One `F1 F1 0A 00 0A 7E`, without a release. The app has one memory slot |
| Under-bed light | Toggle, then the light releases |
| Massage stop / mode | Massage stop only stops massage. Mode sends its fixed frame, then the two releases |
| Refresh massage state | The massage tab's parameter query (`F1 F1 00 02 08 00 0A 7E`), at the massage-query offsets |
| Factory reset | Disabled by default. One reset frame; the app warns that it deletes stored memories and that a later held DOWN performs a reference drive |
| `rename` | `01 FC 07`, byte length and UTF-8 name on the name characteristic, once |

Cancellation and failures always finish with the release frame.

#### Timing

See the [LOGICDATA tables](#logicdata-app-family). When ready, the integration
merges the app's two startup schedules: software, vibration, hardware, actuator,
light and device-status queries, with the actuator, hardware (Middle Rail:
software) and vibration pairs between them.

#### Notifications

| Notification | Meaning |
|--------------|---------|
| `F2 F2 50`, any length | Clock request; every request is answered with the current local time |
| `F2 F2 0D`, 5+ bytes | Massage mode (see [Responses](#responses)), shown by the **Massage mode** sensor; unknown for other values |
| Byte 2 `05`/`06`, 9+ bytes | Light and massage status |

No positions, firmware, model or calibration are reported.

#### Services

- Names are 1–20 characters from `0-9`, `a-z`, `A-Z`, `ä`, `ö`, `ü`, `Ä`, `Ö`,
  `Ü` and `ß`, the app's edit-field alphabet, and at most 100 UTF-8 bytes.
- T1 writes to `ff06` and T3 to `fe63`. T2 has no name characteristic of its
  own; when T3 or T1 is also present, the app keeps that name role, and so does
  the integration (T3 first).

#### Evidence

Based on Sleep Smart Air Mattress 1.0.0 (1).

## Notes

### Analysis provenance

Based on Comfort Motion 2.2.1 (`com.jiecang.app.android.jiecangbed`),
ERGOBALANCE 1.0.8 (`com.jiecang.dreamask.app.android.bed`), Dream Motion 1.0.5 and 1.0.8
(`com.jiecang.dreamotion.app.android.bed`), Dream Motion HD 1.0.4
(`com.dreamhd.jiecang.android.pad.bed`), MOTIONrelax 1.0.6 and 1.0.4
(`com.logicdata.app.android.bed`, `com.logicdata.app.android.pad.bed`) and
Sleep Smart 1.0.0 (`com.logicdata.app.mattress.bed`).

### Dreamotion Smart

**App:** [Dreamotion Smart](https://play.google.com/store/apps/details?id=com.sendinfo.dreammotionpro) 1.1.8 (8), `com.sendinfo.dreammotionpro`

**Status:** Not yet tested

#### Setup

Choose **Dreamotion Smart (DreamMotion Pro app)** explicitly. The app's raw
advertisement filter includes `JESP_`, `60FE` and a network-state byte. Neither
name nor service alone identifies this app, so automatic app detection is absent.
No account, Wi-Fi provisioning, PIN or network setup is needed for local control.
The four controls are neck (`head`), upper body (`back`), lumbar and foot (`legs`).

For two Bluetooth addresses, configure each receiver and combine them with Home
Assistant's paired-bed setup. Both sides receive the same frames for combined
commands. Each side keeps its own reported settings. There is no side byte or
single-address left/right control. Both target receivers must pass native command
admission; failed writes invalidate that receiver's session. Combined commands
require concurrent ready links; sequential single-slot operation is not supported
for this profile.

#### Controls

Four motors, flat, zero gravity, anti-snore, yoga and two programmable position
memories are available. Massage exposes notification-backed back/foot intensity,
pattern and timer, cycle buttons, a 10/20/30-minute timer select, and inherent or
acoustic vibration mode. Zone/pattern adjustment requires inherent mode.
Reselecting the active timer duration toggles it off. There is no unconditional
Off option. **Acoustic massage volume** (0 to 10) sets the sound level of the
acoustic massage, as the massage page's sound buttons do, and shows the level the
bed reports.

The Relax page's white noise is available too. **White noise** plays or stops
the current sound at the reported volume. **White noise sound** picks one of the
bed's stored sounds (campfire, frogs, rain, running water, waves or the custom
sound), sends it with the current volume and timer, then plays it 300 ms later.
The custom sound is refused until the bed reports a file in its custom slot.
**White noise volume** (0 to 10) keeps the sound and timer. **White noise timer**
shows the timer the bed reports (minutes, all night or keep playing). These
controls wait for the bed's white noise report on the current connection.

One RGB light edits either timed settings or a selected saved entry. Choose the
light settings page, then use the light's color/brightness controls. The three
entries are saved presets, not physical zones. Choose a saved entry to save the
three entries together and preview that selection. The timed-light duration is
local until **Save light settings** or **Preview light settings** is pressed on
the timed page. Unsaved duration edits survive Bluetooth disconnects; a fresh
receiver report supplies the color without replacing that local duration.
Save leaves power unchanged; Preview enables the timed light or previews the
selected saved entry. **Human detection** controls the bed's sensor switch.
Refresh settings if a receiver has not reported the fields needed for an edit.

<!-- generated:dreamotion-smart -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID |
|---|---|
| Service | 6e40fe60-b5a3-f393-e0a9-e50e24dcca9e |
| Write | 6e40fe61-b5a3-f393-e0a9-e50e24dcca9e |
| Notify | 6e40fe62-b5a3-f393-e0a9-e50e24dcca9e |

| Control / example | Bytes (hex) |
|---|---|
| head up | `F1 F1 19 02 00 00 1B 7E` |
| head down | `F1 F1 1A 02 00 00 1C 7E` |
| back up | `F1 F1 01 02 00 00 03 7E` |
| back down | `F1 F1 02 02 00 00 04 7E` |
| lumbar up | `F1 F1 1B 02 00 00 1D 7E` |
| lumbar down | `F1 F1 1C 02 00 00 1E 7E` |
| legs up | `F1 F1 03 02 00 00 05 7E` |
| legs down | `F1 F1 04 02 00 00 06 7E` |
| zero_g | `F1 F1 07 02 00 00 09 7E` |
| flat | `F1 F1 08 02 00 00 0A 7E` |
| anti_snore | `F1 F1 09 02 00 00 0B 7E` |
| yoga | `F1 F1 28 02 00 00 2A 7E` |
| Memory 1 recall | `F1 F1 0B 02 00 00 0D 7E` |
| Memory 1 save | `F1 F1 0A 02 00 00 0C 7E` |
| Memory 2 recall | `F1 F1 0D 02 00 00 0F 7E` |
| Memory 2 save | `F1 F1 0C 02 00 00 0E 7E` |
| Release | `F1 F1 4E 02 00 00 50 7E` |
| Human detection off | `F1 F1 40 02 A1 00 E3 7E` |
| Human detection on | `F1 F1 40 02 A1 01 E4 7E` |
| Light off | `F1 F1 43 02 A1 00 E6 7E` |
| Light on | `F1 F1 43 02 A1 01 E7 7E` |
| Inherent vibration mode | `F1 F1 80 02 A1 32 55 7E` |
| Acoustic vibration mode | `F1 F1 80 02 A1 00 23 7E` |
| Acoustic massage volume 5 | `F1 F1 82 02 A1 05 2A 7E` |
| White noise play (resume) at volume 5 | `F1 F1 86 03 A1 A1 05 D0 7E` |
| White noise stop at volume 5 | `F1 F1 86 03 A1 00 05 2F 7E` |
| White noise rain at volume 5 | `F1 F1 86 03 A1 03 05 32 7E` |
| White noise settings (rain, volume 5, 30 min) | `F1 F1 87 05 A1 03 05 00 1E 53 7E` |
| Massage record (back=1, foot=2, pattern=1, timer=30 min) | `F1 F1 81 05 A1 01 02 01 03 2E 7E` |
| Timed RGB (100%, red, 300 s) | `F1 F1 45 07 A1 64 FF 00 00 01 2C 7D 7E` |
| Saved RGB entries (red/green/blue) | `F1 F1 44 0D A1 64 FF 00 00 32 00 FF 00 19 00 00 FF 9E 7E` |
| Preview entry (red) | `F1 F1 4C 05 A1 64 FF 00 00 55 7E` |
| Query 00 | `F1 F1 00 02 00 00 02 7E` |
| Query 43 | `F1 F1 43 02 A2 00 E7 7E` |
| Query 40 | `F1 F1 40 02 A2 00 E4 7E` |
| Query 80 | `F1 F1 80 02 A2 00 24 7E` |
| Query 81 | `F1 F1 81 05 A2 00 00 00 00 28 7E` |
| Query 82 | `F1 F1 82 02 A2 00 26 7E` |
| Query 45 | `F1 F1 45 07 A2 00 00 00 00 00 00 EE 7E` |
| Query 44 | `F1 F1 44 0D A2 00 00 00 00 00 00 00 00 00 00 00 00 F3 7E` |
| Query 87 | `F1 F1 87 05 A2 00 00 00 00 2E 7E` |
| Query 86 | `F1 F1 86 03 A2 00 00 2B 7E` |
| Query 58 | `F1 F1 58 01 A2 FB 7E` |

| Action | Timing |
|---|---|
| Movement refresh | 300 ms |
| Movement release | 300 ms after refresh ends |
| Presets and memory | One write, no release |
| Main queries | 43 at 300 ms, 40 at 600 ms, 80 at 900 ms, 81 at 1200 ms, 82 at 1500 ms |
| Android massage page queries | 80 at 0 ms, 81 at 250 ms, 82 at 500 ms |
| Light durations (seconds) | 0, 60, 120, 180, 240, 300, 600, 900, 1200, 1500, 1800 |
| White noise sound to play | 300 ms |
| White noise sounds | campfire 01, frogs 02, rain 03, running_water 04, waves 05, custom A0 |
<!-- /generated -->

Record payloads start with `A1` for settings and `A2` for queries. `81` carries
back, foot, pattern and timer index; `82` carries the acoustic massage volume.
`87` carries the white noise sound, volume and a big-endian timer (`FE FE` all
night, `FF FF` keep playing, otherwise minutes); `86` carries the sound to play,
`A1` to resume or `00` to stop, then the volume. `58` reports whether the custom
sound slot holds a file (`00` empty). `45` carries brightness, red, green, blue and
a big-endian duration; `44` carries three brightness/R/G/B entries; `4C` previews
one entry. Brightness is percent. Timer indices 0/1/2/3 mean off/10/20/30 minutes.

#### Timing

The generated table lists movement and query schedules. Normal light preview
waits 300 ms after saving; the app's touch-end path waits 200 ms. Native light
edits use the normal preview. Inherent mode writes the selector, waits 300 ms,
then sends zero zone levels with the latest reported pattern and duration.
Acoustic mode waits 500 ms and sends no second frame.

The Android Main query train is conditional on its callback owner and only
addresses the first selected receiver. Home Assistant subscribes and queries
all supported state on each receiver's own connection, including both light
records, the acoustic volume and the white noise state. Native cancellation sends release even where
the Android screen lacks a cancel/lifecycle handler. An explicit Stop within
45 seconds of a recall sends two Back up writes 300 ms apart before the long
release. Other stops send the release immediately.
Writes are serialized by Home Assistant and have no app-protocol retry.
Actual GATT properties choose write-with-response when available, otherwise
write-without-response. Ambiguous matching roles are rejected.

#### Notifications

The app dispatches individual `F2 F2` callbacks by opcode and fixed offset 5.
`40` and `43` report sensor/light power, `80` vibration mode, `81` the four
massage fields, `82` the acoustic massage volume, `86` whether white noise plays,
`87` its sound, volume and timer, `58` whether a custom sound is stored, `45` six
timed-color fields and `44` twelve saved-color fields.
Replies need no valid trailer/checksum. Short callbacks are ignored safely;
there is no inferred fragmented/coalesced stream protocol. No position or
angle feedback is available. Old-session callbacks and delayed writes are
rejected after disconnect. HA refreshes RGB readback whenever a complete record
arrives, independent of Android page-initialization flags.

#### Services

Standard movement, memory and paired-side actions apply. There is no direct BLE
alarm action: this app stores its alarm and automatic anti-snore schedule through
HTTP. The local anti-snore position preset is available separately. The app also
changes the white noise timer and its bedtime and wake-up sounds through HTTP, so
those are not offered; uploading a custom sound is not offered either.

#### Evidence

Based on Dreamotion Smart 1.1.8. Hardware behavior remains unverified.

### Progressive Sleep A80

**App:** [Progressive Sleep](https://play.google.com/store/apps/details?id=progressive.app) 1.4.8 (148), `progressive.app`

**Status:** Not yet tested

#### Setup

Choose **Progressive Sleep app** and select Drift Classic, Drift Pro or
Drift Elite. Both Jiecang service UUIDs are shared with other apps. The first
matching service in GATT discovery order supplies both characteristics.

| Service | Write | Notifications |
| --- | --- | --- |
| FE60 | FE61 | FE62 |
| FF12 | FF01 | FF02 |

These are Bluetooth-base UUIDs. Home Assistant selects the write mode from the
characteristic properties and requests a response when both modes are present.

#### Controls

Classic and Pro expose back and legs. Elite adds neck. All three expose flat,
zero gravity, anti-snore and two programmable memory positions. Saving a memory
position requires confirmation. Pro and Elite add an under-bed light, massage stop,
mode cycle, and three active massage intensities per zone.

<!-- generated:progressive-sleep-a80 -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control / example | Bytes (hex) |
|---|---|
| back up | `F1 F1 01 02 00 00 03 7E` |
| back down | `F1 F1 02 02 00 00 04 7E` |
| legs up | `F1 F1 03 02 00 00 05 7E` |
| legs down | `F1 F1 04 02 00 00 06 7E` |
| head up | `F1 F1 19 02 00 00 1B 7E` |
| head down | `F1 F1 1A 02 00 00 1C 7E` |
| Flat | `F1 F1 08 02 00 00 0A 7E` |
| Zero gravity | `F1 F1 07 02 00 00 09 7E` |
| Anti-snore | `F1 F1 09 02 00 00 0B 7E` |
| Memory 1 save | `F1 F1 0A 02 00 00 0C 7E` |
| Memory 1 recall | `F1 F1 0B 02 00 00 0D 7E` |
| Memory 2 save | `F1 F1 0C 02 00 00 0E 7E` |
| Memory 2 recall | `F1 F1 0D 02 00 00 0F 7E` |
| Movement STOP | `F1 F1 27 02 00 00 29 7E` |
| Memory recall release | `F1 F1 4E 02 00 00 50 7E` |
| Toggle under-bed light | `F1 F1 0F 02 00 00 11 7E` |
| Massage stop | `F1 F1 11 02 00 00 13 7E` |
| Cycle massage mode | `F1 F1 16 02 00 00 18 7E` |
| Back massage level 1 | `F1 F1 12 02 00 02 16 7E` |
| Back massage level 2 | `F1 F1 12 02 00 03 17 7E` |
| Back massage level 3 | `F1 F1 12 02 00 04 18 7E` |
| Leg massage level 1 | `F1 F1 14 02 00 02 18 7E` |
| Leg massage level 2 | `F1 F1 14 02 00 03 19 7E` |
| Leg massage level 3 | `F1 F1 14 02 00 04 1A 7E` |
| Lamp and motor status | `F1 F1 00 02 01 00 03 7E` |
| Massage status | `F1 F1 00 02 08 00 0A 7E` |
| Clock sync on Sunday | `F1 F1 50 07 38 0C 06 07 07 08 09 C0 7E` |
| Alarm 1, Monday/Wednesday/Sunday at 07:30, zero gravity, massage and light | `F1 F1 51 0A 01 01 01 45 07 1E 02 03 02 01 D0 7E` |
| Alarm 1, once at 07:30, zero gravity, massage and light | `F1 F1 51 0A 01 01 00 00 07 1E 02 02 02 01 89 7E` |
| Clear alarm 5 | `F1 F1 51 0A 05 00 00 00 00 00 00 00 00 00 60 7E` |
<!-- /generated -->

#### Timing

Held movement refreshes every 200 ms and releases with opcode `0x27`. A
pressed Stop within 45 seconds of recall sends two Back up writes 200 ms apart
before the same release. Memory recall waits 200 ms, then sends the recall
and its release in order. The other presets send a single frame. Home Assistant
sends one write per tap while native duplicate-write acceptance remains unverified.

#### Notifications

The controller subscribes to the selected characteristic on each connection.
After 600 ms it requests lamp and motor status, plus massage status on Pro and
Elite. The light entity uses the reported state for on and off, then requests
fresh status 600 ms after a toggle. Motor tokens remain diagnostic pending
confirmation of their units and axis mapping.

#### Services

The shared [`sync_clock`](../SERVICES.md#sync_clock) action sends local time with
weekdays numbered Monday 1 through Sunday 7. On Pro and Elite, use
[`set_alarm`](../SERVICES.md#set_alarm) with an explicit slot from 1 to 5.
Choose weekdays for a repeating alarm or leave them empty for a one-time alarm.
Wake positions are `flat`, `anti_snore`, `zero_g`, `memory_1` and `memory_2`.
Head and foot massage levels from 0 to 3 and `light: true` are optional.
The controller sets the clock and waits one second before writing the alarm.
To clear a slot, send `enabled: false` and its slot number. Include the time
and settings to write a disabled record with those values.

The alarm uses opcode `51` and a ten-byte payload containing the slot, enable
flag, repeat flag, weekday mask (Monday bit 0 through Sunday bit 6), hour,
minute, preset, back strength, leg strength and lamp flag. A one-time alarm uses
zero for both the repeat flag and the weekday mask.

#### Evidence

Progressive Sleep 1.4.8 outbound examples match the shared Jiecang encoder.
The Android bridge attempts notification registration and a CCCD write, and its
JavaScript callback does not establish CCCD completion. The app's cached reconnect
restores the route without reissuing subscriptions or queries. The Android
first-alarm form can append its previous alarm type as an eleventh byte when
reused. Receiver handling of that extra byte, one-time firing and automatic
disarm, alarm persistence, Bluetooth write acceptance and notification delivery
remain unverified on both routes.

### Beyosa

**App:** Beyosa 1.0.0 (1), `com.beyosa.bed`

**Status:** Not yet tested

#### Setup

Under **Jiecang**, select **Beyosa app**. Use the receiver address and motor
layout shown in the stock app. Select the receiver service shown for that
address in a Bluetooth scanner, then close both apps before the connection
check. Select massage and under-bed light if fitted. Use **Reconfigure** to
change these choices. A split layout uses one receiver in a standalone entry.
An existing entry keeps its two-motor layout until changed.

Setup, Reconfigure and each control session verify the selected address and
the selected service's command, data and name roles. If both FF12 and FE60
have complete roles, Home Assistant listens on both data channels and writes
to the last service in discovery order. When an ESPHome proxy can reuse a
cached GATT table, Home Assistant clears the proxy's cache and reconnects
through the same proxy before using its services.

#### Controls

Motor controls follow the selected layout. Top split has independent left and
right backs and a shared leg section. Four-motor split adds independent left
and right legs. Flat is always available. Receiver features determine whether
Zero gravity, Anti-snore, TV, Yoga and up to three memory positions appear.
Saving memory requires confirmation. On compatible beds, massage supports
per-zone intensity, mode cycling and Stop. RGB lighting supports color,
brightness, a timer and the automatic light setting when reported by the bed.

<!-- generated:beyosa -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Service | Command | Notifications | Name role |
|---|---|---|---|
| `0000ff12-0000-1000-8000-00805f9b34fb` | `0000ff01-0000-1000-8000-00805f9b34fb` | `0000ff02-0000-1000-8000-00805f9b34fb` | `0000ff06-0000-1000-8000-00805f9b34fb` |
| `0000fe60-0000-1000-8000-00805f9b34fb` | `0000fe61-0000-1000-8000-00805f9b34fb` | `0000fe62-0000-1000-8000-00805f9b34fb` | `0000fe63-0000-1000-8000-00805f9b34fb` |

| Layout | Motor controls |
|---|---|
| standard_2 | back, legs, both |
| standard_3_neck | back, legs, head |
| standard_3_lumbar | back, legs, lumbar |
| standard_3_hi_low | back, legs, bed_height |
| standard_3_split_upper | back, legs, right_back, both_backs |
| standard_4_legacy | head, back, lumbar, legs |
| standard_4_bilateral | back, both_backs, right_back, legs, both_legs, right_legs |
| split_series | back, legs, right_back, both_backs |

| Control | Standard bytes (hex) | Four-motor split bytes (hex) |
|---|---|---|
| Back up | `F1 F1 01 01 01 03 7E` | `F1 F1 01 02 00 00 03 7E` |
| Back down | `F1 F1 02 01 01 04 7E` | `F1 F1 02 02 00 00 04 7E` |
| Legs up | `F1 F1 03 01 01 05 7E` | `F1 F1 03 02 00 00 05 7E` |
| Legs down | `F1 F1 04 01 01 06 7E` | `F1 F1 04 02 00 00 06 7E` |
| Both up | `F1 F1 05 01 01 07 7E` | — |
| Both down | `F1 F1 06 01 01 08 7E` | — |
| Head up | `F1 F1 19 01 01 1B 7E` | — |
| Head down | `F1 F1 1A 01 01 1C 7E` | — |
| Lumbar up | `F1 F1 1B 01 01 1D 7E` | — |
| Lumbar down | `F1 F1 1C 01 01 1E 7E` | — |
| Right back up | `F1 F1 20 01 01 22 7E` | `F1 F1 20 02 00 00 22 7E` |
| Right back down | `F1 F1 21 01 01 23 7E` | `F1 F1 21 02 00 00 23 7E` |
| Both backs up | `F1 F1 23 01 01 25 7E` | `F1 F1 23 02 00 00 25 7E` |
| Both backs down | `F1 F1 24 01 01 26 7E` | `F1 F1 24 02 00 00 26 7E` |
| Both legs up | — | `F1 F1 2C 02 00 00 2E 7E` |
| Both legs down | — | `F1 F1 2D 02 00 00 2F 7E` |
| Right legs up | — | `F1 F1 2A 02 00 00 2C 7E` |
| Right legs down | — | `F1 F1 2B 02 00 00 2D 7E` |
| Flat | `F1 F1 08 01 01 0A 7E` | `F1 F1 08 02 00 00 0A 7E` |
| Zero gravity | `F1 F1 07 01 01 09 7E` | `F1 F1 07 02 00 00 09 7E` |
| Anti-snore | `F1 F1 09 01 01 0B 7E` | `F1 F1 09 02 00 00 0B 7E` |
| TV | `F1 F1 18 02 00 00 1A 7E` | `F1 F1 18 02 00 00 1A 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` | `F1 F1 28 02 00 00 2A 7E` |
| Release | `F1 F1 4E 02 00 00 50 7E` | `F1 F1 4E 02 00 00 50 7E` |
| Toggle under-bed light relay | `F1 F1 0F 02 00 00 11 7E` | `F1 F1 0F 02 00 00 11 7E` |
| First relay release | `F1 F1 4E 00 4E 7E` | `F1 F1 4E 00 4E 7E` |

| Memory position | Recall | Save |
|---|---|---|
| 1 | `F1 F1 0B 02 00 00 0D 7E` | `F1 F1 0A 02 00 00 0C 7E` |
| 2 | `F1 F1 0D 02 00 00 0F 7E` | `F1 F1 0C 02 00 00 0E 7E` |
| 3 | `F1 F1 35 02 00 00 37 7E` | `F1 F1 34 02 00 00 36 7E` |
<!-- /generated -->

#### Timing

Release offsets for a direction hold start when the hold ends. STOP or lease
expiry ends the refresh stream and releases only on the original connection.
A normal preset tap sends release after 800 ms. If interrupted, it uses
the direction release schedule on the original connection.

#### Notifications

Home Assistant subscribes to the receiver's main notification characteristic
and sends the app's startup queries. These request software, hardware, light,
massage and alarm information. Their callbacks provide capability and
accessory state. Clock and wake-alarm commands require the corresponding
receiver notifications. A writable name characteristic supports changing the
advertised Bluetooth name using 1 to 20 letters or digits. Writes use the
acknowledged mode when the characteristic offers it. The app's effective ATT
write mode and the format of any measured motor position remain unknown.

RGB-capable standard receivers support direct power, color, brightness and
timer settings. Four-motor split and legacy relay lighting offers a **Toggle
under-bed light** button. It sends the relay command and both releases 80 ms
later. The button does not estimate whether the light is on.

#### Evidence

Based on Beyosa 1.0.0 (1). Receiver identity and physical movement remain
unverified on hardware.

### Duroflex Wave

**App:** Duroflex Wave 1.0.2 (3), `com.droflex.app.android.bed`

**Status:** Not yet tested

#### Setup

Choose **Duroflex Wave app** and select the same motor layout, massage and
under-bed light options as in the app for that Bluetooth address. Setup and
Reconfigure verify the receiver's GATT roles without moving the bed. The
service UUIDs are shared with other apps, so discovery leaves the Duroflex
Wave choice to you. A split layout uses one receiver with shared legs.

| Receiver | Service | Command | Data | Name |
| --- | --- | --- | --- | --- |
| Lierda G1 | FF12 | FF01 | FF02 | FF06 |
| Lierda G3 | FE60 | FE61 | FE62 | FE63 |
| Peilin (with Lierda) | 88121427-11e2-52a2-4615-ff00dec16800 | 88121427-11e2-52a2-4615-ff00dec16801 | 88121427-11e2-52a2-4615-ff00dec16801 | |

The selected receiver needs a complete Lierda service. With more than one
supported service, Home Assistant listens on their data channels and writes to
the last one in discovery order, which can be Peilin. ESPHome proxy
connections require a successful device GATT cache clear and fresh discovery
through the same proxy.
The actual write characteristic determines the ATT write mode.

#### Controls

The selected layout determines which sections can move. On a split layout,
left and right backs move independently and share a leg section. Both split
layouts also offer the app's common head control. Its physical movement
remains unverified. Flat, Zero gravity, Anti-snore and memory positions 1 and
2 (A and B in the app) are
fixed recall controls. Saving either position requires confirmation. For
automations, pass `confirmed: true` to `adjustable_bed.save_preset`.

On beds with massage, set back and leg intensities, or left and right back
intensities on a split bed. The bed also has massage mode and Stop controls.
Under-bed lighting offers a toggle. When the receiver reports the light state,
Home Assistant can send an on or off action by comparing the requested state
with that report. A clock request enables clock sync and an alarm notification
enables the shared wake-alarm action.

A tap sends one movement frame. A held gesture refreshes it every 100 ms. A
normal end of an active hold may send one final movement frame while the lease
is still valid. Movement and recall use the short release after 100 ms on the
same connection. Within 45 seconds of recall, a pressed Stop sends two Back
up writes 100 ms apart, then the short release. Each save sends three matching
frames, 30 ms apart.

<!-- generated:duroflex-wave -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Motor controls |
|---|---|
| Back and legs (2 motors) | back, legs |
| Back, legs and neck | back, legs, head |
| Back, legs and lumbar | back, legs, lumbar |
| Back, legs and height | back, legs, bed_height |
| Split upper (3 motors) | back, legs, right_back, both_backs |
| Back, legs, neck and lumbar (4 motors) | head, back, lumbar, legs |
| Split series (shared legs) | back, legs, right_back, both_backs |

| Control | Bytes (hex) |
|---|---|
| Back up | `F1 F1 01 01 01 03 7E` |
| Back down | `F1 F1 02 01 01 04 7E` |
| Legs up | `F1 F1 03 01 01 05 7E` |
| Legs down | `F1 F1 04 01 01 06 7E` |
| Head up | `F1 F1 19 01 01 1B 7E` |
| Head down | `F1 F1 1A 01 01 1C 7E` |
| Lumbar up | `F1 F1 1B 01 01 1D 7E` |
| Lumbar down | `F1 F1 1C 01 01 1E 7E` |
| Bed height up | `F1 F1 19 01 01 1B 7E` |
| Bed height down | `F1 F1 1A 01 01 1C 7E` |
| Right back up | `F1 F1 20 01 01 22 7E` |
| Right back down | `F1 F1 21 01 01 23 7E` |
| Both backs up | `F1 F1 23 01 01 25 7E` |
| Both backs down | `F1 F1 24 01 01 26 7E` |
| Flat | `F1 F1 08 01 01 0A 7E` |
| Zero gravity | `F1 F1 07 01 01 09 7E` |
| Anti-snore | `F1 F1 09 01 01 0B 7E` |
| Memory 1 recall | `F1 F1 0B 01 01 0D 7E` |
| Memory 1 save | `F1 F1 0A 01 01 0C 7E` |
| Memory 2 recall | `F1 F1 0D 01 01 0F 7E` |
| Memory 2 save | `F1 F1 0C 01 01 0E 7E` |
| Release / STOP | `F1 F1 4E 00 4E 7E` |
| Toggle under-bed light | `F1 F1 0F 00 0F 7E` |
| Cycle massage mode | `F1 F1 16 01 0A 21 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` |
| Startup query at 1000/1100 ms | `F1 F1 00 01 50 51 7E` |
| Startup query at 1200/1300 ms | `F1 F1 00 01 40 41 7E` |
| Startup query at 1400/1500 ms | `F1 F1 00 01 08 09 7E` |
| Startup query at 1600/1700 ms | `F1 F1 00 01 10 11 7E` |

| Massage intensity | Back / left back | Legs | Right back |
|---|---|---|---|
| 0 | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 22 02 08 00 2C 7E` |
| 1 | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 22 02 08 02 2E 7E` |
| 2 | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 22 02 08 03 2F 7E` |
| 3 | `F1 F1 12 02 08 04 20 7E` | `F1 F1 14 02 08 04 22 7E` | `F1 F1 22 02 08 04 30 7E` |
<!-- /generated -->

#### Feedback

Every runtime connection must subscribe to its data characteristic and receive
a current-session layout notification before controls are available. Startup
sends four pairs of queries, from 1,000 to 1,700 ms after data subscription. G3
also starts its name subscription at 3,000 ms. Home Assistant decodes the
reported light state and two massage intensities. The receiver's alarm
settings are available in diagnostics when it sends a complete reply.

#### Evidence

Based on Duroflex Wave 1.0.2 (3), with synthetic callback and gesture tests.
Peilin requires a Lierda service to start the session. Hardware verification of
receiver routing, STOP behavior, accessory reporting and memory persistence
remains open.


### NeomotionF

**App:** NeomotionF 1.0.1 (3), `com.neomotion.app.android`

**Status:** Not yet tested

#### Setup

Choose **NeomotionF app**, select your bed's Bluetooth address, and choose the
layout shown in the app. Enable **Massage controls** and **Under-bed light** if
your bed has them. FF12 and FE60 are shared with other apps, so Home Assistant
leaves the app selection to you. Use **Split upper (3 motors)** for the ordinary
legacy split series. Choose **Legacy split with divided four-motor settings**
only if the app uses its original split screen with the saved divided
four-motor configuration.

| Receiver | Service | Commands | Notifications | Name |
| --- | --- | --- | --- | --- |
| Lierda G1 | FF12 | FF01 | FF02 | FF06 |
| Lierda G3 | FE60 | FE61 | FE62 | FE63 |
| Shared 8812 endpoint | `88121427-11e2-52a2-4615-ff00dec16800` | `88121427-11e2-52a2-4615-ff00dec16801` | Same endpoint | |

Setup and Reconfigure require a complete set of roles within one service.
If complete services with different UUIDs are available, open **Advanced**
and select the **Bluetooth transport** the app uses. When the selected UUID
appears in multiple complete services, Home Assistant uses the last complete
copy in discovery order. Command, notification and name operations stay on
that copy. The integration ignores unrelated services and incomplete copies. For an 8812-only receiver, enter the Bluetooth address
manually. Its endpoint sends the layout notification before motion becomes
available. Writes follow the characteristic's Android default mode.

#### Controls

The physical layout determines the movement controls. On a split or divided
bed both sides are part of one controller. Flat, Zero gravity, Anti-snore and
two memory positions are available. Yoga appears when the receiver advertises
it in its capability reply. Hold the preset or memory button in the dashboard
to keep sending it at the app's cadence. Saving either memory position
requires confirmation.

Massage, when configured, exposes off plus three intensity levels for each
available zone, a mode-cycle button and Stop massage. The legacy split layout with
divided settings retains the shared-leg split movement controls and uses
divided presets. Its massage page has separate left/right back and divided
left/right intensity controls. Both groups read the same two feedback bytes.

Plain under-bed light power requests use the app's RGB, legacy toggle and
release sequence. The app starts with white at brightness 100 and no timeout
before the bed reports its settings. On a non-divided layout, the same light
entity gains color and brightness when the capability or automatic-light
report arrives. Explicit color and brightness requests use the picker
packets.

#### Timing

Movement taps send one command and both scheduled release attempts.
Held movement refreshes until the gesture ends. Preset and memory recall use
a separate cadence and release immediately when the hold ends.
Within 45 seconds of recall, a pressed Stop sends two Back up writes 100 ms
apart, then the ordinary pair of long releases. A dashboard button press runs a bounded preset hold. A confirmed memory save
sends three frames with no release.

The under-bed toggle sends RGB first, then the legacy toggle at 150 ms and
both release formats 80 ms after the legacy toggle. The color picker uses RGB
alone. Divided-layout intensity writes and massage mode changes use the
extended release at 500 ms and 1,000 ms respectively.

<!-- generated:neomotion -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Axes |
|---|---|
| Two motors | back, legs, both |
| Three motors with neck | back, legs, head |
| Three motors with lumbar | back, legs, lumbar |
| Three motors with height | back, legs, bed height |
| Three motors with split back | back, legs, right back, both backs |
| Standard four motors | head, back, lumbar, legs |
| Divided four motors | back, both backs, right back, legs, both legs, right legs |
| Legacy split with divided four-motor settings | back, legs, right back, both backs |

| Control / example | Bytes (hex) |
|---|---|
| Back up | `F1 F1 01 01 01 03 7E` |
| Back down | `F1 F1 02 01 01 04 7E` |
| Legs up | `F1 F1 03 01 01 05 7E` |
| Legs down | `F1 F1 04 01 01 06 7E` |
| Both up | `F1 F1 05 01 01 07 7E` |
| Both down | `F1 F1 06 01 01 08 7E` |
| Head up | `F1 F1 19 01 01 1B 7E` |
| Head down | `F1 F1 1A 01 01 1C 7E` |
| Lumbar up | `F1 F1 1B 01 01 1D 7E` |
| Lumbar down | `F1 F1 1C 01 01 1E 7E` |
| Bed height up | `F1 F1 19 01 01 1B 7E` |
| Bed height down | `F1 F1 1A 01 01 1C 7E` |
| Right back up | `F1 F1 20 01 01 22 7E` |
| Right back down | `F1 F1 21 01 01 23 7E` |
| Both backs up | `F1 F1 23 01 01 25 7E` |
| Both backs down | `F1 F1 24 01 01 26 7E` |
| Flat | `F1 F1 08 01 01 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` |
| Divided: Back up | `F1 F1 01 02 00 00 03 7E` |
| Divided: Back down | `F1 F1 02 02 00 00 04 7E` |
| Divided: Both backs up | `F1 F1 23 02 00 00 25 7E` |
| Divided: Both backs down | `F1 F1 24 02 00 00 26 7E` |
| Divided: Right back up | `F1 F1 20 02 00 00 22 7E` |
| Divided: Right back down | `F1 F1 21 02 00 00 23 7E` |
| Divided: Legs up | `F1 F1 03 02 00 00 05 7E` |
| Divided: Legs down | `F1 F1 04 02 00 00 06 7E` |
| Divided: Both legs up | `F1 F1 2C 02 00 00 2E 7E` |
| Divided: Both legs down | `F1 F1 2D 02 00 00 2F 7E` |
| Divided: Right legs up | `F1 F1 2A 02 00 00 2C 7E` |
| Divided: Right legs down | `F1 F1 2B 02 00 00 2D 7E` |
| Divided: Flat | `F1 F1 08 02 00 00 0A 7E` |
| Divided: Zero g | `F1 F1 07 02 00 00 09 7E` |
| Divided: Anti snore | `F1 F1 09 02 00 00 0B 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` |
| Preset and movement release | `F1 F1 4E 02 00 00 50 7E` |
| Light fallback | `F1 F1 0F 02 00 00 11 7E` |
| Short light release | `F1 F1 4E 00 4E 7E` |
| Automatic light toggle | `F1 F1 29 02 00 00 2B 7E` |
| Light power with app defaults | `F1 F1 52 07 FF FF FF 64 00 00 01 BB 7E` |
| RGB picker example | `F1 F1 52 07 33 22 11 19 01 2C 01 06 7E` |
| Clock example | `F1 F1 50 07 38 0C 01 02 07 2D 03 D5 7E` |
| Wake alarm example | `F1 F1 51 08 01 01 8A 07 1E 02 01 03 10 7E` |
| FE63 rename to Bed1 | `01 FC 07 04 42 65 64 31` |
| FF06 rename to Bed1 | `42 65 64 31` |
| Memory 1 recall | `F1 F1 0B 02 00 00 0D 7E` |
| Memory 1 save | `F1 F1 0A 02 00 00 0C 7E` |
| Memory 2 recall | `F1 F1 0D 02 00 00 0F 7E` |
| Memory 2 save | `F1 F1 0C 02 00 00 0E 7E` |
| Two motors: back massage level 0 | `F1 F1 12 02 08 00 1C 7E` |
| Two motors: back massage level 1 | `F1 F1 12 02 08 02 1E 7E` |
| Two motors: back massage level 2 | `F1 F1 12 02 08 03 1F 7E` |
| Two motors: back massage level 3 | `F1 F1 12 02 08 04 20 7E` |
| Two motors: legs massage level 0 | `F1 F1 14 02 08 00 1E 7E` |
| Two motors: legs massage level 1 | `F1 F1 14 02 08 02 20 7E` |
| Two motors: legs massage level 2 | `F1 F1 14 02 08 03 21 7E` |
| Two motors: legs massage level 3 | `F1 F1 14 02 08 04 22 7E` |
| Three motors with split back: right massage level 0 | `F1 F1 22 02 08 00 2C 7E` |
| Three motors with split back: right massage level 1 | `F1 F1 22 02 08 02 2E 7E` |
| Three motors with split back: right massage level 2 | `F1 F1 22 02 08 03 2F 7E` |
| Three motors with split back: right massage level 3 | `F1 F1 22 02 08 04 30 7E` |
| Divided four motors: back massage level 0 | `F1 F1 12 02 00 00 14 7E` |
| Divided four motors: back massage level 1 | `F1 F1 12 02 00 02 16 7E` |
| Divided four motors: back massage level 2 | `F1 F1 12 02 00 03 17 7E` |
| Divided four motors: back massage level 3 | `F1 F1 12 02 00 04 18 7E` |
| Divided four motors: right massage level 0 | `F1 F1 22 02 00 00 24 7E` |
| Divided four motors: right massage level 1 | `F1 F1 22 02 00 02 26 7E` |
| Divided four motors: right massage level 2 | `F1 F1 22 02 00 03 27 7E` |
| Divided four motors: right massage level 3 | `F1 F1 22 02 00 04 28 7E` |
| Massage stop | `F1 F1 11 01 08 1A 7E` |
| Cycle massage mode | `F1 F1 16 01 0A 21 7E` |
| Divided: Massage stop | `F1 F1 11 02 00 00 13 7E` |
| Divided: Cycle massage mode | `F1 F1 16 02 00 00 18 7E` |

| Gesture | Timing (ms) |
|---|---|
| Movement refresh | 100 |
| Movement release offsets | 50 / 150 |
| Preset and memory recall refresh | 200 |
| Confirmation-backed memory save offsets | 0 / 30 / 60 |

| First / second attempt after data subscription (ms) | Bytes (hex) |
|---|---|
| 0 / 100 | `F1 F1 00 02 40 00 42 7E` |
| 800 / 900 | `F1 F1 00 02 01 00 03 7E` |
| 1000 / 1100 | `F1 F1 00 01 50 51 7E` |
| 1200 / 1300 | `F1 F1 00 01 40 41 7E` |
| 1400 / 1500 | `F1 F1 00 01 08 09 7E` |
| 1600 / 1700 | `F1 F1 00 01 10 11 7E` |
| 1800 / 1900 | `F1 F1 00 02 40 00 42 7E` |
<!-- /generated -->

#### Notifications

Lierda sends the startup queries in the table once the data subscription
opens. G3 also subscribes to FE63 at three seconds if it supports notifications.
The shared 8812 endpoint subscribes without sending that startup burst.

A layout notification opens the controls for the selected layout. It carries
no motor identification or position data. Other reports carry capabilities,
wake alarm settings, RGB and automatic light state, or legacy light and massage
levels. A split 06 reply shares the second massage byte with the ordinary leg
field. Split layouts use it for the right zone and expose no independent leg
level. A clock request gets local time with a Sunday-zero weekday as soon as
the selected data subscription is active. Movement still waits for the layout
notification.

#### Services

- `adjustable_bed.hold_control` holds Flat, Zero gravity, Anti-snore, Memory 1,
  Memory 2 or Yoga when available.
- `adjustable_bed.save_preset` takes `confirmed: true` for either memory slot.
- `adjustable_bed.set_alarm` sets the receiver's wake time after its alarm
  support report. The alarm can repeat on selected weekdays. An alarm can
  move to a preset or memory position. Configured massage adds wake intensity.
- `adjustable_bed.sync_clock` is available after the receiver requests its clock.
- `adjustable_bed.rename` uses FF06 or FE63 on a writable name role.
  Use ASCII letters and digits. FF06 accepts 1–20 characters. FE63 accepts
  1–9 and 16–20 characters.

#### Evidence

Based on NeomotionF 1.0.1 (3). Tests compare Bluetooth commands with the app's
commands and use simulated receiver replies. Receiver behavior, physical
release, and effects after a dropped link still need hardware testing.

### Avanti Motion

**App:** Avanti Motion 1.2.9 (12), `com.avanti.motion.app.android.bed1`

**Status:** Not yet tested

#### Setup

Choose **Avanti Motion app**, select the bed's Bluetooth address and pick the
model shown in Avanti Motion. The model determines the motors, massage zones
and lighting. Use **Direct entry without a model** only when the app opens
from an address with no model selected and shows neck, back, lumbar, legs
and massage. LivPosition has two motors. If your app is **Avanti Bases**,
use its [Keeson setup](keeson.md#ore-comfort-bed-profiles).

FF12 and FE60 advertisements are shared with other apps. There is no required
name prefix or PIN. For a receiver that offers only the shared 8812 service,
enter the address manually. Setup checks the address and service roles
without moving the bed. A split model uses one connection for both sides.

See the [transport table](#transports) for the G1, G2 and G3 service,
write, notification and name characteristics.

If the receiver offers several complete services, the last command and name
characteristics in service order win independently. Home Assistant listens
on each data channel. Partial or conflicting roles fail verification.

#### Controls

The table below lists the available movements. A split back has left, right
and combined controls. Only LivPosition Head and Foot Split has a combined
legs control. All models support Flat, Zero gravity, Anti-snore and two
memory positions. Yoga appears when reported by the bed. Saving a memory
position requires confirmation.

On beds with massage, choose an intensity per zone, cycle the pattern or
stop massage. On light-equipped beds, turn the light on or off and use
color, brightness and a timer when available. LivWell can also show a
button for automatic lighting. Once the bed reports its setting, use the
automatic light switch. Two diagnostic buttons are disabled by default.
Enable **Refresh light settings** to request a light report or **Refresh bed
settings** to request the bed's capabilities as well.

#### Timing

With G1 or G3, Home Assistant subscribes to data and starts the queries
listed below. The G3 name channel follows when it supports notifications.
A G2 receiver on its own sends the ready report without a startup query.
Every route waits for a ready report before movement. The timing table
below gives the subscription delays and command intervals.

A tap sends one movement command. A held arrow repeats until release, sends
a final movement on normal touch-up, then sends the short release. Flat
also repeats on hold and ends with Flat. Other preset and memory recalls
send once. Within 45 seconds of recall, a pressed Stop sends two Back up
writes 100 ms apart and then the short release. On a split layout it uses the
app's combined Back up key. Light power sends the current color, brightness
and timeout with the new power state followed by the second power command. Color sends
immediately. Brightness and timer changes each send once after the delay
shown below.

<!-- generated:avanti-motion -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selection | Motors | Movement | Massage | Lighting |
|---|---|---|---|---|
| LivPosition | 2 | back, legs | None | None |
| Livlt | 2 | back, legs | Head and foot | Light |
| LivWell | 4 | neck, back, lumbar, legs | Head and foot | Light and automatic light |
| LivPosition Head Split | 3 | left back, both backs, right back, legs | None | None |
| Livlt Head Split | 3 | left back, both backs, right back, legs | Left and right | Light |
| LivPosition Head and Foot Split | 4 | left back, both backs, right back, left legs, both legs, right legs | None | None |
| Livlt Head and Foot Split | 4 | left back, both backs, right back, left legs, right legs | Left and right | Light |
| Direct entry without a model (neck, back, lumbar, legs and massage) | 4 | neck, back, lumbar, legs | Head and foot | None |

| Movement | Up | Down |
|---|---|---|
| Back | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Legs | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` |
| Neck | `F1 F1 19 01 01 1B 7E` | `F1 F1 1A 01 01 1C 7E` |
| Lumbar | `F1 F1 1B 01 01 1D 7E` | `F1 F1 1C 01 01 1E 7E` |
| Left back | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Both backs | `F1 F1 23 01 01 25 7E` | `F1 F1 24 01 01 26 7E` |
| Right back | `F1 F1 20 01 01 22 7E` | `F1 F1 21 01 01 23 7E` |
| Left back | `F1 F1 01 02 00 00 03 7E` | `F1 F1 02 02 00 00 04 7E` |
| Both backs | `F1 F1 23 02 00 00 25 7E` | `F1 F1 24 02 00 00 26 7E` |
| Right back | `F1 F1 20 02 00 00 22 7E` | `F1 F1 21 02 00 00 23 7E` |
| Left legs | `F1 F1 03 02 00 00 05 7E` | `F1 F1 04 02 00 00 06 7E` |
| Both legs | `F1 F1 2C 02 00 00 2E 7E` | `F1 F1 2D 02 00 00 2F 7E` |
| Right legs | `F1 F1 2A 02 00 00 2C 7E` | `F1 F1 2B 02 00 00 2D 7E` |

| Command or example | Bytes (hex) |
|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` |
| Change massage pattern | `F1 F1 16 01 0A 21 7E` |
| Head and foot split, flat | `F1 F1 08 02 00 00 0A 7E` |
| Head and foot split, zero g | `F1 F1 07 02 00 00 09 7E` |
| Head and foot split, anti snore | `F1 F1 09 02 00 00 0B 7E` |
| Head and foot split, stop massage | `F1 F1 11 02 00 00 13 7E` |
| Head and foot split, change massage pattern | `F1 F1 16 02 00 00 18 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` |
| Movement release | `F1 F1 4E 00 4E 7E` |
| Automatic light | `F1 F1 29 02 00 00 2B 7E` |
| White at full brightness, ten minutes | `F1 F1 52 07 FF FF FF 64 02 58 01 15 7E` |
| Second power command after 200 ms | `F1 F1 0F 02 00 00 11 7E` |
| Clock example | `F1 F1 50 07 35 01 01 00 00 00 00 8E 7E` |
| Daily wake alarm at 07:00, zero gravity | `F1 F1 51 08 01 01 FE 07 00 02 01 01 64 7E` |
| FF06 name Bed1 | `42 65 64 31` |
| FE63 name Bed1 | `01 FC 07 04 42 65 64 31` |
| Recall memory 1 | `F1 F1 0B 02 00 00 0D 7E` |
| Save memory 1 | `F1 F1 0A 02 00 00 0C 7E` |
| Recall memory 2 | `F1 F1 0D 02 00 00 0F 7E` |
| Save memory 2 | `F1 F1 0C 02 00 00 0E 7E` |

| Zone | Off | Low | Medium | High |
|---|---|---|---|---|
| Head or left on head split | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 12 02 08 04 20 7E` |
| Foot | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 14 02 08 04 22 7E` |
| Right on head split | `F1 F1 22 02 08 00 2C 7E` | `F1 F1 22 02 08 02 2E 7E` | `F1 F1 22 02 08 03 2F 7E` | `F1 F1 22 02 08 04 30 7E` |
| Left on head and foot split | `F1 F1 12 02 00 00 14 7E` | `F1 F1 12 02 00 02 16 7E` | `F1 F1 12 02 00 03 17 7E` | `F1 F1 12 02 00 04 18 7E` |
| Right on head and foot split | `F1 F1 22 02 00 00 24 7E` | `F1 F1 22 02 00 02 26 7E` | `F1 F1 22 02 00 03 27 7E` | `F1 F1 22 02 00 04 28 7E` |

Light timer options in minutes are 0, 1, 2, 3, 4, 5, 10, 15, 20, 25, 30.

| Control | Milliseconds |
|---|---|
| Subscribe to data after discovery | 1000 |
| Subscribe to the name channel after data subscription | 3000 |
| Send a brightness or timer change | 100 |
| Repeat the Bluetooth name write | 500 |
| Motor or Flat repeat interval | 100 |
| Motor release after last movement | 100 |
| Memory save | 0, 30, 60 |
| Refresh bed settings | 0, 100, 200, 300 |

| First and second send after subscribing (ms) | Startup query |
|---|---|
| 0, 100 | `F1 F1 00 02 40 00 42 7E` |
| 800, 900 | `F1 F1 00 02 01 00 03 7E` |
| 1000, 1100 | `F1 F1 00 01 50 51 7E` |
| 1200, 1300 | `F1 F1 00 01 40 41 7E` |
| 1400, 1500 | `F1 F1 00 01 08 09 7E` |
| 1600, 1700 | `F1 F1 00 01 10 11 7E` |
| 1800, 1900 | `F1 F1 00 02 40 00 42 7E` |

| Immediate wake example (ms) | Head low, foot high, zero gravity |
|---|---|
| 0 | `F1 F1 12 02 08 02 1E 7E` |
| 30 | `F1 F1 12 02 08 02 1E 7E` |
| 60 | `F1 F1 12 02 08 02 1E 7E` |
| 90 | `F1 F1 4E 00 4E 7E` |
| 120 | `F1 F1 4E 00 4E 7E` |
| 150 | `F1 F1 4E 00 4E 7E` |
| 300 | `F1 F1 14 02 08 04 22 7E` |
| 330 | `F1 F1 14 02 08 04 22 7E` |
| 360 | `F1 F1 14 02 08 04 22 7E` |
| 390 | `F1 F1 4E 00 4E 7E` |
| 420 | `F1 F1 4E 00 4E 7E` |
| 450 | `F1 F1 4E 00 4E 7E` |
| 800 | `F1 F1 07 01 01 09 7E` |
| 830 | `F1 F1 07 01 01 09 7E` |
| 860 | `F1 F1 07 01 01 09 7E` |
| 890 | `F1 F1 07 01 01 09 7E` |
| 920 | `F1 F1 07 01 01 09 7E` |
<!-- /generated -->

#### Notifications

`0F` enables the selected layout. Bit 1 of byte 4 of `0E` enables Yoga.
On LivWell, `0E` also enables color and automatic lighting. On other
light-equipped models, a `52 07` report enables color until `0E` hides it
for that connection. The report contains blue, green, red, brightness,
timeout in seconds and power. `53` reports LivWell automatic lighting.
`05` and `06` report light power and `06` also reports massage levels.
There is no position feedback.

`50` requests a local clock update. `51` enables the stored alarm controls.
A full alarm report supplies the time, enabled state, weekdays, wake
position and two massage levels on the alarm time sensor.

#### Services

- `adjustable_bed.hold_control` holds Flat. Use `adjustable_bed.save_preset`
  with confirmation to store memory 1 or 2.
- `adjustable_bed.sync_clock` sets local time after a clock request.
- `adjustable_bed.set_alarm` sets a weekly wake alarm. On split Livlt beds,
  the stored alarm's head level is the right side and its foot level is
  the left side. Yoga is a stored alarm option when reported.
- `adjustable_bed.jiecang_wake` runs an immediate wake sequence with optional
  head and foot massage followed by a preset or memory position. The
  immediate sequence has no Yoga position. `adjustable_bed.jiecang_stop_wake`
  stops wake massage and leaves the weekly alarm unchanged.
- `adjustable_bed.rename` repeats the name write at the interval in the timing
  table when the name characteristic is writable. Use ASCII letters or digits.
  FF12 accepts
  1–20 characters and takes precedence on mixed receivers. FE60 alone
  accepts 1–9 or 16–20 characters.

#### Evidence

Avanti Motion 1.2.9 (12). Tests compare the app's command bytes and timing
with simulated responses on the three Bluetooth routes. Physical operation
has yet to be confirmed.

### Vitapur RisePro

**App:** Vitapur RisePro 1.0.1 (2), `com.vitapur.app.android.bed`

**Status:** Not yet tested

#### Setup

Choose **Vitapur RisePro app**, select the bed's Bluetooth address, then give
the same answers you gave the app: the number of motors and what they move, and
whether the bed has massage and a light. The bed does not report its layout,
and its FF12 and FE60 services are shared with other apps, so Home Assistant
cannot choose for you. For four motors, the new type has a separate left and
right side for both head and foot.

There is no PIN or name prefix. A receiver that offers only the shared 8812
service has to be entered by address. Setup checks the address and the
Bluetooth services without moving the bed. See the [transport table](#transports).
When several complete services exist, the last one in discovery order gets the
commands.

#### Controls

- The app's head and foot sections are **Back** and **Legs** in Home Assistant,
  with left, right and both on split layouts.
- Every layout has Flat, Zero gravity, Anti-snore, Yoga and two memory positions.
  Saving a memory needs confirmation.
- Every layout except the four-motor new type also has **Sleep** and **Wake up**.
  The app shows both buttons there too, but on that layout they send the same bytes
  as one press of the right foot's up and down arrows. The alarm can still use both
  positions.
- Massage has three levels per zone, a mode button and a stop button.
- The light turns on and off on every layout with a light. Color, brightness and
  the light timer appear when the bed reports that it supports them, never on the
  four-motor new type.
- **Toggle automatic light** appears once the bed reports color support, and is
  replaced by a switch when the bed reports the setting. The app shows this
  control only as an icon of a person.
- **Refresh bed settings**, disabled by default, repeats the queries the app
  sends when it is reopened.

#### Timing

A tap sends one movement frame. Holding repeats it, adds one last frame when you
let go, and ends with both releases. Holding Flat repeats it without any release.
The app has no stop button. Within 45 seconds of recall, a pressed Stop
sends two Back up writes 100 ms apart and then the ordinary short and long
releases. On a split layout it uses the app's combined Back up key. Sleep and
Wake up count as recalls.
A light change sends the color frame, the toggle after 150 ms and both releases
80 ms later. On the four-motor new type a massage level is followed by the long
release after 800 ms. A massage mode change is followed by it after 1000 ms on
every layout.

<!-- generated:vitapur-risepro -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Movement | Massage |
|---|---|---|
| 2 motors: head and foot | head, foot | head and foot |
| 3 motors: neck, head and foot | neck, head, foot | head and foot |
| 3 motors: head, lumbar and foot | head, lumbar, foot | head and foot |
| 3 motors: head, foot and height (Hi Low) | head, foot, height | head and foot |
| 3 motors: separate left and right head, one foot (Top Split) | left head, both heads, right head, foot | left and right |
| 4 motors, old type: neck, head, lumbar and foot | neck, head, lumbar, foot | head and foot |
| 4 motors, new type: separate left and right head and foot | left head, both heads, right head, left foot, both feet, right foot | left and right |

| Movement | Payload | Up | Down |
|---|---|---|---|
| Head, left head | `01` | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Foot | `01` | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` |
| Neck, height | `01` | `F1 F1 19 01 01 1B 7E` | `F1 F1 1A 01 01 1C 7E` |
| Lumbar | `01` | `F1 F1 1B 01 01 1D 7E` | `F1 F1 1C 01 01 1E 7E` |
| Both heads | `01` | `F1 F1 23 01 01 25 7E` | `F1 F1 24 01 01 26 7E` |
| Right head | `01` | `F1 F1 20 01 01 22 7E` | `F1 F1 21 01 01 23 7E` |
| Left head | `00 00` | `F1 F1 01 02 00 00 03 7E` | `F1 F1 02 02 00 00 04 7E` |
| Both heads | `00 00` | `F1 F1 23 02 00 00 25 7E` | `F1 F1 24 02 00 00 26 7E` |
| Right head | `00 00` | `F1 F1 20 02 00 00 22 7E` | `F1 F1 21 02 00 00 23 7E` |
| Left foot | `00 00` | `F1 F1 03 02 00 00 05 7E` | `F1 F1 04 02 00 00 06 7E` |
| Both feet | `00 00` | `F1 F1 2C 02 00 00 2E 7E` | `F1 F1 2D 02 00 00 2F 7E` |
| Right foot | `00 00` | `F1 F1 2A 02 00 00 2C 7E` | `F1 F1 2B 02 00 00 2D 7E` |

| Massage zone | Off | Low | Medium | High |
|---|---|---|---|---|
| Head, left | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 12 02 08 04 20 7E` |
| Foot | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 14 02 08 04 22 7E` |
| Right | `F1 F1 22 02 08 00 2C 7E` | `F1 F1 22 02 08 02 2E 7E` | `F1 F1 22 02 08 03 2F 7E` | `F1 F1 22 02 08 04 30 7E` |
| Left (4 motors, new type) | `F1 F1 12 02 00 00 14 7E` | `F1 F1 12 02 00 02 16 7E` | `F1 F1 12 02 00 03 17 7E` | `F1 F1 12 02 00 04 18 7E` |
| Right (4 motors, new type) | `F1 F1 22 02 00 00 24 7E` | `F1 F1 22 02 00 02 26 7E` | `F1 F1 22 02 00 03 27 7E` | `F1 F1 22 02 00 04 28 7E` |

| Control or example | Bytes (hex) | 4 motors, new type |
|---|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` | `F1 F1 08 02 00 00 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` | `F1 F1 07 02 00 00 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` | `F1 F1 09 02 00 00 0B 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` | same |
| Recall memory 1 | `F1 F1 0B 02 00 00 0D 7E` | same |
| Save memory 1 | `F1 F1 0A 02 00 00 0C 7E` | same |
| Recall memory 2 | `F1 F1 0D 02 00 00 0F 7E` | same |
| Save memory 2 | `F1 F1 0C 02 00 00 0E 7E` | same |
| Sleep | `F1 F1 2A 02 00 00 2C 7E` | not offered |
| Wake up | `F1 F1 2B 02 00 00 2D 7E` | not offered |
| Stop massage | `F1 F1 11 01 08 1A 7E` | `F1 F1 11 02 00 00 13 7E` |
| Change massage mode | `F1 F1 16 01 0A 21 7E` | `F1 F1 16 02 00 00 18 7E` |
| Light on, white, full brightness, no timer | `F1 F1 52 07 FF FF FF 64 00 00 01 BB 7E` | same |
| Light toggle | `F1 F1 0F 02 00 00 11 7E` | same |
| Short release | `F1 F1 4E 00 4E 7E` | same |
| Long release | `F1 F1 4E 02 00 00 50 7E` | same |
| Automatic light toggle | `F1 F1 29 02 00 00 2B 7E` | not offered |
| Clock, 2026-12-22 21:05:09 | `F1 F1 50 07 38 0C 16 02 15 05 09 D6 7E` | same |
| Alarm, weekdays 06:30, wake up, massage off and high | `F1 F1 51 08 01 01 3E 06 1E 08 00 03 C8 7E` | same |
| FF06 name Bed1 | `42 65 64 31` | same |
| FE63 name Bed1 | `01 FC 07 04 42 65 64 31` | same |

Wake positions are flat `00`, anti snore `01`, zero g `02`, memory 1 `03`, memory
2 `04`, yoga `06`, sleep `07`, wake up `08`. Light timers in minutes are 0, 1, 2,
3, 4, 5, 10, 15, 20, 25, 30.

| Gesture | Milliseconds |
|---|---|
| Subscribe to data after discovery | 1000 |
| Subscribe to FE63 after data | 3000 |
| Movement and held Flat repeat | 100 |
| Release after the last movement frame | short at 100, then long at 800 |
| Long release after a preset, memory or Flat tap | 800 |
| Memory save | 0, 30, 60 |
| Repeat the Bluetooth name | 500 |
| Refresh bed settings | 0, 100, 200, 300 |

| First and second send after subscribing (ms) | Startup query |
|---|---|
| 0, 100 | `F1 F1 00 02 40 00 42 7E` |
| 800, 900 | `F1 F1 00 02 01 00 03 7E` |
| 1000, 1100 | `F1 F1 00 01 50 51 7E` |
| 1200, 1300 | `F1 F1 00 01 40 41 7E` |
| 1400, 1500 | `F1 F1 00 01 08 09 7E` |
| 1600, 1700 | `F1 F1 00 01 10 11 7E` |
| 1800, 1900 | `F1 F1 00 02 40 00 42 7E` |
<!-- /generated -->

#### Notifications

The controls appear after the bed sends `0F`. A failed light test in `0E` hides
color for the rest of the connection, unless a `53` report follows. The rest is
the [Dream app parser](#dream-app-parser), except that the alarm also has the wake
positions Sleep and Wake up. There is no position feedback.

The live massage report gives left before right on the split layouts. The alarm
report gives right before left.

#### Services

- `adjustable_bed.hold_control` holds Flat.
- `adjustable_bed.set_alarm` stores the bed's wake alarm once the bed has sent
  an alarm report. Wake actions are the presets above and both memories. On the two
  layouts with left and right massage, `head_massage_level` sets the right side and
  `foot_massage_level` the left side; the **Wake alarm** sensor names the sides.
  Without massage the bed keeps the levels it reported.
- `adjustable_bed.sync_clock` works after the bed asks for the time. Home
  Assistant also answers each request by itself.
- `adjustable_bed.rename` takes 1 to 20 ASCII letters or digits. A receiver with
  only FE60 refuses names of 10 to 15 characters.

#### Evidence

Vitapur RisePro 1.0.1 (2). Tests compare the app's bytes and timing with
simulated replies on the three Bluetooth routes. No owner has confirmed them yet.

### Dream Motion 2

**App:** Dream Motion 2.4.3 (19), `com.dreamotion.app.android.bed`

**Status:** Not yet tested

#### Setup

Choose **Dream Motion app (version 2)**. Dream Motion with a version number
starting with 1 is a different app with other timing and its own choice: see
[Dream Motion (Dreamotion)](#dream-motion-dreamotion).

Select the bed's Bluetooth address, then give the same answers you gave the app:
the number of motors and what the third one moves, and whether the bed has massage
and a light. The bed does not report its layout, and its FF12 and FE60 services
are shared with other apps, so Home Assistant cannot choose for you.

There is no PIN or name prefix. A receiver that offers only the shared 8812
service has to be entered by address. Setup checks the address and the
Bluetooth services without moving the bed. See the [transport table](#transports).
When several complete services exist, the last one in discovery order gets the
commands.

#### Controls

- The app's head and foot sections are **Back** and **Legs** in Home Assistant.
  Top Split beds have left, right and both.
- Every layout has Flat, Zero gravity, Anti-snore and two memory positions. Yoga
  appears when the bed reports it. Saving a memory overwrites the stored position
  and needs confirmation.
- Massage has three levels per zone, a mode button and a stop button. On Top
  Split the zones are left and right, and there is no foot massage.
- The light turns on and off on every bed with a light. Color, brightness and the
  light timer appear when the bed reports that it supports them.
- **Toggle automatic light** appears once the bed reports color support, and is
  replaced by a switch when the bed reports the setting. The app shows this control
  only as an icon of a person, so its exact effect is not known.
- **Refresh bed settings**, disabled by default, repeats the queries the app
  sends when it is reopened.

#### Timing

A tap sends one movement frame. Holding repeats it, adds one last frame when you
let go, and ends with the release. Holding Flat repeats it without a release, and
presets, memories, massage and the light never send one. The app has no stop
button. Within 45 seconds of recall, a pressed Stop sends two Back up
writes 100 ms apart and then the short release.

<!-- generated:dream-motion-2 -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Movement | Massage |
|---|---|---|
| 2 motors: head and foot | head, foot | head and foot |
| 3 motors: neck, head and foot | neck, head, foot | head and foot |
| 3 motors: head, lumbar and foot | head, lumbar, foot | head and foot |
| 3 motors: head, foot and height (Hi-Low) | head, foot, height | head and foot |
| 3 motors: separate left and right head, one foot (Top Split) | left head, right head, both heads, foot | left and right |
| 4 motors: neck, head, lumbar and foot | neck, head, lumbar, foot | head and foot |

| Movement | Up | Down |
|---|---|---|
| Head, left head | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Foot | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` |
| Neck, height | `F1 F1 19 01 01 1B 7E` | `F1 F1 1A 01 01 1C 7E` |
| Lumbar | `F1 F1 1B 01 01 1D 7E` | `F1 F1 1C 01 01 1E 7E` |
| Right head | `F1 F1 20 01 01 22 7E` | `F1 F1 21 01 01 23 7E` |
| Both heads | `F1 F1 23 01 01 25 7E` | `F1 F1 24 01 01 26 7E` |

| Massage zone | Off | Low | Medium | High |
|---|---|---|---|---|
| Head, left on Top Split | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 12 02 08 04 20 7E` |
| Foot | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 14 02 08 04 22 7E` |
| Right on Top Split | `F1 F1 22 02 08 00 2C 7E` | `F1 F1 22 02 08 02 2E 7E` | `F1 F1 22 02 08 03 2F 7E` | `F1 F1 22 02 08 04 30 7E` |

| Control or example | Bytes (hex) |
|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` |
| Recall memory 1 | `F1 F1 0B 02 00 00 0D 7E` |
| Save memory 1 | `F1 F1 0A 02 00 00 0C 7E` |
| Recall memory 2 | `F1 F1 0D 02 00 00 0F 7E` |
| Save memory 2 | `F1 F1 0C 02 00 00 0E 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` |
| Change massage mode | `F1 F1 16 01 0A 21 7E` |
| Light on, white, full brightness, no timer | `F1 F1 52 07 FF FF FF 64 00 00 01 BB 7E` |
| Light toggle | `F1 F1 0F 02 00 00 11 7E` |
| Automatic light toggle | `F1 F1 29 02 00 00 2B 7E` |
| Movement release | `F1 F1 4E 00 4E 7E` |
| Clock, 2026-12-23 07:05:09 | `F1 F1 50 07 38 0C 17 03 07 05 09 CA 7E` |
| Alarm, weekdays 07:00, zero g, no massage | `F1 F1 51 08 01 01 3E 07 00 02 00 00 A2 7E` |
| FF06 name Bed1 | `42 65 64 31` |
| FE63 name Bed1 | `01 FC 07 04 42 65 64 31` |

Wake positions are flat `00`, anti snore `01`, zero g `02`, memory 1 `03`, memory
2 `04`, yoga `06`. Light timers in minutes are 0, 1, 2, 3, 4, 5, 10, 15, 20, 25,
30.

| Gesture | Milliseconds |
|---|---|
| Subscribe to data after discovery | 1000 |
| Subscribe to FE63 after data | 3000 |
| Movement and held Flat repeat | 100 |
| Release after the last movement frame | 100 |
| Memory save | 0, 30, 60 |
| Light toggle after the light frame | 200 |
| Brightness frame | 0, 100, 200 |
| Light timer frame | 0, 100 |
| Repeat the Bluetooth name | 500 |
| Refresh bed settings | 0, 100, 200, 300 |

| First and second send after subscribing (ms) | Startup query |
|---|---|
| 0, 100 | `F1 F1 00 02 40 00 42 7E` |
| 800, 900 | `F1 F1 00 02 01 00 03 7E` |
| 1000, 1100 | `F1 F1 00 01 50 51 7E` |
| 1200, 1300 | `F1 F1 00 01 40 41 7E` |
| 1400, 1500 | `F1 F1 00 01 08 09 7E` |
| 1600, 1700 | `F1 F1 00 01 10 11 7E` |
| 1800, 1900 | `F1 F1 00 02 40 00 42 7E` |
<!-- /generated -->

#### Notifications

The controls appear after the bed sends `0F`. The rest is the
[Dream app parser](#dream-app-parser), with these rules for the light controls:

| Report | Color, brightness and timer | Automatic light |
|---|---|---|
| `0E` that passes the color test | shown | shown |
| `0E` that fails it | hidden | hidden |
| `52` | shown, unless an `0E` failed the test earlier in this connection | no change |
| `53` | no change | shown, also after a failed test |

There is no position feedback.

#### Services

- `adjustable_bed.hold_control` holds Flat.
- `adjustable_bed.save_preset` stores memory 1 or 2 with confirmation.
- `adjustable_bed.set_alarm` stores the bed's wake alarm once the bed has sent an
  alarm report. Wake actions are the presets above and both memories; Yoga only when
  the bed reports it. Without massage the bed keeps the levels it reported.
- On Top Split, `head_massage_level` is the first stored level and
  `foot_massage_level` the second. The app calls the first level left on its
  massage screen and right on its alarm screen, so which side each one runs is not
  known. The **Wake alarm** sensor lists them as first and second.
- `adjustable_bed.sync_clock` works after the bed asks for the time. Home
  Assistant also answers each request by itself.
- `adjustable_bed.rename` takes 1 to 20 ASCII letters or digits. A receiver with
  only FE60 refuses names of 10 to 15 characters.

#### Evidence

Dream Motion 2.4.3 (19). Tests compare the app's bytes and timing with
simulated replies on the three Bluetooth routes. No owner has confirmed them yet.

### Dream Comfort

**App:** Dream Comfort 1.0.0 (1), `com.jiecang.dreamotion.app.android.bed.dotmove`

**Status:** Not yet tested

#### Setup

Choose **Dream Comfort app**, select the bed's Bluetooth address, then give the same
answers you gave the app: the number of motors and what they move, and whether the
bed has massage and a light. For three motors the app calls the choices Neck, Lumber,
Hi Low and Top Split. For four motors it shows a picture of a one-piece bed and one
of a split bed. The bed does not report its layout, and its FF12 and FE60 services
are shared with other apps, so Home Assistant cannot choose for you.

There is no PIN or name prefix. A receiver that offers only the shared 8812
service has to be entered by address. Setup checks the address and the
Bluetooth services without moving the bed. See the [transport table](#transports).
When several complete services exist, the last one in discovery order gets the
commands.

#### Controls

- The app's head and foot sections are **Back** and **Legs** in Home Assistant, with
  left, right and both on split layouts.
- Every layout has Flat, Zero gravity, Anti-snore and two memory positions. Yoga
  appears when the bed reports it. Saving a memory overwrites the stored position
  and needs confirmation.
- Massage has three levels per zone, a mode button and a stop button. Top Split and
  the split bed have left and right zones and no foot massage.
- The light turns on and off on every bed with a light. Color, brightness and the
  light timer appear when the bed reports that it supports them, never on the
  four-motor split bed.
- **Refresh bed settings**, disabled by default, repeats the queries the app
  sends when it is reopened.

The app also has a button with an icon of a person. What it does to the bed is not
known, so Home Assistant has no control for it.

#### Timing

A tap on a movement button sends one frame. Holding repeats it, adds one last frame
when you let go, and ends with both releases.

Presets and memories move the bed only while they are held. In the app a tap sends
just the release, and the bed stays where it is. The bed never reports that it has
arrived, so one press in Home Assistant holds for 30 seconds and then releases.
**Stop**, a movement button or another preset ends it at once. Holding the button on
the dashboard card releases as soon as you let go. While a press runs, massage levels
and light changes wait for it, and the massage mode and stop buttons end it.

The app has no stop button. **Stop** in Home Assistant sends the two movement releases.
A light change sends the color frame, the toggle after 150 ms and both releases
80 ms later. On the four-motor split bed a massage level is followed by the long
release after 800 ms. A massage mode change is followed by it after 1000 ms on
every layout.

The clock numbers Monday 1 to Sunday 7. On Sundays the app's own checksum is 7 too low,
a fault in the app. Home Assistant sends the correct checksum.

<!-- generated:dream-comfort -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Movement | Massage |
|---|---|---|
| 2 motors: head and foot | head, foot | head and foot |
| 3 motors: neck, head and foot | neck, head, foot | head and foot |
| 3 motors: head, lumbar and foot | head, lumbar, foot | head and foot |
| 3 motors: head, foot and height (Hi Low) | head, foot, height | head and foot |
| 3 motors: separate left and right head, one foot (Top Split) | left head, both heads, right head, foot | left and right |
| 4 motors, one-piece bed: neck, head, lumbar and foot | neck, head, lumbar, foot | head and foot |
| 4 motors, split bed: separate left and right head and foot | left head, both heads, right head, left foot, both feet, right foot | left and right |

| Movement | Payload | Up | Down |
|---|---|---|---|
| Head, left head | `01` | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Foot | `01` | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` |
| Neck, height | `01` | `F1 F1 19 01 01 1B 7E` | `F1 F1 1A 01 01 1C 7E` |
| Lumbar | `01` | `F1 F1 1B 01 01 1D 7E` | `F1 F1 1C 01 01 1E 7E` |
| Both heads | `01` | `F1 F1 23 01 01 25 7E` | `F1 F1 24 01 01 26 7E` |
| Right head | `01` | `F1 F1 20 01 01 22 7E` | `F1 F1 21 01 01 23 7E` |
| Left head | `00 00` | `F1 F1 01 02 00 00 03 7E` | `F1 F1 02 02 00 00 04 7E` |
| Both heads | `00 00` | `F1 F1 23 02 00 00 25 7E` | `F1 F1 24 02 00 00 26 7E` |
| Right head | `00 00` | `F1 F1 20 02 00 00 22 7E` | `F1 F1 21 02 00 00 23 7E` |
| Left foot | `00 00` | `F1 F1 03 02 00 00 05 7E` | `F1 F1 04 02 00 00 06 7E` |
| Both feet | `00 00` | `F1 F1 2C 02 00 00 2E 7E` | `F1 F1 2D 02 00 00 2F 7E` |
| Right foot | `00 00` | `F1 F1 2A 02 00 00 2C 7E` | `F1 F1 2B 02 00 00 2D 7E` |

| Massage zone | Off | Low | Medium | High |
|---|---|---|---|---|
| Head, left | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 12 02 08 04 20 7E` |
| Foot | `F1 F1 14 02 08 00 1E 7E` | `F1 F1 14 02 08 02 20 7E` | `F1 F1 14 02 08 03 21 7E` | `F1 F1 14 02 08 04 22 7E` |
| Right | `F1 F1 22 02 08 00 2C 7E` | `F1 F1 22 02 08 02 2E 7E` | `F1 F1 22 02 08 03 2F 7E` | `F1 F1 22 02 08 04 30 7E` |
| Left (4 motors, split bed) | `F1 F1 12 02 00 00 14 7E` | `F1 F1 12 02 00 02 16 7E` | `F1 F1 12 02 00 03 17 7E` | `F1 F1 12 02 00 04 18 7E` |
| Right (4 motors, split bed) | `F1 F1 22 02 00 00 24 7E` | `F1 F1 22 02 00 02 26 7E` | `F1 F1 22 02 00 03 27 7E` | `F1 F1 22 02 00 04 28 7E` |

| Control or example | Bytes (hex) | 4 motors, split bed |
|---|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` | `F1 F1 08 02 00 00 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` | `F1 F1 07 02 00 00 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` | `F1 F1 09 02 00 00 0B 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` | `F1 F1 11 02 00 00 13 7E` |
| Change massage mode | `F1 F1 16 01 0A 21 7E` | `F1 F1 16 02 00 00 18 7E` |
| Yoga | `F1 F1 28 02 00 00 2A 7E` | same |
| Recall memory 1 | `F1 F1 0B 02 00 00 0D 7E` | same |
| Save memory 1 | `F1 F1 0A 02 00 00 0C 7E` | same |
| Recall memory 2 | `F1 F1 0D 02 00 00 0F 7E` | same |
| Save memory 2 | `F1 F1 0C 02 00 00 0E 7E` | same |
| Light on, white, full brightness, no timer | `F1 F1 52 07 FF FF FF 64 00 00 01 BB 7E` | same |
| Light toggle | `F1 F1 0F 02 00 00 11 7E` | same |
| Short release | `F1 F1 4E 00 4E 7E` | same |
| Long release | `F1 F1 4E 02 00 00 50 7E` | same |
| Clock, Wednesday 2026-12-23 14:05:09 | `F1 F1 50 07 38 0C 17 03 0E 05 09 D1 7E` | same |
| Clock, Sunday 2026-12-27 14:05:09 | `F1 F1 50 07 38 0C 1B 07 0E 05 09 D9 7E` | same |
| Alarm, weekdays 07:00, zero g, massage 1 and 1 | `F1 F1 51 08 01 01 3E 07 00 02 01 01 A4 7E` | same |
| FF06 name Bed1 | `42 65 64 31` | same |
| FE63 name Bed1 | `01 FC 07 04 42 65 64 31` | same |

Wake positions are flat `00`, anti snore `01`, zero g `02`, memory 1 `03`, memory
2 `04`, yoga `06`. Light timers in minutes are 0, 1, 2, 3, 4, 5, 10, 15, 20, 25,
30.

| Gesture | Milliseconds |
|---|---|
| Subscribe to data after discovery | 1000 |
| Subscribe to FE63 after data | 3000 |
| Movement repeat while held | 100 |
| Release after the last movement frame | short at 100, then long at 800 |
| Preset and memory repeat while held | 200 |
| Long release after letting go of a preset or memory | 0 |
| One press of a preset or memory in Home Assistant | 30000 |
| Memory save | 0, 30, 60 |
| Brightness or light timer frame | 0, 100 |
| Repeat the Bluetooth name | 500 |
| Refresh bed settings | 0, 100, 200, 300 |

| First and second send after subscribing (ms) | Startup query |
|---|---|
| 0, 100 | `F1 F1 00 02 40 00 42 7E` |
| 800, 900 | `F1 F1 00 02 01 00 03 7E` |
| 1000, 1100 | `F1 F1 00 01 50 51 7E` |
| 1200, 1300 | `F1 F1 00 01 40 41 7E` |
| 1400, 1500 | `F1 F1 00 01 08 09 7E` |
| 1600, 1700 | `F1 F1 00 01 10 11 7E` |
| 1800, 1900 | `F1 F1 00 02 40 00 42 7E` |
<!-- /generated -->

#### Notifications

The controls appear after the bed sends `0F`. The rest is the
[Dream app parser](#dream-app-parser), with these rules for color, brightness and
the light timer:

| Report | Color controls |
|---|---|
| `0E` that passes the color test | shown |
| `0E` that fails it | hidden |
| `52` | shown, unless an `0E` failed the test earlier in this connection |
| `53` | shown, also after a failed test |
| `05` or `06` with the light off, or `0F` while the light is off | hidden, unless an `0E` passed the test |

There is no position feedback.

#### Services

- `adjustable_bed.hold_control` holds `flat`, `zero_g`, `anti_snore`, `yoga` where
  reported, `memory_1` or `memory_2` for up to 60 seconds.
- `adjustable_bed.save_preset` stores memory 1 or 2 with confirmation.
- `adjustable_bed.set_alarm` stores the bed's wake alarm once the bed has sent an
  alarm report. Wake actions are the presets above and both memories; Yoga only when
  the bed reports it. Alarm massage levels go from 0 to 3. Setting a time sets the
  whole alarm, so a level you leave out is off. `enabled: false` without a time only
  turns the alarm off and keeps the rest. On a bed without massage the levels it
  reported stay as they are.
- On the layouts with left and right massage, `head_massage_level` is the first
  stored level and `foot_massage_level` the second. The app calls the first level
  left on its massage screen and right on its alarm screen, so which side each one
  runs is not known. The **Wake alarm** sensor lists them as first and second.
- `adjustable_bed.sync_clock` works after the bed asks for the time. Home
  Assistant also answers each request by itself.
- `adjustable_bed.rename` takes 1 to 20 ASCII letters or digits. A receiver with
  only FE60 refuses names of 10 to 15 characters.

#### Evidence

Dream Comfort 1.0.0 (1). Tests compare the app's bytes and timing with
simulated replies on the three Bluetooth routes. No owner has confirmed them yet.

### Dream Relax

**App:** Dream Relax 1.0.1 (2), `com.logicdata.app.android.bed.dotmove`

**Status:** Not yet tested

#### Setup

Choose **Dream Relax app**, select the bed's Bluetooth address and pick the same
bed as in your app: **Cosmo Sydney Comfort**, **Cosmo Vienna Luxe** or **Middle
Rail**. Its FF12 and FE60 services are shared with other apps and it has no name
prefix or PIN, so Home Assistant cannot choose the app for you.

A Middle Rail needs different commands from the other two. The bed says which kind
it is each time it connects. If that does not match your choice, Home Assistant
sends no control, and the error names the bed to choose in **Reconfigure**. The bed
does not tell the two Cosmo beds apart: that choice only decides whether you get
the massage controls.

Setup checks the address and the Bluetooth services without moving the bed. When
several complete services exist, the last one in discovery order gets the commands.
A receiver with only the 8812 service is refused, because the app never opens its
controls on one.

#### Controls

- Back, legs, Flat and two memory positions on every bed. Saving a memory
  overwrites the stored position and needs confirmation.
- The light on both Cosmo beds. The app only has a toggle, so turning the light on
  or off first asks the bed for its state if it is not known. **Toggle light** works
  without it.
- Head and foot massage with three levels, a mode button and a stop button on the
  Cosmo Vienna Luxe.
- **Factory reset**, disabled by default, needs confirmation. The app says that it
  returns the memory positions to their presets, and that the bed then makes a
  reference drive while you hold a down button.

#### Timing

A tap on a movement button sends one frame. Holding repeats it, adds one last frame
when you let go, and ends with the short release.

Flat and the memories move the bed only while they are held, and a tap does nothing
in the app. One press in Home Assistant therefore holds for five seconds and then
releases, which may be too short to reach the position. Press again, hold the button
on the dashboard card, or use `adjustable_bed.hold_control` for a longer hold.
**Stop** sends the short release at once.

<!-- generated:dream-relax -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Bed | Massage | Light |
|---|---|---|
| Cosmo Sydney Comfort | no | yes |
| Cosmo Vienna Luxe | yes | yes |
| Middle Rail | no | no |

| Control | Cosmo Sydney Comfort, Cosmo Vienna Luxe | Middle Rail |
|---|---|---|
| Back up | `F1 F1 01 01 01 03 7E` | `F1 F1 01 02 00 00 03 7E` |
| Back down | `F1 F1 02 01 01 04 7E` | `F1 F1 02 02 00 00 04 7E` |
| Legs up | `F1 F1 03 01 01 05 7E` | `F1 F1 03 02 00 00 05 7E` |
| Legs down | `F1 F1 04 01 01 06 7E` | `F1 F1 04 02 00 00 06 7E` |
| Flat | `F1 F1 08 01 01 0A 7E` | `F1 F1 08 02 00 00 0A 7E` |
| Recall memory 1 | `F1 F1 0B 01 01 0D 7E` | `F1 F1 0B 02 00 00 0D 7E` |
| Save memory 1 | `F1 F1 0A 01 01 0C 7E` | `F1 F1 0A 02 00 00 0C 7E` |
| Recall memory 2 | `F1 F1 0D 01 01 0F 7E` | `F1 F1 0D 02 00 00 0F 7E` |
| Save memory 2 | `F1 F1 0C 01 01 0E 7E` | `F1 F1 0C 02 00 00 0E 7E` |

| Massage level | Head | Foot |
|---|---|---|
| 0 | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 14 02 08 00 1E 7E` |
| 1 | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 14 02 08 02 20 7E` |
| 2 | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 14 02 08 03 21 7E` |
| 3 | `F1 F1 12 02 08 04 20 7E` | `F1 F1 14 02 08 04 22 7E` |

| Control or example | Bytes (hex) |
|---|---|
| Light toggle | `F1 F1 0F 00 0F 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` |
| Change massage mode | `F1 F1 16 01 0A 21 7E` |
| Short release | `F1 F1 4E 00 4E 7E` |
| Long release | `F1 F1 4E 02 00 00 50 7E` |
| Factory reset | `F1 F1 1D 02 00 00 1F 7E` |
| Clock, 2026-12-23 07:05:09 | `F1 F1 50 07 38 0C 17 03 07 05 09 CA 7E` |
| FF06 name Bed1 | `42 65 64 31` |
| FE63 name Bed1 | `01 FC 07 04 42 65 64 31` |

| Gesture | Milliseconds |
|---|---|
| Movement repeat while held | 100 |
| Flat and memory recall repeat while held | 200 |
| Short release after letting go | 100 (movement), 100 (flat and memories) |
| One press of Flat or a memory in Home Assistant | 5000 |
| Memory save | 0, 30, 60 |
| Short, long and short release after the light toggle | 80, 80, 100 |
| Long and short release after a massage mode change | 1000, 1100 |
| Subscribe to data after discovery | 1000 |
| Clock after subscribing | 3000, 3100 |
| Subscribe to FE63 after data | 3000 |

| Query after subscribing (ms) | Cosmo Sydney Comfort, Cosmo Vienna Luxe | Middle Rail |
|---|---|---|
| 1000, 1100 | `F1 F1 00 01 50 51 7E` | `F1 F1 00 01 50 51 7E` |
| 1200, 1300 | `F1 F1 00 01 40 41 7E` | `F1 F1 00 02 40 00 42 7E` |
| 1400, 1500 | `F1 F1 00 01 08 09 7E` | `F1 F1 00 01 08 09 7E` |
<!-- /generated -->

#### Notifications

The controls appear after the bed sends `0F`. The rest is the
[Dream app parser](#dream-app-parser), with one more report:

| Report | Meaning |
|---|---|
| `F2 F2 11` | Byte 4 is `01` on a Middle Rail and anything else on the other beds. A Middle Rail must send it before `0F` |
| `F2 F2 50` | The bed asks for the time, and Home Assistant answers |
| `06` | Byte 4: head massage. Byte 6: foot massage. Bit 6 of byte 8: light on |
| `05` | Bit 6 of byte 8: light on |

There is no position feedback.

#### Services

- `adjustable_bed.hold_control` holds `flat`, `memory_1` or `memory_2` for up to 60
  seconds.
- `adjustable_bed.save_preset` stores memory 1 or 2 with confirmation.
- `adjustable_bed.sync_clock` sets the bed's clock. Home Assistant also sets it on
  each connection, as the app does.
- `adjustable_bed.rename` takes 1 to 20 ASCII letters or digits.

#### Evidence

Dream Relax 1.0.1 (2). Tests compare the app's bytes and timing with simulated
replies on the FF12 and FE60 routes. No owner has confirmed them yet.

### Smart Bed and Smart Bed LEA

**App:** Smart Bed 1.2 (3), `com.jiecang.app.android.bed`, and Smart Bed LEA 1.2 (3), `com.lea.app.android.bed`

**Status:** Not yet tested

> [!WARNING]
> These apps have no stop command. Letting go of a movement button ends the repeats
> and sends a status query. What that query does to a moving bed is not known.
> The apps have no button to stop a preset that has started, so this bed gets no
> Stop button entity. The stop control on a movement cover and on the dashboard
> card only ends a movement you are holding. Keep the original remote within reach.

#### Setup

Choose **Smart Bed and Smart Bed LEA apps**, select the bed's Bluetooth address and
pick the same bed type as in your app. Smart Bed offers **Base**, **Base + Massage**
and **Base + Massage + Night Lamp**. Smart Bed LEA offers **Ecstasy Bed** and
**Opulence Bed**. The two apps send the same commands. The type only decides
whether you get the massage controls and the light, and the bed does not report it.
The apps find beds by the FF12 service, which other apps share, and use no name
prefix or PIN. Setup needs the complete FF12 service and ignores the others.

#### Controls

- Back, legs, and both together, Flat, Zero gravity and Anti-snore.
- Three memory positions. Saving one needs confirmation.
- On every type except Base, head and foot massage strength from 0 to 7, with
  start, stop, mode and timer buttons. The timer button steps through off, 10, 20
  and 30 minutes.
- The light on an Ecstasy Bed or a Base + Massage + Night Lamp bed. The apps only
  have a toggle, so Home Assistant checks the light's state before turning it on
  or off.

#### Timing

Holding a movement button repeats its frame, and letting go sends the touch-up
frame once. A single press in Home Assistant holds for one repeat interval. Presets,
memory recall and the light send the touch-up first and then their own frame.
Saving a memory sends its frame first and then the touch-up. Massage buttons
send no touch-up.

After a one-shot position or memory recall, **Stop all** sends Back up twice
at the app's 200 ms interval, then ends the refresh with its touch-up status
query.

<!-- generated:smart-bed-lea -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Bed type | Massage | Light |
|---|---|---|
| Ecstasy Bed | yes | yes |
| Opulence Bed | yes | no |
| Base | no | no |
| Base + Massage | yes | no |
| Base + Massage + Night Lamp | yes | yes |

| Movement | Up | Down |
|---|---|---|
| Back | `F1 F1 01 01 01 03 7E` | `F1 F1 02 01 01 04 7E` |
| Back and legs | `F1 F1 05 01 01 07 7E` | `F1 F1 06 01 01 08 7E` |
| Legs | `F1 F1 03 01 01 05 7E` | `F1 F1 04 01 01 06 7E` |

| Control | Bytes (hex) |
|---|---|
| Flat | `F1 F1 08 01 01 0A 7E` |
| Zero g | `F1 F1 07 01 01 09 7E` |
| Anti snore | `F1 F1 09 01 01 0B 7E` |
| Recall memory 1 (app: A) | `F1 F1 0B 01 01 0D 7E` |
| Save memory 1 (app: A) | `F1 F1 0A 01 01 0C 7E` |
| Recall memory 2 (app: B) | `F1 F1 0D 01 01 0F 7E` |
| Save memory 2 (app: B) | `F1 F1 0C 01 01 0E 7E` |
| Recall memory 3 (app: C) | `F1 F1 18 01 01 1A 7E` |
| Save memory 3 (app: C) | `F1 F1 17 01 01 19 7E` |
| Light toggle | `F1 F1 0F 01 01 11 7E` |
| Start massage | `F1 F1 10 01 08 19 7E` |
| Stop massage | `F1 F1 11 01 08 1A 7E` |
| Change massage mode | `F1 F1 16 01 0A 21 7E` |
| Cycle massage timer | `F1 F1 0E 00 0E 7E` |
| Touch-up (status query) | `F1 F1 00 00 00 7E` |

| Massage strength | Head | Foot |
|---|---|---|
| 0 | `F1 F1 12 02 08 00 1C 7E` | `F1 F1 14 02 08 00 1E 7E` |
| 1 | `F1 F1 12 02 08 01 1D 7E` | `F1 F1 14 02 08 01 1F 7E` |
| 2 | `F1 F1 12 02 08 02 1E 7E` | `F1 F1 14 02 08 02 20 7E` |
| 3 | `F1 F1 12 02 08 03 1F 7E` | `F1 F1 14 02 08 03 21 7E` |
| 4 | `F1 F1 12 02 08 04 20 7E` | `F1 F1 14 02 08 04 22 7E` |
| 5 | `F1 F1 12 02 08 05 21 7E` | `F1 F1 14 02 08 05 23 7E` |
| 6 | `F1 F1 12 02 08 06 22 7E` | `F1 F1 14 02 08 06 24 7E` |
| 7 | `F1 F1 12 02 08 07 23 7E` | `F1 F1 14 02 08 07 25 7E` |

| Gesture | Milliseconds |
|---|---|
| Movement repeat while held | 200 |
| Touch-up after letting go | 0 |
| Timer query after a massage timer step | 100 |
| Ignore reported strength after a change | 1000 |

| Query | Bytes (hex) | After subscribing (ms) | After the first position report (ms) |
|---|---|---|---|
| Positions and light | `F1 F1 00 01 01 02 7E` | 0, 100, 200 | 0, 0 |
| Massage strength | `F1 F1 00 01 08 09 7E` | none | 50, 150, 250 |
| Massage timer | `F1 F1 00 01 02 03 7E` | none | 300, 500 |
<!-- /generated -->

#### Notifications

The controls appear after the first position report. On a Base bed, Home Assistant
sends only the queries that follow subscribing. The apps read values of 11 bytes
or more by offset and do not check the header or checksum:

| Byte 2 | Meaning |
|--------|---------|
| `01` | Low digit of byte 4: back step 1 to 4. Low digit of byte 6: legs step 1 to 4 |
| `02` | Low digit of byte 4: massage timer, `0` off, `1` to `3` for 10, 20 and 30 minutes |
| `04` | Byte 4: head strength 0 to 7. Byte 6: foot strength 0 to 7. A low digit of `A` means the maximum |
| any | Bit 3 of byte 8: light on |

Other values leave the reading unchanged. The steps are the app's four pictures
of the back and the legs, not an angle or a percentage. They appear as the **Back
position step** and **Legs position step** sensors.

#### Services

`adjustable_bed.rename` writes the bare name to FF06 once. It takes 1 to 28 ASCII
letters, digits, dots or underscores.

#### Evidence

Smart Bed 1.2 (3) and Smart Bed LEA 1.2 (3). Both apps contain the same bed
commands, timing and status handling. Tests compare the bytes and timing with
simulated replies. No owner has confirmed them yet.
