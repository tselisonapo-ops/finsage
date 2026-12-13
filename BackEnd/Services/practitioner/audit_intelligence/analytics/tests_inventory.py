"""FinSage AI Audit Intelligence — inventory movement analytics (plan §9.4 extension).

Uses inventory_tx / inventory_tx_lines / inventory_stocktake_lines. Indicators
only; every test is pure and unit-testable.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from BackEnd.Services.practitioner.audit_intelligence.analytics.common import (
    _num, make_result, finding_payload, z_scores, iqr_bounds,
)

ISA_INV = [{"standard": "ISA 501", "reference": "par. 4-9",
            "note": "specific considerations — inventory physical count"},
           {"standard": "ISA 540", "reference": "par. 5-14",
            "note": "auditing accounting estimates (NRV)"}]

_IN_TYPES = {"in", "receipt", "purchase", "opening", "return_in", "production_in",
             "transfer_in", "adjustment_in", "positive"}
_OUT_TYPES = {"out", "issue", "sale", "consumption", "transfer_out", "adjustment_out",
              "production_out", "negative", "write_off", "writeoff", "scrap", "return_out"}


def _signed_qty(tx_type: str, qty: float) -> float:
    t = str(tx_type or "").strip().lower()
    if t in _IN_TYPES:
        return abs(qty)
    if t in _OUT_TYPES:
        return -abs(qty)
    return qty  # already signed or unknown — take as stored


def test_negative_stock(dataset: dict, extras: dict) -> dict:
    """Items whose cumulative movement goes negative — a valuation red flag."""
    tid = "INV-02"
    lines = extras.get("inventory_tx_lines") or []
    txs = {t.get("id"): t for t in (extras.get("inventory_tx") or [])}
    if not lines or not txs:
        return make_result(tid, "Negative inventory movements", "inventory", "skipped",
                           message="No stock movement data.")
    balance: dict = defaultdict(float)
    negative_hits: dict = defaultdict(int)
    for ln in sorted(lines, key=lambda l: str((txs.get(l.get("tx_id")) or {}).get("tx_date") or "")):
        tx = txs.get(ln.get("tx_id")) or {}
        item = ln.get("item_id")
        if item is None:
            continue
        bal = balance[item] + _signed_qty(tx.get("tx_type"), _num(ln.get("qty")))
        balance[item] = bal
        if bal < -0.0001:
            negative_hits[item] += 1
    offenders = sorted(negative_hits.items(), key=lambda kv: -kv[1])
    metrics = {"items_with_movements": len(balance), "items_going_negative": len(offenders)}
    if offenders:
        sev = "high" if len(offenders) >= 10 else "medium"
        items = extras.get("inventory_items") or []
        name_map = {i.get("id"): i.get("name") for i in items}
        return make_result(
            tid, "Negative inventory movements", "inventory", "flag", sev, metrics,
            message=f"{len(offenders)} item(s) with cumulative stock falling below zero at "
                    "some point in the year.",
            sample_size=len(offenders),
            details={"items": [{"item_id": k, "name": name_map.get(k), "negative_events": v}
                               for k, v in offenders[:15]]},
            finding=finding_payload(
                tid, "Inventory ledgers report negative stock balances", "inventory", sev,
                f"{len(offenders)} item(s) record issues before receipts (negative cumulative "
                "quantity). Negative stock indicates untimely posting, missing receipts or "
                "unit-cost errors — all affect valuation and existence.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "inventory_tx_lines", "source_id": k}
                             for k, _ in offenders[:5]],
                assertions=["existence", "valuation", "accuracy"],
                isa_refs=ISA_INV,
                suggested_procedures=[
                    "Investigate the posting sequence around each negative event.",
                    "Re-perform cost layers for the affected items.",
                ],
                missing_evidence="Goods received notes, stock count sheets.",
                alternative_explanations=["Backdated sales invoicing.",
                                          "Replenishment received but not yet recorded."],
                ai_confidence=62.0))
    return make_result(tid, "Negative inventory movements", "inventory", "pass", metrics=metrics,
                       message="Stock ledgers remain non-negative throughout.")


def test_stocktake_variances(dataset: dict, extras: dict) -> dict:
    """Stocktake variance concentration and magnitude."""
    tid = "INV-03"
    lines = extras.get("inventory_stocktake_lines") or []
    if not lines:
        return make_result(tid, "Stocktake variance analysis", "inventory", "skipped",
                           message="No stocktake data.")
    variances = [(l.get("item_id"), _num(l.get("variance_qty")), _num(l.get("variance_value")))
                 for l in lines]
    abs_value = sum(abs(v) for _, _, v in variances)
    material_variances = [(i, q, v) for i, q, v in variances if abs(v) > 0]
    metrics = {"stocktake_lines": len(lines),
               "variance_lines": len(material_variances),
               "total_abs_variance_value": round(abs_value, 2),
               "largest_variances": sorted(
                   [{"item_id": i, "qty": round(q, 3), "value": round(v, 2)}
                    for i, q, v in material_variances],
                   key=lambda x: -abs(x["value"]))[:10]}
    if abs_value > 0 and len(material_variances) / max(len(lines), 1) > 0.15:
        sev = "high" if len(material_variances) / max(len(lines), 1) > 0.30 else "medium"
        return make_result(
            tid, "Stocktake variance analysis", "inventory", "flag", sev, metrics,
            message=f"{len(material_variances)} of {len(lines)} stocktake lines show variances "
                    f"(absolute value {abs_value:,.2f}).",
            sample_size=len(material_variances),
            details=metrics,
            finding=finding_payload(
                tid, "Material stocktake variances against the perpetual records",
                "inventory", sev,
                f"{len(material_variances)} stocktake line(s) differ from system quantities. "
                "Persistent variance patterns indicate record-keeping weaknesses or "
                "unrecorded shrinkage affecting inventory valuation.",
                period_label=str(dataset.get("period_end") or ""),
                financial_impact=round(abs_value, 2),
                supporting_figures=metrics,
                source_refs=[{"source_table": "inventory_stocktake_lines",
                              "source_id": m["item_id"]} for m in metrics["largest_variances"][:5]],
                assertions=["existence", "valuation", "accuracy"],
                isa_refs=ISA_INV,
                suggested_procedures=[
                    "Review the count instructions and re-count high-variance items.",
                    "Test that variance adjustments posted correctly to the ledger.",
                ],
                missing_evidence="Approved variance write-off documentation.",
                alternative_explanations=["Timing differences from goods in transit.",
                                          "Unit-of-measure conversion errors."],
                ai_confidence=60.0))
    return make_result(tid, "Stocktake variance analysis", "inventory", "pass", metrics=metrics,
                       message="Stocktake variances are within expectation.")


def test_unit_cost_anomalies(dataset: dict, extras: dict) -> dict:
    """Receipt unit costs that are statistical outliers for their item."""
    tid = "INV-04"
    lines = extras.get("inventory_tx_lines") or []
    txs = {t.get("id"): t for t in (extras.get("inventory_tx") or [])}
    if not lines:
        return make_result(tid, "Unit cost anomalies", "inventory", "skipped",
                           message="No stock movement data.")
    by_item: dict = defaultdict(list)
    for ln in lines:
        tx = txs.get(ln.get("tx_id")) or {}
        t = str(tx.get("tx_type") or "").strip().lower()
        if t not in _IN_TYPES:
            continue
        cost = _num(ln.get("unit_cost"))
        if cost > 0:
            by_item[ln.get("item_id")].append(cost)
    flagged = []
    for item, costs in by_item.items():
        if len(costs) < 6:
            continue
        pairs = list(z_scores(costs))
        bounds = iqr_bounds(costs)
        for c, (v, z) in zip(costs, pairs):
            iqr_out = bounds and (c > bounds["upper"] or c < bounds["lower"])
            if abs(z) >= 3.0 or iqr_out:
                flagged.append({"item_id": item, "unit_cost": round(c, 4), "z_score": round(z, 2),
                                "method": "z_score_ge_3_or_tukey_iqr"})
    metrics = {"items_tested": len([1 for c in by_item.values() if len(c) >= 6]),
               "cost_outliers": len(flagged)}
    if flagged:
        sev = "medium"
        return make_result(
            tid, "Unit cost anomalies", "inventory", "flag", sev, metrics,
            message=f"{len(flagged)} receipt(s) with unit cost 3+ standard deviations from "
                    "the item's own history.",
            sample_size=len(flagged),
            details={"outliers": flagged[:10]},
            finding=finding_payload(
                tid, "Unusual receipt unit costs", "inventory", sev,
                f"{len(flagged)} receipt(s) carry unit costs that are statistical outliers "
                "for their item. Unusual costs feed directly into weighted-average or FIFO "
                "valuation layers.",
                period_label=str(dataset.get("period_end") or ""),
                supporting_figures=metrics,
                source_refs=[{"source_table": "inventory_tx_lines",
                              "source_id": o["item_id"]} for o in flagged[:5]],
                assertions=["valuation", "accuracy"],
                isa_refs=ISA_INV,
                suggested_procedures=["Trace the flagged receipts to supplier invoices.",
                                      "Verify the costing method applied."],
                alternative_explanations=["Currency or freight surcharges on specific lots.",
                                          "Genuine supplier price increases."],
                ai_confidence=55.0))
    return make_result(tid, "Unit cost anomalies", "inventory", "pass", metrics=metrics,
                       message="Receipt costs are consistent per item.")
