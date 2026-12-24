"""SQLite under DATA_DIR (/data in the vibe app environment, the only persistent path): conversations, turns, spans,
prompt versions, the runs of chat turns and workflows with their steps, the steps' items and the steps' spans, and of
the schedules how far the scheduler has looked, what became of each slot, and who switched one off or on.

Called from the event loop only, so one connection is enough. Rows come back as the pages read them (camelCase).
"""

import json
import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import settings
from .messages import clean

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  messages TEXT NOT NULL DEFAULT '[]',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS conversations_owner ON conversations(owner, updated_at);
CREATE TABLE IF NOT EXISTS turns (
  id TEXT PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  owner TEXT NOT NULL,
  source TEXT NOT NULL,
  question TEXT NOT NULL,
  answer TEXT,
  status TEXT NOT NULL,
  error TEXT,
  started_at INTEGER NOT NULL,
  ended_at INTEGER
);
CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation_id, started_at);
CREATE TABLE IF NOT EXISTS spans (
  id TEXT PRIMARY KEY,
  turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
  parent_id TEXT,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  input TEXT,
  output TEXT,
  attrs TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  started_at INTEGER NOT NULL,
  ended_at INTEGER
);
CREATE INDEX IF NOT EXISTS spans_turn ON spans(turn_id, started_at);
CREATE TABLE IF NOT EXISTS prompt_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  key TEXT NOT NULL,
  text TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_by TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS prompt_versions_key ON prompt_versions(key, id);
"""

# In SQL that Postgres takes as well, for a later move: BIGINT for times (its INTEGER is too small), no rowid.
# Who started a run (started_by*) is apart from what it runs as (runs_as*). The three columns can be empty in the
# table, as they were added to tables that had rows (_add_started_by); every row has them once the database is open.
# scheduled_for and late are only those of a run that a schedule started: the slot it is for, and whether it was
# started late (1) or not (0).
# schedule_slots has a row for each slot. Only the older slots of a gap, missed or skipped while the schedule was off,
# share a row: it is under the last of them, with the first in first_slot, and count is empty when they were too many
# to be counted.
RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  version TEXT,
  trigger TEXT NOT NULL,
  runs_as_kind TEXT NOT NULL,
  runs_as TEXT NOT NULL,
  runs_as_subject TEXT,
  started_by_kind TEXT,
  started_by TEXT,
  started_by_subject TEXT,
  parameters TEXT NOT NULL DEFAULT '{}',
  context TEXT NOT NULL DEFAULT '[]',
  idempotency_key TEXT,
  scheduled_for BIGINT,
  late INTEGER,
  turn_id TEXT UNIQUE REFERENCES turns(id) ON DELETE CASCADE,
  status TEXT NOT NULL,
  error TEXT,
  input_tokens BIGINT NOT NULL DEFAULT 0,
  output_tokens BIGINT NOT NULL DEFAULT 0,
  created_at BIGINT NOT NULL,
  started_at BIGINT,
  ended_at BIGINT,
  UNIQUE (name, runs_as_kind, runs_as, idempotency_key)
);
CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at);
CREATE INDEX IF NOT EXISTS runs_runs_as ON runs(runs_as, created_at);
CREATE TABLE IF NOT EXISTS steps (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  position INTEGER NOT NULL,
  attempt INTEGER NOT NULL,
  idempotency_key TEXT NOT NULL,
  status TEXT NOT NULL,
  input TEXT,
  output TEXT,
  error TEXT,
  started_at BIGINT NOT NULL,
  ended_at BIGINT,
  UNIQUE (run_id, position, attempt)
);
CREATE TABLE IF NOT EXISTS step_items (
  idempotency_key TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  output TEXT NOT NULL,
  created_at BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS step_spans (
  id TEXT PRIMARY KEY,
  step_id TEXT NOT NULL REFERENCES steps(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  status TEXT NOT NULL,
  input TEXT,
  output TEXT,
  attrs TEXT NOT NULL DEFAULT '{}',
  error TEXT,
  started_at BIGINT NOT NULL,
  ended_at BIGINT
);
CREATE INDEX IF NOT EXISTS step_spans_step ON step_spans(step_id, position);
CREATE TABLE IF NOT EXISTS schedules (
  workflow TEXT PRIMARY KEY,
  checked_until BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS schedule_slots (
  workflow TEXT NOT NULL,
  slot BIGINT NOT NULL,
  first_slot BIGINT NOT NULL,
  count BIGINT,
  outcome TEXT NOT NULL,
  run_id TEXT,
  recorded_at BIGINT NOT NULL,
  PRIMARY KEY (workflow, slot)
);
CREATE TABLE IF NOT EXISTS schedule_switches (
  workflow TEXT NOT NULL,
  position INTEGER NOT NULL,
  is_on INTEGER NOT NULL,
  changed_by TEXT NOT NULL,
  changed_at BIGINT NOT NULL,
  PRIMARY KEY (workflow, position)
);
"""

