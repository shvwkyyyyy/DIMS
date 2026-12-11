from fastapi import APIRouter, Depends, status

from app.api.deps import get_current_user, require_roles
from app.domain.schemas import LoginRequest, TokenResponse, UserCreate, UserOut
from app.services import auth_service
from app.services.auth_service import CurrentUser

router = APIRouter(prefix="/auth", tags=["Auth & Users"])


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest) -> TokenResponse:
    return auth_service.authenticate_user(body.username, body.password)


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    actor: CurrentUser = Depends(require_roles("ADMIN")),
) -> UserOut:
    return auth_service.create_user(body, actor)


@router.get("/me", response_model=UserOut)
def get_me(actor: CurrentUser = Depends(get_current_user)) -> UserOut:
    return auth_service.get_user_by_id(actor.id)
