"""Chores: what's due, tracking and undoing executions, and whose turn it is. Port of grocy's ChoresService.

When a chore is next due comes from grocy's chores_current view (migrations 0167 and 0185):
it applies the period types (manually, hourly, daily, weekly, monthly, yearly, adaptive),
period_interval, period_days, period_config (weekdays), start_date, track_date_only,
rollover and rescheduled_date, so the dates match grocy's exactly.

Basil adds a pause (migration 9030): chores.paused_from and paused_until, dates. While a chore is paused,
or once its pause has begun, a due date that falls on or before paused_until moves to the first one its
schedule has after the pause, so a school-day chore isn't due all through a holiday and picks up again the
day school does. chores_current is grocy's view, renamed chores_schedule, with that applied on top.
"""

from __future__ import annotations

import random
import re

from ..errors import GrocyError
from .common import now
from .stock import TRANSACTION_TYPE_CONSUME, StockService

ASSIGNMENT_IN_ALPHABETICAL_ORDER = 'in-alphabetical-order'
ASSIGNMENT_NO_ASSIGNMENT = 'no-assignment'
ASSIGNMENT_RANDOM = 'random'
ASSIGNMENT_WHO_LEAST_DID_FIRST = 'who-least-did-first'
PERIOD_MANUALLY = 'manually'


