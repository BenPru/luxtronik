#!/usr/bin/env python3
"""Check that all entity translation keys are present in all language files."""

import ast
import json
import logging
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
ENTITY_DIR = REPO_ROOT / "custom_components" / "luxtronik2"
TRANS_DIR = ENTITY_DIR / "translations"
CONST_FILE = ENTITY_DIR / "const.py"

LANG_FILES = ["en.json", "de.json", "cs.json", "nl.json", "pl.json"]

# An *effective* JSON \uXXXX escape: one whose backslash is not itself escaped.
# "\\u0041" is an escaped backslash followed by the literal text u0041, not an
# escape, so the run of backslashes is anchored and counted rather than just
# looked behind.
ASCII_ESCAPE = re.compile(r"(?<!\\)(?:\\\\)*\\u[0-9a-fA-F]{4}")

ENTITY_CHECKS = [
    ("number_entities_predefined.py", "number"),
    ("binary_sensor_entities_predefined.py", "binary_sensor"),
    ("sensor_entities_predefined.py", "sensor"),
    ("date_entities_predefined.py", "date"),
    ("select_entities_predefined.py", "select"),
    ("switch_entities_predefined.py", "switch"),
    ("timer_schedule_entities_predefined.py", "text"),
]

logging.basicConfig(level=logging.INFO, format="%(message)s")
LOG = logging.getLogger(__name__)


def load_const_mapping() -> dict[str, str]:
    """Load SensorKey enum name -> string value mapping from const.py."""
    with open(CONST_FILE, encoding="utf-8") as f:
        source = f.read()
    tree = ast.parse(source)
    mapping: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and isinstance(target.id, str)
                    and target.id.isupper()
                    and isinstance(node.value, ast.Constant)
                ):
                    mapping[target.id] = str(node.value.value)
    return mapping


def load_device_keys() -> list[str]:
    """Load DeviceKey enum values from const.py without importing homeassistant."""
    with open(CONST_FILE, encoding="utf-8") as f:
        source = f.read()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "DeviceKey":
            values: list[str] = []
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    values.append(stmt.value.value)
            return values
    raise RuntimeError("DeviceKey class not found in const.py")


def get_entity_keys(filename: str) -> list[str]:
    """Extract SensorKey translation keys used in a predefined entities file."""
    filepath = ENTITY_DIR / filename
    if not filepath.exists():
        LOG.warning("WARNING: %s not found, skipping", filename)
        return []
    with open(filepath, encoding="utf-8") as f:
        source = f.read()
    tree = ast.parse(source)
    refs: list[str] = []

    class Visitor(ast.NodeVisitor):
        def visit_Call(self, node):
            keywords = {kw.arg: kw.value for kw in node.keywords}
            # A literal translation_key_name replaces the key as the entity's
            # translation key (LuxtronikEntity.__init__), so the key's own
            # value needs no translation then.
            name = keywords.get("translation_key_name")
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                refs.append(name.value)
            else:
                v = keywords.get("key")
                if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name):
                    refs.append(v.attr)
            self.generic_visit(node)

    Visitor().visit(tree)
    mapping = load_const_mapping()
    return sorted(set(mapping.get(r, r) for r in refs))


def load_all_languages() -> dict[str, dict]:
    """Load every translations/<lang>.json, keyed by language code."""
    data_by_lang: dict[str, dict] = {}
    for lang_file in LANG_FILES:
        with open(TRANS_DIR / lang_file, encoding="utf-8") as f:
            data_by_lang[lang_file.removesuffix(".json")] = json.load(f)
    return data_by_lang


def find_invalid_json_files() -> list[str]:
    """Check that every translations/<lang>.json file parses as valid JSON.

    All other checks call load_all_languages()/json.load() and would raise
    an unhandled JSONDecodeError on a syntax error rather than a clean,
    isolated problem report - this gives a dedicated, easy-to-read failure
    pointing at the exact file and line/column instead.
    """
    problems: list[str] = []
    for lang_file in LANG_FILES:
        with open(TRANS_DIR / lang_file, encoding="utf-8") as f:
            try:
                json.load(f)
            except json.JSONDecodeError as e:
                problems.append(f"[{lang_file}] invalid JSON: {e}")
    return problems


def find_missing_entity_keys() -> list[str]:
    """Check that every SensorKey referenced in code exists as an entity in every
    language file. Returns a list of human-readable problem descriptions."""
    problems: list[str] = []
    for entity_file, section in ENTITY_CHECKS:
        keys = get_entity_keys(entity_file)
        if not keys:
            continue
        for lang_file in LANG_FILES:
            lang = lang_file.removesuffix(".json")
            with open(TRANS_DIR / lang_file, encoding="utf-8") as f:
                data = json.load(f)
            section_data = data.get("entity", {}).get(section, {})
            missing = [k for k in keys if k not in section_data]
            for k in missing:
                problems.append(
                    f"[{lang}] entity.{section}.{k} missing (referenced in {entity_file})"
                )
    return problems


