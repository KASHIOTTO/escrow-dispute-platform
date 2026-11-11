"""Accounts: the signed-in user's own profile, and public profiles. Email is only ever returned to its owner."""
from __future__ import annotations
import re
from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, HTTPException, Path, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload
from web3 import Web3
from app.api import schemas, views
from app.api.deps import CurrentUser, DbSession
from app.db.models import Order, Review, Service, User

router = APIRouter(prefix="/api/v1/users", tags=["users"])
profiles_router = APIRouter(prefix="/api/v1/profiles", tags=["users"])

_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_CID = re.compile(r"^[A-Za-z0-9]{10,100}$")
ADDRESS_PATTERN = r"^0x[0-9a-fA-F]{40}$"
LANGUAGE_LEVELS = ("Basic", "Conversational", "Fluent", "Native")


class Language(BaseModel):
    language: str = Field(min_length=1, max_length=40)
    level: str = Field(default="Fluent")

    @field_validator("level")
    @classmethod
    def _level(cls, value: str) -> str:
        if value not in LANGUAGE_LEVELS:
            raise ValueError(f"must be one of {', '.join(LANGUAGE_LEVELS)}")
        return value


class Education(BaseModel):
    school: str = Field(min_length=1, max_length=120)
    degree: str = Field(default="", max_length=120)
    year: int | None = Field(default=None, ge=1950, le=2100)


class Certification(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    issuer: str = Field(default="", max_length=120)
    year: int | None = Field(default=None, ge=1950, le=2100)


class ProfileUpdate(BaseModel):
    """Only the fields present in the request are changed; null clears an optional field."""

    username: str | None = Field(default=None, description="3-50 letters, digits, '_', '.' or '-'; null clears it")
    email: str | None = Field(default=None, max_length=255, description="null clears it")
    display_name: str | None = Field(default=None, max_length=80)
    headline: str | None = Field(default=None, max_length=140)
    bio: str | None = Field(default=None, max_length=5000)
    country: str | None = Field(default=None, max_length=60)
    website: str | None = Field(default=None, max_length=255)
    avatar_cid: str | None = Field(default=None, max_length=100)
    languages: list[Language] | None = Field(default=None, max_length=10)
    skills: list[str] | None = Field(default=None, max_length=30)
    education: list[Education] | None = Field(default=None, max_length=10)
    certifications: list[Certification] | None = Field(default=None, max_length=10)
    is_seller: bool | None = None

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

    @field_validator("avatar_cid")
    @classmethod
    def _avatar(cls, value: str | None) -> str | None:
        if value is not None and not _CID.match(value):
            raise ValueError("must be an IPFS CID")
        return value

    @field_validator("website")
    @classmethod
    def _website(cls, value: str | None) -> str | None:
        if value and not value.lower().startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value or None

    @field_validator("skills")
    @classmethod
    def _skills(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = [s.strip()[:40] for s in value if s and s.strip()]
        return list(dict.fromkeys(cleaned))


_JSON_LIST_FIELDS = {"languages", "skills", "education", "certifications"}
_NOT_NULLABLE = {"is_seller"} | _JSON_LIST_FIELDS


@router.get("/me", response_model=schemas.UserProfile, summary="The signed-in user's profile")
async def get_me(user: CurrentUser) -> schemas.UserProfile:
    return views.user_profile(user)


@router.patch("/me", response_model=schemas.UserProfile, summary="Update the signed-in user's profile",
              responses={409: {"description": "Username or email already taken"}})
async def update_me(body: ProfileUpdate, user: CurrentUser, db: DbSession) -> schemas.UserProfile:
    for field in body.model_fields_set:  # only fields present in the request; null clears
        value: Any = getattr(body, field)
        if value is None and field in _NOT_NULLABLE:
            value = False if field == "is_seller" else []
        if field in _JSON_LIST_FIELDS and field != "skills":
            value = [item.model_dump() for item in value]
        setattr(user, field, value)
    if user.username and user.onboarded_at is None:
        user.onboarded_at = datetime.now(timezone.utc)  # choosing a username completes sign-up
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        taken = "email" if "email" in str(exc.orig) else "username"
        raise HTTPException(status.HTTP_409_CONFLICT, f"That {taken} is already taken") from exc
    await db.refresh(user)
    return views.user_profile(user)


@router.get("/{wallet_address}", response_model=schemas.UserPublic, summary="Public card of a wallet")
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


async def find_user(db, handle: str) -> User | None:
    """Resolve a username or a wallet address to an account."""
    handle = handle.strip()
    if re.match(ADDRESS_PATTERN, handle):
        query = select(User).where(User.wallet_address == Web3.to_checksum_address(handle))
    else:
        query = select(User).where(func.lower(User.username) == handle.lower())
    return (await db.execute(query)).scalars().first()


def review_view(review: Review, service_title: str | None = None) -> dict:
    return {
        "id": str(review.id), "order_id": str(review.order_id), "rating": review.rating, "comment": review.comment,
        "reviewer_role": review.reviewer_role, "reviewer": views.user_card(review.reviewer),
        "service_id": str(review.service_id) if review.service_id else None, "service_title": service_title,
        "created_at": review.created_at.isoformat() if review.created_at else None,
    }


@profiles_router.get("/{handle}", summary="Public profile page: about, stats, listings and reviews")
async def get_profile(handle: str, db: DbSession) -> dict:
    from app.api.services import service_card  # local import: services imports this module's helpers

    user = await find_user(db, handle)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user")

    services = (await db.execute(
        select(Service).where(Service.seller_id == user.id, Service.status == "ACTIVE")
        .order_by(Service.orders_completed.desc(), Service.created_at.desc())
    )).scalars().all()
    reviews = (await db.execute(
        select(Review).where(Review.reviewee_id == user.id).options(selectinload(Review.reviewer))
        .order_by(Review.created_at.desc()).limit(30)
    )).scalars().all()
    titles = {s.id: s.title for s in services}
    as_seller = [r for r in reviews if r.reviewer_role == "client"]
    rating_count, rating_sum = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Review.rating), 0))
        .where(Review.reviewee_id == user.id, Review.reviewer_role == "client")
    )).one()
    completed_as_seller = (await db.execute(
        select(func.count()).select_from(Order).where(Order.contractor_id == user.id, Order.status == "COMPLETED")
    )).scalar_one()
    completed_as_client = (await db.execute(
        select(func.count()).select_from(Order).where(Order.client_id == user.id, Order.status == "COMPLETED")
    )).scalar_one()
    return {
        **views.user_card(user),
        "bio": user.bio, "website": user.website, "languages": user.languages or [], "skills": user.skills or [],
        "education": user.education or [], "certifications": user.certifications or [],
        "stats": {
            "rating": round(rating_sum / rating_count, 2) if rating_count else None,
            "rating_count": rating_count,
            "orders_completed_as_seller": completed_as_seller,
            "orders_completed_as_client": completed_as_client,
        },
        "services": [service_card(s, user) for s in services],
        "reviews": [review_view(r, titles.get(r.service_id)) for r in as_seller],
        "reviews_as_client": [review_view(r) for r in reviews if r.reviewer_role == "contractor"],
    }
