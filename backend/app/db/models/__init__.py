"""All database tables. Importing this package registers every table on Base.metadata."""

from app.db.models.user import User, UserRole

__all__ = ["User", "UserRole"]
