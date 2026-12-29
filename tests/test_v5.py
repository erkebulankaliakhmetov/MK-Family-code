"""Regression tests for bilingual ordering, voice and the channel diagnostics."""

import hashlib
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from conftest import AT

from app import main, service, speech
from app.config import cfg
from app.dialog import handle
from app.menu import MENU
from app.rules import State, subtotal
from tools import check_twilio, install_deps


def ask(*texts):
    s = State()
    for text in texts:
        r = handle(s, text, AT)
    return s, r


@pytest.mark.parametrize(
    "code",
    [
        "MK004",
        "MK007",
        "MK034",
        "MK044",
        "MK065",
        "MK122",
        "MK344",
        "MK353",
        "MK445",
        "MK599",
        "MK632",
        "MK707",
    ],
)
@pytest.mark.parametrize("lang", ["kk", "ru"])
def test_catalog_in_phrase(code, lang):
    d = MENU[code]
    title = d.name_kk if lang == "kk" else d.name
    s, r = ask(f"Маған {title} керек" if lang == "kk" else f"Хочу {title}, пожалуйста")
    assert s.lang == lang and not s.cart
    key = "name_kk" if lang == "kk" else "name"
    assert any(c[key] == title and c["qty"] == 1 for c in r.cards)


@pytest.mark.parametrize(
    "text,query,n",
    [
        ("Маған күріш керек еді", "рис", 1),
        ("Бір кесе шай беріңізші", "чай", 1),
        ("Маған екі кесе шай керек", "чай", 2),
        ("Маған екігесе шай керек", "чай", 2),
        ("Маған бір палау керек", "плов", 1),
        ("Маған екі пицца керек", "пицца", 2),
        ("Мне одну порцию торта", "торт", 1),
        ("Хочу две порции риса", "рис", 2),
        ("Два плова по пять тысяч", "плов", 2),
        ("Мне три чашки чая", "чай", 3),
    ],
)
def test_quantity(text, query, n):
    s, r = ask(text)
    assert not s.cart and s.query == query and r.cards
    assert all(c["qty"] == n for c in r.cards)
    if query == "чай":
        assert all(c["kind"] == "drink" for c in r.cards)


@pytest.mark.parametrize(
    "phrase",
    [
        "3000 ға дейін ащы тамақ",
        "Үш мың теңгеге дейін ащы тамақ",
        "Острое до трёх тысяч",
    ],
)
def test_hot_meal(phrase):
    s, r = ask(phrase)
    assert s.budget == 3000 and r.cards
    for c in r.cards:
        d = MENU[c["id"]]
        assert (
            d.spiciness == "острое"
            and d.kind != "drink"
            and c["qty"] * c["price"] <= 3000
        )
    assert handle(s, "вода", AT).cards and not s.hot


@pytest.mark.parametrize("text", ["Сәлеметсіз бе", "Сәлеметсіздер ме", "Саламатсыз ба"])
def test_greeting(text):
    s, r = ask(text)
    assert s.lang == "kk" and not s.restriction and r.action != "help"


@pytest.mark.parametrize("text", ["меню", "мәзір", "покажи меню"])
def test_numbered_categories(text):
    s, r = ask(text)
    assert len(r.buttons) == 6
    pizza = handle(s, "4", AT)
    assert s.query == "пицца" and pizza.cards and not s.cart


def test_bundle_edits():
    s, r = ask("два донера и одну колу", "Добавь набор", "Замени колу на айран")
    assert s.cart == {"MK007": 2, "MK044": 1}
    handle(s, "/undo", AT)
    assert s.cart == {"MK007": 2, "MK049": 1}
    handle(s, "/undo", AT)
    assert s.cart == {"MK007": 2, "MK049": 1}


def test_bundle_alternatives():
    s, r = ask("плов и салат до 6000")
    old = s.offer.copy()
    assert len(old) == 2 and subtotal(old) <= 6000
    handle(s, "еще варианты", AT)
    assert s.offer != old and len(s.offer) == 2 and subtotal(s.offer) <= 6000
    assert len({MENU[k].restaurant for k in s.offer}) == 1 and not s.cart


def test_two_codes():
    s, r = ask("Добавь MK007 и MK044")
    assert s.cart == {"MK007": 1, "MK044": 1}
    handle(s, "Верни как было", AT)
    assert not s.cart


@pytest.mark.parametrize(
    "line",
    [
        "Добавь MK007 и MK445",
        "Добавь MK007 и MK99999",
        "Добавь 1.5 плова",
        "Добавь -1 плов",
        "добавь первый",
    ],
)
def test_atomic(line):
    s, r = ask(line)
    assert not s.cart and r.action != "submit"


def test_no_picking_after_filtering_everything():
    s, r = ask("плов", "до трех тысяч", "добавь первый")
    assert not s.cart and not r.cards and s.budget == 3000


def test_qty_questions():
    s, r = ask("Пицца", "Сколько за две?")
    assert not s.cart and s.choice_qty == 1
    handle(s, "а можно три?", AT)
    assert not s.cart and s.choice_qty == 3
    item = s.choices[1]
    handle(s, "давай вторую", AT)
    handle(s, "Сколько будет за две?", AT)
    assert s.cart == {item: 3}
    handle(s, f"Саны {item} 2", AT)
    assert s.cart == {item: 2}


def test_unclear_drink():
    s, r = ask("Маған бірстаған сөберінші")
    assert not r.cards and not s.cart and not r.ai_used


