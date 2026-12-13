"""Tool registry with the schemas the model sees and the one place that runs tools."""
from __future__ import annotations

import inspect
from typing import Callable

from ..data_access import DatasetNotFound, PermissionDenied
from ..dates import NAMED_PERIODS, DateRangeError
from .analysis import (attribute_change, change_impact, compare_periods, crosscheck_ads_vs_ga4,
                       decompose_cpa_change)
from .base import DATASET_KEYS, PERIOD_PAIR_ARGS, ToolContext, ToolError, ToolOutput
from .changes import MAY_AFFECT
from .data_tools import (ads_campaign_metrics, ads_change_history, ads_keyword_metrics,
                         ga4_landing_page, ga4_source_medium, get_client_profile)
from ..data_access import DATASETS
from ..sandbox import run_python as _sandbox_run
from .report import save_report_draft
from .web import web_search
import asyncio


def run_python(ctx: ToolContext, code: str, purpose: str = "") -> ToolOutput:
    """Run agent written code in the sandbox against this client's data only."""
    out = _sandbox_run(ctx.store, code)
    if out.get("error"):
        raise ToolError("Your code failed (nothing was recorded):\n" + out["error"][-2000:]
                        + ("\nstdout:\n" + out["stdout"][-1000:] if out.get("stdout") else ""))
    if out.get("result") is None and not out.get("stdout"):
        raise ToolError("The code produced no output. Call emit(result) with the figures.")
    loaded = [d for d in out.get("loaded", []) if d in DATASETS]
    return ToolOutput(
        result={"result": out.get("result"), "stdout": out.get("stdout", ""),
                "datasets_loaded": out.get("loaded", []), "isolation": out.get("isolation")},
        query=f"Python run in the sandbox ({purpose or 'ad-hoc analysis'}):\n{code}",
        sources={ds: [r.get("row_id") or r.get("change_event_id") for r in ctx.store.rows(ds)]
                 for ds in loaded},
        params={"purpose": purpose, "code": code})

# Schema pieces

_PERIOD_NAMES = list(NAMED_PERIODS)
CLIENT_ID = {"type": "string", "description": "Optional. Must be this session's client; "
                                              "any other value is refused."}
PERIOD = {
    "period": {"type": "string", "enum": _PERIOD_NAMES,
               "description": "Named period resolved in code against the data's last date."},
    "start": {"type": "string", "description": "YYYY-MM-DD (use with end instead of period)."},
    "end": {"type": "string", "description": "YYYY-MM-DD, inclusive."},
}
PERIOD_PAIR = {
    "current_period": {"type": "string", "enum": _PERIOD_NAMES},
    "current_start": {"type": "string", "description": "YYYY-MM-DD"},
    "current_end": {"type": "string", "description": "YYYY-MM-DD, inclusive"},
    "previous_period": {"type": "string", "enum": _PERIOD_NAMES,
                        "description": "Default: same-length period just before current."},
    "previous_start": {"type": "string"},
    "previous_end": {"type": "string"},
}


def _filters(dataset: str) -> dict:
    keys = DATASET_KEYS[dataset]
    return {"type": "object",
            "description": f"Optional {{key: [values]}}. Keys: {', '.join(keys)}. Unknown "
                           f"values are an error that lists the valid ones.",
            "properties": {k: {"type": "array", "items": {"type": "string"}} for k in keys}}


def _group_by(dataset: str) -> dict:
    return {"type": "array", "items": {"type": "string",
                                       "enum": list(DATASET_KEYS[dataset]) + ["date", "week"]}}


def _schema(name: str, description: str, properties: dict, required: list[str] = ()) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {**properties, "client_id": CLIENT_ID},
                       "required": list(required)}}}


def _metrics_schema(name: str, dataset: str, description: str) -> dict:
    return _schema(name, description, {**PERIOD, "group_by": _group_by(dataset),
                                       "filters": _filters(dataset)})


# Registry

