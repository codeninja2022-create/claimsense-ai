"""Lets an agent runner report attempts and tokens to the orchestrator.

Tokens are counted per model call (a RunHooks callback), so a failed first attempt still counts
toward the per-claim budget."""
from __future__ import annotations

from agents import RunHooks


def note(stats: dict | None, attempt: int | None) -> None:
    if stats is not None and attempt is not None:
        stats["attempts"] = attempt


class TokenCounter(RunHooks):
    def __init__(self, stats: dict | None):
        self.stats = stats

    async def on_llm_end(self, context, agent, response) -> None:
        if self.stats is not None:
            usage = getattr(response, "usage", None)
            self.stats["tokens"] = self.stats.get("tokens", 0) + int(getattr(usage, "total_tokens", 0) or 0)
            # The split is what a price is computed from (the eval harness reads it; nothing in the pipeline depends on it).
            self.stats["input_tokens"] = self.stats.get("input_tokens", 0) + int(getattr(usage, "input_tokens", 0) or 0)
            self.stats["output_tokens"] = self.stats.get("output_tokens", 0) + int(getattr(usage, "output_tokens", 0) or 0)


def describe_error(exc: BaseException) -> str:
    """`Class: message`, plus which output guardrail tripped and why. The SDK's own message for a tripwire
    ("Guardrail OutputGuardrail triggered tripwire") says neither, so the reason is read from the guardrail result."""
    text = f"{type(exc).__name__}: {exc}"
    result = getattr(exc, "guardrail_result", None)
    if result is not None:
        try:
            name = result.guardrail.get_name()
            text += f" [{name}: {result.output.output_info}]"
        except AttributeError:
            pass
    return text
