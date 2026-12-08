"""Call an agent tool directly against the test database (no agent loop, no Claude)."""

import asyncio
import os
from typing import Any
from uuid import UUID

from app.agents.tools.base import Tool, ToolContext, ToolOutput
from app.db import create_engine, create_session_factory


def call_tool(tool: Tool, org_id: str, user_id: str, tool_input: dict[str, Any]) -> ToolOutput:
    async def run() -> ToolOutput:
        engine = create_engine(os.environ["DATABASE_URL"])
        try:
            async with create_session_factory(engine)() as session:
                ctx = ToolContext(
                    session=session,
                    engine=engine,
                    organization_id=UUID(org_id),
                    user_id=UUID(user_id),
                    run_id=None,
                    agent_name="test",
                    invocation_id=None,
                    approved_by_id=None,
                )
                return await tool.handler(ctx, tool_input)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def make_pdf(pages: list[str]) -> bytes:
    """A minimal valid PDF with one line of text per page (for upload tests)."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    font_id = 3 + 2 * len(pages)
    for i, text in enumerate(pages):
        content_id = 4 + 2 * i
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)
