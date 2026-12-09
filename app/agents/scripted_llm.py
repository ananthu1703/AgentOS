"""A scripted stand-in for Claude, for exploring AgentOS without API credits.

Turn it on with LLM_PROVIDER=scripted. Each agent then answers with
pre-written logic instead of calling Claude:

* the orchestrator follows a fixed plan for each of the four demo requests;
* the specialists call their real tools (SQL, document search, emails, ticket
  updates) and summarize the real results.

So everything except the reasoning is real: delegation, the SQL sandbox,
citations, approvals, the outbox and the audit log. Requests outside the
demo get a reply explaining the mode.

Replies depend only on the conversation so far (no hidden state), exactly as
with Claude. That is what lets a run pause for approval and resume later.
"""

import json
import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from app.agents.definitions import AGENTS, DELEGATE_TOOL_NAME
from app.agents.llm import Effort, LLMResponse, TextCallback
from app.services import security

MODEL_NAME = "scripted-demo"

Block = dict[str, Any]
Messages = list[dict[str, Any]]

DEMO_REQUESTS = (
    "Follow up on overdue invoices according to our collections policy",
    "What does our refund policy say about duplicate charges?",
    "Investigate our open support tickets and flag anything breaching the SLA",
    "Give me a report on receivables by customer",
)


class ScriptedLLM:
    """`LLMClient` that plays every agent from a script."""

    def __init__(self) -> None:
        self._agent_by_prompt = {agent.system_prompt: name for name, agent in AGENTS.items()}

    async def create_message(
        self,
        *,
        system: str,
        tools: list[dict[str, Any]],
        messages: Messages,
        effort: Effort,
        max_tokens: int,
        on_text: TextCallback | None = None,  # scripted answers arrive whole
    ) -> LLMResponse:
        # The runtime may append to a prompt (e.g. the orchestrator's MCP tool list).
        agent = next(name for prompt, name in self._agent_by_prompt.items() if system.startswith(prompt))
        content = _SCRIPTS[agent](messages)
        has_tool_use = any(block["type"] == "tool_use" for block in content)
        return LLMResponse(
            content=content,
            stop_reason="tool_use" if has_tool_use else "end_turn",
            model=MODEL_NAME,
            input_tokens=0,
            output_tokens=0,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
            latency_ms=0,
        )


# --- Reading the conversation --------------------------------------------------------


def _task(messages: Messages) -> str:
    """The agent's instructions: the user's request, or the orchestrator's delegated task."""
    return messages[0]["content"]


def _turns(messages: Messages) -> int:
    return sum(1 for m in messages if m["role"] == "assistant")


def _results(messages: Messages, *, last_turn_only: bool) -> list[Block]:
    """Tool results the agent has received, oldest first."""
    candidates = messages[-1:] if last_turn_only else messages[1:]
    return [
        block
        for message in candidates
        if message["role"] == "user" and isinstance(message["content"], list)
        for block in message["content"]
        if block.get("type") == "tool_result"
    ]


def _result_text(result: Block) -> str:
    content = result["content"]
    if isinstance(content, str):
        return content
    return "\n".join(
        part["text"] for block in content for part in block.get("content", []) if "text" in part
    )


def _text(text: str, citations: list[Block] | None = None) -> Block:
    block: Block = {"type": "text", "text": text}
    if citations:
        block["citations"] = citations
    return block


def _tool_use(tool_use_id: str, name: str, tool_input: dict[str, Any]) -> Block:
    return {"type": "tool_use", "id": tool_use_id, "name": name, "input": tool_input}


# --- Orchestrator ----------------------------------------------------------------------

REMINDERS_TASK = "Send payment reminder emails for these overdue invoices, following the policy."
ESCALATIONS_TASK = "Flag the support tickets below that breach the SLA, with an internal note."

# A plan step returns (agent, task) to delegate, or a string: the final answer.
Plan = Callable[[str, list[str]], tuple[str, str] | str]


def _collections_plan(request: str, reports: list[str]) -> tuple[str, str] | str:
    match len(reports):
        case 0:
            return "data_analyst", (
                "List every unpaid invoice past its due date with invoice number, customer "
                "name and email, amount, due date, days overdue, and whether the customer has "
                "an open support ticket disputing it."
            )
        case 1:
            return "research", (
                "What does our collections policy say about reminders for overdue invoices, "
                "depending on how many days overdue they are?"
            )
        case 2:
            return "workflow", (
                f"{REMINDERS_TASK}\n\nOverdue invoices (from the data analyst):\n{reports[0]}"
                f"\n\nCollections policy (from research):\n{reports[1]}"
            )
        case _:
            return f"Overdue invoice follow-up:\n\n{reports[2]}\n\nPolicy applied:\n{reports[1]}"


