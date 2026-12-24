"""Starts the runs of the workflows that have a schedule (schedule.py), for as long as the server is up.

Every TICK_S seconds it looks, for each such workflow, at the slots that have come due since it last looked, and
starts a run for the newest of them: trigger `schedule`, started by the workflow's schedule, running as the workflow's
service identity, with the schedule's parameters.

One run per slot. The run's idempotency key is made of the workflow's name and the slot's time, so starting it again
gives the run that is there: after a restart, in a second tick, or when the clock was set back.

How far it has looked is kept in the database for each workflow (`schedules`), so that a new process knows which slots
the last one never saw. After such a gap only the newest missed slot gets a run, recorded as late; the ones before it
get none, and neither does a slot that is older than CATCH_UP_S. A workflow that it sees for the first time starts with
its next slot.

A slot gets its run whether or not an earlier run of the workflow is still going: runs are independent, and a workflow
that must not overlap itself has to see to that in its steps.

Only one process may do this. What keeps a slot to one run is the run's record, and the database is a file of the
instance's own: a second instance would not see the first one's runs, and would start its own run for every slot, so
that whatever the workflow sends would be sent twice. So the server runs as one instance while the scheduler is on, and
any further one needs SCHEDULER=off (docs/architecture.md, "Schedules").
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from ..core import db, settings
from ..identity.credentials import StartedBy
from . import runs, workflows
from .workflows import Workflow

log = logging.getLogger("uvicorn.error")

TICK_S = 30.0
"""Between two looks. A slot is a whole minute, so its run starts about this long after it at most."""

CATCH_UP_S = 24 * 60 * 60
"""How old a missed slot may be and still get its run when the scheduler looks again. A day: a job that the server
slept through at night still runs once people are back, while one from before a long weekend's outage doesn't start
days later, when what it would deliver is stale. Not a setting: one rule for every workflow and every deployment is
easier to reason about than a number that someone has to choose."""

LATE_AFTER_S = 2 * TICK_S
"""A run that starts this long after its slot is recorded as late. A scheduler that is up never takes that long."""


def utc_now() -> datetime:
    return datetime.now(UTC)


def start(clock: Callable[[], datetime] = utc_now, pause: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    """When the server starts, after it has resumed the unfinished runs. Stopped with the server's other background
    work (runs.close). Does nothing where the scheduler is switched off, which turns off the starting of runs only: a
    scheduled run that is under way is still resumed and finished."""
    if settings.scheduler_on():
        runs.in_background(_keep_looking(clock, pause))
    else:
        log.info("The scheduler is off (SCHEDULER): no workflow is started by its schedule")


async def _keep_looking(clock: Callable[[], datetime], pause: Callable[[float], Awaitable[None]]) -> None:
    while True:
        tick(clock())
        await pause(TICK_S)


def tick(now: datetime) -> list[dict[str, Any]]:
    """Starts what has come due by this moment, and returns the new runs. A workflow whose slots can't be looked at or
    whose run can't be started doesn't stop the others. It is looked at again in the next tick, from where it was last
    looked at with success."""
    scheduled = [workflow for workflow in workflows.registered() if workflow.schedule]
    started = []
    try:
        db.forget_schedules_except([workflow.name for workflow in scheduled])
    except Exception:
        log.exception("The scheduler could not forget the schedules that are gone")
    for workflow in scheduled:
        try:
            if run := _start_due(workflow, now):
                started.append(run)
        except Exception:
            log.exception("The scheduler could not start what is due of %s", workflow.name)
    return started


def _start_due(workflow: Workflow, now: datetime) -> dict[str, Any] | None:
    schedule, run = workflow.schedule, None
    assert schedule
    looked_until = db.schedule_checked_until(workflow.name)
    if looked_until is not None:  # else it is new here, and starts with its next slot
        since = max(datetime.fromtimestamp(looked_until / 1000, UTC), now - timedelta(seconds=CATCH_UP_S))
        if due := schedule.due(since, now):
            run = _start(workflow, due[-1], now, missed=len(due) - 1)
    # After the run is there: a process that stops in between looks at the slot again, and finds its run.
    db.keep_schedule_checked_until(workflow.name, _ms(now))
    return run


def _start(workflow: Workflow, slot: datetime, now: datetime, missed: int) -> dict[str, Any] | None:
    schedule = workflow.schedule
    assert schedule
    late = (now - slot).total_seconds() > LATE_AFTER_S
    run, new = workflows.start(
        workflow.name,
        schedule.parameters,
        StartedBy("schedule", workflow.name),
        "schedule",
        idempotency_key=f"{workflow.name}@{slot:%Y-%m-%dT%H:%M:%SZ}",
        scheduled_for=_ms(slot),
        late=late,
    )
    if not new:
        return None
    when = f"{slot:%Y-%m-%d %H:%M} UTC"
    if late:
        log.warning("Run %s of %s is for %s and starts late", run["id"], workflow.name, when)
    if missed:
        log.warning("Slots of %s before %s that were missed and get no run: %d", workflow.name, when, missed)
    return run


def next_due(workflow: Workflow, now: datetime) -> int | None:
    """When the scheduler next starts a run of it, in milliseconds since 1970: None for a workflow without a schedule,
    and for every workflow while the scheduler is off."""
    if not workflow.schedule or not settings.scheduler_on():
        return None
    return _ms(workflow.schedule.next_after(now))


def _ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)
