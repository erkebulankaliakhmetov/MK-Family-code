import shutil
from datetime import timedelta

import pytest
from conftest import AT

from app.config import ROOT
from app.dialog import handle
from app.menu import ALL, MENU, REPORT, REST, audit, detect_rest, search
from app.recommend import bundles, upsell
from app.rules import (
    State,
    check_cart,
    choose,
    earliest,
    opened,
    quote,
    subtotal,
    valid_review,
    zone_of,
)


def test_source():
    assert REPORT["json_rows"] == REPORT["csv_rows"] == REPORT["unique_ids"] == 763
    assert REPORT["branches"] == 9 and not REPORT["errors"]
    assert all(d.price_kzt > 0 and d.restaurant in REST for d in ALL.values())
    assert REPORT["known_composition"] == 25
    assert all(subtotal({d.id: 2}) == d.price_kzt * 2 for d in MENU.values())


def test_csv_drift(tmp_path):
    shutil.copytree(ROOT / "data", tmp_path / "data")
    p = next((tmp_path / "data").glob("*.csv"))
    p.write_bytes(p.read_bytes().replace(b"3590", b"3591", 1))
    raw, report = audit(tmp_path / "data")
    assert (
        raw["menu"][0]["price_kzt"] == 3590 and "MK001 price_kzt" in report["errors"][0]
    )


@pytest.mark.parametrize(
    "zone,n,fee,left",
    [
        ("city", 6999, None, 1),
        ("city", 7000, 0, 0),
        ("city", 7001, 0, 0),
        ("city", 500, None, 6500),
        ("suburb", 14999, None, 1),
        ("suburb", 15000, 0, 0),
        ("suburb", 15001, 0, 0),
        ("suburb", 7000, None, 8000),
        (None, 15000, None, None),
    ],
)
def test_threshold(zone, n, fee, left):
    c = quote(n, "delivery", zone)
    assert (
        c["fee"] == fee
        and c["left"] == left
        and c["minimum"] == n + (600 if fee is None else 0)
    )
    assert c["total"] == (None if fee is None else n)


@pytest.mark.parametrize(
    "s",
    [
        "Нур-Сити",
        "Нұр сити",
        "НурСити",
        "Nur City",
        "Келешек",
        "Заречный",
        "Заречного",
        "пригород",
        "за городом",
        "қала сыртында",
        "Zarechny",
    ],
)
def test_zone(s):
    assert zone_of(s) == "suburb"


@pytest.mark.parametrize("value", ["город", "по городу", "Қала", "қала ішінде"])
def test_city(value):
    assert zone_of(value) == "city"


def moment(h, m=0):
    return AT.replace(hour=h, minute=m)


@pytest.mark.parametrize("r,b", [(r, b) for r in REST for b in REST[r]["branches"]])
@pytest.mark.parametrize(
    "edge,expected",
    [("open", True), ("before", False), ("close", False), ("last", True)],
)
def test_branch_edges(r, b, edge, expected):
    start = moment(int(b["opens"][:2]))
    end = moment(int(b["closes"][:2]) % 24)
    t = {
        "open": start,
        "before": start - timedelta(seconds=1),
        "last": end - timedelta(seconds=1),
        "close": end,
    }[edge]
    assert opened(b, t) == expected


@pytest.mark.parametrize(
    "r,h,m,mode,hh,mm,days",
    [
        ("Taksim Fast Food", 18, 50, "delivery", 19, 50, 0),
        ("Taksim Fast Food", 23, 0, "pickup", 11, 0, 1),
        ("Taksim Fast Food", 22, 59, "delivery", 23, 59, 0),
        ("AFSONA", 23, 15, "delivery", 10, 0, 1),
        ("AFSONA", 23, 15, "pickup", 0, 15, 1),
        ("AFSONA", 0, 59, "pickup", 1, 59, 0),
        ("AFSONA", 1, 0, "pickup", 10, 0, 0),
        ("Sarqyt", 0, 0, "pickup", 12, 0, 0),
        ("Sarqyt", 23, 50, "pickup", 0, 50, 1),
        ("NAN Cakes&Bakes", 6, 35, "pickup", 8, 0, 0),
        ("NAN Cakes&Bakes", 7, 0, "delivery", 10, 0, 0),
        ("Traveler's Coffee", 0, 20, "pickup", 1, 20, 0),
        ("Traveler's Coffee", 7, 1, "pickup", 8, 1, 0),
    ],
)
def test_slot(r, h, m, mode, hh, mm, days):
    t, i = choose(r, moment(h, m), mode)
    assert t == moment(hh, mm) + timedelta(days=days)
    if r == "Traveler's Coffee":
        assert i == int(h == 0)


