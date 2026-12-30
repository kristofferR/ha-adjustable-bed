# Okin and DewertOkin

**Status:** Partly tested (Okimat, Prodigy CE / CU170, eShine E3000 / E3100 and the RF ECO BT stair lift; each profile states its own status)

**Credit:** Reverse engineering by [kristofferR](https://github.com/kristofferR/ha-adjustable-bed), david_nagy, corne, PT, MarcusW and [Richard Hopton](https://github.com/richardhopton/smartbed-mqtt)

**Testing:** Okin CST and Adjustable bed (Lumbar) are partly tested; DewertOkin, Customatic, the other Leggett profiles and the other 40-bit profiles need testing.

This guide covers every bed that sends Okin N-frame command words. The 32-bit
profiles are Okimat handset tables, DewertOkin, the OKIN Smart Remote stair lift,
the Customatic apps and the Leggett & Platt Okin apps. The 40-bit profiles are
Easy Rest, SIMMONS, Minamoto Bed P2, OKIN SleepEase, the Sleepy's Elite legacy
CB25 dialect, the AdjustableM5X4 key selectors and the eShine app's products. The 96-bit profiles are the
Okin CST (CSTProtocol) products and the OKIN Bedding apps: Jordan's Serenity,
Jordan's Tranquil, Jordan's Restful, Customatic Z-Series and Independence (Customatic Demo). The 64-bit profiles are Okin 64-Bit
the Adjustable bed (Lumbar) app, Rize Home and Resident Adjustable Base.

## Known Models

Symphony Sleep Sense beds on its P3 format, and its split beds, also use this
format; see the [Symphony profile](okin-soundwave.md#symphony-sleep-sense) for
their setup choices, controls and alarms.

| Profile | Models |
|---|---|
| [Aireloom Remote](#aireloom-remote) | Receivers already controlled by the Aireloom Remote app |
| [Flex Remote](#flex-remote) | Receivers used with the Flex Remote app, model numbers unconfirmed |
| [swissflex](#swissflex) | Owner-confirmed receivers paired with the swissflex or Grand Luxe app |
| [rummel remote](#rummel-remote) | Owner-confirmed receivers paired with the rummel remote app |
| [BicoFlex](#bicoflex) | Owner-confirmed receivers controlled by the BicoFlex edition of OKIN smart remote |
| [RUF Betten Motor](#ruf-betten-motor) | Owner-confirmed RUF receivers controlled by DewertOkin's RUF Betten Motor app |
| [Vispring Remote](#vispring-remote) | Vispring receivers with a compatible Bluetooth control service |
| [Hästens remote](#hästens-remote) | Owner-confirmed receivers using the app's HE150 or RF eco BT layout |
| [DEWERT smart remote](#dewert-smart-remote) | Owner-confirmed receivers using one of the app's five layouts |
| [HILDING ANDERS](#hilding-anders) | Owner-confirmed receivers controlled by the HILDING ANDERS Android app |
| [RÖWA Fernbedienung](#röwa-fernbedienung) | RÖWA beds with two, three or four motor remotes |
| [Okimat](#okimat) | Okimat beds, Lucid L600, RF ECO BT bed receivers, other beds with Okin motors; the apps marked ⚠️ under [Apps](#apps) are not fully checked |
| [DewertOkin](#dewertokin) | A H Beard, Hankook Gallery, beds with the DewertOkin HE150 controller, DewertOkin Bluetooth RF-Gateway receivers; see [DewertOkin brands](#dewertokin-brands) |
| [RF ECO BT stair lift](#rf-eco-bt-stair-lift) | Elda BTH / RF ECO BT / MEGAMAT staircase from [#344](https://github.com/kristofferR/ha-adjustable-bed/issues/344); Device Information model `MEGAMAT MBZ`, advertising as `OKIN-050226` |
| [Customatic](#customatic-family) | Customatic Clarity, Jerome's C and Remedy bases |
| [Leggett Okin](#leggett-okin-family) | Leggett & Platt Prodigy Comfort Elite and similar control boxes, marked `LP BED CONTROL`; tested on a DewertOkin CU170 control box |
| [DANDY HOME](#dandy-home) | Single-address receivers already controlled by the DANDY HOME Android app |
| [DOT receivers](furnimove.md#dot-receivers) | DewertOkin "DOT PROTOCOL" receivers for the RF1058, RF34 and RF6707 handsets, set up with the FurniMove profile |
| [Froli remote](#froli-remote) | Receivers controlled with DewertOkin Froli remote 1.0 |
| [Legacy RÖWA remote](#legacy-röwa-remote) | Receivers controlled with RÖWA remote 1.0, layouts HS2, HS3 and HS4 |
| [Easy Rest](#easy-rest) | ER-800 app receivers that classify as CB24 Dot |
| [Simmons Blue](#simmons-blue) | Simmons E Balance and iD Motion 2-, 3- and 4-motor layouts |
| [Minamoto Bed](#minamoto-bed) | Beds controlled with the Minamoto Bed app (P1 or P2) |
| [SIMMONS](#simmons) | Beds controlled with the SIMMONS app, regular and inclined |
| [OKIN SleepEase](#okin-sleepease) | OKIN SleepEase / DoubleSleep / XiaoBao app models |
| [Harlequin adjustable mattress](#harlequin-adjustable-mattress) | Okin 24 and XiaoBao receivers, including split variants |
| [Sleepy's legacy CB25](#sleepys-legacy-cb25) | Sleepy's Elite BOX25 receivers whose Device Information manufacturer is not `star` |
| [AdjustableM5X4](#adjustablem5x4) | StarCode beds operated with the AdjustableM5X4 app |
| [eShine](#eshine) | Eshine Sleep app products E2000, E3000/E3100 (one selector), E3101G and E5000 |
| [Okin CST](#okin-cst) | Mattress Firm 900-O / Rize MF900, Rize Sanctuary, Resident, Aviada, Bob, Contempo, Rize II Carefree and Clarity, Support, Nectar Motion (Nectar Move) |
| [Independence](#independence-customatic-demo) | Beds controlled with the Independence (Customatic Demo) app |
| [Jordan's Serenity](#jordans-serenity) | Beds controlled with the Jordan's Serenity app |
| [JobsAI](#jobsai) | Beds controlled with JobsAI智能助眠床 |
| [Jordan's Tranquil](#jordans-tranquil) | Beds controlled with the Jordan's Tranquil app |
| [Jordan's Restful](#jordans-restful) | Beds controlled with the Jordan's Restful app |
| [Customatic Z-Series](#customatic-z-series) | Customatic Z-230 and Z-280 bases with the Z-Series app |
| [Okin 64-Bit](#okin-64-bit) | Okin controllers with the Adjustable bed app, including `NORA_CON` / `NORACON` |
| [Adjustable bed app](#adjustable-bed-app) | Beds controlled with Adjustable bed 1.2.1 |
| [OKIN Motion Bed](#okin-motion-bed) | Beds controlled with OKIN Motion Bed; which button moves which motor is not yet tested on hardware |
| [Leva Bed Remote](#leva-bed-remote) | Ascent, Elite 250, Elite 500, Evolution LX and Quest Elite |
| [Comfort Enhancement 3 / Comfort Plus3](#comfort-enhancement-3) | All 15 remotes in the app, King Koil Split Head Platform (ENH20S remote); not yet tested on hardware |
| [N32 Motion Bed](#n32-motion-bed) | Beds controlled with N32 Motion Bed; not yet tested on hardware |
| [Shuda](#shuda) | Beds controlled with the Shuda app |
| [Resident Adjustable Base](#resident-adjustable-base) | Beds controlled with Resident Adjustable Base; not yet tested on hardware |
| [Sleeptime](#sleeptime) | Sleeptime Australia bases with SmartBed205, 402, 404 or 405 names; hardware unverified |
| [Sleeptone](#sleeptone) | S5000 on the two Bluetooth connections offered by Sleeptone |
| [Morpheus Bed](#morpheus-bed) | Receivers explicitly selected in the Morpheus Bed app |
| [Ultramatic Smart Bed](#ultramatic-smart-bed) | Beds controlled with Ultramatic Smart Bed; not yet tested on hardware |
| [Superior sleep](#superior-sleep-ss350--ss650) | SS350 and SS650 |
| [Adjustable bed (Lumbar)](#adjustable-bed-lumbar) | Beds controlled with the Adjustable bed(Lumbar) app |

Customatic Z-Series beds use the separate [Customatic Z-Series](#customatic-z-series)
profile; Okimat, DewertOkin and the other controllers stay separate from the
Customatic app profiles.

## Apps

| Analyzed | App | Package ID | Profile |
|---|---|---|---|
| ✅ | [Aireloom Remote](https://play.google.com/store/apps/details?id=de.dewertokin.aireloom.remote) 2.1 (19) | `de.dewertokin.aireloom.remote` | [Aireloom Remote](#aireloom-remote) |
| ✅ | Flex Remote 2.1 (19) | `de.dewertokin.flex.remote` | [Flex Remote](#flex-remote) |
| ✅ | OKIN smart remote 2.1 (23) | `de.dewertokin.okinremote.bts` | [OKIN smart remote 2.1](#okin-smart-remote-21) |
| ✅ | swissflex 1.0 (6) | `de.dewertokin.swissflex.rm4` | [swissflex](#swissflex) |
| ✅ | Grand Luxe remote smart 1.0 (6) | `de.dewertokin.grandluxe.rm4` | [swissflex](#swissflex) |
| ✅ | rummel remote 1.0 (1) | `de.dewertokin.rummelremote` | [rummel remote](#rummel-remote) |
| ✅ | OKIN smart remote 2.0 (202) | `de.dewertokin.BicoFlexRemote` | [BicoFlex](#bicoflex) |
| ✅ | RUF Betten Motor 1.2 (6) | `de.dewertokin.ruf` | [RUF Betten Motor](#ruf-betten-motor) |
| ✅ | Vispring Remote 2.1 (19) | `de.dewertokin.vispring.remote` | [Vispring Remote](#vispring-remote) |
| ✅ | Hästens remote 2.0 (200) | `de.okin.hastens.remote` | [Hästens remote](#hästens-remote) |
| ✅ | DEWERT smart remote 2.1 (14) | `de.dewertokin.dewert` | [DEWERT smart remote](#dewert-smart-remote) |
| ✅ | HILDING ANDERS 1.0 (1) | `de.dewertokin.hildinganders` | [HILDING ANDERS](#hilding-anders) |
| ✅ | Froli remote 1.0 (10) | `de.dewertokin.froliremote` | [Froli remote](#froli-remote) |
| ✅ | RÖWA remote 1.0 (4) | `de.dewertokin.rowa.de.dewertokin.rowa.remote` | [Legacy RÖWA remote](#legacy-röwa-remote) |
| Not tested on hardware | Easy Rest 1.1.1 (8) | `com.okin.easy_rest` | [Easy Rest](#easy-rest) |
| ✅ | [RÖWA Fernbedienung](https://play.google.com/store/apps/details?id=de.dewertokin.roewaremote) 1.1.0 | `de.dewertokin.roewaremote` | [RÖWA](#röwa-fernbedienung) |
| ✅ | Independence 1.1.0 (5), not yet tested on hardware | `com.okin.bedding.customaticdemo` | [Independence](#independence-customatic-demo), chosen in setup |
| ✅ | OKIN Motion Bed 1.0 (2), not yet tested on hardware | `com.okin.motionbed` | [OKIN Motion Bed](#okin-motion-bed), chosen in setup |
| ⚠️ | [OKIN ComfortBed II-N](https://play.google.com/store/apps/details?id=com.ore.jalon.neworebeding) | `com.ore.jalon.neworebeding` | [Okimat](#okimat), not fully checked |
| ✅ | [OKIN Comfort Bed](https://play.google.com/store/apps/details?id=com.ore.okincomfortbed) 1.1.6 (8), not yet tested on hardware | `com.ore.okincomfortbed` | [ORE comfort-bed profile](keeson.md#okin-comfort-bed), a Keeson profile |
| ✅ | [OKIN Smart Bed](https://play.google.com/store/apps/details?id=com.okin.bedding.smartbedwifi) | `com.okin.bedding.smartbedwifi` | [SmartBed app](smartbed.md) |
| ⚠️ | Rize II | `com.okin.bedding.rizeii` | [Okimat](#okimat), not fully checked |
| ✅ | [Comfort Enhancement 3 / Comfort Plus3](https://play.google.com/store/apps/details?id=com.okin.apex) 1.4.0 (5) | `com.okin.apex` | [Comfort Enhancement 3](#comfort-enhancement-3) |
| ✅ | [Resident Adjustable Bed](https://play.google.com/store/apps/details?id=com.okin.bedding.rizeResident) 1.0.1 | `com.okin.bedding.rizeResident` | [Okin CST](#okin-cst) (Rize Resident) |
| ✅ | [Customatic Technologies Z-Series](https://play.google.com/store/apps/details?id=com.okin.bedding.glory) 1.0.4 (5) | `com.okin.bedding.glory` | [Customatic Z-Series](#customatic-z-series) |
| ✅ | JobsAI智能助眠床 1.0.6 (7) | `com.okin.bedding.jobs` | [JobsAI](#jobsai) |
| ✅ | [Jordan's Tranquil](https://play.google.com/store/apps/details?id=com.okin.bedding.tranquil) 1.0.2 (3) | `com.okin.bedding.tranquil` | [Jordan's Tranquil](#jordans-tranquil) |
| ⚠️ | Jobs 賈伯斯 | `com.okin.bedding.jobs` | [Okimat](#okimat), not fully checked |
| ✅ | [OKIN Smart Remote / FurniMove](https://play.google.com/store/apps/details?id=com.okin.okinsmartcomfort) 2.2.0 (19) | `com.okin.okinsmartcomfort` | [Okimat](#okimat), [DewertOkin](#dewertokin), [RF ECO BT stair lift](#rf-eco-bt-stair-lift), [FurniMove: DOT receivers](furnimove.md#dot-receivers) |
| ✅ | [Customatic Clarity](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticclarity) 1.0.1 | `com.okin.bedding.customaticclarity` | [Customatic Clarity](#customatic-clarity) |
| ✅ | [Customatic Jerome's](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticjeromes) 1.0.1 | `com.okin.bedding.customaticjeromes` | [Customatic Jerome's](#customatic-jeromes) |
| ✅ | [Customatic Remedy](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticremedy) 1.0.1 | `com.okin.bedding.customaticremedy` | [Customatic Remedy](#customatic-remedy) |
| ✅ | [Prodigy 2L](https://play.google.com/store/apps/details?id=com.leggett.prodigy2L) 1.2 (15) | `com.leggett.prodigy2L` | [Prodigy 2L](#prodigy-2l) |
| ✅ | [Prodigy 2](https://play.google.com/store/apps/details?id=com.leggett.prodigy2) 2.2.0 (44) | `com.leggett.prodigy2` | [Prodigy 2](#prodigy-2) |
| ✅ | [Prodigy CE / Prodigy 4](https://play.google.com/store/apps/details?id=com.leggett.prodigy4) 1.2.0 (18) | `com.leggett.prodigy4` | [Prodigy CE](#prodigy-ce-prodigy-4) |
| ✅ | [U / Ultra Series](https://play.google.com/store/apps/details?id=com.leggett.useries) 2.1 (16) | `com.leggett.useries` | [U Series](#u-series) |
| ✅ | DANDY HOME 1.0.51 (63) | `com.dandyhome.app` | [DANDY HOME](#dandy-home) |
| ✅ | [Simmons Blue](https://play.google.com/store/apps/details?id=com.okin.simmonsBlue) 1.0.0 (30) | `com.okin.simmonsBlue` | [Simmons Blue](#simmons-blue) |
| ✅ | Minamoto Bed 1.1.4 (build 40) | `com.okin.minamotobed.release` | [Minamoto Bed](#minamoto-bed) |
| ✅ | [SIMMONS](https://play.google.com/store/apps/details?id=com.okin.simmons) 1.12.9 (code 99) | `com.okin.simmons` | [SIMMONS](#simmons) |
| ✅ | [OKIN SleepEase / DoubleSleep](https://play.google.com/store/apps/details?id=com.okin.doublesleep) 1.2.24 (code 109) | `com.okin.doublesleep` | [OKIN SleepEase](#okin-sleepease) |
| ✅ | [MFRM Sleepy's Elite](https://play.google.com/store/apps/details?id=com.okin.bedding.sleepy) | `com.okin.bedding.sleepy` | [Sleepy's legacy CB25](#sleepys-legacy-cb25) |
| ✅ | [AdjustableM5X4](https://play.google.com/store/apps/details?id=com.starcode.abm5_4) 1.0.1 (3) | `com.starcode.abm5_4` | [AdjustableM5X4](#adjustablem5x4) |
| ✅ | [Jordan's Sanctuary - O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizeSanctuary) 1.0.1 (2) | `com.okin.bedding.rizeSanctuary` | [Okin CST](#okin-cst) (Rize Sanctuary) |
| ✅ | [Rize Aviada - O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizeaviada) 1.0.1 (2) | `com.okin.bedding.rizeaviada` | [Okin CST](#okin-cst) (Rize Aviada) |
| ✅ | [POWER BOB ULTRA-O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizebob) 1.0.1 (2) | `com.okin.bedding.rizebob` | [Okin CST](#okin-cst) (Rize Bob) |
| ✅ | [Rize Contemporary III - O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizecontempo) 1.0.2 (3) | `com.okin.bedding.rizecontempo` | [Okin CST](#okin-cst) (Rize Contempo) |
| ✅ | [Carefree](https://play.google.com/store/apps/details?id=com.okin.bedding.rizeiicarefree) 1.0.1 (2) | `com.okin.bedding.rizeiicarefree` | [Okin CST](#okin-cst) (Rize II Carefree) |
| ✅ | [Rize Clarity II - O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizeiiclarity) 1.0.1 (2) | `com.okin.bedding.rizeiiclarity` | [Okin CST](#okin-cst) (Rize II Clarity) |
| ✅ | [Mattress Firm 900 - O / MFirm 900 - O](https://play.google.com/store/apps/details?id=com.okin.bedding.rizemf900) 1.1.2 (4) | `com.okin.bedding.rizemf900` | [Okin CST](#okin-cst) (Rize MF900, the Auto profile) |
| ✅ | [Support 挺你 科技調整床](https://play.google.com/store/apps/details?id=com.okin.bedding.support) 1.0.4 (5) | `com.okin.bedding.support` | [Okin CST](#okin-cst) (Support) |
| ✅ | [Nectar Move](https://play.google.com/store/apps/details?id=com.okin.bedding.nectarmotion) 1.0.1 (2) | `com.okin.bedding.nectarmotion` | [Okin CST](#okin-cst) (Nectar Move) |
| ✅ | [Jordan's Serenity](https://play.google.com/store/apps/details?id=com.okin.bedding.serenity) 1.0.1 (code 2) | `com.okin.bedding.serenity` | [Jordan's Serenity](#jordans-serenity) |
| ✅ | [Jordan's Restful](https://play.google.com/store/apps/details?id=com.okin.bedding.restful) 1.0.2 (3) | `com.okin.bedding.restful` | [Jordan's Restful](#jordans-restful) |
| ✅ | [마이저모벨](https://play.google.com/store/apps/details?id=com.okin.meisemobell) 1.2.8 (30) | `com.okin.meisemobell` | [Meisemobell](#meisemobell--마이저모벨) |
| ✅ | [Superior sleep](https://play.google.com/store/apps/details?id=com.okin.bedding.superior.superior) 1.0.0 (2) | `com.okin.bedding.superior.superior` | [SS350 / SS650](#superior-sleep-ss350--ss650) |
| ✅ | [Rize Home](https://play.google.com/store/apps/details?id=com.okin.rize) 1.1.2 (12) | `com.okin.rize` | [Remedy III / Contempo IV](#rize-home-remedy-iii--contempo-iv) |
| ✅ | Shuda 1.0.6 (19) | `com.okin.shuda` | [Shuda](#shuda) |
| ✅ | [N32 Motion Bed](https://play.google.com/store/apps/details?id=com.okin.simmonskorea) 1.1.14 (38) | `com.okin.simmonskorea` | [N32 Motion Bed](#n32-motion-bed) |
| ✅ | [Resident Adjustable Base](https://play.google.com/store/apps/details?id=com.okin.resident.release) 1.0.0 (1) | `com.okin.resident.release` | [Resident Adjustable Base](#resident-adjustable-base) |
| ✅ | MattressPoint 1.0.3 (5) | `com.okin.MattressPoint` | [MattressPoint](#mattresspoint) |
| ✅ | Sleeptime Australia 1.0.1 (2) | `com.okin.sleeptime` | [Sleeptime](#sleeptime) |
| ✅ | [Sleeptone](https://play.google.com/store/apps/details?id=com.okin.sleeptone) 1.0.3 (4) | `com.okin.sleeptone` | [Sleeptone](#sleeptone) |
| ✅ | [Ultramatic Smart Bed](https://play.google.com/store/apps/details?id=com.okin.ultramaticSmartBed) 1.1.2 (5) | `com.okin.ultramaticSmartBed` | [Ultramatic Smart Bed](#ultramatic-smart-bed) |
| ✅ | [Morpheus Bed](https://play.google.com/store/apps/details?id=com.okin.morpheus) 1.0.0 (1) | `com.okin.morpheus` | [Morpheus Bed](#morpheus-bed) |
| ✅ | [Adjustable bed](https://play.google.com/store/apps/details?id=com.okin.bedding.adjustbed) 1.2.1 (43) | `com.okin.bedding.adjustbed` | [Adjustable bed app](#adjustable-bed-app) |
| ✅ | [Adjustable bed(Lumbar)](https://play.google.com/store/apps/details?id=com.okin.bedding.adjustablelumbar) 1.2.2 (code 33) | `com.okin.bedding.adjustablelumbar` | [Adjustable bed (Lumbar)](#adjustable-bed-lumbar) |
| ✅ | [Eshine Sleep](https://play.google.com/store/apps/details?id=com.okin.eshine) 1.2.0 (24) | `com.okin.eshine` | [eShine](#eshine) (E2000, E3000/E3100, E3101G, E5000) |
| ✅ | [Leva Smart App](https://play.google.com/store/apps/details?id=com.levasleep.bedremote) 1.0.3 (23) | `com.levasleep.bedremote` | [Leva Bed Remote](#leva-bed-remote) |

⚠️ These apps are not fully checked, so the profile listed for them may not
match your bed, and setup does not name them.

Beds controlled with FurniMove handset IDs normally use the
[FurniMove / OKIN Smart Remote](furnimove.md) app profile.

## Features

| Feature | Okimat | DewertOkin | RF ECO BT stair | Customatic | Leggett Okin |
|---|---|---|---|---|---|
| Motor control | ✅ Per handset | ✅ Head, feet | ✅ One stair actuator | ✅ Back, legs; Remedy adds lumbar | ✅ Head, feet, plus pillow and/or lumbar per app |
| Simultaneous movement | ⚠️ Held motors move together; the app cannot do this (see [Controls](#okimat)) | ❌ | ❌ | ✅ `customatic_move_simultaneously`, and `timed_move` calls on different motors run together | ✅ Prodigy CE and U Series: `timed_move` calls on different motors run together |
| Hold until release | ❌ | ❌ | ❌ | ✅ Renewable `timed_move` and `hold_control` | ✅ Renewable `timed_move` and `hold_control` |
| Position feedback | ⚠️ Some receivers | ❌ | ❌ | ❌ | ❌ |
| Flat | ✅ Most handsets | ✅ | ❌ | ✅ (Jerome's also Restored Flat) | ✅ Held button |
| Other presets | Zero-G, anti-snore / quiet sleep where the handset has them | Zero-G, TV, Quiet Sleep | ❌ | Named memory-page controls | Snore |
| Memory presets | ✅ 1-4 slots per handset, save key | ✅ 2 slots, no save | ❌ | ❌ Numbered slots; ✅ named hold buttons | ✅ Prodigy: four favorites incl. fixed Snore; U Series: two held memory controls and SET |
| Massage | ✅ Handsets with massage keys | ✅ Wave, head, foot, off | ❌ | ❌ | ✅ Head/foot up/down, on/off toggle, wave step |
| Under-bed lights | ✅ Toggle, handsets with a light key | ✅ Toggle | ❌ | ✅ Clarity/Remedy toggle; ❌ Jerome's | ✅ Toggle; Prodigy CE adds a light that shows its state |
| Sync, child lock | ✅ Handsets with those keys | ❌ | ❌ | ❌ | ❌ |
| Sleep and alarm timers | ❌ | ❌ | ❌ | ❌ | ✅ The bed's own timers |
| Control mode | ❌ | ❌ | ❌ | ❌ | ⚠️ Prodigy apps; no press-and-hold button on Prodigy CE |
| Device Information | ❌ | ❌ | ❌ | ✅ Five diagnostic sensors | ✅ Diagnostics |
| BLE pairing | ✅ Required | ❌ | ✅ Asked for | ❌ | ✅ Required |

[Aireloom Remote](#aireloom-remote) moves the back and legs and has controls for the under-bed light, outlet and lock.

RÖWA’s three 32-bit remote layouts have their own [feature and control reference](#röwa-fernbedienung).
[Hästens remote](#hästens-remote) supports held head and foot movement, separately or together.
[HILDING ANDERS](#hilding-anders) supports held head and foot movement and a
combined lowering control.

The 40-bit profiles:

| Feature | SIMMONS | SleepEase | Sleepy's legacy CB25 | AdjustableM5X4 | eShine |
|---|---|---|---|---|---|
| Motor control | ✅ Back, legs | ✅ Head, foot, lumbar, headrest, hips (P1, P2) | ✅ Head, foot, lumbar, neck | ✅ Head, foot, both together | ✅ Head, foot; E5000 adds Head Tilt |
| Position feedback | ❌ | ❌ | ✅ 0-100 % | ❌ | ❌ |
| Presets | ✅ Flat; Zero-G, TV/PC, Anti-snore on a regular bed | ✅ Held (P1) or one-shot (P2) recalls | ✅ Flat, TV, Zero-G, Anti-snore, Lounge | ✅ Flat, TV, Lounge, Zero-G, Anti-snore | ✅ Held Flat, Zero-G, Anti-snore, Reading, TV, Flat + Zero-G |
| Memory presets | ✅ Custom Mode, saved by a 5.5 s hold | ✅ Two recalls | ✅ 2 slots with save | ✅ Memory A, named saves and reset | ❌ |
| Massage | ❌ | ✅ | ✅ | ✅ Intensity, wave and timer once massage is on | ✅ E3000/E3100, E5000 |
| Under-bed lights | ✅ | ✅ Toggle | ✅ | ✅ By selector | ✅ E3000/E3100, E3101G, E5000: hold-to-use toggle that shows its state |
| Alarms and clock | ✅ Two slots, clock sync | ✅ | ❌ | ❌ | ✅ Next-occurrence alarm, clock sync |
| Left and right on one address | ❌ | ❌ | ❌ | ❌ | ❌ |
| Hold until release | ✅ | ❌ | ✅ | ✅ | ✅ |
| BLE pairing | ❌ | ❌ | ❌ | ❌ | ❌ |

Shuda provides head and foot movement, flat, zero gravity, TV, one custom
memory, an under-bed light toggle and two configurable wake alarms. See the
[Shuda controls](#shuda) for hold and save behavior.

[Sleeptime](#sleeptime) provides layout-specific held movement, presets, two
memory slots, a light toggle, massage controls and one bed alarm. It has
massage and alarm status feedback.

[Sleeptone](#sleeptone) offers back, leg and neck movement, five presets, a
light toggle, massage controls, clock sync and one alarm. Both Bluetooth
connections report massage and alarm settings.

[DANDY HOME](#dandy-home) offers held movement on three controls, preset recall
and saves, clock sync and a bed alarm.

The 96-bit profiles:

| Feature | Okin CST | Jordan's Serenity | Jordan's Tranquil | Customatic Z-Series |
|---|---|---|---|---|
| Motor control | ✅ Head, foot; lumbar on Contempo, MF900 and Support, legs on Aviada | ✅ Head, foot, lumbar, head tilt | ✅ Head, foot, lumbar, head tilt | ✅ Head, foot; Z-230 head and foot together, Z-280 head tilt |
| Presets | ✅ Flat, Zero-G, Anti-snore; Lounge, Incline, Reading per product | ✅ Flat, Zero-G, TV, Leisure, Anti-snore | ✅ Flat, Zero-G, Lounge, Anti-snore | ✅ Flat, Zero-G, TV, Anti-snore |
| Memory presets | ✅ One to four per product, with save | ✅ M1, M2 with save | ✅ M1, M2 with save | ✅ M1 (Z-230) or M1, M2 (Z-280), with save |
| Massage | ⚠️ Per product | ✅ Head, foot, mode, timer, waves, off | ✅ Head, foot, mode, timer, waves, off | ✅ Toggle, mode, timer; zones or intensity per page |
| Under-bed lights | ✅ Every product except Resident | ✅ Toggle, on, off | ✅ Toggle, on, off | ✅ Toggle |
| Alarm and clock | ❌ | ❌ | ❌ | ✅ CST13/CST14 receivers |
| Hold until release | ✅ | ✅ | ✅ | ✅ |
| BLE pairing | ⚠️ Most products | ❌ | ❌ | ❌ |

The 64-bit profiles:

| Feature | Okin 64-Bit | Adjustable bed (Lumbar) |
|---|---|---|
| Motor control | ✅ Head, foot, lumbar | ✅ Head, foot, lumbar |
| Presets | ✅ Flat, Zero-G, Lounge, TV/PC, Anti-snore | ✅ Flat, Zero-G, Lounge (Leisure), Incline, Anti-snore |
| Memory presets | ✅ Two recalls, no save | ✅ Named saves by a 6 s hold |
| Massage | ✅ Toggle, intensity, wave mode | ✅ Waves, intensity, stop, check |
| Under-bed lights | ✅ Toggle, on, off | ✅ Toggle |
| Hold until release | ❌ | ✅ |
| BLE pairing | ⚠️ Custom OKIN variant | ❌ |

## Choosing a profile

Detection suggests Okimat for the Okin service, DewertOkin by device name and
Leggett Okin by Leggett names; each profile's Setup lists its rules. The stair
lift and the Customatic apps are explicit choices, and Leggett Okin entries
choose their app. A DOT receiver found by an Okin handset entry, from its Nordic
UART write characteristic, moves the entry to [FurniMove](furnimove.md#dot-receivers); SIMMONS, SleepEase,
Sleepy's Elite, AdjustableM5X4 and eShine are explicit app choices.
Choose [Sleeptone](#sleeptone) for the S5000 in the Sleeptone app. Confirm
the Bluetooth name even if discovery suggests this app.

### Home Assistant setup

The bed-type list has one **FurniMove / OKIN Smart Remote app, Okimat, Lucid,
DOT and RF ECO BT remotes · Okin** row for the [Okimat](#okimat),
[RF ECO BT stair lift](#rf-eco-bt-stair-lift) and [FurniMove](furnimove.md)
routes. Setup then asks which app or remote you use;
the receiver's name, label and services never decide it, and you don't need an
RF remote to answer.

1. **FurniMove / OKIN Smart Remote app:** choose the handset ID the app uses.
   A DOT remote (RF1058, RF34 or RF6707) is here too, under the code printed on
   it, with or without the app.
2. **No app: Okimat or OKIN handset code (requires pairing):** choose the code
   printed on the handset, the motor count, whether massage motors are fitted
   and whether to read positions.
3. **No app: single-actuator staircase, RF ECO BT (requires pairing):** confirms
   the staircase.
4. The apps the [app review](../CONFIGURATION.md#profile-recommendations) lists
   for a detected Okimat route, such as Jordan's Serenity or Adjustable bed
   (Lumbar), switch to that app's profile.
5. When detection found a route, **Keep the detected or saved controls**
   saves it.

A bed set up as [Okin CST](#okin-cst), from its row or the discovery question,
is asked the same question with its own apps first: each CST product app, then
Jordan's Serenity, Jordan's Tranquil, Jordan's Restful and Customatic Z-Series, then the answers
above. Keep saves Okin CST with its MF900 profile. An existing CST entry keeps
Configure for its product, and **Reconfigure** asks the same question, so it
can also move to another Okin route.

For an existing bed, open the entry's three-dot menu and **Reconfigure** (see
[Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed)).
The same question appears, with **Keep the detected or saved controls**
leaving the entry as it is. Before the
review, each Okin route is checked for the command endpoint its controller
writes, and the Okimat and staircase routes also check the bond; a bed without
them keeps its setup. **Configure** keeps routine settings; the handset ID, remote code and
route change only through **Reconfigure**. The [FurniMove repairs](furnimove.md#repairing-existing-configurations)
are unchanged.

<!-- generated:okin-nframe-profiles -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

### Profile summary

| Profile | Key | Bed types | Word | Frame | Write | Axes | Memory |
|---|---|---|---|---|---|---|---|
| Comfort Enhancement 3 remote 0 | `apex_0` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 1 | `apex_1` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 2 | `apex_2` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 3 | `apex_3` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 4 | `apex_4` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 1 |
| Comfort Enhancement 3 remote 5 | `apex_5` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 1 |
| Comfort Enhancement 3 remote 6 | `apex_6` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 1 |
| Comfort Enhancement 3 remote 7 | `apex_7` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 8 | `apex_8` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 9 | `apex_9` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 10 | `apex_10` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 11 | `apex_11` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 12 | `apex_12` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 13 | `apex_13` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| Comfort Enhancement 3 remote 14 | `apex_14` | `comfort_enhancement3` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 1 | `ormatek_0` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 2 | `ormatek_1` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 0 |
| OrmatekSmartBed remote 3 | `ormatek_2` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 4 | `ormatek_3` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 5 | `ormatek_4` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 1 |
| OrmatekSmartBed remote 6 | `ormatek_5` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 1 |
| OrmatekSmartBed remote 7 | `ormatek_6` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 1 |
| OrmatekSmartBed remote 8 | `ormatek_7` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 9 | `ormatek_8` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 10 | `ormatek_9` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 11 | `ormatek_10` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 12 | `ormatek_11` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 13 | `ormatek_12` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 14 | `ormatek_13` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| OrmatekSmartBed remote 15 | `ormatek_14` | `ormatek_smartbed` | 32-bit | plain frame | with response | head, feet | 2 |
| Okimat handset table | `okimat` | `okin_uuid` | 32-bit | plain; RF-Gateway envelope when detected | with response | handset table | handset table |
| DewertOkin | `dewertokin` | `okin_handle` | 32-bit | plain; RF-Gateway envelope when detected | with response | head, feet | 2 |
| OKIN Smart Remote RF ECO BT stair lift | `okin_rf_eco_bt` | `okin_rf_eco_bt` | 32-bit | plain frame | with response | stair | 0 |
| Customatic Clarity | `clarity` | `customatic_clarity` | 32-bit | plain frame | from the characteristic's properties | back, legs | 0 |
| Customatic Jerome's | `jeromes` | `customatic_jeromes` | 32-bit | plain frame | from the characteristic's properties | back, legs | 0 |
| Customatic Remedy | `remedy` | `customatic_remedy` | 32-bit | plain frame | from the characteristic's properties | back, legs, lumbar | 0 |
| Prodigy 2L | `prodigy2l` | `leggett_okin` | 32-bit | plain (R1) or envelope (R0), by selector characteristic | without response | head, feet, lumbar | 4 |
| Prodigy 2 | `prodigy2` | `leggett_okin` | 32-bit | plain (R1) or envelope (R0), by selector characteristic | without response | head, feet, pillow | 4 |
| Prodigy CE | `prodigy4` | `leggett_okin` | 32-bit | plain (R1) or envelope (R0), by selector characteristic | without response | head, feet, pillow, lumbar | 4 |
| U Series | `useries` | `leggett_okin` | 32-bit | plain (R1) or envelope (R0), by selector characteristic | without response | head, feet, pillow | 2 |
| LP Control | `lp_control` | `leggett_okin` | 32-bit | plain (R1) or envelope (R0), by selector characteristic | without response | head, feet, pillow, lumbar | 4 |
| SIMMONS SmartBed names | `simmons_smartbed` | `simmons` | 40-bit | plain frame | without response | back, legs | 1 |
| SIMMONS OKIN names | `simmons_okin` | `simmons` | 40-bit | Keeson E6 frame; inclined keys plain | with response | back, legs | 1 |
| OKIN SleepEase | `doublesleep` | `doublesleep` | 40-bit | plain frame | without response | head, feet, lumbar, pillow, hip | 2 |
| Sleepy's Elite legacy CB25 | `sleepys_box25` | `sleepys_box25` | 40-bit | plain frame | without response | head, foot, lumbar, neck | 2 |
| AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442 | `starcode_abm5_4` | `starcode_abm5_4` | 40-bit | plain frame | without response | head, foot | 1 |
| AdjustableM5X4 BOX3633 | `starcode_abm5_4_box3633` | `starcode_abm5_4` | 40-bit | plain frame | without response | head, foot | 1 |
| AdjustableM5X4 BOX25 | `starcode_abm5_4_box25` | `starcode_abm5_4` | 40-bit | plain frame | without response | head, foot | 1 |
| AdjustableM5X4 BOX15 | `starcode_abm5_4_box15` | `starcode_abm5_4` | 40-bit | plain frame | without response | head, foot | 1 |
| AdjustableM5X4 BOX1220 | `starcode_abm5_4_box1220` | `starcode_abm5_4` | 40-bit | plain frame | without response | head, foot | 1 |
| eShine E2000 | `eshine_e2000` | `eshine_okin` | 40-bit | plain frame | without response | head, feet | 0 |
| eShine E3000 / E3100 | `eshine_e30003100` | `eshine_okin` | 40-bit | plain frame | without response | head, feet | 0 |
| eShine E3101G | `eshine_e3101g` | `eshine_okin` | 40-bit | plain frame | without response | head, feet | 1 |
| eShine E5000 | `eshine_e5000` | `eshine_okin` | 40-bit | plain frame | without response | head, feet, pillow | 0 |
| Rize Sanctuary | `cst_sanctuary` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 2 |
| Rize Resident | `cst_resident` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 4 |
| Rize Aviada | `cst_aviada` | `okin_cst` | 96-bit | plain frame | with response | head, feet, lumbar | 3 |
| Rize Bob | `cst_bob` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 2 |
| Rize Contempo | `cst_contempo` | `okin_cst` | 96-bit | plain frame | with response | head, feet, lumbar | 3 |
| Rize II Carefree | `cst_carefree` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 1 |
| Rize II Clarity | `cst_clarity` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 3 |
| Rize MF900 | `cst_mf900` | `okin_cst` | 96-bit | plain frame | with response | head, feet, lumbar | 3 |
| Support | `cst_support` | `okin_cst` | 96-bit | plain frame | with response | head, feet, lumbar | 3 |
| Nectar Move | `cst_nectar_move` | `okin_cst` | 96-bit | plain frame | with response | head, feet | 2 |
| Independence (Customatic Demo) | `customatic_demo` | `customatic_demo` | 96-bit | plain frame | from the characteristic's properties | back, legs, seat, rotation | 0 |
| JobsAI Model X / Y | `jobs_mode1` | `jobs` | 96-bit | plain frame | from the characteristic's properties | head, feet | 2 |
| JobsAI Model Z | `jobs_mode2` | `jobs` | 96-bit | plain frame | from the characteristic's properties | head, feet | 2 |
| Jordan's Serenity | `serenity` | `serenity` | 96-bit | plain frame | from the characteristic's properties | head, feet | 2 |
| Jordan's Tranquil | `tranquil` | `tranquil` | 96-bit | plain frame | from the characteristic's properties | head, feet | 2 |
| Customatic Z-230 | `zseries_z230` | `customatic_zseries` | 96-bit | plain frame | from the characteristic's properties | head, feet | 1 |
| Customatic Z-280 | `zseries_z280` | `customatic_zseries` | 96-bit | plain frame | from the characteristic's properties | head, feet | 2 |
| Rize Remedy II | `rize_remedy_ii` | `rize_remedy_ii` | 96-bit | plain frame | from the characteristic's properties | head, feet, lumbar | 3 |
| Jordan's Restful | `restful` | `restful` | 96-bit | plain frame | from the characteristic's properties | head, feet, lumbar | 2 |
| OKIN Motion Bed | `okin_motionbed` | `okin_motionbed` | 32-bit | fixed E5 gateway envelope | with response | back, middle, legs | 2 |
| N32 Motion Bed | `n32_motion_bed` | `n32_motion_bed` | 40-bit | plain frame | with response | back, legs, head | 3 |
| Shuda | `shuda` | `shuda` | 40-bit | plain frame | with response | back, legs | 1 |
| Resident Adjustable Base | `resident` | `resident` | 64-bit | plain frame | with response | head, feet | 2 |
| Ultramatic Smart Bed | `ultramatic_smart_bed` | `ultramatic_smart_bed` | 40-bit | plain frame | without response | head, foot, headtilt, lumbar, hips | 2 |
| MattressPoint BOX2422 | `mattresspoint:BOX2422` | `mattresspoint` | 40-bit | plain frame | without response | back, legs, both | 0 |
| MattressPoint BOX2442 | `mattresspoint:BOX2442` | `mattresspoint` | 40-bit | plain frame | without response | back, legs, both, head_tilt, lumbar | 0 |
| Sleeptime | `sleeptime` | `sleeptime` | 40-bit | plain frame | without response | per selector | 2 |
| Sleeptone BOX15 | `sleeptone_box15` | `sleeptone` | 32-bit | Keeson E6 frame | with response | back, legs, neck | 0 |
| Sleeptone BOX24 | `sleeptone_box24` | `sleeptone` | 40-bit | plain frame | with response | back, legs, neck | 0 |
| OKIN 64-bit Nordic UART | `okin_64bit_nordic` | `okin_64bit` | 64-bit | plain frame | without response | head, feet, lumbar | 2 |
| OKIN 64-bit OKIN service | `okin_64bit_custom` | `okin_64bit` | 64-bit | plain frame | with response | head, feet, lumbar | 2 |
| Adjustable bed (Lumbar) 36_33_04a | `adjustable_lumbar_okin` | `adjustable_lumbar` | 64-bit | plain frame | with response | head, feet, lumbar | 0 |
| Adjustable bed (Lumbar) 25_42_02 | `adjustable_lumbar_star` | `adjustable_lumbar` | 64-bit | plain frame | without response | head, feet, lumbar | 0 |

### Hold and release timing

| Profile | Hold refresh | Repeats | Release |
|---|---|---|---|
| Comfort Enhancement 3 remote 0 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 1 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 2 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 3 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 4 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 5 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 6 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 7 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 8 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 9 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 10 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 11 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 12 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 13 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| Comfort Enhancement 3 remote 14 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 200 ms after the last write |
| OrmatekSmartBed remote 1 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 2 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 3 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 4 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 5 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 6 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 7 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 8 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 9 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 10 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 11 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 12 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 13 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 14 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| OrmatekSmartBed remote 15 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP 100 ms apart, first 200 ms after the hold ends |
| Okimat handset table | entry pulse delay | entry pulse count | 1 STOP |
| DewertOkin | entry pulse delay | entry pulse count | 1 STOP |
| OKIN Smart Remote RF ECO BT stair lift | 100 ms | entry pulse count | none (refresh ends) |
| Customatic Clarity | 120 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after the last write |
| Customatic Jerome's | 120 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after the last write |
| Customatic Remedy | 120 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after the last write |
| Prodigy 2L | 100 ms | entry pulse count; until release with a renewable hold | 4 STOP at 100 ms |
| Prodigy 2 | 100 ms | entry pulse count; until release with a renewable hold | 4 STOP at 100 ms |
| Prodigy CE | 100 ms | entry pulse count; until release with a renewable hold | 4 STOP at 100 ms |
| U Series | 100 ms | entry pulse count; until release with a renewable hold | 4 STOP at 100 ms |
| LP Control | 100 ms | entry pulse count; until release with a renewable hold | 4 STOP at 100 ms |
| SIMMONS SmartBed names | 300 ms | entry pulse count; until release with a renewable hold | 2 STOP at 300 ms, 100 ms after the last write |
| SIMMONS OKIN names | 300 ms | entry pulse count; until release with a renewable hold | 2 STOP at 300 ms, 100 ms after the last write |
| OKIN SleepEase | 300 ms | entry pulse count | 1 STOP |
| Sleepy's Elite legacy CB25 | entry pulse delay | entry pulse count | 1 STOP |
| AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442 | 100 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| AdjustableM5X4 BOX3633 | 100 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| AdjustableM5X4 BOX25 | 100 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| AdjustableM5X4 BOX15 | n/a | n/a | moves with its own frames |
| AdjustableM5X4 BOX1220 | n/a | n/a | moves with its own frames |
| eShine E2000 | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after the last write |
| eShine E3000 / E3100 | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after the last write |
| eShine E3101G | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after the last write |
| eShine E5000 | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after the last write |
| Rize Sanctuary | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize Resident | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize Aviada | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize Bob | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize Contempo | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize II Carefree | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize II Clarity | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize MF900 | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Support | entry pulse delay | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Nectar Move | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Independence (Customatic Demo) | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after release |
| JobsAI Model X / Y | 200 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| JobsAI Model Z | 200 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Jordan's Serenity | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Jordan's Tranquil | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Customatic Z-230 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Customatic Z-280 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Rize Remedy II | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| Jordan's Restful | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms, 100 ms after the last write |
| OKIN Motion Bed | 200 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| N32 Motion Bed | 200 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| Shuda | 200 ms | entry pulse count; until release with a renewable hold | 1 STOP |
| Resident Adjustable Base | 300 ms | entry pulse count; until release with a renewable hold | 2 STOP at 300 ms |
| Ultramatic Smart Bed | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after the last write |
| MattressPoint BOX2422 | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after release or cancellation |
| MattressPoint BOX2442 | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after release or cancellation |
| Sleeptime | 300 ms | entry pulse count; until release with a renewable hold | 1 STOP, 100 ms after release or cancellation |
| Sleeptone BOX15 | 200 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after release or cancellation |
| Sleeptone BOX24 | 200 ms | entry pulse count; until release with a renewable hold | 1 STOP, 200 ms after release or cancellation |
| OKIN 64-bit Nordic UART | entry pulse delay | entry pulse count | 1 STOP |
| OKIN 64-bit OKIN service | entry pulse delay | entry pulse count | 1 STOP |
| Adjustable bed (Lumbar) 36_33_04a | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms |
| Adjustable bed (Lumbar) 25_42_02 | 100 ms | entry pulse count; until release with a renewable hold | 2 STOP at 100 ms |

Entry pulse settings are the configured motor pulse count and delay.

### One-shot timing

| Profile | Presets and recall | Memory recall | Memory save | Sync, child lock | Light, massage | Control mode |
|---|---|---|---|---|---|---|
| Comfort Enhancement 3 remote 0 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 1 | once, 2 STOP | once, 2 STOP | n/a | n/a | n/a | n/a |
| Comfort Enhancement 3 remote 2 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 3 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 4 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 5 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 6 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 7 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 8 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 9 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 10 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 11 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 12 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 13 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| Comfort Enhancement 3 remote 14 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, no STOP | n/a |
| OrmatekSmartBed remote 1 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP | n/a |
| OrmatekSmartBed remote 2 | once, 2 STOP | n/a | n/a | n/a | n/a | n/a |
| OrmatekSmartBed remote 3 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP | n/a |
| OrmatekSmartBed remote 4 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 5 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 6 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 7 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 8 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP | n/a |
| OrmatekSmartBed remote 9 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 10 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 11 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 12 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP | n/a |
| OrmatekSmartBed remote 13 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP | n/a |
| OrmatekSmartBed remote 14 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| OrmatekSmartBed remote 15 | once, 2 STOP | once, 2 STOP | 40 arm, 3 slot writes | n/a | Light once, 2 STOP / [massage sequence](#ormatek-smartbed-timing) | n/a |
| Okimat handset table | 100 × 300 ms, 1 STOP | 100 × 300 ms, 1 STOP | 10 × 200 ms, no STOP (or the handset's hold) | 60 × 100 ms, 1 STOP | once, no STOP | n/a |
| DewertOkin | 100 × 300 ms, 1 STOP | 100 × 300 ms, 1 STOP | n/a | n/a | once, no STOP | n/a |
| OKIN Smart Remote RF ECO BT stair lift | n/a | n/a | n/a | n/a | n/a | n/a |
| Customatic Clarity | once, no STOP | once, no STOP | n/a | n/a | once, no STOP | n/a |
| Customatic Jerome's | 3 × 0 ms, no STOP | 3 × 0 ms, no STOP | n/a | n/a | n/a | n/a |
| Customatic Remedy | once, no STOP | once, no STOP | n/a | n/a | once, no STOP | n/a |
| Prodigy 2L | 10 × 100 ms, no STOP | 10 × 100 ms, no STOP | n/a | n/a | once, then 100 ms, 4 STOP | 55 × 100 ms, 1 STOP |
| Prodigy 2 | 10 × 100 ms, no STOP | 10 × 100 ms, no STOP | n/a | n/a | once, then 100 ms, 4 STOP | 55 × 100 ms, 1 STOP |
| Prodigy CE | 10 × 100 ms, no STOP | 10 × 100 ms, no STOP | n/a | n/a | once, then 100 ms, 4 STOP | 55 × 100 ms, 1 STOP |
| U Series | 10 × 100 ms, no STOP | 10 × 100 ms, no STOP | n/a | n/a | once, then 100 ms, 4 STOP | n/a |
| LP Control | once, no STOP | once, no STOP | 30 store writes at 200 ms intervals, 1 s after the final interval, then one slot write | n/a | head/foot toggle and massage stop once; other taps once, then 100 ms, 4 STOP | n/a |
| SIMMONS SmartBed names | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |
| SIMMONS OKIN names | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |
| OKIN SleepEase | n/a | n/a | n/a | n/a | n/a | n/a |
| Sleepy's Elite legacy CB25 | 3 × 100 ms, 1 STOP | 3 × 100 ms, 1 STOP | 110 × 100 ms, no STOP | n/a | once, no STOP | n/a |
| AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442 | n/a | n/a | n/a | n/a | once, no STOP | n/a |
| AdjustableM5X4 BOX3633 | n/a | n/a | n/a | n/a | once, no STOP | n/a |
| AdjustableM5X4 BOX25 | n/a | n/a | n/a | n/a | once, no STOP | n/a |
| AdjustableM5X4 BOX15 | n/a | n/a | n/a | n/a | once, no STOP | n/a |
| AdjustableM5X4 BOX1220 | n/a | n/a | n/a | n/a | once, no STOP | n/a |
| eShine E2000 | held preset, then STOP | n/a | n/a | n/a | n/a | n/a |
| eShine E3000 / E3100 | held preset, then STOP | n/a | n/a | n/a | Night Light held, STOP, then state query / massage once, then state query | n/a |
| eShine E3101G | held preset, then STOP | held up to 5000 ms, then STOP | confirmed 5500 ms hold, then STOP | n/a | Night Light held, STOP, then state query | n/a |
| eShine E5000 | held preset, then STOP | n/a | n/a | n/a | Night Light held, STOP, then state query / massage once, then state query | n/a |
| Rize Sanctuary | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize Resident | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize Aviada | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize Bob | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize Contempo | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize II Carefree | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize II Clarity | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Rize MF900 | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Support | 6 × 100 ms, 2 STOP | 6 × 100 ms, 2 STOP | n/a | n/a | 6 × 100 ms, 2 STOP | n/a |
| Nectar Move | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |
| Independence (Customatic Demo) | once, 2 STOP | n/a | n/a | n/a | once, 2 STOP | n/a |
| JobsAI Model X / Y | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| JobsAI Model Z | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Jordan's Serenity | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Jordan's Tranquil | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Customatic Z-230 | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Customatic Z-280 | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Rize Remedy II | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| Jordan's Restful | held to its deadline, 2 STOP | held to its deadline, 2 STOP | held to its deadline, 2 STOP | n/a | held to its deadline, 2 STOP | n/a |
| OKIN Motion Bed | once, no STOP | once, no STOP | once, no STOP | n/a | once, no STOP | n/a |
| N32 Motion Bed | once, 1 STOP | once, 1 STOP | n/a | n/a | n/a | n/a |
| Shuda | once, 1 STOP | once, 1 STOP | 28 × 200 ms, 1 STOP | n/a | once, 1 STOP | n/a |
| Resident Adjustable Base | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |
| Ultramatic Smart Bed | held recall | held M1/M2 | same frame, bounded save hold | n/a | one-shot, see profile | n/a |
| MattressPoint BOX2422 | n/a | n/a | n/a | n/a | n/a | n/a |
| MattressPoint BOX2442 | n/a | n/a | n/a | n/a | n/a | n/a |
| Sleeptime | held recall | held M1/M2 | same frame, bounded save hold | n/a | one-shot, see profile | n/a |
| Sleeptone BOX15 | held preset | n/a | n/a | n/a | held key | n/a |
| Sleeptone BOX24 | held preset | n/a | n/a | n/a | held key | n/a |
| OKIN 64-bit Nordic UART | once, no STOP | once, no STOP | n/a | n/a | once, no STOP | n/a |
| OKIN 64-bit OKIN service | once, no STOP | once, no STOP | n/a | n/a | once, no STOP | n/a |
| Adjustable bed (Lumbar) 36_33_04a | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |
| Adjustable bed (Lumbar) 25_42_02 | once, 2 STOP | once, 2 STOP | n/a | n/a | once, 2 STOP | n/a |

Prodigy and U Series profiles also stream Flat for 30000 ms. Prodigy 2 and 2L also
stream their memories and Snore. Prodigy profiles save a favorite by holding the
store key 5000 ms, then the slot 2000 ms. The LP Control row gives its separate
timing for Flat, memory recall and memory save.

Customatic named memory controls hold 2700 ms with no STOP. SIMMONS saves Custom
Mode by holding its recall key 5500 ms. AdjustableM5X4 presets and recalls are
held keys on its refresh; it streams Flat for 600 ms and saves or resets for 6000
ms. SleepEase P1 presets are held keys on its refresh too, as are eShine presets,
its Flat + Zero-G chord and its light; its massage keys are one write. The OKIN
Bedding apps hold every action to its own deadline, saves for 5000 ms except Rize
Remedy II, whose save chord has no threshold; see their profiles.
<!-- /generated -->

### Aliases

A bed that 4.x saved as `leggett_platt` with the `okin` model is saved as
`leggett_okin`, the bed type it ran (schema 5.11). The automatic
[`leggett_platt` setup](leggett-platt.md#aliases) never builds this controller.

Entries 4.x saved as `okimat` or `dewertokin` are saved as `okin_uuid` and
`okin_handle`, the routes they always ran.

Routes that send the same bytes as their default route keep their own id too,
since only a missing variant and `auto` share one: `okin_64bit` variant `nordic`
is what `auto` builds, but it is a saved choice that Configure and the profile
review show as its own route; `adjustable_lumbar` variant `adjustable_lumbar_star`
matches `auto` only for Star-named beds, because `auto` picks the table from the
Bluetooth name at connect.

## Wire codec

Implemented once in `custom_components/adjustable_bed/codec/okin_nframe.py`.
Profiles (`profiles/okin_nframe.py`) decide which words an app sends and how it
times them. Every frame table in this section is generated from the codec.

### Transports

<!-- generated:okin-nframe-transports -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID | Used by |
|---|---|---|
| Service | `62741523-52f9-8864-b1ab-3b3a8d65950b` | All profiles |
| Write | `62741525-52f9-8864-b1ab-3b3a8d65950b` | All profiles |
| Position notify | `0000ffe4-0000-1000-8000-00805f9b34fb` | Okimat (receivers that expose it) |
| Status notify | `62741625-52f9-8864-b1ab-3b3a8d65950b` | Leggett Okin |
| Revision selector | `00001721-0000-1000-8000-00805f9b34fb` | Leggett Okin (presence selects R1) |
| Settings write | `90311625-25fa-3346-12ef-3cfb7a2556ac` | Leggett Okin Prodigy profiles |
| Settings notify | `90311725-25fa-3346-12ef-3cfb7a2556ac` | Leggett Okin Prodigy profiles |
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | 40-bit profiles |
| Write | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | 40-bit profiles |
| Notify | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | SIMMONS, Simmons Blue, SleepEase, Sleepy's, AdjustableM5X4, eShine, Shuda, Sleeptime, Sleeptone BOX24 |

The settings channel opens with `01 02` after subscribing. SIMMONS also accepts
FFE5/FFE9 with FFE0/FFE4, and AdjustableM5X4 two more transports; see their
profiles.
<!-- /generated -->

Numeric GATT handles vary by device and firmware, so every profile writes by
characteristic UUID. Issue [#394](https://github.com/kristofferR/ha-adjustable-bed/issues/394)
reported a bed whose write characteristic was handle `0x000d` while `0x0013`
belonged to another attribute.

### Framing and checksum

**Frame:** `N 02 <N-byte command word, big-endian>`, so a frame is `N + 2` bytes.
The 32-bit profiles use `N = 4`, giving six bytes. The 96-bit CST profiles use
`N = 12`: two independently routed 32-bit fields, primary then secondary, and 32
zero bits, fourteen bytes in all (`codec.frame96()`). The app chooses the field
per action, so a key's word records its field. The 40-bit profiles use
`N = 5`: the 32-bit key word, then one selector byte, seven bytes in all
(`codec.frame40()`). The selector picks a side on the
[SmartBed app](smartbed.md)'s CB24AB receiver (`AA` for A, `BB` for B) and is
`00` everywhere else. The 64-bit profiles use `N = 8`, ten bytes,
and Sleepy's legacy CB25 and AdjustableM5X4 send a few 64-bit `08 02` frames
too. The codec also builds the 48-bit width, which [AdjustaMattress](keeson.md#adjustamattress)
P4 sends. There is no checksum, sequence number or authentication payload.

**Other frames of the 40-bit routes:** two-byte `00 <code>` requests
(`codec.request()`), 6-byte `04 E0 <parameter> <value> <value2> 00` setting
frames (`codec.extended()`) and 5-byte `03 F0 <axis> <target> 00` position
targets (`codec.position_target()`), and setting records that carry their field
count first, then an opcode (`codec.record()`): the 9-byte `07 04` clock
(`codec.clock()`) and alarms `07 05` or `08 05`, plus SIMMONS SmartBed's second
slot `07 06` (`codec.alarm()`). Serenity's clock is `07 06` too. What each one
asks for, and how an app derives its fields, is profile data. eShine,
AdjustaMattress P3 and P4, SIMMONS SmartBed and Serenity send them.
SIMMONS OKIN names carry the same 32-bit masks in a Keeson E6 frame,
`E6 FE 16 <word, little-endian> 00 <checksum>`, built by `codec/keeson.py`.

**Command word:** a bit mask of held keys. Keys held together are one frame with
several bits set, and the zero word releases every key (STOP).

**RF-Gateway envelope (revision 0):** `E5 FE 16 <command word> <checksum>`, eight
bytes. The checksum is the inverted low byte of the sum of the first seven bytes,
so all eight bytes sum to `0xFF`. DewertOkin RF-Gateway receivers and Leggett
boxes without the revision selector take this envelope; the words are the same.

### Command encoders

The words below are profile data, framed by `codec.frame()` or `codec.frame40()`
and, where a profile can use it, `codec.gateway_frame()`. Okimat words come
from the selected handset table; see
[Okimat handset keys](#okimat-handset-keys).

<!-- generated:okin-nframe-keys -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

#### DewertOkin keys

| Command | Word | Frame | Envelope (R0) |
|---|---|---|---|
| Head up | `0x00000001` | `04 02 00 00 00 01` | `E5 FE 16 00 00 00 01 05` |
| Head down | `0x00000002` | `04 02 00 00 00 02` | `E5 FE 16 00 00 00 02 04` |
| Feet up | `0x00000004` | `04 02 00 00 00 04` | `E5 FE 16 00 00 00 04 02` |
| Feet down | `0x00000008` | `04 02 00 00 00 08` | `E5 FE 16 00 00 00 08 FE` |
| Flat | `0x10000000` | `04 02 10 00 00 00` | `E5 FE 16 10 00 00 00 F6` |
| Zero-G | `0x00004000` | `04 02 00 00 40 00` | `E5 FE 16 00 00 40 00 C6` |
| TV | `0x00003000` | `04 02 00 00 30 00` | `E5 FE 16 00 00 30 00 D6` |
| Anti-snore / Snore | `0x00008000` | `04 02 00 00 80 00` | `E5 FE 16 00 00 80 00 86` |
| Memory 1 | `0x00001000` | `04 02 00 00 10 00` | `E5 FE 16 00 00 10 00 F6` |
| Memory 2 | `0x00002000` | `04 02 00 00 20 00` | `E5 FE 16 00 00 20 00 E6` |
| Wave massage | `0x80000000` | `04 02 80 00 00 00` | `E5 FE 16 80 00 00 00 86` |
| Head massage | `0x00000800` | `04 02 00 00 08 00` | `E5 FE 16 00 00 08 00 FE` |
| Foot massage | `0x00400000` | `04 02 00 40 00 00` | `E5 FE 16 00 40 00 00 C6` |
| Massage off | `0x00000400` | `04 02 00 00 04 00` | `E5 FE 16 00 00 04 00 02` |
| Under-bed light toggle | `0x00020000` | `04 02 00 02 00 00` | `E5 FE 16 00 02 00 00 04` |
| STOP / release | `0x00000000` | `04 02 00 00 00 00` | `E5 FE 16 00 00 00 00 06` |

#### RF ECO BT keys

| Command | Word | Frame |
|---|---|---|
| Stair out (open) | `0x00000001` | `04 02 00 00 00 01` |
| Stair in (close) | `0x00000002` | `04 02 00 00 00 02` |

The stair profile has no STOP: release ends the refresh.

#### Customatic keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Back up | `0x00000001` | all | `04 02 00 00 00 01` |
| Back down | `0x00000002` | all | `04 02 00 00 00 02` |
| Legs up | `0x00000004` | all | `04 02 00 00 00 04` |
| Legs down | `0x00000008` | all | `04 02 00 00 00 08` |
| Lumbar up | `0x00000010` | Customatic Remedy | `04 02 00 00 00 10` |
| Lumbar down | `0x00000020` | Customatic Remedy | `04 02 00 00 00 20` |
| Memory page: Flat | `0x08000000` | Customatic Clarity, Customatic Remedy | `04 02 08 00 00 00` |
| Memory page: ZG | `0x00001000` | Customatic Clarity, Customatic Remedy | `04 02 00 00 10 00` |
| Memory page: ANTI | `0x00008000` | Customatic Clarity, Customatic Remedy | `04 02 00 00 80 00` |
| Memory page: Program | `0x80000000` | Customatic Clarity, Customatic Remedy | `04 02 80 00 00 00` |
| Memory page: Incline | `0x00004000` | Customatic Clarity, Customatic Remedy | `04 02 00 00 40 00` |
| Under-bed light toggle | `0x00020000` | Customatic Clarity, Customatic Remedy | `04 02 00 02 00 00` |
| Flat | `0x08000000` | Customatic Clarity, Customatic Remedy | `04 02 08 00 00 00` |
| Flat | `0x10000000` | Customatic Jerome's | `04 02 10 00 00 00` |
| Restored Flat | `0x08000000` | Customatic Jerome's | `04 02 08 00 00 00` |
| STOP / release | `0x00000000` | all | `04 02 00 00 00 00` |

#### Leggett Okin keys

| Command | Word | Profiles | Frame | Envelope (R0) |
|---|---|---|---|---|
| Head up | `0x00000001` | all | `04 02 00 00 00 01` | `E5 FE 16 00 00 00 01 05` |
| Head down | `0x00000002` | all | `04 02 00 00 00 02` | `E5 FE 16 00 00 00 02 04` |
| Feet up | `0x00000004` | all | `04 02 00 00 00 04` | `E5 FE 16 00 00 00 04 02` |
| Feet down | `0x00000008` | all | `04 02 00 00 00 08` | `E5 FE 16 00 00 00 08 FE` |
| Pillow up | `0x00000010` | Prodigy 2, Prodigy CE, U Series, LP Control | `04 02 00 00 00 10` | `E5 FE 16 00 00 00 10 F6` |
| Pillow down | `0x00000020` | Prodigy 2, Prodigy CE, U Series, LP Control | `04 02 00 00 00 20` | `E5 FE 16 00 00 00 20 E6` |
| Lumbar up | `0x00000040` | Prodigy 2L, Prodigy CE, LP Control | `04 02 00 00 00 40` | `E5 FE 16 00 00 00 40 C6` |
| Lumbar down | `0x00000080` | Prodigy 2L, Prodigy CE, LP Control | `04 02 00 00 00 80` | `E5 FE 16 00 00 00 80 86` |
| Flat | `0x08000000` | all | `04 02 08 00 00 00` | `E5 FE 16 08 00 00 00 FE` |
| Memory 1 | `0x00001000` | all | `04 02 00 00 10 00` | `E5 FE 16 00 00 10 00 F6` |
| Memory 2 | `0x00002000` | all | `04 02 00 00 20 00` | `E5 FE 16 00 00 20 00 E6` |
| Memory 3 | `0x00004000` | Prodigy 2L, Prodigy 2, Prodigy CE, LP Control | `04 02 00 00 40 00` | `E5 FE 16 00 00 40 00 C6` |
| Memory 4 | `0x00008000` | Prodigy 2L, Prodigy 2, Prodigy CE, LP Control | `04 02 00 00 80 00` | `E5 FE 16 00 00 80 00 86` |
| Anti-snore / Snore | `0x00004000` | all | `04 02 00 00 40 00` | `E5 FE 16 00 00 40 00 C6` |
| Memory store (arm) | `0x00010000` | all | `04 02 00 01 00 00` | `E5 FE 16 00 01 00 00 05` |
| Head massage up | `0x00000800` | all | `04 02 00 00 08 00` | `E5 FE 16 00 00 08 00 FE` |
| Head massage down | `0x00800000` | all | `04 02 00 80 00 00` | `E5 FE 16 00 80 00 00 86` |
| Foot massage up | `0x00000400` | all | `04 02 00 00 04 00` | `E5 FE 16 00 00 04 00 02` |
| Foot massage down | `0x01000000` | all | `04 02 01 00 00 00` | `E5 FE 16 01 00 00 00 05` |
| Massage on/off | `0x00000100` | Prodigy 2L, Prodigy 2, Prodigy CE, U Series | `04 02 00 00 01 00` | `E5 FE 16 00 00 01 00 05` |
| Massage on/off | `0x00200000` | LP Control | `04 02 00 20 00 00` | `E5 FE 16 00 20 00 00 E6` |
| Massage wave mode step | `0x10000000` | all | `04 02 10 00 00 00` | `E5 FE 16 10 00 00 00 F6` |
| Under-bed light toggle | `0x00020000` | all | `04 02 00 02 00 00` | `E5 FE 16 00 02 00 00 04` |
| Sleep timer cancel | `0xFF200000` | all | `04 02 FF 20 00 00` | `E5 FE 16 FF 20 00 00 E7` |
| Alarm cancel / stop | `0xFD000000` | U Series | `04 02 FD 00 00 00` | `E5 FE 16 FD 00 00 00 09` |
| Alarm cancel / stop | `0xFD200000` | Prodigy 2L, Prodigy 2, Prodigy CE, LP Control | `04 02 FD 20 00 00` | `E5 FE 16 FD 20 00 00 E9` |
| CU170 stop (DUMMY) | `0x00040000` | Prodigy CE, LP Control | `04 02 00 04 00 00` | `E5 FE 16 00 04 00 00 02` |
| Zero-G | `0x00001000` | LP Control | `04 02 00 00 10 00` | `E5 FE 16 00 00 10 00 F6` |
| Stop massage | `0x00000100` | LP Control | `04 02 00 00 01 00` | `E5 FE 16 00 00 01 00 05` |
| Head massage on/off | `0x00080000` | LP Control | `04 02 00 08 00 00` | `E5 FE 16 00 08 00 00 FE` |
| Foot massage on/off | `0x00100000` | LP Control | `04 02 00 10 00 00` | `E5 FE 16 00 10 00 00 F6` |
| Control mode: press-and-hold | `0x08010000` | Prodigy 2L, Prodigy 2, Prodigy CE | `04 02 08 01 00 00` | `E5 FE 16 08 01 00 00 FD` |
| Control mode: press-and-release | `0x01800000` | Prodigy 2L, Prodigy 2, Prodigy CE | `04 02 01 80 00 00` | `E5 FE 16 01 80 00 00 85` |
| STOP / release | `0x00000000` | all | `04 02 00 00 00 00` | `E5 FE 16 00 00 00 00 06` |

#### SIMMONS keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `0x0000000001` | all | `05 02 00 00 00 01 00` or `E6 FE 16 01 00 00 00 00 04` |
| Head down | `0x0000000002` | all | `05 02 00 00 00 02 00` or `E6 FE 16 02 00 00 00 00 03` |
| Legs up | `0x0000000004` | all | `05 02 00 00 00 04 00` or `E6 FE 16 04 00 00 00 00 01` |
| Legs down | `0x0000000008` | all | `05 02 00 00 00 08 00` or `E6 FE 16 08 00 00 00 00 FD` |
| Flat | `0x0008000000` | all | `05 02 08 00 00 00 00` or `E6 FE 16 00 00 00 08 00 FD` |
| Zero-G | `0x0000001000` | all | `05 02 00 00 10 00 00` or `E6 FE 16 00 10 00 00 00 F5` |
| TV | `0x0000004000` | all | `05 02 00 00 40 00 00` or `E6 FE 16 00 40 00 00 00 C5` |
| Anti-snore / Snore | `0x0000008000` | all | `05 02 00 00 80 00 00` or `E6 FE 16 00 80 00 00 00 85` |
| Custom Mode (memory) | `0x0000010000` | all | `05 02 00 01 00 00 00` or `E6 FE 16 00 00 01 00 00 04` |
| Under-bed light toggle | `0x0000020000` | all | `05 02 00 02 00 00 00` or `E6 FE 16 00 00 02 00 00 03` |
| Inclined Left | `0x0000000010` | all | `05 02 00 00 00 10 00` |
| Inclined Middle | `0x0000001000` | all | `05 02 00 00 10 00 00` |
| Inclined Right | `0x0000000020` | all | `05 02 00 00 00 20 00` |
| STOP / release | `0x00000000` | all | `05 02 00 00 00 00 00` or `E6 FE 16 00 00 00 00 00 05` |

SmartBed and unmatched names send the 40-bit frame, OKIN names the Keeson E6
frame. The inclined keys keep the 40-bit frame on both.

#### SleepEase keys

| Command | Word | Frame |
|---|---|---|
| Index 1 | `0x0000000000` | `05 02 00 00 00 00 00` |
| Index 2 | `0x0000000001` | `05 02 00 00 00 01 00` |
| Index 3 | `0x0000000002` | `05 02 00 00 00 02 00` |
| Index 4 | `0x0000000004` | `05 02 00 00 00 04 00` |
| Index 5 | `0x0000000008` | `05 02 00 00 00 08 00` |
| Index 8 | `0x0000000040` | `05 02 00 00 00 40 00` |
| Index 9 | `0x0000000080` | `05 02 00 00 00 80 00` |
| Index 10 | `0x0000000010` | `05 02 00 00 00 10 00` |
| Index 11 | `0x0000000020` | `05 02 00 00 00 20 00` |
| Index 12 | `0x0040000000` | `05 02 40 00 00 00 00` |
| Index 13 | `0x0080000000` | `05 02 80 00 00 00 00` |
| Index 14 | `0x0000010000` | `05 02 00 01 00 00 00` |
| Index 15 | `0x0000040000` | `05 02 00 04 00 00 00` |
| Index 16 | `0x0000008000` | `05 02 00 00 80 00 00` |
| Index 17 | `0x0000002000` | `05 02 00 00 20 00 00` |
| Index 18 | `0x0000004000` | `05 02 00 00 40 00 00` |
| Index 19 | `0x0000001000` | `05 02 00 00 10 00 00` |
| Index 26 | `0x0008000000` | `05 02 08 00 00 00 00` |
| Index 28 | `0x0000000100` | `05 02 00 00 01 00 00` |
| Index 29 | `0x0000000100` | `05 02 00 00 01 00 00` |
| Index 31 | `0x0000000200` | `05 02 00 00 02 00 00` |
| Index 35 | `0x0000000800` | `05 02 00 00 08 00 00` |
| Index 36 | `0x0000800000` | `05 02 00 80 00 00 00` |
| Index 37 | `0x0000000400` | `05 02 00 00 04 00 00` |
| Index 38 | `0x0010000000` | `05 02 10 00 00 00 00` |
| Index 40 | `0x0010000000` | `05 02 10 00 00 00 00` |
| Index 41 | `0x0004000000` | `05 02 04 00 00 00 00` |
| Index 58 | `0x0000020000` | `05 02 00 02 00 00 00` |

SleepDriver (P1) words by the app's command index; index 1 is STOP. The profile's
other static frames and the XiaoBao (P2) and P3 packets are listed in its section.

#### Sleepy's legacy CB25 keys

| Command | Word | Frame |
|---|---|---|
| Head up | `0x0000000001` | `05 02 00 00 00 01 00` |
| Head down | `0x0000000002` | `05 02 00 00 00 02 00` |
| Foot up | `0x0000000004` | `05 02 00 00 00 04 00` |
| Foot down | `0x0000000008` | `05 02 00 00 00 08 00` |
| Lumbar up | `0x0000000010` | `05 02 00 00 00 10 00` |
| Lumbar down | `0x0000000020` | `05 02 00 00 00 20 00` |
| Neck tilt up | `0x0000000040` | `05 02 00 00 00 40 00` |
| Neck tilt down | `0x0000000080` | `05 02 00 00 00 80 00` |
| STOP / release | `0x0000000000` | `05 02 00 00 00 00 00` |
| Flat | `0x0008000000` | `05 02 08 00 00 00 00` |
| TV | `0x0000004000` | `05 02 00 00 40 00 00` |
| Zero-G | `0x0000001000` | `05 02 00 00 10 00 00` |
| Anti-snore | `0x0000008000` | `05 02 00 00 80 00 00` |
| Lounge | `0x0000002000` | `05 02 00 00 20 00 00` |
| Memory 1 | `0x0000010000` | `05 02 00 01 00 00 00` |
| Memory 2 | `0x0000040000` | `05 02 00 04 00 00 00` |
| Store memory 1 | `0x0008010000` | `05 02 08 01 00 00 00` |
| Store memory 2 | `0x0008040000` | `05 02 08 04 00 00 00` |
| Massage toggle | `0x0000080000` | `05 02 00 08 00 00 00` |
| Massage exit | `0x0002000000` | `05 02 02 00 00 00 00` |
| Head massage up | `0x0000000800` | `05 02 00 00 08 00 00` |
| Head massage down | `0x0000800000` | `05 02 00 80 00 00 00` |
| Foot massage up | `0x0000000400` | `05 02 00 00 04 00 00` |
| Foot massage down | `0x0001000000` | `05 02 01 00 00 00 00` |
| Massage intensity up | `0x0000000C00` | `05 02 00 00 0C 00 00` |
| Massage intensity down | `0x0001800000` | `05 02 01 80 00 00 00` |
| Under-bed light toggle | `0x0002000000000000` | `08 02 00 02 00 00 00 00 00 00` |
| Massage wave 1 | `0x0000000000080000` | `08 02 00 00 00 00 00 08 00 00` |
| Massage wave 2 | `0x0000000000100000` | `08 02 00 00 00 00 00 10 00 00` |
| Massage wave 3 | `0x0000000000200000` | `08 02 00 00 00 00 00 20 00 00` |

#### AdjustableM5X4 keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| `headUp` | `0x0000000001` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 01 00` |
| `headDown` | `0x0000000002` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 02 00` |
| `footUp` | `0x0000000004` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 04 00` |
| `footDown` | `0x0000000008` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 08 00` |
| `unionUp` | `0x0000000005` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 05 00` |
| `unionDown` | `0x000000000A` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 0A 00` |
| STOP / release | `0x0000000000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 00 00 00` |
| `flatPosition` | `0x0008000000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 08 00 00 00 00` |
| TV | `0x0000004000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 40 00 00` |
| Lounge / Reading | `0x0000002000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 20 00 00` |
| `zeroGravity` | `0x0000001000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 10 00 00` |
| `anti` | `0x0000008000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 00 80 00 00` |
| `m1` | `0x0000010000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 01 00 00 00` |
| `saveM1` | `0x0000010000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 00 01 00 00 00` |
| `saveTv` | `0x0080004000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 80 00 40 00 00` |
| `saveLounge` | `0x0080002000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 80 00 20 00 00` |
| `saveZeroGravity` | `0x0080001000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25 | `05 02 80 00 10 00 00` |
| `resetMemory` | `0x0088000000` | all | `05 02 88 00 00 00 00` |
| `massageOnOff` | `0x0000080000` | all | `05 02 00 08 00 00 00` |
| `headStrengthAdd` | `0x0000000800` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 00 00 08 00 00` |
| `headStrengthReduce` | `0x0000800000` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 00 80 00 00 00` |
| `footStrengthAdd` | `0x0000000400` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 00 00 04 00 00` |
| `footStrengthReduce` | `0x0001000000` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 01 00 00 00 00` |
| `waveAdd` | `0x0010000000` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 10 00 00 00 00` |
| `waveReduce` | `0x0004000000` | AdjustableM5X4 BOX3633, AdjustableM5X4 BOX25, AdjustableM5X4 BOX1220 | `05 02 04 00 00 00 00` |
| `underbedLighting` | `0x0000020000` | AdjustableM5X4 BOX3633 | `05 02 00 02 00 00 00` |
| `change2White` | `0x0000020004` | AdjustableM5X4 BOX25 | `05 02 00 02 00 04 00` |
| `turnonUnderbedLighting` | `0x0000020000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX15, AdjustableM5X4 BOX1220 | `05 02 00 02 00 00 00` |
| `turnoffUnderbedLighting` | `0x0000020000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX15, AdjustableM5X4 BOX1220 | `05 02 00 02 00 00 00` |
| `underbedLighting` | `0x0002000000000000` | AdjustableM5X4 none, BOX24, BOX1221, BOX2422, BOX2442, AdjustableM5X4 BOX25 | `08 02 00 02 00 00 00 00 00 00` |
| `turnonUnderbedLighting` | `0x0000000000000040` | AdjustableM5X4 BOX3633 | `08 02 00 00 00 00 00 00 00 40` |
| `turnoffUnderbedLighting` | `0x0000000000000080` | AdjustableM5X4 BOX3633 | `08 02 00 00 00 00 00 00 00 80` |

Keyed by the app's action names. BOX15 and BOX1220 move with their own frames, so
their profiles hold only the shared keys; BOX25_STAR sends StarCode only.

#### eShine keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Wave massage | `0x0010000000` | eShine E3000 / E3100, eShine E5000 | `05 02 10 00 00 00 00` |
| STOP / release | `0x0000000000` | all | `05 02 00 00 00 00 00` |
| TV | `0x0000004000` | eShine E2000, eShine E3000 / E3100, eShine E5000 | `05 02 00 00 40 00 00` |
| Anti-snore / Snore | `0x0000008000` | all | `05 02 00 00 80 00 00` |
| Zero-G | `0x0000001000` | all | `05 02 00 00 10 00 00` |
| Feet down | `0x0000000008` | all | `05 02 00 00 00 08 00` |
| Feet up | `0x0000000004` | all | `05 02 00 00 00 04 00` |
| Head down | `0x0000000002` | all | `05 02 00 00 00 02 00` |
| Head up | `0x0000000001` | all | `05 02 00 00 00 01 00` |
| Pillow down | `0x0000000020` | eShine E5000 | `05 02 00 00 00 20 00` |
| Pillow up | `0x0000000010` | eShine E5000 | `05 02 00 00 00 10 00` |
| Under-bed light toggle | `0x0000020000` | eShine E3000 / E3100, eShine E3101G, eShine E5000 | `05 02 00 02 00 00 00` |
| Flat | `0x0008000000` | all | `05 02 08 00 00 00 00` |
| Reading | `0x0000002000` | eShine E2000, eShine E3000 / E3100, eShine E5000 | `05 02 00 00 20 00 00` |
| Foot massage strength step | `0x0000000400` | eShine E3000 / E3100, eShine E5000 | `05 02 00 00 04 00 00` |
| Head massage strength step | `0x0000000800` | eShine E3000 / E3100, eShine E5000 | `05 02 00 00 08 00 00` |
| Massage timer step | `0x0000000200` | eShine E3000 / E3100, eShine E5000 | `05 02 00 00 02 00 00` |
| Massage off | `0x0002000000` | eShine E3000 / E3100, eShine E5000 | `05 02 02 00 00 00 00` |
| `massage_on` | `0x0000000100` | eShine E3000 / E3100, eShine E5000 | `05 02 00 00 01 00 00` |
| Flat + Zero-G chord | `0x0008001000` | all | `05 02 08 00 10 00 00` |
| Memory 1 | `0x0000010000` | eShine E3101G | `05 02 00 01 00 00 00` |

The app's one key table; each product selector exposes the rows listed for it.

#### Okin CST keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `00000001 00000000` | all | `0C 02 00 00 00 01 00 00 00 00 00 00 00 00` |
| Head down | `00000002 00000000` | all | `0C 02 00 00 00 02 00 00 00 00 00 00 00 00` |
| Foot up | `00000004 00000000` | all | `0C 02 00 00 00 04 00 00 00 00 00 00 00 00` |
| Foot down | `00000008 00000000` | all | `0C 02 00 00 00 08 00 00 00 00 00 00 00 00` |
| Flat | `08000000 00000000` | all | `0C 02 08 00 00 00 00 00 00 00 00 00 00 00` |
| Zero-G | `00001000 00000000` | all | `0C 02 00 00 10 00 00 00 00 00 00 00 00 00` |
| Anti-snore / Snore | `00008000 00000000` | all | `0C 02 00 00 80 00 00 00 00 00 00 00 00 00` |
| Lumbar up | `00000010 00000000` | Rize Aviada, Rize Contempo, Rize MF900, Support | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| Lumbar down | `00000020 00000000` | Rize Aviada, Rize Contempo, Rize MF900, Support | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| Lounge / Reading | `00002000 00000000` | Rize Sanctuary, Rize Resident, Rize Aviada, Rize Bob, Rize Contempo, Rize II Clarity, Rize MF900, Support, Nectar Move | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| Incline | `00004000 00000000` | Rize Resident, Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 40 00 00 00 00 00 00 00 00 00` |
| Memory 1 | `00001000 00000000` | all | `0C 02 00 00 10 00 00 00 00 00 00 00 00 00` |
| Save memory 1 | `08001000 00000000` | all | `0C 02 08 00 10 00 00 00 00 00 00 00 00 00` |
| Memory 2 | `00002000 00000000` | Rize Sanctuary, Rize Bob, Nectar Move | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| Memory 2 | `00004000 00000000` | Rize Resident, Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 40 00 00 00 00 00 00 00 00 00` |
| Save memory 2 | `08002000 00000000` | Rize Sanctuary, Rize Bob, Nectar Move | `0C 02 08 00 20 00 00 00 00 00 00 00 00 00` |
| Save memory 2 | `08004000 00000000` | Rize Resident, Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 08 00 40 00 00 00 00 00 00 00 00 00` |
| Memory 3 | `00002000 00000000` | Rize Resident, Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| Save memory 3 | `08002000 00000000` | Rize Resident, Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 08 00 20 00 00 00 00 00 00 00 00 00` |
| Under-bed light toggle | `00020000 00000000` | Rize Sanctuary, Rize Aviada, Rize Bob, Rize Contempo, Rize II Carefree, Rize II Clarity, Rize MF900, Support, Nectar Move | `0C 02 00 02 00 00 00 00 00 00 00 00 00 00` |
| Light on | `00000000 00000040` | Rize Sanctuary, Rize Aviada, Rize Bob, Rize Contempo, Rize II Carefree, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 00 00 00 00 00 40 00 00 00 00` |
| Light off | `00000000 00000080` | Rize Sanctuary, Rize Aviada, Rize Bob, Rize Contempo, Rize II Carefree, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 00 00 00 00 00 80 00 00 00 00` |
| Massage wave 1 | `00000000 00080000` | Rize Sanctuary, Rize Resident, Rize Aviada, Rize Bob, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 00 00 00 08 00 00 00 00 00 00` |
| Massage wave 2 | `00000000 00100000` | Rize Sanctuary, Rize Resident, Rize Aviada, Rize Bob, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 00 00 00 10 00 00 00 00 00 00` |
| Massage wave 3 | `00000000 00200000` | Rize Sanctuary, Rize Resident, Rize Aviada, Rize Bob, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 00 00 00 00 00 20 00 00 00 00 00 00` |
| Massage off | `02000000 00000000` | Rize Sanctuary, Rize Resident, Rize Aviada, Rize Bob, Rize Contempo, Rize II Clarity, Rize MF900, Support | `0C 02 02 00 00 00 00 00 00 00 00 00 00 00` |
| Head massage up | `00000800 00000000` | Rize Sanctuary, Rize Resident, Rize Bob, Support | `0C 02 00 00 08 00 00 00 00 00 00 00 00 00` |
| Head massage down | `00800000 00000000` | Rize Sanctuary, Rize Resident | `0C 02 00 80 00 00 00 00 00 00 00 00 00 00` |
| Head massage down | `00800000 00800000` | Rize Bob, Support | `0C 02 00 80 00 00 00 80 00 00 00 00 00 00` |
| Foot massage up | `00000400 00000000` | Rize Sanctuary, Rize Resident, Rize Bob, Support | `0C 02 00 00 04 00 00 00 00 00 00 00 00 00` |
| Foot massage down | `00000000 01000000` | Support | `0C 02 00 00 00 00 01 00 00 00 00 00 00 00` |
| Foot massage down | `01000000 00000000` | Rize Sanctuary, Rize Resident | `0C 02 01 00 00 00 00 00 00 00 00 00 00 00` |
| Foot massage down | `01000000 01000000` | Rize Bob | `0C 02 01 00 00 00 01 00 00 00 00 00 00 00` |
| Memory 4 | `00010000 00000000` | Rize Resident | `0C 02 00 01 00 00 00 00 00 00 00 00 00 00` |
| Save memory 4 | `08010000 00000000` | Rize Resident | `0C 02 08 01 00 00 00 00 00 00 00 00 00 00` |
| Massage timer step | `00000200 00000000` | Rize Resident | `0C 02 00 00 02 00 00 00 00 00 00 00 00 00` |
| Massage intensity up | `00000C00 00000000` | Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900, Nectar Move | `0C 02 00 00 0C 00 00 00 00 00 00 00 00 00` |
| Massage intensity down | `01800000 00000000` | Rize Aviada, Rize Contempo, Rize II Clarity, Rize MF900 | `0C 02 01 80 00 00 00 00 00 00 00 00 00 00` |
| Massage toggle | `00000000 00000100` | Rize Sanctuary, Rize Bob | `0C 02 00 00 00 00 00 00 01 00 00 00 00 00` |
| STOP / release | `00000000 00000000` | all | `0C 02 00 00 00 00 00 00 00 00 00 00 00 00` |

The word column shows the primary and secondary fields. Each product lists the
controls it supports; held motors send the OR of their primary words.

#### OKIN Bedding app keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `00000001 00000000` | all | `0C 02 00 00 00 01 00 00 00 00 00 00 00 00` |
| Head down | `00000002 00000000` | all | `0C 02 00 00 00 02 00 00 00 00 00 00 00 00` |
| Foot up | `00000004 00000000` | all | `0C 02 00 00 00 04 00 00 00 00 00 00 00 00` |
| Foot down | `00000008 00000000` | all | `0C 02 00 00 00 08 00 00 00 00 00 00 00 00` |
| `selector_4_up` | `00000010 00000000` | Jordan's Serenity, Jordan's Tranquil | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| `selector_4_down` | `00000020 00000000` | Jordan's Serenity, Jordan's Tranquil | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| `selector_5_up` | `00000010 00000000` | Customatic Z-280 | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| `selector_5_up` | `00000040 00000000` | Jordan's Serenity, Jordan's Tranquil | `0C 02 00 00 00 40 00 00 00 00 00 00 00 00` |
| `selector_5_down` | `00000020 00000000` | Customatic Z-280 | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| `selector_5_down` | `00000080 00000000` | Jordan's Serenity, Jordan's Tranquil | `0C 02 00 00 00 80 00 00 00 00 00 00 00 00` |
| Flat | `08000000 00000000` | all | `0C 02 08 00 00 00 00 00 00 00 00 00 00 00` |
| Zero-G | `00001000 00000000` | all | `0C 02 00 00 10 00 00 00 00 00 00 00 00 00` |
| Memory 1 | `00010000 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 00 01 00 00 00 00 00 00 00 00 00 00` |
| TV | `00004000 00000000` | Jordan's Serenity, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 00 00 40 00 00 00 00 00 00 00 00 00` |
| Memory 2 | `00040000 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-280, Jordan's Restful | `0C 02 00 04 00 00 00 00 00 00 00 00 00 00` |
| `save_zero_g` | `08001000 00000000` | all | `0C 02 08 00 10 00 00 00 00 00 00 00 00 00` |
| Save memory 1 | `08010000 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 08 01 00 00 00 00 00 00 00 00 00 00` |
| `save_tv` | `08004000 00000000` | Jordan's Serenity, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 08 00 40 00 00 00 00 00 00 00 00 00` |
| Save memory 2 | `08040000 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-280, Jordan's Restful | `0C 02 08 04 00 00 00 00 00 00 00 00 00 00` |
| `massage_head_cycle` | `00000800 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-280 | `0C 02 00 00 08 00 00 00 00 00 00 00 00 00` |
| `massage_foot_cycle` | `00000400 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-280 | `0C 02 00 00 04 00 00 00 00 00 00 00 00 00` |
| `massage_mode_cycle` | `10000000 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 10 00 00 00 00 00 00 00 00 00 00 00` |
| `massage_timer_cycle` | `00000200 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 00 00 02 00 00 00 00 00 00 00 00 00` |
| Massage toggle | `00000100 00000000` | Jordan's Serenity, Jordan's Tranquil, Customatic Z-230, Customatic Z-280, Jordan's Restful | `0C 02 00 00 01 00 00 00 00 00 00 00 00 00` |
| Under-bed light toggle | `00020000 00000000` | all | `0C 02 00 02 00 00 00 00 00 00 00 00 00 00` |
| `leisure` | `00002000 00000000` | Jordan's Serenity, Jordan's Restful | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| Anti-snore / Snore | `00008000 00000000` | all | `0C 02 00 00 80 00 00 00 00 00 00 00 00 00` |
| Massage wave 1 | `00000000 00080000` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 00 00 08 00 00 00 00 00 00` |
| Massage wave 2 | `00000000 00100000` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 00 00 10 00 00 00 00 00 00` |
| Massage wave 3 | `00000000 00200000` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 00 00 20 00 00 00 00 00 00` |
| Massage off | `02000000 00000000` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 02 00 00 00 00 00 00 00 00 00 00 00` |
| Light on | `00000000 00000040` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 00 00 00 00 40 00 00 00 00` |
| Light off | `00000000 00000080` | Jordan's Serenity, Jordan's Tranquil, Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 00 00 00 00 80 00 00 00 00` |
| Lounge / Reading | `00002000 00000000` | Jordan's Tranquil, Rize Remedy II | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| `save_lounge` | `08002000 00000000` | Jordan's Tranquil, Rize Remedy II | `0C 02 08 00 20 00 00 00 00 00 00 00 00 00` |
| Lumbar up | `00000010 00000000` | Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| Lumbar down | `00000020 00000000` | Rize Remedy II, Jordan's Restful | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| Massage intensity up | `00000C00 00000000` | Rize Remedy II, Jordan's Restful | `0C 02 00 00 0C 00 00 00 00 00 00 00 00 00` |
| STOP / release | `00000000 00000000` | Rize Remedy II | `0C 02 00 00 00 00 00 00 00 00 00 00 00 00` |
| Incline | `00004000 00000000` | Rize Remedy II | `0C 02 00 00 40 00 00 00 00 00 00 00 00 00` |
| `save_incline` | `08004000 00000000` | Rize Remedy II | `0C 02 08 00 40 00 00 00 00 00 00 00 00 00` |
| Massage intensity down | `01800000 00000000` | Rize Remedy II | `0C 02 01 80 00 00 00 00 00 00 00 00 00 00` |
| `head_foot_up` | `00000005 00000000` | Customatic Z-230 | `0C 02 00 00 00 05 00 00 00 00 00 00 00 00` |
| `head_foot_down` | `0000000A 00000000` | Customatic Z-230 | `0C 02 00 00 00 0A 00 00 00 00 00 00 00 00` |
| `massage_intensity_cycle` | `00000C00 00000000` | Customatic Z-230 | `0C 02 00 00 0C 00 00 00 00 00 00 00 00 00` |

Each app's action table, by the app's action names.

#### Resident Adjustable Base keys

| Command | Word | Frame |
|---|---|---|
| STOP / release | `0x0000000000000000` | `08 02 00 00 00 00 00 00 00 00` |
| Head up | `0x0000000100000000` | `08 02 00 00 00 01 00 00 00 00` |
| Head down | `0x0000000200000000` | `08 02 00 00 00 02 00 00 00 00` |
| Foot up | `0x0000000400000000` | `08 02 00 00 00 04 00 00 00 00` |
| Foot down | `0x0000000800000000` | `08 02 00 00 00 08 00 00 00 00` |
| `head_foot_up` | `0x0000000500000000` | `08 02 00 00 00 05 00 00 00 00` |
| `head_foot_down` | `0x0000000A00000000` | `08 02 00 00 00 0A 00 00 00 00` |
| Flat | `0x0800000000000000` | `08 02 08 00 00 00 00 00 00 00` |
| Zero-G | `0x0000100000000000` | `08 02 00 00 10 00 00 00 00 00` |
| `tv_pc` | `0x0000400000000000` | `08 02 00 00 40 00 00 00 00 00` |
| Lounge / Reading | `0x0000200000000000` | `08 02 00 00 20 00 00 00 00 00` |
| Anti-snore / Snore | `0x0000800000000000` | `08 02 00 00 80 00 00 00 00 00` |
| Memory 1 | `0x0001000000000000` | `08 02 00 01 00 00 00 00 00 00` |
| Memory 2 | `0x0004000000000000` | `08 02 00 04 00 00 00 00 00 00` |
| Under-bed light toggle | `0x0002000000000000` | `08 02 00 02 00 00 00 00 00 00` |
| `massage_switch` | `0x0000010000000000` | `08 02 00 00 01 00 00 00 00 00` |
| Massage off | `0x0200000000000000` | `08 02 02 00 00 00 00 00 00 00` |
| `strength_up` | `0x00000C0000000000` | `08 02 00 00 0C 00 00 00 00 00` |
| `strength_down` | `0x0180000000000000` | `08 02 01 80 00 00 00 00 00 00` |
| Massage timer step | `0x0000020000000000` | `08 02 00 00 02 00 00 00 00 00` |

#### Okin 64-Bit keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| STOP / release | `0x0000000000000000` | all | `08 02 00 00 00 00 00 00 00 00` |
| Head up | `0x0000000100000000` | all | `08 02 00 00 00 01 00 00 00 00` |
| Head down | `0x0000000200000000` | all | `08 02 00 00 00 02 00 00 00 00` |
| Foot up | `0x0000000400000000` | all | `08 02 00 00 00 04 00 00 00 00` |
| Foot down | `0x0000000800000000` | all | `08 02 00 00 00 08 00 00 00 00` |
| Lumbar up | `0x0000001000000000` | all | `08 02 00 00 00 10 00 00 00 00` |
| Lumbar down | `0x0000002000000000` | all | `08 02 00 00 00 20 00 00 00 00` |
| Flat | `0x0800000000000000` | all | `08 02 08 00 00 00 00 00 00 00` |
| Zero-G | `0x0000100000000000` | all | `08 02 00 00 10 00 00 00 00 00` |
| Lounge / Reading | `0x0000200000000000` | all | `08 02 00 00 20 00 00 00 00 00` |
| `tv_pc` | `0x0000400000000000` | all | `08 02 00 00 40 00 00 00 00 00` |
| Anti-snore / Snore | `0x0000800000000000` | all | `08 02 00 00 80 00 00 00 00 00` |
| Memory 1 | `0x0001000000000000` | all | `08 02 00 01 00 00 00 00 00 00` |
| Memory 2 | `0x0004000000000000` | all | `08 02 00 04 00 00 00 00 00 00` |
| `massage_switch` | `0x0000010000000000` | all | `08 02 00 00 01 00 00 00 00 00` |
| `strength_up` | `0x00000C0000000000` | all | `08 02 00 00 0C 00 00 00 00 00` |
| `strength_down` | `0x0180000000000000` | all | `08 02 01 80 00 00 00 00 00 00` |
| `wave_mode` | `0x1000000000000000` | all | `08 02 10 00 00 00 00 00 00 00` |
| Under-bed light toggle | `0x0002000000000000` | all | `08 02 00 02 00 00 00 00 00 00` |
| Light on | `0x0000000000000040` | all | `08 02 00 00 00 00 00 00 00 40` |
| Light off | `0x0000000000000080` | all | `08 02 00 00 00 00 00 00 00 80` |

#### Adjustable bed (Lumbar) keys

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `0x0000000100000000` | all | `08 02 00 00 00 01 00 00 00 00` |
| Head down | `0x0000000200000000` | all | `08 02 00 00 00 02 00 00 00 00` |
| Feet up | `0x0000000400000000` | all | `08 02 00 00 00 04 00 00 00 00` |
| Feet down | `0x0000000800000000` | all | `08 02 00 00 00 08 00 00 00 00` |
| Lumbar up | `0x0000001000000000` | all | `08 02 00 00 00 10 00 00 00 00` |
| Lumbar down | `0x0000002000000000` | all | `08 02 00 00 00 20 00 00 00 00` |
| STOP / release | `0x0000000000000000` | all | `08 02 00 00 00 00 00 00 00 00` |
| Flat | `0x0800000000000000` | all | `08 02 08 00 00 00 00 00 00 00` |
| Anti-snore / Snore | `0x0000800000000000` | all | `08 02 00 00 80 00 00 00 00 00` |
| Lounge / Reading | `0x0000200000000000` | all | `08 02 00 00 20 00 00 00 00 00` |
| Incline | `0x0000400000000000` | all | `08 02 00 00 40 00 00 00 00 00` |
| Zero-G | `0x0000100000000000` | all | `08 02 00 00 10 00 00 00 00 00` |
| `save_anti_snore` | `0x0800800000000000` | all | `08 02 08 00 80 00 00 00 00 00` |
| `save_lounge` | `0x0800200000000000` | all | `08 02 08 00 20 00 00 00 00 00` |
| `save_incline` | `0x0800400000000000` | all | `08 02 08 00 40 00 00 00 00 00` |
| `save_zero_g` | `0x0800100000000000` | all | `08 02 08 00 10 00 00 00 00 00` |
| Under-bed light toggle | `0x0002000000000000` | all | `08 02 00 02 00 00 00 00 00 00` |
| Massage wave 1 | `0x0000000000080000` | all | `08 02 00 00 00 00 00 08 00 00` |
| Massage wave 2 | `0x0000000000100000` | all | `08 02 00 00 00 00 00 10 00 00` |
| Massage wave 3 | `0x0000000000200000` | all | `08 02 00 00 00 00 00 20 00 00` |
| Stop massage | `0x0200000000000000` | all | `08 02 02 00 00 00 00 00 00 00` |
| `massage_up` | `0x00000C0000000000` | all | `08 02 00 00 0C 00 00 00 00 00` |
| `massage_down` | `0x0180000000000000` | all | `08 02 01 80 00 00 00 00 00 00` |
| `massage_on` | `0x0000010000000000` | all | `08 02 00 00 01 00 00 00 00 00` |
| `voice_stop` | `0x0000000000000000` | all | `08 02 00 00 00 00 00 00 00 00` |

The 25_42_02 and 36_33_04a tables share these words; 35_22_01 sends StarCode `5A`
frames, listed in its profile.
<!-- /generated -->

### Responses

| Parser | Profiles | Input |
|---|---|---|
| `parse_short_alarm` | Shuda | Alarm notification, 10+ bytes with prefix `A5 0C`, `A5 0D` or `A5 0E` and the enabled byte at offset 9 |
| `parse_position` | Okimat | Position notification on the position characteristic, 7+ bytes: head raw at bytes 3-4 and foot raw at bytes 5-6, little-endian |
| `parse_status` | Leggett Okin | Status notification: the app's LED mask (operations 6, 7, 8, 9 and 11) and signed status byte |
| `parse_receipt` | Prodigy CE | 20-byte CU170 status frame: `09 0B`, two identical big-endian status dwords, ten trailing bytes |

eShine parses its own `A5 0B 0E` and `A5 0C 0E` replies; see its
[Notifications](#eshine).

Okimat angles are `raw / max_raw × max_angle`, clamped:

| Motor | Max raw value | Max angle |
|---|---|---|
| Head/back | 16000 | 60° |
| Foot/legs | 12000 | 45° |

### STOP and release behavior

- Okimat and DewertOkin release a held key with one STOP frame. Okimat sends it
  only when no other motor is still held, so other held motors keep moving.
- Customatic sends one fresh STOP 100 ms after the last motor write; memory-page
  holds end without one.
- Leggett Okin ends every held key with four zero frames (the app's
  `MaxZeroCount = 3` loop). There is no distinct stop opcode. Recalls send no
  terminator at all.
- The RF ECO BT stair lift has no STOP: release ends the refresh.
- CST products and the OKIN Bedding apps release with two STOPs, 100 and 200 ms
  after the release.
- Sleepy's legacy CB25 releases with one STOP; a preset STOP commits the
  recall. SIMMONS sends two STOPs 100 and 400 ms after
  every release. SleepEase P1 sends its index 1 STOP after every hold. eShine
  sends one STOP 200 ms after the last held write.
- Shuda releases its held keys with one zero-word STOP on the same connection.
- Every cleanup runs with a fresh cancel event, so a stop request cannot
  suppress it.
- STOP only lets a key go, so a position the box runs by itself runs on. A pressed
  Stop, also a single cover's, ends it as
  [Scheduling and cancellation](../COMMAND_LIFECYCLE.md#stop) describes. The key
  goes out only while a preset may run:

| App | A pressed Stop sends | Read in |
|---|---|---|
| CST products, Serenity, Tranquil, Restful, JobsAI, Customatic Z-Series, Rize Remedy II | Head up, then STOP 200 and 300 ms after it | The apps' spoken "stop": `headUp()`, then `delayStop(100)` in `FunctionActivity`, whose `motorStop()` waits another 100 ms before each STOP. Nothing reaches that code in Rize Resident and Z-Series, and Nectar Move has none: they follow their sibling apps |
| Independence | The same, for 120 seconds | The same |
| Sleeptone | Back up, then STOP 200 ms later | The app's spoken "stop" |
| Superior sleep, Rize Home | Head up and Head down together, then STOP | The apps' spoken "stop", `05 02 00 00 00 03 00` |
| eShine | Head up, then STOP 200 ms later | The app has neither a STOP button nor an interrupt; an owner saw STOP do nothing ([discussion #1011](https://github.com/kristofferR/ha-adjustable-bed/discussions/1011)) |
| MattressPoint, Morpheus Bed, Sleeptime | Back up, then STOP | The apps have neither a STOP button nor an interrupt, and send STOP right after every position key themselves |
| Calma, Easy Rest, except CB37 and Elevate | Head up, then STOP | The apps' library has an interrupt, but nothing in the apps sends it |

  On CB37, STOP is a command of its own that ends a motor started by one key, so Stop
  sends no key there.

The [hold and release timing](#hold-and-release-timing) table has the counts
and intervals.

### Vectors

`tests/okin_nframe_vectors.py` lists each profile's frozen frames: app profiles
take every N-frame literal from their app (SIMMONS also its Keeson
E6 frames, SleepEase its pinned P1 vectors), and the Okimat, DewertOkin, RF ECO
BT, Sleepy's legacy CB25 and AdjustableM5X4 routes take the frames
the pre-v5 controllers sent, including the RF-Gateway envelopes. `tests/test_okin_nframe_vectors.py` checks that every
literal round-trips through the codec and that every fixed frame a profile can
send is frozen. eShine's requests, clock and alarm frames are frozen in
`SETTING_FRAMES`, and the AdjustaMattress P3/P4 vectors in
`tests/fixtures/adjustamattress/commands.json` round-trip through the same
builders.

## Profiles

### Okimat

**Status:** Tested

#### Setup

- Bed type `okin_uuid` selects this profile.
- Choose **No app: Okimat or OKIN handset code (requires pairing)**, then the handset's remote
  code (see [Home Assistant setup](#home-assistant-setup)). The code is
  printed on the back of the handset. If an exact code is not offered, use a
  captured code only when its button layout and keycodes have been verified for
  that handset.
- **Requires BLE pairing before use.**
- When the connected device is a DewertOkin RF-Gateway, the same handset table
  is sent in the [RF-Gateway envelope](#framing-and-checksum). When it is a DOT
  box, the entry moves to [FurniMove](furnimove.md#dot-receivers).

**Detection.** Okimat is the fallback for the Okin service UUID. Some receiver
modules only advertise a local name such as `OKIN-Receiver` or `OKIN - Receiver`
until paired; those are shown as a pairing-required Okin-family protocol
selection, because the receiver name and the shared service UUID do not identify
the packet format. Priority:

1. Device name contains "nectar" → [Nectar](okin-5a.md#nectar)
2. Device name contains "leggett", "l&p", or "adjustable base" → [Leggett & Platt](leggett-platt.md)
3. Device name contains "okimat", "okin rf", or "okin ble" → Okimat/Okin UUID
4. Connected GATT has the Okin service plus CSS → OKIN Smart Remote /
   [RF ECO BT](#rf-eco-bt-stair-lift) when no stronger signal exists. Nordic DFU
   is only a CST hint and never selects Okin CST, which stays an explicit choice
   ([#555](https://github.com/kristofferR/ha-adjustable-bed/issues/555)). Device
   Information model `MEGAMAT MBZ` identifies the confirmed staircase, while an
   `OKIMAT` model identifies a full bed. The generic model `RF eco BT` is also
   used by full beds, so an explicitly selected valid handset code preserves the
   Okin UUID profile. With ambiguous shared GATT signals and nothing else that
   identifies the model, an already configured CST or RF ECO BT profile is preserved. A CST
   entry on an `OKIMAT` drive gets a [repair](furnimove.md#repairing-existing-configurations)
   instead of a silent switch.
5. Device name is `OKIN-Receiver` / `OKIN - Receiver` → prompt for an Okin-family protocol
6. Fallback → Okimat (with warning)

If your bed is misidentified, choose its app or remote through **Reconfigure**.

#### Controls

The integration ships 210 handset codes covering the captured DewertOkin RF
handset range (RFS-ELLIPSE, RF-TOPLINE, RF-LITELINE, RF-FLASHLINE, RF-FREE-ELEC,
RF-TOUCH, RF-TOUCHLINE, RF-STYLE, RF-ECO and their memory and massage
variants). The app accepts manually entered IDs, but its backend has no endpoint
that enumerates every valid ID, so this table is a snapshot rather than a
provably complete catalog.

- Only motors the handset drives get covers. Head controls drive a dedicated
  head/tilt motor when the handset has one and stay a back synonym on 2-motor
  handsets; feet falls back to legs the same way. The configured motor count
  still caps how many axes are shown.
- Motors held together send the sum of their words in one frame. This is
  integration behavior carried over from
  [smartbed-mqtt #66](https://github.com/richardhopton/smartbed-mqtt/pull/66),
  not from an app: no app was analyzed for the Okimat route (its test vectors are
  the pre-v5 controller's frames), and FurniMove shows
  only a single held key's refresh, with no combined held keys.
  FurniMove's two-axis movement is its explicit
  [`furnimove_move_simultaneously`](furnimove.md) action.
- Flat, memory recall, zero-gravity and anti-snore stream their key, then STOP.
  Anti-snore sends the handset's quiet-sleep key. On the two FurniMove handsets
  that name it Snore (86432, 93055) it sends that key like a motor key instead:
  the configured number of presses at the configured interval, then one STOP.
- FurniMove handsets' **Reset in** and **Reset out** keys are buttons, off by
  default, sent the same way: the configured presses, then one STOP. The RF ECO
  BT stair lift does not get them. FurniMove's extra-function rows (Hi, Lo,
  TiltDown) stay out, as on the FurniMove route.
- Memory save sends the handset's single save key; the handset decides the slot.
- The light toggle appears only for handsets with a light key and sends one
  press per button press: repeating it flashes the light and can end in "off".
- Sync both sides (split bases) and child lock stream their key like any held
  key, then STOP.
- Massage keys are single presses. Handsets with a wave key step modes with it;
  handsets with only discrete program keys cycle through them.

##### Okimat handset keys

<!-- generated:okin-nframe-okimat -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

210 selectable handset codes. Each row counts the codes that define the key and
lists every command word they use for it.

| Key | Codes | Command words |
|---|---|---|
| Back up / down | 203 | `0x00000001`, `0x00000002`, `0x00000004`, `0x00000008` |
| Legs up / down | 199 | `0x00000004`, `0x00000008`, `0x00000010`, `0x00000020` |
| Head (tilt) up / down | 59 | `0x00000001`, `0x00000002`, `0x00000010`, `0x00000020` |
| Feet up / down | 38 | `0x00000020`, `0x00000040`, `0x00000080` |
| Flat | 206 | `0x0000000A`, `0x0000002A`, `0x000000AA`, `0x10000000`, `0x100000AA` |
| Memory 1-4 | 99 | `0x00001000`, `0x00002000`, `0x00003000`, `0x00004000`, `0x00008000` |
| Memory save | 99 | `0x00010000` |
| Under-bed light | 172 | `0x00020000` |
| Sync both sides | 69 | `0x00000100` |
| Child lock | 53 | `0x08000000` |
| Zero-gravity | 8 | `0x00004000` |
| Massage | 13 | per handset |

Handset memory-save holds: 10 × 200 ms, 25 × 200 ms, 40 × 200 ms. Other handsets
use the profile's default memory save.

Flat words per handset:

| Flat word | Codes |
|---|---|
| `0x0000000A` | 86432, 93055 |
| `0x0000002A` | 93329 |
| `0x000000AA` | 82417, 82418, 93332, 94428, 94429, 94430, 94495, 94500 |
| `0x10000000` | 65433, 84762, 85281, 89441, 89448, 89746, 89803, 90392, 90882, 90928, 91334, 91616, 91751, 92063, 92129, 92428, 92471, 94238, 94239, 94369, 96312, 96313, 96314, 96315, 97134, 97135 |
| `0x100000AA` | 62211, 62612, 63293, 63338, 63365, 65418, 65567, 68036, 71852, 71853, 73591, 73593, 74130, 74131, 75225, 75267, 75268, 76208, 76688, 76691, 77008, 77010, 77011, 77560, 77561, 77839, 77991, 77994, 77995, 77996, 78031, 78033, 78080, 78081, 78102, 78103, 78105, 78109, 78110, 78111, 78237, 78238, 78281, 78283, 78375, 78378, 78379, 78381, 78386, 78737, 78773, 78785, 78791, 78847, 78854, 78860, 80027, 80035, 80036, 80354, 80355, 80358, 80360, 80593, 80595, 80597, 80599, 80601, 80602, 80603, 80604, 80608, 80616, 80673, 80674, 80675, 80676, 80683, 80685, 80714, 80716, 80903, 81183, 81185, 81186, 81187, 81191, 81192, 81193, 81194, 81196, 81197, 81202, 81204, 81205, 81611, 81613, 81619, 81620, 82292, 82295, 82620, 82634, 82635, 82755, 82757, 82760, 82764, 82767, 82770, 82785, 82786, 82790, 82794, 82795, 82796, 82797, 82799, 83060, 83126, 83219, 83358, 83462, 83489, 83603, 84148, 84149, 84150, 84151, 84173, 84562, 84563, 84564, 84582, 84931, 84963, 85057, 85058, 85124, 85126, 88875, 88877, 89137, 89138, 89139, 89476, 89837, 90269, 90354, 90658, 90675, 90678, 90679, 90916, 90918, 91050, 91244, 91246, 91914, 92113, 92461, 92535, 92591, 93025, 93300, 93305, 93306, 93339, 94186 |

Memory slots per handset (the highest slot each code defines):

| Memory slots | Codes |
|---|---|
| 1 | 76691, 78379, 78381, 80601, 80603, 80604 |
| 2 | 78847, 78854, 78860, 80027, 80903, 82292, 82418, 83060, 85058, 86432, 89545, 89746, 90199, 90354, 90882, 90916, 90928, 91246, 91334, 92129, 92428, 92471, 92591, 93055, 93306, 93332, 93339, 94186, 94238, 94430, 94500, 97134, 97135 |
| 3 | 78773, 78785, 78791, 80035, 80036, 82295, 83126, 83219, 84173, 89837, 90918, 91050, 91914 |
| 4 | 62211, 62612, 63365, 65418, 65433, 65567, 76208, 77839, 77991, 77994, 77995, 77996, 78080, 78081, 78102, 78103, 78105, 78109, 78110, 78111, 78737, 81185, 81187, 81191, 81192, 81193, 81196, 81197, 81202, 81204, 81205, 85057, 85281, 89441, 89448, 89476, 90269, 90658, 90675, 90678, 90679, 92113, 93300, 93329, 94369, 94428, 94429 |
<!-- /generated -->

**Flat is a per-code property**: two codes in the same model family can use
different Flat words, so each code stores its own values instead of sharing a
family profile. This corrected several Flat values earlier releases had wrong
(for example 82620, 83489, 91246, 92591, 93306). Handset 93332's head-down and
feet-down keys share one word, `0x00000020`, as in the
[smartbed-mqtt reference](https://github.com/richardhopton/smartbed-mqtt); the
handset maps that word to both motors.

**Source of truth.** The handset table is generated from the DewertOkin
FurniMove handset backend (`GET /mobile-data/button/{code}`), which returns
authoritative 32-bit keycodes and timing per code. For codes the backend no
longer serves, keycodes are inherited from a live code with the identical
`handsetlist.csv` capability signature when one exists (`csv-inherit:<code>`).
When no live sibling exists they are rebuilt from the universal and modal
keycode maps according to the CSV flags (`csv-reconstruct`); these entries have
lower assurance, and Flat may be approximate. `beds/okin_uuid/remotes.py` tags
each entry `backend`, `csv-inherit:<code>` or `csv-reconstruct`;
`tools/okin_remotes/` regenerates it.

The 123 codes that also appear in the pinned [FurniMove](furnimove.md) production
catalog take their keycodes and memory-save timing from that catalog; they
matched the backend capture byte for byte. Okin UUID remains their bed type in
new setups, because it adds the mandatory bond and position feedback that the
FurniMove app profile lacks.

> [!NOTE]
> Six codes that share the handset backend use a different transport and frame
> ("DOT PROTOCOL" / RF1058 / RF34 / RF6707: 90167, 91983, 93558, 97450, 97544,
> 98035). If one is printed on your remote, answer **FurniMove / OKIN Smart
> Remote app** in the [Okin question](#home-assistant-setup) and pick that code;
> see [DOT receivers](furnimove.md#dot-receivers).

#### Timing

See the [hold and release](#hold-and-release-timing) and
[one-shot](#one-shot-timing) tables. FurniMove 2.2.0 repeats a held key every
100 ms after each successful write while the touchscreen button is held, then
sends the zero/standby keycode. It does not use the backend UBL `duration` or
`frequency` fields to schedule writes; a light tap starts one press sequence.

#### Notifications

Some receivers report positions on the position characteristic (service
`0000ffe0-0000-1000-8000-00805f9b34fb`); it is not part of every controller's
GATT layout, and a receiver without it gets no angle sensors. See
[Responses](#responses). FurniMove 2.2.0 exposes no alternate
position path for receivers without it: its `62741625...` parser reports only
under-bed light, sync and child-lock state, and it ignores notifications on
`90311725...`. The app parses no angle or motor position from either channel.

#### Evidence

The handset tables are based on FurniMove 2.2.0.

### DewertOkin

**Status:** Not yet tested

#### Setup

- Bed type `okin_handle` selects this profile.
- **Detection:** device name contains `dewertokin`, `dewert`, `a h beard`, or
  `hankook`, not a service UUID.
- Address type: random.
- Earlier notes described these writes as handle-based, but the numeric handle
  is not stable, so the profile writes to the Okin write characteristic UUID.
- **RF-Gateway:** devices whose Device Information reports manufacturer
  `DewertOkin GmbH`, model `Bluetooth RF-Gateway`, can expose the normal Okin
  service plus an RF-Gateway settings service
  `92111420-72ab-4564-62ef-2a881286a6b0` with device-name characteristic
  `92111422-72ab-4564-62ef-2a881286a6b0`. FurniMove 2.0.1 uses that
  characteristic's presence to detect a gateway and writes it only to rename the
  gateway; every command still goes to the Okin write characteristic, in the
  [RF-Gateway envelope](#framing-and-checksum). The integration selects the
  envelope when the BLE model is `Bluetooth RF-Gateway` or when that
  service and characteristic pair is present. The same applies to Okimat entries.

#### Controls

Head and feet motors (back and legs are synonyms), Flat, Zero-G, TV, Quiet
Sleep, memory 1 and 2 (no programming), wave, head and foot massage toggles,
massage off and the light toggle. See the [DewertOkin table](#dewertokin-keys). The
light is a toggle: on and off each send it.

#### Timing

Motors and presets stream their key, then STOP; light and massage keys are one
write. See the [timing tables](#hold-and-release-timing). FurniMove repeats held
keys every 100 ms (`Thread.sleep(100L)`) and sends an explicit stop after motor
release.

#### Evidence

DewertOkin sends the pre-v5 controller's frames.

#### DewertOkin brands

Brands using DewertOkin/ORE actuators, from 79 analyzed apps:

- **Rize family:** Rize (Home, II, II Carefree, II Clarity, Contemporary, Bob,
  Sanctuary, Aviada, MF900), Resident Adjustable Base
- **Simmons:** SIMMONS (US), Simmons Korea (시몬스). Beds controlled with the
  `com.okin.simmons` app use the explicit [SIMMONS app profile](#simmons).
- **Customatic:** [Independence (Customatic Demo)](#independence-customatic-demo) uses its own CST profile. Clarity, Remedy and Jerome's C use the
  [Customatic app profiles](#customatic-family)
- **Mattress brands:** Mattress Firm (except Sleepy's Elite, see
  [Sleepy's Elite](sleepys.md)), Nectar Motion, Glory Furniture, Tranquil Sleep,
  Luxe, Ultra
- **ORE/Glideaway family:** Glideaway Motion (current app:
  [explicit MOTION 400/450/500/600 profile](keeson.md#glideaway-motion)), Symphony
  Sleep, Movita, Dynasty Bases (current app:
  [MaxCoil Una / Dynasty Bases / Bedsense Bases profile](keeson.md#ore-comfort-bed-profiles)),
  Better Living, LevaSleep, American Star, Avanti Bases (current app: explicit
  [Avanti Bases profile](keeson.md#ore-comfort-bed-profiles), `avanti_bases`), Comfort
  Furniture, Hestia Motion, Maxcoil Una (current app:
  [MaxCoil Una / Dynasty Bases / Bedsense Bases profile](keeson.md#ore-comfort-bed-profiles)),
  Power's Bedding, Ultramatic Smart Bed
- **Asian markets:** Jobs 賈伯斯 (Taiwan), Koizumi (Japan), Minamoto Bed (Japan),
  M line, Berun, Alya, Nerum, IST
- **Other brands:** Simon Li (see the
  [Keeson app profiles](keeson.md#simon-li-heal-every-night-and-okin-seating-profiles),
  which also cover Heal Every Night and OKIN-Seating), Cherish Smart, Support
  挺你, Apex, Doublesleep, OkinSmartComfort, OrmatekTechnoSmart, INNOVA (SFM)
  (current app: [INNOVA profile](keeson.md#innova-profile)), RÖWA, Flexsteel
  Pulse, A H Beard, Hankook Gallery, beds with the DewertOkin HE150 controller

The 79 apps use one of these protocols:

| Protocol | Apps | Service UUID | Guide |
|---|---|---|---|
| FFE5/Keeson | 31 | `0000ffe5-...` | [Keeson](keeson.md) |
| OKIN UUID | 19 | `62741523-...` | this guide |
| FFE0/Solace | 19 | `0000ffe0-...` | [Solace](ff_frame.md#solace-name-routes) |
| Nordic UART | 5 | `6e400001-...` | [Mattress Firm 900](okin-5a.md#mattress-firm-900--iflex) |
| FFF0/WiLinke | 2 | `0000fff0-...` | [Leggett & Platt](leggett-platt.md) |

| App | Package ID | Protocol |
|---|---|---|
| MFRM Sleepy's Elite | `com.okin.bedding.sleepy` | Multi-protocol |
| Resident | `com.okin.resident.release` | 64-bit N-frame, [Resident Adjustable Base](#resident-adjustable-base) |
| Rize II | `com.okin.bedding.rizeii` | OKIN UUID |
| Simmons | `com.okin.simmons` | Flutter; own frames, see [SIMMONS app](#simmons) |
| Glideaway | `com.ore.bedding.glideawaymontion` | E6 FE 16 on FFE5/FFE9, [explicit Motion app profile](keeson.md#glideaway-motion) |
| Symphony | `com.ore.bedding.symphony` | FFE5 + Nordic |
| INNOVA/SFM | `com.ore.sfm` | FFE9/FFE4, little-endian E5 FE 16; see the [INNOVA profile](keeson.md#innova-profile) |
| OkinSmartComfort | `com.okin.okinsmartcomfort` | OKIN UUID + Nordic |

### RF ECO BT stair lift

**App:** [OKIN Smart Remote / FurniMove](https://play.google.com/store/apps/details?id=com.okin.okinsmartcomfort) 2.2.0 (19), `com.okin.okinsmartcomfort`

**Status:** Tested (on a reporter's hardware)

Reported in [#344](https://github.com/kristofferR/ha-adjustable-bed/issues/344).

> [!WARNING]
> This controls a moving staircase, not a bed. It exposes one cover entity named
> `Stair` for a moving staircase actuator. Automations should only run where
> motion is safe, visible and supervised.

The [ELDA-BTH product page](https://elda-treppen.de/produkt/bth/) describes the
system as a semi-automatic loft stair with a quiet maintenance-free spindle
motor, gas spring support, switch and/or radio remote control, and electrical
emergency lowering.

#### Setup

Use manual setup, select the **FurniMove / OKIN Smart Remote app, Okimat, Lucid, DOT and RF ECO BT remotes · Okin** row and answer **No app: single-actuator
staircase, RF ECO BT (requires pairing)** (bed type `okin_rf_eco_bt`). Detection: none from
advertisements.

- Choose it only for a single moving actuator. RF ECO BT is also the receiver
  for adjustable beds; for a bed controlled by the FurniMove app choose
  **[FurniMove / OKIN Smart Remote](furnimove.md)** and its exact handset ID, and
  for another app that app's profile.
- Legacy RF ECO BT entries receive an offline layout repair, including entries
  with a configured count of one. Explicit staircase confirmation prevents the
  repair from returning while preserving the existing Stair entity.
- The integration requests a Bluetooth bond, as it does for Okimat beds.

**Device identification.** The reported device advertises as `OKIN-050226` with
no service UUIDs, so it cannot be detected safely from advertisements.
Diagnostics can identify it after connecting from the Okin service and write
characteristic plus CSS service `90311623-25fa-3346-12ef-3cfb7a2556ac` and CSS
write characteristic `90311625-25fa-3346-12ef-3cfb7a2556ac`. Nordic DFU service
`00001530-1212-efde-1523-785feabcd123` on the same device may mean this profile
or a full bed using [Okin CST](#okin-cst); it is not a safe discriminator, and
an already configured RF ECO BT or CST profile is preserved when these signals
disagree with it. Full OKIMAT beds and RF ECO BT bed receivers expose the same
GATT signature, so it cannot choose a topology alone:

| Model | Device |
|---|---|
| `MEGAMAT MBZ` | The single-actuator ELDA staircase from #344 |
| `OKIMAT 4 IPS/M` | The multi-motor Lattoflex bed from [#406](https://github.com/kristofferR/ha-adjustable-bed/issues/406) |
| `RF eco BT` | A two-motor bed receiver using RF-TOPLINE handset `82620`, also reported in #344 |

- The exact `MEGAMAT MBZ` model remains the stronger staircase signal.
- For other shared-GATT receivers, explicitly selecting a valid handset code
  under the Okin UUID profile counts for more than the generic receiver
  identity and keeps the multi-motor controller active.
- Generic `OKIN-*` devices remain ambiguous because several unrelated OKIN
  protocols use that naming pattern.

#### Controls

Open and close send the M2 out and in keys from the
[RF ECO BT table](#rf-eco-bt-keys); stop ends the held refresh. No presets, memory,
lights, massage or position feedback. The generic zero frame is not a valid
staircase STOP: the reporter found it switched a light on, while ending the
refresh stopped motion, so the integration never sends it here.

#### Timing

The direction refresh uses the app's interval with the configured, bounded
pulse count (see the [timing table](#hold-and-release-timing)). Cancellation
always clears the held motor state.

**Connection.** Home Assistant keeps this profile's BLE connection open,
whatever the **Bluetooth connection** setting.

- In the reporter's [4.1.1 test](https://github.com/kristofferR/ha-adjustable-bed/issues/344#issuecomment-6036101893),
  the normal 40-second idle disconnect left the receiver advertising but unable
  to reconnect, with GATT timeouts. Retaining the connection worked reliably,
  including after a Home Assistant restart.
- The FurniMove profile applies the same policy when the receiver reports the
  `RF eco BT` model and a connect to it has timed out or aborted, after a bed
  receiver showed the same reconnect failures
  ([#633](https://github.com/kristofferR/ha-adjustable-bed/issues/633)). Other
  profiles are unchanged.
- Keeping the link open occupies a Bluetooth connection slot and may prevent a
  companion app from connecting.
- After an unexpected drop, Home Assistant schedules one automatic reconnect
  using the normal bounded retry budget. Recovery sends no
  movement command. If it fails, the next command or **Connect** action can try
  again; no background retry loop runs.
- Manual Disconnect remains available and cancels both scheduled and in-progress
  automatic recovery.
- The receiver may still need a power cycle if GATT timeouts recur; keeping the
  link open is a tested workaround, not an explanation of those timeouts.

#### Evidence

FurniMove 2.2.0 (`com.okin.okinsmartcomfort`) proves the shipped
offline two-axis fallback table's M2 keys and the six-byte frame; the M2
staircase mapping comes from #344. If M2 is not the right channel for another
installation, mapping it needs that owner's OKIN Smart Remote ID or QR contents;
do not add M3, reversed, DOT or RF-Gateway variants to this profile without a new
app or hardware report.

### Customatic family

**Status:** Not yet tested

The three apps share one frame, transport and timing; each is its own bed type.
The Clarity and Remedy packages publish their apps as **Rize Clarity** and
**Rize Remedy**, and setup's row names them too.

| Profile | Package | Motors | Memory page | Light |
|---|---|---|---|---|
| Clarity | `com.okin.bedding.customaticclarity` | Back, legs | Yes | Toggle |
| Jerome's | `com.okin.bedding.customaticjeromes` | Back, legs | No | None |
| Remedy | `com.okin.bedding.customaticremedy` | Back, legs, lumbar | Yes | Toggle |

#### Setup

Choose the **Clarity (Rize Clarity), Jerome's C, Remedy (Rize Remedy) and Z-Series apps · Customatic** row
(or the brand list's **Customatic: Clarity (Rize Clarity), Jerome's C, Remedy (Rize
Remedy) and Z-Series apps** row), then the app supplied with the bed: Clarity,
Jerome's C, Remedy, or Z-Series with its model. Detection: none. For an existing
bed, use the entry's **Reconfigure**; a change first checks the new app's
command characteristic, and **Configure** no longer changes the app.

- The apps scan for the case-sensitive name prefixes `OKIN` and `iFlex_Bed`,
  which identify candidates, not the app. They share their service, command
  characteristic and names, and Device Information strings do not select
  capabilities either, so the profile is a manual choice.
- Each package hard-codes its app layout; product selectors the app never uses create
  no extra variants.
- Clarity and Remedy can reconnect to a saved address. Jerome's app never
  reconnects that way; selecting a physical bed slot directly still works.
- **Write mode:** the apps leave the Android write type unchanged, so the
  runtime value is unknown. HA validates the exact command service and
  characteristic, and writes with response when it advertises `write`, otherwise
  without response when it advertises only `write-without-response`. This is an
  implementation choice, not a claim about the app or every physical bed.
- No notification subscription, position read, massage, pairing or
  authentication, custom settings write, firmware update or MTU negotiation.

#### Home Assistant setup

| Answer | Profile |
|---|---|
| Clarity app (Rize Clarity): back and legs, memory page and light | [Clarity](#customatic-clarity) |
| Jerome's C app: back and legs, no memory page or light | [Jerome's](#customatic-jeromes) |
| Remedy app (Rize Remedy): back, legs and lumbar, memory page and light | [Remedy](#customatic-remedy) |
| Z-Series app with the Z-230 model | [Z-Series](#customatic-z-series), that model's page |
| Z-Series app with the Z-280 model | [Z-Series](#customatic-z-series), that model's page |

The Jordan's row asks which app you use: [Serenity](#jordans-serenity),
[Tranquil](#jordans-tranquil) or [Restful](#jordans-restful). An app's own row in the app question, such as
Tranquil, is not asked again. For an existing bed, open the entry's three-dot menu and **Reconfigure** (see [Changing the app or layout](../CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed)); **Keep the detected or saved controls** leaves the entry as it is. A change first checks the link for the new app's exact GATT roles, then a review lists the added and removed controls before **Apply this change** saves it. **Configure** keeps routine settings; the app and model change only through **Reconfigure**. The Customatic apps check their one command
characteristic; Z-Series, Serenity, Tranquil and Restful check their command and
notification characteristics.

#### Controls

See the [Customatic table](#customatic-keys).

- **Motors:** back and legs, plus lumbar on Remedy. Motors held together OR their
  bits, so `back_up+legs_up` sends `04 02 00 00 00 05`.
- **Flat:** see each profile.
- **Memory page** (Clarity and Remedy): five independently held controls, Flat,
  ZG, ANTI, Program and Incline. HA keeps their literal names instead of giving
  ZG or ANTI a physical meaning, and they are not numbered memory slots. The
  **ZG**, **ANTI**, **Incline**, **Program**, **Save ZG** (Program + ZG), **Save
  Incline** (Program + Incline) and **Reset** (Flat + Program) buttons hold their
  mask for the app's confirmation threshold (see the
  [one-shot timing](#one-shot-timing) note); it is not a hardware
  acknowledgement or proof of storage. Flat + ZG and Flat + ANTI remain literal
  combinations; the app's unused `resetMemory()` helper does not make Flat + ZG
  a reset.
- **Light** (Clarity and Remedy): one toggle frame, no release. Its state and
  brightness are unknown; HA exposes no inferred state or discrete on/off.
- **Device Information** (service `0000180a-0000-1000-8000-00805f9b34fb`),
  read in this order: manufacturer `2a29`, hardware revision `2a27`, software
  revision `2a28`, firmware revision `2a26`, model `2a24`. The app schedules them
  at 0/120/240/360/480 ms after connecting and retries the whole batch from its
  information screen if a cached field is null. HA reads all five at connection
  discovery and offers **Refresh Device Information** for a whole-batch retry,
  serialized with at least 120 ms spacing and a two-second bound per read.
  Missing characteristics or failed reads keep cached values and never block
  controls. Values decode UTF-8 with replacement, like Java; empty strings are
  values, not missing fields. The sensors are `customatic_manufacturer`,
  `customatic_hardware_revision`, `customatic_software_revision`,
  `customatic_firmware_revision` and `customatic_model`; diagnostics include them.
  No field selects frames, the app or capabilities, and none needs a
  notification channel or angle sensing.

#### Timing

See the [timing tables](#hold-and-release-timing). After a Flat tap, Stop
presses Back up twice at the apps' 120 ms interval, then sends the zero mask.
This applies for up to 45 seconds, until a direction key is sent. The held
memory page ends its refresh when released. An ordinary movement releases
with the zero mask.

- Cleanup runs after cancellation and outside the requested movement deadline.
  HA's duration is an elapsed-time ceiling for the refresh, so no extra refresh
  follows the deadline.
- The configured pulse count applies to ordinary cover actions; the interval
  stays the app's.
- Each motor has its own scheduler resource. A Stop from any axis still
  pre-empts a move on another axis at once (that move sends its own release,
  then the zero mask), because a Stop never waits behind another motor's
  command. Two-address paired children keep separate physical-side resources.
- Each app ORs held motors into one mask and clears only a released motor's
  bit (#516). `timed_move` calls on different motors, renewable or not, run
  together: each 120 ms frame is the OR of every moving motor's key, for
  example `04 02 00 00 00 05` for back and legs up. When one motor ends, the
  next frame drops its bit at once and the others keep moving; the zero write
  follows 100 ms after the last motor ends. A motor's own Stop ends only that
  motor, while Stop all ends them all. HA uses one 120 ms lane instead of the
  app's duplicate phase-offset chains.
- Each app streams a held mask until release, so `timed_move` and
  `hold_control` accept a renewable hold lease
  ([Renewable holds](../SERVICES.md#renewable-holds)). The mask refreshes at
  120 ms until the lease runs out or a Stop arrives, then the normal release
  follows.

#### Services

**Move motors together:** `adjustable_bed.customatic_move_simultaneously` takes
an `actions` mapping of `back`, `legs` and, for Remedy, `lumbar` to `up` or
`down`, plus a duration in seconds.

- Different motors may run in opposite directions: all eight safe states for two
  motors and all 26 for three.
- Axes are ordered back, legs, lumbar, with equivalent held-control strings such
  as `back_up+legs_down+lumbar_up`.
- Opposite directions on one motor are rejected before any write.

**Hold memory controls:** `adjustable_bed.customatic_hold_memory` takes any
nonempty subset of `flat`, `zg`, `anti`, `program` and `incline` in `actions`;
all 31 subsets OR their bits. The duration accepts 0.1-60 seconds in whole
milliseconds.

```yaml
action: adjustable_bed.customatic_hold_memory
data:
  device_id: YOUR_BED_DEVICE_ID
  actions: [program, zg]
  duration: 2.7
```

- Duplicate or unknown controls, empty selections and mixed motor and memory
  selections are rejected before writing.
- HA starts the selected composite mask immediately on one refresh lane. It does
  not replay Android touch-down sequences or their phase-dependent first tick,
  which keeps the app's masks while giving the action a deterministic
  duration.

**Paired beds:** Jerome's app can send the same frame to two selected beds. Use
an explicit two-address HA pair or target both devices. These profiles have no
frame-side selector and no single-address logical pair. HA supplies connection
checks, command serialization, cancellation and reconnects instead of the app's
constant-true connection check.

#### Evidence

Based on the Customatic Clarity, Jerome's and Remedy apps. Movement labels,
save and reset effects, light behavior and write-property compatibility still
need testing by owners.

### Customatic Clarity

**App:** [Customatic Clarity](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticclarity) 1.0.1, `com.okin.bedding.customaticclarity`

**Status:** Not yet tested

Behaves as the [Customatic family](#customatic-family), except as below.

#### Controls

Flat sends the Flat word once.

### Customatic Jerome's

**App:** [Customatic Jerome's](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticjeromes) 1.0.1, `com.okin.bedding.customaticjeromes`

**Status:** Not yet tested

Behaves as the [Customatic family](#customatic-family), except as below.

#### Controls

- No memory page, no light and no lumbar.
- Flat (the fresh screen) sends its alternate Flat word three times in a row,
  with no interval or release.
- Its restored fragment has a separate generic Flat: the
  **Restored Flat** button sends the restored word once. That persisted route
  does not justify switching every Flat to it.

### Customatic Remedy

**App:** [Customatic Remedy](https://play.google.com/store/apps/details?id=com.okin.bedding.customaticremedy) 1.0.1, `com.okin.bedding.customaticremedy`

**Status:** Not yet tested

Behaves as the [Customatic family](#customatic-family), except as below.

#### Controls

Adds the lumbar motor. Flat sends the Flat word once.

### Leggett Okin family

**Status:** Partly tested (Prodigy CE / CU170; the other app profiles need testing)

Prodigy CE / CU170 was tested in [#368](https://github.com/kristofferR/ha-adjustable-bed/issues/368).

#### Setup

- Bed type `leggett_okin` (see
  [Leggett & Platt](leggett-platt.md)). **Detection:** device names containing
  "leggett", "l&p" or "lp bed" tell these beds from Okimat and Nectar beds on the
  same service UUID.
- Choose the bed's app in the [L&P question](leggett-platt.md#home-assistant-setup);
  each app selects its own profile. The default remains **Prodigy CE (Prodigy 4) app: back, feet, pillow and lumbar**,
  preserving existing configurations, and an existing entry changes it through
  **Reconfigure**. Device names
  and shared service UUIDs do not tell the physical actuator layout.
- App profile and wire revision are independent. The app picks the frame once
  per connection: the plain frame (revision 1) when the revision selector
  characteristic exists under the service, the
  [envelope](#framing-and-checksum) (revision 0) when it does not. The
  integration applies the same check after service discovery, records the
  revision in diagnostics, and refuses to guess when service discovery is
  unavailable.
- Configure each side before combining two separately addressed beds; shared
  paired options keep each side's app profile. Separate the combined bed temporarily to change it.
- **Pairing** is required. Neither app calls `createBond`, but the write
  characteristic needs an encrypted link, so Android bonds reactively on the
  resulting ATT error 5. An authentication failure while connecting clears the
  cached bond marker and allows automatic pairing retries; a verified retry
  suppresses the pairing repair. Failed, inconclusive or cancelled recovery still
  raises it, and command-time authentication errors stay visible.
- **Write mode:** CU170 hardware testing measured a 217-218 ms motion watchdog,
  so the integration writes without response and measures the interval from the
  start of each write. Awaiting a confirmed write and then sleeping adds the BLE
  round trip to every gap, which repeatedly crossed the watchdog over a WiFi
  Bluetooth proxy and made the motor stop and restart. The pairing and write
  policies come from hardware testing, not from APK calls.
- **WiFi proxies:** unconfirmed writes cannot hide packet loss on a proxy's
  WiFi. Every frame crosses that hop as a TCP packet, so one lost packet holds
  back all later frames until TCP resends it, usually past the watchdog. Long
  held moves then stop and restart
  ([#916](https://github.com/kristofferR/ha-adjustable-bed/issues/916)). A
  faster cadence does not help, because queued frames still wait for the lost
  one, so the stream keeps the app's 100 ms interval. A frame loop running next
  to the bed showed no late frames on similar or weaker radio links. Use an
  Ethernet proxy or a Bluetooth adapter on the Home Assistant host when the
  proxy's WiFi is weak.
- BLE only: Classic RFCOMM paths in Prodigy 2 and U Series are outside this
  integration's transports.

#### Controls

See the [Leggett Okin table](#leggett-okin-keys). Held keys combine into one frame.

> [!WARNING]
> **Do not trust the `FBP_KEYCODE_*` constant names in decompiled output.**
> Several are wrong for this hardware: `0x00800000` is declared
> `LIGHT_INTENSITY_DOWN`, but the shipped massage screen binds it to head massage
> **down**. The layout binding and the write boundary are the authority; both
> independent analyses of Prodigy CE reached this separately.

- **Flat** is a held button, not a recall.
- **Memories and Snore** are held buttons as well on Prodigy 2, 2L and U Series, unless
  the base is set to "one touch". Their manual: "Press and hold to adjust base to the
  programmed position." Home Assistant holds the key for 30 seconds, which works in both
  modes. Prodigy CE's CU170 box goes there by itself after a short recall.
- **Stop** ends a held key. In "one touch" mode the base goes on by itself, and "any
  other button" stops it, so for 45 seconds after a position Stop taps Head up first.
  Prodigy CE has a Stop key of its own.
- **Memory store** (`0x00010000`) arms the box to overwrite a slot and must never
  appear in the recall ladder. Earlier releases used a ladder shifted one step up
  (`0x2000`…`0x10000`), so every memory button recalled its neighbour and
  "Memory 4" streamed the store-arm key for 30 seconds, which could reprogram a
  slot with whatever position the bed was in.
- **Massage** power is a toggle with no discrete off, so there is no massage-off
  button; the wave key is the mode-step button. There is no massage timer:
  `0x00000200` is an app constant (`FBP_KEYCODE_M5_IN`, a fifth actuator
  channel) never bound to a control or written.
- **Light and massage** keys are held keys: a tap leaves one command interval
  before the release burst. Previously the first zero could follow the press
  immediately, making the light toggle too short to register. The precise
  minimum hardware debounce is not known.

**Hold control:** `adjustable_bed.hold_control` exposes bounded holds for flat,
Snore, the memories (`memory_1` and so on), lighting and massage; U Series also
permits SET.
The released `hold_control` name still works with the same list. The
movement services cover motor holds.

#### Timing

See the [timing tables](#hold-and-release-timing).

| Command family | Lifecycle |
|---|---|
| Held keys (motors, flat, light, massage) | Stream while held; on release exactly four zero frames, then silence |
| Recalls (memory slots, Snore) | A fixed burst with no terminator: the box drives the move to completion itself, and a release could cancel it |
| Flat | No app-defined duration: the integration streams it for the Flat hold at the bed's repeat interval, never faster than the profile's interval, then releases |
| Control mode | The settings dialog's attempts, then one zero frame |

- A recall interrupted by cancellation or a write failure ends with the zero
  release.
- LP Control uses a 200 ms cadence where Prodigy CE uses 100 ms; the
  integration uses the accepted Prodigy/U Series cadence and the recorded CU170
  policy.
- Every app streams a held key until release, so `timed_move` and
  `hold_control` accept a renewable hold lease
  ([Renewable holds](../SERVICES.md#renewable-holds)). The key refreshes at
  100 ms until the lease runs out or a Stop arrives, then the four zero frames
  follow. On Prodigy CE's CU170 box, motion stops 217 to 218 ms after the last
  frame (measured in #368 and #516), so a lost link cannot leave a motor running.
- Prodigy CE and U Series combine held keys (#516). `timed_move` calls on
  different motors, renewable or not, run together: each 100 ms frame carries
  the OR of every moving motor's key. When one motor ends, the next frame drops
  its key and the others keep moving; the four zero frames follow only when the
  last motor ends. A motor's own Stop ends only that motor, while Stop all ends
  them all. Prodigy 2 and 2L keep one motor at a time: their reports do not
  prove that one key can be released while another stays held.

#### Notifications

The status characteristic acknowledges accepted writes and also reports
physical-remote actions. The app reconstructs an LED/status mask (see
[Responses](#responses)) but only gives meaning to sleep timer (`0x8000`) and
alarm (`0x4000`). No parsed value influences a later command. There is **no
position, angle, percentage or motor-state feedback**.

The integration retains raw LED-mask and signed-status sensors and reads the
standard Device Information strings for diagnostics. U Series applies its app's
low-byte suppression to the indicators while keeping the raw mask.

#### Services

`adjustable_bed.leggett_sleep_timer` and `adjustable_bed.set_alarm`
start or cancel native timers. The services validate the profile's actions and
ranges before writing; see their action descriptions for fields.

| Command | Profiles | Word | Range |
|---|---|---|---|
| Sleep timer | Prodigy | Plain frame `04 02 FF <favorite - 1> <minutes, 16-bit big-endian>` under either revision | Favorite 1-4, 1-1439 minutes |
| Sleep timer | U Series | `0xFF000000` with the action bits and minutes OR'd in; follows the selected revision | Flat `0x00100000`, memory 1 `0x00000000`, memory 2 `0x00010000`, memory 3 `0x00020000`; 15-90 minutes in 15-minute steps |
| Sleep timer | LP Control | Plain frame `04 02 FF <position> <minutes, 16-bit big-endian>` | Flat `10` (preset 0), memory 1 `00` (preset 1), memory 2 `01` (preset 2); 1-1439 minutes |
| Sleep cancel | All | `0xFF200000` | |
| Alarm | Prodigy, U Series | `0xFD000000` + minutes | 1-1440 minutes |
| Alarm | LP Control | `0xFD200000` + minutes | 1-1440 minutes |
| Alarm cancel / stop | Prodigy, LP Control | `0xFD200000` | |
| Alarm cancel / stop | U Series | `0xFD000000` | |

- All three Prodigy apps disable 00:00 in their sleep picker; their zero-to-1440
  branch is not a selectable duration. U Series' third sleep memory is distinct
  from a direct recall button.
- Timer commands, including the Prodigy plain sleep frame, use the recall burst.
  A successful timer has no zero tail; an interrupted one ends with the release.

#### Evidence

Based on the Prodigy 2L, Prodigy 2, Prodigy CE and U Series apps, plus the CU170
stop on Prodigy CE.

### LP Control

**App:** [LP Control](https://play.google.com/store/apps/details?id=com.leggett.android.universal) 2.13.0 (53723), `com.leggett.android.universal`

**Status:** Not yet tested

Behaves as the [Leggett Okin family](#leggett-okin-family) with Prodigy CE's
receiver timing, except as below. LP Control's other receivers are in
[Leggett & Platt](leggett-platt.md).

#### Setup

Answer **LP Control app with an LP BED receiver** in the
[L&P question](leggett-platt.md#home-assistant-setup). It saves the `lp_control`
app profile with every motor the app's setup can choose: head, feet, pillow and
lumbar.

#### Controls

- **Zero-G** recalls memory 1 (`0x00001000`), and Anti-Snore memory 3, as the
  app's tiles do. Memories 1 to 4 can all be saved.
- **Stop massage** sends a dedicated key. **Massage**, **Head massage** and **Foot massage** have separate toggle keys.
  **Head massage**, **Foot massage** and **Stop massage** send one write per tap, as in the app.
- The sleep timer runs Flat, memory 1 or memory 2, and the alarm uses the
  `FD20` prefix; see [Services](#services).

#### Timing

See [One-shot timing](#one-shot-timing) for Flat, memory recall and the
confirmed memory-save sequence. Alarms and timers send one command. Revision 1
uses the six-byte frame, and revision 0 uses the gateway envelope for keys and
alarms. Setting a sleep timer always uses the six-byte frame. Held actuator
motion keeps the CU170 receiver's refresh and release sequence in
[Hold and release timing](#hold-and-release-timing).

#### Evidence

Based on LP Control 2.13.0, with Prodigy CE's CU170 measurements for timing.

### Prodigy 2L

**App:** [Prodigy 2L](https://play.google.com/store/apps/details?id=com.leggett.prodigy2L) 1.2 (15), `com.leggett.prodigy2L`

**Status:** Not yet tested

Behaves as the [Leggett Okin family](#leggett-okin-family), except as below.

#### Controls

Head, feet and lumbar. Four favorites: Favorite 1, Favorite 2, the fixed Snore
entry (wire slot 3, which has no save and no separate Zero-G action) and
Favorite 3. Programming holds the store key, switches directly to the slot, then
sends the ordinary release (see the [one-shot timing](#one-shot-timing) note).
The app's reset and slot assignment are consecutive calls in one callback, so the
integration inserts no zero gap between the stages. The shipped user guide
agrees: "Touch Save… the massage motors will buzz once. Within 5 seconds, touch
the Favorite Position being edited."

**Control mode:** press-and-hold and press-and-release buttons rather than a
select, because no notification reports the active mode. On boxes with the
optional Smart Remote settings service, notification setup also sends the
settings initialization write.

### Prodigy 2

**App:** [Prodigy 2](https://play.google.com/store/apps/details?id=com.leggett.prodigy2) 2.2.0 (44), `com.leggett.prodigy2`

**Status:** Not yet tested

Behaves as [Prodigy 2L](#prodigy-2l), except that the third motor is the pillow
instead of lumbar.

### Prodigy CE (Prodigy 4)

**App:** [Prodigy CE / Prodigy 4](https://play.google.com/store/apps/details?id=com.leggett.prodigy4) 1.2.0 (18), `com.leggett.prodigy4`

**Status:** Partly tested (movement, Flat, presets and the light on two CU170 controllers; recall of saved favorites needs testing)

Tested in [#368](https://github.com/kristofferR/ha-adjustable-bed/issues/368).

Behaves as [Prodigy 2L](#prodigy-2l), with head, feet, pillow and lumbar, except
as below.

#### Controls

- **Stop all** first sends the reporter's hardware-tested DUMMY key (CU170 stop
  in the table), then the ordinary release. It interrupts a latched preset or
  preset-save sequence, which zero alone does not, uses the selected revision
  (`E5 FE 16 00 04 00 00 02` / `04 02 00 04 00 00`) and ignores the cancelled
  movement's cancel event. Ordinary end-of-hold cleanup still sends only zero.
  This comes from the
  [September hardware report](https://github.com/kristofferR/ha-adjustable-bed/issues/368#issuecomment-5747783066),
  not an app command.
- **Control mode:** #368 reports that SET+FLAT (press-and-hold) factory-resets the
  CU170 and wipes its presets, so HA removes the press-and-hold button and refuses
  the command even from an old entity. Use the physical remote's procedure.
  Press-and-release stays available.
- Successful recalls keep the app's burst; explicit interruption needs the DUMMY
  key, while cancellation or a write failure uses the zero cleanup.

#### Notifications

The [CU170 hardware report](https://github.com/kristofferR/ha-adjustable-bed/issues/368#issuecomment-5481326088)
gives the physical meaning absent from the app.

- A 20-byte status frame on the status characteristic (see
  [Responses](#responses)) carries the CU170 status mask. The first trailing byte
  reads `01` while massage wave mode runs and `FF` in every other frame observed
  (owner captures and debug log, 2026-07 to 2026-10). Frames of another length or
  with mismatched dwords are ignored.

| CU170 status mask | Meaning |
|---|---|
| `0x00020000` | Under-bed light on |
| `0x00400000` | Alarm armed |
| `0x00800000` | Sleep timer armed |

- A toggle's receipt holds the **old** light state; a separate spontaneous
  notification holds the **new** state, including physical-remote changes. Every
  valid notification is processed, not one receipt per write.
- Alarm and sleep indicators use these masks once a CU170 frame is recognized,
  instead of the app's labels, and settings notifications cannot overwrite them.
  CU170 frames have no signed-status field.

**Light entity:** on and off toggle only when the known state differs, then wait
up to three seconds for confirmation; a missing confirmation leaves the light
unknown and reports an error without retrying. State is not restored across Home
Assistant sessions and clears on disconnect. After subscribing, startup sends the
app's four idle zero frames, which request live status without toggling the
light (the September report confirms a key write refreshes status); without a
valid reply the state stays unknown. On or off with an unknown state sends those
idle frames again and waits up to two seconds for the reply. The redundant **Toggle light** button is
removed; `light.toggle` stays available, as does the physical remote.

**Remaining hardware observations:**

- The reporter measured one light pulse when memory storage arms and three when a
  preset is saved; those pulses also change the real light state.
- Programming keeps the app's bounded arm-then-slot sequence. An
  acknowledgement-driven version needs paired raw traces of both initial light
  states, and must never combine SET with FLAT. The store path sends each key
  separately.
- The CU170 can be set for latched or hold-required presets. Recalls use the
  app's burst, which moves a latched box all the way. On a hold-required box, use
  `adjustable_bed.hold_control` with `memory_1` to `memory_4` or `snore` and a
  duration of up to 60 seconds. Flat keeps its bounded hold.
- Worth a capture if you have the equipment: which revision real units use,
  whether recall truly ends without a terminator, whether changing control mode
  resets editable favorites on all firmware, and whether the tap interval
  registers reliably on local adapters and wireless proxies.

### U Series

**App:** [U / Ultra Series](https://play.google.com/store/apps/details?id=com.leggett.useries) 2.1 (16), `com.leggett.useries`

**Status:** Not yet tested

Behaves as the [Leggett Okin family](#leggett-okin-family), except as below.

#### Controls

- Head, feet and pillow.
- Two held memory keys, a held Snore control and a held SET key, all through
  `adjustable_bed.hold_control` with an explicit duration. There are no one-shot
  Memory 1, Memory 2 or Snore buttons, no four direct favorites and no composite
  favorite programming.
- No control-mode settings and no settings-channel initialization.
- Its alarm-stop key differs from the Prodigy profiles; see
  [Services](#services-1).

### Minamoto Bed

**App:** Minamoto Bed 1.1.4 (build 40), `com.okin.minamotobed.release`

**Status:** Not yet tested

#### Setup

Select **Minamoto Bed app (name starts with OKIN)** or **Minamoto Bed app (name starts with SmartBed)** in the
app picker. The app lowercases the Android Bluetooth platform name and
matches the prefix from the first character. A leading space prevents a match.
It scans for `smartbed` and uses P2 for those receivers. The saved-device
connection can reach names starting with `okin`, which use P1.
Home Assistant uses the route you choose because these names and services
also occur on other beds. Use **Reconfigure** to change routes.

Both routes accept Nordic UART or the FFE5/FFE9 write and FFE0/FFE4 notification
roles. P1 sends Keeson E6 frames with response. P2 sends 40-bit Okin N-frames
without response. The write characteristic must advertise the selected write
mode, and the receive characteristic must support notifications or indications.
The discovered GATT roles and the selected route are independent.

#### Controls

Tap the head and feet controls for one directional press. The motion and
flat, zero gravity, TV and anti-snore presets also accept a hold.
**Memory 1** and **Memory 2** send the app's recall presses. Use their Save
buttons to hold the corresponding key for five seconds and then release it.

<!-- generated:minamoto-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | P1 | P2 |
|---|---|---|
| Stop | `E6 FE 16 00 00 00 00 00 05` | `05 02 00 00 00 00 00` |
| Head up | `E6 FE 16 01 00 00 00 00 04` | `05 02 00 00 00 01 00` |
| Head down | `E6 FE 16 02 00 00 00 00 03` | `05 02 00 00 00 02 00` |
| Foot up | `E6 FE 16 04 00 00 00 00 01` | `05 02 00 00 00 04 00` |
| Foot down | `E6 FE 16 08 00 00 00 00 FD` | `05 02 00 00 00 08 00` |
| Flat | `E6 FE 16 00 00 00 08 00 FD` | `05 02 08 00 00 00 00` |
| Tv | `E6 FE 16 00 40 00 00 00 C5` | `05 02 00 00 40 00 00` |
| Anti snore | `E6 FE 16 00 80 00 00 00 85` | `05 02 00 00 80 00 00` |
| Zero g | `E6 FE 16 00 10 00 00 00 F5` | `05 02 00 00 10 00 00` |
| Memory 1 | `E6 FE 16 00 00 01 00 00 04` | `05 02 00 01 00 00 00` |
| Memory 2 | `E6 FE 16 00 00 04 00 00 01` | `05 02 00 00 20 00 00` |

| Route | Clock example (2026-12-01 07:45:58 local) | Alarm list query |
|---|---|---|
| P1 | `E7 80 01 7E 0B 01 07 2D 3A 9F` | `E1 80 03 9B` |
| P2 | `07 04 1A 0C 01 02 07 2D 3A` | `00 C0`, `00 D0` |

| Alarm example | P1 with the other slot empty | P2 |
|---|---|---|
| Set slot 1, Monday at 08:10, Memory 1 | `ED 80 03 08 0A 82 11 00 00 00 00 00 00 00 00 EA` | `07 05 82 05 08 0A 00 01 01` |
| Set slot 2, Saturday at 22:37, Memory 2 | `ED 80 03 00 00 00 00 16 25 C0 13 00 00 00 00 81` | `07 06 C0 06 16 25 00 01 01` |
| Disable slot 1 | `ED 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8F` | `07 05 00 00 00 00 00 00 00` |
| Disable slot 2 | `ED 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8F` | `07 06 00 00 00 00 00 00 00` |

| Timing | Delay |
|---|---|
| Held position refresh | 300 ms |
| Memory save hold | 5 s |
| STOP after release | +100 ms, +400 ms |
| P2 alarm query gap | 300 ms |
| Requery after an alarm write | 300 ms |
<!-- /generated -->

#### Timing

Held controls repeat the press at the interval in the table. Release schedules
two STOP attempts on the original Bluetooth connection. An explicit Stop
within 45 seconds of recall sends two Head up writes 300 ms apart before
that release. An idle Stop uses the usual schedule. Travel-time calibration
and the `timed_move` action are unavailable.

#### Notifications

Diagnostics preserve recent notification bytes and the latest qualifying
alarm reply for each slot within the current Bluetooth session. P1
`ED 80 03` replies supply both slots and require 11 bytes to read their fields.
P2 `A5 0C 0E` and `A5 0D 0E` replies supply slots 1 and 2 respectively.
Byte 2 must be `0E` and at least 10 bytes must be available to read the
fields. A 20-byte value with `FE 16` at offsets 1–2 and its continuation
remain raw diagnostics. The default Bluetooth connection mode is Idle,
which keeps the session open briefly for replies.

#### Services

Enable the diagnostic **Refresh alarms** button to request alarm data. P1
sends one query. P2 sends two queries at the interval in the table.
Use [`sync_clock`](../SERVICES.md#sync_clock) to set the bed's clock to Home
Assistant's local time before scheduling alarms.

On either route, use [`set_alarm`](../SERVICES.md#set_alarm) to set or update
slot 1 or 2. Supply a time, `wake_action: memory_1` or
`memory_2`, and `confirm_custom_position: true` to confirm the saved bed
position. Choose weekdays for a repeating schedule or leave them blank for
the next occurrence of the time. An enabled sibling slot cannot use the same time or saved position,
even on different days. To turn a slot off, send `enabled: false` and its slot
number. Use **Enable saved alarm 1** or **Enable saved alarm 2** to turn a
schedule Home Assistant remembers back on.

Target one physical receiver per alarm change. Its BlueZ device name or
complete local name from the connected scanner must begin with `OKIN` for P1
or `SmartBed` for P2.
The receiver must expose one unambiguous pair of the write and receive roles
listed under Setup.

Setting a schedule requires replies for both slots. P1 rewrites both slots in
one command and preserves the untouched slot's settings. P2 can turn an alarm
off and confirm changes with the selected slot's reply. Replies
carry no transaction ID. If replies from earlier queries could be confused
with a new one, reconnect to the bed before changing that slot. An
interruption after the write leaves the change unconfirmed. Use **Refresh
alarms** to check the state before retrying.

Alarm execution and retention have yet to be verified on hardware.

#### Evidence

Based on Minamoto Bed 1.1.4. The
[alarm vectors](../../tests/fixtures/minamoto/alarm-vectors.json) pin its slot
frames and reply layout.

### SIMMONS

**App:** [SIMMONS](https://play.google.com/store/apps/details?id=com.okin.simmons) 1.12.9 (code 99), `com.okin.simmons`

**Status:** Not yet tested

#### Setup

##### Known models

- Beds controlled with the SIMMONS app (Android package `com.okin.simmons`), regular and inclined bed types
- OKIN- and SmartBed-named receivers; these names are shared with other apps
- Other `Simmons*` beds without this app follow [DewertOkin](okin-nframe.md#dewertokin)

##### Protocol Details

| Role | Service | Characteristic |
|---|---|---|
| Write | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |
| Write | `0000ffe5-0000-1000-8000-00805f9b34fb` | `0000ffe9-0000-1000-8000-00805f9b34fb` |
| Notify | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe4-0000-1000-8000-00805f9b34fb` |

**Format:** Two packet formats (OKIN and SmartBed) sharing one 32-bit control mask

- Services are matched in discovery order and the last match of each role wins,
  independent of the packet format.
- A connection without both a write and a notify role fails, as the app
  disconnects.
- Notifications stay subscribed with angle sensing off.

###### Packet Format

| Format | Frame | Checksum |
|--------|-------|----------|
| OKIN | `E6 FE 16` + mask little-endian + `00` + checksum | (255 − sum of the preceding bytes) & 255 |
| SmartBed | `05 02` + mask big-endian + `00` | None |

###### Write Mode

- OKIN-format frames are written with response (Android's default write type).
- SmartBed-format frames are written without response.

##### Detection / Setup

Select **SIMMONS app** manually. OKIN and SmartBed Bluetooth names and the
Nordic UART or FFE5 services are shared with other apps, so they never select
this profile. Existing entries keep their bed type until you change it.

###### Configuration

The protocol variant carries two independent choices from the app:

| Variant | Bed type | Packet format |
|---|---|---|
| `auto` (default) | Regular | From the Bluetooth name |
| `simmons_okin` / `simmons_smartbed` | Regular | Fixed |
| `simmons_inclined` | Inclined | From the Bluetooth name |
| `simmons_inclined_okin` / `simmons_inclined_smartbed` | Inclined | Fixed |

Name rule:

- The rule is the app's, which reads Android's device (GAP) name; HA sees the
  advertised name or BlueZ alias instead.
- HA keeps the raw Bluetooth name from setup and from later real (non-address)
  observations, never the entry's display name. An address-like live name
  (BlueZ uses the address when a bed sends no name) falls back to that stored
  raw name.
- The lowercased name is checked for a `smartbed` prefix, then an `okin` prefix,
  with no trimming. Any other name, including a missing one, uses the SmartBed
  format, as the app does for a reconnect to a saved bed whose name matches
  neither prefix.
- Use a fixed variant if Home Assistant sees a different name than the phone.
- In a two-address pair the variant belongs to each physical bed, so the
  combined options form refuses variant changes: separate the beds, set each bed, then
  combine them again.

Bed type and motors:

- The app offers the inclined bed type only in its Japanese language setting;
  the profile offers it regardless of language.
- Motor count is fixed at two (back, legs).
- Position feedback, massage and pairing do not exist in the app.

##### Home Assistant setup

Choose **SIMMONS app** manually. OKIN and SmartBed names and the shared Bluetooth services do not identify this app. The protocol variant selects the app's bed type (regular or inclined) and, optionally, the packet format. `auto` keeps a regular bed and applies the app's name rule: a name starting with `smartbed` or any unmatched name uses SmartBed frames, a name starting with `okin` uses OKIN frames. Motor count is fixed at two and the 300 ms refresh is fixed. The variant belongs to each physical bed: split a two-address pair before changing it.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ (fixed at two motors: back, legs) |
| Position Feedback | ❌ (does not exist in the app) |
| Memory Presets | ✅ (Custom Mode recall; **Save Custom Mode** by a 5.5 s hold) |
| Presets | ✅ Flat; Zero gravity, TV/PC and Anti-snore on a regular bed |
| Inclined controls | ✅ **Bed tilt** and **Rest** on an inclined bed |
| Massage | ❌ (does not exist in the app) |
| Under-bed Light | ✅ |
| Alarms and clock | ✅ (two alarm slots, clock sync) |
| Pairing | ❌ (does not exist in the app) |

##### Commands

The 32-bit control mask is shared by both formats.

###### Motor Control

| Control | Mask | OKIN frame | SmartBed frame |
|---|---|---|---|
| Back up | `0x1` | `E6 FE 16 01 00 00 00 00 04` | `05 02 00 00 00 01 00` |
| Back down | `0x2` | `E6 FE 16 02 00 00 00 00 03` | `05 02 00 00 00 02 00` |
| Legs up | `0x4` | `E6 FE 16 04 00 00 00 00 01` | `05 02 00 00 00 04 00` |
| Legs down | `0x8` | `E6 FE 16 08 00 00 00 00 FD` | `05 02 00 00 00 08 00` |
| STOP | `0` | `E6 FE 16 00 00 00 00 00 05` | `05 02 00 00 00 00 00` |

###### Presets

| Control | Mask | OKIN frame | SmartBed frame |
|---|---|---|---|
| Flat | `0x08000000` | `E6 FE 16 00 00 00 08 00 FD` | `05 02 08 00 00 00 00` |
| Zero gravity (regular) | `0x1000` | `E6 FE 16 00 10 00 00 00 F5` | `05 02 00 00 10 00 00` |
| TV/PC (regular) | `0x4000` | `E6 FE 16 00 40 00 00 00 C5` | `05 02 00 00 40 00 00` |
| Anti-snore (regular) | `0x8000` | `E6 FE 16 00 80 00 00 00 85` | `05 02 00 00 80 00 00` |

###### Memory

| Control | Mask | OKIN frame | SmartBed frame |
|---|---|---|---|
| Custom Mode memory | `0x10000` | `E6 FE 16 00 00 01 00 00 04` | `05 02 00 01 00 00 00` |

There is no separate save frame; **Save Custom Mode** holds the recall frame
(see [Command Timing](#simmons-command-timing)).

###### Lights

| Control | Mask | OKIN frame | SmartBed frame |
|---|---|---|---|
| Under-bed light | `0x20000` | `E6 FE 16 00 00 02 00 00 03` | `05 02 00 02 00 00 00` |

###### Inclined controls

| Control | Mask | OKIN frame | SmartBed frame |
|---|---|---|---|
| Bed tilt up / Rest / Bed tilt down | `0x10` / `0x1000` / `0x20` | SmartBed frame, written with response | `05 02 00 00 00 10 00` / `05 02 00 00 10 00 00` / `05 02 00 00 00 20 00` |

The inclined controls always send the SmartBed frame, even with the OKIN format
selected; the profile reproduces this. The app's Up and Down (アップ, ダウン) tilt the
whole bed with the head end up, and its bed type is called back, legs and diagonal
lift. They are the **Bed tilt** cover, and buttons for a short tap. The third button
is **Rest** (レスト), a position; its mask equals zero gravity.

#### Timing

##### SIMMONS command timing

| Operation | Behavior |
|-----------|----------|
| Every held control | Repeats every 300 ms |
| Release | Two STOP frames, at +100 ms and +400 ms |
| Covers | Configured pulse count at the fixed 300 ms interval |
| Preset, Custom Mode recall, light and inclined buttons | App taps: the button-down frame once, no 300 ms refresh, then the two release STOPs |
| **Save Custom Mode** | Holds the recall frame for 5.5 s |
| Longer holds | Use `hold_control` |

- On release the app schedules two STOP frames, at +100 ms and +400 ms. HA sends
  both from one release origin with fresh cancellation events, even if the
  movement was cancelled or a write failed.
- Every release is global, so all axes share one command resource.
- For 45 seconds after recall, a pressed Stop sends two Head up writes 300 ms
  apart, then the ordinary release.
- App taps have no 300 ms refresh because the press is already released. The app
  enforces no minimum preset hold. Whether a tap completes a preset on the bed,
  or the bed needs a hold, is unverified.
- **Save Custom Mode** timing: the app's help says to hold M for 5 seconds and
  its "Custom Mode has been set" notice appears at 5.5 s. There is no separate
  save frame, and whether the bed stores the position is unverified.
- The app's own races (a new press replacing a pending STOP, repeat revival, no
  STOP on page dispose or disconnect) are not reproduced: HA serializes commands
  and always finishes the release.

#### Services

##### Alarms and clock

During connection setup, after notifications start and before any command runs,
HA writes the local clock and repeats the alarm page's queries at 0, 300 and
600 ms, so even a quick-disconnect session gets them. If that clock write fails,
`set_alarm` writes the clock first, because the alarm fires on the bed's
clock. The **Set bed clock** action (`adjustable_bed.sync_clock`) and the
**Refresh Alarms** button repeat these.

###### Alarm frames

| | OKIN | SmartBed |
|---|---|---|
| Clock | `E7 80 01`, year−1900, month−1, day, hour, minute, second, checksum | `07 04`, year−2000, month, day, ISO weekday (Mon 1…Sun 7), hour, minute, second |
| Query | `E1 80 03 9B` (both alarms) | `00 C0`, then `00 D0` 300 ms later |
| Program | `ED 80 03` + slot 1 and slot 2 records (hour, minute, weekday, type) + `00 00 00 00` + checksum | `07 05` (slot 1) or `07 06` (slot 2), weekday, type, hour, minute, `00 01 01` |
| Disable | Same frame; selected weekday and type 0, hours/minutes kept | `07 05` or `07 06` + seven zero bytes |
| Reply | `ED 80 03`: records at offsets 3 and 7; enabled unless weekday is 0 or 128 | `A5 0C 0E` / `A5 0D 0E`: weekday 4, type 5, hour 6, minute 7, open 9 |

| Alarm mode | OKIN wire type | SmartBed wire type |
|------------|---------------:|-------------------:|
| Custom Mode | 17 | 5 |
| Flat | 28 | 9 |
| Anti-snore (regular bed only) | 16 | 4 |

- These writes are not press/hold commands: a movement STOP never cancels them,
  and local records change only after the write is sent.
- Each integer is masked to one byte.

###### Weekday encoding

- The weekday is a bitmask with Sunday as bit 0 and bit 7 marking a repeat. A
  repeat mask passes through.
- A one-off alarm (mask 128) is sent as the bit of the next occurrence: today if
  the time, truncated to whole milliseconds, is not yet past, otherwise after an
  absolute 24 hours, so a DST change can shift the day.

###### Two-slot programming

- OKIN programming rewrites both slots, so the other slot's record is re-sent
  (its weekday is sent as 0 when that alarm is disabled).
- The app takes those bytes from its own local record, which carries its display
  overlay and, for a one-off alarm, the editor mask 128 that its own reply parser
  reads as disabled.
- HA instead re-sends exactly what the bed reported for that slot on the current
  connection, which is safer than the app: it preserves the bed's current state,
  including changes made by another app while HA was away.
- The slot being programmed uses the requested values; a disabled slot keeps the
  hour and minute the bed reported.
- The written record is remembered as pending until an exactly matching reply
  arrives. After a write, HA queries again 300 ms later.
- The written slot shows the requested values at once but counts as unreported
  until the bed confirms it, so a later write on the same connection queries
  first and never resends an unconfirmed value.

###### `set_alarm` rules

- Follows the app's rules: Custom Mode needs `confirm_custom_mode` (the app warns
  that extreme custom angles can cause injury), and an enabled alarm cannot share
  its time or mode with the other enabled alarm.
- Every check or write needs both records as reported on the current connection.
  Otherwise HA sends the alarm query and waits up to 2 s (an integration-side
  guard, not an app value), then refuses with nothing written.
- Records kept from an earlier connection stay visible in the sensors but never
  feed a conflict check or the other slot's record, so an alarm changed in the
  app while HA was away is not undone.

###### Replies

- Reply overlays match the app: an enabled OKIN record keeps the locally known
  weekday, and a disabled SmartBed record keeps the local hour, minute and
  weekday; a SmartBed record with open=1 and all fields zero counts as disabled.
- A 20-byte notification whose bytes 1–2 are `FE 16` is joined with the next one.
- Records too short for their header are ignored whole.

###### Differences from the app

- Alarm records belong to each physical bed rather than one global phone
  setting; they live in memory, so after an HA restart the first reply is taken
  as reported.
- Local records change only after a successful write.
- HA never enables an alarm with wire type 0, which the app can do by
  re-enabling a disabled slot.
- The display overlay is kept for the sensors only; every write uses the bed's
  raw report from the current connection.

###### Alarm sensors

**Alarm 1** and **Alarm 2** sensors show the time, with attributes for enabled,
mode, wire type, weekday mask and whether a reply is awaited.

#### Evidence

##### Notes

###### Validation requests

For real users:

- Whether each name prefix matches the bed's actual protocol
- Which GATT roles the bed exposes
- Whether a preset tap completes the motion or needs a hold
- Whether the bed accepts SmartBed inclined frames in OKIN mode
- How the light responds to a hold
- How alarm replies report one-off alarms (HA re-sends the reported weekday for
  the other slot, where the app would send mask 128)

###### Analysis provenance

Based on SIMMONS 1.12.9 (`com.okin.simmons`).

### Harlequin adjustable mattress

**App:** [Harlequin adjustable mattress](https://play.google.com/store/apps/details?id=com.okin.oai) 0.0.12, `com.okin.oai`

**Status:** Not yet tested

#### Setup

Choose **Harlequin adjustable mattress** from the app list and select your
receiver. Use a Bluetooth adapter or proxy that reports raw advertisements.
Setup and Reconfigure check the newest raw receiver selector, Bluetooth name,
write channel and notification subscription. A sighting of the same address
without a timestamp prevents receiver verification. Both formats use Nordic
UART and write without response.

<!-- generated:harlequin-receivers -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Receiver | App model ID | Bluetooth name starts with | Manufacturer ID | Selector in manufacturer value |
|---|---|---|---|---|
| Okin 24 | 6 | `smartbed` | `0x59` | 5 or 6 bytes, byte 5 is `02` |
| Okin 24 Split | 7 | `smartbed` | `0x59` | 5 or 6 bytes, byte 5 is `04` |
| XiaoBao | 10135 | `sleepbt` | `0x59` | 7 or more bytes, byte 7 is `86` |
| XiaoBao Single | 10137 | `sleepbt` | `0x59` | 7 or more bytes, byte 7 is `88` |
| XiaoBao Split | 10138 | `sleepbt` | `0x59` | 7 or more bytes, byte 7 is `89` |
<!-- /generated -->

#### Controls

The profile exposes separate head and foot controls, one command at a time.
Recall Flat, Zero gravity, Reading, TV, Anti-snore and memory positions 1 and 2.
XiaoBao receivers can also save the current position to the four named
presets and both memory slots. On Okin 24, Stretch repeats while held, up to
5.5 seconds in Home Assistant. XiaoBao sends it once. The dedicated **Stop** button uses the
receiver's separate STOP command. Releasing a held control ends the movement.

Both receiver families offer massage power, timer, mode and intensity controls.
XiaoBao and XiaoBao Single take a level instead of a step. Home Assistant reads
the running massage first and sends the next level, as the app does: the timer has
three levels, the mode four, and each zone four and off. The table shows the first
level of each.

On a split receiver, **Controlled side** selects Left or Right. Movement,
recall, save and STOP use that choice. Release targets the side that started
the hold. The table shows right-side examples. Okin 24 Split offers left and
right massage intensity steps. XiaoBao Split applies power, timer, mode and
one intensity control to the selected side. It reports massage power and time
remaining for that side.

<!-- generated:harlequin-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Okin 24 | XiaoBao and XiaoBao Single (massage steps from off) | Okin 24 Split, right | XiaoBao Split, right |
|---|---|---|---|---|
| Head up | `05 02 00 00 00 01 00` | `AA 00 00 01 01 04 01 00 00 00` | `05 02 00 00 00 01 02` | `AA 02 00 01 01 04 01 00 00` |
| Head down | `05 02 00 00 00 02 00` | `AA 00 00 01 01 04 02 00 00 00` | `05 02 00 00 00 02 02` | `AA 02 00 01 01 04 02 00 00` |
| Foot up | `05 02 00 00 00 04 00` | `AA 00 00 01 01 04 04 00 00 00` | `05 02 00 00 00 04 02` | `AA 02 00 01 01 04 04 00 00` |
| Foot down | `05 02 00 00 00 08 00` | `AA 00 00 01 01 04 08 00 00 00` | `05 02 00 00 00 08 02` | `AA 02 00 01 01 04 08 00 00` |
| Direction release | `05 02 00 00 00 00 00` | `AA 00 00 01 01 04 00 00 00 00` | `05 02 00 00 00 00 02` | `AA 02 00 01 01 04 00 00 00` |
| Stop | `05 02 00 00 00 03 00` | `AA 00 00 01 02 00` | `05 02 00 00 00 03 02` | `AA 02 00 01 02 00` |
| Flat | `05 02 08 00 00 00 00` | `AA 00 00 01 03 01 09` | `05 02 08 00 00 00 02` | `AA 02 00 01 03 01 09` |
| Zero gravity | `05 02 00 00 10 00 00` | `AA 00 00 01 03 01 01` | `05 02 00 00 10 00 02` | `AA 02 00 01 03 01 01` |
| Reading | `05 02 00 00 20 00 00` | `AA 00 00 01 03 01 02` | `05 02 00 00 20 00 02` | `AA 02 00 01 03 01 02` |
| TV | `05 02 00 00 40 00 00` | `AA 00 00 01 03 01 03` | `05 02 00 00 40 00 02` | `AA 02 00 01 03 01 03` |
| Anti-snore | `05 02 00 00 80 00 00` | `AA 00 00 01 03 01 04` | `05 02 00 00 80 00 02` | `AA 02 00 01 03 01 04` |
| Memory 1 | `05 02 00 01 00 00 00` | `AA 00 00 01 03 01 05` | `05 02 00 01 00 00 02` | `AA 02 00 01 03 01 05` |
| Memory 2 | `05 02 00 04 00 00 00` | `AA 00 00 01 03 01 06` | `05 02 00 04 00 00 02` | `AA 02 00 01 03 01 06` |
| Stretch | `05 02 80 00 00 00 00` | `AA 00 00 09 01 08 00 00 00 80 00 00 00 00` | `05 02 80 00 00 00 02` | `AA 02 00 09 01 08 00 00 00 80 00 00 00 00` |
| Toggle massage | `05 02 00 00 01 00 00` | Unavailable | `05 02 00 00 01 00 02` | Unavailable |
| Turn massage on | Unavailable | `AA 00 00 02 01 01 40` | Unavailable | `AA 02 00 02 01 01 40` |
| Turn massage off | Unavailable | `AA 00 00 02 01 01 41` | Unavailable | `AA 02 00 02 01 01 41` |
| Cycle massage intensity | Unavailable | Unavailable | Unavailable | `AA 02 00 02 05 03 02 01 01` |
| Cycle massage timer | `05 02 00 00 02 00 00` | `AA 00 00 02 01 01 49` | `05 02 00 00 02 00 02` | `AA 02 00 02 05 03 02 02 01` |
| Cycle massage mode | `05 02 10 00 00 00 00` | `AA 00 00 02 01 01 42` | `05 02 10 00 00 00 02` | `AA 02 00 02 05 03 02 03 01` |
| Cycle massage head | `05 02 00 00 08 00 00` | `AA 00 00 02 01 01 50` | `05 02 00 00 08 00 01` | Unavailable |
| Cycle massage foot | `05 02 00 00 04 00 00` | `AA 00 00 02 01 01 54` | `05 02 00 00 04 00 02` | Unavailable |
| Save zero g | Unavailable | `AA 00 00 01 05 01 21` | Unavailable | `AA 02 00 01 05 01 21` |
| Save reading | Unavailable | `AA 00 00 01 05 01 22` | Unavailable | `AA 02 00 01 05 01 22` |
| Save tv | Unavailable | `AA 00 00 01 05 01 23` | Unavailable | `AA 02 00 01 05 01 23` |
| Save anti snore | Unavailable | `AA 00 00 01 05 01 24` | Unavailable | `AA 02 00 01 05 01 24` |
| Save memory 1 | Unavailable | `AA 00 00 01 05 01 25` | Unavailable | `AA 02 00 01 05 01 25` |
| Save memory 2 | Unavailable | `AA 00 00 01 05 01 26` | Unavailable | `AA 02 00 01 05 01 26` |
| Set alarm example (daily at 06:45, Memory 1) | `07 05 FF 05 06 2D 00 01 01 01` | `AA 00 00 03 02 08 01 FF 05 01 06 2D 00 01` | `07 05 FF 05 06 2D 00 01 02 01` | `AA 02 00 03 02 08 01 FF 05 01 06 2D 00 01` |
| Disable alarm | `07 05 00 00 00 00 00 00 00 00` | `AA 00 00 03 02 08 01 00 00 00 00 00 00 00` | `07 05 00 00 00 00 00 00 02 00` | `AA 02 00 03 02 08 01 00 00 00 00 00 00 00` |
<!-- /generated -->

#### Timing

<!-- generated:harlequin-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Okin 24 and Okin 24 Split | XiaoBao receivers |
|---|---|---|
| Held direction | Immediate, then every 300 ms until release | Immediate, then every 300 ms until release |
| Recall | Immediate, then every 300 ms until release, up to 5.5 seconds | One write |
| Stretch | Immediate, then every 300 ms until release | One write |
<!-- /generated -->

A Bluetooth disconnect ends the hold. Stop uses the link that was active when it was requested.

#### Notifications

The control session subscribes to the Nordic UART notification characteristic.
Enable **Refresh bed status** to request massage and alarm reports, plus MFP
configuration and sleep settings on XiaoBao. **Bed alarm time** includes the
reported wake action, repeat days and enabled state. Known XiaoBao reports
also update anti-snore and sensitivity settings.

#### Services

The standard `adjustable_bed.sync_clock` action writes Home Assistant's local
date and time using the selected receiver's clock format. Okin 24 counts the
months from zero, Okin 24 Split and XiaoBao from one. XiaoBao adds a whole-hour
UTC offset, truncated toward zero. Clock sync and status refresh
wait for the current hold and its release.
Use `adjustable_bed.set_alarm` on all Harlequin receivers.
Wake actions are Zero gravity, Flat, Memory 1, Memory 2
and Vibration. A memory wake action needs `confirm_custom_position: true`.
Repeat days are bits with Sunday as bit 0, and `80` is added to repeat them.
Omit repeat days to use the next local occurrence, sent as that day's bit
alone. A reported day byte below `80` is likewise a one-time alarm and shows no
repeat days. Enabling calibrates the clock before setting the alarm, and the controller requests a report 300 ms
afterward. On both split receivers the alarm write uses **Controlled side**.
XiaoBao Split checks both sides' alarm reports before enabling an alarm and
rejects a time already in use on the other side.

On XiaoBao, choose an anti-snore strength before turning on automatic
anti-snore or starting its demonstration. Ending the demonstration sends STOP.
When the receiver reports slow-pulse
support, the number control stages a custom pulse value for the next activation.
Sensitivity settings retain the other side and the receiver's configuration
selector. Right sensitivity is offered on double and split XiaoBao receivers.

#### Evidence

Based on Harlequin adjustable mattress 0.0.12 (24). Hardware behavior is unverified.

### OKIN SleepEase

**App:** [OKIN SleepEase / DoubleSleep](https://play.google.com/store/apps/details?id=com.okin.doublesleep) 1.2.24 (code 109), `com.okin.doublesleep`

**Status:** Not yet tested

Select **OKIN SleepEase (DoubleSleep / XiaoBao)** for the `com.okin.doublesleep`
app. Support is based on app version 1.2.24 (109). Hardware behavior has not been
confirmed. This is a separate integration profile;
a Nordic UART service alone does not identify this app.

#### Setup

##### Known models

- OKIN SleepEase / DoubleSleep / XiaoBao app profiles below.
- Physical actuator count, sensor accuracy and independent motor-side addressing
  are unverified; use the saved app model rather than inferring them from its name.

| Model code | App label | App double predicate | Sensor/report UI |
|---|---|---|---|
| 0 | Unknown | No | Legacy |
| 2 | Single | No | Legacy |
| 3 | Double | Yes | Legacy |
| 4 | Meise | No | Legacy |
| 5 | Dormimundo | No | Legacy |
| 10135 | Sleep XiaoBao | Yes | XiaoBao |
| 10137 | Sleep XiaoBao Single | No | XiaoBao |
| 67 | Milliwave Double | No | Legacy, 18-byte records |
| 11135 | Sleep XiaoBao Only | Yes | Sensor only |
| 11136 | Sleep XiaoBao Only Single | No | Sensor only |

The source calls model 67 single even though its name contains “Double”. This
implementation follows its predicates and record layout. Model labels do not
prove physical actuator count, sensor accuracy or independently addressed motors.

##### Protocol Details

**Service UUID:** `6e400001-b5a3-f393-e0a9-e50e24dcca9e`
**Write Characteristic:** `6e400002-b5a3-f393-e0a9-e50e24dcca9e`
**Notify Characteristic:** `6e400003-b5a3-f393-e0a9-e50e24dcca9e`
**Format:** Independent P1 raw arrays, P2 `AA` controls / `2A` queries, or P3 nested-header JSON

###### Write Mode

Service `6e400001-b5a3-f393-e0a9-e50e24dcca9e` owns TX
`6e400002-b5a3-f393-e0a9-e50e24dcca9e` and RX
`6e400003-b5a3-f393-e0a9-e50e24dcca9e`. P1/P2 require write-without-response;
P3 requires write-with-response. RX supports notify or indicate through the
backend. No app PIN, bonding or authentication exchange is present.

###### Packet Format

P1 uses its own `05 02` / raw-array builders. P2 uses its separate `aa` command
families and `2a` query families. They must not be interchanged. P3 uses compact
ordered UTF-8 JSON (`id`, `cmd`, `val`), a sequence advancing for both JSON and
fragments, and a 14-byte nested header. Fragments fit negotiated ATT MTU minus 3
and the one-byte inner-body length. No fixed MTU is requested or assumed.

| P3 component | Exact layout |
|---|---|
| Outer header | `type sequence count index body_length 00 00` |
| Inner header | `11 03 59 44 59 chunk_length_low chunk_length_high` |
| JSON | Compact UTF-8 `{"id":sequence,"cmd":command,"val":value}` |
| Outer type | `02` for setters / initialization, `00` for queries |
| Sequence | Increments modulo 256 once for JSON ID and again for each fragment |
| Fragment payload | `min(MTU - 3, 497, 262) - 14` bytes; at most 255 fragments |

Values in binary templates below are bytes unless stated otherwise. `LE16` means
two little-endian bytes. Integer fields use the controller's byte coercion.

##### Detection / Setup

Setup asks for the saved app model and the BLE driver separately. Automatic driver
selection uses the advertisement name and company 89 payload. It waits for an
advertisement rather than guessing an offline driver's controls. An explicit P1,
P2 or P3 selection is available when the advertisement cannot be recovered.
Changing a saved UI model does not change the driver chosen from the advertisement.

| Selection | Rule in the shipped selector |
|---|---|
| Discovery | Platform name begins with `sleepbt`, `osleepbt` or `osleepbts`, case-insensitive; company 89 must supply an app identity |
| P3 driver | Advertisement name begins with `osleepbt`, case-insensitive |
| P2 driver | Otherwise company 89 has at least 7 bytes and payload byte 6 plus 1 is 135 or 137 |
| P1 driver | Remaining advertisements after the P3/P2 checks |
| Saved model | Separate platform-name / company-data selector; user confirms the model independently |

#### Controls

##### Features

| Feature | P1 | P2 | P3 |
|---------|----|----|----|
| Motor Control | ✅ Head, foot, lumbar, headrest, hips | ✅ Same axes | ❌ |
| Position Feedback | ❌ | ❌ | ❌ |
| Presets | ✅ Held recalls | ✅ One-shot recalls | ❌ |
| Memory Presets | ✅ Two numbered recalls | ✅ Two numbered recalls, six named save targets | ❌ |
| Massage | ✅ Regular | ✅ Regular or capability-gated sonic | ❌ |
| Lights | ✅ Toggle | ✅ Toggle using reported settings | ❌ |
| Alarm | ✅ | ✅ | ❌ |
| Anti-snore configuration | ✅ | ✅ Slow settings require MFP capability | ❌ Query only |
| Sensitivity configuration | ❌ | ✅ Binary builder | ✅ JSON builder |
| Privacy and live sensor state | ✅ | ✅ | ✅ |
| Reports | ✅ Legacy | ✅ Day/month or saved legacy UI | ✅ Day/month |
| Local child lock | ✅ | ✅ | ✅ |
| Single-address motor-side pairing | ❌ | ❌ | ❌ |

Capabilities also depend on the independently saved UI model. A sensor-only
saved model has no bed controls even if its selected driver is P1 or P2;
an action whose driver builder is unavailable fails before writing.

##### Controls and state

P1 and P2 expose the app's five labelled axes: head, foot, lumbar, headrest and
hips. The headrest uses HA's pillow control and hips use its hip control. Presets
include Flat, Zero gravity, Anti-snore, Lounge/Reading, TV and two numbered recalls.
P1 recall is held; P2 recall is one-shot. P2 can save all six non-Flat targets.
All movement uses the protocol's neutral frame on release and cancellation. Pressing Stop on P2 sends that frame followed by the movement interrupt `AA 00 00 01 02 00`. The native
card receives held-control metadata for the axes and P1 presets.
The app shares one held-movement stream across motor controls. A card Stop
cancels that shared software stream; hardware effects across axes remain unverified.

Regular massage on and off is the **Massage** switch, and P2 sonic massage (when
its MFP function list contains 7) the **Sonic massage** switch. Controller
buttons expose the massage steps, light toggle, explicit state/version queries
and legacy history retrieval; the queries are diagnostic and disabled by
default. P1 massage on/off share the same toggle packet and P1 time down has no
packet. These aliases are preserved. P2 relative commands use notification
state without optimistic increments. Light toggle replays its reported mode and
four settings; no unsupported color or brightness writes are invented.

The **Child lock** switch (disabled by default) is a local, persisted HA
preference with the app's exact command filter. **Privacy** is a switch too,
also disabled by default. It does not program a handset lock. STOP remains available. Sensor-only
P3 has no movement, presets or massage controls. Sensor sides are fields in one
physical device's data, not a way to route movement to one half. Single-address
motor pairing is therefore unavailable. Two physical entries retain their own
model, driver and cached settings when combined.

Sensors expose the left and right **heart rate** (bpm) and **breathing rate**
(breaths/min), bed status, rolling eight-value history, sensitivity, alarm,
firmware and sensor versions, massage state and the **Left/Right sleep report
status**. Most are diagnostic and disabled by default; physical accuracy is
unverified. No measured motor position,
angle, battery or current is inferred.

##### Commands

Tables are taken from
[`DoubleSleepController`](../../custom_components/adjustable_bed/beds/doublesleep/controller.py)
and its [`protocol builders`](../../custom_components/adjustable_bed/beds/doublesleep/protocol.py).
Indices identify builders, not a raw-packet service. UI model, child-lock and
reported capability gates still apply.

###### Motor Control

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 1 | STOP / release | `05 02 00 00 00 00 00` | `AA 00 00 01 01 04 00 00 00 00` |
| 2 | Head up | `05 02 00 00 00 01 00` | `AA 00 00 01 01 04 01 00 00 00` |
| 3 | Head down | `05 02 00 00 00 02 00` | `AA 00 00 01 01 04 02 00 00 00` |
| 4 | Foot up | `05 02 00 00 00 04 00` | `AA 00 00 01 01 04 04 00 00 00` |
| 5 | Foot down | `05 02 00 00 00 08 00` | `AA 00 00 01 01 04 08 00 00 00` |
| 8 | Lumbar up | `05 02 00 00 00 40 00` | `AA 00 00 01 01 04 10 00 00 00` |
| 9 | Lumbar down | `05 02 00 00 00 80 00` | `AA 00 00 01 01 04 20 00 00 00` |
| 10 | Headrest up | `05 02 00 00 00 10 00` | `AA 00 00 01 01 04 40 00 00 00` |
| 11 | Headrest down | `05 02 00 00 00 20 00` | `AA 00 00 01 01 04 80 00 00 00` |
| 12 | Hips up | `05 02 40 00 00 00 00` | `AA 00 00 01 01 04 00 01 00 00` |
| 13 | Hips down | `05 02 80 00 00 00 00` | `AA 00 00 01 01 04 00 02 00 00` |
| 27 | App all stop | `05 02 00` | `AA 00 00 01 02 00` |

STOP index 1 is the release frame. Index 27 is the distinct app all-stop frame;
P1's three-byte `05 02 00` is not padded into its seven-byte STOP packet.

###### Presets

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 14 | Memory 1 recall | `05 02 00 01 00 00 00` | `AA 00 00 01 03 01 05` |
| 15 | Memory 2 recall | `05 02 00 04 00 00 00` | `AA 00 00 01 03 01 06` |
| 16 | Anti-snore recall | `05 02 00 00 80 00 00` | `AA 00 00 01 03 01 04` |
| 17 | Lounge / Reading recall | `05 02 00 00 20 00 00` | `AA 00 00 01 03 01 02` |
| 18 | TV recall | `05 02 00 00 40 00 00` | `AA 00 00 01 03 01 03` |
| 19 | Zero gravity recall | `05 02 00 00 10 00 00` | `AA 00 00 01 03 01 01` |
| 26 | Flat recall | `05 02 08 00 00 00 00` | `AA 00 00 01 03 01 09` |

P1 recalls use held motion; P2 recalls are one-shot. Both finish with index 1
using a fresh cancellation event.

###### Memory

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 20 | Save Memory 1 | Unavailable | `AA 00 00 01 05 01 25` |
| 21 | Save Memory 2 | Unavailable | `AA 00 00 01 05 01 26` |
| 22 | Save Anti-snore | Unavailable | `AA 00 00 01 05 01 24` |
| 23 | Save Lounge | Unavailable | `AA 00 00 01 05 01 22` |
| 24 | Save TV | Unavailable | `AA 00 00 01 05 01 23` |
| 25 | Save Zero gravity | Unavailable | `AA 00 00 01 05 01 21` |

Each supported save is followed by release index 1. These actions program the
corresponding physical preset; Flat has no save action.

###### Massage

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 28 | Massage on / toggle | `05 02 00 00 01 00 00` | `AA 00 00 02 01 01 40` |
| 29 | Massage off / toggle | `05 02 00 00 01 00 00` | `AA 00 00 02 01 01 41` |
| 31 | Massage time up | `05 02 00 00 02 00 00` | See dynamic table |
| 32 | Massage time down | Unavailable: the app's button sends nothing | See dynamic table |
| 35 | Head massage up | `05 02 00 00 08 00 00` | See dynamic table |
| 36 | Head massage down | `05 02 00 80 00 00 00` | See dynamic table |
| 37 | Foot massage up | `05 02 00 00 04 00 00` | See dynamic table |
| 38 | Foot massage down | `05 02 10 00 00 00 00` | See dynamic table |
| 40 | Massage mode up | `05 02 10 00 00 00 00` | See dynamic table |
| 41 | Massage mode down | `05 02 04 00 00 00 00` | See dynamic table |
| 50 | Query massage | `00 B0` | `2A 00 00 02 81 01 03` |
| 51 | Query sonic massage | Unavailable | `2A 00 00 06 81 00` |

P1 index 32 has an empty builder and sends no bytes. P1 on/off share a toggle;
P1 foot-down and mode-up also share their exact packet. P2 uses the notification
cache, not optimistic increments.

**P2 relative builders**

The following are **cold-cache examples**, not fixed packets. Regular cache
starts with running/mode/head/foot/time all 0. Sonic starts with source/mode 1
and head/foot/time 0. Notifications determine later writes.

| Index | Command | Cold-cache P2 bytes |
|---|---|---|
| 31 | Massage time up | `AA 00 00 02 01 01 49` |
| 32 | Massage time down | `AA 00 00 02 01 01 4B` |
| 35 | Head massage up | `AA 00 00 02 01 01 50` |
| 36 | Head massage down | `AA 00 00 02 01 01 52` |
| 37 | Foot massage up | `AA 00 00 02 01 01 54` |
| 38 | Foot massage down | `AA 00 00 02 01 01 56` |
| 40 | Massage mode up | `AA 00 00 02 01 01 42` |
| 41 | Massage mode down | `AA 00 00 02 01 01 45` |
| 79 | Sonic head up | `AA 00 00 06 02 03 00 01 04` |
| 80 | Sonic head down | `AA 00 00 06 02 03 00 01 08` |
| 81 | Sonic foot up | `AA 00 00 06 02 03 00 02 04` |
| 82 | Sonic foot down | `AA 00 00 06 02 03 00 02 08` |
| 83 | Sonic mode up | `AA 00 00 06 03 02 00 02` |
| 84 | Sonic mode down | `AA 00 00 06 03 02 00 06` |
| 85 | Sonic time up | `AA 00 00 06 0B 06 00 03 57 02 57 02` |
| 86 | Sonic time down | `AA 00 00 06 0B 06 00 03 07 07 07 07` |

| Relative family | Encoding after computing notification-relative `r` |
|---|---|
| Regular time/head/foot/mode | `AA 00 00 02 01 01 (base+r)`, bases `48` / `4F` / `53` / `41` respectively |
| Sonic mode | `AA 00 00 06 03 02 00 r` |
| Sonic head/foot | `AA 00 00 06 02 03 00 zone level`, zone `01` / `02`; level is 0 when `r=0`, otherwise `2*(r+1)` |
| Sonic time | `AA 00 00 06 0B 06 00 03 LE16(600*r-1) LE16(600*r-1)` |

`r` follows `relative()` exactly: time cycles 1–3, regular mode 1–4, sonic mode
1–6, sonic head/foot 0–3 and regular head/foot 0–4. Regular head/foot down uses
the separate branch `1 -> 4`, below 1 `-> 3`, otherwise `value - 1`.

**Sonic source and power**

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 87 | Sonic normal source | Unavailable | `AA 00 00 06 05 02 00 00` |
| 88 | Sonic music source | Unavailable | `AA 00 00 06 05 02 00 01` |
| 89 | Sonic on | Unavailable | `AA 00 00 06 0C 02 00 01` |
| 90 | Sonic off | Unavailable | `AA 00 00 06 0C 02 00 00` |

Sonic controls require MFP function 7. Regular control actions are unavailable
while the sonic UI is selected.

###### Lights

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 54 | Query light | Unavailable | `2A 00 00 04 81 00` |
| 58 | Toggle light | `05 02 00 02 00 00 00` | See dynamic table |

| Dynamic command | P2 bytes |
|---|---|
| Toggle light (58) | `AA 00 00 04 01 06 mode toggle c1 c2 c3 c4` |

The light cache starts with six zeros. `toggle` is 1 only when reported on/off
is 0; mode and all four settings are replayed without inventing brightness or
color commands.

###### Alarm, state, privacy and legacy queries

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 48 | Disable alarm | `07 05 00 00 00 00 00 00 00 00` | `AA 00 00 03 02 08 01 00 00 00 00 00 00 00` |
| 52 | Query alarm | `00 C0` | `2A 00 00 03 81 01 01` |
| 53 | Query state | `00 B0` | `2A 00 00 07 81 00` |
| 59 | Privacy on | `01 B2 01` | `AA 00 00 07 02 01 01` |
| 60 | Privacy off | `01 B2 00` | `AA 00 00 07 02 01 00` |
| 63 | Disable anti-snore | `02 0B 00 00 01` | `AA 00 00 07 01 08 00 02 01 01 00 00 00 00` |
| 64 | Confirm legacy history (internal) | `01 B3 01` | `01 B3 01` |
| 66 | Download legacy history | `01 B1 02` | `01 B1 02` |
| 73 | Read sensor version / initialize P3 | Unavailable | `2A 00 00 08 81 00` |

###### Dynamic binary configuration

| Index | Command | P1 bytes | P2 bytes |
|---|---|---|---|
| 47 | Clock | `07 04 (year-1900) (month-1) day (ISO_weekday-1) hour minute second` | `AA 00 00 03 01 08 (year-2000) month day ISO_weekday hour minute second UTC_hours` |
| 49 | Alarm | `07 05 days preset hour minute 00 01 01 massage` | `AA 00 00 03 02 08 01 days preset 01 hour minute 00 massage` |
| 57 | MFP capabilities | Unavailable | `2A 00 00 05 81 09 page FF FF 00 00 22 25 12 4B` |
| 62 | Anti-snore | `02 0B operation strength_code 01` | `AA 00 00 07 01 08 operation 02 mode 01 pwm timer 00 00` |
| 67 | Sensitivities | Unavailable | `AA 00 00 07 04 03 side left right` |
| 72 | Daily report | Unavailable | `2A 00 00 07 opcode 03 (year%2000) month day`, opcode `84` left / `85` right |
| 72 | Monthly report | Unavailable | `2A 00 00 07 opcode 02 (year%2000) month`, opcode `86` left / `87` right |

- P2/P3 clock UTC hours truncate the local offset toward zero. Binary fields wrap
  through the builder's byte conversion; report service years are restricted to
  2000–2255 before writing.
- Alarm `days` uses Sunday-first day bits `01 02 04 08 10 20 40`; repeat sets
  `80`. Preset values are Zero gravity `01`, Flat `09`, Memory 1 `05`,
  Memory 2 `06`, Vibration `08`. Massage is `00` or `01`.
- Anti-snore operation is `01` apply or `02` demo. P1 strength code is `01`
  for mode 1, `03` for mode 2, `06` for mode 3. P2 sends mode 1–3 directly.

###### P3 JSON commands

All values below use the nested P3 envelope above. The JSON object is always
ordered `id`, `cmd`, `val`; report `part=side+1` and `type=kind+1` with
left/day 0 and right/month 1 in the service request.

| Index | Command | `cmd` | `val` | Outer type |
|---|---|---|---|---|
| 47 | Synchronize clock | `s_time` | `{"ts":integer_epoch_seconds,"utc":integer_UTC_hours}` | `02` |
| 53 | Query anti-snore state | `q_antiSnore` | `{}` | `00` |
| 55 | Query clock | `q_time` | `{}` | `00` |
| 59 | Privacy on | `q_realtime` | `{"time":1}` | `00` |
| 60 | Privacy off | `q_realtime` | `{"time":65535}` | `00` |
| 68 | Set sensitivities | `s_sens` | `{"L":[left],"R":[right],"ret":0}` | `02` |
| 69 | Query sensitivities | `q_sens` | `{}` | `00` |
| 71 | Query sensor sides | `q_part` | `{}` | `00` |
| 72 | Query report | `q_report` | `{"part":part,"type":type,"y":year,"m":month,"d":day}` | `00` |
| 73 | Initialize sensor | `s_init` | `0` | `02` |
| 77 | Refresh realtime | `q_realtime` | `{"time":65535}` | `00` |
| 78 | Allow report (internal) | `q_report` | `{"allow":1}` | `00` |

#### Timing

##### SleepEase command timing

| Operation | Timing / cleanup |
|---|---|
| Held card controls and P1 held presets | 300 ms start-based refresh; finite HA hold of 100–60000 ms; fresh STOP in `finally` |
| Motor pulse helper | 300 ms cancellable wait between writes, then fresh STOP |
| Regular massage; sonic level/mode/time/on/off | Query corresponding state after 200 ms |
| Sonic source (87/88) | Command only; no followup state query |
| Alarm set / disable | Query alarm after 300 ms |
| Sensitivity update | Query state / sensitivities after 200 ms |
| Anti-snore apply / demo | Immediate close / distinct app all-stop cleanup |
| P2 report header timer | 5 seconds, retaining the source's cancellation and decode-error ordering |
| Owned report exchange | 5 seconds without report progress; progressing transfers may continue longer |
| Legacy transfer | 500 ms quiet interval, then internal confirmation 64; no overlap through confirmation |
| GATT write completion | 15-second bound per write |

##### Wire and lifecycle reference

Writes are serialized and awaited, errors stop a fragment batch and each write
has the source plugin's 15-second completion bound. Report cancellation ends the
connection before another request can borrow a late response. RX callbacks from
an old client are ignored. A persistent connection supports sensor data and
report continuation; explicitly disconnect to hand the link to the phone app.
Unexpected link loss immediately invalidates connection timers and queued work.

#### Notifications

##### Position Feedback / Notifications

Notification parsers retain the source's branch ordering, P1 massage formulas,
P2 regular/sonic caches, header-selected report side/mode, empty-P2 completion,
monthly text dispatch, P3 char-code single-packet decoder and retained fragment
index. Callback/device ownership, timer cancellation and connection cleanup are
covered by focused tests. Caches survive reconnects for one physical target and
are cleared on profile/address removal by HA's app-session infrastructure.
They are not shared across beds. Numeric caches and sequence survive a logical
view reload; view capabilities and rolling histories survive reconnects but
start cold when their coordinator is recreated.

#### Services

##### Configuration and reports

Use `adjustable_bed.doublesleep_configure` with a physical bed device target.
The action selector offers:

- `alarm`: hour, minute, optional repeating weekdays, an app alarm action and
  massage. Empty weekdays schedule the next occurrence once. The app's Sunday
  day-bit overflow is corrected using its Sunday-first weekday layout.
  Clock calibration precedes setup; the alarm is queried after 300 ms. The Disable
  alarm button uses the separate close command and subsequent query.
- `anti_snore` and `anti_snore_demo`: app strength/mode 1–3. The operation byte is
  selected by the action. Apply sends the source's immediate close command;
  demo sends its distinct app all-stop command. Optional slow PWM/timer byte
  settings require the reported slow-anti-snore MFP capability. Omitted values
  use its reported/default settings (PWM 30 when supported, timer 10).
- `sensitivities`: optional P2 sensor-side value 1–3 and left/right Low, Medium or
  High values (1–3). Omitted fields retain reported values, defaulting to both
  sensors and Low on a cold view. P3 can read sensor sides but has no
  side-setting action.
  The saved sensor-only UI uses P3's JSON command; the other UI uses P2's binary command. An unavailable
  builder fails before writing. State is queried after 200 ms.
- `report`: left/right sensor side, day/month and date. P2 and P3 report profiles
  expose this action. The binary year must fit its 2000-based byte. A request owns
  the connection until a result. Five seconds without report progress ends the
  exchange; a progressing transfer can continue longer. The app's five-second
  indication does not abort its transfer. P3's allow-report continuation runs
  inside the owned operation.
- `save_preset`: P2 Memory 1/2, Anti-snore, Lounge, TV or Zero gravity, followed by
  release. This changes the corresponding physical bed preset.
- `capabilities`: the app's MFP page byte. The app uses page 0 during connection and
  page 1 for slow-anti-snore settings. The resulting function/capability state is
  available in the configuration sensor attributes.

Report status 0 means data, 1 means empty and 2 means the app's busy/timeout result.
Report sensor attributes preserve the original daily map or monthly JSON text,
all returned fields, the selected side and the app consumer's typed/defaulted
records. Missing and null fields receive the app's defaults. Scalars and array
members require integers; text fields require strings. Unknown wire keys remain
in the raw data. A malformed report is recorded as a parser error, without publishing a
successful decoded report. No local health score or month-chart aggregation is
calculated. The app's page navigation, SQL cache and cloud fallback are not HA
report triggers; report retrieval is explicit here.

Legacy UI models use the Download legacy history button. The controller captures
12/16/18-byte records, waits for the source's 500 ms quiet interval, retains raw and
normalized record fields, then confirms completion. It does not send a speculative
all-history command. P2 with a saved legacy UI model uses the legacy request too.
Overlapping downloads are rejected until the first transfer and its completion
confirmation finish.

#### Evidence

##### Notes

###### Analysis provenance

Based on OKIN SleepEase / DoubleSleep 1.2.24 (`com.okin.doublesleep`).

### Sleepy's legacy CB25

**App:** [MFRM Sleepy's Elite](https://play.google.com/store/apps/details?id=com.okin.bedding.sleepy), `com.okin.bedding.sleepy`

**Status:** Not yet tested

#### Setup

The Sleepy's Elite app speaks two dialects to its BOX25 receivers over Nordic
UART, chosen by the Device Information manufacturer: `star` selects StarCode
(`5A` frames, the [Okin 5A](okin-5a.md) layout), anything else, or nothing,
selects this legacy CB25 dialect. Setup, sessions and feedback are shared and
described in the [Sleepy's guide](sleepys.md).

#### Controls

The controller keeps the StarCode action surface and frames each action as the
[Sleepy's legacy CB25 keys](#sleepys-legacy-cb25-keys): 40-bit key frames, a
few 64-bit `08 02` frames for the light toggle and massage waves, `04 E0`
setting frames for light on/off, massage level and timer, `03 F0` position
targets and the `00 D0` position request.

#### Timing

The app's one sender drives both dialects, so the timing is this profile's data
for both: see the [one-shot timing](#one-shot-timing) table. A preset's trailing
STOP commits it (#372).

#### Evidence

Frames are the pre-v5 translation table's, kept in
`tests/okin_nframe_vectors.py`. The app is described in the [Sleepy's guide](sleepys.md).

### AdjustableM5X4

**App:** [AdjustableM5X4](https://play.google.com/store/apps/details?id=com.starcode.abm5_4) 1.0.1 (3), `com.starcode.abm5_4`

**Status:** Not yet tested

This profile belongs to `com.starcode.abm5_4` 1.0.1 (3), delivered as five APK
members. It preserves this app's commands and state rules separately from other
StarCode, Sleepys and shared-UART applications. A brand, device-name prefix or
service UUID alone does not identify the app profile.

#### Setup

##### Known models

- StarCode beds operated with the AdjustableM5X4 app. The app's ten command
  enums (`none`, `BOX15`, `BOX24`, `BOX1220`, `BOX1221`, `BOX2422`, `BOX2442`,
  `BOX3633`, `BOX25`, `BOX25_STAR`) are application enums, not ten verified
  hardware models.
- Three live transports: the `BOX1220` service (names starting `BLE`), the
  `BOX3633` service, and Nordic UART (names starting `Star`). See
  [GATT and connection](#gatt-and-connection).

##### Protocol Details

**Service UUID:** per live transport (D route), see the table below
**Format:** Action-specific frames for each command selector (C); see [Frame matrix](#frame-matrix)

###### GATT and connection

| Live D route | Service | Write | Receive | Normal writes | App subscription |
|---|---|---|---|---|---|
| D3, `BOX1220` | `00001000-0000-1000-8000-00805f9b34fb` | `00001001-0000-1000-8000-00805f9b34fb` | `00001002-0000-1000-8000-00805f9b34fb` | Without response | Enabled |
| D7, `BOX3633` | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-52f9-8864-b1ab-3b3a8d65950b` | `62741625-52f9-8864-b1ab-3b3a8d65950b` | With response | Role assigned, not subscribed |
| D8/9, UART | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | Without response | Enabled |

- The D1 FFE9/FFE4 branch has no current writer and is excluded. Restoring C1
  does not enable D1: its packet/parser can operate over an independent
  live D route.
- Actual characteristic properties come from the peripheral. Notification versus
  indication and CCCD writes are host transport responsibilities.
- Device Information service `180a` contains manufacturer `2a29` and firmware
  `2a28` roles, expanded to standard Bluetooth UUIDs.

###### Write Mode

- UART initialization sends the common wake packet **with response**, with one
  immediate retry on failure; normal UART command writes remain without
  response.
- D7 (`BOX3633`) normal writes use write with response; D3 and UART use
  without response.

###### Frame structure

- Frames are action-specific for each C.
- BOX15's selected frames append the complement of bytes 0–7; BOX1220's
  selected seven-byte frames place the complement of bytes 2–6, with
  destination byte 2 zeroed, in byte 2.
- Other groups do not acquire a checksum through family resemblance. There is no
  proved additional encryption, sequence number or nonce.
- Native vector tables cover all exact action arrays and fallbacks; equal on/off
  frames in some variants remain distinct app actions.

##### Independent selectors

The app has three selectors. **C** chooses command bytes and the parser; **D**
chooses GATT roles and normal write mode; **U** determines which parsed fields the
UI consumes, its positive control gates and preset release behavior. They can
diverge. A restored C value remains usable before, or without, an optional
manufacturer result; C is not a transport-readiness barrier.

| C ordinal | Exact enum | Parser | Positive controls |
|---|---|---|---|
| 0 | `none` | Legacy BOX24 formulas | Restoration-only gate |
| 1 | `BOX15` | BOX15 length/header branches | Restoration-only gate |
| 2 | `BOX24` | Legacy BOX24 formulas | Restoration-only gate |
| 3 | `BOX1220` | Legacy BOX24 formulas | Conditional retained state |
| 4 | `BOX1221` | Legacy BOX24 formulas | Restoration-only gate |
| 5 | `BOX2422` | Legacy BOX24 formulas | Restoration-only gate |
| 6 | `BOX2442` | Legacy BOX24 formulas | Restoration-only gate |
| 7 | `BOX3633` | Legacy BOX24 formulas | Conditional retained state |
| 8 | `BOX25` | Modern BOX25 formulas | Modern parsed-state gate |
| 9 | `BOX25_STAR` | Modern BOX25 formulas | Modern parsed-state gate |

- These are application enums, not ten verified hardware models. All ten C
  values have conditional live routes.
- Five enums share a tested packet matrix without becoming one selector.
- The app restores a missing preference as C0 and accepts ordinals 0–9; invalid
  stored values throw in the app. HA must reject invalid configuration safely.

###### Detection and transport classification

- Scanning applies `platformName.toLowerCase().startsWith("star")`.
  Constructors instead use case-sensitive `Star` for D8, `BLE` for D3 and
  otherwise D7. Thus a lowercase `star` name can scan successfully and construct
  D7.
- The manufacturer characteristic's exact string `star` selects C/D9; another
  result selects C/D8 in the UART classification path. Both D choices retain the
  same UART role pair and write mode, so the callback changes D without
  reopening a different channel. This callback does not update U.
- No service or manufacturer-data acceptance filter is supplied to scanning;
  company key 89 is printed as a diagnostic.
- Remembered reconnection uses the stored identity/name.

###### Persisted fields and options

- The integration's persisted fields are `starcode_abm5_4_command_selector`,
  `starcode_abm5_4_transport_selector` and `starcode_abm5_4_ui_selector`. Their
  configuration and public runtime have focused test coverage; the UI selector
  is retained/internal rather than an additional ordinary user picker.
- Automatic transport selection may use the original Bluetooth name; explicit
  app selection supplies the application contract.
- Each physical address owns its selectors, observed state and operation
  generation.
- Options transport changes check the exact selected service and write/receive
  roles when the receiver is already connected and its GATT tree is available.
  A mismatch leaves the saved settings unchanged.
- Disconnected receivers, including those still advertising, remain unverified
  until startup; options do not open another connection.
- Auto uses the retained original BLE name and requires an explicit transport
  when that identity is unavailable.

##### Home Assistant setup

Choose the **AdjustableM5X4, AdjustableM5X5 and Adjustable Comfort M1X12 apps · StarCode** row, then **AdjustableM5X4 app**. Star names offer this app as a candidate, while existing receiver detection remains available. The original Bluetooth name chooses transport independently of the saved command/parser selector. Manufacturer classification can update the command selector without changing the retained UI selector. “Use detected transport profile” copies the current transport into both app selectors while retaining this physical bed’s observed timer/light/massage state. Single-address side control is unsupported; two-address pairs retain each child’s settings.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head/back and foot/legs up/down, native union up/down (no union up on BOX1220), STOP |
| Position Feedback | ❌ (raw parsed fields are diagnostics, not calibrated positions) |
| Presets | ✅ Flat, TV, Lounge, Zero Gravity, Anti-Snore |
| Memory Presets | ✅ Memory A only (recall/save); named TV/Lounge/Zero Gravity saves and reset |
| Massage | ✅ Toggle; relative head/foot intensity, wave and 10/20/30-minute timer behind the observed massage-on gate |
| Floor light | ✅ Toggle, plus/minus, raw 0–6 brightness where available (0 sends light off, as the app's slider does); feedback light, or an on/off light with assumed state where the app has on and off buttons |
| Automatic white | ✅ (U8/9-consumed field 47 while connected) |
| Paired beds | ✅ Two-address pairs; no one-address left/right selector |

##### Commands

The required public controls are head/back and foot/legs up/down, native union
up/down (no union up on BOX1220), STOP, Flat, TV, Lounge, Zero Gravity, Anti-Snore, Memory A recall/save,
named TV/Lounge/Zero Gravity saves and reset. Both visual M1 and M2 in the app
invoke Memory A. There is no independent second memory slot.

###### Frame matrix

Exact hex frames per command selector. `none`, `BOX24`, `BOX1221`, `BOX2422`
and `BOX2442` share one table. A dash means the app has no such action for that
selector.

| App action | C0/C2/C4/C5/C6 | C1 `BOX15` | C3 `BOX1220` | C7 `BOX3633` | C8 `BOX25` | C9 `BOX25_STAR` |
|---|---|---|---|---|---|---|
| `headUp` | `05020000000100` | `e6fe16010000000004` | `a55ade00002001` | `05020000000100` | `05020000000100` | `5a0103103000a5` |
| `headDown` | `05020000000200` | `e6fe16020000000003` | `a55add00002002` | `05020000000200` | `05020000000200` | `5a0103103001a5` |
| `footUp` | `05020000000400` | `e6fe16040000000001` | `a55adc00002003` | `05020000000400` | `05020000000400` | `5a0103103002a5` |
| `footDown` | `05020000000800` | `e6fe160800000000fd` | `a55adb00002004` | `05020000000800` | `05020000000800` | `5a0103103003a5` |
| `unionUp` | `05020000000500` | `e6fe16050000000000` | `a55adb00002004` | `05020000000500` | `05020000000500` | `5a010310300ca5` |
| `unionDown` | `05020000000a00` | `e6fe160a00000000fb` | `a55adb00002004` | `05020000000a00` | `05020000000a00` | `5a010310300da5` |
| `stop` | `05020000000000` | `e6fe16000000000005` | `a55adf00002000` | `05020000000000` | `05020000000000` | `5a010310300fa5` |
| `flatPosition` | `05020800000000` | `e6fe160000000800fd` | `a55a7900002066` | `05020800000000` | `05020800000000` | `5a0103103010a5` |
| `tv` | `05020000400000` | `e6fe160040000000c5` | `a55a7d00002062` | `05020000400000` | `05020000400000` | `5a0103103011a5` |
| `lounge` | `05020000200000` | `e6fe160020000000e5` | `a55a7e00002061` | `05020000200000` | `05020000200000` | `5a0103103017a5` |
| `zeroGravity` | `05020000100000` | `e6fe160010000000f5` | `a55a7f00002060` | `05020000100000` | `05020000100000` | `5a0103103013a5` |
| `anti` | `05020000800000` | `e6fe16008000000085` | `a55a7c00002063` | `05020000800000` | `05020000800000` | `5a0103103016a5` |
| `m1` (Memory A) | `05020001000000` | `e6fe16000001000004` | `a55a7b00002064` | `05020001000000` | `05020001000000` | `5a010310301aa5` |
| `saveM1` | `05020001000000` | `e6fe16000001000004` | `a55a7b00002064` | `05020001000000` | `05020001000000` | `5a0103103094a5` |
| `saveTv` | `05028000400000` | `e6fe160040000000c5` | `a55a7d00002062` | `05028000400000` | `05028000400000` | `5a0103103021a5` |
| `saveLounge` | `05028000200000` | `e6fe160020000000e5` | `a55a7e00002061` | `05028000200000` | `05028000200000` | `5a0103103027a5` |
| `saveZeroGravity` | `05028000100000` | `e6fe160010000000f5` | `a55a7f00002060` | `05028000100000` | `05028000100000` | `5a0103103023a5` |
| `resetMemory` | `05028800000000` | `05028800000000` | `05028800000000` | `05028800000000` | `05028800000000` | `5a0103103037a5` |
| `massageOnOff` | `05020008000000` | `05020008000000` | `05020008000000` | `05020008000000` | `05020008000000` | `5a010310305aa5` |
| `headStrengthAdd` | none | none | `05020000080000` | `05020000080000` | `05020000080000` | `5a0103103060a5` |
| `headStrengthReduce` | none | none | `05020080000000` | `05020080000000` | `05020080000000` | `5a0103103061a5` |
| `footStrengthAdd` | none | none | `05020000040000` | `05020000040000` | `05020000040000` | `5a0103103062a5` |
| `footStrengthReduce` | none | none | `05020100000000` | `05020100000000` | `05020100000000` | `5a0103103063a5` |
| `waveAdd` | none | none | `05021000000000` | `05021000000000` | `05021000000000` | `5a0103103058a5` |
| `waveReduce` | none | none | `05020400000000` | `05020400000000` | `05020400000000` | `5a0103103059a5` |
| `underbedLighting` (toggle) | `08020002000000000000` | `e6fe16000002000003` | `a55a5f00002080` | `05020002000000` | `08020002000000000000` | `5a0103103071a5` |
| `turnonUnderbedLighting` | `05020002000000` | `05020002000000` | `05020002000000` | `08020000000000000040` | `04e001010000` | `5a0103103073a5` |
| `turnoffUnderbedLighting` | `05020002000000` | `05020002000000` | `05020002000000` | `08020000000000000080` | `04e001000000` | `5a0103103074a5` |
| `change2White` (automatic white) | none | none | none | none | `05020002000400` | `5a0103103079a5` |
| `keepConnect` (wake) | `5a0b00a5` | `5a0b00a5` | `5a0b00a5` | `5a0b00a5` | `5a0b00a5` | `5a0b00a5` |
| `queryMassage` | `00b0` | `00b0` | `00b0` | `00b0` | `00b0` | `5ab000a5` |

###### Extended builders

| App action | C9 `BOX25_STAR` | Other selectors |
|---|---|---|
| `changeMassageTime` | `5a e0 04 07 value 00 00 a5` | `04 e0 07 value 00 00` |
| `changeLightBrightness` | `5a e0 04 00 value 00 00 a5` | `04 e0 00 value 00 00` |

The private builder accepts one byte (0–255); public controls use the narrower
domains below.

###### Actions and timing

| Operation | Exact app behavior | Required HA behavior |
|---|---|---|
| Movement and Memory A recall | Immediate frame, repeat every 100 ms while held; immediate STOP on up/cancel | Bounded cancellable held action; fresh-event STOP |
| Other preset hold | 100 ms stream; release STOP only for U8/9 | Preserve U-dependent release, serialized by target |
| Stop while a preset may run | No interrupt: nothing calls the app's `voiceStop` builders | BOX15 and BOX1220: STOP. Every other box: Head up, then STOP |
| Flat | Starts on release, runs 600 ms; cleanup follows U; save/reset combination suppresses Flat | Expose the complete release-triggered operation |
| Save/reset combination | Exact C frame starts immediately and streams through the 6 s local confirmation interval | Await bounded writes; preserve safety cleanup without claiming a device ACK |
| Massage strength step | Single shot | Relative head/foot increase/decrease only |
| Massage wave step | 100 ms stream while held | Bounded directional operation |
| Massage release | STOP at 100 ms, query at 300 ms | Same-owner delayed cleanup; obsolete callbacks cannot stop a new action |
| Automatic white | Changed U8/9-consumed field 47=true while connected starts captured C frames every 100 ms, ceasing after 5 s without STOP | Queue behind active user commands without preemption; invalidate replacement-owner callbacks |

- The six-second success toast does not prove EEPROM persistence or delivery.
- Three-packet commitment, 110-packet storage and arbitrary generic program
  frames from another app must not be imported.
- The shared app debounce accepts only elapsed sampled integer milliseconds
  **strictly greater than 500 ms** across floor-light plus/minus, brightness,
  and native on/off/toggle actions. A suppressed brightness change does not
  update local state; a rejected value does not consume the shared gate.
- Plus/minus computes a bounded request from the observed or retained level and
  does not advance that level locally, including on the non-subscribing BOX3633
  route. Native feedback or the separate slider change updates local level; a
  successful write does not prove physical brightness.

###### Held control keys

The `adjustable_bed.hold_control` action accepts `device_id`, profile-specific
`control`, `duration` in seconds (0.1–60), and an optional `side`, with
whole-target preflight before writes. The controller's internal duration is
milliseconds. Its exact 23 control keys are `head_up`, `head_down`, `foot_up`,
`foot_down`, `union_up`, `union_down`, `memory_1`, `flat`, `tv`, `lounge`,
`zero_g`, `anti_snore`, `save_memory_1`, `save_tv`, `save_lounge`,
`save_zero_g`, `save_reset`, `head_strength_up`, `head_strength_down`,
`foot_strength_up`, `foot_strength_down`, `wave_up` and `wave_down`.
Do not use another application's held-command catalog.

BOX1220 has no `union_up` and no **Raise head and foot** button: the app sends the
foot down key for it on that box.

Standard preset buttons expose Flat, Zero G, Anti-snore, TV, Lounge and Memory A.
The `goto_preset` action accepts only slot 1; the named presets also remain
available through the profile-specific held action. Native C/U release gates apply
to every route.

##### Massage and floor light gates

###### Massage

- Massage toggle is always available.
- Positive relative intensity, wave and timer requests require the observed
  massage-on gate.
- The timer's live raw inputs are 1, 2 and 3, displayed as 10, 20 and 30
  minutes. A timer select must offer only those choices; the app's `massageOff`
  path is dead, so no generic Off timer command is inferred.
- Absolute intensity, absolute modes and sonic setters are not proved controls.

###### Floor light

- Floor on/off/toggle and plus/minus are independent actions.
- The HA feedback light exists only when U8/9 consumes state and the physical
  transport subscribes. It remains unknown until a valid native callback (or
  same-address retained Home state), and commands do not optimistically change
  it.
- Non-feedback C7/8/9 have distinct accepted on and off frames, so their floor
  light is an on/off light with assumed state instead of a toggle button.
  Other profiles expose the native toggle button. C0/1/2/3/4/5/6 on/off
  builders coincide, so no discrete power switch or assumed on/off state is
  inferred.
- Brightness is a raw integer, not measured percent, lux or a calibrated
  hardware level. Zero selects the off action rather than a raw-zero slider
  frame.

| Capability gate | What is available |
|---|---|
| C0/1/2/4/5/6, restoration only | Positive massage gate has no enabling writer. Fresh light level 1 yields plus raw2 or minus off. No full 1–6 slider or newly built automatic-white operation. Toggle and required release/query remain reachable. |
| C3/7 | Own-address state retained from a valid modern route can keep massage/light on and timer/level values, making conditional positive controls and raw 1–6 brightness available. Newly consumed legacy feedback remains UI-suppressed. |
| C8/9 | Modern U8/9 feedback can enable positive massage, timer and light-level controls. A stale legacy U can still suppress updates; each command checks current observed gates. |

##### Entities and diagnostics

- The controller-specific entities include a 10/20/30 timer select, 1–6
  light-level number where available, union and light-step buttons, confirmed
  save/reset actions, a diagnostic massage-state query, the massage wave and
  head intensity sensors and a massage binary sensor. Selectors, firmware and
  the raw app fields stay in diagnostics; each connection sends the wake frame
  where the transport needs it and reads the firmware.
- Their semantic keys use `starcode_abm5_4_*` for platform, translation and card
  discovery.
- Custom controls stay owned by their physical child when using a two-address
  paired entry. This app has no encoded one-address left/right selector.
- The `starcode_abm5_4_use_detected_profile` button cancels and cleans up the
  current owner's work before adopting D into C/U. It retains own-address state
  and invalidates old callbacks.
- Changing positive controls, the feedback light or the native on/off light
  defers a capability reload until the owned connection is
  released; unchanged catalogs do not trigger reload loops.
- Each paired child persists its own selectors and rebuilds under the parent
  registry guard.
- Consumed-state diagnostics include `starcode_abm5_4_massage_on`,
  `starcode_abm5_4_light_on`, `starcode_abm5_4_wave`,
  `starcode_abm5_4_head_intensity`, `starcode_abm5_4_low_4b` and
  `starcode_abm5_4_automatic_white_flag`, alongside the 16 raw fields (`b`,
  `13`, `1b`, `23`, `2b`, `33`, `3b`, `43`, `47`, `4b`, `53`, `5f`, `67`, `6f`,
  `77`, `7f`), selectors, manufacturer, firmware, timer and light level. These
  describe parsed/application state and add no hardware units or ACK.

#### Timing

##### AdjustableM5X4 command timing

| Item | Timing |
|---|---|
| Repeated control writes | Exact 100 ms cadence |
| Manufacturer read retry | 200 ms |
| Notification retry | 2 s |
| Connected query delay | 500 ms |
| Firmware read | 1 s after the query callback |
| Normal connection timeout (explicitly selected profile) | 8 s |
| Flat | 600 ms, starting on release |
| Save / reset | 6 s confirmation interval |
| Massage release | STOP at 100 ms, query at 300 ms |
| Automatic white | Every 100 ms, ceasing after 5 s |

- Failed or absent optional classification preserves the current selector.
  Reads, query and their diagnostic results require exposure.
- The explicitly selected profile uses the app's 8 s normal connection timeout,
  including initial setup, capability probes and HA host/proxy connect attempts.
  HA connection-profile retries and backoff still apply.
- The shipped Android library defaults to an MTU 512 request; the app does not
  select it. HA/Bleak and Bluetooth proxies own MTU negotiation, so this profile
  neither requests nor claims negotiated MTU 512.
- An already-notifying app toggle-off quirk must not leave HA without a required
  live subscription.
- The app's 30 s reboot wait belongs only to the Nordic firmware updater
  completion flow, which this BLE bed-control integration does not expose.
- HA awaits the required wake and notification setup before reporting the
  session ready. A terminal failure, cancellation or change of the original
  physical target clears readiness and notification resources so a later
  connection can retry. The optional manufacturer/query tasks retain their
  separate native delays and are cancelled with a failed session.
- Repeated control writes keep the exact 100 ms cadence after a platform write
  failure, with a logged failure and no immediate retry or acknowledgement
  claim.
- The `timed_move` action plans the held duration on that same 100 ms cadence,
  rounding up to whole intervals without adding a second immediate-write
  interval. Its service deadline bounds nonmultiples of 100 ms, and the
  60-second limit remains valid. Stored pulse count and delay options remain
  unchanged.
- STOP cleanup and the massage release query retain their deadlines. A completed
  service call does not prove that an unacknowledged write reached the bed.

#### Notifications

##### Feedback interpretation

The parsers assign raw model fields. They do not prove calibrated motor positions,
angles, percent, fault codes or physical actuator count. The app proves two control
axes; no extra neck/lumbar/motion/voice/alarm/RGB control follows from raw slots.
Initial fields 47 and 5f are true in the app model, separately from physical state.

| Parser | Recognition and sufficient length | Important formulas |
|---|---|---|
| Modern C8/9 | `a5/0b`, at least 16 bytes | Time `(b[4]<<8)\|b[5]` maps 1–600→1, 601–1200→2, 1201–1800→3, otherwise 0. Wave is byte 6 low nibble; both intensity slots use byte 7 low nibble. Brightness/index are byte 14 high/low nibble; light on is low nibble>0; field 47 is byte 15 high nibble==1. |
| Modern C8/9 | `a5/0d`, at least 19 bytes | Fields 2b/33/3b clamp bytes 4/6/8 to 100; field 5f is byte 17==0. These remain raw diagnostics. |
| All non-BOX15 C | `a5/0c`, at least 8 bytes | Fields 67/7f/6f use bytes 6/4/7. Field 77 maps byte 5=5→17,6→19,otherwise 9. No alarm interpretation is inferred. |
| Legacy BOX24 formulas | `a5/0b`, byte 2=14, at least 9 bytes | Timer index multiplied by 10; wave=byte 6−1, including −1. Intensity scale is `v//3 + v%3 + int(v>1)` on byte 7 low nibble and byte 8. |
| BOX15 special | `ed/80`, at least 7 bytes | Fields 67/7f/6f/77 use bytes 3/5/4/6. |
| BOX15 fallback | Non-special length 23 | Timer `b[19]&15`, head `remap(b[11]&7)`, foot `remap(b[12])`, wave `b[21]`. |
| BOX15 fallback | Non-special length 16 | Timer `b[14]&15`, head `remap(b[7])`, foot `remap(b[8])`, wave `b[14]>>4`. |
| BOX15 fallback | Non-special length 10 | Timer `b[8]&15`, head/foot 0, wave 1. |
| BOX15 fallback | Other non-special length | Timer/head/foot 0, wave 1. |

- Here `remap` maps 3→2 and 6→3, passing other values through. BOX15 fallback
  overwrites those four fields without adding header/checksum validation. A
  short recognized special `ed/80` frame of 4–6 bytes is rejected safely rather
  than falling through and overwriting fallback state.
- Short-frame guards prevent out-of-bounds updates without inventing checksum
  validation. The unused D1 fragment accumulator is not enabled by
  selecting C1.
- Identical parsed model updates keep the app's equality suppression;
  valid changed updates must retain exact formulas.

###### UI-consumed state

Only U8/9 consumes modern parsed state for its positive gates and public light/
massage state.

| UI field | Source |
|---|---|
| Head intensity | `max(field13−1,0)` |
| Timer | `field_b` |
| Wave | `field23` |
| Massage-on | **timer>0** |
| Light-on | `field43` |
| Level | `field53` |
| Low 4b | `field4b` |
| Automatic-white flag | `field 47` |

- The flag starts white only while connected.
- Raw 67/6f/77/7f have no other app consumer or proved error/model mapping; raw
  2b/33/3b have no measurement UI or unit conversion.
- Field 5f supplies diagnostic stopped text, not STOP or a control gate. All
  assigned raw fields remain diagnostic.

##### State retention and offline restoration

###### Same-address state

- C/D/U transitions may preserve observed state on the **same address**. State
  from another physical bed cannot authorize controls.
- Actual reconnects retain the eight observed Home UI fields and the shared
  light timestamp in the coordinator's process-local state. Reconstructed raw
  models keep fresh parser defaults; raw diagnostics stay unknown until a valid
  callback. The retained head intensity, wave, low4b and white flag remain
  last-observed UI values, separate from the new raw parser model.
- Internal capability reloads hand this state to the matching entry and
  physical address, including a controller built later. Fresh consumed native
  state or a newly accepted light intent takes precedence over the old
  snapshot.
- Rehydration does not replay callbacks or restart automatic white lighting.
- A changed notification with a modern U runs the native whole-model Home
  consumer, even for a partial diagnostic frame, so fresh model defaults can
  replace retained UI fields. An unchanged frame or legacy U does not run that
  consumer.
- A native test across all C/U combinations is a branch probe, not proof that
  every combination has a live application writer. An old modern
  automatic-white stream retargeted to another bed is a safety exclusion, not a
  fresh C3/7 automatic-white control.

###### Offline paired-side restoration

Offline paired-side restoration is limited to stored selectors that prove a
fixed entity catalog.

- An omitted transport selector requires the stored original BLE name; a
  display alias cannot supply that identity.
- BOX1220/BOX3633 transports do not reclassify C.
- UART transports can restore offline when either possible manufacturer result
  keeps the same complete catalog: positive controls, feedback light and
  native on/off light. C7/8/9 qualify; C3 qualifies only with a consuming
  U8/9. A nonconsuming U with C3 must finish live classification because C8/9
  would add the on/off light.
- UART with another C must connect and finish classification before its
  complete catalog is known. U remains independent.
- Offline capabilities do not create observed feedback or permission for
  state-gated timer/light/massage commands.

###### Command admission

- UART command admission waits for optional manufacturer classification to
  finish (or prove unavailable), alongside required wake/subscription
  initialization. Its query/read cadence stays parallel, and stale sessions
  cannot publish readiness.
- Delayed queries and automatic-white callbacks use their own queued command
  reservation, preserving the current HA and tracing context while detaching the
  movement reservation.
- Native lighting buttons queue without cancelling movement.

#### Evidence

##### Notes

###### Brightness binding

Twelve brightness test probes using 15, 30 or 255 cover the private one-byte
builder, not additional public brightness levels. Public brightness remains
integral 1–6 with off as a separate action.

###### Ownership, boundaries and validation

- Operations, subscriptions, reads and delayed callbacks must remain bound to
  the original address and connection/profile generation. Teardown, disconnect
  and selection changes cancel owned work and attempt required cleanup while the
  original connection is available.
- The app's stale callback/state-transfer bugs are not implementation targets;
  their bed controls are still offered.
- Nordic DFU payload/catalog/download/bond handling, Wi-Fi, handset
  permissions, licensing and navigation are product/host boundaries.
  Firmware-update activity still invalidates normal roles and control
  admission. No PIN, bond removal, unproved capability query or OTA retry is
  introduced.

###### Analysis provenance

Based on AdjustableM5X4 1.0.1 (`com.starcode.abm5_4`).

### eShine

**App:** [Eshine Sleep](https://play.google.com/store/apps/details?id=com.okin.eshine) 1.2.0 (24), `com.okin.eshine`

**Status:** Partly tested (E3000 / E3100; E2000, E3101G and E5000 are hardware unverified)

E3000 / E3100 was tested on two beds in [discussion #1011](https://github.com/kristofferR/ha-adjustable-bed/discussions/1011):
movement, presets, the under-bed lights, massage and the alarm sensor work.
Combining the two beds was not tried.

One profile per product selector in the app: E2000 (`eshine_e2000`),
E3000/E3100 (`eshine_e30003100`, one selector), E3101G (`eshine_e3101g`) and E5000 (`eshine_e5000`). They
share the app's key table, timing, clock and alarm, and differ in the keys they
expose. The [E6000 app profile](richmat.md#eshine) uses a different app and controller.

#### Setup

Select **eShine app (E2000)**, **eShine app (E3000 / E3100)**,
**eShine app (E3101G)** or **eShine app (E5000)** to match the product in the app.
The name and service are shared by several models. The app accepts a
case-sensitive `Smartbed` substring anywhere in a device
name. `Smartbed` advertisements offer an app candidate; they never select the
product. Identical names at different addresses remain separate devices.
Automatic discovery uses the existing advertised Nordic UART service registration.
HA rejects leading-wildcard name matchers, so a name-only advertisement with
`Smartbed` in the middle of its name remains available through **Add integration**
and the manual scan. No guessed name prefix or default product is substituted.
The app search hint does not question an already matching receiver profile.

Generic motor count, massage opt-in and refresh delay are owned by this profile.
The pulse count bounds an ordinary HA press; sustained actions accept a duration.
Single-address pairing is unavailable. For two independent addresses, configure
each side's own product before combining them using HA's existing paired setup.

##### eShine GATT roles and write mode

The profile uses the Nordic UART service, write and notify roles in
[Transports](#transports). Both exact characteristic roles are required; a shared
UART service does not prove that this app profile is appropriate. Writes go
without response, and the write characteristic must advertise that property. The
receive characteristic may notify or indicate; HA/Bleak manages its CCCD. There
is no app-specific authentication, bond request or startup handshake.

Frames are direct 2-byte requests, 7-byte key frames and 9-byte clock and alarm
writes, with no added header, checksum, encryption, sequence or terminator.
Dynamic clock fields use their low eight bits.

#### Controls

| Feature | E2000 | E3000 / E3100 | E3101G | E5000 |
|---------|-------|---------------|--------|-------|
| Motor Control | ✅ Head, Foot | ✅ Head, Foot | ✅ Head, Foot | ✅ Head, Foot, Head Tilt |
| Position Feedback | ❌ | ❌ | ❌ | ❌ |
| Named Presets | ✅ Flat, Zero Gravity, Anti Snore, Reading, Watch TV | ✅ Same | ✅ Flat, Zero Gravity, Anti Snore | ✅ Same as E2000 |
| Flat + Zero Gravity chord | ✅ | ✅ | ✅ | ✅ |
| Numbered Memory Slots | ❌ | ❌ | ✅ One | ❌ |
| Massage | ❌ | ✅ On/off, separate strengths, wave, timer | ❌ | ✅ On/off, separate strengths, wave, timer |
| Night Light | ❌ | ✅ Held toggle and feedback | ✅ Same | ✅ Same |
| Local Clock / Alarm | ✅ Zero Gravity / Flat | ✅ Zero Gravity / Flat / Massage | ✅ Zero Gravity / Flat | ✅ Zero Gravity / Flat / Massage |
| Single-address Split / Coupling | ❌ | ❌ | ❌ | ❌ |
| HA two-address pair | ✅ Independent sides | ✅ Independent sides | ✅ Independent sides | ✅ Independent sides |
| Hold until release | ✅ [Renewable](../SERVICES.md#renewable-holds), 300 ms refresh and STOP 200 ms after the lease ends | ✅ Same | ✅ Same | ✅ Same |

Every control sends a row of the [eShine keys](#eshine-keys) table; the Profiles
column lists the products that expose it.

| Controls | Keys | Behavior |
|---|---|---|
| Head, Foot, Head Tilt (E5000) | `head_*`, `feet_*`, `pillow_*` | Held |
| Flat, Zero Gravity, Anti Snore, Reading, Watch TV | `flat`, `zero_g`, `anti_snore`, `reading`, `tv` | Held |
| Flat + Zero Gravity chord | `flat_zero_g` | Held |
| Memory (E3101G) | `memory_1` | Short hold to recall, confirmed sustained hold to save |
| Night Light | `light` | Held toggle, then a state query |
| Massage on, off | `massage_on`, `massage_off` | One write, then a state query |
| Head and Foot strength, timer | `massage_head_strength`, `massage_foot_strength`, `massage_timer` | One increment or cycle, then a state query |
| Massage wave | `massage_wave` | One increment, only while massage is reported on |
| STOP | `stop` | Releases the held key. On E2000, E3000/E3100 and E5000, HA uses Head up followed by STOP to interrupt a running preset. |

| Request | Bytes | Description |
|---|---|---|
| `query_state` | `00 B0` | Query massage and light state |
| `query_alarm` | `00 C0` | Query alarm |
| `disable_alarm` | `07 05 00 00 00 00 00 00 00` | Disable the local alarm |

Massage and alarm sensors expose the complete received state as attributes; the
card includes them in its existing massage and utility sections. A **Refresh
bed state** button (diagnostic, disabled by default) and separate strength and
timer cycle buttons are also exposed. The **Set bed clock** action
(`adjustable_bed.sync_clock`) sets the clock. There are no angles, positions, battery or firmware and
device-information parsers.

##### eShine sustained presets and chord

Use `adjustable_bed.hold_control` with `flat`, `zero_g`, `anti_snore`, `reading`,
`tv` or `flat_zero_g` when the product offers that control. The ordinary preset
buttons use a bounded pulse window. The app's 5.5-second messages confirm that a
gesture reached its duration. Firmware saving or reset is unverified.

On E3101G, **Memory** recalls slot 1. The recall button, `adjustable_bed.goto_preset`
and `hold_control` with `memory_1` bound a recall to five seconds plus release.
**Save memory** requires confirmation. In an automation, call
`adjustable_bed.save_preset` with `preset: 1` and `confirmed: true`. This holds
the same key for 5.5 seconds, then releases it. The bed provides no separate
write acknowledgment or read-back of the saved position.

#### Timing

Hold refresh and release are in the [hold and release timing](#hold-and-release-timing)
table; the rest of the app's sequences:

| Operation | Timing |
|-----------|--------|
| Held movement, presets, chord and Night Light | Immediate write, refresh every 300 ms while held |
| Release / STOP | Captured literal after 200 ms, with uncancelled cleanup to original session |
| Night Light state refresh | 100 ms after the STOP write completes |
| Massage increment/on/off | One write, query after 50 ms, no movement STOP |
| Light on/off, massage toggle and wave after a reconnect | Query state first, wait up to 2 s for the reply (a Home Assistant bound) |
| Clock | Wait 100 ms, clock write, alarm query after 200 ms |
| Alarm enable | Set, wait 200 ms, query then set, wait 200 ms, query |
| Connect | Subscribe once, query massage/light, wait 200 ms, query alarm |

HA serializes operations and bounds held controls to at most 60 seconds.
A cancelled press drains its release on the starting connection. If that
connection stays open after a failed STOP, a new press first retries the
release. A replacement connection starts with fresh controls. These are
requested write timings.

STOP can preempt the status request that follows a Night Light release.
If the release write fails, the next on/off action retries STOP on the same
connection before querying the light. A light press clears its cached value
for on/off decisions. Reports that arrive during the next status write are
held until that write succeeds on the same link. A failed or cancelled write
leaves the next on/off action waiting for a fresh report.

#### Notifications

The profile parses its own replies (`beds/eshine_okin/protocol.py`).

| Header | Fields |
|--------|--------|
| `a5 0b 0e` | Seconds=`d4*256+d5`; timer index=ceil(seconds/600); wave=`d6-1`; Head uses `d7&15`, Foot uses unmasked `d8`; each strength=`v%3+v//3+(v>1)`; light is on exactly when `d13==1` |
| `a5 0c 0e` | Weekday mask `d4`, action `d5`, hour `d6`, minute `d7`, enabled `d9`; enabled1 with all four preceding fields zero means off; other nonzero enabled means on |

Timer indexes 1/2/3 correspond to the app's 10/20/30-minute indicators. Reported
values remain unclamped, including wave -1, Head6, Foot86/87 or timer 110. Disabled
massage zeroes its displayed wave/strengths while preserving raw observations.
Alarm actions map 1/9/8 to Zero Gravity/Flat/Massage; unknown action is reported as
unknown. Overflow hours/minutes normalize in the local reference date; raw fields
remain available. Received actions never enable additional product capabilities.
E3101G uses the light field and reports alarm state independently.

HA ignores incomplete or unknown notifications atomically. In particular, the
app's unknown `fe 16` marker is not treated as a fragmentation format and
cannot suppress the next valid delivery. State is invalidated on disconnect.

#### Services

##### eShine clock and alarms

| Command | Bytes | Description |
|---------|-------|-------------|
| Local clock | `07 04 YY MM DD WW hh mm ss` | Year minus 2000; weekday Monday=1 through Sunday=7 |
| Enable alarm | `07 05 days action hh mm 00 01 01` | `days` is one next-occurrence day bit, Sunday bit0 |
| Alarm action | `01` / `09` / `08` | Zero Gravity / Flat / Massage. E2000 and E3101G offer Zero Gravity and Flat. |

`adjustable_bed.set_alarm` accepts `enabled`, minute-precision `time` and
`wake_action` (`zero_g`, `flat`, `massage`). A time at or before now selects tomorrow.
An enabled alarm synchronizes the local clock first. Setting writes the same
snapshot twice with a query between them and after them, spaced 200 ms. Disabling
writes the nine-byte zero form and queries after 200 ms. No arbitrary weekday
schedule, massage intensity or alarm slot is inferred.

```yaml
action: adjustable_bed.set_alarm
data:
  device_id: YOUR_DEVICE_ID
  enabled: true
  time: "07:00:00"
  wake_action: zero_g
```

#### Evidence

Based on Eshine Sleep 1.2.0 (24). The key, request, clock and alarm frames are in
`tests/okin_nframe_vectors.py`.

- Not yet tested on hardware, including what STOP stops and whether a long-hold
  preset save is kept. Do not assume either from beds that share this transport.
- Wi-Fi, cloud, account and firmware update features are not supported.

###### eShine analysis provenance

Based on Eshine Sleep 1.2.0 (`com.okin.eshine`).

### Okin CST

**Apps:** the Rize, MFirm 900, Support and Nectar Motion apps in [Apps](#apps)

**Status:** Partly tested (the MFirm 900 - O profile and Okin CST movement; the other app profiles need testing)

The MFirm 900 - O profile works on a CB3633A in [#501](https://github.com/kristofferR/ha-adjustable-bed/issues/501). Okin CST movement worked on an MFirm 900-O, a Jordan's Serenity bed and a Nectar Premium in [#365](https://github.com/kristofferR/ha-adjustable-bed/issues/365), [#573](https://github.com/kristofferR/ha-adjustable-bed/issues/573) and [#605](https://github.com/kristofferR/ha-adjustable-bed/issues/605).

**Android:** all ten analyzed packages are Android apps, listed under
[Analysis provenance](#cst-analysis-provenance).

#### Setup

##### Known models

- Mattress Firm 900-O / MFirm 900-O and Rize MF900
- Rize Sanctuary, Resident, Aviada, Bob, and Contempo
- Rize II Carefree and Rize II Clarity
- Support
- Nectar Motion using the Nectar Move app profile
- Bluetooth names vary; some report as `OKIN-XXXXXX`

##### Choosing the app

Choose the **Rize and Jordan's apps (and other Okin apps) · Okin** row, or the
same name when discovery asks which Okin protocol the bed uses. Setup then asks the
[Okin question](#home-assistant-setup) with the CST apps first, for example
**Resident Adjustable Bed app (Rize Resident)**, because **Keep the detected or saved controls** keeps the
MF900 profile rather than detecting the product. The Nectar Move app has its
own **Nectar Move · Okin** row, which answers the question itself.

##### Protocol Details

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b` (standard OKIN)
**Write Characteristic:** `62741525-...`
**Notify Characteristic:** `62741625-...`
**Format:** 14-byte command with two separate 32-bit fields

###### Packet Format

```text
[0x0C, 0x02, primary[4], secondary[4], 0x00, 0x00, 0x00, 0x00]
```

- **Primary field** (bytes 2-5): Head, foot, and lumbar motor control plus
  presets, memory-save chords, light toggle, massage stop, and intensity
- **Secondary field** (bytes 6-9): Discrete light on/off and massage wave modes
- Each field is a big-endian 32-bit value; unused fields are zero.

Field placement is app-specific. Do not assume all presets, lights, or massage
commands use the secondary field.

###### Write Mode

The accepted Android app does not set a numeric write type; it leaves the write
characteristic at its runtime default. Home Assistant retains its existing
write-with-response integration policy. The apps do not show
the receiver's effective write mode or required characteristic properties, so
the effective hardware behavior is deferred for real-user validation.

##### Pairing

The captured MFirm receiver gates its reads and notification characteristics
(including Device Information) behind an OS-level Bluetooth **bond**. The OS
negotiates the bond automatically when a client accesses one of those encrypted
characteristics.

- Pairing is "Just Works": **no PIN** and **no dedicated Bluetooth pairing button**.
- Before bonding, those characteristics return GATT `error=5` "Insufficient
  authentication". The command characteristic (`62741525-...`) itself was
  readable unbonded, but the integration still establishes the bond so the
  connection matches the official app's full GATT session.

**To enter pairing mode, power-cycle the control box:** unplug it for ~30 seconds,
then plug it back in. The status light blinks blue, then turns green after ~20 s;
that window is when the base accepts a new bond. Some models instead use the
under-bed lamp/light button (hold until it blinks blue). The physical "Pair"/"Learn"
button found on some OKIN control boxes only syncs the **RF remote**, not Bluetooth.

The integration requests `pair=True` automatically and verifies the bond after
connecting. If the link connected but did not bond, it clears its cached bond
state, re-pairs on the next attempt, and surfaces a **"Bluetooth pairing required"**
repair with a guided **Fix** button. ESPHome Bluetooth proxies can pair only on
ESPHome ≥ 2024.3.0; a local adapter near the bed is the most reliable for the
first bond.

Nectar Move's app has no app-issued bond request or authentication
gate, so its profile skips proactive pairing. Home Assistant still routes an
actual GATT authentication failure through the existing bond-recovery repair.
That repair, with its **Pair Now** action, stays until a later connection
succeeds. This does not change pairing policy for other CST profiles.

##### Detection / Setup

| Signal | Value |
|--------|-------|
| Service UUID | `62741523-52f9-8864-b1ab-3b3a8d65950b` (standard OKIN) |
| Name patterns | Varies (shared UUID requires disambiguation; some report as `OKIN-XXXXXX`) |
| Connected GATT hint | CSS `90311623-...` plus Nordic DFU `00001530-...` is ambiguous and requires another identity signal |
| BLE Pairing | Required for most profiles; Nectar Move does not proactively request a bond |

- Manual selection may be needed since the service UUID is shared with other Okin protocols.
- The shared UUID and the official apps' common `OKIN-*` name filter do not
  distinguish the nine product layouts. Choose the matching app or product in
  the Okin question, in setup or in **Reconfigure**. Automatic preserves the MF900 profile for existing
  entries.
- Do not choose CST solely because diagnostics show both the CSS and Nordic DFU
  services. That connected GATT signature is also exposed by RF ECO BT stair
  actuators and by OKIMAT drives used with FurniMove (#555). Device Information
  model `MEGAMAT MBZ` identifies RF ECO BT. Choose CST only when the known base
  or app identity corroborates the CST protocol. The integration never selects
  CST automatically from GATT; a CST entry whose drive reports an `OKIMAT` model
  is offered a [repair](furnimove.md#repairing-existing-configurations).
- Do not select CST for `LP BED...` receivers. LP Control 2.9.0 identifies those
  as its Okin profile and sends 6-byte commands, even when the receiver also
  exposes CSS and Nordic DFU services. See [Leggett & Platt](leggett-platt.md).
- **Nectar Move** is opt-in; see [Nectar Move profile](#nectar-move-profile).

##### Product Profiles

| Variant | Motors | Presets beyond Flat | Programmable memories | Massage | Light |
|---|---|---|---:|---|---|
| Sanctuary | Head, foot | Anti-snore, lounge, Zero-G | 2 | Head/foot intensity, 3 waves, full-body start, off | Toggle and discrete on/off |
| Resident | Head, foot | Anti-snore, lounge, Zero-G, incline | 4, including `M` | Head/foot intensity, 3 waves, timer step, off | None in the shipped UI |
| Aviada | Head, foot, lumbar | Anti-snore, lounge, Zero-G, incline | 3 | Global intensity, 3 waves, off | Toggle and discrete on/off |
| Bob | Head, foot | Anti-snore, lounge, Zero-G | 2 | Head/foot intensity, 3 waves, full-body start, off | Toggle and discrete on/off |
| Contempo | Head, foot, lumbar | Anti-snore, lounge, Zero-G, incline | 3 | Global intensity, 3 waves, off | Toggle and discrete on/off |
| Carefree | Head, foot | Anti-snore, Zero-G | 1 | None | Toggle and discrete on/off |
| Clarity II | Head, foot | Anti-snore, lounge, Zero-G, incline | 3 | Global intensity, 3 waves, off | Toggle and discrete on/off |
| MF900 | Head, foot, lumbar | Anti-snore, lounge, Zero-G, incline | 3 | Global intensity, 3 waves, off | Toggle and discrete on/off |
| Support | Head, foot, lumbar | Anti-snore, lounge, Zero-G, incline | 3 | Head/foot intensity, 3 waves, off | Toggle and discrete on/off |
| Nectar Move | Head, feet (app axes; physical semantics unverified) | Anti, Zero Gravity, Reading | 2: Zero Gravity, Reading | Increase only | Toggle only |

The zoned decrease frames are not interchangeable. Bob routes both zone-down
commands through both CST fields, Support routes foot-down through only the
secondary field, and Sanctuary/Resident use only the primary field. Selecting
the product profile is therefore required for safe zoned massage controls.

###### Nectar Move profile

Choose **Nectar Move** in the Okin question, in setup or in Reconfigure. No shared OKIN
name, UUID, or Device Information result selects it. The profile is opt-in and
keeps the other CST application profiles unchanged.

- **Axes:** two, labelled Head and Feet. Those are app-control labels; the
  receiver's physical actuator semantics have not been verified. Position
  feedback is not supported.
- **Presets:** Flat, Anti, Zero Gravity, and Reading. The two saveable slots are
  Zero Gravity and Reading. Reading has its own stable entity name and does not
  rename Lounge in other profiles.
- **Light:** under-bed lighting is an assumed-state toggle only.
- **Massage:** one combined intensity-increase button. It has no decrease, off,
  start/toggle, head/foot, wave, timer, level, or state action.
- **Save response:** see [Notifications](#notifications-6).
- **Write mode:** the Android app leaves the write characteristic's write type at
  its runtime default; the integration keeps its write-with-response policy
  (see [Write Mode](#write-mode-3)).

Hardware checks remain deferred:
effective write behavior, physical axis and preset meaning, notification byte
meaning, and receiver repeat/STOP semantics. They are not implementation work.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head and foot; lumbar on Aviada, Contempo, MF900 and Support |
| Position Feedback | ❌ (no decoded motor positions) |
| Memory Presets | ✅ (one to four programmable preset memories, per profile) |
| Massage | ⚠️ Per profile: global or head/foot intensity, three wave modes, off; increase only on Nectar Move; none on Carefree |
| Under-bed Lights | ✅ Every profile except Resident (toggle only on Nectar Move) |
| Flat / Zero-G / Anti-Snore | ✅ |
| Lounge / Incline (TV) / Reading | ⚠️ Per profile |
| BLE Pairing | ⚠️ Required for most profiles; Nectar Move does not proactively request a bond |

##### Commands

###### Motor Control (primary field)

| Command | Value | Description |
|---------|-------|-------------|
| Stop | `0x00000000` | All-zero frame (also the release) |
| Head Up | `0x00000001` | Raise head |
| Head Down | `0x00000002` | Lower head |
| Foot Up | `0x00000004` | Raise foot |
| Foot Down | `0x00000008` | Lower foot |
| Lumbar Up | `0x00000010` | Raise lumbar (lumbar profiles only) |
| Lumbar Down | `0x00000020` | Lower lumbar (lumbar profiles only) |

Multiple motor bits can be OR'd together for simultaneous movement.

###### Presets and Memory (primary field)

| Command | Value | Description |
|---------|-------|-------------|
| Flat | `0x08000000` | Flat |
| Zero-G | `0x00001000` | Zero-G recall |
| Lounge | `0x00002000` | Lounge recall (Reading on Nectar Move) |
| Incline / TV | `0x00004000` | Incline recall |
| Anti-snore | `0x00008000` | Anti-snore |
| Memory `M` | `0x00010000` | Resident's fourth memory recall |
| Save Zero-G | `0x08001000` | Flat + Zero-G chord |
| Save Lounge | `0x08002000` | Flat + Lounge chord (Save Reading on Nectar Move) |
| Save Incline | `0x08004000` | Flat + Incline chord |
| Save `M` | `0x08010000` | Flat + `M` chord (Resident) |

###### Memory Slots

The MFirm app treats Zero-G, Incline, and Lounge as user-programmable preset
memories. Home Assistant exposes those as numbered memory slots:

| HA Memory Slot | MFirm App Memory |
|----------------|------------------|
| Memory 1 | Zero-G |
| Memory 2 | Incline |
| Memory 3 | Lounge |

Other product variants expose only their app's slots. Resident
adds a fourth `M` slot; Sanctuary and Bob expose Zero-G and Lounge; Carefree
exposes only Zero-G. The other profiles use the three MF900 mappings above.

###### Lights

| Command | Field | Value | Description |
|---------|-------|-------|-------------|
| Light Toggle | Primary | `0x00020000` | Toggle under-bed light |
| Light On | Secondary | `0x00000040` | Discrete on |
| Light Off | Secondary | `0x00000080` | Discrete off |

###### Massage

| Command | Field | Value | Description |
|---------|-------|-------|-------------|
| Massage Off | Primary | `0x02000000` | Stop massage |
| Massage All + | Primary | `0x00000C00` | Global intensity up |
| Massage All - | Primary | `0x01800000` | Global intensity down |
| Massage Wave 1 | Secondary | `0x00080000` | Wave mode 1 |
| Massage Wave 2 | Secondary | `0x00100000` | Wave mode 2 |
| Massage Wave 3 | Secondary | `0x00200000` | Wave mode 3 |

###### Product-specific massage fields

| Product | Action | Primary | Secondary |
|---|---|---:|---:|
| Sanctuary, Resident | Head + | `0x00000800` | `0x00000000` |
| Sanctuary, Resident | Head - | `0x00800000` | `0x00000000` |
| Sanctuary, Resident | Foot + | `0x00000400` | `0x00000000` |
| Sanctuary, Resident | Foot - | `0x01000000` | `0x00000000` |
| Bob | Head - | `0x00800000` | `0x00800000` |
| Bob | Foot - | `0x01000000` | `0x01000000` |
| Support | Head - | `0x00800000` | `0x00800000` |
| Support | Foot - | `0x00000000` | `0x01000000` |
| Sanctuary, Bob | Full-body massage | `0x00000000` | `0x00000100` |
| Resident | Timer step | `0x00000200` | `0x00000000` |

Bob and Support use the same primary-only zone-increase fields as Sanctuary and
Resident. Every product with massage uses the shared wave and massage-off
fields above.

#### Timing

##### CST command timing

###### Rize and support app profiles

- The Android app sends the active command immediately and every 100 ms while a
  button is held.
- On release it sends the all-zero STOP frame twice, at +100 ms and +200 ms.
- For one-shot voice actions such as presets, lights, and massage, the app
  streams for 500 ms before the same delayed STOP cleanup. Home Assistant uses
  that fixed one-shot cadence for button entities and keeps motor movement
  duration configurable.

###### Nectar Move

- Nectar Move uses the same 100 ms held-command refresh and delayed STOP pair,
  but its app also repeats every other action only while held.
- Home Assistant movement commands are finite, so each one refreshes the axis
  at the app's 100 ms interval for the configured **Movement per tap**
  (default 10, about one second), then sends the STOP pair.
- The card's hold loop re-issues movements while a control stays pressed, and a
  STOP or replacement command ends the refresh early with the same release.
- Stateless preset, save, light, and massage buttons send one selected frame,
  then STOP at +100 ms and +200 ms as a bounded Home Assistant tap mapping.

#### Notifications

##### Notifications

- The app subscribes to the notify characteristic (`62741625-...`) but only
  watches byte 10 for a generic change; it does not decode motor positions.
- **Nectar Move:** notification byte 10 is tracked only while a memory save is
  pending. A changed signed byte emits the `Memory save response observed`
  diagnostic. That signal is not proof that a physical memory was stored, and
  no position or device state is inferred from the byte.

#### Evidence

##### Notes

###### Relationship to Other Okin Protocols

Many command values match Okimat/Okin UUID values. CST differs in packet framing
and in which 32-bit field carries each remote action.

> [!WARNING]
> Earlier versions of this page listed Head Tilt `0x00000010`/`0x00000020`,
> Lumbar `0x00000040`/`0x00000080`, a Massage Toggle `0x04000000`, a position
> notify characteristic `62741524-...` and Okimat-style position feedback. The
> apps and the current controller use Lumbar
> `0x00000010`/`0x00000020`, have no tilt axis or `0x04000000` command, and
> decode no positions.

###### CST analysis provenance

Based on nine Rize and support apps: `com.okin.bedding.rizeSanctuary`,
`rizeResident`, `rizeaviada`, `rizebob`, `rizeiicarefree` and `rizeiiclarity`
1.0.1, `rizecontempo` 1.0.2, `rizemf900` 1.1.2 and `com.okin.bedding.support`
1.0.4, plus Nectar Move 1.0.1 (`com.okin.bedding.nectarmotion`). The protocol
was first reverse-engineered from `CSTProtocol.java` in the Rize MF900 and
Nectar Motion apps.

### Independence (Customatic Demo)

**App:** Independence 1.1.0 (5), `com.okin.bedding.customaticdemo`

**Status:** Not yet tested

#### Setup

[Choose **Independence app**](../CONFIGURATION.md) in setup.
The app accepts Bluetooth device names beginning with `okin`, ignoring case.
This prefix can suggest the profile. Select the app explicitly because the
same prefix and service are shared with other Okin receivers.

##### Protocol Details

| Role | UUID |
| --- | --- |
| CST service | `62741523-52f9-8864-b1ab-3b3a8d65950b` |
| Write | `62741525-52f9-8864-b1ab-3b3a8d65950b` |
| Notify | `62741625-52f9-8864-b1ab-3b3a8d65950b` |
| Optional manufacturer read | `00002a29-0000-1000-8000-00805f9b34fb` in Device Information |

Home Assistant requires the exact command and notification roles in the CST
service. It prefers writes with response when the characteristic advertises
`write`, with a fallback to `write-without-response` if advertised. The app
uses Android's default characteristic write type. The physical ATT mode has
yet to be verified.

The integration subscribes before sending the status query 300 ms later.
It reads Device Information Manufacturer Name once per connection when the
characteristic is readable, about one second after startup. Manufacturer
identifies the device in Home Assistant. The controls are fixed for this
profile. No app PIN or authentication handshake is required.

#### Controls

##### Apps

| App | Profile | Hardware |
| --- | --- | --- |
| Independence 1.1.0 (5) | `customatic_demo` | Unverified |

##### Features

| Feature | Support |
| --- | --- |
| Movement | Head, foot and seat up/down, turn left/right, bed-wide STOP |
| Automatic positions | Flat and sitting up |
| Lighting | Toggle, automatic mode and timer cycle |
| Reports | Light timer duration, reported demo mode and bed problem |
| Display demo | One confirmed sitting-up and flat cycle |
| Position feedback, memory and massage | None |

For the Rotation cover, Open turns left and Close turns right. The app's
All Up and All Down controls move the seat. These are logical controls.

##### Commands

<!-- generated:customatic-demo-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Frame |
|---|---|
| Head up | `0C 02 00 00 00 01 00 00 00 00 00 00 00 00` |
| Head down | `0C 02 00 00 00 02 00 00 00 00 00 00 00 00` |
| Foot up | `0C 02 00 00 00 04 00 00 00 00 00 00 00 00` |
| Foot down | `0C 02 00 00 00 08 00 00 00 00 00 00 00 00` |
| Turn left | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| Turn right | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| Seat up | `0C 02 00 00 00 40 00 00 00 00 00 00 00 00` |
| Seat down | `0C 02 00 00 00 80 00 00 00 00 00 00 00 00` |
| Automatic flat | `0C 02 00 10 00 00 00 00 00 00 00 00 00 00` |
| Automatic sitting up | `0C 02 00 08 00 00 00 00 00 00 00 00 00 00` |
| Under-bed light toggle | `0C 02 00 02 00 00 00 00 00 00 00 00 00 00` |
| Automatic under-bed light | `0C 02 40 00 00 00 00 00 00 00 00 00 00 00` |
| Cycle under-bed light timer | `0C 02 00 00 02 00 00 00 00 00 00 00 00 00` |
| Neutral release / STOP | `0C 02 00 00 00 00 00 00 00 00 00 00 00 00` |
| Demo status query | `04 04 00 00 00 00` |

Held controls refresh every 100 ms. The first neutral attempt is 100 ms after
release, followed by the second 100 ms later.
<!-- /generated -->

Ordinary motion buttons use the configured pulse count. Card holds and
`adjustable_bed.hold_control` refresh the selected control until release, STOP
or expiry. Preset and light taps send one control frame before the two
neutral attempts. Neutral applies to the entire physical receiver. Flat and
Sitting up run on after it; see [Demo and STOP](#demo-and-stop).

A status notification of at least 14 bytes reports the light timer in byte 10
(`1` = 2 min, `2` = 3 min, `3` = 5 min). Other values clear the reading.
Bytes 11 and 12, plus 14 and 15 when both are present, indicate a problem when
any is nonzero. Byte 13 values `1` and `3` indicate reported demo mode. The
mode sensor reflects the receiver's notification. The status sensors clear
when the BLE session ends. Enable the diagnostic **Bed problem** sensor
if you want to see the reported problem state.

##### Demo and STOP

Run `adjustable_bed.customatic_demo_run` for one physical receiver with
**Confirm bed movement** enabled. Remain with the bed. The action holds
sitting up for 300 ms, releases with the neutral pair and starts flat two
minutes after sitting up began. Flat also holds for 300 ms and releases.
The press deadline bounds in-flight movement writes. Each neutral attempt
has its own five-second transport timeout, so a stalled first attempt leaves
time for the second. A failed or overrun phase ends the demo.

The bed goes flat or sits up by itself after the key's release: the app's demo
presses each key for 300 ms and gives the movement two minutes. The neutral pair
does not end it. The app's STOP button sends Head up once, then the neutral pair
200 and 300 ms later. Home Assistant's STOP does the same for two minutes after
Flat or Sitting up, unless a motor button was used since. Otherwise STOP sends
neutral only. This follows from the app; no bed has confirmed it. A bed that has
already arrived may lift the head slightly. Letting go of a held Flat sends
neutral only, so it runs on.

STOP or a replacement movement during the demo's pause ends the movement on
the original link before a sequential pair can release it. On either public
STOP route, the pair reserves STOP before yielding and the Flat write checks
that no STOP has intervened. If that fails, sequential teardown waits for the
admitted same-link fallback to finish. Link loss, a reported problem or a
demo-mode off transition ends the demo. A status abort during a press ends its
movement refreshes and releases with the neutral pair.

##### Analysis provenance

Based on Independence (`com.okin.bedding.customaticdemo`) 1.1.0 (5).
A hardware capture is needed for the characteristic properties, ATT write mode,
release behavior and the actual effects of the four logical movement controls.

### Jordan's Serenity

**App:** [Jordan's Serenity](https://play.google.com/store/apps/details?id=com.okin.bedding.serenity) 1.0.1 (code 2), `com.okin.bedding.serenity`

**Status:** Not yet tested

#### Setup

##### Known models

- Beds controlled with the Jordan's Serenity app (Android package `com.okin.bedding.serenity`)
- OKIN receivers; their Bluetooth names (lowercase form starting with `okin`) are shared with other apps
- Sibling apps on the same controller core, each with its own action table:
  [Jordan's Tranquil](#jordans-tranquil) and the [Customatic Z-Series](#customatic-z-series)

##### Protocol Details

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b`
**Write Characteristic:** `62741525-52f9-8864-b1ab-3b3a8d65950b`
**Notify Characteristic:** `62741625-52f9-8864-b1ab-3b3a8d65950b`
**Manufacturer Read:** service `0000180a-0000-1000-8000-00805f9b34fb`, characteristic `00002a29-0000-1000-8000-00805f9b34fb`
**Format:** 14-byte CST frame: `0c 02`, a 32-bit primary field and a 32-bit
secondary field (both big-endian), then four zero bytes

###### Packet Format

```text
[0x0C, 0x02, primary(4, big-endian), secondary(4, big-endian), 0x00, 0x00, 0x00, 0x00]
```

- No normal checksum, encryption, side selector, or authentication packet.
- The existing CST builder is reused because its bytes are equivalent; another
  product's capabilities are not inherited.
- Examples: Head up `0c 02 00 00 00 01 00 00 00 00 00 00 00 00`, Wave 1
  `0c 02 00 00 00 00 00 08 00 00 00 00 00 00`, Release/Stop is `0c 02` plus
  twelve zero bytes.

###### Write Mode

- The Android app leaves its characteristic write type unchanged, so the runtime
  ATT mode is unknown.
- HA validates the command role and prefers acknowledged writes when `write` is
  advertised, otherwise using `write-without-response`. This is a host policy,
  not a recovered fixed Android write mode.
- Notifications require the exact notify role and remain subscribed with angle
  sensing disabled. Bleak handles the notification CCCD.

##### Detection / Setup

- Select **Serenity, Tranquil and Restful apps · Jordan's** manually and answer **Jordan's
  Serenity app**. Shared OKIN advertisements or GATT UUIDs
  do not identify this app.
- Initial app discovery scans without a service filter and accepts names whose
  lowercase form starts with `okin`. This shared prefix cannot select Serenity.
- The app always selects CSTProtocol and the Z280 remote/massage screen pair.
  Persisted bed-type settings do not change that selection.
- Manufacturer values, including CST13/CST14, never select a protocol and always
  leave alarm controls disabled. Existing CST product profiles are separate.
- The app has no PIN, bonding or pairing step.

##### Home Assistant setup

Choose the **Serenity, Tranquil and Restful apps · Jordan's** row, then **Jordan's Serenity app**, for the profile based on `com.okin.bedding.serenity` 1.0.1 (2). Shared OKIN discovery and GATT UUIDs do not identify this app profile. The two named main axes use Head and Feet; additional actuator controls retain literal selector 4/5 names because app touch and voice labels disagree. Setup hides motor-count and pulse-delay fields: the app has two named axes, the additional selectors and a fixed 100 ms refresh interval. The internal named-axis count does not claim a physical actuator count. Status notifications remain active when angle sensing is disabled; this profile reports no motor position.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head/back and foot/legs covers; lumbar and head tilt buttons |
| Position Feedback | ❌ |
| Memory Presets | ✅ (M1, M2; plus Save Zero Gravity and Save TV) |
| Presets | ✅ Flat, Zero Gravity, TV, Leisure (exposed through Lounge), Anti-Snore |
| Massage | ✅ (head/foot/mode/timer cycles, toggle, off, Wave 1-3) |
| Lights | ✅ (native toggle, assumed-state on/off **Under-bed lights** light; no RGB or brightness) |
| Alarms | ❌ (alarm replies are parsed as diagnostic state only) |
| Diagnostic state | ✅ (manufacturer, status code, massage timer, save event, alarm reply) |

##### App commands

Values occupy the primary field unless a secondary value is listed. The
held-control service (`hold_control`) uses these exact `control` values.

###### Motor Control

| Command | `control` | Primary | Secondary |
|---------|-----------|--------:|----------:|
| Head/back up, down | `head_up`, `head_down` | `0x1`, `0x2` | 0 |
| Foot/legs up, down | `foot_up`, `foot_down` | `0x4`, `0x8` | 0 |
| Remote Selector 4 up, down | `selector_4_up`, `selector_4_down` | `0x10`, `0x20` | 0 |
| Remote Selector 5 up, down | `selector_5_up`, `selector_5_down` | `0x40`, `0x80` | 0 |
| Release/Stop | | 0 | 0 |

Selector 4 is the lumbar support (**Lumbar up/down**) and selector 5 tilts the
pillow end (**Head tilt up/down**). The app's lumbar button and voice word both
send selector 4, and its H TILT button and voice word both send selector 5. Only the
names of two functions inside the app are the other way round. Only the head and feet
controls create covers. All covers share the global scheduler resource because
every release zeros the whole command.

###### Presets

| Command | `control` | Primary | Secondary |
|---------|-----------|--------:|----------:|
| Flat | `flat` | `0x08000000` | 0 |
| Zero Gravity | `zero_g` | `0x1000` | 0 |
| TV | `tv` | `0x4000` | 0 |
| Leisure, exposed through Lounge | `leisure` | `0x2000` | 0 |
| Anti-Snore | `anti_snore` | `0x8000` | 0 |

###### Memory

| Command | `control` | Primary | Secondary |
|---------|-----------|--------:|----------:|
| M1, M2 | `memory_1`, `memory_2` | `0x10000`, `0x40000` | 0 |
| Save Zero Gravity | `save_zero_g` | `0x08001000` | 0 |
| Save M1, Save M2 | `save_memory_1`, `save_memory_2` | `0x08010000`, `0x08040000` | 0 |
| Save TV | `save_tv` | `0x08004000` | 0 |

- Only M1 and M2 are numbered memory slots. Separate Save Zero Gravity and Save
  TV buttons keep the app's Flat+preset chords.
- Save buttons hold for five seconds, matching the bound app help gesture.
  Frames begin immediately; the app has no five-second command gate or storage
  acknowledgement.
- The held action service permits longer holds without assuming a storage
  acknowledgement.

###### Massage

| Command | `control` | Primary | Secondary |
|---------|-----------|--------:|----------:|
| Head massage cycle | `massage_head_cycle` | `0x800` | 0 |
| Foot massage cycle | `massage_foot_cycle` | `0x400` | 0 |
| Massage mode cycle | `massage_mode_cycle` | `0x10000000` | 0 |
| Massage timer cycle | `massage_timer_cycle` | `0x200` | 0 |
| Massage toggle | `massage_toggle` | `0x100` | 0 |
| Massage off | `massage_off` | `0x02000000` | 0 |
| Wave 1, 2, 3 | `wave_1`, `wave_2`, `wave_3` | 0 | `0x80000`, `0x100000`, `0x200000` |

###### Lights

| Command | `control` | Primary | Secondary |
|---------|-----------|--------:|----------:|
| Light toggle | `light_toggle` | `0x20000` | 0 |
| Light on, off | `light_on`, `light_off` | 0 | `0x40`, `0x80` |

Light on/off is the **Under-bed lights** light, which starts unknown and marks
commanded values as assumed. The separate **Toggle light** button preserves the app's
native toggle/cycle. Neither control has physical state feedback, RGB
selection, or brightness selection.

#### Timing

##### Serenity command timing

| Operation | Hold | Source |
|-----------|------|--------|
| Every touch action | Immediate stream repeated every 100 ms | App |
| Ordinary cover pulses | Configured count at the app's fixed 100 ms interval | HA setting |
| Save buttons | Five seconds | App help gesture |
| Flat | 1500 ms | Voice path |
| Voice presets, light commands, direct massage commands | Stop requested after 500 ms | Voice path |
| Other ordinary button actions | Bounded 500 ms | HA policy |
| `hold_control` | 0.1–60 seconds, any literal control including saves and both extra selectors | HA service |

Release and cleanup:

- Handled release/cancel ends the stream and attempts zero packets at +100 and
  +200 ms from one release timestamp. This applies to motor, preset, save,
  massage, and light controls.
- HA preserves those nominal offsets while serializing writes. If the first
  write finishes after the second deadline, HA attempts the second immediately
  afterward.
- HA attempts both cleanup writes even if the first fails, and uses a fresh
  cancellation event so task cancellation cannot suppress either attempt.
- A requested elapsed duration ends refresh before cleanup begins.
- Exact Android repeat counts at the deadline depend on handler scheduling; HA
  uses an elapsed ceiling instead of reproducing the boundary race.
- The app has no valid combined-motor packets. Its shared touch mask
  is interpreted through exact switch cases; unknown combinations can leave a
  prior stream running. HA rejects unknown or combined held controls before
  writing.

#### Notifications

##### Notifications and diagnostic state

The parser accepts each notification independently:

- Inputs of ten bytes or fewer are ignored. The app does not validate the first
  byte, header, checksum, or frame length beyond that guard; HA preserves these
  recognition rules and signed byte values.
- **Alarm reply** (byte 1 is 12): signed repeat/hour/minute from bytes 4/6/7,
  subtype byte 5 mapped to alarm type, enabled when byte 9 equals 1. Subtypes
  1–9 map to types 9/17/18/16/20/19/18/9/21; unknown subtypes retain the
  previous type. Alarm replies are parsed even though the app has no alarm
  commands or screen. HA exposes diagnostic alarm state and adds no alarm-writing action.
- **Status code** (other notifications): signed byte 10 is a change-only status
  code.
  - With a pending save, the next changed code reports the source's local save
    event and clears that pending code; it does not update the timer.
  - Release, movement, massage, light controls, duplicate status codes, and
    alarm replies preserve a pending save. Any preset recall clears it.
  - Local save event codes: 5 for Zero Gravity, 4 for M1, 6 for TV, and 8 for M2.
  - Otherwise the changed code updates the massage timer code. Codes 1/2/3
    select 10/20/30 minutes in the app; other signed values remain raw and have
    unknown duration. This is a selected timer, not remaining time.

| State | Keys |
|-------|------|
| Diagnostic state | `serenity_manufacturer`, `serenity_status_code`, `serenity_massage_timer_code`, `serenity_massage_timer_minutes`, `serenity_save_event_code`, `serenity_alarm_type` |
| Alarm sensor attributes | `serenity_alarm_repeat`, `serenity_alarm_hour`, `serenity_alarm_minute`, `serenity_alarm_on` |
| Controller diagnostics | Also include the pending save code (`save_pending_code`) |

HA-specific handling:

- HA supplies the active callback equivalent, copies notification bytes
  immediately, and scopes state to one controller. It does not reproduce null
  callback crashes, mutable-buffer callback races, or app-global state leaking
  between selected devices.
- The diagnostic save event is not proof of successful physical storage. The app
  records intent before transmission, so a failed or cancelled save write can
  still produce this local event on a later changed status.

###### Manufacturer

- Read one second after subscription, with the exact Information service/read
  property required. Missing information or read failures do not block control.
- **Refresh Manufacturer** repeats the app's on-resume read.
- Text decodes using UTF-8 with replacement, the modern Android default charset.
- Manufacturer never enables alarms or changes capabilities.

#### Evidence

##### Notes

###### Safety adaptations

- HA excludes indefinite voice motion, delayed stops interrupting
  replacement commands, stale callbacks writing to a newly selected bed, and
  command callbacks surviving disconnect/background/destruction.
- HA serializes commands per physical bed and finishes cleanup before
  replacement.

###### Exclusions

- Left out, because the app never uses them: Z230 and legacy remote screens,
  alarm/current-time/query/clock-adjustment builders, combined selector-3
  helpers, direct massage level/timer/query helpers without callers, the unused
  presenter speech map, unused save timer/checksum helpers, and child-lock
  artwork without a command.
- Android speech recognition, help graphics, localization, framework code,
  connector-map/UI plumbing, and BLE library internals are outside BLE protocol
  implementation.
- Unsafe callback and voice behavior is excluded as described above.

###### Validation

- Focused vectors in `tests/test_serenity.py` account for all 45 app action
  rows, with CMD32 explicitly mapped to safe Stop rather than head-up.
- They cover signed parser branches, unknown alarm types, save-event persistence
  and diversion, deadlines, cancellation-safe double release, independent
  release attempts after a write failure, button routing, exact GATT
  role/property validation, subscription/read ordering, and optional
  manufacturer failures.
- Physical actuator mapping, save outcomes, ATT compatibility, and notification
  meanings remain deferred external validation.

###### Serenity analysis provenance

Based on Serenity 1.0.1 (`com.okin.bedding.serenity`).

### Jordan's Tranquil

**App:** [Jordan's Tranquil](https://play.google.com/store/apps/details?id=com.okin.bedding.tranquil) 1.0.2 (code 3), `com.okin.bedding.tranquil`

**Status:** Not yet tested

#### Setup

##### Known models

- Beds controlled with the Jordan's Tranquil app (Android package `com.okin.bedding.tranquil`)
- OKIN receivers; their names and GATT UUIDs are shared with other apps
- Reuses the [Serenity](#jordans-serenity) controller core: the same transport, 14-byte
  frame, refresh/release lifecycle and notification parser. Its action table,
  save codes and buttons are its own.

##### Protocol Details

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b`
**Write Characteristic:** `62741525-52f9-8864-b1ab-3b3a8d65950b`
**Notify Characteristic:** `62741625-52f9-8864-b1ab-3b3a8d65950b`
**Manufacturer Read:** service `0000180a-0000-1000-8000-00805f9b34fb`, characteristic `00002a29-0000-1000-8000-00805f9b34fb`
**Format:** 14-byte CST frame: `0c 02`, a big-endian 32-bit primary field, a
big-endian 32-bit secondary field, then four zero bytes

###### Packet Format

```text
[0x0C, 0x02, primary(4, big-endian), secondary(4, big-endian), 0x00, 0x00, 0x00, 0x00]
```

- There is no checksum, encryption, side selector, PIN or bonding.
- Example: Lounge `0c 02 00 00 20 00 00 00 00 00 00 00 00 00`; Release/Stop is
  `0c 02` plus twelve zero bytes.

###### Write Mode

The app leaves the Android write type unchanged; HA prefers acknowledged writes
when `write` is advertised, otherwise `write-without-response`. This is a host
policy.

##### Detection / Setup

- Select **Serenity, Tranquil and Restful apps · Jordan's** manually and answer **Jordan's
  Tranquil app**. Shared OKIN names and GATT UUIDs do
  not identify this app.
- The app always shows its Z280 remote and massage pages; the stored model
  choice is ignored.
- Manufacturer strings, including CST13/CST14, never enable alarm controls in
  this app.

##### Home Assistant setup

Choose the **Serenity, Tranquil and Restful apps · Jordan's** row, then **Jordan's Tranquil app**, for `com.okin.bedding.tranquil` 1.0.2 (3). The app shares OKIN discovery names and GATT UUIDs with other products, so it is not detected automatically. As with Serenity, setup hides motor-count and pulse-delay fields; the pulse count stays editable. A two-address pair must be split before either side changes to, from or between this profile and another. Notifications stay active when angle sensing is disabled; this profile reports no motor position.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head and Feet covers; lumbar and head tilt buttons |
| Position Feedback | ❌ |
| Memory Presets | ✅ (M1, M2; plus Save Zero Gravity and Save Lounge) |
| Presets | ✅ Flat, Zero Gravity, Lounge, Anti-Snore (voice only); no TV |
| Massage | ✅ (head/foot/mode/timer cycles, toggle; voice-only off and Wave 1-3) |
| Lights | ✅ (native toggle, assumed-state on/off **Under-bed lights** light; no RGB or brightness) |
| Alarms | ❌ (no alarm page; alarm replies are parsed as diagnostic state only) |
| Diagnostic state | ✅ (manufacturer, status code, massage timer, save event, alarm reply) |

##### App commands

Values occupy the primary field unless a secondary value is listed. The
`hold_control` name is the service's `control` value.

###### Motor Control

| Command (`hold_control` name) | Primary | Secondary | Source |
|---|---:|---:|---|
| Head up/down (`head_up`, `head_down`) | `0x1`, `0x2` | 0 | Touch and voice |
| Foot up/down (`foot_up`, `foot_down`) | `0x4`, `0x8` | 0 | Touch and voice |
| Remote Selector 4 up/down (`selector_4_up`, `selector_4_down`) | `0x10`, `0x20` | 0 | Lumbar-icon touch, voice "lumbar" |
| Remote Selector 5 up/down (`selector_5_up`, `selector_5_down`) | `0x40`, `0x80` | 0 | H TILT touch, voice "head tilt" |
| Release/Stop | 0 | 0 | Release, cancel and timed stops |

The lumbar-icon and H TILT buttons send builder operations 4 and 5, while the
app's presenter method names are swapped. Voice labels agree with the touch
labels. As with Serenity, HA has **Lumbar up/down** and **Head tilt up/down**
buttons and creates covers only for Head and Feet.

###### Presets

| Command (`hold_control` name) | Primary | Secondary | Source |
|---|---:|---:|---|
| Flat (`flat`) | `0x08000000` | 0 | Touch and voice |
| Zero Gravity (`zero_g`) | `0x1000` | 0 | Touch and voice |
| Lounge (`lounge`) | `0x2000` | 0 | Touch, voice "lounge"/"leisure" |
| Anti-Snore (`anti_snore`) | `0x8000` | 0 | Voice only (the touch button is hidden) |

###### Memory

| Command (`hold_control` name) | Primary | Secondary | Source |
|---|---:|---:|---|
| M1, M2 (`memory_1`, `memory_2`) | `0x10000`, `0x40000` | 0 | Touch |
| Save Zero Gravity, Save Lounge (`save_zero_g`, `save_lounge`) | `0x08001000`, `0x08002000` | 0 | Flat + preset chord |
| Save M1, Save M2 (`save_memory_1`, `save_memory_2`) | `0x08010000`, `0x08040000` | 0 | Flat + preset chord |

Only M1 and M2 are numbered memory slots. **Save Zero gravity** and **Save
Lounge** buttons cover the other chords.

###### Massage

| Command (`hold_control` name) | Primary | Secondary | Source |
|---|---:|---:|---|
| Head/foot massage cycle (`massage_head_cycle`, `massage_foot_cycle`) | `0x800`, `0x400` | 0 | Massage page |
| Massage mode, timer cycle (`massage_mode_cycle`, `massage_timer_cycle`) | `0x10000000`, `0x200` | 0 | Massage page |
| Massage toggle (`massage_toggle`) | `0x100` | 0 | Massage page |
| Massage off (`massage_off`) | `0x02000000` | 0 | Voice only |
| Wave 1, 2, 3 (`wave_1`..`wave_3`) | 0 | `0x80000`, `0x100000`, `0x200000` | Voice only |

###### Lights

| Command (`hold_control` name) | Primary | Secondary | Source |
|---|---:|---:|---|
| Light toggle (`light_toggle`) | `0x20000` | 0 | Massage page and voice |
| Light on, off (`light_on`, `light_off`) | 0 | `0x40`, `0x80` | Voice only |

Light on/off is the assumed-state **Under-bed lights** light; **Toggle light** sends the native
toggle. There is no RGB or brightness command, although the app help mentions
color cycling.

#### Timing

##### Tranquil command timing

| Operation | Hold | Source |
|-----------|------|--------|
| Held controls | Repeat every 100 ms | App |
| Ordinary cover pulses | Configured count at the 100 ms interval | HA setting |
| Flat | 1500 ms | App voice deadline |
| Lounge, Zero Gravity, Anti-Snore, waves, massage off and light commands | 500 ms | App voice deadlines |
| Save buttons | Five seconds | App help; the app has no hold timer or storage acknowledgement |
| M1/M2 recall, selectors and massage-page buttons | Same 500 ms bound | HA policy |
| `hold_control` | Any literal action for 0.1 to 60 seconds | HA service |

Release attempts two zero frames at +100 and +200 ms from one origin, with a
fresh cancellation event so cancellation cannot suppress either. Every release
is global, so all covers share one scheduler resource.

#### Notifications

##### Notifications and diagnostic state

The parser is shared with [Serenity](#notifications-and-diagnostic-state-1):

- Inputs of ten bytes or fewer are ignored.
- Byte 1 equal to 12 is an alarm reply: signed repeat/hour/minute at 4/6/7,
  subtype at 5, enabled at 9. Alarm replies are parsed even though this app has
  no alarm page.
- Otherwise signed byte 10 is a change-only status code. A changed status during
  a pending save reports the app's local save code (Zero Gravity 5, Lounge 3,
  M1 4, M2 8). Any recall clears it.
- Otherwise it updates the massage timer code; 1/2/3 mean 10/20/30 minutes in
  the app.

| State | Keys |
|-------|------|
| Diagnostic state | `tranquil_manufacturer`, `tranquil_status_code`, `tranquil_massage_timer_code`, `tranquil_massage_timer_minutes`, `tranquil_save_event_code`, `tranquil_alarm_type` |
| Alarm attributes | `tranquil_alarm_repeat`, `tranquil_alarm_hour`, `tranquil_alarm_minute`, `tranquil_alarm_on` |

The manufacturer is read one second after subscribing; **Refresh Manufacturer**
repeats the app's on-resume read.

#### Evidence

##### Notes

###### Safety adaptations

Excluded app behavior:

- Unbounded voice motion, remote touch-mask replay, delayed stops that overlap
  newer commands, and streams that survive disconnect or device changes.

###### Deferred validation

For real users after a release: ATT write mode, repeat and STOP arrival, save persistence and minimum hold time, massage
and light semantics, and notification contents.

###### Tranquil analysis provenance

Based on Jordan's Tranquil 1.0.2 (`com.okin.bedding.tranquil`).

### Jordan's Restful

**App:** [Jordan's Restful](https://play.google.com/store/apps/details?id=com.okin.bedding.restful) 1.0.2 (3), `com.okin.bedding.restful`

**Status:** Not yet tested

#### Setup

Select **Serenity, Tranquil and Restful apps · Jordan's**, then **Jordan's Restful app**.
The app always uses its Z280 page. The shared OKIN name prefix and GATT service
cannot identify this profile. Home Assistant checks the CST command and notification
characteristics and selects the ATT write mode from the command characteristic's
properties. It uses write with response when both modes are available. Restful
requires no app-specific pairing or authentication.

#### Controls

- Head and feet have separate commands. Tilt and lumbar labels in the phone app
  send identical frames in each direction. Home Assistant exposes one Lumbar
  control for that shared input. The physical actuator is hardware-unverified.
- Flat, Zero Gravity, Anti-Snore, TV, Lounge (the app's Leisure action), M1 and
  M2 are separate recalls. The phone app also calls TV “incline” in voice commands.
  M1 and M2 keep their own slot numbers.
- Save M1, Save M2, Save Zero Gravity and Save TV each send a separate frame.
  The dashboard card asks for confirmation. Recall and hold actions leave
  stored presets alone.
- The under-bed light has toggle, on and off. The app reports no light
  state. Massage has toggle, off, combined intensity increase, mode cycle,
  timer cycle and three direct wave choices. The app reports no intensity
  or position feedback.

See the [OKIN Bedding app keys](#okin-bedding-app-keys) for the wire commands.

#### Timing

See [command timing](#command-timing) for refresh and release. Movement taps use
the configured pulse count and held controls stop at their deadline or release.
Flat uses the app's 1.5-second timed press. Other preset and accessory taps use
500 ms. The four save buttons use the app's five-second hold instruction.
Release attempts stay on the connection that sent the press. STOP sends only
neutral frames.

#### Notifications

The massage timer sensor uses codes 1, 2 and 3 from the current connection for
10, 20 and 30 minutes. Other values leave the displayed duration unknown.
Alarm-shaped notifications are recorded in raw diagnostics. The profile exposes
no alarm or clock actions. The optional Manufacturer Name read is diagnostic
and has no effect on capabilities. During a save, ordinary status stays in raw
diagnostics because the byte does not identify a save or confirm persistence.

#### Services

Use the standard memory recall and save actions for M1 and M2. The
`hold_control` action accepts `lumbar_up` and `lumbar_down` for the shared
tilt/lumbar input. Use the separate save buttons for Zero Gravity and TV.

#### Evidence

Based on Jordan's Restful 1.0.2 (3).
Actual ATT mode, movement, massage and light behavior, and preset persistence
still need hardware verification.

### Customatic Z-Series

**App:** [Customatic Z-Series](https://play.google.com/store/apps/details?id=com.okin.bedding.glory) 1.0.4 (code 5), `com.okin.bedding.glory`

**Status:** Not yet tested

#### Setup

##### Known models

- Customatic Z-230 and Z-280, as chosen on the app's model selection screen
- Beds controlled with the Customatic Technologies Z-Series app (Android package `com.okin.bedding.glory`)
- OKIN receivers; their names and GATT UUIDs are shared with other apps
- Reuses the [Serenity](#jordans-serenity) controller core: transport, 14-byte frame,
  refresh/release lifecycle and notification parser. Action tables, save codes,
  buttons, timing and the alarm page are this app's own.
- Separate from the six-byte [Customatic Clarity/Jerome's/Remedy](okin-nframe.md#customatic-family) apps

##### Protocol Details

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b`
**Write Characteristic:** `62741525-52f9-8864-b1ab-3b3a8d65950b` (also used for alarm frames)
**Notify Characteristic:** `62741625-52f9-8864-b1ab-3b3a8d65950b`
**Manufacturer Read:** service `0000180a-0000-1000-8000-00805f9b34fb`, characteristic `00002a29-0000-1000-8000-00805f9b34fb`
**Format:** 14-byte CST frame: `0c 02`, two big-endian 32-bit fields and four zero bytes

These are the same service, command, notify and manufacturer roles as
[Tranquil](#protocol-details-6).

###### Packet Format

```text
[0x0C, 0x02, primary(4, big-endian), secondary(4, big-endian), 0x00, 0x00, 0x00, 0x00]
```

- The secondary field is always zero.
- There is no checksum, encryption, PIN or bonding.
- Example: Head and Foot up `0c 02 00 00 00 05 00 00 00 00 00 00 00 00`;
  Release/Stop is `0c 02` plus twelve zero bytes.

###### Write Mode

Shared with the Serenity core: the app leaves the Android write type unchanged;
HA prefers acknowledged writes when `write` is advertised, otherwise
`write-without-response`.

##### Detection / Setup

- Choose the **Clarity (Rize Clarity), Jerome's C, Remedy (Rize Remedy) and
  Z-Series apps · Customatic** row and answer **Z-Series app with the Z-230
  model** or **Z-Series app with the Z-280 model** in the [Customatic question](#customatic-family).
  The Z-Series apps are not rows of their own.
- Pick the model you chose on the app's selection screen; it is stored as
  protocol variant `z230` or `z280`, which has no automatic choice.
- Shared OKIN names and GATT UUIDs do not identify the app or the model.
- Setup accepts 1 to 600 motor pulses for these profiles; a stored value outside
  that range is clamped.

##### Home Assistant setup

For `com.okin.bedding.glory` 1.0.4 (5), choose the **Clarity (Rize Clarity), Jerome's C, Remedy (Rize Remedy) and Z-Series apps · Customatic** row, then **Z-Series app with the Z-230 model** or **Z-Series app with the Z-280 model** to match the model chosen on the app's selection screen (protocol variant `z230` or `z280`). The app shares OKIN discovery names and GATT UUIDs with other products, so it is not detected automatically. As with Serenity, setup hides motor-count and pulse-delay fields. The pulse count stays editable and also bounds an ordinary button press, because the app streams a touched control until release and defines no deadline of its own. Z-Series setup accepts 1 to 600 pulses (0.1 to 60 s). A two-address pair must be split before either side changes to, from or between these profiles. Notifications stay active when angle sensing is disabled; these profiles report no motor position.

#### Controls

##### Features

| Feature | Z-230 | Z-280 |
|---------|-------|-------|
| Motor Control | ✅ Head, Foot, Head and Foot together | ✅ Head, Foot; head tilt buttons |
| Position Feedback | ❌ | ❌ |
| Memory Presets | ✅ (M1; plus Save Zero Gravity and Save TV) | ✅ (M1, M2; plus Save Zero Gravity and Save TV) |
| Presets | ✅ Flat, Anti-Snore, Zero Gravity, TV | ✅ Flat, Anti-Snore, Zero Gravity, TV |
| Massage | ✅ (toggle, mode/timer cycles, intensity) | ✅ (toggle, mode/timer cycles, head/foot cycles) |
| Lights | ✅ (toggle only) | ✅ (toggle only) |
| Alarm and clock | ⚠️ Only for manufacturer `CST13`/`CST14` | ⚠️ Only for manufacturer `CST13`/`CST14` |
| Diagnostic state | ✅ | ✅ |

The app has no voice control, waves, massage off or discrete light on/off, so
those are not exposed.

##### App commands

Values occupy the primary field; the secondary field is always zero. The
`hold_control` name is the service's `control` value.

###### Motor Control

| Command (`hold_control` name) | Primary | Z-230 | Z-280 |
|---|---:|:---:|:---:|
| Head up/down (`head_up`, `head_down`) | `0x1`, `0x2` | yes | yes |
| Foot up/down (`foot_up`, `foot_down`) | `0x4`, `0x8` | yes | yes |
| Head and Foot up/down (`head_foot_up`, `head_foot_down`) | `0x05`, `0x0a` | yes | |
| Remote Selector 5 up/down (`selector_5_up`, `selector_5_down`) | `0x10`, `0x20` | | yes |
| Release/Stop | 0 | yes | yes |

The Z-280's extra control is its powered head tilt (**Head tilt up/down**): the
app's buttons show the pillow end bending up, and Customatic sells the Z-280 with
a powered head tilt. Only a function name inside the app calls it lumbar.

###### Presets

| Command (`hold_control` name) | Primary | Z-230 | Z-280 |
|---|---:|:---:|:---:|
| Flat (`flat`) | `0x08000000` | yes | yes |
| Anti-Snore (`anti_snore`) | `0x8000` | yes | yes |
| Zero Gravity (`zero_g`) | `0x1000` | yes | yes |
| TV (`tv`) | `0x4000` | yes | yes |

###### Memory

| Command (`hold_control` name) | Primary | Z-230 | Z-280 |
|---|---:|:---:|:---:|
| M1 (`memory_1`) | `0x10000` | yes | yes |
| M2 (`memory_2`) | `0x40000` | | yes |
| Save Zero Gravity, Save TV, Save M1 (`save_zero_g`, `save_tv`, `save_memory_1`) | `0x08001000`, `0x08004000`, `0x08010000` | yes | yes |
| Save M2 (`save_memory_2`) | `0x08040000` | | yes |

Numbered memory: Z-230 has M1, Z-280 has M1 and M2. **Save Zero gravity** and
**Save TV** buttons cover the named chords.

###### Massage

| Command (`hold_control` name) | Primary | Z-230 | Z-280 |
|---|---:|:---:|:---:|
| Massage toggle (`massage_toggle`) | `0x100` | yes | yes |
| Massage mode, timer cycle (`massage_mode_cycle`, `massage_timer_cycle`) | `0x10000000`, `0x200` | yes | yes |
| Massage intensity (`massage_intensity_cycle`) | `0x0c00` | yes | |
| Head/foot massage cycle (`massage_head_cycle`, `massage_foot_cycle`) | `0x800`, `0x400` | | yes |

###### Lights

| Command (`hold_control` name) | Primary | Z-230 | Z-280 |
|---|---:|:---:|:---:|
| Light toggle (`light_toggle`) | `0x20000` | yes | yes |

#### Timing

##### Z-Series command timing

| Operation | Hold | Source |
|-----------|------|--------|
| Touch controls | Repeat every 100 ms until release | App |
| Ordinary buttons and presets | Configured motor pulse count at the app's 100 ms cadence (default 10, so one second) | HA bound; the app defines no deadline for a touched button |
| Save buttons | Five seconds | App help; the app has no save timer or storage acknowledgement |
| `hold_control` | Any literal action for 0.1 to 60 seconds | HA service |

After release, two zero frames are attempted at +100 and +200 ms. Remote and
massage releases both end in that global STOP in HA.

#### Notifications

##### Notifications and diagnostic state

- Same parser as [Tranquil](#notifications-and-diagnostic-state-1), with
  keys prefixed `zseries_`.
- Local save codes: Zero Gravity 5, M1 4, TV 6, M2 8.
- Alarm replies populate **App alarm state** with repeat, hour, minute and on
  attributes.

#### Services

##### Alarm

- The app shows its alarm page only when the Device Information manufacturer
  string is exactly `CST13` or `CST14` (case-sensitive), for either model.
- HA reads it one second after subscribing and on **Refresh Manufacturer**, and
  stores the last successful result with the entry so it survives disconnects
  and restarts.
- A failed read changes nothing: while the result is unknown, an alarm action
  reconnects and reads it again before writing. A confirmed other string makes
  the alarm actions unavailable.

###### Alarm frames

| Frame | Bytes |
|---|---|
| Alarm on | `07 05 repeat wake hour minute 00 01 01` |
| Alarm off | `07 05 00 00 00 00 00 00 01` |
| Clock | `07 06 (year-2000) month day weekday hour minute second` (binary, Sunday = 0) |
| Status query | `00 c0` |

- `repeat` is today's weekday bit (Sunday = bit 0). If the time is earlier than
  the current hour and minute, the next day's bit is used, wrapping Saturday to
  Sunday.
- `wake` is 1 for massage and 2 for M1.
- The final byte is the app's stored bed selection, which defaults to 1 and has
  no setter.

###### Alarm actions

- `set_alarm` mirrors opening the alarm page and tapping its switch:
  clock frame, alarm frame, then two queries at +500 and +800 ms. Enabling
  requires both a time and a wake mode.
- In the app the clock is sent when the page opens and the alarm only after a
  later user tap; HA sends the two frames back-to-back, a host choice that
  hardware validation should confirm.
- `sync_clock` sends the clock frame and the same queries.
- Times use Home Assistant's time zone.
- The app's other wake-type mappings, the `-128` repeat sentinel and the
  checksum clock-adjust builder are unused by the app and are not implemented.

#### Evidence

##### Notes

###### Exclusions

Excluded: remote touch-mask replay, delayed stops overlapping newer commands,
streams surviving disconnect or device changes, the dead voice handler
(including its head-up-before-stop branch), unused legacy pages and helpers,
and alarm writes queued while disconnected.

###### Deferred validation

For real users after a release: selector and combined-motor mapping, ATT write
mode, STOP arrival, save persistence, alarm behavior (including acceptance of
the back-to-back clock and alarm frames) and notification contents.

###### Z-Series analysis provenance

Based on Customatic Z-Series 1.0.4 (`com.okin.bedding.glory`).

### Okin 64-Bit

**App:** Adjustable bed, `com.okin.bedding.adjustbed`

**Status:** Not yet tested

**Ref:** Reverse-engineered from the `com.okin.bedding.adjustbed` APK

#### Setup

##### Known Controllers

- `NORA_CON` / `NORACON` Mattress Firm controllers
- Nectar Premier Adjustable Base / Resident Adjustable Base (`OKIN-` followed by
  digits, Device Information manufacturer `DewertOkin GmbH`): Custom OKIN variant,
  see [Custom OKIN pairing and session](#custom-okin-pairing-and-session). The
  [Resident Adjustable Base](#resident-adjustable-base) app profile also drives it.
- Other newer Okin controllers using the 10-byte `0x08 0x02` command frame

Reported `NORA_CON` / `NORACON` controllers use the Nordic variant. Their connected
Device Information Service reports manufacturer `IDT` and model `NORACON`.

##### Detection

| Signal | Value |
|--------|-------|
| Nordic service UUID | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Nordic write characteristic | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Custom OKIN service UUID | `62741523-52f9-8864-b1ab-3b3a8d65950b` |
| Custom OKIN write characteristic | `62741525-52f9-8864-b1ab-3b3a8d65950b` |
| Name hint | `NORA_CON` |
| Device Information hint | Manufacturer `IDT`, model `NORACON` |

The Nordic UART service is shared by several bed protocols. Generic Nordic UART
devices still need disambiguation; `NORA_CON` / `NORACON` is the known
high-confidence signal for this 64-bit profile.

##### Protocol Variants

| Variant | Service UUID | Write Characteristic | Mode |
|---------|--------------|----------------------|------|
| Nordic (`25_42_02`) | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-...` | Fire-and-forget |
| Custom OKIN (`36_33_04a`) | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-...` | Wait-for-response, bonded link, session on connect |

##### Custom OKIN pairing and session

The Custom OKIN variant requires BLE pairing and opens a session on every
connection. The Nordic variant does neither.

- Bond once while the base is in pairing mode (see
  [putting the bed in pairing mode](../TROUBLESHOOTING.md#putting-the-bed-in-pairing-mode)),
  then use **Pair Now** during setup or in the pairing repair.
- Later connections encrypt the link with the stored bond. On an ESPHome
  Bluetooth proxy that means requesting pairing on each connection, which the
  integration does once a cached bond proves unreliable.
- Without encryption, Device Information reads fail with Insufficient
  Authentication and motor writes fail with ATT Insufficient Authorization (`0x08`).
- Encryption alone is not enough: without the session the base still answers
  motor writes with Insufficient Authorization. A session write that fails with
  a GATT security error starts the integration's pairing recovery; other
  failures are logged and the link stays usable.

The session is sent after encryption and before any command, every write with
response to `62741525`, 120 ms after the previous response:

| Step | Action | Bytes |
|------|--------|-------|
| 1 | Enable notifications | CCCD of `62741625-52f9-8864-b1ab-3b3a8d65950b` |
| 2 | Clock record, twice | `E7 80 01 YY MM DD hh mm ss` |
| 3 | Clock query, twice | `08 02 E1 80 01` |

The clock record carries the current **UTC** time as C `struct tm` fields,
with no checksum: years since 1900 (2026 = `7E`), zero-based month
(November = `0A`), day, hour, minute, second. For example,
2026-11-15 21:50:53 UTC is `E7 80 01 7E 0A 0F 15 32 35`. The
[Resident Adjustable Base](#resident-adjustable-base) profile sends the same two
frames from its Android app's schedule, with local time.

##### Packet Format

```text
[0x08, 0x02, cmd[0], cmd[1], cmd[2], cmd[3], cmd[4], cmd[5], cmd[6], cmd[7]]
```

- Header: `0x08 0x02`
- Command: 8-byte 64-bit bitmask value
- Checksum: none

The `0x08 0x02` header distinguishes this from 32-bit Okin/Keeson-style frames
such as `0x04 0x02` and `0x05 0x02`. Do not reuse 6-byte Okimat or 7-byte
Mattress Firm Nordic packets with this protocol.

#### Controls

##### Commands

| Command | Bytes | Description |
|---------|-------|-------------|
| Stop | `00 00 00 00 00 00 00 00` | Stop all motors |
| Head Up | `00 00 00 01 00 00 00 00` | Raise head |
| Head Down | `00 00 00 02 00 00 00 00` | Lower head |
| Foot Up | `00 00 00 04 00 00 00 00` | Raise foot |
| Foot Down | `00 00 00 08 00 00 00 00` | Lower foot |
| Lumbar Up | `00 00 00 10 00 00 00 00` | Raise lumbar |
| Lumbar Down | `00 00 00 20 00 00 00 00` | Lower lumbar |
| Flat | `08 00 00 00 00 00 00 00` | Flat preset |
| Zero-G | `00 00 10 00 00 00 00 00` | Zero gravity |
| Lounge | `00 00 20 00 00 00 00 00` | Lounge preset |
| TV/PC | `00 00 40 00 00 00 00 00` | TV position |
| Anti-Snore | `00 00 80 00 00 00 00 00` | Anti-snore |
| Memory 1 | `00 01 00 00 00 00 00 00` | Go to memory 1 |
| Memory 2 | `00 04 00 00 00 00 00 00` | Go to memory 2 |
| Light Toggle | `00 02 00 00 00 00 00 00` | Toggle lights |
| Light On | `00 00 00 00 00 00 00 40` | Turn light on |
| Light Off | `00 00 00 00 00 00 00 80` | Turn light off |
| Massage Switch | `00 00 01 00 00 00 00 00` | Switch massage mode |
| Massage Stop | `02 00 00 00 00 00 00 00` | Stop massage |

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head, Foot, Lumbar |
| Position Feedback | ❌ |
| Memory Presets | ✅ (2 slots) |
| Massage | ✅ (timer, wave modes) |
| Under-bed Lights | ✅ |
| Zero-G / Anti-Snore / TV / Lounge | ✅ |
| BLE Pairing | Custom OKIN: ✅ Required; Nordic: ❌ Not required |

#### Evidence

The Custom OKIN session and pairing requirement come from a Bluetooth capture
of the Resident Adjustable Base iPhone app on a Nectar Premier base, not from
app analysis: LE encryption with a stored bond, the notification subscription,
then the four session writes. A replay over an ESPHome proxy confirmed that the
bond and the session are both needed and, together, enough to move the bed with
a held frame repeated about every 300 ms followed by STOP.

##### Related Protocols

- [Okimat/Okin](okin-nframe.md#okimat) uses the same custom OKIN service UUID on some models,
  but sends 6-byte `0x04 0x02` frames.
- [Mattress Firm 900](okin-5a.md#mattress-firm-900--iflex) also uses Nordic UART, but sends 7-byte
  `5A 01 ... A5` frames.
- [Okin CB35](okin-5a.md#sealy-posturematic-cb35) uses Nordic UART with a related 7-byte Star protocol.
- The [Adjustable bed (Lumbar) app](#adjustable-bed-lumbar) sends `0x08 0x02` frames on
  both of these services with its own name rule, timing and release STOPs. Select
  that explicit profile for beds controlled with that app; this bed type is unchanged.

### Adjustable bed app

**App:** [Adjustable bed](https://play.google.com/store/apps/details?id=com.okin.bedding.adjustbed) 1.2.1 (43), `com.okin.bedding.adjustbed`

**Status:** Not yet tested

#### Setup

Choose **Adjustable bed app** when adding the receiver. Shared Star and OKIN names and
services can belong to several apps.

`auto` uses the raw Bluetooth name. An `okin` prefix selects `36_33_04a` (P3).
A `star` prefix starts with `25_42_02` (P1) and selects `35_22_01` (P2) only if
the GATT Device Information manufacturer characteristic 2A29 returns exactly
`STAR`. P1 and P2 use Nordic UART without response. P3 uses the custom OKIN
service with response. P1 accepts a missing 2A29 characteristic in an existing
Device Information service. P3 requires it. Fixed receiver selections are
available when the Bluetooth name does not identify the transport.

The controls layout is a separate choice in setup and **Configure**. Existing
entries without a saved layout retain **Legacy controls**. Choose **Use the
Bluetooth name** to open the base head, foot, light and preset controls on
`star252202` or the split layout on `star254205`. For a `star252202` bed,
the two-actuator model with massage adds massage and more presets. The
two-actuator model with under-bed light keeps the base controls.

#### Controls

| Layout | Position controls | Massage and lighting |
|---|---|---|
| Legacy | Head, foot, lumbar and named presets | Overall intensity, wave buttons, on/off and light toggle |
| Two actuators with under-bed light | Head, foot, Flat, Zero gravity and Anti-snore | Light toggle. P2 also has explicit on/off and brightness steps. |
| Two actuators with massage | Head, foot, named presets, and Memory 1 and 2 | On/off, waves and wave cycle. P2 adds combined head-and-foot movement, zone intensity, timer, and explicit light controls. |
| Split | Select the bed side for applicable P2 controls, or use the dedicated left/right head and preset actions. P1 has shared foot and preset keys. | P2 routes supported massage and light controls to the selected side. P1 has shared massage and light keys. |

P2 can save numbered positions. Saved-position writes that overwrite settings
require confirmation. The numbered save buttons use `adjustable_bed.press_confirmed`,
and `adjustable_bed.save_preset` requires `confirmed: true`. The **Bed side** select
starts at Left and clears the commanded massage switch state when it changes. P2 side-specific
commands carry one side byte, while the ordinary release stops motion globally.
The fixed left/right actions carry their own side regardless of the select.

On the P2 massage layout, **Save** on a memory tile uses the remote's six-second
hold. The separate **Save memory 1 (voice shortcut)** and **Save memory 2 (voice
shortcut)** buttons send the app's shorter sequence over Bluetooth. Both methods
ask for confirmation.

<!-- generated:adjustable-bed-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Profile | Asset | Control | Bytes |
|---|---|---|---|
| adjustable_bed_star | 25_42_02 | head_up | `08 02 00 00 00 01 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | head_down | `08 02 00 00 00 02 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | feet_up | `08 02 00 00 00 04 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | feet_down | `08 02 00 00 00 08 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | lumbar_up | `08 02 00 00 00 10 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | lumbar_down | `08 02 00 00 00 20 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | stop | `08 02 00 00 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | flat | `08 02 08 00 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | anti_snore | `08 02 00 00 80 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | lounge | `08 02 00 00 20 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | incline | `08 02 00 00 40 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | zero_g | `08 02 00 00 10 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | save_anti_snore | `08 02 08 00 80 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | save_lounge | `08 02 08 00 20 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | save_incline | `08 02 08 00 40 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | save_zero_g | `08 02 08 00 10 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | light | `08 02 00 02 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | wave_1 | `08 02 00 00 00 00 00 08 00 00` |
| adjustable_bed_star | 25_42_02 | wave_2 | `08 02 00 00 00 00 00 10 00 00` |
| adjustable_bed_star | 25_42_02 | wave_3 | `08 02 00 00 00 00 00 20 00 00` |
| adjustable_bed_star | 25_42_02 | massage_stop | `08 02 02 00 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | massage_up | `08 02 00 00 0C 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | massage_down | `08 02 01 80 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | massage_on | `08 02 00 00 01 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | voice_stop | `08 02 00 00 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | check_state | `00 0B` |
| adjustable_bed_star | 25_42_02 | memory_1 | `08 02 00 01 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | memory_2 | `08 02 00 04 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | wave_step | `08 02 10 00 00 00 00 00 00 00` |
| adjustable_bed_star | 25_42_02 | check_massage | `02 04` |
| adjustable_bed_star_5a | 35_22_01 | head_up | `5A 01 03 10 30 00 A5` |
| adjustable_bed_star_5a | 35_22_01 | head_down | `5A 01 03 10 30 01 A5` |
| adjustable_bed_star_5a | 35_22_01 | feet_up | `5A 01 03 10 30 02 A5` |
| adjustable_bed_star_5a | 35_22_01 | feet_down | `5A 01 03 10 30 03 A5` |
| adjustable_bed_star_5a | 35_22_01 | stop | `5A 01 03 10 30 0F A5` |
| adjustable_bed_star_5a | 35_22_01 | flat | `5A 01 03 10 30 10 A5` |
| adjustable_bed_star_5a | 35_22_01 | anti_snore | `5A 01 03 10 30 16 A5` |
| adjustable_bed_star_5a | 35_22_01 | lounge | `5A 01 03 10 30 12 A5` |
| adjustable_bed_star_5a | 35_22_01 | incline | `5A 01 03 10 30 11 A5` |
| adjustable_bed_star_5a | 35_22_01 | zero_g | `5A 01 03 10 30 13 A5` |
| adjustable_bed_star_5a | 35_22_01 | save_anti_snore | `5A 01 03 10 30 93 A5` |
| adjustable_bed_star_5a | 35_22_01 | save_lounge | `5A 01 03 10 30 91 A5` |
| adjustable_bed_star_5a | 35_22_01 | save_incline | `5A 01 03 10 30 92 A5` |
| adjustable_bed_star_5a | 35_22_01 | save_zero_g | `5A 01 03 10 30 90 A5` |
| adjustable_bed_star_5a | 35_22_01 | light | `5A 01 03 10 30 71 A5` |
| adjustable_bed_star_5a | 35_22_01 | wave_1 | `5A 01 03 10 30 52 A5` |
| adjustable_bed_star_5a | 35_22_01 | wave_2 | `5A 01 03 10 30 53 A5` |
| adjustable_bed_star_5a | 35_22_01 | wave_3 | `5A 01 03 10 30 54 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_stop | `5A 01 03 10 30 6F A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_on | `5A 01 03 10 30 52 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_up | `5A 01 03 10 40 60 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_down | `5A 01 03 10 40 61 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_stop | `5A 01 03 10 30 1F A5` |
| adjustable_bed_star_5a | 35_22_01 | head_feet_up | `5A 01 03 10 30 0C A5` |
| adjustable_bed_star_5a | 35_22_01 | head_feet_down | `5A 01 03 10 30 0D A5` |
| adjustable_bed_star_5a | 35_22_01 | memory_1 | `5A 01 03 10 30 1A A5` |
| adjustable_bed_star_5a | 35_22_01 | memory_2 | `5A 01 03 10 30 1B A5` |
| adjustable_bed_star_5a | 35_22_01 | save_memory_1 | `5A 01 03 10 30 94 A5` |
| adjustable_bed_star_5a | 35_22_01 | save_memory_2 | `5A 01 03 10 30 95 A5` |
| adjustable_bed_star_5a | 35_22_01 | white_light | `5A 01 03 10 30 89 A5` |
| adjustable_bed_star_5a | 35_22_01 | light_on | `5A 01 03 10 30 73 A5` |
| adjustable_bed_star_5a | 35_22_01 | light_off | `5A 01 03 10 30 74 A5` |
| adjustable_bed_star_5a | 35_22_01 | light_up | `5A 01 03 10 30 80 A5` |
| adjustable_bed_star_5a | 35_22_01 | light_down | `5A 01 03 10 30 81 A5` |
| adjustable_bed_star_5a | 35_22_01 | wave_step | `5A 01 03 10 30 58 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_head_up | `5A 01 03 10 30 60 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_head_down | `5A 01 03 10 30 61 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_foot_up | `5A 01 03 10 30 62 A5` |
| adjustable_bed_star_5a | 35_22_01 | massage_foot_down | `5A 01 03 10 30 63 A5` |
| adjustable_bed_star_5a | 35_22_01 | reset_memory | `5A 01 03 10 40 37 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_head_up | `5A 01 03 10 40 00 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_head_down | `5A 01 03 10 40 01 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_feet_up | `5A 01 03 10 40 02 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_feet_down | `5A 01 03 10 40 03 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_lumbar_up | `5A 01 03 10 40 06 A5` |
| adjustable_bed_star_5a | 35_22_01 | voice_lumbar_down | `5A 01 03 10 40 07 A5` |
| adjustable_bed_star_5a | 35_22_01 | check_state | `5A 0B 00 A5` |
| adjustable_bed_star_5a | 35_22_01 | check_massage | `5A B0 00 A5` |
| adjustable_bed_okin | 36_33_04a | head_up | `08 02 00 00 00 01 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | head_down | `08 02 00 00 00 02 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | feet_up | `08 02 00 00 00 04 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | feet_down | `08 02 00 00 00 08 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | lumbar_up | `08 02 00 00 00 10 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | lumbar_down | `08 02 00 00 00 20 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | stop | `08 02 00 00 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | flat | `08 02 08 00 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | anti_snore | `08 02 00 00 80 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | lounge | `08 02 00 00 20 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | incline | `08 02 00 00 40 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | zero_g | `08 02 00 00 10 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | save_anti_snore | `08 02 08 00 80 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | save_lounge | `08 02 08 00 20 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | save_incline | `08 02 08 00 40 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | save_zero_g | `08 02 08 00 10 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | light | `08 02 00 02 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | wave_1 | `08 02 00 00 00 00 00 08 00 00` |
| adjustable_bed_okin | 36_33_04a | wave_2 | `08 02 00 00 00 00 00 10 00 00` |
| adjustable_bed_okin | 36_33_04a | wave_3 | `08 02 00 00 00 00 00 20 00 00` |
| adjustable_bed_okin | 36_33_04a | massage_stop | `08 02 02 00 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | massage_up | `08 02 00 00 0C 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | massage_down | `08 02 01 80 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | massage_on | `08 02 00 00 01 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | voice_stop | `08 02 00 00 00 00 00 00 00 00` |
| adjustable_bed_okin | 36_33_04a | check_massage | `02 04` |

| Split control | Left | Right |
|---|---|---|
| head_up | `5A 01 04 10 30 00 01 A5` | `5A 01 04 10 30 00 02 A5` |
| light | `5A 01 04 10 30 71 01 A5` | `5A 01 04 10 30 71 02 A5` |
| stop | `5A 01 03 10 30 0F A5` | `5A 01 03 10 30 0F A5` |
| voice_stop | `5A 01 04 10 30 1F 01 A5` | `5A 01 04 10 30 1F 02 A5` |
| Timer 10 minutes | `5A E0 05 07 01 00 00 01 A5` | `5A E0 05 07 01 00 00 02 A5` |
| Timer 20 minutes | `5A E0 05 07 02 00 00 01 A5` | `5A E0 05 07 02 00 00 02 A5` |
| Timer 30 minutes | `5A E0 05 07 03 00 00 01 A5` | `5A E0 05 07 03 00 00 02 A5` |
| Direct flat | `5A 01 04 10 40 10 01 A5` | `5A 01 04 10 40 10 02 A5` |
| Direct incline | `5A 01 04 10 40 11 01 A5` | `5A 01 04 10 40 11 02 A5` |
| Direct lounge | `5A 01 04 10 40 12 01 A5` | `5A 01 04 10 40 12 02 A5` |
| Direct zero_g | `5A 01 04 10 40 13 01 A5` | `5A 01 04 10 40 13 02 A5` |
| Direct anti_snore | `5A 01 04 10 40 16 01 A5` | `5A 01 04 10 40 16 02 A5` |
| Direct memory_1 | `5A 01 04 10 40 1A 01 A5` | `5A 01 04 10 40 1A 02 A5` |
| Direct memory_2 | `5A 01 04 10 40 1B 01 A5` | `5A 01 04 10 40 1B 02 A5` |
| Direct save_zero_g | `5A 01 04 10 40 90 01 A5` | `5A 01 04 10 40 90 02 A5` |
| Direct save_lounge | `5A 01 04 10 40 91 01 A5` | `5A 01 04 10 40 91 02 A5` |
| Direct save_incline | `5A 01 04 10 40 92 01 A5` | `5A 01 04 10 40 92 02 A5` |
| Direct save_memory_1 | `5A 01 04 10 40 94 01 A5` | `5A 01 04 10 40 94 02 A5` |
| Direct save_memory_2 | `5A 01 04 10 40 95 01 A5` | `5A 01 04 10 40 95 02 A5` |

| Gesture | Schedule | Release |
|---|---|---|
| Connect | Status at 100 ms, massage at 400 ms | None |
| Touch movement | Immediate, every 100 ms | STOP at 0 and 100 ms |
| Split position movement | Immediate, every 100 ms | STOP at 0, 100 and 200 ms |
| Save preset | Repeat for 6000 ms | Ordinary release |
| Set timer on a label | One setting | None |
| Cycle timer | One setting | Two STOP writes, then massage query |
<!-- /generated -->

#### Timing

The receiver subscribes first, then Home Assistant sends the raw status query at
about 100 ms and the massage query at about 400 ms. P3 sends only the massage
query. A failed status query leaves a live receiver available for commands.
Home Assistant sends releases on the original link before admitting the
next command. A normal touch release sends STOP immediately and 100 ms later.
Split position releases add a third STOP at 200 ms. A delayed query never
replaces a STOP. Movement from the app's one-shot route is bounded and also
released by Home Assistant. An explicit Stop can reopen the link. On a P1 split
receiver, Stop taps the shared foot key before releasing it only when Home
Assistant has started a preset within the last 45 seconds and no motor key has
followed. Otherwise that tap could raise the feet on an idle bed. P1 does not
report presets started with the physical remote. Home Assistant sends the
ordinary release frames, which may leave such a preset running.

#### Notifications

P2 reports massage pattern, head and foot intensity, and a timer indication.
The report is receiver-wide on a split bed. The shared timer offers 10, 20 and
30 minutes after the receiver enables it. Its feedback indicates disabled or
10 minutes on this receiver format, even after selecting a longer duration.
The timer becomes unknown when the connection closes. P1 and P3 provide no
usable massage feedback. This app does not expose motor-position readback.

A P2 light report requesting white light triggers one correction and a follow-up
massage query 300 ms later on the same link. Repeated copies of the same report
do not create a command loop.

#### Services

Use the standard cover and preset actions, the shared massage select, and
**Refresh bed status** or **Refresh massage** for a manual query. Named preset
saves, including on Legacy layouts, and resets use `adjustable_bed.press_confirmed`.
The disabled diagnostic voice-route buttons send the corresponding bed command
directly from Home Assistant.

When a numbered save depends on a table negotiated at connection, `save_preset`
checks the writing links first. Target one side at a time on a sequential Bluetooth
pair, or use concurrent connections to save on both sides in one call.

On the Split layout, automatic head detection also requires a live check on
both sides before they can move together. Use the individual head buttons on
a sequential pair. Both foot controls remain available on either table.

#### Evidence

Based on the Android app's 1.2.1 builds 33 and 43. Hardware motion, effects and
preset storage are unverified.


### Adjustable bed (Lumbar)

**App:** [Adjustable bed(Lumbar)](https://play.google.com/store/apps/details?id=com.okin.bedding.adjustablelumbar) 1.2.1 (code 43), `com.okin.bedding.adjustablelumbar`

**Status:** Partly tested (an earlier version ran on a BOX25 Star control box; the current profile needs testing)

Its controls, memory included, worked on a BOX25 Star control box before 4.1.0 in [#670](https://github.com/kristofferR/ha-adjustable-bed/issues/670).

Select **Adjustable bed (Lumbar) app** manually when the bed uses the Android
app `com.okin.bedding.adjustablelumbar` (shown as "Adjustable bed(Lumbar)").

#### Setup

##### Known models

- Beds controlled by the "Adjustable bed(Lumbar)" app
- Bluetooth names starting with `okin` or `star` (lowercased prefix); see
  [Detection / Setup](#detection--setup-7)

##### Protocol Details

**Service UUID:** `62741523-52f9-8864-b1ab-3b3a8d65950b` or `6e400001-b5a3-f393-e0a9-e50e24dcca9e`, per table
**Write Characteristic:** `62741525-…` or `6e400002-…`
**Notify Characteristic:** `62741625-…` or `6e400003-…`
**Format:** `08 02` + eight table bytes, or `5A 01` + four table bytes + `A5`

###### Command tables

The app ships three tables and picks one per connection:

| Bluetooth name (lowercased prefix) | Device Information manufacturer (`0x2A29`) | Table | Service | Write | Notify | Write type |
|---|---|---|---|---|---|---|
| `okin` (checked first) | read, value unused | `36_33_04a` | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-…` | `62741625-…` | With response |
| `star` | exactly the four bytes `STAR` | `35_22_01` | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-…` | `6e400003-…` | Without response |
| `star` | anything else, unreadable or absent | `25_42_02` | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-…` | `6e400003-…` | Without response |

###### Packet Format

- `25_42_02` and `36_33_04a`: `08 02` + eight table bytes (identical payloads, different transport).
- `35_22_01`: `5A 01` + four table bytes + `A5`.
- No checksum, sequence, side byte or encryption.

###### Connection requirements

- Like the app, the profile requires the table's service with its write and
  notify characteristics, a write property matching the table's write type,
  and the Device Information service (`0x180A`). The `okin` row also requires
  the manufacturer characteristic. A missing requirement refuses the
  connection.
- The manufacturer is read once per connection before notifications are
  enabled; the generic Device Information read is skipped for this profile.
- Notifications stay enabled with angle sensing off, because the app only
  allows control after enabling them.
- No pairing, PIN or handshake exists.

##### Detection / Setup

OKIN and Star Bluetooth names, the Nordic UART service and the OKIN `62741523`
service are shared with other apps and bed types ([Okin 64-Bit](#okin-64-bit),
[Sleepy's BOX25](sleepys.md) and others), so they never select this profile.
Existing entries keep their bed type until you change it.

- The manufacturer match is case-sensitive and exact: `STAR` followed by a NUL
  byte selects `25_42_02`.
- A Star name beginning with `star254201` selects the three-motor app layout.
  Other supported names use the legacy layout. The layout and manufacturer
  checks are independent. Both layouts control head, feet and lumbar.
- Names such as `smartbed` have no dedicated table. With `auto`, Home Assistant
  requires a supported name so each link starts with its own command table.

| Variant | Meaning |
|---|---|
| `auto` (default) | Apply the app's name rule |
| `adjustable_lumbar_okin` | Always use the `okin` row |
| `adjustable_lumbar_star` | Always use the `star` rows; the manufacturer read still chooses between them |

- The name rule reads the raw Bluetooth name, not the entry's display name. HA
  stores the raw name at setup and on later real (non-address) observations; an
  address-like live name falls back to it.
- Use a fixed variant if Home Assistant sees a different name than the phone.
- In a two-address pair the variant belongs to each physical bed: separate the beds, set
  each bed, then combine them again.

###### Home Assistant setup

Choose **Adjustable bed (Lumbar) app** manually. OKIN and Star names and the shared services do not identify this app. `auto` applies the app's name rule: a name starting with `okin` uses the OKIN-service table; a name starting with `star` uses a Nordic UART table chosen by the Device Information manufacturer. Any other name needs a fixed variant. Head, foot and lumbar are fixed, as is the 100 ms refresh. For the three-motor layout, Home Assistant needs the bed's `star254201` Bluetooth name. The variant belongs to each physical bed: split a two-address pair before changing it.

#### Controls

##### Features

| Feature | Supported |
|---------|-----------|
| Motor Control | ✅ Head, Feet, Lumbar |
| Position Feedback | ❌ |
| Numbered memory | Recall 1 and 2 on the three-motor layout. Save and initialize on `35_22_01` only, with confirmation. |
| Named presets | Flat, Zero Gravity, Lounge, Incline and Anti-Snore. The card asks before saving a named preset. |
| Massage | Wave 1–3, combined intensity, on/off and refresh. The three-motor layout adds individual increases. `35_22_01` adds individual decreases, next mode and 10/20/30-minute timers to that layout. |
| Lights | Held toggle on all tables. The three-motor layout on `35_22_01` adds on/off and brightness steps. Enable the optional light entity to use the new on/off commands. |
| BLE Pairing | No application PIN or pairing handshake. |

##### Commands

<!-- generated:adjustable-lumbar-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | `25_42_02` | `35_22_01` | `36_33_04a` |
|---|---|---|---|
| head_up | `08 02 00 00 00 01 00 00 00 00` | `5A 01 03 10 30 00 A5` | `08 02 00 00 00 01 00 00 00 00` |
| head_down | `08 02 00 00 00 02 00 00 00 00` | `5A 01 03 10 30 01 A5` | `08 02 00 00 00 02 00 00 00 00` |
| feet_up | `08 02 00 00 00 04 00 00 00 00` | `5A 01 03 10 30 02 A5` | `08 02 00 00 00 04 00 00 00 00` |
| feet_down | `08 02 00 00 00 08 00 00 00 00` | `5A 01 03 10 30 03 A5` | `08 02 00 00 00 08 00 00 00 00` |
| lumbar_up | `08 02 00 00 00 10 00 00 00 00` | `5A 01 03 10 30 06 A5` | `08 02 00 00 00 10 00 00 00 00` |
| lumbar_down | `08 02 00 00 00 20 00 00 00 00` | `5A 01 03 10 30 07 A5` | `08 02 00 00 00 20 00 00 00 00` |
| stop | `08 02 00 00 00 00 00 00 00 00` | `5A 01 03 10 30 0F A5` | `08 02 00 00 00 00 00 00 00 00` |
| flat | `08 02 08 00 00 00 00 00 00 00` | `5A 01 03 10 30 10 A5` | `08 02 08 00 00 00 00 00 00 00` |
| anti_snore | `08 02 00 00 80 00 00 00 00 00` | `5A 01 03 10 30 16 A5` | `08 02 00 00 80 00 00 00 00 00` |
| lounge | `08 02 00 00 20 00 00 00 00 00` | `5A 01 03 10 30 12 A5` | `08 02 00 00 20 00 00 00 00 00` |
| incline | `08 02 00 00 40 00 00 00 00 00` | `5A 01 03 10 30 11 A5` | `08 02 00 00 40 00 00 00 00 00` |
| zero_g | `08 02 00 00 10 00 00 00 00 00` | `5A 01 03 10 30 13 A5` | `08 02 00 00 10 00 00 00 00 00` |
| save_anti_snore | `08 02 08 00 80 00 00 00 00 00` | `5A 01 03 10 30 93 A5` | `08 02 08 00 80 00 00 00 00 00` |
| save_lounge | `08 02 08 00 20 00 00 00 00 00` | `5A 01 03 10 30 91 A5` | `08 02 08 00 20 00 00 00 00 00` |
| save_incline | `08 02 08 00 40 00 00 00 00 00` | `5A 01 03 10 30 92 A5` | `08 02 08 00 40 00 00 00 00 00` |
| save_zero_g | `08 02 08 00 10 00 00 00 00 00` | `5A 01 03 10 30 90 A5` | `08 02 08 00 10 00 00 00 00 00` |
| light | `08 02 00 02 00 00 00 00 00 00` | `5A 01 03 10 30 71 A5` | `08 02 00 02 00 00 00 00 00 00` |
| wave_1 | `08 02 00 00 00 00 00 08 00 00` | `5A 01 03 10 30 52 A5` | `08 02 00 00 00 00 00 08 00 00` |
| wave_2 | `08 02 00 00 00 00 00 10 00 00` | `5A 01 03 10 30 53 A5` | `08 02 00 00 00 00 00 10 00 00` |
| wave_3 | `08 02 00 00 00 00 00 20 00 00` | `5A 01 03 10 30 54 A5` | `08 02 00 00 00 00 00 20 00 00` |
| massage_stop | `08 02 02 00 00 00 00 00 00 00` | `5A 01 03 10 30 6F A5` | `08 02 02 00 00 00 00 00 00 00` |
| massage_up | `08 02 00 00 0C 00 00 00 00 00` | `5A 01 03 10 40 60 A5` | `08 02 00 00 0C 00 00 00 00 00` |
| massage_down | `08 02 01 80 00 00 00 00 00 00` | `5A 01 03 10 40 61 A5` | `08 02 01 80 00 00 00 00 00 00` |
| massage_on | `08 02 00 00 01 00 00 00 00 00` | `5A 01 03 10 30 52 A5` | `08 02 00 00 01 00 00 00 00 00` |
| voice_stop | `08 02 00 00 00 00 00 00 00 00` | `5A 01 03 10 30 1F A5` | `08 02 00 00 00 00 00 00 00 00` |
| voice_head_up | — | `5A 01 03 10 40 00 A5` | — |
| voice_head_down | — | `5A 01 03 10 40 01 A5` | — |
| voice_feet_up | — | `5A 01 03 10 40 02 A5` | — |
| voice_feet_down | — | `5A 01 03 10 40 03 A5` | — |
| voice_lumbar_up | — | `5A 01 03 10 40 06 A5` | — |
| voice_lumbar_down | — | `5A 01 03 10 40 07 A5` | — |
| memory_1 | `08 02 00 01 00 00 00 00 00 00` | `5A 01 03 10 30 1A A5` | — |
| memory_2 | `08 02 00 04 00 00 00 00 00 00` | `5A 01 03 10 30 1B A5` | — |
| save_memory_1 | — | `5A 01 03 10 30 94 A5` | — |
| save_memory_2 | — | `5A 01 03 10 30 95 A5` | — |
| reset_memories | — | `5A 01 03 10 40 37 A5` | — |
| head_massage_up | `08 02 00` | `5A 01 03 10 30 60 A5` | — |
| head_massage_down | `08 02 00` | `5A 01 03 10 30 61 A5` | — |
| foot_massage_up | `08 02 00` | `5A 01 03 10 30 62 A5` | — |
| foot_massage_down | `08 02 00` | `5A 01 03 10 30 63 A5` | — |
| next_massage_mode | — | `5A 01 03 10 30 58 A5` | — |
| light_on | — | `5A 01 03 10 30 73 A5` | — |
| light_off | — | `5A 01 03 10 30 74 A5` | — |
| light_up | — | `5A 01 03 10 30 80 A5` | — |
| light_down | — | `5A 01 03 10 30 81 A5` | — |
| white_light | — | `5A 01 03 10 30 89 A5` | — |
| Connect status query | `00 0B` | `5A 0B 00 A5` | `00` |
| Massage status query | `02 04` | `5A B0 00 A5` | `02 04` |
| Massage timer, 10 min | — | `5A E0 04 07 01 00 00 A5` | — |
| Massage timer, 20 min | — | `5A E0 04 07 02 00 00 A5` | — |
| Massage timer, 30 min | — | `5A E0 04 07 03 00 00 A5` | — |
<!-- /generated -->

#### Timing

##### Timing and controls

After subscribing, Home Assistant sends the table's status query at 100 ms and
massage query at 400 ms. Held commands refresh every 100 ms. Release sends STOP
immediately and again after 100 ms, including on cancellation.

Ordinary motor buttons use the configured pulse count. Alternate voice motor
commands are disabled diagnostic buttons. If enabled, each runs for a bounded
pulse of up to one second and sends the table's release sequence. On
`35_22_01`, an explicit Stop also uses the app's voice interrupt. On the other
tables, it taps Head up before release if a recalled position may still be
running. A named preset save holds the app's save key for six seconds.
Home Assistant sends the numbered save key directly after confirmation so it
does not first recall a position.

The `save_preset` action verifies the `35_22_01` table on the active connection
of every selected receiver before sending a numbered save key. Saving to both
sides in one call requires concurrent Bluetooth connections. With sequential
connections, select one side per call. The three-motor layout can recall
numbered presets on either Star table.

The three-motor massage controls refresh after release. Decrease, next mode,
next timer and timer selection need a current active massage report. The timer
select waits for bed feedback to show the chosen duration. Massage Off uses
the app's ungated voice command when current feedback is unavailable. Choose
the idle or always-connected mode if you want feedback to stay available
between controls.

#### Notifications

On `35_22_01`, reports beginning with `A5 0B` carry massage time, wave and head
and foot intensity. The timer reads the time word in bytes 4–5, rounded up in
units of 600. The low nibble of byte 6 gives wave. Byte 7 carries foot in the high
nibble and head in the low nibble. A light field of 1 in the high nibble of
byte 15 calls for the white-light command and a follow-up query 300 ms later.
These operations belong to the connection that delivered the report. Raw
notifications on `25_42_02` and `36_33_04a` remain available in diagnostics.
No table reports motor positions.

#### Evidence

The protocol comes from Adjustable bed (Lumbar) Android version code 43.
Physical effects and memory storage for this version remain unverified.

### Rize Home (Remedy III / Contempo IV)

**App:** [Rize Home](https://play.google.com/store/apps/details?id=com.okin.rize) 1.1.2 (12), `com.okin.rize`

**Status:** Not yet tested

#### Setup

Choose **Rize Home app**, then select the product, **Remedy III** or **Contempo IV**.
**Reconfigure** can change this selection later. A shared `smartbed` name is only an
app candidate, never an automatic product or protocol identification. Rize Beds
(Kaidi), the older Rize CST apps and Resident Adjustable Base are separate routes.

The app uses the UART roles below without proprietary authentication. HA owns
connection retries, timeout, adapter/proxy selection and ATT MTU negotiation.
Android requests MTU512 after its settling delay; every Rize Home record fits
inside the minimum ATT payload. HA subscribes before startup massage queries,
retries a failed notification subscription once, and rejects missing GATT roles.
There is no bed identity, capability or motor-position query.

#### Controls

<!-- generated:rize-home -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Profile | Bed type | Motors | Presets | Programmable | Poll query starts |
|---|---|---|---|---|---|
| rize_home_remedy_iii | `rize_home` | head, foot, lumbar, elevate | reading, memory, anti_snore, leisure, flat, zero_g | reading, memory, anti_snore, leisure, zero_g | +0 ms, +100 ms |
| rize_home_contempo_iv | `rize_home` | head_tilt, head, foot, lumbar, elevate | anti_snore, leisure, flat, zero_g | anti_snore, leisure, zero_g | +0 ms |

| Role | UUID |
|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Write without response | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify / indicate | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

| Action | Frame |
|---|---|
| head_tilt_up | `05 02 40 00 00 00` |
| head_tilt_down | `05 02 80 00 00 00` |
| head_up | `05 02 00 00 00 01` |
| head_down | `05 02 00 00 00 02` |
| foot_up | `05 02 00 00 00 04` |
| foot_down | `05 02 00 00 00 08` |
| lumbar_up | `05 02 00 00 00 10` |
| lumbar_down | `05 02 00 00 00 20` |
| elevate_up | `05 02 00 00 00 40` |
| elevate_down | `05 02 00 00 00 80` |
| leisure | `05 02 00 00 40 00` |
| zero_g | `05 02 00 00 10 00` |
| anti_snore | `05 02 00 00 80 00` |
| flat | `05 02 08 00 00 00` |
| memory | `05 02 00 01 00 00` |
| reading | `05 02 00 00 20 00` |
| light | `05 02 00 02 00 00` |
| massage_on | `05 02 00 08 00 00 00` |
| massage_off | `05 02 02 00 00 00 00` |
| massage_head_up | `05 02 00 00 08 00 00` |
| massage_head_down | `05 02 00 80 00 00 00` |
| massage_foot_up | `05 02 00 00 04 00 00` |
| massage_foot_down | `05 02 01 00 00 00 00` |
| massage_up | `05 02 00 00 0C 00 00` |
| massage_down | `05 02 01 80 00 00 00` |
| massage_toggle | `05 02 00 00 01 00 00` |
| massage_mode | `05 02 10 00 00 00 00` |
| massage_timer | `05 02 00 00 02 00 00` |
| motion_on | `05 02 00 02 10 00 00` |
| motion_off | `05 02 00 02 80 00 00` |
| reset_memories | `05 02 08 00 10 00` |
| stop | `05 02 00 00 00 00` |
| voice_stop | `05 02 00 00 00 03 00` |
| query | `00 B0` |

| Operation | Timing |
|---|---|
| Held refresh | 200 ms |
| Once writes | +0 ms, +200 ms, +400 ms |
| Program / reset / sensor | 6000 ms |
| Intensity poll | 1500 ms |
| Massage release | STOP at +200 ms; query 300 ms later |
| Startup settling | 350 ms |
| Subscription retry | once after 1000 ms |
<!-- /generated -->

The product chooses the normal motor/preset/massage controls. Remedy has one
MEMORY action, exposed as slot 1; the app method called m5 does not mean slot 5.
Save buttons stream the matching recall frame. Reset streams FLAT+ZG. Motion
sensor buttons stream the corresponding ZG/LIGHT or ANTI-SNORE/LIGHT chord.
Under-bed lighting is a toggle, with no readable light state or discrete on/off.
A press ends with a STOP, as when the finger lifts in the app. Home Assistant always
sends the button STOP here, also while the source is set to speech, because the
speech STOP would end a running position. The spoken "light" has no STOP.

Disabled-by-default **Voice action** entities expose all actions of the app's
common dispatcher, including actions absent from one product's screen.
These are app actions, not confirmation of extra physical motors or presets.
Speech acquisition and phrase aliases are phone features; use HA's own voice
facilities to call these actions. An explicit command-source selector exposes
the app's sticky button/speech branch without requiring a microphone.

#### Timing

One sender owns the repeat schedule. A later sender replaces that schedule;
already submitted writes remain serialized. Button presets and massage refresh
while held. Speech presets, massage and light use the once burst without an automatic STOP;
voice motors remain held, bounded and released by HA. Button STOP has six bytes,
speech STOP seven. Changing source during an operation does not redirect cleanup.
While a preset may run, a pressed Stop sends the speech STOP for one refresh
interval and then the button STOP, whichever source is selected; see
[Scheduling and cancellation](../COMMAND_LIFECYCLE.md#stop).
Programming retains the source-dependent sender and the full save duration.

Intensity holds poll while the gesture is active. Remedy's second query replaces
the first query's repeat timer; Contempo has no second query. Massage release
starts a STOP burst, then its query replaces that burst before its third write.
HA bounds all held operations, cancels the poll with its owner and retains the
scheduler resource until release completes. UI sensor chords release with STOP;
the direct speech sensor command ends its refresh without inventing a STOP.

#### Notifications

Only `A5 0B 0E` packets at least nine bytes long are parsed. The app checks only
three bytes before its callback and may throw on truncated input; HA drops that
input. Neither product buffers fragments or validates an invented checksum.

Remedy's timer index is ceil(((b4 << 8) + b5) / 600). Combined intensity is
ceil(b7 / 2). The b8-derived quantity is computed/logged by Android and is not
persisted or exposed as separate foot state. Contempo independently stores
floor(b4 / 2), raw b6 mode, b7 head and b8 foot. Active means timer index is nonzero.
The app labels timer choices 10/20/30 minutes; HA preserves the index rather than
guessing calibration or ranges. No position, light, firmware or acknowledgement
state is inferred from these values.

HA binds the parser and every write to the captured connection. Disconnect
invalidates callbacks and state before awaiting notification cleanup. Old timers
cannot target another connection. Android's unconditional Contempo callback
clear and uncancelled page timers are not reproduced.

#### Services

Use standard motor/STOP, memory and `hold_control` actions. Controls named
`voice_<action>` select the speech branch and retain that source, just as the
app does. Normal product controls reject unavailable capabilities before writing.
All motors and held buttons share one scheduling resource because STOP is global.
There is no native side selector; separate addresses can use HA's paired facade.

#### Evidence

Based on Rize Home 1.1.2 (`com.okin.rize`).
The original 34 literals, 39 semantic rows and eight parser cases are replayed by
`tests/test_rize_home.py`. The existing codec's prefixed-record/request encoders
reproduce all literals, including the fixed prefix on different record lengths.

External owners can validate discovery/GATT, press/release and voice
STOP, programming/reset effects and real notification ranges. Phone UI, audio, local locks/themes,
manual/PDF infrastructure and generic network/account/OTA SDK surface are outside
the direct BLE bed product boundary.


### OKIN Motion Bed

**App:** [OKIN Motion Bed](https://apkpure.com/okin-motion-bed/com.okin.motionbed) 1.0 (2), `com.okin.motionbed`

**Status:** Not yet tested

#### Setup

Choose **OKIN Motion Bed app** (`com.okin.motionbed`) explicitly and select the
bed's MAC. Detection: none. The app scans without name, service or manufacturer
filters. Shared advertisements do not identify this app. Home Assistant retains
MAC ownership and checks fresh Bluetooth reachability; rescanning never retargets
an entry by a row index. One fixed layout is offered. The saved generic motor
count is a compatibility field, not proof of physical actuator count. There is
no app authentication, PIN, pairing handshake, query or startup write.

#### Controls

The dashboard card and covers expose Back, Feet and **Middle controls (lumbar
icon)**. The middle commands are named head in the app but drawn as lumbar;
no physical head/lumbar or combined-motor interpretation is assumed. There are
no measured positions, ranges or light-state entities.

Flat, Zero-G and Memory A/B recall and programming use separate explicit actions.
Repeated recalls always recall. **Stop preset** sends the distinct preset-stop
frame that Android sends on a second same-preset tap. Global Stop sends manual
STOP and preset STOP, so it covers either class of movement. The **Bed light**
switch sends light parameter 1 for on and 0 for off, the order of the app's own
button. Not tried on a real bed.

Android shares a last-button/count toggle between presets, lights and phone
flashlight. An initial memory long-save retains count -1, so the next same-slot
Android tap is a no-op; prior count 0 recalls and count 1 stops. HA does not carry
that incidental UI coupling into explicit recall/program actions, does not report
pre-submit success as bed confirmation, and sends no invented reset command.

<!-- generated:okin-motionbed -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Service | Characteristic | Mode |
|---|---|---|---|
| Control | last matching service in Android UUID order | `0000ffe9-0000-1000-8000-00805f9b34fb` | write with response; requires write property |
| Notification | last matching service in Android UUID order | `0000ffe4-0000-1000-8000-00805f9b34fb` | notify when supported; subscription failure does not gate writes |

| Action | Word | Final frame |
|---|---|---|
| back up | `0x00000001` | `E5 FE 16 00 00 00 01 05` |
| back down | `0x00000002` | `E5 FE 16 00 00 00 02 04` |
| middle up | `0x00000005` | `E5 FE 16 00 00 00 05 01` |
| middle down | `0x0000000A` | `E5 FE 16 00 00 00 0A FC` |
| legs up | `0x00000004` | `E5 FE 16 00 00 00 04 02` |
| legs down | `0x00000008` | `E5 FE 16 00 00 00 08 FE` |
| stop | `0x00000000` | `E5 FE 16 00 00 00 00 06` |
| preset stop | `0x21000000` | `E5 FE 16 21 00 00 00 E5` |
| zero g | `0x21000001` | `E5 FE 16 21 00 00 01 E4` |
| flat | `0x21000002` | `E5 FE 16 21 00 00 02 E3` |
| memory 1 | `0x21000004` | `E5 FE 16 21 00 00 04 E1` |
| memory 2 | `0x21000006` | `E5 FE 16 21 00 00 06 DF` |
| save memory 1 | `0x20000014` | `E5 FE 16 20 00 00 14 D2` |
| save memory 2 | `0x20000016` | `E5 FE 16 20 00 00 16 D0` |
| light parameter 0 | `0x31000000` | `E5 FE 16 31 00 00 00 D5` |
| light parameter 1 | `0x31000001` | `E5 FE 16 31 00 00 01 D4` |

Held directions refresh every 200 ms, then send 1 manual STOP. Memory slots: 2.
Presets, memory programming and light parameters write once.
<!-- /generated -->

#### Timing

The generated table gives this app's hold cadence. Releasing, cancelling or
replacing a hold ends the cancellable refresh and sends manual STOP with a fresh
cancellation event. All controls serialize on one bed-wide movement resource.
The card uses bounded, renewable holds with a side-scoped release action, so
pointer-up/cancel sends only the held command's manual STOP. A finite HA tap
uses the configured pulse count at the app cadence. The Android SDK's FIFO can
leave queued refreshes ahead of STOP; HA writes directly under its command lock.
No hardware watchdog is assumed. HA owns bounded reconnect/backoff and intentional
idle disconnection; every new session reselects GATT roles and subscriptions.

#### Notifications

FFE4 is subscribed when it supports notify. No subscription acknowledgment gates
commands. Android only forwards an E2FE16 prefix to an event with no consumer;
HA keeps raw diagnostic bytes and exposes no invented alarm, capability, light
or position interpretation. Short packets are safe. Old-session callbacks are
ignored. Writes require the app SDK's write property and use response mode;
the exact inherited Android writeType remains a physical validation question.

#### Services

Standard `goto_preset`, `save_preset`, `hold_control` and `stop` actions cover
the controls alongside the entities. `hold_control` accepts `back_up/down`,
`middle_up/down` and `legs_up/down`. Memory slots 1/2 are A/B. Light parameter
and preset-stop buttons are also callable through `button.press`.

#### Evidence

Based on `com.okin.motionbed` 1.0 (2); the existing gateway encoder reproduces
all its commands. Not yet tested on hardware: owners can help confirm mechanical
mappings, light polarity, memory/preset behavior, release latency, GATT
properties, reconnect ordering and what the notifications mean.

### Simmons Blue

**App:** [Simmons Blue](https://play.google.com/store/apps/details?id=com.okin.simmonsBlue) 1.0.0 (30), `com.okin.simmonsBlue`

**Status:** Not yet tested

#### Setup

Choose **Simmons Blue app** and select the layout shown in the app. A Bluetooth
name starting with `SmartBed` can offer this app during discovery. Choose the
layout explicitly because several bases share the same name and service.
Set up separate Bluetooth addresses individually before combining them.
Each physical bed keeps its own layout. The combined device offers the
movement buttons and presets that both layouts support.

#### Controls

Every layout has movement buttons, Flat, two memory slots and a light toggle.
iD Motion layouts add Relax, TV and Anti-snore. The integration shows the
movement buttons in groups because the physical sections moved by each
button still need to be confirmed on a bed. The bed sends alarm reports.

<!-- generated:simmons-blue -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Additional held controls |
|---|---|
| Simmons E Balance | `first_up`, `first_down` |
| iD Motion 2 motors | `first_up`, `first_down`, `second_up`, `second_down`, `flat`, `relax`, `tv`, `anti_snore` |
| iD Motion 3 motors | `first_up`, `first_down`, `second_up`, `second_down`, `flat`, `relax`, `tv`, `anti_snore`, `combined_up`, `combined_down` |
| iD Motion 4 motors | `first_up`, `first_down`, `second_up`, `second_down`, `flat`, `relax`, `tv`, `anti_snore`, `combined_up`, `combined_down`, `incline` |

| Control | Frame | Layouts |
|---|---|---|
| `stop` | `05 02 00 00 00 00 00` | All |
| `first_up` | `05 02 00 00 00 01 00` | Simmons E Balance, iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `first_down` | `05 02 00 00 00 02 00` | Simmons E Balance, iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `second_up` | `05 02 00 00 00 04 00` | iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `second_down` | `05 02 00 00 00 08 00` | iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `incline` | `05 02 00 00 00 10 00` | iD Motion 4 motors |
| `combined_up` | `05 02 00 00 00 50 00` | iD Motion 3 motors, iD Motion 4 motors |
| `combined_down` | `05 02 00 00 00 A0 00` | iD Motion 3 motors, iD Motion 4 motors |
| `memory_1` | `05 02 00 01 00 00 00` | All |
| `memory_2` | `05 02 00 04 00 00 00` | All |
| `anti_snore` | `05 02 00 00 80 00 00` | iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `tv` | `05 02 00 00 40 00 00` | iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `relax` | `05 02 00 00 10 00 00` | iD Motion 2 motors, iD Motion 3 motors, iD Motion 4 motors |
| `flat` | `05 02 08 00 00 00 00` | All |
| `light` | `05 02 00 02 00 00 00` | All |

| Operation | Frame |
|---|---|
| Query alarm 1 | `00 C0` |
| Query alarm 2 | `00 D0` |
| Query alarm 3 | `00 E0` |
| Alarm 1, Monday 07:30, Memory 1 | `07 05 82 05 07 1E 00 01 00` |
| Turn off alarm 2 at 08:15 | `07 06 00 09 08 0F 00 00 00` |
| Clock (2026-11-24 13:45:06 local) | `07 04 1A 0B 18 02 0D 2D 06` |

| Behavior | Value |
|---|---|
| Write | Nordic UART, with response |
| Held refresh | 200 ms |
| Release | 1 STOP |
| Memory save hold | 5500 ms |
| Alarm modes | Flat (9), Relax (2), TV (3), Anti-snore (4), Memory 1 (5), Memory 2 (6) |
<!-- /generated -->

#### Timing

E Balance sends Flat once. On iD Motion you can hold Flat like a movement
button. On release, the integration sends STOP on the same connection.
Stop can reopen a released connection after a recall. For up to 45 seconds
after a position recall, it sends two presses of the first direction key
200 ms apart, then releases. A direction key ends that window.
Use the card's memory save mode or **Save preset** to request programming.
The integration uses the app's longer memory press. Check the recalled
position on your bed to confirm it saved.

#### Notifications

Enable the diagnostic **Refresh alarms** button to query all three slots.
The alarm sensors show slot time, enabled state, wake action and repeat days.
The integration briefly waits for alarm reports before releasing the
connection and keeps the last reported settings across reconnects.

#### Services

| Action | Simmons Blue fields |
|--------|---------------------|
| [Set alarm](../SERVICES.md#set_alarm) | `slot` 1–3, `enabled`, local `time`, optional `weekdays` and `wake_action`. Omit weekdays for a one-time alarm. Turning off keeps the time, days and wake action the bed reported. |
| [Set bed clock](../SERVICES.md#sync_clock) | Use the target and optional `side`. The integration also sets the local clock when it connects. |
| [Hold control](../SERVICES.md#hold_control) | Use a `control` supported by the layout and a `duration`. |
| [Go to preset and Save preset](../SERVICES.md#movement-and-memory) | Set `preset` to 1 or 2. |

The `lounge` alarm action selects Relax. Relax, TV and Anti-snore positions
are available on iD Motion layouts.

#### Evidence

Based on Simmons Blue 1.0.0 (30).

### N32 Motion Bed

**App:** [N32 Motion Bed](https://play.google.com/store/apps/details?id=com.okin.simmonskorea) 1.1.14 (38), `com.okin.simmonskorea`

**Status:** Not yet tested

#### Setup

Choose **N32 Motion Bed app** (`com.okin.simmonskorea`) explicitly. The app
accepts nonempty platform names beginning with `smartbed` or `n32 motionbed`,
ignoring case. These shared names offer an app choice, and the Nordic UART
service alone does not identify this app. Confident receiver detection wins.
Optional company 89 identity reverses the whole payload, then takes bytes
1 through 6; it never determines the control address, admission or sides.

The profile fixes its three UI groups, disables angle sensing, light and
massage, and owns its protocol and refresh cadence. Ordinary cover movement
keeps the user's pulse count. No PIN, bonding, model selection or single-address
side controls are required. Two independently configured physical receivers can
use HA's two-address pairing; the app itself has no physical sides.

#### Controls

Upper drives the app's combined upper mask. Lower and Cervical use their own
UI masks; no individual upper motors or other anatomy are exposed. Flat, M1,
M2, M3, Relax, TV and Zero-G retain the app's labels. The generated N32 key
table lists the frames. Memory programming has no distinct opcode: the app
holds the same preset frame and displays a saved tip at its frame-button
threshold. `hold_control` permits that bounded gesture without claiming
firmware save success. No massage, light or position telemetry is created.

<!-- generated:n32-session -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID |
|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Write, with response | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify or indicate | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

| Operation | Frame | Schedule |
|---|---|---|
| Query slot 1 | `00 C0` | startup and on request |
| Query slot 2 | `00 D0` | startup and on request |
| Query slot 3 | `00 E0` | startup and on request |
| Clock (2026-11-12 23:59:01) | `07 04 1A 0B 0C 04 17 3B 01` | connect +500 ms |
| Delete slot 1 | `07 05 00 00 00 00 00 00 01 00` | then query the same slot |
| Delete slot 2 | `07 06 00 00 00 00 00 00 01 00` | then query the same slot |
| Delete slot 3 | `07 07 00 00 00 00 00 00 01 00` | then query the same slot |
| Slot 1, Monday 06:30, M1 | `07 05 82 05 06 1E 00 01 01 00` | set then query slot 1 |

| Property | Value |
|---|---|
| Held refresh | 200 ms |
| Frame-button threshold | 5300 ms |
| Release | 1 STOP |
| Alarm slots | 1, 2, 3 |
| Alarm modes | none: 0, m1: 5, m2: 6, m3: 4, flat: 9 |
<!-- /generated -->

#### Timing

Held actions write immediately and refresh at the profile's interval, then
send an explicit STOP on release, cancellation or deadline. Frame buttons also
stop at their app threshold. Cover pulse counts and renewable card leases are
independent. Missed refresh ticks are skipped after a slow acknowledged write;
write latency never adds another refresh period to the requested duration.
Captured link/characteristic ownership prevents old cleanup from writing into
a new connection. HA schedules commands per selected physical target. An
explicit Stop within 45 seconds of recall sends two Upper up writes 200 ms
apart, then the ordinary STOP. A completed memory-save hold clears the
recall window.

Connection startup subscribes before querying all three of the app's slots,
then calibrates the clock. The generated session table gives the roles and
schedule. The clock is generated when its queued write dispatches. HA's
Bluetooth stack negotiates MTU and handles adapters/proxies; the Android
plugin's MTU request is not a firmware requirement.

#### Notifications

Complete A5 slot replies update the alarm sensors with time, enabled, mode,
week, raw `ab` and `soft` fields, and whether the report belongs to this
connection. Short packets, ignored ACKs and unobserved massage branches create
no telemetry. Low-bit weeks on enabled alarms become once in the app callback.
Deletion is tested before old-field preservation: a fully cleared reply
removes the row, whereas disabled nonempty replies retain previous mode/week.
Phone music is local and has no wire field.

Display records survive controller recreation on the same physical coordinator;
freshness and write admission do not. A missing or stale slot is never treated
as an empty inventory. Disable queries its slot and checks its current report,
including after reconnect. An already disabled slot needs no overwrite. Full
set supplies every editable field, and delete explicitly clears every field.
Only actual callback reports update sensor values.

#### Services

[`adjustable_bed.set_alarm`](../SERVICES.md#set_alarm) sets or disables slots 1
through 3 (`slot`). Turning an alarm on needs a time; `weekdays` (empty or left out for once)
and `wake_action` (`none` by default, or `memory_1`, `memory_2`, `memory_3`,
`flat`) are optional;
`enabled: false` disables the slot and keeps its time.
[`adjustable_bed.n32_motion_bed_delete_alarm`](../SERVICES.md#n32_motion_bed_delete_alarm)
deletes slot 1, 2 or 3 (`slot`) with `confirmed: true`, as the app's delete
button on an alarm does. **Refresh alarms** queries all three slots. All targets
pass profile/session admission before a requested mutation. Each write rechecks
its live session; disable also rejects a changed report while waiting for the
wire.

Recurring masks retain the app's high bit with Sunday in bit 0. Once and a
retained empty recurring mask use the next scheduled weekday in the same order.
The app sends a one-time Sunday as 128, which is the repeat bit without a day;
HA sends Sunday's bit. Disable retains fields and follows the same once conversion.
Delete bypasses that conversion, zeros all editable fields and queries the
same slot. No capacity beyond these three UI slots is asserted.

#### Evidence

Based on `com.okin.simmonskorea` 1.1.14 (38).
The 20 raw masks, original 28 vectors and 36 corrected alarm/identity cases
are preserved in the N32 test fixture. The former `v-alarm-delete-3` is a
retained-fields disable, distinct from cleared UI deletion. Physical behavior
and firmware save/stop effects await testing by owners.

### Resident Adjustable Base

**App:** [Resident Adjustable Base](https://play.google.com/store/apps/details?id=com.okin.resident.release) 1.0.0 (1), `com.okin.resident.release`

**Status:** Not yet tested

#### Setup

1. Choose **Resident Adjustable Base app**. There is no model or remote question.
2. Put the base in [pairing mode](../TROUBLESHOOTING.md#putting-the-bed-in-pairing-mode)
   so Home Assistant can bond with it.

The layout is fixed: two motors and massage, with **Read bed position** off.
**Movement per tap** still sets how far one tap moves. For two receivers, add
each one and combine them; each keeps its own app. Left and Right controls on
one receiver are not supported.

Choose **Resident Adjustable Base app** (`com.okin.resident.release`). Shared
Okin service and name matches offer it as a candidate alongside existing
receivers. Accepted name prefixes also offer a low-confidence candidate when
no service UUID is advertised; the connection check validates the exact GATT
roles before controls are available. Confirm the app explicitly: these names do not identify its wire
format by themselves. The app reads the platform Bluetooth device name;
Home Assistant's discovery gate uses the advertised local name, so a receiver
whose names differ may need manual setup. All selected receivers use one fixed
profile. There is no model, remote code or alternate catalog choice, and the
model-read result does not change controls.

The layout is fixed at two axes, with massage enabled and angle sensing off.
The app needs all three GATT roles below. It requests no app-specific PIN,
authentication or bonding sequence, but the base refuses an unencrypted link,
so this profile **requires BLE pairing** (see Evidence). Bond once while the
base is in [pairing mode](../TROUBLESHOOTING.md#putting-the-bed-in-pairing-mode).
A startup write that fails with a GATT security error starts the integration's
pairing recovery.
Two-address pairs retain independent profiles; there is no one-address side
selector or bed-side synchronization command.

<!-- generated:resident-session -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Service | Characteristic |
|---|---|---|
| Control (with response) | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-52f9-8864-b1ab-3b3a8d65950b` |
| Notification | `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741625-52f9-8864-b1ab-3b3a8d65950b` |
| Model read (ignored) | `0000180a-0000-1000-8000-00805f9b34fb` | `00002a24-0000-1000-8000-00805f9b34fb` |

| Operation | Frame | Schedule |
|---|---|---|
| Massage query | `00 04` | now and +300 ms on startup and massage release |
| Clock query | `08 02 E1 80 01` | 100 ms after clock setting |
| Local clock (2026-11-10 07:08:09) | `E7 80 01 7E 0A 0A 07 08 09` | once at connect +300 ms, also manual sync |

Model read: connect +1000 ms; notification retry gaps: 350/350/300 ms. Name
prefixes (case-insensitive): `okin`, `smartbed`.
<!-- /generated -->

#### Controls

The generated [Resident key table](#resident-adjustable-base-keys) lists every
control word. Back and legs move separately or together in the same direction.
Flat, Zero-G, TV/PC, Lounge, Anti-snore and M1/M2 are recalls. M1/M2 are two
slots, with no memory programming. The underbed lamp is toggle-only. Massage
has a global start/toggle, stop, strength up/down and timer cycle; it has no
independent head/foot controls or wave modes. No position feedback is available.

#### Timing

See [hold timing](#hold-and-release-timing) for the profile's refresh and two-STOP release.
Refresh, STOP and query schedules use monotonic deadlines, so acknowledged
write latency does not accumulate into their intervals. Every touch control,
including presets, lights and massage, may be held; a
normal HA button sends one press and the release. Motor taps use the configured
pulse count; renewable holds end on release or the integration's lease limit.
Only the explicit combined-axis keys are supported, without arbitrary motor
composition. Massage releases interleave a query with each STOP. Both STOPs
are attempted after cancellation or a write failure, using a fresh cancel event.
Within 45 seconds of a position recall, a pressed Stop sends two Back up
writes 300 ms apart before that same two-STOP release.

Startup awaits notification enablement and its retries, the clock sequence,
model read and massage queries before admitting commands. It runs once per
connection, with pending writes and notification callbacks bound to that link.
It does not reproduce the Android app's overlapping readiness callbacks or
its already-enabled notification disable/retry race. A disconnect discards
buffered fragments and timer state. Lost radio connectivity cannot guarantee
physical STOP delivery.

#### Notifications

The Resident parser consumes only the unsigned timer selector at byte 10 of
an assembled `09 0B` report. Codes 1, 2 and 3 select the app's 10, 20 and
30 minute indicators, exposed as **Massage timer**. Other codes leave the
sensor unknown. This is a selected timer, not a countdown or proof of massage
power or intensity. Short matching frames are ignored instead of reproducing
the app's bounds error. Tiny chunks leave a pending fragment unchanged; a
20-byte current chunk with bytes 1/2 `FE 16` replaces the pending fragment.
The next accepted chunk is appended before dispatch. Model information and
clock replies do not publish state.

#### Services

Standard movement and preset actions, `hold_control` for every named profile
key except STOP, and `move_simultaneously` for back/legs in one direction.
The **Refresh massage timer** button repeats the query. The
`adjustable_bed.sync_clock` action sets the bed's binary local calendar fields using Home Assistant's
time zone, then query the clock. Clock setting is unrelated to motor calibration.

#### Evidence

Resident 1.0.0 proves the single fixed profile,
all command builders, response handling and lifecycle timings from Resident
1.0.0. Its test vectors are in `tests/fixtures/resident_vectors.json` and the
N-frame command census.

A Nectar Premier base proved the link security the APK cannot show: a Bluetooth
capture of the iPhone app and a replay over an ESPHome proxy (see
[Custom OKIN pairing and session](#custom-okin-pairing-and-session)). Its motor
writes fail with ATT Insufficient Authorization until the link is encrypted with
a bond and the clock record and clock query were written on that connection.
This profile's own startup and controls have not yet run on that hardware.

### DANDY HOME

**App:** DANDY HOME for Android 1.0.51 (63), `com.dandyhome.app`

**Status:** Not yet tested

#### Setup

Choose **DANDY HOME app** and confirm that the Android app already moves the
head and foot of the selected single-address receiver. Setup and Reconfigure
verify the device address and the write characteristic on a live connection.
The route is available by explicit selection only. It uses one receiver per
entry and does not require a Bluetooth bond. An ESPHome proxy must support
clearing its own GATT cache so Home Assistant can verify the write role after
reconnecting through the same proxy.

#### Controls

The bed has two heads side by side and one foot. The **Left head** and **Right
head** covers are the app's left and right column, and Legs is the foot between
them. The `timed_move` action calls them `back` and `head`.
Holds on multiple covers send a combined word. Releasing
one cover updates the remaining movement. Releasing every cover or pressing
Stop sends a zero word on the original connection. The app sends that word around every
preset as well, and the bed goes on, so for 45 seconds after a preset Stop taps both
heads up first.
Flat, Zero gravity, Snooze and Memory 1–3 use short recall. Each has a Save
action that sends the app's longer hold.

<!-- generated:dandy-home-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Service | Write characteristic | Write mode |
|---|---|---|
| 6e400001-b5a3-f393-e0a9-e50e24dcca9e | 6e400002-b5a3-f393-e0a9-e50e24dcca9e | Without response |

| Control | Okin N-frame |
|---|---|
| Left head up | `05 02 00 00 00 01 00` |
| Left head down | `05 02 00 00 00 02 00` |
| Legs up | `05 02 00 00 00 04 00` |
| Legs down | `05 02 00 00 00 08 00` |
| Right head up | `05 02 00 00 00 40 00` |
| Right head down | `05 02 00 00 00 80 00` |
| Stop | `05 02 00 00 00 00 00` |
| Flat | `05 02 08 00 00 00 00` |
| Zero gravity | `05 02 00 00 10 00 00` |
| Snooze | `05 02 00 00 80 00 00` |
| Memory 1 | `05 02 00 00 20 00 00` |
| Memory 2 | `05 02 00 04 00 00 00` |
| Memory 3 | `05 02 00 01 00 00 00` |

| Timing | Value |
|---|---|
| Hold refresh | 300 ms |
| Maximum hold | 30 s |
| STOP offsets | 0, 60, 150 ms |
| Recall | 3 writes within 1.5 s |
| Save | 19 writes at 300 ms intervals |

| Alarm dialect | Query | Clock example | Alarm example | Clear |
|---|---|---|---|---|
| VERSION_6 | `E2 80 03 00 9A` | `E7 80 01 7E 0B 03 05 07 09 F6` | `ED 80 03 06 2D 83 0E 00 00 00 00 00 00 00 00 CB` | `ED 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8F` |
| BOX_INFO | `2A 00 00 03 81 01 01` | `AA 00 00 03 01 07 1A 0C 03 04 05 07 09` | `AA 00 00 03 02 07 01 83 02 01 06 2D 00` | `AA 00 00 03 02 07 01 00 00 00 00 00 00` |
| LEGACY | `00 C0` | `07 04 1A 0C 03 04 05 07 09` | `07 05 83 02 06 2D 00 01 00` | `07 05 00 00 00 00 00 00 00` |
<!-- /generated -->

#### Timing

A recall first attempts STOP, then sends the first recall frame before the next
STOP slot. Both writes must finish before that slot. The two delayed STOP
attempts run before the remaining recall writes. Press the same preset again
to cancel a recall that is still running. A failure, cancellation or missed
ordering deadline ends the recall with STOP on its original link if still
available. A successful recall ends after the last recall write.
A confirmed save begins the same sequence and keeps sending the preset every
300 ms for the app's 5.6-second save window. The receiver supplies no save receipt.

#### Notifications

Enable **Refresh alarm status** and **Bed alarm scheduled** under Diagnostics.
The sensor shows what the receiver reported, including the first alarm's time,
days, repeat setting, wake position and whether it reported additional alarms.
A preset the receiver reports outside the supported list appears as **Unknown**.
The sensor goes unknown if the connection closes or a table write is awaiting
verification. Enable an idle or always-on Bluetooth connection when inspecting
and clearing an alarm so the same connection stays open between actions.

Clock and alarm operations require acknowledged writes and notifications or
indications. Home Assistant uses the receiver's recent advertisement to choose
the probe order and the reply on the same link to identify its format. It
reads the alarm before changing the clock, including on Legacy receivers.

If the STOP after a movement fails or the connection drops before it is sent,
alarm queries stay blocked across reconnects until a later STOP goes through.
On a local BlueZ connection where the receiver's advertisement or saved alarm
profile qualifies it, the receiver must acknowledge that STOP. Through an
ESPHome proxy, or while the alarm dialect is only a guess, no acknowledgment
can be trusted, so sending STOP without an error is enough.

#### Services

Use `adjustable_bed.set_alarm` to set, update or clear the first alarm. A new
schedule needs at least five seconds before its next occurrence. Choose
`anti_snore` to wake to the bed's Snooze position. Home Assistant checks the
table before writing and verifies any change with another read. If an action
targets multiple DANDY HOME receivers, Home Assistant reads each table before
sending the first setting. Movement, preset recall or STOP can interrupt the
exchange. Refresh the status after an interruption to see what is on the bed.

For an alarm set outside Home Assistant, press **Refresh alarm status**, review
the reading, then call `adjustable_bed.set_alarm` with `enabled: false` and
`confirm_custom_position: true`. This also works for an unrecognized wake
position. Refresh again if the alarm or Bluetooth connection changes. After the
bed reports no schedule, an identical alarm recreated in the app needs a new
review and confirmation. An interrupted table write also requires review and
confirmation before a later clear. If the receiver reports additional alarms,
manage them in the DANDY HOME app.

`adjustable_bed.sync_clock` writes the current local clock for the selected
dialect. A positively identified receiver can also sync when it connects.
Home Assistant skips automatic clock writes if an alarm is about to fire, its
one-time date is unknown or the receiver reports additional alarms. On a
reconnect Home Assistant can synchronize the clock and refresh alarm status.

#### Evidence

Based on DANDY HOME for Android 1.0.51 (63).

### Calma

#### Setup

Choose **Calma / 까르마 app** for a receiver used with the Calma app. Discovery
can offer Calma as an explicit choice when a manufacturer payload starts with
`44 4F 54` followed by `00 00`, `00 01`, `00 31`, `00 02`, or `00 04`.
For a SMARTBED name, the identifier can also appear later in the payload.
Names and prefixes are shared across receivers. Choose Calma manually if the
bed does not appear in discovery. The integration checks that the receiver
exposes the Nordic UART write-without-response and notify or indicate channels
for the selected address.

Calma's app picker offers CB24 Dot. On the selected Home Assistant receiver,
a new advertisement can identify a different Calma route. The classifier uses
the advertised local name, extended when the platform name starts with it.
It uses the platform name when there is no local name.

| Name prefix or suffix after `SMARTBED` | Receiver |
|---|---|
| `STAR254201`, `STAR254202` | CB254202 |
| `STAR254257` | CB254257 |
| `STAR255402`, `STAR255403` | CB2554 Kneading |
| `STAR254203`, `STAR254205`, `STAR255401` | F23 Star |
| Other `STAR25` prefixes | CB25 Star |
| `ELEVATE` | Star Elevate |
| `7` except `7404` or `7405`, `94`, `A2`, `E4`, or B/C/D followed by 1/2/4/6 | CB37 |

CB25 and Elevate also require a readable software revision. CB25 uses the
StarCode wire format when the manufacturer value is exactly `star`, ignoring
case. This choice comes from the live receiver on each connection.

#### Controls

Motor 1 and Motor 2 extend and retract independently. The motor labels follow
the order of the verified branches. The physical assignment depends on the bed.
STOP releases the active movement. Every route offers Flat. CB24 Dot also
offers two memory positions, zero gravity, anti-snore and TV. Save each memory
or named preset separately. Resetting saved positions requires confirmation.
The CB24 Dot under-bed light reports its state. CB24 Dot, CB25 Star, CB254202
and [CB37](okin-cb37.md) expose a single wake alarm. The other routes expose
movement and Flat.

<!-- generated:calma-alternate-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | CB25 | CB25 StarCode | CB37 | Elevate |
|---|---|---|---|---|
| Motor 1 out | `05 02 00 00 00 01 00` | `5A 01 03 10 30 00 A5` | `AA 00 00 01 01 04 01 00 00 00` | `5A 01 03 10 30 40 A5` |
| Motor 1 in | `05 02 00 00 00 02 00` | `5A 01 03 10 30 01 A5` | `AA 00 00 01 01 04 02 00 00 00` | `5A 01 03 10 30 41 A5` |
| Motor 2 out | `05 02 00 00 00 04 00` | `5A 01 03 10 30 02 A5` | `AA 00 00 01 01 04 04 00 00 00` | `5A 01 03 10 30 42 A5` |
| Motor 2 in | `05 02 00 00 00 08 00` | `5A 01 03 10 30 03 A5` | `AA 00 00 01 01 04 08 00 00 00` | `5A 01 03 10 30 43 A5` |
| Stop | `05 02 00 00 00 00 00` | `5A 01 03 10 30 0F A5` | `AA 00 00 01 02 00` | `5A 01 03 10 30 0F A5` |
| Flat | `05 02 08 00 00 00 00` | `5A 01 03 10 30 10 A5` | `AA 00 00 01 03 01 09` | `5A 01 03 10 30 46 A5` |
<!-- /generated -->

<!-- generated:calma-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Okin N-frame |
|---|---|
| Extend motor 1 | `05 02 00 00 00 01 00` |
| Retract motor 1 | `05 02 00 00 00 02 00` |
| Extend motor 2 | `05 02 00 00 00 04 00` |
| Retract motor 2 | `05 02 00 00 00 08 00` |
| STOP | `05 02 00 00 00 00 00` |
| Flat | `05 02 08 00 00 00 00` |
| Recall or save memory 1 | `05 02 00 01 00 00 00` |
| Recall or save memory 2 | `05 02 00 04 00 00 00` |
| Recall or save zero gravity | `05 02 00 00 10 00 00` |
| Recall or save anti-snore | `05 02 00 00 80 00 00` |
| Recall or save TV | `05 02 00 00 40 00 00` |
| Reset saved positions | `05 02 08 00 10 00 00` |
| Toggle under-bed light | `05 02 00 02 00 00 00` |
| Read light state | `00 B0` |
| Read alarm | `00 C0` |
| Sync local clock (Sunday 2026-11-29 06:30:51) | `07 04 1A 0B 1D 00 06 1E 33` |
| Enable anti-snore alarm at 06:30 on Sundays | `07 05 81 04 06 1E 00 01 00` |
| Disable alarm, retaining schedule | `07 05 81 04 06 1E 00 00 00` |
| Disable alarm, schedule unknown | `07 05 00 00 00 00 00 00 00` |
<!-- /generated -->

#### Timing

Movement refreshes on an eligible 100 ms tick. A release discards pending
movement and schedules one STOP on the original connection. A write already
submitted to Bluetooth may finish before STOP. Home Assistant settles the
outgoing hold before a replacement can use the same command lane. Each BLE
write has a one-second deadline. A timed move that reaches its deadline
without sending movement reports a timeout.
CB24 Dot Flat and recall send one frame. Saving or resetting positions sends up to
55 attempts, one per eligible tick, with no extra STOP on completion.
Toggling the light sends a toggle and a read request on successive eligible
ticks.

CB25 and Elevate refresh held movement every 100 ms. CB37 sends once when
movement begins and sends STOP on release. CB25 Flat sends three frames then
STOP. Elevate and CB37 Flat send once.

#### Notifications

CB24 Dot light state comes from the `A5 B0` light reply or the `A5 0B` bed status.
The `A5 0C` reply reports the stored alarm time and whether it is enabled.
The bed status can contain massage readings, which appear in diagnostics.
CB25 motor reports provide diagnostic percentages. CB37 reads configuration and
software revision on connection, requests the remaining supported pages, and
repeats the first configuration query after 12 seconds on the same link.

#### Services

The standard held-movement action accepts `motor_1_out`, `motor_1_in`,
`motor_2_out`, and `motor_2_in`.

On alarm-capable routes, Home Assistant synchronizes the bed clock to local time and
requests the stored alarm after 500 ms. **Set bed clock** repeats the sequence.
**Set alarm** accepts flat, Memory 1, Memory 2, zero gravity, anti-snore, and
TV. Alarm options depend on the receiver. CB24 Dot synchronizes the clock before
enabling an alarm. CB24 Dot and CB25 disable using the last reported schedule
from the current connection when available. CB37 sends a separate disable frame.
Both operations request the alarm after 500 ms and verify the reported setting.

#### Evidence

Based on Calma 1.0.1 (`com.okin.calma`). Offline tests cover name selection,
startup, movement, releases and alarm replies. Physical delivery and behavior
have yet to be verified.

### Easy Rest

#### Setup

Choose **Easy Rest app (OKIN)** and select the bed's Bluetooth address.
Setup and Reconfigure need to reach that address. The Bluetooth adapter
must supply a recent raw advertisement with the local name. Home Assistant
uses the name and any manufacturer selector from that packet to select the
receiver. The connected receiver needs the Nordic UART write-without-response
and notification or indication channels. The CB25 family also needs Software
Revision (`2A28`) under Device Information (`180A`). ESPHome proxy connections
refresh the receiver's GATT table before checking those channels.

| Advertised name | Receiver |
|---|---|
| `SMARTBED` with a CB24 Dot selector | CB24 Dot |
| `STAR254201` or `STAR254202` | CB254202 |
| `STAR254203`, `STAR254205` or `STAR255401` | F23 Star |
| `STAR254257` | J47 |
| `STAR255402` or `STAR255403` | CB2554 Kneading |
| Other `STAR25` prefixes | CB25 Star |
| `SMARTBED` with a CB37 suffix | CB37 Common |
| `ELEVATE` prefix | Star Elevate |

The CB25 family reads Manufacturer Name (`2A29`) on each connection. A
case-insensitive match for `star` selects the Star format and sends a wake
request. Other results use the N-frame movement format.

#### Controls

CB24 Dot has back, legs, combined and lumbar movement. Its Zero gravity,
Reading, TV, Anti-snore and Memory 1 buttons use the same key for a short recall
or extended save. It also supports the under-bed light toggle and separate
massage timer, pattern, and intensity cycles.

The CB25 family has the same four movement axes and cycles for basic massage.
The Star-format massage timer advances on a fresh report that shows massage
running. CB37 Common supports back, legs and lumbar. The app's combined command
also moves the legs on CB37 Common. Star Elevate supports back, legs and combined
movement. Flat and STOP are available on every receiver.

<!-- generated:easy-rest-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Okin N-frame |
|---|---|
| Head up | `05 02 00 00 00 01 00` |
| Head down | `05 02 00 00 00 02 00` |
| Foot up | `05 02 00 00 00 04 00` |
| Foot down | `05 02 00 00 00 08 00` |
| Head foot up | `05 02 00 00 00 05 00` |
| Head foot down | `05 02 00 00 00 0A 00` |
| Lumbar up | `05 02 00 00 00 40 00` |
| Lumbar down | `05 02 00 00 00 80 00` |
| Flat | `05 02 08 00 00 00 00` |
| STOP | `05 02 00 00 00 00 00` |
| Zero g | `05 02 00 00 10 00 00` |
| Reading | `05 02 00 00 20 00 00` |
| Tv | `05 02 00 00 40 00 00` |
| Anti snore | `05 02 00 00 80 00 00` |
| Memory 1 | `05 02 00 01 00 00 00` |
| Toggle under-bed light | `05 02 00 02 00 00 00` |
| Cycle massage timer | `05 02 00 00 02 00 00` |
| Cycle massage head | `05 02 00 00 08 00 00` |
| Cycle massage foot | `05 02 00 00 04 00 00` |
| Cycle massage mode | `05 02 10 00 00 00 00` |
| Query light and massage | `00 B0` |
| Query alarm | `00 C0` |

| Control | CB25 Star format | CB37 Common | Star Elevate |
|---|---|---|---|
| Head up | `5A 01 03 10 30 00 A5` | `AA 00 00 01 01 04 01 00 00 00` | `5A 01 03 10 30 40 A5` |
| Head down | `5A 01 03 10 30 01 A5` | `AA 00 00 01 01 04 02 00 00 00` | `5A 01 03 10 30 41 A5` |
| Foot up | `5A 01 03 10 30 02 A5` | `AA 00 00 01 01 04 04 00 00 00` | `5A 01 03 10 30 42 A5` |
| Foot down | `5A 01 03 10 30 03 A5` | `AA 00 00 01 01 04 08 00 00 00` | `5A 01 03 10 30 43 A5` |
| Combined up | `5A 01 03 10 30 0C A5` | `AA 00 00 01 01 04 04 00 00 00` | `5A 01 03 10 30 44 A5` |
| Combined down | `5A 01 03 10 30 0D A5` | `AA 00 00 01 01 04 08 00 00 00` | `5A 01 03 10 30 45 A5` |
| Lumbar up | `5A 01 03 10 30 08 A5` | `AA 00 00 01 01 04 40 00 00 00` | Unavailable |
| Lumbar down | `5A 01 03 10 30 09 A5` | `AA 00 00 01 01 04 80 00 00 00` | Unavailable |
| Flat | `5A 01 03 10 30 10 A5` | `AA 00 00 01 03 01 09` | `5A 01 03 10 30 46 A5` |
| STOP | `5A 01 03 10 30 0F A5` | `AA 00 00 01 02 00` | `5A 01 03 10 30 0F A5` |
<!-- /generated -->

#### Timing

Held motion refreshes on eligible 100 ms ticks. Release cancels pending
refreshes immediately and sends STOP on the next free tick on the same
connection. An in-flight write can finish first. A Home Assistant tap has
a 200 ms movement window. Flat gets one additional tick if the writer is
busy. CB24 Dot, CB37 Common and Elevate send one Flat command, and CB25 sends
three. The receiver's STOP follows on the next eligible tick. CB37 Common
sends a single direction command and keeps the gesture active until release.
Renewable CB37 holds are limited to ten seconds.
Saving a CB24 Dot preset sends up to 55 repeats within six seconds, then releases.

#### Notifications

Enable the diagnostic **Refresh bed status** button to request the reports
supported by the receiver. CB24 Dot reports under-bed light state. CB24 Dot and
CB25 massage sensors show head and foot intensity and the app's 0, 10, 20 or
30 minute timer bucket. The alarm sensor shows the receiver's first normal
alarm slot. Support diagnostics include CB25 motor progress, RGB and other
passive feedback, plus CB37 configuration and software reports.

#### Services

The standard held-control action accepts `head_up`, `head_down`, `foot_up`,
`foot_down`, `head_foot_up`, `head_foot_down`, `lumbar_up` and `lumbar_down`
where the receiver supports them. The CB37 combined aliases send the leg
direction frame.

CB24 Dot, CB254202, CB25 Star and CB37 Common support `adjustable_bed.set_alarm`
for a daily alarm that wakes with Zero gravity, Memory 1 or Massage. Those
receivers also support `adjustable_bed.sync_clock`. On CB24 Dot, CB254202 and
CB25 Star, enabling the alarm sets the clock first. The CB25 family and
CB37 Common synchronize their clocks during setup. CB254202 software versions
150–199 use the Star clock format and also report advanced alarm fields.
Advanced alarm reports stay in support diagnostics.

#### Evidence

Based on Easy Rest 1.1.1 (8), `com.okin.easy_rest`. The frame vectors cover
CB24 Dot and the alternate receivers available through the app's fallback.
Hardware behavior remains unverified.

### Sleeptime

**App:** Sleeptime Australia 1.0.1 (2), `com.okin.sleeptime`

**Status:** Not yet tested

#### Setup

Choose **Sleeptime Australia app** and the Bluetooth prefix shown by the bed.
The app compares the platform name case-insensitively and accepts suffixes
after the four listed prefixes. Home Assistant uses the name to offer the app
and suggest its model. Confirm it during setup. The Nordic UART service is
shared by other apps. If setup can read the receiver's GATT table, it checks
the exact write and status roles before saving. Setup can finish if the
receiver is offline. The profile uses one receiver, with no left/right
selector, application PIN or pairing handshake.

#### Controls

The three layouts show the axes below. The 404 lift keys are the app's
fixed two-bit commands. The layout labels alone do not identify the number
of physical actuators. 404 exposes Flat only when choosing an alarm mode.

<!-- generated:sleeptime-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID | Operation |
|---|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | Exact GATT lookup |
| Write | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | Write without response |
| Status | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | Notify or indicate |

| Name prefix | Movement | Position presets | Alarm modes |
|---|---|---|---|
| SmartBed205 | back, legs | tv, zero_g, reading, anti_snore, flat, memory_1, memory_2 | massage (8), tv (3), zero_g (1), reading (2), anti_snore (4), flat (9), memory_1 (5), memory_2 (6) |
| SmartBed404 | back, legs, head_tilt, foot_tilt, bed_height | reading, anti_snore, memory_1, memory_2 | massage (8), reading (2), anti_snore (4), flat (9), memory_1 (5), memory_2 (6) |
| SmartBed405 | back, legs, neck, lumbar | tv, zero_g, reading, anti_snore, flat, memory_1, memory_2 | massage (8), tv (3), zero_g (1), reading (2), anti_snore (4), flat (9), memory_1 (5), memory_2 (6) |
| SmartBed402 | back, legs, neck, lumbar | tv, zero_g, reading, anti_snore, flat, memory_1, memory_2 | massage (8), tv (3), zero_g (1), reading (2), anti_snore (4), flat (9), memory_1 (5), memory_2 (6) |

| Action | Frame |
|---|---|
| back_up | `05 02 00 00 00 01 01` |
| back_down | `05 02 00 00 00 02 01` |
| legs_up | `05 02 00 00 00 04 01` |
| legs_down | `05 02 00 00 00 08 01` |
| neck_up | `05 02 00 00 00 10 01` |
| neck_down | `05 02 00 00 00 20 01` |
| lumbar_up | `05 02 00 00 00 40 01` |
| lumbar_down | `05 02 00 00 00 80 01` |
| head_tilt_up | `05 02 00 00 00 10 01` |
| head_tilt_down | `05 02 00 00 00 20 01` |
| foot_tilt_up | `05 02 00 00 00 40 01` |
| foot_tilt_down | `05 02 00 00 00 80 01` |
| bed_height_up | `05 02 00 00 00 50 01` |
| bed_height_down | `05 02 00 00 00 A0 01` |
| tv | `05 02 00 00 40 00 01` |
| zero_g | `05 02 00 00 10 00 01` |
| reading | `05 02 00 00 20 00 01` |
| anti_snore | `05 02 00 00 80 00 01` |
| flat | `05 02 08 00 00 00 01` |
| memory_1 | `05 02 00 01 00 00 01` |
| memory_2 | `05 02 00 04 00 00 01` |
| Light toggle | `05 02 00 02 00 00 01` |
| Release | `05 02 00 00 00 00 00` |
| Flat + Zero-G reset | `05 02 08 00 10 00 00` |
| massage_toggle | `05 02 00 00 01 00 00` |
| massage_timer | `05 02 00 00 02 00 00` |
| massage_head_up | `05 02 00 00 08 00 00` |
| massage_head_down | `05 02 00 80 00 00 00` |
| massage_foot_up | `05 02 00 00 04 00 00` |
| massage_foot_down | `05 02 01 00 00 00 00` |
| massage_mode_next | `05 02 10 00 00 00 00` |
| massage_mode_previous | `05 02 04 00 00 00 00` |
| Massage query | `00 B0` |
| Alarm query | `00 C0` |
| Clock example (2026-11-26 21:42:57) | `07 04 1A 0B 1A 04 15 2A 39` |
| Vibration alarm example (daily at 06:30) | `07 05 FF 08 06 1E 00 01 00` |

| Gesture | Timing |
|---|---|
| Motor/preset hold | Immediate, then every 300 ms |
| Release | STOP 100 ms after release or cancellation |
| Memory and named save gesture | 6300 ms including time to the first repeat |
| Light | One toggle |
| Massage timer | One write, query after 300 ms |
| Other massage actions | One write, query after 200 ms |
| Clock | On connect and manual sync, immediate plus 500 ms |
| Alarm setting | set +0 ms, set +300 ms, query +500 ms, query +600 ms, query +700 ms |
| Subscription failure | One retry after 1000 ms |
<!-- /generated -->

**Save to Memory 1/2** and the layout's named save buttons send the same frame
as recall for the duration shown above. The app shows a local toast after the
gesture. BLE feedback has no save or reset confirmation. **Reset saved
positions** sends the Flat + Zero-G chord on the three selectors that expose
both preset keys, once per explicit request.

#### Timing

Movement can use renewable holds. Normal preset presses are finite, and a
bounded preset hold ends before the app's save gesture. Each attempted
movement, preset hold or reset owns its delayed STOP on its connection.
An explicit STOP can reuse the release of the movement it preempted. If that
release fails, STOP retries on the same receiver. The integration serializes
actions and binds all delayed writes to their own payload and connection.

The clock uses binary local calendar fields with Sunday numbered zero. The
alarm sends the days before the wake mode, with Sunday as bit 0. Repeating
alarms add `80` to the chosen days, so daily is `FF` and Monday to Friday is
`BE`. A once request chooses today's bit if the time is still ahead,
otherwise tomorrow's. For a disable, the integration requests the current
settings and sends them with the open field cleared.

#### Notifications

`A5 0B 0E` reports seconds remaining (big-endian at bytes 4–5), mode (6) and
head/foot intensity (7 and 8, each divided by two and rounded up). The timer
band is 1 for 1–600 seconds, 2 for 601–1200, 3 for 1201–1800, and 0 otherwise.

`A5 0C 0E` and `ED 80 03` report weekday mask (4), mode (5),
hour (6), minute (7) and open (9). A zero mask makes the editor show **06:30,
daily, vibration, off**, independent of the raw open byte. The sensor keeps
the raw weekday mask and open byte in attributes. The firmware meaning of
the zero mask is unverified.

An exact 20-byte chunk with `FE 16` at bytes 1–2 prefixes the next qualifying
chunk before any dispatch and can be replaced by another matching fragment.
The resulting prefix matches no decoded status, so it suppresses both A5
and ED for that event. The fragment's physical purpose is unknown. Motor
positions and light state are unavailable from these replies.

#### Services

Use `adjustable_bed.timed_move`, `adjustable_bed.hold_control` or the motor
entities for movement. On 404, the timed-move keys for head and foot tilt
are `tilt` and `foot_tilt`. Use the **Refresh massage** and **Refresh alarm**
buttons to query their reports. `adjustable_bed.sync_clock` uses Home
Assistant's local time. `adjustable_bed.set_alarm` accepts `time`, `weekdays`
and a layout-supported `wake_action`. The `massage` wake action is the app's
Vibrate option, and is the default.

#### Evidence

Based on Sleeptime (`com.okin.sleeptime`) 1.0.1 (2). Command and receive vectors
run in `tests/test_sleeptime.py`. Real transport, movement, memory, alarms and
massage behavior remain to be verified on the corresponding hardware.

### Sleeptone

**App:** [Sleeptone](https://play.google.com/store/apps/details?id=com.okin.sleeptone) 1.0.3 (4), `com.okin.sleeptone`

**Status:** Not yet tested on hardware

#### Setup

Choose **Sleeptone app (S5000)** and check the name in your phone's Bluetooth
device list. A name beginning with `Smartbed` selects BOX24. Capitalization
matters. For example, `Smartbed 42` uses BOX24 and `SmartBed 42` uses BOX15.
The single S5000 picture in the app covers both connections.

The Bluetooth services are shared with other beds. They can suggest the app,
but they do not identify it. Home Assistant checks the selected write and
status channels when a service list is available. If they do not match, check
the device and the name choice. Each side of a two-address bed can use its
own selection. There is no side selector on one address.

The controller subscribes to status before commands. Connection alone sends
no command. The app requires no pairing request, PIN or application handshake.

#### Controls

The three covers move the back, legs and neck. The five preset buttons recall
Flat, Zero gravity, Anti-snore, TV and Lounge. The light toggles with each
press. Use the four massage buttons to cycle the head and foot levels, wave
and timer. The app offers Memory A and B only for waking up. It has no
separate recall or save buttons for those positions.

BOX15 uses the [Keeson](keeson.md) E6 envelope with the side byte set to
zero. Its checksum makes the byte sum modulo 256 equal to `FF`. BOX24 uses
the 40-bit N-frame and sends no checksum. The two clock examples represent
the same local time. BOX15 counts years from 1900. BOX24 counts from 2000
and includes the weekday, with Monday as 1.

<!-- generated:sleeptone-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Route | Write service | Write with response | Status service | Notify or indicate |
|---|---|---|---|---|
| BOX15 | `0000ffe5-0000-1000-8000-00805f9b34fb` | `0000ffe9-0000-1000-8000-00805f9b34fb` | `0000ffe0-0000-1000-8000-00805f9b34fb` | `0000ffe4-0000-1000-8000-00805f9b34fb` |
| BOX24 | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

| Control | BOX15 | BOX24 |
|---|---|---|
| `back_up` | `E6 FE 16 01 00 00 00 00 04` | `05 02 00 00 00 01 00` |
| `back_down` | `E6 FE 16 02 00 00 00 00 03` | `05 02 00 00 00 02 00` |
| `legs_up` | `E6 FE 16 04 00 00 00 00 01` | `05 02 00 00 00 04 00` |
| `legs_down` | `E6 FE 16 08 00 00 00 00 FD` | `05 02 00 00 00 08 00` |
| `neck_up` | `E6 FE 16 10 00 00 00 00 F5` | `05 02 00 00 00 10 00` |
| `neck_down` | `E6 FE 16 20 00 00 00 00 E5` | `05 02 00 00 00 20 00` |
| `zero_g` | `E6 FE 16 00 10 00 00 00 F5` | `05 02 00 00 10 00 00` |
| `flat` | `E6 FE 16 00 00 00 08 00 FD` | `05 02 08 00 00 00 00` |
| `anti_snore` | `E6 FE 16 00 80 00 00 00 85` | `05 02 00 00 80 00 00` |
| `tv` | `E6 FE 16 00 40 00 00 00 C5` | `05 02 00 00 40 00 00` |
| `lounge` | `E6 FE 16 00 20 00 00 00 E5` | `05 02 00 00 20 00 00` |
| `light_toggle` | `E6 FE 16 00 00 02 00 00 03` | `05 02 00 02 00 00 00` |
| `massage_head` | `E6 FE 16 00 08 00 00 00 FD` | `05 02 00 00 08 00 00` |
| `massage_foot` | `E6 FE 16 00 04 00 00 00 01` | `05 02 00 00 04 00 00` |
| `massage_wave` | `E6 FE 16 00 00 00 10 00 F5` | `05 02 10 00 00 00 00` |
| `massage_timer` | `E6 FE 16 00 02 00 00 00 03` | `05 02 00 00 02 00 00` |
| `stop` | `E6 FE 16 00 00 00 00 00 05` | `05 02 00 00 00 00 00` |
| Read alarm | `E2 80 03 00 9A` | `00 C0` |
| Read massage | Unavailable | `00 B0` |
| Clock at 2026-12-15 06:45:30 | `E7 80 01 7E 0C 0F 06 2D 1E AD` | `07 04 1A 0C 0F 02 06 2D 1E` |
| Alarm at 06:45, `memory_1` | `ED 80 03 06 2D FF 11 00 00 00 00 00 00 00 00 4C` | `07 05 FF 05 06 2D 00 01 01` |
| Alarm at 06:45, `memory_2` | `ED 80 03 06 2D FF 13 00 00 00 00 00 00 00 00 4A` | `07 05 FF 06 06 2D 00 01 01` |
| Alarm at 06:45, `massage` | `ED 80 03 06 2D FF 09 00 00 00 00 00 00 00 00 54` | `07 05 FF 08 06 2D 00 01 01` |
| Disable alarm | `ED 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8F` | `07 05 00 06 00 00 00 01 01` |

| Action | Schedule |
|---|---|
| Motor or massage | First at 200 ms, then every 200 ms |
| Preset or light | Immediate, then every 200 ms |
| Preset, light or massage tap | Hold for 600 ms |
| Release or cancellation | One STOP after 200 ms |
| BOX24 massage release | Query after STOP and again 200 ms later |
| Set local clock or alarm | One write after 200 ms |
| BOX24 alarm change | Query at 600 and 800 ms from the change |
| Refresh button | Immediate query, then two queued copies at 200 ms |
<!-- /generated -->

#### Timing

The table gives the intended write times. Home Assistant waits for an
outstanding write to settle before sending the next one. A tap that ends
before the first motor tick sends only STOP. The same applies to massage.
Each hold owns its command and its connection. A STOP that ends a hold never starts a motor. A pressed Stop
sends Back up first while a preset may run, as the app does for a spoken "stop".
A dropped link ends the hold and connecting again cannot replay it.

Use **Refresh alarm** on either connection or **Refresh massage** on BOX24.
These reproduce the app's status requests when changing tabs. Clock sync
is a separate action so a pending status request cannot replace the time.

#### Notifications

**Massage timer** shows 10, 20 or 30 minutes for timer codes 1, 2 or 3.
No other code selects a duration. Its attributes give the head and foot
massage levels and wave. **Alarm enabled** reports the alarm state, with
local time and wake action as attributes. Neither connection reports
motor position or light state.

- BOX15 saves a 4–20 byte `F4 FE 16` prefix for short continuations on the
  same link. The 10-, 16- and 23-byte reports carry the timer in byte 8,
  14 or 19 respectively, counting from zero. The 16-byte report also uses
  the high nibble of byte 14 for the wave. The full byte still determines
  the timer, so `23` in hex means wave 2 and no selected duration.
  A 23-byte report uses byte 21 for the wave. A 10-byte report defaults to
  wave 1 and zero strengths. For `ED 80` alarm reports, any nonzero hour,
  minute, marker or effect enables the alarm.
- BOX24 reports massage in `A5 0B 0E`. Divide the low nibble of byte 4 by
  two and discard the remainder for the timer. The wave is byte 6 minus
  one. In `A5 0C` alarm reports only the marker in byte 4 determines
  whether the alarm is on. A saved effect can still appear when it is off.

#### Services

Use `adjustable_bed.timed_move` for a direction or
[`adjustable_bed.hold_control`](../SERVICES.md#hold_control) with a key
from the table. Use [`adjustable_bed.sync_clock`](../SERVICES.md#sync_clock)
to send Home Assistant's local time. For
[`adjustable_bed.set_alarm`](../SERVICES.md#set_alarm), supply a time and
one of `memory_1`, `memory_2` or `massage` as `wake_action`. Confirm saved
positions with `confirm_custom_position: true`. Use `enabled: false` to
clear the alarm. The app provides no weekday selection.

#### Evidence

Based on Sleeptone 1.0.3 (4). `tests/test_sleeptone.py` exercises the two
transports and their status reports. `tests/test_wire_sleeptone.py` checks
clock changes and held controls against simulated receivers. Physical
movement, light and massage effects and alarm execution remain unverified.

### Ultramatic Smart Bed

**App:** [Ultramatic Smart Bed](https://play.google.com/store/apps/details?id=com.okin.ultramaticSmartBed) 1.1.2 (5), `com.okin.ultramaticSmartBed`

**Status:** Not yet tested

#### Setup

Select **Ultramatic Smart Bed app** during setup or Reconfigure.
This is independent of the legacy Ultramatic ORE controls. The app accepts a
platform name beginning with `smartbed`, ignoring case, and the first
manufacturer-data value beginning with `44 4F 54 01 05`. It checks no company
identifier or advertised service. HA offers an app choice for this shared name;
the exact UART roles below are required on connection. Both notify and
indicate-only receivers are accepted. No PIN or mandatory bond is declared.

The stored selector is Left (A), Both (AB, the default) or Right (B). Optional single-address
Left/Right child devices route to A/B on the same connection. Each physical
bed of a two-address pair retains its own selector. Left and Right choose the
protocol side within the same connection; they say nothing else about the bed. The compatibility motor-count setting does not limit the
app's five control pairs or assert a physical actuator count.

#### Controls

Head, Foot and Head tilt use the app labels. The covers **Posture** and
**Lumbar** also use the app's visible labels; the app's internal names for
them are LUMBAR and HIPS, and their physical mapping still needs testing. There is no
angle feedback, seek, or calibration.

Flat, ZG, ANTI, M1 and M2 are held recalls. Confirmed **Save zero gravity
position** and **Save anti-snore position** buttons, and the generic **Save to
Memory 1/2** buttons, hold that preset's frame for the app's save gesture.
**Reset saved positions** holds the fixed FLAT+ZG combination. The app's
completion toast is not a device acknowledgement; the reset is not claimed to
erase EEPROM or factory settings. TV and Read are
not exposed because the app has no command for them.

For 45 seconds after a recall, a pressed Stop sends two Head up writes
300 ms apart to the applicable side, then the ordinary global STOP. A
completed six-second save clears that side's recall marker.

Massage offers head/foot intensity steps, wave steps, timer cycling and a
master toggle. No absolute intensity or wave setter is claimed. Light is a
toggle button without assumed on/off state or brightness.

<!-- generated:ultramatic-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID | Mode |
|---|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | exact UUID |
| Write | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | without response |
| Status | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | notify preferred, indicate accepted |

| Action | A | AB | B |
|---|---|---|---|
| HEADUP | `05 02 00 00 00 01 01` | `05 02 00 00 00 01 00` | `05 02 00 00 00 01 02` |
| HEADDOWN | `05 02 00 00 00 02 01` | `05 02 00 00 00 02 00` | `05 02 00 00 00 02 02` |
| FOOTUP | `05 02 00 00 00 04 01` | `05 02 00 00 00 04 00` | `05 02 00 00 00 04 02` |
| FOOTDOWN | `05 02 00 00 00 08 01` | `05 02 00 00 00 08 00` | `05 02 00 00 00 08 02` |
| HEADTILTUP | `05 02 00 00 00 10 01` | `05 02 00 00 00 10 00` | `05 02 00 00 00 10 02` |
| HEADTILTDOWN | `05 02 00 00 00 20 01` | `05 02 00 00 00 20 00` | `05 02 00 00 00 20 02` |
| LUMBARUP | `05 02 00 00 00 40 01` | `05 02 00 00 00 40 00` | `05 02 00 00 00 40 02` |
| LUMBARDOWN | `05 02 00 00 00 80 01` | `05 02 00 00 00 80 00` | `05 02 00 00 00 80 02` |
| HIPSUP | `05 02 40 00 00 00 01` | `05 02 40 00 00 00 00` | `05 02 40 00 00 00 02` |
| HIPSDOWN | `05 02 80 00 00 00 01` | `05 02 80 00 00 00 00` | `05 02 80 00 00 00 02` |
| ZG | `05 02 00 00 10 00 01` | `05 02 00 00 10 00 00` | `05 02 00 00 10 00 02` |
| ANTI | `05 02 00 00 80 00 01` | `05 02 00 00 80 00 00` | `05 02 00 00 80 00 02` |
| FLAT | `05 02 08 00 00 00 01` | `05 02 08 00 00 00 00` | `05 02 08 00 00 00 02` |
| M1 | `05 02 00 01 00 00 01` | `05 02 00 01 00 00 00` | `05 02 00 01 00 00 02` |
| M2 | `05 02 00 04 00 00 01` | `05 02 00 04 00 00 00` | `05 02 00 04 00 00 02` |
| LIGHT | `05 02 00 02 00 00 01` | `05 02 00 02 00 00 00` | `05 02 00 02 00 00 02` |
| timerSwitch | `05 02 00 00 02 00 01` | `05 02 00 00 02 00 00` | `05 02 00 00 02 00 02` |
| headStrengthAdd | `05 02 00 00 08 00 01` | `05 02 00 00 08 00 00` | `05 02 00 00 08 00 02` |
| headStrengthReduce | `05 02 00 80 00 00 01` | `05 02 00 80 00 00 00` | `05 02 00 80 00 00 02` |
| footStrengthAdd | `05 02 00 00 04 00 01` | `05 02 00 00 04 00 00` | `05 02 00 00 04 00 02` |
| footStrengthReduce | `05 02 01 00 00 00 01` | `05 02 01 00 00 00 00` | `05 02 01 00 00 00 02` |
| waveAdd | `05 02 10 00 00 00 01` | `05 02 10 00 00 00 00` | `05 02 10 00 00 00 02` |
| waveReduce | `05 02 04 00 00 00 01` | `05 02 04 00 00 00 00` | `05 02 04 00 00 00 02` |
| massageOnOff | `05 02 00 00 01 00 01` | `05 02 00 00 01 00 00` | `05 02 00 00 01 00 02` |
| reset_memory | `05 02 08 00 10 00 01` | `05 02 08 00 10 00 00` | `05 02 08 00 10 00 02` |
| STOP | `05 02 00 00 00 00 00` | `05 02 00 00 00 00 00` | `05 02 00 00 00 00 00` |

| Request | Bytes |
|---|---|
| Massage status | `00 B0` |
| Alarm status | `00 C0` |

| Gesture | Policy |
|---|---|
| Movement and recall | Immediate, then 300 ms while held |
| Release | Global AB STOP after 100 ms |
| Save ZG / ANTI / M1 / M2; FLAT+ZG | Same held frame for 6000 ms; no hardware acknowledgement |
| Massage | One control, then status queries at 300 / 600 / 900 ms |
| Light | One toggle, then ordinary release |
| Startup | clock +0 ms, massage +200 ms, massage +500 ms |
| Explicit clock sync | clock +0 ms, clock +500 ms |
| Alarm set | alarm +0 ms, alarm +300 ms, query +500 ms, query +600 ms, query +700 ms |
| Alarm query | query +0 ms, query +200 ms |
| Notification retry | Once after 1000 ms |
<!-- /generated -->

#### Timing

The generated table specifies normal schedules. The source app's delayed
callbacks reread one mutable command buffer: startup's clock retry becomes a
massage query, and an alarm retry becomes an alarm query. HA captures these
normal frames and their connection, serializes their sequence, and prevents
another action from replacing a pending STOP. Holds use elapsed deadlines
without catching up missed refreshes. Release drains on cancellation and uses
the captured connection. STOP always addresses AB, including after A or B
movement. Concurrent arbitrary controls are unsupported; renewable Both holds
on a sequential pair are rejected before motion. Finite and single-side
operations use the normal coordinator acceptance.

#### Notifications

Massage and alarm reports contain two seven-byte records. The Left (A), Right
(B) and Both sides (AB) massage timer sensors have raw wave and head/foot
intensity attributes; each alarm sensor has days, wake type, raw position index
and enabled attributes. These
states clear on disconnect. A record with side zero marks standalone operation
and always selects the first record, even when the second record contains zero.
AB requires A/B records to agree. Massage uses whole timer buckets for the low
timer byte while still comparing the high byte and all other tail bytes.

Massage time is big-endian; the display buckets are off, 10, 20 and 30 minutes,
without claiming raw hardware units or ranges. Alarm receive order is
`side, days, type, BCDhour, BCDminute, ignored, enabled`. It differs from the
send order `days, type, BCDhour, BCDminute, zero, enabled, side`.
Days count Sunday as bit 0. A repeating alarm adds `80`, so daily is `FF`. A
one-time alarm sends only the next occurrence's bit.
Zero days and mismatched AB records use the app's local-time default. Invalid
BCD nibbles and unknown type indices remain visible as diagnostics, but cannot
be sent back by Toggle. Truncated recognized reports are safely ignored. The
source's current-chunk FE16 buffering is bounded to one chunk and cleared on
each connection; its retained prefix is not another protocol.

#### Services

The bed alarm uses [`set_alarm`](../SERVICES.md#set_alarm). Left is the A
alarm, Right is B and Both is AB; a standalone bed uses its configured side
(Both by default). With `enabled` and a
`time`, it writes the whole alarm: `wake_action` is `massage` (Vibrate),
`zero_g` (ZG) or `memory_1` (M1), and `weekdays` sets the Sunday-bit-0 day mask.
No weekdays names one day: today only if the selected minute is strictly after
local now, otherwise tomorrow. On a Saturday the app sends tomorrow as 128, the
repeat bit without a day; HA sends Sunday's bit. `enabled: false`
without a time turns off the alarm reported on this connection and keeps its
other fields; it needs a current report (press **Refresh alarm** first) and
sends nothing when that alarm is already off. Every target is validated before
mutation. **Refresh massage** and **Refresh alarm** are
diagnostic buttons, disabled by default, and use the same scheduler as the
`adjustable_bed.sync_clock` action and all other controls. The card's hidden **Release
held control** button ends a held control without an extra STOP. Bed alarms already written can run while
HA is disconnected.

#### Evidence

Based on Ultramatic Smart Bed 1.1.2 (`com.okin.ultramaticSmartBed`). The app's
frames and receive cases reproduce through the shared N-frame codec, including
the corrected unequal wake-type/side alarm cases. Hardware still needs testing.

### Morpheus Bed

**App:** [Morpheus Bed](https://play.google.com/store/apps/details?id=com.okin.morpheus) 1.0.0 (1), `com.okin.morpheus`

**Status:** Not yet tested

#### Setup

The app filters Android's Bluetooth device name by the case-insensitive
`SmartBed2` prefix. The advertised local name is a separate field. The
prefix and Nordic UART service also occur on Lucid L600 and other SmartBed
receivers, so Home Assistant only offers Morpheus as a manual app choice.
Choose **Morpheus Bed app** and confirm the exact address controlled by
the app. Close the phone app so Home Assistant can connect and verify
the write mode and notification subscription. The entry operates one
receiver with the app's selector. Wired reports can contain two records,
but the app's selector does not establish physical Left and Right controls.

#### Controls

The app uses a 40-bit N-frame with tail `00`, for controls and for the zero
word that releases them. It offers head and foot movement, six recalls,
an under-bed light toggle and massage controls. The clock fields are
year minus 2000, month, day, weekday, hour, minute and second. The alarm
fields are weekday mask, wake code, hour, minute, zero, enabled and
selector. Sunday is weekday and bit zero. Recurring alarms
set bit 7 alongside the selected weekdays. The once sentinel `80` resolves
to today's bit if its time is still ahead, otherwise tomorrow's bit.

<!-- generated:morpheus-wire-reference -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID | Mode |
|---|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | exact UUID |
| Write | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | without response |
| Status | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` | notify or indicate |

| Control | Bytes |
|---|---|
| Head up | `05 02 00 00 00 01 00` |
| Head down | `05 02 00 00 00 02 00` |
| Foot up | `05 02 00 00 00 04 00` |
| Foot down | `05 02 00 00 00 08 00` |
| Flat | `05 02 08 00 00 00 00` |
| Zero gravity | `05 02 00 00 10 00 00` |
| Anti-snore | `05 02 00 00 80 00 00` |
| Reading | `05 02 00 00 20 00 00` |
| TV | `05 02 00 00 40 00 00` |
| Memory 1 | `05 02 00 01 00 00 00` |
| Toggle under-bed light | `05 02 00 02 00 00 00` |
| Cycle massage timer | `05 02 00 00 02 00 00` |
| Increase massage intensity | `05 02 00 00 0C 00 00` |
| Decrease massage intensity | `05 02 01 80 00 00 00` |
| Next massage mode | `05 02 10 00 00 00 00` |
| Previous massage mode | `05 02 04 00 00 00 00` |
| Toggle massage | `05 02 00 00 01 00 00` |
| Reset memory chord | `05 02 08 00 10 00 00` |
| Release | `05 02 00 00 00 00 00` |
| Query massage | `00 B0` |
| Query alarm | `00 C0` |
| Clock (2026-12-01 07:08:09) | `07 04 1A 0C 01 02 07 08 09` |
| Alarm (Monday to Friday, 07:30, Zero gravity) | `07 05 BE 01 07 1E 00 01 00` |

| Gesture | App timing |
|---|---|
| Positions page press | Immediate, refresh every 300 ms |
| Positions page release | Send STOP after 100 ms |
| Memory hold | Show confirmation 6000 ms after the timer starts |
| Massage key | One write, then queries after 300, 600, 900 ms |
| Connect | Clock immediately, massage query after 200 ms |

| Status | Headers |
|---|---|
| Massage | `A5 0B 0E` |
| Alarm | `A5 0C 0E`, `ED 80 03` |

| Alarm wake action | Code |
|---|---|
| `none` | 0 |
| `zero_g` | 1 |
| `reading` | 2 |
| `tv` | 3 |
| `anti_snore` | 4 |
| `memory_1` | 5 |
| `massage` | 8 |
| `flat` | 9 |
<!-- /generated -->

#### Timing

Movement, recall and light use the Positions page timing above. The app
keeps sending the same recall frame while held and starts the save indicator
timer at the first repeat for the five non-Flat recalls. The Flat and Zero
gravity chord uses its own frame. The indicators are timer-driven. The
receiver's memory persistence and reset scope are unverified.

At connection, the clock write is followed by two massage queries. Alarm
save sends the setting immediately and at +300 ms, with reads at +500,
+600 and +700 ms. This follows the app's uninterrupted sequence. Home
Assistant schedules fixed frames on the selected link, and waits for its
delayed STOP cleanup before the next movement can start. Recall and the
light toggle use a single tap and then release. Save and reset controls
require explicit confirmation.

#### Notifications

A report contains two seven-byte records. If either ID is zero, the app
uses the first record. Otherwise it selects the record matching its
numeric selector. Its additional comparison path accepts records with
opposing IDs 1 and 2 only. Alarm compares every field byte. Massage
compares the high timer byte and all bytes after the timer directly, with
the low timer byte compared by the full timer's bucket.

Massage uses a big-endian timer, the mode and the intensity, in that order.
The intensity codes 3 and 6 are displayed as 2 and 3. Timer buckets are 1 for 1–600, 2 for 601–1200,
3 for 1201–1800, and 0 otherwise. The app treats a nonzero bucket as active.
The dashboard shows the resulting 10, 20 or 30 minute timer setting, or
0 when inactive. The wire timer's physical unit is unverified.

Alarm uses raw repeat, wake code, hour and minute. The enable byte is on
only when it is 1. Home Assistant shows the known wake action and repeat
weekdays, with an empty weekday list for a one-shot alarm. The displayed
time comes from a valid enabled record. The app's local-time substitution
and empty-record defaults are display values.

The decoder requires both complete records. A 20-byte chunk with
`FE 16` at bytes 1–2 prefixes the next chunk of at least three bytes.
That aggregate starts with the fragment header and is skipped. The
physical purpose of the fragment is unverified.

#### Services

Use the head and foot cover controls or `adjustable_bed.timed_move` for
movement. `adjustable_bed.hold_control` also accepts the named presets and
`light_toggle` for a finite hold. `adjustable_bed.stop_all` uses the connection
present when Stop is requested. If that connection has dropped, the action
reports the lost link. **Refresh massage** and **Refresh alarm** are
diagnostic buttons.
`adjustable_bed.sync_clock` sets the bed's clock using Home Assistant's
local time. `adjustable_bed.set_alarm` accepts `time`, `weekdays` and
`wake_action`. Disabling reads every selected receiver's current alarm
before changing any alarm. The action checks those records again when the
Bluetooth write lock becomes available, before sending the first setting.
Each disable uses the checked record from its own connection to preserve
the stored wake action and time.

#### Evidence

Based on Morpheus Bed 1.0.0. The frame encoders and report decoder have
offline vectors in `tests/test_morpheus_vectors.py`.

### Meisemobell / 마이저모벨

**App:** [마이저모벨](https://play.google.com/store/apps/details?id=com.okin.meisemobell) 1.2.8 (30), `com.okin.meisemobell`

**Status:** Not yet tested

Hardware effects, save persistence and reset behavior need confirmation.

#### Setup

Select **Meisemobell / 마이저모벨 app** and explicitly choose **15_22_15A**
(FFE5/FFE9 write, FFE0/FFE4 notify) or **24_XX_XX** (Nordic UART).
The shared `okin` and `smartbed` prefixes can suggest Meisemobell when a
recognized bed advertises a compatible service and its app is uncertain.
Name prefixes and GATT UUIDs match regardless of case.
Both routes require a write-without-response characteristic and notifications
or indications. Setup rejects a mismatched GATT table. There is no PIN, account,
in-frame side selector or single-address split-bed mode. Two separately addressed
beds retain independent route choices when combined in Home Assistant.

#### Controls

Back and legs movement, flat, zero gravity, anti-snore, TV, two memory recalls,
two memory saves and a light toggle are available. Toggle does not report the
light's on/off state. Save holds the same memory command; firmware persistence
is untested. Set alarm and Set bed clock use the shared integration actions.
Two alarms accept one-time or weekly schedules and the wake actions below.
Refresh alarms, Turn off both alarms, Reset memories and Reset settings are
optional diagnostic buttons, disabled by default. Reset buttons require card
confirmation. Reset labels describe the app action, not a proven factory reset.
There is no massage sender, brightness, measured angle or battery support.

15_22_15A carries controls and settings through the Keeson codec. 24_XX_XX
uses the Okin N-frame codec. All GATT writes are without response.

<!-- generated:meisemobell -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Route | Write service | Write | Notify service | Notify | Mode |
|---|---|---|---|---|---|
| 15_22_15a | 0000ffe5-0000-1000-8000-00805f9b34fb | 0000ffe9-0000-1000-8000-00805f9b34fb | 0000ffe0-0000-1000-8000-00805f9b34fb | 0000ffe4-0000-1000-8000-00805f9b34fb | without response |
| 24_xx_xx | 6e400001-b5a3-f393-e0a9-e50e24dcca9e | 6e400002-b5a3-f393-e0a9-e50e24dcca9e | 6e400001-b5a3-f393-e0a9-e50e24dcca9e | 6e400003-b5a3-f393-e0a9-e50e24dcca9e | without response |

| Control | 15_22_15a | 24_xx_xx |
|---|---|---|
| stop | `E6 FE 16 00 00 00 00 00 05` | `05 02 00 00 00 00 00` |
| head_up | `E6 FE 16 01 00 00 00 00 04` | `05 02 00 00 00 01 00` |
| head_down | `E6 FE 16 02 00 00 00 00 03` | `05 02 00 00 00 02 00` |
| foot_up | `E6 FE 16 04 00 00 00 00 01` | `05 02 00 00 00 04 00` |
| foot_down | `E6 FE 16 08 00 00 00 00 FD` | `05 02 00 00 00 08 00` |
| anti_snore | `E6 FE 16 00 80 00 00 00 85` | `05 02 00 00 80 00 00` |
| memory_1 | `E6 FE 16 00 00 01 00 00 04` | `05 02 00 01 00 00 00` |
| memory_2 | `E6 FE 16 00 00 04 00 00 01` | `05 02 00 04 00 00 00` |
| tv | `E6 FE 16 00 40 00 00 00 C5` | `05 02 00 00 40 00 00` |
| zero_g | `E6 FE 16 00 10 00 00 00 F5` | `05 02 00 00 10 00 00` |
| flat | `E6 FE 16 00 00 00 08 00 FD` | `05 02 08 00 00 00 00` |
| light | `E6 FE 16 00 00 02 00 00 03` | `05 02 00 02 00 00 00` |
| reset_memories | `E6 FE 16 00 10 00 08 00 ED` | `05 02 08 00 10 00 00` |

| Operation | 15_22_15a | 24_xx_xx |
|---|---|---|
| Query alarms | `E1 80 03 9B` | `00 C0` then `00 D0` |
| Clock (2026-11-27 06:30:00 local) | `E7 80 01 7E 0A 1B 06 1E 00 D0` | `07 04 1A 0B 1B 05 06 1E 00` |
| Disable both alarms | `ED 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8F` | `07 05 00 00 00 00 00 00 00` then `07 06 00 00 00 00 00 00 00` |
| Alarm 1 (Mon 06:30, memory 1) | `ED 80 03 06 1E 82 11 00 00 00 00 00 00 00 00 D8` | `07 05 82 05 06 1E 00 01 00` |

| Wake action | 15_22_15a | 24_xx_xx |
|---|---|---|
| flat | 28 | 9 |
| memory_1 | 17 | 5 |
| memory_2 | 19 | 6 |
| zero_g | 13 | 1 |
| anti_snore | 16 | 4 |
| tv | 15 | 3 |

| Behavior | Timing |
|---|---|
| Held control | Immediate, refresh every 300 ms |
| Release / cancel | STOP immediately and 100 ms later |
| Save memory | Same memory frame held for 5000 ms, then release |
| Reset memories | 31 copies every 200 ms; ends refresh without terminal STOP |
<!-- /generated -->

#### Timing

All ordinary controls refresh while held and release with the STOP schedule
above. A Home Assistant tap bounds the hold using its movement pulse count.
The connection subscribes before syncing the current local clock. Notification
subscription has at most two attempts. There are no background command timers.

15_22_15A alarm queries repeat once after 300 ms. An alarm change queries after
350 ms and repeats that query 350 ms later. 24_XX_XX queries both slots once,
100 ms after setting a slot. Turning both off spaces its two writes by 100 ms.
Reset settings closes alarms, then starts the memory-reset stream at two seconds.
Normal memory reset ends by ending refresh; cancellation sends the route STOP.
Within 45 seconds of recall, a pressed Stop sends Head up twice at 300 ms,
then the route's two ordinary STOP writes.
Cleanup and delayed writes remain bound to the originating connection.

#### State and notifications

The alarm sensors expose raw time, enable flag, week mask and action code.
Their source attribute distinguishes `sent` (assumed after a successful write)
from `reported` (notification readback). A 15_22_15A single-slot change needs
both raw alarm records on the current connection so it can preserve the other
slot. Missing readback refuses the write. UI cache/default overlays from the
phone app do not substitute for bed readback.

Each 20-byte notification replaces the saved fragment. A later chunk of at
least three bytes is appended to that fragment. The current chunk selects
the parser and the joined bytes supply the fields. Alarm parsing also checks
the joined header. Duplicate candidates are ignored. The saved fragment is
cleared when the subscription ends. The 24_XX_XX
massage report is diagnostic only: timer is rounded up from raw units of 600,
wave is raw, and nonzero strength is integer division by three plus one.
The 15_22_15A massage header is rejected by the app's length rule.

### Superior sleep (SS350 / SS650)

**App:** [Superior sleep](https://play.google.com/store/apps/details?id=com.okin.bedding.superior.superior) 1.0.0 (2), `com.okin.bedding.superior.superior`

**Status:** Not yet tested

#### Setup

Choose **Superior sleep app**, then the app's exact product,
**SS350** or **SS650**. **Exact Bluetooth name** selects the transport:
a case-sensitive `BLE` prefix uses the `ble` route below; every other nonempty
name uses `nordic`. The app accepts any named device, so an unrelated name must
be selected manually. Shared `Smartbed`/`BLE` names offer only a weak candidate when the matching
route service is advertised, and preserve stronger receiver identification.
Name-only receivers remain available through explicit manual setup. No PIN, bonding or special MTU
is required by this profile. Home Assistant adapters and proxies are supported.

#### Controls

The two layouts use the same command format. The app's Head/Foot rows appear
as Back/Legs in Home Assistant. On SS650 the additional app Back row drives the
`neckTilt` command; the integration calls this Head, without measured position
or a claim about the mechanism. Lumbar is the fourth row.

SS350 offers combined massage strength and wave controls. SS650 offers separate
head/foot strength and mode controls. Their identically encoded wave-increase
and mode-cycle functions belong to different product layouts. The timer button
cycles the bed timer; it cannot select a fixed duration directly.

<!-- generated:superior-sleep -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Profile | Bed type | App motor labels | Presets | Massage adjustments | Programmable |
|---|---|---|---|---|---|
| superior_sleep_ss350 | `superior_sleep` | head, foot | flat, zero_g, anti_snore, lounge, memory_1, memory_2 | massage_up, massage_down, wave_up, wave_down, massage_timer | memory_1, memory_2, lounge, zero_g |
| superior_sleep_ss650 | `superior_sleep` | head, foot, back, lumbar | flat, zero_g, anti_snore | massage_head_up, massage_head_down, massage_foot_up, massage_foot_down, massage_mode, massage_timer | zero_g |

| Name route | Service | Write without response | Notify |
|---|---|---|---|
| nordic | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |
| ble | `00001000-0000-1000-8000-00805f9b34fb` | `00001001-0000-1000-8000-00805f9b34fb` | `00001002-0000-1000-8000-00805f9b34fb` |

| Action | Frame |
|---|---|
| head_up | `05 02 00 00 00 01 00` |
| head_down | `05 02 00 00 00 02 00` |
| foot_up | `05 02 00 00 00 04 00` |
| foot_down | `05 02 00 00 00 08 00` |
| lumbar_up | `05 02 00 00 00 10 00` |
| lumbar_down | `05 02 00 00 00 20 00` |
| back_up | `05 02 00 00 00 40 00` |
| back_down | `05 02 00 00 00 80 00` |
| flat | `05 02 08 00 00 00 00` |
| zero_g | `05 02 00 00 10 00 00` |
| anti_snore | `05 02 00 00 80 00 00` |
| lounge | `05 02 00 00 20 00 00` |
| memory_1 | `05 02 00 01 00 00 00` |
| memory_2 | `05 02 00 04 00 00 00` |
| reset_memories | `05 02 08 00 10 00 00` |
| light | `05 02 00 02 00 00 00` |
| motion_on | `05 02 00 02 10 00 00` |
| motion_off | `05 02 00 02 80 00 00` |
| massage_on | `05 02 00 08 00 00 00` |
| massage_off | `05 02 02 00 00 00 00` |
| massage_head_up | `05 02 00 00 08 00 00` |
| massage_head_down | `05 02 00 80 00 00 00` |
| massage_foot_up | `05 02 00 00 04 00 00` |
| massage_foot_down | `05 02 01 00 00 00 00` |
| massage_up | `05 02 00 00 0C 00 00` |
| massage_down | `05 02 01 80 00 00 00` |
| massage_mode | `05 02 10 00 00 00 00` |
| wave_up | `05 02 10 00 00 00 00` |
| wave_down | `05 02 04 00 00 00 00` |
| massage_timer | `05 02 00 00 02 00 00` |
| stop | `05 02 00 00 00 00 00` |
| speech_stop | `05 02 00 00 00 03 00` |
| query_massage | `00 B0` |
| query_alarm | `00 C0` |

| Operation | Timing |
|---|---|
| Held refresh | 100 ms |
| One-shot, STOP and queries | 2 attempts, 100 ms apart |
| Save/reset gesture | 6000 ms of the recall/chord frame, then STOP |
| Motion activation on/off | 5000 ms refresh, then end without STOP |
| Massage release | Refresh continues until query starts after 100 ms; no STOP |
| Startup massage / post-alarm query | +500 ms from operation start |

Selected speech targets: `head_up`, `head_down`, `foot_up`, `foot_down`,
`back_up`, `back_down`, `lumbar_up`, `lumbar_down`, `speech_stop`, `lounge`,
`zero_g`, `anti_snore`, `flat`, `memory_1`, `memory_2`, `massage_on`,
`massage_off`, `light`, `motion_on`, `motion_off`.
<!-- /generated -->

#### Timing

Ordinary controls use button timing. The card and `hold_control` renew movement
only for the active press, then run its release. A regular tap is bounded by
**Movement per tap** at the profile's refresh interval. Massage release leaves
the timer alive until its delayed query, including a refresh due in that window.
Other held movement, preset and light controls release with STOP.

STOP only lets a key go. While a preset may run, a pressed Stop first sends the
app's spoken "stop", `speech_stop`, for one refresh interval; see
[Scheduling and cancellation](../COMMAND_LIFECYCLE.md#stop).

Save buttons require confirmation and hold the existing recall frame. Reset
saved presets is a disabled, confirmed maintenance button for the app's
Flat + Zero gravity chord. Neither operation has a separate save opcode, and
its physical effect has not been tested. Under-bed motion activation has no
reported state; the switch shows a delivered command, or unknown after a
partial command or disconnect. Its refresh ends without an invented STOP.
The app's Massage on and Massage off keys are the **Massage** switch, shown the
same way; the massage timer, mode and level sensors show what the bed reports.

The command-input action preserves the selected speech callers' timing.
Nonmotor preset, light and massage on/off targets use the one-shot attempts;
selected motor targets refresh until the requested HA duration or cancellation.
The app has no automatic timeout for speech motion, so HA bounds that duration.
The ten massage adjustments have no selected speech input. No audio is used.

#### Notifications

Each live route passes complete notifications directly. Truncated frames are
ignored safely. Massage reports use `A5 0B 0E`; remaining seconds are the
bitwise OR of the shifted high byte and low byte. The app groups them into
10/20/30-minute display buckets, with zero outside that range. Mode is the raw
byte minus one. Levels retain the app's non-linear calculation; no absolute
level setter or position slider is inferred.

`A5 0C` reports alarm hour, minute, raw mask and transformed app selector
(5 becomes 17, 6 becomes 19, other values become 9). The independent app display
maps bits 6 through 1 to Monday through Saturday, with Sunday at bit 0.
Outbound alarm writes use enable bit 7, Monday through Saturday at bits 1 through
6 and Sunday at bit 0. These paths are independent: the integration never
converts a received mask into an outbound schedule or asserts a round trip.
Physical response semantics remain unknown. Alarm fields are diagnostic and
remain unknown until reported; writes do not invent readback state.

#### Services

- `sync_clock` writes HA local time, including Monday=1 through Sunday=7.
  Startup also sets the clock and queries massage state.
- `set_alarm` supports weekdays and the app's `m1`/`m2` choices as
  `wake_mode_1`/`wake_mode_2`. Both selected choices encode selector 6 in the
  shipped builder. Disabling zeroes mask, hour and minute. A delayed query reads
  the app display independently. There is no inferred memory/actuator meaning.
- `hold_control` accepts the product's held button controls, excluding saves,
  reset and fixed five-second motion-activation operations.
- `superior_sleep_speech` accepts exactly the selected targets listed above.
  It also makes the app's shared speech targets available when absent from a
  product's ordinary page. No duplicate speech button entities are created.

#### Evidence

Based on Superior sleep 1.0.0 (2), as available on November 18, 2026, which
sends these frames on both product routes. Hardware, physical save effects and
notification scaling have not been tested.


### Leva Bed Remote

**App:** [Leva Smart App](https://play.google.com/store/apps/details?id=com.levasleep.bedremote) 1.0.3, `com.levasleep.bedremote`

**Status:** Not yet tested

#### Setup

Choose **Leva Bed Remote (Leva Smart App)**, select the Bluetooth device the
app controls and choose your model and receiver. Bluetooth advertisements share
services with other products, so select Leva explicitly. A name beginning with `okin` or containing `okin-ble` is a clue to
the OKIN route. Home Assistant checks the exact service, write characteristic
and required write mode when it connects. A live mismatch returns you to the
receiver question.

Select **Nordic UART** for a Nordic-only receiver, **OKIN (FFE5/FFE9)** for an
OKIN-only receiver, or **OKIN and Nordic UART** when the same receiver exposes
both. With both, Home quick presets use OKIN and Remote uses Nordic UART except
on Elite 500, where both use OKIN. With OKIN alone the other models offer only
their Home quick presets. For two physical sides, configure each receiver
separately, then combine them. Each side keeps its own model and controls.
Combined controls are limited to what both sides offer.

<!-- generated:leva-routes -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Route | Service | Write characteristic | Write mode |
|---|---|---|---|
| Evolution | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | With response |
| Ascent | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` | Without response |
| Okin | `0000ffe5-0000-1000-8000-00805f9b34fb` | `0000ffe9-0000-1000-8000-00805f9b34fb` | With response |

| Model | Nordic UART Remote and Home | OKIN Remote | OKIN Home |
|---|---|---|---|
| Ascent | Ascent | None | OKIN |
| Elite 250 | Ascent | None | OKIN |
| Elite 500 | Ascent | OKIN | OKIN |
| Evolution LX | Evolution | None | OKIN |
| Quest Elite | Evolution | None | OKIN |
<!-- /generated -->

#### Controls

<!-- generated:leva-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Model | Remote movement | Remote presets and extras |
|---|---|---|
| Ascent | Back, legs, pillow, lumbar | Flat, zero gravity, anti-snore, TV, light, head massage, feet massage, massage timer, massage mode |
| Elite 250 | Back, legs | Flat, zero gravity |
| Elite 500 | Back, legs | Flat, zero gravity, anti-snore, TV, light, head massage, feet massage, massage timer, massage mode |
| Evolution LX | Back, legs, pillow, lumbar | Flat, zero gravity, anti-snore, TV, recall memory 1, recall memory 2, under-bed light, head massage, feet massage, massage timer |
| Quest Elite | Back, legs, pillow, lumbar | Flat, zero gravity, anti-snore, TV, recall memory 1, recall memory 2, under-bed light, head massage, feet massage, massage timer |
<!-- /generated -->

The Home presets are flat and zero gravity on Elite 250, with anti-snore and TV
on the other models. When the Home and Remote screens use different routes on
the same receiver, the dashboard adds **Home quick** buttons for those presets.
The light is a toggle. The massage buttons cycle the bed's settings. Presets
run as taps and the two memory slots are recall only.

Evolution uses a four-byte N-frame word and Ascent uses a five-byte word. The
tables reflect the byte order as sent. OKIN wraps its word in the RF-Gateway
envelope, with the low-byte complement checksum. Ascent's `07 04` clock
encodes year, month, date, weekday (Sunday zero), hour, minute and second in
packed BCD from Home Assistant's local time.

<!-- generated:leva-commands -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| App command | Evolution | Ascent | OKIN |
|---|---|---|---|
| `stop` | `04 02 00 00 00 00` | `05 02 00 00 00 00 00` | `E5 FE 16 00 00 00 00 06` |
| `headUp` | `04 02 00 00 00 01` | `05 02 00 00 00 01 00` | `E5 FE 16 01 00 00 00 05` |
| `headDown` | `04 02 00 00 00 02` | `05 02 00 00 00 02 00` | `E5 FE 16 02 00 00 00 04` |
| `footUp` | `04 02 00 00 00 04` | `05 02 00 00 00 07 00` | `E5 FE 16 04 00 00 00 02` |
| `footDown` | `04 02 00 00 00 08` | `05 02 00 00 00 08 00` | `E5 FE 16 08 00 00 00 FE` |
| `pillowTiltUp` | `04 02 00 00 00 10` | `05 02 00 00 00 50 00` |  |
| `pillowTiltDown` | `04 02 00 00 00 20` | `05 02 00 00 00 20 00` |  |
| `lumbarUp` | `04 02 00 00 00 40` | `05 02 00 00 00 40 00` |  |
| `lumbarDown` | `04 02 00 00 00 80` | `05 02 00 00 00 80 00` |  |
| `flat` | `04 02 08 00 00 00` | `05 02 08 00 00 00 00` | `E5 FE 16 00 00 00 08 FE` |
| `zeroG` | `04 02 00 00 10 00` | `05 02 00 00 10 00 00` | `E5 FE 16 00 10 00 00 F6` |
| `antiSnore` | `04 02 00 00 80 00` | `05 02 00 00 80 00 00` | `E5 FE 16 00 80 00 00 86` |
| `tv` | `04 02 00 00 40 00` | `05 02 00 00 40 00 00` | `E5 FE 16 00 40 00 00 C6` |
| `memory1` | `04 02 00 01 00 00` |  |  |
| `memory2` | `04 02 00 00 20 00` |  |  |
| `underBedLight` | `04 02 00 02 00 00` |  |  |
| `massageHeadPlus` | `04 02 00 00 01 00` | `05 02 00 00 08 00 00` | `E5 FE 16 00 08 00 00 FE` |
| `massageFeetPlus` | `04 02 00 00 04 00` | `05 02 00 00 04 00 00` | `E5 FE 16 00 04 00 00 02` |
| `massageTimer` | `04 02 00 00 08 00` | `05 02 00 00 02 00 00` | `E5 FE 16 00 02 00 00 04` |
| `light` |  | `05 02 00 02 00 00 00` | `E5 FE 16 00 00 02 00 04` |
| `massageMode` |  | `05 02 10 00 00 00 00` | `E5 FE 16 00 00 40 00 C6` |
<!-- /generated -->

#### Timing

After a one-shot recall on the Nordic Remote, **Stop all** refreshes Head up
twice at the app's 100 ms interval, then sends that route's ordinary zero.
Home-only receivers have no direction key on that route.


Movement refreshes for the duration of a hold and sends the selected route's
release frames on finish, Stop or cancellation. Ascent initializes the clock
before the first action on a connection and again after STOP. Cancellation
aborts pending clock or movement work on that connection. Only motor directions
can be held.

<!-- generated:leva-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Route | Held refresh | Release copies | Release gap | Write retry gaps |
|---|---|---|---|---|
| Evolution | 100 ms | 3 | 50 ms | 50 ms, 100 ms |
| Ascent | 100 ms | 1 |  |  |
| Okin | 100 ms | 3 | 50 ms |  |

The link settles for 200 ms after notification setup. Ascent clock sync writes 3
records at 50 ms gaps and settles for 500 ms.
<!-- /generated -->

On dual-route models, Stop can also interrupt a recent Home quick preset.
It uses the directional remote for the Back up tap and releases both routes.

#### Notifications

Nordic receivers can send raw notifications or indications through the standard
Bluetooth subscription. The integration uses these for diagnostics. There is no
reported position, light or massage state.

#### Services

Use [Hold control](../SERVICES.md#hold_control) or
[Timed move](../SERVICES.md#movement-and-memory) for one supported motor direction. Use
[Set bed clock](../SERVICES.md#sync_clock) on the Ascent route (including Elite
250 and Elite 500 on Nordic UART). The clock action sets time only.

#### Evidence

Based on Leva Smart App 1.0.3.

### Shuda

**App:** Shuda 1.0.6 (19), `com.okin.shuda`

**Status:** Not yet tested

#### Setup

Choose **Shuda app** for the bed. Home Assistant offers it as a choice for a
Bluetooth device whose name starts with `smartbed` and advertises the shared
Nordic UART service. Use manual setup if your receiver only advertises its
name. Shuda uses one layout with head and foot movement. Each connected
receiver needs the Nordic UART write-with-response and notify or indicate
characteristics. The app sends no PIN or authentication frame.

#### Controls

The two covers move the back and legs. The preset buttons recall Flat, Zero
gravity, TV or Memory 1. **Toggle light** sends the under-bed light key. The
receiver supplies alarm state only. The light has no reported on/off state.

Use **Save memory 1**, **Save zero gravity** or **Save TV** to send the app's
long-press save gesture. Physical memory retention still needs testing.

<!-- generated:shuda-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Command | Word | Frame |
|---|---|---|
| Head up | `0x0000000001` | `05 02 00 00 00 01 00` |
| Head down | `0x0000000002` | `05 02 00 00 00 02 00` |
| Feet up | `0x0000000004` | `05 02 00 00 00 04 00` |
| Feet down | `0x0000000008` | `05 02 00 00 00 08 00` |
| Flat | `0x0008000000` | `05 02 08 00 00 00 00` |
| Zero-G | `0x0000001000` | `05 02 00 00 10 00 00` |
| Memory 1 | `0x0000010000` | `05 02 00 01 00 00 00` |
| TV | `0x0000004000` | `05 02 00 00 40 00 00` |
| Under-bed light toggle | `0x0000020000` | `05 02 00 02 00 00 00` |
| STOP / release | `0x00000000` | `05 02 00 00 00 00 00` |

| Alarm and clock operation | Example frame |
|---|---|
| Sync local clock (2026-11-24 14:37:42) | `07 04 1A 0B 18 02 0E 25 2A` |
| Set slot 1, weekdays at 07:30, memory 1 | `07 05 BE 05 07 1E 00 01 00` |
| Turn off the same slot, retaining its schedule | `07 05 BE 05 07 1E 00 00 00` |
| Query slot 1 | `00 C0` |
| Query slot 2 | `00 D0` |
| Query slot 3 | `00 E0` |

| Setting | Value |
|---|---|
| Held refresh | 200 ms |
| Save gesture | 5.5 seconds |
| Maximum recall hold | Less than 5 seconds |
| Release | 1 STOP |
| Alarm wake actions | `memory_1` (5), `flat` (9), `zero_g` (1) |
<!-- /generated -->

#### Timing

The controller refreshes the held key at the interval above and sends STOP
when the press ends or is cancelled. The dashboard can renew holds for motor
directions, Flat and Toggle light. A normal recall sends one press and release.
The controls shared with a save gesture have a bounded recall duration.
Within 45 seconds of recall, a pressed Stop sends two Head up writes 200 ms
apart and then the usual STOP.
Clock and alarm settings go out as bare Okin setting records, without the `05 02`
head and the zero trailer of a key. Query frames are standalone. These frames
carry no checksum.

#### Notifications

On connection, the controller subscribes, sets the local bed clock and queries
the two alarm slots. Each alarm sensor shows the last reported time and
carries its enabled state, wake action and weekday mask. Editing a repeat
schedule sets bit 7 and uses Sunday through Saturday for bits 0 through 6.
An empty selection sends zero. Turning off a slot keeps its reported schedule
fields without re-encoding the weekday selection.

If a receiver reports a third slot, Home Assistant remembers it and can
query it on a later refresh or connection when its saved weekday byte is below
128. Setup still exposes two alarm slots. The reply has no movement or light
fields. Massage notifications carry no usable app state.

#### Services

Use [hold_control](../SERVICES.md#hold_control) for a timed press and
[sync_clock](../SERVICES.md#sync_clock) to set the clock explicitly.
[Set alarm](../SERVICES.md#set_alarm) configures slot 1 or 2 with
`weekdays` and an explicit wake action. Choose `memory_1` with
`confirm_custom_position: true` to wake to the saved position. To check for
overlaps, enabling an alarm requires a report for the other ordinary slot on
the current connection. Turning one off requires a report for its own slot.

#### Evidence

Based on the Shuda 1.0.6 (19) Android app. The command, clock and alarm vectors
are checked in `tests/test_shuda.py`.

## Notes

### Related Okin formats

The OKIN ComfortBed II-N app picks a protocol by device name:

| Device prefix | Protocol | Frame |
|---|---|---|
| `okin-ble` | CB.13/CB.15 (FFE5) | 9 bytes: `[0xE6, 0xFE, 0x16, cmd(4), side, checksum]` |
| `smartbed` | CB.24 (Nordic UART) | 7 bytes: `[0x05, 0x02, cmd(4), 0x00]` (no checksum) |

Extra motors in those apps: neck `0x00000010`/`0x00000020`, lumbar
`0x00000040`/`0x00000080`, hips (CB.24) `0x40000000`/`0x80000000`.

Other Okin formats, which share roots but not frames: [Nectar](okin-5a.md#nectar)
(7 bytes), [Mattress Firm 900](okin-5a.md#mattress-firm-900--iflex) (7 bytes over Nordic UART),
[Okin CST](#okin-cst) (14 bytes) and [Okin 64-Bit](#okin-64-bit) (10-byte
`08 02` frames; select it for a `NORA_CON` / `NORACON` controller or the
`com.okin.bedding.adjustbed` app). The
[brand lookup](../SUPPORTED_ACTUATORS.md) lists which brands use which family.

### Analysis provenance

- **Customatic:** based on the Clarity, Jerome's and Remedy 1.0.1 apps.
- **Leggett Okin:** based on Prodigy 4 1.2.0 (`com.leggett.prodigy4`); the
  CU170 status mapping supplements it.
- **FurniMove:** based on FurniMove 2.2.0 (`com.okin.okinsmartcomfort`).
- **Resident Adjustable Base:** based on `com.okin.resident.release` 1.0.0. This
  app is separate from the Rize Resident CST profile.

### Rize Remedy II

**App:** Rize Remedy II 1.0.1 (2), `com.okin.bedding.rizeii`

**Status:** Not yet tested

#### Setup

Choose **Rize Remedy II app**. There are no further questions: the layout has
head, foot and lumbar motors, massage and lights. **Movement per tap** can be set
from 1 to 600. The three memory buttons save Zero Gravity, Incline and Leisure.

##### Known models

- One fixed product and protocol in the Rize Remedy II app.
- Select **Rize Remedy II app** explicitly. Generic OKIN names do not identify this app.

##### Protocol Details

The app uses the 96-bit N-frame: `0c 02`, two big-endian 32-bit fields,
then four zero bytes. Every live frame reproduces through the shared codec.

| Role | UUID |
| --- | --- |
| Service | `62741523-52f9-8864-b1ab-3b3a8d65950b` |
| Write | `62741525-52f9-8864-b1ab-3b3a8d65950b` |
| Notify | `62741625-52f9-8864-b1ab-3b3a8d65950b` |
| Optional model read | `00002a24-0000-1000-8000-00805f9b34fb`, Device Information service |

The app leaves the Android characteristic write type unchanged. HA requires
one exact writable command role and one notifying role in the service. It
prefers `write`, falling back to `write-without-response` only when advertised.
This is HA policy, not proof of the app's ATT mode. HA awaits subscription
completion; the app only checks admission of its notification/CCCD requests.
The optional readable model value is logged after one second and selects no
capability. There is no protocol startup payload, app PIN, bond request, MTU
request or side byte. Generic HA adapters, Bluetooth proxies and authentication
recovery remain platform features.

##### Detection / Setup

The app scans without a service filter and accepts names starting with `okin`,
case-insensitively. HA offers a name-only app candidate, preserving stronger
receiver matches. Choose the app manually; there is no product or protocol
selector. The fixed layout has head, foot and lumbar axes, massage and lighting.
Pulse count remains configurable at the app's 100 ms refresh interval.

#### Controls

##### Apps

| App | Profile | Hardware |
| --- | --- | --- |
| Rize Remedy II 1.0.1 (2) | `rize_remedy_ii` | Unverified |

##### Features

| Feature | Support |
| --- | --- |
| Motors | Head, foot, lumbar up/down and bed-wide STOP |
| Recall | Flat, Anti-Snore, Leisure, Zero Gravity, Incline |
| Save | Flat + Zero Gravity, Flat + Incline, Flat + Leisure |
| Light | Toggle, on, off; state is assumed, not read |
| Massage | Waves 1/2/3, shared intensity increase/decrease, off |
| Position feedback | None |
| Save response | Session-local source acknowledgment, not storage or position telemetry |

##### Commands

<!-- generated:rize-remedy-ii-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Frame |
|---|---|
| Stop | `0C 02 00 00 00 00 00 00 00 00 00 00 00 00` |
| Head Up | `0C 02 00 00 00 01 00 00 00 00 00 00 00 00` |
| Head Down | `0C 02 00 00 00 02 00 00 00 00 00 00 00 00` |
| Foot Up | `0C 02 00 00 00 04 00 00 00 00 00 00 00 00` |
| Foot Down | `0C 02 00 00 00 08 00 00 00 00 00 00 00 00` |
| Lumbar Up | `0C 02 00 00 00 10 00 00 00 00 00 00 00 00` |
| Lumbar Down | `0C 02 00 00 00 20 00 00 00 00 00 00 00 00` |
| Flat | `0C 02 08 00 00 00 00 00 00 00 00 00 00 00` |
| Anti Snore | `0C 02 00 00 80 00 00 00 00 00 00 00 00 00` |
| Lounge | `0C 02 00 00 20 00 00 00 00 00 00 00 00 00` |
| Zero G | `0C 02 00 00 10 00 00 00 00 00 00 00 00 00` |
| Incline | `0C 02 00 00 40 00 00 00 00 00 00 00 00 00` |
| Save Lounge | `0C 02 08 00 20 00 00 00 00 00 00 00 00 00` |
| Save Zero G | `0C 02 08 00 10 00 00 00 00 00 00 00 00 00` |
| Save Incline | `0C 02 08 00 40 00 00 00 00 00 00 00 00 00` |
| Light Toggle | `0C 02 00 02 00 00 00 00 00 00 00 00 00 00` |
| Light On | `0C 02 00 00 00 00 00 00 00 40 00 00 00 00` |
| Light Off | `0C 02 00 00 00 00 00 00 00 80 00 00 00 00` |
| Wave 1 | `0C 02 00 00 00 00 00 08 00 00 00 00 00 00` |
| Wave 2 | `0C 02 00 00 00 00 00 10 00 00 00 00 00 00` |
| Wave 3 | `0C 02 00 00 00 00 00 20 00 00 00 00 00 00` |
| Massage Intensity Up | `0C 02 00 00 0C 00 00 00 00 00 00 00 00 00` |
| Massage Intensity Down | `0C 02 01 80 00 00 00 00 00 00 00 00 00 00` |
| Massage Off | `0C 02 02 00 00 00 00 00 00 00 00 00 00 00` |
<!-- /generated -->

##### Timing and release

One refresh lane writes immediately and then every 100 ms while held. Ordinary
covers send the configured pulse count. Renewable card holds continue until
release, cancellation or lease expiry; all three axes share one physical
resource. The app's exact-value action switch does not prove arbitrary
concurrent motor bit unions. HA serializes replacements and completes cleanup
before admitting the next operation.

The active voice path stops one-shots after 500 ms. HA uses that bounded press
for preset, light, massage and save buttons; `hold_control` accepts an explicit
duration up to 60 seconds. Saves are simultaneous Flat + preset chords with no
source hold threshold. The three named HA memory slots are Zero Gravity,
Incline and Leisure; these names alias those exact chords, not generic app
memory numbers. Releasing both keys sends STOP at +100 and +200 ms. Releasing
one app key redispatches remaining Flat or recall; in HA, starting that remaining
control first releases the previous operation. Cleanup uses fresh cancellation
events and captured connection identity, so old delayed STOPs cannot affect a
replacement controller or paired side.

##### Notifications

A save response requires more than ten bytes, byte 6 equal to `A0`, and signed
byte 10 positive (`01` through `7F`), plus a pending save in the subscribed,
connected session. The source pending codes are Zero Gravity 5, Incline 6,
Leisure 3. STOP preserves pending intent. HA records the captured pending
operation once, and invalidates it on disconnect/unsubscribe, failure or another
operation. Overlapping unresolved saves make untagged replies ambiguous until
the next session. A response never claims physical memory persistence. No
position, massage or lighting state is hydrated.

#### Services

Use the normal movement, preset, save-memory, lighting and massage entities or
shared actions. `hold_control` supports the profile's named controls, including
`save_zero_g`, `save_incline` and `save_lounge`. Two-address HA pairs retain each
physical side's profile and session. This app proves no single-address side
selection or autonomous app reconnect; HA supplies its normal reconnect and
safe unload cleanup.

#### Evidence

Based on `com.okin.bedding.rizeii` 1.0.1 (2).
The profile reproduces all 24 live command literals. GATT/write-mode behavior,
physical axis mapping, release effects, save acknowledgments and memory
persistence need testing by owners.

### Comfort Enhancement 3

**App:** [Comfort Enhancement 3](https://play.google.com/store/apps/details?id=com.okin.apex)
1.4.0 (5), `com.okin.apex`. Acquisition name: Comfort Plus3.

**Status:** Not yet tested

#### Setup

1. Choose **Comfort Enhancement 3 / Comfort Plus3 app**.
2. Choose the remote whose buttons match yours, or choose to enter a code and
   type the exact remote code. Each remote is listed with its codes and buttons.
   The bed's name does not tell the remotes apart.

The remote decides every control. On a bed with two receivers, each side keeps
its own remote. When HA finds two receivers for a split-head base, set up each
receiver, then combine them into a Dual Bed.

The app picks a remote by its picture, and its code entry knows only its own
codes. The table below lists the codes HA accepts: the app's, plus 94939. Many
printed codes are in neither, so choose by buttons when yours is missing. The head, foot, memory, preset, light and massage
commands are the same on every remote; only the extra movement groups differ.
In the app, an unknown typed code falls back to a bare remote without M2,
Zero G, TV, Zzz or massage. HA asks for the matching remote instead.

Codes are case-sensitive. Code 94939 (King Koil ENH20S split-head remote) is not
in the app; its owner's remote has the buttons of 93372, so HA accepts it for
that remote ([#1260](https://github.com/kristofferR/ha-adjustable-bed/issues/1260)).
Neither the app nor DewertOkin's handset catalog lists it.

The shared Okin service offers an app candidate and preserves stronger receiver
signatures. No Bluetooth name or manufacturer filter identifies this app or its
remote. Each physical address keeps its own remote selection and local state.
There are no additional physical side controls.

#### Controls

Head and Foot use the standard back and legs covers. M3/M4, MidBody, HeadTilt,
TFlat and combined Head + Foot are app-labelled group buttons, not claims about
measured anatomy or actuator count. The generated table lists every profile's
gates. Zzz uses the QS packet on TV-equipped profiles; the wake-up picker still
uses its own exact preset gates. Profile12 has wake-up massage without a main
massage page. UBL controls the bed light; the phone flashlight is separate.

<!-- generated:apex-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Index | Exact remote codes | Additional app groups | Memory | ZG | TV / Zzz | QS | Massage | Wake massage | Flat | UBL | Tilt |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 89746, 90882, 91334 | none | M1/M2 | yes | no | no | no | no | yes | yes | no |
| 1 | 92063, 91751 | none | M1/M2 | yes | no | no | no | no | yes | no | no |
| 2 | 89925, 90568 | M3 + M4 | M1/M2 | yes | no | no | no | no | yes | yes | no |
| 3 | 90566, 89927, 92169 | none | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |
| 4 | 90188, 92177 | Lumbar (M3) | M1 | yes | no | yes | yes | yes | yes | yes | no |
| 5 | 90192 | M3 + M4 | M1 | yes | no | yes | yes | yes | yes | yes | no |
| 6 | 91869, 91871, 92379 | M3 + M4 | M1 | yes | no | no | yes | yes | yes | yes | yes |
| 7 | 93567 | Head + Foot (M1 + M2) | M1/M2 | yes | yes | no | no | no | yes | yes | no |
| 8 | 93372, 94939 | Head + Foot (M1 + M2) | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |
| 9 | 93375 | MidBody (M3 + M4) | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |
| 10 | 93379 | M3 + M4, TFlat (M4) | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |
| 11 | PMT-5019 | MidBody (M3 + M4) | M1/M2 | no | no | no | no | no | no | yes | no |
| 12 | PMT-5020 | HeadTilt (M3 + M4) | M1/M2 | no | no | no | no | yes | no | yes | no |
| 13 | 95563 | MidBody (M3), TFlat (M4) | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |
| 14 | PMT-5024 | MidBody (M3), HeadTilt (M4) | M1/M2 | yes | yes | no | yes | yes | yes | yes | no |

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `0x00000001` | all | `04 02 00 00 00 01` |
| Head down | `0x00000002` | all | `04 02 00 00 00 02` |
| Feet up | `0x00000004` | all | `04 02 00 00 00 04` |
| Feet down | `0x00000008` | all | `04 02 00 00 00 08` |
| Memory 1 | `0x00001000` | all | `04 02 00 00 10 00` |
| Memory store (arm) | `0x00010000` | all | `04 02 00 01 00 00` |
| `m3_m4_up` | `0x00000050` | Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 10 | `04 02 00 00 00 50` |
| `m3_m4_down` | `0x000000A0` | Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 10 | `04 02 00 00 00 A0` |
| `tflat_up` | `0x00000040` | Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13 | `04 02 00 00 00 40` |
| `tflat_down` | `0x00000080` | Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13 | `04 02 00 00 00 80` |
| Memory 2 | `0x00002000` | Comfort Enhancement 3 remote 0, Comfort Enhancement 3 remote 1, Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 11, Comfort Enhancement 3 remote 12, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 20 00` |
| Zero-G | `0x00004000` | Comfort Enhancement 3 remote 0, Comfort Enhancement 3 remote 1, Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 40 00` |
| TV | `0x00003000` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 30 00` |
| `qs` | `0x00008000` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 80 00` |
| Flat | `0x10000000` | Comfort Enhancement 3 remote 0, Comfort Enhancement 3 remote 1, Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 10 00 00 00` |
| Under-bed light toggle | `0x00020000` | Comfort Enhancement 3 remote 0, Comfort Enhancement 3 remote 2, Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 11, Comfort Enhancement 3 remote 12, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 02 00 00` |
| `massage_duration` | `0x02000000` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 02 00 00 00` |
| Head massage | `0x00000800` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 08 00` |
| Foot massage | `0x00400000` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 40 00 00` |
| Wave massage | `0x80000000` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 80 00 00 00` |
| Stop massage | `0x00000400` | Comfort Enhancement 3 remote 3, Comfort Enhancement 3 remote 4, Comfort Enhancement 3 remote 5, Comfort Enhancement 3 remote 6, Comfort Enhancement 3 remote 8, Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 10, Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 04 00` |
| `midbody_up` | `0x00000010` | Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 00 10` |
| `midbody_up` | `0x00000050` | Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 11 | `04 02 00 00 00 50` |
| `midbody_down` | `0x00000020` | Comfort Enhancement 3 remote 13, Comfort Enhancement 3 remote 14 | `04 02 00 00 00 20` |
| `midbody_down` | `0x000000A0` | Comfort Enhancement 3 remote 9, Comfort Enhancement 3 remote 11 | `04 02 00 00 00 A0` |
| `head_tilt_up` | `0x00000040` | Comfort Enhancement 3 remote 14 | `04 02 00 00 00 40` |
| `head_tilt_up` | `0x00000050` | Comfort Enhancement 3 remote 12 | `04 02 00 00 00 50` |
| `head_tilt_down` | `0x00000080` | Comfort Enhancement 3 remote 14 | `04 02 00 00 00 80` |
| `head_tilt_down` | `0x000000A0` | Comfort Enhancement 3 remote 12 | `04 02 00 00 00 A0` |
| `head_foot_up` | `0x00000005` | Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8 | `04 02 00 00 00 05` |
| `head_foot_down` | `0x0000000A` | Comfort Enhancement 3 remote 7, Comfort Enhancement 3 remote 8 | `04 02 00 00 00 0A` |
| Lumbar up | `0x00000010` | Comfort Enhancement 3 remote 4 | `04 02 00 00 00 10` |
| Lumbar down | `0x00000020` | Comfort Enhancement 3 remote 4 | `04 02 00 00 00 20` |
| `tilt` | `0x00000090` | Comfort Enhancement 3 remote 6 | `04 02 00 00 00 90` |
| STOP / release | `0x00000000` | all | `04 02 00 00 00 00` |
<!-- /generated -->

#### Timing

Movement holds use the profile's refresh and STOP schedule in
[Choosing a profile](#choosing-a-profile). Ordinary cover presses retain the
configured motor pulse count. A renewable card hold streams until its lease
ends. HA serializes all resources for this app and captures the target session,
then awaits fresh-event STOP cleanup. A denied or stale gesture cannot schedule
a later STOP against another movement or physical bed.

Presets and memories recall once and release. Within 45 seconds of a recall,
a pressed Stop sends two Head up writes 100 ms apart before the two ordinary
release writes. **Tilt** (`0x90`) is a motor key: it
raises section 3 and lowers section 4, and repeats every 100 ms while held, like
the other motor keys. In Favorites, Zero Gravity's
first callback writes, then a case mismatch makes subsequent callbacks reject
until reset. HA keeps that single-press effect and does not expose a
uniform renewable preset stream. The System Tilt flag omission and unconditional
release after rejected presses are unsafe Android ownership bugs.

Saving memory writes the setter at 100..4000 ms, then the selected M1/M2 recall
at 4100/4200/4300 ms. Normal completion has no extra STOP or position read.
Cancellation releases safely. These packets differ from local favorite labels.

Massage duration cycles use zero, wait, step, wait. Initial duration/intensity
choices send the relative number of steps; Wave uses zero and one wave command.
The local countdown is an estimate, not reported bed state. Live expiry sends
the bed's paired control/schedule massage-stop effect. Flat clears the local
countdown without adding a massage-stop command.

#### Notifications

The controller requires write 1525 and notify 1625 under service 1523. Optional
standard Service Changed subscriptions are enabled and awaited, then bed
notifications get one retry. Optional model and firmware reads cannot change
capabilities; the model's HE150 comparison has no app effect. There are no
startup control writes, authentication, bonding, PIN, position parser or
heartbeat. The app requests MTU512 but does not prove a negotiated value; HA
uses its normal queued GATT transport for these short packets. Notifications
and ACKs carry no actuator, light or massage telemetry.

#### Services

`comfort_enhancement3_start_massage` takes duration, intensity and Head/Feet/HF/Wave.
`set_alarm` selects the current or next day, a slot,
optional massage/light and an exact supported preset. It removes the old slot
before rebuilding. `set_alarm` removes one slot.
There is no known read/list operation or physical slot maximum. The app numbers
wake-ups from 1, and stopping a massage writes slot 0, so a wake-up needs slot 1
or higher. Slot 0 can still be cleared, for a wake-up an older version of the
integration put there.

The schedule encoder concatenates `0B0D`, decimal slot/step text padded to two
characters, eight hexadecimal delay characters, eight command characters and
two duration characters, then parses hex pairs. Thus index 10 is encoded as
hexadecimal `10`, not a binary integer byte. HA accepts only the nominal
13-byte formatter domain (slot/step 0..99, unsigned fields). This is a wire-width
check, not a firmware capacity claim. Source overflows and odd-width failures
are rejected before any bed writes. Delay truncates microseconds to whole
seconds toward zero, tests the sign, then multiplies by ten. HA exposes valid
clock inputs and normalizes selected current/next day across calendar boundaries.

The source's due callback includes real bed massage-stop writes. HA retains
that effect with a captured session, slot generation and queued operation;
edits, deletion and disconnect invalidate stale callbacks. Bed programs already
written can continue without HA connected. Local callbacks require the same
live session. Phone reminders, music and notifications are separate.

#### Evidence

All original 29 literal and eight dynamic vectors are reproduced by the Okin
N-frame codec, including its schedule encoder. External owners may
validate firmware acceptance.



### OrmatekSmartBed

**App:** [OrmatekSmartBed](https://play.google.com/store/apps/details?id=com.okin.ormateksmartbed)
1.0.0 (2), `com.okin.ormateksmartbed`.

**Status:** Not yet tested on a physical bed

#### Setup

Choose **OrmatekSmartBed app** and select the same remote you use in the app or
enter its exact code. Codes are case-sensitive. Home Assistant offers
OrmatekSmartBed as a candidate when it sees the shared Okin service. Set up
each Bluetooth receiver as its own bed.

The bed must expose writable 1525 and notifying or indicating 1625 under the
62741523 vendor service. The integration writes with response, subscribes to
1625, and reads optional model and firmware information on the current link.

#### Controls

All layouts have head and foot movement. The table lists the extra movement,
presets, memories, massage and lighting. Hold a supported control in the
dashboard card to refresh it until release. Use **Save memory** with
confirmation to store the current position. Quiet sleep sends the same key as
the app's Zz button. Underbed lighting is a blind toggle.

Choose a massage mode and duration while massage is stopped. The massage switch
starts or stops it. **Step massage intensity** increases Head, Feet or Head and
feet, and lowers Wave while active. Another step at the last level stops
massage. Flat clears the local countdown. The level and end time show
integration state. If a stop fails, the switch shows an unknown state and
you can retry turning it off. Remote 13 offers scheduled massage only.

<!-- generated:ormatek-smartbed-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Remote | Exact codes | Extra movement | Immediate presets | Live massage | System light | Massage-page light | Wake-up massage | Wake-up positions |
|---|---|---|---|---|---|---|---|---|
| 1 | 89746, 90882, 91334 | none | Flat, Zero-G, Memory 1, Memory 2 | no | yes | no | no | Zero Gravity, M1, M2, None |
| 2 | 92063, 91751 | none | Flat, Zero-G | no | no | no | no | Zero Gravity, M1, M2, None |
| 3 | 89925, 90568 | Bed height | Flat, Zero-G, Memory 1, Memory 2 | no | yes | no | no | Zero Gravity, M1, M2, None |
| 4 | 90566, 89927, 92169 | none | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | yes | yes | Zero Gravity, TV, M1, M2, None |
| 5 | 90188, 92177 | Lumbar | Flat, Zero-G, Qs, Memory 1 | yes | yes | yes | yes | Zero Gravity, QS, M1, None |
| 6 | 90192 | Bed height | Flat, Zero-G, Qs, Memory 1 | yes | yes | yes | yes | Zero Gravity, QS, M1, None |
| 7 | 91869, 91871, 92379 | Bed height, Tilt | Flat, Zero-G, Memory 1 | yes | yes | yes | yes | Zero Gravity, M1, None |
| 8 | 93567 | Head and foot | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | no | yes | no | no | Zero Gravity, TV, M1, M2, None |
| 9 | 93372 | Head and foot | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | yes | yes | Zero Gravity, TV, M1, M2, None |
| 10 | 93375 | Mid-body | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | no | yes | Zero Gravity, TV, M1, M2, None |
| 11 | 93379 | Bed height, Bed tilt | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | yes | yes | Zero Gravity, TV, M1, M2, None |
| 12 | PMT-5019 | Mid-body | Memory 1, Memory 2 | no | yes | no | no | M1, M2, None |
| 13 | PMT-5020 | Head tilt | Memory 1, Memory 2 | no | yes | no | yes | M1, M2, None |
| 14 | 95563 | Mid-body, Bed tilt | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | yes | yes | Zero Gravity, TV, M1, M2, None |
| 15 | PMT-5024 | Mid-body, Head tilt | Flat, Zero-G, TV, Qs, Memory 1, Memory 2 | yes | yes | yes | yes | Zero Gravity, TV, M1, M2, None |

| Command | Word | Profiles | Frame |
|---|---|---|---|
| Head up | `0x00000001` | all | `04 02 00 00 00 01` |
| Head down | `0x00000002` | all | `04 02 00 00 00 02` |
| Feet up | `0x00000004` | all | `04 02 00 00 00 04` |
| Feet down | `0x00000008` | all | `04 02 00 00 00 08` |
| `extra_up` | `0x00000050` | OrmatekSmartBed remote 3, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 11 | `04 02 00 00 00 50` |
| `extra_down` | `0x000000A0` | OrmatekSmartBed remote 3, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 11 | `04 02 00 00 00 A0` |
| `tflat_up` | `0x00000040` | OrmatekSmartBed remote 11, OrmatekSmartBed remote 14 | `04 02 00 00 00 40` |
| `tflat_down` | `0x00000080` | OrmatekSmartBed remote 11, OrmatekSmartBed remote 14 | `04 02 00 00 00 80` |
| Flat | `0x10000000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 2, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 10 00 00 00` |
| Zero-G | `0x00004000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 2, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 40 00` |
| TV | `0x00003000` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 30 00` |
| `qs` | `0x00008000` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 80 00` |
| Memory 1 | `0x00001000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 12, OrmatekSmartBed remote 13, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 10 00` |
| Memory 2 | `0x00002000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 12, OrmatekSmartBed remote 13, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 20 00` |
| Memory store (arm) | `0x00010000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 12, OrmatekSmartBed remote 13, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 01 00 00` |
| Under-bed light toggle | `0x00020000` | OrmatekSmartBed remote 1, OrmatekSmartBed remote 3, OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 8, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 12, OrmatekSmartBed remote 13, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 02 00 00` |
| `massage_duration` | `0x02000000` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 02 00 00 00` |
| Head massage | `0x00000800` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 08 00` |
| Foot massage | `0x00400000` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 40 00 00` |
| Wave massage | `0x80000000` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 80 00 00 00` |
| Stop massage | `0x00000400` | OrmatekSmartBed remote 4, OrmatekSmartBed remote 5, OrmatekSmartBed remote 6, OrmatekSmartBed remote 7, OrmatekSmartBed remote 9, OrmatekSmartBed remote 10, OrmatekSmartBed remote 11, OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 04 00` |
| `midbody_up` | `0x00000010` | OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 00 10` |
| `midbody_up` | `0x00000050` | OrmatekSmartBed remote 10, OrmatekSmartBed remote 12 | `04 02 00 00 00 50` |
| `midbody_down` | `0x00000020` | OrmatekSmartBed remote 14, OrmatekSmartBed remote 15 | `04 02 00 00 00 20` |
| `midbody_down` | `0x000000A0` | OrmatekSmartBed remote 10, OrmatekSmartBed remote 12 | `04 02 00 00 00 A0` |
| `head_tilt_up` | `0x00000040` | OrmatekSmartBed remote 15 | `04 02 00 00 00 40` |
| `head_tilt_up` | `0x00000050` | OrmatekSmartBed remote 13 | `04 02 00 00 00 50` |
| `head_tilt_down` | `0x00000080` | OrmatekSmartBed remote 15 | `04 02 00 00 00 80` |
| `head_tilt_down` | `0x000000A0` | OrmatekSmartBed remote 13 | `04 02 00 00 00 A0` |
| `head_foot_up` | `0x00000005` | OrmatekSmartBed remote 8, OrmatekSmartBed remote 9 | `04 02 00 00 00 05` |
| `head_foot_down` | `0x0000000A` | OrmatekSmartBed remote 8, OrmatekSmartBed remote 9 | `04 02 00 00 00 0A` |
| Lumbar up | `0x00000010` | OrmatekSmartBed remote 5 | `04 02 00 00 00 10` |
| Lumbar down | `0x00000020` | OrmatekSmartBed remote 5 | `04 02 00 00 00 20` |
| `tilt` | `0x00000090` | OrmatekSmartBed remote 7 | `04 02 00 00 00 90` |
| STOP / release | `0x00000000` | all | `04 02 00 00 00 00` |
<!-- /generated -->

<a id="ormatek-smartbed-timing"></a>

#### Timing

<!-- generated:ormatek-smartbed-timing -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Operation | Timing |
|---|---|
| Held control | Immediate, then every 100 ms |
| Release or cancellation | STOP 200 ms and 300 ms after the hold ends |
| Preset, recall or light tap | One write, then STOP at +200 ms and +300 ms |
| Save position | 40 arm frames then three memory frames, all 100 ms apart |
| Live massage setup and steps | Zero and action frames 200 ms apart |
| Stop massage | Direct off and scheduled off together, repeated after 100 ms |
| Wake-up frame | 100 ms between submissions |
<!-- /generated -->

#### Notifications

The integration tries Service Changed (2A05) first when available. If the
receiver rejects that subscription, setup continues on the same connection.
The vendor subscription (1625) must succeed. BLE diagnostics show the received
data. This route reports no position or control state.

#### Services

Use [Set alarm](../SERVICES.md#set_alarm) with a quarter-hour in the next 24
hours and a slot from 1 to 99. The wake-up positions and massage choices follow
the editor. For example, remote 2 can schedule both memories and has no
immediate memory buttons. Confirm scheduled memory movement with
`confirm_custom_position`. Use [Change saved wake-up](../SERVICES.md#ormatek_smartbed_change_wake_up)
to enable, disable or remove a saved program. When the time passes, the slot
leaves **Enabled wake-ups** and keeps its settings for reuse.

Scheduled Wave defaults to level 3. The bed receives one Wave command for
every level. The selected level sets the starting point for **Step massage
intensity** after the local handoff. Levels 3 and 2 step down, and level 1
turns massage off.

Wake programs use the shared 13-byte scheduler frame. Step zero contains the
delay in tenths of a second, rounded down to whole seconds. Each effect is
preceded by a separator. Massage comes first, followed by light and position.
Only positions carry a nonzero hold on their effect frame. Editing clears the
selected slot before programming its replacement. If Stop interrupts the
replacement, the action reports an error and the cleared slot stays disabled.
Disabling and deleting send the same zeroed slot frame. Disabling keeps the
saved settings for reuse at the originally requested local time. Deleting
removes them. Set `confirmed: true` to delete a wake-up or re-enable one
that moves the bed to Memory 1 or Memory 2. Reconnect leaves the stored
wake programs on the bed alone. The local wake-massage handoff runs
only while its original Bluetooth session is still connected.

#### Evidence

Based on OrmatekSmartBed 1.0.0 (2) for Android.


### Alya Smart Furnishing (N-frame P3/P4)

**App:** [Alya Smart Furnishing](https://play.google.com/store/apps/details?id=com.okin.bedding.alya) 1.0.2, `com.okin.bedding.alya`

**Status:** Not yet tested

#### Setup

Select the explicit Alya BLE type and motor layout. The [Alya app guide](alya.md) holds this app's generated layout, transport and command tables and its release/state rules. Shared frames do not select another app's capabilities or timings.


### JobsAI

**App:** JobsAI智能助眠床 1.0.6 (7), `com.okin.bedding.jobs`

**Status:** Not yet tested

#### Setup

Choose **JobsAI智能助眠床 / Jobs AI app**, then the model selected in the app:
**Model X / Model Y** or **Model Z**. The app has no massage page for Model Z.
Automatic uses mode 1. Both modes use the same command table; mode 2 hides
its massage page but its live voice handler still sends those controls.

The app accepts a nonempty Bluetooth name starting with `okin`, ignoring
case. That shared name and the shared service do not identify Jobs, so select
this app explicitly. HA uses its Bluetooth adapters and proxies, with exact
writable command and notification roles from the codec transport table.
There is no app PIN or model negotiation. The model-number read is diagnostic
only and is logged as hex, as in the app log.

For two physical addresses, combine entries through HA's paired-bed setup.
Each side keeps its own mode, state and connection. A single address has no
proven side selector.

#### Controls

Head and foot covers, Flat, Anti-Snore, Lounge, Zero Gravity, Incline,
M1/M2 recalls and programming, plus Save Lounge/Zero Gravity/Incline buttons.
Massage has explicit On/Off, intensity increase/decrease, four numbered
modes and the app-labelled SMB On/Off. SMB's physical meaning and massage
waveforms have not been verified. Lights, lumbar and other hidden helpers
are not exposed. No motor position feedback is reported.

The shared generated command table lists each profile's words. The table
below generates the Jobs setting encoders and available alarm actions.

<!-- generated:okin-nframe-jobs-settings -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Setting | Action (recurring daily at 08:00) | Frame |
|---|---|---|
| Clock | local calendar | `07 06 1A 0B 1B 05 08 09 0A` |
| Read sleep |  | `00 C0` |
| Read wake |  | `00 D0` |
| Clear sleep |  | `07 05 00 00 00 00 00 00 00` |
| sleep | none | `07 05 FF 00 08 00 00 01 00` |
| sleep | flat | `07 05 FF 09 08 00 00 01 00` |
| sleep | custom | `07 05 FF 02 08 00 00 01 00` |
| Clear wake |  | `07 07 00 00 00 00 00 00 00` |
| wake | none | `07 07 FF 00 08 00 00 01 00` |
| wake | memory_2 | `07 07 FF 08 08 00 00 01 00` |
| wake | automatic, Model X or Y | `07 07 FF 0C 08 00 00 01 00` |
| wake | automatic, Model Z | `07 07 FF 07 08 00 00 01 00` |
<!-- /generated -->

#### Timing

See the generated profile timing table. The app waits after `sendCmd`, which
itself blocks once per connected bed. HA targets one physical link at a time,
using the source's single-bed minimum refresh interval. Movement and action
holds are bounded and finish with the two zero releases. Native preset and
massage presses use this app's bounded voice deadlines; programming uses its
five-second help gesture. The executable has no save duration gate, so that
default does not assert a device-side programming threshold.

Connection subscribes to notifications, optionally reads the model after one
second, then synchronizes the local clock after another 200 ms. These writes
and every held refresh/release remain bound to that BLE session. Disconnect,
STOP and replacement commands invalidate pending work; cancellation finishes
cleanup before returning. HA neither broadcasts blindly to all connected
beds nor preserves Android's uncancelled refresh and delayed callbacks.

#### Notifications

Packets of at least eleven bytes are accepted. Sleep and wake alarm types,
repeat masks, hours and minutes use signed bytes, and enabled means byte 9
is exactly one. Both alarm packets also pass through the shared status-byte
change detector. A changed byte 10 during pending programming records a save
response code; it does not prove storage succeeded. No checksum, position,
light or massage state is inferred. Each physical side has separate typed
state, and callbacks from an old link are ignored.

#### Services

`adjustable_bed.hold_control` exposes the named direct controls with a bounded
duration. `adjustable_bed.sync_clock` uses Home Assistant local time.
Read Sleep/Wake Alarm buttons request the corresponding state.

`adjustable_bed.set_alarm` takes `device_id`, optional paired `side`,
`slot` (1 for sleep, 2 for wake), `enabled`, minute-precision `time`,
`wake_action` and optional `weekdays` (Monday through Sunday, as in the
shared action). Selected weekdays recur. An empty selection sets the one-shot
bit of the day the alarm goes off: today, or tomorrow once the time has passed.
The app tries the same but its rollover never runs, so it keeps today's bit.

Sleep actions are `flat`, `memory_1` (the app's custom Anti/M1 label),
and `none`. Wake actions are `wake_up` (automatic for the selected mode),
`memory_2`, and `none`. Hidden `massage` and `wave_massage` actions, and
wake `memory_1`, can only preserve that same type after receiving it from
this bed on the current connection. They cannot select an unreceived hidden
type. Disable clears only the chosen slot. A matching query follows the
write after 500 ms. All selected physical sides are validated before any
alarm is written.

#### Evidence

JobsAI智能助眠床 1.0.6 (7), `com.okin.bedding.jobs`.
Static app behavior is verified. Peripheral properties, watchdog behavior,
save thresholds/outcomes, alarm effects and massage/SMB effects remain
unverified on hardware. The unsafe spoken Stop route is not used: HA sends
the zero release instead of the app's head-up pulse. Android speech and
companion UI, network/cloud/account services and firmware updating are
outside the direct-bed controls.

### MattressPoint

**Status:** Not yet tested

**App:** MattressPoint 1.0.3 (5), `com.okin.MattressPoint`.

#### Known Models

BOX2422 and BOX2442, with Bluetooth platform names starting with `SmartBed`.

#### Features

Both models move the back and legs independently or together, and offer Flat,
Zero gravity and a light toggle. BOX2442 adds head tilt and lumbar. BOX2422 adds
TV position, Lounge and Anti-snore. The explicit Save buttons hold the matching
preset for six seconds. **Reset saved positions** uses the combined Flat and
Zero gravity gesture for six seconds. Save and reset require confirmation.

Massage has an on/off switch, head and foot strength steps, mode steps and a
timer-cycle button. When massage state is unknown, Home Assistant reads it from
the bed before using a step control. Use
`hold_control` with `massage_on`, `massage_off` or `massage_timer` to repeat the
corresponding command while held. The bed clock supports `sync_clock`.

Use [`set_alarm`](../SERVICES.md#set_alarm) to set a local wake alarm. Choose
`massage` for vibration or one of `memory_1`, `zero_g`, `lounge` and `tv` for a
position. Confirm a position with `confirm_custom_position`. With weekdays left
empty, the action schedules a one-shot alarm using the app's local day rule.

#### Detection / Setup

Select the **MattressPoint app**. Setup suggests the box reported in the first
Bluetooth manufacturer-data value. A valid advertisement takes precedence on
connection. If the value is missing or exactly four bytes long, Home Assistant
uses the selected box. Shared names and Nordic UART services suggest an app
choice. Setup checks the Nordic UART service, a write-without-response
characteristic and a notification or indication characteristic. Offline setup
can be saved. Commands require the actual channels.
Two separate Bluetooth receivers may be paired using Home Assistant's standard
paired-bed setup. Single-address left/right addressing is unavailable.

#### Commands

<!-- generated:mattresspoint-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Box | Motor controls | Presets |
|---|---|---|
| BOX2422 | back, legs, both | flat, zero_g, tv, lounge, anti_snore |
| BOX2442 | back, legs, both, head_tilt, lumbar | flat, zero_g |

| Action | Frame |
|---|---|
| back up | `05 02 00 00 00 01 00` |
| back down | `05 02 00 00 00 02 00` |
| legs up | `05 02 00 00 00 04 00` |
| legs down | `05 02 00 00 00 08 00` |
| both up | `05 02 00 00 00 05 00` |
| both down | `05 02 00 00 00 0A 00` |
| head_tilt up | `05 02 00 00 00 10 00` |
| head_tilt down | `05 02 00 00 00 20 00` |
| lumbar up | `05 02 00 00 00 40 00` |
| lumbar down | `05 02 00 00 00 80 00` |
| STOP | `05 02 00 00 00 00 00` |
| Light toggle | `05 02 00 02 00 00 00` |
| flat | `05 02 08 00 00 00 00` |
| zero_g | `05 02 00 00 10 00 00` |
| tv | `05 02 00 00 40 00 00` |
| lounge | `05 02 00 00 20 00 00` |
| anti_snore | `05 02 00 00 80 00 00` |
| Reset saved positions | `05 02 08 00 10 00 00` |
| Massage on | `05 02 00 00 01 00 00` |
| Massage off | `05 02 02 00 00 00 00` |
| Massage timer | `05 02 00 00 02 00 00` |
| Massage head_up | `05 02 00 00 08 00 00` |
| Massage head_down | `05 02 00 80 00 00 00` |
| Massage foot_up | `05 02 00 00 04 00 00` |
| Massage foot_down | `05 02 01 00 00 00 00` |
| Massage wave_up | `05 02 10 00 00 00 00` |
| Massage wave_down | `05 02 04 00 00 00 00` |
| Massage query | `00 B0` |
| Alarm query | `00 C0` |
| Disable alarm | `07 05 00 00 00 00 00 00 00` |

| Alarm wake action | Action byte |
|---|---|
| massage | `08` |
| memory_1 | `05` |
| zero_g | `01` |
| lounge | `02` |
| tv | `03` |

| Operation | Timing |
|---|---|
| Held movement | Immediate, then every 300 ms until release |
| Release | STOP after 100 ms |
| Clock sync | On connect after 200 ms; manual sync also available; writes at (0, 500) ms |
| Set or disable alarm | Writes at (0, 300, 600) ms, then refresh |
| Alarm query | Writes at (0, 200) ms |
| Save or reset presets | Hold for 6 s, then release |
| Light toggle | One write, STOP after 300 ms |
| Massage power and timer | One write, repeat every 300 ms while held, then refresh |
| Massage level and mode steps | One write, refresh after 200 ms |
<!-- /generated -->

#### Position Feedback / Notifications

The single-record parser accepts complete `A5 0B 0E` massage and `A5 0C 0E` or
`ED 80 03` alarm reports. Short matching records are rejected. The app's special
20-byte `FE 16` chunk buffering does not establish a general fragment protocol.
Diagnostics include the reported massage time, timer bucket, mode and zone
levels. Optional sensors show the timer setting, active mode and head and foot
levels. **Refresh alarm** queries the bed for its enabled status, time, weekdays
and wake action. The **Bed alarm time** sensor shows the reported enabled alarm
in HH:MM. Newer reports take priority over last-sent intent. The scheduled time
clears when the alarm is disabled, the time fields are invalid or the link disconnects.

#### Command Timing

A held command sends an immediate frame and refreshes it every 300 ms. Flat and
Zero gravity send twice on the first isolated press. Recall holds on savable
presets end before the save threshold. Motor and preset release schedules STOP
after 100 ms. The light toggle schedules STOP after 300 ms. Cancellation settles
any submitted write and sends STOP on its original link. Each delayed STOP and
alarm retry retains its payload while a later operation is waiting to run.

#### Notes

Alarm enabled and massage active state can reflect a last-sent command until a
new report arrives. A partially delivered operation makes its intended state
unknown. Disconnect and replacement sessions invalidate those values.

#### Analysis provenance

Based on MattressPoint 1.0.3 (5). The command and notification examples are in
`tests/fixtures/mattresspoint_vectors.json` and `tests/test_mattresspoint.py`.

### Amada Smart

**Status:** Not yet tested

Select **Amada Smart app** and explicitly choose the app's **A**, **AB** or **B** target. These target names do not establish physical Left/Right sides. A single address cannot be converted to a paired HA bed. Separate physical addresses retain their own selector settings.

#### Known Models

Amada Smart receivers whose Bluetooth platform name starts with `smartbed4`,
ignoring case. This shared prefix offers an app choice rather than identifying
a receiver on its own.

#### Apps

| Analyzed | App | Package ID |
|---|---|---|
| ✅ | Amada Smart 1.0.0 (1) | `com.bestqi.amadaandroid` |

#### Features

Head/back, foot/legs and head tilt have independent movement controls, plus a
combined head-and-foot control. Flat, Zero-G, Anti, TV, Lounge and M1 recall are
available. Zero-G, Anti, TV, Lounge and M1 have explicit save controls; reset
restores the saved positions. Massage offers a toggle, head/foot intensity
steps, mode step and timer step. The under-bed light has a toggle. Mechanical
wake alarms and local clock synchronization use the shared HA actions.
There is no reported motor position, angle, brightness or exact massage-level
setting. Massage timer state is an app bucket, not a physical-unit measurement.

#### Detection / Setup

Match the target letter to the app's selected target. Setup requires that choice
and keeps it fixed until Reconfigure. It does not infer a target from the UART
service. No PIN or application authentication is required. Notifications remain
active even when position sensing is disabled.

#### Protocol and commands

All commands use the shared Okin N-frame codec; A, AB and B change only the
selector. The following table is generated from the shipped profile.

<!-- generated:amada-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | UUID |
|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Write without response | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify or indicate | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

| Selector | Value |
|---|---|
| A | `AA` |
| AB | `00` |
| B | `BB` |

| Command | AB frame | Schedule |
|---|---|---|
| head_up | `05 02 00 00 00 01 00` | held refresh |
| head_down | `05 02 00 00 00 02 00` | held refresh |
| foot_up | `05 02 00 00 00 04 00` | held refresh |
| foot_down | `05 02 00 00 00 08 00` | held refresh |
| combined_up | `05 02 00 00 00 05 00` | held refresh |
| combined_down | `05 02 00 00 00 0A 00` | held refresh |
| tilt_up | `05 02 00 00 00 10 00` | held refresh |
| tilt_down | `05 02 00 00 00 20 00` | held refresh |
| tv_pc | `05 02 00 00 40 00 00` | held refresh |
| zero_g | `05 02 00 00 10 00 00` | held refresh |
| lounge | `05 02 00 00 20 00 00` | held refresh |
| anti_snore | `05 02 00 00 80 00 00` | held refresh |
| flat | `05 02 08 00 00 00 00` | held refresh |
| memory_1 | `05 02 00 01 00 00 00` | held refresh |
| reset_memory | `05 02 08 00 10 00 00` | held refresh |
| massage_switch | `05 02 00 00 01 00 00` | 4 commands + 4 massage queries |
| timer_step | `05 02 00 00 02 00 00` | 4 commands + 4 massage queries |
| wave_mode | `05 02 10 00 00 00 00` | 4 commands + 4 massage queries |
| foot_strength_up | `05 02 00 00 04 00 00` | 4 commands + 4 massage queries |
| foot_strength_down | `05 02 01 00 00 00 00` | 4 commands + 2 massage queries |
| strength_up | `05 02 00 00 08 00 00` | 4 commands + 4 massage queries |
| strength_down | `05 02 00 80 00 00 00` | 4 commands + 4 massage queries |
| light_toggle | `05 02 00 02 00 00 00` | 4 commands + 4 massage queries |
| stop | `05 02 00 00 00 00 00` | single release |

| Operation | Encoding / value |
|---|---|
| Refresh interval | 100 ms |
| Finite HA preset press | 400 ms, then STOP |
| Save/reset gesture | 6000 ms; successful save ends refresh without STOP |
| Massage query | `00 B0` |
| Alarm query | `00 C0` |
| Explicit query | 4 copies; utility tails are listed above |
| Startup / sync clock | clock ×4, massage query ×2, alarm query ×2 |
| Clock | `07 04 (year-2000) month day weekday hour minute second`, Sunday=0 |
| Alarm | `07 05 repeat type hour minute 00 enabled selector` |
| Alarm actions | none=0, zero_g=1, lounge=2, tv=3, anti_snore=4, memory_1=5, light=7, massage=8, flat=9 |
| Name admission | case-insensitive `smartbed4*`, app choice only |
<!-- /generated -->

#### Position Feedback / Notifications

`A5 0B 0E` carries massage and light records; `A5 0C 0E` carries alarm records.
Each record has a marker and six fields, starting at offsets 3 and 10. Markers,
rather than block order, identify A and B. A missing requested marker falls back
to the other. AB prefers B only when B is active and A is inactive; otherwise it
prefers A. Massage activity and light activity select records independently.
These are selected-target reports, not separate HA side telemetry.

Massage remaining time is a big-endian raw word. Its app buckets are zero for
zero or values above 1800, then 1 through 600, 2 through 1200 and 3 through 1800.
Head and foot intensity are rounded up after division by two while the bucket
is nonzero; otherwise intensity and mode are zero. Light is true only for byte
value 1. Alarm records expose repeat, type, hour, minute and enable. Same-list
alarm repeats within half a second are ignored. Reports reset when the BLE link
ends; submitted alarm settings are separate from observed alarm state.

Unknown and incomplete lists are ignored safely. There is no fragment assembly
or application checksum. Alarm disable requires a fresh report to preserve the
bed's fields; all targets pass that check before a combined action writes.

#### Command Timing

The profile table lists refresh and batch schedules. HA serializes commands and
settles an admitted write before cancellation cleanup. STOP uses the captured
link and fixed selector, so cleanup cannot migrate to a replacement connection.
For 45 seconds after a recall, an explicit Stop sends two Back up writes 100 ms
apart and then the selector's ordinary STOP.
Normal motor holds are renewable. Preset holds stay finite below the save
threshold; confirmed save and reset controls own their full gestures. Interrupted
save/reset operations send STOP. Successful save ends refresh without claiming
firmware acknowledgement; reset releases with STOP.

The app schedules an isolated preset release at 400 ms from press. A delayed
STOP from an earlier press survives a new press and can cancel its current
stream sooner. This is not a guaranteed minimum uninterrupted hold, and HA does
not reproduce that shared stale-callback race. Clock setup uses one coherent
local timestamp. A once alarm selects the next strictly future occurrence;
equality moves it to tomorrow.

#### Notes

SDK warning reconciliation and SDK failure/cancellation/queued-STOP ordering
remain unresolved from the app alone. No lossless command queue or hardware STOP
guarantee is claimed. Hardware behavior, including head-tilt mechanics,
save/reset and alarm behavior, remains unverified.

##### Analysis provenance

Based on Amada Smart 1.0.0 (1), `com.bestqi.amadaandroid`. Command frames and
synthetic receive examples are in `tests/fixtures/amada/`, exercised through
production encoders and parsers.

### Flex Remote

**App:** Flex Remote 2.1 (19), `de.dewertokin.flex.remote`

**Status:** Not yet tested

#### Setup

Select **Flex Remote app** and choose the Bluetooth address used by
the Android app. Other profiles share the key service, so discovery cannot
choose the app for you. The integration selects K1 when the marker is present
inside the key service and K0 when it is absent. The receiver must expose the key
write and notify characteristics in that service. The integration uses the
single advertised GATT write mode for each writer and needs a notification
descriptor on each channel it subscribes to. Setup and Reconfigure check the
address and key channel before saving. Home Assistant checks that the connection
uses the selected source. When the selected ESPHome proxy caches GATT services,
Home Assistant clears its cache and checks the peer and proxy again after
reconnecting. The fresh table determines the wire format and notification channel.

#### Controls

Move the back, legs or both together. **Toggle power outlet**, **Toggle lock**
and **Toggle light** reproduce a short press of the matching app button. The
app reports button indicators. The outlet, lock and light effects and which
actuators respond to combined movement depend on the receiver. On a standalone
bed, back and legs holds can overlap. Releasing one keeps the other moving. The
Combined control sends the app's dedicated all-up or all-down key.

<!-- generated:flex-remote-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Service | Characteristic | Role |
|---|---|---|
| `62741523-52f9-8864-b1ab-3b3a8d65950b` | `62741525-52f9-8864-b1ab-3b3a8d65950b` | Held key and zero release |
| Key service | `62741625-52f9-8864-b1ab-3b3a8d65950b` | Key indicators and status |
| Key service | `00001721-0000-1000-8000-00805f9b34fb` | K1 selector by presence |
| `90311623-25fa-3346-12ef-3cfb7a2556ac` | `90311725-25fa-3346-12ef-3cfb7a2556ac` | Optional Range notification |
| CSS service | `90311625-25fa-3346-12ef-3cfb7a2556ac` | Range request `01 02` |

| Control | K0 | K1 |
|---|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Combined up | `E5 FE 16 00 00 00 55 B1` | `04 02 00 00 00 55` |
| Combined down | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Overlapping back and legs up | `E5 FE 16 00 00 00 05 01` | `04 02 00 00 00 05` |
| Outlet | `E5 FE 16 00 00 02 00 04` | `04 02 00 00 02 00` |
| Lock | `E5 FE 16 08 00 00 00 FE` | `04 02 08 00 00 00` |
| Light | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Release | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Phase | Timing |
|---|---|
| Pressed | Immediate key write and immediate first refresh, then every 90 ms |
| Released | Immediate zero and 10 timer ticks |
| Released before first refresh | Immediate zero and 11 timer ticks |
<!-- /generated -->

#### Timing

When both directions are held, releasing one sends the remaining direction's
mask. Releasing the last direction sends zero on the original connection and
finishes the timer tail. A scoped Stop waits for that cleanup even after the
hold expires. On ESPHome, a response write retains its reply listener for a
bounded wait. Stop is unconfirmed if no zero was acknowledged. An acknowledged
zero confirms Stop even if a later repeat loses its reply. An unresolved reply
still blocks further motion until a confirmed disconnect and an acknowledged
zero on a fresh connection to the same receiver.

#### Notifications

The optional CSS channel subscribes before sending its Range request. The key
channel subscribes next, followed by available Device Information reads.
CSS needs both of its roles to run. A definite rejection of the optional Range
request still allows the key subscription. An unresolved write leaves setup
unready. Range has no known scale or units. Range, key indicators and status
are available in protocol diagnostics. The receiver
does not report actuator positions through these channels.

#### Evidence

The app's signed movement layout, GATT discovery callbacks and timer define the
controls and timing. Both wire formats and the notification parsers are checked
with static fixtures.

### Aireloom Remote

**App:** [Aireloom Remote](https://play.google.com/store/apps/details?id=de.dewertokin.aireloom.remote) 2.1 (19), `de.dewertokin.aireloom.remote`

**Status:** Not yet tested

#### Setup

Choose **Aireloom Remote** and select the same Bluetooth receiver you use in
the app. Detection: none. The receiver chooses the wire format by marker
presence within the key service. Aireloom calls the two formats P1 and P2,
corresponding to K0 and K1 in the [shared command table](#flex-remote).
Home Assistant uses a response write if the characteristic supports it and
uses a write without response on a command-only characteristic.

#### Controls

Raise and lower the back, legs or both together. The under-bed light and
power outlet show the state reported by the bed. Their toggle buttons also
work before the first report arrives. The lock button sends the app's lock
key. The app's shared movement and lock indicator does not identify the
current lock state. The app has no saved positions or massage controls.

#### Timing

The two movement sections can be held together. Releasing one sends the
remaining key mask. The final release sends zero on the original link with
the idle timer tail in the [shared command table](#flex-remote).

#### Notifications

The optional Range channel subscribes and sends its request before the key
channel subscribes. Available Device Information reads follow, with the first
characteristic read twice. Light and outlet indicators are live connection
state. Range and the status byte are available in protocol diagnostics.

#### Evidence

Based on Aireloom Remote 2.1 (19).

### BicoFlex

**App:** OKIN smart remote 2.0 (202), `de.dewertokin.BicoFlexRemote`

**Status:** Not yet tested

#### Setup

Choose **BicoFlex (OKIN smart remote)**, enter the receiver's Bluetooth
address, choose the layout or item number shown in the app, and confirm
that the app controls that address. Detection requires manual selection.
Home Assistant verifies the receiver's GATT roles before creating the entry
and again when it connects. The selector in the control service picks P2
when present and P1 when absent. Each writer must offer exactly one
supported GATT write mode, and each feedback channel requires notifications.

#### Controls

Back and leg controls are available on every layout. The selected layout
determines whether Home Assistant also shows individual head and foot controls.
You can hold several sections at the same time, and letting one go leaves the
others moving.
Combined movement sends the app's **All up** or **All down** key on every
layout. **Memory 1** through **Memory 4** send the corresponding numbered
keys. **Memory save key** sends the app's separate Save key after confirmation.
**Pocket light** sends the app's pocket-light key.

<!-- generated:bicoflex-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Item or layout | App label | Individual controls |
|---|---|---|
| layout1 | Layout 1 (4M) | Back, legs, head, foot |
| layout2 | Layout 2 (2M) | Back, legs |
| 88773 | Layout 2 (2M) 88773 | Back, legs |
| 65433 | Layout 2 (2M) 65433 | Back, legs |
| 88807 | Layout 1 (4M) 88807 | Back, legs, head, foot |
| 62211 | Layout 1 (4M) 62211 | Back, legs, head, foot |
| 88810 | Layout 1 (4M) 88810 | Back, legs, head, foot |
| 63360 | Layout 1 (4M) 63360 | Back, legs, head, foot |

| Control | P1 | P2 |
|---|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Head up | `E5 FE 16 00 00 00 10 F6` | `04 02 00 00 00 10` |
| Head down | `E5 FE 16 00 00 00 20 E6` | `04 02 00 00 00 20` |
| Feet up | `E5 FE 16 00 00 00 40 C6` | `04 02 00 00 00 40` |
| Feet down | `E5 FE 16 00 00 00 80 86` | `04 02 00 00 00 80` |
| All up | `E5 FE 16 00 00 00 55 B1` | `04 02 00 00 00 55` |
| All down | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Memory 1 | `E5 FE 16 00 00 10 00 F6` | `04 02 00 00 10 00` |
| Memory 2 | `E5 FE 16 00 00 20 00 E6` | `04 02 00 00 20 00` |
| Memory 3 | `E5 FE 16 00 00 40 00 C6` | `04 02 00 00 40 00` |
| Memory 4 | `E5 FE 16 00 00 80 00 86` | `04 02 00 00 80 00` |
| Memory save key | `E5 FE 16 00 01 00 00 05` | `04 02 00 01 00 00` |
| Pocket light | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Service | Role | Characteristic |
|---|---|---|
| 62741523-52f9-8864-b1ab-3b3a8d65950b | Command | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| 62741523-52f9-8864-b1ab-3b3a8d65950b | Feedback | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| 62741523-52f9-8864-b1ab-3b3a8d65950b | P2 selector | 00001721-0000-1000-8000-00805f9b34fb |
| 90311623-25fa-3346-12ef-3cfb7a2556ac | Range query | 90311625-25fa-3346-12ef-3cfb7a2556ac |
| 90311623-25fa-3346-12ef-3cfb7a2556ac | Range feedback | 90311725-25fa-3346-12ef-3cfb7a2556ac |
| 0000180a-0000-1000-8000-00805f9b34fb | Manufacturer | 00002a29-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Model | 00002a24-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Serial | 00002a25-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Hardware | 00002a27-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Firmware | 00002a26-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Software | 00002a28-0000-1000-8000-00805f9b34fb |

| Operation | Value |
|---|---|
| Hold refresh | 90 ms |
| Release | Immediate neutral plus 11 neutral attempts |
| Auxiliary query after subscribing | `01 02` |
<!-- /generated -->

#### Timing

Home Assistant bounds each hold and sends the neutral release sequence on
the same connection. The first timer retry is due at release and the
following retries use the hold refresh interval. A tap on the memory save
or pocket-light button sends one key refresh before release.

#### Notifications

The optional Range channel subscribes and queries first. The control
notification subscription follows, then readable Device Information fields.
Diagnostics show the four memory indicators, the status byte when present
and the raw signed Range field. Range units and physical memory behavior
are unverified on hardware.

#### Services

Use the standard movement, hold, STOP and numbered preset actions. The
Save key uses `adjustable_bed.press_confirmed`. The receiver's sequence for
programming a specific memory slot still needs verification.

`adjustable_bed.rename` writes a new Bluetooth name on the open connection.
A receiver with the settings service takes 1 to 18 UTF-8 bytes there, with a
length byte and `04` in front. Otherwise the plain name characteristic takes
1 to 20 bytes as typed. A receiver with neither cannot be renamed.

#### Evidence

Based on OKIN smart remote 2.0 (202) for BicoFlex.

### RUF Betten Motor

**App:** RUF Betten Motor 1.2 (6), `de.dewertokin.ruf`

**Status:** Not yet tested

This is DewertOkin's older app. RUF | Betten Motor 2 controls a different
receiver, covered in [RUF and related apps](ruf-richmat-apps.md).

#### Setup

Choose **RUF Betten Motor (DewertOkin)**, enter the receiver's Bluetooth
address and confirm that the app controls that address. The app has one
layout, so nothing else is asked. Detection: none. Receivers often appear as
`OKIN` followed by a number, a name many other DewertOkin beds share.

If the bed does not show up, unplug it for about 15 seconds. It then accepts
new connections for 2 minutes while its blue light blinks.

Home Assistant checks the receiver's control channels before it saves the bed
and again on each connection. The selector characteristic picks the P2 format
when present and P1 when absent. Commands use Write Without Response when the
receiver offers it, as Android does by default.

#### Controls

**Back**, **Legs** and **Combined movement** match the app's three rows of
buttons. You can hold back and legs at the same time, in any direction, and
letting one go leaves the other moving. The app has no memory positions,
presets, massage or light.

<!-- generated:ruf-betten-motor-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Item or layout | App label | Individual controls |
|---|---|---|
| standard | Back and legs | Back, legs |

| Control | P1 | P2 |
|---|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| All up | `E5 FE 16 00 00 00 55 B1` | `04 02 00 00 00 55` |
| All down | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Service | Role | Characteristic |
|---|---|---|
| 62741523-52f9-8864-b1ab-3b3a8d65950b | Command | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| 62741523-52f9-8864-b1ab-3b3a8d65950b | Feedback | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| 62741523-52f9-8864-b1ab-3b3a8d65950b | P2 selector | 00001721-0000-1000-8000-00805f9b34fb |
| 90311623-25fa-3346-12ef-3cfb7a2556ac | Range query | 90311625-25fa-3346-12ef-3cfb7a2556ac |
| 90311623-25fa-3346-12ef-3cfb7a2556ac | Range feedback | 90311725-25fa-3346-12ef-3cfb7a2556ac |
| 0000180a-0000-1000-8000-00805f9b34fb | Manufacturer | 00002a29-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Model | 00002a24-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Serial | 00002a25-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Hardware | 00002a27-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Firmware | 00002a26-0000-1000-8000-00805f9b34fb |
| 0000180a-0000-1000-8000-00805f9b34fb | Software | 00002a28-0000-1000-8000-00805f9b34fb |

| Operation | Value |
|---|---|
| Hold refresh | 90 ms |
| Release | Immediate neutral plus 10 neutral attempts |
| Auxiliary query after subscribing | `01 02` |
<!-- /generated -->

#### Timing

Home Assistant repeats the held key and sends the neutral release on the same
connection. It never drops a release because earlier writes are unconfirmed,
which the app does on a slow link.

#### Notifications

The optional Range channel subscribes and queries first, then the control
channel, then the readable Device Information fields. Diagnostics show the
reported key state, the status byte when present and the signed Range value.
The app draws nothing from the key state. No position is reported.

#### Services

`adjustable_bed.rename` works as for [BicoFlex](#bicoflex): 1 to 18 UTF-8
bytes through the settings service, or 1 to 20 through the plain name
characteristic.

#### Evidence

Based on RUF Betten Motor 1.2 (6). Which motors the combined key moves on a
bed with more than two sections is unverified.

### Vispring Remote

**App:** Vispring Remote 2.1 (19), `de.dewertokin.vispring.remote`

**Status:** Not yet tested

#### Setup

Choose **Vispring Remote** for the bed's Bluetooth address. The control service
is shared with other Okin apps. Home Assistant selects the plain format when
the standard selector characteristic is present inside that service, and uses
the gateway format when it is absent.

The live receiver must expose one unambiguous writer, LED notifications with a
notification descriptor, and at least one readable Device Information field.
When CSS is present, Home Assistant subscribes to CSS, sends the Range request,
then subscribes to LED notifications and reads Device Information. The first
available information field is read twice.

#### Controls

Raise or lower the back, legs, or both together. **Press socket button**,
**Press lock button**, and **Press light button** send the corresponding remote
commands. The socket and lock buttons start disabled. The accessory effects
still need hardware confirmation.

<!-- generated:vispring-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | Gateway frame | Plain frame |
|---|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Combined up | `E5 FE 16 00 00 00 55 B1` | `04 02 00 00 00 55` |
| Combined down | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Press socket button | `E5 FE 16 00 00 02 00 04` | `04 02 00 00 02 00` |
| Press lock button | `E5 FE 16 08 00 00 00 FE` | `04 02 08 00 00 00` |
| Press light button | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Role | Service UUID | Characteristic UUID |
|---|---|---|
| Key commands | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| LED notifications | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| Plain-format selector | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |
| CSS Range request | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311625-25fa-3346-12ef-3cfb7a2556ac |
| CSS Range notifications | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311725-25fa-3346-12ef-3cfb7a2556ac |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | ffffffff-ffff-ffff-ffff-ffffffffffff |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a29-0000-1000-8000-00805f9b34fb |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a24-0000-1000-8000-00805f9b34fb |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a25-0000-1000-8000-00805f9b34fb |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a27-0000-1000-8000-00805f9b34fb |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a26-0000-1000-8000-00805f9b34fb |
| Device Information | 0000180a-0000-1000-8000-00805f9b34fb | 00002a28-0000-1000-8000-00805f9b34fb |

| Operation | Timing or payload |
|---|---|
| CSS request | `01 02` |
| Hold refresh | Immediate, then every 90 ms |
| Held release | Immediate neutral followed by 10 scheduled repeats. The first follows as soon as the initial write completes. The repeats are nominally 90 ms apart. |
<!-- /generated -->

#### Timing

Taps and timed moves are bounded. Home Assistant sends one request at a time,
paces repeats from submission, and releases the bitmap on the original link.
The Android app attempts neutral on final release and leaves its hold timer
running. The time to its first neutral repeat depends on where release falls
in the timer's cycle. Home Assistant uses the release schedule above for both
frame formats.
The all-down command is a held direction.

#### Notifications

LED updates, the optional status byte, and the unitless CSS Range value appear
in protocol diagnostics. These replies do not give motor positions.

#### Evidence

Based on Android Vispring Remote 2.1 (19).

### swissflex

**App:** swissflex 1.0 (6), `de.dewertokin.swissflex.rm4`; Grand Luxe remote smart 1.0 (6), `de.dewertokin.grandluxe.rm4`

**Status:** Not yet tested

Grand Luxe remote smart is the swissflex app under another name, with the same
layouts, controls and timing.

#### Setup

Add the receiver by Bluetooth address. Select **Swissflex / Grand Luxe** and the layout
shown in the stock app, then confirm the address and layout. Home Assistant
checks that the receiver has one instance of each characteristic below, a
writable command channel and a feedback notification channel. It uses Write
Without Response when the receiver offers it, as Android does by default.
The advertised name and Device Information do not choose a layout.

#### Controls

Use the directional controls for the sections offered by your layout.
**Combined movement** sends the app's combined mask, including bits for
sections that may lack an individual control on that layout. The physical response to those bits still needs verification.
You can hold several sections at the same time, and letting one go leaves the
others moving.

The memory buttons recall the app's stored positions. Saving one requires
confirmation in the dashboard card or `confirmed: true` with
`adjustable_bed.save_preset`.

Use **Toggle light** for the under-bed light. Enable the synchronization,
outlet or child lock button in the entity registry if your receiver has
that feature. These buttons send a short press of the corresponding
handset key. Synchronization uses the main button's neutral release.
The **Synchronization shortcut** uses the second app button's gesture.
Releasing it stops sending the key and skips the neutral burst.

<!-- generated:swissflex-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selector | Layout | Individual sections | Memory slots | Combined up | Combined down |
|---|---|---|---|---|---|
| 81 | 2 motors (_75) | Back, legs | 4 | `E5 FE 16 00 00 00 15 F1` | `E5 FE 16 00 00 00 2A DC` |
| 82 | 3 motors (_85, head) | Back, legs, head | 4 | `E5 FE 16 00 00 00 15 F1` | `E5 FE 16 00 00 00 2A DC` |
| 83 | 3 motors (_85, foot) | Back, legs, foot | 4 | `E5 FE 16 00 00 00 55 B1` | `E5 FE 16 00 00 00 AA 5C` |
| 84 | 4 motors (_95) | Back, legs, head, foot | 4 | `E5 FE 16 00 00 00 55 B1` | `E5 FE 16 00 00 00 AA 5C` |

| Control | Gateway frame |
|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` |
| Back down | `E5 FE 16 00 00 00 02 04` |
| Legs up | `E5 FE 16 00 00 00 04 02` |
| Legs down | `E5 FE 16 00 00 00 08 FE` |
| Head up | `E5 FE 16 00 00 00 10 F6` |
| Head down | `E5 FE 16 00 00 00 20 E6` |
| Foot up | `E5 FE 16 00 00 00 40 C6` |
| Foot down | `E5 FE 16 00 00 00 80 86` |
| Recall and save phase for memory 1 | `E5 FE 16 00 00 10 00 F6` |
| Recall and save phase for memory 2 | `E5 FE 16 00 00 20 00 E6` |
| Recall and save phase for memory 3 | `E5 FE 16 00 00 40 00 C6` |
| Recall and save phase for memory 4 | `E5 FE 16 00 00 80 00 86` |
| Arm memory save | `E5 FE 16 00 01 00 00 05` |
| Synchronization | `E5 FE 16 00 00 01 00 05` |
| Outlet | `E5 FE 16 00 00 02 00 04` |
| Under-bed light | `E5 FE 16 00 02 00 00 04` |
| Child lock | `E5 FE 16 08 00 00 00 FE` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` |
| Synchronization shortcut | `E5 FE 16 00 00 01 00 05` |

| Role | Characteristic |
|---|---|
| Command | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| Feedback | 62741625-52f9-8864-b1ab-3b3a8d65950b |

| Operation | Nominal timing |
|---|---|
| Hold and recall refresh | 90 ms |
| Release after submitted hold | Immediate neutral, then 11 neutral attempts, first due immediately and the rest 90 ms apart |
| Confirmed memory save | 9 arm attempts, then 5 selected slot attempts, at 90 ms intervals |
| Synchronization shortcut | Refresh every 90 ms while held |
| Startup lock check | After 1710 ms, 10 lock and 5 neutral attempts at 90 ms intervals |

| Feedback slice | App indicator | Appearance |
|---|---|---|
| `07 00 02 00 00` | Light | normal |
| `06 00 02 00 00` | Light | red |
| `07 10 00 00 00` | Sync | normal |
| `06 10 00 00 00` | Sync | red |
| `07 00 00 02 00` | Plug | normal |
| `06 00 00 02 00` | Plug | red |
| `07 04 00 00 00` | Child lock | normal |
| `06 04 00 00 00` | Child lock | red |
<!-- /generated -->

#### Timing

Home Assistant runs one hold or save at a time. It waits for any submitted
movement write, then sends the release burst on that Bluetooth connection.
A successful save ends after the slot writes.

#### Notifications

On connection, Home Assistant reads the available Device Information before
subscribing to feedback. After admission, the startup lock check sends ten
lock key frames followed by five neutral frames at 90 ms intervals.
The binary sensors **Light**, **Synchronized**, **Power outlet** and
**Child lock** show the states the receiver reports, which the app shows as a
highlighted button. They are off by default; enable them in the entity
registry. A reported child lock blocks memory saves, as in the stock app.
This profile exposes no measured position.

#### Services

`adjustable_bed.rename` writes a new Bluetooth name on the open connection,
as the app does. Leading and trailing spaces are removed, and the name may
have 1 to 30 UTF-16 code units. Most characters use one unit and
supplementary characters such as emoji use two. A receiver without a
writable name characteristic cannot be renamed.

#### Evidence

Based on Android swissflex 1.0 (6) and Grand Luxe remote smart 1.0 (6). Hardware behavior of the startup check
and synchronization shortcut is unverified.

### rummel remote

**App:** rummel remote 1.0 (1), `de.dewertokin.rummelremote`

**Status:** Not yet tested

#### Setup

Add the receiver by Bluetooth address. Select **rummel remote** and the
layout shown in the stock app, then confirm the address and layout. Home
Assistant checks the two exact characteristic roles on the live connection.
The command characteristic must offer one supported write mode.

#### Controls

Use the individual sections and memory slots listed for your layout.
**Combined movement** uses the same mask on every layout, including bits for
sections that may lack an individual control. You can hold several sections at the same time, and letting one go leaves the
others moving.
Confirm memory saves in the
dashboard card or use `confirmed: true` with `adjustable_bed.save_preset`.

Use **Toggle light** for the under-bed light. Enable the synchronization,
outlet or child lock button in the entity registry if your receiver has
that feature. A press sends the corresponding handset key and releases it.

<!-- generated:rummel-remote-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Selector | Layout | Individual sections | Memory slots | Combined up | Combined down |
|---|---|---|---|---|---|
| typ2 | 2 motors | Back, legs | 2 | `E5 FE 16 00 00 00 55 B1` | `E5 FE 16 00 00 00 AA 5C` |
| typ3 | 3 motors (foot) | Back, legs, foot | 3 | `E5 FE 16 00 00 00 55 B1` | `E5 FE 16 00 00 00 AA 5C` |
| typ4 | 4 motors | Back, legs, head, foot | 3 | `E5 FE 16 00 00 00 55 B1` | `E5 FE 16 00 00 00 AA 5C` |

| Control | Gateway frame |
|---|---|
| Head up | `E5 FE 16 00 00 00 10 F6` |
| Head down | `E5 FE 16 00 00 00 20 E6` |
| Back up | `E5 FE 16 00 00 00 01 05` |
| Back down | `E5 FE 16 00 00 00 02 04` |
| Legs up | `E5 FE 16 00 00 00 04 02` |
| Legs down | `E5 FE 16 00 00 00 08 FE` |
| Foot up | `E5 FE 16 00 00 00 40 C6` |
| Foot down | `E5 FE 16 00 00 00 80 86` |
| Recall and save phase for memory 1 | `E5 FE 16 00 00 10 00 F6` |
| Recall and save phase for memory 2 | `E5 FE 16 00 00 20 00 E6` |
| Recall and save phase for memory 3 | `E5 FE 16 00 00 40 00 C6` |
| Arm memory save | `E5 FE 16 00 01 00 00 05` |
| Synchronization | `E5 FE 16 00 00 01 00 05` |
| Outlet | `E5 FE 16 00 00 02 00 04` |
| Under-bed light | `E5 FE 16 00 02 00 00 04` |
| Child lock | `E5 FE 16 08 00 00 00 FE` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` |

| Role | Characteristic |
|---|---|
| Command | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| Feedback | 62741625-52f9-8864-b1ab-3b3a8d65950b |

| Operation | Nominal timing |
|---|---|
| Hold and recall refresh | 90 ms |
| Release after submitted hold | Immediate neutral, then 11 neutral attempts, first due immediately and the rest 90 ms apart |
| Confirmed memory save | 9 arm attempts, then 5 selected slot attempts, at 90 ms intervals |

| Feedback slice | App indicator | Appearance |
|---|---|---|
| `07 00 02 00 00` | Light | normal |
| `06 00 02 00 00` | Light | red |
| `07 10 00 00 00` | Sync | normal |
| `06 10 00 00 00` | Sync | red |
| `07 00 00 02 00` | Plug | normal |
| `06 00 00 02 00` | Plug | red |
| `07 04 00 00 00` | Lock | normal |
| `06 04 00 00 00` | Lock | red |
<!-- /generated -->

#### Timing

Holds refresh during movement or recall. Their release burst stays on the
original Bluetooth connection, and successful saves end after the slot
writes. The app sends no automatic command frame at startup.

#### Notifications

Home Assistant reads available Device Information before subscribing. Feedback
identifies the app's icon variants and appears in diagnostics. This profile
exposes no measured position.

#### Services

`adjustable_bed.rename` writes a new Bluetooth name on the open connection,
as the app does. Leading and trailing spaces are removed, and the name may
have 1 to 30 UTF-16 code units. Most characters use one unit and
supplementary characters such as emoji use two. A receiver without a
writable name characteristic cannot be renamed.

#### Evidence

Based on Android rummel remote 1.0 (1). The receiver's physical movement,
memory behavior and accessory effects still need validation.

### Hästens remote

**App:** Hästens remote 2.0 (200), `de.okin.hastens.remote`

**Status:** Not yet tested

#### Setup

Choose **Hästens remote** manually. Select the exact **HE150** or **RF eco BT**
layout and confirm that the original app already moves the intended head and foot
sections, separately and together, on the selected Bluetooth address.

Setup and Reconfigure connect for a read-only check. Each runtime connection
repeats it before enabling controls. The live address, exact Device Information
model, writable movement characteristic and notification-capable feedback
characteristic must agree with the selection. The revision marker selects framing
only when it is in the control service. Home Assistant uses an acknowledged write
when the movement characteristic offers it, and otherwise uses the supported
unacknowledged write mode. The shared Okin service can be present on many beds
and never selects this profile automatically.

#### Controls

Both layouts expose head, foot and combined up/down and Stop. The combined
down control is a bounded hold. The `timed_move` action accepts `back`, `legs`
or `combined` as its motor.

HE150 also exposes four memory recall buttons and a **Save position** button
that asks for confirmation. Save position sends the same key as SAVE in the app.
Four binary sensors report the receiver's selected-memory indicators while
connected. RF eco BT exposes the movement controls.

<!-- generated:hastens-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Control | P1, marker absent | P2, marker present |
|---|---|---|
| Head up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Head down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Foot up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Foot down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Head and foot up | `E5 FE 16 00 00 00 05 01` | `04 02 00 00 00 05` |
| Head and foot down | `E5 FE 16 00 00 00 0A FC` | `04 02 00 00 00 0A` |
| Recall memory 1 (HE150) | `E5 FE 16 00 00 10 00 F6` | `04 02 00 00 10 00` |
| Recall memory 2 (HE150) | `E5 FE 16 00 00 20 00 E6` | `04 02 00 00 20 00` |
| Recall memory 3 (HE150) | `E5 FE 16 00 00 40 00 C6` | `04 02 00 00 40 00` |
| Recall memory 4 (HE150) | `E5 FE 16 00 00 80 00 86` | `04 02 00 00 80 00` |
| Save position (HE150) | `E5 FE 16 00 01 00 00 05` | `04 02 00 01 00 00` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Role | Service | Characteristic |
|---|---|---|
| Movement | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| Feedback | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| P2 marker | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |
| Exact model read | 0000180a-0000-1000-8000-00805f9b34fb | 00002a24-0000-1000-8000-00805f9b34fb |

| Operation | Timing |
|---|---|
| Held refresh | 90 ms nominal |
| Maximum hold | 30 seconds |
| Release | Immediate neutral, then 10 neutral ticks at 90 ms |
<!-- /generated -->

#### Timing

Motion refreshes while the control is held and ends at its deadline, lease
expiry, Stop or release. Two independently held sections moving in the same
direction share one mask. Releasing one of those sections immediately removes
its bits while refreshing the remaining section. The final release sends the
neutral sequence on the originating connection before another command can write.
A lost connection ends the hold and none of its writes are replayed after reconnect.
For 45 seconds after an HE150 recall, a pressed Stop sends two Head up writes
90 ms apart before that receiver's full neutral sequence.

#### Services

The shared [`rename`](../SERVICES.md#rename) action changes the receiver's
Bluetooth name as the app's settings page does, on a separate connection while
the command link is released, for one receiver at a time. A receiver with the
CSS settings service gets record `04` with the UTF-8 byte count and up to 18
bytes. Otherwise the name characteristic gets the plain UTF-8 name, up to 20 bytes.

#### Evidence

Based on the Android app Hästens remote 2.0 (200). The hold and release timings
describe app writes. Physical stop latency and BLE behavior during link loss
remain unverified, along with the receiver's handling of the SAVE key.

### DEWERT smart remote

**App:** DEWERT smart remote 2.1 (14), `de.dewertokin.dewert`

**Status:** Not yet tested

#### Setup

Choose **DEWERT smart remote** under **Set up by app or remote**. Select the
same layout you use in the Android app and enter the Bluetooth address of the
receiver it already controls. Close the Android app before the connection check.
Use **Reconfigure** to change an existing layout or independently show and hide
the lamp and under-bed light keys.

Home Assistant checks the confirmed address and the write and notification roles
on a fresh GATT table at setup and on every connection. The marker selects
framing only within the control service. Home Assistant prefers the acknowledged
write mode when available and otherwise uses the characteristic's unacknowledged
write mode.

#### Controls

The selected layout exposes its directional rows. The app's Reset row appears as
**Combined movement**, and the Chair row appears as **Chair position**. Both
offer up, down and Stop. **Toggle lamp** and **Toggle under-bed light** send
the two app keys. The `timed_move` motor names are `back`, `legs`, `combined`,
`bed_height` and `chair`, subject to the selected layout.

<!-- generated:dewert-smart-remote-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| App layout | Directional controls |
|---|---|
| bed 4mot 10 buttons | Head, Foot, Combined, Lift, Chair position |
| bed 4mot 8 buttons | Head, Foot, Combined, Lift |
| bed 2-3mot 4 buttons | Head, Lift |
| bed 2mot 6 buttons | Head, Foot, Combined |
| bed 1mot 2 buttons | Head |

| Control | P1A, marker absent | P1B, marker present |
|---|---|---|
| Head up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Head down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Foot up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Foot down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Combined up | `E5 FE 16 00 00 01 00 05` | `04 02 00 00 01 00` |
| Combined down | `E5 FE 16 00 00 02 00 04` | `04 02 00 00 02 00` |
| Lift up | `E5 FE 16 00 00 00 10 F6` | `04 02 00 00 00 10` |
| Lift down | `E5 FE 16 00 00 00 20 E6` | `04 02 00 00 00 20` |
| Chair position up | `E5 FE 16 00 00 00 40 C6` | `04 02 00 00 00 40` |
| Chair position down | `E5 FE 16 00 00 00 80 86` | `04 02 00 00 00 80` |
| Toggle lamp | `E5 FE 16 00 00 00 0C FA` | `04 02 00 00 00 0C` |
| Toggle under-bed light | `E5 FE 16 00 00 00 03 03` | `04 02 00 00 00 03` |
| Release / STOP | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Role | Service | Characteristic |
|---|---|---|
| Movement, release and P1B feedback request | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| Control feedback | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| P1B marker | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |
| Optional Range request | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311625-25fa-3346-12ef-3cfb7a2556ac |
| Optional Range feedback | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311725-25fa-3346-12ef-3cfb7a2556ac |

| Query | Payload | Timing |
|---|---|---|
| P1B control feedback | `00 04` | On connect, then after 2 idle seconds |
| Optional Range | `01 02` | After the Range notification subscription |
<!-- /generated -->

#### Timing

On a standalone bed, overlapping holds on different movement controls send
one aggregate key mask. Releasing one control removes its bits while the
remaining control keeps moving. A tap holds the requested direction for up
to 270 ms. A hold refreshes every 90 ms and ends on release, Stop or the
30-second limit. The first refresh can follow the initial frame immediately.
Release sends an immediate neutral frame and ten more at 90 ms intervals. An
early release before the first refresh sends eleven more. The entire release
stays on the connection that started the movement. A transient write error
leaves the remaining release attempts in place. If a timed-out response could
be confused with a later one, release and Stop frames still go out on that
connection. They count as confirmed once more of them were answered than frames
were left unanswered before. The next movement gets a fresh connection first.

#### Notifications

The P1B format requests feedback after subscribing and reading available
Device Information. A nonempty control notification postpones the next query
by two seconds. An already submitted poll settles before a finite move's
movement window begins. Polling waits while motion or release owns the link.
App indicator bits, status and the optional Range reply appear in diagnostics.
Only the manufacturer and model populate Home Assistant's device information.

#### Services

The shared [`rename`](../SERVICES.md#rename) action changes the receiver's
Bluetooth name as the app's settings page does, on a separate connection while
the command link is released, for one receiver at a time. A receiver with the
CSS settings service gets record `04` with the UTF-8 byte count and up to 18
bytes. Otherwise the name characteristic gets the plain UTF-8 name, up to 20 bytes.

#### Evidence

The Android app establishes the GATT routes, layouts, command frames and
release schedule. Actual ATT write mode, physical effects, stopping after a
link loss and feedback meaning remain open for receiver validation.

### HILDING ANDERS

**App:** HILDING ANDERS 1.0 (1), `de.dewertokin.hildinganders`

**Status:** Not yet tested

#### Setup

Choose **HILDING ANDERS app** under **Set up by app or remote**. Select the
Bluetooth device or enter its address. Confirm that the original app moves
the bed at that address, then enter the same address and close the phone app.
Use **Reconfigure** to switch an existing entry to this app.

Setup and every new connection check the receiver's Bluetooth service table
for a unique instance of the control characteristic listed below. It must
offer exactly one of write with response and write without response.
For a receiver that offers write with response, choose a direct Bluetooth
adapter using BlueZ. The ESPHome proxy and Home Assistant's HCI management
backend can use this route with a receiver that offers write without response.

#### Controls

Raise or lower the head and foot with **Back** and **Legs**. **Lower head and
foot** sends one held command for both sections. Tap for a one-second movement
or hold in the Adjustable Bed card. Automations can use `hold_control` with
`back_up`, `back_down`, `legs_up`, `legs_down` or `combined_down`.
`timed_move` takes `back` or `legs`. Stop ends active Home Assistant movement.
The supported controls are limited to movement and release.

<!-- generated:hilding-anders-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Characteristic |
|---|---|
| Movement and release | 62741525-52f9-8864-b1ab-3b3a8d65950b |

| Control | Gateway frame |
|---|---|
| Head up | `E5 FE 16 00 00 00 01 05` |
| Head down | `E5 FE 16 00 00 00 02 04` |
| Foot up | `E5 FE 16 00 00 00 04 02` |
| Foot down | `E5 FE 16 00 00 00 08 FE` |
| Lower head and foot | `E5 FE 16 00 00 00 0A FC` |
| Release | `E5 FE 16 00 00 00 00 06` |

| Operation | Timing |
|---|---|
| Held refresh | 90 ms nominal |
| Release | Immediate neutral, then up to 10 neutral writes at 90 ms |
<!-- /generated -->

#### Timing

Held commands refresh at the interval above when the link keeps up. The
release sends neutral immediately on the same connection, then repeats at
the app's cadence. Home Assistant coalesces the immediate write and the app's first
zero-delay timer callback. A slow link can shorten the release tail. Movement
and release end with the original connection.

#### Services

The shared [`rename`](../SERVICES.md#rename) action writes the new name's UTF-8
bytes to `92111422-72ab-4564-62ef-2a881286a6b0`, as the app's settings page
does. Leading and trailing spaces are removed and the app allows 1 to 30 UTF-16
units: most characters use one unit and some emoji, such as 😀, use two. Home
Assistant connects separately for one receiver at a time, writes the name and
disconnects. Unlike the shared settings page, the name is written even when the
receiver already advertises it.

#### Evidence

The signed Android app provides the movement and release bytes. Receiver
compatibility, on-air write timing and physical movement and stopping,
especially after link loss, remain hardware unverified.

### RÖWA Fernbedienung

**App:** [RÖWA Fernbedienung](https://play.google.com/store/apps/details?id=de.dewertokin.roewaremote) 1.1.0, `de.dewertokin.roewaremote`

**Status:** Not yet tested

#### Setup

Choose **RÖWA Fernbedienung**, then the remote with two, three or four motors.
The selected layout stays fixed until Reconfigure changes it. Firmware and model
strings do not choose a layout. The shared Okin movement and name services can
suggest this app as an optional choice; Device Information alone cannot identify
a bed. No RÖWA-specific name prefix is required.

The connection must expose the movement write, readable and subscribable feedback,
and readable model and firmware characteristics in the table. The roles are found
by characteristic UUID and properties across services. Home Assistant reads
firmware and model, requires both to be nonempty, subscribes to feedback, then
initializes the link before admitting controls. This repeats after reconnect.
Bluetooth proxy and adapter selection use the normal integration settings.
The read-only setup probe checks the same roles and nonempty UTF-8 identity.
A live mismatch blocks Finish and Reconfigure. The probe never subscribes or
initializes the bed; those steps belong to activation.

#### Controls

| Feature | Supported |
|---|---|
| Motor control | Back and legs; feet on three-motor remotes; head on four-motor remotes |
| All down | Held Flat control; this is movement, not factory reset |
| Memory | Four numbered recalls, Enable memory storage, and Save preset actions |
| Under-bed light | Native light with on/off and toggle, using reported state |
| Position feedback | No angles, percentages or position sliders |
| Massage / alarms / clock | No |
| Native paired sides | No |

<!-- generated:roewa-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Stored variant | Motors | Memory slots |
|---|---|---|---|
| Two motors: back and legs | `remote2Drive` | back, legs | 4 |
| Three motors: back, legs and feet | `remote3Drive` | back, legs, feet | 4 |
| Four motors: head, back, legs and feet | `remote4Drive` | head, back, legs, feet | 4 |

| Action | Frame | Layouts |
|---|---|---|
| Flat | `04 02 00 00 00 AA` | remote2Drive, remote3Drive, remote4Drive |
| Light toggle | `04 02 00 02 00 00` | remote2Drive, remote3Drive, remote4Drive |
| Memory store | `04 02 00 01 00 00` | remote2Drive, remote3Drive, remote4Drive |
| Memory 1 | `04 02 00 00 10 00` | remote2Drive, remote3Drive, remote4Drive |
| Memory 2 | `04 02 00 00 20 00` | remote2Drive, remote3Drive, remote4Drive |
| Memory 3 | `04 02 00 00 40 00` | remote2Drive, remote3Drive, remote4Drive |
| Memory 4 | `04 02 00 00 80 00` | remote2Drive, remote3Drive, remote4Drive |
| Head up | `04 02 00 00 00 01` | remote4Drive |
| Head down | `04 02 00 00 00 02` | remote4Drive |
| Back up | `04 02 00 00 00 04` | remote2Drive, remote3Drive, remote4Drive |
| Back down | `04 02 00 00 00 08` | remote2Drive, remote3Drive, remote4Drive |
| Legs up | `04 02 00 00 00 10` | remote2Drive, remote3Drive, remote4Drive |
| Legs down | `04 02 00 00 00 20` | remote2Drive, remote3Drive, remote4Drive |
| Feet up | `04 02 00 00 00 40` | remote3Drive, remote4Drive |
| Feet down | `04 02 00 00 00 80` | remote3Drive, remote4Drive |

| Role | Characteristic | Mode |
|---|---|---|
| Movement / controls | `62741525-52f9-8864-b1ab-3b3a8d65950b` | Write with response |
| Feedback | `62741625-52f9-8864-b1ab-3b3a8d65950b` | Read property; notify or indicate |
| Firmware | `00002a26-0000-1000-8000-00805f9b34fb` | UTF-8 read, required nonempty |
| Model | `00002a24-0000-1000-8000-00805f9b34fb` | UTF-8 read, required nonempty |
| Bluetooth name | `90311625-25fa-3346-12ef-3cfb7a2556ac` | Write with response |

| Operation | Value |
|---|---|
| Scan service alternatives | `62741523-52f9-8864-b1ab-3b3a8d65950b`, `90311623-25fa-3346-12ef-3cfb7a2556ac`, `0000180a-0000-1000-8000-00805f9b34fb` |
| Reconnect startup | `01 04`, once after subscription |
| Connection timeout | 10 seconds |
| Held refresh | Await write completion, then 80 ms |
| One-shot latch | 250 ms; HA also awaits delivery |
| Release / explicit Stop | End refresh; no packet |
| Rename example: AB | `02 04 41 42` |
| Light feedback mask | `0x00020000` |
| Memory-store feedback mask | `0x00010000` |
<!-- /generated -->

#### Timing

The generated table gives the app cadence. A tap runs a bounded refresh using
**Movement per tap**; a card hold continues until release or its bounded lease
expires. Each iteration awaits its write before waiting for the next refresh.
Release, Stop, cancellation, disconnect, reload and layout changes end that
refresh. There is no trailing STOP frame. Home Assistant keeps one captured
Bluetooth target throughout an action and never redirects a late write to a
replacement connection.

The light accepts on/off requests only after a feedback report establishes its
state; it toggles only when needed. Without a report yet, on/off waits up to two
seconds for one, then gives a clear error. A dispatched
toggle invalidates the old sample until the next report. Notifications received
during an acknowledged write remain authoritative; no commanded value replaces them.
The light toggle and memory-store action send once. Home Assistant awaits the
write and keeps the one-shot latch serialized. It does not use the app's
unawaited delivery or unbounded reconnect loop.

#### Notifications

A feedback message needs at least ten bytes and marker `0B` in byte 1. The
big-endian state word in bytes 2–5 is ANDed with the validity word in bytes 6–9;
the masks in the table give light and memory-store booleans. An invalid bit is
false. Byte 0 and trailing bytes do not affect these two values. Old-session
callbacks are ignored, and feedback becomes unknown when its connection ends.

**Memory storage active** describes the receiver's mode. It never reports a
motor position, identifies the active slot, or confirms a successful save.
Slot recall always sends the same slot frame, including while storage is active.

#### Services

- `goto_preset`: recall slots 1–4, optionally with a bounded duration.
- `save_preset`: send Enable memory storage, wait for its latch, then send the
  ordinary numbered-slot press. Receiver save completion and persistence still
  need hardware testing. The separate Enable memory storage button allows the
  same two-step interaction as the app.
- `hold_control`: selected motor directions, Flat and slots 1–4. Light and store
  actions cannot be held.
- `rename`: change the receiver's Bluetooth name using UTF-8 text. The prefix
  counts UTF-16 code units modulo 256. Home Assistant rejects empty names and
  names exceeding the current negotiated ATT payload (at most 512 bytes,
  including the two-byte prefix). The name characteristic is needed only for
  rename; a missing name control does not block movement setup. A multi-bed rename
  validates every target's live name characteristic and payload limit before
  changing any name.

There is no app credential or bond command. Any receiver/OS security requirement,
notification reliability and stop-on-silence timeout need testing with the bed.

#### Evidence

Based on RÖWA Fernbedienung 1.1.0.

### Legacy Okin remotes family

**Status:** Not yet tested

#### Setup

Select the exact stock app and layout in setup. Confirm that the app moves
your bed at the Bluetooth address shown in Home Assistant. Setup verifies the
selected receiver's Bluetooth services through a local BlueZ adapter or an
active ESPHome proxy. Detection requires explicit app selection.

Each connection checks for a unique command and notification characteristic
inside the Key/LED service. The marker selects R1 when it appears inside that
service and R0 otherwise. Home Assistant uses acknowledged writes when the
characteristic advertises them and writes without response when that is its
only supported form.

#### Controls

The selected layout supplies individual up and down controls, **Lower all
sections**, memory recall, **Toggle light** and Stop. Both apps use the same
two encoders with their own direction assignments. The controls report no
position.

#### Timing

A tap sends a single key frame. A hold refreshes one active key at a
time and uses the normal Home Assistant lease ceiling. When a hold ends, the
controller attempts one neutral burst on the connection that received the
movement. Stop ends the active hold and waits for this release. A submitted
write keeps the Bluetooth lane until the transport replies or the one-second
watchdog expires. An uncertain write retires the link. On ESPHome, the proxy
must also confirm disconnection before a new command can use the receiver. Stop reports an unresolved movement even after disconnect. A later movement
with a completed neutral burst clears that outcome.

#### Notifications

The most recent LED notification and its decoded indicator flags are available
in protocol diagnostics for the current connection.

#### Services

- `hold_control` runs a bounded hold for a direction, all-down or memory recall.

### Froli remote

**App:** Froli remote 1.0 (10), `de.dewertokin.froliremote`

**Status:** Not yet tested

Uses the [Legacy Okin remotes family](#legacy-okin-remotes-family) transport.

#### Setup

Choose **Froli remote app** and confirm the four-axis app layout.
For the Vibradorm app, choose [Froli Control](vibradorm.md#froli-control).

#### Controls

Froli offers three memory positions. Memory 3 uses the movement page's key,
which matches the confirmed-save sequence. To save a position, confirm in
the dashboard card or pass `confirmed: true` to `adjustable_bed.save_preset`.
A confirmed save sends nine arm frames followed by five slot frames. The
controller blocks saving when the receiver reports the child lock indicator
as active.

Enable **Alternate memory 3** in the entity registry to send the auxiliary
page's key. Enable the synchronization, outlet, child lock or massage buttons in the
entity registry if your receiver has those features. They send a short
press of the corresponding handset key.

<!-- generated:froli-remote-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Motors |
|---|---|
| Four motor pairs (back, legs, head and feet) | back, legs, head, feet |

| Control | Layouts | R0 | R1 |
|---|---|---|---|
| Back up | four_axes | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | four_axes | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | four_axes | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | four_axes | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Head up | four_axes | `E5 FE 16 00 00 00 10 F6` | `04 02 00 00 00 10` |
| Head down | four_axes | `E5 FE 16 00 00 00 20 E6` | `04 02 00 00 00 20` |
| Feet up | four_axes | `E5 FE 16 00 00 00 40 C6` | `04 02 00 00 00 40` |
| Feet down | four_axes | `E5 FE 16 00 00 00 80 86` | `04 02 00 00 00 80` |
| Lower all sections | four_axes | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Memory 1 | four_axes | `E5 FE 16 00 00 10 00 F6` | `04 02 00 00 10 00` |
| Memory 2 | four_axes | `E5 FE 16 00 00 20 00 E6` | `04 02 00 00 20 00` |
| Memory 3 | four_axes | `E5 FE 16 00 00 40 00 C6` | `04 02 00 00 40 00` |
| Under-bed light | four_axes | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Alternate memory 3 | four_axes | `E5 FE 16 00 00 30 00 D6` | `04 02 00 00 30 00` |
| Synchronization | four_axes | `E5 FE 16 00 00 01 00 05` | `04 02 00 00 01 00` |
| Outlet | four_axes | `E5 FE 16 00 00 02 00 04` | `04 02 00 00 02 00` |
| Child lock | four_axes | `E5 FE 16 08 00 00 00 FE` | `04 02 08 00 00 00` |
| Massage mode 1 | four_axes | `E5 FE 16 20 00 00 00 E6` | `04 02 20 00 00 00` |
| Massage mode 2 | four_axes | `E5 FE 16 40 00 00 00 C6` | `04 02 40 00 00 00` |
| Massage mode 3 | four_axes | `E5 FE 16 80 00 00 00 86` | `04 02 80 00 00 00` |
| Stop massage | four_axes | `E5 FE 16 00 00 04 00 02` | `04 02 00 00 04 00` |
| Head massage | four_axes | `E5 FE 16 00 08 00 00 FE` | `04 02 00 08 00 00` |
| Foot massage | four_axes | `E5 FE 16 00 10 00 00 F6` | `04 02 00 10 00 00` |
| Neutral | four_axes | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |
| Arm memory save | four_axes | `E5 FE 16 00 01 00 00 05` | `04 02 00 01 00 00` |

| Role | Service | Characteristic |
|---|---|---|
| Direction and neutral | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| LED notifications | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| R1 marker | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |

| Operation | Timing |
|---|---|
| Key refresh | 90 ms |
| Maximum hold | 30 seconds |
| Neutral burst | Immediate zero, then 10 at 90 ms (11 before the first held refresh) |
| Confirmed memory save | 9 arm writes, then 5 slot writes, at 90 ms intervals |
<!-- /generated -->

#### Evidence

Based on Froli remote 1.0 (10). The meaning of the auxiliary page's alternate
Memory 3 key and the receiver effects of sync, outlet, child lock and massage
still need hardware verification.

### Legacy RÖWA remote

**App:** RÖWA remote 1.0 (4), `de.dewertokin.rowa.de.dewertokin.rowa.remote`

**Status:** Not yet tested

Uses the [Legacy Okin remotes family](#legacy-okin-remotes-family) transport.

#### Setup

Choose **RÖWA remote app** and the HS2, HS3 or HS4 layout that the
stock app uses. For the newer app, choose [RÖWA Fernbedienung](#röwa-fernbedienung).
When the receiver provides the AUX service, Home Assistant requires its exact
write and notify roles. It subscribes to AUX and sends the startup frame on
that characteristic before subscribing to LED notifications.

#### Controls

Legacy RÖWA offers four memory recall keys. Enable **Memory store** in the
entity registry to send the handset's independent Store key. How the receiver
combines Store with a memory key remains unverified. **Lower all
sections** uses all four down bits even in the two- and three-section layouts.

<!-- generated:roewa-legacy-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Layout | Motors |
|---|---|
| HS2 (back and legs) | back, legs |
| HS3 (back, legs and feet) | back, legs, feet |
| HS4 (head, back, legs and feet) | head, back, legs, feet |

| Control | Layouts | R0 | R1 |
|---|---|---|---|
| Head up | hs4 | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Head down | hs4 | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Back up | hs2, hs3, hs4 | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Back down | hs2, hs3, hs4 | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Legs up | hs2, hs3, hs4 | `E5 FE 16 00 00 00 10 F6` | `04 02 00 00 00 10` |
| Legs down | hs2, hs3, hs4 | `E5 FE 16 00 00 00 20 E6` | `04 02 00 00 00 20` |
| Feet up | hs3, hs4 | `E5 FE 16 00 00 00 40 C6` | `04 02 00 00 00 40` |
| Feet down | hs3, hs4 | `E5 FE 16 00 00 00 80 86` | `04 02 00 00 00 80` |
| Lower all sections | hs2, hs3, hs4 | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Memory 1 | hs2, hs3, hs4 | `E5 FE 16 00 00 10 00 F6` | `04 02 00 00 10 00` |
| Memory 2 | hs2, hs3, hs4 | `E5 FE 16 00 00 20 00 E6` | `04 02 00 00 20 00` |
| Memory 3 | hs2, hs3, hs4 | `E5 FE 16 00 00 40 00 C6` | `04 02 00 00 40 00` |
| Memory 4 | hs2, hs3, hs4 | `E5 FE 16 00 00 80 00 86` | `04 02 00 00 80 00` |
| Under-bed light | hs2, hs3, hs4 | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Memory store | hs2, hs3, hs4 | `E5 FE 16 00 01 00 00 05` | `04 02 00 01 00 00` |
| Neutral | hs2, hs3, hs4 | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Role | Service | Characteristic |
|---|---|---|
| Direction and neutral | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| LED notifications | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| R1 marker | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |
| AUX notifications | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311725-25fa-3346-12ef-3cfb7a2556ac |
| AUX startup `01 02` | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311625-25fa-3346-12ef-3cfb7a2556ac |

| Operation | Timing |
|---|---|
| Key refresh | 90 ms |
| Maximum hold | 30 seconds |
| Neutral burst | Immediate zero, then 10 at 90 ms (11 before the first held refresh) |
<!-- /generated -->

#### Notifications

Protocol diagnostics show the most recent AUX notification and the signed
Range value reported by the receiver. Its physical meaning and unit are
unknown.

#### Evidence

Based on RÖWA remote 1.0 (4).

### OKIN smart remote 2.1

**App:** OKIN smart remote 2.1 (23), `de.dewertokin.okinremote.bts`

**Status:** Not yet tested

#### Setup

Choose **OKIN smart remote app (DewertOkin)**, confirm the receiver address in
the app, and select its exact handset item. The picker includes the six named
layouts and the numbered handsets. The shared Okin advertisement can offer this
app as an option. The connected receiver must expose the control and LED roles
below. The marker selects the command format on each connection. The handset
item selects which controls appear. For ESPHome proxies with remote GATT
caching, Home Assistant verifies the receiver before clearing its cache and
reconnects through the same proxy to read the fresh roles.

#### Controls

Bedding layouts can expose back, legs, head and feet, plus flat, combined
movement, memory and accessories. Seating labels the two auxiliary axes neck
and seat lift. The app's **Save memory** key is a separate confirmation-gated
button. It does not accept a slot number. The light is a toggle, and the
massage, synchronization, outlet and lock buttons send the corresponding
handset keys.

<!-- generated:okin-smart-remote-controls -->
<!-- Generated by scripts/generate_codec_docs.py from the codec and profile data. Edit those, not this block. -->

| Role | Service | Characteristic |
|---|---|---|
| Key write | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741525-52f9-8864-b1ab-3b3a8d65950b |
| LED notifications | 62741523-52f9-8864-b1ab-3b3a8d65950b | 62741625-52f9-8864-b1ab-3b3a8d65950b |
| Compact format marker | 62741523-52f9-8864-b1ab-3b3a8d65950b | 00001721-0000-1000-8000-00805f9b34fb |
| CSS notifications | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311725-25fa-3346-12ef-3cfb7a2556ac |
| CSS startup `01 02` and CSS rename | 90311623-25fa-3346-12ef-3cfb7a2556ac | 90311625-25fa-3346-12ef-3cfb7a2556ac |
| Plain-name write | 92111420-72ab-4564-62ef-2a881286a6b0 | 92111422-72ab-4564-62ef-2a881286a6b0 |

| Control | Legacy | Compact |
|---|---|---|
| Back up | `E5 FE 16 00 00 00 01 05` | `04 02 00 00 00 01` |
| Back down | `E5 FE 16 00 00 00 02 04` | `04 02 00 00 00 02` |
| Legs up | `E5 FE 16 00 00 00 04 02` | `04 02 00 00 00 04` |
| Legs down | `E5 FE 16 00 00 00 08 FE` | `04 02 00 00 00 08` |
| Head up | `E5 FE 16 00 00 00 10 F6` | `04 02 00 00 00 10` |
| Head down | `E5 FE 16 00 00 00 20 E6` | `04 02 00 00 00 20` |
| Feet up | `E5 FE 16 00 00 00 40 C6` | `04 02 00 00 00 40` |
| Feet down | `E5 FE 16 00 00 00 80 86` | `04 02 00 00 00 80` |
| Combined up | `E5 FE 16 00 00 00 55 B1` | `04 02 00 00 00 55` |
| Combined down | `E5 FE 16 00 00 00 AA 5C` | `04 02 00 00 00 AA` |
| Flat | `E5 FE 16 10 00 00 00 F6` | `04 02 10 00 00 00` |
| Memory 1 | `E5 FE 16 00 00 10 00 F6` | `04 02 00 00 10 00` |
| Memory 2 | `E5 FE 16 00 00 20 00 E6` | `04 02 00 00 20 00` |
| Memory 3 | `E5 FE 16 00 00 40 00 C6` | `04 02 00 00 40 00` |
| Save memory | `E5 FE 16 00 01 00 00 05` | `04 02 00 01 00 00` |
| Massage mode 1 | `E5 FE 16 20 00 00 00 E6` | `04 02 20 00 00 00` |
| Massage mode 2 | `E5 FE 16 40 00 00 00 C6` | `04 02 40 00 00 00` |
| Massage mode 3 | `E5 FE 16 80 00 00 00 86` | `04 02 80 00 00 00` |
| Massage off | `E5 FE 16 00 00 04 00 02` | `04 02 00 00 04 00` |
| Massage head up | `E5 FE 16 00 00 08 00 FE` | `04 02 00 00 08 00` |
| Massage head down | `E5 FE 16 00 80 00 00 86` | `04 02 00 80 00 00` |
| Massage foot up | `E5 FE 16 00 40 00 00 C6` | `04 02 00 40 00 00` |
| Massage foot down | `E5 FE 16 01 00 00 00 05` | `04 02 01 00 00 00` |
| Massage toggle | `E5 FE 16 00 20 00 00 E6` | `04 02 00 20 00 00` |
| Massage wave | `E5 FE 16 04 00 00 00 02` | `04 02 04 00 00 00` |
| Light | `E5 FE 16 00 02 00 00 04` | `04 02 00 02 00 00` |
| Sync | `E5 FE 16 00 00 01 00 05` | `04 02 00 00 01 00` |
| Outlet | `E5 FE 16 00 00 02 00 04` | `04 02 00 00 02 00` |
| Lock | `E5 FE 16 08 00 00 00 FE` | `04 02 08 00 00 00` |
| Neutral | `E5 FE 16 00 00 00 00 06` | `04 02 00 00 00 00` |

| Handset items | Motors | Other controls |
|---|---|---|
| bedding-all, 84173 | back, legs, head, feet | combined movement, flat, save key, massage, light, sync, outlet, lock, 3 memory slots |
| bedding-2 | back, legs | combined movement, flat, light, outlet, lock |
| seating-1 | back |  |
| seating-2, 84562, 84563 | back, legs | combined movement |
| seating-3, 84564 | back, legs, neck | combined movement |
| seating-4 | back, legs, neck, rise | combined movement |
| 62211, 63365, 65418 | back, legs, head | combined movement, flat, save key, light, 3 memory slots |
| 62612, 89476 | back, legs, head, feet | combined movement, flat, save key, light, 3 memory slots |
| 63293, 68036, 71852, 71853, 73591, 73593, 75225, 75267, 75268, 76688, 77008, 77010, 77011, 77560, 77561, 78031, 78033, 78237, 78238, 78281, 78283, 78375, 78378, 78386, 80354, 80355, 80599, 80602, 80608, 80616, 80673, 80674, 80675, 80676, 80683, 80685, 80714, 80716, 81611, 81613, 82417, 82620, 82757, 82760, 82764, 82767, 82770, 83358, 83462, 83489, 83603, 84148, 84149, 84150, 84151, 84931, 84963, 85124, 85126, 93025, 92461 | back, legs | combined movement, flat |
| 63338, 80593, 80595, 80597, 81183, 81186, 81194 | back, legs | combined movement, flat, light |
| 65433 | back, legs | combined movement, flat, save key, light, 3 memory slots |
| 65567 | back, legs, head, feet | combined movement, flat, save key, massage, light, 3 memory slots |
| 74130, 74131, 80358, 80360, 81619, 81620, 82755 | head |  |
| 76208 | back, legs | combined movement, flat, save key, massage, light, 3 memory slots |
| 76691, 78379, 78381, 80601, 80603, 80604 | back, legs | combined movement, flat, save key, light, 1 memory slot |
| 77839, 77991, 78080, 78081, 78105, 81185, 81196 | back, legs | combined movement, flat, save key, light, sync, outlet, lock, 3 memory slots |
| 77994, 78103, 78111, 78773, 78785, 78791, 80035, 81191, 81197, 81205, 82295 | back, legs, head, feet | combined movement, flat, save key, light, sync, outlet, lock, 3 memory slots |
| 77995, 78109, 80036, 81193, 81204 | back, legs, feet | combined movement, flat, save key, light, sync, outlet, lock, 3 memory slots |
| 77996, 78102, 78110, 81187, 81192, 81202 | back, legs, head | combined movement, flat, save key, light, sync, outlet, lock, 3 memory slots |
| 78737 | back, legs, head | combined movement, flat, save key, lock, 3 memory slots |
| 78847, 78854, 78860, 80027, 82292, 83060 | back, legs | combined movement, flat, save key, light, sync, outlet, lock, 2 memory slots |
| 80903, 92113 | back, legs | combined movement, flat, save key, light, sync, lock, 2 memory slots |
| 82418, 85058 | back, legs | combined movement, flat, save key, light, 2 memory slots |
| 82634, 82635 | back, legs, head | combined movement, flat, outlet, lock |
| 82785, 82786, 82790 | back, legs, head | combined movement, flat, light, sync |
| 82794, 82795, 82796, 82797, 82799 | back, legs, head, feet | combined movement, flat, sync |
| 83126 | back, legs | combined movement, flat, save key, massage, light, sync, outlet, lock, 3 memory slots |
| 83219 | back, legs, head, feet | save key, massage, light, sync, outlet, lock, 3 memory slots |
| 84582 | neck | combined movement |
| 85057 | back, legs, head, feet | save key, light, 3 memory slots |

| Operation | Timing |
|---|---|
| Held key | Immediate change and first refresh, then every 90 ms |
| Release | Immediate zero, then 10 zero ticks (11 before the first refresh) |
<!-- /generated -->

#### Timing

Each hold releases the key with neutral writes on the connection that received
it. The hold deadline also applies when the Bluetooth write lane is busy.
Home Assistant gives a submitted write and the neutral sequence bounded times
to finish. If it cannot confirm release, it reports the failure and accepts
only release and Stop frames on that link. An uncertain ESPHome write request
also blocks new operations on that address until the original proxy confirms
disconnection.
Android inherits the platform characteristic's write mode. Home Assistant
chooses a write request when the receiver declares it, with write without
response available for command-only characteristics.

#### Notifications

When the receiver has CSS, Home Assistant subscribes to CSS before the startup
write, then subscribes to LED feedback. It reads available Device Information
strings after subscription. The LED stream applies set, clear, toggle and masked
snapshot records using the selected format. Diagnostics show the handset
indicators, the unsigned massage status byte when present, and the signed CSS
Range display. These values have no position or physical measurement scale.

#### Services

The shared Bluetooth **Rename** action opens a separate connection on the
selected receiver and verifies its closure before reporting success. A CSS
receiver uses its name writer, with a UTF-8 byte count, command prefix and limit
of 18 bytes. Receivers without CSS use the plain-name writer with a limit of 20
bytes. The settings connection needs only the applicable writer.

#### Evidence

Based on OKIN smart remote 2.1 (23).
