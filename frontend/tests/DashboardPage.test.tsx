import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockHealthyEndpoints(): ReturnType<typeof vi.spyOn> {
  return vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = String(input);
    if (url.endsWith("/api/v1/health/live")) {
      return Promise.resolve(
        jsonResponse({
          status: "ok",
          service: "Project Sentinel",
          version: "0.1.0",
          environment: "development",
          timestamp: "2026-12-05T11:00:00Z",
        }),
      );
    }
    if (url.endsWith("/api/v1/health/ready")) {
      return Promise.resolve(
        jsonResponse({
          status: "ready",
          database: {
            status: "healthy",
            duration_ms: 2.34,
          },
          timestamp: "2026-12-05T11:00:00Z",
        }),
      );
    }
    return Promise.resolve(
      jsonResponse({
        name: "Project Sentinel",
        description: "AI-powered monitoring platform.",
        version: "0.1.0",
        environment: "development",
      }),
    );
  });
}

describe("Project Sentinel Dashboard", () => {
  it("shows loading states while initial health probes are pending", () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(
      () => new Promise<Response>(() => {}),
    );

    render(<App />);

    expect(screen.getByRole("heading", { name: "Project Sentinel" })).toBeInTheDocument();
    expect(screen.getByText("Checking API...")).toBeInTheDocument();
    expect(screen.getByText("Checking DB...")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Checking..." })).toBeDisabled();
  });

  it("renders backend healthy and database healthy state from real API responses", async () => {
    mockHealthyEndpoints();

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Operational")).toBeInTheDocument();
    });

    const dbCard = screen.getByRole("article", { name: "PostgreSQL Status" });
    expect(within(dbCard).getByText("Connected")).toBeInTheDocument();
    expect(screen.getByText("System Ready")).toBeInTheDocument();
    expect(screen.getByText("v0.1.0")).toBeInTheDocument();
    expect(screen.getByText("development")).toBeInTheDocument();
    expect(screen.getByText("2.34 ms")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("renders database unavailable when backend returns 503 on readiness", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.endsWith("/api/v1/health/live")) {
        return Promise.resolve(
          jsonResponse({
            status: "ok",
            service: "Project Sentinel",
            version: "0.1.0",
            environment: "development",
            timestamp: "2026-12-05T11:00:00Z",
          }),
        );
      }
      if (url.endsWith("/api/v1/health/ready")) {
        return Promise.resolve(
          jsonResponse(
            {
              status: "unavailable",
              detail: "Database is unavailable.",
              database: {
                status: "unavailable",
                duration_ms: 3001.5,
              },
              timestamp: "2026-12-05T11:00:00Z",
            },
            503,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({
          name: "Project Sentinel",
          description: "AI-powered monitoring platform.",
          version: "0.1.0",
          environment: "development",
        }),
      );
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Operational")).toBeInTheDocument();
    });

    expect(screen.getByText("Degraded")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Database is unavailable.");
    expect(screen.getByText("3001.50 ms")).toBeInTheDocument();
  });

  it("shows backend unreachable and marks database as unknown when API cannot be reached", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));

    render(<App />);

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Backend Unreachable");
    });

    const dbCard = screen.getByRole("article", { name: "PostgreSQL Status" });
    expect(dbCard).toHaveTextContent("Unknown");
    expect(dbCard).toHaveTextContent("Database state unknown while backend is unreachable.");
  });

  it("re-fetches health probes when manual Refresh button is clicked", async () => {
    const fetchSpy = mockHealthyEndpoints();

    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("System Ready")).toBeInTheDocument();
    });

    const initialCalls = fetchSpy.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => {
      expect(fetchSpy.mock.calls.length).toBeGreaterThan(initialCalls);
    });
  });

  it("never falls back to localhost when deployed on non-local hostname without VITE env vars", async () => {
    const originalLocation = window.location;
    Object.defineProperty(window, "location", {
      configurable: true,
      value: new URL("https://project-sentinel-beyd.vercel.app/"),
    });
    const fetchSpy = vi.spyOn(globalThis, "fetch");

    try {
      render(<App />);
      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(
          "VITE_API_BASE_URL is not configured",
        );
      });
      expect(
        screen.getByText(/Unconfigured \(missing VITE_DEMO_SHOP_API_URL\)/),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/VITE_DEMO_SHOP_API_URL is not configured/),
      ).toBeInTheDocument();
      const calledLocalhost = fetchSpy.mock.calls.some(([arg]) =>
        String(arg).includes("localhost"),
      );
      expect(calledLocalhost).toBe(false);
    } finally {
      Object.defineProperty(window, "location", {
        configurable: true,
        value: originalLocation,
      });
    }
  });
});
