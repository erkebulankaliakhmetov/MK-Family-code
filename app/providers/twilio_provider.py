import base64
import json
import re
from urllib.parse import parse_qsl

from fastapi import HTTPException
from requests import exceptions as net
from starlette.datastructures import FormData
from twilio.base.exceptions import TwilioRestException
from twilio.http.http_client import TwilioHttpClient
from twilio.request_validator import RequestValidator
from twilio.rest import Client

from ..config import cfg
from .base import Inbound, TransportError, download


def sender():
    return "whatsapp:" + cfg.TWILIO_WHATSAPP_NUMBER.removeprefix("whatsapp:")


def ready():
    return bool(
        cfg.TWILIO_ACCOUNT_SID
        and cfg.TWILIO_AUTH_TOKEN
        and re.fullmatch(r"whatsapp:\+\d{7,15}", sender())
        and re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::\d+)?/?", cfg.PUBLIC_BASE_URL)
    )


def decode(raw, path, signature, local=False):
    if not ready():
        raise HTTPException(503)
    try:
        params = FormData(
            parse_qsl(
                raw.decode("utf-8"),
                keep_blank_values=True,
                max_num_fields=150,
                errors="strict",
            )
        )
        if len(params) != len(params.multi_items()):
            raise ValueError
    except (ValueError, UnicodeError):
        raise HTTPException(400)
    # Подпись привязана к внешнему HTTPS URL, а адрес за прокси может быть локальным.
    url = cfg.PUBLIC_BASE_URL.rstrip("/") + path
    if cfg.TWILIO_VALIDATE_SIGNATURE or not local:
        if (
            not signature
            or not signature.isascii()
            or not RequestValidator(cfg.TWILIO_AUTH_TOKEN).validate(
                url, params, signature
            )
        ):
            raise HTTPException(403)
    if params.get("AccountSid") != cfg.TWILIO_ACCOUNT_SID:
        raise HTTPException(403)
    sid = params.get("MessageSid", "")
    if not re.fullmatch(r"(?:SM|MM)[a-fA-F0-9]{32}", sid):
        raise HTTPException(400)
    if path.endswith("status"):
        return (sid, params.get("MessageStatus", ""), params.get("ErrorCode", ""))
    peer = params.get("From", "")
    if params.get("To") != sender() or not re.fullmatch(r"whatsapp:\+\d{7,15}", peer):
        raise HTTPException(403)
    msg = Inbound("twilio:" + sid, peer, params.get("Body", ""))
    button = params.get("ButtonPayload", "")
    if re.fullmatch(r"pick:MK\d{3,6}", button):
        msg.text = "/pick " + button[5:]
    if params.get("NumMedia", "0") != "0":
        mime = params.get("MediaContentType0", "")
        if mime.startswith("audio/") and params.get("MediaUrl0"):
            msg.audio = params["MediaUrl0"]
            msg.mime = mime
        else:
            msg.unsupported = True
    return msg


class Twilio:
    name = "twilio"

    def media(self, locator, mime):
        sid = cfg.TWILIO_ACCOUNT_SID
        if not re.fullmatch(
            r"https://api\.twilio\.com/2010-04-01/Accounts/"
            + re.escape(sid)
            + r"/Messages/(?:MM|SM)[A-Fa-f0-9]{32}/Media/ME[A-Fa-f0-9]{32}",
            locator,
        ):
            raise TransportError("media_url")
        pair = (
            cfg.TWILIO_API_KEY_SID + ":" + cfg.TWILIO_API_KEY_SECRET
            if cfg.TWILIO_API_KEY_SID and cfg.TWILIO_API_KEY_SECRET
            else sid + ":" + cfg.TWILIO_AUTH_TOKEN
        )
        auth = "Basic " + base64.b64encode(pair.encode()).decode()
        return download(
            locator,
            {"Authorization": auth},
            mime,
            ("twilio.com", "twiliocdn.com", "twilio-cdn.com", "amazonaws.com"),
        )

    def send(self, peer, body, buttons=None):
        payload = {"body": body}
        if buttons:
            sid = (
                cfg.TWILIO_CHOICES_KK
                if buttons["lang"] == "kk"
                else cfg.TWILIO_CHOICES_RU
            )
            if re.fullmatch(r"HX[0-9a-fA-F]{32}", sid):
                variables = {"1": " ".join(body.split())}
                variables.update(
                    {str(i): "pick:" + code for i, code in enumerate(buttons["ids"], 2)}
                )
                payload = {
                    "content_sid": sid,
                    "content_variables": json.dumps(variables, ensure_ascii=False),
                }
        client = Client(
            cfg.TWILIO_ACCOUNT_SID,
            cfg.TWILIO_AUTH_TOKEN,
            http_client=TwilioHttpClient(timeout=12, max_retries=0),
        )
        try:
            return client.messages.create(
                from_=sender(),
                to=peer,
                **payload,
                status_callback=cfg.PUBLIC_BASE_URL.rstrip("/")
                + "/webhook/twilio/status",
            ).sid
        except TwilioRestException as e:
            raise TransportError(
                e.code or e.status, temporary=e.status == 429 or e.status >= 500
            )
        except net.ConnectTimeout:
            raise TransportError("connect", temporary=True)
        except net.RequestException as e:
            before_send = any(
                s in str(e)
                for s in (
                    "Failed to establish a new connection",
                    "NameResolutionError",
                    "Failed to resolve",
                )
            )
            raise TransportError(
                "network", temporary=before_send, uncertain=not before_send
            )
