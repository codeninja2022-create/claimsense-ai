"""Module 12.2: the script that fills the stack's secrets (no AWS: a fake client)."""
from __future__ import annotations

import pytest

from scripts import put_secrets


class NotFound(Exception):
    pass


class FakeSecrets:
    class exceptions:
        ResourceNotFoundException = NotFound

    def __init__(self):
        self.store: dict[str, str] = {}
        self.writes: list[str] = []

    def get_secret_value(self, SecretId):
        if SecretId not in self.store:
            raise NotFound()
        return {"SecretString": self.store[SecretId]}

    def put_secret_value(self, SecretId, SecretString):
        self.store[SecretId] = SecretString
        self.writes.append(SecretId)


ENV = {"OPENAI_API_KEY": "k-test", "ENTRA_API_CLIENT_SECRET": "s-test"}


def oids(tmp_path):
    path = tmp_path / "oids.csv"
    path.write_text("user_id,oid\nalice,x\n", encoding="utf-8")
    return path


def test_first_run_sets_all_five_and_generates_two_different_passwords(tmp_path):
    client = FakeSecrets()
    done = put_secrets.put(client, put_secrets.supplied_values(ENV, oids(tmp_path)))
    assert set(done.values()) == {"set"} and len(done) == 5
    app, mcp = (client.store[f"claimsense/{n}"] for n in put_secrets.GENERATED)
    assert app != mcp and len(app) >= 32


def test_second_run_writes_nothing_and_keeps_the_passwords(tmp_path):
    client = FakeSecrets()
    values = put_secrets.supplied_values(ENV, oids(tmp_path))
    put_secrets.put(client, values)
    before, client.writes = dict(client.store), []
    assert set(put_secrets.put(client, values).values()) == {"unchanged"}
    assert client.writes == [] and client.store == before


def test_a_changed_key_is_updated_alone(tmp_path):
    client = FakeSecrets()
    path = oids(tmp_path)
    put_secrets.put(client, put_secrets.supplied_values(ENV, path))
    client.writes = []
    put_secrets.put(client, put_secrets.supplied_values({**ENV, "OPENAI_API_KEY": "k-new"}, path))
    assert client.writes == ["claimsense/openai-api-key"]


@pytest.mark.parametrize("env, has_file, missing", [
    ({**ENV, "OPENAI_API_KEY": "  "}, True, "openai-api-key"),
    ({"OPENAI_API_KEY": "k"}, True, "entra-client-secret"),
    (ENV, False, "entra-oids"),
])
def test_a_missing_value_stops_before_anything_is_written(tmp_path, env, has_file, missing):
    path = oids(tmp_path) if has_file else tmp_path / "absent.csv"
    with pytest.raises(SystemExit, match=missing):
        put_secrets.supplied_values(env, path)


def test_any_other_aws_error_is_not_mistaken_for_an_empty_secret(tmp_path):
    client = FakeSecrets()

    def denied(SecretId):
        raise PermissionError("AccessDenied")

    client.get_secret_value = denied
    with pytest.raises(PermissionError):
        put_secrets.put(client, put_secrets.supplied_values(ENV, oids(tmp_path)))
    assert client.writes == []
