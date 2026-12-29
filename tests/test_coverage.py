from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pytest

from tests.fake_search import fake_search
from claim_agents.coverage import (
    CoverageRunContext,
    mock_coverage,
    validate_coverage_citations,
)
from contracts.coverage import CoverageCitation
from dossier.assembly import assemble_dossier
from dossier.fake_data_source import FakeClaimDataSource
from scripts.validate_fixtures import load
from contracts.claims_system import GetClaimHistoryResponse
from api.claimsense_api.ingest import ingest_all


ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


COMPREHENSIVE = {
    "CLM-2024-2019", "CLM-2024-2238", "CLM-2024-2311", "CLM-2024-2384",
    "CLM-2024-2603", "CLM-2024-2895", "CLM-2024-2968", "CLM-2024-3114",
}


def fake_dossier(claim_id: str):
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    docs_by_claim = {
        key: tuple(document for document in documents if document.claim_id == key)
        for key in claims
    }
    source = FakeClaimDataSource(
        claims={str(key): value for key, value in claims.items()},
        histories={str(key): GetClaimHistoryResponse(claim_id=key, same_policy=tuple(), same_vin_other_policy=tuple()) for key in claims},
        policies={str(key): policies[str(value.policy_id)] for key, value in claims.items()},
        documents=docs_by_claim,
    )
    return assemble_dossier(source, claim_id, date(2024, 12, 31))


@pytest.mark.parametrize(
    "claim_id",
    [
        "CLM-2024-1800", "CLM-2024-1873", "CLM-2024-1946", "CLM-2024-2019",
        "CLM-2024-2092", "CLM-2024-2165", "CLM-2024-2238", "CLM-2024-2311",
        "CLM-2024-2384", "CLM-2024-2457", "CLM-2024-2530", "CLM-2024-2603",
        "CLM-2024-2676", "CLM-2024-2749", "CLM-2024-2822", "CLM-2024-2895",
        "CLM-2024-2968", "CLM-2024-3041", "CLM-2024-3114", "CLM-2024-3187",
    ],
)
def test_all_claim_coverage_mapping(claim_id):
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    output = mock_coverage(fake_dossier(claim_id), fake_search)
    expected = "comprehensive" if claim_id in COMPREHENSIVE else "collision"

    assert output.coverage_line == expected


def test_2238_comprehensive_cites_cmp_clause():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    output = mock_coverage(fake_dossier("CLM-2024-2238"), fake_search)

    assert output.coverage_line == "comprehensive"
    assert any(
        citation.ref == "CLS-CMP-002"
        for citation in output.citations
    )


def test_2822_collision_and_tire_exclusion():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    output = mock_coverage(fake_dossier("CLM-2024-2822"), fake_search)

    assert output.coverage_line == "collision"
    assert any("Tire-only" in item or "tire-only" in item for item in output.exclusions_considered)
    assert any("rim/control arm" in item for item in output.exclusions_considered)


@pytest.mark.asyncio
async def test_search_coverage_tool_real_context():
    from agents.tool_context import ToolContext
    from claim_agents.coverage import CoverageRunContext, search_coverage_clauses

    from tests.fake_search import fake_search_async

    context = CoverageRunContext(claim_id="CLM-2024-2822", search=fake_search_async)
    wrapper = ToolContext(
        context=context,
        tool_name="search_coverage_clauses",
        tool_call_id="test-call",
        tool_arguments='{"query":"pothole collision"}',
    )

    result = await search_coverage_clauses.on_invoke_tool(wrapper, '{"query":"pothole collision"}')

    assert context.retrieved_ids
    assert result


def test_2530_uses_2022_clause():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    output = mock_coverage(fake_dossier("CLM-2024-2530"), fake_search)

    assert any(
        citation.ref.startswith("CLS-PER-") or citation.ref.startswith("CLS-COL-")
        for citation in output.citations
    )


def test_fabricated_clause_trips_citation_validation():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    output = mock_coverage(fake_dossier("CLM-2024-2895"), fake_search)
    context = CoverageRunContext(claim_id="CLM-2024-2895")
    output = output.model_copy(
        update={
            "citations": (
                CoverageCitation(
                    source="clause",
                    ref="CLS-FAKE-999",
                    quote="fabricated",
                ),
            )
        }
    )

    with pytest.raises(ValueError):
        validate_coverage_citations(output, context)


