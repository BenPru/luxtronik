# Step 3: device topology module — design

Architecture review step 3 (`2026-12-07-architecture-review.md`). A refactor: every install
keeps the same devices, identifiers, parents, areas, entity links and log lines. The one intended
difference is internal: the energy management device is registered at setup like the other child
devices, instead of by its first entity (see "Energy management").

## Intent

The device tree is built in one file, pruned in another and described in three constant tables:

- `coordinator.py` (~250 lines): `SUB_DEVICE_KEYS`, `MIXING_CIRCUIT_PARENTS`,
  `_create_device_infos`, `_register_device`, `_register_child_device` (reparent and the type 4
  area copy), `_build_device_info`, `_build_child_device_info`. The tree's shape lives in
  `_create_device_infos` as branches: energy management under the heat pump, mixing circuits
  under their type's parent, circulation pump and solar under DHW, DHW also when solar is there.
- `__init__.py`: `_async_delete_legacy_devices`, `_async_remove_empty_dhw_device`,
  `_child_device_entry`.
- `const.py`: `CHILD_DEVICE_KEYS`.

Reading the tree means reading code in three files; creating a device and removing it are
apart. The review's finding #5 (coordinator has five jobs) and part of #4 (`__init__.py` is
registry maintenance) point here, plus the backlog item "topology spread over
`SUB_DEVICE_KEYS`, `MIXING_CIRCUIT_PARENTS`, `CHILD_DEVICE_KEYS`" and "mixing-circuit
registers listed 3×".

## Goals

1. One module, `custom_components/luxtronik2/devices.py`, owns building, registering and pruning
   devices.
2. One table, `DEVICE_TOPOLOGY`, states each device's kind and parent. `SUB_DEVICE_KEYS`,
   `MIXING_CIRCUIT_PARENTS` and the hand-written `CHILD_DEVICE_KEYS` go; `CHILD_DEVICE_KEYS`
   (still imported by `text.py`) becomes a value derived from the table.
3. The "register DHW when solar is present" special case becomes a general rule (below).
4. `registry_cleanup._MIXING_CIRCUIT_TYPES` is replaced by `MIXING_CIRCUIT_TYPE_PARAMETERS`.
5. Every child device is registered the same way, energy management included (the user's
   decision: keep the architecture simple; add complexity only where it has significant benefits
   that outweigh its costs).

## Non-goals and anti-goals

- **Detection stays on the coordinator**: `has_domestic_water`, `has_cooling`,
  `has_ventilation`, `has_solar`, `_detect_dhw_circulation_pump_present`, `mixing_circuit_type`
  and `device_key_active` are gating, which step 4 (`gating.py`) moves. Only `device_key_active`
  changes here: it reads a mixing circuit's parent through the table instead of
  `MIXING_CIRCUIT_PARENTS`.
- **HA 2026.9 compat shims stay as they are** (`async_get_or_create_from_info` fallback,
  `_child_device_entry`). Step 5 collects them in `compat.py`; `_child_device_entry` lives in
  `devices.py` until then.
- No change to device identifiers, `DeviceInfo` contents, `device_infos` keys, or the order of
  setup steps.
- The dead lazy build in `get_device` (review backlog) is not touched.
- Anti-goal: any difference, on any unit, in which devices exist, which device is whose parent,
  which device gets pruned, or which area a device starts in.
- Anti-goal: a table field or code path that exists for a single key without a significant
  benefit.

## Approaches considered

| Approach | Trade-off |
|---|---|
| **A. Module of functions taking the coordinator, plus a topology table** (chosen) | The coordinator already holds `device_infos` and the detection answers; functions read them and return results. Smallest change to callers and tests; no second object holding device state. |
| B. A `LuxtronikDevices` class owned by the coordinator | Could be tested without a coordinator, but it needs the detection answers anyway (until step 4 makes them a separate object), so it would take the coordinator or a wide protocol. More surface now for a benefit step 4 delivers better. |
| C. Only move the code, keep the three constant tables | Smallest diff, but the tree's shape stays implicit in `_create_device_infos` branches; misses the backlog item. |

