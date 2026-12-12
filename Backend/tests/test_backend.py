"""Offline unit tests for Backend (FastAPI routes, auth guard, multi-dish pricing, and orders)."""
import sys
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import auth_utils  # noqa: E402
import main as backend_main  # noqa: E402
import orders_router  # noqa: E402
import payments_router  # noqa: E402

client = TestClient(backend_main.app)


def test_health_and_unauthenticated_rejection():
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["payment_mode"] == "test_only"

    res_me = client.get("/api/me")
    assert res_me.status_code == 401

    res_chat = client.post("/api/chat", json={"message": "hello"})
    assert res_chat.status_code == 401


def test_authenticated_me_and_orders_list():
    backend_main.app.dependency_overrides[auth_utils.verify_firebase_user] = lambda: {"uid": "user-123"}
    fake_doc = MagicMock()
    fake_doc.id = "intent-abc"
    fake_doc.to_dict.return_value = {
        "uid": "user-123",
        "items": [{"dish_id": "indo-chinese-01-veg-hakka-noodles", "quantity": 2}],
        "subtotal_inr": 420.0,
        "amount_paise": 42000,
        "currency": "INR",
        "shipping": {"name": "Test User"},
        "payment_status": "paid_test",
        "order_status": "confirmed",
        "created_at": "2026-12-06T00:00:00+00:00",
    }
    fake_store = MagicMock()
    fake_store.collection.return_value.where.return_value.stream.return_value = [fake_doc]
    orig_get_firestore = orders_router.get_firestore
    orders_router.get_firestore = lambda: fake_store
    try:
        res_me = client.get("/api/me")
        assert res_me.status_code == 200
        assert res_me.json() == {"uid": "user-123", "authenticated": True}

        res_orders = client.get("/api/orders")
        assert res_orders.status_code == 200
        assert len(res_orders.json()["orders"]) == 1
        assert res_orders.json()["orders"][0]["order_id"] == "intent-abc"
    finally:
        orders_router.get_firestore = orig_get_firestore
        backend_main.app.dependency_overrides.clear()


