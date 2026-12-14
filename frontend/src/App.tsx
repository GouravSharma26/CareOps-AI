import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  AgencySummary,
  ApiError,
  AuthenticatedUser,
  ShiftItem,
  fetchAgencySummary,
  fetchMe,
  fetchShifts,
  loginRequest,
  logoutRequest,
  updateShiftUrgency,
} from "./api";

const ROLE_LABELS: Record<AuthenticatedUser["role"], string> = {
  admin: "Agency Administrator",
  coordinator: "Coordinator",
  researcher: "Researcher",
};

export function App() {
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [summary, setSummary] = useState<AgencySummary | null>(null);
  const [shifts, setShifts] = useState<ShiftItem[]>([]);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState<boolean>(true);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const wasAuthenticatedRef = useRef(false);

  const clearAuthenticatedState = useCallback((message?: string) => {
    wasAuthenticatedRef.current = false;
    setUser(null);
    setCsrfToken(null);
    setSummary(null);
    setShifts([]);
    if (message !== undefined) {
      setErrorMessage(message);
    }
  }, []);

  const loadAuthenticatedWorkspace = useCallback(
    async (notifyOnUnauthorized: boolean) => {
      setLoading(true);
      try {
        const me = await fetchMe();
        const [agencySummary, shiftList] = await Promise.all([
          fetchAgencySummary(),
          fetchShifts(5),
        ]);
        wasAuthenticatedRef.current = true;
        setUser(me);
        setCsrfToken(me.csrf_token ?? null);
        setSummary(agencySummary);
        setShifts(shiftList.items);
        setErrorMessage(null);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          clearAuthenticatedState(
            notifyOnUnauthorized
              ? "Session expired or unauthorized. Please sign in again."
              : undefined,
          );
        } else {
          setErrorMessage(
            err instanceof Error ? err.message : "Failed to load agency operational data.",
          );
        }
      } finally {
        setLoading(false);
      }
    },
    [clearAuthenticatedState],
  );

  useEffect(() => {
    void loadAuthenticatedWorkspace(false);
  }, [loadAuthenticatedWorkspace]);

  async function handleLoginSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setErrorMessage(null);
    try {
      const result = await loginRequest(email.trim(), password);
      wasAuthenticatedRef.current = true;
      setUser(result.user);
      setCsrfToken(result.csrf_token);
      setPassword("");
      const [agencySummary, shiftList] = await Promise.all([
        fetchAgencySummary(),
        fetchShifts(5),
      ]);
      setSummary(agencySummary);
      setShifts(shiftList.items);
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage(err instanceof Error ? err.message : "Unable to sign in.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleLogout() {
    try {
      await logoutRequest(csrfToken);
    } catch {
      // Clear local session view even if server cookie already expired or was revoked
    }
    clearAuthenticatedState(undefined);
    setErrorMessage(null);
  }

  async function handleEscalateShift(shift: ShiftItem) {
    setErrorMessage(null);
    try {
      const updated = await updateShiftUrgency(shift.id, shift.version, "critical", csrfToken);
      setShifts((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearAuthenticatedState("Session expired or unauthorized. Please sign in again.");
      } else {
        setErrorMessage(err instanceof Error ? err.message : "Failed to update shift urgency.");
      }
    }
  }

  return (
    <main
      style={{
        fontFamily: "system-ui, -apple-system, sans-serif",
        padding: "2rem",
        maxWidth: "56rem",
        margin: "0 auto",
        color: "#0f172a",
      }}
    >
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          borderBottom: "1px solid #cbd5e1",
          paddingBottom: "1rem",
          marginBottom: "1.5rem",
        }}
      >
        <div>
          <h1 style={{ margin: 0, fontSize: "1.75rem" }}>CareOps AI</h1>
          <p style={{ margin: "0.25rem 0 0", color: "#475569", fontSize: "0.95rem" }}>
            Home-care shift recovery operations shell (synthetic data &amp; simulator mode)
          </p>
        </div>
        {user ? (
          <button
            type="button"
            onClick={() => void handleLogout()}
            style={{
              padding: "0.5rem 1rem",
              borderRadius: "6px",
              border: "1px solid #cbd5e1",
              background: "#fff",
              cursor: "pointer",
              fontWeight: 600,
            }}
          >
            Sign out
          </button>
        ) : null}
      </header>

      {errorMessage ? (
        <div
          role="alert"
          style={{
            background: "#fef2f2",
            border: "1px solid #fecaca",
            color: "#991b1b",
            padding: "0.75rem 1rem",
            borderRadius: "6px",
            marginBottom: "1.25rem",
          }}
        >
          {errorMessage}
        </div>
      ) : null}

      {loading ? (
        <p data-testid="loading-state">Verifying active session...</p>
      ) : !user ? (
        <section
          aria-label="Sign in"
          style={{
            border: "1px solid #e2e8f0",
            borderRadius: "8px",
            padding: "1.5rem",
            maxWidth: "28rem",
            background: "#f8fafc",
          }}
        >
          <h2 style={{ marginTop: 0, fontSize: "1.25rem" }}>Operator Sign In</h2>
          <p style={{ color: "#475569", fontSize: "0.9rem" }}>
            Sign in with your agency account provisioned via the bootstrap-admin or user
            management flow.
          </p>
          <form onSubmit={(event) => void handleLoginSubmit(event)}>
            <div style={{ marginBottom: "1rem" }}>
              <label
                htmlFor="login-email"
                style={{ display: "block", fontWeight: 600, marginBottom: "0.35rem" }}
              >
                Email
              </label>
              <input
                id="login-email"
                type="email"
                required
                autoComplete="username"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                placeholder="coordinator@northstar.synthetic"
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  padding: "0.55rem 0.7rem",
                  borderRadius: "6px",
                  border: "1px solid #cbd5e1",
                }}
              />
            </div>

            <div style={{ marginBottom: "1.25rem" }}>
              <label
                htmlFor="login-password"
                style={{ display: "block", fontWeight: 600, marginBottom: "0.35rem" }}
              >
                Password
              </label>
              <input
                id="login-password"
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                style={{
                  width: "100%",
                  boxSizing: "border-box",
                  padding: "0.55rem 0.7rem",
                  borderRadius: "6px",
                  border: "1px solid #cbd5e1",
                }}
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              style={{
                padding: "0.6rem 1.2rem",
                borderRadius: "6px",
                border: "none",
                background: "#0f172a",
                color: "#fff",
                fontWeight: 600,
                cursor: submitting ? "wait" : "pointer",
              }}
            >
              {submitting ? "Signing in..." : "Sign in"}
            </button>
          </form>
        </section>
      ) : (
        <section aria-label="Authenticated agency shell">
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(14rem, 1fr))",
              gap: "1rem",
              marginBottom: "1.5rem",
            }}
          >
            <div style={cardStyle}>
              <div style={labelStyle}>AGENCY</div>
              <div data-testid="agency-name" style={{ fontSize: "1.1rem", fontWeight: 700 }}>
                {summary?.agency.name ?? user.agency_name}
              </div>
              <div style={{ color: "#64748b", fontSize: "0.85rem" }}>
                {summary?.agency.timezone ?? user.agency_slug}
              </div>
            </div>

            <div style={cardStyle}>
              <div style={labelStyle}>ROLE</div>
              <div data-testid="user-role" style={{ fontSize: "1.1rem", fontWeight: 700 }}>
                {ROLE_LABELS[user.role]}
              </div>
              <div style={{ color: "#64748b", fontSize: "0.85rem" }}>
                {user.display_name} ({user.email})
              </div>
            </div>
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              marginBottom: "0.75rem",
            }}
          >
            <h2 style={{ margin: 0, fontSize: "1.15rem" }}>Operational Records</h2>
            <button
              type="button"
              onClick={() => void loadAuthenticatedWorkspace(wasAuthenticatedRef.current)}
              style={{
                padding: "0.35rem 0.8rem",
                borderRadius: "6px",
                border: "1px solid #cbd5e1",
                background: "#fff",
                cursor: "pointer",
              }}
            >
              Refresh
            </button>
          </div>

          {summary ? (
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(10rem, 1fr))",
                gap: "1rem",
                marginBottom: "1.75rem",
              }}
            >
              <div style={cardStyle}>
                <div data-testid="count-caregivers" style={countStyle}>
                  {summary.counts.caregivers}
                </div>
                <div style={{ color: "#475569" }}>Caregivers</div>
              </div>
              <div style={cardStyle}>
                <div data-testid="count-shifts" style={countStyle}>
                  {summary.counts.shifts}
                </div>
                <div style={{ color: "#475569" }}>Shifts</div>
              </div>
              <div style={cardStyle}>
                <div data-testid="count-clients" style={countStyle}>
                  {summary.counts.clients}
                </div>
                <div style={{ color: "#475569" }}>Clients</div>
              </div>
              <div style={cardStyle}>
                <div data-testid="count-events" style={countStyle}>
                  {summary.counts.events}
                </div>
                <div style={{ color: "#475569" }}>Recorded events</div>
              </div>
            </div>
          ) : null}

          <h3 style={{ marginBottom: "0.5rem", fontSize: "1rem" }}>Recent Scoped Shifts</h3>
          {shifts.length === 0 ? (
            <p style={{ color: "#64748b" }}>No shifts found in this agency scope.</p>
          ) : (
            <table
              style={{
                width: "100%",
                borderCollapse: "collapse",
                fontSize: "0.9rem",
              }}
            >
              <thead>
                <tr style={{ textAlign: "left", borderBottom: "1px solid #cbd5e1" }}>
                  <th style={{ padding: "0.5rem 0.25rem" }}>Reference</th>
                  <th style={{ padding: "0.5rem 0.25rem" }}>Region</th>
                  <th style={{ padding: "0.5rem 0.25rem" }}>Status</th>
                  <th style={{ padding: "0.5rem 0.25rem" }}>Urgency</th>
                  <th style={{ padding: "0.5rem 0.25rem" }}>Action</th>
                </tr>
              </thead>
              <tbody>
                {shifts.map((shift) => (
                  <tr key={shift.id} style={{ borderBottom: "1px solid #e2e8f0" }}>
                    <td style={{ padding: "0.5rem 0.25rem", fontWeight: 600 }}>
                      {shift.external_ref}
                    </td>
                    <td style={{ padding: "0.5rem 0.25rem" }}>{shift.service_region}</td>
                    <td style={{ padding: "0.5rem 0.25rem" }}>{shift.status}</td>
                    <td style={{ padding: "0.5rem 0.25rem" }}>{shift.urgency}</td>
                    <td style={{ padding: "0.5rem 0.25rem" }}>
                      {user.role !== "researcher" &&
                      shift.status !== "archived" &&
                      shift.urgency !== "critical" ? (
                        <button
                          type="button"
                          onClick={() => void handleEscalateShift(shift)}
                          style={{
                            padding: "0.25rem 0.6rem",
                            borderRadius: "4px",
                            border: "1px solid #cbd5e1",
                            background: "#fff",
                            cursor: "pointer",
                            fontSize: "0.8rem",
                          }}
                        >
                          Escalate
                        </button>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </main>
  );
}

const cardStyle = {
  border: "1px solid #e2e8f0",
  borderRadius: "8px",
  padding: "1rem",
  background: "#f8fafc",
};

const labelStyle = {
  fontSize: "0.75rem",
  fontWeight: 700,
  letterSpacing: "0.04em",
  color: "#64748b",
  marginBottom: "0.25rem",
};

const countStyle = {
  fontSize: "1.5rem",
  fontWeight: 700,
};
