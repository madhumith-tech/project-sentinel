import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchDemoShopHealth,
  fetchLiveTelemetry,
  fetchOrders,
  fetchProducts,
  submitCheckout,
} from "../services/demoShopApi";
import type {
  CheckoutResponseWithTiming,
  DemoShopStatusSnapshot,
  LiveTelemetryResponse,
  OrderDetailPayload,
  PaymentMethod,
  Product,
} from "../types/demoShop";

interface CartLine {
  product: Product;
  quantity: number;
}

export function ShopPage() {
  const [products, setProducts] = useState<Product[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [searchTerm, setSearchTerm] = useState<string>("");
  const [selectedCategory, setSelectedCategory] = useState<string>("");
  const [shopHealth, setShopHealth] = useState<DemoShopStatusSnapshot | null>(null);
  const [telemetry, setTelemetry] = useState<LiveTelemetryResponse | null>(null);
  const [orders, setOrders] = useState<OrderDetailPayload[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [cart, setCart] = useState<Record<number, number>>({});
  const [paymentMethod, setPaymentMethod] =
    useState<PaymentMethod>("test_card_ok");
  const [isCheckingOut, setIsCheckingOut] = useState<boolean>(false);
  const [checkoutOutcome, setCheckoutOutcome] =
    useState<CheckoutResponseWithTiming | null>(null);

  const loadShopStatusAndOrders = useCallback(async () => {
    const [h, t, o] = await Promise.allSettled([
      fetchDemoShopHealth(),
      fetchLiveTelemetry(60),
      fetchOrders(8, 0),
    ]);
    if (h.status === "fulfilled" && h.value && h.value.overallStatus) {
      setShopHealth(h.value);
    }
    if (
      t.status === "fulfilled" &&
      t.value &&
      typeof t.value.p95_latency_ms === "number"
    ) {
      setTelemetry(t.value);
    }
    if (o.status === "fulfilled" && o.value && Array.isArray(o.value.items)) {
      setOrders(o.value.items);
    }
  }, []);

  const loadProducts = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const result = await fetchProducts(
        searchTerm || selectedCategory
          ? { q: searchTerm || undefined, category: selectedCategory || undefined }
          : undefined,
      );
      setProducts(result.items);
      if (Array.isArray(result.categories) && result.categories.length > 0) {
        setCategories(result.categories);
      } else {
        setCategories((prev) =>
          prev.length > 0
            ? prev
            : Array.from(new Set(result.items.map((p) => p.category))).sort(),
        );
      }
    } catch (err) {
      setLoadError(
        err instanceof Error ? err.message : "Failed to load Demo Shop catalog.",
      );
    } finally {
      setIsLoading(false);
    }
  }, [searchTerm, selectedCategory]);

  useEffect(() => {
    void loadProducts();
  }, [loadProducts]);

  useEffect(() => {
    void loadShopStatusAndOrders();
    const id = window.setInterval(() => void loadShopStatusAndOrders(), 5000);
    return () => window.clearInterval(id);
  }, [loadShopStatusAndOrders]);

  const cartLines = useMemo<CartLine[]>(() => {
    const byId = new Map(products.map((p) => [p.id, p]));
    const lines: CartLine[] = [];
    for (const [rawId, qty] of Object.entries(cart)) {
      const prod = byId.get(Number(rawId));
      if (prod && qty > 0) {
        lines.push({ product: prod, quantity: qty });
      }
    }
    return lines;
  }, [cart, products]);

  const cartTotal = useMemo(() => {
    return cartLines.reduce(
      (sum, line) => sum + Number.parseFloat(line.product.price) * line.quantity,
      0,
    );
  }, [cartLines]);

  const addToCart = (productId: number) => {
    setCart((prev) => {
      const current = prev[productId] ?? 0;
      const next = Math.min(current + 1, 10);
      return { ...prev, [productId]: next };
    });
  };

  const updateCartQuantity = (productId: number, delta: number) => {
    setCart((prev) => {
      const next = (prev[productId] ?? 0) + delta;
      if (next <= 0) {
        const copy = { ...prev };
        delete copy[productId];
        return copy;
      }
      return { ...prev, [productId]: Math.min(next, 10) };
    });
  };

  const handleCheckout = async () => {
    if (cartLines.length === 0) {
      return;
    }
    setIsCheckingOut(true);
    try {
      const items = cartLines.map((line) => ({
        product_id: line.product.id,
        quantity: line.quantity,
      }));
      const result = await submitCheckout(items, paymentMethod);
      setCheckoutOutcome(result);
      if (result.ok) {
        setCart({});
      }
      await Promise.all([loadProducts(), loadShopStatusAndOrders()]);
    } catch (err) {
      setCheckoutOutcome({
        ok: false,
        httpStatus: 0,
        roundTripMs: 0,
        data: null,
        errorMessage:
          err instanceof Error ? err.message : "Checkout request failed.",
      });
    } finally {
      setIsCheckingOut(false);
    }
  };

  return (
    <main className="dashboard-main">
      <div className="section-header">
        <div>
          <h2 className="section-title">Demo Shop Storefront</h2>
          <p className="page-subtitle">
            Live transactional catalog backed by PostgreSQL (`demo_shop`).
          </p>
        </div>
        <div className="controls-bar">
          {shopHealth && (
            <span
              className={`status-badge ${
                shopHealth.overallStatus === "ok"
                  ? "status-healthy"
                  : shopHealth.overallStatus === "degraded"
                    ? "status-loading"
                    : "status-unavailable"
              }`}
            >
              SLA: {shopHealth.overallStatus.toUpperCase()}
              {shopHealth.databaseLatencyMs !== null
                ? ` · DB ${shopHealth.databaseLatencyMs.toFixed(1)} ms`
                : ""}
            </span>
          )}
          {telemetry && typeof telemetry.p95_latency_ms === "number" && (
            <span className="meta-pill">
              p95: <strong>{telemetry.p95_latency_ms.toFixed(0)} ms</strong> · Err:{" "}
              <strong>{((telemetry.error_5xx_rate ?? 0) * 100).toFixed(1)}%</strong>
            </span>
          )}
          <button
            type="button"
            className="refresh-button"
            onClick={() => void loadProducts()}
            disabled={isLoading}
          >
            {isLoading ? "Loading..." : "Refresh Catalog"}
          </button>
        </div>
      </div>

      {shopHealth &&
        (shopHealth.overallStatus === "degraded" ||
          shopHealth.overallStatus === "unavailable") && (
          <div className="alert-banner" role="status">
            <div>
              <strong>
                Demo Shop experiencing {shopHealth.overallStatus.toUpperCase()} performance
              </strong>
              <span>
                Latency or dependency degradation detected (DB: {shopHealth.databaseStatus}, Product API:{" "}
                {shopHealth.productApiStatus}, Payment API: {shopHealth.paymentApiStatus}).
              </span>
            </div>
          </div>
        )}

      <div className="filter-bar">
        <div>
          <label className="field-label" htmlFor="shop-search-input">
            Search Catalog
          </label>
          <input
            id="shop-search-input"
            type="text"
            className="field-input"
            placeholder="Name, SKU, or keyword..."
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
          />
        </div>
        <div>
          <label className="field-label" htmlFor="shop-category-select">
            Category
          </label>
          <select
            id="shop-category-select"
            className="field-input"
            value={selectedCategory}
            onChange={(e) => setSelectedCategory(e.target.value)}
          >
            <option value="">All Categories</option>
            {categories.map((cat) => (
              <option key={cat} value={cat}>
                {cat}
              </option>
            ))}
          </select>
        </div>
      </div>

      {loadError && (
        <div className="alert-banner" role="alert">
          <div>
            <strong>Catalog Unavailable</strong>
            <span>{loadError}</span>
          </div>
        </div>
      )}

      {checkoutOutcome && (
        <div
          className={
            checkoutOutcome.ok ? "success-banner" : "alert-banner"
          }
          role="status"
        >
          <div>
            <strong>
              {checkoutOutcome.ok
                ? `Order #${checkoutOutcome.data?.order_id} Confirmed (${checkoutOutcome.data?.status})`
                : `Checkout Failed (HTTP ${checkoutOutcome.httpStatus || "Error"})`}
            </strong>
            <span>
              {checkoutOutcome.ok
                ? `Total: $${checkoutOutcome.data?.total_amount} · Measured round-trip: ${checkoutOutcome.roundTripMs.toFixed(2)} ms`
                : `${checkoutOutcome.errorMessage ?? "Order could not be completed."} · Measured round-trip: ${checkoutOutcome.roundTripMs.toFixed(2)} ms`}
            </span>
          </div>
        </div>
      )}

      <div className="shop-layout">
        <section aria-label="Product Catalog">
          {isLoading && products.length === 0 ? (
            <div className="empty-panel">Loading Demo Shop products...</div>
          ) : products.length === 0 ? (
            <div className="empty-panel">No products available.</div>
          ) : (
            <div className="product-grid">
              {products.map((product) => (
                <article key={product.id} className="product-card">
                  <div className="product-card-top">
                    <span className="product-category">{product.category}</span>
                    <span
                      className={`status-badge ${
                        product.availability === "in_stock"
                          ? "status-healthy"
                          : product.availability === "low_stock"
                            ? "status-unknown"
                            : "status-unavailable"
                      }`}
                    >
                      {product.availability.replaceAll("_", " ")}
                    </span>
                  </div>
                  <h3 className="product-name">{product.name}</h3>
                  <p className="product-desc">{product.description}</p>
                  <div className="product-meta">
                    <span className="product-price">${product.price}</span>
                    <span className="product-stock">
                      Stock: <strong>{product.stock_quantity}</strong>
                    </span>
                  </div>
                  <button
                    type="button"
                    className="secondary-button"
                    onClick={() => addToCart(product.id)}
                    disabled={product.stock_quantity === 0}
                  >
                    {product.stock_quantity === 0 ? "Out of Stock" : "Add to Cart"}
                  </button>
                </article>
              ))}
            </div>
          )}
        </section>

        <aside className="cart-panel" aria-label="Shopping Cart">
          <h3 className="cart-title">Cart &amp; Checkout</h3>
          {cartLines.length === 0 ? (
            <p className="cart-empty">Your cart is empty. Add items to test checkout.</p>
          ) : (
            <>
              <ul className="cart-list">
                {cartLines.map(({ product, quantity }) => (
                  <li key={product.id} className="cart-item">
                    <div>
                      <div className="cart-item-name">{product.name}</div>
                      <div className="cart-item-sub">
                        ${product.price} each
                      </div>
                    </div>
                    <div className="cart-qty-controls">
                      <button
                        type="button"
                        className="qty-btn"
                        aria-label={`Decrease quantity of ${product.name}`}
                        onClick={() => updateCartQuantity(product.id, -1)}
                      >
                        -
                      </button>
                      <span className="qty-val">{quantity}</span>
                      <button
                        type="button"
                        className="qty-btn"
                        aria-label={`Increase quantity of ${product.name}`}
                        onClick={() => updateCartQuantity(product.id, 1)}
                      >
                        +
                      </button>
                    </div>
                  </li>
                ))}
              </ul>

              <div className="cart-summary-row">
                <span>Estimated Total</span>
                <strong>${cartTotal.toFixed(2)}</strong>
              </div>

              <label className="field-label" htmlFor="payment-method-select">
                Simulated Payment Method
              </label>
              <select
                id="payment-method-select"
                className="field-input"
                value={paymentMethod}
                onChange={(e) => setPaymentMethod(e.target.value as PaymentMethod)}
              >
                <option value="test_card_ok">Test Card (Approved)</option>
                <option value="test_card_declined">Test Card (Declined - 402)</option>
              </select>

              <button
                type="button"
                className="refresh-button checkout-submit-btn"
                onClick={() => void handleCheckout()}
                disabled={isCheckingOut}
              >
                {isCheckingOut ? "Processing Checkout..." : "Place Order"}
              </button>
            </>
          )}
        </aside>
      </div>

      {orders.length > 0 && (
        <section aria-labelledby="recent-orders-heading">
          <div className="section-header">
            <h3 id="recent-orders-heading" className="section-title">
              Recent Order Transactions ({orders.length})
            </h3>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Status</th>
                  <th>Payment</th>
                  <th>Total</th>
                  <th>Items</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((ord) => (
                  <tr key={ord.id}>
                    <td>
                      <code>#{ord.id}</code>
                    </td>
                    <td>
                      <span
                        className={`status-badge ${
                          ord.status === "PAID" ? "status-healthy" : "status-unavailable"
                        }`}
                      >
                        {ord.status}
                      </span>
                    </td>
                    <td>
                      {ord.payment_method ?? "—"} ({ord.payment_status ?? "—"})
                    </td>
                    <td>${ord.total_amount}</td>
                    <td>
                      {ord.items.map((it) => `${it.name ?? `#${it.product_id}`}×${it.quantity}`).join(", ")}
                    </td>
                    <td>{new Date(ord.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </main>
  );
}
