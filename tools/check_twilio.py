"""Read-only diagnostics, run explicitly. Never contact a customer or print credentials."""

import re
import sys

import httpx
from twilio.http.http_client import TwilioHttpClient
from twilio.rest import Client

from app.config import cfg
from app.providers.twilio_provider import ready


def checks(client, account):
    if (
        cfg.WHATSAPP_PROVIDER != "twilio"
        or not ready()
        or not cfg.TWILIO_VALIDATE_SIGNATURE
    ):
        yield (
            False,
            "Сначала запустите configure_twilio.bat. Проверка подписи должна быть включена.",
        )
        return
    base = cfg.PUBLIC_BASE_URL.rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?", base):
        yield False, "Проверьте адрес HTTPS."
        return
    for address, label in [
        ("http://127.0.0.1:3001", "Порт 3001"),
        (base, "Внешний HTTPS-туннель"),
    ]:
        try:
            response = client.get(
                address + "/health", headers={"ngrok-skip-browser-warning": "1"}
            )
            good = response.status_code == 200 and response.json() == {
                "ok": True,
                "gateway": "twilio",
            }
        except (ValueError, httpx.HTTPError):
            good = False
        yield (
            good,
            label
            + (
                " доступен."
                if good
                else " недоступен. Проверьте ngrok и start_twilio.bat."
            ),
        )
    try:
        record = account()
        ok = record.status == "active" and record.sid == cfg.TWILIO_ACCOUNT_SID
        if ok and record.type == "Trial":
            yield (
                True,
                "Авторизация Twilio прошла. Trial может ограничивать свободные ответы.",
            )
        else:
            yield (
                ok,
                "Аккаунт Twilio активен."
                if ok
                else "Проверьте статус аккаунта Twilio.",
            )
    except Exception:
        yield (
            False,
            "Не удалось прочитать статус аккаунта Twilio. Проверьте сеть, SID и токен.",
        )


def read_account():
    client = Client(
        cfg.TWILIO_ACCOUNT_SID,
        cfg.TWILIO_AUTH_TOKEN,
        http_client=TwilioHttpClient(timeout=10, max_retries=0),
    )
    return client.api.accounts(cfg.TWILIO_ACCOUNT_SID).fetch()


def main():
    good = True
    with httpx.Client(timeout=8, follow_redirects=False) as client:
        for ok, label in checks(client, read_account):
            good = good and ok
            print("OK" if ok else "!!", label)
    print(
        "Сообщения не отправлялись. Фактическую доставку смотрите в панели оператора после сообщения с телефона."
    )
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