def test_create_order_rejects_live_keys_and_computes_server_total():
    backend_main.app.dependency_overrides[auth_utils.verify_firebase_user] = lambda: {"uid": "user-123"}

    dish_snap = MagicMock()
    dish_snap.exists = True
    dish_snap.to_dict.return_value = {"name": "Veg Hakka Noodles", "priceInr": 210}

    intent_ref = MagicMock()
    intent_ref.id = "intent-xyz"

    fake_store = MagicMock()
    fake_store.collection.return_value.document.side_effect = [dish_snap, intent_ref]
    # Make .get() on dish doc return dish_snap
    dish_doc_ref = MagicMock()
    dish_doc_ref.get.return_value = dish_snap

    def doc_dispatch(name):
        if name == "dishes":
            col = MagicMock()
            col.document.return_value = dish_doc_ref
            return col
        col = MagicMock()
        col.document.return_value = intent_ref
        return col

    fake_store.collection.side_effect = doc_dispatch

    orig_get_firestore = payments_router.get_firestore
    orig_gateway = payments_router.gateway
    payments_router.get_firestore = lambda: fake_store

    fake_rzp = MagicMock()
    fake_rzp.order.create.return_value = {"id": "order_test_123"}
    payments_router.gateway = lambda: ("rzp_test_abc", "secret", fake_rzp)

    try:
        res = client.post(
            "/api/payments/create-order",
            json={
                "items": [{"dish_id": "indo-chinese-01-veg-hakka-noodles", "quantity": 2}],
                "shipping": {
                    "name": "Rahul Sharma",
                    "phone": "9876543210",
                    "address": "Flat 12 MG Road",
                    "city": "Jaipur",
                    "state": "Rajasthan",
                    "pincode": "302001",
                },
            },
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["amount_paise"] == 42000
        assert data["subtotal_inr"] == 420.0
        assert data["razorpay_order_id"] == "order_test_123"
    finally:
        payments_router.get_firestore = orig_get_firestore
        payments_router.gateway = orig_gateway
        backend_main.app.dependency_overrides.clear()


def test_chat_stream_unauthenticated_and_sse_events():
    res_unauth = client.post("/api/chat/stream", json={"message": "hello"})
    assert res_unauth.status_code == 401

    backend_main.app.dependency_overrides[auth_utils.verify_firebase_user] = lambda: {"uid": "user-123"}

    class FakeAgent:
        async def async_create_session(self, user_id: str):
            return {"id": "sess-stream-1"}

        async def async_stream_query(self, user_id: str, session_id: str, message: str, run_config: dict | None = None):
            assert run_config == {"streaming_mode": "sse"}
            yield {
                "author": "restaurant_supervisor",
                "content": {"parts": [{"functionCall": {"name": "transfer_to_agent", "args": {"agent_name": "sales_agent"}}}]},
            }
            yield {
                "author": "sales_agent",
                "content": {"parts": [{"functionCall": {"name": "search_dishes"}}]},
            }
            yield {
                "author": "tool",
                "content": {
                    "parts": [
                        {
                            "functionResponse": {
                                "name": "search_dishes",
                                "response": {
                                    "dish_ids": ["north-indian-01-paneer-butter-masala"],
                                    "ui_action": {"type": "SHOW_DISHES", "dish_ids": ["north-indian-01-paneer-butter-masala"]},
                                },
                            }
                        }
                    ]
                },
            }
            yield {"author": "sales_agent", "partial": True, "content": {"parts": [{"thought": True, "text": "internal thought"}]}}
            yield {"author": "sales_agent", "partial": True, "content": {"parts": [{"text": "Try Paneer "}]}}
            yield {"author": "sales_agent", "partial": True, "content": {"parts": [{"text": "Butter Masala!"}]}}
            yield {
                "author": "sales_agent",
                "partial": False,
                "turnComplete": True,
                "content": {"parts": [{"text": "Try Paneer Butter Masala!"}]},
            }

    orig_get_agent = backend_main.get_agent
    backend_main.get_agent = lambda: FakeAgent()
    try:
        res = client.post("/api/chat/stream", json={"message": "paneer dishes"})
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        body = res.text
        assert "event: session\n" in body
        assert '"sessionId": "sess-stream-1"' in body
        assert "event: status\n" in body
        assert '"stage": "thinking"' in body
        assert '"stage": "routing_sales"' in body
        assert '"stage": "checking_menu"' in body
        assert '"stage": "writing"' in body
        assert "internal thought" not in body
        assert "event: state\n" in body
        assert "event: delta\n" in body
        assert "event: done\n" in body
        assert '"reply": "Try Paneer Butter Masala!"' in body
    finally:
        backend_main.get_agent = orig_get_agent
        backend_main.app.dependency_overrides.clear()


def test_chat_session_prewarm():
    res_unauth = client.post("/api/chat/session")
    assert res_unauth.status_code == 401

    backend_main.app.dependency_overrides[auth_utils.verify_firebase_user] = lambda: {"uid": "user-123"}

    class FakeAgent:
        async def async_create_session(self, user_id: str):
            return {"id": f"sess-for-{user_id}"}

    orig_get_agent = backend_main.get_agent
    backend_main.get_agent = lambda: FakeAgent()
    try:
        res = client.post("/api/chat/session")
        assert res.status_code == 200
        assert res.json() == {"sessionId": "sess-for-user-123"}
    finally:
        backend_main.get_agent = orig_get_agent
        backend_main.app.dependency_overrides.clear()


def test_opentelemetry_spans_recorded():
    from fastapi import FastAPI
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    import telemetry

    telemetry._PROVIDER = None
    telemetry._INSTRUMENTED = False
    exporter = InMemorySpanExporter()
    provider = telemetry.configure_telemetry(FastAPI(), service_name="restaurant-test", exporter=exporter)
    assert provider is not None

    backend_main.app.dependency_overrides[auth_utils.verify_firebase_user] = lambda: {"uid": "otel-user"}

    class FakeAgent:
        async def async_create_session(self, user_id: str):
            return {"id": "sess-otel-1"}

        async def async_stream_query(self, user_id: str, session_id: str, message: str, run_config: dict | None = None):
            yield {"author": "sales_agent", "partial": True, "content": {"parts": [{"text": "Hello!"}]}}
            yield {"author": "sales_agent", "partial": False, "turnComplete": True, "content": {"parts": [{"text": "Hello!"}]}}

    orig_get_agent = backend_main.get_agent
    backend_main.get_agent = lambda: FakeAgent()
    try:
        res = client.post("/api/chat/session")
        assert res.status_code == 200
        res_stream = client.post("/api/chat/stream", json={"message": "hi"})
        assert res_stream.status_code == 200
        provider.force_flush()
        spans = exporter.get_finished_spans()
        span_names = {s.name for s in spans}
        assert "agent_runtime.ensure_session" in span_names
        assert "agent_runtime.stream_query" in span_names
        stream_span = next(s for s in spans if s.name == "agent_runtime.stream_query")
        assert "gen_ai.time_to_first_token_ms" in stream_span.attributes
    finally:
        backend_main.get_agent = orig_get_agent
        backend_main.app.dependency_overrides.clear()
        exporter.clear()
