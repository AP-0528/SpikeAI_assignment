"""Analysis tools, all the arithmetic for comparing periods and explaining changes happens here."""
from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import timedelta

from ..channels import classify
from ..dates import Period, parse_date, previous_period
from ..metrics import (ads_metrics, display, div, ga4_metrics, group_rows, pct_change, rnd,
                       round_preserving_sum, sum_ads, sum_ga4)
from .base import (DATASET_KEYS, ToolContext, ToolError, ToolOutput, cap, check_group_by,
                   describe, enforce_paid_split, filter_rows, get_period_pair, in_period,
                   kind, metrics_for, row_id)
from .changes import describe_event

ADS_COMPARE = ["cost", "conversions", "cost_per_conversion", "clicks", "cpc",
               "conversion_rate_pct", "impressions", "ctr_pct", "search_impression_share_pct",
               "search_budget_lost_is_pct", "search_rank_lost_is_pct"]
GA4_COMPARE = ["sessions", "key_events", "revenue", "key_event_rate_pct",
               "engagement_rate_pct"]
STATUSES = ("supported", "ruled_out", "cannot_be_determined")


def diff(cur: dict, prev: dict, metrics: list[str]) -> dict:
    """Previous, current and change per metric, computed from unrounded values then rounded for display."""
    dc, dp = display(cur), display(prev)
    out = {}
    for m in metrics:
        c, p = cur.get(m), prev.get(m)
        if c is None and p is None:
            continue
        e = {"previous": dp.get(m), "current": dc.get(m)}
        if c is not None and p is not None:
            e["change"] = rnd(c - p, 2)
            e["change_pct"] = rnd(pct_change(c, p), 1)
        out[m] = e
    return out


# Compare periods

def compare_periods(ctx: ToolContext, dataset: str, group_by=None, filters=None,
                    metrics=None, **period_args) -> ToolOutput:
    notes: list[str] = []
    cur, prev = get_period_pair(ctx, period_args, notes)
    if dataset not in DATASET_KEYS:
        raise ToolError(f"Unknown dataset {dataset!r}. Use one of {', '.join(DATASET_KEYS)}.")
    group_by = enforce_paid_split(dataset, check_group_by(dataset, group_by), filters, notes)
    if "date" in group_by or "week" in group_by:
        raise ToolError("compare_periods matches groups across periods, so it cannot group by "
                        "date or week. Use the metrics tools with group_by=['date'] instead.")
    metrics = metrics or (ADS_COMPARE if kind(dataset) == "ads" else GA4_COMPARE)
    rows = filter_rows(ctx, dataset, filters)
    r_cur, r_prev = in_period(rows, cur), in_period(rows, prev)
    if not r_cur and not r_prev:
        raise ToolError("No rows match these filters in either period.")

    def compare(a: list[dict], b: list[dict]) -> dict:
        return diff(metrics_for(dataset, a, raw=True), metrics_for(dataset, b, raw=True), metrics)

    result: dict = {"current": cur.to_dict(), "previous": prev.to_dict(),
                    "filters": filters or {}, "group_by": group_by}
    if kind(dataset) == "ads":
        result["total"] = compare(r_cur, r_prev)
    else:
        gc, gp = group_rows(r_cur, ["paid"]), group_rows(r_prev, ["paid"])
        result["totals_by_paid"] = {k[0]: compare(gc.get(k, []), gp.get(k, []))
                                    for k in sorted(set(gc) | set(gp))}
    if group_by:
        gc, gp = group_rows(r_cur, group_by), group_rows(r_prev, group_by)
        groups = [{**dict(zip(group_by, k)), "metrics": compare(gc.get(k, []), gp.get(k, []))}
                  for k in sorted(set(gc) | set(gp), key=lambda k: tuple(map(str, k)))]
        result["groups"] = cap(groups, notes)
    if notes:
        result["notes"] = notes
    return ToolOutput(result=result, query=describe(dataset, [cur, prev], filters, group_by)
                      + " change = current - previous; change_pct = change / previous * 100, "
                        "both computed from unrounded figures, then rounded.",
                      sources={dataset: [row_id(r) for r in r_cur + r_prev]},
                      params={"dataset": dataset, "current": cur.to_dict(),
                              "previous": prev.to_dict(), "group_by": group_by,
                              "filters": filters or {}, "metrics": metrics})


# Decompose a change in cost per conversion

KEYWORD_KEYS = {"keyword", "ad_group", "match_type"}


def _cpa_baseline(rows: list[dict], cur: Period, prev: Period, data: Period,
                  this_change_pct: float | None) -> dict | None:
    """How much cost per conversion normally moves between earlier periods of the same length."""
    windows, w = [], prev
    while w.start >= data.start:
        windows.append(w)
        w = previous_period(w)
    cpas = [ads_metrics(sum_ads(in_period(rows, w)), raw=True)["cost_per_conversion"] for w in windows]
    changes = [pct_change(cpas[i], cpas[i + 1]) for i in range(len(cpas) - 1)
               if cpas[i] is not None and cpas[i + 1] is not None]
    if len(changes) < 3:
        return None
    abs_changes = [abs(c) for c in changes]
    return {
        "earlier_comparisons": len(changes),
        "window_days": cur.days,
        "median_abs_change_pct": rnd(statistics.median(abs_changes), 1),
        "max_abs_change_pct": rnd(max(abs_changes), 1),
        "this_change_pct": this_change_pct,
        "larger_than_all_earlier": this_change_pct is not None
                                   and abs(this_change_pct) > max(abs_changes),
    }


MAX_PLAYERS = 16  # exact split is fast up to this many players, more segments get grouped


def _shapley(players: list, value) -> list[float]:
    """Exact Shapley values, each driver's effect averaged over every order of applying the changes."""
    n = len(players)
    v = [value(mask) for mask in range(1 << n)]
    weight = [math.factorial(k) * math.factorial(n - k - 1) / math.factorial(n) for k in range(n)]
    phi = [0.0] * n
    for i in range(n):
        bit = 1 << i
        for mask in range(1 << n):
            if not mask & bit:
                phi[i] += weight[bin(mask).count("1")] * (v[mask | bit] - v[mask])
    return phi