def find_state_key_mismatches() -> list[str]:
    """Check that every entity's `state` dict, and every `state_attributes.<attr>.state`
    dict, has the exact same set of keys across all language files.

    This catches the class of bug found in discussion #677: a locale (en.json) that
    is missing an entire `state_attributes.cause`/`remedy` block while other locales
    (de/nl/pl/cs) have it fully populated, or a locale simply missing individual
    error codes that others have. Per-entity `state` presence alone (checked by
    find_missing_entity_keys) does not catch either of these - only the nested keys
    do.
    """
    problems: list[str] = []
    data_by_lang = load_all_languages()

    entity_paths: set[tuple[str, str]] = set()
    for data in data_by_lang.values():
        for platform, entities in data.get("entity", {}).items():
            for entity_key, entity_data in entities.items():
                if isinstance(entity_data, dict) and isinstance(
                    entity_data.get("state"), dict
                ):
                    entity_paths.add((platform, entity_key))

    for platform, entity_key in sorted(entity_paths):
        per_lang_state: dict[str, set[str]] = {}
        for lang, data in data_by_lang.items():
            state = (
                data["entity"].get(platform, {}).get(entity_key, {}).get("state", {})
            )
            per_lang_state[lang] = set(state.keys())
        union = set().union(*per_lang_state.values())
        for lang, keys in per_lang_state.items():
            missing = sorted(union - keys)
            if missing:
                problems.append(
                    f"[{lang}] entity.{platform}.{entity_key}.state missing keys: {missing}"
                )

        attr_names: set[str] = set()
        for data in data_by_lang.values():
            attrs = (
                data["entity"]
                .get(platform, {})
                .get(entity_key, {})
                .get("state_attributes", {})
            )
            attr_names |= set(attrs.keys())

        for attr in sorted(attr_names):
            per_lang_attr_state: dict[str, set[str]] = {}
            for lang, data in data_by_lang.items():
                state = (
                    data["entity"]
                    .get(platform, {})
                    .get(entity_key, {})
                    .get("state_attributes", {})
                    .get(attr, {})
                    .get("state", {})
                )
                per_lang_attr_state[lang] = set(state.keys())
            attr_union = set().union(*per_lang_attr_state.values())
            if not attr_union:
                continue
            for lang, keys in per_lang_attr_state.items():
                missing = sorted(attr_union - keys)
                if missing:
                    problems.append(
                        f"[{lang}] entity.{platform}.{entity_key}.state_attributes."
                        f"{attr}.state missing keys: {missing}"
                    )
    return problems


def find_device_translation_problems() -> list[str]:
    """Check that every DeviceKey has a translated name at the top-level
    `device.<key>.name` path in every language file, and that no locale has
    regressed back to nesting the block under `entity.device` instead.

    HA's device_registry resolves DeviceInfo(translation_key=...) from
    `component.{domain}.device.{key}.name` - a top-level `device` section,
    not `entity.device`. A file that nests it under `entity` builds and
    loads fine but silently fails to resolve any device name at runtime,
    which `find_missing_entity_keys` cannot catch since it only inspects
    the `entity` section.
    """
    problems: list[str] = []
    device_keys = load_device_keys()
    data_by_lang = load_all_languages()

    for lang, data in data_by_lang.items():
        if "device" in data.get("entity", {}):
            problems.append(
                f"[{lang}] device block is nested under entity.device; "
                "it must be a top-level `device` key so HA's "
                "translation_key resolution can find it"
            )

        device_section = data.get("device", {})
        for key in device_keys:
            name = device_section.get(key, {}).get("name")
            if not name:
                problems.append(f"[{lang}] device.{key}.name missing")

    return problems


def find_ascii_escaped_files() -> list[str]:
    """Check that no language file spells non-ASCII characters as \\uXXXX escapes.

    Home Assistant's hand-authored translation source, core's strings.json, is
    plain UTF-8; the escaped translations/*.json shipped with core are Lokalise
    build artifacts. This integration has no strings.json, so these files are
    the authored source and follow the authored-source convention:
    "Wärmemenge" is readable in a review diff, "W\\u00e4rmemenge" is not.

    Both spellings parse to the same string, so nothing catches the drift at
    runtime: it creeps back whenever a string is pasted from a tool that
    defaults to `json.dump(..., ensure_ascii=True)`, and the next full rewrite
    then churns every line in the file.
    """
    problems: list[str] = []
    for lang_file in LANG_FILES:
        raw = (TRANS_DIR / lang_file).read_text(encoding="utf-8")
        matches = list(ASCII_ESCAPE.finditer(raw))
        if matches:
            line = raw.count("\n", 0, matches[0].start()) + 1
            problems.append(
                f"[{lang_file}] {len(matches)} \\uXXXX escape(s), first on line"
                f" {line} ({matches[0].group(0)}) - write the character itself"
            )
    return problems


def find_exceptions_translation_problems() -> list[str]:
    """Check that every top-level `exceptions.<key>.message` in en.json also
    exists (non-empty) in every other language file.

    `find_missing_entity_keys` only inspects the `entity` section, so a
    ServiceValidationError/HomeAssistantError translation_key added under the
    top-level `exceptions` block (see text.py's invalid_timer_schedule) can go
    untranslated in de/nl/cs/pl without CI ever catching it.
    """
    problems: list[str] = []
    data_by_lang = load_all_languages()
    en_keys = set(data_by_lang["en"].get("exceptions", {}).keys())

    for lang, data in data_by_lang.items():
        if lang == "en":
            continue
        exceptions_section = data.get("exceptions", {})
        for key in sorted(en_keys):
            message = exceptions_section.get(key, {}).get("message")
            if not message:
                problems.append(f"[{lang}] exceptions.{key}.message missing")

    return problems


if __name__ == "__main__":
    json_problems = find_invalid_json_files()
    if json_problems:
        LOG.info("Translation coverage problems found:")
        for problem in json_problems:
            LOG.info("  - %s", problem)
        sys.exit(1)

    all_problems = (
        find_missing_entity_keys()
        + find_state_key_mismatches()
        + find_device_translation_problems()
        + find_exceptions_translation_problems()
        + find_ascii_escaped_files()
    )
    if not all_problems:
        LOG.info("All translation files have complete coverage!")
        sys.exit(0)
    LOG.info("Translation coverage problems found:")
    for problem in all_problems:
        LOG.info("  - %s", problem)
    sys.exit(1)
