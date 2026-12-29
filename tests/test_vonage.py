import base64
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from app import ai, db, service, worker
from app import speech as s
from app.config import cfg
from app.providers import vonage_provider as p
from app.providers.base import TransportError
from tools import vonage_start as v

TOKEN = "s" * 43
PATH = "/vonage/" + TOKEN + "/"
SENDER = "15550000000"
PEER = "15550000001"
PEER2 = "15550000002"
SECRET = "y" * 45


@pytest.fixture(autouse=True)
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(v, "SETTINGS", tmp_path / "settings.json")
    cfg.DATABASE_URL = "sqlite:///" + str(tmp_path / "test.db")
    db.init()
    v.configure(
        dict(api_key="abcd1234", sender=SENDER, testers=PEER + "," + PEER2), "secret"
    )
    worker.limit = v.Limit()
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda *a: pytest.fail("unexpected network!"),
    )
    with TestClient(v.gateway(TOKEN)) as c:
        yield c


def msg(text="Плов", **kwargs):
    return {
        "message_type": "text",
        "text": text,
        "message_uuid": str(uuid.uuid4()),
        "from": PEER,
        "to": SENDER,
        "channel": "whatsapp",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    } | kwargs


def rows(table):
    with db.db() as c:
        return [dict(r) for r in c.execute("select * from " + table)]


def enter(c, m):
    return c.post(PATH + "inbound", json=m)


def push(c, m):
    assert enter(c, m).status_code == 200
    assert worker.receive()
    return rows("outbox")[-1]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("күріш", "күріш"),
        ("плов", "плов"),
        ("оператор", "MK-"),
        ("маған шай керек", "шай"),
        ("Добавь MK007", "MK007"),
    ],
)
def test_message(bot, text, expected):
    m = msg(text)
    assert enter(bot, m).status_code == 200
    assert expected.lower() in push(bot, m)["body"].lower()
    assert enter(bot, m).status_code == 200
    assert len(rows("outbox")) == len(rows("seen")) == 1 and not worker.receive()


def test_concurrent(bot):
    push(bot, msg("Добавь MK007"))
    push(bot, msg("Добавь MK044", **{"from": PEER2}))
    assert {i["peer"]: json.loads(i["state"])["cart"] for i in rows("sessions")} == {
        PEER: {"MK007": 1},
        PEER2: {"MK044": 1},
    }


@pytest.mark.parametrize(
    "path",
    [
        "/operator",
        "/api/operator",
        "/api/state",
        "/docs",
        "/openapi.json",
        "/webhook/twilio",
        "/webhook/meta",
        "/static/index.html",
        "/vonage/other/inbound",
        PATH + "bad",
    ],
)
def test_hidden(bot, path):
    assert bot.get(path).status_code >= 400
    assert bot.post(path, json=msg()).status_code >= 400
    assert not rows("inbox")


def test_public(bot):
    assert bot.get("/health").json() == {"ok": True, "gateway": "vonage"}
    cfg.WHATSAPP_PROVIDER = "twilio"
    assert enter(bot, msg()).status_code == 503
    assert bot.get("/health").status_code == 503


@pytest.mark.parametrize(
    "change",
    [
        {"from": "18770001234"},
        {"to": "18770001234"},
        {"channel": "sms"},
        {"from": ""},
        {"timestamp": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()},
    ],
)
def test_ignore(bot, change):
    assert enter(bot, msg(**change)).status_code == 200 and not rows("inbox")


@pytest.mark.parametrize("data", [b"[]", b"~", b"{", b"null", b"1", b'"x"'])
def test_bad(bot, data):
    assert bot.post(PATH + "inbound", content=data).status_code == 400


def test_limits(bot):
    assert bot.post(PATH + "inbound", content=b"X" * 70000).status_code == 413
    assert enter(bot, msg(message_uuid="bad")).status_code == 400
    assert "900" in push(bot, msg("я" * 901))["body"]


