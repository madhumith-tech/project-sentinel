import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "../src/App";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function buildMockFetch(options?: {
  demoShopUnreachable?: boolean;
  faultInjectionEnabled?: boolean;
  checkoutDeclined?: boolean;
}) {
  let activeFaultIds = new Set<string>();
  const faultDefs = [
    {
      id: "F001",
      name: "Database Latency",
      description: "DB delay",
      default_config: { latency_seconds: 2.0 },
      parameter_bounds: { latency_seconds: { min: 0.2, max: 5.0, default: 2.0 } },
    },
    {
      id: "F002",
      name: "Product API Latency",
      description: "Product delay",
      default_config: { latency_seconds: 2.0 },
      parameter_bounds: { latency_seconds: { min: 0.2, max: 5.0, default: 2.0 } },
    },
    {
      id: "F003",
      name: "Payment API Latency",
      description: "Payment delay",
      default_config: { latency_seconds: 2.0 },
      parameter_bounds: { latency_seconds: { min: 0.2, max: 5.0, default: 2.0 } },
    },
    {
      id: "F004",
      name: "Product API Error Injection",
      description: "Product 500",
      default_config: { error_rate: 1.0 },
      parameter_bounds: { error_rate: { min: 0.1, max: 1.0, default: 1.0 } },
    },
    {
      id: "F005",
      name: "Payment API Error Injection",
      description: "Payment 500",
      default_config: { error_rate: 1.0 },
      parameter_bounds: { error_rate: { min: 0.1, max: 1.0, default: 1.0 } },
    },
    {
      id: "F006",
      name: "Demo Database Unavailable",
      description: "DB unavailable",
      default_config: {},
      parameter_bounds: {},
    },
  ];

  const serverTime = new Date().toISOString();
  const futureExpiry = new Date(Date.now() + 120_000).toISOString();

  return vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";

    if (url.includes(":8000/api/v1/health/live")) {
      return Promise.resolve(
        jsonResponse({
          status: "ok",
          service: "Project Sentinel",
          version: "0.1.0",
          environment: "demo",
          timestamp: serverTime,
        }),
      );
    }
    if (url.includes(":8000/api/v1/health/ready")) {
      return Promise.resolve(
        jsonResponse({
          status: "ready",
          database: { status: "healthy", duration_ms: 1.5 },
          timestamp: serverTime,
        }),
      );
    }
    if (url.endsWith(":8000/")) {
      return Promise.resolve(
        jsonResponse({
          name: "Project Sentinel",
          description: "Monitoring platform",
          version: "0.1.0",
          environment: "demo",
        }),
      );
    }

    if (options?.demoShopUnreachable) {
      return Promise.reject(new TypeError("Failed to fetch"));
    }

    if (url.includes(":8001/api/v1/health")) {
      return Promise.resolve(
        jsonResponse({
          status: "ok",
          service: "Project Sentinel Demo Shop",
          version: "0.1.0",
          environment: "demo",
          components: {
            product_api: { status: "ok" },
            payment_api: { status: "ok" },
            database: { status: "ok", latency_ms: 3.12 },
          },
          timestamp: serverTime,
        }),
      );
    }

    if (url.includes(":8001/api/v1/products")) {
      return Promise.resolve(
        jsonResponse({
          total: 2,
          items: [
            {
              id: 1,
              sku: "SENT-CMP-001",
              name: "Edge Telemetry Node",
              description: "Telemetry collector",
              price: "149.00",
              stock_quantity: 5000,
              category: "Compute",
              availability: "in_stock",
            },
            {
              id: 2,
              sku: "SENT-LIM-001",
              name: "Limited Edition Sentinel Key",
              description: "Limited stock item",
              price: "199.00",
              stock_quantity: 3,
              category: "Limited Edition",
              availability: "low_stock",
            },
          ],
        }),
      );
    }

    if (url.includes(":8001/api/v1/checkout") && method === "POST") {
      if (options?.checkoutDeclined) {
        return Promise.resolve(
          jsonResponse(
            {
              order_id: 11,
              status: "PAYMENT_FAILED",
              total_amount: "149.00",
              payment_method: "test_card_declined",
              payment_status: "FAILED",
              failure_reason: "Payment declined by test card simulator.",
              processing_ms: 4.5,
              items: [],
              created_at: serverTime,
            },
            402,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse(
          {
            order_id: 10,
            status: "PAID",
            total_amount: "149.00",
            payment_method: "test_card_ok",
            payment_status: "SUCCEEDED",
            failure_reason: null,
            processing_ms: 5.2,
            items: [],
            created_at: serverTime,
          },
          201,
        ),
      );
    }

    if (url.endsWith(":8001/api/v1/faults/active")) {
      const activeList = faultDefs
        .filter((f) => activeFaultIds.has(f.id))
        .map((f) => ({
          ...f,
          enabled: true,
          config: f.default_config,
          activated_at: serverTime,
          expires_at: futureExpiry,
        }));
      return Promise.resolve(
        jsonResponse({
          server_time: serverTime,
          environment: "demo",
          fault_injection_enabled: options?.faultInjectionEnabled ?? true,
          active_faults: activeList,
        }),
      );
    }

    const activateMatch = url.match(/\/api\/v1\/faults\/(F\d+)\/activate$/);
    if (activateMatch && method === "POST") {
      activeFaultIds.add(activateMatch[1]);
      return Promise.resolve(jsonResponse({ server_time: serverTime, fault: {} }));
    }

    const deactivateMatch = url.match(/\/api\/v1\/faults\/(F\d+)\/deactivate$/);
    if (deactivateMatch && method === "POST") {
      activeFaultIds.delete(deactivateMatch[1]);
      return Promise.resolve(jsonResponse({ server_time: serverTime, fault: {} }));
    }

    if (url.endsWith(":8001/api/v1/faults/reset") && method === "POST") {
      activeFaultIds = new Set();
      return Promise.resolve(
        jsonResponse({ server_time: serverTime, reset_fault_ids: [], active_faults: [] }),
      );
    }

    if (url.endsWith(":8001/api/v1/faults")) {
      return Promise.resolve(
        jsonResponse({
          server_time: serverTime,
          environment: "demo",
          fault_injection_enabled: options?.faultInjectionEnabled ?? true,
          max_duration_seconds: 600,
          default_duration_seconds: 300,
          faults: faultDefs.map((f) => ({
            ...f,
            enabled: activeFaultIds.has(f.id),
            config: f.default_config,
            activated_at: activeFaultIds.has(f.id) ? serverTime : null,
            expires_at: activeFaultIds.has(f.id) ? futureExpiry : null,
          })),
          audit_history: [],
        }),
      );
    }

    return Promise.resolve(jsonResponse({}));
  });
}

