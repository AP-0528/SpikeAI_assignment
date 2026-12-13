# Search Campaigns Performance Summary: Cost Per Conversion Increase

> **DRAFT: needs reviewer approval before it is sent to the client.**

| | |
|---|---|
| Client | Acme Outdoor Co (`acme`) |
| Google Ads account | 123-456-7890 |
| GA4 property | properties/410001 |
| Last complete week in the data | 2026-11-30 to 2026-12-06 |
| Prepared | 2026-12-13 16:10 UTC by the investigation agent, session `web-lln1qc` |
| Automatic verification | ✅ 22 figures checked against tool results; all match |

## Summary for the client

- Blended cost per conversion across Search campaigns rose from 12.94 to 17.79 (an increase of 4.84 or 37.4%) between the week of 2026-11-23 to 2026-11-29 and the week of 2026-11-30 to 2026-12-06 [E1].
- Total Search conversions fell by 20.9% from 433.04 to 342.34, while spend increased from 5604.82 to 6088.99 [E1, E3].
- The primary driver was switching the Search - Generic bidding strategy to Maximize Clicks on 2026-12-01, which raised cost per conversion on that campaign from 36.23 to 54.44 and contributed 2.60 (53.7%) of the blended increase [E1, E2, E8].
- In addition, reducing the Search - Brand daily budget from 300 to 220 on 2026-12-02 restricted low-cost brand volume, reducing brand conversions from 331.43 to 258.47 and contributing 2.15 (44.4%) of the increase through traffic mix [E1, E2, E6, E8].
- Crosscheck with GA4 confirms this conversion decline is real rather than a tracking discrepancy, with GA4 google / cpc key events falling 18.7% from 408.8 to 332.33 [E3].
- To recover efficiency, we recommend reverting Search - Generic to its previous target bidding strategy and restoring the Search - Brand daily budget [E2].


---
**Sources (client data)**
- **E1** `decompose_cpa_change` {"by": ["campaign"], "filters": {"campaign_type": ["SEARCH"]}, "current": {"start": "2026-11-30", "end": "2026-12-06", "days": 7, "label": "current"}, "previous": {"start": "2026-11-23", "end": "2026-11-29", "days": 7, "label": "previous"}}
  - Query: FROM ads_campaign_daily WHERE (date BETWEEN 2026-11-30 AND 2026-12-06 OR date BETWEEN 2026-11-23 AND 2026-11-29) AND campaign_type IN ('SEARCH') GROUP BY campaign. cost_per_conversion = SUM(cost)/SUM(conversions); cpc = SUM(cost)/SUM(clicks); conversion_rate_pct = 100*SUM(conversions)/SUM(clicks); ctr_pct = 100*SUM(clicks)/SUM(impressions); roas = SUM(conversions_value)/SUM(cost); impression-share metrics weighted by eligible impressions (impressions / search_impression_share). Decomposition: blended CPA = SUM(cost)/SUM(conversions); each segment's spend and conversions are drivers; each driver's Shapley value = its effect on blended CPA averaged over all orders of switching drivers from previous to current period (exact sum). Computed from unrounded values; rounded to cents with largest-remainder so components add up to the displayed change.
  - Rows: ads_campaign_daily: 84 rows (first acme-adscamp-000337, last acme-adscamp-000446; not a contiguous range)
- **E3** `crosscheck_ads_vs_ga4` {"current": {"start": "2026-11-30", "end": "2026-12-06", "days": 7, "label": "current"}, "previous": {"start": "2026-11-23", "end": "2026-11-29", "days": 7, "label": "previous"}, "ads_filters": {"campaign_type": ["SEARCH"]}}
  - Query: Ads: FROM ads_campaign_daily WHERE date in periods AND {'campaign_type': ['SEARCH']} GROUP BY date, SUM(conversions), SUM(clicks). GA4: FROM ga4_source_medium WHERE channel = google_ads GROUP BY date, SUM(key_event_conversions), SUM(sessions). ratio = Ads/GA4 per day; normal = mean and standard deviation of the daily ratio on every day before the current period; unusual = |z| > 3; sustained shift = 3+ days to the end beyond |z| > 2, same side.
  - Rows: ads_campaign_daily: 84 rows (first acme-adscamp-000337, last acme-adscamp-000446; not a contiguous range); ga4_source_medium: 14 rows (first acme-ga4sm-000298, last acme-ga4sm-000389; not a contiguous range); ads_change_history: 0 rows
- **E2** `ads_change_history` {"period": {"start": "2026-11-23", "end": "2026-12-06", "days": 14, "label": "period"}, "categories": ["tracking", "budget", "bidding", "keywords", "landing_page", "ads", "status", "targeting", "other"], "campaign": null}
  - Query: FROM ads_change_history WHERE local date (account time zone America/New_York) BETWEEN 2026-11-23 AND 2026-12-06 AND category IN ['tracking', 'budget', 'bidding', 'keywords', 'landing_page', 'ads', 'status', 'targeting', 'other']. Category from resource_type/change_type keywords; campaign linked by exact or inferred name match.
  - Rows: ads_change_history: 4 rows (acme-chg-0009, acme-chg-0010, acme-chg-0011, acme-chg-0012)