def decompose_cpa_change(ctx: ToolContext, by=None, filters=None, **period_args) -> ToolOutput:
    """Split the change in cost per conversion into exact contributions per segment that add up to the total."""
    notes: list[str] = []
    by = list(by or ["campaign"])
    dataset = "ads_keyword_daily" if KEYWORD_KEYS & set(by) else "ads_campaign_daily"
    bad = [b for b in by if b not in DATASET_KEYS[dataset]]
    if bad:
        raise ToolError(f"Cannot break down by {bad}. Use keys from: "
                        f"{', '.join(DATASET_KEYS[dataset])}.")
    cur, prev = get_period_pair(ctx, period_args, notes)
    rows = filter_rows(ctx, dataset, filters)
    r1, r0 = in_period(rows, cur), in_period(rows, prev)
    s1, s0 = sum_ads(r1), sum_ads(r0)
    conv1, conv0 = s1.get("conversions", 0), s0.get("conversions", 0)
    if not conv1 or not conv0:
        raise ToolError("Cost per conversion is undefined: zero conversions in "
                        f"{'current' if not conv1 else 'previous'} period for these filters.")
    m1, m0 = ads_metrics(s1, raw=True), ads_metrics(s0, raw=True)
    total = rnd(m1["cost_per_conversion"] - m0["cost_per_conversion"])
    total_pct = rnd(pct_change(m1["cost_per_conversion"], m0["cost_per_conversion"]), 1)

    # Spend and conversions per segment for both periods
    g1, g0 = group_rows(r1, by), group_rows(r0, by)
    segs = []
    for key in sorted(set(g1) | set(g0), key=lambda k: tuple(map(str, k))):
        a, b = sum_ads(g1.get(key, [])), sum_ads(g0.get(key, []))
        segs.append({"label": " / ".join(map(str, key)), "cur": a, "prev": b})
    if len(segs) > MAX_PLAYERS:
        segs.sort(key=lambda x: abs(x["cur"].get("cost", 0) - x["prev"].get("cost", 0))
                  + abs(x["cur"].get("conversions", 0) - x["prev"].get("conversions", 0)),
                  reverse=True)
        keep, rest = segs[:MAX_PLAYERS - 1], segs[MAX_PLAYERS - 1:]
        other = {"label": f"Other ({len(rest)} segments)", "cur": defaultdict(float),
                 "prev": defaultdict(float)}
        for x in rest:
            for per in ("cur", "prev"):
                for k, v in x[per].items():
                    other[per][k] += v
        segs = keep + [other]
        notes.append(f"{len(rest)} smallest segments are grouped as 'Other'.")

    split_fields = 2 * len(segs) <= MAX_PLAYERS
    if split_fields:  # each segment's spend and conversions are separate drivers
        players = [(i, f) for i in range(len(segs)) for f in ("spend", "conversions")]
    else:  # whole segments are the drivers
        players = [(i, "segment") for i in range(len(segs))]
        notes.append("Many segments: each segment is one driver (spend and conversions "
                     "together).")

    def value(mask: int) -> float:
        cost = conv = 0.0
        for j, (i, f) in enumerate(players):
            on = bool(mask >> j & 1)
            seg = segs[i]
            if f in ("spend", "segment"):
                cost += (seg["cur"] if on else seg["prev"]).get("cost", 0)
            if f in ("conversions", "segment"):
                conv += (seg["cur"] if on else seg["prev"]).get("conversions", 0)
        if not split_fields:
            pass
        if conv <= 0:
            raise ToolError("The breakdown is undefined: some combination of segments has zero "
                            "conversions. Use a coarser breakdown (e.g. by campaign).")
        return cost / conv

    if split_fields:
        # Spend and conversion drivers are separate, so sum both halves explicitly.
        def value(mask: int) -> float:  # noqa: F811 (clearer as a full redefinition)
            cost = conv = 0.0
            for j, (i, f) in enumerate(players):
                on = bool(mask >> j & 1)
                src = segs[i]["cur"] if on else segs[i]["prev"]
                if f == "spend":
                    cost += src.get("cost", 0)
                else:
                    conv += src.get("conversions", 0)
            if conv <= 0:
                raise ToolError("The breakdown is undefined: some combination of segments has "
                                "zero conversions. Use a coarser breakdown (e.g. by campaign).")
            return cost / conv

    phi = _shapley(players, value)
    values, _ = round_preserving_sum(phi, 2, target=total)
    order = sorted(range(len(players)), key=lambda i: abs(values[i]), reverse=True)
    shares = round_preserving_sum([values[i] / total * 100 for i in order], 1, target=100)[0] \
        if total else [None] * len(order)
    components = [{"id": f"c{n + 1}", "segment": segs[players[i][0]]["label"],
                   "effect": players[i][1], "value": values[i], "share_of_change_pct": shares[n]}
                  for n, i in enumerate(order)]

    # Segment table with totals and how each segment's own metrics moved
    segments = []
    for seg in segs:
        a, b = ads_metrics(seg["cur"], raw=True), ads_metrics(seg["prev"], raw=True)
        contribution = rnd(sum(c["value"] for c in components if c["segment"] == seg["label"]))
        segments.append({
            "segment": seg["label"], "contribution": contribution,
            "previous": {**{k: display(b)[k] for k in ("cost", "conversions",
                                                        "cost_per_conversion", "cpc",
                                                        "conversion_rate_pct")},
                         "conversion_share_pct": rnd(100 * (b["conversions"] or 0) / conv0, 1)},
            "current": {**{k: display(a)[k] for k in ("cost", "conversions",
                                                       "cost_per_conversion", "cpc",
                                                       "conversion_rate_pct")},
                        "conversion_share_pct": rnd(100 * (a["conversions"] or 0) / conv1, 1)},
            "own_change_pct": {k: rnd(pct_change(a[k], b[k]), 1)
                               for k in ("cost", "conversions", "cost_per_conversion", "cpc",
                                         "conversion_rate_pct")},
        })
    segments.sort(key=lambda x: abs(x["contribution"] or 0), reverse=True)

    # Overall split into cost per click and conversion rate
    overall = None
    cpc1, cpc0 = m1["cpc"], m0["cpc"]
    cpa1x, cpa0x = m1["cost_per_conversion"], m0["cost_per_conversion"]
    if cpc1 and cpc0 and abs(math.log(cpa1x / cpa0x)) > 1e-12:
        f = math.log(cpc1 / cpc0) / math.log(cpa1x / cpa0x)
        (cpc_part, cvr_part), _ = round_preserving_sum([total * f, total * (1 - f)], 2, total)
        overall = {"cpc_effect": cpc_part, "conversion_rate_effect": cvr_part,
                   **diff(m1, m0, ["cpc", "conversion_rate_pct"])}

    # Keyword data may not cover all campaign spend
    if dataset == "ads_keyword_daily":
        camps = {r["campaign_name"] for r in r1 + r0}
        camp_rows = [r for r in ctx.store.rows("ads_campaign_daily") if r["campaign_name"] in camps]
        camp_cost = sum(r["cost"] for r in in_period(camp_rows, cur) + in_period(camp_rows, prev))
        kw_cost = s1.get("cost", 0) + s0.get("cost", 0)
        coverage = rnd(100 * kw_cost / camp_cost, 1) if camp_cost else None
        if coverage is not None and abs(coverage - 100) > 0.5:
            notes.append(f"Keyword rows cover {coverage}% of these campaigns' cost; the rest "
                         f"(e.g. search terms not tied to a keyword) is not in this breakdown.")

    d1, d0 = display(m1), display(m0)
    result = {
        "metric": "cost_per_conversion",
        "current": cur.to_dict() | {k: d1[k] for k in ("cost", "conversions", "cost_per_conversion")},
        "previous": prev.to_dict() | {k: d0[k] for k in ("cost", "conversions", "cost_per_conversion")},
        "filters": filters or {}, "by": by,
        "change": {"total_change": total, "total_change_pct": total_pct},
        "history_check": _cpa_baseline(rows, cur, prev, ctx.data_range, total_pct),
        "how_to_read": ("Each component is one driver's Shapley contribution to the change in "
                        "blended cost per conversion. 'spend' = the segment's change in cost, "
                        "'conversions' = its change in conversions (losing cheap conversions "
                        "raises the blend, e.g. after a budget cut). Components add up exactly "
                        "to total_change; there is no unexplained residual."),
        "components": components,
        "segments": segments,
        "overall_split": overall,
        "check": {"sum_of_components": rnd(sum(c["value"] for c in components)),
                  "total_change": total},
    }
    if notes:
        result["notes"] = notes
    query = (describe(dataset, [cur, prev], filters, by) + " Decomposition: blended CPA = "
             "SUM(cost)/SUM(conversions); each segment's spend and conversions are drivers; "
             "each driver's Shapley value = its effect on blended CPA averaged over all orders "
             "of switching drivers from previous to current period (exact sum). Computed from "
             "unrounded values; rounded to cents with largest-remainder so components add up to "
             "the displayed change.")
    return ToolOutput(result=result, query=query,
                      sources={dataset: [row_id(r) for r in r1 + r0]},
                      params={"by": by, "filters": filters or {}, "current": cur.to_dict(),
                              "previous": prev.to_dict()})


