from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Branch, Warehouse
from app.db.transactions import _extract_sqlstate, run_transaction
from app.domain.exceptions import ConflictError, NotFoundError
from app.domain.schemas import (
    BranchCreate,
    BranchOut,
    WarehouseCreate,
    WarehouseOut,
)


def create_branch(data: BranchCreate) -> BranchOut:
    def _op(session: Session) -> BranchOut:
        branch = Branch(code=data.code, name=data.name, address=data.address)
        session.add(branch)
        try:
            session.flush()
        except IntegrityError as exc:
            if _extract_sqlstate(exc) == "23505":
                raise ConflictError(f"Branch code '{data.code}' already exists.") from exc
            raise
        session.refresh(branch)
        return BranchOut.model_validate(branch)

    return run_transaction(_op, idempotent=False)


def list_branches(limit: int = 50, offset: int = 0) -> list[BranchOut]:
    def _op(session: Session) -> list[BranchOut]:
        rows = session.scalars(
            select(Branch).order_by(Branch.created_at.desc()).limit(limit).offset(offset)
        ).all()
        return [BranchOut.model_validate(r) for r in rows]

    return run_transaction(_op, idempotent=True)


def create_warehouse(data: WarehouseCreate) -> WarehouseOut:
    def _op(session: Session) -> WarehouseOut:
        if session.get(Branch, data.branch_id) is None:
            raise NotFoundError(f"Branch '{data.branch_id}' not found.")

        wh = Warehouse(branch_id=data.branch_id, code=data.code, name=data.name)
        session.add(wh)
        try:
            session.flush()
        except IntegrityError as exc:
            if _extract_sqlstate(exc) == "23505":
                raise ConflictError(
                    f"Warehouse code '{data.code}' already exists."
                ) from exc
            raise
        session.refresh(wh)
        return WarehouseOut.model_validate(wh)

    return run_transaction(_op, idempotent=False)


def list_warehouses(
    branch_id: UUID | None = None, limit: int = 50, offset: int = 0
) -> list[WarehouseOut]:
    def _op(session: Session) -> list[WarehouseOut]:
        stmt = select(Warehouse)
        if branch_id is not None:
            stmt = stmt.where(Warehouse.branch_id == branch_id)
        rows = session.scalars(
            stmt.order_by(Warehouse.created_at.desc()).limit(limit).offset(offset)
        ).all()
        return [WarehouseOut.model_validate(r) for r in rows]

    return run_transaction(_op, idempotent=True)
