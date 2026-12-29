"""Regression tests for the bilingual cart and the last menu selection."""

from types import SimpleNamespace

import pytest
from conftest import AT

from app.dialog import handle
from app.rules import State
from app.speech import score


@pytest.mark.parametrize(
    "query",
    [
        "Хочу два донера до 6000",
        "Маған екі донер 6000 теңгеге дейін",
        "Бізге 2 донер керек, 6000 теңгеге дейін",
        "Мне 2 донера до 6000",
    ],
)
def test_price_and_count(query):
    s = State()
    r = handle(s, query, AT)
    assert s.budget == 6000 and r.cards
    assert all(i["qty"] == 2 and i["price"] * 2 <= 6000 for i in r.cards)
    handle(s, "1", AT)
    assert s.cart == {r.cards[0]["id"]: 2}


@pytest.mark.parametrize(
    "query,next_message,dish,n",
    [
        ("Плов до 1000", "А до 4000?", "плов", 1),
        ("Күріш 100 теңгеге дейін", "Ал 3000 теңгеге дейін?", "рис", 1),
        ("Хочу два донера до 500", "а до 6000?", "донер", 2),
    ],
)
def test_budget_after_no_result(query, next_message, dish, n):
    s = State()
    assert not handle(s, query, AT).cards
    r = handle(s, next_message, AT)
    assert r.cards and dish in r.cards[0]["name"].lower()
    assert r.cards[0]["qty"] == n and not s.cart


@pytest.mark.parametrize(
    "text",
    [
        "А молоко?",
        "В нем есть орехи?",
        "Сүт бар ма?",
        "Жаңғақ қосыла ма?",
        "У меня аллергия на кешью",
        "Есть ли в составе яйцо?",
    ],
)
def test_allergy_handoff_after_choice(text):
    s = State()
    handle(s, "күріш", AT)
    item = s.choices[0]
    r = handle(s, text, AT)
    assert r.action == "help" and item in r.subject and s.restriction
    assert handle(s, "Оформить", AT).action != "submit"


@pytest.mark.parametrize(
    "text,n",
    [
        ("состав 2", 2),
        ("состав первого", 1),
        ("екіншісінің құрамы", 2),
        ("оның құрамы қандай?", 1),
        ("что в нем?", 1),
    ],
)
def test_description_preserves_selection(text, n):
    s = State()
    handle(s, "күріш", AT)
    original = list(s.choices)
    r = handle(s, text, AT)
    assert original[n - 1] in r.text and s.choices == original and not s.cart
    assert "толық құрам" in r.text.lower() or "полный состав" in r.text.lower()
    handle(s, "екіншісі", AT)
    assert s.cart == {original[1]: 1}


@pytest.mark.parametrize("text", ["Шейрик, Азакшин Шейрик", "Махан Шейкирик"])
def test_doubtful_transcripts_rejected(text):
    part = SimpleNamespace(text=text, avg_logprob=-0.4, no_speech_prob=0.1)
    assert score(text, [part]) is None


@pytest.mark.parametrize("code", ["MK035", "MK122", "MK134", "MK142", "MK353"])
def test_kazakh_title_with_added_ingredient(code):
    from app.menu import MENU

    s = State()
    title = MENU[code].name_kk
    r = handle(s, title, AT)
    assert not s.restriction and any(item["name_kk"] == title for item in r.cards)
    assert handle(s, "Сүт қосылған ба?", AT).action == "help"
