"""Product catalog endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import run_db_operation
from app.models.catalog import Product
from app.schemas.products import (
    InventoryItemOut,
    InventoryListResponse,
    ProductListResponse,
    ProductOut,
)

router = APIRouter(prefix="/api/v1/products", tags=["Products"])
inventory_router = APIRouter(prefix="/api/v1/inventory", tags=["Inventory"])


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
def list_products(
    request: Request,
    q: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=100),
) -> ProductListResponse:
    """Return catalog products with real inventory levels and optional filtering."""
    request_id: str | None = getattr(request.state, "request_id", None)
    search_term = q.strip().lower() if q and q.strip() else None
    category_filter = category.strip().lower() if category and category.strip() else None

    def _query(session) -> tuple[list[ProductOut], list[str]]:
        rows = session.scalars(
            select(Product)
            .options(selectinload(Product.inventory))
            .order_by(Product.id.asc())
        ).all()
        categories = sorted({prod.category for prod in rows})
        filtered = []
        for prod in rows:
            if category_filter and prod.category.lower() != category_filter:
                continue
            if search_term and (
                search_term not in prod.name.lower()
                and search_term not in prod.description.lower()
                and search_term not in prod.sku.lower()
                and search_term not in prod.category.lower()
            ):
                continue
            filtered.append(_serialize_product(prod))
        return filtered, categories

    items, categories = run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="products_list",
        service="product-api",
        fn=_query,
        request_id=request_id,
    )
    return ProductListResponse(items=items, total=len(items), categories=categories)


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


@inventory_router.get(
    "",
    response_model=InventoryListResponse,
    status_code=status.HTTP_200_OK,
    summary="List live Demo Shop inventory levels",
)
def list_inventory(request: Request) -> InventoryListResponse:
    """Return real stock quantities across all products."""
    request_id: str | None = getattr(request.state, "request_id", None)

    def _query(session) -> list[InventoryItemOut]:
        rows = session.scalars(
            select(Product)
            .options(selectinload(Product.inventory))
            .order_by(Product.id.asc())
        ).all()
        items: list[InventoryItemOut] = []
        for prod in rows:
            stock = prod.inventory.quantity if prod.inventory is not None else 0
            updated = (
                prod.inventory.updated_at.isoformat()
                if prod.inventory is not None and prod.inventory.updated_at is not None
                else None
            )
            items.append(
                InventoryItemOut(
                    product_id=prod.id,
                    sku=prod.sku,
                    name=prod.name,
                    category=prod.category,
                    stock_quantity=stock,
                    availability=_derive_availability(stock),  # type: ignore[arg-type]
                    updated_at=updated,
                )
            )
        return items

    items = run_db_operation(
        session_factory=request.app.state.session_factory,
        fault_engine=request.app.state.fault_engine,
        telemetry=request.app.state.telemetry,
        operation="inventory_list",
        service="product-api",
        fn=_query,
        request_id=request_id,
    )
    return InventoryListResponse(items=items, total=len(items))
