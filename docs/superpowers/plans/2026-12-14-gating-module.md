# Gating Module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move the gating engine out of `coordinator.py` into `gating.py` with no behaviour change. On the way, drop the dead absolute firmware bounds, fold the near-duplicate gating tests, and rename the description field `entity_active` to `exists_when`.

**Architecture:** `gating.py` holds module functions that take the coordinator as their first parameter, like `devices.py` (step 3). Inside the module, functions call each other directly. The coordinator keeps one-line delegates only for the names that code outside it calls. The ventilation latch stays on the coordinator as the public attribute `ventilation_detected`.

**Tech Stack:** Python 3.14, Home Assistant custom integration, pytest, `py314` conda env.

**Spec:** `docs/superpowers/specs/2026-12-14-gating-module-design.md`

## Global Constraints

- **Branch and commits:**
  - Branch `chore/gating-module`, based on `main` at 2623823 (#939 merged).
  - Commit after each task (local commits are allowed); never push.
  - Commit format: `<type>(<scope>): <gitmoji> <description>` with a bullet body, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Use a bash heredoc (`git commit -F - <<'EOF'`).
- **Commands:**
  - Run Python as `"C:\Users\rhamm\anaconda3\envs\py314\python.exe"`.
  - Never scope `--cov` below `custom_components.luxtronik2`.
  - Don't start a command with `cd`.
- **No behaviour change.** No detection heuristic, gate, firmware rule, log text or check order changes. A function moves with its docstring and comments.
- **What stays on the coordinator:** `get_value` and the read path, the firmware properties, `room_thermostat_type` and `mixing_circuit_type`.
- **Delegates kept on the coordinator** (the only ones):
  - methods `entity_active`, `entity_supported`, `gate_condition_fails`, `device_key_active`;
  - properties `has_domestic_water`, `solar_ruled_out`.
- **Imports:** `gating.py` imports `devices.parent_of` and `entity_groups.disabled_entity_groups`. It imports `LuxtronikCoordinator` only under `TYPE_CHECKING`.
- Platform tests' `MagicMock` coordinators are not touched.
- **Scratchpad for corpus output:** `C:\Users\rhamm\AppData\Local\Temp\claude\s\795756844510\scratchpad`.

## Review Focus

- **Two config entries (two heat pumps):** the ventilation latch is per coordinator. One unit latching must not switch ventilation on for the other. Pinned in Task 2's `test_ventilation_latch_is_per_coordinator`.
- **A test that patches a coordinator delegate to steer existence now passes without steering anything**, because `gating.entity_supported` calls `gating.device_key_active` directly. Task 3 Step 6 greps for such patches. Each one is rewritten, or proved to still steer by temporarily breaking it.
- **The options dialog's switched-off groups with no config entry** (direct construction, as in the config flow's probe coordinator): `gating.entity_active` must treat `config_entry is None` as "nothing switched off". Pinned in Task 3 by the moved `test_entity_active_without_config_entry`.
- **A description still using the old keyword after the rename:** HA's `frozen_or_thawed` dataclass then raises `TypeError` at import and takes the whole platform down. Task 5 Step 3's grep and the full suite's import of every `*_entities_predefined.py` pin it.
- **The text platform re-checks `entity_active` on every poll** (`text.py:130`). The delegate must keep its exact signature `(description) -> bool`. Pinned by the unchanged `tests/test_text.py` passing in Tasks 3 and 5.

---

### Task 0: Corpus baseline (untracked, never `git add`)

**Files:**
- Create (untracked): `tests/test_zz_corpus_gating_local.py`

