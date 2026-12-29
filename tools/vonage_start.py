"""Local MK Family V5 launcher with a separate, restricted WhatsApp listener."""

import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
from contextlib import ExitStack
from getpass import getpass
from tempfile import NamedTemporaryFile

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app import ai, worker
from app.config import ROOT, cfg
from app.main import app, bounded
from app.providers import vonage_provider as provider
from app.security import Limit

SETTINGS = ROOT / "var" / "vonage.json"
NGROK = re.compile(
    r"https://(?:[A-Za-z0-9-]+\.)+ngrok(?:-free)?\.(?:app|dev|io|com|net|xyz)"
)


def gateway(token, signature_secret=""):
    if not re.fullmatch("[A-Za-z0-9_-]{43}", token):
        raise ValueError("invalid webhook token")
    public = FastAPI(
        openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False
    )
    limit = Limit()

    @public.get("/health")
    async def health():
        if cfg.WHATSAPP_PROVIDER != "vonage" or not cfg.whatsapp:
            raise HTTPException(503)
        return {"ok": True, "gateway": "vonage"}

    @public.post("/vonage/{key}/{kind}")
    async def callback(key: str, kind: str, req: Request):
        if kind not in ("inbound", "status") or not hmac.compare_digest(
            key.encode(), token.encode()
        ):
            raise HTTPException(404)
        if cfg.WHATSAPP_PROVIDER != "vonage" or not cfg.whatsapp:
            raise HTTPException(503)
        if not limit.allow(kind, 240):
            raise HTTPException(429)
        raw = await bounded(req, 65536)
        if signature_secret and not provider.valid_signature(
            raw, req.headers.get("authorization", ""), signature_secret
        ):
            print("Vonage · подпись webhook не прошла проверку.", flush=True)
            raise HTTPException(403)
        try:
            item, received = provider.decode(json.loads(raw), kind)
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RecursionError,
            OverflowError,
        ):
            print("Vonage · неверный формат. Проверьте Messages API v1.", flush=True)
            raise HTTPException(400) from None
        if item:
            await run_in_threadpool(worker.enqueue, "vonage", [item], received)
            if kind == "status":
                print(f"Vonage · статус {item[1]} {item[2]}", flush=True)
            else:
                label = (
                    "аудио"
                    if item.audio
                    else "другой формат"
                    if item.unsupported
                    else "текст"
                )
                print(f"Vonage · входящее сообщение · {label}", flush=True)
        # The Sandbox retries even a 204. Acknowledge only after the SQLite commit.
        return Response(status_code=200)

    return public


def tunnel_url():
    try:
        data = httpx.get(
            "http://127.0.0.1:4040/api/tunnels", timeout=1.5, trust_env=False
        ).json()
        for tunnel in data["tunnels"]:
            target = tunnel["config"]["addr"].rstrip("/")
            url = tunnel["public_url"].rstrip("/")
            if NGROK.fullmatch(url) and re.fullmatch(
                r"(?:http://)?(?:localhost|127\.0\.0\.1):3001", target
            ):
                return url
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return ""


def get_domain():
    found = tunnel_url()
    while True:
        if found:
            print(f"Найден туннель на 3001 · {found}")
        value = input(
            "Адрес ngrok HTTPS" + (" [Enter = найденный]" if found else "") + " > "
        )
        url = (value.strip() or found).rstrip("/")
        if NGROK.fullmatch(url):
            return url
        print("Скопируйте только https://... из Forwarding, без стрелки и localhost.")


def new_settings():
    while True:
        api_key = input("API Key из Vonage > ").strip()
        if re.fullmatch("[A-Za-z0-9_-]{4,64}", api_key):
            break
        print("Проверьте API Key.")
    while True:
        sender = provider.number(input("Номер WhatsApp Sandbox от Vonage (from) > "))
        if sender:
            break
        print("Нужен номер с кодом страны.")
    while True:
        phones = input("Ваш WhatsApp с кодом страны (несколько через запятую) > ")
        testers = [provider.number(p) for p in phones.split(",")]
        if all(testers) and sender not in testers:
            break
        print("Проверьте номера. Ваш номер должен отличаться от номера Sandbox.")
    return {
        "api_key": api_key,
        "sender": sender,
        "testers": ",".join(dict.fromkeys(testers)),
        "token": secrets.token_urlsafe(32),
    }


