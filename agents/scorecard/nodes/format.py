"""Scorecard format node — same shape as Expense, separate prompt."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import AzureChatOpenAI

from agents.rag.state import RAGState
from agents.scorecard.prompts.format import SCORECARD_FORMAT_SYSTEM_PROMPT
from core.config import (
    AZURE_OPENAI_CHAT_API_VERSION,
    AZURE_OPENAI_ENDPOINT,
    AZURE_OPENAI_KEY,
    AZURE_OPENAI_TEMPERATURE,
    CHART_ENABLED_SCORECARD,
    MAX_TOKENS,
)
from core.rbac import can_query_other_gui
from core.telemetry import get_tracer_span, record_event
from infrastructure.openai.client import get_llm_model

logger = logging.getLogger(__name__)


# Known KPI columns in the scoreboard (numeric, chartable).
_KPI_COLUMNS = (
    "GTER", "GTERPlan", "GlobalMarginPct", "GlobalSales", "WeightedPipeline",
    "TER", "ANSR", "ANSRGTERRatio", "EngMarginPct", "UtilizationPct",
    "AR", "TotalNUI", "TotalBacklogTER", "Billing", "Collection",
)

# Columns stored as fractions but displayed as percentages.
_PCT_COLUMNS = {
    "GlobalMarginPct", "EngMarginPct", "UtilizationPct", "ANSRGTERRatio",
}

_EY_PALETTE = [
    "#ffe600", "#1a1a24", "#2e2e38", "#747480",
    "#ff9831", "#35a4e8", "#168736", "#c981b2",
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


def _detect_chart_type(user_input: str) -> str:
    q = (user_input or "").lower()
    if "doughnut" in q or "donut" in q:
        return "doughnut"
    if "pie" in q:
        return "pie"
    if "line" in q or "trend" in q:
        return "line"
    return "bar"


def _to_float(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def _kpis_in_rows(rows: list[dict]) -> list[str]:
    return [k for k in _KPI_COLUMNS if any(_to_float(r.get(k)) is not None for r in rows)]


def _rank_chart(rows: list[dict], chart_type: str = "bar") -> dict | None:
    """Top-N employees by a single KPI measure. Honors user-requested chart type."""
    kpis = _kpis_in_rows(rows)
    if not kpis:
        return None
    measure = kpis[0]
    employees = [str(r.get("EmployeeName") or r.get("EmployeeId") or "—") for r in rows]
    if len(set(employees)) < 2:
        return None
    values = [_to_float(r.get(measure)) or 0.0 for r in rows]
    is_pct = measure in _PCT_COLUMNS
    if is_pct:
        values = [round(v * 100, 2) for v in values]
    colors = [_EY_PALETTE[i % len(_EY_PALETTE)] for i in range(len(employees))]
    title = f"{measure}{' (%)' if is_pct else ''} by employee"

    if chart_type in ("pie", "doughnut"):
        return {
            "type": chart_type,
            "title": title,
            "data": {
                "labels": employees,
                "datasets": [{"label": measure, "data": values, "backgroundColor": colors}],
            },
            "options": {"responsive": True},
        }
    if chart_type == "line":
        return {
            "type": "line",
            "title": title,
            "data": {
                "labels": employees,
                "datasets": [{
                    "label": measure,
                    "data": values,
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
            "labels": employees,
            "datasets": [{"label": measure, "data": values, "backgroundColor": "#ffe600"}],
        },
        "options": {"indexAxis": "y", "responsive": True},
    }


def _snapshot_chart(rows: list[dict], chart_type: str = "bar") -> dict | None:
    """Single-employee KPI snapshot. Honors user-requested chart type."""
    if len(rows) != 1:
        return None
    row = rows[0]
    chosen = [k for k in ("GTER", "TER", "ANSR", "GlobalSales", "WeightedPipeline")
              if _to_float(row.get(k)) is not None]
    if len(chosen) < 2:
        return None
    values = [round(_to_float(row.get(k)) or 0.0, 2) for k in chosen]
    colors = [_EY_PALETTE[i % len(_EY_PALETTE)] for i in range(len(chosen))]
    title = "Scorecard snapshot"
    if row.get("EmployeeName"):
        title = f"Scorecard — {row['EmployeeName']}"

    if chart_type in ("pie", "doughnut"):
        return {
            "type": chart_type,
            "title": title,
            "data": {
                "labels": chosen,
                "datasets": [{"label": "Value", "data": values, "backgroundColor": colors}],
            },
            "options": {"responsive": True},
        }
    if chart_type == "line":
        return {
            "type": "line",
            "title": title,
            "data": {
                "labels": chosen,
                "datasets": [{
                    "label": "Value",
                    "data": values,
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
            "labels": chosen,
            "datasets": [{"label": "Value", "data": values, "backgroundColor": colors}],
        },
        "options": {"responsive": True},
    }


def _build_chart_spec(scorecard_result: dict, user_input: str = "") -> dict | None:
    if not CHART_ENABLED_SCORECARD or not scorecard_result.get("ok"):
        return None
    rows = scorecard_result.get("rows") or []
    if not rows:
        return None
    chart_type = _detect_chart_type(user_input)
    intent = (scorecard_result.get("intent") or "").lower()
    if intent == "rank":
        return _rank_chart(rows, chart_type)
    if intent == "list":
        return _snapshot_chart(rows, chart_type)
    return None


def _deterministic_scorecard_table(rows: list[dict], intent: str) -> str:
    """Fallback markdown table when LLM refuses a chart request."""
    if not rows:
        return "No scorecard rows to display."
    if intent == "rank":
        kpis = _kpis_in_rows(rows)
        measure = kpis[0] if kpis else "GTER"
        is_pct = measure in _PCT_COLUMNS
        lines = ["Here is the requested scorecard data:", "",
                 f"| # | Employee | Country | {measure}{' (%)' if is_pct else ''} |",
                 "|---:|---|---|---:|"]
        for i, r in enumerate(rows, 1):
            emp = r.get("EmployeeName") or r.get("EmployeeId") or "—"
            ctry = r.get("CountryName") or r.get("Country") or "N/A"
            v = _to_float(r.get(measure)) or 0.0
            if is_pct:
                v *= 100
            lines.append(f"| {i} | {emp} | {ctry} | {v:,.2f} |")
        lines += ["", "A chart is shown below for reference."]
        return "\n".join(lines)
    row = rows[0]
    chosen = [k for k in ("GTER", "TER", "ANSR", "GlobalSales", "WeightedPipeline")
              if _to_float(row.get(k)) is not None]
    lines = ["Here is your scorecard snapshot:", "", "| KPI | Value |", "|---|---:|"]
    for k in chosen:
        lines.append(f"| {k} | {_to_float(row.get(k)):,.2f} |")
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


def _format_user_envelope(state: RAGState, result: dict) -> str:
    rank_info = state.get("rank_info") or {}
    rank_name = rank_info.get("rank_name", "Staff")
    payload = {
        "user_question": state.get("user_input"),
        "user_rank": rank_name,
        "user_full_access": can_query_other_gui(state.get("rank_code")),
        "user_gui": state.get("gui"),
        "explain": result.get("explain"),
        "intent": result.get("intent"),
        "rowcount": result.get("rowcount"),
        "rows": result.get("rows", [])[:50],
        "source": result.get("source"),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


async def scorecard_format_node(state: RAGState) -> dict:
    with get_tracer_span("node.scorecard_format"):
        result = state.get("scorecard_result") or {}

        # ── Clarification ──
        if result.get("needs_clarification"):
            question = result.get("clarification_question") or (
                "Could you clarify? Try \"show me my scorecard\" or "
                "\"which employee has the highest GTER?\"."
            )
            record_event("scorecard.format", {"path": "clarify"})
            return {
                "ai_content": question,
                "is_free_form": True,
                "messages": [AIMessage(content=question)],
                "events": [],
            }

        # ── Error ──
        if not result.get("ok"):
            error_code = result.get("error_code") or "UNKNOWN"
            apology = (
                "I couldn't run that scorecard query right now. "
                f"({error_code}). Please try again, or rephrase your question."
            )
            record_event("scorecard.format", {"path": "error", "error_code": error_code})
            return {
                "ai_content": apology,
                "is_free_form": True,
                "messages": [AIMessage(content=apology)],
                "events": [],
            }

        # ── Empty ──
        if result.get("rowcount", 0) == 0:
            empty = (
                "I didn't find any matching scorecard rows.\n\n"
                "*Source: UserScoreboard · 0 rows · as of "
                f"{datetime.now(timezone.utc).isoformat(timespec='seconds')}*"
            )
            record_event("scorecard.format", {"path": "empty"})
            return {
                "ai_content": empty,
                "is_free_form": True,
                "messages": [AIMessage(content=empty)],
                "events": [],
            }

        # ── Normal ──
        envelope = _format_user_envelope(state, result)
        messages = [
            SystemMessage(content=SCORECARD_FORMAT_SYSTEM_PROMPT),
            HumanMessage(content=envelope),
        ]
        response = await _build_llm().ainvoke(messages)
        ai_content = (response.content or "").strip()

        record_event(
            "scorecard.format",
            {"path": "ok", "rowcount": result.get("rowcount"), "tokens_out": len(ai_content)},
        )
        user_input = state.get("user_input") or ""
        chart_spec = _build_chart_spec(result, user_input)

        if chart_spec is not None and _looks_like_refusal(ai_content):
            logger.warning("Scorecard LLM refused chart request; substituting deterministic table.")
            ai_content = _deterministic_scorecard_table(
                result.get("rows") or [], (result.get("intent") or "").lower()
            )
            response = AIMessage(content=ai_content)
            record_event("scorecard.format", {"path": "chart_refusal_override"})

        out: dict = {
            "ai_content": ai_content,
            "is_free_form": True,
            "messages": [response],
            "events": [],
        }
        if chart_spec is not None:
            out["scorecard_result"] = {**result, "chart_spec": chart_spec}
            out["chart_spec"] = chart_spec
        return out