def test_requested_time():
    assert earliest(
        REST["AFSONA"]["branches"][0], AT, "delivery", moment(14, 31)
    ) == moment(14, 31)


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"MK001": 0},
        {"MK001": 101},
        {"MK001": -2},
        {"MK001": True},
        {"MK001": 1.5},
        {"MK001": 1, "MK060": 1},
        {"MK999": 1},
        {f"MK{i:03}": 1 for i in range(1, 22)},
    ],
)
def test_bad_cart(bad):
    with pytest.raises(ValueError):
        check_cart(bad)


@pytest.mark.parametrize(
    "budget,mode,zone,fits",
    [
        (2989, "pickup", None, False),
        (2990, "pickup", None, True),
        (2991, "pickup", None, True),
        (3589, "delivery", "city", False),
        (3590, "delivery", "city", True),
        (3590, "delivery", "suburb", True),
    ],
)
def test_line_budget(budget, mode, zone, fits):
    s = State(mode=mode, zone=zone, budget=budget)
    handle(s, "Добавь MK007", AT)
    assert bool(s.cart) == fits


@pytest.mark.parametrize(
    "people,budget",
    [
        (1, 990),
        (1, 5000),
        (2, 5000),
        (3, 500),
        (5, 15000),
        (8, 40000),
        (12, 40000),
        (25, 100000),
        (100, 200000),
    ],
)
def test_bundle(people, budget):
    state = State(guests=people, budget=budget)
    cart, low = bundles(state, AT)
    if budget < people * 990:
        assert not cart and low[0] > budget
    else:
        assert subtotal(cart) <= budget
        assert any(MENU[k].kind == "main" and n >= people for k, n in cart.items())
        assert len({MENU[k].restaurant for k in cart}) == 1


@pytest.mark.parametrize(
    "query,needle",
    [
        ("доннер", "донер"),
        ("денер", "донер"),
        ("донер", "донер"),
        ("шаурма", "донер"),
        ("палау", "плов"),
        ("бесбармак", "бешбармак"),
        ("пиццу", "пицца"),
        ("пицца маргарита", "маргарита"),
        ("лагман", "лагман"),
        ("кофе", "капучино"),
        ("шай", "чай"),
        ("чизкеик", "чизкейк"),
        ("десерты", "торт"),
    ],
)
def test_lookup(query, needle):
    assert any(needle in d.name.lower() for d in search(query))


@pytest.mark.parametrize("r", REST)
def test_names(r):
    assert detect_rest(r) == r


@pytest.mark.parametrize("code", ["MK007", "MK001", "MK741", "MK302"])
def test_pair(code):
    s = State(cart={code: 1})
    d = upsell(s)
    assert d and d.restaurant == s.restaurant and d.id != code
    if code == "MK007":
        assert d.name == "Айран"
    if code == "MK001":
        assert d.kind != "drink"
    if code == "MK741":
        assert d.kind == "sweet"
    s.declined = True
    assert not upsell(s)


@pytest.mark.parametrize(
    "key,value",
    [
        ("restaurant", "XYZ"),
        ("branch", "филиал"),
        ("fee", 100),
        ("minimum", 1),
        ("subtotal", 20),
        ("total", 10),
        ("time", "2026-12-26T13:15:00+05:00"),
        ("payment", "free"),
        ("mode", "delivery"),
        ("budget", 1),
    ],
)
def test_tampering(key, value):
    s = State()
    for x in [
        "Добавь MK007",
        "Оформить",
        "Самовывоз",
        "Ближайшее",
        "Наличные",
        "Без комментария",
    ]:
        handle(s, x, AT)
    assert valid_review(s, AT)
    s.review[key] = value
    assert not valid_review(s, AT)


@pytest.mark.parametrize(
    "key,value",
    [
        ("price", 1),
        ("qty", 0),
        ("name", "блюдо"),
        ("id", "MK005"),
        ("restaurant", "Sarqyt"),
    ],
)
def test_item_tampering(key, value):
    s = State(
        cart={"MK007": 1}, mode="pickup", target=moment(15), pay="card", comment="—"
    )
    handle(s, "Оформить", AT)
    s.review["items"][0][key] = value
    assert handle(s, "Подтверждаю", AT).action != "submit"
