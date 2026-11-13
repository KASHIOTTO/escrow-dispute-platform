"""Service listings: browse and search (public), create and manage (sellers), save to favourites."""
from __future__ import annotations
import re
from datetime import datetime, timezone
from typing import Annotated, Any, Literal
from uuid import UUID
from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import String, case, cast, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload
from app.api import views
from app.api.deps import CurrentUser, DbSession, OptionalUser
from app.api.users import review_view
from app.db.models import Favorite, Order, Review, Service, User
from app.marketplace import courts, taxonomy

router = APIRouter(prefix="/api/v1", tags=["marketplace"])

TIERS = ("basic", "standard", "premium")
_CID = re.compile(r"^[A-Za-z0-9]{10,100}$")
MAX_IMAGES = 6


class Package(BaseModel):
    tier: Literal["basic", "standard", "premium"]
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=400)
    price_wei: str = Field(description="Price in wei, as a decimal string")
    delivery_days: int = Field(ge=1, le=365)
    revisions: int = Field(default=1, ge=0, le=99)
    features: list[str] = Field(default_factory=list, max_length=12)

    @field_validator("price_wei")
    @classmethod
    def _price(cls, value: str) -> str:
        if not value.isdigit() or int(value) <= 0 or int(value) >= 10**30:
            raise ValueError("must be a positive whole number of wei")
        return str(int(value))

    @field_validator("features")
    @classmethod
    def _features(cls, value: list[str]) -> list[str]:
        return [f.strip()[:80] for f in value if f and f.strip()]


class Faq(BaseModel):
    question: str = Field(min_length=1, max_length=200)
    answer: str = Field(min_length=1, max_length=1000)


class ServiceInput(BaseModel):
    title: str = Field(min_length=8, max_length=120)
    category_slug: str
    subcategory_slug: str
    description: str = Field(min_length=20, max_length=10_000)
    tags: list[str] = Field(default_factory=list, max_length=8)
    images: list[str] = Field(default_factory=list, max_length=MAX_IMAGES)
    packages: list[Package] = Field(min_length=1, max_length=3)
    faqs: list[Faq] = Field(default_factory=list, max_length=10)
    requirements: str = Field(default="", max_length=3000)
    status: Literal["ACTIVE", "PAUSED"] = "ACTIVE"

    @field_validator("title", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(t.strip().lower()[:30] for t in value if t and t.strip()))

    @field_validator("images")
    @classmethod
    def _images(cls, value: list[str]) -> list[str]:
        for cid in value:
            if not _CID.match(cid):
                raise ValueError("every image must be an IPFS CID (upload it with POST /api/v1/ipfs/upload)")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "ServiceInput":
        category = taxonomy.category(self.category_slug)
        if category is None:
            raise ValueError("unknown category")
        if category.subcategory(self.subcategory_slug) is None:
            raise ValueError("unknown subcategory for this category")
        tiers = [p.tier for p in self.packages]
        if len(set(tiers)) != len(tiers):
            raise ValueError("each package tier may appear only once")
        if "basic" not in tiers:
            raise ValueError("a listing needs at least the basic package")
        self.packages.sort(key=lambda p: TIERS.index(p.tier))
        return self


# ------------------------------------------------------------------------------------------- serialisation
def rating_of(service: Service) -> float | None:
    return round(service.rating_sum / service.rating_count, 2) if service.rating_count else None


def service_card(service: Service, seller: User, *, favorite: bool = False) -> dict[str, Any]:
    images = list(service.images or [])
    return {
        "id": str(service.id), "title": service.title, "status": service.status,
        "category_slug": service.category_slug, "category_name": taxonomy.category_name(service.category_slug),
        "subcategory_slug": service.subcategory_slug,
        "subcategory_name": taxonomy.subcategory_name(service.category_slug, service.subcategory_slug),
        "cover_cid": images[0] if images else None, "images": images, "tags": list(service.tags or []),
        "min_price_wei": str(int(service.min_price_wei)), "min_delivery_days": service.min_delivery_days,
        "rating": rating_of(service), "rating_count": service.rating_count,
        "orders_completed": service.orders_completed, "seller": views.user_card(seller), "is_favorite": favorite,
        "created_at": service.created_at.isoformat() if service.created_at else None,
    }


def _apply(service: Service, body: ServiceInput) -> None:
    packages = [p.model_dump() for p in body.packages]
    service.title = body.title
    service.category_slug = body.category_slug
    service.subcategory_slug = body.subcategory_slug
    service.description = body.description
    service.tags = body.tags
    service.images = body.images
    service.packages = packages
    service.faqs = [f.model_dump() for f in body.faqs]
    service.requirements = body.requirements.strip()
    service.status = body.status
    service.min_price_wei = min(int(p["price_wei"]) for p in packages)
    service.min_delivery_days = min(p["delivery_days"] for p in packages)
    service.updated_at = datetime.now(timezone.utc)


