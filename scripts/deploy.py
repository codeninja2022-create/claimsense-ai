"""Deploy steps that are not Terraform. Run from the repository root with profile "personal".

    python -m scripts.deploy tfvars       # write infra/entra.auto.tfvars from .env (identifiers only)
    python -m scripts.deploy images       # build and push api, setup and web
    python -m scripts.deploy documents    # upload the synthetic document text to S3
    python -m scripts.deploy setup load   # run the one-off task: load | migrate | oids
    python -m scripts.deploy github       # set the GitHub repository secrets the CI deploy job reads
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


def build_and_push(repos: dict, tags: list[str], url: str) -> None:
    """Used from a laptop (`images`) and from CI (scripts/ci_deploy.py). Docker must already be logged in."""
    web_args = {f"VITE_{n}": os.environ.get(n) or os.environ[f"VITE_{n}"]          # CI sets the VITE_ names
                   for n in ("ENTRA_TENANT_ID", "ENTRA_WEB_CLIENT_ID", "ENTRA_API_CLIENT_ID")}
    web_args |= {
                "VITE_ENTRA_API_SCOPE": os.getenv("ENTRA_API_SCOPE") or os.getenv("VITE_ENTRA_API_SCOPE", ""),
                "VITE_REDIRECT_URI": url, "VITE_API_URL": "/"}
    builds = {"api": ["."],
              "setup": ["-f", "Dockerfile.setup", "--build-arg", f"API_IMAGE={repos['api']}:{tags[0]}", "."],
              "web": [*(a for k, v in web_args.items() for a in ("--build-arg", f"{k}={v}")), "./frontend"]}
    for name, extra in builds.items():
        named = [f"{repos[name]}:{tag}" for tag in tags]
        run("docker", "build", "-q", *(a for image in named for a in ("-t", image)), *extra, cwd=ROOT)
        for image in named:
            run("docker", "push", "-q", image)
        print("pushed", name)


def images(args, out: dict) -> None:
    repos = out["repositories"]
    run("docker", "login", "--username", "AWS", "--password-stdin", repos["api"].split("/")[0],
        input=aws(args, "ecr", "get-login-password"))
    build_and_push(repos, [args.tag], out["url"])


def github_secrets(out: dict, env=os.environ) -> dict[str, str]:
    """What the CI deploy job needs. Identifiers and addresses, kept as secrets so public logs mask them."""
    found = {"AWS_DEPLOY_ROLE_ARN": out["deploy_role_arn"], "APP_URL": out["url"], "ALB_DNS": out["alb_dns"],
             "DEPLOY_NETWORK": json.dumps({"subnets": out["public_subnets"],
                                           "securityGroups": [out["security_groups"]["setup"]]})}
    for name in ("ENTRA_TENANT_ID", "ENTRA_WEB_CLIENT_ID", "ENTRA_API_CLIENT_ID"):
        found["VITE_" + name] = env[name]
    if env.get("ENTRA_API_SCOPE"):
        found["VITE_ENTRA_API_SCOPE"] = env["ENTRA_API_SCOPE"]
    return found


def github(args, out: dict) -> None:
    for name, value in github_secrets(out).items():
        run("gh", "secret", "set", name, input=value, cwd=ROOT)          # on stdin, never on the command line
        print("set", name)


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
    parser.add_argument("step", choices=("tfvars", "images", "documents", "setup", "github"))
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
    {"images": images, "documents": documents, "setup": setup, "github": github}[args.step](args, outputs())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