# Attribute the change to causes

LABEL_ORDER = {"supported": 2, "cannot_be_determined": 1, "ruled_out": 0}
ALLOWED = {  # labels the model may use for each suggested label
    "supported": {"supported", "cannot_be_determined"},
    "cannot_be_determined": {"cannot_be_determined"},
    "ruled_out": {"ruled_out", "cannot_be_determined"},
}
NICE = {"supported": "Supported", "ruled_out": "Ruled out",
        "cannot_be_determined": "Cannot be determined"}


MIN_SHARE_PCT = 5.0  # a supported cause with less share than this is suspect
UNEXPLAINED_SHARE_PCT = 25.0  # a ruled out change on a campaign with this much unexplained share is suspect


def _impact_effect(impact_result: dict) -> tuple[float | None, bool]:
    """Effect of a change on cost per conversion in its before and after test, and whether a control was used."""
    v = (impact_result.get("treated_minus_control_change_pct") or {}).get("cost_per_conversion")
    if v is not None:
        return v, True
    v = ((impact_result.get("treated") or {}).get("before_vs_after", {})
         .get("cost_per_conversion") or {}).get("change_pct")
    return v, False


def _impact_direction(impact_result: dict) -> int:
    """Direction of a change's effect on cost per conversion, up, down or none."""
    v, _ = _impact_effect(impact_result)
    return 0 if not v else (1 if v > 0 else -1)


def consistency_check(status: str, category: str, contribution: float, total: float,
                      direction: int, effect_pct: float | None = None,
                      vs_control: bool = False) -> str | None:
    """Check a supported cause's share and its before and after effect agree, and say why if they do not."""
    if status != "supported" or not total:
        return None
    share = contribution / total * 100
    if abs(share) < MIN_SHARE_PCT:
        return (f"its share of the split is {rnd(share, 1)}%, too small for the effect the "
                f"before/after test found")
    if category != "budget" and direction and contribution and (contribution > 0) != (direction > 0):
        if effect_pct is None:
            return ("its share of the split and its before/after effect point in opposite "
                    "directions")
        effect = (f"{effect_pct:+.1f} points on cost per conversion "
                  + ("relative to the control campaigns" if vs_control else "before vs after"))
        if abs(effect_pct) < MATERIAL_PCT:
            return (f"its before/after effect is only {effect}"
                    + (", which moved about as much," if vs_control else ",")
                    + f" too small to back its {rnd(share, 1)}% share of the split")
        return (f"its share of the split ({rnd(share, 1)}%) and its before/after effect "
                f"({effect}) point in opposite directions")
    return None


def _impact_for(ctx: ToolContext, event_id: str):
    hits = [e for e in ctx.evidence.all()
            if e.tool == "change_impact" and e.params.get("change_event_id") == event_id]
    return hits[-1] if hits else None


