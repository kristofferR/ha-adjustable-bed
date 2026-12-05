"""Luna Okin's length-counted command route and connection-scoped feedback."""

from ...codec import langjue as codec
from ...codec.langjue import Op
from ...controller_state import StateKey
from ...profiles import luna as app
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from ..entity_specs import ControllerStateBinarySensorSpec, ControllerStateSensorSpec
from .frames import LunaFrameController
from .transport import Link

LIGHT: StateKey[bool | None] = UNDER_BED_LIGHTS_ON
MASSAGE_MINUTES = StateKey[int | None]("luna_massage_minutes")


class LunaOkinController(LunaFrameController):
    presets = app.OKIN_PRESETS

    def __init__(self, coordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self._motors = app.OKIN_MOTORS
        self._parser = codec.PayloadNotifications()

    async def _startup(self, link: Link) -> None:
        import asyncio

        for delay, frame in app.OKIN_STARTUP:
            await self._send(link, frame, asyncio.Event(), track=False, delay_ms=delay)

    def _heartbeat_frame(self) -> bytes:
        return app.OKIN_STARTUP[1][1]

    def _motor_frames(self, control: str) -> tuple[bytes, bytes]:
        axis, direction = control.rsplit("_", 1)
        command = 0x85 if direction == "up" else 0x68
        pair = bytes((command, codec.NEUTRAL) if axis == "back" else (codec.NEUTRAL, command))
        return codec.payload_motion(self._motors, pair), codec.payload_motion(self._motors)

    def _always_release(self, elapsed_ms: float) -> bool:
        return elapsed_ms >= app.OKIN_STOP_AFTER_MS

    @property
    def memory_slot_count(self) -> int:
        return len(app.OKIN_MEMORY)

    async def _preset(self, name: str) -> None:
        if (mode := app.OKIN_PRESETS.get(name)) is None:
            raise self.not_supported("Preset")
        await self.write_command(codec.preset(mode))

    async def _memory(self, slot: int, *, save: bool) -> None:
        await self.write_command(codec.preset(app.OKIN_MEMORY[slot - 1], save=save))

    def _receive(self, link: Link, payload: bytes) -> None:
        self.forward_raw_notification(link.rx.uuid if link.rx else link.tx.uuid, payload)
        for reply in self._parser.feed(payload):
            data = reply.payload
            if not data:
                continue
            match reply.op:
                case Op.HANDSHAKE:
                    count = data[0] or (data[1] if len(data) > 1 else 0)
                    if 0 < count < 255:
                        self._motors = count
                        self._details["motor_count"] = count
                case Op.VERSION | Op.RELEASE_DATE:
                    self._details[reply.op.name.lower()] = data.rstrip(b"\x00").decode("ascii", errors="replace")
                case Op.READ_LIGHT:
                    self.forward_controller_state_updates(LIGHT(data[0] == 1))
                case Op.READ_MASSAGE_LEVEL if len(data) >= 2 and data[0] in (1, 2):
                    key = massage_intensity("head" if data[0] == 1 else "foot")
                    self.forward_controller_state_updates(key(data[1]))
                case Op.READ_MASSAGE_TIME:
                    self.forward_controller_state_updates(MASSAGE_MINUTES(data[0]))
                case Op.READ_MASSAGE_STATE:
                    self._details["massage_mode"] = data[0]

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._motors = app.OKIN_MOTORS
        self._parser = codec.PayloadNotifications()

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(
            "luna_light_state", "luna_light_state", LIGHT, "mdi:lightbulb",
            entity_registry_enabled_default=True, entity_category=None,
        ),)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec("luna_head_massage", "luna_head_massage", massage_intensity("head"), "mdi:massage"),
            ControllerStateSensorSpec("luna_foot_massage", "luna_foot_massage", massage_intensity("foot"), "mdi:massage"),
            ControllerStateSensorSpec("luna_massage_minutes", "luna_massage_minutes", MASSAGE_MINUTES, "mdi:timer", "min"),
        )