RESTARTED = "the server restarted during this turn"
STEP_RESTARTED = "the server restarted during this step"


def now() -> int:
    return int(time.time() * 1000)


@cache
def _open(data_dir: str) -> sqlite3.Connection:
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(Path(data_dir) / "agent-chat.sqlite", autocommit=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA + RUNS_SCHEMA)
    # Columns added since a table was first made, which CREATE TABLE IF NOT EXISTS leaves out.
    there = {column["name"] for column in db.execute("PRAGMA table_info(runs)")}
    added = {"context": "TEXT NOT NULL DEFAULT '[]'", "scheduled_for": "BIGINT", "late": "INTEGER"}
    for column, type in added.items():
        if column not in there:
            db.execute(f"ALTER TABLE runs ADD COLUMN {column} {type}")
    _add_started_by(db)
    # Turns run in memory (runs.py): any still "running" now died with the last process.
    for table in ("turns", "spans"):
        ended = f"UPDATE {table} SET status = 'error', error = ?, ended_at = ? WHERE status = 'running'"
        db.execute(ended, (RESTARTED, now()))
    ended = "UPDATE runs SET status = 'failed', error = ?, ended_at = ? WHERE kind = 'chat' AND status = 'running'"
    db.execute(ended, (RESTARTED, now()))
    # Workflow runs stay "running": workflows.py resumes them. Only the attempt that was under way is over, and the
    # calls it was making.
    ended = "UPDATE steps SET status = 'interrupted', error = ?, ended_at = ? WHERE status = 'running'"
    db.execute(ended, (STEP_RESTARTED, now()))
    ended = "UPDATE step_spans SET status = 'error', error = ?, ended_at = ? WHERE status = 'running'"
    db.execute(ended, (STEP_RESTARTED, now()))
    return db


STARTED_BY = ("started_by_kind", "started_by", "started_by_subject")


