import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


class Config(BaseModel):
    WHATSAPP_PROVIDER: str = Field("off", pattern="^(twilio|meta|vonage|off)$")
    VONAGE_API_KEY: str = Field("", repr=False)
    VONAGE_API_SECRET: str = Field("", repr=False)
    VONAGE_WHATSAPP_NUMBER: str = ""
    VONAGE_TESTERS: str = ""
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_API_KEY_SID: str = ""
    TWILIO_API_KEY_SECRET: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_WHATSAPP_NUMBER: str = ""
    TWILIO_VALIDATE_SIGNATURE: bool = True
    PUBLIC_BASE_URL: str = ""
    AI_PROVIDER: str = Field("builtin", pattern="^(builtin|ollama|rules)$")
    WHATSAPP_ACCESS_TOKEN: str = ""
    WHATSAPP_PHONE_NUMBER_ID: str = Field("", pattern=r"^\d*$")
    WHATSAPP_BUSINESS_ACCOUNT_ID: str = Field("", pattern=r"^\d*$")
    WHATSAPP_VERIFY_TOKEN: str = ""
    META_APP_SECRET: str = ""
    GRAPH_API_VERSION: str = Field("v27.0", pattern=r"^v\d+\.\d+$")
    ADMIN_PASSWORD_HASH: str = ""
    DATABASE_URL: str = Field("sqlite:///var/mk.db", pattern=r"^sqlite:///.+")
    APP_TIMEZONE: str = Field("Asia/Aqtobe", pattern=r"^Asia/Aqtobe$")
    SECURE_COOKIES: bool = False
    STOCK_TOKEN: str = ""
    PAYMENT_HOSTS: str = ""
    TRACKING_HOSTS: str = ""
    TWILIO_CHOICES_RU: str = ""
    TWILIO_CHOICES_KK: str = ""

    @property
    def whatsapp(self):
        if self.WHATSAPP_PROVIDER == "vonage":
            return all(
                (
                    self.VONAGE_API_KEY,
                    self.VONAGE_API_SECRET,
                    self.VONAGE_WHATSAPP_NUMBER,
                    self.VONAGE_TESTERS,
                )
            )
        return all(
            [
                self.WHATSAPP_ACCESS_TOKEN,
                self.WHATSAPP_PHONE_NUMBER_ID,
                self.WHATSAPP_BUSINESS_ACCOUNT_ID,
                self.WHATSAPP_VERIFY_TOKEN,
                self.META_APP_SECRET,
            ]
        )

    @property
    def db(self):
        return ROOT / self.DATABASE_URL.removeprefix("sqlite:///")


cfg = Config(**{k: os.environ[k] for k in Config.model_fields if os.environ.get(k)})
TZ = ZoneInfo(cfg.APP_TIMEZONE)
