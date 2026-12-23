"""Frozen Stareep transmissions and constructed parser fixtures."""

FI_MOTION = {
    "head_up": "ffffffff050000000116c0",
    "head_down": "ffffffff050000000256c1",
    "back_up": "ffffffff05000000039701",
    "back_down": "ffffffff0500000004d6c3",
    "waist_up": "ffffffff050000000d16c5",
    "waist_down": "ffffffff050000000e56c4",
    "legs_up": "ffffffff05000000065702",
    "legs_down": "ffffffff050000000796c2",
}
FI_LIGHT = (
    "ffffffff050000002396d9",
    "ffffffff05000001239749",
    "ffffffff050000022397b9",
    "ffffffff05000003239629",
    "ffffffff05000004239419",
    "ffffffff05000005239589",
    "ffffffff05000006239579",
    "ffffffff050000072394e9",
    "ffffffff05000008239119",
    "ffffffff05000009239089",
    "ffffffff0500000a239079",
)
FI_OTHER = {
    "FI_STOP": "ffffffff0500000000d700",
    "FI_FLAT": "ffffffff0500000008d6c6",
    "FI_ZERO_G": "ffffffff0500000a0911a6",
    "FI_LIGHT_ON": "ffffffff050000001916ca",
    "FI_LIGHT_OFF": "ffffffff050000004b9737",
    "FI_LIGHT_QUERY": "ffffffff050005ff23c728",
    "FI_CHILD_LOCK_QUERY": "ffffffff0500050f0cc2f4",
    "FI_SNORE_QUERY": "ffffffff01002c11ff0000000000003905",
}

MI_MOTION = (
    (
        "aa1015d46d82c21ca1acb0d18d50d169bfd68c470a",
        "aa1015d1579a2219eb2d9f965fbd2943261b4ea27e",
        "aa10152044fa29303b5eab606983c2fa574b961f70",
    ),
    (
        "aa101573b9f683270a309c91234866afdd33c242de",
        "aa101526d5cc46f6ed22ed15bc9a98035e8b9f6218",
        "aa1015b14c8d714607ef68817c709359e5cf47ca90",
    ),
)
MI_PRESETS = {
    1: "aa1015a61bca0d1b705cf6f5f63628d33269189729",
    9: "aa1015da7b2c5f6cb0d1a0b3c18a16ad243accca71",
    13: "aa1015eba9c8e80de661fe1c3fce9f1688963256ad",
    6: "aa1015515c980edb57749030429924b83c313a87ef",
    3: "aa1015ac3df6a422f160e05032667f1b293d0fc7bc",
    5: "aa1015e353c9f73c7505aa3a0e7e46ad6fc9e44bb4",
}
MI_QUERY = "aa101580e9f2124d61e6ab1e97f472fc3e54acd8c3"
MI_STRETCH_STOP = "aa10152ae7dbdf4b12ef87c1053500063a455e091d"
MI_STRETCH_RAISE = "aa101524b5ec216a559f0b7bd1bb870001910f60a7"
MI_STRETCH_FLAT = "aa1015ef2e66cd22895401b6387d50f80ba38ca096"
MI30_NIGHT_OFF = "aa1015977f1e93c7b3f067bbf2336b8c518dfece29"
MI30_NIGHT_73_4H = "aa10155ce0eabd7ad06a5e4df5fe4b3b6c06b12550"
MI30_NIGHT_OFF_REPORT = "aa1015cafe8ab514d3a4b9f21685cf6b7dae92da23"
# AC on, brightness 0, 1, or 73, and the app's 15-minute default duration.
MI30_NIGHT_STOCK_FIRST_ON = "aa101514f95bc69b1039fe710f05a8958617b0138e"
MI30_NIGHT_MIN_ON = "aa10158f74f9977bf67a1550283cea1c6e074a59c2"
MI30_NIGHT_73_15M = "aa10157d2ac158496a10da5b7fa7ad8adb0c5b1397"
MI70_QUERY = "aa1015126790ed422dcb46337d45513b7f57d989a9"
MI70_LEFT_ON = "aa1015201b7391161567ee00c0485625b43f2bd273"
MI70_RIGHT_OFF = "aa1015b2920941a53ba5d457b474c5298bd5916905"
MI70_LEFT_16 = "aa101597a8ca920c3bb0bfb2d82e4b8f2c652d44e8"
MI70_RIGHT_32_9 = "aa1015d9754ffe6527f2edf9701445f4b6c2664b63"
MI70_REPORT = "aa1025f54c325faf89de542d12a32b6b8ebc81caa2dc43f57c585f622d8d47da1f91d4f9fd"

