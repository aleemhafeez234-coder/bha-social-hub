"""Web server: dashboard, sign-in callbacks, media hosting and the Claude connector endpoint."""
import asyncio
import base64
import contextlib
import html
import logging
import os
import secrets
from datetime import datetime

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Mount, Route

from . import analytics, config, db, media, publisher
from .platforms import meta, tiktok, youtube
from .tools import mcp

logging.basicConfig(level=logging.INFO)
db.init()

# Keep the connector secret stable across restarts.
if not os.environ.get("CONNECTOR_SECRET"):
    config.CONNECTOR_SECRET = db.kv_get("connector_secret") or config.CONNECTOR_SECRET
    db.kv_set("connector_secret", config.CONNECTOR_SECRET)

CONNECTOR_URL = f"{config.BASE_URL}/mcp/{config.CONNECTOR_SECRET}/"
PROVIDERS = {"meta": meta, "tiktok": tiktok, "youtube": youtube}

# App keys and password saved from the dashboard override empty environment values.
for _key, _label, _secret in config.EDITABLE_SETTINGS:
    _saved = db.kv_get(f"setting_{_key}")
    if _saved and not os.environ.get(_key):
        setattr(config, _key, _saved)
if not config.DASHBOARD_PASSWORD:
    config.DASHBOARD_PASSWORD = db.kv_get("dashboard_password") or ""


# ---------------- auth for the dashboard ----------------
def _authorized(request: Request) -> bool:
    if not config.DASHBOARD_PASSWORD:
        return False
    h = request.headers.get("authorization", "")
    if not h.startswith("Basic "):
        return False
    try:
        user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
    except Exception:
        return False
    return user == "admin" and secrets.compare_digest(pw, config.DASHBOARD_PASSWORD)


