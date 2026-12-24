# BackEnd/Services/commerce/connectors/takealot/balances.py
"""
Seller balances module (spec §5 balances.py).

Takealot publishes NO balance or payout-statement endpoint in either
documented surface. Per spec §5 ("Do not assume balances are equivalent
to detailed payout statements") this module:

  * raises TakealotUnsupportedError for provider balance fetches; and
  * offers derive_local_snapshot() — a FinSage-side balance view computed
    ONLY from already-imported, reconciled commerce data (net of the
    expected-fee engine), clearly labelled "derived, not provider-
    reported" wherever it is surfaced.

Reconciliation support therefore comes from the existing settlement
reconciliation workflow, not from a fabricated Takealot balance feed.
"""

from __future__ import annotations

from BackEnd.Services.commerce.connectors.takealot.client import TakealotClient
from BackEnd.Services.commerce.connectors.takealot.exceptions import (
    TakealotUnsupportedError,
)


class TakealotBalances:
    def __init__(self, client: TakealotClient):
        self.client = client

    def fetch_provider_balance(self) -> dict:
        """NOT AVAILABLE — Takealot documents no balance endpoint."""
        raise TakealotUnsupportedError(
            "Takealot does not publish a seller balance endpoint; balances "
            "are derived from imported data only.")

    def derive_local_snapshot(self, *, gross: float, fees_expected: float,
                              refunds: float = 0.0) -> dict:
        """FinSage-derived balance snapshot (clearly labelled)."""
        net = round(float(gross) - float(fees_expected) - float(refunds or 0.0), 2)
        return {
            "source": "derived",             # NOT provider-reported
            "gross_sales": round(float(gross), 2),
            "expected_fees": round(float(fees_expected), 2),
            "refunds": round(float(refunds or 0.0), 2),
            "net_derived": net,
            "note": "Derived from imported Takealot sales and FinSage's "
                    "expected-fee engine — Takealot publishes no balance API.",
        }