def test_legacy(bot):
    m = msg(
        **{
            "from": dict(number=PEER, type="whatsapp"),
            "to": dict(number=SENDER, type="whatsapp"),
            "message": {"content": dict(type="text", text="күріш")},
        }
    )
    assert "Күріш" in push(bot, m)["body"]


def test_card(bot):
    m = msg("cvv 111 test")
    enter(bot, m)
    assert "111 test" not in rows("inbox")[0]["payload"]


@pytest.mark.parametrize(
    "status,dbstatus",
    [
        ("submitted", "submitted"),
        ("read", "read"),
        ("delivered", "delivered"),
        ("rejected", "failed"),
        ("undeliverable", "undelivered"),
    ],
)
def test_status(bot, status, dbstatus, monkeypatch):
    mid = str(uuid.uuid4())

    def intercept(self, request):
        assert str(request.url) == p.ENDPOINT and request.method == "POST"
        assert (
            request.headers["authorization"]
            == "Basic " + base64.b64encode(b"abcd1234:secret").decode()
        )
        assert json.loads(request.content) == {
            "to": PEER,
            "from": SENDER,
            "channel": "whatsapp",
            "message_type": "text",
            "text": out["body"],
        }
        return httpx.Response(202, json={"message_uuid": mid})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", intercept)
    out = push(bot, msg())
    data = msg(
        **{
            "to": PEER,
            "from": SENDER,
            "status": status,
            "message_uuid": mid,
            "error": {"type": "https://developer.vonage.com/api-errors/messages#1340"},
        }
    )
    assert bot.post(PATH + "status", json=data).status_code == 200
    assert worker.send_one()
    assert rows("outbox")[0]["status"] == dbstatus and rows("outbox")[0]["body"] == ""
    assert (
        bot.post(PATH + "status", json=data).status_code == 200
        and len(rows("delivery")) == 1
    )
    if status == "rejected":
        assert service.dashboard()["channel"]["error"] == "1340"


def test_throttled(bot, monkeypatch):
    for _ in range(2):
        push(bot, msg())
    monkeypatch.setattr(p.Vonage, "send", lambda *a: str(uuid.uuid4()))
    t = time.time()
    assert worker.send_one() and not worker.send_one()
    assert rows("throttle")[0]["next_at"] >= t + 1


def test_no_leak(bot):
    cfg.WHATSAPP_PROVIDER = "twilio"
    worker.enqueue("twilio", [p.Inbound("tw:1", PEER, "плов")])
    cfg.WHATSAPP_PROVIDER = "vonage"
    assert not worker.receive() and not worker.send_one()
    with pytest.raises(TransportError):
        p.Vonage().send("17770000000", "foo")


@pytest.mark.parametrize(
    "code,outcome",
    [
        (401, "failed"),
        (403, "failed"),
        (429, "queued"),
        (500, "uncertain"),
        (202, "uncertain"),
        (400, "failed"),
    ],
)
def test_recovery(bot, monkeypatch, code, outcome):
    push(bot, msg())
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda *a: httpx.Response(code, text="error"),
    )
    assert worker.send_one() and service.dashboard()["channel"]["status"] == outcome


@pytest.mark.parametrize(
    "url",
    [
        "http://api-us.nexmo.com/v3/media/foo",
        "https://127.0.0.1/v3/media/foo",
        "https://api-us.nexmo.com@foo.test/v3/media/foo",
        "https://api-us.nexmo.com.test/v3/media/foo",
        "https://api-us.nexmo.com/v3/media/../info",
        "https://api-us.nexmo.com:5000/v3/media/test",
        "file:///tmp/demo.wav",
    ],
)
def test_badmedia(bot, url):
    assert not p.media_url(url)
    with pytest.raises(TransportError):
        p.Vonage().media(url, "audio/ogg")
    assert p.decode(msg(message_type="audio", audio=dict(url=url)), "inbound")[
        0
    ].unsupported


