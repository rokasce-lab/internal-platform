"""Workflows that run by themselves: when a schedule is due, the one run that each slot gets, what it runs as, what
happens to the slots that the server missed, and switching the scheduler off. The tests say what time it is.

The scheduled workflow is the one of fixtures/use_cases/morning_report: every day at 06:00 in Vilnius, which is 04:00
UTC in winter and 03:00 UTC in summer."""

import asyncio
import logging
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import USE_CASES, sign_in
from standins import ERRAND, ERRAND_KEY, ERRAND_SERVICE, World
from test_runs import _until, over, restart
from test_workflow_identity import AS_SERVICE, an_old_database, register, who

from agent_chat.core import db
from agent_chat.entrypoints import run_api
from agent_chat.run import inventory, runs, scheduler, workflows
from agent_chat.run.schedule import Schedule
from agent_chat.run.workflows import ServiceIdentity, StartedBy, Workflow

REPORT = "morning-report"
BY_ITS_SCHEDULE = (("schedule", REPORT, None), ("service", REPORT, None))  # who started a run of it, and what it ran as


def at(moment: str) -> datetime:
    """A moment in UTC, such as 2025-03-03 04:00."""
    return datetime.fromisoformat(moment).replace(tzinfo=UTC)


def ms(moment: str) -> int:
    return int(at(moment).timestamp() * 1000)


def look(*moments: str) -> list[dict[str, Any]]:
    """The scheduler looks at each of these moments. Returns the runs that it started, once they are over."""

    async def scenario() -> list[dict[str, Any]]:
        started = [run for moment in moments for run in scheduler.tick(at(moment))]
        return [await _until(lambda run=run: over(run["id"])) for run in started]

    return asyncio.run(scenario())


def slots() -> list[int]:
    """What the scheduled runs so far were for, oldest first."""
    return sorted(run["scheduledFor"] for run in db.list_runs(trigger="schedule"))


def on(monkeypatch: pytest.MonkeyPatch, cron: str, timezone: str = "UTC") -> None:
    """The morning report with another schedule, for this test."""
    report = workflows._registered[REPORT]
    register(monkeypatch, replace(report, schedule=Schedule(cron, timezone, {"edition": "other"})))


@pytest.fixture
def minutely(world: World, monkeypatch: pytest.MonkeyPatch) -> Workflow:
    """The errand, whose steps do what a test wants, due every minute; the only workflow with a schedule."""
    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    errand = replace(ERRAND, service_identity=ERRAND_SERVICE, schedule=Schedule("* * * * *"))
    monkeypatch.setattr(workflows, "_registered", {"errand": errand})
    return errand


# A due slot


def test_a_due_slot_starts_one_run_as_the_workflows_service_identity(world: World) -> None:
    assert look("2025-03-03 03:59:40") == []  # the first look: the schedule starts with its next slot
    [run] = look("2025-03-03 04:00:10")
    assert (run["status"], run["kind"], run["name"], run["trigger"]) == ("succeeded", "workflow", REPORT, "schedule")
    assert who(run) == BY_ITS_SCHEDULE
    assert run["parameters"] == {"edition": "morning"}
    assert (run["scheduledFor"], run["late"]) == (ms("2025-03-03 04:00"), False)
    assert run["steps"][0]["output"] == "The morning report, written as morning-report"

    assert look("2025-03-03 04:00:40", "2025-03-03 12:00", "2025-03-04 03:59:59") == []
    [next_day] = look("2025-03-04 04:00:00")
    assert (next_day["scheduledFor"], next_day["id"] != run["id"]) == (ms("2025-03-04 04:00"), True)
    assert len(db.list_runs()) == 2


def test_a_scheduled_run_has_the_key_of_its_service_identity(minutely: Workflow, world: World) -> None:
    [run] = look("2025-03-03 04:00:30", "2025-03-03 04:01:00")
    assert who(run) == (("schedule", "errand", None), ("service", "errand-runner", None))
    assert {context.runs_as for context in world.errand_steps} == {AS_SERVICE}  # with where its gateway key is


def test_only_a_workflows_own_schedule_starts_it(minutely: Workflow) -> None:
    async def start(starter: StartedBy, name: str = "errand") -> None:
        workflows.start(name, {}, starter, "schedule")

    for stranger in (StartedBy("schedule", REPORT), StartedBy("schedule", "nobody")):
        with pytest.raises(workflows.UnknownWorkflow):
            asyncio.run(start(stranger))
    assert not replace(minutely, schedule=None).open_to(StartedBy("schedule", "errand"))
    assert db.list_runs() == []


