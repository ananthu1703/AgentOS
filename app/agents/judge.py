"""Faithfulness judging: is every claim in an answer supported by the retrieved sources?

Rule-based checks confirm the right facts are present; they can't notice an
answer that *adds* things the documents never said. The judge reads the answer
claim by claim against the passages search actually returned.

* `LLMJudge` asks a model (the configured provider) and gets structured
  verdicts back through a tool call.
* `LexicalJudge` is a deterministic stand-in for scripted mode and tests: a
  claim counts as supported when most of its content words appear in the
  sources. Cruder, but it needs no API.
"""

import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from app.agents.llm import LLMClient


@dataclass(frozen=True)
class ClaimVerdict:
    claim: str
    supported: bool
    evidence: str = ""  # the source text that supports it, if any


@dataclass(frozen=True)
class Judgement:
    judge: str  # which judge produced it, e.g. "openai/gpt-oss-120b" or "lexical"
    verdicts: list[ClaimVerdict]

    @property
    def unsupported(self) -> list[ClaimVerdict]:
        return [v for v in self.verdicts if not v.supported]

    @property
    def score(self) -> float | None:
        """Share of claims the sources support (None: the answer makes no claims)."""
        return 1 - len(self.unsupported) / len(self.verdicts) if self.verdicts else None


class Judge(Protocol):
    async def judge(self, question: str, sources: list[str], answer: str) -> Judgement: ...


def answer_body(answer: str) -> str:
    """The answer without its Sources list (quoting the sources isn't a claim to check)."""
    headings = list(re.finditer(r"^\W*sources\W*$|sources:", answer, re.I | re.M))
    return answer[: headings[-1].start()] if headings else answer


# --- Model judge -------------------------------------------------------------------------

JUDGE_PROMPT = """\
You are a strict fact-checker for answers written from company documents.

You get the SOURCES (the passages the answer was based on) and the ANSWER. List every
factual claim the answer makes and decide whether the sources support it:
- supported: the sources state it, or it follows directly from what they state;
- unsupported: the sources don't say it (even if it sounds plausible or is generally true).
Do not count as claims: greetings, restating the question, offers to help, or saying which
document the information comes from. Split compound sentences into separate claims.

Call record_verdicts exactly once with all claims."""

RECORD_VERDICTS = {
    "name": "record_verdicts",
    "description": "Record the verdict for each factual claim in the answer.",
    "input_schema": {
        "type": "object",
        "properties": {
            "claims": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "claim": {"type": "string", "description": "One factual claim, in a few words."},
                        "supported": {"type": "boolean"},
                        "evidence": {
                            "type": "string",
                            "description": "Exact source text that supports it; empty if unsupported.",
                        },
                    },
                    "required": ["claim", "supported", "evidence"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["claims"],
        "additionalProperties": False,
    },
}


class JudgeError(Exception):
    """The judge didn't return usable verdicts."""


class LLMJudge:
    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    async def judge(self, question: str, sources: list[str], answer: str) -> Judgement:
        numbered = "\n\n".join(f"[{n}] {text}" for n, text in enumerate(sources, start=1)) or "(none)"
        response = await self._llm.create_message(
            system=JUDGE_PROMPT,
            tools=[RECORD_VERDICTS],
            messages=[{
                "role": "user",
                "content": f"QUESTION:\n{question}\n\nSOURCES:\n{numbered}\n\nANSWER:\n{answer_body(answer)}",
            }],
            effort="medium",
            max_tokens=4000,
        )
        return Judgement(judge=response.model, verdicts=_parse_verdicts(response.content))


def _parse_verdicts(content: list[dict[str, Any]]) -> list[ClaimVerdict]:
    raw = next((b.get("input") for b in content if b.get("type") == "tool_use"), None)
    if raw is None:  # some models answer with the JSON as text instead of calling the tool
        text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
        match = re.search(r"\{.*\}", text, re.S)
        try:
            raw = json.loads(match.group(0)) if match else None
        except json.JSONDecodeError:
            raw = None
    if not isinstance(raw, dict) or not isinstance(raw.get("claims"), list):
        raise JudgeError("The judge returned no verdicts")
    return [
        ClaimVerdict(
            claim=str(item.get("claim", "")).strip(),
            supported=bool(item.get("supported")),
            evidence=str(item.get("evidence") or "").strip(),
        )
        for item in raw["claims"]
        if isinstance(item, dict) and str(item.get("claim", "")).strip()
    ]


# --- Deterministic stand-in ----------------------------------------------------------------

_STOPWORDS = {
    "about", "after", "also", "been", "before", "being", "could", "does", "each", "from", "have",
    "here", "into", "more", "must", "only", "other", "same", "says", "should", "some", "such",
    "than", "that", "their", "them", "then", "there", "these", "they", "this", "those", "what",
    "when", "which", "while", "will", "with", "within", "would", "your", "documents", "policy",
}


def _content_words(text: str) -> set[str]:
    return {w[:6] for w in re.findall(r"[a-z0-9$%.,]{4,}", text.lower()) if w not in _STOPWORDS}


class LexicalJudge:
    """Supported = at least 70% of a claim's content words appear in the sources."""

    THRESHOLD = 0.7

    async def judge(self, question: str, sources: list[str], answer: str) -> Judgement:
        source_words = _content_words(" ".join(sources))
        verdicts = []
        # Citation markers go first, or "days.[1] The next sentence" wouldn't split.
        text = re.sub(r"\[\d+\]", "", answer_body(answer))
        for line in re.split(r"\n+|(?<=[.!?])\s+", text):
            claim = re.sub(r"^[-*\d.\s]+", "", line).strip()
            words = _content_words(claim)
            if len(words) < 3 or claim.endswith(":"):  # headings and filler aren't claims
                continue
            share = len(words & source_words) / len(words)
            verdicts.append(ClaimVerdict(claim=claim, supported=share >= self.THRESHOLD))
        return Judgement(judge="lexical (scripted mode)", verdicts=verdicts)