class ChoresService:
	def __init__(self, ctx):
		self.ctx = ctx
		self.db = ctx.db

	def _users(self) -> dict:
		return {u['id']: u for u in self.db.query('SELECT * FROM users_dto')}

	def _require_chore(self, chore_id) -> dict:
		chore = self.db.get('chores', chore_id)
		if chore is None:
			raise GrocyError('Chore does not exist')
		return chore

	# ------------------------------------------------------------------ reading

	def with_assigned_users(self, rows: list[dict]) -> list[dict]:
		"""Adds next_execution_assigned_user to chores_current rows, as grocy's GetCurrent does."""
		users = self._users()
		for row in rows:
			uid = row.get('next_execution_assigned_to_user_id')
			row['next_execution_assigned_user'] = users.get(uid) if uid else None
		return rows

	def chore_details(self, chore_id: int) -> dict:
		chore = self._require_chore(chore_id)
		users = self._users()
		db = self.db

		tracked_count = db.scalar('SELECT COUNT(*) FROM chores_log WHERE chore_id = ? AND undone = 0 AND skipped = 0', [chore_id])
		last_tracked = db.scalar('SELECT MAX(tracked_time) FROM chores_log WHERE chore_id = ? AND undone = 0 AND skipped = 0', [chore_id])
		next_time = db.scalar('SELECT MIN(next_estimated_execution_time) FROM chores_current WHERE chore_id = ?', [chore_id])
		average = db.scalar('SELECT MIN(average_frequency_hours) FROM chores_execution_average_frequency WHERE chore_id = ?', [chore_id])

		last_row = db.one('SELECT * FROM chores_log WHERE chore_id = ? AND tracked_time = ? AND undone = 0', [chore_id, last_tracked])
		last_done_by = users.get(last_row['done_by_user_id']) if last_row else None
		assigned = chore.get('next_execution_assigned_to_user_id')

		return {
			'chore': chore,
			'last_tracked': last_tracked,
			'tracked_count': tracked_count,
			'last_done_by': last_done_by,
			'next_estimated_execution_time': next_time,
			'next_execution_assigned_user': users.get(assigned) if assigned else None,
			'average_execution_frequency_hours': average,
		}

	# ------------------------------------------------------------------ tracking

	def track_chore(self, chore_id: int, tracked_time: str, done_by, skipped=False) -> int:
		chore = self._require_chore(chore_id)
		if self.db.get('users', done_by) is None:
			raise GrocyError('User does not exist')

		if chore.get('track_date_only') == 1:
			tracked_time = tracked_time[:10] + ' 00:00:00'

		if skipped and chore.get('period_type') == PERIOD_MANUALLY:
			raise GrocyError("Chores without a schedule can't be skipped")

		if chore.get('consume_product_on_execution') == 1 and not skipped and chore.get('product_id'):
			in_stock = self.db.scalar('SELECT IFNULL(SUM(amount), 0) FROM stock WHERE product_id = ?', [chore['product_id']])
			if float(in_stock) < float(chore.get('product_amount') or 0):
				raise GrocyError('Chore has a product to consume on execution of which not enough is in stock')
			StockService(self.ctx).consume_product(chore['product_id'], chore['product_amount'], False,
				TRANSACTION_TYPE_CONSUME, 'default', None, None, None, True)

		scheduled = self.db.scalar('SELECT next_estimated_execution_time FROM chores_current WHERE chore_id = ?', [chore_id])
		log_id = self.db.insert('chores_log', {
			'chore_id': chore_id,
			'tracked_time': tracked_time,
			'done_by_user_id': done_by,
			'skipped': 1 if skipped else 0,
			'scheduled_execution_time': scheduled,
		})

		# A reschedule or reassignment is for the one next execution only
		if chore.get('rescheduled_date'):
			self.db.update('chores', chore_id, {'rescheduled_date': None})
		if chore.get('rescheduled_next_execution_assigned_to_user_id'):
			self.db.update('chores', chore_id, {'rescheduled_next_execution_assigned_to_user_id': None})

		self.calculate_next_assignment(chore_id)
		return log_id

	def delete_executions(self, execution_ids: list[int]) -> int:
		"""Removes executions from the log for good (a Basil addition: grocy only undoes them), with what Activity
		noted about who made them; each chore's next turn is worked out again. Ids not in the log are skipped.
		Returns how many were removed."""
		chores, removed = set(), 0
		for i in range(0, len(execution_ids), 500):
			part = execution_ids[i:i + 500]
			marks = ','.join('?' * len(part))
			chores.update(r['chore_id'] for r in self.db.query(f'SELECT DISTINCT chore_id FROM chores_log WHERE id IN ({marks})', part))
			removed += self.db.execute(f'DELETE FROM chores_log WHERE id IN ({marks})', part).rowcount
			self.db.execute(f"DELETE FROM basil_activity_origin WHERE source = 'chores_log' AND row_id IN ({marks})", part)
		for chore_id in chores:
			if self.db.get('chores', chore_id) is not None:
				self.calculate_next_assignment(chore_id)
		return removed

	def undo_execution(self, execution_id: int):
		row = self.db.one('SELECT * FROM chores_log WHERE id = ? AND undone = 0', [execution_id])
		if row is None:
			raise GrocyError('Execution does not exist or was already undone')
		self.db.update('chores_log', execution_id, {'undone': 1, 'undone_timestamp': now()})
		self.calculate_next_assignment(row['chore_id'])

	# ------------------------------------------------------------------ assignments

	def calculate_next_assignment(self, chore_id: int):
		chore = self._require_chore(chore_id)

		if chore.get('rescheduled_next_execution_assigned_to_user_id'):
			next_user = chore['rescheduled_next_execution_assigned_to_user_id']
		else:
			last_tracked = self.db.scalar('SELECT MAX(tracked_time) FROM chores_log WHERE chore_id = ? AND undone = 0', [chore_id])
			last_row = self.db.one('''SELECT * FROM chores_log WHERE chore_id = ? AND tracked_time = ? AND undone = 0
				ORDER BY row_created_timestamp DESC, id DESC LIMIT 1''', [chore_id, last_tracked])
			last_done_by = last_row['done_by_user_id'] if last_row else None

			config = str(chore.get('assignment_config') or '')
			ids = {s.strip() for s in config.split(',') if s.strip()}
			assigned = [u for u in self._users().values() if str(u['id']) in ids]
			kind = chore.get('assignment_type')

			next_user = None
			if kind == ASSIGNMENT_RANDOM:
				if assigned:
					next_user = random.choice(assigned)['id']
			elif kind == ASSIGNMENT_IN_ALPHABETICAL_ORDER:
				assigned.sort(key=lambda u: u.get('display_name') or '')
				for i, user in enumerate(assigned):
					if user['id'] == last_done_by and i + 1 < len(assigned):
						next_user = assigned[i + 1]['id']
						break
				# Nobody matched, or the last one did it: back to the first
				if next_user is None and assigned:
					next_user = assigned[0]['id']
			elif kind == ASSIGNMENT_WHO_LEAST_DID_FIRST:
				row = self.db.one('SELECT user_id FROM chores_execution_users_statistics WHERE chore_id = ? ORDER BY execution_count LIMIT 1', [chore_id])
				if row is not None:
					next_user = row['user_id']

		self.db.update('chores', chore_id, {'next_execution_assigned_to_user_id': next_user})

	def calculate_next_assignments(self, chore_id=None):
		if chore_id is None:
			for row in self.db.query('SELECT id FROM chores'):
				self.calculate_next_assignment(row['id'])
		else:
			self.calculate_next_assignment(chore_id)


