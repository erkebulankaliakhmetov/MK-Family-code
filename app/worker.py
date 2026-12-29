"""One durable consumer per SQLite file. Network I/O never holds a write transaction."""

import json
import logging
import threading
import time
from dataclasses import asdict

from . import ai, service
from .config import cfg
from .db import db, dump
from .providers.base import Inbound, TransportError
from .providers.meta_provider import Meta
from .providers.twilio_provider import Twilio
from .providers.vonage_provider import Vonage
from .security import Limit, card_data

providers = {"meta": Meta(), "twilio": Twilio(), "vonage": Vonage()}
limit = Limit()


def enqueue(channel, items, received=None):
    t = time.time() if received is None else received
    with db(True) as c:
        for item in items:
            if isinstance(item, tuple):
                pid, status, error = item
                if status not in (
                    "queued",
                    "sent",
                    "delivered",
                    "read",
                    "failed",
                    "undelivered",
                    "sending",
                    "accepted",
                ):
                    continue
                error = error[:12] if error.isdigit() else ""
                c.execute(
                    "INSERT OR IGNORE INTO delivery VALUES(?,?,?,?,?)",
                    (channel, pid, status, error, t),
                )
                sync(c, channel, pid)
                continue
            if c.execute(
                "SELECT 1 FROM seen WHERE key=? UNION SELECT 1 FROM inbox WHERE key=?",
                (item.key, item.key),
            ).fetchone():
                continue
            if not limit.allow(channel + item.peer, 40):
                continue
            if card_data(item.text):
                item.text = "CVV"
            c.execute(
                "INSERT OR IGNORE INTO inbox(key,channel,peer,payload,received) VALUES(?,?,?,?,?)",
                (item.key, channel, item.peer, dump(asdict(item)), t),
            )


def sync(c, channel, pid):
    rows = c.execute(
        "SELECT status,error FROM delivery WHERE channel=? AND provider_id=?",
        (channel, pid),
    ).fetchall()
    if rows:
        ranking = [
            "accepted",
            "queued",
            "sending",
            "sent",
            "failed",
            "undelivered",
            "delivered",
            "read",
        ]
        st, err = max(rows, key=lambda r: ranking.index(r[0]))
        if st not in ("accepted", "queued", "sending"):
            c.execute(
                "UPDATE outbox SET status=?,error=? WHERE channel=? AND provider_id=?",
                (st, err, channel, pid),
            )


def receive(audio=None):
    # Не обгоняем отложенное сообщение того же человека. У других гостей своя очередь.
    with db() as c:
        row = c.execute(
            """SELECT * FROM inbox m WHERE due<=? AND channel=?
        AND (? IS NULL OR (coalesce(json_extract(m.payload,'$.audio'),'')!='')=?)
        AND NOT EXISTS
        (SELECT 1 FROM inbox b WHERE b.channel=m.channel AND b.peer=m.peer AND b.id<m.id) ORDER BY id LIMIT 1""",
            (time.time(), cfg.WHATSAPP_PROVIDER, audio, audio),
        ).fetchone()
    if not row:
        return False
    channel = row["channel"]
    msg = Inbound(**json.loads(row["payload"]))
    error = ""
    lang = "auto"
    try:
        if msg.audio:
            if ai.voice_ready():
                data, mime = providers[channel].media(msg.audio, msg.mime)
                with db() as c:
                    lang = service.load(
                        c, service.session(channel, msg.peer)
                    ).voice_mode
                msg.text = (
                    ai.transcribe(data, mime)
                    if lang == "auto"
                    else ai.transcribe(data, mime, lang)
                ) or ""
            else:
                msg.text = ""
            if not msg.text:
                error = "audio"
        service.process(
            channel,
            msg,
            voice=bool(msg.audio),
            error=error,
            received=row["received"],
            voice_language=lang,
        )
    except Exception as e:
        with db(True) as c:
            if row["tries"] < 2 and time.time() - row["received"] < 86300:
                c.execute(
                    "UPDATE inbox SET tries=tries+1,due=? WHERE id=?",
                    (time.time() + 2 ** (row["tries"] + 1), row["id"]),
                )
            else:
                c.execute("DELETE FROM inbox WHERE id=?", (row["id"],))
                c.execute(
                    "INSERT OR IGNORE INTO seen VALUES(?,?)", (msg.key, time.time())
                )
                service.record(c, "blocked", "processing", service.now())
                if time.time() - row["received"] < 86300:
                    c.execute(
                        "INSERT INTO outbox(channel,peer,body,created) VALUES(?,?,?,?)",
                        (
                            channel,
                            msg.peer,
                            "Не удалось обработать сообщение. Отправьте текст. / Мәтін жіберіңіз.",
                            time.time(),
                        ),
                    )
        logging.warning("Inbound failure %s", type(e).__name__)
    return True


