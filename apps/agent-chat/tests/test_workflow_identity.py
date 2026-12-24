"""Who started a run and what it runs as: a workflow's service identity, the gateway key that goes with it, who may
start which workflow, and the stored runs of a version that knew only "runs as"."""

import asyncio
import logging
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import sign_in
from example_workflow import WORD_COUNT
from standins import ERRAND, ERRAND_KEY, ERRAND_SERVICE, World
from test_chat import KEY, ask, wait_for
from test_runs import ROOT, _until, attempts, carry_out, cut_short, over, restart

from agent_chat.core import db
from agent_chat.entrypoints import run_api
from agent_chat.identity import auth
from agent_chat.identity.credentials import NoDataAccess, _gateway_key
from agent_chat.run import manifests, use_cases, workflows
from agent_chat.run.workflows import RunsAs, ServiceIdentity, StartedBy, Workflow

EVALS = StartedBy("api_key", "evals")
ANA = StartedBy("person", "ana@example.com", "id-of-ana@example.com")  # no admin
AS_SERVICE = RunsAs("service", ERRAND_SERVICE.name, key_env=ERRAND_SERVICE.key_env)
ERRANDS = "/api/workflows/errand/runs"


def register(monkeypatch: pytest.MonkeyPatch, *changed: Workflow) -> None:
    """These in place of the workflows of the same names, for this test."""
    monkeypatch.setattr(workflows, "_registered", workflows._registered | {new.name: new for new in changed})


@pytest.fixture
def unattended(world: World, monkeypatch: pytest.MonkeyPatch) -> Workflow:
    """The errand with a service identity of its own, which two programs and a person may start."""
    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    errand = replace(
        ERRAND,
        service_identity=ERRAND_SERVICE,
        allowed_api_keys=("evals", "other"),
        allowed_people=("ana@example.com",),
    )
    register(monkeypatch, errand)
    return errand


def who(run: dict[str, Any]) -> tuple[tuple[str, str, str | None], tuple[str, str, str | None]]:
    """Who started it, and what it runs as."""
    return (
        (run["startedByKind"], run["startedBy"], run["startedBySubject"]),
        (run["runsAsKind"], run["runsAs"], run["runsAsSubject"]),
    )


# Started by, and runs as


@pytest.mark.parametrize("starter", [ROOT, EVALS])
def test_a_workflow_without_a_service_identity_runs_as_its_starter(
    world: World, monkeypatch: pytest.MonkeyPatch, starter: StartedBy
) -> None:
    register(monkeypatch, replace(ERRAND, allowed_api_keys=("evals",)))
    run = carry_out(started_by=starter)
    same = (starter.kind, starter.name, starter.subject)
    assert (run["status"], who(run)) == ("succeeded", (same, same))
    assert world.errand_steps[0].runs_as == RunsAs(*same)


@pytest.mark.parametrize("starter", [ROOT, EVALS, ANA])
def test_a_workflow_with_a_service_identity_runs_as_it_whoever_starts_it(
    world: World, unattended: Workflow, starter: StartedBy
) -> None:
    run = carry_out(started_by=starter)
    started_by = (starter.kind, starter.name, starter.subject)
    assert (run["status"], who(run)) == ("succeeded", (started_by, ("service", "errand-runner", None)))
    assert {context.runs_as for context in world.errand_steps} == {AS_SERVICE}


def test_a_chat_turn_runs_as_whoever_asked(ana: httpx.Client, visitor: httpx.Client, world: World) -> None:
    ask(ana, "What was revenue?")
    person = ("person", "ana@example.com", "id-of-ana@example.com")
    assert who(db.get_run(db.list_turns("c1")[0]["id"])) == (person, person)
    id = visitor.post("/api/agent", json={"message": "Revenue?"}, headers=KEY).json()["runId"]
    assert who(db.get_run(id)) == (("api_key", "evals", None), ("api_key", "evals", None))