def test_spoken_amount():
    s, r = ask("до 5 тысяч на двоих")
    assert s.guests == 2 and s.budget == 5000 and subtotal(s.offer) <= 5000


def test_voice_rejection():
    s = State()
    handle(s, "Добавь MK007", AT, voice=True)
    handle(s, "неверно", AT)
    handle(s, "/voice", AT)
    assert not s.cart and not s.voice


@pytest.mark.parametrize(
    "retry,allowed",
    [
        ("Екі донер және бір айран.", True),
        ("Екі донер және екі айран.", False),
        ("Екі донер.", False),
        ("Екі донер және бір айран және шай", False),
        ("Екі донер және бір айран емес", False),
        ("Екі палау және бір айран", False),
    ],
)
def test_secondary_decode(retry, allowed):
    first = "2 дүнир және 1 айыран."
    assert speech.equivalent_retry(first, retry) == allowed


def post(c, *lines):
    for t in lines:
        resp = c.post("/api/chat", json={"text": t, "id": uuid4().hex})
        assert resp.status_code == 200
    return resp.json()


def order(c):
    post(
        c,
        "/add MK007 1",
        "/checkout",
        "өзім аламын",
        "/soon",
        "/cash",
        "/skip",
        "/confirm",
    )
    tickets = service.dashboard()["tickets"]
    assert len(tickets) == 1 and tickets[0]["data"]["mode"] == "pickup"
    return tickets[0]


def act(t, action, **opts):
    service.update(t["code"], main.Command(version=t["updated"], action=action, **opts))


def test_repeat_no_duplicate(client):
    order(client)
    r = post(client, "повтори заказ")
    assert not r["cart"] and r["history"][-1]["cards"][0]["id"] == "MK007"
    r = post(client, "добавь набор")
    assert r["cart"][0]["qty"] == 1 and service.dashboard()["count"] == 1


@pytest.mark.parametrize(
    "warning",
    [
        "У меня аллергия на орехи",
        "Менде сүтке аллергия бар",
        "Менде жанғаққа алергия бар",
    ],
)
def test_late_allergy(client, warning):
    t = order(client)
    post(client, warning)
    tickets = service.dashboard()["tickets"]
    h = next(row for row in tickets if row["kind"] == "help")
    assert h["data"]["order"] == t["code"] and h["data"]["diet"]
    assert next(row for row in tickets if row["kind"] == "submit")["hold"]
    with pytest.raises(ValueError, match="kitchen"):
        act(t, "confirmed")
    act(h, "message", message="Проверяем на кухне")
    with pytest.raises(ValueError, match="kitchen"):
        act(t, "confirmed")
    h = next(row for row in service.dashboard()["tickets"] if row["kind"] == "help")
    act(h, "done")
    act(t, "confirmed")


def test_offline_package_integrity(tmp_path):
    p = tmp_path / "offline" / "test.whl"
    p.parent.mkdir()
    p.write_bytes(b"test")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "win312.json").write_text(
        json.dumps({p.name: hashlib.sha256(b"test").hexdigest()})
    )
    install_deps.verify(tmp_path)
    p.write_bytes(b"changes")
    with pytest.raises(SystemExit, match="Damaged"):
        install_deps.verify(tmp_path)


def test_diagnostics_no_messages():
    cfg.WHATSAPP_PROVIDER = "twilio"
    cfg.TWILIO_ACCOUNT_SID = "AC" + uuid4().hex
    cfg.TWILIO_AUTH_TOKEN = uuid4().hex
    cfg.TWILIO_WHATSAPP_NUMBER = "+15551231234"
    cfg.PUBLIC_BASE_URL = "https://example.invalid"
    cfg.TWILIO_VALIDATE_SIGNATURE = True

    def get(req):
        assert req.method == "GET" and req.url.path == "/health"
        return httpx.Response(200, json={"ok": True, "gateway": "twilio"})

    def account():
        return SimpleNamespace(
            sid=cfg.TWILIO_ACCOUNT_SID, status="active", type="Trial"
        )

    with httpx.Client(transport=httpx.MockTransport(get)) as c:
        results = list(check_twilio.checks(c, account))
        assert len(results) == 3 and all(good for good, _ in results)
        cfg.TWILIO_VALIDATE_SIGNATURE = False
        assert not any(good for good, _ in check_twilio.checks(c, account))


@pytest.mark.parametrize(
    "line",
    [
        "Статус заказа",
        "А где мой заказ?",
        "Тапсырысым қайда?",
        "Заказ готов?",
        "Тапсырысым дайын ба?",
    ],
)
def test_order_status_faq(client, line):
    t = order(client)
    answer = post(client, line)["history"][-1]
    assert t["code"] in answer["text"] and "MK007" in answer["text"]
    assert service.dashboard()["count"] == 1


@pytest.mark.parametrize(
    "line,word",
    [
        ("Как сделать заказ?", "Подтверждаю"),
        ("Қалай тапсырыс беруге болады?", "Растаймын"),
        ("Стоимость заказа", "MK007"),
        ("Барлығы қанша?", "MK007"),
        ("Сколько ждать?", "60"),
        ("Жеткізу қанша уақыт алады?", "60"),
        ("Можно оплатить картой?", "Kaspi"),
        ("Қалай төлеуге болады?", "Kaspi"),
    ],
)
def test_informational_mid_checkout(line, word):
    s, r = ask("/add MK007 1", "/checkout")
    old = s.model_dump(exclude={"lang"})
    result = handle(s, line, AT)
    assert word in result.text and s.model_dump(exclude={"lang"}) == old
