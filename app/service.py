import json
import re
import secrets
import threading
import time
from collections import Counter
from datetime import datetime
from urllib.parse import urlsplit

from . import ai
from .config import cfg
from .db import db, dump
from .dialog import Reply, handle, pricing, reset, rows_text
from .language import restricted
from .menu import DEL, MENU, norm
from .recommend import mild_ok
from .rules import State, money, now, totals, valid_review
from .security import attack, card_data, digest

LOCKS = [threading.RLock() for _ in range(97)]


def lock(sid):
    return LOCKS[int(digest(sid)[:6], 16) % len(LOCKS)]


def session(channel, peer):
    return channel + ":" + digest(peer)


def load(c, sid):
    row = c.execute("SELECT state FROM sessions WHERE sid=?", (sid,)).fetchone()
    s = State.model_validate_json(row[0]) if row else State()
    if not all(k in MENU for k in (*s.cart, *s.choices, *s.offer)) or (
        s.extra and s.extra not in MENU
    ):
        s.cart = {k: n for k, n in s.cart.items() if k in MENU}
        s.offer = {}
        s.choices = []
        s.review = None
        s.extra = ""
        s.waiting = ""
        s.voice = ""
        s.menu_changed = True
    return s


def save(c, sid, channel, peer, s, touched):
    c.execute(
        "INSERT OR REPLACE INTO sessions VALUES(?,?,?,?,?)",
        (sid, channel, peer, s.model_dump_json(), touched),
    )


def append(c, sid, role, content, dt):
    c.execute(
        "INSERT INTO messages(sid,role,content,created) VALUES(?,?,?,?)",
        (sid, role, dump(content), dt.isoformat()),
    )


def record(c, kind, detail, dt):
    if kind in ("search", "missing") and re.search(
        r"@|https?|\d{4}|\b(?:улиц\w*|ул|проспект|дом|подъезд|кв|квартир\w*|адрес\w*|телефон\w*|мекенжай\w*|коше\w*|патер\w*|зовут|атым)\b",
        detail + " " + norm(detail),
        re.I,
    ):
        detail = "другой запрос"
    c.execute(
        "INSERT INTO events(kind,detail,created) VALUES(?,?,?)",
        (kind, detail, dt.isoformat()),
    )


def deliver(c, sid, text, dt, choices=None, **extra):
    append(c, sid, "bot", dict(text=text, **extra), dt)
    row = c.execute(
        "SELECT channel,peer,touched FROM sessions WHERE sid=?", (sid,)
    ).fetchone()
    if row["channel"] == "web":
        return
    if time.time() - row["touched"] >= 86400:
        raise ValueError("outside_window")
    limit = 1450 if row["channel"] == "twilio" else 3900
    encoded = (
        dump(choices)
        if choices and row["channel"] == "twilio" and len(text) <= 850
        else None
    )
    while text:
        pos = len(text) if len(text) <= limit else text.rfind("\n", 0, limit)
        if pos <= 0:
            pos = limit
        c.execute(
            "INSERT INTO outbox(channel,peer,body,created,buttons) VALUES(?,?,?,?,?)",
            (row["channel"], row["peer"], text[:pos], time.time(), encoded),
        )
        text = text[pos:].lstrip()


STATUSES = {
    "new": ("Новый", "Жаңа"),
    "confirmed": ("Подтверждён", "Расталды"),
    "cooking": ("Готовится", "Дайындалуда"),
    "done": ("Завершён", "Орындалды"),
    "cancelled": ("Отменён", "Тоқтатылды"),
}


