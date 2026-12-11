from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class HealthOut(BaseModel):
    status: str
    pod: str
    db_node_id: int
    db_version: str


# =============================================================================
# Auth & Users
# =============================================================================
UserRole = Literal["ADMIN", "MANAGER", "CASHIER", "WAREHOUSE_STAFF"]


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=3, max_length=160)
    password: str = Field(min_length=6, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)
    role: UserRole
    branch_id: UUID | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    email: str
    full_name: str
    role: str
    branch_id: UUID | None
    is_active: bool
    created_at: datetime


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# =============================================================================
# Locations: Branches & Warehouses
# =============================================================================
class BranchCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)
    address: str | None = None


class BranchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    name: str
    address: str | None
    is_active: bool
    created_at: datetime


class WarehouseCreate(BaseModel):
    branch_id: UUID
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=120)


class WarehouseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    branch_id: UUID
    code: str
    name: str
    is_active: bool
    created_at: datetime


# =============================================================================
# Catalog: Products & Variants
# =============================================================================
class ProductCreate(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    brand: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    category: str
    brand: str
    name: str
    description: str | None
    is_archived: bool
    created_at: datetime


class VariantCreate(BaseModel):
    product_id: UUID
    sku: str = Field(min_length=1, max_length=64)
    barcode: str | None = Field(default=None, max_length=64)
    attributes: dict[str, Any] = Field(default_factory=dict)
    cost_price: Decimal = Field(ge=0)
    sell_price: Decimal = Field(ge=0)
    min_stock_level: int = Field(default=0, ge=0)


class VariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_id: UUID
    sku: str
    barcode: str | None
    attributes: dict[str, Any]
    cost_price: Decimal
    sell_price: Decimal
    min_stock_level: int
    is_archived: bool
    created_at: datetime


# =============================================================================
# Inventory & Movements
# =============================================================================
class InventoryAdjustRequest(BaseModel):
    warehouse_id: UUID
    variant_id: UUID
    qty_delta: int

    @field_validator("qty_delta")
    @classmethod
    def validate_nonzero_delta(cls, v: int) -> int:
        if v == 0:
            raise ValueError("qty_delta cannot be 0.")
        return v


class InventoryBalanceOut(BaseModel):
    warehouse_id: UUID
    variant_id: UUID
    qty_on_hand: int
    qty_reserved: int
    available_qty: int
    updated_at: datetime


class StockMovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    warehouse_id: UUID
    variant_id: UUID
    movement_type: str
    qty_delta: int
    unit_cost: Decimal | None
    reference_type: str
    reference_id: UUID
    created_by: UUID | None
    created_at: datetime


class LowStockItemOut(BaseModel):
    warehouse_id: UUID
    variant_id: UUID
    sku: str
    qty_on_hand: int
    min_stock_level: int