- **E8** `attribute_change` {"decomposition_evidence_id": "E1", "causes": [{"label": "Bidding strategy switched to Maximize Clicks on Search - Generic", "evidence_ids": ["E5"], "change_event_id": "acme-chg-0010", "component_ids": ["c2", "c4"], "status": "supported"}, {"change_event_id": "acme-chg-0011", "status": "supported", "label": "Daily budget reduced from 300 to 220 on Search - Brand", "component_ids": ["c1", "c3"], "evidence_ids": ["E6"]}, {"status": "ruled_out", "evidence_ids": ["E4"], "label": "Ad copy update on Search - Brand", "change_event_id": "acme-chg-0009", "component_ids": []}, {"change_event_id": "acme-chg-0012", "component_ids": [], "evidence_ids": ["E7"], "label": "Added negative keyword 'free' on Search - Generic", "status": "ruled_out"}]}
  - Query: Sum of components from E1 per cause (in cents); labels checked against change_impact suggested_label; not assigned = total change - sum of causes, listed by component.
  - Rows: ads_campaign_daily: 84 rows (first acme-adscamp-000337, last acme-adscamp-000446; not a contiguous range)
- **E6** `change_impact` {"change_event_id": "acme-chg-0011", "window_days": 7, "before": {"start": "2026-11-28", "end": "2026-12-01", "days": 4, "label": "before"}, "after": {"start": "2026-12-03", "end": "2026-12-06", "days": 4, "label": "after"}}
  - Query: Event acme-chg-0011 on 2026-12-02 (account time zone). Treated = campaign 'Search - Brand' (exact match); control = other same-type campaigns ['Search - Competitor']. FROM ads_campaign_daily, before 2026-11-28..2026-12-01 vs after 2026-12-03..2026-12-06 (change day excluded); same metric formulas as ads_campaign_metrics. GA4 google / cpc over the same windows.
  - Rows: ads_campaign_daily: 36 rows (first acme-adscamp-000377, last acme-adscamp-000446; not a contiguous range); ga4_source_medium: 9 rows (first acme-ga4sm-000333, last acme-ga4sm-000389; not a contiguous range); ads_change_history: 3 rows (acme-chg-0010, acme-chg-0011, acme-chg-0012)

## Evidence behind each source

<details><summary>E1 · decompose_cpa_change</summary>

Query: FROM ads_campaign_daily WHERE (date BETWEEN 2026-11-30 AND 2026-12-06 OR date BETWEEN 2026-11-23 AND 2026-11-29) AND campaign_type IN ('SEARCH') GROUP BY campaign. cost_per_conversion = SUM(cost)/SUM(conversions); cpc = SUM(cost)/SUM(clicks); conversion_rate_pct = 100*SUM(conversions)/SUM(clicks); ctr_pct = 100*SUM(clicks)/SUM(impressions); roas = SUM(conversions_value)/SUM(cost); impression-share metrics weighted by eligible impressions (impressions / search_impression_share). Decomposition: blended CPA = SUM(cost)/SUM(conversions); each segment's spend and conversions are drivers; each driver's Shapley value = its effect on blended CPA averaged over all orders of switching drivers from previous to current period (exact sum). Computed from unrounded values; rounded to cents with largest-remainder so components add up to the displayed change.

Row / event IDs: ads_campaign_daily: acme-adscamp-000337, acme-adscamp-000338, acme-adscamp-000339, acme-adscamp-000340, acme-adscamp-000341, acme-adscamp-000342, acme-adscamp-000345, acme-adscamp-000346, acme-adscamp-000347, acme-adscamp-000348, acme-adscamp-000349, acme-adscamp-000350, acme-adscamp-000353, acme-adscamp-000354, acme-adscamp-000355, acme-adscamp-000356, acme-adscamp-000357, acme-adscamp-000358, acme-adscamp-000361, acme-adscamp-000362, acme-adscamp-000363, acme-adscamp-000364, acme-adscamp-000365, acme-adscamp-000366, acme-adscamp-000369, acme-adscamp-000370, acme-adscamp-000371, acme-adscamp-000372, acme-adscamp-000373, acme-adscamp-000374, acme-adscamp-000377, acme-adscamp-000378, acme-adscamp-000379, acme-adscamp-000380, acme-adscamp-000381, acme-adscamp-000382, acme-adscamp-000385, acme-adscamp-000386, acme-adscamp-000387, acme-adscamp-000388, acme-adscamp-000389, acme-adscamp-000390, acme-adscamp-000393, acme-adscamp-000394, acme-adscamp-000395, acme-adscamp-000396, acme-adscamp-000397, acme-adscamp-000398, acme-adscamp-000401, acme-adscamp-000402, acme-adscamp-000403, acme-adscamp-000404, acme-adscamp-000405, acme-adscamp-000406, acme-adscamp-000409, acme-adscamp-000410, acme-adscamp-000411, acme-adscamp-000412, acme-adscamp-000413, acme-adscamp-000414, acme-adscamp-000417, acme-adscamp-000418, acme-adscamp-000419, acme-adscamp-000420, acme-adscamp-000421, acme-adscamp-000422, acme-adscamp-000425, acme-adscamp-000426, acme-adscamp-000427, acme-adscamp-000428, acme-adscamp-000429, acme-adscamp-000430, acme-adscamp-000433, acme-adscamp-000434, acme-adscamp-000435, acme-adscamp-000436, acme-adscamp-000437, acme-adscamp-000438, acme-adscamp-000441, acme-adscamp-000442, acme-adscamp-000443, acme-adscamp-000444, acme-adscamp-000445, acme-adscamp-000446

