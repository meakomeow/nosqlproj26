from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from bson import ObjectId


class Role(StrEnum):
    CUSTOMER = "customer"
    STAFF = "staff"
    ADMIN = "admin"


@dataclass
class User:
    id: ObjectId
    name: str
    surname: str
    birth_year: int
    email: str
    password_hash: str
    role: Role
    created_at: datetime
    watchlist: list[ObjectId] = field(default_factory=list)

    def has_role(self, *roles: Role) -> bool:
        return self.role in roles

    @property
    def display_name(self) -> str:
        """First name and the surname's initial, so reviews don't show full names: "Jonas J."."""
        return f"{self.name} {self.surname[0]}."