def attribute_change(ctx: ToolContext, decomposition_evidence_id: str,
                     causes: list[dict]) -> ToolOutput:
    """Assign parts of the split to causes, code checks every label and builds the causes table."""
    ev = ctx.evidence.get(decomposition_evidence_id)
    if ev.tool != "decompose_cpa_change":
        raise ToolError(f"{decomposition_evidence_id} is a {ev.tool} result, not a "
                        f"decompose_cpa_change result.")
    comps = {c["id"]: c for c in ev.result["components"]}
    total_cents = round(ev.result["change"]["total_change"] * 100)
    names = [c["campaign_name"] for c in ctx.profile["campaigns"]]
    events = {e["change_event_id"]: e for e in ctx.store.rows("ads_change_history")}
    used: dict[str, str] = {}
    out = []
    downgraded: list[dict] = []

    def events_cat(eid: str) -> str:
        return describe_event(events[eid], ctx.tz, names)["category"]

    for c in causes:
        label, status = c.get("label"), c.get("status")
        ids = list(c.get("component_ids") or [])
        event_id = c.get("change_event_id")
        note = (c.get("note") or "").strip()
        if not label:
            raise ToolError("Each cause needs a label.")
        if status not in STATUSES:
            raise ToolError(f"Cause {label!r}: status must be one of {STATUSES}.")
        if status == "ruled_out" and ids:
            raise ToolError(f"Cause {label!r} is ruled_out, so it cannot be given components. "
                            f"Leave its components unassigned; they will be listed by name.")
        suggested = None
        account_wide = False
        if event_id:
            if event_id not in events:
                raise ToolError(f"Cause {label!r}: no change event {event_id!r}.")
            impact = _impact_for(ctx, event_id)
            if impact is None:
                raise ToolError(f"Cause {label!r}: run change_impact for {event_id} first; its "
                                f"suggested_label decides which labels are allowed.")
            suggested = impact.result["suggested_label"]
            if status not in ALLOWED[suggested["label"]]:
                raise ToolError(
                    f"Cause {label!r}: change_impact ({impact.id}) suggests "
                    f"{suggested['label']} ({suggested['rule']}; {' '.join(suggested['reasons'])}). "
                    f"Allowed labels: {sorted(ALLOWED[suggested['label']])}.")
            if status != suggested["label"] and not note:
                raise ToolError(f"Cause {label!r}: you changed the suggested label "
                                f"{suggested['label']} to {status}; give the reason in 'note'.")
            d = describe_event(events[event_id], ctx.tz, names)
            account_wide = d["campaign"] is None
            if d["campaign"] is None and ids and set(ids) != set(comps):
                raise ToolError(f"Cause {label!r} is account-wide ({d['category']}): it affected "
                                f"every campaign, so it cannot take only some campaigns' "
                                f"components. Leave components unassigned and quote its size from "
                                f"crosscheck_ads_vs_ga4's measurement_vs_real instead.")
            if d["campaign"] and ids:
                wrong = [i for i in ids if d["campaign"] not in comps.get(i, {}).get("segment", "")]
                if wrong:
                    raise ToolError(f"Cause {label!r} changed {d['campaign']!r}, but components "
                                    f"{wrong} belong to other segments.")
        elif status == "supported":
            raise ToolError(f"Cause {label!r}: 'supported' needs the change event behind it "
                            f"(change_event_id) so the label can be checked against the "
                            f"evidence. Without one, use cannot_be_determined.")
        for i in ids:
            if i not in comps:
                raise ToolError(f"No component {i!r} in {decomposition_evidence_id}.")
            if i in used:
                raise ToolError(f"Component {i} is assigned to both {used[i]!r} and {label!r}.")
            used[i] = label
        for e in c.get("evidence_ids") or []:
            ctx.evidence.get(e)  # fails if the cited evidence does not exist
        if event_id and ids and not account_wide:
            reason = consistency_check(status, events_cat(event_id),
                                       sum(comps[i]["value"] for i in ids),
                                       ev.result["change"]["total_change"],
                                       _impact_direction(impact.result),
                                       *_impact_effect(impact.result))
            if reason:
                note = (note + " " if note else "") + f"Downgraded by the consistency check: {reason}."
                downgraded.append({"label": label, "from": status, "reason": reason})
                status = "cannot_be_determined"
        out.append({"label": label, "status": status, "change_event_id": event_id,
                    "suggested_label": suggested["label"] if suggested else None,
                    "impact_evidence_id": impact.id if event_id else None,
                    "account_wide": account_wide and not ids,
                    "component_ids": ids,
                    "_cents": sum(round(comps[i]["value"] * 100) for i in ids),
                    "evidence_ids": c.get("evidence_ids") or [], "note": note})
    # Ruled out but its campaign carries a large unexplained share, so the honest label is cannot be determined.
    total = ev.result["change"]["total_change"]
    explained = {comps[i]["segment"] for i, lbl in used.items()
                 if any(o["label"] == lbl and o["status"] != "ruled_out" for o in out)}
    for o in out:
        if o["status"] != "ruled_out" or not o["change_event_id"] or not total:
            continue
        camp = describe_event(events[o["change_event_id"]], ctx.tz, names)["campaign"]
        if not camp:
            continue
        segs = [sg for sg in ev.result["segments"] if camp in sg["segment"]]
        share = sum(sg["contribution"] for sg in segs) / total * 100
        if share >= UNEXPLAINED_SHARE_PCT and not any(sg["segment"] in explained for sg in segs):
            reason = (f"{camp} carries {rnd(share, 1)}% of the change and no other cause "
                      f"explains it, so this change cannot be ruled out")
            o["note"] = (o["note"] + " " if o["note"] else "") + f"Downgraded by the consistency check: {reason}."
            downgraded.append({"label": o["label"], "from": "ruled_out", "reason": reason})
            o["status"] = "cannot_be_determined"

    unassigned = [comps[i] for i in comps if i not in used]
    na_cents = total_cents - sum(c["_cents"] for c in out)
    values = [c["_cents"] for c in out] + [na_cents]
    shares = (round_preserving_sum([v / total_cents * 100 for v in values], 1, target=100)[0]
              if total_cents else [None] * len(values))
    for c, sh in zip(out, shares):
        c["contribution"] = rnd(c.pop("_cents") / 100)
        c["share_of_change_pct"] = sh
    not_assigned = {"contribution": rnd(na_cents / 100), "share_of_change_pct": shares[-1],
                    "components": [{"id": u["id"], "segment": u["segment"], "effect": u["effect"],
                                    "value": u["value"]} for u in unassigned]}

    # Causes table built here so the answer matches this result exactly.
    def cell_ev(c):
        ids = [x for x in ([c["impact_evidence_id"], decomposition_evidence_id] + c["evidence_ids"]) if x]
        return ", ".join(dict.fromkeys(ids))
    rows = ["| Cause | Status | Contribution | Evidence |", "|---|---|---|---|"]
    for c in out:
        share = f" ({c['share_of_change_pct']}%)" if c["share_of_change_pct"] is not None else ""
        amount = f"{c['contribution']:.2f}{share}"
        if c["account_wide"] and c["status"] != "ruled_out":
            amount = ("not split by campaign (account-wide; size from crosscheck_ads_vs_ga4 "
                      "measurement_vs_real)")
        rows.append(f"| {c['label']} | {NICE[c['status']]} | {amount} | {cell_ev(c)} |")
    if unassigned:
        parts = "; ".join(f"{u['segment']} {u['effect']} {u['value']:.2f}" for u in unassigned)
        share = f" ({not_assigned['share_of_change_pct']}%)" \
            if not_assigned["share_of_change_pct"] is not None else ""
        rows.append(f"| Not assigned to a cause: {parts} | – | "
                    f"{not_assigned['contribution']:.2f}{share} | {decomposition_evidence_id} |")
    parts = " + ".join(f"{c['contribution']:.2f}" for c in out)
    result = {
        "decomposition": decomposition_evidence_id,
        "total_change": ev.result["change"]["total_change"],
        "total_change_pct": ev.result["change"]["total_change_pct"],
        "causes": out,
        "not_assigned": not_assigned,
        "residual": 0.0,
        "residual_note": "The decomposition is exact, so nothing is unexplained. Components not "
                         "assigned to a cause are listed by name; never call them 'unexplained'.",
        "table_markdown": "\n".join(rows),
        "consistency_downgrades": downgraded,
        "check": f"{parts or '0.00'} + {not_assigned['contribution']:.2f} (not assigned) = "
                 f"{total_cents / 100:.2f}",
    }
    return ToolOutput(result=result,
                      query=f"Sum of components from {decomposition_evidence_id} per cause "
                            f"(in cents); labels checked against change_impact suggested_label; "
                            f"not assigned = total change - sum of causes, listed by component.",
                      sources=ev.sources,
                      params={"decomposition_evidence_id": decomposition_evidence_id,
                              "causes": causes})


# Cross check Google Ads against GA4

Z_FLAG = 3.0  # a day this many standard deviations from normal is flagged
Z_SHIFT = 2.0  # days beyond this that last to the end count as a sustained shift
SHIFT_MIN_DAYS = 3


def _daily_ads_vs_ga4(ads: list[dict], ga: list[dict], p: Period) -> list[dict]:
    a, g = group_rows(in_period(ads, p), ["date"]), group_rows(in_period(ga, p), ["date"])
    out = []
    for k in sorted(set(a) | set(g)):
        sa, sg = sum_ads(a.get(k, [])), sum_ga4(g.get(k, []))
        conv, key = sa.get("conversions", 0), sg.get("key_event_conversions", 0)
        clicks, sess = int(sa.get("clicks", 0)), int(sg.get("sessions", 0))
        out.append({"date": k[0], "ads_conversions": rnd(conv), "ga4_key_events": rnd(key),
                    "ads_to_ga4_ratio": rnd(div(conv, key)), "ads_clicks": clicks,
                    "ga4_sessions": sess, "clicks_to_sessions_ratio": rnd(div(clicks, sess))})
    return out


