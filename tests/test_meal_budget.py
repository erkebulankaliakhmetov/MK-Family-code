"""Limits and heat preferences must not turn into beverage searches."""

from uuid import uuid4

import pytest
from conftest import AT

from app import ai, network
from app.config import cfg
from app.dialog import handle
from app.language import parameters, quantity, query_of
from app.menu import MENU
from app.rules import State, money, subtotal

EVENING = AT.replace(hour=21)
REQUEST = "3000 ға дейін ащы тамақ"


def assert_spicy_meal(s, out, limit):
    assert s.budget == limit and s.hot and not s.mild
    assert out.cards and not s.cart
    for item in out.cards:
        assert item["kind"] == "main" and item["heat"] == "острое"
        assert item["price"] == MENU[item["id"]].price_kzt <= limit


@pytest.mark.parametrize("mode", ["rules", "builtin", "ollama"])
def test_screenshot_request(mode, monkeypatch):
    cfg.AI_PROVIDER = mode
    monkeypatch.setattr(network, "predict", lambda *a: pytest.fail("guessed dish"))
    monkeypatch.setattr(ai, "structured", lambda *a: pytest.fail("model override"))
    s = State()
    out = handle(s, REQUEST, EVENING)
    assert s.lang == "kk" and not s.query and not out.ai_used
    assert_spicy_meal(s, out, 3000)
    assert "шай" not in out.text.lower() and money(3000) in out.text
    assert out.text.count("Асүй растаған жоқ") == 1
    assert s.choices == [i["id"] for i in out.cards]
    handle(s, "2", EVENING)
    assert s.cart == {out.cards[1]["id"]: 1}


@pytest.mark.parametrize(
    "text",
    [
        "3000-ға дейін ащы тағам",
        "3000ға дейін ащы тамақ",
        "3 000 ₸ дейін ащы тамақ",
        "3 000 тг-ге дейін ащы тамақ",
        "3000 теңгеге дейінгі ащы тағамдар",
        "3000тг дейін ащы тамақ беріңізші",
        "3 мыңға дейін ащы тамақ",
        "үш мың теңгеге дейін ащы тағам ұсыныңыз",
        "3000-нан аспайтын ащы тамақ",
        "3000 га дейин ащы тамак",
        "3000-ға дейін ашы тамақ",
        "3000-ға дейін ащы ас",
        "Острая еда до 3000",
        "Хочу острую еду до 3 000 ₸",
    ],
)
def test_limit_variants(text):
    s = State()
    assert not query_of(text)
    assert quantity(text) is None
    assert_spicy_meal(s, handle(s, text, AT), 3000)


@pytest.mark.parametrize("heat", ["ащы емес", "ашы емес", "ащы болмасын", "ащысыз"])
def test_mild_food(heat):
    s = State()
    handle(s, REQUEST, AT)
    out = handle(s, f"3000-ға дейін {heat} тамақ", AT)
    assert s.mild and not s.hot and s.budget == 3000
    assert out.cards and all(
        i["kind"] == "main" and i["heat"] == "неострое" and i["price"] <= 3000
        for i in out.cards
    )


def test_switch_from_tea_then_refine_limit():
    s = State()
    tea = handle(s, "3000 ға дейін ащы шай", AT)
    assert s.query == "чай" and tea.cards[0]["id"] == "MK760"
    assert_spicy_meal(s, handle(s, REQUEST, AT), 3000)
    assert not s.query
    assert_spicy_meal(s, handle(s, "2500-ге дейін", AT), 2500)
    out = handle(s, "2000-ға дейін", AT)
    assert not out.cards and not s.choices and not s.cart
    assert ("blocked", "budget") in out.events


def test_dish_and_limit():
    s = State()
    out = handle(s, "3000-ға дейін ащы сорпа", AT)
    assert_spicy_meal(s, out, 3000)
    assert s.query == "суп" and all(i["category"] == "Супы" for i in out.cards)
    assert query_of("3000 теңгеге дейін күріш") == "рис"
    assert quantity("3000-ға дейін 2 дана күріш қос") == 2


def test_guests_and_clock_are_not_price_limits():
    assert parameters("Сағат 18-ге дейін", State(), AT)["budget"] is None
    assert parameters("2 адамға", State(), AT)["budget"] is None
    s = State()
    out = handle(s, "екі адамға 8000-ға дейін ащы тамақ", AT)
    assert_spicy_meal(s, out, 8000)
    assert s.guests == 2 and s.offer and subtotal(s.offer) <= s.budget


def test_chat_request(client):
    data = client.post("/api/chat", json={"id": uuid4().hex, "text": REQUEST}).json()
    msg = data["history"][-1]
    assert data["lang"] == "kk" and data["budget"] == 3000
    assert not data["cart"] and msg["cards"]
    assert all(
        i["kind"] == "main" and i["heat"] == "острое" and i["price"] <= 3000
        for i in msg["cards"]
    )
