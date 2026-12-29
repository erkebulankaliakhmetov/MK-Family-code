"""Regression cases for the shared chat and catalog search."""

from uuid import uuid4

import pytest
from conftest import AT

from app import ai, network
from app.config import cfg
from app.dialog import handle
from app.language import query_of, translation_request
from app.menu import KAZAKH, MENU, TITLES, norm, search
from app.rules import State
from app.translation import CATEGORY_KK


@pytest.mark.parametrize("mode", ["rules", "builtin", "ollama"])
def test_pilaf_then_rice(mode, monkeypatch):
    cfg.AI_PROVIDER = mode
    monkeypatch.setattr(ai, "structured", lambda *args: pytest.fail("model override"))
    state = State()
    pilaf = handle(state, "плов", AT)
    assert pilaf.cards[0]["name"] == "Плов" and state.lang == "ru"
    rice = handle(state, "күріш", AT)
    assert state.query == "рис" and state.lang == "kk"
    assert rice.cards[0]["name"] == "Рис" and rice.cards[0]["name_kk"] == "Күріш"
    assert all("рис" in item["name"].lower() for item in rice.cards)
    assert "Күріш (Рис)" in rice.text and "сорпа" not in rice.text.lower()
    assert handle(state, "рис", AT).cards == rice.cards and state.lang == "ru"
    assert handle(state, "палау", AT).cards == pilaf.cards and state.lang == "kk"
    assert not state.cart and network.predict("күріш") is None


@pytest.mark.parametrize(
    "query",
    [
        "КҮРІШ!",
        "куриш",
        "күрішті",
        "Күріштің бағасы қанша?",
        "Маған күріш керек",
        "Менің күріш жегім келеді",
        "Күріш бар ма?",
        "Күріштен не бар?",
        "хочу күріш",
        "kurish",
    ],
)
def test_rice_forms(query):
    assert query_of(query) == "рис"
    out = handle(State(), query, AT)
    assert out.cards[0]["name"] == "Рис" and not out.ai_used


@pytest.mark.parametrize(
    "kk, ru, first",
    [
        ("картоп езбесі", "картофельное пюре", "Картофельное пюре"),
        ("сиыр етінен жасалған кәуап", "шашлык из говядины", "Шашлык из говядины"),
        ("алма шырыны", "сок яблоко", "Сок яблоко"),
        ("жасымық сорпасы", "суп из чечевицы", "Суп из чечевицы"),
        ("тауық сорпасы", "куриный суп", "Куриный суп"),
        ("күріш ботқасы", "рисовая каша", "Рисовая каша"),
        ("бауырсақ", "баурсаки", "Баурсаки"),
        ("қуырдақ", "куырдак", "Куырдак"),
        ("көкөніс қосылған күріш", "рис с овощами", "Рис с овощами"),
        (
            "тауық етімен қуырылған күріш",
            "жареный рис с курицей",
            "Жареный рис с курицей",
        ),
        (
            "жылқы етінен жасалған бесбармақ",
            "бешбармак из конины",
            "Бешбармак из конины",
        ),
        ("сүзбе құймақтары", "сырники", "Сырники"),
        ("ет қосылған самса", "самса с мясом", "Самса с мясом"),
    ],
)
def test_same_dish(kk, ru, first):
    s = State()
    reply = handle(s, kk, AT)
    assert s.lang == "kk" and not s.cart and not reply.ai_used
    card = reply.cards[0]
    assert norm(card["name"]) == norm(first)
    assert card["name_kk"] in reply.text
    assert card["id"] == handle(State(), ru, AT).cards[0]["id"]
    assert card["price"] == MENU[card["id"]].price_kzt


