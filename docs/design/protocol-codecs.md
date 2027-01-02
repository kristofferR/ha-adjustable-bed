# Protocol codecs and app profiles

Ref #742, #744 and #745. Bed support is split into three layers so that a wire
format is encoded once, however many apps use it. The Jiecang family is the
reference implementation, described in detail below; the other families follow
it.

| Layer | Module | Owns |
| --- | --- | --- |
| Codec | `codec/<family>.py` | GATT transport roles, framing, checksums, command and response encoding, STOP and release frames |
| Profile | `profiles/<family>.py` | Typed data for one app or legacy route: layouts, payload shapes, timing, memory slots, setup schedules, name rules |
| Controller | `beds/<family>/` package, or `beds/<family>.py` when the family is one module | Glue that drives the codec from a profile, plus app behavior data cannot express |

Imports point one way: controllers use profiles and codecs, profiles use the
codec, and the codec imports neither.

A family is proven by encoding: its framing rule holds byte for byte for the
command writes of every route in it, never because apps share a name, UUID or
vendor. Bed types that send identical bytes stay separate bed types so existing
entries keep their identities; the wire snapshot (`tests/test_wire_snapshot.py`)
captures every route's writes and shows the equality.

[Air-Pedic](../beds/air-pedic.md) shares the Personal Comfort ANM envelope
and REV characteristic writer and uses the Reverie XOR encoder. Its own
mattress codec is needed for two-port direction and byte placement and for
RAS targets with separate middle and shared end levels. Personal Comfort's
ANM V3 uses the four-port layout, its RA target uses a different scale and
fixed trailing bytes, and Instant Comfort's text commands do not match.
The Air-Pedic profile supplies its own base commands, including four memory
slots, the light key and zone intensity scaling.

Instant Comfort and Personal Comfort 1.6.219 are earlier builds of the Air-Pedic
app. All their base and RAS frames reproduce through the Air-Pedic codec, so
they are choices of the same bed type. `codec/comfort_air.py` holds the ANM
encoder that differs: a two-port target fills both value bytes, the port request
names a side and the pump's own port count is sent. The version 2 apps of the
same names keep their own codec.

