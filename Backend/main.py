"""Restaurant Bot Unified Cloud Run Backend API.

Combines:
- Firebase ID token verification (`/api/me`)
- Multi-turn Vertex AI Agent Runtime chat gateway (`/api/chat` + `/api/agent/chat`)
- Multi-dish Razorpay TEST MODE checkout (`/api/payments/create-order`, `/api/payments/verify`)
- Authenticated order history (`/api/orders`, `/api/orders/{order_id}`)
"""
import asyncio
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Any

import vertexai
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

load_dotenv()

from auth_utils import PROJECT_ID, get_firestore, verify_firebase_user  # noqa: E402
from orders_router import router as orders_router  # noqa: E402
from payments_router import router as payments_router  # noqa: E402
from telemetry import configure_telemetry, get_tracer, shutdown_telemetry  # noqa: E402

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("restaurant-backend")
tracer = get_tracer("restaurant-backend")

AGENT_REGION = os.getenv("AGENT_RUNTIME_LOCATION", "us-central1")
AGENT_RESOURCE_NAME = os.getenv("AGENT_RESOURCE_NAME") or os.getenv("AGENT_RUNTIME_RESOURCE", "")
_raw_origins = os.getenv("FRONTEND_ORIGINS") or os.getenv("ALLOWED_ORIGINS") or "http://localhost:5500,http://localhost:5173"
FRONTEND_ORIGINS = [origin.strip().rstrip("/") for origin in _raw_origins.split(",") if origin.strip()]

DISH_ID_RE = re.compile(r"^(?:north-indian|south-indian|indo-chinese|italian|tandoor-mughlai)-0[1-5]-[a-z0-9-]+$")
ALLOWED_ACTIONS = {"ORDER_UPDATED", "CHECKOUT_REVIEW", "SHOW_DISHES"}


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    async def _warm_clients() -> None:
        try:
            get_firestore()
            if AGENT_RESOURCE_NAME:
                get_agent()
            logger.info("Startup warmup complete")
        except Exception as exc:
            logger.debug("Startup warmup skipped: %s", type(exc).__name__)

    asyncio.create_task(_warm_clients())
    yield
    shutdown_telemetry()


app = FastAPI(
    title="DARBAR Backend API",
    version="1.0.0",
    description="Firebase-authenticated AI food ordering, Agent Runtime gateway, orders, and Razorpay test checkout.",
    lifespan=_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
    max_age=3600,
)

app.include_router(payments_router)
app.include_router(orders_router)
configure_telemetry(app, project_id=PROJECT_ID)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1500)
    sessionId: str | None = Field(default=None, max_length=200)


class ChatResponse(BaseModel):
    agent: str = "restaurant_supervisor"
    reply: str
    message: str
    sessionId: str
    ui_action: dict[str, Any] | None = None
    dish_ids: list[str] = Field(default_factory=list)
    order: dict[str, Any] | None = None


@lru_cache(maxsize=1)
def get_agent():
    if not AGENT_RESOURCE_NAME or not re.fullmatch(
        r"projects/[^/]+/locations/[^/]+/reasoningEngines/[^/]+", AGENT_RESOURCE_NAME
    ):
        raise RuntimeError("Configure AGENT_RESOURCE_NAME to projects/.../locations/.../reasoningEngines/...")
    client = vertexai.Client(project=PROJECT_ID, location=AGENT_REGION)
    return client.agent_engines.get(name=AGENT_RESOURCE_NAME)