@pytest.mark.parametrize(
    "kk, ru",
    [
        ("күріш", "рис"),
        ("палау", "плов"),
        ("тауық еті", "курица"),
        ("сиыр еті", "говядина"),
        ("қой еті", "баранина"),
        ("жылқы еті", "конина"),
        ("балық", "рыба"),
        ("сорпа", "суп"),
        ("ірімшік", "сыр"),
        ("картоп", "картофель"),
        ("нан", "хлеб"),
        ("шай", "чай"),
        ("кәуап", "шашлык"),
        ("су", "вода"),
        ("жұмыртқа", "яйцо"),
        ("көкөністер", "овощи"),
        ("күріш пен көкөніс", "рис с овощами"),
        ("күріш пен тауық еті", "рис с курицей"),
        ("мәнті", "манты"),
    ],
)
def test_ingredient_search(kk, ru):
    assert search(kk) and search(kk) == search(ru)


@pytest.mark.parametrize(
    "phrase, a, b",
    [
        ("Как будет рис на казахском?", "рис", "күріш"),
        ("Күріш орысша қалай болады?", "күріш", "рис"),
        ("переведи «плов» на казахский", "плов", "палау"),
        ("переведи на русский «сиыр еті»", "сиыр еті", "говядина"),
        ("шашлык қазақша", "шашлык", "кәуап"),
        ("бауырсақ орысша", "бауырсақ", "баурсаки"),
        ("как по-казахски суп из чечевицы?", "чечевичный суп", "жасымық сорпасы"),
        ("переведи картофельное пюре", "картофельное пюре", "картоп езбесі"),
        ("алма шырыны деген не?", "алма шырыны", "яблочный сок"),
        ("переведи MK038", "рис паровой", "буға піскен күріш"),
        ("ет қосылған самса орысша", "етті самса", "самса с мясом"),
    ],
)
def test_translation_only(phrase, a, b):
    s = State(cart={"MK344": 1}, choices=["MK344"], query="рис")
    before = s.model_dump()
    reply = handle(s, phrase, AT)
    assert norm(reply.text) == norm(a + " " + b)
    assert not reply.cards and not reply.action and s.model_dump() == before


def test_missing_translation_or_dish():
    s = State()
    handle(s, "плов", AT)
    assert "палау" in handle(s, "переведи на казахский", AT).text
    assert not handle(s, "переведи неведомое блюдо", AT).cards
    assert not handle(s, "қауын бар ма?", AT).cards
    assert not s.choices and not s.offer and not s.cart
    assert not handle(s, "күрішсіз", AT).cards and s.restriction


def test_all_titles():
    assert set(KAZAKH) <= {norm(d.name) for d in MENU.values()}
    assert {d.category for d in MENU.values()} <= CATEGORY_KK.keys()
    # Check all restaurants, even when more than three offer the same dish.
    for title, group in TITLES.items():
        winners = search(title)[: len(group)]
        assert {d.id for d in winners} == {d.id for d in group}, title
        assert "→" in translation_request("переведи " + title, "", "ru"), title


def test_web_chat_and_catalog(client):
    for query in ("плов", "күріш", "картоп езбесі", "алма шырыны"):
        result = client.post("/api/chat", json={"id": uuid4().hex, "text": query})
        data = result.json()
        card = data["history"][-1]["cards"][0]
        catalog = client.get("/api/menu", params={"q": query}).json()
        assert card == catalog["items"][0]
        assert card["category"] in catalog["categories_kk"]
    assert data["lang"] == "kk" and not data["cart"]
    assert card["name_kk"] == "Алма шырыны"


def test_several_translations():
    s = State()
    out = handle(s, "Переведи на казахский рис, плов и суп", AT)
    assert out.text.splitlines() == [
        "«рис» → «күріш»",
        "«плов» → «палау»",
        "«суп» → «сорпа»",
    ]
    assert "Алма шырыны" in handle(s, "переведи MK387", AT).text
    assert not out.cards and not s.cart


def test_ingredient_is_not_an_order():
    s = State()
    out = handle(s, "Көкөніс қосылған күріш бар ма?", AT)
    assert out.cards[0]["id"] == "MK695" and not s.cart
    out = handle(s, "Ірімшік қосылған пицца", AT)
    assert out.cards and all("пицца" in i["name"].lower() for i in out.cards)
    assert not s.cart
