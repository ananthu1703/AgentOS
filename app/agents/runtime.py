"""Executes agent runs: the Claude tool-use loop, delegation and approval pauses.

How a run executes
------------------
Every agent conversation lives in an `AgentInvocation` row, and every step is
committed before the next one starts. The loop reads the conversation's last
message and decides what to do:

* last message is from the user (or holds tool results)  -> ask Claude
* last message is Claude's, with tool_use blocks          -> run those tools
* last message is Claude's, without tool_use blocks       -> the agent is done

Because the next step depends only on what is stored, the same code both
starts a run and resumes it after a human approves or rejects a tool call: it
simply re-enters the loop. Tool calls already finished are not re-run; their
stored result is reused.

Delegation is a tool call too: the orchestrator's `delegate_to_agent` call
creates a child invocation and runs it, so an approval pause deep inside a
specialist pauses the whole run and resumes it from the same place.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app import observability
from app.agents.definitions import (
    AGENTS,
    DELEGATE_TOOL_API,
    DELEGATE_TOOL_NAME,
    AgentDefinition,
    DelegateInput,
)
from app.agents.llm import LLMClient, LLMConfigurationError, LLMProviderError, compute_cost_usd
from app.agents.tools import Tool, ToolContext, ToolError
from app.agents.tools.mcp import load_mcp_tools
from app.config import get_settings
from app.models import (
    ActorType,
    AgentInvocation,
    AgentRun,
    InvocationStatus,
    LLMCall,
    RunStatus,
    ToolCall,
    ToolCallStatus,
)
from app.services import audit_service, run_events, security

logger = logging.getLogger(__name__)

MAX_TOKENS = 16000


class AwaitingApproval(Exception):
    """Raised to unwind the loop when a tool call needs a human decision."""


class AgentError(Exception):
    """The agent could not finish (refusal, turn limit, ...)."""


@dataclass
class _RunContext:
    session: AsyncSession
    llm: LLMClient
    run: AgentRun
    # MCP tools are fetched once per execution (not per turn): the tool list
    # must stay stable within a conversation, and it keeps the prompt cache warm.
    mcp_tools: dict[str, Tool] | None = field(default=None)


async def _mcp_tools(ctx: _RunContext) -> dict[str, Tool]:
    if ctx.mcp_tools is None:
        ctx.mcp_tools = await load_mcp_tools(ctx.session, ctx.run.organization_id)
    return ctx.mcp_tools


async def _tools_for(ctx: _RunContext, agent: AgentDefinition) -> dict[str, Tool]:
    if not agent.uses_mcp_tools:
        return agent.tools
    return {**agent.tools, **await _mcp_tools(ctx)}


async def _system_prompt(ctx: _RunContext, agent: AgentDefinition) -> str:
    """The agent's prompt; the orchestrator's also lists the organization's MCP tools.

    Without that list the orchestrator only knows workflow "uses connected tools",
    so it can't tell that e.g. "CRM notes" belong to workflow, not data_analyst.
    """
    if not agent.can_delegate:
        return agent.system_prompt
    connected = await _mcp_tools(ctx)
    if not connected:
        return agent.system_prompt
    lines = "\n".join(
        f"- {tool.name}: {next(iter(tool.description.splitlines()), '')}" for tool in connected.values()
    )
    return (
        f"{agent.system_prompt}\n\n"
        "Connected external systems (MCP). Only the workflow agent can use these tools, so "
        f"delegate anything that needs them to workflow:\n{lines}"
    )


def _tool_definitions(agent: AgentDefinition, tools: dict[str, Tool]) -> list[dict[str, Any]]:
    """Tool definitions sent to Claude, in a stable order (for prompt caching)."""
    definitions = [tool.to_api() for tool in tools.values()]
    if agent.can_delegate:
        definitions.append(DELEGATE_TOOL_API)
    return definitions


async def execute_run(
    run_id: UUID, session_factory: async_sessionmaker[AsyncSession], llm: LLMClient
) -> None:
    """Start or resume a run. Safe to call for any run: it only acts on QUEUED runs."""
    async with session_factory() as session:
        run = await _claim_run(session, run_id)
        if run is None:
            return
        await run_events.publish(session.bind, run_id, "status", status=RunStatus.RUNNING)  # type: ignore[arg-type]
        with observability.run_span("agent_run", "run", run, **{"agentos.run.request": run.request[:300]}) as span:
            outcome = await _execute(session, run, llm)
            span.set_attribute("agentos.run.outcome", outcome)
            if outcome == "failed":
                span.set_status(Status(StatusCode.ERROR, "run failed"))


async def _execute(session: AsyncSession, run: AgentRun, llm: LLMClient) -> str:
    """The run loop of one execution. Returns how it ended: completed, failed or paused."""
    run_id = run.id
    while True:
        ctx = _RunContext(session=session, llm=llm, run=run)
        try:
            root = await _get_or_create_root(ctx)
            result = await _run_invocation(ctx, root)
        except AwaitingApproval:
            if await _pause_run(session, run):
                await run_events.publish(session.bind, run_id, "status", status=RunStatus.AWAITING_APPROVAL)  # type: ignore[arg-type]
                return "paused"
            # Every pending call was decided while this execution was busy
            # (the run wasn't paused then, so nobody resumed it): carry on,
            # with fresh copies of the rows other sessions changed.
            session.expunge_all()
            run = await session.get_one(AgentRun, run_id)
            continue
        except Exception as exc:
            logger.exception("Agent run %s failed", run_id)
            await session.rollback()
            await _finish_run(session, run_id, RunStatus.FAILED, error=_describe(exc))
            return "failed"
        await _finish_run(session, run_id, RunStatus.COMPLETED, result=result)
        return "completed"


async def _pause_run(session: AsyncSession, run: AgentRun) -> bool:
    """Mark the run as waiting for humans, unless nothing is left to decide.

    Locks the run row, like `run_service.decide_tool_call` does: a decision
    either commits first (and is seen here) or waits and then sees the run
    paused (and queues it). Either way the run can't stall or run twice.
    """
    await session.refresh(run, with_for_update=RUN_LOCK)
    pending = await session.exec(
        select(ToolCall.id)
        .where(ToolCall.run_id == run.id, ToolCall.status == ToolCallStatus.PENDING_APPROVAL)
        .limit(1)
    )
    if pending.first() is None:
        await session.rollback()
        return False
    run.status = RunStatus.AWAITING_APPROVAL
    session.add(run)
    await session.commit()
    return True


# Locks on a run row are FOR NO KEY UPDATE, not FOR UPDATE: we only change its status.
# Inserting rows that reference a run (trace spans, from the exporter's thread) takes a
# KEY SHARE lock on it, which FOR UPDATE conflicts with, and the claim's SKIP LOCKED
# would then skip the run, leaving it queued forever.
RUN_LOCK = {"key_share": True}


async def _claim_run(session: AsyncSession, run_id: UUID) -> AgentRun | None:
    # Row lock + status check: if two resumes race, only one proceeds.
    result = await session.exec(
        select(AgentRun).where(AgentRun.id == run_id).with_for_update(skip_locked=True, **RUN_LOCK)
    )
    run = result.first()
    if run is None or run.status != RunStatus.QUEUED:
        await session.rollback()
        return None
    run.status = RunStatus.RUNNING
    session.add(run)
    await session.commit()
    return run


async def _finish_run(
    session: AsyncSession,
    run_id: UUID,
    status: RunStatus,
    *,
    result: str | None = None,
    error: str | None = None,
) -> None:
    run = await session.get(AgentRun, run_id)
    assert run is not None
    run.status = status
    run.result = result
    run.error = error
    run.completed_at = datetime.now(UTC)
    session.add(run)
    audit_service.record_event(
        session,
        organization_id=run.organization_id,
        actor_type=ActorType.SYSTEM,
        actor_id=None,
        action=f"run.{status}",
        resource_type="agent_run",
        resource_id=run.id,
        details={"error": error} if error else {},
    )
    await session.commit()
    await run_events.publish(session.bind, run_id, "status", status=status)  # type: ignore[arg-type]


def _describe(exc: Exception) -> str:
    if isinstance(exc, AgentError | LLMConfigurationError | LLMProviderError):
        return str(exc)
    return f"Internal error while running agents ({type(exc).__name__})"


async def _get_or_create_root(ctx: _RunContext) -> AgentInvocation:
    result = await ctx.session.exec(
        select(AgentInvocation).where(
            AgentInvocation.run_id == ctx.run.id, AgentInvocation.parent_id.is_(None)  # type: ignore[union-attr]
        )
    )
    root = result.first()
    if root is None:
        root = AgentInvocation(
            run_id=ctx.run.id,
            agent_name="orchestrator",
            input=ctx.run.request,
            messages=[{"role": "user", "content": ctx.run.request}],
        )
        ctx.session.add(root)
        await ctx.session.commit()
    return root


async def _run_invocation(ctx: _RunContext, inv: AgentInvocation) -> str:
    """Drive one agent's conversation to its final answer (traced as invoke_agent)."""
    with observability.run_span(
        f"invoke_agent {inv.agent_name}",
        "agent",
        ctx.run,
        **{"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": inv.agent_name},
    ):
        return await _drive_invocation(ctx, inv)


