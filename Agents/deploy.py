"""Deploy the Restaurant Bot multi-agent system to Vertex AI Agent Runtime.

Builds `restaurant_agents` as an installable wheel (including bundled dish docs)
and deploys `AdkApp(agent=root_agent)` using `client.agent_engines.create(...)`.
Sessions and Memory Bank are wired automatically by AdkApp on Agent Runtime.

Run from the repository root:
    python deploy.py           # creates a new Agent Runtime resource
    python deploy.py --update  # updates the resource in runtime-info.json
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

parser = argparse.ArgumentParser(description="Deploy or update Restaurant Bot on Agent Runtime")
parser.add_argument("--update", action="store_true", help="Update existing resource from runtime-info.json")
args = parser.parse_args()

PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
REGION = os.getenv("AGENT_RUNTIME_LOCATION", "us-central1")
BUCKET = os.environ.get("STAGING_BUCKET", "")
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
MODEL_LOCATION = os.getenv("GEMINI_LOCATION", "global")
DB_ID = os.getenv("DB_ID", "(default)")
DISPLAY_NAME = os.getenv("AGENT_DISPLAY_NAME", "Restaurant Bot - Multi Agent")

if not PROJECT or "your-gcp-project" in PROJECT:
    raise SystemExit("Set GOOGLE_CLOUD_PROJECT in .env or environment before deploying.")
if not BUCKET.startswith("gs://") or "your-staging-bucket" in BUCKET:
    raise SystemExit("Set STAGING_BUCKET in .env or environment (must start with gs://).")

# Local import environment; managed runtime injects GOOGLE_CLOUD_PROJECT automatically.
os.environ.update({
    "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
    "GOOGLE_GENAI_USE_ENTERPRISE": "FALSE",
    "GOOGLE_CLOUD_PROJECT": PROJECT,
    "GEMINI_MODEL": MODEL,
    "GEMINI_LOCATION": MODEL_LOCATION,
    "DB_ID": DB_ID,
})
os.environ.pop("GOOGLE_API_KEY", None)
os.environ.pop("GEMINI_API_KEY", None)

ENV_VARS = {
    "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
    "GOOGLE_GENAI_USE_ENTERPRISE": "FALSE",
    "GEMINI_MODEL": MODEL,
    "GEMINI_LOCATION": MODEL_LOCATION,
    "FIRESTORE_PROJECT_ID": PROJECT,
    "DB_ID": DB_ID,
    "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY", "true"),
    "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": os.getenv("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "false"),
}

requirements_file = BASE_DIR / "requirements.txt"
pyproject_file = BASE_DIR / "pyproject.toml"
package_dir = BASE_DIR / "restaurant_agents"
for path in (requirements_file, pyproject_file, package_dir):
    if not path.exists():
        raise SystemExit(f"Required project file/folder missing: {path}")

raw_requirements = [
    line.strip()
    for line in requirements_file.read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.lstrip().startswith("#")
]
for req in raw_requirements:
    if req.startswith(("/Users/", "/home/", "file://", "C:\\", "c:\\")):
        raise SystemExit(f"Remove machine-specific requirement: {req}")

# Exclude build-only tools from remote runtime requirements.
requirements = [
    req for req in raw_requirements
    if not req.lower().startswith(("build", "pytest"))
]

dist_dir = BASE_DIR / "dist"
dist_dir.mkdir(exist_ok=True)
print("Building fresh restaurant_agents wheel...", flush=True)
subprocess.run(
    [sys.executable, "-m", "build", "--wheel", "--outdir", str(dist_dir), str(BASE_DIR)],
    check=True,
    cwd=str(BASE_DIR),
)

wheels = sorted(
    dist_dir.glob("restaurant_bot_agents-*.whl"),
    key=lambda p: p.stat().st_mtime,
)
if not wheels:
    raise SystemExit("Wheel not found in dist/. Check pyproject.toml.")

source_wheel = wheels[-1].resolve()
with ZipFile(source_wheel) as archive:
    members = set(archive.namelist())
    required_members = {
        "restaurant_agents/__init__.py",
        "restaurant_agents/agent.py",
        "restaurant_agents/sales/agent.py",
        "restaurant_agents/payment/agent.py",
        "restaurant_agents/guardrail.py",
        "restaurant_agents/callbacks.py",
    }
    missing = sorted(required_members - members)
    if missing:
        raise SystemExit(f"Wheel is missing required files: {missing}")

deployment_wheel = BASE_DIR / source_wheel.name
shutil.copy2(source_wheel, deployment_wheel)
wheel_requirement = f"./{deployment_wheel.name}"
requirements.append(wheel_requirement)

os.chdir(BASE_DIR)

import vertexai  # noqa: E402
from vertexai.agent_engines import AdkApp  # noqa: E402
from restaurant_agents.agent import root_agent  # noqa: E402

client = vertexai.Client(project=PROJECT, location=REGION)
app = AdkApp(agent=root_agent)

print("=" * 64)
print("Deploying Restaurant Bot Multi-Agent Runtime")
print("Project:        ", PROJECT)
print("Runtime region: ", REGION)
print("Firestore DB:   ", DB_ID)
print("Gemini model:   ", MODEL, f"({MODEL_LOCATION})")
print("Staging bucket: ", BUCKET)
print("Wheel:          ", wheel_requirement)
print("=" * 64, flush=True)

deploy_config = {
    "display_name": DISPLAY_NAME,
    "description": (
        "Restaurant Supervisor coordinating Firestore Sales/Menu Agent and "
        "Checkout Proposal Payment Agent with guardrails and Memory Bank."
    ),
    "requirements": requirements,
    "extra_packages": [wheel_requirement],
    "staging_bucket": BUCKET,
    "env_vars": ENV_VARS,
}

info_file = BASE_DIR / "runtime-info.json"
if args.update:
    if not info_file.is_file():
        raise SystemExit("Cannot use --update: runtime-info.json does not exist yet.")
    target_name = json.loads(info_file.read_text(encoding="utf-8"))["resource_name"]
    print(f"Updating existing Agent Runtime: {target_name}", flush=True)
    remote = client.agent_engines.update(
        name=target_name,
        agent=app,
        config=deploy_config,
    )
else:
    remote = client.agent_engines.create(
        agent=app,
        config=deploy_config,
    )

resource = str(remote.api_resource.name)
engine_id = resource.split("/")[-1]
info = {
    "resource_name": resource,
    "engine_id": engine_id,
    "project": PROJECT,
    "location": REGION,
    "deployed_at_utc": datetime.now(timezone.utc).isoformat(),
}

output = BASE_DIR / "runtime-info.json"
if output.exists():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    shutil.copy2(output, BASE_DIR / f"runtime-info-{stamp}.json")
output.write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")

print("\nAGENT RUNTIME DEPLOYED")
print("Resource:       ", resource)
print("AGENT_ENGINE_ID:", engine_id)
print("Saved:          ", output)
