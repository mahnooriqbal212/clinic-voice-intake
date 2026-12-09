"""Admin endpoints: staff accounts and the audit log. Every endpoint here is for admin only.

The role check sits on the router itself, so no endpoint in this file can forget it. It runs before the
account lookup, so other roles get 403 without learning whether an account exists.
"""

import uuid
from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from app.db.models import User, UserRole
from app.db.redis import RedisClient
from app.db.session import DbSession
from app.schemas.audit import AuditLogQuery, AuditPage
from app.schemas.staff import (
    CreatedStaffAccount,
    NewStaffRequest,
    StaffAccount,
    StaffListItem,
    TemporaryPasswordReply,
)
from app.security.dependencies import CurrentUser, require_role
from app.services.audit import read_audit_page
from app.services.staff import (
    create_staff_account,
    get_managed_account,
    list_staff_accounts,
    reset_staff_password,
    set_account_active,
    unlock_staff_account,
)

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role(UserRole.ADMIN))])

# Replies that carry a temporary password must never be kept by a browser or proxy cache
NO_STORE = {"Cache-Control": "no-store"}


async def load_managed_account(account_id: uuid.UUID, db: DbSession) -> User:
    """The doctor or receptionist account named in the URL (404 for an unknown id or an admin account)."""
    return await get_managed_account(db, account_id)


ManagedAccount = Annotated[User, Depends(load_managed_account)]


# --- staff accounts ---


@router.post("/staff", status_code=HTTPStatus.CREATED)
async def create_staff(
    body: NewStaffRequest, admin: CurrentUser, db: DbSession, response: Response
) -> CreatedStaffAccount:
    """Create a doctor or receptionist account. The temporary password is shown in this reply only.

    The person must choose their own password at first login. An email already in use replies 409.
    """
    new_account = await create_staff_account(db, admin, body.email, body.full_name, body.role)
    await db.commit()
    response.headers.update(NO_STORE)
    return CreatedStaffAccount(
        account=StaffAccount.model_validate(new_account.user), temporary_password=new_account.temporary_password
    )


@router.get("/staff")
async def list_staff(db: DbSession, redis: RedisClient) -> list[StaffListItem]:
    """Every doctor and receptionist account, by role and then name, with how long each login stays locked."""
    return [
        StaffListItem(account=StaffAccount.model_validate(item.user), locked_seconds=item.locked_seconds)
        for item in await list_staff_accounts(db, redis)
    ]


@router.post("/staff/{account_id}/disable")
async def disable_staff(account: ManagedAccount, admin: CurrentUser, db: DbSession) -> StaffAccount:
    """Switch an account off. Its tokens stop working at once; its history stays."""
    set_account_active(db, admin, account, active=False)
    await db.commit()
    return StaffAccount.model_validate(account)


@router.post("/staff/{account_id}/enable")
async def enable_staff(account: ManagedAccount, admin: CurrentUser, db: DbSession) -> StaffAccount:
    """Switch an account back on. The person logs in again."""
    set_account_active(db, admin, account, active=True)
    await db.commit()
    return StaffAccount.model_validate(account)


@router.post("/staff/{account_id}/reset-password")
async def reset_password(
    account: ManagedAccount, admin: CurrentUser, db: DbSession, redis: RedisClient, response: Response
) -> TemporaryPasswordReply:
    """Give the account a new temporary password, shown in this reply only.

    Ends the person's current logins and any login lock; they choose their own password at next login.
    """
    temporary_password = await reset_staff_password(db, redis, admin, account)
    await db.commit()
    response.headers.update(NO_STORE)
    return TemporaryPasswordReply(temporary_password=temporary_password)


@router.post("/staff/{account_id}/unlock", status_code=HTTPStatus.NO_CONTENT)
async def unlock_staff(account: ManagedAccount, admin: CurrentUser, db: DbSession, redis: RedisClient) -> None:
    """End a login lock early, so the person can try again at once."""
    await unlock_staff_account(db, redis, admin, account)
    await db.commit()


# --- audit log ---


@router.get("/audit-log")
async def read_audit_log(query: Annotated[AuditLogQuery, Query()], db: DbSession) -> AuditPage:
    """Read the audit log, newest first, with optional filters. It never holds medical details."""
    return await read_audit_page(db, query)
