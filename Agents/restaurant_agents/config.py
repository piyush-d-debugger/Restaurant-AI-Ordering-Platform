"""Central configuration and shared Gemini model builder."""
import os

from google.adk.models.google_llm import Gemini
from google.genai import types

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT", "")
FIRESTORE_PROJECT_ID = os.getenv("FIRESTORE_PROJECT_ID") or PROJECT_ID
FIRESTORE_DB = os.getenv("DB_ID", "(default)")
MODEL_NAME = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
MODEL_LOCATION = os.getenv("GEMINI_LOCATION", "global")
THINKING_BUDGET = int(os.getenv("GEMINI_THINKING_BUDGET", "0"))


def get_gemini_model() -> Gemini:
    """Return a Vertex AI Gemini model configured for ADK agents."""
    return Gemini(
        model=MODEL_NAME,
        client_kwargs={
            "vertexai": True,
            "project": PROJECT_ID,
            "location": MODEL_LOCATION,
        },
    )


def get_fast_generation_config() -> types.GenerateContentConfig:
    """Minimize hidden thinking latency for responsive tool routing and replies."""
    return types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_budget=THINKING_BUDGET)
    )
