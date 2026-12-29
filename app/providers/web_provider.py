from ..security import digest
from .base import Inbound


def incoming(cookie, request_id, text):
    peer = digest(cookie)
    return Inbound("web:" + peer + ":" + request_id, peer, text)
