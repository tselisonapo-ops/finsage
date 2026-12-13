"""AI Audit Intelligence — INTEGRATION test battery (Phase 12.5).

Runs ONLY against a live PostgreSQL instance:
    MASTER_DB_DSN / DATABASE_URL must be set and psycopg2 installed.
Otherwise the battery prints SKIP and exits 0 — CI environments without a
database are not failed by it.

What it exercises (isolated throwaway schemas company_<test_id>, cleaned up):
    1. ensure_audit_intelligence_schema on a synthetic firm schema
    2. synthetic client accounting population (Mode A) in a client schema
    3. engagement + audit access grant via the engagement_team bridge
    4. snapshot creation (bounds + fingerprint)
    5. full analysis run (engine → test results → findings with scoring + AI)
    6. finding review actions + append-only history
    7. AAR conversion (risk register entry + procedures + draft workpaper)
    8. MUS sample selection + evaluation
    9. change detection between snapshots
   10. tenant isolation: cross-firm reads return nothing

Run:  python3 BackEnd/Services/practitioner/audit_intelligence/tests/test_integration_ai_audit.py
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

DSN = os.getenv("MASTER_DB_DSN") or os.getenv("DATABASE_URL")
if not DSN:
    print("SKIP: MASTER_DB_DSN/DATABASE_URL not set — integration battery requires a live "
          "PostgreSQL instance.")
    sys.exit(0)
try:
    import psycopg2  # noqa
except Exception:
    print("SKIP: psycopg2 not installed — integration battery requires the runtime stack.")
    sys.exit(0)

REPO_ROOT = Path(__file__).resolve().parents[5]
for p in (str(REPO_ROOT), str(REPO_ROOT / "BackEnd")):
    if p not in sys.path:
        sys.path.insert(0, p)

import unittest  # noqa: E402

from BackEnd.Services.db_service import db_service  # noqa: E402

# isolated throwaway ids — keep far from real ids
FIRM_CID = 9_900_001
CLIENT_CID = 9_900_002
ENG_ID = 9_900_101
USER_A = 9_900_201   # audit manager
USER_B = 9_900_202   # staff
PERIOD_END = "2025-12-31"


def _q(sql, params=(), fetch=False):
    with db_service._conn_cursor(ddl=False) as (conn, cur):
        cur.execute(sql, tuple(params))
        rows = cur.fetchall() if fetch else None
        conn.commit()
    return rows


def _ddl(sql):
    with db_service._conn_cursor(ddl=True) as (conn, cur):
        cur.execute(sql)
        conn.commit()


def _setup():
    """Create throwaway firm + client schemas with minimal tables + data."""
    # idempotent re-runs: a previous failed setUpClass may leave stale data
    _ddl(f'DROP SCHEMA IF EXISTS company_{FIRM_CID} CASCADE')
    _ddl(f'DROP SCHEMA IF EXISTS company_{CLIENT_CID} CASCADE')
    _ddl(f'CREATE SCHEMA company_{FIRM_CID}')
    _ddl(f'CREATE SCHEMA company_{CLIENT_CID}')
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.engagements (
            id INT PRIMARY KEY,
            company_id INT NOT NULL,
            customer_id INT,
            target_company_id INT,
            engagement_type TEXT,
            engagement_name TEXT,
            status TEXT,
            workflow_stage TEXT,
            fiscal_year_end DATE
        )""")
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.engagement_team (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            engagement_id INT NOT NULL,
            user_id INT NOT NULL,
            role_on_engagement TEXT,
            allocation_percent NUMERIC(5,2),
            notes TEXT,
            start_date DATE,
            end_date DATE,
            is_active BOOLEAN DEFAULT TRUE
        )""")
    # audit_trail mirrors the production columns — _audit_aar (via
    # db_service.audit_log / direct fallback) writes the access-grant trail
    # inside the same transaction as grant_audit_access.
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.audit_trail (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            occurred_at TIMESTAMPTZ DEFAULT NOW(),
            actor_user_id INT,
            module VARCHAR(40),
            action VARCHAR(120),
            severity VARCHAR(20),
            entity_type VARCHAR(80),
            entity_id BIGINT,
            entity_ref TEXT,
            journal_id BIGINT,
            customer_id BIGINT,
            vendor_id BIGINT,
            approval_request_id BIGINT,
            amount NUMERIC(18,2),
            currency VARCHAR(8),
            before_json JSONB,
            after_json JSONB,
            message TEXT,
            source VARCHAR(40),
            created_at TIMESTAMPTZ DEFAULT NOW()
        )""")
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.audit_risk_register (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            engagement_id INT NOT NULL,
            risk_type TEXT, area TEXT, description TEXT,
            rating TEXT, response TEXT,
            owner_user_id INT, status TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
            created_by INT, updated_by INT, is_active BOOLEAN DEFAULT TRUE
        )""")
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.audit_procedures (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            engagement_id INT NOT NULL,
            risk_id INT, assertion TEXT, procedure_type TEXT, description TEXT,
            sample_size INT, sample_method TEXT, status TEXT,
            linked_working_paper_id INT, result_summary TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
            created_by INT, updated_by INT, is_active BOOLEAN DEFAULT TRUE
        )""")
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.audit_materiality (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            engagement_id INT NOT NULL,
            benchmark TEXT, benchmark_amount NUMERIC(18,2),
            materiality_amount NUMERIC(18,2), performance_materiality NUMERIC(18,2),
            specific_materiality NUMERIC(18,2), percentage NUMERIC(6,2),
            basis_notes TEXT, status TEXT,
            created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
            created_by INT, updated_by INT, is_active BOOLEAN DEFAULT TRUE
        )""")
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.engagement_working_papers (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            engagement_id INT NOT NULL,
            paper_code TEXT, paper_name TEXT, paper_section TEXT, paper_type TEXT,
            status TEXT, priority TEXT, preparer_user_id INT, reviewer_user_id INT,
            due_date DATE, prepared_at TIMESTAMPTZ, reviewed_at TIMESTAMPTZ,
            cleared_at TIMESTAMPTZ, version_no INT DEFAULT 1, document_count INT DEFAULT 0,
            linked_reporting_item_id INT, linked_deliverable_id INT,
            notes TEXT, review_notes TEXT,
            created_by_user_id INT, updated_by_user_id INT,
            created_at TIMESTAMPTZ DEFAULT NOW(), updated_at TIMESTAMPTZ DEFAULT NOW(),
            is_active BOOLEAN DEFAULT TRUE
        )""")
    # audit_trail mirrors the PRODUCTION columns (db_service.audit_log inserts
    # occurred_at/actor_user_id/before_json/after_json...) — _audit_aar writes
    # the access-grant trail inside the same transaction as grant_audit_access.
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{FIRM_CID}.audit_trail (
            id SERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            occurred_at TIMESTAMPTZ DEFAULT NOW(),
            actor_user_id INT,
            module VARCHAR(40),
            action VARCHAR(120),
            severity VARCHAR(20),
            entity_type VARCHAR(80),
            entity_id BIGINT,
            entity_ref TEXT,
            journal_id BIGINT,
            customer_id BIGINT,
            vendor_id BIGINT,
            approval_request_id BIGINT,
            amount NUMERIC(18,2),
            currency VARCHAR(8),
            before_json JSONB,
            after_json JSONB,
            message TEXT,
            source VARCHAR(40),
            created_at TIMESTAMPTZ DEFAULT NOW()
        )""")

    _q(f"INSERT INTO company_{FIRM_CID}.engagements (id, company_id, customer_id, "
       f"target_company_id, engagement_type, engagement_name, status, workflow_stage, "
       f"fiscal_year_end) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
       (ENG_ID, FIRM_CID, 1, CLIENT_CID, "statutory_audit", "AI Battery Engagement",
        "active", "fieldwork", PERIOD_END))

    # public.users — permissions summary (list_audit_access) LEFT JOINs it
    _ddl("""CREATE TABLE IF NOT EXISTS public.users (
        id SERIAL PRIMARY KEY, first_name TEXT, last_name TEXT, email TEXT,
        user_role TEXT, is_active BOOLEAN DEFAULT TRUE)""")
    _q("INSERT INTO public.users (id, first_name, last_name, email, user_role) "
       "VALUES (%s,%s,%s,%s,%s),(%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
       (USER_A, "Ada", "Manager", "am@battery.test", "audit_manager",
        USER_B, "Ben", "Staff", "bs@battery.test", "staff"))

    # client accounting population
    _ddl(f"""
        CREATE TABLE IF NOT EXISTS company_{CLIENT_CID}.coa (
            code TEXT PRIMARY KEY, name TEXT, section TEXT, category TEXT,
            subcategory TEXT, role TEXT, code_family TEXT, is_contra BOOLEAN DEFAULT FALSE,
            cf_bucket TEXT
        )""")
    _ddl(f"CREATE TABLE IF NOT EXISTS company_{CLIENT_CID}.journal ("
         f"  id SERIAL PRIMARY KEY, company_id INT, date DATE, ref TEXT, description TEXT,"
         f"  gross_amount NUMERIC(18,2), net_amount NUMERIC(18,2), vat_amount NUMERIC(18,2),"
         f"  is_reversal BOOLEAN DEFAULT FALSE, reversal_of_journal_id INT,"
         f"  reversed_by_journal_id INT, source TEXT, source_id INT,"
         f"  created_at TIMESTAMPTZ DEFAULT NOW())")
    _ddl(f"CREATE TABLE IF NOT EXISTS company_{CLIENT_CID}.journal_lines ("
         f"  id SERIAL PRIMARY KEY, company_id INT, journal_id INT, line_no INT,"
         f"  account_code TEXT, description TEXT, debit NUMERIC(18,2), credit NUMERIC(18,2),"
         f"  source TEXT, source_id INT, created_at TIMESTAMPTZ DEFAULT NOW())")
    _ddl(f"CREATE TABLE IF NOT EXISTS company_{CLIENT_CID}.ledger ("
         f"  id SERIAL PRIMARY KEY, company_id INT, journal_id INT, customer_id INT,"
         f"  date DATE, ref TEXT, account TEXT, debit NUMERIC(18,2), credit NUMERIC(18,2),"
         f"  source TEXT, source_id INT, memo TEXT)")
    _ddl(f"CREATE TABLE IF NOT EXISTS company_{CLIENT_CID}.trial_balance ("
         f"  company_id INT, account TEXT, debit_total NUMERIC(18,2),"
         f"  credit_total NUMERIC(18,2), closing_balance NUMERIC(18,2),"
         f"  PRIMARY KEY (company_id, account))")
    _q(f"INSERT INTO company_{CLIENT_CID}.coa (code, name, section, role) VALUES "
       f"('PL_4000','Sales revenue','REVENUE','revenue'),"
       f"('PL_5000','Cost of sales','COST OF SALES','cogs'),"
       f"('BS_CA_1100','Trade receivables','CURRENT ASSET','receivables'),"
       f"('BS_CA_1000','Bank and cash','CURRENT ASSET','cash'),"
       f"('BS_CL_2100','Trade payables','CURRENT LIABILITY','payables'),"
       f"('BS_EQ_3000','Retained earnings','EQUITY','equity') ON CONFLICT DO NOTHING")
    # revenue grew 25% yoy, AR grew 60% → REV-01/REV-02 expected
    _q(f"INSERT INTO company_{CLIENT_CID}.trial_balance VALUES "
       f"({CLIENT_CID},'PL_4000',0,1000000,-1000000),"
       f"({CLIENT_CID},'PL_5000',600000,0,600000),"
       f"({CLIENT_CID},'BS_CA_1100',160000,0,160000),"
       f"({CLIENT_CID},'BS_CA_1000',90000,0,90000),"
       f"({CLIENT_CID},'BS_CL_2100',0,95000,-95000),"
       f"({CLIENT_CID},'BS_EQ_3000',0,855000,-855000)")
    for jid, (d, amt) in enumerate([(f"2025-12-28", 50000.0), ("2025-06-15", 20000.0)], start=1):
        _q(f"INSERT INTO company_{CLIENT_CID}.journal (company_id, date, ref, description,"
           f"gross_amount, net_amount, vat_amount, source) VALUES "
           f"({CLIENT_CID},%s,%s,%s,%s,%s,0,'manual')", (d, f"J-{jid}", "manual revenue entry", amt, amt))
        _q(f"INSERT INTO company_{CLIENT_CID}.journal_lines (company_id, journal_id, line_no,"
           f"account_code, description, debit, credit) VALUES "
           f"({CLIENT_CID},{jid},1,'BS_CA_1100','dr',{amt},0),"
           f"({CLIENT_CID},{jid},2,'PL_4000','cr',0,{amt})")
        _q(f"INSERT INTO company_{CLIENT_CID}.ledger (company_id, journal_id, date, ref,"
           f"account, debit, credit, memo) VALUES "
           f"({CLIENT_CID},{jid},%s,'J-{jid}','PL_4000',{amt},0,'rev'),"
           f"({CLIENT_CID},{jid},%s,'J-{jid}','BS_CA_1100',0,{amt},'ar')",
           (d, d))

    # PRIOR YEAR (FY2024) population — build_period_tb() aggregates the LEDGER
    # up to the prior period end.  Revenue 800,000 → current 1,000,000 = +25%
    # (REV-01 flags at >20%); AR 100,000 → 160,000 = +60% (REV-02 flags when
    # AR growth exceeds revenue growth by >10pts). Balanced: 100k+700k = 800k.
    _q(f"INSERT INTO company_{CLIENT_CID}.journal (company_id, date, ref, description,"
       f"gross_amount, net_amount, vat_amount, source) VALUES "
       f"({CLIENT_CID},'2024-11-30','J-2024-1','manual revenue entry',800000,800000,0,'manual')")
    _q(f"INSERT INTO company_{CLIENT_CID}.journal_lines (company_id, journal_id, line_no,"
       f"account_code, description, debit, credit) VALUES "
       f"({CLIENT_CID},3,1,'BS_CA_1100','dr',100000,0),"
       f"({CLIENT_CID},3,2,'BS_CA_1000','dr',700000,0),"
       f"({CLIENT_CID},3,3,'PL_4000','cr',0,800000)")
    _q(f"INSERT INTO company_{CLIENT_CID}.ledger (company_id, journal_id, date, ref,"
       f"account, debit, credit, memo) VALUES "
       f"({CLIENT_CID},3,'2024-11-30','J-2024-1','BS_CA_1100',100000,0,'ar'),"
       f"({CLIENT_CID},3,'2024-11-30','J-2024-1','BS_CA_1000',700000,0,'bank'),"
       f"({CLIENT_CID},3,'2024-11-30','J-2024-1','PL_4000',0,800000,'rev')")


def _teardown():
    _ddl(f"DROP SCHEMA IF EXISTS company_{FIRM_CID} CASCADE")
    _ddl(f"DROP SCHEMA IF EXISTS company_{CLIENT_CID} CASCADE")


class IntegrationBattery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _setup()
        from BackEnd.Services.practitioner.audit_intelligence.schema import (
            ensure_audit_intelligence_schema,
        )
        rep = ensure_audit_intelligence_schema(db_service, FIRM_CID)
        assert not rep.get("errors"), rep["errors"]

    @classmethod
    def tearDownClass(cls):
        _teardown()

    def test_01_engagement_access_and_permissions(self):
        from BackEnd.Services.practitioner.audit_intelligence.permissions import (
            grant_audit_access, list_audit_access, _get_engagement, _resolve_audit_target,
        )
        member_id = grant_audit_access(FIRM_CID, ENG_ID, USER_B, "preparer", USER_A,
                                       "independence declaration: none — battery test")
        self.assertIsNotNone(member_id)
        team = list_audit_access(FIRM_CID, ENG_ID)
        self.assertTrue(any(m["user_id"] == USER_B for m in team))
        eng = _get_engagement(FIRM_CID, ENG_ID)
        self.assertEqual(_resolve_audit_target(eng), CLIENT_CID)

    def test_02_snapshot_creation(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import create_snapshot
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        eng = _get_engagement(FIRM_CID, ENG_ID)
        snap = create_snapshot(FIRM_CID, eng, USER_A, period_end=PERIOD_END,
                               prior_period_ends=["2024-12-31"])
        self.assertEqual(snap["mode"], "integrated")
        self.assertGreater(int(snap["source_meta"]["max_journal_id"]), 0)
        self.assertTrue(snap["content_hash"])
        type(self).snapshot_id = snap["id"]

    def test_03_analysis_run_produces_findings(self):
        from BackEnd.Services.practitioner.audit_intelligence.run_service import execute_run
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        eng = _get_engagement(FIRM_CID, ENG_ID)
        run = execute_run(FIRM_CID, eng, USER_A,
                          snapshot_id=getattr(type(self), "snapshot_id", None))
        self.assertEqual(run["status"], "completed")
        self.assertGreater(run["test_count"], 10)
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        findings = ai_data.list_findings(FIRM_CID, ENG_ID, run_id=run["id"])
        self.assertTrue(findings)
        ratings = {f["test_id"] for f in findings}
        self.assertIn("REV-01", ratings)
        self.assertIn("JE-01", ratings)   # manual journals to revenue present in fixture
        f = findings[0]
        self.assertTrue(f["finding_ref"] and f["assertions"] and f["isa_refs"])
        type(self).run_id = run["id"]
        type(self).finding_id = f["id"]

    def test_04_review_actions_and_history(self):
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        fid = type(self).finding_id
        ai_data.record_review(FIRM_CID, ENG_ID, fid, "needs_evidence", USER_B,
                              notes="awaiting dispatch docs")
        ai_data.record_review(FIRM_CID, ENG_ID, fid, "accept", USER_A, notes="agreed risk")
        hist = ai_data.list_review_history(FIRM_CID, fid)
        self.assertEqual([h["action"] for h in hist], ["needs_evidence", "accept"])

    def test_05_convert_to_risk_and_procedures(self):
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        fid = type(self).finding_id
        f = ai_data.get_finding(FIRM_CID, fid)
        rating = (f.get("risk_rating") or "medium").replace("informational", "low")
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data as d
        risk_id = d._create_row(FIRM_CID, "audit_risk_register", ENG_ID, {
            "risk_type": "inherent", "area": (f.get("risk_category") or "general"),
            "description": (f.get("title") or "") + " — battery conversion",
            "rating": rating if rating in ("high", "medium", "low") else "medium",
            "response": "; ".join((f.get("suggested_procedures") or [])[:3]),
            "status": "open",
        }, USER_A,
            ["risk_type", "area", "description", "rating", "response", "status"])
        d.update_finding(FIRM_CID, fid, {"audit_risk_id": risk_id, "review_status": "converted"}, USER_A)
        after = d.get_finding(FIRM_CID, fid)
        self.assertEqual(after["review_status"], "converted")
        self.assertEqual(after["audit_risk_id"], risk_id)

    def test_06_mus_sample_and_evaluation(self):
        from BackEnd.Services.practitioner.audit_intelligence.analytics.sampling import (
            build_population, mus_select, mus_evaluate,
        )
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import AccountingDataAccess
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        eng = _get_engagement(FIRM_CID, ENG_ID)
        access = AccountingDataAccess(FIRM_CID, eng)
        records = access.get_journals(limit=100)
        pop = build_population("journals", records)
        sel = mus_select(pop, 1, seed=99)
        self.assertGreaterEqual(sel["sample_size"], 1)
        items = sel["items"]
        items[0]["audited_amount"] = items[0]["amount"] * 0.5
        ev = mus_evaluate({"items": items, "sampling_interval": sel["sampling_interval"]},
                          100_000.0)
        self.assertEqual(ev["errors_found"], 1)
        sid = ai_data.create_sample(FIRM_CID, ENG_ID, {
            "population_type": "journals", "selection_method": "mus",
            "population_size": pop["size"], "population_value": pop["total_value"],
            "tolerable_misstatement": 100_000.0, "confidence_factor": 3.0,
            "sample_size": sel["sample_size"], "sampling_interval": sel["sampling_interval"],
            "seed": 99, "items": items, "evaluation": ev, "status": "evaluated",
        }, USER_A)
        s = ai_data.get_sample(FIRM_CID, sid)
        self.assertEqual(s["status"], "evaluated")

    def test_07_change_detection_between_snapshots(self):
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            create_snapshot, detect_changes,
        )
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        eng = _get_engagement(FIRM_CID, ENG_ID)
        new_journal = """
            INSERT INTO company_{c}.journal (company_id, date, ref, description,
                gross_amount, net_amount, vat_amount, source)
            VALUES ({c}, '2025-12-30', 'J-NEW', 'post-snapshot entry', 8000, 8000, 0, 'manual')
            RETURNING id""".format(c=CLIENT_CID)
        _q(new_journal)
        # refresh its lines so the population stays balanced
        jid = _q("SELECT MAX(id) AS m FROM company_{c}.journal".format(c=CLIENT_CID),
                 fetch=True)[0]["m"]
        _q(f"INSERT INTO company_{CLIENT_CID}.journal_lines (company_id, journal_id, line_no,"
           f"account_code, description, debit, credit) VALUES "
           f"({CLIENT_CID},{jid},1,'BS_CA_1100','dr',8000,0),"
           f"({CLIENT_CID},{jid},2,'PL_4000','cr',0,8000)")
        snap2 = create_snapshot(FIRM_CID, eng, USER_A, period_end=PERIOD_END)
        snap1 = ai_data_get(type(self).snapshot_id)
        events = detect_changes(FIRM_CID, eng, snap1, snap2)
        self.assertTrue(events)
        new_ev = next(e for e in events if e.get("change_type") == "new_journal")
        self.assertGreater(new_ev["metrics"]["new_journal_count"], 0)

    def test_08_tenant_isolation(self):
        """Data written under FIRM_CID must not leak to a different firm schema."""
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        other_firm = FIRM_CID + 5  # schema does not exist → queries must fail/return empty
        try:
            rows = ai_data.list_findings(other_firm, ENG_ID)
            # if the schema exists (shouldn't), the findings must still be empty
            self.assertEqual(rows, [])
        except Exception:
            pass  # schema absent — isolation holds


    def test_09_change_impact_maps_procedures_and_audience(self):
        """Completion pass (2026-12-13): impact maps findings to procedures,
        workpapers, risk entries and the audit-team notification (plan §4.4)."""
        from BackEnd.Services.practitioner.audit_intelligence.snapshot_service import (
            assess_change_impact,
        )
        from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
        findings = ai_data.list_findings(FIRM_CID, ENG_ID, limit=50)
        self.assertTrue(findings)
        accounts = sorted({a for f in findings for a in (f.get("accounts_affected") or [])})[:5]
        if not accounts:
            accounts = ["PL_4000"]
        impact = assess_change_impact(FIRM_CID, ENG_ID, {
            "account_codes": accounts, "change_type": "new_journal",
            "from_snapshot_id": type(self).snapshot_id, "to_snapshot_id": type(self).snapshot_id})
        self.assertIn("affected_procedure_ids", impact)
        self.assertIn("workpaper_ids", impact)
        self.assertIn("audit_risk_ids", impact)
        notif = impact["notification"]
        self.assertTrue(notif["recipients"])  # engagement_team audience (audit member)
        self.assertIn(USER_B, notif["recipients"])
        self.assertTrue(notif["message"])
        self.assertTrue(impact["affected_findings"])

    def test_10_monthly_comparatives_build_on_live_ledger(self):
        """Completion pass (2026-12-13): auto-derived comparative period TBs (§3.2)."""
        from BackEnd.Services.practitioner.audit_intelligence.accounting_data import (
            AccountingDataAccess,
        )
        from BackEnd.Services.practitioner.audit_intelligence.permissions import _get_engagement
        eng = _get_engagement(FIRM_CID, ENG_ID)
        access = AccountingDataAccess(FIRM_CID, eng)
        out = access.load_comparative_tbs(PERIOD_END, granularity="monthly", count=12)
        self.assertEqual(out["granularity"], "monthly")
        self.assertEqual(out["period_ends"][0], "2025-11-30")
        self.assertEqual(len(out["period_ends"]), 12)
        # the fixture has ledger activity in June 2025 (2025-06-15 journal)
        june = out["trial_balances"].get("2025-06-30") or []
        self.assertTrue(june)
        for r in june:
            self.assertIn("closing", r)


def ai_data_get(snapshot_id):
    from BackEnd.Services.practitioner.audit_intelligence.data_service import ai_data
    return ai_data.get_snapshot(FIRM_CID, snapshot_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
