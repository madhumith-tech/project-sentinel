"""Transactional checkout and order lookup services."""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.catalog import Inventory, Product
from app.models.orders import Order, OrderItem, Payment


class ProductNotFoundError(Exception):
    """Raised when a requested product does not exist."""


class InsufficientStockError(Exception):
    """Raised when inventory cannot fulfill requested item quantity."""


@dataclass(frozen=True)
class CheckoutResult:
    """Result of executing a transactional checkout attempt."""

    http_status: int
    order_id: int
    status: str
    total_amount: Decimal
    payment_method: str
    payment_status: str
    failure_reason: str | None
    processing_ms: float
    items: list[dict[str, object]]
    created_at: str


def execute_checkout_transaction(
    session: Session,
    *,
    requested_items: list[tuple[int, int]],
    payment_method: str,
) -> CheckoutResult:
    """Validate, lock inventory in ascending product_id order, and process checkout."""
    started = time.perf_counter()

    # Aggregate quantities per product_id and lock in sorted ascending order to avoid deadlocks.
    aggregated: dict[int, int] = defaultdict(int)
    for product_id, quantity in requested_items:
        aggregated[product_id] += quantity

    sorted_product_ids = sorted(aggregated.keys())

    # Lock inventory rows in deterministic product_id order.
    locked_inventories = session.scalars(
        select(Inventory)
        .where(Inventory.product_id.in_(sorted_product_ids))
        .order_by(Inventory.product_id.asc())
        .with_for_update()
    ).all()
    inventory_by_product_id = {inv.product_id: inv for inv in locked_inventories}

    products = session.scalars(
        select(Product)
        .where(Product.id.in_(sorted_product_ids))
        .order_by(Product.id.asc())
    ).all()
    product_by_id = {prod.id: prod for prod in products}

    missing_ids = [
        pid
        for pid in sorted_product_ids
        if pid not in product_by_id or pid not in inventory_by_product_id
    ]
    if missing_ids:
        raise ProductNotFoundError(
            f"Product(s) not found: {', '.join(str(pid) for pid in missing_ids)}."
        )

    for pid in sorted_product_ids:
        needed = aggregated[pid]
        available = inventory_by_product_id[pid].quantity
        if available < needed:
            product_name = product_by_id[pid].name
            raise InsufficientStockError(
                f"Insufficient stock for '{product_name}' (requested {needed}, available {available})."
            )

    total_amount = Decimal("0.00")
    line_items_payload: list[dict[str, object]] = []
    order_items: list[OrderItem] = []

    for pid in sorted_product_ids:
        product = product_by_id[pid]
        qty = aggregated[pid]
        line_total = (product.price * qty).quantize(Decimal("0.01"))
        total_amount = (total_amount + line_total).quantize(Decimal("0.01"))

        order_items.append(
            OrderItem(
                product_id=pid,
                quantity=qty,
                unit_price=product.price,
                line_total=line_total,
            )
        )
        line_items_payload.append(
            {
                "product_id": pid,
                "sku": product.sku,
                "name": product.name,
                "quantity": qty,
                "unit_price": str(product.price),
                "line_total": str(line_total),
            }
        )

    if payment_method == "test_card_ok":
        order_status = "PAID"
        payment_status = "SUCCEEDED"
        failure_reason = None
        http_status = 201
        for pid in sorted_product_ids:
            inventory_by_product_id[pid].quantity -= aggregated[pid]
    else:
        order_status = "PAYMENT_FAILED"
        payment_status = "FAILED"
        failure_reason = "Payment declined by test card simulator."
        http_status = 402

    order = Order(status=order_status, total_amount=total_amount, items=order_items)
    session.add(order)
    session.flush()

    payment = Payment(
        order_id=order.id,
        payment_method=payment_method,
        amount=total_amount,
        status=payment_status,
        failure_reason=failure_reason,
    )
    session.add(payment)
    session.flush()

    processing_ms = round((time.perf_counter() - started) * 1000.0, 2)

    return CheckoutResult(
        http_status=http_status,
        order_id=order.id,
        status=order.status,
        total_amount=order.total_amount,
        payment_method=payment.payment_method,
        payment_status=payment.status,
        failure_reason=payment.failure_reason,
        processing_ms=processing_ms,
        items=line_items_payload,
        created_at=order.created_at.isoformat(),
    )


def get_order_by_id(session: Session, order_id: int) -> Order | None:
    """Load an order with its items and payment record."""
    return session.scalar(
        select(Order)
        .options(selectinload(Order.items), selectinload(Order.payment))
        .where(Order.id == order_id)
    )


def list_recent_orders(
    session: Session, *, limit: int = 20, offset: int = 0
) -> tuple[list[Order], int, dict[int, Product]]:
    """Return paginated recent orders (newest first) with product metadata."""
    total = int(session.scalar(select(func.count(Order.id))) or 0)
    orders = list(
        session.scalars(
            select(Order)
            .options(selectinload(Order.items), selectinload(Order.payment))
            .order_by(Order.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    product_ids = {item.product_id for order in orders for item in order.items}
    products_map: dict[int, Product] = {}
    if product_ids:
        products = session.scalars(select(Product).where(Product.id.in_(product_ids))).all()
        products_map = {p.id: p for p in products}
    return orders, total, products_map
