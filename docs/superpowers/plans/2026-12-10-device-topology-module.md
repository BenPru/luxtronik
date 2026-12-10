# Device Topology Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move device build/register/prune code into `devices.py`, described by one `DEVICE_TOPOLOGY` table, with no user-visible change.

**Architecture:** `devices.py` holds the table, `parent_of`, and module functions that take the coordinator as their first argument. The coordinator keeps `device_infos`, `device_identifiers`, `get_device` and a one-line `async_register_devices`; detection (`has_*`, `device_key_active`) stays on it until step 4. `__init__.py` imports the pruning functions by name, like `async_remove_stale_entities`.

**Tech Stack:** Home Assistant custom integration (min HA 2026.9), Python 3.14, pytest + pytest-homeassistant-custom-component.

**Spec:** `docs/superpowers/specs/2026-12-10-device-topology-module-design.md`

## Global Constraints

- Branch `chore/device-topology-module` (exists, no upstream). Never push without approval.
- Every Python command through `"C:\Users\rhamm\anaconda3\envs\py314\python.exe"`; no `cd` prefix; never scope `--cov` below `custom_components.luxtronik2`.
- Commits: `refactor(devices): ♻️ <lowercase imperative>` (tests-only: `test(devices): ✅ ...`, docs: `docs(...): 📝 ...`), bullet body, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- No change in which devices exist, their identifiers, parents, areas, `device_infos` keys, pruning, or log text. The one intended difference: energy management is registered at setup.
- No table field or code path that exists for a single key without a significant benefit.
- Function bodies move as they are (docstrings and comments too), changed only where they read the table or take the coordinator as an argument.
- `devices.py` imports `LuxtronikCoordinator` only under `TYPE_CHECKING`.
- Done = `basedpyright` 0 errors, `ruff check` and `ruff format --check` clean, full coverage run passes, `devices.py` and every touched file at 100%.

## Review Focus

1. A reload on an install where an older release let HA create the energy management device lazily: `register_child_device` must adopt that device (same id, user name and area kept), not remove and re-create it. Test in Task 2.
2. The config-flow probe coordinator (no config entry): `device_infos` holds root + SUB only, and no registry writes happen. Covered by the moved `test_no_child_device_without_a_config_entry` and `test_sub_devices_survive_without_a_config_entry`; they must still pass unchanged.
3. Solar present without hot water: DHW is still registered and solar hangs under it, now through the general rule. Covered by the moved `test_solar_without_hot_water_still_hangs_under_the_dhw_device`.
4. A type 3 (cooling) mixing circuit on a unit without detected cooling: the general rule must not register the cooling device for it. Covered by the moved `test_cooling_circuit_without_cooling_device_gets_no_device`.
5. `get_device` called before `async_register_devices` (lazy path): it still builds the whole map once. Covered by the moved `TestCoordinatorGetDeviceFallback` and `test_inactive_circuit_lookup_does_not_rebuild_the_devices`.

---

### Task 0: Corpus baseline (not committed)

**Files:**
- Create (untracked, never `git add`): `tests/test_zz_corpus_device_tree.py`

The comparison has to run the same file against the old and the new code, so it only uses API that exists in both: `_make_coordinator` (from `tests/test_coordinator.py`), `coordinator.async_register_devices()`, `coordinator.device_infos`, `coordinator.device_identifiers(key)`.

- [ ] **Step 1: Write the capture test**

