"""IPFS helpers: authenticated uploads (to obtain a CID for the spec's JSON endpoints) and a cached read-through."""
from __future__ import annotations
from typing import Annotated
from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel
from app.api.deps import CurrentUser
from app.api.routes import PinFile, get_ipfs_pinner
from app.core.config import env_str
from app.services.ipfs import cache_get

router = APIRouter(prefix="/api/v1/ipfs", tags=["ipfs"])

DEFAULT_GATEWAY = "https://gateway.pinata.cloud"
# Types a browser may render inline from the API origin; everything else is served as a download.
# SVG is safe here only because of the `sandbox` CSP below (scripts in it never run) and because pages embed it
# with <img>, which does not execute scripts either.
_INLINE_TYPES = {"application/pdf", "image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml",
                 "text/plain", "application/json"}


class UploadResponse(BaseModel):
    cid: str
    ipfs_url: str
    gateway_url: str
    filename: str | None
    content_type: str | None
    size_bytes: int | None


def gateway_url(cid: str) -> str:
    return f"{env_str('IPFS_GATEWAY_URL', DEFAULT_GATEWAY).rstrip('/')}/ipfs/{cid}"


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_201_CREATED,
             summary="Pin a file to IPFS and return its CID (deliverable attachments, evidence files)")
async def upload(
    user: CurrentUser,
    pin_file: Annotated[PinFile, Depends(get_ipfs_pinner)],
    file: Annotated[UploadFile, File(description="File to pin")],
) -> UploadResponse:
    cid = await pin_file(file, {"uploaded_by": user.wallet_address, "original_filename": file.filename,
                                "content_type": file.content_type}, name=file.filename)
    return UploadResponse(cid=cid, ipfs_url=f"ipfs://{cid}", gateway_url=gateway_url(cid), filename=file.filename,
                          content_type=file.content_type, size_bytes=file.size)


@router.get("/{cid}", summary="Fetch a pinned file: served from the local cache, else redirected to the gateway",
            response_class=FileResponse, responses={307: {"description": "Not cached: redirect to the IPFS gateway"}})
async def fetch(cid: str = Path(pattern=r"^[A-Za-z0-9]{10,100}$")):
    cached = cache_get(cid)
    if cached is None:
        return RedirectResponse(gateway_url(cid), status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    path, meta = cached
    content_type = str(meta.get("content_type") or "application/octet-stream")
    disposition = "inline" if content_type in _INLINE_TYPES else "attachment"
    filename = str(meta.get("filename") or cid).replace('"', "")
    if not path.exists():  # pragma: no cover - race with cache cleanup
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not cached")
    return FileResponse(
        path,
        media_type=content_type if disposition == "inline" else "application/octet-stream",
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            # User-supplied content: never let it run script on the API origin.
            "Content-Security-Policy": "sandbox; default-src 'none'; img-src 'self'; style-src 'unsafe-inline'",
            "Cache-Control": "public, max-age=31536000, immutable",  # content-addressed: never changes
        },
    )