"""One place that knows how to publish to each platform, plus the background scheduler."""
import asyncio
import logging
import time
import traceback

from . import analytics, db, media
from .platforms import meta, tiktok, youtube

log = logging.getLogger("publisher")
PLATFORMS = ("facebook", "instagram", "tiktok", "youtube")


async def publish_now(platform: str, payload: dict) -> dict:
    kind = payload.get("kind", "auto")
    caption = payload.get("caption", "")
    items = [await media.resolve(m) for m in payload.get("media", [])]
    urls = [i["url"] for i in items]
    has_video = any(i["is_video"] for i in items)

    if platform == "facebook":
        if kind == "auto":
            kind = "reel" if has_video else "photo" if items else "text"
        return await meta.fb_publish(kind, caption, urls, payload.get("link"))
    if platform == "instagram":
        if kind == "auto":
            kind = "carousel" if len(items) > 1 else "reel" if has_video else "photo"
        return await meta.ig_publish(kind, caption, urls)
    if platform == "tiktok":
        vids = [i for i in items if i["is_video"]]
        if not vids:
            raise ValueError("TikTok needs a video (.mp4).")
        return await tiktok.publish_video(vids[0]["path"], caption)
    if platform == "youtube":
        vids = [i for i in items if i["is_video"]]
        if not vids:
            raise ValueError("YouTube needs a video (.mp4).")
        title = payload.get("title") or caption.split("\n")[0][:100] or "New video"
        return await youtube.upload_video(vids[0]["path"], title, caption, payload.get("tags"),
                                          short=payload.get("short", kind in ("short", "reel")),
                                          privacy=payload.get("privacy", "public"))
    raise ValueError(f"Unknown platform {platform}")


async def run_due_posts() -> list[dict]:
    done = []
    for job in db.schedule_due(int(time.time())):
        try:
            res = await publish_now(job["platform"], job["payload"])
            db.schedule_finish(job["id"], "published", res)
            done.append({"id": job["id"], "status": "published", "result": res})
        except Exception as e:  # keep the scheduler alive no matter what
            log.error("Scheduled post %s failed: %s\n%s", job["id"], e, traceback.format_exc())
            db.schedule_finish(job["id"], "failed", {"error": str(e)})
            done.append({"id": job["id"], "status": "failed", "error": str(e)})
    return done


async def sync_all() -> dict:
    out = {}
    jobs = {
        "facebook": meta.fb_sync_posts, "instagram": meta.ig_sync_posts,
        "tiktok": tiktok.sync_posts, "youtube": youtube.sync_posts,
    }
    for name, fn in jobs.items():
        try:
            out[name] = {"posts_synced": await fn()}
        except Exception as e:
            out[name] = {"skipped": str(e)}
    db.kv_set("last_sync", int(time.time()))
    return out


async def scheduler_loop() -> None:
    """Checks every 30 s for posts that are due; refreshes analytics every 6 hours."""
    while True:
        try:
            await run_due_posts()
            if time.time() - (db.kv_get("last_sync") or 0) > 6 * 3600:
                await sync_all()
        except Exception:
            log.error("Scheduler error:\n%s", traceback.format_exc())
        await asyncio.sleep(30)


def pending_times(platform: str):
    from datetime import datetime
    return [datetime.fromtimestamp(j["run_at"], analytics.TZ)
            for j in db.schedule_list() if j["platform"] == platform and j["status"] == "pending"]
