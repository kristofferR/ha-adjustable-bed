# Documentation

These guides describe version 5 of the integration. It requires **Home Assistant 2026.11.0+**. The release version lives in
[`manifest.json`](../custom_components/adjustable_bed/manifest.json) and
[`pyproject.toml`](../pyproject.toml).

## Installation and Everyday Use

| Guide | Contents |
|-------|----------|
| [Project README](../README.md) | Installation, features and the supported beds table |
| [Dashboard card](DASHBOARD_CARD.md) | Adding the card, holds and tap to move, paired and compact cards, editor and YAML options |
| [Connection guide](CONNECTION_GUIDE.md) | Discovery, adapters, proxies and Bluetooth bonds |
| [Configuration](CONFIGURATION.md) | Settings, choosing your app or remote, and combined beds |
| [Actions and automations](SERVICES.md) | Memory, movement, side targeting and specialized actions |
| [Estimated positions](ESTIMATED_POSITIONS.md) | Calibrated travel-time estimates and saved positions for beds without position feedback |
| [Wake-up automation](WAKE_UP.md) | Importable scheduled raise, memory recall or saved position, with optional lighting |
| [Apple Home and Siri](HOMEKIT.md) | Importable control blueprint, HomeKit scenes and Siri Shortcuts |
| [Troubleshooting](TROUBLESHOOTING.md) | Card loading, connections, position feedback and upgrade problems |
| [Getting help](GETTING_HELP.md) | Support bundles, diagnostics, issue reports and app traffic captures |

## Bed Guides

