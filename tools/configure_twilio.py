"""Local Windows wizard. Never send credentials or print any token."""

import os
import re
from getpass import getpass
from tempfile import NamedTemporaryFile

from dotenv import dotenv_values, set_key

from app.config import ROOT


def ask(label, pattern, old, secret=False):
    while True:
        suffix = " [Enter = сохранить текущее]" if old else ""
        val = (
            (getpass if secret else input)(label + suffix + " > ").strip() or old or ""
        )
        if re.fullmatch(pattern, val):
            return val
        print("Проверьте формат и повторите ввод.")


def configure():
    path = ROOT / ".env"
    if not path.exists():
        raise SystemExit("Сначала запустите setup.bat.")
    data = dotenv_values(path, interpolate=False)
    print("Настройка WhatsApp. Секрет вводится без отображения символов.")
    sid = ask(
        "Account SID (AC...)", r"AC[a-fA-F0-9]{32}", data.get("TWILIO_ACCOUNT_SID")
    )
    auth = ask(
        "Auth Token",
        r"[A-Za-z0-9_-]{20,128}",
        data.get("TWILIO_AUTH_TOKEN")
        if sid == data.get("TWILIO_ACCOUNT_SID")
        else None,
        True,
    )
    phone = ask(
        "Номер отправителя Twilio (+...)",
        r"\+[1-9]\d{6,14}",
        (data.get("TWILIO_WHATSAPP_NUMBER") or "").removeprefix("whatsapp:"),
    )
    url = ask(
        "Публичный HTTPS-адрес ngrok без пути",
        r"https://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/?",
        data.get("PUBLIC_BASE_URL"),
    ).rstrip("/")
    values = dict(
        TWILIO_ACCOUNT_SID=sid,
        TWILIO_AUTH_TOKEN=auth,
        TWILIO_WHATSAPP_NUMBER=phone,
        PUBLIC_BASE_URL=url,
        WHATSAPP_PROVIDER="twilio",
        TWILIO_VALIDATE_SIGNATURE="true",
    )
    if sid != data.get("TWILIO_ACCOUNT_SID"):
        values.update(
            TWILIO_API_KEY_SID="",
            TWILIO_API_KEY_SECRET="",
            TWILIO_CHOICES_RU="",
            TWILIO_CHOICES_KK="",
        )
    with NamedTemporaryFile(dir=ROOT, prefix=".env.", delete=False) as tmp:
        tmp.write(path.read_bytes())
    try:
        for key, value in values.items():
            set_key(tmp.name, key, value, quote_mode="never")
        os.replace(tmp.name, path)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    print("Сохранено. Запустите start_twilio.bat. Адреса POST для консоли:")
    print(url + "/webhook/twilio")
    print(url + "/webhook/twilio/status")


if __name__ == "__main__":
    configure()
