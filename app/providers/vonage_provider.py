"""Vonage Messages API Sandbox for WhatsApp. Only sandbox traffic is supported."""

import hashlib
import hmac
import re
import time
from datetime import datetime
from uuid import UUID

import httpx
import jwt

from ..ai import MAX_AUDIO, MIMES
from ..config import cfg
from .base import Inbound, TransportError

ENDPOINT = "https://messages-sandbox.nexmo.com/v1/messages"
STATUS = {
    "submitted": "accepted",
    "delivered": "delivered",
    "read": "read",
    "rejected": "failed",
    "undeliverable": "undelivered",
    "failed": "failed",
    "expired": "undelivered",
}


def number(value):
    if isinstance(value, dict):
        value = value.get("number")
    if not isinstance(value, str):
        return ""
    digits = re.sub(r"[\s()-]", "", value).removeprefix("+")
    return digits if re.fullmatch("[1-9][0-9]{6,14}", digits) else ""


def allowed(peer):
    return bool(
        peer
        and number(peer) == peer
        and peer != cfg.VONAGE_WHATSAPP_NUMBER
        and peer in cfg.VONAGE_TESTERS.split(",")
    )


def valid_signature(raw, header, secret):
    """Optional additional check when signed callbacks are enabled."""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            issuer="Vonage",
            leeway=30,
            options={"require": ["api_key", "iat", "payload_hash"]},
        )
        return (
            claims["api_key"] == cfg.VONAGE_API_KEY
            and 0 <= time.time() + 30 - int(claims["iat"]) <= 330
            and hmac.compare_digest(
                claims["payload_hash"], hashlib.sha256(raw).hexdigest()
            )
        )
    except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
        return False


def media_url(url):
    # Accept only Vonage media endpoints, never a user-provided arbitrary URL.
    return (
        isinstance(url, str)
        and len(url) <= 2048
        and re.fullmatch(
            r"https://api(?:-(?:eu|us|ap)(?:-[0-9]+)?)?\.(?:nexmo|vonage)\.com"
            r"(?::443)?/v[1-3]/media/[A-Za-z0-9_-]+(?:\.[A-Za-z0-9]+)?(?:\?[^\s#\\]*)?",
            url,
        )
        is not None
    )


def error_number(data):
    if not isinstance(data, dict):
        return ""
    code = str(data.get("code", ""))
    if re.fullmatch("[0-9]{3,8}", code):
        return code
    match = re.search(r"[#/](\d{3,8})/?$", str(data.get("type", "")))
    return match[1] if match else ""


def decode(data, route):
    """Return a queued event and original receive time, or ignore foreign events."""
    if not isinstance(data, dict):
        raise TypeError("JSON object expected")
    sender, recipient = data.get("from"), data.get("to")
    legacy = isinstance(sender, dict)
    channel = sender.get("type") if legacy else data.get("channel")
    if channel != "whatsapp":
        return None, None
    status = route == "status"
    peer, local = (recipient, sender) if status else (sender, recipient)
    peer = number(peer)
    if number(local) != cfg.VONAGE_WHATSAPP_NUMBER or not allowed(peer):
        print(
            "Vonage · пропуск. Проверьте номер Sandbox и список телефонов.", flush=True
        )
        return None, None
    if status != ("status" in data):
        print("Vonage · проверьте, не перепутаны ли два адреса webhooks.", flush=True)
        raise ValueError("route")
    mid = str(UUID(str(data.get("message_uuid", ""))))
    if status:
        label = STATUS.get(str(data["status"]))
        if not label:
            return None, None
        return (mid, label, error_number(data.get("error"))), None
    received = time.time()
    if "timestamp" in data:
        original = datetime.fromisoformat(str(data["timestamp"]))
        if original.tzinfo is None:
            raise ValueError("timestamp")
        # Retries must not open a new 24-hour WhatsApp window.
        if not -300 <= received - original.timestamp() < 86300:
            return None, None
        received = min(received, original.timestamp())
    item = Inbound("vonage:" + mid, peer)
    content = data["message"]["content"] if legacy else data
    kind = content.get("type" if legacy else "message_type")
    if kind == "text" and isinstance(content.get("text"), str):
        item.text = content["text"]
        if len(item.text) > 900:
            item.text, item.unsupported = "", True
    elif (
        kind == "audio"
        and isinstance(content.get("audio"), dict)
        and media_url(content["audio"].get("url"))
    ):
        item.audio = content["audio"]["url"]
        item.mime = "audio/ogg"
    else:
        if kind == "audio":
            print("Vonage · неизвестный формат ссылки на голосовое.", flush=True)
        item.unsupported = True
    return item, received


class Vonage:
    name = "vonage"

    def media(self, locator, mime):
        if not media_url(locator):
            raise TransportError("media_host")
        # Standard sandbox media is fetched with no API credentials.
        with httpx.stream(
            "GET", locator, timeout=15, follow_redirects=False, trust_env=False
        ) as result:
            if result.status_code != 200:
                print(f"Vonage · аудио HTTP {result.status_code}", flush=True)
                raise TransportError("media_http")
            kind = (
                result.headers.get("content-type", mime).split(";")[0].strip().lower()
            )
            if kind in ("application/octet-stream", "application/ogg", "audio/x-ogg"):
                kind = "audio/ogg"
            if kind not in MIMES:
                raise TransportError("audio_type")
            body = bytearray()
            for chunk in result.iter_bytes(65536):
                if len(body) + len(chunk) > MAX_AUDIO:
                    raise TransportError("audio_size")
                body.extend(chunk)
            return bytes(body), kind

    def send(self, peer, body):
        if not allowed(peer) or cfg.WHATSAPP_PROVIDER != "vonage" or not cfg.whatsapp:
            raise TransportError("not_allowed")
        try:
            result = httpx.post(
                ENDPOINT,
                auth=(cfg.VONAGE_API_KEY, cfg.VONAGE_API_SECRET),
                json={
                    "channel": "whatsapp",
                    "message_type": "text",
                    "from": cfg.VONAGE_WHATSAPP_NUMBER,
                    "to": peer,
                    "text": body,
                },
                timeout=15,
                follow_redirects=False,
                trust_env=False,
            )
            if not result.is_success:
                status = result.status_code
                try:
                    code = error_number(result.json()) or str(status)
                except ValueError:
                    code = str(status)
                print(f"Vonage · отправка HTTP {status} · код {code}", flush=True)
                raise TransportError(
                    code,
                    temporary=status == 429,
                    uncertain=status >= 500 or status == 408,
                )
            mid = str(UUID(str(result.json()["message_uuid"])))
            print("Vonage · ответ принят API, ожидаю статус доставки.", flush=True)
            return mid
        except (httpx.ConnectError, httpx.ConnectTimeout):
            print("Vonage · нет соединения с API.", flush=True)
            raise TransportError("connect", temporary=True) from None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            # A write may already have reached Vonage. Do not duplicate the reply.
            print("Vonage · результат отправки неизвестен.", flush=True)
            raise TransportError("unknown", uncertain=True) from None
