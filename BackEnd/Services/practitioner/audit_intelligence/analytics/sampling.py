"""FinSage AI Audit Intelligence — audit sampling (plan §8.5).

Pure, deterministic, fully documented sampling for audit populations:

* Monetary Unit Sampling (MUS / PPS) — interval selection with a documented
  seed, sample-size from the classical MUS formula, evaluation to projected
  misstatement (basic precision, tainting-factor projection).
* Random (record) sampling — seeded PRNG, documented.
* Stratification helper for heterogeneous populations.

Every function returns the exact inputs, seed and working so the selection can
be re-performed by a reviewer (reproducibility requirement for audit evidence).
NO database imports — unit testable.
"""
from __future__ import annotations

import math
import random
from typing import Optional

POPULATION_TYPES = ("journals", "invoices", "vendor_payments", "ledger", "payroll_lines")


def _num(v) -> float:
    try:
        f = float(v)
        return 0.0 if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Population building
# ─────────────────────────────────────────────────────────────────────────────
def build_population(population_type: str, records: list[dict]) -> dict:
    """Normalise a raw record list into a sampling population.

    Returns {population_type, size, total_value, items:[{ref, amount, record}]}
    Items with non-positive amounts are kept for record sampling but carry 0
    monetary weight (MUS selects from positive monetary units).
    """
    if population_type not in POPULATION_TYPES:
        raise ValueError(f"population_type must be one of {POPULATION_TYPES}")
    items = []
    for r in records or []:
        ref_key, amount_key = _keys_for(population_type)
        items.append({
            "ref": str(r.get(ref_key) or r.get("id") or ""),
            "amount": round(_num(r.get(amount_key)), 2),
            "record": r,
        })
    total = round(sum(i["amount"] for i in items), 2)
    return {"population_type": population_type, "size": len(items),
            "total_value": total, "items": items}


def _keys_for(pt: str):
    return {
        "journals": ("ref", "gross_amount"),
        "invoices": ("number", "total_amount"),
        "vendor_payments": ("reference", "amount"),
        "ledger": ("ref", "debit"),
        "payroll_lines": ("id", "amount"),
    }[pt]


# ─────────────────────────────────────────────────────────────────────────────
# Monetary Unit Sampling (MUS / PPS)
# ─────────────────────────────────────────────────────────────────────────────
def mus_sample_size(total_value: float, tolerable_misstatement: float,
                    expected_misstatement: float = 0.0,
                    confidence_factor: float = 3.0,
                    expansion_factor: float = 1.5) -> dict:
    """Classical MUS sample size: n = ceil(V x RF / (TM - EF x Expansion)).

    confidence_factor: Poisson factor for zero expected errors (100% -> 4.61,
    95% -> 3.00, 90% -> 2.31). expansion_factor for the expected-misstatement
    allowance (AICPA convention 1.5-2.0).
    """
    V, TM, EF = _num(total_value), _num(tolerable_misstatement), _num(expected_misstatement)
    if TM <= 0:
        raise ValueError("tolerable_misstatement must be positive")
    if EF * expansion_factor >= TM:
        raise ValueError("expected misstatement x expansion factor must be below "
                         "tolerable misstatement")
    denom = TM - EF * expansion_factor
    n = math.ceil(V * confidence_factor / denom) if V > 0 else 0
    return {
        "population_value": round(V, 2),
        "tolerable_misstatement": round(TM, 2),
        "expected_misstatement": round(EF, 2),
        "confidence_factor": confidence_factor,
        "expansion_factor": expansion_factor,
        "sample_size": max(n, 1) if V > 0 else 0,
        "sampling_interval": round(V / n, 2) if n else 0.0,
    }


def mus_select(population: dict, sample_size: int, seed: int = 1) -> dict:
    """Select MUS items by systematic interval over cumulative monetary units.

    A documented, reproducible seed picks the random start in [0, interval).
    Returns every selected item with its coverage interval for re-performance.
    """
    n = max(1, int(sample_size))
    total = _num(population.get("total_value"))
    interval = total / n if total > 0 else 0.0
    rng = random.Random(int(seed))
    start = rng.random() * interval if interval > 0 else 0.0

    selected = []
    cum = 0.0
    next_hit = start
    for item in population.get("items", []):
        amount = _num(item.get("amount"))
        if amount <= 0:
            item = {**item, "coverage": None}
            continue  # zero/negative amounts carry no monetary units
        cum += amount
        while next_hit <= cum + 1e-9 and interval > 0:
            selected.append({**item, "coverage": round(next_hit, 2),
                             "selection_method": "mus_interval"})
            next_hit += interval
    return {
        "method": "mus",
        "seed": int(seed),
        "population_size": population.get("size"),
        "population_value": round(total, 2),
        "sampling_interval": round(interval, 2),
        "random_start": round(start, 2),
        "sample_size": len(selected),
        "sample_value": round(sum(_num(i["amount"]) for i in selected), 2),
        "items": selected,
    }


