"""Best time to post + hashtag performance, learned from YOUR accounts' own post history."""
import re
import statistics
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config, db

TZ = ZoneInfo(config.TIMEZONE)
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Starting assumptions used until your own accounts have enough history (hour of day, local time).
# They reflect common evening/lunch peaks for a Pakistani audience and are replaced as data comes in.
PRIOR_HOURS = {
    "facebook": {13: 0.7, 14: 0.6, 19: 0.8, 20: 1.0, 21: 1.0, 22: 0.8},
    "instagram": {12: 0.6, 13: 0.7, 18: 0.7, 19: 0.9, 20: 1.0, 21: 1.0, 22: 0.9},
    "tiktok": {16: 0.6, 18: 0.7, 19: 0.8, 20: 0.9, 21: 1.0, 22: 1.0, 23: 0.8},
    "youtube": {14: 0.6, 15: 0.7, 17: 0.8, 18: 0.9, 19: 1.0, 20: 1.0, 21: 0.8},
}
MIN_POSTS_FOR_CONFIDENCE = 15


def engagement(p: dict) -> float:
    base = p["likes"] + 2 * p["comments"] + 3 * p["shares"]
    if p.get("views"):
        base += p["views"] * 0.02
    return float(base)


def heatmap(platform: str) -> dict:
    """Returns a 7x24 score grid (0..1), how many posts it is based on, and whether it is still mostly the prior."""
    posts = db.get_posts(platform)
    scores = [[0.0] * 24 for _ in range(7)]
    n = len(posts)
    if posts:
        med = statistics.median([engagement(p) for p in posts]) or 1.0
        sums = defaultdict(float)
        counts = defaultdict(int)
        for p in posts:
            t = datetime.fromtimestamp(p["created_at"], TZ)
            rel = engagement(p) / med  # 1.0 = a typical post for this account
            sums[(t.weekday(), t.hour)] += rel
            counts[(t.weekday(), t.hour)] += 1
        # Smooth: each slot borrows from neighbouring hours and from the same hour on other days.
        for d in range(7):
            for h in range(24):
                num = den = 0.0
                for dd, hh, w in [(d, h, 1.0), (d, (h - 1) % 24, 0.5), (d, (h + 1) % 24, 0.5)]:
                    if counts[(dd, hh)]:
                        num += w * sums[(dd, hh)]
                        den += w * counts[(dd, hh)]
                same_hour = [(sums[(x, h)], counts[(x, h)]) for x in range(7) if counts[(x, h)]]
                if same_hour:
                    num += 0.3 * sum(s for s, _ in same_hour)
                    den += 0.3 * sum(c for _, c in same_hour)
                # Shrink toward the starting assumption, so an hour with little evidence can't top the list.
                k = 2.0
                scores[d][h] = (num + k * PRIOR_HOURS.get(platform, {}).get(h, 0.1)) / (den + k)
    # Blend with the prior: more of your own data = less prior.
    own_weight = min(1.0, n / MIN_POSTS_FOR_CONFIDENCE)
    peak = max((max(r) for r in scores), default=0) or 1.0
    prior = PRIOR_HOURS.get(platform, {})
    for d in range(7):
        for h in range(24):
            own = scores[d][h] / peak
            scores[d][h] = round(own_weight * own + (1 - own_weight) * prior.get(h, 0.1), 3)
    return {"platform": platform, "posts_analysed": n, "confidence": "high" if n >= 40 else "medium" if n >= MIN_POSTS_FOR_CONFIDENCE else "low (still learning)", "scores": scores}


def best_slots(platform: str, top: int = 5) -> dict:
    hm = heatmap(platform)
    flat = [(hm["scores"][d][h], d, h) for d in range(7) for h in range(24)]
    flat.sort(reverse=True)
    picks = [{"day": DAYS[d], "time": f"{h:02d}:00", "score": s} for s, d, h in flat[:top]]
    return {"platform": platform, "timezone": config.TIMEZONE, "posts_analysed": hm["posts_analysed"],
            "confidence": hm["confidence"], "best_slots": picks,
            "next_best_time": next_best_time(platform).isoformat()}


def next_best_time(platform: str, after: datetime | None = None, horizon_hours: int = 72,
                   avoid: list[datetime] | None = None) -> datetime:
    """The highest-scoring hour in the next 3 days, at least 20 minutes from now, not clashing with other posts."""
    hm = heatmap(platform)["scores"]
    now = (after or datetime.now(TZ)).astimezone(TZ)
    start = (now + timedelta(minutes=20)).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    taken = {a.astimezone(TZ).replace(minute=0, second=0, microsecond=0) for a in (avoid or [])}
    best, best_score = start, -1.0
    for i in range(horizon_hours):
        t = start + timedelta(hours=i)
        if t in taken:
            continue
        # slight preference for sooner slots so posts don't all drift to the end of the window
        s = hm[t.weekday()][t.hour] - i * 0.001
        if s > best_score:
            best, best_score = t, s
    return best


def hashtag_performance(platform: str | None = None, top: int = 25) -> dict:
    posts = db.get_posts(platform)
    if not posts:
        return {"note": "No post history yet. Run sync_analytics first.", "hashtags": []}
    med = statistics.median([engagement(p) for p in posts]) or 1.0
    agg = defaultdict(list)
    for p in posts:
        for t in {x.lower() for x in re.findall(r"#(\w+)", p.get("caption") or "")}:
            agg[t].append(engagement(p) / med)
    rows = [{"hashtag": "#" + t, "posts": len(v), "performance_vs_typical": round(statistics.mean(v), 2)}
            for t, v in agg.items()]
    rows.sort(key=lambda r: (r["performance_vs_typical"] * min(r["posts"], 5)), reverse=True)
    return {"platform": platform or "all", "explanation": "performance_vs_typical 1.5 = posts with this tag got 50% more engagement than your usual post",
            "hashtags": rows[:top]}


def summary(days: int = 30) -> dict:
    since = datetime.now(TZ).timestamp() - days * 86400
    out = {}
    for plat in ("facebook", "instagram", "tiktok", "youtube"):
        posts = [p for p in db.get_posts(plat) if p["created_at"] >= since]
        if not posts:
            continue
        posts.sort(key=engagement, reverse=True)
        out[plat] = {
            "posts": len(posts),
            "likes": sum(p["likes"] for p in posts), "comments": sum(p["comments"] for p in posts),
            "shares": sum(p["shares"] for p in posts), "views": sum(p["views"] for p in posts),
            "top_posts": [{"id": p["post_id"], "caption": (p["caption"] or "")[:90],
                           "date": datetime.fromtimestamp(p["created_at"], TZ).strftime("%d %b %H:%M"),
                           "likes": p["likes"], "comments": p["comments"], "views": p["views"]}
                          for p in posts[:3]],
        }
    return {"period_days": days, "platforms": out}
