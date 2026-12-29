"""Проверка поставки и воспроизводимая упаковка. Значения секретов не выводятся."""

import os
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = {"app", "tools", "archive", "tests", "data", "docs"}
TOP = {
    ".env.example", ".gitignore", "README.md", "install_all.bat",
    "setup.bat", "setup_voice.bat", "start.bat", "start_vonage.bat",
    "requirements.txt", "requirements-jury.txt", "requirements-train.txt",
    "requirements-voice.txt",
}
TYPES = {
    ".py",
    ".md",
    ".txt",
    ".svg",
    ".css",
    ".html",
    ".js",
    ".ttf",
    ".json",
    ".csv",
    ".xlsx",
    ".pdf",
    ".png",
}
KEYS = {
    "OPENAI_API_KEY",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "STOCK_TOKEN",
    "TWILIO_API_KEY_SID",
    "TWILIO_API_KEY_SECRET",
    "META_APP_SECRET",
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_VERIFY_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "WHATSAPP_BUSINESS_ACCOUNT_ID",
    "ADMIN_PASSWORD",
    "VONAGE_API_KEY",
    "VONAGE_API_SECRET",
    "VONAGE_SIGNATURE_SECRET",
    "VONAGE_TESTERS",
    "ADMIN_PASSWORD_HASH",
}
RULES = [
    rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{22,}",
    rb"\b(?:AC|SK)[0-9a-fA-F]{32}\b",
    rb"\bEAA[a-zA-Z0-9]{38,}\b",
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    rb"\b(?:ghp_|github_pat_|xoxb-|AKIA)[0-9A-Za-z_-]{16,}",
    rb"(?im)^\s*(?:OPENAI_API_KEY|TWILIO_AUTH_TOKEN|TWILIO_API_KEY_SECRET|META_APP_SECRET|WHATSAPP_ACCESS_TOKEN|WHATSAPP_VERIFY_TOKEN|ADMIN_PASSWORD(?:_HASH)?)[ \t]*=[ \t]*['\"]?[a-zA-Z0-9_.$-]{12,}",
    rb"(?i)Bearer [A-Za-z0-9_.-]{26,}",
    rb"scrypt[:$][0-9a-f]{32}[:$][a-f0-9]{128}",
]


def secrets(root):
    values = dotenv_values(root / ".env", interpolate=False)
    return [v.encode() for k, v in values.items() if k in KEYS and v and len(v) >= 8]


def check(path, data, local):
    if any(re.search(p, data) for p in RULES) or any(val in data for val in local):
        raise ValueError(
            f"Возможный секрет в {path}. Удалите его и при необходимости замените у провайдера."
        )


def collect(root):
    files = []
    local = secrets(root)
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(
            part
            in {
                ".venv",
                "venv",
                ".git",
                "var",
                "offline",
                "__pycache__",
                ".pytest_cache",
                ".ruff_cache",
                "node_modules",
            }
            for part in rel.parts
        ):
            continue
        if p.is_symlink():
            raise ValueError(f"Символическая ссылка {rel}")
        if not p.is_file() or rel.as_posix() == ".env":
            continue
        if p.name.startswith(".env") and rel.as_posix() != ".env.example":
            raise ValueError(f"Локальная конфигурация {rel}")
        check(rel, p.read_bytes(), local)
        if rel.as_posix() in TOP or rel.parts[0] in FOLDERS and p.suffix in TYPES:
            files.append(rel)
    if any(
        dotenv_values(root / ".env.example", interpolate=False).get(k) for k in KEYS
    ):
        raise ValueError("Проверьте .env.example")
    for item in (TOP - {"LIVE_DEMO.txt"}) | {
        "app/main.py",
        "app/food_net.json",
        "data/MK_Family_menu_database.json",
        "data/MK_Family_menu_database.csv",
        "data/MK_Family_menu_database.xlsx",
        "docs/MK-Family.pdf",
    }:
        if Path(item) not in files:
            raise ValueError("Нет обязательного файла " + item)
    return files


def build(root=ROOT):
    files = collect(root)
    out = root.parent / "MK_FAMILY_AI_FREE.zip"
    temp = out.with_suffix(".zip.part")
    with ZipFile(temp, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            archive.write(root / path, "MK_FAMILY_AI_FREE/" + path.as_posix())
    with ZipFile(temp) as archive:
        assert not archive.testzip()
        local = secrets(root)
        for name in archive.namelist():
            p = Path(name)
            assert (
                ".env" not in p.parts
                and "var" not in p.parts
                and "cache" not in p.parts
            )
            content = archive.read(name)
            assert content == (root / Path(*p.parts[1:])).read_bytes()
            check(name, content, local)
    os.replace(temp, out)
    print(
        f"ZIP: {out.name}, файлов: {len(files)}. Проверка целостности и секретов пройдена."
    )


if __name__ == "__main__":
    build()