def _ratio_check(history: list[dict], days: list[dict]) -> dict | None:
    """Compare each day's Ads to GA4 ratio with its normal spread and look for a sustained shift."""
    hist = [d["ads_to_ga4_ratio"] for d in history if d["ads_to_ga4_ratio"] is not None]
    if len(hist) < 7:
        return None
    mean, sd = statistics.mean(hist), statistics.stdev(hist)
    if not sd:
        return None
    scored = [(d, (d["ads_to_ga4_ratio"] - mean) / sd) for d in days
              if d["ads_to_ga4_ratio"] is not None]
    unusual = [{"date": d["date"], "ads_to_ga4_ratio": d["ads_to_ga4_ratio"], "z": rnd(z, 1)}
               for d, z in scored if abs(z) > Z_FLAG]
    run: list[tuple[dict, float]] = []
    for d, z in reversed(scored):
        if abs(z) > Z_SHIFT and (not run or (z > 0) == (run[-1][1] > 0)):
            run.append((d, z))
        else:
            break
    shift = None
    if len(run) >= SHIFT_MIN_DAYS:
        run.reverse()
        since = statistics.mean(d["ads_to_ga4_ratio"] for d, _ in run)
        shift = {"from_date": run[0][0]["date"], "days": len(run),
                 "mean_ratio_since": rnd(since), "normal_mean_ratio": rnd(mean),
                 "change_pct": rnd(pct_change(since, mean), 1)}
    return {"history_days": len(hist), "normal_mean_ratio": rnd(mean),
            "normal_std_dev": rnd(sd, 3), "unusual_days": unusual, "sustained_shift": shift}


def _measurement_vs_real(prev: dict, cur: dict) -> dict | None:
    """Split the change into a measurement part and a real part, using GA4 as the baseline."""
    if not (prev["conv"] and prev["key"] and cur["conv"] and cur["key"]):
        return None
    ratio_prev = prev["conv"] / prev["key"]
    expected = cur["key"] * ratio_prev
    cpa_prev, cpa_cur = prev["cost"] / prev["conv"], cur["cost"] / cur["conv"]
    cpa_expected = cur["cost"] / expected
    total = rnd(cpa_cur - cpa_prev)
    (measurement, real), _ = round_preserving_sum([cpa_cur - cpa_expected, cpa_expected - cpa_prev],
                                                  2, target=total)
    return {
        "assumption": "The Ads/GA4 conversion ratio would have stayed at its previous-period "
                      "level without a measurement change. GA4 key events are not affected by "
                      "Google Ads conversion settings.",
        "previous_ratio": rnd(ratio_prev, 3),
        "expected_ads_conversions": rnd(expected),
        "reported_ads_conversions": rnd(cur["conv"]),
        "cost_per_conversion": {"previous": rnd(cpa_prev), "current": rnd(cpa_cur),
                                "if_measurement_unchanged": rnd(cpa_expected), "total_change": total},
        "measurement_effect": measurement,
        "real_effect": real,
        "check": f"{measurement:.2f} (measurement) + {real:.2f} (real) = {total:.2f}",
    }


def crosscheck_ads_vs_ga4(ctx: ToolContext, ads_filters=None, **period_args) -> ToolOutput:
    """Google Ads conversions against GA4 key events from google cpc, day by day."""
    notes: list[str] = []
    cur, prev = get_period_pair(ctx, period_args, notes)
    ads = filter_rows(ctx, "ads_campaign_daily", ads_filters)
    try:
        ga = filter_rows(ctx, "ga4_source_medium", {"channel": ["google_ads"]})
    except ToolError:
        raise ToolError("GA4 has no google / cpc traffic for this client, so Ads cannot be "
                        "cross-checked against GA4.") from None
    if ads_filters:
        notes.append("Ads side is filtered but GA4 google / cpc covers every Google Ads "
                     "campaign, so levels are not like-for-like; compare trends only.")

    def period_totals(p: Period) -> dict:
        sa, sg = sum_ads(in_period(ads, p)), sum_ga4(in_period(ga, p))
        return {"conv": sa.get("conversions", 0), "key": sg.get("key_event_conversions", 0),
                "cost": sa.get("cost", 0), "clicks": sa.get("clicks", 0),
                "sessions": sg.get("sessions", 0)}

    def shown(p: Period, t: dict) -> dict:
        return {**p.to_dict(), "ads_conversions": rnd(t["conv"]), "ga4_key_events": rnd(t["key"]),
                "ads_to_ga4_ratio": rnd(div(t["conv"], t["key"])), "ads_clicks": int(t["clicks"]),
                "ga4_sessions": int(t["sessions"])}

    d_prev, d_cur = _daily_ads_vs_ga4(ads, ga, prev), _daily_ads_vs_ga4(ads, ga, cur)
    r_prev, r_cur = period_totals(prev), period_totals(cur)
    t_prev, t_cur = shown(prev, r_prev), shown(cur, r_cur)
    ads_pct = rnd(pct_change(r_cur["conv"], r_prev["conv"]), 1)
    ga_pct = rnd(pct_change(r_cur["key"], r_prev["key"]), 1)
    split = _measurement_vs_real(r_prev, r_cur)
    history = (_daily_ads_vs_ga4(ads, ga, Period(ctx.data_range.start, cur.start - timedelta(days=1)))
               if cur.start > ctx.data_range.start else [])
    ratio = _ratio_check(history, d_prev + d_cur)
    if split is not None and not (ratio and ratio["sustained_shift"]):
        split["noise_only"] = True
        split["note"] = ("No sustained Ads/GA4 ratio shift: this measurement effect is within "
                         "normal day-to-day variation. Do not report it as a measurement change.")

    names = [c["campaign_name"] for c in ctx.profile["campaigns"]]
    window = Period(prev.start, cur.end)
    tracking = [describe_event(e, ctx.tz, names) for e in ctx.store.rows("ads_change_history")]
    tracking = [e for e in tracking if e["category"] == "tracking" and window.contains(e["local_date"])]

    flags = []
    if ads_pct is not None and ga_pct is not None:
        gap = rnd(ads_pct - ga_pct, 1)
        if abs(gap) >= 5:
            flags.append(f"Ads conversions changed {ads_pct}% but GA4 google / cpc key events "
                         f"changed {ga_pct}% (gap {gap} percentage points).")
    if ratio and ratio["sustained_shift"]:
        sh = ratio["sustained_shift"]
        flags.append(f"The Ads/GA4 conversion ratio shifted from {sh['from_date']} and stayed "
                     f"shifted for {sh['days']} days: {sh['mean_ratio_since']} vs a normal "
                     f"{sh['normal_mean_ratio']} ({sh['change_pct']}%). This points to a "
                     f"measurement change in one of the two systems.")
    elif ratio and ratio["unusual_days"]:
        flags.append(f"{len(ratio['unusual_days'])} single day(s) with an unusual Ads/GA4 ratio "
                     f"(more than {Z_FLAG:g} standard deviations from normal), no sustained shift.")
    for e in tracking:
        flags.append(f"Tracking change {e['change_event_id']} on {e['local_date']} "
                     f"({e['change_type']}: {e['old_value']} -> {e['new_value']}).")

    result = {
        "filters_applied": {
            "ads": ads_filters or "all campaigns (GA4 cannot be split by campaign)",
            "ga4": "session source / medium classified google_ads (google / cpc) only; "
                   "organic, direct, email, other paid sources excluded"},
        "previous": t_prev, "current": t_cur,
        "change_pct": {"ads_conversions": ads_pct, "ga4_key_events": ga_pct},
        "ratio_check": ratio,
        "measurement_vs_real": split,
        "tracking_changes_in_window": tracking,
        "flags": flags,
        "daily": {"previous": d_prev, "current": d_cur},
        "caveat": "Ads and GA4 differ in attribution, counting and conversion definitions; "
                  "compare movements, not levels.",
    }
    if notes:
        result["notes"] = notes
    return ToolOutput(
        result=result,
        query=(f"Ads: FROM ads_campaign_daily WHERE date in periods"
               f"{' AND ' + str(ads_filters) if ads_filters else ''} GROUP BY date, "
               f"SUM(conversions), SUM(clicks). GA4: FROM ga4_source_medium WHERE channel = "
               f"google_ads GROUP BY date, SUM(key_event_conversions), SUM(sessions). ratio = "
               f"Ads/GA4 per day; normal = mean and standard deviation of the daily ratio on "
               f"every day before the current period; unusual = |z| > {Z_FLAG:g}; sustained "
               f"shift = {SHIFT_MIN_DAYS}+ days to the end beyond |z| > {Z_SHIFT:g}, same side."),
        sources={"ads_campaign_daily": [row_id(r) for r in in_period(ads, prev) + in_period(ads, cur)],
                 "ga4_source_medium": [row_id(r) for r in in_period(ga, prev) + in_period(ga, cur)],
                 "ads_change_history": [e["change_event_id"] for e in tracking]},
        params={"current": cur.to_dict(), "previous": prev.to_dict(),
                "ads_filters": ads_filters or {}})



