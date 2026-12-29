"""Legacy Twilio invitation helpers for existing exports."""

import re
from urllib.parse import quote


def invite(number, join):
    number = number.strip().removeprefix("whatsapp:")
    phrase = " ".join(join.strip().split())
    if not number or not phrase:
        return "", ""
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", number) or not re.fullmatch(
        r"join [a-zA-Z0-9_-]{2,45}", phrase
    ):
        raise ValueError("Проверьте номер с + и фразу join из Twilio Sandbox")
    return "https://wa.me/" + number[1:] + "?text=" + quote(phrase, safe=""), phrase


def update(root, url, phrase):
    blurb = (
        f"**[Живое демо в WhatsApp]({url})** · отправьте `{phrase}`, дождитесь подтверждения Twilio и напишите «Сәлем». Через три дня повторите вход. Ссылка рассчитана на разрешённые тестовые номера."
        if url
        else "**WhatsApp ещё не подключён.** Заполните номер и фразу входа из Sandbox в .env, затем запустите jury.bat. Локальный адрес не подходит для жюри."
    )
    for path in [root / "README.md", root / "README/README.md"]:
        original = path.read_text("utf-8")
        body, n = re.subn(
            r"<!-- LIVE:BEGIN -->.*?<!-- LIVE:END -->",
            "<!-- LIVE:BEGIN -->\n" + blurb + "\n<!-- LIVE:END -->",
            original,
            flags=re.DOTALL,
        )
        if n != 1:
            raise ValueError("Не найден блок LIVE в " + str(path))
        path.write_text(body, "utf-8")
    (root / "README/01_НАЧАТЬ_ЗДЕСЬ.txt").write_text(
        (root / "README/README.md").read_text("utf8"), "utf-8-sig"
    )
    dest = root / "LIVE_DEMO.txt"
    if url:
        dest.write_text(
            url
            + "\n"
            + phrase
            + "\nОткройте ссылку, отправьте фразу и после подтверждения напишите свой вопрос. Вход действует три дня.\n",
            "utf-8",
        )
    elif dest.exists():
        dest.write_text("Ссылка не настроена. Не сдавайте этот файл.\n", "utf-8")