# One run per slot


def test_looking_again_starts_nothing_twice(world: World) -> None:
    [run] = look("2025-03-03 03:00", "2025-03-03 04:00:10")
    assert look("2025-03-03 04:00:10", "2025-03-03 04:00:40") == []
    assert look("2025-03-03 03:59:50", "2025-03-03 04:00:20") == []  # the clock was set back, to before the slot
    assert [found["id"] for found in db.list_runs()] == [run["id"]]


def test_a_restart_starts_nothing_twice(world: World) -> None:
    [run] = look("2025-03-03 03:00", "2025-03-03 04:00:10")
    db._open.cache_clear()  # a new process
    assert look("2025-03-03 04:00:20", "2025-03-03 04:05") == []
    assert [found["id"] for found in db.list_runs()] == [run["id"]]


def test_a_slot_that_is_looked_at_again_gives_the_run_that_is_there(world: World) -> None:
    """The last process started the run and stopped before it wrote down that it had looked."""
    [run] = look("2025-03-03 03:00", "2025-03-03 04:00:10")
    db.keep_schedule_checked_until(REPORT, ms("2025-03-03 03:00"))
    db._open.cache_clear()
    assert look("2025-03-03 04:00:30") == []
    assert [found["id"] for found in db.list_runs()] == [run["id"]]
    assert db.schedule_checked_until(REPORT) == ms("2025-03-03 04:00:30")


def test_a_slot_gets_its_run_while_the_last_run_is_still_going(minutely: Workflow, world: World) -> None:
    async def scenario() -> list[dict[str, Any]]:
        done = asyncio.Event()
        world.errand["fetch"] = lambda _: done.wait()
        scheduler.tick(at("2025-03-03 04:00:30"))
        [first] = scheduler.tick(at("2025-03-03 04:01:00"))
        [second] = scheduler.tick(at("2025-03-03 04:02:00"))
        assert [db.get_run(run["id"])["status"] for run in (first, second)] == ["running", "running"]
        done.set()
        return [await _until(lambda run=run: over(run["id"])) for run in (first, second)]

    first, second = asyncio.run(scenario())
    assert (first["status"], second["status"]) == ("succeeded", "succeeded")
    assert slots() == [ms("2025-03-03 04:01"), ms("2025-03-03 04:02")]


