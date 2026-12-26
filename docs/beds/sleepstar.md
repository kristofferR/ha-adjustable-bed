# SleepSpa S9000AI (SLEEPSTAR)

**Status:** Not yet tested

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed)

## Known Models

- SleepSpa S9000AI device class, advertised as `SLEEPSTAR` (single-side and
  dual-side variants)

> [!WARNING]
> This is a CB37 sleep-monitor session over Nordic UART. Bed actions use
> StarCode, but every StarCode packet is tunneled through the CB37 transparent
> control-box route. It must not be configured as Sleepy's BOX25 or Okin CB35.

## Apps

| Analyzed | App | Package ID |
|----------|-----|------------|
| ✅ | [SleepSpa](https://play.google.com/store/apps/details?id=com.dot.bedding.sleepspa.sleep_spa) 1.3.7 (build 37) | `com.dot.bedding.sleepspa.sleep_spa` |

## Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head, feet, lumbar, neck, Auxiliary 2; shared STOP |
| Position Feedback | ✅ 0-100% for the five motors |
| Direct Position | ✅ Move a motor straight to a position |
| Presets | ✅ Flat, TV, Zero-G, Anti-Snore, Lounge, back and legs up |
| Memory Presets | ✅ Two slots, recall and save; TV, Zero-G and lounge saves; reset saved positions |
| Lighting | ✅ On/off, brightness 0-6, seven colors |
| Sonic Massage | ✅ Head, foot and combined intensity 0-6; five modes; 30/40/50 Hz frequency; 10/20/30-minute timer; sonic mode, massage or music |
| Alarms | ✅ Sleep and wake-up alarms through `set_alarm`: position, light, sonic massage and duration |
| Sleep Monitor | ❌ Not available in Home Assistant |
| Environment | ❌ Not available in Home Assistant |
| Audio | ✅ Music track, play/pause and speaker volume; USB music; white, pink or brown noise and its volume; sound presets and reset |

## Protocol Details

**Service UUID:** `6E400001-B5A3-F393-E0A9-E50E24DCCA9E` (Nordic UART)
**Write Characteristic:** `6E400002-B5A3-F393-E0A9-E50E24DCCA9E` (TX, write without response)
**Notify Characteristic:** `6E400003-B5A3-F393-E0A9-E50E24DCCA9E` (RX, notify)
**Format:** CB37 envelopes; StarCode bed actions inside the transparent control-box route

There is no application PIN, authentication exchange, encryption wrapper,
nonce, or outer checksum. The environment-sensor payload alone uses an inner
CRC-16/MODBUS value.

### Transparent control-box route

```text
AA 00 00 09 02 LL [StarCode payload]
```

`LL` is the one-byte StarCode payload length. Example STOP:

```text
AA 00 00 09 02 07 5A 01 03 10 30 0F A5
```

The [Okin 5A codec](okin-5a.md#starcode-frames) builds every StarCode frame:

| StarCode frame | Bytes |
|----------------|-------|
| Normal action | `5A 01 [32-bit key, big endian] A5` |
| Extended value | `5A E0 04 key value value2 value3 A5` |
| Direct motor position | `5A F0 03 zone position 00 A5` |
| Query | `5A key 00 A5` |
| Date/time | `5A 14 07 YY MM DD weekday hh mm ss A5` (YY is year − 4000 as one byte, `4A` for 2026) |

Position is clamped to 0 through 100 and zones 0 through 4 address the five
controllable actuator parts.

### Sleep and environment routes

Sleep queries use:

```text
2A 00 00 family command length [payload]
```

Environment MODBUS messages use:

```text
AA 00 00 09 03 LL [MODBUS payload] crcLo crcHi
```

### Session sequence

The integration enables RX notifications before writing anything, then sends:

1. CB37 configuration page 1
2. Raw CB37 local date/time calibration
3. Wrapped StarCode local date/time calibration
4. Sleep-sensor firmware-version query
5. Motor, light, sleep configuration, environment duration, environment
   address and alarm state queries

- Writes use the app's 100 ms sender cadence.
- A single 12-second recovery timer clears and requests configuration page 1
  again.
- Page 1 contains a bitmap for pages 2 through 8; only advertised missing pages
  are requested.
- Disconnect cleanup cancels all session timers and sends no logout packet.

## Detection / Setup

| Signal | Meaning |
|--------|---------|
| BLE name starts with `SLEEPSTAR` | S9000AI demo sleep-monitor device |
| Company ID `0x00B2`, payload byte 6 = `0x88` | Single-side variant |
| Company ID `0x00B2`, payload byte 6 = `0x86` | Dual-side variant |
| Missing or any other subtype byte | Dual fallback, matching the app |

The app also bundles real `SLEEPBT` single/dual library classes, but its own
application filter rejects them. The integration therefore explicitly rejects
`SLEEPBT` instead of misclassifying the shared Nordic UART service as another
bed protocol.

## Commands

Normal actions are sent as `AA 00 00 09 02 07 5A 01 <key> A5`; extended values
as `AA 00 00 09 02 08 5A E0 04 key value value2 value3 A5`.

### Motor Control

| Command | Key | Description |
|---------|-----|-------------|
| STOP | `0x0310300F` | Shared STOP for every actuator |
| Head up / down | `0x03103000` / `0x03103001` | Zone 0 |
| Feet up / down | `0x03103002` / `0x03103003` | Zone 1 |
| Lumbar up / down | `0x03103004` / `0x03103005` | Zone 2 |
| Neck (part 4) up / down | `0x03103008` / `0x03103009` | Zone 3 |
| Part 5 (Auxiliary 2) up / down | `0x0310300A` / `0x0310300B` | Zone 4 |
| Head and feet up (both-up preset) / down | `0x0310300C` / `0x0310300D` | Combined movement |
| Direct position | `5A F0 03 zone position 00 A5` | Zones 0-4, position 0-100 |

### Presets

| Command | Key |
|---------|-----|
| Flat | `0x03103010` |
| TV | `0x03103011` |
| Zero-G | `0x03103013` |
| Anti-Snore | `0x03103016` |
| Lounge | `0x03103017` |

### Memory

The app saves a position by holding Flat with the target button, and resets
the saved positions by holding Reading with ZG.

| Command | Key | Entity |
|---------|-----|--------|
| Memory 1 / 2 recall | `0x0310301A` / `0x0310301B` | Memory 1 / 2 |
| Memory 1 / 2 store | `0x03103094` / `0x03103095` | Save to memory 1 / 2 |
| TV / Zero-G / lounge store | `0x03103092` / `0x03103090` / `0x03103091` | Save TV / zero gravity / lounge position |
| Reset saved positions | `0x03103096` | Reset saved positions (asks first, off by default) |

### Lights

| Command | Bytes | Description |
|---------|-------|-------------|
| Light on / off | key `0x03103073` / `0x03103074` | Twice, then STOP. Brightness 0 sends light off |
| Brightness 1-6 | extended key `0x00`, value = level | |
| Color mode | key `0x0310308A` | Once, then STOP, before every color. A light in white mode takes no color. The app sends it whenever the bed reports that mode |
| Light color 1-7 | extended key `0x01`, value = swatch | White, red, orange, yellow, green, blue, purple |

### Sonic Massage

| Command | Bytes | Description |
|---------|-------|-------------|
| Mode step | extended key `0x08`, value 0-4 | Cycles the five modes |
| Head intensity 0-6 | extended key `0x0F`, value = level | |
| Foot intensity 0-6 | extended key `0x10`, value = level | |
| Combined intensity 0-6 | extended key `0x11`, value and value2 = level | The app's massage switch sends 3 (on) or 0 (off) |
| Massage frequency 30 / 40 / 50 Hz | extended key `0x09`, value `5` / `9` / `13` | The slider's off stop sends timer `0` |
| Timer off / 10 / 20 / 30 min | extended key `0x0B`, value `0` / `1` / `2` / `3` | Massage off selects timer `0` |
| Sonic mode Massage / Music | key `0x03104012` / `0x03104013` | Sonic type 0 leaves acoustic (music) playback, 1 switches to it |

**Sonic mode** shows the mode last sent once its frames reached the bed. The
bed's `0x0B` sonic report is kept as raw state only, so it starts unknown.

### Alarms

The app's alarm page keeps two daily alarms, which the shared
[`set_alarm`](../SERVICES.md#set_alarm) action sets: `slot` 1 is the sleep
alarm and `slot` 2 the wake-up alarm. Turning one on first sends the wrapped
date/time calibration, then the alarm frame twice:

```text
5A 15|16 0B repeat position light sonic sound massage duration hh mm 00 on A5
```

| Field | Values |
|-------|--------|
| Slot | `15` sleep alarm, `16` wake-up alarm |
| Repeat | `FF` every day, as the S9000 page always sends |
| Position (`wake_action`) | `none` `63`, `anti_snore` `04`, `flat` `00` |
| Light | `light: true` white `01`, `light_effect: turn_off` off `00`, otherwise none `63` |
| Sonic massage | `massage: true` normal level `massage_intensity` 1-3 (`01`-`03`), otherwise none `63` |
| Sound | none `63`; the page's noise and music wake choices are not offered yet |
| Massage | off `00`, as the S9000 page always sends |
| Duration (`duration`) | 10 min `01` (default), 20 min `02`, 30 min `03` |

Turning an alarm off sends the same frame with `on` 0, carrying the fields the
bed last reported or was last sent for it, or the app's default alarm (`00 63
63 63 63 63 01 00 00`) when it has none. Like the app, Home Assistant refuses
to turn an alarm on at the time the other alarm is on at. The page's acoustic
massage levels and its light colors other than white have no field in the
shared action, so they are not offered.

The alarm query is wrapped `5A C0 00 A5`, sent with the session's other state
queries. If this connection has no alarm report yet, a change sends the query
twice first, as the alarm page does, and waits up to 2 seconds for the report.
Turning an alarm on needs that report, so the other alarm's time can be
checked; without one the action stops before writing anything.
Its `0x0C` report carries both alarms, each as the nine fields above starting at
bytes 3 and 14, with the on flag ten bytes later. **Sleep alarm** and **Wake-up
alarm** show whether each is on, with its time and position as attributes, and
follow the alarms Home Assistant sends.

### Audio

The sonic massage page's acoustic (music), noise and equalizer screens drive
the bed's speakers. Their keys are buttons, available but disabled by default;
**USB music** is a switch, disabled by default too, **White noise sound** and
**Sound preset** are selects and **White noise volume** a number. They show a
value once its frames reached the bed. The bed's `0x0E` sound report is kept as
raw state only, so they start unknown, and **Reset sound settings**, which asks
for confirmation first, clears the preset shown.

| Entity | Bytes | Sequence |
|--------|-------|----------|
| Previous music track / Play or pause music / Next music track | key `0x03104018` / `0x0310401A` / `0x03104019` | Twice, then STOP |
| Music volume up / down | key `0x03104016` / `0x03104017` | Once, then STOP; the app repeats the key while it is held |
| USB music on | key `0x03105003` | Twice, then STOP |
| USB music off | key `0x03104031` | Twice |
| White noise sound Off / White / Pink / Brown noise | key `0x03104023` / `0x03104020` / `0x03104021` / `0x03104022` | Twice, then STOP |
| White noise volume 1-5 | extended key `0x0A`, value = level | Twice, then STOP |
| Sound preset Classic / Jazz / Pop / Rock / Relax / Game | key `0x03104033` / `0x0310403A` / `0x03104032` / `0x03104034` / `0x0310403B` / `0x0310403C` | Twice |
| Reset sound settings | key `0x03104035` | Twice |

Not offered: the equalizer's band and tone sliders (extended key `0x0D`, values
1-10), the sound cutoff (extended key `0x0E`) and the USB track choice. Which
slider position sends which value is not traced yet.

### Session, Sleep Monitor and Environment

| Frame | Bytes |
|-------|-------|
| CB37 configuration page 1-8 | `2A 00 00 05 81 09 page FF FF 00 00 22 25 12 4B` |
| CB37 date/time | `AA 00 00 03 01 08 YY MM DD weekday hh mm ss tz` (year − 2000, ISO weekday, whole-hour offset) |
| Wrapped StarCode date/time | control-box wrapper around `5A 14 07 YY MM DD weekday hh mm ss A5`, YY as above |
| Sleep-sensor firmware version | `2A 00 00 08 81 00` |
| Motor / light / alarm status query | wrapped `5A D0 00 A5` / `5A B0 00 A5` / `5A C0 00 A5` |
| Sleep configuration query | `2A 00 00 07 81 00` |
| Anti-snore configuration | `AA 00 00 07 01 08 sensitivity duration enabled motor 00 00 00 00` |
| Sleep-zone configuration | `AA 00 00 07 04 03 right zone_type left` |
| Daily report (left / right) | `2A 00 00 07 84` / `85`, then `03 YY MM DD` |
| Monthly report (left / right) | `2A 00 00 07 86` / `87`, then `02 YY MM` |
| Environment working duration | `2A 00 00 09 81 01 01` |
| Environment address (broadcast) | environment wrapper around `00 02 00 00 00 01` + CRC |
| Environment seven registers | environment wrapper around `address 03 00 02 00 07` + CRC |

## Notifications

The box sends its own envelope, not the one it takes commands in:

```text
2A 00 00 09 02 LL [A5 kind payload]
```

A bare status beginning with `A5` is read too.

| Notification | Handling |
|--------------|----------|
| Motor status (`A5 0D`) | Bytes `4, 6, 8, 10, 5, 7` map to head, foot, lumbar, part 4, part 5, and feedback-only part 6. Values are clamped to 100. |
| Alarm (`A5 0C`), at least 25 bytes | Both alarms' on flag, time and position (see [Alarms](#alarms)); also kept as hex |
| Sonic (`A5 0B`), EQ (`A5 0E`) | Routed to diagnostic controller state |
| CB37 configuration page (`2A … 05 81`) | Bitmap at byte 6, page at byte 7; page 1 also carries motor, motor-type and soft-start masks and peripheral info |
| Sleep, environment, config and report responses | Retained in controller state as hex |

- Identical notifications inside 200 ms are ignored, matching the app.
- The app asks for motor status once, when it connects or opens its position
  page, and never while the bed moves: after a recall or a target it only
  listens for the status the box sends. Home Assistant does the same. A recall
  or target stays the running command until the reported positions have been
  unchanged for 2 seconds; it then asks once, and an answer that changes
  nothing ends the move. Stop, a newer command or a lost link end it at once.
- Sleep/environment/config/report responses are retained in controller state as
  hex so support bundles keep the raw protocol data. The integration
  does not guess the physical meaning of values that the analyzed app leaves
  model-dependent.

## Command Timing

| Operation | Timing |
|-----------|--------|
| Sender cadence | 100 ms between frames |
| Movement | Configured pulse count and delay, then STOP |
| Preset and memory recall | 3 writes at 100 ms, then STOP |
| Stop while a preset or a position may run | STOP, then `5A F0 03 07 00 00 A5`, which ends it |
| Memory and preset store, reset saved positions | 55 writes at 100 ms, no STOP |
| Brightness, color, sonic mode/intensity/frequency/timer/type | 2 writes at 100 ms, then STOP |
| Alarm on / off | Date/time calibration (on only), then 2 writes at 100 ms, no STOP |
| Music track and play, USB music on, noise sound, noise volume | 2 writes at 100 ms, then STOP |
| USB music off, sound preset, reset sound | 2 writes at 100 ms, no STOP |
| Music volume up / down | 1 write, then STOP |
| Configuration recovery | One retry after 12 seconds |

## Notes

### Auxiliary 2

The app has sliders for neck, head, lumbar and foot. Its protocol has two more
channels that no screen names. The integration exposes the one with keys as
Auxiliary 2 rather than guessing its physical purpose. The sixth channel is
feedback-only and appears in controller diagnostics as
`sleepstar_part6_position`.

### Lounge and Reading

The app's position page labels key `0x03103017` Reading. Home Assistant has
named that preset Lounge since it first shipped, so its recall and save keep
that name.

### Analysis provenance

Based on SleepSpa 1.3.7 (`com.dot.bedding.sleepspa.sleep_spa`).

### Deferred physical validation

Owners can help by testing:

1. Confirm Company ID `0x00B2`, subtype byte, and single/dual selection from an
   actual `SLEEPSTAR` advertisement.
2. Exercise every actuator and verify the Auxiliary 2 label.
3. Verify preset, memory-save, brightness, sonic intensity/mode/timer, and STOP
   behavior.
4. Capture representative motor, sonic, alarm, environment, daily, and monthly
   notifications with a generated support bundle.