def send_one():
    t = time.time()
    ch = cfg.WHATSAPP_PROVIDER
    with db(True) as c:
        row = c.execute(
            """SELECT * FROM outbox m WHERE channel=? AND status='queued' AND due<=?
        AND NOT EXISTS (SELECT 1 FROM throttle WHERE channel=m.channel AND next_at>?)
        AND NOT EXISTS (SELECT 1 FROM outbox b WHERE m.channel=b.channel AND b.peer=m.peer AND b.id<m.id AND b.status IN ('queued','sending')) ORDER BY id LIMIT 1""",
            (ch, t, t),
        ).fetchone()
        if not row:
            return False
        rid = row["id"]
        incoming = c.execute(
            "SELECT touched FROM sessions WHERE sid=?",
            (service.session(ch, row["peer"]),),
        ).fetchone()
        if t - (incoming[0] if incoming else row["created"]) >= 86400:
            c.execute(
                "UPDATE outbox SET status='failed',error='window' WHERE id=?", (rid,)
            )
            return True
        c.execute("UPDATE outbox SET status='sending',tries=tries+1 WHERE id=?", (rid,))
        delay = {"twilio": 3.1, "vonage": 1.1}.get(ch)
        if delay:
            c.execute("INSERT OR REPLACE INTO throttle VALUES(?,?)", (ch, t + delay))
    try:
        if ch == "twilio" and row["buttons"]:
            pid = providers[ch].send(
                row["peer"], row["body"], json.loads(row["buttons"])
            )
        else:
            pid = providers[ch].send(row["peer"], row["body"])
        if not pid:
            raise TransportError("no_id", uncertain=True)
        with db(True) as c:
            c.execute(
                "UPDATE outbox SET status='submitted',provider_id=?,body='',buttons=NULL,error=NULL WHERE id=?",
                (pid, rid),
            )
            sync(c, ch, pid)
    except Exception as e:
        if not isinstance(e, TransportError):
            e = TransportError("unknown", uncertain=True)
        # После тайм-аута чтения провайдер уже мог принять текст. Нужна сверка статуса.
        status = (
            "queued"
            if e.temporary and row["tries"] < 3
            else "uncertain"
            if e.uncertain
            else "failed"
        )
        with db(True) as c:
            c.execute(
                "UPDATE outbox SET status=?,error=?,due=? WHERE id=?",
                (status, e.code, t + 4 * 2 ** row["tries"], rid),
            )
    return True


def loop(stop, job):
    while not stop.is_set():
        try:
            if job():
                continue
        except Exception as e:
            logging.error("Worker failure %s", type(e).__name__)
        stop.wait(0.4)


def start(stop):
    return [
        threading.Thread(target=loop, args=(stop, fn), daemon=True)
        # A long voice message must not block text from other users.
        # The SQL predicate still serializes messages from the same user.
        for fn in (lambda: receive(False), lambda: receive(True), send_one)
    ]