def _extract_tool_payload(part: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    response = part.get("functionResponse") or part.get("function_response")
    if not isinstance(response, dict):
        return None, None
    name = response.get("name")
    body = response.get("response")
    if not isinstance(body, dict):
        return name, None
    if isinstance(body.get("result"), dict):
        body = body["result"]
    return name, body


def _sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _status_for_tool(name: str | None, args: dict[str, Any] | None = None) -> tuple[str, str]:
    if not name:
        return "thinking", "Thinking…"
    if name == "transfer_to_agent":
        target = str((args or {}).get("agent_name") or "").lower()
        if "sales" in target:
            return "routing_sales", "Connecting to menu & order host…"
        if "payment" in target:
            return "routing_payment", "Connecting to checkout assistant…"
        return "transfer_to_agent", "Connecting to specialist…"
    if name in ("search_dishes", "list_cuisines"):
        return "checking_menu", "Checking the menu…"
    if name in ("get_dish", "get_dish_guide"):
        return "checking_dish", "Checking dish details & allergens…"
    if name == "compare_dishes":
        return "comparing_dishes", "Comparing dishes…"
    if name == "add_to_order":
        return "updating_order", "Adding dish to your order…"
    if name == "remove_from_order":
        return "updating_order", "Updating your order…"
    if name == "view_order":
        return "checking_order", "Reviewing your current order…"
    if name == "clear_order":
        return "updating_order", "Clearing your order…"
    if name in ("propose_checkout_review", "get_payment_guidance"):
        return "preparing_checkout", "Preparing checkout review…"
    return name, "Working on your request…"


async def _ensure_session(agent: Any, uid: str, session_id: str | None) -> str:
    with tracer.start_as_current_span("agent_runtime.ensure_session") as span:
        span.set_attribute("agent.session.reused", bool(session_id))
        if session_id:
            span.set_attribute("agent.session.id", session_id)
            return session_id
        created = await agent.async_create_session(user_id=uid)
        resolved = created.get("id") or created.get("session_id") if isinstance(created, dict) else getattr(created, "id", None)
        if not resolved:
            raise RuntimeError("Agent Runtime session did not include an ID")
        resolved_str = str(resolved)
        span.set_attribute("agent.session.id", resolved_str)
        return resolved_str


def _apply_tool_outputs(
    parts: list[Any],
    dish_ids: list[str],
    actions: list[dict[str, Any]],
    latest_order: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, bool, list[tuple[str, dict[str, Any] | None]]]:
    state_changed = False
    tool_calls: list[tuple[str, dict[str, Any] | None]] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        call = part.get("functionCall") or part.get("function_call")
        if isinstance(call, dict) and call.get("name"):
            raw_args = call.get("args")
            tool_calls.append((str(call["name"]), raw_args if isinstance(raw_args, dict) else None))
        _, body = _extract_tool_payload(part)
        if not body:
            continue
        for did in body.get("dish_ids") or []:
            did_str = str(did)
            if DISH_ID_RE.fullmatch(did_str) and did_str not in dish_ids:
                dish_ids.append(did_str)
                state_changed = True
        if isinstance(body.get("order"), dict):
            latest_order = body["order"]
            state_changed = True
        action = body.get("ui_action")
        if isinstance(action, dict) and action.get("type") in ALLOWED_ACTIONS:
            actions.append(action)
            state_changed = True
    return latest_order, state_changed, tool_calls


def _visible_text_from_parts(parts: list[Any]) -> str:
    return "\n".join(
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str) and p.get("text").strip()
    )


def _select_ui_action(actions: list[dict[str, Any]], dish_ids: list[str]) -> dict[str, Any] | None:
    if actions:
        return actions[-1]
    if dish_ids:
        return {"type": "SHOW_DISHES", "dish_ids": dish_ids}
    return None


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "restaurant-bot-backend",
        "project": PROJECT_ID,
        "agent_runtime_configured": bool(AGENT_RESOURCE_NAME),
        "payment_mode": "test_only",
    }


@app.get("/api/me")
def get_me(user=Depends(verify_firebase_user)):
    return {"uid": user["uid"], "authenticated": True}


