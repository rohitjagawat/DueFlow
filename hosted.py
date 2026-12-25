"""Hosted SaaS entrypoint. Each account owns an independent workspace."""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

os.environ["DUEFLOW_HOSTED"] = "1"
import app as core
from storage import DSN, postgres
if os.getenv("VERCEL") and not DSN:
    raise RuntimeError("DATABASE_URL required")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
ROOT = Path(os.getenv("SAAS_DATA", core.ROOT / "data" / "hosted"))
ORIGIN = os.getenv("PUBLIC_URL") or ("https://"+os.environ["VERCEL_PROJECT_PRODUCTION_URL"] if os.getenv("VERCEL") else "http://127.0.0.1:8100").rstrip("/")
SECURE = ORIGIN.startswith("https://")
if not SECURE and ORIGIN != "http://127.0.0.1:8100":
    raise RuntimeError("Set PUBLIC_URL to your HTTPS origin")
COOKIE = "__Host-dueflow" if SECURE else "dueflow_preview"
LIFETIME = 12 * 3600
TRIAL = int(os.getenv("TRIAL_DAYS", "14")) * 86400
PLAN = os.getenv("RAZORPAY_PLAN_ID")
KEY = os.getenv("RAZORPAY_KEY_ID")
SECRET = os.getenv("RAZORPAY_KEY_SECRET")
WEBHOOK = os.getenv("RAZORPAY_WEBHOOK_SECRET")
LABEL = os.getenv("PLAN_LABEL")
BILLING = all((PLAN, KEY, SECRET, WEBHOOK, LABEL))