FI_STRETCH_RAISE = (
    "ffffffff0100161455022800000000000000a604",
    "ffffffff0100161455032300000000000000a204",
)
FI_STRETCH_FLAT = (
    "ffffffff01001614550200000000000000007e04",
    "ffffffff01001614550300000000000000007f04",
)
FI_STRETCH_EXTRA_START = (
    "ffffffff01001614550404000000000000008404",
    "ffffffff01001614550100000000000000007d04",
)
FI_STRETCH_EXTRA_END = (
    "ffffffff01001614550400000000000000008004",
    "ffffffff01001614550100000000000000007d04",
)
FI_SENSOR_ON = "ffffffff0100390c00014304"
FI_SENSOR_OFF = "ffffffff0100390c00004204"
FI_SENSOR_QUERY = "ffffffff01003a0c0f005204"
FI_MASSAGE_QUERY = "ffffffff01001c14040000000000000000003104"
FI_MASSAGE_FORCE = (
    (
        "ffffffff050000004f96f4",
        "ffffffff0500000050d73c",
        "ffffffff050000005116fc",
        "ffffffff050000005256fd",
    ),
    (
        "ffffffff0500000053973d",
        "ffffffff0500000054d6ff",
        "ffffffff0500000055173f",
        "ffffffff0500000056573e",
    ),
)
FI_MASSAGE_FREQUENCY = (
    "ffffffff050000005796fe",
    "ffffffff0500000058d6fa",
    "ffffffff0500000059173a",
    "ffffffff050000005a573b",
)
FI_MASSAGE_TIMERS = ("ffffffff050000001656ce", "ffffffff0500000017970e", "ffffffff0500000018d70a")

# Frozen Stareep 1.1.0 follow-up values.
FI_FIRMWARE_QUERY = "ffffffff0100f10b00f904"
FI_RATE_QUERY = "ffffffff01001d140a0000000000000000003804"
FI_RATE_WRITES = (
    "ffffffff01001d146f0000000000000000009d04",
    "ffffffff01001d146f0001000000000000009e04",
    "ffffffff01001d146f0002000000000000009f04",
)
FI_FLEXIBLE_STAND = (
    "ffffffff01001614550300000000000000007f04",
    "ffffffff01001614550400000000000000008004",
    "ffffffff01001614550100000000000000007d04",
    "ffffffff0100161455021e000000000000009c04",
    "ffffffff0100161455022800000000000000a604",
    "ffffffff0100161455023200000000000000b004",
)
FI_BLIND_BOX = (
    "ffffffff01001614550214000000000000009204",
    "ffffffff0100161455030f000000000000008e04",
)
FI_WAKE_ALARM = (
    "ffffffff0100021301071e0000000300013c04",
    "ffffffff0100021301071e0000000300003b04",
    "ffffffff01000213a1071e000000030001dc04",
)
MI_LULLABY = {
    "on": "aa1015636c64dfa6cdabb0c6ffa77d69c3fd8dd880",
    "off": "aa1015b1a0e1ee14ebe9c5e8a75be12a743760551f",
    "standard": "aa10151035391b2a8b4f5f7d90e1c8037cdd5f003b",
    "start_12": "aa1015c1265a4cda44abf3b0e9eab8e4b3e1eeb29d",
    "end_10": "aa1015164bb642880980c7533af7d6f65228247f05",
    "max_80_min_25": "aa10157626860d2d7c55776e9337945d22d8d643b3",
    "min_25": "aa10151558f7634cff2170bc0efd1af757a1afe697",
}

# The S3 Ultra night-light settings and MI 70 targets whose frame the app's sender shortens,
# with both bytes of the checksum and every cipher byte kept.
MI_WHOLE_NIGHT_LIGHT = (
    (9, "1 hour", "aa1015f604bca4655b41cd66966757617b503c5a00"),
    (24, "4 hours", "aa101500edf4a0abf9da5adec9416710a312096583"),
    (42, "8 hours", "aa1015a800314f2c70a397f7aaeb52175f371dec00"),
    (44, "1 hour", "aa1015a6e32f1c31f41c40a57a4bf01fd8926d7000"),
    (49, "2 hours", "aa101508dde4d7441c940990ff7242bcce3a431800"),
    (60, "2 hours", "aa1015b380c6ce72ac5bb873499b2426d72edc9200"),
    (87, "3 hours", "aa1015ad0d8111a17f9bfd8226670f3a34c093cb00"),
    (88, "3 hours", "aa101505c0d8958cc9640bd4da231218da7d9def00"),
)
MI_WHOLE_RIGHT_TARGET = (
    (17.6, "aa1015d4e987e7be81df17e64dd71613428bdd1000"),
    (37.7, "aa101563bef0e245e2198c4a18b8f00930d8e47200"),
)

# Synthetic opcode 50 values as the apps' own senders write them. The first is whole, the
# second a byte short and the last two have a wrong checksum.
MI_SHORT_FORMAT = (
    ("500004", "aa1015c0432b6b1ea166be2521904dfc5fe45cd904"),
    ("500107", "aa10142a61fa74855b7102c6d72d826b2bd36de6"),
    ("500167", "aa10151a0e30ea0399f29c91e7c24f3188e93e0008"),
    ("501006", "aa1015a10b67a9dbfafdf7fdffc475fd4365c4000b"),
)

