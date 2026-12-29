import json
from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update

from backend.auth import (
    AuthenticatedUser,
    get_current_user,
    require_admin
)
from backend.core.enums import AccountStatus, UserRole
from backend.db import create_session
from backend.models.accounts import Account, User, Verification
from backend.models.risk import AuditLog


router = APIRouter(tags=["Verification"])


# simulated verification request
class VerificationRequest(BaseModel):
    confirm_sandbox: Literal[True]


# notes provided by the admin when reviewing
class VerificationDecision(BaseModel):
    notes: str = Field(min_length=1, max_length=500)


# verification data returned to the frontend
class VerificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    status: str
    notes: str | None
    created_at: datetime


class VerificationQueueItem(VerificationRead):
    email: str


# return the user's most recent verification request
def latest_verification(session, user_id):
    return session.scalar(
        select(Verification)
        .where(Verification.user_id == user_id)
        .order_by(
            Verification.created_at.desc(),
            Verification.id.desc()
        )
        .limit(1)
    )


# get verification status for the logged in user
@router.get(
    "/verification/me",
    response_model=VerificationRead | None
)
def get_verification(
    user: AuthenticatedUser = Depends(get_current_user)
):
    with create_session() as session:
        record = latest_verification(session, user.id)

        if record is None:
            return None

        return VerificationRead.model_validate(record)


# allow customers to request verification
@router.post(
    "/verification/request",
    status_code=201,
    response_model=VerificationRead
)
def request_verification(
    data: VerificationRequest,
    user: AuthenticatedUser = Depends(get_current_user)
):
    if user.role != UserRole.CUSTOMER:
        raise HTTPException(
            status_code=403,
            detail="Customer access required"
        )

    with create_session() as session:

        # lock the user to prevent duplicate requests
        session.scalar(
            select(User)
            .where(User.id == user.id)
            .with_for_update()
        )

        existing = latest_verification(session, user.id)

        if existing and existing.status in ["pending", "approved"]:
            raise HTTPException(
                status_code=409,
                detail="Verification already submitted or approved"
            )

        record = Verification(
            user_id=user.id,
            status="pending"
        )

        session.add(record)
        session.flush()

        # log when the user submitted verification
        session.add(
            AuditLog(
                actor_user_id=user.id,
                action="verification.requested",
                entity_type="verification",
                entity_id=str(record.id),
                metadata_json="{}"
            )
        )

        session.commit()
        session.refresh(record)

        return VerificationRead.model_validate(record)


# show pending requests to admins
@router.get(
    "/admin/verifications",
    response_model=list[VerificationQueueItem]
)
def get_verification_queue(
    admin: AuthenticatedUser = Depends(require_admin)
):
    with create_session() as session:

        rows = session.execute(
            select(Verification, User.email)
            .join(User, User.id == Verification.user_id)
            .where(Verification.status == "pending")
            .order_by(Verification.created_at)
        ).all()

        return [
            VerificationQueueItem(
                **VerificationRead.model_validate(record).model_dump(),
                email=email
            )
            for record, email in rows
        ]


# shared logic for approving and rejecting verification
def resolve_verification(
    verification_id,
    decision,
    notes,
    admin
):
    with create_session() as session:

        user_id = session.scalar(
            select(Verification.user_id)
            .where(Verification.id == verification_id)
        )

        if user_id is None:
            raise HTTPException(
                status_code=404,
                detail="Verification request not found"
            )

        if user_id == admin.id:
            raise HTTPException(
                status_code=403,
                detail="Cannot review your own verification"
            )

        # lock the customer and verification during review
        session.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
        )

        record = session.scalar(
            select(Verification)
            .where(Verification.id == verification_id)
            .with_for_update()
        )

        if record is None:
            raise HTTPException(
                status_code=404,
                detail="Verification request not found"
            )

        if record.status != "pending":
            raise HTTPException(
                status_code=409,
                detail="Verification already reviewed"
            )

        record.status = decision
        record.notes = notes

        # only verify unverified accounts
        # dont override frozen or closed accounts
        if decision == "approved":
            session.execute(
                update(Account)
                .where(
                    Account.owner_id == record.user_id,
                    Account.status == AccountStatus.UNVERIFIED,
                    Account.is_sandbox.is_(True),
                    Account.is_system_clearing.is_(False)
                )
                .values(status=AccountStatus.VERIFIED)
            )

        # keep track of which admin made the decision
        session.add(
            AuditLog(
                actor_user_id=admin.id,
                action=f"verification.{decision}",
                entity_type="verification",
                entity_id=str(record.id),
                metadata_json=json.dumps({
                    "status": decision,
                    "notes": notes
                })
            )
        )

        session.commit()
        session.refresh(record)

        return VerificationRead.model_validate(record)


@router.post(
    "/admin/verifications/{verification_id}/approve",
    response_model=VerificationRead
)
def approve_verification(
    verification_id: UUID,
    data: VerificationDecision,
    admin: AuthenticatedUser = Depends(require_admin)
):
    return resolve_verification(
        verification_id,
        "approved",
        data.notes,
        admin
    )


@router.post(
    "/admin/verifications/{verification_id}/reject",
    response_model=VerificationRead
)
def reject_verification(
    verification_id: UUID,
    data: VerificationDecision,
    admin: AuthenticatedUser = Depends(require_admin)
):
    return resolve_verification(
        verification_id,
        "rejected",
        data.notes,
        admin
    )