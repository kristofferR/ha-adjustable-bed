# Nectar, Mattress Firm 900, Sealy Posturematic and DewertOkin ELEVATE (Okin)

**Status:** Partly tested (the Sealy Posturematic CB35 profile; the other profiles need testing)

**Credit:** Reverse engineering by [MaximumWorf](https://github.com/MaximumWorf) ([homeassistant-nectar](https://github.com/MaximumWorf/homeassistant-nectar)), [David Delahoz](https://github.com/daviddelahoz) ([BLEAdjustableBase](https://github.com/daviddelahoz/BLEAdjustableBase)) and [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

One wire codec (`5A 01 03 10 page key A5` key frames over two GATT transports)
serves profiles for legacy seven-byte Nectar beds, Mattress Firm 900 / iFlex
Nordic UART bases, Sealy Posturematic CB35 beds, the Sealy Posturematic app and
the DewertOkin ELEVATE lift accessory. The M-Firm 900, Rize Contempo III,
Rize Clarity II, Rize Aviada, iFit and iFit Transformer apps also use these frames. The codec
builds the other StarCode frames that standalone
StarCode controllers send (see [StarCode frames](#starcode-frames)). This guide
covers the codec first, then one section per profile. See
[Protocol codecs and app profiles](../design/protocol-codecs.md) for the
architecture.

> [!NOTE]
> Two newer apps that share these names use a different wire format. The
> Nectar Motion app is the **Nectar Move** profile of
> [Okin CST](okin-nframe.md#okin-cst), and beds using the official MFirm 900-O app
> (`com.okin.bedding.rizemf900`) and advertising as `OKIN-XXXXXX` are
> [Okin CST](okin-nframe.md#okin-cst) too. Setup does not pick either from the
> Bluetooth name or services; choose it yourself.
>
> The Nectar Premier / Resident Adjustable Base uses neither: choose the
> [Resident Adjustable Base](okin-nframe.md#resident-adjustable-base) app profile,
> or [Okin 64-Bit](okin-nframe.md#okin-64-bit) with the Custom OKIN variant. Both
> need pairing.

## Known Models

- Nectar Split King Luxe Adjustable Foundation and other Nectar adjustable bases
- Other beds using Okin controllers with the seven-byte command format
- Mattress Firm 900 Adjustable Base (iFlex) and iFlex-branded adjustable beds
- Sealy Posturematic (Element, Ascent, Apex), Bluetooth name starting with
  `Star35` (for example `Star352201011800`); see [Name encoding](#name-encoding)
- DewertOkin ELEVATE two-actuator lift accessory, advertising as `ELEVATE*`,
  used with Adjustable Comfort M1X12 and [AdjustableM5X5](starcode-m5x5.md) systems
- DewertOkin BOX25 Star beds (Sleepy's Elite) send the same key frame; see
  [StarCode frames](#starcode-frames)

Some Nectar Motion bases use the [Okin CST](okin-nframe.md#okin-cst) 14-byte protocol instead
of this one (see [Nectar](#nectar)).

## Apps

| Analyzed | App | Package ID | Profile |
|----------|-----|------------|---------|
| ✅ | M-Firm 900 2.2 (16) | `com.customatic.mf900` | [M-Firm 900](#m-firm-900) |
| ✅ | Rize Aviada 2.5 (6) | `com.ark.customatic.rize.leg` | [Rize Aviada](#rize-aviada) |
| ✅ | Rize Contempo III 3.1 (9) | `com.ark.customatic.rize` | [Rize Contempo III](#rize-contempo-iii) |
| ✅ | Rize Clarity II 2.2 (7) | `com.customatic.rize.clarity2` | [Rize Clarity II](#rize-clarity-ii) |
| ✅ | Jerome's C3 1.8 (7) | `com.customatic.jeromesContempo3` | [Jerome C3](#jerome-c3) |
| ✅ | Power Bob Ultra 1.1 (5) | `com.customatic.milea` | [Power Bob Ultra](#power-bob-ultra) |
| ✅ | iFit Transformer 1.0 (4) | `com.customatic.beddingworld.iFit` | [iFit Transformer](#ifit-transformer) |
| ✅ | iFit Transformer 1.0 (2), older package | `com.rle.beddingworld.iFit` | [iFit Transformer](#ifit-transformer) |
| ⬜ | Nectar Adjustable | (no longer available) | [Nectar](#nectar) |
| ✅ | Nectar Motion / Nectar Move | `com.okin.bedding.nectarmotion` | Not this codec: select [Nectar Move](okin-nframe.md#nectar-move-profile) under Okin CST |
| See [Okin CST](okin-nframe.md#okin-cst) | Mattress Firm 900 - O / MFirm 900-O | `com.okin.bedding.rizemf900` | Not this codec: [Okin CST](okin-nframe.md#okin-cst) |
| ✅ | [Sealy Posturematic](https://play.google.com/store/apps/details?id=com.okin.sealy) v1.1.1 | `com.okin.sealy` | [Sealy Posturematic (CB35)](#sealy-posturematic-cb35) |
| ✅ | [Sealy Posturematic](https://play.google.com/store/apps/details?id=com.okin.sealy) 1.1.3 | `com.okin.sealy` | [Sealy Posturematic app](#sealy-posturematic-app) |
| ✅ | [Adjustable Comfort M1X12](https://play.google.com/store/apps/details?id=com.starcode.adjustablem1x12) 1.1.3 | `com.starcode.adjustablem1x12` | [DewertOkin ELEVATE](#dewertokin-elevate) |
| ✅ | [AdjustableM5X5](https://play.google.com/store/apps/details?id=com.starcode.abm5_5) 1.2.3 | `com.starcode.abm5_5` | [DewertOkin ELEVATE](#dewertokin-elevate) |

## Features

| Feature | Nectar | Mattress Firm 900 / iFlex | Sealy Posturematic (CB35) | DewertOkin ELEVATE |
|---------|--------|---------------------------|---------------------------|--------------------|
| Motor Control | ✅ Head, Feet, Lumbar | ✅ Head, Foot, Lumbar | ✅ Head, Foot, Lumbar, Neck, Hips (Hips is the Head End Tilt cover) | ✅ Actuator 1, actuator 2 and both together |
| Position Feedback | ❌ | ❌ | ❌ | ❌ |
| Presets | ✅ Flat, Zero-G, Anti-Snore, Lounge; TV sends the Lounge key | ✅ Flat, Zero-G, Anti-Snore, Lounge, Incline; TV sends the Lounge key | ✅ Flat, Zero G, Anti-Snore, Lounge, Incline, TV | ✅ Flat (one-shot) |
| Memory Presets | ⚠️ Recall of slots 1-2 only, no programming | ❌ (built-in presets instead) | ⚠️ Recall of Memory 1 and 2; no programming over BLE | ❌ |
| Massage | ✅ Global on, wave and off; no intensity commands | ✅ On, toggle, wave, off, intensity up/down | ✅ Toggle, head/foot strength, mode step, stop | ❌ |
| Under-bed Lights | ✅ Separate on/off | ✅ On/off, light-cycle button | ✅ On/off, light-cycle button | ❌ |
| Group control with M5X5 / M1X12 mains | ❌ | ❌ | ❌ | ✅ (see [AdjustableM5X5 lifts](#adjustablem5x5-lifts)) |
| Hold until release | ❌ (finite pulses) | ❌ (finite pulses) | ❌ (finite pulses) | ✅ (renewable `timed_move`, both routes) |
| BLE Pairing / Authentication | ❌ Not required | ❌ Not required | ❌ Not required | ❌ Not required |
| Tested on hardware | No | No | Motors, Flat, Memory 1, Zero G, Stop and the under-bed light | No |

## Choosing a profile

Each profile is its own bed type; there is no app choice inside a bed type.
Detection suggests the profile from the name and service (see each profile's
Setup). Entries 4.x saved as `nectar` or `mattressfirm` are saved as
`okin_7byte` and `okin_nordic`, the profiles they always ran; their entities and
unique IDs are unchanged.

The tables below come from the profile data.

<!-- generated:okin-5a-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### Profile summary

| Profile | Bed types | Transport | Writes | Wake, once per session |
|---|---|---|---|---|
| Nectar | `okin_7byte` | Okin | without response | none |
| Mattress Firm 900 / iFlex | `okin_nordic` | Nordic UART | with response | `09 05 0A 23 05 00 00`, `5A 0B 00 A5` (with response) |
| Sealy Posturematic (CB35) | `okin_cb35` | Nordic UART | without response | `5A 0B 00 A5` |
| DewertOkin ELEVATE | `star_elevate` | Nordic UART | without response | `5A 0B 00 A5` |

### Timing

Motor movement repeats at the entry's motor pulse count and delay, then sends
STOP. Massage and light commands are single writes unless listed here.

| Profile | Presets and memory recall | STOP | Light off |
|---|---|---|---|
| Nectar | 100 × 300 ms | once | once |
| Mattress Firm 900 / iFlex | 100 × 300 ms | once | 3 × 100 ms |
| Sealy Posturematic (CB35) | 2 × 300 ms | 3 × 300 ms | 3 × 100 ms |
| DewertOkin ELEVATE | once | once | n/a |
<!-- /generated -->


## Wire codec

Implemented once in `custom_components/adjustable_bed/codec/okin_5a.py`. Profiles
(`profiles/okin_5a.py`) decide which keys a bed sends, over which transport and
with which timing.

### Transports

<!-- generated:okin-5a-transports -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Transport | Service | Write | Notify | Profiles |
|---|---|---|---|---|
| Okin | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-52f9-8864-b1ab-3b3a8d65950b` | `62741625-52f9-8864-b1ab-3b3a8d65950b` | Nectar |
| Nordic UART | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | Mattress Firm 900 / iFlex, Sealy Posturematic (CB35), DewertOkin ELEVATE |
<!-- /generated -->

The Okin transport's notify characteristic is unused: no profile on it
subscribes.

> [!NOTE]
> Nectar beds share the OKIN service UUID with Okimat but use this seven-byte
> format, not Okimat's six-byte format. The commands are not interchangeable: if
> your bed is detected as the wrong type, change it in integration settings.

### Framing and checksum

Every frame starts with `5A`, ends with `A5` and carries no checksum. Profiles
send one frame shape, the key frame:

```text
5A 01 03 10 [page] [key] A5
```

- Seven bytes. It is the normal frame `5A 01 [32-bit word] A5` of the word
  `03 10 [page] [key]`.
- Page `30` holds the normal keys. Page `40` carries the Mattress Firm 900
  massage intensity keys; the CB35 sends its intensity keys on page `30`.

Two connection frames do not follow the key frame. A profile sends its frames
once per session, before its first command:

<!-- generated:okin-5a-connection -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Frame | Bytes (hex) | Sent by |
|---|---|---|
| Mattress Firm handshake | `09 05 0A 23 05 00 00` | Mattress Firm 900 / iFlex (1 of 2) |
| Wake / keep connected | `5A 0B 00 A5` | Mattress Firm 900 / iFlex (2 of 2), Sealy Posturematic (CB35), DewertOkin ELEVATE |
<!-- /generated -->

### Command encoders

Every action is one key frame. `n/a` marks an action the profile never sends.

#### Motors and STOP

<!-- generated:okin-5a-motors -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Nectar | Mattress Firm 900 / iFlex | Sealy Posturematic (CB35) | DewertOkin ELEVATE |
|---|---|---|---|---|
| Head up (ELEVATE actuator 1 up) | `5A 01 03 10 30 00 A5` | `5A 01 03 10 30 00 A5` | `5A 01 03 10 30 00 A5` | `5A 01 03 10 30 40 A5` |
| Head down (ELEVATE actuator 1 down) | `5A 01 03 10 30 01 A5` | `5A 01 03 10 30 01 A5` | `5A 01 03 10 30 01 A5` | `5A 01 03 10 30 41 A5` |
| Foot up (ELEVATE actuator 2 up) | `5A 01 03 10 30 02 A5` | `5A 01 03 10 30 02 A5` | `5A 01 03 10 30 02 A5` | `5A 01 03 10 30 42 A5` |
| Foot down (ELEVATE actuator 2 down) | `5A 01 03 10 30 03 A5` | `5A 01 03 10 30 03 A5` | `5A 01 03 10 30 03 A5` | `5A 01 03 10 30 43 A5` |
| Lumbar up | `5A 01 03 10 30 04 A5` | `5A 01 03 10 30 06 A5` | `5A 01 03 10 30 06 A5` | n/a |
| Lumbar down | `5A 01 03 10 30 07 A5` | `5A 01 03 10 30 07 A5` | `5A 01 03 10 30 07 A5` | n/a |
| Neck up | n/a | n/a | `5A 01 03 10 30 0A A5` | n/a |
| Neck down | n/a | n/a | `5A 01 03 10 30 0B A5` | n/a |
| Hips up (Head End Tilt cover) | n/a | n/a | `5A 01 03 10 30 08 A5` | n/a |
| Hips down (Head End Tilt cover) | n/a | n/a | `5A 01 03 10 30 09 A5` | n/a |
| Both actuators up | n/a | n/a | n/a | `5A 01 03 10 30 44 A5` |
| Both actuators down | n/a | n/a | n/a | `5A 01 03 10 30 45 A5` |
| STOP | `5A 01 03 10 30 0F A5` | `5A 01 03 10 30 0F A5` | `5A 01 03 10 30 0F A5` | `5A 01 03 10 30 0F A5` |
| Group interrupt | n/a | n/a | n/a | `5A 01 03 10 30 4F A5` |
<!-- /generated -->

#### Presets and memory

<!-- generated:okin-5a-presets -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Nectar | Mattress Firm 900 / iFlex | Sealy Posturematic (CB35) | DewertOkin ELEVATE |
|---|---|---|---|---|
| Flat | `5A 01 03 10 30 10 A5` | `5A 01 03 10 30 10 A5` | `5A 01 03 10 30 10 A5` | `5A 01 03 10 30 46 A5` |
| Zero-G | `5A 01 03 10 30 13 A5` | `5A 01 03 10 30 13 A5` | `5A 01 03 10 30 13 A5` | n/a |
| Anti-Snore | `5A 01 03 10 30 16 A5` | `5A 01 03 10 30 16 A5` | `5A 01 03 10 30 16 A5` | n/a |
| Lounge | `5A 01 03 10 30 11 A5` | `5A 01 03 10 30 17 A5` | `5A 01 03 10 30 17 A5` | n/a |
| TV | `5A 01 03 10 30 11 A5` | `5A 01 03 10 30 17 A5` | `5A 01 03 10 30 11 A5` | n/a |
| Incline | n/a | `5A 01 03 10 30 18 A5` | `5A 01 03 10 30 18 A5` | n/a |
| Memory 1 recall | `5A 01 03 10 30 1A A5` | n/a | `5A 01 03 10 30 1A A5` | n/a |
| Memory 2 recall | `5A 01 03 10 30 1B A5` | n/a | `5A 01 03 10 30 1B A5` | n/a |
<!-- /generated -->

#### Massage

<!-- generated:okin-5a-massage -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Nectar | Mattress Firm 900 / iFlex | Sealy Posturematic (CB35) | DewertOkin ELEVATE |
|---|---|---|---|---|
| Massage toggle (also head and foot toggles) | `5A 01 03 10 30 58 A5` | `5A 01 03 10 30 5A A5` | `5A 01 03 10 30 5A A5` | n/a |
| Massage on | `5A 01 03 10 30 58 A5` | `5A 01 03 10 30 52 A5` | `5A 01 03 10 30 52 A5` | n/a |
| Massage off | `5A 01 03 10 30 5A A5` | `5A 01 03 10 30 6F A5` | `5A 01 03 10 30 6F A5` | n/a |
| Massage mode step (wave) | `5A 01 03 10 30 59 A5` | `5A 01 03 10 30 59 A5` | `5A 01 03 10 30 59 A5` | n/a |
| Massage intensity up | n/a | `5A 01 03 10 40 60 A5` | `5A 01 03 10 30 60 A5` | n/a |
| Massage intensity down | n/a | `5A 01 03 10 40 63 A5` | `5A 01 03 10 30 61 A5` | n/a |
| Head massage strength up | n/a | n/a | `5A 01 03 10 30 60 A5` | n/a |
| Head massage strength down | n/a | n/a | `5A 01 03 10 30 61 A5` | n/a |
| Foot massage strength up | n/a | n/a | `5A 01 03 10 30 62 A5` | n/a |
| Foot massage strength down | n/a | n/a | `5A 01 03 10 30 63 A5` | n/a |
<!-- /generated -->

#### Lights

<!-- generated:okin-5a-lights -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Nectar | Mattress Firm 900 / iFlex | Sealy Posturematic (CB35) | DewertOkin ELEVATE |
|---|---|---|---|---|
| Light on | `5A 01 03 10 30 73 A5` | `5A 01 03 10 30 73 A5` | `5A 01 03 10 30 73 A5` | n/a |
| Light off | `5A 01 03 10 30 74 A5` | `5A 01 03 10 30 74 A5` | `5A 01 03 10 30 74 A5` | n/a |
| Light toggle (controller method; HA hides the button) | `5A 01 03 10 30 71 A5` | `5A 01 03 10 30 71 A5` | `5A 01 03 10 30 71 A5` | n/a |
| Light brightness up (controller method, no entity) | n/a | n/a | `5A 01 03 10 30 80 A5` | n/a |
| Light brightness down (controller method, no entity) | n/a | n/a | `5A 01 03 10 30 81 A5` | n/a |
| Light color change (controller method, no entity) | n/a | n/a | `5A 01 03 10 30 70 A5` | n/a |
<!-- /generated -->

#### StarCode frames

Of these frames, profiles send only the key frame (a normal frame) and the wake
request. The codec builds all of them for the standalone StarCode controllers:

<!-- generated:okin-5a-starcode -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Frame | Layout | Example |
|---|---|---|
| Normal | `5A 01 [32-bit word, big-endian] A5` | `5A 01 00 00 08 00 A5` |
| Setting | `5A E0 04 [parameter] [value] [value 2] [value 3] A5` | `5A E0 04 06 03 03 00 A5` |
| Position target | `5A F0 03 [axis] [target] 00 A5` | `5A F0 03 02 32 00 A5` |
| Request | `5A [code] 00 A5` | `5A B0 00 A5` |
| Clock | `5A 14 07 [seven field bytes] A5` | `5A 14 07 4A 07 10 04 0D 2D 1E A5` |
<!-- /generated -->

- [SleepSpa S9000AI (SLEEPSTAR)](sleepstar.md) sends every StarCode frame inside
  its CB37 transparent envelope.
- [Adjustable Comfort M1X12](starcode-m1x12.md) and
  [AdjustableM5X5](starcode-m5x5.md) send them in their StarCode dialect, which
  the Device Information manufacturer selects. AdjustableM5X5 sends no position
  target.
- The `box25_star` route of `sleepys_box25` and the `BOX25_STAR` selector of the
  [Sleepy's Elite app profile](sleepys.md#explicit-sleepys-elite-app-profile)
  send all but the clock over Nordic UART; see the
  [BOX25 protocol](sleepys.md#box25-protocol-nordic-uart).

Which words, parameters, axes, request codes and clock field order each one
sends is in its own guide.

### Responses

| Profile | Parser |
|---------|--------|
| Nectar, Mattress Firm 900 / iFlex | None: no subscription |
| Sealy Posturematic (CB35) | Subscribes to the Nordic UART notify characteristic. Massage status frames start with `A5 0B` (8 bytes or longer); they are logged and captured for diagnostics but not parsed into entities |
| Sealy Posturematic app | Massage timer, wave and head/foot strengths; raw anti-pinch status in protocol diagnostics |
| DewertOkin ELEVATE | Subscribes and forwards raw notifications; the analyzed apps assign them no semantic fields |

### STOP and release behavior

- Motor movement repeats its key, then sends STOP. The cleanup STOP uses a fresh
  cancel event so a pending stop request cannot suppress it.
- Presets and memory recall repeat their key, then send STOP; ELEVATE flat sends
  no STOP. Repeat counts are in the [timing table](#choosing-a-profile).
- STOP only lets a key go, so a position the box runs by itself runs on. A pressed
  Stop, also a single cover's, ends it as
  [Scheduling and cancellation](../COMMAND_LIFECYCLE.md#stop) describes:

| Bed | A pressed Stop sends | Read in |
|---|---|---|
| [AdjustableM5X5](starcode-m5x5.md), [Adjustable Comfort M1X12](starcode-m1x12.md) | STOP, then the interrupt `5A 01 03 10 30 1F A5` | `CB25BaseBleDevice.interruptMotor`, which the app sends before a light, massage or lift action |
| [Sleepy's BOX25 Star](sleepys.md) | The same two frames, then `5A F0 03 07 00 00 A5` while a position may run | `ControlCommand.voiceStop`, the spoken "stop" |
| DewertOkin ELEVATE lift | STOP, then its own interrupt `5A 01 03 10 30 4F A5` | `StarElevateBleDevice.interruptMotor`, which the apps send before another part of the group moves |
| Sealy Posturematic app | STOP twice, then the interrupt twice | The app's one-touch STOP, its spoken "stop" |
| [AdjustableM5X4](okin-nframe.md#adjustablem5x4) on a star box | Head up, then STOP, while a preset may run | The app has no interrupt: its `voiceStop` is STOP |
| Rize Contempo III, Jerome C3, Rize Clarity II, M-Firm 900, iFit, iFit Transformer, Power Bob Ultra, Rize Aviada | The same | The apps have no STOP key for the motors, and their spoken "stop" is the ordinary STOP |
| [SleepSpa](sleepstar.md), [Beyond Sleep](beyond-sleep.md) | The same | The apps have neither a STOP key nor an interrupt |
| Nectar, Mattress Firm | The same | No app report; the keys and the box are those of the Sealy Posturematic |
| Sealy Posturematic (CB35) | Head up, then STOP, while a preset may run | Proven on a bed; see [its Timing](#sealy-posturematic-cb35) |

### Vectors

`tests/sealy_vectors.py` and `tests/test_sealy.py` cover the Sealy app controls,
raw-parts clock formula, parser and captured-session execution.

`tests/okin_5a_vectors.py` freezes the earlier profiles' frames, and
`tests/test_okin_5a_vectors.py` checks each literal against the codec and each
profile's frames against its vectors. Each profile's vectors are
the frames its pre-v5 controller sent. No app was analyzed for the Nectar,
Mattress Firm and CB35 key frames; ELEVATE's frames match its apps (see
its [Evidence](#dewertokin-elevate)). The same file holds every StarCode frame
in the standalone StarCode controllers' vectors, by encoder, and the
same test rebuilds each one from its fields.

## Profiles

### Nectar

**Status:** Not yet tested (legacy seven-byte protocol)

These details apply only to the legacy seven-byte profile. The
[Nectar Move profile](okin-nframe.md#nectar-move-profile) uses the separate Okin CST
framing and actions. Do not interchange the command sets.

#### Setup

- The legacy protocol may be detected by a device name containing `nectar`
  (case-insensitive) with the Okin service UUID. That signal does not identify
  the Nectar Move app profile.
- Some Nectar bases advertise only as `OKIN-XXXXXX`. Those names are ambiguous
  with classic Okimat, seven-byte Nectar and newer CST controllers, so setup
  prompts for the Okin-family protocol. Choose **Nectar bed (Nectar Adjustable app)** under **Okin (other
  beds and remotes)** only for the seven-byte protocol.
- Select **Nectar Move · Okin** explicitly when setting up that app profile; shared
  advertisements and Device Information are not sufficient to choose it.
- The `62741523-...` OKIN service, `90311623-...` CSS service, and Nordic DFU
  service `00001530-...` are not sufficient by themselves to identify CST
  because RF ECO BT stair actuators share that GATT inventory. Choose the
  **Rize and Jordan's apps (and other Okin apps) · Okin** row only when the known base or app
  identity also corroborates CST. Device Information model `MEGAMAT MBZ`
  identifies RF ECO BT instead.
- No Bluetooth pairing is required.

#### Controls

- Massage control is global (no separate head/foot control): the massage, head
  and foot toggles all send Massage on. There are no intensity commands.
- Lights have separate on/off commands; HA hides the toggle button because
  discrete on/off exists.
- Memory 1 and 2 recall only; memory programming is not supported.

> [!NOTE]
> Earlier versions of the Nectar page listed no memory presets, no TV preset and
> no light toggle. The controller sends Memory 1/2 recall (`1A`/`1B`), TV with the
> Lounge key (`11`) and a light toggle (`71`). Those keys were absent from the
> earlier documented command list and are unverified on hardware.

#### Timing

See the [timing table](#choosing-a-profile).

#### Evidence

No app was analyzed for this profile. Nectar sends the frames the pre-v5
controller sent, from MaximumWorf's
[homeassistant-nectar](https://github.com/MaximumWorf/homeassistant-nectar).

### Mattress Firm 900 / iFlex

**Status:** Not yet tested

#### Setup

- Use this profile for iFlex / Nordic UART bases only. It uses the Nordic UART
  service rather than the OKIN service, so it is not confused with other Okin
  beds during detection.
- Detection: a device name starting with `iflex` (case-insensitive), or choose
  **Okin (other beds and remotes)**, then **Mattress Firm 900 or iFlex bed**.
- Initialization: the two connection frames in the
  [connection table](#framing-and-checksum), in that order, each followed by
  100 ms; the [profile summary](#choosing-a-profile) gives the write mode.

#### Controls

- There are no user-programmable memory positions. Instead the bed has five
  built-in presets: Flat, Zero-G, Anti-Snore, Lounge and Incline. The TV preset
  sends the Lounge key.
- Massage on sends massage level 1 (`52`); the toggle sends `5A`.
- Lumbar control is exposed as a separate Cover entity.
- The light-cycle button sends Light on.

Earlier documentation listed keys this profile does not send: massage level 2
(`53`), massage level 3 (`54`) and a light cycle (`70`) described as stepping
through brightness levels.

#### Timing

See the [timing table](#choosing-a-profile). From the earlier app disassembly
analysis, the app repeats a held button every 100 ms and sends stop twice (at
100 ms and 200 ms) after release.

#### Evidence

The MFirm 900 1.1.2 app
(`com.okin.bedding.rizemf900`) reaches only the Okin CST frame. That app uses a
14-byte CST format (`[0x0C, 0x02, motor_bytes(4), control_bytes(4), reserved(4)]`)
and detects devices by the name prefix `okin` (case-insensitive); see
[Okin CST](okin-nframe.md#okin-cst). This profile sends the frames the pre-v5
controller sent. The protocol was manually reverse-engineered by David
Delahoz in 2020 from the M900 app, with discovery from Zrau5454 in
[#50](https://github.com/kristofferR/ha-adjustable-bed/issues/50).

### Sealy Posturematic (CB35)

**App:** [Sealy Posturematic](https://play.google.com/store/apps/details?id=com.okin.sealy) v1.1.1, `com.okin.sealy`

**Status:** Tested (Sealy Element, ESPHome Bluetooth proxy, 2026-09)

Protocol version CB.35.22.01 ("star code new protocol"). The Android app is a
Flutter app with the protocol defined in a JSON asset; it is also on iOS (App
Store), developed by Star Seeds Co LTD (DewertOkin).

#### Setup

For a Sealy Posturematic bed with this receiver (a Bluetooth name starting
with `Star35`), use this profile: it is the one tested on a real bed, a Sealy
Element. A discovered `Star35` bed offers it as the detected receiver. To add the
bed yourself, choose **My app isn't listed, or I don't know**, then **Okin
(other beds and remotes)** and **Sealy Posturematic or DewertOkin Star bed**. The
[Sealy Posturematic app](#sealy-posturematic-app) row follows the newer app and
has not been tested yet.

- Detection: a `Star35*` name with Nordic UART; see [Name encoding](#name-encoding).
- Initialization: only the wake frame, followed by 100 ms; no Mattress Firm
  handshake. CB35 requires write without response (see the
  [profile summary](#choosing-a-profile)).
- The bed accepts only one BLE connection. While the Sealy app is open on a phone
  (including in the background) the bed stops advertising and the integration
  cannot connect.

##### Name encoding

| Signal | Value |
|--------|-------|
| Device name | Starts with `Star` (e.g., `Star352201011800`) |
| Name digits 4-5 | `35` distinguishes CB35 from BOX25 (`25`) |
| Service UUID | Nordic UART `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` |
| Manufacturer ID | 89 (OKIN) |
| Manufacturer Name (2A29) | `STAR` selects StarCode framing but is shared with BOX25 |

DewertOkin Star device names encode the protocol version: `Star` +
`[protocol digits]` + `[serial]`.

| Name | Digits 4-5 | Protocol | Bed Type |
|------|-----------|----------|----------|
| `Star352201011800` | `35` | CB.35.22.01 | CB35 (this profile) |
| `Star254202079996` | `25` | 25_42_02 | BOX25 (Sleepy's Elite) |

Both confirmed `Star25...` BOX25 devices from issues #372 and #413 return `STAR`
from Device Information characteristic `2A29`. The Adjustable Comfort M1X12 app
uses this value to choose StarCode command framing within its CB25 device
implementation; it does not prove the device is CB35. The integration therefore
uses the `25`/`35` digits in the advertised name and never rewrites a
high-confidence `Star25...` detection from the manufacturer string alone.

#### Controls

- Extra motors: neck and hips (the Head End Tilt cover).
- Separate head and foot massage strength; overall intensity sends the head keys.
- Light brightness and color are controller methods without entities.
- Massage on (Massage Open) is a controller method without an HA entity; the
  massage, head and foot toggles send the toggle key.
- The light-cycle button sends Light on.
- App protocol keys this profile does not send: head+foot up/down (`0C`/`0D`),
  the Read, Inverse, Work and Extension presets (`12`, `14`, `15`, `19`), wave up
  (`58`) and massage time switch (`6D`).

#### Timing

App timing: motor commands repeat every 300 ms while held; stop and massage
commands send 3 times (initial + 2 repeats at 300 ms). The integration's preset
and STOP repeats are in the [timing table](#choosing-a-profile).

A preset key on its own only *arms* the bed. The STOP burst is what commits the
move:

| Sent | Result on the bed |
|------|-------------------|
| Preset key x100 at 300 ms, then one STOP (the Nectar and Mattress Firm timing) | Bed sits armed for ~20 s, then moves |
| Preset key once, no STOP | Bed sits armed until the link drops, then moves |
| The profile's preset and STOP repeats from the [timing table](#choosing-a-profile) | Bed starts within a second (implemented) |

A preset that is already driving **ignores STOP** (three STOP x3 bursts during a
Flat had no effect). Any motor key interrupts it, the same as pressing a button
on the handset, so Stop, also a single cover's, sends one motor-key packet (Head
up) before STOP while a preset may still be in flight. Motor holds stop with STOP alone.

The interrupt window:

- Lasts 45 seconds after the last successfully transmitted preset packet, based
  on the reporter's approximately 30-second full travel.
- A successful motor-key write of a movement clears this window, even if later
  repeats are cancelled or fail. Cancellation during wake-up does not count as a
  transmitted movement command.
- Stop's own Head up does not clear it. The bed confirms no key, so a second Stop
  taps again in case the first tap was lost.
- The physical coordinator retains this window across BLE disconnects and
  controller recreation, including the default disconnect-after-command path.
  It is runtime state only, not persisted across integration reloads or Home
  Assistant restarts.
- The window estimates possible motion; it does not confirm that a preset is
  still running. Stop can therefore send the motor-key tap after an early
  completion, and sends STOP alone after the window expires.

The reporter observed no visible idle movement on their Sealy Element; this is
not a verified guarantee for every CB35 model. These timings and physical
observations come from that hardware report, not a newly verified APK analysis.

#### Notifications

See [Responses](#responses).

#### Evidence

Based on Sealy Posturematic 1.1.1
([#310](https://github.com/kristofferR/ha-adjustable-bed/issues/310)); the profile
sends the frames the pre-v5 controller sent.

### Sealy Posturematic app

**App:** [Sealy Posturematic](https://play.google.com/store/apps/details?id=com.okin.sealy) 1.1.3, `com.okin.sealy`

**Status:** Not yet tested

#### Setup

This row has not been tested on a real bed yet. If the bed's Bluetooth name
starts with `Star35`, the [Sealy Posturematic (CB35)](#sealy-posturematic-cb35)
profile has been tested on a Sealy Element, so choose that one unless you want
to help test this one.

Choose **Sealy Posturematic**, then the product printed on the bed: Element,
Ascent or Apex. Reconfigure changes that choice. Each physical bed keeps its
own choice when two entries are paired. A Bluetooth name beginning with
`star`, ignoring case without trimming, is an app candidate; it cannot select
a product. The app has no advertised-service or manufacturer scan filter.
Existing CB35 entries retain their tested release behavior; select this app
route explicitly to use the behavior described here.

#### Controls

Head, foot and combined movement, Flat, TV, zero gravity, anti-snore and two
memory slots are available. Save zero gravity, TV and memory slots use finite
held programming. Save and reset buttons ask for confirmation and offer no
held gesture. Element hides massage and light in its app screen, but its local
voice-result routes reach them, so these BLE controls remain available for all
three products. There are no additional axes, bed-side selectors, position
sliders, alarms, brightness or color controls.

<!-- generated:sealy-commands -->
| Control | Bytes |
|---|---|
| stop | `5A 01 03 10 30 0F A5` |
| head up | `5A 01 03 10 30 00 A5` |
| head down | `5A 01 03 10 30 01 A5` |
| feet up | `5A 01 03 10 30 02 A5` |
| feet down | `5A 01 03 10 30 03 A5` |
| both up | `5A 01 03 10 30 0C A5` |
| both down | `5A 01 03 10 30 0D A5` |
| flat | `5A 01 03 10 30 10 A5` |
| tv | `5A 01 03 10 30 11 A5` |
| zero g | `5A 01 03 10 30 13 A5` |
| anti snore | `5A 01 03 10 30 16 A5` |
| memory 1 | `5A 01 03 10 30 1A A5` |
| memory 2 | `5A 01 03 10 30 1B A5` |
| light toggle | `5A 01 03 10 30 71 A5` |
| light on | `5A 01 03 10 30 73 A5` |
| light off | `5A 01 03 10 30 74 A5` |
| massage toggle | `5A 01 03 10 30 5A A5` |
| massage on | `5A 01 03 10 30 52 A5` |
| massage off | `5A 01 03 10 30 6F A5` |
| massage timer | `5A 01 03 10 30 6D A5` |
| massage head up | `5A 01 03 10 30 60 A5` |
| massage head down | `5A 01 03 10 30 61 A5` |
| massage foot up | `5A 01 03 10 30 62 A5` |
| massage foot down | `5A 01 03 10 30 63 A5` |
| wave up | `5A 01 03 10 30 58 A5` |
| mode 0 | `5A 01 03 10 30 52 A5` |
| mode 1 | `5A 01 03 10 30 53 A5` |
| mode 2 | `5A 01 03 10 30 54 A5` |
| save zero g | `5A 01 03 10 30 90 A5` |
| save tv | `5A 01 03 10 30 92 A5` |
| save memory 1 | `5A 01 03 10 30 94 A5` |
| save memory 2 | `5A 01 03 10 30 95 A5` |
| reset | `5A 01 03 10 30 96 A5` |
| reset element | `5A 01 03 10 30 37 A5` |
| force flat | `5A 01 03 10 30 7E A5` |
| voice stop | `5A 01 03 10 30 1F A5` |
| voice head up | `5A 01 03 10 40 00 A5` |
| voice head down | `5A 01 03 10 40 01 A5` |
| voice feet up | `5A 01 03 10 40 02 A5` |
| voice feet down | `5A 01 03 10 40 03 A5` |
| initialize | `5A 0B 00 A5` |
| query massage | `5A B0 00 A5` |
| query anti pinch | `5A E0 00 A5` |
<!-- /generated -->

Massage controls advance head or foot strength, timer or wave. The mode control
uses the latest reported wave to choose its next command. The app's timer
labels and intensity marks do not prove absolute-setting values or hardware
limits, so these remain step controls. The light is a native on/off light;
commanded state is assumed, starts unknown and clears on disconnection.

#### Timing

<!-- generated:sealy-timing -->
| Operation | Behavior |
|---|---|
| Bed type | `sealy_posturematic` |
| Product choices | Element, Ascent, Apex |
| Movement refresh | 300 ms; single UI dispatch waits 50 ms |
| Ordinary and one-touch STOP | 2 writes, 300 ms apart |
| Massage toggle/on/off | 2 writes, 300 ms apart |
| Programming and non-Element reset | 6000 ms finite hold, then ordinary release |
| Element reset | Ordinary STOP twice, then one reset at 6000 ms |
| Startup | Initializer with response, subscribe, send local clock, query anti-pinch and massage after 100 ms |
| Normal write mode | Without response |
<!-- /generated -->

A finite movement or held preset always drains its two ordinary STOP cleanup
writes to its captured session with a fresh cancellation event. Replaced
clients never receive the old release. The app sends no automatic STOP
for app backgrounding, link loss, one-shot movement, or an anti-pinch status.
BLE write completion is transport delivery, not a hardware acknowledgement.
An explicit Stop in a sequential pair reconnects the selected physical beds
one at a time. A failed release of the other link prevents a second connection.

#### Notifications

Massage packets beginning `A5 0B` require at least three bytes. Remaining time
is the ceiling of the big-endian value at offsets 4 and 5 divided by 600;
missing bytes default to zero. The low nibble at offset 6 is wave, and offset 7
contains head in the low nibble and foot in the high nibble. Packets are
independent, with no suffix, checksum or declared-length validation.

`A5 0E` forwards status at offset 10, defaulting to zero. The value stays in
protocol diagnostics. The app's shared dialog flag and global command-admission
state are separate UI state, so the integration does not derive a hardware
lock or authentication requirement from the latest byte. Force flat is an
explicit confirmed extra. It does not claim an anti-pinch safety guarantee.

#### Services

Use the shared actions in [Actions and Automations](../SERVICES.md).

| Action | Fields | Behavior |
|--------|--------|----------|
| `hold_control` | `device_id`, `control`, `duration` (seconds), optional `side` | Hold a head, foot, combined or preset control; ordinary STOP release |
| `goto_preset` | `device_id`, `preset`, optional `duration` (seconds) and `side` | Recall memory 1 or 2, with ordinary STOP release |
| `save_preset` | `device_id`, `preset`, optional `side` | Save slot 1 or 2 with finite programming and release |
| `sync_clock` | `device_id` | Send Home Assistant's local time. The integration also sends it when connecting for normal operation. |
| `stop_all` | `device_id`, optional `side` | Ordinary STOP twice, then the app's one-touch STOP twice; does not promise interruption of every firmware preset |

#### Evidence

Command literals and public execution are checked in `tests/test_sealy.py` and
`tests/sealy_vectors.py`. The clock frame uses the app's local calendar order
and ISO weekdays, Monday 1 through Sunday 7, as defined by the
[Dart 3.11.5 VM](https://github.com/dart-lang/sdk/blob/3.11.5/sdk/lib/_internal/vm_shared/lib/date_patch.dart#L21-L28).
Physical behavior remains unverified.

### iFit

**App:** [iFit](https://play.google.com/store/apps/details?id=com.okin.ifit) 1.1 (3), `com.okin.ifit`

**Status:** Not yet tested

#### Setup

Choose **iFit app** and the bed's Bluetooth address. Setup can suggest iFit
when the Bluetooth device name starts with `iflex`, regardless of case. The
prefix is shared with other apps, so choose the app you use. The iFit hint
uses the device name and accepts any suffix.

The fixed layout has head, feet and legs controls. Massage and light controls
are included. No position, massage level, timer or light state is read back.
Multiple addresses can use Home Assistant's paired controls; no side selector
or single-address split behavior is established.

#### Controls

Ordinary motor actions refresh every 220 ms until the finite tap or renewable
hold ends. Presets are Flat, Zero G, Anti-snore, Lounge, Incline/Read, Inverse
and Stretch. The separate MAX buttons use the app's direct voice forwarding
commands; they are not angle targets and have no position confirmation.

Head/foot massage strength changes and three wave buttons are relative/actions,
with no invented numeric level or cycling order. Lighting has on, off and
toggle actions; its entity state is assumed from the last command.

<!-- generated:ifit-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Screen refresh |
|---|---|---|
| head_up | `5A 01 03 10 30 00 A5` | 220 ms |
| head_down | `5A 01 03 10 30 01 A5` | 220 ms |
| feet_up | `5A 01 03 10 30 02 A5` | 220 ms |
| feet_down | `5A 01 03 10 30 03 A5` | 220 ms |
| legs_up | `5A 01 03 10 30 04 A5` | 220 ms |
| legs_down | `5A 01 03 10 30 05 A5` | 220 ms |
| stop | `5A 01 03 10 30 0F A5` | none |
| flat | `5A 01 03 10 30 10 A5` | 250 ms |
| zero_g | `5A 01 03 10 30 13 A5` | 100 ms |
| inverse | `5A 01 03 10 30 14 A5` | 100 ms |
| anti_snore | `5A 01 03 10 30 16 A5` | 100 ms |
| lounge | `5A 01 03 10 30 17 A5` | 100 ms |
| incline | `5A 01 03 10 30 18 A5` | 100 ms |
| stretch | `5A 01 03 10 30 19 A5` | 100 ms |
| save_zero_g | `5A 01 03 10 30 23 A5` | none |
| save_anti_snore | `5A 01 03 10 30 26 A5` | none |
| save_lounge | `5A 01 03 10 30 27 A5` | none |
| save_incline | `5A 01 03 10 30 28 A5` | none |
| massage_wave_1 | `5A 01 03 10 30 52 A5` | 1000 ms |
| massage_wave_2 | `5A 01 03 10 30 53 A5` | 1000 ms |
| massage_wave_3 | `5A 01 03 10 30 54 A5` | 1000 ms |
| massage_head_up | `5A 01 03 10 30 60 A5` | 1000 ms |
| massage_head_down | `5A 01 03 10 30 61 A5` | 1000 ms |
| massage_foot_up | `5A 01 03 10 30 62 A5` | 1000 ms |
| massage_foot_down | `5A 01 03 10 30 63 A5` | 1000 ms |
| massage_off | `5A 01 03 10 30 6F A5` | 1000 ms |
| light_toggle | `5A 01 03 10 30 70 A5` | 250 ms |
| light_on | `5A 01 03 10 30 73 A5` | none |
| light_off | `5A 01 03 10 30 74 A5` | none |
| head_up_max | `5A 01 03 10 40 00 A5` | none |
| head_down_max | `5A 01 03 10 40 01 A5` | none |
| feet_up_max | `5A 01 03 10 40 02 A5` | none |
| feet_down_max | `5A 01 03 10 40 03 A5` | none |
| legs_up_max | `5A 01 03 10 40 04 A5` | none |
| legs_down_max | `5A 01 03 10 40 05 A5` | none |
<!-- /generated -->

#### Timing

Screen motor holds refresh immediately and every 220 ms. Inverse/Stretch and
preset holds refresh every 100 ms; massage holds every 1000 ms. Flat refreshes
at 250 ms and becomes a no-op after three seconds. Light holds toggle every
250 ms, changing to explicit off after three seconds on the position page or
one second on the massage page. Both light gestures are available as held
controls. Releasing or cancelling a screen hold ends refresh without a
trailing STOP. Physical stopping behavior remains unverified.

Native preset taps, MAX, explicit STOP and discrete light on/off use the direct
voice forwarding route: first write after 250 ms, three writes 250 ms apart.
Home Assistant sends the first STOP at once.
Light toggle uses one write after 250 ms. Speech recognition is not required.
The STOP action is distinct from releasing a held screen control. While a preset or
a MAX movement may run, it taps Head up first; see
[STOP and release behavior](#stop-and-release-behavior).

#### Memory

There are four writable named presets, not numbered memory slots:
Zero G, Anti-snore, Lounge and Incline/Read. A preset hold alone only recalls.
The Save buttons and `adjustable_bed.ifit_save_preset` hold Flat and the chosen
preset together, refreshing both commands for three seconds before the save
command. **This moves the bed before saving.** Releasing Flat clears the
programming latch; it is never retained for a subsequent action. Save
persistence and physical behavior are unverified.

#### Notifications

The profile sends startup `5A 0B 00 A5` once per connection without response,
then writes all controls with response. Both write properties on the Nordic
UART write characteristic are required. It does not enable notifications,
read the receive characteristic or await authentication. The wake frame's
purpose beyond connection initialization is unknown.

#### Services

- `hold_control`: the screen controls in the table, plus `light_position` and
  `light_massage`; releasing ends refresh.
- `ifit_save_preset`: `preset` is `zero_g`, `anti_snore`, `lounge` or `incline`;
  accepts `device_id` and optional paired `side`.
- `stop`: cancels the running action and sends the explicit STOP burst.

### DewertOkin ELEVATE

**App:** [Adjustable Comfort M1X12](https://play.google.com/store/apps/details?id=com.starcode.adjustablem1x12) 1.1.3, `com.starcode.adjustablem1x12`; [AdjustableM5X5](https://play.google.com/store/apps/details?id=com.starcode.abm5_5) 1.2.3, `com.starcode.abm5_5`

**Status:** Not yet tested

ELEVATE is a separate accessory, not a BOX25 bed variant, even though it uses the
same Nordic UART service and StarCode envelope. It always uses these Star frames;
there is no manufacturer-selected dialect.

#### Setup

- Detection: high-confidence automatic discovery requires the `ELEVATE*` name
  **plus** Nordic UART. Nordic UART by itself is intentionally not treated as a
  bed signature because many unrelated devices use it.
- Adjustable Comfort M1X12 lift groups require lifts set up as **Adjustable Comfort
  M1X12 app, Elevate lift**; see the
  [M1X12 guide](starcode-m1x12.md).
- Session: the analyzed apps enable RX notifications and then send the one-time
  keep-connected (wake) frame.
- Firmware characteristic check: the app's session also refuses a device without
  a readable firmware characteristic before it sends the wake frame. That check
  sends nothing to the device and released ELEVATE entries already work without
  it, so this controller does not add it as a new connection requirement.

#### Controls

- Actuator 1 and actuator 2 use the profile's head and foot rows, and both
  together the both-actuators row.
- Flat is a one-shot with no appended STOP.
- **Multiple devices:** the app uses one or two saved ELEVATE devices by sending
  the same command to each address. That is application-side fan-out, not a side
  selector or split-bed byte in this protocol.

#### Timing

The apps refresh a held command every 100 ms. Release cancels held repeats and
sends the shared STOP frame once.

A renewable hold (`timed_move` with `hold_owner` and `hold_generation`, see
[Renewable holds](../SERVICES.md#renewable-holds)) refreshes at the apps' 100 ms
on both routes, whatever the entry's **Movement per tap**, until its lease runs
out. Then STOP follows. A finite move on the default route keeps the entry's
pulse settings; the M1X12 variant always holds at the 100 ms sender interval.

#### Notifications

The apps log and de-duplicate notifications but assign them no semantic ELEVATE
state, so the integration exposes no position feedback; see
[Responses](#responses).

#### Services

##### AdjustableM5X5 lifts

This bed type is the one route for ELEVATE devices, including those used with
the AdjustableM5X5 app. That app's ELEVATE class sends exactly the frames above
(its P3 vectors are tested against this controller), so it is not a separate
profile.

Its group behavior follows the app:

- Select an ELEVATE entry as a lift on an [AdjustableM5X5](starcode-m5x5.md)
  main. An ELEVATE can also be the main and select up to three lifts in its own
  options, matching the app's restored main slot.
- `adjustable_bed.starcode_move_lifts` drives ELEVATE lifts with both-actuator
  up/down, one-shot flat and STOP. Before a group moves, each member receives
  the group interrupt frame.
- Ordinary ELEVATE movement or flat interrupts the rest of its group first.

#### Evidence

Based on `com.starcode.adjustablem1x12` 1.1.3 and
`com.starcode.abm5_5` 1.2.3. Command
direction and multi-device fan-out await real-hardware checks.

### M-Firm 900

**App** M-Firm 900 2.2 (16), `com.customatic.mf900`

**Status:** Not yet tested

#### Setup

Choose **M-Firm 900 app** in setup or Reconfigure and confirm the
Bluetooth address you control with the app. Close the app and wake the bed
for the connection check. The scanner that connects must have a recent raw
packet with a complete local name containing case-sensitive `iFlex`. The
receiver must expose one writable Nordic UART control characteristic. An
ESPHome proxy must support clearing its device's cached GATT services.

For a tandem bed with two receivers, which the app drives through its second
address slot, confirm and verify each receiver separately, then use
**Combine two beds**. Group controls need two ready Bluetooth connections and
send the same frame to each receiver. The massage switch and the presets you
save stay per receiver. Combining the beds sends no Flat or Massage off command,
unlike the app, which sends both when it adds the second receiver.

The separate [MFirm 900 - O app](okin-nframe.md#okin-cst)
uses Okin CST. The [Okin receiver](#mattress-firm-900--iflex) remains available
for existing Mattress Firm 900 / iFlex setups using the legacy commands.

#### Controls

- Back, foot and lumbar movement, six movement-to-limit buttons and explicit Stop.
- Flat, Zero gravity, Anti-snore, Lounge and Incline. Confirm a Save to overwrite
  Zero gravity, Lounge or Incline.
- A massage power switch, intensity steps and holds, and three massage waves.
  The switch shows the last power command Home Assistant sent until the link
  drops unexpectedly.
- **Cycle under-bed light** and **Turn off under-bed light**. Both are buttons.

<!-- generated:m-firm-900-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Lumbar up | `5A 01 03 10 30 06 A5` | 200 ms while held |
| Lumbar down | `5A 01 03 10 30 07 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Massage on | `5A 01 03 10 30 51 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Light cycle | `5A 01 03 10 30 70 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Lumbar up max | `5A 01 03 10 40 06 A5` | Once |
| Lumbar down max | `5A 01 03 10 40 07 A5` | Once |
| Massage up held | `5A 01 03 10 40 62 A5` | 200 ms while held |
| Massage down held | `5A 01 03 10 40 63 A5` | 200 ms while held |
| Massage up | `5A 01 03 10 40 60 A5` | Once |
| Massage down | `5A 01 03 10 40 61 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

Setup checks the characteristic without writing. Each runtime link gets a session
activation before its first control. Each write requests an ATT response when the
characteristic supports one and uses write without response otherwise. Intentional
disconnect attempts session teardown on the active link. A retained link must
reactivate before the next control.

Movement and massage intensity holds refresh every 200 ms within the 30-second
hold ceiling. Releasing or expiring a hold ends the refresh without sending a
frame. Explicit Stop sends one motor Stop frame. Limit, recall and confirmed Save
actions each send one frame.

#### Notifications

This profile uses no reads or subscriptions. Position, physical massage state
and the light's state and colour are unavailable.

#### Services

Use `adjustable_bed.timed_move` with `back`, `feet` or `lumbar`.
`adjustable_bed.hold_control` accepts `head_up`, `head_down`, `feet_up`,
`feet_down`, `lumbar_up`, `lumbar_down`, `massage_up_held` and
`massage_down_held`. Use `adjustable_bed.stop_all` for explicit Stop and
`adjustable_bed.press_confirmed` with a Save button.

#### Evidence

The commands and refresh timing come from M-Firm 900 2.2 (16). Receiver
compatibility, stock-app ATT mode and physical command effects still need
hardware testing.

### Rize Contempo III

#### Setup

Select **Rize Contempo III app** and confirm the Bluetooth address
you already control with that app. A recent Bluetooth packet must carry a
complete local name containing the case-sensitive text `iFlex`. That name
is shared with other receivers, so discovery leaves the app choice to you.
Setup verifies a single writable Nordic UART RX characteristic on the selected
receiver without sending any commands. The receiver can advertise without a
service UUID. If it advertises only a name with `iFlex` after another prefix,
start setup by app, as Home Assistant indexes name discovery by prefix.
If the receiver is reached through Home Assistant's native management backend,
select a Bluetooth proxy or another adapter supported by this profile.

#### Features

- Head, foot and lumbar movement, plus one-shot movement-to-limit actions
  for each direction and an explicit Stop.
- Flat, Anti-snore, Lounge, Zero gravity and Incline recalls. To overwrite Zero
  gravity, Incline or Lounge, use its separate confirmed Save action.
- Massage intensity up and down, separate held intensity controls, three
  waves and Massage off.
- Under-bed light toggle and off buttons. The app's toggle can cycle the
  light. The controls have no light state to read.
- To control two physical receivers together, confirm and verify the app on
  each receiver, then use **Combine two beds**. Group controls need two ready Bluetooth
  connections and send the same payload to each receiver independently. Save a preset from each side's
  device. Combining the beds sends no Flat or Massage off command.

#### Commands

<!-- generated:rize-contempo-iii-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Lumbar up | `5A 01 03 10 30 06 A5` | 200 ms while held |
| Lumbar down | `5A 01 03 10 30 07 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Light toggle | `5A 01 03 10 30 70 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Lumbar up max | `5A 01 03 10 40 06 A5` | Once |
| Lumbar down max | `5A 01 03 10 40 07 A5` | Once |
| Massage up held | `5A 01 03 10 40 62 A5` | 200 ms while held |
| Massage down held | `5A 01 03 10 40 63 A5` | 200 ms while held |
| Massage up | `5A 01 03 10 40 60 A5` | Once |
| Massage down | `5A 01 03 10 40 61 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

Held direction and held massage controls refresh every 200 ms. Releasing a
hold ends that stream. The native card waits for a 500 ms direction press
before starting it. Explicit Home Assistant movement actions run for a bounded
duration. Stop sends its own command and cancels any current movement. Recalls,
confirmed saves, movement-to-limit actions and accessory button presses send
one frame each.

A qualified live link gets an activation request before user commands. When
Home Assistant intentionally closes an active link, it attempts the teardown
request on that same link. If the link remains open, Home Assistant reactivates
it before accepting another command. A lost link cannot carry teardown. The
write mode follows the current characteristic's properties, preferring a write
with response when supported.

#### Notifications

There are no subscriptions, position reads or accessory state entities for
this profile. The app forwards raw callback bytes without assigning bed
state to them.

#### Services

Use the shared `adjustable_bed.timed_move`, `adjustable_bed.hold_control` and
`adjustable_bed.stop_all` actions for movement. Held direction keys use
`head`, `feet` and `lumbar` with `_up` or `_down`. The massage hold keys are
`massage_up_held` and `massage_down_held`. Use the confirmed button action
for a named Save.

#### Evidence

Command bytes and refresh timing come from the Rize Contempo III Android
app `com.ark.customatic.rize` 3.1 (9). Receiver properties, effects of the
commands, and two-receiver behavior still need hardware verification.

### Rize Clarity II

**App** Rize Clarity II 2.2 (7), `com.customatic.rize.clarity2`

**Status:** Not yet tested

#### Setup

Choose **Rize Clarity II app** in setup or Reconfigure and confirm
the receiver's Bluetooth address in the app. Close the app and wake the bed
before running the connection check. Home Assistant needs a recent packet
with a complete local name containing `iFlex` with that capitalization, and
a live writable Nordic UART control characteristic. A Bluetooth proxy must
support clearing its cached service table. [Rize Clarity II - O](okin-nframe.md#okin-cst)
uses a different protocol. Select the Clarity II profile manually.

#### Controls

- Back and feet movement, four movement-to-limit buttons and explicit Stop.
- Flat, Zero gravity, Anti-snore, Lounge and Incline. Separate confirmed
  Save buttons overwrite Zero gravity, Incline and Lounge.
- Global massage intensity steps, held intensity controls, three waves
  and Massage off.
- Under-bed light toggle and a separate Off button.
- Configure each physical receiver before using **Combine two beds**.
  Commands for Both need two qualified links. Save from each side's device.

<!-- generated:rize-clarity-ii-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Massage up held | `5A 01 03 10 30 66 A5` | 200 ms while held |
| Massage down held | `5A 01 03 10 30 67 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Massage up | `5A 01 03 10 30 60 A5` | Once |
| Massage down | `5A 01 03 10 30 61 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Light toggle | `5A 01 03 10 30 70 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

Held movement and massage refresh every 200 ms within a bounded duration.
Releasing a hold ends the refresh. Explicit Stop sends one frame. Recalls,
confirmed saves, movement-to-limit and discrete accessory controls also send
one frame each. A qualified link gets an activation request before its first
command. An intentional disconnect attempts teardown on that link. If the
link stays open, Home Assistant reactivates it before accepting another command.

#### Notifications

The app provides no position, massage or light feedback. This profile uses
no GATT reads or subscriptions.

#### Services

Use `adjustable_bed.timed_move` with `back` or `feet`. The
`adjustable_bed.hold_control` keys are `head_up`, `head_down`, `feet_up`,
`feet_down`, `massage_up_held` and `massage_down_held`. Use
`adjustable_bed.stop_all` for explicit Stop and `adjustable_bed.press_confirmed`
to save a named position.

#### Evidence

The command bytes and schedules come from the signed Rize Clarity II
Android app `com.customatic.rize.clarity2` 2.2 (7). Receiver behavior,
Bluetooth write mode and two-receiver operation still need hardware testing.

### Jerome C3

**App:** Jerome's C3 1.8 (7), `com.customatic.jeromesContempo3`

**Status:** Not yet tested

#### Setup

Choose **Jerome's C3 app** in setup or **Reconfigure** and confirm the
Bluetooth address you already control with that app. Close the app and wake the
bed before verification. Home Assistant checks for a recent complete local
name containing case-sensitive `iFlex` and a live writable Nordic UART RX on
that address. ESPHome proxies must support clearing the receiver's service
cache. This is a manual app choice. [Customatic Jerome's C](okin-nframe.md#customatic-jeromes),
[Support](okin-nframe.md#okin-cst), [Jerome's Adjustable Base](richmat.md#jeromes-adjustable-base)
and [Jerome's power base](richmat.md#jeromes-power-base) have their own
setup choices.

For tandem operation, verify both receivers independently before using
**Combine two beds**. Both needs two ready links and sends separately to
each receiver. Combining the beds leaves their positions and massage settings
as they are. Save a named preset from each side's device.

#### Controls

- Head, foot and lumbar movement, movement-to-limit buttons and explicit Stop.
- Flat, Zero gravity, Anti-snore, Lounge and Incline. Separate confirmed Save
  buttons overwrite Zero gravity, Incline and Lounge.
- A Massage switch, intensity steps, held intensity controls and three waves.
  The switch shows the last on or off command Home Assistant sent. On a combined
  bed, the parent switch controls both receivers and shows unknown until both
  have the same commanded state.
- Under-bed light toggle and off. The receiver provides no position, light or
  massage feedback.

<!-- generated:jerome-c3-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Lumbar up | `5A 01 03 10 30 06 A5` | 200 ms while held |
| Lumbar down | `5A 01 03 10 30 07 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Light toggle | `5A 01 03 10 30 70 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Lumbar up max | `5A 01 03 10 40 06 A5` | Once |
| Lumbar down max | `5A 01 03 10 40 07 A5` | Once |
| Massage up held | `5A 01 03 10 40 62 A5` | 200 ms while held |
| Massage down held | `5A 01 03 10 40 63 A5` | 200 ms while held |
| Massage up | `5A 01 03 10 40 60 A5` | Once |
| Massage down | `5A 01 03 10 40 61 A5` | Once |
| Massage on | `5A 01 03 10 30 51 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

The held lift and massage controls refresh every 200 ms. Releasing a hold
ends the refresh on its original link. Explicit Stop sends the lift-stop
frame. Each Massage switch action, recall and movement-to-limit button sends
once per receiver.

#### Services

Use `adjustable_bed.timed_move` with `head`, `feet` or `lumbar`, and
`adjustable_bed.hold_control` with the corresponding `_up` or `_down` key
or with `massage_up_held` or `massage_down_held`. Use
`adjustable_bed.stop_all` for explicit Stop and `adjustable_bed.press_confirmed`
for the named Save buttons.

#### Evidence

Based on the Jerome's C3 Android app 1.8 (7). Receiver behavior, Bluetooth write
mode and tandem operation still need hardware testing.

### Power Bob Ultra

**App** Power Bob Ultra 1.1 (5), `com.customatic.milea`

**Status:** Not yet tested

#### Setup

Choose **Power Bob Ultra app** and confirm the Bluetooth address
shown for the receiver you control in that app. Disconnect the app and wake
the bed for verification. The Bluetooth path must have a recent packet with
a complete local name containing the case-sensitive text `iFlex`, and the
receiver must expose a live writable Nordic UART control characteristic.
An ESPHome Bluetooth proxy needs support for clearing the receiver's cached
GATT services. For POWER BOB ULTRA-O, Power Bob Base or HHC Power Bob,
choose the setup for the app you use.

#### Controls

- Head and feet movement, four movement-to-limit buttons and explicit Stop.
- Flat, Zero gravity, Anti-snore and Lounge. Confirm **Save Zero gravity**
  or **Save Lounge** on the individual receiver to replace that preset.
- Separate head and foot massage intensity steps and holds, massage on/off
  and three waves.
- Under-bed light on/off and a separate color-cycle button.
- Set up both receivers individually before using **Combine two beds**.
  Both requires a qualified link to each receiver.

<!-- generated:power-bob-ultra-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Massage head up held | `5A 01 03 10 30 66 A5` | 200 ms while held |
| Massage head down held | `5A 01 03 10 30 67 A5` | 200 ms while held |
| Massage foot up held | `5A 01 03 10 30 68 A5` | 200 ms while held |
| Massage foot down held | `5A 01 03 10 30 69 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Massage head up | `5A 01 03 10 30 60 A5` | Once |
| Massage head down | `5A 01 03 10 30 61 A5` | Once |
| Massage foot up | `5A 01 03 10 30 62 A5` | Once |
| Massage foot down | `5A 01 03 10 30 63 A5` | Once |
| Massage on | `5A 01 03 10 30 51 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Light color | `5A 01 03 10 30 70 A5` | Once |
| Light on | `5A 01 03 10 30 73 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

Hold a lift direction on the native card to start movement. Lift and massage
holds send a refresh every 200 ms within a bounded duration. Releasing the
gesture ends its refresh. Stop sends a separate lift command. Each preset,
confirmed save, movement-to-limit and discrete accessory operation sends one
frame per target. The session opens after link qualification and attempts
teardown on that same link before intentional disconnect. Connecting a
second receiver sends only its session activation.

#### Notifications

The profile makes no GATT reads or subscriptions. Light and massage on/off
display the last command sent as assumed state. No position, color or
massage intensity is read from the receiver.

#### Services

Use `adjustable_bed.timed_move` with `head` or `feet`. The
`adjustable_bed.hold_control` keys are `head_up`, `head_down`, `feet_up`,
`feet_down`, `massage_head_up_held`, `massage_head_down_held`,
`massage_foot_up_held` and `massage_foot_down_held`. Use
`adjustable_bed.stop_all` for explicit Stop and `adjustable_bed.press_confirmed`
to save a named position.

#### Evidence

The signed Power Bob Ultra Android app supplies the control frames,
the session requests and the hold schedule. Receiver identity and write
mode, physical response after a hold or Stop, tandem behavior, preset
persistence and accessory effects remain to be verified on hardware.

### iFit Transformer

**App:** iFit Transformer 1.0 (4), `com.customatic.beddingworld.iFit`, and the older
1.0 (2), `com.rle.beddingworld.iFit`. Both send the same commands and share one
setup choice.

**Status:** Not yet tested

#### Setup

Choose **iFit Transformer app** and confirm the Bluetooth address shown for the
receiver you control in that app. Setup also offers it for a receiver whose
complete local name contains the case-sensitive text `iFlex`, beside the other
apps that share the name. Disconnect the app and wake the bed for verification.
The receiver must expose a live writable Nordic UART control characteristic. An
ESPHome Bluetooth proxy needs support for clearing the receiver's cached GATT
services.

[iFit](#ifit) is another app with the same keys and other timing. Choose the
one you use.

#### Controls

- Head, feet and legs movement, six movement-to-limit buttons and explicit Stop.
- Flat, Zero gravity, Anti-snore, Lounge, Incline, Inverse and Stretch. Confirm
  **Save Zero gravity**, **Save Incline** or **Save Lounge** on the individual
  receiver to replace that preset.
- Head and foot massage intensity steps and holds, three waves and massage off.
  Holding a step in the app sends another command than tapping it, so the holds
  are separate buttons.
- Under-bed light on/off and a separate toggle button.
- Set up both receivers individually before using **Combine two beds**.

<!-- generated:ifit-transformer-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Head up | `5A 01 03 10 30 00 A5` | 200 ms while held |
| Head down | `5A 01 03 10 30 01 A5` | 200 ms while held |
| Feet up | `5A 01 03 10 30 02 A5` | 200 ms while held |
| Feet down | `5A 01 03 10 30 03 A5` | 200 ms while held |
| Legs up | `5A 01 03 10 30 04 A5` | 200 ms while held |
| Legs down | `5A 01 03 10 30 05 A5` | 200 ms while held |
| Massage head up held | `5A 01 03 10 30 66 A5` | 200 ms while held |
| Massage head down held | `5A 01 03 10 30 67 A5` | 200 ms while held |
| Massage foot up held | `5A 01 03 10 30 68 A5` | 200 ms while held |
| Massage foot down held | `5A 01 03 10 30 69 A5` | 200 ms while held |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Inverse | `5A 01 03 10 30 14 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Stretch | `5A 01 03 10 30 19 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Massage head up | `5A 01 03 10 30 60 A5` | Once |
| Massage head down | `5A 01 03 10 30 61 A5` | Once |
| Massage foot up | `5A 01 03 10 30 62 A5` | Once |
| Massage foot down | `5A 01 03 10 30 63 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Light toggle | `5A 01 03 10 30 70 A5` | Once |
| Light on | `5A 01 03 10 30 73 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up max | `5A 01 03 10 40 00 A5` | Once |
| Head down max | `5A 01 03 10 40 01 A5` | Once |
| Feet up max | `5A 01 03 10 40 02 A5` | Once |
| Feet down max | `5A 01 03 10 40 03 A5` | Once |
| Legs up max | `5A 01 03 10 40 04 A5` | Once |
| Legs down max | `5A 01 03 10 40 05 A5` | Once |
| Session activation | `5A 0B 00 A5` | On the qualified live link |
| Session teardown | `5A 0D 00 A5` | Before intentional close |
<!-- /generated -->

#### Timing

Hold a lift direction on the native card to start movement. Lift and massage
holds repeat at the interval in the table. Letting go ends the repeats and sends
nothing. Stop sends the separate lift command, which the app sends only for the
spoken word "stop". The movement-to-limit buttons are also voice commands in the
app. Presets and the other buttons send one frame.

Connecting a second receiver sends only its session activation. The app also
sends Massage off and Flat at that moment, which can move a bed nobody touched.

#### Notifications

The profile makes no GATT reads or subscriptions. The light shows the last
command sent as assumed state. The toggle inverts that state when it is known.

#### Services

Use `adjustable_bed.timed_move` with `head`, `feet` or `legs`. The
`adjustable_bed.hold_control` keys are the lift directions and the four
`massage_*_held` rows of the table. Use `adjustable_bed.press_confirmed` to save
a named position.

#### Evidence

Based on iFit Transformer 1.0 (4) and 1.0 (2). Which part each motor moves, and
whether the bed stops as soon as the repeats end, remain to be verified on hardware.

### Rize Aviada

#### Setup

Select **Rize Aviada app** and confirm the Bluetooth address that the app
already controls. Close the app after checking the address. Setup checks the
receiver without sending control or session frames.

The selected Bluetooth source must report a recent raw advertisement containing
the Nordic UART service UUID. The connection must expose one writable Nordic
UART RX characteristic. Use an ESPHome Bluetooth proxy that reports raw
advertisements and can clear its cached GATT table. For a tandem bed with two
receivers, set up and verify each address separately, then use **Combine two beds**.
For the Rize Aviada - O app, select its
[Okin CST route](okin-nframe.md#okin-cst).

#### Features

- The combined controls require both receivers to be connected at the same
  time. Commands go to the left receiver, then the right.
  Each side also has its own controls.
- Head, Foot and Legs controls send one start and release after the requested
  time. Legs is the third lift axis labeled Leg in the app.
  Stop ends an active hold and can send a lift stop on a current connection.
- Flat, Anti-snore, Lounge, Zero gravity and Incline recall. Zero gravity,
  Lounge and Incline have separate confirmed Save actions. The Reset lift
  presets button is disabled by default and requires confirmation.
- Start massage, three massage waves, Massage off and two ways to adjust
  intensity. Hold-to-repeat buttons refresh every 200 ms during a hold.
- Under-bed light toggle and off. The receiver provides no light, massage or
  position feedback on this route.

#### Commands

<!-- generated:rize-aviada-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Bytes | Timing |
|---|---|---|
| Stop | `5A 01 03 10 30 0F A5` | Once |
| Flat | `5A 01 03 10 30 10 A5` | Once |
| Zero g | `5A 01 03 10 30 13 A5` | Once |
| Anti snore | `5A 01 03 10 30 16 A5` | Once |
| Lounge | `5A 01 03 10 30 17 A5` | Once |
| Incline | `5A 01 03 10 30 18 A5` | Once |
| Save zero g | `5A 01 03 10 30 23 A5` | Once |
| Save lounge | `5A 01 03 10 30 27 A5` | Once |
| Save incline | `5A 01 03 10 30 28 A5` | Once |
| Reset lift presets | `5A 01 03 10 30 37 A5` | Once |
| Massage wave 1 | `5A 01 03 10 30 52 A5` | Once |
| Massage wave 2 | `5A 01 03 10 30 53 A5` | Once |
| Massage wave 3 | `5A 01 03 10 30 54 A5` | Once |
| Massage head up | `5A 01 03 10 30 60 A5` | Once |
| Massage foot up | `5A 01 03 10 30 62 A5` | Once |
| Massage off | `5A 01 03 10 30 6F A5` | Once |
| Light toggle | `5A 01 03 10 30 70 A5` | Once |
| Light off | `5A 01 03 10 30 74 A5` | Once |
| Head up | `5A 01 03 10 40 00 A5` | Once per lift hold |
| Head down | `5A 01 03 10 40 01 A5` | Once per lift hold |
| Feet up | `5A 01 03 10 40 02 A5` | Once per lift hold |
| Feet down | `5A 01 03 10 40 03 A5` | Once per lift hold |
| Legs up | `5A 01 03 10 40 04 A5` | Once per lift hold |
| Legs down | `5A 01 03 10 40 05 A5` | Once per lift hold |
| Massage up held | `5A 01 03 10 40 60 A5` | Once on tap, or every 200 ms while held |
| Massage down held | `5A 01 03 10 40 61 A5` | Once on tap, or every 200 ms while held |
| Massage up | `5A 01 03 10 40 62 A5` | Once |
| Massage down | `5A 01 03 10 40 63 A5` | Once |
| Massage intensity release | `5A 01 03 10 30 6C A5` | Before a tap or after a hold |
| Session open | `5A 0B 00 A5` | On the qualified live link |
| Session close | `5A 0D 00 A5` | Before intentional disconnect |
<!-- /generated -->

#### Timing and Behavior

A lift command sends one start and one lift release on the same live connection.
A massage hold sends its own release when it ends. A short press of a
hold-to-repeat massage button sends the release before the intensity key, in
app order. Start massage increases head intensity, increases foot intensity and starts
Wave 1 in that order.
Native holds are limited to 10 seconds. After a disconnect, reconnect before
using an explicit Stop.

#### Home Assistant

Use the Head, Foot and Legs covers or the `adjustable_bed.timed_move` and
`adjustable_bed.hold_control` actions for movement. Use `adjustable_bed.stop_all`
for an explicit lift stop and the confirmed buttons to save named presets or
reset lift presets.

#### Evidence

Command bytes and control timing come from Rize Aviada
`com.ark.customatic.rize.leg` 2.5 (6). Receiver behavior and the app's effective
ATT write mode still need hardware verification.

### Sleep Spa Technology

**App:** [Sleep Spa Technology](https://play.google.com/store/apps/details?id=com.dot.bedding.sleepspa.sleep_spa) 1.3.8, `com.dot.bedding.sleepspa.sleep_spa`

**Status:** Not yet tested on hardware

#### Setup

Choose **Sleep Spa Technology (S5000 / S9000)** and select your layout.
S5000 shows head, foot and lumbar controls. S9000 and S9000AI add neck where
the receiver supports it. ELEVATE uses just head and foot. Enter the Bluetooth
name shown for the receiver. The shared STAR, SMARTBED and ELEVATE names can
also appear under other apps in the picker.
For initial setup with the CB24 DOT manufacturer selector, Home Assistant
needs a scanner that supplies the raw packet containing the local name and
selector together. CB24 names with a supported suffix can be selected by name.

The current Sleep Spa phone app offers fresh setup for F23 and STAR254201/202
on S5000 and S9000. Its saved-device path also recognizes J47, CB25Star, CB24,
CB37, kneading and ELEVATE. Home Assistant can select a matching receiver
directly. For STAR254255/256/257, choose **Sleep Spa Technology (1.3.7)**
in Advanced during setup or reconfiguration if you use the older F23 route.
The default follows the current receiver selection. S9000AI here uses the
bed controls of a matching receiver.

Sleep Spa uses Nordic UART with writes without response. CB25 and ELEVATE also
require the Software Revision characteristic (2A28). On CB25 the optional
Manufacturer Name (2A29) selects StarCode when its lowercased value is
`star`. Other values use the bitmap commands. CB24 uses bitmap and ELEVATE
uses StarCode. CB37 has its own command format and configuration pages. It
requires the UART writer and subscribes when the receive characteristic is present.

#### Controls

| Receiver | Controls |
| --- | --- |
| CB24 | Individual movement, Flat and STOP. Incoming reports show bed light, massage and alarm state. |
| CB37 | Individual movement, Flat, STOP and RGB light. S5000 also has massage power, levels, modes and timer. |
| ELEVATE | Head and foot movement, Flat and STOP. |
| CB25Star and CB254202 | Individual movement and position targets, Flat and named presets, two programmable memory slots and RGB light. S5000 uses normal massage. S9000/S9000AI have sonic massage whose intensity steps use the receiver's latest reported levels. |
| F23, J47 and kneading | The CB25 position and preset controls, with direct sonic intensity on S9000/S9000AI. These layouts add USB, Bluetooth input, held speaker volume, white noise and equalizer settings. The Bluetooth input button checks the current input before exiting USB or noise. |

To overwrite memory 1 or 2, select **Save** on the card and confirm. In an
automation, use [`adjustable_bed.save_preset`](../SERVICES.md#movement-and-memory)
with `confirmed: true`. Recalling a saved position needs no confirmation.

CB25Star and CB254202 read the current sonic massage levels when needed and
refresh them before reusing a level after an adjustment. For CB37 brightness,
use **Refresh light** while the bed displays a custom color. After choosing a
preset color or starting a cycle, refresh again before adjusting brightness.
If the reply exactly matches an earlier brightness command for a different
color, reconnect and refresh so the old command cannot restore that color.

<!-- generated:sleep-spa-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | StarCode | Bitmap |
|---|---|---|
| Head up | `5A 01 03 10 30 00 A5` | `05 02 00 00 00 01 00` |
| Head down | `5A 01 03 10 30 01 A5` | `05 02 00 00 00 02 00` |
| Foot up | `5A 01 03 10 30 02 A5` | `05 02 00 00 00 04 00` |
| Foot down | `5A 01 03 10 30 03 A5` | `05 02 00 00 00 08 00` |
| Lumbar up | `5A 01 03 10 30 04 A5` | `05 02 00 00 00 10 00` |
| Lumbar down | `5A 01 03 10 30 05 A5` | `05 02 00 00 00 20 00` |
| Neck up | `5A 01 03 10 30 08 A5` | `05 02 00 00 00 40 00` |
| Neck down | `5A 01 03 10 30 09 A5` | `05 02 00 00 00 80 00` |
| STOP | `5A 01 03 10 30 0F A5` | `05 02 00 00 00 00 00` |
| Flat | `5A 01 03 10 30 10 A5` | `05 02 08 00 00 00 00` |
| Zero g | `5A 01 03 10 30 13 A5` | `05 02 00 00 10 00 00` |
| Anti snore | `5A 01 03 10 30 16 A5` | `05 02 00 00 80 00 00` |
| Reading | `5A 01 03 10 30 17 A5` | `05 02 00 00 20 00 00` |
| Tv | `5A 01 03 10 30 11 A5` | `05 02 00 00 40 00 00` |
| Memory 1 | `5A 01 03 10 30 1A A5` | `05 02 00 01 00 00 00` |
| Memory 2 | `5A 01 03 10 30 1B A5` | `05 02 00 04 00 00 00` |
| Save zero g | `5A 01 03 10 30 90 A5` | `05 02 08 00 10 00 00` |
| Save reading | `5A 01 03 10 30 91 A5` | `05 02 08 00 20 00 00` |
| Save tv | `5A 01 03 10 30 92 A5` | `05 02 08 00 40 00 00` |
| Save memory 1 | `5A 01 03 10 30 94 A5` | `05 02 08 01 00 00 00` |
| Save memory 2 | `5A 01 03 10 30 95 A5` | `05 02 08 04 00 00 00` |
| Reset saved positions | `5A 01 03 10 30 96 A5` | `05 02 88 00 00 00 00` |
| Massage on | `5A 01 03 10 30 58 A5` | `05 02 00 08 00 00 00` |
| Massage off | `5A 01 03 10 30 6F A5` | `05 02 02 00 00 00 00` |

| Callback | Frames in order |
|---|---|
| Wake | `5A 0B 00 A5` |
| F23-family color cycle | `5A 01 03 10 30 70 A5` → `5A 01 03 10 30 0F A5` |
| CB25Star and CB254202 color cycle | Two cycle keys, followed by the active STOP |
| Special CB25 RGB mode | 35 copies of `05 02 00 02 00 04 00` in bitmap mode |
| Modern sonic page refresh | `5A B0 00 A5` → `5A E0 00 A5` → `5A E0 00 A5` |
| Old sonic page refresh | `5A B0 00 A5` → `5A E0 00 A5` |
| Sonic mode or frequency follow-up | `5A B0 00 A5` → `5A E0 00 A5` |
| Play USB audio | `5A 01 03 10 50 03 A5` → `5A 01 03 10 30 0F A5` → `5A B0 00 A5` → `5A E0 00 A5` |
| Advanced alarm query | `5A C0 00 A5` |
| CB37 configuration, first page | `2A 00 00 05 81 09 01 FF FF 00 00 22 25 12 4B` |
| CB37 software version | `2A 00 00 05 82 00` |
| CB37 Flat | `AA 00 00 01 03 01 09` |
| CB37 STOP | `AA 00 00 01 02 00` |
| CB37 light and massage queries | `2A 00 00 04 81 00` / `2A 00 00 02 81 01 01` |
| CB37 cycle light color | `AA 00 00 04 02 03 01 01 01` |
<!-- /generated -->

#### Timing

CB24, CB25 and ELEVATE repeat held motion at 100 ms intervals and release it
with the receiver's STOP. CB37 sends one start and one STOP when the hold
ends. Home Assistant uses **Movement per tap** to bound a cover tap. CB25
preset saves and reset use at most 55 eligible ticks and require confirmation.
The long-name CB25 RGB mode correction uses up to 35 ticks without a release
frame. The sleep layout can correct the light mode after a status report.

F23, J47 and kneading send a clock on connect. On StarCode the keep frame comes
first. CB37 requests configuration, sets the clock and requests the version.
It also retries the first configuration page once after 12 seconds.

#### Notifications

CB25 position replies report percentages. The selected layout determines
which motors appear. J47 also reports the model independently of the layout.
Light, massage, alarm and speaker replies update their controls and sensors.
CB37 reports configuration pages, light, massage and alarm state. ELEVATE's
notifications contain no decoded actuator feedback.

#### Services

Use [Set alarm](../SERVICES.md#set_alarm) with `enabled` and a local
`time`. Advanced alarms repeat daily. Slot 1 is Sleep and slot 2 is Wake Up.
On S5000, choose white or off for `light_color` and a level or off for
`massage_mode`. S9000/S9000AI offer the palette, normal and acoustic
massage modes, and sound. The available sound is `music_3` (DeepSleep) on the
default list, or `music_1` (Grey) and `music_2` (White) on revisions 150–199.
Alarm durations are 10, 20 or 30 minutes. Supply `confirm_custom_position`
when selecting an alarm that moves the bed. Home Assistant checks the
receiver's current alarm table before changing a slot. Turning off an alarm
preserves the latest settings the receiver has reported when the write starts.
A missing or incomplete reply prevents a write.

STAR254201/202 use the ordinary Wake Up alarm on S5000, and on S9000 outside
revisions 150–199. Omit `slot` for that alarm. In the revision range, S9000
offers the advanced Wake Up alarm in slot 2. S9000AI offers both advanced
slots in that range.

Use `hold_control` for the physical motors. On F23, J47 and kneading,
S9000/S9000AI also support held `volume_up` and `volume_down`.

#### Evidence

Based on Sleep Spa Technology 1.3.7 and 1.3.8.

## Notes

- An ESPHome write timeout ends the current Rize Aviada or Contempo III
  command. A new connection waits for the original proxy to confirm that the
  bed disconnected.
- Nectar and Mattress Firm 900 are Okin beds; see the
  [brand lookup](../SUPPORTED_ACTUATORS.md).
- Generic `OKIN-XXXXXX` names require user confirmation because several Okin
  protocols share the same advertised UUID.

### Analysis provenance

- **Nectar:** MaximumWorf's
  [homeassistant-nectar](https://github.com/MaximumWorf/homeassistant-nectar).
- **Mattress Firm 900 / iFlex:** discovery from Zrau5454 in
  [#50](https://github.com/kristofferR/ha-adjustable-bed/issues/50), and David
  Delahoz's BLEAdjustableBase.
- **CB35:** [#310](https://github.com/kristofferR/ha-adjustable-bed/issues/310),
  extracted from `com.okin.sealy` v1.1.1.
- **ELEVATE:** based on
  `com.starcode.adjustablem1x12` 1.1.3 and `com.starcode.abm5_5` 1.2.3.
