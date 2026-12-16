"""FinSage Practitioner Suite - Report Drafting & Opinion Engine.

Closes the loop between the three practitioner workflows at every point where
an audit document is produced. For each stage of the engagement lifecycle the
module auto-drafts the document an auditor would write at that stage, using
standard industry wording (ISA-referenced clause structures), populated from
the data already fed into the system (engagement, materiality, risks,
procedures, findings, adjustments, conclusions).

Stages and their default documents (see drafting_service.STAGE_CATALOG):

    acceptance       -> engagement letter (ISA 210)
    planning         -> audit strategy & planning memorandum (ISA 300)
                        materiality memorandum (ISA 320)
    risk_assessment  -> risk assessment & response memorandum (ISA 315/330)
    fieldwork        -> procedure working paper (ISA 330)
                        finding write-up, 5 elements (ISA 450 / 265)
    evaluation       -> misstatement summary schedule (ISA 450)
    completion       -> completion & conclusion memorandum (ISA 330/450/570)
    reporting        -> independent auditor's report (ISA 700/705/706/701),
                        management letter (ISA 265)

The opinion engine (opinion_engine.py) recommends the opinion type
(unmodified / qualified / adverse / disclaimer) from the engagement's own
findings, uncorrected misstatements and evidence limitations, and the wording
engine (isa_wording.py) renders the full report text for that opinion.

Everything in this package is deterministic: no LLM is required, no invoice,
and every sentence cites the data it was derived from.
"""
