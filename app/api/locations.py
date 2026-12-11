from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_current_user, require_roles
from app.domain.schemas import (
    BranchCreate,
    BranchOut,
    WarehouseCreate,
    WarehouseOut,
)
from app.services import location_service
from app.services.auth_service import CurrentUser

router = APIRouter(tags=["Locations"])


@router.post("/branches", response_model=BranchOut, status_code=status.HTTP_201_CREATED)
def create_branch(
    body: BranchCreate,
    _: CurrentUser = Depends(require_roles("ADMIN")),
) -> BranchOut:
    return location_service.create_branch(body)


@router.get("/branches", response_model=list[BranchOut])
def list_branches(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[BranchOut]:
    return location_service.list_branches(limit=limit, offset=offset)


@router.post(
    "/warehouses", response_model=WarehouseOut, status_code=status.HTTP_201_CREATED
)
def create_warehouse(
    body: WarehouseCreate,
    _: CurrentUser = Depends(require_roles("ADMIN")),
) -> WarehouseOut:
    return location_service.create_warehouse(body)


@router.get("/warehouses", response_model=list[WarehouseOut])
def list_warehouses(
    branch_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[WarehouseOut]:
    return location_service.list_warehouses(
        branch_id=branch_id, limit=limit, offset=offset
    )
