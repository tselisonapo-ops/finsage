
// frontEnd/control-app/src/api/authHeader.ts

export type AuthHeader = Record<string, string>;

declare global {
  interface Window {
    getToken?: () => string;
    __setWizardToken?: (token: string) => void;
    __clearWizardToken?: () => void;
  }
}

// In-memory access token.
let _accessToken = "";

export function setToken(token: string): void {
  _accessToken = typeof token === "string" ? token : "";
}

export function clearToken(): void {
  _accessToken = "";
}

export function getToken(): string {
  // 1. Local in-memory token.
  if (_accessToken) return _accessToken;

  // 2. Parent dashboard token, if accessible.
  if (typeof window !== "undefined") {
    const parentToken = window.getToken?.();

    if (parentToken) return parentToken;
  }

  // 3. Temporary legacy fallback.
  if (typeof window !== "undefined") {
    return sessionStorage.getItem("fs_user_token") || "";
  }

  return "";
}

export function AUTH_HEADER(): AuthHeader {
  const token = getToken();

  if (!token) {
    throw new Error(
      "No auth token available. The session may have expired — please reload the parent page."
    );
  }

  return {
    Authorization: `Bearer ${token}`,
  };
}

// Expose typed setters for the parent dashboard.
if (typeof window !== "undefined") {
  window.__setWizardToken = setToken;
  window.__clearWizardToken = clearToken;
}
