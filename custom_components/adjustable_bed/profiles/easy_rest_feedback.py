"""Receiver-specific notifications decoded by Easy Rest's bedding controllers."""

from .easy_rest import AlarmStatus, BedStatus, Receiver, advanced_cb254202, timer_bucket


def _normal_alarm(data: bytes, start: int) -> AlarmStatus:
    return {
        "repeat_mask": data[start],
        "wake_code": data[start + 1],
        "hour": data[start + 2],
        "minute": data[start + 3],
        "enabled": data[start + 5] > 0,
    }


def _advanced_alarm(data: bytes, start: int) -> dict[str, object]:
    return {
        "repeat_mask": data[start], "preset": data[start + 1],
        "light": data[start + 2], "sonic_massage": data[start + 3],
        "normal_massage": data[start + 5], "wake_duration": data[start + 6],
        "hour": data[start + 7], "minute": data[start + 8], "enabled": data[start + 10] > 0,
    }


def cb25_feedback(
    receiver: Receiver, version: int, data: bytes, *, duplicate_base: bool = False,
) -> BedStatus:
    if len(data) >= 11 and data.startswith(b"\xa5\x0d"):
        if duplicate_base:
            return {}
        return {"motor_progress": tuple(min(data[i], 100) for i in (4, 6, 8, 10, 5, 7))}
    if len(data) >= 20 and data.startswith(b"\xa5\x0b"):
        report: BedStatus = {"sonic_massage": {
            "head_intensity": data[11] & 0x0F, "foot_intensity": data[11] >> 4,
            "timer": int.from_bytes(data[9:11], "big"), "mode": data[6] >> 4,
            "frequency_flag": bool(data[8] & 0x0F), "profile_code": data[12],
        }}
        if duplicate_base:
            return report
        seconds = int.from_bytes(data[4:6], "big")
        head, foot = data[7] & 0x0F, data[7] >> 4
        color = data[14] & 0x0F
        rgb: dict[str, object] = {
            "on": color > 0, "color_index": color,
            "brightness": data[14] >> 4, "mode": data[15] >> 4,
        }
        if color > 7:
            rgb["rgb"] = tuple(data[16:19])
        report.update({
            "massage_seconds": seconds,
            "massage": {
                "timer_index": timer_bucket(seconds), "working": bool(head or foot),
                "mode": data[6] & 0x0F, "head_intensity": head, "foot_intensity": foot,
            },
            "rgb_light": rgb,
        })
        return report
    if data.startswith(b"\xa5\x0c"):
        report: BedStatus = {}
        if receiver.normal_alarm and len(data) >= 17:
            slots = {slot: _normal_alarm(data, start) for slot, start in enumerate((4, 11))}
            report.update(alarm=slots[0], alarm_slots=slots)
        if len(data) >= 25 and (not receiver.normal_alarm or advanced_cb254202(receiver, version)):
            report["advanced_alarms"] = tuple(_advanced_alarm(data, start) for start in (3, 14))
        return report
    if receiver == Receiver.J47 and len(data) >= 6 and data.startswith(b"\x5a\xbc\x10"):
        return {"box_model_code": data[3]}
    if receiver == Receiver.KNEADING and len(data) >= 8 and data.startswith(b"\xa5\x0f"):
        return {"kneading": {
            "head_active": data[3] == 1, "foot_active": data[4] == 1,
            "mode": min(data[5], 2), "channel_values": tuple(data[6:8]),
        }}
    return {}


def cb37_feedback(data: bytes) -> BedStatus:
    match data[3:5]:
        case b"\x03\x81" if len(data) >= 15:
            slot = data[6]
            alarm: AlarmStatus = {
                "repeat_mask": data[7], "hour": data[10],
                "minute": data[11], "enabled": data[9] == 1,
            }
            report: BedStatus = {"alarm_slots": {slot: alarm}}
            if slot == 0:
                report["alarm"] = alarm
            return report
        case b"\x05\x82" if len(data) >= 19:
            return {"software_version": data[6:19].decode("latin-1").strip()}
        case b"\x05\x81" if len(data) >= 20:
            page = data[7]
            configuration: dict[str, int | str] = {"frame": data.hex()}
            if page in (0, 1):
                configuration.update(
                    motor_mask=data[8], motor_type_mask=data[9], soft_start_mask=data[10],
                    massage_count=data[11] & 0x0F, alarm_count=data[11] >> 4,
                    light_type_code=data[12] & 3,
                )
            return {"configuration_pages": {page: configuration}}
        case b"\x01\x03" if len(data) >= 7:
            return {"memory_confirmed_code": data[6]}
        case b"\x02\x81" if len(data) >= 7:
            return {"massage_on": data[6] != 0}
        case b"\x04\x81" if len(data) >= 12:
            match data[6]:
                case 0:
                    return {"rgb_light": {"on": data[7] == 1, "mode": 0}}
                case 2:
                    return {"rgb_light": {"on": True, "mode": 1, "color_index": data[7]}}
                case 3:
                    return {"rgb_light": {
                        "on": True, "mode": 1, "rgb": tuple(data[8:11]), "brightness": data[11],
                    }}
    return {}
