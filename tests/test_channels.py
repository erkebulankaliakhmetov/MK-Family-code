import hashlib
import hmac
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest
import requests
from twilio.base.exceptions import TwilioRestException
from twilio.request_validator import RequestValidator

from app import ai, db, worker
from app.config import cfg
from app.providers import meta_provider as meta
from app.providers import twilio_provider as tw
from app.providers.base import TransportError, download


@pytest.fixture
def sandbox(client):
    cfg.WHATSAPP_PROVIDER = "twilio"
    cfg.TWILIO_ACCOUNT_SID = "AC" + "a" * 32
    cfg.TWILIO_AUTH_TOKEN = "test-only"
    cfg.PUBLIC_BASE_URL = "https://example.org"
    cfg.TWILIO_WHATSAPP_NUMBER = "+15550000000"
    return client


def form(text="донер", peer="whatsapp:+15550000001", **kw):
    return (
        dict(
            AccountSid=cfg.TWILIO_ACCOUNT_SID,
            MessageSid="SM" + uuid.uuid4().hex,
            From=peer,
            To=tw.sender(),
            Body=text,
            NumMedia="0",
        )
        | kw
    )


def post(c, data, bad=False, path="/webhook/twilio"):
    sig = RequestValidator(cfg.TWILIO_AUTH_TOKEN).compute_signature(
        cfg.PUBLIC_BASE_URL + path, data
    )
    return c.post(
        path, data=data, headers={"X-Twilio-Signature": "bad" if bad else sig}
    )


def rows(name):
    with db.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM " + name)]


@pytest.mark.parametrize(
    "text,lang",
    [("донер", "ru"), ("донер барма", "kk"), ("бес адамға 15000 теңгеге", "kk")],
)
def test_twilio_text(sandbox, text, lang):
    assert post(sandbox, form(text)).status_code == 204
    assert worker.receive()
    assert json.loads(rows("sessions")[0]["state"])["lang"] == lang
    assert rows("outbox")[0]["body"]


def test_signature(sandbox):
    assert post(sandbox, form(), True).status_code == 403
    assert post(sandbox, form(To="whatsapp:+15550000002")).status_code == 403
    assert post(sandbox, form(AccountSid="ACinvalid")).status_code == 403
    assert post(sandbox, form(MessageSid="wrong")).status_code == 400
    assert not rows("inbox")


def test_twilio_duplicate(sandbox):
    data = form("Добавь MK007")
    for _ in range(3):
        assert post(sandbox, data).status_code == 204
    assert worker.receive()
    assert post(sandbox, data).status_code == 204
    assert not worker.receive()
    assert len(rows("outbox")) == len(rows("seen")) == 1


def test_twilio_concurrent_users(sandbox):
    peers = ["whatsapp:+15550000001", "whatsapp:+15550000002"]
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(post, sandbox, form("Добавь " + k, peer))
            for k, peer in zip(("MK007", "MK001"), peers)
        ]
        assert all(f.result().status_code == 204 for f in jobs)
    worker.receive()
    worker.receive()
    states = {i["peer"]: json.loads(i["state"])["cart"] for i in rows("sessions")}
    assert states == {peers[0]: {"MK007": 1}, peers[1]: {"MK001": 1}}


def test_twilio_dialog(sandbox):
    for t in [
        "Хочу что-нибудь до 5000 тенге",
        "екі адамға",
        "Добавь набор",
        "Оформить",
        "Самовывоз",
        "Ближайшее",
        "Картой",
        "Без комментария",
        "Подтверждаю",
        "Подтверждаю",
    ]:
        assert post(sandbox, form(t)).status_code == 204
        assert worker.receive()
    assert len(rows("tickets")) == 1
    info = json.loads(rows("tickets")[0]["data"])
    assert info["total"] <= 5000 and info["guests"] == 2


