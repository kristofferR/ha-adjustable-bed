// Drive discovery and the card's press/release state machine for the wire test.
import { bedEntitiesForDevice } from "../discovery";
import { MotorHold, movementLease, movementRelease } from "../hold";
import type { HassEntityAttributes, HomeAssistant } from "../types";

export async function smartrestPressTrace(
  attributes: HassEntityAttributes, completed: boolean,
  deviceId = "bed", stop = "button.smartrest_stop", renew = false,
) {
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  const calls: { domain: string; service: string; data?: Record<string, unknown> }[] = [];
  const cover = "cover.smartrest_back";
  const hass: HomeAssistant = {
    states: { [cover]: {
      entity_id: cover, state: "unknown", attributes, last_changed: "", last_updated: "",
    } },
    devices: {}, locale: { language: "en" }, language: "en", themes: null,
    formatEntityName: (state) => state.entity_id,
    entities: { [cover]: { entity_id: cover, device_id: deviceId, platform: "adjustable_bed" } },
    callService(domain, service, data) {
      calls.push({ domain, service, data });
      return service === "hold_control" ? pending : Promise.resolve();
    },
  };
  const motor = bedEntitiesForDevice(hass, deviceId).motors[0];
  if (!motor) throw new Error("Missing Smartrest cover placement");
  let renewal: (() => void) | undefined;
  const hold = new MotorHold({
    pulse: () => { throw new Error("Smartrest should start through hold_control"); },
    lease: (m, direction, lease) => movementLease(hass, m, direction, lease),
    releaseLease: (m, direction, lease, cancelled) => {
      void movementRelease(hass, m, direction, lease, cancelled);
    },
    stopCover: (id) => { void hass.callService("cover", "stop_cover", { entity_id: id }); },
    stopBed: (id) => { void hass.callService("button", "press", { entity_id: id }); },
  }, {
    setTimeout(callback) {
      renewal = callback;
      const handle = setTimeout(() => {}, 0);
      clearTimeout(handle);
      return handle;
    },
    clearTimeout() { renewal = undefined; },
  });
  hold.start(motor, "up", 1, stop);
  if (renew) renewal?.();
  if (completed) {
    finish();
    await pending;
  }
  hold.endFromPointer(motor, 1, true, stop);
  hold.stopAll(stop);
  return calls;
}