# Synthetic notifications encrypted independently from the app's TLV parser.
MI_BASE_PRESENT = "aa1015373063b281af3bbec0f3e3978934b0364c14"  # 07 06 81 01 01 00 00
MI_BASE_REPORT_53 = "aa1015f24ee35c5faf8d9c8f522e5606fe7ee9423c"  # 07 06 53 01 01 00 00
MI_BASE_ABSENT = "aa101527f1577420ae279b4b51dc24bef35560df95"  # 07 06 81 01 00 00 00
MI_BASE_SHORT = "aa1015b31d5522eacb363fa61312576e0e9cbe3e28"  # 06 05 81 01 01 00
MI_BASE_INVALID_TLV = "aa10152d39aa8745bc233fcfcba900c1591f71f6ed"  # 09 06 81 01 01 00 00 05 34
MI_OTHER_OPCODE = "aa101554127baf7e6c1804e62fa80e4c458e791c5a"  # 07 06 34 01 01 00 00

# A124 confirms the shared FI motion, STOP, flat, Zero gravity and night-light
# literals above. Its other FI transmit vectors follow; 1.0.6 and 1.1.0 ship the
# same FI module, so both app choices send them.
FI_106_STARTUP = (
    "ffffffff01001c14040000000000000000003104",
    "ffffffff050005ff23c728",
)
FI_106_TV = "ffffffff0500000a0511a3"
FI_106_ANTI_SNORE = "ffffffff0500000a0f91a4"
FI_106_BUTTONS = {
    "stareep_fi_cradle_sleep": "ffffffff050000006a572f",
    "stareep_fi_assist_standing": "ffffffff0500000028d71e",
    "stareep_fi_reading": "ffffffff0500000048d736",
    "stareep_fi_waist_care": "ffffffff050000004e5734",
}
FI_106_QUERIES = ("ffffffff0100f10b00f904", FI_OTHER["FI_CHILD_LOCK_QUERY"])
FI_106_MASSAGE_FORCE = {
    "head": ("ffffffff0500000050d73c", "ffffffff050000005116fc", "ffffffff050000005256fd"),
    "foot": ("ffffffff0500000054d6ff", "ffffffff0500000055173f", "ffffffff0500000056573e"),
}
FI_106_LEG_ELEVATION = (
    "ffffffff01001614550208000000000000008604",
    "ffffffff0100161455032800000000000000a704",
)

# A124's MI set includes builder-only and synthetic parser examples.
MI_106_VECTORS = (
    (("9201ffffff",), "aa1015d1579a2219eb2d9f965fbd2943261b4ea27e"),
    (("9202ffffff",), "aa10152044fa29303b5eab606983c2fa574b961f70"),
    (("9200ffffff",), "aa1015d46d82c21ca1acb0d18d50d169bfd68c470a"),
    (("92ff01ffff",), "aa101526d5cc46f6ed22ed15bc9a98035e8b9f6218"),
    (("92ff02ffff",), "aa1015b14c8d714607ef68817c709359e5cf47ca90"),
    (("92ff00ffff",), "aa101573b9f683270a309c91234866afdd33c242de"),
    (("92ffff01ff",), "aa1015630a2363faeaf94660abe601b2a29b9c7b81"),
    (("92ffff02ff",), "aa1015f0c80fa4653607417afd21bc5dc3c186255c"),
    (("92ffff00ff",), "aa1015d1efdb732295b61c0a220be1fb7e1f1118b3"),
    (("92ffffff01",), "aa101529f2fabd8f9a642dbe4a9fbd1549aeca8d17"),
    (("92ffffff02",), "aa1015b1e71dc31695824f214fa19d4e3291a56c9d"),
    (("92ffffff00",), "aa1015991357d4df461f5703b81f1b378686cafcac"),
    (("9200000000",), "aa10152ae7dbdf4b12ef87c1053500063a455e091d"),
    (("5301ff",), "aa1015a61bca0d1b705cf6f5f63628d33269189729"),
    (("5303ff",), "aa1015ac3df6a422f160e05032667f1b293d0fc7bc"),
    (("5305ff",), "aa1015e353c9f73c7505aa3a0e7e46ad6fc9e44bb4"),
    (("5306ff",), "aa1015515c980edb57749030429924b83c313a87ef"),
    (("5309ff",), "aa1015da7b2c5f6cb0d1a0b3c18a16ad243accca71"),
    (("530dff",), "aa1015eba9c8e80de661fe1c3fce9f1688963256ad"),
    (("180b06ffff0808",), "aa1015026ad3ee030e6aeb0def7c976d846f022e43"),
    (("180000ffff0808",), "aa1015117b279acdd7ce48864b898c20e51413496b"),
    (("3400", "3500"), "aa101580e9f2124d61e6ab1e97f472fc3e54acd8c3"),
    (("68ff11ff", "69ff11ff"), "aa10156861493c78577f80ec94d005b2a57402ec10"),
    (("68ff12ff", "69ff12ff"), "aa1015802dc0974466c6cafd3297d829fa15961d58"),
    (("5301020304",), "aa101533f5ab1873c877b45a5037855e99632ebdbe"),
)
