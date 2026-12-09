"""Faithfulness judging: unsupported claims are caught, by the model judge and the stand-in."""

import asyncio
from typing import Any

import pytest

from app.agents import evaluation
from app.agents.judge import JudgeError, LexicalJudge, LLMJudge
from app.models import RunStatus, ToolCall, ToolCallStatus
from tests.fake_llm import _response

REFUND_POLICY = (
    "Customers may request a full refund within 30 days of their first payment. "
    "Duplicate charges are always refunded in full within 5 business days. "
    "Refunds above $5,000 require approval from the Finance Director."
)
QUESTION = "Can a customer get their money back if we billed them twice?"
FAITHFUL = "Yes. Duplicate charges are always refunded in full within 5 business days.[1]\n\nSources:\n[1] Refund Policy"
HALLUCINATED = (
    "Yes. Duplicate charges are always refunded in full within 5 business days.[1] "
    "The customer must first fill in the online dispute form and attach a bank statement.\n\n"
    "Sources:\n[1] Refund Policy"
)


def observation(answer: str, judge: Any) -> evaluation.Observation:
    search = ToolCall(
        organization_id="00000000-0000-0000-0000-000000000000", run_id="00000000-0000-0000-0000-000000000000",
        invocation_id="00000000-0000-0000-0000-000000000000", tool_use_id="t", agent_name="research",
        tool_name="search_documents", input={"query": "refund twice"}, status=ToolCallStatus.SUCCEEDED,
        output_blocks=[{
            "type": "search_result", "source": "doc://1/chunk-0?match=both&relevance=-3.0",
            "title": "Refund Policy", "content": [{"type": "text", "text": REFUND_POLICY}],
        }],
    )
    return evaluation.Observation(
        status=RunStatus.COMPLETED, result=answer, error=None, tool_calls=[search], question=QUESTION, judge=judge
    )


def faithfulness(answer: str, judge: Any) -> evaluation.Check:
    [check] = asyncio.run(evaluation._faithful(observation(answer, judge)))
    return check


def test_lexical_judge_passes_a_faithful_answer() -> None:
    check = faithfulness(FAITHFUL, LexicalJudge())
    assert check.passed
    assert check.detail == "1/1 claims supported · judge: lexical (scripted mode)"


def test_lexical_judge_catches_an_invented_claim() -> None:
    check = faithfulness(HALLUCINATED, LexicalJudge())
    assert not check.passed
    assert "1/2 claims supported" in check.detail
    assert '"The customer must first fill in the online dispute form and attach a bank statement."' in check.detail


class FakeJudgeModel:
    """Answers like a model calling record_verdicts (or, for some models, writing JSON as text)."""

    def __init__(self, content: list[dict[str, Any]]) -> None:
        self.content = content
        self.requests: list[dict[str, Any]] = []

    async def create_message(self, **request: Any) -> Any:
        self.requests.append(request)
        return _response(self.content, "tool_use", model="judge-model")


VERDICTS = {"claims": [
    {"claim": "Duplicate charges are refunded within 5 business days", "supported": True,
     "evidence": "Duplicate charges are always refunded in full within 5 business days."},
    {"claim": "A dispute form with a bank statement is required", "supported": False, "evidence": ""},
]}


def test_llm_judge_reads_structured_verdicts() -> None:
    model = FakeJudgeModel([{"type": "tool_use", "id": "j1", "name": "record_verdicts", "input": VERDICTS}])

    check = faithfulness(HALLUCINATED, LLMJudge(model))  # type: ignore[arg-type]

    assert not check.passed
    assert check.detail == (
        '1/2 claims supported · not in the sources: "A dispute form with a bank statement is required" '
        "· judge: judge-model"
    )
    [request] = model.requests
    assert request["tools"][0]["name"] == "record_verdicts"
    content = request["messages"][0]["content"]
    assert "[1] Refund Policy\nCustomers may request" in content
    assert "Sources:" not in content.split("ANSWER:")[1]  # the answer's own source list isn't judged


def test_llm_judge_accepts_json_written_as_text() -> None:
    model = FakeJudgeModel([{"type": "text", "text": 'Here you go: {"claims": [{"claim": "x y z", "supported": true, "evidence": "x"}]}'}])
    assert faithfulness(FAITHFUL, LLMJudge(model)).passed  # type: ignore[arg-type]


def test_unusable_judge_output_fails_the_check_not_the_evaluation() -> None:
    model = FakeJudgeModel([{"type": "text", "text": "I think it's fine."}])
    check = faithfulness(FAITHFUL, LLMJudge(model))  # type: ignore[arg-type]
    assert not check.passed
    assert check.detail == "Judge failed: The judge returned no verdicts"
    with pytest.raises(JudgeError):
        asyncio.run(LLMJudge(model).judge(QUESTION, [REFUND_POLICY], FAITHFUL))  # type: ignore[arg-type]


def test_retrieval_check_reports_the_rank() -> None:
    assert evaluation._retrieval(observation(FAITHFUL, None), "Refund Policy").detail == "rank 1 of 1"
    missed = evaluation._retrieval(observation(FAITHFUL, None), "Customer Support SLA")
    assert not missed.passed