@app.post("/api/chat/session")
async def create_chat_session(user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    try:
        agent = get_agent()
        session_id = await _ensure_session(agent, uid, None)
        return {"sessionId": session_id}
    except Exception as exc:
        logger.exception("Failed to create Agent Runtime session: %s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="AI service temporarily unavailable") from None


@app.post("/api/chat/stream")
@app.post("/api/agent/chat/stream")
async def chat_stream(payload: ChatRequest, user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Message cannot be empty")

    async def event_generator() -> AsyncIterator[str]:
        with tracer.start_as_current_span("agent_runtime.stream_query") as span:
            start_ts = time.perf_counter()
            ttft_ms: float | None = None
            tool_call_count = 0
            span.set_attribute("agent.name", "restaurant_supervisor")
            span.set_attribute("agent.streaming_mode", "sse")
            try:
                agent = get_agent()
                session_id = await _ensure_session(agent, uid, payload.sessionId)
                span.set_attribute("agent.session.id", session_id)
                yield _sse("session", {"sessionId": session_id})
                yield _sse("status", {"stage": "thinking", "label": "Thinking…"})

                text_parts: list[str] = []
                last_agent_text = ""
                partial_buffer = ""
                last_status_key: str | None = "thinking:Thinking…"
                writing_status_sent = False
                dish_ids: list[str] = []
                actions: list[dict[str, Any]] = []
                latest_order: dict[str, Any] | None = None

                async for event in agent.async_stream_query(
                    user_id=uid,
                    session_id=session_id,
                    message=text,
                    run_config={"streaming_mode": "sse"},
                ):
                    if not isinstance(event, dict):
                        continue

                    code = event.get("error_code") or event.get("errorCode")
                    if code is not None or event.get("error"):
                        detail = str(event.get("error_message") or event.get("error") or code)
                        span.set_status(Status(StatusCode.ERROR, detail[:200]))
                        if "429" in detail.upper() or "RESOURCE_EXHAUSTED" in detail.upper():
                            yield _sse("error", {"status": 503, "detail": "AI capacity temporarily unavailable. Please retry."})
                        else:
                            yield _sse("error", {"status": 502, "detail": "Agent Runtime execution failed"})
                        return

                    content = event.get("content") or {}
                    if not isinstance(content, dict):
                        continue

                    parts = content.get("parts") or []
                    latest_order, state_changed, tool_calls = _apply_tool_outputs(
                        parts, dish_ids, actions, latest_order
                    )
                    for call_name, call_args in tool_calls:
                        tool_call_count += 1
                        stage, label = _status_for_tool(call_name, call_args)
                        status_key = f"{stage}:{label}"
                        if status_key != last_status_key:
                            last_status_key = status_key
                            writing_status_sent = False
                            span.add_event("agent.status", {"stage": stage, "tool": call_name})
                            yield _sse("status", {"stage": stage, "label": label})

                    if state_changed:
                        yield _sse("state", {
                            "dish_ids": list(dish_ids),
                            "order": latest_order,
                            "ui_action": _select_ui_action(actions, dish_ids),
                        })

                    author = event.get("author")
                    if not author or author in ("user", "tool"):
                        continue
                    if any(isinstance(p, dict) and ("function_call" in p or "functionCall" in p) for p in parts):
                        continue

                    if any(
                        isinstance(p, dict) and p.get("thought") and isinstance(p.get("text"), str) and p.get("text").strip()
                        for p in parts
                    ):
                        thought_key = "thinking:Reasoning through options…"
                        if last_status_key != thought_key:
                            last_status_key = thought_key
                            yield _sse("status", {"stage": "thinking", "label": "Reasoning through options…"})

                    chunk_text = "".join(
                        p.get("text", "")
                        for p in parts
                        if isinstance(p, dict) and not p.get("thought") and isinstance(p.get("text"), str)
                    )
                    if event.get("partial"):
                        if chunk_text:
                            if ttft_ms is None:
                                ttft_ms = round((time.perf_counter() - start_ts) * 1000, 2)
                                span.set_attribute("gen_ai.time_to_first_token_ms", ttft_ms)
                            if not writing_status_sent:
                                writing_status_sent = True
                                last_status_key = "writing:Writing response…"
                                yield _sse("status", {"stage": "writing", "label": "Writing response…"})
                            partial_buffer += chunk_text
                            yield _sse("delta", {"text": chunk_text})
                        continue

                    visible = _visible_text_from_parts(parts)
                    if visible:
                        if ttft_ms is None:
                            ttft_ms = round((time.perf_counter() - start_ts) * 1000, 2)
                            span.set_attribute("gen_ai.time_to_first_token_ms", ttft_ms)
                        if not writing_status_sent:
                            writing_status_sent = True
                            last_status_key = "writing:Writing response…"
                            yield _sse("status", {"stage": "writing", "label": "Writing response…"})
                        if partial_buffer:
                            # Avoid re-emitting text already streamed via partial chunks
                            if visible.startswith(partial_buffer) and len(visible) > len(partial_buffer):
                                yield _sse("delta", {"text": visible[len(partial_buffer):]})
                            partial_buffer = ""
                        else:
                            prefix = "\n" if (last_agent_text and text_parts) else ""
                            yield _sse("delta", {"text": prefix + visible})
                        last_agent_text = visible
                        if event.get("turnComplete") or event.get("is_final_response"):
                            text_parts.append(visible)

                ui_action = _select_ui_action(actions, dish_ids)
                span.set_attribute("agent.tool_calls.count", tool_call_count)
                span.set_attribute("agent.dish_ids.count", len(dish_ids))
                if ui_action:
                    span.set_attribute("agent.ui_action.type", str(ui_action.get("type", "")))
                final_text = "\n".join(text_parts).strip() or last_agent_text or "How can I help with your order?"
                yield _sse("done", {
                    "agent": "restaurant_supervisor",
                    "reply": final_text,
                    "message": final_text,
                    "sessionId": session_id,
                    "ui_action": ui_action,
                    "dish_ids": dish_ids,
                    "order": latest_order,
                })
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                logger.exception("Agent Runtime stream failed: %s", type(exc).__name__)
                if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                    yield _sse("error", {"status": 503, "detail": "AI capacity temporarily unavailable. Please retry."})
                else:
                    yield _sse("error", {"status": 502, "detail": "AI service temporarily unavailable"})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/chat", response_model=ChatResponse)
@app.post("/api/agent/chat", response_model=ChatResponse)
async def chat(payload: ChatRequest, user=Depends(verify_firebase_user)):
    uid = str(user["uid"])
    text = payload.message.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Message cannot be empty")

    with tracer.start_as_current_span("agent_runtime.query") as span:
        span.set_attribute("agent.name", "restaurant_supervisor")
        try:
            agent = get_agent()
            session_id = await _ensure_session(agent, uid, payload.sessionId)
            span.set_attribute("agent.session.id", session_id)

            text_parts: list[str] = []
            last_agent_text = ""
            dish_ids: list[str] = []
            actions: list[dict[str, Any]] = []
            latest_order: dict[str, Any] | None = None

            async for event in agent.async_stream_query(
                user_id=uid,
                session_id=session_id,
                message=text,
            ):
                if not isinstance(event, dict):
                    continue

                code = event.get("error_code") or event.get("errorCode")
                if code is not None or event.get("error"):
                    detail = str(event.get("error_message") or event.get("error") or code)
                    span.set_status(Status(StatusCode.ERROR, detail[:200]))
                    if "429" in detail.upper() or "RESOURCE_EXHAUSTED" in detail.upper():
                        raise HTTPException(
                            status_code=503,
                            detail="AI capacity temporarily unavailable. Please retry.",
                            headers={"Retry-After": "30"},
                        )
                    raise HTTPException(status_code=502, detail="Agent Runtime execution failed")

                content = event.get("content") or {}
                if not isinstance(content, dict):
                    continue

                parts = content.get("parts") or []
                latest_order, _, _ = _apply_tool_outputs(parts, dish_ids, actions, latest_order)

                if event.get("author") and event.get("author") not in ("user", "tool") and not event.get("partial"):
                    if any(isinstance(p, dict) and ("function_call" in p or "functionCall" in p) for p in parts):
                        continue
                    visible = _visible_text_from_parts(parts)
                    if visible:
                        last_agent_text = visible
                    if visible and (event.get("turnComplete") or event.get("is_final_response")):
                        text_parts.append(visible)

            selected_action = _select_ui_action(actions, dish_ids)
            span.set_attribute("agent.dish_ids.count", len(dish_ids))
            if selected_action:
                span.set_attribute("agent.ui_action.type", str(selected_action.get("type", "")))
            final_text = "\n".join(text_parts).strip() or last_agent_text or "How can I help with your order?"

            return ChatResponse(
                reply=final_text,
                message=final_text,
                sessionId=session_id,
                ui_action=selected_action,
                dish_ids=dish_ids,
                order=latest_order,
            )

        except HTTPException as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, str(exc.status_code)))
            raise
        except Exception as exc:
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            logger.exception("Agent Runtime request failed: %s", type(exc).__name__)
            if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                raise HTTPException(
                    status_code=503,
                    detail="AI capacity temporarily unavailable. Please retry.",
                    headers={"Retry-After": "30"},
                ) from None
            raise HTTPException(status_code=502, detail="AI service temporarily unavailable") from None
