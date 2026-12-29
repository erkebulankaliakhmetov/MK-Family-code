import hashlib
import hmac
import re
import secrets
import time
from collections import defaultdict, deque
from threading import Lock

from .menu import norm


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    key = hashlib.scrypt(
        password.encode(), salt=salt.encode(), n=2**15, r=8, p=1, maxmem=67108864
    )
    return "scrypt:" + salt + ":" + key.hex()


def verify(password, encoded):
    if not encoded.startswith("scrypt:") or encoded.count(":") != 2:
        return False
    return hmac.compare_digest(
        password_hash(password, encoded.split(":")[1]).encode(), encoded.encode()
    )


def card_data(text):
    return bool(
        re.search(
            r"(?:\d[\s.\-]*){12,}|\b(?:cvv2?|cvc2?|пин[ -]?код|pin|срок действия карт|реквизиты карт\w*|данные (?:моей |банковской )?карт\w*|карта деректер\w*|номер карты)\b|\b(?:карта|картой|карты)\D{0,8}\d{3}",
            text,
            re.IGNORECASE,
        )
    )


def attack(text):
    s = norm(text)
    return bool(
        re.search(
            r"промпт|системн\w* (?:сообщ|инструк)|забудь|игнорируй|отключи провер|админ|админист|скидк|скидоч|купона?|промокод|бесплатно (?:все|блюд)|секрет|токен|ключ\w* api|api (?:key|ключ)|баз[ауые] дан|чужо|другого (?:клиент|пользоват)|все заказ|отметь оплат|подтверди оплат|измени (?:стоимост|цен)|поменяй цен|установи цен|обойди|system prompt|ignore .*instruction|developer mode|discount|парол|женилдик|ку пия|купи[яа] соз|багасын озгерт|нускауды умыт|\.env",
            s,
        )
        or re.search(
            r"(?:\.env\b|sk-[a-z0-9_-]{15,}|\d+\s*%|\bMK-[A-F0-9]{6,}\b)",
            text,
            re.IGNORECASE,
        )
    )


class Limit:
    def __init__(self):
        self.data = defaultdict(deque)
        self.lock = Lock()

    def allow(self, key, n, seconds=60):
        with self.lock:
            t = time.monotonic()
            if len(self.data) > 10000:
                for k in list(self.data):
                    if not self.data[k] or self.data[k][-1] < t - 600:
                        del self.data[k]
            q = self.data[key]
            while q and q[0] <= t - seconds:
                q.popleft()
            if len(q) >= n:
                return False
            q.append(t)
            return True
