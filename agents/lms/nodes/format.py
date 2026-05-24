"""
LMS format node — turns the raw tool result into a user-facing answer.

Streams tokens just like the RAG generate node, so /chat SSE behaves
identically from the frontend's perspective (the streaming bus already
knows how to surface tokens from a streamable node name — we register
``lms_format`` in api/_runtime.STREAMABLE_NODES).

Hard guarantees:
  - Numbers come only from the tool result; the prompt is explicit.
  - Provenance footer always present.
  - Tool error → graceful apology, no internal codes leaked.
  - "unknown" sub-intent → polite clarification ask.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import AzureChatOpenAI

from core.telemetry import get_tracer_span, record_event
from agents.rag.state import RAGState
from agents.lms.prompts.format import LMS_FORMAT_SYSTEM_PROMPT
from core.config import (
    AZURE_OPENAI_CHAT_API_VERSION,
    AZURE_OPENAI_ENDPOINT,
    AZURE_OPENAI_KEY,
    AZURE_OPENAI_TEMPERATURE,
    CHART_ENABLED_LMS,
    MAX_TOKENS,
)
from infrastructure.openai.client import get_llm_model

logger = logging.getLogger(__name__)


_UNKNOWN_INTENT_FALLBACK = (
    "I can help with leave-related queries. Could you tell me which of "
    "these you would like:\n"
    "- **Leave balance** — how many days you have remaining\n"
    "- **Leave applications** — your past or pending leaves\n"
    "- **Pending approvals** — leave requests waiting on your approval\n\n"
    "If you have a policy question (e.g. paternity leave rules), just ask "
    "and I'll look it up in the knowledge base."
)


# Patterns that indicate the LLM refused a chart request — when we see these
# alongside a real balance result, we replace the answer with a deterministic
# table so the user always gets the data + the auto-rendered chart.
_REFUSAL_PATTERNS = (
    "cannot generate",
    "can't generate",
    "unable to generate",
    "i cannot create",
    "i can't create",
    "i am unable to create",
    "i cannot plot",
    "i can't plot",
    "i am unable to plot",
    "cannot directly generate",
    "cannot render",
    "unable to render",
    "within this interface",
    "in this interface",
    "charting tools like excel",
)


def _looks_like_refusal(text: str) -> bool:
    t = (text or "").lower()
    return any(p in t for p in _REFUSAL_PATTERNS)


def _deterministic_balance_table(tool_result: dict) -> str:
    """Build a markdown balance table directly from tool_result.

    Used as a fallback when the LLM refuses a chart-related request.
    """
    data = tool_result.get("data") or {}
    balances = data.get("balances") or []
    source = tool_result.get("source") or {}
    backend = source.get("backend") or "HRIS"
    as_of = source.get("as_of") or ""

    lines = [
        "Here is your current leave balance:",
        "",
        "| Leave type | Entitled | Used | Remaining |",
        "|---|---:|---:|---:|",
    ]
    for b in balances:
        lt = b.get("leave_type", "")
        ent = b.get("entitled", b.get("used", 0) + b.get("remaining", 0))
        used = b.get("used", 0)
        rem = b.get("remaining", 0)
        lines.append(f"| {lt} | {ent} | {used} | {rem} |")
    lines.append("")
    lines.append("A chart is shown below for reference.")
    lines.append("")
    lines.append(f"*Source: {backend} · as of {as_of}*")
    return "\n".join(lines)


_EY_PALETTE = [
    "#ffe600", "#1a1a24", "#2e2e38", "#747480",
    "#ff9831", "#35a4e8", "#168736", "#c981b2",
]


def _detect_chart_type(user_input: str) -> str:
    """Return a Chart.js type inferred from the user's wording. Default 'bar'."""
    q = (user_input or "").lower()
    if "doughnut" in q or "donut" in q:
        return "doughnut"
    if "pie" in q:
        return "pie"
    if "line" in q or "trend" in q:
        return "line"
    return "bar"


_CHART_KEYWORDS = (
    "pie", "doughnut", "donut", "bar", "line", "trend",
    "chart", "graph", "plot", "visual", "visualize", "visualise",
)
# Stopwords stripped when checking whether the request is *only* about
# changing the chart type — leaves us with the meaningful tokens.
_CHART_REQ_STOPWORDS = frozenset({
    "a", "an", "the", "as", "in", "of", "to", "into", "this", "that",
    "it", "them", "now", "instead", "rather", "please", "pls", "can",
    "you", "show", "give", "make", "render", "draw", "display",
    "change", "switch", "convert", "turn", "use", "redo", "again",
    "me", "my", "i", "want", "would", "like", "could",
})


