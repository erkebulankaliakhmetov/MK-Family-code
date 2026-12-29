"""Local, read-only preflight. Does not contact providers or show credentials."""

from app import ai, network
from app.config import cfg
from app.menu import REPORT
from app.providers.twilio_provider import ready


def check():
    print("Меню", REPORT["unique_ids"], "позиций,", REPORT["branches"], "филиалов")
    print(
        "ИИ",
        cfg.AI_PROVIDER,
        "· проверка встроенной сети",
        network.predict("хочу взбодриться"),
        "· голос",
        ai.VOICE_FOLDER.name if ai.voice_ready() else "запустите setup_voice.bat",
    )
    print(
        "Панель:",
        "хеш задан"
        if cfg.ADMIN_PASSWORD_HASH.startswith("scrypt:")
        else "нужен python -m app.password",
    )
    print("Канал WhatsApp:", cfg.WHATSAPP_PROVIDER)
    if cfg.WHATSAPP_PROVIDER == "twilio":
        print(
            "Настройки Twilio:",
            "заполнены" if ready() else "проверьте номер, SID, токен и PUBLIC_BASE_URL",
        )
        print(
            "Проверка подписи:",
            "включена"
            if cfg.TWILIO_VALIDATE_SIGNATURE
            else "включите перед публикацией",
        )
        if ready():
            for path in ("/webhook/twilio", "/webhook/twilio/status"):
                print(cfg.PUBLIC_BASE_URL.rstrip("/") + path)
    elif cfg.WHATSAPP_PROVIDER == "meta":
        print("Настройки Meta:", "заполнены" if cfg.whatsapp else "неполные")
    print("Проверены только локальные настройки. Сетевых запросов не было.")


if __name__ == "__main__":
    check()
