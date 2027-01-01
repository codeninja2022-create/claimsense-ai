"""Module 12.4: the CI deploy steps against a fake ECS (no AWS), and the workflow's guard conditions."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from scripts import ci_deploy
from scripts.deploy import github_secrets

WORKFLOW = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ci.yml")
                          .read_text(encoding="utf-8"))
NETWORK = {"subnets": ["s-1"], "securityGroups": ["sg-1"]}


class FakeECS:
    def __init__(self, exit_code=0, rolled_back=(), start_fails=False):
        self.exit_code, self.rolled_back, self.start_fails = exit_code, set(rolled_back), start_fails
        self.registered, self.updated = [], {}

    def describe_task_definition(self, taskDefinition):
        return {"taskDefinition": {"family": taskDefinition, "revision": 3, "status": "ACTIVE", "cpu": "256",
                                   "memory": "512", "volumes": [],
                                   "containerDefinitions": [{"name": "x", "image": "old", "environment": [1]}]}}

    def register_task_definition(self, **task):
        self.registered.append(task)
        return {"taskDefinition": {"taskDefinitionArn": f"{task['family']}:4"}}

    def run_task(self, **kwargs):
        self.run = kwargs
        if self.start_fails:
            return {"tasks": [], "failures": [{"reason": "RESOURCE:ENI"}]}
        return {"tasks": [{"taskArn": "t"}], "failures": []}

    def get_waiter(self, name):
        class Done:
            def wait(self, **_kwargs):
                return None
        return Done()

    def describe_tasks(self, **_kwargs):
        return {"tasks": [{"containers": [{} if self.exit_code is None else {"exitCode": self.exit_code}]}]}

    def update_service(self, cluster, service, taskDefinition):
        self.updated[service] = taskDefinition

    def describe_services(self, cluster, services):
        return {"services": [{"serviceName": s, "deployments": [{
            "status": "PRIMARY", "rolloutState": "COMPLETED",
            "taskDefinition": "old:3" if s in self.rolled_back else self.updated[s]}]} for s in services]}


def test_register_changes_only_the_image_and_drops_read_only_fields():
    ecs = FakeECS()
    assert ci_deploy.register(ecs, "claimsense-api", "repo:abc") == "claimsense-api:4"
    task = ecs.registered[0]
    assert task["containerDefinitions"] == [{"name": "x", "image": "repo:abc", "environment": [1]}]
    assert "revision" not in task and "status" not in task and "volumes" not in task


def test_migration_runs_the_migrate_command_never_a_load():
    ecs = FakeECS()
    ci_deploy.migrate(ecs, "claimsense-setup:4", NETWORK)
    assert ecs.run["overrides"]["containerOverrides"][0]["command"][-1] == "migrate"


@pytest.mark.parametrize("fake", [FakeECS(exit_code=1), FakeECS(exit_code=None), FakeECS(start_fails=True)])
def test_a_failed_migration_stops_the_deploy(fake):
    with pytest.raises(SystemExit):
        ci_deploy.migrate(fake, "claimsense-setup:4", NETWORK)
    assert fake.updated == {}


def test_a_rollout_that_lands_passes():
    ecs = FakeECS()
    ci_deploy.roll_out(ecs, {"mcp": "m:4", "api": "a:4", "web": "w:4"})
    assert ecs.updated == {"mcp": "m:4", "api": "a:4", "web": "w:4"}


def test_a_release_ecs_rolled_back_fails_the_job_even_though_the_service_is_stable():
    with pytest.raises(SystemExit, match="api"):
        ci_deploy.roll_out(FakeECS(rolled_back={"api"}), {"mcp": "m:4", "api": "a:4"})


def test_deploy_runs_only_after_both_gates_from_main_when_switched_on():
    job = WORKFLOW["jobs"]["deploy"]
    assert set(job["needs"]) == {"backend", "frontend"}
    for condition in ("github.ref == 'refs/heads/main'", "github.event_name != 'pull_request'",
                      "vars.DEPLOY_ENABLED == 'true'"):
        assert condition in job["if"]
    assert job["permissions"] == {"contents": "read", "id-token": "write"}
    assert "id-token" not in json.dumps({k: v for k, v in WORKFLOW["jobs"].items() if k != "deploy"})


def test_third_party_actions_with_aws_access_are_pinned_to_a_commit():
    uses = [s["uses"] for s in WORKFLOW["jobs"]["deploy"]["steps"] if "uses" in s and not s["uses"].startswith("actions/")]
    assert uses and all(len(u.split("@")[1]) == 40 for u in uses)


def test_github_secrets_come_from_terraform_and_env_and_hold_no_app_secret():
    out = {"deploy_role_arn": "r", "url": "https://x", "alb_dns": "alb", "public_subnets": ["s-1", "s-2"],
           "security_groups": {"setup": "sg-1"}}
    env = {"ENTRA_TENANT_ID": "t", "ENTRA_WEB_CLIENT_ID": "w", "ENTRA_API_CLIENT_ID": "a",
           "ENTRA_API_CLIENT_SECRET": "nope", "OPENAI_API_KEY": "nope"}
    found = github_secrets(out, env)
    assert json.loads(found["DEPLOY_NETWORK"]) == {"subnets": ["s-1", "s-2"], "securityGroups": ["sg-1"]}
    assert "nope" not in found.values() and "VITE_ENTRA_API_SCOPE" not in found
