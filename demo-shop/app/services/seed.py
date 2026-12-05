"""Idempotent seed script for Demo Shop catalog and inventory."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.catalog import Inventory, Product


@dataclass(frozen=True)
class SeedProduct:
    sku: str
    name: str
    description: str
    price: Decimal
    category: str
    initial_stock: int


SEED_PRODUCTS: tuple[SeedProduct, ...] = (
    SeedProduct(
        sku="SENT-CMP-001",
        name="Edge Telemetry Node",
        description="Compact low-latency telemetry collector appliance for branch deployments.",
        price=Decimal("149.00"),
        category="Compute",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-CMP-002",
        name="Micro Compute Blade",
        description="Energy-efficient ARM64 compute module with dual NVMe bays.",
        price=Decimal("329.50"),
        category="Compute",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-NET-001",
        name="10GbE Managed Switch",
        description="8-port SFP+ rackmount switch with deterministic packet buffering.",
        price=Decimal("419.00"),
        category="Networking",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-NET-002",
        name="Optical Transceiver Pair",
        description="Matched 10GBASE-SR LC duplex fiber optic transceivers.",
        price=Decimal("59.99"),
        category="Networking",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-NET-003",
        name="Shielded Cat6A Patch Kit",
        description="10-pack braided Cat6A cables rated for 10Gbps interconnects.",
        price=Decimal("39.00"),
        category="Networking",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-STR-001",
        name="Enterprise NVMe 2TB",
        description="High-endurance PCIe Gen4 SSD tuned for transactional workloads.",
        price=Decimal("245.00"),
        category="Storage",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-STR-002",
        name="RAID Backup Cartridge",
        description="Hot-swappable archival storage module with hardware AES-256.",
        price=Decimal("179.00"),
        category="Storage",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-ACC-001",
        name="Hardware Security Token",
        description="FIDO2 USB-C cryptographic key for operator authentication.",
        price=Decimal("45.00"),
        category="Accessories",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-ACC-002",
        name="Rack Thermal Sensor",
        description="Precision digital ambient and exhaust airflow sensor probe.",
        price=Decimal("28.50"),
        category="Accessories",
        initial_stock=5000,
    ),
    SeedProduct(
        sku="SENT-LIM-001",
        name="Limited Edition Sentinel Key",
        description="Serialized collector-grade metal hardware key (strictly limited stock).",
        price=Decimal("199.00"),
        category="Limited Edition",
        initial_stock=3,
    ),
)


def seed_catalog_if_missing(session: Session) -> int:
    """Insert missing seed products idempotently without overwriting existing stock."""
    existing_skus = set(session.scalars(select(Product.sku)).all())
    inserted = 0

    for item in SEED_PRODUCTS:
        if item.sku in existing_skus:
            continue
        product = Product(
            sku=item.sku,
            name=item.name,
            description=item.description,
            price=item.price,
            category=item.category,
        )
        product.inventory = Inventory(quantity=item.initial_stock)
        session.add(product)
        inserted += 1

    if inserted > 0:
        session.flush()

    return inserted
