import pytest
from conftest import AT

from app.dialog import handle
from app.ingredients import hints
from app.menu import ALL
from app.rules import State
from tools.audit import run


def test_xlsx_csv_json():
    data = run()
    assert data["xlsx_rows"] == 763 and not data["xlsx_errors"] and not data["errors"]
    assert (
        data["spiciness"] == {"острое": 46, "неострое": 717}
        and data["description"] == 731
    )
    assert not data["vs_26_dec_changed_prices_names_restaurants"]


@pytest.mark.parametrize(
    "query",
    [
        "Состав донера из курицы",
        "Добавь MK009",
        "Фетучини кефте",
        "MK194",
        "MK253",
        "MK067",
    ],
)
def test_operator(query):
    s = State()
    out = handle(s, query, AT)
    assert not s.cart and out.action == "help" and "оператор" in out.text


def test_context():
    s = State()
    handle(s, "Хочу донер", AT)
    out = handle(s, "а без острого?", AT)
    assert s.query == "донер" and out.cards
    assert all(
        "донер" in x["name"].lower() and not x["note"] and not x["spicy"]
        for x in out.cards
    )


def test_hot():
    s = State()
    out = handle(s, "Хочу острое", AT)
    assert out.cards and all(x["heat"] == "острое" for x in out.cards)


def test_heat_side():
    assert "острым перцем" in handle(State(), "Состав MK011", AT).text


def test_auto_tags():
    assert not hints(ALL["MK009"])
    assert "говядина" in hints(ALL["MK007"])


def test_description_is_data():
    s = State()
    assert "Описание" in handle(s, "Описание MK193", AT).text
    assert not s.cart


def test_guest_pricing():
    s = State()
    handle(s, "Что-нибудь до 5 000 ₸", AT)
    out = handle(s, "на двоих", AT)
    assert (
        s.budget == 5000
        and s.guests == 2
        and out.cards
        and 0 < sum(x["price"] * x["qty"] for x in out.cards) <= 5000
    )
