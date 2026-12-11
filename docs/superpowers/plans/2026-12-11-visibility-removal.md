# Visibility Removal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the `ID_Visi_*` enabled-by-default mechanism, gate existence from registers where one decides, and enable the four entities users went looking for (also once for existing installs).

**Architecture:** Existence stays with the declared `entity_active` gates (no coordinator special cases). Enabled-by-default becomes a plain per-description constant (default `True`). The registry cleanup table gains a re-enable action, so the one-off re-enable carries `added_in`/`lifetime` like every other row.

**Tech Stack:** Python 3.14, Home Assistant custom integration, pytest, `py314` conda env.

**Spec:** `docs/superpowers/specs/2026-12-11-visibility-removal-design.md`

## Global Constraints

- Branch `chore/remove-visibility-flags`. Commit after each task (local commits allowed); never push.
- Commit format `<type>(<scope>): <gitmoji> <description>` with a bullet body, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Use a bash heredoc (`git commit -F - <<'EOF'`).
- Commands use `"C:\Users\rhamm\anaconda3\envs\py314\python.exe"`. Never scope `--cov` below `custom_components.luxtronik2`. Don't start commands with `cd`.
- New cleanup rows: `added_in="2026.12.15"` (adjust to the actual release date before the PR), `lifetime=Lifetime.ONE_OFF`.
- Gate formulas copied verbatim: twin `(LP.P1010_IS_TWIN, "!= 0")`; charging pump `(LP.P0085_DHW_CHARGING_PUMP, "== 1")`; LIN `(LC.C0180_HIGH_PRESSURE, "!= 0.0")`; heat source input `(LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE, "!= -50.0")`.
- The re-enable acts only on `disabled_by == RegistryEntryDisabler.INTEGRATION`, never when `entry.pref_disable_new_entities` is true.
- Visibilities stay polled and in the diagnostics download; only decision-making on them goes.

## Review Focus

- **Gate register not returned** (Buderus B1.52 returns no LIN calculations; P0085/P1010 missing on a short read): the entity is not created, and the cleanup does **not** remove its registry entry (only a returned "no" counts). Pinned in Task 2's `test_keeps_entries_when_the_gate_register_is_missing`.
- **User disabled a short-list entity** (`disabled_by=USER`): stays disabled. Pinned in Task 2's `test_reenable_leaves_user_disabled_alone`.
- **"Disable new entities" on the config entry:** HA marks new entities `INTEGRATION` too; the re-enable must not override that. Pinned in Task 2's `test_reenable_skips_when_new_entities_are_disabled`.
- **Re-enable on an entity not in the registry** (fresh install): nothing happens, no error. Pinned in Task 2's `test_reenable_skips_unregistered`.
- **A controller without V0250** after solar no longer reads it: `solar_ruled_out` follows P0882 being returned. Pinned in Task 3's `test_solar_ruled_out_needs_p0882_returned`.

---

### Task 0: Corpus baseline (untracked, never `git add`)

**Files:**
- Create (untracked): `tests/test_zz_corpus_entity_set_local.py`

- [ ] **Step 1: Write the corpus check** on `tests/test_setup_integration.py`'s `FakeLuxtronikClient` and real `hass`, as in `docs/superpowers/plans/2026-12-07-entity-existence-predicate.md` Task 4 Step 1:
  - parametrize over every `diagnostics/**/*.json`, except `_duplicates/`, `logs/`, `241125_0195/2026-02-04.json` and any file that fails `json.loads`;
  - fill each group from `data.parameters` / `calculations` / `visibilities` (name = second whitespace token of the key; value = int, then float, `None` for `"None"`, else the string; `parsed_count=len(group)`);
  - set up the entry and append `<unique_id> <disabled_by or "enabled">` lines, sorted, under a `# <dump path>` header, to `C:\Users\rhamm\AppData\Local\Temp\claude\s\758154190346\scratchpad\entities-<label>.txt`, label from env `CORPUS_LABEL`.
- [ ] **Step 2: Run it now, before Task 1**, as the baseline (HEAD = main plus the design doc):
  `$env:CORPUS_LABEL="before"; & "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_zz_corpus_entity_set_local.py -q -p no:cacheprovider`
  Expected: the file exists with one section per dump. Report how many dumps failed to set up.