Start with the [Supported Beds table](../README.md#supported-beds), which groups
every app, remote and brand by bed family, or look up a brand in the
[brand lookup](SUPPORTED_ACTUATORS.md).

Each bed guide lists the apps and models it covers, the features, the setup
questions and the command tables, and records its testing status. Guides marked
**Shared** cover one command format that several apps use, with a section per
app. Every guide follows the [bed guide format](BED_GUIDE_FORMAT.md).

| Guide | Covers | Shared |
|-------|--------|--------|
| [Active Sleep](beds/active-sleep.md) | Active Sleep (Paramount) | |
| [Adaptiq Sleep](beds/adaptiq.md) | Swiss Sense air mattresses with five firmness zones | |
| [AHB MyBed](beds/ahb-mybed.md) | [Adjustable base](beds/keeson.md#ahb-mybed-base) and mattress pump with a firmness per side | |
| [AI Bed and MPE Smart Bedding](beds/ai_bed.md) | Numbered AI Bed and MPE Smart Bedding models, Limos, HJ001, QRRM and the H122, M62BS and M61S adaptive mattresses | Shared |
| [Air-Pedic and Kingsdown SleepSmart](beds/air-pedic.md) | Air-Pedic, Instant Comfort 1.6 and Personal Comfort 1.6: ANM and RAS mattresses, Reverie, RPLC and REV bases, SleepSmart pump and ZedBed bases | Shared |
| [Aireloom Adapt / React, iBedFLEX, BlueTec, Rezet and NGmatt](beds/aireloom-adapt.md) | Pressure mattresses with chamber controls and sleep recording | Shared |
| [AirWavy](beds/airwavy.md) | Air mattress with pressure, vibration and a speaker | |
| [Alya Smart Furnishing](beds/alya.md) | Alya app BLE types and twelve explicit layouts | |
| [AMINACH Basic and Platinum](beds/aminach.md) | Basic and Platinum apps with one, two or three motors | Shared |
| [Ativitá family](beds/ativita.md) | Ativitá, Sono Quality, Kenko Light, NipponBrasil, Probel Controle, Kenko Patto Relax, Fisiosonno, Bell’Arte, Takeda Colchões, RelaxMag Infinity, Vida Mais, Haiflex, Sleep AZ, Damie, Trinomio, Plenosono, 7Connect, Baroni, Ativitá Lite | Shared |
| [Auping](beds/auping.md) | Auping Connect with the Smart Base remote: one to three motors, single, double and large beds | |
| [Auto Pilot 2.0](beds/auto-pilot-2.md) | Diamond Mattress firmness, heating, vibration, massage and sleep readings | |
| [AVEK Ergo System and MOTECK Bluetooth adapters](beds/avek.md) | AVEK firmness controls and MOTECK TBA5 / SIGMA BK, BLE Adapter and UMEC BLE Adapter motor controls | Shared |
| [BANVILLE SMART CONTROL](beds/banville.md) | SmartBed and SmartBedD receivers, with two through five motors | |
| [BedJet PowerLayer](beds/bedjet-powerlayer.md) | The BedJet PowerLayer adjustable frame | |
| [BedTech BT9000](beds/bt9000.md) | Adjustable frame, RGB lighting and bed speaker | |
| [BERUN](beds/berun.md) | BERUN versions 6–9 | Shared |
| [Beyond Sleep](beds/beyond-sleep.md) | Beyond Sleep adjustable base and Vibra Sonic mattress, [vibrasonic](beds/beyond-sleep.md#vibrasonic-app) audio and vibration | Shared |
| [Bryte](beds/bryte.md) | Bryte Balance and BRYTE Bed & Sleep Service mattress firmness, heating and cooling, waves and wake settings | |
| [BTvibro massage mattresses](beds/btvibro.md) | Fifteen Brazilian massage apps: programs, sides, heating, light, alarm, and an adjustable base in five of them | Shared |
| [Casper Base](beds/casper-base.md) | The Casper Base app, sleep sensors and remote finder | |
| [CHEERS Smart Bed](beds/cheers-smart-bed.md) | CHEERS Smart Bed and 5-Star Mattress storage beds | Shared |
| [CHEERS Smart Butler](beds/cheers-smart-butler.md) | Adjustable mattress and numbered motor receivers | |
| [CheersSleep / EasyCtrl](beds/cheerssleep.md) | CheersSleep, EasyCtrl, RMT-Relax, CHEERS Z series (BG200 and BH200), GERBRSI, Sofaland and Enwo apps on the P1 carrier | |
| [CISleep, MindCloud, Yunzhimian and LDFY](beds/mindcloud-cisleep.md) | YZM lift, firmness, heat, anti-snore settings and schedules | |
| [DAUPHIN SMART CONTROL](beds/dauphin.md) | FJORA, FJORA CONFORT, FJORA SIGNATURE, FJORA DUO | |
| [Emma Motion](beds/emma-motion.md) | The Emma Remote Control app and the Emma Motion mattress | |
| [Emons Motion Bed](beds/emons.md) | Emons Motion Bed app for M0, M1 and M2 E-motion mattresses | |
| [ErgoBQ BED](beds/ergobq.md) | The ErgoBQ direct electric-bed route | |
| [Fangchuibo](beds/fangchuibo.md) | 纺锤波 mattress with firmness for one or two sleepers | |
| [FitBed](beds/fitbed.md) | Mattress with zone firmness, sleep positions and sleep records | |
| [Flexispot](beds/flexispot.md) | Flexispot app, EB632, EB703, EB704 and EB803 models, and the GhostBed and Bevmarks apps | |
| [Flexsteel Pulse](beds/okin-seating.md) | Flexsteel Sonic and Rush, Okin seating and speaker receivers | |
| [FurniMove / OKIN Smart Remote](beds/furnimove.md) | The FurniMove app, OKIN handset codes and the Dunlopillo app's offline controls | Shared |
| [GhostBed Massage Topper](beds/ghostbed-topper.md) | Heated massage topper: programs, vibration, timer and temperature | |
| [Glamour air mattresses](beds/glamour.md) | The Smart Bed, MLS Sleep and 瑞梦思Sleep apps | Shared |
| [GM Control](beds/gmmotor.md) | The GM Control app and sleep modules | |
| [HEKA](beds/heka.md) | Electric bases, smart mattresses and sleep reports | |
| [HomeLink](beds/homelink.md) | LinkJapan electric bed over Bluetooth advertising | |
| [Hush Base](beds/hush-base.md) | The Hush Base app, sleep sensors and remote finder | |
| [iCtrl](beds/ictrl-x1.md) | iCtrl X1, iCtrlK1 and iCtrl B1 controls, Home and local memory positions | Shared |
| [INNOVA Sleep System and M-Motion Bed](beds/innova-sleep-system.md) | The INNOVA Sleep System app and its eight bed types, and the [M-Motion Bed](beds/innova-sleep-system.md#m-motion-bed) app | |
| [INTEX Air Mattress Remote](beds/intex.md) | Simple, two-sided and Medium air mattresses | Shared |
| [Jensen](beds/jensen.md) | The Jensen Adjustable Sleep app | |
| [Jiecang](beds/jiecang.md) | Jiecang remotes, Avanti Motion, Beyosa, Comfort Motion, the Dream and LOGICDATA apps, NeomotionF, Smart Bed, Smart Bed LEA and Vitapur RisePro | Shared |
| [JMC400](beds/jmc.md) | Jensen JMC400 beds, from the Jensen and Svane Remote apps | Shared |
| [Kaidi](beds/kaidi.md) | Rize Beds, Rize Seat, Floyd Home, ISleep, KomfyD beds and seating, and ComfyDS | Shared |
| [Keeson](beds/keeson.md) | KONFURT, Keeson remotes, Ergomotion, Serta, Tempur, Purple, Sino, [OKIN motion Bed (Coway)](beds/keeson.md#okin-motion-bed-coway), the ORE apps including SIALIY, 芝华仕 (CHEERS Bluetooth Bed Remote), Ortho Falcon, Ortho Titan, Ergomotion 4.0, Sherwood Bedding, OrmatekTechnoSmart, Somos, Yamada, Axis Adjustable Base and other Keeson-based apps | Shared |
| [King Care](beds/king-care.md) | Air mattress firmness, relax massage, lift, care, alarms and hourly turns | Shared |
| [KingKoil Smartlife, iOBED, iOBED Remote, Adaptive Sleep, Auto Pilot and BEREX](beds/smartlife.md) | Air mattress firmness, pressure, relaxation, alarms and sleep history | Shared |
| [Langjue](beds/langjue.md) | Comfort Smart Bed, Alya Smart Bed (Affairs), and Rest Assist for Rondure Rt02 Rotobed | Shared |
| [Leggett & Platt](beds/leggett-platt.md) | LP Comfort (Prodigy, Flight and Gen2 beds), LP Control, LP Comfort Connect and the L&P remotes | |
| [Leisi](beds/leisi.md) | 蕾丝智慧睡眠V8 for Restonic beds in China: back, legs, lumbar and sides, presets, massage and saved times | |
| [Lenart wall bed](beds/lenart-wall-bed.md) | Motorized wall beds with the Lenart Electric Bed Concept app | |
| [Limoss](beds/limoss.md) | Limoss Remote, FSM Relax, Caresse, stawett Remote, PM Control, Stawett and older Limoss controls | Shared |
| [Linak](beds/linak.md) | Linak Bed Control, Bed Connect, Tempur Relax Control, iloom bed control, Performance Series and AR Connect native beds and headboards | |
| [Linx](beds/linx.md) | The Linx app | |
| [LOGICDATA SimplicityFrame](beds/logicdata.md) | SILVERmotion / SimplicityFrame | |
| [LOGICDATA Sleep Smart](beds/logicdata-sleep-smart.md) | The Sleep Smart air mattress pump | |
| [LowRider](beds/lowrider.md) | Customatic LowRider, iFLEX Remote (Kingtronic) and Power Bob Plus | Shared |
| [Luna](beds/luna.md) | AiDi, Jinyatu, Okin, Sino and Xiaomeng frames, Meimeng and Sino mattresses | |
| [M Line, Sinca Comfort Bed and meise.motion](beds/mline.md) | The M Line, Sinca Comfort Bed and meise.motion apps | Shared |
| [M3 Ambient](beds/ambient.md) | The M3 Ambient app, one-piece and split beds | |
| [Malouf / Lucid](beds/malouf.md) | Malouf Base, Lucid Base, Dr Oz Base and Malouf/Lucid receivers | Shared |
| [Massage Mattress](beds/massage-mattress.md) | Airbag massage settings, time and daily use (read-only) | |
| [Medeli Smart Bed and Lace Smart Bed](beds/medeli-lace.md) | iPhone apps for adjustable beds with two or three motors | Shared |
| [Mianchong Sleep](beds/mianchong.md) | Ogawa bed base with alarms and sleep readings, and AI air mattress with six zones | Shared |
| [Mok Planet](beds/mok-planet.md) | SDC100 anti-snoring bed with back, legs and six one-tap modes | |
| [Moteck Bed Control](beds/moteck-bed-control.md) | The MOTECK iPhone app with remotes T1 to T5: motors, saved positions, massage, light and two sides with T1 | |
| [MotoMotion, MotoSleep and others](beds/motomotion.md) | MotoMotion, MotoSleep, Power Bob, Bedgear, L2 Motion, MoodBase, ErgoBed Control, Adjustable Lift Bed, VivaSleep, Dreams by Hollywood, CHEERS Z series and SS-Sleep | Shared |
| [myisense](beds/myisense.md) | [Adjustable base](beds/keeson.md#myisense-base) and two-chamber mattress pump | |
| [Nectar, Mattress Firm 900 and Sealy (Okin)](beds/okin-5a.md) | Nectar, Mattress Firm 900 / iFlex, Sealy Posturematic (the CB35 receiver and the Sealy Posturematic app), DewertOkin ELEVATE, Rize Contempo III, Rize Clarity II, Jerome's C3, Power Bob Ultra, iFit Transformer and Rize Aviada | Shared |
| [Nerum](beds/nerum.md) | The Nerum app | |
| [Neuma By Duroflex](beds/neuma.md) | Two-chamber air mattresses with firmness controls and pressure readings | |
| [Nowsleep and whaleSLEEP](beds/nowsleep.md) | The Nowsleep, Nova & Sleep, Bed Stay, Motion Shop and whaleSLEEP remotes from Korea | |
| [OCTO Smart Control](beds/octo.md) | OCTO receivers, the RTV TV lift, Octo Remote Star2 and Cosyworld Smart Control | |
| [Octo Star2 receivers](beds/octo-star2.md) | Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT remotes, and the Star2 key frames | Shared |
| [Okin and DewertOkin](beds/okin-nframe.md) | Flex Remote, DANDY HOME, HILDING ANDERS, Easy Rest ER-800, BicoFlex, OKIN smart remote 2.1, swissflex, Grand Luxe, rummel remote, RUF Betten Motor, RÖWA Fernbedienung, Okimat, DewertOkin, DEWERT smart remote, Okin CST and DOT, Leggett & Platt Okin, Customatic, Jordan's, SIMMONS, Simmons Blue, SleepEase, Harlequin adjustable mattress, StarCode AdjustableM5X4, Shuda, Okin 64-Bit, eShine E2000 to E5000, Superior sleep, Leva Bed Remote and other Okin apps | Shared |
| [Okin CB37](beds/okin-cb37.md) | CB37 receivers selected by the Calma app | |
| [OKIN Smart Sleep](beds/smart-sleep.md) | The OKIN Smart Sleep app | |
| [Okin SoundWave](beds/okin-soundwave.md) | Symphony Sleep Sense, Secret Motion Bed and MOBE Motion Bed | Shared |
| [Ortho-Well air mattresses](beds/orthowell.md) | Shoulder and pelvic zones, or a left and a right side | Shared |
| [Paramount](beds/paramount.md) | The Paramount bed operation app | |
| [Personal Comfort / Instant Comfort](beds/personal-comfort.md) | Personal Comfort and Instant Comfort ANM and RA air units, Malouf and Reverie bases | |
| [Relax Motion](beds/relax-motion.md) | Relax Motion numeric models and app-page routes | |
| [Remacro](beds/remacro.md) | The Slumberland, The Brick and Jerome's apps | |
| [Restonic](beds/restonic.md) | The Restonic app, Prime, Lombar and Infinity layouts | |
| [Reverie](beds/reverie.md) | Reverie Nightstand, Reverie Remote, Mattress1st Remote, Serta Motion Signature, America's Sleep Specialists, Purple Powerbase and Skye Nightstand | Shared |
| [Reverie Pairlink](beds/reverie-pairlink-sdk.md) | Reverie Pairlink (R510L / Harmoniq) | |
| [Richmat](beds/richmat.md) | Sven & Son (Classic, Harmony, Bliss, Platinum), Richmat remotes, GM Bed Control, RMControl, Avocado 2.0, Avocado Adjustable Base (Plus), Avocado Eco Base, Smart Base and Bedtech Bed Control (200IV2 / A8RM), Richmat Easy Rest (A8RM), Maxprime, BedTech and Bed Tech, DoctorSleep, RMBed and RMSmart Bed, BedSmart / X-Series, L&P MlRM and both L&P Adjustable Base apps, the Richmat MH apps, Thomas Cole Sleep, ENSO Sleep Control, HJBed, eShine E6000, Good Vibe Sleep, Lunio, Luuna, Majestic Home, MLILY, Saatva, Dream Sense Bed, Dreamlab Control, TSS Remote, the older RMControl, Bailey's Bed Control, INNOVA, LP Adjustable Base and W.Silver apps, Super Colchones, SleepEvolution, S&S Base (Silk & Snow), Likimio, FLEXX LINK, Germany Motions GM Bed Control, Nordic-Ergo, +XP BASE, Dorsal / Roomi and other Richmat-based apps, SleepMor, 朗乐福 (Longlife), Nisco Base, Position Beds, Velocity Sleep, 普托米亚 (Perdormire), DOCK 86, BedFlex, Diamond Mattress, iLift, 造作 (ZaoZuo), 福乐 (Fule), Brentwood Base, Platinum by MLILY, Dezzen, MIKA, OHKAWA, Genesis Control, 花花卡莎 (Fafacasa) | Shared |
| [RUF and related apps](beds/ruf-richmat-apps.md) | RUF Betten, W.Silver Products, AMERICANSTAR, Bailey's Bed Control and TX | |
| [S-Matic](beds/smatic.md) | The S-Matic 2.0 app and Starsprings mattresses with two firmness zones | |
| [Sealy Smart Life China](beds/sealy-smart-life.md) | The Sealy Smart Life China direct Bluetooth remote | |
| [SHUS](beds/shus.md) | The SHUS Android app and its mattress comfort layouts | |
| [SILVERmotion Android](beds/silvermotion.md) | SILVERmotion Android SimplicityFrame beds | |
| [Sleep Assist](beds/sleep-assistant.md) | The original Sleep Assist app, ErgoSportive, Smart Life Base, Wellness Retreat and Softide | |
| [Sleep Assist Pro](beds/sleep-assist-pro.md) | The Sleep Assist Pro app and its five Bluetooth routes | |
| [Sleep Number](beds/sleep_number.md) | Sleep Number Fuzion and BAM/MCR bases ([commands](beds/sleep-number-services.md)) | |
| [Sleep Smarter](beds/sleep-smarter.md) | Ormatek bases with the Sleep Smarter app | |
| [Sleep Spa Technology](beds/okin-5a.md#sleep-spa-technology) | S5000 and S9000 with a Sleep Spa STAR254 receiver | Shared |
| [SleepSpa S9000AI](beds/sleepstar.md) | The SleepSpa S9000AI | |
| [Sleeptracker](beds/sleeptracker.md) | The Tempur Sleeptracker-AI processor | |
| [Sleepy's Elite](beds/sleepys.md) | The MFRM Sleepy's Elite app and the BOX15, BOX24 and BOX25 receivers | |
| [SleepyQ](beds/sleepyq.md) | Air bed firmness, lift positions, anti-snore and wake-up alarms | Shared |
| [Smart Comfort seats](beds/smart-comfort.md) | Smart Comfort by SYNARGY and Smart Comfort (SYNERGY) | |
| [Smart Mattress Pro](beds/smart-mattress-pro.md) | 智能床垫专业版 air mattresses with 33 cells, turning, wave and pressure readings | |
| [Smart Zone Bed](beds/smart-zone-bed.md) | 2ZONE, iZONE, 6ZONE, [Saatva Solaire and Digital Sleep](beds/smart-zone-bed.md#saatva-solaire) and [Smart Air Bed](beds/smart-zone-bed.md#smart-air-bed) mattress pressure controls | Shared |
| [SmartBed app](beds/smartbed.md) | SmartBed receiver profiles and headboards | |
| [SmartOffice](beds/smartoffice.md) | OKIN SmartOffice standing desks and TV mounts | |
| [Snore Monitor](beds/onlysnore.md) | The Snore Monitor app | |
| [Sofasis](beds/sofasis.md) | Sofasis Home and Sofasis Home Bluetooth: sofa beds, recliners and bars with one motor per unit | |
| [Softide BLE remotes](beds/softide-eebb.md) | Luxury 2.0 Remote, Softide BLE H and Softide BLE M | |
| [Solace and related apps](beds/ff_frame.md) | Solace remotes and apps, Sophie, Sealy FlexiRest, Woosa Sleep, BedSense, Adjustable bed 8.0, Motion Bed and ELECTROBED S3-4 | Shared |
| [Stagehands](beds/stagehands.md) | Ceily ceiling lift and Wally wall bed (P1 direct and P2 multiplexed with HMAC-SHA256 auth) | |
| [StarCode Adjustable Comfort M1X12](beds/starcode-m1x12.md) | The Adjustable Comfort M1X12 app | |
| [StarCode AdjustableM5X5](beds/starcode-m5x5.md) | The AdjustableM5X5 app | |
| [Stareep](beds/stareep.md) | R3 and S3 motor bases, S3 mattresses, MI 70 temperature control, TSC SensAI Mattress and AI MATTRESS | |
| [SUTA](beds/suta.md) | SUTA Smart Home, trueMotion, King Koil (SUTA) and Zinus智能 M666 | Shared |
| [SUTA (Intretech)](beds/suta-intretech.md) | SUTA 200i, 500i, 800l, 800h and 900i (Intretech framed and legacy 5-byte) | |
| [Svane Remote](beds/svane.md) | The Svane Remote app | |
| [Taly Sleep](beds/taly.md) | Taly frames, Trimix hubs and air chambers, Sealy Trial A12, and Taly temperature units | Shared |
| [TEC MOON and Shindo](beds/tec-moon.md) | Massage mattresses with five programs, four zones and heat | |
| [Teralife and Controle Bioquântico](beds/teralife.md) | Two-sided massage mattress with zones, speed, intensity and programs per side | |
| [TiMOTION AHF](beds/timotion-ahf.md) | TiMOTION AHF | |
| [TSI RFP](beds/tsi-rfp.md) | Five TSI RFP layouts with movement, presets, massage, routines and under-bed light | |
| [Vibradorm](beds/vibradorm.md) | Vibradorm remotes, Caresse, Werkmeister, VMAT, Froli Control, riposa remote, V-MAT Basic and Lattoflex | Shared |
| [Vindö](beds/vindo.md) | Carpe Diem Beds Vindö (Linak two-byte controls) | |
| [Zinus智能](beds/zinus.md) | Zinus智能 B800 / B900 app controls | |
| [ZLEEP AI, SLEEPONE AI and SE SLEEP](beds/zleep.md) | Motor bed, air mattresses, air pillows and live sleep readings | |
| [ZXA](beds/cnzxa.md) | 众信安智能设备 air mattresses, integrated monitoring and frames | Shared |

## Design Notes

| Design note | Contents |
|-------------|----------|
| [Protocol codecs and app profiles](design/protocol-codecs.md) | The codec, profile and controller layers, family registration, the app catalog convention, the vector harness and execution capabilities |
| [Bluetooth discovery hints](design/discovery-hints.md) | Per-family hints, the generated manifest matchers and detection's first pass |
| [Profile recommendations](design/profile-recommendations.md) | Which configured beds the integration suggests another profile for, and the limits of that matching |
| [Profile ids and schema 5](design/profile-id.md) | The profile id each entry and paired side runs, its migration record and which aliases share one |
| [Command lifecycle](COMMAND_LIFECYCLE.md) | Serialization, cancellation, STOP, timed movement and connection handoff |
| [Paired runtimes and registry ownership](design/paired-runtime-and-registry.md) | Runtime interfaces and registry transfer and rollback |
| [Guided setup changes](design/guided-setup-changes.md) | Staged app and layout changes, Repairs, Keep and the paired split rules |
| [Setup questions](design/setup-questions.md) | Profile-declared setup questions, owned generic fields and the generic setup step |

## Development and Validation

Development uses Python **3.14.2+** with `uv`, and Bun for
the Lit/TypeScript card. Follow the environment and test commands in the
[repository instructions](../AGENTS.md#running-tests), including the Bluetooth
dependencies from Home Assistant's own manifests.

| Reference | Contents |
|-----------|----------|
| [Repository instructions](../AGENTS.md) | Architecture, controller contracts, contribution and release rules |
| [Design notes](#design-notes) | Codecs and profiles, execution capabilities, command lifecycle and paired runtimes |
| [APK Protocol Audit workflow](apk-analysis/phase4-coordinator-workflow.md) | Coordination and evidence gates |
| [APK tracker rules](apk-analysis/TRACKERS.md) | What the #1670, #436, #443 and #447 issue bodies hold, the guard that keeps them clean, and the generated wire snapshot tracker in #936 |
| [Updates to audited apps](apk-analysis/APP_UPDATES.md) | The weekly check for new app versions, how each one is judged and how it reaches the queue |
| [iPhone apps](apk-analysis/IPHONE_APPS.md) | How an app that exists only for iPhone is compared with its Android siblings and audited |
| [Analysis tooling](apk-analysis/TOOLING.md) | Protocol-neutral decompiler setup and stack coverage |
| [Analyst prompt](apk-analysis/phase4-analyst-prompt.md) and [schema](apk-analysis/analysis.schema.json) | Pinned clean-room inputs |

APK artifacts and frozen reports stay local and ignored. Consult the repository's
clean-room rules before protocol work. Documentation updates do not establish new
hardware evidence.