```json
{
 "metric": "cost_per_conversion",
 "current": {
  "start": "2026-11-30",
  "end": "2026-12-06",
  "days": 7,
  "label": "current",
  "cost": 6088.99,
  "conversions": 342.34,
  "cost_per_conversion": 17.79
 },
 "previous": {
  "start": "2026-11-23",
  "end": "2026-11-29",
  "days": 7,
  "label": "previous",
  "cost": 5604.82,
  "conversions": 433.04,
  "cost_per_conversion": 12.94
 },
 "filters": {
  "campaign_type": [
   "SEARCH"
  ]
 },
 "by": [
  "campaign"
 ],
 "change": {
  "total_change": 4.84,
  "total_change_pct": 37.4
 },
 "history_check": {
  "earlier_comparisons": 6,
  "window_days": 7,
  "median_abs_change_pct": 3.6,
  "max_abs_change_pct": 6.8,
  "this_change_pct": 37.4,
  "larger_than_all_earlier": true
 },
 "how_to_read": "Each component is one driver's Shapley contribution to the change in blended cost per conversion. 'spend' = the segment's change in cost, 'conversions' = its change in conversions (losing cheap conversions raises the blend, e.g. after a budget cut). Components add up exactly to total_change; there is no unexplained residual.",
 "components": [
  {
   "id": "c1",
   "segment": "Search - Brand",
   "effect": "conversions",
   "value": 2.87,
   "share_of_change_pct": 59.3
  },
  {
   "id": "c2",
   "segment": "Search - Generic",
   "effect": "spend",
   "value": 1.91,
   "share_of_change_pct": 39.5
  },
  {
   "id": "c3",
   "segment": "Search - Brand",
   "effect": "spend",
   "value": -0.72,
   "share_of_change_pct": -14.9
  },
  {
   "id": "c4",
   "segment": "Search - Generic",
   "effect": "conversions",
   "value": 0.69,
   "share_of_change_pct": 14.3
  },
  {
   "id": "c5",
   "segment": "Search - Competitor",
   "effect": "spend",
   "value": 0.07,
   "share_of_change_pct": 1.4
  },
  {
   "id": "c6",
   "segment": "Search - Competitor",
   "effect": "conversions",
   "value": 0.02,
   "share_of_change_pct": 0.4
  }
 ],
 "segments": [
  {
   "segment": "Search - Generic",
   "contribution": 2.6,
   "previous": {
    "cost": 3333.62,
    "conversions": 92.02,
    "cost_per_conversion": 36.23,
    "cpc": 1.21,
    "conversion_rate_pct": 3.33,
    "conversion_share_pct": 21.2
   },
   "current": {
    "cost": 4065.83,
    "conversions": 74.68,
    "cost_per_conversion": 54.44,
    "cpc": 1.42,
    "conversion_rate_pct": 2.61,
    "conversion_share_pct": 21.8
   },
   "own_change_pct": {
    "cost": 22.0,
    "conversions": -18.8,
    "cost_per_conversion": 50.3,
    "cpc": 18.0,
    "conversion_rate_pct": -21.5
   }
  },
  {
   "segment": "Search - Brand",
   "contribution": 2.15,
   "previous": {
    "cost": 1595.25,
    "conversions": 331.43,
    "cost_per_conversion": 4.81,
    "cpc": 0.5,
    "conversion_rate_pct": 10.29,
    "conversion_share_pct": 76.5
   },
   "current": {
    "cost": 1319.64,
    "conversions": 258.47,
    "cost_per_conversion": 5.11,
    "cpc": 0.49,
    "conversion_rate_pct": 9.66,
    "conversion_share_pct": 75.5
   },
   "own_change_pct": {
    "cost": -17.3,
    "conversions": -22.0,
    "cost_per_conversion": 6.1,
    "cpc": -0.5,
    "conversion_rate_pct": -6.2
   }
  },
  {
   "segment": "Search - Competitor",
   "contribution": 0.09,
   "previous": {
    "cost": 675.95,
    "conversions": 9.59,
    "cost_per_conversion": 70.48,
    "cpc": 1.48,
    "conversion_rate_pct": 2.1,
    "conversion_share_pct": 2.2
   },
   "current": {
    "cost": 703.52,
    "conversions": 9.19,
    "cost_per_conversion": 76.55,
    "cpc": 1.56,
    "conversion_rate_pct": 2.04,
    "conversion_share_pct": 2.7
   },
   "own_change_pct": {
    "cost": 4.1,
    "conversions": -4.2,
    "cost_per_conversion": 8.6,
    "cpc": 5.7,
    "conversion_rate_pct": -2.7
   }
  }
 ],
 "overall_split": {
  "cpc_effect": 2.38,
  "conversion_rate_effect": 2.46,
  "cpc": {
   "previous": 0.87,
   "current": 1.02,
   "change": 0.15,
   "change_pct": 16.9
  },
  "conversion_rate_pct": {
   "previous": 6.72,
   "current": 5.72,
   "change": -1.0,
   "change_pct": -14.9
  }
 },
 "check": {
  "sum_of_components": 4.84,
  "total_change": 4.84
 }
}
```
</details>
<details><summary>E3 · crosscheck_ads_vs_ga4</summary>

Query: Ads: FROM ads_campaign_daily WHERE date in periods AND {'campaign_type': ['SEARCH']} GROUP BY date, SUM(conversions), SUM(clicks). GA4: FROM ga4_source_medium WHERE channel = google_ads GROUP BY date, SUM(key_event_conversions), SUM(sessions). ratio = Ads/GA4 per day; normal = mean and standard deviation of the daily ratio on every day before the current period; unusual = |z| > 3; sustained shift = 3+ days to the end beyond |z| > 2, same side.