def test_voice_twilio(sandbox, monkeypatch):
    monkeypatch.setattr(ai, "voice_ready", lambda: True)
    sid = "MM" + "1" * 32
    url = (
        f"https://api.twilio.com/2010-04-01/Accounts/{cfg.TWILIO_ACCOUNT_SID}/Messages/{sid}/Media/ME"
        + "0" * 32
    )
    fn = Mock(return_value=(b"ogg", "audio/ogg"))
    monkeypatch.setattr(tw, "download", fn)
    monkeypatch.setattr(ai, "transcribe", lambda data, mime: "Добавь MK007")
    monkeypatch.setattr(ai, "analyze", lambda *a: None)
    assert (
        post(
            sandbox,
            form(
                "",
                MessageSid=sid,
                NumMedia="1",
                MediaContentType0="audio/ogg",
                MediaUrl0=url,
            ),
        ).status_code
        == 204
    )
    worker.receive()
    assert not json.loads(rows("sessions")[0]["state"])["cart"]
    assert "Проверьте" in rows("outbox")[0]["body"] and fn.call_args.args[0] == url
    post(sandbox, form("Верно"))
    worker.receive()
    assert json.loads(rows("sessions")[0]["state"])["cart"] == {"MK007": 1}


def test_twilio_send_and_status(sandbox, monkeypatch):
    client = Mock()
    pid = "SM" + "c" * 32
    client.messages.create.return_value.sid = pid
    monkeypatch.setattr(tw, "Client", lambda *a, **kw: client)
    data = form()
    post(sandbox, data)
    worker.receive()
    assert worker.send_one()
    args = client.messages.create.call_args.kwargs
    assert (
        args["to"] == data["From"]
        and args["from_"] == data["To"]
        and "Донер" in args["body"]
    )
    assert args["status_callback"].endswith("/webhook/twilio/status")
    for st in ["delivered", "read", "read", "sent"]:
        assert (
            post(
                sandbox,
                form(MessageSid=pid, MessageStatus=st),
                path="/webhook/twilio/status",
            ).status_code
            == 204
        )
    assert rows("outbox")[0]["status"] == "read" and len(rows("delivery")) == 3
    post(sandbox, form())
    worker.receive()
    assert not worker.send_one()  # 3 seconds between sandbox sends.


@pytest.mark.parametrize(
    "err,expected",
    [
        (requests.ConnectTimeout(), "queued"),
        (requests.ReadTimeout(), "uncertain"),
        (TwilioRestException(429, "test", code=20429), "queued"),
        (TwilioRestException(400, "test", code=63015), "failed"),
        (TwilioRestException(503, "test", code=20503), "queued"),
    ],
)
def test_twilio_network(sandbox, monkeypatch, err, expected):
    client = Mock()
    client.messages.create.side_effect = err
    monkeypatch.setattr(tw, "Client", lambda *a, **k: client)
    post(sandbox, form())
    worker.receive()
    worker.send_one()
    assert rows("outbox")[0]["status"] == expected
    if expected == "queued":
        with db.db(True) as c:
            c.execute("UPDATE outbox SET due=0")
            c.execute("DELETE FROM throttle")
        client.messages.create.side_effect = None
        client.messages.create.return_value.sid = "SM" + "d" * 32
        worker.send_one()
        assert rows("outbox")[0]["status"] == "submitted" and len(rows("messages")) == 2


def test_window(sandbox, monkeypatch):
    post(sandbox, form())
    worker.receive()
    with db.db(True) as c:
        c.execute("UPDATE sessions SET touched=0")
    send = Mock()
    monkeypatch.setattr(worker.providers["twilio"], "send", send)
    worker.send_one()
    send.assert_not_called()
    assert rows("outbox")[0]["error"] == "window"


@pytest.fixture
def cloud(client):
    cfg.WHATSAPP_PROVIDER = "meta"
    cfg.WHATSAPP_ACCESS_TOKEN = "token"
    cfg.WHATSAPP_VERIFY_TOKEN = "verify"
    cfg.WHATSAPP_PHONE_NUMBER_ID = "12345"
    cfg.WHATSAPP_BUSINESS_ACCOUNT_ID = "6789"
    cfg.META_APP_SECRET = "secret"
    return client


