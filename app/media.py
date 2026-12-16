"""Media storage. Instagram, Facebook and TikTok fetch media from a public URL,
so every file is stored here and served at {BASE_URL}/media/<id>.<ext>."""
import base64
import mimetypes
import os
import secrets

import httpx

from . import config, db

MAX_BYTES = 1024 * 1024 * 1024  # 1 GB


def _ext_for(mime: str, fallback_name: str = "") -> str:
    ext = os.path.splitext(fallback_name)[1].lower()
    if ext in {".jpg", ".jpeg", ".png", ".mp4", ".mov", ".webp", ".gif"}:
        return ext
    guess = mimetypes.guess_extension(mime or "") or ".bin"
    return ".jpg" if guess == ".jpe" else guess


def save_bytes(data: bytes, mime: str, original_name: str = "") -> dict:
    if len(data) > MAX_BYTES:
        raise ValueError("File is larger than 1 GB.")
    mid = secrets.token_urlsafe(10)
    filename = mid + _ext_for(mime, original_name)
    with open(os.path.join(config.MEDIA_DIR, filename), "wb") as f:
        f.write(data)
    db.media_add(mid, filename, mime, len(data))
    return describe(mid)


def _new_file(mime: str, original_name: str) -> tuple[str, str, str]:
    mid = secrets.token_urlsafe(10)
    filename = mid + _ext_for(mime, original_name)
    return mid, filename, os.path.join(config.MEDIA_DIR, filename)


def save_stream(fileobj, mime: str, original_name: str = "") -> dict:
    """Copy an uploaded file to disk in pieces (keeps memory low on small servers)."""
    mid, filename, path = _new_file(mime, original_name)
    size = 0
    with open(path, "wb") as out:
        while chunk := fileobj.read(4 * 1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                out.close()
                os.remove(path)
                raise ValueError("File is larger than 1 GB.")
            out.write(chunk)
    db.media_add(mid, filename, mime, size)
    return describe(mid)


async def save_from_url(url: str) -> dict:
    async with httpx.AsyncClient(follow_redirects=True, timeout=600) as c:
        async with c.stream("GET", url) as r:
            r.raise_for_status()
            mime = r.headers.get("content-type", "application/octet-stream").split(";")[0]
            mid, filename, path = _new_file(mime, url.split("?")[0])
            size = 0
            with open(path, "wb") as out:
                async for chunk in r.aiter_bytes(4 * 1024 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        out.close()
                        os.remove(path)
                        raise ValueError("File is larger than 1 GB.")
                    out.write(chunk)
    db.media_add(mid, filename, mime, size)
    return describe(mid)


def save_base64(b64: str, mime: str, name: str = "") -> dict:
    if "," in b64 and b64.startswith("data:"):
        b64 = b64.split(",", 1)[1]
    return save_bytes(base64.b64decode(b64), mime, name)


def describe(mid: str) -> dict:
    m = db.media_get(mid)
    if not m:
        raise ValueError(f"No media with id {mid}")
    return {
        "media_id": mid,
        "url": f"{config.BASE_URL}/media/{m['filename']}",
        "path": os.path.join(config.MEDIA_DIR, m["filename"]),
        "mime": m["mime"],
        "size_bytes": m["size"],
        "is_video": (m["mime"] or "").startswith("video/") or m["filename"].endswith((".mp4", ".mov")),
    }


async def resolve(media: str) -> dict:
    """Accepts a media_id from this server OR any public URL; always returns a local copy."""
    if media.startswith("http://") or media.startswith("https://"):
        prefix = f"{config.BASE_URL}/media/"
        if media.startswith(prefix):
            mid = os.path.splitext(media[len(prefix):])[0]
            return describe(mid)
        return await save_from_url(media)
    return describe(media)
