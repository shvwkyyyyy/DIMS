from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_current_user, require_roles
from app.domain.schemas import ProductCreate, ProductOut, VariantCreate, VariantOut
from app.services import catalog_service
from app.services.auth_service import CurrentUser

router = APIRouter(tags=["Catalog"])


@router.post("/products", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
def create_product(
    body: ProductCreate,
    _: CurrentUser = Depends(require_roles("ADMIN", "MANAGER")),
) -> ProductOut:
    return catalog_service.create_product(body)


@router.get("/products", response_model=list[ProductOut])
def list_products(
    category: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    search: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[ProductOut]:
    return catalog_service.list_products(
        category=category, brand=brand, search=search, limit=limit, offset=offset
    )


@router.post("/variants", response_model=VariantOut, status_code=status.HTTP_201_CREATED)
def create_variant(
    body: VariantCreate,
    _: CurrentUser = Depends(require_roles("ADMIN", "MANAGER")),
) -> VariantOut:
    return catalog_service.create_variant(body)


@router.get("/variants", response_model=list[VariantOut])
def list_variants(
    product_id: UUID | None = Query(default=None),
    sku: str | None = Query(default=None),
    barcode: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(get_current_user),
) -> list[VariantOut]:
    return catalog_service.list_variants(
        product_id=product_id, sku=sku, barcode=barcode, limit=limit, offset=offset
    )