async def _favorite_ids(db, user: User | None) -> set[UUID]:
    if user is None:
        return set()
    return set((await db.execute(select(Favorite.service_id).where(Favorite.user_id == user.id))).scalars())


async def _load(db, service_id: UUID) -> Service:
    service = (await db.execute(
        select(Service).where(Service.id == service_id).options(selectinload(Service.seller))
    )).scalar_one_or_none()
    if service is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Listing not found")
    return service


# ------------------------------------------------------------------------------------------------ catalogue
@router.get("/categories", summary="Category tree with the number of active listings in each")
async def list_categories(db: DbSession) -> list[dict[str, Any]]:
    counts: dict[tuple[str, str], int] = {
        (cat, sub): n for cat, sub, n in (await db.execute(
            select(Service.category_slug, Service.subcategory_slug, func.count())
            .where(Service.status == "ACTIVE").group_by(Service.category_slug, Service.subcategory_slug)
        )).all()
    }
    result = []
    for category in taxonomy.CATEGORIES:
        court = courts.court(category.court_key)
        subs = [{"slug": s.slug, "name": s.name, "service_count": counts.get((category.slug, s.slug), 0)}
                for s in category.subcategories]
        result.append({
            "slug": category.slug, "name": category.name, "tagline": category.tagline, "icon": category.icon,
            "court": {"key": court.key, "name": court.name, "address": court.address} if court else None,
            "service_count": sum(s["service_count"] for s in subs), "subcategories": subs,
        })
    return result


@router.get("/services", summary="Browse and search listings")
async def search_services(
    db: DbSession,
    viewer: OptionalUser,
    q: Annotated[str | None, Query(max_length=120)] = None,
    category: str | None = None,
    subcategory: str | None = None,
    seller: Annotated[str | None, Query(description="Seller's username")] = None,
    min_price_wei: Annotated[str | None, Query(pattern=r"^\d{1,30}$")] = None,
    max_price_wei: Annotated[str | None, Query(pattern=r"^\d{1,30}$")] = None,
    max_days: Annotated[int | None, Query(ge=1, le=365)] = None,
    sort: Literal["recommended", "newest", "price_asc", "price_desc", "rating"] = "recommended",
    limit: Annotated[int, Query(ge=1, le=60)] = 24,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    conditions = [Service.status == "ACTIVE"]
    if category:
        conditions.append(Service.category_slug == category)
    if subcategory:
        conditions.append(Service.subcategory_slug == subcategory)
    if seller:
        conditions.append(func.lower(User.username) == seller.lower())
    if min_price_wei:
        conditions.append(Service.min_price_wei >= int(min_price_wei))
    if max_price_wei:
        conditions.append(Service.min_price_wei <= int(max_price_wei))
    if max_days:
        conditions.append(Service.min_delivery_days <= max_days)
    for term in (q or "").split()[:6]:
        like = f"%{term.replace('%', '').replace('_', '')}%"
        conditions.append(or_(
            Service.title.ilike(like), Service.description.ilike(like), cast(Service.tags, String).ilike(like),
            Service.category_slug.ilike(like), Service.subcategory_slug.ilike(like),
            User.username.ilike(like), User.display_name.ilike(like),
        ))

    rating = case((Service.rating_count > 0, Service.rating_sum * 1.0 / Service.rating_count), else_=None)
    ordering = {
        "recommended": (Service.orders_completed.desc(), rating.desc().nulls_last(), Service.created_at.desc()),
        "newest": (Service.created_at.desc(),),
        "price_asc": (Service.min_price_wei.asc(), Service.created_at.desc()),
        "price_desc": (Service.min_price_wei.desc(), Service.created_at.desc()),
        "rating": (rating.desc().nulls_last(), Service.rating_count.desc(), Service.created_at.desc()),
    }[sort]
    base = select(Service).join(User, Service.seller_id == User.id).where(*conditions)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    rows = (await db.execute(
        base.options(selectinload(Service.seller)).order_by(*ordering, Service.id).limit(limit).offset(offset)
    )).scalars().all()
    favorites = await _favorite_ids(db, viewer)
    return {"total": total, "limit": limit, "offset": offset,
            "items": [service_card(s, s.seller, favorite=s.id in favorites) for s in rows]}


@router.get("/services/mine", summary="The signed-in seller's listings (including paused ones)")
async def my_services(user: CurrentUser, db: DbSession) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(Service).where(Service.seller_id == user.id).order_by(Service.created_at.desc())
    )).scalars().all()
    return [service_card(s, user) for s in rows]


