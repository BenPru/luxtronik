# Step 4, second PR: gating module — design

Architecture review step 4 (`2026-12-07-architecture-review.md`), second PR. The first PR (#938)
removed the visibility flags, and #939 carries its review follow-ups. This PR is a refactor: on
every install the same entities and devices exist, the capability answers are the same, and the
same lines are logged.

## Intent

`coordinator.py` (1429 lines) has five jobs: polling, writing, firmware, device glue and the
gating engine (review finding #5). The gating is about 350 lines in one class with the rest:

- the formula evaluator (`_FORMULA_OPERATORS`, `_evaluate_formula`);
- firmware compatibility (`_is_version_not_compatible`);
- existence (`entity_active`, `entity_supported`, `gate_condition_fails`);
- device gates (`device_key_active`);
- capability detection: `has_domestic_water`, `has_cooling`, `has_ventilation` with its latch,
  `has_solar`, `solar_ruled_out`, `detect_cooling_present`, `_detect_cooling_mk`,
  `_detect_solar_present`, `_detect_dhw_circulation_pump_present`, `_mk_type_can_cool` and
  `_is_plausible_reading`.

Its tests build coordinators through `object.__new__` and replace private methods
(`_is_version_not_compatible`, `_detect_cooling_mk`). The constructor-based builder
`_make_coordinator` lives in `test_coordinator.py`, and `test_base.py`, `test_devices.py` and
`test_registry_cleanup.py` import it from there. `_make_coordinator_direct` exists twice, in
`test_coordinator.py` and `test_number.py`, and `test_predefined_entities.py` has a third
inline `object.__new__` build.

The point: reading or changing "does this entity or device exist" means reading one module, and
testing it needs only register values, not a hand-assembled coordinator.

## Goals

1. `custom_components/luxtronik2/gating.py` owns everything in the list above.
2. The formula evaluator becomes a module-level function, `evaluate_formula(value, formula) ->
   bool | None`, with no coordinator. Its tests call it directly.
3. One test builder, `make_coordinator(...)` in `tests/conftest.py`, built through the real
   constructor. It replaces `_make_coordinator` and both `_make_coordinator_direct` copies, and
   the inline build in `test_predefined_entities.py` where the test only needs data.
4. The tests for moved code move to `tests/test_gating.py`. Near-duplicates go on the way. Most
   pairs are a data-driven test plus a copy that stubs private methods, for example
   `test_version_incompatible` and `test_version_not_compatible`, or the
   `test_entity_active_condition_match` / `_value_matches` families. Restating the copy as
   register values makes it identical to its twin, so only one is kept.
5. **The absolute firmware bounds go.** `min_firmware_version` / `max_firmware_version` are
   deprecated for descriptions, no description sets them, and
   `test_predefined_entities.py:231/283` guards that. So the two fields go from `model.py`,
   their two branches from the firmware check, and their tests and the guard go too. The
   `_minor` pair and `firmware_series` stay. This changes no behaviour: no description sets
   the bounds.
6. **The description field `entity_active` is renamed `exists_when`.** It is a register gate
   ("exists when P1010 != 0"), and the method of the same name reads it: `entity_active()`
   loops over `description.entity_active`.
   - The rename also covers the timer schedule description's own field of that name, in
     `timer_schedule_entities_predefined.py`.
   - The methods `entity_active` / `gating.entity_active` keep their names: callers ask "is
     this entity active", which is the right question.
   - *Call made in the design:* the name `exists_when`, as the review proposed. It reads as the
     declaration does.
   - It is one mechanical commit, the last on the branch, so that the extraction commits
     before it are easy to review.

## Non-goals and anti-goals

- **No behaviour change.** No detection heuristic, gate, firmware rule or log text changes, nor
  the order in which conditions are checked. A function moves with its docstring and comments.
- **Staying on the coordinator:**
  - `get_value` and the read path;
  - the firmware properties (`firmware_version`, `firmware_package_version`,
    `firmware_series`, `firmware_version_minor`, `is_buderus_firmware`), which other code reads;
  - `room_thermostat_type`;
  - `mixing_circuit_type`. It decodes a register for `devices.py`, and gating reads it through
    `devices.parent_of`.
- **Callers don't change.** `base.py`, `devices.py`, `text.py`, `registry_cleanup.py`,
  `config_flow.py` and the platform tests' fake coordinators keep calling the coordinator by
  the same names.
- **In scope at the user's request (2026-12-14), because they fit:** the backlog items "rename
  the `entity_active` field", "drop the absolute `min/max_firmware_version`" and the
  near-duplicate gating tests (goals 4-6). Near-duplicates outside gating (write, update,
  detection-of-time) stay out.
- **Anti-goal:** any difference, on any corpus dump, in the entity set, the device tree or a
  capability answer.
- **Anti-goal:** a delegate on the coordinator that nothing outside `gating.py` needs.

## Approaches considered

| Approach | Trade-off |
|---|---|
| **A. Module functions taking the coordinator; the coordinator keeps one-line delegates for the names callers use** (chosen) | Matches step 3 (`devices.py`). No caller or fake coordinator changes, so a behaviour difference stands out. The coordinator remains the entry point. |
| B. A `Gating` object owned by the coordinator (`coordinator.gating`), reading through a function it is given | It could be tested without a coordinator. But about 40 call sites and every fake coordinator change, and the object needs the firmware properties and `mixing_circuit_type` from the coordinator anyway. More churn for little gain. |
| C. Pure functions over a data snapshot, with the coordinator keeping the methods | The ventilation latch, the options dialog's entity groups and the firmware properties all live on the coordinator, so most functions would still need it. Only the evaluator gains, and goal 2 already covers that. |

The user picked A on 2026-12-14.

## Design

### The module

`gating.py` holds module functions whose first parameter is the coordinator. They read through
the coordinator's public surface only:

- `get_value`;
- the firmware properties;
- `config_entry` (for `disabled_entity_groups`);
- `mixing_circuit_type`, via `devices.parent_of(coordinator, key)`;
- the ventilation latch (below).

Inside `gating.py`, functions call each other directly, never back through the coordinator's
delegates. `entity_supported` calls `gating.device_key_active`, not
`coordinator.device_key_active`. Otherwise the module would bounce back into the class it was
taken from.

Imports: `coordinator.py` imports `gating`, and `gating.py` imports `devices` (for
`parent_of`), with `LuxtronikCoordinator` under `TYPE_CHECKING` only, as `devices.py` already
does. There is no cycle at runtime.

| Today (coordinator) | In `gating.py` | Delegate kept on the coordinator |
|---|---|---|
| `_FORMULA_OPERATORS`, `_evaluate_formula` | `evaluate_formula(value, formula)` (no coordinator) | no |
| `_is_version_not_compatible` | `firmware_incompatible(coordinator, description)` | no |
| `entity_active` | `entity_active(coordinator, description)` | yes |
| `entity_supported` | `entity_supported(coordinator, description)` | yes (`config_flow.py`) |
| `gate_condition_fails` | `gate_condition_fails(coordinator, key, formula)` | yes (`registry_cleanup.py`) |
| `device_key_active` | `device_key_active(coordinator, device_key)` | yes (`devices.py`, `text.py`) |
| `has_domestic_water` | `has_domestic_water(coordinator)` | yes, as a property (`devices.py`) |
| `solar_ruled_out` | `solar_ruled_out(coordinator)` | yes, as a property (`devices.py`, `registry_cleanup.py`) |
| `has_solar`, `has_cooling`, `has_ventilation`, `detect_cooling_present` | same names, taking the coordinator | no: only gating and tests read them |
| `_detect_cooling_mk`, `_detect_solar_present`, `_detect_dhw_circulation_pump_present`, `_mk_type_can_cool`, `_is_plausible_reading` | private module functions, same names | no |

The rule behind the last column: keep a delegate only where code outside `coordinator.py` and
`gating.py` calls the name today. That covers production code, plus any fake coordinator in the
tests that stands in for one.

### The ventilation latch

It stays per config entry, as state on the coordinator. It becomes a public attribute,
`ventilation_detected: bool`, set in `__init__`. `gating.has_ventilation` reads it and sets it
to True. Its long docstring moves with the function, and the attribute's comment points there.
A module-level cache keyed by coordinator was considered and rejected: it is a second lifetime
to manage, for no benefit.

### Tests

- New `tests/test_gating.py`: the tests of the moved code move here from `test_coordinator.py`.
  They call `gating.<function>(coordinator, ...)`, or `evaluate_formula(...)` directly. Tests of
  the delegates stay in `test_coordinator.py`, one per delegate: each checks the delegate
  forwards its arguments and returns the answer.
- Tests that replace a private method on an instance (`coord._is_version_not_compatible = ...`,
  `coord._detect_cooling_mk = ...`) state the input as register values instead, where that is
  practical. Where a test really needs to stub a step, it patches the `gating` module function
  (`monkeypatch.setattr(gating, "device_key_active", ...)`).
- `test_predefined_entities.py:333-345` (patches `get_value`, `_is_version_not_compatible` and
  `device_key_active` on the class) and `test_scop_sensor.py:171` (patches
  `LuxtronikCoordinator.device_key_active`) steer existence through the coordinator. Since
  `entity_supported` now calls the `gating` functions directly, they patch
  `gating.firmware_incompatible` / `gating.device_key_active` instead. `get_value` stays a
  coordinator patch.
- `make_coordinator(hass=None, parameters=None, calculations=None, visibilities=None,
  config_entry=None)` goes in `tests/conftest.py`, with the body of today's `_make_coordinator`.
  `test_base.py`, `test_devices.py` and `test_registry_cleanup.py` import it from `conftest` (or receive it as a
  fixture; the builder decides). The `object.__new__` builders go, except where a test needs a
  coordinator with no `DataUpdateCoordinator` setup. Each one that survives gets a one-line
  comment saying why.
- The platform tests' `MagicMock` coordinators are not touched.
- More sites the same rules decide (found in the builder check):
  - `test_devices.py:533` patches `LuxtronikCoordinator.has_cooling` with a `PropertyMock`.
    With no delegate left, it uses register values or patches `gating.has_cooling`.
  - `test_setup_integration.py:1056` reads `entry.runtime_data.has_solar`. It becomes
    `gating.has_solar(entry.runtime_data)`.
  - `test_scop_sensor.py:153` (`_gate_coordinator`) and `test_sensor.py:1640`
    (`_coord_on_firmware`) are two more `object.__new__` builds, so the builder rule applies.
- *Call made in the design:* the write, update and shutdown tests in `test_coordinator.py` (23 of
  the 54 `_make_coordinator_direct` calls) move to `make_coordinator` too.
  - `make_coordinator` itself stubs nothing.
  - A small local fixture or helper in `test_coordinator.py` sets `async_refresh` /
    `async_request_refresh` to `AsyncMock()` for the tests that need it.
- *Call made in the design:* if no `object.__new__` build survives, the class-level defaults on
  `LuxtronikCoordinator` (`_readonly_issue_id`, `_readonly_issue_firmware`,
  `_invalid_firmware_logged`) go too. Their comment says they exist only for such builds.
- The rename touches lines #939 also edits (`registry_cleanup._newly_gated` and its tests). Since
  it is the last commit, a conflict there is resolved by redoing the same rename.
- #939 is unmerged and edits `test_registry_cleanup.py` and `test_setup_integration.py`. Expect
  to rebase onto `main` after it merges. It changes no entity set, so a corpus baseline taken
  from `main` stays valid.

### Verification

- **Corpus check** (as in steps 1 and 3). For every usable diagnostics dump, record, before (a
  `main` worktree) and after (the branch):
  - the sorted `(platform, key)` set that setup would create;
  - the device tree (the `device_infos` keys and each one's parent);
  - for each dump, the values of `has_domestic_water`, `has_cooling`, `has_ventilation`,
    `has_solar`, `solar_ruled_out` and `device_key_active` for every `DeviceKey`.

  Before and after must be identical. The script is one-off and not committed; the result goes
  in the PR.
- The pre-commit checklist from `CLAUDE.md`, with `gating.py` and every touched file at 100%
  coverage.
- Docs: `CLAUDE.md`'s Coordinator section moves its gating paragraph under a `gating.py` heading
  (the file is local, not tracked). It and `.claude/agents/entity-pattern-reviewer.md` then say
  `exists_when=` instead of `entity_active=`, and drop the sentence about the deprecated
  absolute firmware pair. The review doc's step 4 row is updated. Comments in
  `base.py`, `model.py`, `entity_groups.py` and `registry_cleanup.py` that name
  `coordinator.entity_active` / `entity_supported` stay correct through the delegates. A
  comment that names a private method that has moved (e.g. "see `_detect_solar_present`") is
  updated to its `gating` name.

## Left to the builder

- The exact public function names where the table proposes one (`firmware_incompatible`), and
  the order of functions in the module.
- Whether `make_coordinator` is a plain function or a fixture, and how `test_number.py`'s
  `_make_coordinator_direct` callers are migrated: each needs only data, so the plain builder
  should fit.
- How the corpus script builds coordinators from dumps (`diagnostics/README.md` describes the
  format). Step 3's script was not kept either.
- Whether a test that is hard to restate as register values keeps a `monkeypatch` on a
  `gating` function. Prefer values.