- [ ] **Step 1: Write the corpus check**, following `docs/superpowers/plans/2026-12-11-visibility-removal.md` Task 0 Step 1 (`FakeLuxtronikClient` from `tests/test_setup_integration.py`, real `hass`):
  - **Inputs:** parametrize over every `diagnostics/**/*.json`, except `_duplicates/`, `logs/`, `241125_0195/2026-02-04.json` and any file that fails `json.loads`.
  - **Building the data:** fill each group from `data.parameters` / `calculations` / `visibilities`. The name is the second whitespace token of the key. The value is an int, else a float, `None` for `"None"`, else the string. Set `parsed_count=len(group)`.
  - **Per dump, after setup, append a `# <dump path>` section to `<scratchpad>\gating-<label>.txt`**, label from env `CORPUS_LABEL`. The section holds three sorted blocks:
    - `<unique_id> <disabled_by or "enabled">` for every registry entry of the entry;
    - `device <key> parent=<parent_of key or None>` for every key in `coordinator.device_infos`;
    - `answer <name>=<value>` for `has_domestic_water`, `has_cooling`, `has_ventilation`, `has_solar`, `solar_ruled_out`, and `device_key_active:<key>` for every `DeviceKey`.

    Read each answer as `getattr(gating, name)(coordinator)` when `custom_components.luxtronik2.gating` imports and has `name`. Otherwise read the coordinator attribute. The same file then runs on both sides.
- [ ] **Step 2: Run it now, before Task 1**, as the baseline:
  `$env:CORPUS_LABEL="before"; & "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_zz_corpus_gating_local.py -q -p no:cacheprovider`
  Expected: `gating-before.txt` with one section per dump. Record how many dumps failed to set up. In #938, 3 dumps failed with `'1143 (raw: ?)'`; that count must stay the same.

---

### Task 1: One test coordinator builder, and the absolute firmware bounds go

**Files:**
- Modify: `tests/conftest.py`, `tests/test_coordinator.py`, `tests/test_base.py:852`, `tests/test_devices.py:17`, `tests/test_registry_cleanup.py` (local imports, about lines 971, 1003 and 1105), `tests/test_model.py:66-67`, `tests/test_predefined_entities.py` (`TestFirmwareVersionFields`, lines 216-288)
- Modify: `custom_components/luxtronik2/model.py:179-180`, `custom_components/luxtronik2/coordinator.py:787-799`

**Interfaces:**
- Produces: `tests/conftest.py`: `make_coordinator(hass=None, parameters: dict[str, Any] | None = None, calculations: dict[str, Any] | None = None, visibilities: dict[str, Any] | None = None, config_entry: ConfigEntry | None = None) -> LuxtronikCoordinator`. Its body is today's `test_coordinator._make_coordinator`, with `config_entry` passed to the constructor. It is a plain function; later tasks import it with `from conftest import make_coordinator`, the same style `test_devices.py` uses today.

