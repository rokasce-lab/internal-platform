"""Chat turns run on the server, apart from the HTTP request that started them.

A proxy in front of the vibe environment ends every request after ~15 s, and an agent turn can take minutes. So a turn's
chunks go into a ChatRun; any number of requests can watch it, each getting a full replay and then what is new. When a
request is cut, the browser reconnects (GET /api/chat/{id}/stream) and the turn carries on regardless.

The registry is in memory: this works because the app runs as one pod. A restart loses running turns (db.py marks their
traces as failed on startup). Workflow runs (workflows.py) are background tasks too, but go on after a restart.
"""

import asyncio
from collections.abc import AsyncGenerator, Coroutine

from ..core.messages import STREAM_END, Chunk, sse
from ..core.tracer import Tracer

KEEP_FINISHED_S = 10 * 60
KEEP_ALIVE_S = 5.0  # comments that stop idle-connection timeouts while an agent works without output

_background: set[asyncio.Task[None]] = set()  # the event loop itself keeps only weak references
_runs: dict[str, ChatRun] = {}


def in_background(work: Coroutine[None, None, None]) -> asyncio.Task[None]:
    # Eager: a task cancelled before its first step would never reach its own `finally`.
    task = asyncio.create_task(work, eager_start=True)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def close() -> None:
    """The server is stopping: ends every turn, so that what was shown is kept and the trace says why."""
    tasks = list(_background)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


class ChatRun:
    """A conversation's current or recently finished turn."""

    def __init__(self, tracer: Tracer) -> None:
        self.tracer = tracer
        self.over = False
        """Finished, or being stopped: the next question may be asked."""
        self.done = False
        """Finished, and its answer stored."""
        self._sent: list[str] = []
        self._progress: dict[str, int] = {}  # where each tool call's latest unfinished output is in _sent
        self._news = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def start(self, work: Coroutine[None, None, None]) -> None:
        async def run() -> None:
            try:
                await work
            finally:
                self.over = self.done = True
                self._tell()
                asyncio.get_running_loop().call_later(KEEP_FINISHED_S, self._forget)

        _runs[self.tracer.conversation_id] = self
        self._task = in_background(run())

    def send(self, chunk: Chunk) -> None:
        if chunk["type"] == "tool-output-available":
            # Each output carries the agent's whole message so far, so a replay needs only the latest one.
            before = self._progress.get(chunk["toolCallId"])
            if before is not None:
                self._sent[before] = ""
            self._progress[chunk["toolCallId"]] = len(self._sent)
        self._sent.append(sse(chunk))
        self._tell()

    def stop(self) -> None:
        if self._task and not self.over:
            self.over = True
            self.tracer.cancelled = "stopped by the user"
            self._task.cancel()

    async def watch(self) -> AsyncGenerator[str]:
        """Full replay, then live. A watcher that goes away changes nothing."""
        seen = 0
        while True:
            news = self._news
            while seen < len(self._sent):
                seen += 1
                if chunk := self._sent[seen - 1]:
                    yield chunk
            if self.done:
                yield STREAM_END
                return
            if news is self._news:
                try:
                    await asyncio.wait_for(news.wait(), KEEP_ALIVE_S)
                except TimeoutError:
                    yield ": keep-alive\n\n"

    def _tell(self) -> None:
        self._news.set()
        self._news = asyncio.Event()

    def _forget(self) -> None:
        if _runs.get(self.tracer.conversation_id) is self:
            del _runs[self.tracer.conversation_id]


def get(conversation_id: str) -> ChatRun | None:
    return _runs.get(conversation_id)
