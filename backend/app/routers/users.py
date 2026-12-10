from fastapi import APIRouter

from app.dependencies import Admin, Auth, CurrentUser
from app.repositories.base import parse_object_id
from app.schemas.common import ErrorResponse
from app.schemas.users import SetRoleRequest, UserOut

router = APIRouter(tags=["users"])


@router.get("/users/me", summary="Your profile", responses={401: {"model": ErrorResponse}})
async def me(user: CurrentUser) -> UserOut:
    """The logged-in user."""
    return UserOut.from_user(user)


@router.put(
    "/admin/users/{user_id}/role", summary="Make a user customer, staff or admin",
    tags=["admin"],
    responses={403: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
)
async def set_role(user_id: str, body: SetRoleRequest, _: Admin, auth: Auth) -> UserOut:
    """Make a user a customer, staff member or admin."""
    user = await auth.set_role(parse_object_id(user_id, "user"), body.role)
    return UserOut.from_user(user)
