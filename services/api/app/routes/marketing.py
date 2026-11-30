"""The door between my machine and the marketing record on the server.

The record of what was posted and how it did lives here, so that it is read
every hour whether or not my own machine is on. The videos are still made on
that machine, so it needs three things from here: to tell the record about a
video it has made, to ask which version the next one should be, and to fetch
the dashboard, the report and a copy of the record to keep on Drive.

Every route needs MARKETING_TOKEN, and with it unset every route answers 503.
None of this is public and none of it is linked from the site.

The code that does the work is scripts/marketing_*.py, mounted into this
container, not copied into it: the same files run on my machine, and one copy
cannot drift from the other.
"""

from __future__ import annotations

import hmac
import os
import sys

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

router = APIRouter(prefix="/marketing")
SCRIPTS = os.getenv("MARKETING_SCRIPTS", "/opt/scripts")


def guard(token: str | None) -> None:
    want = os.getenv("MARKETING_TOKEN", "").strip()
    if not want or not os.getenv("PRIORLINE_MARKETING"):
        raise HTTPException(status_code=503, detail="The marketing record is not set up here.")
    if not token or not hmac.compare_digest(token, want):
        raise HTTPException(status_code=401, detail="Missing or invalid X-Marketing-Token.")


def code():
    """The marketing modules, loaded on first use so that a fault in them can
    never stop the site's own routes from starting."""
    if SCRIPTS not in sys.path:
        sys.path.insert(0, SCRIPTS)
    try:
        import marketing_content as content
        import marketing_intel as intel
        import marketing_strategy as strategy
    except Exception as err:   # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"marketing code not loadable: "
                            f"{type(err).__name__}") from None
    return intel, strategy, content


# Nothing here captures printed output. It did, by pointing the whole
# process's output at a buffer for the length of a request, and two requests
# at once could leave it pointing at a dead buffer for good. The marketing
# functions these routes call return their text instead.


@router.get("/plan")
def plan(format: str, x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    _, strategy, _ = code()
    return strategy.plan(format)


@router.post("/assets")
async def assets(request: Request, x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, _, _ = code()
    rows = (await request.json()).get("assets") or []
    if len(rows) > 2000:
        raise HTTPException(status_code=413, detail="too many at once")
    return {"ok": True, "stored": intel.store(rows)}


@router.post("/link")
async def link(request: Request, x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, _, _ = code()
    b = await request.json()
    try:
        said = intel.link(str(b["asset"]), str(b["url"]))
    except SystemExit as err:
        raise HTTPException(status_code=404, detail=str(err)) from None
    return {"ok": True, "said": said}


@router.post("/findings")
async def findings(request: Request, x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, strategy, _ = code()
    rows = (await request.json()).get("findings") or []
    con = intel.db()
    for r in rows:
        r = dict(r)
        strategy.learn(con, r.pop("statement"), r.pop("category", "external"),
                       r.pop("area", "method"), **r)
    con.commit()
    strategy.export(con)
    con.close()
    return {"ok": True, "stored": len(rows)}


@router.post("/history")
async def history(request: Request, x_marketing_token: str | None = Header(default=None)) -> dict:
    """Every post and reading another copy holds. Rows already here are left alone."""
    guard(x_marketing_token)
    intel, _, _ = code()
    return {"ok": True, **intel.absorb((await request.json()).get("tables") or {})}


@router.get("/config")
def config(x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, _, _ = code()
    return intel.config()


@router.post("/config")
async def configure(request: Request, x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, _, _ = code()
    b = await request.json()
    try:
        value = intel.configure(str(b["key"]), b["value"])
    except (SystemExit, ValueError, KeyError) as err:
        raise HTTPException(status_code=400, detail=str(err)) from None
    return {"ok": True, "said": f"{b['key']} is now {value}"}


@router.get("/queue")
def queue(x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    code()
    import marketing_produce as produce
    return {"ok": True, "rows": produce.waiting()}


@router.post("/queue/take")
def queue_take(x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    code()
    import marketing_produce as produce
    return {"ok": True, "job": produce.take()}


@router.post("/queue/finish")
async def queue_finish(request: Request,
                       x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    code()
    import marketing_produce as produce
    b = await request.json()
    return {"ok": True, "said": produce.finish(int(b["id"]), bool(b.get("ok")),
                                               str(b.get("note") or ""), b.get("asset_id"),
                                               int(b.get("chars") or 0))}


@router.get("/state")
def state(x_marketing_token: str | None = Header(default=None)) -> dict:
    guard(x_marketing_token)
    intel, _, _ = code()
    text = intel.health_text()
    loose = intel.unmatched_text()
    con = intel.db()
    notes = intel.alerts(con, lambda *a: None)
    con.close()
    return {"ok": True, "text": text, "unmatched": loose, "alerts": notes}


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(x_marketing_token: str | None = Header(default=None)) -> str:
    guard(x_marketing_token)
    intel, strategy, _ = code()
    return strategy.dashboard(quiet=True).read_text(encoding="utf-8")


@router.get("/report", response_class=PlainTextResponse)
def report(x_marketing_token: str | None = Header(default=None)) -> str:
    guard(x_marketing_token)
    intel, strategy, _ = code()
    done = sorted(p for p in intel.REPORTS.glob("20*.md"))
    if not done:
        done = [strategy.report(quiet=True)]
    return done[-1].read_text(encoding="utf-8")


@router.get("/content", response_class=PlainTextResponse)
def content_plan(x_marketing_token: str | None = Header(default=None)) -> str:
    guard(x_marketing_token)
    intel, _, content = code()
    done = sorted(intel.REPORTS.glob("plan-*.md"))
    if not done:
        content.plan(content.db(), quiet=True)
        done = sorted(intel.REPORTS.glob("plan-*.md"))
    return done[-1].read_text(encoding="utf-8") if done else "Nothing ranked yet.\n"


@router.get("/backup")
def backup(x_marketing_token: str | None = Header(default=None)) -> Response:
    guard(x_marketing_token)
    intel, _, _ = code()
    return Response(content=intel.backup(quiet=True).read_bytes(),
                    media_type="application/octet-stream")