Row / event IDs: ads_campaign_daily: acme-adscamp-000337, acme-adscamp-000338, acme-adscamp-000339, acme-adscamp-000340, acme-adscamp-000341, acme-adscamp-000342, acme-adscamp-000345, acme-adscamp-000346, acme-adscamp-000347, acme-adscamp-000348, acme-adscamp-000349, acme-adscamp-000350, acme-adscamp-000353, acme-adscamp-000354, acme-adscamp-000355, acme-adscamp-000356, acme-adscamp-000357, acme-adscamp-000358, acme-adscamp-000361, acme-adscamp-000362, acme-adscamp-000363, acme-adscamp-000364, acme-adscamp-000365, acme-adscamp-000366, acme-adscamp-000369, acme-adscamp-000370, acme-adscamp-000371, acme-adscamp-000372, acme-adscamp-000373, acme-adscamp-000374, acme-adscamp-000377, acme-adscamp-000378, acme-adscamp-000379, acme-adscamp-000380, acme-adscamp-000381, acme-adscamp-000382, acme-adscamp-000385, acme-adscamp-000386, acme-adscamp-000387, acme-adscamp-000388, acme-adscamp-000389, acme-adscamp-000390, acme-adscamp-000393, acme-adscamp-000394, acme-adscamp-000395, acme-adscamp-000396, acme-adscamp-000397, acme-adscamp-000398, acme-adscamp-000401, acme-adscamp-000402, acme-adscamp-000403, acme-adscamp-000404, acme-adscamp-000405, acme-adscamp-000406, acme-adscamp-000409, acme-adscamp-000410, acme-adscamp-000411, acme-adscamp-000412, acme-adscamp-000413, acme-adscamp-000414, acme-adscamp-000417, acme-adscamp-000418, acme-adscamp-000419, acme-adscamp-000420, acme-adscamp-000421, acme-adscamp-000422, acme-adscamp-000425, acme-adscamp-000426, acme-adscamp-000427, acme-adscamp-000428, acme-adscamp-000429, acme-adscamp-000430, acme-adscamp-000433, acme-adscamp-000434, acme-adscamp-000435, acme-adscamp-000436, acme-adscamp-000437, acme-adscamp-000438, acme-adscamp-000441, acme-adscamp-000442, acme-adscamp-000443, acme-adscamp-000444, acme-adscamp-000445, acme-adscamp-000446; ga4_source_medium: acme-ga4sm-000298, acme-ga4sm-000305, acme-ga4sm-000312, acme-ga4sm-000319, acme-ga4sm-000326, acme-ga4sm-000333, acme-ga4sm-000340, acme-ga4sm-000347, acme-ga4sm-000354, acme-ga4sm-000361, acme-ga4sm-000368, acme-ga4sm-000375, acme-ga4sm-000382, acme-ga4sm-000389

```json
{
 "filters_applied": {
  "ads": {
   "campaign_type": [
    "SEARCH"
   ]
  },
  "ga4": "session source / medium classified google_ads (google / cpc) only; organic, direct, email, other paid sources excluded"
 },
 "previous": {
  "start": "2026-11-23",
  "end": "2026-11-29",
  "days": 7,
  "label": "previous",
  "ads_conversions": 433.04,
  "ga4_key_events": 408.8,
  "ads_to_ga4_ratio": 1.06,
  "ads_clicks": 6442,
  "ga4_sessions": 7389
 },
 "current": {
  "start": "2026-11-30",
  "end": "2026-12-06",
  "days": 7,
  "label": "current",
  "ads_conversions": 342.34,
  "ga4_key_events": 332.33,
  "ads_to_ga4_ratio": 1.03,
  "ads_clicks": 5985,
  "ga4_sessions": 7156
 },
 "change_pct": {
  "ads_conversions": -20.9,
  "ga4_key_events": -18.7
 },
 "ratio_check": {
  "history_days": 49,
  "normal_mean_ratio": 1.06,
  "normal_std_dev": 0.055,
  "unusual_days": [],
  "sustained_shift": null
 },
 "measurement_vs_real": {
  "assumption": "The Ads/GA4 conversion ratio would have stayed at its previous-period level without a measurement change. GA4 key events are not affected by Google Ads conversion settings.",
  "previous_ratio": 1.059,
  "expected_ads_conversions": 352.04,
  "reported_ads_conversions": 342.34,
  "cost_per_conversion": {
   "previous": 12.94,
   "current": 17.79,
   "if_measurement_unchanged": 17.3,
   "total_change": 4.84
  },
  "measurement_effect": 0.49,
  "real_effect": 4.35,
  "check": "0.49 (measurement) + 4.35 (real) = 4.84",
  "noise_only": true,
  "note": "No sustained Ads/GA4 ratio shift: this measurement effect is within normal day-to-day variation. Do not report it as a measurement change."
 },
 "tracking_changes_in_window": [],
 "flags": [],
 "daily": {
  "previous": [
   {
    "date": "2026-11-23",
    "ads_conversions": 61.16,
    "ga4_key_events": 55.34,
    "ads_to_ga4_ratio": 1.11,
    "ads_clicks": 933,
    "ga4_sessions": 1045,
    "clicks_to_sessions_ratio": 0.89
   },
   {
    "date": "2026-11-24",
    "ads_conversions": 63.52,
    "ga4_key_events": 57.05,
    "ads_to_ga4_ratio": 1.11,
    "ads_clicks": 987,
    "ga4_sessions": 1106,
    "clicks_to_sessions_ratio": 0.89
   },
   {
    "date": "2026-11-25",
    "ads_conversions": 65.46,
    "ga4_key_events": 61.32,
    "ads_to_ga4_ratio": 1.07,
    "ads_clicks": 976,
    "ga4_sessions": 1129,
    "clicks_to_sessions_ratio": 0.86
   },
   {
    "date": "2026-11-26",
    "ads_conversions": 58.0,
    "ga4_key_events": 53.53,
    "ads_to_ga4_ratio": 1.08,
    "ads_clicks": 899,
    "ga4_sessions": 1031,
    "clicks_to_sessions_ratio": 0.87
   },
   {
    "date": "2026-11-27",
    "ads_conversions": 70.24,
    "ga4_key_events": 70.63,
    "ads_to_ga4_ratio": 0.99,
    "ads_clicks": 1008,
    "ga4_sessions": 1191,
    "clicks_to_sessions_ratio": 0.85
   },
   {
    "date": "2026-11-28",
    "ads_conversions": 56.25,
    "ga4_key_events": 53.16,
    "ads_to_ga4_ratio": 1.06,
    "ads_clicks": 837,
    "ga4_sessions": 986,
    "clicks_to_sessions_ratio": 0.85
   },
   {
    "date": "2026-11-29",
    "ads_conversions": 58.41,
    "ga4_key_events": 57.77,
    "ads_to_ga4_ratio": 1.01,
    "ads_clicks": 802,
    "ga4_sessions": 901,
    "clicks_to_sessions_ratio": 0.89
   }
  ],
  "current": [
   {
    "date": "2026-11-30",
    "ads_conversions": 56.7,
    "ga4_key_events": 58.11,
    "ads_to_ga4_ratio": 0.98,
    "ads_clicks": 927,
    "ga4_sessions": 1123,
    "clicks_to_sessions_ratio": 0.83
   },
   {
    "date": "2026-12-01",
    "ads_conversions": 69.29,
    "ga4_key_events": 66.2,
    "ads_to_ga4_ratio": 1.05,
    "ads_clicks": 1008,
    "ga4_sessions": 1186,
    "clicks_to_sessions_ratio": 0.85
   },
   {
    "date": "2026-12-02",
    "ads_conversions": 45.68,
    "ga4_key_events": 43.7,
    "ads_to_ga4_ratio": 1.05,
    "ads_clicks": 895,
    "ga4_sessions": 1086,
    "clicks_to_sessions_ratio": 0.82
   },
   {
    "date": "2026-12-03",
    "ads_conversions": 51.35,
    "ga4_key_events": 47.84,
    "ads_to_ga4_ratio": 1.07,
    "ads_clicks": 877,
    "ga4_sessions": 1076,
    "clicks_to_sessions_ratio": 0.82
   },
   {
    "date": "2026-12-04",
    "ads_conversions": 41.92,
    "ga4_key_events": 42.36,
    "ads_to_ga4_ratio": 0.99,
    "ads_clicks": 852,
    "ga4_sessions": 991,
    "clicks_to_sessions_ratio": 0.86
   },
   {
    "date": "2026-12-05",
    "ads_conversions": 40.09,
    "ga4_key_events": 37.48,
    "ads_to_ga4_ratio": 1.07,
    "ads_clicks": 712,
    "ga4_sessions": 860,
    "clicks_to_sessions_ratio": 0.83
   },
   {
    "date": "2026-12-06",
    "ads_conversions": 37.31,
    "ga4_key_events": 36.64,
    "ads_to_ga4_ratio": 1.02,
    "ads_clicks": 714,
    "ga4_sessions": 834,
    "clicks_to_sessions_ratio": 0.86
   }
  ]
 },
 "caveat": "Ads and GA4 differ in attribution, counting and conversion definitions; compare movements, not levels.",
 "notes": [
  "Ads side is filtered but GA4 google / cpc covers every Google Ads campaign, so levels are not like-for-like; compare trends only."
 ]
}
```
</details>
<details><summary>E2 · ads_change_history</summary>

