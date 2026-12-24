# Partnerships news

News about the companies on the partnerships team's list. A program hands over some companies; the workflow
`partnerships-news` collects recent articles about each, drops the repeats, has a model judge every article, and keeps
the events that are worth the team's time. The program then reads them from the run.

It is a simpler version of the news bot inside the partnerships master list app, and the first use case in this repo:
[Adding a use case](../../docs/adding-a-use-case.md) walks through it as the example.

| The master list's bot does | Here |
|---|---|
| picks the day's companies from the master list | the caller names the companies |
| runs every day | the caller starts each run |
| remembers what it delivered before | only one run is looked at: a later run can deliver the same article again |
| discovers new companies, makes suggestions, posts a digest to Slack, has pages | none of it |

## The steps

```mermaid
flowchart LR
  collect["1 collect<br/>articles per company"] --> dedup["2 dedup<br/>drop repeats"]
  dedup --> classify["3 classify<br/>one model call per article"]
  classify --> deliver["4 deliver<br/>events scoring 60 or more"]
```

| Step | What it does | Code |
|---|---|---|
| `collect` | Checks the parameters. Asks the news source for recent articles about each company, and keeps the first 5 per company (`articles_per_company`) that have a title and an `http` or `https` address and are not dated before `since` | [`tasks/collect.py`](tasks/collect.py), [`sources/`](sources), [`checks/articles.py`](checks/articles.py) |
| `dedup` | Drops an article that the run already has for the same company, by address or by title, both compared loosely: `http://www.news.example/a/?utm_source=mail` is `https://news.example/a`, and `ACME: new CFO!` is `Acme new CFO` | [`tasks/dedup.py`](tasks/dedup.py) |
| `classify` | One model call per article: is it about this company and not a namesake, which event type is it, how useful is it from 0 to 100, and why in one line | [`tasks/classify.py`](tasks/classify.py), [`checks/verdicts.py`](checks/verdicts.py) |
| `deliver` | Keeps the events that score 60 or more (`keep_score`), the highest first, and counts what became of the rest | [`tasks/deliver.py`](tasks/deliver.py) |

Good to know:

- **Dedup is per company.** The same article found for two companies stays twice, because whether it is about a company
  is asked for each.
