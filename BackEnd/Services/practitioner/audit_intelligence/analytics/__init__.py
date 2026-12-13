"""FinSage AI Audit Intelligence — analytics subpackage.

Pure, deterministic analytical test library. Every test is a function taking
the unified dataset (see accounting_data.load_dataset / external snapshots) and
returning uniform result dicts:

    {
      "test_id": "REV-01",
      "test_name": "...",
      "module": "revenue",
      "status": "pass" | "flag" | "error" | "skipped",
      "severity": "critical"|"high"|"medium"|"low"|"informational",
      "metrics": {...},          # the exact numbers behind the conclusion
      "sample_size": int|None,
      "message": "...",          # plain-language summary
      "details": {...},          # supporting tables / transaction samples
      "finding": {...}|None,     # finding payload when flagged
    }

No database, Flask or LLM imports — fully unit testable (plan Rule 7).
"""
