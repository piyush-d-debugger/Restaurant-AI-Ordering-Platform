"""Agent callbacks (Memory Bank persistence)."""
import logging
import re

from google.adk.agents.callback_context import CallbackContext

log = logging.getLogger("restaurant_agents")

_PREF_SIGNAL = re.compile(
    r"\b(veg|vegan|vegetarian|non[- ]?veg|gluten|allerg\w*|dairy|nuts?|cashew|wheat|soy|egg|fish|peanut\w*|"
    r"spice|spicy|mild|hot|prefer\w*|favou?rite|like|love|hate|avoid|never|remember)\b",
    re.I,
)


async def save_memories(callback_context: CallbackContext):
    """After preference-bearing turns, persist preferences (veg/non-veg, spice, allergies) to Memory Bank.

    Attach to supervisor AND all sub-agents because ADK invokes only the responding
    sub-agent's after_agent_callback after a transfer. Deduplicated per invocation_id.
    Skipped when the guardrail blocked anything in this session or when the turn
    contains no preference signal so simple lookups avoid an extra Memory Bank RPC.
    """
    if callback_context.state.get("guard_strikes", 0) > 0:
        return None
    inv = callback_context.invocation_id
    if callback_context.state.get("memory_saved_inv") == inv:
        return None

    user_text = ""
    user_content = getattr(callback_context, "user_content", None)
    if user_content and getattr(user_content, "parts", None):
        user_text = " ".join(p.text for p in user_content.parts if getattr(p, "text", None))
    if user_text and not _PREF_SIGNAL.search(user_text) and not callback_context.state.get("order"):
        return None

    callback_context.state["memory_saved_inv"] = inv
    try:
        await callback_context.add_session_to_memory()
    except Exception as exc:
        log.info("memory not saved: %s", exc)
    return None