# Suggested labels, proposed in code and the model can only keep or downgrade them.
MATERIAL_PCT = 10.0  # treated versus control difference that counts as material
IS_PP = 5.0  # budget lost impression share move that counts as material
GAP_PP = 5.0  # Ads versus GA4 gap that counts as a measurement change
PAGE_WORSE = 0.8  # new page converting at this share of the old page or less is clearly worse
MIN_CLEAN_DAYS = 2  # clean days needed after a confounded change
MIN_CONVERSIONS = 20  # fewer conversions than this is too noisy to call
VOLUME_PCT = 20.0  # conversion volume move needed against control


def _pct_of(block: dict, metric: str):
    return (block.get(metric) or {}).get("change_pct")


SELF_METRICS = ("cost_per_conversion", "cpc", "conversion_rate_pct", "conversions_per_day")


def _window_rates(rows: list[dict], p: Period) -> dict:
    sums = sum_ads(in_period(rows, p))
    m = ads_metrics(sums, raw=True)
    return {"cost_per_conversion": m["cost_per_conversion"], "cpc": m["cpc"],
            "conversion_rate_pct": m["conversion_rate_pct"],
            "conversions_per_day": (sums.get("conversions", 0) or 0) / p.days}


def _self_history(rows: list[dict], before: Period, after: Period, data_start) -> dict | None:
    """Use the campaign's own earlier periods as a baseline when there is no usable control group."""
    L = after.days
    windows, end = [], before.end
    while end - timedelta(days=L - 1) >= data_start:
        windows.append(Period(end - timedelta(days=L - 1), end))
        end -= timedelta(days=L)
    rates = [_window_rates(rows, w) for w in windows]
    changes = {m: [abs(pct_change(rates[i][m], rates[i + 1][m]))
                   for i in range(len(rates) - 1)
                   if rates[i][m] is not None and rates[i + 1][m] is not None
                   and pct_change(rates[i][m], rates[i + 1][m]) is not None]
               for m in SELF_METRICS}
    if min(len(v) for v in changes.values()) < 3:
        return None
    now = {m: pct_change(_window_rates(rows, after)[m], _window_rates(rows, before)[m])
           for m in SELF_METRICS}
    return {"windows": len(windows), "window_days": L,
            "largest_earlier_move_pct": {m: rnd(max(v), 1) for m, v in changes.items()},
            "this_change_pct": {m: rnd(v, 1) if v is not None else None for m, v in now.items()}}


