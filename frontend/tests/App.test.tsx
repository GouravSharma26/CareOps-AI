import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("App cookie & CSRF authentication shell", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders the login screen when /auth/me returns 401 without storing tokens", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      expect(init?.credentials).toBe("include");
      if (url.endsWith("/auth/me")) {
        return jsonResponse({ error: { code: "UNAUTHORIZED", message: "Auth required" } }, 401);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(window.sessionStorage.length).toBe(0);
    expect(window.localStorage.length).toBe(0);
  });

  it("completes login -> reload session/CSRF recovery -> CSRF mutation -> logout -> rejected replay", async () => {
    let cookieSessionActive = false;
    let activeCsrf = "";
    let shiftUrgency = "high";
    let shiftVersion = 1;

    const shiftId = "44444444-4444-4444-4444-444444444444";
    const userPayload = (csrfToken: string) => ({
      id: "11111111-1111-1111-1111-111111111111",
      agency_id: "22222222-2222-2222-2222-222222222222",
      agency_name: "Northstar Home Care",
      agency_slug: "northstar-home-care",
      email: "coordinator@northstar.synthetic",
      display_name: "Alex Morgan",
      role: "coordinator" as const,
      status: "active",
      session_id: "33333333-3333-3333-3333-333333333333",
      csrf_token: csrfToken,
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      expect(init?.credentials).toBe("include");

      if (url.endsWith("/auth/login")) {
        cookieSessionActive = true;
        activeCsrf = "csrf-hmac-session-bound-token";
        // Browser login response deliberately omits raw access_token JWT
        return jsonResponse({
          token_type: "bearer",
          expires_at: "2026-12-15T00:00:00Z",
          csrf_token: activeCsrf,
          user: userPayload(activeCsrf),
        });
      }

      if (url.endsWith("/auth/me")) {
        if (!cookieSessionActive) {
          return jsonResponse(
            { error: { code: "UNAUTHORIZED", message: "Session revoked or absent" } },
            401,
          );
        }
        return jsonResponse(userPayload(activeCsrf));
      }

      if (url.endsWith("/agencies/me/summary")) {
        if (!cookieSessionActive) {
          return jsonResponse({ error: { code: "UNAUTHORIZED", message: "Unauthorized" } }, 401);
        }
        return jsonResponse({
          agency: {
            id: "22222222-2222-2222-2222-222222222222",
            slug: "northstar-home-care",
            name: "Northstar Home Care",
            timezone: "America/New_York",
            status: "active",
          },
          counts: { clients: 2, caregivers: 16, shifts: 20, events: 4 },
        });
      }

      if (url.includes("/shifts?")) {
        return jsonResponse({
          items: [
            {
              id: shiftId,
              external_ref: "SHF-1001",
              start_at: "2026-12-15T14:00:00Z",
              end_at: "2026-12-15T18:00:00Z",
              service_region: "North",
              status: "assigned",
              urgency: shiftUrgency,
              version: shiftVersion,
            },
          ],
          pagination: { total: 20, limit: 5, offset: 0 },
        });
      }

      if (url.endsWith(`/shifts/${shiftId}`) && init?.method === "PATCH") {
        const headers = init.headers as Record<string, string>;
        if (!cookieSessionActive) {
          return jsonResponse({ error: { code: "UNAUTHORIZED", message: "Revoked" } }, 401);
        }
        if (headers["X-CSRF-Token"] !== activeCsrf) {
          return jsonResponse({ error: { code: "FORBIDDEN", message: "Bad CSRF" } }, 403);
        }
        shiftUrgency = "critical";
        shiftVersion += 1;
        return jsonResponse({
          id: shiftId,
          external_ref: "SHF-1001",
          start_at: "2026-12-15T14:00:00Z",
          end_at: "2026-12-15T18:00:00Z",
          service_region: "North",
          status: "assigned",
          urgency: shiftUrgency,
          version: shiftVersion,
        });
      }

      if (url.endsWith("/auth/logout")) {
        const headers = init?.headers as Record<string, string>;
        expect(headers["X-CSRF-Token"]).toBe(activeCsrf);
        cookieSessionActive = false;
        activeCsrf = "";
        return jsonResponse({ revoked: true, session_id: "33333333-3333-3333-3333-333333333333" });
      }

      return jsonResponse({ error: { code: "NOT_FOUND", message: "Unknown endpoint" } }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Initial unauthenticated load -> Login form
    const firstRender = render(<App />);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    });

    // 2. Login -> Authenticated state (no tokens persisted in web storage)
    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "coordinator@northstar.synthetic" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "SyntheticStrongPass123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByTestId("agency-name")).toHaveTextContent("Northstar Home Care");
    });
    expect(screen.getByTestId("user-role")).toHaveTextContent("Coordinator");
    expect(screen.getByTestId("count-caregivers")).toHaveTextContent("16");
    expect(window.sessionStorage.length).toBe(0);
    expect(window.localStorage.length).toBe(0);

    // 3. Full page reload (unmount wipes all React memory; remount restores session + CSRF via /auth/me)
    firstRender.unmount();
    const secondRender = render(<App />);
    await waitFor(() => {
      expect(screen.getByTestId("agency-name")).toHaveTextContent("Northstar Home Care");
    });
    expect(screen.getByText("high")).toBeInTheDocument();
    expect(window.sessionStorage.length).toBe(0);
    expect(window.localStorage.length).toBe(0);

    // 4. Perform CSRF-protected mutation using recovered in-memory CSRF token
    fireEvent.click(screen.getByRole("button", { name: "Escalate" }));
    await waitFor(() => {
      expect(screen.getByText("critical")).toBeInTheDocument();
    });

    // 5. Logout invalidates session & CSRF token
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    });

    // 6. Reload / replay attempt after logout is rejected (401 -> stays on login screen)
    secondRender.unmount();
    render(<App />);
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    });
    expect(screen.queryByTestId("agency-name")).not.toBeInTheDocument();
  });

  it("handles expired sessions during refresh and renders login failures", async () => {
    let authed = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        if (authed) {
          return jsonResponse({
            id: "11111111-1111-1111-1111-111111111111",
            agency_id: "22222222-2222-2222-2222-222222222222",
            agency_name: "Northstar Home Care",
            agency_slug: "northstar-home-care",
            email: "coordinator@northstar.synthetic",
            display_name: "Alex Morgan",
            role: "coordinator",
            status: "active",
            session_id: "33333333-3333-3333-3333-333333333333",
            csrf_token: "csrf-initial",
          });
        }
        return jsonResponse(
          { error: { code: "UNAUTHORIZED", message: "Session has been revoked" } },
          401,
        );
      }
      if (url.endsWith("/agencies/me/summary")) {
        return jsonResponse({
          agency: {
            id: "22222222-2222-2222-2222-222222222222",
            slug: "northstar-home-care",
            name: "Northstar Home Care",
            timezone: "America/New_York",
            status: "active",
          },
          counts: { clients: 1, caregivers: 2, shifts: 3, events: 4 },
        });
      }
      if (url.includes("/shifts?")) {
        return jsonResponse({ items: [], pagination: { total: 0, limit: 5, offset: 0 } });
      }
      if (url.endsWith("/auth/login")) {
        return jsonResponse(
          { error: { code: "UNAUTHORIZED", message: "Invalid email or password" } },
          401,
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId("agency-name")).toHaveTextContent("Northstar Home Care");
    });

    authed = false;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Session expired or unauthorized");
    });

    fireEvent.change(screen.getByLabelText("Email"), {
      target: { value: "wrong@northstar.synthetic" },
    });
    fireEvent.change(screen.getByLabelText("Password"), {
      target: { value: "WrongPass1234" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Invalid email or password");
    });
  });
});
