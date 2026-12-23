"""Generic motor and preset probes that every mattress refuses."""

BASE_PROBES = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}