@contextmanager
def accounts(create=False):
    if DSN:
        with postgres("dueflow_accounts",create) as c:
            yield c
        return
    c = sqlite3.connect(ROOT / "accounts.db", timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def setup():
    if not DSN: ROOT.mkdir(parents=True, exist_ok=True)
    with accounts(create=True) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS owners(
          id TEXT PRIMARY KEY, business TEXT NOT NULL, login TEXT UNIQUE NOT NULL,
          salt BLOB NOT NULL, password BLOB NOT NULL, trial INTEGER NOT NULL,
          subscription TEXT UNIQUE, checkout TEXT, status TEXT DEFAULT 'trial',
          paid_until INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sessions(
          token BLOB PRIMARY KEY, owner TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_calls(owner TEXT, at INTEGER);
        CREATE TABLE IF NOT EXISTS attempts(ip TEXT, login TEXT, at INTEGER);
        CREATE TABLE IF NOT EXISTS activity(owner TEXT, at INTEGER, action TEXT);
        """)


setup()


def now():
    return int(time.time())


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64*1024**2)


def owner_for(request):
    with accounts() as c:
        return c.execute("""SELECT owners.* FROM owners JOIN sessions ON owners.id=sessions.owner
            WHERE token=? AND expires>?""", (digest(request.cookies.get(COOKIE, "")), now())).fetchone()


def writable(owner):
    return max(owner["trial"], owner["paid_until"]) > now()


@app.middleware("http")
async def gate(request: Request, next_call):
    path = request.url.path
    write = request.method not in ("GET", "HEAD", "OPTIONS")
    if request.headers.get("host") != urlsplit(ORIGIN).netloc and path!="/health":
        return Response(status_code=400)
    if write and path != "/billing/webhook" and request.headers.get("origin") != ORIGIN:
        return JSONResponse({"detail":"Invalid request origin."}, 403)
    if int(request.headers.get("content-length", "0")) > 4*1024**2+65536:
        return JSONResponse({"detail":"Hosted uploads are limited to 4 MB."},413)
    public = path in {"/login","/health","/auth/login","/auth/signup","/billing/webhook",
                      "/static/style.css","/static/login.js","/static/dueflow.svg"}
    token = None
    if not public:
        owner = await run_in_threadpool(owner_for, request)
        if not owner:
            if path == "/":
                return RedirectResponse("/login", 303)
            return JSONResponse({"detail":"Sign in again."}, 401)
        if write and path!="/api/logout" and path.startswith("/api/") and not writable(owner):
            return JSONResponse({"detail":"Read-only workspace. Manage billing in Settings."}, 402)
        if path=="/api/demo/clear":
            return JSONResponse({"detail":"Hosted accounts have no demo records."},404)
        request.state.owner = owner
        token = core.workspace.set(ROOT / owner["id"])
    try:
        result = await next_call(request)
        if token and write and result.status_code < 300:
            with accounts() as c:
                c.execute("INSERT INTO activity VALUES(?,?,?)",
                          (owner["id"],now(),request.method+" "+path))
        result.headers["Cache-Control"] = "no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
        return result
    finally:
        if token:
            core.workspace.reset(token)


@app.get("/health")
def health():
    return {"ok":True}


@app.get("/login")
def login_page():
    return FileResponse(core.ROOT/"static"/"login.html")


class Credentials(BaseModel):
    business: str = Field(default="",max_length=120)
    login: str = Field(pattern=r"^[a-zA-Z0-9_.-]{4,64}$")
    password: str = Field(min_length=12,max_length=128)


@app.post("/auth/login")
@app.post("/auth/signup")
def authenticate(request:Request, data:Credentials, response:Response):
    login = data.login.lower()
    signup = request.url.path == "/auth/signup"
    with accounts() as c:
        c.execute("DELETE FROM attempts WHERE at<?",(now()-600,))
        count = c.execute("SELECT count(*) FROM attempts WHERE ip=? OR login=?",
                          (request.client.host,login)).fetchone()[0]
        if count >= 15:
            raise HTTPException(429,"Too many attempts. Try again in ten minutes.")
        c.execute("INSERT INTO attempts VALUES(?,?,?)",(request.client.host,login,now()))
        row = c.execute("SELECT * FROM owners WHERE login=?",(login,)).fetchone()
    salt = secrets.token_bytes(16) if signup or not row else row["salt"]
    hashed = password_hash(data.password,salt)
    with accounts() as c:
        if signup:
            if not data.business.strip():
                raise HTTPException(422,"Enter a business name.")
            uid = secrets.token_hex(16)
            try:
                c.execute("INSERT INTO owners(id,business,login,salt,password,trial) VALUES(?,?,?,?,?,?)",
                          (uid,data.business.strip(),login,salt,hashed,now()+TRIAL))
            except sqlite3.IntegrityError:
                raise HTTPException(409,"Choose another username.")
            context = core.workspace.set(ROOT/uid)
            try:
                core.init(demo=False)
            finally:
                core.workspace.reset(context)
        else:
            if not row or not hmac.compare_digest(row["password"],hashed):
                raise HTTPException(401,"Invalid username or password.")
            uid = row["id"]
        session = secrets.token_urlsafe(32)
        c.execute("DELETE FROM sessions WHERE expires<=? OR token=?",
                  (now(),digest(request.cookies.get(COOKIE,""))))
        c.execute("INSERT INTO sessions VALUES(?,?,?)",(digest(session),uid,now()+LIFETIME))
    response.set_cookie(COOKIE,session,httponly=True,secure=SECURE,samesite="lax",max_age=LIFETIME)
    return {"business":data.business if signup else row["business"]}


@app.post("/api/logout")
def logout(request:Request,response:Response):
    with accounts() as c:
        c.execute("DELETE FROM sessions WHERE token=?",(digest(request.cookies[COOKIE]),))
    response.delete_cookie(COOKIE,secure=SECURE,httponly=True,samesite="lax")
    return {"ok":True}


@app.get("/api/meta")
def hosted_meta():
    return {"gemini":bool(os.getenv("GEMINI_API_KEY")), "hosted": True, "demo":False,"today":str(core.date.today())}


@app.get("/api/account")
def account(request:Request):
    owner = request.state.owner
    with accounts() as c:
        activity = c.execute("SELECT at, action FROM activity WHERE owner=? ORDER BY at DESC LIMIT 20",
                             (owner["id"],)).fetchall()
    return dict(business=owner["business"],login=owner["login"],status=owner["status"],
                access_until=max(owner["trial"],owner["paid_until"]),writable=writable(owner),
                plan=LABEL if BILLING else None,activity=[dict(r) for r in activity])

def provider(method, path, body=None):
    try:
        reply = httpx.request(method,"https://api.razorpay.com/v1/subscriptions"+path,
                              auth=(KEY,SECRET),json=body,timeout=10)
        reply.raise_for_status()
        return reply.json()
    except (httpx.HTTPError,ValueError):
        raise HTTPException(502,"Could not confirm billing with Razorpay. Check billing before retrying.")


@app.post("/billing/start")
def start(request:Request):
    if not BILLING:
        raise HTTPException(503,"Billing is not configured.")
    uid = request.state.owner["id"]
    with accounts() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT * FROM owners WHERE id=?",(uid,)).fetchone()
        if row["status"]=="created" and row["checkout"]:
            return {"url":row["checkout"]}
        if row["status"] not in ("trial","cancelled","completed","expired") or row["paid_until"]>now():
            raise HTTPException(409,"Check the current subscription before starting another.")
        c.execute("UPDATE owners SET status='starting',subscription=NULL,checkout=NULL WHERE id=?",(uid,))
    # A timeout is ambiguous. Leave 'starting' for reconciliation instead of double charging.
    sub = provider("POST","",{"plan_id":PLAN,"total_count":12,"quantity":1,
                              "customer_notify":1,"notes":{"workspace":uid}})
    if not sub.get("short_url","").startswith("https://"):
        raise HTTPException(502,"Missing checkout URL.")
    with accounts() as c:
        c.execute("UPDATE owners SET subscription=?,checkout=?,status='created' WHERE id=?",
                  (sub["id"],sub["short_url"],uid))
    return {"url":sub["short_url"]}


def refresh_subscription(sid):
    sub = provider("GET","/"+sid)
    if sub.get("id") != sid or sub.get("plan_id") != PLAN:
        raise HTTPException(409,"Unexpected subscription.")
    with accounts() as c:
        if sub["status"]=="active" and sub.get("paid_count",0)>0 and sub.get("current_end"):
            c.execute("UPDATE owners SET paid_until=CASE WHEN paid_until>? THEN paid_until ELSE ? END WHERE subscription=?",
                      (int(sub["current_end"]),int(sub["current_end"]),sid))
        c.execute("UPDATE owners SET status=? WHERE subscription=?",(sub["status"],sid))
    return {"status":sub["status"]}


@app.post("/billing/manage/{operation}")
def manage(operation:str,request:Request):
    owner=request.state.owner
    sid=owner["subscription"]
    if not BILLING or not sid:
        raise HTTPException(409,"No subscription available.")
    if operation=="cancel":
        provider("POST","/"+sid+"/cancel",{"cancel_at_cycle_end":0})
    elif operation!="refresh":
        raise HTTPException(404)
    return refresh_subscription(sid)


@app.post("/billing/webhook")
async def webhook(request:Request):
    raw=await request.body()
    if not BILLING or not hmac.compare_digest(hmac.new(WEBHOOK.encode(),raw,"sha256").hexdigest(),
                                               request.headers.get("x-razorpay-signature","")):
        raise HTTPException(403,"Invalid signature.")
    event=json.loads(raw)
    sid=event.get("payload",{}).get("subscription",{}).get("entity",{}).get("id")
    with accounts() as c:
        if not sid or not c.execute("SELECT 1 FROM owners WHERE subscription=?",(sid,)).fetchone():
            return {"ignored":True}
    return await run_in_threadpool(refresh_subscription,sid)


@app.post("/api/extract/gemini")
async def hosted_extract(request:Request,file:core.UploadFile=core.File(...),consent:bool=core.Form(False)):
    if consent and os.getenv("GEMINI_API_KEY"):
        await run_in_threadpool(reserve_call,request.state.owner["id"])
    return await core.gemini_invoice.extract(file,consent)


def reserve_call(uid):
    with accounts() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("DELETE FROM ai_calls WHERE at<?",(now()-86400,))
        total=c.execute("SELECT count(*) FROM ai_calls").fetchone()[0]
        used=c.execute("SELECT count(*) FROM ai_calls WHERE owner=?",(uid,)).fetchone()[0]
        if total>=50 or used>=5:
            raise HTTPException(429,"Daily Gemini limit reached. Use standard extraction.")
        c.execute("INSERT INTO ai_calls VALUES(?,?)",(uid,now()))


app.mount("/",core.app)
