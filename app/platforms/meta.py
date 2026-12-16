"""Facebook Page + Instagram (Professional account linked to the Page) via the Meta Graph API."""
import asyncio
import time
from datetime import datetime
from urllib.parse import urlencode

import httpx

from .. import config, db

GRAPH = f"https://graph.facebook.com/{config.META_GRAPH_VERSION}"

SCOPES = [
    "pages_show_list", "pages_read_engagement", "pages_manage_posts", "pages_manage_engagement",
    "pages_read_user_content", "pages_messaging", "read_insights", "business_management",
    "instagram_basic", "instagram_content_publish", "instagram_manage_comments",
    "instagram_manage_messages", "instagram_manage_insights",
]


class MetaError(Exception):
    pass


def configured() -> bool:
    return bool(config.META_APP_ID and config.META_APP_SECRET)


def login_url(state: str) -> str:
    q = {
        "client_id": config.META_APP_ID,
        "redirect_uri": config.redirect_uri("meta"),
        "state": state,
        "scope": ",".join(SCOPES),
        "response_type": "code",
    }
    return f"https://www.facebook.com/{config.META_GRAPH_VERSION}/dialog/oauth?{urlencode(q)}"


async def _req(method: str, path: str, **kw) -> dict:
    url = path if path.startswith("http") else f"{GRAPH}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.request(method, url, **kw)
    try:
        data = r.json()
    except ValueError:
        data = {"raw": r.text}
    if r.status_code >= 400 or (isinstance(data, dict) and "error" in data):
        err = data.get("error", data) if isinstance(data, dict) else data
        raise MetaError(f"Meta API error ({r.status_code}): {err}")
    return data


async def handle_callback(code: str) -> dict:
    """Exchange the login code for a long-lived token and store every Page (+ linked Instagram)."""
    short = await _req("GET", "oauth/access_token", params={
        "client_id": config.META_APP_ID, "client_secret": config.META_APP_SECRET,
        "redirect_uri": config.redirect_uri("meta"), "code": code,
    })
    long = await _req("GET", "oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": config.META_APP_ID,
        "client_secret": config.META_APP_SECRET, "fb_exchange_token": short["access_token"],
    })
    user_token = long["access_token"]
    pages = await _req("GET", "me/accounts", params={
        "access_token": user_token,
        "fields": "id,name,access_token,instagram_business_account{id,username}",
        "limit": 100,
    })
    stored = []
    for p in pages.get("data", []):
        ig = p.get("instagram_business_account") or {}
        stored.append({
            "page_id": p["id"], "page_name": p["name"], "page_token": p["access_token"],
            "ig_id": ig.get("id"), "ig_username": ig.get("username"),
        })
    if not stored:
        raise MetaError("No Facebook Pages were shared. Log in again and tick your Page.")
    db.kv_set("meta_pages", stored)
    if not db.kv_get("meta_active_page") or db.kv_get("meta_active_page") not in [s["page_id"] for s in stored]:
        db.kv_set("meta_active_page", stored[0]["page_id"])
    return {"pages": [{k: v for k, v in s.items() if k != "page_token"} for s in stored]}


def account() -> dict | None:
    pages = db.kv_get("meta_pages") or []
    active = db.kv_get("meta_active_page")
    for p in pages:
        if p["page_id"] == active:
            return p
    return pages[0] if pages else None


def _need(ig: bool = False) -> dict:
    a = account()
    if not a:
        raise MetaError("Facebook is not connected yet. Open the dashboard and click 'Connect Facebook & Instagram'.")
    if ig and not a.get("ig_id"):
        raise MetaError("No Instagram Professional account is linked to this Facebook Page.")
    return a


def status() -> dict:
    a = account()
    return {
        "facebook": {"connected": bool(a), "page": a and a["page_name"]},
        "instagram": {"connected": bool(a and a.get("ig_id")), "username": a and a.get("ig_username")},
    }


