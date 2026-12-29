"""Small public ASGI surface for the ngrok tunnel, sharing the main worker."""

from starlette.responses import JSONResponse, Response

from .config import cfg
from .main import app
from .providers.twilio_provider import ready


async def gateway(scope, receive, send):
    if scope["type"] != "http":
        return
    path = scope["path"]
    if scope["method"] == "GET" and path == "/health":
        ok = (
            cfg.WHATSAPP_PROVIDER == "twilio"
            and ready()
            and cfg.TWILIO_VALIDATE_SIGNATURE
        )
        response = JSONResponse(
            {"ok": ok, "gateway": "twilio"}, status_code=200 if ok else 503
        )
    elif (
        scope["method"] == "POST"
        and path in ("/webhook/twilio", "/webhook/twilio/status")
        and cfg.TWILIO_VALIDATE_SIGNATURE
    ):
        return await app(scope, receive, send)
    else:
        response = Response(status_code=404)
    return await response(scope, receive, send)