async def _drive_invocation(ctx: _RunContext, inv: AgentInvocation) -> str:
    if inv.status == InvocationStatus.COMPLETED:
        return inv.result or ""
    agent = AGENTS[inv.agent_name]
    max_turns = get_settings().agent_max_turns

    while True:
        last = inv.messages[-1]

        if last["role"] == "assistant":
            tool_uses = [b for b in last["content"] if b.get("type") == "tool_use"]
            if not tool_uses:
                text = render_text_with_citations(last["content"])
                inv.status = InvocationStatus.COMPLETED
                inv.result = text
                ctx.session.add(inv)
                await ctx.session.commit()
                return text

            # All results go back in ONE user message (the API expects this).
            tools = await _tools_for(ctx, agent)
            results = []
            needs_approval = False
            for block in tool_uses:
                try:
                    results.append(await _handle_tool_use(ctx, inv, tools, block))
                except AwaitingApproval:
                    # Keep going, so every action Claude asked for in this turn
                    # is queued for review at once, not one per resume.
                    needs_approval = True
            if needs_approval:
                raise AwaitingApproval
            _append(inv, {"role": "user", "content": results})
            ctx.session.add(inv)
            await ctx.session.commit()
            continue

        turns = sum(1 for m in inv.messages if m["role"] == "assistant")
        if turns >= max_turns:
            raise AgentError(f"Agent '{agent.name}' exceeded {max_turns} turns")

        await _emit(ctx, "thinking", agent=agent.name)
        live_text = run_events.TextStream(ctx.session.bind, ctx.run.id, agent.name)  # type: ignore[arg-type]
        provider = get_settings().llm_provider
        with observability.run_span(
            f"chat {agent.name}",
            "llm",
            ctx.run,
            **{"gen_ai.operation.name": "chat", "gen_ai.provider.name": provider, "gen_ai.agent.name": agent.name},
        ) as span:
            response = await ctx.llm.create_message(
                system=await _system_prompt(ctx, agent),
                tools=_tool_definitions(agent, await _tools_for(ctx, agent)),
                messages=inv.messages,
                effort=agent.effort,
                max_tokens=MAX_TOKENS,
                on_text=live_text.write,
            )
            span.update_name(f"chat {response.model}")
            span.set_attributes({
                "gen_ai.response.model": response.model,
                "gen_ai.usage.input_tokens": response.input_tokens + response.cache_read_input_tokens,
                "gen_ai.usage.output_tokens": response.output_tokens,
                "gen_ai.response.finish_reasons": [response.stop_reason or ""],
                "agentos.llm.cached_input_tokens": response.cache_read_input_tokens,
                "agentos.llm.tool_calls": sum(1 for b in response.content if b.get("type") == "tool_use"),
            })
        await live_text.flush()
        ctx.session.add(
            LLMCall(
                organization_id=ctx.run.organization_id,
                run_id=ctx.run.id,
                invocation_id=inv.id,
                agent_name=agent.name,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                cache_creation_input_tokens=response.cache_creation_input_tokens,
                cache_read_input_tokens=response.cache_read_input_tokens,
                cost_usd=compute_cost_usd(response),
                latency_ms=response.latency_ms,
                stop_reason=response.stop_reason,
                request_id=response.request_id,
            )
        )
        if response.stop_reason == "refusal":
            await ctx.session.commit()  # keep the usage record
            category = response.refusal_category or "unspecified"
            raise AgentError(f"Agent '{agent.name}' declined the request ({category})")
        if response.stop_reason == "max_tokens":
            await ctx.session.commit()
            raise AgentError(f"Agent '{agent.name}' hit the output token limit")

        # The assistant turn is stored exactly as returned (thinking blocks
        # included): the API requires them to be passed back unchanged.
        _append(inv, {"role": "assistant", "content": response.content})
        ctx.session.add(inv)
        await ctx.session.commit()
        await _emit(ctx, "step", agent=agent.name)


