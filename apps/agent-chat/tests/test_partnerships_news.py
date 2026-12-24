"""The first real use case, use_cases/partnerships_news at the top of the repo: the server's own loader finds it, and
its workflow runs here against the tests' model, with a news source of the tests'. Nothing outside is called."""

import asyncio
import hashlib
import json
import logging
import sys
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import yaml
from conftest import sign_in
from fastapi import Response
from standins import World
from test_chat import KEY, wait_for
from test_runs import _until, attempts, over, restart

from agent_chat.core import db
from agent_chat.run import use_cases, workflows
from agent_chat.run.workflows import StartedBy

EVALS = StartedBy("api_key", "evals")
START = "/api/workflows/partnerships-news/runs"

ACME = {"id": "c-1", "name": "Acme Pay", "aliases": ["Acme"], "domain": "acmepay.example"}
BOLT = {"id": 2, "name": "Bolt Bank"}
SINCE = "2026-12-01"


def article(title: str, path: str = "", published: str = "2026-12-20") -> dict[str, Any]:
    url = f"https://news.example/{path or title.lower().replace(' ', '-')}"
    return {"title": title, "url": url, "published": published, "snippet": f"What happened: {title}."}


DEAL = article("Acme Pay partners with Globex", "deal")
BREACH = article("Bolt Bank breach exposes cards", "breach")
FOUND = {
    "c-1": [
        DEAL,
        article("Old news", published="2026-11-30"),  # before `since`
        {"title": "No address"},
        article("A script") | {"url": "javascript:alert(1)"},
        article("No port") | {"url": "https://news.example:port/deal"},
        "not an article",
        article("Globex and Acme Pay team up") | {"url": "http://www.news.example/deal/?utm_source=mail#top"},
        article("Acme bakery opens a second shop", "bakery"),
        article("Acme Pay sponsors a marathon", "marathon") | {"published": "yesterday", "snippet": "  Run,\n run. "},
        article("Acme Pay names a new CFO", "cfo") | {"published": "2026-12-21T08:30:00+02:00"},
        article("One too many", "sixth"),  # only five are kept for a company
    ],
    2: [BREACH, article("BOLT BANK breach: exposes cards!", "breach-again"), DEAL],
}


def verdict(event_type: str, score: int, why: str = "It matters.") -> str:
    return json.dumps({"about_company": True, "event_type": event_type, "score": score, "why": why})


def judge(messages: list[dict[str, Any]]) -> str:
    """The tests' model, as the one that judges articles: it goes by what the question says."""
    asked = messages[1]["content"]
    if "new CFO" in asked:
        return "I think this is a leadership change."
    if "bakery" in asked or ("Company: Bolt Bank" in asked and "Globex" in asked):
        return '{"about_company": false}'
    if "marathon" in asked:
        return verdict("other", 30, "Sponsorship only.")
    if "breach" in asked:
        return f"```json\n{verdict('security_incident', 90, 'Cards were\n exposed.')}\n```"
    return f"Here you are: {verdict('partnership', 75, 'A new distribution partner.')}"


@pytest.fixture(scope="module")
def news(addresses: tuple[str, str]) -> ModuleType:
    """The use case, loaded as the server does it at startup: from the default USE_CASES_DIR, which is the repo's
    use_cases/ from where the tests run. The API key "evals" may start its workflow."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("USE_CASES_DIR", raising=False)
        patch.setenv("PARTNERSHIPS_NEWS_API_KEYS", " Evals ,")
        assert "use_cases.partnerships_news" in use_cases.load()
    return sys.modules["use_cases.partnerships_news"]


class Shelf:
    """A news source that finds what a test put there, by the company's id."""

    name = "shelf"

    def __init__(self, articles: dict[Any, list[Any]]) -> None:
        self.shelved = articles

    async def articles(self, company: Any, since: Any, used: Any) -> list[Any]:
        return self.shelved[company.id]


