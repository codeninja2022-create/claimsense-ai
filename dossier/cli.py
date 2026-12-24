from __future__ import annotations

import argparse
from datetime import date

from dossier.assembly import assemble_dossier
from dossier.postgres_data_source import PostgresDataSource


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--claim", required=True)
    parser.add_argument("--as-of", required=True, help="ISO date, for example 2024-12-31")
    args = parser.parse_args()
    try:
        as_of = date.fromisoformat(args.as_of)
        dossier = assemble_dossier(PostgresDataSource(), args.claim, as_of)
    except (LookupError, ValueError) as exc:
        print(f"Dossier failed: {exc}")
        return 1
    print(dossier.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
