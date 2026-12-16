"""TikTok via the official Content Posting API + Display API."""
import asyncio
import os
import time
from urllib.parse import urlencode

import httpx

from .. import config, db

API = "https://open.tiktokapis.com/v2"
SCOPES = ["user.info.basic", "user.info.stats", "video.publish", "video.upload", "video.list"]


class TikTokError(Exception):
    pass


def configured() -> bool:
    return bool(config.TIKTOK_CLIENT_KEY and config.TIKTOK_CLIENT_SECRET)


def login_url(state: str) -> str:
    q = {
        "client_key": config.TIKTOK_CLIENT_KEY, "scope": ",".join(SCOPES), "response_type": "code",
        "redirect_uri": config.redirect_uri("tiktok"), "state": state,
    }
    return f"https://www.tiktok.com/v2/auth/authorize/?{urlencode(q)}"


async def _token_request(data: dict) -> dict:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{API}/oauth/token/", data=data,
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
    d = r.json()
    if "access_token" not in d:
        raise TikTokError(f"TikTok login failed: {d}")
    d["expires_at"] = int(time.time()) + int(d.get("expires_in", 86400)) - 120
    db.kv_set("tiktok_token", d)
    return d


async def handle_callback(code: str) -> dict:
    await _token_request({
        "client_key": config.TIKTOK_CLIENT_KEY, "client_secret": config.TIKTOK_CLIENT_SECRET,
        "code": code, "grant_type": "authorization_code", "redirect_uri": config.redirect_uri("tiktok"),
    })
    info = await _api("GET", "user/info/", params={"fields": "open_id,display_name,username"})
    user = (info.get("data") or {}).get("user", {})
    db.kv_set("tiktok_user", user)
    return user


async def _access_token() -> str:
    t = db.kv_get("tiktok_token")
    if not t:
        raise TikTokError("TikTok is not connected yet. Open the dashboard and click 'Connect TikTok'.")
    if t["expires_at"] < time.time():
        t = await _token_request({
            "client_key": config.TIKTOK_CLIENT_KEY, "client_secret": config.TIKTOK_CLIENT_SECRET,
            "grant_type": "refresh_token", "refresh_token": t["refresh_token"],
        })
    return t["access_token"]


async def _api(method: str, path: str, **kw) -> dict:
    tok = await _access_token()
    headers = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=UTF-8"}
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.request(method, f"{API}/{path}", headers=headers, **kw)
    d = r.json()
    err = d.get("error") or {}
    if err.get("code") not in (None, "ok"):
        raise TikTokError(f"TikTok API error: {err}")
    return d


def status() -> dict:
    u = db.kv_get("tiktok_user")
    return {"connected": bool(db.kv_get("tiktok_token")), "username": u and (u.get("username") or u.get("display_name")),
            "privacy_mode": config.TIKTOK_PRIVACY}


async def publish_video(local_path: str, caption: str) -> dict:
    info = await _api("POST", "post/publish/creator_info/query/", json={})
    options = (info.get("data") or {}).get("privacy_level_options") or []
    privacy = config.TIKTOK_PRIVACY if config.TIKTOK_PRIVACY in options or not options else options[-1]

    size = os.path.getsize(local_path)
    if size <= 64 * 1024 * 1024:
        chunk, count = size, 1
    else:
        chunk = 10 * 1024 * 1024
        count = size // chunk  # TikTok: the last chunk takes the remainder
    init = await _api("POST", "post/publish/video/init/", json={
        "post_info": {"title": caption[:2200], "privacy_level": privacy, "disable_comment": False,
                      "disable_duet": False, "disable_stitch": False},
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                        "total_chunk_count": count},
    })
    data = init["data"]
    upload_url, publish_id = data["upload_url"], data["publish_id"]
    async with httpx.AsyncClient(timeout=900) as c:
        with open(local_path, "rb") as f:
            for i in range(count):
                start = i * chunk
                end = size - 1 if i == count - 1 else start + chunk - 1
                f.seek(start)
                body = f.read(end - start + 1)
                r = await c.put(upload_url, content=body, headers={
                    "Content-Type": "video/mp4", "Content-Length": str(len(body)),
                    "Content-Range": f"bytes {start}-{end}/{size}",
                })
                if r.status_code >= 400:
                    raise TikTokError(f"TikTok upload failed: {r.text}")
    # Wait briefly for TikTok to finish processing
    final = {}
    for _ in range(24):
        await asyncio.sleep(5)
        st = await _api("POST", "post/publish/status/fetch/", json={"publish_id": publish_id})
        final = st.get("data") or {}
        if final.get("status") in ("PUBLISH_COMPLETE", "FAILED"):
            break
    if final.get("status") == "FAILED":
        raise TikTokError(f"TikTok rejected the video: {final.get('fail_reason')}")
    ids = final.get("publicaly_available_post_id") or final.get("publicly_available_post_id") or []
    return {"post_id": str(ids[0]) if ids else publish_id, "publish_id": publish_id,
            "status": final.get("status", "PROCESSING"), "privacy": privacy}


async def sync_posts(limit: int = 20) -> int:
    d = await _api("POST", "video/list/?fields=id,title,create_time,view_count,like_count,comment_count,share_count",
                   json={"max_count": min(limit, 20)})
    posts = []
    for v in (d.get("data") or {}).get("videos", []):
        posts.append({"post_id": v["id"], "caption": v.get("title"), "created_at": v["create_time"], "kind": "video",
                      "likes": v.get("like_count", 0), "comments": v.get("comment_count", 0),
                      "shares": v.get("share_count", 0), "views": v.get("view_count", 0)})
    return db.upsert_posts("tiktok", posts)


COMMENTS_NOTE = (
    "TikTok's public developer API does not let apps read or reply to comments or direct messages "
    "on a personal developer app. Reply on TikTok directly; everything else (posting, scheduling, "
    "best-time analytics) works."
)
