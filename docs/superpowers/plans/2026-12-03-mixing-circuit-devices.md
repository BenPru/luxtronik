# Mixing circuit devices Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give each configured mixing circuit (MK1-3) its own HA child device, parented by circuit type, and move that circuit's entities onto it without changing entity IDs or areas.

**Architecture:** Three new `DeviceKey`s become child devices. `coordinator._create_device_infos` registers the active via-devices (heating, DHW, cooling, ventilation) early, like the heat pump, so they can be parents. It then registers a child device for each configured circuit under heating (types 1/2), cooling (type 3) or the heat pump (type 4). A circuit that is not configured gets no device info, so the existing `_async_delete_legacy_devices` prunes its old device. The descriptions only change `device_key` (plus a `device_gate` on the cooling targets) and their display names.

**Tech Stack:** Python 3.14, Home Assistant 2026.9+ device registry (`async_get_or_create_child`, `async_update_child_device`, `async_get_child_device_by_identifier`), pytest with `pytest-homeassistant-custom-component`.

**Spec:** `docs/superpowers/specs/2026-12-03-entity-grouping-design.md` (PR 1 of 3)

## Global Constraints

- Minimum HA 2026.9. All three registry calls above exist there (checked against the 2026.9.0 source), and HA raises `DeviceInfoError` ("reparenting is not supported, remove the child device first") when an existing child is registered with a different parent.
- Build `DeviceInfo` / `ChildDeviceInfo` with keyword arguments in one call (TypedDict on 2026.9/10, dataclass from 2026.11).
- Entity IDs and unique IDs don't change. Existing registry entries re-link to the new device on the next setup, with no migration and no `CONFIG_ENTRY_VERSION` bump.
- Parent by type: `LuxMkTypes.discharge` (1) / `load` (2) → heating device; `cooling` (3) → cooling device; `heating_cooling` (4) → heat pump. A type register can read the code or the name (#773), so accept both.
- Type 4 only: when the circuit's child device is **newly created** and the heating device's `area_id` differs from the heat pump's, set the child's `area_id` to the heating device's. Never do it for an existing device.
- Translations stay in lockstep across en/de/nl/cs/pl.
- Commits follow `<type>(<scope>): <gitmoji> <description>`. **Commit only after the user approves** (CLAUDE.md). Every "Commit" step below means "propose the commit and wait".
- Verification: run each command in CLAUDE.md's "Environment and checks" (`basedpyright`, `ruff check`, `ruff format --check`, `codespell`, full coverage run). Every touched file stays at 100%.

## Review Focus

1. **A circuit's type changes between starts** (installer reconfigures 1 → 3). Expected: the old child device is removed and a new one is created under the new parent, and setup doesn't fail. HA keeps the removed device and its entities in its deleted stores and restores them: the device keeps its id, area and name, the entities their entity IDs and customisations, and the type 4 area copy leaves a restored user area alone. Pinned in Task 2 (`test_type_change_reparents_the_circuit_device`, `test_type4_area_copy_keeps_a_restored_user_area`) and Task 4 (`test_type_change_keeps_entity_ids`, `test_type_change_keeps_customisations_and_the_user_area`).
2. **A circuit that was configured becomes "none"** (type 0). Expected: its device and entities are gone after setup, and no empty device is left. Pinned in Task 4 (`test_unconfigured_circuit_device_is_pruned`).
3. **The user later sets their own area on a type 4 circuit device.** Expected: the next setup leaves it. Pinned in Task 2 (`test_type4_area_copy_only_on_creation`).
4. **A cooling-only circuit on a unit whose cooling device wasn't registered** (for example, `has_cooling` says no). Expected: no crash. The circuit gets no device and its entities don't exist. Pinned in Task 2 (`test_cooling_circuit_without_cooling_device_gets_no_device`).
5. **The config-flow probe coordinator (no config entry).** Expected: no registry writes and no circuit device infos, like Energy management. Pinned in Task 2 (`test_no_circuit_devices_without_a_config_entry`).

---

### Task 1: Device keys and device names

**Files:**
- Modify: `custom_components/luxtronik2/const.py:186-200` (`DeviceKey`, `CHILD_DEVICE_KEYS`, new `MIXING_CIRCUIT_TYPE_PARAMETERS`)
- Modify: `custom_components/luxtronik2/translations/{en,de,nl,cs,pl}.json` (`device` section, after `energy_management`)
- Test: `tests/test_const.py`

**Interfaces:**
- Produces: `DeviceKey.mixing_circuit_1/2/3` (values `"mixing_circuit_1"` …); `MIXING_CIRCUIT_TYPE_PARAMETERS: Final[dict[DeviceKey, LuxParameter]] = {mixing_circuit_1: LP.P0042_MIXING_CIRCUIT1_TYPE, mixing_circuit_2: LP.P0130_MIXING_CIRCUIT2_TYPE, mixing_circuit_3: LP.P0780_MIXING_CIRCUIT3_TYPE}`; `CHILD_DEVICE_KEYS == (energy_management, mixing_circuit_1, mixing_circuit_2, mixing_circuit_3)`.

- [ ] **Step 1: Write the failing tests** in `tests/test_const.py`: replace the `CHILD_DEVICE_KEYS` assertion at line 84 with the four-key tuple above. Add `test_mixing_circuit_keys` (the three values) and `test_mixing_circuit_type_parameters` (the exact dict above).
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_const.py -v`. Expected: FAIL (`AttributeError: mixing_circuit_1`).
- [ ] **Step 3: Implement** the three enum members, the extended tuple and the dict. `MIXING_CIRCUIT_TYPE_PARAMETERS` must come after `LuxParameter` is defined. Update the `CHILD_DEVICE_KEYS` comment: child devices are parented per key by the coordinator, not always by the heat pump.
- [ ] **Step 4: Add device names** to the `device` section of each language: en `MC1/MC2/MC3`; de, nl, cs and pl `MK1/MK2/MK3`.
- [ ] **Step 5: Run** the Step 2 command, plus `-m pytest tests/test_translations*.py -q` if present. Expected: PASS.
- [ ] **Step 6: Commit** `feat(const): ✨ add the mixing circuit device keys`.

### Task 2: Coordinator registers circuit devices under their parent

**Files:**
- Modify: `custom_components/luxtronik2/coordinator.py` (`_create_device_infos` 743-771, `_register_heatpump` 785-814, `device_key_active` 1242-1255, new helpers next to `_mk_type_can_cool` 1094)
- Test: `tests/test_coordinator.py` (new `class TestMixingCircuitDevices`, next to `TestEnergyManagementChildDevice` ~3203; reuse `TestCoordinatorSubDeviceParenting._coordinator_with_entry`, extended with a `parameters` override)

**Interfaces:**
- Consumes: Task 1's keys and `MIXING_CIRCUIT_TYPE_PARAMETERS`.
- Produces:
  - `def mixing_circuit_type(self, key: DeviceKey) -> LuxMkTypes | None`: decodes the type register from the code or the name; `None` if missing or unknown.
  - `device_key_active(mixing_circuit_N)`: True when the type is not `None` and not `LuxMkTypes.off`.
  - `def _register_device(self, hass, info: DeviceInfo) -> str | None`: the renamed and generalised `_register_heatpump`, with an unchanged body.
  - `def _register_child_device(self, hass, key: DeviceKey, parent_device_id: str) -> ChildDeviceInfo`: builds the info with `_build_child_device_info`, removes an existing child with a different parent, registers it with `async_get_or_create_child`, and applies the type 4 area copy when it was newly created. It returns the info.

- [ ] **Step 1: Write the failing tests** (each builds the coordinator with the MK type registers in `parameters` and calls `coord.async_register_devices()`):
  - `test_circuit_type_decodes_code_and_name`: `"1"`, `1` and `"discharge"` → `LuxMkTypes.discharge`; `"0"` → `off`; a missing register → `None`.
  - `test_unconfigured_circuit_is_inactive_and_has_no_device_info`: all types 0 → `device_key_active(mixing_circuit_1) is False` and the key is not in `device_infos`.
  - `test_heating_circuit_is_a_child_of_the_heating_device`: MK1 = 1 → `device_infos[mixing_circuit_1]["parent_device_id"]` is the heating device's registry id, and `async_get_child_device_by_identifier` finds the child.
  - `test_cooling_circuit_is_a_child_of_the_cooling_device`: MK2 = 3 → parent is the cooling device's id.
  - `test_heating_cooling_circuit_is_a_child_of_the_heatpump`: MK1 = 4 → parent is the heat pump's id.
  - `test_active_sub_devices_are_registered_before_the_platforms`: after `async_register_devices`, heating (always) and cooling (MK2 = 3) exist in the registry with `via_device_id` = the heat pump's id. Ventilation, with no module, doesn't.
  - `test_type_change_reparents_the_circuit_device`: register with MK1 = 1, change the parameter to 3, rebuild with `coord._create_device_infos(hass, coord._config)` → no exception, and the child's `parent_device_id` is now the cooling device's.
  - `test_type4_area_copy_only_on_creation`: give heating area "Floor" (the heat pump has none), MK1 = 4 → the new child's `area_id` is Floor's. Then set the child's area to "Attic" via `async_update_child_device` and rebuild → it stays Attic.
  - `test_type4_no_area_copy_when_areas_match`: heating and heat pump both in "Utility" → the child's `area_id is None` (it inherits).
  - `test_cooling_circuit_without_cooling_device_gets_no_device`: patch `has_cooling` to False with MK1 = 3 → `mixing_circuit_1` is not in `device_infos`, and no exception.
  - `test_no_circuit_devices_without_a_config_entry`: the probe coordinator (as in `test_no_child_device_without_a_config_entry`) with MK1 = 1 → no circuit key in `device_infos`.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_coordinator.py::TestMixingCircuitDevices -v`. Expected: FAIL.
- [ ] **Step 3: Implement**:
  - In `_create_device_infos`, after the heat pump: build each via-device info as today, but register it with `_register_device` only when `device_key_active(key)`. Keep the returned ids by key.
  - For `energy_management`, keep `_build_child_device_info(key, heatpump_id)`. It's built, not registered, as today.
  - For each mixing-circuit key that is active, pick the parent id by type (heating / cooling / heat pump). Skip the circuit when that parent id is `None`. Otherwise store `_register_child_device(...)`.
  - Everything stays behind the existing `heatpump_device_id is not None` guard, and `device_infos` is still assigned in one step.
  - The area copy reads `area_id` from the heating and heat pump `DeviceEntry`s.
- [ ] **Step 4: Run** the Step 2 command, then the whole `tests/test_coordinator.py`. Expected: PASS. `TestEnergyManagementChildDevice` and `TestCoordinatorSubDeviceParenting` are unchanged and still pass.
- [ ] **Step 5: Commit** `feat(coordinator): ✨ register mixing circuit child devices by circuit type`.

### Task 3: Move the circuit entities and rename them

**Files:**
- Modify: `custom_components/luxtronik2/number_entities_predefined.py` (circuit curves 283-398; cooling targets 788-835)
- Modify: `custom_components/luxtronik2/select_entities_predefined.py:136-157` (`heating_mode_mk1/2/3`)
- Modify: `custom_components/luxtronik2/sensor_entities_predefined.py:950-1011` (`flow_in_circuitN_temperature`, `flow_in_circuitN_target_temperature`)
- Modify: `custom_components/luxtronik2/translations/{en,de,nl,cs,pl}.json` (the 21 entity names)
- Test: `tests/test_predefined_entities.py` (new `class TestMixingCircuitDevices`, modelled on `TestEnergyManagementDevice` at 543)

**Interfaces:**
- Consumes: Task 1's keys. `device_gate` already exists on `LuxtronikEntityDescription` (`model.py:96`).

- [ ] **Step 1: Write the failing tests**:
  - `test_exactly_these_descriptions_sit_on_each_circuit_device`: for N in 1..3, `_keys_on(DeviceKey[f"mixing_circuit_{N}"]) == {f"heating_curve_circuit{N}_end_temperature", f"heating_curve_circuit{N}_parallel_shift_temperature", f"heating_curve_circuit{N}_night_temperature", f"heating_mode_mk{N}", f"flow_in_circuit{N}_temperature", f"flow_in_circuit{N}_target_temperature", f"cooling_target_temperature_mk{N}"}`.
  - `test_cooling_targets_keep_the_cooling_gate`: each `cooling_target_temperature_mkN` has `device_gate is DeviceKey.cooling` and an unchanged `entity_active`.
  - `test_circuit_names_carry_no_circuit_number`: for every language file and every key above, the `name` contains none of `"1"`, `"2"`, `"3"`, because the device name carries the number.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_predefined_entities.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Change `device_key`** on the 21 descriptions to the circuit's key, and add `device_gate=DeviceKey.cooling` to the three cooling targets. Gates and everything else stay as they are.
- [ ] **Step 4: Set the names.** The same name goes on all three circuits of a key; for `heating_mode_mkN`, change only `name` and keep its `state` block:

| key (N = 1..3) | en | de | nl | cs | pl |
|---|---|---|---|---|---|
| heating_curve_circuitN_end_temperature | Heating curve end point | Heizkurve Endpunkt | Eindpunt verwarmingscurve | Koncový bod topné křivky | Punkt końcowy krzywej grzewczej |
| heating_curve_circuitN_parallel_shift_temperature | Heating curve parallel shift | Heizkurve Parallelverschiebung | Verwarmingscurve parallelle verschuiving | Paralelní posun topné křivky | Równoległe przesunięcie krzywej grzewczej |
| heating_curve_circuitN_night_temperature | Heating curve night reduction | Heizkurve Nachtabsenkung | Verwarmingscurve nachtverlaging | Noční redukce topné křivky | Nocna redukcja krzywej grzewczej |
| heating_mode_mkN | Heating mode | Heizmodus | Verwarmingsmodus | Režim vytápění | Tryb ogrzewania |
| flow_in_circuitN_temperature | Flow temperature | Vorlauf Temperatur | Aanvoertemperatuur | Teplota přívodu | Temperatura zasilania |
| flow_in_circuitN_target_temperature | Flow target temperature | Vorlauf Soll Temperatur | Aanvoer doeltemperatuur | Požadovaná teplota přívodu | Docelowa temperatura zasilania |
| cooling_target_temperature_mkN | Cooling target temperature | Kühlung Ziel | Koeling doeltemperatuur | Požadovaná teplota chlazení | Docelowa temperatura chłodzenia |

- [ ] **Step 5: Run** the Step 2 command, then dispatch the `translation-completeness-reviewer` and `entity-pattern-reviewer` agents on the diff. Expected: PASS, no findings.
- [ ] **Step 6: Commit** `feat(sensor): ✨ move the mixing circuit entities to their circuit device`.

### Task 4: End-to-end setup, docs and full verification

**Files:**
- Test: `tests/test_setup_integration.py` (new tests after the Energy management ones ~549; a `_circuit_client(types: dict[int, int])` helper modelled on `_energy_client`, setting `ID_Einst_MK1Typ_akt` / `ID_Einst_MK2Typ_akt` / `ID_Einst_MK3Typ_akt`)
- Modify: `CLAUDE.md` ("Devices" section)

**Interfaces:**
- Consumes: Tasks 1-3. `_device()` already looks up any key in `CHILD_DEVICE_KEYS` as a child.

- [ ] **Step 1: Write the failing tests**:
  - `test_circuit_entities_sit_on_their_circuit_device`: types {1: 1, 2: 3} → the curve entities sit on MC1, and the MC1 device's parent is heating; the MC2 flow sensor and cooling target sit on MC2, under cooling. No MC3 device.
  - `test_existing_circuit_entity_moves_and_keeps_its_entity_id`: pre-create `number.<prefix>_heating_curve_circuit1_end_temperature` on the heating device with `suggested_object_id="my_curve"` → after setup, `number.my_curve` is on MC1 with the same unique_id, and there's exactly one registry entry (modelled on `test_existing_entity_moves_to_the_child_device_and_keeps_its_entity_id`).
  - `test_circuit_entities_keep_the_heating_area`: heating device in "Floor", heat pump in "Utility", type 1 → `er.async_get_effective_area_id` of a curve entity is Floor's.
  - `test_type4_circuit_takes_the_heating_area`: the same areas, type 4 → the MC1 device's `area_id` is Floor's.
  - `test_unconfigured_circuit_device_is_pruned`: set up with MK1 = 1, change the fake client to 0, reload the entry → no MC1 device and no MC1 entities.
  - `test_type_change_keeps_entity_ids`: set up with MK1 = 1, change to 4, reload → setup succeeds, the MC1 parent is the heat pump, and the curve entity IDs are unchanged.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_setup_integration.py -v`. Expected: the new tests pass once Tasks 1-3 are in. Any failure is a real gap: fix it in the owning task's code.
- [ ] **Step 3: Update CLAUDE.md "Devices"**:
  - `CHILD_DEVICE_KEYS` now holds `energy_management` and `mixing_circuit_1-3`.
  - Circuit devices are parented by type (1/2 heating, 3 cooling, 4 heat pump).
  - Active via-devices are registered early so they can be parents.
  - HA can't reparent a child device, so `_register_child_device` removes it first.
  - An unconfigured circuit has no device info and is pruned.
- [ ] **Step 4: Full verification**: run every command in CLAUDE.md's "Environment and checks". Expected: basedpyright 0 errors, ruff clean, format clean, codespell clean, the full coverage run passes, and `coordinator.py`, `const.py` and the three `*_predefined.py` files are at 100% (`coverage report --include="*/coordinator.py"` etc.).
- [ ] **Step 5: Commit** `docs(coordinator): 📝 describe the mixing circuit devices`.
- [ ] **Step 6: Before the PR** (CLAUDE.md): run `superpowers:requesting-code-review` over the branch, fix Critical/Important findings, then live-verify on the Pi after the user approves the deploy:
  - the circuit devices sit under the right parent, and entities keep their area;
  - an existing device trigger on a moved entity still validates;
  - disabling an MC device hides its entities.

  The PR body ends with `Resolves` only if the user says #880 closes. It doesn't by default, because PRs 2 and 3 follow.