def action(c, sid, s, out, dt, channel):
    if out.action == "fee_ack":
        return consent(c, sid, s, dt)
    tr = s.tr
    if out.action == "repeat":
        if s.cart or s.restriction:
            return Reply(
                tr(
                    "Сначала завершите текущий выбор.",
                    "Алдымен қазіргі таңдауды аяқтаңыз.",
                )
            )
        prior = c.execute(
            "SELECT data FROM tickets WHERE sid=? AND kind='submit' AND status!='cancelled' ORDER BY rowid DESC LIMIT 1",
            (sid,),
        ).fetchone()
        if not prior:
            return Reply(
                tr(
                    "Здесь ещё нет заказов для повтора.",
                    "Бұл чатта қайталайтын тапсырыс жоқ.",
                )
            )
        previous = json.loads(prior[0])["items"]
        with MENU.using(c):
            if any(
                i["id"] not in MENU
                or not mild_ok(MENU[i["id"]], s)
                or MENU[i["id"]].restaurant != i["restaurant"]
                for i in previous
            ):
                return Reply(
                    tr(
                        "Часть позиций сейчас недоступна. Подберите новый набор.",
                        "Кейбір тағамдар қолжетімсіз. Жаңа жинақ таңдаңыз.",
                    )
                )
            cart = {i["id"]: i["qty"] for i in previous}
            cost = totals(s, cart)
            if s.budget and cost["minimum"] > s.budget:
                return Reply(
                    tr(
                        "Предыдущий набор превышает лимит. ",
                        "Алдыңғы жинақ шектен асады. ",
                    )
                    + pricing(s, cost)
                )
            cards = [MENU[k].card(n) for k, n in cart.items()]
            s.choices = []
            s.query = s.extra = s.waiting = ""
            s.requested = []
            s.offer = cart
            s.review = None
            return Reply(
                tr(
                    "Предыдущий заказ по текущим ценам",
                    "Алдыңғы тапсырыс қазіргі бағамен",
                )
                + " · "
                + cards[0]["restaurant"]
                + "\n"
                + rows_text(cards, lang=s.lang)
                + "\n"
                + pricing(s, cost)
                + tr(
                    "\nДля повтора напишите «Добавь набор».",
                    "\nҚайталау үшін «Жинақты қос» деп жазыңыз.",
                ),
                cards,
                [[tr("Добавить набор", "Жинақты қосу"), "/bundle"]],
            )
    if out.action in ("submit", "help"):
        if (
            out.action == "submit"
            and s.review
            and not MENU.matches(c, s.review["items"])
        ):
            s.review = None
            return Reply(
                tr(
                    "Меню изменилось. Проверьте корзину.",
                    "Мәзір өзгерді. Себетті тексеріңіз.",
                )
            )
        if out.action == "submit" and not valid_review(s, dt):
            return Reply(tr("Повторите оформление.", "Қайта рәсімдеңіз."))
        code = "MK-" + secrets.token_hex(5).upper()
        data = (
            s.review
            if out.action == "submit"
            else {"question": out.subject, "diet": bool(s.restriction)}
        )
        if out.action == "help" and s.restriction and s.last:
            active = c.execute(
                "SELECT code FROM tickets WHERE sid=? AND code=? AND kind='submit' AND status IN ('new','confirmed','cooking')",
                (sid, s.last),
            ).fetchone()
            if active:
                data["order"] = s.last
                data["question"] = s.last + " · " + data["question"]
                out.text += tr(
                    " Если заказ уже передан, дождитесь ответа кухни.",
                    " Тапсырыс жіберілсе, асүй жауабын күтіңіз.",
                )
        c.execute(
            "INSERT INTO tickets VALUES(?,?,?,?,?,'new',0,?,?)",
            (
                code,
                sid,
                channel,
                out.action,
                dump(data),
                dt.isoformat(),
                dt.isoformat(),
            ),
        )
        if out.action == "submit":
            reset(s)
            s.last = code
            out.text = (
                tr("Заявка ", "Өтінім ")
                + code
                + tr(
                    " передана оператору. Ресторан ещё не подтвердил заказ и итоговую цену. Отследить — «Статус».",
                    " операторға жіберілді. Мейрамхана тапсырыс пен бағаны әлі растаған жоқ. Тексеру үшін «Статус» деп жазыңыз.",
                )
            )
        else:
            out.text += " · " + code
    if out.action in ("cancel", "status"):
        row = c.execute(
            "SELECT * FROM tickets WHERE code=? AND sid=?", (out.subject, sid)
        ).fetchone()
        if not row:
            return Reply(
                tr(
                    "Нет отправленного заказа в этом диалоге.",
                    "Бұл чатта жіберілген тапсырыс жоқ.",
                )
            )
        status = row["status"]
        if out.action == "cancel" and status == "new":
            status = "cancelled"
            c.execute(
                "UPDATE tickets SET status=?,updated=? WHERE code=?",
                (status, dt.isoformat(), out.subject),
            )
        out.text = out.subject + " · " + tr(*STATUSES[status])
        if out.action == "status":
            detail = json.loads(row["data"])
            out.text += (
                "\n"
                + detail["restaurant"]
                + " · "
                + datetime.fromisoformat(detail["time"]).strftime("%d.%m %H:%M")
                + "\n"
                + rows_text(detail["items"], lang=s.lang)
            )
            out.text += "\n" + (
                tr("Итого ", "Барлығы ") + money(detail["total"])
                if detail["total"] is not None
                else tr("С доставкой от ", "Жеткізумен кемінде ")
                + money(detail["minimum"])
            )
            if detail.get("fee_ack") is False:
                out.text += tr(
                    "\nЖду согласия с тарифом доставки.", "\nЖеткізу құнын растаңыз."
                )
            if status == "done":
                out.buttons = [
                    [tr("Повторить заказ", "Тапсырысты қайталау"), "/repeat"]
                ]
        if out.action == "cancel" and status not in ("cancelled", "done"):
            out.text += tr(
                ". Для отмены после подтверждения напишите «Оператор».",
                ". Бас тарту үшін «Оператор» деп жазыңыз.",
            )
    return out


