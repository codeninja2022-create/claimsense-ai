"""Set the values of the stack's secrets (Terraform creates them empty, so no value reaches its state).

    python -m scripts.put_secrets                 # profile "personal", us-east-2

The OpenAI key and Entra client secret come from .env, the Entra user ids from the gitignored oids file. The two
database passwords are generated once and then kept: changing one needs a `cloud_setup migrate` run. Values are
never printed."""
from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path

from env_config import load_env

PREFIX = "claimsense/"
OIDS_FILE = Path(__file__).resolve().parents[1] / "data" / "supplementary" / "entra_oids.local.csv"
GENERATED = ("app-db-password", "mcp-db-password")


def supplied_values(env=os.environ, oids_file: Path = OIDS_FILE) -> dict[str, str]:
    """Everything that must come from this machine. All of it, or nothing is written."""
    values = {
        "openai-api-key": env.get("OPENAI_API_KEY", "").strip(),
        "entra-client-secret": env.get("ENTRA_API_CLIENT_SECRET", "").strip(),
        "entra-oids": oids_file.read_text(encoding="utf-8").strip() if oids_file.is_file() else "",
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise SystemExit(f"nothing written; missing: {', '.join(missing)}")
    return values


def current(client, name: str) -> str | None:
    try:
        return client.get_secret_value(SecretId=PREFIX + name)["SecretString"]
    except client.exceptions.ResourceNotFoundException:       # the secret exists but has no value yet
        return None


def put(client, values: dict[str, str]) -> dict[str, str]:
    done: dict[str, str] = {}
    for name in (*values, *GENERATED):
        before = current(client, name)
        value = values.get(name) or before or secrets.token_urlsafe(32)
        if value == before:
            done[name] = "unchanged"
            continue
        client.put_secret_value(SecretId=PREFIX + name, SecretString=value)
        done[name] = "set"
    return done


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", default="personal")
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    load_env()
    values = supplied_values()
    import boto3

    client = boto3.Session(profile_name=args.profile, region_name=args.region).client("secretsmanager")
    for name, outcome in put(client, values).items():
        print(f"{PREFIX}{name}: {outcome}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