# ======================= FACEBOOK =======================
async def fb_publish(kind: str, caption: str, media_urls: list[str], link: str | None = None) -> dict:
    a = _need()
    tok, pid = a["page_token"], a["page_id"]
    if kind == "text":
        data = {"message": caption, "access_token": tok}
        if link:
            data["link"] = link
        r = await _req("POST", f"{pid}/feed", data=data)
        return {"post_id": r.get("id")}
    if kind == "photo":
        if len(media_urls) == 1:
            r = await _req("POST", f"{pid}/photos", data={"url": media_urls[0], "caption": caption, "access_token": tok})
            return {"post_id": r.get("post_id") or r.get("id")}
        ids = []
        for u in media_urls:
            r = await _req("POST", f"{pid}/photos", data={"url": u, "published": "false", "access_token": tok})
            ids.append(r["id"])
        data = {"message": caption, "access_token": tok}
        for i, mid in enumerate(ids):
            data[f"attached_media[{i}]"] = f'{{"media_fbid":"{mid}"}}'
        r = await _req("POST", f"{pid}/feed", data=data)
        return {"post_id": r.get("id")}
    if kind == "video":
        r = await _req("POST", f"{pid}/videos", data={"file_url": media_urls[0], "description": caption, "access_token": tok})
        return {"post_id": r.get("id")}
    if kind == "reel":
        start = await _req("POST", f"{pid}/video_reels", data={"upload_phase": "start", "access_token": tok})
        vid = start["video_id"]
        async with httpx.AsyncClient(timeout=600) as c:
            up = await c.post(
                f"https://rupload.facebook.com/video-upload/{config.META_GRAPH_VERSION}/{vid}",
                headers={"Authorization": f"OAuth {tok}", "file_url": media_urls[0]},
            )
        if up.status_code >= 400:
            raise MetaError(f"Reel upload failed: {up.text}")
        await _req("POST", f"{pid}/video_reels", data={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
            "description": caption, "access_token": tok,
        })
        return {"post_id": vid}
    if kind == "story":
        url = media_urls[0]
        if url.lower().endswith((".mp4", ".mov")):
            start = await _req("POST", f"{pid}/video_stories", data={"upload_phase": "start", "access_token": tok})
            vid = start["video_id"]
            async with httpx.AsyncClient(timeout=600) as c:
                await c.post(f"https://rupload.facebook.com/video-upload/{config.META_GRAPH_VERSION}/{vid}",
                             headers={"Authorization": f"OAuth {tok}", "file_url": url})
            r = await _req("POST", f"{pid}/video_stories", data={"upload_phase": "finish", "video_id": vid, "access_token": tok})
            return {"post_id": r.get("post_id") or vid}
        photo = await _req("POST", f"{pid}/photos", data={"url": url, "published": "false", "access_token": tok})
        r = await _req("POST", f"{pid}/photo_stories", data={"photo_id": photo["id"], "access_token": tok})
        return {"post_id": r.get("post_id")}
    raise MetaError(f"Unknown Facebook post type '{kind}'. Use text, photo, video, reel or story.")


async def fb_comments(limit: int = 10) -> list[dict]:
    a = _need()
    r = await _req("GET", f"{a['page_id']}/feed", params={
        "access_token": a["page_token"], "limit": limit,
        "fields": "id,message,created_time,comments.limit(25){id,message,from,created_time,comment_count}",
    })
    out = []
    for post in r.get("data", []):
        for cm in (post.get("comments") or {}).get("data", []):
            frm = cm.get("from") or {}
            out.append({
                "platform": "facebook", "type": "comment", "id": cm["id"], "post_id": post["id"],
                "post_text": (post.get("message") or "")[:80], "from": frm.get("name"),
                "is_from_me": frm.get("id") == a["page_id"], "text": cm.get("message"),
                "time": cm.get("created_time"),
            })
    return out


async def fb_reply_comment(comment_id: str, text: str) -> dict:
    a = _need()
    return await _req("POST", f"{comment_id}/comments", data={"message": text, "access_token": a["page_token"]})


