import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchProducts, submitCheckout } from "../services/demoShopApi";
import type {
  CheckoutResponseWithTiming,
  PaymentMethod,
  Product,
} from "../types/demoShop";

interface CartLine {
  product: Product;
  quantity: number;
}

export function ShopPage() {
  const [products, setProducts] = useState<Product[]>([]);
  const [isLoading, setIsLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [cart, setCart] = useState<Record<number, number>>({});
  const [paymentMethod, setPaymentMethod] =
    useState<PaymentMethod>("test_card_ok");
  const [isCheckingOut, setIsCheckingOut] = useState<boolean>(false);
  const [checkoutOutcome, setCheckoutOutcome] =
    useState<CheckoutResponseWithTiming | null>(null);

  const loadProducts = useCallback(async () => {
    setIsLoading(true);
    setLoadError(null);
    try {
      const result = await fetchProducts();
      setProducts(result.items);
    } catch (err) {
      setLoadError(
        err instanceof Error ? err.message : "Failed to load Demo Shop catalog.",
      );
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProducts();
  }, [loadProducts]);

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
      await loadProducts();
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
        <button
          type="button"
          className="refresh-button"
          onClick={() => void loadProducts()}
          disabled={isLoading}
        >
          {isLoading ? "Loading..." : "Refresh Catalog"}
        </button>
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
    </main>
  );
}