def test_a_workflow_that_cannot_be_started_is_tried_again_and_stops_no_other(
    minutely: Workflow, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    register(monkeypatch, replace(minutely, name="second-errand", service_identity=None, schedule=None))
    other = replace(workflows._registered["second-errand"], service_identity=ServiceIdentity("second", "SECOND_KEY"))
    register(monkeypatch, replace(other, schedule=Schedule("* * * * *")))
    usual, broken = workflows.start, ["errand"]

    def start(name: str, *given: Any, **more: Any) -> Any:
        if name in broken:
            raise OSError("the disk is full")
        return usual(name, *given, **more)

    monkeypatch.setattr(workflows, "start", start)
    look("2025-03-03 04:00:30")
    with caplog.at_level(logging.ERROR, "uvicorn.error"):
        assert [run["name"] for run in look("2025-03-03 04:01:10")] == ["second-errand"]
    assert "could not start what is due of errand" in caplog.text
    broken.clear()
    assert [(run["name"], run["scheduledFor"]) for run in look("2025-03-03 04:01:40")] == [
        ("errand", ms("2025-03-03 04:01"))
    ]
    assert look("2025-03-03 04:01:50") == []


# Missed slots


def test_after_downtime_only_the_newest_missed_slot_runs_and_is_late(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    on(monkeypatch, "0 * * * *")
    look("2025-03-03 00:30")
    with caplog.at_level(logging.WARNING, "uvicorn.error"):
        [run] = look("2025-03-03 05:20")  # the server was away for 01:00 to 05:00
    assert (run["scheduledFor"], run["late"], run["status"]) == (ms("2025-03-03 05:00"), True, "succeeded")
    assert run["createdAt"] > run["scheduledFor"]
    assert f"Run {run['id']} of {REPORT} is for 2025-03-03 05:00 UTC and starts late" in caplog.text
    assert f"Slots of {REPORT} before 2025-03-03 05:00 UTC that were missed and get no run: 4" in caplog.text
    assert look("2025-03-03 05:20:30", "2025-03-03 05:59:59") == []
    assert slots() == [ms("2025-03-03 05:00")]  # no run for the four before it, then or later

    [on_time] = look("2025-03-03 06:00:20")
    assert (on_time["scheduledFor"], on_time["late"]) == (ms("2025-03-03 06:00"), False)


@pytest.mark.parametrize(
    ("back", "runs_for"),
    [
        ("2025-03-04 05:59", ["2025-03-03 06:00"]),  # a day late, less a minute
        ("2025-03-04 06:00:01", []),  # more than a day late: too old
        ("2025-03-09 12:00", []),
        ("2025-03-10 12:00", ["2025-03-10 06:00"]),  # only the newest of two missed Mondays, the one of that day
    ],
)
def test_a_missed_slot_older_than_a_day_gets_no_run(
    world: World, monkeypatch: pytest.MonkeyPatch, back: str, runs_for: list[str]
) -> None:
    assert scheduler.CATCH_UP_S == 24 * 60 * 60
    on(monkeypatch, "0 6 * * 1")  # Mondays, and 3 March 2025 is one
    look("2025-03-03 05:59")
    assert [(run["scheduledFor"], run["late"]) for run in look(back)] == [(ms(slot), True) for slot in runs_for]
    assert look("2025-03-11 12:00") == []


@pytest.mark.parametrize(("after_s", "late"), [(45, False), (60, False), (61, True), (300, True)])
def test_a_run_is_late_when_it_starts_more_than_two_ticks_after_its_slot(
    world: World, after_s: int, late: bool
) -> None:
    assert scheduler.LATE_AFTER_S == 2 * scheduler.TICK_S == 60
    look("2025-03-03 03:59:40")
    [run] = look(f"{at('2025-03-03 04:00') + timedelta(seconds=after_s):%Y-%m-%d %H:%M:%S}")
    assert (run["scheduledFor"], run["late"]) == (ms("2025-03-03 04:00"), late)


def test_a_schedule_that_is_new_starts_with_its_next_slot(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    assert look("2025-03-03 04:30", "2025-03-03 23:00") == []  # first seen half an hour after the day's slot
    assert slots() == []

    # Without a schedule for a while, it is new again when it gets one: nothing is caught up on.
    report = workflows._registered[REPORT]
    register(monkeypatch, replace(report, schedule=None))
    assert look("2025-03-04 03:00") == []
    assert db.schedule_checked_until(REPORT) is None
    register(monkeypatch, report)
    assert look("2025-03-04 05:00") == []
    assert [run["scheduledFor"] for run in look("2025-03-05 04:00:05")] == [ms("2025-03-05 04:00")]


# Timezones


def test_a_schedule_keeps_its_local_time_when_the_clocks_change(world: World) -> None:
    """06:00 in Vilnius is 04:00 UTC until the clocks go forward on 30 March 2025, and 03:00 UTC after."""
    look("2025-03-28 12:00")
    moments = [f"2025-03-{day} {hour}:00:05" for day in (29, 30, 31) for hour in ("03", "04")]
    assert [run["scheduledFor"] for run in look(*moments)] == [
        ms("2025-03-29 04:00"),
        ms("2025-03-30 03:00"),
        ms("2025-03-31 03:00"),
    ]
    # And back again on 26 October. The server was away all summer: only that day's slot is caught up on.
    [caught_up] = look("2025-10-24 12:00")
    assert (caught_up["scheduledFor"], caught_up["late"]) == (ms("2025-10-24 03:00"), True)
    moments = [f"2025-10-{day} {hour}:00:05" for day in (25, 26, 27) for hour in ("03", "04")]
    assert [run["scheduledFor"] for run in look(*moments)] == [
        ms("2025-10-25 03:00"),
        ms("2025-10-26 04:00"),
        ms("2025-10-27 04:00"),
    ]
    assert [run["id"] for run in db.list_runs() if run["late"]] == [caught_up["id"]]
    assert len(db.list_runs()) == 7


@pytest.mark.parametrize(
    ("cron", "night", "due"),
    [
        # 30 March 2025: 03:00 to 04:00 doesn't exist in Vilnius. A fixed time in it is due right after.
        ("30 3 * * *", "2025-03-30", ["01:00"]),
        ("*/30 * * * *", "2025-03-30", ["00:00", "00:30", "01:00", "01:30", "02:00"]),
        # 26 October 2025: 03:00 to 04:00 comes twice. A fixed time in it is due the first time only.
        ("30 3 * * *", "2025-10-26", ["00:30"]),
        ("*/30 * * * *", "2025-10-26", ["00:00", "00:30", "01:00", "01:30", "02:00"]),
        ("0 6 * * *", "2025-10-26", []),
    ],
)
def test_the_slots_of_a_night_when_the_clocks_change(cron: str, night: str, due: list[str]) -> None:
    schedule = Schedule(cron, "Europe/Vilnius")
    slots = schedule.due(at(f"{night} 00:00") - timedelta(seconds=1), at(f"{night} 02:00"))
    assert slots == [at(f"{night} {time}") for time in due]
    assert all(slot.tzinfo is UTC for slot in slots)


def test_a_schedule_is_in_utc_unless_it_names_a_timezone() -> None:
    schedule = Schedule("0 6 * * 1")
    assert (schedule.timezone, schedule.parameters) == ("UTC", {})
    assert schedule.next_after(at("2025-03-03 06:00")) == at("2025-03-10 06:00")  # after, not at
    assert schedule.due(at("2025-03-03 05:59:59"), at("2025-03-03 06:00")) == [at("2025-03-03 06:00")]
    assert schedule.due(at("2025-03-03 06:00"), at("2025-03-10 05:59:59")) == []


# What a schedule needs


def test_a_workflow_with_a_schedule_needs_a_service_identity() -> None:
    with pytest.raises(ValueError, match="Workflow errand has a schedule and no service identity"):
        replace(ERRAND, schedule=Schedule("0 6 * * 1"))


def test_a_use_case_with_a_schedule_and_no_service_identity_stops_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from agent_chat import main  # not above: it reads UI_DIR, which conftest.py sets first

    (tmp_path / "unattended_cases" / "nobodys").mkdir(parents=True)
    (tmp_path / "unattended_cases" / "nobodys" / "__init__.py").write_text(
        "from agent_chat.run import Schedule, Step, Workflow, register\n"
        "async def step(context): return None\n"
        'register(Workflow("nobodys", "1", (Step("step", step),), schedule=Schedule("0 6 * * 1")))\n'
    )
    monkeypatch.setenv("USE_CASES_DIR", str(tmp_path / "unattended_cases"))
    monkeypatch.setattr(sys, "path", list(sys.path))

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(ValueError, match="Workflow nobodys has a schedule and no service identity"):
        asyncio.run(start())
    assert "nobodys" not in workflows._registered


@pytest.mark.parametrize(
    ("given", "problem"),
    [
        (("0 6 * *",), "needs cron's five fields"),
        (("0 0 6 * * 1",), "needs cron's five fields"),  # with seconds
        (("@daily",), "needs cron's five fields"),
        (("61 6 * * 1",), "is no cron expression: Bad minute"),
        (("0 6 31 2 *",), "is no cron expression: Bad day-of-month"),
        (("0 6 * * 1", "Europe/Atlantis"), "names no timezone that is known here: 'Europe/Atlantis'"),
        (("0 6 * * 1", ""), "names no timezone that is known here: ''"),
        (("0 6 * * 1", "../../etc/passwd"), "names no timezone that is known here"),
    ],
)
def test_what_is_no_schedule(given: tuple[str, ...], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        Schedule(*given)


def test_a_schedules_parameters_must_be_what_a_run_can_store() -> None:
    schedule = Schedule("0 6 * * 1", parameters={"since": datetime(2025, 3, 3)})
    with pytest.raises(ValueError, match="Workflow errand: Its schedule's parameters can't be stored as JSON"):
        replace(ERRAND, service_identity=ERRAND_SERVICE, schedule=schedule)


# Switching it off, and the server's start and stop


def looking() -> list[asyncio.Task[None]]:
    """The scheduler's loop, if it is going."""
    return [task for task in runs._background if getattr(task.get_coro(), "__name__", "") == "_keep_looking"]


def test_the_scheduler_looks_every_tick_until_the_server_stops(world: World) -> None:
    moments = iter(at(moment) for moment in ("2025-03-03 03:59:50", "2025-03-03 04:00:20", "2025-03-03 04:00:50"))
    paused: list[float] = []

    async def pause(seconds: float) -> None:
        paused.append(seconds)
        if len(paused) == 3:
            await asyncio.Event().wait()  # no fourth look

    async def scenario() -> None:
        scheduler.start(lambda: next(moments), pause)
        await _until(lambda: len(paused) == 3)
        [task] = looking()
        await _until(lambda: all(over(run["id"]) for run in db.list_runs()))
        await runs.close()
        assert task.cancelled()

    asyncio.run(scenario())
    assert paused == [scheduler.TICK_S] * 3 == [30.0] * 3
    assert slots() == [ms("2025-03-03 04:00")]


@pytest.mark.parametrize("setting", ["", "on"])
def test_the_server_starts_and_stops_the_scheduler(world: World, monkeypatch: pytest.MonkeyPatch, setting: str) -> None:
    from agent_chat import main

    monkeypatch.setenv("USE_CASES_DIR", str(USE_CASES))
    monkeypatch.setenv("SCHEDULER", setting)

    async def scenario() -> asyncio.Task[None]:
        async with main.lifespan(main.app):
            [task] = looking()
            assert db.schedule_checked_until(REPORT) is not None  # it has looked once, at the time that it really is
            return task

    assert asyncio.run(scenario()).cancelled()
    assert db.list_runs() == []


def test_a_server_with_the_scheduler_off_starts_no_scheduled_run(
    world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from agent_chat import main

    monkeypatch.setenv("USE_CASES_DIR", str(USE_CASES))
    monkeypatch.setenv("SCHEDULER", "off")
    db.keep_schedule_checked_until(REPORT, db.now() - 60 * 60 * 1000 * 23)  # a slot was missed in the last 23 hours

    async def scenario() -> None:
        async with main.lifespan(main.app):
            assert looking() == []
            await asyncio.sleep(0.05)

    with caplog.at_level(logging.INFO, "uvicorn.error"):
        asyncio.run(scenario())
    assert "The scheduler is off (SCHEDULER)" in caplog.text
    assert db.list_runs() == []
    assert [workflow["schedule"]["nextDue"] for workflow in inventory.workflows(True) if workflow["schedule"]] == [None]


def test_a_setting_that_is_neither_on_nor_off_stops_the_server(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_chat import main

    monkeypatch.setenv("USE_CASES_DIR", str(USE_CASES))
    monkeypatch.setenv("SCHEDULER", "false")

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(RuntimeError, match='SCHEDULER must be "on" or "off"'):
        asyncio.run(start())


# After a restart


def cut_short(world: World) -> str:
    """The server goes away during the second step of a run that the errand's schedule started. Returns its id."""
    world.errand["send"] = lambda _: asyncio.sleep(60)

    async def scenario() -> str:
        scheduler.tick(at("2025-03-03 04:00:30"))
        [run] = scheduler.tick(at("2025-03-03 04:01:00"))
        await _until(lambda: any(step["name"] == "send" for step in db.get_run(run["id"])["steps"]))
        return run["id"]

    id = asyncio.run(scenario())
    del world.errand["send"]
    assert db.get_run(id)["status"] == "running"
    return id


@pytest.mark.parametrize("setting", ["on", "off"])
def test_a_scheduled_run_goes_on_after_a_restart(
    minutely: Workflow, world: World, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    """Also where the scheduler is off: that stops new scheduled runs, not the ones under way."""
    id = cut_short(world)
    monkeypatch.setenv("SCHEDULER", setting)
    run = restart(id, run_api.may_still_run)
    assert (run["status"], run["error"]) == ("succeeded", None)
    assert who(run) == (("schedule", "errand", None), ("service", "errand-runner", None))
    assert (run["scheduledFor"], run["late"]) == (ms("2025-03-03 04:01"), False)
    assert world.errand_steps[-1].runs_as == AS_SERVICE


def test_a_scheduled_run_does_not_go_on_once_its_workflow_has_no_schedule(
    minutely: Workflow, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    id = cut_short(world)
    register(monkeypatch, replace(minutely, schedule=None))
    run = restart(id, run_api.may_still_run)
    assert (run["status"], run["error"]) == (
        "failed",
        "the server restarted, and the workflow no longer has a schedule",
    )


def test_a_database_from_before_schedules_gets_them(world: World, tmp_path: Path) -> None:
    an_old_database(tmp_path).close()
    [run] = look("2025-03-03 03:59", "2025-03-03 04:00:10")
    assert (run["status"], run["scheduledFor"], run["late"]) == ("succeeded", ms("2025-03-03 04:00"), False)
    earlier = [found for found in db.list_runs() if found["id"] != run["id"]]
    assert len(earlier) == 3
    assert {(found["scheduledFor"], found["late"]) for found in earlier} == {(None, False)}


# Reading


def test_the_inventory_shows_a_workflows_schedule_and_when_it_is_next_due(
    visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = sign_in(visitor, "root@example.com").get("/api/workflows")
    listed = {workflow["name"]: workflow for workflow in answer.json()}
    report = listed[REPORT]
    next_due = report["schedule"].pop("nextDue")
    assert report == {
        "name": REPORT,
        "version": "1",
        "steps": ["write"],
        "serviceIdentity": {"name": REPORT, "variable": "MORNING_REPORT_GATEWAY_KEY"},
        "schedule": {"cron": "0 6 * * *", "timezone": "Europe/Vilnius", "parameters": {"edition": "morning"}},
        "mayStart": {"admins": True, "peopleCount": 0, "apiKeys": [], "people": []},
    }
    assert db.now() < next_due <= db.now() + 24 * 60 * 60 * 1000
    assert (listed["greeting"]["schedule"], listed["errand"]["schedule"]) == (None, None)
    assert "mcpk_" not in answer.text

    def due(now: str) -> int | None:
        return {workflow["name"]: workflow for workflow in inventory.workflows(True, at(now))}[REPORT]["schedule"][
            "nextDue"
        ]

    assert due("2025-03-03 03:59:59") == ms("2025-03-03 04:00")
    assert due("2025-03-03 04:00:00") == ms("2025-03-04 04:00")
    assert due("2025-03-29 12:00") == ms("2025-03-30 03:00")  # in summer time
    monkeypatch.setenv("SCHEDULER", "off")
    assert due("2025-03-03 03:59:59") is None


def test_the_runs_can_be_listed_by_trigger(
    visitor: httpx.Client, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEYS", f"evals:key-1,{REPORT}:key-9")
    [scheduled] = look("2025-03-03 03:59", "2025-03-03 04:00:10")
    root = sign_in(visitor, "root@example.com")
    by_hand = root.post(f"/api/workflows/{REPORT}/runs", json={"parameters": {"edition": "extra"}})
    assert by_hand.status_code == 202

    def listed(query: str) -> list[str]:
        answer = root.get(f"/api/runs{query}")
        assert answer.status_code == 200
        return [run["id"] for run in answer.json()["runs"]]

    assert listed("?trigger=schedule") == [scheduled["id"]]
    assert listed("?trigger=manual") == [by_hand.json()["runId"]]
    assert listed("?trigger=schedule&status=failed") == listed("?trigger=api") == listed("?trigger=chat") == []
    assert set(listed("")) == set(listed("?kind=workflow")) == {scheduled["id"], by_hand.json()["runId"]}
    assert root.get("/api/runs?trigger=cron").status_code == 422

    read = root.get(f"/api/runs/{scheduled['id']}").json()
    assert (read["trigger"], read["scheduledFor"], read["late"]) == ("schedule", ms("2025-03-03 04:00"), False)
    started_by_hand = root.get(f"/api/runs/{by_hand.json()['runId']}").json()
    assert (started_by_hand["trigger"], started_by_hand["scheduledFor"], started_by_hand["late"]) == (
        "manual",
        None,
        False,
    )
    assert who(started_by_hand)[1] == ("service", REPORT, None)

    # Nobody but an admin reads a run that the schedule started: not a program whose key has the workflow's name.
    named_alike = {"authorization": "Bearer key-9"}
    assert visitor.get(f"/api/runs/{scheduled['id']}", headers=named_alike).status_code == 404
    assert visitor.post(f"/api/workflows/{REPORT}/runs", json={}, headers=named_alike).status_code == 404
    ana = sign_in(visitor)
    assert ana.get(f"/api/runs/{scheduled['id']}").status_code == 404
    assert ana.get("/api/runs?trigger=schedule").json() == {"runs": []}
