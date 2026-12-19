"""Export JSON Schema for every contract model to schemas/ (committed; diffed in CI)."""
from __future__ import annotations

import inspect
import json
from pathlib import Path

from pydantic import BaseModel

from contracts import audit, claims_system, decision, document_store, policy_system, records
from contracts.common import Strict

OUT = Path("schemas")


def main():
    OUT.mkdir(exist_ok=True)
    n = 0
    for mod in (records, claims_system, policy_system, document_store, decision, audit):
        sub = OUT / mod.__name__.split(".")[-1]
        sub.mkdir(exist_ok=True)
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if issubclass(obj, BaseModel) and obj not in (BaseModel, Strict) and obj.__module__ == mod.__name__:
                (sub / f"{name}.schema.json").write_text(json.dumps(obj.model_json_schema(), indent=2))
                n += 1
    print(f"wrote {n} schemas to {OUT}/")


if __name__ == "__main__":
    main()