[Kingsdown SleepSmart](../beds/air-pedic.md#kingsdown-sleepsmart) needs no codec.
Every pump and base frame its screens send reproduces: the pump through Air-Pedic's
four-port ANM frame, the Reverie base and two ZedBed models through the Reverie XOR
encoder, and ZedBed Epitome as Richmat's bare Nordic keys. Its pump handshake has no
port query, waits for the grant or busy reply and stops one side at a time, so it has
its own controller. The bases share Air-Pedic's motion and massage.

The [vibrasonic app](../beds/beyond-sleep.md#vibrasonic-app) shares the
Vibra Sonic encoder with Beyond Sleep. All fourteen key frames match. The
version request uses a separate length and command envelope with the same
additive checksum as `richmat.frame`. Its reply parser lives in the Vibra Sonic
codec. Selection, press durations and the optional version channel belong to
the vibrasonic profile and controller.

Bryte Balance uses a separate codec. Its channel request, operation query
and reachability query fail byte comparison with Active Sleep's length and
XOR, AI Bed Adaptive's encrypted CRC format and SleepIQ's weighted checksum.
Bryte splits one transaction into fixed 20-byte fragments with a distinct
final fragment and no checksum. Both session routes use this framing.
The first-generation mattress of the BRYTE Bed & Sleep Service app uses it too, on
the same characteristics but without a session. All 99 frozen frames of that app
match, so it is a profile on this codec. It is a separate bed type because the
generations advertise different services, and each app refuses the other's models.

The independently audited OkinComfortBed Ⅱ (Jalon) profile reproduces all of its
control, current-time and alarm literals through `codec/keeson.py`. Its model
byte stays zero and establishes no side addressing; its session and gesture
behavior lives in `beds/jalon_bed/`, separate from the other ORE apps.

OKIN motion Bed 1.1 (Coway) matches all 30 literals in
`tests/okin_coway_vectors.py` through the Keeson E6 little-endian encoder,
clock, alarm table and checksum. Its trailing model byte is fixed at zero.
The [Coway profile](../beds/keeson.md#okin-motion-bed-coway) supplies the
three-motor layout, two-write release and alarm readback rules.

OkimattMotion's 31 control literals reproduce through Keeson's big-endian
E5 encoder. Its 10 alarm literals use the shared checksum with the EA clock
field encoder and OkimattMotion's own option bytes. The Cherish clock differs
in those fields, and the OkimattMotion profile has its own control sequences.

All 16 myisense 5.0.3 base writes reproduce with Keeson's little-endian
encoder. Its count feedback and four status layouts are specific to myisense.
The mattress pump shares service and characteristic roles with Personal
Comfort RA, but the RA three-byte target cannot reproduce its one-byte
pressure or stop writes. These belong to `codec/myisense.py`.

All 22 AHB MyBed 1.0.1 base frames, including the eight the app never sends,
reproduce with the same little-endian Keeson encoder. Its 200 ms refresh, missing
release frame and 16-byte status make it a [profile of its own](../beds/keeson.md#ahb-mybed-base).
The [mattress pump](../beds/ahb-mybed.md) needs `codec/ahb_mybed.py`. It writes
`SLb020` or `SR9` and a line feed. PV20 pumps with similar Bluetooth names use
`C>SETP>` lines, and CHEERS sends unterminated `AT` commands. Neither builds
the [pump vectors](../../tests/ahb_mybed_vectors.py) or reads their reports.

Every 라클라우드 파라오 모션케어 1.10 frame in `tests/lacloud_pharaoh_vectors.py`
reproduces with the same E6 encoder, clock, alarm table and checksum. Its keys carry
the trailing zero and its release does not, its clock counts months from one, and its
position words are its own, so it is a
[profile](../beds/keeson.md#lacloud-pharaoh) and not another name for a shipped app.

Every SIMMONS+ 1.1.0 key, its clock, alarm table and status query reproduce with the
Keeson codec in `tests/simmons_plus_vectors.py`. The JD Jingzao app sends the same
keys, but on the Nordic UART service and with another status decoder. SIMMONS+ uses
FFE5 and FFE0 and adds one constant, its snore message, so it is a
[profile of its own](../beds/keeson.md#simmons). SIMMONS HK 1.1.1 reproduces the same
way in `tests/simmons_hk_vectors.py`. It uses the same names, services and status, so
it is a variant of `simmons_plus` that changes only the timing: a 200 ms refresh, one
release, one motor at a time and a write queue.

[Neuma By Duroflex](../beds/neuma.md) uses `codec/neuma.py`. The Jiecang
frame used by Duroflex Wave adds a header and checksum to every opcode.
A myisense pump sends a pressure value to a side-specific characteristic.
Neuma packs the chamber and level into a single opcode on one characteristic,
then queries an unsigned byte on a second service. A raw byte writer can
serialize a precomputed opcode, but neither the pressure encoder nor the
status decoder matches the [Neuma vectors](../../tests/neuma_vectors.py).

[Teralife](../beds/teralife.md) uses `codec/teralife.py`. None of the existing
encoders builds its fixed-length frames, which hold an opcode, plain arguments
and zero padding without a checksum. The CheersSleep serial encoder happens to
produce the timer button of one side, but no level, zone or power frame in the
[Teralife vectors](../../tests/teralife_vectors.py).

Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT send the same seven
keys in the frame the Octo Star2 controller wrote as literals. Six of them equal
its motor frames, so all build through `codec/octo_star2.py`, and the seventh is
the light key. The OCTO P1 packet escapes its payload and has other delimiters.
Spirit Adaptix and Swiss Sense share one bed profile because their frames, names,
session and timing match. OCTO-Intelligent Home adds a second profile over the
same controller for its 100 ms motor refresh, single-shot light key and DIS
firmware revision read. PMT has its own seat profile (`profiles/pmt.py`) for its
three button-count recliner layouts, inverted footrest icons and tap-only light.
Star2 keeps its own field-tested tap timing.

芝华仕智能床Z系 (CHEERS Z series) needs no codec. All 26 of its literals reproduce
through `codec/motomotion.py`'s binary command with a zero parameter. The
[profile](../beds/motomotion.md#cheers-z-series) holds the five remotes.

[Leisi](../beds/leisi.md) needs `codec/leisi.py`. Its frame is `05`, a function code, the
data, an XOR over everything before it and `0D`. The other beds on service FFF0 use other
headers and checksums, and no other bed in the wire snapshot sends any of its
[frames](../../tests/leisi_vectors.py).

SS-Sleep needs none either: all 74 of its button frames and the massage prelude
reproduce through the same binary command with a zero parameter. Its
[profile](../beds/motomotion.md#ss-sleep) holds the six models. Both apps repeat keys
every 100 ms and release motors with zero frames, so their controllers share
`beds/hhc_binary.py`; the codes, release counts and other controls are their own.

[Emma Motion](../beds/emma-motion.md) and [S-Matic](../beds/smatic.md) are
unrelated mattresses with a codec each. Emma Motion writes one or two raw bytes,
such as zone and direction, to a characteristic chosen by the action, so no
framing encoder fits. S-Matic's seven bytes have neither a checksum nor a key,
and its reads use another scale than its writes. No existing encoder produces the
[Emma Motion](../../tests/emma_motion_vectors.py) or
[S-Matic](../../tests/smatic_vectors.py) vectors.

[INNOVA Sleep System](../beds/innova-sleep-system.md) needs `codec/innova_sleep.py`.
Its `A5 5A` start is shared with Okin ORE, Sleepy's BOX and HomeLink, but Okin ORE
puts the checksum third and has no counter, BOX has a fixed header and HomeLink
masks its bytes. No encoder builds the [key vectors](../../tests/innova_sleep_vectors.py)
with their running counter. Only Keeson's inverted sum matches, so the codec uses it
as its trailer. Innova Control sends Richmat frames and the INNOVA app Keeson
frames. The profile holds the eight bed types, because the opcodes 1005 to 1008
change meaning between them.

[M-Motion Bed](../beds/innova-sleep-system.md#m-motion-bed) needs none of its own. All
44 of its [frames](../../tests/m_motion_vectors.py) reproduce through the same codec,
which only gained the counter at the end of alarm and clock frames. Its controller
builds on INNOVA's. The app repeats a held key as one frame, releases it with one Stop
and names three more stored positions.

TEC MOON and Shindo are one remote: all 31 frames are identical apart from the
example unit id, so they share one bed type. Their text is the compact record
Linx and AR Connect build, from `codec/json_record.py`, but no existing codec
pads a record to a fixed 240-byte frame or reads their status replies.
`codec/tec_moon.py` adds those.

[Auping](../beds/auping.md) needs `codec/auping.py`. Its movement frame is four
section positions and four speeds without a header, opcode or checksum, the side
is the characteristic, and the alarm counts signed seconds from Monday in UTC. No
other bed in the wire snapshot sends any of its movement, STOP, recall or
anti-snore [frames](../../tests/auping_vectors.py).

[Mianchong Sleep](../beds/mianchong.md) needs `codec/mianchong.py`. Its frame starts
and ends with `7E` and escapes both `7E` and `5E`. None of its
[frames](../../tests/fixtures/mianchong_vectors.json) is sent by another bed in the wire
snapshot or built by another codec: Jiecang only ends with `7E`, and OCTO P1 escapes
other bytes around a length field. The bed base and the air mattress share the frame
and two command numbers but no payload, so one codec serves two controllers.

[Sofasis](../beds/sofasis.md) sends compact JSON text that `codec/json_record.py`
already writes byte for byte, so `codec/sofasis.py` only adds its typed movement and
unit list records and the parsers for the list, status and information replies. No
other JSON bed uses these fields. Both apps' [frames](../../tests/sofasis_vectors.py)
are the same, so they share one profile and one bed type.

[Mok Planet](../beds/mok-planet.md) needs `codec/mok_planet.py`. None of the existing
encoders reproduces any of its app's 43 frames. Only Bryte and Sleep Number also use
CRC-32. Bryte's is a check of a whole transfer and Sleep Number's envelope has other
fields and no fixed ending. The bed finds the end of a frame only by that ending, so the
controller never leaves a frame half sent.

The [Nowsleep family](../beds/nowsleep.md) of remotes needs no codec. Its Richmat
bytes and frames reproduce through `codec/richmat.py`, its `E6 FE 16` frames through
`codec/keeson.py`, its `08 02` frames through `codec/okin_nframe.py`, and its
configuration request and save through `codec/okin_cb37.py`. Keys and presets use
the CB37 fields behind the `2A` query header, so that codec gained two builders and
the parser for the save reply. The app and the control box select the format, so
one profile holds all of them.

## Codec families

Each codec module's docstring describes its frame; each profile module's
docstring names its routes and their evidence.

| Family (#745) | Codec | Profiles | Guide | Vectors |
| --- | --- | --- | --- | --- |
| Ativitá text | `codec/ativita.py` | `profiles/ativita.py` | [Ativitá family](../beds/ativita.md) | [Per-app fixtures](../beds/ativita.md#vectors) and `tests/test_ativita_vectors.py` |
| J1 Jiecang F1 | `codec/jiecang.py` | `profiles/jiecang.py` | [Jiecang](../beds/jiecang.md) | `tests/jiecang_vectors.py` |
| J1 LOGICDATA app | `codec/jiecang.py` | `profiles/logicdata.py` | [Jiecang](../beds/jiecang.md#logicdata-app-family) | `tests/logicdata_vectors.py` |
| K1 Keeson E5/E6 | `codec/keeson.py` | `profiles/keeson.py` | [Keeson](../beds/keeson.md) | `tests/keeson_vectors.py` |
| O1 Okin N-frame | `codec/okin_nframe.py` | `profiles/okin_nframe.py` | [Okin N-frame](../beds/okin-nframe.md) | `tests/okin_nframe_vectors.py` |
| O2 Okin 5A | `codec/okin_5a.py` | `profiles/okin_5a.py` | [Okin 5A](../beds/okin-5a.md) | `tests/okin_5a_vectors.py` |
| R1 Richmat 6E | `codec/richmat.py` | `profiles/richmat.py`, `profiles/gmcontrol.py`, `profiles/casper.py`, `profiles/hush.py` | [Richmat](../beds/richmat.md) | `tests/richmat_vectors.py`, `tests/gmcontrol_vectors.py`, `tests/casper_base_vectors.py`, `tests/hush_vectors.py` |
| Stareep S3 mattress | `codec/stareep_mi.py` | `profiles/stareep_s3.py` | [Stareep](../beds/stareep.md#s3-mi) | `tests/stareep_102_vectors.py` |
| AI MATTRESS | `codec/stareep_mi.py` | `profiles/ai_mattress.py` | [Stareep](../beds/stareep.md#ai-mattress) | `tests/ai_mattress_vectors.py` |
| Taly Sleep | `codec/taly.py` | `profiles/taly.py` | [Taly Sleep](../beds/taly.md) | `tests/fixtures/taly_vectors.json` |
| TEC MOON and Shindo | `codec/tec_moon.py` on `codec/json_record.py` | `profiles/tec_moon.py` | [TEC MOON and Shindo](../beds/tec-moon.md) | `tests/tec_moon_vectors.py` |
| S1 FFFF frame | `codec/ff_frame.py` | `profiles/ff_frame.py` | [FFFF frame](../beds/ff_frame.md) | `tests/ff_frame_vectors.py` |
| L1 Limoss DD | `codec/limoss.py` | `profiles/limoss.py` | [Limoss](../beds/limoss.md) | `tests/limoss_vectors.py` |
| Malouf (O2 Okin-like Malouf frames) | `codec/malouf.py` | `profiles/malouf.py` | [Malouf](../beds/malouf.md) | `tests/malouf_vectors.py` |
| HEKA | `codec/aidi.py`, `codec/heka.py`, `codec/heka_report.py` | `profiles/heka.py` | [HEKA](../beds/heka.md) | `tests/heka_vectors.py` |
| Glamour: Smart Bed, MLS Sleep and 瑞梦思Sleep | `codec/glamour.py` on `codec/heka.py` | `profiles/glamour.py` | [Glamour air mattresses](../beds/glamour.md) | `tests/glamour_vectors.py` |
| BTvibro massage apps | `codec/btvibro.py` on `codec/suta.py` | `profiles/btvibro.py` | [BTvibro massage mattresses](../beds/btvibro.md) | `tests/btvibro_vectors.py` |
| FitBed | `codec/fitbed.py` | `profiles/fitbed.py` | [FitBed](../beds/fitbed.md) | `tests/fitbed_vectors.py` |
| Emma Motion | `codec/emma_motion.py` | `profiles/emma_motion.py` | [Emma Motion](../beds/emma-motion.md) | `tests/emma_motion_vectors.py` |
| S-Matic | `codec/smatic.py` | `profiles/smatic.py` | [S-Matic](../beds/smatic.md) | `tests/smatic_vectors.py` |
| Ortho-Well and OrthoWell Smart | `codec/orthowell.py` on `codec/ahb_mybed.py`, `codec/smart_air_bed.py` and `codec/smart_zone_bed.py` | `profiles/orthowell.py` | [Ortho-Well air mattresses](../beds/orthowell.md) | `tests/orthowell_vectors.py` |
| Mianchong Sleep | `codec/mianchong.py` | `profiles/mianchong.py` | [Mianchong Sleep](../beds/mianchong.md) | `tests/test_mianchong_vectors.py` |
| HHC `$#` frames: MotoMotion (from `main`), MotoSleep and Power Bob | `codec/motomotion.py` | `profiles/motomotion.py`, `profiles/motosleep.py` | [HHC `$#` frames](../beds/motomotion.md) | `tests/motomotion_vectors.py` |
| Octo Star2 `68`…`16` keys: Octo Remote Star2, Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT | `codec/octo_star2.py` | `profiles/swiss_sense.py`, `profiles/pmt.py` | [Octo Star2 receivers](../beds/octo-star2.md) | `tests/swiss_sense_vectors.py` |
| INNOVA Sleep System `A5 5A 01 01` keys | `codec/innova_sleep.py` | `profiles/innova_sleep.py` | [INNOVA Sleep System](../beds/innova-sleep-system.md) | `tests/innova_sleep_vectors.py` |
| M-Motion Bed | `codec/innova_sleep.py` | `profiles/m_motion.py` | [M-Motion Bed](../beds/innova-sleep-system.md#m-motion-bed) | `tests/m_motion_vectors.py` |
| BedJet PowerLayer `01` keys (from `main`) | `codec/bedjet_powerlayer.py` | `profiles/bedjet_powerlayer.py` | [BedJet PowerLayer](../beds/bedjet-powerlayer.md) | `tests/bedjet_powerlayer_vectors.py` |
| Kaidi mesh: Rize Seat, Floyd Home and ISleep | `codec/kaidi.py` | `profiles/kaidi.py` | [Kaidi](../beds/kaidi.md) | `tests/kaidi_vectors.py` |
| Sleep Smarter (Ormatek) | `codec/sleep_smarter.py` | `profiles/sleep_smarter.py` | [Sleep Smarter](../beds/sleep-smarter.md) | `tests/sleep_smarter_vectors.py` |
| Lenart wall bed | `codec/lenart_wall_bed.py` | `profiles/lenart_wall_bed.py` | [Lenart wall bed](../beds/lenart-wall-bed.md) | `tests/lenart_wall_bed_vectors.py` |
| JMC400: Jensen Adjustable Sleep and Svane Remote | `codec/jmc.py` | `profiles/jmc.py` | [JMC400](../beds/jmc.md) | `tests/jmc_vectors.py` |
| Vibradorm VMAT: generic route, Caresse, Werkmeister, VMAT, Froli Control, riposa remote and V-MAT Basic | `codec/vibradorm.py` | `profiles/vibradorm.py`, `profiles/vmatbasic.py` | [Vibradorm](../beds/vibradorm.md) | `tests/vibradorm_vectors.py` |
| Langjue P1: Comfort Smart Bed, Alya Smart Bed and Rest Assist | `codec/langjue.py` | `profiles/langjue.py` | [Langjue](../beds/langjue.md) | `tests/test_langjue.py`, `tests/test_langjue_rest_assist.py` |

Each family's guide lists the bed types it backs.

Rest Assist uses Langjue P1's payload sum, opcode and argument fields with an
`AA` marker. It places motion width in the argument field and uses the same
codec's vector builder. The catalog preserves motor ports across all three
apps, including the unused ports in two layouts. All three combine directions
in one frame, and releasing any of them clears the whole vector. A press or
timed move that only runs out is no release by the user: the controller sends
the cleared vector and then presses the motors that still have time left again.

`codec/okin_ore.py` builds the Okin ORE `A5 5A` frame for the `okin_ore`
controller and the BOX1220 routes of Sleepy's Elite and AdjustableM5X4. No app
profile drives it; its vectors are in
`tests/test_okin_ore_vectors.py`. Standalone controllers that send frames from
several codecs (StarCode M1X12 and M5X5, Sleepy's Elite) build every frame a
codec covers through that codec.

`codec/sleep_envelope.py` builds the 14-byte sleep-sensor JSON envelope that the
Casper Base, Hush Base and GM Control sleep sensors and Good Vibe Sleep's sleep
routes send, and sizes the responses their receivers reassemble. Each app keeps
its own JSON, request numbering and limits. No app profile drives it; its
vectors are in `tests/test_sleep_envelope_vectors.py`.

The standalone `svane` bed type builds its JMC400 route and both of its routes'
lamp frames through `codec/jmc.py`, from the Svane Remote profile; its default
route writes LinonPI frames, so its controller is not a profile over the codec.

## Direct YZM and LDFY receivers

The direct Yunzhimian and LDFY P1 orders reuse `codec/yzm_p1.py`. The
profile selects the lift trailer, settings, layouts and supported status
fields. The controller keeps graphical edits separate from actions based
on the last report. A P1 level frame cannot reproduce the OKIN header,
ECBed's indexed stop and order pair, its little-endian single-motor counts
or its fixed preset words. These use `codec/ldfy.py`. Only the controller
owns the per-connection index and the cancellable gap. Compare the
[generated tables](../beds/mindcloud-cisleep.md#command-encoders) and
`tests/fixtures/yzm_direct_actions.tsv`.

## AI MATTRESS

All 215 frozen writes match the existing Stareep MI encoder. Its notification
stream uses the declared length and checksum to separate messages. SensAI retains
its own continuation rule. The two apps share the thermostat and level controls,
with separate model selection, startup, feedback and app actions.

## Stareep S3 mattress

All 177 S3 commands of 希瑞智能床 1.0.2 match the Stareep MI encoder, so the mattress is
profile data on it. The app's sender drops a leading zero byte of the ciphertext and
writes a wrong checksum from `0001` to `00FF`. SensAI has the same faults and AI MATTRESS the first
one. All three go through `frame()`, which keeps every cipher byte and both checksum bytes.

## BTvibro

The fifteen [BTvibro massage apps](../beds/btvibro.md) are one app sold under fifteen names
and send the same bytes. Their line, text plus CR LF, is `codec/suta.py`'s, so
`codec/btvibro.py` builds on it and adds the letters, the digit widths and the digit
orders, which SUTA's word commands lack. Ativitá's settings carry no `AT+`, padding or
line end, and CHEERS writes unterminated `AT+IO` commands. Neither builds the
[frozen lines](../../tests/btvibro_vectors.py). What an app shows and where it writes
are fields of its row in `profiles/btvibro.py`.

## HEKA

The electric base uses Aidi fixed keys and 20-byte angle frames. HEKA adds
eleven massage keys, a timed packet and a position parser that accepts the
app's length and opcode checks. The existing strict Aidi parser stays separate.

The mattress uses a three-byte head with a big-endian sum over a padded
seven- or nine-byte body. The Jinyatu CRLF prefix would change those bytes.
Stored reports and live monitoring use a second format with an EA EA prefix,
an operation and XOR. Personal Comfort's XOR builder uses a different header.
Both new formats share the mattress link and its notification owner.

## Glamour and FitBed

Smart Bed, MLS Sleep and 瑞梦思Sleep reproduce through HEKA's mattress frame,
except three shapes: version and sensor requests stop after five bytes, and the
clock has six data bytes and a weekday that only the sum counts. `codec/glamour.py`
adds those to `heka.frame`. One controller drives the three apps. The profile
says which sides' modes each receiver sets, since MLS Sleep and 瑞梦思Sleep
send both sides' modes over the left link.

FitBed is from the same maker and uses the same characteristic, but none of its
183 frames fit HEKA's encoder. Its sum is low byte first, and it leaves the sum
out of some frames, cuts it short in others and miscounts it in one. The app's
own frame builder produced the vectors. All four apps share the link in
`beds/heka/transport.py`.

## iCtrl X1

[iCtrl X1, iCtrlK1 and iCtrl B1](../beds/ictrl-x1.md) share `codec/ictrl_x1.py`.
It reproduces all three apps' query, direction, Stop, Home and recall frames.
Each profile selects its own controls and memory slots. K1 streams directions
but sends Home once and stops on release on layouts 10, 20, 30 and 40.
B1 has only Open and Close, and a failed entry query triggers Stop.
Its query, key and target frames start with a single FF and a count of
remaining bytes. Only the payload contributes to the one-byte sum.
The FFFF frame encoder adds a different header and length, and Richmat's
sum includes the header. Neither reproduces the X1 literals in
`tests/ictrl_x1_vectors.py`. The profile owns the entry selectors and
Home values, including the distinct layout 20 selector and target.

## Customatic LowRider

[LowRider](../beds/lowrider.md) uses five binary bytes with an `AB 01 01`
prefix, a single action and a `BA` terminator. The other Customatic profiles
use Okin N-frame, whose header and trailer cannot encode these literals.
No existing encoder produced the [LowRider vectors](../../tests/lowrider_vectors.py).
The new codec owns this envelope. Its profile pairs each press with its release
and carries the local Flat timers and massage levels.

[iFLEX Remote](../beds/lowrider.md#iflex-remote) and
[Power Bob Plus](../beds/lowrider.md#power-bob-plus) send the same envelope, so
both are profiles on this codec: it reproduces all of their
[frozen sequences](../../tests/key_remote_vectors.py). Which action bytes an app
uses, what it calls them, how it releases them and how long it waits between
frames is profile data. LowRider's Flat timers and massage levels stay its own.

## iFit Transformer

iFit Transformer 1.0 (4) reproduces all 40 of its command arrays through
`codec/okin_5a.py`. It opens, repeats and closes a session as the other iFlex
apps do, so it is a profile on their shared controller. iFit's keys are the
same, but its refresh times, save gesture and light timing are not. The older
package `com.rle.beddingworld.iFit` 1.0 (2) sends the same 40 arrays with the same
timing, so it uses this profile too. See
[iFit Transformer](../beds/okin-5a.md#ifit-transformer).

## Snore Monitor BED records

Snore Monitor 2.3.8's literals require `codec/onlysnore.py`.
Its control declares five while carrying six payload bytes, including a distinct
save/release flag; triple alarms likewise keep a declared length that differs
from their payload size. Neither the existing N-frame carrier nor Smart Sleep
codec reproduces its complete control, intervention, alarm and receive formats.
The minimal codec reuses N-frame's parameter-record encoder without introducing
a new carrier or changing existing scenarios. `profiles/onlysnore.py` owns this
app's command catalog and timing, while its controller owns the BED session and
distinct single/triple alarm behavior. The frozen proof and actual-path tests
are app-specific; separate sleep sensing, network and audio remain excluded.
See the [Snore Monitor BED guide](../beds/onlysnore.md).

## Flexispot

Flexispot 1.1 (2) needs `codec/flexispot.py`: none of the existing carriers
encodes its 20-byte `9B`/`9D` records, CRC16 body at offsets 2–16, unprotected
alarm-slot byte, two-slot schedule or signed notification fields. All 77 frozen
literals reproduce through its encoder. `profiles/flexispot.py` keeps the four
explicit layouts and this app's timing; its controller keeps session-bound
motor release and notification-backed read/modify/write behavior. No existing
wire scenario changes. See the [Flexispot guide](../beds/flexispot.md).

GhostBed 1.3 (4) reproduces all 27 frozen frames through the same encoder, including its literal alarm-3/4 bank/key stores and the unprotected selector. `profiles/ghostbed.py` keeps its fixed current layout and independently recovered timing. `beds/flexispot/ghostbed.py` extends the shared controller for four banked alarms and current left-only anti-snore semantics. It does not inherit Flexispot product selection or infer a split layout.

Bevmarks 1.0.3 (3) also reproduces all its frozen frames through this encoder and
adds no carrier. `profiles/bevmarks.py` holds its two layouts, preset slots and
timing, and `beds/flexispot/bevmarks.py` adds its presets and massage feedback.

## Smart Comfort seat codec

The Smart Comfort SYNARGY and SYNERGY literals are reproduced by
`codec/smart_comfort.py`, with independent profiles in `profiles/smart_comfort.py`.
Keeson's checked E5 carrier can reproduce the outer motor envelope, but its key
word semantics do not cover seat-scoped accessory groups, BGR/mask color fields,
A0/B1 queries or the three replies. Okin N-frame does not encode this payload.
No existing codec reproduces every relevant command and response format, so this
family owns its encoders and parser. `tests/test_smart_comfort.py` verifies both
members' frozen literals, rather than selecting a family by UUID or brand.
See the [Smart Comfort guide](../beds/smart-comfort.md).

## Sleeptime

Sleeptime 1.0.1 reproduces the frozen writes through Okin N-frame's
`frame40`, `request`, `clock` and `alarm` encoders. Its motion suffix is
`01`. Ultramatic's side selector, BCD fields and paired seven-byte status
records have different meanings. Sleeptime adds one single-record dispatcher
for massage and alarm updates. The app profile owns the three layouts,
weekday mapping and cadence. The controller binds the delayed release and
settings writes to their starting UART session. See the
[Sleeptime guide](../beds/okin-nframe.md#sleeptime) and
`tests/test_sleeptime.py`.

## Ultramatic Smart Bed

Ultramatic Smart Bed 1.1.2 reproduces every app send through
Okin N-frame's `frame40`, `request`, `clock` and `alarm` encoders, including
unequal alarm type/side cases. `SideRecordParser` adds bounded extraction of
the app's two seven-byte replies. Its typed app profile owns BCD, side selection
and normalization; the family controller extension owns the session and gestures.
It uses one Nordic UART route and is independent of the legacy Ultramatic ORE
controller. Hardware remains unverified.

## Sealy FlexiRest

Sealy FlexiRest 1.0.4 (4) matches all 73 accepted transmit vectors through
the existing FFFF control, query, sum, clock and alarm encoders. Its explicit
`flexirest` Solace profile owns name gates and startup timing; the shared
Solace/Sophie controller supplies the equivalent preset and massage behavior.
The extension adds session-settled writes, the distinct light-off command,
fault readback and native onboard alarm semantics. Android panel events remain
UI behavior and do not establish receiver capabilities or sync changes.
See [Sealy FlexiRest](../beds/ff_frame.md#sealy-flexirest).

## M Line composite codec

The M Line 1.2.2 codec delegates its 44 frozen control literals to the proven
N-frame and Keeson carriers. Neither existing codec implements its complete
auxiliary and receive formats, so `codec/mline.py` owns those, with typed
selectors/layouts in `profiles/mline.py`. All 96 accepted packet cases run
through production encoders. See the [M Line guide](../beds/mline.md).

## Relax Motion

`codec/relax_motion.py` reuses CheersSleep's byte-identical serial/PID encoder
for P1. Its P2 normal and extra fields are unaddressed and its release is five
zero bytes, so it owns those thin encoders instead of adopting CheersSleep's
side and release semantics. `profiles/relax_motion.py` holds the model, app-page
and locale gates. Both carriers are checked by literal vectors and real native
controller/entity/service paths. See [Relax Motion](../beds/relax-motion.md).

## SmartBed

The SmartBed app's ten receiver profiles reuse the Okin ORE, Keeson E6, Okin
N-frame and SoundWave record encoders. The profile in `profiles/smartbed.py`,
not the transport, selects each builder. Its controller owns the notification
handlers of one connection, the capability pages and the release and query
timing. It is a bed type of its own beside the Okin receiver route, whose
frames are unchanged. See [SmartBed](../beds/smartbed.md).

## Sleep Sophie 4.0

Sleep Sophie uses the shared FFFF codec. Its motor, preset, comfort and query
frames round-trip through the CRC encoder. Its diagnostic background tap uses
a frozen trailer also present in BedSense. The Sleep Sophie profile selects
its ordered startup queries from the raw Bluetooth name. A controller-local
reply dispatcher keeps the saved-position query context separate per link.

## Linak two-byte control words

Vindö 1.0.18 shares the Linak opcode-plus-zero framing and the four
back/legs combination encodings. `codec/linak.py` holds those shared builders
and adds the Vindö unsigned, variable-length position parser. The existing
Linak Bed Control parser expects exact four-byte status and speed reports.
The existing controllers also differ in notification setup, movement timing,
release or massage sequencing, so Vindö has its own app profile and session.
See [Vindö](../beds/vindo.md) and `tests/test_vindo_vectors.py`.

AR Connect 3.2.2 reuses the native Linak kernel only after all frozen transmit
literals and 81 movement maps reproduce. Its explicit native profile owns
admission, mask-dependent subscriptions, first-tick timing, conditional release,
actual preset/save gates and raw-count behavior. The headboard is a separate
profile over unwrapped compact JSON: the Linx carrier is extracted into
`codec/json_record.py` with unchanged Linx bytes, and `codec/ar_connect.py`
provides the headboard's typed records and CSV/framed parsers. No existing codec
reproduces the complete headboard model and parser contract; it is not a Linak
binary protocol. The two controllers share concrete-session fencing and GATT
plumbing, while keeping transports/security/state machines separate. See
[AR Connect](../beds/linak.md#ar-connect).

## MOBE Motion Bed

The app is a profile on the SoundWave record encoders (`codec/okin_soundwave.py`),
which build all its [frozen frames](../../tests/mobe_motionbed_vectors.py) as they are.
Its controller is its own. Secret Motion Bed shares the session start, but it marks
movements and presets as `2A` records, ends them with STOP alone, takes TV as a timed
movement, saves nothing on the bed and mirrors commands to a second receiver by role.
See [MOBE Motion Bed](../beds/okin-soundwave.md#mobe-motion-bed).

## GM Bed Control

GM Bed Control 3.0.0 uses the Richmat bare-byte encoder through
`beds/richmat_legacy/protocol.packet`. All 1,772 frozen batches replay as
separate single-byte writes. Its profile owns screen selection and timing.
It shares the single-link writer with the legacy apps, with a live ordered
GATT lookup in place of a fixed Nordic UART service.

## DoctorSleep

[DoctorSleep](../beds/richmat.md#doctorsleep) uses the Richmat codec.
Its 501 writes match the existing command, record and low-byte sum encoders.
The profile retains the app's four-byte negative time zone with the original
length field. The shared selected-layout controller owns the BLE link, gesture
mode and release. DoctorSleep supplies its own model tables, initialization,
reply gates and weekly alarm policy.

## RMBed and RMSmart Bed

[RMBed and RMSmart Bed](../beds/richmat.md#rmbed-and-rmsmart-bed) use the Richmat
codec: its encoders reproduce every frozen frame of both apps. The apps are two
builds of one program, so they share one catalog and one controller. The catalog
holds each distinct layout once, with a list per build of the layouts only that
build draws its own way. The controller extends DoctorSleep's with the version 2
pages, the air mattress and this program's 80 ms refresh.

## Registering a family

A family keeps its files to itself, so parallel family PRs do not touch a
shared registry.

- **Docs:** `scripts/codec_docs/<family>.py` exports `BLOCKS`, a list of
  `(guide, block name, renderer)`, and optionally `bed_types()`, the bed types
  per profile key that its profile summary lists. Shared helpers are in
  `scripts/codec_docs/_common.py`. `scripts/generate_codec_docs.py` discovers the
  modules.
- **Discovery:** `custom_components/adjustable_bed/discovery_hints/<family>.py`
  declares `HINTS`, from which the manifest's Bluetooth matchers are generated
  (see [discovery hints](discovery-hints.md)).

Profile keys are scoped to their profile class. Two families may use the same
key (Jiecang and Limoss both call their pre-v5 route `legacy`); every lookup
goes through the class first.

## Jiecang codec

`codec/jiecang.py` encodes `F1 F1 opcode length payload checksum 7E`, where the
checksum is the low byte of the sum of opcode, length and payload. It holds:

- `TRANSPORTS`: the G1, G2 and G3 service, write, notify and name roles.
- `frame()` and the encoders built on it: motion, preset, memory, massage,
  light, RGB, alarm, clock, queries and G3 name wrapping.
- `SHORT_RELEASE` (`F1F14E004E7E`) and `LONG_RELEASE` (`F1F14E020000507E`).
- `parse_notification()` for `F2 F2` responses. It returns raw values where
  apps disagree, such as the automatic-light byte.

Two payload shapes address the controller: `STANDARD` (`01`) and `BILATERAL`
(`00 00`). Which one a command uses is a layout rule in the profile module.

## Profile schema

`JiecangProfile` has only the fields this family needs:

| Field | Meaning |
| --- | --- |
| `layouts` | Physical layouts and their axes, in the app's order. Empty for the motor-count layout of the legacy route |
| `transports` | Transports the profile drives, in the app's selection order |
| `hold` | Held movement: refresh interval, fixed or pulse-count repeats, final frame, release schedule |
| `recall` | Presets and memory recall: repeats, release delay and release frame |
| `memory_save`, `memory_slots`, `memory_payload` | Memory programming and capacity |
| `massage_levels` | Wire byte for each user-facing level |
| `motion_payload` | Payload of every motor frame, for an app that picks it by bed instead of layout |
| `fixed_rate` | Repeats keep absolute offsets instead of waiting after each write |
| `bootstrap` | Queries sent after notifications start |
| `name_rule` | Device names the app accepts |

| Profile | Evidence |
| --- | --- |
| `LEGACY` | Pre-v5 controller tests (bed type `jiecang`) |
| `COMFORT_MOTION` | Comfort Motion 2.2.1 |
| `DREAMASK` | Dreamask (ERGOBALANCE) 1.0.8 |
| `DREAMOTION` | Dreamotion 1.0.5 |
| `DREAMHD` | Dream Motion HD 1.0.4 |
| `DREAM_MOTION` | Dream Motion 2.4.3 (bed type `dream_motion`) |
| `DREAM_COMFORT` | Dream Comfort 1.0.0 (bed type `dream_comfort`) |
| `DREAM_RELAX`, `DREAM_RELAX_MIDDLE_RAIL` | Dream Relax 1.0.1 (bed type `dream_relax`) |

Bed types, transports, layouts, hold and release timing, recall and save timing,
memory slots and massage levels are generated from these definitions into the
[Jiecang guide](../beds/jiecang.md#choosing-a-profile).

Timing values come from each profile's own evidence and are never shared.

## App catalogs

A catalog is an app's own product, model or control table that a profile or
controller reads, such as `beds/hjbed/catalog.py` or `beds/richmat_mh/catalog.py`. Every
catalog follows one convention.

- **Typed Python literal by default.** One row per line, typed through a
  dataclass, `NamedTuple` or `type` alias, and wrapped in `# fmt: off` /
  `# fmt: on` so a formatter cannot spread a row over many lines.
- **A header that states provenance.** A generated catalog names its generator
  in `tools/` and the SHA-256 of each input; the generator writes that header
  and refuses other inputs where it pins them. A catalog without a checked-in
  generator says so and says where it came from, for example an accepted APK
  Protocol Audit report that stays outside the repository. It is then edited by
  hand.
- **Gzipped JSON only for large per-app data picked at runtime.** When one of
  several apps is chosen in setup and a Python literal of every app would run to
  megabytes, each app gets its own `<dir>/<app>.json.gz`. Today that is
  `beds/ruf_richmat/data/` and `beds/richmat_classic/data/`. They load through
  `catalog_json.load()` on an executor, and the owning module builds typed
  records from the returned `Node`: every value is checked against its declared
  type and a malformed row raises `CatalogError` naming its path.
- **No catalog import from `const.py`.** Values derived from a catalog, such as
  setup choices, live next to their users (`profiles/hush.py`,
  `beds/richmat_mh/models.py`, `pairing.py`), so importing `const` loads no catalog.

To review changes to `*.json.gz`, `.gitattributes` assigns the `gzip` diff
driver. Enable it once per clone:

```sh
git config diff.gzip.textconv "gzip -dc"
```

## Documentation

Docs follow the same split. A codec guide ([Jiecang](../beds/jiecang.md)) holds
the transports, framing, command tables, responses and release behavior once, then
one section per profile. Tables the profile data already knows sit between
`<!-- generated:<name> -->` markers and are rewritten by
`scripts/generate_codec_docs.py` from each family's `scripts/codec_docs/` module.
The layout is described in [Bed guide format](../BED_GUIDE_FORMAT.md#codec-guides).

Byte-identical bed types kept for existing entries are listed under each codec
guide's **Aliases**. The default pulse timing table in
[Configuration](../CONFIGURATION.md#default-values-by-bed-type) is generated the
same way, from `scripts/codec_docs/_configuration.py`.

VivaSleep declares its own original-name motor layouts, gesture policies and
optional gates in `profiles/vivasleep.py`. Its controller extends the shared HHC
session with native RGB lighting, light timer, alarm and synchronization
controls. The shared codec preserves variable-width decimal fields and UTF-16
low-byte writer encoding; the full frozen vectors and name-equivalence cases
exercise those paths. App-specific parser offsets remain profile data, while
ordered writes, cancellation and session fencing stay in the shared controller.
The [VivaSleep guide](../beds/motomotion.md#vivasleep) generates its tables from
these definitions.

Dreams by Hollywood needs no codec. `codec/motomotion.py` builds every frozen
frame of its 44 Bluetooth name variants (`tests/hollywood_dreams_vectors.py`):
raw and wrapped letters, five-digit settings, alarm fields and music. The
shared `profiles/hhc_layout.py` table gives the same motors, letters and release
rules for all 15 panels, except that four panels have fewer presets, which
`profiles/hollywood_dreams.py` lists. Its controller is VivaSleep's, with
confirmed saves.

## Controller glue

`JiecangProfileController` (`beds/jiecang/controller.py`) implements, from profile data
alone: the write loop and its pacing, held movement and cancellation-safe
release, explicit STOP, presets, memory recall and memory programming, and
layout-driven motor specs. The cleanup schedule always runs with a fresh
event, so a cancelled action still releases the motors.

Each controller keeps only behavior that frozen evidence proves and data cannot
express:

| Controller | Profile-specific code |
| --- | --- |
| `JiecangController` | G3-then-G1 transport with a generic fallback; head and feet driving the back and legs motors; 0-10 massage state |
| `ComfortMotionController` | Enumeration-order transports with every matching subscription; header-independent status replies; desired-state lights; wake routine |
| `JiecangAppController` | Transport choice and startup gating; capability-gated RGB lighting; Dream Motion HD light-control state; alarm and wake executor |

## Vector harness

BetterLiving2 1.3.0 (16) fits the existing Keeson word carriers and
checked calendar/alarm builders plus Okin N-frame records: every frame it sends
comes from the existing encoders. Its six control box and motor profiles extend
the shared Keeson controller; their operation ownership and P1 stateful alarm
consumer remain app-specific.

`tests/jiecang_vectors.py` lists each profile's frozen single-frame literals.
App profiles take them from the test vectors of their accepted report; the
legacy route, which has none, takes the frames the pre-v5 controller sent.
`tests/test_jiecang_vectors.py` proves two things:

1. Every frozen literal round-trips through `codec.frame()` byte for byte.
2. Every fixed frame a profile can send is among its frozen literals. For the
   legacy route the two sets are equal.

To add a profile, add its literals to the vector file and its entry to the
census in the test. A profile whose literals the codec cannot reproduce gets
its own codec, with the reason recorded here.

## Execution capabilities

Held motion and concurrent motors are declared in `execution.py`'s
`ExecutionCapabilities`: a family profile's `execution` field,
or an `execution` override on a standalone controller. The codec states what
the wire can express; the profile states what its own app is proven to do.
Nothing is declared by analogy with another app, family or shared codec. The
Okin N-frame codec can OR motor words. A profile declares `concurrent` when its
app proves overlapping holds. Its stream driver determines whether releasing
one member leaves the other moving or ends the whole stream. Prodigy 2 stays
serialized.

- **Hold** is `stream` (the app refreshes a held frame until release) or
  `latched` (one start frame and an explicit stop). `hold_controls` scopes it to
  the held controls whose gesture is a sustained press, for controllers whose
  buttons also carry other gestures (Good Vibe Sleep and the classic Richmat
  apps, recomputed from their mode selectors on every read). Leases, renewal and
  STOP pre-emption are in the [command lifecycle](../COMMAND_LIFECYCLE.md#renewable-hold-leases).
- **Concurrent motors** run as one streamer per device that writes the composed
  frame each tick, so there is never extra BLE concurrency. A combined control
  of a pair uses the intersection of both sides' capabilities.
- **Motor speed** has no field: no app is proven to offer a selectable speed.

Linak keeps its conservative reversal: a seek refreshes the held movement
without an intermediate release and sends STOP on cleanup, and no extra
reversal packet or settle delay is added between seeks. A replacement waits
for the previous STOP; the physical pause users once reported is unverified on
current firmware.

## Route decisions

- **Comfort Motion keeps two routes.** The legacy `jiecang` route, which the
  G1 and G3 services detect, covers G3 (FE60) controllers, three memory slots
  and 0-10 massage. The Comfort Motion app profile drives G1 and G2 only, with
  two slots, 0-3 massage and its own timing. Migrating legacy entries to the app
  would drop entities and break G3 beds.
- **`comfort_motion` folded into `jiecang`.** Both selected the legacy profile.
  Schema 5.14 saves `comfort_motion` entries as `jiecang`; the LOGICDATA app
  review follows the advertised G1 or G3 service instead of the bed type.

## Behavior notes

- Bytes on the wire are unchanged for every route. A differential capture of
  154 controller, layout, transport and profile combinations matched every
  write, its characteristic, write mode and relative timing, except for the
  legacy cancellation timing below.
- The legacy route now uses the shared, cancellation-aware write loop. A stop
  during a refresh releases immediately instead of after the rest of the
  50 or 100 ms interval. Frames and their order are unchanged.
- The legacy route no longer defines the unused `BOTH`, `HEAD_ALT`, `WAIST`,
  `TIMER` and right-side split constants. It never sent them.

ComfortBaseForBluetooth 1.1.2 (6) reuses Keeson K1 only after all
43 frozen builders reproduce literally through `frame`, `clock_fields` and
`alarm_table`. Its product catalog is UI data over one `comfortbase` profile.
The Keeson controller supplies hold/release and recall; its ComfortBase extension
adds the bounded save gesture, product gates, fixed GATT roles and timer parser.

## OKIN Smart Sleep

OKIN Smart Sleep 2.4.9's P1 motor/preset literals reproduce through Keeson's `p2_side` carrier,
which `codec/smart_sleep.py` reuses. No existing codec reproduces P1's complete
settings and reply shapes plus P2's AA/2A commands and notifications, including
its distinct motor-neutral and global STOP. `profiles/smart_sleep.py` declares
both formats and their catalogs; one family controller owns their session.
The vector harness compares every accepted in-scope literal before reuse.
See [Smart Sleep](../beds/smart-sleep.md).

N32 Motion Bed 1.1.14 (38) reproduces its four-mask held frames,
clock and slot queries through Okin N-frame. Its alarm uses the same seven
counted fields plus an uncounted reserved byte and a third proven slot.
`alarm(..., reserved=0)` expresses that trailer without changing existing
profiles' records. Its typed fixed profile uses the shared Okin family
controller; its own session and alarm callback live in `beds/n32_motion_bed/`.

アシステック / Yamada 1.0.1 (6) adds explicit P1/P2 profiles only after
all 35 packet literals match existing Keeson and Okin N-frame encoders. Its
shared-family controller extension owns alarm parsing, session fences, raw clock
fields and captured release scheduling. No new codec or product alias is needed.

Bedgear 2.0.1 (row A12) independently matches the HHC codec's short plain/M
frames and decimal-digit XOR format. `decimal_fields` preserves the exact string
widths of all three source builders, including the alarm's six-plus-four fields.
The unchanged 75 nonempty vectors plus suppressed-query, parser and selector
cases live in `tests/fixtures/bedgear/`; `tests/test_bedgear_vectors.py` proves
the byte matches. The separate `BedgearProfile` owns its 15 layouts, independent
name gates, timing and control release policies. No sibling app's parameters
select its capabilities.

Leon's L2Motion 2.0.2 matches the existing HHC carrier in all independent
transmit literals in `tests/l2motion_vectors.py`. Its `L2MotionProfile` declares
its own name gates, axes and controls. The shared letter runtime preserves
Bedgear's timing while L2Motion delays the first periodic write until its first
timer tick. Neither synchronization commands nor accessory replies establish
concurrent motors, position feedback or native side routing.

ErgoBed Control 1.0.3 matches MotoMotion's plain letters and decimal R records
in 40 frozen vectors. The remaining vector uses the same digit XOR and
variable-width decimal fields with an A terminator. The codec exposes that
terminator for the local clock. The ErgoBed profile sets its own panel and
feature gates, record field order, and held behavior. Its shared letter
controller extension handles the exact 75-token status records and fences
settings writes to the current BLE connection.

## Linx

Linx 1.0.7 (27) adds `codec/linx.py` and typed Quest/Orbes
profiles. The existing Keeson JSON encoder does not reproduce the frozen Gson
field order, and no existing carrier reproduces its complete AA, ASCII startup
and AB intervention literals. The production harness compares all 39 accepted
literals byte for byte. The independent transport selection and connection-owned
release, cache and callback behavior belong to `beds/linx/`, without changing
any legacy JSON wire scenario. See [Linx](../beds/linx.md).

Somos 1.0.0/code1 reuses Keeson's K1 E6, P2 and P2-side carriers
only after all 60 accepted literal rows match. The final zero in its P1
carrier and P3 trailer establishes no side selection. Its five explicit
`profiles/somos.py` products use the shared family controller, extended only
for source-specific polling, notification parsing and neutral UI axes.

### SUTA P1/P2 (SUTA 3.20.0)

SUTA's exact-name application panels now use `codec/suta.py`,
`profiles/suta.py` and the shared `beds/suta/` controller. P1 adds only UTF-8
CRLF framing; P2 uses its own 53 59 / payload / additive-sum / 54 43 format.
No existing family represents both accepted formats and every frozen literal,
so the new codec is deliberately limited to these two builders. The production
harness covers all 203 accepted final frames and 56 constructor literals.
Names, timing and capability gates stay in profile/catalog data. The historical
standalone SUTA inventory does not describe this expanded route.

### Stagehands (`com.rovothome.stagehandss` 1.0.0)

Stagehands 1.0.0 (12) supports two GATT-selected wire transports for Ceily
(ceiling lift) and Wally (wall bed): legacy P1 direct writes (1-byte motor
opcodes on `0000ff21` and 2- to 5-byte compact LED commands on
`07ecc81b...0001`) and v2 P2 multiplexed writes (`LE32(1)` motor and `LE32(2)`
LED prefixes on `c09827c2`) paired with challenge-response authentication
(`HMAC-SHA256` with key `"v2istheanswer"` over `UTF8(DIS_Serial) || nonce16B`),
plus firmware-selected LED on/off status parsing (`NONE`, `ON_BIT`,
`LED_STATE`), 13-byte/23-byte LED telemetry, TLV device status (`501a8cf5`),
big-endian event log notifications (`2201`), and TLV user lists (`0402`). No
existing codec reproduces these unframed 1-byte/compact payloads, `LE32`
multiplex headers, or HMAC challenge-response exchange byte for byte.
`codec/stagehands.py` owns all encoders, HMAC derivation, and parsers;
`profiles/stagehands.py` owns the Ceily and Wally models, Ceily main-light
position coupling, name classifiers, and timeouts; and `beds/stagehands/` owns
the handshake, notification subscriptions, entity specs, and registration
service. All frozen vectors are verified by `tests/test_stagehands_vectors.py`.
See the [Stagehands guide](../beds/stagehands.md).

### SUTA (Intretech) (`com.intretech.app.suta` 1.0.3)

SUTA 1.0.3 (3) uses two MAC-selected protocols on `0000ff00` / `0000fff1` /
`0000fff2`: an `0xAF`/`0xBF` framed binary protocol with rolling `packageIndex`,
ones'-complement checksum, six-digit PIN authentication, 20-byte position/light/massage
reports, three-slot alarms, diagnostics, rename and PIN modification on `A4:0D:BC`
MAC addresses, and a raw 5-byte `01 <bed> <key3>` legacy protocol on other MAC
addresses. Neither `codec/suta.py` (ASCII `AT+` + CRLF) nor `codec/zinus_p2.py`
(hardcoded bed byte `0x00`, different timer header `04`, missing 500i intensity
codes and different legacy timer notification framing) reproduces its frozen
literals byte for byte. `codec/suta_intretech.py` owns both encoders and all
notification parsers, `profiles/suta_intretech.py` owns the five model layouts,
scan rules, MAC selection and timing, and `beds/suta_intretech/` owns the
handshake, latched hold pacing and family services. All frozen vectors are
checked by `tests/test_suta_intretech_vectors.py`. See the
[SUTA (Intretech) guide](../beds/suta-intretech.md).

Okimiki 1.0.1 (10101) freezes the original 42
and focused 29 literal rows in `tests/fixtures/okimiki/`. All 71 passed the
production Richmat codec before selecting it. `profiles/okimiki.py` retains
four concrete factory/CID/body identities, including IPRM and IQRM's distinct
alarm getter despite sharing KWRN's menu body. Its shared catalog-controller
extension owns the app's whole-buffer common parser, captured-session writes,
strict elapsed deadlines, flat release, three-second save threshold and local
alarm records. No existing wire builder or profile changes.

CheersSleep 2.7.0 adds `codec/cheerssleep.py`: the serial/PID P1
encoder is extracted from Remacro's existing `build_frame`, retaining that import
API and all app-specific counters. The accepted P1 literals prove identical
framing; CheersSleep's distinct counters and timing remain in its own profile.
P2's EE normal/setting/query frames require a new encoder, since no existing
codec reproduces them. Neither UI labels nor shared service identity establish
byte equivalence. `tests/test_cheerssleep_vectors.py` covers both formats.

CHEERS Smart Bed 1.3.0 writes four bare ASCII commands to FFF3.
`AT+IO2=0` and `AT+IO3=0` press the up and down outputs, respectively.
The corresponding `=1` commands release them. The CheersSleep builders emit
binary P1 or P2 frames, and the SUTA text builder appends CRLF. Neither
reproduces these four unterminated writes. `codec/ascii_io.py` encodes
the touch edges, and `tests/test_cheers_smart_bed.py` checks the frozen literals.
CHEERS Smart Bed 1.0.1 reuses those four bytestrings and the fixed initializer
already used by CHEERS Smart Butler. Its own profile sends the initializer
once before allowing immediate movement presses. The same controller owns
directional release on the starting link for both versions.

CHEERS 5-Star Mattress 1.3.0 (`com.manwah.wxcd`) reproduces all seven
writes through `ascii_io.initialize` and `ascii_io.output` in
`tests/test_cheers_smart_bed.py`. Its profile combines the fixed initializer
with asymmetric press delays. Setup validates the Add picker name and
initializes the selected receiver. Later connections use the app's saved-address
timing. See [CHEERS 5-Star Mattress](../beds/cheers-smart-bed.md#cheers-5-star-mattress).

Reverie Remote 1.2 uses the same Protocol 108 XOR carrier, extracted for
the existing Reverie linear and setpoint commands. It shares the unchecked
nightlight brightness and timer words with Mattress1st Remote. The Remote
profile owns its exact key selection, latched gestures and live-link release.
All 55 accepted frame literals run through production encoders.
See [Reverie Remote 1.2](../beds/reverie.md#reverie-remote-12).

[Serta Motion Signature 1.8](../beds/reverie.md#serta-motion-signature) also
uses this codec. Its 277 vectors cover the empty XOR payload, the two
big-endian light fields and every lift and massage target. Both apps use the
same Remote controller. The Serta profile has unitless targets, applies the
timer after every brightness change and runs the bed stages of a wake-up
sequence on demand. America's Sleep Specialists 1.3 has the same app code under
another brand, so it is a second name on the Serta setup choice.

[Purple Powerbase 2.26](../beds/reverie.md#purple-powerbase) drives the 108 and
110 modules of the Reverie apps. Its 76 vectors run through this codec's XOR
frames, the four-frame 108 alarm and the 110 module's setting and alarm slots in
`tests/test_purple_powerbase.py`. It is a separate setup choice because the same
base gets other frames: a light toggle without the zero byte, massage in steps
of six on `RevPLC` and `RevPLB`, and alarms stored in the bed. One profile covers
both modules, which the connected service tells apart.

ORE Ultramatic 1.0.5 selects the existing Keeson codec only after
all 81 frozen transmit literals reproduce through its production encoders.
Both the big-endian P1 and reserved-byte little-endian P2 builders are proven;
shared names or GATT roles do not establish that match. The app profile owns
GATT-dependent selection, alarm choices and calendar transformations. A shared
ORE controller extension owns route capabilities and session-fenced callbacks,
with corrected fragment early returns in the Keeson parser. The full 91-vector
harness and 12 parser observations remain fixtures, with
explicit bounds-safe/session-lifetime differences for Home Assistant.

Restonic 1.0.1 (okin.bedding.restonic) reproduces every frozen builder through
Keeson E6, Okin ORE and Keeson P2-side. Its profile keeps the three BLE branches
independent from the three UI layouts. The shared Keeson controller extension
owns captured-session refresh/release and raw offset diagnostics without adding
a wire codec or changing existing routes. See [Restonic](../beds/restonic.md).

### Alya Smart Furnishing

The twelve Alya Smart Furnishing app layouts in `profiles/alya.py` drive ORE (P1), Keeson E6 (P2) and Okin N-frame (P3/P4). All 260 frozen reachable command literals reproduce through these existing codecs. ORE already carries parameter payloads; the N-frame encoder adds the five-byte massage setting record. The app's own 300 ms hold/release cadence and twelve-layout capability gates remain its profile data. Commands and transports are generated in the [Alya app guide](../beds/alya.md).

## ErgoBQ BED

ErgoBQ 1.8.1 adds `codec/ergobq.py` for the versioned `55 AA` command,
big-endian payload length, DP TLVs and big-endian reflected CRC16 envelope.
The existing FF-frame, Richmat and Keeson carriers do not reproduce this
format's complete literal set. The typed `profiles/ergobq.py` selects the two
byte-identical BED products and serial-dependent axes. It has no mattress
profile. `beds/ergobq/` uses the shared settled GATT writer with an expected
client, while owning its authentication, notification stream and release.
See [ErgoBQ BED](../beds/ergobq.md) and `tests/test_ergobq_vectors.py`.

Purely Sleep 2.0.1 uses typed normal-mode JLRN and VJRM profiles over the Richmat
codec. All 90 frozen builder vectors reproduce byte for byte in
`tests/test_purely_sleep_vectors.py`; no new codec or catalog-wide alias is needed.
Its session extension keeps FIFO pacing, property-selected GATT roles and the
normal/version-one boundary separate from the legacy remote routes.

## Dreamotion Smart

Dreamotion Smart 1.1.8 (`com.sendinfo.dreammotionpro`) reproduces all 35 frozen
builder literals through Jiecang's existing frame encoder. Its profile owns
fixed four-axis bilateral payloads, 300 ms hold/release and record settings.
The codec adds a bounded fixed-offset record parser and optional declared length
for reproducing the app's empty-light observation. Native writes require complete
settings, and never send that malformed empty record. The shared Jiecang
controller extension owns concrete GATT/session admission and the RGB/massage
state. Existing app routes are unchanged. See [the app profile](../beds/jiecang.md#dreamotion-smart).

## iFit

iFit 1.1 (3) reuses `codec/okin_5a.py` only after all 35 reachable command
literals and its separate startup literal reproduce byte for byte. Its
`profiles/ifit.py` declares independent timing and command data. The shared
Okin 5A controller extension in `beds/ifit/` owns exact-session startup,
held refresh without a trailing release frame, and the combined Flat/preset
save gesture. No existing app route, discovery matcher or wire scenario changes.
See [iFit](../beds/okin-5a.md#ifit).

## Comfort Bed

Comfort Bed 1.0.2's current ComfortCareBed profile reproduces all 108 frozen
TX literals through `codec/richmat.py:function`, including both sides, startup
queries and the absent-long-code zero output. It adds profile data and extends
the existing family motion/session controller. Its ordinary RX dispatcher
differs from Casper's complete-length receiver, so it has a scoped dispatcher
with only its two verified announcements. See the
[Comfort Bed section](../beds/richmat.md#comfort-bed) and `tests/test_comfort_bed.py`.

Smart Base 1.3.1 (5) reproduces all 38 frozen literals through the existing
Richmat codec, including conditional raw builders and unreachable helper
vectors. Its fixed 200IV2 / A8RM P1 profile reuses the shared Richmat
motion/session runtime; Settings gates belong to the current connection.
The profile does not admit the other catalog layouts or raw transport.

Flexx Motion 2.0.1 (20100) reproduces its complete frozen command corpus through
`codec/richmat.py`. Typed app profiles own the current picker and restored bed
models, descriptor overrides, gestures, side and feature gates. Its shared
Dream Sense/Richmat session extension supplies bounded cancellation, checked
receive framing and record-backed alarms. The original `NextHeaderBuffer`
remains a passive reference helper; the live Flexx receiver avoids the app's
malformed-length and fragmentation defects. See [Flexx Motion](../beds/richmat.md#flexx-motion).


## KONFURT

KONFURT 1.0's 29 frozen normal, clock, alarm and query literals all reproduce
byte for byte through `codec/keeson.py`. It is a typed profile in
`profiles/konfurt.py`, with a shared Keeson controller extension for its captured
GATT link, two delayed release writes, alarm sequencing and notification parser.
Its manual layouts and command words are independent of other apps named Sino.
No shared UUID or catalog name chooses this profile. Existing wire scenarios
remain unchanged. See the [KONFURT profile](../beds/keeson.md#konfurt).

Amada Smart 1.0.0 (1) selects the unchanged Okin N-frame codec after all 78
frozen transmit literals match `frame40`, `request`, `clock` and `alarm`.
`profiles/amada.py` owns the explicit A/AB/B selector and its own schedules.
The shared Okin controller extension owns AMADA's captured BLE session, selected
record parsing, six-second save/reset and generic HA alarm routing. A/B are not
physical Left/Right evidence. The accepted source remains bounded PARTIAL
(B1 SDK warnings and B2 exception/cancellation ordering), hardware unverified.

### Active Sleep

`codec/active_sleep.py` and its typed profile are separate from Bed Operation's
`codec/paramount.py`: the latter adds a `40` header and uses different GATT
UUIDs, so it does not reproduce the Active Sleep literals. All 32 frozen
Active Sleep frames have an independent literal vector test, including excluded
commands tested only through the codec, never exposed as runtime actions.

## JunaSleep

JunaSleep 1.0.3 (20) reproduces every frozen outgoing literal through Keeson's
`p2`, `frame` and status-query encoders. Remote A uses big-endian `04 02`;
remote B uses little-endian E5 words. The literal tail bytes all match the
existing checked encoder, but this profile permits only the proven single
commands. Its typed tables, notification quirks and connection ownership live
in `profiles/junasleep.py` and the shared Keeson controller extension. Release
ends refresh without a frame. See [JunaSleep](../beds/keeson.md#junasleep).

## Thrive Sleep

Thrive Sleep 1.1.2 uses the existing Richmat function, calendar, RGB, light-timer,
countdown and extended-record encoders. All 115 frozen literals reproduce through
those encoders. Its three current profiles own the product menus and alarm modes;
its session controller rejects mixed recognized services rather than applying
the app's independent handle-selection and encoding order to unknown hardware.
See [Thrive Sleep](../beds/richmat.md#thrive-sleep).

<a id="aminach-platinum"></a>

## Ativitá and Sono Quality

No existing codec reproduced the low-byte UTF-16 records with M and ME
direction flags, layout-dependent E records and a combined alarm time and
enable suffix. The Ativitá codec reproduces each app's literals independently,
including Kenko Light, NipponBrasil, Probel Controle, Kenko Patto Relax,
Fisiosonno, Bell’Arte, Takeda Colchões and RelaxMag Infinity.
The apps share timing and built-in routines. The profile chooses point labels,
manual light access, whether hiding massage also suppresses the routine's
program, and whether current settings can be applied as a routine.
Kenko Patto Relax can report light settings even though only its built-in
routines write them. The manual gate stays separate from the receiver flags
that filter routine writes.

Vida Mais, Haiflex, Damie, Trinomio, Plenosono, 7Connect, Baroni and Sleep AZ
ship the same protocol code. Their profiles add the body picture's point names, the
sections a build switches off and Sleep AZ's day codes. Ativitá Lite sends the
same records from older code. It reproduces through the same encoders, so it is a
profile too, with its own status reader: every `N` hides a row, nothing shows
before its report, and `Z` ends the status. Home Assistant adds two safeguards to
these nine profiles. It stops a running motor before another direction and sends
a stop first when the link was lost during a movement.

## AMINACH Basic and Platinum

AMINACH Platinum 1.36 adds `codec/aminach.py`. None of the existing codecs
reproduces its complete B0 key and B1 adapter-response literals: the UART
transport is shared, but the carriers, lengths and checksums differ. All ten
reachable control frames and both independent synthetic adapter-address vectors
run through production encoders in `tests/test_aminach.py`. The typed profile
owns three layouts and the distinct normal/Memo schedules; its controller owns
the connection-specific address exchange and cancellation-safe release. The
opaque title field remains diagnostic data.

AMINACH Basic 1.02 (12) uses the same B1 address reply and B2 indicator parser.
The existing AVEK encoder reproduces all six of its B0 movement frames.
Basic ends movement by cancelling refreshes and starts parsing indicators when
its address handler dispatches the reply. The vector tests check both profiles.
See [AMINACH Basic and Platinum](../beds/aminach.md).

## Dunlopillo Remote

Dunlopillo Remote 1.7 (11) reproduces all 24 control and two rename literals
through the existing Keeson `frame` and `rename` encoders. Its own typed profile
retains four independently selected layouts, held versus single versus pulsed
release policies and timer notification offsets. The shared Keeson controller
extension owns concrete characteristic selection and connection-bound cleanup;
no new wire codec or name-based discovery rule is needed.

## Dynasty Base A

Dynasty Base A 1.0 reproduces all 55 frozen transmit literals through the
unchanged Keeson E6, P2, clock and alarm-table encoders. Its extra byte stays
zero and proves no side addressing. `profiles/dynasty_base_a.py` owns four
independently selected layouts, transport precedence, keys and timing.
The shared Keeson controller extension owns connection-bound read-after-write,
fragment dispatch and the distinct movement, preset and accessory gestures.
Preset holds expose the original recall stream without claiming memory saving.
See [the app profile](../beds/keeson.md#dynasty-base-a).

## AVEK Ergo System

AVEK Ergo System 2.0.2 requires `codec/avek.py`: no existing carrier
reproduces its B0 length/fixed-prefix/little-endian word/additive-checksum
controls together with its B1 six-byte identity reply and raw-count format.
The Nordic UART UUIDs establish no codec equivalence. `profiles/avek.py`
owns the single fixed Shoulder/Hip panel and its timing. All twelve outgoing
literals and eight received observations are preserved in
`tests/fixtures/avek/vectors.json` and checked by `tests/test_avek.py`.
The controller binds callbacks and writes to their BLE session. Ending refresh
is the only proven release. Initial's app waiter requests conditional
cancellation; Home Assistant independently bounds its refresh instead of
reproducing the app's unbounded-sender failure. See [AVEK](../beds/avek.md).

Sven & Son 1.0.4 reuses the Richmat command encoder after all 37 frozen builder
and model-routing literals match byte for byte. Its explicit models own actuator
remapping, light gates, 50 ms refresh and 100 ms tap release. The shared fixed
Richmat session controller is extended for ordered property-selected GATT targets
and uncertain local massage accounting. No remote route or historical wire case
changes. See [Sven & Son](../beds/richmat.md#sven--son).

EasyCtrl V1.3 (19) reproduces every accepted eight-byte literal through
CheersSleep's existing `p1` carrier. Its separate counter policy preserves
zero-serial settings/query packets, pre-increment control serials and cached
held frames. `profiles/easyctrl.py` owns its manufacturer-selected bed catalog
and timing; the shared SynData physical-session base fences both app controllers.
The EasyCtrl extension owns its parser, alarm calendar and release gestures,
including model 300's unconditional incrementing STOP triplet.

RMT-Relax v1.202202101448, 芝华仕智能床-Z系 v1.202112141512, 博蕊斯 V1.0 and
恩沃智能家居 1.2 reproduce every frozen frame through the same `p1` carrier, so
they add no wire format. 索菲尼 V1.0 is 博蕊斯 under another name: all 59 beds and
sofas both list are identical, so it extends that profile by its one extra model. `profiles/relax_remote.py` holds each app's model table,
press and release. `codec/relax_remote.py` holds the serial counters of the first
two apps, the storage bed's password and 恩沃智能家居's reports. 博蕊斯 and
恩沃智能家居 count like EasyCtrl and use its counters and clock calculation.
`beds/syndata.py` holds the press loop and release burst that this family and
EasyCtrl share. `tests/fixtures/relax_remote.json` holds the frozen vectors and
model tables.

## Cosyworld Smart Control

Cosyworld Smart Control 1.0.09 reproduces all 105 frozen literals through the
unchanged OCTO encoder extracted into `codec/octo.py`. Its own typed profile
owns FFE0/FFE1, the 350 ms refresh, release timing and supported controls. The
shared family controller extension owns exact handshake admission, complete
capability discovery, PIN state and current-session cleanup. Capability toggles
retain every value tail byte; the light timer deliberately replaces the whole
value. A malformed saved quad selector has codec proof only and no user control.
See [Cosyworld Smart Control](../beds/octo.md#cosyworld-smart-control).


## Richmat download-page apps

[Richmat's eight download-page apps](../beds/richmat.md#richmat-download-page-apps)
use the Richmat codec: it reproduces the frozen frames of all eight. They are
builds of one program, and each later one has the pages of those before it. So
`profiles/richmat_page_apps.py` lists what each build added and the few keys it
draws differently, and the pages themselves come from the Innova Control and
Milemont catalogs that already hold them. `profiles/richmat_drawn_names.py` names
every key after its picture, because the remotes reuse codes. Another build is one
more `APPS` row.

Genesis Control 4.2 for iPhone is that row plus `profiles/richmat_genesis.py`: 570 of its
709 remotes have exactly the keys of a page the integration had, 107 differ in a few keys,
and the rest are copies or new. The codec reproduces its frames. Two bytes of its own are
not codec frames: the zero that ends the lumbar memory key instead of a sum, and the `6D`
that wakes BERM's one-byte box. The app picks the connection by position, not by UUID, so
`transport.select_first()` sits beside the family's fixed routes.

[花花卡莎](../beds/richmat.md#fafacasa) takes MLILY Supreme's layout table with its own
differences (`profiles/fafacasa.py`) and extends the RMBed controller, which has the
same air mattress page.

## Early Richmat remote apps

AppRMControl 18.2.5, Bailey's Bed Control 2.1.2, INNOVA 1.0.0, LP 2.0.0 and
W.Silver Products 1.1.0 share one engine. The unchanged Richmat codec reproduces
every key, release, greeting and alarm frame, bare and framed, so they are one
profile (`profiles/richmat_early.py`) over one key table with per-app rules. The
table keeps the tokens the apps store. A layout resolves to plain codes for the
connected bed, and keys without a framed code drop out there. They are not the
newer apps' profiles: those always frame, hold at other intervals and find the
service by UUID. See
[Early Richmat remote apps](../beds/richmat.md#early-richmat-remote-apps).

## BedFlex

BedFlex 1.0 needs no codec: the Richmat command encoder reproduces its nine frames.
It is a profile of its own (`profiles/bedflex.py`) because its motor buttons send one
frame and never repeat, and its zero gravity key is `66`, which the other apps on
this codec use to save the position that `45` recalls. See [BedFlex](../beds/richmat.md#bedflex).

## Diamond Mattress

Diamond Mattress 17 needs no codec: the Richmat command encoder reproduces all 17
of its frames. It is a profile of its own (`profiles/diamond_mattress.py`) because
no other Richmat or L&P choice for a `QRRM` receiver gives its controls. Those
with TV, Lounge and a light send a stop on release. Those that only end the refresh
lack Lounge or the light, and repeat at another interval. See
[Diamond Mattress](../beds/richmat.md#diamond-mattress).

## TSS Remote

TSS Remote 1.0.4 uses the unchanged Richmat raw-command, additive function,
RGB and countdown encoders. All frozen route literals reproduce byte for byte.
Its package-local catalog owns layout membership, excluded gestures, modes,
actual-name timing and alarm choices. The shared resource-catalog session
runtime takes typed per-app rules; TSS keeps its own notification search and
15/30/45 minute popup versus 2/3/5 hour slider labels. Generic numbered motors
remain diagnostic-only, and numbered modes do not add physical side routing.


## Softide

Softide 1.2.4's frozen AA literals reproduce through the Sleep Assistant
fourteen-byte carrier. Its own sparse switch also admits combined keys; the
carrier is shared before each app's independent key gate. Fixed auxiliary
records stay a literal lookup in the codec rather than an inferred checksum
family. The independent `profiles/softide.py` owns all model, route and timing
data. `beds/sleep_assistant/softide.py` supplies captured-session, primary/care
release, program and JSON-consumer behavior through the shared GATT writer,
command lane, hold leases and native entity shapes. No sibling capability or
schedule selects Softide. See [Softide](../beds/sleep-assistant.md#softide).


Luxury 2.0 Remote, Softide BLE H and Softide BLE M share the timestamps and
sum/OR/XOR trailer in `codec/softide_eebb.py`. Their frozen 28-byte controls
cannot be reproduced by Sleep Assistant's 14-byte AA carrier. Independent
profiles declare the fixed or selectable side byte and the available movement
keys. The shared controller owns the captured FFF6 link and FFF2 subscription.
See [Softide BLE remotes](../beds/softide-eebb.md).

## RÖWA

RÖWA Fernbedienung 1.1.0 reproduces all 17 frozen write vectors through
`codec/okin_nframe.py`: the 15 independent 32-bit action literals, reconnect
parameter record and UTF-16-counted UTF-8 name. Its separate typed profiles in
`profiles/roewa.py` own the three remote layouts and awaited-write-plus-delay
cadence. The shared Okin controller extension binds reads, subscription,
initialization and refresh to one connection. Release ends refresh without
inventing a STOP; memory-store feedback never becomes motor-position state.
See [RÖWA](../beds/okin-nframe.md#röwa-fernbedienung).


## Tempur Relax Control

Tempur Relax Control 6.1.3 (`269`) retains the original 538 literals and all
44 full-closure cases through Linak control/configuration/timer builders and
artifact-specific parsers. Its profile owns independent 100 ms post-completion
timing, primary-selected STOP/wake cleanup and favorite release exceptions.
The shared-runtime extension keeps signed parser quirks, local favorite/name
persistence, primary ownership, ordered HA pairing and the complete alarm write
sequence without an application ACK wait. Source-complete does not mean hardware
verified. See the [Tempur profile](../beds/linak.md#tempur-relax-control).

AA Control My Bed 4.0.5 and Tempur Relax Control 2.2.0 are older apps for the
same beds. `codec/linak.py` reproduces every frozen frame of both, so they extend
the choices of their current versions instead of adding their own. Where an older
app differs only in timing or release, the current version's behavior stays.

## Froli Control

Froli Control 0.23 (20) reproduces its 48 frozen builder literals and both memory
save sequences through the existing Vibradorm codec. Its four remote ordinals
and feature flags are independent profile data. The controller keeps its
extra light toggle and route-specific STOP behavior. Its accepted full source
contracts add the seven-stage posted-callback setup schedule, malformed-reply
parsing and independent automatic/individual massage history. Setup closes its
captured link before a separately verified ordinary connection. Position, sync,
initialization and chair diagnostic builders have no selectable bed caller;
they do not create controls or inferred feedback. No app, remote or measured
hardware capability is inferred from shared UUIDs.

## riposa remote

riposa remote 1.5 (16) reproduces all its frozen frames through the Vibradorm
codec, and its setup requests are VMAT's. No VMAT remote has its four motors,
light and sync together, so it is its own app profile with two remotes. Its small
controller subclass adds the two fixed positions, confirmed saves and a hold
release that stays on the link the hold started on.


## HomeLink

The LinkJapan electric bed exchanges manufacturer advertisements in both
directions. Its channel whitening, two envelope sizes, address bitmap, session
sequence and keyed reply format require [their own codec](../beds/homelink.md#wire-codec).
A GATT writer or a peripheral offering GATT services cannot reproduce these
values. The entry owns a local advertiser and a filtered HA scan subscription.
The ordinary command scheduler still serializes presses, release and Stop.

## BLE Adapter and UMEC BLE Adapter

The MOTECK BLE Adapter and UMEC BLE Adapter use AVEK's existing B0 controls
and the matching B1 adapter-address encoder used by AMINACH. The frozen
vectors cover all four layout classes, changed motor mappings, direction
reversal and the identity exchange. Both profiles share the MOTECK session
and its bounded cancellation. Each profile keeps its own refresh timing.
See [BLE Adapter and UMEC BLE Adapter](../beds/avek.md#ble-adapter-and-umec-ble-adapter).

## Moteck Bed Control

Moteck Bed Control 1.0.1 for iPhone adds `codec/moteck_bed_control.py`. No other bed sends a
frame that starts with `B0 08`. The nearest codecs, AVEK and AMINACH, also end in an additive
checksum, but their keys are `B0 05 10 00`, one fixed byte and a little-endian key word, on
the Nordic UART service. They build none of the 125 different
[frames](../../tests/moteck_bed_control_vectors.py) of this app, which has an opcode, four
parameters and a side on its own service. The older MOTECK adapter apps use those AVEK
controls. See [Moteck Bed Control](../beds/moteck-bed-control.md).

## iloom bed control

The iloom app uses the existing Linak addressed controls at selector zero. Its
unaddressed single-byte STOP and validated Generic Access name are separate
encoder forms. The iloom profile owns its four memory slots and timing. The
Linak runtime extension binds movement and save writes to one BLE connection.
See [iloom bed control](../beds/linak.md#iloom-bed-control).

## Caresse (Limoss)

Caresse 1.3 reproduces all 48 frozen frames through the Limoss DD codec.
The profile owns twenty keyboard tables, a process-wide frame counter and
its separate keyboard and memory release bursts. The shared keyboard
controller handles current-link admission, ordered queries, local raw memories
and playback. See [Caresse (Limoss)](../beds/limoss.md#caresse-limoss).

## Adaptiq Sleep codec

Adaptiq selects the operation by characteristic UUID. Its scalar firmness
targets and five-value posture presets are bare little-endian binary32 values.
The Linak helper rounds intermediate speed calculations and provides neither
this characteristic mapping nor a preset encoder. The [Adaptiq codec](../../custom_components/adjustable_bed/codec/adaptiq.py)
owns the values and their destinations. Its [profile](../../custom_components/adjustable_bed/profiles/adaptiq.py)
owns the body, posture and comfort adjustments.

## PV20 air pumps

[Smart Zone Bed and Saatva Solaire](../beds/smart-zone-bed.md) share
`codec/smart_zone_bed.py`. The numeric pressure and first-memory encoders
and ordinary status query reproduce eleven Solaire writes. Second-memory
verbs, automatic fill and the extended query complete all eighteen in
`tests/saatva_solaire_vectors.py`. The two apps use the same line framing.
Digital Sleep is the Solaire app under another name. Its eighteen writes, reply
layouts, sizes and timing are the same, so it shares Solaire's profile and bed type.
Each profile picks its own notification stream and GATT roles. Only Smart
Zone Bed holds commands and sends a release. The Saatva adjustable base
continues to use Richmat 6E.

## KingKoil Smartlife

[Smartlife](../beds/smartlife.md) has one ASCII codec for five apps. Each command and each response ends at a closing angle bracket.
The Keeson King Koil Bed layouts use binary packets. Smart Zone Bed uses
line-terminated pump commands and separate status framing. Neither encoder
can produce the Smartlife vectors. Registration selects the settings and
history parsers. Side mode is live receiver state on KingKoil COW.
iOBED Remote, Adaptive Sleep and Auto Pilot reproduce the same ASCII writes
with right-side coverage and year keys added to the history encoder. They use
a separate signal parser, fixed registration layouts and a mobile session
worker. The Auto Pilot cache tests a saved row’s timestamp for completeness.
iOBED has 42 command vectors on the same codec. Only the query for today's
sleep is new. It is a mobile profile with its own pacing, a choice of
service at run time instead of a fixed UUID and no history over Bluetooth.

## Fangchuibo

The [Fangchuibo](../beds/fangchuibo.md) mattress uses register frames in the shape of
Modbus RTU. None of its 43 frozen frames comes from an existing codec: only
SleepStar has the same function and register layout, inside its own wrapper and
only for reading. `codec/fangchuibo.py` adds the frames, the mode register and the
checked state reply. It takes the CRC from `codec/ff_frame.py`, as Taly and SleepStar do.
Set-points, steps and the level scale are in `profiles/fangchuibo.py`.

## King Care

[King Care](../beds/king-care.md) sends the same bracketed text as
[Smartlife](#kingkoil-smartlife). `codec/smartlife.py` reproduces 39 of its 58
S5 and S7 commands: firmness, saving, relax, relief, self-diagnosis, alarms and
history. The rest have no Smartlife encoder: the clock counts from Monday and adds
seconds, and care, posture, flat and the saved-firmness reads are new. Some
receivers also need the text inside an `FE 32` wrapper. `codec/king_care.py`
imports the shared builders and adds those, with its own reply patterns. No
existing codec has that wrapper. The routes, models and limits are in
`profiles/king_care.py`. The Smartlife COW profile stays a separate app, although
it registers some of the same names.

## GhostBed Massage Topper

No codec builds the topper's `51 98 00 01 00` frame with a command, a length and no
checksum. `codec/ghostbed_topper.py` holds its button, start, status and clock frames
and the two reply layouts. The profile holds the program and timer numbers. The app
sets a level only as part of the frame that starts a program, so a single control
steps with its button and checks each step against the reported value. See
[GhostBed Massage Topper](../beds/ghostbed-topper.md) and
`tests/ghostbed_topper_vectors.py`.

## BEREX

[BEREX](../beds/smartlife.md#berex) sends the same text to the same
characteristic as KingKoil Smartlife and King Care. Between them, the two codecs
already produced 74 of its 75 frames. The other one stops a care program without
naming its rounds, and `codec/king_care.py` now builds that too. It needs no
codec of its own, only `parse_berex`, because this app reads replies by position
and joins fragments, while King Care matches patterns in each notification.

It is a variant of the Smartlife bed type, whose setup already matches an
18-character code with the Bluetooth name. The controller extends King Care's,
which has the same functions. Its models are in `profiles/berex.py`.

## SleepyQ

[SleepyQ](../beds/sleepyq.md) (星港智能) has two protocols, chosen by the Bluetooth
name. `codec/shus.py` reproduces every plain frame: mode, top-up schedule, lift
vector and, with the account bytes as an argument, the clock. The encrypted frames
use the AA 10 envelope of `codec/stareep_mi.py` (AES-128-ECB, CRC-16/MODBUS) under
another key, so that module's `seal` and `unseal` take the cipher. None of its
commands or reports match, nor do those of the AI Bed and SensAI codecs on the same
envelope. `codec/sleepyq.py` adds them. It always sends the full ciphertext: the app
drops leading zero bytes and then never writes 32 of its 9,261 lift targets.

## Smart Air Bed

[Smart Air Bed](../beds/smart-zone-bed.md#smart-air-bed) shares Smart Zone
Bed's PV20 status query, stop, numeric fill and deflate, and channel and
side recall. The existing typed encoders reproduce 13 of the 20 examples,
including saves on channels 0 and 1. The companion module adds numeric
saves through channel 3, fast fill, pressure targets and the scale query.
Personal Comfort and Instant Comfort can reproduce individual pressure
examples but their fixed conversions do not describe this pump's scale.
The profile resolves that scale by receiver name and live response. Its
stream has its own SP2 layouts, rotating updates and memory flags, so the
Smart Zone Bed decoder and selectors stay unchanged.

## Smart Mattress Pro

[Smart Mattress Pro](../beds/smart-mattress-pro.md) shares the ZXA GATT
channels. The sequence-numbered ZXA codec cannot emit the CRLF-terminated
text commands or the five seven-bit masks of an air-cell adjustment. The
dedicated codec also restores pressure samples to screen order and separates
diagnostic blocks from JSON. One MED profile covers all hardware versions.

## Sleep Smarter and the Lenart wall bed

[Sleep Smarter](../beds/sleep-smarter.md) is an Ormatek app, but its 20-byte frames
carry an ASCII tag. OrmatekSmartBed sends Okin N-frames and OrmatekTechnoSmart
sends Keeson E5 or E6 words, and none of its frames passes either checksum or
layout. Flexispot's 20-byte records start with `9B` or `9D` and end in a CRC, and
Aidi's end in a 16-bit sum. Richmat's sum helper matches only when it is handed a
finished body, so it is no encoder for these tags.

The [Lenart wall bed](../beds/lenart-wall-bed.md) writes a bare opcode to one
characteristic and the UTC time to another. No other app pairs a command with a
clock. Its cover is the first with `MotorControlSpec.single_press`: one press runs
until Stop, so the card neither repeats it nor stops it on release.

## stawett Remote

The Limoss DD codec reproduces all 49 stawett Remote 1.3 vectors. An
independent layout fixture matches every key and empty cell in the Caresse
tables. The two apps share the keyboard and memory workflows. Each keeps
its own counter, stored positions and control names. [stawett Remote](../beds/limoss.md#stawett-remote)
selects FFE1 directly and requests writes without response.

PM Control 1.4 runs on the same profile. The codec reproduces its 51 vectors,
and its 20 key tables, intervals, releases and queries equal stawett Remote's.
Only six chair keys mean something else, so it is a third answer to that
profile's bed or chair question instead of another bed type.

## Ortho-Well and OrthoWell Smart

[Two apps from one maker](../beds/orthowell.md) drive the same kind of pump in
two dialects. All targets already reproduce: `DG-` pumps take AHB MyBed's
`SLb025` line, and `DG+` pumps take Smart Air Bed's `C>SETP>` line and Smart
Zone Bed's channel and status queries. `codec/orthowell.py` builds them through
those codecs and adds only what none of them has: the `DG-` stop, raise, lower
and end lines, which differ from AHB MyBed's `SL9`, and the reports. AHB MyBed
takes lowercase hex in the `EX` state and stops at 40, and the PV20 parsers want
more bytes than OrthoWell Smart does.

Ortho-Well and OrthoWell Smart send a `DG-` pump the same lines but mean other
chambers by them, read its reports by different rules and stop it differently.
They are two profiles and two small controllers on one shared base.

## INTEX Air Mattress Remote

No existing codec reproduces the INTEX length-counted key, side-pressure and
packed clock frames with a modulo-255 complement over the entire message.
`codec/intex.py` covers those frames and the notification stream.
`profiles/intex.py` keeps the three name-selected key maps and timing.
See [INTEX Air Mattress Remote](../beds/intex.md) and `tests/intex_vectors.py`.

## Aireloom Adapt / React mattress codec

The [mattress codec](../../custom_components/adjustable_bed/codec/aireloom_adapt.py)
separates three envelopes. Serial places a little-endian sum before the opcode,
the chamber message sums twelve already mapped big-endian words, and the clock
sums four little-endian seconds bytes. The existing iCtrl and FF codecs put
a different checksum at the end. Aidi and Taly also place their sums after
the body, and the SmartLife clock uses text. None reproduced the full set of
45 examples. The history request is a separate two-byte write.

The [profile](../../custom_components/adjustable_bed/profiles/aireloom_adapt.py)
owns the layout, time and pressure limits, calibration inputs and eligibility.
The [controller](../../custom_components/adjustable_bed/beds/aireloom_adapt/controller.py)
coordinates multipart replies, the supervised test and verification of a saved
download before erasure. The [Aireloom Remote base](../beds/okin-nframe.md#aireloom-remote)
keeps its independent controls.

iBedFLEX comes from the same maker and sends the same serial, clock and firmness
envelopes to the same channels, so it is a profile on this codec. All of its
firmness, clock, body data and session frames match byte for byte. The codec gains
the user code and leak test opcodes and the 28-byte stored firmness read. Its
[profile](../../custom_components/adjustable_bed/profiles/ibedflex.py) owns the
mattress types, the sleeping arrangements, both pressure tables and the refill
limits. Its status frame names the sides in the opposite order from Adapt, and the
progress formula is the one Auto Pilot 2.0 already uses. BlueTec shares iBedFLEX's
code base and sends identical frames, so it adds only names and two types to this
profile. Its `WTC-X` names use Auto Pilot 2.0's sensor status. Rezet and
NGmatt come from the same code base and also send identical frames. Rezet writes other
tubes and levels to `NGM-WF` and `RZT-TP` than BlueTec does, and NGmatt has no way to
start the leak test, so each is its own app choice (`APPS` in the profile).

## AirWavy text codec

AirWavy sends bare text such as `BAR=5` and `PON`. Among the text codecs,
`codec/ascii_io.py` writes `AT+IO` outputs and `codec/instant_comfort.py` ends each
line and separates its fields with `>`. Neither reproduces a single frame, so
[`codec/airwavy.py`](../../custom_components/adjustable_bed/codec/airwavy.py) covers
the commands and reports. See [AirWavy](../beds/airwavy.md) and `tests/test_airwavy.py`.

## Auto Pilot 2.0

[Diamond Mattress](../beds/auto-pilot-2.md) uses the Aireloom Adapt
`serial`, `clock` and `profile` builders for the common envelopes. Its
[codec](../../custom_components/adjustable_bed/codec/auto_pilot_2.py) adds the
unframed paired and individual sleeper writes, pressure requests and 67-byte
calibration records. None has the serial or chamber checksum header. Its A5
events, unsigned software revisions, status and pressure decoders differ from
Adapt even on shared characteristics. Only the base class for a mattress
without motor controls is shared between controllers. The
[profile](../../custom_components/adjustable_bed/profiles/auto_pilot_2.py)
keeps model flags, side selection and software thresholds independent.
[Auto Pilot](../beds/smartlife.md#auto-pilot) remains a Smartlife profile.

## ZXA

The shared FFF0 service does not identify a receiver. No existing codec
reproduces the A523 sequence and fixed-size exceptions together with the
A521 and A601 CRC frames. The [ZXA codec](../beds/cnzxa.md) shares the
envelope and uses the explicitly selected layout for the command set and
notification handling. See `tests/cnzxa_vectors.py` for literal frames.

## ZLEEP AI

[ZLEEP AI](../beds/zleep.md) writes numbered properties as compact JSON. Luna's
Sino codec addresses the same kind of property, but its write carries no device
id and orders its fields differently, its read numbers the properties instead
of naming them as text, and it has no action message. No frozen write or read
of this app comes out of it. `codec/zleep.py` therefore owns the envelope, the
XOR handshake, the alarm record and the bracket-balanced parser, over the shared
`compact_json`. The profile holds every property address and range. One link
module serves the bed, mattress and pillow controllers.

A started motor runs until its stop, with no refresh. The stops a lost link left
unsent are kept by address outside the controller, and the next connection sends
them right after its handshake.

SLEEPONE AI and the older SE SLEEP run the same six products. All of their frozen
writes, reads and actions, and their challenge answers, come out of
`codec/zleep.py` unchanged, so they share this codec and these controllers. `App`
in `profiles/zleep.py` holds what differs from ZLEEP AI: they open no handshake,
offer more presets by firmware revision, switch the night light, send a stop
without the usual gap, wait for each read's answer, and send the time in passes
instead of reading it back. The two agree on all of that, so they are one bed
type. Where their lists differ, the product and its firmware decide.

All three apps read stored sleep reports the same way, through
`codec/zleep_sleep.py`. The delete two of them offer is left out of the codec.
`beds/zleep/nights.py` keeps the last night and an unfinished download by address
in memory, never on disk, because a controller lives for one connection.

## Massage Mattress

[Massage Mattress](../beds/massage-mattress.md) reports its settings, time,
firmware and daily use at fixed offsets on FFE1. GhostBed's topper uses different
characteristics and a different status layout. The examples in
`tests/massage_mattress_vectors.py` require a separate receive decoder.
The profile maps program names and timer durations. No request encoder is
registered because the final messages sent by the phone are unknown.