@MENU.scope
def process(
    channel,
    msg,
    voice=False,
    error="",
    display="",
    clock=None,
    received=None,
    voice_language="auto",
):
    sid = session(channel, msg.peer)
    with lock(sid):
        with db() as c:
            if c.execute("SELECT 1 FROM seen WHERE key=?", (msg.key,)).fetchone():
                return
            s = load(c, sid)
        dt = clock or now()
        text = msg.text
        private = card_data(text) or attack(text)
        if voice:
            # A retry always supersedes the earlier, unconfirmed recording.
            s.voice = ""
            if voice_language in ("ru", "kk"):
                s.lang = voice_language
        if (
            s.menu_changed
            and not error
            and not voice
            and not private
            and not msg.unsupported
            and not restricted(norm(text))
        ):
            s.menu_changed = False
            out = Reply(
                s.tr(
                    "Меню изменилось. Недоступные позиции убраны. Проверьте корзину и повторите запрос.",
                    "Мәзір өзгерді. Қолжетімсіз тағамдар алынды. Себетті тексеріп, сұранысты қайталаңыз.",
                ),
                buttons=[[s.tr("Корзина", "Себет"), "/cart"]],
            )
        elif error == "audio":
            out = Reply(
                s.tr(
                    "Не удалось разобрать речь. Повторите ближе к микрофону или напишите текст.",
                    "Сөзіңізді анық ести алмадым. Микрофонға жақынырақ сөйлеп, қайталаңыз немесе мәтін жазыңыз.",
                ),
                events=[("blocked", "audio")],
            )
        elif error or msg.unsupported or len(text) > 900 or not text.strip():
            out = Reply(
                s.tr(
                    "Не удалось прочитать сообщение. Отправьте текст до 900 символов. Голос требует подключённого распознавания.",
                    "Хабарлама оқылмады. 900 таңбаға дейін мәтін жіберіңіз. Дауыс тану қызметі қажет.",
                ),
                events=[("blocked", error or "format")],
            )
        else:
            out = handle(s, text, dt, voice)
        dt = clock or now()
        # Запись seen, новая заявка, состояние и исходящий ответ фиксируются атомарно.
        with db(True) as c:
            if not c.execute(
                "INSERT OR IGNORE INTO seen VALUES(?,?)", (msg.key, time.time())
            ).rowcount:
                return
            out = action(c, sid, s, out, dt, channel)
            save(c, sid, channel, msg.peer, s, received or time.time())
            if text == "/new":
                c.execute("DELETE FROM messages WHERE sid=?", (sid,))
            elif not private and not error:
                append(
                    c,
                    sid,
                    "me",
                    {
                        "text": ("🎙 " if voice else "")
                        + (display if display and not card_data(display) else text)[
                            :900
                        ]
                    },
                    dt,
                )
            for kind, detail in out.events:
                record(c, kind, detail, dt)
            if (
                out.events
                and any(k == "search" for k, v in out.events)
                and not out.ai_used
                and channel != "web"
            ):
                out.text += s.tr(
                    "\nЛокальный поиск · без ИИ", "\nЖергілікті іздеу · ЖИ жоқ"
                )
            if (
                channel == "web"
                and ai.enabled()
                and not out.ai_used
                and any(k == "search" for k, v in out.events)
            ):
                out.text += s.tr(
                    "\nОтвет из локального поиска.", "\nЖергілікті іздеу нәтижесі."
                )
            deliver(
                c,
                sid,
                out.text,
                dt,
                choices={"lang": s.lang, "ids": s.choices}
                if channel == "twilio"
                and len(s.choices) == 3
                and s.choices == [i["id"] for i in out.cards]
                and s.choice_qty == 1
                and (cfg.TWILIO_CHOICES_RU if s.lang == "ru" else cfg.TWILIO_CHOICES_KK)
                else None,
                cards=out.cards,
                buttons=out.buttons,
                ai=out.ai_used,
            )
            c.execute("DELETE FROM inbox WHERE key=?", (msg.key,))
            return out


