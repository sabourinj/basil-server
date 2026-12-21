"""grocy's OpenAPI specification, which also defines which entities /objects exposes."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

SPEC_PATH = Path(__file__).parent / 'grocy.openapi.json'


@lru_cache(maxsize=1)
def spec() -> dict:
	return json.loads(SPEC_PATH.read_text(encoding='utf-8'))


# grocy's parts that Basil dropped, not exposed: equipment and batteries (migration 9014 turns them into custom
# entities and chores) and tasks (migration 9019; chores do their job)
DROPPED = ('equipment', 'batteries', 'battery_charge_cycles', 'batteries_current', 'equipmentmanuals',
	'tasks', 'task_categories', 'tasks_current')


def _enum(name: str) -> tuple[str, ...]:
	return tuple(e for e in spec()['components']['schemas'][name]['enum'] if e not in DROPPED)


def exposed_entities():
	return _enum('ExposedEntity')


def no_listing():
	return _enum('ExposedEntityNoListing')


def no_edit():
	return _enum('ExposedEntityNoEdit')


def no_delete():
	return _enum('ExposedEntityNoDelete')


def edit_requires_admin():
	return _enum('ExposedEntityEditRequiresAdmin')


def file_groups():
	return _enum('FileGroups')
