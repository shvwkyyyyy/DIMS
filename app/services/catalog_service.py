from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Product, ProductVariant
from app.db.transactions import _extract_sqlstate, run_transaction
from app.domain.exceptions import ConflictError, NotFoundError
from app.domain.schemas import (
    ProductCreate,
    ProductOut,
    VariantCreate,
    VariantOut,
)


def create_product(data: ProductCreate) -> ProductOut:
    def _op(session: Session) -> ProductOut:
        product = Product(
            category=data.category,
            brand=data.brand,
            name=data.name,
            description=data.description,
        )
        session.add(product)
        session.flush()
        session.refresh(product)
        return ProductOut.model_validate(product)

    return run_transaction(_op, idempotent=False)


def list_products(
    category: str | None = None,
    brand: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ProductOut]:
    def _op(session: Session) -> list[ProductOut]:
        stmt = select(Product).where(Product.is_archived.is_(False))
        if category:
            stmt = stmt.where(Product.category == category)
        if brand:
            stmt = stmt.where(Product.brand == brand)
        if search:
            stmt = stmt.where(Product.name.ilike(f"%{search}%"))
        rows = session.scalars(
            stmt.order_by(Product.created_at.desc()).limit(limit).offset(offset)
        ).all()
        return [ProductOut.model_validate(r) for r in rows]

    return run_transaction(_op, idempotent=True)


def create_variant(data: VariantCreate) -> VariantOut:
    def _op(session: Session) -> VariantOut:
        if session.get(Product, data.product_id) is None:
            raise NotFoundError(f"Product '{data.product_id}' not found.")

        variant = ProductVariant(
            product_id=data.product_id,
            sku=data.sku,
            barcode=data.barcode,
            attributes=data.attributes,
            cost_price=data.cost_price,
            sell_price=data.sell_price,
            min_stock_level=data.min_stock_level,
        )
        session.add(variant)
        try:
            session.flush()
        except IntegrityError as exc:
            if _extract_sqlstate(exc) == "23505":
                raise ConflictError(
                    f"SKU '{data.sku}' or barcode '{data.barcode}' already exists."
                ) from exc
            raise
        session.refresh(variant)
        return VariantOut.model_validate(variant)

    return run_transaction(_op, idempotent=False)


def list_variants(
    product_id: UUID | None = None,
    sku: str | None = None,
    barcode: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[VariantOut]:
    def _op(session: Session) -> list[VariantOut]:
        stmt = select(ProductVariant).where(ProductVariant.is_archived.is_(False))
        if product_id is not None:
            stmt = stmt.where(ProductVariant.product_id == product_id)
        if sku:
            stmt = stmt.where(ProductVariant.sku == sku)
        if barcode:
            stmt = stmt.where(ProductVariant.barcode == barcode)
        rows = session.scalars(
            stmt.order_by(ProductVariant.created_at.desc()).limit(limit).offset(offset)
        ).all()
        return [VariantOut.model_validate(r) for r in rows]

    return run_transaction(_op, idempotent=True)
