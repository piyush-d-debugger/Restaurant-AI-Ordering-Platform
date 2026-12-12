"""Local CLI runner for Restaurant Bot.

Without AGENT_ENGINE_ID it uses InMemorySessionService and InMemoryMemoryService.
With AGENT_ENGINE_ID set it connects to managed VertexAiSessionService and VertexAiMemoryBankService.

Run:
    python runner.py
"""
import asyncio
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from google.adk import Runner
from google.adk.memory import InMemoryMemoryService, VertexAiMemoryBankService
from google.adk.sessions import InMemorySessionService, VertexAiSessionService
from google.genai import types

from restaurant_agents.agent import root_agent
from restaurant_agents.config import PROJECT_ID

LOCATION = os.getenv("AGENT_RUNTIME_LOCATION", "us-central1")
ENGINE_ID = os.getenv("AGENT_ENGINE_ID")


def configure_local_otel() -> None:
    """Enable ADK OpenTelemetry export locally when OTLP or Console exporter is requested."""
    endpoint = (os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
    console = (os.getenv("OTEL_CONSOLE_EXPORTER") or "").strip().lower() in {"1", "true", "yes"}
    if not endpoint and not console:
        return
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

        provider = TracerProvider(resource=Resource.create({"service.name": "restaurant-bot-agents-local"}))
        if endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        if console:
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
        trace.set_tracer_provider(provider)
    except Exception:
        pass


def build_runner(agent=root_agent):
    configure_local_otel()
    if ENGINE_ID:
        kw = dict(project=PROJECT_ID, location=LOCATION, agent_engine_id=ENGINE_ID)
        session_service = VertexAiSessionService(**kw)
        memory_service = VertexAiMemoryBankService(**kw)
        app_name = ENGINE_ID
    else:
        session_service = InMemorySessionService()
        memory_service = InMemoryMemoryService()
        app_name = "restaurant_bot"
    runner = Runner(
        agent=agent,
        app_name=app_name,
        session_service=session_service,
        memory_service=memory_service,
    )
    return runner, session_service, app_name


async def chat(runner: Runner, user_id: str, session_id: str, text: str) -> tuple[str, list[dict]]:
    """Send one user message and return (final reply, ui_actions emitted this turn)."""
    message = types.Content(role="user", parts=[types.Part(text=text)])
    reply, ui_actions = "", []
    async for event in runner.run_async(user_id=user_id, session_id=session_id, new_message=message):
        for part in (event.content.parts if event.content and event.content.parts else []):
            fr = getattr(part, "function_response", None)
            if fr and isinstance(fr.response, dict) and "ui_action" in fr.response:
                ui_actions.append(fr.response["ui_action"])
        if event.is_final_response() and event.content and event.content.parts:
            reply = "".join(p.text or "" for p in event.content.parts)
    return reply, ui_actions


async def main():
    runner, session_service, app_name = build_runner()
    user_id = os.getenv("USER_ID", "demo-user")
    session = await session_service.create_session(app_name=app_name, user_id=user_id)
    mode = f"Agent Engine ({ENGINE_ID})" if ENGINE_ID else "In-Memory"
    print(f"Restaurant Bot ready [{mode}]. Type 'quit' to exit.")
    while True:
        text = (await asyncio.to_thread(input, "You: ")).strip()
        if text.lower() in {"quit", "exit"}:
            break
        reply, actions = await chat(runner, user_id, session.id, text)
        print("Bot:", reply)
        for action in actions:
            print("  [ui_action]", action)


if __name__ == "__main__":
    asyncio.run(main())