def event(c, wrong=False, **data):
    value = {"metadata": {"phone_number_id": "12345"}, **data}
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "6789", "changes": [{"value": value}]}],
    }
    raw = json.dumps(payload).encode()
    return c.post(
        "/webhook/meta",
        content=raw,
        headers={
            "X-Hub-Signature-256": "sha256="
            + hmac.new(b"bad" if wrong else b"secret", raw, hashlib.sha256).hexdigest()
        },
    )


def test_verify(cloud):
    url = "/webhook?hub.mode=subscribe&hub.challenge=1234&hub.verify_token="
    assert cloud.get(url + "verify").text == "1234"
    assert cloud.get(url + "wrong").status_code == 403
    assert event(cloud, True).status_code == 403
    assert post(cloud, form()).status_code == 404


def test_meta_voice(cloud, monkeypatch):
    monkeypatch.setattr(ai, "voice_ready", lambda: True)
    monkeypatch.setattr(meta, "download", lambda *a: (b"voice", "audio/ogg"))
    monkeypatch.setattr(
        meta.httpx,
        "get",
        lambda *a, **k: httpx.Response(
            200,
            request=httpx.Request("GET", "https://example.org"),
            json={"url": "https://lookaside.fbsbx.com/test"},
        ),
    )
    monkeypatch.setattr(ai, "transcribe", lambda *a: "донер барма")
    msgs = [
        {
            "id": "wamid.test",
            "from": "15550000001",
            "type": "audio",
            "audio": {"id": "123"},
        }
    ]
    event(cloud, messages=msgs)
    worker.receive()
    assert "донер барма" in rows("outbox")[0]["body"]


def test_meta_duplicate_and_send(cloud, monkeypatch):
    msgs = [
        {
            "id": "wamid.test",
            "from": "15550000001",
            "type": "text",
            "text": {"body": "Добавь MK007"},
        }
    ]
    assert event(cloud, messages=msgs).status_code == 200
    assert event(cloud, messages=msgs).status_code == 200
    assert worker.receive() and not worker.receive()

    def send(url, **kwargs):
        assert url.endswith("/12345/messages") and kwargs["json"]["to"] == "15550000001"
        return httpx.Response(200, json={"messages": [{"id": "wamid.out"}]})

    monkeypatch.setattr(meta.httpx, "post", send)
    worker.send_one()
    event(cloud, statuses=[{"id": "wamid.out", "status": "delivered"}])
    assert rows("outbox")[0]["status"] == "delivered"


@pytest.mark.parametrize(
    "code,status,temp",
    [
        (131031, 400, False),
        (131031, 503, False),
        (130429, 429, True),
        (1, 500, True),
        (100, 400, False),
    ],
)
def test_meta_errors(cloud, monkeypatch, code, status, temp):
    monkeypatch.setattr(
        meta.httpx,
        "post",
        lambda *a, **kw: httpx.Response(status, json={"error": {"code": code}}),
    )
    with pytest.raises(TransportError) as exc:
        meta.Meta().send("15555550123", "test")
    assert exc.value.temporary == temp


@pytest.mark.parametrize(
    "url",
    [
        "http://api.twilio.com/a",
        "https://api.twilio.com.example.org/a",
        "https://127.0.0.1/a",
        "https://example.org/?api.twilio.com",
        "file:///test",
    ],
)
def test_audio_hosts(url):
    with pytest.raises(TransportError):
        download(url, {}, "audio/ogg", ("twilio.com",))


def test_web_voice(client, monkeypatch):
    monkeypatch.setattr(ai, "voice_ready", lambda: False)
    assert client.post("/api/voice", content=b"test").status_code == 503
    monkeypatch.setattr(ai, "voice_ready", lambda: True)
    monkeypatch.setattr(ai, "read_audio", lambda data: data)
    speech = Mock()
    speech.transcribe.return_value = (
        [Mock(text="тамак керек", avg_logprob=-0.17, no_speech_prob=0.01)],
        Mock(language="kk"),
    )
    monkeypatch.setattr(ai, "load_whisper", lambda: speech)
    response = client.post(
        "/api/voice", content=b"test", headers={"Content-Type": "audio/webm"}
    )
    assert "тамак керек" in response.json()["history"][-1]["text"]
