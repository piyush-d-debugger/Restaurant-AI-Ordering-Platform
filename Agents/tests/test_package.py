"""Offline structural checks (syntax, package layout, bundled dish docs)."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_python_syntax():
    for source in ROOT.rglob("*.py"):
        if any(part in {".venv", "venv", "build", "dist", "__pycache__"} for part in source.parts):
            continue
        ast.parse(source.read_text(encoding="utf-8"), filename=str(source))


def test_dish_docs_inventory():
    docs = sorted((ROOT / "restaurant_agents" / "docs").glob("*.md"))
    assert len(docs) == 25
    for prefix in ("north-indian", "south-indian", "indo-chinese", "italian", "tandoor-mughlai"):
        assert sum(p.name.startswith(prefix + "-") for p in docs) == 5


def test_agents_package_present():
    required = [
        ROOT / "restaurant_agents" / "__init__.py",
        ROOT / "restaurant_agents" / "agent.py",
        ROOT / "restaurant_agents" / "callbacks.py",
        ROOT / "restaurant_agents" / "guardrail.py",
        ROOT / "restaurant_agents" / "sales" / "agent.py",
        ROOT / "restaurant_agents" / "payment" / "agent.py",
        ROOT / "restaurant_agents" / "payment" / "tools.py",
        ROOT / "restaurant_agents" / "shared" / "catalog.py",
        ROOT / "restaurant_agents" / "shared" / "order.py",
        ROOT / "pyproject.toml",
        ROOT / "requirements.txt",
        ROOT / "deploy.py",
        ROOT / "test_runtime.py",
        ROOT / "runner.py",
    ]
    for path in required:
        assert path.is_file(), f"Missing expected file: {path}"
