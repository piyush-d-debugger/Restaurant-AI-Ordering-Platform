"""Razorpay TEST MODE checkout endpoints for the Restaurant Bot Cloud Run Backend.

Accepts multi-dish orders (matching CHECKOUT_REVIEW items) or single-dish orders,
recomputes canonical prices server-side from Firestore `dishes`, creates Razorpay test
orders, verifies HMAC signatures + captured status, and transactionally records `orders`.
Deliberately refuses `rzp_live_` keys.
"""
import hashlib
import hmac
import logging
import os
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from fastapi import APIRouter, Depends, HTTPException
from google.cloud import firestore
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

from auth_utils import get_firestore, verify_firebase_user
from telemetry import get_tracer

router = APIRouter(prefix="/api/payments", tags=["payments"])
log = logging.getLogger("restaurant.payments")
tracer = get_tracer("restaurant-backend.payments")

DISH_ID_PATTERN = r"^(?:north-indian|south-indian|indo-chinese|italian|tandoor-mughlai)-0[1-5]-[a-z0-9-]+$"


class Shipping(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    phone: str = Field(min_length=10, max_length=17)
    address: str = Field(min_length=5, max_length=240)
    city: str = Field(min_length=2, max_length=80)
    state: str = Field(min_length=2, max_length=80)
    pincode: str = Field(pattern=r"^\d{6}$")


class OrderItem(BaseModel):
    dish_id: str = Field(pattern=DISH_ID_PATTERN)
    quantity: int = Field(ge=1, le=10)


class CheckoutRequest(BaseModel):
    items: list[OrderItem] = Field(min_length=1, max_length=15)
    shipping: Shipping


class VerifyRequest(BaseModel):
    checkout_intent_id: str = Field(min_length=1, max_length=120)
    razorpay_order_id: str = Field(min_length=1, max_length=120)
    razorpay_payment_id: str = Field(min_length=1, max_length=120)
    razorpay_signature: str = Field(min_length=32, max_length=200)


def gateway():
    key = os.environ.get("RAZORPAY_KEY_ID", "").strip()
    secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
    if not key.startswith("rzp_test_") or not secret:
        raise HTTPException(status_code=503, detail="Razorpay test gateway not configured")
    import razorpay
    return key, secret, razorpay.Client(auth=(key, secret))


def to_paise(amount_inr: Decimal) -> int:
    paise = int((amount_inr * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if paise <= 0 or paise > 100_000_000:
        raise HTTPException(status_code=400, detail="Invalid server-side order total")
    return paise


@router.post("/create-order")
def create_order(body: CheckoutRequest, user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    if not re.fullmatch(r"[+\d\s()-]{10,17}", body.shipping.phone):
        raise HTTPException(status_code=422, detail="Invalid phone number")

    with tracer.start_as_current_span("payments.create_order") as span:
        # Merge duplicate dish_ids in request so total quantity per dish stays <= 10.
        merged: dict[str, int] = {}
        for item in body.items:
            merged[item.dish_id] = merged.get(item.dish_id, 0) + item.quantity
            if merged[item.dish_id] > 10:
                raise HTTPException(status_code=422, detail=f"Quantity limit (10) exceeded for {item.dish_id}")

        store = get_firestore()
        priced_items = []
        total_inr = Decimal("0")

        for dish_id, qty in merged.items():
            snap = store.collection("dishes").document(dish_id).get()
            if not snap.exists:
                raise HTTPException(status_code=404, detail=f"Dish not found: {dish_id}")
            dish = snap.to_dict() or {}
            if dish.get("active") is False:
                raise HTTPException(status_code=409, detail=f"Dish unavailable: {dish_id}")
            raw_price = dish.get("priceInr")
            if raw_price is None or float(raw_price) <= 0:
                raise HTTPException(status_code=409, detail=f"Price unavailable for: {dish_id}")
            unit_price = Decimal(str(raw_price))
            line_total = unit_price * Decimal(qty)
            total_inr += line_total
            priced_items.append({
                "dish_id": dish_id,
                "name": str(dish.get("name", dish_id)),
                "quantity": qty,
                "unit_price_inr": float(unit_price),
                "line_total_inr": float(line_total),
            })

        amount_paise = to_paise(total_inr)
        span.set_attribute("order.item_count", sum(merged.values()))
        span.set_attribute("order.amount_paise", amount_paise)
        span.set_attribute("order.currency", "INR")
        key, _secret, client = gateway()

        intent_ref = store.collection("checkout_intents").document()
        created = datetime.now(timezone.utc)
        intent_ref.set({
            "uid": uid,
            "items": priced_items,
            "subtotal_inr": float(total_inr),
            "amount_paise": amount_paise,
            "currency": "INR",
            "shipping": body.shipping.model_dump(),
            "status": "creating",
            "created_at": created,
        })

        try:
            with tracer.start_as_current_span("payments.razorpay_order_create"):
                order = client.order.create({
                    "amount": amount_paise,
                    "currency": "INR",
                    "receipt": intent_ref.id[:40],
                    "notes": {"checkout_intent_id": intent_ref.id, "uid": uid},
                })
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, "razorpay_order_create_failed"))
            log.exception("Razorpay test order creation failed")
            intent_ref.update({"status": "order_creation_failed"})
            raise HTTPException(status_code=502, detail="Payment gateway could not create an order") from None

        intent_ref.update({"status": "pending_payment", "razorpay_order_id": order["id"]})
        return {
            "checkout_intent_id": intent_ref.id,
            "razorpay_order_id": order["id"],
            "key_id": key,
            "amount_paise": amount_paise,
            "currency": "INR",
            "items": priced_items,
            "subtotal_inr": float(total_inr),
        }


@router.post("/verify")
def verify_payment(body: VerifyRequest, user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    with tracer.start_as_current_span("payments.verify") as span:
        span.set_attribute("payments.mode", "test")
        store = get_firestore()
        ref = store.collection("checkout_intents").document(body.checkout_intent_id)
        snapshot = ref.get()
        if not snapshot.exists:
            raise HTTPException(status_code=404, detail="Checkout intent not found")
        intent = snapshot.to_dict() or {}
        if intent.get("uid") != uid:
            raise HTTPException(status_code=403, detail="Checkout does not belong to user")
        if intent.get("razorpay_order_id") != body.razorpay_order_id:
            raise HTTPException(status_code=400, detail="Payment order ID mismatch")

        _key, secret, client = gateway()
        expected = hmac.new(
            secret.encode(),
            f"{body.razorpay_order_id}|{body.razorpay_payment_id}".encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, body.razorpay_signature):
            span.set_status(Status(StatusCode.ERROR, "invalid_signature"))
            raise HTTPException(status_code=400, detail="Invalid payment signature")

        try:
            with tracer.start_as_current_span("payments.razorpay_payment_fetch"):
                pay = client.payment.fetch(body.razorpay_payment_id)
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, "razorpay_fetch_failed"))
            log.exception("Razorpay fetch failed")
            raise HTTPException(status_code=502, detail="Could not verify payment at provider") from None

        if (
            pay.get("order_id") != body.razorpay_order_id
            or pay.get("currency") != "INR"
            or int(pay.get("amount", -1)) != int(intent["amount_paise"])
        ):
            span.set_status(Status(StatusCode.ERROR, "provider_metadata_mismatch"))
            raise HTTPException(status_code=400, detail="Provider payment metadata mismatch")

        if pay.get("status") != "captured":
            span.set_attribute("payments.captured", False)
            return {"status": "pending", "message": "Payment not captured yet. Check order status before retrying."}

        order_ref = store.collection("orders").document(body.checkout_intent_id)

        @firestore.transactional
        def commit_order(transaction):
            fresh = order_ref.get(transaction=transaction)
            if fresh.exists:
                return
            transaction.set(order_ref, {
                "uid": uid,
                "items": intent["items"],
                "subtotal_inr": intent["subtotal_inr"],
                "amount_paise": intent["amount_paise"],
                "currency": "INR",
                "shipping": intent["shipping"],
                "payment_status": "paid_test",
                "order_status": "confirmed",
                "razorpay_order_id": body.razorpay_order_id,
                "razorpay_payment_id": body.razorpay_payment_id,
                "created_at": firestore.SERVER_TIMESTAMP,
            })
            transaction.update(ref, {"status": "paid_test", "razorpay_payment_id": body.razorpay_payment_id})

        with tracer.start_as_current_span("payments.commit_order"):
            commit_order(store.transaction())
        span.set_attribute("payments.captured", True)
        span.set_attribute("order.amount_paise", int(intent["amount_paise"]))
        return {"status": "paid", "order_id": order_ref.id, "mode": "test"}