- [ ] **Step 1: Move `_make_coordinator`** to `conftest.make_coordinator`. Replace every call and import of `_make_coordinator` (in `test_coordinator.py`, `test_base.py`, `test_devices.py`, `test_registry_cleanup.py`) with `make_coordinator`. `_make_coordinator_direct` is left alone here.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests -q -p no:randomly`. Expected: 2089 passed, 1 skipped.
- [ ] **Step 3: Delete the absolute bounds:**
  - in `model.py`, the fields `min_firmware_version` and `max_firmware_version`, and any docstring line about them;
  - in `coordinator._is_version_not_compatible`, their two `if` blocks.

  `firmware_series` and the `_minor` pair stay.
- [ ] **Step 4: Delete their tests:**
  - in `test_coordinator.py`: `TestEntityActive.test_version_incompatible`, `test_version_compatible`, `test_max_version_exceeded` (lines about 844-870), and `TestIsVersionNotCompatible.test_min_version_met` / `_not_met` / `test_max_version_met` / `_exceeded` (lines about 2527-2553);
  - in `test_model.py`: the two asserts at 66-67;
  - in `test_predefined_entities.py`: `test_no_description_gates_on_the_absolute_version`, and the two names in the field list at 231-232. Keep `test_all_descriptions_use_version_or_none` for the `_minor` pair.
- [ ] **Step 5: Run the full coverage run, basedpyright, ruff check/format and codespell** (commands in `CLAUDE.md`). Expected: all clean, 100% coverage, test count lower by the deleted tests only.
- [ ] **Step 6: Commit:**
  - `test(coordinator): ✅ share one coordinator builder through conftest`, the Step 1 files only. Make it first, so it can be reverted on its own.
  - `refactor(model): 🔥 drop the absolute firmware bounds`, with the body "no description sets them; the minor pair and firmware_series stay".

---

### Task 2: Capability detection and device gates move to `gating.py`

**Files:**
- Create: `custom_components/luxtronik2/gating.py`
- Create: `tests/test_gating.py`
- Modify: `custom_components/luxtronik2/coordinator.py` (the methods listed below, `__init__` line 188)
- Modify: `tests/test_coordinator.py` (`TestDeviceKeyActive` about 325-565, `TestDetectionMethods` about 2599-2799), `tests/test_devices.py:533`, `tests/test_setup_integration.py:1056`
- Modify: comments that name moved private methods: `coordinator.py` (`has_ventilation` docstring cross-references), `sensor_entities_predefined.py:570`, `select_entities_predefined.py:174`

**Interfaces:**
- Consumes: `make_coordinator` (Task 1).
- Produces, in `gating.py` (all take `coordinator: LuxtronikCoordinator` first):
  - `device_key_active(coordinator, device_key: DeviceKey) -> bool`
  - `has_domestic_water(coordinator) -> bool`
  - `has_solar(coordinator) -> bool`
  - `solar_ruled_out(coordinator) -> bool`
  - `has_cooling(coordinator) -> bool`
  - `has_ventilation(coordinator) -> bool` (reads and sets `coordinator.ventilation_detected`)
  - `detect_cooling_present(coordinator) -> bool`
  - private: `_detect_cooling_mk(coordinator) -> list[LP]`, `_detect_solar_present(coordinator) -> bool`, `_detect_dhw_circulation_pump_present(coordinator) -> bool`, `_mk_type_can_cool(value: Any) -> bool`, `_is_plausible_reading(value: Any) -> bool`
- Produces, on `LuxtronikCoordinator`:
  - `ventilation_detected: bool`, set to `False` in `__init__`;
  - delegates: `device_key_active(self, device_key)` returning `gating.device_key_active(self, device_key)`, and the properties `has_domestic_water` and `solar_ruled_out`, which return the `gating` function's answer.

- [ ] **Step 1: Move the tests first.**
  - **Move** `TestDeviceKeyActive` and `TestDetectionMethods` to `tests/test_gating.py`. Their assertions call the `gating` functions with the coordinator: `gating.has_solar(coord)`, `gating.device_key_active(coord, DeviceKey.cooling)`, `gating._detect_solar_present(coord)`.
  - **Restate as register values where a test stubs a private:** `test_detect_cooling_present_false` / `_true` (they set `coord._detect_cooling_mk`). Drop any that then equal a test already there; `test_detect_cooling_present` / `test_detect_cooling_not_present` cover the same inputs.
  - **Leave** `test_get_device_creates_info` (2753) in `test_coordinator.py`. It is not gating.
  - **Add `test_ventilation_latch_is_per_coordinator`:** two `make_coordinator` builds. One has `calculations={"ID_WEB_Temp_Lueftung_Zuluft": 21.0}`, the other `{"ID_WEB_Temp_Lueftung_Zuluft": 0.0, "ID_WEB_Temp_Lueftung_Abluft": 0.0}`. Assert `gating.has_ventilation(a) is True`, then `gating.has_ventilation(b) is False`, then `b.ventilation_detected is False`.
  - **Add one delegate test per delegate** in `test_coordinator.py`, class `TestGatingDelegates`. Each monkeypatches the `gating` function to a recorder and asserts the coordinator forwards `self` and its arguments and returns the recorder's value.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_gating.py tests/test_coordinator.py -q`. Expected: FAIL with `ModuleNotFoundError` / `ImportError` for `gating`.