def _append(inv: AgentInvocation, message: dict[str, Any]) -> None:
    # Assign a new list so SQLAlchemy detects the JSONB change.
    inv.messages = [*inv.messages, message]


async def _handle_tool_use(
    ctx: _RunContext, inv: AgentInvocation, tools: dict[str, Tool], block: dict[str, Any]
) -> dict[str, Any]:
    """Run one tool_use block (or reuse its stored outcome) and return a tool_result."""
    agent = AGENTS[inv.agent_name]
    name: str = block["name"]
    is_delegate = name == DELEGATE_TOOL_NAME and agent.can_delegate
    tool = tools.get(name)

    result = await ctx.session.exec(
        select(ToolCall).where(
            ToolCall.invocation_id == inv.id, ToolCall.tool_use_id == block["id"]
        )
    )
    call = result.first()
    is_new = call is None
    if call is None:
        # Input that could never be approved (an invalid address, an internal id in
        # a customer email, a duplicate) goes straight back to the agent to fix.
        problem = None
        if tool is not None and tool.requires_approval and tool.check is not None:
            try:
                await tool.check(_tool_context(ctx, inv, None), block.get("input") or {})
            except (ToolError, ValidationError) as exc:
                problem = str(exc)
        call = ToolCall(
            organization_id=ctx.run.organization_id,
            run_id=ctx.run.id,
            invocation_id=inv.id,
            tool_use_id=block["id"],
            agent_name=agent.name,
            tool_name=name,
            input=block.get("input") or {},
            requires_approval=bool(tool and tool.requires_approval),
            status=ToolCallStatus.APPROVED,
        )
        if tool is None and not is_delegate:
            call.status = ToolCallStatus.FAILED
            call.output = f"Unknown tool '{name}'"
        elif problem is not None:
            call.status = ToolCallStatus.FAILED
            call.output = f"Not sent for approval: {problem}"
        elif call.requires_approval:
            call.status = ToolCallStatus.PENDING_APPROVAL
        ctx.session.add(call)

    match call.status:
        case ToolCallStatus.PENDING_APPROVAL:
            await _request_approval(ctx, call, is_new=is_new)
        case ToolCallStatus.REJECTED:
            reason = f" Reason: {call.decision_comment}" if call.decision_comment else ""
            return _tool_result(block, f"A human reviewer rejected this action.{reason}", True)
        case ToolCallStatus.SUCCEEDED:
            return _tool_result(block, call.output_blocks or call.output or "", False)
        case ToolCallStatus.FAILED:
            return _tool_result(block, call.output or "Tool failed", True)
        case ToolCallStatus.EXECUTING if not is_delegate:
            # A previous attempt crashed mid-execution. Running it again could
            # duplicate a side effect, so report the unknown outcome instead.
            await _complete_call(ctx, inv, call, "Outcome unknown: execution was interrupted", False)
            return _tool_result(block, call.output or "", True)

    # APPROVED (or a delegation that is still in progress): execute.
    if call.status == ToolCallStatus.APPROVED:
        call.status = ToolCallStatus.EXECUTING
        ctx.session.add(call)
        await ctx.session.commit()

    with observability.run_span(
        f"execute_tool {name}",
        "tool",
        ctx.run,
        **{
            "gen_ai.operation.name": "execute_tool",
            "gen_ai.tool.name": name,
            "gen_ai.tool.call.id": block["id"],
            "gen_ai.agent.name": agent.name,
            "agentos.tool.approved_by_human": call.decided_by_id is not None,
        },
    ) as span:
        try:
            if is_delegate:
                output: str | list[dict[str, Any]] = await _delegate(ctx, inv, block)
            else:
                assert tool is not None
                output = await tool.handler(_tool_context(ctx, inv, call.decided_by_id), call.input)
                output = _screen_output(ctx, inv, call, output)
        except (ToolError, ValidationError, AgentError) as exc:
            span.set_status(Status(StatusCode.ERROR, str(exc)[:300]))
            await _complete_call(ctx, inv, call, str(exc), False)
            return _tool_result(block, str(exc), True)
        if call.security_flag:
            span.set_attribute("agentos.security.injection_suspected", True)

    await _complete_call(ctx, inv, call, output, True)
    return _tool_result(block, output, False)