## Design

### The table

```python
class DeviceKind(StrEnum):
    ROOT = "root"      # the heat pump
    SUB = "sub"        # full device, linked by `via_device_id`
    CHILD = "child"    # HA child device, `parent_device_id`, inherits the parent's area

@dataclass(frozen=True, kw_only=True)
class DeviceNode:
    kind: DeviceKind
    parent: DeviceKey | None = None   # fixed parent; None for ROOT and for SUB (always the heat pump)
    parent_by_type: bool = False      # parent read from the mixing-circuit type register

DEVICE_TOPOLOGY: Final[dict[DeviceKey, DeviceNode]] = {
    heatpump: ROOT,
    heating, domestic_water, cooling, ventilation: SUB,
    energy_management: CHILD under heatpump,
    mixing_circuit_1..3: CHILD, parent_by_type=True,
    circulation_pump, solar: CHILD under domestic_water,
}
MIXING_CIRCUIT_PARENTS  # moves to devices.py unchanged: LuxMkTypes -> DeviceKey
CHILD_DEVICE_KEYS = tuple(k for k, n in DEVICE_TOPOLOGY.items() if n.kind is CHILD)
```

The table lists every `DeviceKey`; a test checks that (and that `CHILD_DEVICE_KEYS` keeps its
current order, which the legacy-pruning loop and `text.py` rely on only for membership).

### Energy management

Today the energy management info is built but not registered at setup: HA's entity platform
creates the device when the first entity on it is added. It was the first child device; early
registration came later with the mixing circuits (a parent that is a sub-device, and reparenting
on a type change), whose plan kept energy management "built, not registered, as today".

Step 3 registers it at setup through `register_child_device`, like the other child devices, so the
table needs no per-key flag. Nothing a user sees changes:

- Every unit gets the device either way: `evu_unlocked` (`C0031_EVU_UNLOCKED`) sits on it with no
  gate, and C0031 is a low calculation index every controller returns.
- Same parent (the heat pump, registered first and never changing), same identifiers, name and
  translation key; the first entity finds the existing device. `register_child_device`'s reparent
  check and type 4 area copy are no-ops for it.
- Pruning is unchanged: energy management is in `device_infos` in both cases.

Only the moment of creation moves, which nothing depends on.

`parent_of(coordinator, key) -> DeviceKey | None` resolves a node's parent: the fixed parent,
the heat pump for SUB, or `MIXING_CIRCUIT_PARENTS[coordinator.mixing_circuit_type(key)]` for a
type-driven node (`None` when the circuit is unused). It replaces
`coordinator._mixing_circuit_parent`.

### The registration rule

Today a SUB device is registered at setup when `device_key_active(key)`, or when it is
domestic water and solar is present. The general rule: **a SUB device is registered when it is
active, or when a CHILD whose parent it is (per `parent_of`) is active.** Per key this gives
today's result:

- heating: always active.
- cooling: its only possible child is a type 3 mixing circuit, and `device_key_active` of a
  mixing circuit already requires its parent to be active.
- domestic water: children are circulation pump (active only with `has_domestic_water`) and
  solar (`has_solar`), so: `has_domestic_water or has_solar` — today's condition.
- ventilation: no children.

A CHILD is registered when `device_key_active(key)` holds and its parent was registered. For
mixing circuits, circulation pump and solar, that equals today's conditions (each
`device_key_active` already implies the parent is registered); energy management is always
active under the always-registered heat pump.

Registration order stays: the root, then the SUB devices, then the CHILD devices in table order
(energy management, mixing circuits, then circulation pump and solar). A parent must exist before its children,
and the type 4 area copy reads the heating device, so it must already be registered.

### What `device_infos` holds

