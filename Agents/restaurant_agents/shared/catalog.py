"""Read-only public food-menu tools; never modify Firestore from LLM tools."""
import os
import re
import threading
import time
from functools import lru_cache
from pathlib import Path

try:
    from google.cloud import firestore
    from google.cloud.firestore_v1.base_query import FieldFilter
except ImportError:  # Allows offline smoke tests without google-cloud-firestore installed
    firestore = None

    class FieldFilter:  # type: ignore[no-redef]
        def __init__(self, field_path: str, op_string: str, value: object):
            self.field_path = field_path
            self.op_string = op_string
            self.value = value

from ..config import FIRESTORE_DB, FIRESTORE_PROJECT_ID

CUISINES = ("north-indian", "south-indian", "indo-chinese", "italian", "tandoor-mughlai")
ALLERGENS = ("dairy", "tree-nuts", "wheat", "soy", "egg", "fish", "peanuts")

_DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
_DISH_ID = re.compile(r"(?:%s)-0[1-5]-[a-z0-9-]+" % "|".join(CUISINES))
_CUISINE_ALIASES = {
    "chinese": "indo-chinese",
    "indochinese": "indo-chinese",
    "mughlai": "tandoor-mughlai",
    "tandoor": "tandoor-mughlai",
    "tandoori": "tandoor-mughlai",
    "north": "north-indian",
    "south": "south-indian",
}
_ALLERGEN_ALIASES = {
    "milk": "dairy",
    "lactose": "dairy",
    "nuts": "tree-nuts",
    "nut": "tree-nuts",
    "cashew": "tree-nuts",
    "gluten": "wheat",
    "eggs": "egg",
    "peanut": "peanuts",
    "soya": "soy",
}


@lru_cache(maxsize=1)
def _db():
    if firestore is None:
        raise RuntimeError("Install google-cloud-firestore (`pip install google-cloud-firestore`) to query Firestore.")
    return firestore.Client(project=FIRESTORE_PROJECT_ID, database=FIRESTORE_DB)


