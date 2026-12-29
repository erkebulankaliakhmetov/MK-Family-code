import hashlib
import hmac
import json
import re

import httpx
from fastapi import HTTPException

from ..config import cfg
from .base import Inbound, TransportError, download


def decode(raw, signature):
    if not cfg.whatsapp:
        raise HTTPException(503)
    expected = (
        "sha256="
        + hmac.new(cfg.META_APP_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(expected.encode(), signature.encode()):
        raise HTTPException(403)
    batch = []
    try:
        data = json.loads(raw)
        if data.get("object") != "whatsapp_business_account":
            return []
        for entry in data["entry"]:
            if entry["id"] != cfg.WHATSAPP_BUSINESS_ACCOUNT_ID:
                continue
            for change in entry["changes"]:
                v = change["value"]
                if (
                    v.get("metadata", {}).get("phone_number_id")
                    != cfg.WHATSAPP_PHONE_NUMBER_ID
                ):
                    continue
                for i in v.get("statuses", []):
                    batch.append(
                        (
                            i["id"],
                            i["status"],
                            str((i.get("errors") or [{}])[0].get("code", "")),
                        )
                    )
                for m in v.get("messages", []):
                    if not re.fullmatch(r"\d{7,15}", m["from"]):
                        continue
                    item = Inbound("meta:" + m["id"], m["from"])
                    if m["type"] == "text":
                        item.text = m["text"]["body"]
                    elif m["type"] == "audio":
                        item.audio = m["audio"]["id"]
                        item.mime = m["audio"].get("mime_type", "audio/ogg")
                    else:
                        item.unsupported = True
                    batch.append(item)
        return batch
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(400)


def graph(path):
    return f"https://graph.facebook.com/{cfg.GRAPH_API_VERSION}/{path}"


def headers():
    return {"Authorization": "Bearer " + cfg.WHATSAPP_ACCESS_TOKEN}


class Meta:
    name = "meta"

    def media(self, locator, mime):
        if not locator.isdigit():
            raise TransportError("media_id")
        r = httpx.get(
            graph(locator),
            headers=headers(),
            params={"phone_number_id": cfg.WHATSAPP_PHONE_NUMBER_ID},
            timeout=12,
        )
        r.raise_for_status()
        return download(
            r.json()["url"],
            headers(),
            mime,
            ("lookaside.fbsbx.com", "facebook.com", "fbcdn.net"),
        )

    def send(self, peer, body):
        try:
            r = httpx.post(
                graph(cfg.WHATSAPP_PHONE_NUMBER_ID + "/messages"),
                headers=headers(),
                json={
                    "messaging_product": "whatsapp",
                    "recipient_type": "individual",
                    "to": peer,
                    "type": "text",
                    "text": {"body": body, "preview_url": False},
                },
                timeout=12,
            )
            if not r.is_success:
                try:
                    code = r.json()["error"]["code"]
                except (ValueError, KeyError, TypeError):
                    code = r.status_code
                raise TransportError(
                    code,
                    temporary=code != 131031
                    and (
                        r.status_code >= 500
                        or r.status_code == 429
                        or code in (130429, 131016)
                    ),
                )
            return r.json()["messages"][0]["id"]
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise TransportError("connect", temporary=True)
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
            raise TransportError("unknown", uncertain=True)