def _challenge() -> Response:
    return Response("Login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="BHA Social Hub"'})


# ---------------- pages ----------------
CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#f6f4ef;color:#1d1d1f;margin:0}
.wrap{max-width:1000px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 12px}
.sub{color:#666;margin:0 0 20px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px}
.card{background:#fff;border:1px solid #e5e1d8;border-radius:12px;padding:16px}
.ok{color:#137333;font-weight:600}.no{color:#b3261e;font-weight:600}
a.btn,button{display:inline-block;background:#1f3a5f;color:#fff;border:0;border-radius:8px;padding:9px 14px;
text-decoration:none;font-size:14px;cursor:pointer;margin-top:10px}
a.btn.secondary{background:#e9e5dc;color:#1d1d1f}
code,.mono{font-family:ui-monospace,Menlo,monospace;font-size:13px;background:#efece5;padding:2px 6px;border-radius:6px;word-break:break-all}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden;font-size:14px}
th,td{padding:8px 10px;border-bottom:1px solid #eee;text-align:left;vertical-align:top}
.heat td{padding:0;width:3.6%;height:18px;border:1px solid #fff;text-align:center;font-size:10px}
.muted{color:#777;font-size:13px}.warn{background:#fff7e0;border-color:#f0d78a}
"""


def _page(body: str) -> HTMLResponse:
    return HTMLResponse(f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' "
                        f"content='width=device-width,initial-scale=1'><title>BHA Social Hub</title>"
                        f"<style>{CSS}</style></head><body><div class='wrap'>{body}</div></body></html>")


def _card(title: str, connected: bool, detail: str, provider: str, ready: bool, label: str) -> str:
    state = f"<span class='ok'>● Connected</span><br><span class='muted'>{html.escape(detail or '')}</span>" if connected \
        else "<span class='no'>● Not connected</span>"
    if not ready:
        action = "<a class='btn secondary' href='/settings'>Add app keys first</a>"
    else:
        action = f"<a class='btn{' secondary' if connected else ''}' href='/connect/{provider}'>{'Reconnect' if connected else label}</a>"
    return f"<div class='card'><b>{title}</b><br>{state}{action}</div>"


async def first_run(request: Request) -> Response:
    """The very first visit: choose the dashboard password (only possible while none is set)."""
    if config.DASHBOARD_PASSWORD:
        return RedirectResponse("/", status_code=303)
    msg = ""
    if request.method == "POST":
        form = await request.form()
        pw, pw2 = form.get("pw", ""), form.get("pw2", "")
        if len(pw) < 8:
            msg = "Use at least 8 characters."
        elif pw != pw2:
            msg = "The two passwords don't match."
        else:
            db.kv_set("dashboard_password", pw)
            config.DASHBOARD_PASSWORD = pw
            return _page("<h1>Password saved ✓</h1><p>Now open the dashboard. When the browser asks, the username is "
                         "<b>admin</b> and the password is the one you just chose.</p><a class='btn' href='/'>Open dashboard</a>")
    return _page(f"""<h1>Welcome to BHA Social Hub</h1><p class='sub'>Choose a password for your dashboard. Write it down.</p>
    <div class='card'><form method='post'><p>Password<br><input type='password' name='pw' required style='width:100%;padding:8px'></p>
    <p>Repeat password<br><input type='password' name='pw2' required style='width:100%;padding:8px'></p>
    <p class='no'>{html.escape(msg)}</p><button>Save password</button></form></div>""")


async def settings(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    saved = False
    if request.method == "POST":
        form = await request.form()
        for key, _label, _secret in config.EDITABLE_SETTINGS:
            val = (form.get(key) or "").strip()
            if val:  # empty box = keep the current value
                db.kv_set(f"setting_{key}", val)
                setattr(config, key, val)
        saved = True
    rows = ""
    for key, label, secret in config.EDITABLE_SETTINGS:
        cur = getattr(config, key, "")
        hint = ("saved ✓ (leave empty to keep)" if cur else "not set") if secret else ""
        value = "" if secret else html.escape(cur or "")
        rows += (f"<p><b>{html.escape(label)}</b> <span class='muted'>{hint}</span><br>"
                 f"<input name='{key}' value='{value}' type='{'password' if secret else 'text'}' "
                 f"style='width:100%;padding:8px' autocomplete='off'></p>")
    redirects = "".join(f"<li>{name}: <span class='mono'>{config.redirect_uri(p)}</span></li>"
                        for name, p in [("Meta (Facebook Login)", "meta"), ("Google / YouTube", "youtube"), ("TikTok", "tiktok")])
    return _page(f"""<h1>Settings</h1><p class='sub'><a href='/'>← Back to dashboard</a></p>
    {"<div class='card' style='margin-bottom:12px'><span class='ok'>Saved ✓</span> You can now connect the accounts on the dashboard.</div>" if saved else ""}
    <div class='card'><b>Copy these into each developer app when the setup guide asks:</b><ul>{redirects}</ul>
    <p>Privacy Policy URL: <span class='mono'>{config.BASE_URL}/privacy</span><br>Terms URL: <span class='mono'>{config.BASE_URL}/terms</span><br>
    Website: <span class='mono'>{config.BASE_URL}</span></p></div>
    <h2>App keys</h2><div class='card'><form method='post'>{rows}<button>Save</button></form></div>""")


async def dashboard(request: Request) -> Response:
    if not config.DASHBOARD_PASSWORD:
        return RedirectResponse("/welcome", status_code=303)
    if not _authorized(request):
        return _challenge()
    m, t, y = meta.status(), tiktok.status(), youtube.status()
    cards = "".join([
        _card("Facebook Page", m["facebook"]["connected"], m["facebook"]["page"], "meta", meta.configured(), "Connect Facebook & Instagram"),
        _card("Instagram", m["instagram"]["connected"], m["instagram"]["username"] and "@" + m["instagram"]["username"], "meta", meta.configured(), "Connect Facebook & Instagram"),
        _card("TikTok", t["connected"], t["username"] and f"@{t['username']} · posting mode: {t['privacy_mode']}", "tiktok", tiktok.configured(), "Connect TikTok"),
        _card("YouTube", y["connected"], y["channel"], "youtube", youtube.configured(), "Connect YouTube"),
    ])
    pages = db.kv_get("meta_pages") or []
    page_switch = ""
    if len(pages) > 1:
        opts = "".join(f"<option value='{p['page_id']}' {'selected' if p['page_id']==db.kv_get('meta_active_page') else ''}>"
                       f"{html.escape(p['page_name'])}</option>" for p in pages)
        page_switch = (f"<form method='post' action='/set-page' style='margin-top:12px'>Active Facebook Page: "
                       f"<select name='page_id'>{opts}</select> <button>Use this Page</button></form>")

    sched = db.schedule_list(include_done=True, limit=25)
    srows = "".join(
        f"<tr><td>{datetime.fromtimestamp(s['run_at'], analytics.TZ).strftime('%a %d %b, %H:%M')}</td>"
        f"<td>{s['platform']}</td><td>{html.escape((s['payload'].get('caption') or '')[:90])}</td>"
        f"<td>{s['status']}{' – ' + html.escape(str((s.get('result') or {}).get('error', ''))[:120]) if s['status']=='failed' else ''}</td></tr>"
        for s in sched) or "<tr><td colspan=4 class='muted'>Nothing scheduled yet. Ask Claude to schedule a post.</td></tr>"

    heat_html = ""
    for plat in ("instagram", "facebook", "tiktok", "youtube"):
        hm = analytics.heatmap(plat)
        rows = ""
        for d, day in enumerate(analytics.DAYS):
            cells = "".join(
                f"<td title='{day} {h:02d}:00' style='background:rgba(31,58,95,{hm['scores'][d][h]:.2f})'></td>"
                for h in range(24))
            rows += f"<tr><th style='font-size:12px;padding:0 6px'>{day}</th>{cells}</tr>"
        hours = "".join(f"<td style='font-size:9px;color:#888'>{h if h % 3 == 0 else ''}</td>" for h in range(24))
        best = analytics.best_slots(plat, 3)["best_slots"]
        heat_html += (f"<div class='card' style='margin-bottom:12px'><b>{plat.title()}</b> "
                      f"<span class='muted'>· {hm['posts_analysed']} posts analysed · confidence {hm['confidence']} · "
                      f"best: {', '.join(b['day'] + ' ' + b['time'] for b in best)}</span>"
                      f"<table class='heat' style='margin-top:8px'><tr><th></th>{hours}</tr>{rows}</table></div>")

    summ = analytics.summary(30)["platforms"]
    perf = "".join(
        f"<div class='card'><b>{p.title()}</b><br>{v['posts']} posts · {v['likes']} likes · {v['comments']} comments"
        f"{' · ' + str(v['views']) + ' views' if v['views'] else ''}</div>" for p, v in summ.items()
    ) or "<div class='muted'>No data yet – it fills in automatically a few minutes after you connect accounts.</div>"

    body = f"""
    <h1>BHA Social Hub</h1><p class='sub'>Facebook · Instagram · TikTok · YouTube — all in one place, run by Claude. · <a href='/settings'>Settings &amp; app keys</a></p>
    <div class='grid'>{cards}</div>{page_switch}
    <h2>Connect to Claude</h2>
    <div class='card'>In Claude: <b>Settings → Connectors → Add custom connector</b>, name it <b>BHA Social Hub</b>, and paste this URL:<br><br>
    <span class='mono'>{CONNECTOR_URL}</span><br><br><span class='muted'>Keep this link private – anyone with it can post as you.</span></div>
    <h2>Last 30 days</h2><div class='grid'>{perf}</div>
    <h2>Best times to post <span class='muted'>({config.TIMEZONE}; darker = better)</span></h2>{heat_html}
    <h2>Scheduled posts</h2><table><tr><th>When</th><th>Platform</th><th>Caption</th><th>Status</th></tr>{srows}</table>
    <h2>Upload a photo or video</h2>
    <div class='card'><form method='post' action='/upload' enctype='multipart/form-data'>
    <input type='file' name='file' accept='image/*,video/mp4,video/quicktime' required> <button>Upload</button></form>
    <p class='muted'>After uploading, tell Claude "post my latest upload to Instagram and TikTok".</p></div>
    <p style='margin-top:30px'><a class='btn secondary' href='/sync'>Refresh analytics now</a> <a class='btn secondary' href='/update'>Update from GitHub</a></p>
    """
    return _page(body)


async def connect(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    provider = request.path_params["provider"]
    mod = PROVIDERS.get(provider)
    if not mod or not mod.configured():
        return _page("<h1>Not ready</h1><p>This platform's app keys are not set yet. See the setup guide.</p>")
    state = secrets.token_urlsafe(16)
    db.kv_set(f"oauth_state_{provider}", state)
    return RedirectResponse(mod.login_url(state))


async def callback(request: Request) -> Response:
    provider = request.path_params["provider"]
    mod = PROVIDERS.get(provider)
    q = request.query_params
    if not mod or not q.get("state") or q.get("state") != db.kv_get(f"oauth_state_{provider}"):
        return _page("<h1>Sign-in expired</h1><p>Please go back to the dashboard and click Connect again.</p>")
    db.kv_del(f"oauth_state_{provider}")
    if q.get("error"):
        return _page(f"<h1>Not connected</h1><p>{html.escape(q.get('error_description') or q.get('error'))}</p><a class='btn' href='/'>Back</a>")
    try:
        await mod.handle_callback(q["code"])
        asyncio.create_task(publisher.sync_all())
    except Exception as e:
        return _page(f"<h1>Something went wrong</h1><p>{html.escape(str(e))}</p><a class='btn' href='/'>Back to dashboard</a>")
    return RedirectResponse("/", status_code=303)


async def set_page(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    form = await request.form()
    db.kv_set("meta_active_page", form.get("page_id"))
    return RedirectResponse("/", status_code=303)


async def upload(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    form = await request.form()
    f = form.get("file")
    info = await asyncio.to_thread(media.save_stream, f.file, f.content_type or "application/octet-stream",
                                   f.filename or "")
    return _page(f"<h1>Uploaded ✓</h1><p>Media ID: <code>{info['media_id']}</code></p>"
                 f"<p>Tell Claude: <i>“post media {info['media_id']} to Instagram with a good caption”</i>.</p>"
                 f"<a class='btn' href='/'>Back to dashboard</a>")


async def sync(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    await publisher.sync_all()
    return RedirectResponse("/", status_code=303)


async def serve_media(request: Request) -> Response:
    name = os.path.basename(request.path_params["name"])
    path = os.path.join(config.MEDIA_DIR, name)
    if not os.path.isfile(path):
        return Response("Not found", status_code=404)
    return FileResponse(path)


def _self_update(repo: str) -> str:
    """Download the latest code from GitHub, install it, and let the service manager restart us."""
    import io, shutil, subprocess, sys, tarfile, tempfile
    import httpx as _h

    r = _h.get(f"https://github.com/{repo}/archive/HEAD.tar.gz", follow_redirects=True, timeout=120)
    r.raise_for_status()
    tmp = tempfile.mkdtemp()
    with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as t:
        t.extractall(tmp, filter="data")
    found = [os.path.join(d, "..") for d, _, files in os.walk(tmp) if d.endswith(os.sep + "app") and "main.py" in files]
    if not found:
        raise RuntimeError("Could not find the app folder in the GitHub repository.")
    src = os.path.abspath(found[0])
    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    shutil.copytree(os.path.join(src, "app"), os.path.join(app_dir, "app"), dirs_exist_ok=True)
    if os.path.exists(os.path.join(src, "requirements.txt")):
        shutil.copy(os.path.join(src, "requirements.txt"), app_dir)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", os.path.join(app_dir, "requirements.txt")], check=True)
    shutil.rmtree(tmp, ignore_errors=True)
    return src


async def update(request: Request) -> Response:
    if not _authorized(request):
        return _challenge()
    repo = os.environ.get("GITHUB_REPO", "")
    if not repo:
        return _page("<h1>Not available</h1><p>Updating from GitHub only works on the Oracle server install.</p>")
    if request.method == "GET":
        return _page(f"<h1>Update the hub</h1><p>This downloads the latest code from <b>github.com/{html.escape(repo)}</b> "
                     "and restarts (about 1 minute). Your accounts, schedule and data are kept.</p>"
                     "<form method='post'><button>Update now</button></form><p><a href='/'>Cancel</a></p>")
    try:
        await asyncio.to_thread(_self_update, repo)
    except Exception as e:
        return _page(f"<h1>Update failed</h1><p>{html.escape(str(e))}</p><a class='btn' href='/'>Back</a>")
    asyncio.get_running_loop().call_later(2, lambda: os._exit(0))  # systemd starts the new version
    return _page("<h1>Updated ✓</h1><p>The hub is restarting. Wait one minute, then <a href='/'>open the dashboard</a>.</p>")


async def health(_: Request) -> Response:
    return JSONResponse({"ok": True})


async def privacy(_: Request) -> Response:
    # Meta, TikTok and Google ask for a privacy-policy and terms URL when you create an app.
    return _page("<h1>Privacy Policy – BHA Social Hub</h1><p>This private tool is used only by Baitul Hikma Academy "
                 "to publish to and manage its own social media accounts. It stores access tokens and post statistics "
                 "for those accounts on the academy's own server and shares no data with third parties. "
                 "To request deletion of any data, email bhathehouseofwisdom@gmail.com.</p>")


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(publisher.scheduler_loop())
    async with mcp.session_manager.run():
        yield
    task.cancel()


app = Starlette(
    routes=[
        Route("/", dashboard),
        Route("/health", health),
        Route("/welcome", first_run, methods=["GET", "POST"]),
        Route("/settings", settings, methods=["GET", "POST"]),
        Route("/update", update, methods=["GET", "POST"]),
        Route("/privacy", privacy),
        Route("/terms", privacy),
        Route("/connect/{provider}", connect),
        Route("/oauth/{provider}/callback", callback),
        Route("/set-page", set_page, methods=["POST"]),
        Route("/upload", upload, methods=["POST"]),
        Route("/sync", sync),
        Route("/media/{name}", serve_media),
        Mount(f"/mcp/{config.CONNECTOR_SECRET}", app=mcp.streamable_http_app()),
    ],
    lifespan=lifespan,
)

if __name__ == "__main__":
    import uvicorn

    print("\nDashboard:     ", config.BASE_URL + "/   (user: admin)")
    print("Claude connector URL:", CONNECTOR_URL, "\n")
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