TOOLS: dict[str, tuple[Callable[..., ToolOutput], dict]] = {
    "get_client_profile": (get_client_profile, _schema(
        "get_client_profile",
        "Client facts derived from the data: date range, resolved periods (with weekday "
        "calendar), campaigns, devices, GA4 channels, change types, data-quality notes.", {})),
    "ads_campaign_metrics": (ads_campaign_metrics, _metrics_schema(
        "ads_campaign_metrics", "ads_campaign_daily",
        "Google Ads campaign metrics for one period: cost, clicks, impressions, conversions, "
        "cost per conversion, CPC, conversion rate, CTR, ROAS, impression share (Search only). "
        "Group by campaign, campaign_type, device, date or week.")),
    "ads_keyword_metrics": (ads_keyword_metrics, _metrics_schema(
        "ads_keyword_metrics", "ads_keyword_daily",
        "Google Ads keyword metrics (Search campaigns only) for one period.")),
    "ads_change_history": (ads_change_history, _schema(
        "ads_change_history",
        "Account change events (bids, budgets, bidding strategy, keywords, ads, URLs, "
        "conversion tracking) with account-local date and weekday, a category, the linked "
        "campaign and what the change may affect. Default: the whole data range.",
        {**PERIOD,
         "categories": {"type": "array", "items": {"type": "string", "enum": list(MAY_AFFECT)}},
         "campaign": {"type": "string", "description": "Exact campaign name; account-level "
                                                       "events are always included."}})),
    "ga4_source_medium": (ga4_source_medium, _metrics_schema(
        "ga4_source_medium", "ga4_source_medium",
        "GA4 sessions, key events, revenue by source/medium or channel. Paid and non-paid "
        "traffic are always kept separate (enforced).")),
    "ga4_landing_page": (ga4_landing_page, _metrics_schema(
        "ga4_landing_page", "ga4_landing_page",
        "GA4 sessions, key events, revenue by landing page (and source/medium or channel). "
        "Paid and non-paid traffic are always kept separate (enforced).")),
    "compare_periods": (compare_periods, _schema(
        "compare_periods",
        "Compare two periods on one dataset, overall and per group: previous, current, change "
        "and change_pct for each metric (percentage points for *_pct metrics).",
        {"dataset": {"type": "string", "enum": list(DATASET_KEYS)},
         **PERIOD_PAIR,
         "group_by": {"type": "array", "items": {"type": "string"}},
         "filters": {"type": "object", "description": "{key: [values]}; keys depend on dataset."},
         "metrics": {"type": "array", "items": {"type": "string"},
                     "description": "Optional subset of metric names."}},
        ["dataset"])),
    "decompose_cpa_change": (decompose_cpa_change, _schema(
        "decompose_cpa_change",
        "Split the change in cost per conversion between two periods into exact per-segment "
        "contributions (CPC, conversion-rate and mix effects) that add up to the total "
        "change. Also checks the change against earlier period-over-period moves.",
        {"by": {"type": "array", "items": {"type": "string"},
                "description": "Segment keys, e.g. ['campaign'], ['device'], "
                               "['campaign','device'], ['keyword']. Default ['campaign']."},
         "filters": {"type": "object",
                     "description": "{key: [values]}, e.g. {'campaign_type': ['SEARCH']}."},
         **PERIOD_PAIR})),
    "attribute_change": (attribute_change, _schema(
        "attribute_change",
        "Assign components of a decompose_cpa_change result to suspected causes. Labels are "
        "checked in code: a cause tied to a change event must agree with change_impact's "
        "suggested_label (you may only downgrade, with a note); 'supported' needs a "
        "change_event_id. Returns each cause's contribution, the components not assigned "
        "(by name), and table_markdown: paste that table into the answer unchanged.",
        {"decomposition_evidence_id": {"type": "string"},
         "causes": {"type": "array", "items": {"type": "object", "properties": {
             "label": {"type": "string"},
             "status": {"type": "string", "enum": ["supported", "ruled_out",
                                                   "cannot_be_determined"]},
             "change_event_id": {"type": "string",
                                 "description": "The change event behind this cause. Required "
                                                "for 'supported'; run change_impact for it first."},
             "component_ids": {"type": "array", "items": {"type": "string"}},
             "evidence_ids": {"type": "array", "items": {"type": "string"}},
             "note": {"type": "string",
                      "description": "Required when you downgrade change_impact's suggested label."}},
             "required": ["label", "status"]}}},
        ["decomposition_evidence_id", "causes"])),
    "crosscheck_ads_vs_ga4": (crosscheck_ads_vs_ga4, _schema(
        "crosscheck_ads_vs_ga4",
        "Google Ads conversions vs GA4 key events from google / cpc only, per day and per "
        "period, with the Ads/GA4 ratio, days where it shifts, and tracking changes in the "
        "window. Use to check whether a conversion drop is real or a measurement change.",
        {**PERIOD_PAIR, "ads_filters": _filters("ads_campaign_daily")})),
    "change_impact": (change_impact, _schema(
        "change_impact",
        "Before/after metrics around one change event (equal windows, change day separate), "
        "against a control group of other same-type campaigns, plus other changes in the "
        "same window that would confound it. Returns suggested_label (supported / ruled_out / "
        "cannot_be_determined) computed in code from timing, size, control and confounders.",
        {"change_event_id": {"type": "string"},
         "window_days": {"type": "integer", "minimum": 1, "maximum": 28}},
        ["change_event_id"])),
    "run_python": (run_python, _schema(
        "run_python",
        "Run Python you write, for questions no other tool answers. Runs isolated with ONLY "
        "this client's data: load(name) returns a dataset's rows (list of dicts; names: "
        + ", ".join(DATASETS) + "; load('meta') gives metadata). Standard library only "
        "(math, statistics, collections, datetime, zoneinfo, itertools, re, csv, decimal...). "
        "Call emit(obj) with a JSON-serialisable result; quote only figures it returns. "
        "No files outside ./data, no network.",
        {"code": {"type": "string"},
         "purpose": {"type": "string", "description": "One line: what this computes."}},
        ["code"])),
    "save_report_draft": (save_report_draft, _schema(
        "save_report_draft",
        "Save a client-report draft file for a reviewer to approve. Use when asked to draft "
        "the client report/explanation. summary_markdown is the client-facing text: short, "
        "plain language, every figure cited [E#] and copied exactly. It is verified first and "
        "refused if any figure does not match; the file gets the full source list, the "
        "evidence behind it and a reviewer checklist automatically.",
        {"title": {"type": "string"}, "summary_markdown": {"type": "string"}},
        ["title", "summary_markdown"])),
    "web_search": (web_search, _schema(
        "web_search",
        "Search the public web for context the client data cannot show: platform outages, "
        "policy changes, competitor promotions, holidays. Never include the client's name, "
        "IDs or figures in the query (refused). Results are W# evidence: cite them only in a "
        "separate 'Public context' section, never as proof of a cause in the client's data.",
        {"query": {"type": "string"}}, ["query"])),
    "recall_evidence": (None, _schema(
        "recall_evidence",
        "Re-read an earlier result by its evidence ID (e.g. from a previous question in this "
        "conversation) instead of re-running the analysis. Creates no new evidence.",
        {"evidence_id": {"type": "string"}}, ["evidence_id"])),
}


