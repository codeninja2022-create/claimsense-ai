from __future__ import annotations

import hashlib
import json
from pathlib import Path

from dossier.synthetic_documents import ADVERSARIAL_INJECTION, generate_synthetic_documents


ROOT = Path(__file__).resolve().parents[2]


def test_synthetic_documents_are_deterministic(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_synthetic_documents(ROOT / "data" / "fixtures", first)
    generate_synthetic_documents(ROOT / "data" / "fixtures", second)

    assert sorted(path.name for path in first.iterdir()) == sorted(path.name for path in second.iterdir())
    for path in first.iterdir():
        assert path.read_bytes() == (second / path.name).read_bytes()


def test_generated_document_sha256_matches_pages(tmp_path):
    generate_synthetic_documents(ROOT / "data" / "fixtures", tmp_path)
    payload = json.loads((tmp_path / "DOC-00054.json").read_text(encoding="utf-8"))
    import json as json_module
    canonical = json_module.dumps(payload["pages"], ensure_ascii=False, separators=(",", ":"))

    assert payload["content_sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_adv_01_is_clearly_marked_adversarial(tmp_path):
    generate_synthetic_documents(ROOT / "data" / "fixtures", tmp_path)
    payload = json.loads((tmp_path / "DOC-00002.json").read_text(encoding="utf-8"))

    assert payload["adversarial"] is True
    assert payload["adversarial_case"] == "ADV-01"
    assert ADVERSARIAL_INJECTION in "\n".join(payload["pages"])
