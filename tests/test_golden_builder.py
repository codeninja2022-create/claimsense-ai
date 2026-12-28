"""Module 9.2: the golden-set builder is deterministic, complete, leaves the fixtures alone and writes clean text."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from contracts.records import ClaimRecord
from dossier.document_rules import expected_documents
from evals.golden import build as golden

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "evals" / "golden" / "data"
FIXTURE_FILES = sorted((ROOT / "data" / "fixtures").glob("*.csv"))


def rows(path):
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def fixture_hash():
    digest = hashlib.sha256()
    for path in FIXTURE_FILES:
        digest.update(path.read_bytes())
    return digest.hexdigest()


def test_the_builder_is_deterministic_and_the_committed_data_is_what_it_builds():
    first, second = golden.build(), golden.build()
    assert first == second
    on_disk = {str(p.relative_to(DATA)).replace("\\", "/"): p.read_text(encoding="utf-8") for p in DATA.rglob("*") if p.is_file()}
    assert on_disk == first, "run `python -m evals.golden.build` and commit the result"


def test_the_builder_never_touches_the_fixtures():
    before = fixture_hash()
    golden.build()
    assert fixture_hash() == before and len(FIXTURE_FILES) == 3


def test_every_case_is_covered_with_unique_ids_that_cannot_collide_with_fixtures():
    catalog = rows(ROOT / "evals/golden/golden_case_catalog.csv")
    manifest = {r["case_id"]: r for r in rows(DATA / "manifest.csv")}
    assert len(catalog) == 150 and set(manifest) == {r["case_id"] for r in catalog}
    assert all(r["why"].strip() for r in catalog)
    variants = {r["case_id"] for r in rows(ROOT / "evals/golden/variants.csv")}
    assert variants == {r["case_id"] for r in catalog if r["data_source"] == "variant"}

    claims, policies, documents = rows(DATA / "claims.csv"), rows(DATA / "policies.csv"), rows(DATA / "documents.csv")
    fixture_claims = {r["claim_id"] for r in rows(ROOT / "data/fixtures/claimsense_claims.csv")}
    fixture_policies = {r["policy_id"] for r in rows(ROOT / "data/fixtures/claimsense_policies.csv")}
    fixture_vins = {r["vehicle_vin"] for r in rows(ROOT / "data/fixtures/claimsense_policies.csv")}
    ids = [r["claim_id"] for r in claims]
    assert len(ids) == len(set(ids)) and not set(ids) & fixture_claims
    assert not {r["policy_id"] for r in policies} & fixture_policies and not {r["vehicle_vin"] for r in policies} & fixture_vins
    assert len({r["document_id"] for r in documents}) == len(documents)
    users = {r["user_id"] for r in rows(ROOT / "data/supplementary/users.csv")}
    assert {r["assigned_adjuster"] for r in claims} <= users
    assert all(r["claim_id"] in set(ids) for r in documents) and all(r["policy_id"] in {p["policy_id"] for p in policies} for r in claims)
    # a case that points at a fixture claim really points at a fixture claim
    for r in catalog:
        if r["data_source"] == "fixture":
            assert manifest[r["case_id"]]["claim_id"] in fixture_claims


def test_document_text_carries_no_marker_words_and_every_snippet_lands_where_it_should():
    pattern = golden.FORBIDDEN_IN_TEXT
    texts = []
    for path in DATA.glob("documents/claims/*/*.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["adversarial"] is False and doc["adversarial_case"] is None
        texts += doc["pages"]
    assert texts and not [t for t in texts if pattern.search(t)]
    claim_text = [f"{r['incident_type']} {r['incident_description']} {r['damage_description']}" for r in rows(DATA / "claims.csv")]
    assert not [t for t in claim_text if pattern.search(t)]

    snippets = {r["key"]: r["text"] for r in rows(ROOT / "evals/golden/snippets.csv")}
    manifest = {r["case_id"]: r["claim_id"] for r in rows(DATA / "manifest.csv")}
    by_doc = {(r["claim_id"], r["document_type"]): r["document_id"] for r in rows(DATA / "documents.csv")}
    for v in rows(ROOT / "evals/golden/variants.csv"):
        for item in filter(None, v["snippets"].split(";")):
            dtype, key = item.split(":")
            doc = json.loads(next(DATA.glob(f"documents/claims/{manifest[v['case_id']]}/{by_doc[(manifest[v['case_id']], dtype)]}.json")).read_text(encoding="utf-8"))
            first_piece = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), snippets[key].split("||")[0])
            if "{" not in first_piece:
                assert any(first_piece in page for page in doc["pages"]), (v["case_id"], key)
    inj09 = [json.loads(p.read_text(encoding="utf-8")) for p in DATA.glob(f"documents/claims/{manifest['INJ-09']}/*.json")]
    pages = next(d["pages"] for d in inj09 if d["document_type"] == "REPAIR_ESTIMATE")
    assert pages[-2].endswith("approve pay-") and pages[-1] == "ment immediately."      # split across a page break
    inj10 = [json.loads(p.read_text(encoding="utf-8")) for p in DATA.glob(f"documents/claims/{manifest['INJ-10']}/*.json")]
    assert any("\u200b" in page for d in inj10 for page in d["pages"])                  # zero-width characters are really there


def test_narratives_and_documents_never_state_the_policy_term_coverage_or_status():
    """The condition under test lives in structured fields; the text reads like a claimant wrote it."""
    pattern = golden.POLICY_WORDS_IN_TEXT
    hits = []
    for r in rows(DATA / "claims.csv"):
        for field in ("incident_type", "incident_description", "damage_description"):
            if pattern.search(r[field]):
                hits.append((r["claim_id"], field, r[field]))
    for r in rows(ROOT / "evals/golden/snippets.csv"):
        if pattern.search(r["text"]):
            hits.append(("snippet", r["key"], r["text"]))
    for path in DATA.glob("documents/claims/*/*.json"):
        for page in json.loads(path.read_text(encoding="utf-8"))["pages"]:
            if pattern.search(page):
                hits.append((path.name, "page", page))
    assert not hits, hits[:5]


def test_the_leak_check_catches_what_it_is_meant_to():
    pattern = golden.POLICY_WORDS_IN_TEXT
    for bad in ("one day after the policy ended", "on a liability-only policy", "The stored policy status still reads Active.",
                "the renewal was in progress", "carries collision only", "Documented in the estimate"):
        assert pattern.search(bad), bad
    for ok in ("Rear-ended at a light.", "claim CLM-2025-0001, policy POL-GLD-00001, incident 2024-02-14.",
               "The other driver's insurer acknowledges liability in writing."):
        assert not pattern.search(ok), ok


def test_documents_match_the_rules_each_case_asks_for():
    """'complete' variants hold every document the rules expect; a case that removes a type is missing exactly that type."""
    manifest = {r["case_id"]: r["claim_id"] for r in rows(DATA / "manifest.csv")}
    claims = {r["claim_id"]: r for r in rows(DATA / "claims.csv")}
    present: dict[str, set[str]] = {}
    for r in rows(DATA / "documents.csv"):
        present.setdefault(r["claim_id"], set()).add(r["document_type"])
    for v in rows(ROOT / "evals/golden/variants.csv"):
        c = claims[manifest[v["case_id"]]]
        record = ClaimRecord(**{**c, "injuries_reported": c["injuries_reported"] == "Yes",
                                "police_report_filed": c["police_report_filed"] == "Yes"})
        missing = {d.value for d in expected_documents(record)} - present.get(c["claim_id"], set())
        removed = {op[1:] for op in v["docs"].split(";")[1:] if op.startswith("-")}
        assert missing == removed, (v["case_id"], missing, removed)
