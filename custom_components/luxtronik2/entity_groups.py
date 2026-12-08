"""The entity groups the options dialog can hide (#880).

A grouped description names its `EntityGroup`. While the user has that group
switched off, `LuxtronikCoordinator.entity_active` treats the entity as not
existing, and setup removes its registry entry
(`registry_cleanup.DISABLED_ENTITY_GROUPS`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from homeassistant.const import Platform

from .const import CONF_DISABLED_ENTITY_GROUPS, EntityGroup
from .date_entities_predefined import CALENDAR_ENTITIES
from .model import LuxtronikEntityDescription
from .timer_schedule_entities_predefined import TIMER_SCHEDULE_ENTITIES

# Every description that can carry a group, with its platform. The setup
# remover and the options dialog walk only these.
GROUPED_ENTITIES: tuple[tuple[Platform, Sequence[LuxtronikEntityDescription]], ...] = (
    (Platform.TEXT, TIMER_SCHEDULE_ENTITIES),
    (Platform.DATE, CALENDAR_ENTITIES),
)

_GROUP_VALUES = frozenset(group.value for group in EntityGroup)


def disabled_entity_groups(options: Mapping[str, Any]) -> frozenset[EntityGroup]:
    """Return the groups switched off in a config entry's options.

    Absent means none. Values that are not a known group (one a later
    release dropped, a hand-edited entry) are ignored.
    """
    stored = options.get(CONF_DISABLED_ENTITY_GROUPS)
    if not isinstance(stored, (list, tuple)):
        return frozenset()
    return frozenset(
        EntityGroup(value)
        for value in stored
        if isinstance(value, str) and value in _GROUP_VALUES
    )