@MENU.scope
def view(peer):
    sid = session("web", peer)
    with db() as c:
        s = load(c, sid)
        history = [
            dict(
                id=r["id"],
                role=r["role"],
                time=r["created"],
                **json.loads(r["content"]),
            )
            for r in c.execute(
                "SELECT * FROM messages WHERE sid=? ORDER BY id DESC LIMIT 80", (sid,)
            )
        ]
    return dict(
        lang=s.lang,
        history=history[::-1],
        cart=[MENU[k].card(n) for k, n in s.cart.items()],
        cost=totals(s),
        mode=s.mode,
        zone=s.zone,
        budget=s.budget,
        waiting=s.waiting,
        ai=ai.enabled(),
        voice=ai.voice_ready(),
        voice_model=ai.VOICE_FOLDER.name,
        favorites=s.favorites,
        can_undo=s.previous_cart is not None and not s.restriction,
    )


def channel_overview(c):
    ch = cfg.WHATSAPP_PROVIDER
    if ch == "off":
        return None
    inbound = c.execute(
        "SELECT max(received) FROM inbox WHERE channel=?", (ch,)
    ).fetchone()[0]
    last = c.execute(
        "SELECT max(touched) FROM sessions WHERE channel=?", (ch,)
    ).fetchone()[0]
    pending = c.execute("SELECT count(*) FROM inbox WHERE channel=?", (ch,)).fetchone()[
        0
    ]
    queue = c.execute(
        "SELECT count(*) FROM outbox WHERE channel=? AND status IN ('queued','sending')",
        (ch,),
    ).fetchone()[0]
    latest = c.execute(
        "SELECT status,error FROM outbox WHERE channel=? ORDER BY id DESC LIMIT 1",
        (ch,),
    ).fetchone()
    delivered = c.execute(
        "SELECT max(created) FROM delivery WHERE channel=? AND status IN ('read','delivered')",
        (ch,),
    ).fetchone()[0]
    return dict(
        channel=ch,
        inbound=max(inbound or 0, last or 0),
        pending=pending,
        queue=queue,
        delivery=delivered,
        status=latest[0] if latest else None,
        error=latest[1] if latest else None,
    )


def kitchen_checks(c):
    return {
        r[0]
        for r in c.execute(
            "SELECT json_extract(data,'$.order') FROM tickets WHERE kind='help' AND status='new' AND json_extract(data,'$.order') IS NOT NULL"
        )
    }


def dashboard():
    with db() as c:
        channel = channel_overview(c)
        holds = kitchen_checks(c)
        rows = [
            dict(i)
            for i in c.execute(
                "SELECT code,channel,kind,data,status,paid,created,updated FROM tickets ORDER BY created DESC"
            )
        ]
        events = Counter()
        queries = Counter()
        missing = Counter()
        blocked = Counter()
        for e in c.execute(
            "SELECT kind,detail,count(*) n FROM events GROUP BY kind,detail"
        ):
            events[e[0]] += e[2]
            group = {"search": queries, "missing": missing, "blocked": blocked}.get(
                e[0]
            )
            if group is not None:
                group[e[1]] = e[2]
        errors = [
            dict(r)
            for r in c.execute(
                "SELECT channel,status,error,count(*) n FROM outbox WHERE status IN ('failed','uncertain','undelivered') GROUP BY channel,status,error"
            )
        ]
    restaurants = Counter()
    dishes = Counter()
    hours = Counter()
    amount = []
    for r in rows:
        item = r["data"] = json.loads(r["data"])
        r["hold"] = r["code"] in holds
        if r["kind"] != "submit" or r["status"] == "cancelled":
            continue
        amount.append(item["subtotal"])
        restaurants[item["restaurant"]] += 1
        hours[r["created"][11:13] + ":00"] += 1
        for i in item["items"]:
            dishes[i["name"] + " · " + i["id"]] += i["qty"]
    groups = [restaurants, dishes, queries, missing, hours, blocked]
    return dict(
        tickets=rows[:300],
        channel=channel,
        errors=errors,
        count=len(amount),
        avg=round(sum(amount) / len(amount)) if amount else 0,
        offers=events["offered"],
        accepted=events["accepted"],
        stats=[g.most_common(8) for g in groups],
        payment_links=bool(cfg.PAYMENT_HOSTS),
        tracking_links=bool(cfg.TRACKING_HOSTS),
    )


