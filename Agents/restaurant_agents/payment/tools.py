"""Checkout proposal tools only. The LLM cannot write orders or confirm payment."""
from google.adk.tools import ToolContext

from ..shared.order import STATE_KEY, snapshot


def prepare_checkout_request(tool_context: ToolContext = None) -> dict:
    """Prepare a reviewable checkout proposal from the current session order.

    Does not create a paid order, charge money, or reserve anything.
    Requires customer confirmation on the checkout page.
    """
    order = dict((tool_context.state if tool_context else {}).get(STATE_KEY) or {})
    if not order:
        return {"error": "The order is empty. Add dishes first."}
    snap = snapshot(order)
    if not snap["items"]:
        return {"error": "None of the dishes in the order are currently available."}
    unpriced = [i["name"] for i in snap["items"] if i["unit_price_inr"] is None]
    if unpriced:
        return {"error": "Price is not available for: " + ", ".join(unpriced)}
    allergens = sorted({a for i in snap["items"] for a in i["allergens"]})
    return {
        "status": "requires_user_confirmation",
        "ui_action": {
            "type": "CHECKOUT_REVIEW",
            "items": [{"dish_id": i["dish_id"], "quantity": i["quantity"]} for i in snap["items"]],
        },
        "dish_ids": [i["dish_id"] for i in snap["items"]],
        "preview": {
            "items": snap["items"],
            "item_count": snap["item_count"],
            "estimated_subtotal_inr": snap["subtotal_inr"],
            "allergens_in_order": allergens,
        },
        "warning": (
            "This is an order preview only — final prices, taxes, delivery fees, and availability "
            "will be confirmed on our checkout page before payment. "
            "Allergen data is approximate; please confirm with the restaurant."
        ),
    }


def get_payment_guidance() -> dict:
    """Explain the secure payment workflow in customer-friendly language."""
    return {
        "steps": [
            "Review your dishes, delivery address, and phone number on our checkout page",
            "Check your final order total including any applicable taxes and delivery charges",
            "Proceed to the payment page to complete your payment securely",
            "Your order is confirmed as soon as payment goes through",
        ],
        "warning": "Never share card numbers, CVV, OTP, UPI PIN, or banking passwords in chat.",
    }
