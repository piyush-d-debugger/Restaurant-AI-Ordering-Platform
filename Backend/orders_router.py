"""Authenticated customer order-history endpoints."""
from fastapi import APIRouter, Depends, HTTPException
from google.cloud.firestore_v1.base_query import FieldFilter

from auth_utils import get_firestore, verify_firebase_user
from telemetry import get_tracer

router = APIRouter(prefix="/api/orders", tags=["orders"])
tracer = get_tracer("restaurant-backend.orders")


def _serialize_order(doc_id: str, data: dict) -> dict:
    created = data.get("created_at")
    return {
        "order_id": doc_id,
        "items": data.get("items") or [],
        "subtotal_inr": data.get("subtotal_inr"),
        "amount_paise": data.get("amount_paise"),
        "currency": data.get("currency", "INR"),
        "shipping": data.get("shipping") or {},
        "payment_status": data.get("payment_status"),
        "order_status": data.get("order_status", "confirmed"),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else str(created or ""),
    }


@router.get("")
def list_my_orders(user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    with tracer.start_as_current_span("orders.list") as span:
        store = get_firestore()
        docs = store.collection("orders").where(filter=FieldFilter("uid", "==", uid)).stream()
        orders = [_serialize_order(doc.id, doc.to_dict() or {}) for doc in docs]
        orders.sort(key=lambda o: o["created_at"], reverse=True)
        span.set_attribute("orders.count", len(orders))
        return {"orders": orders}


@router.get("/{order_id}")
def get_my_order(order_id: str, user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    with tracer.start_as_current_span("orders.get") as span:
        snap = get_firestore().collection("orders").document(order_id).get()
        if not snap.exists:
            span.set_attribute("orders.found", False)
            raise HTTPException(status_code=404, detail="Order not found")
        data = snap.to_dict() or {}
        if data.get("uid") != uid:
            raise HTTPException(status_code=403, detail="Order does not belong to user")
        span.set_attribute("orders.found", True)
        return _serialize_order(snap.id, data)