- [ ] **Step 3: Create `gating.py`** with the functions above, moved verbatim, with `self` becoming `coordinator`. The module docstring says: what decides whether an entity or device exists on this heat pump; functions take the coordinator; and they call each other directly.
  - Inside the module, `device_key_active` calls `has_domestic_water(coordinator)` etc. directly, and `parent_of(coordinator, device_key)` from `devices`.
  - In `coordinator.py`, the moved methods and properties go and the delegates above come in. `_ventilation_detected` becomes `ventilation_detected`. Imports that are no longer used go (ruff reports them).
- [ ] **Step 4: Update the sites that read removed attributes:**
  - `tests/test_devices.py:533`, which `PropertyMock`s `LuxtronikCoordinator.has_cooling`: patch `gating.has_cooling` with `monkeypatch.setattr`.
  - `tests/test_setup_integration.py:1056`: use `gating.has_solar(entry.runtime_data)`.
  - The comments listed under Files.
- [ ] **Step 5: Run the full coverage run, basedpyright, ruff and codespell.** Expected: all clean; `gating.py` and `coordinator.py` at 100%.
- [ ] **Step 6: Commit** `refactor(coordinator): ♻️ move capability detection and device gates to gating`.

---

### Task 3: Formula, firmware and existence checks move to `gating.py`

**Files:**
- Modify: `custom_components/luxtronik2/gating.py`, `custom_components/luxtronik2/coordinator.py` (`_FORMULA_OPERATORS`, `_evaluate_formula`, `_is_version_not_compatible`, `entity_active`, `entity_supported`, `gate_condition_fails`)
- Modify: `tests/test_gating.py`, `tests/test_coordinator.py` (`TestEvaluateFormula` about 566, `TestEntityActive` about 611-1309, `TestGateOnUnsetKey`, `TestGateConditionFails`, `TestFormulaInOperator`, `TestFormulaExists`, `TestDeviceGate`, `TestDeclaredActiveGates` about 1474-1726, `TestIsVersionNotCompatible` about 2521)
- Modify: `tests/test_predefined_entities.py:333-345`, `tests/test_scop_sensor.py:153-171`

**Interfaces:**
- Consumes: Task 2's `gating.device_key_active`.
- Produces, in `gating.py`:
  - `evaluate_formula(value: Any, formula: str) -> bool | None` (no coordinator; `_FORMULA_OPERATORS` is module-private next to it);
  - `firmware_incompatible(coordinator, description: LuxtronikEntityDescription) -> bool`;
  - `entity_active(coordinator, description: LuxtronikEntityDescription) -> bool`;
  - `entity_supported(coordinator, description: LuxtronikEntityDescription) -> bool`;
  - `gate_condition_fails(coordinator, key: LP | LC, formula: str) -> bool`.
- Produces, on `LuxtronikCoordinator`: delegates `entity_active(self, description)`, `entity_supported(self, description)` and `gate_condition_fails(self, key, formula)`.

- [ ] **Step 1: Move the listed test classes to `tests/test_gating.py`.**
  - **What they call:** the gating functions, e.g. `evaluate_formula(value, formula)` with no coordinator, or `gating.entity_active(coord, desc)`.
  - **`TestDeclaredActiveGates`:** it moves too. It drives real descriptions through `gating.entity_active`.
  - **Fold the duplicates.** Each test that sets `coord._is_version_not_compatible`, `coord.device_key_active` or `coord.get_value` on a `_make_coordinator_direct()` build is restated with `make_coordinator(parameters=..., calculations=...)`. If the restated test then equals one already in the class, drop it:
    - `test_version_not_compatible` (about 1023) is covered by `test_firmware_series` (2588);
    - `test_device_key_not_active` (1233) is covered by `test_device_key_inactive_disables_entity`;
    - `test_entity_active_condition_value_matches` / `_no_match` are covered by `test_entity_active_condition_match` / `_no_match`;
    - `test_entity_active_condition_absent_register` is covered by `test_entity_active_condition_on_absent_register_fails`.

    Keep `test_entity_active_condition_zero_is_not_absent` and `_nonzero_creates_entity`, restated with values. They pin distinct behaviour.
  - **Add the three delegate tests** to `TestGatingDelegates`, in the style of Task 2.