Query: FROM ads_change_history WHERE local date (account time zone America/New_York) BETWEEN 2026-11-23 AND 2026-12-06 AND category IN ['tracking', 'budget', 'bidding', 'keywords', 'landing_page', 'ads', 'status', 'targeting', 'other']. Category from resource_type/change_type keywords; campaign linked by exact or inferred name match.

Row / event IDs: ads_change_history: acme-chg-0009, acme-chg-0010, acme-chg-0011, acme-chg-0012

```json
{
 "period": {
  "start": "2026-11-23",
  "end": "2026-12-06",
  "days": 14,
  "label": "period"
 },
 "timezone": "America/New_York",
 "count": 4,
 "events": [
  {
   "change_event_id": "acme-chg-0009",
   "timestamp_utc": "2026-11-25T11:02:00Z",
   "local_date": "2026-11-25",
   "local_time": "06:02",
   "weekday": "Wednesday",
   "resource_type": "AD",
   "resource_name": "Brand RSA #3",
   "change_type": "AD_COPY",
   "old_value": "Headline 2: 'Gear for the Trail'",
   "new_value": "Headline 2: 'Black Friday Gear Deals'",
   "user": "joe@acme-agency.example",
   "category": "ads",
   "campaign": "Search - Brand",
   "campaign_match": "inferred",
   "may_affect": "CTR and conversion rate"
  },
  {
   "change_event_id": "acme-chg-0010",
   "timestamp_utc": "2026-12-01T14:05:00Z",
   "local_date": "2026-12-01",
   "local_time": "09:05",
   "weekday": "Tuesday",
   "resource_type": "CAMPAIGN",
   "resource_name": "Search - Generic",
   "change_type": "BIDDING_STRATEGY",
   "old_value": "TARGET_CPA (target 30.00)",
   "new_value": "MAXIMIZE_CLICKS",
   "user": "joe@acme-agency.example",
   "category": "bidding",
   "campaign": "Search - Generic",
   "campaign_match": "exact",
   "may_affect": "CPC, impression share, conversion rate, cost per conversion"
  },
  {
   "change_event_id": "acme-chg-0011",
   "timestamp_utc": "2026-12-02T09:30:00Z",
   "local_date": "2026-12-02",
   "local_time": "04:30",
   "weekday": "Wednesday",
   "resource_type": "CAMPAIGN_BUDGET",
   "resource_name": "Search - Brand",
   "change_type": "DAILY_BUDGET",
   "old_value": "300.00",
   "new_value": "220.00",
   "user": "mara@acme-agency.example",
   "category": "budget",
   "campaign": "Search - Brand",
   "campaign_match": "exact",
   "may_affect": "spend, impressions, budget-lost impression share"
  },
  {
   "change_event_id": "acme-chg-0012",
   "timestamp_utc": "2026-12-04T10:15:00Z",
   "local_date": "2026-12-04",
   "local_time": "05:15",
   "weekday": "Friday",
   "resource_type": "NEGATIVE_KEYWORD",
   "resource_name": "Search - Generic",
   "change_type": "KEYWORD_ADDED",
   "old_value": "",
   "new_value": "free (BROAD, negative)",
   "user": "joe@acme-agency.example",
   "category": "keywords",
   "campaign": "Search - Generic",
   "campaign_match": "exact",
   "may_affect": "traffic volume and mix, CTR, conversion rate"
  }
 ],
 "note": "Timestamps are UTC in the source; local_date/weekday are in the account time zone, matching the daily metrics."
}
```
</details>
<details><summary>E8 · attribute_change</summary>

