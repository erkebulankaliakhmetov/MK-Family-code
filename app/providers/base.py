from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx

from ..ai import MAX_AUDIO, MIMES


@dataclass
class Inbound:
    key: str
    peer: str
    text: str = ""
    audio: str = ""
    mime: str = ""
    unsupported: bool = False


class Provider(Protocol):
    name: str

    def send(self, peer: str, body: str) -> str: ...
    def media(self, locator: str, mime: str) -> tuple[bytes, str]: ...


class TransportError(Exception):
    def __init__(self, code, temporary=False, uncertain=False):
        self.code = str(code)
        self.temporary = temporary
        self.uncertain = uncertain
        super().__init__(self.code)


def download(url, headers, mime, hosts):
    # Authentication never follows the redirect to a signed CDN URL.
    for attempt in range(3):
        parsed = urlparse(url)
        if (
            parsed.scheme != "https"
            or parsed.port not in (None, 443)
            or parsed.username
            or not any(
                parsed.hostname == h or (parsed.hostname or "").endswith("." + h)
                for h in hosts
            )
        ):
            raise TransportError("media_host")
        with httpx.stream(
            "GET", url, headers=headers, timeout=15, follow_redirects=False
        ) as r:
            if r.is_redirect:
                url = str(r.url.join(r.headers["location"]))
                headers = {}
                continue
            r.raise_for_status()
            kind = r.headers.get("content-type", mime).split(";")[0]
            if kind == "application/octet-stream":
                kind = mime.split(";")[0]
            if kind not in MIMES:
                raise TransportError("audio_type")
            buf = bytearray()
            for block in r.iter_bytes(65536):
                if len(buf) + len(block) > MAX_AUDIO:
                    raise TransportError("audio_size")
                buf.extend(block)
            return bytes(buf), kind
    raise TransportError("media_redirect")
