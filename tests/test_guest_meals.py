"""Different guests can have different preferences in a single RU/KK message."""

import json
from itertools import permutations
from uuid import uuid4

import pytest
from conftest import AT

from app import worker
from app.db import db
from app.dialog import handle
from app.ingredients import hints
from app.menu import MENU
from app.rules import State, money, subtotal
from tools.vonage_start import configure

QUESTION = (
    "Қайырлы күн! Біз үш адамбыз, бюджетіміз 12 000 теңге. "
    "Біреуіміз ет жемейміз, екіншіміз ащы тағамдарды ұнатпаймыз, "
    "ал үшіншіміз тойымды тамақ жегіміз келеді. "
    "Бізге қандай тағамдар мен сусындар ұсынасыз?"
)
RU = (
    "Нас трое, бюджет 12 000 тенге. Один не ест мясо, второй не любит острое, "
    "третий хочет сытное. Что предложите из блюд и напитков?"
)


def assert_roles(s, reply, order=(0, 1, 2), drinks=True):
    assert s.guests == 3 and not s.cart
    assert len(reply.cards) == 3 + drinks
    assert len({card["restaurant"] for card in reply.cards}) == 1
    assert s.offer == {c["id"]: c["qty"] for c in reply.cards}
    if s.budget:
        assert subtotal(s.offer) <= s.budget
        assert money(s.budget) in reply.text
    assert money(subtotal(s.offer)) in reply.text
    for role, card in zip(order, reply.cards[:3]):
        d = MENU[card["id"]]
        assert card["kind"] == "main" and card["qty"] == 1
        if role == 0:
            assert not hints(d)
            assert any(
                t in d.name.lower() for t in ("сыр", "маргарит", "тыкв", "овощ", "гриб")
            )
        elif role == 1:
            assert d.spiciness == "неострое" and not d.spicy
        else:
            assert d.weight_g >= 400
    if drinks:
        drink = reply.cards[-1]
        assert drink["qty"] == 3 and drink["kind"] == "drink"
        assert 180 <= MENU[drink["id"]].volume_ml <= 500


@pytest.mark.parametrize(
    "text,lang",
    [
        (QUESTION, "kk"),
        ("«" + QUESTION + "»", "kk"),
        (RU, "ru"),
        (RU.replace("Один не ест мясо", "Одному без мяса"), "ru"),
        (QUESTION.replace("Біреуіміз ет жемейміз", "Біріміз ет жемеймін"), "kk"),
        (QUESTION.replace("12 000 теңге", "12 мың теңге"), "kk"),
        (QUESTION.replace("ащы тағамдарды ұнатпаймыз", "ащы тамақты ұнатпайды"), "kk"),
        (QUESTION.replace("үш адамбыз", "3 адамбыз"), "kk"),
        (QUESTION.replace("үш адамбыз", "үшеуміз"), "kk"),
        (RU.replace("не любит острое", "без острого"), "ru"),
    ],
)
def test_group_and_confirmation(text, lang):
    s = State()
    r = handle(s, text, AT)
    assert s.lang == lang and s.budget == 12000
    assert "оператор" in r.text.lower()
    assert_roles(s, r)
    before = s.offer.copy()
    handle(s, "Жинақты қос" if lang == "kk" else "Добавь набор", AT)
    assert s.cart == before and not s.offer


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_roles_follow_clauses(order):
    names = ("Біреуіміз", "екіншіміз", "үшіншіміз")
    choices = ("ет жемейміз", "ащы тағамдарды ұнатпаймыз", "тойымды тамақ қалаймыз")
    text = "Біз үш адамбыз. " + ", ".join(
        n + " " + choices[i] for n, i in zip(names, order)
    )
    s = State()
    assert_roles(s, handle(s, text, AT), order, drinks=False)


def test_more_and_budget():
    s = State()
    handle(s, QUESTION, AT)
    old = s.offer.copy()
    assert_roles(s, handle(s, "Басқа нұсқа", AT))
    assert old != s.offer
    out = handle(s, "1000 теңгеге дейін", AT)
    assert not s.cart and not s.offer and not out.cards
    assert ("blocked", "budget") in out.events
    assert_roles(s, handle(s, "12000 теңгеге дейін", AT))
    handle(s, "Біз 4 адамбыз", AT)
    assert not s.offer and not s.cart


@pytest.mark.parametrize(
    "text",
    [
        QUESTION + " Менде сүтке аллергия бар.",
        RU + " У меня аллергия на орехи.",
        RU + " Без молока.",
    ],
)
def test_group_allergy_takes_precedence(text):
    s = State()
    out = handle(s, text, AT)
    assert out.action == "help" and s.restriction
    assert not out.cards and not s.offer and not s.cart


def test_missing_and_conflicting_requests():
    s = State()
    handle(s, QUESTION, AT)
    out = handle(s, QUESTION.replace("үш адамбыз", "төрт адамбыз"), AT)
    assert not out.cards and not s.offer and not s.cart
    assert "4 адам" in out.text


@pytest.mark.parametrize(
    "t",
    [
        "Ащы тағамдарды ұнатпаймын, 3000 теңгеге не бар?",
        "Не люблю острое, посоветуй еду до 3000",
    ],
)
def test_negative_heat(t):
    s = State()
    r = handle(s, t, AT)
    assert s.mild and not s.hot and r.cards
    assert all(c["kind"] == "main" and c["heat"] == "неострое" for c in r.cards)


def test_hot_and_mild_guests():
    s = State()
    out = handle(s, RU.replace("не ест мясо", "хочет острое"), AT)
    assert [i["heat"] for i in out.cards[:2]] == ["острое", "неострое"]


def test_web_guest_request(client):
    r = client.post("/api/chat", json={"id": str(uuid4()), "text": QUESTION})
    assert r.status_code == 200
    result = r.json()
    assert len(result["history"][-1]["cards"]) == 4
    assert not result["cart"] and result["budget"] == 12000


def test_vonage_text(client):
    from app.providers.vonage_provider import decode

    configure(
        {"api_key": "demo", "sender": "15550000000", "testers": "15550000001"}, "test"
    )
    data = {
        "message_uuid": str(uuid4()),
        "from": "15550000001",
        "to": "15550000000",
        "message_type": "text",
        "text": QUESTION,
        "channel": "whatsapp",
    }
    msg, ts = decode(data, "inbound")
    worker.enqueue("vonage", [msg], ts)
    assert worker.receive()
    with db() as c:
        body = c.execute("select body from outbox where channel='vonage'").fetchone()[0]
        state = json.loads(
            c.execute("select state from sessions where channel='vonage'").fetchone()[0]
        )
    assert state["budget"] == 12000 and len(state["offer"]) == 4
    assert all(
        x in body
        for x in [
            "1-қонақ",
            "2-қонақ",
            "3-қонақ",
            "сусын",
            "Жинақты қос",
            *state["offer"],
        ]
    )
    assert len(body) < 4096
