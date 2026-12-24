/**
 * config.js — Commerce app context helpers.
 * Mirrors the POS app config.js (getCompanyContext / getCompanyId /
 * getAuthToken) with Commerce-specific naming.
 */

export function getCompanyContext() {
  const sources = [
    window.COMPANY_CONTEXT,
    window.ACTIVE_COMPANY,
    window.CURRENT_COMPANY,
    window.companyContext,
  ];

  for (const src of sources) {
    if (src && typeof src === "object" && src.id) return src;
  }

  // Company metadata is not sensitive — sessionStorage only
  for (const key of ["active_company", "commerce_company"]) {
    try {
      const company = JSON.parse(sessionStorage.getItem(key) || "{}");
      if (company && typeof company === "object" && company.id) return company;
    } catch {}
  }

  return {};
}

export function getCompanyId() {
  const company = getCompanyContext();

  const hashQuery = window.location.hash.split("?")[1] || "";
  const params = new URLSearchParams(hashQuery);

  return Number(
    company?.id ||
      params.get("company_id") ||
      sessionStorage.getItem("active_company_id") ||
      sessionStorage.getItem("company_id") ||
      0
  );
}

export function getAuthToken() {
  if (
    typeof window !== "undefined" &&
    typeof window.getCommerceFsToken === "function"
  ) {
    const token = window.getCommerceFsToken();
    if (token) return token;
  }
  // Legacy fallback during migration
  return sessionStorage.getItem("fs_user_token") || "";
}

/**
 * Retail-only gate. FinSage Commerce is available to RETAIL companies
 * only (Brick & Mortar Retail, E-commerce Retail, Retail & Wholesale).
 * This mirrors companyCanUsePos() in dashboard.js but is intentionally
 * stricter — restaurants, clubs, service and hospitality companies are
 * NOT eligible, only retail.
 */
export function companyIsRetailCommerce(company = getCompanyContext()) {
  const industry = String(company?.industry || "").toLowerCase();
  const subIndustry = String(
    company?.sub_industry || company?.subIndustry || ""
  ).toLowerCase();
  const mode = String(
    company?.industry_profile?.pos_mode || company?.pos_mode || ""
  ).toLowerCase();

  const retailIndustry =
    industry.includes("retail") ||
    industry.includes("e-commerce") ||
    subIndustry.includes("retail") ||
    subIndustry.includes("e-commerce");

  return retailIndustry || mode === "retail";
}

export function getCurrency(company = getCompanyContext()) {
  return company?.currency || "ZAR";
}

export function getApiBase() {
  if (
    window.location.hostname === "localhost" ||
    window.location.hostname === "127.0.0.1"
  ) {
    return "http://localhost:5000";
  }
  return window.location.origin;
}
