"""Transactional checkout and order inspection endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse

from app.core.database import DatabaseUnavailableError, run_db_operation
from app.core.telemetry import DemoShopTelemetry
from app.schemas.checkout import (
    CheckoutRequest,
    CheckoutResponse,
    OrderDetailResponse,
    OrderItemOut,
    OrderListResponse,
)
from app.services.checkout import (
    InsufficientStockError,
    ProductNotFoundError,
    execute_checkout_transaction,
    get_order_by_id,
    list_recent_orders,
)

router = APIRouter(prefix="/api/v1", tags=["Checkout & Orders"])


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    responses={
        status.HTTP_201_CREATED: {"model": CheckoutResponse},
        status.HTTP_402_PAYMENT_REQUIRED: {"model": CheckoutResponse},
    },
    summary="Execute transactional Demo Shop checkout",
)
def checkout(payload: CheckoutRequest, request: Request) -> JSONResponse:
    """Validate stock, lock inventory, process simulated payment, and persist order."""
    telemetry: DemoShopTelemetry = request.app.state.telemetry
    request_id: str | None = getattr(request.state, "request_id", None)
    requested_items = [(item.product_id, item.quantity) for item in payload.items]

    try:
        result = run_db_operation(
            session_factory=request.app.state.session_factory,
            fault_engine=request.app.state.fault_engine,
            telemetry=telemetry,
            operation="checkout",
            service="payment-api",
            fn=lambda session: execute_checkout_transaction(
                session,
                requested_items=requested_items,
                payment_method=payload.payment_method,
            ),
            request_id=request_id,
        )
    except ProductNotFoundError as exc:
        telemetry.record_checkout_result("not_found")
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InsufficientStockError as exc:
        telemetry.record_checkout_result("insufficient_stock")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except DatabaseUnavailableError:
        telemetry.record_checkout_result("error")
        raise

    telemetry.record_checkout_result("paid" if result.status == "PAID" else "payment_failed")

    body = CheckoutResponse(
        order_id=result.order_id,
        status=result.status,  # type: ignore[arg-type]
        total_amount=result.total_amount,
        payment_method=result.payment_method,  # type: ignore[arg-type]
        payment_status=result.payment_status,  # type: ignore[arg-type]
        failure_reason=result.failure_reason,
        processing_ms=result.processing_ms,
        items=[OrderItemOut(**item) for item in result.items],
        created_at=result.created_at,
    )
    return JSONResponse(status_code=result.http_status, content=body.model_dump(mode="json"))


@router.get(
    "/orders",
    response_model=OrderListResponse,
    status_code=status.HTTP_200_OK,
    summary="List paginated Demo Shop order history",
)
def list_orders(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> OrderListResponse:
    """Return newest orders with payment outcomes and line items."""
    request_id: str | None = getattr(request.state, "request_id", None)

    def _query(session) -> OrderListResponse:
        orders, total, products_map = list_recent_orders(session, limit=limit, offset=offset)
        items: list[OrderDetailResponse] = []
        for order in orders:
            items.append(
                OrderDetailResponse(
                    id=order.id,
                    status=order.status,  # type: ignore[arg-type]
                    total_amount=order.total_amount,
                    payment_method=order.payment.payment_method if order.payment else None,
                    payment_status=order.payment.status if order.payment else None,
                    failure_reason=order.payment.failure_reason if order.payment else None,
                    items=[
                        OrderItemOut(
                            product_id=it.product_id,
                            sku=products_map[it.product_id].sku if it.product_id in products_map else None,
                            name=products_map[it.product_id].name if it.product_id in products_map else None,
                            quantity=it.quantity,
                            unit_price=it.unit_price,
                            line_total=it.line_total,
                        )
                        for it in order.items
                    ],
                    created_at=order.created_at.isoformat(),
                )
            )
        return OrderListResponse(items=items, total=total, limit=limit, offset=offset)

    return run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="orders_list",
        service="payment-api",
        fn=_query,
        request_id=request_id,
    )


@router.get(
    "/orders/{id}",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_200_OK,
    summary="Get order details by ID",
)
def get_order(id: int, request: Request) -> OrderDetailResponse:
    """Fetch a persisted order and its payment summary."""
    request_id: str | None = getattr(request.state, "request_id", None)

    def _query(session) -> OrderDetailResponse | None:
        order = get_order_by_id(session, id)
        if order is None:
            return None
        return OrderDetailResponse(
            id=order.id,
            status=order.status,  # type: ignore[arg-type]
            total_amount=order.total_amount,
            payment_method=order.payment.payment_method if order.payment else None,
            payment_status=order.payment.status if order.payment else None,
            failure_reason=order.payment.failure_reason if order.payment else None,
            items=[
                OrderItemOut(
                    product_id=item.product_id,
                    quantity=item.quantity,
                    unit_price=item.unit_price,
                    line_total=item.line_total,
                )
                for item in order.items
            ],
            created_at=order.created_at.isoformat(),
        )

    order_detail = run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="order_detail",
        service="payment-api",
        fn=_query,
        request_id=request_id,
    )
    if order_detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Order {id} not found.",
        )
    return order_detail
