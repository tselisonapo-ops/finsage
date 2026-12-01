
// frontEnd/control-app/src/api/apiFetch.ts

import { AUTH_HEADER, getToken } from "./authHeader";

const IS_LOCAL =
  window.location.hostname === "localhost" ||
  window.location.hostname === "127.0.0.1";

const BASE_URL = IS_LOCAL
  ? "http://localhost:5000"
  : window.location.origin;

// ── Error message extraction ──────────────────────────────────

function getErrorMessage(data: unknown, status: number): string {
  if (typeof data === "string" && data) {
    return data;
  }

  if (typeof data === "object" && data !== null) {
    if ("error" in data && typeof data.error === "string") {
      return data.error;
    }

    if ("message" in data && typeof data.message === "string") {
      return data.message;
    }

    if ("detail" in data && typeof data.detail === "string") {
      return data.detail;
    }
  }

  return `HTTP ${status}`;
}

// ── Main API fetch ────────────────────────────────────────────

export async function apiFetch(
  path: string,
  options: RequestInit = {}
): Promise<unknown> {
  const url = /^https?:\/\//i.test(path)
    ? path
    : `${BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const headers = new Headers(options.headers);

  if (
    typeof options.body === "string" &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  const token = getToken();

  if (!token) {
    throw new Error(
      "No authentication token available. Please wait for the dashboard to initialize your session."
    );
  }

  const auth = AUTH_HEADER();

  Object.entries(auth).forEach(([key, value]) => {
    headers.set(key, value);
  });

  const res = await fetch(url, {
    ...options,
    headers,
    credentials: "include",
  });

  // The dashboard owns token refresh.
  // Never independently call /api/auth/refresh here.
  if (res.status === 401) {
    throw new Error(
      "Authentication expired or was rejected. The dashboard must refresh the session before retrying."
    );
  }

  // ── Parse response ─────────────────────────────────────────

  const contentType = res.headers.get("Content-Type") || "";

  const data: unknown = contentType.includes("application/json")
    ? await res.json().catch((): unknown => ({}))
    : await res.text().catch(() => "");

  if (!res.ok) {
    const error = new Error(
      getErrorMessage(data, res.status)
    );

    Object.assign(error, {
      status: res.status,
      data,
    });

    throw error;
  }

  return data;
}
