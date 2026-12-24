# BackEnd/Services/commerce/connectors/vault.py
"""
Credential vault — secure OAuth/API credential management (spec §Phase 3,
architectural decision §5: "Credentials are stored as vault references
only; raw API keys never touch the DB or the browser").

How it works
------------
  * Secrets are encrypted with Fernet (AES-128-CBC + HMAC) under a master
    key held OUTSIDE the database (env var FINSAGE_VAULT_KEY, or an
    auto-generated key file under the data directory — production mounts
    the company KMS/vault here).
  * The `commerce_channels.credential_vault_ref` column stores ONLY a
    reference (vault://<company>/<uuid>). The encrypted payload lives in
    the vault store; the API layer returns masked previews and presence
    flags, never raw secrets.
  * Rotation writes a new payload under the same ref and updates the
    preview + updated timestamp (both audit-logged by the routes layer).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import uuid

from cryptography.fernet import Fernet, InvalidToken

# ── Master key management ────────────────────────────────────────
# The key + payload store live under the sandbox DATA directory (set
# FINSAGE_SANDBOX_DATA in hosted/cloud environments — writable but
# temporary there). Production mounts the company KMS/vault here.
_SANDBOX_DATA = os.environ.get(
    "FINSAGE_SANDBOX_DATA",
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))),
        "sandbox", "data"),
)
_KEY_FILE = os.path.join(_SANDBOX_DATA, "vault.key")


def _load_master_key() -> bytes:
    env = os.environ.get("FINSAGE_VAULT_KEY")
    if env:
        return env.encode()
    os.makedirs(os.path.dirname(_KEY_FILE), exist_ok=True)
    if os.path.exists(_KEY_FILE):
        with open(_KEY_FILE, "rb") as fh:
            return fh.read().strip()
    key = Fernet.generate_key()
    with open(_KEY_FILE, "wb") as fh:
        fh.write(key)
    os.chmod(_KEY_FILE, 0o600)
    return key


_FERNET = Fernet(_load_master_key())


class CredentialVaultError(Exception):
    pass


def mask_secret(value: str) -> str:
    v = str(value or "")
    if not v:
        return ""
    if len(v) <= 4:
        return "••••"
    tail = v[-4:]
    head = v[:2] if len(v) > 10 else ""
    return f"{head}••••••••{tail}"


def put_credentials(company_id: int, credentials: dict) -> dict:
    """Encrypt a credential payload; returns (vault_ref, preview)."""
    payload = json.dumps({
        "company_id": int(company_id),
        "credentials": {k: str(v or "") for k, v in (credentials or {}).items()},
    }).encode()
    ref = f"vault://company_{int(company_id)}/{uuid.uuid4()}"
    token = _FERNET.encrypt(payload).decode()
    store_ref(ref, token)
    preview = build_preview(credentials)
    return {"vault_ref": ref, "preview": preview}


def store_ref(ref: str, encrypted_token: str) -> None:
    """Persist an encrypted payload under its vault ref (sandbox store)."""
    vault_dir = os.path.join(os.path.dirname(_KEY_FILE), "vault")
    os.makedirs(vault_dir, exist_ok=True)
    name = base64.urlsafe_b64encode(ref.encode()).decode().replace("=", "")
    with open(os.path.join(vault_dir, name), "w") as fh:
        fh.write(encrypted_token)


def get_credentials(vault_ref: str) -> dict:
    """Decrypt and return the credential payload (server-side use ONLY)."""
    if not vault_ref or not vault_ref.startswith("vault://"):
        raise CredentialVaultError("invalid vault reference")
    vault_dir = os.path.join(os.path.dirname(_KEY_FILE), "vault")
    name = base64.urlsafe_b64encode(vault_ref.encode()).decode().replace("=", "")
    path = os.path.join(vault_dir, name)
    if not os.path.exists(path):
        raise CredentialVaultError("credential payload not found")
    with open(path, "r") as fh:
        token = fh.read().strip()
    try:
        payload = json.loads(_FERNET.decrypt(token.encode()).decode())
    except InvalidToken:
        raise CredentialVaultError("credential payload failed to decrypt (key rotation?)")
    return payload.get("credentials") or {}


def build_preview(credentials: dict) -> dict:
    """Masked preview — the ONLY credential representation that reaches
    the browser: field presence + last-4, never the raw value."""
    out = {}
    for key, value in (credentials or {}).items():
        out[key] = {
            "masked": mask_secret(value),
            "set": bool(str(value or "").strip()),
        }
    return out
