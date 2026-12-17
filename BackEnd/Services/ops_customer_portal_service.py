# ============================================================
# BackEnd/Services/ops_customer_portal_service.py
#
# Dedicated persistence layer for the Customer Portal.
#
# Why this file exists
# --------------------
# `db_service.py` is already extremely large. Rather than editing it to
# add a long customer-portal block, the customer-portal persistence is
# encapsulated here as a thin service class — the same pattern used by
# `OpsHRService`.
#
# Single source of truth for persistence
# ---------------------------------------
# ALL database reads/writes go through `db_service` (fetch_one / fetch_all
# / execute_sql / transaction / _conn_cursor / _ops_portal_token_hash).
# This service never opens its own psycopg2 connection pool.
#
# Pattern mirror
# --------------
# The methods here mirror the existing vendor-portal methods on
# db_service:
#
#   db_service.get_ops_vendor_portal_invite(...)
#   db_service.accept_ops_vendor_portal_invite(...)
#   db_service.create_ops_vendor_portal_session(...)
#   db_service.signin_ops_vendor_portal(...)
#
# Customer portal users, invites and sessions are intentionally separate
# from vendor portal users, invites and sessions — they share token
# utilities but never share identities, authorisation rules or URLs.
# ============================================================

from __future__ import annotations

import secrets
import json
import hashlib
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from werkzeug.security import check_password_hash, generate_password_hash

from BackEnd.Services.db_service import db_service


# Default permissions granted to a freshly-invited customer contact.
# These can be narrowed per-contact at invitation time.
DEFAULT_CUSTOMER_PORTAL_PERMISSIONS: Dict[str, bool] = {
    "inquiries.view": True,
    "inquiries.create": True,
    "quotations.view": True,
    "quotations.accept": False,   # accept/reject typically restricted to buyers
    "purchase_orders.view": True,
    "purchase_orders.create": True,
    "invoices.view": True,
    "statements.view": True,
    "profile.view": True,
    "support.create": True,
}