def mus_evaluate(sample: dict, tolerable_misstatement: float,
                 confidence_factor: float = 3.0,
                 expansion_factor: float = 1.5) -> dict:
    """Evaluate audited MUS results (tainting factor projection).

    `sample["items"]` may carry {"audited_amount": x} per item; an item whose
    audited amount differs from the book amount is an error with tainting
    t = |book - audited| / book.
    """
    errors = []
    total_book = 0.0
    for it in sample.get("items") or []:
        book = _num(it.get("amount"))
        total_book += book
        if "audited_amount" not in it or it["audited_amount"] is None:
            continue
        audited = _num(it.get("audited_amount"))
        if abs(book - audited) > 0.01 and book > 0:
            taint = abs(book - audited) / book
            errors.append({"ref": it.get("ref"), "book_amount": round(book, 2),
                           "audited_amount": round(audited, 2),
                           "tainting_factor": round(taint, 4)})
    errors.sort(key=lambda e: -e["tainting_factor"])
    interval = _num(sample.get("sampling_interval")) or 0.0

    # basic precision = RF x interval
    basic_precision = confidence_factor * interval
    # incremental allowance: sum over ranked errors of (RF(i) - RF(i-1)) x interval x t
    poisson = [0.0, 2.31, 3.00, 3.53, 3.89, 4.16, 4.36, 4.53, 4.68, 4.82, 4.94]
    incremental = 0.0
    for i in range(len(errors)):
        rf_hi = poisson[min(i + 1, len(poisson) - 1)]
        rf_lo = poisson[min(i, len(poisson) - 1)]
        incremental += (rf_hi - rf_lo) * interval * errors[i]["tainting_factor"]
    projected = sum(e["tainting_factor"] for e in errors) * interval
    upper_bound = basic_precision + incremental + projected

    TM = _num(tolerable_misstatement)
    return {
        "method": "mus_evaluation",
        "items_evaluated": sum(1 for it in sample.get("items") or []
                               if it.get("audited_amount") is not None),
        "errors_found": len(errors),
        "errors": errors,
        "projected_misstatement": round(projected, 2),
        "basic_precision": round(basic_precision, 2),
        "incremental_allowance": round(incremental, 2),
        "upper_misstatement_bound": round(upper_bound, 2),
        "tolerable_misstatement": round(TM, 2),
        "conclusion": ("projected misstatement within tolerable misstatement — "
                       "population accepted subject to ISA 530 requirements"
                       if upper_bound <= TM and TM > 0 else
                       "upper bound exceeds tolerable misstatement — population "
                       "NOT accepted; extend testing or require adjustments"),
        "confidence_factor": confidence_factor,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Random record sampling
# ─────────────────────────────────────────────────────────────────────────────
def random_sample(population: dict, sample_size: int, seed: int = 1) -> dict:
    """Seeded random record selection (Fisher-Yates via random.Random)."""
    items = list(population.get("items") or [])
    n = max(0, min(int(sample_size), len(items)))
    rng = random.Random(int(seed))
    idx = list(range(len(items)))
    rng.shuffle(idx)
    chosen = [items[i] for i in sorted(idx[:n])]
    return {
        "method": "random",
        "seed": int(seed),
        "population_size": len(items),
        "sample_size": len(chosen),
        "items": [{**it, "selection_method": "random_seeded"} for it in chosen],
    }


def stratify(population: dict, bands: Optional[list[tuple]] = None) -> dict:
    """Split a population into value bands: [(max_value, stratum_name), ...]."""
    default_bands = [(1000.0, "small"), (10000.0, "medium"),
                     (float("inf"), "large")]
    bands = list(bands) if bands else default_bands
    strata: dict[str, dict] = {}
    for item in population.get("items") or []:
        amt = _num(item.get("amount"))
        name = "excluded"
        for max_v, sname in bands:
            if amt <= max_v:
                name = sname
                break
        slot = strata.setdefault(name, {"stratum": name, "count": 0, "total_value": 0.0})
        slot["count"] += 1
        slot["total_value"] = round(slot["total_value"] + amt, 2)
    return {"bands": [(m, s) for m, s in bands], "strata": list(strata.values())}
