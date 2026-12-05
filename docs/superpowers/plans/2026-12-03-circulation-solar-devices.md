# Circulation pump and Solar devices Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the DHW circulation pump entities and the solar entities off the domestic water device onto two new child devices under it, with trimmed entity names.

**Architecture:** Two new `DeviceKey`s in `CHILD_DEVICE_KEYS`, registered in `LuxtronikCoordinator._create_device_infos` through the existing `_register_child_device` with the domestic water device as parent. Descriptions change `device_key`; the solar special case in `entity_active` becomes the `solar` device gate. One setup remover drops the `dhw_circulation_pump` binary sensor on charging-pump units.

**Tech Stack:** Home Assistant custom integration (Python 3.14, HA >= 2026.9), pytest + pytest-homeassistant-custom-component.

**Spec:** `docs/superpowers/specs/2026-12-03-circulation-solar-devices-design.md` (parent design: `docs/superpowers/specs/2026-12-03-entity-grouping-design.md`)

## Global Constraints

- Branch: create `feat/circulation-solar-devices` from `origin/main` (b3da263 or later). Never work on `main`. `feat/entity-grouping` is merged; don't reuse it.
- All commands use `"C:\Users\rhamm\anaconda3\envs\py314\python.exe"`; don't start shell commands with `cd`.
- Entity IDs and unique IDs of every moved entity stay the same; only `device_key` and displayed names change.
- Minimum HA is 2026.9: build `ChildDeviceInfo` with keywords in one call (`_build_child_device_info`, already there).
- Translations stay in lockstep in en/de/nl/cs/pl.
- Commits: `<type>(<scope>): <gitmoji> <description>`, bullet body, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. **Don't run `git commit` without the user's approval.** Each "Commit" step means: stage, show the message, wait for the go-ahead.
- Every touched file stays at 100% coverage; never scope `--cov` below `custom_components.luxtronik2`.

## Review Focus