One test, `test_capture_device_tree(hass)`, skipped unless env var `LUX_DEVICE_TREE_OUT` is set. For every `diagnostics/**/*.json` outside `diagnostics/_duplicates/`:
- Parse `data.parameters/calculations/visibilities`: key `"<idx> <name> "` → `name` (second whitespace token); value string → `None` for `"None"`, else `int`, else `float`, else the string. Imperfect parsing is fine: both runs parse alike.
- Variants: the dump as is, and with `ID_Einst_MK1Typ_akt` forced to each of `1, 2, 3, 4`.
- Per variant: a fresh `MockConfigEntry(domain=DOMAIN, data={CONF_HOST: ..., CONF_PORT: DEFAULT_PORT})` added to `hass`, `coord = _make_coordinator(hass=hass, parameters=..., calculations=..., visibilities=...)`, `coord.config_entry = entry`, `coord.async_register_devices()`.
- Record `{"infos": sorted(device_infos keys), "registry": {key: {"via": <key or None>, "parent": <key or None>}}}` for every `DeviceKey` with a registry device: look up main devices with `async_get_device_by_identifier` and children with `async_get_child_device_by_identifier` (identifier from `device_identifiers(key)`, the entry's id); map `via_device_id`/`parent_device_id` back to a key through the registered ids.
- Catch any exception per variant and record its type name instead, so one odd dump cannot stop the run.
- Write the dict, keys sorted, as JSON to `LUX_DEVICE_TREE_OUT`.

- [ ] **Step 2: Capture the baseline**

Run (PowerShell): `$env:LUX_DEVICE_TREE_OUT="C:\Users\rhamm\AppData\Local\Temp\claude\s\676879213955\scratchpad\device_tree_before.json"; & "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_zz_corpus_device_tree.py -q`
Expected: 1 passed; the JSON holds 5 variants per dump. Spot-check one dump: `energy_management` appears in `infos` but not in `registry`.

---

### Task 1: The topology table

**Files:**
- Create: `custom_components/luxtronik2/devices.py`
- Modify: `custom_components/luxtronik2/coordinator.py` (drop `SUB_DEVICE_KEYS`, `MIXING_CIRCUIT_PARENTS` at ~144-158 and `_mixing_circuit_parent` at ~1233; `_create_device_infos` iterates SUB keys from the table; `device_key_active` calls `parent_of`)
- Modify: `custom_components/luxtronik2/const.py` (drop `CHILD_DEVICE_KEYS` at ~236-248)
- Modify: `custom_components/luxtronik2/text.py`, `custom_components/luxtronik2/__init__.py` (import `CHILD_DEVICE_KEYS` from `.devices`)
- Modify: `custom_components/luxtronik2/registry_cleanup.py` (~263: drop `_MIXING_CIRCUIT_TYPES`, use `MIXING_CIRCUIT_TYPE_PARAMETERS.values()`)
- Modify: `tests/test_const.py` (move the `CHILD_DEVICE_KEYS` order assertion at ~85-92 to `test_devices.py`), `tests/test_init.py`, `tests/test_setup_integration.py` (import path)
- Create: `tests/test_devices.py`

**Interfaces:**
- Produces (in `devices.py`):
  - `class DeviceKind(StrEnum)`: `ROOT = "root"`, `SUB = "sub"`, `CHILD = "child"`
  - `@dataclass(frozen=True, kw_only=True) class DeviceNode`: `kind: DeviceKind`, `parent: DeviceKey | None = None`, `parent_by_type: bool = False`
  - `DEVICE_TOPOLOGY: Final[dict[DeviceKey, DeviceNode]]`, in this order: heatpump ROOT; heating, domestic_water, cooling, ventilation SUB; energy_management CHILD parent heatpump; mixing_circuit_1..3 CHILD `parent_by_type=True`; circulation_pump, solar CHILD parent domestic_water
  - `MIXING_CIRCUIT_PARENTS: Final[dict[LuxMkTypes, DeviceKey]]` (moved unchanged)
  - `CHILD_DEVICE_KEYS: Final[tuple[DeviceKey, ...]]`, derived from the table
  - `def parent_of(coordinator: LuxtronikCoordinator, key: DeviceKey) -> DeviceKey | None`: ROOT → `None`; SUB → `DeviceKey.heatpump`; `parent_by_type` → `MIXING_CIRCUIT_PARENTS.get(coordinator.mixing_circuit_type(key))` (`None` when unused); else `node.parent`

- [ ] **Step 1: Write the failing tests** in `tests/test_devices.py`, class `TestTopologyTable`:
  - `test_every_device_key_has_a_node`: `set(DEVICE_TOPOLOGY) == set(DeviceKey)`
  - `test_only_children_name_a_parent`: for every node, `node.parent is None` unless `node.kind is DeviceKind.CHILD`; every CHILD has `parent` or `parent_by_type`, not both
  - `test_parent_by_type_only_on_mixing_circuits`: `{k for k, n in DEVICE_TOPOLOGY.items() if n.parent_by_type} == set(MIXING_CIRCUIT_TYPE_PARAMETERS)`
  - `test_child_device_keys_order`: the tuple from `test_const.py` (energy_management, mixing_circuit_1, 2, 3, circulation_pump, solar) `== CHILD_DEVICE_KEYS`
  - `test_parent_of` parametrized: heatpump → `None`; cooling → heatpump; solar → domestic_water; energy_management → heatpump; mixing_circuit_1 with `ID_Einst_MK1Typ_akt` = 0 → `None`, 1 → heating, 2 → heating, 3 → cooling, 4 → heatpump, `"heating_cooling"` → heatpump (build with `_make_coordinator(parameters={...})` from `tests/test_coordinator.py`)

- [ ] **Step 2: Run, expect failure**

Run: `& "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_devices.py -q`
Expected: collection error, `ModuleNotFoundError: custom_components.luxtronik2.devices`.

- [ ] **Step 3: Implement** `devices.py` as in the Interfaces block. In `coordinator.py`: `_create_device_infos` builds SUB infos for `key, node in DEVICE_TOPOLOGY.items() if node.kind is DeviceKind.SUB`; `device_key_active`'s mixing-circuit branch uses `parent_of(self, device_key)`. Repoint every `CHILD_DEVICE_KEYS` import to `.devices`. Replace `_MIXING_CIRCUIT_TYPES` in `registry_cleanup.py` with `MIXING_CIRCUIT_TYPE_PARAMETERS.values()` (already imported from `const`, or add the import).

- [ ] **Step 4: Run the full suite with coverage**

Run: `& "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest --cov=custom_components.luxtronik2 --cov-report=term-missing -q`
Expected: all pass; `devices.py`, `coordinator.py`, `registry_cleanup.py`, `const.py` at 100%.

- [ ] **Step 5: Lint, type-check, commit**

`ruff check`, `ruff format`, `basedpyright` (commands in `CLAUDE.md`) clean. Commit `refactor(devices): ♻️ describe the device tree in one topology table`.

---

### Task 2: Build and register devices in `devices.py`

**Files:**
- Modify: `custom_components/luxtronik2/devices.py`
- Modify: `custom_components/luxtronik2/coordinator.py` (remove `_create_device_infos`, `_register_device`, `_register_child_device`, `_build_device_info`, `_build_child_device_info` at ~783-986; `async_register_devices` and `get_device`'s lazy build call `devices.create_device_infos`)
- Modify: `tests/test_coordinator.py` → move classes `TestCoordinatorGetDeviceFallback`, `TestDeviceInfoSerialNumber`, `TestEnergyManagementChildDevice`, `TestMixingCircuitDevices` (with `_MK1`-`_MK3`, `_MIXING_CIRCUIT_KEYS`), `TestCirculationAndSolarDevices`, `TestCoordinatorSubDeviceParenting` to `tests/test_devices.py`
- Test: `tests/test_devices.py`

**Interfaces:**
- Consumes: Task 1's table and `parent_of`.
- Produces (in `devices.py`, bodies moved from the coordinator methods of the same name):
  - `def build_device_info(coordinator: LuxtronikCoordinator, key: DeviceKey, host: str, via_device_id: str | None = None) -> DeviceInfo`
  - `def build_child_device_info(coordinator: LuxtronikCoordinator, key: DeviceKey, parent_device_id: str) -> ChildDeviceInfo`
  - `def register_device(coordinator: LuxtronikCoordinator, hass: HomeAssistant, info: DeviceInfo) -> str | None`
  - `def register_child_device(coordinator: LuxtronikCoordinator, hass: HomeAssistant, key: DeviceKey, parent_device_id: str) -> ChildDeviceInfo`
  - `def create_device_infos(coordinator: LuxtronikCoordinator, hass: HomeAssistant, config: Mapping[str, Any]) -> dict[DeviceKey, DeviceInfo | ChildDeviceInfo]`
  - Coordinator: `async_register_devices()` and `get_device`'s lazy branch set `self.device_infos = create_device_infos(self, self.hass, self._config)`; `coordinator.py` imports it by name (`from .devices import create_device_infos, ...`), which is what the moved tests patch

- [ ] **Step 1: Move the test classes** to `tests/test_devices.py` unchanged except: `coord._build_device_info(...)` → `build_device_info(coord, ...)`; `coord._create_device_infos(hass, coord._config)` → `coord.device_infos = create_device_infos(coord, hass, coord._config)`; `patch.object(coord, "_create_device_infos")` → `patch("custom_components.luxtronik2.coordinator.create_device_infos")`; `TestCoordinatorGetDeviceFallback` patches the same name instead of setting `coord._create_device_infos`.

- [ ] **Step 2: Write the new failing tests** in `TestEnergyManagementChildDevice`:
  - `test_registered_at_setup`: after `coord.async_register_devices()` and before any entity, `dr.async_get(hass).async_get_child_device_by_identifier(next(iter(coord.device_identifiers(DeviceKey.energy_management))), entry.entry_id)` is not `None`, and its `parent_device_id` is the heat pump device's id.
  - `test_adopts_a_device_created_by_its_entity` (Review Focus 1): first create the child as an older release's entity would, `dev_reg.async_get_or_create_child(config_entry_id=entry.entry_id, identifiers=coord.device_identifiers(DeviceKey.energy_management), parent_device_id=<heat pump id>, ...)`, after registering the heat pump the same way the test helpers do; set `name_by_user="EM"` and an area on it. After `coord.async_register_devices()`: the child has the same `id`, `name_by_user == "EM"`, the same `area_id`.

- [ ] **Step 3: Run, expect failure**

Run: `& "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_devices.py -q`
Expected: `ImportError` for `build_device_info`/`create_device_infos`.

- [ ] **Step 4: Implement** the five functions. `create_device_infos` keeps today's structure (build and register the heat pump; build every SUB; without a heat pump id return root + SUB only; otherwise register, then assign the map once in the caller) with these changes:
  - A SUB is registered when `coordinator.device_key_active(key)`, or when some CHILD `c` with `parent_of(coordinator, c) == key` has `device_key_active(c)`. The `domestic_water and has_solar` special case goes.
  - Every CHILD, in table order, is registered with `register_child_device` when `coordinator.device_key_active(key)` and `parent_of(coordinator, key)` was registered. Energy management is no longer only built.

- [ ] **Step 5: Run the full suite with coverage** (command as Task 1 Step 4). Expected: all pass; `devices.py`, `coordinator.py` at 100%.

- [ ] **Step 6: Lint, type-check, commit** `refactor(devices): ♻️ build and register devices from the topology table` (body notes energy management is now registered at setup).

---

### Task 3: Prune devices in `devices.py`

**Files:**
- Modify: `custom_components/luxtronik2/devices.py`
- Modify: `custom_components/luxtronik2/__init__.py` (remove `_child_device_entry` ~212, `_async_remove_empty_dhw_device` ~490, `_identifiers_exists` ~597, `_async_delete_legacy_devices` ~603; import the new names; `_resolve_write_target` calls `child_device_entry`)
- Modify: `tests/test_init.py` → move `TestAsyncDeleteLegacyDevices`, `TestRemoveEmptyDhwDevice` (with whatever helpers they use) to `tests/test_devices.py`; delete `TestIdentifiersExists`; patch targets at ~720, ~757, ~1434 become `custom_components.luxtronik2.async_delete_legacy_devices` / `custom_components.luxtronik2.async_remove_empty_dhw_device`
- Modify: `tests/test_registry_cleanup.py:654` docstring (`__init__._async_remove_empty_dhw_device` → `devices.async_remove_empty_dhw_device`)

**Interfaces:**
- Produces (in `devices.py`):
  - `async def async_delete_legacy_devices(hass: HomeAssistant, config_entry: ConfigEntry, coordinator: LuxtronikCoordinator) -> None`
  - `async def async_remove_empty_dhw_device(hass: HomeAssistant, config_entry: ConfigEntry, coordinator: LuxtronikCoordinator) -> None`
  - `def child_device_entry(hass: HomeAssistant, device_id: str) -> ConfigEntry | None`
- `_identifiers_exists` is dropped: `device_entry.identifiers not in identifiers_list` says the same.
- `async_setup_entry` order unchanged: `coordinator.async_register_devices()`, `async_delete_legacy_devices`, `async_remove_stale_entities`, `async_remove_empty_dhw_device`.

- [ ] **Step 1: Move the tests** and repoint their imports to `custom_components.luxtronik2.devices`; update the three patch targets.

- [ ] **Step 2: Run, expect failure**

Run: `& "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_devices.py tests/test_init.py -q`
Expected: `ImportError` for `async_delete_legacy_devices`.

- [ ] **Step 3: Implement** by moving the bodies.

- [ ] **Step 4: Run the full suite with coverage**. Expected: all pass; `devices.py`, `__init__.py` at 100%. A `_child_device_entry` gap means the write-service tests in `test_init.py` no longer reach it: check their patch targets.

- [ ] **Step 5: Lint, type-check, commit** `refactor(devices): ♻️ prune devices next to where they are built`.

---

### Task 4: Corpus comparison and docs

**Files:**
- Modify: `CLAUDE.md` ("Devices" section)
- Modify (untracked, local only): `docs/superpowers/specs/2026-12-07-architecture-review.md` (step 3 row)
- Delete afterwards: `tests/test_zz_corpus_device_tree.py`

- [ ] **Step 1: Capture after**, as Task 0 Step 2 with `device_tree_after.json`.

- [ ] **Step 2: Compare.** A short script in the scratchpad loads both files and prints every differing variant. Expected: the only difference, on every variant that has a heat pump id, is `registry.energy_management = {"via": null, "parent": "heatpump"}` appearing after; identical `infos`; no exception names. Anything else is a bug: stop and report it. Record the counts (dumps, variants, differences) for the PR.

- [ ] **Step 3: Delete** `tests/test_zz_corpus_device_tree.py`; `git status` shows no stray test file.

- [ ] **Step 4: Update `CLAUDE.md`**: the "Devices" section names `devices.py` and `DEVICE_TOPOLOGY` as where the tree is declared; `_create_device_infos` → `devices.create_device_infos`, which registers every active sub-device and child device at setup (energy management included); `_async_delete_legacy_devices` → `devices.async_delete_legacy_devices`; `_child_device_entry` → `devices.child_device_entry`. Keep everything else in the section.

- [ ] **Step 5: Update the review's step 3 row** to done, with an "as built" note (table + `parent_of`, functions taking the coordinator, energy management registered at setup, corpus result). Not committed: the file is untracked.

- [ ] **Step 6: Final verification**: the full pre-commit checklist from `CLAUDE.md` plus `codespell`.

- [ ] **Step 7: Commit** `docs(claude): 📝 point the device notes at devices.py`.

Before any PR: `superpowers:requesting-code-review` over `origin/main..HEAD` (CLAUDE.md), then ask before pushing.
