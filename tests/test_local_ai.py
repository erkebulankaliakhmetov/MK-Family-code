"""Проверка настоящих весов, а также границ между ИИ, поиском и заказом."""

from uuid import uuid4

import httpx
import pytest
from conftest import AT

from app import ai, network
from app.config import cfg
from app.dialog import handle
from app.menu import MENU
from app.rules import State


@pytest.mark.parametrize(
    "phrase,expected,lang",
    [
        ("Глаза слипаются, чем взбодриться?", "кофе", "ru"),
        ("Надо бы взбодриться перед встречей", "кофе", "ru"),
        ("Чего-нибудь согревающего", "чай", "ru"),
        ("Хочу освежиться", "лимонад", "ru"),
        ("Что взять к чаю?", "десерт", "ru"),
        ("Можно что-нибудь жиденькое", "суп", "ru"),
        ("Свеженького из овощей", "салат", "ru"),
        ("Шайға тәтті бірдеңе керек", "десерт", "kk"),
        ("Шайга татти бирдене керек", "десерт", "kk"),
        ("Мені сергітетін сусын бар ма", "кофе", "kk"),
        ("Шөлдедім", "лимонад", "kk"),
    ],
)
def test_local_meaning(phrase, expected, lang, monkeypatch):
    def no_request(*a, **kw):
        pytest.fail("Local AI attempted a network request")

    monkeypatch.setattr(ai.httpx, "post", no_request)
    s = State()
    out = handle(s, phrase, AT)
    assert out.ai_used and s.query == expected and s.lang == lang
    assert out.cards and not s.cart
    for card in out.cards:
        assert (
            card["name"] == MENU[card["id"]].name
            and card["price"] == MENU[card["id"]].price_kzt
        )


def test_ollama_offline_falls_back(monkeypatch):
    cfg.AI_PROVIDER = "ollama"

    def offline(*a, **kw):
        assert a[0].startswith("http://127.0.0.1:11434/") and not kw["trust_env"]
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(ai.httpx, "post", offline)
    s = State()
    out = handle(s, "Хочу взбодриться до 2000", AT)
    assert out.ai_used and s.query == "кофе" and s.budget == 2000 and out.cards


def test_builtin_web(client):
    msg = client.post(
        "/api/chat", json={"id": uuid4().hex, "text": "Хочу сладенького до 2000"}
    ).json()
    result = msg["history"][-1]
    assert msg["ai"] and result["ai"] and msg["budget"] == 2000
    assert result["cards"] and all(
        MENU[item["id"]].price_kzt <= 2000 for item in result["cards"]
    )


def test_only_recommend():
    s = State()
    out = handle(s, "Добавь согревающее", AT)
    assert out.ai_used and out.cards and not s.cart


def test_guest_followup():
    s = State()
    assert handle(s, "Қарным ашты", AT).ai_used and s.mood == "hearty"
    assert (
        handle(s, "Екі адамға 5000 теңге", AT).cards
        and s.guests == 2
        and s.budget == 5000
    )


def test_unseen_and_explicit():
    assert network.predict("бзцзфящщч йцуууууъ") is None
    for text in ("Пицца с единорогом", "Хочу MK999", "Без кофе", "Донер"):
        assert not ai.analyze(text, State())


def test_without_ai():
    cfg.AI_PROVIDER = "rules"
    assert not ai.enabled() and ai.analyze("хочу взбодриться", State()) is None
    assert handle(State(), "плов", AT).cards


def test_no_whisper_download(monkeypatch, tmp_path):
    monkeypatch.setattr(ai, "VOICE_FOLDER", tmp_path)
    assert not ai.voice_ready()
    assert ai.transcribe(b"test", "audio/ogg") is None
    assert not list(tmp_path.iterdir())