class OpsCustomerPortalService:
    """
    Customer portal persistence service.

    Construction:
        customer_portal_service = OpsCustomerPortalService(db_service)
    """

    SESSION_TTL_SECONDS = 12 * 60 * 60  # 12 hours — matches vendor portal
    INVITE_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days

    def __init__(self, db):
        self.db = db

    # ============================================================
    # Schema bootstrap
    # ============================================================
    def ensure_schema(self, company_id: int) -> None:
        """
        Idempotently create the customer-portal user / invite / session
        tables + customer inquiry table, mirroring the vendor-portal
        pattern. Safe to call on every sign-in / invitation.
        """
        schema = self.db.company_schema(company_id)

        ddl = f"""
        CREATE TABLE IF NOT EXISTS {schema}.ops_customer_portal_users (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            customer_id INT NOT NULL,
            email TEXT NOT NULL,
            first_name TEXT,
            last_name TEXT,
            password_hash TEXT,
            status TEXT NOT NULL DEFAULT 'invited'
                CHECK (status IN ('invited','active','suspended')),
            permissions JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            last_login_at TIMESTAMPTZ,
            failed_login_count INT NOT NULL DEFAULT 0,
            locked_until TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (company_id, email)
        );

        CREATE INDEX IF NOT EXISTS ops_customer_portal_users_customer_idx
            ON {schema}.ops_customer_portal_users(company_id, customer_id);

        CREATE INDEX IF NOT EXISTS ops_customer_portal_users_status_idx
            ON {schema}.ops_customer_portal_users(company_id, status);

        CREATE TABLE IF NOT EXISTS {schema}.ops_customer_portal_invites (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            customer_id INT NOT NULL,
            email TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            role TEXT NOT NULL DEFAULT 'contact'
                CHECK (role IN ('contact','buyer','accounts','manager')),
            permissions JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            expires_at TIMESTAMPTZ NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','accepted','expired','revoked')),
            accepted_at TIMESTAMPTZ,
            accepted_by_portal_user_id BIGINT,
            revoked_at TIMESTAMPTZ,
            revoked_by_user_id INT,
            created_by_user_id INT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS ops_customer_portal_invites_customer_idx
            ON {schema}.ops_customer_portal_invites(company_id, customer_id);

        CREATE INDEX IF NOT EXISTS ops_customer_portal_invites_email_idx
            ON {schema}.ops_customer_portal_invites(company_id, lower(email));

        CREATE TABLE IF NOT EXISTS {schema}.ops_customer_portal_sessions (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            portal_user_id BIGINT NOT NULL
                REFERENCES {schema}.ops_customer_portal_users(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            issued_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            ip_address INET,
            user_agent TEXT
        );

        CREATE INDEX IF NOT EXISTS ops_customer_portal_sessions_user_idx
            ON {schema}.ops_customer_portal_sessions(company_id, portal_user_id);

        CREATE INDEX IF NOT EXISTS ops_customer_portal_sessions_token_idx
            ON {schema}.ops_customer_portal_sessions(token_hash);

        CREATE TABLE IF NOT EXISTS {schema}.ops_customer_inquiries (
            id BIGSERIAL PRIMARY KEY,
            company_id INT NOT NULL,
            customer_id INT NOT NULL,
            portal_user_id BIGINT,
            subject TEXT NOT NULL,
            message TEXT,
            category TEXT NOT NULL DEFAULT 'general'
                CHECK (category IN ('general','product','availability','technical','complaint','purchase_order','support')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open','in_progress','resolved','closed')),
            priority TEXT NOT NULL DEFAULT 'normal'
                CHECK (priority IN ('low','normal','high','urgent')),
            assigned_to_user_id INT,
            resolution_note TEXT,
            resolved_at TIMESTAMPTZ,
            resolved_by_user_id INT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE INDEX IF NOT EXISTS ops_customer_inquiries_customer_idx
            ON {schema}.ops_customer_inquiries(company_id, customer_id, status);

        CREATE INDEX IF NOT EXISTS ops_customer_inquiries_assigned_idx
            ON {schema}.ops_customer_inquiries(company_id, assigned_to_user_id, status);
        """

        with self.db._conn_cursor(ddl=True) as (conn, cur):
            cur.execute(ddl)
            conn.commit()

    # ============================================================
    # Invitations
    # ============================================================

    def create_invite(
        self,
        company_id: int,
        *,
        customer_id: int,
        email: str,
        role: str = "contact",
        permissions: Optional[Dict[str, bool]] = None,
        ttl_seconds: Optional[int] = None,
        created_by_user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Create a customer-portal invitation.

        Returns the raw token (sent to the customer via email) plus the
        invitation row. The token is stored ONLY as a SHA-256 hash — the
        raw token is never persisted.
        """
        company_id = int(company_id)
        customer_id = int(customer_id)
        email = (email or "").strip().lower()
        role = (role or "contact").strip().lower()
        if role not in ("contact", "buyer", "accounts", "manager"):
            role = "contact"

        if not email:
            raise ValueError("Email is required")

        # Verify the customer exists in this company
        schema = self.db.company_schema(company_id)
        customer = self.db.fetch_one(
            f"SELECT id, name FROM {schema}.customers WHERE id=%s AND company_id=%s LIMIT 1",
            (customer_id, company_id),
        )
        if not customer:
            raise ValueError("Customer not found in this company")

        self.ensure_schema(company_id)

        ttl = int(ttl_seconds or self.INVITE_TTL_SECONDS)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl)

        token = secrets.token_urlsafe(48)
        token_hash = self.db._ops_portal_token_hash(token)

        perms = {**DEFAULT_CUSTOMER_PORTAL_PERMISSIONS, **(permissions or {})}

        # Revoke any prior pending invite for the same (company, email)
        self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_invites
            SET status = 'revoked', revoked_at = NOW()
            WHERE company_id = %s AND lower(email) = lower(%s)
              AND status = 'pending'
            """,
            (company_id, email),
        )

        row = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.ops_customer_portal_invites
                (company_id, customer_id, email, token_hash, role,
                 permissions, expires_at, status, created_by_user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s)
            RETURNING *
            """,
            (
                company_id,
                customer_id,
                email,
                token_hash,
                role,
                json.dumps(perms),
                expires_at,
                created_by_user_id,
            ),
        )

        # Audit event
        try:
            self.db.append_ops_event(
                company_id,
                event_type="customer_portal.invite_created",
                module="customer_portal",
                entity_type="customer_invite",
                entity_id=str(row["id"]) if row else None,
                entity_ref=email,
                action="create",
                actor_user_id=created_by_user_id,
                after_json={
                    "customer_id": customer_id,
                    "email": email,
                    "role": role,
                },
            )
        except Exception:
            pass

        return {
            "token": token,
            "invite": dict(row) if row else {},
            "customer_name": customer.get("name"),
        }

    def get_invite_by_token(self, company_id: int, token: str) -> Dict[str, Any]:
        """
        Look up a customer-portal invitation by raw token.
        Raises ValueError if the invite is invalid, expired, or already used.
        """
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)

        token = (token or "").strip()
        if not token:
            raise ValueError("Invitation token is required")

        token_hash = self.db._ops_portal_token_hash(token)
        row = self.db.fetch_one(
            f"""
            SELECT i.*,
                   c.name AS customer_name,
                   comp.name AS company_name,
                   comp.logo_url AS company_logo_url
            FROM {schema}.ops_customer_portal_invites i
            JOIN {schema}.customers c   ON c.id = i.customer_id
            JOIN public.companies comp  ON comp.id = i.company_id
            WHERE i.company_id = %s AND i.token_hash = %s
            LIMIT 1
            """,
            (company_id, token_hash),
        )

        if not row:
            raise ValueError("Customer invitation is invalid.")

        status = (row.get("status") or "").strip().lower()
        if status == "accepted":
            raise ValueError("This invitation has already been used.")
        if status == "revoked":
            raise ValueError("This invitation has been revoked.")
        if status == "expired":
            raise ValueError("This invitation has expired.")

        expires_at = row.get("expires_at")
        if expires_at and expires_at <= datetime.now(timezone.utc):
            self.db.execute_sql(
                f"""
                UPDATE {schema}.ops_customer_portal_invites
                SET status = 'expired'
                WHERE id = %s AND status = 'pending'
                """,
                (row["id"],),
            )
            raise ValueError("Customer invitation has expired.")

        return dict(row)

    def accept_invite(
        self,
        company_id: int,
        *,
        token: str,
        first_name: str,
        last_name: str,
        password: str,
    ) -> Dict[str, Any]:
        """
        Accept a customer-portal invitation: creates the portal user,
        marks the invite accepted, and issues a first session.
        """
        company_id = int(company_id)
        if not password or len(password) < 8:
            raise ValueError("Password must be at least 8 characters")

        first_name = (first_name or "").strip()
        last_name = (last_name or "").strip()
        if not first_name or not last_name:
            raise ValueError("First name and last name are required")

        invite = self.get_invite_by_token(company_id, token)
        schema = self.db.company_schema(company_id)

        password_hash = generate_password_hash(password)

        # Create / update the portal user
        user = self.db.fetch_one(
            f"""
            INSERT INTO {schema}.ops_customer_portal_users
                (company_id, customer_id, email, first_name, last_name,
                 password_hash, status, permissions, last_login_at)
            VALUES (%s, %s, %s, %s, %s, %s, 'active', %s, NOW())
            ON CONFLICT (company_id, email) DO UPDATE
            SET first_name = EXCLUDED.first_name,
                last_name = EXCLUDED.last_name,
                password_hash = EXCLUDED.password_hash,
                status = 'active',
                permissions = EXCLUDED.permissions,
                last_login_at = NOW(),
                updated_at = NOW()
            RETURNING *
            """,
            (
                company_id,
                int(invite["customer_id"]),
                invite["email"],
                first_name,
                last_name,
                password_hash,
                json.dumps(invite.get("permissions") or {}),
            ),
        )

        # Mark invite accepted
        self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_invites
            SET status = 'accepted',
                accepted_at = NOW(),
                accepted_by_portal_user_id = %s
            WHERE id = %s AND status = 'pending'
            """,
            (user["id"], invite["id"]),
        )

        # Issue first session
        session = self.create_session(
            company_id,
            int(user["id"]),
            ip_address=None,
            user_agent=None,
        )

        # Audit event
        try:
            self.db.append_ops_event(
                company_id,
                event_type="customer_portal.invite_accepted",
                module="customer_portal",
                entity_type="customer_portal_user",
                entity_id=str(user["id"]),
                entity_ref=invite["email"],
                action="accept",
                after_json={"customer_id": int(invite["customer_id"])},
            )
        except Exception:
            pass

        return {
            "token": session["token"],
            "expires_in": session["expires_in"],
            "user": {
                "id": int(user["id"]),
                "email": user["email"],
                "first_name": user.get("first_name"),
                "last_name": user.get("last_name"),
                "customer_id": int(user["customer_id"]),
                "permissions": user.get("permissions") or {},
            },
        }

    # ============================================================
    # Sessions
    # ============================================================

    def create_session(
        self,
        company_id: int,
        portal_user_id: int,
        *,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Create a customer-portal session token. The raw token is returned
        to the caller; only the SHA-256 hash is persisted.
        """
        company_id = int(company_id)
        portal_user_id = int(portal_user_id)
        schema = self.db.company_schema(company_id)

        token = secrets.token_urlsafe(48)
        token_hash = self.db._ops_portal_token_hash(token)
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=self.SESSION_TTL_SECONDS)

        self.db.execute_sql(
            f"""
            INSERT INTO {schema}.ops_customer_portal_sessions
                (company_id, portal_user_id, token_hash, expires_at,
                 ip_address, user_agent)
            VALUES (%s, %s, %s, %s, %s::inet, %s)
            """,
            (
                company_id,
                portal_user_id,
                token_hash,
                expires_at,
                ip_address,
                (user_agent or "")[:1000] or None,
            ),
        )

        return {
            "token": token,
            "expires_in": self.SESSION_TTL_SECONDS,
            "expires_at": expires_at.isoformat(),
        }

    def get_session_context(self, company_id: int, token: str) -> Optional[Dict[str, Any]]:
        """
        Resolve a raw Bearer token to the portal user context, or None
        if the session is missing / expired / revoked.

        Used by `require_customer_portal_auth` in `ops_auth.py`.
        """
        company_id = int(company_id)
        token = (token or "").strip()
        if not token:
            return None

        schema = self.db.company_schema(company_id)
        token_hash = self.db._ops_portal_token_hash(token)

        row = self.db.fetch_one(
            f"""
            SELECT
                s.id AS session_id,
                s.expires_at,
                s.revoked_at,
                u.id AS portal_user_id,
                u.customer_id,
                u.email,
                u.first_name,
                u.last_name,
                u.status,
                u.permissions,
                u.company_id
            FROM {schema}.ops_customer_portal_sessions s
            JOIN {schema}.ops_customer_portal_users u
              ON u.id = s.portal_user_id
            WHERE s.token_hash = %s
              AND s.revoked_at IS NULL
              AND s.expires_at > NOW()
              AND u.status = 'active'
            LIMIT 1
            """,
            (token_hash,),
        )

        if not row:
            return None

        return {
            "id": int(row["portal_user_id"]),
            "session_id": int(row["session_id"]),
            "customer_id": int(row["customer_id"]),
            "company_id": int(row["company_id"]),
            "email": row.get("email"),
            "first_name": row.get("first_name"),
            "last_name": row.get("last_name"),
            "permissions": row.get("permissions") or {},
        }

    def revoke_session(self, company_id: int, token: str) -> bool:
        """Revoke a customer-portal session (logout)."""
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        token_hash = self.db._ops_portal_token_hash((token or "").strip())
        if not token_hash:
            return False
        affected = self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_sessions
            SET revoked_at = NOW()
            WHERE token_hash = %s AND revoked_at IS NULL
            """,
            (token_hash,),
        )
        return bool(affected)

    # ============================================================
    # Sign-in
    # ============================================================

    def signin(
        self,
        company_id: int,
        *,
        email: str,
        password: str,
        ip_address: Optional[str] = None,
        user_agent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Verify customer-portal credentials and issue a session.

        Uses werkzeug `check_password_hash` — the same scheme used by the
        vendor portal and FinSage ERP users.
        """
        company_id = int(company_id)
        email = (email or "").strip().lower()
        schema = self.db.company_schema(company_id)

        self.ensure_schema(company_id)

        row = self.db.fetch_one(
            f"""
            SELECT u.*, c.name AS customer_name,
                   c.credit_status, c.on_hold
            FROM {schema}.ops_customer_portal_users u
            JOIN {schema}.customers c ON c.id = u.customer_id
            WHERE u.company_id = %s AND lower(u.email) = lower(%s)
            LIMIT 1
            """,
            (company_id, email),
        )

        if not row or not row.get("password_hash"):
            raise ValueError("Invalid email or password.")

        if (row.get("status") or "").strip().lower() != "active":
            raise ValueError("Customer portal account is not active.")

        # Locked-account check
        locked_until = row.get("locked_until")
        if locked_until and locked_until > datetime.now(timezone.utc):
            raise ValueError("Account is temporarily locked. Try again later.")

        if not check_password_hash(row["password_hash"], password or ""):
            # Increment failed-login count; lock after 5
            new_count = int(row.get("failed_login_count") or 0) + 1
            lock_until = None
            if new_count >= 5:
                lock_until = datetime.now(timezone.utc) + timedelta(minutes=15)
            self.db.execute_sql(
                f"""
                UPDATE {schema}.ops_customer_portal_users
                SET failed_login_count = %s,
                    locked_until = %s,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (new_count, lock_until, row["id"]),
            )
            raise ValueError("Invalid email or password.")

        # Reset failed-login counters + stamp last_login_at
        self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_users
            SET last_login_at = NOW(),
                failed_login_count = 0,
                locked_until = NULL,
                updated_at = NOW()
            WHERE id = %s
            """,
            (row["id"],),
        )

        session = self.create_session(
            company_id,
            int(row["id"]),
            ip_address=ip_address,
            user_agent=user_agent,
        )

        # Audit event
        try:
            self.db.append_ops_event(
                company_id,
                event_type="customer_portal.signin",
                module="customer_portal",
                entity_type="customer_portal_user",
                entity_id=str(row["id"]),
                entity_ref=email,
                action="signin",
                metadata={"ip": ip_address},
            )
        except Exception:
            pass

        return {
            "token": session["token"],
            "expires_in": session["expires_in"],
            "user": {
                "id": int(row["id"]),
                "email": row["email"],
                "first_name": row.get("first_name"),
                "last_name": row.get("last_name"),
                "customer_id": int(row["customer_id"]),
                "customer_name": row.get("customer_name"),
                "permissions": row.get("permissions") or {},
            },
        }

    # ============================================================
    # User administration
    # ============================================================

    def list_portal_users(
        self, company_id: int, *, customer_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        """List customer-portal users for administration (internal OPS use)."""
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        where = ["u.company_id = %s"]
        params: List[Any] = [company_id]
        if customer_id:
            where.append("u.customer_id = %s")
            params.append(int(customer_id))

        return self.db.fetch_all(
            f"""
            SELECT u.id, u.customer_id, u.email, u.first_name, u.last_name,
                   u.status, u.permissions, u.last_login_at, u.created_at,
                   c.name AS customer_name
            FROM {schema}.ops_customer_portal_users u
            JOIN {schema}.customers c ON c.id = u.customer_id
            WHERE {" AND ".join(where)}
            ORDER BY c.name, u.email
            """,
            tuple(params),
        ) or []

    def suspend_user(self, company_id: int, portal_user_id: int) -> bool:
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        affected = self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_users
            SET status = 'suspended', updated_at = NOW()
            WHERE id = %s AND company_id = %s
            """,
            (int(portal_user_id), company_id),
        )
        # Revoke all active sessions
        if affected:
            self.db.execute_sql(
                f"""
                UPDATE {schema}.ops_customer_portal_sessions
                SET revoked_at = NOW()
                WHERE portal_user_id = %s AND revoked_at IS NULL
                """,
                (int(portal_user_id),),
            )
        return bool(affected)

    def reactivate_user(self, company_id: int, portal_user_id: int) -> bool:
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        affected = self.db.execute_sql(
            f"""
            UPDATE {schema}.ops_customer_portal_users
            SET status = 'active', updated_at = NOW()
            WHERE id = %s AND company_id = %s
            """,
            (int(portal_user_id), company_id),
        )
        return bool(affected)

    def update_permissions(
        self,
        company_id: int,
        portal_user_id: int,
        permissions: Dict[str, bool],
    ) -> Dict[str, Any]:
        company_id = int(company_id)
        schema = self.db.company_schema(company_id)
        row = self.db.fetch_one(
            f"""
            UPDATE {schema}.ops_customer_portal_users
            SET permissions = %s::jsonb, updated_at = NOW()
            WHERE id = %s AND company_id = %s
            RETURNING id, email, permissions
            """,
            (json.dumps(permissions or {}), int(portal_user_id), company_id),
        )
        return dict(row) if row else {}


# ============================================================
# Module-level singleton — mirrors the db_service pattern
# ============================================================

customer_portal_service = OpsCustomerPortalService(db_service)
