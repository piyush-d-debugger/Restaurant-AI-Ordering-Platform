"""Load the menu (25 dishes + 5 cuisines, with prices) into Firestore. Safe to re-run (merge).

Run from the project root:  python seed/seed_firestore.py
Uses your Application Default Credentials (gcloud auth application-default login).
"""
import json
import os
from pathlib import Path

from google.cloud import firestore

HERE = Path(__file__).parent
PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "")
DB_ID = os.getenv("DB_ID", "(default)")
BUCKET = os.getenv("BUCKET", f"{PROJECT_ID}-food-docs" if PROJECT_ID else "")
if not PROJECT_ID or "your-gcp-project" in PROJECT_ID:
    raise SystemExit("Set GOOGLE_CLOUD_PROJECT in environment before seeding Firestore.")

dishes = json.loads((HERE / "dishes.json").read_text(encoding="utf-8"))
cuisines = json.loads((HERE / "cuisines.json").read_text(encoding="utf-8"))

db = firestore.Client(project=PROJECT_ID, database=DB_ID)
batch = db.batch()
for c in cuisines:
    data = {k: v for k, v in c.items() if k != "id"}
    batch.set(db.collection("cuisines").document(c["id"]), {**data, "updatedAt": firestore.SERVER_TIMESTAMP}, merge=True)
for d in dishes:
    data = {k: v for k, v in d.items() if k != "id"}
    data["files"] = {k: f"gs://{BUCKET}/{v}" for k, v in d["files"].items()}
    batch.set(db.collection("dishes").document(d["id"]), {**data, "updatedAt": firestore.SERVER_TIMESTAMP}, merge=True)
batch.commit()

print("dishes:", db.collection("dishes").count().get()[0][0].value,
      "cuisines:", db.collection("cuisines").count().get()[0][0].value,
      f"(project {PROJECT_ID}, db {DB_ID})")