Query: Sum of components from E1 per cause (in cents); labels checked against change_impact suggested_label; not assigned = total change - sum of causes, listed by component.

Row / event IDs: ads_campaign_daily: acme-adscamp-000337, acme-adscamp-000338, acme-adscamp-000339, acme-adscamp-000340, acme-adscamp-000341, acme-adscamp-000342, acme-adscamp-000345, acme-adscamp-000346, acme-adscamp-000347, acme-adscamp-000348, acme-adscamp-000349, acme-adscamp-000350, acme-adscamp-000353, acme-adscamp-000354, acme-adscamp-000355, acme-adscamp-000356, acme-adscamp-000357, acme-adscamp-000358, acme-adscamp-000361, acme-adscamp-000362, acme-adscamp-000363, acme-adscamp-000364, acme-adscamp-000365, acme-adscamp-000366, acme-adscamp-000369, acme-adscamp-000370, acme-adscamp-000371, acme-adscamp-000372, acme-adscamp-000373, acme-adscamp-000374, acme-adscamp-000377, acme-adscamp-000378, acme-adscamp-000379, acme-adscamp-000380, acme-adscamp-000381, acme-adscamp-000382, acme-adscamp-000385, acme-adscamp-000386, acme-adscamp-000387, acme-adscamp-000388, acme-adscamp-000389, acme-adscamp-000390, acme-adscamp-000393, acme-adscamp-000394, acme-adscamp-000395, acme-adscamp-000396, acme-adscamp-000397, acme-adscamp-000398, acme-adscamp-000401, acme-adscamp-000402, acme-adscamp-000403, acme-adscamp-000404, acme-adscamp-000405, acme-adscamp-000406, acme-adscamp-000409, acme-adscamp-000410, acme-adscamp-000411, acme-adscamp-000412, acme-adscamp-000413, acme-adscamp-000414, acme-adscamp-000417, acme-adscamp-000418, acme-adscamp-000419, acme-adscamp-000420, acme-adscamp-000421, acme-adscamp-000422, acme-adscamp-000425, acme-adscamp-000426, acme-adscamp-000427, acme-adscamp-000428, acme-adscamp-000429, acme-adscamp-000430, acme-adscamp-000433, acme-adscamp-000434, acme-adscamp-000435, acme-adscamp-000436, acme-adscamp-000437, acme-adscamp-000438, acme-adscamp-000441, acme-adscamp-000442, acme-adscamp-000443, acme-adscamp-000444, acme-adscamp-000445, acme-adscamp-000446

```json
{
 "decomposition": "E1",
 "total_change": 4.84,
 "total_change_pct": 37.4,
 "causes": [
  {
   "label": "Bidding strategy switched to Maximize Clicks on Search - Generic",
   "status": "supported",
   "change_event_id": "acme-chg-0010",
   "suggested_label": "supported",
   "impact_evidence_id": "E5",
   "account_wide": false,
   "component_ids": [
    "c2",
    "c4"
   ],
   "evidence_ids": [
    "E5"
   ],
   "note": "",
   "contribution": 2.6,
   "share_of_change_pct": 53.7
  },
  {
   "label": "Daily budget reduced from 300 to 220 on Search - Brand",
   "status": "supported",
   "change_event_id": "acme-chg-0011",
   "suggested_label": "supported",
   "impact_evidence_id": "E6",
   "account_wide": false,
   "component_ids": [
    "c1",
    "c3"
   ],
   "evidence_ids": [
    "E6"
   ],
   "note": "",
   "contribution": 2.15,
   "share_of_change_pct": 44.4
  },
  {
   "label": "Ad copy update on Search - Brand",
   "status": "ruled_out",
   "change_event_id": "acme-chg-0009",
   "suggested_label": "ruled_out",
   "impact_evidence_id": "E4",
   "account_wide": false,
   "component_ids": [],
   "evidence_ids": [
    "E4"
   ],
   "note": "",
   "contribution": 0.0,
   "share_of_change_pct": 0.0
  },
  {
   "label": "Added negative keyword 'free' on Search - Generic",
   "status": "ruled_out",
   "change_event_id": "acme-chg-0012",
   "suggested_label": "ruled_out",
   "impact_evidence_id": "E7",
   "account_wide": false,
   "component_ids": [],
   "evidence_ids": [
    "E7"
   ],
   "note": "",
   "contribution": 0.0,
   "share_of_change_pct": 0.0
  }
 ],
 "not_assigned": {
  "contribution": 0.09,
  "share_of_change_pct": 1.9,
  "components": [
   {
    "id": "c5",
    "segment": "Search - Competitor",
    "effect": "spend",
    "value": 0.07
   },
   {
    "id": "c6",
    "segment": "Search - Competitor",
    "effect": "conversions",
    "value": 0.02
   }
  ]
 },
 "residual": 0.0,
 "residual_note": "The decomposition is exact, so nothing is unexplained. Components not assigned to a cause are listed by name; never call them 'unexplained'.",
 "table_markdown": "| Cause | Status | Contribution | Evidence |\n|---|---|---|---|\n| Bidding strategy switched to Maximize Clicks on Search - Generic | Supported | 2.60 (53.7%) | E5, E1 |\n| Daily budget reduced from 300 to 220 on Search - Brand | Supported | 2.15 (44.4%) | E6, E1 |\n| Ad copy update on Search - Brand | Ruled out | 0.00 (0.0%) | E4, E1 |\n| Added negative keyword 'free' on Search - Generic | Ruled out | 0.00 (0.0%) | E7, E1 |\n| Not assigned to a cause: Search - Competitor spend 0.07; Search - Competitor conversions 0.02 | \u2013 | 0.09 (1.9%) | E1 |",
 "consistency_downgrades": [],
 "check": "2.60 + 2.15 + 0.00 + 0.00 + 0.09 (not assigned) = 4.84"
}
```
</details>
<details><summary>E6 · change_impact</summary>

