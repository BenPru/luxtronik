# Energy Management Child Device Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an "Energy management" HA child device under the heat pump and move the 14 Smart Grid / EVU / power limitation entities onto it, without changing any entity ID.

**Architecture:** `DeviceKey.energy_management` is built as a `ChildDeviceInfo` (`parent_device_id` = the heat pump's registry id from `_register_heatpump`) in `LuxtronikCoordinator._create_device_infos`. The moved descriptions only change `device_key`. HA's entity platform registers the child device and re-links existing entities, so there is no migration.

**Tech Stack:** Home Assistant custom integration (min HA 2026.9), Python 3.14, pytest + pytest-homeassistant-custom-component.

**Spec:** `docs/superpowers/specs/2026-11-29-energy-management-device-design.md`

## Global Constraints

- Branch `feat/energy-management-device`. All Python commands go through `"C:\Users\rhamm\anaconda3\envs\py314\python.exe"`, with no `cd` prefix.
- Min HA is 2026.9. `ChildDeviceInfo` is a TypedDict there and a dataclass from 2026.11. Construct it with keyword arguments in one call, never by item assignment afterwards (same rule as `_build_device_info`).
- Entity IDs and unique IDs must not change. No registry migration or `CONFIG_ENTRY_VERSION` bump.
- Device name translations (`device.energy_management.name`): en "Energy", de "Energie", nl "Energie", cs "Energie", pl "Energia". All 5 files change in the same commit.
- `pv_mode_selector` (P0119) stays on `DeviceKey.heatpump`.
- Commits wait for rhammen's explicit approval. Format `<type>(<scope>): <gitmoji> <description>`, with a bullet body and the `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` trailer.
- Every touched file stays at 100% coverage in the full run.

## Review Focus

1. **Config-flow probe without a config entry:** `get_device(DeviceKey.energy_management)` must not raise and must not build a child info without a parent id (it falls back to the bare `DeviceInfo(identifiers=...)`). Tested in Task 1.
2. **An existing install's entity moves device:** a registry entry created on the heat pump device keeps its `entity_id` and gets `device_id` = the child device after setup. Tested in Task 3.
3. **`write` service targeted at the Energy management device id:** it must resolve to the owning entry like the heat pump and its sub-devices do (#780). Tested in Task 3.
4. **`recalculate_evu` by device:** the status sensor that carries the EVU window stays on the heat pump. Targeting the heat pump device must still recalculate it, and the existing test that finds Smart Grid status through the heat pump device must look it up by entity_id instead. Fixed in Task 2.
5. **Area:** with the heat pump in an area, the moved entities' effective area is that area. Tested in Task 3.

---

### Task 1: Energy management child device info

**Files:**
- Modify: `custom_components/luxtronik2/const.py` (`DeviceKey` at line 185; add `CHILD_DEVICE_KEYS` next to it)
- Modify: `custom_components/luxtronik2/coordinator.py` (`device_infos` init at 169, `get_device` at 705, `_create_device_infos` at 731, new `_build_child_device_info` after `_build_device_info`, `device_key_active` at ~1182)
- Modify: `custom_components/luxtronik2/translations/{en,de,nl,cs,pl}.json` (the `device` block)
- Test: `tests/test_const.py` (`TestDeviceKey`), `tests/test_coordinator.py` (`TestDeviceKeyActive`, new `TestEnergyManagementChildDevice` next to `TestCoordinatorSubDeviceParenting`)

**Interfaces:**
- Produces: `DeviceKey.energy_management = "energy_management"`; `CHILD_DEVICE_KEYS: Final[tuple[DeviceKey, ...]] = (DeviceKey.energy_management,)`; `LuxtronikCoordinator._build_child_device_info(self, key: DeviceKey, parent_device_id: str) -> ChildDeviceInfo`; `get_device(...) -> DeviceInfo | ChildDeviceInfo`; `device_infos: dict[DeviceKey, DeviceInfo | ChildDeviceInfo]`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_const.py::TestDeviceKey`:
```python
def test_energy_management(self):
    assert DeviceKey.energy_management == "energy_management"
    assert CHILD_DEVICE_KEYS == (DeviceKey.energy_management,)
```
In `TestDeviceKeyActive`: `test_energy_management_always_active` asserts `coord.device_key_active(DeviceKey.energy_management) is True` on a bare `_make_coordinator()`.

New `TestEnergyManagementChildDevice` in `tests/test_coordinator.py`, reusing `TestCoordinatorSubDeviceParenting._coordinator_with_entry`:
- `test_child_device_is_parented_by_the_heatpump_registry_id`: `info = coord.get_device(DeviceKey.energy_management)`; `info["parent_device_id"] == heatpump.id` (heat pump looked up as in `test_sub_device_links_to_the_heatpump_by_registry_id`); `info["identifiers"] == coord.device_identifiers(DeviceKey.energy_management)`; `info["translation_key"] == "energy_management"`; `"via_device_id" not in info`; `"manufacturer" not in info`.
- `test_child_device_is_kept_in_device_infos`: after `coord.get_device(DeviceKey.heating)`, `DeviceKey.energy_management in coord.device_infos`.
- `test_no_child_device_without_a_config_entry`: entry-less coordinator (as in `test_sub_devices_survive_without_a_config_entry`); `DeviceKey.energy_management not in coord.device_infos` after `get_device(DeviceKey.heating)`; `coord.get_device(DeviceKey.energy_management)` returns a value without `parent_device_id` and does not raise.

A test in `tests/test_const.py` or `tests/test_predefined_entities.py` checks that each of the 5 translation files has `device.energy_management.name` equal to the values in Global Constraints. It reads the JSON the same way `tests/test_lux_overrides.py:105` does.

- [ ] **Step 2: Run them to verify they fail**

Run: `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_const.py tests/test_coordinator.py -k "energy_management or EnergyManagement" -v`
Expected: FAIL with `AttributeError: energy_management` / `ImportError: CHILD_DEVICE_KEYS`.

- [ ] **Step 3: Implement**

- Add `energy_management = "energy_management"` to `DeviceKey` and `CHILD_DEVICE_KEYS` below the enum.
- Add a `device_key_active` branch: `DeviceKey.energy_management` returns True. Each entity keeps its own gate.
- `_build_child_device_info(key, parent_device_id)`: return `ChildDeviceInfo(identifiers=self.device_identifiers(key), name=str(key.value), translation_key=key.value, parent_device_id=parent_device_id)`.
- `_create_device_infos`: after the four via-device sub-devices, `if heatpump_device_id is not None:` add each `CHILD_DEVICE_KEYS` entry built with `_build_child_device_info`. Keep the single assignment to `self.device_infos`.
- Widen the `device_infos` and `get_device` annotations to `DeviceInfo | ChildDeviceInfo`. Import `ChildDeviceInfo` from `homeassistant.helpers.device_registry`.
- Add `"energy_management": {"name": "<value>"}` to the `device` block in all 5 translation files.

- [ ] **Step 4: Run the tests to verify they pass**

Run: same command as Step 2. Expected: PASS. Then run `tests/test_coordinator.py tests/test_diagnostics.py tests/test_init.py -q`. Expected: PASS (diagnostics redacts `device_infos` and must cope with the child entry).

- [ ] **Step 5: Commit (after approval)**

```bash
git add custom_components/luxtronik2/const.py custom_components/luxtronik2/coordinator.py custom_components/luxtronik2/translations tests/test_const.py tests/test_coordinator.py
git commit -m "feat(coordinator): ✨ add an energy management child device"
```

### Task 2: Move the 14 entities onto the device

**Files:**
- Modify: `custom_components/luxtronik2/binary_sensor_entities_predefined.py` (`evu_unlocked`, `evu2`)
- Modify: `custom_components/luxtronik2/sensor_entities_predefined.py:126` (`smart_grid_status`)
- Modify: `custom_components/luxtronik2/select_entities_predefined.py:177` (`smart_grid_mode`; `pv_mode_selector` at 184 stays)
- Modify: `custom_components/luxtronik2/number_entities_predefined.py` (`electrical_power_limitation_value`, `thermal_power_limitation_heating/_water/_cooling`, `smart_grid_heating_reduction`, `smart_grid_heating_increase`, `smart_grid_dhw_increase`)
- Modify: `custom_components/luxtronik2/switch_entities_predefined.py` (`electrical_power_limitation_switch`, `thermal_power_limitation_switch`, `EVU2_MANUAL_SWITCH` at 140)
- Test: `tests/test_predefined_entities.py` (new `TestEnergyManagementDevice`), `tests/test_setup_integration.py:220` (Smart Grid status lookup)

**Interfaces:**
- Consumes: `DeviceKey.energy_management` (Task 1).

- [ ] **Step 1: Write the failing declaration test**

`TestEnergyManagementDevice.test_exactly_these_descriptions_sit_on_the_energy_management_device`. It collects every description from `BINARY_SENSORS`, `SENSORS`, `SELECT_ENTITIES`, `NUMBER_SENSORS`, `SWITCHES` and `EVU2_MANUAL_SWITCH`, and asserts that `{str(d.key) for d in all if d.device_key == DeviceKey.energy_management}` equals:
```python
{
    "smart_grid_mode", "smart_grid_status", "evu_unlocked", "evu2", "evu2_manual",
    "electrical_power_limitation_switch", "electrical_power_limitation_value",
    "thermal_power_limitation_switch", "thermal_power_limitation_heating",
    "thermal_power_limitation_water", "thermal_power_limitation_cooling",
    "smart_grid_heating_reduction", "smart_grid_heating_increase", "smart_grid_dhw_increase",
}
```
A second assertion checks that `pv_mode_selector` stays on `DeviceKey.heatpump`.

- [ ] **Step 2: Run it to verify it fails**

Run: `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_predefined_entities.py -k EnergyManagement -v`
Expected: FAIL (empty set).

- [ ] **Step 3: Set `device_key=DeviceKey.energy_management` on the 14 descriptions**

Where a description relied on the `DeviceKey.heatpump` default (`model.py:91`), add the field explicitly. Change nothing else on those descriptions.

- [ ] **Step 4: Fix `test_evu_recalculation_by_device_skips_smart_grid_status`**

Look up `smart_grid_id` by unique ID through `registry.async_get_entity_id("sensor", DOMAIN, f"sensor.{DOMAIN}_{SensorKey.SMART_GRID_STATUS}")`, using the unique_id form from `__init__.py:783`, instead of through the status sensor's device. Keep the `device_id` call on the heat pump device and its assertion. That still proves the EVU window recalculates by heat pump device. Adjust the docstring, since Smart Grid status no longer sits on that device.

- [ ] **Step 5: Run the predefined, platform and setup tests**

Run: `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_predefined_entities.py tests/test_setup_integration.py tests/test_entity_platforms.py tests/test_switch.py tests/test_number.py tests/test_select.py tests/test_binary_sensor.py tests/test_sensor.py -q` (skip any file that doesn't exist).
Expected: PASS. Any test asserting `device_key == DeviceKey.heatpump/heating/domestic_water` for a moved key gets updated to `energy_management`.

- [ ] **Step 6: Commit (after approval)**

```bash
git add custom_components/luxtronik2/*_entities_predefined.py tests/test_predefined_entities.py tests/test_setup_integration.py
git commit -m "feat(model): ✨ move smart grid, evu and power limitation entities to the energy management device"
```
Body ends with `Refs #880`.

### Task 3: Integration tests for registry behaviour

**Files:**
- Test: `tests/test_setup_integration.py` (new tests next to `test_write_service_device_id_resolves_through_device_registry` at ~440)

**Interfaces:**
- Consumes: Tasks 1-2. Uses `FakeLuxtronikClient`, `_patch_client`, `_make_entry`, and `DEFAULT_PARAMETERS` / `DEFAULT_CALCULATIONS` with `"ID_Einst_SmartGrid": "plus_minus"`, `"ID_WEB_EVUin": True`, `"ID_WEB_HZIO_EVU2": False`, as in `test_evu_recalculation_by_device_skips_smart_grid_status`.

All tests below look up the child device with `dr.async_get(hass).async_get_device(identifiers=entry.runtime_data.device_identifiers(DeviceKey.energy_management))`.

- [ ] **Step 1: Write the tests**

- `test_energy_management_child_device_is_registered_under_the_heatpump`: after setup, the child device exists and its `parent_device_id` is the heat pump device's id. `binary_sensor.luxtronik2_evu_unlocked` and the Smart Grid status sensor have `device_id` = the child's id. `sensor.luxtronik2_status` stays on the heat pump device.
- `test_existing_entity_moves_to_the_child_device_and_keeps_its_entity_id`: before setup, create the heat pump device with `dr.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, f"{serial}_heatpump")})` (serial as the fake client yields; read it from an existing test or compute it the coordinator's way). Register `binary_sensor` / `DOMAIN` / unique_id `binary_sensor.luxtronik2_evu_unlocked` with that `device_id` and a custom `suggested_object_id="my_evu"`. After setup: the same `entity_id` (`binary_sensor.my_evu`) exists, its `device_id` is the child device, and the platform created no second entry for that unique_id.
- `test_moved_entities_inherit_the_heatpump_area`: after setup, set an area on the heat pump device (`ar.async_get(hass).async_create("Utility")`, `dev_reg.async_update_device(heatpump.id, area_id=...)`). Then `er.async_get_effective_area_id(hass, ent_reg.async_get("binary_sensor.luxtronik2_evu_unlocked"))` equals that area id. Check the helper's signature in the installed HA first. If HA 2026.9 lacks it, assert through `dr.async_get_effective_area_id` on the child device instead.
- `test_write_service_accepts_the_energy_management_device_id`: as the existing write test, with `ATTR_DEVICE_ID: child.id`. `write.await_count == 1`.

- [ ] **Step 2: Run them**

Run: `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_setup_integration.py -k "energy_management or child_device or inherit" -v`
Expected: PASS once Tasks 1-2 are in. If one fails, it shows a real behaviour gap, and a passing test is never made to pass by weakening it. Stop and report: the spec's no-migration claim rests on these.

- [ ] **Step 3: Commit (after approval)**

```bash
git add tests/test_setup_integration.py
git commit -m "test(coordinator): ✅ cover the energy management device in the registry"
```

### Task 4: Verification, reviews and live checks

**Files:**
- Commit: `docs/superpowers/specs/2026-11-29-energy-management-device-design.md` and this plan, together with Task 1's commit or as their own `docs(...)` commit, per rhammen's preference.

- [ ] **Step 1: Full checks**

Run each command and confirm the result:
- `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest --cov=custom_components.luxtronik2 --cov-report=term-missing -q`: all pass; `const.py`, `coordinator.py` and every touched `*_entities_predefined.py` at 100%.
- `... -m ruff check custom_components/luxtronik2 tests` and `... -m ruff format --check custom_components/luxtronik2 tests`: clean.
- `... -m basedpyright --pythonpath "C:\Users\rhamm\anaconda3\envs\py314\python.exe" custom_components/luxtronik2`: 0 errors.
- `"C:\Users\rhamm\anaconda3\envs\py314\Scripts\codespell.exe" custom_components/luxtronik2 tests`: clean.

- [ ] **Step 2: Project reviewers**

Dispatch the `translation-completeness-reviewer` and `entity-pattern-reviewer` agents over the branch diff. Fix what they report.

- [ ] **Step 3: Live checks on the Pi (each step after rhammen's approval)**

Deploy with `.claude/deploy-pi.sh`, then restart HA. Confirm:
1. The Energy management device shows under the heat pump, in the heat pump's area, with the 14 entities (as present on the MSW4-16). The entity IDs are unchanged.
2. A device trigger or action that points at the heat pump device and one of the moved entities still validates and runs. Use a temporary test automation, removed afterwards.
3. The device page offers disabling the device as a whole, and disabling it disables its entities. Re-enable afterwards.

Report each result. If check 2 or 3 fails, stop and bring it to rhammen before the PR.

- [ ] **Step 4: Superpowers code review before the PR**

Invoke `superpowers:requesting-code-review` over `origin/main..HEAD`, fix Critical and Important findings, and relay the rest. If decisions remain open, ask first and open the PR afterwards.
