"""Opinion engine - recommends the audit opinion from the engagement's data.

Implements the ISA 705 decision matrix on top of what the system actually
knows: uncorrected misstatements vs materiality (ISA 450), evidence
limitations, and the going-concern conclusion (ISA 570). Every
recommendation carries the numbers and the rules that produced it, so a
partner can verify - or override with a recorded reason.

Decision matrix (ISA 705):

    ┌──────────────────────────────┬───────────────┬────────────────────┐
    │                              │ Material      │ Material & pervasive│
    ├──────────────────────────────┼───────────────┼────────────────────┤
    │ Misstatements                │ qualified     │ adverse            │
    │ Inability to obtain evidence │ qualified     │ disclaimer         │
    └──────────────────────────────┴───────────────┴────────────────────┘

Conventions used to grade magnitude (override via ctx['policy']):
    * misstatement ratio   = uncorrected total / overall materiality
        <  5%    -> not material (unmodified)
        5-100%   -> material but judged not pervasive -> qualified
        >= 100%  -> uncorrected misstatements exceed materiality itself ->
                    presumed pervasive -> adverse
      Pervasiveness is ultimately a breadth judgement (ISA 705.5-.7); the
      amount-only presumption here is deliberately conservative and is
      overridable by the user choosing an opinion with a recorded basis.
    * evidence limitation ratio = % of the engagement surface (material
      balances) without sufficient appropriate evidence:
        <  5%    -> not material
        5-10%    -> material but not pervasive -> qualified
        > 10%    -> presumed pervasive -> disclaimer of opinion
    * uncorrected total below the clearly trivial threshold is ignored
"""
from __future__ import annotations

OPINION_TYPES = {
    "unmodified": {
        "label": "Unmodified (unqualified) opinion",
        "isa": "ISA 700 (Revised)",
        "use_when": "Financial statements are free from material misstatement and sufficient appropriate evidence was obtained.",
    },
    "qualified": {
        "label": "Qualified opinion ('except for')",
        "isa": "ISA 705 (Revised)",
        "use_when": "Material but NOT pervasive misstatement, or material but NOT pervasive inability to obtain sufficient appropriate evidence.",
    },
    "adverse": {
        "label": "Adverse opinion",
        "isa": "ISA 705 (Revised)",
        "use_when": "Material AND pervasive misstatement - the financial statements as a whole are not fairly presented.",
    },
    "disclaimer": {
        "label": "Disclaimer of opinion",
        "isa": "ISA 705 (Revised)",
        "use_when": "Material AND pervasive inability to obtain sufficient appropriate audit evidence.",
    },
}


def _f(value):
    try:
        if value in (None, "", "nil"):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _s(value):
    return "" if value is None else str(value)


def _policy(ctx):
    p = {"trivial_ratio": 0.05, "qualified_ratio": 0.05, "pervasive_ratio": 1.00,
         "ev_qualified_ratio": 0.05, "ev_pervasive_ratio": 0.10}
    p.update((ctx.get("policy") or {}))
    return p