Unchanged, and still assigned in one step (pruning compares the registry against it, so a
half-built map would delete devices):

- the root and **every** SUB device, registered or not (an inactive cooling device keeps an
  info, so legacy pruning never removes it — today's behaviour);
- with a config entry: each CHILD registered at setup (energy management always);
- without a config entry (config-flow probe): root and SUB only, unparented.

### Module contents

`devices.py`:

| Function | From |
|---|---|
| `DeviceKind`, `DeviceNode`, `DEVICE_TOPOLOGY`, `MIXING_CIRCUIT_PARENTS`, `CHILD_DEVICE_KEYS`, `parent_of` | `coordinator.py`, `const.py` (new: kind/node/table) |
| `build_device_info(coordinator, key, host, via_device_id=None)` | `_build_device_info` |
| `build_child_device_info(coordinator, key, parent_device_id)` | `_build_child_device_info` |
| `register_device(coordinator, hass, info)` | `_register_device` |
| `register_child_device(coordinator, hass, key, parent_device_id)` | `_register_child_device` |
| `create_device_infos(coordinator, hass, config) -> dict[...]` | `_create_device_infos` (returns the map; the coordinator assigns it) |
| `async_delete_legacy_devices(hass, entry, coordinator)` | `__init__._async_delete_legacy_devices` |
| `async_remove_empty_dhw_device(hass, entry, coordinator)` | `__init__._async_remove_empty_dhw_device` |
| `child_device_entry(hass, device_id)` | `__init__._child_device_entry` |

Function bodies move as they are, apart from reading the table. Docstrings and comments move
with them.

The coordinator keeps `device_infos`, `device_identifiers`, `get_device` and
`async_register_devices` (now `self.device_infos = devices.create_device_infos(self, ...)`).
`base.py` and `diagnostics.py` are untouched.

`async_setup_entry` keeps its order: `coordinator.async_register_devices()`, then
`devices.async_delete_legacy_devices`, `async_remove_stale_entities`,
`devices.async_remove_empty_dhw_device`. `_resolve_write_target` calls
`devices.child_device_entry`.

Imports stay acyclic: `devices.py` imports `const`/`common`, and the coordinator type only under
`TYPE_CHECKING`; `coordinator.py` imports `devices`.

## Verification

- Device tests move from `test_coordinator.py` (`_build_device_info`, child device, mixing
  circuit, circulation pump/solar classes) and `test_init.py` (legacy pruning, empty DHW device)
  to a new `tests/test_devices.py`, assertions unchanged; they build coordinators with
  `test_coordinator._make_coordinator` as `test_base.py` does (step 4 moves it to `conftest.py`).
  Tests that only patch the moved names get the new patch targets.
- New table tests: every `DeviceKey` has a row; SUB/ROOT have no `parent`; `parent_by_type`
  only on the keys in `MIXING_CIRCUIT_TYPE_PARAMETERS`; `CHILD_DEVICE_KEYS` matches the
  previous tuple.
- **Corpus guard** (as in step 1): for each of the 92 diagnostics dumps, and for each mixing
  circuit type, record the device tree before and after: the `device_infos` keys, each
  registered device's parent key, and which devices were registered at setup (via a recording
  device registry). Before and after must be identical, apart from energy management now being
  registered at setup on every dump (same parent, same `device_infos` entry). A one-off script,
  not committed; the result goes in the PR.
- Pre-commit checklist from `CLAUDE.md`; `devices.py` and every touched file at 100% coverage.

## Left to the plan

- Commit split (suggested: table + `parent_of`; move build/register; move pruning and
  `child_device_entry`; cleanup-table register list; test move).
- How the corpus script builds coordinators from dumps (step 1's script was not kept, so it is
  written again; `diagnostics/README.md` describes the dump format).
- Whether `CLAUDE.md`'s "Devices" section needs wording changes beyond naming `devices.py`
  (it should point there instead of at `_create_device_infos`).