---

### Task 1: New existence gates and the short list's code default

**Files:**
- Modify: `custom_components/luxtronik2/sensor_entities_predefined.py` (compressor 2 at ~283-300, heat source input ~242, heat output ~604, heat source output ~884, power consumption ~904, the LIN sensors)
- Modify: `custom_components/luxtronik2/binary_sensor_entities_predefined.py` (`dhw_charging_pump`, `compressor_heater`)
- Test: `tests/test_predefined_entities.py` (new class `TestVisibilityReplacementGates`)

**Interfaces:**
- Produces: `NEWLY_GATED_KEYS` is **not** defined here; Task 2 lists the keys itself. The gates below are what Task 2's cleanup reads through `description.entity_active`.

- [ ] **Step 1: Write the failing declaration tests** in `tests/test_predefined_entities.py`, using `_all_descriptions()`:

```python
_LIN_KEYS = {SK.HIGH_PRESSURE, SK.LOW_PRESSURE, SK.SUCTION_COMPRESSOR_TEMPERATURE,
             SK.SUCTION_EVAPORATOR_TEMPERATURE, SK.COMPRESSOR_HEATING_TEMPERATURE,
             SK.OVERHEATING_TEMPERATURE, SK.OVERHEATING_TARGET_TEMPERATURE, SK.COMPRESSOR_HEATER}

class TestVisibilityReplacementGates:
    def test_compressor2_counters_need_a_twin(self):
        for key in (SK.COMPRESSOR2_OPERATION_HOURS, SK.COMPRESSOR2_IMPULSES):
            assert (LP.P1010_IS_TWIN, "!= 0") in _descr(key).entity_active
    def test_charging_pump_needs_p0085_charging(self):
        assert (LP.P0085_DHW_CHARGING_PUMP, "== 1") in _descr(SK.DHW_CHARGING_PUMP).entity_active
    def test_lin_group_needs_a_high_pressure_reading(self):
        for key in _LIN_KEYS:
            assert (LC.C0180_HIGH_PRESSURE, "!= 0.0") in _descr(key).entity_active
    def test_heat_source_input_needs_a_wired_sensor(self):
        assert (LC.C0019_HEAT_SOURCE_INPUT_TEMPERATURE, "!= -50.0") in _descr(
            SK.HEAT_SOURCE_INPUT_TEMPERATURE).entity_active
    def test_sought_entities_start_enabled(self):
        for key in (SK.HEAT_SOURCE_INPUT_TEMPERATURE, SK.HEAT_SOURCE_OUTPUT_TEMPERATURE,
                    SK.CURRENT_POWER_CONSUMPTION, SK.CURRENT_HEAT_OUTPUT):
            assert _descr(key).entity_registry_enabled_default is not False
```

  `_descr(key)` is a module helper returning the single description with that key (assert exactly one).

- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_predefined_entities.py::TestVisibilityReplacementGates -v`. Expected: 5 FAIL.
- [ ] **Step 3: Add the gates** (formulas from Global Constraints) to those descriptions. Append to an existing `entity_active` tuple rather than replacing it. Drop `entity_registry_enabled_default=False` from the four short-list descriptions. Leave their `visibility=` lines (Task 4 removes them). Add a short comment above the LIN group: series 1 controllers read 0.0 on every LIN register; the high pressure never reads 0 on a refrigerant circuit.
- [ ] **Step 4: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_predefined_entities.py tests/test_coordinator.py tests/test_sensor.py tests/test_entity_platforms.py -q`. Expected: all pass. Fix any test whose fixture creates one of these entities without the gate register (add the register to its data).
- [ ] **Step 5: Commit** `feat(sensor): ✨ gate twin, charging pump, LIN and heat source input entities on their registers` (body: the gates, the four sought entities enabled, #895).

---

### Task 2: Re-enable action and the two one-off cleanup rows

**Files:**
- Modify: `custom_components/luxtronik2/registry_cleanup.py`
- Test: `tests/test_registry_cleanup.py`

**Interfaces:**
- Consumes: the gates from Task 1 (`description.entity_active`) and `LuxtronikCoordinator.gate_condition_fails(key, formula) -> bool`.
- Produces:
  - `class Reenable(NamedTuple): platform: Platform; key: str; log: str`
  - `CleanupRule.candidates: Callable[[CleanupContext], Iterable[Removal | Reenable]]`
  - rows `NEWLY_GATED_ENTITIES` (name `"newly_gated_entities"`) and `SOUGHT_ENTITIES_ENABLED` (name `"sought_entities_enabled"`, issue `"#895"`), both appended to `CLEANUP_RULES`, ONE_OFF, `added_in="2026.12.15"`.

- [ ] **Step 1: Write the failing tests.** In `_mock_entry` set `entry.pref_disable_new_entities = False` (a MagicMock attribute is truthy). In `_fake_registry`, let `ent_reg.async_get(entity_id)` return a `MagicMock(disabled_by=...)` from an optional `disabled: dict[str, RegistryEntryDisabler | None]`. Add to `TestRunner`:
  - `test_reenable_clears_integration_disabled`: an entry disabled by `INTEGRATION` → `async_update_entity(entity_id, disabled_by=None)` called once, log line written.
  - `test_reenable_leaves_user_disabled_alone`: `USER` → `async_update_entity` not called.
  - `test_reenable_skips_enabled`: `None` → not called (idempotent).
  - `test_reenable_skips_when_new_entities_are_disabled`: `entry.pref_disable_new_entities = True`, `INTEGRATION` → not called.
  - `test_reenable_skips_unregistered`: not in the registry → not called, no error.

  New class `TestNewlyGatedEntities`, building coordinators like `TestRemoveChargingPumpCirculationSensor._coordinator`:
  - `test_removes_compressor2_on_a_single_compressor_unit`: P1010 = 0 → removes `sensor.luxtronik2_compressor2_operation_hours` and `sensor.luxtronik2_compressor2_impulses`.
  - `test_keeps_compressor2_on_a_twin`: P1010 = 1 → nothing removed.
  - `test_removes_the_charging_pump_on_a_circulation_unit`: P0085 = 0 → removes `binary_sensor.luxtronik2_dhw_charging_pump`.
  - `test_removes_the_lin_group_on_a_series_1_unit`: `ID_WEB_LIN_HD` = 0.0 plus every LIN calculation 0.0 → removes all eight LIN entries (sensor and binary_sensor unique ids).
  - `test_removes_heat_source_input_without_a_sensor`: `ID_WEB_Temperatur_TWE` = -50.0 → removed.
  - `test_keeps_entries_when_the_gate_register_is_missing`: empty data → nothing removed.

  `TestSoughtEntitiesEnabled`: with all four short-list entries registered and `INTEGRATION`-disabled, running `(SOUGHT_ENTITIES_ENABLED,)` updates exactly those four.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_registry_cleanup.py -q`. Expected: the new tests fail (`Reenable` / rows not defined).
- [ ] **Step 3: Implement** in `registry_cleanup.py`:
  - `Reenable` next to `Removal`. The runner `async_remove_stale_entities` keeps its name: on a `Removal` it behaves as today; on a `Reenable` it does nothing when `entry.pref_disable_new_entities`, else if `ent_reg.async_get(entity_id)` has `disabled_by is er.RegistryEntryDisabler.INTEGRATION`, calls `ent_reg.async_update_entity(entity_id, disabled_by=None)` and logs. Update its docstring to "apply every rule's removals and re-enables, in table order".
  - `_newly_gated(ctx)`: over `(Platform.SENSOR, SENSORS)` and `(Platform.BINARY_SENSOR, BINARY_SENSORS)`, for descriptions whose key is in a module tuple `_NEWLY_GATED_KEYS` (the 12 keys of Task 1: compressor 2 ×2, charging pump, LIN ×8, heat source input), yield `Removal(platform, key, "Removed %s - this heat pump does not have it")` when `any(ctx.coordinator.gate_condition_fails(k, f) for k, f in description.entity_active)`. Comment: until 2026.12 these existed on every unit, mostly disabled by a visibility flag; the gates now keep them off, and their entries would linger as "no longer provided".
  - `_sought_entities(_ctx)`: yields `Reenable(Platform.SENSOR, key, "Enabled %s - it now starts enabled (#895)")` for the four keys. Comment: users went looking for these (#76, #504, #528, #895); a new default only reaches new registrations.
- [ ] **Step 4: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_registry_cleanup.py tests/test_init.py tests/test_setup_integration.py -q`. Expected: all pass, `TestRetirement` included.
- [ ] **Step 5: Commit** `feat(registry_cleanup): ✨ re-enable the sought sensors and drop newly gated entries`.

---

### Task 3: Solar without V0250

**Files:**
- Modify: `custom_components/luxtronik2/coordinator.py` (`_detect_solar_present` ~1364, `solar_ruled_out` ~1236)
- Modify: `custom_components/luxtronik2/registry_cleanup.py` (`_SOLAR_VISIBILITIES`, `_undetected_solar` ~213-235)
- Test: `tests/test_coordinator.py` (`TestDetectionMethods` ~2778), `tests/test_devices.py` (~604, ~857), `tests/test_registry_cleanup.py` (`TestRemoveUndetectedSolarEntities` ~648)

- [ ] **Step 1: Rewrite the solar tests first:**
  - `TestDetectionMethods`: replace the `ID_Visi_Solar` cases with P0882 (`ID_BSTD_Solar`) > 0.01 → present, and buffer temperature (`ID_WEB_Temperatur_TSS`) not in (0.0, 150.0) → present. Add `test_v0250_alone_is_not_solar`: visibilities `{"ID_Visi_Solar": 1}`, P0882 0, buffer 150.0 → `has_solar is False`.
  - `test_solar_ruled_out_needs_p0882_returned`: P0882 absent → `solar_ruled_out is False`; P0882 = 0 and buffer 150.0 → `True`.
  - `test_devices.py`: drive solar with P0882 instead of `ID_Visi_Solar`.
  - `TestRemoveUndetectedSolarEntities`: assert the removed keys are exactly the keys of descriptions with `device_key == DeviceKey.solar` on binary_sensor, number and sensor.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_coordinator.py::TestDetectionMethods tests/test_devices.py tests/test_registry_cleanup.py -q`. Expected: the V0250-alone and P0882-guard tests fail.
- [ ] **Step 3: Implement:**
  - drop the `LV.V0250_SOLAR` term from `_detect_solar_present` (keep its docstring's evidence notes, minus the flag);
  - `solar_ruled_out` returns `self.get_value(LP.P0882_SOLAR_OPERATION_HOURS) is not None and not self.has_solar`, with the docstring reasoning moved to P0882;
  - `_undetected_solar` selects `description.device_key == DeviceKey.solar`; delete `_SOLAR_VISIBILITIES`.
- [ ] **Step 4: Run** the Step 2 command plus `tests/test_init.py`. Expected: all pass.
- [ ] **Step 5: Commit** `refactor(coordinator): ♻️ detect solar without the visibility flag`.

---

### Task 4: Remove the visibility mechanism

**Files:**
- Modify: `custom_components/luxtronik2/model.py` (fields at 143-144; `EntityActiveCondition` at 49; `keys` at 80; `entity_registry_enabled_default` at 189; the `entity_active` comment)
- Modify: `custom_components/luxtronik2/base.py:152-156`
- Modify: `custom_components/luxtronik2/coordinator.py` (`entity_visible`, `_special_visibility`, `_visibility_flag_set`; rename `_evaluate_visibility_formula` → `_evaluate_formula`; the `LV` import)
- Modify: `custom_components/luxtronik2/const.py` (delete `class LuxVisibility`), `common.py` (drop `LV` from type hints), `water_heater.py:70,86`
- Modify: every `*_entities_predefined.py` (drop `visibility=` / `visibility_formula=` lines and the `LV` import)
- Test: `tests/test_predefined_entities.py`, `tests/test_coordinator.py`, `tests/test_base.py`, `tests/test_const.py`, `tests/test_model.py`, `tests/test_number.py`, other tests importing `LuxVisibility`

**Interfaces:**
- Produces: `LuxtronikEntityDescription.entity_registry_enabled_default: bool = True`; `EntityActiveCondition = tuple[LuxParameter | LuxCalculation, str]`; `LuxtronikCoordinator._evaluate_formula(value, formula) -> bool | None` (same behaviour, new name).

- [ ] **Step 1: Write the guard test** in `tests/test_predefined_entities.py`, replacing `TestVisibilityGates`' first, second and last tests (keep the formula/decoding tests, minus `LuxVisibility` in the isinstance check):

```python
def test_nothing_decides_on_a_visibility_register(self):
    """ID_Visi_* flags read 0 with the hardware present and 1 without it
    (corpus, 2026-12); no gate or presence requirement may name one."""
    offenders = [
        (type(d).__name__, d.key, key)
        for d in _all_descriptions()
        for key in [k for k, _f in d.entity_active]
        + [k for r in (d.required_registers or ()) for k in r.keys]
        if str(key).startswith("visibilities.")
    ]
    assert offenders == []
    assert not hasattr(_all_descriptions().__next__(), "visibility")
```

- [ ] **Step 2: Run it.** Expected: FAIL on the `hasattr` line.
- [ ] **Step 3: Remove** as listed under Files.
  - `base.py`: delete the `entity_visible` block. The description's value is used as is.
  - Delete the tests of removed code: `TestEntityVisible` (test_coordinator), the `entity_visible` tests in `test_base.py` (~588-685), `TestLuxVisibility` and `TestLuxVisibilityMatchesLibrary` plus the `_special_visibility` test (~620) in `test_const.py`, and `LuxVisibility` from `test_const.py`'s duplicate-value loop (~642).
  - Drop `entity_visible` mocks (`coord.entity_visible.return_value`) where tests set them.
  - Tests that only fill `visibilities` data stay.
- [ ] **Step 4: Run** the full suite: `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest --cov=custom_components.luxtronik2 --cov-report=term-missing -q`. Expected: all pass, 100% on every file. Also run `-m basedpyright --pythonpath "C:\Users\rhamm\anaconda3\envs\py314\python.exe" custom_components/luxtronik2` (0 errors) and `-m ruff check custom_components/luxtronik2 tests` (clean). `rg "LuxVisibility|entity_visible|_special_visibility|visibility_formula" custom_components tests` must return nothing.
- [ ] **Step 5: Commit** `refactor(model): 🔥 remove the visibility flags` (body: the flags only set enabled-by-default and were mostly wrong in the corpus; existence gates replace the ones that mattered; visibilities stay in diagnostics).

---

### Task 5: Corpus after-check, docs, verification

**Files:**
- Modify: `CLAUDE.md` (lines 42, 44, 53, 54 and 75: no `visibility` key on descriptions, no `entity_visible`, no `LuxVisibility` in `get_value`'s keys; enabled-by-default is a description constant)
- Modify: `.claude/agents/entity-pattern-reviewer.md` items 3 and 6 (drop `visibility`; formulas live in `entity_active`)
- Modify: `ADVANCED_FEATURES.md:343` (second heat generator entities exist on every unit; they no longer hide on a flag)
- Modify (untracked, not committed): `docs/superpowers/specs/2026-12-07-architecture-review.md` (step 4 row: first PR done, with corpus result)
- Delete afterwards: `tests/test_zz_corpus_entity_set_local.py`

- [ ] **Step 1: Run the corpus check** with `$env:CORPUS_LABEL="after"`. Diff `entities-before.txt` against `entities-after.txt` (full scratchpad paths). Expected differences, nothing else:
  - lost entities: the 12 newly gated keys, only where their gate register reads no or was not returned (the Buderus B1.52 dump returns no LIN calculations);
  - `INTEGRATION` → `enabled`: entities that lost a visibility flag, plus the four sought ones.

  Report any other line with its dump.
- [ ] **Step 2: Delete** the corpus test file; `git status` shows no stray test file.
- [ ] **Step 3: Update the docs** listed under Files; run `"C:\Users\rhamm\anaconda3\envs\py314\Scripts\codespell.exe" custom_components/luxtronik2 tests` and `-m ruff format --check custom_components/luxtronik2 tests`. Both clean.
- [ ] **Step 4: Commit** `docs(coordinator): 📝 describe entity defaults without visibility flags`.
- [ ] **Step 5: Before any PR**, run `superpowers:requesting-code-review` over `main..HEAD` (CLAUDE.md), relay the findings, and ask before pushing.
