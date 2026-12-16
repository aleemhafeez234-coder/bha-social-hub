"""YouTube via the YouTube Data API v3."""
import os
import time
from datetime import datetime
from urllib.parse import urlencode

import httpx

from .. import config, db

API = "https://www.googleapis.com/youtube/v3"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube.readonly",
]


class YouTubeError(Exception):
    pass


def configured() -> bool:
    return bool(config.GOOGLE_CLIENT_ID and config.GOOGLE_CLIENT_SECRET)


def login_url(state: str) -> str:
    q = {
        "client_id": config.GOOGLE_CLIENT_ID, "redirect_uri": config.redirect_uri("youtube"),
        "response_type": "code", "scope": " ".join(SCOPES), "access_type": "offline",
        "prompt": "consent", "include_granted_scopes": "true", "state": state,
    }
    return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(q)}"


async def _token_request(data: dict) -> dict:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post("https://oauth2.googleapis.com/token", data=data)
    d = r.json()
    if "access_token" not in d:
        raise YouTubeError(f"Google login failed: {d}")
    old = db.kv_get("youtube_token") or {}
    d.setdefault("refresh_token", old.get("refresh_token"))
    d["expires_at"] = int(time.time()) + int(d.get("expires_in", 3600)) - 120
    db.kv_set("youtube_token", d)
    return d


async def handle_callback(code: str) -> dict:
    await _token_request({
        "code": code, "client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET,
        "redirect_uri": config.redirect_uri("youtube"), "grant_type": "authorization_code",
    })
    ch = await _api("GET", "channels", params={"part": "snippet,contentDetails", "mine": "true"})
    items = ch.get("items") or []
    if not items:
        raise YouTubeError("That Google account has no YouTube channel. Log in again and pick the channel's account.")
    c = items[0]
    info = {"channel_id": c["id"], "title": c["snippet"]["title"],
            "uploads": c["contentDetails"]["relatedPlaylists"]["uploads"]}
    db.kv_set("youtube_channel", info)
    return info


async def _access_token() -> str:
    t = db.kv_get("youtube_token")
    if not t:
        raise YouTubeError("YouTube is not connected yet. Open the dashboard and click 'Connect YouTube'.")
    if t["expires_at"] < time.time():
        t = await _token_request({
            "client_id": config.GOOGLE_CLIENT_ID, "client_secret": config.GOOGLE_CLIENT_SECRET,
            "refresh_token": t["refresh_token"], "grant_type": "refresh_token",
        })
    return t["access_token"]


async def _api(method: str, path: str, **kw) -> dict:
    tok = await _access_token()
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.request(method, f"{API}/{path}", headers={"Authorization": f"Bearer {tok}"}, **kw)
    d = r.json() if r.content else {}
    if r.status_code >= 400:
        raise YouTubeError(f"YouTube API error ({r.status_code}): {d.get('error', d)}")
    return d


def status() -> dict:
    ch = db.kv_get("youtube_channel")
    return {"connected": bool(ch), "channel": ch and ch["title"]}


async def upload_video(local_path: str, title: str, description: str, tags: list[str] | None = None,
                       short: bool = False, privacy: str = "public") -> dict:
    tok = await _access_token()
    if short and "#shorts" not in (title + description).lower():
        description = (description + "\n\n#Shorts").strip()
    meta = {
        "snippet": {"title": title[:100], "description": description[:5000], "tags": tags or [],
                    "categoryId": "27"},  # 27 = Education
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    size = os.path.getsize(local_path)
    async with httpx.AsyncClient(timeout=1800) as c:
        init = await c.post(
            "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            json=meta,
            headers={"Authorization": f"Bearer {tok}", "X-Upload-Content-Type": "video/*",
                     "X-Upload-Content-Length": str(size)},
        )
        if init.status_code >= 400:
            raise YouTubeError(f"YouTube upload could not start: {init.text}")
        async def stream():  # send the file in pieces so big videos don't fill the server's memory
            with open(local_path, "rb") as f:
                while chunk := f.read(8 * 1024 * 1024):
                    yield chunk

        r = await c.put(init.headers["Location"], content=stream(),
                        headers={"Authorization": f"Bearer {tok}", "Content-Type": "video/*",
                                 "Content-Length": str(size)})
    if r.status_code >= 400:
        raise YouTubeError(f"YouTube upload failed: {r.text}")
    vid = r.json()["id"]
    return {"post_id": vid, "url": f"https://youtu.be/{vid}"}


async def comments(limit: int = 30) -> list[dict]:
    ch = db.kv_get("youtube_channel") or {}
    d = await _api("GET", "commentThreads", params={
        "part": "snippet,replies", "allThreadsRelatedToChannelId": ch.get("channel_id"),
        "maxResults": min(limit, 100), "order": "time",
    })
    out = []
    for t in d.get("items", []):
        top = t["snippet"]["topLevelComment"]
        s = top["snippet"]
        replied = any(r["snippet"].get("authorChannelId", {}).get("value") == ch.get("channel_id")
                      for r in (t.get("replies") or {}).get("comments", []))
        out.append({
            "platform": "youtube", "type": "comment", "id": top["id"], "post_id": s.get("videoId"),
            "from": s.get("authorDisplayName"),
            "is_from_me": s.get("authorChannelId", {}).get("value") == ch.get("channel_id"),
            "already_replied": replied, "text": s.get("textOriginal"), "time": s.get("publishedAt"),
        })
    return out


async def reply_comment(comment_id: str, text: str) -> dict:
    return await _api("POST", "comments", params={"part": "snippet"},
                      json={"snippet": {"parentId": comment_id, "textOriginal": text}})


async def sync_posts(limit: int = 50) -> int:
    ch = db.kv_get("youtube_channel")
    if not ch:
        raise YouTubeError("YouTube is not connected yet.")
    pl = await _api("GET", "playlistItems", params={"part": "contentDetails", "playlistId": ch["uploads"],
                                                     "maxResults": min(limit, 50)})
    ids = [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
    if not ids:
        return 0
    v = await _api("GET", "videos", params={"part": "snippet,statistics", "id": ",".join(ids)})
    posts = []
    for it in v.get("items", []):
        st = it.get("statistics", {})
        posts.append({
            "post_id": it["id"], "caption": it["snippet"]["title"], "kind": "video",
            "created_at": int(datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00")).timestamp()),
            "likes": int(st.get("likeCount", 0)), "comments": int(st.get("commentCount", 0)),
            "views": int(st.get("viewCount", 0)),
        })
    return db.upsert_posts("youtube", posts)
