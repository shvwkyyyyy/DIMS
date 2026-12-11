import uuid
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import InventoryBalance, ProductVariant, StockMovement, Warehouse
from app.db.transactions import _extract_sqlstate, execute_idempotent, run_transaction
from app.domain.exceptions import InsufficientStockError, NotFoundError
from app.domain.schemas import (
    InventoryAdjustRequest,
    InventoryBalanceOut,
    LowStockItemOut,
    StockMovementOut,
)
from app.services.auth_service import CurrentUser, assert_branch_access


def _to_balance_out(balance: InventoryBalance) -> InventoryBalanceOut:
    return InventoryBalanceOut(
        warehouse_id=balance.warehouse_id,
        variant_id=balance.variant_id,
        qty_on_hand=balance.qty_on_hand,
        qty_reserved=balance.qty_reserved,
        available_qty=balance.qty_on_hand - balance.qty_reserved,
        updated_at=balance.updated_at,
    )


def upsert_inventory_delta(
    session: Session, warehouse_id: UUID, variant_id: UUID, qty_delta: int
) -> InventoryBalance:
    """Atomically insert or adjust an inventory balance row via ON CONFLICT DO UPDATE."""
    stmt = (
        pg_insert(InventoryBalance)
        .values(
            warehouse_id=warehouse_id,
            variant_id=variant_id,
            qty_on_hand=qty_delta,
            qty_reserved=0,
        )
        .on_conflict_do_update(
            index_elements=["warehouse_id", "variant_id"],
            set_={
                "qty_on_hand": InventoryBalance.qty_on_hand + qty_delta,
                "updated_at": func.now(),
            },
        )
        .returning(InventoryBalance)
    )
    try:
        return session.execute(stmt).scalar_one()
    except IntegrityError as exc:
        if _extract_sqlstate(exc) == "23514":
            raise InsufficientStockError(
                f"Insufficient stock in warehouse '{warehouse_id}' for variant '{variant_id}'."
            ) from exc
        raise


def adjust_stock(
    data: InventoryAdjustRequest, actor: CurrentUser, idempotency_key: str
) -> tuple[int, dict[str, Any]]:
    payload = data.model_dump(mode="json")

    def _op(session: Session) -> tuple[int, dict[str, Any]]:
        def _work(s: Session) -> tuple[int, dict[str, Any]]:
            warehouse = s.get(Warehouse, data.warehouse_id)
            if warehouse is None:
                raise NotFoundError(f"Warehouse '{data.warehouse_id}' not found.")
            assert_branch_access(actor, warehouse.branch_id)

            variant = s.get(ProductVariant, data.variant_id)
            if variant is None:
                raise NotFoundError(f"Variant '{data.variant_id}' not found.")

            balance = upsert_inventory_delta(
                s, data.warehouse_id, data.variant_id, data.qty_delta
            )
            movement = StockMovement(
                warehouse_id=data.warehouse_id,
                variant_id=data.variant_id,
                movement_type="ADJUSTMENT",
                qty_delta=data.qty_delta,
                unit_cost=variant.cost_price,
                reference_type="ADJUSTMENT",
                reference_id=uuid.uuid4(),
                created_by=actor.id,
            )
            s.add(movement)
            s.flush()
            out = _to_balance_out(balance).model_dump(mode="json")
            return 200, out

        return execute_idempotent(
            session, idempotency_key, "inventory_adjust", payload, _work
        )

    return run_transaction(_op, idempotent=True)


def list_inventory(
    warehouse_id: UUID | None = None,
    variant_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[InventoryBalanceOut]:
    def _op(session: Session) -> list[InventoryBalanceOut]:
        stmt = select(InventoryBalance)
        if warehouse_id is not None:
            stmt = stmt.where(InventoryBalance.warehouse_id == warehouse_id)
        if variant_id is not None:
            stmt = stmt.where(InventoryBalance.variant_id == variant_id)
        rows = session.scalars(
            stmt.order_by(InventoryBalance.updated_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return [_to_balance_out(r) for r in rows]

    return run_transaction(_op, idempotent=True)


def list_low_stock(
    warehouse_id: UUID | None = None, limit: int = 50, offset: int = 0
) -> list[LowStockItemOut]:
    def _op(session: Session) -> list[LowStockItemOut]:
        stmt = (
            select(
                InventoryBalance.warehouse_id,
                InventoryBalance.variant_id,
                ProductVariant.sku,
                InventoryBalance.qty_on_hand,
                ProductVariant.min_stock_level,
            )
            .join(ProductVariant, ProductVariant.id == InventoryBalance.variant_id)
            .where(InventoryBalance.qty_on_hand <= ProductVariant.min_stock_level)
        )
        if warehouse_id is not None:
            stmt = stmt.where(InventoryBalance.warehouse_id == warehouse_id)
        rows = session.execute(stmt.limit(limit).offset(offset)).all()
        return [
            LowStockItemOut(
                warehouse_id=r.warehouse_id,
                variant_id=r.variant_id,
                sku=r.sku,
                qty_on_hand=r.qty_on_hand,
                min_stock_level=r.min_stock_level,
            )
            for r in rows
        ]

    return run_transaction(_op, idempotent=True)


def list_movements(
    warehouse_id: UUID | None = None,
    variant_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[StockMovementOut]:
    def _op(session: Session) -> list[StockMovementOut]:
        stmt = select(StockMovement)
        if warehouse_id is not None:
            stmt = stmt.where(StockMovement.warehouse_id == warehouse_id)
        if variant_id is not None:
            stmt = stmt.where(StockMovement.variant_id == variant_id)
        rows = session.scalars(
            stmt.order_by(StockMovement.created_at.desc()).limit(limit).offset(offset)
        ).all()
        return [StockMovementOut.model_validate(r) for r in rows]

    return run_transaction(_op, idempotent=True)
