import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.agents.llm import AnthropicLLM, LLMClient
from app.agents.openai_compat import OpenAICompatibleLLM
from app.agents.scripted_llm import ScriptedLLM
from app.api import (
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
    users,
)
from app.config import get_settings
from app.db import create_engine, create_session_factory
from app.services.errors import ConflictError, NotFoundError, ServiceError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The engine (connection pool) lives exactly as long as the app.
    settings = get_settings()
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
    yield
    await engine.dispose()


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
