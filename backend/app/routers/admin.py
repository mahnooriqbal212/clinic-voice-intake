"""Admin endpoints: staff accounts. Every endpoint here is for admin only.

The role check sits on the router itself, so no endpoint in this file can forget it.
"""

from http import HTTPStatus

from fastapi import APIRouter, Depends, Response

from app.db.models import UserRole
from app.db.session import DbSession
from app.schemas.staff import CreatedStaffAccount, NewStaffRequest, StaffAccount
from app.security.dependencies import CurrentUser, require_role
from app.services.staff import create_staff_account

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_role(UserRole.ADMIN))])

# Replies that carry a temporary password must never be kept by a browser or proxy cache
NO_STORE = {"Cache-Control": "no-store"}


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
