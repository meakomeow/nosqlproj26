import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from bson import ObjectId

from app.domain.errors import NotFound, Unauthorized
from app.domain.user import Role, User
from app.repositories.session_store import SessionStore
from app.repositories.user_repository import UserRepository
from app.services.event_recorder import EventRecorder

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

    def __init__(self, users: UserRepository, sessions: SessionStore, events: EventRecorder | None = None) -> None:
        self.users = users
        self.sessions = sessions
        self.events = events or EventRecorder.disabled()

    async def register(self, data: NewUser, role: Role = Role.CUSTOMER) -> User:
        user = User(
            id=ObjectId(),
            name=data.name,
            surname=data.surname,
            birth_year=data.birth_year,
            email=data.email.lower(),
            password_hash=await _hash(data.password),
            role=role,
            created_at=datetime.now(UTC),
        )
        await self.users.add(user)
        self.events.registration(user)
        return user

    async def login(self, email: str, password: str) -> tuple[str, User]:
        user = await self.users.find_by_email(email.lower())
        # An unknown email gets the same answer as a wrong password, and takes as long: the
        # password is checked against a dummy hash, so response times don't reveal accounts.
        # (Registration still answers 409 for a taken email; the requirements ask for that.)
        password_hash = user.password_hash if user else _dummy_hash()
        if not await _password_matches(password_hash, password) or user is None:
            raise Unauthorized("Wrong email or password", code="invalid_credentials")
        token = await self.sessions.create(user.id)
        self.events.login(user)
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


# Argon2 is slow on purpose and holds the CPU, so it runs in a worker thread:
# on the event loop it would stall every other request while it works.


async def _hash(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def _password_matches(password_hash: str, password: str) -> bool:
    try:
        return await asyncio.to_thread(_hasher.verify, password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


@cache
def _dummy_hash() -> str:
    return _hasher.hash("password of an account that doesn't exist")