def tool_schemas() -> list[dict]:
    return [schema for _, schema in TOOLS.values()]


def run_tool(ctx: ToolContext, name: str, args: dict | None) -> dict:
    """Run one tool call from the model and always return plain data."""
    args = dict(args or {})
    try:
        # Permission check comes before anything else.
        ctx.store.ctx.check(args.pop("client_id", None))
        if name not in TOOLS:
            return {"error": f"Unknown tool {name!r}.", "error_type": "invalid_request"}
        if name == "recall_evidence":
            ev = ctx.evidence.get(str(args.get("evidence_id", "")))
            return {"evidence_id": ev.id, "tool": ev.tool, "query": ev.query,
                    "params": ev.params, "sources": ev.source_summary(), "result": ev.result,
                    "note": "Earlier evidence, re-read (not re-run)."}
        if name in ASYNC_TOOLS:
            return {"error": f"{name} must be run with run_tool_async.",
                    "error_type": "invalid_request"}
        fn, _ = TOOLS[name]
        accepted = set(inspect.signature(fn).parameters) - {"ctx"}
        if any(p.kind == p.VAR_KEYWORD for p in inspect.signature(fn).parameters.values()):
            accepted |= set(PERIOD_PAIR_ARGS)
        unknown = set(args) - accepted
        if unknown:
            return {"error": f"Unknown argument(s) {sorted(unknown)} for {name}. Accepted: "
                             f"{sorted(accepted - {'period_args'})}.",
                    "error_type": "invalid_request"}
        out = fn(ctx, **args)
    except PermissionDenied as e:
        return {"error": str(e), "error_type": "permission_denied"}
    except (ToolError, DateRangeError, DatasetNotFound, KeyError, TypeError, ValueError) as e:
        msg = e.args[0] if isinstance(e, KeyError) and e.args else str(e)
        return {"error": msg, "error_type": "invalid_request"}
    return _record(ctx, name, out)


def _record(ctx: ToolContext, name: str, out: ToolOutput) -> dict:
    """Save the result as evidence and shape the reply."""
    if not out.record:
        return {"tool": name, "query": out.query, "result": out.result}
    ev = ctx.evidence.add(name, out.params, out.query, out.sources, out.result, prefix=out.prefix)
    return {"evidence_id": ev.id, "tool": name, "query": out.query, "params": out.params,
            "sources": ev.source_summary(), "result": out.result}


ASYNC_TOOLS = {"web_search"}


async def run_tool_async(ctx: ToolContext, name: str, args: dict | None) -> dict:
    """Async version used by the agent, with the same permission check."""
    if name not in ASYNC_TOOLS:
        return await asyncio.to_thread(run_tool, ctx, name, args)
    args = dict(args or {})
    try:
        ctx.store.ctx.check(args.pop("client_id", None))
        unknown = set(args) - {"query"}
        if unknown:
            return {"error": f"Unknown argument(s) {sorted(unknown)} for {name}.",
                    "error_type": "invalid_request"}
        out = await web_search(ctx, **args)
    except PermissionDenied as e:
        return {"error": str(e), "error_type": "permission_denied"}
    except (ToolError, TypeError, ValueError) as e:
        return {"error": str(e), "error_type": "invalid_request"}
    except Exception as e:  # network or model failure, report it without crashing the turn
        return {"error": f"Web search failed: {type(e).__name__}: {str(e)[:200]}",
                "error_type": "unavailable"}
    return _record(ctx, name, out)