async def _emit(ctx: _RunContext, event: str, **data: Any) -> None:
    """Tell anyone watching the run page what just happened (see run_events)."""
    await run_events.publish(ctx.session.bind, ctx.run.id, event, **data)  # type: ignore[arg-type]


def _origin(tool_name: str) -> str:
    if tool_name == "search_documents":
        return "a company document"
    if tool_name == "run_sql":
        return "the business database (e.g. a customer-written ticket)"
    if tool_name.startswith("mcp__"):
        return f"the external system '{tool_name.split('__')[1]}'"
    return f"the {tool_name} tool"


def _screen_output(
    ctx: _RunContext, inv: AgentInvocation, call: ToolCall, output: str | list[dict[str, Any]]
) -> str | list[dict[str, Any]]:
    """Scan what a tool returned for prompt injection before the agent reads it.

    Flagged content still reaches the agent (it may be what the user asked about),
    but marked as untrusted, and the finding is recorded and audited.
    """
    notice = security.SECURITY_NOTICE.format(origin=_origin(call.tool_name))
    if isinstance(output, str):
        found = security.scan_for_injection(output)
        screened: str | list[dict[str, Any]] = f"{notice}\n\n{output}" if found else output
    else:
        found, blocks = None, []
        for block in output:
            text = " ".join(c.get("text", "") for c in block.get("content", []) if c.get("type") == "text")
            if (hit := security.scan_for_injection(text)) is not None:
                found = found or hit
                block = {**block, "content": [{"type": "text", "text": notice}, *block.get("content", [])]}
            blocks.append(block)
        screened = blocks
    if found is None:
        return output
    call.security_flag = found
    audit_service.record_event(
        ctx.session,
        organization_id=ctx.run.organization_id,
        actor_type=ActorType.SYSTEM,
        actor_id=None,
        action="security.injection_detected",
        resource_type="tool_call",
        resource_id=call.id,
        details={"agent": inv.agent_name, "tool": call.tool_name, "run_id": str(ctx.run.id), "passage": found},
    )
    logger.warning("Possible prompt injection in %s output (run %s)", call.tool_name, ctx.run.id)
    return screened


