from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.api.deps import get_current_user, require_idempotency_key, require_roles
from app.domain.schemas import (
    InventoryAdjustRequest,
    InventoryBalanceOut,
    LowStockItemOut,
    StockMovementOut,
)
from app.services import inventory_service
from app.services.auth_service import CurrentUser

router = APIRouter(prefix="/inventory", tags=["Inventory"])


@router.get("", response_model=list[InventoryBalanceOut])
def list_inventory(
    warehouse_id: UUID | None = Query(default=None),
    variant_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryBalanceOut]:
    return inventory_service.list_inventory(
        warehouse_id=warehouse_id, variant_id=variant_id, limit=limit, offset=offset
    )


@router.get("/low-stock", response_model=list[LowStockItemOut])
def list_low_stock(
    warehouse_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[LowStockItemOut]:
    return inventory_service.list_low_stock(
        warehouse_id=warehouse_id, limit=limit, offset=offset
    )


@router.get("/movements", response_model=list[StockMovementOut])
def list_movements(
    warehouse_id: UUID | None = Query(default=None),
    variant_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[StockMovementOut]:
    return inventory_service.list_movements(
        warehouse_id=warehouse_id, variant_id=variant_id, limit=limit, offset=offset
    )


@router.post("/adjust", response_model=InventoryBalanceOut)
def adjust_stock(
    body: InventoryAdjustRequest,
    idempotency_key: str = Depends(require_idempotency_key),
    actor: CurrentUser = Depends(
        require_roles("ADMIN", "MANAGER", "WAREHOUSE_STAFF")
    ),
) -> JSONResponse:
    status_code, data = inventory_service.adjust_stock(body, actor, idempotency_key)
    return JSONResponse(status_code=status_code, content=data)