def _suggest_label(ctx: ToolContext, ev: dict, result: dict, camp_rows: list[dict],
                   before: Period, after: Period) -> dict:
    from urllib.parse import urlparse
    cat = ev["category"]
    reasons: list[str] = []
    same_day = "Same-day" in (result.get("confounded") or "")
    clean = result.get("clean_comparison")
    if clean:
        t, c = clean["treated"], clean.get("control")
        basis = f"clean windows {clean['before']['start']}..{clean['after']['end']}"
        clean_days = clean["after"]["days"]
    else:
        t = result["treated"]["before_vs_after"]
        c = (result.get("control") or {}).get("before_vs_after")
        basis = f"{result['windows']['before']['start']}..{result['windows']['after']['end']}"
        clean_days = None

    def label(lbl: str, rule: str) -> dict:
        return {"label": lbl, "rule": rule, "basis": basis, "reasons": reasons}

    # Tracking changes are judged by comparing Ads with GA4, which the setting does not affect.
    if cat == "tracking":
        ga = [r for r in ctx.store.rows("ga4_source_medium")
              if classify(r["session_source"], r["session_medium"]) == "google_ads"]
        a_b, a_a = sum_ads(in_period(camp_rows, before)), sum_ads(in_period(camp_rows, after))
        g_b, g_a = sum_ga4(in_period(ga, before)), sum_ga4(in_period(ga, after))
        ads_pct = pct_change(a_a.get("conversions", 0), a_b.get("conversions", 0))
        ga_pct = pct_change(g_a.get("key_event_conversions", 0), g_b.get("key_event_conversions", 0))
        if ads_pct is None or ga_pct is None:
            reasons.append("No GA4 google / cpc data to compare with.")
            return label("cannot_be_determined", "tracking: no GA4 baseline")
        gap = ads_pct - ga_pct
        reasons.append(f"Ads conversions changed {rnd(ads_pct, 1)}% vs GA4 google / cpc key "
                       f"events {rnd(ga_pct, 1)}% (gap {rnd(gap, 1)} points).")
        if abs(gap) >= GAP_PP:
            return label("supported", f"tracking: Ads vs GA4 gap >= {GAP_PP:g} points "
                                      f"(supported as a MEASUREMENT change)")
        return label("ruled_out", f"tracking: Ads and GA4 moved together (gap < {GAP_PP:g} points)")

    # Landing page changes are judged by comparing the new and old page in GA4.
    if cat == "landing_page":
        old_p = urlparse(str(ev.get("old_value") or "")).path or str(ev.get("old_value") or "")
        new_p = urlparse(str(ev.get("new_value") or "")).path or str(ev.get("new_value") or "")
        lp = [r for r in ctx.store.rows("ga4_landing_page")
              if classify(r["session_source"], r["session_medium"]) == "google_ads"]
        old_b = sum_ga4([r for r in in_period(lp, before) if r["landing_page"] == old_p])
        new_a = sum_ga4([r for r in in_period(lp, after) if r["landing_page"] == new_p])
        old_rate = div(old_b.get("key_event_conversions", 0), old_b.get("sessions", 0))
        new_rate = div(new_a.get("key_event_conversions", 0), new_a.get("sessions", 0))
        if old_rate and new_rate is not None and new_a.get("sessions", 0) >= 100:
            reasons.append(f"GA4 google / cpc key-event rate: {old_p} {rnd(old_rate * 100)}% "
                           f"before vs {new_p} {rnd(new_rate * 100)}% after "
                           f"({int(new_a['sessions'])} sessions). GA4 is not split by campaign.")
            if new_rate <= PAGE_WORSE * old_rate or new_rate >= old_rate / PAGE_WORSE:
                return label("supported", "landing page: new page converts materially "
                                          "differently from the old one in GA4")
            if abs(new_rate / old_rate - 1) <= 0.1:
                return label("ruled_out", "landing page: new page converts like the old one")
            return label("cannot_be_determined", "landing page: difference too small to call")
        reasons.append("Not enough GA4 landing-page data for the old and new pages.")
        # otherwise use the Ads based rules

    if same_day:
        reasons.append(result["confounded"])
        return label("cannot_be_determined", "another change hit the same scope the same day")
    if result.get("confounded") and not clean:
        reasons.append(result["confounded"])
        return label("cannot_be_determined", "no clean days around the change")
    if clean_days is not None and clean_days < MIN_CLEAN_DAYS:
        reasons.append(f"Only {clean_days} clean day(s) after the change.")
        return label("cannot_be_determined", f"fewer than {MIN_CLEAN_DAYS} clean days")

    def rel(metric: str):
        tp = _pct_of(t, metric)
        if tp is None:
            return None
        cp = _pct_of(c, metric) if c else None
        return tp - cp if cp is not None else None

    # A control with too few conversions is noise, so fall back to the campaign's own history.
    control_conv = ((c or {}).get("conversions") or {}).get("previous") or 0
    thin = c is None or control_conv < MIN_CONVERSIONS
    history = None
    if thin:
        treated_rows = [r for r in camp_rows if ev["campaign"] is None
                        or r["campaign_name"] == ev["campaign"]]
        if clean:
            b_p = Period(parse_date(clean["before"]["start"]), parse_date(clean["before"]["end"]))
            a_p = Period(parse_date(clean["after"]["start"]), parse_date(clean["after"]["end"]))
        else:
            b_p, a_p = before, after
        history = _self_history(treated_rows, b_p, a_p, ctx.data_range.start)
        reasons.append(("No control group" if c is None else
                        f"The control group had only {control_conv} conversions before the "
                        f"change") + (": compared with the campaign's own history instead."
                                      if history else ", and there is not enough history to "
                                                      "use instead."))

    def beyond_history(metrics: tuple, threshold: float) -> tuple[bool, list[str]]:
        hits = []
        for m in metrics:
            now = history["this_change_pct"].get(m)
            top = history["largest_earlier_move_pct"].get(m)
            if now is not None and top is not None:
                reasons.append(f"Own history: {m} changed {now}% vs a largest earlier move of "
                               f"{top}% ({history['windows']} windows of {history['window_days']} "
                               f"days).")
                if abs(now) >= threshold and abs(now) > top:
                    hits.append(m)
        return bool(hits), hits

    if cat == "budget":
        lost = (t.get("search_budget_lost_is_pct") or {}).get("change")
        conv_rel = rel("conversions")
        if lost is not None:
            reasons.append(f"Budget-lost impression share moved {rnd(lost, 1)} points.")
        if conv_rel is not None:
            reasons.append(f"Conversions changed {rnd(conv_rel, 1)} points vs the control group.")
        elif _pct_of(t, "conversions") is not None:
            reasons.append(f"Conversions changed {_pct_of(t, 'conversions')}% (no control group).")
        material = (lost is not None and abs(lost) >= IS_PP) or \
                   (not thin and conv_rel is not None and abs(conv_rel) >= MATERIAL_PCT)
        if not material and thin and history:
            material, _ = beyond_history(("conversions_per_day",), MATERIAL_PCT)
        if material:
            return label("supported", f"budget: lost impression share >= {IS_PP:g} points or "
                                      f"conversions >= {MATERIAL_PCT:g} points vs control. A budget "
                                      f"change works through VOLUME, so the campaign's own cost "
                                      f"per conversion can stay flat.")
        return label("ruled_out", "budget: no material change in lost impression share or volume")

    conv_before = (t.get("conversions") or {}).get("previous") or 0
    if thin:
        if history is None:
            moves = [abs(_pct_of(t, m) or 0) for m in ("cost_per_conversion", "cpc", "conversions")]
            if max(moves) < MATERIAL_PCT:
                return label("ruled_out", f"no metric moved >= {MATERIAL_PCT:g}%")
            return label("cannot_be_determined", "metrics moved but there is no usable control")
        rate_hit, hits = beyond_history(("cost_per_conversion", "cpc", "conversion_rate_pct"),
                                        MATERIAL_PCT)
        vol_hit, vhits = beyond_history(("conversions_per_day",), VOLUME_PCT)
        if (rate_hit or vol_hit) and conv_before < MIN_CONVERSIONS:
            reasons.append(f"Only {conv_before} conversions before the change: too few to judge.")
            return label("cannot_be_determined", f"fewer than {MIN_CONVERSIONS} conversions")
        if rate_hit or vol_hit:
            return label("supported", f"{cat}: {', '.join(hits + vhits)} moved more than in any "
                                      f"earlier window of the campaign's own history (no usable "
                                      f"control group)")
        return label("ruled_out", f"{cat}: within the campaign's own normal variation "
                                  f"(no usable control group)")
    rels = {m: rel(m) for m in ("cost_per_conversion", "cpc", "conversion_rate_pct", "conversions")}
    reasons.append("Treated minus control change: " + ", ".join(
        f"{m} {rnd(v, 1)} points" for m, v in rels.items() if v is not None) + ".")
    rate_move = any(rels[m] is not None and abs(rels[m]) >= MATERIAL_PCT
                    for m in ("cost_per_conversion", "cpc", "conversion_rate_pct"))
    volume_move = rels["conversions"] is not None and abs(rels["conversions"]) >= VOLUME_PCT
    if (rate_move or volume_move) and conv_before < MIN_CONVERSIONS:
        reasons.append(f"Only {conv_before} conversions before the change: too few to judge.")
        return label("cannot_be_determined", f"fewer than {MIN_CONVERSIONS} conversions")
    if rate_move or volume_move:
        return label("supported", f"{cat}: cost per conversion, CPC or conversion rate moved "
                                  f">= {MATERIAL_PCT:g} points (or volume >= {VOLUME_PCT:g}) more "
                                  f"than the control group, after the change")
    return label("ruled_out", f"{cat}: moved like the control group")


# Measure one change event

IMPACT_METRICS = ["cost", "conversions", "cost_per_conversion", "cpc", "conversion_rate_pct",
                  "clicks", "search_impression_share_pct", "search_budget_lost_is_pct",
                  "search_rank_lost_is_pct"]


