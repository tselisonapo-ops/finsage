# BackEnd/Services/commerce/connectors/takealot/__init__.py
"""
Takealot marketplace connector — the first FinSage Commerce marketplace
connector (spec: Takealot Marketplace Connector Implementation).

Layout (spec §5):

    client.py       shared HTTP client for both documented surfaces
    auth.py         credential verification + seller identity
    seller.py       seller information (identity from documented data)
    offers.py       offers read + documented writes + batches
    sales.py        view sales / sales orders / summary / invoices
    transactions.py documented-field classification (fees pending
                    provider documentation)
    balances.py     derived snapshots (no documented balance endpoint)
    shipments.py    GATED — paths unconfirmed
    returns.py      GATED — paths unconfirmed
    facilities.py   GATED — paths unconfirmed
    mappings.py     documented-field → canonical mappings
    exceptions.py   typed error hierarchy (retryable vs fatal)
    sync.py         per-module sync coordinator

Multi-tenant: one client/adapter instance per connection; credentials
come decrypted from the vault ONLY inside this package's callers
(sync runner / routes) and never reach logs or the browser.
"""

from BackEnd.Services.commerce.connectors.takealot.client import (
    TakealotClient, SELLER_API_BASE, MARKETPLACE_API_BASE, SELLER_API_VERSION,
)
from BackEnd.Services.commerce.connectors.takealot.auth import verify_connection
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotError, TakealotAuthError, TakealotRateLimitedError,
    TakealotServerError, TakealotNetworkError, TakealotBadResponseError,
    TakealotUnsupportedError,
)
from BackEnd.Services.commerce.connectors.takealot.sync import TakealotSync

__all__ = [
    "TakealotClient", "TakealotSync", "verify_connection",
    "SELLER_API_BASE", "MARKETPLACE_API_BASE", "SELLER_API_VERSION",
    "TakealotError", "TakealotAuthError", "TakealotRateLimitedError",
    "TakealotServerError", "TakealotNetworkError", "TakealotBadResponseError",
    "TakealotUnsupportedError",
]