describe("Phase 1 Dashboard, Demo Shop, and Failure Lab", () => {
  it("renders Demo Shop Service Status on Dashboard and handles unreachable state", async () => {
    window.history.pushState({}, "", "/");
    buildMockFetch();
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Demo Shop Service Status")).toBeInTheDocument();
    });

    const productCard = screen.getByRole("article", { name: "Product API" });
    expect(within(productCard).getByText("Operational")).toBeInTheDocument();

    const dbCard = screen.getByRole("article", { name: "Demo Database" });
    expect(within(dbCard).getByText("Connected")).toBeInTheDocument();

    // Now test Demo Shop unreachable state
    vi.restoreAllMocks();
    buildMockFetch({ demoShopUnreachable: true });
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => {
      expect(
        within(screen.getByRole("article", { name: "Product API" })).getByText(
          "unreachable",
        ),
      ).toBeInTheDocument();
    });
    expect(
      within(screen.getByRole("article", { name: "Demo Database" })).getByText(
        "unknown",
      ),
    ).toBeInTheDocument();
  });

  it("supports Shop product list, cart add/remove, checkout success, and checkout failure", async () => {
    window.history.pushState({}, "", "/shop");
    buildMockFetch();
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Edge Telemetry Node")).toBeInTheDocument();
    });

    const addButtons = screen.getAllByRole("button", { name: "Add to Cart" });
    fireEvent.click(addButtons[0]);

    const cartPanel = screen.getByLabelText("Shopping Cart");
    expect(within(cartPanel).getByText("Edge Telemetry Node")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Decrease quantity of Edge Telemetry Node" }),
    );
    expect(
      within(cartPanel).getByText("Your cart is empty. Add items to test checkout."),
    ).toBeInTheDocument();

    fireEvent.click(addButtons[0]);
    fireEvent.click(screen.getByRole("button", { name: "Place Order" }));

    await waitFor(() => {
      expect(screen.getByText(/Order #10 Confirmed \(PAID\)/)).toBeInTheDocument();
    });

    // Test declined payment failure state
    vi.restoreAllMocks();
    buildMockFetch({ checkoutDeclined: true });
    fireEvent.click(screen.getAllByRole("button", { name: "Add to Cart" })[0]);
    fireEvent.change(screen.getByLabelText("Simulated Payment Method"), {
      target: { value: "test_card_declined" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Place Order" }));

    await waitFor(() => {
      expect(screen.getByText(/Checkout Failed \(HTTP 402\)/)).toBeInTheDocument();
    });
  });

  it("renders Failure Lab, activates with confirmation, shows active fault, and deactivates", async () => {
    window.history.pushState({}, "", "/failure-lab");
    buildMockFetch();
    render(<App />);

    await waitFor(() => {
      expect(
        screen.getByText("TEST ENVIRONMENT — CONTROLLED FAILURE INJECTION"),
      ).toBeInTheDocument();
    });

    expect(screen.getByText(/F001 · Database Latency/)).toBeInTheDocument();
    expect(screen.getByText(/F006 · Demo Database Unavailable/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Activate F001" }));
    expect(
      screen.getByText("Confirm Fault Activation: F001"),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Confirm Activate" }));

    await waitFor(() => {
      expect(screen.getByText("Active Faults (1)")).toBeInTheDocument();
    });
    expect(screen.getByText(/Expires in:/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Deactivate F001" }));

    await waitFor(() => {
      expect(screen.getByText("Active Faults (0)")).toBeInTheDocument();
    });
  });

  it("shows clear disabled state in Failure Lab when fault injection is disabled", async () => {
    window.history.pushState({}, "", "/failure-lab");
    buildMockFetch({ faultInjectionEnabled: false });
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Fault Injection Disabled")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Activate F001" })).toBeDisabled();
  });

  it("shows clear unreachable Demo Shop message and recovers when Demo Shop returns", async () => {
    window.history.pushState({}, "", "/failure-lab");
    buildMockFetch({ demoShopUnreachable: true });
    render(<App />);

    await waitFor(() => {
      expect(screen.getByText("Failure Lab Error")).toBeInTheDocument();
      expect(
        screen.getByText(/Cannot reach Demo Shop at http:\/\/localhost:8001/),
      ).toBeInTheDocument();
    });

    vi.restoreAllMocks();
    buildMockFetch();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await waitFor(() => {
      expect(screen.getByText(/F001 · Database Latency/)).toBeInTheDocument();
      expect(screen.queryByText("Failure Lab Error")).not.toBeInTheDocument();
    });
  });

  it("renders Run Full Demo page with scenario tabs and reset action", async () => {
    window.history.pushState({}, "", "/demo");
    buildMockFetch();
    render(<App />);

    await waitFor(() => {
      expect(
        screen.getByText("Run Full Demo — Autonomous Operations Showcase"),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText("Scenario A — Database Latency Degradation (F001)"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Stop & Reset Environment" }),
    ).toBeInTheDocument();
  });
});
