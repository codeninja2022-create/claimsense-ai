from __future__ import annotations

import hashlib
import json
from pathlib import Path

from rag.corpus import load_corpus


def ingest_corpus(directory: Path, output: Path) -> dict[str, object]:
    clauses = load_corpus(directory)
    if not clauses:
        raise ValueError("Policy corpus is empty")
    payload = [json.loads(clause.model_dump_json()) for clause in clauses]
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "clauses": len(clauses),
        "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    print(ingest_corpus(root / "data" / "policy_corpus", root / "data" / "policy_corpus_ingested.json"))
