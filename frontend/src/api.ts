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
}

export interface LoginResponse {
  access_token: string;
  token_type: "bearer";
  expires_at: string;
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

async function requestJson<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PATCH";
    token?: string | null;
    body?: unknown;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    method: options.method ?? "GET",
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

export async function fetchMe(token: string): Promise<AuthenticatedUser> {
  return requestJson<AuthenticatedUser>("/auth/me", { token });
}

export async function logoutRequest(token: string): Promise<{ revoked: boolean }> {
  return requestJson<{ revoked: boolean }>("/auth/logout", {
    method: "POST",
    token,
  });
}

export async function fetchAgencySummary(token: string): Promise<AgencySummary> {
  return requestJson<AgencySummary>("/agencies/me/summary", { token });
}

export async function fetchShifts(
  token: string,
  limit = 5,
): Promise<PaginatedResponse<ShiftItem>> {
  return requestJson<PaginatedResponse<ShiftItem>>(`/shifts?limit=${limit}&offset=0`, { token });
}