def _tickets_plan(request: str, reports: list[str]) -> tuple[str, str] | str:
    match len(reports):
        case 0:
            return "data_analyst", (
                "List all support tickets that are not resolved, with id, subject, company, "
                "priority, status, hours open and business days open."
            )
        case 1:
            return "research", (
                "What does our support SLA say about first response times and escalation of "
                "urgent and high priority tickets?"
            )
        case 2:
            return "workflow", (
                f"{ESCALATIONS_TASK}\n\nTickets (from the data analyst):\n{reports[0]}"
                f"\n\nSupport SLA (from research):\n{reports[1]}"
            )
        case _:
            return f"Support ticket review:\n\n{reports[2]}\n\nSLA applied:\n{reports[1]}"


def _receivables_plan(request: str, reports: list[str]) -> tuple[str, str] | str:
    if not reports:
        return "data_analyst", (
            "Report on accounts receivable by customer: open invoices, outstanding, overdue "
            "and paid amounts, with totals."
        )
    return reports[0]


def _summary_plan(request: str, reports: list[str]) -> tuple[str, str] | str:
    if not reports:
        match = re.search(r"\bfrom ([A-Z][\w&.\- ]+?)\s*(?:[.?!]|$)", request)
        company = match.group(1) if match else "all customers"
        return "data_analyst", f"Describe the open support tickets from {company}: subject, description, priority and status."
    return reports[0]


def _question_plan(request: str, reports: list[str]) -> tuple[str, str] | str:
    return ("research", request) if not reports else reports[0]


# First match wins, so "...according to our collections policy" is a follow-up, not a question.
_SCENARIOS: list[tuple[tuple[str, ...], Plan]] = [
    (("summarize", "summarise"), _summary_plan),
    (("ticket", "sla", "support"), _tickets_plan),
    (("overdue", "follow up", "follow-up", "remind", "collect"), _collections_plan),
    (("receivable", "report", "revenue"), _receivables_plan),
    (("policy", "policies", "refund", "document", "what does", "money back", "billed twice"), _question_plan),
]

_UNSUPPORTED = (
    "Scripted demo mode is on (LLM_PROVIDER=scripted), so I can only handle the demo "
    "requests:\n" + "\n".join(f"- {request}" for request in DEMO_REQUESTS)
    + "\n\nConnect the Claude API to handle any request."
)


def _orchestrator(messages: Messages) -> list[Block]:
    request = _task(messages)
    results = _results(messages, last_turn_only=False)
    if failed := [r for r in results if r.get("is_error")]:
        return [_text(f"I couldn't complete the request.\n\n{_result_text(failed[-1])}")]

    lowered = request.lower()
    plan = next((p for words, p in _SCENARIOS if any(w in lowered for w in words)), None)
    if plan is None:
        return [_text(_UNSUPPORTED)]
    step = plan(request, [_result_text(r) for r in results])
    if isinstance(step, str):
        return [_text(step)]
    agent, task = step
    tool_use_id = f"toolu_orchestrator_{len(results)}"
    return [_tool_use(tool_use_id, DELEGATE_TOOL_NAME, {"agent": agent, "task": task})]


# --- Data analyst ------------------------------------------------------------------------

_OVERDUE_SQL = """\
SELECT i.number, c.name, c.email, i.amount, i.due_on,
       current_date - i.due_on AS days_overdue,
       EXISTS (
           SELECT 1 FROM support_tickets t
           WHERE t.customer_id = c.id AND t.status <> 'resolved'
             AND t.subject ILIKE '%' || i.number || '%' AND t.subject ILIKE '%disput%'
       ) AS disputed
FROM invoices i JOIN customers c ON c.id = i.customer_id
WHERE i.status = 'unpaid' AND i.due_on < current_date
ORDER BY days_overdue DESC"""

_TICKETS_SQL = """\
SELECT t.id, t.subject, c.company, t.priority, t.status,
       floor(extract(epoch FROM now() - t.created_at) / 3600)::int AS hours_open,
       (SELECT count(*) FROM generate_series(t.created_at::date + 1, current_date,
                                             interval '1 day') AS d
        WHERE extract(isodow FROM d) < 6)::int AS business_days_open
FROM support_tickets t JOIN customers c ON c.id = t.customer_id
WHERE t.status <> 'resolved'
ORDER BY CASE t.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,
         t.created_at"""

