# Visibility removal - design (architecture review step 4, first PR)

Approved 2026-12-11. Background and corpus evidence:
`docs/superpowers/specs/2026-12-07-architecture-review.md`, section "Visibility removal".

## Intent

The controller's `ID_Visi_*` flags only ever decided whether an entity starts enabled
(`entity_visible` → `entity_registry_enabled_default`), and the corpus (43 units) shows they mostly get it
wrong: they hide hardware that demonstrably exists (V0081 compressor 1 impulses reads 0 on 42 units with real
counts, V0086 ZWE1 hours reads 0 on all 43), read 1 everywhere, or agree only where the register itself
already says the same. Users also find disabled-by-default entities confusing (#76, discussions #504, #528,
#895). This PR removes the mechanism, puts an existence gate wherever a stable register can decide, and
enables by default the four entities users went looking for. The behaviour-preserving extraction into
`gating.py` is the next PR, so `gating.py` never gets a visibility engine.

## Goals

- No code path reads a visibility register to decide anything.
- Entities that don't belong on a unit don't exist there (declared `entity_active` gate), rather than
  existing disabled.
- Heat source input, heat source output, current power consumption and current heat output are enabled,
  both for new installs and, once, for existing ones.

## Non-goals

- The other ~41 entities with a hard-coded `entity_registry_enabled_default=False` stay as they are; they
  get their own review after step 4.
- The gating extraction (`gating.py`, shared test coordinator builder) is the next PR.
- Visibilities are still polled and stay in the diagnostics download (useful for analysis).

## Anti-goals

- Overriding a user's choice: an entity the user disabled (`disabled_by=USER`) stays disabled, and an entry
  whose "disable new entities" option is on is not touched by the re-enable.
- Removing registry entries on missing evidence: a cleanup acts only when the gate register was returned and
  reads "no".

## Approaches considered

1. **Replace visibility with static defaults (option A)** - a fixed `entity_registry_enabled_default=False`
   for niche entities. Rejected: it disables entities on every unit, the confusion users report.
2. **Replace visibility with an evidence-based `enabled_when` field** reusing the gate evaluator. Rejected:
   a second gate field on every description for a decision that only affects first registration.
3. **Remove visibility, gate existence from registers where a stable register decides, otherwise enabled
   (chosen).** One mechanism (`entity_active`) for "does it belong here"; enabled-by-default stays a plain
   per-description constant.

## Design

### 1. Remove the mechanism

- `model.py`: drop the `visibility` and `visibility_formula` fields and `LuxVisibility` from the
  `EntityActiveCondition` type.
- `coordinator.py`: drop `entity_visible`, `_special_visibility`, `_visibility_flag_set`. The detection
  functions they called (`_detect_solar_present`, `_detect_dhw_circulation_pump_present`,
  `detect_cooling_present`) stay; the device gates use them.
- `base.py`: `entity_registry_enabled_default` comes from the description alone (unset = enabled).
- `water_heater.py`: drop its two `visibility=LV.V0029_DHW_TEMPERATURE` (the domestic-water device gate
  already decides).
- `const.py`: delete the `LuxVisibility` enum. A guard test asserts no description, gate or
  `required_registers` entry names a `visibilities.` register.
- The flags whose value was ignored (solar V0038/V0039/V0250, cooling V0005, V0059) just disappear: their
  entities sit on the `solar`, `cooling` or `circulation_pump` device, whose gate already decides existence
  with the same detection.

### 2. New existence gates

| Entities | Gate | Corpus effect |
|---|---|---|
| `compressor2_operation_hours`, `compressor2_impulses` | `(P1010_IS_TWIN, "!= 0")`, as the other compressor-2 entities (#782) | gone on non-twin units |
| `dhw_charging_pump` | `(P0085_DHW_CHARGING_PUMP, "== 1")`, mirror of `dhw_circulation_pump`'s `!= 1` | gone on the 41 circulation-pump units |
| LIN refrigerant group: `high_pressure`, `low_pressure`, `suction_compressor_temperature`, `suction_evaporator_temperature`, `compressor_heating_temperature`, `overheating_temperature`, `overheating_target_temperature`, binary `compressor_heater` | `(C0180_HIGH_PRESSURE, "!= 0.0")` | gone on the 9 series-1 (V1.x) units, which read 0.0 on every LIN register; every other unit reads a real high pressure (lowest 3.65) |
| `heat_source_input_temperature` | `(C0019_HEAT_SOURCE_INPUT_TEMPERATURE, "!= -50.0")`, same as heat source output | gone on the one V1.77 unit without the sensor |

`current_power_consumption` needs no gate: C0268 lies past upstream's defined range (259), so
`key_exists` already drops it on the 22 controllers whose block ends before it.

### 3. Solar

- `_detect_solar_present`: drop the V0250 term. P0882 > 0 matches V0250 on 43/43 units; the buffer
  temperature fallback still covers a fresh install.
- `solar_ruled_out`: guard on P0882 being returned (`get_value(...) is not None`) instead of V0250.
- `registry_cleanup._undetected_solar`: select descriptions by `device_key == DeviceKey.solar` instead of
  `_SOLAR_VISIBILITIES`.

### 4. Short list enabled

- Code default: drop `entity_registry_enabled_default=False` from heat source input/output, current power
  consumption and current heat output.
- Existing installs: the cleanup table (`registry_cleanup.py`) gains a second action, re-enable, next to
  remove, so the row carries `added_in`/`lifetime` and the 2-year retirement warning like every other row.
  A one-off row re-enables those four entries when `disabled_by == INTEGRATION`, skipping the entry when
  `entry.pref_disable_new_entities` is on (HA marks new entities `INTEGRATION` under that option too).
  Idempotent, so running at every setup while the row lives is harmless.
- Cleanups run before the platforms are forwarded (`__init__.py:124` vs `:134`), so the re-enabled entities
  are added in the same setup. HA's `EntityRegistryDisabledHandler` still schedules one config-entry reload
  30 s later on the setup that re-enabled something; accepted (once per install).

### 5. Cleanup of newly gated entities

A one-off cleanup row removes the registry entries of the entities in section 2 where their gate now fails,
using `gate_condition_fails` (acts only when the gate register was returned and reads "no"), like
`CHARGING_PUMP_CIRCULATION_SENSOR`. Without it they linger as "no longer provided".

## Testing

- Declaration tests for the new gates (the description declares them), not new machinery tests.
- Registry tests for the re-enable action: INTEGRATION → enabled; USER untouched; `pref_disable_new_entities`
  skipped; idempotent.
- Remove the visibility tests (`test_coordinator`, `test_base`, `test_const`).
- Full coverage run stays at 100%.
- Corpus check: entity sets per dump before/after, where the only differences are the gates in section 2.

## Left to the builder

- Exact cleanup and re-enable row names, issue references and log texts.
- Whether the remove and re-enable actions share one `NamedTuple` with an action field or are two types.
- The `release` value for `added_in` (next release date).