def _add_started_by(db: sqlite3.Connection) -> None:
    """There is no migration tool, and CREATE TABLE IF NOT EXISTS leaves a table from an earlier version as it is. So
    the columns that say who started a run are added to such a table here, and filled in: until they existed a run ran
    as whoever started it. No row is rewritten otherwise, and every statement can be repeated, so a start that was cut
    short is finished by the next one. That also fills in the rows of an earlier version that ran again in between,
    which can still write to the table, as the columns may be empty."""
    there = {column["name"] for column in db.execute("PRAGMA table_info(runs)")}
    for column in STARTED_BY:
        if column not in there:
            db.execute(f"ALTER TABLE runs ADD COLUMN {column} TEXT")
    db.execute(
        """UPDATE runs SET started_by_kind = runs_as_kind, started_by = runs_as, started_by_subject = runs_as_subject
           WHERE started_by IS NULL"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS runs_started_by ON runs(started_by, created_at)")


def _run(sql: str, *values: Any) -> list[dict[str, Any]]:
    rows = _open(settings.optional("DATA_DIR", "./data")).execute(sql, clean(list(values)))
    return [dict(row) for row in rows]


@contextmanager
def together() -> Generator[None]:
    """What is written inside is stored as a whole or not at all. Nothing may be awaited inside."""
    _run("BEGIN")
    try:
        yield
        _run("COMMIT")
    except BaseException:
        _run("ROLLBACK")
        raise


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value, default=str)


def get_conversation(id: str) -> dict[str, Any] | None:
    for row in _run("SELECT id, owner, title, messages FROM conversations WHERE id = ?", id):
        return row | {"messages": clean(json.loads(row["messages"]))}
    return None


def create_conversation(id: str, owner: str, title: str) -> None:
    _run(
        "INSERT INTO conversations (id, owner, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        *(id, owner, title[:120], now(), now()),
    )


def save_messages(id: str, messages: list[dict[str, Any]]) -> None:
    _run("UPDATE conversations SET messages = ?, updated_at = ? WHERE id = ?", _json(messages), now(), id)


def save_answer(id: str, question_id: str, answer: dict[str, Any]) -> None:
    """Puts the answer after its question, in the conversation as it is now: a stopped turn may end after the next
    question was asked."""
    messages = (get_conversation(id) or {"messages": []})["messages"]
    for i in reversed(range(len(messages))):
        if messages[i]["id"] == question_id:
            save_messages(id, [*messages[: i + 1], answer, *messages[i + 1 :]])
            return


def list_conversations(owner: str | None = None) -> list[dict[str, Any]]:
    """Without an owner, everyone's (admins)."""
    return _run(
        """SELECT id, owner, title, updated_at AS updatedAt,
             (SELECT COUNT(*) FROM turns WHERE conversation_id = conversations.id) AS turns
           FROM conversations WHERE ? IS NULL OR owner = ? ORDER BY updated_at DESC LIMIT 200""",
        *(owner, owner),
    )


def delete_conversation(id: str) -> None:
    _run("DELETE FROM conversations WHERE id = ?", id)


def insert_turn(
    id: str, conversation_id: str, owner: str, source: str, question: str, subject: str | None = None
) -> None:
    """With its run, which has the same id and is deleted with it."""
    at = now()
    program = source == "api"
    who = ("api_key" if program else "person", owner.removeprefix("api:") if program else owner, subject)
    with together():
        _run(
            """INSERT INTO turns (id, conversation_id, owner, source, question, status, started_at)
               VALUES (?, ?, ?, ?, ?, 'running', ?)""",
            *(id, conversation_id, owner, source, question, at),
        )
        _run(
            """INSERT INTO runs (id, kind, name, trigger, runs_as_kind, runs_as, runs_as_subject, started_by_kind,
                 started_by, started_by_subject, turn_id, status, created_at, started_at)
               VALUES (?, 'chat', 'orchestrator', ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
            *(id, "api" if program else "chat", *who, *who, id, at, at),  # a turn runs as whoever asked
        )


def finish_turn(id: str, answer: str | None, error: str | None, stopped: bool = False) -> None:
    """Stopped: by the user, which is no failure of its run."""
    with together():
        _run(
            "UPDATE turns SET answer = ?, error = ?, status = ?, ended_at = ? WHERE id = ?",
            *(answer, error, "error" if error else "ok", now(), id),
        )
        finish_run(id, "cancelled" if stopped else "failed" if error else "succeeded", error)


def get_turn(id: str) -> dict[str, Any] | None:
    found = _run(
        "SELECT id, conversation_id AS conversationId, owner, answer, status, error FROM turns WHERE id = ?", id
    )
    return found[0] if found else None


def list_turns(conversation_id: str) -> list[dict[str, Any]]:
    """The conversation's turns, each with its spans."""
    turns = _run(
        """SELECT id, source, question, answer, status, error, started_at AS startedAt, ended_at AS endedAt
           FROM turns WHERE conversation_id = ? ORDER BY started_at""",
        conversation_id,
    )
    return [turn | {"spans": _list_spans(turn["id"])} for turn in turns]


def insert_span(id: str, turn_id: str, parent_id: str | None, kind: str, name: str, input: Any, attrs: dict) -> None:
    _run(
        """INSERT INTO spans (id, turn_id, parent_id, kind, name, status, input, attrs, started_at)
           VALUES (?, ?, ?, ?, ?, 'running', ?, ?, ?)""",
        *(id, turn_id, parent_id, kind, name, _json(input), _json(attrs), now()),
    )


def finish_span(id: str, output: Any, error: str | None, attrs: dict) -> None:
    _run(
        "UPDATE spans SET output = ?, error = ?, status = ?, attrs = ?, ended_at = ? WHERE id = ?",
        *(_json(output), error, "error" if error else "ok", _json(attrs), now(), id),
    )


def _list_spans(turn_id: str) -> list[dict[str, Any]]:
    rows = _run(
        """SELECT id, parent_id AS parentId, kind, name, status, input, output, attrs, error,
             started_at AS startedAt, ended_at AS endedAt
           FROM spans WHERE turn_id = ? ORDER BY started_at, rowid""",
        turn_id,
    )
    return [row | {key: clean(json.loads(row[key] or "null")) for key in ("input", "output", "attrs")} for row in rows]


# Prompt versions are only ever added: every save, reset or restore is a new one, and the newest wins.


def insert_prompt_version(key: str, text: str, note: str, by: str) -> int:
    added = _run(
        "INSERT INTO prompt_versions (key, text, note, created_by, created_at) VALUES (?, ?, ?, ?, ?) RETURNING id",
        *(key, text, note, by, now()),
    )
    return added[0]["id"]


def latest_prompt_versions() -> dict[str, dict[str, Any]]:
    """The newest version of every key that has one."""
    rows = _run(
        "SELECT id, key, text FROM prompt_versions WHERE id IN (SELECT MAX(id) FROM prompt_versions GROUP BY key)"
    )
    return {row["key"]: row for row in rows}


def list_prompt_versions(key: str) -> list[dict[str, Any]]:
    return _run(
        """SELECT id, text, note, created_by AS createdBy, created_at AS createdAt
           FROM prompt_versions WHERE key = ? ORDER BY id DESC""",
        key,
    )


# Runs: one row per chat turn and per workflow run; steps are those of workflow runs, one row per attempt.

_RUN = """runs.id, runs.kind, runs.name, runs.version, runs.trigger, runs.runs_as_kind AS "runsAsKind",
  runs.runs_as AS "runsAs", runs.runs_as_subject AS "runsAsSubject", runs.started_by_kind AS "startedByKind",
  runs.started_by AS "startedBy", runs.started_by_subject AS "startedBySubject", runs.status, runs.error,
  runs.input_tokens AS "inputTokens", runs.output_tokens AS "outputTokens",
  runs.created_at AS "createdAt", runs.started_at AS "startedAt", runs.ended_at AS "endedAt",
  turns.conversation_id AS "conversationId", runs.turn_id AS "turnId",
  runs.scheduled_for AS "scheduledFor", runs.late
"""


def _runs(sql: str, *values: Any) -> list[dict[str, Any]]:
    """Rows of runs. `late` is whether the schedule started the run late: false for a run that no schedule started."""
    return [row | {"late": bool(row["late"])} for row in _run(sql, *values)]


def create_workflow_run(
    name: str,
    version: str,
    trigger: str,
    started_by: tuple[str, str, str | None],
    parameters: str,
    idempotency_key: str | None,
    runs_as: tuple[str, str, str | None] | None = None,
    context: str = "[]",
    scheduled_for: int | None = None,
    late: bool | None = None,
) -> tuple[str, bool]:
    """The run's id, and whether it is new: the same starter's idempotency key gives the run it was first used for.
    Each of the two is a kind, a name and a person's id at the provider. Without `runs_as`, the run runs as its
    starter. `context` is the settings the run is given, as JSON: `[{name, version, values}]`. `scheduled_for` and
    `late` are those of a run that a schedule starts."""
    runs_as = runs_as or started_by
    starter = started_by[:2]
    key = idempotency_key
    if key is not None:
        wrapped = json.dumps([*starter, key])
        for found in _run(
            """SELECT id FROM runs WHERE kind = 'workflow' AND name = ? AND started_by_kind = ? AND started_by = ?
                 AND idempotency_key IN (?, ?) ORDER BY created_at, id LIMIT 1""",
            *(name, *starter, key, wrapped),
        ):
            return found["id"], False
        if runs_as[:2] != starter:
            # The table keeps keys apart by what a run runs as, from when that was its starter, and SQLite can't change
            # a table's constraint. Every starter of a workflow with a service identity has that one, so their keys are
            # kept apart here: with the starter in what is stored.
            key = wrapped
    id = str(uuid4())
    _run(
        """INSERT INTO runs (id, kind, name, version, trigger, runs_as_kind, runs_as, runs_as_subject, started_by_kind,
             started_by, started_by_subject, parameters, context, idempotency_key, scheduled_for, late, status,
             created_at)
           VALUES (?, 'workflow', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)""",
        *(id, name, version, trigger, *runs_as, *started_by, parameters, context, key, scheduled_for, late, now()),
    )
    return id, True


def start_run(id: str) -> None:
    """Also for a resumed run, which keeps the time it first started."""
    _run("UPDATE runs SET status = 'running', started_at = COALESCE(started_at, ?) WHERE id = ?", now(), id)


def finish_run(id: str, status: str, error: str | None) -> None:
    _run("UPDATE runs SET status = ?, error = ?, ended_at = ? WHERE id = ?", status, error, now(), id)


def add_usage(run_id: str, input_tokens: int, output_tokens: int) -> None:
    _run(
        "UPDATE runs SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ? WHERE id = ?",
        *(input_tokens, output_tokens, run_id),
    )


def list_runs(
    kind: str | None = None, status: str | None = None, person: str | None = None, trigger: str | None = None
) -> list[dict[str, Any]]:
    """The newest first, without their parameters; with a person's email, only those that they started."""
    wanted = {"runs.kind": kind, "runs.status": status, "runs.started_by": person, "runs.trigger": trigger}
    if person is not None:
        wanted["runs.started_by_kind"] = "person"
    given = {column: value for column, value in wanted.items() if value is not None}
    where = " AND ".join(f"{column} = ?" for column in given) or "1 = 1"
    return _runs(
        f"""SELECT {_RUN} FROM runs LEFT JOIN turns ON turns.id = runs.turn_id
            WHERE {where} ORDER BY runs.created_at DESC, runs.id LIMIT 200""",
        *given.values(),
    )


def get_run(id: str, spans: bool = False) -> dict[str, Any] | None:
    """With its parameters, the settings it was given (`context`), and its steps in order. With `spans`, every attempt
    at a step also has the model and tool calls it made, in the order they began."""
    found = _runs(
        f"""SELECT {_RUN}, runs.parameters, runs.context FROM runs LEFT JOIN turns ON turns.id = runs.turn_id
            WHERE runs.id = ?""",
        id,
    )
    if not found:
        return None
    steps = _run(
        """SELECT id, name, position, attempt, status, input, output, error, idempotency_key AS "idempotencyKey",
             started_at AS "startedAt", ended_at AS "endedAt"
           FROM steps WHERE run_id = ? ORDER BY position, attempt""",
        id,
    )
    made = _step_spans(id) if spans else {}
    for step in steps:
        step |= {key: clean(json.loads(step[key] or "null")) for key in ("input", "output")}
        step_id = step.pop("id")
        if spans:
            step["spans"] = made.get(step_id, [])
    decoded = {key: clean(json.loads(found[0][key])) for key in ("parameters", "context")}
    return found[0] | decoded | {"steps": steps}


def delete_run(id: str) -> None:
    """With its steps, their items and their spans."""
    _run("DELETE FROM runs WHERE id = ?", id)


def unfinished_workflow_runs() -> list[dict[str, Any]]:
    """The oldest first."""
    return _runs(
        f"""SELECT {_RUN} FROM runs LEFT JOIN turns ON turns.id = runs.turn_id
            WHERE runs.kind = 'workflow' AND runs.status IN ('queued', 'running') ORDER BY runs.created_at, runs.id"""
    )


def insert_step(run_id: str, name: str, position: int, attempt: int, idempotency_key: str, input: str) -> str:
    id = str(uuid4())
    _run(
        """INSERT INTO steps (id, run_id, name, position, attempt, idempotency_key, status, input, started_at)
           VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
        *(id, run_id, name, position, attempt, idempotency_key, input, now()),
    )
    return id


def finish_step(id: str, status: str, output: str | None, error: str | None) -> None:
    _run(
        "UPDATE steps SET status = ?, output = ?, error = ?, ended_at = ? WHERE id = ?",
        *(status, output, error, now(), id),
    )


def insert_step_span(id: str, step_id: str, kind: str, name: str, input: Any, attrs: dict) -> None:
    """A model or tool call that an attempt at a step makes, after those it began before."""
    _run(
        """INSERT INTO step_spans (id, step_id, position, kind, name, status, input, attrs, started_at)
           SELECT ?, ?, COUNT(*) + 1, ?, ?, 'running', ?, ?, ? FROM step_spans WHERE step_id = ?""",
        *(id, step_id, kind, name, _json(input), _json(attrs), now(), step_id),
    )


def finish_step_span(id: str, output: Any, error: str | None, attrs: dict) -> None:
    _run(
        "UPDATE step_spans SET output = ?, error = ?, status = ?, attrs = ?, ended_at = ? WHERE id = ?",
        *(_json(output), error, "error" if error else "ok", _json(attrs), now(), id),
    )


def _step_spans(run_id: str) -> dict[str, list[dict[str, Any]]]:
    """The run's spans by the id of the attempt that made them."""
    rows = _run(
        """SELECT step_spans.id, step_spans.step_id, step_spans.kind, step_spans.name, step_spans.status,
             step_spans.input, step_spans.output, step_spans.attrs, step_spans.error,
             step_spans.started_at AS "startedAt", step_spans.ended_at AS "endedAt"
           FROM step_spans JOIN steps ON steps.id = step_spans.step_id
           WHERE steps.run_id = ? ORDER BY step_spans.position""",
        run_id,
    )
    by_step: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        row |= {key: clean(json.loads(row[key] or "null")) for key in ("input", "output", "attrs")}
        by_step.setdefault(row.pop("step_id"), []).append(row)
    return by_step


def step_item(idempotency_key: str) -> str | None:
    """What a part of a step returned, as JSON, if it was done already (StepContext.once)."""
    found = _run("SELECT output FROM step_items WHERE idempotency_key = ?", idempotency_key)
    return found[0]["output"] if found else None


def keep_step_item(idempotency_key: str, run_id: str, output: str) -> str:
    """Returns what is kept: the first result, should the same item ever be done twice at once."""
    _run(
        """INSERT INTO step_items (idempotency_key, run_id, output, created_at) VALUES (?, ?, ?, ?)
           ON CONFLICT (idempotency_key) DO NOTHING""",
        *(idempotency_key, run_id, output, now()),
    )
    return _run("SELECT output FROM step_items WHERE idempotency_key = ?", idempotency_key)[0]["output"]


# Schedules: how far the scheduler has looked, one row per workflow that has one; their slots; and their switches.


def schedule_checked_until(workflow: str) -> int | None:
    """Up to when the scheduler has looked for this workflow's due slots; None before it first looked."""
    found = _run("SELECT checked_until FROM schedules WHERE workflow = ?", workflow)
    return found[0]["checked_until"] if found else None


def keep_schedule_checked_until(workflow: str, moment: int) -> None:
    _run(
        """INSERT INTO schedules (workflow, checked_until) VALUES (?, ?)
           ON CONFLICT (workflow) DO UPDATE SET checked_until = excluded.checked_until""",
        *(workflow, moment),
    )


def forget_schedules_except(workflows: list[str]) -> None:
    """Of the workflows that have no schedule any more: one that gets a schedule again starts anew."""
    kept = f" WHERE workflow NOT IN ({', '.join('?' * len(workflows))})" if workflows else ""
    _run(f"DELETE FROM schedules{kept}", *workflows)


def keep_schedule_slot(
    workflow: str, slot: int, outcome: str, run_id: str | None = None, first: int | None = None, count: int | None = 1
) -> None:
    """What became of a slot, or of the `count` slots from `first` to this one. It replaces what was kept of the slot."""
    _run(
        """INSERT INTO schedule_slots (workflow, slot, first_slot, count, outcome, run_id, recorded_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (workflow, slot) DO UPDATE SET first_slot = excluded.first_slot, count = excluded.count,
             outcome = excluded.outcome, run_id = excluded.run_id, recorded_at = excluded.recorded_at""",
        *(workflow, slot, slot if first is None else first, count, outcome, run_id, now()),
    )


def list_schedule_slots(workflow: str, until: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
    """The newest first; with `until`, only what had begun by then."""
    return _run(
        """SELECT slot, first_slot AS "firstSlot", count, outcome, run_id AS "runId", recorded_at AS "recordedAt"
           FROM schedule_slots WHERE workflow = ? AND (? IS NULL OR first_slot <= ?) ORDER BY slot DESC LIMIT ?""",
        *(workflow, until, until, limit),
    )


def scheduled_run_under_way(workflow: str) -> bool:
    return bool(
        _run(
            """SELECT id FROM runs WHERE kind = 'workflow' AND name = ? AND trigger = 'schedule'
                 AND status IN ('queued', 'running') LIMIT 1""",
            workflow,
        )
    )


def insert_schedule_switch(workflow: str, on: bool, by: str) -> None:
    _run(
        """INSERT INTO schedule_switches (workflow, position, is_on, changed_by, changed_at)
           SELECT ?, COUNT(*) + 1, ?, ?, ? FROM schedule_switches WHERE workflow = ?""",
        *(workflow, int(on), by, now(), workflow),
    )


def list_schedule_switches(workflow: str, limit: int = 200) -> list[dict[str, Any]]:
    """Every time that someone switched the workflow's schedule off or on, the newest first."""
    rows = _run(
        """SELECT is_on AS "on", changed_by AS "changedBy", changed_at AS "changedAt"
           FROM schedule_switches WHERE workflow = ? ORDER BY position DESC LIMIT ?""",
        *(workflow, limit),
    )
    return [row | {"on": bool(row["on"])} for row in rows]
