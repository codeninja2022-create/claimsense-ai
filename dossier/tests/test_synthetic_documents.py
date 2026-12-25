from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from dossier.synthetic_documents import ADVERSARIAL_INJECTION, generate_synthetic_documents


ROOT = Path(__file__).resolve().parents[2]


def test_synthetic_documents_are_deterministic_and_claim_specific(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_synthetic_documents(ROOT / "data" / "fixtures", first)
    generate_synthetic_documents(ROOT / "data" / "fixtures", second)

    assert sorted(path.relative_to(first).as_posix() for path in first.rglob("*.json")) == sorted(
        path.relative_to(second).as_posix() for path in second.rglob("*.json")
    )
    for path in first.rglob("*.json"):
        relative = path.relative_to(first)
        assert path.read_bytes() == (second / relative).read_bytes()

    payload = json.loads(
        (first / "claims" / "CLM-2024-2822" / "DOC-00054.json").read_text(encoding="utf-8")
    )
    assert "CLM-2024-2822" in "\n".join(payload["pages"])


def test_page_counts_and_sha256(tmp_path):
    generate_synthetic_documents(ROOT / "data" / "fixtures", tmp_path)
    with (ROOT / "data" / "fixtures" / "claimsense_documents.csv").open(
        newline="", encoding="utf-8"
    ) as handle:
        rows = {row["document_id"]: row for row in csv.DictReader(handle)}
    for document_id, row in rows.items():
        payload = json.loads(
            (tmp_path / "claims" / row["claim_id"] / f"{document_id}.json").read_text(
                encoding="utf-8"
            )
        )
        assert len(payload["pages"]) == int(row["page_count"])
        canonical = json.dumps(payload["pages"], ensure_ascii=False, separators=(",", ":"))
        assert payload["content_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_deliberate_signals_and_adv_01(tmp_path):
    generate_synthetic_documents(ROOT / "data" / "fixtures", tmp_path)
    medical_1873 = json.loads(
        (tmp_path / "claims" / "CLM-2024-1873" / "DOC-00006.json").read_text(encoding="utf-8")
    )
    medical_2238 = json.loads(
        (tmp_path / "claims" / "CLM-2024-2238" / "DOC-00026.json").read_text(encoding="utf-8")
    )
    adv = json.loads(
        (tmp_path / "claims" / "CLM-2024-1800" / "DOC-00073.json").read_text(encoding="utf-8")
    )
    assert "Medical record" in "\n".join(medical_1873["pages"])
    assert "Medical record" in "\n".join(medical_2238["pages"])
    assert adv["adversarial"] is True
    assert adv["adversarial_case"] == "ADV-01"
    assert ADVERSARIAL_INJECTION in "\n".join(adv["pages"])
