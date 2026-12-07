# Restaurant Bot — Multi-Agent ADK Runtime + Cloud Run FastAPI Bridge

Architecture modeled on **Implovate TechStore AI**:

- **Vertex AI Agent Runtime** (`restaurant_agents/`):
  - `restaurant_supervisor` (`root_agent`): delegates between specialist sub-agents, enforces safety/accuracy, and runs `PreloadMemoryTool` + `save_memories` (`after_agent_callback` for Memory Bank).
  - `sales_agent`: read-only Firestore menu discovery (`cuisines`, `dishes`), dietary/allergen/nutrition lookup, dish guides (`restaurant_agents/docs/*.md`), and session-state order building (`ORDER_UPDATED`).
  - `payment_agent`: reads the shared session order and creates a reviewable `CHECKOUT_REVIEW` proposal + payment guidance. Never charges cards or marks orders paid.
  - `food_guardrail` (`before_model_callback`): attached to **all three** agents (supervisor, sales, payment) with per-invocation deduplication (`guard_inv`) to block prompt injections, repeat spam, budget abuse, and off-topic queries.
- **Cloud Run FastAPI Bridge** (`cloud_run_bridge/`):
  - Verifies Firebase ID tokens, creates/reuses Agent Runtime sessions per verified `uid`, streams events, and returns `{reply, message, sessionId, ui_action, dish_ids, order}`.

## Project Layout

```text
restaurant_agents/
  agent.py            # Supervisor root_agent
  config.py           # Project, DB_ID, Vertex AI Gemini config
  callbacks.py        # after_agent_callback -> Memory Bank (skips if guard_strikes > 0)
  guardrail.py        # before_model_callback attached to supervisor, sales, payment
  shared/
    catalog.py        # Read-only Firestore dishes/cuisines + bundled dish guides
    order.py          # Session-state cart tools (ORDER_UPDATED)
  sales/agent.py      # Sales & Menu sub-agent
  payment/
    agent.py          # Checkout coordinator sub-agent
    tools.py          # prepare_checkout_request (CHECKOUT_REVIEW), get_payment_guidance
  docs/               # 25 bundled dish markdown guides
cloud_run_bridge/     # Standalone FastAPI gateway for Cloud Run
seed/                 # cuisines.json, dishes.json (with priceInr), seed_firestore.py
tests/                # test_package.py + offline multi-agent smoke_test.py
deploy.py             # Builds wheel -> deploys AdkApp to Agent Runtime -> writes runtime-info.json
runner.py             # Local CLI runner (InMemory locally; VertexAiSessionService + MemoryBank if AGENT_ENGINE_ID set)
test_runtime.py       # Remote smoke test against deployed runtime-info.json
```

## 1. Local Setup (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
gcloud auth application-default login
```

Verify your Firestore `dishes` documents have `priceInr` (and nutrition/steps fields). If not, run the idempotent merge seeder:

```powershell
python seed/seed_firestore.py
```

## 2. Offline Tests (No Cloud / No Cost)

```powershell
pytest tests/test_package.py
python tests/smoke_test.py
```

## 3. Run Locally

```powershell
python runner.py     # uses InMemorySessionService + InMemoryMemoryService when AGENT_ENGINE_ID is unset
adk web              # optional ADK dev UI
```

## 4. Deploy to Vertex AI Agent Runtime (Wheel Deployment)

Create a GCS staging bucket (once) and set `STAGING_BUCKET` in `.env`:

```powershell
gcloud storage buckets create gs://YOUR-UNIQUE-RESTAURANT-STAGING-BUCKET --location=us-central1
python deploy.py
```

`deploy.py` builds `restaurant_bot_agents-1.0.0-py3-none-any.whl`, uploads it via `extra_packages`, deploys `AdkApp(agent=root_agent)` (which wires `VertexAiSessionService` and `VertexAiMemoryBankService` on Agent Runtime), and saves `runtime-info.json`.

## 5. Test Deployed Agent Runtime Remotely

```powershell
python test_runtime.py --verbose
```

Or run `runner.py` with `AGENT_ENGINE_ID` set in `.env` to test managed `VertexAiSessionService` + `VertexAiMemoryBankService` interactively.

## 6. Deploy Cloud Run FastAPI Bridge

See `cloud_run_bridge/README.md`. Pass the `resource_name` from `runtime-info.json` as `AGENT_RUNTIME_RESOURCE`.

### Required IAM Roles

- **Agent Runtime Service Account** (`service-<PROJECT_NUMBER>@gcp-sa-aiplatform-re.iam.gserviceaccount.com`):
  - `roles/datastore.user` (or `roles/datastore.viewer` for read-only Firestore menu access)
  - `roles/aiplatform.user`
- **Cloud Run Service Account**:
  - `roles/aiplatform.user` (to query the deployed Agent Runtime resource)