def _tool_context(ctx: _RunContext, inv: AgentInvocation, approved_by_id: UUID | None) -> ToolContext:
    return ToolContext(
        session=ctx.session,
        engine=ctx.session.bind,  # type: ignore[arg-type]
        organization_id=ctx.run.organization_id,
        user_id=ctx.run.created_by_id,
        run_id=ctx.run.id,
        agent_name=inv.agent_name,
        invocation_id=inv.id,
        approved_by_id=approved_by_id,
    )


async def _request_approval(ctx: _RunContext, call: ToolCall, *, is_new: bool) -> None:
    """Record the request (once) and unwind; `execute_run` then pauses the run."""
    if not is_new:  # still waiting from an earlier pass: already requested and audited
        raise AwaitingApproval
    run = ctx.run
    audit_service.record_event(
        ctx.session,
        organization_id=run.organization_id,
        actor_type=ActorType.AGENT,
        actor_id=call.invocation_id,
        action="tool.approval_requested",
        resource_type="tool_call",
        resource_id=call.id,
        details={
            "agent": call.agent_name,
            "tool": call.tool_name,
            "input": call.input,
            "run_id": str(run.id),
        },
    )
    await ctx.session.commit()
    await _emit(ctx, "step", agent=call.agent_name)
    trace.get_current_span().add_event(
        "approval_requested", {"gen_ai.tool.name": call.tool_name, "agentos.tool_call_id": str(call.id)}
    )
    raise AwaitingApproval