- **The event types are one list**, in [`event_types.yaml`](event_types.yaml). The model is shown the list with each
  description, and a reply with any other type is not accepted. `lost_partner_change` is offered and accepted only for a
  company with the status `lost_partner`. Change the list there, and nowhere else. The platform reads and checks it
  when the server starts, as one of [the settings](#settings), and each run keeps the list it was judged with.
- **A reply that can't be read gets one more try**, and so does a request that is refused with an HTTP 400 or 422,
  as a content filter does. The model is told what was wrong with its reply, or just asked again if it said
  nothing. If the second try is no better, the run goes on, however few articles or companies it has: an article is
  recorded as `unclassified`, and a company whose search it was is listed in `not_searched`. The reason is with
  the article in the output of `classify`, and for a company in the server's log.
- **Any other failure of a model call fails the attempt**, and the platform tries the step again: 3 attempts. That is
  the service or the setup: no connection, a timeout, a wrong key (401), no credit (402), a model id that the gateway
  doesn't know (404), an HTTP 5xx. If it lasts, the run ends as `failed` and its `error` names the cause.
- **Nothing is judged twice.** Each article's verdict is stored as soon as it is there, and so is each company's search.
  Another attempt, also after a restart of the server, does only what is still open.
- **An article is text from the web.** The model is told to follow nothing in it, and all that is taken from its reply
  is a type from the list, a number and one line of text. The address is passed on as the source gave it: nobody has
  opened it. A reader shows `title`, `why` and `url` as the plain text from outside that they are.

## Starting a run

`POST /api/workflows/partnerships-news/runs` with these parameters:

| Parameter | Meaning | Default |
|---|---|---|
| `companies` | 1 to 25 companies, each `{id, name, aliases?, domain?, status?}` | required |
| `companies[].id` | the caller's own id, a text or a whole number, at most 200 characters as JSON. It comes back with each event | required |
| `companies[].name` | the company's name, at most 200 characters, and 400 as JSON | required |
| `companies[].aliases` | up to 10 other names it goes by | none |
| `companies[].domain` | its website, such as `acmepay.example`, to tell it from a namesake | none |
| `companies[].status` | what the company is to the team: `target` (wanted as a partner), `partner`, or `lost_partner` (a partner once, and not any more). The model needs it to recognise a `lost_partner_change` | `target` |
| `since` | articles from this day on, as `YYYY-MM-DD` | 7 days ago (UTC): `days_back` |

As JSON, a letter outside ASCII, such as `é` or `Ж`, takes 6 characters and an emoji 12.

Anything else is refused, so that a misspelt `Since` doesn't quietly mean the last week. Wrong parameters fail the run
in its first step, and the run's `error` says what is wrong.

## The result

The run's result is what its last step, `deliver`, stored. This is the contract for whoever reads it:

```json
{
  "source": "model-search",
  "since": "2026-12-17",
  "events": [
    {
      "company_id": 2,
      "company_name": "Bolt Bank",
      "event_type": "security_incident",
      "score": 90,
      "why": "Cards were exposed, which matters to any card partnership.",
      "title": "Bolt Bank breach exposes cards",
      "url": "https://news.example/breach",
      "published": "2026-12-20"
    }
  ],
  "not_searched": ["c-1"],
  "counts": {"collected": 5, "duplicates": 1, "off_topic": 1, "unclassified": 1, "low_score": 1, "kept": 1, "not_searched": 1}
}
```

| Field | Meaning |
|---|---|
| `source` | where the articles came from: `model-search` |
| `since` | the day the run went by, the default filled in |
| `events` | the kept events, the highest score first |
| `events[].company_id`, `company_name` | the company as the caller named it |
| `events[].event_type` | an id from [`event_types.yaml`](event_types.yaml) |
| `events[].score` | 0 to 100: how useful the event is for the partnerships team to know |
| `events[].why` | one line on why it matters, cut at 300 characters of JSON |
| `events[].title`, `url` | the article, as the source gave it, with the title cut at 500 characters of JSON |
| `events[].published` | `YYYY-MM-DD`, or `null` when the source gave no date that can be read |
| `not_searched` | the ids of the companies whose search gave nothing that could be read, or was refused, twice. Nothing is known about their news: search them again in a new run |
| `counts.collected` | articles that the source gave and that could be used |
| `counts.duplicates` | dropped as repeats |
| `counts.off_topic` | not about the company |
| `counts.unclassified` | the model's reply could not be read, or it refused, twice |
| `counts.low_score` | about the company, but scoring below 60 |
| `counts.kept` | the number of `events` |
| `counts.not_searched` | the number of companies in `not_searched` |

`collected` is the sum of `duplicates`, `off_topic`, `unclassified`, `low_score` and `kept`. The earlier steps'
outputs are in the run too, for finding out why an article was dropped; they are not part of the contract and may change
with the workflow's version.

## Reading the results from another app

This is how the master list app consumes it. It needs an API key of the platform (`API_KEYS`) whose name is in
`PARTNERSHIPS_NEWS_API_KEYS`. Two requests, both short: the run goes on in the background.

**1. Start a run.**

```bash
PLATFORM=https://internal-platform.internal.example
KEY='<the program's key from API_KEYS>'

curl -sS -X POST "$PLATFORM/api/workflows/partnerships-news/runs" \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{
    "parameters": {
      "companies": [
        {"id": "c-1", "name": "Acme Pay", "aliases": ["Acme"], "domain": "acmepay.example"},
        {"id": 2, "name": "Bolt Bank", "status": "lost_partner"}
      ],
      "since": "2026-12-17"
    },
    "idempotencyKey": "2026-12-24-1"
  }'
```

```json
{"runId": "0b6f4f0e-6a55-4b0c-9a0f-3d1c6f1f2a77", "status": "queued"}
```

`202` for a new run. With an `idempotencyKey` the request is safe to send again: the same key gives the same run, with
`200`, whatever the parameters. So every batch of companies needs a key of its own: for a daily run, the date and the
batch's number, such as `2026-12-24-1` and `2026-12-24-2`. With only the date, the second batch would get the first
one's run, and its companies would never be searched. A failed run also needs a new key to be started again, such as
`2026-12-24-1-retry`: the old key gives the failed run.

`404` means that there is no such workflow for this API key: its name is not in `PARTNERSHIPS_NEWS_API_KEYS`. `401`
means that the API key is not in `API_KEYS`.

**2. Fetch the run** every 10 seconds or so, until its `status` is `succeeded` or `failed`.

```bash
RUN=0b6f4f0e-6a55-4b0c-9a0f-3d1c6f1f2a77

curl -sS "$PLATFORM/api/runs/$RUN" -H "Authorization: Bearer $KEY"
```

```json
{
  "id": "0b6f4f0e-6a55-4b0c-9a0f-3d1c6f1f2a77",
  "kind": "workflow",
  "name": "partnerships-news",
  "version": "1",
  "status": "succeeded",
  "error": null,
  "inputTokens": 5120,
  "outputTokens": 410,
  "parameters": {"companies": ["..."], "since": "2026-12-17"},
  "steps": [
    {"name": "collect", "position": 1, "attempt": 1, "status": "succeeded", "output": {"...": "..."}},
    {"name": "dedup", "position": 2, "attempt": 1, "status": "succeeded", "output": {"...": "..."}},
    {"name": "classify", "position": 3, "attempt": 1, "status": "succeeded", "output": {"...": "..."}},
    {
      "name": "deliver",
      "position": 4,
      "attempt": 1,
      "status": "succeeded",
      "output": {"source": "model-search", "since": "2026-12-17", "events": ["..."], "not_searched": ["c-1"], "counts": {"...": 0}}
    }
  ]
}
```

The result is the `output` of the `deliver` step that succeeded. With `jq`:

```bash
curl -sS "$PLATFORM/api/runs/$RUN" -H "Authorization: Bearer $KEY" \
  | jq '.steps[] | select(.name == "deliver" and .status == "succeeded") | .output.events'
```

| `status` | What to do |
|---|---|
| `queued`, `running` | ask again later. `steps` shows how far it is |
| `succeeded` | read the `deliver` step's `output` |
| `failed` | `error` names the step and says why, such as `collect: GiveUp: No news source is configured: ...`. Once that is fixed, start a new run with a new `idempotencyKey` |

A key reads only the runs that it started: for any other run the answer is `404`. A run stays until an admin deletes it.
The endpoints themselves are described in [the platform's architecture](../../docs/architecture.md#endpoints).

## Settings

**What a run delivers** is tuned in two files in this folder. The platform reads them when the server starts, checks
them (a wrong value stops the server and names the file and the field), and writes their values and the hash of each
file into every run's `context`, which `GET /api/runs/<id>` returns. A run, also one resumed after a restart, keeps the
values it started with. A change is a pull request and a deploy ([a workflow's
settings](../../docs/architecture.md#a-workflows-settings)).

| File | Value | Meaning | Now | Allowed |
|---|---|---|---|---|
| [`tuning.yaml`](tuning.yaml) | `keep_score` | events that score this or more are kept | 60 | 0 to 100 |
| | `articles_per_company` | articles kept for one company | 5 | 1 to 5, so that a step's result fits into a run |
| | `days_back` | how far back "recent" goes when a run names no `since` | 7 | 1 to 365 |
| [`event_types.yaml`](event_types.yaml) | | the event types, each with an `id` and a `description` | 10 types | ids of their own. Callers read the ids: rename one only together with them |

The schemas are in [`tuning.py`](tuning.py) and [`event_types.py`](event_types.py).

**Who may start it and which model searches** are environment variables of the server, like the platform's own
([configuration](../../docs/configuration.md)). None is a secret: the model calls use the platform's key.

| Variable | Meaning | Default | Example |
|---|---|---|---|
| `PARTNERSHIPS_NEWS_API_KEYS` | the programs that may start the workflow: the names of their keys in `API_KEYS`, comma-separated. Read when the server starts | none: only an admin can start it | `master-list` |
| `PARTNERSHIPS_NEWS_SEARCH_MODEL` | the id of a model at the model gateway that searches the web: it finds the articles | none: a run fails in `collect` and says so | the gateway's id of such a model |

The articles are judged by the platform's model, `NEXOS_MODEL_ID`. There is no default search model on
purpose: a run never searches with a model that nobody chose.

## The news sources

A source is asked once per company for recent articles: the interface is
[`sources/source.py`](sources/source.py), and [`sources/__init__.py`](sources/__init__.py) makes the one that a
run uses.

**`model-search`** ([`sources/model_search.py`](sources/model_search.py)) asks a model at the platform's model gateway
that can search the web. The call goes through the platform's client (`agent_chat.gateways.complete`), so this use case
holds no key. The model is given the company's name, aliases and website and the `since` date, and must reply with only
this JSON:

```json
{
  "articles": [
    {
      "title": "the headline",
      "url": "https://...",
      "published": "YYYY-MM-DD, or null when it can't tell",
      "snippet": "two or three sentences of what the article says"
    }
  ]
}
```

A code fence or a sentence around the object is tolerated. A reply without an `articles` list gets
one more try, and then the company is put in `not_searched`. An entry without a title or without an `http` or `https` address is left out, and
so is one whose address takes more than 500 characters of JSON. A snippet is cut at 750.

It is the only source. The tests have one of their own, which finds the articles that a test gives it.

## What is not checked

- **`model-search` has never run against the real gateway.** Nothing live can be reached from where this was built, so
  the tests answer its request themselves. To confirm at the first real run: that the gateway has a model that searches
  the web, what its id is, and that it keeps to the JSON shape.
- **A model that can't search will still answer.** It then makes articles and addresses up. Check the first real run's
  addresses by hand, and name only a model that searches in `PARTNERSHIPS_NEWS_SEARCH_MODEL`.
- **The model in the tests is a stand-in**: the tests' server answers the classification calls. How well a real
  model scores articles has not been measured.
- **These model calls are recorded in full.** Each search and each classification is a span of the attempt that made
  it, with the messages and the reply: `GET /api/runs/<id>?trace=true`, for admins. The program that started the run
  reads its parameters and results, not this trace (`403`). They stay until the run is deleted.

## Limits

- 25 companies in a run, and 5 articles for each. A step's result must fit into what a run stores (256 Ki characters of
  JSON), whatever the articles' language; for more companies, start more runs, each with its own `idempotencyKey`.
- The articles are judged one at a time. `collect` gets 10 minutes for an attempt and `classify` 15, and what an attempt
  finished is not done again.
- Only this run's articles are compared. Runs whose `since` overlap deliver the same event twice: the caller keeps
  what it has by `url`.

## The files

```
partnerships_news/
├── __init__.py        registers the workflow
├── pipeline.py        the workflow: its steps, in order, and who may start it
├── parameters.py      what a run is started with, checked
├── config.py          the environment variables
├── tuning.yaml        the score to keep, articles per company, days back
├── tuning.py          their schema
├── event_types.yaml   the event types: the one list
├── event_types.py     their schema
├── asking.py          a question to a model, with one more try
├── tasks/             what the steps do: collect, dedup, classify, deliver
├── sources/           where the articles come from: the interface, model-search
└── checks/            what must hold before an article or a model's reply counts
```

The tests are with the server's, in
[`apps/agent-chat/tests/test_partnerships_news.py`](../../apps/agent-chat/tests/test_partnerships_news.py), and run with
`uv run pytest` there. They load this folder as the server does and call nothing outside.
