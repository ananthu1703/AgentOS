import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from starlette.routing import Route
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from app.agents.llm import AnthropicLLM, LLMClient
from app.agents.openai_compat import OpenAICompatibleLLM
from app.agents.scripted_llm import ScriptedLLM
from app.api import (
    api_keys,
    approvals,
    audit,
    auth,
    business,
    demo,
    documents,
    evaluations,
    health,
    mcp_servers,
    members,
    monitoring,
    runs,
    tasks,
    transcriptions,
    users,
)
from app.config import get_settings
from app.observability import flush as flush_traces
from app.observability import setup_tracing
from app.db import create_engine, create_session_factory
from app.mcp_server import MCP_PATH, build_mcp_server, forward_to_mcp, mcp_http_app
from app.services import document_service
from app.services.errors import ConflictError, NotFoundError, ServiceError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The engine (connection pool) lives exactly as long as the app.
    settings = get_settings()
    setup_tracing(settings)
    engine = create_engine(settings.database_url)
    app.state.session_factory = create_session_factory(engine)
    llm: LLMClient
    if settings.llm_provider == "scripted":
        logger.warning("LLM_PROVIDER=scripted: agents follow demo scripts, no model is called")
        llm = ScriptedLLM()
    elif settings.llm_provider == "claude":
        llm = AnthropicLLM(settings)
    else:
        llm = OpenAICompatibleLLM(settings, settings.llm_provider)
        logger.info("LLM_PROVIDER=%s", settings.llm_provider)
    app.state.llm = llm  # tests replace this with a fake
    # Documents uploaded before semantic search existed get their embeddings in
    # the background; keyword search covers them in the meantime.
    backfill = asyncio.create_task(_backfill_embeddings(app.state.session_factory))
    # AgentOS as an MCP server. Built per startup: its session manager can run only
    # once per instance, and a mounted sub-app's own startup doesn't run.
    mcp = build_mcp_server(app)
    app.state.mcp_app = mcp_http_app(mcp, app)
    async with mcp.session_manager.run():
        yield
    backfill.cancel()
    flush_traces()
    await engine.dispose()


async def _backfill_embeddings(session_factory: async_sessionmaker[AsyncSession]) -> None:
    try:
        if done := await document_service.backfill_embeddings(session_factory):
            logger.info("Embedded %d document passages for semantic search", done)
    except Exception:
        logger.exception("Embedding backfill failed; semantic search skips passages without embeddings")


app = FastAPI(title="AgentOS API", version="0.1.0", lifespan=lifespan)

_ERROR_STATUS: dict[type[ServiceError], int] = {
    NotFoundError: status.HTTP_404_NOT_FOUND,
    ConflictError: status.HTTP_409_CONFLICT,
}


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    status_code = _ERROR_STATUS.get(type(exc), status.HTTP_400_BAD_REQUEST)
    return JSONResponse(status_code=status_code, content={"detail": exc.message})


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(users.router)
app.include_router(members.router)
app.include_router(tasks.router)
app.include_router(runs.router)
app.include_router(approvals.router)
app.include_router(documents.router)
app.include_router(business.router)
app.include_router(mcp_servers.router)
app.include_router(evaluations.router)
app.include_router(monitoring.router)
app.include_router(audit.router)
app.include_router(demo.router)
app.include_router(api_keys.router)
app.include_router(transcriptions.router)

# AgentOS as an MCP server (see app/mcp_server.py), under /api so it's also
# reachable through the frontend's /api proxy.
app.router.routes.append(Route(MCP_PATH, forward_to_mcp, methods=["GET", "POST", "DELETE"]))
app.mount(MCP_PATH, forward_to_mcp)