def migrate_9017(db):
	"""Two chores may share a name (migration 9017), such as one "Pack snacks" per child, each assigned
	to its own person. grocy's chores table has kept name UNIQUE since chores were habits (migration 10),
	though everything finds a chore by its id. SQLite can't drop a constraint, so the table is rebuilt
	from its own definition minus that UNIQUE, with its rows, ids and next id, and its triggers and
	indexes as they were (read back, so a database from a newer grocy keeps its own)."""
	sql = db.scalar("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chores'")
	if not sql:
		return
	rebuilt = re.sub(r'(\bname\s+TEXT\s+NOT\s+NULL)\s+UNIQUE\b', r'\1', sql, count=1, flags=re.IGNORECASE)
	if rebuilt == sql:
		return  # Already without it
	extras = [r['sql'] for r in db.query(
		"SELECT sql FROM sqlite_master WHERE tbl_name = 'chores' AND type IN ('trigger', 'index') AND sql IS NOT NULL")]
	columns = ', '.join(f'"{r["name"]}"' for r in db.query('PRAGMA table_info(chores)'))
	seq = db.scalar("SELECT seq FROM sqlite_sequence WHERE name = 'chores'")
	# As grocy's own table rebuilds do: views and other tables' triggers name chores, and keep doing so
	db.execute('PRAGMA legacy_alter_table = ON')
	try:
		db.execute('ALTER TABLE chores RENAME TO chores_9017_old')
		db.execute(rebuilt)
		db.execute(f'INSERT INTO chores ({columns}) SELECT {columns} FROM chores_9017_old')
		db.execute('DROP TABLE chores_9017_old')
		for statement in extras:
			db.execute(statement)
		if seq is not None:
			db.execute("UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = 'chores'", [seq])
			if db.scalar("SELECT COUNT(*) FROM sqlite_sequence WHERE name = 'chores'") == 0:
				db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('chores', ?)", [seq])
	finally:
		db.execute('PRAGMA legacy_alter_table = OFF')


# chores_current over grocy's (now chores_schedule), with a pause applied (migration 9030). [s] is the
# schedule's row, [h] the chore; :until stands for h.paused_until.
_PAUSE_APPLIES = """(h.paused_until IS NOT NULL AND s.next_estimated_execution_time IS NOT NULL
	AND DATE(s.next_estimated_execution_time) <= h.paused_until
	AND (DATE(s.next_estimated_execution_time) >= IFNULL(h.paused_from, '') OR DATE('now', 'localtime') >= IFNULL(h.paused_from, '')))"""

# The first day the chore's schedule has after the pause: the next of its weekdays, its day of the month or of
# the year; the day after for the rest (daily, hourly, adaptive), at the time of day it had
_RESUME_DAY = """IFNULL(CASE h.period_type
	WHEN 'weekly' THEN IFNULL((SELECT MIN(d) FROM (
		SELECT 'sunday' AS day, DATE(h.paused_until, '+1 day', 'weekday 0') AS d
		UNION ALL SELECT 'monday', DATE(h.paused_until, '+1 day', 'weekday 1')
		UNION ALL SELECT 'tuesday', DATE(h.paused_until, '+1 day', 'weekday 2')
		UNION ALL SELECT 'wednesday', DATE(h.paused_until, '+1 day', 'weekday 3')
		UNION ALL SELECT 'thursday', DATE(h.paused_until, '+1 day', 'weekday 4')
		UNION ALL SELECT 'friday', DATE(h.paused_until, '+1 day', 'weekday 5')
		UNION ALL SELECT 'saturday', DATE(h.paused_until, '+1 day', 'weekday 6')
	) WHERE INSTR(IFNULL(h.period_config, ''), day) > 0), DATE(h.paused_until, '+1 day'))
	WHEN 'monthly' THEN CASE
		WHEN DATE(h.paused_until, 'start of month', '+' || CAST(IFNULL(h.period_days, 1) - 1 AS TEXT) || ' day') > h.paused_until
		THEN DATE(h.paused_until, 'start of month', '+' || CAST(IFNULL(h.period_days, 1) - 1 AS TEXT) || ' day')
		ELSE DATE(h.paused_until, 'start of month', '+1 month', '+' || CAST(IFNULL(h.period_days, 1) - 1 AS TEXT) || ' day') END
	WHEN 'yearly' THEN CASE
		WHEN STRFTIME('%Y', h.paused_until) || SUBSTR(CAST(h.start_date AS TEXT), 5, 6) > h.paused_until
		THEN STRFTIME('%Y', h.paused_until) || SUBSTR(CAST(h.start_date AS TEXT), 5, 6)
		ELSE CAST(CAST(STRFTIME('%Y', h.paused_until) AS INTEGER) + 1 AS TEXT) || SUBSTR(CAST(h.start_date AS TEXT), 5, 6) END
	ELSE DATE(h.paused_until, '+1 day')
END, DATE(h.paused_until, '+1 day'))"""

