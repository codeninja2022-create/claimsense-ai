from pathlib import Path

from scripts.check_policy_mappings import check_policy_mappings


ROOT = Path(__file__).resolve().parents[1]


def test_policy_form_mappings_match_latest_edition():
    errors = check_policy_mappings(
        ROOT / "data" / "fixtures" / "claimsense_policies.csv",
        ROOT / "data" / "supplementary" / "policy_forms.csv",
        ROOT / "data" / "supplementary" / "policy_form_map.csv",
    )

    assert errors == []


def test_89130_uses_2022_edition(tmp_path):
    forms = tmp_path / "forms.csv"
    mapping = tmp_path / "map.csv"
    policies = tmp_path / "policies.csv"
    forms.write_text(
        "form_id,edition,effective_from,effective_to\n"
        "TXA-PAP-01,2022-01,2022-01-01,2023-01-01\n"
        "TXA-PAP-01,2023-01,2023-01-01,\n",
        encoding="utf-8",
    )
    policies.write_text(
        "policy_id,policy_start\nPOL-TXA-89130,2022-01-31\n",
        encoding="utf-8",
    )
    mapping.write_text(
        "policy_id,form_id,edition\nPOL-TXA-89130,TXA-PAP-01,2022-01\n",
        encoding="utf-8",
    )

    assert check_policy_mappings(policies, forms, mapping) == []


def test_bad_mapping_detected(tmp_path):
    forms = tmp_path / "forms.csv"
    mapping = tmp_path / "map.csv"
    policies = tmp_path / "policies.csv"
    forms.write_text(
        "form_id,edition,effective_from,effective_to\n"
        "TXA-PAP-01,2022-01,2022-01-01,2023-01-01\n"
        "TXA-PAP-01,2023-01,2023-01-01,\n",
        encoding="utf-8",
    )
    policies.write_text(
        "policy_id,policy_start\nPOL-TXA-89130,2022-01-31\n",
        encoding="utf-8",
    )
    mapping.write_text(
        "policy_id,form_id,edition\nPOL-TXA-89130,TXA-PAP-01,2023-01\n",
        encoding="utf-8",
    )

    assert check_policy_mappings(policies, forms, mapping)