@pytest.fixture
def unconfigured(news: ModuleType, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """No news source is set, and the tests' model judges the articles."""
    monkeypatch.delenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", raising=False)
    world.model = judge


@pytest.fixture
def found(news: ModuleType, unconfigured: None, monkeypatch: pytest.MonkeyPatch) -> dict[Any, list[Any]]:
    """What the news source finds in a run here."""
    shelf = dict(FOUND)
    monkeypatch.setattr(news.sources, "configured", lambda: Shelf(shelf))
    return shelf


def carry_out(parameters: dict[str, Any]) -> dict[str, Any]:
    """A run for the program, once it is over."""

    async def scenario() -> dict[str, Any]:
        run, _ = workflows.start("partnerships-news", parameters, EVALS, "api")
        return await _until(lambda: over(run["id"]))

    return asyncio.run(scenario())


def outputs(run: dict[str, Any]) -> dict[str, Any]:
    return {step["name"]: step["output"] for step in run["steps"] if step["status"] == "succeeded"}


def judged(world: World) -> Counter[str]:
    """How often the model was asked about each article, by its title."""
    lines = (line for request in world.model_requests for line in request["messages"][1]["content"].splitlines())
    return Counter(line.removeprefix("Title: ") for line in lines if line.startswith("Title: "))


def test_the_server_finds_the_use_case(news: ModuleType) -> None:
    workflow = workflows._registered["partnerships-news"]
    assert [step.name for step in workflow.steps] == ["collect", "dedup", "classify", "deliver"]
    assert workflow.allowed_api_keys == ("evals",)  # as the setting named it when the use case was loaded


def test_a_program_starts_a_run_and_reads_its_events(visitor: httpx.Client, world: World, found: dict) -> None:
    asked = {"parameters": {"companies": [ACME, BOLT], "since": SINCE}, "idempotencyKey": "2026-12-24"}
    started = visitor.post(START, json=asked, headers=KEY)
    assert started.status_code == 202
    id = started.json()["runId"]

    def finished() -> Any:
        run = visitor.get(f"/api/runs/{id}", headers=KEY).json()
        return run["status"] not in ("queued", "running") and run

    run = wait_for(finished)
    assert (run["status"], run["error"], run["runsAs"]) == ("succeeded", None, "evals")
    assert attempts(run) == [(name, 1, "succeeded") for name in ("collect", "dedup", "classify", "deliver")]
    assert run["steps"][-1]["output"] == {
        "source": "shelf",
        "since": SINCE,
        "events": [
            {
                "company_id": 2,
                "company_name": "Bolt Bank",
                "event_type": "security_incident",
                "score": 90,
                "why": "Cards were exposed.",
                "title": "Bolt Bank breach exposes cards",
                "url": "https://news.example/breach",
                "published": "2026-12-20",
            },
            {
                "company_id": "c-1",
                "company_name": "Acme Pay",
                "event_type": "partnership",
                "score": 75,
                "why": "A new distribution partner.",
                "title": "Acme Pay partners with Globex",
                "url": "https://news.example/deal",
                "published": "2026-12-20",
            },
        ],
        "not_searched": [],
        "counts": {
            "collected": 8,
            "duplicates": 2,
            "off_topic": 2,
            "unclassified": 1,
            "low_score": 1,
            "kept": 2,
            "not_searched": 0,
        },
    }
    # Every model call went through the platform's client: its model and its key, and the tokens are the run's.
    assert {(request["model"], request["headers"]["authorization"]) for request in world.model_requests} == {
        ("a-model", "Bearer model-key")
    }
    assert (run["inputTokens"], run["outputTokens"]) == (70, 14)  # seven calls: the CFO's article took two
    again = visitor.post(START, json=asked, headers=KEY)
    assert (again.status_code, again.json()) == (200, {"runId": id, "status": "succeeded"})


def test_collect_keeps_what_can_be_used(world: World, found: dict) -> None:
    collected = outputs(carry_out({"companies": [ACME], "since": SINCE}))["collect"]
    assert (collected["source"], collected["since"]) == ("shelf", SINCE)
    assert [article["title"] for article in collected["articles"]] == [
        "Acme Pay partners with Globex",
        "Globex and Acme Pay team up",
        "Acme bakery opens a second shop",
        "Acme Pay sponsors a marathon",
        "Acme Pay names a new CFO",
    ]
    assert collected["articles"][0] == {"company_id": "c-1"} | DEAL
    assert [article["published"] for article in collected["articles"][3:]] == [None, "2026-12-21"]
    assert collected["articles"][3]["snippet"] == "Run, run."


def test_without_since_it_is_the_last_week(world: World, found: dict) -> None:
    today = datetime.now(UTC).date()
    found["c-1"] = [article("Fresh", published=str(today)), article("Stale", published=str(today - timedelta(days=8)))]
    collected = outputs(carry_out({"companies": [ACME]}))["collect"]
    assert collected["since"] == str(today - timedelta(days=7))
    assert [article["title"] for article in collected["articles"]] == ["Fresh"]


def test_another_attempt_keeps_the_since_of_the_first(
    news: ModuleType, world: World, found: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first attempt fails at the second company, and midnight passes before the next one."""
    now = datetime(2026, 12, 24, 23, 58, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return now

    class Failing(Shelf):
        async def articles(self, company: Any, since: Any, used: Any) -> list[Any]:
            nonlocal now
            if company.id == 2:
                now += timedelta(minutes=5)
                monkeypatch.setattr(news.sources, "configured", lambda: Shelf(found))
                raise RuntimeError("the search is down")
            return await super().articles(company, since, used)

    monkeypatch.setattr(sys.modules["use_cases.partnerships_news.tasks.collect"], "datetime", Clock)
    monkeypatch.setattr(news.sources, "configured", lambda: Failing(found))
    run = carry_out({"companies": [ACME, BOLT]})
    assert attempts(run)[:2] == [("collect", 1, "failed"), ("collect", 2, "succeeded")]
    assert outputs(run)["deliver"]["since"] == "2026-12-17"


@pytest.mark.parametrize("letter", ["x", "Ж", "😀", '"'])
def test_the_largest_run_fits_whatever_the_language(world: World, found: dict, letter: str) -> None:
    """25 companies with 5 articles each, every text as long as it may be or longer: no step's result is too large."""
    taken = len(json.dumps(letter)) - 2
    companies = [{"id": f"{number:02}" + "i" * 198, "name": letter * min(200, 400 // taken)} for number in range(25)]
    for company in companies:
        found[company["id"]] = [
            {
                "title": f"{number} " + letter * 1000,
                "url": f"https://news.example/{number}/".ljust(500, "x"),
                "published": "2026-12-20",
                "snippet": letter * 1000,
            }
            for number in range(5)
        ]
    world.model = lambda messages: verdict("merger_acquisition", 100, letter * 1000)
    run = carry_out({"companies": companies, "since": SINCE})
    assert run["status"] == "succeeded", run["error"]
    result = outputs(run)["deliver"]
    assert result["counts"]["kept"] == 125
    assert result["events"][0]["title"].startswith(f"0 {letter * 40}")


def test_dedup_is_per_company_by_address_and_title(world: World, found: dict) -> None:
    deduped = outputs(carry_out({"companies": [ACME, BOLT], "since": SINCE}))["dedup"]
    assert deduped["duplicates"] == 2
    assert [(article["company_id"], article["url"].rpartition("/")[2]) for article in deduped["articles"]] == [
        ("c-1", "deal"),
        ("c-1", "bakery"),
        ("c-1", "marathon"),
        ("c-1", "cfo"),
        (2, "breach"),
        (2, "deal"),  # the same article as Acme Pay's: it may be about both
    ]


@pytest.mark.parametrize(
    "same",
    [
        ["https://news.example/a", "http://www.NEWS.example/a/", "https://news.example:443/a#comments"],
        ["https://news.example/a?id=7&page=2", "https://news.example/a?page=2&utm_medium=x&fbclid=y&id=7"],
        ["https://news.example", "https://news.example/?ref=home"],
    ],
)
def test_addresses_of_the_same_article(news: ModuleType, same: list[str]) -> None:
    assert len({news.tasks.dedup.same_address(url) for url in same}) == 1


def test_addresses_and_titles_of_different_articles(news: ModuleType) -> None:
    dedup = news.tasks.dedup
    different = ["https://news.example/a", "https://news.example/b", "https://news.example/a?id=7",
                 "https://other.example/a", "https://news.example:8443/a"]  # fmt: skip
    assert len({dedup.same_address(url) for url in different}) == len(different)
    assert dedup.same_title(" Acme  Pay: “New” CFO! ") == dedup.same_title("ACME PAY new cfo") == "acme pay new cfo"
    assert dedup.same_title("Acme Pay names a CFO") != dedup.same_title("Acme Pay names a CTO")


def test_classify_asks_about_one_company_and_one_article(world: World, found: dict) -> None:
    found["c-1"] = [DEAL]
    classified = outputs(carry_out({"companies": [ACME], "since": SINCE}))["classify"]
    assert classified["articles"] == [
        {
            "company_id": "c-1",
            "title": DEAL["title"],
            "url": DEAL["url"],
            "published": DEAL["published"],
            "outcome": "event",
            "event_type": "partnership",
            "score": 75,
            "why": "A new distribution partner.",
        }
    ]
    [request] = world.model_requests
    system, question = (message["content"] for message in request["messages"])
    for id, description in news_event_types().items():  # the list is the file's, but for what a target can't have
        assert (f"   - {id}: {description}\n" in system) == (id != "lost_partner_change")
    assert question.splitlines() == [
        "Company: Acme Pay",
        "Also known as: Acme",
        "Website: acmepay.example",
        "Status: target",
        "",
        "Article",
        "Title: Acme Pay partners with Globex",
        "Address: https://news.example/deal",
        "Published: 2026-12-20",
        "Text: What happened: Acme Pay partners with Globex.",
    ]


@pytest.mark.parametrize("status", ["target", "partner", "lost_partner"])
def test_the_model_is_told_what_the_company_is_to_the_team(world: World, found: dict, status: str) -> None:
    found["c-1"] = [article("Acme Pay has a new CEO")]

    def by_status(messages: list[dict[str, Any]]) -> str:
        lost = "Status: lost_partner" in messages[1]["content"].splitlines()
        return verdict("lost_partner_change" if lost else "leadership_change", 80)

    world.model = by_status
    [event] = outputs(carry_out({"companies": [ACME | {"status": status}], "since": SINCE}))["deliver"]["events"]
    assert event["event_type"] == ("lost_partner_change" if status == "lost_partner" else "leadership_change")
    [request] = world.model_requests
    assert f"Status: {status}" in request["messages"][1]["content"].splitlines()


@pytest.mark.parametrize("status", ["target", "partner"])
def test_only_a_lost_partner_can_have_a_lost_partner_change(world: World, found: dict, status: str) -> None:
    found["c-1"] = [article("Acme Pay has a new CEO"), article("Acme Pay loses its CEO")]
    replies = iter([verdict("lost_partner_change", 80), verdict("leadership_change", 70)]
                   + [verdict("lost_partner_change", 80)] * 2)  # fmt: skip
    world.model = lambda messages: next(replies)
    result = outputs(carry_out({"companies": [ACME | {"status": status}], "since": SINCE}))["deliver"]
    assert [event["event_type"] for event in result["events"]] == ["leadership_change"]
    assert (result["counts"]["kept"], result["counts"]["unclassified"]) == (1, 1)


def news_event_types() -> dict[str, str]:
    """As the platform read them from the file when the use case was loaded."""
    [listed] = [source for source in workflows._loaded["partnerships-news"] if source.name == "event_types"]
    return {entry["id"]: entry["description"] for entry in listed.values}


def test_the_event_types_are_the_ones_in_the_file(news: ModuleType) -> None:
    assert list(news_event_types()) == [
        "partnership",
        "customer_benefit",
        "card_plan",
        "merger_acquisition",
        "market_expansion",
        "leadership_change",
        "security_incident",
        "lost_partner_change",
        "reputation_risk",
        "other",
    ]


def test_a_run_records_the_settings_it_was_given(news: ModuleType, found: dict) -> None:
    """tuning.yaml and event_types.yaml, read through the platform: their values and the hash of each file."""
    run = carry_out({"companies": [ACME], "since": SINCE})
    folder = Path(news.__file__).parent
    versions = {name: f"sha256:{hashlib.sha256((folder / f'{name}.yaml').read_bytes()).hexdigest()}"
                for name in ("tuning", "event_types")}  # fmt: skip
    assert [(source["name"], source["version"]) for source in run["context"]] == list(versions.items())
    tuning, event_types = (source["values"] for source in run["context"])
    assert tuning == {"keep_score": 60, "articles_per_company": 5, "days_back": 7}
    assert event_types == yaml.safe_load((folder / "event_types.yaml").read_text())


def test_a_reply_that_cannot_be_read_gets_one_more_try(world: World, found: dict) -> None:
    found["c-1"] = [DEAL]
    replies = iter(['{"about_company": true, "event_type": "gossip", "score": 75, "why": "x"}', verdict("other", 61)])
    world.model = lambda messages: next(replies)
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[2] == ("classify", 1, "succeeded")  # the step did not fail: the article was asked about again
    assert outputs(run)["deliver"]["counts"] | {"kept": 1, "unclassified": 0} == outputs(run)["deliver"]["counts"]
    first, second = (request["messages"] for request in world.model_requests)
    assert second[:2] == first and [message["role"] for message in second[2:]] == ["assistant", "user"]
    assert second[2]["content"].startswith('{"about_company": true, "event_type": "gossip"')
    assert "`event_type` must be one of partnership, customer_benefit" in second[3]["content"]


@pytest.mark.parametrize("nothing", ["", " \n"])
def test_a_model_that_says_nothing_is_asked_again(world: World, found: dict, nothing: str) -> None:
    """As a provider that refuses a message without text does, the model here answers one with an error."""
    found["c-1"] = [DEAL]

    def silent(messages: list[dict[str, Any]]) -> Any:
        return nothing if all(message["content"].strip() for message in messages) else Response("empty message", 400)

    world.model = silent
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[2] == ("classify", 1, "succeeded")
    assert outputs(run)["deliver"]["counts"]["unclassified"] == 1
    assert judged(world) == {"Acme Pay partners with Globex": 2}


def test_two_replies_that_cannot_be_read_leave_the_article_unclassified(world: World, found: dict) -> None:
    found["c-1"] = [article("Acme Pay names a new CFO"), DEAL]
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert run["status"] == "succeeded"
    unread, read = outputs(run)["classify"]["articles"]
    assert (unread["outcome"], unread["problem"]) == ("unclassified", "The reply has no JSON object.")
    assert read["outcome"] == "event"
    assert judged(world) == {"Acme Pay names a new CFO": 2, "Acme Pay partners with Globex": 1}
    counts = outputs(run)["deliver"]["counts"]
    assert (counts["collected"], counts["unclassified"], counts["kept"]) == (2, 1, 1)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('{"about_company": false, "score": "whatever"}', {"outcome": "off_topic"}),
        (
            '{"about_company": true, "event_type": "card_plan", "score": 60.0, "why": " A new\\n tier. "}',
            {"outcome": "event", "event_type": "card_plan", "score": 60, "why": "A new tier."},
        ),
        (verdict("other", 0, "x" * 400), {"outcome": "event", "event_type": "other", "score": 0, "why": "x" * 300}),
        ("", "no JSON object"),
        ("{not json}", "not valid JSON"),
        ('["about_company"]', "no JSON object"),
        ('{"about_company": "yes"}', "`about_company` must be true or false"),
        ('{"event_type": "other", "score": 70, "why": "x"}', "`about_company` must be true or false"),
        ('{"about_company": true, "event_type": "Partnership", "score": 70, "why": "x"}', "`event_type` must be one"),
        ('{"about_company": true, "event_type": ["other"], "score": 70, "why": "x"}', "`event_type` must be one"),
        ('{"about_company": true, "event_type": "other", "score": 101, "why": "x"}', "`score` must be"),
        ('{"about_company": true, "event_type": "other", "score": -1, "why": "x"}', "`score` must be"),
        ('{"about_company": true, "event_type": "other", "score": 70.5, "why": "x"}', "`score` must be"),
        ('{"about_company": true, "event_type": "other", "score": "70", "why": "x"}', "`score` must be"),
        ('{"about_company": true, "event_type": "other", "score": true, "why": "x"}', "`score` must be"),
        ('{"about_company": true, "event_type": "other", "score": 70, "why": "  "}', "`why` must be"),
        ('{"about_company": true, "event_type": "other", "score": 70}', "`why` must be"),
    ],
)
def test_what_counts_as_a_verdict(news: ModuleType, reply: str, expected: Any) -> None:
    checks = news.checks
    if isinstance(expected, dict):
        assert checks.verdict(reply, news_event_types()) == expected
    else:
        with pytest.raises(checks.Malformed, match=expected):
            checks.verdict(reply, news_event_types())


def test_events_that_score_60_or_more_are_delivered(world: World, found: dict) -> None:
    found["c-1"] = [article("One"), article("Two"), article("Three")]
    scores = iter([59, 60, 61])
    world.model = lambda messages: verdict("other", next(scores))
    result = outputs(carry_out({"companies": [ACME], "since": SINCE}))["deliver"]
    assert [event["score"] for event in result["events"]] == [61, 60]
    assert (result["counts"]["low_score"], result["counts"]["kept"]) == (1, 2)


def test_the_score_to_keep_is_the_one_the_run_was_given(
    world: World, found: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    tuning, event_types = workflows._loaded["partnerships-news"]
    stricter = replace(tuning, values=tuning.values | {"keep_score": 61, "articles_per_company": 2})
    monkeypatch.setitem(workflows._loaded, "partnerships-news", (stricter, event_types))
    found["c-1"] = [article("One"), article("Two"), article("Three")]
    scores = iter([60, 61])
    world.model = lambda messages: verdict("other", next(scores))
    result = outputs(carry_out({"companies": [ACME], "since": SINCE}))["deliver"]
    assert [event["score"] for event in result["events"]] == [61]
    assert (result["counts"]["collected"], result["counts"]["low_score"]) == (2, 1)


def test_a_run_cut_short_in_classify_does_not_judge_an_article_twice(world: World, found: dict) -> None:
    found["c-1"] = [article(title) for title in ("One", "Two", "Three", "Four")]

    def stuck_on_three(messages: list[dict[str, Any]]) -> Any:
        return asyncio.sleep(60) if "Title: Three" in messages[1]["content"] else verdict("other", 70)

    async def scenario() -> str:
        run, _ = workflows.start("partnerships-news", {"companies": [ACME], "since": SINCE}, EVALS, "api")
        await _until(lambda: judged(world)["Three"])
        return run["id"]  # asyncio.run cancels what is still going on, as the server does when it stops

    world.model = stuck_on_three
    id = asyncio.run(scenario())
    assert (db.get_run(id)["status"], attempts(db.get_run(id))[-1]) == ("running", ("classify", 1, "running"))
    assert judged(world) == {"One": 1, "Two": 1, "Three": 1}

    world.model = judge
    run = restart(id)
    assert run["status"] == "succeeded"
    assert attempts(run) == [("collect", 1, "succeeded"), ("dedup", 1, "succeeded"), ("classify", 1, "interrupted"),
                             ("classify", 2, "succeeded"), ("deliver", 1, "succeeded")]  # fmt: skip
    assert judged(world) == {"One": 1, "Two": 1, "Three": 2, "Four": 1}  # only what was still open
    result = outputs(run)["deliver"]
    assert [event["title"] for event in result["events"]] == ["Three", "Four", "One", "Two"]  # 75s, then 70s
    assert (run["inputTokens"], run["outputTokens"]) == (40, 8)  # the call that was cut short used nothing


def test_a_failed_model_call_is_the_runners_to_try_again(world: World, found: dict) -> None:
    found["c-1"] = [article("One"), article("Two")]
    moods = iter([verdict("other", 70), Response("wrong key", 401), verdict("other", 80)])
    world.model = lambda messages: next(moods)
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[2:4] == [("classify", 1, "failed"), ("classify", 2, "succeeded")]
    assert "AuthenticationError" in run["steps"][2]["error"]
    assert judged(world) == {"One": 1, "Two": 2}  # the second attempt had the first article's verdict
    assert [event["score"] for event in outputs(run)["deliver"]["events"]] == [80, 70]


def test_an_article_that_the_model_refuses_does_not_fail_the_others(world: World, found: dict) -> None:
    found["c-1"] = [article("One"), article("Fraud"), article("Three")]
    refusal = "content filter: " + "😀" * 1000
    world.model = lambda messages: (
        Response(refusal, 400) if "Title: Fraud" in messages[1]["content"] else verdict("other", 70)
    )
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[2:] == [("classify", 1, "succeeded"), ("deliver", 1, "succeeded")]
    assert judged(world) == {"One": 1, "Fraud": 2, "Three": 1}
    result = outputs(run)["deliver"]
    assert [event["title"] for event in result["events"]] == ["One", "Three"]
    assert (result["counts"]["collected"], result["counts"]["unclassified"]) == (3, 1)


@pytest.mark.parametrize("status", [400, 422])
def test_a_run_whose_only_article_is_refused_succeeds(world: World, found: dict, status: int) -> None:
    found["c-1"] = [article("Fraud")]
    world.model = lambda messages: Response("content filter", status)
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[2:] == [("classify", 1, "succeeded"), ("deliver", 1, "succeeded")]
    assert judged(world) == {"Fraud": 2}
    counts = outputs(run)["deliver"]["counts"]
    assert (counts["collected"], counts["unclassified"], counts["kept"]) == (1, 1, 0)


# The sources


def test_without_a_search_model_a_run_fails_in_collect(world: World, unconfigured: None) -> None:
    run = carry_out({"companies": [ACME]})
    error = "collect: GiveUp: No news source is configured: set PARTNERSHIPS_NEWS_SEARCH_MODEL"
    assert run["status"] == "failed" and run["error"].startswith(error), run["error"]
    assert attempts(run) == [("collect", 1, "failed")]  # at once: trying again would not help
    assert world.model_requests == []


def searching(messages: list[dict[str, Any]]) -> bool:
    return "by searching the web" in messages[0]["content"]


def test_the_real_source_asks_a_model_that_searches(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")
    results = {"articles": [DEAL, {"title": "No address"}, article("Undated") | {"published": None}]}
    world.model = lambda messages: f"```json\n{json.dumps(results)}\n```" if searching(messages) else judge(messages)

    run = carry_out({"companies": [ACME], "since": SINCE})
    assert run["status"] == "succeeded", run["error"]
    result = outputs(run)["deliver"]
    assert (result["source"], result["counts"]["collected"], result["counts"]["kept"]) == ("model-search", 2, 2)
    assert [event["published"] for event in result["events"]] == ["2026-12-20", None]

    search, *judging = world.model_requests
    assert (search["model"], search["headers"]["authorization"]) == ("a-model-that-searches", "Bearer model-key")
    assert search["messages"][1]["content"].splitlines() == [
        "Company: Acme Pay",
        "Also known as: Acme",
        "Website: acmepay.example",
        "Published on or after: 2026-12-01",
    ]
    assert (
        '{"articles": [{"title": "the headline", "url": "https://...", "published": "YYYY-MM-DD"'
        in (search["messages"][0]["content"])
    )
    assert [request["model"] for request in judging] == ["a-model"] * 2
    assert (run["inputTokens"], run["outputTokens"]) == (30, 6)  # the search counts too


def searched(world: World) -> list[str]:
    return [request["messages"][1]["content"].splitlines()[0] for request in world.model_requests]


def test_a_search_that_gives_no_list_gets_one_more_try(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")
    searches = iter(["I found nothing, sorry.", '{"articles": []}', "Sorry.", '{"articles": {}}', '{"articles": []}'])
    world.model = lambda messages: next(searches)

    nova = {"id": "n", "name": "Nova"}
    run = carry_out({"companies": [ACME, BOLT, nova], "since": SINCE})
    assert run["status"] == "succeeded", run["error"]
    assert attempts(run)[0] == ("collect", 1, "succeeded")
    assert searched(world) == ["Company: Acme Pay"] * 2 + ["Company: Bolt Bank"] * 2 + ["Company: Nova"]
    assert "The reply has no JSON object." in world.model_requests[1]["messages"][3]["content"]
    result = outputs(run)["deliver"]
    assert (result["not_searched"], result["counts"]["not_searched"], result["counts"]["collected"]) == ([2], 1, 0)
    assert (run["inputTokens"], run["outputTokens"]) == (50, 10)  # the searches that gave nothing count too


def test_a_search_that_is_refused_does_not_fail_the_others(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")

    def refusing(messages: list[dict[str, Any]]) -> Any:
        if not searching(messages):
            return judge(messages)
        refused = "Acme" in messages[1]["content"]
        return Response("content filter", 400) if refused else json.dumps({"articles": [BREACH]})

    world.model = refusing
    run = carry_out({"companies": [ACME, BOLT], "since": SINCE})
    assert attempts(run)[0] == ("collect", 1, "succeeded")
    result = outputs(run)["deliver"]
    assert (result["not_searched"], result["counts"]["kept"]) == (["c-1"], 1)


def test_a_run_whose_only_search_is_refused_succeeds(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")
    world.model = lambda messages: Response("content filter", 400)
    with caplog.at_level(logging.WARNING, "uvicorn.error"):
        run = carry_out({"companies": [ACME], "since": SINCE})
    [warning] = [message for message in caplog.messages if "not searched" in message]
    assert run["id"] in warning and "'c-1'" in warning and "400" in warning
    assert attempts(run)[0] == ("collect", 1, "succeeded")
    assert searched(world) == ["Company: Acme Pay"] * 2
    result = outputs(run)["deliver"]
    assert (result["events"], result["not_searched"], result["counts"]["not_searched"]) == ([], ["c-1"], 1)


@pytest.mark.parametrize("status", [401, 402, 403, 404, 408, 429, 503])
def test_a_search_service_that_fails_is_the_runners_to_try_again(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")
    failure = Response("down", status, {"x-should-retry": "false"})  # the client's own retries are not the subject
    replies = iter([failure])
    world.model = lambda messages: next(replies, '{"articles": []}')
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert attempts(run)[:2] == [("collect", 1, "failed"), ("collect", 2, "succeeded")]
    assert outputs(run)["deliver"]["not_searched"] == []


@pytest.mark.parametrize("status", [402, 404])
@pytest.mark.parametrize("step", ["collect", "classify"])
def test_a_wrong_setup_fails_the_run_and_says_why(
    world: World, unconfigured: None, monkeypatch: pytest.MonkeyPatch, step: str, status: int
) -> None:
    """As with a model id that the gateway doesn't know, in the setting of either model, or an empty account."""
    monkeypatch.setenv("PARTNERSHIPS_NEWS_SEARCH_MODEL", "a-model-that-searches")
    failure = Response(json.dumps({"error": {"message": "not with this setup"}}), status, media_type="application/json")
    world.model = lambda messages: (
        failure if searching(messages) == (step == "collect") else json.dumps({"articles": [DEAL]})
    )
    run = carry_out({"companies": [ACME], "since": SINCE})
    assert [attempt for attempt in attempts(run) if attempt[0] == step] == [(step, n, "failed") for n in (1, 2, 3)]
    assert run["status"] == "failed" and run["error"].startswith(f"{step}: ")
    assert str(status) in run["error"] and "not with this setup" in run["error"]


# The parameters


@pytest.mark.parametrize(
    ("parameters", "error"),
    [
        ({}, "`companies` must be a list of 1 to 25 companies."),
        ({"companies": []}, "`companies` must be a list of 1 to 25 companies."),
        ({"companies": [BOLT] * 26}, "`companies` must be a list of 1 to 25 companies."),
        ({"companies": ["Acme Pay"]}, "A company must be an object with an `id` and a `name`, not 'Acme Pay'."),
        ({"companies": [{"name": "Acme Pay"}]}, "A company's `id` must be a text or a whole number, not None."),
        ({"companies": [{"id": True, "name": "Acme Pay"}]}, "A company's `id` must be a text or a whole number"),
        ({"companies": [{"id": 1}]}, "Company 1 needs a `name` of at most 200 characters."),
        ({"companies": [{"id": 1, "name": "x" * 201}]}, "Company 1 needs a `name` of at most 200 characters."),
        ({"companies": [BOLT | {"aliases": "Bolt"}]}, "The `aliases` of company 2 must be a list of at most 10 names."),
        ({"companies": [BOLT | {"domain": 7}]}, "The `domain` of company 2 must be a text like example.com."),
        ({"companies": [BOLT | {"website": "x"}]}, "A company can't have website: only aliases, domain, id, name, s"),
        ({"companies": [BOLT | {"status": "lost"}]}, "The `status` of company 2 must be one of target, partner, l"),
        ({"companies": [BOLT | {"status": None}]}, "The `status` of company 2 must be one of target, partner, lost_p"),
        ({"companies": [BOLT | {"name": "Ж" * 67}]}, "The `name` of company 2 must take at most 400 characters"),
        ({"companies": [BOLT | {"id": "Ж" * 34}]}, "The `id` of company 'ЖЖ"),
        ({"companies": [BOLT | {"id": 10**200}]}, "The `id` of company 1000"),
        ({"companies": [BOLT, ACME, BOLT]}, "Two of the `companies` have the same `id`."),
        ({"companies": [ACME], "since": "last week"}, "`since` must be a date like 2026-12-24, not 'last week'."),
        ({"companies": [ACME], "since": 20261201}, "`since` must be a date like 2026-12-24, not 20261201."),
        ({"companies": [ACME], "keep_score": 70}, "The parameters can't have keep_score: only companies, since."),
    ],
)
def test_wrong_parameters_fail_the_run_at_once(world: World, found: dict, parameters: dict, error: str) -> None:
    run = carry_out(parameters)
    assert run["status"] == "failed" and run["error"].startswith(f"collect: GiveUp: {error}"), run["error"]
    assert attempts(run) == [("collect", 1, "failed")]


def test_ids_that_only_look_alike_are_different_companies(world: World, found: dict) -> None:
    found |= {"2": [DEAL], 2: [BREACH]}
    result = outputs(carry_out({"companies": [{"id": "2", "name": "Acme Pay"}, BOLT], "since": SINCE}))["deliver"]
    assert [(event["company_id"], event["company_name"]) for event in result["events"]] == [
        (2, "Bolt Bank"),
        ("2", "Acme Pay"),
    ]


# Who may start it, and read what it found


def test_only_the_api_keys_that_the_setting_names_may_start_it(
    visitor: httpx.Client, found: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("API_KEYS", "evals:key-1,other:key-2")
    other = {"authorization": "Bearer key-2"}
    asked = {"parameters": {"companies": [ACME], "since": SINCE}}

    assert visitor.post(START, json=asked).status_code == 401
    assert visitor.post(START, json=asked, headers=other).status_code == 404  # in API_KEYS, but not named
    assert db.list_runs() == []
    started = visitor.post(START, json=asked, headers=KEY)
    assert started.status_code == 202
    id = started.json()["runId"]
    wait_for(lambda: over(id))

    assert visitor.get(f"/api/runs/{id}").status_code == 401
    assert visitor.get(f"/api/runs/{id}", headers=other).status_code == 404  # the run of another program
    assert visitor.get(f"/api/runs/{id}", headers=KEY).json()["steps"][-1]["output"]["counts"]["kept"] == 1
    root = sign_in(visitor, "root@example.com")
    assert root.get(f"/api/runs/{id}").json()["runsAs"] == "evals"  # an admin reads every run, and may start any
    mine = root.post(START, json=asked)
    assert mine.status_code == 202
    wait_for(lambda: over(mine.json()["runId"]))


def test_the_setting_names_the_api_keys(news: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PARTNERSHIPS_NEWS_API_KEYS", raising=False)
    assert news.pipeline.workflow().allowed_api_keys == ()  # nobody but an admin, unless the setting says so
    assert not news.pipeline.workflow().open_to(EVALS)
    monkeypatch.setenv("PARTNERSHIPS_NEWS_API_KEYS", "Master-List, evals,,")
    assert news.pipeline.workflow().allowed_api_keys == ("master-list", "evals")
    assert news.pipeline.workflow().open_to(StartedBy("api_key", "master-list"))