- [ ] **Step 2: Run the two test files.** Expected: FAIL, `AttributeError`, because `gating` has no `entity_active` / `evaluate_formula`.
- [ ] **Step 3: Move the code verbatim** into `gating.py`, with `self` becoming `coordinator`:
  - `self._evaluate_formula(...)` becomes `evaluate_formula(...)`, including the recursive call for `in` / `not_in`;
  - `self._is_version_not_compatible` becomes `firmware_incompatible(coordinator, ...)`;
  - `self.device_key_active` becomes `device_key_active(coordinator, ...)`;
  - `entity_active` reads `coordinator.config_entry`.

  The coordinator keeps only the three delegates. Remove its now-unused imports (`operator`, `Callable` if unused, `disabled_entity_groups`).
- [ ] **Step 4: Update `test_predefined_entities.py:333-345`.**
  - Keep `patch.object(LuxtronikCoordinator, "get_value", ...)`.
  - Replace the `_is_version_not_compatible` and `device_key_active` class patches with `patch.object(gating, "firmware_incompatible", return_value=False)` and `patch.object(gating, "device_key_active", return_value=True)`.
  - Build the coordinator with `make_coordinator()` instead of `object.__new__`.
  - Make the same swap in `test_scop_sensor.py:171`.
- [ ] **Step 5: Run the full coverage run, basedpyright, ruff and codespell.** Expected: all clean, 100%.
- [ ] **Step 6: Check the tests that no longer steer anything:** `grep -rn -E "LuxtronikCoordinator, \"(device_key_active|entity_supported|entity_active|gate_condition_fails|has_domestic_water|solar_ruled_out)\"" tests`.
  - Expected: nothing left that is meant to steer `gating.entity_active` from inside.
  - For each remaining hit, temporarily make its `return_value` the opposite and confirm the test fails. Revert afterwards.
- [ ] **Step 7: Commit** `refactor(coordinator): ♻️ move the formula, firmware and existence checks to gating`. The body names the folded duplicate tests.

---

### Task 4: The hand-built coordinators go

**Files:**
- Modify: `tests/test_coordinator.py` (`_make_coordinator_direct` and its remaining calls, about 23: write, update, shutdown), `tests/test_number.py:92` and its 2 calls, `tests/test_sensor.py:1640` (`_coord_on_firmware`), `tests/test_scop_sensor.py:153` (`_gate_coordinator`)
- Modify: `custom_components/luxtronik2/coordinator.py:162-166` (class-level defaults)

**Interfaces:**
- Consumes: `make_coordinator` (Task 1).
- Produces: `tests/test_coordinator.py`: `_stub_refresh(coord: LuxtronikCoordinator) -> LuxtronikCoordinator`. It sets `async_refresh` and `async_request_refresh` to `AsyncMock()` and returns the coordinator.

- [ ] **Step 1: Replace every remaining `object.__new__(LuxtronikCoordinator)` build** with `make_coordinator(...)`. Where a test awaited the stubbed refreshes, wrap the build in `_stub_refresh`.
  - A test that reads `coord._lock`, `coord.client` etc. keeps working, because the constructor sets them. `make_coordinator`'s `client` is a `MagicMock`.
  - If a test truly needs no `DataUpdateCoordinator` setup, keep its `object.__new__`, with a one-line comment saying why.
