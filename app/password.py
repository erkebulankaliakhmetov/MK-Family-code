from getpass import getpass

from dotenv import set_key

from .config import ROOT
from .security import password_hash

if __name__ == "__main__":
    p = getpass("Новый пароль оператора (минимум 12 знаков) / New password: ")
    if len(p) < 12 or p != getpass("Повторите / Repeat: "):
        raise SystemExit("Пароли не совпали или слишком короткие")
    set_key(
        str(ROOT / ".env"), "ADMIN_PASSWORD_HASH", password_hash(p), quote_mode="never"
    )
    print("Хеш записан в .env. Перезапустите сервер.")
