import hmac
import secrets
import threading
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from . import ai, db, service, worker
from .config import ROOT, cfg
from .inventory import Item
from .language import query_of
from .menu import MENU, RAW, REST, search
from .providers import meta_provider as meta
from .providers import twilio_provider as tw
from .providers import web_provider as web
from .security import Limit, digest, verify
from .translation import CATEGORY_KK


@asynccontextmanager
async def lifespan(app):
    db.init()
    stop = threading.Event()
    threads = (
        worker.start(stop)
        if cfg.WHATSAPP_PROVIDER != "off"
        and (tw.ready() if cfg.WHATSAPP_PROVIDER == "twilio" else cfg.whatsapp)
        else []
    )
    for thread in threads:
        thread.start()
    yield
    stop.set()
    for thread in threads:
        thread.join(2)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
static = ROOT / "app" / "static"
app.mount("/static", StaticFiles(directory=static), name="static")
limits = Limit()
auth = {}


@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return JSONResponse({"detail": "invalid input"}, 422)


@app.middleware("http")
async def protect(req: Request, call_next):
    path = req.url.path
    ip = req.client.host if req.client else "-"
    if not path.startswith("/webhook") and not path.startswith("/static/"):
        if not limits.allow((ip, "all"), 300):
            return Response(status_code=429)
        if req.method == "POST" and req.headers.get("X-MK") != "web":
            return Response(status_code=403)
    if req.method == "POST":
        cap = (
            ai.MAX_AUDIO
            if path == "/api/voice"
            else 512 * 1024
            if path.startswith("/webhook")
            else 16384
        )
        size = req.headers.get("content-length", "")
        if size and (not size.isdecimal() or int(size) > cap):
            return Response(status_code=413)
        if not size and path.startswith("/api/") and path != "/api/logout":
            return Response(status_code=411)
    r = await call_next(req)
    r.headers.update(
        {
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'self'",
        }
    )
    return r


async def bounded(req, limit):
    data = bytearray()
    async for block in req.stream():
        if len(data) + len(block) > limit:
            raise HTTPException(413)
        data.extend(block)
    return bytes(data)


def cookie(response, key, value, age):
    response.set_cookie(
        key,
        value,
        max_age=age,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
        path="/",
    )


def session(req: Request):
    value = req.cookies.get("mk", "")
    if len(value) != 43:
        raise HTTPException(401)
    return value


def admin(req: Request):
    if auth.get(digest(req.cookies.get("operator", "")), 0) <= time.time():
        raise HTTPException(401)


def throttle(req, name, limit):
    if not limits.allow((req.client.host, name), limit):
        raise HTTPException(429)


@app.get("/")
def index():
    return FileResponse(static / "index.html")


@app.get("/operator")
def operator():
    return FileResponse(static / "operator.html")


@app.get("/health")
def health():
    return {"ok": True, "menu": len(RAW["menu"]), "restaurants": len(REST)}


@app.get("/api/state")
def state(req: Request, response: Response):
    token = req.cookies.get("mk", "")
    if len(token) != 43:
        token = secrets.token_urlsafe(32)
        cookie(response, "mk", token, 86400 * 14)
    return service.view(digest(token))


@app.get("/api/menu")
@MENU.scope
def catalog(q: str = "", restaurant: str = "", category: str = ""):
    if len(q) > 90:
        raise HTTPException(422)
    found = (search(q) or search(query_of(q))) if q.strip() else MENU.values()
    items = [d for d in found if not restaurant or d.restaurant == restaurant]
    return {
        "restaurants": list(REST.values()),
        "categories": list(dict.fromkeys(d.category for d in items)),
        "categories_kk": CATEGORY_KK,
        "items": [d.card() for d in items if not category or d.category == category],
        "updated": RAW["updated"],
    }


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Message(Strict):
    text: str = Field(min_length=1, max_length=900)
    id: str = Field(pattern=r"^[A-Za-z0-9-]{8,80}$")
    label: str = Field(default="", max_length=100)


class Login(Strict):
    password: str = Field(max_length=200)


class Command(Strict):
    version: str
    action: Literal[
        "confirmed",
        "cooking",
        "done",
        "cancelled",
        "paid",
        "fee",
        "message",
        "tracking",
        "payment",
    ]
    message: str = Field(default="", max_length=500)
    fee: int | None = Field(default=None, ge=0, le=100000)


@app.post("/api/chat")
def chat(req: Request, body: Message, token=Depends(session)):
    throttle(req, "chat", 45)
    msg = web.incoming(token, body.id, body.text)
    service.process("web", msg, display=body.label if body.text.startswith("/") else "")
    return service.view(msg.peer)


