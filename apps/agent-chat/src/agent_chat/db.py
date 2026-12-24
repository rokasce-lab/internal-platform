"""SQLite under DATA_DIR (/data in the vibe app environment, the only persistent path): conversations, turns, spans
and prompt versions.

Called from the event loop only, so one connection is enough. Rows come back as the pages read them (camelCase).
"""

import json
import sqlite3
import time
from functools import cache
from pathlib import Path
from typing import Any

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

RESTARTED = "the server restarted during this turn"


def now() -> int:
    return int(time.time() * 1000)


@cache
def _open(data_dir: str) -> sqlite3.Connection:
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(Path(data_dir) / "agent-chat.sqlite", autocommit=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    # Turns run in memory (runs.py): any still "running" now died with the last process.
    for table in ("turns", "spans"):
        ended = f"UPDATE {table} SET status = 'error', error = ?, ended_at = ? WHERE status = 'running'"
        db.execute(ended, (RESTARTED, now()))
    return db


def _run(sql: str, *values: Any) -> list[dict[str, Any]]:
    rows = _open(settings.optional("DATA_DIR", "./data")).execute(sql, clean(list(values)))
    return [dict(row) for row in rows]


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


def insert_turn(id: str, conversation_id: str, owner: str, source: str, question: str) -> None:
    _run(
        """INSERT INTO turns (id, conversation_id, owner, source, question, status, started_at)
           VALUES (?, ?, ?, ?, ?, 'running', ?)""",
        *(id, conversation_id, owner, source, question, now()),
    )


def finish_turn(id: str, answer: str | None, error: str | None) -> None:
    _run(
        "UPDATE turns SET answer = ?, error = ?, status = ?, ended_at = ? WHERE id = ?",
        *(answer, error, "error" if error else "ok", now(), id),
    )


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