@router.get("/favorites", summary="Listings the signed-in user saved")
async def my_favorites(user: CurrentUser, db: DbSession) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(Service).join(Favorite, Favorite.service_id == Service.id).where(Favorite.user_id == user.id)
        .options(selectinload(Service.seller)).order_by(Favorite.created_at.desc())
    )).scalars().all()
    return [service_card(s, s.seller, favorite=True) for s in rows]


@router.get("/services/{service_id}", summary="Listing page: packages, description, FAQ, seller and reviews")
async def get_service(service_id: UUID, db: DbSession, viewer: OptionalUser) -> dict[str, Any]:
    service = await _load(db, service_id)
    if service.status != "ACTIVE" and (viewer is None or viewer.id != service.seller_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Listing not found")
    reviews = (await db.execute(
        select(Review).where(Review.service_id == service.id, Review.reviewer_role == "client")
        .options(selectinload(Review.reviewer)).order_by(Review.created_at.desc()).limit(30)
    )).scalars().all()
    breakdown = {str(stars): 0 for stars in range(5, 0, -1)}
    for stars, count in (await db.execute(
        select(Review.rating, func.count()).where(Review.service_id == service.id, Review.reviewer_role == "client")
        .group_by(Review.rating)
    )).all():
        breakdown[str(stars)] = count
    seller_rating_count, seller_rating_sum = (await db.execute(
        select(func.count(), func.coalesce(func.sum(Review.rating), 0))
        .where(Review.reviewee_id == service.seller_id, Review.reviewer_role == "client")
    )).one()
    seller_completed = (await db.execute(
        select(func.count()).select_from(Order)
        .where(Order.contractor_id == service.seller_id, Order.status == "COMPLETED")
    )).scalar_one()
    court = courts.court_for_category(service.category_slug)
    favorites = await _favorite_ids(db, viewer)
    seller = service.seller
    return {
        **service_card(service, seller, favorite=service.id in favorites),
        "description": service.description, "packages": list(service.packages or []),
        "faqs": list(service.faqs or []), "requirements": service.requirements,
        "court": {"key": court.key, "name": court.name, "address": court.address},
        "is_owner": viewer is not None and viewer.id == service.seller_id,
        "seller_profile": {
            "bio": seller.bio, "languages": seller.languages or [], "skills": seller.skills or [],
            "rating": round(seller_rating_sum / seller_rating_count, 2) if seller_rating_count else None,
            "rating_count": seller_rating_count, "orders_completed": seller_completed,
        },
        "rating_breakdown": breakdown,
        "reviews": [review_view(r, service.title) for r in reviews],
    }


# ------------------------------------------------------------------------------------------------- manage
@router.post("/services", status_code=status.HTTP_201_CREATED, summary="Publish a listing")
async def create_service(body: ServiceInput, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    if not user.username:
        raise HTTPException(status.HTTP_409_CONFLICT, "Choose a username before publishing a listing")
    service = Service(seller_id=user.id, created_at=datetime.now(timezone.utc))
    _apply(service, body)
    db.add(service)
    user.is_seller = True
    await db.commit()
    return service_card(service, user)


@router.put("/services/{service_id}", summary="Edit a listing (its seller only)")
async def update_service(service_id: UUID, body: ServiceInput, user: CurrentUser, db: DbSession) -> dict[str, Any]:
    service = await _load(db, service_id)
    if service.seller_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the seller can edit this listing")
    _apply(service, body)
    await db.commit()
    return service_card(service, user)


@router.delete("/services/{service_id}", status_code=status.HTTP_204_NO_CONTENT,
               summary="Delete a listing (its seller only). Existing orders keep their terms.")
async def delete_service(service_id: UUID, user: CurrentUser, db: DbSession) -> Response:
    service = await _load(db, service_id)
    if service.seller_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the seller can delete this listing")
    await db.delete(service)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/services/{service_id}/favorite", status_code=status.HTTP_204_NO_CONTENT, summary="Save a listing")
async def add_favorite(service_id: UUID, user: CurrentUser, db: DbSession) -> Response:
    await _load(db, service_id)
    await db.execute(insert(Favorite).values(user_id=user.id, service_id=service_id)
                     .on_conflict_do_nothing(constraint="unique_favorite"))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/services/{service_id}/favorite", status_code=status.HTTP_204_NO_CONTENT,
               summary="Remove a saved listing")
async def remove_favorite(service_id: UUID, user: CurrentUser, db: DbSession) -> Response:
    favorite = (await db.execute(
        select(Favorite).where(Favorite.user_id == user.id, Favorite.service_id == service_id)
    )).scalar_one_or_none()
    if favorite is not None:
        await db.delete(favorite)
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