- [ ] **Step 2: Run** `"C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests -q`. Expected: all pass.
- [ ] **Step 3: If `grep -rn "object.__new__(LuxtronikCoordinator)" tests` is empty**, delete the class-level defaults block and its comment at `coordinator.py:162-166`. `__init__` already sets all three. If any build survives, leave the block.
- [ ] **Step 4: Run the full coverage run, basedpyright, ruff and codespell.** Expected: all clean, 100%.
- [ ] **Step 5: Commit** `test(coordinator): ✅ build every test coordinator through its constructor`.

---

### Task 5: Rename the description field `entity_active` to `exists_when`

**Files:**
- Modify: `custom_components/luxtronik2/model.py:158` (field) and the comments around it; `timer_schedule_entities_predefined.py:85-90` (its own field); every `*_entities_predefined.py`; `base.py`, `gating.py`, `registry_cleanup.py`, `entity_groups.py`, `text.py` (field reads)
- Modify: every test that declares or reads the field (`test_predefined_entities.py`, `test_sensor.py`, `test_gating.py`, `test_text.py`, …)
- Modify (local, untracked or excluded; not committed): `CLAUDE.md`, `.claude/agents/entity-pattern-reviewer.md`

**Interfaces:**
- Produces: `LuxtronikEntityDescription.exists_when: tuple[EntityActiveCondition, ...] = ()`, and the same field on the timer schedule description.
  - The type alias `EntityActiveCondition` stays.
  - The methods `coordinator.entity_active` and `gating.entity_active` keep their names.

- [ ] **Step 1: Rename the field and every keyword and attribute use:**
  - `entity_active=` becomes `exists_when=`;
  - `.entity_active` without a call becomes `.exists_when`;
  - in comments, "`entity_active` gate" becomes "`exists_when` gate".

  Do **not** touch the calls `entity_active(`, `.entity_active(` or `gating.entity_active`. Rename the private constant `_LIN_GATE`'s comment wording only if it names the field.
- [ ] **Step 2: Run the full coverage run, basedpyright, ruff and codespell.** Expected: all clean, 100%, the same test count as after Task 4.
- [ ] **Step 3: Check nothing was missed:** `grep -rn -E "entity_active=|\.entity_active\b[^(]" custom_components tests`. Expected: no hits.
- [ ] **Step 4: Commit** `refactor(model): 🚚 rename the entity_active field to exists_when`.
- [ ] **Step 5: Update the local docs** (not committed):
  - in `CLAUDE.md`, the gating paragraph moves under a `gating.py` heading, `entity_active=` becomes `exists_when=`, and the sentence on the deprecated absolute firmware pair goes;
  - in `.claude/agents/entity-pattern-reviewer.md`, the same field name change.

---

### Task 6: Corpus after-check and status

**Files:**
- Use (untracked): `tests/test_zz_corpus_gating_local.py`
- Modify (untracked): `docs/superpowers/specs/2026-12-07-architecture-review.md` (step 4 row)

- [ ] **Step 1: Run the after-check:** `$env:CORPUS_LABEL="after"; & "C:\Users\rhamm\anaconda3\envs\py314\python.exe" -m pytest tests/test_zz_corpus_gating_local.py -q -p no:cacheprovider`
- [ ] **Step 2: Compare** `gating-before.txt` and `gating-after.txt` with `fc` or `diff`. Expected: identical. The set-up failure count is the same as in Task 0.
- [ ] **Step 3: Delete** `tests/test_zz_corpus_gating_local.py`.
- [ ] **Step 4: Run the full pre-commit checklist from `CLAUDE.md` once more.** Expected: basedpyright 0 errors; ruff check and format clean; codespell clean; the full coverage run passes with every touched file at 100%.
- [ ] **Step 5: Update the step 4 row of the review doc** to say: second PR built (date), `gating.py` as module functions with 6 delegates, absolute firmware bounds dropped, the `exists_when` rename, test builder in conftest, and corpus identical on N dumps.