CHORES_CURRENT_9030 = f"""CREATE VIEW chores_current
AS
SELECT
	s.id,
	s.chore_id,
	s.chore_name,
	s.last_tracked_time,
	CASE WHEN {_PAUSE_APPLIES} THEN ({_RESUME_DAY}) || ' ' || TIME(s.next_estimated_execution_time)
	ELSE s.next_estimated_execution_time END AS next_estimated_execution_time,
	s.track_date_only,
	s.next_execution_assigned_to_user_id,
	s.is_rescheduled,
	s.is_reassigned,
	-- Basil's: the pause, while it hasn't ended, and whether it's on today
	CASE WHEN h.paused_until >= DATE('now', 'localtime') THEN h.paused_from END AS paused_from,
	CASE WHEN h.paused_until >= DATE('now', 'localtime') THEN h.paused_until END AS paused_until,
	CASE WHEN h.paused_until >= DATE('now', 'localtime') AND DATE('now', 'localtime') >= IFNULL(h.paused_from, '')
		THEN 1 ELSE 0 END AS is_paused
FROM chores_schedule s
JOIN chores h ON h.id = s.chore_id"""


def migrate_9030(db):
	"""A chore can be paused for a stretch of days (migration 9030): chores.paused_from (none: from now) and
	paused_until, dates. grocy's chores_current becomes chores_schedule, read back so it stays as it was, and
	chores_current is that with the pause applied (CHORES_CURRENT_9030)."""
	db.execute('ALTER TABLE chores ADD COLUMN paused_from DATE')
	db.execute('ALTER TABLE chores ADD COLUMN paused_until DATE')
	# Each is a date, and a pause has an end, on or after its start (triggers: SQLite can't add a CHECK
	# across columns to a table that exists)
	for when in ('INSERT', 'UPDATE OF paused_from, paused_until'):
		db.execute(f"""CREATE TRIGGER chores_pause_{when.split()[0].lower()} BEFORE {when} ON chores
			BEGIN
				SELECT RAISE(ABORT, 'paused_from and paused_until must be dates, YYYY-MM-DD')
					WHERE (NEW.paused_from IS NOT NULL AND NEW.paused_from IS NOT DATE(NEW.paused_from))
						OR (NEW.paused_until IS NOT NULL AND NEW.paused_until IS NOT DATE(NEW.paused_until));
				SELECT RAISE(ABORT, 'A pause needs the day it ends') WHERE NEW.paused_from IS NOT NULL AND NEW.paused_until IS NULL;
				SELECT RAISE(ABORT, 'A pause can''t end before it starts') WHERE NEW.paused_until < NEW.paused_from;
			END""")
	sql = db.scalar("SELECT sql FROM sqlite_master WHERE type = 'view' AND name = 'chores_current'")
	renamed = re.sub(r'^\s*CREATE\s+VIEW\s+chores_current\b', 'CREATE VIEW chores_schedule', sql, count=1, flags=re.IGNORECASE)
	if renamed == sql:
		raise RuntimeError('chores_current is not a view this migration knows')
	db.execute('DROP VIEW chores_current')
	db.execute(renamed)
	db.execute(CHORES_CURRENT_9030)