def recommend_opinion(ctx: dict) -> dict:
    """Return {opinion_type, is_modified, basis_paragraphs, rationale, inputs}.

    ctx expects (all optional - missing values simply cannot drive a
    modification and are reported in 'inputs'):
        misstatements: {uncorrected_total, items: [{...amount, adjustment_status}]}
        materiality:   {overall, clearly_trivial}
        evidence:      {limitations: [{area, description, estimate_amount?}],
                        limitation_ratio: float|None}
        conclusion:    {going_concern: bool|str, going_concern_basis: str}
    """
    pol = _policy(ctx)
    mis = ctx.get("misstatements") or {}
    mat = ctx.get("materiality") or {}
    evidence = ctx.get("evidence") or {}
    conc = ctx.get("conclusion") or {}

    overall = _f(mat.get("overall"))
    trivial = _f(mat.get("clearly_trivial")) if mat.get("clearly_trivial") else (overall * pol["trivial_ratio"] if overall else 0.0)
    uncorrected = _f(mis.get("uncorrected_total"))
    if uncorrected == 0 and mis.get("items"):
        uncorrected = sum(_f(it.get("amount")) for it in mis.get("items") or []
                          if (it.get("adjustment_status") or "unadjusted") not in ("adjusted", "posted"))

    rationale: list[dict] = []
    inputs = {
        "overall_materiality": overall or None,
        "clearly_trivial": trivial or None,
        "uncorrected_misstatements": uncorrected,
        "misstatement_ratio": round(uncorrected / overall, 4) if overall else None,
        "evidence_limitations": len(evidence.get("limitations") or []),
        "limitation_ratio": evidence.get("limitation_ratio"),
        "going_concern": conc.get("going_concern"),
    }

    mis_pervasive = False
    mis_material = False

    if overall and uncorrected > trivial:
        ratio = uncorrected / overall
        if ratio > pol["pervasive_ratio"]:
            mis_material, mis_pervasive = True, True
            rationale.append({
                "rule": f"Uncorrected misstatements exceed {pol['pervasive_ratio']:.0%} of overall materiality",
                "detail": (f"Uncorrected misstatements of {uncorrected:,.2f} are {ratio:.1%} of "
                           f"overall materiality ({overall:,.2f}) - presumed material and "
                           f"pervasive (ISA 705.7(b), ISA 450.13)."),
            })
        elif ratio >= pol["qualified_ratio"]:
            mis_material = True
            rationale.append({
                "rule": f"Uncorrected misstatements are {pol['qualified_ratio']:.0%}-{pol['pervasive_ratio']:.0%} of overall materiality",
                "detail": (f"Uncorrected misstatements of {uncorrected:,.2f} are {ratio:.1%} of "
                           f"overall materiality ({overall:,.2f}) - material but not presumed "
                           f"pervasive; a qualified opinion ('except for') is indicated unless "
                           f"the effects are confined to specific elements (ISA 705.7(a))."),
            })
        else:
            rationale.append({
                "rule": "Uncorrected misstatements are below the materiality band",
                "detail": (f"Uncorrected misstatements of {uncorrected:,.2f} are {ratio:.1%} of "
                           f"overall materiality ({overall:,.2f}) - not material; they do not "
                           f"support a modification (ISA 450.13)."),
            })
    elif overall:
        rationale.append({
            "rule": "No material uncorrected misstatements",
            "detail": (f"Uncorrected misstatements of {uncorrected:,.2f} are below the clearly "
                       f"trivial threshold ({trivial:,.2f}) or nil."),
        })
    else:
        rationale.append({
            "rule": "Materiality not set",
            "detail": ("Overall materiality has not been approved for this engagement, so "
                       "misstatement materiality cannot be evaluated. Approve materiality in "
                       "the AAR planning stage before drafting the report."),
        })

    # Evidence limitations
    ev_pervasive = False
    ev_material = False
    lim_ratio = evidence.get("limitation_ratio")
    lims = evidence.get("limitations") or []
    if lims or lim_ratio:
        ratio = _f(lim_ratio)
        if ratio == 0 and overall and lims:
            est = sum(_f(l.get("estimate_amount")) for l in lims)
            ratio = est / overall if overall else 0
        if ratio > pol["ev_pervasive_ratio"]:
            ev_material, ev_pervasive = True, True
            rationale.append({
                "rule": f"Evidence limitations exceed {pol['ev_pervasive_ratio']:.0%} of the audit surface",
                "detail": (f"Insufficient appropriate evidence affects {ratio:.1%} of the "
                           f"engagement surface across {len(lims)} area(s): "
                           + "; ".join(_s(l.get("area")) or "?" for l in lims[:5])
                           + " - material and pervasive inability to obtain evidence "
                             "(ISA 705.8(b))."),
            })
        elif ratio >= pol["ev_qualified_ratio"]:
            ev_material = True
            rationale.append({
                "rule": f"Evidence limitations are {pol['qualified_ratio']:.0%}-{pol['pervasive_ratio']:.0%}",
                "detail": (f"Insufficient appropriate evidence affects {ratio:.1%} of the "
                           f"engagement surface - material but not pervasive; qualified "
                           f"opinion indicated (ISA 705.8(a))."),
            })
        else:
            rationale.append({
                "rule": "Evidence limitations below the materiality band",
                "detail": (f"Recorded limitations affect {ratio:.1%} of the engagement "
                           f"surface - not material; alternative procedures or extended "
                           f"disclosure of the limitation should be considered first."),
            })

    # ISA 570 going concern - drives EoM or, in severe cases, a qualified basis note
    gc_flag = conc.get("going_concern")
    gc_issue = gc_flag is False or _s(gc_flag).lower() in ("doubt", "material_doubt", "no", "false")

    # ── Decision ──
    if mis_pervasive:
        opinion = "adverse"
    elif ev_pervasive:
        opinion = "disclaimer"
    elif mis_material or ev_material:
        opinion = "qualified"
    else:
        opinion = "unmodified"

    basis_paragraphs = []
    if mis_material:
        items_txt = "; ".join(
            f"{_s(it.get('description') or it.get('title'))} ({_f(it.get('amount')):,.2f})"
            for it in (mis.get("items") or [])[:6]
            if (it.get("adjustment_status") or "unadjusted") not in ("adjusted", "posted")
        )
        basis_paragraphs.append(
            "The financial statements contain material uncorrected misstatements described "
            "below. The effects of these misstatements are considered material to the "
            f"financial statements taken as a whole: {items_txt}." if items_txt else
            "The financial statements contain material uncorrected misstatements described "
            "in the Summary of Misstatements schedule (ISA 450)."
        )
    if ev_material:
        basis_paragraphs.append(
            "The engagement was unable to obtain sufficient appropriate audit evidence for "
            + "; ".join(_s(l.get("area")) or "?" for l in lims[:5]) + ". The possible effects "
            "on the financial statements of the undetected misstatements, if any, could be "
            "material."
        )
    if gc_issue and opinion == "unmodified":
        basis_paragraphs.append(
            "A material uncertainty related to going concern exists; see the Going Concern "
            "section (ISA 570)."
        )

    result = {
        "opinion_type": opinion,
        "opinion_label": OPINION_TYPES[opinion]["label"],
        "isa_reference": OPINION_TYPES[opinion]["isa"],
        "is_modified": opinion != "unmodified",
        "basis_paragraphs": basis_paragraphs,
        "rationale": rationale,
        "inputs": inputs,
        "going_concern_note": (
            f"The engagement team has identified a material uncertainty related to going "
            f"concern. {_s(conc.get('going_concern_basis'))}".strip()
            if gc_issue else None
        ),
    }
    return result


def options_catalog() -> list[dict]:
    """The four opinions a user may choose from, with their ISA use-when text."""
    return [{"key": k, **v} for k, v in OPINION_TYPES.items()]