Query: Event acme-chg-0011 on 2026-12-02 (account time zone). Treated = campaign 'Search - Brand' (exact match); control = other same-type campaigns ['Search - Competitor']. FROM ads_campaign_daily, before 2026-11-28..2026-12-01 vs after 2026-12-03..2026-12-06 (change day excluded); same metric formulas as ads_campaign_metrics. GA4 google / cpc over the same windows.

Row / event IDs: ads_campaign_daily: acme-adscamp-000377, acme-adscamp-000378, acme-adscamp-000381, acme-adscamp-000382, acme-adscamp-000385, acme-adscamp-000386, acme-adscamp-000389, acme-adscamp-000390, acme-adscamp-000393, acme-adscamp-000394, acme-adscamp-000397, acme-adscamp-000398, acme-adscamp-000401, acme-adscamp-000402, acme-adscamp-000405, acme-adscamp-000406, acme-adscamp-000409, acme-adscamp-000410, acme-adscamp-000413, acme-adscamp-000414, acme-adscamp-000417, acme-adscamp-000418, acme-adscamp-000421, acme-adscamp-000422, acme-adscamp-000425, acme-adscamp-000426, acme-adscamp-000429, acme-adscamp-000430, acme-adscamp-000433, acme-adscamp-000434, acme-adscamp-000437, acme-adscamp-000438, acme-adscamp-000441, acme-adscamp-000442, acme-adscamp-000445, acme-adscamp-000446; ga4_source_medium: acme-ga4sm-000333, acme-ga4sm-000340, acme-ga4sm-000347, acme-ga4sm-000354, acme-ga4sm-000361, acme-ga4sm-000368, acme-ga4sm-000375, acme-ga4sm-000382, acme-ga4sm-000389; ads_change_history: acme-chg-0010, acme-chg-0011, acme-chg-0012

