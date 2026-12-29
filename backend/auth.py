"""Authentication and authorization for LedgerFlow.

Main use: register and log in users, then validate JWT bearer tokens for protected
routes. This module is used by backend/accounts.py, backend/history.py, and
frontend/app/AuthGate.tsx; it depends on backend/db.py and backend/models/.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv
import jwt
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from backend.db import create_session, get_engine
from backend.models import User
from backend.core.enums import UserRole 

engine = get_engine()
router = APIRouter(prefix="/auth", tags=["Authentication"])

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

SECRET_KEY = os.environ["JWT_SECRET"]

ALGORITHM = "HS256"

password_hasher = PasswordHash.recommended()
# A precomputed hash keeps failed usernames and passwords from exposing timing differences.
dummy_hash = password_hasher.hash("unused-dummy-password")
bearer = HTTPBearer(auto_error=False)


# login and registration request fields
class Credentials(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


# create a new user account with a securely hashed password
@router.post("/register", status_code=201)
def register(data: Credentials):
    with create_session() as session:
        # Normalize email spelling so "User@example.com" and "user@example.com" share an account.
        user = User(
            email=data.email.lower(),
            password_hash=password_hasher.hash(data.password)
        )

        session.add(user)

        try:
            session.commit()
            session.refresh(user)

        except IntegrityError:
            # A unique constraint on email is the authoritative duplicate-account check.
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail="Account already exists"
            )

        return {
            "id": str(user.id),
            "email": user.email,
            "message": "Account created successfully"
        }


# verify credentials and issue a short-lived bearer token
@router.post("/login")
def login(data: Credentials):
    with create_session() as session:
        # A missing user still goes through password verification using dummy_hash above.
        user = session.scalar(
            select(User).where(
                User.email == data.email.lower()
            )
        )

        valid = password_hasher.verify(
            data.password,
            user.password_hash if user else dummy_hash
        )

        if not user or not valid:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )

        token = jwt.encode(
            {
                "sub": str(user.id),
                # The API expires sessions after 30 minutes; the frontend does not refresh tokens.
                "exp": datetime.now(timezone.utc)
                + timedelta(minutes=30)
            },
            SECRET_KEY,
            algorithm=ALGORITHM
        )

        return {
            "access_token": token,
            "token_type": "bearer"
        }


# authenticated user identity returned by protected endpoints
class AuthenticatedUser(BaseModel):
    id: uuid.UUID
    email: EmailStr
    role: UserRole


# decode the bearer token and load the current database user
def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
) -> AuthenticatedUser:

    # Reuse one exception object to keep missing, malformed, expired, and unknown users consistent.
    unauthorized = HTTPException(
        status_code=401,
        detail="Invalid or expired token",
        headers={"WWW-Authenticate": "Bearer"}
    )

    if credentials is None:
        raise unauthorized

    try:
        payload = jwt.decode(
            credentials.credentials,
            SECRET_KEY,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub"]}
        )

        user_id = uuid.UUID(payload["sub"])

    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized

    with create_session() as session:
        user = session.get(User, user_id)

        if user is None:
            raise unauthorized

        return AuthenticatedUser(
            id=user.id,
            email=user.email,
            role=user.role
        )


# return the authenticated user's profile for the current bearer token
@router.get("/me", response_model=AuthenticatedUser)
def current_user(
    user: AuthenticatedUser = Depends(get_current_user)
):
    return user

# check if the logged in user is an admin
def require_admin(
    user: AuthenticatedUser = Depends(get_current_user)
) -> AuthenticatedUser:

    if user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )

    return user