def _is_chart_only_followup(user_input: str, has_prior_assistant: bool) -> bool:
    """True when the user is just asking to re-render the same data as a
    different chart type (e.g. "pie chart", "as a line chart").

    Only fires when a prior assistant turn exists — never suppresses the
    table on the first response.
    """
    if not has_prior_assistant:
        return False
    q = (user_input or "").strip().lower()
    if not q or len(q.split()) > 6:
        return False
    tokens = [t.strip(".,!?;:") for t in q.split()]
    has_chart_kw = any(t in _CHART_KEYWORDS for t in tokens)
    if not has_chart_kw:
        return False
    leftover = [t for t in tokens if t and t not in _CHART_KEYWORDS and t not in _CHART_REQ_STOPWORDS]
    return len(leftover) == 0


def _has_prior_assistant_balance(state: RAGState) -> bool:
    """Conservative check: any prior AIMessage in the running history."""
    for m in state.get("messages") or []:
        if isinstance(m, AIMessage) and (m.content or "").strip():
            return True
    return False


def _chart_only_header(chart_type: str, tool_result: dict) -> str:
    """Compact reply emitted when the user only asked for a chart-type swap."""
    source = tool_result.get("source") or {}
    backend = source.get("backend") or "HRIS"
    as_of = source.get("as_of") or ""
    type_label = {
        "pie": "pie chart", "doughnut": "doughnut chart",
        "line": "line chart", "bar": "bar chart",
    }.get(chart_type, "chart")
    footer = f"\n\n*Source: {backend} · as of {as_of}*" if as_of else ""
    return f"Here is your leave balance as a {type_label}:{footer}"


def _build_chart_spec(sub_intent: str, tool_result: dict, user_input: str = "") -> dict | None:
    """Build a Chart.js-compatible spec from the tool result, or None.

    Returned shape is consumed directly by the frontend chart renderer:
        {type, title, data: {labels, datasets}, options}
    Only built for the leave-balance path today. Returns None if the
    data is missing or empty so the frontend can skip rendering. The
    chart type follows the user's wording (pie / line / doughnut / bar).
    """
    if sub_intent != "balance" or not tool_result.get("ok"):
        return None
    if not CHART_ENABLED_LMS:
        return None
    balances = (tool_result.get("data") or {}).get("balances") or []
    if not balances:
        return None

    labels = [b.get("leave_type", "") for b in balances]
    used = [float(b.get("used", 0) or 0) for b in balances]
    remaining = [float(b.get("remaining", 0) or 0) for b in balances]

    chart_type = _detect_chart_type(user_input)
    colors = [_EY_PALETTE[i % len(_EY_PALETTE)] for i in range(len(labels))]

    if chart_type in ("pie", "doughnut"):
        # Single-series circular chart: share of remaining days per leave type.
        return {
            "type": chart_type,
            "title": "Remaining leave (days) by type",
            "data": {
                "labels": labels,
                "datasets": [{
                    "label": "Remaining",
                    "data": remaining,
                    "backgroundColor": colors,
                }],
            },
            "options": {"responsive": True},
        }

    if chart_type == "line":
        return {
            "type": "line",
            "title": "Leave balance (days)",
            "data": {
                "labels": labels,
                "datasets": [
                    {"label": "Used",      "data": used,      "borderColor": "#ffe600",
                     "backgroundColor": "rgba(255,230,0,0.2)", "tension": 0.3, "fill": False},
                    {"label": "Remaining", "data": remaining, "borderColor": "#35a4e8",
                     "backgroundColor": "rgba(53,164,232,0.2)", "tension": 0.3, "fill": False},
                ],
            },
            "options": {"responsive": True},
        }

    # Default: horizontal stacked bar (Used + Remaining).
    return {
        "type": "bar",
        "title": "Leave balance (days)",
        "data": {
            "labels": labels,
            "datasets": [
                {"label": "Used",      "data": used,      "backgroundColor": "#ffe600"},
                {"label": "Remaining", "data": remaining, "backgroundColor": "#1a1a24"},
            ],
        },
        "options": {
            "indexAxis": "y",
            "responsive": True,
            "scales": {"x": {"stacked": True}, "y": {"stacked": True}},
        },
    }


