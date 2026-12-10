from typing import Annotated

from fastapi import APIRouter, Depends, status

from app.config import settings
from app.dependencies import Auth, CurrentUser, get_token
from app.schemas.common import ErrorResponse
from app.schemas.users import LoginRequest, LoginResponse, RegisterRequest, UserOut
from app.services.auth_service import NewUser

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register", summary="Create a customer account",
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ErrorResponse, "description": "Email is already registered"}},
)
async def register(body: RegisterRequest, auth: Auth) -> UserOut:
    """Create a customer account (FR1)."""
    user = await auth.register(NewUser(**body.model_dump()))
    return UserOut.from_user(user)


@router.post(
    "/login",
    summary="Log in and get a session token",
    responses={401: {"model": ErrorResponse, "description": "Wrong email or password"}},
)
async def login(body: LoginRequest, auth: Auth) -> LoginResponse:
    """Start a session. Send the returned token as `Authorization: Bearer <token>`."""
    token, user = await auth.login(body.email, body.password)
    return LoginResponse(access_token=token, expires_in=settings.session_ttl_seconds, user=UserOut.from_user(user))


@router.post("/logout", summary="Log out (end the session)", status_code=status.HTTP_204_NO_CONTENT)
async def logout(_: CurrentUser, token: Annotated[str, Depends(get_token)], auth: Auth) -> None:
    """End the current session."""
    await auth.logout(token)
