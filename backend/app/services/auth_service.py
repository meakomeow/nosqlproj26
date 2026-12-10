from dataclasses import dataclass
from datetime import UTC, datetime

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from bson import ObjectId

from app.domain.errors import NotFound, Unauthorized
from app.domain.user import Role, User
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository

_hasher = PasswordHasher()


@dataclass
class NewUser:
    name: str
    surname: str
    birth_year: int
    email: str
    password: str


class AuthService:
    """Registration, login and sessions (FR1)."""

    def __init__(self, users: UserRepository, sessions: SessionStore) -> None:
        self.users = users
        self.sessions = sessions

    async def register(self, data: NewUser, role: Role = Role.CUSTOMER) -> User:
        user = User(
            id=ObjectId(),
            name=data.name,
            surname=data.surname,
            birth_year=data.birth_year,
            email=data.email.lower(),
            password_hash=_hasher.hash(data.password),
            role=role,
            created_at=datetime.now(UTC),
        )
        await self.users.add(user)
        return user

    async def login(self, email: str, password: str) -> tuple[str, User]:
        user = await self.users.find_by_email(email.lower())
        # The same answer for an unknown email and a wrong password, so emails can't be probed.
        if user is None or not _password_matches(user.password_hash, password):
            raise Unauthorized("Wrong email or password", code="invalid_credentials")
        token = await self.sessions.create(user.id)
        return token, user

    async def logout(self, token: str) -> None:
        await self.sessions.delete(token)

    async def user_for_token(self, token: str) -> User:
        user_id = await self.sessions.user_id(token)
        user = await self.users.find_by_id(user_id) if user_id else None
        if user is None:
            raise Unauthorized("Session expired or invalid", code="invalid_session")
        return user

    async def set_role(self, user_id: ObjectId, role: Role) -> User:
        if not await self.users.set_role(user_id, role):
            raise NotFound("User not found", code="user_not_found")
        return await self.users.get(user_id)

    async def ensure_admin(self, email: str, password: str) -> None:
        """Create the development admin account unless it already exists."""
        if await self.users.find_by_email(email.lower()) is None:
            await self.register(
                NewUser(name="Admin", surname="Admin", birth_year=1990, email=email, password=password), Role.ADMIN
            )


def _password_matches(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
