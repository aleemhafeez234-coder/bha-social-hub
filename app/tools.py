"""The tools Claude sees when this connector is added to Claude."""
from datetime import datetime

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from . import analytics, config, db, media, publisher
from .platforms import meta, tiktok, youtube

mcp = FastMCP(
    "BHA Social Hub",
    instructions=(
        "Manages the user's Facebook Page, Instagram, TikTok and YouTube from one place. "
        "Always show the user the exact caption/reply and target platforms and get a clear yes "
        "before calling publish_post, schedule_post, reply_to_comment or reply_to_message. "
        "For hashtags, combine hashtag_research (real Instagram top-post data), my_hashtag_performance "
        "(the account's own history) and a web search for what is trending this week. "
        f"All times are in {config.TIMEZONE} unless stated."
    ),
    stateless_http=True,
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

PLATFORM_HELP = "One or more of: facebook, instagram, tiktok, youtube"


def _platforms(platforms: list[str]) -> list[str]:
    ps = [p.strip().lower() for p in platforms]
    bad = [p for p in ps if p not in publisher.PLATFORMS]
    if bad:
        raise ValueError(f"Unknown platform(s) {bad}. {PLATFORM_HELP}.")
    return ps


@mcp.tool()
def connection_status() -> dict:
    """Which accounts are connected, plus the dashboard link where the user can connect missing ones."""
    s = meta.status()
    s["tiktok"] = tiktok.status()
    s["youtube"] = youtube.status()
    s["dashboard"] = f"{config.BASE_URL}/"
    return s


@mcp.tool()
async def upload_media(source_url: str = "", base64_data: str = "", mime_type: str = "image/jpeg",
                       filename: str = "") -> dict:
    """Store an image or video on the connector so it can be posted. Give EITHER a public/downloadable
    source_url (e.g. a Canva export link, Google Drive direct link) OR base64_data for small files.
    Returns a media_id to pass to publish_post / schedule_post."""
    if source_url:
        return await media.save_from_url(source_url)
    if base64_data:
        return media.save_base64(base64_data, mime_type, filename)
    raise ValueError("Give source_url or base64_data.")


@mcp.tool()
def list_media(limit: int = 20) -> list[dict]:
    """Recently uploaded media (including files the user uploaded on the dashboard)."""
    return [media.describe(m["id"]) | {"uploaded": datetime.fromtimestamp(m["created_at"]).isoformat()}
            for m in db.media_list(limit)]


@mcp.tool()
async def publish_post(platforms: list[str], caption: str, media: list[str] | None = None,
                       kind: str = "auto", title: str = "", link: str = "", tags: list[str] | None = None) -> dict:
    """Publish immediately. platforms: facebook/instagram/tiktok/youtube.
    media: list of media_ids or public URLs (images or .mp4). kind: auto | text | photo | carousel | reel |
    video | story | short. title/tags are used for YouTube; link for Facebook text posts.
    Confirm with the user before calling."""
    payload = {"caption": caption, "media": media or [], "kind": kind, "title": title, "link": link, "tags": tags or []}
    results = {}
    for p in _platforms(platforms):
        try:
            results[p] = {"ok": True, **(await publisher.publish_now(p, payload))}
        except Exception as e:
            results[p] = {"ok": False, "error": str(e)}
    return results


@mcp.tool()
def schedule_post(platforms: list[str], caption: str, when: str = "best", media: list[str] | None = None,
                  kind: str = "auto", title: str = "", link: str = "", tags: list[str] | None = None) -> dict:
    """Schedule a post. when: 'best' (the connector picks each platform's next best time from the
    account's own engagement history) or a local date-time like '2026-12-20 19:30'.
    Other arguments as in publish_post. Confirm with the user before calling."""
    payload = {"caption": caption, "media": media or [], "kind": kind, "title": title, "link": link, "tags": tags or []}
    out = []
    for p in _platforms(platforms):
        if when.strip().lower() in ("best", "auto", ""):
            t = analytics.next_best_time(p, avoid=publisher.pending_times(p))
        else:
            t = datetime.fromisoformat(when.strip().replace(" ", "T"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=analytics.TZ)
        sid = db.schedule_add(p, payload, int(t.timestamp()))
        out.append({"schedule_id": sid, "platform": p, "publish_at": t.astimezone(analytics.TZ).strftime("%a %d %b %Y, %H:%M")})
    return {"scheduled": out}


@mcp.tool()
def list_scheduled(include_finished: bool = False) -> list[dict]:
    """Scheduled posts (pending by default; include_finished=True also shows published/failed ones)."""
    rows = db.schedule_list(include_done=include_finished)
    for r in rows:
        r["publish_at"] = datetime.fromtimestamp(r["run_at"], analytics.TZ).strftime("%a %d %b %Y, %H:%M")
    return rows


@mcp.tool()
def cancel_scheduled(schedule_id: int) -> dict:
    """Cancel a pending scheduled post."""
    return {"cancelled": db.schedule_cancel(schedule_id)}


@mcp.tool()
async def get_inbox(platforms: list[str] | None = None, only_unanswered: bool = True, limit: int = 10) -> dict:
    """Recent comments and direct messages across platforms, newest first, with ids to reply to.
    only_unanswered hides items the account itself wrote or already replied to."""
    ps = _platforms(platforms or list(publisher.PLATFORMS))
    items, notes = [], {}
    calls = {
        "facebook": [meta.fb_comments, meta.fb_messages], "instagram": [meta.ig_comments, meta.ig_messages],
        "youtube": [youtube.comments],
    }
    for p in ps:
        if p == "tiktok":
            notes["tiktok"] = tiktok.COMMENTS_NOTE
            continue
        for fn in calls[p]:
            try:
                items += await fn(limit=limit)
            except Exception as e:
                notes[f"{p}:{fn.__name__}"] = str(e)
    if only_unanswered:
        items = [i for i in items if not i.get("is_from_me") and not i.get("already_replied")
                 and not i.get("last_from_me")]
    items.sort(key=lambda i: i.get("time") or "", reverse=True)
    return {"items": items, "notes": notes}


@mcp.tool()
async def reply_to_comment(platform: str, comment_id: str, text: str) -> dict:
    """Reply publicly to a comment (facebook, instagram or youtube). Confirm the text with the user first."""
    p = _platforms([platform])[0]
    if p == "facebook":
        return await meta.fb_reply_comment(comment_id, text)
    if p == "instagram":
        return await meta.ig_reply_comment(comment_id, text)
    if p == "youtube":
        return await youtube.reply_comment(comment_id, text)
    raise ValueError(tiktok.COMMENTS_NOTE)


@mcp.tool()
async def reply_to_message(platform: str, recipient_id: str, text: str) -> dict:
    """Send a direct message reply on facebook (Messenger) or instagram. recipient_id is the 'id' from get_inbox.
    Instagram only allows replies within 24 hours of the person's last message. Confirm with the user first."""
    p = _platforms([platform])[0]
    if p not in ("facebook", "instagram"):
        raise ValueError("Direct messages work only for Facebook and Instagram (TikTok and YouTube offer no DM API).")
    return await meta.send_message(recipient_id, text)


@mcp.tool()
async def sync_analytics() -> dict:
    """Pull the latest posts and their likes/comments/shares/views from every connected platform.
    Runs automatically every 6 hours; call it to refresh now."""
    return await publisher.sync_all()


@mcp.tool()
def best_time_to_post(platform: str) -> dict:
    """The best days and hours to post on a platform, learned from the account's own engagement history
    (blended with sensible starting assumptions until there are ~15 posts)."""
    return analytics.best_slots(_platforms([platform])[0])


@mcp.tool()
def performance_summary(days: int = 30) -> dict:
    """Totals and top 3 posts per platform for the last N days (run sync_analytics first for fresh numbers)."""
    return analytics.summary(days)


@mcp.tool()
def my_hashtag_performance(platform: str = "") -> dict:
    """Which hashtags have worked best on the account's own past posts."""
    return analytics.hashtag_performance(_platforms([platform])[0] if platform else None)


@mcp.tool()
async def hashtag_research(hashtag: str) -> dict:
    """Live Instagram data: looks at the current top posts for a hashtag and lists the other hashtags they use,
    with their average engagement. Instagram allows ~30 different hashtag lookups per 7 days."""
    return await meta.ig_hashtag_research(hashtag)