def change_impact(ctx: ToolContext, change_event_id: str, window_days: int = 7) -> ToolOutput:
    """Metrics before and after one change event, compared with a control group and other changes nearby."""
    window_days = int(window_days)
    if not 1 <= window_days <= 28:
        raise ToolError("window_days must be between 1 and 28.")
    events = {e["change_event_id"]: e for e in ctx.store.rows("ads_change_history")}
    if change_event_id not in events:
        raise ToolError(f"No change event {change_event_id!r} for this client.")
    names = [c["campaign_name"] for c in ctx.profile["campaigns"]]
    ev = describe_event(events[change_event_id], ctx.tz, names)
    data = ctx.data_range
    d0 = parse_date(ev["local_date"])
    day = Period(d0, d0, "change_day")
    n = min(window_days, (day.start - data.start).days, (data.end - day.start).days)
    if n < 1:
        raise ToolError("The change is on the first or last day of the data; there is no "
                        "before/after window.")
    before = Period(day.start - timedelta(days=n), day.start - timedelta(days=1), "before")
    after = Period(day.start + timedelta(days=1), day.start + timedelta(days=n), "after")

    span = Period(before.start, after.end)

    # Other changes in the same window confound the comparison.
    overlapping = []
    for e in events.values():
        if e["change_event_id"] == change_event_id:
            continue
        d = describe_event(e, ctx.tz, names)
        if span.contains(d["local_date"]):
            same = d["campaign"] is None or ev["campaign"] is None or d["campaign"] == ev["campaign"]
            overlapping.append({k: d[k] for k in ("change_event_id", "local_date", "weekday",
                                                   "category", "resource_name", "change_type",
                                                   "old_value", "new_value", "campaign")}
                               | {"affects_same_scope": same})
    overlapping.sort(key=lambda d: d["local_date"])
    changed_campaigns = {o["campaign"] for o in overlapping if o["campaign"]}

    # Control is other campaigns of the same type with no change of their own.
    camp_rows = ctx.store.rows("ads_campaign_daily")
    types = {c["campaign_name"]: c["campaign_type"] for c in ctx.profile["campaigns"]}
    notes: list[str] = []
    if n < window_days:
        notes.append(f"Window shortened to {n} days each side to stay inside the data.")
    if ev["campaign"]:
        scope = f"campaign {ev['campaign']!r} ({ev['campaign_match']} match)"
        treated = [r for r in camp_rows if r["campaign_name"] == ev["campaign"]]
        same_type = [c for c in names if c != ev["campaign"] and types[c] == types[ev["campaign"]]]
        control_names = [c for c in same_type if c not in changed_campaigns]
        if len(control_names) < len(same_type):
            notes.append(f"Left out of the control group because they had their own changes in "
                         f"this window: {sorted(set(same_type) - set(control_names))}.")
        control = [r for r in camp_rows if r["campaign_name"] in control_names]
    else:
        scope = "whole account (event not tied to one campaign)"
        treated, control_names, control = camp_rows, [], []

    def window_stats(rows: list[dict]) -> dict:
        b = ads_metrics(sum_ads(in_period(rows, before)), raw=True)
        a = ads_metrics(sum_ads(in_period(rows, after)), raw=True)
        on_day = ads_metrics(sum_ads(in_period(rows, day)))
        return {"change_day": {k: v for k, v in on_day.items() if k in IMPACT_METRICS},
                "before_vs_after": diff(a, b, IMPACT_METRICS)}

    result: dict = {"event": ev, "scope": scope,
                    "windows": {"before": before.to_dict(), "change_day": day.start.isoformat(),
                                "after": after.to_dict()},
                    "treated": window_stats(treated)}
    if control:
        result["control"] = {"campaigns": control_names, **window_stats(control)}
        t, c = result["treated"]["before_vs_after"], result["control"]["before_vs_after"]
        result["treated_minus_control_change_pct"] = {
            m: rnd(t[m]["change_pct"] - c[m]["change_pct"], 1)
            for m in ("cost_per_conversion", "cpc", "conversion_rate_pct", "conversions")
            if t.get(m, {}).get("change_pct") is not None and c.get(m, {}).get("change_pct") is not None}
    elif ev["campaign"]:
        notes.append("No clean control group (no other same-type campaign without its own change).")

    ga = [r for r in ctx.store.rows("ga4_source_medium")
          if classify(r["session_source"], r["session_medium"]) == "google_ads"]
    if ga:
        result["ga4_google_ads_traffic"] = diff(ga4_metrics(sum_ga4(in_period(ga, after)), raw=True),
                                                ga4_metrics(sum_ga4(in_period(ga, before)), raw=True),
                                                ["sessions", "key_events", "key_event_rate_pct"])

    result["other_changes_in_window"] = overlapping

    # Daily series so the day the metric moved is visible.
    by_day = group_rows(in_period(treated, span), ["date"])
    result["treated_daily"] = [
        {"date": k[0], **{m: v for m, v in ads_metrics(sum_ads(rows)).items()
                          if m in ("cost", "conversions", "cost_per_conversion", "cpc",
                                   "conversion_rate_pct")}}
        for k, rows in by_day.items()]

    # Clean windows run up to the nearest other change on the same campaign.
    same = [o for o in overlapping if o["affects_same_scope"]]
    if same:
        later = [parse_date(o["local_date"]) for o in same if o["local_date"] > ev["local_date"]]
        earlier = [parse_date(o["local_date"]) for o in same if o["local_date"] < ev["local_date"]]
        same_day = [o["change_event_id"] for o in same if o["local_date"] == ev["local_date"]]
        clean_after = Period(after.start, min(later) - timedelta(days=1) if later else after.end)
        clean_before = Period(max(earlier) + timedelta(days=1) if earlier else before.start, before.end)
        if same_day:
            result["confounded"] = (f"Same-day change(s) to the same scope: {same_day}. Their "
                                    f"effects cannot be separated from this event's.")
        elif clean_after.days >= 1 and clean_before.days >= 1:
            def clean(rows):
                return diff(ads_metrics(sum_ads(in_period(rows, clean_after)), raw=True),
                            ads_metrics(sum_ads(in_period(rows, clean_before)), raw=True), IMPACT_METRICS)
            result["clean_comparison"] = {
                "before": clean_before.to_dict(), "after": clean_after.to_dict(),
                "treated": clean(treated), **({"control": clean(control)} if control else {}),
                "note": "Only days with no other change to the same scope. Short windows are "
                        "noisier; say so if you rely on them."}
            result["confounded"] = (f"Other same-scope changes fall inside the full windows; "
                                    f"the clean windows ({clean_before.start}..{clean_before.end} "
                                    f"vs {clean_after.start}..{clean_after.end}) exclude them.")
        else:
            result["confounded"] = ("Other same-scope changes leave no clean days on one side; "
                                    "this event's effect cannot be isolated.")
    result["suggested_label"] = _suggest_label(ctx, ev, result, camp_rows, before, after)
    if notes:
        result["notes"] = notes

    used = in_period(treated + control, span)
    ga_used = in_period(ga, span)
    return ToolOutput(
        result=result,
        query=(f"Event {change_event_id} on {day.start} (account time zone). Treated = {scope}; "
               f"control = other {('same-type campaigns ' + str(control_names)) if control_names else 'none'}. "
               f"FROM ads_campaign_daily, before {before.start}..{before.end} vs after "
               f"{after.start}..{after.end} (change day excluded); same metric formulas as "
               f"ads_campaign_metrics. GA4 google / cpc over the same windows."),
        sources={"ads_campaign_daily": [row_id(r) for r in used],
                 "ga4_source_medium": [row_id(r) for r in ga_used],
                 "ads_change_history": [change_event_id] + [o["change_event_id"] for o in overlapping]},
        params={"change_event_id": change_event_id, "window_days": window_days,
                "before": before.to_dict(), "after": after.to_dict()})