async def _complete_call(
    ctx: _RunContext,
    inv: AgentInvocation,
    call: ToolCall,
    output: str | list[dict[str, Any]],
    succeeded: bool,
) -> None:
    call.status = ToolCallStatus.SUCCEEDED if succeeded else ToolCallStatus.FAILED
    if isinstance(output, str):
        call.output = output
    else:
        call.output_blocks = output
    ctx.session.add(call)
    audit_service.record_event(
        ctx.session,
        organization_id=ctx.run.organization_id,
        actor_type=ActorType.AGENT,
        actor_id=inv.id,
        action="tool.executed",
        resource_type="tool_call",
        resource_id=call.id,
        details={
            "agent": call.agent_name,
            "tool": call.tool_name,
            "succeeded": succeeded,
            "run_id": str(ctx.run.id),
        },
    )
    await ctx.session.commit()
    await _emit(ctx, "step", agent=call.agent_name)


async def _delegate(ctx: _RunContext, parent: AgentInvocation, block: dict[str, Any]) -> str:
    data = DelegateInput.model_validate(block.get("input") or {})
    result = await ctx.session.exec(
        select(AgentInvocation).where(
            AgentInvocation.run_id == ctx.run.id,
            AgentInvocation.parent_tool_use_id == block["id"],
        )
    )
    child = result.first()
    if child is None:
        child = AgentInvocation(
            run_id=ctx.run.id,
            parent_id=parent.id,
            parent_tool_use_id=block["id"],
            agent_name=data.agent,
            input=data.task,
            messages=[{"role": "user", "content": data.task}],
        )
        ctx.session.add(child)
        await ctx.session.commit()
        await _emit(ctx, "step", agent=data.agent)
    try:
        return await _run_invocation(ctx, child)
    except AgentError:
        child.status = InvocationStatus.FAILED
        ctx.session.add(child)
        await ctx.session.commit()
        raise  # reported to the orchestrator as a failed tool call


def _tool_result(
    block: dict[str, Any], content: str | list[dict[str, Any]], is_error: bool
) -> dict[str, Any]:
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": block["id"], "content": content}
    if is_error:
        result["is_error"] = True
    return result


def render_text_with_citations(content: list[dict[str, Any]]) -> str:
    """Join an answer's text blocks, turning citations into [n] markers + a Sources list.

    The answer is passed on as plain text (to the orchestrator, or to the user),
    so citations must survive as text: the API rejects structured citations in
    user-role messages.
    """
    parts: list[str] = []
    sources: dict[str, tuple[int, str, str]] = {}  # source -> (n, title, quote)
    for block in content:
        if block.get("type") != "text":
            continue
        parts.append(block["text"])
        markers = []
        for citation in block.get("citations") or []:
            key = citation.get("source") or citation.get("document_title") or "source"
            if key not in sources:
                title = citation.get("title") or citation.get("document_title") or key
                quote = " ".join((citation.get("cited_text") or "").split())
                sources[key] = (len(sources) + 1, title, quote[:200])
            marker = f"[{sources[key][0]}]"
            if marker not in markers:
                markers.append(marker)
        if markers:
            parts.append("".join(markers))
    text = "".join(parts).strip()
    if sources:
        lines = [f'[{n}] {title}: "{quote}"' for n, title, quote in sources.values()]
        text += "\n\nSources:\n" + "\n".join(lines)
    return text