@app.post("/api/voice")
async def voice(
    req: Request, language: Literal["auto", "ru", "kk"] = "auto", token=Depends(session)
):
    throttle(req, "voice", 6)
    if not ai.voice_ready():
        raise HTTPException(503)
    data = await bounded(req, ai.MAX_AUDIO)
    mime = req.headers.get("content-type", "").split(";")[0].strip().lower()
    if not data or mime not in ai.MIMES:
        raise HTTPException(422)
    text = await run_in_threadpool(ai.transcribe, data, mime, language)
    msg = web.incoming(token, secrets.token_hex(16), text or "")
    await run_in_threadpool(
        service.process,
        "web",
        msg,
        voice=True,
        error="" if text else "audio",
        voice_language=language,
    )
    return {**service.view(msg.peer), "retry_voice": not text}


@app.post("/api/login")
def login(body: Login, req: Request, response: Response):
    throttle(req, "login", 6)
    if not cfg.ADMIN_PASSWORD_HASH:
        raise HTTPException(503)
    if not verify(body.password, cfg.ADMIN_PASSWORD_HASH):
        raise HTTPException(401)
    for key, expiration in list(auth.items()):
        if expiration < time.time():
            auth.pop(key, None)
    token = secrets.token_urlsafe(36)
    auth[digest(token)] = time.time() + 28800
    cookie(response, "operator", token, 28800)
    return {"ok": True}


@app.post("/api/logout")
def logout(req: Request, response: Response):
    auth.pop(digest(req.cookies.get("operator", "")), None)
    response.delete_cookie("operator")
    return {"ok": True}


@app.get("/api/operator", dependencies=[Depends(admin)])
def dashboard():
    return service.dashboard()


class Feed(Strict):
    items: list[Item] = Field(min_length=1, max_length=1000)


def apply_stock(body):
    try:
        MENU.apply(body.items)
    except ValueError:
        raise HTTPException(422, "unknown or duplicate item")
    return {"updated": len(body.items)}


@app.get("/api/operator/stock/{code}", dependencies=[Depends(admin)])
@MENU.scope
def inspect_item(code: str):
    if code not in MENU.base:
        raise HTTPException(404)
    with db.db() as c:
        row = c.execute(
            "SELECT price,active FROM inventory WHERE id=?", (code,)
        ).fetchone()
    d = MENU.base[code]
    return dict(
        id=code,
        name=d.name,
        restaurant=d.restaurant,
        price=row[0] if row else d.price_kzt,
        available=bool(row[1]) if row else True,
    )


@app.post("/api/operator/stock", dependencies=[Depends(admin)])
def operator_stock(body: Feed):
    return apply_stock(body)


@app.post("/webhook/stock")
async def sync_stock(req: Request):
    if len(cfg.STOCK_TOKEN) < 32 or not hmac.compare_digest(
        req.headers.get("authorization", "").encode(),
        ("Bearer " + cfg.STOCK_TOKEN).encode(),
    ):
        raise HTTPException(403)
    try:
        body = Feed.model_validate_json(await bounded(req, 128 * 1024))
    except ValueError:
        raise HTTPException(422)
    return await run_in_threadpool(apply_stock, body)


@app.post("/api/operator/{code}", dependencies=[Depends(admin)])
def patch(code: str, body: Command):
    try:
        service.update(code, body)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return service.dashboard()


@app.get("/webhook")
@app.get("/webhook/meta")
def verify_meta(req: Request):
    q = req.query_params
    if (
        cfg.WHATSAPP_PROVIDER != "meta"
        or not cfg.WHATSAPP_VERIFY_TOKEN
        or q.get("hub.mode") != "subscribe"
        or not hmac.compare_digest(
            q.get("hub.verify_token", "").encode(), cfg.WHATSAPP_VERIFY_TOKEN.encode()
        )
    ):
        raise HTTPException(403)
    return PlainTextResponse(q.get("hub.challenge", ""))


@app.post("/webhook")
@app.post("/webhook/meta")
async def meta_in(req: Request):
    if cfg.WHATSAPP_PROVIDER != "meta":
        raise HTTPException(404)
    items = meta.decode(
        await bounded(req, 512 * 1024), req.headers.get("x-hub-signature-256", "")
    )
    worker.enqueue("meta", items)
    return {"ok": True}


@app.post("/webhook/twilio")
@app.post("/webhook/twilio/status")
async def twilio_in(req: Request):
    if cfg.WHATSAPP_PROVIDER != "twilio":
        raise HTTPException(404)
    if (
        req.url.query
        or req.headers.get("content-type", "").split(";")[0]
        != "application/x-www-form-urlencoded"
    ):
        raise HTTPException(400)
    local = (
        req.client.host in ("127.0.0.1", "::1")
        and req.url.hostname in ("localhost", "127.0.0.1", "::1")
        and "x-forwarded-for" not in req.headers
    )
    item = tw.decode(
        await bounded(req, 65536),
        req.url.path,
        req.headers.get("X-Twilio-Signature", ""),
        local,
    )
    worker.enqueue("twilio", [item])
    return Response(status_code=204)