def settings():
    if SETTINGS.is_file():
        try:
            saved = json.loads(SETTINGS.read_text("utf-8"))
            if (
                re.fullmatch("[A-Za-z0-9_-]{4,64}", saved["api_key"])
                and re.fullmatch("[A-Za-z0-9_-]{43}", saved["token"])
                and provider.number(saved["sender"]) == saved["sender"] != ""
                and all(
                    provider.number(n) == n != "" and n != saved["sender"]
                    for n in saved["testers"].split(",")
                )
            ):
                print(
                    "Сохранены настройки. Номеров для теста:",
                    len(saved["testers"].split(",")),
                )
                if (
                    input(
                        "Enter = продолжить, 2 = изменить номера, ключ и ссылки > "
                    ).strip()
                    != "2"
                ):
                    return saved
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        print("После настройки замените оба адреса в Vonage.")
    values = new_settings()
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", dir=SETTINGS.parent, encoding="utf-8", delete=False
    ) as f:
        json.dump(values, f)
    os.replace(f.name, SETTINGS)
    return values


def configure(values, api_secret):
    cfg.VONAGE_API_KEY = values["api_key"]
    cfg.VONAGE_API_SECRET = api_secret
    cfg.VONAGE_WHATSAPP_NUMBER = values["sender"]
    cfg.VONAGE_TESTERS = values["testers"]
    cfg.WHATSAPP_PROVIDER = "vonage"


def show_urls(url, token):
    print("\nВставьте целиком в Messages API Sandbox и нажмите Save webhooks.")
    print("Не показывайте ссылки посторонним. Обе принимают POST.")
    print("\nInbound webhook URL")
    print(f"{url}/vonage/{token}/inbound")
    print("\nStatus webhook URL")
    print(f"{url}/vonage/{token}/status")
    print("\nПроверка туннеля в браузере · " + url + "/health")
    print("Оператор · http://127.0.0.1:3000/operator")
    print(
        "Голос ·",
        "модель найдена" if ai.voice_ready() else "модель не найдена, доступен текст",
    )
    print(
        "Оставьте это окно и ngrok открытыми. Для остановки нажмите Ctrl+C.", flush=True
    )


def serve(url, token, ui_port=3000, public_port=3001):
    signature_secret = os.getenv("VONAGE_SIGNATURE_SECRET", "")
    public = gateway(token, signature_secret)
    options = {
        "host": "127.0.0.1",
        "access_log": False,
        "proxy_headers": False,
        "ws": "none",
        "log_level": "warning",
    }
    ui = uvicorn.Server(uvicorn.Config(app, port=ui_port, **options))
    hooks = uvicorn.Server(
        uvicorn.Config(public, port=public_port, lifespan="off", **options)
    )
    # Bind both ports before starting any queue consumers.
    with ExitStack() as stack:
        sockets = []
        for port in (ui_port, public_port):
            sock = stack.enter_context(socket.socket())
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(
                    f"Не удалось открыть порт {port}. Остановите старое окно бота через Ctrl+C."
                ) from None
            sockets.append(sock)

        def run_hooks():
            while not ui.started and not ui.should_exit:
                time.sleep(0.1)
            if ui.started and not ui.should_exit:
                try:
                    hooks.run(sockets=[sockets[1]])
                finally:
                    ui.should_exit = True

        def announce():
            while not hooks.started and not ui.should_exit:
                time.sleep(0.1)
            if hooks.started and not ui.should_exit:
                print(
                    "Проверка подписи включена."
                    if signature_secret
                    else "Защита Sandbox · секретный путь и список разрешённых телефонов."
                )
                show_urls(url, token)

        task = threading.Thread(target=run_hooks, daemon=True)
        task.start()
        threading.Thread(target=announce, daemon=True).start()
        try:
            ui.run(sockets=[sockets[0]])
        finally:
            ui.should_exit = hooks.should_exit = True
            task.join(timeout=5)


def main():
    print("MK Family V5 · Vonage WhatsApp Sandbox · Windows")
    print("Сначала в отдельном окне выполните ngrok http 3001 --inspect=false")
    print("Кабинет · https://dashboard.nexmo.com/messages/sandbox")
    values = settings()
    secret = ""
    while not secret:
        secret = getpass("API Secret Vonage (ввод скрыт, не сохраняется) > ").strip()
    url = get_domain()
    configure(values, secret)
    serve(url, values["token"])


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nОстановлено.")