def _norm_cuisine(value: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return _CUISINE_ALIASES.get(key, key)


def _public_dish(did: str, p: dict) -> dict | None:
    """Full public view of a dish; hides inactive dishes and internal storage/timestamp fields."""
    if p.get("active") is False:
        return None
    return {
        "id": did,
        "name": str(p.get("name", did)),
        "description": str(p.get("description", "")),
        "cuisineId": str(p.get("cuisineId", "")),
        "cuisine": str(p.get("cuisineName", "")),
        "origin": str(p.get("origin", "")),
        "type": str(p.get("type", "")),
        "isVeg": bool(p.get("isVeg")),
        "isVegan": bool(p.get("isVegan")),
        "isGlutenFree": bool(p.get("isGlutenFree")),
        "spice": p.get("spice") or {},
        "serving": p.get("serving") or {},
        "nutrition": p.get("nutrition") or {},
        "ingredients": p.get("ingredients") or [],
        "allergens": p.get("allergens") or [],
        "dietNotes": str(p.get("dietNotes", "")),
        "info": p.get("info") or [],
        "steps": p.get("steps") or [],
        "servedWith": str(p.get("servedWith", "")),
        "priceInr": float(p["priceInr"]) if p.get("priceInr") else None,
    }


def _summary(d: dict) -> dict:
    """Compact summary view for menu lists."""
    return {
        "id": d["id"],
        "name": d["name"],
        "cuisine": d["cuisine"],
        "description": d["description"],
        "type": d["type"],
        "isVeg": d["isVeg"],
        "isVegan": d["isVegan"],
        "spiceLevel": d["spice"].get("level"),
        "spiceLabel": d["spice"].get("label"),
        "calories": d["nutrition"].get("calories"),
        "allergens": d["allergens"],
        "priceInr": d["priceInr"],
    }


_CACHE_TTL_SECONDS = max(0, int(os.getenv("CATALOG_CACHE_TTL_SECONDS", "300")))
_cache_lock = threading.Lock()
_catalog_cache: dict = {
    "db_fn_id": None,
    "cuisines": None,
    "cuisines_at": 0.0,
    "dishes": None,
    "dishes_at": 0.0,
}


def clear_catalog_cache() -> None:
    """Clear in-memory menu caches (useful for tests or manual refresh)."""
    with _cache_lock:
        _catalog_cache.update({"cuisines": None, "cuisines_at": 0.0, "dishes": None, "dishes_at": 0.0})


def _get_cuisines_cached() -> list[dict]:
    now = time.monotonic()
    cur_db_id = id(_db)
    with _cache_lock:
        if (
            _catalog_cache["db_fn_id"] == cur_db_id
            and _catalog_cache["cuisines"] is not None
            and (now - _catalog_cache["cuisines_at"]) < _CACHE_TTL_SECONDS
        ):
            return list(_catalog_cache["cuisines"])

    rows = []
    for doc in _db().collection("cuisines").stream():
        c = doc.to_dict() or {}
        rows.append({
            "id": doc.id,
            "name": c.get("name", doc.id),
            "order": c.get("order", 99),
            "dishCount": c.get("dishCount", 0),
            "vegCount": c.get("vegCount", 0),
        })
    rows.sort(key=lambda r: r["order"])

    with _cache_lock:
        _catalog_cache["db_fn_id"] = cur_db_id
        _catalog_cache["cuisines"] = rows
        _catalog_cache["cuisines_at"] = time.monotonic()
    return list(rows)


def _get_dishes_cached() -> dict[str, dict]:
    now = time.monotonic()
    cur_db_id = id(_db)
    with _cache_lock:
        if (
            _catalog_cache["db_fn_id"] == cur_db_id
            and _catalog_cache["dishes"] is not None
            and (now - _catalog_cache["dishes_at"]) < _CACHE_TTL_SECONDS
        ):
            return _catalog_cache["dishes"]

    loaded: dict[str, dict] = {}
    for doc in _db().collection("dishes").stream():
        d = _public_dish(doc.id, doc.to_dict() or {})
        if d is not None:
            loaded[doc.id] = d

    with _cache_lock:
        _catalog_cache["db_fn_id"] = cur_db_id
        _catalog_cache["dishes"] = loaded
        _catalog_cache["dishes_at"] = time.monotonic()
    return loaded


def list_cuisines() -> dict:
    """List the available cuisines with dish counts and vegetarian dish counts."""
    rows = _get_cuisines_cached()
    return {"cuisines": rows, "cuisine_ids": [r["id"] for r in rows]}


def get_dish(dish_id: str) -> dict:
    """Return full stored details of one dish ID such as north-indian-01-paneer-butter-masala."""
    dish_id = (dish_id or "").strip().lower()
    if not _DISH_ID.fullmatch(dish_id):
        return {"error": "Invalid dish ID", "dish_ids": []}
    dish = _get_dishes_cached().get(dish_id)
    if dish is None:
        return {"error": "Dish unavailable or not found", "dish_ids": []}
    return {"dish": dish, "dish_ids": [dish_id]}


def get_dish_guide(dish_id: str) -> dict:
    """Return the bundled educational dish guide markdown for a valid dish_id."""
    dish_id = (dish_id or "").strip().lower()
    if not _DISH_ID.fullmatch(dish_id):
        return {"error": "Invalid dish ID", "dish_ids": []}
    path = _DOCS_DIR / f"{dish_id}.md"
    if not path.is_file():
        return {"error": "Dish guide not found", "dish_ids": []}
    return {
        "dish_id": dish_id,
        "dish_ids": [dish_id],
        "source": path.name,
        "content": path.read_text(encoding="utf-8")[:3500],
    }


def search_dishes(
    cuisine: str = "",
    is_veg: bool | None = None,
    min_spice: int = 0,
    max_spice: int = 5,
    max_calories: int = 100000,
    max_price: int = 100000,
    exclude_allergens: list[str] | None = None,
    use_case: str = "",
) -> dict:
    """Search dishes by cuisine, veg/non-veg, spice level (0-5), calories, price in INR and allergens.

    Cuisine: north-indian, south-indian, indo-chinese, italian, tandoor-mughlai or blank for all.
    Allergens to exclude: dairy, tree-nuts, wheat, soy, egg, fish, peanuts.
    """
    cuisine = _norm_cuisine(cuisine)
    if cuisine and cuisine not in CUISINES:
        return {"error": "Unknown cuisine", "dishes": [], "dish_ids": []}
    if not 0 <= min_spice <= max_spice <= 5 or max_calories < 0 or max_price < 0:
        return {"error": "Invalid spice, calorie or price range", "dishes": [], "dish_ids": []}

    avoid = set()
    for a in exclude_allergens or []:
        key = re.sub(r"[^a-z]+", "-", str(a).lower()).strip("-")
        key = _ALLERGEN_ALIASES.get(key, key)
        if key not in ALLERGENS:
            return {"error": f"Unknown allergen: {a}", "dishes": [], "dish_ids": []}
        avoid.add(key)

    all_dishes = _get_dishes_cached().values()
    records = []
    for d in all_dishes:
        if cuisine and d["cuisineId"] != cuisine:
            continue
        if is_veg is not None and d["isVeg"] != bool(is_veg):
            continue
        level = d["spice"].get("level", 0)
        if not min_spice <= level <= max_spice:
            continue
        if (d["nutrition"].get("calories") or 0) > max_calories:
            continue
        if max_price < 100000 and (d["priceInr"] is None or d["priceInr"] > max_price):
            continue
        if avoid & set(d["allergens"]):
            continue
        records.append(d)

    keywords = re.findall(r"[a-z0-9]+", (use_case or "").lower())
    stop = {"the", "for", "and", "with", "under", "best", "need", "want", "good", "use", "something"}
    aliases = {"appetizer": "starter", "lunch": "main", "dinner": "main", "noodle": "noodles", "protein": "protein"}

    def score(d: dict) -> int:
        corpus = " ".join([
            d["name"],
            d["description"],
            d["type"],
            d["servedWith"],
            " ".join(d["ingredients"]),
            " ".join(d["info"]),
        ]).lower()
        return sum(1 for w in keywords if w not in stop and aliases.get(w, w) in corpus)

    records.sort(key=lambda d: (-score(d), d["name"]))
    results = [_summary(d) for d in records[:25]]
    out = {
        "dishes": results,
        "dish_ids": [r["id"] for r in results],
        "total_matches": len(records),
        "filters": {
            "cuisine": cuisine,
            "is_veg": is_veg,
            "min_spice": min_spice,
            "max_spice": max_spice,
            "max_calories": max_calories,
            "max_price": max_price,
            "exclude_allergens": sorted(avoid),
        },
    }
    if avoid:
        out["note"] = "Allergen data is approximate; always confirm with the restaurant before ordering."
    return out


def compare_dishes(dish_ids: list[str]) -> dict:
    """Compare 2 to 3 real dish IDs side by side using stored nutrition, spice and allergen data."""
    if not 2 <= len(dish_ids or []) <= 3:
        return {"error": "Provide 2 or 3 dish IDs", "dish_ids": []}
    results = [get_dish(did) for did in dish_ids]
    found = []
    for r in results:
        if "dish" in r:
            d = r["dish"]
            found.append({
                **_summary(d),
                "nutrition": d["nutrition"],
                "serving": d["serving"],
                "ingredients": d["ingredients"],
                "isGlutenFree": d["isGlutenFree"],
            })
    return {
        "dishes": found,
        "dish_ids": [x["id"] for x in found],
        "missing": [did for did, r in zip(dish_ids, results) if "dish" not in r],
    }
