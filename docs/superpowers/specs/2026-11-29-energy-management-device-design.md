# Energy management child device - design

Issue #880, step 2 (step 1 was the mixing-circuit gate, #896).

## Intent

Group the Smart Grid, utility lock (EVU) and power limitation entities on their own device. The goal is BenPru's checklist in #880:
- everyday functions are easy to find;
- groups a user doesn't use can be hidden in one go, by disabling the device;
- full access and automations stay, and existing installs aren't disrupted.

This is also the first child device. Mixing circuits 1-3 and the circulation pump follow on the same path if it works.

## Goals

- A new device, **Energy management**, registered as a HA child device of the heat pump (`ChildDeviceInfo`, `parent_device_id` = the heat pump's registry id).
- These 14 entities move to it (today's device in brackets):
  - `smart_grid_mode` select, `smart_grid_status` sensor (heatpump)
  - `evu_unlocked`, `evu2` binary sensors (heatpump)
  - `evu2_manual` switch (`EVU2_MANUAL_SWITCH`, MSW2-9S only, while Smart Grid is on) (heatpump)
  - `electrical_power_limitation_switch` / `_value`, `thermal_power_limitation_switch` / `_heating` / `_water` / `_cooling` (heatpump)
  - `smart_grid_heating_reduction`, `smart_grid_heating_increase` (heating)
  - `smart_grid_dhw_increase` (domestic_water)
- Entity IDs and unique IDs stay the same. Existing registry entries re-link to the new device on the next setup, because HA updates `device_id` when an existing entity is set up again. No migration step.
- The device inherits the heat pump's area, and so do its entities.

## Non-goals

- `pv_mode_selector` (P0119) stays on the heat pump. It is the pool/PV register, and PV and pool can't be told apart (#571).
- No changes to entity names beyond the device-name prefix that comes with the new device.
- The options-flow group switches (#880 option A) come later.
- Mixing-circuit and circulation-pump devices come later.
- The Smart Grid mode select on units that never return P1030 (V1.73, `241125_0195`) stays on "unknown" for now. It needs an `entity_active` gate on its own register, as a separate PR.

## Anti-goals

- An existing install loses an entity, an entity ID changes, or an entity leaves the area it was in.
- A device-based automation trigger or action stops working after its entity moves.

## Constraints

- Minimum HA is 2026.9. `ChildDeviceInfo` is a TypedDict there and a dataclass from 2026.11. Build it with keyword arguments in one call, the same way `_build_device_info` handles `DeviceInfo`.
- The child device has to be in `coordinator.device_infos`. Otherwise `_async_delete_legacy_devices` removes it at setup.
- The heat pump is already registered before the platforms are set up (`_register_heatpump`), so its id is known when the child info is built. Without a config entry (config-flow probe) there is no parent id, and the child device info is left out.
- `device_key_active` raises on an unknown key, so it needs an `energy_management` branch that returns True. Each entity keeps its own gate, so the device gets no gate of its own. Every unit in the corpus gets the device: all 39 readable dumps have at least the Smart Grid mode and status, and every unit has the EVU inputs.
- The device name goes in all 5 translation files, as a short label like the existing ones (HP / Heat / DHW): en "Energy", de "Energie", nl "Energie", cs "Energie", pl "Energia".

## Approaches

1. **Child device of the heat pump (chosen).** It inherits the heat pump's area, which is what makes the move non-disruptive. It is also the shape HA means for "a logical part of one unit", and it can be reused for mixing circuits. It costs less information on the device page (no manufacturer, model, firmware or configuration link) and uses a newer HA API.
2. **Full sub-device through `via_device_id`, like heating/DHW.** Least new code, but no area inheritance. Every user would have to assign the new device to an area, while its entities sat in the heat pump's area before. Rejected for that reason.
3. **Name prefixes only, no device.** Option C in #880. It gives no device to disable. Rejected.

## Decided

- Approach 1.
- The EVU inputs move as well (option (a) in the discussion). Smart Grid status is worked out from EVU and EVU2. Option (b), keeping them on the heat pump, would have kept the device off almost no unit.
- The PV/pool selector stays on the heat pump.

## Left to the builder

- How the child info is typed and returned through `coordinator.get_device` (`DeviceInfo | ChildDeviceInfo`).
- Whether to build the child path generically (a tuple of child keys) or for this one key only. A generic tuple is preferred, since mixing circuits come next, as long as it stays small.
- Test coverage: every touched file stays at 100%. Tests cover the declaration (which descriptions carry `energy_management`), the child device info (parent id, translation key, the case without a config entry), the re-link of an existing entity, and keeping the device in `device_infos`.

## Verify live before the PR (on the Pi, after approval to deploy)

- An existing device trigger or action that points at the heat pump device and one of the moved entities still validates and runs.
- The HA UI lets you disable the Energy management device as a whole, and that hides its entities.
- The device shows in the heat pump's area, and the moved entities keep their area.
