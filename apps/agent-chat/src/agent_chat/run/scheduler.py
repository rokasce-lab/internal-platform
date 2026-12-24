"""Starts the runs of the workflows that have a schedule (schedule.py), for as long as the server is up.

Every TICK_S seconds it looks, for each such workflow, at the slots that have come due since it last looked, and
starts a run for the newest of them: trigger `schedule`, started by the workflow's schedule, running as the workflow's
service identity, with the schedule's parameters.

One run per slot. The run's idempotency key is made of the workflow's name and the slot's time, so starting it again
gives the run that is there.

What became of every slot is kept in the database (`schedule_slots`), together with the run if it got one:

- `started`, or `started_late` when that was more than LATE_AFTER_S after the slot, or after the slot was skipped by a
  schedule that was off;
- `skipped_overlap`: an earlier scheduled run of the workflow was still going;
- `skipped_off`: the workflow's schedule was switched off;
- `missed`: nobody looked in time, and a newer slot had come due since.

How far it has looked is kept too, for each workflow (`schedules`), so that a new process knows which slots the last
one never saw. After such a gap only the newest slot gets a run, however old it is. The ones before it are recorded in
one row, from the first to the last, as a schedule that is due every minute can miss tens of thousands of them. A
workflow that it sees for the first time starts with its next slot.

An admin can switch one workflow's schedule off and on again (`switch`). While it is off, how far it has looked stays
where it was. So once it is on, the newest slot that was skipped is still to be had, and gets its run late, unless a
newer one has come due.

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

COUNT_UP_TO = 1000
"""Missed slots of one gap are counted up to here. Beyond it their row has no count, only the first and the last."""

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
            if run := _look(workflow, now):
                started.append(run)
        except Exception:
            log.exception("The scheduler could not start what is due of %s", workflow.name)
    return started


def _look(workflow: Workflow, now: datetime) -> dict[str, Any] | None:
    name, schedule = workflow.name, workflow.schedule
    assert schedule
    looked_until = db.schedule_checked_until(name)
    if looked_until is None:  # it is new here, and starts with its next slot
        db.keep_schedule_checked_until(name, _ms(now))
        return None
    on = switched_on(name)
    seen = next(iter(db.list_schedule_slots(name, until=_ms(now), limit=1)), None)
    after = _moment(max(looked_until, seen["slot"]) if seen else looked_until)
    slot, run = schedule.newest_due(after, now), None
    with db.together():  # so that no slot has a run and no record of it, or is looked at twice
        if slot:
            _keep_older(workflow, after, slot, "missed" if on else "skipped_off")
            if on:
                run = _record_run(workflow, slot, late=(now - slot).total_seconds() > LATE_AFTER_S)
            else:
                db.keep_schedule_slot(name, _ms(slot), "skipped_off")
        elif on and seen and seen["outcome"] == "skipped_off" and looked_until < seen["slot"] <= _ms(now):
            run = _record_run(workflow, _moment(seen["slot"]), late=True)
        if on:
            db.keep_schedule_checked_until(name, _ms(now))
    if run:
        workflows.carry_out(run)
    return run


def _keep_older(workflow: Workflow, after: datetime, newest: datetime, outcome: str) -> None:
    """Records the slots between the two, which get no run."""
    schedule = workflow.schedule
    assert schedule
    last = schedule.newest_due(after, newest - timedelta(seconds=1))
    if not last:
        return
    first, counted = schedule.next_after(after), len(schedule.due(after, last, COUNT_UP_TO + 1))
    count = counted if counted <= COUNT_UP_TO else None
    db.keep_schedule_slot(workflow.name, _ms(last), outcome, first=_ms(first), count=count)
    many = count or f"more than {COUNT_UP_TO}"
    log.warning("Slots of %s before %s that get no run (%s): %s", workflow.name, _text(newest), outcome, many)


def _record_run(workflow: Workflow, slot: datetime, late: bool) -> dict[str, Any] | None:
    """The slot's new run, still to be carried out, unless the workflow's last one is still going. Either way the slot
    is recorded."""
    schedule = workflow.schedule
    assert schedule
    if db.scheduled_run_under_way(workflow.name):
        db.keep_schedule_slot(workflow.name, _ms(slot), "skipped_overlap")
        log.warning("%s gets no run for %s: its last scheduled run is still going", workflow.name, _text(slot))
        return None
    run, new = workflows.record(
        workflow.name,
        schedule.parameters,
        StartedBy("schedule", workflow.name),
        "schedule",
        idempotency_key=f"{workflow.name}@{slot:%Y-%m-%dT%H:%M:%SZ}",
        scheduled_for=_ms(slot),
        late=late,
    )
    db.keep_schedule_slot(workflow.name, _ms(slot), "started_late" if late else "started", run["id"])
    if late:
        log.warning("Run %s of %s is for %s and starts late", run["id"], workflow.name, _text(slot))
    return run if new else None


def switched_on(workflow: str) -> bool:
    """Whether the workflow's schedule is on, which it is until an admin switches it off."""
    changes = db.list_schedule_switches(workflow, limit=1)
    return changes[0]["on"] if changes else True


def switch(workflow: str, on: bool, by: str) -> None:
    """Switches one workflow's schedule off or on, from the next look. A run that is under way goes on."""
    if switched_on(workflow) != on:
        db.insert_schedule_switch(workflow, on, by)
        log.info("The schedule of %s was switched %s", workflow, "on" if on else "off")


def next_due(workflow: Workflow, now: datetime) -> int | None:
    """When the scheduler next starts a run of it, in milliseconds since 1970: None for a workflow without a schedule,
    for one whose schedule is switched off, and for every workflow while the scheduler is off."""
    if not workflow.schedule or not settings.scheduler_on() or not switched_on(workflow.name):
        return None
    return _ms(workflow.schedule.next_after(now))


def _ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _moment(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, UTC)


def _text(slot: datetime) -> str:
    return f"{slot:%Y-%m-%d %H:%M} UTC"