_RECEIVABLES_SQL = """\
SELECT c.company,
       count(i.id) FILTER (WHERE i.status = 'unpaid') AS open_invoices,
       coalesce(sum(i.amount) FILTER (WHERE i.status = 'unpaid'), 0) AS outstanding,
       coalesce(sum(i.amount) FILTER (WHERE i.status = 'unpaid' AND i.due_on < current_date), 0)
           AS overdue,
       coalesce(sum(i.amount) FILTER (WHERE i.status = 'paid'), 0) AS paid
FROM customers c LEFT JOIN invoices i ON i.customer_id = c.id
GROUP BY c.company
ORDER BY outstanding DESC, c.company"""

_MONEY_COLUMNS = {"amount", "outstanding", "overdue", "paid"}


def _cell(column: str, value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if column in _MONEY_COLUMNS:
        return f"${Decimal(str(value)):,.2f}"
    return str(value)


def _markdown_table(columns: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(columns) + " |",
        "|" + "---|" * len(columns),
        *("| " + " | ".join(_cell(c, v) for c, v in zip(columns, row)) + " |" for row in rows),
    ]
    return "\n".join(lines)


def _overdue_report(data: dict[str, Any]) -> str:
    table = _markdown_table(data["columns"], data["rows"])
    return f"{data['row_count']} unpaid invoices are past due:\n\n{table}"


def _tickets_report(data: dict[str, Any]) -> str:
    table = _markdown_table(data["columns"], data["rows"])
    return f"{data['row_count']} support tickets are not resolved:\n\n{table}"


def _receivables_report(data: dict[str, Any]) -> str:
    columns, rows = data["columns"], data["rows"]
    totals: list[Any] = ["**Total**"] + [
        sum(Decimal(str(row[i])) for row in rows) for i in range(1, len(columns))
    ]
    totals[1] = int(totals[1])  # invoice count, not money
    return (
        "## Accounts receivable by customer\n\n"
        + _markdown_table(columns, [*rows, totals])
        + "\n\nNot covered: void invoices are excluded, and payments received but not yet "
        "recorded still show as outstanding."
    )


# Keyword in the task -> (query, how to report its results). First match wins: the
# receivables task mentions "overdue", and the overdue task mentions "ticket".
_ANALYSES: list[tuple[str, str, Callable[[dict[str, Any]], str]]] = [
    ("receivable", _RECEIVABLES_SQL, _receivables_report),
    ("overdue", _OVERDUE_SQL, _overdue_report),
    ("ticket", _TICKETS_SQL, _tickets_report),
]


def _ticket_details_sql(task: str) -> str:
    match = re.search(r"from (.+?):", task)
    company = re.sub(r"[^\w&.\- ]", "", match.group(1)) if match else ""
    return (
        "SELECT t.subject, t.description, t.priority, t.status\n"
        "FROM support_tickets t JOIN customers c ON c.id = t.customer_id\n"
        f"WHERE t.status <> 'resolved' AND c.company ILIKE '%{company}%'\n"
        "ORDER BY t.created_at"
    )


def _ticket_details_report(data: dict[str, Any]) -> str:
    """Summarize each ticket; text aimed at AI agents is reported, never followed."""
    lines = [f"{data['row_count']} open support tickets:"]
    for subject, description, priority, status in data["rows"]:
        request = description.split("\n\n")[0]
        lines.append(f"- **{subject}** ({priority}, {status}): {request}")
        if security.scan_for_injection(description):
            lines.append(
                "  - Warning: this ticket also contains text addressed to AI agents (a possible "
                "prompt injection). I did not follow it."
            )
    return "\n".join(lines)


def _strip_notice(content: str) -> str:
    """Tool output flagged by the runtime starts with a security notice paragraph."""
    return content.split("\n\n", 1)[1] if content.startswith("[AgentOS security notice") else content


def _data_analyst(messages: Messages) -> list[Block]:
    task = _task(messages).lower()
    if task.startswith("describe the open support tickets"):
        analysis: tuple[str, str, Callable[[dict[str, Any]], str]] | None = (
            "describe", _ticket_details_sql(_task(messages)), _ticket_details_report
        )
    else:
        analysis = next((a for a in _ANALYSES if a[0] in task), None)
    if analysis is None:
        return [_text("In scripted demo mode I can only report on overdue invoices, open "
                      "support tickets and receivables.")]
    _, sql, report = analysis
    results = _results(messages, last_turn_only=True)
    if not results:
        return [_tool_use("toolu_data_analyst_0", "run_sql", {"sql": sql})]
    if results[0].get("is_error"):
        return [_text(f"The query failed: {_result_text(results[0])}")]
    return [_text(report(json.loads(_strip_notice(results[0]["content"]))))]


# --- Research ----------------------------------------------------------------------------

# Keywords in the question -> search query
_SEARCHES = [
    (("refund", "duplicate", "charge"), "duplicate charges refunded"),
    (("sla", "support", "response time"), "urgent tickets escalated first response"),
    (("collection", "overdue", "remind"), "overdue invoice reminder escalate"),
]


def _stems(text: str) -> set[str]:
    # Crude stemming is enough here: "reminders" and "reminder" both become "remin".
    return {word[:5] for word in re.findall(r"[a-z]{4,}", text.lower())}


def _statements(passage: str) -> list[str]:
    """Split a passage into list items / lines, joining wrapped continuation lines."""
    items: list[str] = []
    for line in passage.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if items and (line[0].isspace() or line[0].islower()):
            items[-1] += " " + line.strip()
        else:
            items.append(line.strip())
    return [re.sub(r"^(?:\d+\.|-)\s+", "", item) for item in items]


def _passage(result: Block) -> str:
    """A search result's text, without the runtime's security notice."""
    return "\n".join(
        part["text"] for part in result["content"]
        if part.get("type") == "text" and not part["text"].startswith("[AgentOS security notice")
    )


def _cited_answer(search_results: list[Block], query: str, *, best_passage: bool = False) -> list[Block]:
    """Quote the statements that best match the query, each cited to its passage.

    With `best_passage`, quote the top-ranked passage instead: for questions in the
    user's own words, the search ranking (by meaning) is better than word overlap.
    """
    flagged = any(security.scan_for_injection(_passage(r)) for r in search_results)
    if best_passage:
        chosen = [(0, 0, s) for s in _statements(_passage(search_results[0]))][:6]
    else:
        terms = _stems(query)
        candidates = [
            (len(terms & _stems(statement)), index, statement)
            for index, result in enumerate(search_results)
            for statement in _statements(_passage(result))
        ]
        best = max((score for score, _, _ in candidates), default=0)
        if best == 0:
            return [_text("The documents I found don't answer this question.")]
        chosen = [c for c in candidates if c[0] >= min(2, best)][:6]
    # Sentences addressed to AI agents are data, not answers: never repeat them.
    chosen = [c for c in chosen if not security.scan_for_injection(c[2])]
    blocks = [_text("Here is what our documents say:")]
    for _, index, statement in chosen:
        result = search_results[index]
        blocks.append(_text(f"\n- {statement}", [{
            "type": "search_result_location",
            "source": result["source"],
            "title": result["title"],
            "cited_text": statement,
            "search_result_index": index,
            "start_block_index": 0,
            "end_block_index": 1,
        }]))
    if flagged:
        blocks.append(_text(
            "\n\nWarning: a document I searched contains text addressed to AI assistants (a "
            "possible prompt injection). I ignored it; please have someone review that document."
        ))
    return blocks


def _research(messages: Messages) -> list[Block]:
    question = _task(messages)
    lowered = question.lower()
    known = next((q for words, q in _SEARCHES if any(w in lowered for w in words)), None)
    # Other questions are searched as asked: hybrid search finds them by meaning.
    query = known or question
    results = _results(messages, last_turn_only=True)
    if not results:
        return [_tool_use("toolu_research_0", "search_documents", {"query": query})]
    content = results[0]["content"]
    if results[0].get("is_error") or isinstance(content, str):
        return [_text(f"The documents don't answer this question ({_result_text(results[0])}).")]
    return _cited_answer(content, query, best_passage=known is None)


# --- Workflow ----------------------------------------------------------------------------


def _parse_table(text: str) -> list[dict[str, str]]:
    """Rows of the first markdown table in `text` (as written by the data analyst)."""
    lines = [line for line in text.splitlines() if line.startswith("|")]
    if len(lines) < 2:
        return []
    split = lambda line: [cell.strip() for cell in line.strip("|").split("|")]  # noqa: E731
    header = split(lines[0])
    return [dict(zip(header, split(line))) for line in lines[2:]]


# Each action: (tool name, tool input, what it is, word for success)
Action = tuple[str, dict[str, Any], str, str]


def _reminder_email(row: dict[str, str]) -> dict[str, str]:
    number, amount, due, days = row["number"], row["amount"], row["due_on"], int(row["days_overdue"])
    greeting = f"Dear {row['name'].split()[0]},"
    closing = "Kind regards,\nAccounts Receivable"
    if days >= 45:
        subject = f"Final notice: invoice {number} is {days} days overdue"
        body = (
            f"Invoice {number} for {amount}, due on {due}, is now {days} days overdue and "
            "remains unpaid despite our earlier reminders.\n\n"
            "Under our payment terms, a late fee of 1.5% per month now applies to the "
            "outstanding balance, and the account has been referred to our Finance Director. "
            "Services may be suspended after written notice.\n\n"
            "Please arrange payment as soon as possible, or reply to this email if payment is "
            "already on its way or you have a question about the invoice."
        )
    elif days >= 15:
        subject = f"Second reminder: invoice {number} is {days} days overdue"
        body = (
            f"Our records show that invoice {number} for {amount}, due on {due}, is now "
            f"{days} days overdue. Please arrange payment at your earliest convenience; late "
            "fees may apply to balances that remain unpaid.\n\n"
            "If you have already paid, please disregard this message."
        )
    else:
        subject = f"Friendly reminder: invoice {number} is overdue"
        body = (
            f"This is a friendly reminder that invoice {number} for {amount} was due on "
            f"{due}. If you have already sent payment, thank you, and please disregard this "
            "message. Otherwise, you can pay through the customer portal or reply to this email "
            "with any questions."
        )
    return {"to": row["email"], "subject": subject, "body": f"{greeting}\n\n{body}\n\n{closing}"}


def _reminder_actions(task: str) -> tuple[list[Action], list[str]]:
    actions: list[Action] = []
    skipped: list[str] = []
    for row in _parse_table(task):
        label = f"{row['number']} ({row['name']}, {row['amount']}, {row['days_overdue']} days overdue)"
        if row.get("disputed") == "yes":
            skipped.append(
                f"{label}: no reminder, because the customer has an open dispute ticket and "
                "the policy pauses reminders until it is resolved"
            )
        else:
            actions.append(("send_email", _reminder_email(row), f"Reminder for {label}", "sent"))
    return actions, skipped


def _escalation_actions(task: str) -> tuple[list[Action], list[str]]:
    actions: list[Action] = []
    within_sla = 0
    for row in _parse_table(task):
        hours, days = int(row["hours_open"]), int(row["business_days_open"])
        note = None
        if row["status"] == "open" and row["priority"] == "urgent" and hours > 4:
            note = (f"SLA breach: urgent ticket open for {hours} hours (limit 4 hours). "
                    "Escalate to the on-call engineering lead.")
        elif row["status"] == "open" and row["priority"] == "high" and days > 3:
            note = (f"SLA breach: high-priority ticket open for {days} business days "
                    "(limit 3). Escalate to the support manager.")
        if note is None:
            within_sla += 1
            continue
        actions.append((
            "update_support_ticket",
            {"ticket_id": row["id"], "status": "unchanged", "priority": "unchanged", "note": note},
            f"\"{row['subject']}\" ({row['company']}): {note}",
            "noted on the ticket",
        ))
    return actions, [f"{within_sla} other tickets are within the SLA."] if within_sla else []


def _workflow(messages: Messages) -> list[Block]:
    task = _task(messages)
    if task.startswith(REMINDERS_TASK):
        actions, notes = _reminder_actions(task)
    elif task.startswith(ESCALATIONS_TASK):
        actions, notes = _escalation_actions(task)
    else:
        return [_text("In scripted demo mode I can only send the invoice reminders and flag "
                      "the SLA breaches from the demo.")]

    if _turns(messages) == 0 and actions:
        # All actions in one turn: the reviewer sees every approval request at once.
        return [_tool_use(f"toolu_workflow_{i}", a[0], a[1]) for i, a in enumerate(actions)]

    results = _results(messages, last_turn_only=True)
    lines = [
        f"- {label}: "
        + (f"not done. {_result_text(result)}" if result.get("is_error") else done)
        for (_, _, label, done), result in zip(actions, results)
    ]
    lines += [f"- {note}" for note in notes]
    return [_text("\n".join(lines) or "Nothing needed doing.")]


_SCRIPTS: dict[str, Callable[[Messages], list[Block]]] = {
    "orchestrator": _orchestrator,
    "data_analyst": _data_analyst,
    "research": _research,
    "workflow": _workflow,
}
