"""Session-state order (cart) tools.

The order lives in ADK session state under STATE_KEY as {dish_id: quantity}.
Prices are always read from Firestore, never supplied by the LLM.
"""
from google.adk.tools import ToolContext

from .catalog import get_dish

STATE_KEY = "order"
MAX_PER_DISH = 10
MAX_DISTINCT = 15


def snapshot(order: dict) -> dict:
    """Build a priced order summary from live Firestore dish records."""
    items, count, subtotal = [], 0, 0.0
    for dish_id, qty in order.items():
        res = get_dish(dish_id)
        if "dish" not in res:
            continue
        d = res["dish"]
        price = d.get("priceInr")
        line = round(price * qty, 2) if price else None
        items.append({
            "dish_id": dish_id,
            "name": d["name"],
            "quantity": qty,
            "unit_price_inr": price,
            "line_total_inr": line,
            "isVeg": d["isVeg"],
            "allergens": d["allergens"],
        })
        count += qty
        subtotal += line or 0
    return {"items": items, "item_count": count, "subtotal_inr": round(subtotal, 2)}


def _result(order: dict, message: str) -> dict:
    snap = snapshot(order)
    return {
        "status": "ok",
        "message": message,
        "ui_action": {"type": "ORDER_UPDATED"},
        "order": snap,
        "dish_ids": [item["dish_id"] for item in snap["items"]],
    }


def add_to_order(dish_id: str, quantity: int = 1, tool_context: ToolContext = None) -> dict:
    """Add a menu dish to the customer's current order (not yet paid). Quantity 1-10 per dish."""
    dish_id = (dish_id or "").strip().lower()
    if not isinstance(quantity, int) or not 1 <= quantity <= MAX_PER_DISH:
        return {"error": f"Quantity must be between 1 and {MAX_PER_DISH}"}
    res = get_dish(dish_id)
    if "dish" not in res:
        return {"error": res["error"]}
    if not res["dish"].get("priceInr"):
        return {"error": "Price is not available for this dish. Please ask the restaurant."}
    order = dict(tool_context.state.get(STATE_KEY) or {})
    if dish_id not in order and len(order) >= MAX_DISTINCT:
        return {"error": f"An order can have at most {MAX_DISTINCT} different dishes"}
    new_qty = order.get(dish_id, 0) + quantity
    if new_qty > MAX_PER_DISH:
        return {"error": f"At most {MAX_PER_DISH} of one dish per order (already have {order.get(dish_id, 0)})"}
    order[dish_id] = new_qty
    tool_context.state[STATE_KEY] = order
    return _result(order, f"Added {quantity} x {res['dish']['name']}")


def remove_from_order(dish_id: str, quantity: int = 0, tool_context: ToolContext = None) -> dict:
    """Remove a dish from the current order. quantity=0 removes it completely; otherwise subtracts quantity."""
    dish_id = (dish_id or "").strip().lower()
    order = dict(tool_context.state.get(STATE_KEY) or {})
    if dish_id not in order:
        return {"error": "That dish is not in the order"}
    if not isinstance(quantity, int) or quantity < 0:
        return {"error": "Quantity must be 0 (remove all) or a positive number"}
    left = order[dish_id] - quantity if quantity else 0
    if left > 0:
        order[dish_id] = left
    else:
        del order[dish_id]
    tool_context.state[STATE_KEY] = order
    return _result(order, "Order updated")


def view_order(tool_context: ToolContext = None) -> dict:
    """Show the current order with live prices and subtotal."""
    order = dict(tool_context.state.get(STATE_KEY) or {})
    if not order:
        return {
            "status": "ok",
            "message": "The order is empty",
            "order": {"items": [], "item_count": 0, "subtotal_inr": 0},
        }
    return _result(order, "Current order")


def clear_order(tool_context: ToolContext = None) -> dict:
    """Empty the current order."""
    tool_context.state[STATE_KEY] = {}
    return _result({}, "Order cleared")
