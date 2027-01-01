"""Deploy steps that are not Terraform. Run from the repository root with profile "personal".

    python -m scripts.deploy tfvars       # write infra/entra.auto.tfvars from .env (identifiers only)
    python -m scripts.deploy images       # build and push api, setup and web
    python -m scripts.deploy documents    # upload the synthetic document text to S3
    python -m scripts.deploy setup load   # run the one-off task: load | migrate | oids
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from env_config import load_env

ROOT = Path(__file__).resolve().parents[1]
INFRA = ROOT / "infra"
# Allow-list: nothing else from .env can reach Terraform (the client secret is not in it).
ENTRA_NAMES = ("ENTRA_TENANT_ID", "ENTRA_WEB_CLIENT_ID", "ENTRA_API_CLIENT_ID", "ENTRA_MCP_CLIENT_ID",
               "ENTRA_API_SCOPE", "ENTRA_MCP_SCOPE", "ENTRA_MCP_WRITE_SCOPE", "ENTRA_ROLE_MAP")


def entra_tfvars(env=os.environ) -> str:
    chosen = {name: env[name].strip() for name in ENTRA_NAMES if env.get(name, "").strip()}
    missing = [name for name in ENTRA_NAMES[:4] if name not in chosen]
    if missing:
        raise SystemExit(f"missing in .env: {', '.join(missing)}")
    lines = [f"  {name} = {json.dumps(value)}" for name, value in chosen.items()]
    return "entra_env = {\n" + "\n".join(lines) + "\n}\n"


def run(*command: str, **kwargs) -> str:
    done = subprocess.run(command, check=True, text=True, stdout=kwargs.pop("stdout", subprocess.PIPE), **kwargs)
    return (done.stdout or "").strip()


def outputs() -> dict:
    terraform = os.getenv("TERRAFORM", "terraform")
    return {k: v["value"] for k, v in json.loads(run(terraform, f"-chdir={INFRA}", "output", "-json")).items()}


def aws(args, *command: str) -> str:
    return run("aws", *command, "--profile", args.profile, "--region", args.region)


def images(args, out: dict) -> None:
    repos, tag = out["repositories"], args.tag
    registry = repos["api"].split("/")[0]
    run("docker", "login", "--username", "AWS", "--password-stdin", registry,
        input=aws(args, "ecr", "get-login-password"))
    web_args = {"VITE_ENTRA_TENANT_ID": os.environ["ENTRA_TENANT_ID"],
                "VITE_ENTRA_WEB_CLIENT_ID": os.environ["ENTRA_WEB_CLIENT_ID"],
                "VITE_ENTRA_API_CLIENT_ID": os.environ["ENTRA_API_CLIENT_ID"],
                "VITE_ENTRA_API_SCOPE": os.getenv("ENTRA_API_SCOPE", ""),
                "VITE_REDIRECT_URI": out["url"], "VITE_API_URL": "/"}
    builds = {"api": ["."],
              "setup": ["-f", "Dockerfile.setup", "--build-arg", f"API_IMAGE={repos['api']}:{tag}", "."],
              "web": [*(a for k, v in web_args.items() for a in ("--build-arg", f"{k}={v}")), "./frontend"]}
    for name, extra in builds.items():
        image = f"{repos[name]}:{tag}"
        run("docker", "build", "-q", "-t", image, *extra, cwd=ROOT)
        run("docker", "push", "-q", image)
        print("pushed", name, tag)


def documents(args, out: dict) -> None:
    target = f"s3://{out['documents_bucket']}/documents/claims"
    aws(args, "s3", "sync", str(ROOT / "data" / "documents" / "claims"), target, "--only-show-errors")
    print("documents uploaded")


def setup(args, out: dict) -> None:
    network = (f"awsvpcConfiguration={{subnets=[{','.join(out['public_subnets'])}],"
               f"securityGroups=[{out['security_groups']['setup']}],assignPublicIp=ENABLED}}")
    overrides = json.dumps({"containerOverrides": [
        {"name": "setup", "command": ["python", "-m", "scripts.cloud_setup", args.task]}]})
    arn = aws(args, "ecs", "run-task", "--cluster", out["cluster"], "--task-definition", "claimsense-setup",
              "--launch-type", "FARGATE", "--network-configuration", network, "--overrides", overrides,
              "--query", "tasks[0].taskArn", "--output", "text")
    aws(args, "ecs", "wait", "tasks-stopped", "--cluster", out["cluster"], "--tasks", arn)
    exit_code = aws(args, "ecs", "describe-tasks", "--cluster", out["cluster"], "--tasks", arn,
                    "--query", "tasks[0].containers[0].exitCode", "--output", "text")
    print(aws(args, "logs", "get-log-events", "--log-group-name", "/claimsense/setup", "--log-stream-name",
              f"setup/setup/{arn.rsplit('/', 1)[-1]}", "--query", "events[].message", "--output", "text"))
    if exit_code != "0":
        raise SystemExit(f"setup task {args.task} failed (exit {exit_code})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("tfvars", "images", "documents", "setup"))
    parser.add_argument("task", nargs="?", default="migrate", choices=("load", "migrate", "oids"))
    parser.add_argument("--tag", default="latest")
    parser.add_argument("--profile", default="personal")
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    load_env()
    if args.step == "tfvars":
        (INFRA / "entra.auto.tfvars").write_text(entra_tfvars(), encoding="utf-8")
        print("wrote infra/entra.auto.tfvars")
        return 0
    {"images": images, "documents": documents, "setup": setup}[args.step](args, outputs())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
