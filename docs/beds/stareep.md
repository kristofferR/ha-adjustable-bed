# Stareep R3, S3, MI 70, TSC SensAI Mattress and AI MATTRESS

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

## Known Models

- R3 (FI10), R3 Pro (FI11), R3 Plus (FI12), R3 Ultra (FI21) and R3 XT (FI22).
- S3 Air (MI01), S3 (MI10), S3 Pro (MI20) and S3 Ultra (MI30), with or without
  the motor base.
- S3 Pro+ (MI21) with the motor base fitted. Only its base is controlled.
- MI 70 temperature control with independent left and right zones.
- TSC SensAI Mattress H, M and D models and MM water pads. See the [model table](#sensai-models).
- AI MATTRESS H, Z, M, D, T, S8, L22, sofa, MM and NEX models. See the [model table](#ai-mattress-models).
- Each profile covers one Bluetooth receiver controlling one standalone bed.

## Apps

| Analyzed | App | Package ID | Profiles |
|----------|-----|------------|----------|
| ✅ | [Stareep](https://play.google.com/store/apps/details?id=com.dreame.yuexsleep) 1.1.0 (17) | `com.dreame.yuexsleep` | [R3 (FI)](#r3-fi), [S3 (MI)](#s3-mi), [MI 70](#mi-70) |
| ✅ | 希瑞智能床 1.0.2 (8), the Stareep app in Huawei AppGallery | `com.dreame.yuexsleep` | [R3 (FI)](#r3-fi), [S3 (MI)](#s3-mi) |
| ✅ | Stareep 1.0.6 (12) | `com.dreames.yuexsleep` | [R3 (FI)](#r3-fi), [S3 (MI)](#s3-mi), [1.0.6 choice](#stareep-106) |
| ✅ | [TSC SensAI Mattress](https://play.google.com/store/apps/details?id=com.mmzn.almattress) 1.9 (21) | `com.mmzn.almattress` | [TSC SensAI Mattress](#tsc-sensai-mattress) |
| ✅ | [AI MATTRESS](https://play.google.com/store/apps/details?id=com.mmzn.cloudsteward) 3.6.4 (380) | `com.mmzn.cloudsteward` | [AI MATTRESS](#ai-mattress) |

## Features

| Feature | R3 (FI) | S3 (MI) | MI 70 | TSC SensAI Mattress | AI MATTRESS |
|---------|---------|---------|-------| --- | --- |
| Movement | Back and legs. R3 Ultra and R3 XT also have head and waist controls. | Back and legs when the receiver reports both motors. | Unavailable | Head and foot level targets on motor models | Head and foot targets, flat timer |
| Presets | Flat, Zero gravity, TV, Anti-snore, Cradle sleep, Stretch, Random position and other Stareep scenes. Waist care on Ultra and XT. | Flat, Zero gravity, TV, Cradle sleep, Reading, Flexible wake-up, Relax after standing, Edema relief and Stretch. Anti-snore, Random position and 18 more on S3 Air, S3, S3 Pro and S3 Ultra | Unavailable | Seven positions on motor models | Seven on motor models, sofa modes |
| Lights | Night light with brightness and timer. Motion-activated light on R3 Pro, Plus, Ultra and XT. | Night light with brightness, timer and time remaining, and a breathing light with interval and time, on S3 Ultra | Unavailable | Unavailable | Unavailable |
| Child lock | Switch with state readback | Confirmed controls on S3, S3 Pro and S3 Ultra | Unavailable | Confirmed controls on motor models | Confirmed controls on motor models |
| Anti-snore | One mode on R3 Pro, Plus, Ultra and XT. Sensitivity on Plus, and on Ultra and XT when the module reports it is connected. | Per side on S3 Pro and S3 Ultra | Unavailable | Air models | Air models |
| Massage | Separate back and leg controls and a sleep massage switch on Pro, Plus, Ultra and XT | Sleep aid with the mattress, per side | Unavailable | Kneading and optional vibration on D models | D models and sofa |
| Cradle settings | Three Sleep aid rates on supported firmware | Lullaby sync, frequency and brightness on S3 Ultra | Unavailable | Unavailable | Unavailable |
| Wake alarm | One alarm with optional repeat days, Zero gravity, massage and buzzer | Three per side | Unavailable | Three per side on alarm models | Three per side on alarm models |
| Temperature control | Unavailable | Heating per side with a timer on S3 Pro and S3 Ultra | Left and right power, target and current temperature, and Normal, Turbo or Silent adjustment | Warm zones or MM water pad | Heat tiles and schedules or MM and NEX water pads |
| Firmness | Unavailable | Three to nine zones per side | Unavailable | Three or six zones per side on air models | Three or six zones per side, one on L22 |

## Choosing a profile

Home Assistant finds a bed that advertises the name the app shows, such as
`Stareep MI20 1234`, and fills in its model. To add one by hand, open
**Add integration → Adjustable Bed**, choose **Select by app**, then
**Stareep (希瑞智能床) app**. Select the same model and Bluetooth address
you use in Stareep. Confirm that the address controls a standalone bed. Use
**Reconfigure** to change the model or app version. Home Assistant checks the Bluetooth roles
during setup. S3 setup checks whether there is a motor base, and MI 70 setup
checks for a report from both temperature zones. After adding a motor base to an
S3 mattress, or removing it, use **Reconfigure** so its controls appear or go away.

For **TSC SensAI Mattress (Al Mattress)**, select that app and confirm the
full Bluetooth name of the mattress. The [model table](#sensai-models) shows
which controls the name selects. Some names and the service are shared with
other apps, so check the app name before continuing.

For **AI MATTRESS**, choose the app by name. Several models also appear
under **AI Bed** and **TSC SensAI Mattress**. Confirm the full Bluetooth
name and address from your app. The [model table](#ai-mattress-models)
shows which controls to expect.

<!-- generated:stareep-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Variant | Axes or zones |
|---|---|---|
| Stareep R3 (FI10) | `fi10` | Back, legs |
| Stareep R3 Pro (FI11) | `fi11` | Back, legs |
| Stareep R3 Plus (FI12) | `fi12` | Back, legs |
| Stareep R3 Ultra (FI21) | `fi21` | Back, legs, head, waist |
| Stareep R3 XT (FI22) | `fi22` | Back, legs, head, waist |
| Stareep S3 Air (MI01) | `mi01` | Back, legs |
| Stareep S3 (MI10) | `mi10` | Back, legs |
| Stareep S3 Pro (MI20) | `mi20` | Back, legs |
| Stareep S3 Pro+ (MI21) | `mi21` | Back, legs |
| Stareep S3 Ultra (MI30) | `mi30` | Back, legs |
| Stareep MI 70 (temperature control) | `mi70` | Left and right temperature zones |

| Route | Settle after subscription | Tap before release | Release delay | Write mode |
|---|---|---|---|---|
| FI | 200 ms | 300 ms | 200 ms | Write without response |
| MI motor base | 200 ms | 300 ms | Immediate | Write without response, 21 bytes |
| MI 70 | 200 ms | N/A | N/A | Write without response, 21 bytes |
<!-- /generated -->

<!-- generated:sensai-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### SensAI models

| Bluetooth token | Sides | Firmness zones per side | Other controls and readings |
|---|---|---|---|
| D21 | left | None | Kneading, Vibration |
| D22 | left | None | Motion, Kneading, Vibration |
| D23 | left | None | Warmth, Kneading, Vibration |
| D24 | left | None | Motion, Warmth, Kneading, Vibration |
| D25 | left, right | None | Kneading, Vibration |
| D26 | left, right | None | Motion, Kneading, Vibration |
| D27 | left, right | None | Warmth, Kneading, Vibration |
| D28 | left, right | None | Motion, Warmth, Kneading, Vibration |
| D31 | left | None | Kneading |
| D32 | left | None | Motion, Kneading |
| D33 | left | None | Warmth, Kneading |
| D34 | left | None | Motion, Warmth, Kneading |
| D35 | left, right | None | Kneading |
| D36 | left, right | None | Motion, Kneading |
| D37 | left, right | None | Warmth, Kneading |
| D38 | left, right | None | Motion, Warmth, Kneading |
| H121, H122, H124, H128, Other H, M or D name | left, right | 6 | Alarms |
| H123, H123B | left, right | 6 | Motion, Alarms |
| H125 | left, right | 6 | Motion, Warmth, Alarms |
| H126 | left, right | 6 | Motion, Warmth, Heart and breathing rates, Alarms |
| H127 | left, right | 6 | Motion, Heart and breathing rates, Alarms |
| H127B | left, right | None | Motion, Alarms |
| M31S, M32S | left | 3 | Alarms |
| M33S, M63S | left | 3 | Motion, Alarms |
| M34S, M64S | left | 3 | Warmth, Alarms |
| M35S, M65S | left | 3 | Motion, Warmth, Alarms |
| M36S, M66S | left | 3 | Motion, Warmth, Heart and breathing rates, Alarms |
| M37S, M67S | left | 3 | Motion, Heart and breathing rates, Alarms |
| M38S, M68S | left | 3 | Heart and breathing rates, Alarms |
| M39S | left | 3 | Warmth, Heart and breathing rates, Alarms |
| M61, M62 | left, right | 3 | Alarms |
| M61S, M62S | left | 6 | Alarms |
| M63, M64 | left, right | 3 | Motion, Alarms |
| M65 | left, right | 3 | Warmth, Alarms |
| M66 | left, right | 3 | Motion, Warmth, Alarms |
| M69S | left | 6 | Warmth, Heart and breathing rates, Alarms |
| MM | left, right | None | Water pad |

| SensAI connection | Value |
|---|---|
| Service | `8653000a-43e6-47b7-9cb0-5fc21d4ae340` |
| Write and read | `8653000c-43e6-47b7-9cb0-5fc21d4ae340` |
| Notifications | `8653000b-43e6-47b7-9cb0-5fc21d4ae340` |
| Settings after subscribing | 600 ms |
| Version query after startup | 12 s |
| Clock after enabling an alarm | 3 s |
| Ignore water pad updates after changes | 2 s |
| Ignore child lock updates after changes | 3 s |
| Motor, preset, air mode, intensity or kneading feedback | Until echo or 3 s |
<!-- /generated -->

<!-- generated:ai-mattress-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### AI MATTRESS models

| Model token | Sides | Firmness zones per side | Other controls and readings |
|---|---|---|---|
| D21 | left | None | Kneading, Vibration |
| D22 | left | None | Motion, Kneading, Vibration |
| D23 | left | None | Heat, Kneading, Vibration |
| D24 | left | None | Motion, Heat, Kneading, Vibration |
| D25 | left, right | None | Kneading, Vibration |
| D26 | left, right | None | Motion, Kneading, Vibration |
| D27 | left, right | None | Heat, Kneading, Vibration |
| D28 | left, right | None | Motion, Heat, Kneading, Vibration |
| D31 | left | None | Kneading |
| D32 | left | None | Motion, Kneading |
| D33 | left | None | Heat, Kneading |
| D34 | left | None | Motion, Heat, Kneading |
| D35 | left, right | None | Kneading |
| D36 | left, right | None | Motion, Kneading |
| D37 | left, right | None | Heat, Kneading |
| D38 | left, right | None | Motion, Heat, Kneading |
| H121, H121B, H122, H122B, H128, Z121, Z122, Z124, Z128 | left, right | 6 | Alarms |
| H123, H123B, Z123 | left, right | 6 | Motion, Alarms |
| H124, H124B | left, right | 6 | Heat, Alarms |
| H125, H125B, S8, Z125 | left, right | 6 | Motion, Heat, Alarms |
| H126, H126B, Z126 | left, right | 6 | Motion, Heat, Heart and breathing rates, Alarms |
| H127, Z127 | left, right | 6 | Motion, Heart and breathing rates, Alarms |
| M31S, M32S | left | 3 | Alarms |
| M33S | left | 3 | Motion, Alarms |
| M34S | left | 3 | Heat, Alarms |
| M35S | left | 3 | Motion, Heat, Alarms |
| M36S | left | 3 | Motion, Heat, Heart and breathing rates, Alarms |
| M37S | left | 3 | Motion, Heart and breathing rates, Alarms |
| M38S | left | 3 | Heart and breathing rates, Alarms |
| M39S | left | 3 | Heat, Heart and breathing rates, Alarms |
| M61, M62 | left, right | 3 | Alarms |
| M61S, M62BS, M62S | left | 6 | Alarms |
| M63, M64 | left, right | 3 | Motion, Alarms |
| M63S | left | 6 | Motion, Alarms |
| M64S | left | 6 | Heat, Alarms |
| M65 | left, right | 3 | Heat, Alarms |
| M65BS, M65S | left | 6 | Motion, Heat, Alarms |
| M66 | left, right | 3 | Motion, Heat, Alarms |
| M66S | left | 6 | Motion, Heat, Heart and breathing rates, Alarms |
| M67 | left, right | 3 | Motion, Heart and breathing rates, Alarms |
| M67S | left | 6 | Motion, Heart and breathing rates, Alarms |
| M68 | left, right | 3 | Heart and breathing rates, Alarms |
| M68S | left | 6 | Heart and breathing rates, Alarms |
| M69S | left | 6 | Heat, Heart and breathing rates, Alarms |
| T21 | left, right | None | Heat, Alarms |
| L22 | left, right | 1 | Firmness only |
| sofa | left, right | None | Sofa, Alarms |
| MM, NEX | Linked or separate | None | Heart and breathing rates, Water pad |

| AI MATTRESS connection | Value |
|---|---|
| Scan prefixes | `H12`, `M6`, `Z12`, `D`, `L22`, `T2`, `MM_IB`, `MM_IC`, `sofa`, `KUKA S8`, `NEX` |
| Service | `8653000a-43e6-47b7-9cb0-5fc21d4ae340` |
| Write | `8653000c-43e6-47b7-9cb0-5fc21d4ae340` |
| Notify or indicate | `8653000b-43e6-47b7-9cb0-5fc21d4ae340` |
| After subscription | Settings then versions |
| Second settings query | 2 s |
| Setting feedback guard | 3 s |
| Pad feedback guard | 2 s |
| Pad timer guard | 4.5 s |
| Plan expectation | 5 s |
| Curve delay | 200 ms |
| Test arming and result delays | 8 s each |
<!-- /generated -->

## Wire codec

### Transports

For Stareep, Home Assistant follows the app's property-based selection. It uses the first
writer and first notifier within the last discovered service offering both.
When no service offers both, it uses the first writer and first notifier found
across the service table. One characteristic can fill both roles. The selected
writer must support write without response. If that selection lands on a
legacy Nordic firmware update control point or packet characteristic, Home
Assistant refuses the connection before subscribing or sending a command.
An MI link must report capacity for the entire command in a single write. If
the native BlueZ writer reports the default 20-byte limit, Home Assistant
obtains the negotiated MTU before deciding whether the link can send 21 bytes.

SensAI uses the [fixed Bluetooth roles](#sensai-models) on one receiver.
It subscribes to notifications and sends each command as a single write.
A writer offering write without response needs enough capacity for the full
frame. A writer offering only write with response uses that mode. The app
also attempts a read of the same characteristic after each write and discards
the result.

### Framing and checksum

FI uses the [FF-frame codec](ff_frame.md#wire-codec) for its fixed catalog
commands and its additive frames, including scene targets, settings and the wake alarm. MI uses `AA 10`,
the total frame length, AES-128 ECB ciphertext with PKCS#7 padding, and the
app's CRC-16/MODBUS trailer. The decrypted data starts with its inclusive
length and contains length-tagged elements. Each element has an inclusive
length, an opcode and its payload.

The Stareep and TSC SensAI Mattress apps lose a zero byte at the start of the
ciphertext, and write a wrong checksum from `0001` to `00FF`. AI MATTRESS only
loses the zero byte. Home Assistant differs from the apps on purpose here and always
sends whole cipher blocks and the correct checksum. The Stareep app gets these
settings wrong, and Home Assistant sends them correctly:

- S3 Ultra night light at 9% or 44% for 1 hour, 49% or 60% for 2 hours, 87% or 88%
  for 3 hours, 24% for 4 hours and 42% for 8 hours.
- MI 70 right zone at 17.6 °C and 37.7 °C.
- 40 of the S3 Ultra lullaby brightness settings, such as a minimum of 56% or 99%.

Every other night light, temperature and lullaby frame is the same as the app's.

SensAI gets these wrong:

- Right head level 19, and turning vibration off on the left while its level is 2.
- Right waist at 85% on three zones per side, left spine at 85% and right spine at 80%
  on six, when the volume report is `8B`. Setting several zones together is wrong in
  about 1 of 200 selections.
- MM water pad: right side at 27 °C, left timer at 140, 152, 175, 399 or 477 minutes
  and right timer at 103, 213 or 250 minutes.
- 197 of the 25,012 warm tile temperature and timer pairs.
- About 1 in 128 sleep windows, alarm lists and clock times.

AI MATTRESS gets these wrong:

- Right head level 19, right flat timer at 46 or 50 minutes, and turning vibration off
  on the left while its level is 2.
- Left tile 1 at 32 °C, and the tile timers at 75 or 447 (left tile 1), 463 (left tile 2),
  167, 209 or 437 (right tile 1) and 127 minutes (right tile 2).
- Right pad side at 27 °C when the zones are separate, and sofa support level 12 or 93
  and its recall at level 62.
- 8 of the 882 saved head and foot pairs, and a few firmness levels that are saved or set
  for several zones together.
- About 1 in 256 sleep windows, alarm lists, clock times, heating schedules, pad
  reservations and temperature curves, and fewer pad plans.

Every other frame is the same as those apps send.

### Command encoders

<!-- generated:stareep-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

#### FI commands

| Command | Frame |
|---|---|
| Back up | `FF FF FF FF 05 00 00 00 03 97 01` |
| Back down | `FF FF FF FF 05 00 00 00 04 D6 C3` |
| Legs up | `FF FF FF FF 05 00 00 00 06 57 02` |
| Legs down | `FF FF FF FF 05 00 00 00 07 96 C2` |
| Head up | `FF FF FF FF 05 00 00 00 01 16 C0` |
| Head down | `FF FF FF FF 05 00 00 00 02 56 C1` |
| Waist up | `FF FF FF FF 05 00 00 00 0D 16 C5` |
| Waist down | `FF FF FF FF 05 00 00 00 0E 56 C4` |
| STOP | `FF FF FF FF 05 00 00 00 00 D7 00` |
| Flat | `FF FF FF FF 05 00 00 00 08 D6 C6` |
| Zero gravity | `FF FF FF FF 05 00 00 0A 09 11 A6` |
| TV | `FF FF FF FF 05 00 00 0A 05 11 A3` |
| Anti-snore position | `FF FF FF FF 05 00 00 0A 0F 91 A4` |
| Cradle sleep | `FF FF FF FF 05 00 00 00 6A 57 2F` |
| Assist standing | `FF FF FF FF 05 00 00 00 28 D7 1E` |
| Reading | `FF FF FF FF 05 00 00 00 48 D7 36` |
| Waist care | `FF FF FF FF 05 00 00 00 4E 57 34` |
| Night light, 10 min | `FF FF FF FF 05 00 00 00 19 16 CA` |
| Night light, 8 hours | `FF FF FF FF 05 00 00 00 1A 56 CB` |
| Night light, 10 hours | `FF FF FF FF 05 00 00 00 1B 97 0B` |
| Night light off | `FF FF FF FF 05 00 00 00 4B 97 37` |
| Query night light | `FF FF FF FF 05 00 05 FF 23 C7 28` |
| Night light 0% | `FF FF FF FF 05 00 00 00 23 96 D9` |
| Night light 10% | `FF FF FF FF 05 00 00 01 23 97 49` |
| Night light 20% | `FF FF FF FF 05 00 00 02 23 97 B9` |
| Night light 30% | `FF FF FF FF 05 00 00 03 23 96 29` |
| Night light 40% | `FF FF FF FF 05 00 00 04 23 94 19` |
| Night light 50% | `FF FF FF FF 05 00 00 05 23 95 89` |
| Night light 60% | `FF FF FF FF 05 00 00 06 23 95 79` |
| Night light 70% | `FF FF FF FF 05 00 00 07 23 94 E9` |
| Night light 80% | `FF FF FF FF 05 00 00 08 23 91 19` |
| Night light 90% | `FF FF FF FF 05 00 00 09 23 90 89` |
| Night light 100% | `FF FF FF FF 05 00 00 0A 23 90 79` |
| Child lock on | `FF FF FF FF 05 00 05 0C 0C C2 04` |
| Child lock off | `FF FF FF FF 05 00 05 0A 0C C1 A4` |
| Query child lock | `FF FF FF FF 05 00 05 0F 0C C2 F4` |
| Motion-activated light on | `FF FF FF FF 01 00 39 0C 00 01 43 04` |
| Motion-activated light off | `FF FF FF FF 01 00 39 0C 00 00 42 04` |
| Query motion-activated light | `FF FF FF FF 01 00 3A 0C 0F 00 52 04` |
| Query massage | `FF FF FF FF 01 00 1C 14 04 00 00 00 00 00 00 00 00 00 31 04` |
| Sleep massage on | `FF FF FF FF 01 00 1A 14 6F 00 01 00 00 00 00 00 00 00 9B 04` |
| Sleep massage off | `FF FF FF FF 01 00 1A 14 6F 00 00 00 00 00 00 00 00 00 9A 04` |
| Query sleep massage | `FF FF FF FF 01 00 1A 14 0A 00 00 00 00 00 00 00 00 00 35 04` |
| Query FI firmware | `FF FF FF FF 01 00 F1 0B 00 F9 04` |
| Query Sleep aid rate | `FF FF FF FF 01 00 1D 14 0A 00 00 00 00 00 00 00 00 00 38 04` |
| Sleep aid rate, fast | `FF FF FF FF 01 00 1D 14 6F 00 00 00 00 00 00 00 00 00 9D 04` |
| Sleep aid rate, moderate | `FF FF FF FF 01 00 1D 14 6F 00 01 00 00 00 00 00 00 00 9E 04` |
| Sleep aid rate, slow | `FF FF FF FF 01 00 1D 14 6F 00 02 00 00 00 00 00 00 00 9F 04` |
| Wake alarm at 07:30 with buzzer | `FF FF FF FF 01 00 02 13 01 07 1E 00 00 00 03 00 01 3C 04` |
| Massage for 10 min | `FF FF FF FF 05 00 00 00 16 56 CE` |
| Massage for 20 min | `FF FF FF FF 05 00 00 00 17 97 0E` |
| Massage for 30 min | `FF FF FF FF 05 00 00 00 18 D7 0A` |
| Back massage level 0 | `FF FF FF FF 05 00 00 00 4F 96 F4` |
| Back massage level 1 | `FF FF FF FF 05 00 00 00 50 D7 3C` |
| Back massage level 2 | `FF FF FF FF 05 00 00 00 51 16 FC` |
| Back massage level 3 | `FF FF FF FF 05 00 00 00 52 56 FD` |
| Leg massage level 0 | `FF FF FF FF 05 00 00 00 53 97 3D` |
| Leg massage level 1 | `FF FF FF FF 05 00 00 00 54 D6 FF` |
| Leg massage level 2 | `FF FF FF FF 05 00 00 00 55 17 3F` |
| Leg massage level 3 | `FF FF FF FF 05 00 00 00 56 57 3E` |
| Massage frequency 1 | `FF FF FF FF 05 00 00 00 57 96 FE` |
| Massage frequency 2 | `FF FF FF FF 05 00 00 00 58 D6 FA` |
| Massage frequency 3 | `FF FF FF FF 05 00 00 00 59 17 3A` |
| Massage frequency 4 | `FF FF FF FF 05 00 00 00 5A 57 3B` |
| Query anti-snore module | `FF FF FF FF 01 00 2C 11 FF 00 00 00 00 00 00 39 05` |
| Anti-snore immediate, low sensitivity | `FF FF FF FF 01 00 2C 11 00 00 00 11 00 00 00 4B 04` |
| Anti-snore immediate, medium sensitivity | `FF FF FF FF 01 00 2C 11 00 00 00 12 00 00 00 4C 04` |
| Anti-snore immediate, high sensitivity | `FF FF FF FF 01 00 2C 11 00 00 00 13 00 00 00 4D 04` |
| Anti-snore after sleep, low sensitivity | `FF FF FF FF 01 00 2C 11 00 01 00 11 00 00 00 4C 04` |
| Anti-snore after sleep, medium sensitivity | `FF FF FF FF 01 00 2C 11 00 01 00 12 00 00 00 4D 04` |
| Anti-snore after sleep, high sensitivity | `FF FF FF FF 01 00 2C 11 00 01 00 13 00 00 00 4E 04` |
| Anti-snore off, low sensitivity | `FF FF FF FF 01 00 2C 11 00 02 00 11 00 00 00 4D 04` |
| Anti-snore off, medium sensitivity | `FF FF FF FF 01 00 2C 11 00 02 00 12 00 00 00 4E 04` |
| Anti-snore off, high sensitivity | `FF FF FF FF 01 00 2C 11 00 02 00 13 00 00 00 4F 04` |
| Anti-snore immediate with module unplugged | `FF FF FF FF 01 00 2C 11 00 00 00 10 00 00 00 4A 04` |
| Anti-snore after sleep with module unplugged | `FF FF FF FF 01 00 2C 11 00 01 00 10 00 00 00 4B 04` |
| Anti-snore off with module unplugged | `FF FF FF FF 01 00 2C 11 00 02 00 10 00 00 00 4C 04` |

#### FI scenes

| Scene | Pre-frames | Targets in order | Delay after each target |
|---|---|---|---|
| Anti-fatigue |  | back 8°, legs 40°, waist 0°, head 0° | 200 ms |
| Stress relief |  | back 8°, legs 40°, waist 0°, head 0° | 200 ms |
| Leg care | `FF FF FF FF 05 00 00 00 55 17 3F`, `FF FF FF FF 05 00 00 00 16 56 CE` | back 8°, legs 20°, waist 0°, head 0° | 200 ms |
| Gaming |  | back 60°, legs 20°, waist 4°, head 5° | 200 ms |
| Video |  | back 45°, legs 20°, waist 4°, head 3° | 200 ms |
| Leg raise |  | back 8°, legs 40°, waist 0°, head 0° | 200 ms |
| Postpartum rest |  | back 10°, legs 45°, waist 0°, head 0° | 200 ms |
| Babysitting |  | back 60°, legs 20°, waist 0°, head 0° | 200 ms |
| Anti-spit-up |  | back 8°, legs 5°, waist 0°, head 0° | 200 ms |
| Yoga |  | back 40°, legs 40°, waist 0°, head 0° | 200 ms |
| Face mask |  | back 8°, legs 40°, waist 0°, head 0° | 200 ms |
| Beauty sleep |  | back 8°, legs 0°, waist 0°, head 0° | 200 ms |
| Shopping |  | back 45°, legs 15°, waist 4°, head 5° | 200 ms |
| Lifting aid | `FF FF FF FF 01 00 16 14 55 03 00 00 00 00 00 00 00 00 7F 04`, `FF FF FF FF 01 00 16 14 55 04 00 00 00 00 00 00 00 00 80 04`, `FF FF FF FF 01 00 16 14 55 01 00 00 00 00 00 00 00 00 7D 04` | back 30°, back 40°, back 50° | 60,000 ms |
| Edema relief | `FF FF FF FF 05 00 00 00 55 17 3F`, `FF FF FF FF 05 00 00 00 16 56 CE` | back 0°, legs 20°, waist 0°, head 0° | 200 ms |
| Zero pressure |  | back 10°, legs 25°, waist 0°, head 0° | 200 ms |
| Study |  | back 50°, legs 15°, waist 4°, head 5° | 200 ms |
| Post-workout |  | back 0°, legs 25°, waist 0°, head 0° | 200 ms |
| Lucky |  | back 52°, legs 20°, waist 4°, head 5° | 200 ms |
| Chill |  | back 60°, legs 20°, waist 4°, head 6° | 200 ms |

#### MI commands

| Command | Frame |
|---|---|
| Query motor base | `AA 10 15 80 E9 F2 12 4D 61 E6 AB 1E 97 F4 72 FC 3E 54 AC D8 C3` |
| Back stop | `AA 10 15 D4 6D 82 C2 1C A1 AC B0 D1 8D 50 D1 69 BF D6 8C 47 0A` |
| Back raise | `AA 10 15 D1 57 9A 22 19 EB 2D 9F 96 5F BD 29 43 26 1B 4E A2 7E` |
| Back lower | `AA 10 15 20 44 FA 29 30 3B 5E AB 60 69 83 C2 FA 57 4B 96 1F 70` |
| Legs stop | `AA 10 15 73 B9 F6 83 27 0A 30 9C 91 23 48 66 AF DD 33 C2 42 DE` |
| Legs raise | `AA 10 15 26 D5 CC 46 F6 ED 22 ED 15 BC 9A 98 03 5E 8B 9F 62 18` |
| Legs lower | `AA 10 15 B1 4C 8D 71 46 07 EF 68 81 7C 70 93 59 E5 CF 47 CA 90` |
| Flat | `AA 10 15 51 5C 98 0E DB 57 74 90 30 42 99 24 B8 3C 31 3A 87 EF` |
| Zero gravity | `AA 10 15 AC 3D F6 A4 22 F1 60 E0 50 32 66 7F 1B 29 3D 0F C7 BC` |
| Cradle sleep | `AA 10 15 E3 53 C9 F7 3C 75 05 AA 3A 0E 7E 46 AD 6F C9 E4 4B B4` |
| TV | `AA 10 15 A6 1B CA 0D 1B 70 5C F6 F5 F6 36 28 D3 32 69 18 97 29` |
| Reading | `AA 10 15 DA 7B 2C 5F 6C B0 D1 A0 B3 C1 8A 16 AD 24 3A CC CA 71` |
| Flexible wake-up | `AA 10 15 EB A9 C8 E8 0D E6 61 FE 1C 3F CE 9F 16 88 96 32 56 AD` |
| Relax after standing | `AA 10 15 68 61 49 3C 78 57 7F 80 EC 94 D0 05 B2 A5 74 02 EC 10` |
| Edema relief | `AA 10 15 80 2D C0 97 44 66 C6 CA FD 32 97 D8 29 FA 15 96 1D 58` |
| Stretch raise | `AA 10 15 24 B5 EC 21 6A 55 9F 0B 7B D1 BB 87 00 01 91 0F 60 A7` |
| Stretch flat | `AA 10 15 EF 2E 66 CD 22 89 54 01 B6 38 7D 50 F8 0B A3 8C A0 96` |
| Stretch STOP | `AA 10 15 2A E7 DB DF 4B 12 EF 87 C1 05 35 00 06 3A 45 5E 09 1D` |
| MI30 night light at 1% for 15 minutes | `AA 10 15 8F 74 F9 97 7B F6 7A 15 50 28 3C EA 1C 6E 07 4A 59 C2` |
| MI30 night light at 73% for 4 hours | `AA 10 15 5C E0 EA BD 7A D0 6A 5E 4D F5 FE 4B 3B 6C 06 B1 25 50` |
| MI30 night light off | `AA 10 15 97 7F 1E 93 C7 B3 F0 67 BB F2 33 6B 8C 51 8D FE CE 29` |
| MI30 Lullaby sync on | `AA 10 15 63 6C 64 DF A6 CD AB B0 C6 FF A7 7D 69 C3 FD 8D D8 80` |
| MI30 Lullaby sync off | `AA 10 15 B1 A0 E1 EE 14 EB E9 C5 E8 A7 5B E1 2A 74 37 60 55 1F` |
| MI30 standard lullaby settings | `AA 10 15 10 35 39 1B 2A 8B 4F 5F 7D 90 E1 C8 03 7C DD 5F 00 3B` |
| MI 70 query temperature zones | `AA 10 15 12 67 90 ED 42 2D CB 46 33 7D 45 51 3B 7F 57 D9 89 A9` |
| MI 70 left temperature control on | `AA 10 15 20 1B 73 91 16 15 67 EE 00 C0 48 56 25 B4 3F 2B D2 73` |
| MI 70 right temperature control off | `AA 10 15 B2 92 09 41 A5 3B A5 D4 57 B4 74 C5 29 8B D5 91 69 05` |
| MI 70 right target 32.9 °C | `AA 10 15 D9 75 4F FE 65 27 F2 ED F9 70 14 45 F4 B6 C2 66 4B 63` |
| MI 70 left Turbo | `AA 10 15 0B 96 FB F5 BF AC E9 5A 7C DD 7C 63 96 AE E7 A3 5F E9` |
| MI 70 right Turbo | `AA 10 15 29 7D 13 75 30 88 7D E1 BC E2 CC CB 05 05 45 79 CE 17` |
<!-- /generated -->

<!-- generated:stareep-mattress -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

#### S3 mattress cells

| Zone | Stareep S3 Air (MI01) | Stareep S3 (MI10) | Stareep S3 Pro (MI20) | Stareep S3 Ultra (MI30) |
|---|---|---|---|---|
| Shoulder | P1, P4 | None | None | None |
| Waist | P2, P5 | P3, P9 | None | P8, P18 |
| Hip | P3, P6 | None | None | None |
| Left shoulder | None | P1, P7 | P1, P7 | P1, P11 |
| Right shoulder | None | P4, P10 | P6, P12 | P6, P16 |
| Left hip | None | P5, P11 | P5, P11 | P7, P17 |
| Right hip | None | P2, P8 | P2, P8 | P2, P12 |
| Back and calf | None | None | P3, P9 | None |
| Waist and thigh | None | None | P4, P10 | None |
| Back | None | None | None | P3, P13 |
| Thigh | None | None | None | P4, P14 |
| Calf | None | None | None | P9, P19 |
| Overall | None | None | None | P5, P15 |

#### S3 mattress records for each side

| Control | Left record | Right record |
|---|---|---|
| Shoulder or left shoulder firmness 50% | `8B FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF 00 00 00 01 00 5A` | `8B FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF FF 00 00 00 40 00 5A` |
| Automatic adjustment on | `68 01 FF FF` | `69 01 FF FF` |
| Automatic firmness on (S3 Ultra) | `68 1F FF FF` | `69 1F FF FF` |
| Sleep aid, off | `68 FF 00 FF` | `69 FF 00 FF` |
| Sleep aid, massage | `68 FF 01 FF` | `69 FF 01 FF` |
| Sleep aid, floating | `68 FF 02 FF` | `69 FF 02 FF` |
| Snore relief on | `68 FF FF 01` | `69 FF FF 01` |
| Heat at 35 °C for 30 minutes | `66 20 FF FF FF FF FF FF FF 23 00 1E` | `66 02 FF FF FF FF FF FF FF 23 00 1E` |
| Heating off | `66 20 FF FF FF FF FF FF FF 23 00 00` | `66 02 FF FF FF FF FF FF FF 23 00 00` |
| Heating timer, weekdays 22:00 to 06:30 at 35 °C | `66 20 01 16 00 06 1E 1F 23 FF FF FF` | `66 02 01 16 00 06 1E 1F 23 FF FF FF` |
| Heating timer off | `66 20 00 00 00 00 00 1F 1E FF FF FF` | `66 02 00 00 00 00 00 1F 1E FF FF FF` |
| Bedtime 22:00 to 07:15 | `58 07 0F 16 00 FF FF FF FF` | `58 FF FF FF FF 07 0F 16 00` |
| Query alarms | `94 6A` | `94 6B` |
| Alarm 1 on at 07:30 on weekdays | `6A 01 07 1E 1F FF FF FF FF FF FF FF FF` | `6B 01 07 1E 1F FF FF FF FF FF FF FF FF` |
| Alarm moves the mattress and base | `91 03 FF` | `91 FF 03` |

#### S3 base, lock, light and music records

| Control | Record |
|---|---|
| Assist standing | `18 0F 00 FF FF 08 08` |
| Anti-fatigue | `18 03 14 FF FF 08 08` |
| Stress relief | `18 03 14 FF FF 08 08` |
| Gaming | `18 14 0B FF FF 08 08` |
| Video | `18 10 0B FF FF 08 08` |
| Leg raise | `18 03 14 FF FF 08 08` |
| Postpartum rest | `18 04 14 FF FF 08 08` |
| Babysitting | `18 14 0B FF FF 08 08` |
| Anti-spit-up | `18 03 00 FF FF 08 08` |
| Yoga | `18 0F 14 FF FF 08 08` |
| Face mask | `18 03 14 FF FF 08 08` |
| Beauty sleep | `18 03 00 FF FF 08 08` |
| Shopping | `18 10 09 FF FF 08 08` |
| Zero pressure | `18 04 0E FF FF 08 08` |
| Study | `18 12 09 FF FF 08 08` |
| Post-workout | `18 00 0E FF FF 08 08` |
| Lucky | `18 13 0B FF FF 08 08` |
| Chill | `18 14 0B FF FF 08 08` |
| Anti-snore | `18 04 00 FF FF 08 08` |
| Relax after standing, firmware before 00.00.68 | `18 03 0B FF FF 08 08` |
| Edema relief, firmware before 00.00.68 | `18 00 0B FF FF 08 08` |
| Alarm backrest angle, off | `9E FF 00 00 00 00 00` |
| Alarm backrest angle, 20 | `9E 01 07 00 00 00 00` |
| Alarm backrest angle, 30 | `9E 01 0A 00 00 00 00` |
| Alarm backrest angle, 40 | `9E 01 0E 00 00 00 00` |
| Snore relief moves the mattress | `90 01 01` |
| Snore relief moves the base | `90 02 02` |
| Snore relief moves the mattress and base | `90 03 03` |
| Child lock on | `8D 01` |
| Remote button sound on | `93 01` |
| Set head travel start | `74 01 02` |
| Set head travel end | `74 02 02` |
| Reset head travel limits | `74 AA 02` |
| Set foot travel start | `74 01 04` |
| Set foot travel end | `74 02 04` |
| Reset foot travel limits | `74 AA 04` |
| Calibrate motor travel | `67 AA` |
| Breathing light on, 3 seconds, 8 hours | `A5 01 03 01 E0 01 E0` |
| Music play | `D1 FF 01 FF FF FF FF FF FF 00` |
| Music next track | `D1 FF FF 01 FF FF FF FF FF 00` |
| Music volume 40 | `D1 FF FF FF FF 28 FF FF FF 00` |
| Music timer 30 minutes | `D1 FF FF FF FF FF 1E FF FF 00` |
| Music shuffle | `D1 FF FF FF FF FF FF 02 FF 00` |
| Music from Bluetooth | `D1 FF FF FF FF FF FF FF 01 00` |
<!-- /generated -->

<!-- generated:sensai-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

#### SensAI control ranges

| Control | Minimum | Maximum | Step |
|---|---|---|---|
| Head and foot level | 0 | 20 | 1 |
| Manual firmness | 15 | 100 | 5 |
| Warm tile temperature (°C) | 30 | 42 | 1 |
| Vibration level | 1 | 10 | 1 |
| MM water pad temperature (°C) | 16 | 45 | 1 |
| Warm tile and MM water pad timers (minutes) | 0 | 480 | 1 |

#### SensAI settings and travel limits

| Action | Write |
|---|---|
| Refresh settings | `AA 10 15 E1 B5 51 EF F0 03 D0 53 78 6A AC DF 8A 43 F2 C8 BE 3B` |
| Refresh versions | `AA 10 15 12 67 90 ED 42 2D CB 46 33 7D 45 51 3B 7F 57 D9 89 A9` |
| Set clock at local 2026-01-02 03:04:05 | `AA 10 15 49 F5 58 39 2C FA 4C CE 0B 0B ED 02 A5 DC BF 26 2A 1D` |
| Disable child lock | `AA 10 15 28 E8 11 9E 5E 87 91 0A C0 3F 68 C6 C5 9E FB DE 59 72` |
| Enable child lock | `AA 10 15 A2 47 2D 5E DF EB D4 FB DA 83 CA E4 09 4E 83 92 49 29` |
| Start head travel limit | `AA 10 15 DC 31 25 C3 45 9A F1 B7 35 81 73 E2 F9 7C B3 57 7C BB` |
| Finish head travel limit | `AA 10 15 B3 57 8B E7 1E 1E DD B5 5B A2 98 A5 50 B8 57 C1 F5 66` |
| Reset head travel limit | `AA 10 15 3E 70 27 2A 5A 45 35 C7 4D A7 41 57 53 A0 AF F7 19 0D` |
| Start left head travel limit | `AA 10 15 68 CE 40 64 E4 FA D6 EF 56 67 36 03 D4 C0 50 26 C3 93` |
| Finish left head travel limit | `AA 10 15 97 DE D4 37 42 AA 6E 36 34 0E D1 54 80 43 30 1A AC 6D` |
| Reset left head travel limit | `AA 10 15 3A 20 3C EB AB 48 51 00 B5 41 29 0F B7 B1 04 E3 5B 9A` |
| Start right head travel limit | `AA 10 15 75 FC B9 8F 84 C3 29 2E CC 4F 96 A3 27 18 D1 51 36 17` |
| Finish right head travel limit | `AA 10 15 91 40 9D 8E AE 25 40 BE 44 34 12 23 DF 4E CA AC 8F A9` |
| Reset right head travel limit | `AA 10 15 4A E6 1C 96 66 62 4F 9B D4 F6 F9 9A D4 E8 DE BA 24 02` |
| Start foot travel limit | `AA 10 15 B1 50 C0 F1 5A CC 42 A2 A0 31 F8 38 F3 BC E7 2C 1E A4` |
| Finish foot travel limit | `AA 10 15 66 74 0C 9A B2 41 DE B8 07 A3 CF D8 CD FC BE 2A 3D 33` |
| Reset foot travel limit | `AA 10 15 82 1F 3D BE 63 1F 64 B3 55 C4 91 93 23 C5 EC 64 21 F3` |
| Reset all travel limits | `AA 10 15 1D 00 B9 43 9B 51 63 93 D5 D6 23 D0 D1 D7 D7 45 4E 5E` |

#### SensAI side controls

| Action | Left write | Right write |
|---|---|---|
| 15 degrees | `AA 10 15 71 E0 B0 14 3E 10 C9 51 38 D5 5A 9E 21 58 5D C6 4B 4E` | `AA 10 15 B5 AE 99 34 E1 8E BD 29 8B 13 D8 90 94 06 52 B5 47 99` |
| Relax legs | `AA 10 15 0E B2 35 A9 0A 5C C2 A6 0B AD B4 C6 AB BB 02 64 B6 B7` | `AA 10 15 0D DA 09 0E D4 7C 9E BD EC D6 FB B8 4A 29 8E 7F C5 13` |
| Flat | `AA 10 15 51 5C 98 0E DB 57 74 90 30 42 99 24 B8 3C 31 3A 87 EF` | `AA 10 15 64 5E 29 F3 1A BA 16 95 C6 B5 2D 21 3A 9A 09 23 FB 29` |
| Reading | `AA 10 15 DA 7B 2C 5F 6C B0 D1 A0 B3 C1 8A 16 AD 24 3A CC CA 71` | `AA 10 15 16 CA 32 24 89 1D 05 01 C0 9E 3E 9B 71 5F 65 03 BF F0` |
| Zero gravity | `AA 10 15 AC 3D F6 A4 22 F1 60 E0 50 32 66 7F 1B 29 3D 0F C7 BC` | `AA 10 15 2B 90 7D 52 2D 3D 38 E5 E4 7A 7B 5C 95 2E 1B 93 A5 7A` |
| Assist wake-up | `AA 10 15 68 D1 34 29 72 87 6C 45 AF 27 BF 4A A9 F1 BA EE B5 3E` | `AA 10 15 D6 CE 67 4B F8 CD EE 17 A7 36 11 96 23 4D C3 DE E3 EB` |
| Cradle | `AA 10 15 E3 53 C9 F7 3C 75 05 AA 3A 0E 7E 46 AD 6F C9 E4 4B B4` | `AA 10 15 A4 C5 41 D3 54 B6 B8 A8 8A C1 FC 0B 8D 53 39 28 43 2C` |
| Head to level 10 | `AA 10 15 C7 1C B2 82 5B EA 5F 5E C8 C8 DC 12 EB 7A B8 E5 DB 2E` | `AA 10 15 D1 8D F2 C0 3B 2C C0 8A 79 54 94 C7 E1 B3 D2 36 6F 5D` |
| Foot to level 10 | `AA 10 15 CC A8 EB 16 0D C3 C4 94 80 3C 49 D5 EB CB 7D 2C 71 E7` | `AA 10 15 CC A8 EB 16 0D C3 C4 94 80 3C 49 D5 EB CB 7D 2C 71 E7` |
| Intensity, standard | `AA 10 15 03 93 F6 C1 F1 D6 3F C8 EF DC 09 1A A4 4F F3 41 F2 65` | `AA 10 15 B8 2B 2C 76 A8 48 1D 5D 2D 66 30 20 7E A1 BB 76 57 ED` |
| Intensity, soft | `AA 10 15 CC 11 B7 CC 75 55 36 A4 28 18 31 A8 F4 20 EE 13 92 DE` | `AA 10 15 78 9A 3C 57 25 17 AC 3E 18 0F E1 4D 7D EA 6F 38 04 A3` |
| Intensity, experience | `AA 10 15 82 F1 C2 1E 2D 41 41 6A CF 42 6D 91 1D 15 8C 13 6C 1F` | `AA 10 15 5E 07 BE 6D 5B 41 FF D6 36 93 C6 C4 C7 19 7A A6 AC 25` |
| Sleep from 22:15 to 07:30 | `AA 10 15 90 48 9A 1A DA A4 2B 00 28 22 77 D3 62 9A C3 E3 82 F3` | `AA 10 15 32 97 94 A5 3A 02 AC 99 6B 86 FE FD 5C 7D C8 F6 82 C2` |
| First alarm on at 06:30 on weekdays, two off | `AA 10 15 19 FE 95 D9 B4 BD 70 39 09 A4 25 C0 CE 6B 5B 83 F0 66` | `AA 10 15 59 EA 50 48 1D CF 55 1C 41 73 22 FF 5A E0 A0 38 B2 B3` |
| Automatic firmness on | `AA 10 15 69 01 7D 19 2A 4B 85 CB 69 17 02 11 34 16 50 F9 E4 74` | `AA 10 15 1F 50 8E 7F 8E 72 3A 05 83 65 F6 3F C2 66 48 3B B8 CB` |
| Air mode, off | `AA 10 15 E9 F8 CB 97 67 7E 21 2B 16 6B 97 7D 2B DB AC CE 8F 4E` | `AA 10 15 9A 1E 98 5F 1D F8 F1 6E A7 34 5B AB DB 3A E9 5B 89 76` |
| Air mode, sleep aid | `AA 10 15 93 D4 B9 7B DF EF 37 4E B1 C8 0C B6 31 80 0B 18 DD 02` | `AA 10 15 C2 5D AA 9E 64 4A B3 57 58 48 8C CA 87 E0 B5 58 0B 1F` |
| Air mode, floating | `AA 10 15 3E 32 B6 51 6F 30 F2 FD C8 0E 4A DD 96 D9 D2 2F 22 3E` | `AA 10 15 3C 89 D3 10 00 0A B3 84 8F A1 B7 3A E4 BC 6A BC D5 EA` |
| Anti-snore on | `AA 10 15 25 58 69 65 C2 E9 0B 53 2B 47 80 14 E2 AA E7 12 FD CE` | `AA 10 15 72 3D 91 CA FE 9E EF 8E BE E8 A1 E7 07 8B 73 4E B6 4C` |
| Warm zone 1 at 32 °C for 60 minutes | `AA 10 15 85 EF 9C B0 9F B5 F5 05 9D 65 ED 1D 38 46 52 07 04 24` | `AA 10 15 A9 6E 08 E7 FA 49 AE 4A 49 FA 42 CF 56 FE 14 B9 58 A4` |
| Warm zone 2 at 32 °C for 60 minutes | `AA 10 15 89 BE 0B 88 43 F2 E8 D7 E9 BC 94 83 06 EA F1 7A 48 54` | `AA 10 15 88 A8 62 83 6F D9 53 5B 75 14 08 66 FB 6B D9 11 7F 85` |
| Calm on | `AA 10 25 BB 19 CC E7 40 BF F2 AF FE 0C 63 13 AE C1 7A A7 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 C6 26` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA FA C3 DB 03 C1 2A DE 18 DD 58 E9 2D 94 3A 96 F2 77 92` |
| Kneading, off | `AA 10 25 EB BB FB 82 48 A9 7E 4F 4C 85 4A FC 17 AE 16 A1 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 5E CF` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA C4 87 AF DB B1 78 D2 BF 31 A9 F8 A1 2B 61 81 D2 04 D1` |
| Kneading, massage | `AA 10 25 6C CA 47 E4 0E A6 18 02 37 3F 6F 2C 1D 49 1A EF 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 30 24` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA 3E 15 3F 48 87 F0 E2 7C 25 63 52 DB 87 64 1D BD BC F3` |
| Kneading, traction | `AA 10 25 FC 0D 7C 56 97 1C 1A 5E 1D 23 CA 87 3E 54 26 E0 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 2D 4B` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA E5 DA 87 FF 38 A6 BA A4 E5 C6 0E 42 CC 7C A5 26 58 5D` |
| Vibration on at level 3 | `AA 10 25 E7 DE 0C 45 61 8E E0 AE 2C 68 E0 18 D6 B5 7B 11 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 A6 63` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA FF 5F C5 10 54 2B A9 33 36 DD 81 D8 10 22 24 0E 5C 4C` |
| Vibration level 3 | `AA 10 25 4B DA 65 C5 17 7B 9D C7 36 9C 6A 94 7B 12 F2 72 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 DA 10` | `AA 10 25 93 6E 8E 3A CD 32 45 BB DE 8E C7 73 61 6F 4B CA 34 EA 6F CF CA CA 9D 5B D2 4A 4B E2 CB 3E AD E6 F4 C8` |
| Pad on | `AA 10 15 20 1B 73 91 16 15 67 EE 00 C0 48 56 25 B4 3F 2B D2 73` | `AA 10 15 1E F7 C0 56 21 E4 FF 20 96 E2 6D 94 6B 01 5F CE 25 18` |
| Pad target 26 °C | `AA 10 15 29 99 B3 59 A4 21 0B 62 36 4C 73 DC 1D 2A 16 24 0E FB` | `AA 10 15 FD 1C 9E 9B 9F 0B 2D C4 5B 37 DD EE 4F F5 C3 FE F0 4D` |
| Pad, sleep | `AA 10 15 EF B7 B2 D1 13 B8 AB C2 18 20 05 41 D3 19 5F AD F8 7A` | `AA 10 15 70 5A 04 16 AE A2 80 80 DE 1F AC 41 DA 56 23 E8 4B 7E` |
| Pad, pre warming | `AA 10 15 83 B6 69 D1 38 00 A6 80 73 B1 54 0C FD C7 72 E6 BC BB` | `AA 10 15 E6 B5 98 E8 F6 F7 2F 92 74 83 46 CD DE 37 E9 CA 45 93` |
| Pad, period warmth | `AA 10 15 22 C1 2B 27 ED 33 BF 58 AD EF 65 96 EC 37 B3 39 56 66` | `AA 10 15 64 2A 53 51 4A D1 F1 2A 7D E6 FB 94 9F 8E 05 5D F9 0F` |
| Pad, spinal care | `AA 10 15 CC 6B FC 1D DA 36 93 00 2B 6C 48 0B 11 EE 6E 7A E8 DC` | `AA 10 15 AA 40 82 A8 26 EC F6 FC E3 C1 49 22 A2 0E D9 8A 01 4E` |
| Pad timer 60 minutes | `AA 10 15 E0 9B F1 99 5E 28 BD 3C C7 10 B2 B3 CE 98 70 07 1F DE` | `AA 10 15 62 F6 8C 72 BC B4 52 59 DA 75 81 D1 67 9F 2D 43 F0 9C` |
| Pad heating | `AA 10 15 99 68 F9 CE 42 AD 7B 43 88 CF 30 69 3A 36 AD 01 82 C9` | `AA 10 15 11 12 E4 B0 D9 4E ED 14 5A D5 20 41 FB CE 35 18 AB 76` |
| Pad cooling | `AA 10 15 6D C8 9D 03 9F B7 35 01 6F 45 87 64 BC 6D 2B 6F EB 1E` | `AA 10 15 2D DC 4A DB 16 8D E9 30 FC DA 8C 9F 0E 20 18 30 45 2A` |

#### SensAI firmness

| Volume report | Zones per side | Set left waist to 25 |
|---|---|---|
| `62` | 3 | `AA 10 25 1E 61 77 B1 FF 8E D9 41 CB 6F 29 BA 4B 29 AA 3F 82 47 57 77 FA 03 37 56 83 E2 7D 43 15 31 56 12 CE 70` |
| `62` | 6 | `AA 10 25 B0 05 B5 47 5D B4 F8 30 3F B4 1D AA F1 2E 24 2F 82 47 57 77 FA 03 37 56 83 E2 7D 43 15 31 56 12 4E E2` |
| `8B` | 3 | `AA 10 45 10 F7 5E 6E 56 36 A0 7B 61 8F 2F 70 65 B4 3E 07 CA ED 00 07 0F A5 FD 21 AB 9B 9C AC E3 E3 7E F8 65 02 C9 32 7C E7 E2 5B D0 BE AD 65 C8 1C 7A 89 1A 6A 38 98 BB 8B 34 5D 8B DF 58 36 81 CF 18 A5 02 70` |
| `8B` | 6 | `AA 10 45 10 F7 5E 6E 56 36 A0 7B 61 8F 2F 70 65 B4 3E 07 CA ED 00 07 0F A5 FD 21 AB 9B 9C AC E3 E3 7E F8 9A 77 3B CF D0 12 C6 90 69 56 96 6C 9C 76 4A 7E 1A 6A 38 98 BB 8B 34 5D 8B DF 58 36 81 CF 18 A5 31 4F` |
<!-- /generated -->

<!-- generated:ai-mattress-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

#### AI MATTRESS commands

| Control | Complete example write |
|---|---|
| Refresh settings | `AA 10 15 E1 B5 51 EF F0 03 D0 53 78 6A AC DF 8A 43 F2 C8 BE 3B` |
| Refresh versions | `AA 10 15 12 67 90 ED 42 2D CB 46 33 7D 45 51 3B 7F 57 D9 89 A9` |
| Enable child lock | `AA 10 15 A2 47 2D 5E DF EB D4 FB DA 83 CA E4 09 4E 83 92 49 29` |
| Left automatic firmness | `AA 10 15 69 01 7D 19 2A 4B 85 CB 69 17 02 11 34 16 50 F9 E4 74` |
| Left calming massage | `AA 10 25 BB 19 CC E7 40 BF F2 AF FE 0C 63 13 AE C1 7A A7 81 18 77 07 DC E9 FC 37 6E 30 F4 E7 8A AD 82 10 C6 26` |
| Right foot level 10 with three motors | `AA 10 15 CC A8 EB 16 0D C3 C4 94 80 3C 49 D5 EB CB 7D 2C 71 E7` |
| Right foot level 10 with four motors | `AA 10 15 C4 58 C7 F5 22 21 AD A8 BE 28 45 27 AD EF B6 CF 67 11` |
| Left flat timer, 30 minutes | `AA 10 15 CB 7B 15 C9 87 2D DE E2 78 36 93 EF 14 44 85 74 4E AA` |
| Left tile 1 at 32 °C | `AA 10 15 00 16 FE 95 BB B3 88 99 73 1C F3 36 63 75 BC DD E4 D6` |
| Left tile 1 for 30 minutes | `AA 10 15 2B 24 4F FA 0D 8B AE F8 5E 73 76 77 62 7B C3 96 88 A6` |
| Left tile 1 schedule, daily 22:00 to 07:00 | `AA 10 15 0F 79 24 D6 A4 35 D4 93 F2 4E 28 0B A1 CC 2F AD 35 66` |
| Left L22 at 50 | `AA 10 25 FE D6 69 A9 74 EB 16 B9 88 7B 6C B7 40 D3 D7 77 82 47 57 77 FA 03 37 56 83 E2 7D 43 15 31 56 12 19 67` |
| Left pad curve, first slot | `AA 10 15 B2 10 4F F8 89 70 13 FA 22 E3 10 A5 78 5A DC 9E 33 9A` |
| Left 15 degrees | `AA 10 15 71 E0 B0 14 3E 10 C9 51 38 D5 5A 9E 21 58 5D C6 4B 4E` |
| Left Relax legs | `AA 10 15 0E B2 35 A9 0A 5C C2 A6 0B AD B4 C6 AB BB 02 64 B6 B7` |
| Left Flat | `AA 10 15 51 5C 98 0E DB 57 74 90 30 42 99 24 B8 3C 31 3A 87 EF` |
| Left Reading | `AA 10 15 DA 7B 2C 5F 6C B0 D1 A0 B3 C1 8A 16 AD 24 3A CC CA 71` |
| Left Zero gravity | `AA 10 15 AC 3D F6 A4 22 F1 60 E0 50 32 66 7F 1B 29 3D 0F C7 BC` |
| Left Assist wake-up | `AA 10 15 68 D1 34 29 72 87 6C 45 AF 27 BF 4A A9 F1 BA EE B5 3E` |
| Left Cradle | `AA 10 15 E3 53 C9 F7 3C 75 05 AA 3A 0E 7E 46 AD 6F C9 E4 4B B4` |
| Sofa support off | `AA 10 15 E3 BB FB 24 9D FA FC D3 9F 9B 95 A3 02 26 3A E5 B7 81` |
| Sofa support massage | `AA 10 15 57 2C C9 FD 07 79 EF B2 DF E1 75 79 99 F7 2D 7D CE 26` |
| Sofa support relax | `AA 10 15 0E 33 69 D7 93 4B 4E E9 42 0E 3D 38 1B 00 2F F9 CF 39` |
| Sofa support gaming | `AA 10 15 D3 7A 33 75 68 E0 2A 52 C8 08 8E 7E BF 73 71 F6 50 83` |
| Sofa electric off | `AA 10 15 2E DF 2E B7 59 09 94 C8 09 25 C8 1C 83 A9 D7 47 8F 60` |
| Sofa electric leisure | `AA 10 15 90 A8 F3 1D 5C DD 1C FD AB 19 2E 9E 23 50 57 C7 DB A7` |
| Sofa electric noon nap | `AA 10 15 ED CA AF 01 ED C6 DB 11 B6 34 12 73 67 81 DF A9 7A 5D` |
| Sofa electric lift | `AA 10 15 A8 BD 58 89 A8 F8 D4 2F 3E AB 20 37 8C D0 F5 B3 2F A0` |
| Sofa electric movie | `AA 10 15 07 B3 27 7A 7C 70 3F D3 6A C5 83 3F EF 8B EC 4B 24 1F` |
| Sofa electric zero gravity | `AA 10 15 87 BE 59 0A 4B A0 E5 49 62 EF 36 41 7A C4 AA 7A F5 37` |

| Format | Zones per side | Set left waist to 50 |
|---|---|---|
| `62` | 3 | `AA 10 25 E7 DE D2 B5 E4 FE D3 16 A2 F8 74 01 BE 20 82 AF 82 47 57 77 FA 03 37 56 83 E2 7D 43 15 31 56 12 6B E9` |
| `62` | 6 | `AA 10 25 FD C4 03 3E 64 70 05 FB EA FE CB 24 4F 39 86 29 82 47 57 77 FA 03 37 56 83 E2 7D 43 15 31 56 12 4A D5` |
| `8B` | 3 | `AA 10 45 10 F7 5E 6E 56 36 A0 7B 61 8F 2F 70 65 B4 3E 07 CA ED 00 07 0F A5 FD 21 AB 9B 9C AC E3 E3 7E F8 65 02 C9 32 7C E7 E2 5B D0 BE AD 65 C8 1C 7A 89 83 7C 4F 21 4F 55 F4 79 B6 82 BE 8B 85 24 D4 1B FA 32` |
| `8B` | 6 | `AA 10 45 10 F7 5E 6E 56 36 A0 7B 61 8F 2F 70 65 B4 3E 07 CA ED 00 07 0F A5 FD 21 AB 9B 9C AC E3 E3 7E F8 9A 77 3B CF D0 12 C6 90 69 56 96 6C 9C 76 4A 7E 83 7C 4F 21 4F 55 F4 79 B6 82 BE 8B 85 24 D4 1B C9 0D` |
<!-- /generated -->

### Responses

FI reports night-light brightness in byte 7 of an `FF FF FF FF 05 00 01`
notification whose byte 8 is `23` (zero-based offsets). Child lock reports
use group `06` with state `0A`, `0B` or `0C`. Duration acknowledgments use group
`06`, argument `00` and codes `19`, `1A` or `1B`. Motion-activated light
reports use opcode `3A`, with on/off in byte 9. Massage replies use `1C`
and contain back and leg levels, frequency and duration in bytes 9 through 12.
A normal anti-snore reply gives the receiver-wide mode and sensitivity together.
An `FE` reply clears sensitivity because the module is unplugged. An unrecognized
mode defaults to Off. Setting mode or sensitivity requests a fresh
report on the current connection first.

Stareep MI reassembles `AA 10` notifications by length and decrypts their payloads.
Motor-state opcodes `81` and `53` require at least four payload bytes. The
first two bytes must both be `01` to enable back and leg movement. This
check runs on every new S3 connection. The S3 mattress reports firmness in
`8C` as 20 words from 0 to 180, the modes of each side in `68` and `69`, heating
in `66` and alarms in `6A` and `6B`. In a mode report, `0F` and `1F` in the first
byte are the S3 Ultra's automatic firmness, off and on, and `00` and `01` are the
automatic adjustment. S3 Pro and S3 Ultra report heart and breathing rates, snoring
and movement of both sleepers in `72`. A rate is unknown while nobody is in bed. S3 Ultra reports night-light power,
brightness and minutes remaining in `AC`. MI 70 reports both zones in `E7`
after a `35` refresh. The first two bytes are left and right power. The next
four big-endian words are left actual, left target, right actual and right
target in tenths of a degree Celsius.

While the 1.1.0 MI connection is idle, Home Assistant polls S3 every three
seconds and MI 70 every four seconds. A decoded `AA 10` report with at least
one complete element resets the 15-second receive watchdog. `AA 20` and
`AA 30` are consumed by framing. When the watchdog expires, Home Assistant
lets the current command finish before releasing the silent link, then
applies the configured connection recovery policy.

SensAI starts a new buffer at each `AA 10` header. Only a subsequent
fragment shorter than 20 bytes triggers decoding. The buffer is limited to
255 bytes. It decrypts the indicated ciphertext without restoring leading
zeros or checking the trailer and stops at the first incomplete or malformed
record. See [SensAI](#tsc-sensai-mattress) for the fields it uses.

AI MATTRESS reports have the MI header and a two-byte little-endian checksum,
including leading zeroes in the checksum.
Its receiver waits for the declared packet length, checks the checksum and
accepts several packets together. A bad checksum resumes the search for
a header from the next byte.

### STOP and release behavior

On Stareep, each move sends one press frame. FI waits for its release interval and sends
the same STOP for all axes. MI sends STOP for the active motor slot immediately
on release.
Stretch cancels with the FI STOP or MI four-slot `92` frame. Each release
uses the connection and characteristic that submitted the movement. If that
connection drops or takes no write, Home Assistant connects again and sends STOP
before anything else. If the bed is out of reach, the action fails with an error
and the next connection starts with that STOP.

Pressing Stretch or Cradle sleep marks calibrated position estimates unknown.

SensAI and AI MATTRESS send a target or preset once, and the bed goes there by
itself. Their apps have no button that ends this. Stareep's **End running** button
does it on the same receiver, with the MI four-slot `92` frame, so **Stop** sends
that one on the models with motors. Models without motors have no Stop: cancelling
an action only prevents a write that is still pending.

### Vectors

See [`tests/stareep_vectors.py`](../../tests/stareep_vectors.py) and
[`tests/test_stareep.py`](../../tests/test_stareep.py). All commands of 希瑞智能床 1.0.2
are in [`tests/stareep_102_vectors.py`](../../tests/stareep_102_vectors.py), checked by
[`tests/test_stareep_s3.py`](../../tests/test_stareep_s3.py). SensAI's records and
complete writes are in [`tests/sensai_vectors.py`](../../tests/sensai_vectors.py),
checked by [`tests/test_sensai.py`](../../tests/test_sensai.py) and the
[control routing tests](../../tests/test_route_reachability.py).

[AI MATTRESS examples](../../tests/ai_mattress_vectors.py) cover complete
transmitted messages. The [profile tests](../../tests/test_ai_mattress.py)
also exercise split notifications, setup, actions and cancellation.

## Profiles

### R3 (FI)

**Status:** Not yet tested

#### Setup

A bed is found by its name, with the model filled in, when the name is the product
(`Stareep R3 Pro` or `希瑞R3 Pro`), the model after China's or India's code (`CNFI11`)
or three words with the model in the middle (`Stareep FI10 1234`).
Otherwise choose the FI model that appears in the Stareep app.

#### Controls

Every FI model has back and leg covers, preset buttons, night light and child
lock. R3 Ultra and R3 XT also have head and waist covers and Waist care.
On Pro, Plus, Ultra and XT, the back and leg massage controls each have their
own power, intensity, frequency and 10-, 20- or 30-minute timer. The Sleep
massage switch controls the bed's separate sleep massage setting. Disabling the
motion-activated light also switches off the current night light.

The **Sleep aid rate** select offers Fast, Moderate and Slow on R3, R3 Pro and
R3 Plus with firmware 4.0.12 or newer, and R3 Ultra and R3 XT with firmware
1.6.14 or newer.

Use [Set bed clock](../SERVICES.md#sync_clock) to set the receiver's local clock
and [Set alarm](../SERVICES.md#set_alarm) to write its wake alarm. Set the sound
to **Alarm** for the buzzer or **None** for silent operation. The wake action,
massage and repeat days are saved together with the buzzer setting.

#### Timing

The night light uses the selected 10-minute, 8-hour or 10-hour duration, with
50% brightness when the light has no current brightness. The separate
brightness control ranges from 0 to 10.

Stretch runs five raise/flat pairs, waiting 35 seconds between steps, 200 ms
between axes in a step and three seconds after the last flat step. The frame
uses FI opcode `16`, speed `55`, the part code, the target angle and seven
zero bytes. The back and leg targets are 40° and 35° when raised, and 0° when
flat. On FI21 and FI22 the first step also requests waist 4° and head 0°, and
the last step resets both to 0°.

Most scenes send each target 200 ms apart. Gradual standing assist waits one
minute after each back target. Random position picks a new back and leg pair
and sends the two targets 100 ms apart. Selecting a new scene or Flat discards
the previous scene's remaining stages. **Stop** sends the receiver's STOP command.
When the caller cancels or a scene write fails, Home Assistant attempts STOP on
the scene's original connection.

#### Evidence

Based on the common FI home and settings routes in Stareep 1.1.0. 希瑞智能床 1.0.2
sends the same R3 commands. It also shows Waist care on R3 Plus, which has no
waist motor and which later versions leave out there.

### S3 (MI)

**Status:** Not yet tested

#### Setup

A bed is found by its name, with the model filled in, when the name is the product
(`Stareep S3 Pro` or `希瑞S3 Pro`), the model after China's or India's code (`CNMI20`),
three words with the model in the middle (`Stareep MI20 1234`) or the bed's serial
number (`DEE601...`).
Otherwise choose the MI model that appears in the Stareep app. If
Home Assistant reports insufficient write capacity, use a Bluetooth adapter
or proxy that can send the whole frame. Firmness commands are the longest, at 69 bytes.

#### Controls

The S3 motor base has back and leg covers with separate STOP commands, plus
buttons for Flat, Zero gravity, TV, Cradle sleep, Reading, Flexible wake-up,
Relax after standing, Edema relief and Stretch. S3 Ultra has night-light
power and brightness from 0 to 100, with durations of 15 minutes, 30 minutes,
1 hour, 2 hours, 3 hours, 4 hours and 8 hours.
Turning the night light on restores its last positive brightness, or starts at
1% on first use.

S3 Ultra also has a **Lullaby sync** switch, start and end frequency settings
from 6 to 18 per minute, and minimum and maximum brightness settings. Lowering
the maximum also lowers the minimum if needed. **Use standard lullaby settings**
applies the app's standard settings.

S3 Air, S3, S3 Pro and S3 Ultra also have these mattress controls for each side:

- **Firmness** from 30 to 100% in three zones on S3 Air, five on S3, six on S3 Pro
  and eight on S3 Ultra, which also has an overall firmness. Two zones of S3 Pro
  cover two parts of the body each. Use
  [`stareep_set_firmness`](../SERVICES.md#stareep_set_firmness) to change several
  zones in one adjustment.
- **Automatic adjustment**, and **Automatic firmness** on S3 Ultra. In the app, S3
  Ultra hides firmness zones and heating while automatic adjustment is on, and the
  sleep aid while it is off. The bed accepts them in both states, and so does Home Assistant.
- **Sleep aid** with Massage or Floating. S3 Air has Massage only.
- **Snore relief** on S3 Pro and S3 Ultra. With a motor base, choose whether it moves
  the mattress, the base or both.
- **Heating** from 30 to 42 °C on S3 Pro and S3 Ultra, for 15 minutes to 8 hours. A
  temperature or time chosen while heating is off applies the next time it starts. Use
  [`stareep_set_heating_timer`](../SERVICES.md#stareep_set_heating_timer) for a weekly
  heating period.
- **Three alarms**, set with [Set alarm](../SERVICES.md#set_alarm). Their switches turn
  an alarm on or off without changing its time. With a motor base, choose whether an
  alarm also raises the base, and to which angle.
- **Bedtime**, set with
  [`stareep_set_sleep_schedule`](../SERVICES.md#stareep_set_sleep_schedule).

**Remote button sound** turns the remote's beep on or off. S3, S3 Pro and S3 Ultra have
child lock buttons that ask for confirmation. With a motor base they also have
buttons that set, reset or calibrate the motors' travel. These are off by default and
ask for confirmation, because they change how far the bed can move.

S3 Ultra has a **Breathing light** with an interval of 1 to 5 seconds and a time of
10 minutes, 8 hours or 10 hours. Its **Speaker** plays the bed's sleep music or
Bluetooth audio, with a **Music timer** and **Music order**. Both need a report from
the bed first, because each command repeats fields from it.

S3 Pro and S3 Ultra show presence, snoring, movement, heart rate and breathing
rate for each side.

**Refresh alarms and bedtime** asks the bed for settings that it does not send by itself.

#### Timing

The motor base is checked after the notification subscription settles.
Stretch sends the initial raise immediately, alternates raise and flat
every 40 seconds for five pairs, then settles for three seconds.

Snore relief, alarms, bedtime, the heating timer, locks and the remote button sound
are sent twice, 500 ms apart, as the app does. After a change, Home Assistant ignores
older reports of the same setting for 3 to 15 seconds.

#### Evidence

Based on the common MI home route in Stareep 1.1.0. The TV, Reading, Flexible
wake-up, Relax after standing and Edema relief frames come from the Stareep
1.0.6 report; 1.0.6 and 1.1.0 ship the same MI module. With an empty light cache,
the app initializes night-light brightness to 0% and sends 0% on its first
power-on. Its slider accepts 0–100% in integer steps. Home Assistant uses
the lowest positive step for its first power-on. The mattress controls, the
preset positions that set both motors at once and Anti-snore come from
希瑞智能床 1.0.2, which reads the same models. Its Reading button sends a
position, where later versions recall the bed's own Reading preset. Home
Assistant uses that preset. Firmware before 00.00.68 gets
positions for Relax after standing and Edema relief, because it lacks those modes.
S3 Pro+ is not in 1.0.2, so it has only its motor base.

### MI 70

**Status:** Not yet tested

#### Setup

Choose **Stareep MI 70 (temperature control)** and confirm the receiver's
address. Setup waits for a two-zone temperature report on that connection.

#### Controls

The left and right climate controls each show the current temperature and
let you switch the zone on or off and set a target from 16 to 40 °C in 0.1 °C
steps. `E0` writes power with `FF` for the other zone. `E1` writes the side
code followed by the target in big-endian tenths of a degree. Home Assistant
reads state from `E7`. Each zone has a separate adjustment control with
Normal, Turbo and Silent choices. Its `F0` write leaves the other zone alone.

#### Timing

The controller uses the same subscription settle interval as S3 and requests
fresh temperature state after writes.

#### Evidence

Based on the MI 70 temperature screen in Stareep 1.1.0.

### Stareep 1.0.6

**App:** Stareep 1.0.6 (12), `com.dreames.yuexsleep`

**Status:** Not yet tested

#### Setup

Choose **Stareep app (older)** for Stareep 1.0.6 only, the FI or MI model you use in the app, and the same
standalone receiver address. All ten FI and MI motor models in the model table
are offered.

#### Controls

Stareep 1.0.6 ships the same FI and MI modules as 1.1.0, so both choices offer
the controls described under [R3 (FI)](#r3-fi) and [S3 (MI)](#s3-mi): scenes,
Stretch, night-light timers, child lock, anti-snore, massage, sleep massage,
Sleep aid rate, the wake alarm and clock on FI, and the presets, Stretch and the
S3 Ultra night light and lullaby settings on MI.

#### Timing

MI waits 1 second after the subscription setup before querying the bed state
and motor parameters. Everything else follows the 1.1.0 timing.

#### Evidence

Based on the FI and MI home routes in Stareep 1.0.6. The FI and MI (motor base)
routes of 1.0.6 and 1.1.0 are the same: scene catalog, scene execution, settings screens, capability gates and
home screens. MI 70 exists only in 1.1.0. The existing FFFF and MI codecs
reproduce all 67 frozen 1.0.6 builder vectors.

### TSC SensAI Mattress

**App:** [TSC SensAI Mattress](https://play.google.com/store/apps/details?id=com.mmzn.almattress) 1.9 (21), `com.mmzn.almattress`

**Status:** Not yet tested

#### Setup

Use the exact Bluetooth name, including capitals and suffix. A known name or
the shared service can suggest this app. Setup checks the live name, address
and Bluetooth roles. There is no separate PIN. The first part before an
underscore selects `MM` for a water pad. Otherwise the part before a hyphen
selects a [model](#sensai-models). Other names starting with H, M or D open
the app's initial firmness page. Choose this route only for a mattress you
already use with SensAI.

#### Controls

- A motor model starts with left head and foot targets. A three- or four-motor
  report adds right controls on a two-sided model.
  The app writes both foot targets to the same slot, even when it displays
  separate foot levels. Presets and target changes are single commands.
- For automatic firmness, anti-snore and the choice of Sleep aid or Floating,
  the other fields stay unchanged. Manual firmness needs a volume report.
  Select shoulder, waist or hip on a three-zone side. A six-zone side also
  has back, spine and leg. The volume report determines which encoder to use.
- Each warm tile sends its temperature and timer together. Wait for the bed
  to report both settings for that tile on the current connection before
  changing either. Use Refresh settings if the readings are missing.
- The kneading selector offers Off, Massage and Traction. Calm has its own
  switch. Models with vibration send the current level even when turning
  vibration off.
- Turn on the MM side before adjusting its temperature, mode, heating or
  cooling, or timer. Turning it on sends only the power change.
- All models have intensity, a sleep window and travel limit settings.
  Changing travel limits changes calibration. Limit and child lock buttons
  are disabled by default and require confirmation. Finish records a limit
  and cannot stop movement.

See the [control ranges](#sensai-control-ranges), [side commands](#sensai-side-controls), [firmness examples](#sensai-firmness)
and [settings](#sensai-settings-and-travel-limits).

#### Timing

The link stays connected for feedback. See the [timing table](#sensai-models)
for the initial queries, the clock after enabling an alarm and the intervals
when incoming settings are ignored. If a reply is lost, Home Assistant
accepts the next report after that interval without resending the command.
Use Refresh settings or Refresh versions to request another report.

#### Notifications

The motor count comes from `81`. Record `55` supplies presets and raw levels,
with a shared foot reading for three motors and separate readings for four.
`8D` reports the child lock. Echoes in `5B` clear pending motor, mode, intensity
or kneading changes. A sleep window echo requests fresh settings. Echoes do
not establish that a movement finished.

Air modes come from `68` and `69`. Volumes (`62`, `8B`) and pressures
(`63`, `8C`) use big-endian words. On a six-zone side the display reads
words 0, 1, 3, 4, 5, 2 in zone order. The mask encoder uses that order for
bits, while the word encoder writes slots 0, 1, 5, 2, 3, 4. Three-zone
layouts use consecutive slots. Heart and breathing rates come from `72`.
The left readings wait for current pressure. Zero readings are unavailable.

Warm settings and activity come from `66` and `6F`. Kneading uses one
half of `7E` per side. MM uses `E7` for power, current and target temperature,
mode, direction and the water warning on each side, and `E8` for timers. Settings include intensity (`75`),
sleep window (`58`), alarms (`6A` and `6B`) and version text (`14` and `15`).

#### Services

Use [SensAI actions](../SERVICES.md#tsc-sensai-mattress) for several firmness
zones or a sleep window. [Set alarm](../SERVICES.md#set_alarm) edits a single
slot after the bed reports all three. The switches keep the saved times and
repeat days. [Set bed clock](../SERVICES.md#sync_clock) uses Home Assistant's
local wall time interpreted in UTC+8, the same conversion as the app.

#### Evidence

Based on the direct Bluetooth controls in TSC SensAI Mattress 1.9 (21).

### AI MATTRESS

**App:** [AI MATTRESS](https://play.google.com/store/apps/details?id=com.mmzn.cloudsteward) 3.6.4 (380), `com.mmzn.cloudsteward`

**Status:** Not yet tested

#### Setup

Use a Bluetooth adapter or proxy that supplies the raw advertisement.
Home Assistant chooses a scanner with a fresh matching packet, then
checks the connected scanner, address, selected peripheral name and
required channels before sending commands. Setup itself writes no controls. No PIN is required.

The scan prefixes in the [table](#ai-mattress-models) ignore case. The
model token before the first dash is case sensitive. The second word can
also enable air, motion or heating, as in `KUKA S8`. It cannot enable
single-side mode, rate readings or massage. A bare M3 name fails the scan
filter. An advertisement such as `D M36S` can accompany the peripheral
name `M36S-123`. With `D M36S` as the peripheral name, both sides appear
and rate readings stay hidden.

The prefix before an underscore selects `sofa` or `MM`. A name starting
with NEX in any case selects a water pad. A pad name containing `_S` or
`-S` keeps the zones linked. L22 has its own firmness controls.

#### Controls

- Motion requires a fresh motor layout and an unlocked report. Levels run
  from 0 to 20. A three-motor bed shares one foot target. On four motors
  each side has its own foot target. Recalling saved levels always uses the
  shared foot slot. Set a flat timer in minutes up to 60. After a child lock
  change, movement waits for the bed to report that it is unlocked.
- Air models offer automatic firmness, anti-snore, sleep aid, floating and
  zone adjustments. Wait for the configured levels before changing zones.
  L22 has one level per side. D2 offers calming massage, massage, traction
  and vibration with adjustable strength. D3 omits vibration.
- Heated beds have two tiles per side. Set temperature or timer separately.
  Schedules have their own four-tile list, even when manual controls
  only show one side. Applying all schedules needs complete settings
  for every tile.
- On a water pad, use the left thermostat when linked. Separating the
  zones sends the full left plan list to the right. Wait for the pad
  to report the right plans before editing them. If the pad returns
  a partial or conflicting list during the copy, refresh settings
  after the transfer to confirm the plans.
  If the transfer is interrupted, refresh settings and repeat the separation
  or link the zones again before changing a side. If the right plan is
  still incomplete, wait for a full report or repeat the copy before
  editing any plan that affects the right side. Pad controls
  include timers, fan, buzzer, sleep plans and anti-mite cycles. Wait for
  the pad to report its mode before changing power or fan speed. Confirming
  a timer in separate mode turns the other zone off. Stop an
  active cycle before changing its duration. Two hours requires a third
  firmware component of at least 49. The unit report takes precedence over
  the firmware suffix, which allows switching from 200 upwards.
- Sofa controls include a sitting reminder, support and electric levels,
  two mode selectors and support recall. Choose Off to clear a mode.

Travel limits, quality testing, child lock, layout changes and restore
controls require confirmation and start disabled. MM names and receivers
with the pad settings restriction hide travel limits, sleep intervals,
adaptive intensity and quality testing. Restore remains available. An MM
name selects factory reset. Check the device before confirming.

#### Timing

The [connection table](#ai-mattress-models) lists the feedback delays.
Writes use consecutive fragments that fit the live link. A receiver that
rejects a long fragment can fall back to 20 bytes. Each adjustment sends
one message. Cancelling a queued adjustment prevents submission. Once
submitted, its fragments finish on the same connection or time out. **Stop**
also ends a movement on the way, see [STOP](#stop-and-release-behavior). On a
model without motors the `stop_all` action cancels pending commands and
returns an error, because the mattress has no stop command.
Turning on a pad and setting a temperature together sends power first,
then the temperature on that connection.

#### Notifications

The bed reports motor count, lock, levels, presets and timers. Air models
report configured and actual pressure. Some models also report heart
and breathing rates. Thermal reports include schedules, temperatures,
heating, remaining time and pad warnings. A change to a single alarm
preserves the other two slots from that side's latest report. Refresh
settings if lists are missing. The two sides report sleep plans separately.

#### Services

Use [AI MATTRESS controls](../SERVICES.md#ai_mattress) for multi-zone
edits, saved values and plans. Use [Set alarm](../SERVICES.md#set_alarm)
on models with alarms and the shared clock action for local time.

#### Evidence

Based on AI MATTRESS 3.6.4 (380). The controls have not been verified
on physical hardware.

## Notes

### Analysis provenance

Based on Stareep 1.1.0 (17) and 希瑞智能床 1.0.2 (8), package `com.dreame.yuexsleep`,
and Stareep 1.0.6 (12), package `com.dreames.yuexsleep`. The SensAI profile uses TSC SensAI
Mattress 1.9 (21), package `com.mmzn.almattress`.
