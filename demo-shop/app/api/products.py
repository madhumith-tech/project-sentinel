"""Product catalog endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import run_db_operation
from app.models.catalog import Product
from app.schemas.products import ProductListResponse, ProductOut

router = APIRouter(prefix="/api/v1/products", tags=["Products"])


def _derive_availability(quantity: int) -> str:
    if quantity <= 0:
        return "out_of_stock"
    if quantity <= 5:
        return "low_stock"
    return "in_stock"


def _serialize_product(product: Product) -> ProductOut:
    stock = product.inventory.quantity if product.inventory is not None else 0
    return ProductOut(
        id=product.id,
        sku=product.sku,
        name=product.name,
        description=product.description,
        price=product.price,
        stock_quantity=stock,
        category=product.category,
        availability=_derive_availability(stock),  # type: ignore[arg-type]
    )


@router.get(
    "",
    response_model=ProductListResponse,
    status_code=status.HTTP_200_OK,
    summary="List all Demo Shop products",
)
def list_products(request: Request) -> ProductListResponse:
    """Return all catalog products with real inventory levels."""
    request_id: str | None = getattr(request.state, "request_id", None)

    def _query(session) -> list[ProductOut]:
        rows = session.scalars(
            select(Product)
            .options(selectinload(Product.inventory))
            .order_by(Product.id.asc())
        ).all()
        return [_serialize_product(prod) for prod in rows]

    items = run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="products_list",
        service="product-api",
        fn=_query,
        request_id=request_id,
    )
    return ProductListResponse(items=items, total=len(items))


@router.get(
    "/{id}",
    response_model=ProductOut,
    status_code=status.HTTP_200_OK,
    summary="Get product details by ID",
)
def get_product(id: int, request: Request) -> ProductOut:
    """Return a single product and its current stock level."""
    request_id: str | None = getattr(request.state, "request_id", None)

    def _query(session) -> ProductOut | None:
        product = session.scalar(
            select(Product)
            .options(selectinload(Product.inventory))
            .where(Product.id == id)
        )
        return _serialize_product(product) if product is not None else None

    item = run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="product_detail",
        service="product-api",
        fn=_query,
        request_id=request_id,
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Product {id} not found.",
        )
    return item
