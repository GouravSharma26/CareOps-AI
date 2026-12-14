import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("App authentication shell", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders the login screen when unauthenticated", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "CareOps AI" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
  });

  it("authenticates against the API, displays agency counts, and signs out", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/login")) {
        return jsonResponse({
          access_token: "test-jwt-token",
          token_type: "bearer",
          expires_at: "2026-12-15T00:00:00Z",
          user: {
            id: "11111111-1111-1111-1111-111111111111",
            agency_id: "22222222-2222-2222-2222-222222222222",
            agency_name: "Northstar Home Care",
            agency_slug: "northstar-home-care",
            email: "coordinator@northstar.synthetic",
            display_name: "Alex Morgan",
            role: "coordinator",
            status: "active",
            session_id: "33333333-3333-3333-3333-333333333333",
          },
        });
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
          counts: {
            clients: 2,
            caregivers: 16,
            shifts: 20,
            events: 4,
          },
        });
      }
      if (url.includes("/shifts?")) {
        return jsonResponse({
          items: [
            {
              id: "44444444-4444-4444-4444-444444444444",
              external_ref: "SHF-1001",
              start_at: "2026-12-15T14:00:00Z",
              end_at: "2026-12-15T18:00:00Z",
              service_region: "North",
              status: "assigned",
              urgency: "high",
              version: 1,
            },
          ],
          pagination: { total: 20, limit: 5, offset: 0 },
        });
      }
      if (url.endsWith("/auth/logout")) {
        return jsonResponse({ revoked: true, session_id: "33333333-3333-3333-3333-333333333333" });
      }
      return jsonResponse({ error: { code: "NOT_FOUND", message: "Unknown endpoint" } }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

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
    expect(screen.getByTestId("count-shifts")).toHaveTextContent("20");
    expect(screen.getByTestId("count-clients")).toHaveTextContent("2");
    expect(screen.getByTestId("count-events")).toHaveTextContent("4");
    expect(screen.getByText("SHF-1001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Operator Sign In" })).toBeInTheDocument();
    });
    expect(window.sessionStorage.getItem("careops_access_token")).toBeNull();
  });

  it("handles invalid login and expired stored sessions cleanly", async () => {
    window.sessionStorage.setItem("careops_access_token", "expired-token");
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me") || url.endsWith("/agencies/me/summary")) {
        return jsonResponse(
          { error: { code: "UNAUTHORIZED", message: "Access token has expired" } },
          401,
        );
      }
      if (url.endsWith("/auth/login")) {
        return jsonResponse(
          { error: { code: "UNAUTHORIZED", message: "Invalid email or password" } },
          401,
        );
      }
      return jsonResponse({ items: [], pagination: { total: 0, limit: 5, offset: 0 } });
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Session expired or unauthorized");
    });
    expect(window.sessionStorage.getItem("careops_access_token")).toBeNull();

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