async def _conversations(platform: str, limit: int) -> list[dict]:
    a = _need(ig=(platform == "instagram"))
    r = await _req("GET", f"{a['page_id']}/conversations", params={
        "access_token": a["page_token"], "platform": platform, "limit": limit,
        "fields": "id,updated_time,participants,messages.limit(3){id,message,from,created_time}",
    })
    me = {a["page_id"], a.get("ig_id")}
    out = []
    for conv in r.get("data", []):
        msgs = (conv.get("messages") or {}).get("data", [])
        others = [p for p in (conv.get("participants") or {}).get("data", []) if p.get("id") not in me]
        other = others[0] if others else {}
        last = msgs[0] if msgs else {}
        out.append({
            "platform": "facebook" if platform == "messenger" else "instagram", "type": "message",
            "id": other.get("id"), "conversation_id": conv["id"],
            "from": other.get("name") or other.get("username"),
            "last_message": last.get("message"), "last_from_me": (last.get("from") or {}).get("id") in me,
            "time": conv.get("updated_time"),
            "recent": [{"from": (m.get("from") or {}).get("name") or (m.get("from") or {}).get("username"),
                        "text": m.get("message"), "time": m.get("created_time")} for m in msgs],
        })
    return out


async def fb_messages(limit: int = 10) -> list[dict]:
    return await _conversations("messenger", limit)


async def send_message(recipient_id: str, text: str) -> dict:
    a = _need()
    return await _req("POST", f"{a['page_id']}/messages", json={
        "recipient": {"id": recipient_id}, "message": {"text": text}, "messaging_type": "RESPONSE",
    }, params={"access_token": a["page_token"]})


async def fb_sync_posts(limit: int = 50) -> int:
    a = _need()
    r = await _req("GET", f"{a['page_id']}/posts", params={
        "access_token": a["page_token"], "limit": limit,
        "fields": "id,message,created_time,shares,reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)",
    })
    posts = []
    for p in r.get("data", []):
        posts.append({
            "post_id": p["id"], "caption": p.get("message"), "kind": "post",
            "created_at": _ts(p["created_time"]),
            "likes": ((p.get("reactions") or {}).get("summary") or {}).get("total_count", 0),
            "comments": ((p.get("comments") or {}).get("summary") or {}).get("total_count", 0),
            "shares": (p.get("shares") or {}).get("count", 0),
        })
    return db.upsert_posts("facebook", posts)


# ======================= INSTAGRAM =======================
async def _ig_container(params: dict) -> str:
    a = _need(ig=True)
    params["access_token"] = a["page_token"]
    r = await _req("POST", f"{a['ig_id']}/media", data=params)
    return r["id"]