1. **Solar on a unit without detected hot water** (C0065 = 0, C0017 a sentinel, V0250 = 1): the solar entities must still exist, on a Solar device under a registered DHW device. Today they bypass the device gate. Test in Task 2.
2. **P0085 not returned:** circulation device inactive and its entities not created (same as today's `entity_active` gate), and the remover must **not** delete the binary sensor's entry. Tests in Tasks 2 and 4.
3. **`_register_child_device` with a non-circuit key:** its type 4 area copy calls `mixing_circuit_type(key)`, which indexes `MIXING_CIRCUIT_TYPE_PARAMETERS[key]` and raises `KeyError` for `circulation_pump`/`solar`. It must be guarded. Covered by every Task 2 registration test.
4. **Existing install upgrade:** an entity already in the registry on the DHW device moves to the new child device with the same entity ID and inherits DHW's area. Integration test in Task 5.
5. **No solar, no hot water:** no Solar device and no empty DHW device gets registered (`_async_remove_undetected_solar_entities` relies on the DHW device being absent there). Test in Task 2.

---

### Task 1: Device keys and device names

**Files:**
- Modify: `custom_components/luxtronik2/const.py:186-209` (`DeviceKey`, `CHILD_DEVICE_KEYS`)
- Modify: `custom_components/luxtronik2/translations/{en,de,nl,cs,pl}.json` (`device` section)
- Test: `tests/test_const.py` (next to `test_child_device_keys`, ~line 84)

**Interfaces:**
- Produces: `DeviceKey.circulation_pump = "circulation_pump"`, `DeviceKey.solar = "solar"`; `CHILD_DEVICE_KEYS == (energy_management, mixing_circuit_1, mixing_circuit_2, mixing_circuit_3, circulation_pump, solar)`.

- [ ] **Step 1: Write the failing tests.** Update `test_child_device_keys` to the six-key tuple above. Add `test_circulation_and_solar_device_names_in_every_language` modelled on `test_mixing_circuit_device_names_in_every_language`, asserting exactly:

| lang | `circulation_pump` | `solar` |
|---|---|---|
| en | Circulation | Solar |
| de | Zirkulation | Solar |
| nl | Circulatie | Zon |
| cs | Cirkulace | Solár |
| pl | Cyrkulacja | Solar |

- [ ] **Step 2: Run and see them fail:** `... -m pytest tests/test_const.py -v` → FAIL on the tuple and a `KeyError` on the names.
- [ ] **Step 3: Implement.** Add both members after `mixing_circuit_3`, append both to `CHILD_DEVICE_KEYS`, and update the comment above it: the coordinator parents each child device per key. Add the `device.<key>.name` entries to the 5 translation files.
- [ ] **Step 4: Run:** same command → PASS. Note that `device_key_active` now raises `NotImplementedError` for the new keys. Nothing uses them yet.
- [ ] **Step 5: Commit** `feat(const): ✨ add the circulation pump and solar device keys`.

---

### Task 2: Coordinator gates and registration

**Files:**
- Modify: `custom_components/luxtronik2/coordinator.py` — `device_key_active` (~1346), `_create_device_infos` (~763), `_register_child_device` (~850)
- Test: `tests/test_coordinator.py` — new class `TestCirculationAndSolarDevices` after `TestMixingCircuitDevices` (~3272)

**Interfaces:**
- Consumes: Task 1 keys.
- Produces:
  - `device_key_active(DeviceKey.circulation_pump) -> bool` = `self.has_domestic_water and self._detect_dhw_circulation_pump_present()` (that helper already returns False for a missing or non-int P0085).
  - `device_key_active(DeviceKey.solar) -> bool` = `self.has_solar`.
  - `device_infos[DeviceKey.circulation_pump | DeviceKey.solar]` present exactly when active, holding a `ChildDeviceInfo` whose `parent_device_id` is the domestic water device's registry id.

- [ ] **Step 1: Write the failing tests** in `TestCirculationAndSolarDevices`, with a `_coordinator(hass, *, dhw: bool, p0085: Any, solar: bool)` helper built on `TestCoordinatorSubDeviceParenting._coordinator_with_entry` plus `coord.async_register_devices()`.
  - `dhw=True`: calculations `ID_WEB_Zaehler_BetrZeitBW` (C0065) = 100.
  - `dhw=False`: C0065 = 0 and `ID_WEB_Temperatur_TBW` (C0017) = 75.0.
  - `solar=True`: visibility `ID_Visi_Solar` (V0250) = 1.
  - `solar=False`: V0250 = 0, P0882 = 0, C0027 = 150.0.
  - Check the register names against `const.py` before using them.

  Tests:
  - `test_circulation_pump_is_a_child_of_the_dhw_device`: `dhw=True, p0085=0`. `device_infos[circulation_pump]["parent_device_id"]` and the registry child's `parent_device_id` both equal the DHW device's id, and `device_key_active` is True.
  - `test_no_circulation_device_on_a_charging_pump_unit`: `p0085=1`. Inactive, and not in `device_infos`.
  - `test_no_circulation_device_when_p0085_is_not_returned`: `p0085=None`. Inactive, and not in `device_infos`.
  - `test_no_circulation_device_without_hot_water`: `dhw=False, p0085=0`. Inactive.
  - `test_solar_is_a_child_of_the_dhw_device`: `dhw=True, solar=True`. Parent is the DHW device.
  - `test_solar_without_hot_water_still_hangs_under_the_dhw_device`: `dhw=False, solar=True`. The DHW device is in the registry, the Solar child's parent is its id, and `device_key_active(domestic_water)` stays False.
  - `test_no_solar_and_no_hot_water_registers_neither`: `dhw=False, solar=False`. No DHW device in the registry (`async_get_device_by_identifier` returns None), and `solar` not in `device_infos`.
- [ ] **Step 2: Run:** `... -m pytest tests/test_coordinator.py -k CirculationAndSolar -v` → FAIL (`NotImplementedError` / `KeyError`).
- [ ] **Step 3: Implement.**
  - Add the two `device_key_active` branches.
  - In `_create_device_infos`, register a sub-device when `self.device_key_active(key) or (key is DeviceKey.domestic_water and self.has_solar)`.
  - Register each of the two new keys with `_register_child_device(hass, key, registered[DeviceKey.domestic_water])` when it is active and DHW was registered.
  - In `_register_child_device`, guard the type 4 area copy with `key in MIXING_CIRCUIT_TYPE_PARAMETERS` before calling `mixing_circuit_type`, and widen its docstring from "a mixing circuit" to "a child device".
- [ ] **Step 4: Run:** same command → PASS. Then run the full `tests/test_coordinator.py` → PASS. The existing parenting tests count registered devices; adjust them only if a count legitimately changed, and say so in the commit body.
- [ ] **Step 5: Commit** `feat(coordinator): ✨ register circulation pump and solar child devices under hot water`.

---

### Task 3: Move the descriptions and trim the names

**Files:**
- Modify: `custom_components/luxtronik2/binary_sensor_entities_predefined.py:99-120`, `number_entities_predefined.py:647-731`, `select_entities_predefined.py:111-119`, `sensor_entities_predefined.py:1169-1197`, `timer_schedule_entities_predefined.py:203-214` (`_CIRCULATION_CIRCUIT.device_key`)
- Modify: `custom_components/luxtronik2/coordinator.py:1291-1306` — remove the solar-visibility early return in `entity_active` and update its docstring (solar is now a device gate)
- Modify: `custom_components/luxtronik2/translations/{en,de,nl,cs,pl}.json` (entity names)
- Test: `tests/test_predefined_entities.py` (next to `test_exactly_these_descriptions_sit_on_each_circuit_device`, ~609); `tests/test_coordinator.py` (solar `entity_active`)

**Interfaces:**
- Consumes: Task 2 `device_key_active` branches.
- Produces: the description sets below on each device; `dhw_circulation_pump` has `entity_active=((LP.P0085_DHW_CHARGING_PUMP, "!= 1"),)`.

Keys on `circulation_pump` (exact set): `circulation_on_time`, `circulation_off_time`, `timer_circulation_program`, `dhw_circulation_pump`, and `timer_circulation_schedule_{week,weekday,weekend,monday,tuesday,wednesday,thursday,friday,saturday,sunday}`.
Keys on `solar` (exact set): `solar_pump`, `solar_collector_temperature`, `solar_buffer_temperature`, `operation_hours_solar`, `solar_pump_on_difference_temperature`, `solar_pump_off_difference_temperature`, `solar_pump_off_max_difference_temperature_boiler`, `solar_pump_max_temperature_collector`.

New names. Schedule texts keep their bracketed suffix and lose only the leading word(s):

| key | en | de | nl | cs | pl |
|---|---|---|---|---|---|
| dhw_circulation_pump | Pump | Pumpe | Pomp | Čerpadlo | Pompa |
| circulation_on_time | Run time per cycle | Taktzeit Ein | Looptijd per cyclus | Doba chodu v cyklu | Czas pracy w cyklu |
| circulation_off_time | Pause per cycle | Taktzeit Aus | Pauze per cyclus | Pauza v cyklu | Przerwa w cyklu |
| timer_circulation_program | Timer program | Zeitprogramm | Tijdprogramma | Časový program | Program czasowy |
| timer_circulation_schedule_* | Release times (…) | Schaltzeiten (…) | Vrijgavetijden (…) | Časy chodu (…) | Czasy pracy (…) |
| solar_pump | Pump | Pumpe | Pomp | Čerpadlo | Pompa |
| solar_collector_temperature | Collector | Kollektor | Collector | Teplota kolektoru | Kolektor |
| solar_buffer_temperature | Buffer | Puffer | Buffer | Teplota zásobníku | Bufor |
| operation_hours_solar | Operation hours | Betriebsstunden | Bedrijfsuren | Hodiny provozu | Godziny pracy |
| solar_pump_max_temperature_collector | Max. collector temperature | Max. Temperatur Kollektor | Maximale collectortemperatuur | Maximální teplota kolektoru | Maks. temperatura kolektora |
| solar_pump_on_difference_temperature | Switch-on differential collector/boiler | Einschalt Differenz Kollektor/Speicher | Inschakelverschil collector/boiler | Rozdíl teploty zapnutí kolektor/bojler | Różnica włączania kolektora/kotła |
| solar_pump_off_difference_temperature | Switch-off differential collector/boiler | Ausschalt Differenz Kollektor/Speicher | Uitschakelverschil collector/boiler | Rozdíl teploty vypnutí kolektor/bojler | Różnica wyłączania kolektora/kotła |
| solar_pump_off_max_difference_temperature_boiler | Switch-off max. differential collector/boiler | Ausschalt max. Differenz Kollektor/Speicher | Uitschakeling max. verschil collector/boiler | Max. rozdíl teploty vypnutí kolektor/bojler | Wyłączenie maks. różnica kolektor/kocioł |

- [ ] **Step 1: Write the failing tests** in `tests/test_predefined_entities.py`:
  - `test_exactly_these_descriptions_sit_on_the_circulation_device` and `..._solar_device`: use `_keys_on(DeviceKey.X)` and compare it to the exact sets above.
  - `test_dhw_circulation_pump_carries_the_p0085_gate`: its `entity_active == ((LuxParameter.P0085_DHW_CHARGING_PUMP, "!= 1"),)`.
  - `test_circulation_and_solar_names_drop_the_device_word`: for every key on both devices in every language, the lower-cased name contains none of en `circulation`/`solar`, de `zirkulation`/`solar`, nl `circulatie`/`zonne`, cs `cirkulac`/`solár`, pl `cyrkulac`/`solar`/`obieg`.

  In `tests/test_coordinator.py`, add `test_solar_entity_follows_the_solar_device_gate`. With solar detected and no hot water, `entity_active(<solar_collector_temperature description>)` is True. With no solar, it is False.
- [ ] **Step 2: Run:** `... -m pytest tests/test_predefined_entities.py tests/test_coordinator.py -k "circulation or solar" -v` → FAIL.
- [ ] **Step 3: Implement.**
  - Set `device_key` on the listed descriptions, and on `_CIRCULATION_CIRCUIT` for all 10 schedule texts.
  - Add the P0085 gate to the `dhw_circulation_pump` description.
  - Remove the solar special case from `entity_active`. Keep `_special_visibility`'s solar branch: it still drives enabled-by-default.
  - Write the names from the table.
- [ ] **Step 4: Run** the same command → PASS. Then run `tests/test_predefined_entities.py`, `tests/test_text.py` and `tests/test_translations*.py` (whatever exists) → PASS. Dispatch the `entity-pattern-reviewer` and `translation-completeness-reviewer` agents on the diff, and fix what they report.
- [ ] **Step 5: Commit** `feat(sensor): ✨ move the circulation pump and solar entities to their devices`.

---

### Task 4: Remove the circulation binary sensor on charging-pump units

**Files:**
- Modify: `custom_components/luxtronik2/__init__.py` — new `_async_remove_charging_pump_circulation_sensor(hass, config_entry, coordinator) -> None` after `_async_remove_unconfigured_mixing_circuit_entities` (~845), called from `async_setup_entry` right after it (~line 142)
- Test: `tests/test_init.py` — new class next to the mixing-circuit remover tests (~1690), same `_removed` helper shape (MagicMock entity registry, `_mock_entry()`)

**Interfaces:**
- Consumes: Task 3 gate on `dhw_circulation_pump`.
- Produces: the registry entry `binary_sensor.<prefix>_dhw_circulation_pump` is removed when P0085 was returned and reads 1 (`coordinator.gate_condition_fails(LP.P0085_DHW_CHARGING_PUMP, "!= 1")`), with an INFO log `"Removed %s - hot water output 2 is the charging pump, not a circulation pump"`.

- [ ] **Step 1: Write the failing tests:**
  - `test_removes_the_sensor_when_p0085_is_charging_pump` (P0085 = 1 → removed).
  - `test_keeps_the_sensor_on_a_circulation_unit` (P0085 = 0 → nothing removed).
  - `test_keeps_the_sensor_when_p0085_is_not_returned` (None → nothing removed).
  - `test_leaves_dhw_charging_pump_alone` (P0085 = 1 with `binary_sensor.luxtronik2_dhw_charging_pump` registered → not removed).
- [ ] **Step 2: Run:** `... -m pytest tests/test_init.py -k charging_pump -v` → FAIL (ImportError).
- [ ] **Step 3: Implement** the function. In the docstring, give the why: the sensor duplicated `dhw_charging_pump` on the same output, and the decision is in the entity-grouping design. Add the call in `async_setup_entry`.
- [ ] **Step 4: Run:** same → PASS.
- [ ] **Step 5: Commit** `fix(binary_sensor): 🐛 drop the circulation pump sensor on charging-pump units`.

---

### Task 5: End-to-end setup test and docs

**Files:**
- Test: `tests/test_setup_integration.py` (after `test_unconfigured_circuit_device_is_pruned`, ~869)
- Modify: `CLAUDE.md` (Devices section: list `circulation_pump` and `solar` as `CHILD_DEVICE_KEYS` under domestic water, and say solar's parent is registered even without detected hot water); `TIMER_SCHEDULES.md` where it names the circulation schedules' device

**Interfaces:**
- Consumes: everything above. Build a fake client like `_circuit_client`, with C0065 > 0, P0085 = 0 and V0250 = 1. Reuse `_make_entry`, `_patch_client`, `_device`, `_circuit_device`.

- [ ] **Step 1: Write the tests:**
  - `test_circulation_and_solar_devices_sit_under_hot_water`: both child devices exist. Each `parent_device_id` is the DHW device's id. `number.luxtronik2_circulation_on_time`, `text.luxtronik2_timer_circulation_schedule_week` and `sensor.luxtronik2_solar_collector_temperature` have the matching device id.
  - `test_existing_dhw_entity_moves_to_the_circulation_device_and_keeps_its_area`: before setup, pre-create the DHW device in an area "Bathroom" and the `select.luxtronik2_timer_circulation_program` registry entry on it, modelled on `test_existing_entity_moves_to_the_child_device_and_keeps_its_entity_id`. After setup, the entity ID is unchanged, the entity's device is the circulation child, and that child's `area_id` is Bathroom's.
- [ ] **Step 2: Run:** `... -m pytest tests/test_setup_integration.py -k "circulation" -v` → PASS. If either fails, the bug is in Tasks 2–4. Fix it there; don't adjust this test.
- [ ] **Step 3: Update the docs** listed above.
- [ ] **Step 4: Commit** `test(coordinator): ✅ cover the circulation pump and solar devices end to end` (docs in the same commit, or a separate `docs(coordinator): 📝 ...`).

---

### Task 6: Full verification

- [ ] Run, expecting each to be clean:
  - `basedpyright --pythonpath ... custom_components/luxtronik2` (0 errors)
  - `ruff check custom_components/luxtronik2 tests`
  - `ruff format --check custom_components/luxtronik2 tests`
  - `codespell custom_components/luxtronik2 tests`
- [ ] Run the full coverage suite: `... -m pytest --cov=custom_components.luxtronik2 --cov-report=term-missing -q`. Expected: all pass, and `const.py`, `coordinator.py`, `__init__.py` and the five `*_predefined.py` files at 100%.
- [ ] Run the `superpowers:requesting-code-review` skill over `origin/main..HEAD`. Fix Critical and Important findings. Bring any open decisions to the user before the PR.
- [ ] After the user approves a deploy, check the MSW4-16's P0085 and solar detection, deploy to the Pi, and verify the spec's "Verify live" list.
