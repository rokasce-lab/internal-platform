"""Records one turn as a tree of spans (decision G20), full payloads included (G23):

agent: orchestrator
├── model: one span per model call (tokens, latency)
├── tool: finance            (the orchestrator calling a domain agent)
│   └── agent: finance
│       ├── model ...
│       └── tool: bq-finance_run_query   (MCP tool call: args, result)
└── tool: apps_data
    └── external: nexos apps-data agent
"""

import asyncio
import re
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID, uuid4

from openai import APIStatusError

from . import db


def _summarize_html(text: str) -> str:
    """Error pages (Cloudflare, proxies) arrive as whole HTML documents; keep their title and Ray ID."""
    page = re.search(r"<!DOCTYPE html|<html", text, re.IGNORECASE)
    if not page:
        return text
    html = text[page.start() :]

    def find(pattern: str) -> str:
        match = re.search(pattern, html, re.IGNORECASE)
        return match[1].strip() if match else ""

    ray = find(r"Ray ID:\s*(?:<[^>]+>)*\s*([0-9a-f]+)")
    facts = [find(r"<title>([^<]*)</title>"), find(r"<h1[^>]*>([^<]*)</h1>"), ray and f"Cloudflare Ray ID {ray}"]
    return f"{text[: page.start()].strip()} [HTML page: {' · '.join(filter(None, facts)) or 'no title'}]"


def error_text(error: BaseException) -> str:
    while isinstance(error, BaseExceptionGroup):  # the MCP client raises its errors in groups
        error = error.exceptions[0]
    text = f"{type(error).__name__}: {error}"
    if isinstance(error, APIStatusError) and str(error) == f"Error code: {error.status_code}" and error.body:
        text += f" {error.body}"  # openai leaves a body without a message field (an error page, say) out of its text
    return _summarize_html(text)


@dataclass
class Span:
    id: str
    attrs: dict[str, Any]
    output: Any = None


@dataclass
class Tracer:
    conversation_id: str
    owner: str
    source: Literal["ui", "api"]
    question: str
    subject: str | None = None
    """The sign-in provider's id for the person who asked."""
    turn_id: str = field(default_factory=lambda: str(uuid4()))
    cancelled: str = db.RESTARTED
    """Why the turn is cancelled, when it is: the server is stopping, unless the Stop button says otherwise."""

    def __post_init__(self) -> None:
        db.insert_turn(self.turn_id, self.conversation_id, self.owner, self.source, self.question, self.subject)

    @contextmanager
    def span(
        self,
        kind: Literal["agent", "model", "tool", "external"],
        name: str,
        parent: str | None,
        input: Any = None,
        **attrs: Any,
    ) -> Generator[Span]:
        """The work done inside; set the span's output and attrs before leaving. An exception is recorded, not caught."""
        span = Span(str(uuid4()), attrs)
        db.insert_span(span.id, self.turn_id, parent, kind, name, input, attrs)
        try:
            yield span
        except BaseException as error:
            self._finish_span(kind, span, self._error_text(error))
            raise
        self._finish_span(kind, span, None)

    def _finish_span(self, kind: str, span: Span, error: str | None) -> None:
        db.finish_span(span.id, span.output, error, span.attrs)
        if kind in ("model", "external"):  # an agent's tokens are those of its model calls
            db.add_usage(self.turn_id, span.attrs.get("inputTokens") or 0, span.attrs.get("outputTokens") or 0)

    def traceparent(self, span: Span) -> str:
        """The span as W3C trace context: the turn is the trace. A parent id is half as long as our span ids, so it is
        the first half of one."""
        return f"00-{UUID(self.turn_id).hex}-{UUID(span.id).hex[:16]}-01"

    def finish(self, answer: str | None, error: BaseException | None = None) -> None:
        stopped = isinstance(error, asyncio.CancelledError) and self.cancelled != db.RESTARTED
        db.finish_turn(self.turn_id, answer, self._error_text(error) if error else None, stopped)

    def _error_text(self, error: BaseException) -> str:
        return self.cancelled if isinstance(error, asyncio.CancelledError) else error_text(error)
