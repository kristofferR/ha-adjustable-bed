# RUF, W.Silver, AMERICANSTAR, Bailey and TX apps

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

## Known Models

- RUF uses the fixed six-button BQRM remote, including names recognized by its app.
  RUF beds used with DewertOkin's older app have their own
  [RUF Betten Motor](okin-nframe.md#ruf-betten-motor) profile.
- W.Silver Products: 573 receiver layouts to choose from, including its B6RM, Y2RM, U1RM,
  A6RM, UFRM, A8RM, UVRM, O1RM, DIRM, FJRM, AWRM, AXRM, JPRM and ACRN choices.
- AMERICANSTAR: 532 remote models; Bailey's Bed Control: 572; TX: 495. Setup
  lists each app's own models. The model sets which controls you get, as in the
  app; it does not tell how many motors your bed has.
- The separately selected sleep receiver advertises a name containing the
  case-sensitive text `HJ_Bed`. RUF does not expose that receiver.
- The older AMERICANSTAR Comfort Bed profile is a different app and controller.
  See [ORE comfort-bed profiles](keeson.md#ore-comfort-bed-profiles).

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [RUF \| Betten Motor 2](https://play.google.com/store/apps/details?id=com.desarketing.ruf_betten_motor2) 1.1.9 | `com.desarketing.ruf_betten_motor2` |
| ✅ | [W.Silver Products](https://play.google.com/store/apps/details?id=com.richmat.wsilver2) 1.1.23 | `com.richmat.wsilver2` |
| ✅ | [AMERICANSTAR](https://play.google.com/store/apps/details?id=com.richmat.americanstar) 1.0.0 | `com.richmat.americanstar` |
| ✅ | [Bailey's Bed Control](https://play.google.com/store/apps/details?id=com.richmat.bailey2) 2.1.21 | `com.richmat.bailey2` |
| ✅ | [TX](https://play.google.com/store/apps/details?id=com.richmat.tx) 1.0.0 | `com.richmat.tx` |

## Features

| Feature | RUF | W.Silver / AMERICANSTAR / Bailey / TX |
|---------|-----|--------------------------------------|
| Motor Control | Head, foot, combined | The selected model's motors and buttons |
| Memory Presets | No | Model-specific recall and separate save buttons |
| Massage | No | The model's buttons; intensity sliders once the bed reports them |
| Lights | No | The model's buttons; color and timeout controls once the bed reports them |
| Position Feedback | No | Angle sliders on models that report angles, measured again after a preset, memory or angle target |
| Diagnostics | Once the bed answers | Once the bed answers |
| Waist Mattress | Appears once the powered mattress reports in | Appears once the powered mattress reports in |
| Normal Mattress | No | W.Silver, AMERICANSTAR and TX only: choose it in setup; appears once the powered mattress reports in |
| Waist Mattress Alarm | Once or daily, once the mattress reports in | Same on models with a waist mattress |
| Countdown / Indexed Alarms | No | On models that have them, once the bed answers |
| Weekly Alarms | No | On models with weekly alarms |
| Clock Sync | No | W.Silver calendar models and versioned countdown alarm pages |
| Sleep Monitoring / Intervention | No | Separate receiver, added as its own entry |
| PIN or pairing | Not needed | Not needed |

## Detection / Setup

1. Select the exact app name in setup. Shared Bluetooth services and four-character
   names cannot identify which app layout a bed uses.
2. RUF always selects its fixed BQRM remote. A recognized Bluetooth name can put
   RUF in the setup choices, including `Cool Touch`, `MNRN` and `MPRN`. Home Assistant
   reads a four-character code at the start of the name when it ends there or is
   followed by a non-letter, such as a digit or space. A mixed-case model code may
   need manual setup if its advertisement has no recognized Bluetooth service UUID.
   Choose the app you use with the bed. For the other apps, choose **Automatic
   (recommended)** to use the first four characters of the Bluetooth name,
   ignoring case, or pick an explicit model. Those apps need a model choice for
   `QRRM` and `Cool Touch`.
3. Only choose a model ending in "with normal mattress" if your W.Silver, AMERICANSTAR or TX bed
   actually provides that function. The normal app constructors do not enable it.
   The apps can consume a saved Boolean enabling this page, but the origin and
   prevalence of old saved records are unknown. HA's explicit choice represents
   that capability choice; it does not read an app's saved history.
   A new, valid, powered normal initialization is also required. VER1/VER2 pages
   do not enable normal-mattress controls.
4. For the separate sleep device, add the row for its app: **W.Silver Products
   separate sleep receiver**, **AMERICANSTAR separate sleep receiver**, **Bailey's
   Bed Control separate sleep receiver** or **TX separate sleep receiver**, and
   select that receiver's address. Its GATT roles
   differ from the bed remote. Device attributes must arrive before settings can
   be changed. A source-single receiver in single mode cannot switch user mode.

Each physical address has its own app, model, capabilities and notification
buffer. Two-address pairs use Home Assistant's side routing.
Close the phone app before connecting from HA.

### W.Silver Products

Choose **UFRM** for a BT3000 or BT3000FH that uses the W.Silver Products app.
Its countdown alarm is available when the receiver reports alarm support.
The **USB music** switch on D1RN, E2RN and ENRN is disabled by default.
Enable it in the entity registry if you use the bed's USB playback. The
integration reads the reported USB mode before deciding whether to toggle it.

Choose short receiver IDs such as **2I**, **3I** or **4I** explicitly. When
the receiver reports version 2, these three layouts offer angle and sync
controls. **4I** also offers head and foot massage intensity sliders and a
combined raise control. **VHRN** is a separate receiver with its own movement
and preset controls.

If the receiver reports its version or speech controls after setup, Home
Assistant updates the buttons and covers on the current connection. A saved
button can mean something different on a replacement receiver. If its action
has changed, pick the new control before trying again. For a pair with
changing layouts, use simultaneous connections to check both sides before
sending a shared command.

When the bed reports its countdown alarm capability, use **Set alarm**.
Single-slot layouts offer the wake actions for that receiver. A versioned
call page also needs a matching wake-position map. **7IRM**
uses slots 1–3 for memory positions 1–3 on its versioned alarm page.
Use **W.Silver countdown alarm** for those three slots on **AMRN**. Its
weekly calendar still uses **Set alarm**. To clear a W.Silver countdown
slot on AMRN, omit the time. **Sync clock** sends the local hour, minute
and second to the versioned countdown page. The weekly calendar uses the
epoch, zone offset and local calendar time.

If two pending writes can produce the same receipt, Home Assistant keeps the
last confirmed countdown status. This includes repeated writes for the same
slot and outcome, and overlapping cancellations of slot one and anti-snore.
A new Bluetooth connection clears the pending receipts.

On **ESRN**, **Alarm Mode** is available after an ordinary or version 1
receiver reports alarm support. Set a time, choose **Alarm Mode**, and enable
**Confirm wake action**. A time equal to the current local minute uses a
24-hour countdown. To cancel, turn the alarm off with **Set alarm**.
The physical action at alarm time is undocumented.

The **Music Lock** tap on **EGRN** and **F2RN** is omitted because the
receiver effect is unknown. Their other bed audio controls are available.

With the normal mattress selected in setup, the leg support controls and
separate left and right settings appear when the bed reports that the mattress
is powered. Use **Mattress leg support duration** to set the timer for each side.
Choose pressure, heat area, level and duration, or a mattress program.
Each side can have a vibration alarm that runs once or daily.

<!-- generated:wsilver-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Control | Frame in mode 0 |
|---|---|---|
| DURN | Toggle swing | `6E 01 00 D8 47` |
| DURN | Swing sleep | `6E 01 00 76 E5` |
| DLRN | Toggle swing | `6E 01 00 D8 47` |
| DLRN | Cycle swing mode | `6E 01 00 D6 45` |
| DJRN | Timing levelling | `6E 01 00 FE 6D` |
| DKRN | Timing levelling | `6E 01 00 FE 6D` |

| Operation | Example at 22:45:12 local time |
|---|---|
| Call-page clock | `6E 13 16 2D C4` / `6E 14 0C FF 8D` |
| Memory 1 countdown in 15 minutes | `6E 05 0F 00 82` / `6E 06 00 2E A2` |
| ESRN Alarm Mode countdown in 15 minutes | `6E 05 0F 00 82` / `6E 06 00 F5 69` |
| Slot 3 countdown in 15 minutes | `6E 05 0F 03 85` / `6E 06 00 30 A4` |
| Clear countdown slot 3 | `6E 05 00 03 76` / `6E 06 00 00 74` |

| Normal mattress control | Property byte |
|---|---|
| Pressure | `01` |
| Heat level | `02` |
| Heat duration | `03` |
| Heat area | `04` |
| Mode | `05` |
| Leg support duration | `07` |
| Sleep duration | `09` |
| Leg support direction and stop | `06` |
| Vibration alarm | `0B` |
<!-- /generated -->

On the models listed under [Legacy command mode](#legacy-command-mode), a
standalone bed on the legacy route offers a **Legacy command mode** select.
The choice is saved for that receiver and model. Selecting a mode sends no
Bluetooth write. The labels match the app, and their physical meaning still
requires hardware validation.

## Protocol Details

The first present service in this ordered table selects the fixed roles.

| Order | Service UUID | Write Characteristic | Notify Characteristic |
|-------|--------------|----------------------|-----------------------|
| N1 | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |
| W1 | `0000fee9-0000-1000-8000-00805f9b34fb` | `d44bc439-abfd-45a2-b575-925416129600` | `d44bc439-abfd-45a2-b575-925416129601` |
| W2 | `0000fee9-0000-1000-8000-00805f9b34bb` | `d44bc439-abfd-45a2-b575-925416129622` | `d44bc439-abfd-45a2-b575-925416129611` |
| W3 | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe2-0000-1000-8000-00805f9b34fb` | `0000ffe1-0000-1000-8000-00805f9b34fb` |
| W4 | `0000fff0-0000-1000-8000-00805f9b34fb` | `0000fff2-0000-1000-8000-00805f9b34fb` | `0000fff1-0000-1000-8000-00805f9b34fb` |

If fixed roles lack suitable properties, fallback visits the first service other
than `1800`/`1801`, retaining the last writable and last notifying characteristic.
A dual write/notify characteristic supplies the write role in this fallback.
Missing fixed characteristics reject an incomplete known service.

### Packet Format

| Family | Format |
|--------|--------|
| Remote button | `6e 01 MODE OPCODE SUM8` (mode `00` by default) |
| Legacy absolute angle | `6e 88 (30 OR axis-bits<<2) abs(angle) SUM8` |
| Legacy motor mode | `6e 88 (10 OR mode-bits<<2) 00 SUM8` |
| Legacy massage intensity | `6e 88 a0 ((foot AND 7)<<3 OR (head AND 7)) SUM8` |
| VER2 absolute angle | `6e 20 0a 01 03 01 axis 00 abs(angle) SUM8` |
| VER2 motor mode | `6e 20 09 0b 02 01 00 mode-index SUM8` |
| VER2 massage intensity | `6e 20 09 02 01 01 zone intensity SUM8` |
| Normal mattress | `5e side property value SUM8` |
| Waist mattress | `5e 03 property value SUM8` |

`SUM8` is the low byte of the sum of all preceding bytes. The controller builds
immutable frames and serializes commands. VER2 Map2 controls require the exact
`2i`, `3i` or `4i` model and a `0002` version reply, in Bailey or AMERICANSTAR.
Other models retain their own primary map. No bytes are inferred from a brand.

### Write Mode

The apps do not override the Android characteristic's runtime write type.
HA chooses write-without-response when advertised, otherwise write-with-response.
Notification subscription uses Home Assistant/Bleak's descriptor handling.
No app-specific MTU request, BLE PIN or cryptographic handshake is added.

## Commands

### Motor Control

These are the fixed RUF remote's commands. The other apps use their selected
model's exact mappings, which can assign the same opcode to a different axis.

| Command | Bytes | Description |
|---------|-------|-------------|
| Head up | `6e01002493` | Held movement |
| Head down | `6e01002594` | Held movement |
| Foot up | `6e01002695` | Held movement |
| Foot down | `6e01002796` | Held movement |
| Both up | `6e01002998` | Held movement |
| Both down | `6e01002a99` | Held movement |
| Release | `6e01006edd` | Fresh, uncancelled cleanup write |

### Legacy command mode

<!-- generated:ruf-richmat-legacy-command-modes -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| App | Command modes and mode byte | Models |
|---|---|---|
| W.Silver Products | Left `00`, Right `01` | `6hrm`, `a7rn`, `a8rn`, `acrn`, `adrn`, `arrn`, `bgrn`, `blrn`, `bmrn`, `burn`, `c3rn`, `dirm`, `fnrm`, `ghrm`, `gsrm`, `h4rm`, `j7rm`, `jmrm`, `karm`, `kurm`, `l7rm`, `myrm` |
| W.Silver Products | Mode 1 `00`, Mode 2 `01`, Mode 3 `02` | `7irm`, `awrn`, `b1rn`, `c4rn`, `c6rn`, `curn`, `cwrn`, `gorm`, `ktrm`, `kwrm`, `l5rm`, `lkrm`, `lprm`, `mbrm`, `n2rm`, `n3rm`, `n4rm`, `n5rm` |
| AMERICANSTAR (Richmat app) | Left `00`, Right `01` | `6hrm`, `a7rn`, `a8rn`, `acrn`, `adrn`, `arrn`, `bgrn`, `blrn`, `bmrn`, `burn`, `c3rn`, `dirm`, `fnrm`, `ghrm`, `gsrm`, `h4rm`, `j7rm`, `jmrm`, `karm`, `kurm`, `l7rm`, `myrm` |
| AMERICANSTAR (Richmat app) | Mode 1 `00`, Mode 2 `01`, Mode 3 `02` | `7irm`, `awrn`, `b1rn`, `c4rn`, `c6rn`, `curn`, `cwrn`, `dprn`, `gorm`, `ktrm`, `kwrm`, `l5rm`, `lkrm`, `lprm`, `mbrm`, `n2rm`, `n3rm`, `n4rm`, `n5rm` |
| Bailey's Bed Control | Left `00`, Right `01` | `6hrm`, `a7rn`, `a8rn`, `acrn`, `adrn`, `arrn`, `blrn`, `bmrn`, `burn`, `c3rn`, `dirm`, `dxrn`, `dyrn`, `dzrn`, `e3rn`, `eurn`, `f7rn`, `f9rn`, `fnrm`, `ghrm`, `gsrm`, `h4rm`, `j7rm`, `jmrm`, `karm`, `kurm`, `l7rm`, `myrm` |
| Bailey's Bed Control | Mode 1 `00`, Mode 2 `01`, Mode 3 `02` | `7irm`, `awrn`, `b1rn`, `bvrm`, `bwrm`, `c4rn`, `c6rn`, `curn`, `cwrn`, `dprn`, `gorm`, `ktrm`, `kwrm`, `l5rm`, `lkrm`, `lprm`, `mbrm`, `n2rm`, `n3rm`, `n4rm`, `n5rm` |
| Bailey's Bed Control | Left `01`, Right `00` | `bgrn` |
| TX (Richmat app) | Left `00`, Right `01` | `6hrm`, `a7rn`, `a8rn`, `acrn`, `adrn`, `arrn`, `bgrn`, `blrn`, `bmrn`, `burn`, `c3rn`, `dirm`, `fnrm`, `ghrm`, `gsrm`, `h4rm`, `j7rm`, `jmrm`, `karm`, `kurm`, `l7rm`, `myrm` |
| TX (Richmat app) | Mode 1 `00`, Mode 2 `01`, Mode 3 `02` | `7irm`, `awrn`, `b1rn`, `c4rn`, `c6rn`, `gorm`, `ktrm`, `kwrm`, `l5rm`, `lkrm`, `lprm`, `mbrm`, `n2rm`, `n3rm`, `n4rm`, `n5rm` |

| Mode byte | Head Up | END |
|---|---|---|
| `00` | `6E 01 00 24 93` | `6E 01 00 6E DD` |
| `01` | `6E 01 01 24 94` | `6E 01 01 6E DE` |
| `02` | `6E 01 02 24 95` | `6E 01 02 6E DF` |
<!-- /generated -->

The app shows these rows on the legacy motor page of every model whose
single-bed group has a command-mode map. Home Assistant keeps mode `00` until a
mode is selected. On Bailey BGRN this corresponds to Right. Each supported legacy
motor, preset, memory, massage or button command captures the selected mode and
receiver session when it starts. Repeats and END use that mode on the same
session. If the session drops before END, it is skipped. **Stop** sends END in
the selected mode. While a position may run, it taps a motor key first, see
[How Stop ends a position](richmat.md#how-stop-ends-a-position).

This select is available only on the listed models of a standalone entry.
CALL motor-mode writes, light color and duration, diagnostics and mattress
commands use their own builders.

### Presets and Memory

Only controls present in the selected app/model/page are exposed. A save button
is separate from recall; a long-code field alone never enables a held command.

| Catalog action | Mode-zero frame | Caveat |
|----------------|-----------------|--------|
| Flat | `6e010031a0` | Some model pages hold this command at their own interval |
| Zero gravity | `6e010045b4` | Exposed as a preset only with a matching app label |
| Anti-snore | `6e010046b5` | Model-specific |
| TV | `6e010058c7` | Model-specific |
| Lounge | `6e010059c8` | Model-specific |
| Memory 1 / 2 / 3 recall | `6e01002e9d` / `6e01002f9e` / `6e0100309f` | Contiguous slots only |
| Memory 1 / 2 save | `6e01002b9a` / `6e01002c9b` | The catalog must contain the save control |
| Memory 3 save | `6e01002d9c` or `6e0100b322` | Exact app/model mapping; Bailey preserves its B3 mapping |
| Memory 4 / 5 recall | `6e0100b221` / `6e0100f463` | Model-specific |

### Lights, Massage and Diagnostics

| Command | Bytes or formula | Gate |
|---------|------------------|------|
| Light toggle | `6e01003cab`, then release | Model button |
| RGB | `6e0cff R SUM1` followed by `6e0d G B SUM2` in one 10-byte write | LED reply/page |
| Light timeout | `6e0b HH LL SUM8`; `HH LL=ffff` for always on | LED page 0–300 seconds; button-light page 0–15 minutes |
| Start diagnostics | `6e88c210c8` | Diagnostic capability reply |
| Stop diagnostics | `6e88c220d8` | Diagnostic capability reply |
| Smart set lock toggle, after a confirmation | `6e010084f3`, no release | Model's legacy smart-set-lock control |
| Aroma timing | `6e 1b/1c/1d value 00 SUM8`, 150 ms between writes | Model and aroma reply |

Massage buttons, timers, heat, resets and additional app-labelled actions use
only their app/model catalog bindings. A model with more than one of the 10, 20
and 30 minute massage timers shows them as one **Massage timer** select
(durations only); each option sends that timer's button command. Slider ranges come from that model's
entities; feedback clamps to those ranges. A checksum or GATT completion does
not prove that a physical operation succeeded.

### Mattress Settings

| Normal property | Values |
|-----------------|--------|
| `01` Pressure | `01/02/03` low/medium/high |
| `02` Heat level | `00` off, `01/02/03` low/medium/high |
| `03` Heat duration | `01/02/03/04` = 2/4/6/8 hours |
| `04` Heat area | `00/01/02/03` = off/back/legs/both |
| `05` Mode | `00/01/02/03/04` = off/sleep/wake/decompress/leg |
| `06` Pillow | `00/01/02` = stop/up/down; one movement write and explicit stop |
| `07` Pillow duration | `01/02/03` = 20/40/60 minutes |
| `09` Sleep duration | `01/02/03` = 15/20/30 minutes |
| `0b` Alarm | Cancel `10`; save uses the 10-byte format below |

Normal `side` is `01` left or `02` right. No power or side-selection write is
invented from receive-only fields. Normal pillow cancellation always sends its
own `5e side 06 00 SUM8` release, without a generic `6e` release or held refresh.
W.Silver uses properties `06` and `07` for leg support and adds the lumbar
program (`05`) to the mode options.

| Waist property | Values |
|----------------|--------|
| `01` Mode | `00` off; `01..03` left relax/wake/decompress; `04..06` right; `07..09` both |
| `02/03/04` Heat left/right/both | `00/01/02/03` = off/2/4/8 hours |
| `05/06/07` Pressure left/right/both | `01/02/03` only |
| `08/09/0a` Duration left/right/both | `01/02/03` = 15/20/30 minutes only |
| `0b` Alarm | Cancel `10/11/12` left/right/both |

Bailey's waist pressure/duration zero values are feedback or builder-domain
values, not live UI controls. They are not offered as an Off command.

### Alarms

| Family | Bytes | Action |
|--------|-------|--------|
| Countdown | `6e05 minute-low slot SUM8`, then `6e06 minute-high action SUM8` | Existing `set_alarm` action; slot 0 or model-gated 1–3 |
| Normal mattress | `5e side 0b repeat intensity H M nowH nowM SUM8` | `set_alarm` with `mattress_side`; repeat `01` once / `02` daily (all seven weekdays) |
| Waist mattress | `5e03 0b repeat side intensity H M nowH nowM SUM8` | Existing `set_alarm` action |
| Weekly save/toggle | `6e200d050101 slot bed H M mode week SUM8` | `set_alarm` with `slot` |
| Weekly delete | `6e2008050201 slot SUM8` | Not offered; `enabled: false` disables the slot |
| Weekly query | `6e2008050100009c` | Sent before clock synchronization and after a change |

Weekly slots are 1–7. Mode is an exact position opcode in the selected model's
alarm list. Besides the presets and memories, these lists offer Under-bed light
(`BF`, `wake_action: light`) on the weekly alarm of AMRN, C3RN, C4RN, C6RN and
N2RM–N5RM, and Reading (`F2`, `wake_action: reading`) on the countdown alarm of
B9RN and EKRN and the weekly alarm of DRRN.
New records use bed 0; editing preserves a received record's bed.
After a change, the alarm sensor rebuilds its list from the receiver's query
replies, removing cached slots that are no longer reported.
Week bits 7 through 1 mean Monday through Sunday; bit 0 enables the alarm.
An empty weekday list means once. Clock synchronization sends epoch seconds
(big endian) with whole raw timezone hours, then local year-minus-1970,
month/day/hour/minute/second. The app format loses DST/fractional-hour precision.

## Position Feedback / Notifications

- Version replies select legacy, `0001`, or the supported `0002` model path.
- RUF starts with an empty receive buffer on a new Bluetooth link. Home Assistant
  accepts a diagnostic capability report even after music state arrives.
  Complete waist and diagnostic notifications replace an older incomplete reply
  and must pass their own checksum before updating state. Music uses complete
  five-byte records, and volume and intensity need the current music state.
  The parser drops incomplete music records so that split waist and diagnostic
  reports can still be assembled.
- `6e901`, `6e903`, `6e90a`, `6e904` carry motor mode, signed angle, paired
  massage intensities and memory-arrival state. The duplicate lock prefix is
  shadowed by massage in the app; no independent lock state is invented.
- `6e20` carries extended motor, range, massage, mode and calendar records.
  RUF's extended angle offset differs and does not expose a generic slider.
- After an angle target, or a preset, memory recall or Flat sent as one frame,
  the command stays open while the bed moves, so the link is kept in every
  connection mode. Angle and arrival frames the bed sends are only listened to.
  Once they are quiet for 2 s the angle queries of connection setup are sent
  again until the answers agree. Stop, a newer command or a lost link ends it at
  once, and it gives up after 90 s. RUF shows no angle and is not followed.
- Exactly 28-byte powered/checksummed `5e1a` initialization enables an explicitly
  selected normal mattress; exactly 31-byte powered/checksummed `5e1b` enables
  waist controls. `5e01/02` and `5e03` update the respective state families.
- Waist warmth initialization routes by property key; duplicate keys use the
  last reported value. RUF reads pressure and duration from each side's own
  fields. Alarm and setting replies arrive asynchronously.
- Malformed/partial frames are bounded before indexing. HA does not reproduce
  the phone apps' malformed-frame crashes, shared-buffer races or lossy fanout.

## Separate Sleep Receiver

**Service UUID:** `2320567c-05cf-6eb4-c341-772851827e1b`

**Write / Notify Characteristic:** `26f66991-68ee-c2be-444d-b95c3f2dc38a`

**Format:** `fa LENGTH CRC TYPE PAYLOAD`, where LENGTH is payload length + 2.
CRC covers TYPE and PAYLOAD, initial 0, reflected polynomial `8c`, no final XOR.

| Command | Exact bytes |
|---------|-------------|
| Heartbeat | `fa025e01` |
| Single-user mode | `fa059614010301` |
| Double-user mode | `fa057414010302` |
| Left intervention off / on | `fa055914010100` / `fa050714010101` |
| Right intervention off / on | `fa050c14010200` / `fa055214010201` |
| Attribute acknowledgment | `fa0330a512` |
| Time response | Type `05`, current epoch bytes reversed to little endian |

Type `11` reports Left/Right `HD` heart rate, `BD` breathing rate, `IsOnBed`
and `IsMove`. Rates are raw integers; a status equals true only when its value
is exactly 1. Type `12` attributes are acknowledged before JSON parsing.
`SDModeSet==2` means double, `LI/RI==1` enable intervention. Operation replies
are `a5 14 kind result`: kind 1/2 intervention is on for result 1; kind 3 is
 double for result 2. They are not generic success/failure codes. SDK write
completion is separate. No Wi-Fi or firmware administration action is exposed.

## Command Timing

| App/path | Refresh / release |
|----------|-------------------|
| RUF remote | 150 ms refresh; immediate explicit release |
| Bailey held controls | 80 ms refresh; 120 ms release |
| Bailey one-shot controls | One write; 100 ms natural completion release |
| W.Silver Products | 80 ms held refresh; 100 ms after a tap; 120 ms after a hold |
| AMERICANSTAR / TX | Per-widget refresh, usually 100 ms; 120 ms release |
| AMERICANSTAR CERM/ELRM structured Flat | Model catalog preserves 3000 ms KEEP interval |
| Legacy initialization | RUF/Bailey/AMERICANSTAR/W.Silver start at 100 ms; TX at 300 ms; another 300 ms before queries |
| Query spacing | Legacy/VER2 300 ms; VER1 400 ms |
| Angle queries after a one-frame move | VER1: the four motor queries, 400 ms apart; VER2: motor 1 and the extended angle record, 300 ms apart |
| Separate sleep receiver | Subscribe after 1 second; heartbeat immediately after subscription, then every 5 seconds; 300 ms setting pacing |

Bailey 2i exposes Flat on the legacy and VER2 motor pages. Home Assistant sends
one Flat frame and schedules END 100 ms later. In the VER2 app, releasing a
tap while it is still queued sends the key once and schedules END after 120 ms.
Releasing a tap the worker already picked up adds no second command.

W.Silver legacy initialization sends Exit One Minute and Diagnostics, with
additional capability queries for the selected receiver and mattress.
Models with the USB switch also read the USB state. Version-2
initialization queries motor mode, motor position, massage and alarm support,
then reads the extended position, range, sync and massage records.
TX omits Music USB from both initialization lists. Query completion is not a semantic acknowledgment.
HA's configured pulse count bounds movement and protocol-specific release is
attempted even after cancellation. Physical timing and firmware stop behavior
still require real-user confirmation.

## Notes

Wi-Fi provisioning, SSID/password settings, bed-network administration, cloud
accounts/reporting, firmware administration, phone speech recognition/audio,
and phone UI infrastructure are outside this integration's product scope.
BedTech is a separate follow-up and is not covered by these app profiles.

### Analysis provenance

Based on `com.desarketing.ruf_betten_motor2` 1.1.9, `com.richmat.wsilver2`
1.1.19 and 1.1.23, `com.richmat.americanstar` 1.0.0, `com.richmat.bailey2` 2.1.21 and
`com.richmat.tx` 1.0.0.
