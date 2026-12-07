<p align="center">
  <img src="docs/header.png" alt="Adjustable Bed Integration for Home Assistant">
</p>

<p align="center">
  <a href="https://github.com/kristofferR/ha-adjustable-bed/releases"><img src="https://img.shields.io/github/v/release/kristofferR/ha-adjustable-bed" alt="GitHub Release"></a>
  <a href="https://github.com/kristofferR/ha-adjustable-bed/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/kristofferR/ha-adjustable-bed/validate.yml?label=validation" alt="Validation"></a>
  <img src="https://img.shields.io/badge/Home%20Assistant-2026.11%2B-blue" alt="Home Assistant 2026.11+">
  <a href="https://github.com/sponsors/kristofferR"><img src="https://img.shields.io/badge/Sponsor-%E2%99%A1-ec6cb9" alt="Sponsor"></a>
</p>

<p align="center">
  A Home Assistant custom integration for controlling smart adjustable beds via Bluetooth.
</p>

## Quick Start

1. **Install** from the Marketplace: under **Settings > Marketplace**, search for "Adjustable Bed" and install it
2. **Discover** your bed automatically, or add it under **Settings > Devices & services > Add Integration**
3. **Control** your bed from Home Assistant dashboards, automations, and voice assistants!

## Features

- **Set up by app** - Pick the app or remote you use; setup asks only the questions that app needs
- **Native dashboard card** - Auto-loading Lovelace card that adapts to your bed ([details](docs/DASHBOARD_CARD.md))
- **Paired beds** - Left, Right and Both controls for compatible split beds, with reversible conversion of existing entries
- **Motor control** - Raise and lower the head, back, legs and feet
- **Renewable holds** - On beds whose app holds a key until release, a held control keeps the motor running while you hold and stops on its own if the browser goes away ([details](docs/SERVICES.md#renewable-holds))
- **Concurrent motors** - A standalone bed whose app moves several motors at once does so here too ([details](docs/COMMAND_LIFECYCLE.md#merged-stream-for-concurrent-motors))
- **Position control** - Position sliders in degrees or percentages, according to the controller
- **Estimated positions** - Calibrated travel-time estimates and saved positions for beds without position feedback ([details](docs/ESTIMATED_POSITIONS.md))
- **Memory presets** - Jump to saved positions with one tap
- **Guided changes** - Switch an existing or combined bed to another app or layout through **Reconfigure**, starting from the apps made for beds like it, and switch back with its saved answers ([details](docs/CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed))
- **Under-bed lights** - RGB color control on supported beds, on and off on others
- **Climate controls** - Cooling, heating and foot warming on supported beds
- **Massage control** - Adjust massage intensity and patterns
- **Position feedback** - See current angles on supported beds
- **Sleep sensors** - In bed, heart rate, breathing rate, snoring and body movement on supported beds
- **Firmness controls** - Sleep Number settings on supported beds
- **Automations** - "Flat when leaving", "TV mode at 8pm" and more

## Need Help?

| Guide | What's Inside |
|-------|---------------|
| **[Troubleshooting](docs/TROUBLESHOOTING.md)** | Connection issues, commands not working |
| **[Getting Help](docs/GETTING_HELP.md)** | Bug reports, support requests, diagnostics |
| **[Connection Guide](docs/CONNECTION_GUIDE.md)** | ESPHome proxy setup, finding your bed's address |
| **[Configuration](docs/CONFIGURATION.md)** | Settings, choosing your remote, combining and splitting beds |
| **[Dashboard Card](docs/DASHBOARD_CARD.md)** | Adding the card, compact room cards, editor and YAML options |
| **[Actions and Automations](docs/SERVICES.md)** | Movement, memory, side targeting, and bed-specific actions |
| **[Wake-up automation](docs/WAKE_UP.md)** | Import a scheduled bed raise, memory recall or saved position with optional lighting |
| **[Apple Home and Siri](docs/HOMEKIT.md)** | Raise, lower, and stop commands through HomeKit scenes or Siri Shortcuts |
| **[Brand lookup](docs/SUPPORTED_ACTUATORS.md)** | Which bed family a brand uses |

See the [documentation index](docs/README.md) for migration and developer guides.

| | |
|---|---|
| 🐛 **[Report a Bug](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=bug-report.yml)** | Broken controls, connection failures, or regressions |
| 💡 **[Request a Feature](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=feature-request.yml)** | Missing capabilities and improvements |
| 🛏️ **[Request Bed Support](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=new-bed-support.yml)** | Unsupported bed brands or models |
| 💬 **[Ask a Question](https://github.com/kristofferR/ha-adjustable-bed/discussions/new?category=help-questions)** | How to configure or use the integration |
| ❤️ **[Praise and Feedback](https://github.com/kristofferR/ha-adjustable-bed/discussions/131)** | Share your experience or say thanks |

Issues track work; Discussions host help and community conversations. You do not
need to prove a problem is a bug before reporting it. See [how reports are
handled](docs/GETTING_HELP.md#how-reports-are-handled).

<details>
<summary><b>Quick troubleshooting</b></summary>

1. **Check range** - Bluetooth adapter or proxy within ~10m of bed
2. **Disconnect other apps** - Most beds allow only one BLE connection
3. **Reload integration** - **Settings > Devices & services > Adjustable Bed**, then **Reload** in the entry's three-dots menu
4. **Enable debug logs** - **Settings > Devices & services > Adjustable Bed**, then **Enable debug logging** in the three-dots menu. Reproduce the issue, then disable it to download the log

</details>

## ❤️ Support the project

Enjoying Adjustable Bed? Sponsoring its development is a lovely way to say thanks and help keep the project growing.

[![Sponsor on GitHub](https://img.shields.io/badge/Sponsor_on_GitHub-%E2%99%A1-ec6cb9?style=for-the-badge)](https://github.com/sponsors/kristofferR)

<p align="center">
  <img src="https://files.kristofferr.com/artifacts/adjustable-bed-v4-dual-controls.png?k=HdLGHefHqT2P" alt="Adjustable Bed dashboard with independent left and right positions" width="432">
</p>

## Supported Beds

Each row groups the apps, remotes and receivers that share one bed family's
commands, in alphabetical order. Find the app you use, the remote or receiver on
your bed, or the brand on the base. In setup, search for the app by name: some
apps in a row have their own row in setup. Each linked guide says whether the
bed has been tested on real hardware.

| Family | Apps, remotes and receivers | Brands |
|--------|-----------------------------|--------|
| [Active Sleep](docs/beds/active-sleep.md) | [Active Sleep](docs/beds/active-sleep.md#active-sleep-profile) | Paramount (existing authentication ID required) |
| [AI Bed / MPE Smart Bedding](docs/beds/ai_bed.md) | [AI Bed](docs/beds/ai_bed.md) (Limos, QRRM, HJ001, models 201–209, 305, 307 and 309, H122, M62BS and M61S), [MPE Smart Bedding](docs/beds/ai_bed.md#mpe-smart-bedding) (models 201–209, 305–309, Limos, HJ001, QRRM, H122, M62BS and M61S) | AI Bed, MPE Smart Bedding |
| [Alya Smart Furnishing](docs/beds/alya.md) | BLUETOOTH / CB / CB1221 / CB24 / DACHENG app layouts | Alya |
| [AMINACH Basic and Platinum](docs/beds/aminach.md) | AMINACH Basic and AMINACH Platinum apps | AMINACH Basic and Platinum |
| [AVEK Ergo System](docs/beds/avek.md) | Shoulder and Hip firmness, A–D, Save and Initial | AVEK |
| [BedJet PowerLayer](docs/beds/bedjet-powerlayer.md) | [BedJet PowerLayer adjustable frame](docs/beds/bedjet-powerlayer.md) | BedJet (the frame, not the BedJet climate unit) |
| [BERUN](docs/beds/berun.md) | BERUN (versions 6–9) | OKIN / Smartbed |
| [Beyond Sleep](docs/beds/beyond-sleep.md) | Beyond Sleep adjustable base and Vibra Sonic mattress (manual setup) | Beyond Sleep |
| [Casper Base](docs/beds/casper-base.md) | [Casper Base app](docs/beds/casper-base.md), [Casper Base sleep sensor, MM or SXB](docs/beds/casper-base.md#separate-sleep-sensors-and-remote-finder), [Casper Base remote finder (RCRM handset)](docs/beds/casper-base.md#remote-finder) | Casper |
| [CHEERS Smart Bed](docs/beds/cheers-smart-bed.md) | 芝华仕智能床 / CHEERS Smart Bed app, manual setup | CHEERS storage bed |
| [CHEERS Smart Butler](docs/beds/relax-motion.md#cheers-smart-butler-motors) | Numbered motor receivers and [adjustable mattress](docs/beds/cheers-smart-butler.md) | CHEERS |
| [CheersSleep / EasyCtrl](docs/beds/cheerssleep.md) | [CheersSleep](docs/beds/cheerssleep.md), [EasyCtrl](docs/beds/cheerssleep.md#easyctrl) bed and sofa-bed models | CheersSleep, EasyCtrl |
| [Customatic](docs/beds/okin-nframe.md#customatic-family) | [Clarity](docs/beds/okin-nframe.md#customatic-clarity), [Jerome's C](docs/beds/okin-nframe.md#customatic-jeromes), [Remedy](docs/beds/okin-nframe.md#customatic-remedy), [Z-Series Z-230 / Z-280](docs/beds/okin-nframe.md#customatic-z-series) | Customatic, Rize (Clarity, Remedy), Jerome's |
| [DAUPHIN SMART CONTROL](docs/beds/dauphin.md) | DAUPHIN SMART CONTROL (manual setup) | FJORA, FJORA CONFORT, FJORA SIGNATURE, FJORA DUO |
| [DewertOkin ELEVATE](docs/beds/okin-5a.md#dewertokin-elevate) | [DewertOkin ELEVATE two-actuator lift](docs/beds/okin-5a.md#dewertokin-elevate), [Adjustable Comfort M1X12 ELEVATE](docs/beds/starcode-m1x12.md) | DewertOkin |
| [Emons Motion Bed](docs/beds/emons.md) | Emons Motion Bed app | Emons M0, M1 and M2 E-motion mattress |
| [ErgoBQ BED](docs/beds/ergobq.md) | [ErgoBQ](docs/beds/ergobq.md) | ErgoBQ |
| [Flexispot](docs/beds/flexispot.md) | [Flexispot app](docs/beds/flexispot.md) (four models), [GhostBed app](docs/beds/flexispot.md#ghostbed) | Flexispot, GhostBed |
| [GM Control](docs/beds/gmmotor.md) | [GM Control](docs/beds/gmmotor.md), [GM Control sleep module, MM or SXB](docs/beds/gmmotor.md#sleep-modules) | GM Control |
| [Hush Base](docs/beds/hush-base.md) | [Hush Base app](docs/beds/hush-base.md), [Hush Base sleep sensor, MM or SXB](docs/beds/hush-base.md#sleep-transport), [Hush Base remote finder (RCRM handset)](docs/beds/hush-base.md#remote-finder) | Hush (L200 to L500, S175 to S575 and SH split-head models) |
| [Intellibed Sleep Genius](docs/beds/keeson.md#intellibed-sleep-genius-old) | [OLD](docs/beds/keeson.md#intellibed-sleep-genius-old), [HHC](docs/beds/motomotion.md#intellibed-sleep-genius-hhc), movement, presets, massage and lighting | Intellibed |
| [Jensen / Svane](docs/beds/jensen.md) | [Jensen Adjustable Sleep app, JMC400 bed](docs/beds/jensen.md), [Jensen Adjustable Sleep app, LinOn bed](docs/beds/jensen.md), [Svane Remote app](docs/beds/svane.md) | Jensen (JMC400, LinON Entry, LinOn), Svane |
| [Jiecang](docs/beds/jiecang.md) | [Beyosa](docs/beds/jiecang.md#beyosa), [ERGOBALANCE](docs/beds/jiecang.md#ergobalance-dreamask), [Dream Motion](docs/beds/jiecang.md#dream-motion-dreamotion), [Dream Motion HD](docs/beds/jiecang.md#dream-motion-hd), [Dreamotion Smart](docs/beds/jiecang.md#dreamotion-smart), [Comfort Motion](docs/beds/jiecang.md#comfort-motion-app), [Glide, Comfort Motion and Lierda remotes (legacy route)](docs/beds/jiecang.md#legacy-route), [Progressive Sleep A80](docs/beds/jiecang.md#progressive-sleep-a80), [Duroflex Wave](docs/beds/jiecang.md#duroflex-wave), [NeomotionF](docs/beds/jiecang.md#neomotionf) | Jiecang, Glideaway, Dream Motion, LOGICDATA, Duroflex, NeomotionF |
| [Jordan's](docs/beds/okin-nframe.md#jordans-serenity) | [Jordan's Serenity](docs/beds/okin-nframe.md#jordans-serenity), [Jordan's Tranquil](docs/beds/okin-nframe.md#jordans-tranquil), [Jordan's Restful](docs/beds/okin-nframe.md#jordans-restful) | Jordan's |
| [Kaidi](docs/beds/kaidi.md) | [Rize Beds app](docs/beds/kaidi.md#rize-beds), [legacy Rize Seat (Mouselet)](docs/beds/kaidi.md#seat-profiles), [Floyd Home app](docs/beds/kaidi.md#floyd-home), [ISleep app](docs/beds/kaidi.md#isleep), [KomfyD / ComfyDS apps](docs/beds/kaidi.md#komfyd-and-comfyds) | Rize (Remedy III and newer Mouselet-based beds), Floyd |
| [Keeson](docs/beds/keeson.md) | [Aging in Place / Dawn House](docs/beds/keeson.md#aging-in-place--dawn-house), [Axis Adjustable Base](docs/beds/keeson.md#axis-adjustable-base), [BetterLiving2](docs/beds/keeson.md#betterliving2), [Ergo Wellness](docs/beds/keeson.md#ergo-wellness), [Hugel / Motion Plus](docs/beds/keeson.md#hugel--motion-plus), [LUFFABENZPRO3](docs/beds/keeson.md#luffabenzpro3), [Sherwood Bedding](docs/beds/keeson.md#sherwood-bedding), [Smartrest Motion Bed](docs/beds/keeson.md#smartrest-motion-bed), [Gardaflex](docs/beds/keeson.md#gardaflex), [Soflier](docs/beds/keeson.md#soflier), [Movita AI-1000](docs/beds/keeson.md#movita-ai-1000), [Dynasty Base A](docs/beds/keeson.md#dynasty-base-a), [Dunlopillo Remote](docs/beds/keeson.md#dunlopillo-remote), [JunaSleep](docs/beds/keeson.md#junasleep), [KONFURT](docs/beds/keeson.md#konfurt), [PowersBedding](docs/beds/keeson.md#powersbedding), [Hestia Motion](docs/beds/keeson.md#hestia-motion), [King Koil Bed](docs/beds/keeson.md#king-koil-bed), [Enso Remote](docs/beds/keeson.md#enso-remote), [Titan by Enso](docs/beds/keeson.md#titan-by-enso), [Askona](docs/beds/keeson.md#askona), [Somos / SomosBeds](docs/beds/keeson.md#somos--somosbeds), [Keeson remotes (Base)](docs/beds/keeson.md#base-basei4i5), [Member's Mark](docs/beds/keeson.md#base-basei4i5), [Purple](docs/beds/keeson.md#purple-variant), [Sleep Harmony](docs/beds/keeson.md#sleep-harmony-variant), [Linx / Juna Sleep legacy JSON](docs/beds/keeson.md#jsona00a-variant-juna-linx-ergo-health), [KSBT remotes and KSBT03C (Ergomotion Sync)](docs/beds/keeson.md#ksbt-family), [KSBT03CR and KSBT04C](docs/beds/keeson.md#ksbt-family), [Sino and BetterLiving](docs/beds/keeson.md#sino-and-betterliving), [Ergomotion](docs/beds/keeson.md#ergomotion), [Ergomotion app](docs/beds/keeson.md#ergomotion-app), [Ergomotion 4.0 app](docs/beds/keeson.md#ergomotion-40), [Serta MP Remote (Serta Motion Perfect)](docs/beds/keeson.md#serta-mp-remote), [Tempur China](docs/beds/keeson.md#tempur-china), [Tempur Curve](docs/beds/keeson.md#tempur-curve), [TEMPUR AU](docs/beds/keeson.md#tempur-au), [ROW Control](docs/beds/keeson.md#row-control), [Ergo Slim](docs/beds/keeson.md#ergo-slim), [Omazz Adjusto III](docs/beds/keeson.md#omazz-adjusto-iii), [Q-Plus Adjustable Remote (SBI, Costco)](docs/beds/keeson.md#q-plus-adjustable-remote), [1500 Tilt Base (Rondure)](docs/beds/keeson.md#rondure), [Cool Base](docs/beds/keeson.md#cool-base), [Scott Living A/B/C](docs/beds/keeson.md#scott-living), [Okin Comfortbed II N (Jalon)](docs/beds/keeson.md#okincomfortbed-ii), [Okin FFE (13/15 series)](docs/beds/keeson.md#okin-ffe), [JD Jingzao](docs/beds/keeson.md#jd-jingzao), [Adjustable Lite](docs/beds/keeson.md#adjustable-lite-profile), [Simon Li, Heal Every Night and OKIN-Seating](docs/beds/keeson.md#simon-li-heal-every-night-and-okin-seating-profiles), [INNOVA](docs/beds/keeson.md#innova-profile), [Restonic BT, remote A or B](docs/beds/keeson.md#restonic-bt-profiles), [OKIN Comfort Bed](docs/beds/keeson.md#okin-comfort-bed), [ComfortFurniture bedding](docs/beds/keeson.md#comfortfurniture), [ORE Ultramatic](docs/beds/keeson.md#ore-ultramatic), [Leva Sleep](docs/beds/keeson.md#leva-sleep), [MaxCoil Una, Dynasty Bases, Bedsense Bases, Avanti Bases and AMERICANSTAR](docs/beds/keeson.md#ore-comfort-bed-profiles), [SIALIY](docs/beds/keeson.md#sialiy), [Glideaway Motion / Montion](docs/beds/keeson.md#glideaway-motion), [AdjustaMattress](docs/beds/keeson.md#adjustamattress), [Comfort Enhancements](docs/beds/keeson.md#comfort-enhancements), [ComfortBase (Elevation, Ascend, Triton, Regal, KD400, SS500)](docs/beds/keeson.md#comfortbase-elevation-ascend-triton-regal-kd400-ss500), [ComfortBaseForBluetooth / ComfortBase BLE](docs/beds/keeson.md#comfortbaseforbluetooth), [Symphony Sleep](docs/beds/keeson.md#symphony-sleep), [OrmatekTechnoSmart](docs/beds/keeson.md#ormatek-technosmart), [アシステック / ASSISTEC / Yamada](docs/beds/keeson.md#アシステック--yamada), [OkinComfortBed II (Jalon)](docs/beds/keeson.md#okincomfortbed-ⅱ-jalon), [AdjustaMattress (Jalon)](docs/beds/keeson.md#okincomfortbed-ⅱ-jalon), [Ortho Falcon 1.0 and 1.0.2](docs/beds/keeson.md#ortho-falcon), [Ortho Titan 1.0 and 1.0.2](docs/beds/keeson.md#ortho-titan), [BF](docs/beds/keeson.md#bf-and-cherish), [Cherish](docs/beds/keeson.md#bf-and-cherish), [OkimattMotion](docs/beds/keeson.md#okimattmotion) | BetterLiving, Beautyrest, Corsicana Mancini (Rio 5.0 and 6.0), Costco, Dawn House, Ergo Wellness, Ergomotion, ErgoSportive, GhostBed, Glideaway, King Koil, Member's Mark, OKIN FFE 13/15 series, Purple, Restonic, Serta, Tempur |
| [Langjue](docs/beds/langjue.md) | Comfort Smart Bed, Alya Smart Bed (Affairs), and [Rest Assist](docs/beds/langjue.md#rest-assist) | Langjue, Rondure Rt02 Rotobed |
| [Leggett & Platt](docs/beds/leggett-platt.md) | [LP Comfort (Prodigy HF)](docs/beds/leggett-platt.md#lp-comfort-prodigy-hf), [LP Control and LP Comfort Connect (Leggett & Platt Gen2)](docs/beds/leggett-platt.md#gen2-variant), [Prodigy CE (Okin receiver)](docs/beds/okin-nframe.md#prodigy-ce-prodigy-4), [Prodigy 2](docs/beds/okin-nframe.md#prodigy-2), [Prodigy 2L](docs/beds/okin-nframe.md#prodigy-2l), [U Series](docs/beds/okin-nframe.md#u-series), [L&P Adjustable Base](docs/beds/richmat.md#lp-adjustable-base), [L&P Adjustable Base (older version)](docs/beds/richmat.md#lp-legacy-app), [L&P app on a QRRM remote (Richmat)](docs/beds/leggett-platt.md#qrrm-richmat-variant), [MlRM (Leggett & Platt WiLinke)](docs/beds/richmat.md#lp-mlrm) | Leggett & Platt, Prodigy LBR, Prodigy Comfort Elite, Prodigy 4, Ultra Series |
| [Limoss / Stawett](docs/beds/limoss.md) | [Limoss Remote](docs/beds/limoss.md#limoss-remote), [FSM Relax](docs/beds/limoss.md#fsm-relax), [Caresse (Limoss)](docs/beds/limoss.md#caresse-limoss), [Stawett and older Limoss controls](docs/beds/limoss.md#legacy-route) | Limoss, Stawett |
| [Linak](docs/beds/linak.md) | [Bed Control, Bed Connect, AA Control My Bed, Tempur Relax Control, Carpe Diem Beds and Performance Series apps](docs/beds/linak.md), [iloom bed control](docs/beds/linak.md#iloom-bed-control), [AR Connect](docs/beds/linak.md#ar-connect) (native adjustable bed and independent RGBW headboard) | Tempur-Pedic, Bedre Nætter, Jensen, Carpe Diem Beds, AR Connect |
| [Linx](docs/beds/linx.md) | [Linx](docs/beds/linx.md) | Linx |
| [LOGICDATA](docs/beds/logicdata.md) | [SILVERmotion (Logicdata SimplicityFrame)](docs/beds/logicdata.md), [SILVERmotion with zero gravity and anti-snore presets](docs/beds/silvermotion.md), [MOTIONrelax phone and tablet](docs/beds/jiecang.md#motionrelax-phone-and-tablet), [Sleep Smart Air Mattress](docs/beds/jiecang.md#sleep-smart-air-mattress-bed), [Sleep Smart air mattress pump](docs/beds/logicdata-sleep-smart.md) | LOGICDATA, SILVERmotion, SimplicityFrame, Sleep Smart Vienna / Toronto / Middle Rail |
| [Luna](docs/beds/luna.md) | AiDi, Jinyatu, Okin, Sino and Xiaomeng frames, plus Meimeng and Sino mattresses | Luna, Yuanfang |
| [M Line / Sinca Comfort Bed / meise.motion](docs/beds/mline.md) | [M Line](docs/beds/mline.md), [The Comfort Bed App (Sinca)](docs/beds/mline.md#sinca-comfort-bed), [meise.motion](docs/beds/mline.md#meisemotion) (manual setup) | OKIN, M Line, Sinca, meise.motion |
| [M3 Ambient](docs/beds/ambient.md) | M3 Ambient app, one-piece and split | M3 Ambient |
| [Malouf / Lucid](docs/beds/malouf.md) | [Malouf Base](docs/beds/malouf.md#malouf-base), [Lucid Base](docs/beds/malouf.md#lucid-base), [Dr Oz Base](docs/beds/malouf.md#dr-oz-base), [Nordic UART receiver](docs/beds/malouf.md#new_okin), [FFE5 receiver](docs/beds/malouf.md#legacy-ffe5-route) | Malouf, Lucid, Structures, Dr Oz Good Life |
| [MOTECK BLE Adapter / UMEC BLE Adapter](docs/beds/avek.md#ble-adapter-and-umec-ble-adapter) | Two- and three-motor layouts, combined movement and a two-motor memory layout | MOTECK, UMEC |
| [MOTECK TBA5](docs/beds/avek.md#moteck-tba5) | One motor or separate back and foot controls over BlueZ or ESPHome | MOTECK TBA5 |
| [MotoMotion](docs/beds/motomotion.md) | [MotoMotion](docs/beds/motomotion.md), [Adjustable Lift Bed 1.0.4](docs/beds/motomotion.md#adjustable-lift-bed), [Bedgear](docs/beds/motomotion.md#bedgear), [ErgoBed Control](docs/beds/motomotion.md#ergobed-control), [Leon's L2Motion](docs/beds/motomotion.md#l2-motion), [MoodBase](docs/beds/motomotion.md#moodbase), [VivaSleep](docs/beds/motomotion.md#vivasleep) | MotoMotion, Bedgear, Bob Mills Furniture, Leon's, HHC receivers |
| [MotoSleep / Power Bob](docs/beds/motomotion.md#motosleep-and-power-bob-family) | [MotoSleep / Power Bob app, HHC models](docs/beds/motomotion.md#hhc-profiles-names-longer-than-14-characters), [Power Bob and binary MOTO models](docs/beds/motomotion.md#power-bob-profiles-14-character-names) | HHC, Power Bob |
| [Nerum](docs/beds/nerum.md) | Nerum | Nerum |
| [OCTO Smart Control](docs/beds/octo.md) | [OCTO Smart Control receivers](docs/beds/octo.md#standard-variant-most-common), [RTV TV lift](docs/beds/octo.md#one-motor-tv-lift), [Octo Remote Star2](docs/beds/octo.md#star2-variant-octo-remote-star2), [Cosyworld Smart Control](docs/beds/octo.md#cosyworld-smart-control) | OCTO, Cosyworld |
| [Okin](docs/beds/okin-nframe.md) | [Aireloom Remote](docs/beds/okin-nframe.md#aireloom-remote), [Flex Remote (manual setup)](docs/beds/okin-nframe.md#flex-remote), [OKIN smart remote 2.1](docs/beds/okin-nframe.md#okin-smart-remote-21), [Vispring Remote (manual setup)](docs/beds/okin-nframe.md#vispring-remote), [BicoFlex / OKIN smart remote](docs/beds/okin-nframe.md#bicoflex), [swissflex (manual setup)](docs/beds/okin-nframe.md#swissflex), [rummel remote (manual setup)](docs/beds/okin-nframe.md#rummel-remote), [Hästens remote](docs/beds/okin-nframe.md#hästens-remote), [DEWERT smart remote (manual setup)](docs/beds/okin-nframe.md#dewert-smart-remote), [DANDY HOME app](docs/beds/okin-nframe.md#dandy-home), [HILDING ANDERS app](docs/beds/okin-nframe.md#hilding-anders), [Easy Rest app (ER-800)](docs/beds/okin-nframe.md#easy-rest), [Calma app (two motors)](docs/beds/okin-nframe.md#calma), [Banville smart control (manual setup)](docs/beds/banville.md), [RÖWA Fernbedienung](docs/beds/okin-nframe.md#röwa-fernbedienung), [Legacy RÖWA remote](docs/beds/okin-nframe.md#legacy-röwa-remote) and [Froli remote](docs/beds/okin-nframe.md#froli-remote), [Meisemobell / 마이저모벨 app (manual route)](docs/beds/okin-nframe.md#meisemobell--마이저모벨), [Superior sleep SS350 / SS650](docs/beds/okin-nframe.md#superior-sleep-ss350--ss650), [FurniMove / OKIN Smart Remote app](docs/beds/furnimove.md), [DOT remotes (FurniMove)](docs/beds/furnimove.md#dot-receivers), [Dunlopillo app offline controls](docs/beds/furnimove.md#dunlopillo-offline-controls), [Okimat and Lucid remotes (Okin UUID)](docs/beds/okin-nframe.md#okimat), [RF ECO BT stair lift (OKIN Smart Remote / RF ECO BT single actuator)](docs/beds/okin-nframe.md#rf-eco-bt-stair-lift), [Okin Handle (DewertOkin)](docs/beds/okin-nframe.md#dewertokin), [Okin 64-Bit](docs/beds/okin-nframe.md#okin-64-bit), [Resident Adjustable Base app](docs/beds/okin-nframe.md#resident-adjustable-base), [Sleeptime Australia app](docs/beds/okin-nframe.md#sleeptime), [Morpheus Bed app](docs/beds/okin-nframe.md#morpheus-bed), [MattressPoint app (BOX2422 / BOX2442)](docs/beds/okin-nframe.md#mattresspoint), [Ultramatic Smart Bed app (Nordic UART)](docs/beds/okin-nframe.md#ultramatic-smart-bed), [Rize Home app (Remedy III / Contempo IV)](docs/beds/okin-nframe.md#rize-home-remedy-iii--contempo-iv), [OKIN Motion Bed app](docs/beds/okin-nframe.md#okin-motion-bed), [Comfort Enhancement 3 / Comfort Plus3](docs/beds/okin-nframe.md#comfort-enhancement-3), [Shuda app](docs/beds/okin-nframe.md#shuda), [N32 Motion Bed app](docs/beds/okin-nframe.md#n32-motion-bed), [Amada Smart app](docs/beds/okin-nframe.md#amada-smart), [eShine E2000 to E5000](docs/beds/okin-nframe.md#eshine), [JobsAI智能助眠床 / Jobs AI app](docs/beds/okin-nframe.md#jobsai), [Leva Bed Remote (Leva Smart App)](docs/beds/okin-nframe.md#leva-bed-remote), [Okin 7-Byte (Nectar)](docs/beds/okin-5a.md#nectar), [Okin Nordic (Mattress Firm 900, iFlex)](docs/beds/okin-5a.md#mattress-firm-900--iflex), [Okin CB35 (Sealy Posturematic)](docs/beds/okin-5a.md#sealy-posturematic-cb35), [Sealy Posturematic app (Element, Ascent, Apex)](docs/beds/okin-5a.md#sealy-posturematic-app), [Older ORE remotes](docs/beds/okin-nframe.md), [SIMMONS app](docs/beds/okin-nframe.md#simmons), [Minamoto Bed app (manual route)](docs/beds/okin-nframe.md#minamoto-bed), [Simmons Blue app](docs/beds/okin-nframe.md#simmons-blue), [OKIN SleepEase (DoubleSleep / XiaoBao)](docs/beds/okin-nframe.md#okin-sleepease), [Harlequin adjustable mattress](docs/beds/okin-nframe.md#harlequin-adjustable-mattress), [Symphony Sleep Sense](docs/beds/okin-soundwave.md#symphony-sleep-sense), [Secret Motion Bed / 시크릿 모션베드](docs/beds/okin-soundwave.md#secret-motion-bed), [Adjustable bed app](docs/beds/okin-nframe.md#adjustable-bed-app), [Adjustable bed (Lumbar) app](docs/beds/okin-nframe.md#adjustable-bed-lumbar), [iFit app](docs/beds/okin-5a.md#ifit), [M-Firm 900 app (iFlex, manual setup)](docs/beds/okin-5a.md#m-firm-900), [Rize Contempo III app (iFlex, manual setup)](docs/beds/okin-5a.md#rize-contempo-iii), [Rize Clarity II app (iFlex, manual setup)](docs/beds/okin-5a.md#rize-clarity-ii), [Power Bob Ultra app (iFlex)](docs/beds/okin-5a.md#power-bob-ultra), [Jerome's C3 app (iFlex, manual setup)](docs/beds/okin-5a.md#jerome-c3), [Rize Aviada 2.5 app (manual setup)](docs/beds/okin-5a.md#rize-aviada) | Okimat, Lucid, CVB, Smartbed, Amada, DewertOkin, A H Beard, eShine, Hankook Gallery, JobsAI, Leva, Rize, Sealy, Simmons, Nectar, Resident, Symphony, Mattress Firm 900, iFlex, NORA_CON / NORACON, Sealy Posturematic, Elda BTH / MEGAMAT ([all DewertOkin brands](docs/beds/okin-nframe.md#dewertokin-brands)) |
| [Okin CST](docs/beds/okin-nframe.md#okin-cst) | [MFirm 900 - O app](docs/beds/okin-nframe.md#okin-cst), [Jordan's Sanctuary - O, Resident Adjustable Bed, Rize Aviada - O, POWER BOB ULTRA-O, Rize Contemporary III - O, Carefree, Rize Clarity II - O and Support 挺你 科技調整床 apps](docs/beds/okin-nframe.md#okin-cst), [Nectar Move](docs/beds/okin-nframe.md#okin-cst), [Rize Remedy II app](docs/beds/okin-nframe.md#rize-remedy-ii), [Independence app (Customatic Demo)](docs/beds/okin-nframe.md#independence-customatic-demo), [Okin CST controls without an app profile](docs/beds/okin-nframe.md#okin-cst) | Rize (Sanctuary, Aviada, Bob, Contempo, II Carefree, II Clarity), Resident, Mattress Firm 900-O, Power Bob, Nectar |
| [OKIN Smart Sleep](docs/beds/smart-sleep.md) | OKIN Smart Sleep (P1 and P2 beds) | OKIN |
| [Paramount](docs/beds/paramount.md) | [Bed Operation (ベッド操作)](docs/beds/paramount.md#bed-operation) | Paramount |
| [Personal Comfort / Instant Comfort](docs/beds/personal-comfort.md) | [Personal Comfort](docs/beds/personal-comfort.md) and [Instant Comfort](docs/beds/personal-comfort.md#instant-comfort) (ANM / RA air firmness, Malouf or Reverie base) | Personal Comfort, Instant Comfort |
| [Relax Motion](docs/beds/relax-motion.md) | Relax Motion | Model-dependent |
| [Remacro](docs/beds/remacro.md) | [Slumberland, The Brick and Jerome's apps](docs/beds/remacro.md) | Slumberland, The Brick, Jerome's |
| [Restonic app](docs/beds/restonic.md) | Prime, Lombar, Infinity | Restonic |
| [Reverie](docs/beds/reverie.md) | [Reverie Nightstand app (Protocol 110)](docs/beds/reverie.md#protocol-110-and-stk), [Reverie app (Protocol 108)](docs/beds/reverie.md#protocol-108), [Reverie Remote 1.2](docs/beds/reverie.md#reverie-remote-12), [Mattress1st Remote app (manual setup)](docs/beds/reverie.md#mattress1st-remote), [Reverie Pairlink (R510L / Harmoniq)](docs/beds/reverie-pairlink-sdk.md) | Reverie, Harmoniq |
| [Richmat](docs/beds/richmat.md) | [Aeroflex 1.1.0](docs/beds/richmat.md#aeroflex), [Aeroflex Bed (6BRM, A3RM, U3RM)](docs/beds/richmat.md#aeroflex-bed), [Aminach Control (SJRN)](docs/beds/richmat.md#aminach-control), [AW MOTION (SilentNight SN300/SN500, HighClare HC800)](docs/beds/richmat.md#aw-motion), [BedTech (newer app and older controls)](docs/beds/richmat.md#bedtech), [Bed Tech (older app and separate sleep receiver)](docs/beds/richmat.md#bed-tech), [Dorsal (CPRN, CORN, saved projects and Roomi)](docs/beds/richmat.md#dorsal--roomi), [ROOMI bed (S655 Plus)](docs/beds/richmat.md#roomi-bed-s655-plus), [Dream Sense Bed](docs/beds/richmat.md#dream-sense-bed), [ENSO Sleep Control (Enso 2)](docs/beds/richmat.md#enso-sleep-control), [eShine E6000](docs/beds/richmat.md#eshine), [FLEXX LINK (RFRN, S5RN, QSRN)](docs/beds/richmat.md#flexx-link), [Flexx Motion](docs/beds/richmat.md#flexx-motion), [Galaxy Bed Control](docs/beds/richmat.md#galaxy-bed-control), [Good Vibe Sleep and sleep sensor (RM- or HJ-)](docs/beds/richmat.md#good-vibe-sleep), [HJBed](docs/beds/richmat.md#hjbed), [Likimio (ABM10)](docs/beds/richmat.md#likimio), [Majestic Home](docs/beds/richmat.md#majestic-home), [MLILY Control and sleep sensors](docs/beds/richmat.md#mlily-control), [MLILY 1.0.3](docs/beds/richmat.md#mlily-103), [MLILY 3.1.1](docs/beds/richmat.md#mlily-311), [MLILY Remote](docs/beds/richmat.md#mlily-remote), [MLILY Supreme and HJ_Bed sleep receiver](docs/beds/richmat.md#mlily-supreme), [MotionFlex (Series 1, 2 and 3)](docs/beds/richmat.md#motionflex), [MUUEGM (ABF03, ABF07, NUPG400)](docs/beds/richmat.md#muuegm), [My Side (Deep Relax Smart)](docs/beds/richmat.md#my-side), [Nisco and HJ_Bed sleep receiver](docs/beds/richmat.md#nisco), [Nordic-Ergo (AFEG200, AFEG300)](docs/beds/richmat.md#nordic-ergo), [Okimiki (HCRN, IPRM, IQRM, KWRN)](docs/beds/richmat.md#okimiki), [Power Bob Base (Elite, Ultra, SH)](docs/beds/richmat.md#power-bob-base), [Purely Sleep (PS / BT / NXPS)](docs/beds/richmat.md#purely-sleep), [Saatva (Adjustable Base and Plus)](docs/beds/richmat.md#saatva), [Silk & Snow / S&S Base (CORE, ENHANCED, PREMIER)](docs/beds/richmat.md#silk--snow), [TOP CARE](docs/beds/richmat.md#top-care), [Ronco Motion (ECONOMY / PREMIUM)](docs/beds/richmat.md#ronco-motion), [Atlas Lift (Cama Lift)](docs/beds/richmat.md#atlas-lift), [Smart Base](docs/beds/richmat.md#smart-base), [Bedtech Bed Control (200IV2 / A8RM)](docs/beds/richmat.md#bedtech-bed-control), [Richmat Easy Rest (A8RM)](docs/beds/richmat.md#richmat-easy-rest), [Comfort Bed (ComfortCareBed)](docs/beds/richmat.md#comfort-bed), [BedSmart / X-Series](docs/beds/richmat.md#bedsmart--x-series), [AxisDrive Bed Control](docs/beds/richmat.md#axisdrive-bed-control), [Richmat app and Richmat app sleep sensor](docs/beds/richmat.md#richmat-420), [Garvee (CNRN)](docs/beds/richmat.md#garvee), [Sven & Son (Classic, Harmony, Bliss, Platinum)](docs/beds/richmat.md#sven--son), [SVEN & SON 2.0.1](docs/beds/richmat.md#sven--son-201), [Richmat remotes and SVEN & SON app](docs/beds/richmat.md#richmat-remotes), [Home Zone Adjustable](docs/beds/richmat.md#home-zone-adjustable), [Innova Control](docs/beds/richmat.md#innova-control), [SleepFunction Bed Control](docs/beds/richmat.md#sleepfunction-bed-control), [Richmat / RMControl app](docs/beds/richmat.md#rmcontrol), [Luuna + (Rise, Rise Pro, Rise Pro Light)](docs/beds/richmat.md#luuna-), [SleepEvolution and the newer W.Silver Products app](docs/beds/richmat.md#sleepevolution--wsilver-products-3x), [Thrive Sleep (Cool flow, Level 5, Eco Comfort)](docs/beds/richmat.md#thrive-sleep), [Super Colchones (AFEG302, AFEG350)](docs/beds/richmat.md#super-colchones), [SonicSleep / 소닉슬립 (IQRM)](docs/beds/richmat.md#sonicsleep), [Lunio Smart+](docs/beds/richmat.md#lunio-smart), [Revive Control, Best Mattress, Blvd Home, HARMONY and Idealbed](docs/beds/richmat.md#richmat-mh-apps), [Thomas Cole Sleep](docs/beds/richmat.md#thomas-cole-sleep), [RUF Betten (Motor 2), W.Silver Products, AMERICANSTAR, Bailey's Bed Control and TX apps, and the W.Silver / AMERICANSTAR / Bailey / TX separate sleep receiver](docs/beds/ruf-richmat-apps.md), [Avocado Eco Base, CoasterSleep, Forty Winks, Milemont and Superior](docs/beds/richmat.md#classic-richmat-apps), [Dynasty DM9000](docs/beds/richmat.md#dynasty-dm9000), [Jerome's Adjustable Base](docs/beds/richmat.md#jeromes-adjustable-base), [Jerome's power base](docs/beds/richmat.md#jeromes-power-base), [Luuna Rise and Power Cool Sleep System](docs/beds/richmat.md#luuna-rise--power-cool), [Base Remote](docs/beds/richmat.md#base-remote), [Maxprime](docs/beds/richmat.md#maxprime), [Dreamlab Control](docs/beds/richmat.md#dreamlab-control), [TSS Remote](docs/beds/richmat.md#tss-remote), [Lady Americana, ACAA, STA Homecare and Zero Gravity](docs/beds/richmat.md#lady-americana--acaa--sta-homecare--zero-gravity-family), [ZERO G (Remfit)](docs/beds/richmat.md#zero-g-remfit), [Posh+ Lavish](docs/beds/richmat.md#posh-lavish) | Aeroflex, Aminach, Avocado, BedTech, Casper, Dorsal, Dream Sense, ENSO Sleep, eShine, Good Vibe Sleep, HighClare, HJBed, Jerome's, Likimio, Luuna, Majestic Home, MLILY, MotionFlex, MUUEGM, My Side, Nisco, Nordic-Ergo, Okimiki, Power Bob, Roomi, Saatva, SilentNight, Silk & Snow, Star International, Super Colchones, Sven & Son |
| [Sealy Smart Life China](docs/beds/sealy-smart-life.md) | Sealy Smart Life China direct Bluetooth | KSPSBED and KSSLBED receivers selected in the app |
| [SHUS](docs/beds/shus.md) | SHUS Android app, mattress heat and firmness | SHUS receivers |
| [Sleep Assist](docs/beds/sleep-assistant.md) | [Sleep Assist, Old Version](docs/beds/sleep-assistant.md), [ErgoSportive subset](docs/beds/sleep-assistant.md#ergosportive-subset), [ErgoGuest](docs/beds/sleep-assistant.md#ergoguest), [Smart Life Base](docs/beds/sleep-assistant.md#smart-life-base), [Wellness Retreat](docs/beds/sleep-assistant.md#wellness-retreat), [Softide 1.2.4](docs/beds/sleep-assistant.md#softide), [Softide 3.3.5](docs/beds/sleep-assistant.md#softide-335) | Receiver compatibility depends on the app; ErgoGuest requires a known-compatible receiver; Softide 3.3.5 offers 58 model IDs with controls listed in the guide |
| [Sleep Assist Pro](docs/beds/sleep-assist-pro.md) | [Sleep Assist Pro](docs/beds/sleep-assist-pro.md) | Base-i4/i5, KSBT, KSWF, KSPSBED and KSSLBED receivers selected in the app |
| [Sleep Number](docs/beds/sleep_number.md) | [SleepIQ app, Sleep Number Fuzion (Climate 360, FlexFit, FlexFit Smart)](docs/beds/sleep_number.md#fuzion--climate-360--flexfit), [Sleep Number older base (i8, 360 FlexFit 2)](docs/beds/sleep_number.md#bam--mcr-older-i8--360-flexfit-2) | Sleep Number |
| [SleepSpa S9000AI](docs/beds/sleepstar.md) | [SleepSpa S9000AI (SLEEPSTAR)](docs/beds/sleepstar.md) | SleepSpa |
| [Sleepy's Elite](docs/beds/sleepys.md) | [MFRM Sleepy's Elite app](docs/beds/sleepys.md#explicit-sleepys-elite-app-profile), [Sleepy's Elite BOX25 (STAR) receiver](docs/beds/sleepys.md#box25-protocol-nordic-uart), [Sleepy's Elite BOX15 and BOX24 receivers](docs/beds/sleepys.md#protocol-variants) | Sleepy's, Mattress Firm |
| [Smart Comfort seats](docs/beds/smart-comfort.md) | [Smart Comfort by SYNARGY](docs/beds/smart-comfort.md#synargy), [Smart Comfort (SYNERGY)](docs/beds/smart-comfort.md#synergy) | SYNARGY, Smart Comfort reclining seats |
| [Smart Zone Bed](docs/beds/smart-zone-bed.md) | Smart Zone Bed pressure controls and readings | 2ZONE, iZONE, 6ZONE |
| [SmartBed](docs/beds/smartbed.md) | SmartBed app: CB, Standard, Dacheng, CB24, CB27, CB24AB, CB1221 and CB27New receivers, and the 126 and 265 headboards | OKIN, Amada, Lucid L600 |
| [Snore Monitor](docs/beds/onlysnore.md) | Snore Monitor | OKIN |
| [Softide BLE remotes](docs/beds/softide-eebb.md) | [Luxury 2.0 Remote, Softide BLE H and Softide BLE M](docs/beds/softide-eebb.md#choosing-a-profile) | Select the matching app manually |
| [Solace](docs/beds/ff_frame.md) | [Solace remotes and the HomeKobo, Sealy MotionFlex and Sweet Night apps](docs/beds/ff_frame.md#solace-name-routes), [Woosa Sleep app](docs/beds/ff_frame.md#woosa-sleep), [Sophie app](docs/beds/ff_frame.md#sophie), [Sleep Sophie app](docs/beds/ff_frame.md#sleep-sophie), [Sealy FlexiRest app](docs/beds/ff_frame.md#sealy-flexirest), [BedSense app](docs/beds/ff_frame.md#bedsense), [Adjustable bed 8.0 app (QMS / Tri-mix)](docs/beds/ff_frame.md#adjustable-bed-80), [Motion Bed app](docs/beds/ff_frame.md#motion-bed), [ELECTROBED app](docs/beds/ff_frame.md#electrobed-s3-4) | Solace, Sealy, Woosa |
| [StarCode](docs/beds/okin-nframe.md#adjustablem5x4) | [AdjustableM5X4](docs/beds/okin-nframe.md#adjustablem5x4), [AdjustableM5X5](docs/beds/starcode-m5x5.md), [Adjustable Comfort M1X12](docs/beds/starcode-m1x12.md) | StarCode |
| [Stareep](docs/beds/stareep.md) | Stareep apps 1.0.6 and 1.1.0, standalone R3 and S3 motor bases and MI 70 temperature control (manual setup) | Stareep |
| [SUTA](docs/beds/suta.md) | [SUTA Smart Home](docs/beds/suta.md), [trueMotion](docs/beds/suta.md#truemotion), [King Koil (SUTA)](docs/beds/suta.md#king-koil-suta), [Zinus智能 M666](docs/beds/suta.md#zinus-m666) | SUTA, King Koil, Zinus |
| [Taly Sleep](docs/beds/taly.md) | Taly frames, Trimix hubs and air chambers, Sealy Trial A12, and Taly temperature units | Taly Sleep, Sealy |
| [Tempur Sleeptracker-AI](docs/beds/sleeptracker.md) | [Tempur Sleeptracker-AI processor (TEMPUR-Ergo ProSmart / ProSmart Air, ActiveBreeze)](docs/beds/sleeptracker.md) | Tempur |
| [TiMOTION AHF](docs/beds/timotion-ahf.md) | [TiMOTION AHF](docs/beds/timotion-ahf.md) | TiMOTION |
| [TSI RFP](docs/beds/tsi-rfp.md) | GOOD, GOOD+, BETTER, BEST and BEST+ layouts in TSI RFP 1.0.3 | TSI RFP |
| [Vibradorm](docs/beds/vibradorm.md) | [Vibradorm remotes](docs/beds/vibradorm.md), [VMAT](docs/beds/vibradorm.md#vmat), [Froli Control](docs/beds/vibradorm.md#froli-control), [Caresse Diamant and Werkmeister](docs/beds/vibradorm.md#caresse-and-werkmeister), [V-MAT Basic (CBI / XT-Box)](docs/beds/vibradorm.md#v-mat-basic), [Lattoflex app](docs/beds/vibradorm.md#lattoflex) | Vibradorm, Caresse, Werkmeister, Lattoflex |
| [Vindö](docs/beds/vindo.md) | Vindö app, Carpe Diem Beds | Carpe Diem Beds |
| [Zinus智能](docs/beds/zinus.md) | Zinus智能 B800 / B900 app controls | Zinus |

When setup asks for an app, model or remote, choose the one supplied with your
bed. A family groups apps that setup asks about together; their commands are
not interchangeable.

**Have one of these?** [Let us know](https://github.com/kristofferR/ha-adjustable-bed/issues) how well it works!

Some brands use more than one family. Let setup detect the bed, or look up the
brand in the [brand lookup](docs/SUPPORTED_ACTUATORS.md).

## Will This Work With My Bed?

**Just try it!** Install the integration, add your bed and pick the app or
remote you use. Home Assistant usually discovers the bed and suggests its
family; you confirm the app.

**Not discovered, or not sure which app?** Look up the brand on the base in the
[brand lookup](docs/SUPPORTED_ACTUATORS.md), then add the bed with **Set up by
app or remote**.

**Still stuck?** [Request bed support](https://github.com/kristofferR/ha-adjustable-bed/issues/new?template=new-bed-support.yml) with your bed brand/model and we'll help!

**Other beds:** [Eight Sleep](https://github.com/lukas-clarke/eight_sleep) has its own integration.

**WiFi and cloud-based beds [won't be supported](https://github.com/kristofferR/ha-adjustable-bed/issues/167).** This is a Bluetooth-only integration, for the reasons stated in the link.

## Installation

Requires **Home Assistant 2026.11.0 or newer**.

### Marketplace (Recommended)

1. Open **Settings > Marketplace** in Home Assistant
2. Search for "Adjustable Bed" and open it
3. Select **Install**, check the version and select **Install** again
4. Restart Home Assistant

Upgrading from 4.x to v5? Read the [v5 breaking changes](docs/V5_BREAKING_CHANGES.md)
first. v5 migrates your config entries, and **a Home Assistant backup taken
before the upgrade is the only way back to 4.x**.

### Installed through HACS?

Home Assistant 2026.11 replaces HACS with the Marketplace and moves what HACS
installed into it, so Adjustable Bed keeps working and gets its updates from
**Settings > Marketplace**.

### Manual

Download the latest
[release archive](https://github.com/kristofferR/ha-adjustable-bed/releases)
(betas are marked as pre-releases). Copy `custom_components/adjustable_bed` to your
`config/custom_components/` directory and restart. The committed frontend bundle
is included; an end-user installation does not require Bun or a frontend build.

## Configuration

Your bed should auto-discover via Bluetooth. If not:

1. Go to **Settings > Devices & services > Add Integration**
2. Search for "Adjustable Bed"
3. Choose **Set up by app or remote**, or **Pick any Bluetooth device**

Setup asks which app or remote controls the bed, then that app's own questions,
such as a layout or handset ID. The final settings come last. See
[Initial Setup](docs/CONFIGURATION.md#initial-setup) for the whole journey.

To adjust settings after setup, open the entry under **Settings > Devices &
services > Adjustable Bed**, select **Configure** (the gear icon), then
**Change settings**.
To change the bed type, app or layout, use **Reconfigure** in the entry's
three-dot menu; see [Changing the bed type, app or layout](docs/CONFIGURATION.md#changing-the-bed-type-app-or-layout-of-an-existing-bed).

<details>
<summary><b>Quick reference</b></summary>

| Setting | Description |
|---------|-------------|
| App or remote | Asked first. It decides the commands, layout and features. Change it later with **Reconfigure** |
| App questions | The layout, product, handset ID or remote style the app shows |
| Name, Bluetooth adapter | The entry's name, and a preferred adapter or proxy. Home Assistant may still reroute |
| Bluetooth connection | Release right after each command, stay connected for a while (with its seconds), or always stay connected |
| Motor count, massage | Asked only when the app or remote does not set them |
| Bed-specific fields | Fields one bed type needs, such as a PIN |
| Advanced: bed model or remote | For a bed type with several models or remotes. An app sets its own |
| Movement per tap | How many times a tap repeats its command |
| Read bed position | Turn it off if reading the position stops the physical remote from working |
| Estimated positions | Calibrate travel-time estimates on beds without position feedback |

See the [Configuration Guide](docs/CONFIGURATION.md) for all options.

</details>

## Dashboard Card

The integration ships a native Lovelace card, **Adjustable Bed Card**. It loads
automatically and shows only the controls your bed has: positions, presets,
memory, lighting, massage, climate and connection. Paired beds get Left, Both
sides and Right, and compact room cards give a glance or quick actions.

To add it, edit a dashboard, select **Add Card** and search for
**Adjustable Bed**. Or in YAML:

```yaml
type: custom:adjustable-bed-card
device_id: <your bed device>
```

The [Dashboard Card guide](docs/DASHBOARD_CARD.md) covers holds and tap to
move, paired beds, compact cards, the editor and every YAML option.

## Bluetooth Setup

Works with Home Assistant's native Bluetooth:
- **Local adapter** on your HA host
- **[ESPHome Bluetooth Proxy](https://esphome.io/components/bluetooth_proxy.html)** for extended range

See the [Connection Guide](docs/CONNECTION_GUIDE.md) for setup help.

## Contributing

**We'd love your help!** This integration is actively developed and we're especially looking for:

- **Testers** - Own a bed we haven't fully tested? Your feedback is invaluable
- **Bug reports** - Found something wrong? [Open an issue](https://github.com/kristofferR/ha-adjustable-bed/issues)
- **Code contributions** - PRs welcome!

See the [developer documentation](docs/README.md#development-and-validation)
for environment setup, validation, architecture, and the APK Protocol Audit workflow.

## Credits

Massive thanks to the [smartbed-mqtt](https://github.com/richardhopton/smartbed-mqtt) developers for their pioneering work reverse-engineering bed protocols!

<details>
<summary><b>Migrating from smartbed-mqtt?</b></summary>

This integration replaces smartbed-mqtt with several advantages:
- Uses Home Assistant's native Bluetooth (no ESPHome API issues)
- Works seamlessly with ESPHome Bluetooth proxies
- No MQTT broker required
- Native HA entities

To migrate: Install this integration, configure your bed, verify it works, then remove smartbed-mqtt.

</details>

## License

MIT License - see [LICENSE](LICENSE) for details.