def test_a_program_starts_and_reads_a_run_that_runs_as_a_service_identity(
    visitor: httpx.Client, unattended: Workflow
) -> None:
    other = {"authorization": "Bearer key-2"}
    started = visitor.post(ERRANDS, json={}, headers=KEY)
    assert started.status_code == 202
    id = started.json()["runId"]
    wait_for(lambda: over(id))
    run = visitor.get(f"/api/runs/{id}", headers=KEY).json()  # the run it started, though it didn't run as its key
    assert (run["status"], run["trigger"], who(run)) == (
        "succeeded",
        "api",
        (("api_key", "evals", None), ("service", "errand-runner", None)),
    )
    assert run["steps"][-1]["output"] == "report done"
    assert visitor.get(f"/api/runs/{id}", headers=other).status_code == 404  # another starter of the same workflow
    assert sign_in(visitor).get(f"/api/runs/{id}").status_code == 404
    assert sign_in(visitor, "root@example.com").get(f"/api/runs/{id}").status_code == 200  # an admin reads every run


def test_each_starter_has_its_own_idempotency_keys(visitor: httpx.Client, unattended: Workflow) -> None:
    """Also when every run of the workflow runs as the same service identity."""

    def start(headers: dict[str, str], key: str = "monday") -> tuple[int, str]:
        answer = visitor.post(ERRANDS, json={"idempotencyKey": key}, headers=headers)
        wait_for(lambda: over(answer.json()["runId"]))
        return answer.status_code, answer.json()["runId"]

    _, first = start(KEY)
    status, others = start({"authorization": "Bearer key-2"})
    assert (status, others != first) == (202, True)
    assert start(KEY) == (200, first)
    assert start({"authorization": "Bearer key-2"}) == (200, others)
    sign_in(visitor)
    status, anas = start({})
    assert (status, len({first, others, anas})) == (202, 3)
    assert start({}) == (200, anas)
    assert start(KEY, '["api_key", "other", "monday"]')[0] == 202  # a key that looks like another starter's stored one
    assert {(run["startedBy"], run["runsAs"]) for run in db.list_runs()} == {
        ("evals", "errand-runner"),
        ("other", "errand-runner"),
        ("ana@example.com", "errand-runner"),
    }


@pytest.mark.parametrize("gains", [True, False])
def test_an_idempotency_key_holds_when_the_workflow_gains_or_loses_a_service_identity(
    visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch, gains: bool
) -> None:
    """The same caller's retry gets the run it started, whatever the deploy in between changed."""
    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    attended = replace(ERRAND, allowed_api_keys=("evals",))
    unattended = replace(attended, service_identity=ERRAND_SERVICE)
    before, after = (attended, unattended) if gains else (unattended, attended)

    def start(key: str = "2026-12-24") -> tuple[int, str]:
        answer = visitor.post(ERRANDS, json={"idempotencyKey": key}, headers=KEY)
        wait_for(lambda: over(answer.json()["runId"]))
        return answer.status_code, answer.json()["runId"]

    register(monkeypatch, before)
    status, first = start()
    assert status == 202
    register(monkeypatch, after)
    assert start() == (200, first)
    assert start("2026-12-25")[0] == 202
    assert len(db.list_runs(kind="workflow")) == 2


# The gateway key


