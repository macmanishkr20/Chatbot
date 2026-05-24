"""
Expense format node — renders rows into a streaming user-facing answer.

Streams via the same SSE mechanism as RAG ``generate`` and LMS
``lms_format`` — the node name ``expense_format`` is registered in
``api/_runtime.STREAMABLE_NODES`` so its tokens hit the wire as they
arrive.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import AzureChatOpenAI

from agents.expense.prompts.format import EXPENSE_FORMAT_SYSTEM_PROMPT
from agents.rag.state import RAGState
from core.config import (
    AZURE_OPENAI_CHAT_API_VERSION,
    AZURE_OPENAI_ENDPOINT,
    AZURE_OPENAI_KEY,
    AZURE_OPENAI_TEMPERATURE,
    CHART_ENABLED_EXPENSE,
    MAX_TOKENS,
)
from core.rbac import can_query_other_gui
from core.telemetry import get_tracer_span, record_event
from infrastructure.openai.client import get_llm_model

logger = logging.getLogger(__name__)


# EY palette — primary first, secondary fills following.
_EY_PALETTE = [
    "#ffe600", "#1a1a24", "#2e2e38", "#747480",
    "#ff9831", "#35a4e8", "#168736", "#c981b2",
    "#b9251c", "#724bc3", "#42c9c2", "#ffb46a",
]


_REFUSAL_PATTERNS = (
    "cannot generate", "can't generate", "unable to generate",
    "i cannot create", "i can't create", "i am unable to create",
    "i cannot plot", "i can't plot", "i am unable to plot",
    "cannot directly generate", "cannot render", "unable to render",
    "within this interface", "in this interface", "charting tools like excel",
)


def _looks_like_refusal(text: str) -> bool:
    t = (text or "").lower()
    return any(p in t for p in _REFUSAL_PATTERNS)


def _detect_chart_type(user_input: str) -> str | None:
    """Return explicit user-requested chart type, or None for auto-pick."""
    q = (user_input or "").lower()
    if "doughnut" in q or "donut" in q:
        return "doughnut"
    if "pie" in q:
        return "pie"
    if "line" in q or "trend" in q:
        return "line"
    if "bar" in q:
        return "bar"
    return None


def _pick_dimension(rows: list[dict]) -> str | None:
    """Prefer ExpenseType, then ExpenseSubType1, Vendor, CountryName."""
    if not rows:
        return None
    for key in ("ExpenseType", "ExpenseSubType1", "Vendor", "CountryName", "EmployeeName"):
        if any(key in r and r.get(key) not in (None, "") for r in rows):
            return key
    return None


def _pick_measure(rows: list[dict]) -> str | None:
    if not rows:
        return None
    for key in ("ReimbursementAmount", "OriginalReimbursementAmount", "TransactionAmount", "Amount"):
        if any(key in r and isinstance(r.get(key), (int, float)) for r in rows):
            return key
    return None


def _build_chart_spec(expense_result: dict, user_input: str = "") -> dict | None:
    """Aggregate amount-by-category from raw rows.

    Honors user-requested chart type (pie/doughnut/line/bar). Falls back to
    pie when ≤6 slices, else bar. Returns None when data does not support
    a meaningful chart.
    """
    if not CHART_ENABLED_EXPENSE or not expense_result.get("ok"):
        return None
    rows = expense_result.get("rows") or []
    if not rows:
        return None

    dim = _pick_dimension(rows)
    measure = _pick_measure(rows)
    if not dim or not measure:
        return None

    totals: dict[str, float] = {}
    for r in rows:
        label = str(r.get(dim) or "Unspecified")
        try:
            val = float(r.get(measure) or 0)
        except (TypeError, ValueError):
            continue
        totals[label] = totals.get(label, 0.0) + val

    totals = {k: v for k, v in totals.items() if v != 0}
    if len(totals) < 2:
        return None

    sorted_items = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    if len(sorted_items) > 8:
        head, tail = sorted_items[:7], sorted_items[7:]
        sorted_items = head + [("Other", sum(v for _, v in tail))]

    labels = [k for k, _ in sorted_items]
    data = [round(v, 2) for _, v in sorted_items]
    colors = [_EY_PALETTE[i % len(_EY_PALETTE)] for i in range(len(labels))]

    requested = _detect_chart_type(user_input)
    chart_type = requested or ("pie" if len(labels) <= 6 else "bar")

    pretty_dim = {
        "ExpenseType": "expense type",
        "ExpenseSubType1": "sub-type",
        "Vendor": "vendor",
        "CountryName": "country",
        "EmployeeName": "employee",
    }.get(dim, dim)
    title = f"{measure} by {pretty_dim}"

    if chart_type in ("pie", "doughnut"):
        return {
            "type": chart_type,
            "title": title,
            "data": {
                "labels": labels,
                "datasets": [{"label": measure, "data": data, "backgroundColor": colors}],
            },
            "options": {"responsive": True},
        }
    if chart_type == "line":
        return {
            "type": "line",
            "title": title,
            "data": {
                "labels": labels,
                "datasets": [{
                    "label": measure,
                    "data": data,
                    "borderColor": "#ffe600",
                    "backgroundColor": "rgba(255,230,0,0.2)",
                    "tension": 0.3,
                    "fill": False,
                }],
            },
            "options": {"responsive": True},
        }
    return {
        "type": "bar",
        "title": title,
        "data": {
            "labels": labels,
            "datasets": [{"label": measure, "data": data, "backgroundColor": colors}],
        },
        "options": {"indexAxis": "y", "responsive": True},
    }


def _deterministic_expense_table(rows: list[dict]) -> str:
    """Fallback markdown summary when LLM refuses a chart request."""
    if not rows:
        return "No expense rows to display."
    dim = _pick_dimension(rows) or "ExpenseType"
    measure = _pick_measure(rows) or "ReimbursementAmount"
    totals: dict[str, float] = {}
    for r in rows:
        label = str(r.get(dim) or "Unspecified")
        try:
            val = float(r.get(measure) or 0)
        except (TypeError, ValueError):
            continue
        totals[label] = totals.get(label, 0.0) + val
    items = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    lines = ["Here is your expense breakdown:", "",
             f"| {dim} | {measure} |", "|---|---:|"]
    for k, v in items:
        lines.append(f"| {k} | {v:,.2f} |")
    lines += ["", "A chart is shown below for reference."]
    return "\n".join(lines)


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


def _format_user_envelope(state: RAGState, expense_result: dict) -> str:
    rank_info = state.get("rank_info") or {}
    rank_name = rank_info.get("rank_name", "Staff")
    full_access = can_query_other_gui(state.get("rank_code"))
    payload = {
        "user_question": state.get("user_input"),
        "user_rank": rank_name,
        "user_full_access": full_access,
        "user_gui": state.get("gui"),
        "explain": expense_result.get("explain"),
        "rowcount": expense_result.get("rowcount"),
        "rows": expense_result.get("rows", [])[:50],   # cap rendered rows
        "source": expense_result.get("source"),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


async def expense_format_node(state: RAGState) -> dict:
    """Render the executed-query result as a markdown response."""
    with get_tracer_span("node.expense_format"):
        result = state.get("expense_result") or {}

        # ── (1) Clarification path ──
        if result.get("needs_clarification"):
            question = result.get("clarification_question") or (
                "Could you clarify what you'd like to see? "
                "For example: \"my highest expense in FY26\" or "
                "\"total spent on flights this year\"."
            )
            record_event("expense.format", {"path": "clarify"})
            return {
                "ai_content": question,
                "is_free_form": True,
                "messages": [AIMessage(content=question)],
                "events": [],
            }

        # ── (2) Error path ──
        if not result.get("ok"):
            error_code = result.get("error_code") or "UNKNOWN"
            apology = (
                "I couldn't run that expense query right now. "
                f"({error_code}). Please try again, or rephrase your question."
            )
            record_event("expense.format", {"path": "error", "error_code": error_code})
            return {
                "ai_content": apology,
                "is_free_form": True,
                "messages": [AIMessage(content=apology)],
                "events": [],
            }

        # ── (3) Empty-result path: still surface the explain + footer ──
        if result.get("rowcount", 0) == 0:
            empty = (
                "I didn't find any matching expense rows.\n\n"
                "*Source: UserExpenses · 0 rows · as of "
                f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}*"
            )
            record_event("expense.format", {"path": "empty"})
            return {
                "ai_content": empty,
                "is_free_form": True,
                "messages": [AIMessage(content=empty)],
                "events": [],
            }

        # ── (4) Normal: LLM renders the result rows ──
        envelope = _format_user_envelope(state, result)
        messages = [
            SystemMessage(content=EXPENSE_FORMAT_SYSTEM_PROMPT),
            HumanMessage(content=envelope),
        ]
        response = await _build_llm().ainvoke(messages)
        ai_content = (response.content or "").strip()

        record_event(
            "expense.format",
            {"path": "ok", "rowcount": result.get("rowcount"), "tokens_out": len(ai_content)},
        )
        user_input = state.get("user_input") or ""
        chart_spec = _build_chart_spec(result, user_input)

        if chart_spec is not None and _looks_like_refusal(ai_content):
            logger.warning("Expense LLM refused chart request; substituting deterministic table.")
            ai_content = _deterministic_expense_table(result.get("rows") or [])
            response = AIMessage(content=ai_content)
            record_event("expense.format", {"path": "chart_refusal_override"})

        out: dict = {
            "ai_content": ai_content,
            "is_free_form": True,
            "messages": [response],
            "events": [],
        }
        if chart_spec is not None:
            out["expense_result"] = {**result, "chart_spec": chart_spec}
            out["chart_spec"] = chart_spec
        return out