```json
{
 "event": {
  "change_event_id": "acme-chg-0011",
  "timestamp_utc": "2026-12-02T09:30:00Z",
  "local_date": "2026-12-02",
  "local_time": "04:30",
  "weekday": "Wednesday",
  "resource_type": "CAMPAIGN_BUDGET",
  "resource_name": "Search - Brand",
  "change_type": "DAILY_BUDGET",
  "old_value": "300.00",
  "new_value": "220.00",
  "user": "mara@acme-agency.example",
  "category": "budget",
  "campaign": "Search - Brand",
  "campaign_match": "exact",
  "may_affect": "spend, impressions, budget-lost impression share"
 },
 "scope": "campaign 'Search - Brand' (exact match)",
 "windows": {
  "before": {
   "start": "2026-11-28",
   "end": "2026-12-01",
   "days": 4,
   "label": "before"
  },
  "change_day": "2026-12-02",
  "after": {
   "start": "2026-12-03",
   "end": "2026-12-06",
   "days": 4,
   "label": "after"
  }
 },
 "treated": {
  "change_day": {
   "clicks": 389,
   "cost": 195.3,
   "conversions": 33.51,
   "cost_per_conversion": 5.83,
   "cpc": 0.5,
   "conversion_rate_pct": 8.61,
   "search_impression_share_pct": 72.3,
   "search_budget_lost_is_pct": 20.6,
   "search_rank_lost_is_pct": 7.1
  },
  "before_vs_after": {
   "cost": {
    "previous": 879.35,
    "current": 650.36,
    "change": -228.99,
    "change_pct": -26.0
   },
   "conversions": {
    "previous": 185.78,
    "current": 127.3,
    "change": -58.48,
    "change_pct": -31.5
   },
   "cost_per_conversion": {
    "previous": 4.73,
    "current": 5.11,
    "change": 0.38,
    "change_pct": 7.9
   },
   "cpc": {
    "previous": 0.49,
    "current": 0.49,
    "change": 0.0,
    "change_pct": 0.9
   },
   "conversion_rate_pct": {
    "previous": 10.34,
    "current": 9.67,
    "change": -0.67,
    "change_pct": -6.5
   },
   "clicks": {
    "previous": 1797,
    "current": 1317,
    "change": -480.0,
    "change_pct": -26.7
   },
   "search_impression_share_pct": {
    "previous": 90.1,
    "current": 68.0,
    "change": -22.03,
    "change_pct": -24.5
   },
   "search_budget_lost_is_pct": {
    "previous": 3.0,
    "current": 25.1,
    "change": 22.1,
    "change_pct": 747.7
   },
   "search_rank_lost_is_pct": {
    "previous": 7.0,
    "current": 6.9,
    "change": -0.07,
    "change_pct": -0.9
   }
  }
 },
 "control": {
  "campaigns": [
   "Search - Competitor"
  ],
  "change_day": {
   "clicks": 72,
   "cost": 106.93,
   "conversions": 1.35,
   "cost_per_conversion": 79.21,
   "cpc": 1.49,
   "conversion_rate_pct": 1.88,
   "search_impression_share_pct": 34.0,
   "search_budget_lost_is_pct": 14.7,
   "search_rank_lost_is_pct": 51.3
  },
  "before_vs_after": {
   "cost": {
    "previous": 363.15,
    "current": 397.18,
    "change": 34.03,
    "change_pct": 9.4
   },
   "conversions": {
    "previous": 5.18,
    "current": 5.07,
    "change": -0.11,
    "change_pct": -2.1
   },
   "cost_per_conversion": {
    "previous": 70.11,
    "current": 78.34,
    "change": 8.23,
    "change_pct": 11.7
   },
   "cpc": {
    "previous": 1.49,
    "current": 1.61,
    "change": 0.12,
    "change_pct": 8.0
   },
   "conversion_rate_pct": {
    "previous": 2.12,
    "current": 2.05,
    "change": -0.07,
    "change_pct": -3.3
   },
   "clicks": {
    "previous": 244,
    "current": 247,
    "change": 3.0,
    "change_pct": 1.2
   },
   "search_impression_share_pct": {
    "previous": 37.2,
    "current": 33.9,
    "change": -3.22,
    "change_pct": -8.7
   },
   "search_budget_lost_is_pct": {
    "previous": 14.5,
    "current": 14.9,
    "change": 0.36,
    "change_pct": 2.5
   },
   "search_rank_lost_is_pct": {
    "previous": 48.3,
    "current": 51.2,
    "change": 2.86,
    "change_pct": 5.9
   }
  }
 },
 "treated_minus_control_change_pct": {
  "cost_per_conversion": -3.8,
  "cpc": -7.1,
  "conversion_rate_pct": -3.2,
  "conversions": -29.4
 },
 "ga4_google_ads_traffic": {
  "sessions": {
   "previous": 4196,
   "current": 3761,
   "change": -435.0,
   "change_pct": -10.4
  },
  "key_events": {
   "previous": 235.24,
   "current": 164.32,
   "change": -70.92,
   "change_pct": -30.1
  },
  "key_event_rate_pct": {
   "previous": 5.61,
   "current": 4.37,
   "change": -1.24,
   "change_pct": -22.1
  }
 },
 "other_changes_in_window": [
  {
   "change_event_id": "acme-chg-0010",
   "local_date": "2026-12-01",
   "weekday": "Tuesday",
   "category": "bidding",
   "resource_name": "Search - Generic",
   "change_type": "BIDDING_STRATEGY",
   "old_value": "TARGET_CPA (target 30.00)",
   "new_value": "MAXIMIZE_CLICKS",
   "campaign": "Search - Generic",
   "affects_same_scope": false
  },
  {
   "change_event_id": "acme-chg-0012",
   "local_date": "2026-12-04",
   "weekday": "Friday",
   "category": "keywords",
   "resource_name": "Search - Generic",
   "change_type": "KEYWORD_ADDED",
   "old_value": "",
   "new_value": "free (BROAD, negative)",
   "campaign": "Search - Generic",
   "affects_same_scope": false
  }
 ],
 "treated_daily": [
  {
   "date": "2026-11-28",
   "cost": 209.99,
   "conversions": 42.63,
   "cost_per_conversion": 4.93,
   "cpc": 0.5,
   "conversion_rate_pct": 10.05
  },
  {
   "date": "2026-11-29",
   "cost": 195.38,
   "conversions": 45.49,
   "cost_per_conversion": 4.3,
   "cpc": 0.48,
   "conversion_rate_pct": 11.29
  },
  {
   "date": "2026-11-30",
   "cost": 226.58,
   "conversions": 41.16,
   "cost_per_conversion": 5.5,
   "cpc": 0.49,
   "conversion_rate_pct": 8.95
  },
  {
   "date": "2026-12-01",
   "cost": 247.4,
   "conversions": 56.5,
   "cost_per_conversion": 4.38,
   "cpc": 0.49,
   "conversion_rate_pct": 11.08
  },
  {
   "date": "2026-12-02",
   "cost": 195.3,
   "conversions": 33.51,
   "cost_per_conversion": 5.83,
   "cpc": 0.5,
   "conversion_rate_pct": 8.61
  },
  {
   "date": "2026-12-03",
   "cost": 188.86,
   "conversions": 40.18,
   "cost_per_conversion": 4.7,
   "cpc": 0.49,
   "conversion_rate_pct": 10.41
  },
  {
   "date": "2026-12-04",
   "cost": 165.4,
   "conversions": 29.49,
   "cost_per_conversion": 5.61,
   "cpc": 0.49,
   "conversion_rate_pct": 8.65
  },
  {
   "date": "2026-12-0
… (truncated; full record in the session store)
```
</details>

## Reviewer checklist

- [ ] The summary answers the client's question and the periods are right.
- [ ] Each cause's label (supported / ruled out / cannot be determined) is fair given the evidence.
- [ ] Caveats (tracking changes, Ads vs GA4 gaps, short windows) are stated.
- [ ] Any public web context is clearly separate and relevant.
- [ ] Approved by: ____________________  Date: __________