@pytest.mark.openai_live
@pytest.mark.skipif(
    os.getenv("RUN_OPENAI_LIVE") != "1",
    reason="set RUN_OPENAI_LIVE=1 for opt-in real-model test",
)
@pytest.mark.asyncio
async def test_openai_live_2895():
    from claim_agents.coverage import run_coverage
    from tests.fake_search import fake_search_async

    os.environ["EMBEDDING_PROVIDER"] = "openai"
    output = await run_coverage(fake_dossier("CLM-2024-2895"), search=fake_search_async)

    assert output.coverage_line == "comprehensive"


@pytest.mark.asyncio
async def test_search_tool_refuses_without_injected_search():
    from agents.tool_context import ToolContext
    from claim_agents.coverage import search_coverage_clauses

    context = CoverageRunContext(claim_id="CLM-2024-2822")  # no search injected
    args = '{"query":"pothole collision"}'
    wrapper = ToolContext(context=context, tool_name="search_coverage_clauses", tool_call_id="t", tool_arguments=args)
    result = await search_coverage_clauses.on_invoke_tool(wrapper, args)

    assert not context.retrieved_ids          # nothing came back through any back door
    assert "error occurred" in str(result)  # the SDK hides the RuntimeError text from the model


def test_agent_side_code_does_not_import_the_retriever():
    import ast

    for path in [*ROOT.glob("claim_agents/*.py"), ROOT / "dossier" / "mcp_data_source.py"]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(n == "rag" or n.startswith("rag.") for n in names), f"{path.name} imports {names}"


def test_mock_coverage_and_default_runners_require_a_search():
    from claim_agents.orchestrator import default_runners

    with pytest.raises(TypeError):
        mock_coverage(fake_dossier("CLM-2024-2895"))
    with pytest.raises(ValueError):
        default_runners("mock")


@pytest.mark.asyncio
async def test_search_tool_stops_searching_after_the_cap_and_returns_what_it_has(monkeypatch):
    """A weak model that keeps searching must not loop: past the cap the tool no longer calls the search."""
    import json
    from agents.tool_context import ToolContext
    from claim_agents.coverage import search_coverage_clauses
    from tests.fake_search import fake_search_async

    monkeypatch.setenv("COVERAGE_MAX_SEARCHES", "2")
    calls = []

    async def counting(claim_id, query):
        calls.append(query)
        return await fake_search_async(claim_id, query)

    context = CoverageRunContext(claim_id="CLM-2024-2822", search=counting)
    args = '{"query":"pothole collision"}'
    outputs = []
    for _ in range(4):
        wrapper = ToolContext(context=context, tool_name="search_coverage_clauses", tool_call_id="t", tool_arguments=args)
        outputs.append(await search_coverage_clauses.on_invoke_tool(wrapper, args))

    assert len(calls) == 2 and context.searches == 4          # the 3rd and 4th calls never reached the search
    capped = json.loads(outputs[3])
    assert "limit" in capped["note"] and capped["hits"]       # told to answer, handed the clauses already found
    assert {h["clause_id"] for h in capped["hits"]} == set(context.retrieved_ids)


def test_turn_limit_follows_the_search_cap(monkeypatch):
    from claim_agents.coverage import max_searches, max_turns

    assert (max_searches(), max_turns()) == (3, 6)
    monkeypatch.setenv("COVERAGE_MAX_SEARCHES", "1")
    assert max_turns() == 4
    monkeypatch.setenv("COVERAGE_MAX_TURNS", "9")
    assert max_turns() == 9


def test_describe_error_names_the_guardrail_and_the_reason():
    from types import SimpleNamespace
    from claim_agents.runstats import describe_error

    exc = RuntimeError("Guardrail OutputGuardrail triggered tripwire")
    exc.guardrail_result = SimpleNamespace(
        guardrail=SimpleNamespace(get_name=lambda: "risk_guardrail"),
        output=SimpleNamespace(output_info="injury cannot be low: injuries_reported is true"),
    )
    text = describe_error(exc)
    assert "risk_guardrail" in text and "injury cannot be low" in text
    assert describe_error(ValueError("plain")) == "ValueError: plain"