def test_the_gateway_key_is_chosen_by_what_a_run_runs_as(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    finance = manifests.agents()[0]
    assert _gateway_key(AS_SERVICE) == ERRAND_KEY
    assert _gateway_key(AS_SERVICE, finance) == ERRAND_KEY  # never an agent's instead
    assert _gateway_key(RunsAs("api_key", "evals")) == "mcpk_evals"  # a program's own, as in its turns
    assert _gateway_key(auth.ApiCaller("evals"), finance) == "mcpk_evals"
    assert _gateway_key(auth.User("ana@example.com", False, "id"), finance) == "mcpk_finance"  # a chat turn

    for nobody in (RunsAs("api_key", "other"), RunsAs("person", ROOT.name, ROOT.subject)):
        for agent in (None, finance):
            with pytest.raises(NoDataAccess) as refused:
                _gateway_key(nobody, agent)
            assert "mcpk_" not in str(refused.value)
    with pytest.raises(NoDataAccess, match="needs a service identity"):
        _gateway_key(RunsAs("person", ROOT.name, ROOT.subject))


@pytest.mark.parametrize(
    ("runs_as", "said"),
    [
        (AS_SERVICE, 'The service identity "errand-runner" has no gateway key configured (ERRAND_GATEWAY_KEY).'),
        # As a run's record alone has it: the workflow no longer says where the key is.
        (RunsAs("service", "errand-runner"), "has no gateway key configured (its workflow names no variable)."),
    ],
)
def test_a_service_identity_without_a_key_gets_no_other(
    world: World, monkeypatch: pytest.MonkeyPatch, runs_as: RunsAs, said: str
) -> None:
    monkeypatch.delenv(ERRAND_SERVICE.key_env, raising=False)
    for agent in (None, manifests.agents()[0]):
        with pytest.raises(NoDataAccess) as refused:
            _gateway_key(runs_as, agent)
        assert said in str(refused.value)


def test_a_step_gets_the_key_of_its_runs_service_identity_and_nothing_records_it(
    world: World, unattended: Workflow, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The gateway is shown it for a step's tool call, for a run that an admin, a program or a listed person started."""
    world.errand["fetch"] = lambda context: context.call_tool("crm_lookup", {"customer": "acme"})
    with caplog.at_level(logging.DEBUG):
        finished = [carry_out(started_by=starter) for starter in (ROOT, EVALS, ANA)]
        calls = [asked for asked in world.gateway_requests if asked["body"].get("method") == "tools/call"]
        shown = {asked["headers"]["authorization"] for asked in world.gateway_requests}
        world.gateway_requests.clear()
        monkeypatch.delenv(ERRAND_SERVICE.key_env)
        without = carry_out()
    assert [run["status"] for run in finished] == ["succeeded"] * 3
    assert len(calls) == 3
    assert shown == {f"Bearer {ERRAND_KEY}"}  # not the program's that started one of them, nor an agent's
    assert world.gateway_requests == []
    assert without["error"] == (
        'fetch: GiveUp: The service identity "errand-runner" has no gateway key configured (ERRAND_GATEWAY_KEY).'
    )
    recorded = [db.get_run(run["id"], spans=True) for run in (*finished, without)]
    assert ERRAND_KEY not in f"{recorded} {world.errand_steps} {caplog.text} {db._run('SELECT * FROM runs')}"


# What is wrong with a service identity stops the server


def test_a_service_identity_names_a_variable_never_a_key() -> None:
    for name, variable in (
        ("errand-runner", "mcpk_A-Key-Pasted-Here"),
        ("mcpk_A-Key-Pasted-Here", "ERRAND_GATEWAY_KEY"),
        ("Errand Runner", "ERRAND_GATEWAY_KEY"),
        ("errand-runner", ""),
        ("", "ERRAND_GATEWAY_KEY"),
    ):
        with pytest.raises(ValueError, match="needs a name like") as refused:
            ServiceIdentity(name, variable)
        assert "Pasted" not in str(refused.value)


def test_a_service_identity_must_have_its_key_and_be_its_workflows_alone(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(workflows, "_registered", dict(workflows._registered))
    monkeypatch.delenv(ERRAND_SERVICE.key_env, raising=False)

    def refused(name: str, service: ServiceIdentity) -> str:
        with pytest.raises(ValueError) as error:
            workflows.register(replace(ERRAND, name=name, service_identity=service))
        assert name not in workflows._registered and "mcpk_" not in str(error.value)
        return str(error.value)

    unset = refused("nightly", ERRAND_SERVICE)
    assert unset == (
        "The service identity errand-runner of the workflow nightly has no gateway key: the environment variable "
        "ERRAND_GATEWAY_KEY is not set."
    )
    monkeypatch.setenv(ERRAND_SERVICE.key_env, "  ")
    assert refused("nightly", ERRAND_SERVICE) == unset

    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    nightly = replace(ERRAND, name="nightly", service_identity=ERRAND_SERVICE)
    workflows.register(nightly)
    workflows.register(nightly)  # the same one again changes nothing
    assert workflows._registered["nightly"] is nightly

    monkeypatch.setenv("WEEKLY_KEY", "mcpk_weekly")
    said = refused("weekly", ServiceIdentity("weekly", ERRAND_SERVICE.key_env))
    assert said == (
        "The service identity weekly of the workflow weekly names ERRAND_GATEWAY_KEY, as another workflow does: no two "
        "share a gateway key."
    )
    assert "is another workflow's too" in refused("weekly", ServiceIdentity(ERRAND_SERVICE.name, "WEEKLY_KEY"))
    assert "which is an agent's" in refused("weekly", ServiceIdentity("weekly", "MCP_KEY_FINANCE"))
    workflows.register(replace(ERRAND, name="weekly", service_identity=ServiceIdentity("weekly", "WEEKLY_KEY")))
    assert [workflow.name for workflow in workflows.registered()] == sorted(workflows._registered)


USE_CASE = """
from agent_chat.run import ServiceIdentity, Step, StepContext, Workflow, register


async def tidy(context: StepContext) -> str:
    return "tidied"


register(Workflow("{name}", "1", (Step("tidy", tidy),), service_identity=ServiceIdentity("{name}", "{variable}")))
"""


@pytest.mark.parametrize(
    ("folder", "variables", "said"),
    [
        ("unset_cases", ("NIGHTLY_KEY", "WEEKLY_KEY"), "the environment variable WEEKLY_KEY is not set"),
        ("shared_cases", ("NIGHTLY_KEY", "NIGHTLY_KEY"), "names NIGHTLY_KEY, as another workflow does"),
    ],
)
def test_a_use_case_with_an_unusable_service_identity_stops_the_server(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder: str, variables: tuple[str, str], said: str
) -> None:
    from agent_chat import main  # not above: it reads UI_DIR, which conftest.py sets first

    for name, variable in zip(("nightly", "weekly"), variables, strict=True):
        (tmp_path / folder / name).mkdir(parents=True)
        (tmp_path / folder / name / "__init__.py").write_text(USE_CASE.format(name=name, variable=variable))
    monkeypatch.setenv("USE_CASES_DIR", str(tmp_path / folder))
    monkeypatch.setenv("NIGHTLY_KEY", "mcpk_nightly")
    monkeypatch.delenv("WEEKLY_KEY", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(workflows, "_registered", dict(workflows._registered))

    async def start() -> None:
        async with main.lifespan(main.app):
            raise AssertionError("it started")

    with pytest.raises(ValueError, match=said) as stopped:
        asyncio.run(start())
    assert "mcpk_" not in str(stopped.value)
    assert "nightly" in workflows._registered and "weekly" not in workflows._registered


def test_a_use_case_declares_its_service_identity(
    world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "good_cases" / "nightly").mkdir(parents=True)
    (tmp_path / "good_cases" / "nightly" / "__init__.py").write_text(
        USE_CASE.format(name="nightly", variable="NIGHTLY_KEY")
    )
    monkeypatch.setenv("USE_CASES_DIR", str(tmp_path / "good_cases"))
    monkeypatch.setenv("NIGHTLY_KEY", "mcpk_nightly")
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(workflows, "_registered", dict(workflows._registered))
    assert use_cases.load() == ["good_cases.nightly"]
    assert workflows._registered["nightly"].service_identity == ServiceIdentity("nightly", "NIGHTLY_KEY")


# Who may start which workflow


def test_a_workflow_names_the_people_who_may_start_it(visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch) -> None:
    start, text = "/api/workflows/word-count/runs", {"parameters": {"text": "to be or not"}}
    monkeypatch.setenv("API_KEYS", "evals:key-1,ana@example.com:key-3")
    register(monkeypatch, replace(WORD_COUNT, allowed_people=("Ana@Example.com",), allowed_api_keys=("evals",)))
    anas_key = {"authorization": "Bearer key-3", "sec-fetch-site": ""}
    assert visitor.post(start, json=text).status_code == 401
    assert visitor.post(start, json=text, headers=anas_key).status_code == 404  # a key is no person, whatever its name

    ana = sign_in(visitor)
    assert ana.post(ERRANDS, json={}).status_code == 404  # it names nobody: for admins only
    assert ana.post(start, json=text, headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert db.list_runs() == []
    answer = ana.post(start, json=text | {"idempotencyKey": "monday"})
    assert answer.status_code == 202
    id = answer.json()["runId"]
    wait_for(lambda: over(id))
    again = ana.post(start, json=text | {"idempotencyKey": "monday"})
    assert (again.status_code, again.json()["runId"]) == (200, id)

    person = ("person", "ana@example.com", "id-of-ana@example.com")
    run = ana.get(f"/api/runs/{id}").json()  # she reads what she started
    assert (run["status"], run["trigger"], who(run)) == ("succeeded", "manual", (person, person))
    assert [listed["id"] for listed in ana.get("/api/runs").json()["runs"]] == [id]
    assert ana.delete(f"/api/runs/{id}").status_code == 404  # she is no admin for it

    bo = sign_in(visitor, "bo@example.com")
    assert bo.post(start, json=text).status_code == bo.get(f"/api/runs/{id}").status_code == 404
    assert bo.get("/api/runs").json() == {"runs": []}
    root = sign_in(visitor, "root@example.com")
    assert root.post(start, json=text).status_code == root.post(ERRANDS, json={}).status_code == 202  # an admin, any
    for run in db.list_runs():
        wait_for(lambda id=run["id"]: over(id))


def test_a_person_sees_the_runs_they_started_not_what_runs_as_a_service(
    visitor: httpx.Client, unattended: Workflow
) -> None:
    ana = sign_in(visitor)
    mine = ana.post(ERRANDS, json={}).json()["runId"]
    theirs = visitor.post(ERRANDS, json={}, headers=KEY).json()["runId"]
    for id in (mine, theirs):
        wait_for(lambda id=id: over(id))
    assert [run["id"] for run in ana.get("/api/runs?kind=workflow").json()["runs"]] == [mine]
    assert ana.get(f"/api/runs/{mine}").json()["runsAs"] == "errand-runner"
    assert ana.get(f"/api/runs/{theirs}").status_code == 404


# After a restart


def test_a_resumed_run_runs_as_the_same_service_identity(world: World, unattended: Workflow) -> None:
    id = cut_short(world, "send", ANA)
    run = restart(id, run_api.may_still_run)
    assert (run["status"], who(run)) == (
        "succeeded",
        (("person", ANA.name, ANA.subject), ("service", "errand-runner", None)),
    )
    assert attempts(run)[1:3] == [("send", 1, "interrupted"), ("send", 2, "succeeded")]
    assert {context.runs_as for context in world.errand_steps} == {AS_SERVICE}


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("key", "the service identity errand-runner has no gateway key any more (ERRAND_GATEWAY_KEY)"),
        ("renamed", "the workflow no longer has the service identity errand-runner"),
        ("undeclared", "the workflow no longer has the service identity errand-runner"),
        ("unlisted", "ana@example.com may no longer run this workflow"),
        ("signed-out", "ana@example.com may no longer run this workflow"),
    ],
)
def test_a_run_that_cannot_go_on_as_it_started_fails(
    world: World, unattended: Workflow, monkeypatch: pytest.MonkeyPatch, change: str, reason: str
) -> None:
    id = cut_short(world, "send", ANA)
    monkeypatch.setenv("OTHER_KEY", "mcpk_other")
    match change:
        case "key":
            monkeypatch.delenv(ERRAND_SERVICE.key_env)
        case "renamed":
            register(monkeypatch, replace(unattended, service_identity=ServiceIdentity("errands", "OTHER_KEY")))
        case "undeclared":
            register(monkeypatch, replace(unattended, service_identity=None))
        case "unlisted":
            register(monkeypatch, replace(unattended, allowed_people=()))
        case "signed-out":
            monkeypatch.setenv("OIDC_ALLOWED_DOMAIN", "example.org")
    run = restart(id, run_api.may_still_run)
    assert (run["status"], run["error"]) == ("failed", f"the server restarted, and {reason}")
    assert attempts(run) == [("fetch", 1, "succeeded"), ("send", 1, "interrupted")]
    assert who(run)[1] == ("service", "errand-runner", None)  # the record still says what it ran as


def test_a_run_goes_on_as_its_record_says_when_its_workflow_gets_a_service_identity(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that started as its starter doesn't become the service identity's on the way."""
    id = cut_short(world, "send")
    monkeypatch.setenv(ERRAND_SERVICE.key_env, ERRAND_KEY)
    register(monkeypatch, replace(ERRAND, service_identity=ERRAND_SERVICE))
    world.errand_steps.clear()
    run = restart(id, run_api.may_still_run)
    root = ("person", ROOT.name, ROOT.subject)
    assert (run["status"], who(run)) == ("succeeded", (root, root))
    assert {context.runs_as for context in world.errand_steps} == {RunsAs(*root)}


# The inventory


def test_the_inventory_lists_the_workflows(
    visitor: httpx.Client, unattended: Workflow, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(monkeypatch, replace(WORD_COUNT, allowed_people=("Bo@example.com", "ana@example.com")))
    answer = sign_in(visitor, "root@example.com").get("/api/workflows")
    listed = {workflow["name"]: workflow for workflow in answer.json()}
    assert list(listed) == sorted(workflows._registered)
    assert listed["errand"] == {
        "name": "errand",
        "version": "1",
        "steps": ["fetch", "send", "report"],
        "serviceIdentity": {"name": "errand-runner", "variable": "ERRAND_GATEWAY_KEY"},
        "schedule": None,
        "mayStart": {"admins": True, "peopleCount": 1, "apiKeys": ["evals", "other"], "people": ["ana@example.com"]},
    }
    assert listed["greeting"] == {
        "name": "greeting",
        "version": "1",
        "steps": ["greet"],
        "serviceIdentity": None,
        "schedule": None,
        "mayStart": {"admins": True, "peopleCount": 0, "apiKeys": [], "people": []},
    }
    assert listed["word-count"]["mayStart"] == {
        "admins": True,
        "peopleCount": 2,
        "apiKeys": ["evals", "other"],
        "people": ["ana@example.com", "bo@example.com"],
    }
    for secret in ("mcpk_", "key-1", "key-2"):
        assert secret not in answer.text


def test_an_inventory_reader_sees_how_many_people_may_start_a_workflow_not_who(
    visitor: httpx.Client, unattended: Workflow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INVENTORY_READERS", "sam@example.com")
    answer = sign_in(visitor, "sam@example.com").get("/api/workflows")
    listed = {workflow["name"]: workflow for workflow in answer.json()}
    assert listed["errand"]["serviceIdentity"] == {"name": "errand-runner", "variable": "ERRAND_GATEWAY_KEY"}
    assert listed["errand"]["mayStart"] == {"admins": True, "peopleCount": 1, "apiKeys": ["evals", "other"]}
    assert "ana@example.com" not in answer.text


def test_who_reads_the_list_of_workflows(visitor: httpx.Client, monkeypatch: pytest.MonkeyPatch) -> None:
    assert visitor.get("/api/workflows").status_code == 401
    assert visitor.get("/api/workflows", headers=KEY).status_code == 401  # nor programs
    assert sign_in(visitor).get("/api/workflows").status_code == 404
    monkeypatch.setenv("INVENTORY_READERS", "ana@example.com")
    names = [workflow["name"] for workflow in visitor.get("/api/workflows").json()]
    assert names == sorted(workflows._registered) and {"errand", "greeting", "word-count"} <= set(names)


# The runs of a version that recorded only what a run ran as

OLD_RUNS = """
CREATE TABLE runs (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  name TEXT NOT NULL,
  version TEXT,
  trigger TEXT NOT NULL,
  runs_as_kind TEXT NOT NULL,
  runs_as TEXT NOT NULL,
  runs_as_subject TEXT,
  parameters TEXT NOT NULL DEFAULT '{}',
  idempotency_key TEXT,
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
CREATE INDEX runs_created ON runs(created_at);
CREATE INDEX runs_runs_as ON runs(runs_as, created_at);
"""
OLD_INSERT = """INSERT INTO runs (id, kind, name, version, trigger, runs_as_kind, runs_as, runs_as_subject, parameters,
  idempotency_key, turn_id, status, input_tokens, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
OLD_ROWS = [
    (
        "t1",
        "chat",
        "orchestrator",
        None,
        "chat",
        "person",
        "ana@example.com",
        "id-of-ana",
        "{}",
        None,
        "t1",
        "succeeded",
    ),
    ("r1", "workflow", "errand", "1", "api", "api_key", "evals", None, '{"n": 1}', "monday", None, "succeeded"),
    ("r2", "workflow", "errand", "1", "manual", "person", ROOT.name, ROOT.subject, '{"n": 2}', None, None, "running"),
]


def an_old_database(folder: Path) -> sqlite3.Connection:
    """As the version before `started_by` left it: a chat turn's run, a program's finished run with an idempotency
    key, and an admin's run that was cut short after its first step."""
    old = sqlite3.connect(folder / "agent-chat.sqlite", autocommit=True)
    old.executescript(db.SCHEMA + OLD_RUNS + db.RUNS_SCHEMA)  # the last for the steps: the table of runs is there
    old.execute("INSERT INTO conversations (id, owner, created_at, updated_at) VALUES ('c1', 'ana@example.com', 1, 1)")
    old.execute(
        "INSERT INTO turns (id, conversation_id, owner, source, question, status, started_at) "
        "VALUES ('t1', 'c1', 'ana@example.com', 'ui', 'Q', 'ok', 1)"
    )
    for number, row in enumerate(OLD_ROWS):
        old.execute(OLD_INSERT, (*row, 7, number))
    old.execute(
        "INSERT INTO steps (id, run_id, name, position, attempt, idempotency_key, status, output, started_at) "
        "VALUES ('s1', 'r2', 'fetch', 1, 1, 'r2:fetch', 'succeeded', ?, 1)",
        ('"fetched"',),
    )
    return old


def test_the_runs_of_an_earlier_version_are_kept_and_say_who_started_them(
    world: World, unattended: Workflow, tmp_path: Path
) -> None:
    an_old_database(tmp_path).close()
    before = sqlite3.connect(tmp_path / "agent-chat.sqlite").execute("SELECT * FROM runs ORDER BY id").fetchall()

    runs = {run["id"]: run for run in db.list_runs()}
    assert set(runs) == {"t1", "r1", "r2"}
    for id, *_, kind, name, subject, _, _, _, status in OLD_ROWS:
        assert who(runs[id]) == ((kind, name, subject), (kind, name, subject))  # it ran as whoever started it
        assert (runs[id]["status"], runs[id]["inputTokens"]) == (status, 7)
    assert db.get_run("r1")["parameters"] == {"n": 1}
    assert (runs["t1"]["turnId"], runs["t1"]["conversationId"]) == ("t1", "c1")
    # Every column that was there has what it had.
    now = db._open(str(tmp_path)).execute("SELECT * FROM runs ORDER BY id").fetchall()
    assert [tuple(row)[: len(before[0])] for row in now] == before
    assert [run["id"] for run in db.list_runs(person="ana@example.com")] == ["t1"]

    # The unfinished one goes on as the admin it ran as, though its workflow has a service identity by now.
    run = restart("r2", run_api.may_still_run)
    assert (run["status"], attempts(run)[0], len(run["steps"])) == ("succeeded", ("fetch", 1, "succeeded"), 3)
    assert {context.runs_as for context in world.errand_steps} == {RunsAs("person", ROOT.name, ROOT.subject)}

    async def start(starter: StartedBy, key: str) -> tuple[str, bool]:
        run, new = workflows.start("errand", {}, starter, "api", key)
        await _until(lambda: over(run["id"]))
        return run["id"], new

    async def scenario() -> None:
        # The table still has its old rule about keys: starters of the same service identity are kept apart. A key
        # from before gives its run though the workflow runs as a service identity by now.
        assert await start(EVALS, "monday") == ("r1", False)
        theirs, new = await start(StartedBy("api_key", "other"), "monday")
        assert (new, theirs != "r1") == (True, True)
        assert await start(StartedBy("api_key", "other"), "monday") == (theirs, False)

    asyncio.run(scenario())
    # A key from before still gives its run, to a workflow that runs as its starter.
    assert db.create_workflow_run("errand", "1", "api", ("api_key", "evals", None), "{}", "monday") == ("r1", False)


def test_a_database_is_brought_up_to_date_again_and_again(world: World, tmp_path: Path) -> None:
    old = an_old_database(tmp_path)
    for _ in range(2):
        db._open.cache_clear()
        assert len(db.list_runs()) == 3
    # The earlier version runs once more, after a rollback: it can still write, and its rows are filled in next time.
    old.execute(
        OLD_INSERT, ("r3", "workflow", "errand", "1", "api", "api_key", "evals", None, "{}", None, None, "failed", 0, 9)
    )
    old.close()
    db._open.cache_clear()
    assert who(db.get_run("r3")) == (("api_key", "evals", None), ("api_key", "evals", None))
    assert columns(tmp_path)[-3:] == ["started_by_kind", "started_by", "started_by_subject"]


def columns(folder: Path) -> list[str]:
    return [column["name"] for column in db._open(str(folder)).execute("PRAGMA table_info(runs)")]


def test_a_new_database_has_the_same_columns(world: World, tmp_path: Path) -> None:
    (tmp_path / "old").mkdir()
    an_old_database(tmp_path / "old").close()
    assert sorted(columns(tmp_path / "old")) == sorted(columns(tmp_path)) == sorted(set(columns(tmp_path)))