async def _ig_wait(container_id: str, timeout: int = 600) -> None:
    a = _need(ig=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = await _req("GET", container_id, params={"fields": "status_code,status", "access_token": a["page_token"]})
        code = r.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise MetaError(f"Instagram could not process the media: {r.get('status')}")
        await asyncio.sleep(5)
    raise MetaError("Instagram took too long to process the video.")


async def ig_publish(kind: str, caption: str, media_urls: list[str]) -> dict:
    a = _need(ig=True)
    if not media_urls:
        raise MetaError("Instagram posts need at least one image or video.")
    is_vid = lambda u: u.lower().split("?")[0].endswith((".mp4", ".mov"))  # noqa: E731
    if kind == "carousel" or len(media_urls) > 1:
        children = []
        for u in media_urls[:10]:
            p = {"is_carousel_item": "true"}
            if is_vid(u):
                p.update(media_type="VIDEO", video_url=u)
            else:
                p["image_url"] = u
            cid = await _ig_container(p)
            if is_vid(u):
                await _ig_wait(cid)
            children.append(cid)
        cid = await _ig_container({"media_type": "CAROUSEL", "children": ",".join(children), "caption": caption})
        await _ig_wait(cid)
    elif kind == "story":
        u = media_urls[0]
        p = {"media_type": "STORIES"}
        p.update({"video_url": u} if is_vid(u) else {"image_url": u})
        cid = await _ig_container(p)
        await _ig_wait(cid)
    elif kind in ("reel", "video") or is_vid(media_urls[0]):
        cid = await _ig_container({"media_type": "REELS", "video_url": media_urls[0], "caption": caption,
                                   "share_to_feed": "true"})
        await _ig_wait(cid)
    else:
        cid = await _ig_container({"image_url": media_urls[0], "caption": caption})
        await _ig_wait(cid, timeout=120)
    r = await _req("POST", f"{a['ig_id']}/media_publish", data={"creation_id": cid, "access_token": a["page_token"]})
    return {"post_id": r.get("id")}


async def ig_comments(limit: int = 10) -> list[dict]:
    a = _need(ig=True)
    r = await _req("GET", f"{a['ig_id']}/media", params={
        "access_token": a["page_token"], "limit": limit,
        "fields": "id,caption,timestamp,comments.limit(25){id,text,username,timestamp,replies{username}}",
    })
    out = []
    for m in r.get("data", []):
        for cm in (m.get("comments") or {}).get("data", []):
            replied = any(x.get("username") == a.get("ig_username") for x in (cm.get("replies") or {}).get("data", []))
            out.append({
                "platform": "instagram", "type": "comment", "id": cm["id"], "post_id": m["id"],
                "post_text": (m.get("caption") or "")[:80], "from": cm.get("username"),
                "is_from_me": cm.get("username") == a.get("ig_username"), "already_replied": replied,
                "text": cm.get("text"), "time": cm.get("timestamp"),
            })
    return out


async def ig_reply_comment(comment_id: str, text: str) -> dict:
    a = _need(ig=True)
    return await _req("POST", f"{comment_id}/replies", data={"message": text, "access_token": a["page_token"]})


async def ig_messages(limit: int = 10) -> list[dict]:
    return await _conversations("instagram", limit)


async def ig_sync_posts(limit: int = 50) -> int:
    a = _need(ig=True)
    r = await _req("GET", f"{a['ig_id']}/media", params={
        "access_token": a["page_token"], "limit": limit,
        "fields": "id,caption,timestamp,media_type,media_product_type,like_count,comments_count",
    })
    posts = []
    for m in r.get("data", []):
        posts.append({
            "post_id": m["id"], "caption": m.get("caption"), "created_at": _ts(m["timestamp"]),
            "kind": (m.get("media_product_type") or m.get("media_type") or "").lower(),
            "likes": m.get("like_count", 0), "comments": m.get("comments_count", 0),
        })
    return db.upsert_posts("instagram", posts)


async def ig_hashtag_research(hashtag: str, sample: int = 30) -> dict:
    """Look at the current TOP posts for a hashtag on Instagram and count which other hashtags they use."""
    import re
    from collections import Counter

    a = _need(ig=True)
    tag = hashtag.lstrip("#").replace(" ", "")
    s = await _req("GET", "ig_hashtag_search", params={"user_id": a["ig_id"], "q": tag, "access_token": a["page_token"]})
    if not s.get("data"):
        return {"hashtag": tag, "found": False}
    hid = s["data"][0]["id"]
    top = await _req("GET", f"{hid}/top_media", params={
        "user_id": a["ig_id"], "access_token": a["page_token"], "limit": sample,
        "fields": "caption,like_count,comments_count,timestamp",
    })
    counter: Counter = Counter()
    eng: dict[str, int] = {}
    for m in top.get("data", []):
        tags = {t.lower() for t in re.findall(r"#(\w+)", m.get("caption") or "")}
        e = (m.get("like_count") or 0) + 2 * (m.get("comments_count") or 0)
        for t in tags:
            counter[t] += 1
            eng[t] = eng.get(t, 0) + e
    related = [{"hashtag": "#" + t, "used_in_top_posts": n, "avg_engagement": round(eng[t] / n)}
               for t, n in counter.most_common(30) if t != tag.lower()]
    return {"hashtag": "#" + tag, "top_posts_checked": len(top.get("data", [])), "related_hashtags": related}


def _ts(s: str) -> int:
    return int(datetime.strptime(s, "%Y-%m-%dT%H:%M:%S%z").timestamp())
