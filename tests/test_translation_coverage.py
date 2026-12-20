"""Regression tests for translation completeness across locales.

These wrap .github/scripts/check_translation_coverage.py so drift is caught by a
routine `pytest` run, not only by the dedicated translation-coverage.yml CI job.

Context: BenPru/luxtronik discussion #677 reported that sensor.luxtronik_error_reason's
`cause`/`remedy` attributes just echoed the raw error code in English. The actual bug
was that en.json was entirely missing the `state_attributes.cause`/`remedy` translation
blocks that de/nl/pl/cs already had - existing coverage tooling only checked that each
entity *key* (e.g. "error_reason") existed per locale, not that its nested `state` /
`state_attributes.<attr>.state` code tables matched across locales. That same blind spot
also hid a second, unrelated bug in switchoff_reason (missing Dutch codes, stray
unreachable "-1" entries in a couple of locales).
"""

import importlib.util
from pathlib import Path
import sys

_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent
    / ".github"
    / "scripts"
    / "check_translation_coverage.py"
)
_spec = importlib.util.spec_from_file_location(
    "check_translation_coverage", _SCRIPT_PATH
)
assert _spec and _spec.loader
check_translation_coverage = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check_translation_coverage
_spec.loader.exec_module(check_translation_coverage)


def test_translation_files_are_valid_json() -> None:
    """Every translations/<lang>.json file must parse as valid JSON.

    Without this, a syntax error in one file surfaces as an unhandled
    JSONDecodeError from whichever other check happens to load it first,
    instead of a clean, isolated failure naming the file and location.
    """
    problems = check_translation_coverage.find_invalid_json_files()
    assert not problems, "\n" + "\n".join(problems)


def test_all_referenced_entity_keys_have_translations() -> None:
    """Every SensorKey referenced in a *_entities_predefined.py file must exist as
    an entity in every language file."""
    problems = check_translation_coverage.find_missing_entity_keys()
    assert not problems, "\n" + "\n".join(problems)


def test_state_and_state_attribute_codes_match_across_locales() -> None:
    """Every entity's `state` dict, and every `state_attributes.<attr>.state` dict,
    must have the same set of keys in every language file - no locale may be missing
    codes (or have stray/unreachable ones) that others don't."""
    problems = check_translation_coverage.find_state_key_mismatches()
    assert not problems, "\n" + "\n".join(problems)


def test_translation_files_use_literal_utf8() -> None:
    """No language file may spell non-ASCII characters as \\uXXXX escapes.

    Home Assistant's hand-authored translation source (core's strings.json) is
    plain UTF-8; core's escaped translations/*.json are Lokalise build output.
    These files are hand-authored - this integration has no strings.json - so
    they follow the authored-source convention.

    Both spellings parse to the same string, so nothing catches the drift at
    runtime: it creeps in whenever a string is pasted from a tool defaulting to
    `json.dump(..., ensure_ascii=True)`, and then a reviewer cannot read the
    diff and the next full rewrite churns every line in the file.
    """
    problems = check_translation_coverage.find_ascii_escaped_files()
    assert not problems, "\n" + "\n".join(problems)


def test_device_names_are_translated_at_top_level() -> None:
    """Every DeviceKey must have a `device.<key>.name` translation at the top level
    of every language file, not nested under `entity.device`.

    Regression guard: HA's device_registry resolves DeviceInfo(translation_key=...)
    from the top-level `component.{domain}.device.{key}.name` path. A `device` block
    nested under `entity` loads without error but silently fails to resolve any
    device name at runtime, falling back to the raw key (e.g. "domestic_water").
    """
    problems = check_translation_coverage.find_device_translation_problems()
    assert not problems, "\n" + "\n".join(problems)


def test_icons_match_translation_keys_and_services() -> None:
    """Every icons.json entity entry must name a translation key that exists, carry
    a `default` icon at the entity level, and only use state keys the translation
    defines (where it defines any); every service needs an icon.

    Regression guard: HA looks icons up by translation key and state, so an
    entry left behind by a rename (climate `heating` vs `heating_controller`,
    the split efficiency pump numbers), a misspelt state (dhw_mode `holiday` vs
    `holidays`) or `default` nested under `state` silently shows a generic icon
    instead of failing.
    """
    import json

    import yaml

    entity_dir = check_translation_coverage.ENTITY_DIR
    icons = json.loads((entity_dir / "icons.json").read_text(encoding="utf-8"))
    entities = json.loads(
        (check_translation_coverage.TRANS_DIR / "en.json").read_text(encoding="utf-8")
    )["entity"]
    problems: list[str] = []
    for platform, entries in icons["entity"].items():
        for key, entry in entries.items():
            where = f"icons.json entity.{platform}.{key}"
            translation = entities.get(platform, {}).get(key)
            if translation is None:
                problems.append(f"{where}: no such translation key")
                continue
            if "default" not in entry:
                problems.append(f"{where}: no default icon")
            # Without a translated state block the states are HA's own
            # (on/off, climate and water heater modes), so there is no list.
            # HA's own unknown/unavailable can take an icon on any entity.
            states = translation.get("state")
            if states is not None:
                problems.extend(
                    f"{where}.state.{state}: no such translated state"
                    for state in entry.get("state", {})
                    if state not in states and state not in {"unknown", "unavailable"}
                )
    services = yaml.safe_load(
        (entity_dir / "services.yaml").read_text(encoding="utf-8")
    )
    problems += [
        f"icons.json services.{service}: missing"
        for service in services
        if "service" not in icons.get("services", {}).get(service, {})
    ]
    assert not problems, "\n" + "\n".join(problems)


def test_translation_key_name_replaces_the_key() -> None:
    """A literal translation_key_name is the key the entity translates under, so the
    description's own key must not be demanded as a translation (it would force
    an unused entry into every language file)."""
    keys = check_translation_coverage.get_entity_keys("number_entities_predefined.py")
    assert "pump_optimization" in keys
    assert "pump_optimization_time" not in keys