def update(code, cmd):
    with db() as c:
        row = c.execute("SELECT sid FROM tickets WHERE code=?", (code,)).fetchone()
    if not row:
        raise ValueError("unknown")
    sid = row[0]
    with lock(sid), db(True) as c:
        dt = now()
        r = c.execute("SELECT * FROM tickets WHERE code=?", (code,)).fetchone()
        s = load(c, sid)
        tr = s.tr
        data = json.loads(r["data"])
        status = r["status"]
        paid = r["paid"]
        if r["updated"] != cmd.version:
            raise ValueError("refresh")
        if cmd.action in (
            "confirmed",
            "cooking",
            "payment",
            "done",
        ) and code in kitchen_checks(c):
            raise ValueError("kitchen")
        link = ""
        if cmd.action in ("tracking", "payment"):
            pay = cmd.action == "payment"
            if (
                r["kind"] != "submit"
                or status not in ("confirmed", "cooking")
                or (not pay and data["mode"] != "delivery")
                or (pay and paid)
            ):
                raise ValueError("status")
            url = cmd.message.strip()
            hosts = cfg.PAYMENT_HOSTS if pay else cfg.TRACKING_HOSTS
            parsed = urlsplit(url)
            if (
                not re.fullmatch(r"https://[a-zA-Z0-9.-]+/[^\s\\<>]+", url)
                or parsed.hostname not in {h.strip().lower() for h in hosts.split(",")}
                or card_data(url)
            ):
                raise ValueError("link")
            link = url
            text = (
                (
                    tr("Ссылка для оплаты · ", "Төлем сілтемесі · ")
                    + money(data["total"])
                    if pay
                    else tr("Отследить курьера", "Курьерді бақылау")
                )
                + "\n"
                + url
            )
        elif cmd.action == "message":
            if not cmd.message.strip() or card_data(cmd.message):
                raise ValueError("message")
            text = tr("Оператор · ", "Оператор · ") + cmd.message
        elif cmd.action == "paid":
            if r["kind"] != "submit" or status not in ("confirmed", "cooking", "done"):
                raise ValueError("status")
            paid = 1
            text = tr("Оператор отметил оплату.", "Оператор төлемді белгіледі.")
        elif cmd.action == "fee":
            if (
                r["kind"] != "submit"
                or status != "new"
                or data["mode"] != "delivery"
                or data["fee"] == 0
                or cmd.fee is None
                or cmd.fee < DEL["courier_from_kzt"]
            ):
                raise ValueError("fee")
            data["fee"] = cmd.fee
            data["total"] = data["subtotal"] + cmd.fee
            if data["budget"] and data["total"] > data["budget"]:
                raise ValueError("budget")
            data["fee_ack"] = False
            text = (
                tr("Доставка ", "Жеткізу ")
                + money(cmd.fee)
                + tr(". Итого ", ". Барлығы ")
                + money(data["total"])
                + tr(
                    ". Если согласны, напишите «Согласен с доставкой».",
                    ". Келіссеңіз «Жеткізуге келісемін» деп жазыңыз.",
                )
            )
        else:
            moves = {
                "new": {"confirmed", "cancelled"},
                "confirmed": {"cooking", "cancelled"},
                "cooking": {"done", "cancelled"},
            }
            if r["kind"] == "help":
                moves = {"new": {"done"}}
            if cmd.action not in moves.get(status, set()):
                raise ValueError("status")
            if cmd.action == "confirmed":
                if not MENU.matches(c, data["items"]):
                    raise ValueError("inventory")
                if data["fee"] is None or data.get("fee_ack") is False:
                    raise ValueError("fee")
                if datetime.fromisoformat(data["time"]) < dt:
                    raise ValueError("expired")
            status = cmd.action
            text = tr(*STATUSES[status])
        c.execute(
            "UPDATE tickets SET data=?,status=?,paid=?,updated=? WHERE code=?",
            (dump(data), status, paid, dt.isoformat(), code),
        )
        deliver(c, sid, code + " · " + text, dt, link=link)


def consent(c, sid, s, dt):
    r = c.execute(
        "SELECT * FROM tickets WHERE code=? AND sid=? AND status='new'", (s.last, sid)
    ).fetchone()
    if r:
        data = json.loads(r["data"])
        if data.get("fee_ack") is False:
            data["fee_ack"] = True
            c.execute(
                "UPDATE tickets SET data=?,updated=? WHERE code=?",
                (dump(data), dt.isoformat(), s.last),
            )
            return Reply(
                s.tr(
                    "Согласие передано оператору. Итого ",
                    "Келісім операторға жіберілді. Барлығы ",
                )
                + money(data["total"])
            )
    return Reply(s.tr("Нет тарифа для подтверждения.", "Расталатын тариф жоқ."))
