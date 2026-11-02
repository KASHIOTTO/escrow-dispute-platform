"""User profiles (spec: REST endpoints for user profiles). Email is only ever returned to its owner."""
from __future__ import annotations
import re
from fastapi import APIRouter, HTTPException, Path, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from web3 import Web3
from app.api import schemas, views
from app.api.deps import CurrentUser, DbSession
from app.db.models import User

router = APIRouter(prefix="/api/v1/users", tags=["users"])

_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
ADDRESS_PATTERN = r"^0x[0-9a-fA-F]{40}$"


class ProfileUpdate(BaseModel):
    username: str | None = Field(default=None, description="3-50 letters, digits, '_', '.' or '-'; null clears it")
    email: str | None = Field(default=None, max_length=255, description="null clears it")

    @field_validator("username")
    @classmethod
    def _username(cls, value: str | None) -> str | None:
        if value is not None and not _USERNAME.match(value):
            raise ValueError("must be 3-50 characters: letters, digits, '_', '.' or '-'")
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        if value is not None and not _EMAIL.match(value):
            raise ValueError("is not a valid email address")
        return value


@router.get("/me", response_model=schemas.UserProfile, summary="The signed-in user's profile")
async def get_me(user: CurrentUser) -> schemas.UserProfile:
    return views.user_profile(user)


@router.patch("/me", response_model=schemas.UserProfile, summary="Update username and/or email")
async def update_me(body: ProfileUpdate, user: CurrentUser, db: DbSession) -> schemas.UserProfile:
    for field in body.model_fields_set:  # only fields present in the request; null clears
        setattr(user, field, getattr(body, field))
    await db.commit()
    await db.refresh(user)
    return views.user_profile(user)


@router.get("/{wallet_address}", response_model=schemas.UserPublic, summary="Public profile of a wallet")
async def get_user(
    user: CurrentUser,
    db: DbSession,
    wallet_address: str = Path(pattern=ADDRESS_PATTERN),
) -> schemas.UserPublic:
    found = (await db.execute(
        select(User).where(User.wallet_address == Web3.to_checksum_address(wallet_address))
    )).scalar_one_or_none()
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No user with this wallet address")
    return views.user_public(found)