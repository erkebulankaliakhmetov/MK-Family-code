"""Start one local UI and one restricted tunnel listener in the same process."""

import threading
import time

import uvicorn

from app.config import cfg
from app.gateway import gateway
from app.main import app
from app.providers.twilio_provider import ready


def start():
    if (
        cfg.WHATSAPP_PROVIDER != "twilio"
        or not ready()
        or not cfg.TWILIO_VALIDATE_SIGNATURE
    ):
        raise SystemExit(
            "Run configure_twilio.bat first. Keep signature validation enabled."
        )
    options = dict(host="127.0.0.1", access_log=False, proxy_headers=False, ws="none")
    public = uvicorn.Server(
        uvicorn.Config(gateway, port=3001, lifespan="off", **options)
    )
    ui = uvicorn.Server(uvicorn.Config(app, port=3000, **options))

    def tunnel():
        while not ui.started and not ui.should_exit:
            time.sleep(0.1)
        if ui.started:
            print(
                "Incoming POST: " + cfg.PUBLIC_BASE_URL.rstrip("/") + "/webhook/twilio",
                flush=True,
            )
            print(
                "Status POST: "
                + cfg.PUBLIC_BASE_URL.rstrip("/")
                + "/webhook/twilio/status",
                flush=True,
            )
            try:
                public.run()
            finally:
                ui.should_exit = True

    task = threading.Thread(target=tunnel, daemon=True)
    task.start()
    try:
        ui.run()
    finally:
        ui.should_exit = True
        public.should_exit = True
        task.join(timeout=4)


if __name__ == "__main__":
    start()
