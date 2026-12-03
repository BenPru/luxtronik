# Entity grouping - design

Issue #880, the steps after the mixing-circuit gate (#896), the Energy management child device (#902) and the leftover cleanup (#907).

## Intent

The integration has about 290 entity descriptions, roughly 150 of them settings. Users struggle to find the setting they need, and see settings for functions they don't use. The yardstick is BenPru's list in #880 (agreed by the maintainers):

- everyday functions are easy to find and use;
- unused groups of functions are easy to hide;
- advanced settings are grouped by topic and explained;
- full access and use in automations stay, and existing installs aren't disrupted.

Two kinds of grouping do this, each for its own job:

1. **Devices answer "what is in my installation".** Every device gets its own page in HA with Controls / Sensors / Configuration / Diagnostic headings, and HA can disable a device as a whole. Three new child devices: Mixing circuit 1/2/3, Circulation pump and Solar.
2. **Group switches answer "which features do I use".** These are checkboxes behind the gear icon (options flow), only for features that cut across devices: timer schedules and away dates. Everything is on by default.

## Goals

- Three new child device types, registered the same way as Energy management (`ChildDeviceInfo`, `parent_device_id`, entry in `CHILD_DEVICE_KEYS`):

| Device | Parent | Entities that move to it (today's device) | Exists when |
|---|---|---|---|
| Mixing circuit 1 / 2 / 3 (`mixing_circuit_1/2/3`) | by circuit type, see below | `heating_curve_circuitN_end/parallel_shift/night_temperature` (heating), `heating_mode_mkN` (heating), `flow_in_circuitN_temperature` and `flow_in_circuitN_target_temperature` (heating), `cooling_target_temperature_mkN` (cooling) | the circuit's type register (P0042 / P0130 / P0780) is in `MK_CONFIGURED_TYPES` |
| Circulation pump (`circulation_pump`) | domestic water device | `circulation_on_time`, `circulation_off_time`, `timer_circulation_program`, the 10 `timer_circulation_schedule_*`, `dhw_circulation_pump` binary sensor (all domestic water) | DHW is present and P0085 is not BLP (`!= 1`), the gate these entities already carry |
| Solar (`solar`) | domestic water device | `solar_pump` binary sensor, `solar_collector_temperature`, `solar_buffer_temperature`, `operation_hours_solar`, `solar_pump_on/off_difference_temperature`, `solar_pump_off_max_difference_temperature_boiler`, `solar_pump_max_temperature_collector` (all domestic water) | `has_solar` (`_detect_solar_present`) |

- Mixing circuit parent by type (HMD2 manual; corpus counts are units, latest dump each, 21 units with a configured circuit):

| Type code | Meaning | Parent | Corpus |
|---|---|---|---|
| 1 discharge (Entlade) | control mixer for a heating circuit, e.g. underfloor | heating device | 11 units (MK1 10, MK2 2, MK3 1) |
| 2 load (Lade) | charging mixer, e.g. for a storage tank | heating device | none |
| 3 cooling (Kühl) | cooling circuit | cooling device | 15 units (MK1 7, MK2 9); all but one have cooling hours |
| 4 heating + cooling | both | heat pump | 2 units (MK1) |

  For types 1, 2 and 4 the parent is the device the circuit's entities come from (or, for type 4, the heat pump above it), so those entities keep the area they had. Type 3 is the exception: a cooling circuit's two flow sensors (`flow_in_circuitN_temperature` and its target) sat on the heating device, and under the cooling parent they take Cooling's area (see Known upgrade effects). A type 4 circuit's curves and mode come off the heating device: when its device is first created, and only when the heating device's area differs from the heat pump's, the circuit device gets the heating device's area as its own. It is set once, at creation, and never overwritten.

  If an installer changes a circuit's type, its device moves to the new parent on the next setup. HA can't reparent a child device (2026.9 and current raise "reparenting is not supported"), so the old device is removed and created again. HA keeps a removed device and its entities in its deleted stores and restores them: the device comes back with the same id, area and name, and the entities with the same entity IDs and customisations (name, icon, area, labels, hidden/disabled state). Verified on HA 2026.10 and pinned by `test_type_change_keeps_customisations_and_the_user_area`. The type 4 area copy only applies to a device that has no area of its own, so it never overwrites a restored user area.

  **Known upgrade effects (release note).**
  - A cooling-only (type 3) circuit's flow sensors (`flow_in_circuitN_temperature` and its target) move from the heating device to the circuit device under Cooling, so they take Cooling's area when Heating and Cooling are in different areas.
  - A heating/cooling (type 4) circuit's cooling target moves from the cooling device to the circuit device, which hangs under the heat pump and starts in Heating's area, so it leaves Cooling's area when that differs.
  - A type 3 circuit device under a disabled Cooling device starts out disabled, with its entities.

- Solar and Circulation pump are children of the domestic water device, where their entities sit today, so they keep its area.

- Group switches in the options flow, in collapsible sections with an explanation each:

```
▸ Timer schedules        (explanation: the controller's own week schedules; hide them if
                          you schedule from Home Assistant. The timer program select stays.)
    ☑ Domestic hot water
    ☑ Heating
    ☑ Circulation pump
    ☑ Ventilation
    ☑ Silent mode
▸ Away dates
    ☑ Heating
    ☑ Domestic hot water
```

- A switch only appears when its feature can exist on this unit (no "Ventilation" checkbox without a ventilation module, no "Circulation pump" with BLP, no "Silent mode" on a non-inverter).
- Switching a group off: the entities are not created, and their registry entries are removed at setup. Saving the options already reloads the entry (`update_listener`).
- Entity IDs and unique IDs stay the same for every moved entity. Existing registry entries re-link to their new device on the next setup, as they did for Energy management.

## Group contents

| Group | Entities hidden when off | Stays |
|---|---|---|
| `schedules_dhw` | the 10 `timer_dhw_schedule_*` | `timer_dhw_program` |
| `schedules_heating` | the 10 `timer_heating_schedule_*` | `timer_heating_program` |
| `schedules_circulation` | the 10 `timer_circulation_schedule_*` | `timer_circulation_program`, on/off times |
| `schedules_ventilation` | the 20 `timer_ventilation_day/night_schedule_*` | `timer_ventilation_program` |
| `schedules_silent_mode` | the `timer_silent_mode_schedule_*` (both variants) | `silent_mode` switch, `timer_silent_mode_program` |
| `away_heating` | `away_heating_startdate`, `away_heating_enddate` | |
| `away_dhw` | `away_dhw_startdate`, `away_dhw_enddate` | |

The program select stays on purpose: it is how a user who schedules from HA tells the controller to ignore its own timer ("always on" / "no timer").

## Non-goals

- The existing sub-devices (heating, domestic water, cooling, ventilation) stay full devices linked by `via_device_id`. No conversion to child devices.
- No group switch for whole devices (Energy management, Mixing circuits, Circulation pump, Solar). Hiding a whole device is done by disabling it on its device page; the options dialog says so in one line.
- No basic/advanced mode and no confirmation step (rejected in #880).
- No display-name prefixes (option C) and no per-group documentation pages (option D) in this work. They can follow.
- `pump_vent_zup` and the heating circulation pump (HUP/ZUP) stay on the heating device: they are not the DHW circulation pump (ZIP).
- `dhw_charging_pump` (same output as ZIP, BLP case) and `dhw_recirculation_pump` (BUP) stay on the domestic water device.
- `pv_mode_selector` stays on the heat pump (#571).

## Anti-goals

- An existing install loses an entity it didn't choose to hide, an entity ID changes, or an entity leaves the area it was in.
- A group that is on by default loses entities after the update. Upgrading changes nothing until the user unticks a box.
- The group switch and `text.py`'s per-poll schedule-shape handling fight over the same entity.

## Constraints

- Minimum HA is 2026.9. Build `ChildDeviceInfo` with keyword arguments in one call (`_build_child_device_info`). HA 2026.9 device helpers return `(None, None)` for child devices, so code that maps a device id to an entry needs `_child_device_entry` (already there).
- Child devices must be in `coordinator.device_infos`, or `_async_delete_legacy_devices` removes them.
- A child device needs its parent's registry id before the platforms are set up. Today only the heat pump is registered early (`_register_heatpump`). Heating, domestic water and cooling now parent child devices, so each is registered early too, and only when it is active (`device_key_active`), so no empty device appears.
- A cooling-only circuit implies the cooling device is active: `has_cooling` already reads the circuit types (`LUX_PARAMETER_MK_SENSORS`). The builder confirms this before relying on it.
- `dhw_circulation_pump` (binary sensor) has no P0085 gate today: it exists on charging-pump units (P0085 = 1) too, disabled by default, as a duplicate of `dhw_charging_pump` on the same output. It gets the circulation gate, and the setup remover drops it on those units (decided; a user who enabled it by hand still has `dhw_charging_pump`).
- `device_key_active` raises on an unknown key: each new key needs a branch. Mixing circuit N: its type register in `MK_CONFIGURED_TYPES`. Circulation pump: `has_domestic_water` and P0085 not 1. Solar: `has_solar`. Each entity keeps its own gate as well.
- Solar today bypasses the device gate in `entity_active` (the solar branch returns before `device_key_active`). With its own device that branch can become the device gate.
- `text.py` re-checks `entity_active` every poll and enables/disables the schedule shapes. The group filter must be part of the "does it exist" decision (removal), never the enable/disable flag.
- Store the switched-off groups, not the switched-on ones (`CONF_DISABLED_ENTITY_GROUPS: list[str]`, absent = none). A group added in a later release is then on for everyone without a migration, and no `CONFIG_ENTRY_VERSION` bump is needed.
- Translations in all 5 languages (en/de/nl/cs/pl): device names as short labels like the existing ones, options-flow section names, field labels and the explanations.
- Every touched file stays at 100% coverage.

## Approaches

**Devices.** Child devices (chosen, as for Energy management): they inherit their parent's area. Full `via_device_id` sub-devices were rejected because they don't.

**Where the child devices hang, so entities keep their area.** The moved entities come off heating, domestic water and cooling, which are full devices with their own area (or none), not off the heat pump.
1. **Parent = the device the entities come from (chosen).** Mixing circuits by type, Solar and Circulation pump under domestic water. Areas carry over by inheritance; only type 4 needs the one-time area copy.
2. All under the heat pump, with a one-time area copy wherever the source device's area differs. Neutral, but the copy is needed in most cases instead of one.
3. All under the heat pump, accepting the area change with a release note. Breaks the first anti-goal for users whose heating/DHW/cooling sits in another area.

**Group switches - what "off" does:**

1. **Not created, registry entry removed (chosen).** Setup filters by the options; the reload removes the entries the same way #896/#907 remove entities. Clean, no unavailable leftovers, no conflict with `text.py`. Re-ticking creates the entities again without the user's renames/areas/icons, and automations that use them break; the section text warns about both.
2. Created but `disabled_by=integration`. Keeps customisations, but `text.py` already toggles the same flag per poll, and users can re-enable by hand against their own choice. Rejected.
3. A hidden child device per group, toggled by the box. Brings back a device for things users see as part of Heating or DHW. Rejected.

**Scope of the switches.** Cross-cutting groups only (chosen). Adding device switches would give a second way to do what "disable device" does, and the two can disagree.

## Decided

- Child devices for Mixing circuit 1/2/3 (parent by type: 1/2 heating, 3 cooling, 4 heat pump), Circulation pump and Solar (both children of the domestic water device).
- The cooling targets move to their circuit's device, so a circuit sits together on one device.
- Existing devices are left as they are.
- Group switches only for timer schedules and away dates, per device, all on by default; approach 1.
- The program selects stay when their schedules are hidden.
- Built and reviewed as three PRs, in this order:
  1. Mixing circuit 1/2/3 devices, plus pruning child devices that are left without entities (deferred from #902).
  2. Circulation pump and Solar devices.
  3. Group switches.

## Left to the builder

- Where the group lives on the description: a field on `LuxtronikEntityDescription` (e.g. `entity_group: EntityGroup | None`, enum in `const.py`) is the expected shape, checked inside `entity_active` so `text.py` and the setup paths get it for free.
- The setup remover for switched-off groups: a sibling of `_async_remove_unsupported_entities`, covering `text` and `date` too (that one only walks five platforms).
- How the early registration of the domestic water device is shared with `_register_heatpump`.
- The device names per language, and the explanation texts.
- Options-flow sections (`data_entry_flow.section`, collapsed by default) and how the hidden switches (feature not present) keep a stored value, the same way the RBE option does.

## Verify live before each PR (on the Pi, after approval to deploy)

- Moved entities keep their entity ID and area, and existing device triggers/actions still validate.
- The Circulation pump and Solar devices inherit the domestic water device's area; a heating circuit inherits Heating's, a cooling circuit Cooling's.
- A type 4 circuit with Heating in another area than the heat pump gets Heating's area once, and keeps an area the user sets afterwards.
- Changing a circuit's type re-creates its device under the new parent in HA 2026.9 and current, and HA restores the device's id, area and name and the entities' IDs and customisations.
- Unticking a group removes its entities after the reload; re-ticking brings them back; `text.py` doesn't re-create or flap them.
- An upgrade with no options change leaves every entity in place.