@pytest.mark.parametrize(
    "code,mime,size",
    [
        (302, "audio/ogg", 3),
        (200, "text/html", 9),
        (200, "audio/ogg", ai.MAX_AUDIO + 1),
    ],
)
def test_media_errors(monkeypatch, code, mime, size):
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda *a: httpx.Response(
            code,
            content=b"b" * size,
            headers={"content-type": mime, "location": "http://localhost:3000"},
        ),
    )
    with pytest.raises(TransportError):
        p.Vonage().media("https://api-eu.vonage.com/v3/media/test", "audio/ogg")


@pytest.mark.parametrize("flag", ["good", "wrong", "payload", "expired", "missing"])
def test_signed(bot, flag):
    data = json.dumps(msg()).encode()
    token = jwt.encode(
        {
            "api_key": cfg.VONAGE_API_KEY,
            "iss": "Vonage",
            "iat": time.time() - (600 if flag == "expired" else 0),
            "payload_hash": hashlib.sha256(data).hexdigest(),
        },
        SECRET if flag != "wrong" else "z" * 40,
        algorithm="HS256",
    )
    with TestClient(v.gateway(TOKEN, SECRET)) as client:
        r = client.post(
            PATH + "inbound",
            content=data + (b" " if flag == "payload" else b""),
            headers={} if flag == "missing" else {"Authorization": "Bearer " + token},
        )
        assert r.status_code == (200 if flag == "good" else 403)


def test_wizard(monkeypatch):
    inputs = iter(
        [
            "testkey",
            "+1 555 000 0000",
            SENDER,
            PEER + "," + PEER2,
            "",
            "2",
            "testkey",
            SENDER,
            PEER2,
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    x = v.settings()
    assert (
        x["testers"] == PEER + "," + PEER2
        and len(x["token"]) == 43
        and "secret" not in v.SETTINGS.read_text()
    )
    assert v.settings() == x
    assert v.settings()["token"] != x["token"]


def test_ngrok(monkeypatch):
    bad = "https://wrong.ngrok-free.dev"
    url = "https://test.ngrok-free.app"
    data = [
        {"config": {"addr": "http://localhost:3000"}, "public_url": bad},
        {"config": {"addr": "http://localhost:3001"}, "public_url": url},
    ]
    monkeypatch.setattr(
        httpx, "get", lambda *a, **k: httpx.Response(200, json={"tunnels": data})
    )
    assert v.tunnel_url() == url
    vals = iter(
        [
            "",
            "http://localhost:3000",
            url + " -> http://localhost:3001",
            "https://test.ngrok-free.dev/",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(vals))
    assert v.get_domain() == url
    assert v.get_domain() == "https://test.ngrok-free.dev"


@pytest.mark.parametrize(
    "first,second,want",
    [
        ("Маған Куршкілі.", "Маған күріш келі.", True),
        ("Маған палаукерик.", "Маған палау керек.", True),
        ("Маған донеркерик.", "Маған донер керек.", True),
        ("Маған донеркерик.", "Маған палау керек.", False),
        ("Маған Куршкілі.", "Маған күріш емес.", False),
        ("Маған Куршкілі.", "Маған 2 күріш келі.", False),
        ("Маған бір Куршкілі.", "Маған екі күріш келі.", False),
        ("Маған сүтсіз Куршкілі.", "Маған сүтсіз күріш келі.", False),
        ("Маған аллергия Куршкілі.", "Маған аллергия күріш келі.", False),
    ],
)
def test_merged(first, second, want):
    assert s.equivalent_retry(first, second) is want
    if want:
        assert s.need_kk_retry(
            first, [SimpleNamespace(avg_logprob=-0.48, no_speech_prob=0.01)]
        )


@pytest.mark.parametrize(
    "quality,want", [(-0.45, "Маған күріш келі."), (-0.60, "Маған Куршкілі.")]
)
def test_merged_quality(quality, want):
    def decode(audio, language, **kw):
        retry = "hotwords" in kw
        return iter(
            [
                SimpleNamespace(
                    text="Маған күріш келі." if retry else "Маған Куршкілі.",
                    avg_logprob=quality if retry else -0.51,
                    no_speech_prob=0.02,
                )
            ]
        ), None

    assert s.recognize(SimpleNamespace(transcribe=decode), b"audio", "kk") == want
