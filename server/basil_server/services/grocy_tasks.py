"""grocy's Tasks, which Basil doesn't have: Chores do its job (migration 9019, and Import from Grocy, which
leaves grocy's tasks behind and says so in its notes).

Unlike equipment and batteries (services/equipment_batteries.py), tasks aren't converted into anything: they
go, with their categories, the custom fields on them, grocy's permissions for them, their module access rows
and their user settings.
"""

from __future__ import annotations

import re

GROCY_TABLES = ('tasks', 'task_categories')
GROCY_TABLE_WORD = re.compile(r'\b(tasks|task_categories)\b', re.IGNORECASE)
# grocy's user settings for tasks (tasks_due_soon_days, calendar_color_tasks)
SETTINGS = ('tasks_due_soon_days', 'calendar_color_tasks')


def drop_grocy_tables(db):
	"""Removes grocy's task tables, the views over them, their custom fields, grocy's permissions for them,
	the Tasks module's access rows and the task user settings."""
	for v in db.query("SELECT name, sql FROM sqlite_master WHERE type = 'view'"):
		if GROCY_TABLE_WORD.search(v['sql'] or ''):
			db.execute(f'DROP VIEW "{v["name"]}"')
	for table in GROCY_TABLES:
		db.execute(f'DROP TABLE IF EXISTS {table}')  # Their triggers go with them
	db.execute("DELETE FROM userfield_values WHERE field_id IN (SELECT id FROM userfields WHERE entity IN ('tasks', 'task_categories'))")
	db.execute("DELETE FROM userfields WHERE entity IN ('tasks', 'task_categories')")
	ids = [r['id'] for r in db.query(
		"SELECT id FROM permission_hierarchy WHERE name = 'TASKS' OR name LIKE 'TASKS\\_%' ESCAPE '\\'")]
	if ids:
		marks = ','.join('?' for _ in ids)
		db.execute(f'DELETE FROM user_permissions WHERE permission_id IN ({marks})', ids)
		db.execute(f'DELETE FROM permission_hierarchy WHERE id IN ({marks})', ids)
	db.execute("DELETE FROM basil_module_access WHERE module = 'tasks'")
	marks = ','.join('?' for _ in SETTINGS)
	db.execute(f'DELETE FROM user_settings WHERE key IN ({marks})', list(SETTINGS))


def migrate_9019(db):
	"""Migration 9019: grocy's tasks go, rows and all."""
	drop_grocy_tables(db)


def import_note(count: int) -> str | None:
	"""Import from Grocy's note on the tasks grocy has, which aren't copied."""
	if not count:
		return None
	return (f"grocy's {count} task{' was' if count == 1 else 's were'}n't imported: Basil has no Tasks. "
		'Add any you still need as chores.')
