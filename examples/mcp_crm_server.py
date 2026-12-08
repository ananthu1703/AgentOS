"""A small demo CRM, served as an MCP server, to try AgentOS integrations.

Run it, then connect it in AgentOS under Settings → Integrations:

    uv run python examples/mcp_crm_server.py
    # name: crm   URL: http://127.0.0.1:8765/mcp

The Workflow agent then gets two tools: mcp__crm__get_account_notes (marked
read-only) and mcp__crm__log_activity (a write). Data matches the demo data (POST /api/v1/demo/seed)
and lives in memory: logged activities are lost when the server stops.
"""

from datetime import UTC, datetime

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

server = MCPServer("Demo CRM")

ACCOUNTS: dict[str, dict[str, object]] = {
    "northwind traders": {
        "contact": "Priya Raman",
        "account_manager": "Sam Ortiz",
        "notes": ["Prefers email over calls.", "Usually pays late, but always pays."],
    },
    "contoso ltd": {
        "contact": "Marcus Lee",
        "account_manager": "Jo Park",
        "notes": ["Disputes INV-1002: billed for 20 seats, only 15 activated.", "Renewal due in March."],
    },
    "fabrikam inc": {
        "contact": "Elena Rossi",
        "account_manager": "Sam Ortiz",
        "notes": ["Asked about a payment plan for INV-1004 (cash-flow issue)."],
    },
    "adventure works": {
        "contact": "Tom Becker",
        "account_manager": "Jo Park",
        "notes": ["12 new users blocked by the SSO issue; escalated by their IT lead."],
    },
    "tailspin toys": {
        "contact": "Aisha Khan",
        "account_manager": "Ravi Menon",
        "notes": ["Interested in Slack notifications."],
    },
    "woodgrove bank": {
        "contact": "David Kim",
        "account_manager": "Ravi Menon",
        "notes": ["Duplicate March charge refunded; customer satisfied."],
    },
}


def _account(company: str) -> dict[str, object] | None:
    key = company.strip().lower()
    return ACCOUNTS.get(key) or next((a for name, a in ACCOUNTS.items() if key in name), None)


# Marked read-only, so AgentOS can run it without approval if the admin allows that.
@server.tool(annotations=ToolAnnotations(read_only_hint=True))
def get_account_notes(company: str) -> str:
    """Read a customer company's CRM record: contact, account manager and notes."""
    account = _account(company)
    if account is None:
        return f"No CRM account found for '{company}'. Known accounts: " + ", ".join(
            name.title() for name in ACCOUNTS
        )
    notes = "\n".join(f"- {note}" for note in account["notes"])  # type: ignore[union-attr]
    return f"Contact: {account['contact']}\nAccount manager: {account['account_manager']}\nNotes:\n{notes}"


@server.tool(annotations=ToolAnnotations(read_only_hint=False))
def log_activity(company: str, summary: str) -> str:
    """Log an activity (call, email, meeting) on a customer company's CRM account."""
    account = _account(company)
    if account is None:
        return f"No CRM account found for '{company}'; nothing was logged."
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    account["notes"].append(f"{stamp}: {summary}")  # type: ignore[union-attr]
    return f"Logged on {company} at {stamp}: {summary}"


if __name__ == "__main__":
    server.run(transport="streamable-http", host="127.0.0.1", port=8765)
