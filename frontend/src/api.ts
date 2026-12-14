export interface AuthenticatedUser {
  id: string;
  agency_id: string;
  agency_name: string;
  agency_slug: string;
  email: string;
  display_name: string;
  role: "admin" | "coordinator" | "researcher";
  status: string;
  session_id: string;
  csrf_token?: string | null;
}

export interface LoginResponse {
  token_type: "bearer";
  expires_at: string;
  csrf_token: string;
  user: AuthenticatedUser;
}

export interface AgencyProfile {
  id: string;
  slug: string;
  name: string;
  timezone: string;
  status: string;
}

export interface AgencySummary {
  agency: AgencyProfile;
  counts: {
    clients: number;
    caregivers: number;
    shifts: number;
    events: number;
  };
}

export interface ShiftItem {
  id: string;
  external_ref: string;
  start_at: string;
  end_at: string;
  service_region: string;
  status: string;
  urgency: string;
  version: number;
}

export interface PaginatedResponse<T> {
  items: T[];
  pagination: {
    total: number;
    limit: number;
    offset: number;
  };
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  if (typeof configured === "string" && configured.trim().length > 0) {
    return configured.trim().replace(/\/+$/, "");
  }
  return "/api/v1";
}

function readCsrfCookie(): string | null {
  if (typeof document === "undefined" || !document.cookie) {
    return null;
  }
  for (const part of document.cookie.split(";")) {
    const [rawName, ...rest] = part.trim().split("=");
    if (rawName === "careops_csrf" && rest.length > 0) {
      return decodeURIComponent(rest.join("="));
    }
  }
  return null;
}

async function requestJson<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH";
    csrfToken?: string | null;
    body?: unknown;
  } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (method !== "GET") {
    const resolvedCsrf = options.csrfToken ?? readCsrfCookie();
    if (resolvedCsrf) {
      headers["X-CSRF-Token"] = resolvedCsrf;
    }
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    method,
    credentials: "include",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });

  if (!response.ok) {
    let code = "HTTP_ERROR";
    let message = `Request failed with status ${response.status}`;
    try {
      const parsed = (await response.json()) as {
        error?: { code?: string; message?: string };
      };
      if (parsed.error?.code) {
        code = parsed.error.code;
      }
      if (parsed.error?.message) {
        message = parsed.error.message;
      }
    } catch {
      // Ignore non-JSON error payloads
    }
    throw new ApiError(response.status, code, message);
  }

  return (await response.json()) as T;
}

export async function loginRequest(email: string, password: string): Promise<LoginResponse> {
  return requestJson<LoginResponse>("/auth/login", {
    method: "POST",
    body: { email, password },
  });
}

export async function fetchMe(): Promise<AuthenticatedUser> {
  return requestJson<AuthenticatedUser>("/auth/me");
}

export async function logoutRequest(csrfToken: string | null): Promise<{ revoked: boolean }> {
  return requestJson<{ revoked: boolean }>("/auth/logout", {
    method: "POST",
    csrfToken,
  });
}

export async function fetchAgencySummary(): Promise<AgencySummary> {
  return requestJson<AgencySummary>("/agencies/me/summary");
}

export async function fetchShifts(limit = 5): Promise<PaginatedResponse<ShiftItem>> {
  return requestJson<PaginatedResponse<ShiftItem>>(`/shifts?limit=${limit}&offset=0`);
}

export async function updateShiftUrgency(
  shiftId: string,
  version: number,
  urgency: "high" | "critical",
  csrfToken: string | null,
): Promise<ShiftItem> {
  return requestJson<ShiftItem>(`/shifts/${shiftId}`, {
    method: "PATCH",
    csrfToken,
    body: { version, urgency },
  });
}