def _build_llm() -> AzureChatOpenAI:
    return AzureChatOpenAI(
        azure_deployment=get_llm_model("events"),
        api_key=AZURE_OPENAI_KEY,
        api_version=AZURE_OPENAI_CHAT_API_VERSION,
        azure_endpoint=AZURE_OPENAI_ENDPOINT,
        temperature=AZURE_OPENAI_TEMPERATURE,
        max_tokens=int(MAX_TOKENS),
        streaming=True,
        max_retries=2,
    )


def _format_user_prompt(
    user_input: str,
    tool_result: dict,
    rank_name: str | None,
) -> str:
    """Compact JSON envelope handed to the format LLM."""
    return (
        f"<user_question>\n{user_input}\n</user_question>\n\n"
        f"<user_role>{rank_name or 'Staff'}</user_role>\n\n"
        f"<tool_result>\n{json.dumps(tool_result, ensure_ascii=False, indent=2)}\n</tool_result>"
    )


async def lms_format_node(state: RAGState) -> dict:
    """Render the LMS response and update state for persist + save_memory."""
    with get_tracer_span("node.lms_format"):
        user_input = state.get("user_input") or ""
        sub_intent = state.get("lms_sub_intent") or "unknown"
        lms_state = state.get("lms_result") or {}
        tool_result: dict[str, Any] = lms_state.get("tool_result") or {}

        # ── Short-circuit on unknown sub-intent ──
        if sub_intent == "unknown":
            record_event("lms.format", {"path": "unknown_intent_fallback"})
            return {
                "ai_content": _UNKNOWN_INTENT_FALLBACK,
                "is_free_form": True,
                "messages": [AIMessage(content=_UNKNOWN_INTENT_FALLBACK)],
                "events": [],
            }

        # ── Otherwise, delegate rendering to the LLM with strict rules ──
        rank_info = state.get("rank_info") or {}
        rank_name = rank_info.get("rank_name") if isinstance(rank_info, dict) else None

        # ── Fast-path: user is just asking for a different chart type on the
        # same balance data they already saw. Skip the LLM and the table —
        # the auto-rendered chart below carries all the info.
        chart_spec = _build_chart_spec(sub_intent, tool_result, user_input)
        if (
            chart_spec is not None
            and sub_intent == "balance"
            and _is_chart_only_followup(user_input, _has_prior_assistant_balance(state))
        ):
            chart_type = _detect_chart_type(user_input)
            header = _chart_only_header(chart_type, tool_result)
            record_event("lms.format", {"path": "chart_only_followup", "chart_type": chart_type})
            return {
                "ai_content": header,
                "is_free_form": True,
                "messages": [AIMessage(content=header)],
                "events": [],
                "lms_result": {**lms_state, "chart_spec": chart_spec},
                "chart_spec": chart_spec,
            }

        messages = [
            SystemMessage(content=LMS_FORMAT_SYSTEM_PROMPT),
            HumanMessage(content=_format_user_prompt(user_input, tool_result, rank_name)),
        ]

        llm = _build_llm()
        response = await llm.ainvoke(messages)
        ai_content = (response.content or "").strip()

        record_event(
            "lms.format",
            {
                "sub_intent": sub_intent,
                "tool_ok": tool_result.get("ok", False),
                "tokens_out": len(ai_content),
            },
        )

        # Bulletproofing: if the LLM refused a chart request but we DO have
        # chart-worthy balance data, replace its refusal with a deterministic
        # balance table built from tool_result. The chart still renders below.
        if chart_spec is not None and _looks_like_refusal(ai_content):
            logger.warning("LMS LLM refused chart request; substituting deterministic table.")
            ai_content = _deterministic_balance_table(tool_result)
            response = AIMessage(content=ai_content)
            record_event("lms.format", {"path": "chart_refusal_override"})

        result: dict = {
            "ai_content": ai_content,
            "is_free_form": True,
            "messages": [response],
            # Clear events so the response renders without a citations block
            # (LMS provenance is in the answer text itself).
            "events": [],
        }
        if chart_spec is not None:
            # Persist on lms_result so downstream nodes / observability see it,
            # and surface at top level for the SSE layer to pick up directly.
            result["lms_result"] = {**lms_state, "chart_spec": chart_spec}
            result["chart_spec"] = chart_spec
        return result
