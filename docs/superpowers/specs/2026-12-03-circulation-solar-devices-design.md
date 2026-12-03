# Circulation pump and Solar devices - short design

Issue #880, PR 2 of the three in `2026-12-03-entity-grouping-design.md` (mixing circuits #920 done; group switches next). That document's intent, goals, anti-goals and constraints apply; this one records what this PR builds.

## Intent

Two more child devices, so circulation and solar settings sit together on their own page. The DHW circulation pump's presence can't be detected (P0085 only says ZIP vs BLP), so a device the user can disable is how a unit without one hides it.

## What gets built

| Device (`DeviceKey`) | Parent | Entities moved off `domestic_water` | `device_key_active` |
|---|---|---|---|
| `circulation_pump` | domestic water device | `circulation_on_time`, `circulation_off_time`, `timer_circulation_program`, the 10 `timer_circulation_schedule_*`, `dhw_circulation_pump` binary sensor | `has_domestic_water` and P0085 returned and `!= 1` |
| `solar` | domestic water device | `solar_pump` binary sensor, `solar_collector_temperature`, `solar_buffer_temperature`, `operation_hours_solar`, `solar_pump_on/off_difference_temperature`, `solar_pump_off_max_difference_temperature_boiler`, `solar_pump_max_temperature_collector` | `has_solar` |

- Both added to `CHILD_DEVICE_KEYS`, registered in `_create_device_infos` through `_register_child_device` with the domestic water device as parent.
- **Solar without detected hot water** (decided): today the solar entities bypass the device gate and still land on the DHW device. To keep that, the domestic water device is registered early when it is active **or** solar is present, and Solar always hangs under it. The solar special case in `entity_active` becomes the `solar` device gate.
- `dhw_circulation_pump` gets `entity_active=((P0085, "!= 1"),)` like its siblings. A setup remover drops its registry entry on units where P0085 reads 1 (positive evidence only; a missing P0085 keeps it). `dhw_charging_pump` stays on domestic water.
- Stays where it is: `dhw_charging_pump`, `dhw_recirculation_pump`, `pump_vent_zup`, the HUP sensors `circulation_pump_pwm/delta/delta_target` (heat pump).
- `_async_remove_undetected_solar_entities` keeps working by unique ID; its "empty DHW device" tidy-up stays. A Solar device left without entities is pruned by `_async_delete_legacy_devices` because it is not in `device_infos`.

## Names (decided: trim the repeated word, like #920)

The device name now carries "Circulation pump" / "Solar", so the entity names drop it. Entity IDs and unique IDs don't change; only displayed names do (release note).

| Key | en today | en new |
|---|---|---|
| `circulation_on_time` | Circulation pump run time per cycle | Run time per cycle |
| `circulation_off_time` | Circulation pump pause per cycle | Pause per cycle |
| `timer_circulation_program` | Circulation pump timer program | Timer program |
| `timer_circulation_schedule_*` | Circulation Pump Release Times (Week) | Release times (Week) |
| `dhw_circulation_pump` | Circulation pump | Pump |
| `solar_pump` | Solarpump | Pump |
| `solar_collector_temperature` | Solar collector | Collector |
| `solar_buffer_temperature` | Solar buffer | Buffer |
| `operation_hours_solar` | Solar operation hours | Operation hours |
| `solar_pump_max_temperature_collector` | Max. temperature solar collector | Max. collector temperature |
| `solar_pump_on/off_difference_temperature`, `..._off_max_...` | Switch-on/off (max.) differential collector/boiler (solarpump) | same without "(solarpump)" |

Device names: en "Circulation" / "Solar"; de "Zirkulation" / "Solar"; nl "Circulatie" / "Zon"; cs and pl in the same short style (builder's call). Other languages trimmed the same way.

## Approaches

1. **Child devices under domestic water (chosen).** Same mechanism as Energy and MC1-3; the entities keep the DHW device's area by inheritance.
2. Under the heat pump: moves entities out of the DHW area when it differs (anti-goal).
3. Full `via_device_id` devices: no area inheritance. Rejected in the parent design.

## Left to the builder

- Wording of the cs/pl names and the release note.
- Updating the Devices section of `CLAUDE.md` and `TIMER_SCHEDULES.md` where they name the DHW device.
- Tests: device registration and parent, the `device_key_active` branches, the binary-sensor gate and remover, solar-without-DHW, translations in lockstep; every touched file at 100%.

## Verify live (Pi, after approval to deploy)

On the MSW4-16 (check its P0085 and solar detection first): the devices that apply appear under DHW in DHW's area, entity IDs unchanged, and no device appears for a function the unit lacks.
