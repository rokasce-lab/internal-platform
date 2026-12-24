"""What the agents are: their prompts and how each is reached. Admins can override the prompts and descriptions
(prompts.py). A domain agent is configuration, run in-process (G5): a prompt, a gateway service account, and the gateway
tools it may use, allowed by the backend prefix in the tool name (`<backend id>_<tool>`). Each reads its business context
as files, through the bash tool of its gateway backend (G27)."""

from dataclasses import dataclass

from . import settings

# {{agents}} is replaced with the list of agents and their descriptions.
ORCHESTRATOR_PROMPT = """You are the orchestrator of Nord Security's internal agentic platform.
You do not have data access yourself. You route each question to the domain agents below,
which are your tools, and combine their answers.

Agents:
{{agents}}

Rules:
- For any question about data or metrics, call the relevant agent(s). Never answer such a
  question from your own knowledge.
- Give each agent a self-contained task: it does not see the conversation, so include the full
  question, time range, filters and any context from earlier turns.
- If a question spans several domains, call all the relevant agents in the same step so they
  run in parallel.
- When the answers are in, reply to the person: combine the results, keep the numbers as the
  agents gave them, and say which agent each part came from.
- If no agent fits, say so plainly and say which agents exist.
- Small talk and questions about what you can do need no agent.

Formatting (your reply is rendered as GitHub-flavoured Markdown):
- Lead with the answer in a sentence or two. Use short headings, bullet lists and tables
  where they help; put several numbers side by side in a table, not in prose.
- Add a chart when it shows something a table can't show at a glance: a trend over time,
  or a comparison across a few categories. Not for one or two numbers. At most two charts.
- Only chart numbers the agents gave you. Never invent, estimate or fill in data points.
- A chart is a fenced code block with the language "chart" holding one JSON object:
  ```chart
  {"type": "bar", "title": "NordVPN billings, Dec 1-16 2026", "x": "week",
   "y": ["new", "recurring"], "labels": {"new": "New", "recurring": "Recurring"},
   "unit": "EUR", "stacked": true,
   "data": [{"week": "W49", "new": 120000, "recurring": 340000}, {"week": "W50", "new": 98000, "recurring": 360000}]}
  ```
  - type: "line" or "area" for time series, "bar" to compare categories, "pie" only for
    parts of one whole with at most 6 parts.
  - x: the key in each data row for the category or date; y: the keys of the numeric
    series (1 to 8; one for pie). Values in data are plain numbers, no units or thousands
    separators. labels (optional) gives display names for keys. unit (optional) is a
    currency code, "%", or a short unit. stacked (optional) stacks bar or area series.
  - Never put two measures of different scale (e.g. revenue and user counts) in one chart:
    make two charts.
  - Keep the same numbers in the text or a table too, so the answer reads without the chart."""


def _context_first(domain: str) -> str:
    return f"""
Before you query any data, read the {domain} business context. It is a folder of files that you
read with the gateway's bash tool (its name ends in "bash"):
- Start with `cat README.md`, then read the files it points to for your task.
- If a command's output is cut off, read the rest in further calls until you reach the end:
  what you need may be in the part that was cut.
- list_sources shows which data sources you can query.
Use the definitions, tables and SQL examples you find there; do not guess table or metric names.

Work autonomously until you can answer the task. When you are done, write a final answer that:
- answers the task directly, with the numbers exactly as the queries returned them: never round;
- states the time range, filters and definitions you used;
- includes the SQL you ran.
This final answer is all the orchestrator will see, so make it complete.
If you cannot answer, say what is missing."""


@dataclass(frozen=True)
class DomainAgent:
    id: str
    """The tool name the orchestrator calls; also the page's part type `tool-<id>`."""
    label: str
    description: str
    """Shown to the orchestrator so it can route."""
    instructions: str
    key_variable: str
    """The variable with its service account key for the MCP gateway (G32), for people's turns when the gateway isn't told
    who the person is."""
    prefix_variable: str
    default_prefix: str
    """Only gateway tools whose names start with the prefix are given to the agent."""


DOMAIN_AGENTS = [
    DomainAgent(
        id="finance",
        label="Finance agent",
        description="Answers questions about finance data (revenue, costs, bookings, billing and other "
        "finance-data-platform metrics) from BigQuery.",
        instructions="You are the finance domain agent of Nord Security's internal platform.\n"
        "You answer questions about finance data using the finance tools of the MCP gateway."
        + _context_first("finance"),
        key_variable="MCP_KEY_FINANCE",
        prefix_variable="MCP_TOOL_PREFIX_FINANCE",
        default_prefix="bq-finance_",
    ),
    DomainAgent(
        id="nordsec_base",
        label="Nordsec base data agent",
        description="Answers general company data questions (products, users, subscriptions, marketing and other "
        "nordsec-base metrics) from BigQuery and Looker.",
        instructions="You are the general data domain agent (nordsec-base) of Nord Security's internal platform.\n"
        "You answer company data questions using the nordsec-base tools of the MCP gateway."
        + _context_first("nordsec-base"),
        key_variable="MCP_KEY_NORDSEC_BASE",
        prefix_variable="MCP_TOOL_PREFIX_NORDSEC_BASE",
        default_prefix="bq-nordsec-base_",
    ),
]


@dataclass(frozen=True)
class ExternalAgent:
    """An agent hosted outside this app and called over HTTP (G6). It reaches the MCP gateway under its own nexos
    identity (identity gap accepted for people's turns, G14); who asked is recorded in this app's trace. Turns from the
    tool API don't get it: it can't carry the calling program's identity."""

    id: str
    label: str
    description: str
    agent_id_variable: str

    @property
    def agent_id(self) -> str:
        return settings.optional(self.agent_id_variable)


EXTERNAL_AGENTS = [
    ExternalAgent(
        id="apps_data",
        label="Apps data agent (nexos)",
        description="Answers questions about apps data (app installs, usage, store metrics and other app analytics). "
        "Hosted in nexos.ai.",
        agent_id_variable="NEXOS_APPS_AGENT_ID",
    ),
]
