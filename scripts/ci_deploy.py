"""The deploy job in GitHub Actions: build and push the images, migrate, restart the services, smoke test.
Runs only after the backend (with the mock golden gate) and frontend jobs pass.

Order matters: migrations run with the new image BEFORE any service changes, so they must stay backward-compatible.
ECS rolls a failing release back by itself, after which the service looks stable, so this checks that each service
really ended up on the new task definition. Prints no ARNs or addresses: the repository is public."""
from __future__ import annotations

import base64
import json
import os

from scripts.deploy import build_and_push, run
from scripts.smoke_deploy import checks

CLUSTER = "claimsense"
SERVICES = {"mcp": "api", "api": "api", "web": "web"}        # service -> image
TASK_FIELDS = ("family", "taskRoleArn", "executionRoleArn", "networkMode", "containerDefinitions", "volumes",
               "requiresCompatibilities", "cpu", "memory")


def register(ecs, family: str, image: str) -> str:
    """A new revision of the family's newest one (which carries Terraform's settings) with only the image changed."""
    latest = ecs.describe_task_definition(taskDefinition=family)["taskDefinition"]
    task = {key: latest[key] for key in TASK_FIELDS if latest.get(key)}
    task["containerDefinitions"] = [{**c, "image": image} for c in task["containerDefinitions"]]
    return ecs.register_task_definition(**task)["taskDefinition"]["taskDefinitionArn"]


def migrate(ecs, task_definition: str, network: dict) -> None:
    started = ecs.run_task(
        cluster=CLUSTER, taskDefinition=task_definition, launchType="FARGATE",
        networkConfiguration={"awsvpcConfiguration": {**network, "assignPublicIp": "ENABLED"}},
        overrides={"containerOverrides": [{"name": "setup", "command": ["python", "-m", "scripts.cloud_setup", "migrate"]}]})
    if not started["tasks"]:
        raise SystemExit(f"migration task did not start: {[f['reason'] for f in started['failures']]}")
    arn = started["tasks"][0]["taskArn"]
    ecs.get_waiter("tasks_stopped").wait(cluster=CLUSTER, tasks=[arn])
    task = ecs.describe_tasks(cluster=CLUSTER, tasks=[arn])["tasks"][0]
    code = task["containers"][0].get("exitCode")
    if code != 0:
        raise SystemExit(f"migration failed (exit {code}): services left unchanged; see /claimsense/setup logs")


def roll_out(ecs, new: dict[str, str]) -> None:
    for service, task_definition in new.items():
        ecs.update_service(cluster=CLUSTER, service=service, taskDefinition=task_definition)
    ecs.get_waiter("services_stable").wait(cluster=CLUSTER, services=list(new))
    failed = []
    for service in ecs.describe_services(cluster=CLUSTER, services=list(new))["services"]:
        primary = next(d for d in service["deployments"] if d["status"] == "PRIMARY")
        if primary["taskDefinition"] != new[service["serviceName"]] or primary.get("rolloutState") == "FAILED":
            failed.append(service["serviceName"])
    if failed:
        raise SystemExit(f"release NOT live, ECS rolled back: {', '.join(sorted(failed))}")


def main() -> int:
    import boto3

    tag = os.environ["GITHUB_SHA"]
    ecr, ecs = boto3.client("ecr"), boto3.client("ecs")
    found = ecr.describe_repositories(repositoryNames=[f"claimsense-{n}" for n in ("api", "setup", "web")])
    repos = {r["repositoryName"].removeprefix("claimsense-"): r["repositoryUri"] for r in found["repositories"]}
    registry = repos["api"].split("/")[0]
    token = ecr.get_authorization_token()["authorizationData"][0]["authorizationToken"]
    run("docker", "login", "--username", "AWS", "--password-stdin", registry,
        input=base64.b64decode(token).decode().split(":", 1)[1])
    build_and_push(repos, [tag, "latest"], os.environ["APP_URL"])

    migrate(ecs, register(ecs, "claimsense-setup", f"{repos['setup']}:{tag}"), json.loads(os.environ["DEPLOY_NETWORK"]))
    print("migrated")
    roll_out(ecs, {s: register(ecs, f"claimsense-{s}", f"{repos[i]}:{tag}") for s, i in SERVICES.items()})
    print("services on", tag[:7])

    results = checks(os.environ["APP_URL"].rstrip("/"), os.environ["ALB_DNS"])
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name} ({detail})")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
