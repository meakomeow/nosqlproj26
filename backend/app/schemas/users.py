from datetime import UTC, datetime
from typing import Annotated

from pydantic import BaseModel, EmailStr, Field, StringConstraints, field_validator

from app.domain.user import Role, User
from app.schemas.common import RequestModel, example

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class RegisterRequest(RequestModel):
    model_config = example(
        {"name": "Ona", "surname": "Petraitė", "birth_year": 1999, "email": "ona@example.com", "password": "correct-horse-9"}
    )

    name: Name
    surname: Name
    birth_year: int = Field(ge=1900, examples=[1999])
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

    @field_validator("birth_year")
    @classmethod
    def not_in_future(cls, year: int) -> int:
        if year > datetime.now(UTC).year:
            raise ValueError("birth year is in the future")
        return year


class LoginRequest(RequestModel):
    model_config = example({"email": "customer@example.com", "password": "demo12345"})  # the seeded demo customer

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class SetRoleRequest(RequestModel):
    model_config = example({"role": "staff"})

    role: Role


class UserOut(BaseModel):
    id: str
    name: str
    surname: str
    birth_year: int
    email: str
    role: Role
    created_at: datetime

    @classmethod
    def from_user(cls, user: User) -> "UserOut":
        return cls(
            id=str(user.id),
            name=user.name,
            surname=user.surname,
            birth_year=user.birth_year,
            email=user.email,
            role=user.role,
            created_at=user.created_at,
        )


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Seconds until the session expires if unused")
    user: UserOut
