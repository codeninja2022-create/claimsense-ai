from __future__ import annotations

import csv
from datetime import date
from pathlib import Path


def latest_edition_for_start(
    forms: list[dict[str, str]],
    form_id: str,
    policy_start: date,
) -> str:
    candidates = [
        row
        for row in forms
        if row["form_id"] == form_id
        and date.fromisoformat(row["effective_from"]) <= policy_start
    ]
    if not candidates:
        raise ValueError(f"No edition for {form_id} at or before {policy_start}")
    return max(candidates, key=lambda row: date.fromisoformat(row["effective_from"]))["edition"]


def check_policy_mappings(
    policies_csv: Path,
    forms_csv: Path,
    map_csv: Path,
) -> list[str]:
    with forms_csv.open(newline="", encoding="utf-8") as handle:
        forms = list(csv.DictReader(handle))
    with map_csv.open(newline="", encoding="utf-8") as handle:
        mappings = {row["policy_id"]: row for row in csv.DictReader(handle)}
    errors = []
    with policies_csv.open(newline="", encoding="utf-8") as handle:
        for policy in csv.DictReader(handle):
            policy_id = policy["policy_id"]
            mapping = mappings.get(policy_id)
            if mapping is None:
                errors.append(f"{policy_id}: missing policy form map")
                continue
            expected = latest_edition_for_start(
                forms,
                mapping["form_id"],
                date.fromisoformat(policy["policy_start"]),
            )
            if mapping["edition"] != expected:
                errors.append(
                    f"{policy_id}: mapped edition {mapping['edition']} != "
                    f"latest edition {expected}"
                )
    return errors


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    errors = check_policy_mappings(
        root / "data" / "fixtures" / "claimsense_policies.csv",
        root / "data" / "supplementary" / "policy_forms.csv",
        root / "data" / "supplementary" / "policy_form_map.csv",
    )
    if errors:
        print("\n".join(errors))
        raise SystemExit(1)
    print("Policy form mappings: OK")
